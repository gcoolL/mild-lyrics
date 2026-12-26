"""Masked words (f**k): found in a document, and filled in from another copy of the song.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import bisect
import re

import lyric_doc as SL
from .judging import _items, _key

MASK = "*"
UNMASK_EDGE = "\"'`“”‘’(){}[]<>,.!?;:…-–—"
UNMASK_SHARE = 0.5
UNMASK_REACH = 4


def _bare(word: str) -> tuple[str, str, str]:
    """A word as (punctuation, letters, punctuation)."""
    i, j = 0, len(word)

    while i < j and word[i] in UNMASK_EDGE:
        i += 1

    while j > i and word[j - 1] in UNMASK_EDGE:
        j -= 1

    return word[:i], word[i:j], word[j:]


def _hidden(word: str) -> bool:
    """Whether a word has had letters taken out (two or more characters, not
    *wrapped* in stars)."""
    core = _bare(word)[1]

    if MASK not in core or len(core) < 2:
        return False

    lead, tail = core[:1] == MASK, core[-1:] == MASK

    return not (lead and tail and core.strip(MASK))


def _blank(mask: str) -> bool:
    """Whether a mask says nothing about the word (stars only, standing in for
    it)."""
    return not _bare(mask)[1].strip(MASK)


def _fill(mask: str, word: str) -> str:
    """`mask` with its hidden letters filled from `word`, or "" if the lengths
    or visible letters disagree."""
    lo, core, hi = _bare(mask)
    said = _bare(word)[1]

    if len(core) != len(said) or MASK not in core or MASK in said or _blank(mask):
        return ""

    out = []

    for m, s in zip(core, said):
        if m != MASK:
            if m.lower() != s.lower():
                return ""

            out.append(m)
        elif s.isalnum() or s in "'’-":
            out.append(s)
        else:
            return ""

    return lo + "".join(out) + hi


def _syl_words(syls: list) -> list[tuple]:
    """(where, text) for every word in one group, located by character range
    (syllable, from, to)."""
    out, run, word = [], [], ""

    for k, y in enumerate(syls or []):
        if not isinstance(y, dict):
            continue

        text = str(y.get("Text") or "")
        at = 0

        for piece in re.split(r"(\s+)", text):
            if not piece:
                continue

            if piece.strip():
                run.append((k, at, at + len(piece)))
                word += piece
            elif word:
                out.append((tuple(run), word))

                run, word = [], ""

            at += len(piece)

        if word and not y.get("IsPartOfWord"):
            out.append((tuple(run), word))

            run, word = [], ""

    if word:
        out.append((tuple(run), word))

    return out


def _spread(word: str, widths: list) -> list:
    """`word` cut into as many pieces as the mask it replaces, in the mask's
    own proportions."""
    if len(widths) < 2:
        return [word]

    if len(word) <= len(widths):
        return [word[n:n + 1] for n in range(len(widths))]

    total = sum(widths) or len(widths)
    out, at, done = [], 0, 0

    for n, w in enumerate(widths):
        done += w

        upto = len(word) if n == len(widths) - 1 else round(len(word) * done / total)
        upto = max(at, min(int(upto), len(word)))

        out.append(word[at:upto])

        at = upto

    return out


def _groups_of(it: dict, i: int) -> list[tuple]:
    """One line's groups as (where, holder): its lead's syllables, or the
    line's Text."""
    lead = it.get("Lead")
    syls = lead.get("Syllables") if isinstance(lead, dict) else None
    out = [(("lead", i), lead if isinstance(syls, list) and syls else it)]

    for k, g in enumerate(it.get("Background") or []):
        if isinstance(g, dict):
            out.append((("bg", i, k), g))

    return out


def _word_slots(items: list) -> list[tuple]:
    """Every word in a document in sung order, as (where, which, text)."""
    out = []

    for i, it in enumerate(items):
        for where, group in _groups_of(it, i):
            syls = group.get("Syllables")

            if isinstance(syls, list) and syls:
                out += [(where, idx, text) for idx, text in _syl_words(syls)]
                continue

            out += [(where, w, word) for w, word
                    in enumerate(str(group.get("Text") or "").split())]

    return out


