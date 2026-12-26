"""The Spicy renderer's springs, splines and tweens, and its blurred-glyph kernel."""

from __future__ import annotations

import math
import unicodedata

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QImage, QPainter, QPixmap


class _Spr:
    """Spicy Lyrics' spring, a stepped port of Fraktality's spr (`f` in hertz,
    `d` the damping ratio)."""

    __slots__ = ("p", "v", "g", "f", "d")

    def __init__(self, p: float, f: float, d: float) -> None:
        self.p = self.g = float(p)
        self.v = 0.0
        self.f, self.d = f, d

    def goal(self, g: float, snap: bool = False) -> None:
        self.g = g

        if snap:
            self.p, self.v = g, 0.0

    def settle(self) -> None:
        """No overshoot from here on: where it is and how fast it is going
        carry over, only the damping becomes critical."""
        if self.d < 1.0:
            self.d = 1.0

    def step(self, dt: float) -> float:
        d, f, g = self.d, self.f * 2.0 * math.pi, self.g
        p, v = self.p, self.v
        o = p - g

        if d == 1.0:
            q = math.exp(-f * dt)
            w = dt * q
            p = o * (q + w * f) + v * w + g
            v = v * (q - w * f) - o * (w * f * f)
        elif d < 1.0:
            q = math.exp(-d * f * dt)
            c = math.sqrt(1.0 - d * d)
            i, j = math.cos(dt * f * c), math.sin(dt * f * c)

            if c > 1e-5:
                z = j / c
            else:
                a = dt * f
                z = a + ((a * a) * (c * c) * (c * c) / 20 - c * c) * (a ** 3) / 6

            if f * c > 1e-5:
                y = j / (f * c)
            else:
                b = f * c
                y = dt + ((dt * dt) * (b * b) * (b * b) / 20 - b * b) * (dt ** 3) / 6

            p = (o * (i + z * d) + v * y) * q + g
            v = (v * (i - z * d) - o * (z * f)) * q
        else:
            c = math.sqrt(d * d - 1.0)
            r1, r2 = -f * (d + c), -f * (d - c)
            co2 = (v - o * r1) / (2 * f * c)
            co1 = math.exp(r1 * dt) * (o - co2)
            e2 = math.exp(r2 * dt)
            p = co1 + co2 * e2 + g
            v = co1 * r1 + co2 * e2 * r2

        self.p, self.v = p, v

        return p

    def asleep(self) -> bool:
        return self.v * self.v <= 1e-4 and (self.p - self.g) ** 2 <= (1 / 3840) ** 2


class _Curve:
    """The `cubic-spline` package Spicy draws its keyframes through: a natural
    cubic spline read at x."""

    def __init__(self, pts) -> None:
        xs = [float(t) for t, _v in pts]
        ys = [float(v) for _t, v in pts]
        n = len(xs) - 1
        a = [[0.0] * (n + 2) for _ in range(n + 1)]

        for i in range(1, n):
            l, r = xs[i] - xs[i - 1], xs[i + 1] - xs[i]
            a[i][i - 1] = 1 / l
            a[i][i] = 2 * (1 / l + 1 / r)
            a[i][i + 1] = 1 / r
            a[i][n + 1] = 3 * ((ys[i] - ys[i - 1]) / l ** 2
                               + (ys[i + 1] - ys[i]) / r ** 2)

        l0, ln_ = xs[1] - xs[0], xs[n] - xs[n - 1]
        a[0][0], a[0][1] = 2 / l0, 1 / l0
        a[0][n + 1] = 3 * (ys[1] - ys[0]) / l0 ** 2
        a[n][n - 1], a[n][n] = 1 / ln_, 2 / ln_
        a[n][n + 1] = 3 * (ys[n] - ys[n - 1]) / ln_ ** 2
        m = n + 1

        for c in range(m):
            piv = max(range(c, m), key=lambda r: abs(a[r][c]))
            a[c], a[piv] = a[piv], a[c]

            for r in range(c + 1, m):
                k = a[r][c] / a[c][c]

                for j in range(c, m + 1):
                    a[r][j] -= k * a[c][j]

        ks = [0.0] * m

        for r in range(m - 1, -1, -1):
            ks[r] = (a[r][m] - sum(a[r][j] * ks[j] for j in range(r + 1, m))) / a[r][r]

        self.xs, self.ys, self.ks = xs, ys, ks
        self._end = None

    def end(self) -> float:
        """`at(1)`, where the effect finishes -- worked out once.

        Asked for by every settled fragment of every line on every frame (a
        hundred and fifty of them on a song of two hundred lines) and the
        curves are constants, so it is the same number each time.
        """
        if self._end is None:
            self._end = self.at(1)

        return self._end

    def at(self, x: float) -> float:
        xs, ys, ks = self.xs, self.ys, self.ks
        i = 1

        while i < len(xs) - 1 and xs[i] < x:
            i += 1

        span = xs[i] - xs[i - 1]
        t = (x - xs[i - 1]) / span
        a = ks[i - 1] * span - (ys[i] - ys[i - 1])
        b = -ks[i] * span + (ys[i] - ys[i - 1])

        return ((1 - t) * ys[i - 1] + t * ys[i]
                + t * (1 - t) * (a * (1 - t) + b * t))


