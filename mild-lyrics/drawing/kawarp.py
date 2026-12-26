"""Kawarp: a cover tinted, Kawase-blurred and domain-warped into a moving wall.

A port of Better Lyrics' Kawarp (MIT, see THIRD_PARTY_NOTICES.md) from its
WebGL shaders to numpy; notes in docs/notes/mild-lyrics/drawing/kawarp.md.
"""

from __future__ import annotations

import threading
from functools import lru_cache

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage

BLUR_SIZE = 128             # the blurred cover's side, as in Kawarp
BLUR_PASSES = 8
TINT = (0.157, 0.157, 0.235)
TINT_INTENSITY = 0.15
WARP = 1.0
SATURATION = 1.5
GRID = 128                  # the warp's longest side; filtered up to the window
SCALE = 1.0
# The settings rows' ranges. Kawarp's scale goes to 0.01, but below ~0.5 the
# window is mostly the clamped edge colour.
RANGES = {"passes": (0, 40), "warp": (0.0, 1.0), "saturation": (0.0, 3.0), "scale": (0.5, 4.0)}


def look(passes=BLUR_PASSES, warp=WARP, saturation=SATURATION, scale=SCALE,
         vignette=True) -> tuple:
    """(passes, warp, saturation, scale) clamped to RANGES, and whether the corners are
    darkened; what a frame is built with."""
    c = lambda k, x: min(RANGES[k][1], max(RANGES[k][0], x))   # noqa: E731

    return (int(c("passes", round(passes))), float(c("warp", warp)),
            float(c("saturation", saturation)), float(c("scale", scale)), bool(vignette))


@lru_cache(maxsize=1)
def usable() -> str:
    """"" when the wall can be built here, else why not (asked once)."""
    try:
        import numpy  # noqa: F401
    except Exception:                                       # noqa: BLE001
        return "needs numpy"

    return ""


def _rgb(img: QImage, w: int, h: int):
    import numpy as np

    img = img.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                     Qt.TransformationMode.SmoothTransformation
                     ).convertToFormat(QImage.Format.Format_RGB888)
    bpl = img.bytesPerLine()
    raw = np.frombuffer(img.constBits().asarray(img.sizeInBytes()), np.uint8)

    return raw.reshape(h, bpl)[:, :w * 3].reshape(h, w, 3).astype(np.float32) / 255.0


def prepare(img: QImage, passes: int = BLUR_PASSES):
    """The cover as Kawarp warps it: 128px, dark parts tinted, blurred."""
    import numpy as np

    c = _rgb(img, BLUR_SIZE, BLUR_SIZE)
    luma = c @ np.array([0.299, 0.587, 0.114], np.float32)
    k = np.clip(luma / 0.5, 0.0, 1.0)
    dark = (1.0 - k * k * (3.0 - 2.0 * k))[..., None] * TINT_INTENSITY
    c = c + (np.array(TINT, np.float32) - c) * dark
    n = BLUR_SIZE

    for i in range(passes):
        # Four bilinear taps at +-(i+0.5) texels: each the mean of a 2x2 block.
        q = np.pad(c, ((i + 1, i + 1), (i + 1, i + 1), (0, 0)), mode="edge")
        a = (q[:-1, :-1] + q[1:, :-1] + q[:-1, 1:] + q[1:, 1:]) * 0.25
        f = 2 * i + 1
        c = (a[:n, :n] + a[f:f + n, :n] + a[:n, f:f + n] + a[f:f + n, f:f + n]) * 0.25

    return c


