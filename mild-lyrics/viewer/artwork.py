"""Cover addresses, credits' names, and the scripts that ask Spotify's page for lists."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import pathlib
import re
import threading
import time
import urllib.error
import urllib.request

import lyric_sources as LS
from .config import INDEX

JS_ARTISTS = """(() => {
  const d = Spicetify && Spicetify.Player && Spicetify.Player.data;
  const it = d && (d.item || d.track);
  if (!it) return null;
  const uri = it.uri || "";
  if (uri && uri.split(":").pop() !== %s) return null;   // player moved on
  let list = (it.artists || [])
    .filter(a => a && a.name)
    .map(a => ({name: a.name, uri: a.uri || ""}));
  const md = it.metadata || {};
  const alt = [];
  for (let i = 0; i < 16; i++) {
    const k = i ? "artist_name:" + i : "artist_name";
    if (md[k]) alt.push(md[k]);
    else if (i) break;
  }
  // the older shape carries names only, so anyone found this way has no uri
  if (alt.length > list.length) list = alt.map(n => ({name: n, uri: ""}));
  // the album rides along: it is on the same object, and MPRIS gives its name
  // but never its uri, which is the half needed to open or link to it
  const al = it.album || {};
  return {artists: list, album: {name: al.name || "", uri: al.uri || ""}};
})()"""

FEAT_RE = re.compile(
    r"[\(\[]\s*(feat|ft|featuring|with)\.?\s+([^\)\]]+)[\)\]]", re.I)
FEAT_SPLIT = re.compile(r"\s*(?:,|&|\bx\b|\band\b)\s*", re.I)


def split_artists(title: str, artists: list) -> tuple[list, list]:
    """Everyone credited, split into primary artists and guests named in the
    title, matched loosely; the credit list's spelling wins."""
    artists = [a for a in (artists or []) if isinstance(a, dict) and a.get("name")]
    named, how_of = [], {}

    for word, chunk in FEAT_RE.findall(title or ""):
        for n in FEAT_SPLIT.split(chunk):
            n = n.strip()

            if n:
                named.append(n)

                how_of[n] = "with" if word.lower() == "with" else "feat"

    def key(s):
        return "".join(c for c in (s or "").lower() if c.isalnum())

    def same(a, b):
        ka, kb = key(a), key(b)

        return bool(ka) and bool(kb) and (
            ka == kb or (len(ka) >= 4 and ka in kb) or (len(kb) >= 4 and kb in ka))

    if not named:
        return artists, []

    feat, seen = [], set()

    for i, a in enumerate(artists):
        hit = next((n for n in named if same(a["name"], n)), None) if i else None

        if hit is not None and key(a["name"]) not in seen:
            seen.add(key(a["name"]))
            feat.append({**a, "how": how_of.get(hit, "feat")})

    for n in named:
        if not any(same(n, a["name"]) for a in artists) and key(n) not in seen:
            seen.add(key(n))
            feat.append({"name": n, "uri": "", "how": how_of.get(n, "feat")})

    lead = [a for a in artists if key(a["name"]) not in seen]

    return (lead or artists[:1]), feat


ART_DIR = INDEX.parent / "art"
ART_TRIES = 3
ART_GIVE_UP = 3         # the window's: this many songs' covers in a row not to be had

QUIET = [lambda: False]     # () -> bool: offline, no picture asked for (the window's no_net)
GONE: set[str] = set()      # addresses answered with "no such picture" since the start


def art_path(url: str) -> pathlib.Path:
    return ART_DIR / (hashlib.sha1(url.encode()).hexdigest() + ".jpg")


def _keep_art(path: pathlib.Path, raw: bytes) -> None:
    """Onto the disk whole or not at all: half a cover would be shown for good."""
    part = path.with_suffix(f".{os.getpid()}-{threading.get_ident()}.part")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(raw)
        os.replace(part, path)
    except OSError:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


def art_bytes(url: str, tries: int = ART_TRIES):
    """One cover, kept on disk once fetched, asked for with this program's
    User-Agent; None if it could not be had."""
    path = art_path(url)

    try:
        raw = path.read_bytes()

        if raw:
            return raw
    except OSError:
        pass

    if QUIET[0]() and not url.startswith("file:"):
        return None

    for n in range(max(1, tries)):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})

            with urllib.request.urlopen(req, timeout=8) as r:
                raw = r.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):          # no such picture: asking again is only a wait
                GONE.add(url)

                return None

            raw = b""
        except Exception:                                # noqa: BLE001
            raw = b""

        if raw:
            _keep_art(path, raw)
            return raw

        if n + 1 < tries:
            time.sleep(0.4 * (n + 1))

    return None


