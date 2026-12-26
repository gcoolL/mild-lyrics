"""A song's names out of what players and video sites call it."""

from __future__ import annotations

import functools
import hashlib
import re

from online import yt_captions as YC
from .defaults import DEFAULTS


def track_id(meta) -> str | None:
    """The Spotify id in an MPRIS card's track address."""
    found = re.search(r"([A-Za-z0-9]{22})", str((meta or {}).get("mpris:trackid", "")))

    return found.group(1) if found else None


VIDEO_SITES = ("netflix.", "twitch.tv", "vimeo.", "disneyplus.", "hulu.",
               "primevideo.", "iplayer.", "crunchyroll.", "tiktok.",
               "dailymotion.", "ted.com")
MUSIC_SITES = ("music.youtube.", "open.spotify.", "soundcloud.", "bandcamp.",
               "music.apple.", "deezer.", "tidal.", "music.amazon.",
               "mixcloud.", "audiomack.")
VIDEO_EXT = (".mp4", ".mkv", ".webm", ".avi", ".mov", ".m4v", ".mpg",
             ".mpeg", ".wmv", ".ts")
AUDIO_EXT = (".mp3", ".flac", ".ogg", ".opus", ".m4a", ".wav", ".aac",
             ".wma", ".aif", ".aiff")
VIDEO_APPS = ("kodi", "plex", "jellyfin", "stremio", "mpvpaper", "obs")
SONG_SHORT = 20.0                   # seconds: shorter is a sound, not a song
SONG_MAX = DEFAULTS["song_max"]     # minutes: longer is a film, a mix or a podcast

BREAK_GAP = 3.0         # seconds between two sung lines that count as a break to jump to


def looks_like_a_song(meta: dict, who: str = "", longest: float = SONG_MAX,
                      kind: str = "") -> bool:
    """Whether this reading is a song rather than something watched. `longest`
    is in minutes; `kind` "music" is a yes, "video" is ignored."""
    if not (meta.get("title") or "").strip():
        return False

    if any(app in who for app in VIDEO_APPS):
        return False

    if kind == "music":
        return True

    url = (meta.get("url") or "").lower()
    path = url.split("?", 1)[0].split("#", 1)[0]

    if path.endswith(VIDEO_EXT):
        return False

    if path.endswith(AUDIO_EXT):
        return True

    host = re.sub(r"^[a-z]+://(?:www\.)?", "", url).split("/", 1)[0]

    if host and any(site in host for site in MUSIC_SITES):
        return True

    if host and any(site in host for site in VIDEO_SITES):
        return False

    length = float(meta.get("length") or 0.0)

    return not length or SONG_SHORT <= length <= longest * 60.0


# Players a YouTube video plays in. With no address to read (Windows and
# macOS media sessions give none), a browser is all there is to go on.
YT_BROWSERS = ("chrome", "chromium", "msedge", "edge", "firefox", "brave",
               "opera", "vivaldi", "waterfox", "librewolf", "floorp", "zen",
               "arc", "yandex", "thorium", "safari", "plasma-browser-integration")


def watchable(app: str, meta: dict) -> bool:
    """Whether a reading may be a YouTube video, whose subtitles can stand in
    for lyrics: its address says so, or with none it plays in a browser."""
    url = str((meta or {}).get("url") or "")

    if url:
        return bool(YC.video_id(url))

    app = str(app or "").lower()

    return any(b in app for b in YT_BROWSERS)


VIDEO_NOISE = {
    "official", "officiel", "oficial", "video", "videos", "videoclip",
    "audio", "lyric", "lyrics", "lyrical", "visualizer", "visualiser",
    "mv", "m/v", "pv", "hd", "hq", "4k", "8k", "uhd", "full", "clip",
    "teaser", "trailer", "premiere", "release", "out", "now", "free",
    "download", "stream", "music", "song", "track", "new", "the", "a",
    "an", "and", "with", "版", "官方",
    "youtube", "yt", "spotify", "soundcloud", "bandcamp", "vimeo", "deezer",
    "tidal", "apple", "qobuz", "watch", "listen", "play",
}
VERSION_ONLY = re.compile(
    r"^(?:\W*(?:radio|album|single|extended|club|original|instrumental|"
    r"acoustic|live|remaster(?:ed)?|remix|edit|mix|version|vip|bootleg|"
    r"cover|sped\s*up|slowed|reverb|\d{4})\W*)+$", re.I)
BRACKETS = re.compile(r"[\(\[\{【『「]([^\)\]\}】』」]*)[\)\]\}】』」]")
TRAILING_NOISE = re.compile(
    r"(?:\s*[-–—,]?\s*\b(?:official(?:\s+(?:music\s+)?(?:video|audio|"
    r"visuali[sz]er))?|(?:music|lyric)\s+video|lyrics?|visuali[sz]er"
    r"|mv|hd|hq|uhd|4k|8k"
    r"|youtube(?:\s+music)?|apple\s+music|soundcloud|bandcamp|vimeo"
    r"|tidal|deezer|spotify)\b\W*)+$", re.I)
TAB_COUNT = re.compile(r"^\s*\(\s*\d+\s*\)\s*")

# A producer credit: "(Prod. By Tony Fadd)", "[prod by Metro]", or trailing "Prod. By X".
PROD = r"(?:prod(?:uced)?\.?\s+by|prod\.)\s+"
TRAILING_PROD = re.compile(r"\s*[-–—|,]?\s*\b" + PROD + r"[^()\[\]]+$", re.I)


