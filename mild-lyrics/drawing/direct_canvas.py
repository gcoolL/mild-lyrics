"""Direct presentation: the GPU canvas's frames put on the screen without Qt's compose.

The classic canvas (gpu_canvas.GpuCanvas, a QOpenGLWidget) hands every frame over in three
window-sized passes the GUI thread waits on: a copy into the widget's buffer, Qt composing the
window, and the driver copying the window's back buffer into the compositor -- 2.2ms of the
swap at 1920x1032 on Iris Xe at 240Hz (2026-12-12), growing with the window. Here the canvas is
a native child window of its own, painted the same way (QPainter on Qt's GL paint engine), with
one of two presenters (on Windows the GL window is tried first: measured faster, see
kinds_here):

  dxgi      Windows: GL resolves the frame into a texture shared with Direct3D 11
            (WGL_NV_DX_interop2: NVIDIA, AMD and Intel drivers), which is copied into a
            flip-model DXGI swap chain and presented -- DWM flips it in, no copy -- and DXGI's
            frame statistics say when frames really went up.
  glwindow  Linux (a Wayland subsurface, handed to the compositor without a copy; a child
            window on X11), and Windows without the interop: GL resolves the frame straight
            into the child window's own back buffer and swaps it.

Same interface as GpuCanvas, as lyrics_gui and the perf harness use it. Anything that fails
emits `failed` with `why`; the owner goes one step down the chain (perf_opts.present_chain):
glwindow -> dxgi -> classic on Windows, glwindow -> classic on Linux. MILD_PRESENT_FAIL=dxgi,glwindow makes those fail on purpose.
Notes: docs/notes/mild-lyrics/drawing/gpu_canvas.md ("Direct presentation")."""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
import uuid

from PyQt6.QtCore import QAbstractNativeEventFilter, QEvent, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QGuiApplication, QMouseEvent, QOffscreenSurface, QOpenGLContext,
                         QPainter, QSurface, QSurfaceFormat, QWheelEvent, QWindow)
from PyQt6.QtWidgets import QApplication, QWidget

try:
    from PyQt6.QtOpenGL import (QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat,
                                QOpenGLPaintDevice)
except ImportError:                                      # pragma: no cover
    QOpenGLFramebufferObject = None

from drawing import gpu_canvas as GC, screen_row as SR

WIN = sys.platform == "win32"
KINDS = ("dxgi", "glwindow")
LABEL = {"dxgi": "flip (DXGI)", "glwindow": "GL window", "classic": "classic"}

# A present that blocked this long with the window up is a freeze (as GpuCanvas's STALL_S).
STALL_S = 1.0
# Freezes this close together mean a broken presenter; fewer are logged and drawing goes on.
STALLS_TO_FAIL = 3
STALL_WINDOW_S = 120.0
SWAP_PEEK_S = 0.5    # into a swap: _SwapWatch takes every thread's stack, if it can run at all
# DXGI's self-check: after this many presents and this long, the frame statistics must say a
# present of ours went up -- the 12-12 freeze (frames drawn where nothing showed them) caught
# here rather than by the user. Statistics that are never there (some drivers, a covered
# window) are logged, not failed on.
CHECK_PRESENTS = 120
CHECK_S = 1.0

# GL enums
GL_FRAMEBUFFER, GL_READ_FRAMEBUFFER, GL_DRAW_FRAMEBUFFER = 0x8D40, 0x8CA8, 0x8CA9
GL_RENDERBUFFER, GL_COLOR_ATTACHMENT0 = 0x8D41, 0x8CE0
GL_FRAMEBUFFER_COMPLETE = 0x8CD5
GL_COLOR_BUFFER_BIT, GL_NEAREST = 0x4000, 0x2600
GL_VENDOR, GL_RENDERER, GL_VERSION, GL_EXTENSIONS = 0x1F00, 0x1F01, 0x1F02, 0x1F03
GL_DEVICE_LUID_EXT = 0x9599
WGL_ACCESS_WRITE_DISCARD_NV = 0x0002

_FN = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)    # APIENTRY: stdcall on 32-bit Windows


def _native_swap():
    """QOpenGLContext::swapBuffers called through ctypes, which lets go of the GIL while the
    swap waits for the refresh (PyQt's binding keeps it). Linux only; None where not found."""
    if WIN:
        return None

    try:
        from PyQt6 import QtGui, sip

        fn = ctypes.CDLL(QtGui.__file__)._ZN14QOpenGLContext11swapBuffersEP8QSurface
    except (OSError, AttributeError, ImportError):
        return None

    fn.restype, fn.argtypes = None, [ctypes.c_void_p, ctypes.c_void_p]

    return lambda ctx, surf: fn(sip.unwrapinstance(ctx), sip.unwrapinstance(sip.cast(surf, QSurface)))


def _thread_cpu() -> dict[int, tuple[str, int]]:
    """Linux: this process's threads, native id -> (name, user+sys clock ticks); {} elsewhere."""
    out: dict[int, tuple[str, int]] = {}

    try:
        tasks = os.listdir("/proc/self/task")
    except OSError:
        return out

    for tid in tasks:
        try:
            with open(f"/proc/self/task/{tid}/stat") as f:
                s = f.read()

            rest = s[s.rindex(")") + 2:].split()
            out[int(tid)] = (s[s.index("(") + 1:s.rindex(")")], int(rest[11]) + int(rest[12]))
        except (OSError, ValueError, IndexError):
            pass

    return out


