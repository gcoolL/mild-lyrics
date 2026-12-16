"""Songs Mild Lyrics plays itself without having the file: a catalogue for when
Spotify is not there (Deezer's public API), and a resolver that turns a track
into a stream (YouTube, through yt-dlp) and a Spotify id (for Spicy Lyrics).

Notes: docs/notes/mild-lyrics/home_page.md, "streaming".
"""
from __future__ import annotations

import base64
import collections
import concurrent.futures as CF
import csv
import functools
import hashlib
import html
import io
import json
import pathlib
import re
import socket
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from PyQt6.QtCore import QObject, pyqtSignal

import autoplay as AP
import genres as GENRES
import home_data as HD
import lyric_sources as LS
import yt_captions as YC

UA = "MildLyrics/1.2 (+https://github.com/gcoolL/mild-lyrics)"
DZ = "https://api.deezer.com"
EMBED = "https://open.spotify.com/embed/track/"
DURATION_SLACK = 3.0          # seconds a stream may differ from the catalogue's length


def youtube_art(url: str) -> bool:
    """Art YouTube handed over: a video frame, or the cover of whichever release YouTube Music's copy
    sits on, which can be a compilation's ("Workout playlist 2020" on Counting Stars, 2026-11-29)."""
    return "ytimg.com/" in (url or "") or "googleusercontent.com/" in (url or "")
DZ_PACE = (40, 5.0)           # Deezer allows 50 asks in 5s per address: at most this many, then wait
DZ_BG = 30                    # ...background asks stop here, so a page being looked at never waits (2026-10-27)
# any of these answering = a connection (YouTube Music too: the streams come from there)
NET_HOSTS = (("api.deezer.com", 443), ("1.1.1.1", 443), ("music.youtube.com", 443))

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
    """Whether any connection out works at all (a bare address too, in case only DNS is down)."""
    for host in NET_HOSTS:
        try:
            socket.create_connection(host, timeout).close()
            return True
        except OSError:
            continue
    return False


class NetCheck(QObject):
    """net_up off the GUI thread; `done(up)` lands on the GUI thread."""
    done = pyqtSignal(bool)

    def ask(self) -> None:
        threading.Thread(target=lambda: self.done.emit(net_up()), daemon=True).start()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").lower()
    s = re.sub(r"[\u0300-\u036f]", "", s)              # "vämpp" is "vampp", not "va mpp"
    whole = s
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.sub(r"\b(feat|ft)\.?\b.*", " ", s)
    s = re.sub(r"['’‘ʼ`]", "", s)                     # "isn't" is "isnt", not "isn t"
    out = re.sub(r"[^\w]+", " ", s).strip()
    # A name that is all brackets ("[aether]") keeps them: emptied, every such name was one song
    return out or re.sub(r"[^\w]+", " ", re.sub(r"['’‘ʼ`]", "", whole)).strip()


# ================================================================ Deezer
def _dz_cover(*objs) -> str:
    """The cover of the first of `objs` (Deezer albums or tracks) that has one. A pre-release's own
    album object leaves cover_xl empty (Breaking Benjamin's Endless) but still names the image by
    its md5_image, which the CDN serves."""
    for o in objs:
        if isinstance(o, dict) and (o.get("cover_xl") or o.get("cover_big")):
            return o.get("cover_xl") or o.get("cover_big")
    for o in objs:
        md5 = o.get("md5_image") if isinstance(o, dict) else ""
        if md5 and re.fullmatch(r"[0-9a-f]{32}", md5) and o.get("type", "album") in ("album", "track"):
            return f"https://cdn-images.dzcdn.net/images/cover/{md5}/1000x1000-000000-80-0-0.jpg"
    return ""


def _dz_track(t: dict, album: dict | None = None) -> dict | None:
    if not isinstance(t, dict) or not t.get("id"):
        return None
    al = t.get("album") or album or {}
    ar = t.get("artist") or {}
    names = [c.get("name") for c in (t.get("contributors") or []) if c.get("name")] or [ar.get("name", "")]
    return {"uri": f"deezer:track:{t['id']}", "uid": "", "name": t.get("title") or "",
            "sub": ", ".join(n for n in names if n),
            "artists": [{"name": ar.get("name", ""), "uri": f"deezer:artist:{ar['id']}" if ar.get("id") else ""}],
            "album": al.get("title", ""), "album_uri": f"deezer:album:{al['id']}" if al.get("id") else "",
            "art": _dz_cover(al, t), "ms": int(t.get("duration") or 0) * 1000,
            "plays": int(t.get("rank") or 0), "isrc": t.get("isrc") or "", "kind": "track",
            "clean": t.get("explicit_content_lyrics") == 3,     # Deezer's 3: the edited (clean) cut
            "disc": int(t.get("disk_number") or 0), "no": int(t.get("track_position") or 0)}


def _dz_album(a: dict, artist: dict | None = None) -> dict:
    ar = a.get("artist") or artist or {}
    day = a.get("release_date") or ""
    year = day[:4]
    return {"uri": f"deezer:album:{a['id']}", "kind": "album", "name": a.get("title", ""),
            "sub": ar.get("name", "") + (f" · {year}" if year and ar.get("name") else year), "year": year,
            "artists": [{"name": ar.get("name", ""), "uri": f"deezer:artist:{ar['id']}"}] if ar.get("id") else [],
            "art": _dz_cover(a), "type": (a.get("record_type") or "").lower(),
            "date": day, "count": int(a.get("nb_tracks") or 0),
            "release": f"{day}T00:00:00" if day > time.strftime("%Y-%m-%d") else ""}   # out at local midnight


def _dz_artist(a: dict) -> dict:
    out = {"uri": f"deezer:artist:{a['id']}", "kind": "artist", "name": a.get("name", ""), "sub": "Artist",
           "art": a.get("picture_xl") or a.get("picture_big") or "", "fans": int(a.get("nb_fan") or 0)}
    if a.get("nb_album") is not None:       # left out where Deezer did not say: unknown is not none
        out["n_albums"] = int(a.get("nb_album") or 0)
    return out


def best_artist(artists: list, name: str):
    """The artist called `name`: spelt exactly that first, then the best-known of the names that
    only match without punctuation. Deezer lists "NF!" (48 fans) before NF (661k) for "NF".
    An exact spelling with no albums of its own gives way to a better-known namesake that has some:
    Deezer keeps a renamed artist's new spelling as an artist of guest credits alone ("JAŸ-Z", 3.9k
    fans, 0 albums) beside the real page ("JAY Z", 3.6M fans, 67 albums) (2026-12-10)."""
    same = [a for a in artists if norm(a.get("name", "")) == norm(name)]
    if not same:
        return None
    pick = max(same, key=lambda a: (a.get("name", "").casefold() == (name or "").casefold(),
                                    int(a.get("fans") or 0)))
    if pick.get("n_albums") == 0:
        own = [a for a in same if a.get("n_albums") and int(a.get("fans") or 0) > int(pick.get("fans") or 0)]
        if own:
            return max(own, key=lambda a: int(a.get("fans") or 0))
    return pick


def spelt_like(hits: list, name: str, said):
    """The hit named `name`: spelt exactly, then differing in case or accents, then only without
    punctuation. YouTube Music's "Yves" came before "Yves!" for "Yves!", and norm() made them one."""
    def bare(s: str) -> str:
        s = unicodedata.normalize("NFKD", s or "").casefold()
        return " ".join("".join(ch for ch in s if not unicodedata.combining(ch)).split())
    for same in (lambda s: s == name, lambda s: bare(s) == bare(name), lambda s: norm(s) == norm(name)):
        got = next((h for h in hits if same(said(h))), None)
        if got is not None:
            return got
    return None


def _id(uri: str) -> str:
    return uri.rsplit(":", 1)[-1]


DZ_NOISE = re.compile(r"[\"“”]|…|\.{2,}|(?<!\S)-+(?!\S)")


def dz_query(q: str) -> str:
    """What Deezer is asked for a typed search: its parser reads quotes as a phrase, a lone dash as
    "not", and an ellipsis as a word, so "…a sign of the times..." matched Everything Suxxx alone."""
    q = re.sub(r"[’‘ʼ]", "'", q)
    return " ".join(DZ_NOISE.sub(" ", q).split()) or q


def dz_search(q: str) -> dict:
    q = dz_query(q)
    qq = urllib.parse.quote(q)
    with CF.ThreadPoolExecutor(3) as ex:
        get = _laned(_get)
        ft = ex.submit(get, f"{DZ}/search?q={qq}&limit=25")
        fa = ex.submit(get, f"{DZ}/search/artist?q={qq}&limit=12")
        fb = ex.submit(get, f"{DZ}/search/album?q={qq}&limit=12")
        tracks = [x for x in (_dz_track(t) for t in (ft.result().get("data") or [])) if x]
        artists = [_dz_artist(a) for a in (fa.result().get("data") or []) if a.get("id")]
        albums = [_dz_album(a) for a in (fb.result().get("data") or []) if a.get("id")]
    tracks = _plain_before_versions(q, _guests_of_twins(tracks))
    top = ""
    named = best_artist(artists, q)
    genre = genre_of(q)
    album = None if genre else _named_album(q, albums, tracks, artists, named)
    got = None if album is None else _album_leads(album, tracks, artists, albums)
    if got is not None:
        return got
    if genre and (named is None or named.get("fans", 0) < GENRE_OVER_FANS):
        got = dz_genre(genre, q)
        if got["tracks"]:
            if len(got["artists"]) < 4:                 # too few of its own: the names Deezer found
                got["artists"] += [a for a in artists if a["uri"] not in got["uris"]]
            return {"tracks": got["tracks"] + [t for t in tracks if t["uri"] not in got["uris"]],
                    "artists": got["artists"], "albums": albums, "playlists": [], "top": got["uri"],
                    "top_item": got["item"]}
    if named is not None:
        top = named["uri"]
        if sum(any(a.get("uri") == named["uri"] for a in t.get("artists") or []) for t in tracks[:5]) >= 2:
            tracks = _own_songs_first(tracks, named)
    elif tracks:
        said = _title_and_artist(q, tracks) or _catalogue_song(q, tracks)
        if said is not None:
            tracks = [t for t in tracks if t["uri"] != said["uri"]]
            # its other releases with it: "v0yager - starset" led with the album's, the single 14th
            k = (_song_title_key(said.get("name", "")), (said.get("artists") or [{}])[0].get("uri"))
            also = [t for t in tracks if (_song_title_key(t.get("name", "")),
                                          (t.get("artists") or [{}])[0].get("uri")) == k]
            if k[0] not in _song_title_key(q):              # found by its styled spelling: asked for by its own
                by = (said.get("artists") or [{}])[0].get("name", "")    # ("voyager starset" had no single)
                try:
                    more = _laned(_get)(f"{DZ}/search?limit=10&q=" + urllib.parse.quote(
                        f'artist:"{by}" track:"{said.get("name", "")}"')).get("data") or []
                except (OSError, ValueError):
                    more = []
                have = {t["uri"] for t in tracks} | {said["uri"]}
                also += [x for x in (_dz_track(r) for r in more) if x and x["uri"] not in have
                         and (_song_title_key(x["name"]), (x.get("artists") or [{}])[0].get("uri")) == k]
            tracks = [said] + also + [t for t in tracks if t is not said and t not in also]
            have = {a["uri"] for a in artists}
            artists = [dict(a, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(a['uri'])}/image?size=xl")
                       for a in said.get("artists") or [] if a.get("uri") and a["uri"] not in have] + artists
        else:
            tracks, artists = _title_points_to_artists(q, tracks, artists)
        top = tracks[0]["uri"]
    return {"tracks": tracks, "artists": artists, "albums": albums, "playlists": [], "top": top}


def _album_base(name: str) -> tuple[str, bool]:
    """An album's title as _song_title_key, an edition tag dropped ("Hybrid Theory (Bonus Edition)"),
    and whether it had one."""
    m = VERSION_TAG.match(name or "")
    if m and (m.group(2) or m.group(3) or "").strip():
        return _song_title_key(m.group(1)), True
    return _song_title_key(name), False


def _fans_of(uri: str, artists: list) -> int:
    got = next((a for a in artists if a.get("uri") == uri), None)
    if got is not None and got.get("fans"):
        return int(got["fans"])
    try:
        return int(_get(f"{DZ}/artist/{_id(uri)}").get("nb_fan") or 0)
    except (OSError, ValueError):
        return 0


def _named_album(q: str, albums: list, tracks: list, artists: list, named) -> dict | None:
    """The album `q` names, by its title alone or with its artist's name, to lead the search.
    "Hybrid Theory" led with a tribute act called that (74225) and its songs, Linkin Park's album
    second in the albums row. Not a single, not where a song by someone else has that name ("numb"),
    and not over an artist spelt exactly as typed who is at least as known (self-titled albums)."""
    qk = _song_title_key(q)
    if len(qk) < 3:
        return None
    hits = []
    for i, a in enumerate(albums):
        if a.get("type") == "single" or not a.get("artists"):
            continue
        key, edition = _album_base(a.get("name", ""))
        ak = _song_title_key(a["artists"][0].get("name", ""))
        if key and (qk == key or (ak and qk in (key + ak, ak + key))):
            hits.append((edition, i, a))
    if not hits:
        return None
    album = min(hits, key=lambda h: h[:2])[2]
    lead = album["artists"][0].get("uri", "")
    if named is not None and named.get("uri") == lead:
        return None                         # self-titled ("Weezer"): the artist, whose page has it
    fans = _fans_of(lead, artists)
    if named is not None and named.get("name", "").casefold() == q.strip().casefold()             and int(named.get("fans") or 0) >= fans:
        return None
    others = {}
    for t in tracks[:5]:
        by = (t.get("artists") or [{}])[0].get("uri")
        if by and by != lead and _song_title_key(t.get("name", "")) == qk:
            others.setdefault(by, None)
    for by in list(others)[:2]:             # a song of that name by someone at least as known: "numb"
        if _fans_of(by, artists) >= fans:
            return None
    return album


def _one_song_release(album: dict, own: list) -> bool:
    """A release that is one song in several cuts, named for it: Gunna's "fukumean" EP is the song
    sped up, chopped 'n screwed, reversed and instrumental, and led "fukumean" with its most played cut."""
    base = _album_base(album.get("name", ""))[0]

    def root(name: str) -> str:
        name = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]", "", name, flags=re.I)
        m = VERSION_TAG.match(name)
        return _song_title_key(m.group(1) if m else name)
    return bool(base) and len(own) > 1 and all(root(t.get("name", "")) == base for t in own)


def _album_leads(album: dict, tracks: list, artists: list, albums: list) -> dict | None:
    """The search answered by an album: its songs most played first, then the album artist's, then
    the rest; the album artist first among the artists, its other editions after it. None for one
    song's cuts named for it, which the song itself answers."""
    lead = album["artists"][0]
    try:
        full = dz_album(album["uri"])
        own = sorted(full.get("tracks") or [], key=lambda t: -t.get("plays", 0))
        item = dict(album, **{k: full[k] for k in ("tracks", "date", "type", "label") if full.get(k)})
    except Exception:                                        # noqa: BLE001
        own, item = [], album
    if _one_song_release(album, own):
        return None
    item["sub"] = " · ".join(x for x in (lead.get("name", ""), album.get("year") or (item.get("date") or "")[:4]) if x)
    have = {t["uri"] for t in own} | {_song_title_key(t.get("name", "")) for t in own}
    rest = [t for t in tracks if t["uri"] not in have and _song_title_key(t.get("name", "")) not in have]
    by = [t for t in rest if (t.get("artists") or [{}])[0].get("uri") == lead.get("uri")]
    rest = by + [t for t in rest if t not in by]
    a0 = next((a for a in artists if a.get("uri") == lead.get("uri")), None) or dict(
        lead, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(lead['uri'])}/image?size=xl")
    base = _album_base(album.get("name", ""))[0]
    seen = {(album.get("name", "").casefold(), lead.get("uri"))}
    kept = []
    for a in albums:                        # Deezer lists some releases twice, under two ids
        k = (a.get("name", "").casefold(), (a.get("artists") or [{}])[0].get("uri"))
        if a is not album and k not in seen:
            seen.add(k)
            kept.append(a)
    same = [a for a in kept if _album_base(a.get("name", ""))[0] == base
            and (a.get("artists") or [{}])[0].get("uri") == lead.get("uri")]
    return {"tracks": own + rest, "artists": [a0] + [a for a in artists if a.get("uri") != lead.get("uri")],
            "albums": [album] + same + [a for a in kept if a not in same],
            "playlists": [], "top": album["uri"], "top_item": item}


GENRE_OVER_FANS = 200_000   # an artist named like the genre leads only past this many fans ("Metal" has 16k)
GENRE_LISTS = 3             # playlists fused into a genre's songs
GENRE_SONGS = 50


def genre_of(q: str) -> str:
    """The genre `q` names, as Deezer's playlists are asked for it, else ""."""
    k = " ".join(q.casefold().replace("’", "'").split())
    if k in GENRES.EXTRA:
        return GENRES.EXTRA[k]
    return k if k in GENRES.MUSICBRAINZ else ""


def dz_genre(genre: str, typed: str) -> dict:
    """A genre's songs: the Deezer playlists named for it (its editors' first), fused by rank so
    the songs several agree on lead. Searching "rock" found songs titled Rock, not rock."""
    words = norm(genre).split()
    got = _get(f"{DZ}/search/playlist?q={urllib.parse.quote(genre)}&limit=25").get("data") or []
    named = [p for p in got if p.get("id") and all(w in norm(p.get("title", "")).split() for w in words)
             and int(p.get("nb_tracks") or 0) >= 15]
    named.sort(key=lambda p: "deezer" not in ((p.get("user") or {}).get("name") or "").casefold())
    lists = []
    for p in named[:GENRE_LISTS]:
        try:
            lists.append(dz_playlist(f"deezer:playlist:{p['id']}")["tracks"][:GENRE_SONGS])
        except (OSError, ValueError, KeyError):
            continue
    tracks = [{k: v for k, v in t.items() if k != "_fused"} for t in AP.fuse(lists)][:GENRE_SONGS]
    count: dict = {}
    for t in tracks:
        for a in t.get("artists") or []:
            if a.get("uri"):
                count[a["uri"]] = count.get(a["uri"], (0, a))[0] + 1, a
    artists = [dict(a, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(a['uri'])}/image?size=xl")
               for n, a in sorted(count.values(), key=lambda x: -x[0]) if n >= 2][:12]
    name = typed.strip() if typed.strip().casefold() == genre else genre
    uri = "genre:" + genre
    item = {"uri": uri, "kind": "genre", "name": name[:1].upper() + name[1:], "sub": f"{len(tracks)} songs",
            "art": (tracks[0].get("art") if tracks else ""), "tracks": tracks}
    return {"uri": uri, "item": item, "tracks": tracks, "artists": artists,
            "uris": {t["uri"] for t in tracks} | {a["uri"] for a in artists}}


GENRE_PAGE_ARTISTS = 18


def genre_key(name: str) -> str:
    """A genre's name to compare and keep pages by: "Hard Rock" -> "hard rock"."""
    return " ".join((name or "").casefold().replace("’", "'").split())


