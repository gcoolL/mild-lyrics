"""SoundCloud's cover for a song, and the card of a song from both catalogues.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import re
import threading
import time

from .apple_catalogue import apple_card
from .asking import _once, _walking
from .folders import _cache_root, _dict_in, _put
from .names import _near, _norm, _same_artist, _same_song
from .web import _json, _plain_page, _qs

SC_API = "https://api-v2.soundcloud.com"
SC_ID_FILE = _cache_root() / "soundcloud-id.json"
SC_ID_LIFE = 24 * 3600.0
SC_ID_GOOD = 3600.0         # a key read this lately is not why a search found nothing
_SC_ID = re.compile(r'client_id\s*[:=]\s*"([0-9a-zA-Z]{20,})"')
_sc_lock = threading.Lock()


def _sc_client_id(force: bool = False) -> str:
    """The web player's key, cached on disk for a day; with `force` a new one, or "" where the
    one kept is SC_ID_GOOD.

    Read out of the last bundle first: the id lives in one of a dozen scripts
    and it has been in the last few for years, so walking them backwards
    finds it in one fetch rather than twelve.
    """
    with _sc_lock:
        got = _dict_in(SC_ID_FILE)
        left = float(got.get("exp") or 0) - time.time() if got.get("id") else 0.0

        if force and left > SC_ID_LIFE - SC_ID_GOOD:
            return ""

        if left > 0 and not force:
            return str(got["id"])

        try:
            html = _plain_page("https://soundcloud.com/")
        except Exception:                                # noqa: BLE001
            return ""

        for src in reversed(re.findall(r'src="(https://[^"]+\.js)"', html)):
            if not _walking():
                return ""

            try:
                body = _plain_page(src)
            except Exception:                            # noqa: BLE001
                continue

            found = _SC_ID.search(body)

            if not found:
                continue

            cid = found.group(1)

            _put(SC_ID_FILE, json.dumps({"id": cid, "exp": time.time() + SC_ID_LIFE}))

            return cid

        return ""


def _sc_search(cid: str, term: str) -> list:
    if not cid:
        return []

    got = _json(f"{SC_API}/search/tracks?{_qs(q=term, client_id=cid, limit=10)}")
    rows = (got or {}).get("collection")

    return rows if isinstance(rows, list) else []


def _sc_art(url: str, size: int = 500) -> str:
    """SoundCloud's cover at a size worth drawing.

    The search hands over the 100-pixel one. The same file is served at every
    size the site uses, named in the url, and t500x500 is the largest that
    exists for every upload.
    """
    url = str(url or "")

    if not url:
        return ""

    return re.sub(r"-(large|t\d+x\d+|original)\.(jpg|png)$",
                  f"-t{int(size)}x{int(size)}.jpg", url)


def soundcloud_card(meta: dict) -> dict:
    """SoundCloud's cover for this track, matched by title (also after "Artist
    - "), byline required, duration allowed to differ."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()

    if not title or not artist:
        return {}

    return _once(("soundcloud", _norm(title), _norm(artist),
                  round(float(meta.get("length") or 0))),
                 lambda: _soundcloud_card(meta, title, artist))


def _soundcloud_card(meta: dict, title: str, artist: str) -> dict:
    rows = _sc_search(_sc_client_id(), f"{artist} {title}")

    if not rows:
        rows = _sc_search(_sc_client_id(force=True), f"{artist} {title}")

    want = float(meta.get("length") or 0)
    hits = []

    for rank, row in enumerate(rows):
        if not isinstance(row, dict):
            continue

        theirs = str(row.get("title") or "")
        who = str((row.get("user") or {}).get("username") or "")
        names = [theirs] + ([theirs.split(" - ", 1)[1]] if " - " in theirs else [])

        if not any(_same_song(n, title) for n in names):
            continue

        _lead, anyone = _same_artist(who, artist)

        if not anyone:
            continue

        secs = float(row.get("duration") or 0) / 1000.0

        hits.append(((0 if _near(secs, want) else 1, rank), row))

    if not hits:
        return {}

    hits.sort(key=lambda h: h[0])

    row = hits[0][1]
    pub = row.get("publisher_metadata") or {}

    return {
        "album": str(pub.get("album_title") or ""),
        "art": _sc_art(row.get("artwork_url") or ""),
        "explicit": pub.get("explicit") if isinstance(pub.get("explicit"), bool) else None,
        "sure": True,
    }


def track_card(meta: dict) -> dict:
    """What the catalogues know about a track: Apple Music for everything, then
    SoundCloud for the cover; {} where neither knows it."""
    card = dict(apple_card(meta))

    if card.get("art"):
        return card

    other = soundcloud_card(meta)

    if not other:
        return card

    for key, value in other.items():
        if value not in ("", None) and not card.get(key):
            card[key] = value

    return card
