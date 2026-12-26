"""The Stereo Enhancer's popover, from the toolbar's EQ button (and a right click on the volume):
on and off, the preset, the EQ's bands dragged in place, the quick knobs and Headphone sound.
Drawn in the home page's look, as Mild Connect's picker (connect_popup) is."""

from __future__ import annotations

import time

from dataclasses import dataclass, field
from typing import Callable

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QMenu, QWidget

from drawing import home_icons as IC
from sound import enhancer as E, sound_page as SP

INK = QColor(236, 234, 238)
PANEL = QColor(30, 25, 36)
W_ = QFont.Weight
SHADOW = 16
WIDTH = 360
SPACE_WORDS = {"off": "Off", "crossfeed": "Crossfeed", "spatial": "Spatial"}


def _a(alpha: float, c: QColor = INK) -> QColor:
    out = QColor(c)

    out.setAlphaF(max(0.0, min(1.0, alpha)))
    return out


def _shade(c: QColor, light: float, sat: float) -> QColor:
    h, _s, _l, _ = c.getHslF()

    return QColor.fromHslF(max(0.0, h), sat, light)


@dataclass
class Row:
    kind: str                       # "switch" | "choice" | "eq" | "slider" | "action" | "note" | "sep"
    label: str = ""
    sub: str = ""
    icon: str = ""
    act: Callable | None = None     # switch/action/choice: clicked; slider: act(value)
    checked: bool = False
    value: float = 0.0              # slider
    lo: float = 0.0
    hi: float = 1.0
    fmt: str = "{:.0f}"
    rect: QRectF = field(default_factory=QRectF)
    track: QRectF = field(default_factory=QRectF)


