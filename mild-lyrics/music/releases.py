"""Every release a song is on (its single, albums and EPs), merged from MusicBrainz,
Deezer and Apple Music. Notes: docs/notes/mild-lyrics/music/releases.md."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LENGTH_SLACK = 4.0          # seconds a copy may differ from the song and still be it
SCORE = 90                  # MusicBrainz's match score a search hit needs
RECORDINGS = 4              # recordings read for their releases
LINKED = 25                 # releases MusicBrainz lists with a recording; one with as many is read in pages
PAGES = 3                   # of 100 releases each, read of such a recording
SKIP_KINDS = {"compilation", "live", "remix", "dj-mix", "mixtape/street", "demo", "interview", "audiobook"}
RANK = {"album": 0, "ep": 1, "single": 2}
SAID = ("compilation", "soundtrack", "live", "remix")       # what a further release is called, before "album"
CAA = "https://coverartarchive.org/release-group/{}/front-500"
SUFFIX = re.compile(r"\s+-\s+(single|ep)\s*$", re.I)


def key(name: str) -> str:
    """A release's name to compare across catalogues: " - Single" and feat clauses off, editions kept."""
    import stream_source as SS

    return SS._song_title_key(SUFFIX.sub("", name or ""))


def guests(title: str, artists=()) -> frozenset:
    """Who a song or release has on as a guest: its title's "(feat. X)" and any artist after the lead."""
    import stream_source as SS

    out = set(SS._feat_credits(title or ""))

    for a in artists or ():
        out |= SS._credits(a)

    return frozenset(out)


def named_for(name: str, title: str) -> bool:
    """Whether a single is this song's own: named after it, alone or as half of a double A-side.
    High Voltage is only a B-side of One Step Closer's CD, which is not its single."""
    import stream_source as SS

    bare = re.sub(r"\s*[(\[][^()\[\]]*[)\]]\s*$|\s+-\s+.*$", "", title or "")     # "(From ...)", "- Remastered 2024"
    want = {key(title)} | ({key(bare)} if SS.versions(title) == SS.versions(bare) else set())

    return any(k and k in want for k in map(key, [name or "", *re.split(r"\s+/\s+", name or "")]))


def own_single(got: dict | None, title: str) -> dict | None:
    """An answer whose `single` is the song's own: one kept from before 2026-12-24 may hold another
    song's single, which moves to `more`."""
    s = (got or {}).get("single")

    if s and not named_for(s.get("name", ""), title):
        got["single"], got["more"] = None, [s, *(got.get("more") or [])]

    return got


def past_set(got: dict | None, title: str, album: str) -> dict | None:
    """The song's own release where `album` is a compilation that is not its artist's: its first album or
    EP, else its single. None where the album is no such set, or a film's or game's, or all there is."""
    import lyric_sources as LS

    k = key(album)

    if not k or LS.soundtrack(album) or LS.from_album(title) == LS._album_of(album) \
            or not any(r.get("others") and key(r["name"]) == k for r in (got or {}).get("more") or []):
        return None

    return next(iter(got.get("albums") or []), None) or got.get("single")


def fits(mine: frozenset, theirs, track: bool = False) -> bool:
    """Whether a copy with these guests is the same song: Barely Breathing on Blackout has none, its
    2024 single has Against The Current on. A copy naming guests the song lacks is the other one. A
    release named without any (an album says only its lead artist) may still hold it; a `track`
    (a recording, Apple's song) credits everyone on it, so one with none is the solo version."""
    theirs = frozenset(theirs)

    if not theirs:
        return not (track and mine)

    return bool(mine & theirs)


def kind_of(name: str, given: str = "") -> str:
    """album, ep or single, from the catalogue's word or Apple's " - Single" name."""
    m = SUFFIX.search(name or "")
    k = (given or (m.group(1) if m else "album")).lower()

    return k if k in RANK else "album"


def slot(name: str, kind: str) -> str:
    """Where a release is kept in of()'s merge: by name, a single apart from an album or EP of the
    same name (Popular Monster's 2019 single and its 2024 album were one, and the song a single)."""
    k = key(name)

    return k and (k + "|single" if kind == "single" else k)


