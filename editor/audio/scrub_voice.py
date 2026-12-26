"""What a scrub is made of: where the pointer will be once the sound is heard (Aim), and the song from
there, its pitch kept (Vocoder) or like tape (Tape). Notes: docs/notes/editor/audio/scrub.md."""

from __future__ import annotations

import sys

import numpy as np

COARSE = sys.platform == "win32"        # its event clock ticks every 15.6 ms: the time of reading is nearer
JITTER = 0.004 if COARSE else 0.001     # s the time of a point may be off by
RATE = 48000
FIT = 0.020         # s of the pointer's path its speed is read from...
FEW = 3             # ...and the least points of it, for a pointer heard from less often
FITS = (0.2, 0.14, 0.1, 0.07, 0.05, 0.035)      # or the longest of these over which its path is a line, no
OFF = 0.6           # point further off it than JITTER, and than this many pixels where it moves in whole ones
COAST = 0.010       # s past one and a half of its longest gap before a pointer unheard from counts as stopped
EASE = 0.020        # s over which it then does
REST = 0.1          # s without a point: it had stopped, and starts anew...
START = 0.012       # ...this long before the first point of the new move
SIZE = 1536         # frames (32 ms) of the song in one slice of the vocoder
HOP = SIZE // 4     # frames between slices: what is made at a time
FAR = 0.25          # s: tape further off than this goes there under a fade, not at a run
CATCH = 0.02        # s over which tape closes on where it should be...
CATCH_WHOLE = 0.04  # ...under a pointer that moves in whole pixels: their steps would be heard as wobble
TOP = 0.97          # full scale, as near as the sound comes to it
PART = 32           # frames the level is turned down over, looked at ahead
BACK = PART / RATE / 0.08       # of full loudness it comes back by in each of those: 80 ms for all of it


class Clock:
    """When a pointer event was: read late, behind a paint, several come at once, and by the time they are
    read the pointer has jumped. The platform's stamp (ms) is on a clock of its own: the least it was ever
    behind ours is taken for the difference."""

    def __init__(self) -> None:
        self._off = None

    def when(self, stamp: float, now: float) -> float:
        if not stamp or COARSE:
            return now

        off = now - stamp / 1000.0

        if self._off is None or not 0.0 <= off - self._off < 1.0:       # quicker than any, or a clock set anew
            self._off = off

        was = stamp / 1000.0 + self._off        # or up to 1 ms on

        return now if now < was + 0.001 else was + 0.0005


class Aim:
    """The pointer's path, as (when, frame of the song) points, and where it leads."""

    def __init__(self) -> None:
        self.points: list = []
        self.reads: list = []   # when the last of them were read, those of one paint as one
        self.step = 0.0         # frames to a pixel, for a pointer that moves in whole ones; else 0

    def start(self, now: float, frame: float) -> None:
        self.points, self.reads = [(now, frame)], [now]

    def add(self, now: float, frame: float, read: float | None = None) -> None:
        """The pointer was at `frame` at `now`, which was read at `read`."""
        p, read = self.points, now if read is None else read

        if not p:
            return self.start(now, frame)

        if read - self.reads[-1] > REST:
            self.reads = [read]
        elif read - self.reads[-1] > 0.001:
            self.reads = [*self.reads[-5:], read]

        if now <= p[-1][0]:
            p[-1] = (p[-1][0], frame)

            return

        if now - p[-1][0] > REST:
            p[:] = [(now - START, p[-1][1])]

        p.append((now, frame))

        while len(p) > 2 and p[1][0] < now - FITS[0]:
            p.pop(0)

    def at(self, now: float, ahead: float) -> tuple[float, float, float]:
        """(the frame it is on `ahead` s from `now`, its speed in frames a second, moving 1..0 stopped):
        a line through its last points, run on."""
        p = self.points

        if len(p) < 2:
            return (p[-1][1] if p else 0.0), 0.0, 0.0

        last = p[-1][0]

        for span in (*FITS, FIT):
            i = len(p) - 1

            while i > 0 and (p[i - 1][0] >= last - span or len(p) - i < FEW):
                i -= 1

            q = p[i:]
            t = sum(a for a, _f in q) / len(q)
            f = sum(b for _a, b in q) / len(q)
            speed = sum((a - t) * (b - f) for a, b in q) / sum((a - t) ** 2 for a, _f in q)

            near = OFF * self.step + JITTER * abs(speed)

            if span == FIT or all(abs(b - f - speed * (a - t)) <= near for a, b in q):
                break

        r = self.reads
        gap = max((b - a for a, b in zip(r, r[1:])), default=START)
        moving = max(0.0, min(1.0, 1.0 - (now - r[-1] - 1.5 * gap - COAST) / EASE))

        return f + speed * (now + ahead - t), speed, moving


