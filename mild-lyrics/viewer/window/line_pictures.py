"""Lines, blurred lines and glows kept as pictures."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPixmap, QRadialGradient

import renderers as RD
from system import memory_mode as MM
from words import periodic as PT
from renderers import soft_scale
from renderers.common import font_key
from .. import pictures
from ..defaults import GLOW_FLOOR, GLOW_FULL
from ..pictures import _pm_bytes


def _draw_readings(p: QPainter, readings, x0: float, y: float, font: QFont,
                   fm: QFontMetricsF) -> None:
    """One row's readings on the baseline `y`, each centred on the word it is for."""
    was = p.font()

    p.setFont(font)
    for cx, read, _s, _e in readings:
        p.drawText(QPointF(x0 + cx - fm.horizontalAdvance(read) / 2, y), read)

    p.setFont(was)


class LinePictures:
    """Lines, blurred lines and glows kept as pictures."""

    def line_pixmap(self, idx: int, width: float, blur: int,
                    pen: QColor | None = None) -> QPixmap | None:
        """Line `idx` drawn unsung and blurred by `blur`, kept. Past the frame's share of new
        pictures, the same line at another blur; None where there is none of those either."""
        half = pen is None and self._lean_lines   # glows are cut by pixel
        # a glow is shifted with the letters it lights; numbers there ghost
        bare = pen is not None and self.periodic in PT.READS
        pen = self.base_colour(self.lines[idx]) if pen is None else pen
        key = (self.line_ink(self.lines[idx]), int(width), blur,
               int(self.lyric_px()), self.align, self.roman, pen.rgb(),
               self.lyric_font_key(), bare)
        hit = self.pix_cache.get(key)

        if hit is not None:
            self.pix_cache.move_to_end(key)
            self._pix_now.add(key)
            return hit

        if self._pix_left <= 0:
            near = self._nearest_blur(key, blur)

            if near is not None:
                return near

            if self._new_left <= 0:
                return None

            self._new_left -= 1

        rows, fm, h, rrows, rfm, ruby, rufm = self.layout_line(idx, width)
        pad = 10 + blur * 6
        pm = QPixmap(int(width + pad * 2), int(h + pad * 2))

        pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)

        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(self.lyric_font(self.lines[idx]["background"]))
        p.setPen(pen)

        ruh = self.ruby_h(rufm)
        lead = self.ruby_lead(ruh, ruby)
        y = pad + lead + fm.ascent()
        rufont = self.ruby_font(self.lines[idx]) if rufm is not None else None

        for r, row in enumerate(rows):
            if (rufont is not None and r < len(ruby)
                    and not (bare and getattr(ruby, "place", "over") != "over")):
                _draw_readings(p, ruby[r], pad, self.ruby_base(y, fm, ruh, rufm, ruby), rufont, rufm)

            for x, w, txt, s, e in row:
                p.drawText(QPointF(pad + x, y), txt)

            y += fm.height() * 1.06 + ruh

        if rrows and rfm is not None:
            rfont = self.roman_font(self.lines[idx])

            p.setFont(rfont)

            rruh, rruby, rrufm = self.roman_band(rrows)

            y += (fm.height() * 0.10 - fm.ascent() - lead + rfm.ascent()
                  + self.ruby_lead(rruh, rruby))
            for r, row in enumerate(rrows):
                for x, w, txt, s, e in row:
                    p.drawText(QPointF(pad + x, y), txt)

                if r < len(rruby) and not bare:
                    _draw_readings(p, rruby[r], pad, self.ruby_base(y, rfm, rruh, rrufm, rruby),
                                   self.roman_ruby_font(self.lines[idx]), rrufm)

                y += rfm.height() * 1.04 + rruh

        p.end()
        if blur:
            pm = soft_scale(pm, 1 + blur * self.blur_reach(), keep_half=half)

        self._pix_left -= 1

        self.pix_cache[key] = pm

        self._pix_now.add(key)
        self._pix_bytes += _pm_bytes(pm)
        if self._pix_bytes > pictures.PIX_BUDGET:
            self.shed_pixmaps(pictures.PIX_BUDGET)

        return pm

    BLUR_PX = 46.0      # the lyric size the depth blur and the line glow were set by (lyric_px's cap)

    def blur_reach(self) -> float:
        """How far a blur level reaches, as a share of its reach at BLUR_PX: a level is a shrink
        in pixels, so 20 px lyrics in a small window were blurred, and their glow spread, twice
        as far for their size as 37 px ones full screen (same settings, 2026-12-17). Bigger
        text keeps the reach it had."""
        return max(0.2, min(1.0, self.lyric_px() / self.BLUR_PX))

    def shed_pixmaps(self, budget: int = 0) -> None:
        """Line pictures down to `budget`, oldest first, never one drawn in
        the last two frames: a budget smaller than the column (minimal, a
        big window) otherwise evicted lines about to be drawn, and they
        flickered between blur levels (docs/notes memory_mode.md)."""
        keep = self._pix_now | self._pix_last

        for k in [k for k in self.pix_cache if k not in keep]:
            if self._pix_bytes <= budget:
                break

            self._pix_bytes -= _pm_bytes(self.pix_cache.pop(k))

    def _nearest_blur(self, key: tuple, blur: int):
        """The same line at the nearest blur level already cached, or None."""
        for step in range(1, RD.MAX_BLUR + 1):
            for cand in (blur - step, blur + step):
                if 0 <= cand <= RD.MAX_BLUR:
                    near = key[:2] + (cand,) + key[3:]
                    hit = self.pix_cache.get(near)

                    if hit is not None:
                        self.pix_cache.move_to_end(near)
                        self._pix_now.add(near)
                        return hit

        return None

    def glow_pixmap(self, txt: str, font: QFont, radius: int) -> QPixmap:
        """Soft halo for the syllable being sung right now."""
        key = (txt, font_key(font), radius)
        hit = self.glow_cache.get(key)

        if hit is not None:
            self.glow_cache.move_to_end(key)
            return hit

        fm = QFontMetricsF(font)
        pad = radius * 3
        pm = QPixmap(int(fm.horizontalAdvance(txt) + pad * 2), int(fm.height() + pad * 2))

        pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)

        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(font)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QPointF(pad, pad + fm.ascent()), txt)
        p.end()

        pm = soft_scale(pm, 1 + radius)
        self.glow_cache[key] = pm

        self._glow_bytes += _pm_bytes(pm)
        while self._glow_bytes > pictures.GLOW_BUDGET and len(self.glow_cache) > 1:
            _old, gone = self.glow_cache.popitem(last=False)

            self._glow_bytes -= _pm_bytes(gone)

        return pm

    def glow_layer(self) -> QPixmap:
        """Accent wash over the cover, cached, scaled by the cover's real
        brightness."""
        W, H = self.width(), self.height()
        floor = 0.0 if self.true_black else GLOW_FLOOR
        lift = min(1.0, max(floor, self.art_luma / GLOW_FULL))
        div = 4 if MM.profile(self.memory)["lean"] else 1   # soft: filter it up
        key = (W, H, tuple(c.rgb() for c in self.palette), self._section,
               round(lift, 2), div)

        if key == self._glow_key and self._glow_pm is not None:
            return self._glow_pm

        pm = QPixmap(max(1, -(-W // div)), max(1, -(-H // div)))

        pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)

        if div > 1:
            p.scale(pm.width() / W, pm.height() / H)

        spots = ((0.72, 0.30, 0.85, 100), (0.16, 0.86, 0.66, 58), (0.86, 0.80, 0.55, 44))

        for i, (cx, cy, rad, alpha) in enumerate(spots):
            a = self.palette[(i + self._section) % len(self.palette)]
            alpha = int(round(alpha * lift))
            g = QRadialGradient(W * cx, H * cy, max(W, H) * rad)

            g.setColorAt(0.0, QColor(a.red(), a.green(), a.blue(), alpha))
            g.setColorAt(1.0, QColor(a.red(), a.green(), a.blue(), 0))
            p.fillRect(0, 0, W, H, QBrush(g))

        p.end()

        self._glow_key, self._glow_pm = key, pm

        return pm
