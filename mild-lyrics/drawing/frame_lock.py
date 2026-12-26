"""When to begin a frame so that the compositor has it in time, learnt from its
frame callbacks alone. Why: docs/notes/mild-lyrics/drawing/frame_lock.md."""

from __future__ import annotations

import math

from collections import deque


class Lock:
    """The compositor's callbacks as a grid in time, and when to begin a frame so that it is handed
    over in the middle of what the compositor takes for one refresh, rather than begin at the
    callback and miss it whenever a paint takes long. Both are learnt: the grid from the callbacks
    that come together (found), the middle from which of a row of guesses at what a frame needs
    before it can be taken foretells the callbacks best (_judge)."""

    WINDOWED = 0.0003   # s after a callback: where a frame is handed over, until learnt
    FULL = -0.001
    IDLE = 0.00015      # s since the program was busy: a callback read later was waited for
    KEPT = 240          # readings looked at, a second or two of them
    EVERY = 24          # readings between two looks
    LEAST = 10          # that have to come together,
    NEAR = 0.00012      # s, within this
    STRAY = 0.0004      # s off the grid: not a callback read when it came
    STALE = 3.0         # s after the last look that found it: the grid is not to be trusted,
    SURE = 12.0         # or this once the screen's own clock is known against ours
    SILENT = 0.1        # s without any callback: hidden, and nothing to be ahead of
    GUESSES = 12        # an eighth of a refresh apart, from nothing
    HIT = 0.0003        # s: a callback foretold as near as this
    TRUST = 0.35        # of the callbacks foretold while leading: under this it is no such compositor
    REST = 5.0          # s it then leaves frames to the callback, twice as long each time
    MEMORY = 0.9985     # of the hits so far, each callback
    EQUAL = 0.99        # as good as the best guess
    CLEAR = 0.2         # of a refresh
    LATE = 0.35         # of a refresh: begun later than this, a frame is left to the next one
    PROOF, PROVEN = 0.7, 200    # it leads once as many were foretold, of so many, while it did not
    RAW = 5000          # moments kept as they were, for follow.log: some five seconds

    def __init__(self) -> None:
        self.at = None              # a callback's time
        self.period = 0.0
        self.fixed = -1e9           # when `at` was last found
        self.holds = self.STALE     # and how long that is good for
        self.heard = -1e9
        self.gaps: dict = {}        # refreshes from one frame shown to the next, by the best guess: how often
        self._shown = None          # the callback the last frame was taken at, by that
        self._best = None
        self._trust = 1.0
        self._rest = self.REST
        self._until = -1e9          # when it may lead again
        self._led = False           # whether it began the last frame
        self._leads = False         # whether it was good for that when last asked
        self.cost = self.usual = 0.002      # what a frame takes: with room for a dear one, and on average
        self.slow = False           # a frame takes about a refresh or longer
        self.slot = None            # the callback the last frame was begun for
        self.busy = self.done = -1e9        # when the program was last busy with a frame: from, until
        self.full = False
        self.phase = self.WINDOWED
        self._other = self.FULL     # the phase of a window that is (not) fullscreen
        self._was_at = None         # one found a while ago
        self._read = deque(maxlen=self.KEPT)
        self._new = 0
        self.asked = None                   # when the next callback was asked for
        self._due = [-1e9] * self.GUESSES   # the callback Qt waits for, by each guess,
        self._was = self._due               # when it was asked for, and before the last frame
        self._before = self._due
        self._hits = [0.0] * self.GUESSES
        self._told, self._judged = 0.0, 0
        self.raw = deque(maxlen=self.RAW)   # (what, when), to try the guesses on afterwards

    def note(self, what: str, at: float) -> None:
        self.raw.append((what, at))

    def shown(self, full: bool) -> None:
        """Whether the window is fullscreen: the compositor takes its frames at another moment."""
        if full != self.full:
            self.full = full
            self.phase, self._other = self._other, self.phase
            self._hits = [0.0] * self.GUESSES
            self._told = 0.0

    def hear(self, now: float, period: float, painting: bool = False) -> None:
        """A callback, read at `now`; the screen's refresh is `period`."""
        waited = not painting and now - self.done > self.IDLE

        self.note("callback" if waited else "callback-late", now)

        if abs(self.period / period - 1) > 0.001:       # another screen
            self.at = self.slot = self._was_at = None
            self.period, self.holds = period, self.STALE

            self._read.clear()

            self._hits, self._told = [0.0] * self.GUESSES, 0.0

        if self.at is not None and now - self.fixed > self.holds:
            self._read.clear()      # found anew, from the callback paced frames

            self.at = self.slot = None
            self._new = 0

        self.heard = now

        if self.at is not None and self.asked is not None:
            self._judge(now, waited)

        self.asked = None

        if not waited or self.at is not None and abs(self._off(now)) > self.STRAY:
            return

        self._read.append(now)
        self._new += 1

        if self._new >= self.EVERY:
            self._new = 0

            self._look(now, period)

    def _off(self, t: float) -> float:
        """How far `t` is from the nearest callback."""
        return (t - self.at + self.period / 2) % self.period - self.period / 2

    def _look(self, now: float, period: float) -> None:
        got = found([t for t in self._read if now - t < 2.0], self.period, self.NEAR)

        if got is None or got[1] < self.LEAST:
            return

        if self._was_at is not None:
            at = self._was_at
            far = round((got[0] - at) / self.period)
            off = got[0] - at - far * self.period

            # The screen's own clock runs a little off ours: seen over some hundred refreshes.
            if far > 200 and abs(off) < 2 * self.STRAY:
                self.period += max(-4e-7, min(4e-7, 0.7 * off / far))

                self.period = max(period * 0.9995, min(period * 1.0005, self.period))
                self.holds = self.SURE

        if self._was_at is None or got[0] - self._was_at > 200 * self.period:
            self._was_at = got[0]

        self.at, self.fixed = got[0], now

    def ask(self, now: float) -> None:
        """The next callback is asked for; one still owed is the answer to that."""
        if self.asked is None:
            self.asked, self._was = now, self._due[:]

            self.note("ask", now)

    def _judge(self, now: float, waited: bool) -> None:
        """A callback, read at `now`: which guesses foretold it. One that comes during a paint is
        read after it: if none was asked for by then, as the answer to the next ask."""
        self._told = self._told * self.MEMORY + 1.0
        began, told = self.busy - 0.0002, []
        owed = self._was if self.asked < self.busy else self._before

        for i, due in enumerate(self._was):
            if waited:
                hit = abs(now - max(self.asked, due)) < self.HIT
            else:
                hit = began <= owed[i] <= now

            self._hits[i] = self._hits[i] * self.MEMORY + hit

            told.append(hit)

        if self._led:
            self._led = False

            self._trust += (told[self._hits.index(max(self._hits))] - self._trust) * 0.006

            if self._trust < self.TRUST:
                self._until, self._rest = now + self._rest, min(600.0, self._rest * 2)
                self._trust = 1.0

        self._judged += 1

        if self._judged < self.EVERY:
            return

        self._judged = 0
        best = max(self._hits)

        if best < 0.3 * self._told or self._told < 20:
            return

        a = b = self._hits.index(best)

        while a > 0 and self._hits[a - 1] > self.EQUAL * best:
            a -= 1

        while b < self.GUESSES - 1 and self._hits[b + 1] > self.EQUAL * best:
            b += 1

        self._best = (a + b) // 2

        # Handed over half a refresh before the last moment it is still taken, for the guess gone
        # by; that one moves no further than to be clear of those that failed.
        clear = min((b - a) / 16, self.CLEAR)
        least, most = a / 8 + clear, b / 8 - clear
        at = (-self.phase / self.period - 0.5) % 1.0
        off = min((max(least, min(most, g)) - g for g in (at, at + 1.0)), key=abs)

        self.phase -= 0.3 * off * self.period

        if abs(self.phase) > 0.75 * self.period:
            self.phase -= math.copysign(self.period, self.phase)

    def spent(self, began: float, now: float) -> None:
        """A frame begun at `began` was handed over at `now`."""
        took, self.done = min(now - began, 0.05), now

        self.note("begun", began)
        self.note("handed", now)

        self.cost += (took - self.cost) * (0.15 if took > self.cost else 0.1)
        self.usual += (took - self.usual) * 0.02

        if self.at is None:
            return

        self._before = self._due[:]

        for i, due in enumerate(self._due):
            if due <= now:              # Qt asks for one at a time
                ready = (now - self.at) / self.period + i / 8
                self._due[i] = self.at + math.ceil(ready) * self.period

        if self._best is not None:
            taken = self.at + math.ceil((now - self.at) / self.period + self._best / 8) * self.period

            if self._shown is not None and taken - self._shown < 0.1:
                n = round((taken - self._shown) / self.period)
                self.gaps[n] = self.gaps.get(n, 0) + 1

            self._shown = taken

    def fits(self) -> float:
        """How many of the callbacks the best guess foretold, of 1."""
        return max(self._hits) / self._told if self._told else 0.0

    def fresh(self, now: float) -> bool:
        good = (self.at is not None and now - self.fixed < self.holds
                and now - self.heard < self.SILENT and now >= self._until)

        # Tried out by leading, wrong guesses cost frames: right first, then ahead.
        if good and not self._leads:
            good = self._told >= self.PROVEN and self.fits() >= self.PROOF

        self._leads = good

        return good

    def next(self, now: float, n: int = 1) -> tuple[float, float]:
        """(when to begin, the callback it is for) of the next frame, `n` refreshes after the last."""
        lead = self.phase - self.cost
        first = math.ceil((now - lead - self.at) / self.period - self.LATE)

        # One that takes the whole refresh would be late every time: then every second, evenly.
        self.slow = self.usual > (0.88 if self.slow else 0.95) * self.period
        n = max(n, 1 + self.slow)

        if self.slot is not None:
            first = max(first, round((self.slot - self.at) / self.period) + n)

        self.slot, self._led = self.at + first * self.period, True

        return self.slot + lead, self.slot


def found(times, period: float, near: float) -> tuple[float, int] | None:
    """(the last of `times` on the grid most of them agree on, how many) for a grid of `period`,
    those within `near` taken for one."""
    if not times:
        return None

    last = times[-1]
    offs = sorted((t - last) % period for t in times)
    twice = offs + [o + period for o in offs]
    best, a = (0, 0), 0

    for b, off in enumerate(twice):
        while off - twice[a] > near:
            a += 1

        if b - a + 1 > best[0]:
            best = b - a + 1, a

    n, a = best
    off = twice[a + n // 2]

    return last - period + off % period, n
