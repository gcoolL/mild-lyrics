"""The window's own frame: on top, see-through, without a border."""

from __future__ import annotations

import os
import traceback

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication

from ..defaults import CLEAR_MODES, CLEAR_PAGE, FRAME_GRIP
from ..window_styles import (
    _dwm_backdrop, _frame_changed, _FrameFilter, _kwin_blur, _win_topmost, clear_ok,
    KDE_MATERIAL, kwin_keep_above, WIN_MATERIALS,
)


class WindowFrame:
    """The window's own frame: on top, see-through, without a border."""

    def set_on_top(self, on: bool) -> None:
        """Keep the window above the others: the Qt flag, then KWin on Wayland,
        saying so if neither works."""
        if QApplication.platformName().startswith("wayland"):
            ok = kwin_keep_above(self.windowTitle(), on)
        elif os.name == "nt" and _win_topmost(self, on):
            # Not the Qt flag: changing it remakes the native window, which in fullscreen came
            # back as a framed 1906x1043 window with the basic title bar (2026-12-12)
            ok = True
        else:
            full = self.isFullScreen()

            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)

            self.on_top = on

            self.enter_fullscreen() if full else self.show()

            ok = bool(self.windowFlags() & Qt.WindowType.WindowStaysOnTopHint) == on

        self.on_top = on if ok else False

        if ok:
            self.toast(f"always on top {'on' if on else 'off'}")
        else:
            self.toast("this desktop will not keep a window on top")

    def clear_bg(self) -> bool:
        """Whether the clear wall is both asked for and delivered (the surface
        has alpha); otherwise solid. See `_clear_live`."""
        return self.bg_mode in CLEAR_MODES and self._clear_live

    def page_ink(self, alpha: int = 255) -> QColor:
        """What browse, the song page and the review are laid on: CLEAR_PAGE of
        the ink in clear mode."""
        return QColor(9, 9, 12, min(alpha, CLEAR_PAGE) if self.clear_bg() else alpha)

    def frameless_clear(self) -> bool:
        """Whether the window goes frameless: in clear mode, everywhere (needed
        on Windows); clear-framed keeps it; frame_press stands in."""
        return self.bg_mode == "clear" and not self.win_material()

    def win_material(self) -> bool:
        """Windows, clear, and a material asked for by name: then the window
        keeps a frame Qt can see, so it is not made layered (DWM draws no
        material behind a layered window), and _no_client_frame takes the
        visible frame away. EXPERIMENTAL and unverified here; see
        docs/notes/mild-lyrics/lyrics_gui.md (2026-10-17)."""
        return (os.name == "nt" and self.bg_mode == "clear"
                and self.backdrop in WIN_MATERIALS)

    def set_frame_flags(self) -> None:
        """The window flags the background mode wants (see frameless_clear,
        win_material); takes effect when the native window is made."""
        mat = self.win_material()

        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, self.frameless_clear())
        self.setWindowFlag(Qt.WindowType.CustomizeWindowHint, mat)
        self.setWindowFlag(Qt.WindowType.WindowTitleHint, mat)
        self._frame_filter(mat)

    def _frame_filter(self, on: bool) -> None:
        """_no_client_frame's filter, installed only while win_material is
        on: Python under every Windows message hung 1.1.9 in show() (see
        docs/notes/mild-lyrics/lyrics_gui.md, 2026-10-18)."""
        app = QApplication.instance()
        have = getattr(self, "_nc_filter", None)

        if os.name != "nt" or app is None or (have is not None) == on:
            return

        if on:
            self._nc_filter = _FrameFilter(self)

            app.installNativeEventFilter(self._nc_filter)
        else:
            app.removeNativeEventFilter(have)

            self._nc_filter = None

    def frame_press(self, ev) -> bool:
        """Move and resize a frameless window: FRAME_GRIP edge bands resize,
        Alt+drag moves."""
        if (ev.button() != Qt.MouseButton.LeftButton or self.isFullScreen()
                or not (self.windowFlags() & Qt.WindowType.FramelessWindowHint
                        or self.win_material())):
            return False

        h = self.windowHandle()

        if h is None:
            return False

        pos, g = ev.position(), FRAME_GRIP
        edges = Qt.Edge(0)

        if pos.x() < g:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() >= self.width() - g:
            edges |= Qt.Edge.RightEdge

        if pos.y() < g:
            edges |= Qt.Edge.TopEdge
        elif pos.y() >= self.height() - g:
            edges |= Qt.Edge.BottomEdge

        if edges != Qt.Edge(0):
            return h.startSystemResize(edges)

        if ev.modifiers() & Qt.KeyboardModifier.AltModifier:
            return h.startSystemMove()

        return False

    def apply_clear(self, say: bool = False) -> None:
        """Give the window the surface its background mode needs by remaking
        the native window, queued for the next loop."""
        want = self.bg_mode in CLEAR_MODES
        frame_ok = (bool(self.windowFlags() & Qt.WindowType.FramelessWindowHint)
                    == self.frameless_clear()
                    and bool(self.windowFlags() & Qt.WindowType.CustomizeWindowHint)
                    == self.win_material())

        if (frame_ok and want ==
                self.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)):
            self.settle_clear(say)
        else:
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, want)
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, want)

            self._scene_key = self._scene_old = self._fade_key = None
            self._glow_key = None

            if self.windowHandle() is None:
                self.set_frame_flags()

                self._clear_live = want

                self.apply_backdrop()
            else:
                QTimer.singleShot(0, lambda: self._remake_window(say))

    def settle_clear(self, say: bool = False) -> None:
        """Read whether the clear wall is on from the surface's
        alphaBufferSize, and toast which failure it was."""
        want = self.bg_mode in CLEAR_MODES
        h = self.windowHandle()
        live = want and (h is None or h.format().alphaBufferSize() > 0)

        if live != self._clear_live:
            self._scene_key = self._scene_old = self._fade_key = None
            self._glow_key = None

            self.update()

        self._clear_live = live
        self._backdrop_tries = 0

        self.apply_backdrop()
        if not say or not want:
            return

        if not live:
            self.toast("clear: this window has no alpha channel — staying solid")
        elif not clear_ok():
            self.toast("clear: nothing here is compositing, so nothing will "
                       "show through")

    def _remake_window(self, say: bool = False) -> None:
        """Throw the platform window away and make another, restoring geometry,
        fullscreen and KWin's keepAbove."""
        full, geo, vis = self.isFullScreen(), self.geometry(), self.isVisible()

        try:
            self.destroy()
            self.set_frame_flags()
            # The GL canvas belonged to the surface just thrown away, and
            # the next one has to be made with it already in place -- see
            # apply_gpu. So it is replaced here, between the two.
            self._set_canvas(self.gpu_wanted())
            self.create()
            self.setGeometry(geo)
            if vis:
                self.enter_fullscreen() if full else self.show()

            if self.on_top and QApplication.platformName().startswith("wayland"):
                kwin_keep_above(self.windowTitle(), True)
            elif self.on_top and os.name == "nt":
                _win_topmost(self, True)        # a new native window: not topmost yet
        except Exception:
            traceback.print_exc()

        self.settle_clear(say)
        self.update()

    def apply_backdrop(self) -> None:
        """Ask the desktop for a material behind the empty pixels (DWM on
        Windows 11, KWin blur on KDE); auto asks for nothing."""
        kind = self.backdrop

        if not self.clear_bg() or kind == "auto":
            kind = "none"

        h = self.windowHandle()

        if os.name == "nt":
            if h is not None and self.win_material():
                self._frame_filter(True)

                self._nc_filter.hwnd = int(self.winId())

                _frame_changed(self.winId())

            self.backdrop_on = h is not None and _dwm_backdrop(int(self.winId()), kind)
        else:
            self.backdrop_on = _kwin_blur(
                h, kind != "none", KDE_MATERIAL.get(kind, (None, None))[1])

        if os.name != "nt" and kind != "none" and not self.backdrop_on:
            # KWin's blur is only known once its globals have arrived.
            if self._backdrop_tries < 3:
                self._backdrop_tries += 1
                QTimer.singleShot(700, self.apply_backdrop)
        else:
            self._backdrop_tries = 0

        material = kind if self.backdrop_on and os.name != "nt" else None

        if material != self._material:
            self._material = material
            self._scene_key = None

            self.update()

    def resizeEvent(self, _ev) -> None:
        self.layout_cache.clear()

        self.user_scroll_until = 0.0
        self.resnap = True

        if self.gl_canvas is not None:
            self.gl_canvas.fit()

        self._dr_warm.start()
