"""Every Spotify copy of a song, the ones search never shows included: region copies
(each track's "alternative" list in Spotify's own metadata), and each credited artist's whole
catalogue as Spotify's metadata lists it for every region. All through Spicetify in the
running Spotify, on the debug port, signed in as the user. No Qt here.
Notes: docs/notes/editor/versions/spotify_versions.md."""

from __future__ import annotations

import json
import re
import sys
import pathlib

B62 = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
SLACK_MS = 2000          # a copy this near the song's length is the same recording
MAX_TRACKS = 400         # track metadata read in one search (Espresso: 199 read, 7 s; at 80, 73 of 173 copies)
MAX_ALBUMS = 150         # releases read from each credited artist's catalogue
MAX_ARTISTS = 4          # credited artists searched for and whose catalogues are read
MAX_CODES = 4            # ISRCs whose every copy is listed
ALL_TRACKS = 3000        # with `everything`: tracks read at most (Espresso: about 200)
CHUNK = 48               # with `everything`: releases read between two looks at what is found
BATCH = 8                # asks in one page evaluation (each page call stays under the socket's 15 s)
ALBUM_BATCH = 24         # releases opened in one page evaluation, ALBUM_POOL at a time
ALBUM_POOL = 12
GENTLE_POOL = 4          # with `everything`: fewer at a time, so Spotify's own pages keep working

OTHER_CUT = re.compile(r"\b(sped[\s-]*up|speed[\s-]*up|slowed|reverb|nightcore|remix|mix|live|edit"
                       r"|acoustic|instrumental|karaoke|extended|version|ver|demo|remaster(?:ed)?"
                       r"|8d|bass[\s-]*boost(?:ed)?|clean|explicit|cover|piano|orchestral)\b", re.I)


def to_hex(b62: str) -> str:
    n = 0

    for c in b62:
        n = n * 62 + B62.index(c)

    return f"{n:032x}"


def to_b62(hexs: str) -> str:
    n = int(hexs, 16)
    out = ""

    for _ in range(22):
        n, r = divmod(n, 62)
        out = B62[r] + out

    return out


def track_id(uri_or_id: str) -> str:
    """A track's base62 id from an id, a spotify:track: uri or an open.spotify.com link."""
    m = re.search(r"(?:track[:/])?([0-9A-Za-z]{22})\b", uri_or_id or "")

    return m.group(1) if m else ""


# ------------------------------------------------------------------ the page
_PRE = r"""
  const S = window.Spicetify;
  if (!S || !S.CosmosAsync || !S.GraphQL) return {err: "spicetify"};
  const D = S.GraphQL.Definitions;
  const late = (p, ms) => Promise.race([p, new Promise(r => setTimeout(() => r(null), ms))]);
  const until = Date.now() + 12000;
  const pool = async (items, n, fn) => {
    const out = {}; let i = 0;
    const one = async () => {
      while (i < items.length && Date.now() < until) {
        const k = items[i++];
        try { out[k] = await late(fn(k), Math.max(500, until - Date.now())); }
        catch (e) { out[k] = {err: String(e && e.message || e)}; }
      }
    };
    await Promise.all(Array.from({length: n}, one));
    return out;
  };
  const names = a => (((a || {}).items) || []).map(x => (x.profile || {}).name).filter(Boolean);
  // Spotify's "too many requests" (429): wait and ask again, twice at most, inside the deadline
  const ask = async (def, vars) => {
    for (let n = 0; ; n++) {
      try { return await S.GraphQL.Request(def, vars); }
      catch (e) {
        if (!e || e.status !== 429 || n >= 2 || Date.now() + 3000 > until) throw e;
        await new Promise(r => setTimeout(r, 1500 * (n + 1)));
      }
    }
  };
"""

# GraphQL search (the search box's own, searchModalResults), each term: track and album uris.
JS_SEARCH = "(async () => {" + _PRE + r"""
  const terms = %s;
  return await pool(terms, 4, async q => {
    const r = await ask(D.searchModalResults,
      {searchTerm: q, offset: 0, limit: 30, numberOfTopResults: 30, includeAudiobooks: false,
       includePreReleases: false, includeLocalConcertsField: false, includeAuthors: false});
    const items = ((((r || {}).data || {}).searchV2 || {}).topResultsV2 || {}).itemsV2 || [];
    return items.map(w => (((w || {}).item || w || {}).data) || {})
      .filter(d => d.uri && (d.__typename === "Track" || d.__typename === "Album"))
      .map(d => [d.uri, d.name || ""]);
  });
})()"""