def masked_words(doc) -> int:
    """How many words in this document have had letters taken out of them."""
    return sum(1 for _w, _i, text in _word_slots(_items(SL.payload(doc or {})))
               if _hidden(text))


def _slot_key(at: int, text: str) -> str:
    """One word as the aligner compares it; masked and letterless words get
    keys that never match."""
    key = _key(text)

    return key if key and not _hidden(text) else f"\x00{at}"


def _stand_in(mask: str, word: str) -> str:
    """The word a blank mask stands in for, when the donor has exactly one word
    between the same two neighbours."""
    lo, _core, hi = _bare(mask)
    said = _bare(word)[1]

    if len(said) < 2 or MASK in said or not any(c.isalnum() for c in said):
        return ""

    return lo + said + hi


def _spine(a: list, b: list) -> list:
    """Anchor pairs (i, j) for two tellings of one song: words unique on both
    sides, longest forward run (patience diff)."""
    from difflib import SequenceMatcher

    ca, cb = {}, {}

    for x in a:
        ca[x] = ca.get(x, 0) + 1

    for x in b:
        cb[x] = cb.get(x, 0) + 1

    where = {}

    for j, x in enumerate(b):
        if cb[x] == 1 and ca.get(x) == 1:
            where[x] = j

    once = [(i, where[x]) for i, x in enumerate(a) if x in where]
    tails, back, at = [], [None] * len(once), []

    for n, (_i, j) in enumerate(once):
        k = bisect.bisect_left(tails, j)

        if k == len(tails):
            tails.append(j)
            at.append(n)
        else:
            tails[k], at[k] = j, n

        back[n] = at[k - 1] if k else None

    spine = []
    n = at[-1] if at else None

    while n is not None:
        spine.append(once[n])

        n = back[n]

    spine.reverse()

    out, i0, j0 = [], -1, -1

    for i1, j1 in spine + [(len(a), len(b))]:
        if i1 > i0 + 1 and j1 > j0 + 1:
            sm = SequenceMatcher(None, a[i0 + 1:i1], b[j0 + 1:j1], autojunk=False)

            out += [(i0 + 1 + i + t, j0 + 1 + j + t)
                    for i, j, n in sm.get_matching_blocks() for t in range(n)]

        if i1 < len(a):
            out.append((i1, j1))

        i0, j0 = i1, j1

    return out


def _unglue(mask: str, theirs: list, at: int) -> str:
    """Undo a mask glued to its neighbour ("the*****") against the donor's two
    words."""
    lo, core, hi = _bare(mask)
    lead = len(core) - len(core.lstrip(MASK))
    tail = len(core) - len(core.rstrip(MASK))

    if bool(lead) == bool(tail):
        return ""

    said, run = (core[:-tail], core[-tail:]) if tail else (core[lead:], core[:lead])

    if not any(c.isalnum() for c in said):
        return ""

    j = at if tail else at + 1
    k = at + 1 if tail else at

    if not (0 <= j < len(theirs) and 0 <= k < len(theirs)):
        return ""

    if MASK in said:
        got = _fill(said, theirs[j])
    else:
        got = said if _key(said) and _key(said) == _key(theirs[j]) else ""

    if not got:
        return ""

    hidden = _stand_in(run, theirs[k]) if _blank(run) else _fill(run, theirs[k])

    if not hidden:
        return ""

    return f"{lo}{got} {hidden}{hi}" if tail else f"{lo}{hidden} {got}{hi}"


def _like(mask: str, word: str) -> bool:
    """Whether a donor word could be what a damaged mask was written over (its
    letters appear in order)."""
    said = _bare(word)[1].casefold()
    core = _bare(mask)[1].casefold()

    if not said or MASK in said or core.strip(MASK) == "":
        return False

    at = 0

    for c in core:
        if c == MASK:
            continue

        at = said.find(c, at) + 1

        if at <= 0:
            return False

    return True


