"""The transport's own widgets: volume, clock, caption."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPainter, QPalette
from PyQt6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QSlider, QWidget

from ..widgets import gpu as GPU, theme as T

RATE_MIN, RATE_MAX, RATE_DETENT = 0.25, 2.0, 0.05

VOL_NOTCH = 5.0


class VolumeStrip(QWidget):
    """The word "volume", the slider and the readout as one wheel target."""

    def __init__(self, slider: QSlider, parts: list, parent=None) -> None:
        super().__init__(parent)

        self.slider = slider
        self._owed = 0.0
        row = QHBoxLayout(self)

        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        for w in parts[:1] + [slider] + parts[1:]:
            if w is not slider:
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

            row.addWidget(w)

    def wheelEvent(self, ev) -> None:                     # noqa: N802 (Qt name)
        if not self.slider.isEnabled():
            return

        self._owed += VOL_NOTCH * ev.angleDelta().y() / 120.0

        step = int(self._owed)

        self._owed -= step
        if step:
            self.slider.setValue(self.slider.value() + step)

        ev.accept()


class VolumeSlider(QSlider):
    """The volume slider, handing its wheel to the strip by name."""

    def wheelEvent(self, ev) -> None:                     # noqa: N802 (Qt name)
        strip = self.parent()

        if isinstance(strip, VolumeStrip):
            strip.wheelEvent(ev)
        else:
            super().wheelEvent(ev)


TAP_LABELS = {"all": "Lines and ad-libs", "lead": "Lines only",
              "bg": "Ad-libs only"}


def _shrinkable(label: QLabel, most: int) -> None:
    """Let a label give up its width when the window is narrow."""
    label.setMinimumWidth(0)
    label.setMaximumWidth(most)
    label.setSizePolicy(QSizePolicy.Policy.Ignored,
                        QSizePolicy.Policy.Preferred)


class Clock(QLabel):
    """The transport's time, which changes thirty times a second while the
    song plays. A QLabel's setText asks its layout to measure again on every
    change; here that was the toolbar's Wrap packed twelve times over, ~360
    packings a second. The text Qt knows stays a widest-case template, so
    the label's size never changes, and the time is drawn over its style
    sheet's box by paintEvent: a new time is a repaint of the clock only.

    The template is the time with every digit a 0 -- the font is mono, so it
    is exactly as wide -- and changes, with one measuring, only when the time
    gains or loses a digit (past 10:00).

    On the GPU it has a canvas as the strip and the list do: a plain widget
    repainted in the same pass as a canvas has Qt repaint all that lies under
    the canvases too (docs/notes/editor/widgets/gpu.md)."""

    gl_canvas = None

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(self._shape(text), parent)

        self._shown = text
        self.gl_canvas = GPU.lay_over(self)

    def update(self, *a) -> None:
        if GPU.live(self.gl_canvas):
            self.gl_canvas.update()
        else:
            super().update(*a)

    @staticmethod
    def _shape(text: str) -> str:
        return "".join("0" if c.isdigit() else c for c in text)

    def text(self) -> str:                               # noqa: D102
        return self._shown

    def setText(self, text: str) -> None:                # noqa: N802 (Qt name)
        if text == self._shown:
            return

        self._shown = text
        shape = self._shape(text)

        if shape != super().text():
            super().setText(shape)          # a new width: measured once

        self.update()

    def paintEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        p = QPainter(self)

        # The style sheet's background, border and radius: QLabel's own way.
        self.drawFrame(p)
        if GPU.live(self.gl_canvas):
            self.gl_canvas.update()
        else:
            self._time(p)

        p.end()

    def paint_onto(self, p: QPainter) -> None:
        """The time alone, into its canvas; the box behind it stays the widget's."""
        p.setFont(self.font())
        self._time(p)
        p.end()

    def _time(self, p: QPainter) -> None:
        self.style().drawItemText(p, self.contentsRect(), int(self.alignment()),
                                  self.palette(), self.isEnabled(), self._shown,
                                  QPalette.ColorRole.WindowText)


class Caption(QLabel):
    """A one-line label that asks for its width but is cut with an ellipsis
    rather than widening the window."""

    def __init__(self, text: str = "", parent=None, floor: int = 0) -> None:
        super().__init__(parent)

        self._full, self._tip = "", ""
        self._floor = floor or T.px(24)

        self.setText(text)

    def text(self) -> str:                               # noqa: D102
        return self._full

    def setText(self, text) -> None:                     # noqa: N802 (Qt name)
        """Nothing at all for the same text: the offset is set thirty times a
        second, and a relayout of the window with every one is a stutter."""
        text = str(text or "")

        if text == self._full and QLabel.text(self):
            return

        self._full = text

        self._fit()
        self.updateGeometry()

    def _fit(self) -> None:
        fm = self.fontMetrics()
        room = self.contentsRect().width()
        shown = self._full

        if room > 0 and fm.horizontalAdvance(shown) > room:
            shown = fm.elidedText(shown, Qt.TextElideMode.ElideRight, room)

        QLabel.setText(self, shown)

        cut = shown != self._full

        QLabel.setToolTip(self, "\n\n".join(x for x in (
            self._full if cut else "", self._tip) if x))

    def sizeHint(self):                                  # noqa: N802 (Qt name)
        got = super().sizeHint()
        fm = self.fontMetrics()

        got.setWidth(got.width() + fm.horizontalAdvance(self._full)
                     - fm.horizontalAdvance(QLabel.text(self)))
        return got

    def minimumSizeHint(self):                           # noqa: N802 (Qt name)
        """Measured on the whole text, never on what is showing: that is
        shorter whenever the label is squeezed, and a floor that moves with
        the squeezing moves the window."""
        got = super().minimumSizeHint()
        whole = self.sizeHint().width()

        got.setWidth(min(whole, self._floor))
        return got

    def setToolTip(self, tip: str) -> None:              # noqa: N802 (Qt name)
        """The caller's own tip, shown whenever the text is not cut short."""
        self._tip = str(tip or "")

        self._fit()

    def resizeEvent(self, ev) -> None:                   # noqa: N802 (Qt name)
        super().resizeEvent(ev)
        self._fit()

    def changeEvent(self, ev) -> None:                   # noqa: N802 (Qt name)
        super().changeEvent(ev)
        if ev.type() in (ev.Type.FontChange, ev.Type.StyleChange):
            self._fit()


class Row(QWidget):
    """A row that says when its size changed."""

    resized = pyqtSignal()

    def resizeEvent(self, ev) -> None:                   # noqa: N802 (Qt name)
        super().resizeEvent(ev)
        self.resized.emit()


def _hrule() -> QFrame:
    f = QFrame()

    f.setFrameShape(QFrame.Shape.HLine)
    f.setStyleSheet("color:#2c2f39;")
    return f
