"""Spotify's own part: the desktop app's kept token, its Web search, and the ids found for
songs so far. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .apple_catalogue import apple_isrcs
from .asking import TIMEOUT
from .folders import _cache_root, _dict_in, _put

SPOTIFY_IDS = _cache_root() / "spotify-ids.json"
_sp_ids: dict | None = None
_sp_lock = threading.Lock()


SPOTIFY_SESSION = _cache_root() / "spotify-token.json"


def keep_spotify_session(token: str, exp_ms: float) -> None:
    """The desktop app's own token, kept like the Apple Music key is."""
    exp = exp_ms / 1000.0 if exp_ms else time.time() + 3000

    _put(SPOTIFY_SESSION, json.dumps({"token": token, "exp": exp}), mode=0o600)


def _spotify_session() -> tuple[str, float]:
    try:
        got = json.loads(SPOTIFY_SESSION.read_text(encoding="utf-8"))

        return str(got.get("token") or ""), float(got.get("exp") or 0)
    except Exception:                                    # noqa: BLE001
        return "", 0.0


def forget_spotify_session() -> None:
    """Delete the kept desktop token, as Spotify lookup is turned off."""
    try:
        SPOTIFY_SESSION.unlink(missing_ok=True)
    except Exception:                                    # noqa: BLE001
        pass


def spotify_session_left() -> float:
    """Seconds the kept desktop token has left, 0 where there is none."""
    tok, exp = _spotify_session()

    return max(0.0, exp - time.time()) if tok else 0.0


def _spotify_token() -> str:
    """The token kept from the desktop app while it lasts, else ""."""
    if spotify_session_left() > 60:
        return _spotify_session()[0]

    return ""


_WEB_WAIT = [0.0]      # Spotify's Retry-After: no Web API asks before this (monotonic)


def _compilation(album: dict) -> bool:
    """Whether a Web API album is a various-artists compilation, which shares its ISRCs
    with the artist's own release."""
    return (album.get("album_type") == "compilation"
            or any(str(a.get("name") or "").lower() == "various artists"
                   for a in album.get("artists") or []))


def spotify_web_search(meta: dict) -> list[dict] | None:
    """Spotify's catalogue over its Web API in JS_SEARCH's row shape, or None;
    ISRC hits carry "isrc": True. `meta["isrcs"]` overrides Apple's."""
    try:
        tok = _spotify_token()
    except Exception:                                    # noqa: BLE001
        return None

    if not tok or time.monotonic() < _WEB_WAIT[0]:
        return None                                      # none kept, or still in Spotify's "retry after"

    def ask(q: str) -> list[dict]:
        url = ("https://api.spotify.com/v1/search?"
               + urllib.parse.urlencode({"q": q, "type": "track", "limit": 10}))
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {tok}"})

        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            items = ((json.loads(r.read().decode("utf-8")) or {})
                     .get("tracks") or {}).get("items") or []

        return [{"kind": "Track", "uri": str(t.get("uri") or ""),
                 "name": str(t.get("name") or ""),
                 "sub": ", ".join(a.get("name", "") for a in t.get("artists") or []),
                 "ms": int(t.get("duration_ms") or 0),
                 "album": str((t.get("album") or {}).get("name") or ""),
                 "compilation": _compilation(t.get("album") or {})}
                for t in items if isinstance(t, dict)]

    rows: list[dict] = []

    try:
        codes = meta["isrcs"] if "isrcs" in meta else apple_isrcs(meta)    # a song's own codes, given

        for code in (codes or [])[:3]:
            rows += [dict(r, isrc=True) for r in ask(f"isrc:{code}")]

        title = str(meta.get("title") or "").strip()
        artist = str(meta.get("artist") or "").strip()

        if title:
            rows += ask(f"{title} {artist}".strip())

    except urllib.error.HTTPError as e:
        if e.code == 429:
            try:
                wait = float(e.headers.get("Retry-After") or 30)
            except (TypeError, ValueError):
                wait = 30.0

            _WEB_WAIT[0] = time.monotonic() + max(5.0, min(wait, 3600.0))

        return rows or None
    except Exception:                                    # noqa: BLE001
        return rows or None

    return rows


def spotify_id_known(tid: str) -> str | None:
    """A Spotify id found for this song before, kept on disk."""
    global _sp_ids

    with _sp_lock:
        if _sp_ids is None:
            _sp_ids = _dict_in(SPOTIFY_IDS)

        return _sp_ids.get(tid)


def spotify_id_searched(tid: str) -> bool:
    """Whether the kept id for this song came from (or was checked by) Spicy's search."""
    return bool(spotify_id_known("s:" + tid))


def spotify_id_keep(tid: str, sid: str, searched: bool = False) -> None:
    spotify_id_known(tid)

    with _sp_lock:
        _sp_ids[tid] = sid

        if searched:
            _sp_ids["s:" + tid] = 1

        _put(SPOTIFY_IDS, json.dumps(_sp_ids))
