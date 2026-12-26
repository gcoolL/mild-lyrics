"""Deezer's albums, artists, charts, genres and radios, and how loud a song is."""

from __future__ import annotations

import concurrent.futures as CF
import csv
import io
import json
import pathlib
import re
import threading
import time
import urllib.parse

from PyQt6.QtCore import pyqtSignal, QObject

from music import autoplay as AP, genres as GENRES, home_data as HD
from system import chores as CH
from .deezer import (
    _dz_album, _dz_artist, _dz_track, _id, _song_title_key, as_credited, dz_query, dz_search,
)
from .web import _get, _laned, DURATION_SLACK, DZ, in_lane, keep_text, norm, Pool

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

    tracks = [{k: v for k, v in t.items() if k not in ("_fused", "_n")} for t in AP.fuse(lists)][:GENRE_SONGS]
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
    """An album's page: its own fields, its label, genre and date, and every song in disc order."""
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
    """An artist's page: their ten most played songs, albums and related artists (four asks)."""
    i = _id(uri)
    get = _laned(_get)

    with CF.ThreadPoolExecutor(4) as ex:
        fa, ft = ex.submit(get, f"{DZ}/artist/{i}"), ex.submit(get, f"{DZ}/artist/{i}/top?limit=10")
        fb = ex.submit(get, f"{DZ}/artist/{i}/albums?limit=100")
        fr = ex.submit(get, f"{DZ}/artist/{i}/related?limit=12")
        a = fa.result()
        out = _dz_artist(a)
        albums = [_dz_album(x, a) for x in (fb.result().get("data") or []) if x.get("id")]

        # (all of them for namesakes.theirs_only, which fills the page up from what is left)
        out.update(header=out["art"], listeners=int(a.get("nb_fan") or 0), saved=False,
                   tracks=[x for x in (_dz_track(t) for t in (ft.result().get("data") or [])) if x],
                   albums=albums[:namesakes.SHOWN], all_albums=albums,
                   related=[_dz_artist(x) for x in (fr.result().get("data") or []) if x.get("id")])

        out["name"] = as_credited([out], out["tracks"])[0]["name"]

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
    want, named = norm(title), {w.lower() for w in youtube_music.OTHER_CUT.findall(title)}

    for t in (_dz_track(x) for x in got.get("data") or []):
        if not t or who not in norm(t["sub"]) or {w.lower() for w in youtube_music.OTHER_CUT.findall(t["name"])} - named:
            continue                    # a remix or live cut the chart did not name is another song

        if norm(t["name"]) == want or norm(youtube_music.TAG_TAIL.sub("", t["name"])) == want:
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
    """A playlist's page; "country", "viral" and "chart" are the charts kept under a playlist's address."""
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


def dz_albums(q: str) -> dict:
    """Deezer's album search alone: "Rocket League" gives Rocket League: Sideswipe (Original Soundtrack),
    Rocket League x Monstercat - Legacy, Vol. 7, Radical Summer, and singles called that."""
    got = _get(f"{DZ}/search/album?q={urllib.parse.quote(q)}&limit=25")

    return {"uri": "deezer:albums:" + q, "albums": [_dz_album(a) for a in (got.get("data") or []) if a.get("id")]}


def dz_top(uri: str) -> dict:
    """An artist's top songs alone: one ask, where the artist page is four."""
    got = _get(f"{DZ}/artist/{_id(uri)}/top?limit=10")

    return {"uri": uri, "tracks": [x for x in (_dz_track(t) for t in (got.get("data") or [])) if x]}


def dz_songs(uri: str) -> dict:
    """An artist's songs, most played first, a hundred at most: one ask."""
    got = _get(f"{DZ}/artist/{_id(uri)}/top?limit=100")

    return {"uri": uri, "tracks": [x for x in (_dz_track(t) for t in (got.get("data") or [])) if x]}


def dz_related(uri: str) -> dict:
    """The artists Deezer relates to this one: one ask."""
    got = _get(f"{DZ}/artist/{_id(uri)}/related?limit=12")

    return {"uri": uri, "related": [_dz_artist(x) for x in (got.get("data") or []) if x.get("id")]}


