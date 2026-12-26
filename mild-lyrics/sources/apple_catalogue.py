"""What Apple Music's catalogue says about a song: its ISRCs, songwriters, cover and
album. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import re
import threading
import time

from .asking import _blamed, _once, _walking, _why
from .contributors import no_writer
from .folders import _cache_root, _dict_in, _put
from .names import (
    _guest_halves, _guests_differ, _near, _norm, _same_artist, _same_song, BRACKETED, NEAR,
)
from .web import _json, _plain_page, _qs, APPLE_UA

APPLE_AMP = "https://amp-api.music.apple.com/v1/catalog/us"
APPLE_CATALOGUE = "https://amp-api.music.apple.com/v1/catalog"

NATIVE_STORE = ((re.compile(r"[\u3040-\u30ff]"), ("jp",)),
                (re.compile(r"[\uac00-\ud7af]"), ("kr",)),
                (re.compile(r"[\u4e00-\u9fff]"), ("jp", "tw")))


def _native_stores(*texts: str) -> tuple:
    """The storefronts that write these names the way the player does."""
    said = " ".join(t or "" for t in texts)

    for script, stores in NATIVE_STORE:
        if script.search(said):
            return stores

    return ()


APPLE_TOKEN_FILE = _cache_root() / "apple-token.json"
_APPLE_JWT = re.compile(r"eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}")
_apple_lock = threading.Lock()
APPLE_TOKEN_REST = 60.0         # seconds a token that could not be read is not looked for again
_apple_rest = [0.0]             # until then (monotonic)


def _apple_token(stale: str = "") -> str:
    """The music.apple.com web player's catalogue token, read from its bundle, checked once and
    cached until it expires, under a lock. `stale`: the one Apple refused; not that one again."""
    with _apple_lock:
        got = _dict_in(APPLE_TOKEN_FILE)
        kept = str(got.get("token") or "")

        if kept and kept != stale and float(got.get("exp") or 0) > time.time() + 3600:
            return kept

        if time.monotonic() < _apple_rest[0]:
            _blamed("no key for Apple's catalogue")

            return ""

        tok = _read_token()

        if not tok and _walking():
            _apple_rest[0] = time.monotonic() + APPLE_TOKEN_REST

        return tok


def _read_token() -> str:
    """A token off the web player's own pages, tried and kept; "" where none works."""
    try:
        html = _plain_page("https://music.apple.com/us/browse")
    except Exception as exc:                         # noqa: BLE001
        _blamed(_why(exc))
        return ""

    for js in re.findall(r'/assets/index[^"\']*?\.js', html)[:3]:
        if not _walking():
            return ""

        try:
            src = _plain_page("https://music.apple.com" + js)
        except Exception:                            # noqa: BLE001
            continue

        for tok in sorted(set(_APPLE_JWT.findall(src)), key=len):
            if _amp(tok, "search?term=test&types=songs&limit=1") is None:
                continue

            exp = time.time() + 86400

            try:
                import base64

                pad = tok.split(".")[1] + "=="
                exp = float(json.loads(base64.urlsafe_b64decode(pad))
                            .get("exp") or exp)
            except Exception:                        # noqa: BLE001
                pass

            _put(APPLE_TOKEN_FILE, json.dumps({"token": tok, "exp": exp}))

            return tok

    return ""


def _amp(token: str, path: str, store: str = "", refused: list | None = None):
    """One Apple catalogue request, or None; `store` names another storefront (see NATIVE_STORE).
    A token Apple does not take is no fault: it goes into `refused`."""
    if not token:
        return None

    def denied(code: int) -> bool:
        if code not in (401, 403):
            return False

        if refused is not None:
            refused.append(token)

        return True

    where = f"{APPLE_CATALOGUE}/{store}" if store else APPLE_AMP

    return _json(f"{where}/{path}", denied=denied,
                 headers={"Authorization": "Bearer " + token,
                          "Origin": "https://music.apple.com",
                          "Referer": "https://music.apple.com/",
                          "User-Agent": APPLE_UA})


APPLE_NAMES = re.compile(r"\s*(?:,|&| and )\s*")


def apple_names(who: str) -> list[str]:
    """One credit line as the people in it."""
    return [n.strip() for n in APPLE_NAMES.split(str(who or "")) if not no_writer(n)]


