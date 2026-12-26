"""YouTube Music: song search, radios, plays and album pages."""

from __future__ import annotations

import json
import re
import urllib.request

import lyric_sources as LS
from music import autoplay as AP
from .deezer import spelt_like
from .web import norm
from .youtube import song_of_video

# YouTube Music's own search, "Songs" only: Art Tracks, the label's upload of the
# release the streaming services carry (MUSIC_VIDEO_TYPE_ATV), not a music video.
YTM_SEARCH = "https://music.youtube.com/youtubei/v1/search?prettyPrint=false"
YTM_SONGS = "EgWKAQIIAWoMEA4QChADEAQQCRAF"
YTM_VIDEOS = "EgWKAQIQAWoMEA4QChADEAQQCRAF"
YTM_CLIENT = {"clientName": "WEB_REMIX", "clientVersion": "1.20241023.01.00", "hl": "en"}
OTHER_CUT = re.compile(r"\b(live|acoustic|remix|instrumental|karaoke|demo|slowed|sped up|reverb|"
                       r"version|edit|mix|cover|nightcore|8d|a[\s-]?capp?ella)\b", re.I)

# somebody else's recording of it, said in the artist or the album: "METEORA: Tribute to Linkin Park"
NOT_THEIRS = re.compile(r"\b(tribute|karaoke|in the style of|originally performed|made famous|"
                        r"cover(?:s|ed)?|lullaby|lullabies|piano versions?|string quartet|8[- ]?bit)\b", re.I)

# what may follow a release's name: "Song - 2011 Remaster" is the song, "Song 2" is not
TAG_TAIL = re.compile(r"\s+[-–—~～/|]\s.*$")
PICK_V = 10                 # saved uploads picked before an earlier rule are picked again (v2 took a tribute act,
                            # v3 a clean copy over the explicit one, v4 live uploads at heard lengths, v5 an a cappella cut,
                            # v6 the clean copy where the explicit one was off the first page, v7 any upload of the
                            # right length: SoundCloud's "eggman" for STARSET's unreleased "e n 1 g m a"), v8 another song
                            # sampling it: "rip wifiskeleton (my twenty first reason </3 sample)"; v10 lyric videos
TWIN_V = 1                  # saved uploads checked once against same-named twins with other guests (twin_cut)

# Uploads that are not the recording, for audio. Unlike the music video's NOT_IT, "audio" uploads stay;
# lyric videos do not (notes 2026-12-18). A word the asked title has is allowed.
NOT_RECORDING = ("live", "acoustic", "cover", "remix", "instrumental", "karaoke", "nightcore", "demo",
                 "tribute", "rehearsal", "sessions?", "mashup", "parody", r"sped[\s-]?up", "slowed", "reverb",
                 "8d", "reaction", "performance", "unplugged", "tiny desk", "concert", "festival", "tour",
                 "big weekend", "live lounge", "bbc", "radio 1", "glastonbury", "coachella", "lollapalooza",
                 "in studio", "interview", "teaser", "trailer", r"choreograph\w*", "dance practice", r"a[\s-]?capp?ella",
                 # another song built on this one: zep's "rip wifiskeleton (my twenty first reason </3 sample)"
                 r"sample[sd]?", r"sampling", r"interpolat\w*", r"flip(?:ped)?", "type beat", r"432\s?hz",
                 # lyric videos, as music_video.NOT_IT spells them
                 r"lyric(?:s|al)?", "letra", r"legendad\w*", r"traduc\w*", "paroles", "vietsub", r"eng\s?sub",
                 r"sub espa\w*", "перевод", "текст")
LYRIC_MARKS = ("가사", "해석", "歌詞", "歌词", "和訳", "翻訳", "翻译", "中字", "字幕")   # no word breaks around these


def _credits(artists: str) -> set[str]:
    return {n for n in (norm(x) for x in re.split(r",|&|\bfeat\.?|\bft\.?|\bwith\b|\bx\b|\band\b", artists or "")) if n}


def _feat_credits(title: str) -> set[str]:
    """The names a title's "(feat. X)" credits, as _credits spells them."""
    return {n for m in LS.FEATURING.finditer(title or "") for n in _credits(m.group(1) or m.group(2))}


def _credited(who: str, artists: str) -> bool:
    """Whether `who` is one of the credited names, not merely inside one ("...Tribute to Linkin Park")."""
    return who in _credits(artists) or who == norm(artists)


