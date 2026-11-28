"""The seek bar as the song's waveform: loudness bars for a song that is a file on disk."""

from __future__ import annotations

import concurrent.futures as CF
import hashlib
import os
import pathlib

from PyQt6.QtCore import QObject, QRectF, pyqtSignal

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


def fit(bars: bytes, n: int) -> list[float]:
    """`bars` as `n` heights 0..1: the loudest reading under each drawn bar."""
    if n <= 0 or not bars:
        return []
    m = len(bars)
    return [max(bars[i * m // n:max(i * m // n + 1, (i + 1) * m // n)]) / 255.0 for i in range(n)]


def paint(p, bar: QRectF, frac: float, bars: bytes, done, rest, rise: float, scale: float = 1.0,
          mirror: bool = False) -> None:
    """The bars over `bar`, `rise` px tall at the loudest; up from it, or `mirror`ed about its middle."""
    pitch = PITCH * scale
    n = max(1, int(bar.width() // pitch))
    w, split = pitch * 0.62, bar.x() + bar.width() * frac
    for i, a in enumerate(fit(bars, n)):
        x = bar.x() + i * bar.width() / n
        h = bar.height() + rise * a
        y = bar.center().y() - h / 2 if mirror else bar.bottom() - h
        p.fillRect(QRectF(x, y, w, h), done if x + w / 2 <= split else rest)


class Waves(QObject):
    """Bars per file, made on a worker and kept in `folder`; `ready` when one lands."""
    ready = pyqtSignal()

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__()
        self.folder = folder
        self.known: dict[str, bytes] = {}       # by _name: b"" for a file that cannot be read
        self._asked: set[str] = set()
        self._pool = CF.ThreadPoolExecutor(1)

    @staticmethod
    def _name(path: str) -> str:
        try:
            st = os.stat(path)
        except OSError:
            return ""
        return hashlib.sha1(f"{path}|{st.st_size}|{int(st.st_mtime)}".encode()).hexdigest()[:24]

    def get(self, path: str) -> bytes | None:
        """The file's bars, or None while they are made (or it cannot be read)."""
        name = self._name(path) if path else ""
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
                import audio_analysis as AA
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
