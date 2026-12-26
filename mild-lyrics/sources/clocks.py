"""How well a donor's clock keeps time with the base's, and which of two to believe."""

from __future__ import annotations

import lyric_doc as SL

from .judging import _items, _key
from .matching import BLEND_JUMP, _pair, _timely, _unaside
from .recutting import _restream
from .relaying import _relay

BLEND_NEAR = 0.35
BLEND_FAR = 1.5


def _in_step(out: list, based: list) -> None:
    """Lines that borrowed the wrong repeat of themselves, given back to the
    base's stamp: outside the longest ascending run and on another repeat's
    timing."""
    at = [SL.line_start(i) for i in out]

    if len(out) != len(based) or sum(
            isinstance(v, (int, float)) for v in at) < 4:
        return

    was = [b[0] for b in based]

    if any(isinstance(x, (int, float)) and isinstance(y, (int, float)) and x > y
           for x, y in zip(was, was[1:])):
        return

    tails, back = [], [len(out)] * len(out)

    for i, v in enumerate(at):
        if not isinstance(v, (int, float)):
            continue

        lo, hi = 0, len(tails)

        while lo < hi:
            mid = (lo + hi) // 2

            if at[tails[mid]] <= v:
                lo = mid + 1
            else:
                hi = mid

        back[i] = tails[lo - 1] if lo else len(out)

        if lo == len(tails):
            tails.append(i)
        else:
            tails[lo] = i

    kept, i = set(), tails[-1] if tails else len(out)

    while i < len(out):
        kept.add(i)

        i = back[i]

    said = {}

    for i, it in enumerate(out):
        if i in kept and isinstance(at[i], (int, float)):
            said.setdefault(_key(SL.line_text(it)), []).append(at[i])

    for i, (start, end) in enumerate(based):
        if i in kept or not isinstance(at[i], (int, float)):
            continue

        if not isinstance(start, (int, float)):
            continue

        twin = said.get(_key(SL.line_text(out[i])) or "\0") or []

        if not any(abs(v - at[i]) <= BLEND_FAR for v in twin):
            continue

        line = {k: v for k, v in out[i].items()
                if k not in ("Lead", "Background", "StartTime", "EndTime")}
        line["StartTime"] = start

        if isinstance(end, (int, float)):
            line["EndTime"] = end

        out[i] = line


BLEND_STEADY = 0.5
BLEND_PATCHY = 0.34
BLEND_BETTER = 0.2


BLEND_LEAD = 0.05
BLEND_WOBBLE = 0.05