def genre_page(name: str) -> dict:
    """A genre's page (an album's genre clicked, "Hard Rock"): dz_genre's songs, the albums they
    come from (their singles left out) and every artist with a song in it, most songs first.
    `name` as Apple Music or Deezer spells it; GENRES.ASKED says how a few are asked."""
    k = genre_key(name)
    got = dz_genre(GENRES.ASKED.get(k) or genre_of(k) or k, name)
    tracks = got["tracks"]
    albums, seen = [], set()
    for t in tracks:
        u, title = t.get("album_uri") or "", t.get("album") or ""
        if not u or u in seen or not title:
            continue
        seen.add(u)
        if _song_title_key(title) == _song_title_key(t.get("name", "")):
            continue                        # the song's own single
        lead = (t.get("artists") or [{}])[0]
        albums.append({"uri": u, "kind": "album", "name": title, "art": t.get("art", ""),
                       "sub": lead.get("name", ""), "by": lead.get("name", ""), "artists": [lead] if lead else []})
    count: dict = {}
    for i, t in enumerate(tracks):
        for a in t.get("artists") or []:
            if a.get("uri"):
                n, first, _a = count.get(a["uri"], (0, i, a))
                count[a["uri"]] = (n + 1, first, a)
    artists = [dict(a, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(a['uri'])}/image?size=xl")
               for _n, _i, a in sorted(count.values(), key=lambda c: (-c[0], c[1]))][:GENRE_PAGE_ARTISTS]
    return {"name": name, "uri": "genre:" + k, "tracks": tracks, "albums": albums, "artists": artists}


VERSION_TAG = re.compile(r"^(.*?\S)\s*(?:[\(\[]([^\)\]]*)[\)\]]|\s-\s(.*))$")


TWIN_READS = 12    # songs re-read per search to tell same-named versions apart


def _guests_of_twins(tracks: list) -> list:
    """Same title by the same lead: each re-read whole for its guests, which Deezer's search leaves out.
    Imagine Dragons' Take Me to the Beach came back four times, with Ado, Baker Boy, Jungeli and alone."""
    seen: dict = {}
    for t in tracks:
        k = (_song_title_key(t.get("name", "")), (t.get("artists") or [{}])[0].get("uri"))
        seen[k] = seen.get(k, 0) + 1
    twins = [t for t in tracks if seen[(_song_title_key(t.get("name", "")),
                                       (t.get("artists") or [{}])[0].get("uri"))] > 1][:TWIN_READS]
    if not twins:
        return tracks
    get = _laned(_get)
    try:
        with CF.ThreadPoolExecutor(4) as ex:
            full = dict(zip((t["uri"] for t in twins), ex.map(lambda t: get(f"{DZ}/track/{_id(t['uri'])}"), twins)))
    except (OSError, ValueError):
        return tracks
    out = []
    for t in tracks:
        got = _dz_track(full[t["uri"]]) if isinstance(full.get(t["uri"]), dict) else None
        out.append(dict(t, sub=got["sub"]) if got and got["sub"] else t)
    return out


def _plain_before_versions(q: str, tracks: list) -> list:
    """A remix or other version nobody typed goes after the plain song by the same artist, and after
    its single, which joins it. Deezer put "Do It (Yves Remix)" before underscores' own "Do It" for
    "do it underscores", and "fukumean" had Gunna's single 7th, after its cuts and "umean"."""
    typed = set(re.findall(r"\w+", q.casefold()))

    def split(t) -> tuple:
        name = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]", "", t.get("name", ""), flags=re.I)
        m = VERSION_TAG.match(name)
        lead = (t.get("artists") or [{}])[0].get("uri")
        if m and not set(re.findall(r"\w+", (m.group(2) or m.group(3) or "").casefold())) <= typed:
            return _song_title_key(m.group(1)), lead, True
        return _song_title_key(name), lead, False
    keys = [split(t) for t in tracks]
    plain = {k[:2] for k in keys if not k[2]}
    first: dict = {}
    for i, k in enumerate(keys):
        if not k[2]:
            first.setdefault(k, i)

    def moved(i: int) -> bool:      # a version, or a release named for the song that other songs parted
        k = keys[i]                 # from it (compilations stay put)
        if k[2]:
            return k[:2] in plain
        return (_album_base(tracks[i].get("album", ""))[0] == k[0]
                and any(x[:2] != k[:2] for x in keys[first[k] + 1:i]))
    out = [t for i, t in enumerate(tracks) if not moved(i)]
    later = sorted(((t, keys[i]) for i, t in enumerate(tracks) if moved(i)), key=lambda p: p[1][2])
    for t, k in later:                      # its singles first, then its versions, each after the song
        at = next(i for i, x in enumerate(out) if split(x) == (k[0], k[1], False))
        while at + 1 < len(out) and split(out[at + 1])[:2] == k[:2]:
            at += 1
        out.insert(at + 1, t)
    return out


def _title_and_artist(q: str, tracks: list):
    """The song `q` names as its title and one of its artists, in either order, best played first.
    "without you the kid laroi" led with Descape's "Without You (The Kid Laroi Cover)". As spelt,
    else with a styled spelling undone: "voyager starset" is Starset's "v 0 y a g e r"."""
    for key in (_song_title_key, _loose_key):
        qk = key(q)
        best = None
        for t in tracks:
            name = key(t.get("name", ""))
            m = VERSION_TAG.match(t.get("name", ""))
            names = {name, key(m.group(1))} if m else {name}
            for a in t.get("artists") or []:
                ak = key(a.get("name", ""))
                if ak and any(n and qk in (n + ak, ak + n) for n in names):
                    if best is None or t.get("plays", 0) > best.get("plays", 0):
                        best = t
                    break
        if best is not None:
            return best
    return None


CATALOGUE_RELEASES = 30   # releases read when a typed song is missing from Deezer's search


def _catalogue_song(q: str, tracks: list):
    """The song `q` names by an artist among the hits, read off that artist's releases: Deezer's
    index can miss a song outright ("lost al3jandro" found Loca; Lost is on Bury Me with My Gold)."""
    words = norm(q).split()
    seen = set()
    for t in tracks[:10]:
        ar = (t.get("artists") or [{}])[0]
        aw = norm(ar.get("name", "")).split()
        if not ar.get("uri") or ar["uri"] in seen or not aw or len(aw) >= len(words):
            continue
        seen.add(ar["uri"])
        if words[-len(aw):] == aw:
            rest = words[:-len(aw)]
        elif words[:len(aw)] == aw:
            rest = words[len(aw):]
        else:
            continue
        want = _loose_key(" ".join(rest))                   # "voyager" is "v 0 y a g e r"
        if any(want in (_loose_key(x.get("name", "")), _loose_key(x.get("album", "")))
               for x in tracks if (x.get("artists") or [{}])[0].get("uri") == ar["uri"]):
            continue        # the index has it, or the words name one of its albums: nothing to look for
        try:
            albums = (_get(f"{DZ}/artist/{_id(ar['uri'])}/albums?limit=100").get("data") or [])
            albums = [a for a in albums if a.get("id")][:CATALOGUE_RELEASES]
            get = _laned(_get)
            with CF.ThreadPoolExecutor(4) as ex:
                lists = list(ex.map(lambda a: (a, get(f"{DZ}/album/{a['id']}/tracks?limit=100")), albums))
        except (OSError, ValueError):
            continue
        hits = []
        for a, got in lists:
            for x in got.get("data") or []:
                m = VERSION_TAG.match(x.get("title", ""))
                if _loose_key(x.get("title", "")) == want:
                    hits.append((0, -int(x.get("rank") or 0), x, a))
                elif m and _loose_key(m.group(1)) == want:
                    hits.append((1, -int(x.get("rank") or 0), x, a))
        if hits:
            _, _, x, a = min(hits, key=lambda h: h[:2])
            return _dz_track(x, a)
    return None


TITLE_ARTISTS = 2     # a name matched by songs of at most this many lead artists is one song's


def _title_points_to_artists(q: str, tracks: list, artists: list) -> tuple[list, list]:
    """A search that is one song's name ("nastywerk": "NASTYWERKKKK!" by femtanyl & ISSBROKIE):
    that song, then its artists' top songs, before the songs that only share a word with it.
    Only where few artists have a song called that, so "believer" is left alone."""
    qk = _song_title_key(q)
    if len(qk) < 4:
        return tracks, artists

    def close(t) -> bool:
        k = _song_title_key(t.get("name", ""))
        return k.startswith(qk) and len(qk) >= 0.6 * len(k)     # all that was typed, and most of the name
    hits = sorted((t for t in tracks if close(t)), key=lambda t: -t.get("plays", 0))
    leads = {(t.get("artists") or [{}])[0].get("uri") for t in hits}
    if not hits or len(leads) > TITLE_ARTISTS:
        return tracks, artists
    anchor = hits[0]
    try:
        full = _get(f"{DZ}/track/{_id(anchor['uri'])}")
        credited = [_dz_artist(c) for c in full.get("contributors") or [] if c.get("id")]
    except Exception:                                        # noqa: BLE001
        credited = []
    credited = credited or [dict(a, kind="artist", sub="Artist") for a in anchor.get("artists") or [] if a.get("uri")]
    lists = []
    for a in credited[:3]:
        try:
            lists.append(dz_top(a["uri"])["tracks"])
        except Exception:                                    # noqa: BLE001
            pass
    more = [x[i] for i in range(max([len(x) for x in lists] or [0])) for x in lists if i < len(x)]
    out, seen = [], set()
    for t in hits + more + tracks:
        k = (_song_title_key(t.get("name", "")), (t.get("artists") or [{}])[0].get("uri"))
        if t["uri"] not in seen and k not in seen:
            seen |= {t["uri"], k}
            out.append(t)
    have = {a["uri"] for a in credited}
    return out, credited + [a for a in artists if a.get("uri") not in have]


def _own_songs_first(tracks: list, artist: dict) -> list:
    """A search for an artist: their own songs first, by Apple Music's top songs, then the rest
    as Deezer had them. Deezer ranked "harvest sky" (Oklou's, underscores featured) first."""
    try:
        order = apple_top_songs(artist.get("name", ""))
    except Exception:                                        # noqa: BLE001
        order = []
    at = {t: i for i, t in reversed(list(enumerate(order)))}
    own, seen = [], set()
    for t in tracks:
        k = _song_title_key(t.get("name", ""))
        if (t.get("artists") or [{}])[0].get("uri") == artist["uri"] and k not in seen:
            seen.add(k)                  # another release of a title already led with goes with the rest
            own.append(t)
    own.sort(key=lambda t: at.get(_song_title_key(t.get("name", "")), len(at)))   # stable: Deezer's otherwise
    ids = {id(t) for t in own}
    return own + [t for t in tracks if id(t) not in ids]


def _song_title_key(title: str) -> str:
    """A title to compare across catalogues: a feat clause dropped, a remix or version kept."""
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]|\s+(?:feat|ft)\.?\s.*$", "",
               title or "", flags=re.I)
    return re.sub(r"[\W_]+", "", t.casefold())


_LEET = str.maketrans("013457", "oieast")


def _loose_key(title: str) -> str:
    """_song_title_key with a styled spelling undone: spaces were already gone, digits standing for
    letters are read as them, so Starset's "v 0 y a g e r" is voyager and "n0stalg1a" nostalgia.
    Tried after the plain key across artists ("7 rings" is no one's "t rings"), and alone within one
    artist's own releases."""
    return _song_title_key(title).translate(_LEET)


def _dz_album_tracks(i: str) -> list[dict]:
    """Every song of an album, with its disc and its number on it. The album object's own list
    stops at 25 (a 57-song deluxe edition showed under half) and says nothing of discs."""
    out, url = [], f"{DZ}/album/{i}/tracks?limit=200"
    while url and len(out) < 1000:
        got = _get(url)
        out += got.get("data") or []
        url = got.get("next") if str(got.get("next") or "").startswith(DZ) else ""
    return out


def dz_album(uri: str) -> dict:
    i = _id(uri)
    with CF.ThreadPoolExecutor(2) as ex:
        ft = ex.submit(_laned(_dz_album_tracks), i)
        a = _get(f"{DZ}/album/{i}")
        try:
            rows = ft.result() or []
        except Exception:                                    # noqa: BLE001
            rows = []
    rows = rows or ((a.get("tracks") or {}).get("data") or [])
    out = _dz_album(a)
    ar = a.get("artist") or {}
    tracks = [x for x in (_dz_track(t, a) for t in rows) if x]
    if out.get("release"):              # a pre-release: only the songs already out can play (Endless:
        for t, raw in zip(tracks, [r for r in rows if isinstance(r, dict) and r.get("id")]):   # 6, 8, 10)
            t["locked"] = raw.get("readable") is False
    tracks = [t for _n, t in sorted(enumerate(tracks), key=lambda e: (max(1, e[1]["disc"]), e[1]["no"] or e[0]))]
    genres = ((a.get("genres") or {}).get("data") or [{}])
    out.update(type=(a.get("record_type") or "album").lower(), label=a.get("label", ""),
               date=a.get("release_date") or "", upc=str(a.get("upc") or ""),
               genre=(genres[0] or {}).get("name", "") if genres else "",
               artists=[{"name": ar.get("name", ""), "uri": f"deezer:artist:{ar['id']}" if ar.get("id") else ""}],
               tracks=tracks)
    return out


def dz_artist(uri: str) -> dict:
    i = _id(uri)
    get = _laned(_get)
    with CF.ThreadPoolExecutor(4) as ex:
        fa, ft = ex.submit(get, f"{DZ}/artist/{i}"), ex.submit(get, f"{DZ}/artist/{i}/top?limit=10")
        fb, fr = ex.submit(get, f"{DZ}/artist/{i}/albums?limit=30"), ex.submit(get, f"{DZ}/artist/{i}/related?limit=12")
        a = fa.result()
        out = _dz_artist(a)
        out.update(header=out["art"], listeners=int(a.get("nb_fan") or 0), saved=False,
                   tracks=[x for x in (_dz_track(t) for t in (ft.result().get("data") or [])) if x],
                   albums=[_dz_album(x, a) for x in (fb.result().get("data") or []) if x.get("id")],
                   related=[_dz_artist(x) for x in (fr.result().get("data") or []) if x.get("id")])
    return out


def dz_country() -> dict:
    """Where Deezer places this connection, {"iso": "FR", "name": "France"}: no account, no Spotify."""
    got = _get(f"{DZ}/infos")
    return {"iso": got.get("country_iso") or "", "name": got.get("country") or ""}


def dz_country_chart() -> dict:
    """Deezer's chart for this country: the "Top France" playlist its Deezer Charts account keeps.
    A country without one gets the global chart, said in `sub`."""
    c = dz_country()
    want = f"Top {c['name']}"
    got = _get(f"{DZ}/search/playlist?q={urllib.parse.quote(want)}&limit=25")
    p = next((x for x in got.get("data") or [] if (x.get("title") or "").casefold() == want.casefold()
              and (x.get("user") or {}).get("name") == "Deezer Charts"), None)
    if p is None:
        return dict(dz_playlist("deezer:playlist:chart"), uri="deezer:playlist:country",
                    sub=f"Deezer’s global chart: it keeps none for {c['name'] or 'this country'}")
    return dict(dz_playlist(f"deezer:playlist:{p['id']}"), uri="deezer:playlist:country", name=want,
                sub=f"Deezer’s chart for {c['name']}")


SZ_RISING = "https://www.shazam.com/services/charts/csv/discovery/{}/"


def _dz_song(artist: str, title: str) -> dict | None:
    """Deezer's copy of one song known by name: same title (norm, a tag after it allowed), first artist,
    and no other cut (remix, live...) than the name says."""
    who = norm(re.split(r",|&|\bfeat\.?|\bx\b", artist)[0])
    got = _get(f"{DZ}/search?q={urllib.parse.quote(dz_query(f'{artist} {title}'))}&limit=10")
    want, named = norm(title), {w.lower() for w in OTHER_CUT.findall(title)}
    for t in (_dz_track(x) for x in got.get("data") or []):
        if not t or who not in norm(t["sub"]) or {w.lower() for w in OTHER_CUT.findall(t["name"])} - named:
            continue                    # a remix or live cut the chart did not name is another song
        if norm(t["name"]) == want or norm(TAG_TAIL.sub("", t["name"])) == want:
            return t
    return None


def sz_rising() -> dict:
    """Shazam's Discovery chart for this country (songs rising by Shazam lookups over 7 days;
    no global one), each as Deezer's copy. Songs Deezer lacks are left out, said in `sub`."""
    c = dz_country()
    slug = re.sub(r"[^a-z]+", "-", norm(c["name"])).strip("-")
    text = _get(SZ_RISING.format(slug), raw=True)
    songs = [(r[1], r[2]) for r in csv.reader(io.StringIO(text.lstrip("\ufeff")))
             if len(r) >= 3 and r[0].strip().isdigit()][:50]
    if not songs:
        raise ValueError("no Shazam chart for " + (c["name"] or "this country"))
    with CF.ThreadPoolExecutor(3) as ex:
        found = list(ex.map(_laned(lambda s: _dz_song(*s)), songs))
    tracks = [t for t in found if t]
    gone = len(songs) - len(tracks)
    return {"uri": "deezer:playlist:viral", "name": "Rising on Shazam", "owner": "Shazam", "mine": False, "art": "",
            "sub": f"Shazam’s rising songs in {c['name']}" + (f" ({gone} not on Deezer left out)" if gone else ""),
            "total": len(tracks), "tracks": tracks}


def dz_playlist(uri: str) -> dict:
    i = _id(uri)
    if i == "country":
        return dz_country_chart()
    if i == "viral":
        return sz_rising()
    if i == "chart":
        got = _get(f"{DZ}/chart/0/tracks?limit=50")
        return {"uri": uri, "name": "Top songs", "sub": "Deezer’s global chart", "owner": "Deezer", "mine": False,
                "art": "", "total": len(got.get("data") or []),
                "tracks": [x for x in (_dz_track(t) for t in (got.get("data") or [])) if x]}
    p = _get(f"{DZ}/playlist/{i}")
    return {"uri": uri, "name": p.get("title", ""), "sub": p.get("description", ""),
            "owner": (p.get("creator") or {}).get("name", ""), "mine": False,
            "art": p.get("picture_xl") or "", "total": int(p.get("nb_tracks") or 0),
            "tracks": [x for x in (_dz_track(t) for t in ((p.get("tracks") or {}).get("data") or [])) if x]}


def dz_radio(uri: str) -> dict:
    """Deezer's radio for an artist: their songs and ones like them, about 25."""
    got = _get(f"{DZ}/artist/{_id(uri)}/radio?limit=40")
    return {"uri": uri, "tracks": [x for x in (_dz_track(t) for t in (got.get("data") or [])) if x]}


def dz_top(uri: str) -> dict:
    """An artist's top songs alone: one ask, where the artist page is four."""
    got = _get(f"{DZ}/artist/{_id(uri)}/top?limit=10")
    return {"uri": uri, "tracks": [x for x in (_dz_track(t) for t in (got.get("data") or [])) if x]}


def dz_related(uri: str) -> dict:
    """The artists Deezer relates to this one: one ask."""
    got = _get(f"{DZ}/artist/{_id(uri)}/related?limit=12")
    return {"uri": uri, "related": [_dz_artist(x) for x in (got.get("data") or []) if x.get("id")]}


def dz_feed() -> list:
    got = _get(f"{DZ}/chart/0/playlists?limit=8")
    items = [{"uri": f"deezer:playlist:{p['id']}", "kind": "playlist", "name": p.get("title", ""),
              "sub": f"By {(p.get('user') or {}).get('name') or 'Deezer'} · {p.get('nb_tracks', 0)} songs",
              "art": p.get("picture_xl") or "", "colour": ""} for p in (got.get("data") or []) if p.get("id")]
    return [{"title": "Popular playlists", "picks": True, "items": items}] if items else []