class _SwapWatch:
    """What a slow swap waited on. A thread that can run SWAP_PEEK_S into the swap finds the GIL
    free, so the swap itself is stuck: it takes every stack then. One that cannot means a thread
    held the GIL, and the CPU each thread burned over the swap names it. Asleep while nothing
    is swapped (paused, hidden, in the tray)."""

    IDLE_S = 2.0

    def __init__(self) -> None:
        self.began = 0.0                # when the swap under way began, 0 between swaps
        self._last = 0.0                # when the last one began
        self._awake = threading.Event()
        self.peek = ""
        self.cpu: dict[int, tuple[str, int]] = {}
        self._cpu_at = 0.0

        threading.Thread(target=self._run, name="swap-watch", daemon=True).start()

    def start(self) -> None:
        """A swap begins."""
        self.peek = ""
        self.began = self._last = time.perf_counter()

        if not self._awake.is_set():
            self._awake.set()

    def _run(self) -> None:
        while True:
            if not self.began and time.perf_counter() - self._last > self.IDLE_S:
                self._awake.clear()

                if not self.began:      # not one that began just before the clear
                    self._awake.wait()

            time.sleep(0.1)

            now, began = time.perf_counter(), self.began

            if began and now - began > SWAP_PEEK_S and not self.peek:
                late = now - began
                self.peek = (f"{late:.2f}s into the swap, the GIL free (the swap itself waited)"
                             if late < SWAP_PEEK_S + 0.3 else
                             f"the watcher woke {late:.2f}s into the swap: a thread held the GIL "
                             f"until then") + ":\n" + _stacks()
            elif not began and now - self._cpu_at > 1.0:
                self.cpu, self._cpu_at = _thread_cpu(), now

    def report(self, took: float) -> str:
        """The stall just ended, as text for stalls.log."""
        names = {t.native_id: t.name for t in threading.enumerate()}
        hz = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
        now = _thread_cpu()
        burned = sorted(((ticks - self.cpu.get(tid, (n, 0))[1], tid, n)
                         for tid, (n, ticks) in now.items()), reverse=True)[:5]
        lines = [f"swap took {took:.2f}s; "
                 + (self.peek.split("\n", 1)[0].rstrip(":") if self.peek
                    else "the watcher never ran during it: a thread held the GIL")]

        if burned:
            lines.append(f"CPU since the last sample ({time.perf_counter() - self._cpu_at:.1f}s ago):")
            lines += [f"  {t / hz:.2f}s  {names.get(tid, n)} ({tid})" for t, tid, n in burned]

        lines.append(self.peek.split("\n", 1)[1] if self.peek
                     else "stacks right after the swap:\n" + _stacks())
        return "\n".join(lines)


def _stacks() -> str:
    """Every other thread's Python stack, read holding the GIL."""
    import traceback

    names = {t.ident: t.name for t in threading.enumerate()}
    me = threading.get_ident()

    return "\n".join(
        f"Thread {ident:#x} ({names.get(ident, '?')}):\n"
        + "".join(f'  File "{f.filename}", line {f.lineno} in {f.name}\n'
                  for f in reversed(traceback.extract_stack(frame)))
        for ident, frame in sys._current_frames().items() if ident != me)


_WATCH: _SwapWatch | None = None


def forced_fail(kind: str) -> bool:
    """MILD_PRESENT_FAIL names the presenters to fail on purpose (tests)."""
    return kind in os.environ.get("MILD_PRESENT_FAIL", "").lower().replace(" ", "").split(",")


def kinds_here(platform_name: str | None = None) -> list[str]:
    """The direct presenters this platform can try, best first."""
    plat = platform_name if platform_name is not None else (QGuiApplication.platformName() or "")

    if WIN:
        # GL window first: at 1920x1032 on Iris Xe (2026-12-12) its hand-over took 0.72ms
        # against classic's 3.9 and DXGI's 3.4 -- handing the shared texture from GL to D3D
        # waits for the GPU to finish the frame -- and it ran 182-193 fps to DXGI's 102-107.
        return ["glwindow", "dxgi"]

    if plat.startswith(("wayland", "xcb")):
        return ["glwindow"]

    return []


class _Gl:
    """The GL calls PyQt's GL 2.0 functions lack (framebuffer objects, blits), and a few
    plain ones, from the context; made per context."""

    def __init__(self, ctx: QOpenGLContext) -> None:
        u, i, p = ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
        self.ctx = ctx

        def get(name, restype, *args):
            ptr = ctx.getProcAddress(name.encode())

            if not ptr:
                raise RuntimeError(f"no {name}")

            return _FN(restype, *args)(int(ptr))

        self.GenFramebuffers = get("glGenFramebuffers", None, i, ctypes.POINTER(u))
        self.DeleteFramebuffers = get("glDeleteFramebuffers", None, i, ctypes.POINTER(u))
        self.BindFramebuffer = get("glBindFramebuffer", None, u, u)
        self.FramebufferRenderbuffer = get("glFramebufferRenderbuffer", None, u, u, u, u)
        self.CheckFramebufferStatus = get("glCheckFramebufferStatus", u, u)
        self.GenRenderbuffers = get("glGenRenderbuffers", None, i, ctypes.POINTER(u))
        self.DeleteRenderbuffers = get("glDeleteRenderbuffers", None, i, ctypes.POINTER(u))
        self.BlitFramebuffer = get("glBlitFramebuffer", None, i, i, i, i, i, i, i, i, u, u)
        self.Flush = get("glFlush", None)
        self.GetString = get("glGetString", ctypes.c_char_p, u)
        self.GetError = get("glGetError", u)

        try:
            self.GetUnsignedBytevEXT = get("glGetUnsignedBytevEXT", None, u, p)
        except RuntimeError:
            self.GetUnsignedBytevEXT = None

    def gen(self, fn) -> int:
        n = ctypes.c_uint(0)

        fn(1, ctypes.byref(n))
        return n.value

    def string(self, which: int) -> str:
        try:
            s = self.GetString(which)

            return s.decode("utf-8", "replace") if s else ""
        except Exception:                                # noqa: BLE001
            return ""

    def blit(self, src: int, dst: int, w: int, h: int) -> None:
        self.BindFramebuffer(GL_READ_FRAMEBUFFER, src)
        self.BindFramebuffer(GL_DRAW_FRAMEBUFFER, dst)
        self.BlitFramebuffer(0, 0, w, h, 0, 0, w, h, GL_COLOR_BUFFER_BIT, GL_NEAREST)

    def luid(self) -> bytes | None:
        """The GL device's adapter LUID (GL_EXT_memory_object_win32), where the driver says."""
        if self.GetUnsignedBytevEXT is None or "GL_EXT_memory_object_win32" not in self.string(GL_EXTENSIONS):
            return None

        buf = (ctypes.c_ubyte * 8)()

        self.GetUnsignedBytevEXT(GL_DEVICE_LUID_EXT, buf)

        got = bytes(buf)

        return got if any(got) else None


# ---------------------------------------------------------------- Direct3D 11 / DXGI (ctypes COM)

