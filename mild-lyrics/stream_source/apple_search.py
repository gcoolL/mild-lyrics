"""A typed search in Apple Music's order, with Deezer's songs, artists and albums in it.
Notes: docs/notes/mild-lyrics/stream_source.md, 2026-12-24."""

from __future__ import annotations

from collections import Counter, defaultdict
import concurrent.futures as CF
import difflib
import re
import time
import unicodedata
import urllib.parse

from .artist_looks import apple_ask
from .deezer import (
    _album_base, _dz_track, _id, _loose_key, _song_title_key, as_credited, best_artist, dz_kept,
)
from .lyric_search import lyric_key
from .web import _get, _lane, _laned, DURATION_SLACK, DZ, norm, Pool

APPLE_WAIT = 3.0          # s Deezer's answer waits for Apple's, once it is there itself
APPLE_REST = 60.0         # s it is not asked after it kept one waiting that long
FIRST_READ = 8            # of Apple's first songs, the ones Deezer's search lacks, or lacks guests of, are asked for
FIRST_ALBUMS = 4          # and of its first albums, the ones lacking
THEIR_SONGS = 3           # that many missing by one artist: that artist's top songs, one ask for them all
FIRST = 3                 # songs of an answer looked at to tell whether it is about what was typed
LINE_WORDS = 4            # words from which a search may be a line of a song
TYPO = 0.75               # how alike a typed name and an artist's are when one is a slip of the other
FIELDS = ("&fields[songs]=name,artistName,albumName,isrc,durationInMillis,contentRating,releaseDate"
          "&fields[artists]=name&fields[albums]=name,artistName,upc,releaseDate,contentRating")

ITUNES = "https://itunes.apple.com/search?media=music&entity=song&limit=50&country=US&term="
PAIR = re.compile(r"\s+(?:&|\+|x|and|with|feat\.?|ft\.?|featuring|vs\.?)\s+|,\s+", re.I)

_askers = Pool(2)
_itunes_rest = [0.0]      # iTunes is not asked until then (monotonic), having refused
_rest = [0.0]             # Apple is left alone until then (monotonic), having kept a search waiting


def ask_apple(q: str) -> CF.Future | None:
    """Apple Music's answer to a typed search, on its way (see answer_of); from iTunes' search, which has
    its own allowance, where Apple Music's refuses."""
    if time.monotonic() < _rest[0]:
        return None

    get = _laned(_get)

    def ask() -> dict | None:
        try:
            return _answer(apple_ask("/search?types=songs,artists,albums&with=topResults,lyrics&limit=25" + FIELDS
                                     + "&term=" + urllib.parse.quote(q)))
        except (OSError, ValueError):
            if time.monotonic() < _itunes_rest[0]:
                raise

        try:
            return _itunes_answer(q, get(ITUNES + urllib.parse.quote(q), timeout=APPLE_WAIT))
        except (OSError, ValueError):
            _itunes_rest[0] = time.monotonic() + APPLE_REST

            raise

    return _askers.submit(ask)


def answer_of(asked: CF.Future | None) -> dict | None:
    """{"songs", "artists", "albums", "top"}: Apple's rows, best first, each with its "id" and "type", a
    song found by its lyrics with that "line"; None when Apple could not be asked."""
    if asked is None:
        return None

    try:
        return asked.result(timeout=APPLE_WAIT)
    except Exception:                                        # noqa: BLE001  (Deezer's answer stands alone)
        if not asked.done():
            _rest[0] = time.monotonic() + APPLE_REST

        return None


def _answer(got: dict) -> dict:
    """Apple Music's own answer as answer_of gives it."""
    got = got.get("results") or {}

    def rows(kind: str) -> list[dict]:
        return [dict(r.get("attributes") or {}, id=r.get("id"), type=r.get("type"), line=_line_of(r))
                for r in (got.get(kind) or {}).get("data") or []]

    return {"songs": _uncut(rows("songs")), "artists": rows("artists"), "albums": _uncut(rows("albums")),
            "top": rows("topResults")}