class Deezer(HD.Spot):
    """The same keys and shapes as Spot, answered from Deezer. Reads only."""
    PAGE_READER = True

    def __init__(self, art_url=lambda u: u) -> None:
        super().__init__(lambda js: js(), art_url)

    def want(self, key: str, js, keep: float | None = None, first: bool = False) -> None:
        """An ask no page is waiting on (not `first`) goes in the background lane."""
        super().want(key, lambda: in_lane(not first, js), keep=keep, first=first)

    def feed(self):
        self.want("feed", dz_feed, keep=3600)

    def liked(self, n: int = 0, keep=None):
        pass

    def shelf(self, which: str):
        pass

    def playlist(self, uri: str, keep: float = 600):
        self.want("pl:" + uri, lambda: dz_playlist(uri), keep=keep, first=True)

    def album(self, uri: str, first: bool = True):
        fn = sp_album if uri.startswith("spotify:") else dz_album
        self.want("album:" + uri, lambda: fn(uri), keep=1800, first=first)

    def artist(self, uri: str, first: bool = True):
        self.want("artist:" + uri, lambda: dz_artist(uri), keep=1800, first=first)

    def upcoming(self, name: str, aid: str = "", first: bool = False):
        self.want("upcoming:" + norm(name), lambda: upcoming_kept(name, aid), keep=6 * 3600, first=first)

    def chart_uri(self, which: str) -> str:
        """Without Spotify: Deezer's global and country charts, and Shazam's rising songs for Viral 50."""
        return {"Your country": "deezer:playlist:country", "Viral 50": "deezer:playlist:viral"}.get(
            which, "deezer:playlist:chart")

    def chart(self, which: str):
        self.playlist(self.chart_uri(which), keep=3600)

    def search(self, q: str):
        self.want_only("search:" + q, lambda: dz_search(q), keep=600)

    def lookup(self, q: str, first: bool = False):
        self.want("search:" + q, lambda: dz_search(q), keep=86400, first=first)

    def radio(self, uri: str):
        self.want("radio:" + uri, lambda: dz_radio(uri), keep=1800)

    def top(self, uri: str):
        self.want("top:" + uri, lambda: dz_top(uri), keep=1800)

    def related(self, uri: str):
        self.want("related:" + uri, lambda: dz_related(uri), keep=1800)


def apple_face(name: str) -> dict:
    """An artist's picture on Apple Music by name, {} when it has no one called that.
    Asked directly, not through LS._amp, so a miss here is not blamed on Apple's lyrics."""
    tok = LS._apple_token()
    if not tok:
        raise OSError("no Apple Music key")
    req = urllib.request.Request(
        f"{LS.APPLE_AMP}/search?types=artists&limit=5&term={urllib.parse.quote(name)}",
        headers={"Authorization": "Bearer " + tok, "Origin": "https://music.apple.com",
                 "Referer": "https://music.apple.com/", "User-Agent": LS.APPLE_UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        got = json.loads(r.read())
    for a in (((got.get("results") or {}).get("artists") or {}).get("data") or []):
        at = a.get("attributes") or {}
        if norm(at.get("name", "")) == norm(name) and (at.get("artwork") or {}).get("url"):
            return {"art": LS.apple_art(at["artwork"], 1000)}
    return {}


def apple_text(s: str) -> str:
    """Apple's editorial text (an album's note, an artist's bio) without its markup, its
    paragraphs kept as blank lines."""
    s = re.sub(r"(?i)<br\s*/?>|</p>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s) if "&" in s else s
    paras = [re.sub(r"[ \t\r\f\v]+", " ", q).strip() for q in s.split("\n")]
    return "\n\n".join(q for q in paras if q)


def apple_artist_look(name: str) -> dict:
    """What Apple Music's page for the artist shows beyond the catalogue: their name as a
    wordmark the artist's team set (editorialArtwork's musicContentColorLogoTrimmed, as a
    transparent PNG) and Apple's bio of them: {"logo": url, "bio": text}, either missing when
    Apple has none, {} when it has no one called that. Raises when Apple cannot be asked."""
    tok = LS._apple_token()
    if not tok:
        raise OSError("no Apple Music key")
    head = {"Authorization": "Bearer " + tok, "Origin": "https://music.apple.com",
            "Referer": "https://music.apple.com/", "User-Agent": LS.APPLE_UA}

    def ask(path: str) -> dict:
        req = urllib.request.Request(LS.APPLE_AMP + path, headers=head)
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read())
    found = ask(f"/search?types=artists&limit=5&term={urllib.parse.quote(name)}")
    a = spelt_like(((found.get("results") or {}).get("artists") or {}).get("data") or [], name,
                   lambda a: (a.get("attributes") or {}).get("name", ""))
    if a is None:
        return {}
    got = ask(f"/artists/{a['id']}?extend=artistBio,editorialArtwork")
    at = ((got.get("data") or [{}])[0].get("attributes") or {})
    out = {}
    bio = apple_text(at.get("artistBio") or "")
    if bio:
        out["bio"] = bio
    logo = ((at.get("editorialArtwork") or {}).get("musicContentColorLogoTrimmed") or {})
    url = str(logo.get("url") or "")
    if url:
        # Its template asks for a .jpg, which would fill the clear background in white.
        url = url.replace("{w}", "1200").replace("{h}", "400").replace("{c}", "bb").replace("{f}", "png")
        out.update(logo=re.sub(r"\.jpg$", ".png", url), w=logo.get("width") or 0, h=logo.get("height") or 0)
    return out


@functools.lru_cache(maxsize=64)
def apple_top_songs(name: str) -> tuple:
    """The artist's top songs on Apple Music, as _song_title_key titles, most played first; () if Apple
    has no one called that. Raises when Apple cannot be asked."""
    tok = LS._apple_token()
    if not tok:
        raise OSError("no Apple Music key")
    head = {"Authorization": "Bearer " + tok, "Origin": "https://music.apple.com",
            "Referer": "https://music.apple.com/", "User-Agent": LS.APPLE_UA}

    def ask(path: str) -> dict:
        req = urllib.request.Request(LS.APPLE_AMP + path, headers=head)
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read())
    found = ask(f"/search?types=artists&limit=5&term={urllib.parse.quote(name)}")
    a = spelt_like(((found.get("results") or {}).get("artists") or {}).get("data") or [], name,
                   lambda a: (a.get("attributes") or {}).get("name", ""))
    if a is None:
        return ()
    got = ask(f"/artists/{a['id']}/view/top-songs?limit=30")
    return tuple(_song_title_key((s.get("attributes") or {}).get("name", "")) for s in got.get("data") or [])


def dz_face(name: str) -> dict:
    """An artist's picture and Deezer page by name, {} when Deezer has no one called that."""
    got = _get(f"{DZ}/search/artist?q={urllib.parse.quote(name)}&limit=5")
    a = best_artist([_dz_artist(a) for a in got.get("data") or [] if a.get("id")], name)
    return {k: v for k, v in a.items() if k in ("uri", "art")} if a else {}


class Faces(QObject):
    """Artist pictures for names known only from the play log, kept on disk:
    Apple Music's, else Deezer's.

    The Artists tab asked a full catalogue search per name through the pages' one
    reader thread, so two dozen pictures arrived one by one, and again every start.
    """
    done = pyqtSignal()
    MISS_KEEP = 7 * 86400          # s: a name neither knew is asked again after this
    V = 2                          # 1 was Deezer only

    def __init__(self, path: pathlib.Path) -> None:
        super().__init__()
        self.path = path
        try:
            self.known: dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}
        if self.known.get("_v") != self.V:
            self.known = {"_v": self.V}
        self._asked: set[str] = set()
        self._pool = CF.ThreadPoolExecutor(4)
        self._lock = threading.Lock()

    def get(self, name: str) -> dict | None:
        """{"uri", "art"}, {} if there is none, None while it is looked for."""
        k = name.lower()
        got = self.known.get(k)
        if got is not None and (got.get("art") or time.time() - got.get("t", 0) < self.MISS_KEEP):
            return got
        if k not in self._asked:
            self._asked.add(k)
            self._pool.submit(in_lane, True, self._look, name)
        return None

    def _look(self, name: str) -> None:
        first = re.split(r"\s+(?:&|x|and|with)\s+", name, maxsplit=1, flags=re.I)[0]
        got, failed = {}, 0
        for who in dict.fromkeys((name, first)):            # "Jennifer Lopez & David Guetta", logged as one
            for look in (apple_face, dz_face):
                try:
                    got = look(who)
                except Exception:                            # noqa: BLE001
                    failed += 1
                    continue
                if got:
                    break
            if got:
                break
        if not got and failed:
            return                                          # not a miss, unreachable: asked again next start
        with self._lock:
            self.known[name.lower()] = dict(got, t=time.time())
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.known), encoding="utf-8")
            except OSError:
                pass
        self.done.emit()


LINK_HOPS = 6        # members whose other bands are read (a request a second each)
LINK_FANS = 100      # a Deezer namesake with fewer fans is taken for someone else
LINK_MOST = 8        # connected artists kept per artist


def _mb_artist_id(name: str) -> str:
    """The MusicBrainz id of the artist called exactly `name`, or ""."""
    got = _mb("artist?fmt=json&limit=5&query=" + urllib.parse.quote(f'artist:"{name}"'))
    same = [a for a in got.get("artists") or [] if norm(a.get("name", "")) == norm(name)]
    return max(same, key=lambda a: int(a.get("score") or 0))["id"] if same else ""


def _mb_rels(mbid: str) -> list[tuple[str, str, str, bool]]:
    """(relation, other artist's id, their name, ended), founders first, for the band and person ties MusicBrainz
    records: "member" (they are in it), "band" (it is theirs), "sub", "part", "alias"."""
    got = _mb(f"artist/{mbid}?fmt=json&inc=artist-rels")
    out = []
    for r in got.get("relations") or []:
        a = r.get("artist") or {}
        fwd = r.get("direction") == "forward"
        kind = {"member of band": "band" if fwd else "member", "subgroup": "part" if fwd else "sub",
                "is person": "alias"}.get(r.get("type", ""))
        if kind and a.get("id"):
            out.append((kind, a["id"], a.get("name", ""), bool(r.get("ended")),
                        "original" not in (r.get("attributes") or [])))
    seen, uniq = set(), []
    for *x, late in sorted(out, key=lambda x: (x[3], x[4])):   # current before former, once each
        if x[1] not in seen:
            seen.add(x[1])
            uniq.append(tuple(x))
    return uniq


def artist_links(name: str) -> list[dict]:
    """Artists tied to `name` by band membership, MusicBrainz's, one step further through a member:
    Fort Minor -> Mike Shinoda (member) -> Linkin Park ("With Mike Shinoda"). Each as its Deezer
    artist with a "why"; [] when MusicBrainz has no one called that. Raises when it cannot be asked."""
    mbid = _mb_artist_id(name)
    if not mbid:
        return []
    why = {"member": "Member", "band": "Band", "sub": "Part of it", "part": "Part of", "alias": "Also as"}
    rels = _mb_rels(mbid)
    found: dict[str, tuple[str, str]] = {}                  # mbid -> (name, why)
    for kind, oid, oname, ended in rels:
        w = why[kind]
        found[oid] = (oname, ("Former " + w.lower()) if ended and kind in ("member", "band") else w)
    people = [(oid, oname) for kind, oid, oname, ended in rels if kind == "member" and not ended][:LINK_HOPS]
    for oid, oname in people:
        try:
            theirs = _mb_rels(oid)
        except Exception:                                    # noqa: BLE001
            continue
        for kind, bid, bname, ended in theirs:
            if kind == "band" and not ended and bid != mbid and bid not in found:
                found[bid] = (bname, f"With {oname}")
    out, have = [], set()
    for oname, w in found.values():
        try:
            got = _get(f"{DZ}/search/artist?q={urllib.parse.quote(oname)}&limit=5")
        except (OSError, ValueError):
            continue
        a = best_artist([_dz_artist(x) for x in got.get("data") or [] if x.get("id")], oname)
        if a and a["uri"] not in have and norm(a["name"]) != norm(name) and a.get("fans", 0) >= LINK_FANS:
            have.add(a["uri"])
            out.append(dict(a, sub=w, why=w))
    out.sort(key=lambda a: (a["why"].startswith("Former"), -a.get("fans", 0)))
    return out[:LINK_MOST]


LYRIC_ROWS = 5      # songs a lyric search keeps
VERSION_SHARE = 0.6     # a title is another version of a song's when the shorter is this much of the longer


def lyric_key(name: str, artist: str) -> tuple[str, str]:
    """A song as Apple's lyric search and the catalogue both name it: its title without a version or
    feat tag (Apple's "[Epic Trailer Version]" is Deezer's "(Epic Trailer Version)"), its lead artist."""
    m = VERSION_TAG.match(name or "")
    return _song_title_key(m.group(1) if m else name or ""), norm(re.split(r",|&", artist or "")[0])


def title_words(name: str) -> list[str]:
    """A song title's words, its version or feat tag dropped and its brackets opened:
    "(I Just) Died in Your Arms [Epic Trailer Version]" is i just died in your arms."""
    m = VERSION_TAG.match(name or "")
    return norm(re.sub(r"[\(\)\[\]]", " ", m.group(1) if m else name or "")).split()


ODD_TAKE = re.compile(r"instrumental|karaoke|re-?record|\blive\b|acoustic|remix|sped|slowed|nightcore|"
                      r"\bdemo\b|a ?cappella|\bpiano\b|lullaby|8-?bit", re.I)


def odd_take(name: str) -> bool:
    """A take other than the song's own recording, by its tags: "Tainted Love (Instrumental)", "I Will
    Survive (Rerecorded)", "- Live". A remaster, an edit or a single version is the recording itself."""
    tags = re.findall(r"[\(\[]([^\)\]]*)[\)\]]|\s-\s(.*)$", name or "")
    return any(ODD_TAKE.search(a or b) for a, b in tags)


def plain_take(name: str) -> bool:
    """A title with no tag at its end but a feat clause: "Tainted Love", not "Tainted Love (… Retouch)";
    "(I Just) Died In Your Arms" is untagged."""
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]", "", name or "", flags=re.I)
    return not VERSION_TAG.match(t)


def one_song_title(a: list[str], b: list[str]) -> bool:
    """Two titles' words (title_words) name one song: the shorter runs unbroken in the longer and is
    most of it. Smokie's "(I Just) Died in Your Arms Tonight" is Cutting Crew's "(I Just) Died In Your
    Arms"; Amerie's "I Just Died" is not."""
    short, long_ = sorted((a, b), key=len)
    n = len(short)
    if not n or n < VERSION_SHARE * len(long_):
        return False
    return any(long_[i:i + n] == short for i in range(len(long_) - n + 1))


_FIRST = r"(?:the\s+)?(?:original|orig|og|first|1st|oldest|earliest)(?:\s+(?:version|recording|release|one))?"
_FIRST_HEAD = re.compile(rf"^\s*[\(\[]?\s*{_FIRST}(?!\w)\s*[\)\]]?\s*[,:\-–—]?\s*", re.I)
_FIRST_TAIL = re.compile(rf"\s*[,:\-–—]?\s*[\(\[]?\s*(?<!\w){_FIRST}\s*[\)\]]?\s*$", re.I)


def asks_first(q: str) -> tuple[str, bool]:
    """`q` without a word at either end asking for a song's first recording ("original", "og",
    "first", "1st", "the original version"...), and whether it had one. Not a bare "1": lines end
    in numbers ("we're number 1"); not "v1": Apple's lyric search found 2 songs for "v1 woah, i
    just died in your arms", where "og" or "original version" left its answer as good."""
    for at in (_FIRST_HEAD, _FIRST_TAIL):
        rest = at.sub("", q or "", count=1).strip()
        if rest != (q or "").strip() and rest:
            return rest, True
    return (q or "").strip(), False


LYRIC_DEEP = 2          # pages of 25 Apple is asked for when the first recording is wanted


def apple_lyric_search(q: str, sung: dict | None = None, deep: bool = False) -> list[dict]:
    """Songs whose lyrics hold the words of `q`, by Apple Music's search, which matches a line
    half-remembered or out of order ("i walk a lonely road the only one that i have ever known"),
    where Genius wants it nearly as written. Only hits Apple marks with a lyric snippet, each as
    its Deezer track (by ISRC) with that snippet as "line". `sung`, if given, gets every song Apple
    found the words in, the ones past LYRIC_ROWS too: lyric_key -> (release date, place, name,
    artist), its earliest release's. `deep` asks for LYRIC_DEEP pages of 25 rather than 15 songs,
    where the first recording is often found (Gloria Jones's Tainted Love was 16th, Dolly Parton's
    I Will Always Love You 25th). Raises when Apple cannot be asked."""
    tok = LS._apple_token()
    if not tok:
        raise OSError("no Apple Music key")

    def ask(off: int):
        more = dict(limit=25, offset=off) if deep else dict(limit=15)
        return LS._amp(tok, "search?" + LS._qs(term=q, types="songs", **more) + "&with=lyrics", "")
    if deep:
        with CF.ThreadPoolExecutor(LYRIC_DEEP) as ex:
            pages = list(ex.map(ask, range(0, 25 * LYRIC_DEEP, 25)))
    else:
        pages = [ask(0)]
    if pages[0] is None:
        raise OSError("Apple Music did not answer")
    rows, seen = [], {}
    hits = [d for got in pages if got for d in ((got.get("results") or {}).get("songs") or {}).get("data") or []]
    for place, d in enumerate(hits):
        at = d.get("attributes") or {}
        line = next((s_.get("text", "") for s_ in (d.get("meta") or {}).get("snippets") or []
                     if s_.get("kind") == "lyric" and s_.get("text")), "")
        if not line:
            continue                                        # matched by its name, not its words
        k = lyric_key(at.get("name", ""), at.get("artistName", ""))
        day = at.get("releaseDate") or "9999"
        if sung is not None and (k not in sung or day < sung[k][0]):
            sung[k] = (day, sung[k][1] if k in sung else place, at.get("name", ""), at.get("artistName", ""))
        if not at.get("isrc"):
            continue
        m = VERSION_TAG.match(at.get("name", ""))
        if k in seen:                                       # another release of the same song:
            if seen[k][1] and not m:                        # the plain one over a cast or live take
                rows[seen[k][0]] = (at, line)
                seen[k] = (seen[k][0], False)
            continue
        seen[k] = (len(rows), bool(m))
        rows.append((at, line))
    medley = re.compile(r"\s/\s|medley", re.I)    # "Holiday / Boulevard of Broken Dreams"
    rows = sorted(rows, key=lambda r: bool(medley.search(r[0].get("name", ""))))[:LYRIC_ROWS]
    get = _laned(_get)

    def as_deezer(row) -> dict | None:
        at, line = row
        try:
            t = _dz_track(get(f"{DZ}/track/isrc:{at['isrc']}"))
        except (OSError, ValueError):
            t = None
        if t is None:
            return None
        return dict(t, line=line, art=t.get("art") or (LS.apple_art(at["artwork"], 600) if at.get("artwork") else ""))
    with CF.ThreadPoolExecutor(4) as ex:
        return [t for t in ex.map(as_deezer, rows) if t]


