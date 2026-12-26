"""Releases that are announced and not out yet."""

from __future__ import annotations

import json
import pathlib
import re
import threading
import time

import lyric_sources as LS
from .artist_looks import _apple_artists, apple_ask
from .spotify_ids import _sp_state, spotify_artist_id
from .web import keep_text, norm

UPCOMING_FILE: pathlib.Path | None = None   # artist -> its upcoming releases (the home page sets where)
UPCOMING_AGAIN = 86400.0                     # each artist asked once a day
_upcoming: dict = {}
_upcoming_lock = threading.Lock()


def upcoming(name: str, aid: str = "") -> list[dict]:
    """An artist's announced releases not out yet, as album tiles with `release`: Spotify's public
    artist page (the exact moment), else Apple Music's pre-releases (a day, so local midnight)."""
    try:
        aid = aid or spotify_artist_id(name)
        it = (((_sp_state("artist/" + aid).get("entities") or {}).get("items") or {})
              .get("spotify:artist:" + aid) or {}) if aid else {}
    except Exception:                                        # noqa: BLE001
        it = {}

    if it:
        d = ((it.get("preReleaseV2") or {}).get("data")) or {}
        when = (d.get("preReleaseEndDateTime") or {}).get("isoString") or ""

        if not (d.get("uri") and when):
            return []

        srcs = [s for s in (d.get("coverArt") or {}).get("sources") or [] if s.get("url")]

        return [{"uri": d["uri"], "kind": "album", "name": d.get("name", ""), "sub": name, "by": name, "release": when,
                 "art": max(srcs, key=lambda s: s.get("width") or 0)["url"] if srcs else "",
                 "type": (d.get("contentTypeName") or "album").lower()}]

    return apple_upcoming(name)


def upcoming_kept(name: str, aid: str = "") -> list[dict]:
    """upcoming(), kept a day on disk: the home page's Coming soon asks about many artists at each start."""
    key = norm(name)

    with _upcoming_lock:
        if not _upcoming and UPCOMING_FILE is not None:
            try:
                _upcoming.update(json.loads(UPCOMING_FILE.read_text(encoding="utf-8")))
            except Exception:                                # noqa: BLE001
                pass

        was = _upcoming.get(key)

    if was and time.time() - float(was.get("t") or 0) < UPCOMING_AGAIN:
        return was.get("rows") or []

    rows = upcoming(name, aid)

    with _upcoming_lock:
        _upcoming[key] = {"t": time.time(), "rows": rows}

        if UPCOMING_FILE is not None:
            keep_text(UPCOMING_FILE, json.dumps(_upcoming))

    return rows


def apple_upcoming(name: str) -> list[dict]:
    """Apple Music's pre-releases by the artist called `name`; Apple has no page here, so no uri."""
    who = next((a for a in _apple_artists(name) if norm((a.get("attributes") or {}).get("name", "")) == norm(name)), None)

    if who is None:
        return []

    today = time.strftime("%Y-%m-%d")
    out = []

    for a in apple_ask(f"/artists/{who['id']}/albums?limit=25&sort=-releaseDate").get("data") or []:
        at = a.get("attributes") or {}
        day = at.get("releaseDate") or ""

        if at.get("isPrerelease") and day > today:
            out.append({"uri": "", "kind": "album", "name": re.sub(r" - (Single|EP)$", "", at.get("name", "")),
                        "sub": name, "by": name, "release": f"{day}T00:00:00", "type": "album",
                        "art": LS.apple_art(at["artwork"], 600) if at.get("artwork") else ""})

    return out