def _add(out: dict, name: str, kind: str, year: str, art: str = "", uri: str = "", art_rank: int = 9,
         said: str = "", others: bool = False) -> None:
    """`others`: Apple says the release is not the song's artist's."""
    k = slot(name, kind)

    if not k:
        return

    have = out.get(k)

    if have is None:
        out[k] = {"name": SUFFIX.sub("", name).strip(), "type": kind, "year": year, "art": art, "uri": uri,
                  "_ar": art_rank if art else 9, "_ud": year if uri else "", **({"said": said} if said else {}),
                  **({"others": True} if others else {})}

        return

    if said:
        have.setdefault("said", said)

    if others:
        have["others"] = True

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


def musicbrainz(title: str, artist: str, isrc: str, length: float, out: dict, mb,
                mine: frozenset = frozenset(), more: dict | None = None) -> None:
    """Release groups of the song's recordings (by its ISRC, else a close search); compilations,
    live sets and the like go in `more`."""
    import stream_source as SS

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
                credit = [c.get("name", "") for c in r.get("artist-credit") or [] if isinstance(c, dict)]
                them = guests(r.get("title", ""), credit[1:]) - {SS.norm(artist)}

                if fits(mine, them, track=True):
                    ids.append(r["id"])

    for rid in ids[:RECORDINGS]:
        rels = mb(f"recording/{rid}?inc=releases+release-groups&fmt=json").get("releases") or []

        if len(rels) >= LINKED:
            rels = _all_releases(rid, mb) or rels

        for rel in rels:
            rg = rel.get("release-group") or {}
            kind = (rg.get("primary-type") or "").lower()

            if rel.get("status", "Official") != "Official" or kind not in RANK or not rg.get("id"):
                continue

            second = {s.lower() for s in rg.get("secondary-types") or []}

            if second & SKIP_KINDS:
                if more is not None:
                    _add(more, rg.get("title") or rel.get("title") or "", kind, rel.get("date") or "",
                         CAA.format(rg["id"]), art_rank=3, said=next((s for s in SAID if s in second), ""))

                continue

            _add(out, rg.get("title") or rel.get("title") or "", kind, rel.get("date") or "",
                 CAA.format(rg["id"]), art_rank=3)


def _all_releases(rid: str, mb) -> list:
    """Every official release of a recording, a page of 100 at a time."""
    out: list = []

    for n in range(PAGES):
        try:
            got = mb(f"release?recording={rid}&inc=release-groups&status=official&limit=100&offset={n * 100}&fmt=json")
        except Exception:                                      # noqa: BLE001  the pages read still stand
            break

        out += got.get("releases") or []
        if len(out) >= int(got.get("release-count") or 0):
            break

    return out


def _deezer_songs(title: str, artist: str, get) -> list:
    """Deezer's song rows for a title and artist, by its field search, else a plain one."""
    import stream_source as SS

    for q in (f'artist:"{_q(artist)}" track:"{_q(title)}"', f"{_q(artist)} {_q(title)}"):
        rows = get(f"{SS.DZ}/search/track?q={urllib.parse.quote(q)}&limit=100").get("data") or []

        if rows:
            return rows

    return []


def own_length(title: str, artist: str, get=None) -> float:
    """How long the song is on Deezer, in seconds, 0 when it lists none by that artist: a video's
    cut can be seconds off every release (Phone (Interlude), 112 s against 128)."""
    import stream_source as SS

    want, who = SS._song_title_key(title), SS.norm(artist)

    for t in _deezer_songs(title, artist, get or _json):
        if SS._song_title_key(t.get("title", "")) == want and SS._credited(who, (t.get("artist") or {}).get("name", "")):
            return float(t.get("duration") or 0)

    return 0.0


def _deezer_copies(title: str, artist: str, length: float, get, mine: frozenset) -> dict:
    """Deezer's albums with this song by this artist on them, {album id: album}. Its field search finds
    nothing for some artists (slayr) whose songs a plain one lists, so that is asked next."""
    import stream_source as SS

    want, who, out = SS._song_title_key(title), SS.norm(artist), {}

    for t in _deezer_songs(title, artist, get):
        alb, by = t.get("album") or {}, (t.get("artist") or {}).get("name", "")
        secs = float(t.get("duration") or 0)

        if alb.get("id") and SS._song_title_key(t.get("title", "")) == want and SS._credited(who, by) \
                and not (length and secs and abs(secs - length) > LENGTH_SLACK) \
                and fits(mine, guests(t.get("title", ""))):
            out.setdefault(alb["id"], alb)

    return out