def _ytm(url: str, body: dict) -> dict:
    """YouTube Music's answer to one ask of its web player's."""
    req = urllib.request.Request(url, data=json.dumps(dict(body, context={"client": YTM_CLIENT})).encode(), headers={
        "Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
        "Origin": "https://music.youtube.com", "Referer": "https://music.youtube.com/"})

    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _find(o, key: str, out: list) -> list:
    """Every `key` object in a YouTube Music answer, in order."""
    if isinstance(o, dict):
        if key in o:
            out.append(o[key])
            return out

        for v in o.values():
            _find(v, key, out)
    elif isinstance(o, list):
        for v in o:
            _find(v, key, out)

    return out


def _runs_text(runs) -> str:
    return "".join(r.get("text", "") for r in runs or [])


def _cols(it: dict) -> list[list]:
    """A result row's columns, each as its runs of text."""
    return [((c.get("musicResponsiveListItemFlexColumnRenderer") or {}).get("text") or {}).get("runs") or []
            for c in it.get("flexColumns") or []]


def _page_type(run: dict) -> str:
    """The kind of page a run of text links to ("MUSIC_PAGE_TYPE_ARTIST"), "" for none."""
    return (((run.get("navigationEndpoint") or {}).get("browseEndpoint") or {})
            .get("browseEndpointContextSupportedConfigs") or {}) \
        .get("browseEndpointContextMusicConfig", {}).get("pageType", "")


def _secs(text: str) -> int:
    """"3:45" -> 225; 0 for anything else."""
    n = 0

    if re.fullmatch(r"\d+:\d{2}(:\d{2})?", text.strip()):
        for x in text.strip().split(":"):
            n = n * 60 + int(x)

    return n


def _ytm_items(q: str, params: str = YTM_SONGS) -> list[dict]:
    """YouTube Music search's result rows (musicResponsiveListItemRenderer) as they come."""
    return _find(_ytm(YTM_SEARCH, {"query": q, "params": params}), "musicResponsiveListItemRenderer", [])


def _ytm_rows(q: str, params: str = YTM_SONGS) -> list[dict]:
    """YouTube Music search's songs (or videos): id, names, length, and which kind of upload each is."""
    out = []

    for it in _ytm_items(q, params):
        vid = (it.get("playlistItemData") or {}).get("videoId") or ""
        cols = _cols(it)

        if not vid or len(cols) < 2:
            continue

        title = _runs_text(cols[0])
        segs = _runs_text(cols[1]).split(" • ")
        whole = json.dumps(it)

        out.append({"id": vid, "title": title, "artist": segs[0],
                    "album": segs[1] if len(segs) > 2 else "", "secs": _secs(segs[-1]),
                    "atv": "MUSIC_VIDEO_TYPE_ATV" in whole, "omv": "MUSIC_VIDEO_TYPE_OMV" in whole,
                    "explicit": "MUSIC_EXPLICIT_BADGE" in whole})

    return out


YTM_NEXT = "https://music.youtube.com/youtubei/v1/next?prettyPrint=false"


