"""The song's own sound, for the visualiser."""

from __future__ import annotations

from ..defaults import DEVICE_APP


class LiveSound:
    """The song's own sound, for the visualiser."""

    def on_beat(self, tid: str, data) -> None:
        if tid != self.clock.tid or self.beat.own:     # ours is of the audio itself
            return

        if not self.beat.load(data or {}, self.clock.meta.get("length", 0.0)):
            if not self.beat.live:
                self.beat.clear()

        self.measure_offset()

    def steer_live_audio(self) -> None:
        """Hear the song while the visualiser or halo wants an analysis that
        Spotify has not given; see live_audio."""
        mine = getattr(self.clock.io, "mine", lambda: False)()

        if mine:
            self.steer_own_offset()

        if mine and bool(self.viz or self.art_halo) and self.kept("viz"):
            self.own_analysis()

        want = (bool(self.viz or self.art_halo) and self.kept("viz")
                and self.clock.status == "Playing" and self.showing()
                and not (self.beat.segs and not self.beat.live))
        video = not mine and self.clock.status == "Playing" and self._mv_hearing()   # the music video's
        ear = not mine and self._recog_listen
        self.live_audio.analyse = want                                                # sound map, heard
        self.live_audio.raw = self._mv_feed if video else None

        if not ear and self.live_audio.ear is not None:
            self.ear.clear()

        self.live_audio.ear = self.ear.feed if ear else None

        if not want and not video and not ear:
            self.live_audio.want(None)
        elif mine:
            if self.local_player.cast is None:       # a cast device's sound is not ours to tap
                self.live_audio.want("mine", player=self.local_player.player)
        else:
            self.live_audio.want("mixer", getattr(self.clock.io, "app", DEVICE_APP))

    def own_source(self) -> str:
        """The file or stream URL our own player is playing, or ""."""
        player = getattr(getattr(self, "local_player", None), "player", None)

        if player is None:
            return ""

        url = player.source()

        return url.toLocalFile() if url.isLocalFile() else url.toString()

    def own_analysis(self) -> None:
        """Our own player has the song itself: analyse all of it once, and put
        it back after a track change clears the Beat."""
        src = self.own_source()

        if not src:
            return

        got = self._own_beats.get(src)

        if got is None:
            self._own_beats[src] = {}

            while len(self._own_beats) > 3:
                self._own_beats.popitem(last=False)

            self.live_audio.whole(src)
        elif got and not self.beat.own:
            if self.beat.load(got, self.clock.meta.get("length", 0.0)):
                self.beat.own = True

    def on_analysed(self, src: str, data) -> None:
        if src not in self._own_beats:
            return

        if data is None:                        # skipped past before it was done: asked again on a return
            if not self._own_beats.get(src):
                self._own_beats.pop(src, None)
                if src == self.own_source():    # back on it already (A, B, A): ask for it now
                    self.own_analysis()

            return

        self._own_beats[src] = data or {}       # {} stays: not asked again

        if data and src == self.own_source():
            self.beat.own = False

            self.own_analysis()

    def beat_energy(self) -> float:
        if not self.beat_scale or self.calm or self.drag_frac is not None:
            return 0.0

        if self.clock.status != "Playing" and getattr(self.args, "freeze", None) is None:
            return 0.0

        return self.beat.energy(self.position()) * self.beat_scale
