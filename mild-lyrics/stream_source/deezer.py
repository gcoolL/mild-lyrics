"""A song looked up on Deezer: the search, and which of the answers is the song meant."""

from __future__ import annotations

import concurrent.futures as CF
import functools
import re
import time
import unicodedata
import urllib.parse

import lyric_sources as LS
from .web import _get, _laned, DURATION_SLACK, DZ, norm


def _dz_cover(*objs) -> str:
    """The cover of the first of `objs` (Deezer albums or tracks) that has one. A pre-release's own
    album object leaves cover_xl empty (Breaking Benjamin's Endless) but still names the image by
    its md5_image, which the CDN serves."""
    for o in objs:
        if isinstance(o, dict) and (o.get("cover_xl") or o.get("cover_big")):
            return o.get("cover_xl") or o.get("cover_big")

    for o in objs:
        md5 = o.get("md5_image") if isinstance(o, dict) else ""

        if md5 and re.fullmatch(r"[0-9a-f]{32}", md5) and o.get("type", "album") in ("album", "track"):
            return f"https://cdn-images.dzcdn.net/images/cover/{md5}/1000x1000-000000-80-0-0.jpg"

    return ""


def _dz_track(t: dict, album: dict | None = None) -> dict | None:
    """A Deezer track in the shape the pages take; `album` for a row that does not say its own."""
    if not isinstance(t, dict) or not t.get("id"):
        return None

    al = t.get("album") or album or {}
    ar = t.get("artist") or {}
    names = [c.get("name") for c in (t.get("contributors") or []) if c.get("name")] or [ar.get("name", "")]

    return {"uri": f"deezer:track:{t['id']}", "uid": "", "name": t.get("title") or "",
            "sub": ", ".join(n for n in names if n),
            "artists": [{"name": ar.get("name", ""), "uri": f"deezer:artist:{ar['id']}" if ar.get("id") else ""}],
            "album": al.get("title", ""), "album_uri": f"deezer:album:{al['id']}" if al.get("id") else "",
            "art": _dz_cover(al, t), "ms": int(t.get("duration") or 0) * 1000,
            "plays": int(t.get("rank") or 0), "isrc": t.get("isrc") or "", "kind": "track",
            "clean": t.get("explicit_content_lyrics") == 3,     # Deezer's 3: the edited (clean) cut
            "disc": int(t.get("disk_number") or 0), "no": int(t.get("track_position") or 0)}


def _dz_album(a: dict, artist: dict | None = None) -> dict:
    ar = a.get("artist") or artist or {}
    day = a.get("release_date") or ""
    year = day[:4]

    return {"uri": f"deezer:album:{a['id']}", "kind": "album", "name": a.get("title", ""),
            "sub": ar.get("name", "") + (f" · {year}" if year and ar.get("name") else year), "year": year,
            "artists": [{"name": ar.get("name", ""), "uri": f"deezer:artist:{ar['id']}"}] if ar.get("id") else [],
            "art": _dz_cover(a), "type": (a.get("record_type") or "").lower(),
            "date": day, "count": int(a.get("nb_tracks") or 0),
            "release": f"{day}T00:00:00" if day > time.strftime("%Y-%m-%d") else ""}   # out at local midnight


def _dz_artist(a: dict) -> dict:
    out = {"uri": f"deezer:artist:{a['id']}", "kind": "artist", "name": a.get("name", ""), "sub": "Artist",
           "art": a.get("picture_xl") or a.get("picture_big") or "", "fans": int(a.get("nb_fan") or 0)}

    if a.get("nb_album") is not None:       # left out where Deezer did not say: unknown is not none
        out["n_albums"] = int(a.get("nb_album") or 0)

    return out


@functools.lru_cache(maxsize=1024)
def _dz_one(path: str) -> dict | None:
    try:
        got = _get(f"{DZ}/{path}")
    except OSError as e:
        if "no data" in str(e):
            return None

        raise

    if not isinstance(got, dict) or not got.get("id"):
        return None

    return _dz_album(got) if path.startswith("album/") else _dz_track(got)


def dz_kept(path: str) -> dict | None:
    """Deezer's track/<id>, track/isrc:<code> or album/upc:<code> as a row, None where it has none by that;
    kept, as each letter typed finds much the same ones again."""
    got = _dz_one(path)

    return dict(got) if got else None