class LyricSearch(QObject):
    """apple_lyric_search per query, off the paint thread; the last few kept."""
    done = pyqtSignal()
    KEEP = 1800                    # s

    def __init__(self) -> None:
        super().__init__()
        self.data: dict[str, tuple[float, list]] = {}
        self._busy: set[str] = set()
        self._pool = CF.ThreadPoolExecutor(2)

    def search(self, q: str) -> None:
        q = q.strip()
        got = self.data.get(q)
        if q in self._busy or (got and time.time() - got[0] < self.KEEP):
            return
        self._busy.add(q)
        self._pool.submit(self._look, q)

    def found(self, q: str) -> list[dict] | None:
        got = self.data.get(q.strip())
        return got[1] if got else None

    def sung_in(self, q: str) -> dict:
        """Every song Apple found the words of `q` in (apple_lyric_search's `sung`); empty until it answers."""
        got = self.data.get(q.strip())
        return got[2] if got else {}

    def _look(self, q: str) -> None:
        sung: dict = {}
        try:                                                # "...in your arms original": deeper, as typed
            rows = apple_lyric_search(q, sung, deep=asks_first(q)[1])
        except Exception:                                    # noqa: BLE001
            rows = None
        self._busy.discard(q)
        if rows is None:
            return
        if len(self.data) > 40:
            self.data.pop(next(iter(self.data)))
        self.data[q] = (time.time(), rows, sung)
        self.done.emit()


class Links(QObject):
    """artist_links per artist name, kept on disk, looked up off the paint thread."""
    done = pyqtSignal()
    KEEP = 30 * 86400              # s: ties found are asked again after this
    MISS_KEEP = 7 * 86400          # s: an artist MusicBrainz had nothing for

    def __init__(self, path: pathlib.Path) -> None:
        super().__init__()
        self.path = path
        try:
            self.known: dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}
        self._asked: set[str] = set()
        self._pool = CF.ThreadPoolExecutor(1)                # MusicBrainz takes one a second anyway
        self._lock = threading.Lock()

    def get(self, name: str) -> list[dict] | None:
        """The connected artists, [] if none, None while they are looked for."""
        k = norm(name)
        if not k:
            return []
        got = self.known.get(k)
        if got is not None and time.time() - got.get("t", 0) < (self.KEEP if got.get("a") else self.MISS_KEEP):
            return got.get("a") or []
        if k not in self._asked:
            self._asked.add(k)
            self._pool.submit(self._look, name, k)
        return got.get("a") or [] if got is not None else None

    def _look(self, name: str, k: str) -> None:
        try:
            found = artist_links(name)
        except Exception:                                    # noqa: BLE001
            return                                          # unreachable: asked again next start
        with self._lock:
            self.known[k] = {"a": found, "t": time.time()}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.known), encoding="utf-8")
            except OSError:
                pass
        self.done.emit()


def dz_gain(t: dict) -> float | None:
    """Deezer's `gain` for a player track: its loudness in dB (about -16 quiet to -4 loud), None if
    Deezer has no such song. Only /track/<id> carries it, not radio, top or search rows."""
    title, artist = t.get("title") or "", (t.get("artist") or "").split(",")[0].strip()
    uri = t.get("uri") or ""
    paths = [f"/track/{uri.rsplit(':', 1)[-1]}"] if uri.startswith("deezer:track:") else []
    if t.get("isrc"):
        paths.append(f"/track/isrc:{t['isrc']}")
    for path in paths:
        try:
            got = _get(DZ + path)
        except OSError as e:
            if "no data" not in str(e):
                raise
            continue
        return float(got["gain"]) if got.get("gain") else None
    if not title or not artist:
        return None
    q = urllib.parse.quote(f'artist:"{artist}" track:"{title}"')
    ms = float(t.get("ms") or 0)
    for r in _get(f"{DZ}/search?limit=10&q={q}").get("data") or []:
        if norm(r.get("title_short") or r.get("title") or "") == norm(title) \
                and norm(artist) in norm((r.get("artist") or {}).get("name", "")) \
                and (not ms or abs(float(r.get("duration") or 0) * 1000 - ms) <= DURATION_SLACK * 1000):
            got = _get(f"{DZ}/track/{r['id']}")
            return float(got["gain"]) if got.get("gain") else None
    return None


class Loudness(QObject):
    """Songs' loudness (dz_gain) for autoplay's order, kept on disk; `done` when one lands."""
    done = pyqtSignal()
    MISS_KEEP = 30 * 86400         # s: a song Deezer did not have is asked again after this

    def __init__(self, path: pathlib.Path) -> None:
        super().__init__()
        self.path = path
        try:
            self.known: dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}
        self._asked: set[str] = set()
        self._pool = CF.ThreadPoolExecutor(2)
        self._lock = threading.Lock()

    @staticmethod
    def key(t: dict) -> str:
        return norm(t.get("title") or "") + "|" + norm((t.get("artist") or "").split(",")[0])

    def get(self, t: dict) -> float | None:
        """dB, or None while it is looked for or when Deezer has none."""
        k = self.key(t)
        got = self.known.get(k)
        if got is not None and (got.get("g") is not None or time.time() - got.get("t", 0) < self.MISS_KEEP):
            return got.get("g")
        if k not in self._asked and k != "|":
            self._asked.add(k)
            self._pool.submit(in_lane, True, self._look, k, dict(t))
        return None

    def _look(self, k: str, t: dict) -> None:
        try:
            g = dz_gain(t)
        except Exception:                                    # noqa: BLE001
            self._asked.discard(k)                           # unreachable, not a miss: asked again later
            return
        with self._lock:
            self.known[k] = {"g": g, "t": round(time.time())}
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(self.known), encoding="utf-8")
            except OSError:
                pass
        if g is not None:
            self.done.emit()


# ================================================================ YouTube
def yt_search(q: str, clean) -> dict:
    """YouTube's own results, as songs: anything uploaded, not only what a catalogue carries."""
    with _ytdl({"extract_flat": "in_playlist"}) as y:
        got = y.extract_info(f"ytsearch20:{q}", download=False)
    tracks = []
    for e in got.get("entries") or []:
        vid, dur = e.get("id"), float(e.get("duration") or 0)
        if not vid or not dur or dur > 20 * 60:
            continue
        raw, channel = e.get("title") or "", re.sub(r"\s*-\s*Topic$|VEVO$", "", e.get("channel") or e.get("uploader") or "")
        title, artist = song_of_video(raw, channel, clean)
        thumbs = e.get("thumbnails") or []
        # the song and its artist, as every other row shows them; the uploader too where it isn't the artist
        same = re.sub(r"\W", "", norm(channel)) == re.sub(r"\W", "", norm(artist))
        sub = artist if not channel or same else f"{artist} · {channel}"
        tracks.append({"uri": f"youtube:video:{vid}", "uid": "", "name": title, "sub": sub,
                       "song": title, "song_by": artist,
                       "artists": [{"name": artist, "uri": ""}], "album": "", "album_uri": "",
                       "art": (thumbs[-1].get("url") if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
                       "ms": int(dur * 1000), "plays": int(e.get("view_count") or 0), "kind": "track", "yt": vid,
                       "video": e.get("title") or ""})
    return {"tracks": tracks, "artists": [], "albums": [], "playlists": [], "top": ""}


COVER_BITS = re.compile(r"\s*[\(\[][^)\]]*\b(cover|remix|version|live|lyrics?|audio|video|visuali[sz]er|"
                        r"official|mv|m/v|ft\.?|feat\.?)\b[^)\]]*[\)\]]", re.I)


def song_of_video(raw: str, channel: str, clean) -> tuple[str, str]:
    """The song a video is of, for its lyrics: the window's cleaner, then what covers add."""
    title, artist = clean(raw, channel)
    title = COVER_BITS.sub("", title)
    title = re.sub(r"\s+(by|ft\.?|feat\.?)\s+.*$", "", title, flags=re.I)
    title = re.sub(r"\s*\|.*$", "", title).strip(" -–|")
    title = re.sub(r"\s+(cover|remix|acoustic|live)$", "", title, flags=re.I).strip() or raw
    return title, artist


class YouTube(HD.Spot):
    """YouTube searches for the search page's YouTube tab."""

    def __init__(self, clean) -> None:
        super().__init__(lambda js: js(), lambda u: u)
        self.clean = clean

    def search(self, q: str):
        self.want_only("search:" + q, lambda: yt_search(q, self.clean), keep=1800)

    def radio(self, vid: str):
        self.want("radio:youtube:" + vid, lambda: yt_radio(vid, self.clean), keep=1800)

    def video_of(self, title: str, artist: str):
        self.want(f"mv:{title}|{artist}", lambda: yt_video_of(title, artist, self.clean), keep=86400)

    def artist_top(self, name: str):
        self.want("top:youtube:" + name, lambda: yt_artist_top(name), keep=86400)


# ============================================================== resolver
def _match_rows(rows: list, title: str, artist: str, ms: float, album: str = "") -> str:
    """The search row that is this song: by ISRC, or by name and first artist, within DURATION_SLACK.
    Of those, ISRC rows first, then the song's own album before a compilation carrying the same
    recording -- 1-800-273-8255 came back on a Various Artists album before Logic's."""
    want_t, want_a, want_al = norm(title), norm(artist.split(",")[0]), norm(album)
    best = None
    for n, r in enumerate(rows):
        tid = (r.get("uri") or "").rsplit(":", 1)[-1]
        if not tid or not (r.get("uri") or "").startswith("spotify:track:"):
            continue
        if ms and r.get("ms") and abs(r["ms"] - ms) > DURATION_SLACK * 1000:
            continue
        if not r.get("isrc") and not (norm(r.get("name", "")) == want_t and want_a in norm(r.get("sub", ""))):
            continue
        other_album = bool(want_al) and norm(r.get("album", "")) != want_al
        rank = (not r.get("isrc"), bool(r.get("compilation")) and not LS.soundtrack(r.get("album", "")), other_album, n)
        if best is None or rank < best[0]:
            best = (rank, tid)
    return best[1] if best else ""


MB = "https://musicbrainz.org/ws/2"
MB_UA = "MildLyrics/1.2 (https://github.com/gcoolL/mild-lyrics)"
_mb_lock = threading.Lock()
_mb_last = [0.0]
SPOTIFY_TRACK = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?track/([A-Za-z0-9]{22})")
SPOTIFY_ALBUM = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?album/([A-Za-z0-9]{22})")
SPOTIFY_ARTIST = re.compile(r"open\.spotify\.com/(?:intl-[a-z-]+/)?artist/([A-Za-z0-9]{22})")
ARTISTS_FILE: pathlib.Path | None = None     # name -> Spotify artist id, kept (the Resolver sets where)
_artist_ids: dict = {}
_artist_lock = threading.Lock()
ARTIST_AGAIN = 7 * 86400.0                   # an artist MusicBrainz has no Spotify link for: ask in a week
UPCOMING_FILE: pathlib.Path | None = None   # artist -> its upcoming releases (the home page sets where)
UPCOMING_AGAIN = 86400.0                     # each artist asked once a day
_upcoming: dict = {}
_upcoming_lock = threading.Lock()


def _mb(path: str) -> dict:
    """One MusicBrainz request, never more than one a second (its rate limit)."""
    with _mb_lock:
        wait = 1.05 - (time.monotonic() - _mb_last[0])
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(f"{MB}/{path}", headers={"User-Agent": MB_UA, "Accept": "application/json"})
        try:
            for attempt in (0, 1, 2):
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return json.loads(r.read())
                except urllib.error.HTTPError as e:
                    if e.code not in (429, 503) or attempt == 2:
                        raise
                    time.sleep(2.5 * (attempt + 1))    # busy (counted per address, not per app): pause, again
        finally:
            _mb_last[0] = time.monotonic()


def _embed(kind: str, sid: str) -> dict:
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
            try:
                UPCOMING_FILE.parent.mkdir(parents=True, exist_ok=True)
                UPCOMING_FILE.write_text(json.dumps(_upcoming), encoding="utf-8")
            except OSError:
                pass
    return rows


def apple_upcoming(name: str) -> list[dict]:
    """Apple Music's pre-releases by the artist called `name`; Apple has no page here, so no uri."""
    hdr = {"Authorization": "Bearer " + LS._apple_token(), "Origin": "https://music.apple.com",
           "Referer": "https://music.apple.com/", "User-Agent": LS.APPLE_UA}
    amp = lambda path: json.loads(urllib.request.urlopen(urllib.request.Request(LS.APPLE_AMP + path, headers=hdr),
                                                         timeout=10).read())
    got = amp(f"/search?types=artists&limit=5&term={urllib.parse.quote(name)}")
    who = next((a for a in ((got.get("results") or {}).get("artists") or {}).get("data") or []
                if norm((a.get("attributes") or {}).get("name", "")) == norm(name)), None)
    if who is None:
        return []
    today = time.strftime("%Y-%m-%d")
    out = []
    for a in amp(f"/artists/{who['id']}/albums?limit=25&sort=-releaseDate").get("data") or []:
        at = a.get("attributes") or {}
        day = at.get("releaseDate") or ""
        if at.get("isPrerelease") and day > today:
            out.append({"uri": "", "kind": "album", "name": re.sub(r" - (Single|EP)$", "", at.get("name", "")),
                        "sub": name, "by": name, "release": f"{day}T00:00:00", "type": "album",
                        "art": LS.apple_art(at["artwork"], 600) if at.get("artwork") else ""})
    return out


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
            try:
                ARTISTS_FILE.write_text(json.dumps(_artist_ids), encoding="utf-8")
            except OSError:
                pass
    return aid


TWIN_SLACK = 1.0     # seconds: a sync carried to another pressing must still line up


def wants_clean(t: dict) -> bool:
    """Whether a song is asked as its clean cut: Deezer's mark, or the title saying so."""
    return bool(t.get("clean")) or bool(LS.CLEAN_MARK.search(t.get("title", "")))


def explicit_twin(sid: str) -> str:
    """The explicit Spotify pressing of `sid` (same name, same length) where `sid` is not one;
    "" where it is, or none is found. Its own album's name first, then the artist page's order."""
    tr = _track_page(sid)
    if ((tr.get("contentRating") or {}).get("label") or "") == "EXPLICIT":
        return ""
    name, ms = (tr.get("name") or "").strip().lower(), (tr.get("duration") or {}).get("totalMilliseconds") or 0
    aid = ((((tr.get("firstArtist") or {}).get("items") or [{}])[0]).get("uri") or "").rsplit(":", 1)[-1]
    if not (name and ms and aid):
        return ""
    same = lambda n, dur: (n or "").strip().lower() == name and abs(float(dur or 0) - ms) <= TWIN_SLACK * 1000
    d = (((_sp_state("artist/" + aid).get("entities") or {}).get("items") or {})
         .get("spotify:artist:" + aid) or {}).get("discography") or {}
    for it in (d.get("topTracks") or {}).get("items") or []:
        t = it.get("track") or {}
        if same(t.get("name"), (t.get("duration") or {}).get("totalMilliseconds")) \
                and (t.get("contentRating") or {}).get("label") == "EXPLICIT":
            return (t.get("uri") or "").rsplit(":", 1)[-1]
    own = ((tr.get("albumOfTrack") or {}).get("uri") or "")
    stem = re.sub(r"\W+", " ", ((tr.get("albumOfTrack") or {}).get("name") or "").lower()).split()[:1]
    rels: list = []
    for sec in ("popularReleasesAlbums", "albums", "singles"):
        for r in (d.get(sec) or {}).get("items") or []:
            for x in ((r.get("releases") or {}).get("items") if "releases" in r else [r]) or []:
                if x.get("uri") and x["uri"] != own and x.get("type") != "COMPILATION" \
                        and all(y["uri"] != x["uri"] for y in rels):
                    rels.append(x)
    rels.sort(key=lambda x: re.sub(r"\W+", " ", (x.get("name") or "").lower()).split()[:1] != stem)
    for x in rels[:8]:
        for t in _embed("album", x["uri"].rsplit(":", 1)[-1]).get("trackList") or []:
            if t.get("isExplicit") and same(t.get("title"), t.get("duration")):
                return (t.get("uri") or "").rsplit(":", 1)[-1]
    return ""


CAA = "https://coverartarchive.org"
SINGLE_V = 10        # single_art's rules: bump to ask every song again (2: remixes matched; 3: guests; 4: title guests; 5: CAA cover of another cut; 6: guest cuts too; 7: store releases first, no disc photos; 8: the picture most CDs share, its squarest sharpest scan; 9: TheAudioDB's clean copy of it; 10: Genius' too)
NOT_OUT = {"bootleg", "cancelled"}   # MusicBrainz statuses no cover is taken from (withdrawn ones did come out: We Are's)


def _may_pass(e: Exception) -> bool:
    """A failed request that may well work next time: busy (429, 5xx), timed out, offline."""
    return not isinstance(e, urllib.error.HTTPError) or e.code == 429 or e.code >= 500


def _release_rank(rel: dict) -> tuple:
    """Which of a single's MusicBrainz releases to take the cover from, best first: one sold in
    stores (a barcode or a label) before an upload; a CD or download before a record or tape; an
    official release before a promo; then the earliest, a bare year counting as that year's end.
    All Girls Are the Same's first release is its 2017 SoundCloud post, which wore a cartoon; the
    single's own drawing is on the Interscope release four months on. A record's front is often
    the disc itself: Before I Forget's two official 7"s are picture discs, its promo CDs carry the
    masks, and Smells Like Teen Spirit's 7" was filed in DGC's plain sleeve (2026-12-09)."""
    labels = [((li.get("label") or {}).get("name") or "") for li in rel.get("label-info") or []]
    sold = bool(rel.get("barcode")) or any(n and n != "[no label]" for n in labels)
    fmts = [m.get("format") or "" for m in rel.get("media") or []]
    record = bool(fmts) and all(re.search(r"vinyl|cassette|shellac|flexi", f, re.I) for f in fmts)
    day = str(rel.get("date") or "9999")
    day += "-99-99"[len(day) - 4:] if len(day) in (4, 7) else ""     # "1991" after "1991-09-10"
    return not sold, record, (rel.get("status") or "").lower() != "official", day


def _same_name(release: str, title: str) -> bool:
    """A single named as the song and nothing more: "Goosebumps (Remix)" and "Counting Stars (2023
    Version)" are other cuts. Guest credits and " - Single" do not count."""
    def bare(s: str) -> str:
        s = re.sub(r"\s-\s(single|ep)$", "", s or "", flags=re.I)
        s = re.sub(r"\s*[\(\[](feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]", "", s, flags=re.I)
        return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", s).lower()).strip()
    return bool(bare(title)) and bare(release) == bare(title)


def _title_guests(name: str) -> list:
    """The guests a release names in its title: Apple's "Take Me to the Beach (feat. Ado) - Single"."""
    out = []
    for g in re.findall(r"[\(\[](?:feat\.?|ft\.?|featuring|with)\s([^\)\]]*)[\)\]]", name or "", flags=re.I):
        out += re.split(r"\s*(?:,|&|\band\b|\bx\b)\s*", g)
    return out


def _no_one_else(credited: list, artist: str) -> bool:
    """Every artist a release credits is one the song credits: the goosebumps single with Kendrick
    Lamar, or "Travis Scott & HVME", is another cut."""
    ours = norm(artist)
    return all(norm(n) in ours for n in credited if norm(n))


LOOK_NEAR = 12       # bits two scans' looks may differ by and be one picture (a banner, a sticker, a scan's edge)


def _caa_get(url: str, head: int = 0) -> tuple[bytes, int]:
    """A Cover Art Archive file, or its first `head` bytes, and its whole size. Asked twice: the
    archive's servers drop a connection now and then."""
    for attempt in (0, 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
                return (r.read(head) if head else r.read()), int(r.headers.get("Content-Length") or 0)
        except Exception as e:                           # noqa: BLE001
            if attempt or not _may_pass(e):
                raise
            time.sleep(1)
    return b"", 0


def _caa_scan(rel: dict) -> dict | None:
    """A release's front on the Cover Art Archive, looked at: its look (_look of the 250 px copy),
    its shape, the shorter side of the copy shown and that copy's link. None for no front."""
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    from PyQt6.QtGui import QImage, QImageReader
    imgs = json.loads(_caa_get(f"{CAA}/release/{rel['id']}")[0]).get("images") or []
    # a photo of the disc filed as the front ("Medium" too: Gold Cobra's, The Kids Aren't
    # Alright's, Reborn's) is not the cover
    front = next((i for i in imgs if i.get("front") and "Medium" not in (i.get("types") or [])), None)
    if not front:
        return None
    th = front.get("thumbnails") or {}
    https = lambda u: re.sub(r"^http:", "https:", u or "")     # noqa: E731
    small = QImage.fromData(_caa_get(https(th.get("250") or th.get("small")))[0])
    if small.isNull():
        return None
    # the copy shown: the 1200 px one, or for a scan from before the archive made those (Smells
    # Like Teen Spirit's 1628 px maxi-single) the scan itself when it is not huge, else its 500 px
    url = https(th.get("1200"))
    head, whole = _caa_get(url or https(front.get("image")), 1 << 16)
    buf = QBuffer()
    buf.setData(QByteArray(head))
    buf.open(QIODevice.OpenModeFlag.ReadOnly)
    size = QImageReader(buf).size()
    w, h = small.width(), small.height()
    side = min(size.width(), size.height()) if size.isValid() else min(w, h) if max(w, h) < 250 else 500
    if not url:
        if 0 < whole <= 3 << 20:
            url = https(front.get("image"))
        else:
            url, side = https(th.get("large") or th.get("500") or front.get("image")), min(side, 500)
    return {"rel": rel, "url": url, "look": _look(small), "shape": max(w, h) / max(1, min(w, h)), "side": side,
            "sheet": bool({"Back", "Spine"} & set(front.get("types") or []))}   # the whole sleeve, folded open


ADB = "https://www.theaudiodb.com/api/v1/json/123"   # TheAudioDB's free key: "a free API that anyone can use", 30 asks a minute


def _adb_cover(group: str) -> dict | None:
    """TheAudioDB's cover for a MusicBrainz release group, looked at as _caa_scan looks, or None. A
    clean copy more often than a scan, but at times another edition's (In the End's UK CD, with its
    "Includes previously unreleased material" strip) or a photo of the case (Basket Case's), so
    _best_scan takes it only as a copy of the picture the releases settled on."""
    from PyQt6.QtGui import QImage
    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"{ADB}/album-mb.php?i={group}", headers={"User-Agent": MB_UA}), timeout=10) as r:
            rows = json.loads(r.read()).get("album") or []
        url = next((a.get("strAlbumThumbHQ") or a.get("strAlbumThumb") for a in rows
                    if a.get("strAlbumThumbHQ") or a.get("strAlbumThumb")), "")
        if not url:
            return None
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
            img = QImage.fromData(r.read())
    except Exception:                                    # noqa: BLE001
        return None
    if img.isNull():
        return None
    w, h = img.width(), img.height()
    return {"url": url, "look": _look(img), "shape": max(w, h) / max(1, min(w, h)), "side": min(w, h)}