def _opens(slots: list, at: int) -> bool:
    """Whether this word begins a line, in the document it came out of.

    A group start, or the word before it ending a sentence. Both are reasons
    for a capital that have nothing to do with the word itself, which is the
    whole of what this is asked for.
    """
    if at <= 0 or slots[at - 1][0] != slots[at][0]:
        return True

    return any(c in ".!?\u2026" for c in _bare(slots[at - 1][2])[2])


def _uncapped(mask: str, got: str, opens: bool, they_open: bool) -> str:
    """`got` with a capital from the donor's line break taken off, only where
    every condition for that holds."""
    if opens or not they_open:
        return got

    if next((c for c in _bare(mask)[1] if c != MASK), ""):
        return got

    lo, said, hi = _bare(got)

    if not said[:1].isupper() or any(c.isupper() for c in said[1:]):
        return got

    return lo + said[:1].lower() + said[1:] + hi


def _recase(mask: str, word: str) -> str:
    """`word` wearing the mask's own capital, where the mask kept one."""
    first = next((c for c in _bare(mask)[1] if c != MASK), "")

    if first.isupper() and word[:1].islower():
        return word[:1].upper() + word[1:]

    if first.islower() and word[:1].isupper():
        return word[:1].lower() + word[1:]

    return word


def _only_fit(mask: str, theirs: list, memo: dict) -> str:
    """The word the donor hides when it knows only one that fits (unanimous
    across the donor)."""
    if mask in memo:
        return memo[mask]

    said = {}

    for word in theirs:
        got = _fill(mask, word)

        if got:
            said[got.casefold()] = got

            if len(said) > 1:
                break

    memo[mask] = next(iter(said.values())) if len(said) == 1 else ""

    return memo[mask]


def _flanked(a: list, k: int, b: list, memo: dict) -> int | None:
    """Where the donor has the word a blank mask hides by its two neighbours:
    every place it puts one word between them agrees (repeated choruses the
    spine misaligns). None when unsure."""
    lo, hi = (a[k - 1] if k else ""), (a[k + 1] if k + 1 < len(a) else "")

    if not lo or not hi or lo[0] in "\x00\x01" or hi[0] in "\x00\x01":
        return None

    if (lo, hi) not in memo:
        at = [j for j in range(1, len(b) - 1) if b[j - 1] == lo and b[j + 1] == hi]
        said = {b[j] for j in at}
        memo[(lo, hi)] = at[0] if len(said) == 1 and not next(iter(said))[:1] in "\x00\x01" \
            and not said & {lo, hi} else None

    return memo[(lo, hi)]


