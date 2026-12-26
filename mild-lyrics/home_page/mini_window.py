"""The mini player's own window."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING

from PyQt6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PyQt6.QtGui import QGuiApplication, QPainter
from PyQt6.QtWidgets import QWidget

from popups import desktop_strip as DS
from .common import hit_key

if TYPE_CHECKING:
    from .home import Home

SETTLES = 1.0           # s after the last movement that every frame is still drawn
STILL_EVERY = 0.1       # s between pictures of a stopped song: a cover or a title may still come in


class MiniWindow(QWidget):
    """The mini player's own window: drag anywhere to move it, the corner to size it."""

    TITLE = "Mild Lyrics mini player"

    def __init__(self, home: Home) -> None:
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)

        self.home = home

        self.setWindowTitle(self.TITLE)
        self.setMouseTracking(True)
        self.setMinimumSize(300, 150)
        self.resize(int(400 * home.u), int(250 * home.u))

        self.pressed = None
        self._press_at = QPointF()
        self._moved_at = time.monotonic()   # when something in it last moved, and when it was last drawn
        self._drawn_at = 0.0
        self._script = None                 # KWin's placing script (Wayland), unloaded on the next one
        self._settle = QTimer(self, singleShot=True, interval=400, timeout=self._landed)
        self._placed = False                # the saved spot put back once the window is on its screen
        box = self.saved_box()

        if box is not None:
            x, y, w, h = box

            self.resize(w, h)
            if x is not None:
                self.move(x, y)

        self.timer = QTimer(self)
        hz = self.screen().refreshRate() if self.screen() is not None else 60.0

        self.timer.setInterval(max(4, int(1000 / max(30.0, hz))))
        self.timer.timeout.connect(self.tick)
        self.timer.start()

    def tick(self) -> None:
        """Every frame while the song plays or the column glides, else STILL_EVERY, and an
        animated cover by itself as its frames come."""
        now, home = time.monotonic(), self.home

        if home.v.shown_playing() or home.mini_browsing() or abs(home.mini_goal - home.mini_y) > 0.5:
            self._moved_at = now

        if now - self._moved_at < SETTLES or now - self._drawn_at >= STILL_EVERY:
            self.update()
        elif home.mini_cover_due():
            self.update(home.mini_art.toAlignedRect())

    # ------------------------------------------------------------ where
    def stored_box(self):
        """(x, y, w, h) as written, x and y None when only a size is known; or None."""
        try:
            x, y, w, h = (str(n).strip() for n in str(self.home.v.home_mini_box or "").split(","))
            w, h = max(300, int(float(w))), max(150, int(float(h)))

            if not x or not y:
                return None, None, w, h

            return int(float(x)), int(float(y)), w, h
        except (TypeError, ValueError):
            return None

    def saved_box(self):
        """stored_box, x and y None when that spot is on no screen now."""
        box = self.stored_box()

        if box is None or box[0] is None:
            return box

        x, y, w, h = box

        if QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2)) is None:
            return None, None, w, h

        return box

    def remember(self, x, y, w: float, h: float) -> None:
        """x and y None: a size alone (",,w,h"), for Wayland without KWin's reports."""
        at = "," if x is None or y is None else f"{int(x)},{int(y)}"
        self.home.v.home_mini_box = f"{at},{int(w)},{int(h)}"      # autosave writes it

    def moved(self, x: float, y: float, w: float, h: float) -> None:
        """KWin's word that a hand move or resize ended (Wayland)."""
        self.remember(x, y, w, h)

    def _landed(self) -> None:
        if self.isMinimized():
            return

        if DS.wayland():                    # no position of its own here: keep the stored one, new size
            box = self.stored_box()
            x, y = (box[0], box[1]) if box is not None else (None, None)

            self.remember(x, y, self.width(), self.height())
            return

        g = self.geometry()

        self.remember(g.x(), g.y(), g.width(), g.height())

    def _put_back(self) -> None:
        """Once shown: the saved box again, where the system placed it elsewhere (another
        screen's scale applied to it on Windows, a window manager's own placement)."""
        self._placed = True
        box = self.saved_box()

        if box is None or box[0] is None or not self.isVisible():
            return

        if self.geometry() != QRect(*box):
            self.setGeometry(*box)

        self._settle.stop()                 # the system's spot is not a hand move

    def _kwin(self) -> None:
        """KWin puts it back where it was as the surface appears (a 0 size: listen for hand moves only)."""
        box = self.saved_box()
        box = box if box is not None and box[0] is not None else (0, 0, 0, 0)
        self._script = DS.kwin_place(self.TITLE, *box, told=DS.ear(self.moved, "/mini"),
                                     old=self._script, path="/mini", strip=False, early=True)

    def moveEvent(self, ev) -> None:                         # noqa: N802
        if self.isVisible() and self._placed:
            self._settle.start()

        super().moveEvent(ev)

    def resizeEvent(self, ev) -> None:                       # noqa: N802
        if self.isVisible() and self._placed:
            self._settle.start()

        super().resizeEvent(ev)

    def showEvent(self, ev) -> None:                         # noqa: N802
        # Sent before the surface maps: KWin's script is in place for the window it adds, no jump.
        if DS.wayland() and not ev.spontaneous():
            self._kwin()

            self._placed = True
        elif not self._placed:
            QTimer.singleShot(250, self._put_back)

        self.timer.start()
        super().showEvent(ev)

    def hideEvent(self, ev) -> None:                         # noqa: N802
        self.timer.stop()                   # hidden in the tray: no refresh-rate wakeups
        if self._settle.isActive():         # a move just before the hide is kept
            self._settle.stop()
            self._landed()

        super().hideEvent(ev)

    def paintEvent(self, ev) -> None:                        # noqa: N802
        if ev.rect() == self.rect():        # not the cover alone
            self._drawn_at = time.monotonic()

        p = QPainter(self)

        try:
            self.home.paint_mini(p, self.width(), self.height())
        finally:
            p.end()

    def at(self, pos):
        for kind, payload, r in reversed(getattr(self.home, "mhits", [])):
            if r.contains(pos):
                return (kind, payload)

        return None

    def mousePressEvent(self, ev) -> None:                   # noqa: N802
        h = self.at(ev.position())

        if h is None or h[0] == "mini_grip":
            handle = self.windowHandle()

            if handle is not None:
                if h is None:
                    handle.startSystemMove()
                else:
                    handle.startSystemResize(Qt.Edge.RightEdge | Qt.Edge.BottomEdge)

            return

        self.pressed = h
        self._press_at = ev.position()

    def mouseReleaseEvent(self, ev) -> None:                 # noqa: N802
        h, self.pressed = self.pressed, None

        if h is None or hit_key(self.at(ev.position())) != hit_key(h):
            return

        home, v = self.home, self.home.v
        kind, payload = h

        if kind == "mini_line":
            home.mini_jump(payload)
        elif kind in ("mini_exit", "mini_exit2"):
            home.exit_mini()
        elif kind == "mini_pin":
            v.home_mini_top = not v.home_mini_top

            v.keep_window_above(self, v.home_mini_top)
        elif kind == "seek":
            f = max(0.0, min(1.0, (ev.position().x() - payload.x()) / max(1.0, payload.width())))
            ln = float((v.clock.meta or {}).get("length", 0) or 0)

            if ln:
                v.seek_song(f * ln)
        else:
            home.click(kind, payload, ev.position())

        self.update()

    def mouseMoveEvent(self, ev) -> None:                    # noqa: N802
        # The lines fill most of the window: a drag that starts on one still moves it.
        if (self.pressed is not None and self.pressed[0] == "mini_line"
                and (ev.buttons() & Qt.MouseButton.LeftButton)
                and (ev.position() - self._press_at).manhattanLength() > 6):
            self.pressed = None
            handle = self.windowHandle()

            if handle is not None:
                handle.startSystemMove()

            return

        h = self.at(ev.position())

        if hit_key(h) != hit_key(self.home.hover):
            self.update()

        self.home.hover = h

        self.setCursor(Qt.CursorShape.SizeFDiagCursor if h and h[0] == "mini_grip" else
                       Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)

    def wheelEvent(self, ev) -> None:                        # noqa: N802
        self.home.mini_wheel(ev.angleDelta().y())
        self.update()

    def keyPressEvent(self, ev) -> None:                     # noqa: N802
        if ev.key() == Qt.Key.Key_Escape:
            self.home.exit_mini()
            return

        from system import keymap as KM

        v = self.home.v
        name = KM.key_name(ev)

        if name and v.key_actions.get(name) == "reload":       # R (or its rebinding): lyrics again
            v.do_action("reload")
            self.update()
            return

        self.home.v.transport_key(ev.key(), bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def closeEvent(self, ev) -> None:                        # noqa: N802
        ev.accept()
        # At once, not later: with the big window hidden, this is the last window and Qt would quit.
        if self.home.mini:
            self.home.exit_mini()
