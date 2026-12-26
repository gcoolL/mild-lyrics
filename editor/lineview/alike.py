"""Picking the lines sung like this one."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor

from .. import ops
from ..widgets import theme as T
from .common import Row


class Alike:
    """Picking the lines sung like this one."""

    # ------------------------------------------------- picking lines sung like
    def pick_alike(self, span: list) -> None:
        """Wait for clicks on the lines `span` is sung like -- as many as
        there are: each one clicked joins them (ops.make_alike). The lines
        already sung alike with them are lit in blue, the lines that would
        do faintly in green, the block under the pointer brightly (red where
        it would not do); a click that will not do says why. Esc, Enter, a right-click or a click on
        the lines themselves: done."""
        span = list(range(min(span), max(span) + 1))
        why = ops.alike_blocked(self.doc, span)
        ok = ops.alike_candidates(self.doc, span) if why is None else []
        n = len(span)

        if why is None and not ok:
            counts = "·".join(str(ops.sung(self.doc, self.doc.lines[i]))
                              for i in span)
            why = (f"no other {'line is' if n == 1 else f'{n} lines are'} "
                   f"sung in {counts} syllables — split or join syllables "
                   "where the count is off")

        if why is not None:
            self.said.emit(why)
            return

        self.picking = span

        self._pick_refresh(ok)
        self.viewport().setMouseTracking(True)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocus()

        where = (f"line {span[0] + 1}" if n == 1
                 else f"lines {span[0] + 1}–{span[-1] + 1}")

        self.said.emit(f"{where}: click every "
                       f"{'line' if n == 1 else 'first line of the lines'} "
                       "sung the same way — the green ones fit · Esc or "
                       "Enter when done")
        self.viewport().update()

    def _pick_refresh(self, ok: list | None = None) -> None:
        """What the pick lights up, read afresh after each click."""
        span = self.picking
        n = len(span)

        if ok is None:
            ok = ops.alike_candidates(self.doc, span)

        run = ops.run_at(self.doc, span[0])
        self._pick_mates = ({at + o for at, got in ops.places(self.doc, run[0])
                             for o in range(got)} - set(span)
                            if run is not None else set())
        self._pick_ok = {q + o for q in ok for o in range(n)}
        self._pick_at = None
        self._pick_fit = None

    def end_pick(self) -> None:
        if self.picking is None:
            return

        self.picking = None
        self._pick_at = None

        self.viewport().setMouseTracking(False)
        self.viewport().unsetCursor()
        self.viewport().update()

    def _pick_line(self, y: float) -> int | None:
        yy = y + self.verticalScrollBar().value()

        return next((r.line for r in self.rows_in(yy, yy + 2)
                     if r.top - 2 <= yy < r.top - 2 + r.height), None)

    def _pick_press(self, ev) -> None:
        span = self.picking
        q = self._pick_line(ev.position().y())

        if (ev.button() != Qt.MouseButton.LeftButton
                or (q is not None and span[0] <= q <= span[-1])):
            self.end_pick()
            self.said.emit("done")
            return

        if q is None:
            return

        why = ops.alike_why(self.doc, span, q)

        if why is not None:
            self.said.emit(why)
            return

        def go():
            said = ops.make_alike(self.doc, span, q)

            return said and (said + " · click more, or Esc when done")

        self._edit(go)
        if self.picking is None:
            return

        # A pairing carried on grows the lines being paired with it.
        run = ops.run_at(self.doc, span[0])

        if run is not None and run[1] <= span[0] \
                and span[-1] < run[1] + run[2]:
            self.picking = list(range(run[1], run[1] + run[2]))

        self._pick_refresh()
        self.viewport().update()

    def _pick_tint(self, p, r: Row, top: float, W: float) -> None:
        """The lines being paired and those sung alike with them already,
        the lines that would do, and the block under the pointer."""
        span = self.picking
        n = len(span)
        at = self._pick_at
        hue = None

        if span[0] <= r.line <= span[-1]:
            hue = QColor(T.LEAD)

            hue.setAlpha(70)
        elif at is not None and at <= r.line < at + n:
            if self._pick_fit is None:
                self._pick_fit = ops.alike_why(self.doc, span, at) is None

            hue = QColor(T.DUET if self._pick_fit else
                         T.LEAD if r.line in self._pick_mates else T.WARN)

            hue.setAlpha(60)
        elif r.line in self._pick_mates:
            hue = QColor(T.LEAD)

            hue.setAlpha(40)
        elif r.line in self._pick_ok:
            hue = QColor(T.DUET)

            hue.setAlpha(28)

        if hue is not None:
            p.fillRect(QRectF(0, top - 2, W, r.height), hue)
