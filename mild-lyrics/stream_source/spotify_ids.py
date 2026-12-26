"""Spotify ids for songs and artists found elsewhere, from its public pages."""

from __future__ import annotations

import base64
import hashlib
import json
import pathlib
import re
import sys
import threading
import time
import urllib.parse

from .musicbrainz import _mb
from .web import _get, keep_text, norm

SPOTIFY_ARTIST = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?artist/([A-Za-z0-9]{22})")
ARTISTS_FILE: pathlib.Path | None = None     # name -> Spotify artist id, kept (the Resolver sets where)
_artist_ids: dict = {}
_artist_lock = threading.Lock()
ARTIST_AGAIN = 7 * 86400.0                   # an artist MusicBrainz has no Spotify link for: ask in a week


def _embed(kind: str, sid: str) -> dict:
    """The data behind Spotify's public embed player for a track or an album."""
    html = _get(f"https://open.spotify.com/embed/{kind}/{sid}", timeout=8, raw=True)
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.S)

    return json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]


def sp_album(uri: str) -> dict:
    """A Spotify album from its public embed page, for while Spotify is away; it carries
    a pre-release's moment, and its tracks not out yet (unannounced "Track 3" rows too) as locked."""
    e = _embed("album", uri.rsplit(":", 1)[-1])
    pre = bool(e.get("isPreRelease"))
    imgs = [i for i in (e.get("visualIdentity") or {}).get("image") or [] if i.get("url")]
    art = max(imgs, key=lambda i: i.get("maxWidth") or 0)["url"] if imgs else ""
    by = (e.get("subtitle") or "").replace("\xa0", " ")
    when = ((e.get("releaseDate") or {}).get("isoString") or "")
    tracks = [{"uri": t["uri"], "uid": "", "name": t.get("title", ""), "sub": t.get("subtitle", "") or by,
               "artists": [{"name": n.strip(), "uri": ""} for n in (t.get("subtitle") or by).split(",") if n.strip()],
               "album": e.get("name", ""), "album_uri": e.get("uri", uri), "art": art,
               "ms": int(t.get("duration") or 0), "locked": not t.get("isPlayable") and (pre or not t.get("duration"))}
              for t in e.get("trackList") or [] if (t.get("uri") or "").startswith("spotify:track:")]

    return {"uri": e.get("uri", uri), "name": e.get("name", ""), "year": when[:4], "type": e.get("type", "album"),
            "label": "", "art": art, "release": when if e.get("isPreRelease") else "",
            "artists": [{"name": n.strip(), "uri": ""} for n in by.split(",") if n.strip()], "tracks": tracks}


def _sp_state(path: str) -> dict:
    """The data behind one of Spotify's public pages (its initialState), no token needed."""
    html = _get("https://open.spotify.com/" + path, timeout=10, raw=True)
    m = re.search(r'<script id="initialState" type="text/plain">([^<]+)</script>', html)

    return json.loads(base64.b64decode(m.group(1))) if m else {}


def spotify_artist_id(name: str) -> str:
    """An artist's Spotify id: kept from before, else MusicBrainz's link for the artist
    (artists carry it far more often than recordings do)."""
    key = norm(name)

    if not key:
        return ""

    with _artist_lock:
        if not _artist_ids and ARTISTS_FILE is not None:
            try:
                _artist_ids.update(json.loads(ARTISTS_FILE.read_text(encoding="utf-8")))
            except Exception:                                # noqa: BLE001
                pass

        known = _artist_ids.get(key)

    if known and (known.get("id") or time.time() - float(known.get("t") or 0) < ARTIST_AGAIN):
        return known.get("id", "")

    aid = ""
    got = _mb("artist?fmt=json&limit=5&query=" + urllib.parse.quote(f'artist:"{name}"'))

    for a in got.get("artists") or []:
        if norm(a.get("name", "")) != key:
            continue

        for rel in _mb(f"artist/{a['id']}?fmt=json&inc=url-rels").get("relations") or []:
            m = SPOTIFY_ARTIST.search(((rel.get("url") or {}).get("resource")) or "")

            if m:
                aid = m.group(1)

                break

        break

    with _artist_lock:
        _artist_ids[key] = {"id": aid, "t": time.time()}

        if ARTISTS_FILE is not None:
            keep_text(ARTISTS_FILE, json.dumps(_artist_ids))

    return aid


def _track_page(sid: str) -> dict:
    """The track behind Spotify's public page for `sid`: name, artists, playability, albumOfTrack."""
    return ((_sp_state("track/" + sid).get("entities") or {}).get("items") or {}).get("spotify:track:" + sid) or {}


def song_key(title: str, artist: str) -> str:
    """The id a song with no Spotify id is known by: the window's song_key, local_player._key."""
    return hashlib.sha1(f"{title} {artist}".encode("utf-8")).hexdigest()[:22]


def spotify_id(title: str, artist: str, album: str = "", ms: float = 0, trouble: list | None = None,
               clean: bool = False, look_ahead: bool = False) -> str:
    """The Spotify track id Spicy Lyrics' search names `exact` for a song known by name; with
    `trouble` set, empty means "not known yet", not "not on Spotify". One request a song."""
    import lyric_sources as LS

    try:
        return LS.spicy_track_id(title, artist, album, (ms or 0) / 1000.0, clean, look_ahead)
    except LS.SpicyError as e:
        if trouble is not None:
            trouble.append("spicy")

        _said(f"[spotify id] {title}: {e}"[:300])
        return ""


_SAID: set = set()


def _said(msg: str) -> None:
    """A lookup step that could not ask, once per kind of error, to the log (stderr)."""
    kind = msg.split(": ", 1)[-1][:60]

    if kind not in _SAID:
        _SAID.add(kind)
        print(msg, file=sys.stderr, flush=True)


def spotify_id_of(t: dict, trouble: list | None = None, clean: bool = False,
                  look_ahead: bool = False) -> str:
    """spotify_id by the song's own catalogue name first, then by Apple's where that differs.
    Only the catalogue's own album is sent: Apple's can be a compilation's, which the search
    then picks (Empire Ants on Cupid's Playlist, 2026-11-05)."""
    trouble = trouble if trouble is not None else []
    names = [(t.get("src_title") or t.get("title", ""), t.get("src_artist") or t.get("artist", ""),
              t.get("src_album") or ""),
             (t.get("title", ""), t.get("artist", ""), "")]
    seen = set()

    for title, artist, album in names:
        k = (norm(title), norm(artist.split(",")[0]))

        if not title or k in seen:
            continue

        seen.add(k)

        sid = spotify_id(title, artist, album, t.get("ms") or 0, trouble, clean, look_ahead)

        if sid or trouble:
            return sid                       # refused: not asked again by the other name

    return ""
