"""Under which spelling a song is scrobbled: Last.fm has a page for each, and most people's plays are on one.
From PR #18 (slxxpy). Notes: docs/notes/mild-lyrics/online/lastfm.md, 2026-12-25."""

from __future__ import annotations

import re
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor

PAGE = "https://www.last.fm/music/{}/_/{}"
# A browser's: under a program's own name most asks got a page that checks for one (6 of 8, 2026-12-25). The
# API's own answer (track.getInfo) needs a paid account.
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/131.0.0.0 Safari/537.36",
           "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.9",
           "Accept-Encoding": "gzip"}
COUNTS = re.compile(rb'js-abbreviated-counter"\s+title="([\d,]+)"')      # listeners, then scrobbles
GUEST = re.compile(r"\s*[(\[]\s*(?:feat|ft|featuring|with)\b\.?\s[^)\]]*[)\]]", re.I)
BETWEEN = re.compile(r"\s*,\s*|\s+&\s+|\s+(?:feat\.?|ft\.?|featuring|with|x)\s+", re.I)
TIMEOUT = 8.0
CHUNK = 16384
READ_MAX = 300_000          # bytes of a page's html: the counts are about 35,000 in
AT_ONCE = 4
MOST = 8                    # spellings asked about, at most
TIMES = 2                   # another spelling needs this many times the plays of the player's own


def _credits(artist: str, names: list) -> list[str]:
    """The ways an artist line is written: as it is, with commas, and the lead alone. `names`: the player's own
    list, where it has one of several; a name in it is whole ("Tyler, The Creator")."""
    parts = names if len(names) > 1 else [p.strip() for p in BETWEEN.split(artist) if p.strip()]

    return list(dict.fromkeys(a for a in (artist, ", ".join(parts), parts[0] if parts else "") if a))


def spellings(artist: str, track: str, names=(), native=None) -> list[tuple[str, str]]:
    """(artist, track) as this recording may be written on Last.fm, the player's own first. `native`: its
    (title, artist) at home, where the player translates them."""
    out = []

    def add(by: str, title: str, people: list) -> None:
        bare = " ".join(GUEST.sub("", title).split())

        out.extend((a, t) for a in _credits(by.strip(), people) for t in dict.fromkeys((title.strip(), bare)) if t)

    add(artist, track, [str(n).strip() for n in names or [] if str(n).strip()])

    if native and native[0] and native[1]:
        add(str(native[1]), str(native[0]), [])

    seen: dict = {}

    for by, title in out:
        seen.setdefault((by.casefold(), title.casefold()), (by, title))

    return list(seen.values())[:MOST]


def _path(name: str) -> str:
    return urllib.parse.quote_plus(name).replace("%2B", "%252B")        # its own pages write "+44" so


def plays(artist: str, track: str) -> int | None:
    """How often a spelling was scrobbled, off its page: 0 where it has none, None where Last.fm did not say."""
    req = urllib.request.Request(PAGE.format(_path(artist), _path(track)), headers=HEADERS)
    html = b""

    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            unzip = zlib.decompressobj(31) if r.headers.get("Content-Encoding") == "gzip" else None

            while len(html) < READ_MAX and len(COUNTS.findall(html)) < 2:
                got = r.read(CHUNK)

                if not got:
                    break

                html += unzip.decompress(got) if unzip else got
    except urllib.error.HTTPError as exc:
        return 0 if exc.code == 404 else None
    except (OSError, ValueError, zlib.error):
        return None

    got = COUNTS.findall(html)

    return int(got[1].replace(b",", b"")) if len(got) > 1 else None


def most_played(ways: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The spelling to scrobble under: the player's own (the first), or one with TIMES its plays. None where
    any of them went unanswered: the one missing may be the one."""
    if len(ways) < 2:
        return ways[0] if ways else None

    with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
        said = list(pool.map(lambda w: plays(*w), ways))

    if None in said:
        return None

    top = said.index(max(said))

    return ways[top] if said[top] > 0 and said[top] >= TIMES * said[0] else ways[0]
