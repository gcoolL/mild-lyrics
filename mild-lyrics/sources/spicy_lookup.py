"""Which Spotify id a song has, by Spicy's search, and which other pressings carry the same
recording. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse

from .asking import TIMEOUT
from .folders import _cache_root, _dict_in, _put, SPICY_MAX_AGE
from .names import _featured, _guests, _who, FEATURING
from .spicy_api import (
    _fail_wait, _spicy_ask, SPICY_ID, SPICY_LIMIT, SPICY_RESERVE, SpicyError,
)

SPICY_SAME_CUT = 2.0      # seconds: another exact result this close is the same cut, pressed again
_found: dict = {}         # (title, artist, album, sec) -> results, this run
_found_failed: dict = {}  # the same key -> (until, SpicyError), as spicy_lyrics keeps them


def spicy_search(title: str, artist: str = "", album: str = "", sec: float = 0.0,
                 look_ahead: bool = False, timeout: float = TIMEOUT) -> list[dict]:
    """Spicy's /v1/tracks/search results, best first; [] for no title. One request
    per song a run; `look_ahead` refuses (SpicyError) while the window is low."""
    title = (title or "").strip()

    if not title:
        return []

    key = (title.lower(), (artist or "").strip().lower(), (album or "").strip().lower(),
           round(float(sec or 0), 1))

    if key in _found:
        return _found[key]

    failed = _found_failed.get(key)

    if failed and time.monotonic() < failed[0]:
        raise failed[1]

    lim = SPICY_LIMIT
    reset_in = float(lim.get("reset") or 0) - (time.time() - float(lim.get("at") or 0))

    if look_ahead and lim.get("limit") and lim.get("left", 0) < SPICY_RESERVE and reset_in > 0:
        raise SpicyError(f"{lim['left']} of the window left, kept for lyrics",
                         code="rate_limited", after=reset_in)

    q = {"title": title, "artist": (artist or "").strip(), "album": (album or "").strip(),
         "duration": f"{float(sec):.3f}" if sec and sec > 0 else ""}
    path = "/v1/tracks/search?" + urllib.parse.urlencode({k: v for k, v in q.items() if v})

    try:
        got = _spicy_ask(path, timeout)
    except SpicyError as exc:
        if exc.temporary and exc.code != "reserved":
            if len(_found_failed) > 256:
                _found_failed.clear()

            _found_failed[key] = (time.monotonic() + _fail_wait(exc), exc)

        raise

    rows = [r for r in ((got.get("Body") or {}).get("results") or [])
            if isinstance(r, dict) and SPICY_ID.match(str(r.get("id") or ""))]

    if len(_found) > 512:
        _found.clear()

    _found[key] = rows

    return rows


# A guest named in a title, as file tags and uploads write it: "(feat. X)", "[with X]", or a
# bare "ft. X" up to the next bracket or dash, so a "(Remix)" after it stays in the title.
_GUEST_TAG = re.compile(r"\s*[(\[]\s*(?:feat|ft|featuring|with)\b\.?\s*[^)\]]+[)\]]"
                        r"|\s+(?:feat|ft|featuring)\b\.?\s+(?:(?!\s[-\u2013\u2014]\s)[^(\[])+(?=\s|$)", re.I)


def _row_credits(row: dict) -> set[str]:
    """Everyone a search result names, in its artists or its title."""
    return {n for a in row.get("artists") or [] for n in _who(str(a))} | _featured(str(row.get("title") or ""))


def _with_guests(rows: list, title: str, artist: str) -> list[dict]:
    """The exact `rows` crediting the most of the guests `title` and `artist` name, [] where
    none credits any: the solo version can run as long as the one with them (bad guy, 194.1
    and 194.8 s), so the length alone does not tell them apart."""
    guests = _guests(title, artist)
    score = [(len(guests & _row_credits(r)), r) for r in rows if r.get("tier") == "exact"]
    best = max((n for n, _r in score), default=0)

    return [r for n, r in score if n == best] if best else []


def _guest_moved(title: str, artist: str, sec: float, look_ahead: bool) -> list[dict]:
    """The search's exact results for `title` with the guest named in it moved to the artists,
    [] where it names none. "Artist, Guest" first: it finds the version with them where there is
    one without too. Then the artist alone, as Spotify does not credit every guest. Only
    releases that credit that guest or run as long, so a version without them (or another
    song, "Dancing (With Myself)") is not taken for this one; crediting ones first."""
    bare = " ".join(_GUEST_TAG.sub(" ", title or "").split())

    if not bare or bare == " ".join((title or "").split()):
        return []

    tags = " ".join(m.group(0) for m in _GUEST_TAG.finditer(title))
    guests = _featured(tags)
    names = ", ".join((m.group(1) or m.group(2)).strip() for m in FEATURING.finditer(tags))

    def credited(r: dict) -> bool:
        return bool(guests & _row_credits(r))

    def as_long(r: dict) -> bool:
        long = float(r.get("duration") or 0)

        return bool(sec and long and abs(long - float(sec)) <= SPICY_SAME_CUT)

    lead = (artist or "").strip()
    whole = lead if guests <= set(_who(lead)) else ", ".join(x for x in (lead, names) if x)

    for who in dict.fromkeys((whole, lead)):
        rows = [r for r in spicy_search(bare, who, "", sec, look_ahead)
                if r.get("tier") == "exact" and (credited(r) or as_long(r))]

        if rows:
            return sorted(rows, key=lambda r: not credited(r))

    return []


def spicy_track_id(title: str, artist: str, album: str = "", sec: float = 0.0,
                   clean: bool = False, look_ahead: bool = False) -> str:
    """The Spotify id Spicy's search names `exact` first, "" where none is; the explicit
    pressing of that cut where another exact result is one (the clean one with `clean`).

    Asked without the album: an edition's name ("Hot Fuss (Deluxe Edition)") makes the
    search miss the song outright. The album is only sent where the name alone is
    ambiguous -- releases with the same title and artists (featured ones included) that
    differ in length -- and only taken where that search names one of them exact.

    A guest in the title can make the search miss too ("Stan ft. Dido" always does,
    "(feat. X)" at times), so a miss is asked again with them as an artist. So is an answer
    that does not credit them; it stands only where no version that does is found."""
    rows = spicy_search(title, artist, "", sec, look_ahead)

    if not rows or rows[0].get("tier") != "exact":
        rows = _guest_moved(title, artist, sec, look_ahead)

        if not rows:
            return ""

        rows = _with_guests(rows, title, artist) or rows
    elif _guests(title, artist):
        rows = (_with_guests(rows, title, artist)
                or _with_guests(_guest_moved(title, artist, sec, look_ahead), title, artist) or rows)

    top = rows[0]

    if (album or "").strip() and _releases_differ(top, rows):
        try:
            named = spicy_search(title, artist, album, sec, look_ahead)
        except SpicyError:
            named = []

        if named and named[0].get("tier") == "exact" and _same_release(named[0], top):
            return _pressing(named[0], named, clean)

    return _pressing(top, rows, clean)


def _pressing(top: dict, rows: list, clean: bool) -> str:
    """`top`'s id, or the explicit (clean with `clean`) pressing of the same cut."""
    if bool(top.get("explicit")) == (not clean):
        return top["id"]

    for r in rows:
        if (r is not top and r.get("tier") == "exact" and bool(r.get("explicit")) == (not clean)
                and abs(float(r.get("duration") or 0) - float(top.get("duration") or 0)) <= SPICY_SAME_CUT):
            return r["id"]

    return top["id"]


