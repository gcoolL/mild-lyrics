"""The settings drawer's kept picture."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QPainter, QPixmap

# Pixels tall. The GPU canvas uploads a changed picture whole: 1.5ms for the drawer, 0.1 for one band.
# The CPU uploads nothing, and draws the drawer faster in one piece (0.14ms against 0.30).
BAND = 96

# Pixels redrawn past a changed rectangle, for its outline and its smoothed edge.
EDGE = 1


class DrawerPicture:
    """The drawer as last drawn, in bands, so that a hover changes only those it touches."""

    def __init__(self, x0: int, width: int, height: int, dpr: float, banded: bool) -> None:
        self.x0, self.dpr, self.banded = x0, dpr, banded
        self.w, self.h = max(1, math.ceil(width * dpr)), max(1, math.ceil(height * dpr))
        self.band = BAND if banded else self.h
        self.bands = [QPixmap(self.w, min(self.band, self.h - y)) for y in range(0, self.h, self.band)]

        for band in self.bands:
            band.fill(Qt.GlobalColor.transparent)

        # What it was drawn from, set by whoever draws it (DrawerPainting).
        self.key: tuple = ()
        self.said: tuple = ()
        self.lit: frozenset = frozenset()
        self.state: dict = {}
        self.at = 0.0

    def redraw(self, paint, area: QRectF | None = None) -> None:
        """Draw `area` of the window again (all of the drawer without one). `paint` is given a
        painter in the window's coordinates and the rectangle it will show."""
        left, top, right, bottom = 0, 0, self.w, self.h
        dpr = self.dpr

        if area is not None:
            left = max(left, math.floor((area.x() - self.x0) * dpr) - EDGE)
            top = max(top, math.floor(area.y() * dpr) - EDGE)
            right = min(right, math.ceil((area.right() - self.x0) * dpr) + EDGE)
            bottom = min(bottom, math.ceil(area.bottom() * dpr) + EDGE)

        if right <= left or bottom <= top:
            return

        patch = QPixmap(right - left, bottom - top)

        patch.setDevicePixelRatio(dpr)
        patch.fill(Qt.GlobalColor.transparent)

        shown = QRectF(self.x0 + left / dpr, top / dpr, (right - left) / dpr, (bottom - top) / dpr)
        p = QPainter(patch)

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(-shown.x(), -shown.y())
        try:
            paint(p, shown)
        finally:
            p.end()

        self._put(patch, left, top)

    def _put(self, patch: QPixmap, left: int, top: int) -> None:
        """Copy `patch` into the bands under it, pixel for pixel."""
        patch.setDevicePixelRatio(1.0)

        for k in range(top // self.band, (top + patch.height() - 1) // self.band + 1):
            band = self.bands[k]

            band.setDevicePixelRatio(1.0)

            p = QPainter(band)

            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.drawPixmap(left, top - k * self.band, patch)
            p.end()
            band.setDevicePixelRatio(self.dpr)

    def draw(self, p: QPainter) -> None:
        for k, band in enumerate(self.bands):
            p.drawPixmap(QPointF(self.x0, k * self.band / self.dpr), band)
