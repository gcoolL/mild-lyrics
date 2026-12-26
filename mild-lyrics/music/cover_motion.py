"""An album's motion cover (apple_album's "motion"): the short looping video some albums have in
place of the still, played muted in the album page's cover.

Apple's master playlist offers a dozen variants; opened as is it read them all and showed nothing
for seconds. So one H.264 variant at least the size drawn is fetched whole into a file (its
segments are byte ranges of one fragmented MP4, ~1–4 MB) and looped from disk; files are kept, so
an album opened again starts at once. Plays only while a page draws it: not drawn for IDLE_MS
(another page, the lyrics view, a minimised window) and it pauses; it also stays still while the
window saves power and when the setting "Animated album covers" is off.
"""

from __future__ import annotations

import hashlib
import pathlib
import re
import threading
import urllib.parse
import urllib.request

from PyQt6.QtCore import QObject, QRectF, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QImage

IDLE_MS = 400
KEEP = 40                          # files kept on disk, the newest
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def _get(url: str, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})

    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def variant(master: str, url: str, px: float) -> str:
    """The H.264 variant to play: the smallest at least `px` wide, else the largest there is."""
    lines = master.splitlines()
    got = []

    for i, ln in enumerate(lines[:-1]):
        if not ln.startswith("#EXT-X-STREAM-INF") or "avc1" not in ln:
            continue

        res = re.search(r"RESOLUTION=(\d+)x\d+", ln)
        bw = re.search(r"(?<![-_])BANDWIDTH=(\d+)", ln)

        if res and not lines[i + 1].startswith("#"):
            got.append((int(res.group(1)), int(bw.group(1)) if bw else 0, urllib.parse.urljoin(url, lines[i + 1])))

    if not got:
        return ""

    big = [g for g in got if g[0] >= px]

    return (min(big, key=lambda g: (g[0], g[1])) if big else max(got, key=lambda g: (g[0], g[1])))[2]


def fetch(url: str, px: float, path: pathlib.Path) -> bool:
    """The variant's init section and segments, in order, as one MP4 at `path`."""
    master = _get(url).decode("utf-8", "replace")
    media = variant(master, url, px) if "#EXT-X-STREAM-INF" in master else url

    if not media:
        return False

    lines = _get(media).decode("utf-8", "replace").splitlines()
    parts: list[str] = []

    for ln in lines:
        if ln.startswith("#EXT-X-MAP"):
            m = re.search(r'URI="([^"]+)"', ln)

            if m:
                parts.append(urllib.parse.urljoin(media, m.group(1)))
        elif ln and not ln.startswith("#"):
            parts.append(urllib.parse.urljoin(media, ln))

    # Byte ranges of one file name it once per range: the whole file, fetched once, is all of them.
    seen, data = set(), bytearray()

    for u in parts:
        if u not in seen:
            seen.add(u)
            data += _get(u)

    if len(data) < 4096:
        return False

    path.parent.mkdir(parents=True, exist_ok=True)

    tmp = path.with_suffix(".part")

    tmp.write_bytes(bytes(data))
    tmp.replace(path)
    return True


