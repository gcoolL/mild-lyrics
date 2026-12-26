"""What is kept on disk about a song: the walk's answer, a file dropped on it, the source
picked for it. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import pathlib
import re
import threading
import time

import lyric_doc as SL
from .asking import _ONCE, _ONCE_LOCK
from .folders import (
    _cache_root, _dict_in, _put, _touch, _unlink, CACHE_DIR, HIT_TTL, MISS_TTL, SWEEP_EVERY,
)
from .furniture import _translations
from .judging import _items, quality, wordless
from .origin import CJK_SOURCES, spicy_stale, unblended
from .qq import _qq_rests
from .ranking import bases_key, BLENDS, syncs_key
from .spicy import _spicy_fresh, _sweep_spicy

# The stored walks' own revision: bumped when the PICK changes, so a song is
# walked again the next time it plays rather than keeping a choice the rules
# no longer make. Apart from REVISION so the duet flags are not asked again
# with it. 2: credits read as lyric, and _fullest's letters-only shortness
# (Beat It went to NetEase over BiniLyrics on both counts). 3: Kuwo's
# "Role：Name" credit runs kept as lyric. 4: three-ways named for a donor that
# lent nothing, and look-alike letters (2026-11-19 notes). 5: LRCLIB's word syncs
# (Lyricsfile); a 4 that already holds word timing stands (PICK_KEEPS).
PICK_REVISION = 5
PICK_KEEPS = {4: "syllable"}


ALIGN_DIR = _cache_root() / "aligned"
DROP_DIR = _cache_root() / "dropped"
# A file somebody dropped is their own work, kept under its own revision so a
# change to how derived caches are stamped can never throw it away.
DROP_REV = 1
SOURCE_FILE = _cache_root() / "sources.json"


_kept_lock = threading.Lock()


def _kept(path: pathlib.Path, tid: str) -> str:
    """What `path` ({track: something}) says of a track, or ''."""
    return str(_dict_in(path).get(tid) or "") if tid else ""


def _keep(path: pathlib.Path, tid: str, value: str) -> None:
    """Remember `value` for a track in `path`; '' forgets it."""
    if not tid:
        return

    with _kept_lock:
        got = _dict_in(path)

        if value:
            got[tid] = value
        else:
            got.pop(tid, None)

        _put(path, json.dumps(got))


def pinned_source(tid: str) -> str:
    """The copy this track was aligned against last time, or ''."""
    return _kept(SOURCE_FILE, tid)


def pin_source(tid: str, url: str) -> None:
    """Remember that this track was aligned against `url`; '' forgets it, once that copy is gone."""
    _keep(SOURCE_FILE, tid, url)


PICK_FILE = _cache_root() / "picks.json"


def song_pick(tid: str) -> str:
    """The source picked for this track on its Song page (Use), or '' for the walk's own pick."""
    return _kept(PICK_FILE, tid)


def pick_for_song(tid: str, name: str) -> None:
    """Remember `name` as this track's source; '' forgets it."""
    _keep(PICK_FILE, tid, name)


def _cache_path(tid: str) -> pathlib.Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", tid or "unknown")[:64]

    return CACHE_DIR / f"{safe}.json"


def _cached(tid: str, touch: bool = True):
    """The stored answer for a track, or None: a miss ages from when it was
    taken (six hours), a hit from when it was last read."""
    path = _cache_path(tid)
    rec = _dict_in(path)

    if not rec:
        return None

    if rec.get("rev") != PICK_REVISION and not (
            rec.get("doc") and PICK_KEEPS.get(rec.get("rev")) == quality(rec.get("doc"))):
        return None

    if wordless(rec.get("doc")):
        return None

    if rec.get("source") in BLENDS and unblended(rec.get("doc")):
        return None

    if rec.get("source") in CJK_SOURCES and rec.get("doc") and _translations(
            _items(SL.payload(rec["doc"]))):
        return None

    at = float(rec.get("at") or 0)

    if not rec.get("doc"):
        return None if time.time() - at > MISS_TTL else rec

    if spicy_stale(rec.get("doc")):
        _unlink(path)

        return None

    try:
        used = max(at, path.stat().st_mtime)
    except OSError:
        used = at

    if time.time() - used > HIT_TTL:
        return None

    if touch:
        _touch(path)

        duet = _duet_path(tid)

        if duet.exists():
            _touch(duet)

    return rec