def deezer(title: str, artist: str, out: dict, get, mine: frozenset = frozenset(), length: float = 0.0,
           more: dict | None = None) -> None:
    """The lead artist's own releases on Deezer: covers and pages for the ones already found, the
    others with the song on them, and the single named after the song (MusicBrainz often lacks it).
    Other artists' releases with it go in `more`."""
    import stream_source as SS

    if not artist:
        return

    got = get(f"{SS.DZ}/search/artist?q={urllib.parse.quote(artist)}&limit=5")
    a = SS.best_artist([SS._dz_artist(x) for x in got.get("data") or [] if x.get("id")], artist)

    if a is None:
        return

    want = key(title)
    copies: dict = {}

    if more is not None:
        try:
            copies = _deezer_copies(title, artist, length, get, mine)
        except Exception:                                      # noqa: BLE001  the artist's list still answers
            pass

    for x in get(f"{SS.DZ}/artist/{SS._id(a['uri'])}/albums?limit=100").get("data") or []:
        kind = kind_of(x.get("title", ""), x.get("record_type", ""))
        k = key(x.get("title", ""))
        on = copies.pop(x.get("id"), None) is not None
        to = out

        if on and kind == "single" and k != want or more and slot(x.get("title", ""), kind) in more:
            to = more                           # a single named after another song; a compilation of their own

        if on or to is more or slot(x.get("title", ""), kind) in out or (k == want and kind in ("single", "ep") and fits(mine, guests(x.get("title", "")))):
            _add(to, x.get("title", ""), kind, x.get("release_date") or "",
                 x.get("cover_xl") or x.get("cover_big") or "", f"deezer:album:{x['id']}" if x.get("id") else "",
                 art_rank=0)

    for i, x in copies.items():                 # not among the artist's own: a sampler, a soundtrack
        name = x.get("title", "")
        to = out if slot(name, "album") in out else more

        _add(to, name, "album", "", x.get("cover_xl") or x.get("cover_big") or "", f"deezer:album:{i}", art_rank=0)


