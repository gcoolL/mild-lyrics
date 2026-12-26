"""Curves and springs: CSS beziers, AMLL's word emphasis and its critically damped scroll spring."""

from __future__ import annotations

import functools
import math
import re


def _bezier(x1: float, y1: float, x2: float, y2: float):
    """CSS's cubic-bezier(x1, y1, x2, y2) as a function of x (Newton, bisection
    fallback), cached per curve."""

    def bez(a, b, t):
        return (((1 - t) ** 3) * 0.0
                + 3 * ((1 - t) ** 2) * t * a
                + 3 * (1 - t) * t * t * b
                + t ** 3)

    def slope(a, b, t):
        return (3 * ((1 - t) ** 2) * a
                + 6 * (1 - t) * t * (b - a)
                + 3 * t * t * (1 - b))

    def f(x: float) -> float:
        if x <= 0.0:
            return 0.0

        if x >= 1.0:
            return 1.0

        t = x

        for _ in range(6):
            d = slope(x1, x2, t)

            if abs(d) < 1e-6:
                break

            err = bez(x1, x2, t) - x

            if abs(err) < 1e-6:
                return bez(y1, y2, t)

            t -= err / d

        lo, hi = 0.0, 1.0
        t = x

        for _ in range(24):
            if bez(x1, x2, t) < x:
                lo = t
            else:
                hi = t

            t = (lo + hi) / 2

        return bez(y1, y2, t)

    return f


_BEZ_IN = _bezier(0.2, 0.4, 0.58, 1.0)
_BEZ_OUT = _bezier(0.3, 0.0, 0.58, 1.0)
_EASE_OUT = _bezier(0.0, 0.0, 0.58, 1.0)


def _knee(z: float, soft: float) -> float:
    """max(0, z), eased over `soft` either side of 0 so nothing stops dead
    at a limit: 0 until z = -soft, z from z = soft on."""
    if soft <= 0.0 or z >= soft:
        return max(0.0, z)

    if z <= -soft:
        return 0.0

    return (z + soft) ** 2 / (4.0 * soft)


def _emp_easing(x: float) -> float:
    """Up over the first half of the word, down over the second."""
    if x <= 0.0 or x >= 1.0:
        return 0.0

    if x < 0.5:
        return _BEZ_IN(x / 0.5)

    return 1.0 - _BEZ_OUT((x - 0.5) / 0.5)


_CJK = re.compile(r"[぀-ヿ⺀-⿟㐀-䶿一-鿿]")
_KANA = re.compile(r"[぀-ヿ]")
_SMALL_KANA = frozenset("ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮヵヶー")


@functools.lru_cache(maxsize=512)
def _ja_starts(text: str):
    """Offsets in `text` where pykakasi starts a word, or None where the
    text has no kana or pykakasi is not installed."""
    if not _KANA.search(text):
        return None

    try:
        import lyric_doc as SL                       # noqa: PLC0415

        if not SL._kakasi():
            return None

        segs = SL._segments(SL.canon(text))
    except Exception:
        return None

    out, at = set(), 0

    for seg in segs:
        out.add(at)
        at += len(seg.get("orig") or "")

    return frozenset(out) if at == len(text) else None


def _letters_of(core: str) -> int:
    """How many letters `core` reads as: a kana two (a small one or ー one),
    a kanji three, any other letter or digit one -- ずっと as "zutto"."""
    n = 0

    for ch in core:
        if _KANA.match(ch):
            n += 1 if ch in _SMALL_KANA else 2
        elif _CJK.match(ch):
            n += 3
        elif ch.isalnum():
            n += 1

    return n


_EM = 0.83


class Sweep:
    """Where the light is along one row this frame; more than one place when
    words of the row are sung across each other."""

    __slots__ = ("edges", "rtl")

    def __init__(self, edges, rtl: bool = False) -> None:
        self.edges = edges
        self.rtl = rtl

    def near(self, px: float, w: float) -> float | None:
        """The light this unreached fragment belongs to: the nearest one behind
        it, or None; lights already past it are dropped."""
        if self.rtl:
            got = [ed for ed in self.edges if ed >= px]
        else:
            got = [ed for ed in self.edges if ed <= px + w]

        if not got:
            return None

        if len(got) == 1:
            return got[0]

        mid = px + w * 0.5

        return min(got, key=lambda ed: abs(ed - mid))


class Emph:
    """A held word's characters and where each is this frame: (char, sideways,
    up, scale, lit) per grapheme plus one shared blur radius."""

    __slots__ = ("parts", "radius", "held", "lit", "until", "room")

    def __init__(self, parts, radius: int, held: float = 1.0,
                 lit: float | None = None, until: float | None = None,
                 room: float | None = None) -> None:
        self.parts, self.radius, self.held = parts, radius, held
        # The scale the word is spaced for, one for all its letters (see
        # Amll.emph_of); None spaces each letter for its own.
        self.room = room
        # When the last of the word's letters is back at rest: how long a
        # line the voice has left is held to finish it (Amll.left_hold).
        self.until = until
        # The whole WORD's light this frame, which a fragment's own parts do
        # not know: the glow spills from it past the fill edge (emph_glow).
        self.lit = (max((c[4] for c in parts), default=0.0)
                    if lit is None else lit)

    def __iter__(self):
        return iter(self.parts)