def _genius_cover(title: str, artist: str) -> dict | None:
    """Genius' song art, looked at as _caa_scan looks, or None; asked only with the user's Genius
    access token (the API's, never the site's). Often the single's own cover uploaded clean
    (Lithium's, 600 px), at times the album's, so like _adb_cover's it is only taken as a copy of
    the picture the releases settled on."""
    import genius_roman as GR
    from PyQt6.QtGui import QImage
    token, lead = LS.genius_token(), artist.split(",")[0]
    if not token:
        return None
    try:
        js = json.loads(GR._get(f"{GR.API}/search?" + urllib.parse.urlencode({"q": f"{lead} {title}"}),
                                {"Authorization": f"Bearer {token}"}, 10))
        hits = [h.get("result") or {} for h in (js.get("response") or {}).get("hits") or []]
        song = next((r for r in hits if _same_name(r.get("title") or "", title)
                     and norm((r.get("primary_artist") or {}).get("name") or "") == norm(lead)), {})
        url = song.get("song_art_image_url") or ""
        if not url or "default_cover" in url:
            return None
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
            img = QImage.fromData(r.read())
    except Exception:                                    # noqa: BLE001
        return None
    if img.isNull():
        return None
    w, h = img.width(), img.height()
    return {"url": url, "look": _look(img), "shape": max(w, h) / max(1, min(w, h)), "side": min(w, h)}


def _best_scan(scans: list, clean: list | None = None) -> dict:
    """The cover a single's releases show, in its best scan. The picture is the one the most official
    CDs and downloads share (a record's own is often the disc or the label's plain sleeve, a promo's
    a design of its own), then the one most releases share, then the earliest. Its scan: not tiny,
    then square (the window crops a cover square), then the sharpest; a record's or a promo's scan
    is fine once the picture is settled. Smells Like Teen Spirit's CDs say "Compact Disc
    Maxi-Single" over the picture its UK record shows bare, square and 760 px; In the End's first CD
    was kept at 244 x 207, which the crop cut "LINKIN PARK" from, and its 1000 px European CD shows
    the same picture; Basket Case's cartoon is on its UK CD at 416 px and its German 7" square at
    600 (the band's photo is on its German CD and US promo) (2026-12-10). The largest `clean` copy
    of that picture (_adb_cover's, _genius_cover's), square and 500 px or more, is shown over every
    scan of it: Lithium's
    sharpest scan prints "Compact Disc Maxi-Single" under the doll, TheAudioDB's 700 px copy is
    the bare cover (2026-12-11)."""
    sold = [s for s in scans if not _release_rank(s["rel"])[0]] or scans
    scans = [s for s in sold if not s["sheet"]] or sold           # the whole sleeve: the cover is a part of it

    def near(s: dict) -> list:
        return [o for o in scans if bin(s["look"] ^ o["look"]).count("1") <= LOOK_NEAR]

    def picture(s: dict) -> tuple:
        ranks = [_release_rank(o["rel"]) for o in near(s)]
        return -sum(not r[1] and not r[2] for r in ranks), -len(ranks), min(ranks)

    def scan(s: dict) -> tuple:
        sharp = 3 if s["side"] >= 1000 else 2 if s["side"] >= 700 else 1 if s["side"] >= 500 else 0
        return s["side"] < 400, s["shape"] > 1.05, -sharp, _release_rank(s["rel"])
    pic = near(min(scans, key=picture))
    best = min(pic, key=scan)
    copies = [c for c in clean or [] if c["shape"] <= 1.05 and c["side"] >= 500
              and any(bin(c["look"] ^ o["look"]).count("1") <= LOOK_NEAR for o in pic)]
    if copies:
        return dict(best, url=max(copies, key=lambda c: c["side"])["url"])
    return best


def single_art(title: str, artist: str) -> str | None:
    """The cover of the single this song first came out on: Apple's earliest single of that name, or
    MusicBrainz's where no store still has it (Hope's, folded into "?", 2026-11-29). "" for a song
    with no single; None when Apple, MusicBrainz or the Cover Art Archive did not answer, so it is
    asked again next time (a busy MusicBrainz was kept as "no single" for good, 2026-12-09)."""
    want, who = norm(title), norm(artist.split(",")[0])
    if not want or not who:
        return ""
    try:
        got = LS._amp(LS._apple_token(), "search?" + LS._qs(term=f"{artist} {title}", types="albums", limit=25), "")
    except Exception:                                    # noqa: BLE001
        got = None
    if got is None:
        return None
    rows = [r.get("attributes") or {} for r in ((got.get("results") or {}).get("albums") or {}).get("data") or []]
    ours = [a for a in rows if a.get("isSingle") and who in norm(a.get("artistName") or "")
            and _no_one_else(re.split(r"\s*(?:,|&|\bx\b)\s*", a.get("artistName") or "")
                             + _title_guests(a.get("name") or ""), artist)
            and _same_name(a.get("name") or "", title)]
    if ours:
        first = min(ours, key=lambda a: str(a.get("releaseDate") or "9999"))
        return LS.apple_art(first.get("artwork") or {})
    # the other cuts' covers, which a MusicBrainz single may carry by mistake (Believer's plain 2017
    # single holds a remix single's cover on CAA)
    cuts = [LS.apple_art(a.get("artwork") or {}, 64) for a in rows
            if a.get("isSingle") and who in norm(a.get("artistName") or "")
            and want in norm(a.get("name") or "")]    # all refused: other names, or other guests (Levitating feat. DaBaby)
    cut_looks: list | None = None
    try:
        q = f'releasegroup:"{title}" AND artist:"{artist.split(",")[0]}" AND primarytype:single'
        groups = _mb("release-group?fmt=json&limit=10&query=" + urllib.parse.quote(q)).get("release-groups") or []
    except Exception as e:                               # noqa: BLE001
        return None if _may_pass(e) else ""
    upload = ""          # the best so far is an upload's: a later group may hold the release sold in stores
    missed = False       # a request went unanswered: "" would be kept as "no single" for good
    for g in sorted(groups, key=lambda g: str(g.get("first-release-date") or "9999")):
        names = [norm(c.get("name") or "") for c in g.get("artist-credit") or [] if isinstance(c, dict)]
        if not _same_name(g.get("title") or "", title) or not names or names[0] != who \
                or not _no_one_else([c.get("name") or "" for c in g.get("artist-credit") or [] if isinstance(c, dict)],
                                    artist) or g.get("secondary-types"):
            continue
        # each release on its own: the group's cover can be a music video's frame, released in it
        # as "OneRepublic - Counting Stars (Official Music Video)". Labels and formats rank them.
        try:
            rels = _mb(f"release?release-group={g['id']}&inc=labels+media&fmt=json&limit=100").get("releases") or []
        except Exception as e:                           # noqa: BLE001
            missed = missed or _may_pass(e)
            continue
        rels = [rel for rel in sorted(rels, key=_release_rank)
                if _same_name(rel.get("title") or "", title)
                and (rel.get("status") or "").lower() not in NOT_OUT
                and (rel.get("cover-art-archive") or {}).get("front", True)][:16]
        scans, clean = [], []
        with CF.ThreadPoolExecutor(6) as pool:
            clean_fs = [pool.submit(_adb_cover, g["id"]), pool.submit(_genius_cover, title, artist)] if rels else []
            for f in [pool.submit(_caa_scan, rel) for rel in rels]:
                try:
                    s = f.result()
                except Exception as e:                   # noqa: BLE001
                    missed = missed or _may_pass(e)      # 404: no cover kept for it
                    continue
                if s:
                    scans.append(s)
            clean = [c for c in (f.result() for f in clean_fs) if c]
        if cuts and scans:
            if cut_looks is None:
                cut_looks = [h for h in map(_art_look, cuts) if h is not None]
            def cut(s: dict) -> bool:                    # another cut's cover filed under this one
                return any(bin(s["look"] ^ h).count("1") <= 10 for h in cut_looks)
            scans = [s for s in scans if not cut(s)]
            clean = [c for c in clean if not cut(c)]
        if not scans:
            continue
        best = _best_scan(scans, clean)
        if not _release_rank(best["rel"])[0]:
            return best["url"]
        upload = upload or best["url"]                   # none of the group's others was sold either
    return upload or (None if missed else "")


def _look(img) -> int:
    """A 64-bit difference hash of a QImage: two scans of one picture differ in a few bits."""
    from PyQt6.QtGui import QImage
    from PyQt6.QtCore import Qt
    img = img.convertToFormat(QImage.Format.Format_Grayscale8).scaled(
        9, 8, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = bits << 1 | (img.pixelColor(x, y).value() > img.pixelColor(x + 1, y).value())
    return bits


def _art_look(url: str) -> int | None:
    """_look of the picture at `url`, None when it cannot be had."""
    from PyQt6.QtGui import QImage
    if not url:
        return None
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
            data = r.read()
    except Exception:                                    # noqa: BLE001
        return None
    img = QImage.fromData(data)
    return None if img.isNull() else _look(img)


def _compilation(release: dict) -> bool:
    return "Compilation" in ((release.get("release-group") or {}).get("secondary-types") or [])


VERSION_WORDS = re.compile(r"\b(remix|mix|edit|live|acoustic|instrumental|sped|slowed|extended|"
                           r"demo|cover|karaoke|unplugged|reprise|nightcore|8d|a[\s-]?capp?ella)\b")


def versions(title: str) -> set:
    """The words that make a cut another version of the song: "(LUCA LUSH Remix)" is not "Alone"."""
    return set(VERSION_WORDS.findall((title or "").lower()))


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


def _ytdl(opts: dict):
    import yt_dlp
    import music_video as MV
    base = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True}
    try:
        import ytdlp_fresh
        base["js_runtimes"] = ytdlp_fresh.js_runtimes()      # not deno alone (yt-dlp's default)
    except Exception:                                        # noqa: BLE001
        pass
    if time.time() < MV.V4_ONLY[0]:
        base["source_address"] = "0.0.0.0"              # IPv4: YouTube flagged the IPv6 address
    return yt_dlp.YoutubeDL({**base, **opts})


AUDIO_FMT = "bestaudio[ext=m4a]/bestaudio[protocol^=http]/bestaudio"
# no HLS/DASH manifests: audio plays from the https file, and the m3u8 alone took ~1.1s a lookup
AUDIO_OPTS = {"format": AUDIO_FMT, "extractor_args": {"youtube": {"skip": ["hls", "dash"]}}}
# Asked first: visionos alone, which needs no player script. Its links are served at once, where a
# fresh c=TVHTML5 link (yt-dlp's default puts tv_samsung first) answers 403 for 4.3-12.7s
# (stream_relay.YOUNG). On 27 videos (2026-12-11) it gave the same itag 140, length, size and caption
# links as the default, in 0.83s against 2.58s (medians). The default is asked when it finds nothing.
AUDIO_FIRST = {"format": AUDIO_FMT,
               "extractor_args": {"youtube": {"skip": ["hls", "dash"], "player_client": ["visionos"]}}}
_AUDIO_YDL = threading.local()


def _audio_ytdl(first: bool = False):
    """This thread's kept YoutubeDL for audio lookups (`first`: AUDIO_FIRST's): its extractor keeps
    YouTube's player script, which a new one downloads again each lookup (0.5-1.1s, measured 2026-11-03)."""
    import music_video as MV
    v4 = time.time() < MV.V4_ONLY[0]
    pair = getattr(_AUDIO_YDL, "y", None)
    if pair is None:
        pair = _AUDIO_YDL.y = {}
    kept = pair.get(first)
    if kept is None or kept[0] != v4:
        if kept is not None:
            try:
                kept[1].close()
            except Exception:                            # noqa: BLE001
                pass
        kept = pair[first] = (v4, _ytdl(AUDIO_FIRST if first else AUDIO_OPTS))
    return kept[1]


def _drop_first() -> None:
    """This thread's kept AUDIO_FIRST session let go: the next lookup starts a new one."""
    kept = (getattr(_AUDIO_YDL, "y", None) or {}).pop(True, None)
    if kept is not None:
        try:
            kept[1].close()
        except Exception:                                # noqa: BLE001
            pass


def _audio_info(url: str) -> dict:
    """yt-dlp's info for `url`: AUDIO_FIRST's for a YouTube link, the default clients' when it
    gave no link (`audio-first-missed` row). A link refused past its first 1 MB is asked for once
    more in a new session: the refusal sticks to the session (2026-12-16, every link of the running
    app's refused while new ones got 54 of 54), then the default clients are asked. A bot check from it is raised as it is: the default
    clients would be refused alike, and _audio takes it to MV._blocked."""
    if "youtube.com/" in url or "youtu.be/" in url:
        import stream_relay as SR
        try:
            why = "no link"
            for _ in range(2):
                info = _audio_ytdl(True).extract_info(url, download=False)
                if not info.get("url"):
                    break
                if not SR.refused_past(info["url"]):
                    return info
                why = "refused past 1 MB"
                SR._note("audio-first-refused", url=url[:120])
                _drop_first()
        except ImportError:
            raise
        except Exception as e:                           # noqa: BLE001
            if "not a bot" in str(e):
                raise
            why = str(e)[:160]
        SR._note("audio-first-missed", url=url[:120], why=why)     # the local player's follow.log
    return _audio_ytdl().extract_info(url, download=False)


def recase(theirs: str, ours: str) -> str:
    """Apple's words in the song's own casing: Apple title-cases everything ("Ugly"), where
    the artist's release, Deezer and YouTube Music all write "ugly"."""
    if not ours or not theirs:
        return theirs or ours
    squash = lambda s: re.sub(r"[\W_]+", "", s.casefold())
    if squash(theirs) == squash(ours):
        return ours                     # only case and punctuation differ ("Isn't It Obvious"): the release's
    own = {squash(w): w for w in re.findall(r"\w[\w'’]*", ours)}
    return re.sub(r"\w[\w'’]*", lambda m: own.get(squash(m.group(0)), m.group(0)), theirs)


_FEAT = re.compile(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s+([^\)\]]+)[\)\]]"
                   r"|\s+(?:feat|ft|featuring)\.?\s+(.+)$", re.I)


def drop_credited_feat(title: str, artist: str) -> str:
    """"Psychoboost feat danny brown" by "Jane Remover, Danny Brown" -> "Psychoboost": a featured
    name the credits already carry is said once. Kept when any name in it is not credited."""
    credited = {norm(a) for a in re.split(r",|&", artist or "") if norm(a)}

    def cut(m):
        names = [norm(n) for n in re.split(r",|&|\band\b", m.group(1) or m.group(2)) if norm(n)]
        return "" if names and all(n in credited for n in names) else m.group(0)
    return _FEAT.sub(cut, title or "").strip() or title


class YouTubeBlocked(RuntimeError):
    """YouTube answered "confirm you're not a bot": every upload fails alike until it lifts."""


def yt_blocked() -> float:
    """Seconds until YouTube is asked again (0 when it may be); shared with music videos."""
    import music_video as MV
    return max(0.0, MV.BLOCKED[0] - time.time())


def _audio(video: str) -> tuple[str, float, float]:
    """(stream url, seconds long, unix time it stops working)."""
    url = video if video.startswith("http") else "https://music.youtube.com/watch?v=" + video
    if ".bandcamp.com/track/" in url:
        import pasted_links                  # yt-dlp no longer reads Bandcamp's pages (2026-10)
        return pasted_links.bandcamp_audio(url)
    import music_video as MV
    if yt_blocked() and "soundcloud.com/" not in url:
        raise YouTubeBlocked("YouTube asked to confirm we are not a bot")
    v4 = time.time() < MV.V4_ONLY[0]
    try:
        info = _audio_info(url)
    except ImportError:
        return _audio_cli(url)
    except Exception as e:                               # noqa: BLE001
        if not MV._blocked(e, v4):
            raise
        try:
            info = _audio_info(url)                      # once more, over IPv4 (see MV._blocked)
        except Exception as e2:                          # noqa: BLE001
            MV._blocked(e2, True)
            if yt_blocked():
                raise YouTubeBlocked("YouTube asked to confirm we are not a bot") from e2
            raise
    if info.get("id"):
        YC.LINKS[info["id"]] = YC.links_of(info)      # its captions, for the lyrics on its clock
    stream = info.get("url") or ""
    exp = re.search(r"[?&]expire=(\d+)", stream)
    return stream, float(info.get("duration") or 0), float(exp.group(1)) if exp else _policy_end(stream)


