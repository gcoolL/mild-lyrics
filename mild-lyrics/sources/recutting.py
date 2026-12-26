"""The donor's syllables cut again where the base breaks its lines."""

from __future__ import annotations

import functools

import lyric_doc as SL

from .judging import _key, _line_end
from .matching import BLEND_JUMP, _filed_apart, _unaside
from .relaying import RECUT_LIKE, RELAY_LIKE, _relay


def _alike(got) -> float:
    """How alike a line and the syllables offered for it have to be.

    One question with two answers, because the two ways a line can be offered
    syllables at all are not equally good evidence; see RECUT_LIKE.
    """
    return RECUT_LIKE if (got or {}).get("_recut") else RELAY_LIKE


@functools.lru_cache(maxsize=24)
def _stream_blocks(ours: str, theirs: str, floor: float):
    """The matching blocks of two whole songs' letters, or None if not alike
    enough; one difflib pass per pair, shared."""
    from difflib import SequenceMatcher

    sm = SequenceMatcher(None, ours, theirs, autojunk=False)

    if sm.quick_ratio() < floor or sm.ratio() < floor:
        return None

    return tuple(sm.get_matching_blocks())


# How much further from the base line a re-cut may sit and still beat a
# pairing that shares its syllables; Ice Ice Baby's wrong one was 4s out.
OWNER_SLACK = 0.5


def _one_owner(qmap: dict, qit: list, recut: list, timed) -> tuple[dict, list]:
    """Paired lines whose donor syllables a re-cut line already took, re-cut
    too, so no syllable times two lines (LUV U NEED U's "I do", 2026-10-16) --
    where the re-cut times as many words and sits about as near the base."""
    qit = list(qit)

    while True:
        taken = {id(y) for k in qmap.values() if qit[k].get("_recut")
                 for y in ((qit[k].get("Lead") or {}).get("Syllables") or [])}
        moved = False

        for i, k in sorted(qmap.items()):
            if qit[k].get("_recut"):
                continue

            mine = (qit[k].get("Lead") or {}).get("Syllables") or []
            alt = recut[i] if i < len(recut) else None

            if not alt or not any(id(y) in taken for y in mine):
                continue

            trial = dict(qmap)
            trial[i] = len(qit)
            (n_now, far_now), (n_alt, far_alt) = (timed(qmap, qit, i),
                                                   timed(trial, qit + [alt], i))

            if not n_now or n_alt < n_now or far_alt > far_now + OWNER_SLACK:
                continue

            qit.append(alt)

            qmap = trial
            moved = True

            break

        if not moved:
            return qmap, qit


def _restream(base: list[dict], donor: list[dict], floor: float = 0.80):
    """The donor's syllables re-cut where the base breaks its lines, by
    aligning the whole song's letters; spans forced apart afterwards."""
    syls = [y for it in donor
            for y in ((it.get("Lead") or {}).get("Syllables") or [])
            if isinstance(y.get("StartTime"), (int, float))]

    if not syls or not base:
        return None

    apart = _filed_apart({"Content": donor})
    theirs, owner = [], []

    for i, y in enumerate(syls):
        k = _key(y.get("Text") or "")

        theirs.append(k)
        owner.extend([i] * len(k))

    ours, lineof = [], []

    for i, it in enumerate(base):
        k = _key(_unaside(SL.line_text(it), apart))

        ours.append(k)
        lineof.extend([i] * len(k))

    ours, theirs = "".join(ours), "".join(theirs)

    if not ours or not theirs:
        return None

    blocks = _stream_blocks(ours, theirs, floor)

    if blocks is None:
        return None

    span: dict[int, list] = {}

    for i, j, n in blocks:
        for k in range(n):
            li, si = lineof[i + k], owner[j + k]
            got = span.get(li)
            span[li] = [si, si] if got is None else [min(got[0], si), max(got[1], si)]

    seen = -1
    out = []

    for i in range(len(base)):
        got = span.get(i)

        if got is None or got[1] <= seen:
            out.append(None)
            continue

        lo = max(got[0], seen + 1)
        take = syls[lo:got[1] + 1]

        if not take:
            out.append(None)
            continue

        seen = got[1]
        end = max(float(y.get("EndTime") or y["StartTime"]) for y in take)

        out.append({"Text": SL.syllables_text(take), "_recut": True,
                    "StartTime": float(take[0]["StartTime"]), "EndTime": end,
                    "Lead": {"Syllables": take,
                             "StartTime": float(take[0]["StartTime"]),
                             "EndTime": end}})

    return out if any(o for o in out) else None


# How far one kept line's donor offset may sit from the last one's; a re-cut
# slipping onto another repeat moves by a bar or more.
CLOCK_STEP = 1.5
# The share of a line's letters a re-cut near its place has to find.
NEAR_LIKE = 0.6
# Below this share of lines on one steady clock there is no clock to judge by
# (Have Fun: 4 of 24 -- Apple and NetEase lay the song out differently).
CLOCK_SHARE = 0.7


def _steady_run(off: dict) -> set:
    """The longest run of lines, in order, whose offsets move by CLOCK_STEP at most."""
    ks = sorted(off)
    best, prev = [1] * len(ks), [-1] * len(ks)

    for a in range(len(ks)):
        for b in range(a - 1, -1, -1):
            if abs(off[ks[a]] - off[ks[b]]) <= CLOCK_STEP and best[b] + 1 > best[a]:
                best[a], prev[a] = best[b] + 1, b

    if not ks:
        return set()

    at, run = max(range(len(ks)), key=lambda k: best[k]), set()

    while at >= 0:
        run.add(ks[at])

        at = prev[at]

    return run