def _plain_name(s) -> str:
    return " ".join(str(s or "").lower().split())


def _same_release(a: dict, b: dict) -> bool:
    """The same title (a "(feat. ...)" in it counts) by the same artists, featured ones included."""
    return (_plain_name(a.get("title")) == _plain_name(b.get("title"))
            and {_plain_name(x) for x in a.get("artists") or []}
            == {_plain_name(x) for x in b.get("artists") or []})


def _releases_differ(top: dict, rows: list) -> bool:
    """Whether `rows` hold releases of `top`'s name and artists whose lengths are not one cut."""
    lengths = [float(d or 0) for r in rows if _same_release(r, top)
               for d in [r.get("duration")] + [v.get("duration") for v in r.get("variants") or []]]
    lengths = [d for d in lengths if d > 0]

    return len(lengths) > 1 and max(lengths) - min(lengths) > SPICY_SAME_CUT


SPICY_TWINS = _cache_root() / "spicy-twins.json"
TWIN_TTL = 7 * 86400.0
_twins: dict | None = None
_twins_lock = threading.Lock()


def _load_twins() -> None:
    """The kept twins, read once; the caller holds _twins_lock."""
    global _twins
    if _twins is None:
        _twins = _dict_in(SPICY_TWINS)


TWIN_SLACK = 1.0     # seconds: a sync carried to another pressing must still line up
TWIN_TRIES = 2       # other pressings asked for their lyrics, at most, per song


