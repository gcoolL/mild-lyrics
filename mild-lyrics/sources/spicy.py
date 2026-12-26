"""Spicy Lyrics as a source: its documents as this program reads them, kept on disk, and
swapped for a better pressing's. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import html
import json
import pathlib
import re
import time

import lyric_doc as SL
from .asking import _blamed, TIMEOUT
from .folders import (
    _cache_root, _put, _unlink, COMMUNITY_TTL, config_root, MISS_TTL, SPICY_MAX_AGE,
)
from .masks import masked_words
from .origin import community_sync
from .spicy_api import _fail_wait, _spicy_ask, SPICY_ID, SpicyError
from .spicy_lookup import _sweep_twins, explicit_twin, spicy_twins, TWIN_TRIES

SONG_KEY_HEX = re.compile(r"[0-9a-f]{22}")       # a name key, never a Spotify id (odds ~1e-13)

SPICY_CODES = {"spicy_lyrics": "spl", "apple_music": "aml", "spotify": "spt",
               "unknown": ""}

SPICY_KEY_FILE = config_root() / "spicy-key.txt"   # an older version's key: only cleared now

SPICY_DIR = _cache_root() / "spicy"
SPICY_REV = 2            # 2: the document is stored as the API sent it (see _spicy_docked)


def _spicy_fetch(track: str, timeout: float = TIMEOUT) -> dict | None:
    """Spicy Lyrics' document for one track, or None where it has no lyrics;
    anything else (including a malformed id) raises SpicyError."""
    tid = (track or "").strip()

    if not SPICY_ID.match(tid):
        raise SpicyError(f"{tid!r} is not a Spotify track id "
                         f"(22 base62 characters)", code="invalid_track_id")

    try:
        got = _spicy_ask(f"/v1/lyrics/{tid}", timeout)
    except SpicyError as bad:
        if bad.status == 404 and bad.code in ("lyrics_not_found", "track_not_found",
                                              "not_found", ""):
            return None

        raise

    doc = got.get("Body")

    if not isinstance(doc, dict):
        raise SpicyError("the answer carried no document", status=200)

    return doc


def _spicy_docked(doc: dict, tid: str, at: float = 0.0) -> dict:
    """A Spicy document as this program reads it: zero-width spaces removed,
    the catalogue code renamed, credits under TTMLUploadMetadata, the track
    id filled, and marked as the API's (`_spicy`, fetched `_spicy_at`).

    Applied on every read, never before storing: the terms forbid altering
    the marks a response carries, so the cache holds what the API sent."""
    out = dict(SL.unzwsp_body(doc))
    was = str(out.get("source") or "")

    if was in SPICY_CODES:
        out["source"] = SPICY_CODES[was]

    if was in ("", "unknown"):
        out["_source_unknown"] = True

    credit = out.pop("UploadAttribution", None)

    if isinstance(credit, dict) and credit:
        out.setdefault("TTMLUploadMetadata", credit)

    wrote = out.get("SongWriters")

    if isinstance(wrote, list) and any("&" in str(w) for w in wrote):
        out["SongWriters"] = [html.unescape(str(w)) for w in wrote]     # Spicy sends "Mumford &amp; Sons"

    if not out.get("id"):
        out["id"] = tid

    out["_spicy"] = True
    out["_spicy_at"] = float(at or time.time())

    return out


def _spicy_path(track: str) -> pathlib.Path:
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", track or "unknown")[:64]

    return SPICY_DIR / f"{safe}.json"


def _spicy_record(track: str) -> dict | None:
    """The stored answer for a track, or None: a miss lasts six hours, a hit until SPICY_MAX_AGE
    after it was fetched however much it is used (deleted as it is refused)."""
    path = _spicy_path(track)

    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        return None

    if not isinstance(rec, dict) or rec.get("rev") != SPICY_REV:
        return None

    at = float(rec.get("at") or 0)
    now = time.time()

    if not isinstance(rec.get("doc"), dict) or not rec["doc"]:
        return None if now - at > MISS_TTL else rec

    if now - at > SPICY_MAX_AGE:
        _unlink(path)
        return None

    src = str(rec["doc"].get("source") or "")

    if SPICY_CODES.get(src, src) == "spl" and now - at > COMMUNITY_TTL:
        return None

    return rec


def _spicy_doc(rec: dict | None, track: str) -> dict | None:
    """A stored record's document as the program reads it (_spicy_docked)."""
    doc = (rec or {}).get("doc")

    if not isinstance(doc, dict) or not doc:
        return None

    return _spicy_docked(doc, track, float(rec.get("at") or 0))


def _spicy_keep(track: str, doc: dict | None, at: float = 0.0) -> None:
    """Remember an answer as the API sent it, a nothing included. Never raises."""
    try:
        _put(_spicy_path(track), json.dumps(
            {"rev": SPICY_REV, "at": at or time.time(), "doc": doc or None}, ensure_ascii=False))
    except Exception:                                    # noqa: BLE001
        pass


def spicy_held(track: str) -> dict | None:
    """The document held on disk for a track, asking nobody.

    For the callers that want something true to put up while a fetch happens,
    and for the ones that must not go to the network at all -- the benchmarks
    and the dataset builders, which walk thousands of ids.
    """
    return _spicy_doc(_spicy_record(track), track)


_spicy_failed: dict = {}
_spicy_fresh: set = set()


