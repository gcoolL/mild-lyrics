"""Windows: the bottom row of the screen, kept from the GPU's window in fullscreen.

A GL window that fills a screen is taken by the driver for exclusive fullscreen: its frames go
past DWM, and a shared or recorded screen stands still. Styles and borders do not stop it on
every driver; a row that is not the GL window's does. DirectCanvas stops a row short
(DirectCanvas.cover); the classic canvas is the window itself, so it gets a Row over it.
Notes: docs/notes/mild-lyrics/drawing/gpu_canvas.md, 2026-12-26."""

from __future__ import annotations

import sys

from PyQt6.QtCore import QEvent, QPoint, QRect
from PyQt6.QtGui import QGuiApplication

WIN = sys.platform == "win32"

# When a view may have come to fill a screen, or stopped: its size and its corner arrive in two
# events, in either order.
REFIT = (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show, QEvent.Type.WindowStateChange)

_WS_CHILD, _WS_VISIBLE, _SS_BLACKRECT = 0x40000000, 0x10000000, 0x0004
_SWP_NOACTIVATE = 0x0010


def fills_a_screen(view) -> bool:
    """Whether a widget covers some screen whole."""
    r = QRect(view.mapToGlobal(QPoint(0, 0)), view.size())

    return any(r.contains(s.geometry()) for s in QGuiApplication.screens())


class Row:
    """A black native child window over the bottom row of `view`'s window, there only while
    the window fills a screen. Windows only; does nothing where it cannot be made."""

    def __init__(self, view, log=None) -> None:
        self.view = view
        self.log = log or (lambda ev, **kw: None)
        self.hwnd = 0

    def fit(self) -> None:
        """Put it there, move it, or take it away, as the window is now."""
        # windowHandle first: winId() would make the native window before its time.
        if not WIN or not self.view.isWindow() or self.view.windowHandle() is None:
            return

        try:
            if fills_a_screen(self.view):
                self._place(int(self.view.winId()))
            else:
                self.drop()
        except Exception as e:                               # noqa: BLE001
            self.log("screen-row-failed", why=repr(e)[:200])

    def _place(self, top: int) -> None:
        import ctypes
        from ctypes import wintypes as W

        u, p, i = _user32(), ctypes.c_void_p, ctypes.c_int
        r = W.RECT()

        u.GetClientRect(p(top), ctypes.byref(r))

        # Gone with the window it was on, where Qt has remade that since.
        if self.hwnd and u.GetParent(p(self.hwnd)) != top:
            self.hwnd = 0

        if self.hwnd:
            u.SetWindowPos(p(self.hwnd), None, 0, r.bottom - 1, r.right, 1, _SWP_NOACTIVATE)
            return

        self.hwnd = u.CreateWindowExW(0, "STATIC", "", _WS_CHILD | _WS_VISIBLE | _SS_BLACKRECT,
                                      i(0), i(r.bottom - 1), i(r.right), i(1), p(top),
                                      None, None, None) or 0

        self.log("screen-row", on=bool(self.hwnd), w=r.right, h=r.bottom)

    def drop(self) -> None:
        """Take it away."""
        hwnd, self.hwnd = self.hwnd, 0

        if hwnd and _user32().GetParent(hwnd):
            _user32().DestroyWindow(hwnd)

            self.log("screen-row", on=False)


def _user32():
    """user32 with the types these calls need, apart from everybody else's copy."""
    global _U32

    if _U32 is None:
        import ctypes
        from ctypes import wintypes as W

        p, i = ctypes.c_void_p, ctypes.c_int
        u = ctypes.WinDLL("user32")
        u.GetClientRect.argtypes = [p, p]
        u.GetParent.argtypes, u.GetParent.restype = [p], p
        u.DestroyWindow.argtypes = [p]
        u.SetWindowPos.argtypes = [p, p, i, i, i, i, W.UINT]
        u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, i, i, i, i, p, p, p, p]
        u.CreateWindowExW.restype = p
        _U32 = u

    return _U32


_U32 = None
