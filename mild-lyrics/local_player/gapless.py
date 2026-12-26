"""Songs joined on one output, and the effects only it has."""

from __future__ import annotations

from PyQt6.QtCore import QUrl

from sound import bibby as BB
from .tags import _mono, BLEND_LOAD


class Gapless:
    """Songs joined on one output, and the effects only it has."""

    def _engine(self) -> bool:
        """Sound only the gapless player has is on: headphone sound (ffmpeg's filters), the
        Stereo Enhancer (enhancer.Chain on its samples), each song at its own rate (pw_out), another
        key, or another speed in Bibby. It then plays everything, crossfades too (one engine, 12-13);
        else only gapless joins at 1x, and Qt's player stretches."""
        return (self.space != "off" or self.fx_on or self.native or bool(self.key)
                or (self.rate != 1.0 and BB.on()))

    def _gap_fits(self, src: QUrl) -> bool:
        """Can the gapless player (gapless_player) play `src`: on this computer, not a song for the
        Sing player, ffmpeg here to decode with, and either headphone sound or the enhancer on
        (any crossfade, any speed ffmpeg can stretch to), or gapless on with crossfade off at 1x.
        Two players left tens of ms at each join, both songs or neither (2026-12-08); it leaves none."""
        if not self.gap_one or self.cast is not None:
            return False

        import gapless_player as GP

        if self._engine():
            if (self.rate != 1.0 or self.key) and not GP.stretcher():
                return False
        elif not (self.gapless and self.fade_s <= 0 and self.rate == 1.0):
            return False

        if src is None or src.isEmpty() or self._sing_fits(src.isLocalFile()):
            return False

        return not GP.usable()

    def _gap_new(self) -> tuple:
        """The gapless player and its output; like _pair, its signals count only while it plays the song."""
        import gapless_player as GP

        gp = GP.GaplessPlayer(self)

        gp.set_space(self.space)
        gp.set_native(self.native)
        gp.set_fx(self.fx if self.fx_on else None)
        gp.fade_began.connect(lambda n, pl=gp: pl is self.player and self._gap_faded(n))
        gp.fx_failed.connect(lambda why: self._note("local-fx-failed", why=why))
        gp.native_failed.connect(lambda why: self._note("local-native-failed", why=why[:160]))
        if self.out is not None and not self._is_sing(self.player) and self.cast is None:
            gp.dev = self.out.device()          # where the plain player plays

        gp.mediaStatusChanged.connect(lambda st, pl=gp: pl is self.player and self._status(st))
        gp.playbackStateChanged.connect(lambda _s, pl=gp: pl is self.player and self._sample())
        gp.positionChanged.connect(lambda _p, pl=gp: pl is self.player and self._sample())
        gp.errorOccurred.connect(lambda err, why, pl=gp: pl is self.player and self._error(err, why))
        gp.advanced.connect(lambda url, pl=gp: pl is self.player and self._gap_on(url))
        gp.next_failed.connect(self._gap_next_lost)
        gp.gap.connect(lambda late, gap, was, now: self._note(
            "local-gap-late", late=late, silent=gap, queue=was, queue_now=now))
        gp.stuck.connect(lambda why, at, tries: self._note("local-gap-stuck", why=why, at=at, tries=tries))
        gp.no_output.connect(lambda what, secs, pl=gp: pl is self.player and self._no_output(what, secs))
        return gp, GP.GaplessOut(gp)

    def _no_output(self, what: str, secs: float) -> None:
        """No sound output would open (a headset gone, the next one not there yet): the song waits
        in the player, which tries again by itself, so nothing is fetched anew. Given up on, it is
        paused where it was and Play tries once more."""
        self._note("local-no-output", what=what, after=secs)
        if what == "gave up":
            self.failed.emit("no sound output would open, so it is paused")

    def _gap_pick(self, src: QUrl) -> None:
        """A song is about to load: onto the gapless player when it fits, off it when not. Not
        from the Sing player: _sing_pick moves off that first."""
        want = self._gap_fits(src)
        on = self._gap_pair is not None and self.player is self._gap_pair[0]

        if want == on or (want and (self._is_sing(self.player) or self.cast is not None)):
            return

        try:
            self._stop()
        except Exception:                                   # noqa: BLE001
            pass

        if want:
            if self._gap_pair is None:
                self._gap_pair = self._gap_new()

            self._gap_whole = (self.player, self.out)
            self.player, self.out = self._gap_pair

            self._gap_whole[0].setSource(QUrl())            # its stream let go
            self.player.setPlaybackRate(self.rate)
        else:
            self._gap_pair[0].setSource(QUrl())             # its ffmpeg let go

            (self.player, self.out), self._gap_whole = self._gap_whole or self._pair(), None

            self.player.setPlaybackRate(self.rate)

        self._gap_next = None

        self._note("local-gap-one", on=want)
        self._apply_volume()

    def _gap_leave(self, why: str) -> None:
        """Off the gapless player mid-song (the speed changed): onto the plain one, where it was."""
        if self._gap_pair is None or self.player is not self._gap_pair[0]:
            return

        gp, pair = self.player, self._gap_whole or self._pair()
        self._gap_whole, self._gap_next = None, None

        self._note("local-gap-one", on=False, why=why)
        pair[0].setPlaybackRate(self.rate)              # it still has the speed it was left at
        self._swap_player(pair, why)
        gp.setSource(QUrl())

    def set_space(self, mode: str) -> None:
        """Headphone sound (gapless_player.SPACES): onto the gapless player, or off it, as the
        gapless setting moves it; the song decoded again through it where it is."""
        self.space = mode

        if self._gap_pair is not None:
            self._gap_pair[0].set_space(mode)

        self.gap_recheck()

    def set_stretch(self, name: str) -> None:
        """What other speeds and keys go through (bibby.ENGINES); the song playing at one goes on in it."""
        if not BB.use(name) or (self.rate == 1.0 and not self.key):
            return

        self._note("local-stretch", engine=name, why=BB.why())

        if hasattr(self.player, "restretch"):
            self.player.restretch()

        self.gap_recheck()

    def set_native(self, on: bool) -> None:
        """Exclusive mode (pw_out, Linux with PipeWire): onto the gapless player, or off it."""
        import gapless_player as GP

        on = bool(on) and GP.NATIVE.usable()

        if on == self.native:
            return

        self.native = on

        if self._gap_pair is not None:
            self._gap_pair[0].set_native(on)

        self.gap_recheck()

    def set_fx(self, state) -> None:
        """The Stereo Enhancer (enhancer.State; None or not on: off). On or off moves the song onto
        the gapless player or off it, where it is; a change while on is heard at once."""
        on = state is not None and bool(state.on)
        self.fx = state
        was, self.fx_on = self.fx_on, on

        if on:
            import gapless_player as GP
            from sound import enhancer

            enhancer.prewarm()
            GP.prewarm()                    # the stretcher looked for, for other speeds

        if self._gap_pair is not None:
            self._gap_pair[0].set_fx(state if on else None)

        for pair in (self._sing_pair, self._sing_spare):
            if pair is not None:
                pair[0].set_fx(state if on else None)

        if self.cast is not None and hasattr(self.player, "set_fx"):
            self.player.set_fx(state if on else None)      # rendered for the speaker

        if was != on:
            self._note("local-fx", on=on)
            self.gap_recheck()

    def fx_heard(self) -> str:
        """"" when the enhancer is heard now; else why not (for the toolbar and the Sound page)."""
        if not self.fx_on:
            return "off"

        if self.cast is not None:
            return "on the speaker"

        if self._is_sing(self.player):
            return "" if self.player.fx_heard() else "starting"

        if self._gap_pair is None or self.player is not self._gap_pair[0]:
            import gapless_player as GP

            if GP.usable():
                return "needs ffmpeg"

            if self.rate != 1.0 and not GP.stretcher():
                return "this speed needs ffmpeg's rubberband or atempo"

            return "not playing"

        return "" if self._gap_pair[0].fx_heard() else "starting"

    def fx_stats(self) -> dict:
        gp = self._gap_pair[0] if self._gap_pair is not None else None

        return gp.fx_stats() if gp is not None and self.player is gp else {}

    def _gap_faded(self, n: float) -> None:
        """The gapless player began a crossfade of `n` seconds of sound."""
        self.last_fade = {"n": round(n, 1), "why": self._fade_kind, "at": _mono(),
                          "title": str(((self._gap_next or (None,))[0] or {}).get("title") or "")[:60],
                          "skip": (self._gap_next or (0,) * 6)[5]}

        if self._gap_next is not None and self.player.feed.fade_by is not None:
            self._cross = {"t": self._gap_next[0], "by": self.player.feed.fade_by, "sure": True, "over": False}

        self._note("local-fade", over=round(n, 2), one_output=True,
                   **({"smart": self._fade_kind} if self.fade_smart else {}))
        self.changed.emit()

    def space_heard(self) -> bool:
        """Is headphone sound heard now: on, and the song on the player that has it."""
        return (self.space != "off" and self._gap_pair is not None
                and self.player is self._gap_pair[0])

    def gap_recheck(self) -> None:
        """Crossfade or gapless changed in the settings: the song playing moves onto the gapless
        player, or off it, where it is (as Sing's switch does). It used to wait for a song to load
        fresh, and songs that go on by themselves on two players never do: crossfade on and off
        again left every join after on two players (their log, 2026-12-09)."""
        if self.player is None or self._cued or self.current is None or self.loading is not None:
            return

        if self._is_sing(self.player) or self.cast is not None:
            return                           # those players' own rules: _load picks at the next song

        on = self._gap_pair is not None and self.player is self._gap_pair[0]
        src = self.player.source()
        want = not src.isEmpty() and self._gap_fits(src)

        if want == on:
            return

        if not want:
            self._gap_leave("the crossfade or gapless setting changed")
            return

        if self._gap_pair is None:
            self._gap_pair = self._gap_new()

        plain = (self.player, self.out)

        self._note("local-gap-one", on=True, why="the crossfade or gapless setting changed")
        self._gap_pair[0].setPlaybackRate(self.rate)    # before it loads: decoded at this speed
        self._swap_player(self._gap_pair, "the crossfade or gapless setting changed")

        self._gap_whole, self._gap_next = plain, None

        plain[0].setSource(QUrl())                      # its stream let go

    def _gap_watch(self, left: float) -> None:
        """The gapless player plays: the next song named to it BLEND_LOAD before this one ends,
        to be written straight after its last sample; or named no more (the queue, repeat,
        sleep or the settings changed: this song then ends and the next loads as before)."""
        pl, nxt = self.player, None
        fade = cut = skip = 0.0

        if self.fade_s > 0:                  # one engine: crossfaded on this output
            fade, cut = self._fade_for()
            skip = self._fade_skip if self.fade_smart else 0.0

        if left <= BLEND_LOAD + fade + cut / self.rate and (self.gapless or fade > 0):
            nxt = self._next_src()
            was = self._gap_next

            if (nxt is None and was is not None
                    and (self._seek is not None or self._resume_at is not None or self._refetch is not None)
                    and self.idx + 1 < len(self.queue) and self.queue[self.idx + 1] is was[0]
                    and not self.stop_after and self.repeat != "one"):
                return                       # a seek or a fresh link under way: what was named stands

            if nxt is not None and not self._gap_fits(nxt[1]):
                nxt = None                   # one for the Sing player

        if nxt is None:
            if self._gap_next is not None:
                self._gap_next = None

                pl.set_next(None)
                self._note("local-gap-next", song="")

            return

        vol = self._base(self._cut_of(nxt[0]))
        was = self._gap_next

        if (was is not None and was[0] is nxt[0] and was[1] == nxt[1] and abs(was[2] - vol) < 1e-4
                and abs(was[3] - fade) < 0.05 and abs(was[4] - cut) < 0.05 and abs(was[5] - skip) < 0.05):
            return

        self._gap_next = (nxt[0], nxt[1], vol, fade, cut, skip)

        pl.set_next(nxt[1], vol, fade=fade, cut=cut, skip=skip)
        if was is None or was[0] is not nxt[0]:
            self._note("local-gap-next", left=round(left, 2), song=nxt[0].get("title", "")[:40])

    def _gap_on(self, url: QUrl) -> None:
        """The gapless player went on into the song named next: the queue moves on with it, as at
        a song's end, with nothing to load. One it should no longer have gone on to (the queue,
        repeat or sleep changed in its last moments) gives way to what the queue says."""
        nx, self._gap_next = self._gap_next, None

        if (nx is None or url != nx[1] or self._cued or self.idx + 1 >= len(self.queue)
                or self.queue[self.idx + 1] is not nx[0] or self.stop_after or self.repeat == "one"):
            self._note("local-gap-wrong", named=nx is not None, sleep=self.stop_after, repeat=self.repeat)
            if self.repeat == "one" and not self.stop_after:
                self._load()                 # this song again, from the top
            else:
                self.step(1, ended=True)

            return

        if self.log is not None:
            self._note("local-step", d=1, ended=True, at=self.idx, of=len(self.queue),
                       song=(self.current or {}).get("title", "")[:40], caller="gapless")

        self._by_skip, self.last_step, self._resume_at = False, 1, None

        if nx[3] > 0 and self.player.feed.fade_by is not None:
            self._cross = {"t": nx[0], "by": self.player.feed.fade_by, "sure": True, "over": True}

        self.idx += 1

        self._cut = self._cut_of(nx[0])

        self._apply_gain()
        self._load(already=url)