def _itunes_answer(q: str, got: dict) -> dict:
    """iTunes' songs in the same shape. It names no best result: the artist called just what was typed, unless
    the first song is too. Its albums are those of that artist's songs, else the first song's. No lyric lines,
    though it finds songs by them."""
    rows = [t for t in got.get("results") or [] if t.get("trackName") and t.get("artistName")]
    songs = [dict(id=f"itunes:{t.get('trackId')}", type="songs", name=t["trackName"], artistName=t["artistName"],
                  albumName=t.get("collectionName") or "", durationInMillis=t.get("trackTimeMillis") or 0,
                  contentRating={"cleaned": "clean"}.get(t.get("trackExplicitness"), ""),
                  releaseDate=(t.get("releaseDate") or "")[:10]) for t in rows]
    named = [dict(id=f"itunes:{t.get('artistId')}", type="artists", name=t["artistName"]) for t in rows
             if _said(q) == _said(t["artistName"])][:1]
    top = named if named and _said(q) != _said(songs[0]["name"]) else []
    by = (named or [{"name": songs[0]["artistName"]}])[0]["name"] if songs else ""
    sets = {t["collectionId"]: dict(id=f"itunes:{t['collectionId']}", type="albums", name=t["collectionName"],
                                    artistName=by) for t in rows
            if t["artistName"] == by and t.get("collectionId") and t.get("collectionName")
            and t.get("collectionArtistName") in (None, by)}

    return {"songs": _uncut(songs), "artists": named, "albums": list(sets.values()), "top": top}


def _line_of(row: dict) -> str:
    """The lyric line Apple found the words typed in, or "" for a song found by its name."""
    return next((s["text"] for s in (row.get("meta") or {}).get("snippets") or []
                 if s.get("kind") == "lyric" and s.get("text")), "")


def _uncut(rows: list) -> list:
    """The rows without a clean copy of one that is there uncensored too."""

    def key(r) -> tuple:
        return _song_title_key(r.get("name", "")), norm(r.get("artistName", ""))

    whole = {key(r) for r in rows if r.get("contentRating") != "clean"}

    return [r for r in rows if r.get("contentRating") != "clean" or key(r) not in whole]


# --------------------------------------------------------------- what was typed
def _said(s: str) -> list[str]:
    """The words of a name as typed: no case, accents or punctuation, brackets and guests kept."""
    s = unicodedata.normalize("NFKD", s or "").casefold()
    s = re.sub(r"['’‘ʼ`]", "", "".join(ch for ch in s if not unicodedata.combining(ch)))

    return re.findall(r"[^\W_]+", s)


def answers(q: str, *names: str, whole: bool = False) -> bool:
    """Whether every word typed is in one of `names`, begun at least, or with `whole` in full."""
    have = _said(" ".join(names))

    return all(any(h == w or (not whole and h.startswith(w)) for h in have) for w in _said(q))


def line_answers(q: str, r: dict) -> bool:
    """Whether what was typed is a line of the song: LINE_WORDS words at least, all in the line found, or
    all of that line among them ("is this the real life is this just fantasy" is two)."""
    typed, line = _said(q), _said(r.get("line") or "")

    return min(len(typed), len(line)) >= LINE_WORDS and (answers(q, r["line"]) or set(line) <= set(typed))


def sung_of(got: dict | None) -> dict:
    """The songs Apple found the words typed in, as apple_lyric_search's `sung`."""
    out: dict = {}

    for place, r in enumerate((got or {}).get("songs") or []):
        if r.get("line"):
            k, day = lyric_key(r.get("name", ""), r.get("artistName", "")), r.get("releaseDate") or "9999"

            if k not in out or day < out[k][0]:
                out[k] = (day, out[k][1] if k in out else place, r.get("name", ""), r.get("artistName", ""))

    return out


def _row_answers(q: str, r: dict, whole: bool = False) -> bool:
    """`answers` for a song or album row; "voyager starset" is "v 0 y a g e r" by STARSET too."""
    name, by, album = r.get("name", ""), r.get("artistName") or r.get("sub", ""), r.get("album", "")

    if answers(q, name, by, album, whole=whole):
        return True

    typed, n, a = _loose_key(q), _loose_key(name), _loose_key(by)

    return len(typed) >= 4 and any(s == typed or (not whole and s.startswith(typed)) for s in (n + a, a + n))


# --------------------------------------------------------------- Apple's rows as Deezer's
def _codes(paths: list[str]) -> list[dict | None]:
    """dz_kept for each, side by side; None for one that could not be asked, and for all of them in the
    background lane: a page's asks go before the home shelves'."""

    def one(path: str) -> dict | None:
        try:
            return dz_kept(path)
        except (OSError, ValueError):
            return None

    if not paths or getattr(_lane, "bg", False):
        return [None] * len(paths)

    with CF.ThreadPoolExecutor(4) as ex:
        return list(ex.map(_laned(one), paths))


def _by_them(row: dict, by: str) -> bool:
    """Whether a Deezer row's first artist is in Apple's credit line `by`."""
    lead = norm((row.get("artists") or [{}])[0].get("name", ""))

    return bool(lead) and f" {lead} " in f" {norm(by)} "