# The search page's own track list (searchTracks), paged: every copy an "isrc:" search has,
# compilations included (Counting Stars: 135 in two asks, where reading OneRepublic's 1232
# releases took 1200). Spotify loads its definition only with the search page, so it is
# made here from its hash (xpui-routes-search.js, 12-17).
SEARCH_TRACKS_HASH = "b02683192a98dde7966b5e6655a79eeb62713eab703eda9902c932818dd52751"
JS_TRACK_PAGES = "(async () => {" + _PRE + r"""
  const term = %s, most = %d;
  const def = D.searchTracks || new (D.searchModalResults.constructor)(
    "searchTracks", "query", %s, null);
  const out = [];
  let total = 0;
  // the first page's totalCount says 100 when there are more (135 on the next): pages are
  // asked while they come back full
  for (let off = 0; off < most && Date.now() < until; off += 100) {
    const r = await ask(def, {searchTerm: term, offset: off, limit: 100, numberOfTopResults: 20,
      includeAudiobooks: false, includePreReleases: false, includeAuthors: false});
    const t = (((r || {}).data || {}).searchV2 || {}).tracksV2 || {};
    total = Math.max(total, t.totalCount || 0);
    const items = t.items || [];
    for (const x of items) {
      const d = (x.item || {}).data || {};
      if (d.uri) out.push([d.uri, d.name || "", names(d.artists)]);
    }
    if (items.length < 100) break;
  }
  return {total, rows: out};
})()"""

# spclient metadata for track / album / artist gids in hex. It answers in protobuf whatever
# the Accept says (12-17), so the bytes come back as base64 for decode() here.
JS_META = "(async () => {" + _PRE + r"""
  const kind = %s, gids = %s;
  const tok = ((await S.Platform.AuthorizationAPI.getState()).token || {}).accessToken;
  return await pool(gids, 8, async g => {
    const r = await fetch("https://spclient.wg.spotify.com/metadata/4/" + kind + "/" + g
                          + "?market=from_token", {headers: {Authorization: "Bearer " + tok}});
    if (r.status !== 200) return {err: "HTTP " + r.status};
    const a = new Uint8Array(await r.arrayBuffer());
    let s = "";
    for (let i = 0; i < a.length; i += 8192) s += String.fromCharCode.apply(null, a.subarray(i, i + 8192));
    return btoa(s);
  });
})()"""

# GraphQL getAlbum: an album's tracks, names and all (the metadata gives only gids).
JS_ALBUMS = "(async () => {" + _PRE + r"""
  const uris = %s;
  return await pool(uris, %d, async u => {
    const r = await ask(D.getAlbum, {uri: u, locale: "", offset: 0, limit: 300});
    const a = ((r || {}).data || {}).albumUnion;
    if (!a || !a.name) return null;
    return {name: a.name, year: ((a.date || {}).isoString || "").slice(0, 4),
      tracks: (((a.tracksV2 || a.tracks || {}).items) || []).map(x => x.track || {}).filter(t => t.uri)
        .map(t => ({uri: t.uri, name: t.name || "", artists: names(t.artists),
                    ms: ((t.duration || {}).totalMilliseconds) || 0,
                    playable: !!((t.playability || {}).playable)}))};
  });
})()"""

JS_COUNTRY = ("(async () => { try { return ((await Spicetify.Platform.ProductStateAPI.getValues())"
              " || {}).country || \"\"; } catch (e) { return \"\"; } })()")

WHY = {"spicetify": "Spicetify isn't loaded in Spotify, so Spotify can't be asked"}


# ------------------------------------------------------------------ protobuf
# Field numbers of Spotify's metadata messages (librespot's metadata.proto, checked against
# live answers 12-17). Lengths, track numbers and dates are zigzag (sint32): 270770 is 2:15.
def _varint(b: bytes, i: int) -> tuple[int, int]:
    n = s = 0

    while True:
        x = b[i]

        i += 1
        n |= (x & 127) << s
        s += 7
        if x < 128:
            return n, i


def fields(b: bytes) -> dict:
    """field number -> list of values (ints, or bytes for length-delimited ones)."""
    out: dict = {}
    i = 0

    while i < len(b):
        k, i = _varint(b, i)
        f, w = k >> 3, k & 7

        if w == 0:
            v, i = _varint(b, i)
        elif w == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif w == 1:
            v, i = b[i:i + 8], i + 8
        elif w == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError(f"wire type {w}")

        out.setdefault(f, []).append(v)

    return out


