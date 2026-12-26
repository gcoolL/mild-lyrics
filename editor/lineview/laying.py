"""Rows laid out and measured."""

from __future__ import annotations

import bisect

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QFont, QFontMetricsF

import lyric_doc as SL
from .. import model as M, ops, song_parts as SP
from ..widgets import theme as T
from .common import Head, Row, WORD_GAP


def _row_from(shape: tuple, line: int, voice: int, y: float) -> Row:
    """A row from its shape (see _row_shape), moved down to where it stands."""
    roman, chips, plus, used, height, rline = shape

    return Row(line, voice, y, height, [c.translated(0, y) for c in chips],
               used, roman, None if rline is None else rline.translated(0, y),
               None if plus is None else plus.translated(0, y), shape)


class Laying:
    """Rows laid out and measured."""

    # --------------------------------------------------------------- layout
    def rows_in(self, top: float, bottom: float) -> list:
        """The rows reaching into top..bottom of the list (its own height, not
        the window's). Rows are in order and never overlap, so it is a search."""
        lo = bisect.bisect_left(self.rows, top, key=lambda r: r.top + r.height)
        hi = bisect.bisect_right(self.rows, bottom, lo=lo, key=lambda r: r.top)

        return self.rows[lo:hi]

    def row_of(self, line: int, voice: int) -> Row | None:
        """The row of this voice as last laid out."""
        return self._row_at.get((line, voice))

    def relayout(self, force: bool = False) -> None:
        self._key = None if force else self._key

        self._layout()
        self.viewport().update()

    def _layout(self) -> None:
        width = self.viewport().width()
        key = (width, self.mode, len(self.doc.lines), T.SCALE,
               id(self.doc), self._doc_stamp(), tuple(self.doc.parts))

        if key == self._key:
            return

        runs = ops.block_runs(self.doc)
        self.runs = {i: (n, at, at + size - 1)
                     for n, _b, at, size in runs for i in range(at, at + size)}
        self.by_syl = ops.by_syllables(self.doc, runs)
        fm = QFontMetricsF(self.font())
        m = self.m = self._metrics()
        chip_h = fm.height() + m["pad_y"] * 2
        rfm = QFontMetricsF(self.roman_font())
        rom_h = self._rom_h = rfm.height() + T.px(6)
        rom_on = self.roman_show and self.mode != "preview"
        room = max(120.0, width - m["gutter"] - m["indent"] - 16.0
                   - (m["times"] if self.mode != "edit" else 0.0))
        rows: list[Row] = []
        y = 4.0
        # Each row's shape by what it says, laid out once: a tap on a long
        # song re-laid out every row, each the same as before.
        params = (width, self.mode, T.SCALE, rom_on, self.roman_detail,
                  chip_h, rom_h, room, tuple(sorted(m.items())),
                  self.font().key(), self.roman_font().key())

        if self._shape_params != params:
            self._shape_params, self._shapes = params, {}

        shapes = self._shapes

        if len(shapes) > 4 * sum(1 + len(ln.bg) for ln in self.doc.lines) + 64:
            shapes.clear()

        widths: dict = {}           # a song repeats its syllables a lot
        named, heads = SP.heads(self.doc), []
        hfm = QFontMetricsF(self.head_font())

        for i, ln in enumerate(self.doc.lines):
            if i in named:
                first, last, name = named[i]

                y += T.px(12) if rows else T.px(4)

                high = hfm.height() + T.px(8)
                wide = hfm.horizontalAdvance((name or SP.NONE) + "  ▾")

                heads.append(Head(first, last, name, y, high, QRectF(
                    m["gutter"], y, wide + T.px(22), high)))
                y += high + T.px(10)

            for v, g in enumerate(ln.groups()):
                ck = (v != 0, g.roman,
                      tuple((s.text, s.roman, s.part) for s in g.syls))
                shape = shapes.get(ck)

                if shape is None:
                    shape = shapes[ck] = self._row_shape(
                        v, g, fm, rfm, m, chip_h, rom_h, rom_on, room, widths)

                # Where it was, looking as it did: the same row. After an edit
                # that is nearly all of them.
                row = self._row_at.get((i, v))

                if row is None or row.shape is not shape or row.top != y:
                    row = _row_from(shape, i, v, y)

                y += row.height
                rows.append(row)

        self.rows, self.heads = rows, heads
        self._row_at = {(r.line, r.voice): r for r in rows}
        self._key = key
        total = int(y + 8 + chip_h)         # room to click below the last line
        bar = self.verticalScrollBar()

        bar.setPageStep(max(1, self.viewport().height()))
        bar.setSingleStep(int(chip_h))
        bar.setRange(0, max(0, total - self.viewport().height()))

    def _row_shape(self, v, g, fm, rfm, m, chip_h, rom_h, rom_on, room,
                   widths) -> tuple:
        """One row laid out at y=0: (roman, chips, plus, lines used, height,
        line-reading rect)."""
        y = 0.0
        need = rom_on and SL.needs_roman(g.text())
        roman = ("" if not need else
                 "line" if self.roman_detail == "per line" else "syl")
        ch = chip_h + (rom_h if roman == "syl" else 0.0)
        left = m["gutter"] + (m["indent"] if v else 0.0)
        x, used = 0.0, 1
        chips: list = []
        plus = rline = None

        def wide_of(k):
            s = g.syls[k]
            at = (s.text, s.roman if roman == "syl" else None)
            w = widths.get(at)

            if w is not None:
                return w

            w = fm.horizontalAdvance(s.text) + m["pad_x"] * 2

            if roman == "syl" and SL.needs_roman(s.text):
                r = s.roman.strip() or "+"
                w = max(w, rfm.horizontalAdvance(r) + m["pad_x"] * 2
                        + T.px(6))

            widths[at] = w

            return w

        for word in g.words():
            wide = sum(wide_of(k) for k in word)

            if x and x + wide > room:
                x, used = 0.0, used + 1

            for k in word:
                w = wide_of(k)

                # A word wider than the row breaks at a syllable seam.
                if x and x + w > room:
                    x, used = 0.0, used + 1

                chips.append(QRectF(left + x, y + (used - 1) * (ch + 3), w, ch))
                x += w

            x += WORD_GAP

        if not g.syls:
            chips = []
        else:
            pw = max(T.px(24), ch * 0.9)

            if x and x + pw > room:
                x, used = 0.0, used + 1

            plus = QRectF(left + x, y + (used - 1) * (ch + 3), pw, ch)

        height = used * (ch + 3) + m["row_gap"]
        # A line reading with syllables still unread is shown in the
        # per-syllable view as well; otherwise it is there and nothing on
        # screen says so.
        show_line = roman == "line" or (
            roman == "syl" and g.roman.strip() and any(
                SL.needs_roman(s.text) and not s.roman.strip()
                for s in g.syls))

        if show_line:
            said = g.roman_text() or "+ reading for this line"
            lw = min(room, rfm.horizontalAdvance(said) + T.px(24))
            rline = QRectF(left, y + used * (ch + 3), lw, rom_h)

            height += rom_h + T.px(4)

        return roman, chips, plus, used, height, rline

    def _doc_stamp(self):
        """Enough of the document to know when the layout is stale.

        The texts and the shape, not the times: a syllable moved in time does
        not change where its chip is drawn, and re-laying the whole song out
        on every frame of a drag would be the most expensive thing here.
        """
        rom = self.roman_show and self.mode != "preview"
        got = self._stamp_of

        if (got is not None and got[0] is self.doc and got[1] == M.shape_rev()
                and got[2] == (rom, self.roman_detail)):
            return got[3]

        stamp = (rom, self.roman_detail) + tuple(
            (ln.agent, len(ln.bg), ln.song_part,
             tuple(tuple(s.text for s in g.syls) for g in ln.groups()),
             tuple((g.roman, tuple(s.roman for s in g.syls))
                   for g in ln.groups()) if rom else ())
            for ln in self.doc.lines)
        self._stamp_of = (self.doc, M.shape_rev(), (rom, self.roman_detail),
                          stamp)

        return stamp

    def roman_font(self) -> QFont:
        return T.font(13 if T.LOOK == "new" else 12, 600 if T.LOOK == "new"
                      else 500)

    def head_font(self) -> QFont:
        return T.font(13, 650)

    def resizeEvent(self, ev) -> None:                    # noqa: N802 (Qt name)
        super().resizeEvent(ev)

        self._key = None

        self._layout()
        self._place_editor()
        self._place_reditor()