def apple_art(art: dict, size: int = 1000) -> str:
    """One artwork url filled in from Apple's template."""
    url = str((art or {}).get("url") or "")

    if not url:
        return ""

    side = str(int(max(64, min(3000, size))))

    return (url.replace("{w}", side).replace("{h}", side)
               .replace("{c}", "bb").replace("{f}", "jpg"))


def apple_song(meta: dict) -> dict:
    """What Apple Music has for this track, asked once: matching ISRCs best
    first, songwriters, and the card (cover, album, rating)."""
    title = (meta.get("title") or "").strip()
    artist = (meta.get("artist") or "").strip()

    if not title:
        return {"isrcs": [], "writers": [], "card": {}}

    return _once(("apple", _norm(title), _norm(artist),
                  round(float(meta.get("length") or 0)), _album_of(meta.get("album") or "")),
                 lambda: _apple_song(meta, title, artist))


FEW, MORE = 10, 25        # rows a search asks for; those a second one does, past a page of compilations


def _apple_search(token: str, term: str, store: str, limit: int = FEW) -> list:
    """One storefront's answer to one search, as its rows' attributes."""
    q = _qs(term=term, types="songs", limit=limit, extend="isrc") + "&include[songs]=artists,albums"
    refused: list = []
    got = _amp(token, f"search?{q}", store, refused)

    if refused:
        got = _amp(_apple_token(stale=token), f"search?{q}", store)

    rows = (((got or {}).get("results") or {}).get("songs") or {}).get("data") or []
    out = []

    for row in (rows if isinstance(rows, list) else []):
        at = dict((row or {}).get("attributes") or {})
        # each credited artist on its own: "Jennifer Lopez & David Guetta" is two, "Simon & Garfunkel" one
        rel = ((((row or {}).get("relationships") or {}).get("artists") or {}).get("data")) or []
        at["_artists"] = [str((a.get("attributes") or {}).get("name") or "") for a in rel
                          if isinstance(a, dict) and (a.get("attributes") or {}).get("name")]
        # the album row: a song's own releaseDate is the recording's, the same on every compilation
        albums = ((((row or {}).get("relationships") or {}).get("albums") or {}).get("data")) or []
        alb = (albums[0].get("attributes") or {}) if albums and isinstance(albums[0], dict) else {}
        at["_compilation"] = bool(alb.get("isCompilation"))
        at["_album_date"] = str(alb.get("releaseDate") or "")
        at["_album_artist"] = str(alb.get("artistName") or "")

        out.append(at)

    return out


def _apple_song(meta: dict, title: str, artist: str) -> dict:
    token = _apple_token()
    term = f"{artist} {title}".strip()
    reads = [("", _apple_search(token, term, ""))]

    for store in _native_stores(title, artist):
        rows = _apple_search(token, term, store)

        if rows:
            reads.append((store, rows))

    want = float(meta.get("length") or 0)
    hits, loose = _ranked(reads, title, artist, want)
    isrcs, writers, guested = [], [], []

    for _score, at, _rank in hits:
        code = str(at.get("isrc") or "").strip().upper()
        odd = _guests_differ(at.get("name") or "", at.get("artistName") or "", title, artist)
        into = guested if odd else isrcs

        if code and code not in isrcs + guested:
            into.append(code)

        if not writers and not odd:
            writers = apple_names(at.get("composerName") or "")

    others = guested if isrcs else []   # another guest's cut: only where Apple has no other
    isrcs = isrcs or guested

    if not writers and hits:
        writers = apple_names(hits[0][1].get("composerName") or "")

    # the card from the plain title where a read has one; see lyric_sources.md, 2026-10-25
    hits, loose = _ranked(_untagged(reads, title), title, artist, want)
    cut = _cover_cut(hits or loose, meta.get("album") or "", title)
    card = _apple_card(cut, meta)

    if card.get("compilation"):
        card.update(_past_sets(token, cut, reads, meta, title, artist))

    return {"isrcs": isrcs, "writers": writers, "others": others, "card": card}


