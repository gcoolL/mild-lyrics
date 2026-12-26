"""One song into the next on the same output: straight after its last sample, or crossfaded."""

from __future__ import annotations

import copy
import math
import time

import numpy as np

from sound import sound_out as SO
from .tuning import CHUNK, EARLY, RAMP, TRIM_MOST

FAINT = 0.003       # -50 dB: a song this far gone is not carried into the next fade
MOST_OUT = 4        # songs going out at once; clicked away from more often than that, the faintest go quickly


class Joins:
    """The writer's joins: a song's end, and the crossfade over it."""

    def _frames_left(self, song, cut: float) -> int | None:
        """Frames of `song`'s sound still to write, its last `cut` seconds left out; None while
        its length is not known (it then joins the next one with no fade)."""
        dur = song.duration()

        if not dur or song.at is None:
            return None

        pos = song.at_out(self.written - song.at, self.rate)

        return max(0, int((dur - cut - pos) / song.tempo * self.rate))

    def _begin_fade(self, a, b, n: int) -> None:
        """`b` starts under `a`, which is gone `n` frames from now; heard half way."""
        b.at, b.cross, b.fade_n = self.written, self.written + n // 2, n

        self.songs.append(b)

        self.nxt, self.waiting = None, None
        self.fading = {"outs": [(a, 1.0, 0)], "b": b, "n": n, "i": 0, "from": 0, "quick": 0}
        self.fade_by = a.at_out(self.written - a.at, self.rate) - b.at_out(0, self.rate)

        self.o._fade_began.emit(self.gen, n / float(self.rate))

    # A click on the other of two crossfading songs, or a place sought while both sound (2026-12-24):
    # what sounds goes on until the new place is decoded, then goes out under it.
    def _turn(self, song, at_s: float, n: float, left=None) -> None:
        """`song` from `at_s` once it is decoded, everything written now fading out over `n` s.
        `left`: it at its old place, which it takes over from at the level that has."""
        if self.coming is not None and self.coming is not song and self.coming not in self.songs:
            self.coming.close()             # asked for a moment ago, never heard

        song.start(at_s, self._rate_for_new(), self.tempo, self.space)

        self.coming, self.turn_n, self.turn_left = song, n, left
        self.hold, self.waiting, self.ended = None, None, False
        self.switching, self.switch_set = None, False

        self._mark(song, song.start_s, False)

    def _turn_here(self, at_s: float, n: float) -> None:
        """The song playing from another place of it, while two sound."""
        f = self.fading
        song = self.coming or (self.heard if self.heard in self.songs else self.songs[0])
        nxt, left = f["b"], None
        follows = (song is self.heard and nxt is not song and self.nxt is None
                   and nxt in self.songs and nxt.cross > nxt.at)

        if song.at is None:                 # sought a moment ago, not decoded yet
            left = self.turn_left
        else:
            left = copy.copy(song)          # it goes on where it was, under another name
            song.dec = None
            self.songs = [left if s is song else s for s in self.songs]
            f["outs"] = [(left if s is song else s, g, q) for s, g, q in f["outs"]]
            f["b"] = left if nxt is song else nxt

        if follows:                         # not crossed into yet: it is the next song again
            self.nxt = type(nxt)(nxt.url, nxt.vol)
            self.nxt.fade, self.nxt.cut, self.nxt.skip = nxt.fade, nxt.cut, nxt.skip

            self._next_again(self._rate_for_new())

        self._turn(song, at_s, n, left)

    def _turn_due(self) -> bool:
        """The song (or place) asked for, into the stream once there is sound of it. False: nothing
        is to be written this round."""
        c = self.coming

        if c is None or c.at is not None:
            return True

        if c.failed():
            self._only(c)                   # (the next round says so)

            return False

        if not c.dec.ready():
            return True

        if c.dec.rate != self.rate:         # Exclusive mode: an output of its own rate, no fade
            self._only(c)
            self._close()

            self.fixed = False

            return False

        quick = int(RAMP * self.rate)
        n, i = max(2 * quick, int(self.turn_n * self.rate)), 0
        now = self._sounding()
        left = next((g for s, g in now if s is self.turn_left), None)

        if left is not None:                # on from the level its old place has, the others from theirs
            i = min(n - quick, int(math.asin(min(1.0, left)) / (math.pi / 2) * n))

        k = math.cos(i / n * math.pi / 2)
        loud = sorted((g for _s, g in now), reverse=True)[:MOST_OUT][-1]
        outs = [(s, g, quick) if s is self.turn_left or g < loud else (s, g / k, 0) for s, g in now if g >= FAINT]

        for s, g in now:
            if g < FAINT and s is not self.songs[0]:
                s.close()

        c.at = c.cross = self.written
        c.fade_n, c.fade_from = n, i
        self.songs, self.turn_left = [self.songs[0], c], None
        self.fading = {"outs": outs, "b": c, "n": n, "i": i, "from": i, "quick": quick if left is not None else 0}

        return True

    def _sounding(self) -> list:
        """The songs written this moment, each with its level in the fade under way."""
        f = self.fading

        if f is None:
            return [(self.songs[-1], 1.0)]

        t, gone = f["i"] / f["n"] * math.pi / 2, f["i"] - f["from"]

        return [*((s, g * max(0.0, 1.0 - gone / q) if q else g * math.cos(t)) for s, g, q in f["outs"]),
                (f["b"], math.sin(t) * (min(1.0, gone / f["quick"]) if f["quick"] else 1.0))]

    def _only(self, song) -> None:
        """Every other song let go of."""
        self._drop_fade()
        for s in self.songs:
            if s is not song:
                s.close()

        self.songs, self.heard, self.coming = [song], song, None

    def _drop_fade(self) -> None:
        """No crossfade: a song fading out let go of if it has left the list already (it does
        half way), or its ffmpeg would run on."""
        f, self.fading = self.fading, None

        for s, *_x in f["outs"] if f is not None else ():
            if s not in self.songs:
                s.close()

    def _write_fade(self, free: int) -> int:
        """A part of the crossfade written, equal power: frames written, 0 when neither song has
        sound decoded yet. Each song keeps its own level (vol over R) under the curve."""
        f = self.fading
        outs, b = f["outs"], f["b"]

        if b.dec is None or b.dec.done():
            self._drop_fade()               # nothing to fade into: the stream ends as it would
            return 0

        k = min(free, CHUNK if self.chain is None else self._fx_chunk(), f["n"] - f["i"], b.dec.avail())

        for s, *_x in outs:
            if s.dec is not None and not s.dec.done() and not s.dec.eof:
                k = min(k, s.dec.avail())   # still decoding: in step with it

        if k <= 0:
            return 0

        xb = np.frombuffer(b.dec.take(k), np.float32).reshape(-1, 2)
        k = len(xb)
        t = (f["i"] + np.arange(k, dtype=np.float32) + 0.5) / f["n"]
        gone = f["i"] - f["from"] + np.arange(k, dtype=np.float32)
        ca, cb = np.cos(t * np.pi / 2), np.sin(t * np.pi / 2)

        if f["quick"]:                      # in as fast as its old place goes out, or the two add up
            cb = cb * np.minimum(1.0, gone / f["quick"])

        out, tap = np.zeros((k, 2), np.float32), xb * cb[:, None]

        for s, g, quick in outs:
            if s.dec is None or s.dec.done():
                continue

            if quick:                       # the old place of the song coming in: gone at once, with no click
                ca_s = np.maximum(0.0, 1.0 - gone / quick)
            else:
                ca_s = ca

            got = np.frombuffer(s.dec.take(k), np.float32).reshape(-1, 2)
            xa = got * (ca_s[:len(got)] * np.float32(g))[:, None]

            out[:len(got)] += xa * np.float32(s.vol / self.R)
            tap[:len(got)] += xa

        out += xb * (cb * (b.vol / self.R))[:, None]

        if self.chain is not None:
            out = self.chain.process(out)

        self.io.write(SO.packed(out, self.ch))
        if self.o._tap_on:
            self._tap(tap, b)

        self.written += k
        f["i"] += k
        if f["i"] >= f["n"]:
            for s, *_x in outs:
                s.close()                   # what is left of it is the cut-off end

            self.fading = None
            self.g = b.vol / self.R

        return k

    def _fade_seen(self, h: int) -> None:
        """The crossfade heard at stream frame `h`, kept for the player's fading() to read."""
        f = self.fading
        b = f["b"] if f is not None else (self.songs[-1] if self.songs and self.songs[-1].cross is not None else None)

        if b is None or b.at is None or b.cross is None:
            self.fade_heard = None

            return

        n = b.fade_n
        done = (h - b.at + b.fade_from) / float(max(1, n))
        self.fade_heard = (n / float(self.rate), max(0.0, min(1.0, done))) if done < 1.0 else None

    def _at_end(self, song) -> None:
        """`song` is written to its last sample: the next one follows when it is decoded, or the
        stream ends. A stream that stopped well short of its length ends here, the next song
        not joined on: LocalPlayer fetches it again from where it was heard."""
        if self.coming is not None and self.coming.at is None:
            return                          # one asked for is on its way: it goes on with that

        nxt = self.nxt
        dur = song.duration()
        reached = song.at_out(self.written - (song.at or 0), self.rate)

        if nxt is None or (not song.url.isLocalFile() and dur and reached < dur - EARLY):
            self.ended = True

            return

        if nxt.dec is not None and nxt.dec.ready() and nxt.dec.got:
            if self.native and nxt.dec.rate != self.rate:
                self.switch_set = True      # played out first: _write opens it again at nxt's rate

                return

            if nxt.dec.rate != self.rate:   # named before the output's rate was set
                self._next_again(self.rate)
                return

            if song.trimmed:                # a join with the padding looked for: the next one's too
                cut = nxt.dec.trim_start(int(TRIM_MOST * self.rate))

                if cut:
                    nxt.start_s += cut * nxt.tempo / float(self.rate)      # its clock where its sound is

            self.songs.append(nxt)

            self.nxt, self.waiting = None, None

            return

        if nxt.dec is not None and nxt.dec.eof:     # nothing in it
            nxt.close()

            self.nxt, self.ended = None, True

            return

        if self.waiting is None:
            self.waiting = time.monotonic()
