"""Sizes, limits and the log the rest share."""

from __future__ import annotations

import json
import os
import re
import sys


def _fmt(h: int) -> str:
    return f"bestvideo[height<={h}][vcodec^=avc1]/bestvideo[height<={h}]/best[height<={h}]"


FMT = _fmt(720)
WIDE = 640                 # frames and song files are kept this wide at most: set_width()
NVIDIA = sys.platform.startswith("linux") and os.path.exists("/proc/driver/nvidia/version")
KEEP_FOR = 7 * 86400       # which video a song has, kept this long
KEEP_NONE = 86400          # ...and that it has none: a wrong "none" heals in a day
PICK_V = 14                # picks made by an older pick() are asked again (what each version put right: the notes)
STILL_SHARE = 0.6          # this share of a video's storyboard frames looking alike: a still picture, not a video
STILL_OFF = 8.0            # ...where alike is a mean difference under this, 0-255, frames shrunk to 8x8
DRIFT = 0.35               # the picture is shown while it is this near the audio
LEAD = 5.0                 # a seek aims this far ahead at first (it stalls while it fetches); learnt after

# Settings ▸ Background ▸ Video cuts. What editors use (2026-10-22, docs notes): a flash to white
# (music videos, cuts on the beat), a dip to black, a zoom punch, a glitch, a cross-fade, a hard cut.
CUT_EFFECTS = ["flash", "dip", "zoom", "glitch", "fade", "cut"]
PLAYERS = ["Mild Lyrics", "all players"]   # Settings ▸ Background ▸ Video players
SHARPNESS = ["640", "720p", "1080p", "match screen"]   # Settings ▸ Background ▸ Video sharpness


def width_for(sharpness: str, screen_w: int) -> int:
    """How wide frames are kept for a Video sharpness: 640 as ever, 1280, 1920, or the
    screen's own width up to 1920."""
    if sharpness == "720p":
        return 1280

    if sharpness == "1080p":
        return 1920

    if sharpness == "match screen":
        return max(640, min(1920, int(screen_w)) & ~1)

    return 640


FX = {"flash": (0.04, 0.40), "dip": (0.22, 0.35), "zoom": (0.04, 0.35), "glitch": (0.03, 0.30)}

#     (rise to its height, fall from the switch); dip rises before the switch, the rest peak at it
FADE = 0.6                 # fade: a cut cross-fades, and the picture fades in and out, over this long
CUT_LEAD = 0.35            # a cut the map knows of is noticed this far ahead (one poll is 250ms)
DISK_LAND = 0.1            # ...and, from a file, sought this long before the song gets there (a seek's landing)
LAND = 8.0                 # the longest a seek is waited for before it is tried again
SONG_LEAD = 0.1            # a song-clock file's seek aims this far on at first; learnt from its frames
STILL_PART = 0.45          # a visualiser: this share of the picture (bars trimmed) alike in all three previews
STILL_DIM = 6.0            # a preview darker than this (mean, 0-255) is black, not a dimmed picture
STILL_GAIN = 3.0           # nor is one this many times darker than the brightest
STILL_FADE = 0.95          # a dimmed preview this alike to the brightest once rescaled: a fade (real videos ≤0.89)
SLIDES = 0.2               # bits a pixel a second under this: a slideshow of stills (2026-11-24: NI4NI 0.11 at
                           # 720p60; real 720p videos 0.6-1.0 over the five kept, the lowest pick fetched 0.45)
SAME_LEN = 3.0             # no captions: a video this near the song's length runs on its clock
NOT_IT = re.compile(r"\b(lyrics?|audio|visuali[sz]er|live|cover|remix|slowed|sped|reverb|karaoke|reaction|"
                    r"8d|nightcore|instrumental|a[\s-]?capp?ella|teaser|trailer|behind the scenes|making of|"
                    r"dance practice|choreograph\w*|performance|acoustic|tutorial|letra|legendad\w*|"
                    r"sessions?|songline|unplugged|tiny desk|interview|commentary|rehearsal|in studio|"
                    r"traduc\w*|paroles|vietsub|engsub|eng sub|sub espa\w*|перевод|текст)\b"
                    r"|가사|해석|歌詞|和訳|翻訳|中字|中文|翻译|字幕", re.I)    # lyric videos, also as fans title them

# someone else's film set to the song, on a channel that is not the artist's (fan animators have the ✓ too)
FAN = re.compile(r"\b(minecraft|roblox|fortnite|fnaf|gacha|sfm|[agmp]mv|fan[\s-]?(?:made|video|animation)|parody|"
                 r"un[\s-]?official)\b", re.I)
FILLER = {"official", "music", "video", "videoclip", "clip", "mv", "m", "v", "hd", "hq", "4k", "uhd", "remastered",
          "remaster", "feat", "ft", "featuring", "prod", "explicit", "clean"}
TRACK_NO = re.compile(r"(?:^|[-–—|:]\s*)(?:track\s*)?#?\d{1,2}\s*(?:[-–—|:.]\s|$)", re.I)  # "Album - 11 - Song"
OFFICIAL = re.compile(r"official\s+(?:music\s+)?video|music\s+video|\bm/?v\b", re.I)
FILM = re.compile(r"official\s+(?:[\w-]+\s+){0,2}video|short\s+film", re.I)   # "Thriller (Official 4K Video)"
FILM_MAX = 45 * 60         # a short film the song is in (Thriller's is 13:42), matched by its sound
LOG: list = [None]         # the window's follow_log("video", …), so a report can be read off follow.log


def keep_json(path, got) -> None:
    """`got` kept on disk, written beside the file and then put in place, so a stop midway leaves
    the old one whole; not written where it cannot be."""
    tmp = path.with_name(path.name + ".tmp")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(got if isinstance(got, str) else json.dumps(got), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def log(ev: str, **kw) -> None:
    """A row in the window's follow.log, once it has set LOG."""
    if LOG[0] is not None:
        try:
            LOG[0](ev, **kw)
        except Exception:                                # noqa: BLE001
            pass


def _squash(s: str) -> str:
    """Letters and digits only, to find a name inside another ("FettyWapVEVO")."""
    return re.sub(r"[\W_]+", "", (s or "").casefold())


def _words(s: str) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"['’]", "", (s or "").casefold()))


def _titled(raw: str, need: list[str], people: set[str]) -> bool:
    """Whether the song's words stand on their own in a video title: "Linkin Park - Lost (Official…)",
    not "LOST IN THE ECHO". Beside them only punctuation, the artist's words or FILLER."""
    toks = re.findall(r"[^\W_]+|[^\w\s]", re.sub(r"(?<=\w)['’](?=\w)", "", (raw or "").casefold()))
    n = len(need)

    for i in range(len(toks) - n + 1):
        if toks[i:i + n] != need:
            continue

        near = [toks[i - 1] if i else "", toks[i + n] if i + n < len(toks) else ""]

        if all(not t or not re.match(r"[^\W_]", t) or t in people or t in FILLER for t in near):
            return True

    return False
