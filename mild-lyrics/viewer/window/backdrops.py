"""The mesh, the fades, and the troll faces."""

from __future__ import annotations

import math
import random

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPixmap, QRadialGradient

from system import memory_mode as MM
from ..text_shapes import device_blit


class Backdrops:
    """The mesh, the fades, and the troll faces."""

    def mesh_palette(self) -> list[QColor]:
        """The palette the mesh may use: the first `mesh_colours` dominant
        colours."""
        cols = self.palette or [QColor(90, 90, 100)]

        return cols[:max(1, min(int(self.mesh_colours), len(cols)))]

    def _mesh_a(self, f: float) -> int:
        """An alpha from a 0..1 weight, scaled by strength and clamped.

        Clamped for the reason _viz_a is: strength runs past 1.0 and Qt reads
        a QColor alpha of 300 as 44, so the boldest wash in the window would
        come back the faintest one.
        """
        return max(0, min(255, int(round(255 * f * self.mesh_tint))))

    def _paint_mesh(self, p, W: int, H: int, t: float) -> None:
        """The mesh, in whichever style is chosen. Works with no cover art at
        all, and stays legible where a busy cover does not."""
        {"wash": self._mesh_wash, "veil": self._mesh_veil}.get(
            self.mesh_style, self._mesh_blobs)(p, W, H, t)

    def _mesh_blobs(self, p, W: int, H: int, t: float) -> None:
        """Album-palette blobs drifting on out-of-phase Lissajous paths."""
        span = max(W, H) * self.mesh_spread

        for i, c in enumerate(self.mesh_palette()):
            ph = i * 2.399
            cx = W * (0.5 + 0.40 * math.sin(t * 1.9 + ph))
            cy = H * (0.5 + 0.40 * math.cos(t * 1.4 + ph * 1.7))
            rad = max(1.0, span * (0.46 + 0.15 * math.sin(t * 1.1 + ph)))
            g = QRadialGradient(cx, cy, rad)

            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), self._mesh_a(0.65)))
            g.setColorAt(0.55, QColor(c.red(), c.green(), c.blue(), self._mesh_a(0.22)))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            p.fillRect(0, 0, W, H, QBrush(g))

    def _mesh_wash(self, p, W: int, H: int, t: float) -> None:
        """One colour leaning down from the top, the next up from the bottom,
        never falling to nothing; spread and a slight breathing."""
        cols = self.mesh_palette()
        m = min(1.0, 0.5 * self.mesh_spread) * (1.0 + 0.05 * math.sin(t * 1.3))
        m = max(0.0, min(1.0, m))

        for i, c in enumerate(cols[:2]):
            top = i == 0
            g = QLinearGradient(0.0, 0.0 if top else float(H),
                                0.0, float(H) if top else 0.0)
            w = 0.60 if top else 0.34

            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), self._mesh_a(w)))
            g.setColorAt(0.5, QColor(c.red(), c.green(), c.blue(), self._mesh_a(w * m)))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), self._mesh_a(w * m * m)))
            p.fillRect(0, 0, W, H, QBrush(g))

    def _mesh_veil(self, p, W: int, H: int, _t: float) -> None:
        """The wash with no gradient in it: the whole window one album tint.

        Spread here is not a distance -- there is nothing to reach across --
        so it is spent on how much of the second colour is mixed into the
        first, which is the only other thing a flat field can vary.
        """
        cols = self.mesh_palette()
        c = cols[0]

        if len(cols) > 1:
            k = max(0.0, min(0.5, 0.20 * self.mesh_spread))
            o = cols[1]
            c = QColor(int(c.red() * (1 - k) + o.red() * k),
                       int(c.green() * (1 - k) + o.green() * k),
                       int(c.blue() * (1 - k) + o.blue() * k))

        p.fillRect(0, 0, W, H, QColor(c.red(), c.green(), c.blue(), self._mesh_a(0.42)))

    def fade_layer(self) -> QPixmap:
        """Top/bottom vignette, cached: ink over the wall, or in clear mode a
        mask that fades lines to transparent."""
        H = self.height()
        # One column on the GPU (or in minimal), stretched across: it only
        # changes down.
        thin = self.gl_canvas is not None or MM.profile(self.memory)["lean"]
        W = 1 if thin else self.width()
        k = 1.0 if thin else self.devicePixelRatioF()   # device pixels: drawn without a rescale
        clear = self.clear_bg()
        key = (W, H, clear, self.true_black, k)

        if key == self._fade_key and self._fade_pm is not None:
            return self._fade_pm

        pm = QPixmap(math.ceil(W * k), math.ceil(H * k))

        pm.setDevicePixelRatio(k)
        pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)
        g = QLinearGradient(0, 0, 0, H)
        ink = (0, 0, 0) if self.true_black else (7, 7, 10)
        edge = QColor(*ink, 0) if clear else QColor(*ink, 255)
        mid = QColor(*ink, 255) if clear else QColor(*ink, 0)

        g.setColorAt(0.0, edge)
        g.setColorAt(0.26, mid)
        g.setColorAt(0.74, mid)
        g.setColorAt(1.0, edge)
        p.fillRect(0, 0, W, H, g)
        p.end()

        self._fade_key, self._fade_pm = key, pm

        return pm

    def vignette_on(self) -> bool:
        """Whether the top/bottom bands are drawn: in Clear and Framed they are
        what fades the lines out, so they stay whatever Vignette says."""
        return bool(self.vignette) or self.clear_bg()

    def _paint_fade(self, p: QPainter) -> None:
        """Wear the vignette, drawing only its two bands."""
        if not self.vignette_on():
            return

        pm = self.fade_layer()
        k = pm.devicePixelRatio()
        W, H = self.width(), round(pm.height() / k)
        top = min(H, math.ceil(H * 0.26) + 2)
        low = max(top, math.floor(H * 0.74) - 2)
        clear = self.clear_bg()

        if clear:
            p.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_DestinationIn)

        for y, h in ((0, top), (low, H - low)):
            if h > 0:
                band = QRectF(0, round(y * k), pm.width(), round((y + h) * k) - round(y * k))

                if not device_blit(p, pm, band):
                    p.drawPixmap(QRectF(0, y, W, h), pm, QRectF(0, y * k, pm.width(), h * k))

        if clear:
            p.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceOver)

    def pepper_face(self, px: int) -> QPixmap:
        """One hot pepper, drawn once per size."""
        if self._pepper_pm is not None and self._pepper_pm[0] == px:
            return self._pepper_pm[1]

        pm = QPixmap(px * 2, px * 2)

        pm.fill(Qt.GlobalColor.transparent)

        q = QPainter(pm)
        f = QFont()

        f.setFamilies(["Noto Color Emoji", "Apple Color Emoji",
                       "Segoe UI Emoji", f.family()])
        f.setPixelSize(px)
        q.setFont(f)
        q.drawText(QRectF(0, 0, px * 2, px * 2),
                   Qt.AlignmentFlag.AlignCenter, "\U0001F336\ufe0f")
        q.end()

        self._pepper_pm = (px, pm)

        return pm

    def _paint_peppers(self, p: QPainter, H: int) -> None:
        """The pepper troll: hot peppers strewn over every line drawn.

        Each line keeps its own peppers -- seeded by its index, so they sit
        still on the words and scroll with them instead of shimmering.
        """
        px = max(16, round(self.lyric_px() * 2))
        pm = self.pepper_face(px)
        half = pm.width() / 2
        each = max(1, round(self.peppers))

        for i, top, h, lo, hi in self.line_rects:
            y = top - self.scroll

            if y > H or y + h < 0 or hi <= lo:
                continue

            rng = random.Random(i * 7919 + 17)

            for _ in range(each):
                cx = lo + rng.random() * (hi - lo)
                cy = y + rng.random() * h

                p.save()
                p.translate(cx, cy)
                p.rotate(rng.uniform(-40, 40))
                p.drawPixmap(QPointF(-half, -half), pm)
                p.restore()
