"""Desktop lyrics: the sung line and the next one over the desktop, in the lyrics window's colours.
Dragged by its words; clicks pass through everywhere else. Notes: docs/notes/mild-lyrics/desktop_strip.md."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile
import time

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPixmap, QRegion)
from PyQt6.QtWidgets import QApplication, QMenu, QWidget

TITLE = "Mild Lyrics desktop lyrics"
SIZES = {"small": 0.8, "medium": 1.0, "large": 1.3}
PLACES = ["bottom", "top"]
LEAD_PX, NEXT_PX = 30.0, 19.0       # the two lines' pixel sizes at "medium"
WIDE = 0.7                          # of the screen's width: the most a line may take
EDGE = 0.06                         # of the screen's height, kept clear of its edge
HZ = 60.0                           # the rate when the lyrics window has none to give
MOVE_S = 0.32                       # a line change: the sung line leaves, the next one grows into its place
UNSUNG_A, NEXT_A = 0.5, 0.42        # the unsung pens, as the lyrics window's base colour at this opacity
_seq = 0
_ear = None                         # {"bus", "cls", "name", path: object} for KWin; False once it failed


def line_of(ln: dict) -> tuple[str, list]:
    """A line as (text, [(start, end, chars before, chars through)]) from its syllables; no syllables, no list."""
    syls = ln.get("syls") or []
    if not syls:
        return (ln.get("text") or "").strip(), []
    text, marks = "", []
    for i, (s, e, word, part) in enumerate(syls):
        a = len(text)
        text += word
        marks.append((s, e, a, len(text)))
        if not part and i < len(syls) - 1:
            text += " "
    return text, marks


def leads_of(lines: list) -> list:
    """The lead lines: ad-libs, credits and instrumental dots left out."""
    return [ln for ln in lines or [] if not ln.get("background") and not ln.get("credits")
            and not ln.get("dots") and (ln.get("text") or "").strip() and ln.get("start") is not None]


def after(lines: list, ln: dict | None) -> dict | None:
    """The lead line after `ln`."""
    leads = leads_of(lines)
    for i, x in enumerate(leads[:-1]):
        if x is ln:
            return leads[i + 1]
    return None


def state(lines: list, pos: float):
    """(sung lead line, next lead line) at `pos`, or None with no lyric: ad-libs and credits left out."""
    leads = leads_of(lines)
    if not leads:
        return None
    k = 0
    for i, ln in enumerate(leads):
        if ln["start"] <= pos:
            k = i
        else:
            break
    return leads[k], (leads[k + 1] if k + 1 < len(leads) else None)


def filled(marks: list, pos: float, fm: QFontMetricsF, text: str) -> float:
    """Px of `text` sung at `pos`: whole syllables done, and the share of the one being sung."""
    x = 0.0
    for s, e, a, b in marks:
        if pos >= e:
            x = fm.horizontalAdvance(text[:b])
        elif pos > s:
            x0 = fm.horizontalAdvance(text[:a])
            x = x0 + (fm.horizontalAdvance(text[:b]) - x0) * (pos - s) / max(0.01, e - s)
            break
        else:
            break
    return x


def ease(a: float) -> float:
    a = max(0.0, min(1.0, a))
    return 1 - (1 - a) ** 3


def parse_xy(xy) -> tuple[float, float] | None:
    """'0.5000,0.8800' (the strip's centre as shares of the screen) or None."""
    try:
        fx, fy = (float(v) for v in str(xy or "").split(","))
    except ValueError:
        return None
    return (fx, fy) if 0 <= fx <= 1 and 0 <= fy <= 1 else None


def ear(cb, path: str = "/strip"):
    """Our own object at `path` on a private session-bus connection, for KWin's script to call when a
    window of ours has been moved by hand (Wayland tells a window nothing of where it is). Its bus name, or None."""
    global _ear
    if _ear is None:
        try:
            import dbus
            import dbus.service
            from dbus.mainloop.glib import DBusGMainLoop
            bus = dbus.SessionBus(private=True, mainloop=DBusGMainLoop())

            class Ear(dbus.service.Object):
                cb = None

                @dbus.service.method("org.mildlyrics.Strip")
                def Moved(self, x, y, w, h):                # noqa: N802
                    if self.cb is not None:
                        self.cb(float(x), float(y), float(w), float(h))

            _ear = {"bus": bus, "cls": Ear, "name": str(bus.get_unique_name())}
        except Exception:                                   # noqa: BLE001
            _ear = False
    if not _ear:
        return None
    if path not in _ear:
        try:
            _ear[path] = _ear["cls"](_ear["bus"], path)
        except Exception:                                   # noqa: BLE001
            return None
    _ear[path].cb = cb
    return _ear["name"]


def kwin_place(title: str, x: int, y: int, w: int, h: int, told: str | None = None,
               old: str | None = None, path: str = "/strip", strip: bool = True,
               early: bool = False) -> str | None:
    """Wayland gives a window no say in where it is: KWin is asked, by script, to put ours there (and,
    with `strip`, keep it above, off the taskbar and the switcher); with `told`, to call that bus name's
    `path` back when it is moved or sized; a 0 width only listens. With `early`, a window of that title
    still to come is placed as KWin adds it (load before show: no jump). `old` is unloaded first.
    The script's name, or None."""
    global _seq
    try:
        import dbus
    except ImportError:
        return None
    js = """
var told = %s;
function place(c) {
    if (String(c.caption || "") !== %s) return;
    if (%s) { c.keepAbove = true; c.skipTaskbar = true; c.skipSwitcher = true; c.skipPager = true; c.onAllDesktops = true; }
    if (%d > 0) c.frameGeometry = {x: %d, y: %d, width: %d, height: %d};
    if (told) {
        var said = function () {
            var g = c.frameGeometry;
            callDBus(told, %s, "org.mildlyrics.Strip", "Moved", g.x, g.y, g.width, g.height);
        };
        if (c.interactiveMoveResizeFinished) c.interactiveMoveResizeFinished.connect(said);
        else if (c.clientFinishUserMovedResized) c.clientFinishUserMovedResized.connect(said);
    }
}
var list = (workspace.windowList ? workspace.windowList() : workspace.clientList());
for (var i = 0; i < list.length; i++) place(list[i]);
if (%s) (workspace.windowAdded || workspace.clientAdded).connect(place);
""" % (json.dumps(told or ""), json.dumps(title), "true" if strip else "false", w, x, y, w, h, json.dumps(path),
       "true" if early else "false")
    try:
        iface = dbus.Interface(dbus.SessionBus().get_object("org.kde.KWin", "/Scripting"),
                               "org.kde.kwin.Scripting")
        if old:
            try:
                iface.unloadScript(old)
            except Exception:                               # noqa: BLE001
                pass
        kind = path.strip("/") or "strip"
        file = pathlib.Path(tempfile.gettempdir()) / f"mild-{kind}-{os.getpid()}.js"
        file.write_text(js, encoding="utf-8")
        _seq += 1
        name = f"mild-{kind}-{os.getpid()}-{_seq}"
        iface.loadScript(str(file), name, signature="ss")
        iface.start()
        return name
    except Exception:                                       # noqa: BLE001
        return None


def kwin_unload(name: str | None) -> None:
    if not name:
        return
    try:
        import dbus
        dbus.Interface(dbus.SessionBus().get_object("org.kde.KWin", "/Scripting"),
                       "org.kde.kwin.Scripting").unloadScript(name)
    except Exception:                                       # noqa: BLE001
        pass


def wayland() -> bool:
    return QApplication.platformName().startswith("wayland")


def draw_ink(text: str, px: float, f: QFont, colour: QColor, kind: str, width: float, dpr: float):
    """A generator: yields between strokes (each up to ~15 ms), returns (image, text width, px used, pad,
    metrics, shown text). Unsung has a soft dark edge to read on any wallpaper, sung its own glow."""
    fm = QFontMetricsF(f)
    tw = fm.horizontalAdvance(text)
    if tw > width > 0:                                  # a long line: smaller, then cut short
        px = max(px * 0.6, px * width / tw)
        f = QFont(f)
        f.setPixelSize(max(6, round(px)))
        fm = QFontMetricsF(f)
        text = fm.elidedText(text, Qt.TextElideMode.ElideRight, width)
        tw = fm.horizontalAdvance(text)
    pad = px * 0.4
    pm = QImage(int((tw + 2 * pad) * dpr) + 1, int((fm.height() + 2 * pad) * dpr) + 1,
                QImage.Format.Format_ARGB32_Premultiplied)
    pm.setDevicePixelRatio(dpr)
    pm.fill(0)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)           # overlapping strokes in a glyph stay filled
    path.addText(QPointF(pad, pad + fm.ascent()), f, text)
    path = path.simplified()

    if kind == "base":
        c, layers = QColor(0, 0, 0), ((px * 0.30, 22), (px * 0.18, 40), (px * 0.08, 70))
        p.translate(0, px * 0.03)
    else:
        c, layers = colour, ((px * 0.34, 14), (px * 0.18, 26))
    for wide, alpha in layers:
        yield
        p.strokePath(path, QPen(QColor(c.red(), c.green(), c.blue(), alpha), wide,
                                Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.resetTransform()
    p.fillPath(path, colour)
    p.end()
    return pm, tw, px, pad, fm, text


def finish(gen):
    """Run a draw_ink generator to its end; its result."""
    try:
        while True:
            next(gen)
    except StopIteration as done:
        return done.value


class Strip(QWidget):
    """`view` is the lyrics window: its lines, its lyric time, its lyric font and colours."""

    def __init__(self, view) -> None:
        super().__init__(None, self._flags(False))
        self.v = view
        self.setWindowTitle(TITLE)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.size_name, self.at, self.xy, self.lock = "medium", "bottom", "", False
        self._inks: dict = {}               # (text, px, colour, kind, width) -> its picture
        self._ahead: dict = {}              # same keys -> a line still to come, built a stroke a frame
        self._buf: QPixmap | None = None    # the sung picture with its soft edge, made again each frame
        self._lead = self._next = None      # the lines on show
        self._was = None                    # (old lead, old next, when it changed) while a change plays
        self._paused_on = None              # the line a paused, settled strip last drew: not drawn again
        self._extent = QRectF()             # what the last paint covered: the part that takes the mouse
        self._masked = QRect()
        self._band = QRectF()               # the song's widest line, centred: the mask and plate, fixed per song
        self._band_for = None               # (lines, scale, width, font) it was measured for
        self._hot = False                   # the pointer is over the words: the plate shows
        self._grab: QPointF | None = None   # a drag done by hand where the system cannot move windows
        self._by_hand = False               # a drag is on: where the window lands is remembered
        self._script = None                 # KWin's script for this window, unloaded on the next placing
        self.timer = QTimer(self, interval=int(1000 / HZ), timeout=self.tick)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._settle = QTimer(self, singleShot=True, interval=400, timeout=self._landed)

    @staticmethod
    def _flags(lock: bool):
        T = Qt.WindowType
        f = T.Window | T.FramelessWindowHint | T.WindowStaysOnTopHint | T.Tool | T.WindowDoesNotAcceptFocus
        return f | T.WindowTransparentForInput if lock else f

    # ------------------------------------------------------------ where
    def scale(self) -> float:
        return SIZES.get(self.size_name, 1.0)

    def face(self, px: float) -> QFont:
        f = self.v.face_font(px, QFont.Weight.Black)
        f.setPixelSize(max(6, round(px)))                   # face_font is in points
        return f

    def rows(self) -> tuple[float, float, float, float]:
        """(pad, lead top, next top, height): laid out from the font's own heights."""
        k = self.scale()
        hl = QFontMetricsF(self.face(LEAD_PX * k)).height()
        hn = QFontMetricsF(self.face(NEXT_PX * k)).height()
        pad = LEAD_PX * k * 0.5
        top2 = pad + hl + LEAD_PX * k * 0.08
        return pad, pad, top2, top2 + hn + pad

    def screen_of(self):
        return self.v.screen() or QGuiApplication.primaryScreen()

    def box(self) -> tuple[int, int, int, int]:
        """x, y, w, h: where it was dragged to, else its place on the lyrics window's screen."""
        g = self.screen_of().availableGeometry()
        w, h = int(g.width() * WIDE), int(self.rows()[3])
        got = parse_xy(self.xy)
        if got is not None:
            cx, cy = g.x() + got[0] * g.width(), g.y() + got[1] * g.height()
            x, y = int(cx - w / 2), int(cy - h / 2)
        else:
            x = g.x() + (g.width() - w) // 2
            y = g.y() + int(g.height() * EDGE) if self.at == "top" else g.bottom() - int(g.height() * EDGE) - h
        x = max(g.x() - w // 2, min(x, g.right() - w // 2))     # half on screen at least
        y = max(g.y(), min(y, g.bottom() - h))
        return x, y, w, h

    def place(self) -> None:
        self._by_hand = False
        x, y, w, h = self.box()
        self.setGeometry(x, y, w, h)
        if wayland():
            QTimer.singleShot(300, self._kwin)

    def _kwin(self) -> None:
        if self.isVisible():
            self._script = kwin_place(TITLE, *self.box(), told=ear(self.moved), old=self._script)

    def apply(self, on: bool, size: str, at: str, xy: str = "", lock: bool = False) -> None:
        sized = size != self.size_name
        moved = sized or (at, xy) != (self.at, self.xy)
        locked = bool(lock) != self.lock
        self.size_name, self.at, self.xy, self.lock = size, at, xy or "", bool(lock)
        if sized:
            self._inks.clear()
            self._ahead.clear()
        if locked:
            shown = self.isVisible()
            self.setWindowFlags(self._flags(self.lock))      # hides it; a new surface
            self._hot = False
            self._masked = QRect()
            if shown and on:
                moved = True
        if on and (moved or not self.isVisible()):
            self.place()
            self.show()
            self.timer.start()
        elif not on:
            self.timer.stop()
            self.hide()
            kwin_unload(self._script)
            self._script = None

    # ------------------------------------------------------------ dragged
    def remember(self, x: float, y: float, w: float, h: float) -> None:
        """Keep where the strip was dragged to, as its centre's share of the screen it is on."""
        cx, cy = x + w / 2, y + h / 2
        scr = QGuiApplication.screenAt(QPointF(cx, cy).toPoint()) or self.screen_of()
        g = scr.availableGeometry()
        fx = min(1.0, max(0.0, (cx - g.x()) / max(1, g.width())))
        fy = min(1.0, max(0.0, (cy - g.y()) / max(1, g.height())))
        self.xy = f"{fx:.4f},{fy:.4f}"
        self.v.home_strip_xy = self.xy                      # autosave writes it

    def moved(self, x: float, y: float, w: float, h: float) -> None:
        """KWin's word that a hand move ended (Wayland)."""
        self.remember(x, y, w, h)

    def moveEvent(self, ev) -> None:                        # noqa: N802
        if self._by_hand and not wayland():
            self._settle.start()
        super().moveEvent(ev)

    def _landed(self) -> None:
        g = self.frameGeometry()
        self.remember(g.x(), g.y(), g.width(), g.height())

    def mousePressEvent(self, ev) -> None:                  # noqa: N802
        if ev.button() == Qt.MouseButton.RightButton:
            self._menu(ev.globalPosition().toPoint())
            return
        if ev.button() != Qt.MouseButton.LeftButton:
            return
        self._by_hand = True
        win = self.windowHandle()
        if win is None or not win.startSystemMove():
            self._grab = ev.globalPosition() - QPointF(self.pos())

    def mouseMoveEvent(self, ev) -> None:                   # noqa: N802
        if self._grab is not None:
            self.move((ev.globalPosition() - self._grab).toPoint())
        hot = self._extent.contains(ev.position())
        if hot != self._hot:
            self._hot = hot
            self.update()

    def mouseReleaseEvent(self, _ev) -> None:               # noqa: N802
        if self._grab is not None:
            self._grab = None
            self._landed()

    def enterEvent(self, _ev) -> None:                      # noqa: N802
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self._hot = True
        self.update()

    def leaveEvent(self, _ev) -> None:                      # noqa: N802
        self._hot = False
        self.update()

    def _menu(self, at) -> None:
        v, m = self.v, QMenu(self)
        m.addAction("Click through").triggered.connect(lambda: v.menu_set("home_strip_lock", True))
        for place in PLACES:
            m.addAction(f"Back to the {place}").triggered.connect(
                lambda _c=False, place=place: (v.menu_set("home_strip_xy", ""), v.menu_set("home_strip_at", place)))
        sizes = m.addMenu("Size")
        for name in SIZES:
            a = sizes.addAction(name.capitalize())
            a.setCheckable(True)
            a.setChecked(name == self.size_name)
            a.triggered.connect(lambda _c=False, name=name: v.menu_set("home_strip_size", name))
        m.addSeparator()
        m.addAction("Hide desktop lyrics").triggered.connect(lambda: v.menu_set("home_strip", False))
        m.popup(at)

    def _fit_mask(self) -> None:
        """Only the words take the mouse; everywhere else clicks reach what is under the strip.
        Windows hit-tests a translucent window by its pixels already, and its masks clip the drawing."""
        if self.lock or sys.platform.startswith("win") or self._extent.isEmpty():
            return
        r = self._extent.toAlignedRect()
        r = QRect(r.x(), 0, r.width(), self.height())         # the whole height: a line moving up stays inside
        if r != self._masked:
            self._masked = r
            self.setMask(QRegion(r))

    def band(self) -> QRectF:
        """The widest lead line of the song, centred, the window's full height: the mask and the
        plate keep this one width for the whole song instead of following each line."""
        W, k, lines = float(self.width()), self.scale(), self.v.lines
        f = self.face(LEAD_PX * k)
        key = (lines, k, W, f.key())
        got = self._band_for
        if got is not None and got[0] is lines and got[1:] == key[1:]:
            return self._band
        fm, room = QFontMetricsF(f), W - LEAD_PX * k * 1.2   # a wider line is drawn smaller, to this
        tw = max((min(room, fm.horizontalAdvance(line_of(ln)[0])) for ln in leads_of(lines)), default=0.0)
        w = min(W, tw + LEAD_PX * k * 1.2)
        self._band_for, self._band = key, QRectF((W - w) / 2, 0, w, float(self.height()))
        return self._band

    # ------------------------------------------------------------ what
    def lyric_pos(self) -> float:
        v = self.v
        ed = v.editor_position()
        clock = ed - v.track_offset() if ed is not None else v.clock.position()   # as LyricsView.position
        return clock - v.track_offset()

    def covered(self) -> bool:
        """The lyrics window is fullscreen and showing: the same words twice."""
        return self.v.isFullScreen() and self.v.isVisible()

    def hz(self) -> float:
        """The lyrics window's frame rate: the panel's, under its FPS cap and power saving."""
        try:
            return max(1.0, float(self.v.eff_hz))
        except (AttributeError, TypeError, ValueError):
            return HZ

    def tick(self) -> None:
        ms = max(1, int(1000 / self.hz()))      # a little faster than the panel: frame callbacks pick the paints
        if self.timer.interval() != ms:
            self.timer.setInterval(ms)
        st = None if self.covered() else state(self.v.lines, self.lyric_pos())
        lead, nxt = st if st is not None else (None, None)
        if lead is not self._lead:
            self._was = (self._lead, self._next, time.monotonic())
            self._lead, self._next, self._paused_on = lead, nxt, None
            k = self.scale()                                # the next change's pictures, made now
            self.ahead(nxt, LEAD_PX * k, ("base", "sung"))
            self.ahead(after(self.v.lines, nxt), NEXT_PX * k, ("base",))
        self._next = nxt
        moving = self._was is not None and time.monotonic() - self._was[2] < MOVE_S
        if not moving:
            self.step()
        if not moving and self._was is not None:
            self._was = None
            self.update()                                   # the last frame of the change
            return
        playing = self.v.clock.status == "Playing"
        if not moving and not playing:
            if self._paused_on is lead and not self._hot:
                return                                      # paused, settled: nothing moves
            self._paused_on = lead
        self.update()

    def ink(self, text: str, px: float, colour: QColor, kind: str, width: float):
        """(picture, text width, px used, pad, metrics, shown text), kept; one begun `ahead` is finished."""
        key = (text, round(px, 1), colour.rgba(), kind, int(width))
        got = self._inks.get(key)
        if got is not None:
            return got
        gen = self._ahead.pop(key, None) or draw_ink(text, px, self.face(px), colour, kind, width,
                                                     self.devicePixelRatioF())
        return self._keep(key, finish(gen))

    def _keep(self, key, built):
        img, *rest = built
        while len(self._inks) >= 24:
            self._inks.pop(next(iter(self._inks)))          # oldest first: the ones built ahead stay
        got = self._inks[key] = (QPixmap.fromImage(img), *rest)
        return got

    def ahead(self, ln: dict | None, px: float, kinds: tuple) -> None:
        """Begin `ln`'s pictures at `px`, built a stroke per frame by `step`: made all at once at a line
        change, three pictures' halos took ~100 ms. (A thread cannot help: PyQt holds the GIL in them.)"""
        if ln is None:
            return
        text = line_of(ln)[0]
        width = self.width() - LEAD_PX * self.scale() * 1.2
        sung_c, base_c = self._colours(ln)
        for kind in kinds:
            c = sung_c if kind == "sung" else base_c
            key = (text, round(px, 1), c.rgba(), kind, int(width))
            if key not in self._inks and key not in self._ahead:
                self._ahead[key] = draw_ink(text, px, self.face(px), QColor(c), kind, width,
                                            self.devicePixelRatioF())

    def step(self) -> None:
        """One stroke of the oldest picture begun ahead."""
        if not self._ahead:
            return
        key = next(iter(self._ahead))
        try:
            next(self._ahead[key])
        except StopIteration as done:
            del self._ahead[key]
            self._keep(key, done.value)

    def _soft(self, lit: QPixmap, edge: float, feather: float) -> QPixmap:
        """`lit` faded out across `feather` px around `edge`: the fill's moving front, as the window's."""
        if self._buf is None or self._buf.size() != lit.size():
            self._buf = QPixmap(lit.size())
        buf = self._buf
        buf.setDevicePixelRatio(lit.devicePixelRatio())
        buf.fill(Qt.GlobalColor.transparent)
        q = QPainter(buf)
        q.drawPixmap(0, 0, lit)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        g = QLinearGradient(edge - feather / 2, 0, edge + feather / 2, 0)
        g.setColorAt(0, QColor(0, 0, 0, 255))
        g.setColorAt(1, QColor(0, 0, 0, 0))
        dpr = lit.devicePixelRatio()
        q.fillRect(QRectF(0, 0, lit.width() / dpr, lit.height() / dpr), g)
        q.end()
        return buf

    def _colours(self, ln: dict) -> tuple[QColor, QColor]:
        """(sung, unsung) for `ln`, as the lyrics window paints it: its fill colour, its base pen."""
        v = self.v
        try:
            return QColor(v.sung_colour(ln)), QColor(v.base_colour(ln))
        except Exception:                                   # noqa: BLE001
            return QColor(255, 255, 255), QColor(234, 234, 234)

    def _line(self, p, ln: dict, top: float, size: float, pos: float | None, opacity: float,
              grow: float = 1.0) -> QRectF:
        """One line centred at `top`; `pos` None draws it unsung, a number fills it to there.
        `grow` scales it about its centre. The rect it covers."""
        W, k = float(self.width()), self.scale()
        sung_c, base_c = self._colours(ln)
        text, marks = line_of(ln)
        width = W - LEAD_PX * k * 1.2
        base, tw, px, pad, fm, shown = self.ink(text, size, base_c, "base", width)
        x = (W - tw) / 2 - pad
        y = top - pad
        r = QRectF(x + pad * 0.5, top - pad * 0.35, tw + pad, fm.height() + pad * 0.7)
        if opacity <= 0.003:
            return r
        p.save()
        if grow != 1.0:
            c = QPointF(W / 2, top + fm.height() / 2)
            p.translate(c)
            p.scale(grow, grow)
            p.translate(-c)
        p.setOpacity(opacity * (UNSUNG_A if pos is not None else NEXT_A))
        p.drawPixmap(QPointF(x, y), base)
        if pos is not None:
            lit = self.ink(text, size, sung_c, "sung", width)[0]
            if shown != text:                               # cut short: the fill runs by time, not letters
                end = ln.get("end") or (marks[-1][1] if marks else ln["start"])
                sung = tw * max(0.0, min(1.0, (pos - ln["start"]) / max(0.01, end - ln["start"])))
                a = 1.0
            elif marks:
                sung, a = filled(marks, pos, fm, text), 1.0
            else:                                           # a line-synced line lights whole, quickly
                sung, a = tw, max(0.0, min(1.0, (pos - ln["start"]) / 0.25))
            if sung > 0 and a > 0:
                p.setOpacity(opacity * a)
                feather = px * 0.9
                if sung >= tw and (not marks or pos >= marks[-1][1]):
                    p.drawPixmap(QPointF(x, y), lit)
                else:
                    p.drawPixmap(QPointF(x, y), self._soft(lit, pad + sung + feather / 2, feather))
        p.restore()
        return r

    def paintEvent(self, _ev) -> None:                      # noqa: N802
        p = QPainter(self)
        try:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            k = self.scale()
            _pad, top1, top2, _h = self.rows()
            pos = self.lyric_pos()
            lead, nxt = self._lead, self._next
            if self.covered():
                lead = nxt = None
            a = 1.0 if self._was is None else ease((time.monotonic() - self._was[2]) / MOVE_S)
            old = self._was[0] if self._was is not None else None
            parts: list = []
            if self._hot or self._grab is not None:
                parts.append(None)                          # the plate goes under, drawn once the rect is known
            ext = QRectF()
            if old is not None and a < 1 and old is not lead:
                lift = (top2 - top1) * 0.9 * a
                ext = ext.united(self._line(p, old, top1 - lift, LEAD_PX * k, pos, 1 - a))
            if lead is not None:
                came = old is not None and self._was[1] is lead
                if a < 1 and came:                          # the next line grows into the sung place
                    shrink = NEXT_PX / LEAD_PX
                    ext = ext.united(self._line(p, lead, top1 + (top2 - top1) * (1 - a), LEAD_PX * k, pos,
                                                1.0, shrink + (1 - shrink) * a))
                else:
                    ext = ext.united(self._line(p, lead, top1, LEAD_PX * k, pos, a if old is None or not came
                                                else 1.0))
            if nxt is not None:
                drop = (top2 - top1) * 0.5 * (1 - a)
                ext = ext.united(self._line(p, nxt, top2 + drop, NEXT_PX * k, None, a))
            if parts and not ext.isEmpty():
                p.save()
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOver)
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                b = self.band().united(QRectF(ext.x(), 0, ext.width(), self.height()))
                plate = b.adjusted(LEAD_PX * k * 0.1, 2, -LEAD_PX * k * 0.1, -2)
                p.setPen(QPen(QColor(255, 255, 255, 28), 1))
                p.setBrush(QColor(12, 12, 16, 120))
                p.drawRoundedRect(plate, LEAD_PX * k * 0.4, LEAD_PX * k * 0.4)
                p.restore()
            grown = QRectF() if ext.isEmpty() else self.band().united(
                QRectF(ext.x() - LEAD_PX * k * 0.4, 0, ext.width() + LEAD_PX * k * 0.8, self.height()))
            if grown != self._extent:
                self._extent = grown
                QTimer.singleShot(0, self._fit_mask)
        finally:
            p.end()
