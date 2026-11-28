"""Every release a song is on (its single, albums and EPs), merged from MusicBrainz,
Deezer and Apple Music. Notes: docs/notes/mild-lyrics/releases.md."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

LENGTH_SLACK = 4.0          # seconds a copy may differ from the song and still be it
SCORE = 90                  # MusicBrainz's match score a search hit needs
RECORDINGS = 2              # recordings read for their releases
SKIP_KINDS = {"compilation", "live", "remix", "dj-mix", "mixtape/street", "demo", "interview", "audiobook"}
RANK = {"album": 0, "ep": 1, "single": 2}
CAA = "https://coverartarchive.org/release-group/{}/front-500"
SUFFIX = re.compile(r"\s+-\s+(single|ep)\s*$", re.I)


def key(name: str) -> str:
    """A release's name to compare across catalogues: " - Single" and feat clauses off, editions kept."""
    import stream_source as SS
    return SS._song_title_key(SUFFIX.sub("", name or ""))


def kind_of(name: str, given: str = "") -> str:
    """album, ep or single, from the catalogue's word or Apple's " - Single" name."""
    m = SUFFIX.search(name or "")
    k = (given or (m.group(1) if m else "album")).lower()
    return k if k in RANK else "album"


def _add(out: dict, name: str, kind: str, year: str, art: str = "", uri: str = "", art_rank: int = 9) -> None:
    k = key(name)
    if not k:
        return
    have = out.get(k)
    if have is None:
        out[k] = {"name": SUFFIX.sub("", name).strip(), "type": kind, "year": year, "art": art, "uri": uri,
                  "_ar": art_rank if art else 9, "_ud": year if uri else ""}
        return
    if RANK[kind] < RANK[have["type"]]:
        have["type"] = kind                    # an EP Apple calls "X - EP" and MusicBrainz calls an album: album
    older = bool(year) and (not have["year"] or year < have["year"])
    if older:
        have["year"] = year
    first = uri and (not have["uri"] or bool(year) and year < have["_ud"])
    if first:
        have["uri"], have["_ud"] = uri, year   # Deezer's three "Dracula" singles: the first one out
    if art and (art_rank < have["_ar"] or first and art_rank == have["_ar"]):
        have["art"], have["_ar"] = art, art_rank


def musicbrainz(title: str, artist: str, isrc: str, length: float, out: dict, mb) -> None:
    """Release groups of the song's recordings (by its ISRC, else a close search)."""
    ids = []
    if isrc:
        ids = [r["id"] for r in (mb(f"isrc/{urllib.parse.quote(isrc)}?fmt=json").get("recordings") or [])
               if r.get("id")]
    if not ids and title:
        q = f'recording:"{_q(title)}"' + (f' AND artist:"{_q(artist)}"' if artist else "")
        for r in mb(f"recording?query={urllib.parse.quote(q)}&limit=8&fmt=json").get("recordings") or []:
            secs = (r.get("length") or 0) / 1000.0
            if int(r.get("score") or 0) >= SCORE and not r.get("video") and \
                    not (length and secs and abs(secs - length) > LENGTH_SLACK):
                ids.append(r["id"])
    for rid in ids[:RECORDINGS]:
        rec = mb(f"recording/{rid}?inc=releases+release-groups&fmt=json")
        for rel in rec.get("releases") or []:
            rg = rel.get("release-group") or {}
            kind = (rg.get("primary-type") or "").lower()
            if rel.get("status", "Official") != "Official" or kind not in RANK or not rg.get("id"):
                continue
            if {s.lower() for s in rg.get("secondary-types") or []} & SKIP_KINDS:
                continue
            _add(out, rg.get("title") or rel.get("title") or "", kind, rel.get("date") or "",
                 CAA.format(rg["id"]), art_rank=3)


