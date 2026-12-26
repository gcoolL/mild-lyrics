"""Rows and words dragged elsewhere, and what lies under a point."""

from __future__ import annotations

from PyQt6.QtCore import QPointF

from .. import ops


class Dragging:
    """Rows and words dragged elsewhere, and what lies under a point."""

    # ---------------------------------------------------------- dragging rows
    def word_order(self) -> list:
        """Every word in the document, in the order it is drawn."""
        out = []

        for r in self.rows:
            g = self.doc.group(r.line, r.voice)

            if g is None:
                continue

            out += [(r.line, r.voice, w) for w in range(len(g.words()))]

        return out

    def word_at(self, line: int, voice: int, syl: int):
        """Which word a syllable belongs to."""
        g = self.doc.group(line, voice)

        if g is None:
            return None

        for w, run in enumerate(g.words()):
            if syl in run:
                return (line, voice, w)

        return None

    def selected_words(self) -> list:
        return sorted(p for p in self.word_sel
                      if 0 <= p[0] < len(self.doc.lines))

    def picked_syllable(self):
        """(line, voice, k) when one syllable of a word is picked (the cursor
        on one of its syllables), so Delete takes the syllable, not the
        word."""
        if len(self.word_sel) != 1:
            return None

        line, voice, k = self.cursor

        if self.word_at(line, voice, k) not in self.word_sel:
            return None

        g = self.doc.group(line, voice)
        run = next((r for r in g.words() if k in r), []) if g else []

        return (line, voice, k) if len(run) > 1 else None

    def _word_drop_at(self, x: float, y: float):
        """Where a dragged word would go: (row, index among that row's words)."""
        spot = self._drop_at(y)

        if spot is None:
            return None

        row = spot["row"]
        g = self.doc.group(row.line, row.voice)

        if g is None:
            return None

        runs = g.words()
        best, at, mark = 1e9, len(runs), None

        for w, run in enumerate(runs):
            if run[0] >= len(row.chips):
                break

            box = row.chips[run[0]]

            for edge, index in ((box.left(), w),
                                (row.chips[min(run[-1], len(row.chips) - 1)]
                                 .right(), w + 1)):
                if abs(x - edge) < best:
                    best, at, mark = abs(x - edge), index, (edge, box.top(),
                                                           box.height())

        if mark is None and row.chips:
            mark = (row.chips[-1].right(), row.chips[-1].top(),
                    row.chips[-1].height())

        return {"row": row, "at": at, "mark": mark}

    def _drop_at(self, y: float):
        """What a drop at `y` would mean, as a dict, or None.

        Rows, not lines: dropping among a line's backing voices puts the
        dragged one in that place, and dropping on a lead moves a whole line.
        """
        if not self.rows:
            return None

        y += self.verticalScrollBar().value()

        below = self.rows_in(y, float("inf"))
        row = below[0] if below else self.rows[-1]
        lower = y > row.top + row.height / 2

        return {"row": row, "after": lower,
                "y": row.top + (row.height if lower else 0)}

    def _apply_drop(self, drag: dict, spot: dict) -> None:
        if drag.get("words"):
            row = spot["row"]

            self._edit(lambda: ops.move_words(self.doc, drag["words"],
                                              row.line, row.voice, spot["at"]))

            self.word_sel = set()

            return

        line, voice = drag["row"]
        row, after = spot["row"], spot["after"]

        if voice == 0:
            to = row.line + (1 if after else 0)

            # Dropped on: which side of a heading it lands is that line's.
            self._edit(lambda: ops.reorder_lines(self.doc, [line], to, row.line))
            return

        if row.voice == 0:
            self._edit(lambda: ops.move_backing(
                self.doc, line, voice, row.line,
                None if after else 0))
            return

        at = (row.voice - 1) + (1 if after else 0)

        if row.line == line and at > voice - 1:
            at -= 1

        self._edit(lambda: ops.move_backing(self.doc, line, voice,
                                            row.line, at))

    # ---------------------------------------------------------- hit testing
    def _hit(self, x: float, y: float):
        """(row, chip index or None) under the pointer, or (None, None)."""
        y += self.verticalScrollBar().value()
        for r in self.rows_in(y, y + 2)[:1]:
            for k, rect in enumerate(r.chips):
                if rect.adjusted(-1, -1, 1, 1).contains(QPointF(x, y)):
                    return r, k

            return r, None

        return None, None
