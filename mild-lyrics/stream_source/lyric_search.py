"""A song found by words out of its lyrics."""

from __future__ import annotations

import concurrent.futures as CF
import re
import time

from PyQt6.QtCore import pyqtSignal, QObject

import lyric_sources as LS
from .deezer import _dz_track, _song_title_key, VERSION_TAG
from .web import _get, _laned, DZ, norm, Pool

LYRIC_ROWS = 5      # songs a lyric search keeps
VERSION_SHARE = 0.6     # a title is another version of a song's when the shorter is this much of the longer


def lyric_key(name: str, artist: str) -> tuple[str, str]:
    """A song as Apple's lyric search and the catalogue both name it: its title without a version or
    feat tag (Apple's "[Epic Trailer Version]" is Deezer's "(Epic Trailer Version)"), its lead artist."""
    m = VERSION_TAG.match(name or "")

    return _song_title_key(m.group(1) if m else name or ""), norm(re.split(r",|&", artist or "")[0])


def title_words(name: str) -> list[str]:
    """A song title's words, its version or feat tag dropped and its brackets opened:
    "(I Just) Died in Your Arms [Epic Trailer Version]" is i just died in your arms."""
    m = VERSION_TAG.match(name or "")

    return norm(re.sub(r"[\(\)\[\]]", " ", m.group(1) if m else name or "")).split()


ODD_TAKE = re.compile(r"instrumental|karaoke|re-?record|\blive\b|acoustic|remix|sped|slowed|nightcore|"
                      r"\bdemo\b|a ?cappella|\bpiano\b|lullaby|8-?bit", re.I)


def odd_take(name: str) -> bool:
    """A take other than the song's own recording, by its tags: "Tainted Love (Instrumental)", "I Will
    Survive (Rerecorded)", "- Live". A remaster, an edit or a single version is the recording itself."""
    tags = re.findall(r"[\(\[]([^\)\]]*)[\)\]]|\s-\s(.*)$", name or "")

    return any(ODD_TAKE.search(a or b) for a, b in tags)


def plain_take(name: str) -> bool:
    """A title with no tag at its end but a feat clause: "Tainted Love", not "Tainted Love (… Retouch)";
    "(I Just) Died In Your Arms" is untagged."""
    t = re.sub(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s[^\)\]]*[\)\]]", "", name or "", flags=re.I)

    return not VERSION_TAG.match(t)


def one_song_title(a: list[str], b: list[str]) -> bool:
    """Two titles' words (title_words) name one song: the shorter runs unbroken in the longer and is
    most of it. Smokie's "(I Just) Died in Your Arms Tonight" is Cutting Crew's "(I Just) Died In Your
    Arms"; Amerie's "I Just Died" is not."""
    short, long_ = sorted((a, b), key=len)
    n = len(short)

    if not n or n < VERSION_SHARE * len(long_):
        return False

    return any(long_[i:i + n] == short for i in range(len(long_) - n + 1))


_FIRST = r"(?:the\s+)?(?:original|orig|og|first|1st|oldest|earliest)(?:\s+(?:version|recording|release|one))?"
_FIRST_HEAD = re.compile(rf"^\s*[\(\[]?\s*{_FIRST}(?!\w)\s*[\)\]]?\s*[,:\-–—]?\s*", re.I)
_FIRST_TAIL = re.compile(rf"\s*[,:\-–—]?\s*[\(\[]?\s*(?<!\w){_FIRST}\s*[\)\]]?\s*$", re.I)


def asks_first(q: str) -> tuple[str, bool]:
    """`q` without a word at either end asking for a song's first recording ("original", "og", "1st"...), and
    whether it had one. Not a bare "1" (lines end in numbers), nor "v1" (Apple finds less with it)."""
    for at in (_FIRST_HEAD, _FIRST_TAIL):
        rest = at.sub("", q or "", count=1).strip()

        if rest != (q or "").strip() and rest:
            return rest, True

    return (q or "").strip(), False


LYRIC_DEEP = 2          # pages of 25 Apple is asked for when the first recording is wanted


