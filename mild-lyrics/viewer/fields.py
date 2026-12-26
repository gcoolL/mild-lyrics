"""Field: a text box drawn in the window. And the rows that carry readings (furigana)."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QFontMetricsF
from PyQt6.QtWidgets import QApplication

from .text_shapes import advance


class Readings(list):
    """Per-row reading marks, and where their band sits: "over" (furigana),
    or the periodic numbers' "under" or "corner"."""
    place = "over"


class ReadRows(list):
    """Wrapped rows carrying their own readings: the romanisation's, which
    rides outside layout_line's tuple (see roman_band)."""
    ruby, rufm = (), None


def _spread(marks: list, rufm, edge: float, gap: float = 2.0) -> list:
    """Push ruby readings apart where they would overlap, shifting the run back
    from the right edge if needed."""
    if len(marks) < 2:
        return marks

    wide = [advance(rufm, m[1]) for m in marks]
    left = [m[0] - w / 2 for m, w in zip(marks, wide)]

    for i in range(1, len(left)):
        left[i] = max(left[i], left[i - 1] + wide[i - 1] + gap)

    over = left[-1] + wide[-1] - edge

    if over > 0:
        left[-1] -= over
        for i in range(len(left) - 2, -1, -1):
            left[i] = min(left[i], left[i + 1] - wide[i] - gap)

    return [(x + w / 2, m[1], m[2], m[3])
            for x, w, m in zip(left, wide, marks)]


SEARCH_MAX = 300
EDIT_MAX = 2000


