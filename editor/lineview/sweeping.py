"""Rows in the order a drag sync goes through them."""

from __future__ import annotations


class Sweeping:
    """Rows in the order a drag sync goes through them."""

    # ------------------------------------------------------------ drag sync
    def row_for(self, line: int, voice: int):
        """row_of, laid out first if the song has changed since."""
        self._layout()
        return self.row_of(line, voice)

    def row_order(self) -> list:
        """Every row, as (line, voice), in the order it is drawn."""
        self._layout()
        return [(r.line, r.voice) for r in self.rows]

    def row_full(self, line: int, voice: int) -> bool:
        """Has every syllable of this row a time? An empty row counts."""
        g = self.doc.group(line, voice)

        if g is None:
            return True

        return all(s.timed for s in g.syls)

    def step_row(self, delta: int, frm: tuple | None = None) -> tuple | None:
        order = self.row_order()

        if not order:
            return None

        here = frm or self.next_row or self.cursor[:2]

        try:
            at = order.index(here)
        except ValueError:
            at = 0

        want = at + delta

        return order[want] if 0 <= want < len(order) else None

    def next_to_time(self, after: tuple | None = None) -> tuple | None:
        """The first row past `after` with an untimed syllable, in drawn order
        (a line's ad-libs right after it), skipping what is already timed and
        what somebody else holds."""
        order = self.row_order()

        if not order:
            return None

        start = 0

        if after is not None and after in order:
            start = order.index(after) + 1

        for row in order[start:]:
            if not self.row_full(*row) and not (self.theirs is not None
                                                and self.theirs(row[0])):
                return row

        return None

    def arm(self, line: int, voice: int) -> bool:
        """Say which row the next drag is for, and put the cursor in it."""
        g = self.doc.group(line, voice)

        if g is None:
            return False

        self.next_row = (line, voice)

        self.select([(line, voice)])
        if g.syls:
            self.set_cursor(line, voice, 0)
        else:
            row = self.row_for(line, voice)

            if row is not None:
                self.reveal_row(row)

        self.armed.emit(line, voice)
        self.viewport().update()
        return True