def _same_song(s: dict, tracks: list) -> dict | None:
    """Apple's song `s` among Deezer's: by ISRC, else by name, artist and length; off its own album first."""
    ms = s.get("durationInMillis") or 0
    same = [t for t in tracks if s.get("isrc") and t.get("isrc") == s["isrc"]]

    if not same:
        name = _song_title_key(s.get("name", ""))
        same = [t for t in tracks if _song_title_key(t.get("name", "")) == name and _by_them(t, s.get("artistName", ""))
                and (not ms or not t.get("ms") or abs(t["ms"] - ms) <= DURATION_SLACK * 1000)]

    home = _album_base(s.get("albumName", ""))[0]

    return next((t for t in same if _album_base(t.get("album", ""))[0] == home), same[0] if same else None)


def _top_of(songs: list, artists: list, tracks: list) -> list:
    """The top songs of the artist most of these songs of Apple's are by, [] where they are by many."""
    by = [s.get("artistName", "") for s in songs]
    who = max(by, key=by.count) if by else ""

    if by.count(who) < THEIR_SONGS or getattr(_lane, "bg", False):
        return []

    a = next((t["artists"][0] for t in tracks if norm(t["artists"][0].get("name", "")) == norm(who)), None) \
        or best_artist(artists, who)

    if not a or not a.get("uri"):
        return []

    try:
        got = _get(f"{DZ}/artist/{_id(a['uri'])}/top?limit=100").get("data") or []
    except (OSError, ValueError):
        return []

    return [x for x in (_dz_track(t) for t in got) if x]


def _guests_left_out(s: dict, t: dict) -> bool:
    """Whether Apple credits someone on the song whom Deezer's row does not name: its search leaves guests out."""
    title = s.get("name", "")
    feat = re.search(r"[(\[]\s*(?:feat|ft|featuring|with)\.?\s([^)\]]*)", title, flags=re.I)

    return not answers(s.get("artistName", "") + " " + (feat.group(1) if feat else ""),
                       t.get("name", ""), t.get("sub", ""), whole=True)


def _songs(songs: list, tracks: list, artists: list) -> dict[str, dict]:
    """Apple's song ids -> Deezer's rows for them; the ones its search lacks are asked for."""
    out = {s["id"]: _same_song(s, tracks) for s in songs}
    lacking = [s for s in songs if out[s["id"]] is None]
    more = _top_of(lacking, artists, tracks)

    out.update({s["id"]: _same_song(s, more) for s in lacking})

    lead = [s for s in songs[:FIRST_READ] if (_guests_left_out(s, out[s["id"]]) if out[s["id"]] else s.get("isrc"))]
    whole = _codes([f"track/{_id(out[s['id']]['uri'])}" if out[s["id"]] else f"track/isrc:{s['isrc']}" for s in lead])

    for s, t in zip(lead, whole):
        ms, had = s.get("durationInMillis") or 0, out[s["id"]]

        if t and had:
            out[s["id"]] = dict(had, sub=t["sub"] or had["sub"])
        elif t and (not ms or not t["ms"] or abs(t["ms"] - ms) <= DURATION_SLACK * 1000):
            out[s["id"]] = t

    lines = {s["id"]: s["line"] for s in songs if s.get("line")}

    return {k: dict(t, line=lines[k]) if k in lines else t for k, t in out.items() if t}


def _bare(album: str) -> str:
    """An Apple album's name without the " - Single" or " - EP" Deezer leaves off."""
    return re.sub(r"\s+-\s+(?:Single|EP)$", "", album or "")


def _albums(rows: list, albums: list, songs: list, found: dict) -> dict[str, dict]:
    """Apple's album ids -> Deezer's rows for them: from its own search, off a song of the album, or by UPC."""
    out: dict[str, dict] = {}
    lacking = []

    for r in rows:
        name, by = _bare(r.get("name", "")), r.get("artistName", "")
        same = [a for a in albums if _by_them(a, by) and _album_base(a["name"]) == _album_base(name)]
        hit = next((a for a in same if a["name"].casefold() == name.casefold()), same[0] if same else None)
        song = next((found[s["id"]] for s in songs if s["id"] in found and s.get("albumName") == r.get("name")
                     and _album_base(found[s["id"]].get("album", "")) == _album_base(name)
                     and found[s["id"]].get("album_uri") and _by_them(found[s["id"]], by)), None)

        if hit is None and song is not None:
            lead, year = song["artists"][0], (r.get("releaseDate") or "")[:4]
            kind = re.search(r" - (Single|EP)$", r.get("name", ""))
            hit = {"uri": song["album_uri"], "kind": "album", "name": song["album"], "year": year,
                   "sub": " · ".join(x for x in (lead.get("name", ""), year) if x), "artists": [lead],
                   "art": song.get("art", ""), "type": kind.group(1).lower() if kind else "album",
                   "date": r.get("releaseDate") or "", "count": 0, "release": ""}

        if hit is not None:
            out[r["id"]] = hit
        elif r.get("upc") and r in rows[:FIRST_ALBUMS]:
            lacking.append(r)

    asked = _codes([f"album/upc:{r['upc']}" for r in lacking])

    out.update({r["id"]: a for r, a in zip(lacking, asked) if a})

    return out