def _solve_spring(frm: float, vel: float, to: float, mass: float,
                  damping: float, stiffness: float):
    """Position at t for a spring let go at `frm` with velocity `vel` (over- or
    underdamped)."""
    delta = to - frm

    if stiffness <= 0 or mass <= 0:
        return lambda _t: to

    if damping >= 2.0 * math.sqrt(stiffness * mass):
        w = -math.sqrt(stiffness / mass)
        left = -w * delta - vel

        def over(t: float) -> float:
            return to if t < 0 else to - (delta + t * left) * math.exp(t * w)

        return over

    wd = math.sqrt(4.0 * mass * stiffness - damping ** 2)
    left = (damping * delta - 2.0 * mass * vel) / wd
    dfm = 0.5 * wd / mass
    dm = -0.5 * damping / mass

    def under(t: float) -> float:
        if t < 0:
            return to

        return to - (math.cos(t * dfm) * delta
                     + math.sin(t * dfm) * left) * math.exp(t * dm)

    return under


class Spring:
    """One number on its way to another, and how it is travelling.

    A target can be set for LATER -- that is the whole of the stagger in the
    renderer below, where every line down the column is given the same new
    place and a later moment to set off for it.
    """

    H = 1e-3

    def __init__(self, position: float = 0.0) -> None:
        self.value = self.target = float(position)
        self.t = 0.0
        self.mass, self.damping, self.stiffness = 1.0, 10.0, 100.0
        self._f = None
        self._queued = None

    def _speed(self, t: float) -> float:
        """How fast the spring travels at t, by a centred difference clamped to
        the moment it was let go."""
        if self._f is None:
            return 0.0

        t = max(0.0, t)
        lo, hi = max(0.0, t - self.H), t + self.H

        return (self._f(hi) - self._f(lo)) / (hi - lo)

    def _accel(self, t: float) -> float:
        if self._f is None:
            return 0.0

        return (self._speed(t + self.H) - self._speed(t - self.H)) / (2 * self.H)

    def _reaim(self) -> None:
        v = self._speed(self.t)
        self.t = 0.0
        self._f = _solve_spring(self.value, v, self.target, self.mass,
                                self.damping, self.stiffness)

    def arrived(self) -> bool:
        """Near enough to the target, and slow enough, to stop drawing frames.

        The acceleration is in the test as well as the speed because a spring
        at the top of its swing has neither position nor velocity left but is
        about to have both.
        """
        if self._f is None and self._queued is None:
            return True

        return (self._queued is None
                and abs(self.target - self.value) < 0.01
                and abs(self._speed(self.t)) < 0.01
                and abs(self._accel(self.t)) < 0.01)

    def set_position(self, value: float) -> None:
        """Put it there, with no travel. For a document that has been replaced."""
        self.value = self.target = float(value)
        self.t = 0.0
        self._f = None
        self._queued = None

    def set_params(self, stiffness: float, damping: float,
                   mass: float = 1.0) -> None:
        if (stiffness == self.stiffness and damping == self.damping
                and mass == self.mass):
            return

        self.stiffness, self.damping, self.mass = stiffness, damping, mass

        if self._f is not None:
            self._reaim()

    def set_target(self, target: float, delay: float = 0.0) -> None:
        if delay > 0:
            if self._queued is not None:
                if abs(self._queued[1] - target) < 0.001:
                    return
            elif abs(self.target - target) < 0.001:
                return

            self._queued = (delay, float(target))

            return

        self._queued = None

        if abs(self.target - target) < 0.001:
            return

        self.target = float(target)

        self._reaim()

    def update(self, step: float) -> None:
        if self._f is None and self._queued is None:
            return

        self.t += step
        if self._f is not None:
            self.value = self._f(self.t)

        if self._queued is not None:
            left, where = self._queued

            left -= step
            if left <= 0:
                self._queued = None

                self.set_target(where)
            else:
                self._queued = (left, where)

        if self.arrived():
            self.set_position(self.target)


_SLOW = (90.0, 15.0)
_MIN_GAP, _MAX_GAP = 0.100, 0.800
_MIN_STIFF, _MAX_STIFF = 170.0, 220.0
_DAMP_MUL, _GAP_EXP = 2.2, 0.2


def _spring_policy(seeking: bool, gap: float | None) -> tuple[float, float]:
    if seeking or gap is None:
        return _SLOW

    g = min(max(gap, _MIN_GAP), _MAX_GAP)
    ratio = (1.0 - (g - _MIN_GAP) / (_MAX_GAP - _MIN_GAP)) ** _GAP_EXP
    stiff = _MIN_STIFF + ratio * (_MAX_STIFF - _MIN_STIFF)

    return stiff, math.sqrt(stiff) * _DAMP_MUL