def apple(title: str, artist: str, length: float, out: dict, get, days: list | None = None,
          mine: frozenset = frozenset(), genres: list | None = None, more: dict | None = None) -> None:
    """Apple Music's collections holding this song by this artist, one search; `days` gets the
    song's own release day from each hit named exactly as it is (not a re-recording's), `genres`
    its genre from each hit."""
    import stream_source as SS

    q = urllib.parse.urlencode({"term": f"{artist} {title}".strip(), "entity": "song", "limit": 25})
    want, who = SS._song_title_key(title), SS.norm(artist)

    for r in get(f"https://itunes.apple.com/search?{q}").get("results") or []:
        if SS._song_title_key(r.get("trackName", "")) != want:
            continue

        if who and not SS._credited(who, r.get("artistName", "")):
            continue

        if not fits(mine, guests(r.get("trackName", ""), [r.get("artistName", "")]) - {who}, track=True):
            continue                            # the feat. version of a song that has none, or the other way

        others = bool(r.get("collectionArtistName") and who and not SS._credited(who, r["collectionArtistName"]))

        if others and more is None:
            continue                            # "Various Artists" sets

        secs = (r.get("trackTimeMillis") or 0) / 1000.0

        if length and secs and abs(secs - length) > LENGTH_SLACK:
            continue

        name = r.get("collectionName", "")
        art = (r.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")

        if others:
            _add(more, name, kind_of(name), "", art, art_rank=1, said="compilation", others=True)
            continue

        _add(out, name, kind_of(name), "", art, art_rank=1)   # its releaseDate is the song's, not the set's
        if genres is not None and r.get("primaryGenreName"):
            genres.append(r["primaryGenreName"])

        if days is not None and (r.get("trackName") or "").casefold() == (title or "").casefold():
            days.append(str(r.get("releaseDate") or "")[:10])


DAY = re.compile(r"^\d{4}(-\d{2}(-\d{2})?)?$")


def first_day(days: list) -> str:
    """The earliest of these dates ("2003", "2003-03", "2003-03-25"); a whole day over a vaguer
    one in the same year or month, so "2003" and "2003-03-25" give the day."""
    ok = [d for d in days if d and DAY.match(d) and not d.startswith("0000")]

    return min(ok, key=lambda d: (d + "-99-99")[:10], default="")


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


def of(title: str, artist: str, isrc: str = "", length: float = 0.0, mb=None, get=None, art_ok=None,
       others=()) -> dict:
    """_of(), asked again with the song's length on Deezer when no release has it at `length`."""
    got = _of(title, artist, isrc, length, mb, get, art_ok, others)

    if not length or got["single"] or got["albums"] or got["more"]:
        return got

    try:
        real = own_length(title, artist, get)
    except Exception:                                          # noqa: BLE001  asked again next session
        return dict(got, partial=True)

    if not real or abs(real - length) <= LENGTH_SLACK:
        return got

    return _of(title, artist, isrc, real, mb, get, art_ok, others)


def _of(title: str, artist: str, isrc: str = "", length: float = 0.0, mb=None, get=None, art_ok=None,
        others=()) -> dict:
    """{"single": release | None, "albums": [release], "more": [release], "date": the song's first day out, "genre"},
    a release
    being {name, type, year, date, art, uri}; albums first, then EPs, oldest first; "more" is what else it is on (compilations, soundtracks, live
    sets, other singles), its `said` what kind. "date" is the
    earliest any of them or Apple's song gives (its single's, when that came first), "" when none
    says; "genre" Apple's for the song, else Deezer's for its single, "" when neither says. `others`: the song's artists after `artist`, its guests as its title's feat clause is;
    a release with other guests (or any, for a song with none) is another song's.
    "partial" when a source did not answer. Raises only when every source failed."""
    import stream_source as SS

    mb, get, art_ok = mb or SS._mb, get or _json, art_ok or has_art
    mine = guests(title, others) - {SS.norm(artist)}
    out: dict = {}
    more: dict = {}
    days: list = []
    genres: list = []
    errors = 0

    for step in (lambda: musicbrainz(title, artist, isrc, length, out, mb, mine, more),
                 lambda: apple(title, artist, length, out, get, days, mine, genres, more),
                 lambda: deezer(title, artist, out, get, mine, length, more)):     # last: it fills in what the others found
        try:
            step()
        except Exception:                                      # noqa: BLE001  the others still answer
            errors += 1

    if errors == 3:
        raise OSError("no release source answered")

    want = key(title)
    order = lambda r: (RANK[r["type"]], r["year"] or "9999", r["name"])      # noqa: E731
    rows = sorted(out.values(), key=order)
    further = sorted((r for k, r in more.items() if k not in out), key=order)
    unsure = list({r["art"] for r in [*rows, *further] if r["_ar"] == 3})

    if unsure:
        with ThreadPoolExecutor(6) as pool:     # one after another, a song on forty samplers took a minute
            there = dict(zip(unsure, pool.map(art_ok, unsure)))

    for r in [*rows, *further]:
        r["date"] = r["year"] if DAY.match(r["year"] or "") else ""     # the day, where its source gave one
        r["year"] = r["year"][:4]               # whole days until now: Deezer's three "Dracula" singles, one year

        if r["_ar"] == 3 and not there[r["art"]]:
            r["art"] = ""

        r.pop("_ar", None)
        r.pop("_ud", None)

    singles = [r for r in rows if (r["type"] == "single" or (r["type"] == "ep" and key(r["name"]) == want))
               and fits(mine, guests(r["name"]))]
    single = next((r for r in singles if key(r["name"]) == want),
                  next((r for r in singles if named_for(r["name"], title)), None))
    genre = genres[0] if genres else ""

    if not genre and single and (single.get("uri") or "").startswith("deezer:album:"):
        try:                                    # the single's own page on Deezer names its genre
            gs = (get(f"{SS.DZ}/album/{single['uri'].rsplit(':', 1)[1]}").get("genres") or {}).get("data") or []
            genre = (gs[0] or {}).get("name", "") if gs else ""
        except Exception:                                      # noqa: BLE001  the rest still stands
            pass

    return {"single": single, "albums": [r for r in rows if r not in singles],
            "more": [r for r in singles if r is not single] + further, **({"partial": True} if errors else {}),
            "date": first_day([r["date"] for r in rows] + days), "genre": genre}