def _policy_end(url: str) -> float:
    """When a CloudFront-signed link (SoundCloud's HLS) stops opening: its Policy's
    DateLessThan, ~5 min after it was made, not its 2-hour expires=."""
    m = re.search(r"[?&]Policy=([^&]+)", url)
    try:
        p = m.group(1).replace("-", "+").replace("_", "=").replace("~", "/")
        st = json.loads(base64.b64decode(p + "=="))["Statement"][0]
        return float(st["Condition"]["DateLessThan"]["AWS:EpochTime"])
    except Exception:                                    # noqa: BLE001
        return time.time() + 3600


def save_stream(url: str, folder: pathlib.Path, name: str) -> str:
    """The stream Mild Lyrics is playing, saved whole into `folder` for the editor: the same
    recording as heard, and no YouTube lookup (the link is already signed). Its path."""
    import urllib.parse
    mime = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("mime", [""])[0]
    ext = {"audio/mp4": ".m4a", "audio/webm": ".webm", "audio/mpeg": ".mp3"}.get(mime, ".m4a")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name.strip(" -"))[:120] or "song")
    path = path.with_name(path.name + ext)
    tmp = path.with_name(path.name + ".part")
    # googlevideo paces a request with no Range to ~32KB/s (100s a song); "bytes=0-" comes at full speed.
    # open_new waits out a just-made link's 403, as the relay does for the player.
    import stream_relay as SR
    with SR.open_new(url, {"User-Agent": "Mozilla/5.0", "Range": "bytes=0-"}, timeout=20) as r, \
            open(tmp, "wb") as f:
        want = r.headers.get("Content-Length", "")
        while chunk := r.read(1 << 16):
            f.write(chunk)
    got = tmp.stat().st_size
    if got < 32 * 1024:
        tmp.unlink(missing_ok=True)
        raise OSError("the stream came back nearly empty")
    # A connection dropped mid-body reads as a clean end (http.client returns b"", no error):
    # a throttled googlevideo kept 590KB of a 3.7MB song as the whole of it, and the kept copy
    # stopped at 48s on every play after (2026-12-04).
    if want.isdigit() and got < int(want):
        tmp.unlink(missing_ok=True)
        raise OSError(f"the stream ended early: {got} of {want} bytes")
    tmp.replace(path)
    return str(path)


def _audio_cli(url: str) -> tuple[str, float, float]:
    import local_align
    import noconsole
    import music_video as MV
    v4 = ["-4"] if time.time() < MV.V4_ONLY[0] else []
    out = noconsole.run(local_align.ytdlp() + v4 + ["-f", AUDIO_FMT, "--extractor-args", "youtube:skip=hls,dash", "--print", "url",
                                               "--print", "duration", "--", url],
                        capture_output=True, text=True, timeout=60).stdout.split()
    if len(out) < 2:
        raise RuntimeError("yt-dlp found no audio")
    exp = re.search(r"[?&]expire=(\d+)", out[0])
    return out[0], float(out[1] or 0), float(exp.group(1)) if exp else time.time() + 3600


# YouTube Music's own search, "Songs" only: Art Tracks, the label's upload of the
# release the streaming services carry (MUSIC_VIDEO_TYPE_ATV), not a music video.
YTM_SEARCH = "https://music.youtube.com/youtubei/v1/search?prettyPrint=false"
YTM_SONGS = "EgWKAQIIAWoMEA4QChADEAQQCRAF"
YTM_VIDEOS = "EgWKAQIQAWoMEA4QChADEAQQCRAF"
YTM_CLIENT = {"clientName": "WEB_REMIX", "clientVersion": "1.20241023.01.00", "hl": "en"}
OTHER_CUT = re.compile(r"\b(live|acoustic|remix|instrumental|karaoke|demo|slowed|sped up|reverb|"
                       r"version|edit|mix|cover|nightcore|8d|a[\s-]?capp?ella)\b", re.I)
# somebody else's recording of it, said in the artist or the album: "METEORA: Tribute to Linkin Park"
NOT_THEIRS = re.compile(r"\b(tribute|karaoke|in the style of|originally performed|made famous|"
                        r"cover(?:s|ed)?|lullaby|lullabies|piano versions?|string quartet|8[- ]?bit)\b", re.I)
# what may follow a release's name: "Song - 2011 Remaster" is the song, "Song 2" is not
TAG_TAIL = re.compile(r"\s+[-–—~～/|]\s.*$")
PICK_V = 8                  # saved uploads picked before an earlier rule are picked again (v2 took a tribute act,
                            # v3 a clean copy over the explicit one, v4 live uploads at heard lengths, v5 an a cappella cut,
                            # v6 the clean copy where the explicit one was off the first page, v7 any upload of the
                            # right length: SoundCloud's "eggman" for STARSET's unreleased "e n 1 g m a")
TWIN_V = 1                  # saved uploads checked once against same-named twins with other guests (twin_cut)
# Uploads that are not the recording, for audio: unlike the music video's NOT_IT, "audio" and
# "lyrics" uploads stay (they carry the studio track). A word the asked title has is allowed.
NOT_RECORDING = ("live", "acoustic", "cover", "remix", "instrumental", "karaoke", "nightcore", "demo",
                 "tribute", "rehearsal", "sessions?", "mashup", "parody", r"sped[\s-]?up", "slowed", "reverb",
                 "8d", "reaction", "performance", "unplugged", "tiny desk", "concert", "festival", "tour",
                 "big weekend", "live lounge", "bbc", "radio 1", "glastonbury", "coachella", "lollapalooza",
                 "in studio", "interview", "teaser", "trailer", r"choreograph\w*", "dance practice", r"a[\s-]?capp?ella")


def _credits(artists: str) -> set[str]:
    return {n for n in (norm(x) for x in re.split(r",|&|\bfeat\.?|\bft\.?|\bwith\b|\bx\b|\band\b", artists or "")) if n}


def _feat_credits(title: str) -> set[str]:
    """The names a title's "(feat. X)" credits, as _credits spells them."""
    return {n for m in LS.FEATURING.finditer(title or "") for n in _credits(m.group(1) or m.group(2))}


def _credited(who: str, artists: str) -> bool:
    """Whether `who` is one of the credited names, not merely inside one ("...Tribute to Linkin Park")."""
    return who in _credits(artists) or who == norm(artists)