class FxPopup(QWidget):
    def __init__(self, view) -> None:
        super().__init__(view, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)

        self.v = view
        self.fx = view.homep().fx

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.rows: list[Row] = []
        self.hot = -1
        self.drag: tuple | None = None          # (row index, band index or -1)
        self._anchor = QPointF()
        self._fonts: dict = {}
        pal = getattr(view, "palette", None)
        base = pal[0] if pal else QColor(180, 50, 45)
        self.acc = _shade(base, 0.5, 0.55)
        self.light = _shade(base, 0.84, 0.6)
        self._live = QTimer(self, interval=500, timeout=self._refresh)     # the status line (limiter)

        self._live.start()

    # ------------------------------------------------------------ content
    def build(self) -> None:
        fx, v = self.fx, self.v
        s = fx.state()
        on = bool(v.fx_on)
        rows = [Row("switch", "Stereo Enhancer", fx.status(), "eq", act=lambda: fx.toggle(), checked=on),
                Row("choice", "Preset", fx.preset_name(), "list", act=self._preset_menu),
                Row("eq", "", "", value=0),
                Row("slider", "Bass", "", "speaker", act=lambda x: fx.change(bass=round(x, 1)),
                    value=s.bass, lo=0, hi=E.GAIN_MOST, fmt="+{:.0f} dB"),
                Row("slider", "Clarity", "", "sparkle", act=lambda x: fx.change(clarity=round(x, 1)),
                    value=s.clarity, lo=-6, hi=E.GAIN_MOST, fmt="{:+.0f} dB"),
                Row("slider", "Loudness", "", "gauge", act=lambda x: fx.change(comp=round(x, 2)),
                    value=s.comp, lo=0, hi=1, fmt="{:.0%}"),
                Row("slider", "Width", "", "width", act=lambda x: fx.change(width=round(x, 2)),
                    value=s.width, lo=0, hi=2, fmt="{:.0%}"),
                Row("slider", "Centre", "", "mic", act=lambda x: fx.change(centre=round(x * 2) / 2),
                    value=s.centre, lo=E.CENTRE_LO, hi=E.CENTRE_HI, fmt="{:+.1f} dB"),
                Row("choice", "Channels", dict(SP.CHANNELS)[SP.channels(s)], "width", act=self._chan_menu),
                Row("choice", "Room", s.room.capitalize() if s.room != "off" else "Off", "home",
                    act=self._room_menu),
                Row("choice", "Headphone sound", SPACE_WORDS.get(v.home_space, "Off"), "headphones",
                    act=self._space_menu),
                Row("sep"),
                Row("action", "Open the Sound page", "every setting, presets, rules", "right",
                    act=lambda: v.homep().open_sound())]

        if s.room != "off":
            rows.insert(10, Row("slider", "Room level", "", "home", act=lambda x: fx.change(room_mix=round(x, 2)),
                               value=s.room_mix, lo=0, hi=1, fmt="{:.0%}"))

        self.rows = rows

        self._layout()

    def _refresh(self) -> None:
        if self.isVisible() and self.drag is None:
            st = self.fx.status()

            if self.rows and self.rows[0].sub != st:
                self.rows[0].sub = st

                self.update()

    # ------------------------------------------------------------ geometry
    def font(self, px: float, weight=W_.DemiBold) -> QFont:
        key = (px, int(weight.value))
        f = self._fonts.get(key)

        if f is None:
            f = self.v.ui_font(px, weight)

            f.setPixelSize(max(8, int(round(px))))

            self._fonts[key] = f

        return f

    def _layout(self) -> None:
        m, pad = SHADOW, 8.0
        x, w = m + pad, WIDTH - 2 * pad
        y = m + pad

        for r in self.rows:
            h = {"switch": 56.0, "eq": 132.0, "slider": 44.0, "sep": 13.0}.get(r.kind, 46.0 if r.sub else 40.0)
            r.rect = QRectF(x, y, w, h)

            if r.kind == "slider":
                r.track = QRectF(x + 130, y + h / 2 - 2, w - 130 - 70, 4)
            elif r.kind == "eq":
                r.track = QRectF(x + 14, y + 10, w - 28, h - 34)

            y += h

        y += pad
        self.resize(WIDTH + 2 * m, int(y + m))
        self._place()

    def _place(self) -> None:
        if self._anchor.isNull():
            return

        a = self._anchor.toPoint()
        scr = QGuiApplication.screenAt(a) or QGuiApplication.primaryScreen()
        area = scr.availableGeometry() if scr is not None else QRect(0, 0, 4000, 4000)
        w, h = self.width(), self.height()
        x = a.x() - w // 2
        y = a.y() + 6 - SHADOW

        if y + h > area.bottom():
            y = a.y() - h - 6 + SHADOW

        x = max(area.left() - SHADOW, min(x, area.right() - w + SHADOW))
        y = max(area.top() - SHADOW, min(y, area.bottom() - h + SHADOW))

        self.move(x, y)

    def open_at(self, gpos) -> None:
        self._anchor = QPointF(gpos)

        self.build()
        self.show()
        self.setFocus()

    # ------------------------------------------------------------ menus
    def _menu(self, items: list[tuple[str, Callable, bool]]) -> None:
        m = QMenu(self)

        for label, act, cur in items:
            a = m.addAction(label)

            a.setCheckable(True)
            a.setChecked(cur)
            a.triggered.connect(lambda _c=False, f=act: (f(), self.build(), self.update()))

        m.exec(QCursor.pos())

    def _preset_menu(self) -> None:
        cur = self.fx.preset_name()

        self._menu([(n + ("  (yours)" if mine else ""), (lambda n=n: self.fx.use_preset(n)), n == cur)
                    for n, mine in self.fx.presets()])

    def _room_menu(self) -> None:
        cur = self.fx.state().room

        self._menu([(k.capitalize() if k != "off" else "Off", (lambda k=k: self.fx.change(room=k)), k == cur)
                    for k in E.ROOMS])

    def _chan_menu(self) -> None:
        cur = SP.channels(self.fx.state())

        self._menu([(w, (lambda k=k: self.fx.change(mono=k == "mono", swap=k == "swap")), k == cur)
                    for k, w in SP.CHANNELS])

    def _space_menu(self) -> None:
        cur = self.v.home_space

        self._menu([(w, (lambda k=k: self.v.menu_set("home_space", k)), k == cur)
                    for k, w in SPACE_WORDS.items()])

    # ------------------------------------------------------------ input
    def _at(self, pos: QPointF) -> int:
        for i, r in enumerate(self.rows):
            if r.rect.contains(pos) and r.kind not in ("sep", "note"):
                return i

        return -1

    def _band_at(self, r: Row, x: float) -> int:
        n = len(self.fx.state().bands)
        k = int((x - r.track.x()) / max(1.0, r.track.width()) * n)

        return max(0, min(n - 1, k))

    def _drag_to(self, pos: QPointF) -> None:
        i, band = self.drag
        r = self.rows[i]

        if r.kind == "eq":
            f = 1.0 - (pos.y() - r.track.y()) / max(1.0, r.track.height())
            db = round((max(0.0, min(1.0, f)) * 2 - 1) * E.GAIN_MOST * 2) / 2      # 0.5 dB steps
            s = self.fx.state()

            if s.bands[band] != db:
                bands = list(s.bands)
                bands[band] = db

                self.fx.change(bands=bands)
        elif r.kind == "slider":
            f = max(0.0, min(1.0, (pos.x() - r.track.x()) / max(1.0, r.track.width())))
            r.value = r.lo + f * (r.hi - r.lo)

            r.act(r.value)

        self.rows[0].sub = self.fx.status()

        self.update()

    def mousePressEvent(self, e) -> None:
        m = SHADOW
        card = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

        if not card.contains(e.position()):     # a click elsewhere (or on the shadow) closes it
            global _closed_at

            _closed_at = time.monotonic()

            self.close()
            return

        if e.button() != Qt.MouseButton.LeftButton:
            return

        i = self._at(e.position())

        if i < 0:
            return

        r = self.rows[i]

        if r.kind in ("eq", "slider"):
            self.drag = (i, self._band_at(r, e.position().x()) if r.kind == "eq" else -1)

            self._drag_to(e.position())

    def mouseMoveEvent(self, e) -> None:
        if self.drag is not None:
            self._drag_to(e.position())
            return

        i = self._at(e.position())

        if i != self.hot:
            self.hot = i

            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return

        if self.drag is not None:
            self.drag = None

            self.build()
            self.update()
            return

        i = self._at(e.position())

        if i < 0:
            return

        r = self.rows[i]

        if r.kind == "action":
            self.close()
            QTimer.singleShot(0, r.act)
        elif r.kind in ("switch", "choice") and r.act is not None:
            r.act()
            self.build()
            self.update()

    def wheelEvent(self, e) -> None:
        """The wheel nudges a slider or band under the pointer."""
        i, turned = self._at(e.position()), e.angleDelta().y()

        if i < 0 or not turned:         # a sideways scroll is no step down
            return

        r = self.rows[i]
        step = 1 if turned > 0 else -1

        if r.kind == "slider":
            r.act(max(r.lo, min(r.hi, r.value + step * (r.hi - r.lo) / 24)))
        elif r.kind == "eq":
            s = self.fx.state()
            k = self._band_at(r, e.position().x())
            bands = list(s.bands)
            bands[k] = max(-E.GAIN_MOST, min(E.GAIN_MOST, bands[k] + step * 0.5))

            self.fx.change(bands=bands)

        self.build()
        self.update()

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(e)

    # ------------------------------------------------------------ paint
    def paintEvent(self, _e) -> None:
        p = QPainter(self)

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        m = SHADOW
        panel = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

        p.setPen(Qt.PenStyle.NoPen)
        for k in range(m, 0, -2):
            f = k / m

            p.setBrush(QColor(0, 0, 0, int(26 * (1 - f) ** 2)))
            p.drawRoundedRect(panel.adjusted(-k, -k + 4, k, k + 4), 14 + k, 14 + k)

        p.setBrush(PANEL)
        p.setPen(QPen(_a(0.10), 1))
        p.drawRoundedRect(panel.adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        for i, r in enumerate(self.rows):
            self._row(p, r, i == self.hot)

        p.end()

    def _text(self, p, r: QRectF, s: str, px: float, weight, colour: QColor,
              align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter) -> None:
        f = self.font(px, weight)

        p.setFont(f)
        p.setPen(colour)
        p.drawText(r, int(align), QFontMetricsF(f).elidedText(s, Qt.TextElideMode.ElideRight, r.width()))

    def _row(self, p: QPainter, r: Row, hot: bool) -> None:
        box = r.rect
        on = bool(self.v.fx_on)

        if r.kind == "sep":
            p.setPen(QPen(_a(0.08), 1))

            y = box.center().y()

            p.drawLine(QPointF(box.x() + 10, y), QPointF(box.right() - 10, y))
            return

        if r.kind == "eq":
            self._eq(p, r, on)
            return

        p.setPen(Qt.PenStyle.NoPen)
        if hot and r.kind in ("switch", "choice", "action"):
            p.setBrush(_a(0.08))
            p.drawRoundedRect(box, 10, 10)

        if r.kind == "switch":
            badge = QRectF(box.x() + 8, box.center().y() - 18, 36, 36)

            p.setBrush(self.acc if on else _a(0.10))
            p.drawEllipse(badge)
            IC.draw(p, "eq", badge.adjusted(9, 9, -9, -9), QColor(255, 255, 255) if on else _a(0.8))

            tx = badge.right() + 12

            self._text(p, QRectF(tx, box.y() + 8, box.right() - tx - 60, 20), r.label, 15.5, W_.Bold, INK)
            self._text(p, QRectF(tx, box.y() + 28, box.right() - tx - 60, 18), r.sub, 12.5, W_.Medium,
                       _a(0.75, self.light) if on else _a(0.55))

            t = QRectF(box.right() - 50, box.center().y() - 11, 38, 22)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.acc if on else _a(0.18))
            p.drawRoundedRect(t, 11, 11)
            p.setBrush(QColor(255, 255, 255))
            p.drawEllipse(QRectF(t.right() - 20 if on else t.x() + 2, t.y() + 2, 18, 18))
            return

        dim = 1.0 if on or r.kind in ("action",) or r.label == "Headphone sound" else 0.5

        IC.draw(p, r.icon if r.icon in IC.SVG else "eq", QRectF(box.x() + 14, box.center().y() - 9, 18, 18),
                _a(0.75 * dim))

        tx = box.x() + 44

        if r.kind == "slider":
            self._text(p, QRectF(tx, box.y(), 84, box.height()), r.label, 14, W_.DemiBold, _a(0.92 * dim))

            t = r.track

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_a(0.16))
            p.drawRoundedRect(t, 2, 2)

            f = (r.value - r.lo) / max(1e-9, r.hi - r.lo)
            zero = (0 - r.lo) / (r.hi - r.lo) if r.lo < 0 < r.hi else (1 - r.lo) / (r.hi - r.lo) if r.label == "Width" else 0.0
            a, b = sorted((zero, f))

            p.setBrush(self.light if on else _a(0.6))
            p.drawRoundedRect(QRectF(t.x() + t.width() * a, t.y(), t.width() * (b - a), t.height()), 2, 2)
            p.setBrush(QColor(255, 255, 255) if on else _a(0.7))
            p.drawEllipse(QPointF(t.x() + t.width() * f, t.center().y()), 7, 7)
            self._text(p, QRectF(t.right() + 10, box.y(), box.right() - t.right() - 14, box.height()),
                       r.fmt.format(r.value), 12.5, W_.DemiBold, _a(0.65 * dim),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return

        right = box.right() - 12

        if r.kind == "choice":
            fm = QFontMetricsF(self.font(13.5, W_.DemiBold))
            vw = min(150.0, fm.horizontalAdvance(r.sub) + 22)

            self._text(p, QRectF(right - vw, box.y(), vw - 16, box.height()), r.sub, 13.5, W_.DemiBold,
                       self.light if on or r.label == "Headphone sound" else _a(0.6),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            IC.draw(p, "down", QRectF(right - 12, box.center().y() - 6, 12, 12), _a(0.6))
            self._text(p, QRectF(tx, box.y(), right - vw - tx - 8, box.height()), r.label, 14, W_.DemiBold,
                       _a(0.92 * dim))
            return

        if r.sub:
            self._text(p, QRectF(tx, box.y() + 5, right - tx, 20), r.label, 14, W_.DemiBold, _a(0.92))
            self._text(p, QRectF(tx, box.y() + 24, right - tx, 17), r.sub, 12, W_.Medium, _a(0.5))
        else:
            self._text(p, QRectF(tx, box.y(), right - tx, box.height()), r.label, 14, W_.DemiBold, _a(0.92))

    def _eq(self, p: QPainter, r: Row, on: bool) -> None:
        """The bands as bars from 0 dB, the response curve over them, the frequencies under."""
        s = self.fx.state()
        t = r.track
        n = len(s.bands)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_a(0.04))
        p.drawRoundedRect(t.adjusted(-6, -4, 6, 4), 8, 8)

        mid = t.center().y()

        p.setPen(QPen(_a(0.12), 1))
        p.drawLine(QPointF(t.x(), mid), QPointF(t.right(), mid))

        bw = t.width() / n
        col = self.light if on else _a(0.55)

        for k, g in enumerate(s.bands):
            cx = t.x() + bw * (k + 0.5)
            y = mid - g / E.GAIN_MOST * (t.height() / 2)
            hot = self.drag is not None and self.drag[1] == k

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_a(0.35 if hot else 0.22, col))

            top, bot = sorted((y, mid))

            p.drawRoundedRect(QRectF(cx - bw * 0.18, top, bw * 0.36, max(1.5, bot - top)), 2, 2)
            p.setBrush(QColor(255, 255, 255) if on else _a(0.7))
            p.drawEllipse(QPointF(cx, y), 5 if hot else 4, 5 if hot else 4)

            f = s.freqs()[k]
            lab = E.hz_label(f)

            self._text(p, QRectF(cx - bw / 2, t.bottom() + 4, bw, 16), lab, 10.5, W_.DemiBold, _a(0.45),
                       Qt.AlignmentFlag.AlignCenter)

        try:
            freqs, db = E.response(s, 48000, 96)
        except Exception:                   # scipy missing: bars only
            return

        import math

        lo, hi = math.log(s.freqs()[0] / 1.5), math.log(s.freqs()[-1] * 1.25)
        path = QPainterPath()

        for j, (f, d) in enumerate(zip(freqs, db)):
            x = t.x() + (math.log(f) - lo) / (hi - lo) * t.width()

            if x < t.x() or x > t.right():
                continue

            y = mid - max(-1.2, min(1.2, d / E.GAIN_MOST)) * (t.height() / 2)

            path.lineTo(x, y) if path.elementCount() else path.moveTo(x, y)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_a(0.85 if on else 0.4, col), 1.6))
        p.drawPath(path)


_open: list[FxPopup] = []
_closed_at = 0.0        # when a click outside last closed it: that same click on its button must not reopen it


def show(view, gpos) -> FxPopup:
    """Open the popover at a global point, in place of any still open."""
    if time.monotonic() - _closed_at < 0.3:     # the click that closed it, replayed onto its button
        return None

    for old in _open:
        try:
            old.close()
        except RuntimeError:
            pass

    _open.clear()

    pop = FxPopup(view)

    _open.append(pop)
    # This one only: the one before is destroyed after its successor was put in the list.
    pop.destroyed.connect(lambda *_: _open.remove(pop) if pop in _open else None)
    pop.open_at(gpos)
    return pop
