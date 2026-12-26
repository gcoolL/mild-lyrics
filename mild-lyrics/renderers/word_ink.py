"""Where a frame's words were drawn, for what goes on them afterwards: the review's marks.

While the window has a list in `word_ink`, a renderer adds every piece of a line to it as it
draws it, moved, turned, grown and faded as it was. None the rest of the time."""

from __future__ import annotations

import math

from PyQt6.QtGui import QTransform

from .common import adv, row_rtl

AT_REST = 0.2       # a word this bright, or brighter, counts as fully there


class WordInk:
    """One piece of a line as drawn. `left` and `right` are its ends, each (x, lift, scale, the
    height it is scaled about), under the transform `to`; `seen` is how much of it is there (0..1)."""

    __slots__ = ("ln", "row", "k", "cut", "start", "to", "base", "fm", "left", "right", "lift", "seen")

    def __init__(self, ln, row, k, cut, start, to, base, fm, left, right, lift, seen) -> None:
        self.ln, self.row, self.k, self.cut, self.start = ln, row, k, cut, start
        self.to, self.base, self.fm = to, base, fm
        self.left, self.right, self.lift, self.seen = left, right, lift, seen

    def size(self) -> float:
        """How many times its own size it was drawn."""
        return 1.0 if not self.to.isScaling() else math.sqrt(abs(self.to.determinant()))

    def post(self, end, inset: float) -> tuple:
        """The upright through one of its ends, over the letters' height less `inset` at both
        ends: (x, y, x, y) in the window."""
        x, lift, scale, mid = end
        asc = self.fm.ascent()
        top = mid + (self.base - asc * 0.78 + inset - mid) * scale - lift
        low = mid + (self.base + asc * 0.14 - inset - mid) * scale - lift
        to = self.to

        if not to.isScaling():               # only moved, not turned either: nearly every word
            x += to.dx()
            return x, top + to.dy(), x, low + to.dy()

        return (*to.map(x, top), *to.map(x, low))

    def under(self, thick: float) -> tuple:
        """The middle of a rule `thick` high under it, end to end: (x, y, x, y) in the window."""
        y = self.base + self.fm.descent() * 0.5 + thick / 2 - self.lift

        return (*self.to.map(self.left[0], y), *self.to.map(self.right[0], y))


def split_before(row, k: int) -> int:
    """1 where fragment `k` of a wrapped row goes on with a word the one before it began, on a
    time of its own; -1 where the row reads right to left; else 0."""
    if k <= 0:
        return 0

    (was, s0), (txt, s1) = row[k - 1][2:4], row[k][2:4]

    if not was or not txt or s0 is None or s1 is None or s0 == s1 or was[-1].isspace():
        return 0

    if row_rtl(row):        # there a word's space leads its last fragment
        return 0 if was[0].isspace() else -1

    return 0 if txt[0].isspace() else 1


def add(out: list, p, ln, place, start, base: float, fm, x0: float, x1: float, light: float,
        left: float = 1.0, lift: float = 0.0, grow: float = 1.0, cx: float = 0.0, cy: float = 0.0,
        ends=None) -> None:
    """A piece drawn from x0 to x1 on `base`: lifted, then grown about (cx, cy).

    `place`: (row, fragment, split_before). `light`: how bright it is; `left`: how much of it a
    fade has left. `ends`: its ends where its letters are not in their own places."""
    seen = min(1.0, light / AT_REST) * left * getattr(p, "faded_by", 1.0)

    if seen <= 0.004:
        return

    to = p.transform()

    if grow != 1.0:
        to = QTransform.fromTranslate(cx, cy).scale(grow, grow).translate(-cx, -cy) * to

    ends = ends or ((x0, lift, 1.0, base), (x1, lift, 1.0, base))

    out.append(WordInk(ln, *place, start, to, base, fm, *ends, lift, seen))


def add_fragment(out: list, p, ln, r_i: int, row, k: int, x: float, base: float, fm, light: float,
                 left: float = 1.0, lift: float = 0.0, grow: float = 1.0, cx: float = 0.0,
                 cy: float = 0.0, emph=None) -> None:
    """`add` for fragment `k` of a wrapped row, drawn at `x`; `emph`: letter by letter (Emph)."""
    txt, start = row[k][2:4]
    core = txt.strip()

    if not core:
        return

    x0 = x + adv(fm, txt[:len(txt) - len(txt.lstrip())])

    add(out, p, ln, (r_i, k, split_before(row, k)), start, base, fm, x0, x0 + adv(fm, core),
        light, left, lift, grow, cx, cy,
        None if emph is None or not emph.parts else emph_ends(emph.parts, x, base, fm, lift))


def emph_ends(parts, x: float, base: float, fm, lift: float) -> tuple:
    """The ends of a held word, at its outer letters: each in the place, height and size
    Renderer.place_word gives it."""
    first, last = min(parts, key=lambda c: c[1]), max(parts, key=lambda c: c[1])
    mid = base - fm.ascent() * 0.35
    w0, w1 = adv(fm, first[0]), adv(fm, last[0])

    return ((x + first[1] - w0 * (first[3] - 1.0) / 2, lift + first[2], first[3], mid),
            (x + last[1] + w1 * (last[3] + 1.0) / 2, lift + last[2], last[3], mid))


def add_rows(out: list, p, ln, rows, fm, x: float, base: float, step: float, light: float,
             left: float = 1.0) -> None:
    """`add` for a whole line at rest: its rows from the baseline `base` down, `step` apart."""
    for r_i, row in enumerate(rows):
        for k, frag in enumerate(row):
            add_fragment(out, p, ln, r_i, row, k, x + frag[0], base + r_i * step, fm, light, left)