def _twin_group(tid: str, rows: list) -> list[str]:
    """The other releases Spicy's search groups with `tid`, nearest length first,
    within TWIN_SLACK; [] where no result holds it."""
    for r in rows:
        group = [(r["id"], r.get("duration"))] + [(v.get("id"), v.get("duration"))
                                                  for v in r.get("variants") or []]
        own = next((d for i, d in group if i == tid), None)

        if own is None:
            continue

        near = [(abs(float(d or 0) - float(own or 0)), n, i) for n, (i, d) in enumerate(group)
                if i and i != tid and SPICY_ID.match(i) and abs(float(d or 0) - float(own or 0)) <= TWIN_SLACK]

        return [i for _gap, _n, i in sorted(near)]

    return []


def spicy_twins(tid: str, meta: dict | None = None, misses: list | None = None) -> list[str]:
    """Other Spotify pressings of `tid`'s recording, from how Spicy's search groups
    releases: a search this run made, else one asked by `meta`'s name (look-ahead,
    so lyrics keep their share). Kept a week on disk. Never raises."""
    with _twins_lock:
        _load_twins()

        was = _twins.get("s:" + tid)

    if isinstance(was, dict) and time.time() - float(was.get("t") or 0) < TWIN_TTL:
        return list(was.get("ids") or [])

    got = None

    for rows in list(_found.values()):
        if any(r.get("id") == tid or any(v.get("id") == tid for v in r.get("variants") or [])
               for r in rows):
            got = _twin_group(tid, rows)

            break

    if got is None:
        m = meta or {}

        if not m.get("title"):
            return []

        try:
            rows = spicy_search(str(m["title"]), str(m.get("artist") or ""), "",
                                float(m.get("length") or 0), look_ahead=True)
        except SpicyError:
            if misses is not None:
                misses.append("search")

            return []                                    # not asked: not kept as "none"

        got = _twin_group(tid, rows)

    with _twins_lock:
        _twins["s:" + tid] = {"ids": got, "t": time.time()}

        _put(SPICY_TWINS, json.dumps(_twins))

    return got


def explicit_twin(tid: str) -> str:
    """The explicit Spotify pressing of this song where `tid` is another, else "";
    kept a week on disk."""
    return _twin_of("x:" + tid, tid, "explicit_twin")


def _twin_of(key: str, tid: str, how: str) -> str:
    """One stream_source twin lookup through the week-long disk cache."""
    with _twins_lock:
        _load_twins()

        was = _twins.get(key)

    if isinstance(was, dict) and time.time() - float(was.get("t") or 0) < TWIN_TTL:
        return str(was.get("id") or "")

    try:
        import stream_source

        got = getattr(stream_source, how)(tid)
    except Exception:                                    # noqa: BLE001
        return ""                                        # not kept: asked again next play

    with _twins_lock:
        _twins[key] = {"id": got, "t": time.time()}

        _put(SPICY_TWINS, json.dumps(_twins))

    return got


def _sweep_twins(now: float) -> None:
    """spicy-twins.json without the entries older than SPICY_MAX_AGE. Never raises."""
    global _twins
    with _twins_lock:
        _load_twins()

        kept = {k: v for k, v in _twins.items()
                if isinstance(v, dict) and now - float(v.get("t") or 0) < SPICY_MAX_AGE}

        if len(kept) == len(_twins):
            return

        _twins = kept

        _put(SPICY_TWINS, json.dumps(_twins))