def _artists(rows: list, artists: list, tracks: list) -> dict[str, dict]:
    """Apple's artist ids -> Deezer's artists: of namesakes, the one who sings the songs found."""
    leads = [t["artists"][0] for t in tracks if t.get("artists") and t["artists"][0].get("uri")]
    known = {a["uri"]: a for a in artists}
    out = {}

    for r in rows:
        name = r.get("name", "")
        lead = next((a for a in leads if norm(a.get("name", "")) == norm(name)), None)

        if lead is not None:
            out[r["id"]] = known.get(lead["uri"]) or dict(
                lead, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(lead['uri'])}/image?size=xl")
        elif best_artist(artists, name) is not None:
            out[r["id"]] = best_artist(artists, name)

    return out


# --------------------------------------------------------------- both as one
def _once_each(rows: list, key) -> list:
    out, seen = [], set()

    for r in rows:
        k = key(r)

        if k not in seen:
            seen.add(k)
            out.append(r)

    return out


def _not_pairs(artists: list) -> list:
    """The artists without the ones Deezer keeps for a pair ("slayr & TJAYY") of a better-known one who is there,
    and those called just like one before them last."""
    fans = {}               # (one who came with a song has none said: known enough)

    for a in artists:
        fans[norm(a["name"])] = max(fans.get(norm(a["name"]), 0), a.get("fans", 1e9))

    def pair(a: dict) -> bool:
        parts = [norm(p) for p in PAIR.split(a["name"])]

        return len(parts) > 1 and any(fans.get(p, -1) >= (a.get("fans") or 0) for p in parts)

    alone = [a for a in artists if not pair(a)]
    first = _once_each(alone, lambda a: a["name"].casefold())

    return first + [a for a in alone if a not in first]


def _artist_meant(q: str, songs: list, artists: list) -> dict | None:
    """The artist typed under another spelling ("tayler swfit", 米津玄師): Apple leads with a song of theirs,
    all the first ones are, and none is called what was typed."""
    first = songs[:5]
    leads = {(t.get("artists") or [{}])[0].get("uri") for t in first}

    if len(first) < 4 or len(leads) != 1 or any(answers(q, t["name"]) or answers(t["name"], q) for t in first):
        return None

    a = next((a for a in artists if a["uri"] in leads), None)

    if a is None:
        return None

    alike = difflib.SequenceMatcher(None, " ".join(_said(q)), " ".join(_said(a["name"]))).ratio()

    return a if alike >= TYPO or best_artist(artists, q) is not None else None


def in_apples_capitals(theirs: dict | None, got: dict) -> dict:
    """The answer `got` with its artists written as Apple Music does where only the case differs: Deezer's
    "zombae" is zombAe. By the songs both have first, for Apple may know two of that name (a Zombae too)."""
    said: dict = defaultdict(Counter)
    theirs = theirs or {"songs": [], "albums": [], "artists": []}

    for a in theirs["artists"]:
        said[a["name"].casefold()][a["name"]] += 1

    for r in theirs["songs"] + theirs["albums"]:
        credit = r.get("artistName", "")
        names = {n.casefold(): n for n in [*PAIR.split(credit), credit] if n}
        lead = ((_same_song(r, got["tracks"]) if "albumName" in r else None) or {}).get("artists") or [{}]
        same = names.get(lead[0].get("name", "").casefold())

        if same and lead[0].get("uri"):
            said[lead[0]["uri"]][same] += 1

        for k, n in names.items():
            said[k][n] += 1

    def right(name: str, uri: str = "") -> str:
        ways = said.get(uri) or said.get(name.casefold())

        return ways.most_common(1)[0][0] if ways else name

    def write(row: dict) -> dict:
        if row.get("kind") == "artist":
            return dict(row, name=right(row["name"], row["uri"]))

        by, sub = row.get("artists") or [], row.get("sub", "")
        lead = by[0].get("name", "") if by else ""
        cut = len(lead) if sub.startswith(lead) else 0      # (whole: "Tyler, The Creator" is one name)

        return dict(row, artists=[dict(a, name=right(a.get("name", ""), a.get("uri", ""))) for a in by],
                    sub=(right(lead, by[0].get("uri", "")) if cut else "")
                    + ", ".join(right(n) for n in sub[cut:].split(", ")))

    return dict(got, **{k: [write(r) for r in got[k]] for k in ("tracks", "artists", "albums")}) if said else got


