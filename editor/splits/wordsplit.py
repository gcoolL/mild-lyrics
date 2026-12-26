"""Splitting a word by pointing at it: its letters drawn with clickable gaps,
each click a cut, any number of them."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QFontMetricsF, QPainter, QPen
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from ..widgets import theme as T

GAP = 16.0
PAD = 18.0


class Letters(QWidget):
    """The word, with a cut-here slot between every pair of letters."""

    changed = pyqtSignal()

    def __init__(self, word: str, cuts=(), parent=None) -> None:
        super().__init__(parent)

        self.word = word
        self.cuts = set(int(c) for c in cuts if 0 < int(c) < len(word))
        self.hover = None

        self.setMouseTracking(True)
        self.setFont(T.font(30, 600))
        self.setMinimumHeight(int(T.px(84)))
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    # ------------------------------------------------------------ geometry
    def _slots(self) -> tuple[list, float]:
        """[(x, index)] of each letter, and where the last one ends."""
        fm = QFontMetricsF(self.font())
        xs, x = [], PAD

        for i, ch in enumerate(self.word):
            xs.append((x, i))

            wide = max(fm.horizontalAdvance(ch),
                       10.0 if (ch.isspace() or ch == "\u200b") else 0.0)

            x += wide + (GAP if i < len(self.word) - 1 else 0)

        return xs, x

    def sizeHint(self):                                   # noqa: N802 (Qt name)
        from PyQt6.QtCore import QSize

        _xs, end = self._slots()

        return QSize(int(end + PAD), int(T.px(84)))

    def _at(self, px: float):
        """The gap index nearest the pointer, or None if it is not near one."""
        xs, _end = self._slots()
        best, near = None, 1e9

        for x, i in xs:
            if i == 0:
                continue

            edge = x - GAP / 2

            if abs(px - edge) < near and abs(px - edge) <= GAP:
                best, near = i, abs(px - edge)

        return best

    # ------------------------------------------------------------- drawing
    def paintEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        p = QPainter(self)

        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        W, H = self.width(), self.height()

        p.fillRect(0, 0, W, H, T.q(T.INK_1))
        p.setPen(QPen(T.q(T.LINE), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, W - 1, H - 1), T.R_BUTTON, T.R_BUTTON)

        xs, _end = self._slots()
        fm = QFontMetricsF(self.font())
        mid = H / 2

        p.setFont(self.font())
        for x, i in xs:
            ch = self.word[i]

            if ch.isspace() or ch == "\u200b":
                p.setPen(QPen(T.q(T.FAINT), 1))

                w = max(fm.horizontalAdvance(ch), 6.0)

                p.drawEllipse(QPointF(x + w / 2, mid), 2.0, 2.0)
                continue

            p.setPen(QPen(T.q(T.TEXT), 1))
            p.drawText(QPointF(x, mid + fm.capHeight() / 2), ch)
            if i == 0:
                continue

            edge = x - GAP / 2
            cut, over = i in self.cuts, self.hover == i

            if cut or over:
                p.setPen(QPen(T.q(T.LEAD if cut else T.FAINT),
                              3.0 if cut else 1.5))
                p.drawLine(QPointF(edge, mid - fm.capHeight()),
                           QPointF(edge, mid + fm.capHeight() * 0.8))

        p.setPen(QPen(T.q(T.MUTE), 1))
        p.setFont(T.font(11, 500))
        p.drawText(QRectF(0, H - T.px(20), W, T.px(16)),
                   int(Qt.AlignmentFlag.AlignCenter),
                   "click between the letters")

    # --------------------------------------------------------------- mouse
    def mouseMoveEvent(self, ev) -> None:                 # noqa: N802 (Qt name)
        want = self._at(ev.position().x())

        if want != self.hover:
            self.hover = want

            self.update()

    def leaveEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        self.hover = None

        self.update()

    def mousePressEvent(self, ev) -> None:                # noqa: N802 (Qt name)
        want = self._at(ev.position().x())

        if want is None:
            return

        self.cuts ^= {want}
        self.changed.emit()
        self.update()

    # -------------------------------------------------------------- result
    def pieces(self) -> list[str]:
        out, prev = [], 0

        for c in sorted(self.cuts):
            out.append(self.word[prev:c])

            prev = c

        out.append(self.word[prev:])
        return out


class SplitDialogue(QDialog):
    """Where does this word come apart, and does it come apart everywhere?"""

    def __init__(self, word: str, cuts=(), everywhere: bool = True,
                 parent=None, ways=(), offers=()) -> None:
        super().__init__(parent)
        self.setWindowTitle("Split a word")

        box = QVBoxLayout(self)

        box.setContentsMargins(T.EDGE, T.EDGE, T.EDGE, T.GAP * 2)
        box.setSpacing(T.GAP)

        self.letters = Letters(word, cuts)

        box.addWidget(self.letters)

        self.preview = QLabel("")

        self.preview.setFont(T.font(15, 500, mono=True))
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.preview)

        self.offers = []                # (button, its cuts): the other ways

        if len(offers) > 1:
            row = QHBoxLayout()

            row.setSpacing(T.GAP)
            row.addStretch(1)
            for way in offers:
                at, spots = 0, set()

                for piece in way[:-1]:
                    at += len(piece)
                    spots.add(at)

                pick = QPushButton("|".join(way))

                pick.setCheckable(True)
                pick.setProperty("seg", "1")
                pick.setAutoDefault(False)
                pick.clicked.connect(lambda _on, c=spots: self._take(c))
                row.addWidget(pick)
                self.offers.append((pick, spots))

            row.addStretch(1)
            box.addLayout(row)

        self.everywhere = QCheckBox(f"apply to every “{word}” in this song")

        self.everywhere.setChecked(bool(everywhere))
        box.addWidget(self.everywhere)

        self.also = QCheckBox(
            f"another right way — keep “{ways[0]}” as the usual one"
            if ways else "")

        self.also.setToolTip("Unticked, this split replaces the usual one.")
        self.also.setVisible(bool(ways))
        box.addWidget(self.also)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        ok = btn.button(QDialogButtonBox.StandardButton.Ok)

        ok.setText("Split")
        ok.setProperty("primary", "1")
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        box.addWidget(btn)
        self.letters.changed.connect(self._show)
        self._show()
        self.resize(max(420, self.letters.sizeHint().width() + T.EDGE * 2),
                    310 if self.offers else 260)

    def _take(self, cuts: set) -> None:
        self.letters.cuts = set(cuts)

        self.letters.update()
        self._show()

    def _show(self) -> None:
        for pick, cuts in self.offers:
            pick.setChecked(cuts == self.letters.cuts)

        pieces = self.letters.pieces()

        self.preview.setText(" | ".join(pieces) if len(pieces) > 1
                             else "no cuts — the word stays whole")

    def cuts(self) -> list[int]:
        return sorted(self.letters.cuts)

    def pieces(self) -> list[str]:
        return self.letters.pieces()
