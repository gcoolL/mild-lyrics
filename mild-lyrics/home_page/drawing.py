"""Text, icons, covers and buttons, as every page here draws them."""

from __future__ import annotations

import hashlib

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap

from drawing import home_icons as IC
from .common import DARK, hit_key, INK, PINK, RED, shade, W_

FACES = 200             # fonts kept: each size and weight at one window size
MEASURED = 4000         # texts measured, kept with each font
TINTS = 500             # covers whose colours are kept
LEFT = Qt.AlignmentFlag.AlignLeft
MIDDLE = Qt.AlignmentFlag.AlignVCenter


def broken(s: str, width: float, advance) -> list[str]:
    """`s` in lines no wider than `width`, cut between words; `advance` gives a text's width."""
    lines, line = [], ""

    for word in (s or "").split():
        longer = (line + " " + word).strip()

        if advance(longer) <= width or not line:
            line = longer
        else:
            lines.append(line)

            line = word

    return lines + ([line] if line else [])


class Face:
    """One font, its metrics, and what was measured with it: a page asks for the same texts at
    the same widths in every frame."""

    __slots__ = ("font", "fm", "_cuts", "_lines")

    def __init__(self, font: QFont) -> None:
        self.font = font
        self.fm = QFontMetricsF(font)
        self._cuts: dict[tuple, tuple[str, float]] = {}
        self._lines: dict[tuple, list[str]] = {}

    def cut(self, s: str, width: float | None) -> tuple[str, float]:
        """(`s` with an ellipsis where it passes `width`, how wide that is); None: never cut."""
        key = (s, width)
        got = self._cuts.get(key)

        if got is None:
            if len(self._cuts) >= MEASURED:
                self._cuts.clear()

            if width is not None:
                s = self.fm.elidedText(s, Qt.TextElideMode.ElideRight, max(0.0, width))

            got = self._cuts[key] = (s, self.fm.horizontalAdvance(s))

        return got

    def lines(self, s: str, width: float) -> list[str]:
        """`s` in lines no wider than `width`. The list is the kept one: not to be changed."""
        key = (s, width)
        got = self._lines.get(key)

        if got is None:
            if len(self._lines) >= MEASURED:
                self._lines.clear()

            got = self._lines[key] = broken(s, width, self.fm.horizontalAdvance)

        return got


