"""A song resolved, loaded and fetched ahead."""

from __future__ import annotations

from PyQt6.QtCore import QTimer, QUrl

from online import stream_relay as SR
from .tags import _is_link, _mono, _own_url


class Loading:
    """A song resolved, loaded and fetched ahead."""

    def went_offline(self) -> None:
        """The connection is gone: a song that was still to come over it gives way to the next one here."""
        if self.player is None or self.current is None or not self.active or self._cued:
            return

        if not (self.loading or self._refetch or self._dead()):
            return                              # it plays, from a file or what is buffered

        from PyQt6.QtMultimedia import QMediaPlayer

        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState and not self.loading:
            QTimer.singleShot(2000, self.went_offline)
            return

        self.loading = self._refetch = None

        if self._ready(self.idx):
            self._load()
        else:
            self.step(1)

    def _prefetch_quiet(self) -> None:
        """The next few: a stream resolved (its Spotify id looked for with it), a file's
        Spotify id looked for by its tags, so its lyrics can go to Spicy Lyrics at once."""
        self._read_shared()

        if self.resolver is None:
            return

        upcoming = self.queue[self.idx + 1:self.idx + 1 + self.AHEAD]
        here = [self.current] if self.current is not None else []      # (warmed at startup the same way)

        self.resolver.set_ahead([t for t in here + upcoming if t.get("stream")])   # the rest give way
        for t in upcoming:
            if t.get("stream"):
                self._want(t)
                self.resolver.single_due(t)      # a kept one is not resolved: its old card is asked again here
            elif t.get("title") and not t.get("spotify"):
                self.resolver.look_spotify(self.seen(t))

        if self.ident is not None:
            for t in self.queue[self.idx + 1:self.idx + 2]:
                if not _is_link(t):
                    self.ident.want(t, now=True)

        # The links already known. Not only as a song starts: one moved up next since (autoplay
        # reordered, a song queued) has no lookup left to end and set this off (on_resolved).
        if not self._cued:
            QTimer.singleShot(self.AHEAD_WAIT, self._fetch_ahead)

    IDENT_WAIT = 4.0     # s a file's song is waited for before it is reported by its tags

    def seen(self, t: dict) -> dict:
        """A queue item as the song it was identified as (Identify songs), else as it is."""
        return self.ident.overlay(t) if self.ident is not None and not t.get("stream") else t

    def resume_after_end(self) -> None:
        """Songs were added after the queue ran out: go on with the first of them, unless another
        player was followed since (it plays; this would start over it)."""
        if self.active and (self.ended or self.wants_next) and self.idx + 1 < len(self.queue):
            self.ended = self.wants_next = False

            self.idx += 1
            self._load()

    def _load(self, already: QUrl | None = None) -> None:
        """The current song, loaded and started; `already`: it plays from there (a blend), books only."""
        t = self.current

        if t is None or self.player is None:
            return

        if t is not self._last_t:           # a new song, not the same one reloaded after a stream error
            self._new_song(t, already is not None)

        self.loading = None

        if t.get("stream") and self.resolver is None and self.ensure is not None:
            self.ensure()

        own = self.file_of(t) if t.get("stream") else None

        if own and already in (None, QUrl.fromLocalFile(own["path"])):
            # A file of yours or a download that is this song plays in place of the stream, online too.
            if self.resolver is not None:
                self.resolver.look_spotify(t, now=True)

                if got := self.resolver.known(t):
                    self._take(t, got, self.cover() == "single")

            self._resume_src = QUrl.fromLocalFile(own["path"])
        elif t.get("stream"):
            kept, pick = self._heard_file(t)
            got = pick if kept else (self.resolver.known(t) if self.resolver else None)

            if got is not None:
                self.resolver.look_spotify(t, now=True)      # from a kept link: its id is still looked for (or checked)
                self.resolver.single_due(t)                  # and a single cover picked under older rules, asked again

            if got is None and already is None:
                self._find_link(t)
                return

            if got is not None:
                self._take(t, got, self.cover() == "single")

            self._resume_src = already or (QUrl.fromLocalFile(kept) if kept else QUrl(SR.wrap(got["url"])))
        elif t.get("lan") or _is_link(t):
            # A paired device's own file, served from it on this network (connect/).
            self._resume_src = _own_url(t)
        else:
            self._resume_src = QUrl.fromLocalFile(t["path"])

            if self.ident is None and self.ensure is not None:
                self.ensure()               # the home page holds the identifier too

            if self.ident is not None:
                self.ident.want(t, now=True)

        if already is None:
            self._gap_next = None

            self._gap_pick(self._resume_src)     # off it first, so the Sing player never keeps it as the plain one
            self._sing_pick(self._resume_src)
            self._gap_pick(self._resume_src)     # onto it, off the Sing player
            if hasattr(self.player, "set_key"):
                self.player.set_key(self.key, False)

            self.player.setSource(self._resume_src)
            self.player.play()

        self._tick.start()
        self._sample()
        self.changed.emit()
        self._prefetch()
        self._sing_want(say=True)

    def _new_song(self, t: dict, heard: bool) -> None:
        """What was the last song's, set back for this one; `heard`: it plays already (a blend)."""
        self._last_t, self._changed_at = t, _mono()
        t["_reached"] = True                # played once: going back and on again finds it where it was
        self._refetch = None
        self._tid_held = None

        if not heard:
            self._cross = None              # not faded into

        self.wants_next = False
        # The last song's place is not this one's: a stale link reloaded from _heard
        # started the new song where the old one was (2026-10-24, "Could not open file").
        self._heard, self._resume_at, self._seek = 0.0, None, None
        self.key = 0

        if heard and hasattr(self.player, "set_key"):
            self.player.set_key(0, False)       # it went on into this song, which is in its own key

        with self._lock:
            self._snap = (0.0, self._changed_at, False, 0.0)

            if heard:                       # read as at 0:00, the words jumped back to it
                self._snap = (self.player.position() / 1000.0, _mono(), True, self.player.duration() / 1000.0)

        self._level_song(glide=False)

    def _find_link(self, t: dict) -> None:
        """No link known for the current song: asked for, and on_resolved loads it."""
        self._stop()

        # The last song let go of, not only stopped: Play started it under this one's
        # name while the link was looked for or once it was refused (2026-12-24).
        self._resume_src = self._gap_next = None

        self.player.setSource(QUrl())
        if self.resolver is None:
            self.failed.emit("streaming is not set up")
            return

        self.loading = self.resolver.key(t)

        self.resolver.want(t, now=True)
        self._sample()
        self.changed.emit()

    def _note_skip(self) -> None:
        """Counts runs of quick skips, which AHEAD goes by."""
        now = _mono()

        if self._by_skip and self.bursts and now - self._changed_at < self.QUICK:
            self.bursts[-1] += 1
        else:
            self.bursts.append(1)
            del self.bursts[:-self.BURSTS_KEPT]

    STALL = 0.6         # playing but not moving for this long: the clock waits instead of running on

    SEEK_WAIT = 3.0      # longest a seek holds the clock before the position is trusted again

    END_STUCK = 1.5      # at the end and not moving for this long: the song is over

    KICK_AFTER = 2.0     # playing, buffered and not moving this long: seek to the same place to start it

    KICKS = 2            # at most this many such seeks per stall (at 2 s, then 4 s)

    STOP_WAIT = 1500     # ms a stop nobody asked for must last before the stream is fetched anew

    def _prefetch(self) -> None:
        """Resolve the next few streams while this one plays, so skipping does not wait."""
        self.near_end.emit()          # every song: autoplay keeps the queue topped up
        if self.level is not None:
            for t in self.queue[self.idx + 1:self.idx + 3]:
                self._loudness(t)     # asked for ahead, so the next song starts at its level

        self._prefetch_quiet()

    def on_resolved(self, key: str, info) -> None:
        t = self.current

        if (self.sing_on and info and info.get("url") and 0 <= self.idx + 1 < len(self.queue)
                and key == self.resolver.key(self.queue[self.idx + 1])):
            QTimer.singleShot(self.SING_AHEAD_WAIT, self._sing_ahead)

        if info and info.get("url") and self.ahead_n is not None and \
                key in {self.resolver.key(x) for x in self.queue[self.idx + 1:self.idx + 1 + self.ahead_n()]}:
            QTimer.singleShot(self.AHEAD_WAIT, self._fetch_ahead)

        if t is not None and key == self._refetch and self.loading != key:
            self._refetch = None

            if info and info.get("url"):
                self._switch(info)
            else:
                self.failed.emit((info or {}).get("error") or "the stream dropped")

            return

        if t is None or self.loading != key:
            return

        self.loading, self._refetch = None, None

        if not info or not info.get("url"):
            if self._kept_anyway(t):
                self._load()
                return

            self.failed.emit((info or {}).get("error") or "this song could not be found to stream")
            # blocked: the next song fails alike, and skipping through the queue asks YouTube again each time
            if self.idx + 1 < len(self.queue) and not (info or {}).get("blocked"):
                self.step(1)

            return

        self._load()
