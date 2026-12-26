"""Sing: the voice turned down in the song playing."""

from __future__ import annotations

from PyQt6.QtCore import QTimer, QUrl

from music import heard_store as HS
from .tags import _mono


class Singing:
    """Sing: the voice turned down in the song playing."""

    def _sing_src(self, t: dict | None) -> str:
        """The file `t` plays from on this computer (its own, or the kept one), or ""."""
        return self._file_of(t)

    def _sing_fits(self, local: bool) -> bool:
        """Can the Sing player play the song: a file here, at 1x, on this computer."""
        return bool(local and self.sing_on and self.sing is not None and self.cast is None and self.rate == 1.0)

    def _sing_pick(self, src: QUrl) -> None:
        """A song is about to load: onto the Sing player when it can play `src`, else off it."""
        want = self._sing_fits(src.isLocalFile())

        if self.sing_on:
            # Which player the song is heard on, and what decided it: "Sing on but not heard"
            # (2026-12-08) left nothing in the log to tell why.
            self._note("local-sing-pick", sing=want, file=src.isLocalFile(), ready=self.sing is not None,
                       cast=self.cast is not None, rate=self.rate)

        if want == (self._sing_pair is not None and self.player is self._sing_pair[0]):
            return

        try:
            self._stop()
        except Exception:                                   # noqa: BLE001
            pass

        if want:
            self._sing_make()

            self._whole_pair = (self.player, self.out)
            self.player, self.out = self._sing_pair
        else:
            self._sing_pair[0].setSource(QUrl())            # its samples let go

            (self.player, self.out), self._whole_pair = self._whole_pair, None

            self.player.setPlaybackRate(self.rate)

        self._apply_volume()

    def _sing_new(self) -> tuple:
        """A Sing player and its output; like _pair, its signals count only while it plays the song."""
        from sound import sing as SG

        sp = SG.SingPlayer(self.sing.voice, parent=self)

        sp.set_fx(self.fx if self.fx_on else None)      # the Stereo Enhancer, after the vocal

        sp.hint = self.sing.hint
        sp.follow = self.sing.follow

        sp.mediaStatusChanged.connect(lambda st, pl=sp: pl is self.player and self._status(st))
        sp.playbackStateChanged.connect(lambda _s, pl=sp: pl is self.player and self._sample())
        sp.positionChanged.connect(lambda _p, pl=sp: pl is self.player and self._sample())
        sp.positionChanged.connect(lambda p, pl=sp: self._marks.__setitem__(pl, (p / 1000.0, _mono())))
        sp.no_output.connect(lambda what, secs, pl=sp: pl is self.player and self._no_output(what, secs))
        sp._key_bad.connect(lambda why, pl=sp: pl is self.player and self._key_lost(why))
        sp._gap.connect(lambda late, gap, was, now: self._note(
            "sing-gap", late=late, silent=gap, queue=was, queue_now=now))
        sp.errorOccurred.connect(lambda err, why, pl=sp: self._error(err, why) if pl is self.player
                                 else self._next_lost(pl))
        return sp, sp.out

    def _sing_make(self, spare: bool = False):
        """The Sing player (`spare`: the second one, for a fade between two sung songs), made the
        first time, at the set level."""
        from sound import sing as SG

        if self._sing_pair is None:
            self._sing_pair = self._sing_new()

        if spare and self._sing_spare is None:
            self._sing_spare = self._sing_new()

        sp = (self._sing_spare if spare else self._sing_pair)[0]
        sp.keep = SG.gain(self.sing_pct / 100.0)

        return sp

    def _is_sing(self, pl) -> bool:
        return any(p is not None and p[0] is pl for p in (self._sing_pair, self._sing_spare))

    def set_sing(self, on: bool, pct: int) -> None:
        """Settings ▸ Home ▸ Sing and its vocal level. The level moves as it plays; turning Sing
        on or off reloads the song where it is, onto the Sing player or off it."""
        from sound import sing as SG

        on, pct = bool(on) and self.sing is not None, max(0, min(100, int(pct)))
        was = self.sing_pct
        flipped, self.sing_on, self.sing_pct = on != self.sing_on, on, pct

        for p in (self._sing_pair, self._sing_spare):
            if p is not None:
                p[0].keep = SG.gain(pct / 100.0)

        if on and not flipped and pct != was:
            # heard: the Sing player is the one sounding; active: this machine plays at all
            self._note("local-sing-level", pct=pct, was=was, active=bool(self.active),
                       heard=self._sing_pair is not None and self.player is self._sing_pair[0])

        if flipped:
            self._note("local-sing", on=on, pct=pct, active=bool(self.active))
            self._blend_drop("sing")
            self._sing_apply()
            self._sing_want(say=True)
            self._sing_off_soon(not on)

    SING_OFF_WAIT = 10000    # ms Sing stays off before its split stops: off and straight back on keeps it going

    def _sing_off_soon(self, off: bool) -> None:
        if self._sing_off is None:
            self._sing_off = QTimer(self, singleShot=True, interval=self.SING_OFF_WAIT)

            self._sing_off.timeout.connect(self._sing_let_go)

        if off:
            self._sing_off.start()
        else:
            self._sing_off.stop()

    def _sing_let_go(self) -> None:
        """Sing has stayed off: its split stopped (sing.Separator.let_go) and the Sing players'
        songs and vocals let go. Turning it off only moved the song to the plain player: the
        split went on through that song and the next one, and the stopped Sing player kept its
        song and vocal (~45 MB each) until the quit (2026-12-10)."""
        if self.sing_on or self.sing is None:
            return

        stopped = self.sing.let_go()
        b = self._blend
        busy = [self.player] + ([x[0] for x in (b.get("come"), b.get("gone")) if x] if b else [])
        freed = 0

        for p in (self._sing_pair, self._sing_spare):
            # Not one still sounding: a song cued while Sing went off is moved off it as it loads.
            if p is not None and not any(p[0] is x for x in busy):
                freed += p[0].pcm is not None or p[0]._warm[1] is not None
                p[0].setSource(QUrl())      # its song, its vocal and any song decoded ahead let go

        self._note("local-sing-let-go", split_stopped=stopped, players_freed=freed)

    def _sing_apply(self, warm: bool = True) -> None:
        """The song playing, reloaded where it is when it should be on the other player. Onto the
        Sing player it is decoded first while the plain one plays on, so the sound does not stop."""
        if self.player is None or self._cued or self.current is None or self.loading is not None:
            return

        src = self._sing_src(self.current)
        want = self._sing_fits(bool(src))

        if want == (self._sing_pair is not None and self.player is self._sing_pair[0]):
            return

        if want and warm:
            t = self.current

            self._sing_make().warm(src, lambda: self.current is t and self._sing_apply(warm=False))
            return

        self._swap_player((self.player, self.out), "sing")

    SING_AHEAD_WAIT = 3000   # ms after the next link resolves before it is saved (fresh links 403 at first)

    def _sing_ahead(self) -> None:
        """Sing on: the next stream saved now from its resolved link, so its vocal is split
        before it plays and it starts on the Sing player."""
        if not self.sing_on or self.store is None or self.resolver is None or not 0 <= self.idx + 1 < len(self.queue):
            return

        t = self.queue[self.idx + 1]

        if not t.get("stream") or self._file_of(t):
            return

        cap = self.keep_cap() if self.keep_cap is not None else HS.cap_of(HS.DEFAULT)
        got = self.resolver.known(t)

        if cap > 0 and got and got.get("url") and self._copy_id(t, got):
            self._note("local-sing-ahead", song=t.get("title", "")[:40])
            self.store.keep(self._copy_id(t, got), got["url"], got.get("len") or 0.0, cap)

    AHEAD_WAIT = 3000        # ms after a link resolves before its song is fetched (fresh links 403 at first)

    AHEAD_AFTER = 8.0        # s into a song before the next ones are fetched: its own start comes first

    def _fetch_ahead(self) -> None:
        """The next songs (Fetch songs ahead) saved whole into the heard store from their
        resolved links, so they start from disk; a plugin's audio is kept under its own id."""
        n = self.ahead_n() if self.ahead_n is not None else 0

        if n <= 0 or self.store is None or self.resolver is None or self.current is None:
            return

        cap = self.keep_cap() if self.keep_cap is not None else HS.cap_of(HS.DEFAULT)

        if cap <= 0 or (getattr(self.resolver, "off", None) is not None and self.resolver.off()):
            return

        wait = self.AHEAD_AFTER - (_mono() - self._changed_at)

        if wait > 0:
            QTimer.singleShot(int(wait * 1000) + 50, self._fetch_ahead)
            return

        for t in self.queue[self.idx + 1:self.idx + 1 + n]:
            if not t.get("stream") or self.file_of(t) or self._heard_file(t)[0]:
                continue                     # (marked played: the store sheds the longest unheard, maybe this one)

            got = self.resolver.known(t)
            vid = self._copy_id(t, got)

            if vid and str(got.get("url") or "").startswith("https://"):
                self._note("local-ahead", song=t.get("title", "")[:40], plugin=bool(got.get("source")))
                self.store.keep(vid, got["url"], got.get("len") or 0.0, cap,
                                self.card_of(t) if self.card_of is not None else None)

    def _sing_want(self, say: bool = False) -> None:
        """This song's vocal, and the next one's, asked for. `say`: tell the listener what it waits on."""
        if not self.sing_on or self.sing is None:
            return

        from sound import sing as SG

        src = self._sing_src(self.current)

        if src:
            self.sing.want(src, first=True, frame=int(self._snap[0] * SG.SR))
        elif say and self.current is not None and not self._cued:
            self.sing_said.emit("Sing: " + ("streamed songs need Keep heard songs on"
                                            if self.keep_cap is not None and self.keep_cap() <= 0 else
                                            "fetching this song…"))

        if src and self.rate != 1.0 and say:
            self.sing_said.emit("Sing waits for 1x speed")

        if 0 <= self.idx + 1 < len(self.queue):
            nxt = self._sing_src(self.queue[self.idx + 1])

            if nxt:
                self.sing.want(nxt)
            else:
                self._sing_ahead()

    def sing_ready(self, _src: str) -> None:
        """A song's vocal is whole: the next one's turn."""
        self._sing_want()

    def sing_failed(self, src: str, why: str) -> None:
        from sound import sing as SG

        if self.sing_on and src == SG.same_path(self._sing_src(self.current)):
            self.sing_said.emit(f"Sing: {why}")

    def sing_close(self) -> None:
        """At quit: the players with threads of their own (Sing's, the gapless one's) stopped."""
        for p in (self._sing_pair, self._sing_spare, self._gap_pair):
            if p is not None:
                p[0].close()