def _ytm_rows(q: str, params: str = YTM_SONGS) -> list[dict]:
    body = json.dumps({"context": {"client": YTM_CLIENT}, "query": q, "params": params}).encode()
    req = urllib.request.Request(YTM_SEARCH, data=body, headers={
        "Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
        "Origin": "https://music.youtube.com", "Referer": "https://music.youtube.com/"})
    with urllib.request.urlopen(req, timeout=10) as r:
        got = json.loads(r.read())
    found = []

    def walk(o):
        if isinstance(o, dict):
            if "musicResponsiveListItemRenderer" in o:
                found.append(o["musicResponsiveListItemRenderer"])
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(got)
    out = []
    for it in found:
        vid = (it.get("playlistItemData") or {}).get("videoId") or ""
        cols = [((c.get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text") or {}).get("runs") or []
                for c in it.get("flexColumns") or []]
        if not vid or len(cols) < 2:
            continue
        title = "".join(r.get("text", "") for r in cols[0])
        parts = [r.get("text", "") for r in cols[1]]
        segs = "".join(parts).split(" • ")
        dur = segs[-1].strip() if segs and re.fullmatch(r"\d+:\d{2}(:\d{2})?", segs[-1].strip()) else ""
        secs = 0
        for x in dur.split(":") if dur else []:
            secs = secs * 60 + int(x)
        out.append({"id": vid, "title": title, "artist": segs[0] if segs else "",
                    "album": segs[1] if len(segs) > 2 else "", "secs": secs,
                    "atv": "MUSIC_VIDEO_TYPE_ATV" in json.dumps(it),
                    "omv": "MUSIC_VIDEO_TYPE_OMV" in json.dumps(it),
                    "explicit": "MUSIC_EXPLICIT_BADGE" in json.dumps(it)})
    return out


YTM_NEXT = "https://music.youtube.com/youtubei/v1/next?prettyPrint=false"


def yt_radio(vid: str, clean=None) -> dict:
    """YouTube Music's radio for one song (its "Start radio", RDAMVM<id>): about 50 songs
    from co-listening, no account, the song itself left out. Art Tracks, and with `clean` official
    videos as the song they are of, with no video id, for the resolver to find its Art Track."""
    body = json.dumps({"context": {"client": YTM_CLIENT}, "videoId": vid, "playlistId": "RDAMVM" + vid,
                       "isAudioOnly": True}).encode()
    req = urllib.request.Request(YTM_NEXT, data=body, headers={
        "Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
        "Origin": "https://music.youtube.com", "Referer": "https://music.youtube.com/"})
    with urllib.request.urlopen(req, timeout=10) as r:
        got = json.loads(r.read())
    rows = []

    def walk(o):
        if isinstance(o, dict):
            if "playlistPanelVideoRenderer" in o:
                rows.append(o["playlistPanelVideoRenderer"])
                return
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(got)
    if not rows:
        raise ValueError("no radio")            # a refusal or a changed page: not kept as "no songs"

    def page(run: dict) -> str:
        return (((run.get("navigationEndpoint") or {}).get("browseEndpoint") or {})
                .get("browseEndpointContextSupportedConfigs") or {}) \
            .get("browseEndpointContextMusicConfig", {}).get("pageType", "")
    tracks = []
    for it in rows:
        v = it.get("videoId") or ""
        kind = json.dumps(it.get("navigationEndpoint") or {})
        mv = clean is not None and "MUSIC_VIDEO_TYPE_OMV" in kind
        if not v or v == vid or not (mv or "MUSIC_VIDEO_TYPE_ATV" in kind):
            continue
        runs = (it.get("longBylineText") or {}).get("runs") or []
        artists = [r.get("text", "") for r in runs if page(r) == "MUSIC_PAGE_TYPE_ARTIST"] \
            or ["".join(r.get("text", "") for r in runs).split(" • ")[0]]
        album = next((r.get("text", "") for r in runs if page(r) == "MUSIC_PAGE_TYPE_ALBUM"), "")
        title = "".join(r.get("text", "") for r in (it.get("title") or {}).get("runs") or [])
        secs = 0
        for x in "".join(r.get("text", "") for r in (it.get("lengthText") or {}).get("runs") or []).split(":"):
            secs = secs * 60 + int(x) if x.strip().isdigit() else secs
        thumbs = (it.get("thumbnail") or {}).get("thumbnails") or []
        by = ", ".join(a for a in artists if a)
        if mv:
            title = song_of_video(title, artists[0], clean)[0]
            v, secs = "", 0                     # the video's length is not the song's
        tracks.append({"uri": f"youtube:video:{v}" if v else "", "uid": "", "name": title, "sub": by,
                       "song": title, "song_by": by, "artists": [{"name": a, "uri": ""} for a in artists],
                       "album": album, "album_uri": "",
                       "art": thumbs[-1].get("url", "") if thumbs else f"https://i.ytimg.com/vi/{v}/hqdefault.jpg",
                       "ms": secs * 1000, "plays": 0, "kind": "track", "yt": v})
    return {"uri": "youtube:radio:" + vid, "tracks": tracks}


def yt_video_of(title: str, artist: str, clean) -> dict:
    """{"vid": the song's official music video on YouTube Music, or ""}."""
    want, who = norm(title), norm(artist.split(",")[0])
    for r in _ytm_rows(f"{title} {artist}", YTM_VIDEOS):
        if r["omv"] and _credited(who, r["artist"]) and norm(song_of_video(r["title"], r["artist"], clean)[0]) == want:
            return {"vid": r["id"]}
    return {"vid": ""}


YTM_ARTISTS = "EgWKAQIgAWoKEAkQChAFEAMQBA%3D%3D"
YTM_BROWSE = "https://music.youtube.com/youtubei/v1/browse?prettyPrint=false"


def _ytm(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, data=json.dumps(dict(body, context={"client": YTM_CLIENT})).encode(), headers={
        "Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
        "Origin": "https://music.youtube.com", "Referer": "https://music.youtube.com/"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _find(o, key: str, out: list) -> list:
    """Every `key` object in a YouTube Music answer, in order."""
    if isinstance(o, dict):
        if key in o:
            out.append(o[key])
            return out
        for v in o.values():
            _find(v, key, out)
    elif isinstance(o, list):
        for v in o:
            _find(v, key, out)
    return out


def plays_of(text: str) -> int:
    """'35M plays' -> 35000000; YouTube Music rounds its counts."""
    m = re.match(r"\s*([\d.,]+)\s*([KMB]?)", text or "", re.I)
    if not m:
        return 0
    n = float(m.group(1).replace(",", "") or 0)
    return int(n * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()])


def yt_artist_top(name: str) -> dict:
    """An artist's top songs on YouTube Music, most played first: the artist page's five carry
    their plays ("35M plays", in `plays_text`), and its Top songs playlist gives the order past
    them and each song's length. The artist is the search hit spelt `name`, else none."""
    def cols(it):
        return [((c.get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text") or {}).get("runs") or []
                for c in it.get("flexColumns") or []]

    def text(runs):
        return "".join(r.get("text", "") for r in runs)
    hits = []
    for it in _find(_ytm(YTM_SEARCH, {"query": name, "params": YTM_ARTISTS}), "musicResponsiveListItemRenderer", []):
        c = cols(it)
        b = ((it.get("navigationEndpoint") or {}).get("browseEndpoint") or {}).get("browseId", "")
        if c and b.startswith("UC"):
            hits.append((text(c[0]), b))
    bid = (spelt_like(hits, name, lambda h: h[0]) or ("", ""))[1]
    if not bid:
        return {"uri": "youtube:top:" + name, "tracks": []}
    page = _ytm(YTM_BROWSE, {"browseId": bid})
    shelf = next((sh for sh in _find(page, "musicShelfRenderer", [])
                  if text((sh.get("title") or {}).get("runs") or []).lower() in ("top songs", "songs")), None)
    if shelf is None:
        return {"uri": "youtube:top:" + name, "tracks": []}

    def row(it) -> dict | None:
        vid = (it.get("playlistItemData") or {}).get("videoId") or ""
        c = cols(it)
        if not vid or len(c) < 2 or "MUSIC_VIDEO_TYPE_ATV" not in json.dumps(it.get("overlay") or c[0]):
            return None
        artists = [r.get("text", "") for r in c[1] if (r.get("navigationEndpoint") or {}).get("browseEndpoint")] \
            or [text(c[1]).split(" • ")[0]]
        rest = [text(x) for x in c[2:]]
        plays = next((x for x in rest if x.lower().endswith(("plays", "play"))), "")
        album = next((x for x in rest if x and x != plays), "")
        fixed = (it.get("fixedColumns") or [{}])[0].get("musicResponsiveListItemFixedColumnRenderer") or {}
        dur = text((fixed.get("text") or {}).get("runs") or []).strip()
        secs = 0
        for x in dur.split(":") if re.fullmatch(r"\d+:\d{2}(:\d{2})?", dur) else []:
            secs = secs * 60 + int(x)
        thumbs = ((it.get("thumbnail") or {}).get("musicThumbnailRenderer") or {}).get("thumbnail", {}).get("thumbnails") or []
        art = re.sub(r"=w\d+-h\d+", "=w544-h544", thumbs[-1].get("url", "")) if thumbs else ""
        by = ", ".join(a for a in artists if a)
        return {"uri": f"youtube:video:{vid}", "uid": "", "name": text(c[0]), "sub": by, "song": text(c[0]),
                "song_by": by, "artists": [{"name": a, "uri": ""} for a in artists], "album": album,
                "album_uri": "", "art": art or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "ms": secs * 1000,
                "plays": plays_of(plays), "plays_text": plays, "kind": "track", "yt": vid}
    top = [r for r in (row(it["musicResponsiveListItemRenderer"]) for it in shelf.get("contents") or []
                       if "musicResponsiveListItemRenderer" in it) if r]
    more = ((shelf.get("bottomEndpoint") or {}).get("browseEndpoint") or {}).get("browseId", "")
    if more:
        try:
            full = [r for r in (row(it) for it in _find(_ytm(YTM_BROWSE, {"browseId": more}),
                                                        "musicResponsiveListItemRenderer", [])) if r]
        except (OSError, ValueError):
            full = []
        seen = {t["yt"]: t for t in top}
        for t in full:
            got = seen.get(t["yt"])
            if got is not None:
                got["ms"] = got["ms"] or t["ms"]
            elif len(top) < 20:
                top.append(t)
    return {"uri": "youtube:top:" + name, "tracks": top}


def release_of(title: str, artist: str, length: float = 0, album: str = "", clean: bool = False,
               also: float = 0) -> list[str]:
    """The release itself on YouTube Music: same name, same artist, same length to 2s.

    A cut the catalogue did not ask for (live, remix, sped up...) is refused. The explicit copy
    comes before a clean one unless the catalogue's track is the clean edit; then the album
    breaks a tie between the single and the album's copy."""
    who = norm(artist.split(",")[0])
    want = norm(title)
    # A music video's "Tacones Rojos With John Legend" is the release "Tacones Rojos" crediting him.
    m = re.match(r"(.+?)\s+with\s+(.+)$", title, re.I)
    plain, guest = (norm(m.group(1)), norm(re.split(r",|&", m.group(2))[0])) if m else ("", "")
    asks_cut = bool(OTHER_CUT.search(title))
    asked = (_credits(artist) | _feat_credits(title)) - {who}
    queries, keep, seen = [f"{artist.split(',')[0]} {title}"], [], set()
    for q in queries:                        # one more, naming the guests, if no row credits them
        try:
            rows = _ytm_rows(q)
        except Exception:                                      # noqa: BLE001
            break
        for r in rows:
            if r["id"] in seen:
                continue
            seen.add(r["id"])
            if not r["atv"]:
                continue
            name = norm(TAG_TAIL.sub("", r["title"]))
            guested = bool(plain) and name == plain and _credited(guest, r["artist"])
            if (name != want and not guested) or (norm(r["title"]) != want and OTHER_CUT.search(r["title"])):
                continue
            if who and not _credited(who, r["artist"]):
                continue
            if NOT_THEIRS.search(r["artist"] + " " + r["album"]) and not NOT_THEIRS.search(title + " " + album):
                continue
            if not asks_cut and OTHER_CUT.search(r["title"] + " " + r["album"]) and not OTHER_CUT.search(album):
                continue
            gap = abs(r["secs"] - length) if length and r["secs"] else 0.0
            if length and gap > 2.0:
                if not (also and r["secs"] and abs(r["secs"] - also) <= 2.0):
                    continue
                gap = 1.5 + abs(r["secs"] - also)        # at Apple's length: after any copy at the asked one
            # a copy crediting someone not asked for is the guest version: "Tacones Rojos" with John Legend;
            # YouTube Music names guests in the title ("Take Me to the Beach (feat. Ado)"), one single per guest
            theirs, ours = _credits(r["artist"]) | _feat_credits(r["title"]), _credits(artist) | _feat_credits(title)
            extra = bool(theirs - ours - {guest})
            keep.append((extra, bool(ours - theirs - {who}), r["explicit"] == clean,
                         gap - (0.5 if album and norm(album) == norm(r["album"]) else 0.0), r["id"]))
        if len(queries) == 1 and asked and not any(not k[1] for k in keep):
            queries.append(f"{queries[0]} {' '.join(sorted(asked))}")   # the Jungeli single was past the first page
        elif len(queries) == 1 and not clean and keep and all(k[2] for k in keep) \
                and any(r["explicit"] and _credited(who, r["artist"]) for r in rows):
            queries.append(f"{queries[0]} explicit")   # a page shows one of a clean/explicit pair (Popular)
    keep.sort()
    return [vid for *_rank, vid in keep]


def isrc_release(isrc: str) -> str:
    """The release with this ISRC on YouTube Music, or "". Its search finds an ISRC as the first
    row, then unrelated songs, so a row counts only with Deezer's name, artist and length for it."""
    try:
        dz = _get(f"{DZ}/track/isrc:{isrc}")
        rows = _ytm_rows(isrc)
    except Exception:                                          # noqa: BLE001
        return ""
    if not isinstance(dz, dict) or not dz.get("title"):
        return ""
    want = {norm(dz.get("title_short") or ""), norm(dz["title"])} - {""}
    who = norm((dz.get("artist") or {}).get("name", ""))
    secs = float(dz.get("duration") or 0)
    for r in rows[:3]:
        if r["atv"] and norm(TAG_TAIL.sub("", r["title"])) in want and (not who or _credited(who, r["artist"])) \
                and (not secs or not r["secs"] or abs(r["secs"] - secs) <= 2.0):
            return r["id"]
    return ""


def twin_cut(title: str, artist: str, length: float, vid: str, toward_only: bool = False) -> str:
    """The upload of the cut whose guests match the ask, where same-named twins differ only in a guest.

    YouTube Music credits JID on both Enemy releases; Deezer's credits and ISRCs tell them apart.
    toward_only: switch only to a guest the ask names (a row's own pick, never away from its guest)."""
    who = norm(artist.split(",")[0])
    asked = (_credits(artist) | _feat_credits(title)) - {who}
    if toward_only and not asked:
        return vid
    try:
        q = urllib.parse.quote(dz_query(artist.split(",")[0] + " " + title))
        rows = _get(f"{DZ}/search?q={q}&limit=25").get("data") or []
        rows = [r for r in rows if norm(r.get("title", "")) == norm(title)
                and _credited(who, (r.get("artist") or {}).get("name", ""))
                and (not length or abs(float(r.get("duration") or 0) - length) <= 2.0)][:TWIN_READS]
        if len(rows) < 2:
            return vid
        with CF.ThreadPoolExecutor(4) as ex:
            full = [f for f in ex.map(lambda r: _get(f"{DZ}/track/{r['id']}"), rows) if isinstance(f, dict)]
    except Exception:                                          # noqa: BLE001
        return vid
    sets = [({norm(c.get("name", "")) for c in f.get("contributors") or []} - {who}, f.get("isrc", "")) for f in full]
    if not sets:
        return vid
    # the names that alone set two twins apart: Riot's copy credits JID without Arcane or League of Legends
    gaps = [a ^ b for i, (a, _x) in enumerate(sets) for b, _y in sets[i + 1:] if a ^ b]
    if not gaps:
        return vid
    least = min(map(len, gaps))
    differ = set().union(*(g for g in gaps if len(g) == least))
    want = asked & differ
    if toward_only and not want:
        return vid
    for s, isrc in sets:
        if isrc and s & differ == want:
            got = isrc_release(isrc)
            if got:
                return got
    return vid


def not_recording(title: str):
    """A pattern for uploads that are not the recording `title` names (see NOT_RECORDING)."""
    asked = title.casefold()
    words = [w for w in NOT_RECORDING if not re.search(rf"\b{w}\b", asked)]
    return re.compile(rf"\b({'|'.join(words)})\b", re.I)


def _letters(s: str) -> str:
    """An upload's title as letters and digits only, brackets kept: "STARSET - [aether]" is "starsetaether"."""
    s = unicodedata.normalize("NFKD", s or "").casefold()
    return "".join(ch for ch in s if ch.isalnum() and not unicodedata.combining(ch))


def _candidates(title: str, artist: str, length: float = 0, album: str = "", clean: bool = False,
                also: float = 0, isrc: str = "", wide: bool = False, stop=None, urgent: bool = True) -> list[str]:
    """Uploads of this recording, best first.

    local_align.find is the editor's own search -- YouTube by plays and as
    Topic releases, and SoundCloud, judged by length and against live and
    remix cuts. YouTube Music's own release (release_of) comes first: it is
    the master the streaming services carry, and found in half a second. With an ISRC,
    that very pressing before it (isrc_release). wide: the search past them, for when they
    will not play."""
    exact = isrc_release(isrc) if isrc and not wide else ""
    got = [] if wide else release_of(title, artist, length, album, clean, also)
    if not exact and len(got) > 1:           # same-named twins: the guests decide (see twin_cut)
        best = twin_cut(title, artist, length, got[0])
        got = [best] + [v for v in got if v != best]
    if exact or got:
        return [exact] * bool(exact) + [v for v in got if v != exact]
    try:
        import local_align as LA
        a = artist.split(",")[0].strip()
        found = [u for u, _d in LA.find(f"{a} {title}", length, artist=a, title=title, refuse=not_recording(title),
                                        named=True, stop=stop, urgent=urgent)]
        if found:
            return found[:5]
    except Exception:                                        # noqa: BLE001
        pass
    q = f"{artist.split(',')[0]} {title}"
    out = []
    want, who = "".join(norm(title).split()), "".join(norm(artist.split(",")[0]).split())
    # an upload that names the song, by the artist (in its title or as its channel)
    names = lambda e: (not want or want in _letters(e.get("title", ""))) and (not who or who in _letters(
        f"{e.get('title', '')} {e.get('channel') or ''} {e.get('uploader') or ''}"))
    try:
        with _ytdl({"extract_flat": "in_playlist", "playlistend": 4}) as y:
            got = y.extract_info("https://music.youtube.com/search?q=" + urllib.parse.quote_plus(q) + "#songs",
                                 download=False)
        refuse = not_recording(title)
        for e in (got.get("entries") or [])[:4]:
            if e.get("id") and names(e) and not refuse.search(e.get("title") or ""):
                out.append(e["id"])
    except ImportError:
        pass
    except Exception:                                        # noqa: BLE001
        pass
    try:
        with _ytdl({"extract_flat": "in_playlist"}) as y:
            got = y.extract_info(f"ytsearch5:{q} audio", download=False)
        out += [e["id"] for e in (got.get("entries") or []) if e.get("id") and e["id"] not in out
                and names(e) and not not_recording(title).search(e.get("title") or "")]
    except Exception:                                        # noqa: BLE001
        pass
    return out


def _vid(c: str) -> str:
    """An upload's id, from a bare id or a watch link."""
    return c.split("v=", 1)[1].split("&", 1)[0] if "v=" in c else c


class _Passed(Exception):
    """A song asked to play now was skipped past while it was being looked for."""


def shared_text(o, seen: dict | None = None):
    """`o` (as json.loads gave it) with each repeated string kept once: an album's cover
    link, its name and its artists repeat on every song of it. json.loads shares keys
    only. streams.json at 2254 songs: 4.88 MB -> 4.24 MB (12-12)."""
    seen = {} if seen is None else seen
    if isinstance(o, dict):
        return {k: shared_text(v, seen) for k, v in o.items()}
    if isinstance(o, list):
        return [shared_text(v, seen) for v in o]
    if isinstance(o, str):
        return seen.setdefault(o, o)
    return o


class Resolver(QObject):
    """Track -> {"url", "expires", "spotify", "yt", "len"} on a thread; `ready(key, info|None)`.
    A plugin's audio (plugins.find_audio) is asked for first; its answer carries "source"."""

    ready = pyqtSignal(str, object)
    found_spotify = pyqtSignal(str)         # a song's Spotify id, found after it was already playable
    SP_V = 7                                # 5: Spicy's search (misses asked again); 6: kept ids with no community sync too
    #                                         7: misses again, now asked without a "ft. X" in the title
    SP_AGAIN, SP_RETRY = 86400.0, 600.0     # not on Spotify: ask tomorrow; could not ask: in ten minutes
    SP_GRACE = 1.5                          # once the audio is ready, how much longer the id is waited for
    PLUGIN_WAIT = (8.0, 15.0)               # seconds each plugin has to answer: the song asked to play, one coming up

    def __init__(self, keep: pathlib.Path) -> None:
        super().__init__()
        self.keep = keep
        self.ids: dict[str, dict] = {}
        self.busy: set[str] = set()
        self._lock = threading.Lock()
        self._pool = CF.ThreadPoolExecutor(4)       # songs coming up
        self._now = CF.ThreadPoolExecutor(2)        # the song asked to play: never behind the prefetches
        self._sp = CF.ThreadPoolExecutor(4)         # Spotify ids, which can take 20s: never held up for
        self.warm = None     # (url) -> fetch a found single cover into the covers' disk cache (the window sets it)
        self._sp_now = CF.ThreadPoolExecutor(1)     # the playing song's id: never behind the prefetches' lookups
        self._jobs: dict[str, tuple[CF.Future, bool]] = {}     # key -> (job, asked to play now)
        self._current = ""                          # the last song asked to play now; older asks give way
        self.log = None                             # log(event, **fields): the local player's follow.log
        self._sp_jobs: dict[str, CF.Future] = {}
        self._single_asked: set[str] = set()       # single_due: once per run
        self._plug_no: dict[str, tuple] = {}       # key -> the plugin sources that had nothing for it, this run
        self._ahead: set[str] = set()              # songs coming up, as the player last said (set_ahead)
        self._ahead_asked: set[str] = set()        # look-aheads asked for (want(ahead=True)), not yet done
        self._missed: dict[str, float] = {}        # key -> when a search found no copy (MISS_AGAIN)
        self.urls =keep.with_name("stream-urls.json")
        global ARTISTS_FILE
        ARTISTS_FILE = keep.with_name("spotify-artists.json")
        try:
            self.ids = shared_text(json.loads(keep.read_text(encoding="utf-8")))
        except Exception:                                    # noqa: BLE001
            self.ids = {}
        try:
            now = time.time()
            self.live = {k: v for k, v in json.loads(self.urls.read_text(encoding="utf-8")).items()
                         if v.get("expires", 0) - now > 600
                         and (v.get("whole") or "googlevideo.com/" not in v.get("url", ""))   # else maybe a capped link
                         and (self.ids.get(k) or {}).get("v", 0) >= PICK_V}   # an older pick's link: pick again
        except Exception:                                    # noqa: BLE001
            self.live = {}

    @staticmethod
    def key(t: dict) -> str:
        """The song by its catalogue name: the same key before and after Apple's name is merged in."""
        title, artist = t.get("src_title") or t.get("title", ""), t.get("src_artist") or t.get("artist", "")
        # norm() drops "(feat. X)": the Ernia cut of Take Me to the Beach was kept as the solo's
        feat = sorted(LS._featured(title) - set(LS._who(artist)))
        return f"{norm(title)}{' ft ' + ' '.join(feat) if feat else ''}|{norm(artist)}|" \
               f"{int((t.get('ms') or 0) // 4000)}"

    @staticmethod
    def plugin_sources() -> tuple:
        """The running plugins that offer audio ("plugin:<id>"), in the order they are asked."""
        PL = sys.modules.get("plugins")
        try:
            return tuple(PL.audio_sources()) if PL is not None else ()
        except Exception:                                    # noqa: BLE001
            return ()

    def _plugins_may(self, k: str, t: dict) -> bool:
        """Whether a plugin may still offer this song's audio: one is on, the song is not an
        upload picked by hand (a YouTube result, a pasted link), and they have not all had
        nothing for it this run."""
        if t.get("yt") or t.get("video"):
            return False
        src = self.plugin_sources()
        return bool(src) and self._plug_no.get(k) != src

    def known(self, t: dict) -> dict | None:
        """A resolution still good to play, or None."""
        k = self.key(t)
        got = self.live.get(k)
        if got and got.get("source") and got["source"] not in self.plugin_sources():
            return None                      # its plugin was switched off: resolved again
        if got and not got.get("source") and self._plugins_may(k, t):
            return None                      # a plugin is asked before the upload found earlier
        if got and self._stray_guest((self.ids.get(k) or {}).get("meta") or {}):
            return None                      # another guest's cut: _resolve checks it (the kept link skipped that)
        if self._other_pressing(t, self.ids.get(k) or {}):
            return None
        # a Policy link (SoundCloud) need only open: its segments last hours, the playlist ~5 min
        need = 30 if got and "Policy=" in got["url"] else 300
        return got if got and got["expires"] - time.time() > need else None

    @staticmethod
    def _other_pressing(t: dict, saved: dict) -> bool:
        """Whether the kept upload was picked by name, or for another ISRC, while this song asks for
        its ISRC's own pressing (`pressing`: a listener given a sharer's file; Deezer's rows may be clean edits)."""
        isrc = str(t.get("isrc") or "") if t.get("pressing") else ""
        return bool(isrc) and not t.get("yt") and saved.get("isrc") != isrc

    def spotify_of(self, t: dict) -> str:
        """The song's Spotify id: the item's own, unless it is a copy of one this lookup replaced."""
        saved = self.ids.get(self.key(t)) or {}
        own = t.get("spotify", "")
        if own and (saved.get("x") or {}).get(own):
            return saved["x"][own]               # a clean pressing's explicit one (see explicit_of)
        return saved.get("spotify", "") if not own or own == saved.get("sp_was") else own

    def yt_of(self, t: dict) -> str:
        saved = self.ids.get(self.key(t)) or {}
        tw = saved.get("twin") or {}
        if t.get("yt") and not t.get("video") and tw.get("v") == TWIN_V and tw.get("of") == t["yt"]:
            return tw.get("to") or t["yt"]
        return t.get("yt") or saved.get("yt", "")

    def pick_of(self, t: dict) -> dict | None:
        """The upload a song would play with no search, live link or not: {"yt", "spotify",
        "meta", "lens"}; None where _resolve would pick it again."""
        if self._plugins_may(self.key(t), t):
            return None                      # a plugin is asked first: no saved upload stands in
        saved = self.ids.get(self.key(t)) or {}
        vid = t.get("yt") or saved.get("yt", "")
        if not vid or (not t.get("yt") and (saved.get("v", 0) < PICK_V or saved.get("hand"))):
            return None
        tw = saved.get("twin") or {}
        if t.get("yt") and not t.get("video") and tw.get("v") == TWIN_V and tw.get("of") == vid:
            vid = tw.get("to") or vid        # the guest's cut of a same-named twin (see twin_cut)
        meta = saved.get("meta") or {}
        if self._stray_guest(meta):
            return None
        lens = () if t.get("yt") else ((t.get("ms") or 0) / 1000.0, (meta.get("card_ms") or 0) / 1000.0)
        return {"yt": vid, "spotify": self.spotify_of(t), "meta": meta, "lens": lens}

    def sp_due(self, saved: dict) -> bool:
        """Whether to look for a song's Spotify id (again); a found one is only checked, once."""
        if saved.get("spotify"):
            return saved.get("sp_v") != self.SP_V
        if saved.get("sp_v") != self.SP_V:
            return True
        n = int(saved.get("sp_n") or 1)
        wait = min(self.SP_AGAIN, self.SP_RETRY * 2 ** (n - 1)) if saved.get("sp_unsure") else self.SP_AGAIN
        return time.time() - float(saved.get("sp_tried") or 0) > wait

    def sp_note(self, saved: dict, sid: str, trouble: list) -> None:
        saved["spotify"] = sid
        saved["sp_v"] = self.SP_V
        if not sid:
            saved["sp_tried"] = time.time()
            saved["sp_unsure"] = bool(trouble)
            saved.pop("sp_nosession", None)
            saved["sp_n"] = int(saved.get("sp_n") or 0) + 1 if trouble else 0   # unsure again: wait twice as long

    def look_spotify(self, t: dict, k: str = "", now: bool = False) -> CF.Future | None:
        """Look for a song's Spotify id on the side; the lookup already running if there is one.
        `now` for the song playing: queued behind 8 prefetch lookups, Loca's id took 36s (2026-11-02)."""
        k = k or self.key(t)
        kept = (self.ids.get(k) or {}).get("spotify", "")
        if t.get("spotify") and t["spotify"] != kept:
            return self.explicit_of(t, k, now)
        if not self.sp_due(self.ids.get(k) or {}):
            return None                      # (the same id as kept: a queue item's copy of this lookup's)
        with self._lock:
            if ("sp|" + k) in self.busy:
                f = self._sp_jobs.get(k)
                if not (now and f is not None and f.cancel()):
                    return f                 # running already: that one
            self.busy.add("sp|" + k)

        def run() -> str:
            trouble: list = []
            old = int((self.ids.get(k) or {}).get("sp_v") or 0)
            try:
                # A kept id from the old chain is searched once unless its held Spicy doc is a
                # community sync (beamer boy: a duplicate EP copy, Apple's sync only, 2026-11-05).
                # A search's id is explicit-aware already (spicy_track_id).
                if kept and old < 6 and not LS.community_sync(LS.spicy_held(kept)):
                    sid = spotify_id_of(t, trouble, wants_clean(t), look_ahead=not now) or kept
                else:
                    sid = kept or spotify_id_of(t, trouble, wants_clean(t), look_ahead=not now)
                if sid == kept and kept and old < 4 and not wants_clean(t):
                    sid = LS.explicit_twin(kept) or kept
            except Exception:                                # noqa: BLE001
                sid, trouble = kept, ["?"]
            with self._lock:
                self.busy.discard("sp|" + k)
                self._sp_jobs.pop(k, None)
                saved = self.ids.setdefault(k, {})
                if kept and sid != kept:
                    saved["sp_was"] = kept                   # queue items holding it take the new one
                self.sp_note(saved, sid, trouble)            # not found: tomorrow; not asked: soon
                if sid and k in self.live:
                    self.live[k]["spotify"] = sid
            self._save()
            if sid and sid != kept:
                self.keep_for_lyrics(t, sid, kept)
                self.found_spotify.emit(k)
            return sid
        with self._lock:
            f = self._sp_jobs[k] = (self._sp_now if now else self._sp).submit(run)
        return f

    def explicit_of(self, t: dict, k: str, now: bool = False) -> CF.Future | None:
        """A catalogue's own id on the item (a library's clean pressing) checked once for its
        explicit one, kept per id in saved["x"]; the audio pick is explicit too."""
        own = t["spotify"]
        if own in ((self.ids.get(k) or {}).get("x") or {}) or wants_clean(t):
            return None
        with self._lock:
            if ("x|" + k) in self.busy:
                return None
            self.busy.add("x|" + k)

        def run() -> str:
            ex = LS.explicit_twin(own)
            with self._lock:
                self.busy.discard("x|" + k)
                self.ids.setdefault(k, {}).setdefault("x", {})[own] = ex
            self._save()
            if ex:
                self.keep_for_lyrics(t, ex, own)
                self.found_spotify.emit(k)
            return ex or own
        return (self._sp_now if now else self._sp).submit(run)

    @staticmethod
    def keep_for_lyrics(t: dict, sid: str, was: str = "") -> None:
        """A Spotify id found for a song is kept under the song's name key too, where the lyric
        fetch for a player with no Spotify id of its own looks (LS.spotify_id_known): it goes
        to Spicy Lyrics straight away instead of walking the rest first. One the window found
        itself stays: local_player holds a playing song on it (2026-10-30)."""
        import lyric_sources as LS
        for title, artist in {(t.get("title", ""), t.get("artist", "")),
                              (t.get("src_title") or "", t.get("src_artist") or "")}:
            if title:
                try:
                    key = song_key(title, artist)
                    if LS.spotify_id_known(key) in (None, "", was):
                        LS.spotify_id_keep(key, sid)
                except Exception:                            # noqa: BLE001
                    pass

    MISS_AGAIN = 1800.0     # s before a song no copy was found for is looked up ahead again

    def want(self, t: dict, now: bool = False, ahead: bool = False) -> None:
        """Resolve a song; `now` for the one asked to play, which goes before any coming up.
        `ahead`: a look-ahead (the player's next few), which gives way once its song is no longer
        coming up (set_ahead), and is not asked again soon for a song no copy was found for."""
        k = self.key(t)
        with self._lock:
            if now:
                self._current = k
                self._drop_passed(k)
            if self.known(t):
                return
            if not now:
                missed = self._missed.get(k)
                if missed is not None and time.monotonic() - missed < self.MISS_AGAIN:
                    return               # searched in full not long ago and nothing found: not again yet
            if now:
                self._ahead_asked.discard(k)     # wanted to play: it no longer gives way
            if k in self.busy:
                f, urgent = self._jobs.get(k) or (None, True)
                if not now or urgent or not f.cancel():
                    return                   # running already, or already first in line
            self.busy.add(k)
            self._jobs[k] = ((self._now if now else self._pool).submit(in_lane, not now, self._run, k, dict(t), now),
                             now)
            if ahead and not now:
                self._ahead_asked.add(k)

    def set_ahead(self, ts: list) -> None:
        """The songs coming up now. Look-aheads for any other song give way: one not started yet is
        dropped, one running stops at its next step and its searches end (_passed). Ten quick skips
        left look-aheads for every song skipped past searching on for half a minute, 2026-12-08."""
        keys = {self.key(t) for t in ts}
        with self._lock:
            self._ahead = keys
            for k2 in list(self._ahead_asked - keys):
                f, urgent = self._jobs.get(k2) or (None, True)
                if f is not None and not urgent and f.cancel():
                    self._jobs.pop(k2, None)
                    self.busy.discard(k2)
                    self._ahead_asked.discard(k2)

    def _drop_passed(self, k: str) -> None:
        """Songs asked to play now and skipped past before their turn: dropped, so the song
        landed on is not queued behind them (13 quick skips once kept it 45s). Under _lock."""
        for k2, (f, urgent) in list(self._jobs.items()):
            if urgent and k2 != k and f.cancel():
                self._jobs.pop(k2, None)
                self.busy.discard(k2)

    def _passed(self, k: str, urgent: bool) -> bool:
        """An ask to play now whose song has since been skipped past, or a look-ahead whose song is
        no longer coming up (set_ahead): it stops at its next step."""
        if urgent:
            return self._current != k
        return k in self._ahead_asked and k not in self._ahead and k != self._current

    def _run(self, k: str, t: dict, urgent: bool = False) -> None:
        info = None
        t0 = time.monotonic()
        steps: dict = {}
        try:
            info = self._resolve(k, t, urgent, steps)
        except _Passed:
            info = None
        except Exception as e:                               # noqa: BLE001
            info = {"error": str(e)[:200]}
        with self._lock:
            self.busy.discard(k)
            self._jobs.pop(k, None)
            self._ahead_asked.discard(k)
            if info and info.get("missing"):
                self._missed[k] = time.monotonic()
            elif info and info.get("url"):
                self._missed.pop(k, None)
        if self.log is not None:
            try:
                self.log("resolve", key=k[:60], now=urgent, took=round(time.monotonic() - t0, 2),
                         ok=bool(info and info.get("url")), **steps)
            except Exception:                                # noqa: BLE001
                pass
        if info is None:
            return                           # skipped past: nobody is waiting for it
        if info and info.get("url"):
            info["whole"] = True             # _audio_info checked it past 1 MB (links kept before 2026-12-16 were not)
            self.live[k] = info
            with self._lock:
                try:
                    now = time.time()
                    # a plugin's links stay in memory: they may carry its account's token
                    keep = {k2: v for k2, v in self.live.items()
                            if v.get("expires", 0) - now > 600 and not v.get("source")}
                    self.urls.write_text(json.dumps(keep), encoding="utf-8")
                except OSError:
                    pass
        self.ready.emit(k, info)

    @staticmethod
    def _apple_meta(t: dict) -> dict:
        # the catalogue's own name: a queue item carries the last card merged in, and a wrong
        # card ("(feat. Ernia)" on the LOOM solo) was asked for again by its own title
        return {"title": t.get("src_title") or t.get("title", ""), "artist": t.get("src_artist") or t.get("artist", ""),
                "album": t.get("src_album") or ("" if t.get("src_title") else t.get("album", "")),
                "length": (t.get("ms") or 0) / 1000.0}

    @staticmethod
    def _apple(t: dict) -> dict:
        """Apple Music's own name, credits and album for every song Mild Lyrics streams:
        Spotify, Deezer and YouTube often credit only the main artist. Its length too,
        where the song came with none."""
        try:
            import lyric_sources as LS
            card = LS.apple_card(Resolver._apple_meta(t))
        except Exception:                                    # noqa: BLE001
            return {}
        if not card.get("sure") or not card.get("title"):
            return {}
        album = card.get("album") or t.get("album", "")
        if re.search(r"\s-\s(single|ep)$", album, re.I):
            album = album[:album.rfind(" - ")]           # "LV Sandals - Single": the single's own name
        out = {"title": recase(card["title"], t.get("title", "")),
               "artist": card.get("artist") or t.get("artist", ""),
               "album": recase(album, t.get("album", "")), "art": card.get("art") or "",
               "ms": t.get("ms") or int((card.get("length") or 0) * 1000),
               "card_ms": int((card.get("length") or 0) * 1000)}
        out["src_title"] = t.get("src_title") or t.get("title", "")      # what lookups ask by first
        out["src_artist"] = t.get("src_artist") or t.get("artist", "")
        out["src_album"] = t.get("src_album") or t.get("album", "")
        out["gv"] = 2              # asked under the guest rules, by the catalogue's name: see _stray_guest
        names = card.get("artists") or []
        if names:
            bare = lambda n: re.sub(r"^the ", "", norm(n))        # Deezer's "The Black Eyed Peas"
            had = {bare(a.get("name", "")): a.get("uri", "") for a in t.get("artists") or [] if isinstance(a, dict)}
            out["artist"] = ", ".join(names)
            out["artists"] = [{"name": n, "uri": had.get(bare(n), "")} for n in names]
        return out

    @staticmethod
    def _named(meta: dict) -> bool:
        """Whether a kept Apple name is still the song asked for (2026-10-24: "Lost" was kept as LOST IN THE ECHO)."""
        if not meta.get("src_title"):
            return True
        # and still names the guest asked for: "Levitating (feat. DaBaby)" was kept as the solo's card
        return LS._same_song(meta.get("title", ""), meta["src_title"]) \
            and not (LS._featured(meta["src_title"]) and not LS._guests(meta.get("title", ""), meta.get("artist", "")))

    META_V = 2                              # Apple's name kept in streams.json: bump to ask again

    @staticmethod
    def _stray_guest(meta: dict) -> bool:
        """Whether a card kept from before the guest rules credits a guest the song asked lacks:
        its upload and Spotify id are that cut's too (the solo Take Me to the Beach played Ernia's)."""
        return bool(meta.get("src_title")) and meta.get("gv", 0) < 2 and LS._guest_halves(
            meta.get("title", ""), meta.get("artist", ""), meta["src_title"], meta.get("src_artist", ""))[0]

    def _resolve(self, k: str, t: dict, urgent: bool = False, steps: dict | None = None) -> dict:
        steps = {} if steps is None else steps
        t0 = time.monotonic()

        def step(name: str, check: bool = True) -> None:
            steps[name] = round(time.monotonic() - t0, 2)    # seconds from the start, as each step ends
            if check and self._passed(k, urgent):
                steps["passed"] = True
                raise _Passed
        kept = self.ids.get(k) or {}
        if self._stray_guest(kept.get("meta") or {}):
            fresh = self._apple(t)           # asked once more: most such cards are Apple naming a real guest
            with self._lock:
                was = kept["meta"]
                if fresh and not kept.get("hand") and LS._guests(fresh.get("title", ""), fresh.get("artist", "")) \
                        != LS._guests(was.get("title", ""), was.get("artist", "")):
                    self.ids.pop(k, None)    # picked for another cut: upload and ids resolved again
                    kept = {}
                elif fresh:
                    kept = self.ids[k] = dict(kept, meta=fresh, meta_v=self.META_V)
        # Known by name only, or by a play-log row: its length is whatever upload played last time,
        # and searching by it drifts (High Hopes 190.9s -> 210.7 -> 243: a slowed copy, 2026-10-31).
        by_name = bool(t.get("heard")) or not (t.get("spotify") or t.get("isrc") or t.get("yt") or t.get("uri"))
        meta = kept["meta"] if kept.get("meta_v") == self.META_V and self._named(kept["meta"]) \
            and not (by_name and "card_ms" not in kept["meta"]) else self._apple(t)
        step("apple")
        # the single's cover, asked once per song beside the upload search (MusicBrainz is 1/s)
        single_f = self._sp.submit(single_art, meta.get("title") or t.get("title", ""),
                                   meta.get("artist") or t.get("artist", "")) \
            if meta and meta.get("single_v") != SINGLE_V else None
        if single_f is not None and "single" in meta:
            # picked under older rules (Believer's v3 answer was the feat. Lil Wayne cover): not shown meanwhile
            meta = {x: v for x, v in meta.items() if x not in ("single", "single_v")}
        if single_f is None and meta.get("single"):
            self._warm(meta["single"])           # kept from before: on disk already, or fetched now
        if meta.get("title"):
            meta = dict(meta, title=drop_credited_feat(meta["title"], meta.get("artist") or t.get("artist", "")))
        if meta:
            t = dict(t, **{x: v for x, v in meta.items()
                           if v and (x != "art" or not t.get("art") or youtube_art(t.get("art", "")))})
        title, artist = t.get("title", ""), t.get("artist", "")
        want_len = ((meta.get("card_ms") if by_name else 0) or t.get("ms") or 0) / 1000.0
        # Apple's length too, where it differs: a length heard from an earlier upload reaches the
        # queue by more ways than `heard` marks (ZEZE at 219.9s found nothing, 2026-11-01)
        alt_len = (meta.get("card_ms") or 0) / 1000.0
        alt_len = alt_len if want_len and alt_len and abs(alt_len - want_len) > DURATION_SLACK else 0.0
        sp = self.look_spotify(t, k, now=urgent)   # the whole chain can take 20s: it goes on after the song starts
        plug, slow = self._from_plugins(k, t, want_len, urgent)
        if slow:
            steps["plugins_slow"] = ",".join(slow)     # no answer in time: asked again next time
        if plug is not None or slow:
            step("plugins")
        saved = dict(self.ids.get(k) or {})
        if t.get("yt"):
            saved["yt"] = t["yt"]            # a YouTube result: that upload, as picked
        tried = [saved["yt"]] if saved.get("yt") else []
        url = length = exp = None
        if plug:
            url, length, exp = plug["url"], plug["len"], plug["expires"]
        if saved.get("yt") and not t.get("yt") and (saved.get("v", 0) < PICK_V or saved.get("hand")):
            tried = []                       # picked before the release search existed, or by hand: pick again
        if tried and alt_len and not t.get("yt"):
            tried = []                       # the asked length and Apple's disagree: the release decides
        if tried and self._other_pressing(t, saved):
            tried = []                       # picked by name: the ISRC's own release may be another
        spare = saved.get("yt") if saved.get("spare") and not t.get("yt") else ""
        if spare:
            tried = []                       # a stand-in for a release that would not play: it goes first again
        # A same-named twin with another guest (YouTube Music credits JID on both Enemy cuts): a row's
        # upload moves only toward a guest it names; a kept pick is checked once, ahead of its turn.
        tw = saved.get("twin") or {}
        if tried and not t.get("video") and not plug:     # (a pasted link plays as pasted)
            if tw.get("of") == tried[0] and tw.get("v") == TWIN_V:
                tried = [tw.get("to") or tried[0]]
            elif t.get("yt") or not urgent:
                to = twin_cut(title, artist, want_len, tried[0], toward_only=bool(t.get("yt")))
                saved["twin"], tried = {"of": tried[0], "to": to, "v": TWIN_V}, [to]
            if t.get("yt") and tried[0] != t["yt"]:
                t = dict(t, yt=tried[0])
        def uploads():
            yield from tried                 # the upload picked before: no search unless it fails
            gone = lambda: self._passed(k, urgent)     # skipped past: its searches end (local_align.find)
            found = _candidates(title, artist, want_len, t.get("album", ""), bool(t.get("clean")), also=alt_len,
                                isrc=str(t.get("isrc") or "") if t.get("pressing") else "", stop=gone, urgent=urgent)
            step("search")
            seen = {_vid(c) for c in tried}
            for c in [_vid(c) for c in found if _vid(c) not in seen][:5]:
                seen.add(c)
                yield c
            # The release would not play (an old yt-dlp failed YouTube's player check: Just Like
            # Fire, 2026-11-28): any other copy, kept as a spare
            wide_on[0] = True
            if spare and spare not in seen:
                seen.add(spare)
                yield spare
            yield from [_vid(c) for c in _candidates(title, artist, want_len, also=alt_len, wide=True,
                                                     stop=lambda: self._passed(k, urgent), urgent=urgent)
                        if _vid(c) not in seen][:5]
        wide_on = [False]
        blocked = False
        tries = 0
        for vid in (() if plug else uploads()):
            if tries:
                step(f"try{tries}")
            tries += 1
            try:
                url, length, exp = _audio(vid)
            except YouTubeBlocked:
                blocked = True               # the rest would only be asked the same, and keep the flag up
                break
            except Exception:                                # noqa: BLE001
                continue
            if not want_len or abs(length - want_len) <= DURATION_SLACK or vid == t.get("yt") \
                    or (alt_len and abs(length - alt_len) <= DURATION_SLACK):
                saved["yt"], saved["v"], saved["hand"] = vid, PICK_V, vid == t.get("yt")
                saved["spare"] = wide_on[0]
                if (saved.get("twin") or {}).get("to") != vid:
                    saved["twin"] = {"of": vid, "to": vid, "v": TWIN_V}   # found by search: twin_cut ran there
                break
            url = None
        step("audio", check=False)           # a link already found is kept, skipped past or not
        if sp is not None and url and not self._passed(k, urgent):
            try:
                sp.result(timeout=self.SP_GRACE)             # a quick find starts the song with its id
            except Exception:                                # noqa: BLE001
                pass
            steps["spotify"] = round(time.monotonic() - t0, 2)
        if single_f is not None:
            try:                             # a song played now does not wait: it shows on the next play
                got_s = single_f.result(timeout=0 if urgent else self.SP_GRACE)
            except Exception:                                # noqa: BLE001
                got_s = None
            if got_s is not None:
                meta = dict(meta, single=got_s, single_v=SINGLE_V)
                self._warm(got_s)
            else:
                single_f.add_done_callback(lambda f, k=k: self._single_late(k, f))
        with self._lock:
            mine = self.ids.setdefault(k, {})
            if saved.get("yt"):
                mine["yt"], mine["v"] = saved["yt"], saved.get("v", 0)
                mine["hand"] = bool(saved.get("hand"))
                mine["spare"] = bool(saved.get("spare"))
                if saved.get("twin"):
                    mine["twin"] = saved["twin"]
                if url and not plug and t.get("isrc") and t.get("pressing"):
                    mine["isrc"] = str(t["isrc"])      # picked with it in hand: not picked again for it
            if url and meta:                 # {} may be Apple unreachable: asked again next time
                late = mine.get("meta") or {}
                if late.get("single_v") == SINGLE_V and meta.get("single_v") != SINGLE_V:
                    meta = dict(meta, single=late.get("single", ""), single_v=SINGLE_V)   # _single_late came first
                mine["meta"], mine["meta_v"] = meta, self.META_V
            spot = self.spotify_of(t)        # (key keeps the catalogue's name: the same k)
        self._save()
        if blocked:
            mins = max(1, round(yt_blocked() / 60))
            return {"error": f"YouTube is asking to confirm this is not a bot; trying again in {mins} min",
                    "blocked": True, "spotify": spot, "meta": meta}
        if not url:
            return {"error": "no copy of this song with the right length was found", "spotify": spot,
                    "meta": meta, "missing": True}
        if plug:
            return {"url": url, "expires": exp, "len": length, "yt": "", "spotify": spot, "meta": meta,
                    "source": plug["source"]}
        return {"url": url, "expires": exp, "len": length, "yt": saved.get("yt", ""), "spotify": spot,
                "meta": meta}

    def _from_plugins(self, k: str, t: dict, want_len: float, urgent: bool) -> tuple[dict | None, tuple]:
        """(a running plugin's audio for the song (plugins.audio_answer's dict), or None: none is
        on, none had it, or the song was picked by hand; the sources that timed out). A song
        every plugin said it had no audio for is not asked about again this run, until the
        plugins that are on change; one a plugin timed out on is asked again next time."""
        if not self._plugins_may(k, t):
            return None, ()
        PL = sys.modules.get("plugins")
        asked = self.plugin_sources()
        track = {"title": t.get("title", ""), "artist": t.get("artist", ""), "album": t.get("album", ""),
                 "length": want_len, "isrc": str(t.get("isrc") or ""), "spotify": t.get("spotify", ""),
                 "uri": t.get("uri", ""), "now": urgent}
        try:
            got, slow = PL.find_audio(track, self.PLUGIN_WAIT[0 if urgent else 1], lambda: self._passed(k, urgent))
        except Exception:                                    # noqa: BLE001
            got, slow = None, ()
        if self._passed(k, urgent):
            raise _Passed
        with self._lock:
            if got:
                self._plug_no.pop(k, None)
            else:
                # only the ones that said no: a slow one leaves the set short, so it is asked again
                self._plug_no[k] = tuple(s for s in asked if s not in slow)
        return got, tuple(slow)

    def single_due(self, t: dict) -> None:
        """A kept song's single cover asked again when older rules picked it (no resolve runs for it)."""
        k = self.key(t)
        m = (self.ids.get(k) or {}).get("meta") or {}
        if not m or m.get("single_v") == SINGLE_V or k in self._single_asked:
            return
        self._single_asked.add(k)
        f = self._sp.submit(single_art, m.get("title") or t.get("title", ""), m.get("artist") or t.get("artist", ""))
        f.add_done_callback(lambda f, k=k: self._single_late(k, f))

    def _single_late(self, k: str, f) -> None:
        """A single's cover that came after the song started: kept for its next play."""
        try:
            got = f.result()
        except Exception:                                    # noqa: BLE001
            return
        if got is None:
            return
        with self._lock:
            m = (self.ids.get(k) or {}).get("meta")
            if m is None or m.get("single_v") == SINGLE_V:
                return
            m["single"], m["single_v"] = got, SINGLE_V
        self._save()
        self._warm(got)

    def _warm(self, url: str) -> None:
        """A single cover downloaded before it is shown: the Cover Art Archive answers in ~2s."""
        if url and self.warm is not None:
            self._sp.submit(self.warm, url)

    def _save(self) -> None:
        try:
            self.keep.parent.mkdir(parents=True, exist_ok=True)
            self.keep.write_text(json.dumps(self.ids), encoding="utf-8")
        except OSError:
            pass

    def close(self) -> None:
        for pool in (self._pool, self._now, self._sp):
            pool.shutdown(wait=False, cancel_futures=True)