class CoverMotion(QObject):
    ready = pyqtSignal(str, str)          # (video url, file path, "" when it could not be had)

    def __init__(self, home) -> None:
        super().__init__()

        self.home = home
        self.player = self.sink = None
        self.url = ""                      # the video playing or being fetched
        self.frame: QImage | None = None   # its latest picture
        self.rect = QRectF()               # where it was last drawn
        self.files: dict[str, str | None] = {}    # url -> file, "" none, None fetching

        self.ready.connect(self._ready)

        self.idle = QTimer(self)

        self.idle.setSingleShot(True)
        self.idle.timeout.connect(self.pause)

    def dir(self) -> pathlib.Path | None:
        v = self.home.v

        if getattr(getattr(v, "args", None), "no_persist", False):
            return None

        return v.cache_dir() / "motion"

    def image(self, url: str, px: float, rect: QRectF) -> QImage | None:
        """Called each time the cover is drawn: plays `url`, and gives its latest picture or None
        (draw the still)."""
        v = self.home.v

        if not url or not getattr(v, "home_motion", True) or getattr(v, "calm", False) or self._saving():
            self.pause()
            return None

        self.rect = QRectF(rect)

        self.idle.start(IDLE_MS)
        if url != self.url:
            self.stop()

            self.url = url

            kept = self.files.get(url)              # fetched before: its file again

            if kept and pathlib.Path(kept).is_file():
                self._ready(url, kept)
            elif kept:                              # trimmed since (KEEP)
                del self.files[url]

        f = self.files.get(url, False)

        if f is False:
            self._fetch(url, px)
        elif f and self.player is not None:
            from PyQt6.QtMultimedia import QMediaPlayer

            if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self.player.play()

        return self.frame

    def _saving(self) -> bool:
        fn = getattr(self.home.v, "saving", None)

        try:
            return bool(fn()) if fn else False
        except Exception:                           # noqa: BLE001
            return False

    def _fetch(self, url: str, px: float) -> None:
        self.files[url] = None
        where = self.dir()
        name = hashlib.sha1(url.encode()).hexdigest()[:20] + ".mp4"

        if where is not None and (where / name).is_file():
            self.ready.emit(url, str(where / name))
            return

        if where is None:
            import tempfile

            where = pathlib.Path(tempfile.gettempdir()) / "mild-lyrics-motion"

        def run():
            path = where / name

            try:
                ok = fetch(url, max(360.0, px), path)
            except Exception:                       # noqa: BLE001  the still stays
                ok = False

            self.ready.emit(url, str(path) if ok else "")
            if ok:
                self._trim(where)

        threading.Thread(target=run, daemon=True, name="cover-motion").start()

    @staticmethod
    def _trim(where: pathlib.Path) -> None:
        try:
            files = sorted(where.glob("*.mp4"), key=lambda f: f.stat().st_mtime, reverse=True)

            for f in files[KEEP:]:
                f.unlink(missing_ok=True)
        except OSError:
            pass

    def _ready(self, url: str, path: str) -> None:
        self.files[url] = path

        if url != self.url or not path or not self._make():
            return

        self.player.setSource(QUrl.fromLocalFile(path))
        if self.idle.isActive():                    # still drawn: play; else on its next draw
            self.player.play()

    def _make(self) -> bool:
        if self.player is not None:
            return True

        try:
            from PyQt6.QtMultimedia import QMediaPlayer, QVideoSink
        except Exception:                           # noqa: BLE001
            return False

        self.player, self.sink = QMediaPlayer(self), QVideoSink(self)

        self.player.setVideoSink(self.sink)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.sink.videoFrameChanged.connect(self._frame)
        self.player.errorOccurred.connect(self._failed)
        return True

    def _failed(self, *_a) -> None:
        if self.url:
            self.files[self.url] = ""               # the still, for this session

        self.stop()

    def _frame(self, frame) -> None:
        if not self.url or not frame.isValid():
            return

        img = frame.toImage()

        if img.isNull():
            return

        self.frame = img
        v = self.home.v

        if v.isVisible() and not v.isMinimized():
            r = self.rect.toAlignedRect().adjusted(-2, -2, 2, 2)

            v.update(r) if not r.isEmpty() else v.update()

    def pause(self) -> None:
        if self.player is not None:
            self.player.pause()

    def let_go(self) -> None:
        """Out of sight for a while (the mini player): the player and its decoder
        go too; the next image() makes them again from the file kept on disk."""
        self.stop()

        self.url = ""

        self.idle.stop()
        if self.player is not None:
            self.player.deleteLater()
            self.sink.deleteLater()

            self.player = self.sink = None

    def stop(self) -> None:
        """Another album: its picture goes, the player stops."""
        self.frame = None

        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())