class Field:
    """One hand-drawn line of editable text: caret, selection, clipboard keys;
    `at`, `fm` and `rect` come from the last paint."""

    def __init__(self, text: str = "", limit: int | None = None) -> None:
        self.limit = limit
        self.clipped = False
        self.text = text if limit is None else text[:limit]
        self.caret = len(self.text)
        self.sel: int | None = None
        self.picked: tuple[int, int] | None = None   # double-clicked; drags by words
        self.at = 0.0
        self.fm: QFontMetricsF | None = None
        self.rect: QRectF | None = None

    def set_text(self, text: str) -> None:
        """Replace the lot: caret at the end, nothing selected."""
        if self.limit is not None and len(text) > self.limit:
            text, self.clipped = text[:self.limit], True

        self.text = text
        self.caret, self.sel, self.picked = len(text), None, None

    def span(self) -> tuple[int, int]:
        """The selected range, low to high. Empty when the two ends agree."""
        a = self.caret if self.sel is None else self.sel

        return (min(a, self.caret), max(a, self.caret))

    def replace_at(self, lo: int, hi: int, text: str) -> None:
        lo = max(0, min(len(self.text), lo))
        hi = max(lo, min(len(self.text), hi))

        if self.limit is not None:
            room = self.limit - len(self.text) + (hi - lo)

            if len(text) > room:
                text, self.clipped = text[:max(0, room)], True

        self.text = self.text[:lo] + text + self.text[hi:]
        self.caret, self.sel, self.picked = lo + len(text), None, None

    def replace(self, text: str) -> None:
        lo, hi = self.span()

        self.replace_at(lo, hi, text)

    def select_all(self) -> None:
        self.sel, self.caret = 0, len(self.text)

    def paste(self) -> bool:
        """The clipboard, as one line. False when there was nothing in it."""
        got = (QApplication.clipboard().text() or "").replace("\n", " ").strip()

        if not got:
            return False

        self.replace(got)
        return True

    def word(self, at: int, step: int) -> int:
        """One word-hop from `at`: over the spaces, then over the word they
        were against, which is what a control-arrow means everywhere else."""
        if step < 0:
            while at > 0 and self.text[at - 1].isspace():
                at -= 1

            while at > 0 and not self.text[at - 1].isspace():
                at -= 1

            return at

        n = len(self.text)

        while at < n and self.text[at].isspace():
            at += 1

        while at < n and not self.text[at].isspace():
            at += 1

        return at

    def go(self, at: int, keep: bool) -> None:
        """Put the caret here, growing the selection or dropping it."""
        if keep and self.sel is None:
            self.sel = self.caret
        elif not keep:
            self.sel = None

        self.caret = max(0, min(len(self.text), at))

    def key(self, ev) -> bool:
        """Whatever a text box does with this key press.

        False when it does nothing with it, so the caller can go on to its
        own meaning for the key -- which is how Up and Down still walk a
        results list while the caret lives in the box above it.
        """
        k, mods = ev.key(), ev.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        keep = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        lo, hi = self.span()

        if ctrl and not alt:
            if k == Qt.Key.Key_A:
                self.select_all()
                return True

            if k in (Qt.Key.Key_C, Qt.Key.Key_X):
                if hi > lo:
                    QApplication.clipboard().setText(self.text[lo:hi])
                    if k == Qt.Key.Key_X:
                        self.replace("")

                return True

            if k == Qt.Key.Key_V:
                self.paste()
                return True

        if k in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            back = k == Qt.Key.Key_Left

            if ctrl:
                at = self.word(self.caret, -1 if back else 1)
            elif hi > lo and not keep:
                at = lo if back else hi
            else:
                at = self.caret + (-1 if back else 1)

            self.go(at, keep)
            return True

        if k in (Qt.Key.Key_Home, Qt.Key.Key_End):
            self.go(0 if k == Qt.Key.Key_Home else len(self.text), keep)
            return True

        if k in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            back = k == Qt.Key.Key_Backspace

            if hi > lo:
                self.replace("")
            elif ctrl:
                at = self.word(self.caret, -1 if back else 1)

                self.replace_at(min(at, self.caret), max(at, self.caret), "")
            elif back:
                self.replace_at(self.caret - 1, self.caret, "")
            else:
                self.replace_at(self.caret, self.caret + 1, "")

            return True

        if ev.text() and ev.text().isprintable() and (alt or not ctrl):
            self.replace(ev.text())
            return True

        return False

    def laid_out(self, at: float, fm, rect) -> None:
        """Called by the painter: x of character 0, the metrics it was drawn
        in, and the box a click has to land in to be this field's."""
        self.at, self.fm, self.rect = at, fm, rect

    def index_at(self, x: float) -> int:
        """The caret gap nearest this x in the last frame's geometry, by
        bisecting prefix widths, then checking the last few one by one."""
        if self.fm is None or not self.text:
            return 0

        want = x - self.at
        lo, hi = 0, len(self.text)

        while hi - lo > 4:
            mid = (lo + hi) // 2

            if self.fm.horizontalAdvance(self.text[:mid]) < want:
                lo = mid
            else:
                hi = mid

        best, near = lo, abs(want - self.fm.horizontalAdvance(self.text[:lo]))

        for i in range(lo + 1, hi + 1):
            gap = abs(want - self.fm.horizontalAdvance(self.text[:i]))

            if gap < near:
                best, near = i, gap

        return best

    def under(self, pos) -> bool:
        return self.rect is not None and self.rect.contains(pos)

    def press(self, pos, keep: bool = False) -> bool:
        """Put the caret where the click landed. False if it landed elsewhere."""
        if not self.under(pos):
            return False

        self.picked = None

        self.go(self.index_at(pos.x()), keep)
        return True

    def drag_to(self, pos) -> None:
        """Carry on a selection the mouse is dragging out -- by whole words
        after a double click, keeping the word that was picked."""
        at = self.index_at(pos.x())

        if self.picked is not None and self.text:
            lo, hi = self.picked

            if at > hi:
                self.sel, self.caret = lo, self._run(at - 1)[1]
            elif at < lo:
                self.sel, self.caret = hi, self._run(at)[0]
            else:
                self.sel, self.caret = lo, hi

            return

        if self.sel is None:
            self.sel = self.caret

        self.caret = at

    def _run(self, at: int) -> tuple[int, int]:
        """The run of word or of blank holding character `at`."""
        n = len(self.text)
        at = max(0, min(at, n - 1))
        blank = self.text[at].isspace()
        lo = hi = at

        while lo > 0 and self.text[lo - 1].isspace() == blank:
            lo -= 1

        while hi < n and self.text[hi].isspace() == blank:
            hi += 1

        return lo, hi

    def pick_word(self, pos) -> bool:
        """Double click: the run of word or of blank under the pointer."""
        if not self.under(pos) or not self.text:
            return self.under(pos)

        n = len(self.text)
        at = min(self.index_at(pos.x()), n - 1)

        if self.text[at].isspace() and at > 0 and not self.text[at - 1].isspace():
            at -= 1

        self.sel, self.caret = self.picked = self._run(at)

        return True
