"""The clock other threads read, and a stream swapped for its kept file."""

from __future__ import annotations

from PyQt6.QtCore import QTimer, QUrl

from music import heard_store as HS
from .tags import _is_link, _key, _mono, APP, SING_KEEP_AFTER


class Sampling:
    """The clock other threads read, and a stream swapped for its kept file."""

    def _kept_instead(self, t: dict | None) -> str:
        """The kept file of the stream playing from a link, or ""."""
        if (t is None or not t.get("stream") or self.sing_on or self.cast is not None
                or self.player.source().isLocalFile()):
            return ""

        return self._heard_file(t)[0] or ""

    def _to_kept(self, to: float, now: float, on: bool | None = None) -> bool:
        """A seek in a stream already kept whole goes onto the file: a new request upstream
        held each stream seek 0.4-0.7 s (11-30), a file's are tens of ms. `on`: play after
        (None: as it is now)."""
        kept = self._kept_instead(self.current)

        if not kept:
            return False

        if on is None:
            on = self._snap[2]

        self._note("local-to-kept", to=round(to, 3))

        self._resume_src = QUrl.fromLocalFile(kept)

        with self._lock:
            self._resume_at = to                # _status seeks there once the file is loaded
            self._snap = (to, now, on, self._snap[3])

        self.player.setSource(self._resume_src)
        self.player.play() if on else self.player.pause()
        self._tick.start()
        self._sample()
        return True

    def _sample(self) -> None:
        """Where the player is now, into `_snap` for the other threads, and what follows from it:
        the next song's blend, this one's level, a stall, an end."""
        if self.player is None:
            return

        from PyQt6.QtMultimedia import QMediaPlayer

        on = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        was_on = self._snap[2]

        if on:
            self._paused_at = None

            if not self._tick.isActive():      # a Qt stop then play with no load: the clock would hold
                self._tick.start()
                if not was_on:
                    self._moved_at = _mono()
                elif _mono() - self._snap[1] > 1.0:
                    self._note("local-tick-back", gap=round(_mono() - self._snap[1], 3),
                               st=self.player.mediaStatus().name)
        elif self._snap[2] and self._paused_at is None:
            self._paused_at = _mono()

        pos, length = self.player.position() / 1000.0, self.player.duration() / 1000.0
        now = _mono()

        if self._seek is not None:
            pos = self._sought(pos, on, now)

        if on:
            if length > 0 and (self._blend is not None or self.fade_s > 0 or self.gapless
                               or self._gap_next is not None):
                self._blend_watch((length - pos) / self.rate)

            self._level_song(glide=True)

            # A new source on its way to the place says 0:00 till it is there: that is not heard
            # (taken for it, a song whose links failed lost its place, 2026-12-15).
            self._heard = pos if self._resume_at is None else self._resume_at

            # (Sing needs the file: with it on, a stream is kept as soon as it plays)
            if pos >= (SING_KEEP_AFTER if self.sing_on else HS.HEARD_AFTER) and self.store is not None \
                    and self._kept_for is not self.current:
                self._keep_heard()

        self._watch_stall(pos, length, on, now)

        with self._lock:
            self._snap = (pos, now, on, length)

        if not on and self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            self._tick.stop()
            if was_on and self.current is not None and _mono() - self._stop_asked > 1.0:
                t, src, at = self.current, self.player.source(), pos

                QTimer.singleShot(self.STOP_WAIT, lambda: self._unasked_stop(t, src, at))
        elif on and length and pos >= length - 1.0 and now - self._moved_at > self.END_STUCK:
            # at the end and not moving, but never said EndOfMedia: it has finished
            self._moved_at = now

            self.step(1, ended=True)

    def _sought(self, pos: float, on: bool, now: float) -> float:
        """The place to show while a seek is on its way: the line sought, until the audio is heard there."""
        to, when, landed = self._seek

        if not on or now - when > self.SEEK_WAIT or (
                landed is not None and abs(landed - to) < 1.0 and 0.001 < pos - landed < 1.0):
            self._seek = None              # heard moving on from where it landed (or given up on)

            self._note("local-seek-heard", to=round(to, 3), after=round(now - when, 3), pos=round(pos, 3),
                       why="paused" if not on else "gave up" if now - when > self.SEEK_WAIT else "moving")
            return pos

        if landed is None or abs(pos - landed) >= 1.0:
            self._seek[2] = pos            # the old place, then where the seek landed

        return to                          # refilling: the words wait at the line

    def _watch_stall(self, pos: float, length: float, on: bool, now: float) -> None:
        """Whether the audio moves while it says it plays; one that stays still is started again."""
        if abs(pos - self._snap[0]) > 0.001 or not on:
            if self._stalled_at is not None:
                self._note("local-stall-end", lasted=round(now - self._stalled_at, 3), pos=round(pos, 3),
                           playing=on)

                self._stalled_at = None

            self._kicks = 0
            self._moved_at = now

            return

        if self._stalled_at is None and now - self._moved_at > self.STALL:
            self._stalled_at = self._moved_at

            if self.log is not None:
                self._note("local-stall", pos=round(pos, 3), st=self.player.mediaStatus().name)

            return

        from PyQt6.QtMultimedia import QMediaPlayer

        if (self._stalled_at is not None and self._seek is None and self.loading is None
                and self._kicks < self.KICKS and now - self._stalled_at > self.KICK_AFTER * (1 + self._kicks)
                and not (length and pos >= length - 1.0)
                and self.player.mediaStatus() in (QMediaPlayer.MediaStatus.BufferedMedia,
                                                  QMediaPlayer.MediaStatus.LoadedMedia)):
            # Playing, buffered, and the clock still: a stream sought while paused can resume
            # like this and never move (12-12, 6 s at 177.11 until a line was clicked). A seek
            # to the same place, as the click did, starts it.
            self._kicks += 1
            self._note("local-stall-kick", pos=round(pos, 3), n=self._kicks,
                       after=round(now - self._stalled_at, 3),
                       stream=bool((self.current or {}).get("stream")))

            self._seek = [pos, now, None]

            self.player.setPosition(int(pos * 1000))

    def reading(self) -> dict:
        """What plays and where, as every transport says it. Any thread."""
        t = self.current or {}

        if t and not t.get("stream"):
            t = self.seen(t)

        with self._lock:
            pos, at, on, length = self._snap

        now = _mono()
        held = False
        resume, seek = self._resume_at, self._seek     # each taken once: the GUI thread may clear it meanwhile

        if resume is not None:
            pos, at, held = resume, now, on              # loading to carry on from here: not Qt's 0:00
        elif on and seek is not None:
            pos, at, held = seek[0], now, True           # sought: words wait for the audio there
        elif on and now - self._moved_at < self.STALL:
            pos, at = pos + (now - at) * self.rate, now
        elif on:
            at, held = now, True            # stalled (buffering): hold where the audio is

        if held:
            self._floor = pos
        elif on and (lag := self._out_lag()):
            # Qt's position is ahead of the sound by the output's delay; not back before a hold's end
            heard = pos - lag
            pos = max(heard, self._floor) if self._floor <= pos else max(0.0, heard)

        if t.get("stream"):
            sid = self.resolver.spotify_of(t) if self.resolver else t.get("spotify", "")
            # Unresolved, with no Spotify id yet: no track, rather than one id now and another in a second.
            tid = sid or (None if self.loading else _key(t.get("title", ""), t.get("artist", "")))
            # An id found mid-song reloads its lyrics: welcome where the name key had no Spotify id
            # (Spicy was never asked), not where the window had found its own (2026-10-30).
            kept = self._tid_held             # not `held`: that is the audio hold this reading sends

            if kept is None or kept[0] is not t:
                if tid:
                    self._tid_held = (t, tid)
            elif tid and tid != kept[1]:
                import lyric_sources as LS

                if LS.spotify_id_known(kept[1]) not in (None, "", tid):
                    tid = kept[1]

            if self.loading:
                pos, on, length = (self._resume_at or 0.0), False, (t.get("ms") or 0) / 1000.0
        else:
            tid = t.get("tid") or _key(t.get("title", ""), t.get("artist", ""))

            # being identified: no track for a moment, rather than the tags' id now and the song's next
            if self.ident is not None and self.ident.pending(t) and now - self._changed_at < self.IDENT_WAIT:
                tid = None

        return {"tid": tid,
                "status": "Playing" if on else "Paused", "pos": pos, "at": at, "held": held, "rate": self.rate,
                "volume": self.volume, "source": "local", "who": APP,
                "meta": {"title": t.get("title", ""), "artist": t.get("artist", ""),
                         "artists": [a.get("name", "") for a in t.get("artists") or [] if isinstance(a, dict)],
                         "album": t.get("album", ""), "album_artist": "",
                         "art": t.get("art", ""), "length": length or t.get("ms", 0) / 1000.0,
                         "art_single": bool(t.get("art_single")),   # a single's cover: its animation is the single's too
                         "path": "" if _is_link(t) else t.get("path", ""),     # a link outlives its device in the history
                         # the YouTube upload the audio is: its captions put the lyrics on its clock
                         # the pick, not the live link: a kept file or an old link has none
                         "yt": (t.get("yt") or (self.resolver.yt_of(t)
                                if self.resolver is not None else "")) if t.get("stream") else "",
                         # an upload picked by hand (YouTube tab, a pasted link): its own recording, its own offset
                         "upload": t.get("yt", "") if t.get("stream") else "",
                         "url": (QUrl.fromLocalFile(t["path"]).toString()
                                 if t.get("path") and not _is_link(t) else "")}}

    def tell(self, what: str, arg: float = 0.0) -> None:
        self._cmd.emit(what, float(arg))
