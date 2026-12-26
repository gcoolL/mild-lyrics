"""Apple Music's own lyrics: from lrc.red, else from BiniLyrics.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import re
import urllib.parse

from .apple_catalogue import apple_isrcs, apple_song
from .asking import _blamed, _door, _once, _parallel, _WALK
from .judging import quality, RANK, wordless
from .names import _guest_halves, _near, _norm, _same_artist, _same_song
from .ttml import parse_ttml
from .web import _get, _json, _qs


def apple_instead(tid: str, meta: dict) -> dict | None:
    """Apple Music's sync for a song whose community sync may not leave, or
    None where Apple has none. Network: keep it off the GUI thread."""
    try:
        doc = from_apple(tid, meta or {})
    except Exception:                                    # noqa: BLE001
        return None

    return None if wordless(doc) else doc


BINI_BASE = "https://lyrics-api.binimum.org"
BINI_STORE = "https://lyrics-storage.binimum.org"
BINI_HOSTS = ("binimum.org", "lrc.red")
LRCRED_BASE = "https://lrc.red"
ISRC = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}\d{7}$")


def _bini_rows(q: str) -> list:
    """One BiniLyrics lookup, as its rows."""
    got = _json(f"{BINI_BASE}/?{q}")
    rows = (got or {}).get("results") if isinstance(got, dict) else None

    return rows if isinstance(rows, list) else []


def from_bini(tid: str, meta: dict, local=None) -> dict | None:
    """BiniLyrics: Apple Music's TTML found by ISRC (from Apple's search, or
    `meta`) and by name at once, the ISRC hit preferred; same-host redirects
    only."""
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()
    isrc = str(meta.get("isrc") or "").strip()
    want = float(meta.get("length") or 0)

    if not isrc and not (title and (artist or want > 0)):
        return None

    def by_name():
        if isrc or not (title and artist):
            return []

        # No album: an edition's name ("Long Way Down (Deluxe)") misses
        # Apple's "Long Way Down" outright. Rows are checked by title and length.
        rows = _bini_rows(_qs(track=title, artist=artist,
                              duration=int(round(want)) if want > 0 else None))
        # rows carry no byline: Apple's codes for another guest's cut are dropped (Enemy with JID)
        others = set(apple_song(meta).get("others") or [])

        return [r for r in rows if str(r.get("isrc") or "").upper() not in others]

    def by_isrc():
        """Every pressing's rows up to the first word-timed one, so a
        line-timed pressing nearer in duration cannot shut out word-timed
        ones."""
        codes = [isrc] if isrc else apple_isrcs(meta)
        got: list = []

        for code in codes[:3]:
            got += [r for r in _bini_rows(_qs(isrc=code)) if isinstance(r, dict)]
            if any(str(r.get("timing_type") or "").lower() == "word" for r in got):
                break

        return got

    got = _parallel({"isrc": by_isrc, "named": by_name})

    for which in ("isrc", "named"):
        url, said = _bini_pick(got.get(which) or [], title, want,
                               checked=which == "named")

        if not url:
            continue

        host = urllib.parse.urlsplit(url)

        if host.scheme != "https" or not any(
                (host.hostname or "") == h or (host.hostname or "").endswith("." + h)
                for h in BINI_HOSTS):
            continue

        code = host.path.rsplit("/", 1)[-1].removesuffix(".ttml").upper()
        urls = ([f"{BINI_STORE}/{code}.ttml"] if ISRC.match(code) else []) + [url]

        for at in urls:
            raw = _get(at, "application/xml")
            doc = parse_ttml(raw) if raw else None

            if doc is not None:
                # The row keeps Apple's own level; word timing beyond it is
                # lrc.red's model, which is that source's, not Apple's.
                if said != "word" and quality(doc) == "syllable":
                    break

                return doc

    return None


def _bini_pick(rows: list, title: str, want: float, checked: bool) -> tuple:
    """The best of one lookup's rows as (TTML URL, timing_type); `checked` rows
    (name queries) are re-checked on title and duration, ISRC rows are not."""
    best = None

    for row in rows:
        if not isinstance(row, dict) or not row.get("lyricsUrl"):
            continue

        if checked and not (_same_song(row.get("track_name") or "", title)
                            and _near(row.get("duration"), want)):
            continue

        score = (1 if str(row.get("timing_type") or "").lower() == "word" else 0,
                 -abs(float(row.get("duration") or 0) - want) if want > 0 else 0)

        if best is None or score > best[0]:
            best = (score, str(row["lyricsUrl"]),
                    str(row.get("timing_type") or "").lower())

    return best[1:] if best else ("", "")


def _lrcred_songs(meta: dict) -> list:
    """lrc.red's songs for this track, as [(byModel, TTML)], asked once.

    One /s/<ISRC>.song.json answers both lrc.red's doors: Apple's own sync
    (from_lrcred) and its model's (from_lrcred_model). Not a mirror of
    BiniLyrics; see the 2026-10-15 note in docs/notes/mild-lyrics/lyric_sources.md.
    """
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()
    isrc = str(meta.get("isrc") or "").strip().upper()
    key = ("lrc.red", _norm(title), _norm(artist), isrc, round(float(meta.get("length") or 0)))
    got = _once(key, lambda: _lrcred_fetch(meta, title, artist, isrc))

    if got is None:                 # could not be asked: no walk may keep it as "nothing there"
        _blamed("lrc.red did not answer")

        return []

    return got


def _lrcred_fetch(meta: dict, title: str, artist: str, isrc: str) -> list | None:
    """Up to three pressings, stopping at the first hand-timed word sync.

    The track's or Apple's codes first; where none of them is a hand word
    sync, the ones lrc.red's own search names. Another Love: Apple files the
    album cut as GBARL1300522, which lrc.red lacks; its EP code has the words.
    """
    want = float(meta.get("length") or 0)
    out: list = []
    tried: set = set()
    blamed = getattr(_WALK, "blamed", 0)

    def done() -> list | None:
        """`out`; None where it is empty because a request failed (see _lrcred_songs)."""
        return None if not out and getattr(_WALK, "blamed", 0) > blamed else out

    def ask(codes) -> bool:
        for code in [c for c in codes if ISRC.match(c or "") and c not in tried][:3]:
            tried.add(code)

            song = _json(f"{LRCRED_BASE}/s/{code}.song.json")
            raw = song.get("source") if isinstance(song, dict) else None

            if not isinstance(raw, str) or not raw:
                continue

            model = bool(song.get("byModel"))

            out.append((model, raw))
            if not model and quality(parse_ttml(raw)) == "syllable":
                return True

        return False

    if ask([isrc] if isrc else apple_isrcs(meta)) or not (title and artist):
        return done()

    if want <= 0:   # unknown length lets any cut through _near; Apple's card length instead
        want = float((apple_song(meta).get("card") or {}).get("length") or 0)

    got = _json(f"{LRCRED_BASE}/search.json?{_qs(q=f'{title} {artist}')}")
    hits = (got or {}).get("hits") if isinstance(got, dict) else None
    hits = [h for h in hits if isinstance(h, dict)] if isinstance(hits, list) else []
    hits = [h for h in hits if _same_song(h.get("title") or "", title)
            and _same_artist(h.get("artist") or "", artist)[1]
            and not _guest_halves(h.get("title") or "", h.get("artist") or "", title, artist)[0]
            and _near(h.get("duration"), want)]

    hits.sort(key=lambda h: (abs(float(h.get("duration") or 0) - want),
                             _guest_halves(h.get("title") or "", h.get("artist") or "",
                                           title, artist)[1]))
    ask([str(h.get("isrc") or "").upper() for h in hits])
    return done()


def _lrcred_best(meta: dict, model: bool) -> dict | None:
    """The best-timed of lrc.red's documents that are (or are not) its model's."""
    best = None

    for by_model, raw in _lrcred_songs(meta):
        doc = parse_ttml(raw) if by_model == model else None

        if doc is not None and (best is None or
                                RANK.get(quality(doc), 0) > RANK.get(quality(best), 0)):
            best = doc

    return best


def from_lrcred(tid: str, meta: dict, local=None) -> dict | None:
    """lrc.red's copy of Apple Music's own sync, by ISRC. Its model's are not this."""
    return _lrcred_best(meta, model=False)


def from_lrcred_model(tid: str, meta: dict, local=None) -> dict | None:
    """lrc.red's in-house model word sync (`byModel`), a source of its own."""
    doc = _lrcred_best(meta, model=True)

    return dict(doc, _by_model=True) if doc else None


def from_apple(tid: str, meta: dict, local=None) -> dict | None:
    """Apple Music's TTML: lrc.red first, then BiniLyrics, never both.

    BiniLyrics is only asked where lrc.red has no song at all: where it has
    only its model's sync, BiniLyrics links that same file. `_door` says which.
    """
    red = _door("bini", "lrc.red", lambda: from_lrcred(tid, meta))

    if red:
        return dict(red, _door="lrc.red")

    if _lrcred_songs(meta):         # what it was just asked, a failure too (_once)
        return None

    bini = _door("bini", "bini", lambda: from_bini(tid, meta))

    return dict(bini, _door="BiniLyrics") if bini else None