def _version_only(text: str) -> bool:
    """Whether the far side of a dash names a version rather than a song (a
    year counts only with a word)."""
    return bool(VERSION_ONLY.match(text or "") and re.search(r"[^\W\d_]", text))


def _packaging(text: str) -> bool:
    """Whether a bracket holds nothing but what the upload was dressed in."""
    words = re.findall(r"[^\W_]+", (text or "").lower())

    if not words:
        return False

    if len(words) <= 3 and words[-1] in ("release", "premiere", "exclusive"):
        return True

    return all(w in VIDEO_NOISE for w in words)


def plain_text(s) -> str:
    """`s` with HTML entities decoded: browsers' media sessions hand on "Simon &amp; Garfunkel"."""
    s = str(s or "")

    if "&" in s and ";" in s:
        from html import unescape

        return unescape(s)

    return s


_META_TEXT = ("title", "artist", "album", "album_artist")


def plain_reading(got: dict) -> dict:
    """A player reading with its card's names through plain_text; the same dict when none needs it."""
    meta = got.get("meta") if isinstance(got, dict) else None

    if not isinstance(meta, dict):
        return got

    names = [meta.get(k) for k in _META_TEXT] + list(meta.get("artists") or ())

    if not any("&" in str(x or "") for x in names):
        return got

    out = dict(meta)

    for k in _META_TEXT:
        if k in out:
            out[k] = plain_text(out[k])

    if out.get("artists"):
        out["artists"] = [plain_text(a) for a in out["artists"]]

    return {**got, "meta": out}


@functools.lru_cache(maxsize=256)
def song_from_video(title: str, artist: str) -> tuple[str, str]:
    """The song's name and artist out of a video title, the pair unchanged
    where there is nothing to do; memoised."""
    title, artist = plain_text(title).strip(), plain_text(artist).strip()
    was = title

    if not title:
        return title, artist

    artist = re.sub(r"\s*-\s*topic$", "", artist, flags=re.I).strip()

    if len(artist) > 4:
        artist = re.sub(r"vevo$", "", artist, flags=re.I).strip()

    while True:
        cut = re.split(r"\s*(?://|\|)\s*", title)

        if len(cut) < 2 or not _packaging(cut[-1]):
            break

        title = "  ".join(cut[:-1]).strip()

    title = BRACKETS.sub(lambda m: " " if _packaging(m.group(1))
                         or re.match(r"\s*" + PROD, m.group(1), re.I) else m.group(0), title)
    title = TRAILING_NOISE.sub(" ", TAB_COUNT.sub("", TRAILING_PROD.sub(" ", title)))
    title = re.sub(r"(?:\s+#[^\W_]+)+$", " ", title)
    title = re.sub(r"\s*[-–—]\s*$", " ", title)
    title = re.sub(r"\s{2,}", " ", title).strip().strip("\"'“”‘’ ").strip()
    tagless = re.sub(r"^\s*[\[【(][^\]】)]*[\]】)]\s*[-–—|:]\s+", "", title)

    if tagless.strip():
        title = tagless.strip()

    halves = re.split(r"\s+[-–—]\s+", title, maxsplit=1)

    if len(halves) == 2 and all(h.strip() for h in halves) \
            and len(halves[0]) <= 45 and not _version_only(halves[1]):
        a, b = halves[0].strip(), halves[1].strip()
        letters = lambda name: re.sub(r"[\W_]+", "", name.casefold())
        channel = letters(artist)

        if channel and letters(b) == channel and letters(a) != channel:
            title, artist = a, b         # "In The End - Linkin Park" on Linkin Park's channel: song first
        else:
            artist, title = a, b

    return title or was, artist


def off_s(v: float) -> str:
    """An offset in seconds: hundredths, or milliseconds where it is off that
    grid (a measured value), so every 10ms step shows as one."""
    v = round(float(v), 3)

    return f"{v:+.2f}s" if abs(v * 100 - round(v * 100)) < 1e-6 else f"{v:+.3f}s"


def link_id(url: str) -> str:
    """The id in a Spotify track or YouTube link; the link itself where there is none (Bandcamp)."""
    got = (re.search(r"open\.spotify\.com/track/([A-Za-z0-9]{22})", url)
           or re.search(r"[?&]v=([\w-]{11})", url))

    return got.group(1) if got else url


def song_key(title: str, artist: str) -> str:
    """A 22-character hex id for a player with no Spotify id, from the card."""
    return hashlib.sha1(f"{title} {artist}".encode("utf-8")).hexdigest()[:22]


SONG_KEY = re.compile(r"[0-9a-f]{22}")


def _plain_name(text: str) -> str:
    """A song or artist name with the decoration off, for comparing two. One that is all
    brackets ("[dearth]") keeps them: emptied, it was no name at all."""
    whole = str(text or "").lower()
    text = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", str(text or "").lower())
    text = re.sub(r"\s+-\s+.*(remaster|version|edit|mix|live).*$", "", text)
    text = re.sub(r"\s+(feat|ft)\.?\s.*$", "", text)
    text = re.sub(r"\s+-\s+topic$|vevo$", "", text.strip())

    return re.sub(r"[\W_]+", "", text) or re.sub(r"[\W_]+", "", whole)