def as_credited(artists: list, tracks: list) -> list:
    """The artists with their names in the case their own songs credit them in: Deezer's artist
    record says "SLAYR" where all its songs say "slayr". Only the case is ever changed."""
    said: dict = {}

    for t in tracks:
        for a in t.get("artists") or []:
            if a.get("uri") and a.get("name"):
                said.setdefault(a["uri"], []).append(a["name"])

    out = []

    for a in artists:
        names = said.get(a.get("uri")) or [a.get("name", "")]
        name = max(names, key=names.count)
        same = name != a.get("name") and name.casefold() == a.get("name", "").casefold()

        out.append(dict(a, name=name) if same else a)

    return out


def best_artist(artists: list, name: str):
    """The artist called `name`: spelt exactly that first, then the best-known of the names that only match
    without punctuation. An exact spelling with no albums of its own gives way to a better-known namesake
    that has some."""
    same = [a for a in artists if norm(a.get("name", "")) == norm(name)]

    if not same:
        return None

    pick = max(same, key=lambda a: (a.get("name", "").casefold() == (name or "").casefold(),
                                    int(a.get("fans") or 0)))

    if pick.get("n_albums") == 0:
        own = [a for a in same if a.get("n_albums") and int(a.get("fans") or 0) > int(pick.get("fans") or 0)]

        if own:
            return max(own, key=lambda a: int(a.get("fans") or 0))

    return pick


def spelt_like(hits: list, name: str, said):
    """The hit named `name`: spelt exactly, then differing in case or accents, then only without
    punctuation. YouTube Music's "Yves" came before "Yves!" for "Yves!", and norm() made them one."""

    def bare(s: str) -> str:
        s = unicodedata.normalize("NFKD", s or "").casefold()

        return " ".join("".join(ch for ch in s if not unicodedata.combining(ch)).split())

    for same in (lambda s: s == name, lambda s: bare(s) == bare(name), lambda s: norm(s) == norm(name)):
        got = next((h for h in hits if same(said(h))), None)

        if got is not None:
            return got

    return None


def _id(uri: str) -> str:
    return uri.rsplit(":", 1)[-1]


DZ_NOISE = re.compile(r"[\"“”]|…|\.{2,}|(?<!\S)-+(?!\S)")


def dz_query(q: str) -> str:
    """What Deezer is asked for a typed search: its parser reads quotes as a phrase, a lone dash as
    "not", and an ellipsis as a word, so "…a sign of the times..." matched Everything Suxxx alone."""
    q = re.sub(r"[’‘ʼ]", "'", q)

    return " ".join(DZ_NOISE.sub(" ", q).split()) or q


def dz_search(q: str, clean=lambda t, c: (t, c)) -> dict:
    """Deezer's answer for a typed search, with a label's own channel in place of its namesakes there
    (LABEL_CHANNELS): "NCS" led with a stranger's picture and background music."""
    whole = next((c for k, c in youtube.LABEL_CHANNELS.items() if norm(q) in (k, norm(c))), "")

    with CF.ThreadPoolExecutor(1) as ex:
        ask = ex.submit(_laned(youtube.yt_channel), youtube.CHANNEL + whole, clean) if whole else None
        got = _dz_search(q)

        try:
            chan = ask.result() if ask else {}
        except (OSError, ValueError):               # YouTube unreachable: Deezer's as it stands
            chan = {}

    named = {norm(whole)} | {k for k, c in youtube.LABEL_CHANNELS.items() if c == whole} if chan else set()
    fake = {a["uri"] for a in got["artists"] if norm(a.get("name", "")) in (named or youtube.LABEL_CHANNELS)}

    if chan:
        item = {k: chan[k] for k in ("uri", "kind", "name", "sub", "art", "tracks")}
        theirs = lambda r: any(a.get("uri") in fake for a in r.get("artists") or [])

        return dict(got, tracks=chan["tracks"] + [t for t in got["tracks"] if not theirs(t)],
                    albums=[a for a in got["albums"] if not theirs(a)], top=item["uri"], top_item=item,
                    artists=[item] + [a for a in got["artists"] if a["uri"] not in fake])

    for i, a in enumerate(got["artists"]):
        if a["uri"] in fake:                        # among others ("nc"): the label, not its namesake
            try:
                face = youtube.label_face(a["name"])
            except (OSError, ValueError):
                continue

            if face:
                got["artists"][i] = dict(a, **face)

                if got["top"] == a["uri"]:
                    got["top"] = face["uri"]

    return got


