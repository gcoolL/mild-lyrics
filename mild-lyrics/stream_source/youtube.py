"""YouTube searches, playlists and channels."""

from __future__ import annotations

import concurrent.futures as CF
import functools
import re

from music import home_data as HD
from .deezer import _id
from .web import norm
from .ytdlp import _ytdl

SONG_LONG = 20 * 60        # s: past this a result is a mix or a full album, left out of a music search
MUSIC_UPLOAD = re.compile(r"\b(music video|official (hd |4k )?(video|audio|visuali[sz]er|lyric video)|lyrics?)\b", re.I)


def music_upload(e: dict) -> bool:
    """Whether a search result is a song's: an artist's channel (♪ badge, Topic, VEVO), or titled as one."""
    return bool(e.get("channel_is_artist") or any(o.get("artist") for o in e.get("collab") or [])
                or re.search(r"-\s*Topic$|VEVO$", e.get("channel") or e.get("uploader") or "")
                or MUSIC_UPLOAD.search(e.get("title") or ""))


def yt_search(q: str, clean) -> dict:
    """YouTube's own results, as songs: anything uploaded, not only what a catalogue carries. With no
    music among them they are YouTube's results as they stand, however long."""
    import music_video as MV

    MV._read_artist_badge()
    with _ytdl({"extract_flat": "in_playlist"}) as y:
        got = y.extract_info(f"ytsearch20:{q}", download=False)

    found = [e for e in got.get("entries") or [] if e.get("id") and float(e.get("duration") or 0)]
    songs = [e for e in found if float(e["duration"]) <= SONG_LONG]
    tracks = [_video_row(e, clean) for e in (songs if any(map(music_upload, songs)) else found)]

    return {"tracks": tracks, "artists": [], "albums": [], "playlists": [], "top": ""}


