"""What it shows, what is selected, and what is sounding."""

from __future__ import annotations

import bisect
import time

from PyQt6.QtCore import QRect, QRectF, Qt

from .. import model as M
from ..widgets import theme as T
from .common import (
    BG_INDENT, GUTTER, LYRIC_PX, PAD_X, PAD_Y, Row, ROW_GAP, TIMES, WORD_GAP,
)


class Looking:
    """What it shows, what is selected, and what is sounding."""

    # ------------------------------------------------------------- outside
    def set_mode(self, mode: str) -> None:
        if mode != "drag":
            self.show_pass(None)

        self.mode = mode

        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if mode == "drag"
            else Qt.CursorShape.ArrowCursor)
        self.relayout()

    def set_pos(self, t: float) -> None:
        """Move the playhead, and follow it only in preview and only while
        something is sounding."""
        self.pos = t

        if self.mode == "preview" and self.follow:
            row = self._row_playing(t)

            if row is not None:
                self.reveal_row(row)

        if self.mode != "preview":
            # Outside preview the playhead shows here only as which chips
            # are being sung, and that changes a few times a second, not
            # thirty. Repainting every row on every frame anyway was the
            # largest part of each frame while the song played.
            key = (self.mode, self._live_at(t))
            old = getattr(self, "_live_key", None)

            if key == old:
                return

            self._live_key = key

            # Only the rows of the chips that stopped or started being sung
            # look different: outside preview the playhead is drawn as that
            # rim and nothing else (see _chip). Every visible row repainted on
            # each change was ~13ms on a 240Hz screen, several times a second.
            if old is not None and old[0] == key[0]:
                rect = self._rows_rect({(x[0], x[1]) for x in old[1] + key[1]})

                if not rect.isEmpty():
                    self.viewport().update(rect)

                return
        else:
            # In preview every frame moves the fill, but only through the
            # rows it is in: the rest look exactly as they did. Repainting
            # all of them was 5ms a frame, which held the editor to about
            # 110 frames a second on a 240Hz screen.
            was, self._drawn_pos = getattr(self, "_drawn_pos", None), t
            rect = self._chips_between(was, t)

            if rect is not None:
                if not rect.isEmpty():
                    self.viewport().update(rect)

                return

        self.viewport().update()

    def _row_playing(self, t: float) -> Row | None:
        """The first row being sung at `t`. Asked every frame, and the answer
        only changes where a row starts or ends, so it is looked for again
        only when the playhead has passed one of those."""
        got = self._follow_of

        if (got is None or got[0] is not self.doc or got[1] != M.rev()
                or got[2] is not self.rows):
            spans = [(a, b, r) for r in self.rows for a, b in [self._span(r)]
                     if a is not None and b is not None]
            edges = sorted({x for a, b, _r in spans for x in (a, b)})
            got = self._follow_of = [self.doc, M.rev(), self.rows, spans, edges,
                                     None, None]

        spans, edges, was, row = got[3:]
        place = (bisect.bisect_left(edges, t), bisect.bisect_right(edges, t))

        if place != was:
            row = next((r for a, b, r in spans if a <= t <= b), None)
            got[5:] = place, row

        return row

    def _chips_between(self, a, b) -> QRect | None:
        """Where the list looks different at `b` than it did at `a`: the chips
        whose time overlaps the stretch between them, as one rect. Exact, because a chip is drawn by where the playhead is against
        its own start and end only -- one that does not overlap the stretch
        was ahead of it, or behind it, at both. None when that stretch is no
        frame's worth -- a seek, a jump -- and everything should be redrawn."""
        if a is None or not 0.0 <= b - a < 0.5:
            return None

        if a == b:
            return QRect()          # standing still: an edit repaints its own rows

        off = self.verticalScrollBar().value()
        out = QRectF()

        for _s, _e, line, voice, k in self._sounding(a, b):
            r = self._row_at.get((line, voice))

            if r is not None and k < len(r.chips):
                out = out.united(r.chips[k].translated(0, -off))

        return out.adjusted(-6, -6, 6, 6).toAlignedRect() if not out.isEmpty() else QRect()

    def _rows_rect(self, keys) -> QRect:
        """The rows of these (line, voice) keys, as one viewport rect."""
        off = self.verticalScrollBar().value()
        W = self.viewport().width()
        out = QRect()

        for key in keys:
            r = self._row_at.get(key)

            if r is not None:
                out = out.united(QRect(0, int(r.top - off) - 6, W,
                                       int(r.height) + 12))

        return out

    def _line_syls(self, i: int) -> tuple:
        """Line i's timed syllables as (start, line, voice, k, end)."""
        out = []

        for v, g in enumerate(self.doc.lines[i].groups()):
            for k, s in enumerate(g.syls):
                if s.timed:
                    out.append((s.start, i, v, k, s.end or s.start))

        return tuple(out)

    def _timed_index(self) -> dict:
        """Every timed syllable as (start, line, voice, k, end), in order, and
        the longest: the playhead's questions cost a bisect, not a walk over
        every syllable. Kept up to date by the lines that change, since a tap
        on a long song moved one and this measured them all again."""
        st = getattr(self, "_tix", None)

        if st is not None and st["doc"] is self.doc and st["rev"] == M.rev():
            return st

        if getattr(self, "_changes", None) is None:
            self._changes = M.Changes()

        changed = self._changes.lines(self.doc)

        if st is None or changed is None or st["doc"] is not self.doc:
            info = [self._line_syls(i) for i in range(len(self.doc.lines))]
            items = sorted(x for row in info for x in row)
            st = self._tix = {"doc": self.doc, "info": info, "items": items,
                              "longest": max((x[4] - x[0] for x in items),
                                             default=0.0)}
        else:
            items = st["items"]

            for i in changed:
                old, new = st["info"][i], self._line_syls(i)

                if old == new:
                    continue

                st["info"][i] = new

                for x in old:
                    del items[bisect.bisect_left(items, x)]

                for x in new:
                    bisect.insort(items, x)

                    st["longest"] = max(st["longest"], x[4] - x[0])

        st["rev"] = M.rev()

        return st

    def _sounding(self, a: float, b: float) -> list:
        """Timed syllables overlapping [a, b], as (start, end, line, voice, k)."""
        st = self._timed_index()
        items = st["items"]
        lo = bisect.bisect_left(items, (a - st["longest"],))
        hi = bisect.bisect_right(items, (b, float("inf")))

        return [(x[0], x[4], x[1], x[2], x[3]) for x in items[lo:hi]
                if x[4] >= a]

    def _live_at(self, t: float) -> tuple:
        """Every syllable `_chip` would draw as being sung at `t`."""
        return tuple(sorted((x[2], x[3], x[4]) for x in self._sounding(t, t)))

    def selected(self) -> list[int]:
        """The LINES touched by the selection -- what a line operation acts on."""
        return sorted({i for i, _v in self.selection
                       if 0 <= i < len(self.doc.lines)})

    def selected_rows(self) -> list:
        """The rows themselves, as (line, voice) -- what a voice operation
        acts on, and what the strip lights up."""
        return sorted(p for p in self.selection
                      if 0 <= p[0] < len(self.doc.lines))

    def select(self, rows, anchor: bool = True) -> None:
        """`rows` may be line numbers or (line, voice) pairs."""
        want = set()

        for row in rows:
            line, voice = row if isinstance(row, tuple) else (row, 0)

            if 0 <= line < len(self.doc.lines):
                want.add((line, voice))

        self.selection = want

        if want:
            self.loose = False

        if anchor and want:
            self._anchor = min(want)

        self.selection_changed.emit()
        self.touch()

    def let_go(self) -> None:
        """Select nothing, and stand nowhere -- see `loose`."""
        self.selection, self.word_sel, self._word_anchor = set(), set(), None
        self.loose = True

        self.selection_changed.emit()
        self.touch()

    def set_cursor(self, line: int, voice: int, syl: int, reveal: bool = True) -> None:
        g = self.doc.group(line, voice)

        if g is None or not 0 <= syl < len(g.syls):
            return

        self.cursor = (line, voice, syl)
        self.loose = False

        if (line, voice) not in self.selection:
            self.select([(line, voice)])

        if reveal:
            self.reveal_cursor()

        self.cursor_changed.emit(line, voice, syl)
        self.touch()

    def _look_state(self) -> tuple:
        """Everything a row is drawn from besides its own line, the cursor,
        the selection and the playhead: what touch() cannot follow row by
        row, so any change in it repaints the lot."""
        vp = self.viewport()

        return (self.mode, id(self.doc), self._key, vp.width(), vp.height(),
                self.verticalScrollBar().value(), T.LOOK, self.roman_show,
                self.roman_detail, self.next_row, frozenset(self.finds),
                self.found, repr(self.held), repr(self.held_at),
                repr(self.flashed),
                repr(self.synced), repr(self.noted), repr(self.picking),
                self.loose,
                self._lit_row, self._lit_at, frozenset(self._lit_set),
                frozenset(self.word_sel), self._adding, repr(self._drag),
                id(getattr(self, "editor", None)), getattr(self, "_edit_at", None),
                id(getattr(self, "reditor", None)), getattr(self, "_redit_at", None))

    def touch(self) -> None:
        """Repaint what may look different since the last touch: the rows of
        every line the document says changed, and of the cursor and the
        selection before and after. Everything when that cannot be told --
        another document, a change of shape, or any of _look_state.

        A tap used to repaint every row, three times over (the edit, the
        cursor moving on, the selection following it): ~13ms each on a 240Hz
        screen, several taps a second."""
        vp = self.viewport()

        self._layout()                       # the rows' places, as painted

        tracker = getattr(self, "_touch_changes", None)

        if tracker is None:
            tracker = self._touch_changes = M.Changes()

        changed = tracker.lines(self.doc)
        before = getattr(self, "_touched", None)
        now = self._touched = (self._look_state(), self.cursor,
                               frozenset(self.selection))
        # And all of it at least once a second, should anything a row shows
        # ever change without saying so: stale for a moment, not for good.
        # (One mismatch in an offscreen check of 840 taps, not seen again.)
        at = time.perf_counter()

        if (changed is None or before is None or before[0] != now[0]
                or at - getattr(self, "_touched_all", 0.0) > 1.0):
            self._touched_all = at

            vp.update()
            return

        keys = {(i, v) for i in changed if 0 <= i < len(self.doc.lines)
                for v in range(1 + len(self.doc.lines[i].bg))}

        keys |= {before[1][:2], now[1][:2]}
        keys |= before[2] ^ now[2]

        rect = self._rows_rect(keys)

        if not rect.isEmpty():
            vp.update(rect)

    def _metrics(self) -> dict:
        return {"gutter": T.px(GUTTER), "times": T.px(TIMES),
                "pad_x": T.px(PAD_X), "pad_y": T.px(PAD_Y),
                "word_gap": T.px(WORD_GAP), "indent": T.px(BG_INDENT),
                "row_gap": T.px(ROW_GAP)}

    def restyle(self) -> None:
        """Take a new zoom. Everything here is sized from the font."""
        self.setFont(T.font(LYRIC_PX, 500))

        self.m = self._metrics()

        self.relayout(force=True)
