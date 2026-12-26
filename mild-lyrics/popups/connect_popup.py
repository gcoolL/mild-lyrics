"""Mild Connect's device picker: a drawn popover in the home page's look, not a system menu."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from drawing import home_icons as IC

INK = QColor(236, 234, 238)
PANEL = QColor(30, 25, 36)
RED = QColor(236, 112, 104)
W_ = QFont.Weight
SHADOW = 16          # logical px of drawn shadow around the panel
WIDTH = 340


def over_internet(v, cn) -> None:
    """The "Also over the internet" switch: it goes through our own server, asked about first."""
    if v.our_server:
        cn.set_cloud(not cn.store.cloud)
    elif v.agreed("server", lambda: cn.set_cloud(True)):
        cn.set_cloud(True)


@dataclass
class Row:
    kind: str                       # "device" | "action" | "switch" | "note" | "sep" | "button"
    label: str = ""
    sub: str = ""
    icon: str = ""
    act: Callable | None = None
    on: bool = True                 # enabled
    active: bool = False            # the device that plays
    checked: bool = False           # switch state
    danger: bool = False
    pill: str = ""                  # a small button at the right end ("Forget")
    pill_act: Callable | None = None
    rect: QRectF = field(default_factory=QRectF)
    pill_rect: QRectF = field(default_factory=QRectF)


def _a(alpha: float, c: QColor = INK) -> QColor:
    out = QColor(c)

    out.setAlphaF(max(0.0, min(1.0, alpha)))
    return out


def _shade(c: QColor, light: float, sat: float) -> QColor:
    h, _s, _l, _ = c.getHslF()

    return QColor.fromHslF(max(0.0, h), sat, light)


class ConnectPopup(QWidget):
    """One open at a time; rebuilt whenever Connect says its devices changed."""

    def __init__(self, view) -> None:
        super().__init__(view, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)

        self.v = view
        self.cn = view.connect

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.rows: list[Row] = []
        self.hot = -1
        self.hot_pill = -1
        self.title_sub = ""
        self._anchor = QPointF()
        self._fonts: dict = {}
        pal = getattr(view, "palette", None)
        base = pal[0] if pal else QColor(180, 50, 45)
        self.acc = _shade(base, 0.5, 0.55)
        self.light = _shade(base, 0.84, 0.6)

        self.cn.changed.connect(self._changed)

    # ------------------------------------------------------------ content
    def build(self) -> None:
        cn, v = self.cn, self.v
        rows: list[Row] = []
        self.title_sub = cn.said()

        if not cn.paired():
            rows.append(Row("note", "Play on your phone or another computer, and steer this one from them. "
                                    "Pair once with a code; it stays paired."))
            rows.append(Row("button", "Pair a phone or computer", icon="plus", act=v.connect_pair))
            rows.append(Row("action", "Enter a pairing code…", icon="key", act=v.connect_enter))
        else:
            if cn.on():
                busy = cn.active not in ("", cn.store.me)

                for dev in cn.device_list():
                    if dev["here"]:
                        icon, sub = "laptop", "This computer"
                        on = busy
                        act = lambda: cn.take_here() or v.toast("could not reach it")

                        if dev["active"]:
                            sub = "Playing here"
                        elif on:
                            sub += " · play here"
                    else:
                        icon = "phone" if dev["kind"] == "phone" else "laptop"
                        what = "Phone" if dev["kind"] == "phone" else "Computer"
                        on = dev["on"] and not dev["active"]
                        act = (lambda d=dev["d"]: v._connect_hand(d))

                        if dev["active"]:
                            sub = f"{what} · playing"
                        elif dev["on"]:
                            sub = f"{what} · play there"
                        else:
                            sub = f"{what} · not seen"

                    gone = not dev["here"] and not dev["on"]

                    rows.append(Row("device", dev["name"], sub, icon, act, on=on,
                                    active=dev["active"], pill="Forget" if gone else "",
                                    pill_act=(lambda d=dev["d"]: cn.forget_device(d)) if gone else None))

                others = len(cn.other_codes())

                if others:
                    # Heard, but under another code: paired elsewhere since, so neither sees the other.
                    rows.append(Row("note", "A device on this network uses another code. Pair it again to see it here."
                                    if others == 1 else f"{others} devices on this network use another code. "
                                                        "Pair them again to see them here."))

                rows.append(Row("sep"))
            else:
                rows.append(Row("button", "Connect", icon="radio",
                                act=lambda: (cn.start(), v.toast("Mild Connect: looking for your devices"))))

            rows.append(Row("action", "Pair another device…", icon="plus",
                            act=v.connect_pair))
            rows.append(Row("action", "Enter a pairing code…", icon="key", act=v.connect_enter))
            rows.append(Row("switch", "Also over the internet", "for devices on other networks",
                            icon="globe", act=lambda: over_internet(v, cn), checked=cn.store.cloud and v.our_server))
            rows.append(Row("action", "Rename this computer…", cn.store.name, icon="pen", act=v.connect_rename))
            rows.append(Row("sep"))
            if cn.on():
                rows.append(Row("action", "Disconnect", "keeps the key", icon="unplug",
                                act=lambda: (cn.stop(), v.toast("Mild Connect: disconnected"))))

            rows.append(Row("action", "Forget the key…", icon="trash", act=v.connect_forget, danger=True))

        self.rows = rows

        if self.hot >= len(rows) or (self.hot >= 0 and not self._can(self.hot)):
            self.hot = -1

        if self.hot_pill >= len(rows) or (self.hot_pill >= 0 and not rows[self.hot_pill].pill):
            self.hot_pill = -1

        self._layout()

    def _can(self, i: int) -> bool:
        r = self.rows[i]

        return r.kind in ("device", "action", "switch", "button") and r.on and r.act is not None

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
        y = m + 64.0                               # under the header

        for r in self.rows:
            if r.kind == "device":
                h = 56.0
            elif r.kind == "sep":
                h = 13.0
            elif r.kind == "note":
                fm = QFontMetricsF(self.font(13, W_.Medium))
                br = fm.boundingRect(QRectF(0, 0, w - 24, 400), int(Qt.TextFlag.TextWordWrap), r.label)
                h = br.height() + 16
            elif r.kind == "button":
                h = 52.0
            else:
                h = 46.0 if r.sub else 40.0

            r.rect = QRectF(x, y, w, h)

            if r.pill:
                pw = QFontMetricsF(self.font(12.5, W_.Bold)).horizontalAdvance(r.pill) + 28
                r.pill_rect = QRectF(r.rect.right() - 10 - pw, r.rect.center().y() - 14, pw, 28)

            y += h

        y += pad
        self.resize(WIDTH + 2 * m, int(y + m))
        self._place()

    def _place(self) -> None:
        """Above the point when there is no room below (the toolbar sits low), kept on its screen."""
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

    def _changed(self) -> None:
        if self.isVisible():
            self.build()
            self.update()

    def closeEvent(self, e) -> None:
        try:
            self.cn.changed.disconnect(self._changed)
        except TypeError:
            pass

        super().closeEvent(e)

    # ------------------------------------------------------------ input
    def _at(self, pos: QPointF) -> int:
        for i, r in enumerate(self.rows):
            if r.rect.contains(pos) and self._can(i):
                return i

        return -1

    def _at_pill(self, pos: QPointF) -> int:
        for i, r in enumerate(self.rows):
            if r.pill and r.pill_act is not None and r.pill_rect.contains(pos):
                return i

        return -1

    def mouseMoveEvent(self, e) -> None:
        j = self._at_pill(e.position())
        i = -1 if j >= 0 else self._at(e.position())

        if i != self.hot or j != self.hot_pill:
            self.hot, self.hot_pill = i, j

            self.setCursor(Qt.CursorShape.PointingHandCursor if i >= 0 or j >= 0 else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, e) -> None:
        if self.hot >= 0 or self.hot_pill >= 0:
            self.hot = self.hot_pill = -1

            self.update()

    def mouseReleaseEvent(self, e) -> None:
        if e.button() != Qt.MouseButton.LeftButton:
            return

        j = self._at_pill(e.position())

        if j >= 0:                                 # stays open: the row goes in place
            self.rows[j].pill_act()
            self.build()
            self.update()
            return

        i = self._at(e.position())

        if i >= 0:
            self._fire(i)

    def keyPressEvent(self, e) -> None:
        k = e.key()

        if k == Qt.Key.Key_Escape:
            self.close()
        elif k in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            step = -1 if k in (Qt.Key.Key_Up, Qt.Key.Key_Backtab) else 1
            can = [i for i in range(len(self.rows)) if self._can(i)]

            if can:
                if self.hot not in can:
                    self.hot = can[0] if step > 0 else can[-1]
                else:
                    self.hot = can[(can.index(self.hot) + step) % len(can)]

                self.update()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space) and self.hot >= 0:
            self._fire(self.hot)
        else:
            super().keyPressEvent(e)

    def _fire(self, i: int) -> None:
        r = self.rows[i]

        if r.kind == "switch":                     # stays open: the switch flips in place
            r.act()
            self.build()
            self.update()
            return

        act = r.act

        self.close()
        QTimer.singleShot(0, act)                  # dialogs open after the popup has gone

    # ------------------------------------------------------------ paint
    def paintEvent(self, _e) -> None:
        p = QPainter(self)

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        m = SHADOW
        panel = QRectF(m, m, self.width() - 2 * m, self.height() - 2 * m)

        p.setPen(Qt.PenStyle.NoPen)
        for k in range(m, 0, -2):                  # soft shadow, drawn: Wayland popups get none
            f = k / m

            p.setBrush(QColor(0, 0, 0, int(26 * (1 - f) ** 2)))
            p.drawRoundedRect(panel.adjusted(-k, -k + 4, k, k + 4), 14 + k, 14 + k)

        p.setBrush(PANEL)
        p.setPen(QPen(_a(0.10), 1))
        p.drawRoundedRect(panel.adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)

        # header
        badge = QRectF(panel.x() + 16, panel.y() + 16, 34, 34)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.acc)
        p.drawEllipse(badge)
        IC.draw(p, "devices", badge.adjusted(8, 8, -8, -8), QColor(255, 255, 255))

        tx = badge.right() + 12

        self._text(p, QRectF(tx, panel.y() + 14, panel.right() - tx - 14, 20), "Mild Connect", 15.5, W_.Bold, INK)
        self._text(p, QRectF(tx, panel.y() + 34, panel.right() - tx - 14, 18), self.title_sub, 12.5,
                   W_.Medium, _a(0.58))
        for i, r in enumerate(self.rows):
            self._row(p, r, i == self.hot)

        p.end()

    def _text(self, p: QPainter, r: QRectF, s: str, px: float, weight, colour: QColor,
              align=Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, wrap: bool = False) -> None:
        f = self.font(px, weight)

        p.setFont(f)
        p.setPen(colour)
        if not wrap:
            s = QFontMetricsF(f).elidedText(s, Qt.TextElideMode.ElideRight, r.width())

        flags = int(align) | (int(Qt.TextFlag.TextWordWrap) if wrap else 0)

        p.drawText(r, flags, s)

    def _row(self, p: QPainter, r: Row, hot: bool) -> None:
        box = r.rect

        if r.kind == "sep":
            p.setPen(QPen(_a(0.08), 1))

            y = box.center().y()

            p.drawLine(QPointF(box.x() + 10, y), QPointF(box.right() - 10, y))
            return

        if r.kind == "note":
            self._text(p, box.adjusted(12, 4, -12, -8), r.label, 13, W_.Medium, _a(0.7),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, wrap=True)
            return

        p.setPen(Qt.PenStyle.NoPen)
        if r.kind == "button":
            b = box.adjusted(8, 6, -8, -6)

            p.setBrush(_shade(self.acc, 0.42, 0.55) if hot else self.acc)
            p.drawRoundedRect(b, b.height() / 2, b.height() / 2)

            fm = QFontMetricsF(self.font(14.5, W_.Bold))
            tw = 18 + 8 + fm.horizontalAdvance(r.label)
            x0 = b.center().x() - tw / 2

            IC.draw(p, r.icon if r.icon in IC.SVG else "plus", QRectF(x0, b.center().y() - 9, 18, 18),
                    QColor(255, 255, 255))
            self._text(p, QRectF(x0 + 26, b.y(), tw, b.height()), r.label, 14.5, W_.Bold, QColor(255, 255, 255))
            return

        if hot:
            p.setBrush(_a(0.08))
            p.drawRoundedRect(box, 10, 10)
        elif r.active:
            p.setBrush(_a(0.12, self.acc))
            p.drawRoundedRect(box, 10, 10)

        dim = 1.0 if (r.on or r.active) else 0.42

        if r.kind == "device":
            tile = QRectF(box.x() + 8, box.center().y() - 19, 38, 38)

            p.setBrush(self.acc if r.active else _a(0.08))
            p.drawRoundedRect(tile, 10, 10)
            IC.draw(p, r.icon, tile.adjusted(10, 10, -10, -10),
                    QColor(255, 255, 255) if r.active else _a(0.85 * dim))

            tx = tile.right() + 12
            right = box.right() - (40 if r.active else (r.pill_rect.width() + 22) if r.pill else 12)
            name_c = self.light if r.active else _a(dim)

            self._text(p, QRectF(tx, box.y() + 9, right - tx, 20), r.label, 14.5, W_.Bold, name_c)
            self._text(p, QRectF(tx, box.y() + 29, right - tx, 18), r.sub, 12.5, W_.Medium,
                       _a(0.75, self.light) if r.active else _a(0.55 * dim))
            if r.active:
                self._bars(p, QRectF(box.right() - 30, box.center().y() - 8, 16, 16))
            elif r.pill:
                b = r.pill_rect

                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_a(0.18 if self.hot_pill >= 0 and self.rows[self.hot_pill] is r else 0.10))
                p.drawRoundedRect(b, b.height() / 2, b.height() / 2)
                self._text(p, b, r.pill, 12.5, W_.Bold, _a(0.9), Qt.AlignmentFlag.AlignCenter)

            return

        ink = RED if r.danger else _a(0.9 * dim)

        IC.draw(p, r.icon, QRectF(box.x() + 18, box.center().y() - 9, 18, 18), _a(0.8, ink) if not r.danger else ink)

        tx = box.x() + 50
        right = box.right() - (58 if r.kind == "switch" else 12)

        if r.sub:
            self._text(p, QRectF(tx, box.y() + 5, right - tx, 20), r.label, 14, W_.DemiBold, ink)
            self._text(p, QRectF(tx, box.y() + 24, right - tx, 17), r.sub, 12, W_.Medium, _a(0.5))
        else:
            self._text(p, QRectF(tx, box.y(), right - tx, box.height()), r.label, 14, W_.DemiBold, ink)

        if r.kind == "switch":
            t = QRectF(box.right() - 50, box.center().y() - 11, 38, 22)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self.acc if r.checked else _a(0.18))
            p.drawRoundedRect(t, 11, 11)

            k = QRectF(t.right() - 20 if r.checked else t.x() + 2, t.y() + 2, 18, 18)

            p.setBrush(QColor(255, 255, 255))
            p.drawEllipse(k)

    def _bars(self, p: QPainter, r: QRectF) -> None:
        """Three still equaliser bars: the device that plays."""
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.light)

        w = r.width() / 5

        for j, f in enumerate((0.55, 1.0, 0.75)):
            h = r.height() * f
            path = QPainterPath()

            path.addRoundedRect(QRectF(r.x() + j * 2 * w, r.bottom() - h, w, h), w / 2, w / 2)
            p.drawPath(path)


_open: list[ConnectPopup] = []


def show(view, gpos) -> ConnectPopup:
    """Open the picker at a global point, in place of any still open."""
    for old in _open:
        try:
            if old.isVisible():
                old.close()
        except RuntimeError:                   # closed before: it deleted itself
            pass

    _open.clear()

    pop = ConnectPopup(view)

    _open.append(pop)
    pop.open_at(gpos)
    return pop