def _snoise(vx, vy):
    """Ashima's 2D simplex noise, as in Kawarp's warp shader."""
    import numpy as np

    c0, c1, c2, c3 = 0.211324865405187, 0.366025403784439, -0.577350269189626, 0.024390243902439
    m289 = lambda x: x - np.floor(x * (1.0 / 289.0)) * 289.0      # noqa: E731
    perm = lambda x: m289((x * 34.0 + 1.0) * x)                    # noqa: E731
    s = (vx + vy) * c1
    ix, iy = np.floor(vx + s), np.floor(vy + s)
    t = (ix + iy) * c0
    x0, y0 = vx - ix + t, vy - iy + t
    i1x = (x0 > y0).astype(vx.dtype)
    i1y = 1.0 - i1x
    x1, y1 = x0 + c0 - i1x, y0 + c0 - i1y
    x2, y2 = x0 + c2, y0 + c2
    ix, iy = m289(ix), m289(iy)
    out = 0.0

    for cx, cy, ox, oy in ((x0, y0, 0.0, 0.0), (x1, y1, i1x, i1y), (x2, y2, 1.0, 1.0)):
        p = perm(perm(iy + oy) + ix + ox)
        m = np.maximum(0.5 - (cx * cx + cy * cy), 0.0)
        m = m * m
        m = m * m
        x = 2.0 * (p * c3 - np.floor(p * c3)) - 1.0
        h = np.abs(x) - 0.5
        a0 = x - np.floor(x + 0.5)
        m = m * (1.79284291400159 - 0.85373472095314 * (a0 * a0 + h * h))
        out = out + m * (a0 * cx + h * cy)

    return 130.0 * out


def grid(W: int, H: int, side: int = GRID) -> tuple[int, int]:
    """The warp's size for a W x H window: its shape, longest side `side`."""
    s = side / max(1, W, H)

    return max(2, round(W * s)), max(2, round(H * s))


def _grow(f, w: int, h: int):
    """A coarse field bilinearly grown to h x w, corners on pixel centres."""
    import numpy as np

    gh, gw = f.shape
    x = np.linspace(0.0, gw - 1.0, w)
    y = np.linspace(0.0, gh - 1.0, h)
    x0 = np.minimum(x.astype(np.intp), gw - 2)
    y0 = np.minimum(y.astype(np.intp), gh - 2)
    fx, fy = x - x0, (y - y0)[:, None]
    rows = f[y0] * (1.0 - fy) + f[y0 + 1] * fy

    return rows[:, x0] * (1.0 - fx) + rows[:, x0 + 1] * fx


def _span(n: int, at: int):
    """`at` points from the first of n pixel centres to the last, in 0..1."""
    import numpy as np

    return np.linspace(0.5 / n, 1.0 - 0.5 / n, at)


def _warp(u, v, t: float):
    """Kawarp's two-octave noise offsets at the points u x v."""
    import numpy as np

    uu, vv = np.meshgrid(u, v)
    big, mid = 0.35, 0.9
    nx = np.stack([uu * big + t, uu * big - 0.8 * t + 50.0,
                   uu * mid + 1.2 * t + 100.0, uu * mid - t])
    ny = np.stack([vv * big + 0.7 * t, vv * big + 0.5 * t + 50.0,
                   vv * mid - t, vv * mid + 1.1 * t + 100.0])
    n1, n2, n3, n4 = _snoise(nx, ny)

    return n1 * 0.65 + n3 * 0.35, n2 * 0.65 + n4 * 0.35


