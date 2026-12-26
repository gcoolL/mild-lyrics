"""The requests: one paced door per service, whether there is a network at all, and names
made comparable."""

from __future__ import annotations

import collections
import concurrent.futures as CF
import functools
import json
import re
import socket
import threading
import time
import unicodedata
import urllib.request
import weakref

from PyQt6.QtCore import pyqtSignal, QObject

from system.chores import keep as keep_text                 # noqa: F401 -- re-exported to this package

UA = "MildLyrics/1.2 (+https://github.com/gcoolL/mild-lyrics)"
DZ = "https://api.deezer.com"
DURATION_SLACK = 3.0          # seconds a stream may differ from the catalogue's length


def youtube_art(url: str) -> bool:
    """Art YouTube handed over: a video frame, or the cover of whichever release YouTube Music's copy
    sits on, which can be a compilation's ("Workout playlist 2020" on Counting Stars, 2026-11-29)."""
    return "ytimg.com/" in (url or "") or "googleusercontent.com/" in (url or "")


DZ_PACE = (40, 5.0)           # Deezer allows 50 asks in 5s per address: at most this many, then wait
DZ_BG = 30                    # ...background asks stop here, so a page being looked at never waits (2026-10-27)

# any of these answering = a connection (YouTube Music too: the streams come from there)
NET_HOSTS = (("api.deezer.com", 443), ("1.1.1.1", 443), ("music.youtube.com", 443))
NET_NEXT = 1.0           # s before the next of them is tried as well

_dz_sent: collections.deque = collections.deque()
_dz_lock = threading.Lock()
_lane = threading.local()             # .bg: this thread's Deezer asks are background (home shelves, autoplay)


def in_lane(bg: bool, fn, *a, **k):
    """fn(*a, **k) with this thread's Deezer asks in the background lane or not."""
    was = getattr(_lane, "bg", False)
    _lane.bg = bg

    try:
        return fn(*a, **k)
    finally:
        _lane.bg = was


def _laned(fn):
    """fn for a pool thread, on the calling thread's lane."""
    bg = getattr(_lane, "bg", False)

    return lambda *a, **k: in_lane(bg, fn, *a, **k)


_pools: weakref.WeakSet = weakref.WeakSet()


class Pool(CF.ThreadPoolExecutor):
    """Threads for looks nobody waits for once the app closes: what is still queued is dropped then
    (close_pools), where Python runs all of it before the process ends."""

    def __init__(self, n: int) -> None:
        super().__init__(n)

        _pools.add(self)

    def submit(self, fn, /, *a, **k) -> CF.Future:
        """As ever; once closed, a future already cancelled (a page still painting asks away)."""
        try:
            return super().submit(fn, *a, **k)
        except RuntimeError:
            f: CF.Future = CF.Future()

            f.cancel()
            return f


def close_pools() -> None:
    for pool in list(_pools):
        pool.shutdown(wait=False, cancel_futures=True)


def _dz_pace() -> None:
    """Wait until one more Deezer ask stays under its quota (one autoplay fill was 41 in 4s);
    a background ask while it leaves DZ_PACE - DZ_BG for the page."""
    n, span = DZ_PACE

    if getattr(_lane, "bg", False):
        n = DZ_BG

    while True:
        with _dz_lock:
            now = time.monotonic()

            while _dz_sent and now - _dz_sent[0] > span:
                _dz_sent.popleft()

            if len(_dz_sent) < n:
                _dz_sent.append(now)
                return

            wait = span - (now - _dz_sent[-n])

        time.sleep(wait + 0.01)


def _get(url: str, data: bytes | None = None, timeout: float = 10.0, raw: bool = False):
    """An address's JSON, or its text with `raw`; Deezer's own asks are paced."""
    dz = url.startswith(DZ)

    if dz:
        _dz_pace()

    req = urllib.request.Request(url, data=data, headers={
        "User-Agent": UA if not raw else "Mozilla/5.0", "Content-Type": "application/json"})

    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()

    if raw:
        return body.decode("utf-8", "replace")

    got = json.loads(body)

    if dz and isinstance(got, dict) and isinstance(got.get("error"), dict):
        # Deezer refuses (quota, bad id) with a 200: a failure, not an empty answer to keep
        raise OSError("Deezer: " + str(got["error"].get("message") or got["error"]))

    return got


def net_up(timeout: float = 4.0) -> bool:
    """Whether any connection out works at all (a bare address too, in case only DNS is down). The
    next host is tried after NET_NEXT without waiting for the last: `timeout` is for all of them."""
    up, over, tried = threading.Event(), threading.Event(), []

    def dial(host) -> None:
        try:
            socket.create_connection(host, timeout).close()
            up.set()
        except OSError:
            pass

        tried.append(host)
        if up.is_set() or len(tried) == len(NET_HOSTS):
            over.set()

    end = time.monotonic() + timeout

    for host in NET_HOSTS:
        was = len(tried)

        threading.Thread(target=dial, args=(host,), daemon=True, name="net-up").start()

        until = time.monotonic() + NET_NEXT

        while not over.wait(0.02) and len(tried) == was and time.monotonic() < until:
            pass

        if up.is_set():
            return True

    over.wait(max(0.0, end - time.monotonic()))
    return up.is_set()


class NetCheck(QObject):
    """net_up off the GUI thread; `done(up)` lands on the GUI thread."""
    done = pyqtSignal(bool)

    def ask(self) -> None:
        threading.Thread(target=lambda: self.done.emit(net_up()), daemon=True).start()


@functools.lru_cache(maxsize=16384)
def norm(s: str) -> str:
    """A name to compare across services: no case, accents, punctuation, brackets or feat clause."""
    s = unicodedata.normalize("NFKD", s or "").lower()
    s = re.sub(r"[\u0300-\u036f]", "", s)              # "vämpp" is "vampp", not "va mpp"
    whole = s
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.sub(r"\b(feat|ft)\.?\b.*", " ", s)
    s = re.sub(r"['’‘ʼ`]", "", s)                     # "isn't" is "isnt", not "isn t"
    out = re.sub(r"[^\w]+", " ", s).strip()

    # A name that is all brackets ("[aether]") keeps them: emptied, every such name was one song
    return out or re.sub(r"[^\w]+", " ", re.sub(r"['’‘ʼ`]", "", whole)).strip()