def _dz_search(q: str) -> dict:
    """Deezer's songs, artists and albums for a typed search (_put_together), and the songs Apple Music found
    the words in the lyrics of ("sung", LyricSearch.sung_in)."""
    apple = apple_search.ask_apple(q)
    q = dz_query(q)
    qq = urllib.parse.quote(q)

    with CF.ThreadPoolExecutor(3) as ex:
        get = _laned(_get)
        ft = ex.submit(get, f"{DZ}/search?q={qq}&limit=50")
        fa = ex.submit(get, f"{DZ}/search/artist?q={qq}&limit=25")
        fb = ex.submit(get, f"{DZ}/search/album?q={qq}&limit=25")
        tracks = [x for x in (_dz_track(t) for t in (ft.result().get("data") or [])) if x]
        artists = [_dz_artist(a) for a in (fa.result().get("data") or []) if a.get("id")]
        albums = [_dz_album(a) for a in (fb.result().get("data") or []) if a.get("id")]

    theirs = apple_search.answer_of(apple)

    got = _put_together(q, theirs, tracks, artists, albums)

    return dict(apple_search.in_apples_capitals(theirs, got), sung=apple_search.sung_of(theirs),
                sung_by=apple_search.sung_by(theirs, got))


def _put_together(q: str, theirs: dict | None, tracks: list, artists: list, albums: list) -> dict:
    """The rows with the one `q` names in front (`top`): in the order of `theirs`, Apple Music's answer
    (apple_search), else in Deezer's, which matches loosely."""
    led = apple_search.in_apples_order(q, theirs, tracks, artists, albums)

    if led is not None:
        tracks, artists, albums = _guests_of_twins(led["tracks"]), led["artists"], led["albums"]
    else:
        artists = as_credited(artists[:12], tracks)
        tracks = _plain_before_versions(q, _guests_of_twins(_half_name_hits(q, tracks[:25])))
        tracks, artists, albums = _those_meant(q, tracks, artists, albums[:12])

    top = ""
    named = best_artist(artists, q)
    genre = deezer_lists.genre_of(q)
    album = None if genre else _named_album(q, albums, tracks, artists, named)

    if album is not None and led is not None and led["top"].get("kind") == "track" \
            and led["top"]["artists"][0].get("uri") != album["artists"][0].get("uri"):
        album = None        # Apple's best is a song by someone else: "it starts with one", In the End's line

    got = None if album is None else _album_leads(album, tracks, artists, albums)

    if got is not None:
        return got

    if genre and (named is None or named.get("fans", 0) < deezer_lists.GENRE_OVER_FANS):
        got = deezer_lists.dz_genre(genre, q)

        if got["tracks"]:
            if len(got["artists"]) < 4:                 # too few of its own: the names Deezer found
                got["artists"] += [a for a in artists if a["uri"] not in got["uris"]]

            return {"tracks": got["tracks"] + [t for t in tracks if t["uri"] not in got["uris"]],
                    "artists": got["artists"], "albums": albums, "playlists": [], "top": got["uri"],
                    "top_item": got["item"]}

    if led is not None:
        best = led["top"]
        got = _album_leads(best, tracks, artists, albums) if best.get("kind") == "album" else None

        if best.get("kind") == "track" and _title_and_artist(q, tracks[:1]) is not None:
            tracks = _its_releases_with_it(q, tracks[0], tracks)

        return got or {"tracks": tracks, "artists": artists, "albums": albums, "playlists": [], "top": best["uri"]}

    if named is not None:
        top = named["uri"]

        if _theirs_mostly(tracks, named):
            tracks = _own_songs_first(tracks, named)
    elif tracks:
        said = _title_and_artist(q, tracks) or _catalogue_song(q, tracks)

        if said is not None:
            tracks = _its_releases_with_it(q, said, tracks)
            have = {a["uri"] for a in artists}
            artists = [dict(a, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(a['uri'])}/image?size=xl")
                       for a in said.get("artists") or [] if a.get("uri") and a["uri"] not in have] + artists
        else:
            tracks, artists = _title_points_to_artists(q, tracks, artists)

        top = tracks[0]["uri"]

    return {"tracks": tracks, "artists": artists, "albums": albums, "playlists": [], "top": top}


def _theirs_mostly(tracks: list, artist: dict | None) -> bool:
    """Whether a search was for `artist`: two of its first five songs are theirs, or a third of all (slayr
    had one of the first five)."""
    theirs = [any(a.get("uri") == artist["uri"] for a in t.get("artists") or []) for t in tracks] if artist else []

    return sum(theirs[:5]) >= 2 or 3 * sum(theirs) >= max(9, len(theirs))


