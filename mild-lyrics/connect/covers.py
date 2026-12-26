"""The cover of a song file only the playing device has, fetched off the link it sends ("cov").
Notes: docs/notes/mild-lyrics/connect.md, 2026-12-26."""

from __future__ import annotations

import hashlib
import ipaddress
import pathlib
import re
import threading
import time
import urllib.request

from .wire import note

LINK = re.compile(r"http://([0-9.]{7,15}):[0-9]{1,5}/s/[0-9a-f]{1,128}\.jpg")
MOST = 8 * 1024 * 1024      # bytes of one picture
WAIT = 6.0                  # s for the device to answer
AGAIN = 10.0                # s before a link that gave nothing is tried again
KINDS = (b"\xff\xd8\xff", b"\x89PNG\r\n", b"RIFF")


class _Stay(urllib.request.HTTPRedirectHandler):
    """Nowhere but where the link says."""

    def redirect_request(self, *_a):
        return None


_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}), _Stay)      # past any proxy: it is on this network


def here_only(url: str) -> bool:
    """Whether `url` is a cover's link on a private network."""
    m = LINK.fullmatch(url)

    try:
        return m is not None and ipaddress.IPv4Address(m[1]).is_private
    except ValueError:
        return False


def fetch(url: str, folder: pathlib.Path) -> str:
    """The picture at `url` kept in `folder`: its file URI. Raises OSError or ValueError."""
    with _direct.open(url, timeout=WAIT) as r:
        raw = r.read(MOST + 1)

    if len(raw) > MOST or not raw.startswith(KINDS):
        raise ValueError("no picture")

    kept = folder / (hashlib.sha1(raw).hexdigest() + ".img")       # by the picture: the link is new each time

    if not kept.exists():
        folder.mkdir(parents=True, exist_ok=True)

        new = kept.with_suffix(f".{threading.get_ident()}.new")

        new.write_bytes(raw)
        new.replace(kept)

    return kept.as_uri()


class Covers:
    """The playing device's own cover, for `reading`. A file here, so it is shown and goes no further."""

    def _cover_wanted(self, d: str, st: dict) -> None:
        """Fetch the song's cover on a thread, when only the device has it and it is on this network."""
        url = str(st.get("cov") or "")

        if st.get("art") or url in self._cov_files or not here_only(url) or self._via(d) != "lan":
            return

        now = time.monotonic()

        if now < self._cov_after.get(url, 0.0):
            return

        if len(self._cov_after) > 64:
            self._cov_after.clear()

        self._cov_after[url] = now + WAIT + AGAIN

        folder = self.v.cache_dir() / "local-art"

        def work() -> None:
            try:
                got = fetch(url, folder)
            except Exception:                                # noqa: BLE001
                got = ""

            self._cover_got.emit((url, got))

        threading.Thread(target=work, name="connect-cover", daemon=True).start()

    def _cover_landed(self, url: str, got: str) -> None:
        note("connect-cover", ok=bool(got))

        if not got:
            self._cov_after[url] = time.monotonic() + AGAIN
            return

        if len(self._cov_files) > 256:
            self._cov_files.clear()

        self._cov_files[url] = got

        self.changed.emit()

    def _cover_of(self, st: dict) -> str:
        """The song's cover: the one everybody can load, else the device's own, once it is here. A new
        link for the same song leaves the picture standing until the new one has come."""
        url, k = str(st.get("cov") or ""), st.get("k")

        if st.get("art") or not url:
            return str(st.get("art") or "")

        if url in self._cov_files:
            self._cov = (k, self._cov_files[url])

        return self._cov[1] if self._cov[0] == k else ""