CREDIT_KEYS = ("source", "TTMLUploadMetadata", "SongWriters")


def export_credit(doc: dict) -> dict:
    """What a lyric's credit rows are read from that its TTML does not carry: the
    `_` fields (source, door, blend makeup, maker) and Spicy's own credit slots."""
    out = {}

    for k, v in (doc or {}).items():
        if isinstance(k, str) and (k.startswith("_") or k in CREDIT_KEYS):
            try:
                json.dumps(v)
            except (TypeError, ValueError):
                continue

            out[k] = v

    return out


def credited(doc: dict) -> tuple[list, list]:
    """Who made this sync and who uploaded it, as people_of gives them.

    Unison's submitter comes as a bare name in `_maker`, with its id and
    picture beside it (see LS.maker_slot); Spicy Lyrics files both under
    TTMLUploadMetadata with the picture already on each person.
    """
    meta = doc.get("TTMLUploadMetadata")
    meta = meta if isinstance(meta, dict) else {}
    makers = LS.people_of(meta.get("Maker"))

    if not makers:
        makers = LS.people_of(LS.maker_slot(doc))

    return makers, LS.people_of(meta.get("Uploader"))


def faces_of(doc: dict) -> list:
    """[(name, picture)] of those credited who have one."""
    return [(p["name"], p["avatar"]) for p in sum(credited(doc), []) if p.get("avatar")]


UA = "mild-lyrics/1.0 (+personal lyrics viewer)"

# Spotify serves every cover and artist picture at three sizes, told apart by the
# id's first sixteen characters; (largest px it is fit for, prefix), smallest first.
SCDN_SIZES = ([(64, "ab67616d00004851"), (300, "ab67616d00001e02"), (99999, "ab67616d0000b273")],
              [(160, "ab6761610000f178"), (320, "ab67616100005174"), (99999, "ab6761610000e5eb")])
SCDN_ART = re.compile(r"(https://i\.scdn\.co/image/)([0-9a-f]{16})([0-9a-f]+)$")
DZ_SIZE = re.compile(r"(dzcdn\.net/images/(?:cover|artist)/[0-9a-f]+/)(\d+)x\d+(-)")
APPLE_SIZE = re.compile(r"(mzstatic\.com/image/thumb/.+/)(\d+)x(\d+)(\w*\.(?:jpg|png|webp))$")


@functools.lru_cache(maxsize=1024)          # asked of every cover on every frame of a list
def sized_art(url: str, px: float) -> str:
    """The same picture at the smallest size that still fills `px` device pixels: a
    44px row was fetching and decoding Spotify's 640px cover, Deezer's 1000px one."""
    m = SCDN_ART.match(url)

    if m:
        for sizes in SCDN_SIZES:
            if any(pre == m.group(2) for _w, pre in sizes):
                pre = next(pre for w, pre in sizes if px <= w)

                return m.group(1) + pre + m.group(3)

        return url

    d = DZ_SIZE.search(url)

    if d and px <= 500:
        n = 250 if px <= 250 else 500

        return url[:d.start(2)] + f"{n}x{n}" + url[d.end(0) - 1:]

    a = APPLE_SIZE.search(url)                  # Apple makes any size; a few, to keep the cache small

    if a:
        n = next((n for n in (120, 250, 500, 1000) if px <= n), int(a.group(2)))

        return url[:a.start(2)] + f"{n}x{n}" + a.group(4)

    return url


def art_url(u: str) -> str:
    """Normalise a Spotify image reference (https, spotify:image:,
    spotify:mosaic:) into a fetchable URL."""
    if not isinstance(u, str):
        return ""

    if u.startswith("spotify:mosaic:"):
        parts = [p for p in u.split(":")[2:] if p]

        return "https://i.scdn.co/image/" + parts[0] if parts else ""

    if u.startswith("spotify:image:"):
        return "https://i.scdn.co/image/" + u.rsplit(":", 1)[-1]

    if u.startswith("file://"):
        return u

    return u if u.startswith("http") else ""


