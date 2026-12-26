"""A picked upload's picture and sound links."""

from __future__ import annotations

import json
import pathlib
import re
import threading
import time

from online import yt_captions as YC
from system import chores as CH
from . import common
from .blocked import _blocked, BLOCKED, V4_ONLY
from .choosing import find, OFF
from .common import _fmt, KEEP_FOR, keep_json, KEEP_NONE, PICK_V

_STREAMS: dict = {}         # vid -> (link, seconds, when the link stops working): one lookup per video
AUDIO: dict = {}            # vid -> its smallest sound-only link, from the same lookup (audio_map)
RATE: dict = {}             # vid -> rate_of() its picture stream, from the same lookup
KIND: dict = {}             # vid -> its YouTube category ("Music", "Gaming"), from the same lookup
_STREAM_LOCK = threading.Lock()


def set_width(wide: int) -> None:
    """Keep frames `wide` across, fetching a video tall enough for that."""
    if wide == common.WIDE:
        return

    common.WIDE, common.FMT = wide, _fmt(1080 if wide > 1280 else 720)

    _STREAMS.clear()                     # the links kept are the old size's


def stream(vid: str, fresh: bool = False) -> tuple[str, float]:
    """(picture-only stream link, seconds long) for a video; its caption links go to YC.LINKS.
    Kept until ten minutes before the link expires, so the player and the Store share one lookup
    (each is a page YouTube counts towards its bot check); `fresh` for a link that has gone stale."""
    if OFF[0]():
        raise OSError("offline")

    with _STREAM_LOCK:                                   # (the Store and the next song's map at once: one lookup)
        kept = _STREAMS.get(vid)

        if kept and not fresh and kept[2] - time.time() > 600:
            return kept[0], kept[1]

        import stream_source as SS

        if time.time() < BLOCKED[0]:
            raise RuntimeError("YouTube asked to confirm we are not a bot: not asked for a while")

        v4 = time.time() < V4_ONLY[0]

        def look() -> dict:
            with SS._ytdl({"format": common.FMT}) as y:
                return y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False) or {}

        try:
            info = look()
        except Exception as e:                           # noqa: BLE001
            if not _blocked(e, v4):
                raise

            try:
                info = look()                            # once more, over IPv4
            except Exception as e2:                      # noqa: BLE001
                _blocked(e2, True)
                raise

        YC.LINKS[vid] = YC.links_of(info)
        sound = [f for f in info.get("formats") or [] if f.get("url") and f.get("vcodec") == "none"
                 and f.get("acodec") not in (None, "none") and str(f.get("protocol") or "https").startswith("http")]

        if sound:
            AUDIO[vid] = min(sound, key=lambda f: float(f.get("abr") or f.get("tbr") or 1e9))["url"]

        url, length = info.get("url") or "", float(info.get("duration") or 0)
        # SLIDES was measured on 720p H.264, so that stream is the one rated, whatever is fetched
        usual = [f for f in info.get("formats") or [] if str(f.get("vcodec") or "").startswith("avc1")
                 and str(f.get("protocol")).startswith("http") and 0 < (f.get("height") or 0) <= 720]
        RATE[vid] = rate_of(max(usual, key=lambda f: (f["height"], f.get("tbr") or 0)) if usual else info,
                            length)
        KIND[vid] = next(iter(info.get("categories") or []), "")
        exp = re.search(r"[?&]expire=(\d+)", url)

        if url:
            _STREAMS[vid] = (url, length, float(exp.group(1)) if exp else time.time() + 3600)

    return url, length


def rate_of(info: dict, length: float) -> float | None:
    """Bits a pixel a second of the picture stream yt-dlp chose; None where it does not say."""
    px = float(info.get("width") or 0) * float(info.get("height") or 0)
    size = float(info.get("filesize") or info.get("filesize_approx") or 0)
    bits = size * 8 / length if size and length else float(info.get("vbr") or info.get("tbr") or 0) * 1000

    return bits / px if px and bits else None


class Finder:
    """Which video a song has, kept on disk (an empty answer too, for KEEP_FOR)."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path, self._lock = path, threading.Lock()

        try:
            self.known = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            self.known = {}

    def video_of(self, key: str, title: str, artist: str, length: float) -> str | None:
        """The video's id for `key` (song_key(title, artist)), "" for none; None where YouTube could
        not be asked (asked again next time)."""
        got = self.known.get(key)

        if got and got.get("v") == PICK_V and \
                time.time() - float(got.get("at") or 0) < (KEEP_FOR if got.get("vid") else KEEP_NONE):
            return got.get("vid") or ""

        try:
            vid = find(title, artist, length)
        except Exception:                                # noqa: BLE001
            return None

        with self._lock:
            self.known[key] = {"vid": vid, "at": time.time(), "v": PICK_V}

            keep_json(self.path, CH.json_text(self.known))

        return vid