def dz_feed() -> list:
    """The home page's shelf without Spotify: Deezer's popular playlists."""
    got = _get(f"{DZ}/chart/0/playlists?limit=8")
    items = [{"uri": f"deezer:playlist:{p['id']}", "kind": "playlist", "name": p.get("title", ""),
              "sub": f"By {(p.get('user') or {}).get('name') or 'Deezer'} · {p.get('nb_tracks', 0)} songs",
              "art": p.get("picture_xl") or "", "colour": ""} for p in (got.get("data") or []) if p.get("id")]

    return [{"title": "Popular playlists", "picks": True, "items": items}] if items else []


class Deezer(HD.Spot):
    """The same keys and shapes as Spot, answered from Deezer. Reads only."""
    PAGE_READER = True
    clean = staticmethod(lambda title, channel: (title, channel))      # the window's video-title cleaner (Home sets it)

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
        fn = spotify_ids.sp_album if uri.startswith("spotify:") else dz_album

        self.want("album:" + uri, lambda: fn(uri), keep=1800, first=first)

    def artist(self, uri: str, first: bool = True):
        self.want("artist:" + uri, lambda: dz_artist(uri), keep=1800, first=first)

    def own(self, uri: str, page: dict, heard, first: bool = True):
        """Which of the artist page's releases are a namesake's (namesakes.own_releases); `heard` -> titles played."""
        self.want("own:" + uri, lambda: namesakes.own_releases(page, heard()), keep=1800, first=first)

    def upcoming(self, name: str, aid: str = "", first: bool = False):
        self.want("upcoming:" + norm(name), lambda: coming_soon.upcoming_kept(name, aid), keep=6 * 3600, first=first)

    def chart_uri(self, which: str) -> str:
        """Without Spotify: Deezer's global and country charts, and Shazam's rising songs for Viral 50."""
        return {"Your country": "deezer:playlist:country", "Viral 50": "deezer:playlist:viral"}.get(
            which, "deezer:playlist:chart")

    def chart(self, which: str):
        self.playlist(self.chart_uri(which), keep=3600)

    def search(self, q: str):
        self.want_only("search:" + q, lambda: dz_search(q, self.clean), keep=600)

    def lookup(self, q: str, first: bool = False):
        self.want("search:" + q, lambda: dz_search(q, self.clean), keep=86400, first=first)

    def radio(self, uri: str):
        self.want("radio:" + uri, lambda: dz_radio(uri), keep=1800)

    def albums(self, q: str):
        """Albums named `q` alone (one ask, kept a day): a soundtrack's sister volumes for autoplay."""
        self.want("albums:" + q, lambda: dz_albums(q), keep=86400)

    def top(self, uri: str):
        self.want("top:" + uri, lambda: dz_top(uri), keep=1800)

    def songs(self, uri: str):
        self.want("songs:" + uri, lambda: dz_songs(uri), keep=6 * 3600)

    def related(self, uri: str):
        self.want("related:" + uri, lambda: dz_related(uri), keep=1800)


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
        self._pool = Pool(2)
        self._lock = threading.Lock()
        self.off = None                 # () -> bool: offline, nothing asked (offline_songs)

    @staticmethod
    def key(t: dict) -> str:
        return norm(t.get("title") or "") + "|" + norm((t.get("artist") or "").split(",")[0])

    def get(self, t: dict) -> float | None:
        """dB, or None while it is looked for or when Deezer has none."""
        k = self.key(t)
        got = self.known.get(k)

        if got is not None and (got.get("g") is not None or time.time() - got.get("t", 0) < self.MISS_KEEP):
            return got.get("g")

        if k not in self._asked and k != "|" and not (self.off is not None and self.off()):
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

            keep_text(self.path, CH.json_text(self.known))

        if g is not None:
            self.done.emit()


# Imported last: what is in there builds on this file.
from . import coming_soon, namesakes, spotify_ids, youtube_music  # noqa: E402