def spicy_lyrics(track: str, refresh: bool = False, timeout: float = TIMEOUT):
    """Spicy Lyrics' document for a track, from disk or asked for; None means
    it has nothing, SpicyError is never cached."""
    asked = track in _spicy_fresh

    if asked:
        _spicy_fresh.discard(track)

        refresh = True

    if not refresh:
        rec = _spicy_record(track)

        if rec is not None:
            return _spicy_doc(rec, track)

    failed = _spicy_failed.get(track)

    if failed and time.monotonic() < failed[0]:
        held = spicy_held(track) if asked else None

        if held:
            return held

        raise failed[1]

    try:
        doc = _spicy_fetch(track, timeout=timeout)
    except SpicyError as exc:
        if exc.temporary and exc.code != "reserved":
            if len(_spicy_failed) > 256:
                _spicy_failed.clear()

            _spicy_failed[track] = (time.monotonic() + _fail_wait(exc), exc)

            if asked:
                held = spicy_held(track)

                if held:
                    return held

        raise

    _spicy_failed.pop(track, None)

    at = time.time()

    _spicy_keep(track, doc, at)
    return _spicy_docked(doc, track, at) if doc else None


def from_spicy(tid: str, meta: dict | None = None, local=None, **_kw):
    """Spicy Lyrics in the providers' shape; never raises (trouble goes through
    _blamed). Asked by Spotify id only; name keys are not asked."""
    if SONG_KEY_HEX.fullmatch(tid or ""):
        return None

    try:
        return spicy_best(tid, meta)
    except SpicyError as exc:
        if not exc.temporary:
            _blamed(str(exc), "spicy")

        return None


from_spicy.leads = True
from_spicy.credits_people = True


def spicy_best(tid: str, meta: dict | None = None, misses: list | None = None):
    """spicy_lyrics(tid), swapped for a twin pressing's better sync or the explicit
    pressing's unmasked one; raises as spicy_lyrics does for `tid` itself."""
    return spicy_swap(tid, spicy_lyrics(tid), meta, misses)


def spicy_swappable(doc, meta: dict | None = None) -> bool:
    """Whether spicy_swap may look for another pressing for this answer."""
    return _spicy_rank(doc) < 3 or ((meta or {}).get("explicit") is not False and masked_words(doc) > 0)


def spicy_swap(tid: str, doc, meta: dict | None = None, misses: list | None = None):
    """Spicy's answer `doc` for `tid`, or the twin's or explicit pressing's in its place
    (spicy_best's swaps); the same object when neither is better. Network unless cached.
    A pressing it could not ask about goes into `misses`: the answer may not be final."""
    if _spicy_rank(doc) < 3:
        best, best_rank = None, _spicy_rank(doc)

        for twin in spicy_twins(tid, meta, misses)[:TWIN_TRIES]:
            try:
                other = spicy_lyrics(twin)
            except SpicyError:
                if misses is not None:
                    misses.append(twin)

                break                                    # not asking the rest: the window is short

            if _spicy_rank(other) > best_rank:
                best, best_rank = dict(other, _twin=twin), _spicy_rank(other)

                if best_rank == 3:
                    break

        doc = best or doc

    return _explicit_words(doc, (doc or {}).get("_twin") or tid, tid, meta, misses)


_EXPLICIT_DONOR: dict = {}


def _explicit_words(doc, sid: str, tid: str, meta: dict | None, misses: list | None = None):
    """A masked document for a pressing that is not the explicit one: the explicit
    pressing's own where it is as good and less masked, else that one kept as the
    first uncensor donor for `tid` ({} once swapped). Not where the player says its
    cut is clean."""
    _EXPLICIT_DONOR.pop(tid, None)
    if not doc or (meta or {}).get("explicit") is False or not masked_words(doc):
        return doc

    ex = explicit_twin(sid)

    try:
        other = spicy_lyrics(ex) if ex else None
    except SpicyError:
        other = None

        if misses is not None:
            misses.append(ex)

    if not other:
        return doc

    if len(_EXPLICIT_DONOR) > 64:
        _EXPLICIT_DONOR.clear()

    if _spicy_rank(other) >= _spicy_rank(doc) and masked_words(other) < masked_words(doc):
        _EXPLICIT_DONOR[tid] = {}                        # found: its leftover masks are still asked about

        return dict(other, _twin=ex)

    _EXPLICIT_DONOR[tid] = other

    return doc


def _spicy_rank(doc) -> int:
    """How much a Spicy answer is worth: a community syllable sync 3, a
    community line sync 2, a catalogue's 1, nothing 0."""
    if not doc:
        return 0

    if not community_sync(doc):
        return 1

    return 3 if SL.payload(doc).get("Type") == "Syllable" else 2


def spicy_ids() -> list[str]:
    """The tracks a Spicy document is held for here: the songs this machine has
    fetched, not Spicy's catalogue."""
    out = []

    try:
        rows = sorted(SPICY_DIR.glob("*.json"))
    except OSError:
        return out

    for path in rows:
        if spicy_held(path.stem):
            out.append(path.stem)

    return out


def spicy_page(offset: int, limit: int) -> list[dict]:
    """One page of what is held: [{id, body}, ...], oldest id first.

    Paged for the same reason it always was -- the window walks the lot while
    it goes on answering lyric requests between pages; see Fetcher._index_batch.
    """
    try:
        rows = sorted(SPICY_DIR.glob("*.json"))[offset:offset + max(0, limit)]
    except OSError:
        return []

    out = []

    for path in rows:
        doc = spicy_held(path.stem)

        if doc:
            out.append({"id": path.stem, "body": doc})

    return out


def _sweep_spicy(now: float) -> int:
    """The Spicy Lyrics cache, aged out by the same rule as the walk's, and
    the twin-pressing ids past SPICY_MAX_AGE."""
    _sweep_twins(now)
    if not SPICY_DIR.is_dir():
        return 0

    gone = 0

    for path in SPICY_DIR.glob("*.json"):
        if _spicy_record(path.stem) is not None:
            continue

        try:
            path.unlink(missing_ok=True)            # an old one went as it was read
            gone += 1
        except OSError:
            pass

    return gone