class Drawing:
    """Text, icons, covers and buttons, as every page here draws them."""

    def S(self, x: float) -> float:
        return x * self.u

    def face(self, px: float, weight=W_.DemiBold) -> Face:
        """The font at `px` design pixels, with its measurements."""
        key = (round(px * self.u, 1), int(weight.value if hasattr(weight, "value") else weight),
               self.v.ui_family, self.v.ui_weight)    # the Font setting, changed while the app runs
        got = self._faces.get(key)

        if got is None:
            font = self.v.ui_font(px * self.u, weight)

            font.setPixelSize(max(8, int(round(px * self.u))))
            if len(self._faces) >= FACES:
                self._faces.clear()

            got = self._faces[key] = Face(font)

        return got

    def font(self, px: float, weight=W_.DemiBold) -> QFont:
        return self.face(px, weight).font

    def fm(self, px: float, weight=W_.DemiBold) -> QFontMetricsF:
        return self.face(px, weight).fm

    @staticmethod
    def page_scale(W: float, H: float) -> float:
        """Real pixels to a design pixel (the design is 1440 by 900) in a window this size."""
        return max(0.82, min(1.45, min(W / 1440.0, H / 900.0) * 1.05))

    def lay(self, W: int, H: int) -> dict:
        self.u = self.page_scale(W, H)
        dw = W / self.u
        self.bp = "L" if dw >= 1200 else "M" if dw >= 900 else "S" if dw >= 600 else "XS"
        rail = self.bp in ("S", "XS")
        side = self.S({"L": 260, "M": 220, "S": 64, "XS": 56}[self.bp])
        np = self.v.home_np
        top = self.S(72 if H / self.u >= 520 else 56) if np == "toolbar" else 0.0
        bar = self.S(84 if H / self.u >= 520 else 64) if np in ("card", "bar") else 0.0
        pad = {"L": (28, 36), "M": (24, 28), "S": (20, 20), "XS": (14, 14)}[self.bp]
        self.content = QRectF(side, top, W - side, H - top - bar)

        return {"W": W, "H": H, "side": side, "top": top, "bar": bar, "rail": rail,
                "px": self.S(pad[1]), "py": self.S(pad[0])}

    def cols(self, w: float, want: dict) -> int:
        return want[self.bp]

    def hit(self, kind: str, payload, r: QRectF) -> QRectF:
        """A place that answers the mouse; inside a part that scrolls (_hit_clip), only what shows of it."""
        clip = self._hit_clip

        if clip is None:
            self.hits.append((kind, payload, QRectF(r)))
        elif r.intersects(clip):
            self.hits.append((kind, payload, r.intersected(clip)))

        return r

    def hot(self, kind: str, payload=None) -> bool:
        h = self.hover

        if not h or h[0] != kind:
            return False

        return payload is None or h[1] is payload or hit_key(h) == hit_key((kind, payload))

    def text(self, p: QPainter, r: QRectF, s: str, px: float, weight=W_.DemiBold,
             colour: QColor = INK, align=LEFT, elide: bool = True, valign=MIDDLE) -> float:
        """One line of text in `r`; returns how wide it came out."""
        face = self.face(px, weight)
        s, wide = face.cut(s or "", r.width() if elide else None)

        p.setFont(face.font)
        p.setPen(colour)
        p.drawText(r, int(align | valign), s)
        return wide

    def lines_of(self, s: str, w: float, px: float, weight) -> list[str]:
        """`s` in lines no wider than `w`, all of them; the kept list, not to be changed."""
        return self.face(px, weight).lines(s or "", w)

    def lines_cut(self, s: str, w: float, px: float, weight, rows: int) -> list[str]:
        """lines_of up to `rows`, the last ending in "…" when there was more."""
        face = self.face(px, weight)
        lines = face.lines(s or "", w)

        return lines if len(lines) <= rows else [*lines[:rows - 1], face.cut(lines[rows - 1] + " …", w)[0]]

    def wrap(self, p: QPainter, x: float, y: float, w: float, s: str, px: float,
             weight=W_.Medium, colour: QColor = INK, rows: int = 3, lh: float = 1.35,
             align=LEFT, draw: bool = True) -> float:
        """Word-wrapped text from (x, y); returns the height used (`draw` False: only measured)."""
        lines = self.lines_cut(s, w, px, weight, rows)
        h = self.fm(px, weight).height() * lh

        for i, ln in enumerate(lines if draw else ()):
            self.text(p, QRectF(x, y + i * h, w, h), ln, px, weight, colour, align)

        return h * len(lines)

    @staticmethod
    def a(alpha: float, c: QColor = INK) -> QColor:
        out = QColor(c)

        out.setAlphaF(max(0.0, min(1.0, alpha)))
        return out

    def rr(self, p: QPainter, r: QRectF, rad: float, fill: QColor | None,
           line: QColor | None = None) -> None:
        """A rounded box, filled, outlined or both."""
        p.setPen(QPen(line, 1) if line is not None else Qt.PenStyle.NoPen)
        p.setBrush(fill if fill is not None else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, rad, rad)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def icon(self, p: QPainter, name: str, r: QRectF, colour: QColor = INK) -> None:
        IC.draw(p, name, r, colour)

    def accent(self) -> tuple[QColor, QColor]:
        """(button fill, light tint) from the cover, or the design's red."""
        pal = getattr(self.v, "palette", None)

        if pal:
            c = pal[0]

            return shade(c, 0.42, 0.45), shade(c, 0.83, 0.55)

        return QColor(RED), QColor(PINK)

    def art_tint(self, url: str, bg: str = "") -> tuple[QColor, QColor]:
        """(button fill, light tint) from this cover's own colours, as accent() makes them from the
        playing song's: the cover's main colour, or Apple's `bg` until the cover has come; accent()
        with neither."""
        key = (url, bg)

        if key in self._tints:              # None: a cover without a colour of its own
            return self._tints[key] or self.accent()

        colour = None
        cover = self.v.thumb(url, 64) if url else None
        come = cover is not None and not cover.isNull()

        if come:
            from viewer.pictures import palette_of

            pal = palette_of(cover.toImage(), 1)
            colour = pal[0] if pal else None

        if colour is None and bg:
            colour = QColor(bg)

            if colour.isValid() and colour.lightnessF() < 0.12:     # a near-black cover: no colour to lend
                colour = None

        got = (shade(colour, 0.42, 0.45), shade(colour, 0.83, 0.55)) if colour is not None else None

        if come or not url:                 # while the cover is on its way, `bg` only stands in
            if len(self._tints) >= TINTS:
                self._tints.clear()

            self._tints[key] = got

        return got or self.accent()

    def placeholder(self, name: str) -> QColor:
        """A missing cover's colour, always the same one for a name."""
        n = int(hashlib.sha1((name or "?").encode()).hexdigest()[:6], 16)

        return QColor.fromHsl(n % 360, 70, 70)

    def cover(self, p: QPainter, r: QRectF, url: str, rad: float, name: str = "",
              round_: bool = False, label: bool = True, spare=None) -> None:
        """A picture filling `r`, cropped to it; `spare`, or a plain card with `name`, until it has come."""
        pm = self.v.thumb(url, max(r.width(), r.height()) * self.v.devicePixelRatioF()) if url else None
        pm = spare if pm is None or pm.isNull() else pm
        path = QPainterPath()

        if round_:
            path.addEllipse(r)
        else:
            path.addRoundedRect(r, rad, rad)

        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        if pm is not None and not pm.isNull():
            sw, sh = pm.width(), pm.height()
            k = min(sw / max(1.0, r.width()), sh / max(1.0, r.height()))
            src = QRectF((sw - r.width() * k) / 2, (sh - r.height() * k) / 2,
                         r.width() * k, r.height() * k)

            p.drawPixmap(r, pm, src)
        else:
            c = self.placeholder(name)

            p.fillRect(r, c)
            if label and name and r.width() > self.S(40):
                ink = QColor(42, 18, 20) if c.lightnessF() > 0.55 else INK
                px = max(10.0, min(30.0, r.width() / self.u * 0.13))
                pad = r.width() * 0.07

                self.wrap(p, r.x() + pad, r.bottom() - pad - self.fm(px, W_.Black).height() * 2.1,
                          r.width() - 2 * pad, name, px, W_.Black, ink, rows=2, lh=1.05)

        p.restore()

    def playing_cover(self, p: QPainter, r: QRectF, it: dict, rad: float, label: bool = True,
                      moving: QPixmap | None = None) -> None:
        """The playing song's cover: `moving`, the animated one's frame, else the lyrics view's
        own picture, else the item's."""
        full = moving or self.v.art_full

        if full is None or (self.player.active and moving is None):
            self.cover(p, r, it["art"], rad, it["name"], label=label)
            return

        path = QPainterPath()

        path.addRoundedRect(r, rad, rad)
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        p.drawPixmap(r, full, QRectF(full.rect()))
        p.restore()

    def badge(self, p: QPainter, x: float, cy: float, s: str, right: bool = False) -> float:
        """A small word in a box, from `x` or ending there (`right`); returns its width."""
        fm = self.fm(12.5, W_.DemiBold)
        w = fm.horizontalAdvance(s) + self.S(16)
        h = self.S(22)
        r = QRectF(x - w if right else x, cy - h / 2, w, h)

        self.rr(p, r, self.S(6), self.a(0.10))
        self.text(p, r, s, 12.5, W_.DemiBold, self.a(0.75), Qt.AlignmentFlag.AlignHCenter)
        return w

    def button(self, p: QPainter, x: float, y: float, label: str, kind: str, payload=None,
               icon: str = "", style: str = "soft", h: float = 40, px: float = 16,
               right: bool = False) -> QRectF:
        """A button the design's way: flush-left label, icon first."""
        ih = self.S(18) if icon else 0.0
        gap = self.S(8) if icon and label else 0.0
        w = self.S(32) + ih + gap + self.face(px, W_.Bold).cut(label, None)[1] if label else self.S(h)
        r = QRectF(x - w if right else x, y, w, self.S(h))
        hot = self.hot(kind, payload)
        acc, _light = self.accent()

        if style == "primary":
            fill, ink = (QColor(255, 255, 255) if hot else INK), DARK
        elif style == "accent":
            fill, ink = (shade(acc, 0.5) if hot else acc), QColor(255, 255, 255)
        elif style == "ghost":
            fill, ink = (self.a(0.09) if hot else None), INK
        else:
            fill, ink = self.a(0.16 if hot else 0.10), INK

        self.rr(p, r, self.S(9) if label else r.height() / 2, fill)

        cx = r.x() + (self.S(16) if label else (r.width() - ih) / 2)

        if icon:
            self.icon(p, icon, QRectF(cx, r.center().y() - ih / 2, ih, ih), ink)
            cx += ih + gap

        if label:
            self.text(p, QRectF(cx, r.y(), r.right() - cx, r.height()), label, px, W_.Bold, ink,
                      elide=False)

        return self.hit(kind, payload, r)

    def seg(self, p: QPainter, x: float, y: float, opts: list[tuple[str, str]], cur: str,
            kind: str, right: bool = False, px: float = 15, h: float = 36) -> QRectF:
        """A row of choices (key, label), one of them on; returns its box."""
        face = self.face(px, W_.DemiBold)
        ws = [face.cut(lbl, None)[1] + self.S(28) for _k, lbl in opts]
        total = sum(ws) + self.S(8)
        x0 = x - total if right else x
        box = QRectF(x0, y, total, self.S(h))

        self.rr(p, box, self.S(10), self.a(0.08))

        cx = x0 + self.S(4)

        for (k, lbl), w in zip(opts, ws):
            r = QRectF(cx, y + self.S(4), w, self.S(h - 8))
            on = k == cur

            if on:
                self.rr(p, r, self.S(7), INK)
            elif self.hot(kind, k):
                self.rr(p, r, self.S(7), self.a(0.08))

            self.text(p, r, lbl, px, W_.DemiBold, DARK if on else self.a(0.75),
                      Qt.AlignmentFlag.AlignHCenter, elide=False)
            self.hit(kind, k, r)
            cx += w

        return box

    def switch(self, p: QPainter, r: QRectF, on: bool) -> None:
        self.rr(p, r, r.height() / 2, INK if on else self.a(0.18))

        d = r.height() - self.S(4)          # the knob's diameter
        x = r.right() - d - self.S(2) if on else r.x() + self.S(2)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 22, 27) if on else self.a(0.75))
        p.drawEllipse(QRectF(x, r.y() + self.S(2), d, d))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def heart(self, p: QPainter, r: QRectF, item: dict) -> None:
        if not self.likeable(item):
            return

        on = self.is_liked(item)
        hot = self.hot("heart", item)

        self.icon(p, "heartF" if on else "heart", r,
                  self.accent()[1] if on else self.a(0.85 if hot else 0.45))
        self.hit("heart", item, r.adjusted(-4, -4, 4, 4))
