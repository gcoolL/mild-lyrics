"""Readings typed under the words."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt, QTimer

import lyric_doc as SL
from ..widgets import theme as T
from .boxes import _ReadingBox
from .common import _box_style, Row


class Readings:
    """Readings typed under the words."""

    # ----------------------------------------------------------- readings
    def _roman_hit(self, x: float, y: float):
        """(row, syllable index or -1 for the line's reading), or None."""
        yy = y + self.verticalScrollBar().value()
        pt = QPointF(x, yy)

        for r in self.rows_in(yy, yy + 2)[:1]:
            if r.rline is not None and r.rline.contains(pt):
                return r, -1

            if r.roman == "syl":
                g = self.doc.group(r.line, r.voice)

                for k, rect in enumerate(r.chips):
                    if (rect.contains(pt) and g is not None
                            and k < len(g.syls)
                            and SL.needs_roman(g.syls[k].text)
                            and pt.y() >= rect.bottom() - self._rom_h):
                        return r, k

        return None

    def roman_order(self) -> list:
        """Every place a reading can be typed, in the order they are drawn."""
        out = []

        for r in self.rows:
            if r.roman == "line":
                out.append((r.line, r.voice, -1))
            elif r.roman == "syl":
                g = self.doc.group(r.line, r.voice)

                if g is not None:
                    out += [(r.line, r.voice, k) for k in range(len(g.syls))
                            if SL.needs_roman(g.syls[k].text)]

        return out

    def edit_roman(self, line: int, voice: int, k: int) -> None:
        """A box where the reading is, for typing it. Enter keeps it, Tab
        keeps it and moves to the next one, Esc leaves it as it was."""
        self.commit_roman()

        g = self.doc.group(line, voice)

        if g is None or (k >= 0 and not 0 <= k < len(g.syls)):
            return

        ed = _ReadingBox(g.roman_text() if k < 0 else g.syls[k].roman,
                         self.viewport())

        ed.setFont(self.roman_font())
        ed.setStyleSheet(_box_style(self.roman_font()))
        ed.setAlignment(Qt.AlignmentFlag.AlignLeft if k < 0
                        else Qt.AlignmentFlag.AlignCenter)
        ed.selectAll()
        ed.done.connect(self._roman_done)

        self.reditor, self._redit_at = ed, (line, voice, k)

        self._place_reditor()
        ed.show()
        ed.setFocus()

    def _place_reditor(self) -> None:
        if not self.reditor or not self._redit_at:
            return

        line, voice, k = self._redit_at
        off = self.verticalScrollBar().value()
        r = self.row_of(line, voice)

        if r is None:
            return

        if k < 0 and r.rline is not None:
            box = r.rline.translated(0, -off)

            self.reditor.setGeometry(int(box.x()), int(box.y()),
                                     max(T.px(320), int(self.viewport()
                                         .width() * 0.6)), int(box.height()))
        elif 0 <= k < len(r.chips):
            box = r.chips[k].translated(0, -off)

            self.reditor.setGeometry(int(box.x()) - T.px(4),
                                     int(box.bottom() - self._rom_h),
                                     max(T.px(64), int(box.width()) + T.px(8)),
                                     int(self._rom_h))

    def _roman_done(self, how: str) -> None:
        ed, at = self.reditor, self._redit_at

        if ed is None or at is None:
            return

        self.reditor, self._redit_at = None, None
        text = ed.text()

        ed.deleteLater()
        self.setFocus()
        if how != "cancel":
            line, voice, k = at
            g = self.doc.group(line, voice)
            was = (g.roman_text() if k < 0 else g.syls[k].roman) if g else ""

            if g is not None and text.strip() != (was or "").strip():
                self.roman_edited.emit(line, voice, k, text)

        if how in ("next", "back"):
            QTimer.singleShot(0, lambda: self._roman_step(at, how == "back"))

    def _roman_step(self, at: tuple, back: bool) -> None:
        self._layout()

        order = self.roman_order()

        if at not in order:
            return

        n = order.index(at) + (-1 if back else 1)

        if 0 <= n < len(order):
            line, voice, k = order[n]
            row = self.row_for(line, voice)

            if row is not None:
                self.reveal_row(row)

            self.edit_roman(line, voice, k)

    def commit_roman(self) -> None:
        if self.reditor is not None:
            self._roman_done("keep")

    def _span(self, r: Row):
        g = self.doc.group(r.line, r.voice)

        if g is None:
            return None, None

        a, b = g.span()

        if a is None and r.voice == 0:
            ln = self.doc.lines[r.line]

            return ln.start, ln.end

        return a, b
