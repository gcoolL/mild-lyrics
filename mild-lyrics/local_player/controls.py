"""Play, pause, seek, volume, rate and key."""

from __future__ import annotations

from sound import out_delay as OD
from .tags import _mono, KEY_MOST, LEVEL_GLIDE, LEVEL_MOST, LEVEL_TARGET, RATE_MAX, RATE_MIN


class Controls:
    """Play, pause, seek, volume, rate and key."""

    def recover(self) -> None:
        """The Cover art setting changed: the playing song's cover picked again from what is kept."""
        t = self.current

        if not t or not t.get("stream") or self.resolver is None:
            return

        kept = (self.resolver.ids.get(self.resolver.key(t)) or {}).get("meta") or {}

        if kept:
            self._take(t, {"spotify": t.get("spotify", ""), "meta": kept}, self.cover() == "single")
            self.changed.emit()

    def off_sets(self) -> None:
        """Queued songs still wearing a various-artists set they were once named on, put on their own album."""
        if self.resolver is None:
            return

        hit = False

        for t in self.queue:
            if t.get("stream") and (got := self.resolver.off_set(t)):
                t.update(got)

                hit = hit or t is self.current

        if hit:
            self.changed.emit()

    AHEAD_MIN, AHEAD_MAX = 3, 10

    QUICK = 10.0         # a skip within this long of the song changing continues a run of skips

    BURSTS_KEPT = 20     # runs remembered: the longest of these sets how far ahead to resolve

    @property
    def AHEAD(self) -> int:                              # noqa: N802
        """Songs resolved ahead: the longest recent run of quick skips, so its last song is ready."""
        return max(self.AHEAD_MIN, min(self.AHEAD_MAX, max(self.bursts[-self.BURSTS_KEPT:], default=0)))

    def _note(self, event: str, **kw) -> None:
        if self.log is not None:
            try:
                self.log(event, **kw)
            except Exception:                            # noqa: BLE001
                pass

    def _status(self, st) -> None:
        """The player says how its song is: loaded (go to the held place), or over."""
        from PyQt6.QtMultimedia import QMediaPlayer

        S = QMediaPlayer.MediaStatus

        if self.log is not None and (self._seek is not None or self._stalled_at is not None):
            self._note("local-status", st=st.name, pos=round(self.player.position() / 1000.0, 3))

        if (self._resume_at is not None and st in (S.LoadedMedia, S.BufferedMedia)
                and self._resume_src is not None and self.player.source() == self._resume_src):
            # The old stream's stop() reports LoadedMedia too; spending the place on it
            # started the new link at 0:00.
            at, self._resume_at = self._resume_at, None

            self._do("seek", at)            # held like a clicked line until the audio is heard there
            return

        if st == S.BufferedMedia and not self.player.hasAudio():
            self._note("local-silent", stream=bool((self.current or {}).get("stream")))

        if st == S.EndOfMedia:
            length = self.player.duration() / 1000.0

            if length and self._snap[0] < length - 5 and self.current and self.current.get("stream"):
                # the stream was cut short, not the song over: fetch it again and carry on
                with self._lock:
                    self._resume_at = self._heard   # stopped: hold the place, not Qt's

                self._error(None, "the stream ended early")
                return

            if self.fade_s > 0 and self._blend is None:
                self.last_fade = {"n": 0.0, "why": self.no_fade_why() or "next song not loaded in time",
                                  "at": _mono(), "title": ""}

            self.step(1, ended=True)

    def step(self, d: int, ended: bool = False) -> None:
        """Next (`d` 1) or Previous (-1); `ended`: the song came to its end by itself."""
        if not self.queue:
            return

        if self.log is not None:            # who moved the queue: Next/Previous, a song's end, a failed find
            import traceback

            who = " < ".join(f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_stack(limit=5)[:-1]))

            self._note("local-step", d=d, ended=ended, at=self.idx, of=len(self.queue),
                       song=(self.current or {}).get("title", "")[:40], caller=who)

        skip = d > 0 and not ended

        if skip:
            self._note_skip()

        self._by_skip = skip
        self.last_step = 1 if d > 0 else -1

        if self._cued:                     # Next/Previous on a restored queue: start it moving
            if not self._make():
                return

            self._cued = False

            self._starts()

            n = self._ready_from(self.idx + d, 1 if d > 0 else -1)
            self.idx = n if 0 <= n < len(self.queue) else max(0, min(len(self.queue) - 1, self.idx + d))
            self._resume_at = None

            self._load()
            return

        self._resume_at = None

        if ended and self.stop_after:
            # Sleep at the song's end: the next one waits cued, as a restored queue does.
            self.stop_after, self.slept = False, True

            self._blend_drop("sleep")
            self._stop()
            if self.idx + 1 < len(self.queue):
                self.idx, self._cued = self.idx + 1, True

                with self._lock:
                    self._snap = (0.0, _mono(), False, 0.0)

            self._note("local-sleep", at=self.idx, of=len(self.queue))
            self._sample()
            self.changed.emit()
            return

        if ended and self.repeat == "one":
            self.player.setPosition(0)
            self.player.play()
            return

        if ended and self._blend is not None and self._blend["t0"] is None:
            if self._blend_swap(start=True):     # gapless: the next song was loaded and waiting
                return

        self._blend_drop("a step")
        if d < 0 and self._snap[0] > 3.0:
            self.player.setPosition(0)
            return

        n = self._ready_from(self.idx + d, 1 if d > 0 else -1)

        if n < 0 < self.idx and self.ready is not None:      # nothing before it can play: from its start
            self.player.setPosition(0)
            return

        if n >= len(self.queue):
            if self.repeat != "all" and skip and self.can_grow is not None and self.can_grow():
                # autoplay is still finding songs: stopping rewound this one to 0:00 (2026-10-28)
                self.wants_next = True

                self.ran_out.emit()
                return

            if self.repeat != "all":
                self._stop()

                self.ended = True

                self._sample()
                self.changed.emit()
                self.ran_out.emit()
                return

            n = self._ready_from(0, 1)

            if n >= len(self.queue):
                n = self.idx

        self.idx = max(0, n)

        if not ended and self._paused_at is not None:      # skipped while paused: it plays from here
            self._starts()

        self._load()

    def jump(self, i: int) -> bool:
        """Queue row `i` plays now, as a click on it in Home does."""
        if not self.active or not 0 <= i < len(self.queue) or i == self.idx:
            return False

        if not self._ready(i):
            self.failed.emit("you're offline, and it isn't on this computer")
            return False

        self.last_step = 1 if i > self.idx else -1
        self.idx, self.ended = i, False

        if self._paused_at is not None:
            self._starts()

        self._load()
        return True

    def toggle(self) -> None:
        if self._cued:
            self.start_cued()
            return

        if self.player is None:
            return

        from PyQt6.QtMultimedia import QMediaPlayer

        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._blend_drop("paused")
            self.player.pause()
        elif self._dead():
            self._starts()
            self._again()
        else:
            self._starts()
            self.player.play()

        self._sample()

    def _dead(self) -> bool:
        """The song was given up on: its source plays no more, or no link was found for it."""
        from PyQt6.QtMultimedia import QMediaPlayer

        S = QMediaPlayer.MediaStatus

        return (self.current is not None and self.player is not None and self.cast is None and not self._cued
                and self.loading is None and self._refetch is None
                and self.player.mediaStatus() in (S.InvalidMedia, S.NoMedia)
                and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState)

    def _again(self) -> None:
        """Play on a song given up on (_dead): loaded afresh, from where it was. Played as it
        stood, the dead source ended at once and the queue moved on (2026-12-15)."""
        t = self.current
        at = self._resume_at if self._resume_at is not None else self._heard

        self._note("local-again", at=round(at, 3))

        t["_retries"] = 0

        if t.get("stream") and self.resolver is not None:
            self.resolver.live.pop(self.resolver.key(t), None)      # the link that would not play

        with self._lock:
            self._resume_at = at if at > 0 else None

        self._load()

    def pause(self) -> None:
        self._blend_drop("paused")
        if self.player is not None:
            self.player.pause()
            self._sample()

    def stand_down(self) -> None:
        """Another player is wanted now: pause, and stop being followed. A link still on its way
        would start the song over that player when it lands: the song waits for Play instead."""
        self.pause()

        self.active = False

        if self.loading is not None or self._refetch is not None:
            if self.loading is None and self._resume_at is None:
                self._resume_at = self._heard

            self.loading = self._refetch = None
            self._cued = True

    def set_volume(self, v: float) -> None:
        self.volume = max(0.0, min(1.0, v))

        self._apply_volume()

    def _apply_volume(self) -> None:
        """Into the mixer where there is one (the desktop's per-app volume shows it), else as
        Qt's gain on the mixer's cubic scale -- straight amplitude puts all the quiet under 10%."""
        self.mixer.set(self.volume)
        self._apply_gain()
        self.levelled.emit()

    def _apply_gain(self) -> None:
        if self.cast is not None:
            # The device's own volume is the bar; the desktop mixer has no say over it.
            self.out.setVolume(self.volume * 10 ** (self._cut / 20.0) * self._fade)
            return

        if self._blend is not None and self._blend["t0"] is not None:
            return                           # mid-crossfade: _blend_step sets both outputs

        if self.out is not None:
            self.out.setVolume(self._level()
                               * 10 ** (self._cut / 20.0) * self._fade)

    def set_rate(self, rate: float) -> None:
        """Playback speed, RATE_MIN..RATE_MAX. The snapshot is re-anchored first, so the words do not jump."""
        rate = 1.0 if self.cast is not None else max(RATE_MIN, min(RATE_MAX, round(float(rate), 2)))

        if rate == self.rate:
            return

        self._sample()
        self._blend_drop("the speed changed")

        self.rate = rate
        on_gap = self._gap_pair is not None and self.player is self._gap_pair[0]

        if on_gap and not self._gap_fits(self.player.source()):
            self._gap_leave("the speed changed")       # at 1x only, unless its own sound is on

        if self.player is not None:
            self.player.setPlaybackRate(rate)          # the gapless player: decoded again, stretched

        self.gap_recheck()
        self._note("local-rate", rate=rate)
        self._sing_apply()
        self.changed.emit()

    def set_key(self, key: int) -> str:
        """This song up or down by semitones at its own speed; "" or why it stays as it is."""
        import gapless_player as GP

        key = max(-KEY_MOST, min(KEY_MOST, int(key)))

        if key == self.key:
            return ""

        if key and (self.current is None or not self.active):
            return "the key is for a song playing in Mild Lyrics"

        if key and self.cast is not None:
            return "the key stays as it is while another device plays"

        if key and (GP.usable() or not GP.stretcher()):
            return "changing the key needs ffmpeg"

        self._sample()
        self._blend_drop("the key changed")

        self.key = key

        if hasattr(self.player, "set_key"):
            self.player.set_key(key)

        self._note("local-key", key=key, sing=self._is_sing(self.player))
        self.gap_recheck()
        self.changed.emit()
        return ""

    def _key_lost(self, why: str) -> None:
        self._note("local-key-failed", why=why[:160])

        self.key = 0

        self.failed.emit("the key could not be changed, so the song plays in its own")
        self.changed.emit()

    def _out_lag(self, pl=None) -> float:
        """Song seconds Qt's position is ahead of the sound: the output's delay, and the stretcher's off 1x.
        `pl`: that player's, not the one playing the song."""
        if self.cast is not None:
            return 0.0                       # the device says where its own sound is

        if self.rate != 1.0 and self._gap_pair is not None and (pl or self.player) is self._gap_pair[0]:
            return OD.delay(blocks=True) * self.rate    # its clock is where its own sound is, as in the editor

        d = OD.delay()

        if d and self.player is not None:
            src = (pl or self.player).source()
            d = OD.for_source(src.toLocalFile() or src.path(), d)

        return d * self.rate + OD.stretch(self.rate) if d or self.rate != 1.0 else 0.0

    def set_fade(self, k: float) -> None:
        if k != self._fade:
            self._fade = k

            self._apply_gain()

    def _cut_want(self) -> float:
        """dB the current song should be turned down by: 0 when off or its loudness is not known."""
        g = self._loudness(self.current)

        return 0.0 if g is None else min(0.0, max(LEVEL_MOST, LEVEL_TARGET - g))

    def _level_song(self, glide: bool) -> None:
        """The cut for this song: at once on a new song, glided to when it changes mid-song."""
        now = _mono()

        if glide and now - self._cut_at < 0.2:
            return

        want, most = self._cut_want(), LEVEL_GLIDE * min(0.5, now - self._cut_at)   # a pause is not a glide
        self._cut_at = now

        if want == self._cut:
            return

        self._cut = max(self._cut - most, min(self._cut + most, want)) if glide else want

        self._apply_gain()

    def _mixer_holds(self) -> None:
        if not self._gain_one:
            self._gain_one = True

            self._apply_volume()

    def _mixer_moved(self, v: float) -> None:
        """Moved from the desktop's mixer: the bar follows."""
        self.volume = v

        self.changed.emit()

    def _do(self, what: str, arg: float) -> None:
        if what == "seek" and self.player is not None:
            to, now = max(0.0, arg), _mono()

            from PyQt6.QtMultimedia import QMediaPlayer

            early = self.loading is not None or self._dead() or (
                self.player.mediaStatus() == QMediaPlayer.MediaStatus.LoadingMedia
                and self._resume_src is not None and self.player.source() == self._resume_src)

            if self.log is not None:
                self._note("local-seek", to=round(to, 3), was=round(self._heard, 3),
                           st=self.player.mediaStatus().name, stream=bool((self.current or {}).get("stream")),
                           **({"held": True} if early else {}))

            if early:
                # not loaded yet (a lookup, a link not served yet): Qt drops the seek, so it starts there
                # (a song given up on: once Play loads it again)
                with self._lock:
                    self._resume_at = to
                    self._snap = (to, now, self._snap[2], self._snap[3])

                return

            if not self._turn_stays(to):
                self._blend_drop("a seek")

            if self._to_kept(to, now):
                return

            self._seek = [to, now, None]

            with self._lock:
                self._snap = (to, now, self._snap[2], self._snap[3])

            self.player.setPosition(int(to * 1000))
            self._sample()
        elif what == "PlayPause":
            self.toggle()
        elif what == "Next":
            self.step(1)
        elif what == "Previous":
            self.step(-1)
        elif what == "volume":
            self.set_volume(arg)
        elif what == "sing-want":      # a stream has just been kept: it can be sung over now
            self._sing_apply()
            self._sing_want()
