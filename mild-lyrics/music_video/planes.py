"""Frames turned from the decoder's planes into pictures."""

from __future__ import annotations

from . import common

_NP: list = []


def _np():
    """numpy, or None (it is optional: Settings' visualiser for other players brings it)."""
    if not _NP:
        try:
            import numpy

            _NP.append(numpy)
        except Exception:                                # noqa: BLE001
            _NP.append(None)

    return _NP[0]


def _rgb(kind: str, w: int, h: int, planes: list, wide: int | None = None):
    """NV12 / I420 planes as a QImage, BT.709 limited range (what HD video is); halved when
    wider than `wide` (WIDE: a song-clock file is WIDE already). In 16-bit fixed point: in floats a
    1080p frame took 40ms, too slow to keep up."""
    from PyQt6.QtGui import QImage

    np = _np()
    s, hc, wc = (2 if w > (common.WIDE if wide is None else wide) else 1), (h + 1) // 2, (w + 1) // 2
    (yb, ys) = planes[0]
    y = np.frombuffer(yb, np.uint8)[: ys * h].reshape(h, ys)[:h:s, :w:s]
    h2, w2 = y.shape

    if kind == "nv12":
        ub, us = planes[1]
        uv = np.frombuffer(ub, np.uint8)[: us * hc].reshape(hc, us)[:, : wc * 2]
        u, v = uv[:, 0::2], uv[:, 1::2]
    else:
        (ub, us), (vb, vs) = planes[1], planes[2]
        u = np.frombuffer(ub, np.uint8)[: us * hc].reshape(hc, us)[:, :wc]
        v = np.frombuffer(vb, np.uint8)[: vs * hc].reshape(hc, vs)[:, :wc]

    u, v = u.astype(np.int16) - 128, v.astype(np.int16) - 128
    terms = (v * 57 + 16, 16 - u * 7 - v * 17, u * 68 + 16)
    out = np.empty((h2, w2, 3), np.uint8)

    for a in range(0, h2, 120):          # in strips that stay in cache: twice as fast as whole
        luma = y[a:a + 120].astype(np.int16)

        luma -= 16

        luma = luma * 37 + (luma >> 2)                   # 1.164, in 32nds

        for i, c in enumerate(terms):
            if s == 1:                                   # chroma is half size: each sample twice
                c = c[a // 2:a // 2 + 60].repeat(2, 0).repeat(2, 1)
            else:
                c = c[a:a + 120]

            t = luma + c[:len(luma), :w2]

            t >>= 5

            out[a:a + 120, :, i] = np.clip(t, 0, 255, out=t)

    return QImage(out.data, w2, h2, w2 * 3, QImage.Format.Format_RGB888).copy()


class Planes:
    """A frame as the decoder gave it, its YUV planes copied out: drawn on the GPU by video_gl
    (no conversion here), or made a QImage on first ask for a raster painter (the browse pages,
    the CPU canvas) -- halved past RASTER_W, as the wall behind a page needs no more."""

    RASTER_W = 960

    def __init__(self, kind: str, w: int, h: int, planes: list) -> None:
        self.kind, self.w, self.h, self.planes = kind, w, h, planes
        self._img = None

    def width(self) -> int:
        return self.w

    def height(self) -> int:
        return self.h

    def image(self):
        if self._img is None:
            from PyQt6.QtGui import QImage

            try:
                self._img = _rgb(self.kind, self.w, self.h, self.planes, min(common.WIDE, self.RASTER_W))
            except Exception:                            # noqa: BLE001
                self._img = QImage(max(1, self.w // 2), max(1, self.h // 2), QImage.Format.Format_RGB888)

                self._img.fill(0)

        return self._img
