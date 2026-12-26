"""The bar you drag across to time a row: equal-width slices by default
(`cell`, `stretch`), wrapping rather than shrinking. It knows syllables, not
time."""

from __future__ import annotations

from types import SimpleNamespace

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetricsF, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from . import gpu as GPU, theme as T


INK = SimpleNamespace()         # the colours below, read as INK.NAME


def _inks() -> None:
    """The palette, re-read: at import, and by the window when the accent changes.
    Kept in INK because a paint asks for them once per slice."""
    INK.BG = T.q(T.INK_1)
    INK.CELL = T.q(T.INK_2)
    INK.CELL_TIMED = T.q(T.CHIP)
    INK.CELL_LIVE = T.q(T.LEAD_DIM)
    INK.CELL_SWEPT = T.q(T.LEAD_DIM)
    INK.CELL_AT = T.q(T.LEAD)
    INK.RULE = T.q(T.LINE)
    INK.TEXT = T.q(T.TEXT)
    INK.MUTE = T.q(T.MUTE)
    INK.ON_ACCENT = QColor("#0b1020")


_inks()

PAD = 10.0
GAP = 3.0
CAP_H = 15.0
CELL_H = 34.0
TEXT_PX = 13
CELL_W = 52.0
MIN_CELL = 38.0


def _share(want: list, room: float, floor: float) -> list:
    """Fit the wanted widths into `room` without any falling under `floor`: pin
    those that would, scale the rest, repeat."""
    out = list(want)
    free = list(range(len(want)))
    space = room

    while free:
        total = sum(want[i] for i in free)

        if total <= 0:
            break

        scale = space / total
        small = [i for i in free if want[i] * scale < floor]

        if not small:
            for i in free:
                out[i] = want[i] * scale

            break

        for i in small:
            out[i] = floor

            space -= floor

        pinned = set(small)
        free = [i for i in free if i not in pinned]

    return out