def _piece(pcm, a: int, n: int):
    """`n` frames of the song (int16) from frame `a`, as float32; silence outside it."""
    out = np.zeros(n, np.float32)
    g0, g1 = max(a, 0), min(a + n, len(pcm))

    if g1 > g0:
        out[g0 - a:g1 - a] = pcm[g0:g1].astype(np.float32) / 32768.0

    return out


class Limiter:
    """Keeps the sound under full scale: taken apart and put together at another speed, a loud song comes
    out up to 5 dB over it, and an output cuts that off. PART frames late."""

    late = PART / RATE

    def __init__(self) -> None:
        self._last = np.zeros(PART, np.float32)
        self._need = self._now = 1.0        # of the part held back, and the level reached at its start

    def make(self, y):
        x = np.concatenate([self._last, y])
        self._last = x[-PART:].copy()
        n = len(y) // PART
        peaks = np.abs(y).reshape(n, PART).max(1)
        level = [self._now]

        for need in (TOP / np.maximum(peaks, TOP)).tolist():
            level.append(min(self._need, need, level[-1] + BACK))       # at a joint: what both sides need

            self._need = need

        self._now = level[-1]

        if min(level) == 1.0:
            return x[:-PART]

        return x[:-PART] * np.interp(np.arange(len(y)) / PART, np.arange(n + 1), level).astype(np.float32)


class Vocoder:
    """A phase vocoder told where in the song each slice is from, so it has no speed, no direction and
    nothing read ahead. Phases are kept in step with their neighbours' (Puckette's locking)."""

    late = SIZE / 2 / RATE      # s from the first sample made to the middle of the slice laid in with it
    _w = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(SIZE) / SIZE)).astype(np.float32)

    def __init__(self) -> None:
        self._y = None
        self._sum = np.zeros(SIZE, np.float32)

    def begin(self, pcm, frame: float) -> None:
        """Start as if the song had played up to `frame`: whole from its first sample, not faded in."""
        self._y = None
        self._sum[:] = 0

        for k in (3, 2, 1):
            self.make(pcm, frame - k * HOP)

    def _spectrum(self, pcm, a: int):
        return np.fft.rfft(np.fft.fftshift(_piece(pcm, a, SIZE) * self._w))

    def make(self, pcm, frame: float):
        """The next HOP samples, the song around `frame` laid in."""
        a = int(round(frame)) - SIZE // 2
        x = self._spectrum(pcm, a)

        if self._y is not None:
            # Each bin turned on by what it turns in the HOP of the song before `frame`.
            turn = self._y * np.conj(self._spectrum(pcm, a - HOP))
            q = turn.copy()

            q[1:] += turn[:-1]
            q[:-1] += turn[1:]

            size = np.abs(q)

            x = x * np.where(size > 1e-9, q / np.maximum(size, 1e-9), 1.0)

        self._y = x

        self._sum += np.fft.ifftshift(np.fft.irfft(x)).astype(np.float32) * self._w / 1.5

        out = self._sum[:HOP].copy()
        self._sum[:-HOP] = self._sum[HOP:]
        self._sum[-HOP:] = 0

        return out


class Tape:
    """The song resampled at the speed the pointer moves, its pitch with it."""

    def __init__(self) -> None:
        self._at = 0.0
        self.late = CATCH       # s it would trail by

    def begin(self, _pcm, frame: float) -> None:
        self._at = frame

    def make(self, pcm, frame: float):
        a, self._at = self._at, self._at + (frame - self._at) * min(1.0, HOP / RATE / self.late)

        if abs(frame - a) <= FAR * RATE:
            return self._read(pcm, a, self._at)

        self._at = frame
        up = np.linspace(0, 1, HOP, dtype=np.float32)

        return self._read(pcm, a, a) * (1 - up) + self._read(pcm, frame - HOP, frame) * up

    @staticmethod
    def _read(pcm, a: float, b: float):
        x = np.clip(a + (b - a) * np.arange(HOP) / HOP, 0, len(pcm) - 1)
        i = x.astype(np.int64)
        f = (x - i).astype(np.float32)
        lo, hi = pcm[i].astype(np.float32), pcm[np.minimum(i + 1, len(pcm) - 1)].astype(np.float32)

        return (lo + (hi - lo) * f) / 32768.0
