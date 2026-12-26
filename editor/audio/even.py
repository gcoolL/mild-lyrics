"""The strip's place while it follows the song: whole pixels in a rhythm that repeats every few
refreshes, free of the player clock's own wobble (waveform.md, 2026-12-26)."""

from __future__ import annotations

import math

SLOWEST = 47.0      # Hz: a rhythm that repeats slower than this is seen as a jitter
FAR = 1.23          # the most a view is stretched to get one
SETTLE = 0.4        # s: how slowly the clock's error is believed
JUMP = 0.04         # s: an error past this is a seek


def rhythm(v: float, hz: float, every: int = 1) -> tuple[int, int] | None:
    """The (pixels, refreshes) nearest to `v` pixels a refresh that repeat fast enough, else None;
    drawn every `every`th refresh, so in whole frames of that."""
    v, hz = v * every, hz / every

    if not v > 0 or not hz > 0:
        return None

    most = max(2, int(hz / SLOWEST))
    could = [(max(1, round(v * q)), q) for q in range(1, most + 1)]

    if v < 1:
        could.append((1, max(1, round(1 / v))))

    p, q = min(could, key=lambda f: (abs(math.log(f[0] / f[1] / v)), f[1]))

    return (p, q * every) if abs(math.log(p / q / v)) <= math.log(FAR) else None


class Even:
    """Where the strip is drawn, in pixels of the song, from where the song is said to be."""

    def __init__(self) -> None:
        self.beat = None            # (pixels, refreshes), None: no rhythm near this zoom
        self._gaps: dict = {}       # refreshes from one frame to the next: how often
        self._took: list = []       # s from a frame's refresh to its strip painted

        self.forget()

    def forget(self) -> None:
        self._at = None             # the last frame's time
        self._true = None           # ...and where the song was said to be at it
        self._k = self._base = 0
        self._run = self._err = 0.0

    def painted(self, took: float) -> None:
        self._took.append(took)

    def told(self) -> dict | None:
        """How evenly the last frames came, for follow.log, once there are enough; then counted anew."""
        if sum(self._gaps.values()) < 1000:
            return None

        took = sorted(self._took) or [0.0]
        got = {"beat": self.beat, "gaps": dict(sorted(self._gaps.items())),
               "painted_ms": [round(took[int(len(took) * x)] * 1000, 2) for x in (0.5, 0.9, 0.99)]}

        self._gaps, self._took = {}, []

        return got

    def smooth(self, hz: float) -> bool:
        """Whether whole pixels would be seen stepping: only then is gliding between them worth its blur."""
        return self.beat is None or self.beat[0] * hz / self.beat[1] < SLOWEST

    def place(self, true: float, now: float, hz: float, v: float, whole: bool) -> float:
        """The pixel to draw at for the frame at `now`, the song at pixel `true` and moving `v` a refresh."""
        n = None if self._at is None else round((now - self._at) * hz)
        # Playing, but its sound not back yet from a seek or a resume: run on, the strip
        # got ahead of the song, was put back, and that again until the sound came.
        stands, self._true = bool(n) and true == self._true, true

        if stands or n is None or not 0 <= n <= hz / 4 or abs(true - self._run - v * n) > max(3.0, JUMP * v * hz):
            q = self.beat[1] if self.beat else 1

            self._at, self._k = now, 0
            self._base = round(true + (q - 1) / (2 * q))
            self._run, self._err = true, 0.0

            return self._base if whole else true

        if n:
            self._gaps[n] = self._gaps.get(n, 0) + 1

            # Not `now`: under a cap that is no whole part of the screen's rate, what is left
            # over of a refresh was lost at every frame, and the strip went in bursts.
            self._at += n / hz

            self._k += n

        pull = 1.0 - math.exp(-n / (hz * SETTLE))

        self._run += v * n
        self._run += (true - self._run) * pull

        if not whole:
            return self._run

        if self.beat is None:
            return round(self._run)

        p, q = self.beat
        got = self._base + self._k * p // q
        on = got - self._base - (self._k - n) * p // q      # what this frame moves by

        # Drawn from none to (q - 1) / q of a pixel behind the even line: centred on it.
        self._err += (true - got - (self._k * p % q) / q + (q - 1) / (2 * q) - self._err) * pull

        if abs(self._err) > 0.75:
            most = max(1, math.ceil(v / 4))
            # Too far ahead: it waits a step, it does not step back.
            by = max(-most, -on, min(most, round(self._err)))

            self._base += by
            self._err -= by
            got += by

        return got
