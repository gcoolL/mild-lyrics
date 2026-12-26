"""The home page's sizes, inks, settings and small helpers."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, QObject
from PyQt6.QtGui import QColor

from home_pages.common import (  # noqa: F401  (the page and its frame read them from here)
    Ctx, DARK, INK, out_now, same_key, shade, tid_of, W_, words_key,
)

NET_POLL = 10.0       # s between connection checks while offline
NET_WATCH = 60.0      # s between them while connected, with Offline on auto
NET_RETRY = 35.0      # s: connected but the sources failed; asked again after their FAIL_WAIT...
NET_RETRIES = 3       # ...this many times, then given up on
PINK = QColor(246, 179, 174)
RED = QColor(180, 50, 45)
BASE = QColor(27, 20, 32)

# answers autoplay (and a queue made from a song) waits on: on landing, the run is made again
AUTO_KEYS = ("radio:", "search:", "artist:", "top:", "related:", "mv:", "songs:", "albums:", "album:")


def _kept(t: dict) -> bool:
    """A queued song autoplay never drops, replaces or reorders: queued by hand, or played already."""
    return not t.get("_auto") or bool(t.get("_reached"))


def fmt_ms(ms: float) -> str:
    """A length as "3:05", "" for none."""
    s = int(round((ms or 0) / 1000))

    return f"{s // 60}:{s % 60:02d}" if s else ""


def LP_hex(tid: str) -> bool:
    """A song_key (hex) rather than a Spotify id."""
    return bool(tid) and all(c in "0123456789abcdef" for c in tid)


class _WordsBridge(QObject):
    """Carries a fetched preview back to the GUI thread."""
    done = pyqtSignal(str, object)


def LS_spicy_made(doc) -> bool:
    import lyric_sources as LS

    return LS.spicy_made(doc)


def LS_apple_instead(tid: str, meta: dict):
    import lyric_sources as LS

    return LS.apple_instead(tid, meta)


def TTML_of(doc) -> str:
    import lyric_doc as SL

    return SL.render(doc, "ttml")


def TL(doc, split: str, threshold: float) -> list[dict]:
    import lyric_doc as SL

    return SL.timeline(doc, split=split, threshold=threshold)


ITEM_KEYS = ("uri", "name", "sub", "path", "_qi", "_pi", "_n", "_i", "head")


def hit_key(h):
    """What a hit is, for "is it the same one": kind and the item's identity, never the
    item by value. A row holds the list it is in (`_list`), the list holds the row, and
    comparing two paints' copies of that by value never ends (RecursionError: the click
    was dropped)."""
    if h is None:
        return None

    kind, payload = h

    if isinstance(payload, dict):
        return (kind,) + tuple(str(payload.get(k, "")) for k in ITEM_KEYS)

    if isinstance(payload, (str, int, float, bool, type(None))):
        return (kind, payload)

    if isinstance(payload, tuple):
        return (kind,) + tuple(hit_key(("", x)) if isinstance(x, dict) else x for x in payload)

    return (kind, type(payload).__name__)