def _others_set(at: dict, artist: str) -> bool:
    """Whether a row is on a compilation that is not the song's artist's own (a Greatest Hits is)."""
    by = str(at.get("_album_artist") or "")

    return bool(at.get("_compilation")) and not (by and _same_artist(by, artist)[1]) \
        and not soundtrack(str(at.get("albumName") or ""))


def _past_sets(token: str, cut: dict, reads: list, meta: dict, title: str, artist: str) -> dict:
    """What Apple has past a compilation: {"sets": the various-artists sets seen with the song on them,
    "own": {"album", "art"} of a release of the artist's own with it, where there is one}.
    Moves Like Jagger has its long title on nineteen sets only; Hands All Over names it plainly."""
    want, code = float(meta.get("length") or 0), cut.get("isrc")
    rows = [at for _store, some in reads for at in some]

    def own(reads: list, any_length: bool = False) -> dict | None:
        hits = [h for h in _ranked(reads, title, artist, want)[1 if any_length else 0]
                if not h[1].get("_compilation") and _same_artist(h[1].get("_album_artist") or artist, artist)[1]]
        same = [h for h in hits if code and h[1].get("isrc") == code]
        others = [h for h in hits if not _guests_differ(h[1].get("name") or "", h[1].get("artistName") or "",
                                                        title, artist)]

        return _cover_cut(same or others, meta.get("album") or "", title)

    got = own(reads)
    bare = BRACKETED.sub("", title).strip() or title

    if got is None and _others_set(cut, artist) and (bare != title or len(rows) >= FEW):
        more = _apple_search(token, f"{artist} {bare}".strip(), "", MORE)

        rows += more

        got = own([("", more)])

    if got is None:                         # a radio edit: the album has the long one (Bitter Sweet Symphony)
        got = own([("", rows)], any_length=True)

    out: dict = {"sets": list(dict.fromkeys(str(at.get("albumName") or "") for at in rows
                                            if _others_set(at, artist)
                                            and _same_song(at.get("name") or "", title)))}

    if got is not None:
        out["own"] = {"album": str(got.get("albumName") or ""), "art": apple_art(got.get("artwork") or {})}

    return out


FROM_ALBUM = re.compile(r"[(\[]\s*from\s+(?:the\s+)?[\"\u201c\u201d'\u2018\u2019]?(.+?)[\"\u201c\u201d'\u2018\u2019]?"
                        r"\s*[)\]]", re.I)


def from_album(title: str) -> str:
    """The album a title names as the song's home, edition off: "All The Stars (From "Black
    Panther: The Album")" -> "black panther" (see _album_of); "" for none."""
    m = FROM_ALBUM.search(title or "")

    return _album_of(m.group(1)) if m else ""


def _home(at: dict, title: str) -> bool:
    """Whether a row is on the album its title names as home, a various-artists one included."""
    home = from_album(title)

    return bool(home) and _album_of(at.get("albumName") or "") == home


def _untagged(reads: list, title: str) -> list:
    """Each read's rows titled exactly as asked, where it has any, with those on the album the
    title names: Apple calls the Black Panther cut "All The Stars", and only 2025 compilations
    carry the "(From ...)" title (one of them was the cover, 2026-12-17)."""
    plain = _norm(title)
    out = []

    for store, rows in reads:
        same = [at for at in rows if _norm(at.get("name") or "") == plain or _home(at, title)]

        out.append((store, same or rows))

    return out


def _ranked(reads: list, title: str, artist: str, want: float) -> tuple[list, list]:
    """Rows of this song within NEAR of the length, best first, and the rest."""
    hits, loose = [], []
    named, billed = {}, {}

    for which, (_store, rows) in enumerate(reads):
        for rank, at in enumerate(rows):
            secs = float(at.get("durationInMillis") or 0) / 1000.0
            code = str(at.get("isrc") or "").strip().upper()
            said = _same_song(at.get("name") or "", title)
            lead, anyone = _same_artist(at.get("artistName") or "", artist)

            if code and _near(secs, want):
                if said:
                    named.setdefault(code, at)

                if anyone:
                    billed.setdefault(code, at)

            if not said or not anyone:
                continue

            extra, missing = _guest_halves(at.get("name") or "", at.get("artistName") or "",
                                           title, artist)
            order = (which, 0 if lead else 1, extra)

            if not _near(secs, want):
                loose.append(((order, abs(secs - want), missing), at, rank))
                continue

            gap = abs(secs - want) if want > 0 and secs > 0 else NEAR

            hits.append(((order, gap, missing), at, rank))

    hits.sort(key=lambda h: h[0])
    loose.sort(key=lambda h: h[0])
    if not hits:
        hits = _confirmed(named, billed, want)

    return hits, loose


