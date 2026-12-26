"""Rows, words and headings drawn."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PyQt6.QtWidgets import QToolTip

import lyric_doc as SL
from .. import model as M, ops, song_parts as SP
from ..widgets import gpu as GPU, theme as T
from . import inks
from .boxes import _WordBox
from .common import _box_style, _fmt, Head, NUM_PX, PART_HUES, Row, TIME_PX


class Painting:
    """Rows, words and headings drawn."""

    # -------------------------------------------------------------- drawing
    def _note_pill(self, p, r: Row, off: float, n: int) -> None:
        """'✎ n' just past the line's last word: somebody left a note."""
        end = r.plus if r.plus is not None else (r.chips[-1] if r.chips else None)

        if end is None:
            return

        box = QRectF(end.right() + T.px(8), end.top() - off + 2,
                     T.px(34), end.height() - 4)
        self._note_at[r.line] = box.translated(0, off)

        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 212, 94, 210))
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        p.setPen(QPen(QColor(20, 20, 24), 1))
        p.setFont(T.font(11, 700))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), f"✎ {n}")
        p.restore()

    def _synced_tag(self, p, r: Row, off: float, W: float, colour: str,
                    name: str) -> None:
        """'● Sam' past the line's end (and its note): who last timed it."""
        end = r.plus if r.plus is not None else (r.chips[-1] if r.chips else None)

        if end is None:
            return

        x = end.right() + T.px(8)

        if r.line in self.noted:
            x += T.px(34) + T.px(6)

        right = W - (self.m["times"] if self.mode != "edit" else 0) - T.px(10)

        if right - x < T.px(24):
            return

        p.save()
        p.setFont(T.font(11, 600))

        fm = QFontMetricsF(p.font())
        text = fm.elidedText(f"● {name}", Qt.TextElideMode.ElideRight, right - x)
        hue = QColor(colour)

        hue.setAlpha(200)
        p.setPen(QPen(hue, 1))
        p.drawText(QRectF(x, end.top() - off, right - x, end.height()),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   text)
        p.restore()

    def viewportEvent(self, ev) -> bool:                  # noqa: N802 (Qt name)
        if ev.type() == QEvent.Type.ToolTip and self._run_tip(ev):
            return True

        if ev.type() == QEvent.Type.ToolTip and self.noted:
            y = ev.pos().y() + self.verticalScrollBar().value()

            for line, box in self._note_at.items():
                if line in self.noted and box.contains(float(ev.pos().x()), float(y)):
                    QToolTip.showText(ev.globalPos(), self.noted[line][1], self)
                    return True

        return super().viewportEvent(ev)

    def _run_tip(self, ev) -> bool:
        """Over a group's bar: which run it is, and for a dashed stretch, that
        the line is in it by its syllables."""
        if not T.px(36) <= ev.pos().x() <= T.px(50):
            return False

        y = ev.pos().y() + self.verticalScrollBar().value()
        row = next((r for r in self.rows_in(y, y)
                    if r.top <= y < r.top + r.height), None)
        run = self.runs.get(row.line) if row is not None else None

        if run is None:
            return False

        _n, first, last = run
        tip = f"grouped: lines {first + 1}–{last + 1}, timed as one"

        if row.line in self.by_syl:
            n = ops.sung(self.doc, self.doc.lines[row.line])

            tip += (f"\nline {row.line + 1} by its syllables — other words "
                    f"from the lines it is timed from, sung in the same {n}")

        QToolTip.showText(ev.globalPos(), tip, self)
        return True

    def paintEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        canvas = self.viewport().gl_canvas

        if GPU.live(canvas):
            # Asked by Qt itself -- a scroll, an expose -- rather than by an
            # update, which goes straight to the canvas.
            canvas.update()
            return

        self._paint_region = _ev.region()

        try:
            self.paint_onto(QPainter(self.viewport()))
        finally:
            self._paint_region = None

    def paint_onto(self, p: QPainter) -> None:
        """The list, into `p` -- the viewport's own painter or its GPU
        canvas's -- which is ended here."""
        try:
            self._paint(p)
        finally:
            p.end()

    def _clip_of(self, p: QPainter) -> QRectF | None:
        """The part of the viewport this paint can change, or None for all
        of it: the canvas's clip on the GPU, the repaint region on the CPU.
        Rows wholly outside it are not drawn -- they would be clipped away."""
        if p.hasClipping():
            return p.clipBoundingRect()

        reg = self._paint_region

        if reg is None or reg.isEmpty():
            return None

        return QRectF(reg.boundingRect())

    def _paint(self, p: QPainter) -> None:
        self._layout()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        W, H = self.viewport().width(), self.viewport().height()

        p.fillRect(0, 0, W, H, inks.BG)

        off = self.verticalScrollBar().value()
        fm = QFontMetricsF(self.font())
        clip = self._clip_of(p)

        for h in self.heads:
            top = h.top - off

            if top + h.height >= 0 and top <= H and (clip is None or (
                    top + h.height >= clip.top() and top <= clip.bottom())):
                self._head(p, h, off, W)

        first, last = -20.0, H + 20.0
        self._across = (0.0, float(W)) if clip is None else (clip.left(), clip.right())

        if clip is not None:
            first = max(first, clip.top() - 6)
            last = min(last, clip.bottom() + 6)

        for r in self.rows_in(off + first, off + last):
            self._row(p, r, r.top - off, W, fm)

        if not self.rows:
            p.setPen(QPen(inks.DIM, 1))
            p.drawText(QRectF(0, 0, W, H), int(Qt.AlignmentFlag.AlignCenter),
                       "no lines yet")

        spot = (self._drag or {}).get("spot")

        if spot and self._drag.get("live"):
            self._drop_mark(p, spot, off, W)

    def _drop_mark(self, p, spot: dict, off: float, W: float) -> None:
        """Where what is being dragged would land: beside a word, or a line
        across between two rows."""
        p.setPen(QPen(T.q(T.LEAD), 2))

        if spot.get("mark"):
            x, top, tall = spot["mark"]
            knob, size = QPointF(x, top - off - 4), 3.0

            p.drawLine(QPointF(x, top - off - 3), QPointF(x, top - off + tall + 3))
        else:
            y = spot["y"] - off
            knob, size = QPointF(6, y), 3.5

            p.drawLine(QPointF(4, y), QPointF(W - 4, y))

        p.setBrush(T.q(T.LEAD))
        p.drawEllipse(knob, size, size)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _head(self, p, h: Head, off: float, W: float) -> None:
        """A part's name on a pill, and a line across to the right of it."""
        pill = h.pill.translated(0, -off)
        y = pill.center().y()

        p.setPen(QPen(inks.RULE, 1))
        p.drawLine(QPointF(pill.right() + T.px(10), y), QPointF(W - T.px(12), y))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(inks.CHIP)
        p.drawRoundedRect(pill, pill.height() / 2, pill.height() / 2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(self.head_font())
        p.setPen(QPen(inks.TEXT if h.name else inks.DIM, 1))

        box = pill.adjusted(T.px(11), 0, -T.px(11), 0)
        middle = Qt.AlignmentFlag.AlignVCenter

        p.drawText(box, int(middle | Qt.AlignmentFlag.AlignLeft), h.name or SP.NONE)
        p.setPen(QPen(inks.DIM, 1))
        p.drawText(box, int(middle | Qt.AlignmentFlag.AlignRight), "▾")
        p.setFont(self.font())

    def _head_at(self, y: float) -> Head | None:
        y += self.verticalScrollBar().value()
        return next((h for h in self.heads
                     if h.top - 2 <= y <= h.top + h.height + 2), None)

    def _head_press(self, h: Head, ev) -> None:
        """A click on the name, or a right click beside it, opens its menu;
        anywhere else along the heading selects the part's lines."""
        at = ev.position()
        lines = [(i, 0) for i in range(h.first, h.last + 1)]
        on = h.pill.contains(at.x(), at.y() + self.verticalScrollBar().value())

        if on or ev.button() == Qt.MouseButton.RightButton:
            self._pop(self.head_menu(h), ev.globalPosition().toPoint())
        elif ev.button() == Qt.MouseButton.LeftButton:
            self.word_sel = set()
            add = ev.modifiers() & Qt.KeyboardModifier.ControlModifier

            self.select(lines + (list(self.selection) if add else []))

    def _row(self, p, r: Row, top: float, W: float, fm) -> None:
        """One row, from the back forward: what lies behind it, the gutter, the
        words, the rings on them, what hangs off its end, its times."""
        ln = self.doc.lines[r.line]
        g = self.doc.group(r.line, r.voice)
        off = self.verticalScrollBar().value()

        self._row_back(p, r, top, W)
        p.setPen(QPen(inks.RULE, 1))
        p.drawLine(QPointF(0, top + r.height - 3), QPointF(W, top + r.height - 3))
        self._run_bar(p, r, top, ln)
        if self._across[0] < self.m["gutter"]:
            self._row_gutter(p, r, top, ln, fm)

        p.setFont(self.font())
        self._row_words(p, r, g, off, fm)
        self._row_rings(p, r, off)

        if (r.plus is not None and self.mode != "preview"
                and self._adding != (r.line, r.voice)):
            self._plus(p, r.plus.translated(0, -off))

        if r.voice == 0 and r.line in self.noted:
            self._note_pill(p, r, off, self.noted[r.line][0])

        if r.voice == 0 and r.line in self.synced:
            self._synced_tag(p, r, off, W, *self.synced[r.line])

        if r.rline is not None:
            self._line_reading(p, r, g, off)

        if (self.mode == "drag" and self._lit_row is None
                and (r.line, r.voice) == self.next_row and r.chips):
            self._next_ring(p, r, off)

        if self.mode != "edit" and self._across[1] > W - self.m["times"]:
            self._row_times(p, r, top, W, fm)

    def _row_back(self, p, r: Row, top: float, W: float) -> None:
        """Behind the words: selected, found, held by somebody, being paired."""
        key = (r.line, r.voice)

        if key in self.selection:
            p.fillRect(QRectF(0, top - 2, W, r.height), inks.ROW_SEL)
            p.fillRect(QRectF(0, top - 2, 3, r.height), T.q(T.LEAD))

        if key in self.finds:
            p.fillRect(QRectF(0, top - 2, W, r.height),
                       T.q(T.LEAD, 90 if key == self.found else 40))

        hold = self.held.get(r.line)

        if hold is not None and len(hold) > 2 and hold[2]:
            # Your own claim: your colour, faint, and a doubled edge -- not
            # the solid one that means somebody else has it.
            hue = QColor(hold[0])

            hue.setAlpha(26)
            p.fillRect(QRectF(0, top - 2, W, r.height), hue)
            hue.setAlpha(230)
            p.fillRect(QRectF(W - 8, top - 2, 2, r.height), hue)
            p.fillRect(QRectF(W - 3, top - 2, 2, r.height), hue)
        elif hold is not None:
            # Somebody else's: their colour across it and down its right edge,
            # stronger where they claimed it than where they are just on it.
            hue = QColor(hold[0])

            hue.setAlpha(46 if hold[1] else 24)
            p.fillRect(QRectF(0, top - 2, W, r.height), hue)
            hue.setAlpha(230)
            p.fillRect(QRectF(W - 4, top - 2, 4, r.height), hue)

        if self.picking is not None:
            self._pick_tint(p, r, top, W)

    def _row_gutter(self, p, r: Row, top: float, ln, fm) -> None:
        """The line's number and "duet", or "bg" beside an ad-lib."""
        if r.voice == 0:
            p.setFont(T.font(NUM_PX, 500, mono=True))
            p.setPen(QPen(inks.NUM, 1))
            p.drawText(QRectF(T.px(6), top, T.px(34),
                              fm.height() + self.m["pad_y"] * 2),
                       int(Qt.AlignmentFlag.AlignRight
                           | Qt.AlignmentFlag.AlignVCenter), str(r.line + 1))
            if ln.agent != "v1":
                self._badge(p, T.px(48), top + 4, "duet", inks.DUET)
        else:
            self._badge(p, T.px(48), top + 4, "bg", inks.BADGE_BG)

    def _crosses(self, r: Row, run: list) -> bool:
        """Whether a word reaches into the part being painted (`_across`): in
        Preview that is the chips being sung, every frame."""
        a, b = self._across

        return any(r.chips[k].right() + 6 >= a and r.chips[k].left() - 6 <= b
                   for k in run)

    def _row_words(self, p, r: Row, g, off: float, fm) -> None:
        """The words, each picked one ringed when several are."""
        ink = inks.LEAD_INK if r.voice == 0 else inks.BACK_INK

        for w, run in enumerate(g.words()):
            run = [k for k in run if k < len(r.chips)]

            if not run or not self._crosses(r, run):
                continue

            self._word(p, r, g, run, off, ink, fm)
            if (r.line, r.voice, w) in self.word_sel and len(self.word_sel) > 1:
                parts = {}

                for k in run:
                    b = r.chips[k].translated(0, -off)
                    t = round(b.top())
                    parts[t] = parts[t].united(b) if t in parts else b

                p.setPen(QPen(T.q(T.LEAD), 1.6))
                p.setBrush(Qt.BrushStyle.NoBrush)
                for box in parts.values():
                    p.drawRoundedRect(box.adjusted(-1.5, -1.5, 1.5, 1.5),
                                      T.R_CHIP + 1, T.R_CHIP + 1)

    def _row_rings(self, p, r: Row, off: float) -> None:
        """Somebody else's cursor, and a syllable flashed amber."""
        theirs = self.held_at.get((r.line, r.voice))

        if theirs is not None and 0 <= theirs[0] < len(r.chips):
            p.setPen(QPen(QColor(theirs[1]), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(r.chips[theirs[0]].translated(0, -off)
                              .adjusted(-3, -3, 3, 3), T.R_CHIP + 2, T.R_CHIP + 2)

        lit = self.flashed.get((r.line, r.voice))

        if lit is not None and 0 <= lit < len(r.chips):
            amber = QColor("#e8a05c")

            p.setPen(QPen(amber, 2.5))
            amber.setAlpha(70)
            p.setBrush(amber)
            p.drawRoundedRect(r.chips[lit].translated(0, -off)
                              .adjusted(-3, -3, 3, 3), T.R_CHIP + 2, T.R_CHIP + 2)

    def _next_ring(self, p, r: Row, off: float) -> None:
        """A dashed ring round the row the next drag is for."""
        box = r.chips[0].translated(0, -off)

        for c in r.chips[1:]:
            box = box.united(c.translated(0, -off))

        pen = QPen(T.q(T.LEAD), 1.6)

        pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box.adjusted(-4, -3, 4, 3), T.R_CHIP + 3, T.R_CHIP + 3)

    def _row_times(self, p, r: Row, top: float, W: float, fm) -> None:
        """When the row is sung, at the right."""
        a, b = self._span(r)
        chosen = (r.line, r.voice) in self.selection

        p.setFont(T.font(TIME_PX, 500, mono=True))
        p.setPen(QPen(inks.TEXT if chosen else inks.DIM, 1))
        p.drawText(QRectF(W - self.m["times"], top, self.m["times"] - 8,
                          fm.height() + self.m["pad_y"] * 2),
                   int(Qt.AlignmentFlag.AlignRight
                       | Qt.AlignmentFlag.AlignVCenter),
                   f"{_fmt(a)} → {_fmt(b)}")
        p.setFont(self.font())

    def _run_bar(self, p, r: Row, top: float, ln) -> None:
        """The bracket down the gutter beside a run of a group: bright where
        timed, faint where waiting, dashed beside a line in the run by its
        syllables alone."""
        run = self.runs.get(r.line)

        if run is None:
            return

        n, first, last = run
        hue = QColor(PART_HUES[n % len(PART_HUES)])

        hue.setAlpha(230 if ops._full(ln) else 110)

        y0 = top - 2 + (T.px(6) if (r.line, r.voice) == (first, 0) else 0)
        y1 = top + r.height - 2

        if r.line == last and r.voice == len(ln.bg):
            y1 -= T.px(9)

        if r.line not in self.by_syl:
            p.fillRect(QRectF(T.px(42), y0, T.px(3), max(1.0, y1 - y0)), hue)
            return

        dash, gap = T.px(4), T.px(3)
        y = y0

        while y < y1:
            p.fillRect(QRectF(T.px(42), y, T.px(3), min(dash, y1 - y)), hue)
            y += dash + gap

    def _plus(self, p, box: QRectF) -> None:
        """The end-of-line "+": a new word on this line, no menu needed."""
        p.save()

        pen = QPen(T.q(T.FAINT), 1)

        pen.setStyle(Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(box.adjusted(0, 1, 0, -1), T.R_CHIP, T.R_CHIP)
        p.setFont(self.font())
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), "+")
        p.restore()

    def _plus_at(self, x: float, y: float):
        yy = y + self.verticalScrollBar().value()
        pt = QPointF(x, yy)

        return next((r for r in self.rows_in(yy, yy)
                     if r.plus is not None and r.plus.contains(pt)), None)

    def add_word_at_end(self, r: Row) -> None:
        """Open a box where the "+" was. The word joins the row on commit."""
        g = self.doc.group(r.line, r.voice)

        if g is None or r.plus is None:
            return

        self.commit_edit()

        self._edit_wide = False
        self._adding = (r.line, r.voice)
        self._edit_at = (r.line, r.voice, len(g.syls))
        self.cursor = (r.line, r.voice, max(0, len(g.syls) - 1))
        ed = _WordBox("", self.viewport())

        ed.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ed.setFont(self.font())
        ed.setStyleSheet(_box_style(self.font()))
        ed.done.connect(self._word_done)
        ed.editingFinished.connect(self.commit_edit)

        self.editor = ed

        self._place_editor()
        ed.show()
        ed.setFocus()
        self.viewport().update()

    def _commit_added(self, text: str) -> None:
        line, voice = self._adding
        self._adding = None
        g = self.doc.group(line, voice)

        if g is None or not text.strip():
            return

        k = len(g.syls)

        self.will_edit.emit()

        said = ops.insert_syllable(self.doc, line, voice, k, text)

        if said is None:
            return

        # insert_syllable makes it a word of its own; typed text may hold
        # spaces, which set_text turns into words.
        ops.set_text(self.doc, line, voice, k, text)

        said = self._auto_cut(line, voice, k, len(g.syls) - k - 1) or said

        self.edited.emit(said)

    def _badge(self, p, x: float, y: float, text: str, colour: QColor) -> None:
        """A small filled pill. Dark ink on it, because the fills are bright."""
        p.setFont(T.font(12, 600))

        fm = QFontMetricsF(p.font())
        box = QRectF(x, y, fm.horizontalAdvance(text) + 12, fm.height() + 3)

        p.setBrush(colour)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(box, T.R_BADGE, T.R_BADGE)
        p.setPen(QPen(inks.ON_ACCENT, 1))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _word(self, p, r: Row, g, run: list, off: float, ink, fm) -> None:
        """One word as a single block, with a seam per syllable inside it."""
        boxes = [r.chips[k].translated(0, -off) for k in run]
        reads = r.roman == "syl"
        rows = {}

        for k, box in zip(run, boxes):
            rows.setdefault(round(box.top()), []).append((k, box))

        for _top, part in rows.items():
            whole = part[0][1]

            for _k, b in part[1:]:
                whole = whole.united(b)

            timed = all(g.syls[k].timed for k, _b in part)

            if timed:
                p.setBrush(inks.CHIP)
                p.setPen(Qt.PenStyle.NoPen)
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(inks.RULE, 1))

            p.drawRoundedRect(whole, T.R_CHIP, T.R_CHIP)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for n, (k, box) in enumerate(part):
                on = (r.line, r.voice, k) == self.cursor

                self._chip(p, box, g.syls[k], on and not self.loose, ink, fm,
                           inside=len(part) > 1,
                           lit=self._lit(r.line, r.voice, k),
                           roman=reads,
                           reads=reads and SL.needs_roman(g.syls[k].text))
                if on and self.loose:       # where the keys would act
                    p.setPen(QPen(T.q(T.LEAD, 130), 1.4))
                    p.drawRoundedRect(box.adjusted(0.7, 0.7, -0.7, -0.7), 3, 3)

                if n < len(part) - 1:
                    p.setPen(QPen(inks.RULE if T.LOOK == "new" else inks.BG, 1))
                    p.drawLine(QPointF(box.right(), box.top() + 3),
                               QPointF(box.right(), box.bottom() - 3))

    def show_pass(self, row: tuple | None, at: int = -1, lit=()) -> None:
        """Light a row up as the drag-sync bar is passed over it, since the eye
        is on the words."""
        self._lit_row = tuple(row) if row else None
        self._lit_at = at
        self._lit_set = set(lit)

        self.viewport().update()

    def _lit(self, line: int, voice: int, k: int) -> int:
        """How a chip is showing in a drag: 2 under the pointer, 1 behind it."""
        if self._lit_row != (line, voice):
            return 0

        if k == self._lit_at:
            return 2

        return 1 if k in self._lit_set else 0

    def _chip(self, p, box: QRectF, s: M.Syl, is_cursor: bool, ink, fm,
              inside: bool = False, lit: int = 0, roman: bool = False,
              reads: bool = True) -> None:
        full = box

        if roman:
            box = QRectF(box.x(), box.y(), box.width(),
                         box.height() - self._rom_h)

        live = s.timed and s.start <= self.pos <= (s.end or s.start)
        sung = s.timed and (s.end or s.start) < self.pos
        # The word being sung and the word selected used to be the same solid
        # accent, so while the song played the selection could not be told
        # from the voice going past it. The selection keeps the solid fill --
        # it is what the keys act on -- and the playing word is the dim ink
        # with an accent rim round it.
        fill = (inks.CHIP_CURSOR if is_cursor else inks.CHIP_PLAYING if live else None)
        playing = (live and not is_cursor and not lit
                   and self.mode != "preview")

        if self.mode == "preview":
            fill = inks.CHIP_SUNG if sung else (inks.CHIP_LIVE if live else None)

        if lit:
            fill = inks.CHIP_SWEEP if lit == 2 else inks.CHIP_SWEPT
            ink = inks.ON_ACCENT if lit == 2 else ink

        if fill is not None:
            p.setBrush(fill)
            p.setPen(Qt.PenStyle.NoPen)

            radius = 0 if inside else 3

            p.drawRoundedRect(box, radius, radius)
            p.setBrush(Qt.BrushStyle.NoBrush)

        if playing:
            p.setPen(QPen(inks.CHIP_LIVE, 1.4))
            p.drawRoundedRect(box.adjusted(0.7, 0.7, -0.7, -0.7), 3, 3)

        if is_cursor:
            p.setPen(QPen(QColor(255, 255, 255, 110), 1.4))
            p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 3, 3)

        if self.mode == "preview" and live and s.end and s.end > s.start:
            k = (self.pos - s.start) / (s.end - s.start)

            p.setBrush(inks.CHIP_SUNG)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(box.left(), box.top(),
                                     box.width() * max(0.0, min(1.0, k)),
                                     box.height()), 3, 3)
            p.setBrush(Qt.BrushStyle.NoBrush)

        if fill is not None and roman:
            p.setBrush(fill)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRect(QRectF(full.x(), box.bottom() - 1, full.width(),
                              full.bottom() - box.bottom() + 1))
            p.setBrush(Qt.BrushStyle.NoBrush)

        on_fill = T.LOOK == "new" and fill is not None and (
            is_cursor or lit == 2 or fill is inks.CHIP_LIVE)

        p.setPen(QPen(inks.ON_ACCENT if on_fill else
                      ink if s.timed or self.mode == "edit" else inks.DIM, 1))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), s.text)
        if roman and reads:
            self._reading(p, QRectF(full.x(), box.bottom(), full.width(),
                                    full.bottom() - box.bottom()),
                          s.roman.strip(), on_fill or (
                              fill is not None and T.LOOK != "new"
                              and is_cursor))

    def _reading(self, p, box: QRectF, text: str, dark: bool) -> None:
        """A syllable's reading under it, or a dashed + where it has none."""
        p.save()
        p.setFont(self.roman_font())

        inner = box.adjusted(T.px(3), 0, -T.px(3), -T.px(3))

        if text:
            p.setPen(QPen(inks.ON_ACCENT if dark else T.q(T.MUTE), 1))
            p.drawText(inner, int(Qt.AlignmentFlag.AlignCenter), text)
        else:
            pen = QPen(inks.ON_ACCENT if dark else T.q(T.FAINT), 1)

            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)

            fm = QFontMetricsF(p.font())
            w = max(fm.horizontalAdvance("+") + T.px(10), T.px(20))
            pill = QRectF(inner.center().x() - w / 2, inner.y(), w,
                          inner.height())

            p.drawRoundedRect(pill, 3, 3)
            p.drawText(pill, int(Qt.AlignmentFlag.AlignCenter), "+")

        p.restore()

    def _line_reading(self, p, r: Row, g, off: float) -> None:
        """The whole line's reading, under its words, as amll-ttml-db keeps
        them -- or an invitation to type one."""
        box = r.rline.translated(0, -off)
        said = g.roman_text()

        p.save()
        p.setFont(self.roman_font())
        if said:
            p.setPen(QPen(T.q(T.MUTE), 1))
            p.drawText(box.adjusted(T.px(8), 0, 0, 0),
                       int(Qt.AlignmentFlag.AlignVCenter
                           | Qt.AlignmentFlag.AlignLeft), said)
        else:
            pen = QPen(T.q(T.FAINT), 1)

            pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawRoundedRect(box.adjusted(0, 1, 0, -1), 6, 6)
            p.drawText(box, int(Qt.AlignmentFlag.AlignCenter),
                       "+ reading for this line")

        p.restore()
