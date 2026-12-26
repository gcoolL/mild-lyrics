"""Artists' pictures, from Apple and Deezer, and links to their pages."""

from __future__ import annotations

import functools
import html
import json
import pathlib
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from PyQt6.QtCore import pyqtSignal, QObject

import lyric_sources as LS
from system import chores as CH
from .deezer import _dz_artist, _song_title_key, best_artist, spelt_like
from .musicbrainz import artist_links
from .web import _get, DZ, in_lane, keep_text, norm, Pool


SEARCH_REST = 60.0       # s Apple's search is left alone after "too many requests": the lyrics ask it too
_search_rest = [0.0]     # until then (monotonic)


def apple_ask(path: str, stale: str = "") -> dict:
    """Apple Music's catalogue asked for `path`; raises where it cannot be. Not through LS._amp,
    so a miss here is not blamed on Apple's lyrics. `stale`: a key it refused, not used again."""
    search = path.startswith("/search")

    if search and time.monotonic() < _search_rest[0]:
        raise OSError("Apple Music's search asked to be left alone")

    tok = LS._apple_token(stale=stale)

    if not tok:
        raise OSError("no Apple Music key")

    req = urllib.request.Request(LS.APPLE_AMP + path, headers={
        "Authorization": "Bearer " + tok, "Origin": "https://music.apple.com",
        "Referer": "https://music.apple.com/", "User-Agent": LS.APPLE_UA})

    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 429 and search:
            _search_rest[0] = time.monotonic() + SEARCH_REST

        if e.code not in (401, 403) or stale:
            raise

    return apple_ask(path, stale=tok)


@functools.lru_cache(maxsize=64)
def _apple_artists(name: str) -> list[dict]:
    """Apple's artists for a name, the best known first (kept: an artist's page needs them for three things)."""
    got = apple_ask(f"/search?types=artists&limit=25&term={urllib.parse.quote(name)}")

    return ((got.get("results") or {}).get("artists") or {}).get("data") or []


def apple_face(name: str) -> dict:
    """An artist's picture on Apple Music by name, {} when it has no one called that."""
    for a in _apple_artists(name):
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


def apple_artist_look(name: str, aid: str = "") -> dict:
    """What Apple Music's page for the artist shows beyond the catalogue: their name as a
    wordmark the artist's team set (editorialArtwork's musicContentColorLogoTrimmed, as a
    transparent PNG) and Apple's bio of them: {"logo": url, "bio": text}, either missing when
    Apple has none, {} when it has no one called that. Raises when Apple cannot be asked. `aid`: which
    of that name, where it is known (namesakes)."""
    a = {"id": aid} if aid else spelt_like(
        _apple_artists(name), name, lambda a: (a.get("attributes") or {}).get("name", ""))

    if a is None:
        return {}

    got = apple_ask(f"/artists/{a['id']}?extend=artistBio,editorialArtwork")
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
    a = spelt_like(_apple_artists(name), name, lambda a: (a.get("attributes") or {}).get("name", ""))

    if a is None:
        return ()

    got = apple_ask(f"/artists/{a['id']}/view/top-songs?limit=30")

    return tuple(_song_title_key((s.get("attributes") or {}).get("name", "")) for s in got.get("data") or [])


def dz_face(name: str) -> dict:
    """An artist's picture and Deezer page by name, {} when Deezer has no one called that."""
    got = _get(f"{DZ}/search/artist?q={urllib.parse.quote(name)}&limit=5")
    a = best_artist([_dz_artist(a) for a in got.get("data") or [] if a.get("id")], name)

    return {k: v for k, v in a.items() if k in ("uri", "art")} if a else {}


class Faces(QObject):
    """Artist pictures for names known only from the play log, kept on disk: Apple Music's, else
    Deezer's. A full search per name, on the pages' one reader thread, brought them one by one."""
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
        self._pool = Pool(4)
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
            for look in (youtube.label_face, apple_face, dz_face):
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

            keep_text(self.path, CH.json_text(self.known))

        self.done.emit()


class Portraits(QObject):
    """Apple Music's pictures of Deezer's artists, each known by songs of theirs and kept on disk. Deezer's may be
    of another artist of that name (Jades), the cover of an album, or none."""
    done = pyqtSignal()
    KEEP = 30 * 86400              # s: then asked again
    FAIL_WAIT = 60.0               # s after a failed ask, Deezer's picture is shown
    MOST = 12                      # artists asked for at once

    def __init__(self, path: pathlib.Path) -> None:
        super().__init__()

        self.path = path
        self.rev = 0               # grows with every answer, for what is made from them

        try:
            self.known: dict[str, dict] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.known = {}

        self._asked: set[str] = set()
        self._failed: dict[str, float] = {}
        self._pool = Pool(1)

    def art(self, uri: str) -> str | None:
        """Their picture, "" where Apple has none or was not asked, None while it is."""
        return (self.known.get(uri) or {}).get("art", "") if uri not in self._asked else None

    def ask(self, songs: dict[str, list[str]]) -> None:
        """The artists of `songs`, their uri -> Apple's ids of songs of theirs (apple_search.sung_by)."""
        now = time.time()
        new = {u: ids for u, ids in songs.items() if u not in self._asked and ids
               and now - (self.known.get(u) or {}).get("t", 0) > self.KEEP
               and time.monotonic() - self._failed.get(u, -1e9) > self.FAIL_WAIT}

        if new:
            new = dict(list(new.items())[:self.MOST])

            self._asked.update(new)
            self._pool.submit(self._look, new)

    def put(self, uri: str, art: str) -> None:
        """One known otherwise (namesakes)."""
        if art and self.art(uri) != art:
            self._keep({uri: art})

    def _look(self, songs: dict[str, list[str]]) -> None:
        try:
            self._keep(apple_portraits(songs))
        except (OSError, ValueError, LookupError):
            self._failed.update(dict.fromkeys(songs, time.monotonic()))
        finally:
            self._asked.difference_update(songs)
            self.rev += 1
            self.done.emit()

    def _keep(self, arts: dict[str, str]) -> None:
        self.known = {**self.known, **{u: {"art": a, "t": time.time()} for u, a in arts.items()}}

        self.rev += 1

        keep_text(self.path, CH.json_text(self.known))


def apple_portraits(songs: dict[str, list[str]]) -> dict[str, str]:
    """For each artist the picture of who sings most of these songs of theirs, "" where Apple has none."""
    ids = ",".join(dict.fromkeys(i for of in songs.values() for i in of))
    got = apple_ask(f"/songs?ids={ids}&include=artists&fields[songs]=artists&fields[artists]=artwork").get("data") or []
    by = {s["id"]: ((s.get("relationships") or {}).get("artists") or {}).get("data") or [] for s in got}
    out = {}

    for uri, of in songs.items():
        leads = [by[i][0] for i in of if by.get(i)]
        who = max((a["id"] for a in leads), key=[a["id"] for a in leads].count, default="")
        art = next(((a.get("attributes") or {}).get("artwork") for a in leads if a["id"] == who), None)
        out[uri] = LS.apple_art(art, 1000) if art else ""

    return out


LINK_HOPS = 6        # members whose other bands are read (a request a second each)
LINK_FANS = 100      # a Deezer namesake with fewer fans is taken for someone else
LINK_MOST = 8        # connected artists kept per artist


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
        self._pool = Pool(1)                # MusicBrainz takes one a second anyway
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

            keep_text(self.path, CH.json_text(self.known))

        self.done.emit()


# Imported last: what is in there builds on this file.
from . import youtube  # noqa: E402
