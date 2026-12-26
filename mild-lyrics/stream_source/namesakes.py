"""Whose releases are whose where Deezer keeps artists of one name on one page ("Jades": four of them), as Apple
Music tells them apart. Notes: docs/notes/mild-lyrics/stream_source.md, 2026-12-24."""

from __future__ import annotations

from collections import Counter
import concurrent.futures as CF
import datetime
import re
import urllib.parse

import lyric_sources as LS
from .artist_looks import _apple_artists, apple_ask
from .deezer import _id, _song_title_key
from .web import _get, _laned, DZ, Pool

WAIT = 4.0            # s a page's releases wait for Apple, then they are shown as Deezer has them
SAME_RELEASE = 45     # days between the two shops' dates for one release
CODES = 25            # releases of an unsure owner looked up by a recording's code, the newest
MIXED = 0.25          # of the page's releases others': one Apple does not know is taken for another's too
MOST = 20             # namesakes looked at
SHOWN = 30            # releases on an artist's page, as many as dz_artist gives
ITUNES = "https://itunes.apple.com/search?media=music&entity=musicArtist&limit=25&country=US&term="
KIND = re.compile(r"\s*(?:-\s*single|(?:-\s*)?\bEP)$", re.I)

_sorters = Pool(2)


def own_releases(page: dict, heard=()) -> dict:
    """What on a Deezer artist's `page` is someone else's: {"others": [album uris], "apple": their Apple id, "art":
    their picture, where Deezer's may be another's}; {} where nothing is. `heard`: titles by them played here,
    which say who of that name is meant, else their top songs do. Raises where Apple cannot be asked in time."""
    return _sorters.submit(_laned(_own_releases), page, heard).result(timeout=WAIT)


def theirs_only(page: dict, said: dict) -> dict:
    """The page without what `said` (own_releases) calls someone else's."""
    others = set(said["others"])
    out = dict(page, albums=[a for a in page.get("all_albums") or page["albums"] if a["uri"] not in others][:SHOWN],
               tracks=[t for t in page.get("tracks") or [] if t.get("album_uri") not in others], apple=said["apple"])

    return dict(out, art=said["art"], header=said["art"]) if said.get("art") else out


def _own_releases(page: dict, heard) -> dict:
    same = _namesakes(page.get("name", ""))
    albums = page.get("all_albums") or page.get("albums") or []

    if len(same) < 2 or not albums:
        return {}

    got = apple_ask(f"/artists?ids={','.join(same[:MOST])}&include=albums&limit[albums]=100"
                    "&fields[artists]=name,artwork,albums&fields[albums]=name,releaseDate").get("data") or []
    lists = {a["id"]: [(_key(r["attributes"]["name"]), _day(r["attributes"].get("releaseDate")))
                       for r in (((a.get("relationships") or {}).get("albums") or {}).get("data") or [])
                       if r.get("attributes")] for a in got}
    who = _meant(lists, page, heard)

    if not who:
        return {}

    owners = {a["uri"]: _owners(lists, a) for a in albums}
    others = [u for u, by in owners.items() if by and who not in by]

    if not others:
        return {}

    known = {n for n, _d in lists[who]}
    unsure = [a for a in albums if not owners[a["uri"]] and _key(a["name"]) not in known]
    mixed = len(others) >= MIXED * len(albums)

    for a, by in zip(unsure, _by_code(unsure[:CODES])):
        if by and who not in by or not by and mixed:
            others.append(a["uri"])

    art = next(((a.get("attributes") or {}).get("artwork") for a in got if a["id"] == who), None)

    return {"others": others, "apple": who, "art": LS.apple_art(art, 1000) if mixed and art and art.get("url") else ""}


def _namesakes(name: str) -> list[str]:
    """Apple's ids of the artists called just that, the best known first; from iTunes where its search refuses."""
    try:
        rows = [(a["id"], (a.get("attributes") or {}).get("name", "")) for a in _apple_artists(name)]
    except (OSError, ValueError):
        rows = [(str(a.get("artistId")), a.get("artistName", ""))
                for a in _get(ITUNES + urllib.parse.quote(name)).get("results") or []]

    return [i for i, n in rows if n.casefold() == name.casefold()]


def _key(title: str) -> str:
    return _song_title_key(KIND.sub("", title))


def _day(s: str | None) -> datetime.date | None:
    try:
        return datetime.date.fromisoformat(((s or "") + "-01-01")[:10])
    except ValueError:
        return None


def _owners(lists: dict, album: dict) -> set[str]:
    """The artists with a release of that title at about that time."""
    key, day = _key(album.get("name", "")), _day(album.get("date"))

    return {i for i, rows in lists.items() for n, d in rows
            if n == key and d and day and abs((d - day).days) <= SAME_RELEASE}


def _meant(lists: dict, page: dict, heard) -> str:
    """Whose page it is: with most of the titles heard, else of the top songs, among their releases."""
    for titles in (heard, [t.get("album") or t.get("name", "") for t in page.get("tracks") or []]):
        votes: Counter = Counter()

        for key in dict.fromkeys(_key(t) for t in titles):
            votes.update(i for i, rows in lists.items() if any(n == key for n, _d in rows))

        if votes:
            return votes.most_common(1)[0][0]

    return ""


def _by_code(albums: list) -> list[set]:
    """Apple's artists of each release, by the code of its first recording; empty where Apple has it not."""
    get = _laned(_get)

    def code(a: dict) -> str:
        try:
            rows = get(f"{DZ}/album/{_id(a['uri'])}/tracks?limit=1").get("data") or []
        except (OSError, ValueError):
            return ""

        return rows[0].get("isrc") or "" if rows else ""

    if not albums:
        return []

    with CF.ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(code, albums))

    by: dict[str, set] = {}
    want = ",".join(dict.fromkeys(c for c in codes if c))

    for s in (apple_ask(f"/songs?filter[isrc]={want}&include=artists&fields[songs]=isrc,artists&fields[artists]=name")
              .get("data") or []) if want else []:
        rows = ((s.get("relationships") or {}).get("artists") or {}).get("data") or []

        by.setdefault((s.get("attributes") or {}).get("isrc", ""), set()).update(a["id"] for a in rows)

    return [by.get(c, set()) if c else set() for c in codes]
