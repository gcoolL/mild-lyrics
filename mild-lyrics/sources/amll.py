"""amll-ttml-db: its index, its files, and which lines are the second voice's, borrowed
from it for documents that do not say. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.parse

import lyric_doc as SL
from .asking import _walking
from .folders import _put, _touch, CACHE_DIR
from .judging import _key
from .names import _norm, _song_key
from .store import _duet_path
from .ttml import parse_ttml
from .web import _get

REVISION = 1
AMLL_RAW = "https://raw.githubusercontent.com/amll-dev/amll-ttml-db/main"
AMLL_INDEX = CACHE_DIR / "amll-index.json"
AMLL_INDEX_TTL = 7 * 86400

AMLL_REST = 600.0                       # seconds an index that did not download is left alone
_amll_rest = [0.0]                      # until then (monotonic)
_amll_lock = threading.Lock()           # one download, however many walks find it old
_amll_kept: list = [None, {}]           # (when the index was written, its size), what it holds


def _amll_read() -> dict:
    """The index on disk, parsed once for as long as it is the same file: 13000 rows, asked for
    several times a song. Read only."""
    st = AMLL_INDEX.stat()
    now = (str(AMLL_INDEX), st.st_mtime_ns, st.st_size)

    if _amll_kept[0] != now:
        _amll_kept[:] = [now, json.loads(AMLL_INDEX.read_text(encoding="utf-8"))]

    return _amll_kept[1]


def _amll_fresh() -> dict | None:
    """The index on disk while it is under AMLL_INDEX_TTL old, else None."""
    try:
        if time.time() - AMLL_INDEX.stat().st_mtime < AMLL_INDEX_TTL:
            return _amll_read()
    except Exception:                                    # noqa: BLE001
        pass

    return None


def _amll_rows(blob: bytes) -> dict:
    """amll-ttml-db's index file as {title+artist: raw lyric file}; an odd row is passed over."""
    out: dict[str, str] = {}

    for line in blob.decode("utf-8", "replace").splitlines():
        try:
            rec = json.loads(line)
            meta = {k: v for k, v in (rec.get("metadata") or []) if isinstance(v, list)}
            f = rec.get("rawLyricFile")
        except Exception:                                # noqa: BLE001
            continue

        if not f:
            continue

        for name in meta.get("musicName") or []:
            for art in meta.get("artists") or []:
                out.setdefault(f"{_song_key(name)}\x00{_norm(art)}", f)

    return out


def amll_index() -> dict:
    """title+artist -> raw lyric file, from amll-ttml-db's own index; the old one where a new
    one cannot be had."""
    got = _amll_fresh()

    if got is not None:
        return got

    with _amll_lock:
        got = _amll_fresh()                 # another walk may have fetched it meanwhile

        if got is not None:
            return got

        blob = None

        if time.monotonic() >= _amll_rest[0]:
            blob = _get(f"{AMLL_RAW}/metadata/raw-lyrics-index.jsonl", "application/x-ndjson")

            if not blob and _walking():
                _amll_rest[0] = time.monotonic() + AMLL_REST

        if not blob:
            try:
                return _amll_read()
            except Exception:                            # noqa: BLE001
                return {}

        out = _amll_rows(blob)

        _put(AMLL_INDEX, json.dumps(out))

        return out


def from_amll(tid: str, meta: dict, local=None) -> dict | None:
    if tid:
        raw = _get(f"{AMLL_RAW}/spotify-lyrics/{urllib.parse.quote(tid)}.ttml",
                   "application/xml")

        if raw:
            doc = parse_ttml(raw)

            if doc:
                return doc

    title, artist = meta.get("title") or "", meta.get("artist") or ""

    if not title or not artist:
        return None

    idx = amll_index()

    if not idx:
        return None

    for art in re.split(r"\s*[,;/&]\s*|\s+feat\.?\s+|\s+x\s+", artist):
        f = idx.get(f"{_song_key(title)}\x00{_norm(art)}")

        if f:
            raw = _get(f"{AMLL_RAW}/raw-lyrics/{urllib.parse.quote(f)}", "application/xml")

            if raw:
                doc = parse_ttml(raw)

                if doc:
                    return doc

    return None


from_amll.credits_people = True


DUET_TTL = 30 * 86400


def duet_flags(lines: list[dict], tid: str, meta: dict, enabled=None):
    """Recover the second-voice flag from amll-ttml-db for documents with no
    flags at all; a list of bools, or None."""
    if enabled is not None and "amll" not in enabled:
        return None

    if not lines or any(ln.get("opposite") for ln in lines):
        return None

    try:
        path = _duet_path(tid)
        rec = json.loads(path.read_text(encoding="utf-8"))

        if rec.get("rev") == REVISION and (
                rec.get("flags") or time.time() - float(rec.get("at") or 0) < DUET_TTL):
            _touch(path)

            got = rec.get("flags")

            return _tie_backing(lines, list(got)) if got else None
    except Exception:
        pass

    flags = None

    try:
        doc = from_amll(tid, meta or {})

        if doc:
            theirs = SL.timeline(doc)
            flags = _transfer(lines, theirs)
    except Exception:
        flags = None

    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        _duet_path(tid).write_text(
            json.dumps({"rev": REVISION, "at": time.time(), "flags": flags}),
            encoding="utf-8")
    except Exception:
        pass

    return flags


def _lead_of(lines: list[dict], i: int) -> int:
    """The line an ad-lib belongs to, where the list does not say.

    Only for flags cached before lines carried a group, and for line lists
    somebody built by hand. Nearest by start time, which is what "written as
    part of that line" comes out as once the document is flattened.
    """
    here = lines[i].get("start")
    best, how = -1, None

    for j, ln in enumerate(lines):
        if ln.get("background"):
            continue

        d = abs((ln.get("start") or 0.0) - (here or 0.0))

        if how is None or d < how:
            best, how = j, d

    return best


def _tie_backing(lines: list[dict], flags: list[bool]) -> list[bool]:
    """Give every ad-lib the side its line hangs off."""
    rows = list(enumerate(lines))[:len(flags)]
    side = {ln.get("group"): flags[i] for i, ln in rows
            if not ln.get("background") and ln.get("group") is not None}

    for i, ln in rows:
        if not ln.get("background"):
            continue

        if ln.get("group") in side:
            flags[i] = side[ln["group"]]
        else:
            j = _lead_of(lines, i)
            flags[i] = flags[j] if 0 <= j < len(flags) else False

    return flags


def _transfer(ours: list[dict], theirs: list[dict]):
    """Copy their per-line flag onto ours by text alignment, ad-libs left out
    and given their line's answer."""
    from difflib import SequenceMatcher

    if not theirs or not any(ln.get("opposite") for ln in theirs):
        return None

    mine = [i for i, ln in enumerate(ours) if not ln.get("background")]
    yours = [j for j, ln in enumerate(theirs) if not ln.get("background")]

    if not mine or not yours:
        return None

    a = [_key(ours[i].get("text", "")) for i in mine]
    b = [_key(theirs[j].get("text", "")) for j in yours]
    sm = SequenceMatcher(None, a, b, autojunk=False)
    out = [False] * len(ours)
    matched = 0

    for i, j, n in sm.get_matching_blocks():
        for k in range(n):
            out[mine[i + k]] = bool(theirs[yours[j + k]].get("opposite"))

            matched += 1

    if matched < 0.6 * len(mine) or not any(out):
        return None

    return _tie_backing(ours, out)