if WIN:
    from ctypes import wintypes as W

    class _GUID(ctypes.Structure):
        _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16),
                    ("d4", ctypes.c_ubyte * 8)]

    def _guid(s: str) -> _GUID:
        return _GUID.from_buffer_copy(uuid.UUID(s).bytes_le)

    IID_IDXGIDevice = _guid("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
    IID_IDXGIDevice1 = _guid("77db970f-6276-48ba-ba28-070143b4392c")
    IID_IDXGIFactory1 = _guid("770aae78-f26f-4dba-a829-253c83d1b387")
    IID_IDXGIFactory2 = _guid("50c83a1c-e072-4c48-87b0-3630fa36a6d0")
    IID_ID3D11Texture2D = _guid("6f15aaf2-d208-4e89-9ab4-489535d34f9c")

    class _SampleDesc(ctypes.Structure):
        _fields_ = [("Count", ctypes.c_uint), ("Quality", ctypes.c_uint)]

    class _SwapChainDesc1(ctypes.Structure):
        _fields_ = [("Width", ctypes.c_uint), ("Height", ctypes.c_uint), ("Format", ctypes.c_uint),
                    ("Stereo", W.BOOL), ("SampleDesc", _SampleDesc), ("BufferUsage", ctypes.c_uint),
                    ("BufferCount", ctypes.c_uint), ("Scaling", ctypes.c_uint),
                    ("SwapEffect", ctypes.c_uint), ("AlphaMode", ctypes.c_uint), ("Flags", ctypes.c_uint)]

    class _Texture2DDesc(ctypes.Structure):
        _fields_ = [("Width", ctypes.c_uint), ("Height", ctypes.c_uint), ("MipLevels", ctypes.c_uint),
                    ("ArraySize", ctypes.c_uint), ("Format", ctypes.c_uint), ("SampleDesc", _SampleDesc),
                    ("Usage", ctypes.c_uint), ("BindFlags", ctypes.c_uint),
                    ("CPUAccessFlags", ctypes.c_uint), ("MiscFlags", ctypes.c_uint)]

    class _Luid(ctypes.Structure):
        _fields_ = [("LowPart", W.DWORD), ("HighPart", W.LONG)]

    class _AdapterDesc1(ctypes.Structure):
        _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint),
                    ("DeviceId", ctypes.c_uint), ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                    ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                    ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", _Luid), ("Flags", ctypes.c_uint)]

    class _FrameStats(ctypes.Structure):
        _fields_ = [("PresentCount", ctypes.c_uint), ("PresentRefreshCount", ctypes.c_uint),
                    ("SyncRefreshCount", ctypes.c_uint), ("SyncQPCTime", ctypes.c_int64),
                    ("SyncGPUTime", ctypes.c_int64)]

    class _Msg(ctypes.Structure):
        _fields_ = [("hwnd", W.HWND), ("message", W.UINT), ("wParam", W.WPARAM),
                    ("lParam", W.LPARAM), ("time", W.DWORD), ("pt", W.POINT)]

    DXGI_FORMAT_B8G8R8A8_UNORM = 87
    DXGI_USAGE_RENDER_TARGET_OUTPUT = 0x20
    DXGI_SCALING_STRETCH = 0
    DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL, DXGI_SWAP_EFFECT_FLIP_DISCARD = 3, 4
    DXGI_MWA_NO_WINDOW_CHANGES, DXGI_MWA_NO_ALT_ENTER = 1, 2
    DXGI_ADAPTER_FLAG_SOFTWARE = 2
    D3D_DRIVER_TYPE_UNKNOWN, D3D_DRIVER_TYPE_HARDWARE = 0, 1
    D3D11_CREATE_DEVICE_BGRA_SUPPORT = 0x20
    D3D11_SDK_VERSION = 7
    D3D11_BIND_SHADER_RESOURCE, D3D11_BIND_RENDER_TARGET = 0x8, 0x20
    D3D11_RESOURCE_MISC_SHARED = 0x2
    WM_NCHITTEST, HTTRANSPARENT = 0x0084, -1

    # Vtable slots, by each interface's order in d3d11.h / dxgi.h / dxgi1_2.h:
    #   IUnknown            0 QueryInterface  1 AddRef  2 Release
    #   IDXGIObject         3 SetPrivateData  4 SetPrivateDataInterface  5 GetPrivateData  6 GetParent
    #   IDXGIDevice         7 GetAdapter ... IDXGIDevice1 12 SetMaximumFrameLatency
    #   IDXGIFactory        7 EnumAdapters  8 MakeWindowAssociation ... IDXGIFactory1 12 EnumAdapters1
    #   IDXGIFactory2       15 CreateSwapChainForHwnd
    #   IDXGIAdapter1       10 GetDesc1
    #   IDXGISwapChain      8 Present  9 GetBuffer  13 ResizeBuffers  16 GetFrameStatistics
    #   ID3D11Device        5 CreateTexture2D
    #   ID3D11DeviceContext 47 CopyResource  111 Flush
    _QI, _RELEASE = 0, 2
    _GET_PARENT = 6
    _DEV_GET_ADAPTER, _DEV1_SET_MAX_LATENCY = 7, 12
    _FAC_MAKE_ASSOC, _FAC1_ENUM_ADAPTERS1, _FAC2_CREATE_FOR_HWND = 8, 12, 15
    _ADAPTER1_GET_DESC1 = 10
    _SC_PRESENT, _SC_GET_BUFFER, _SC_RESIZE, _SC_FRAME_STATS = 8, 9, 13, 16
    _D3D_CREATE_TEX2D = 5
    _CTX_COPY_RESOURCE, _CTX_FLUSH = 47, 111

    def _call(obj, slot: int, restype, *argtypes):
        """The COM method in `slot` of `obj`'s vtable, bound to `obj`."""
        vtbl = ctypes.cast(ctypes.c_void_p(obj), ctypes.POINTER(ctypes.c_void_p))[0]
        fn = ctypes.cast(ctypes.c_void_p(vtbl), ctypes.POINTER(ctypes.c_void_p))[slot]
        proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(fn)

        return lambda *a: proto(obj, *a)

    def _check(hr: int, what: str) -> None:
        if hr < 0:
            raise OSError(f"{what} failed: 0x{hr & 0xFFFFFFFF:08X}")

    def _release(obj) -> None:
        if obj:
            try:
                _call(obj, _RELEASE, ctypes.c_ulong)()
            except Exception:                            # noqa: BLE001
                pass

    def _qi(obj, iid) -> int:
        out = ctypes.c_void_p()

        _check(_call(obj, _QI, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))(
            ctypes.byref(iid), ctypes.byref(out)), "QueryInterface")
        return out.value

    class _HitThrough(QAbstractNativeEventFilter):
        """Clicks over the canvas's own window go to the window under it: WM_NCHITTEST answered
        HTTRANSPARENT for that window (Qt's WindowTransparentForInput covers top-level windows
        only on Windows)."""

        def __init__(self, hwnd: int) -> None:
            super().__init__()

            self.hwnd = hwnd

        def nativeEventFilter(self, kind, message):          # noqa: N802 (Qt name)
            k = kind if isinstance(kind, (bytes, str)) else bytes(kind)

            if k in (b"windows_generic_MSG", "windows_generic_MSG"):
                try:
                    msg = _Msg.from_address(int(message))
                except Exception:                            # noqa: BLE001
                    return False, 0

                if msg.message == WM_NCHITTEST and (msg.hwnd or 0) == self.hwnd:
                    return True, HTTRANSPARENT

            return False, 0

    class _Dxgi:
        """D3D11 device, flip-model swap chain on `hwnd`, and the BGRA texture shared with GL."""

        def __init__(self, gl: _Gl, hwnd: int, log) -> None:
            self.gl, self.hwnd, self.log = gl, hwnd, log
            self.device = self.context = self.swap = self.back = self.tex = self.factory = 0

            try:
                self._open()
            except Exception:
                self.close()
                raise

        def _open(self) -> None:
            self.gl_dev = self.gl_obj = None
            self.rb = self.fbo = 0
            self.size = (0, 0)
            self.locked = False
            self.adapter_name = ""
            self.misc = 0
            self.wgl_close = None
            d3d11 = ctypes.WinDLL("d3d11")
            dxgi = ctypes.WinDLL("dxgi")

            self._wgl()

            adapter = self._pick_adapter(dxgi)

            try:
                dev, ctx = ctypes.c_void_p(), ctypes.c_void_p()
                create = d3d11.D3D11CreateDevice
                create.restype = ctypes.c_long
                create.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint,
                                   ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint,
                                   ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
                                   ctypes.POINTER(ctypes.c_void_p)]

                _check(create(adapter or None,
                              D3D_DRIVER_TYPE_UNKNOWN if adapter else D3D_DRIVER_TYPE_HARDWARE,
                              None, D3D11_CREATE_DEVICE_BGRA_SUPPORT, None, 0, D3D11_SDK_VERSION,
                              ctypes.byref(dev), None, ctypes.byref(ctx)), "D3D11CreateDevice")

                self.device, self.context = dev.value, ctx.value
            finally:
                _release(adapter)

            # The factory the device's adapter came from: the swap chain has to be made by it.
            xdev = _qi(self.device, IID_IDXGIDevice)

            try:
                adp = ctypes.c_void_p()

                _check(_call(xdev, _DEV_GET_ADAPTER, ctypes.c_long, ctypes.POINTER(ctypes.c_void_p))(
                    ctypes.byref(adp)), "GetAdapter")
                try:
                    fac = ctypes.c_void_p()

                    _check(_call(adp.value, _GET_PARENT, ctypes.c_long, ctypes.POINTER(_GUID),
                                 ctypes.POINTER(ctypes.c_void_p))(
                        ctypes.byref(IID_IDXGIFactory2), ctypes.byref(fac)), "GetParent(IDXGIFactory2)")

                    self.factory = fac.value
                finally:
                    _release(adp.value)
            finally:
                _release(xdev)

            try:
                d1 = _qi(self.device, IID_IDXGIDevice1)

                _call(d1, _DEV1_SET_MAX_LATENCY, ctypes.c_long, ctypes.c_uint)(1)
                _release(d1)
            except OSError:
                pass

            self.gl_dev = self.wgl_open(ctypes.c_void_p(self.device))

            if not self.gl_dev:
                raise OSError("wglDXOpenDeviceNV failed")

        def _wgl(self) -> None:
            ctx = self.gl.ctx
            h, p, i, b = ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, W.BOOL

            def get(name, restype, *args):
                ptr = ctx.getProcAddress(name.encode())

                if not ptr:
                    raise RuntimeError(f"no {name} (WGL_NV_DX_interop2)")

                return _FN(restype, *args)(int(ptr))

            ext = ""

            try:
                es = get("wglGetExtensionsStringARB", ctypes.c_char_p, h)
                cur = ctypes.windll.opengl32.wglGetCurrentDC
                cur.restype = ctypes.c_void_p
                ext = (es(cur()) or b"").decode()
            except Exception:                                # noqa: BLE001
                pass

            if "WGL_NV_DX_interop2" not in ext:
                raise RuntimeError("this GL driver has no WGL_NV_DX_interop2")

            self.wgl_open = get("wglDXOpenDeviceNV", h, p)
            self.wgl_close = get("wglDXCloseDeviceNV", b, h)
            self.wgl_register = get("wglDXRegisterObjectNV", h, h, p, ctypes.c_uint, ctypes.c_uint,
                                    ctypes.c_uint)
            self.wgl_unregister = get("wglDXUnregisterObjectNV", b, h, h)
            self.wgl_lock = get("wglDXLockObjectsNV", b, h, i, ctypes.POINTER(h))
            self.wgl_unlock = get("wglDXUnlockObjectsNV", b, h, i, ctypes.POINTER(h))

        def _pick_adapter(self, dxgi) -> int:
            """The DXGI adapter GL is drawing on (a hybrid laptop has two): by LUID where the GL
            driver tells it, else by the PCI vendor in GL_VENDOR; 0 for the default."""
            want_luid = self.gl.luid()
            vendor = self.gl.string(GL_VENDOR).lower()
            want_vendor = (0x10DE if "nvidia" in vendor else 0x1002 if ("amd" in vendor or "ati" in vendor)
                           else 0x8086 if "intel" in vendor else None)
            make = dxgi.CreateDXGIFactory1
            make.restype = ctypes.c_long
            make.argtypes = [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
            fac = ctypes.c_void_p()

            if make(ctypes.byref(IID_IDXGIFactory1), ctypes.byref(fac)) < 0:
                return 0

            best = 0

            try:
                enum = _call(fac.value, _FAC1_ENUM_ADAPTERS1, ctypes.c_long, ctypes.c_uint,
                             ctypes.POINTER(ctypes.c_void_p))

                for n in range(16):
                    a = ctypes.c_void_p()

                    if enum(n, ctypes.byref(a)) < 0:
                        break

                    desc = _AdapterDesc1()

                    _call(a.value, _ADAPTER1_GET_DESC1, ctypes.c_long, ctypes.POINTER(_AdapterDesc1))(
                        ctypes.byref(desc))

                    luid = bytes(ctypes.string_at(ctypes.addressof(desc.AdapterLuid), 8))
                    soft = bool(desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE)
                    hit = (not soft and (luid == want_luid if want_luid
                                         else want_vendor is not None and desc.VendorId == want_vendor))

                    if hit and not best:
                        best, self.adapter_name = a.value, desc.Description

                        continue

                    _release(a.value)
            finally:
                _release(fac.value)

            return best

        def ensure(self, w: int, h: int) -> bool:
            """Swap chain and shared texture at w x h; True when they were (re)made."""
            if (w, h) == self.size and self.swap:
                return False

            self._drop_share()
            _release(self.back)

            self.back = 0

            if not self.swap:
                desc = _SwapChainDesc1(Width=w, Height=h, Format=DXGI_FORMAT_B8G8R8A8_UNORM,
                                       SampleDesc=_SampleDesc(1, 0),
                                       BufferUsage=DXGI_USAGE_RENDER_TARGET_OUTPUT, BufferCount=2,
                                       Scaling=DXGI_SCALING_STRETCH,
                                       SwapEffect=DXGI_SWAP_EFFECT_FLIP_DISCARD, AlphaMode=0, Flags=0)
                make = _call(self.factory, _FAC2_CREATE_FOR_HWND, ctypes.c_long, ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.POINTER(_SwapChainDesc1), ctypes.c_void_p,
                             ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))
                sc = ctypes.c_void_p()
                hr = make(self.device, ctypes.c_void_p(self.hwnd), ctypes.byref(desc), None, None,
                          ctypes.byref(sc))

                if hr < 0:                          # before Windows 10: no FLIP_DISCARD
                    desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_SEQUENTIAL

                    _check(make(self.device, ctypes.c_void_p(self.hwnd), ctypes.byref(desc), None,
                                None, ctypes.byref(sc)), "CreateSwapChainForHwnd")

                self.swap = sc.value

                _call(self.factory, _FAC_MAKE_ASSOC, ctypes.c_long, ctypes.c_void_p, ctypes.c_uint)(
                    ctypes.c_void_p(self.hwnd), DXGI_MWA_NO_ALT_ENTER | DXGI_MWA_NO_WINDOW_CHANGES)
            else:
                _check(_call(self.swap, _SC_RESIZE, ctypes.c_long, ctypes.c_uint, ctypes.c_uint,
                             ctypes.c_uint, ctypes.c_uint, ctypes.c_uint)(0, w, h, 0, 0), "ResizeBuffers")

            back = ctypes.c_void_p()

            _check(_call(self.swap, _SC_GET_BUFFER, ctypes.c_long, ctypes.c_uint, ctypes.POINTER(_GUID),
                         ctypes.POINTER(ctypes.c_void_p))(0, ctypes.byref(IID_ID3D11Texture2D),
                                                          ctypes.byref(back)), "GetBuffer")

            self.back = back.value

            self._make_share(w, h)

            self.size = (w, h)

            return True

        def _make_share(self, w: int, h: int) -> None:
            gl = self.gl
            last = None

            for misc in ((self.misc,) if self.misc else (0, D3D11_RESOURCE_MISC_SHARED)):
                desc = _Texture2DDesc(Width=w, Height=h, MipLevels=1, ArraySize=1,
                                      Format=DXGI_FORMAT_B8G8R8A8_UNORM, SampleDesc=_SampleDesc(1, 0),
                                      Usage=0, BindFlags=D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE,
                                      CPUAccessFlags=0, MiscFlags=misc)
                tex = ctypes.c_void_p()

                _check(_call(self.device, _D3D_CREATE_TEX2D, ctypes.c_long, ctypes.POINTER(_Texture2DDesc),
                             ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p))(
                    ctypes.byref(desc), None, ctypes.byref(tex)), "CreateTexture2D")

                rb = gl.gen(gl.GenRenderbuffers)
                obj = self.wgl_register(self.gl_dev, tex, rb, GL_RENDERBUFFER, WGL_ACCESS_WRITE_DISCARD_NV)

                if obj:
                    self.tex, self.rb, self.gl_obj, self.misc = tex.value, rb, obj, misc

                    break

                last = misc

                gl.DeleteRenderbuffers(1, ctypes.byref(ctypes.c_uint(rb)))
                _release(tex.value)
            else:
                raise OSError(f"wglDXRegisterObjectNV refused the shared texture (misc {last})")

            self.lock()

            self.fbo = gl.gen(gl.GenFramebuffers)

            gl.BindFramebuffer(GL_FRAMEBUFFER, self.fbo)
            gl.FramebufferRenderbuffer(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_RENDERBUFFER, self.rb)

            status = gl.CheckFramebufferStatus(GL_FRAMEBUFFER)

            gl.BindFramebuffer(GL_FRAMEBUFFER, 0)
            if status != GL_FRAMEBUFFER_COMPLETE:
                raise OSError(f"shared framebuffer incomplete: 0x{status:04X}")

        def _handle(self):
            return ctypes.c_void_p(self.gl_obj)

        def lock(self) -> None:
            if not self.locked and self.gl_obj:
                h = self._handle()

                if not self.wgl_lock(self.gl_dev, 1, ctypes.byref(h)):
                    raise OSError("wglDXLockObjectsNV failed")

                self.locked = True

        def unlock(self) -> None:
            if self.locked and self.gl_obj:
                h = self._handle()

                self.wgl_unlock(self.gl_dev, 1, ctypes.byref(h))

                self.locked = False

        def present(self) -> int:
            """The shared texture onto the back buffer, and up: Present's HRESULT."""
            self.unlock()
            _call(self.context, _CTX_COPY_RESOURCE, None, ctypes.c_void_p, ctypes.c_void_p)(
                self.back, self.tex)
            return _call(self.swap, _SC_PRESENT, ctypes.c_long, ctypes.c_uint, ctypes.c_uint)(0, 0)

        def stats(self):
            st = _FrameStats()
            hr = _call(self.swap, _SC_FRAME_STATS, ctypes.c_long, ctypes.POINTER(_FrameStats))(
                ctypes.byref(st))

            return st if hr >= 0 else None

        def _drop_share(self) -> None:
            gl = self.gl

            if self.gl_obj:
                self.unlock()
                self.wgl_unregister(self.gl_dev, self._handle())

                self.gl_obj = None

            if self.fbo:
                gl.DeleteFramebuffers(1, ctypes.byref(ctypes.c_uint(self.fbo)))

                self.fbo = 0

            if self.rb:
                gl.DeleteRenderbuffers(1, ctypes.byref(ctypes.c_uint(self.rb)))

                self.rb = 0

            _release(self.tex)

            self.tex = 0

        def close(self) -> None:
            try:
                self._drop_share()
            except Exception:                                # noqa: BLE001
                pass

            if self.gl_dev and self.wgl_close is not None:
                try:
                    self.wgl_close(self.gl_dev)
                except Exception:                            # noqa: BLE001
                    pass

                self.gl_dev = None

            for name in ("back", "swap", "factory", "context", "device"):
                _release(getattr(self, name, 0))
                setattr(self, name, 0)