JS_ALBUM = """(async () => {
  try {
    const r = await Spicetify.GraphQL.Request(
      Spicetify.GraphQL.Definitions.getAlbum,
      {uri: %s, locale: "", offset: 0, limit: 60});
    const a = ((r.data || {}).albumUnion) || {};
    if (!a.uri) return null;
    const rows = ((a.tracksV2 || a.tracks || {}).items) || [];
    const out = [];
    for (const x of rows) {
      const t = (x.track) || ((x.trackV2 || {}).data) || x || {};
      if (!t.uri) continue;
      out.push({uri: t.uri, name: t.name || "",
                ms: ((t.duration || {}).totalMilliseconds) || 0,
                sub: (((t.artists || {}).items) || [])
                       .map(y => (y.profile || {}).name).filter(Boolean).join(", ")});
    }
    return {uri: a.uri, name: a.name || "",
            year: (((a.date || {}).isoString) || "").slice(0, 4),
            art: (((a.coverArt || {}).sources || [])[0] || {}).url || "",
            artists: (((a.artists || {}).items) || [])
                       .map(y => ({name: ((y.profile || {}).name) || "", uri: y.uri || ""}))
                       .filter(y => y.name),
            tracks: out};
  } catch (e) { return null; }
})()"""

JS_ARTIST = """(async () => {
  try {
    const r = await Spicetify.GraphQL.Request(
      Spicetify.GraphQL.Definitions.queryArtistOverview, {uri: %s, locale: ""});
    const a = ((r.data || {}).artistUnion) || {};
    if (!a.uri) return null;
    const rows = ((((a.discography || {}).topTracks) || {}).items) || [];
    const out = [];
    for (const x of rows.slice(0, 30)) {
      const t = x.track || {};
      if (!t.uri) continue;
      out.push({uri: t.uri, name: t.name || "",
                ms: ((t.duration || {}).totalMilliseconds) || 0,
                sub: (((t.artists || {}).items) || [])
                       .map(y => (y.profile || {}).name).filter(Boolean).join(", ")});
    }
    const v = a.visuals || {};
    return {uri: a.uri, name: ((a.profile || {}).name) || "", year: "",
            art: ((((v.avatarImage || {}).sources) || [])[0] || {}).url || "",
            artists: [], tracks: out};
  } catch (e) { return null; }
})()"""

JS_SEARCH = """(async () => {
  try {
    const V = {searchTerm: %s, offset: 0, limit: 12, numberOfTopResults: 12,
               includeAudiobooks: true, includePreReleases: true,
               includeLocalConcertsField: true, includeAuthors: true};
    const r = await Spicetify.GraphQL.Request(
      Spicetify.GraphQL.Definitions.searchModalResults, V);
    const items = ((((r||{}).data||{}).searchV2||{}).topResultsV2||{}).itemsV2 || [];
    const out = [];
    for (const w of items) {
      const t = ((w||{}).item||w||{}).data || {};
      const kind = t.__typename || "";
      if (kind !== "Track" && kind !== "Album" && kind !== "Artist") continue;
      const arts = ((t.artists||{}).items)||[];
      out.push({
        uri: t.uri || "",
        name: t.name || ((t.profile||{}).name) || "",
        sub: kind === "Track"
               ? arts.map(a => (a.profile||{}).name).filter(Boolean).join(", ")
               : kind,
        art: (((t.albumOfTrack||{}).coverArt||{}).sources||[])[0]?.url
             || ((((t.visuals||{}).avatarImage||{}).sources)||[])[0]?.url
             || (((t.coverArt||{}).sources)||[])[0]?.url || "",
        ms: ((t.duration||{}).totalMilliseconds) || 0,
        kind: kind});
    }
    return out;
  } catch (e) { return null; }
})()"""

JS_TOKEN = """(async () => {
  try {
    const s = Spicetify.Platform.Session || {};
    let t = s.accessToken, exp = s.accessTokenExpirationTimestampMs;
    if (!t && Spicetify.Platform.AuthorizationAPI) {
      const st = Spicetify.Platform.AuthorizationAPI.getState() || {};
      t = ((st.token || {}).accessToken);
      exp = ((st.token || {}).accessTokenExpirationTimestampMs);
    }
    return t ? {t: t, exp: exp || 0} : null;
  } catch (e) { return null; }
})()"""

JS_RECENTS = """(async () => {
  try {
    const out = {tracks: [], ctx: []};
    try {
      const h = await Spicetify.Platform.PlayHistoryAPI.getContents();
      for (const it of ((h||{}).items||[]).slice(0, %d)) {
        if (!it || it.type !== "track") continue;
        out.tracks.push({
          uri: it.uri || "", name: it.name || "",
          sub: (it.artists||[]).map(a => a.name).filter(Boolean).join(", "),
          art: (((it.album||{}).images||[])[0]||{}).url || "",
          ms: ((it.duration||{}).milliseconds) || 0});
      }
    } catch (e) {}
    try {
      const c = await Spicetify.Platform.RecentlyPlayedAPI.getContexts(%d);
      for (const it of (c||[]).slice(0, %d)) {
        if (!it || !it.uri) continue;
        out.ctx.push({
          uri: it.uri, name: it.name || "",
          sub: (it.artists||[]).map(a => a.name).filter(Boolean).join(", ")
               || (it.type || ""),
          art: ((it.images||[])[0]||{}).url || ""});
      }
    } catch (e) {}
    return out;
  } catch (e) { return null; }
})()"""

