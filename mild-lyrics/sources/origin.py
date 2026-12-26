"""Where a document came from, read off the marks it carries: whose timing, blended or not,
and whether it is Spicy's (shown, never saved). Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import re
import time

import lyric_doc as SL
from .folders import SPICY_MAX_AGE
from .ranking import BASE_FROM, BLEND_OF, BLENDS


def spicy_stale(doc) -> bool:
    """Whether `doc` holds anything of Spicy's fetched longer ago than the
    terms let it be kept (SPICY_MAX_AGE). A copy of the API's that cannot
    say when it was fetched (kept before `_spicy_at` existed) is stale."""
    if not spicy_made(doc):
        return False

    said = SL.payload(doc or {})
    when = float(said.get("_spicy_at") or 0)

    if not when:
        return True

    return time.time() - when > SPICY_MAX_AGE


def community_sync(body) -> bool:
    """Whether this is a Spicy Lyrics community sync: shown here, but never
    saved or handed out as a file -- Apple Music's is offered instead."""
    return str(SL.payload(body or {}).get("source") or "") == "spl"


def spicy_made(body) -> bool:
    """Whether the Spicy Lyrics API answered with this, whichever catalogue.
    Its terms let these be shown, never downloaded: nothing saves, exports,
    hands out or edits one -- Apple Music's is offered instead."""
    said = SL.payload(body or {})

    # `_spicy`: stamped on every document the API answered with (_spicy_docked),
    # whatever its catalogue code says -- an "unknown" one included.
    # `_alone`: a blend that lent nothing, so Spicy's sync as it came.
    return (bool(said.get("_spicy"))
            or str(said.get("_source") or "") == "spicy"
            or str(said.get("_alone") or "") == "spicy"
            or str(said.get("source") or "") in ("spl", "aml", "spt"))


def unblended(doc) -> bool:
    """Whether a blend came back as nothing but its base's own lines
    (`_alone`)."""
    for d in (doc if isinstance(doc, dict) else {}, SL.payload(doc or {})):
        alone = str(d.get("_alone") or "")

        if alone:
            return alone in BASE_FROM or alone in ("spicy", "apple")

    return False


def _cjk_made(name: str, doc) -> bool:
    """Whether an answer's words are QQ's, Kugou's, Kuwo's or NetEase's own."""
    if name in CJK_MAKERS:
        return True

    d = doc if isinstance(doc, dict) else {}

    return str(SL.payload(d).get("_alone") or d.get("_alone") or "") in CJK_MAKERS


def spicy_stamp(src) -> dict:
    """The keys that say a document carries Spicy's data, copied from `src`
    where it does ({} where not): for a document made partly out of one."""
    if not spicy_made(src):
        return {}

    said = SL.payload(src or {})

    return {"_spicy": True, "_spicy_at": float(said.get("_spicy_at") or 0)}


VIA_SRC = {"QQ Music": "qq", "Kugou": "kugou", "Kuwo": "kuwo", "NetEase": "netease"}


def made_as(name: str, doc) -> str:
    """The blend an answer really is, read off whose timing it used (a
    three-way with no filler line is the two-way); else its provider's name."""
    if name not in BLENDS or not isinstance(doc, dict):
        return name

    via = str(SL.payload(doc).get("_via") or doc.get("_via") or "")

    if " + " not in via:
        return name

    used = {VIA_SRC.get(p.strip(), p.strip()) for p in via.split(" + ")[1:]}

    return next((b for b, parts in BLENDS.items()
                 if set(parts) - {BLEND_OF} == used), name)


CJK_MAKERS = ("qq", "kugou", "kuwo", "netease")
CJK_SOURCES = set(CJK_MAKERS) | set(BLENDS)
_CJK_VIA = re.compile("|".join(CJK_MAKERS), re.I)


def lrc_shaped(doc) -> bool:
    """Whether NetEase, QQ Music or Kugou had a hand in this document
    (`_source`, `_alone`, `_via`); grafts are not counted."""
    seen = [doc if isinstance(doc, dict) else {}, SL.payload(doc or {})]

    for d in seen:
        alone = str(d.get("_alone") or "")

        if alone:
            return alone in CJK_MAKERS

        if str(d.get("_source") or "") in CJK_SOURCES:
            return True

        if _CJK_VIA.search(str(d.get("_via") or "")):
            return True

    return False


def lifted(doc) -> bool:
    """Whether these lines were line-synced until a donor lent them words
    (`_lifted`)."""
    for d in (doc if isinstance(doc, dict) else {}, SL.payload(doc or {})):
        if d.get("_lifted"):
            return True

    return False


def blended(doc) -> bool:
    """Whether this document's timings were stitched from more than one source
    (`_via` parts, `_lifted`); `_alone` answers no."""
    for d in (doc if isinstance(doc, dict) else {}, SL.payload(doc or {})):
        if str(d.get("_alone") or ""):
            return False

        if d.get("_lifted") or " + " in str(d.get("_via") or ""):
            return True

    return False


def needs_adlibs(doc) -> bool:
    """Whether this document's ad-libs are still written into its lyric
    (lrc_shaped or lifted)."""
    return lrc_shaped(doc) or lifted(doc)
