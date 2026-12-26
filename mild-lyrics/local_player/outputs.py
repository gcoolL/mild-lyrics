"""The players and outputs it owns, their errors, and what file is heard."""

from __future__ import annotations

from PyQt6.QtCore import QTimer, QUrl

from music import heard_store as HS
from online import stream_relay as SR
from sound import sound_quality as SQ
from .tags import _is_link, _mono


class Outputs:
    """The players and outputs it owns, their errors, and what file is heard."""

    def _make(self) -> bool:
        if self.player is not None:
            return True

        try:
            from PyQt6.QtMultimedia import QMediaDevices
        except Exception:                                # noqa: BLE001
            return False

        self.player, self.out = self._pair()
        self.devices = QMediaDevices(self)      # held: its signal goes with it

        self.devices.audioOutputsChanged.connect(self._outputs_changed)

        self._out_ch = QMediaDevices.defaultAudioOutput().maximumChannelCount()

        self._apply_volume()
        self.mixer.start()

        SR.LOG[0] = self._note

        return True

    def _pair(self) -> tuple:
        """A player and its output. Its signals count only while it is the one playing the song:
        the spare's are a blend's (an error drops the blend), the faded-out one's are nobody's."""
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

        pl, out = QMediaPlayer(self), QAudioOutput(self)

        pl.setAudioOutput(out)
        pl.setPlaybackRate(self.rate)
        pl.mediaStatusChanged.connect(lambda st, pl=pl: pl is self.player and self._status(st))
        pl.playbackStateChanged.connect(lambda _s, pl=pl: pl is self.player and self._sample())
        pl.positionChanged.connect(lambda _p, pl=pl: pl is self.player and self._sample())
        pl.positionChanged.connect(lambda p, pl=pl: self._marks.__setitem__(pl, (p / 1000.0, _mono())))
        pl.errorOccurred.connect(lambda err, why, pl=pl: self._error(err, why) if pl is self.player
                                 else self._next_lost(pl))
        return pl, out

    def _outputs_changed(self) -> None:
        """Onto the system's default output when it changes: Qt keeps the device it opened, so
        a headset or HDMI switch left the song playing, clock and all, where nobody hears it."""
        from PyQt6.QtMultimedia import QMediaDevices

        new = QMediaDevices.defaultAudioOutput()

        if self.out is None or new.isNull() or self.cast is not None:
            return

        # A headset going into or out of a call is the same device to Qt, with other channels:
        # opened again, or the song stayed mono after the call (sound_out).
        was, self._out_ch = self._out_ch, new.maximumChannelCount()

        if self.out.device() == new and was == self._out_ch:
            return

        self._note("local-output", playing=self.playing())
        self.out.setDevice(new)
        for pair in (self._spare, self._whole_pair, self._sing_pair, self._sing_spare, self._gap_pair, self._gap_whole):
            if pair is not None and pair[1] is not self.out:
                pair[1].setDevice(new)

    def _stop(self) -> None:
        self._stop_asked = _mono()

        self.player.stop()

    def _unasked_stop(self, t, src, pos: float) -> None:
        """Qt stopped mid-stream on its own, no error or end of media (2026-11-20, 0:03.8 for
        5 minutes): fetched anew from where it was heard, as a stream cut short is."""
        from PyQt6.QtMultimedia import QMediaPlayer

        S = QMediaPlayer.MediaStatus
        pl = self.player

        if (pl is None or t is not self.current or pl.source() != src or self.cast is not None
                or pl.playbackState() != QMediaPlayer.PlaybackState.StoppedState
                or self.ended or self._cued or _mono() - self._stop_asked < 1.0
                or pl.mediaStatus() in (S.EndOfMedia, S.NoMedia, S.LoadingMedia, S.InvalidMedia)):
            return                              # (InvalidMedia: an error, told and dealt with)

        length = pl.duration() / 1000.0

        self._note("local-stopped", pos=round(pos, 3), heard=round(self._heard, 3),
                   st=pl.mediaStatus().name, stream=bool(t.get("stream")))
        if not t.get("stream") or src.isLocalFile() or (length and pos >= length - 5):
            return                              # a file (a kept one too), or the song's end: nothing to fetch

        with self._lock:
            if self._resume_at is None:
                self._resume_at = self._heard

        self._error(None, "the stream stopped by itself")

    def _error(self, _err, why: str) -> None:
        """A stream that will not play: its URL has gone stale (or dropped). A fresh link is
        fetched while what Qt already buffered plays on; _switch moves onto it from there."""
        self._blend_drop("error")

        t = self.current

        if self.loading is not None:
            # Still waiting for this song's first link, so nothing of it plays yet: the error is
            # the old source's, stopping. Taken as this song's, its refetch answered the first
            # lookup through _switch, `loading` was never cleared, and every reading said
            # Paused at the held seek while the audio played on (2026-12-12, In the End at 0:17).
            self._note("local-error-loading", why=why)
            return

        if self._refetch is None:
            self._note("local-error", why=why, pos=round(self._heard, 3))

        kept = self.heard_path()

        if kept and self.store is not None:
            self.store.drop(self.store.vid_of_path(kept))    # a kept file that will not play: a link instead

        then = self._off_link(t)

        if then is not None and (self.resolver is not None or self.ensure is not None):
            # A handed song's link from the other device is gone: the song streams from here on.
            self._note("local-lan-lost", why=why, pos=round(self._heard, 3))

            self._resume_at = self._heard

            self._stream_instead(t, then)
            self._load()
            return

        if t is None or not t.get("stream") or self.resolver is None:
            self.failed.emit(why or "it would not play")
            return

        if self._kept_instead(t):
            # Whole on disk already: no new link, which YouTube may refuse for a while (2026-12-15,
            # 403 for 20 s, three times). Not from inside the player's own error signal.
            self._refetch = None
            at, src = self._resume_at if self._resume_at is not None else self._heard, self.player.source()

            def go():
                if t is self.current and self.player.source() == src and not self._to_kept(at, _mono(), on=True):
                    self._error(None, why)      # gone meanwhile: a link after all

            QTimer.singleShot(0, go)
            return

        k = self.resolver.key(t)

        if self._refetch == k:
            return                              # already fetching (Qt says this every 100ms)

        if _mono() - t.get("_failed_at", 0.0) > 30.0:
            t["_retries"] = 0                   # it played on fine since the last one

        if t.get("_retries", 0) >= 3:
            self.failed.emit(why or "it would not play")
            return

        t["_retries"], t["_failed_at"] = t.get("_retries", 0) + 1, _mono()
        self._refetch = k

        self.resolver.live.pop(k, None)
        self.resolver.want(t, now=True)

    @staticmethod
    def _off_link(t: dict | None) -> dict | None:
        """The stream a song played off another device's link goes on as once that is gone: the one
        it was sent with (`then`), else the song by its names. None for any other row."""
        if not t or t.get("stream") or not (t.get("lan") or _is_link(t)):
            return None

        then = t.get("then")

        if isinstance(then, dict) and then.get("stream"):
            return then

        if not t.get("title"):
            return None

        return {"stream": True, "title": t["title"], "artist": t.get("artist", ""), "album": t.get("album", ""),
                "art": t.get("art", ""), "ms": t.get("ms") or 0, "spotify": "", "uri": "",
                "yt": t.get("yt", ""), "isrc": t.get("isrc", "")}

    @staticmethod
    def _stream_instead(t: dict, then: dict) -> None:
        """The same row of the queue, a stream from now on."""
        kept = {k: t[k] for k in ("_auto", "_reached") if k in t}

        t.clear()
        t.update({**then, **kept})

    def _switch(self, got: dict) -> None:
        """Onto a fresh link, at the place the dropped one had played up to."""
        with self._lock:
            if self._resume_at is None:
                self._resume_at = self._heard

        self._resume_src = QUrl(SR.wrap(got["url"]))

        self.player.setSource(self._resume_src)
        self.player.play()
        self._tick.start()
        self._sample()

    @property
    def current(self) -> dict | None:
        return self.queue[self.idx] if 0 <= self.idx < len(self.queue) else None

    def loaded_url(self) -> str:
        """The http(s) link the current song is playing from (a stream), or ""."""
        try:
            u = self.player.source().toString() if self.player is not None else ""
        except Exception:                                   # noqa: BLE001
            return ""

        u = SR.unwrap(u)

        return u if u.startswith(("http://", "https://")) else ""

    def quality(self) -> dict:
        """What the song playing really is (sound_quality), {} where nothing says."""
        t = self.current

        if t is None:
            return {}

        if t.get("path"):
            return t.get("q") or SQ.look(t["path"])

        kept = self.heard_path()

        return SQ.look(kept) if kept else SQ.of_link(self.loaded_url())

    def heard_path(self) -> str:
        """The kept file the current stream plays from (heard_store), or ""."""
        t = self.current

        try:
            src = self.player.source() if self.player is not None else None
        except Exception:                                   # noqa: BLE001
            return ""

        return src.toLocalFile() if src is not None and src.isLocalFile() and t and t.get("stream") else ""

    def _heard_file(self, t: dict, touch: bool = True) -> tuple[str | None, dict | None]:
        """(kept file, its pick) for a stream already heard, else (None, None): no lookup needed."""
        if (self.store is None or self.resolver is None or not t.get("stream")
                or (self.keep_cap is not None and self.keep_cap() <= 0)):
            return None, None

        if t.get("kept") and (path := self.store.path(t["kept"], (), touch)):   # that copy, as picked (offline_songs)
            saved = self.resolver.ids.get(self.resolver.key(t)) or {}

            return path, {"yt": t["kept"], "spotify": self.resolver.spotify_of(t), "meta": saved.get("meta") or {},
                          "lens": ()}

        pick = self.resolver.pick_of(t)
        path = self.store.path(pick["yt"], pick["lens"], touch) if pick else None

        if path:
            return path, pick

        if pick := self.resolver.pick_like(t, self.store.filed(self.resolver.key(t))):
            if path := self.store.path(pick["yt"], pick["lens"], touch):
                return path, pick

        for src in self.resolver.plugin_sources() or ():   # a plugin's copy, kept under its own id
            if path := self.store.path(HS.plug_key(src, self.resolver.key(t)), (), touch):
                saved = self.resolver.ids.get(self.resolver.key(t)) or {}

                return path, {"yt": "", "spotify": self.resolver.spotify_of(t), "meta": saved.get("meta") or {},
                              "lens": ()}

        # What its link would play, saved by _fetch_ahead under that id: pick_of leaves a pick that came with
        # another row (a YouTube Music autoplay's), so the file was there and "not on disk" (2026-12-24)
        got = self.resolver.known(t) or {}
        vid = "" if got.get("source") else got.get("yt")         # (a plugin's copy: above)

        if vid and (path := self.store.path(vid, (), touch)):
            return path, {"yt": vid, "spotify": self.resolver.spotify_of(t) or got.get("spotify", ""),
                          "meta": got.get("meta") or {}, "lens": ()}

        return None, None

    def _kept_anyway(self, t: dict) -> bool:
        """No link was to be had for `t`: whether a kept copy of it stands in, which `t` then names. Its pick
        may be due again (an older rule's, one that came with an autoplay row), which YouTube has just refused."""
        vid = self.kept_any(t) if t.get("stream") and self.store is not None else ""

        if not vid or not self._heard_file(dict(t, kept=vid), touch=False)[0]:
            return False                    # (nor one that would not load: asked for here again, round and round)

        t["kept"] = vid

        self._note("local-kept-anyway", vid=vid)
        return True

    def _copy_id(self, t: dict, got: dict | None) -> str:
        """The heard store's id for a resolution: its upload, or the plugin and song it came from."""
        if not got:
            return ""

        if got.get("source"):
            return HS.plug_key(got["source"], self.resolver.key(t))

        return got.get("yt") or ""

    def _want(self, t: dict) -> None:
        """A stream's link resolved ahead, unless it is kept: then only its Spotify id."""
        if self._heard_file(t, touch=False)[0]:
            self.resolver.look_spotify(t)
        else:
            self.resolver.want(t, ahead=True)

    def _keep_heard(self) -> None:
        """The song playing from a link, past HEARD_AFTER: saved whole for next time."""
        t = self.current

        if t is None or self._kept_for is t or not t.get("stream") or self.resolver is None:
            return

        self._kept_for = t
        cap = self.keep_cap() if self.keep_cap is not None else HS.cap_of(HS.DEFAULT)

        self.store.shed(cap)

        url, got = self.loaded_url(), self.resolver.known(t)

        if cap > 0 and url and got and got.get("url") == url:
            self.store.keep(self._copy_id(t, got), url, got.get("len") or 0.0, cap,
                            self.card_of(t) if self.card_of is not None else None)

    def playing(self) -> bool:
        return self._snap[2]

    def paused_for(self) -> float:
        """How long it has sat paused after playing; 0 while loading or before it first plays."""
        if self.loading or self._paused_at is None:
            return 0.0

        return _mono() - self._paused_at

    def _starts(self) -> None:
        """Play was asked for by hand (not one song following another): followed from here, and
        whoever else plays is paused. No longer "long paused" either: a restored song takes a moment
        to load, and Spotify playing on took the window back meanwhile, so both played (2026-12-15)."""
        self._paused_at = None
        self.active = True

        if self.starting is not None:
            self.starting()
