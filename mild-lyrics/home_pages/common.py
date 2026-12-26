"""What the pages share: inks, tabs, and dates and names in words. Imports nothing of home_page,
which is built on this folder."""

from __future__ import annotations

import colorsys
import re
import time
from datetime import date, datetime

from PyQt6.QtGui import QColor, QFont

from music import play_log as PLG

W_ = QFont.Weight
INK = QColor(234, 234, 234)
DARK = QColor(20, 20, 25)
KIND_LABEL = {"w": "Word-by-word", "l": "Line", "r": "Romanised", "n": "No lyrics"}
MIX_PATIENCE = 8.0      # seconds a mix waits for the rest of its data before showing what it has
GENRE_TOP = 10          # a genre page's songs shown before "Show all"
GENRE_RETRY = 20.0      # seconds before a genre page that failed asks again
LOGOS_KEPT = 4          # artists whose logo stays made (artist_logo)
FILTERS = ["All", "Word-by-word", "Line", "No lyrics"]
SORTS = {"TITLE": "title", "ARTIST": "artist", "ALBUM": "album", "QUALITY": "fmt", "PLAYS": "plays",
         "LYRICS": "lyrics", "TIME": "ms"}        # the list headers a click sorts by (Home.by_sort)
NO_DIRS = "\n"          # home_local_dirs once every folder is removed: not the unset ""
LINE_LIFT = 0.5         # GR.score_song a lyric hit needs, on its line, to lead a search with its song
MEDLEY = re.compile(r"\s/\s|medley", re.I)     # "Holiday / Boulevard of Broken Dreams": no version of either
SEARCH_TABS = ["Top results", "Songs", "On this computer", "Artists", "Albums", "Lyrics", "YouTube"]
HERE = ["All", "On this computer"]

TITLES = {"queue": "Queue", "charts": "Charts", "recent": "Recently played", "songs": "Songs",
          "artists": "Artists", "albums": "Albums", "playlists": "Playlists", "lyrics": "Saved lyrics",
          "local": "On this computer", "stats": "Your stats", "liked": "Liked songs", "words": "Lyrics",
          "artist_top": "Top songs", "credit": "Credits", "stations": "Radio", "sound": "Sound"}


class Ctx(list):
    """The list a row belongs to: compared and hashed by identity, so a row that holds it
    can be compared, and printed, without walking back into itself."""
    __eq__ = object.__eq__
    __ne__ = object.__ne__
    __hash__ = object.__hash__

    def __repr__(self) -> str:
        return f"<{len(self)} rows>"


def out_now(rows: list) -> list:
    """Rows without a pre-release's songs that are not out yet."""
    return [r for r in rows or [] if not r.get("locked")]


def tid_of(uri: str) -> str:
    """A Spotify track uri's id, "" for any other."""
    uri = uri or ""

    return uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else ""


PLAIN = (str, int, float, bool, tuple, frozenset)


def same_key(a: tuple, b: tuple) -> bool:
    """Whether two keys name the same thing: words and numbers by value, a list or dict only when
    it is the very same one."""
    return len(a) == len(b) and all(x is y or (isinstance(x, PLAIN) and x == y) for x, y in zip(a, b))


def words_key(item: dict) -> str:
    """What a song's fetched lyrics are kept under (Home.words): its uri, else its names."""
    return item.get("uri") or item.get("name", "") + "|" + item.get("sub", "")


def shade(c: QColor, light: float, sat: float | None = None) -> QColor:
    """A colour's hue at another lightness, at least `sat` saturated."""
    h, _l, s = colorsys.rgb_to_hls(c.redF(), c.greenF(), c.blueF())
    s = s if sat is None else max(s, sat)
    r, g, b = colorsys.hls_to_rgb(h, light, min(1.0, s))

    return QColor(int(r * 255), int(g * 255), int(b * 255))


def _when(t: float) -> str:
    """When epoch time t was, by the calendar ("today", "3 days ago", "05 Dec 2026").
    Not _ago below, which takes seconds elapsed."""
    days = (date.today() - date.fromtimestamp(t)).days

    if days <= 0:
        return "today"

    if days == 1:
        return "yesterday"

    if days < 7:
        return f"{days} days ago"

    if days < 14:
        return "last week"

    if days < 60:
        return f"{days // 7} weeks ago"

    return time.strftime("%d %b %Y", time.localtime(t))


def initials(name: str) -> str:
    """A person's initials for a picture they lack: first and last name, letters only, a nickname in
    quotes or brackets left out. Daniel "Sahaj" Ticotin was D\", now DT."""
    bare = re.sub(r"[\"“”„«»]\s*[^\"“”„«»]*[\"“”„«»]|[\(\[][^\)\]]*[\)\]]", " ", name or "")
    words = [m.group(0) for m in (re.search(r"[^\W_]", w) for w in bare.split()) if m]

    if not words:
        words = re.findall(r"[^\W_]", name or "")[:1]

    return ((words[0] + words[-1]) if len(words) > 1 else "".join(words[:1]) or "?").upper()