def yt_radio(vid: str, clean=None) -> dict:
    """YouTube Music's radio for one song (its "Start radio", RDAMVM<id>): about 50 songs
    from co-listening, no account, the song itself left out. Art Tracks, and with `clean` official
    videos as the song they are of, with no video id, for the resolver to find its Art Track."""
    rows = _find(_ytm(YTM_NEXT, {"videoId": vid, "playlistId": "RDAMVM" + vid, "isAudioOnly": True}),
                 "playlistPanelVideoRenderer", [])

    if not rows:
        raise ValueError("no radio")            # a refusal or a changed page: not kept as "no songs"

    known = {norm(r.get("text", "")): r.get("text", "")             # the artists its Art Tracks link
             for it in rows if "MUSIC_VIDEO_TYPE_ATV" in json.dumps(it.get("navigationEndpoint") or {})
             for r in (it.get("longBylineText") or {}).get("runs") or []
             if _page_type(r) == "MUSIC_PAGE_TYPE_ARTIST" and norm(r.get("text", ""))}

    def credited_here(s: str) -> list[str]:
        """`s`'s artists as the radio's Art Tracks spell them; [] when its lead artist is not one of them."""
        if norm(s) in known:
            return [known[norm(s)]]

        parts = [p.strip() for p in re.split(r"\s*(?:,|&|\s(?:feat|ft)\.?\s|\sx\s)\s*", s, flags=re.I) if p.strip()]

        return [known.get(norm(p), p) for p in parts] if parts and norm(parts[0]) in known else []

    tracks, seed, kids, ugc = [], "", 0, 0

    for it in rows:
        v = it.get("videoId") or ""
        kind = json.dumps(it.get("navigationEndpoint") or {})

        if v == vid and not seed:
            m = re.search(r"MUSIC_VIDEO_TYPE_(\w+)", kind)
            seed = m.group(1) if m else ""

        ugc += v != vid and "MUSIC_VIDEO_TYPE_UGC" in kind     # other uploads: a fan upload's radio has them

        runs = (it.get("longBylineText") or {}).get("runs") or []
        child = v != vid and bool(AP.KIDS.search(
            _runs_text((it.get("title") or {}).get("runs")) + " " + _runs_text(runs)))

        kids += child                           # for AP.junk; autoplay leaves such rows out unless the song is one

        mv = clean is not None and "MUSIC_VIDEO_TYPE_OMV" in kind

        if not v or v == vid or not (mv or "MUSIC_VIDEO_TYPE_ATV" in kind):
            continue

        artists = [r.get("text", "") for r in runs if _page_type(r) == "MUSIC_PAGE_TYPE_ARTIST"] \
            or [_runs_text(runs).split(" • ")[0]]
        album = next((r.get("text", "") for r in runs if _page_type(r) == "MUSIC_PAGE_TYPE_ALBUM"), "")
        title = _runs_text((it.get("title") or {}).get("runs"))
        secs = _secs(_runs_text((it.get("lengthText") or {}).get("runs")))
        thumbs = (it.get("thumbnail") or {}).get("thumbnails") or []
        by = ", ".join(a for a in artists if a)

        if mv:
            song, said = song_of_video(title, artists[0], clean)

            if not any(_credited(norm(a), said) for a in artists if a):     # a lyrics channel's upload
                who = credited_here(said)

                if not who and (who := credited_here(song)):  # "Treat You Better - Shawn Mendes": song first
                    song = song_of_video(said, "", lambda t, _c: (t, ""))[0]

                if not who:
                    continue                    # neither half is an artist the radio credits: not named surely

                artists, by = who, ", ".join(who)

            title = song
            v, secs = "", 0                     # the video's length is not the song's

        tracks.append({"uri": f"youtube:video:{v}" if v else "", "uid": "", "name": title, "sub": by,
                       "song": title, "song_by": by, "artists": [{"name": a, "uri": ""} for a in artists],
                       "album": album, "album_uri": "",
                       "art": thumbs[-1].get("url", "") if thumbs else f"https://i.ytimg.com/vi/{v}/hqdefault.jpg",
                       "ms": secs * 1000, "plays": 0, "kind": "track", "yt": v, **({"child": True} if child else {})})

    return {"uri": "youtube:radio:" + vid, "tracks": tracks, "seed": seed, "kids": kids, "ugc": ugc}


def yt_songs(q: str) -> dict:
    """YouTube Music's "Songs" search as tracks shaped like yt_radio's: Art Tracks only, the artists by
    their links ("Captainsparklez & Tryhardninja" is two). What a fan song's or meme's theme is found by:
    "minecraft parody" gave 20 Minecraft parodies, "spongebob freestyle" SpongeBob raps (2026-12-17)."""
    tracks = []

    for it in _ytm_items(q, YTM_SONGS):
        v = (it.get("playlistItemData") or {}).get("videoId") or ""
        cols = _cols(it)

        if not v or len(cols) < 2 or "MUSIC_VIDEO_TYPE_ATV" not in json.dumps(it):
            continue

        title = _runs_text(cols[0])
        artists = [r.get("text", "") for r in cols[1] if _page_type(r) == "MUSIC_PAGE_TYPE_ARTIST"] \
            or [_runs_text(cols[1]).split(" • ")[0]]
        album = next((r.get("text", "") for r in cols[1] if _page_type(r) == "MUSIC_PAGE_TYPE_ALBUM"), "")
        secs = _secs(_runs_text(cols[1]).split(" • ")[-1])
        by = ", ".join(a for a in artists if a)

        tracks.append({"uri": f"youtube:video:{v}", "uid": "", "name": title, "sub": by,
                       "song": title, "song_by": by, "artists": [{"name": a, "uri": ""} for a in artists],
                       "album": album, "album_uri": "", "art": f"https://i.ytimg.com/vi/{v}/hqdefault.jpg",
                       "ms": secs * 1000, "plays": 0, "kind": "track", "yt": v})

    return {"uri": "youtube:songs:" + q, "tracks": tracks}


