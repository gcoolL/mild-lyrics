"""A sound file's tags and cover."""

from __future__ import annotations

import hashlib
import os
import pathlib
import re

from PyQt6.QtCore import QUrl

from drawing import frame_clock as FCK
from sound import sound_quality as SQ
from words import file_words as FW

# Qt's FFmpeg backend probes every hardware video decoder the first time any player is
# made: 0.7s on the GUI thread here (froze the lyrics), for audio that never uses one.
# Before any QMediaPlayer exists; a value set by hand still wins.
os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", ",")
os.environ.setdefault("QT_FFMPEG_ENCODING_HW_DEVICE_TYPES", ",")

AUDIO = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".mp4", ".aac", ".wav", ".wma", ".aiff", ".aif"}
IMAGES = (".jpg", ".jpeg", ".png", ".webp")
FOLDER_ART = ("cover", "folder", "front", "album", "albumart")     # AlbumArt_{GUID}_Large.jpg too
APP = "Mild Lyrics"
TAGS_VERSION = 6          # 3: the ISRC tag; 4: the genre (the Stereo Enhancer's genre rules); 5: which names are tags; 6: its sound quality
ISRC = re.compile(r"[A-Z]{2}[A-Z0-9]{3}\d{7}")
SCAN_WORKERS = min(8, max(2, os.cpu_count() or 4))
KEY_MOST = 6                # semitones a song may be moved up or down
RATE_MIN, RATE_MAX = 0.5, 2.0
BLEND_LOAD = 4.0          # s before the end (or the fade) the next song is loaded on the spare player
BLEND_AGAIN = 1.5         # s before a next song that would not load is tried once more
BLEND_GIVEN_UP = 60.0     # s it is then left alone: the song before plays to its end, and it loads as any does
FILES_KEPT = 0.5          # s a song's file on disk is taken to be the same without looking again
BLEND_STEP = 30           # ms between a crossfade's volume steps
TURN_S = 0.25             # s a click from one of two crossfading songs to the other goes over in: quick, with no gap
TURN_STEP = 10            # ...and the ms between its volume steps

# Gapless: the next song is started this long before this one's end, not on its EndOfMedia. A
# player told to play takes about this long to be heard (0.17-0.18 s here, Windows, Qt 6.12's
# FFmpeg backend), which was the silence at every join (2026-12-08).
GAP_LEAD = 0.17           # s
GAP_LOOK = 0.25           # s: the watch (every 200 ms) sets the start's timer within this of it
SING_KEEP_AFTER = 2.0     # seconds into a stream before it is kept, while Sing is on
LEVEL_TARGET = -14.0      # dB (Deezer's gain scale): louder songs are turned down to this
LEVEL_MOST = -10.0        # dB: the most a song is turned down
LEVEL_GLIDE = 3.0         # dB a second, when a song's loudness lands while it plays

_mono = FCK.mono


def _is_link(t: dict) -> bool:
    """Whether a row's path is a link, not a file here: a song a paired device serves (connect/).
    Told by the path itself; a row made again from the play history has lost its `lan` mark."""
    return str(t.get("path") or "").startswith(("http://", "https://"))


def _own_url(t: dict) -> QUrl:
    """Where a row with a path of its own plays from: the file, or the link."""
    return QUrl(t["path"]) if t.get("lan") or _is_link(t) else QUrl.fromLocalFile(t["path"])


def _key(title: str, artist: str) -> str:
    """The id a local song is known by: the same one other players' songs get."""
    return hashlib.sha1(f"{title} {artist}".encode("utf-8")).hexdigest()[:22]


def _from_name(path: pathlib.Path) -> tuple[str, str]:
    """(title, artist) out of "Artist - Title.ext", or the bare stem."""
    stem = re.sub(r"^\d{1,3}[\s.\-_]+", "", path.stem)

    if " - " in stem:
        a, t = stem.split(" - ", 1)

        return t.strip(), a.strip()

    return stem.strip(), ""