def _wander(bit: list, dit: list, dmap: dict) -> float | None:
    """How much this donor's clock wanders against the base's line sync (median
    deviation of paired offsets), off the pairing alone; None with too few
    pairs."""
    off = _offsets(bit, dit, dmap)

    if len(off) < 6:
        return None

    mid = off[len(off) // 2]
    apart = sorted(abs(v - mid) for v in off)

    return apart[len(apart) // 2]


def _offsets(bit: list, dit: list, dmap: dict) -> list:
    """Every paired line's distance from where the base puts it, in order."""
    off = []

    for i, j in (dmap or {}).items():
        if not 0 <= j < len(dit):
            continue

        a, b = SL.line_start(bit[i]), SL.line_start(dit[j])

        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            off.append(b - a)

    off.sort()

    return off


def _clock(bit: list, doc) -> tuple:
    """(shift, wander) of this donor's clock against the base's line sync, over
    the pairing and the re-stream, so a bodily shifted pressing shows."""
    d = _stamped(doc)
    it = _items(SL.payload(d)) if d else []

    if not bit or not it:
        return None, None

    dmap = dict(_timely(dict(_pair(bit, it) or {}), bit, it) or {})

    if len(dmap) < len(bit):
        for i, got in enumerate(_restream(bit, it) or []):
            if got and i not in dmap:
                it = list(it) + [got]
                dmap[i] = len(it) - 1

    off = _offsets(bit, it, dmap)

    if len(off) < 6:
        return None, None

    mid = off[len(off) // 2]
    apart = sorted(abs(v - mid) for v in off)

    return mid, apart[len(apart) // 2]


def in_order(base, first: tuple, second: tuple) -> tuple:
    """The blend's two donors, the one whose clock sits nearest the base's line
    sync first (by `_clock`'s shift, with a wobble guard); NetEase on a tie."""
    if not second[0] or not first[0]:
        return first, second

    bit = _items(SL.payload(_stamped(base) or {}))
    mine = _clock(bit, first[0])

    if mine[0] is None or abs(mine[0]) <= BLEND_LEAD:
        return first, second

    theirs = _clock(bit, second[0])

    if theirs[0] is None or abs(theirs[0]) >= abs(mine[0]) - BLEND_LEAD:
        return first, second

    if theirs[1] > mine[1] + BLEND_WOBBLE:
        return first, second

    return second, first


def _drift(bit: list, dit: list, dmap: dict) -> dict:
    """How far each line of the finished map sits from where the lines around
    it put this donor."""
    off = {}

    for i, j in (dmap or {}).items():
        if not 0 <= j < len(dit):
            continue

        s, d = SL.line_start(bit[i]), SL.line_start(dit[j])

        if isinstance(s, (int, float)) and isinstance(d, (int, float)):
            off[i] = d - s

    keys = sorted(off)
    out = {}

    for pos, i in enumerate(keys):
        near = sorted(off[k] for k in keys[max(0, pos - 3):pos + 4] if k != i)

        if near:
            out[i] = off[i] - near[len(near) // 2]

    return out


def _guessed(text: str, group) -> float | None:
    """The share of a line's words that would fill on an onset nobody measured,
    or None where the donor has nothing for the line."""
    syls = (group or {}).get("Syllables") or []
    got = _relay(text, syls) if syls else None

    if not got:
        return None

    return sum(1 for y in got if y.get("Guess")) / len(got)


def _astray(bit: list, qit: list, qmap: dict, apart: set = frozenset()) -> dict:
    """The lines the first donor timed wrong, i -> (drift, guessed): over
    BLEND_JUMP from its neighbours, or over BLEND_PATCHY guessed. `apart` as
    in _unaside."""
    if not qmap:
        return {}

    drift = _drift(bit, qit, qmap)
    out = {}

    for i, j in qmap.items():
        if not 0 <= j < len(qit):
            continue

        got = _guessed(_unaside(SL.line_text(bit[i]), apart),
                       (qit[j] or {}).get("Lead"))

        if got is None:
            continue

        was = drift.get(i)

        if (was is not None and abs(was) > BLEND_JUMP) or got > BLEND_PATCHY:
            out[i] = (was, got)

    return out


def _steadier(mine: tuple, theirs: tuple) -> bool:
    """Whether the second donor's answer for one line beats the first's: it
    must be steady itself (BLEND_STEADY) and fix the first's failure."""
    drift, guessed = mine
    other, patch = theirs

    if other is None or abs(other) > BLEND_STEADY:
        return False

    if drift is not None and abs(drift) > BLEND_JUMP:
        return True

    return (patch is not None and guessed > BLEND_PATCHY
            and patch <= guessed - BLEND_BETTER)


def _outliers(votes: dict) -> set:
    """Whose time sits further than BLEND_FAR from every other vote.

    A vote that disagrees with one neighbour but not the other is a rounding
    difference; one that disagrees with all of them is a different clock, and
    including it in a min() would drag the whole line to where nobody sang.
    """
    return {k for k, v in votes.items()
            if len(votes) > 1 and all(abs(v - u) > BLEND_FAR
                                      for j, u in votes.items() if j != k)}


def _agree(starts: dict) -> float:
    """Where a line begins from up to three opinions: the earliest believable
    one, or the middle when all three disagree; the line sync when all are
    outliers."""
    keep = {k: v for k, v in starts.items() if k not in _outliers(starts)}

    if not keep:
        keep = {"base": starts["base"]} if "base" in starts else starts

    vals = sorted(keep.values())

    if len(vals) >= 3 and vals[-1] - vals[0] > BLEND_NEAR:
        return vals[len(vals) // 2]

    return vals[0]


def _last_end(ends: list[float]) -> float | None:
    """The line's end: the soonest anyone measured (each source pads
    differently), later pushed out to its last drawn syllable."""
    ends = [e for e in ends if isinstance(e, (int, float))]

    return min(ends) if ends else None


def _stamped(doc):
    """A document with untimed syllables left out, copied, or the same object
    when there were none."""
    if not isinstance(doc, dict):
        return doc

    body = SL.payload(doc)

    def bare(g):
        return isinstance(g, dict) and any(
            not isinstance(y.get("StartTime"), (int, float))
            for y in g.get("Syllables") or [] if isinstance(y, dict))

    def parts(it):
        bg = it.get("Background")

        return [it.get("Lead")] + (bg if isinstance(bg, list) else
                                   [bg] if isinstance(bg, dict) else [])

    items = _items(body)

    if not any(bare(g) for it in items for g in parts(it)):
        return doc

    def kept(g):
        if not bare(g):
            return g

        return {**g, "Syllables": [y for y in g["Syllables"]
                                   if isinstance(y, dict) and isinstance(
                                       y.get("StartTime"), (int, float))]}

    out = []

    for it in items:
        it = dict(it)

        if isinstance(it.get("Lead"), dict):
            it["Lead"] = kept(it["Lead"])

        bg = it.get("Background")

        if isinstance(bg, list):
            it["Background"] = [kept(g) if isinstance(g, dict) else g for g in bg]
        elif isinstance(bg, dict):
            it["Background"] = kept(bg)

        out.append(it)

    body = dict(body)
    body["Lines" if body.get("Type") == "Static" else "Content"] = out

    return body
