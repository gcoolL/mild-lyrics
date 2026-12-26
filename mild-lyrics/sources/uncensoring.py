"""When a document's masked words may be put back, and the sources asked for them.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import re

from .asking import _asks
from .contributors import credited
from .masks import _unmask_with, masked_words
from .origin import spicy_stamp
from .relaying import unlump
from .spicy import _EXPLICIT_DONOR
from .walk import PROVIDERS

UNMASK_FROM = ("lrclib", "genius")

CLEAN_MARK = re.compile(
    r"[\(\[]\s*(?:clean|censored|edited)(?:\s+(?:version|edit))?\s*[\)\]]"
    r"|[-\u2013\u2014]\s*(?:clean|censored|edited)(?:\s+(?:version|edit))?\s*$",
    re.I)


COMMUNITY_SYNC = "a community sync"


def clean_edit(doc, tid: str, meta: dict, enabled=None) -> str:
    """Why the masks in this document should be left alone (a clean recording,
    or somebody's own typing), or "". Never answered from silence."""
    hand = str((doc or {}).get("_hand") or "")

    if hand:
        return f"timed by hand \u00b7 {hand}"

    who = credited(doc)

    if who:
        return f"{COMMUNITY_SYNC} \u00b7 " + ", ".join(who[:2])

    for field in ("title", "album"):
        text = str((meta or {}).get(field) or "")

        if text and CLEAN_MARK.search(text):
            return f"the {field} says so"

    said = (meta or {}).get("explicit")

    if said is not None:
        return "" if said else "Spotify says this cut is clean"

    return ""


def uncensor(doc, tid: str, meta: dict, enabled=None, on_skip=None):
    """A document with its masked words put back from the enabled donors in
    order; `doc` itself when there are none or clean_edit says no
    (`on_skip`)."""
    if not masked_words(doc):
        return doc

    why = clean_edit(doc, tid, meta, enabled=enabled)

    if why:
        if on_skip is not None:
            try:
                on_skip(why)
            except Exception:                            # noqa: BLE001
                pass

        return doc

    known = {n: fn for n, fn in PROVIDERS}
    out = doc
    lent = _EXPLICIT_DONOR.get(tid)

    if lent:
        got, mends = _unmask_with(out, lent)

        if mends:
            out = unlump(got)

            if isinstance(out, dict):
                out = {**out, **spicy_stamp(lent)}       # Spicy's words are in it now

            if not masked_words(out):
                return out

    for name in UNMASK_FROM:
        fn = known.get(name)

        if fn is None or (enabled is not None and name not in enabled):
            continue

        try:
            donor = _asks(name, lambda fn=fn: fn(tid, meta))
        except Exception:                                # noqa: BLE001
            donor = None

        if not donor:
            continue

        got, mends = _unmask_with(out, donor)

        if mends:
            out = unlump(got)

            if not masked_words(out):
                break

    return out