def read_tags(path: pathlib.Path, art_dir: pathlib.Path) -> dict:
    """One file's card. Never raises; a file mutagen cannot read keeps its name."""
    title, artist = _from_name(path)
    row = {"path": str(path), "title": title, "artist": artist, "album": "",
           "ms": 0, "fmt": path.suffix[1:].upper(), "art": "", "n": 0,
           "_tags_v": TAGS_VERSION}

    try:
        import mutagen
    except ImportError:
        return row

    try:
        f = mutagen.File(str(path))
    except Exception:                                    # noqa: BLE001
        f = None

    if f is None:
        return row

    info = getattr(f, "info", None)

    if info is not None:
        row["ms"] = int(float(getattr(info, "length", 0) or 0) * 1000)
        row["q"] = SQ.of(f, path)

    tags = getattr(f, "tags", None) or {}

    def values(*keys):
        for k in keys:
            try:
                v = tags.get(k)
            except Exception:                            # noqa: BLE001
                v = None

            if v is None:
                continue

            v = getattr(v, "text", v)

            if isinstance(v, (list, tuple)):
                out = [str(x).strip() for x in v if str(x).strip()]
            else:
                out = [str(v).strip()] if str(v).strip() else []

            if out:
                return out

        return []

    def first(*keys):
        return (values(*keys) or [""])[0]

    def joined(*keys):
        return ", ".join(dict.fromkeys(values(*keys)))

    row["_said"] = [k for k, v in (("title", first("TIT2", "title", "TITLE", "\xa9nam")),
                                   ("artist", first("TPE1", "artist", "ARTIST", "\xa9ART")),
                                   ("album", first("TALB", "album", "ALBUM", "\xa9alb"))) if v]
    row["title"] = first("TIT2", "title", "TITLE", "\xa9nam") or row["title"]
    row["_id_artist"] = first("TPE1", "artist", "ARTIST", "\xa9ART") or row["artist"]   # the id keeps the first, as before
    row["artist"] = joined("TPE1", "artist", "ARTIST", "\xa9ART") or row["artist"]
    row["album"] = first("TALB", "album", "ALBUM", "\xa9alb")
    row["isrc"] = _isrc(tags)
    genre = first("TCON", "genre", "GENRE", "\xa9gen")

    if genre:
        row["genre"] = re.sub(r"^\(\d+\)\s*", "", genre)[:60]     # ID3v1's "(17)Rock": the name

    try:
        row["n"] = int(re.split(r"[/\s]", first("TRCK", "tracknumber", "TRACKNUMBER") or "0")[0] or 0)
    except ValueError:
        row["n"] = 0

    raw = picture_of(f)

    if raw:
        out = art_dir / (hashlib.sha1(str(path).encode()).hexdigest() + ".img")

        try:
            if out.exists() and out.stat().st_size != len(raw):     # its cover was changed: another name, so
                out = out.with_name(hashlib.sha1(str(path).encode() + raw).hexdigest() + ".img")    # no old picture is shown

            if not out.exists():
                art_dir.mkdir(parents=True, exist_ok=True)
                out.write_bytes(raw)

            row["art"] = out.as_uri()
        except OSError:
            pass

    row["tag_art"] = row["art"]

    return row


def picture_of(f) -> bytes | None:
    """The cover in a file mutagen has open: its front one, else its first; None without any."""
    tags = getattr(f, "tags", None) or {}

    try:
        pics = getattr(f, "pictures", None)

        if pics:
            return next((p for p in pics if p.type == 3), pics[0]).data

        if hasattr(tags, "getall"):
            got = tags.getall("APIC")

            return next((p for p in got if p.type == 3), got[0]).data if got else None

        if "covr" in tags:
            return bytes(tags["covr"][0])

        if "metadata_block_picture" in tags:
            import base64
            from mutagen.flac import Picture

            return Picture(base64.b64decode(tags["metadata_block_picture"][0])).data
    except Exception:                                    # noqa: BLE001
        pass

    return None


def _isrc(tags) -> str:
    """The recording's ISRC from ID3 TSRC (or TXXX:ISRC), Vorbis ISRC, MP4's iTunes atom or WM/ISRC; "" if none or malformed."""
    for k in ("TSRC", "TXXX:ISRC", "isrc", "ISRC", "----:com.apple.iTunes:ISRC", "WM/ISRC"):
        try:
            v = tags.get(k)
        except Exception:                                # noqa: BLE001
            v = None

        v = getattr(v, "text", v)

        for x in (v if isinstance(v, (list, tuple)) else [v] if v is not None else []):
            x = bytes(x).decode("utf-8", "replace") if isinstance(x, (bytes, bytearray)) else str(x)
            x = re.sub(r"[\s-]", "", x).upper()             # "US-UM7-19-00764" is written too

            if ISRC.fullmatch(x):
                return x

    return ""


def side_art(base: str, files: list[str]) -> dict[str, str]:
    """A folder's pictures for its songs, {lower stem: uri} plus "" for the folder's own:
    "Song.jpg" (yt-dlp's thumbnail) for "Song.flac", else cover.jpg, folder.jpg..."""
    pics = sorted(f for f in files if f.lower().endswith(IMAGES))

    if not pics:
        return {}

    out = {}

    for f in pics:
        stem = f.rsplit(".", 1)[0].lower()

        out.setdefault(stem, (pathlib.Path(base) / f).as_uri())

    folder = next((u for name in FOLDER_ART for stem, u in out.items() if stem.startswith(name)), "")

    if folder:
        out[""] = folder

    return out


def _side_art_of(was: dict, p: pathlib.Path, pics: dict) -> dict:
    """A scanned row's cover: its tag's, else its folder's (side_art)."""
    tag = was.setdefault("tag_art", was.get("art", ""))   # rows kept before 1.2.2: art was the tag's
    was["art"] = tag or pics.get(p.stem.lower()) or pics.get("", "")

    return was


def _side_words_of(was: dict, p: pathlib.Path, sides: dict) -> dict:
    """A scanned row's lyric file (FW.beside), and the names it gives where the tags have none."""
    side = sides.get(p.stem.lower(), "")

    try:
        at = [side, os.stat(side).st_mtime] if side else []
    except OSError:
        side, at = "", []

    if was.get("words_at", []) == at:
        return was

    own = was.setdefault("own", {k: was.get(k, "") for k in ("title", "artist", "album", "tid")})

    was.update(own, words=side, words_at=at)

    got = {k: v for k, v in FW.details(side).items() if k not in (was.get("_said") or [])} if side else {}

    if got:
        was.update(got)
        if "title" in got or "artist" in got:
            was["tid"] = _key(was["title"], was["artist"])

    return was


def _norm(path) -> str:
    """One spelling per path: Windows' case and either slash."""
    return os.path.normcase(os.path.normpath(str(path)))