def deezer(title: str, artist: str, out: dict, get) -> None:
    """The lead artist's own releases on Deezer: covers and pages for the ones already found,
    and the single named after the song (MusicBrainz often lacks it)."""
    import stream_source as SS
    if not artist:
        return
    got = get(f"{SS.DZ}/search/artist?q={urllib.parse.quote(artist)}&limit=5")
    a = SS.best_artist([SS._dz_artist(x) for x in got.get("data") or [] if x.get("id")], artist)
    if a is None:
        return
    want = key(title)
    for x in get(f"{SS.DZ}/artist/{SS._id(a['uri'])}/albums?limit=100").get("data") or []:
        k, kind = key(x.get("title", "")), kind_of(x.get("title", ""), x.get("record_type", ""))
        if k in out or (k == want and kind in ("single", "ep")):
            _add(out, x.get("title", ""), kind, x.get("release_date") or "",
                 x.get("cover_xl") or x.get("cover_big") or "", f"deezer:album:{x['id']}" if x.get("id") else "",
                 art_rank=0)


def apple(title: str, artist: str, length: float, out: dict, get) -> None:
    """Apple Music's collections holding this song by this artist, one search."""
    import stream_source as SS
    q = urllib.parse.urlencode({"term": f"{artist} {title}".strip(), "entity": "song", "limit": 25})
    want, who = SS._song_title_key(title), SS.norm(artist)
    for r in get(f"https://itunes.apple.com/search?{q}").get("results") or []:
        if SS._song_title_key(r.get("trackName", "")) != want:
            continue
        if who and not SS._credited(who, r.get("artistName", "")):
            continue
        if r.get("collectionArtistName") and who and not SS._credited(who, r["collectionArtistName"]):
            continue                            # "Various Artists" sets
        secs = (r.get("trackTimeMillis") or 0) / 1000.0
        if length and secs and abs(secs - length) > LENGTH_SLACK:
            continue
        name = r.get("collectionName", "")
        art = (r.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
        _add(out, name, kind_of(name), "", art, art_rank=1)   # its releaseDate is the song's, not the set's


def _q(s: str) -> str:
    return s.replace("\\", " ").replace('"', " ").strip()


def _json(url: str) -> dict:
    import stream_source as SS
    if url.startswith(SS.DZ):
        return SS._get(url)
    req = urllib.request.Request(url, headers={"User-Agent": SS.UA})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def has_art(url: str) -> bool:
    """Whether the Cover Art Archive has this front cover (it answers a redirect when it does)."""
    class _No(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None
    try:
        urllib.request.build_opener(_No).open(urllib.request.Request(url, method="HEAD"), timeout=8)
        return True
    except urllib.error.HTTPError as e:
        return e.code in (301, 302, 303, 307, 308)
    except OSError:
        return False


def of(title: str, artist: str, isrc: str = "", length: float = 0.0, mb=None, get=None, art_ok=None) -> dict:
    """{"single": release | None, "albums": [release]}, a release being {name, type, year, art, uri};
    albums first, then EPs, oldest first. Raises only when every source failed."""
    import stream_source as SS
    mb, get, art_ok = mb or SS._mb, get or _json, art_ok or has_art
    out: dict = {}
    errors = 0
    for step in (lambda: musicbrainz(title, artist, isrc, length, out, mb),
                 lambda: apple(title, artist, length, out, get),
                 lambda: deezer(title, artist, out, get)):     # last: it fills in what the others found
        try:
            step()
        except Exception:                                      # noqa: BLE001  the others still answer
            errors += 1
    if errors == 3:
        raise OSError("no release source answered")
    want = key(title)
    rows = sorted(out.values(), key=lambda r: (RANK[r["type"]], r["year"] or "9999", r["name"]))
    for r in rows:
        r["year"] = r["year"][:4]               # whole days until now: Deezer's three "Dracula" singles, one year
        if r["_ar"] == 3 and not art_ok(r["art"]):
            r["art"] = ""
        r.pop("_ar", None)
        r.pop("_ud", None)
    singles = [r for r in rows if r["type"] == "single" or (r["type"] == "ep" and key(r["name"]) == want)]
    single = next((r for r in singles if key(r["name"]) == want), singles[0] if singles else None)
    return {"single": single, "albums": [r for r in rows if r not in singles]}