def _confirmed(named: dict, billed: dict, want: float) -> list:
    """Recordings both storefronts agree about by ISRC, title, artist and
    duration spread across the two writings."""
    both = [(code, at) for code, at in named.items() if code in billed]

    if not both:
        return []

    def gap(at):
        secs = float(at.get("durationInMillis") or 0) / 1000.0

        return abs(secs - want) if want > 0 and secs > 0 else NEAR

    both.sort(key=lambda p: gap(p[1]))
    return [(((0, 0), gap(at)), at, n) for n, (_code, at) in enumerate(both)]


def _album_of(name: str) -> str:
    """An album's name without its edition: "Hands All Over (Revised International Deluxe)"."""
    return _norm(BRACKETED.sub("", re.sub(r"\s-\s(single|ep)$", "", name or "", flags=re.I)))


SOUNDTRACK = re.compile(r"\b(soundtrack|o\.?s\.?t|original (score|motion picture|game|series|television|cast)"
                        r"|music from|songs from|music inspired by|grand theft auto|gta)\b", re.I)


def soundtrack(album: str) -> bool:
    """A various-artists album that is a song's real home (a film's or a game's), not a compilation."""
    return bool(SOUNDTRACK.search(album or ""))


def _cover_cut(rows: list, album: str = "", title: str = ""):
    """Which copy of a song the cover comes from: not a compilation (a soundtrack is fine), the
    album named, the untagged title, then the earliest album, then Apple's order. A compilation
    named by a YouTube Music row ("Workout playlist 2020") does not win over the artist's own."""
    if not rows:
        return None

    want, named = _album_of(album), _norm(title)

    return min(rows, key=lambda r: (r[0][0],
                                    0 if _home(r[1], title) else 1,
                                    1 if r[1].get("_compilation") and not soundtrack(r[1].get("albumName") or "") else 0,
                                    0 if want and _album_of(r[1].get("albumName") or "") == want else 1,
                                    0 if named and _norm(r[1].get("name") or "") == named else 1,
                                    str(r[1].get("_album_date") or r[1].get("releaseDate") or "9999"),
                                    r[2]))[1]


def _apple_card(at: dict | None, meta: dict) -> dict:
    """The catalogue's description of a track for a player with none; `sure`
    says whether the match had more than a title."""
    if not at:
        return {}

    rating = str(at.get("contentRating") or "")
    ours = (meta.get("artist") or "").strip()
    _lead, anyone = _same_artist(str(at.get("artistName") or ""), ours)
    want = float(meta.get("length") or 0)
    secs = float(at.get("durationInMillis") or 0) / 1000.0

    return {
        "sure": bool((ours and anyone) or (want > 0 and secs > 0
                                           and abs(secs - want) <= NEAR)),
        "title": str(at.get("name") or ""),
        "artist": str(at.get("artistName") or ""),
        "artists": list(at.get("_artists") or []),
        "album": str(at.get("albumName") or ""),
        # a various-artists set that is not the song's home: "own" and "sets" say what is past it (_past_sets)
        "compilation": bool(at.get("_compilation")) and not soundtrack(str(at.get("albumName") or ""))
        and not _home(at, str(meta.get("title") or "")),
        "art": apple_art(at.get("artwork") or {}),
        "length": float(at.get("durationInMillis") or 0) / 1000.0,
        "explicit": True if rating == "explicit" else False if rating else None,
    }


def apple_card(meta: dict) -> dict:
    """Apple Music's cover, album and rating for this track, or {}."""
    return dict(apple_song(meta).get("card") or {})


def apple_isrcs(meta: dict) -> list[str]:
    """The ISRCs Apple Music has for this track, best match first."""
    return list(apple_song(meta).get("isrcs") or [])


def apple_writers(meta: dict) -> list[str]:
    """Apple Music's songwriter credit (the publishing names), one name each."""
    return list(apple_song(meta).get("writers") or [])