class SyncBar(QWidget):
    """One row of a lyric as slices to aim at, and the drag across them."""

    begin = pyqtSignal(int)
    moved = pyqtSignal(int)
    done = pyqtSignal(int)
    cancelled = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self.syls: list = []
        self.cell = CELL_W
        self.stretch = 0.0
        self.caption = ""
        self.pos = 0.0
        self.span: tuple = (None, None)
        self.at: int = -1
        self.lit: set = set()
        self.cells: list[QRectF] = []
        self.labels: list[str] = []     # each slice's word, cut to fit it
        self._rows = 1
        self._cell_h = T.px(CELL_H)
        self._drawn: tuple | None = None        # _playhead as last drawn
        self._from = 0
        self._live = False
        self._hover = -1
        self.ok = lambda: True

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.gl_canvas = GPU.lay_over(self)

    def update(self, *a) -> None:
        """A repaint is the canvas's while there is one -- see gpu."""
        if GPU.live(self.gl_canvas):
            self.gl_canvas.update()
        else:
            super().update(*a)

    # ------------------------------------------------------------- outside
    def show_row(self, syls: list, caption: str, span=(None, None)) -> None:
        """Put a row on the bar. Called whenever the document or the armed
        row changes, so it is cheap and it never interrupts a pass."""
        if self._live:
            return

        self.syls = list(syls)
        self.caption = caption
        self.span = span
        self.at, self.lit, self._from = -1, set(), 0

        self._relayout()
        self.update()

    def set_pos(self, t: float) -> None:
        """Move the playhead: every frame while the song plays, so redrawn only
        where it is seen to move -- the bar is often on another line."""
        self.pos = t

        if self.syls and self._playhead() != self._drawn:
            self.update()

    def _playhead(self) -> tuple:
        """What the bar shows of the playhead: how far along the line it is
        (None: outside it), and the slices being sung."""
        a, b = self.span
        along = (self.pos if a is not None and b is not None
                 and a <= self.pos <= b else None)

        return along, tuple(k for k, s in enumerate(self.syls)
                            if self._sounding(s))

    def _sounding(self, s) -> bool:
        return s.timed and s.start <= self.pos <= (
            s.end if s.end is not None else s.start)

    def dragging(self) -> bool:
        return self._live

    # -------------------------------------------------------------- layout
    def _relayout(self) -> None:
        """Where every slice goes: `cell` wide plus `stretch` of the word,
        worked in pitch (slice plus the gap after it)."""
        self.cells, self.labels = [], []
        self._rows = 1

        if not self.syls:
            self.updateGeometry()
            return

        pad, gap = T.px(PAD), T.px(GAP)
        cell_h = T.px(CELL_H)
        self._cell_h = cell_h
        floor = T.px(MIN_CELL) + gap
        fm = QFontMetricsF(T.font(TEXT_PX, 600))
        base = max(floor, T.px(self.cell) + gap)
        stretch = max(0.0, float(self.stretch))
        want = [base + stretch * fm.horizontalAdvance(s.text) for s in self.syls]
        room = max(floor, self.width() - pad * 2)
        need = [max(floor, w) for w in want]
        rows: list = []
        cur: list = []
        used = 0.0

        for k, w in enumerate(need):
            if cur and used + w > room:
                rows.append(cur)

                cur, used = [], 0.0

            cur.append(k)
            used += w

        if cur:
            rows.append(cur)

        top = pad + T.px(CAP_H)

        for r, row in enumerate(rows):
            widths = [need[k] for k in row]

            if sum(widths) > room:
                widths = _share([want[k] for k in row], room, floor)

            drawn = sum(widths) - gap
            x = pad + max(0.0, (room - drawn) / 2.0)

            for k, w in zip(row, widths):
                self.cells.append(QRectF(x, top + r * (cell_h + gap),
                                         max(1.0, w - gap), cell_h))
                x += w

        self._rows = len(rows)
        self.labels = [fm.elidedText(s.text, Qt.TextElideMode.ElideRight,
                                     box.width() - T.px(6))
                       for s, box in zip(self.syls, self.cells)]

        self.updateGeometry()

    def sizeHint(self) -> QSize:                          # noqa: N802 (Qt name)
        return QSize(400, int(T.px(PAD) * 2 + T.px(CAP_H)
                              + self._rows * (T.px(CELL_H) + T.px(GAP))))

    def minimumSizeHint(self) -> QSize:                   # noqa: N802 (Qt name)
        return self.sizeHint()

    def resizeEvent(self, ev) -> None:                    # noqa: N802 (Qt name)
        super().resizeEvent(ev)
        self._relayout()

    def restyle(self) -> None:
        self._relayout()
        self.update()

    # ------------------------------------------------------------- drawing
    def paintEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        if GPU.live(self.gl_canvas):
            return

        self.paint_onto(QPainter(self))

    def paint_onto(self, p: QPainter) -> None:
        """The bar, into `p` -- the widget's own painter or its GPU canvas's
        -- which is ended here."""
        try:
            self._paint(p)
        finally:
            p.end()

    def _paint(self, p: QPainter) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        W, H = self.width(), self.height()
        self._drawn = self._playhead()

        p.fillRect(0, 0, W, H, INK.BG)

        pad = T.px(PAD)

        p.setFont(T.font(10, 600, caps=True))
        p.setPen(QPen(INK.MUTE, 1))
        p.drawText(QRectF(pad, pad * 0.4, W - pad * 2, T.px(CAP_H)),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   self.caption or "drag sync")
        if not self.syls:
            p.setFont(T.font(12, 500))
            p.setPen(QPen(INK.MUTE, 1))
            p.drawText(QRectF(0, 0, W, H), int(Qt.AlignmentFlag.AlignCenter),
                       "click a line above to put it on the bar")
            return

        self._progress(p, W, pad)

        first = next((k for k, s in enumerate(self.syls) if not s.timed), -1)

        p.setFont(T.font(TEXT_PX, 600))
        for k, box in enumerate(self.cells):
            self._cell(p, k, box, first)

    def _progress(self, p, W: float, pad: float) -> None:
        """A hairline saying where the song is inside this row's line, the one
        thing about time the bar can show."""
        a, b = self.span

        if a is None or b is None or b <= a:
            return

        k = (self.pos - a) / (b - a)
        y = pad * 0.4 + T.px(CAP_H) - 2

        p.setPen(QPen(INK.RULE, 2))
        p.drawLine(QPointF(pad, y), QPointF(W - pad, y))
        if not 0.0 <= k <= 1.0:
            return

        p.setPen(QPen(T.q(T.LEAD), 2))
        p.drawLine(QPointF(pad, y),
                   QPointF(pad + (W - pad * 2) * k, y))

    def _cell(self, p, k: int, box: QRectF, first: int) -> None:
        s = self.syls[k]
        live = not self._live and self._sounding(s)

        if k == self.at:
            fill, ink = INK.CELL_AT, INK.ON_ACCENT
        elif k in self.lit:
            fill, ink = INK.CELL_SWEPT, INK.TEXT
        elif live:
            fill, ink = INK.CELL_LIVE, INK.TEXT
        elif s.timed:
            fill, ink = INK.CELL_TIMED, INK.TEXT
        else:
            fill, ink = INK.CELL, INK.MUTE

        p.setBrush(fill)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(box, T.R_CHIP + 1, T.R_CHIP + 1)
        if k == self._hover and not self._live:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(T.q(T.LEAD), 1.4))
            p.drawRoundedRect(box.adjusted(0.7, 0.7, -0.7, -0.7),
                              T.R_CHIP + 1, T.R_CHIP + 1)

        p.setBrush(Qt.BrushStyle.NoBrush)
        if k == first and not self._live:
            p.setPen(QPen(T.q(T.LEAD), 1.8))
            p.drawLine(QPointF(box.left() + 2, box.top() + 4),
                       QPointF(box.left() + 2, box.bottom() - 4))

        p.setPen(QPen(ink, 1))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), self.labels[k])

    # --------------------------------------------------------------- mouse
    def cell_at(self, x: float, y: float):
        """Which slice the pointer is on, never between two: each gap belongs
        to the slice after it; the nearest row of a wrapped bar is picked
        first."""
        if not self.cells:
            return None

        bands: dict = {}

        for k, c in enumerate(self.cells):
            bands.setdefault(round(c.top()), []).append(k)

        top = min(bands, key=lambda t: abs(y - (t + self._cell_h / 2)))
        band = bands[top]
        best = None

        for k in band:
            if x >= self.cells[k].left() - T.px(GAP):
                best = k

        return band[0] if best is None else best

    def mousePressEvent(self, ev) -> None:                # noqa: N802 (Qt name)
        if ev.button() != Qt.MouseButton.LeftButton or not self.syls:
            return

        k = self.cell_at(ev.position().x(), ev.position().y())

        if k is None or not self.ok():
            return

        self._live = True
        self.at, self._from, self.lit = k, k, set()

        self.setCursor(Qt.CursorShape.ClosedHandCursor)
        self.begin.emit(k)
        self.update()

    def mouseMoveEvent(self, ev) -> None:                 # noqa: N802 (Qt name)
        k = self.cell_at(ev.position().x(), ev.position().y())

        if not self._live:
            if k != self._hover:
                self._hover = -1 if k is None else k

                self.update()

            return

        if k is None:
            return

        k = max(k, self._from)

        if k == self.at:
            return

        if k > self.at:
            self.lit.update(range(self.at, k))
        else:
            self.lit.difference_update(range(k, self.at + 1))

        self.at = k

        self.moved.emit(k)
        self.update()

    def mouseReleaseEvent(self, _ev) -> None:             # noqa: N802 (Qt name)
        if not self._live:
            return

        self._live = False

        self.unsetCursor()
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        at, self.at, self.lit = self.at, -1, set()

        self.done.emit(at)
        self.update()

    def leaveEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        if self._hover != -1:
            self._hover = -1

            self.update()

    def cancel(self) -> None:
        """Let go of a pass without keeping it -- Escape, or leaving the mode."""
        if not self._live:
            return

        self._live = False
        self.at, self.lit = -1, set()

        self.unsetCursor()
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.cancelled.emit()
        self.update()

    def keyPressEvent(self, ev) -> None:                  # noqa: N802 (Qt name)
        if ev.key() == Qt.Key.Key_Escape and self._live:
            self.cancel()
            ev.accept()
            return

        super().keyPressEvent(ev)
