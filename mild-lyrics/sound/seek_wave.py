"""The seek bar as the song's waveform: loudness bars for a song that is a file on disk."""

from __future__ import annotations

import concurrent.futures as CF
import hashlib
import math
import os
import pathlib
import time

from PyQt6.QtCore import QObject, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QPainter, QPixmap

BARS = 240          # readings kept per song, one byte each
PITCH = 3.0         # px from one drawn bar to the next, at scale 1
SR = 8000           # Hz the song is read at: loudness needs no more


def levels(x, n: int = BARS) -> bytes:
    """Samples -> `n` loudness readings, 0..255: RMS per slice, against the song's loud passages."""
    import numpy as np

    if len(x) < n:
        return bytes(n)

    cut = len(x) // n
    rms = np.sqrt((x[:cut * n].reshape(n, cut).astype("float64") ** 2).mean(axis=1))
    top = float(np.percentile(rms, 98)) or 1.0

    return bytes(np.clip((rms / top) ** 0.8 * 255.0, 0, 255).astype("uint8"))


_FIT: dict = {}


def fit(bars: bytes, n: int) -> list[float]:
    """`bars` as `n` heights 0..1: the loudest reading under each drawn bar. Kept for
    the few (bars, n) in use: the seek bar asks for the same every frame (2026-12-08)."""
    if n <= 0 or not bars:
        return []

    key = (bars, n)
    got = _FIT.get(key)

    if got is None:
        m = len(bars)
        got = [max(bars[i * m // n:max(i * m // n + 1, (i + 1) * m // n)]) / 255.0
               for i in range(n)]

        if len(_FIT) >= 8:
            _FIT.clear()

        _FIT[key] = got

    return got


def _draw(p, bar: QRectF, heights, n: int, w: float, rise: float, mirror: bool, colour) -> None:
    for i, a in enumerate(heights):
        x = bar.x() + i * bar.width() / n
        h = bar.height() + rise * a
        y = bar.center().y() - h / 2 if mirror else bar.bottom() - h

        p.fillRect(QRectF(x, y, w, h), colour)


_STRIPS: dict = {}


def _strip(p, bar: QRectF, ox: float, oy: float, wide: float, tall: float, heights, n: int,
           w: float, rise: float, mirror: bool, colour):
    """All the bars in one colour, drawn once into a picture the size of their box (at the
    device's pixel ratio, from (ox, oy)), kept for the few in use."""
    dev = p.device()
    k = float(dev.devicePixelRatioF()) if dev is not None else 1.0
    key = (id(heights), n, round(bar.x() - ox, 3), round(bar.y() - oy, 3), round(bar.width(), 3),
           round(bar.height(), 3), round(rise, 3), mirror, colour.rgba(), k)
    got = _STRIPS.get(key)

    if got is not None and got[0] is heights:
        return got[1]

    pm = QPixmap(max(1, int(round(wide * k))), max(1, int(round(tall * k))))

    pm.setDevicePixelRatio(k)
    pm.fill(Qt.GlobalColor.transparent)

    q = QPainter(pm)

    q.setRenderHints(p.renderHints())
    q.translate(-ox, -oy)
    _draw(q, bar, heights, n, w, rise, mirror, colour)
    q.end()
    if len(_STRIPS) >= 8:
        _STRIPS.clear()

    _STRIPS[key] = (heights, pm)

    return pm


def paint(p, bar: QRectF, frac: float, bars: bytes, done, rest, rise: float, scale: float = 1.0,
          mirror: bool = False) -> None:
    """The bars over `bar`, `rise` px tall at the loudest; up from it, or `mirror`ed about its middle.
    Drawn from two kept pictures, all done and all to come, cut where the played bars end: one
    fill a bar was ~170 fills a frame at a wide panel, ~1 ms of a 4 ms frame at 240Hz (12-12)."""
    pitch = PITCH * scale
    n = max(1, int(bar.width() // pitch))
    w, split = pitch * 0.62, bar.x() + bar.width() * frac
    heights = fit(bars, n)

    if not heights:
        return

    step = bar.width() / n
    # Bars done: those whose middle is at or before the split, as before.
    k_done = max(0, min(n, int((split - bar.x() - w / 2) // step) + 1)) if split >= bar.x() + w / 2 else 0

    while k_done < n and bar.x() + k_done * step + w / 2 <= split:
        k_done += 1

    while k_done > 0 and bar.x() + (k_done - 1) * step + w / 2 > split:
        k_done -= 1

    top = (bar.center().y() - (bar.height() + rise) / 2) if mirror else bar.bottom() - bar.height() - rise
    dev = p.device()
    kr = float(dev.devicePixelRatioF()) if dev is not None else 1.0
    ox = math.floor(bar.x() * kr) / kr - 1.0 / kr   # whole device pixels, a pixel of room
    oy = math.floor(top * kr) / kr - 1.0 / kr
    low = bar.bottom() if not mirror else bar.center().y() + (bar.height() + rise) / 2
    wide = (math.ceil((bar.right() - ox) * kr) + 2) / kr
    tall = (math.ceil((low - oy) * kr) + 2) / kr
    # In the middle of the gap before the first bar to come, on a device pixel.
    cut = ox + round((bar.x() + k_done * step - (step - w) / 2 - ox) * kr) / kr

    for colour, x0, x1 in ((done, ox, min(cut, ox + wide)), (rest, max(cut, ox), ox + wide)):
        if x1 <= x0:
            continue

        pm = _strip(p, bar, ox, oy, wide, tall, heights, n, w, rise, mirror, colour)

        p.drawPixmap(QRectF(x0, oy, x1 - x0, tall), pm,
                     QRectF((x0 - ox) * kr, 0.0, (x1 - x0) * kr, tall * kr))


class Waves(QObject):
    """Bars per file, made on a worker and kept in `folder`; `ready` when one lands."""
    ready = pyqtSignal()

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__()

        self.folder = folder
        self.known: dict[str, bytes] = {}       # by _name: b"" for a file that cannot be read
        self._asked: set[str] = set()
        self._pool = CF.ThreadPoolExecutor(1)
        self._seen = ("", "", 0.0)              # (path, _name, when): one stat a second, not a frame

    @staticmethod
    def _name(path: str) -> str:
        try:
            st = os.stat(path)
        except OSError:
            return ""

        return hashlib.sha1(f"{path}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:24]

    def get(self, path: str) -> bytes | None:
        """The file's bars, or None while they are made (or it cannot be read)."""
        if not path:
            return None

        now = time.monotonic()

        if path == self._seen[0] and now - self._seen[2] < 1.0:
            name = self._seen[1]
        else:
            name = self._name(path)
            self._seen = (path, name, now)

        if not name:
            return None

        got = self.known.get(name)

        if got is None and name not in self._asked:
            self._asked.add(name)
            self._pool.submit(self._make, path, name)

        return got or None

    def _make(self, path: str, name: str) -> None:
        kept = self.folder / (name + ".wave")

        try:
            bars = kept.read_bytes()
        except OSError:
            bars = b""

        if len(bars) != BARS:
            try:
                from sound import audio_analysis as AA

                x = AA.decode(path, SR)
                bars = levels(x) if x is not None else b""
            except Exception:                               # noqa: BLE001
                bars = b""

            if bars:
                try:
                    self.folder.mkdir(parents=True, exist_ok=True)

                    tmp = kept.with_suffix(".part")

                    tmp.write_bytes(bars)
                    tmp.replace(kept)
                except OSError:
                    pass

        self.known[name] = bars

        if bars:
            self.ready.emit()