class _Surface(QWindow):
    """The canvas's own native window: Qt never paints it."""

    def __init__(self, kind: str) -> None:
        super().__init__()

        st = QSurface.SurfaceType

        self.setSurfaceType(st.OpenGLSurface if kind == "glwindow"
                            else getattr(st, "Direct3DSurface", st.OpenGLSurface))

        fmt = QSurfaceFormat()

        fmt.setSamples(0)
        fmt.setDepthBufferSize(0)
        fmt.setStencilBufferSize(0)
        if GC.swap_unpaced():
            fmt.setSwapInterval(0)      # Windows: the vertical blank paces (as GpuCanvas)

        self.setFormat(fmt)
        self.setFlag(Qt.WindowType.WindowTransparentForInput, True)

        self.on_expose = None
        self.on_lost = None             # the native window is about to go (its top level is remade)
        self.on_made = None             # ... and Qt has made it again
        self.made = 0                   # times Qt has made the native window
        self.forward_to = None          # the widget under it, which mouse events belong to

    _MOUSE = (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
              QEvent.Type.MouseButtonDblClick)

    def event(self, ev) -> bool:                           # noqa: N802 (Qt name)
        """Mouse input that lands here anyway goes on to the widget under it, with its cursor:
        on Windows Qt picks the window under the mouse with ChildWindowFromPointEx, which
        passed over neither HTTRANSPARENT nor a disabled window -- hovers never reached the
        home page (2026-12-12) -- so WS_EX_TRANSPARENT is set too (DirectCanvas._start);
        this is for wherever a platform still sends them here."""
        to = self.forward_to
        t = ev.type()

        if t == QEvent.Type.PlatformSurface and self.on_lost is not None:
            try:
                gone = ev.surfaceEventType() == ev.SurfaceEventType.SurfaceAboutToBeDestroyed
            except Exception:                                 # noqa: BLE001
                gone = False

            if gone:
                self.on_lost()

        if t == QEvent.Type.PlatformSurface:
            try:
                made = ev.surfaceEventType() == ev.SurfaceEventType.SurfaceCreated
            except Exception:                                 # noqa: BLE001
                made = False

            if made:
                self.made += 1
                if self.on_made is not None:
                    self.on_made()

        if to is not None and t in self._MOUSE:
            QApplication.sendEvent(to, QMouseEvent(t, ev.position(), ev.globalPosition(), ev.button(),
                                                   ev.buttons(), ev.modifiers()))
            if t == QEvent.Type.MouseMove:
                self.setCursor(to.cursor())

            return True

        if to is not None and t == QEvent.Type.Wheel:
            QApplication.sendEvent(to, QWheelEvent(ev.position(), ev.globalPosition(), ev.pixelDelta(),
                                                   ev.angleDelta(), ev.buttons(), ev.modifiers(),
                                                   ev.phase(), ev.inverted()))
            return True

        if to is not None and t == QEvent.Type.Leave:
            QApplication.sendEvent(to, QEvent(QEvent.Type.Leave))
            return True

        return super().event(ev)

    def exposeEvent(self, ev) -> None:                     # noqa: N802 (Qt name)
        """Qt paints nothing here: a frame is asked of the canvas, as Qt asks a
        QOpenGLWidget's paintGL -- a still picture (paused) would otherwise stay blank
        after the window is shown, uncovered or restored."""
        if self.isExposed() and self.on_expose is not None:
            self.on_expose()