def sung_by(theirs: dict | None, got: dict) -> dict[str, list[str]]:
    """Deezer's artists in the answer `got` -> up to three songs of theirs alone by Apple's ids, by which
    Portraits knows who of that name they are."""
    out: dict[str, list[str]] = {a["uri"]: [] for a in got["artists"]}

    for s in (theirs or {}).get("songs") or []:
        lead = ((_same_song(s, got["tracks"]) or {}).get("artists") or [{}])[0]
        uri = lead.get("uri")

        if len(out.get(uri, "...")) < 3 and norm(lead.get("name", "")) == norm(s.get("artistName", "")):
            out[uri].append(str(s["id"]).removeprefix("itunes:"))

    return {uri: ids for uri, ids in out.items() if ids}


def in_apples_order(q: str, got: dict | None, tracks: list, artists: list, albums: list) -> dict | None:
    """Deezer's rows as Apple Music orders them, then the rest of Deezer's that hold what was typed, with
    Apple's best in front as "top"; None where Apple has nothing, or only Deezer has what was typed ("the
    emptin" is The Emotion to Apple)."""
    if not got or not got["songs"]:
        return None

    theirs = got["songs"][:FIRST] + [t for t in (_same_song(s, tracks) for s in got["songs"][:FIRST]) if t]

    if not any(_row_answers(q, r) or line_answers(q, r) for r in theirs) \
            and any(_row_answers(q, t) for t in tracks[:FIRST]):
        return None

    found = _songs(got["songs"], tracks, artists)
    songs = [found[s["id"]] for s in got["songs"] if s["id"] in found]

    if not songs:
        return None

    by_artist = _artists(got["artists"], artists, songs + tracks)
    by_album = _albums(got["albums"], albums, got["songs"], found)
    pages = {"songs": found, "artists": by_artist, "albums": by_album}
    faces = list(by_artist.values()) + artists
    top = songs[0]

    for r in got["top"]:
        # (a song's other pressing may be the one there: the clean "WITHOUT YOU")
        hit = pages.get(r["type"], {}).get(r["id"]) or (_same_song(r, songs) if r["type"] == "songs" else None)

        if hit is not None and not (r["type"] == "albums" and norm(r.get("artistName", "")) == "various artists"):
            top = hit

            break

    if top.get("kind") == "track":
        top = _artist_meant(q, songs, faces) or top

    # an artist called just that: nobody whose name only begins with it (Slayyyter for "slay")
    whole = top.get("kind") == "artist" and answers(q, top["name"], whole=True)
    typed = f" {norm(q)} "

    def lead(row: dict) -> dict:
        return (row.get("artists") or [{}])[0]

    def named(row: dict) -> bool:
        return bool(norm(row.get("name", ""))) and f" {norm(row['name'])} " in typed

    if top.get("kind") == "track":
        songs.insert(0, top)

    first = {lead(t).get("uri") for t in songs[:FIRST]}

    songs += [t for t in tracks if _row_answers(q, t, whole)] + [t for t in tracks if named(lead(t))]

    uncut = {(_song_title_key(t["name"]), lead(t).get("uri")) for t in songs if not t.get("clean")}
    songs = [t for t in songs if t is top or not t.get("clean")
             or (_song_title_key(t["name"]), lead(t).get("uri")) not in uncut]

    near = [a for a in artists if answers(q, a["name"], whole=whole) or named(a)]
    sets = [a for a in by_album.values() if a is top or lead(a).get("uri") in first or _row_answers(q, a, whole)] \
        + [a for a in albums if _row_answers(q, a, whole) or named(a)]
    faces = _artists([{"id": 0, "name": lead(top).get("name", "")}], artists, songs) if lead(top) else {0: top}
    faces = [*faces.values(), *by_artist.values(), *near]

    if top.get("kind") == "artist":         # theirs before the ones they are a guest on
        sets.sort(key=lambda a: lead(a).get("uri") != top["uri"])

    return {"tracks": _once_each(songs, lambda t: t["uri"]), "top": top,
            "artists": as_credited(_not_pairs(_once_each(faces, lambda a: a["uri"])), songs),
            "albums": _once_each(sets, lambda a: (a["name"].casefold(), lead(a).get("uri")))}
