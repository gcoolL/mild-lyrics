"""The cursor moved by keys, and kept in view."""

from __future__ import annotations

from PyQt6.QtCore import Qt

from .. import ops
from .common import Row


class Cursor:
    """The cursor moved by keys, and kept in view."""

    # ------------------------------------------------------------ scrolling
    def reveal_row(self, r: Row) -> None:
        bar = self.verticalScrollBar()
        top, bottom = r.top - bar.value(), r.top + r.height - bar.value()
        H = self.viewport().height()

        if top < H * 0.2:
            bar.setValue(int(r.top - H * 0.2))
        elif bottom > H * 0.85:
            bar.setValue(int(r.top + r.height - H * 0.85))

    def reveal_cursor(self) -> None:
        row = self.row_of(*self.cursor[:2])

        if row is not None:
            self.reveal_row(row)

    # ------------------------------------------------------- moving the cursor
    TAP_ALL, TAP_LEAD, TAP_BG = "all", "lead", "bg"

    def taps(self, voice: int) -> bool:
        """Whether the tapping choice times this voice: 0 the lead, 1.. an
        ad-lib. "Ad-libs only" leaves the leads alone and "Lines only" the
        ad-libs; the timing keys refuse what it leaves out."""
        if voice == 0:
            return self.tap_mode != self.TAP_BG

        return self.tap_mode != self.TAP_LEAD

    def walk(self, lines=None) -> list:
        """Every chip in the order it sounds: by time where known, else by
        lead_in, with untimed sentinels sorting on the right side of the
        lead. `tap_mode` filters. `lines`, a range, walks only those: the
        order is line by line, so a part of it is that part of the whole."""
        mode = self.tap_mode
        out = []

        for i in range(len(self.doc.lines)) if lines is None else lines:
            ln = self.doc.lines[i]
            groups = []

            if mode != self.TAP_BG:
                groups.append((0, ln.lead))

            if mode != self.TAP_LEAD:
                groups += [(v, g) for v, g in enumerate(ln.groups()) if v]

            def when(pair):
                v, g = pair
                a = g.span()[0]

                if v == 0:
                    return (a if a is not None else 0.0, 0)

                if getattr(g, "lead_in", False):
                    return (float("-inf"), v)

                return (a if a is not None else float("inf"), v)

            groups.sort(key=when)
            for v, g in groups:
                out += [(i, v, n) for n in range(len(g.syls))]

        return out

    def chips_from(self, line: int):
        """walk() from `line` to the end, made only as it is read."""
        for i in range(max(0, line), len(self.doc.lines)):
            yield from self.walk(range(i, i + 1))

    def step(self, delta: int, over_lines: bool = True) -> bool:
        """The next chip, walking into the next voice and the next line."""
        line, voice, k = self.cursor
        n = len(self.doc.lines)

        if not 0 <= line < n:
            return False

        # Only the lines around the cursor, widened until the step lands
        # inside them: walking a 5000-line song on every tap was most of it.
        reach = 4

        while True:
            lo, hi = max(0, line - reach), min(n, line + reach + 1)
            order = self.walk(range(lo, hi))
            mine = [x for x, (i, _v, _k) in enumerate(order) if i == line]

            if not mine or ((lo == 0 or mine[0] + delta >= 0)
                            and (hi == n or mine[-1] + delta < len(order))):
                break

            reach *= 4

        if not order:
            return False

        try:
            at = order.index((line, voice, k))
        except ValueError:
            near = [n for n, (i, v, _k) in enumerate(order)
                    if (i, v) == (line, voice)]

            if not near:
                near = [n for n, (i, _v, _k) in enumerate(order) if i == line]

            if not near:
                return False

            at = min(near, key=lambda n: abs(order[n][2] - k))

            self.set_cursor(*order[at])
            if order[at][2] == k:
                return True

        want = at + delta

        if not 0 <= want < len(order):
            return False

        if not over_lines and order[want][0] != line:
            return False

        self.set_cursor(*order[want])
        return True

    def settle_cursor(self) -> tuple:
        """Bring the cursor back to the selected line, so a timing key only
        stamps there; a multi-line selection is left alone."""
        rows = self.selected_rows()

        if len(rows) != 1 or self.cursor[:2] in self.selection:
            return self.cursor

        line, voice = rows[0]
        g = self.doc.group(line, voice)

        if g is None or not g.syls:
            return self.cursor

        self.set_cursor(line, voice, 0)
        return self.cursor

    def step_line(self, delta: int) -> bool:
        """The next line, stepped from the far end of the selection (not the
        word cursor); the selection becomes the line arrived at."""
        rows = self.selected_rows()
        at = ((max if delta > 0 else min)(i for i, _v in rows) if rows
              else self.cursor[0])
        line = at + delta

        if not 0 <= line < len(self.doc.lines):
            return False

        self.word_sel = set()
        self._word_anchor = None

        self.select([(line, 0)])
        self.set_cursor(line, 0, 0)
        return True

    def keyPressEvent(self, ev) -> None:                  # noqa: N802 (Qt name)
        key = ev.key()

        if self.picking is not None and key in (
                Qt.Key.Key_Escape, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.end_pick()
            self.said.emit("done")
            return

        if key in (Qt.Key.Key_Tab, Qt.Key.Key_Right):
            self.step(1)
        elif key in (Qt.Key.Key_Backtab, Qt.Key.Key_Left):
            self.step(-1)
        elif key == Qt.Key.Key_Down:
            self.step_line(1)
        elif key == Qt.Key.Key_Up:
            self.step_line(-1)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            one = self.picked_syllable()

            if one:
                line, voice, k = one

                self._edit(lambda: ops.delete_syllables(self.doc, line, voice,
                                                        k, k))

                self.word_sel = set()
            elif self.word_sel:
                picks = self.selected_words()

                self._edit(lambda: ops.delete_words(self.doc, picks))

                self.word_sel = set()
            elif self.loose:
                self.said.emit("nothing is selected")
            else:
                rows = self.selected_rows() or [self.cursor[:2]]

                self._edit(lambda: ops.delete_rows(self.doc, rows))
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_F2):
            self._edit_current()
        elif key == Qt.Key.Key_Escape and self._drag is None:
            self.let_go()
        elif key == Qt.Key.Key_A and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.select([(r.line, r.voice) for r in self.rows])
        else:
            super().keyPressEvent(ev)
            return

        ev.accept()
