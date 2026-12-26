"""What a song played from a paired device says of itself: its cover and sound quality, read off
its link. Notes: docs/notes/mild-lyrics/local_player.md, 2026-12-26."""

from __future__ import annotations

import hashlib
import io
import pathlib
import threading
import urllib.request

from sound import sound_quality as SQ
from .tags import _is_link, _mono, picture_of

CHUNK = 64 * 1024           # read at a time: the tags of most songs, cover and all, are one to three of these
MOST = 24 * 1024 * 1024     # bytes read off one song before it is given up on
WAIT = 6.0                  # s for the device to answer
AGAIN = 30.0                # s before a device that did not answer is asked again

_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # on this network: past any proxy


class Served(io.RawIOBase):
    """A song on another device as a file: byte ranges, asked for as they are read."""

    def __init__(self, url: str) -> None:
        super().__init__()

        self.url, self.at, self.got = url, 0, 0
        self.size = 0
        self.head = self._range(0, CHUNK - 1)

    def _range(self, a: int, b: int) -> bytes:
        if self.got > MOST:
            raise OSError("too much to read")

        req = urllib.request.Request(self.url, headers={"Range": f"bytes={a}-{b}"})

        with _direct.open(req, timeout=WAIT) as r:
            if r.status != 206:
                raise OSError("no byte ranges here")

            self.size = int((r.headers.get("Content-Range") or "").rsplit("/", 1)[-1])
            data = r.read(b - a + 1)

        self.got += len(data)

        return data

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.at

    def seek(self, to: int, whence: int = 0) -> int:
        self.at = max(0, to + (0, self.at, self.size)[whence])

        return self.at

    def readinto(self, buf) -> int:
        if self.at >= self.size or not len(buf):
            return 0

        data = self.head[self.at:self.at + len(buf)]

        if not data:
            data = self._range(self.at, min(self.size, self.at + len(buf)) - 1)

        buf[:len(data)] = data

        self.at += len(data)

        return len(data)


def look(url: str, art_dir: pathlib.Path | None) -> dict:
    """{"q", "art"} of the song at `url`, what its file has of them. Raises OSError when the
    device did not answer."""
    import mutagen

    served = Served(url)

    try:
        f = mutagen.File(io.BufferedReader(served, CHUNK))
    except mutagen.MutagenError as e:
        if isinstance(e.__cause__ or e.__context__, OSError):
            raise OSError(str(e)) from e

        return {}

    if f is None:
        return {}

    out = {"q": SQ.of(f, url, served.size)}
    raw = picture_of(f)

    if raw and art_dir is not None:
        kept = art_dir / (hashlib.sha1(raw).hexdigest() + ".img")      # by the picture: the link is new every time

        if not kept.exists():
            art_dir.mkdir(parents=True, exist_ok=True)
            kept.write_bytes(raw)

        out["art"] = kept.as_uri()

    return out


class SharedFiles:
    """The queue's songs from a paired device, given the cover and sound quality their sender left out."""

    def _shared_wanted(self) -> list[str]:
        """The links to read, the song playing first."""
        now, out = _mono(), []

        for t in self.queue[max(0, self.idx):] + self.queue[:max(0, self.idx)]:
            path = str(t.get("path") or "")

            if not _is_link(t) or t.get("src") == "s" or (t.get("art") and t.get("q")):
                continue                    # a stream passed on comes with its own cover

            if path not in out and now >= self._shared_at.get(path, 0.0):
                out.append(path)

        return out

    def _read_shared(self) -> None:
        """Read them on a thread, one after the other; _shared_land puts them on their rows."""
        if self._shared_busy:
            return

        urls = self._shared_wanted()

        if not urls:
            return

        self._shared_busy = True

        threading.Thread(target=self._shared_run, args=(urls,), name="shared-files", daemon=True).start()

    def _shared_run(self, urls: list[str]) -> None:
        for url in urls:
            try:
                got = look(url, self.art_dir)
            except OSError:
                self._shared_at[url] = _mono() + AGAIN

                continue
            except Exception:                            # noqa: BLE001
                got = {}

            self._shared_at[url] = float("inf")         # said all it has to say

            self.shared_read.emit(url, got)

        self._shared_busy = False

        self.shared_read.emit("", {})                   # songs queued meanwhile

    def _shared_land(self, url: str, got: dict) -> None:
        if not url:
            self._read_shared()
            return

        for t in self.queue:
            if t.get("path") != url:
                continue

            if got.get("q") and not t.get("q"):
                t["q"] = got["q"]

            if got.get("art") and not t.get("art"):
                t["art"] = t["tag_art"] = got["art"]

        self._note("shared-read", q=SQ.said(got.get("q")), art=bool(got.get("art")))
        self.changed.emit()