def _those_meant(q: str, tracks: list, artists: list, albums: list) -> tuple[list, list, list]:
    """Deezer's own answer without what only looks like the words typed: "slayr" had Slayyyter's albums. A
    list with nothing in it that holds them stays whole ("tayler swfit"), and a label's answer (dz_search)."""
    if norm(q) in {norm(n) for kv in youtube.LABEL_CHANNELS.items() for n in kv}:
        return tracks, artists, albums

    named = best_artist(artists, q)
    whole = _theirs_mostly(tracks, named)

    def by(r: dict) -> set:
        return {a.get("uri") for a in r.get("artists") or []}

    said = [t for t in tracks if apple_search._row_answers(q, t, whole)]

    if whole:           # an artist called just that: theirs, and what holds the name in full
        tracks = [t for t in tracks if named["uri"] in by(t) or t in said]
        leads, on, guests = {named["uri"]}, set(), set()
    else:
        leads = set().union(*map(by, tracks[:5] + said))
        on = {t.get("album_uri") for t in tracks[:5] + said} - {"", None}
        guests = {norm(n) for t in tracks[:5] + said for n in t.get("sub", "").split(", ")}

    typed = f" {norm(q)} "
    sets = [a for a in albums if leads & by(a) or a["uri"] in on or apple_search._row_answers(q, a, whole)]
    faces = [a for a in artists if a["uri"] in leads or norm(a["name"]) in guests
             or apple_search.answers(q, a["name"], whole=whole) or f" {norm(a['name'])} " in typed]

    return tracks, apple_search._not_pairs(faces) or artists, sets or albums


def _its_releases_with_it(q: str, said: dict, tracks: list) -> list:
    """The song `q` names first, its other releases next: "v0yager - starset" led with the album's, the
    single 14th. One found by its styled spelling is asked for by its own ("voyager starset" had no single)."""
    by = (said.get("artists") or [{}])[0]
    k = (_song_title_key(said.get("name", "")), by.get("uri"))
    rest = [t for t in tracks if t["uri"] != said["uri"]]

    def same(t: dict) -> bool:
        return (_song_title_key(t.get("name", "")), (t.get("artists") or [{}])[0].get("uri")) == k

    also = [t for t in rest if same(t)]

    if k[0] not in _song_title_key(q):
        try:
            more = _get(f"{DZ}/search?limit=10&q=" + urllib.parse.quote(
                f'artist:"{by.get("name", "")}" track:"{said.get("name", "")}"')).get("data") or []
        except (OSError, ValueError):
            more = []

        have = {t["uri"] for t in tracks}

        also += [x for x in (_dz_track(r) for r in more) if x and x["uri"] not in have and same(x)]

    return [said] + also + [t for t in rest if t not in also]


def _album_base(name: str) -> tuple[str, bool]:
    """An album's title as _song_title_key, an edition tag dropped ("Hybrid Theory (Bonus Edition)"),
    and whether it had one."""
    m = VERSION_TAG.match(name or "")

    if m and (m.group(2) or m.group(3) or "").strip():
        return _song_title_key(m.group(1)), True

    return _song_title_key(name), False


def _fans_of(uri: str, artists: list) -> int:
    got = next((a for a in artists if a.get("uri") == uri), None)

    if got is not None and got.get("fans"):
        return int(got["fans"])

    try:
        return int(_get(f"{DZ}/artist/{_id(uri)}").get("nb_fan") or 0)
    except (OSError, ValueError):
        return 0


def _named_album(q: str, albums: list, tracks: list, artists: list, named) -> dict | None:
    """The album `q` names, by its title alone or with its artist's name, to lead the search. Not a single,
    not where a song by someone as known has that name, and not over an artist spelt exactly as typed who
    is at least as known (self-titled albums)."""
    qk = _song_title_key(q)

    if len(qk) < 3:
        return None

    hits = []

    for i, a in enumerate(albums):
        if a.get("type") == "single" or not a.get("artists"):
            continue

        key, edition = _album_base(a.get("name", ""))
        ak = _song_title_key(a["artists"][0].get("name", ""))

        if key and (qk == key or (ak and qk in (key + ak, ak + key))):
            hits.append((edition, i, a))

    if not hits:
        return None

    album = min(hits, key=lambda h: h[:2])[2]
    lead = album["artists"][0].get("uri", "")

    if named is not None and named.get("uri") == lead:
        return None                         # self-titled ("Weezer"): the artist, whose page has it

    fans = _fans_of(lead, artists)

    if named is not None and named.get("name", "").casefold() == q.strip().casefold() \
            and int(named.get("fans") or 0) >= fans:
        return None

    others = []

    for t in tracks[:5]:
        by = (t.get("artists") or [{}])[0].get("uri")

        if by and by != lead and by not in others and _song_title_key(t.get("name", "")) == qk:
            others.append(by)

    for by in others[:2]:                   # a song of that name by someone at least as known: "numb"
        if _fans_of(by, artists) >= fans:
            return None

    return album