def _css_linear(stops):
    """CSS's linear() easing, from its (output, input) stops."""

    def f(x: float) -> float:
        if x <= 0.0:
            return stops[0][0]

        for (v0, t0), (v1, t1) in zip(stops, stops[1:]):
            if x <= t1:
                return v0 + (v1 - v0) * (x - t0) / max(1e-9, t1 - t0)

        return stops[-1][0]

    return f


class _Tween:
    """A CSS transition: from wherever it is now to the new value, on a curve.

    Re-aimed mid-flight it sets off from the value it had reached, which is
    what a browser does to a transition interrupted by a class change.
    """

    __slots__ = ("a", "b", "t0", "dur", "ease")

    def __init__(self, value: float) -> None:
        self.a = self.b = float(value)
        self.t0, self.dur, self.ease = 0.0, 0.0, None

    def value(self, now: float) -> float:
        if self.dur <= 0 or now >= self.t0 + self.dur:
            return self.b

        k = self.ease(max(0.0, (now - self.t0) / self.dur))

        return self.a + (self.b - self.a) * k

    def to(self, b: float, dur: float, ease, now: float) -> None:
        if abs(b - self.b) < 1e-6:
            return

        self.a, self.b = self.value(now), float(b)
        self.t0, self.dur, self.ease = now, dur, ease

    def moving(self, now: float) -> bool:
        return self.dur > 0 and now < self.t0 + self.dur


def _rtl(txt: str) -> bool:
    return any(unicodedata.bidirectional(c) in ("R", "AL") for c in txt)


class _Frag:
    """One timed fragment of a Spicy line: a word, a letter group, or a dot.
    `place`: its (row, fragment, split_before) in the wrapped line (word_ink)."""

    __slots__ = ("row", "x", "w", "core", "s", "e", "origin", "letters",
                 "sc", "y", "g", "op", "rest", "place")

    def __init__(self, row, x, w, core, s, e, origin, letters, place=(0, 0, 0)) -> None:
        self.row, self.x, self.w, self.core = row, x, w, core
        self.place = place
        self.s, self.e, self.origin, self.letters = s, e, origin, letters
        self.sc = self.y = self.g = self.op = None
        self.rest = False


def _gauss(img: QImage, radius: float) -> QImage:
    """A Gaussian blur as a CSS text-shadow draws one, via Qt's blur effect at
    the CSS radius."""
    from PyQt6.QtWidgets import (QGraphicsBlurEffect, QGraphicsPixmapItem,
                                 QGraphicsScene)

    if radius <= 0.05:
        return img

    dpr = img.devicePixelRatio()
    # Blurred in device pixels: an item keeping the ratio is laid out in
    # points, and drawn into this pixel-sized picture it shrank to the top left.
    src = QImage(img)

    src.setDevicePixelRatio(1.0)

    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(QPixmap.fromImage(src))
    fx = QGraphicsBlurEffect()

    fx.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    fx.setBlurRadius(radius)
    item.setGraphicsEffect(fx)
    scene.addItem(item)

    out = QImage(img.size(), QImage.Format.Format_ARGB32_Premultiplied)

    out.fill(0)

    p = QPainter(out)

    scene.render(p, QRectF(out.rect()), QRectF(0, 0, img.width(), img.height()))
    p.end()
    out.setDevicePixelRatio(dpr)
    return out


class RowsRead(list):
    """Spicy's romanisation rows with their periodic readings and face."""
    ruby, rufm, rufont = (), None, None
