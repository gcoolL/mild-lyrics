"""The mouse."""

from __future__ import annotations

from PyQt6.QtCore import Qt

from .. import model as M

LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
CTRL = Qt.KeyboardModifier.ControlModifier


def _run_of(order: list, frm, to) -> list:
    """`order` from one entry to the other, whichever comes first; the second
    alone where the first is not in it any more."""
    b = order.index(to)
    a = order.index(frm) if frm in order else b
    lo, hi = sorted((a, b))

    return order[lo:hi + 1]


class Pointer:
    """The mouse."""

    # --------------------------------------------------------------- mouse
    def mousePressEvent(self, ev) -> None:                # noqa: N802 (Qt name)
        self.commit_edit()
        self.commit_roman()
        if self.picking is not None:
            self._pick_press(ev)
            return

        x, y = ev.position().x(), ev.position().y()
        head = self._head_at(y)

        if head is not None:
            self._head_press(head, ev)
            return

        if ev.button() == LEFT and self._press_extras(x, y):
            return

        r, k = self._hit(x, y)

        if r is None:
            below = y + self.verticalScrollBar().value()

            if (ev.button() == LEFT and self.rows
                    and below > self.rows[-1].top + self.rows[-1].height):
                self.let_go()

            return

        self.loose = False

        if self.mode == "drag" and ev.button() == LEFT:
            self.arm(r.line, r.voice)
            if k is not None:
                self.set_cursor(r.line, r.voice, k)

            return

        mods = ev.modifiers()
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        plain = not alt and not mods & (SHIFT | CTRL)
        here = (r.line, r.voice)

        if ev.button() == LEFT and self.mode != "preview" and (k is None or alt):
            self._drag = {"row": here, "y0": y, "live": False, "spot": None}

        word = self.word_at(r.line, r.voice, k) if k is not None else None

        # Pressing on a word already among several picked keeps them all, so a
        # run can be dragged; a press that is not a drag narrows on release.
        if (plain and word is not None and len(self.word_sel) > 1
                and word in self.word_sel):
            self._press_picked(ev, here, k, word)
        elif (plain and ev.button() == RIGHT and len(self.selection) > 1
                and here in self.selection):
            self._press_selected(ev, here)
        else:
            self._pick_row(here, mods)
            if k is None:
                self._press_beside(ev, here)
            else:
                self._press_word(ev, here, k, word, alt)

        self.viewport().update()

    def _press_extras(self, x: float, y: float) -> bool:
        """A left press on what hangs off a row: its note, a reading, the "+".
        True where it was one."""
        if self.noted and self.on_note is not None:
            down = float(y) + self.verticalScrollBar().value()

            for line, box in self._note_at.items():
                if line in self.noted and box.contains(float(x), down):
                    self.on_note(line)
                    return True

        got = self._roman_hit(x, y)

        if got is not None:
            r, k = got

            self.select([(r.line, r.voice)])
            self.edit_roman(r.line, r.voice, k)
            self.viewport().update()
            return True

        plus = self._plus_at(x, y) if self.mode != "preview" else None

        if plus is None:
            return False

        self.select([(plus.line, plus.voice)])
        self.add_word_at_end(plus)
        return True

    def _press_picked(self, ev, here: tuple, k: int, word: tuple) -> None:
        """On one of several picked words: a drag of them all, or their menu."""
        self.cursor = (*here, k)

        self.cursor_changed.emit(*self.cursor)
        if ev.button() == LEFT:
            self._drag = {**self._word_drag(ev, here), "narrow": word}
        elif ev.button() == RIGHT:
            self.chip_menu(ev.globalPosition().toPoint())

    def _press_selected(self, ev, here: tuple) -> None:
        """A right press on one of several selected rows: the menu for all."""
        g = self.doc.group(*here)
        syl = min(self.cursor[2], len(g.syls) - 1) if g is not None and g.syls else 0
        self.cursor = (*here, syl)

        self.cursor_changed.emit(*self.cursor)
        self.line_menu(ev.globalPosition().toPoint())

    def _pick_row(self, here: tuple, mods) -> None:
        """The row pressed on, selected: Shift the run up to it, Ctrl added or
        taken away, else it alone."""
        if mods & SHIFT:
            order = [(x.line, x.voice) for x in self.rows]

            self.select(_run_of(order, self._anchor, here), anchor=False)
        elif mods & CTRL:
            self.selection ^= {here}

            self._anchor = here
            self.loose = not self.selection     # the last one taken away

            self.selection_changed.emit()
        else:
            self.select([here])

    def _press_beside(self, ev, here: tuple) -> None:
        """Beside a row's words: no word picked, the cursor on its first one."""
        self.word_sel = set()

        if here in self.selection:
            g = self.doc.group(*here)

            if g is not None and g.syls:
                self.cursor = (*here, 0)

                self.cursor_changed.emit(*self.cursor)

        if ev.button() == RIGHT:
            self.line_menu(ev.globalPosition().toPoint())

    def _press_word(self, ev, here: tuple, k: int, word: tuple | None,
                    alt: bool) -> None:
        """On a word: it is picked as its row was, and may be dragged from
        here (with Alt the row is, see mousePressEvent)."""
        self.cursor = (*here, k)

        if word is not None and ev.button() == LEFT:
            mods = ev.modifiers()

            if mods & SHIFT:
                self.word_sel = set(_run_of(self.word_order(),
                                            self._word_anchor or word, word))
            else:
                self.word_sel = self.word_sel ^ {word} if mods & CTRL else {word}
                self._word_anchor = word

            if not alt:
                self._drag = self._word_drag(ev, here)

        self.cursor_changed.emit(*self.cursor)
        if ev.button() == RIGHT:
            self.chip_menu(ev.globalPosition().toPoint())

    def _word_drag(self, ev, here: tuple) -> dict:
        """A drag of the picked words, not begun until the pointer moves."""
        return {"words": self.selected_words(), "row": here,
                "y0": ev.position().y(), "x0": ev.position().x(),
                "live": False, "spot": None}

    def mouseMoveEvent(self, ev) -> None:                 # noqa: N802 (Qt name)
        if self.picking is not None:
            at = self._pick_line(ev.position().y())

            if at != self._pick_at:
                self._pick_at, self._pick_fit = at, None

                self.viewport().update()

            return

        if self._drag is None:
            return

        y = ev.position().y()
        moved = max(abs(y - self._drag["y0"]),
                    abs(ev.position().x() - self._drag.get("x0", 0.0))
                    if self._drag.get("words") else 0.0)

        if not self._drag["live"] and moved > 6:
            self._drag["live"] = True

            self.setCursor(Qt.CursorShape.ClosedHandCursor)

        if self._drag["live"]:
            self._drag["spot"] = (
                self._word_drop_at(ev.position().x(), y)
                if self._drag.get("words") else self._drop_at(y))

            self.viewport().update()

    def mouseReleaseEvent(self, _ev) -> None:             # noqa: N802 (Qt name)
        drag, self._drag = self._drag, None

        if drag is None:
            return

        self.unsetCursor()
        if drag["live"] and drag["spot"]:
            self._apply_drop(drag, drag["spot"])
        elif drag.get("narrow") is not None:
            line, voice, _w = drag["narrow"]
            self.word_sel = {drag["narrow"]}
            self._word_anchor = drag["narrow"]

            self.select([(line, voice)])

        self.viewport().update()

    def mouseDoubleClickEvent(self, ev) -> None:          # noqa: N802 (Qt name)
        r, k = self._hit(ev.position().x(), ev.position().y())

        if r is None:
            return

        if self.mode == "drag":
            s = (self.doc.group(r.line, r.voice) or M.Group()).syls
            when = (s[k].start if k is not None and k < len(s)
                    and s[k].timed else self._span(r)[0])

            if when is not None:
                self.seek_to.emit(when)

            return

        if k is None:
            a, _b = self._span(r)

            if a is not None:
                self.seek_to.emit(a)

            return

        self.edit_chip(r, k)

    def wheelEvent(self, ev) -> None:                     # noqa: N802 (Qt name)
        self.commit_edit()
        self.commit_roman()
        super().wheelEvent(ev)