def release_at(iso: str) -> float:
    """Epoch seconds of Spotify's release moment for a pre-release, 0 when there is none."""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else 0.0
    except (ValueError, OSError, OverflowError):     # OSError: a day before 1970, on Windows
        return 0.0


def release_day(t: float) -> str:
    """"31 October 2026" in local time (no %-d: Windows has none)."""
    lt = time.localtime(t)

    return f"{lt.tm_mday} {time.strftime('%B %Y', lt)}"


def day_words(iso: str) -> str:
    """A catalogue's release date in words, read as written: "26 September 1969", "March 2003" for
    a month alone, "" for a year alone or none. Not through release_at: Windows has no epoch
    seconds before 1970, and Abbey Road's page raised."""
    m = re.match(r"(\d{4})-(\d{2})(?:-(\d{2}))?", iso or "")

    if not m:
        return ""

    try:
        d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
    except ValueError:                                  # Deezer's "0000-00-00"
        return ""

    return f"{d.day} {d.strftime('%B %Y')}" if m.group(3) else d.strftime("%B %Y")


def dotted(bits: list) -> list:
    """Caption bits with " · " between them, the empty ones left out."""
    out: list = []

    for b in bits:
        if b:
            out += ([" · "] if out else []) + [b]

    return out


def out_on(t: float) -> str:
    """A tile's "Out 31 Oct", with the year only when it is not this one."""
    lt = time.localtime(t)

    return f"Out {lt.tm_mday} {time.strftime('%b', lt)}" + (
        "" if lt.tm_year == time.localtime().tm_year else f" {lt.tm_year}")


def join_names(names: list) -> str:
    """Artists as shown: "A", "A & B", "A, B & C"."""
    names = [n for n in names if n]

    return "" if not names else names[0] if len(names) == 1 else ", ".join(names[:-1]) + " & " + names[-1]


FEAT_IN_TITLE = re.compile(r"[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^)\]]+)[\)\]]", re.I)
CREDIT = re.compile(r"\s*(?:,|&|\+|\bfeat\.?(?=\s)|\bft\.?(?=\s)|\bfeaturing\b|\bwith\b|\s[xX]\s)\s*")


def edition_words(title: str) -> set[str]:
    """What a title's brackets say about its edition: "(Deluxe Version)" -> {"deluxe"}."""
    said = " ".join(re.findall(r"[\(\[]([^)\]]*)[\)\]]", title or "")).lower()

    return set(re.findall(r"\w+", said)) - {"version", "edition", "the"}


def credit_names(text: str) -> list[str]:
    """A credit line cut at every joiner, for lookups only (it cuts "Simon & Garfunkel" too)."""
    return [n.strip() for n in CREDIT.split(text or "") if n and n.strip()]


def band_names(text: str) -> list[str]:
    """What credit_names cuts that may be one act: the line up to a "feat.", then up to its first comma
    ("Earth, Wind & Fire"; "Dimitri Vegas & Like Mike" of a line that goes on)."""
    line = re.split(r"\s*\b(?:feat\.?|ft\.?|featuring)\s", text or "", maxsplit=1, flags=re.I)[0].strip()

    return [n for n in dict.fromkeys((line, line.split(",")[0].strip())) if len(credit_names(n)) > 1]


def suggest_fits(sugg: dict | None, names: list[str]) -> bool:
    """Whether Spotify's suggestions are by one of `names`: they follow Spotify's own player,
    which can sit on an old song while another player plays."""
    want = {n.casefold() for n in names if n}

    return bool(want) and any(want & {n.casefold() for n in credit_names(t.get("sub", ""))}
                              for t in (sugg or {}).get("top") or [])


def _quiet(fn, *a) -> None:
    """Run it; a failure is nobody's business (a courtesy call to a service)."""
    try:
        fn(*a)
    except Exception:                                       # noqa: BLE001
        pass


def _ago(secs: float) -> str:
    """How long ago, in the one unit that fits."""
    for n, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if secs >= n:
            k = int(secs // n)

            return f"{k} {unit}{'s' if k != 1 else ''} ago"

    return "just now"


def _row_of(r: dict) -> dict:
    """A play-log row as an item. Its length is the upload heard, not the catalogue's."""
    uri = r.get("uri") or ""

    return {"kind": "local" if r.get("path") else "track" if uri else "song",
            "uri": uri, "path": r.get("path", ""), "name": r.get("title", ""),
            "sub": r.get("artist", ""), "art": r.get("art", ""), "ms": (r.get("len") or 0) * 1000, "heard": True,
            "t": r.get("t", 0), "player": r.get("player", ""), "album": r.get("album", ""),
            "artists": [{"name": a, "uri": ""} for a in PLG.artists_of(r.get("artist", ""))],
            **({"_track": r["_track"]} if r.get("_track") else {})}
