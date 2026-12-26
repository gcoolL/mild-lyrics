"""Apple Music's own record of an album, for the album page: the artwork's colours, the editorial
note, the genre, the full release day, the label and copyright, and the motion cover some albums
have (From Zero, Meteora: a short looping video in place of the still), and each song's credit
line ("Post Malone & Swae Lee", "Enemies (feat. DaBaby)"), which Deezer's album list lacks. Found by UPC when the
catalogue in use gives one, else by name and artist; asked through lyric_sources' catalogue token.
"""

from __future__ import annotations

import re
import urllib.parse

import lyric_sources as LS
import stream_source as SS

TAGS = re.compile(r"<[^>]+>")
EDITION = re.compile(r"\s*[\(\[][^)\]]*[\)\]]")


def _plain(s: str) -> str:
    """Editorial text without its markup ("<i>Abbey Road</i> uses...")."""
    return re.sub(r"\s+", " ", TAGS.sub("", s or "")).strip()


def _key(s: str) -> str:
    """A name to compare, its edition kept (SS.norm drops what is in brackets)."""
    return re.sub(r"[^\w]+", " ", re.sub(r"['’‘ʼ`]", "", (s or "").casefold())).strip()


def _colour(hex_: str) -> str:
    return "#" + hex_ if hex_ and not hex_.startswith("#") else hex_ or ""


def shape(at: dict, aid: str = "") -> dict:
    """One catalogue album's attributes as the page reads them."""
    art = at.get("artwork") or {}
    notes = at.get("editorialNotes") or {}
    ev = at.get("editorialVideo") or {}
    motion = ((ev.get("motionDetailSquare") or ev.get("motionSquareVideo1x1") or {}).get("video") or "")
    genres = [g for g in at.get("genreNames") or [] if g and g != "Music"]

    return {"id": aid, "name": at.get("name", ""), "artist": at.get("artistName", ""),
            "bg": _colour(art.get("bgColor", "")), "text1": _colour(art.get("textColor1", "")),
            "text2": _colour(art.get("textColor2", "")),
            "notes": _plain(notes.get("short", "")), "notes_long": SS.apple_text(notes.get("standard", "")),
            "genre": genres[0] if genres else "", "date": at.get("releaseDate", ""),
            "label": at.get("recordLabel", ""), "copyright": at.get("copyright", ""),
            "tracks": int(at.get("trackCount") or 0), "motion": motion, "url": at.get("url", ""),
            "art": LS.apple_art(art), "set": bool(at.get("isCompilation"))}


def _pick(rows: list, name: str, artist: str) -> tuple[dict | None, bool]:
    """The search row that is this album: its artist, then the same name, edition and all,
    before the same name without its edition ("From Zero" for "From Zero (Deluxe Edition)")."""
    want, plain, who = _key(name), _key(EDITION.sub("", name)), SS.norm(artist)
    best, rank = None, 0

    for r in rows:
        at = (r or {}).get("attributes") or {}

        if who and who not in SS.norm(at.get("artistName", "")):
            continue

        got, got_plain = _key(at.get("name", "")), _key(EDITION.sub("", at.get("name", "")))
        k = 3 if got == want else 2 if got == plain else 1 if got_plain == plain else 0

        if k > rank:
            best, rank = r, k

    return best, rank >= 2


def find(name: str, artist: str, upc: str = "") -> dict | None:
    """The album's record ("exact": False when only another edition was found), or None when
    Apple Music has no album by that name and artist."""
    token = LS._apple_token()

    if not token:
        raise RuntimeError("no Apple Music key")            # asked again next session

    # The UPC's album first, but only as one candidate: Deezer's deluxe From Zero has a UPC
    # Apple files under the plain edition. Its name decides, as a search row's does.
    rows: list = []

    if upc:
        got = LS._amp(token, f"albums?filter[upc]={urllib.parse.quote(upc)}")

        rows += (got or {}).get("data") or []

    row, exact = _pick(rows, name, artist) if rows else (None, False)

    if (row is None or not exact) and name:
        q = urllib.parse.urlencode({"term": f"{artist} {EDITION.sub('', name)}".strip(), "types": "albums",
                                    "limit": 25})
        got = LS._amp(token, f"search?{q}")

        if got is None:
            got = LS._amp(LS._apple_token(stale=token), f"search?{q}")

            if got is None and row is None:
                raise RuntimeError("Apple Music search failed")

        rows += (((got or {}).get("results") or {}).get("albums") or {}).get("data") or []

        row, exact = _pick(rows, name, artist)

    if row is None:
        return None

    full = LS._amp(token, f"albums/{row['id']}?extend=editorialVideo")
    rows = (full or {}).get("data") or []
    at = (rows[0] if rows else row).get("attributes") or {}
    songs = [{"disc": int(t.get("discNumber") or 0), "no": int(t.get("trackNumber") or 0),
              "name": t.get("name", ""), "artist": t.get("artistName", ""),
              "ms": int(t.get("durationInMillis") or 0), "isrc": t.get("isrc", "")}
             for t in (((((rows[0] if rows else {}).get("relationships") or {}).get("tracks") or {}).get("data"))
                       or []) for t in [t.get("attributes") or {}]]

    # Another edition ("Abbey Road (2019 Mix)" for "(Remastered)"): its colours, note and genre
    # fit; its day, label and copyright are that edition's own.
    return dict(shape(at, str(row.get("id", ""))), exact=exact, songs=songs)


VARIOUS = "Various Artists"


def whole(name: str, artist: str = "") -> dict | None:
    """The album as its page reads one, for an album the catalogue in use has not got (Deezer lacks many
    compilations): its songs known by name alone. None when Apple has none by that very name."""
    for who in dict.fromkeys([artist, VARIOUS] if artist else [VARIOUS, ""]):
        rec = find(name, who)

        if rec is None or not rec["exact"] or not rec["songs"]:
            continue

        return {"name": rec["name"], "art": rec["art"], "artists": [{"name": rec["artist"], "uri": ""}],
                "date": rec["date"], "year": rec["date"][:4], "genre": rec["genre"], "label": rec["label"],
                "type": "compilation" if rec["set"] else "album",
                "tracks": [{"kind": "track", "name": s["name"], "sub": s["artist"], "ms": s["ms"], "isrc": s["isrc"],
                            "disc": s["disc"], "no": s["no"], "album": rec["name"], "art": rec["art"],
                            "artists": [{"name": s["artist"], "uri": ""}]} for s in rec["songs"]]}

    return None
