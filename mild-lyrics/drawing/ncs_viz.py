"""The NCS visualiser: a sheet of dots pushed about by drifting noise and held
inside a sphere whose size follows the loudness, with a glow -- after Konsl's
spicetify-visualizer (MIT), redrawn on the CPU with numpy for the visualiser
layer and the cover.

What is kept from the original: one scalar of fractal Perlin noise added to
both axes of a dot grid (the diagonal flow), a depth term from the same noise
that only matters to the length, the clamp to a sphere of radius 0.675..0.81
of the half-side with a feathered rim that gathers dots onto the edge, the
noise drifting by playback plus the loudness integral, and the glow taken as
max(blurred, sharp) in one colour.

What is changed to run in Python every frame: the noise is taken on a coarse
grid and spread bilinearly over the dot grid (it is smooth at this frequency),
each dot is splatted bilinearly with the light of its disc and clipped (the
original's MAX blend: a dot is full colour, a crowd of them no brighter), and
the glow is two box passes at half size (close to its Gaussian), spread back up
bilinearly. The loudness curve is the original's: each segment rises from its
start loudness to its peak at loudness_max_time and falls to the next one's
start, sampled as a 0.15s moving average, and the drift is half the playback
time plus that curve's integral.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
from collections import deque

try:
    import numpy as np
except Exception:                                   # noqa: BLE001
    np = None

NOISE_GRID = 40          # noise samples a side, spread over the dot grid
NOISE_FREQ = 4.0         # uNoiseFrequency
NOISE_AMP = 0.32 * 0.9   # uNoiseAmplitude
OCTAVES = 3
GAIN = 0.5
LACUNARITY = 1.5
SPACING = 0.9            # uDotSpacing: the grid's span in half-sides
DRIFT = 0.75             # (0.5 * progress + loudness integral) * 75 * 0.01
SIDE_MAX = 640           # the square is drawn at most this many pixels a side
DOTS = 322               # uDotCount: dots a side, at full size
DOTS_MAX = 260           # at most this many a side here: the rim is solid either way


def usable() -> bool:
    return np is not None


class Perlin3:
    """Improved Perlin noise in three dimensions, vectorised, seeded per song."""

    GRAD = None

    def __init__(self, seed: int) -> None:
        rng = np.random.default_rng(seed & 0xFFFFFFFF)
        p = rng.permutation(256).astype(np.int32)
        self.p = np.concatenate([p, p])
        self._planes = None         # (the grid's x, zi, plane zi, plane zi + 1), the last asked for

        if Perlin3.GRAD is None:
            Perlin3.GRAD = np.array(
                [[1, 1, 0], [-1, 1, 0], [1, -1, 0], [-1, -1, 0],
                 [1, 0, 1], [-1, 0, 1], [1, 0, -1], [-1, 0, -1],
                 [0, 1, 1], [0, -1, 1], [0, 1, -1], [0, -1, -1],
                 [1, 1, 0], [0, -1, 1], [-1, 1, 0], [0, -1, -1]],
                dtype=np.float32)

    @staticmethod
    def _fade(t):
        return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)

    def __call__(self, x, y, z: float):
        """Noise at the points (x, y) on the plane z; about -1..1.

        Each corner's part is grad . (xf - dx, yf - dy) plus grad_z times
        (zf - dz), and the x-y blend is linear in it, so for a fixed grid and
        whole step of z the two z-planes' blends are kept (`plane`) and a
        frame is only their mix: the hashing is redone once per step."""
        zi = int(math.floor(z))
        zf = z - zi
        held = self._planes

        if held is None or held[0] is not x or held[1] != zi:
            held = self._planes = (x, zi, self._plane(x, y, zi), self._plane(x, y, zi + 1))

        (a0, g0), (a1, g1) = held[2:]
        w = self._fade(zf)
        n0 = a0 + g0 * zf
        n1 = a1 + g1 * (zf - 1.0)

        return n0 + w * (n1 - n0)

    def _plane(self, x, y, zi: int):
        """On the z-plane zi: the x-y blend of the corners' grad . (xf, yf)
        parts, and of their grad_z."""
        xi = np.floor(x).astype(np.int32)
        yi = np.floor(y).astype(np.int32)
        xf, yf = x - xi, y - yi

        xi &= 255
        yi &= 255
        zi &= 255

        u, v = self._fade(xf), self._fade(yf)
        p, g = self.p, self.GRAD

        def corner(dx, dy):
            gr = g[p[p[p[xi + dx] + yi + dy] + zi] & 15]

            return gr[..., 0] * (xf - dx) + gr[..., 1] * (yf - dy), gr[..., 2]

        (a00, z00), (a10, z10) = corner(0, 0), corner(1, 0)
        (a01, z01), (a11, z11) = corner(0, 1), corner(1, 1)
        a_lo, a_hi = a00 + u * (a10 - a00), a01 + u * (a11 - a01)
        z_lo, z_hi = z00 + u * (z10 - z00), z01 + u * (z11 - z01)

        return ((a_lo + v * (a_hi - a_lo)).astype(np.float32),
                (z_lo + v * (z_hi - z_lo)).astype(np.float32))


def _box(a, r: int, axis: int):
    """A running mean of width 2r+1 along `axis`, edges held."""
    if r <= 0:
        return a

    pad = [(0, 0), (0, 0)]
    pad[axis] = (r + 1, r)
    c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float32)
    n = a.shape[axis]
    hi = [slice(None), slice(None)]
    lo = [slice(None), slice(None)]
    hi[axis] = slice(2 * r + 1, 2 * r + 1 + n)
    lo[axis] = slice(0, n)

    return (c[tuple(hi)] - c[tuple(lo)]) / float(2 * r + 1)


class NCS:
    """One song's NCS picture. `frame` returns its light as (sharp, glow):
    uint8 arrays (0..255), the dots side x side and their glow a quarter of
    that, for the caller to lay together and colour; or None."""

    def __init__(self) -> None:
        self.seed = None
        self.noise = None
        self.offset = 0.0
        self.amp = 0.0
        self._grid = {}             # kind -> {size: its arrays}

    def _sized(self, kind: str, size, make):
        """The arrays of `kind` for `size`, from `make` on first use. The last two sizes are kept
        (the wall's and the cover's): a window being resized passes through hundreds."""
        held = self._grid.setdefault(kind, {})

        if size not in held:
            if len(held) >= 2:
                del held[next(iter(held))]

            held[size] = make()

        return held[size]

    def reset(self, seed: int) -> None:
        if seed != self.seed:
            self.seed = seed
            self.noise = [Perlin3(seed + k) for k in range(OCTAVES)]
            self.offset = 0.0

    def place(self, offset: float, amp: float) -> None:
        """Set the frame's noise offset and amplitude (see Curve)."""
        self.offset = offset
        self.amp = max(0.0, min(1.0, amp))

    def _field(self, n: int):
        """The fractal noise over the dot grid, n x n."""
        g = NOISE_GRID

        if ("uv", g) not in self._grid:
            u = np.linspace(0.0, 1.0, g, dtype=np.float32)
            self._grid[("uv", g)] = np.meshgrid(u, u)

        ux, uy = self._grid[("uv", g)]
        total = np.zeros((g, g), dtype=np.float32)
        freq, amp, bound = NOISE_FREQ, 1.0, 0.0

        for k, nz in enumerate(self.noise):
            ck = ("oct", g, k)

            if ck not in self._grid:
                self._grid[ck] = (ux * freq, uy * freq)

            gx, gy = self._grid[ck]

            total += amp * nz(gx, gy, self.offset * (freq / NOISE_FREQ))
            bound += amp
            freq *= LACUNARITY
            amp *= GAIN

        total /= bound

        m, mt = self._sized("up", n, lambda: self._spread(g, n))

        return m @ total @ mt

    @staticmethod
    def _spread(g: int, n: int):
        """Bilinear spreading from g to n samples as one matrix a side: two small products."""
        t = np.linspace(0.0, g - 1.0, n)
        i0 = np.minimum(np.floor(t).astype(np.int32), g - 2)
        f = t - i0
        m = np.zeros((n, g), dtype=np.float32)
        m[np.arange(n), i0] = 1.0 - f

        m[np.arange(n), i0 + 1] += f

        return m, np.ascontiguousarray(m.T)

    @staticmethod
    def _dots(n: int):
        """Where each of the n x n dots rests, before the noise moves it."""
        u = np.linspace(0.0, 1.0, n, dtype=np.float32)
        gx, gy = np.meshgrid(u, u)

        return gx * SPACING - SPACING / 2, gy * SPACING - SPACING / 2

    def frame(self, side: int):
        if self.noise is None or side < 8:
            return None

        side = min(int(side), SIDE_MAX)
        # The original's spacing: 322 dots over 0.9 of the half-side, under a
        # pixel apart at 600px. Fewer on a small square, the same spacing.
        n = max(64, min(DOTS_MAX, int(DOTS * side / 640.0)))
        amp = self.amp
        noise = self._field(n) * NOISE_AMP
        bx, by = self._sized("dots", n, lambda: self._dots(n))
        x = bx + noise
        y = by + noise
        z = (noise + 0.5 * NOISE_AMP) * amp * 0.4
        radius = 0.75 * 0.9 + (0.9 - 0.75 * 0.9) * amp
        feather = (amp + 3.0) ** 2 * (45.0 / 1568.0)
        d = np.sqrt(x * x + y * y + z * z) + 1e-6
        dc = np.minimum(radius, d)
        fr = radius - feather
        fs = 1.0 - np.clip((dc - fr) / feather, 0.0, 1.0)
        k = dc / d * (fs * (radius / dc - 1.0) + 1.0)
        x = x * k
        y = -y * k

        # Splat each dot over its four nearest pixels: it glides, not hops.
        half = side * 0.5
        px = x.ravel()

        px *= half
        px += half - 0.5

        py = y.ravel()

        py *= half
        py += half - 0.5
        np.clip(px, 0.0, side - 1.001, out=px)
        np.clip(py, 0.0, side - 1.001, out=py)

        x0 = px.astype(np.int32)
        y0 = py.astype(np.int32)
        fx = px - x0
        fy = py - y0
        # A dot's light is its disc: radius 0.9/322 of the half-side at 322 a
        # side (uDotRadius), and as wide on a smaller grid's spacing. Clipped
        # at 1, as the MAX blend leaves it: one dot full, a crowd no brighter.
        r_px = max(0.5, 0.9 / n * half)
        light = np.float32(255.0 * (math.pi * r_px * r_px + 0.35))
        # Into buffers kept per size, the light folded into the weights (a quarter
        # of the multiplies of scaling the picture), bincount's own index type and
        # float64 weights so it converts nothing: 10.2 -> 7.7 ms at 640 (12-12),
        # the picture bit for bit the same.
        dots = len(px)
        idx, wgt, out = self._sized("splat", side, lambda: (
            np.empty(4 * dots, np.intp), np.empty(4 * dots, np.float64),
            np.empty(side * side, np.uint8)))
        at = idx[:dots]

        np.multiply(y0, side, out=at)
        at += x0
        np.add(at, 1, out=idx[dots:2 * dots])
        np.add(at, side, out=idx[2 * dots:3 * dots])
        np.add(at, side + 1, out=idx[3 * dots:])

        gx = 1.0 - fx
        gy = 1.0 - fy

        gx *= light
        fx *= light
        np.multiply(gx, gy, out=wgt[:dots])
        np.multiply(fx, gy, out=wgt[dots:2 * dots])
        np.multiply(gx, fy, out=wgt[2 * dots:3 * dots])
        np.multiply(fx, fy, out=wgt[3 * dots:])

        img = np.bincount(idx, weights=wgt, minlength=side * side)

        np.minimum(img, 255.0, out=img)
        np.copyto(out, img, casting="unsafe")

        sharp = out.reshape(side, side).copy()
        # The glow (radius 0.01 of the side) from the same dots counted at a
        # quarter size, where a blur is cheap; the caller spreads it back up
        # smoothly and lays the sharp dots over it.
        q = max(8, side // 4)
        qi = (np.minimum((py * (q / side)).astype(np.int32), q - 1) * q
              + np.minimum((px * (q / side)).astype(np.int32), q - 1))
        cnt = np.bincount(qi, minlength=q * q).astype(np.float32).reshape(q, q)

        cnt *= (math.pi * r_px * r_px + 0.35) / 16.0
        np.minimum(cnt, 1.0, out=cnt)

        r = max(1, int(round(0.01 * q * 1.2)))
        glow = _box(_box(cnt, r, 1), r, 0)
        glow = _box(_box(glow, r, 1), r, 0)

        glow *= 255.0 * 1.5
        np.minimum(glow, 255.0, out=glow)
        return sharp, glow.astype(np.uint8)


_UP: dict = {}


def _upscale(a, n: int):
    """`a` (q x q) bilinearly to n x n, pixel centres aligned: what Qt's smooth
    drawImage of a q-square picture into an n-square does. Weights kept per size."""
    q = a.shape[0]
    key = (q, n)

    if key not in _UP:
        s = (np.arange(n, dtype=np.float32) + 0.5) * (q / n) - 0.5

        np.clip(s, 0.0, q - 1.0, out=s)

        i0 = s.astype(np.int32)
        i1 = np.minimum(i0 + 1, q - 1)
        f = (s - i0).astype(np.float32)

        if len(_UP) > 8:
            _UP.clear()

        _UP[key] = (i0, i1, f)

    i0, i1, f = _UP[key]
    a = a.astype(np.float32)
    rows = a[i0] * (1.0 - f)[:, None] + a[i1] * f[:, None]

    return rows[:, i0] * (1.0 - f) + rows[:, i1] * f


def paint(sharp, glow, rgb, out=None):
    """The two layers made one picture in `rgb`, as premultiplied BGRA bytes (n x n x 4,
    Qt's ARGB32_Premultiplied in memory): the glow spread smoothly up from its quarter
    size, the sharp dots over it, the colour through the alpha. What the window's
    _ncs_image did with QPainter, here in numpy, so it is done in the drawing process
    and the window's Python only copies the bytes (2026-12-08). Written into `out` when
    given (a view of the shared memory)."""
    n = sharp.shape[0]
    g = np.rint(_upscale(glow, n))                       # the glow layer, 8-bit as Qt keeps it
    s = sharp.astype(np.float32)
    a = np.rint(s + g * (255.0 - s) * (1.0 / 255.0))     # the dots over it (source-over)

    if out is None:
        out = np.empty((n, n, 4), dtype=np.uint8)

    for ch, v in ((0, rgb[2]), (1, rgb[1]), (2, rgb[0])):   # B, G, R: the colour, premultiplied
        out[:, :, ch] = np.rint(a * (v / 255.0))

    out[:, :, 3] = a

    return out


_W4 = ((3, 5, 0, 1), (1, 7, 0, 1), (7, 1, 1, 2), (5, 3, 1, 2))    # 4x bilinear, in eighths
_LUT: dict = {}


def _lut(rgb) -> "np.ndarray":
    """(dots' alpha << 8 | glow's alpha) -> the finished premultiplied pixel in `rgb`, as
    uint32 (Qt's ARGB32_Premultiplied): the dots over the glow, then the colour through
    their alpha. 256 x 256, made once per colour (~1 ms)."""
    rgb = tuple(int(v) for v in rgb)
    got = _LUT.get(rgb)

    if got is None:
        s = np.arange(256, dtype=np.uint32)[:, None]
        g = np.arange(256, dtype=np.uint32)[None, :]
        a = s + ((255 - s) * g + 127) // 255
        c = lambda v: (a * v + 127) // 255                      # noqa: E731
        got = ((a << 24) | (c(rgb[0]) << 16) | (c(rgb[1]) << 8) | c(rgb[2])).ravel()

        if len(_LUT) > 4:
            _LUT.clear()

        _LUT[rgb] = got

    return got


_QT: list = []                  # [QImage, QPainter, ...] once QtGui is loaded here; [None] if it cannot be


def qt_paint(sharp, glow, rgb, addr: int) -> bool:
    """The finished picture painted by Qt straight into memory at `addr` (n x n premultiplied
    ARGB32): what the window's _ncs_image did, here in the drawing process. Qt's composition
    costs ~1 ms where numpy's (paint4) cost 5-7, for QtGui's +6 MB in this process; painting
    over the shared memory leaves nothing to copy here (2026-12-08). False without QtGui."""
    if not _QT:
        try:
            from PyQt6 import sip
            from PyQt6.QtCore import QRectF
            from PyQt6.QtGui import QColor, QImage, QPainter

            _QT.extend((QImage, QPainter, QColor, QRectF, sip))
        except Exception:                               # noqa: BLE001
            _QT.append(None)

    if _QT[0] is None:
        return False

    QImage, QPainter, QColor, QRectF, sip = _QT
    n, q = sharp.shape[0], glow.shape[0]
    img = QImage(sip.voidptr(addr), n, n, 4 * n, QImage.Format.Format_ARGB32_Premultiplied)

    img.fill(0)

    g_img = QImage(glow.data, q, q, q, QImage.Format.Format_Alpha8)
    d_img = QImage(sharp.data, n, n, n, QImage.Format.Format_Alpha8)
    g = QPainter(img)

    try:
        g.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        g.drawImage(QRectF(0, 0, n, n), g_img)
        g.drawImage(0, 0, d_img)
        g.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        g.fillRect(img.rect(), QColor(*rgb))
    finally:
        g.end()

    return True


def paint4(sharp, glow, rgb):
    """paint() for a glow of exactly a quarter the side, in integers: the 4x spread's four
    fixed weight pairs instead of gathers, and one table lookup for the rest. ~5 ms at 640
    where paint() took 13; within 1 of Qt's picture in every channel (2026-12-08).
    Returns n x n uint32."""
    q = glow.shape[0]
    p = np.pad(glow, 1, mode="edge").astype(np.uint16)
    c = np.empty((q + 2, 4 * q), np.uint16)

    for ph, (wa, wb, oa, ob) in enumerate(_W4):               # columns, on the small one
        cc = c[:, ph::4]

        np.multiply(p[:, oa:oa + q], wa, out=cc)
        cc += p[:, ob:ob + q] * np.uint16(wb)

    o = np.empty((4 * q, 4 * q), np.uint16)

    for ph, (wa, wb, oa, ob) in enumerate(_W4):               # then rows: whole rows at a time
        oo = o[ph::4]

        np.multiply(c[oa:oa + q], wa, out=oo)
        oo += c[ob:ob + q] * np.uint16(wb)

    o += 32
    o >>= 6                                                    # /64, rounded: the 8-bit glow
    o |= sharp.astype(np.uint16) << 8
    return _lut(rgb)[o]


class Curve:
    """The original's amplitude curve: per segment, (start, loudness_start)
    and (start + loudness_max_time, loudness_max), as amplitude 0..1, joined by
    straight lines, with the running integral for the drift. `rows` are
    (start, loudness_max) and `env` (loudness_start, loudness_max_time,
    loudness_end) beside them, or nothing: then the peaks alone (a loudness
    measured here is already a fine curve)."""

    def __init__(self, rows: list, env: list) -> None:
        # Built with numpy, not a loop: it is made on the window's thread when
        # an analysis lands, and again each time a live one grows -- a Python
        # loop over the segments was a 90ms stall after every skip (2026-12-08).
        r = np.asarray(rows, dtype=np.float64).reshape(-1, 2) if len(rows) else np.zeros((0, 2))
        t, peak = r[:, 0], _amps(r[:, 1])

        if len(env) and len(env) == len(r):
            e = np.asarray(env, dtype=np.float64).reshape(-1, 3)
            at = np.nan_to_num(e[:, 1])
            x = np.empty(2 * len(t))
            y = np.empty(2 * len(t))
            x[0::2], y[0::2] = t, _amps(e[:, 0])
            x[1::2], y[1::2] = t + at, peak
            keep = np.ones(2 * len(t), dtype=bool)
            keep[1::2] = at > 0
            x, y = x[keep], y[keep]
            x = np.append(x, t[-1] + max(0.25, at[-1] + 0.25))
            y = np.append(y, _amps(e[-1:, 2])[0])
        else:
            x, y = t, peak

        if not len(x):
            x, y = np.zeros(1), np.zeros(1)

        self.x, self.y = x, y
        steps = 0.5 * np.diff(x) * (y[1:] + y[:-1])
        self.acc = np.concatenate(([0.0], np.cumsum(steps)))

    def integral(self, pos: float) -> float:
        """The area under the curve from its start to `pos`."""
        x, y = self.x, self.y
        i = int(np.searchsorted(x, pos, side="right")) - 1

        if i < 0:
            return y[0] * (pos - x[0])

        if i >= len(x) - 1:
            return float(self.acc[-1] + y[-1] * (pos - x[-1]))

        f = (pos - x[i]) / max(1e-9, x[i + 1] - x[i])
        mid = y[i] + (y[i + 1] - y[i]) * f

        return float(self.acc[i] + 0.5 * (pos - x[i]) * (y[i] + mid))

    def average(self, pos: float, window: float = 0.15) -> float:
        """sampleAmplitudeMovingAverage: the mean over `window` about `pos`."""
        return (self.integral(pos + window / 2) - self.integral(pos - window / 2)) / window

    def offset(self, pos: float) -> float:
        """uNoiseOffset: (0.5 * progress + the loudness integral) * 0.75."""
        return (0.5 * pos + self.integral(pos)) * DRIFT


def _amps(db):
    """decibelsToAmplitude over an array; a missing loudness reads as -60dB."""
    db = np.nan_to_num(np.asarray(db, dtype=np.float64), nan=-60.0)

    return np.clip(10.0 ** (db / 20.0), 0.0, 1.0)


def _serve(conn, shm_name: str) -> None:
    """The NCS process: draws each job it is sent into the shared memory,
    sharp dots then glow, and answers with their sizes. Its own process so
    the drawing has a core and a GIL of its own: on a thread, the window's
    Python at 240Hz left it 67ms a picture and the window 48fps (2026-12-08).
    Ends when told (None) or when the app's end of the pipe is gone."""
    from multiprocessing import shared_memory

    _yield_cpu(process=True)

    shm = shared_memory.SharedMemory(name=shm_name)
    ncs = NCS()

    try:
        while True:
            try:
                job = conn.recv()
            except (EOFError, OSError):
                return

            if job is None:
                return

            try:
                ncs.reset(job["seed"])
                ncs.place(job["offset"], job["amp"])

                side = job["side"]

                if job.get("argb") and side >= 32:
                    side -= side % 4                    # the glow exactly a quarter (paint4); drawn to size anyway

                got = ncs.frame(side)
            except Exception:                           # noqa: BLE001
                got = None

            if got is None:
                conn.send(None)
                continue

            sharp, glow = got

            if job.get("argb"):
                # The finished picture, so the window's Python only copies it (paint4)
                n = sharp.shape[0]
                at = int(job.get("slot", 0)) * _slot_bytes()
                into = np.ndarray((n, n), dtype=np.uint32, buffer=shm.buf, offset=at)

                if qt_paint(sharp, glow, job["rgb"], into.ctypes.data):
                    pass
                elif glow.shape[0] * 4 == n:
                    into[...] = paint4(sharp, glow, job["rgb"])
                else:
                    into[...] = paint(sharp, glow, job["rgb"]).view(np.uint32).reshape(n, n)

                conn.send(("argb", n, int(job.get("slot", 0))))
                continue

            a, b = sharp.size, glow.size
            buf = np.ndarray((a + b,), dtype=np.uint8, buffer=shm.buf)
            buf[:a] = sharp.ravel()
            buf[a:a + b] = glow.ravel()

            conn.send((sharp.shape[0], glow.shape[0]))
    finally:
        shm.close()


def _yield_cpu(process: bool) -> None:
    """Run below normal priority: the sphere takes only CPU nothing else
    wants. It draws flat out, a core's worth, and on a skip -- lyrics, cover,
    the offload workers all at once -- it held the window under 20fps; this
    way the sphere slows for that moment instead (2026-12-08)."""
    try:
        if sys.platform == "win32":
            import ctypes

            k32 = ctypes.windll.kernel32

            if process:
                k32.SetPriorityClass(k32.GetCurrentProcess(), 0x4000)   # BELOW_NORMAL

            k32.SetThreadPriority(k32.GetCurrentThread(), -1)           # BELOW_NORMAL
        elif process:
            os.nice(5)
    except Exception:                                   # noqa: BLE001
        pass


def _slot_bytes() -> int:
    """One finished picture at the largest side: the shared memory holds two (see Worker._run)."""
    return SIDE_MAX * SIDE_MAX * 4


def _shm_bytes() -> int:
    return 2 * _slot_bytes()


IDLE_STOP = 20.0         # seconds unasked before the process is ended (its memory back)


class Worker:
    """Draws NCS pictures off the window's thread, the newest asked for only:
    ask() leaves a job (replacing any not yet begun) and returns at once;
    latest() is the last one finished. `make(sharp, glow, job)` turns the
    arrays into what the window draws (a QImage: painting into one is safe
    off the GUI thread). numpy lets go of the GIL for the heavy part."""

    def __init__(self, make, wrap=None) -> None:
        self.make = make
        self.wrap = wrap                # wrap(bytes, n): the process's finished picture as the window's
        self.ncs = NCS()
        self._job = None
        self._done = {}
        self._cv = threading.Condition()
        self._quit = False
        self._busy = False
        self._proc = self._conn = self._shm = None
        self._no_proc = False
        self._fails = 0
        self._made: deque = deque()     # (finished at, seconds it took), the last second
        self._asked_at = 0.0
        self._t = threading.Thread(target=self._run, name="ncs-viz", daemon=True)

        self._t.start()

    def ask(self, job: dict) -> None:
        if self.wrap is not None:
            job = dict(job, argb=True)              # the process paints it whole

        with self._cv:
            self._asked_at = time.perf_counter()
            self._job = job

            self._cv.notify()

    def latest(self, side: int):
        with self._cv:
            return self._done.get(side)

    def stats(self) -> dict | None:
        """Pictures finished in the last second and their mean cost, for the
        debug overlay; None when nothing has been asked for lately."""
        t = time.perf_counter()

        with self._cv:
            if t - self._asked_at > 1.0:
                return None

            while self._made and self._made[0][0] < t - 1.0:
                self._made.popleft()

            costs = [c for _f, c in self._made]

        return {"fps": len(costs), "ms": 1000.0 * sum(costs) / len(costs) if costs else 0.0}

    def forget(self) -> None:
        with self._cv:
            self._done.clear()

    def stop(self) -> None:
        with self._cv:
            self._quit = True

            self._cv.notify()

    def _start(self) -> bool:
        """The drawing process, started if it is not running. False where
        there cannot be one (then the thread draws, as before)."""
        if self._proc is not None and self._proc.is_alive():
            return True

        self._end_proc()
        if self._no_proc:
            return False

        try:
            import multiprocessing as mp
            from multiprocessing import shared_memory

            ctx = mp.get_context("spawn")

            if sys.platform == "win32" or sys.platform.startswith("linux"):
                try:                    # named for Task Manager / comm (procname.py)
                    import procname

                    ctx.set_executable(procname.exe("visualiser"))
                except Exception:                       # noqa: BLE001
                    pass

            self._shm = shared_memory.SharedMemory(create=True, size=_shm_bytes())
            here, there = ctx.Pipe()
            proc = ctx.Process(target=_serve, args=(there, self._shm.name),
                               name="ncs-viz", daemon=True)

            proc.start()
            there.close()

            # Kept once it runs: one that never started cannot be joined.
            self._proc, self._conn = proc, here

            return True
        except Exception:                               # noqa: BLE001
            self._no_proc = True

            self._end_proc()
            return False

    def _end_proc(self) -> None:
        conn, proc, shm = self._conn, self._proc, self._shm
        self._conn = self._proc = self._shm = None

        if conn is not None:
            try:
                conn.send(None)
            except Exception:                           # noqa: BLE001
                pass

            try:
                conn.close()
            except Exception:                           # noqa: BLE001
                pass

        if proc is not None:
            proc.join(1.0)
            if proc.is_alive():
                proc.kill()
                proc.join(1.0)                          # or it stays a zombie

        if shm is not None:
            try:
                shm.close()
                shm.unlink()
            except Exception:                           # noqa: BLE001
                pass

    def _here(self, job: dict):
        """(sharp, glow) for `job`, drawn on this thread: where no process can run."""
        self.ncs.reset(job["seed"])
        self.ncs.place(job["offset"], job["amp"])
        return self.ncs.frame(job["side"])

    def _take(self):
        """The newest job asked for, waiting for one; None to stop the
        process (unasked IDLE_STOP seconds, or quitting)."""
        with self._cv:
            # Without a process there is nothing to stop: it sleeps until asked.
            self._cv.wait_for(lambda: self._job is not None or self._quit,
                              IDLE_STOP if self._proc is not None else None)

            if self._quit:
                return None

            job, self._job = self._job, None

            return job

    def _next(self):
        """The newest job asked for, if there is one now."""
        with self._cv:
            job, self._job = self._job, None

            return job

    def _finish(self, job: dict, got, began: float) -> None:
        try:
            if got is not None and isinstance(got[0], str):
                out = self.wrap(got[1], got[2])
            else:
                out = self.make(got[0], got[1], job) if got is not None else None
        except Exception:                               # noqa: BLE001
            out = None

        if out is None:
            return

        with self._cv:
            done = time.perf_counter()

            self._made.append((done, done - began))
            while self._made and self._made[0][0] < done - 1.0:
                self._made.popleft()

            if job["side"] not in self._done and len(self._done) >= 2:
                self._done.pop(next(iter(self._done)))

            self._done[job["side"]] = (job, out)

    def _run(self) -> None:
        """One job in the process at a time, the next sent as soon as one
        comes back: it draws the next picture while this thread copies out
        and colours the last."""
        _yield_cpu(process=False)
        while True:
            job = self._take()

            if job is None:
                self._end_proc()
                if self._quit:
                    return

                continue

            if not self._start():
                self._finish(job, self._here(job), time.perf_counter())
                continue

            began = time.perf_counter()

            try:
                slot = 0

                self._conn.send(dict(job, slot=slot) if job.get("argb") else job)
                while job is not None:
                    got = self._conn.recv()

                    if got is not None and isinstance(got[0], str):
                        # Two slots: the next is sent to draw into the other before this one is
                        # copied out, so the process does not wait on the copy.
                        n, at = got[1], got[2] * _slot_bytes()
                        nxt, nxt_at = self._next(), time.perf_counter()

                        if nxt is not None:
                            slot ^= 1
                            self._conn.send(dict(nxt, slot=slot) if nxt.get("argb") else nxt)

                        got = ("argb", bytes(self._shm.buf[at:at + n * n * 4]), n)

                        self._finish(job, got, began)

                        job, began = nxt, nxt_at

                        continue
                    elif got is not None:
                        s2, q = got
                        buf = np.ndarray((s2 * s2 + q * q,), dtype=np.uint8,
                                         buffer=self._shm.buf)
                        # Copied out before the next is sent to draw over it.
                        got = (buf[:s2 * s2].reshape(s2, s2).copy(),
                               buf[s2 * s2:].reshape(q, q).copy())

                    nxt, nxt_at = self._next(), time.perf_counter()

                    if nxt is not None:
                        self._conn.send(nxt)

                    self._finish(job, got, began)

                    job, began = nxt, nxt_at

                self._fails = 0
            except Exception:                           # noqa: BLE001
                self._end_proc()
                self._fails += 1
                if self._fails >= 3:
                    self._no_proc = True                # this thread draws from now on
