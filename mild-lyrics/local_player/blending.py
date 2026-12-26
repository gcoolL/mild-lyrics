"""The crossfade: when it starts, how long, and the two songs' levels."""

from __future__ import annotations

import math
import statistics

from PyQt6.QtCore import Qt, QTimer, QUrl

from online import stream_relay as SR
from sound import mixer_volume as MV
from .tags import (
    _mono, _own_url, BLEND_AGAIN, BLEND_GIVEN_UP, BLEND_LOAD, BLEND_STEP, FILES_KEPT, GAP_LEAD, GAP_LOOK,
    LEVEL_MOST, LEVEL_TARGET, TURN_S,
)


class Blending:
    """The crossfade: when it starts, how long, and the two songs' levels."""

    def _next_src(self):
        """(next track, where it plays from) when that is known this moment, else None."""
        if (self.cast is not None or self.idx + 1 >= len(self.queue) or self.repeat == "one"
                or self.stop_after or self._cued
                or self._refetch is not None or self._resume_at is not None or self._seek is not None
                or (self.can_blend is not None and not self.can_blend())):
            return None

        if not self._ready(self.idx + 1):
            return None

        t = self.queue[self.idx + 1]
        src = self._src_of(t)

        return None if src is None or self._next_held(t, src) else (t, src)

    def _src_of(self, t: dict) -> QUrl | None:
        """Where a queued song would play from this moment, None while no link is known."""
        if not t.get("stream"):
            return _own_url(t) if t.get("path") else None

        if here := self._file_of(t):
            return QUrl.fromLocalFile(here)

        got = self.resolver.known(t) if self.resolver is not None else None

        return QUrl(SR.wrap(got["url"])) if got else None

    # A next song that will not load was put on the spare again at every look, 167 times in one
    # song's last seconds (2026-12-24): now once more after a pause, then it waits for its turn.
    def _next_lost(self, pl) -> None:
        """The spare could not load the next song."""
        b = self._blend

        self._blend_drop("the next song would not load")
        if b is not None and not b["swapped"] and pl is b["come"][0]:
            self._next_bad(b["t"], b["src"])

    def _gap_next_lost(self, why: str) -> None:
        """The gapless player could not load the song named next."""
        nx, self._gap_next = self._gap_next, None

        self._note("local-gap-next-failed", why=why)
        if nx is not None:
            self._next_bad(nx[0], nx[1])

    def _next_bad(self, t: dict, src: QUrl) -> None:
        was, now = self._bad_next, _mono()
        again = was is not None and was[0] is t and was[1] == src and now - was[3] < BLEND_GIVEN_UP
        self._bad_next = (t, QUrl(src), was[2] + 1 if again else 1, now)
        then = self._off_link(t) if again else None

        if then is not None and self.resolver is not None and not (
                0 <= self.idx < len(self.queue) and self.queue[self.idx] is t):
            self._note("local-lan-lost", why="the next song would not load", ahead=True)
            self._stream_instead(t, then)       # its device is gone: looked for now, not at its turn
            self._prefetch_quiet()

    def _next_held(self, t: dict, src: QUrl) -> bool:
        """Whether the next song failed to load from `src` too lately, or too often, to try it again."""
        bad = self._bad_next

        return (bad is not None and bad[0] is t and bad[1] == src
                and _mono() - bad[3] < (BLEND_AGAIN if bad[2] < 2 else BLEND_GIVEN_UP))

    def _loudness(self, t: dict | None) -> float | None:
        """A song's loudness in dB: Deezer's (`level`), else measured from its file on disk
        (`measure`): an own file, or a stream once kept. None while neither is known. Songs
        Deezer had no loudness for were not turned down at all, 3-6 dB over the songs around
        them (2026-12-08)."""
        if t is None or self.level is None:
            return None

        g = self.level(t)

        if g is None and self.measure is not None:
            f = self._file_of(t)
            g = self.measure(f) if f else None

        return g

    def _cut_of(self, t: dict) -> float:
        g = self._loudness(t)

        return 0.0 if g is None else min(0.0, max(LEVEL_MOST, LEVEL_TARGET - g))

    def _file_of(self, t: dict | None) -> str:
        """The file on disk a song plays from, or "": its own; for a stream, yours or a download that is
        that song (as _load takes it), else its kept copy. For the song playing, the one it plays from."""
        if not t:
            return ""

        if not t.get("stream"):
            return t.get("path") or ""

        # Asked for both songs at every reading, each time names compared and disks asked: kept a moment
        on = self.player.source().toLocalFile() if t is self.current and self.player is not None else None
        now, rev, had = _mono(), (getattr(self.store, "rev", 0), on), self._files.get(id(t))

        if had is not None and had[0] is t and had[1] == rev and 0.0 <= now - had[2] < FILES_KEPT:
            return had[3]

        kept, own = self._heard_file(t, touch=False)[0] or "", (self.file_of(t) or {}).get("path") or ""
        # a download can land while its song plays from the kept copy or its link
        got = kept or own if on is not None and on != own else own or kept

        if len(self._files) > 8:
            self._files.clear()

        self._files[id(t)] = (t, rev, now, got)

        return got

    def _fade_for(self) -> tuple[float, float]:
        """(seconds the coming crossfade lasts, seconds of this song's end left out of it)."""
        self._fade_kind, self._fade_skip = "", 0.0

        if not (self.fade_smart and self.fade_s > 0 and self.edges is not None) \
                or self.idx + 1 >= len(self.queue):
            return self.fade_s, 0.0

        from sound import smart_fade as SF

        a, b = self._file_of(self.current), self._file_of(self.queue[self.idx + 1])

        if not a or not b:
            self._fade_kind = "not on disk"

            return self.fade_s, 0.0

        ea, eb = self.edges(a), self.edges(b)
        self._fade_kind, self._fade_skip = SF.kind(ea, eb), SF.lead_in(eb)

        return SF.pick(ea, eb, self.fade_s)

    def fading(self) -> tuple[float, float, str] | None:
        """(seconds long, done 0..1, why) while a crossfade runs, else None; none for a click's quick one."""
        if self._gap_pair is not None and self.player is self._gap_pair[0]:
            f = self.player.fading()

            return (f[0], f[1], self._fade_kind) if f and f[0] > TURN_S else None

        b = self._blend

        if b is None or b["t0"] is None or b["n"] <= TURN_S:
            return None

        return b["n"], max(0.0, min(1.0, (_mono() - b["t0"]) / b["n"])), self._fade_kind

    def crossed(self) -> dict | None:
        """The crossfade under way, or the one that brought this song on: `t` the song faded into,
        `by` how far the clock of the song before is ahead of its own (song seconds, as reading()
        says them), `sure` once both were heard, `over` once it is the song playing."""
        c = self._cross

        return c if c is not None and (self.current is c["t"]) == c["over"] else None

    def crossing(self) -> dict | None:
        """The crossfade this song will end in, as crossed() has it, and `left`: wall seconds until
        it begins. `by` is worked out until both songs are heard. None: none is coming."""
        if self.fade_s <= 0 or self.current is None or self.loading is not None or self._cued or self.no_fade_why():
            return None

        with self._lock:
            pos, at, on, length = self._snap

        if length <= 0:
            return None

        pos += (_mono() - at) * self.rate if on else 0.0

        c = self.crossed()

        if c is not None and not c["over"]:
            return {**c, "left": 0.0}

        said = self._fade_kind, self._fade_skip     # of the crossfade still being heard
        fade, cut = self._fade_for()
        skip = self._fade_skip if self.fade_smart else 0.0
        self._fade_kind, self._fade_skip = said
        begins = length - cut - fade * self.rate

        return {"t": self.queue[self.idx + 1], "by": max(begins, pos) - skip,
                "sure": False, "over": False, "left": (begins - pos) / self.rate}

    def _blend_by(self, b: dict) -> None:
        """Two players: how far the one fading out is ahead of the one coming in, by what each says as
        its position moves; the middle of the last readings, and theirs from the first one in place."""
        old, new = (b["gone"][0], self.player) if b["swapped"] else (self.player, b["come"][0])
        a, c = self._marks.get(old), self._marks.get(new)

        if (a is None or c is None or c[1] <= b["read"] or c[0] < b["skip"] + 0.02
                or abs(c[1] - a[1]) > 0.5 or self._cross is None or self._cross["t"] is not b["t"]):
            return

        b["read"] = c[1]

        b["bys"].append(a[0] + (c[1] - a[1]) * self.rate - self._out_lag(old) - c[0] + self._out_lag(new))
        self._cross.update(by=statistics.median(b["bys"][-15:]), sure=len(b["bys"]) >= 3)

    def no_fade_why(self) -> str:
        """Why the next song would not be crossfaded into, "" when it would."""
        if self.cast is not None:
            return "casting"

        if self.idx + 1 >= len(self.queue):
            return "nothing next"

        if self.repeat == "one":
            return "repeat one"

        if self.stop_after:
            return "stop after this song"

        if self.can_blend is not None and not self.can_blend():
            return "listen along"

        t = self.queue[self.idx + 1]

        if t.get("stream") and not self._file_of(t) and not (
                self.resolver is not None and self.resolver.known(t)):
            return "next song not found in time"

        bad = self._bad_next

        if bad is not None and bad[0] is t and bad[2] >= 2 and (src := self._src_of(t)) and self._next_held(t, src):
            return "next song would not load"

        return ""

    def _blend_watch(self, left: float) -> None:
        """`left` wall seconds of this song remain: load the next on the spare, then start the fade."""
        if self._gap_pair is not None and self.player is self._gap_pair[0]:
            self._gap_watch(left)            # one output: the next song is named to it, no spare
            return

        b = self._blend

        if b is None or b["t0"] is None:
            fade, trim = self._fade_for()

            left -= trim / self.rate            # the silence after the song is not waited out
        else:
            fade = b["n"]

        if b is None:
            if not (fade > 0 or self.gapless) or left > fade + BLEND_LOAD:
                return

            nxt = self._next_src()

            if nxt is None:
                return

            pl, out = self._blend_pair(nxt[1])

            out.setVolume(0.0)
            pl.setPlaybackRate(self.rate)

            b = self._blend = {"t": nxt[0], "src": nxt[1], "t0": None, "n": 0.0, "swapped": False, "skip": 0.0,
                             "come": (pl, out), "gone": None, "bys": [], "read": 0.0}

            self._note("local-blend-load", left=round(left, 2), song=nxt[0].get("title", "")[:40])
            pl.setSource(nxt[1])             # a file that is not there fails in here
            if self._blend is not b:
                return

            pl.pause()                       # loads, and waits at 0:00

        # Files only: a stream waiting at 0:00 was heard ~0.2 s sooner than a file, and starting it
        # GAP_LEAD early had both songs sounding for 0.21 s (2026-12-09, from the speakers).
        if (b["t0"] is None and self.fade_s <= 0 and self.gapless and not b.get("early")
                and left <= GAP_LEAD + GAP_LOOK and b["src"].isLocalFile()):
            b["early"] = True

            QTimer.singleShot(max(0, int((left - GAP_LEAD) * 1000)), Qt.TimerType.PreciseTimer,
                              lambda: self._gap_start(b))

        if b["t0"] is None and self.fade_s > 0 and left <= fade:
            if self.idx + 1 >= len(self.queue) or self.queue[self.idx + 1] is not b["t"] or self._next_src() is None:
                self._blend_drop("the queue changed")
                return

            b["t0"], b["n"] = _mono(), max(0.5, min(fade, left))
            b["skip"] = getattr(self, "_fade_skip", 0.0) if self.fade_smart else 0.0

            if b["skip"] > 0:                    # its leading silence is not faded into (smart_fade.lead_in)
                b["come"][0].setPosition(int(b["skip"] * 1000))

            b["read"] = _mono()
            self._cross = {"t": b["t"], "by": self.player.position() / 1000.0 - b["skip"], "sure": False, "over": False}

            b["come"][0].play()
            self._blend_tick.setInterval(BLEND_STEP)
            self._blend_tick.start()

            self.last_fade = {"n": round(b["n"], 1), "why": self._fade_kind, "at": _mono(),
                              "title": str(b["t"].get("title") or "")[:60], "skip": b["skip"]}

            self._note("local-fade", over=round(b["n"], 2), **({"smart": self._fade_kind} if self.fade_smart else {}),
                       **({"skip": b["skip"]} if b["skip"] else {}))
            self.changed.emit()

    def _gap_start(self, b: dict) -> None:
        """Gapless: the waiting song plays now, GAP_LEAD before this one ends, at its own
        volume. This one plays out; its EndOfMedia hands over as before (_blend_swap)."""
        if (self._blend is not b or b["t0"] is not None or self.player is None
                or self.idx + 1 >= len(self.queue) or self.queue[self.idx + 1] is not b["t"]):
            return

        from PyQt6.QtMultimedia import QMediaPlayer

        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return

        pl, out = b["come"]

        out.setVolume(self._base(self._cut_of(b["t"])))
        pl.play()

        left = (self.player.duration() - self.player.position()) / 1000.0 / self.rate

        self._note("local-gapless", left=round(left, 3))

    def _base(self, cut: float) -> float:
        return self._level() * 10 ** (cut / 20.0) * self._fade

    def _level(self) -> float:
        """Qt's own gain for the bar: 1 while the mixer holds our volume, the
        cubic scale otherwise -- and 0 at 0 either way. A stream the mixer has
        not caught yet (every seek opens a new one, and the desktop gives it
        the volume it remembers for us, after a moment) is then still silent
        under a mute, such as the editor's."""
        if self.volume <= 0.0:
            return 0.0

        return 1.0 if self._gain_one else MV.gain(self.volume)

    def _blend_step(self) -> None:
        """A crossfade's volumes, equal power; the song changes hands half way."""
        b = self._blend

        if b is None or b["t0"] is None:
            self._blend_tick.stop()
            return

        self._turn_waits(b)

        k = max(0.0, min(1.0, (_mono() - b["t0"]) / b["n"]))

        self._blend_by(b)
        if k >= 0.5 and not b["swapped"]:
            if not self._blend_swap():
                return

        out_gone, out_come = (b["gone"][1], self.out) if b["swapped"] else (self.out, b["come"][1])
        cut_gone, cut_come = (b["cut_was"], self._cut) if b["swapped"] else (self._cut, self._cut_of(b["t"]))

        out_gone.setVolume(self._base(cut_gone) * math.cos(k * math.pi / 2))
        out_come.setVolume(self._base(cut_come) * math.sin(k * math.pi / 2))
        if k >= 1.0:
            self._blend = None

            self._blend_tick.stop()
            b["gone"][0].stop()
            b["gone"][0].setSource(QUrl())
            self._apply_gain()

    def _blend_pair(self, src: QUrl) -> tuple:
        """The pair the next song fades in on: a Sing player when Sing can play it (the second
        one if the first is playing), else the plain spare. Two different songs need not be in
        step, so two Sing players at once is fine; two copies of one song is what is not."""
        if self._sing_fits(src is not None and src.isLocalFile()):
            spare = self.player is (self._sing_pair or (None,))[0]

            self._sing_make(spare=spare)
            return self._sing_spare if spare else self._sing_pair

        if self._spare is None:
            self._spare = self._pair()

        return self._spare

    def _blend_hand(self, old: tuple) -> None:
        """After a blend's hand-over, the pairs named for what they are again: `_spare` a plain
        pair not playing, `_sing_pair` the Sing one playing (or to play), `_whole_pair` the plain
        one to go back to while it does."""
        was, now = self._is_sing(old[0]), self._is_sing(self.player)

        if not was and not now:
            self._spare = old
        elif not was:
            self._whole_pair = old
        elif now:
            self._sing_pair, self._sing_spare = self._sing_spare, self._sing_pair
        else:
            self._spare, self._whole_pair = self._whole_pair, None

    def _blend_swap(self, start: bool = False) -> bool:
        """The spare becomes the player and the queue moves on; `start`: it was waiting (gapless)."""
        b = self._blend

        if self.idx + 1 >= len(self.queue) or self.queue[self.idx + 1] is not b["t"]:
            self._blend_drop("the queue changed")
            return False

        b["swapped"], b["cut_was"], b["was"] = True, self._cut, self.current
        b["gone"] = (self.player, self.out)
        self.player, self.out = b["come"]

        self._blend_hand(b["gone"])

        self._by_skip, self.last_step, self._resume_at = False, 1, None

        if self._cross is not None:
            self._cross["over"] = True

        self.idx += 1
        if start:
            self._blend = None

            b["gone"][0].stop()
            b["gone"][0].setSource(QUrl())

            self._cut = self._cut_of(b["t"])

            self._apply_gain()               # it waited at volume 0
            self.player.play()

        self._load(already=b["src"])
        return True

    def _blend_drop(self, why: str = "") -> None:
        """No blend after all: the spare is silenced, the song playing is at its own volume."""
        b, self._blend = self._blend, None

        if self._cross is not None and not self._cross["over"]:
            self._cross = None

        if b is None:
            return

        self._blend_tick.stop()

        idle = b["gone"] if b["swapped"] else b["come"]

        if idle[0] is not self.player:
            idle[0].stop()
            idle[0].setSource(QUrl())

        self._note("local-blend-drop", why=why, fading=b["t0"] is not None, swapped=b["swapped"])
        self._apply_gain()

    @staticmethod
    def _take(t: dict, got: dict, single: bool = True) -> None:
        """A resolution's Spotify id and Apple's fuller name and credits, onto the track;
        the single's cover over the album's when `single` (the Cover art setting)."""
        import stream_source as SS

        t["spotify"] = got.get("spotify") or t.get("spotify", "")
        meta = got.get("meta") or {}

        t.setdefault("src_ms", t.get("ms") or 0)     # Resolver.key goes by the length it was asked with

        for x, v in meta.items():
            # YouTube's art is a video frame or some copy's cover (maybe a compilation's): the release's beats it
            if v and x not in ("art", "single"):
                t[x] = v

        if single and meta.get("single") and meta.get("single_v") == SS.SINGLE_V:   # older rules' pick: not shown
            t["art"], t["art_single"] = meta["single"], True
        elif meta.get("art") and (not t.get("art") or SS.youtube_art(t.get("art", "")) or t.get("art_single")
                                  or t["art"] == meta.get("set_art")):       # the compilation's, from an earlier card
            t["art"] = meta["art"]

            t.pop("art_single", None)