def _zz(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _one(f: dict, n: int, default=None):
    v = f.get(n)

    return v[0] if v else default


def _text(f: dict, n: int) -> str:
    v = _one(f, n, b"")

    return v.decode("utf-8", "replace") if isinstance(v, bytes) else ""


def _gid(f: dict, n: int = 1) -> str:
    v = _one(f, n, b"")

    return v.hex() if isinstance(v, bytes) and len(v) == 16 else ""


def _restrictions(f: dict, n: int) -> list:
    out = []

    for r in f.get(n) or []:
        rf = fields(r)
        d = {}

        if 2 in rf:
            d["countries_allowed"] = _text(rf, 2)

        if 3 in rf:
            d["countries_forbidden"] = _text(rf, 3)

        out.append(d)

    return out


def _date(b) -> dict:
    df = fields(b) if isinstance(b, bytes) else {}

    return {k: _zz(_one(df, i, 0)) for k, i in (("year", 1), ("month", 2), ("day", 3)) if i in df}


def decode(kind: str, b: bytes) -> dict:
    """A track's, album's or artist's protobuf as the dict shape the rest reads. Some tracks
    come back as JSON in its place (Counting Stars 2tpWsVSb9UEmDRxAl1zhX1, 12-17): the same
    names, plain numbers, the copy in use as canonical_uri."""
    if b[:1] == b"{":
        d = json.loads(b.decode("utf-8"))
        d["canonical"] = d.get("canonical_uri") or d.get("canonical") or ""

        return d

    f = fields(b)
    out = {"gid": _gid(f), "name": _text(f, 2)}
    people = lambda n: [{"gid": _gid(af), "name": _text(af, 2)}          # noqa: E731
                        for af in (fields(x) for x in f.get(n) or [])]

    if kind == "track":
        al = fields(_one(f, 3, b""))

        out.update(
            album={"gid": _gid(al), "name": _text(al, 2), "type": _one(al, 4, 0),
                   "date": _date(_one(al, 6)),
                   "artist": [{"gid": _gid(af), "name": _text(af, 2)}
                              for af in (fields(x) for x in al.get(3) or [])]},
            artist=people(4), duration=_zz(_one(f, 7, 0)),
            external_id=[{"type": _text(e, 1), "id": _text(e, 2)}
                         for e in (fields(x) for x in f.get(10) or [])],
            restriction=_restrictions(f, 11),
            alternative=[{"gid": _gid(fields(x))} for x in f.get(13) or []],
            canonical=_text(f, 36))
    elif kind == "album":
        out.update(artist=people(3), type=_one(f, 4, 0), date=_date(_one(f, 6)),
                   restriction=_restrictions(f, 14), canonical=_text(f, 35),
                   disc=[{"track": [{"gid": _gid(fields(t))} for t in fields(d).get(3) or []]}
                         for d in f.get(11) or []])
    elif kind == "artist":
        for n, group in ((5, "album_group"), (6, "single_group"),
                         (7, "compilation_group"), (8, "appears_on_group")):
            out[group] = [{"album": [{"gid": _gid(fields(a))} for a in fields(g).get(1) or []]}
                          for g in f.get(n) or []]

    return out


# ------------------------------------------------------------------ reading
def _countries(restrictions) -> tuple[set, set]:
    """(allowed, forbidden) country codes from metadata `restriction` entries."""
    allowed, forbidden = set(), set()

    for r in restrictions or []:
        if not isinstance(r, dict):
            continue

        a, f = r.get("countries_allowed"), r.get("countries_forbidden")

        if a is not None:
            allowed |= {a[i:i + 2] for i in range(0, len(a), 2)}
            if not a:
                allowed.add("--")          # allowed nowhere

        if f:
            forbidden |= {f[i:i + 2] for i in range(0, len(f), 2)}

    return allowed, forbidden


def where(row: dict, country: str) -> str:
    """Where a copy plays, in a few words."""
    allowed, forbidden = row.get("allowed") or set(), row.get("forbidden") or set()
    allowed = allowed - {"--"}

    if row.get("allowed") and not allowed:
        return "plays nowhere"

    if allowed:
        here = country in allowed if country else None
        n = len(allowed)
        text = f"{n} region{'s' if n != 1 else ''}" if n > 3 else ", ".join(sorted(allowed))

        return text + ("" if here is None else (" (incl. here)" if here else " (not here)"))

    if forbidden:
        return f"everywhere but {len(forbidden)}" + (" (not here)" if country in forbidden else "")

    return "everywhere"


KINDS = {1: "album", 2: "single", 3: "compilation", 4: "ep"}   # protobuf's; JSON says it in words


def track_row(tid: str, m: dict) -> dict:
    """A track's metadata as a row."""
    album = m.get("album") or {}
    date = album.get("date") or {}
    isrcs = [str(x.get("id") or "").upper() for x in m.get("external_id") or []
             if isinstance(x, dict) and str(x.get("type") or "").lower() == "isrc"]
    allowed, forbidden = _countries(m.get("restriction"))

    return {"id": tid, "name": str(m.get("name") or ""),
            "artists": [str(a.get("name") or "") for a in m.get("artist") or [] if isinstance(a, dict)],
            "artist_ids": [to_b62(a["gid"]) for a in m.get("artist") or []
                           if isinstance(a, dict) and a.get("gid")],
            "ms": int(m.get("duration") or 0),
            "album": str(album.get("name") or ""), "year": str(date.get("year") or ""),
            "date": "%04d-%02d-%02d" % (int(date.get("year") or 9999), int(date.get("month") or 99),
                                        int(date.get("day") or 99)),
            "album_id": to_b62(album["gid"]) if album.get("gid") else "",
            "album_type": KINDS.get(album.get("type"), str(album.get("type") or "").lower()),
            "album_artists": [str(a.get("name") or "") for a in album.get("artist") or []
                              if isinstance(a, dict)],
            "isrcs": [x for x in isrcs if x], "allowed": allowed, "forbidden": forbidden,
            "alternatives": [to_b62(a["gid"]) for a in m.get("alternative") or []
                             if isinstance(a, dict) and a.get("gid")],
            # the copy Spotify plays in this one's place, where it is not this one itself
            "canonical": "" if track_id(str(m.get("canonical") or "")) == tid
            else track_id(str(m.get("canonical") or ""))}


def artist_albums(m: dict) -> list[str]:
    """Every release an artist's metadata lists, albums first, as base62 ids."""
    out = []

    for group in ("album_group", "single_group", "compilation_group", "appears_on_group"):
        for g in m.get(group) or []:
            for a in (g or {}).get("album") or []:
                if isinstance(a, dict) and a.get("gid"):
                    b = to_b62(a["gid"])

                    if b not in out:
                        out.append(b)

    return out


# ------------------------------------------------------------------ sorting
def _norm(s: str) -> str:
    import stream_source as SS

    return SS.norm(s) if hasattr(SS, "norm") else re.sub(r"\W+", " ", s.casefold()).strip()


def _key(title: str) -> str:
    import stream_source as SS

    return SS._song_title_key(title)


def _same_artist(theirs: list, artist: str) -> bool:
    if not artist.strip():
        return True

    import stream_source as SS

    mine = SS._credits(artist)

    return any(mine & SS._credits(a) for a in theirs) or any(
        _norm(artist) == _norm(a) for a in theirs)


def _names(artist: str) -> list[str]:
    """The credited names, lead first, at most MAX_ARTISTS."""
    return [n.strip() for n in (artist or "").split(",") if n.strip()][:MAX_ARTISTS]


def _guests(title: str, artists: list) -> frozenset:
    import stream_source as SS

    out = set(SS._feat_credits(title or ""))

    for a in (artists or [])[1:]:
        out |= SS._credits(a)

    return frozenset(out)


def _cut_words(title: str) -> set:
    return {w.lower().replace(" ", "").replace("-", "") for w in OTHER_CUT.findall(title or "")}


def related(row: dict, title: str, artist: str) -> bool:
    """Whether a copy is this song at all: its key holds the song's, credited to one of
    `artist`'s names ("A, B": either)."""
    k, there = _key(title), _key(row["name"])

    return bool(k) and k in there and _same_artist(row["artists"], artist)


def sort(rows: dict, title: str, artist: str, isrcs: set, ref_ms: int,
         linked: dict, country: str = "", searched: set = frozenset()) -> dict:
    """The copies in two lists: "same" (the recording the lyric fits) and "other" (other
    cuts of the song, each with what differs). `linked`: id -> the ids it is an
    alternative of (either way); `searched`: the ids search gave back."""
    mine_guests = _guests(title, [a.strip() for a in artist.split(",")])
    words = _cut_words(title)
    same, other = [], []
    is_same: dict = {}

    def judge(r: dict) -> tuple[bool, list]:
        """(same recording?, what differs). A shared ISRC settles it only where the length
        and the title's version words agree: Apple gives a song's other versions' codes too
        (Counting Stars: its 2023 Version's), and labels reuse codes."""
        shared = bool(isrcs and set(r["isrcs"]) & isrcs)

        if not shared and not related(r, title, artist):
            return False, []

        why = []
        extra = _cut_words(r["name"]) - words

        if extra:
            why.append(", ".join(sorted(extra)))

        added = _guests(r["name"], r["artists"]) - mine_guests

        if added:
            why.append("adds " + ", ".join(sorted(added)))

        if ref_ms and r["ms"] and abs(r["ms"] - ref_ms) > SLACK_MS:
            why.append(f"{(r['ms'] - ref_ms) / 1000:+.0f} s long")

        if _key(r["name"]) != _key(title) and not extra and not shared:
            why.append("another title")

        if shared and not extra and not any(w.endswith("s long") for w in why):
            return True, []

        return not why, why

    for tid, r in rows.items():
        ok, why = judge(r)
        is_same[tid] = (ok, why)

    # an alternative of a same-recording copy is that recording too (Spotify swaps them)
    changed = True

    while changed:
        changed = False

        for tid, links in linked.items():
            if tid in is_same and not is_same[tid][0] and any(
                    is_same.get(o, (False,))[0] for o in links):
                is_same[tid] = (True, ["region copy"])
                changed = True

    for tid, r in rows.items():
        ok, why = is_same[tid]

        if not ok and not why:
            continue                                    # not this song

        out = dict(r, where=where(r, country), hidden=tid not in searched,
                   why=[] if ok else why)

        (same if ok else other).append(out)

    order = lambda r: (r["hidden"], r["year"] or "9999", r["album"].casefold())   # noqa: E731

    return {"same": sorted(same, key=order), "other": sorted(other, key=order)}


# ------------------------------------------------------------------ asking
class Finder:
    """One search over the debug port. `say(text)` hears the progress."""

    def __init__(self, port: int = 9222, say=lambda _t: None) -> None:
        from media_controls import spotify_dom as SD

        try:
            self.cdp = SD.connect(port)
        except SystemExit as e:
            raise ConnectionError("Spotify's debug port isn't answering — is Spotify "
                                  "open (started by Mild Lyrics)?") from e
        except OSError as e:
            raise ConnectionError(f"Spotify's debug port {port} isn't answering "
                                  f"({e.__class__.__name__}) — is Spotify open?") from e

        self.say = say
        self.asks = 0
        self.log: list[str] = []

    def close(self) -> None:
        self.cdp.close()

    def _eval(self, js: str):
        self.asks += 1

        got = self.cdp.evaluate(js)

        if isinstance(got, dict) and got.get("err") in WHY:
            raise RuntimeError(WHY[got["err"]])

        return got or {}

    def country(self) -> str:
        try:
            return str(self.cdp.evaluate(JS_COUNTRY) or "")
        except Exception:                               # noqa: BLE001
            return ""

    def search(self, terms: list[str]) -> tuple[list[str], list[tuple]]:
        """(track ids, [(album id, album name)]) search gives for the terms."""
        got = self._eval(JS_SEARCH % json.dumps(terms))
        tracks, albums = [], []

        for t in terms:
            rows = got.get(t) if isinstance(got.get(t), list) else []
            n = 0

            for uri, name in rows:
                if uri.startswith("spotify:track:") and uri[14:] not in tracks:
                    tracks.append(uri[14:])
                    n += 1
                elif uri.startswith("spotify:album:"):
                    albums.append((uri[14:], name))

            self.log.append(f"search {t!r}: {n} track(s)")

        return tracks, albums

    def track_pages(self, term: str, most: int = 500) -> list[tuple]:
        """[(track id, name, [artists])] the search page lists for `term`, up to `most`."""
        try:
            got = self._eval(JS_TRACK_PAGES % (json.dumps(term), most, json.dumps(SEARCH_TRACKS_HASH)))
        except RuntimeError as e:
            self.log.append(f"track search {term!r}: {e}")
            return []

        rows = [(u[14:], n, a) for u, n, a in got.get("rows") or [] if u.startswith("spotify:track:")]

        self.log.append(f"track search {term!r}: {len(rows)} of {got.get('total')}")
        return rows

    def meta(self, kind: str, ids: list[str]) -> dict:
        """id -> decoded metadata (missing where Spotify gave none)."""
        import base64

        out = {}

        for a in range(0, len(ids), BATCH):
            part = ids[a:a + BATCH]
            hexes = {to_hex(i): i for i in part}
            got = self._eval(JS_META % (json.dumps(kind), json.dumps(list(hexes))))

            for h, i in hexes.items():
                if isinstance(got.get(h), str):
                    try:
                        out[i] = decode(kind, base64.b64decode(got[h]))
                    except Exception as e:              # noqa: BLE001
                        self.log.append(f"{kind} {i}: unreadable ({e})")

        return out

    def albums(self, ids: list[str], gentle: bool = False) -> dict:
        out = {}

        for a in range(0, len(ids), ALBUM_BATCH):
            uris = ["spotify:album:" + i for i in ids[a:a + ALBUM_BATCH]]
            got = self._eval(JS_ALBUMS % (json.dumps(uris), GENTLE_POOL if gentle else ALBUM_POOL))
            bad = 0

            for u in uris:
                v = got.get(u)

                if isinstance(v, dict) and "err" not in v:
                    out[u.split(":")[-1]] = v
                elif isinstance(v, dict):
                    bad += 1

            if bad:
                self.log.append(f"{bad} release(s) refused ({next(v['err'] for v in got.values() if isinstance(v, dict) and 'err' in v)})")

        return out


# ------------------------------------------------------------------ remembered links
# Spotify links a withdrawn or replaced copy only one way: the old copy names the one
# played in its place ("canonical", and as an alternative), nothing names it back, and
# search never gives it. So every such link ever read is kept here, and a later search that
# finds the copy in use finds the old ones through it.
def _links_file() -> pathlib.Path:
    import lyric_sources as LS

    return LS._cache_root() / "spotify-versions.json"


def remembered(path: pathlib.Path | None = None) -> dict:
    """id -> [ids linked to it] (both ways)."""
    try:
        got = json.loads((path or _links_file()).read_text(encoding="utf-8"))

        return got if isinstance(got, dict) else {}
    except Exception:                                   # noqa: BLE001
        return {}


def remember(pairs, path: pathlib.Path | None = None) -> None:
    """Keep each (old, new) link, both ways."""
    pairs = [(a, b) for a, b in pairs if a and b and a != b]

    if not pairs:
        return

    path = path or _links_file()
    got = remembered(path)

    for a, b in pairs:
        for x, y in ((a, b), (b, a)):
            if y not in got.setdefault(x, []):
                got[x].append(y)

    from ..saving.files import write_whole      # half a file would read as nothing remembered

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_whole(path, json.dumps(got).encode("utf-8"))
    except Exception:                                   # noqa: BLE001
        pass


def find(port: int, title: str, artist: str, uri: str = "", isrcs=(), ms: int = 0,
         say=lambda _t: None, catalogue: bool = True, everything: bool = False,
         partial=None) -> dict:
    """Every copy of the song found: {"same": [...], "other": [...], "notes": [...],
    "country": "BE"}. Each row: id, name, artists, album, year, ms, where, hidden
    (search never gave it), how (what found it), why (what differs, for "other").
    `everything` (the window's "Search every release"): every release of each credited artist's,
    not the first MAX_ALBUMS, opened GENTLE_POOL at a time; `partial(result)` hears what is
    found after each CHUNK. Counting Stars: 7 compilation copies more than the paged search
    gives, for ~1300 requests (Spotify answered 429 to the app's own pages after two)."""
    f = Finder(port, say)

    try:
        return _find(f, title, artist, uri, isrcs, ms, catalogue,
                     everything=everything, partial=partial)
    finally:
        f.close()


def _find(f: Finder, title, artist, uri, isrcs, ms, catalogue, links_path=None,
          everything: bool = False, partial=None) -> dict:
    how: dict[str, set] = {}
    rows: dict[str, dict] = {}
    linked: dict[str, set] = {}
    isrcs = {str(x).upper() for x in isrcs or () if x}
    kept = remembered(links_path)

    def found(ids, by: str) -> None:
        for i in ids:
            how.setdefault(i, set()).add(by)

    country = f.country()
    seed = track_id(uri)

    if seed:
        found([seed], "given")
        if not title:                                   # an id alone: the song as that copy names it
            m = f.meta("track", [seed]).get(seed)

            if m:
                title = str(m.get("name") or "")
                artist = artist or ", ".join(a["name"] for a in m.get("artist") or [] if a.get("name"))

    lead = artist.split(",")[0].strip()
    names = _names(artist)

    if not isrcs and title:
        try:                                            # Apple Music's codes for the song, to search by
            import lyric_sources as LS

            isrcs = {c.upper() for c in LS.apple_isrcs({"title": title, "artist": artist})[:3]}
        except Exception:                               # noqa: BLE001
            pass

    searched: set = set()
    hits_albums: list[str] = []

    if title:
        f.say("searching Spotify…")

        terms = [f"{title} {n}".strip() for n in names or [""]] + [f"isrc:{c}" for c in sorted(isrcs)[:3]]
        ids, albums = f.search(terms)

        searched |= set(ids)
        found(ids, "search")

        hits_albums = [a for a, n in albums if _key(title) and _key(title) in _key(n)]

        try:                                            # the Web API's isrc: search, where a token is kept
            import lyric_sources as LS

            web = LS.spotify_web_search({"title": title, "artist": lead, "isrcs": sorted(isrcs)}) or []
            ids = [i for i in (track_id(r.get("uri", "")) for r in web) if i]

            f.log.append(f"web api: {len(ids)}")
            searched |= set(ids)
            found(ids, "search")
        except Exception as e:                          # noqa: BLE001
            f.log.append(f"web api: {e.__class__.__name__}")

    new_links = []

    def link(a: str, b: str, by: str) -> None:
        linked.setdefault(a, set()).add(b)
        linked.setdefault(b, set()).add(a)
        found([b], by)

    def read(ids: list[str]) -> None:
        """Track metadata for ids not read yet, following region copies, the copy played in
        a track's place and remembered links, as far as MAX_TRACKS."""
        todo = [i for i in ids if i not in rows]
        cap = ALL_TRACKS if everything else MAX_TRACKS

        while todo and len(rows) < cap:
            part, todo = todo[:cap - len(rows)], []

            f.say(f"reading {len(part)} track(s)… ({len(rows)} so far)")
            for tid, m in f.meta("track", part).items():
                r = rows[tid] = track_row(tid, m)
                nxt = [(a, "region copy") for a in r["alternatives"]]

                if r["canonical"]:
                    nxt.append((r["canonical"], "played in its place"))
                    # kept only where search can't give this copy: it plays nowhere, or search
                    # didn't list it (every compilation names some copy in its place)
                    if r["allowed"] == {"--"} or tid not in searched:
                        new_links.append((tid, r["canonical"]))

                nxt += [(k, "seen before") for k in kept.get(tid, [])]
                for other, by in nxt:
                    link(tid, other, by)
                    if other not in rows and other not in todo and other not in part:
                        todo.append(other)

    if hits_albums:
        for a in f.albums(hits_albums[:BATCH]).values():
            got = [track_id(t["uri"]) for t in a.get("tracks") or []
                   if _key(title) in _key(t["name"])]

            found([g for g in got if g], "search")
            searched |= set(got)

    read(list(how))
    if seed in rows:                                    # the song as the given copy has it
        title = title or rows[seed]["name"]
        artist = artist or ", ".join(rows[seed]["artists"])
        lead = lead or artist.split(",")[0].strip()
        names = names or _names(artist)

        isrcs |= set(rows[seed]["isrcs"])

        ms = ms or rows[seed]["ms"]

    if not isrcs:
        for r in rows.values():
            if related(r, title, artist) and _key(r["name"]) == _key(title) and r["isrcs"]:
                isrcs |= set(r["isrcs"][:1])
                break

    if title:
        # every copy carrying one of the song's codes, and its other cuts by name
        codes = set(isrcs)

        for r in rows.values():
            if related(r, title, artist) and _key(r["name"]) == _key(title):
                codes |= set(r["isrcs"])

        paged = []

        for c in sorted(codes)[:MAX_CODES]:
            f.say(f"listing every copy with ISRC {c}…")
            paged += [i for i, _n, _a in f.track_pages(f"isrc:{c}")]

        f.say("listing other cuts…")
        for who in names or [""]:
            paged += [i for i, n, a in f.track_pages(f"{title} {who}".strip(), 200)
                      if related({"name": n, "artists": a}, title, artist)]

        searched |= set(paged)
        found(paged, "search")
        read(paged)

    def result(progress: str) -> dict:
        return _result(f, rows, how, linked, searched, title, artist, isrcs, ms, country,
                       progress, seed)

    if catalogue:
        # each credited artist's own releases: a big lead's first MAX_ALBUMS miss the
        # collab on the other's album and compilations far down its list (FRIENDS)
        who: dict[str, int] = {}

        for r in rows.values():
            if related(r, title, artist):
                for a, n in zip(r["artist_ids"], r["artists"]):
                    at = next((k for k, m in enumerate(names) if _same_artist([n], m)), None) if names else 0

                    if at is not None and a not in who:
                        who[a] = at

        artists = sorted(who, key=who.get)[:MAX_ARTISTS]
        albums: list[str] = []
        metas = f.meta("artist", artists)

        for aid in artists:
            m = metas.get(aid)

            if not m:
                continue

            got = [a for a in artist_albums(m) if a not in albums]

            f.log.append(f"artist {m.get('name')!r}: {len(got)} release(s)")
            albums += got if everything else got[:MAX_ALBUMS]

        step = CHUNK if everything else max(1, len(albums))

        for at in range(0, len(albums), step):
            part = albums[at:at + step]

            f.say(f"reading releases: {at + len(part)} of {len(albums)}…" if everything
                  else f"reading {len(part)} release(s)…")

            hits = []
            seen = f.albums(part, gentle=everything)

            for a in seen.values():
                for t in a.get("tracks") or []:
                    tid = track_id(t["uri"])

                    if tid and related({"name": t["name"], "artists": t["artists"]}, title, artist):
                        hits.append(tid)

            rest = [a for a in part if a not in seen]

            if rest:                                    # ones getAlbum would not open: their discs
                f.log.append(f"{len(rest)} release(s) getAlbum didn't open: read from metadata")

                gids = [to_b62(t["gid"]) for m in f.meta("album", rest).values()
                        for d in m.get("disc") or [] for t in d.get("track") or [] if t.get("gid")]

                hits += gids[:MAX_TRACKS]

            found(hits, "catalogue")
            read(hits)
            if partial is not None and at + step < len(albums):
                partial(result(f"{at + len(part)} of {len(albums)} releases read"))

    remember(new_links, links_path)
    return result("")


SAME_LENGTH_MS = 100     # a copy this near the original's length is the same length


def original(rows: dict, title: str, artist: str, isrcs: set) -> tuple[int, str]:
    """(the original's length, its id) when no copy was given. The original is the earliest
    copy on a credited artist's own album or single (Counting Stars: Native, 2013, 4:17.3, though
    most of its 130 copies, on compilations, run 4:16.8). Where none is, the commonest
    length among the song's copies."""
    from collections import Counter

    pool = [r for r in rows.values() if r["ms"] and related(r, title, artist)
            and _key(r["name"]) == _key(title) and not _cut_words(r["name"]) - _cut_words(title)
            and (not isrcs or set(r["isrcs"]) & isrcs)]
    own = [r for r in pool if r.get("album_type") in ("album", "single", "ep")
           and _same_artist(r.get("album_artists") or [], artist)]

    if own:
        first = min(own, key=lambda r: (r.get("date") or "9999", r.get("album_type") != "album"))

        return first["ms"], first["id"]

    if not pool:
        return 0, ""

    return Counter(r["ms"] for r in pool).most_common(1)[0][0], ""


def _result(f, rows, how, linked, searched, title, artist, isrcs, ms, country, progress,
            seed: str = "") -> dict:
    """What is found so far, sorted and trimmed for showing. `ms`: the given copy's length,
    0 when none was given. Every row gets `delta_ms`, its length less the original's; the
    same-recording list has the same-length copies first, the rest after by how far off."""
    ref, first = (ms, seed) if ms else original(rows, title, artist, isrcs)
    got = sort(rows, title, artist, isrcs, ref, linked, country, searched)

    for side in ("same", "other"):
        for r in got[side]:
            r["how"] = sorted(how.get(r["id"], {"linked"}))
            r["delta_ms"] = (r["ms"] - ref) if ref and r["ms"] else 0

            for k in ("allowed", "forbidden", "alternatives", "artist_ids", "canonical",
                      "album_artists", "date"):
                r.pop(k, None)

    near = lambda r: abs(r["delta_ms"]) <= SAME_LENGTH_MS                    # noqa: E731
    got["same"] = ([r for r in got["same"] if near(r)]
                   + sorted((r for r in got["same"] if not near(r)), key=lambda r: abs(r["delta_ms"])))

    got["other"].sort(key=lambda r: abs(r["delta_ms"]))

    firsts = [r for r in got["same"] if near(r)]
    pick = next((r for r in firsts if r["id"] == first), None) or min(
        firsts, key=lambda r: (r["year"] or "9999", r["hidden"]), default=None)
    got["ref_ms"] = ref
    got["original"] = pick["id"] if pick else ""
    got["same_length"] = SAME_LENGTH_MS
    got["notes"] = f.log + [f"{f.asks} page call(s), {len(rows)} track(s) read"]
    got["country"] = country
    got["progress"] = progress

    return got


def main() -> None:
    """python -m editor.versions.spotify_versions "title" "artist" [uri]: print what is found."""
    import argparse

    ap = argparse.ArgumentParser()

    ap.add_argument("title")
    ap.add_argument("artist")
    ap.add_argument("uri", nargs="?", default="")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--want", default="", help="an id that should be found")
    ap.add_argument("--all", action="store_true", help="read every release of each credited artist's")

    a = ap.parse_args()

    try:
        got = find(a.port, a.title, a.artist, a.uri, everything=a.all,
                   say=lambda t: print("…", t, file=sys.stderr))
    except (ConnectionError, RuntimeError) as e:
        sys.exit(str(e))

    for side in ("same", "other"):
        print(f"\n== {side} ({len(got[side])})")
        for r in got[side]:
            print(f"{r['id']}  {r['name']} — {', '.join(r['artists'])} · {r['album']} {r['year']}"
                  f" · {r['ms'] / 1000:.1f}s · {r['where']} · {'/'.join(r['how'])}"
                  f"{' · HIDDEN' if r['hidden'] else ''}{' · ' + '; '.join(r['why']) if r['why'] else ''}")

        print(", ".join(r["id"] for r in got[side]))

    print("\n" + "\n".join(got["notes"]))
    if a.want:
        hit = [s for s in ("same", "other") if any(r["id"] == a.want for r in got[s])]

        print(f"\n{a.want}: {'found in ' + hit[0] if hit else 'NOT found'}")


if __name__ == "__main__":
    main()