def sweep(force: bool = False) -> int:
    """Delete cache entries nothing asked for in a month (both caches), at most
    once a day unless forced. Returns how many."""
    stamp = CACHE_DIR / ".swept"
    now = time.time()

    if not force:
        try:
            if now - stamp.stat().st_mtime < SWEEP_EVERY:
                return 0

        except OSError:
            pass

    gone = _sweep_spicy(now)

    if not CACHE_DIR.is_dir():
        return gone

    for path in CACHE_DIR.glob("*.json"):
        if path.name.startswith("amll-index"):
            continue

        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
            at = float(rec.get("at") or 0)
            miss = "doc" in rec and not rec.get("doc")
            idle = now - max(at, path.stat().st_mtime)
            stale = ((now - at > MISS_TTL) if miss
                     else (idle > HIT_TTL or spicy_stale(rec.get("doc"))))
        except Exception:
            stale = True

        if not stale:
            continue

        try:
            path.unlink()
            gone += 1
        except OSError:
            pass

    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        stamp.write_text(str(int(now)), encoding="utf-8")
    except Exception:
        pass

    return gone


def _drop_path(tid: str) -> pathlib.Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", tid or "unknown")[:64]

    return DROP_DIR / f"{safe}.json"


def save_dropped(tid: str, doc: dict, name: str = "") -> bool:
    """Keep a file dropped on the window for this track. True if it went down."""
    if not tid or not isinstance(doc, dict):
        return False

    try:
        rec = {"rev": DROP_REV, "at": time.time(), "name": str(name),
               "doc": doc}

        try:
            # as UTF-8: braille art escaped was 61 MB for a 15 MB file
            text = json.dumps(rec, ensure_ascii=False).encode("utf-8")
        except UnicodeEncodeError:                     # a lone surrogate
            text = json.dumps(rec).encode("ascii")

        return _put(_drop_path(tid), text)
    except Exception:
        return False


def dropped_for(tid: str) -> tuple[dict, str] | None:
    """The file dropped for this track, and the name it came in under."""
    rec = _dict_in(_drop_path(tid))

    if int(rec.get("rev") or 0) != DROP_REV or not isinstance(rec.get("doc"), dict):
        return None

    return rec["doc"], str(rec.get("name") or "")


def forget_dropped(tid: str) -> bool:
    """Let go of the file dropped for this track. True if one went."""
    try:
        _drop_path(tid).unlink()

        return True
    except OSError:
        return False


def stored(tid: str):
    """The document last stored for this track, asking nobody, whatever
    providers it came from."""
    rec = _cached(tid)
    doc = (rec or {}).get("doc")

    if not isinstance(doc, dict):
        return None

    return {**doc, "_source": str(rec.get("source") or "")} if rec.get("source") else doc


def forget(tid: str) -> None:
    """Drop everything cached about a track, so the next ask really asks.

    Both files go: the duet flags were derived from the document being thrown
    away, and keeping them would let a stale second-voice reading outlive the
    lyrics it was aligned against.
    """
    for path in (_cache_path(tid), _duet_path(tid)):
        try:
            path.unlink()
        except Exception:
            pass


def _store(tid: str, doc, source: str, names: list, bar: int,
           people: str = "", missed=(), kinds=None) -> None:
    """Remember the answer with its question: `names`, `bar`, `people`, and the
    `missed` providers."""
    try:
        _put(_cache_path(tid), json.dumps({
            "rev": PICK_REVISION, "at": time.time(), "source": source,
            "names": list(names), "bar": int(bar),
            "people": str(people or ""),
            "missed": list(missed),
            "kinds": dict(kinds or {}),
            "bases": bases_key(), "syncs": syncs_key(), "doc": doc}))
    except Exception:
        pass


STATIC_APPLE_STANDS = 86400.0


def _settled(rec: dict, names: list) -> bool:
    """Whether a stored answer stands, or a source that failed could beat it.

    Only word timing from a source ranked above every failed one stands. An
    untimed Apple answer stands for STATIC_APPLE_STANDS only (one bad walk froze it).
    """
    if ((rec.get("kinds") or {}).get("bini") == "static" and "bini" in names
            and time.time() - float(rec.get("at") or 0) > STATIC_APPLE_STANDS):
        return False

    missed = [n for n in rec.get("missed") or () if n in names]

    if not missed:
        return True

    was = str(rec.get("source") or "")

    if quality(rec.get("doc")) != "syllable" or was not in names:
        return False

    return all(names.index(n) > names.index(was) for n in missed)


def refresh(tid: str) -> None:
    """Forget a track and make its sources answer afresh: Spicy asked once on
    the next walk, the _ONCE memo dropped."""
    forget(tid)

    if tid:
        _spicy_fresh.add(tid)

    _qq_rests.clear()

    with _ONCE_LOCK:
        _ONCE.clear()


def _duet_path(tid: str) -> pathlib.Path:
    return _cache_path(tid).with_suffix(".duet.json")