def _on_clock(bit: list, dit: list, pairs, recut):
    """`recut` without the repeated lines it slipped off the donor's clock,
    those re-cut again from the syllables near where that clock puts them.
    See docs/notes lyric_sources.md, 2026-10-18 (I Can Be's outro)."""
    from collections import Counter
    from difflib import SequenceMatcher

    if not recut:
        return recut

    pairs = pairs or {}
    off = {}

    for i, j in pairs.items():
        s = SL.line_start(bit[i])
        d = SL.line_start(dit[j]) if 0 <= j < len(dit) else None

        if isinstance(s, (int, float)) and isinstance(d, (int, float)):
            off[i] = d - s

    for i, got in enumerate(recut):
        s = SL.line_start(bit[i]) if i < len(bit) else None

        if got and i not in pairs and isinstance(s, (int, float)):
            off[i] = got["StartTime"] - s

    keep = _steady_run(off)

    if len(keep) < CLOCK_SHARE * len(off):
        return recut

    said = Counter(_key(SL.line_text(x)) for x in bit)
    twice = {i for i in range(len(bit)) if said[_key(SL.line_text(bit[i]))] > 1}
    out = list(recut) + [None] * (len(bit) - len(recut))
    astray = {i for i in off if i not in pairs and i not in keep}
    apart = _filed_apart({"Content": dit})
    unsure = {}

    for i in sorted(off):
        if i in pairs:
            continue

        mine = out[i]["Lead"]["Syllables"]
        nxt = SL.line_start(bit[i + 1]) if i + 1 < len(bit) else None
        unlike = (not _relay(_unaside(SL.line_text(bit[i]), apart), mine, RECUT_LIKE)
                  or not _fits(mine, SL.line_start(bit[i]), nxt))
        # A lone outlier said once is the base's stamp wobbling, not a slip.
        lone = i not in twice and i - 1 not in astray and i + 1 not in astray

        if i in astray and not lone:
            out[i] = None

            off.pop(i)
        elif unlike:
            unsure[i] = out[i]
            out[i] = None

            off.pop(i)

    syls = [y for it in dit for y in ((it.get("Lead") or {}).get("Syllables") or [])
            if isinstance(y.get("StartTime"), (int, float))]
    owned = {id(y) for j in pairs.values() if 0 <= j < len(dit)
             for y in ((dit[j].get("Lead") or {}).get("Syllables") or [])}

    owned |= {id(y) for x in out if x for y in x["Lead"]["Syllables"]}

    kept = sorted(off)

    for i in range(len(bit)):
        b_s = SL.line_start(bit[i])

        if i in pairs or out[i] is not None or not isinstance(b_s, (int, float)):
            continue

        near = sorted(kept, key=lambda k: abs(k - i))[:6]

        if not near:
            continue

        o = sorted(off[k] for k in near)[len(near) // 2]
        nxt = SL.line_start(bit[i + 1]) if i + 1 < len(bit) else None
        b_e = _line_end(bit[i])
        b_e = b_e if isinstance(b_e, (int, float)) else (
            nxt if isinstance(nxt, (int, float)) else b_s + 6.0)
        lo, hi = b_s + o - BLEND_JUMP, b_e + o + BLEND_JUMP
        cand = [y for y in syls if lo <= y["StartTime"] <= hi and id(y) not in owned]
        ours = _key(_unaside(SL.line_text(bit[i]), apart)) or _key(SL.line_text(bit[i]))
        theirs, owner = [], []

        for k, y in enumerate(cand):
            t = _key(y.get("Text") or "")

            theirs.append(t)
            owner.extend([k] * len(t))

        if not ours or not owner:
            continue

        blocks = [b for b in SequenceMatcher(None, ours, "".join(theirs),
                                             autojunk=False).get_matching_blocks() if b[2]]

        # The line's opening has to be found, bar a short lead-in ("Ohhh").
        if sum(b[2] for b in blocks) < NEAR_LIKE * len(ours) \
                or blocks[0][0] > max(2, len(ours) // 4):
            continue

        span = [owner[j + k] for _i, j, n in blocks for k in range(n)]
        take = cand[min(span):max(span) + 1]

        if abs(take[0]["StartTime"] - (b_s + o)) > BLEND_JUMP or not _fits(
                take, b_s + o, (nxt + o) if isinstance(nxt, (int, float)) else None):
            continue

        got = "".join(_key(y.get("Text") or "") for y in take)

        if SequenceMatcher(None, ours, got, autojunk=False).ratio() < RELAY_LIKE:
            continue

        owned |= {id(y) for y in take}

        end = max(float(y.get("EndTime") or y["StartTime"]) for y in take)
        out[i] = {"Text": SL.syllables_text(take), "_recut": True,
                  "StartTime": float(take[0]["StartTime"]), "EndTime": end,
                  "Lead": {"Syllables": take, "StartTime": float(take[0]["StartTime"]),
                           "EndTime": end}}

    # A re-cut that only failed the relay stays where nothing better was found.
    for i, was in unsure.items():
        if out[i] is None and not any(id(y) in owned for y in was["Lead"]["Syllables"]):
            out[i] = was

    return out if any(o for o in out) else None


BLEND_LONG = 1.6


def _fits(syls: list, at, nxt) -> bool:
    """Whether a borrowed rhythm is the right length for the room it is
    going into. See BLEND_LONG."""
    if not syls or not isinstance(at, (int, float)) \
            or not isinstance(nxt, (int, float)) or nxt <= at:
        return True

    first, last = syls[0].get("StartTime"), syls[-1].get("EndTime")

    if not isinstance(first, (int, float)) or not isinstance(last, (int, float)):
        return True

    return (last - first) <= (nxt - at) * BLEND_LONG
