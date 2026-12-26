"""ArtCache: covers in memory, at the sizes they are drawn."""

from __future__ import annotations

import queue
import re
import threading
from collections import OrderedDict

from PyQt6.QtCore import pyqtSignal, QObject, Qt
from PyQt6.QtGui import QImage, QPixmap

from .artwork import art_bytes, art_path, sized_art
from .pictures import _pm_bytes, image_format
from .tuning import mono


class ArtCache(QObject):
    """Thumbnails for the browse grid: a small worker pool with a disk cache;
    workers emit QImage only."""
    loaded = pyqtSignal(str, object)
    lost = pyqtSignal()             # one could not be had: another may stand in
    BUDGET = 32 << 20
    WORKERS = 6         # two loaded a screen of covers one by one; mostly waiting on the network
    STALE = 2.0         # s: not drawn for this long (scrolled past), not fetched
    AGAIN = 20.0        # s before a cover that could not be had is asked for again

    def __init__(self, size: int = 320) -> None:
        super().__init__()

        self.size = size
        self.pix: OrderedDict[str, QPixmap] = OrderedDict()
        self.bytes = 0
        # Newest first: scrolling a long list queued every row passed, and the
        # ones on screen waited behind all of them.
        self.q: queue.LifoQueue = queue.LifoQueue()
        self.seen: set[str] = set()
        self.asked: dict[str, float] = {}   # sized url -> when it was last drawn without a picture
        self.failed: dict[str, float] = {}
        self.full: dict[str, str] = {}      # sized url -> the url it was made from
        self.stop = False
        self._lock = threading.Lock()

        for _ in range(self.WORKERS):
            threading.Thread(target=self._work, daemon=True).start()

    def get(self, url: str, px: float = 0.0):
        """Called from paint. Returns a pixmap, or None and queues a fetch; `px` is
        the size it is drawn at in device pixels, 0 for the picture as given."""
        if not url:
            return None

        want = sized_art(url, px) if px else url

        for u in (want, url):
            hit = self.pix.get(u)

            if hit is not None:
                self.pix.move_to_end(u)
                return hit

        with self._lock:
            self.asked[want] = mono()

            if want in self.seen and mono() - self.failed.get(want, mono()) < self.AGAIN:
                return None

            if want in self.failed:
                self.failed[want] = mono()          # still not to be had until this try says otherwise

            self.seen.add(want)

            self.full[want] = url

        self.q.put(want)
        return None

    def missing(self, url: str, px: float = 0.0) -> bool:
        """Whether this cover was asked for and could not be had."""
        return (sized_art(url, px) if px else url) in self.failed

    def again(self) -> None:
        """Covers that could not be had are asked for again when next drawn (back online)."""
        with self._lock:
            self.seen = {u for u in self.seen if u in self.pix}

            self.failed.clear()

    def put(self, url: str, img) -> None:
        """Store a thumbnail as a QPixmap (GUI thread), held to BUDGET bytes,
        least recently drawn first."""
        pm = QPixmap.fromImage(img)
        was = self.pix.pop(url, None)

        self.asked.pop(url, None)
        self.full.pop(url, None)

        if was is not None:
            self.bytes -= _pm_bytes(was)

        self.pix[url] = pm

        self.bytes += _pm_bytes(pm)
        while self.bytes > self.BUDGET and len(self.pix) > 1:
            gone, old = self.pix.popitem(last=False)

            self.bytes -= _pm_bytes(old)
            with self._lock:
                self.seen.discard(gone)

    def _work(self) -> None:
        while not self.stop:
            url = self.q.get()

            if url is None or self.stop:
                return

            with self._lock:
                stale = mono() - self.asked.get(url, 0.0) > self.STALE
                full = self.full.get(url, url)

                if stale:                           # asked again if it comes back on screen
                    self.seen.discard(url)
                    self.asked.pop(url, None)
                    self.full.pop(url, None)

            if stale:
                continue

            # A full-size copy already on disk beats fetching the small one.
            have_full = full != url and not art_path(url).exists() and art_path(full).exists()
            raw = art_bytes(full) if have_full else art_bytes(url)

            if not raw and full != url and not have_full:
                raw = art_bytes(full)               # no such size on the CDN

            if not raw:                             # another size already on disk, for want of this one
                kept = next((u for u in (sized_art(full, n) for n in (1000, 500, 250, 120))
                             if art_path(u).exists()), "")
                raw = art_bytes(kept) if kept else raw

            img = QImage()

            if raw:
                img.loadFromData(raw, image_format(raw))

            if self.stop:
                continue

            if img.isNull():
                with self._lock:
                    self.failed[url] = mono()

                self.lost.emit()
                continue

            self.failed.pop(url, None)
            if max(img.width(), img.height()) > self.size:
                img = img.scaled(self.size, self.size,
                                 Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                 Qt.TransformationMode.SmoothTransformation)

            if not self.stop:
                self.loaded.emit(url, img)


def lyric_file_name(artist: str, title: str) -> str:
    """What a saved TTML is called, without its ending; "" for a song with no name."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"{artist} - {title}".strip(" -"))[:120] if title else ""