def _video_row(e: dict, clean, on: str = "") -> dict:
    """One of yt-dlp's flat entries as a song row; the uploader is named too where it isn't the
    artist, unless it is `on`, the channel whose page the row is on."""
    vid, raw = e["id"], e.get("title") or ""
    channel = re.sub(r"\s*-\s*Topic$|VEVO$", "", e.get("channel") or e.get("uploader") or "")
    title, artist = song_of_video(raw, channel or on, clean)
    thumbs = e.get("thumbnails") or []
    bare = lambda s: re.sub(r"\W", "", norm(s))
    sub = artist if not channel or bare(channel) in (bare(artist), bare(on)) else f"{artist} · {channel}"

    return {"uri": f"youtube:video:{vid}", "uid": "", "name": title, "sub": sub, "song": title, "song_by": artist,
            "artists": [{"name": artist, "uri": ""}], "album": "", "album_uri": "",
            "art": (thumbs[-1].get("url") if thumbs else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"),
            "ms": int(float(e.get("duration") or 0) * 1000), "plays": int(e.get("view_count") or 0),
            "kind": "track", "yt": vid, "video": raw}


def _yt_list(pid: str, n: int, clean, on: str = "") -> tuple[dict, list]:
    """(yt-dlp's answer, its videos as song rows) for a YouTube playlist, its first `n`."""
    with _ytdl({"extract_flat": "in_playlist", "noplaylist": False, "playlistend": n}) as y:
        got = y.extract_info("https://www.youtube.com/playlist?list=" + pid, download=False) or {}

    on = on or got.get("channel") or got.get("uploader") or ""

    return got, [_video_row(e, clean, on) for e in got.get("entries") or []
                 if e.get("id") and float(e.get("duration") or 0)]       # a deleted or private one has no length


def yt_playlist(uri: str, clean) -> dict:
    """A YouTube playlist ("youtube:playlist:<id>") as a playlist page, its first 200."""
    got, tracks = _yt_list(_id(uri), 200, clean)

    return {"uri": uri, "name": got.get("title") or "YouTube playlist", "sub": "", "mine": False,
            "owner": got.get("channel") or got.get("uploader") or "", "art": tracks[0]["art"] if tracks else "",
            "total": len(tracks), "tracks": tracks}


# A label's short name -> its YouTube channel. "NCS" is on its uploads and compilations, and Deezer's
# artist of that name is someone else's background music (2026-12-22).
LABEL_CHANNELS = {"ncs": "NoCopyrightSounds"}
CHANNEL = "youtube:artist:"


def _channel_pictures(page: dict) -> tuple[str, str]:
    """(banner, its own square picture) of a YouTube Music channel page."""
    head = next(iter((page.get("header") or {}).values()), {})
    got = [youtube_music._find(head.get(k) or {}, "thumbnails", []) for k in ("thumbnail", "foregroundThumbnail")]

    return tuple(g[0][-1].get("url", "") if g and g[0] else "" for g in got)


@functools.lru_cache(maxsize=32)
def label_face(name: str) -> dict:
    """{"uri", "art"}: a label's channel page and picture by its short name; {} for any other name."""
    label = LABEL_CHANNELS.get(norm(name)) or next((c for c in LABEL_CHANNELS.values() if norm(c) == norm(name)), "")
    bid = youtube_music._yt_artist_id(label) if label else ""
    banner, face = _channel_pictures(youtube_music._ytm(youtube_music.YTM_BROWSE, {"browseId": bid})) if bid else ("", "")

    return {"uri": CHANNEL + label, "art": face or banner} if face or banner else {}


def short_views(n: int) -> str:
    """572000000 -> "572M plays", as YouTube Music writes its counts."""
    for k, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= k:
            return f"{n / k:.1f}".removesuffix(".0") + s + " plays" if n < 10 * k else f"{int(n / k)}{s} plays"

    return f"{n} plays" if n else ""


def yt_channel(uri: str, clean) -> dict:
    """An artist page from the YouTube channel named in "youtube:artist:<name>", for a label or uploader
    the catalogue has nothing by: most played videos as its top songs, newest ones as "uploads", and its
    playlists. {} when YouTube Music has no channel spelt so."""
    name = uri[len(CHANNEL):]
    bid = youtube_music._yt_artist_id(name)

    if not bid:
        return {}

    with CF.ThreadPoolExecutor(3) as ex:
        page = ex.submit(youtube_music._ytm, youtube_music.YTM_BROWSE, {"browseId": bid})
        # YouTube keeps every channel's videos as lists named by its id: UULP most viewed, UULF newest
        lists = [ex.submit(_yt_list, p + bid[2:], n, clean, name) for p, n in (("UULP", 30), ("UULF", 20))]
        page = page.result()
        top, new = [], []

        for f, out in zip(lists, (top, new)):
            try:
                out += f.result()[1]
            except Exception:                                # noqa: BLE001  (yt-dlp's own errors): the rest still shows
                pass

    head = next(iter((page.get("header") or {}).values()), {})
    banner, face = _channel_pictures(page)
    playlists = []

    for it in youtube_music._find(page, "musicTwoRowItemRenderer", []):
        b = ((it.get("navigationEndpoint") or {}).get("browseEndpoint") or {}).get("browseId", "")

        if b.startswith("VLPL"):
            th = youtube_music._find(it.get("thumbnailRenderer") or {}, "thumbnails", [])

            playlists.append({"uri": "youtube:playlist:" + b[2:], "kind": "playlist", "sub": "Playlist",
                              "name": youtube_music._runs_text((it.get("title") or {}).get("runs")).strip(),
                              "art": th[0][-1].get("url", "") if th and th[0] else ""})

    for t in top:
        t["plays_text"] = short_views(t["plays"])

    return {"uri": uri, "kind": "artist", "name": youtube_music._runs_text((head.get("title") or {}).get("runs")) or name,
            "sub": "Artist", "art": face or banner, "header": banner or face, "banner": bool(banner and face),
            "saved": False, "tracks": top, "uploads": new, "playlists": playlists, "albums": [], "related": []}


COVER_BITS = re.compile(r"\s*[\(\[][^)\]]*\b(cover|remix|version|live|lyrics?|audio|video|visuali[sz]er|"
                        r"official|mv|m/v|ft\.?|feat\.?)\b[^)\]]*[\)\]]", re.I)


def song_of_video(raw: str, channel: str, clean) -> tuple[str, str]:
    """The song a video is of, for its lyrics: the window's cleaner, then what covers add."""
    title, artist = clean(raw, channel)
    title = COVER_BITS.sub("", title)
    title = re.sub(r"\s+(by|ft\.?|feat\.?)\s+.*$", "", title, flags=re.I)
    title = re.sub(r"\s*\|.*$", "", title).strip(" -–|")
    title = re.sub(r"\s+(cover|remix|acoustic|live)$", "", title, flags=re.I).strip() or raw

    return title, artist


class YouTube(HD.Spot):
    """YouTube searches for the search page's YouTube tab, and channels and playlists as pages."""

    def __init__(self, clean) -> None:
        super().__init__(lambda js: js(), lambda u: u)

        self.clean = clean

    def search(self, q: str):
        self.want_only("search:" + q, lambda: yt_search(q, self.clean), keep=1800)

    def artist(self, uri: str, first: bool = True):
        self.want("artist:" + uri, lambda: yt_channel(uri, self.clean), keep=1800, first=first)

    def playlist(self, uri: str, keep: float = 600):
        self.want("pl:" + uri, lambda: yt_playlist(uri, self.clean), keep=keep, first=True)

    def radio(self, vid: str):
        self.want("radio:youtube:" + vid, lambda: youtube_music.yt_radio(vid, self.clean), keep=1800)

    def video_of(self, title: str, artist: str):
        self.want(f"mv:{title}|{artist}", lambda: youtube_music.yt_video_of(title, artist, self.clean), keep=86400)

    def songs(self, q: str):
        """YouTube Music's Songs search, not a search box's: kept a day (autoplay's theme list)."""
        self.want("songs:" + q, lambda: youtube_music.yt_songs(q), keep=86400)

    def artist_top(self, name: str, bid: str = ""):
        self.want("top:youtube:" + name, lambda: youtube_music.yt_artist_top(name, bid), keep=86400)

    def related(self, name: str):
        """The artist's "Fans might also like" (yt_related): kept a day, for autoplay."""
        self.want("related:youtube:" + name, lambda: youtube_music.yt_related(name), keep=86400)


# Imported last: what is in there builds on this file.
from . import youtube_music  # noqa: E402