def apple_lyric_search(q: str, sung: dict | None = None, deep: bool = False) -> list[dict]:
    """Songs whose lyrics hold the words of `q`, by Apple Music's search, each as its Deezer track with the
    matching line as "line". `sung`, if given, gets every song found: lyric_key -> (release date, place, name,
    artist). `deep` asks for LYRIC_DEEP pages. Raises when Apple cannot be asked."""
    tok = LS._apple_token()

    if not tok:
        raise OSError("no Apple Music key")

    def ask(off: int):
        more = dict(limit=25, offset=off) if deep else dict(limit=15)

        return LS._amp(tok, "search?" + LS._qs(term=q, types="songs", **more) + "&with=lyrics", "")

    if deep:
        with CF.ThreadPoolExecutor(LYRIC_DEEP) as ex:
            pages = list(ex.map(ask, range(0, 25 * LYRIC_DEEP, 25)))
    else:
        pages = [ask(0)]

    if pages[0] is None:
        raise OSError("Apple Music did not answer")

    rows, seen, codes = [], {}, {}
    hits = [d for got in pages if got for d in ((got.get("results") or {}).get("songs") or {}).get("data") or []]

    for place, d in enumerate(hits):
        at = d.get("attributes") or {}
        line = next((s_.get("text", "") for s_ in (d.get("meta") or {}).get("snippets") or []
                     if s_.get("kind") == "lyric" and s_.get("text")), "")

        if not line:
            continue                                        # matched by its name, not its words

        k = lyric_key(at.get("name", ""), at.get("artistName", ""))
        day = at.get("releaseDate") or "9999"

        if sung is not None and (k not in sung or day < sung[k][0]):
            sung[k] = (day, sung[k][1] if k in sung else place, at.get("name", ""), at.get("artistName", ""))

        if not at.get("isrc"):
            continue

        codes.setdefault(k, []).append(at["isrc"])

        m = VERSION_TAG.match(at.get("name", ""))

        if k in seen:                                       # another release of the same song:
            if seen[k][1] and not m:                        # the plain one over a cast or live take
                rows[seen[k][0]] = (at, line)
                seen[k] = (seen[k][0], False)

            continue

        seen[k] = (len(rows), bool(m))

        rows.append((at, line))

    medley = re.compile(r"\s/\s|medley", re.I)    # "Holiday / Boulevard of Broken Dreams"
    rows = sorted(rows, key=lambda r: bool(medley.search(r[0].get("name", ""))))[:LYRIC_ROWS]
    get = _laned(_get)

    def as_deezer(row) -> dict | None:
        at, line = row
        t = None

        same = codes[lyric_key(at.get("name", ""), at.get("artistName", ""))]

        # Deezer lacks some releases' codes (In the End's first): another release's then
        for code in list(dict.fromkeys([at["isrc"], *same]))[:3]:
            try:
                t = _dz_track(get(f"{DZ}/track/isrc:{code}"))
            except (OSError, ValueError):
                continue

            if t is not None:
                break

        if t is None:
            return None

        return dict(t, line=line, art=t.get("art") or (LS.apple_art(at["artwork"], 600) if at.get("artwork") else ""))

    with CF.ThreadPoolExecutor(4) as ex:
        return [t for t in ex.map(as_deezer, rows) if t]


class LyricSearch(QObject):
    """apple_lyric_search per query, off the paint thread; the last few kept."""
    done = pyqtSignal()
    KEEP = 1800                    # s
    off = staticmethod(lambda: False)       # offline: nothing asked

    def __init__(self) -> None:
        super().__init__()

        self.data: dict[str, tuple[float, list]] = {}
        self._busy: set[str] = set()
        self._pool = Pool(2)

    def search(self, q: str) -> None:
        q = q.strip()
        got = self.data.get(q)

        if self.off() or q in self._busy or (got and time.time() - got[0] < self.KEEP):
            return

        self._busy.add(q)
        self._pool.submit(self._look, q)

    def found(self, q: str) -> list[dict] | None:
        got = self.data.get(q.strip())

        return got[1] if got else None

    def sung_in(self, q: str) -> dict:
        """Every song Apple found the words of `q` in (apple_lyric_search's `sung`); empty until it answers."""
        got = self.data.get(q.strip())

        return got[2] if got else {}

    def _look(self, q: str) -> None:
        sung: dict = {}

        try:                                                # "...in your arms original": deeper, as typed
            rows = apple_lyric_search(q, sung, deep=asks_first(q)[1])
        except Exception:                                    # noqa: BLE001
            rows = None

        self._busy.discard(q)
        if rows is None:
            return

        if len(self.data) > 40:
            self.data.pop(next(iter(self.data)))

        self.data[q] = (time.time(), rows, sung)

        self.done.emit()
