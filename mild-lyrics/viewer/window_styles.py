"""What the desktop does to the window: Windows' DWM and KDE's KWin."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import tempfile

from PyQt6.QtCore import QAbstractNativeEventFilter
from PyQt6.QtGui import QRegion
from PyQt6.QtWidgets import QApplication

_DWMWA_CORNER = 33
_DWMWA_BORDER = 34
_DWMWCP_DEFAULT, _DWMWCP_DONOTROUND = 0, 1
_DWMWA_COLOR_NONE, _DWMWA_COLOR_DEFAULT = 0xFFFFFFFE, 0xFFFFFFFF
_DWMWA_DARK = 20
_DWMWA_BACKDROP = 38
_DWM_BACKDROP = {"none": 1, "mica": 2, "acrylic": 3, "tabbed": 4}

_WM_NCCALCSIZE = 0x0083
_GWL_EXSTYLE = -20
_WS_EX_LAYERED = 0x00080000
_HWND_TOPMOST, _HWND_NOTOPMOST = -1, -2
_SWP_NOSIZE, _SWP_NOMOVE, _SWP_NOZORDER = 0x0001, 0x0002, 0x0004
_SWP_NOACTIVATE, _SWP_FRAMECHANGED = 0x0010, 0x0020
_SM_CXSIZEFRAME, _SM_CXPADDEDBORDER = 32, 92


def _dwm_backdrop(wid: int, kind: str) -> bool:
    """Put a Windows 11 material (DWMWA_SYSTEMBACKDROP_TYPE, 22H2+) behind our
    window, in dark mode. True if it took."""
    if os.name != "nt" or kind not in _DWM_BACKDROP:
        return False

    try:
        import ctypes

        dwm = ctypes.windll.dwmapi                   # noqa: F821
        hwnd = ctypes.c_void_p(int(wid))
        dark = ctypes.c_int(1)

        dwm.DwmSetWindowAttribute(hwnd, ctypes.c_uint(_DWMWA_DARK),
                                  ctypes.byref(dark), ctypes.sizeof(dark))
        if kind != "none" and _layered(hwnd):
            # DWM takes the attribute and draws nothing behind a layered
            # window, which is what Qt makes a clear one: the drawer said
            # "mica" over plain glass (docs/notes lyrics_gui.md, 2026-10-17).
            return False

        val = ctypes.c_int(_DWM_BACKDROP[kind])
        hr = dwm.DwmSetWindowAttribute(hwnd, ctypes.c_uint(_DWMWA_BACKDROP),
                                       ctypes.byref(val), ctypes.sizeof(val))

        if hr == 0 and kind != "none":
            class Margins(ctypes.Structure):
                _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int),
                            ("top", ctypes.c_int), ("bottom", ctypes.c_int)]

            dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(Margins(-1, -1, -1, -1)))

        return hr == 0
    except Exception:
        return False


_KWE = None        # KF6's KWindowEffects, (available, blur, contrast) -- False if unusable

# KWin has one blur, so the three materials are told apart on KDE the way
# Windows tells them apart: a tint of our own over the blur, and KWin's
# background contrast (contrast, brightness, saturation) where it is on.
# Acrylic is the blur alone, mica more solid and muted, tabbed darker still.
KDE_MATERIAL = {
    "acrylic": (None, None),
    "mica": ((24, 24, 28, 0.30), (0.9, 0.8, 0.6)),
    "tabbed": ((14, 14, 18, 0.45), (0.85, 0.6, 0.5)),
}


def _kwin_effects():
    """KF6 KWindowSystem's KWindowEffects, called through ctypes, or None.

    Only where KF6 sits beside the Qt this process already runs on: PyQt
    on the system's Qt (a distribution's package). A pip PyQt brings its own
    Qt, and loading KF6 would put a second one in the process, so there it
    is never loaded at all."""
    global _KWE
    if _KWE is not None:
        return _KWE or None

    _KWE = False

    if not sys.platform.startswith("linux"):
        return None

    try:
        import ctypes

        core = next((ln.split()[-1] for ln in open("/proc/self/maps")
                     if "/libQt6Core.so" in ln), None)

        if core is None:
            return None

        lib = os.path.join(os.path.dirname(core), "libKF6WindowSystem.so.6")

        if not os.path.exists(lib):
            return None

        kwe = ctypes.CDLL(lib)
        avail = kwe["_ZN14KWindowEffects17isEffectAvailableENS_6EffectE"]
        avail.argtypes, avail.restype = [ctypes.c_int], ctypes.c_bool
        blur = kwe["_ZN14KWindowEffects16enableBlurBehindEP7QWindowbRK7QRegion"]
        blur.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_void_p]
        blur.restype = None
        con = kwe["_ZN14KWindowEffects24enableBackgroundContrastEP7QWindowbdddRK7QRegion"]
        con.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_double,
                        ctypes.c_double, ctypes.c_double, ctypes.c_void_p]
        con.restype = None
        _KWE = (avail, blur, con)
    except Exception:                                    # noqa: BLE001
        _KWE = False

    return _KWE or None


def _kwin_blur(window, on: bool, contrast=None) -> bool:
    """Ask KWin to blur what is behind a clear window (its Blur effect, the
    nearest thing KDE has to Windows' materials), with `contrast`
    (contrast, brightness, saturation) where KWin has that effect on. True
    if the blur was asked for and is there; never loads KF6 to turn it off."""
    if not on and _KWE is None:
        return False

    kwe = _kwin_effects()

    if kwe is None or window is None:
        return False

    avail, blur, con = kwe

    try:
        from PyQt6 import sip

        # Asked whatever availability says: on Wayland it reads False until
        # KWin's globals arrive (one roundtrip, measured 2026-10-17), and KF6
        # keeps the request and applies it then. apply_backdrop asks again.
        region = QRegion()                               # empty: the whole window
        win, reg = sip.unwrapinstance(window), sip.unwrapinstance(region)

        blur(win, bool(on), reg)

        c, i, sat = contrast or (1.0, 1.0, 1.0)

        con(win, bool(on and contrast), c, i, sat, reg)
        return on and avail(7)                           # KWindowEffects::BlurBehind
    except Exception:                                    # noqa: BLE001
        return False


WIN_MATERIALS = ("mica", "acrylic", "tabbed")


def _no_client_frame(message, hwnd: int) -> bool:
    """WM_NCCALCSIZE answered "all of it is client area", for a window kept
    framed so Qt does not make it layered (see LyricsView.win_material):
    the title bar and borders go, the frame DWM puts its material on stays.
    Maximised, the window is inset by its frame, which Windows otherwise
    hangs off the screen. True if this message was that one, for `hwnd`."""
    try:
        import ctypes
        from ctypes import wintypes

        msg = wintypes.MSG.from_address(int(message))

        if msg.message != _WM_NCCALCSIZE or not msg.wParam or (msg.hWnd or 0) != hwnd:
            return False

        user32 = ctypes.windll.user32                    # noqa: F821

        if user32.IsZoomed(msg.hWnd):
            inside = wintypes.RECT.from_address(msg.lParam)      # rgrc[0]
            frame = (user32.GetSystemMetrics(_SM_CXSIZEFRAME)
                     + user32.GetSystemMetrics(_SM_CXPADDEDBORDER))

            inside.left += frame
            inside.top += frame
            inside.right -= frame
            inside.bottom -= frame

        return True
    except Exception:                                    # noqa: BLE001
        return False


class _FrameFilter(QAbstractNativeEventFilter):
    """_no_client_frame for one window; `hwnd` is set once it is known
    (apply_backdrop), and _frame_changed has Windows ask again then."""

    def __init__(self, view) -> None:
        super().__init__()

        self.view = view
        self.hwnd = 0

        import ctypes

        self._uint = ctypes.c_uint.from_address
        self._at = ctypes.sizeof(ctypes.c_void_p)       # MSG.message, after the hwnd

    def nativeEventFilter(self, kind, message):           # noqa: N802 (Qt name)
        # Runs for every Windows message: the message id first, read alone
        # (0.18us against 0.78us for the whole MSG, 2026-10-30).
        if (self.hwnd and message
                and self._uint(int(message) + self._at).value == _WM_NCCALCSIZE
                and bytes(kind) == b"windows_generic_MSG"
                and _no_client_frame(message, self.hwnd)):
            return True, 0

        return False, 0


def _win_topmost(w, on: bool) -> bool:
    """Windows: put the window in (or out of) the topmost band where it is, without Qt's
    WindowStaysOnTopHint -- changing a flag makes Qt remake the native window."""
    try:
        import ctypes

        user32 = ctypes.windll.user32                    # noqa: F821
        user32.SetWindowPos.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + [ctypes.c_int] * 4 + [ctypes.c_uint]
        after = ctypes.c_void_p(_HWND_TOPMOST if on else _HWND_NOTOPMOST)

        return bool(user32.SetWindowPos(ctypes.c_void_p(int(w.winId())), after, 0, 0, 0, 0,
                                        _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOACTIVATE))
    except Exception:                                    # noqa: BLE001
        return False


def _frame_changed(wid: int) -> None:
    """Have Windows ask the window for its frame again (SWP_FRAMECHANGED),
    so _no_client_frame is heard for a window made before it could be."""
    try:
        import ctypes

        ctypes.windll.user32.SetWindowPos(               # noqa: F821
            ctypes.c_void_p(int(wid)), None, 0, 0, 0, 0,
            _SWP_NOSIZE | _SWP_NOMOVE | _SWP_NOZORDER | _SWP_NOACTIVATE | _SWP_FRAMECHANGED)
    except Exception:                                    # noqa: BLE001
        pass


def _layered(hwnd) -> bool:
    """Whether a window is WS_EX_LAYERED; False where it cannot be told."""
    try:
        import ctypes

        user32 = ctypes.windll.user32                    # noqa: F821
        get = getattr(user32, "GetWindowLongPtrW", None) or user32.GetWindowLongW
        get.restype = ctypes.c_ssize_t
        get.argtypes = [ctypes.c_void_p, ctypes.c_int]

        return bool(get(hwnd, _GWL_EXSTYLE) & _WS_EX_LAYERED)
    except Exception:                                    # noqa: BLE001
        return False


def _no_dwm_border(w, rounded: bool = False) -> None:
    """Ask DWM not to round or outline this window. Silent where it cannot."""
    if os.name != "nt":
        return

    try:
        import ctypes

        hwnd = int(w.winId())
        dwm = ctypes.windll.dwmapi                       # noqa: F821

        for attr, value in (
                (_DWMWA_CORNER,
                 _DWMWCP_DEFAULT if rounded else _DWMWCP_DONOTROUND),
                (_DWMWA_BORDER,
                 _DWMWA_COLOR_DEFAULT if rounded else _DWMWA_COLOR_NONE)):
            val = ctypes.c_int(value) if attr == _DWMWA_CORNER else \
                ctypes.c_uint(value)

            dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), ctypes.c_uint(attr),
                                      ctypes.byref(val), ctypes.sizeof(val))
    except Exception:                                    # noqa: BLE001
        pass


_kwin_seq = 0           # KWin wants a new name for every script


def kwin_keep_above(title: str, on: bool) -> bool:
    """Ask KWin over D-Bus to keep our window above the rest (Wayland ignores
    the hint). True if it took."""
    global _kwin_seq

    try:
        import dbus
    except ImportError:
        return False

    js = """
var list = (workspace.windowList ? workspace.windowList() : workspace.clientList());
for (var i = 0; i < list.length; i++) {
    if (String(list[i].caption || "") === %s) list[i].keepAbove = %s;
}
""" % (json.dumps(title), "true" if on else "false")

    try:
        path = pathlib.Path(tempfile.gettempdir()) / f"spicy-keepabove-{os.getpid()}.js"

        path.write_text(js, encoding="utf-8")

        bus = dbus.SessionBus()
        obj = bus.get_object("org.kde.KWin", "/Scripting")
        iface = dbus.Interface(obj, "org.kde.kwin.Scripting")

        _kwin_seq += 1

        iface.loadScript(str(path), f"spicy-keepabove-{os.getpid()}-{_kwin_seq}",
                         signature="ss")
        iface.start()
        return True
    except Exception:
        return False


def x11_composited() -> bool:
    """Whether a compositing manager owns _NET_WM_CM_S0 on this X display,
    asked afresh; False when the display cannot be opened."""
    try:
        import ctypes
        import ctypes.util

        lib = ctypes.util.find_library("X11")

        if not lib:
            return False

        x11 = ctypes.CDLL(lib)
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XGetSelectionOwner.restype = ctypes.c_ulong
        x11.XGetSelectionOwner.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        dpy = x11.XOpenDisplay(None)

        if not dpy:
            return False

        try:
            atom = x11.XInternAtom(dpy, b"_NET_WM_CM_S0", 0)

            return bool(atom) and bool(x11.XGetSelectionOwner(dpy, atom))
        finally:
            x11.XCloseDisplay(dpy)
    except Exception:
        return False


def clear_ok() -> bool:
    """Whether a see-through window will actually be see-through here."""
    plat = QApplication.platformName() or ""

    if plat.startswith("wayland") or os.name == "nt" or sys.platform == "darwin":
        return True

    if plat.startswith("xcb"):
        return x11_composited()

    return True