def yt_video_of(title: str, artist: str, clean) -> dict:
    """{"vid": the song's official music video on YouTube Music, or ""}."""
    want, who = norm(title), norm(artist.split(",")[0])

    for r in _ytm_rows(f"{title} {artist}", YTM_VIDEOS):
        if r["omv"] and _credited(who, r["artist"]) and norm(song_of_video(r["title"], r["artist"], clean)[0]) == want:
            return {"vid": r["id"]}

    return {"vid": ""}


YTM_ARTISTS = "EgWKAQIgAWoKEAkQChAFEAMQBA%3D%3D"
YTM_BROWSE = "https://music.youtube.com/youtubei/v1/browse?prettyPrint=false"


def plays_of(text: str) -> int:
    """'35M plays' -> 35000000; YouTube Music rounds its counts."""
    m = re.match(r"\s*([\d.,]+)\s*([KMB]?)", text or "", re.I)

    if not m:
        return 0

    n = float(m.group(1).replace(",", "") or 0)

    return int(n * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()])


def _yt_artist_id(name: str) -> str:
    """The YouTube Music artist page (browse id) of the artist search hit spelt `name`, else ""."""
    hits = []

    for it in _find(_ytm(YTM_SEARCH, {"query": name, "params": YTM_ARTISTS}), "musicResponsiveListItemRenderer", []):
        c = _cols(it)
        b = ((it.get("navigationEndpoint") or {}).get("browseEndpoint") or {}).get("browseId", "")

        if c and b.startswith("UC"):
            hits.append((_runs_text(c[0]), b))

    return (spelt_like(hits, name, lambda h: h[0]) or ("", ""))[1]


YTM_ALBUMS = "EgWKAQIYAWoMEA4QChADEAQQCRAF"