def _unmask_with(doc, donor):
    """`doc` with every mask this donor can fill filled, and how many, aligned
    as one stream of words."""
    body = SL.payload(doc or {})
    items = _items(body)
    mine = _word_slots(items)
    holes = [k for k, (_w, _i, text) in enumerate(mine) if _hidden(text)]
    yours = _word_slots(_items(SL.payload(donor or {})))
    theirs = [text for _where, _which, text in yours]

    if not holes or not theirs:
        return doc, 0

    a = [_slot_key(k, text) for k, (_w, _i, text) in enumerate(mine)]
    b = [_key(w) or f"\x01{k}" for k, w in enumerate(theirs)]
    anchors = _spine(a, b)
    real = sum(1 for x in a if not x.startswith("\x00"))

    if not real or len(anchors) < UNMASK_SHARE * real:
        return doc, 0

    fixes, mends, only, flank = {}, 0, {}, {}

    for k in holes:
        mask = mine[k][2]
        at = bisect.bisect_left(anchors, (k, -1))
        i0, j0 = anchors[at - 1] if at else (-1, -1)
        i1, j1 = anchors[at] if at < len(anchors) else (len(a), len(b))
        want = j0 + (k - i0)
        lo = hi = 0

        if j0 < want < j1:
            lo = max(j0 + 1, want - UNMASK_REACH)
            hi = min(j1, want + UNMASK_REACH + 1)

        got, src = "", None

        if _blank(mask):
            if i0 < k < i1 and j0 < want < j1 and i1 - i0 == j1 - j0:
                got, src = _stand_in(mask, theirs[want]), want
        else:
            for j in sorted(range(lo, hi), key=lambda x: (abs(x - want), x)):
                got = _fill(mask, theirs[j])

                if got:
                    src = j

                    break

        if not got and j0 < want and want + 1 < j1:
            got = _unglue(mask, theirs, want)

        if not got and not _blank(mask):
            got = _only_fit(mask, theirs, only)

        if not got and not _blank(mask) and i1 - i0 == 2 and j1 - j0 == 2 \
                and 0 <= want < len(theirs) and _like(mask, theirs[want]):
            got, src = _recase(mask, _stand_in(mask, theirs[want])), want

        if not got and _blank(mask):
            j = _flanked(a, k, b, flank)

            if j is not None:
                got, src = _stand_in(mask, theirs[j]), j

        if got:
            if src is not None:
                got = _uncapped(mask, got, _opens(mine, k), _opens(yours, src))

            fixes[(mine[k][0], mine[k][1])] = got

            mends += 1

    if not mends:
        return doc, 0

    fresh = {k: v for k, v in body.items() if k not in ("Content", "Lines")}
    fresh["Content"] = _unmask_write(items, fixes)

    if isinstance(doc, dict) and isinstance(doc.get("Content"), dict):
        fresh = {**doc, "Content": fresh}

    return fresh, mends


def _retext(text: str, swaps: list) -> str:
    """A line's own text, with each mask swapped for the word it was hiding.

    One occurrence each, left to right, which is what makes a line with the
    same mask written twice in it come out right: nothing filled in can
    contain a mask, so the next search passes over what has just been put in.
    """
    for mask, filled in swaps:
        at = text.find(mask)

        if at >= 0:
            text = text[:at] + filled + text[at + len(mask):]

    return text


def _unmask_group(where, group: dict, fixes: dict) -> tuple:
    """One group with its masks filled in, and the swaps that were made."""
    swaps = []
    syls = group.get("Syllables")

    if isinstance(syls, list) and syls:
        said = list(syls)
        edits: dict = {}

        for idx, text in _syl_words(said):
            got = fixes.get((where, idx))

            if not got:
                continue

            swaps.append((text, got))

            bits = _spread(got, [hi - lo for _k, lo, hi in idx])

            for (k, lo, hi), bit in zip(idx, bits):
                edits.setdefault(k, []).append((lo, hi, bit))

        if not swaps:
            return group, swaps

        for k, rows in edits.items():
            was = str(said[k].get("Text") or "")

            for lo, hi, bit in sorted(rows, reverse=True):
                was = was[:lo] + bit + was[hi:]

            said[k] = {**said[k], "Text": was}

        group = {**group, "Syllables": said}
    else:
        text = str(group.get("Text") or "")

        for w, word in enumerate(text.split()):
            got = fixes.get((where, w))

            if got:
                swaps.append((word, got))

        if not swaps:
            return group, swaps

    if isinstance(group.get("Text"), str) and swaps:
        group = {**group, "Text": _retext(group["Text"], swaps)}

    return group, swaps


def _unmask_write(items: list, fixes: dict) -> list:
    """The document again, with the words that were hidden written into it."""
    out = []

    for i, it in enumerate(items):
        own, fresh = it, dict(it)
        bg = list(it.get("Background") or [])

        for where, group in _groups_of(own, i):
            got, said = _unmask_group(where, group, fixes)

            if not said:
                continue

            if where[0] == "bg":
                bg[where[2]] = got
            elif group is own:
                fresh = dict(got)
            else:
                fresh["Lead"] = got

                if isinstance(fresh.get("Text"), str):
                    fresh["Text"] = _retext(fresh["Text"], said)

        if bg:
            fresh["Background"] = bg

        out.append(fresh)

    return out