def _one_song_release(album: dict, own: list) -> bool:
    """A release that is one song in several cuts, named for it: Gunna's "fukumean" EP is the song
    sped up, chopped 'n screwed, reversed and instrumental, and led "fukumean" with its most played cut."""
    base = _album_base(album.get("name", ""))[0]

    def root(name: str) -> str:
        name = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]", "", name, flags=re.I)
        m = VERSION_TAG.match(name)

        return _song_title_key(m.group(1) if m else name)

    return bool(base) and len(own) > 1 and all(root(t.get("name", "")) == base for t in own)


def _album_leads(album: dict, tracks: list, artists: list, albums: list) -> dict | None:
    """The search answered by an album: its songs most played first, then the album artist's, then
    the rest; the album artist first among the artists, its other editions after it. None for one
    song's cuts named for it, which the song itself answers."""
    lead = album["artists"][0]

    try:
        full = deezer_lists.dz_album(album["uri"])
        own = sorted(full.get("tracks") or [], key=lambda t: -t.get("plays", 0))
        item = dict(album, **{k: full[k] for k in ("tracks", "date", "type", "label") if full.get(k)})
    except Exception:                                        # noqa: BLE001
        own, item = [], album

    if _one_song_release(album, own):
        return None

    item["sub"] = " · ".join(x for x in (lead.get("name", ""), album.get("year") or (item.get("date") or "")[:4]) if x)
    have = {t["uri"] for t in own} | {_song_title_key(t.get("name", "")) for t in own}
    rest = [t for t in tracks if t["uri"] not in have and _song_title_key(t.get("name", "")) not in have]
    by = [t for t in rest if (t.get("artists") or [{}])[0].get("uri") == lead.get("uri")]
    rest = by + [t for t in rest if t not in by]
    a0 = next((a for a in artists if a.get("uri") == lead.get("uri")), None) or dict(
        lead, kind="artist", sub="Artist", art=f"{DZ}/artist/{_id(lead['uri'])}/image?size=xl")
    base = _album_base(album.get("name", ""))[0]
    seen = {(album.get("name", "").casefold(), lead.get("uri"))}
    kept = []

    for a in albums:                        # Deezer lists some releases twice, under two ids
        k = (a.get("name", "").casefold(), (a.get("artists") or [{}])[0].get("uri"))

        if a is not album and k not in seen:
            seen.add(k)
            kept.append(a)

    same = [a for a in kept if _album_base(a.get("name", ""))[0] == base
            and (a.get("artists") or [{}])[0].get("uri") == lead.get("uri")]

    return {"tracks": own + rest, "artists": [a0] + [a for a in artists if a.get("uri") != lead.get("uri")],
            "albums": [album] + same + [a for a in kept if a not in same],
            "playlists": [], "top": album["uri"], "top_item": item}


VERSION_TAG = re.compile(r"^(.*?\S)\s*(?:[\(\[]([^\)\]]*)[\)\]]|\s-\s(.*))$")

TWIN_READS = 12    # songs re-read per search to tell same-named versions apart


def _guests_of_twins(tracks: list) -> list:
    """Same title by the same lead: each re-read whole for its guests, which Deezer's search leaves out.
    Imagine Dragons' Take Me to the Beach came back four times, with Ado, Baker Boy, Jungeli and alone."""

    def key(t) -> tuple:
        return _song_title_key(t.get("name", "")), (t.get("artists") or [{}])[0].get("uri")

    cuts: dict = {}         # one recording's releases (the same ISRC) have the same guests: nothing to tell apart

    for t in tracks:
        cuts.setdefault(key(t), set()).add(t.get("isrc") or t["uri"])

    twins = [t for t in tracks if len(cuts[key(t)]) > 1][:TWIN_READS]

    if not twins:
        return tracks

    get = _laned(dz_kept)

    try:
        with CF.ThreadPoolExecutor(4) as ex:
            full = dict(zip((t["uri"] for t in twins), ex.map(lambda t: get(f"track/{_id(t['uri'])}"), twins)))
    except (OSError, ValueError):
        return tracks

    out = []

    for t in tracks:
        got = full.get(t["uri"])

        out.append(dict(t, sub=got["sub"]) if got and got["sub"] else t)

    return out