JS_QUEUE = """(async () => {
  try {
    const q = await Spicetify.Platform.PlayerAPI.getQueue();
    const one = (it, src) => {
      if (!it || !it.uri) return null;
      const md = it.metadata || {};
      return {uri: it.uri, uid: it.uid || "",
              name: it.name || md.title || "",
              album: md.album_title || (it.album || {}).name || "",
              album_artist: md.album_artist_name
                || ((((it.album || {}).artists) || [])[0] || {}).name || "",
              sub: (it.artists || []).map(a => a.name).filter(Boolean).join(", ")
                   || md.artist_name || "",
              art: ((it.images || [])[0] || {}).url || md.image_url || "",
              ms: (it.duration || {}).milliseconds || Number(md.duration || 0) || 0,
              src: src};
    };
    const out = {current: one((q || {}).current, "now"), items: []};
    for (const it of ((q || {}).queued || []).slice(0, 60)) {
      const r = one(it, "queued"); if (r) out.items.push(r);
    }
    for (const it of ((q || {}).nextUp || []).slice(0, 60)) {
      const r = one(it, "next"); if (r) out.items.push(r);
    }
    return out;
  } catch (e) { return null; }
})()"""

JS_SUGGEST = """(async () => {
  const out = {related: [], playlists: [], top: [], mine: [], artist: ""};
  // Resolve who is playing here rather than shuttling it in: the fetcher
  // thread already holds the connection, and this way the answer can never be
  // for a track that has since changed.
  let A = %s;
  if (!A) {
    try {
      const d = Spicetify.Player.data, it = d && (d.item || d.track);
      A = (((it || {}).artists || [])[0] || {}).uri || "";
    } catch (e) { A = ""; }
  }
  out.artist = A || "";
  const img = o => (((o || {}).sources) || [])[0] || {};
  if (A) {
    try {
      const r = await Spicetify.GraphQL.Request(
        Spicetify.GraphQL.Definitions.queryArtistRelated, {uri: A});
      const it = (((((r.data || {}).artistUnion || {}).relatedContent || {})
                   .relatedArtists) || {}).items || [];
      for (const x of it.slice(0, 12))
        out.related.push({uri: x.uri, name: (x.profile || {}).name || "",
          sub: "Artist",
          art: img(((x.visuals || {}).avatarImage)).url || ""});
    } catch (e) {}
    try {
      const r = await Spicetify.GraphQL.Request(
        Spicetify.GraphQL.Definitions.queryArtistDiscoveredOn, {uri: A});
      const it = (((((r.data || {}).artistUnion || {}).relatedContent || {})
                   .discoveredOnV2) || {}).items || [];
      for (const x of it.slice(0, 20)) {
        const d = x.data || {};
        // the list is padded with GenericError entries for anything the
        // account cannot see; those have no uri and must not become cards
        if (d.__typename !== "Playlist" || !d.uri) continue;
        out.playlists.push({uri: d.uri, name: d.name || "",
          sub: ((d.ownerV2 || {}).data || {}).name || "Playlist",
          art: img((((d.images || {}).items || [])[0])).url || ""});
      }
    } catch (e) {}
    try {
      const r = await Spicetify.GraphQL.Request(
        Spicetify.GraphQL.Definitions.queryArtistOverview, {uri: A, locale: ""});
      const it = ((((r.data || {}).artistUnion || {}).discography || {})
                  .topTracks || {}).items || [];
      for (const x of it.slice(0, 12)) {
        const t = x.track || {};
        if (!t.uri) continue;
        out.top.push({uri: t.uri, name: t.name || "",
          sub: ((t.artists || {}).items || [])
                 .map(a => (a.profile || {}).name).filter(Boolean).join(", "),
          art: img(((t.albumOfTrack || {}).coverArt)).url || ""});
      }
    } catch (e) {}
  }
  try {
    const r = await Spicetify.Platform.RootlistAPI.getContents({limit: 30});
    for (const x of (r.items || [])) {
      if (x.type !== "playlist" || !x.uri) continue;
      out.mine.push({uri: x.uri, name: x.name || "",
        sub: "Playlist", art: ((x.images || [])[0] || {}).url || ""});
      if (out.mine.length >= 12) break;
    }
  } catch (e) {}
  return out;
})()"""