def yt_album(name: str, artist: str) -> dict:
    """An album's songs as YouTube Music lists them: {"songs": [{"no", "name", "artist", "plays",
    "plays_text"}]}, worldwide plays ("4.6B plays") and each song's credit line ("Post Malone &
    Swae Lee"). The album search hit by `artist` spelt `name`, else with its edition dropped; {} when none."""
    plain = lambda x: norm(re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", x))
    best, rank = "", 0

    for it in _find(_ytm(YTM_SEARCH, {"query": f"{artist} {name}".strip(), "params": YTM_ALBUMS}),
                    "musicResponsiveListItemRenderer", []):
        c = [_runs_text(x) for x in _cols(it)]
        b = ((it.get("navigationEndpoint") or {}).get("browseEndpoint") or {}).get("browseId", "")

        if len(c) < 2 or not b.startswith("MPRE") or (artist and norm(artist) not in norm(c[1])):
            continue

        rest = plain(c[0])[len(plain(name)):] if plain(c[0]).startswith(plain(name) + " ") else ""
        k = (3 if c[0].casefold() == name.casefold() else 2 if plain(c[0]) == plain(name) else  # "Meteora 20th
             1 if re.search(r"\b(edition|deluxe|anniversary|remaster\w*|expanded|version)\b", rest) else 0)  # Anniversary Edition"

        if k > rank:
            best, rank = b, k

    if not best:
        return {}

    songs = []

    for it in _find(_ytm(YTM_BROWSE, {"browseId": best}), "musicResponsiveListItemRenderer", []):
        c = [_runs_text(x) for x in _cols(it)]

        if not (it.get("playlistItemData") or {}).get("videoId") or len(c) < 1:
            continue

        no = _runs_text(((it.get("index") or {}).get("runs")))
        plays = next((x for x in c[1:] if x.lower().endswith(("plays", "play"))), "")

        songs.append({"no": int(no) if no.isdigit() else len(songs) + 1, "name": c[0],
                      "artist": c[1] if len(c) > 1 and c[1] != plays else "",
                      "plays": plays_of(plays), "plays_text": plays.replace(" plays", "").replace(" play", "")})

    return {"id": best, "songs": songs}


def yt_related(name: str) -> dict:
    """The artists YouTube Music's page for `name` lists under "Fans might also like", in its order:
    {"uri", "related": [{"name", "uri": "youtube:artist:<browse id>", "bid"}]}. For an artist Deezer cannot place."""
    out = {"uri": "youtube:related:" + name, "related": []}
    bid = _yt_artist_id(name)

    if not bid:
        return out

    for sh in _find(_ytm(YTM_BROWSE, {"browseId": bid}), "musicCarouselShelfRenderer", []):
        head = (sh.get("header") or {}).get("musicCarouselShelfBasicHeaderRenderer") or {}

        if _runs_text((head.get("title") or {}).get("runs")).strip().lower() != "fans might also like":
            continue

        for it in sh.get("contents") or []:
            r = it.get("musicTwoRowItemRenderer") or {}
            nav = (r.get("navigationEndpoint") or {}).get("browseEndpoint") or {}
            b = nav.get("browseId", "")
            who = _runs_text((r.get("title") or {}).get("runs")).strip()

            if who and b.startswith("UC"):
                out["related"].append({"name": who, "uri": "youtube:artist:" + b, "bid": b})

        break

    return out


def yt_artist_top(name: str, bid: str = "") -> dict:
    """An artist's top songs on YouTube Music, most played first: the artist page's five carry
    their plays ("35M plays", in `plays_text`), and its Top songs playlist gives the order past
    them and each song's length. The artist is the page `bid`, else the search hit spelt `name`, else none."""

    bid = bid or _yt_artist_id(name)

    if not bid:
        return {"uri": "youtube:top:" + name, "tracks": []}

    page = _ytm(YTM_BROWSE, {"browseId": bid})
    shelf = next((sh for sh in _find(page, "musicShelfRenderer", [])
                  if _runs_text((sh.get("title") or {}).get("runs")).lower() in ("top songs", "songs")), None)

    if shelf is None:
        return {"uri": "youtube:top:" + name, "tracks": []}

    def row(it) -> dict | None:
        vid = (it.get("playlistItemData") or {}).get("videoId") or ""
        c = _cols(it)

        if not vid or len(c) < 2 or "MUSIC_VIDEO_TYPE_ATV" not in json.dumps(it.get("overlay") or c[0]):
            return None

        artists = [r.get("text", "") for r in c[1] if (r.get("navigationEndpoint") or {}).get("browseEndpoint")] \
            or [_runs_text(c[1]).split(" • ")[0]]
        rest = [_runs_text(x) for x in c[2:]]
        name = _runs_text(c[0])
        plays = next((x for x in rest if x.lower().endswith(("plays", "play"))), "")
        album = next((x for x in rest if x and x != plays), "")
        fixed = (it.get("fixedColumns") or [{}])[0].get("musicResponsiveListItemFixedColumnRenderer") or {}
        dur = _runs_text((fixed.get("text") or {}).get("runs"))
        thumbs = ((it.get("thumbnail") or {}).get("musicThumbnailRenderer") or {}).get("thumbnail", {}).get("thumbnails") or []
        art = re.sub(r"=w\d+-h\d+", "=w544-h544", thumbs[-1].get("url", "")) if thumbs else ""
        by = ", ".join(a for a in artists if a)

        return {"uri": f"youtube:video:{vid}", "uid": "", "name": name, "sub": by, "song": name,
                "song_by": by, "artists": [{"name": a, "uri": ""} for a in artists], "album": album,
                "album_uri": "", "art": art or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "ms": _secs(dur) * 1000,
                "plays": plays_of(plays), "plays_text": plays, "kind": "track", "yt": vid}

    top = [r for r in (row(it["musicResponsiveListItemRenderer"]) for it in shelf.get("contents") or []
                       if "musicResponsiveListItemRenderer" in it) if r]
    more = ((shelf.get("bottomEndpoint") or {}).get("browseEndpoint") or {}).get("browseId", "")

    if more:
        try:
            full = [r for r in (row(it) for it in _find(_ytm(YTM_BROWSE, {"browseId": more}),
                                                        "musicResponsiveListItemRenderer", [])) if r]
        except (OSError, ValueError):
            full = []

        seen = {t["yt"]: t for t in top}

        for t in full:
            got = seen.get(t["yt"])

            if got is not None:
                got["ms"] = got["ms"] or t["ms"]
            elif len(top) < 20:
                top.append(t)

    return {"uri": "youtube:top:" + name, "tracks": top}