HALF_NAME_SKIP = {"the", "a", "an", "of", "and", "de", "la", "le", "el", "los", "las", "y", "x", "&"}


def _half_name_hits(q: str, tracks: list) -> list:
    """Rows Deezer matched on part of an artist's name alone, dropped when the whole query names something
    else. Kept: a name the query holds or that holds the query, a row with another typed word in it, a row
    whose missing words are another act, and every row when the query is no one thing."""
    qn = norm(q)
    qw = [w for w in qn.split() if w not in HALF_NAME_SKIP]

    if len(qw) < 2:
        return tracks

    def names(t) -> list:
        got = [a.get("name", "") for a in t.get("artists") or []] + (t.get("sub") or "").split(", ")

        return [norm(n) for n in got if n]

    def has(words: set, w: str, last: bool) -> bool:
        return w in words or (last and any(x.startswith(w) for x in words))

    def accidental(t) -> bool:
        hit = False

        for n in names(t):
            nw = set(n.split()) - HALF_NAME_SKIP
            inq = [w for i, w in enumerate(qw) if has(nw, w, i == len(qw) - 1)]

            if not inq:
                continue

            if nw <= set(qw) or len(inq) == len(qw):
                return False                        # the name is typed, or the query is (part of) the name

            hit = True

        if not hit:
            return False

        row = set(norm(t.get("name", "") + " " + t.get("album", "") + " " + " ".join(names(t))).split())
        left = [w for i, w in enumerate(qw) if not any(has(set(n.split()), w, i == len(qw) - 1) for n in names(t))]

        if " ".join(left) in acts:
            return False                            # two acts typed ("kendrick drake"): a guest Deezer left out

        return not any(has(row, w, i == len(left) - 1) for i, w in enumerate(left))

    acts = {" ".join(w for w in n.split() if w not in HALF_NAME_SKIP) for t in tracks for n in names(t)}
    odd = [accidental(t) for t in tracks]

    if not any(odd):
        return tracks

    key = _song_title_key(q)
    named = sum(1 for t, o in zip(tracks, odd) if not o and any(
        k.startswith(key) for k in (_song_title_key(t.get("name", "")), _song_title_key(t.get("album", "")))))

    if named < 2:
        return tracks

    return [t for t, o in zip(tracks, odd) if not o]


def _plain_before_versions(q: str, tracks: list) -> list:
    """A remix or other version nobody typed goes after the plain song by the same artist, and after
    its single, which joins it. Deezer put "Do It (Yves Remix)" before underscores' own "Do It" for
    "do it underscores", and "fukumean" had Gunna's single 7th, after its cuts and "umean"."""
    typed = set(re.findall(r"\w+", q.casefold()))

    def split(t) -> tuple:
        name = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]", "", t.get("name", ""), flags=re.I)
        m = VERSION_TAG.match(name)
        lead = (t.get("artists") or [{}])[0].get("uri")

        if m and not set(re.findall(r"\w+", (m.group(2) or m.group(3) or "").casefold())) <= typed:
            return _song_title_key(m.group(1)), lead, True

        return _song_title_key(name), lead, False

    keys = [split(t) for t in tracks]
    plain = {k[:2] for k in keys if not k[2]}
    first: dict = {}

    for i, k in enumerate(keys):
        if not k[2]:
            first.setdefault(k, i)

    def moved(i: int) -> bool:      # a version, or a release named for the song that other songs parted
        k = keys[i]                 # from it (compilations stay put)

        if k[2]:
            return k[:2] in plain

        return (_album_base(tracks[i].get("album", ""))[0] == k[0]
                and any(x[:2] != k[:2] for x in keys[first[k] + 1:i]))

    out = [t for i, t in enumerate(tracks) if not moved(i)]
    later = sorted(((t, keys[i]) for i, t in enumerate(tracks) if moved(i)), key=lambda p: p[1][2])

    for t, k in later:                      # its singles first, then its versions, each after the song
        at = next(i for i, x in enumerate(out) if split(x) == (k[0], k[1], False))

        while at + 1 < len(out) and split(out[at + 1])[:2] == k[:2]:
            at += 1

        out.insert(at + 1, t)

    return out