def render(tex, w: int, h: int, time: float, warp: float = WARP,
           saturation: float = SATURATION, scale: float = SCALE,
           coarse: int = 32, vignette: bool = True) -> QImage:
    """One frame, w x h, at `time` (seconds at speed 1), stretched like Kawarp.
    The noise is worked out `coarse` points across and grown (0: every pixel)."""
    import numpy as np

    t = time * 0.05
    u, v = _span(w, w), _span(h, h)
    # Kawarp's output pass zooms into the warped picture: the warp is looked
    # up at the zoomed point, clamped; the vignette stays on the window.
    zu = np.clip((u - 0.5) / scale + 0.5, 0.0, 1.0)
    zv = np.clip((v - 0.5) / scale + 0.5, 0.0, 1.0)

    if coarse and coarse < w:
        cw, ch = grid(w, h, coarse)
        du, dv = (_grow(f, w, h) for f in _warp(
            np.interp(_span(w, cw), u, zu), np.interp(_span(h, ch), v, zv), t))
    else:
        du, dv = _warp(zu, zv, t)

    uu, vv = np.meshgrid(zu, zv)
    cu, cv = uu - 0.5, vv - 0.5
    r = np.clip(np.sqrt(cu * cu + cv * cv) / 0.7, 0.0, 1.0)
    weight = (1.0 - r * r * (3.0 - 2.0 * r)) * warp
    su = np.clip(uu + du * weight, 0.0, 1.0)
    sv = np.clip(vv + dv * weight, 0.0, 1.0)
    n = tex.shape[0]
    px = np.clip(su * n - 0.5, 0.0, n - 1.0)
    py = np.clip(sv * n - 0.5, 0.0, n - 1.0)
    x0, y0 = np.floor(px).astype(np.intp), np.floor(py).astype(np.intp)
    x1, y1 = np.minimum(x0 + 1, n - 1), np.minimum(y0 + 1, n - 1)
    fx, fy = (px - x0)[..., None], (py - y0)[..., None]
    top = tex[y0, x0] * (1.0 - fx) + tex[y0, x1] * fx
    bot = tex[y1, x0] * (1.0 - fx) + tex[y1, x1] * fx
    c = top * (1.0 - fy) + bot * fy

    if vignette:
        ou, ov = np.meshgrid(u - 0.5, v - 0.5)
        c = c * (1.0 - (ou * ou + ov * ov) * 0.3)[..., None]

    grey = (c @ np.array([0.299, 0.587, 0.114]))[..., None]
    c = grey + (c - grey) * saturation
    px8 = np.ascontiguousarray((np.clip(c, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8))

    return QImage(px8.tobytes(), w, h, w * 3, QImage.Format.Format_RGB888).copy()


class Warper:
    """Frames built on a thread one period ahead, so the GUI thread only
    blits; a new cover, size or look waits for its first frame."""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._want = None               # (cover QImage, (sw, sh), look, time)
        self._got = None                # (cover QImage, (sw, sh), look, QImage)
        self._tex = None                # (cover QImage, passes, blurred array)
        self._thread = None

    def _frame(self, cover: QImage, size: tuple, lk: tuple, time: float) -> QImage:
        passes, warp, saturation, scale, vignette = lk

        if self._tex is None or self._tex[0] is not cover or self._tex[1] != passes:
            self._tex = (cover, passes, prepare(cover, passes))

        small = render(self._tex[2], *grid(*size), time, warp, saturation, scale,
                       vignette=vignette)

        return small.scaled(*size, Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation)

    def frame(self, cover: QImage, size: tuple, time: float, ahead: float,
              lk: tuple = None) -> QImage | None:
        """The wall at `time`, size px, and the one at time + ahead set going.
        Only the worker builds (it owns _tex); a miss waits for it."""
        lk = lk or look()

        with self._cv:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="kawarp", daemon=True)

                self._thread.start()

            got = self._got

            if got is None or got[0] is not cover or got[1] != size or got[2] != lk:
                while self._want is not None:
                    self._cv.wait()

                self._want = (cover, size, lk, time)

                self._cv.notify_all()
                while self._want is not None:
                    self._cv.wait()

                got = self._got

            if self._want is None:
                self._want = (cover, size, lk, time + ahead)

                self._cv.notify_all()

            return got[3]

    def let_go(self) -> None:
        """Drop the last frame, a window-sized picture, while the wall is not drawn; the next
        one waits for its first frame, as a new cover's does."""
        with self._cv:
            self._cv.wait_for(lambda: self._want is None, 0.1)     # the one ahead lands first

            self._got = None

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._want is None:
                    self._cv.wait()

                cover, size, lk, time = self._want

            try:
                img = self._frame(cover, size, lk, time)
            except Exception:                               # noqa: BLE001
                img = None              # always answer: frame() is waiting on it

            with self._cv:
                self._got, self._want = (cover, size, lk, img), None

                self._cv.notify_all()