JS_DISCOVER = """(async () => {
  const out = {seed: "", because: [], songs: []};
  const img = o => (((o || {}).sources) || [])[0] || {};
  let hist = [];
  try {
    const h = await Spicetify.Platform.PlayHistoryAPI.getContents();
    hist = (h || {}).items || [];
  } catch (e) { return out; }
  if (!hist.length) return out;

  const heard = new Set();
  const tally = new Map();
  hist.forEach((x, i) => {
    if (x.uri) heard.add(x.uri);
    // newest first, so the top of the list counts for more -- what you played
    // an hour ago should steer this more than what you played last week
    const w = 1 + (hist.length - i) / hist.length;
    for (const a of (x.artists || [])) {
      if (!a.uri) continue;
      const e = tally.get(a.uri) || {name: a.name || "", score: 0};
      e.score += w;
      tally.set(a.uri, e);
    }
  });

  const cur = %s;   // excluded: whoever is playing already has their own shelves
  const seeds = [...tally.entries()].filter(e => e[0] !== cur)
                  .sort((a, b) => b[1].score - a[1].score).slice(0, 3);
  if (!seeds.length) return out;
  out.seed = seeds[0][1].name;

  const rel = new Map();
  for (const [uri] of seeds) {
    try {
      const r = await Spicetify.GraphQL.Request(
        Spicetify.GraphQL.Definitions.queryArtistRelated, {uri: uri});
      const it = (((((r.data || {}).artistUnion || {}).relatedContent || {})
                   .relatedArtists) || {}).items || [];
      for (const x of it.slice(0, 6)) {
        // skip anyone already in the history: a recommendation should be
        // something new, not a list of the artists it was derived from
        if (!x.uri || tally.has(x.uri) || rel.has(x.uri)) continue;
        rel.set(x.uri, {uri: x.uri, name: (x.profile || {}).name || "",
                        sub: "Artist",
                        art: img((x.visuals || {}).avatarImage).url || ""});
      }
    } catch (e) {}
  }
  out.because = [...rel.values()].slice(0, 12);

  for (const a of [...rel.values()].slice(0, 5)) {
    if (out.songs.length >= 12) break;
    try {
      const r = await Spicetify.GraphQL.Request(
        Spicetify.GraphQL.Definitions.queryArtistOverview, {uri: a.uri, locale: ""});
      const tt = ((((r.data || {}).artistUnion || {}).discography || {})
                  .topTracks || {}).items || [];
      for (const x of tt.slice(0, 3)) {
        const t = x.track || {};
        if (!t.uri || heard.has(t.uri)) continue;
        out.songs.push({uri: t.uri, name: t.name || "",
          sub: ((t.artists || {}).items || [])
                 .map(z => (z.profile || {}).name).filter(Boolean).join(", "),
          art: img((t.albumOfTrack || {}).coverArt).url || ""});
        if (out.songs.length >= 12) break;
      }
    } catch (e) {}
  }
  return out;
})()"""

JS_TRACKS = """(async () => {
  const ids = %s;
  const out = [];
  for (const id of ids) {
    try {
      const r = await Spicetify.GraphQL.Request(
        Spicetify.GraphQL.Definitions.getTrack, {uri: "spotify:track:" + id});
      const t = ((r||{}).data||{}).trackUnion;
      if (!t || !t.name) { out.push({id: id, name: "", artist: ""}); continue; }
      const a = ((t.firstArtist||{}).items) || ((t.artists||{}).items) || [];
      out.push({id: id, name: t.name,
                artist: a.map(x => (x.profile||{}).name).filter(Boolean).join(", ")});
    } catch (e) { out.push({id: id, name: "", artist: ""}); }
  }
  return out;
})()"""

JS_PLAY_ID = """(async () => {
  const id = %s, D = Spicetify.GraphQL.Definitions;
  const ask = async (def, vars) => {
    try { return ((await Spicetify.GraphQL.Request(def, vars)) || {}).data || {}; }
    catch (e) { return {}; }
  };
  const t = (await ask(D.getTrack, {uri: "spotify:track:" + id})).trackUnion;
  let kind = "", name = "";
  if (t && t.name) { kind = "track"; name = t.name; }
  else {
    const a = (await ask(D.getAlbum, {uri: "spotify:album:" + id, locale: "",
                                      offset: 0, limit: 1})).albumUnion;
    if (a && a.uri) { kind = "album"; name = a.name || ""; }
  }
  if (!kind) return null;
  await Spicetify.Player.playUri("spotify:" + kind + ":" + id);
  return {kind: kind, name: name};
})()"""