def _title_and_artist(q: str, tracks: list):
    """The song `q` names as its title and one of its artists, in either order, best played first.
    "without you the kid laroi" led with Descape's "Without You (The Kid Laroi Cover)". As spelt,
    else with a styled spelling undone: "voyager starset" is Starset's "v 0 y a g e r"."""
    for key in (_song_title_key, _loose_key):
        qk = key(q)
        best = None

        for t in tracks:
            name = key(t.get("name", ""))
            m = VERSION_TAG.match(t.get("name", ""))
            names = {name, key(m.group(1))} if m else {name}

            for a in t.get("artists") or []:
                ak = key(a.get("name", ""))

                if ak and any(n and qk in (n + ak, ak + n) for n in names):
                    if best is None or t.get("plays", 0) > best.get("plays", 0):
                        best = t

                    break

        if best is not None:
            return best

    return None


CATALOGUE_RELEASES = 30   # releases read when a typed song is missing from Deezer's search


def _catalogue_song(q: str, tracks: list):
    """The song `q` names by an artist among the hits, read off that artist's releases: Deezer's
    index can miss a song outright ("lost al3jandro" found Loca; Lost is on Bury Me with My Gold)."""
    words = norm(q).split()
    seen = set()

    for t in tracks[:10]:
        ar = (t.get("artists") or [{}])[0]
        aw = norm(ar.get("name", "")).split()

        if not ar.get("uri") or ar["uri"] in seen or not aw or len(aw) >= len(words):
            continue

        seen.add(ar["uri"])
        if words[-len(aw):] == aw:
            rest = words[:-len(aw)]
        elif words[:len(aw)] == aw:
            rest = words[len(aw):]
        else:
            continue

        want = _loose_key(" ".join(rest))                   # "voyager" is "v 0 y a g e r"

        if any(want in (_loose_key(x.get("name", "")), _loose_key(x.get("album", "")))
               for x in tracks if (x.get("artists") or [{}])[0].get("uri") == ar["uri"]):
            continue        # the index has it, or the words name one of its albums: nothing to look for

        try:
            albums = (_get(f"{DZ}/artist/{_id(ar['uri'])}/albums?limit=100").get("data") or [])
            albums = [a for a in albums if a.get("id")][:CATALOGUE_RELEASES]
            get = _laned(_get)

            with CF.ThreadPoolExecutor(4) as ex:
                lists = list(ex.map(lambda a: (a, get(f"{DZ}/album/{a['id']}/tracks?limit=100")), albums))
        except (OSError, ValueError):
            continue

        hits = []

        for a, got in lists:
            for x in got.get("data") or []:
                m = VERSION_TAG.match(x.get("title", ""))

                if _loose_key(x.get("title", "")) == want:
                    hits.append((0, -int(x.get("rank") or 0), x, a))
                elif m and _loose_key(m.group(1)) == want:
                    hits.append((1, -int(x.get("rank") or 0), x, a))

        if hits:
            _, _, x, a = min(hits, key=lambda h: h[:2])

            return _dz_track(x, a)

    return None


TITLE_ARTISTS = 2     # a name matched by songs of at most this many lead artists is one song's


def _title_points_to_artists(q: str, tracks: list, artists: list) -> tuple[list, list]:
    """A search that is one song's name ("nastywerk": "NASTYWERKKKK!" by femtanyl & ISSBROKIE):
    that song, then its artists' top songs, before the songs that only share a word with it.
    Only where few artists have a song called that, so "believer" is left alone."""
    qk = _song_title_key(q)

    if len(qk) < 4:
        return tracks, artists

    def close(t) -> bool:
        k = _song_title_key(t.get("name", ""))

        return k.startswith(qk) and len(qk) >= 0.6 * len(k)     # all that was typed, and most of the name

    hits = sorted((t for t in tracks if close(t)), key=lambda t: -t.get("plays", 0))
    leads = {(t.get("artists") or [{}])[0].get("uri") for t in hits}

    if not hits or len(leads) > TITLE_ARTISTS:
        return tracks, artists

    anchor = hits[0]

    try:
        full = _get(f"{DZ}/track/{_id(anchor['uri'])}")
        credited = [_dz_artist(c) for c in full.get("contributors") or [] if c.get("id")]
    except Exception:                                        # noqa: BLE001
        credited = []

    credited = credited or [dict(a, kind="artist", sub="Artist") for a in anchor.get("artists") or [] if a.get("uri")]
    lists = []

    for a in credited[:3]:
        try:
            lists.append(deezer_lists.dz_top(a["uri"])["tracks"])
        except Exception:                                    # noqa: BLE001
            pass

    more = [x[i] for i in range(max([len(x) for x in lists] or [0])) for x in lists if i < len(x)]
    out, seen = [], set()

    for t in hits + more + tracks:
        k = (_song_title_key(t.get("name", "")), (t.get("artists") or [{}])[0].get("uri"))

        if t["uri"] not in seen and k not in seen:
            seen |= {t["uri"], k}
            out.append(t)

    have = {a["uri"] for a in credited}

    return out, credited + [a for a in artists if a.get("uri") not in have]