class DirectCanvas(QWidget):
    """The GPU canvas with a presenter of its own (module notes): `kind` "dxgi" or
    "glwindow". `paint(p)` defaults to `view.paint_onto`."""

    failed = pyqtSignal()
    frameSwapped = pyqtSignal()

    def __init__(self, view, kind: str, held: bool = False, paint=None, owner=None,
                 log=None) -> None:
        super().__init__(view)
        if kind not in KINDS:
            raise ValueError(kind)

        self.kind = kind
        self.view = view
        self.paint = paint or view.paint_onto
        self.owner = owner or view
        self.log = log or (lambda ev, **kw: None)
        # Draw ahead (Windows' vertical-blank pacing) needs a swap that does not wait for the
        # display: DXGI's Present(0), and a GL window's swap at interval 0 on Windows. Where the
        # swap waits (Linux), the owner's draw-ahead-on-swap pacing runs instead, as for GpuCanvas.
        self.held = bool(held) and GC.swap_unpaced()
        self.held_failed = False
        self.shown = 0
        self.swapped_at = 0.0
        self.painted = 0
        self.why = ""
        self.stall_report = None        # callable(text): where a slow swap's findings go
        self._stalls: list[float] = []
        self.info: dict = {}
        self.stats = None                 # DXGI's frame statistics after the last present
        self._ahead = False
        self._full = True
        self._dead = False
        self._started = False
        self._pending = False
        self._gl_ctx = None
        self._swap = None
        self._offscreen = None
        self._gl: _Gl | None = None
        self._dx = None
        self._ms = None                   # QOpenGLFramebufferObject the frame is painted into
        self._ms_samples = None
        self._size = QSize()
        self._filter = None
        self._presents = 0
        self._first_present = 0.0
        self._first_count = None
        self._first_at = 0.0
        self._first_n = 0
        self._checked = False
        self._surface = _Surface(kind)
        self._surface.on_expose = self.update
        self._surface.on_lost = self._lost
        self._surface.on_made = self._made
        self._waiting = False             # lost the native window: start again once Qt remakes it
        self._surface.forward_to = view
        self._box = QWidget.createWindowContainer(self._surface, self)

        for w in (self, self._box):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._short = False               # stops a row short of the view (cover)

        view.installEventFilter(self)
        self.fit()
        self._box.setGeometry(self.rect())
        self.show()
        QTimer.singleShot(GC.PROBATION_MS, self._probation)

    # ------------------------------------------------------------------ the interface

    def update(self, *a) -> None:
        """A frame now (the next loop round, once however often asked): one drawn ahead is
        painted over, not shown."""
        self._ahead = False

        if not self._pending and not self._dead:
            self._pending = True

            QTimer.singleShot(0, self._frame_now)

    def repaint(self, *a) -> None:
        self._ahead = False
        self._pending = False

        self._frame_now(force=True)

    def draw_ahead(self) -> bool:
        """Paint the next frame now for present() to show (held only); the GPU is set going on
        it at once. False where it could not be: the caller paints the usual way."""
        if not self.held or not self._ready():
            return False

        try:
            self._draw()
            self._gl.Flush()
        except Exception as e:                                # noqa: BLE001
            self._fail(f"{LABEL[self.kind]} drawing failed: {e}")
            return False

        self._ahead = True

        return True

    def present(self) -> bool:
        """Show the frame drawn ahead, now. False when there is none to show."""
        if not (self.held and self._ahead) or self._dead:
            return False

        if not self._fits():
            self._ahead = False

            return False

        self._ahead = False

        return self._put()

    def has_ahead(self) -> bool:
        return self.held and self._ahead

    def grabFramebuffer(self):                                # noqa: N802 (Qt name)
        """The last frame, as an image (snapshots, the perf harness)."""
        from PyQt6.QtGui import QImage

        if not self._ready():
            return QImage()

        if not self._ahead or not self._fits():
            self._draw()
        elif not self._make_current():
            return QImage()

        img = self._ms.toImage()

        if self.kind == "dxgi":                               # painted flipped: see _draw
            img = img.mirrored(False, True)

        return img

    def close_gpu(self) -> None:
        """Let go of everything, in reverse; the canvas is about to go."""
        if self._dead:
            return

        self._dead = True

        self._let_go()

    def _lost(self) -> None:
        """The native window is about to be destroyed -- Qt remakes the top-level window when
        its flags change ("Always on top", 2026-12-12: the picture stopped and the frame went
        to the basic style) -- so let go of what is tied to it and start again, on a fresh
        window, at the next frame."""
        if self._dead or not self._started:
            return

        self._let_go()

        self._started = False
        self._ahead = False
        self._full = True
        self._presents = 0
        self._first_present = 0.0
        self._first_count = None
        self._first_n = 0
        self._checked = False
        self._waiting = True

        self.log("direct-lost", kind=self.kind)
        QTimer.singleShot(2000, self._still_waiting)

    def _still_waiting(self) -> None:
        if self._waiting and not self._dead and self.isVisible():
            self._fail(f"{LABEL[self.kind]}: its window was not made again")

    def _made(self) -> None:
        """Qt has made the native window again (after _lost): start on it at the next frame.
        Not before -- create() on a window whose parent is being remade made a separate,
        hidden top-level window, and frames went there at 4-25 fps (2026-12-12)."""
        if self._waiting and not self._dead:
            self._waiting = False

            self.log("direct-restart", kind=self.kind)
            QTimer.singleShot(0, self.update)

    def _let_go(self) -> None:
        if self._filter is not None:
            app = QApplication.instance()

            if app is not None:
                app.removeNativeEventFilter(self._filter)

            self._filter = None

        try:
            if self._gl_ctx is not None:
                self._make_current()
                if self._dx is not None:
                    self._dx.close()

                self._ms = None

                self._gl_ctx.doneCurrent()
        except Exception:                                     # noqa: BLE001
            pass

        self._dx = None
        self._gl = None
        self._gl_ctx = None
        self._offscreen = None

    def cover(self) -> QRect:
        """The canvas's place on the view: all of it, less the bottom row where a GL window on
        Windows would fill a screen (screen_row.py). DXGI's presents go by DWM either way."""
        r = self.view.rect()

        if WIN and self.kind == "glwindow" and r.height() > 1 and SR.fills_a_screen(self.view):
            r.setHeight(r.height() - 1)

        return r

    def fit(self) -> None:
        """Onto the view, as it is now."""
        r = self.cover()
        short = r != self.view.rect()

        if short != self._short:
            self._short = short

            self.log("direct-short", on=short, w=r.width(), h=r.height())

        self.setGeometry(r)

    # ------------------------------------------------------------------ inside

    def eventFilter(self, obj, ev) -> bool:                   # noqa: N802 (Qt name)
        if obj is self.view and ev.type() in SR.REFIT:
            self.fit()

        return False

    def resizeEvent(self, ev) -> None:                        # noqa: N802 (Qt name)
        super().resizeEvent(ev)
        self._box.setGeometry(self.rect())

        self._full = True

        self.update()

    def _ready(self) -> bool:
        """Started, starting it the first time the native window is there."""
        if self._dead:
            return False

        if self._started:
            return True

        if not self.isVisible() or self._waiting:
            return False

        try:
            self._start()
        except Exception as e:                                # noqa: BLE001
            self._fail(f"{LABEL[self.kind]} did not start: {e}")
            return False

        return True

    def _start(self) -> None:
        if forced_fail(self.kind):
            raise RuntimeError("failed on purpose (MILD_PRESENT_FAIL)")

        if QOpenGLFramebufferObject is None:
            raise RuntimeError("no QtOpenGL")

        self._surface.create()

        ctx = QOpenGLContext(self)
        fmt = QSurfaceFormat()

        fmt.setDepthBufferSize(0)
        fmt.setStencilBufferSize(0)
        if GC.swap_unpaced():
            fmt.setSwapInterval(0)

        ctx.setFormat(fmt)
        if not ctx.create():
            raise RuntimeError("no GL context")

        self._gl_ctx = ctx

        if self.kind == "dxgi":
            off = QOffscreenSurface(self.screen())

            off.setFormat(ctx.format())
            off.create()

            self._offscreen = off

        if not self._make_current():
            raise RuntimeError("GL context would not be made current")

        self._gl = _Gl(ctx)
        self._swap = _native_swap() if self.kind == "glwindow" else None

        global _WATCH
        if _WATCH is None:
            _WATCH = _SwapWatch()

        self.info = {"kind": self.kind, "vendor": self._gl.string(GL_VENDOR),
                     "renderer": self._gl.string(GL_RENDERER),
                     "version": self._gl.string(GL_VERSION)}

        if self.kind == "dxgi":
            if not WIN:
                raise RuntimeError("DXGI is Windows only")

            hwnd = int(self._surface.winId())
            self._dx = _Dxgi(self._gl, hwnd, self.log)
            self.info["adapter"] = self._dx.adapter_name
            self._filter = _HitThrough(hwnd)

            QApplication.instance().installNativeEventFilter(self._filter)
        elif WIN:
            hwnd = int(self._surface.winId())
            self._filter = _HitThrough(hwnd)

            QApplication.instance().installNativeEventFilter(self._filter)

        if WIN:
            self._pass_input()

        self._started = True

        self.log("direct", **self.info)
        if GC.ON_INIT[0] is not None:
            GC.ON_INIT[0]()

    def _pass_input(self) -> None:
        """Windows: input over the canvas's window goes to the window under it. Disabled, so the
        system's hit test passes it over; WS_EX_TRANSPARENT, so Qt's own pick of the window
        under the mouse (ChildWindowFromPointEx with CWP_SKIPTRANSPARENT) does too."""
        try:
            u = ctypes.windll.user32
            hwnd = ctypes.c_void_p(int(self._surface.winId()))
            get = getattr(u, "GetWindowLongPtrW", None) or u.GetWindowLongW
            put = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
            get.restype = put.restype = ctypes.c_ssize_t
            get.argtypes = [ctypes.c_void_p, ctypes.c_int]
            put.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]

            put(hwnd, -20, get(hwnd, -20) | 0x20)               # GWL_EXSTYLE |= WS_EX_TRANSPARENT
            u.EnableWindow(hwnd, False)
        except Exception:                                     # noqa: BLE001
            pass

    def _make_current(self) -> bool:
        surf = self._offscreen if self.kind == "dxgi" else self._surface

        return bool(self._gl_ctx.makeCurrent(surf))

    def _pixel_size(self) -> QSize:
        if WIN:
            from ctypes import wintypes as W2

            r = W2.RECT()

            if ctypes.windll.user32.GetClientRect(ctypes.c_void_p(int(self._surface.winId())),
                                                  ctypes.byref(r)):
                return QSize(max(1, r.right - r.left), max(1, r.bottom - r.top))

        dpr = self._surface.devicePixelRatio()

        return QSize(max(1, round(self._surface.width() * dpr)),
                     max(1, round(self._surface.height() * dpr)))

    def _fits(self) -> bool:
        return self._size == self._pixel_size()

    def _draw(self) -> None:
        """Paint the frame into `_ms` (multisampled where GC.SAMPLES asks) and, for DXGI,
        resolve it into the shared texture -- painted upside down there, since GL's rows run
        bottom-up and D3D's top-down: no pass to turn it."""
        if not self._make_current():
            raise RuntimeError("GL context lost")

        size = self._pixel_size()
        samples = GC.SAMPLES

        if self._ms is None or self._size != size or self._ms_samples != samples:
            fmt = QOpenGLFramebufferObjectFormat()

            fmt.setAttachment(QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
            if samples:
                fmt.setSamples(samples)

            self._ms = QOpenGLFramebufferObject(size, fmt)
            self._ms_samples = samples
            self._full = True

        if self._dx is not None and self._dx.ensure(size.width(), size.height()):
            self._full = True

        self._size = size

        self._ms.bind()

        dev = QOpenGLPaintDevice(size)

        dev.setDevicePixelRatio(self._surface.devicePixelRatio() if not WIN
                                else self.devicePixelRatioF())
        if self.kind == "dxgi":
            dev.setPaintFlipped(True)

        p = QPainter(dev)

        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        p.fillRect(self.rect(), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        try:
            self.paint(p)
        except Exception:                                     # noqa: BLE001
            # The frame's own error, reported as from a paint; not the presenter's.
            sys.excepthook(*sys.exc_info())

        if p.isActive():
            p.end()

        self.painted += 1

        self._full = False

        if self._dx is not None:
            self._dx.lock()
            self._gl.blit(self._ms.handle(), self._dx.fbo, size.width(), size.height())
            self._gl.BindFramebuffer(GL_FRAMEBUFFER, 0)

    def _put(self) -> bool:
        """The frame drawn up: DXGI's present, or the GL window's swap."""
        began = time.perf_counter()

        try:
            if self._dx is not None:
                hr = self._dx.present()

                if hr < 0:
                    raise OSError(f"Present failed: 0x{hr & 0xFFFFFFFF:08X}")
            else:
                if not self._surface.isExposed():
                    return False                # nothing to swap onto yet; not a failure

                if not self._make_current():
                    raise RuntimeError("GL context lost")

                w, h = self._size.width(), self._size.height()

                self._gl.blit(self._ms.handle(), self._gl_ctx.defaultFramebufferObject(), w, h)

                watch = _WATCH

                if watch is not None:
                    watch.start()

                try:
                    if self._swap is not None:
                        self._swap(self._gl_ctx, self._surface)
                    else:
                        self._gl_ctx.swapBuffers(self._surface)
                finally:
                    if watch is not None:
                        watch.began = 0.0
        except Exception as e:                                # noqa: BLE001
            self._fail(f"{LABEL[self.kind]} presenting failed: {e}")
            return False

        self.swapped_at = time.perf_counter()

        self.shown += 1
        self._presents += 1

        took = self.swapped_at - began

        if took > STALL_S and self._showing():
            self._stalls = [t for t in self._stalls if self.swapped_at - t < STALL_WINDOW_S]

            self._stalls.append(self.swapped_at)
            self._report_stall(took)
            if len(self._stalls) >= STALLS_TO_FAIL:
                self._fail(f"{LABEL[self.kind]} presenting froze {len(self._stalls)} times "
                           f"in {STALL_WINDOW_S / 60:.0f} min (last {took:.1f}s)")
                return False

        if self._dx is not None:
            self._after_dxgi()

        self.frameSwapped.emit()
        return True

    def _after_dxgi(self) -> None:
        st = self._dx.stats()
        self.stats = st

        if st is not None:
            try:
                from drawing import frame_trace as FTR

                if FTR.ON:
                    FTR.mark("dxstat", st.PresentCount, st.PresentRefreshCount, st.SyncRefreshCount,
                             st.SyncQPCTime)
            except Exception:                                 # noqa: BLE001
                pass

        if self._checked:
            return

        now = time.perf_counter()

        if self._first_present == 0.0:
            self._first_present = now

        if self._first_count is None and st is not None:
            # Counted from the first statistics: the first calls can come back empty.
            self._first_count, self._first_at, self._first_n = st.PresentCount, now, self._presents

        if self._first_count is None:
            if self._presents >= 4 * CHECK_PRESENTS and self._showing():
                self._checked = True

                self.log("direct-no-stats", kind=self.kind)

            return

        if (self._presents - self._first_n < CHECK_PRESENTS or now - self._first_at < CHECK_S
                or not self._showing()):
            return

        self._checked = True

        if st is None:
            self.log("direct-no-stats", kind=self.kind)
            return

        if st.PresentCount == self._first_count:
            self._fail("flip (DXGI) frames were drawn but none went up")
        else:
            self.log("direct-checked", kind=self.kind, present_count=st.PresentCount,
                     refresh=st.PresentRefreshCount)

    def _frame_now(self, force: bool = False) -> None:
        if not force and not self._pending:
            return

        self._pending = False

        if not self._ready():
            return

        try:
            self._draw()
        except Exception as e:                                # noqa: BLE001
            self._fail(f"{LABEL[self.kind]} drawing failed: {e}")
            return

        self._put()

    def _report_stall(self, took: float) -> None:
        """A slow swap: logged, and what it waited on (_SwapWatch) to stall_report."""
        self.log("swap-stall", kind=self.kind, s=round(took, 2), n=len(self._stalls))
        if self.stall_report is None:
            return

        try:
            text = _WATCH.report(took) if _WATCH is not None else f"swap took {took:.2f}s"

            self.stall_report(f"{LABEL[self.kind]}, stall {len(self._stalls)} of "
                              f"{STALLS_TO_FAIL}: {text}")
        except Exception as e:                                # noqa: BLE001
            self.log("swap-stall-report", why=repr(e)[:200])

    def _fail(self, why: str) -> None:
        if self._dead:
            return

        self.why = why

        self.log("direct-failed", kind=self.kind, why=why[:300])
        self.close_gpu()
        QTimer.singleShot(0, self.failed.emit)

    def _showing(self) -> bool:
        showing = getattr(self.owner, "showing", None)

        if callable(showing):
            return showing()

        wh = self.view.window().windowHandle()

        return self.view.isVisible() and self.isVisible() and wh is not None and wh.isExposed()

    def _probation(self) -> None:
        if self.painted or self._dead or getattr(self.owner, "gl_canvas", None) is not self:
            return

        if not self._showing():
            QTimer.singleShot(GC.PROBATION_MS, self._probation)
            return

        self._fail(f"{LABEL[self.kind]} drawing did not start here")