def _own_songs_first(tracks: list, artist: dict) -> list:
    """A search for an artist: their own songs first, by Apple Music's top songs, then the rest
    as Deezer had them. Deezer ranked "harvest sky" (Oklou's, underscores featured) first."""
    try:
        order = artist_looks.apple_top_songs(artist.get("name", ""))
    except Exception:                                        # noqa: BLE001
        order = []

    at = {t: i for i, t in reversed(list(enumerate(order)))}
    own, seen = [], set()

    for t in tracks:
        k = _song_title_key(t.get("name", ""))

        if (t.get("artists") or [{}])[0].get("uri") == artist["uri"] and k not in seen:
            seen.add(k)                  # another release of a title already led with goes with the rest
            own.append(t)

    own.sort(key=lambda t: at.get(_song_title_key(t.get("name", "")), len(at)))   # stable: Deezer's otherwise

    ids = {id(t) for t in own}

    return own + [t for t in tracks if id(t) not in ids]


def _song_title_key(title: str) -> str:
    """A title to compare across catalogues: a feat clause dropped, a remix or version kept."""
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]|\s+(?:feat|ft)\.?\s.*$", "",
               title or "", flags=re.I)

    return re.sub(r"[\W_]+", "", t.casefold())


_LEET = str.maketrans("013457", "oieast")


def _loose_key(title: str) -> str:
    """_song_title_key with a styled spelling undone, digits read as the letters they stand for: "v 0 y a g e r"
    is voyager. Tried after the plain key across artists, and alone within one artist's own releases."""
    return _song_title_key(title).translate(_LEET)


def _match_rows(rows: list, title: str, artist: str, ms: float, album: str = "") -> str:
    """The search row that is this song: by ISRC, or by name and first artist, within DURATION_SLACK.
    Of those, ISRC rows first, then the song's own album before a compilation carrying the same
    recording -- 1-800-273-8255 came back on a Various Artists album before Logic's."""
    want_t, want_a, want_al = norm(title), norm(artist.split(",")[0]), norm(album)
    best = None

    for n, r in enumerate(rows):
        tid = (r.get("uri") or "").rsplit(":", 1)[-1]

        if not tid or not (r.get("uri") or "").startswith("spotify:track:"):
            continue

        if ms and r.get("ms") and abs(r["ms"] - ms) > DURATION_SLACK * 1000:
            continue

        if not r.get("isrc") and not (norm(r.get("name", "")) == want_t and want_a in norm(r.get("sub", ""))):
            continue

        other_album = bool(want_al) and norm(r.get("album", "")) != want_al
        rank = (not r.get("isrc"), bool(r.get("compilation")) and not LS.soundtrack(r.get("album", "")), other_album, n)

        if best is None or rank < best[0]:
            best = (rank, tid)

    return best[1] if best else ""


def deezer_row(t: dict) -> dict:
    """Deezer's row for this recording, by title, artist and length, in Deezer's order (the
    artist's own album before a compilation); {} when no song there is it."""
    title, artist, ms = norm(t.get("title") or ""), norm((t.get("artist") or "").split(",")[0]), t.get("ms") or 0
    q = urllib.parse.quote(f'artist:"{(t.get("artist") or "").split(",")[0]}" track:"{t.get("title") or ""}"')

    for r in _get(f"{DZ}/search?limit=10&q={q}").get("data") or []:
        if norm(r.get("title") or "") == title \
                and artist in norm((r.get("artist") or {}).get("name", "")) \
                and ms and abs(float(r.get("duration") or 0) * 1000 - ms) <= 2000:
            return r

    return {}


# Imported last: what is in there builds on this file.
from . import apple_search, artist_looks, deezer_lists, youtube  # noqa: E402
