"""Timing put right once a document is made: small holes closed, overlaps clipped,
punctuation left untimed."""

from __future__ import annotations

import re

import lyric_doc as SL

from .judging import _items, _key, _line_end
from .origin import blended

MASKED = re.compile(r"\*\*+")

WORD_MARKS = re.compile(r"^[&+/@$%#=€£¥]$")


def _mark_only(text) -> bool:
    """Whether a syllable is nothing but punctuation. A mask is not, and
    neither is a symbol that is really a word -- see WORD_MARKS."""
    text = SL.canon(str(text or ""))

    return (not _key(text) and not MASKED.search(text)
            and not WORD_MARKS.match(text.strip()))


SPOKEN_MARKS = set("./:")


def _spoken_mark(prev, y, nxt) -> bool:
    """Whether a punctuation syllable is said: a SPOKEN_MARKS mark welded to
    word material on both sides."""
    if nxt is None or not set(str(y.get("Text") or "").strip()) <= SPOKEN_MARKS:
        return False

    if not str(y.get("Text") or "").strip():
        return False

    before = str((prev or {}).get("Text") or "").rstrip(SL.ZWSP)
    after = str((nxt or {}).get("Text") or "").lstrip(SL.ZWSP)

    return ((bool((prev or {}).get("IsPartOfWord")) or bool(y.get("IsPartOfWord")))
            and bool(before) and before[-1].isalnum()
            and bool(after) and after[0].isalnum())


HOLE_GAP = 0.35


def close_holes(doc):
    """Close the gaps inside a line (lead and backing groups separately) onto
    the next word's start; never across lines."""
    body = SL.payload(doc or {})
    items = _items(body)

    if not items:
        return doc

    out, touched = [], 0

    for it in items:
        got = dict(it)

        for key in ("Lead", "Background"):
            groups = got.get(key)
            groups = [groups] if isinstance(groups, dict) else (
                list(groups) if isinstance(groups, list) else [])
            fresh = []

            for g in groups:
                syls = list((g or {}).get("Syllables") or [])
                said = []

                for a, b in zip(syls, syls[1:] + [None]):
                    if b is not None:
                        gap = (b.get("StartTime") or 0.0) - (a.get("EndTime") or 0.0)

                        if 1e-6 < gap <= HOLE_GAP:
                            a = {**a, "EndTime": b["StartTime"]}

                            touched += 1

                    said.append(a)

                fresh.append({**g, "Syllables": said} if said else g)

            if not fresh:
                continue

            got[key] = fresh[0] if key == "Lead" else fresh

        out.append(got)

    if not touched:
        return doc

    fresh = {k: v for k, v in body.items() if k not in ("Content", "Lines")}
    fresh["Content"] = out

    return fresh


def no_overlap(doc):
    """No line drawn past the next line's start where that part is slack, never
    below what it sings. Blends only; one source's overlaps are
    measurements."""
    if not blended(doc):
        return SL.payload(doc or {})

    doc = SL.payload(doc or {})
    items = _items(doc)

    if len(items) < 2:
        return doc

    key = "Content" if isinstance(doc.get("Content"), list) else "Lines"

    def later(a, b):
        """The later of two moments, either of which may be missing."""
        if a is None:
            return b

        return a if b is None else max(a, b)

    out = []

    for n, it in enumerate(items):
        nxt = SL.line_start(items[n + 1]) if n + 1 < len(items) else None
        end = _line_end(it)
        start = SL.line_start(it)

        if not isinstance(nxt, (int, float)) or not isinstance(end, (int, float)) \
                or end <= nxt:
            out.append(it)
            continue

        if isinstance(start, (int, float)) and start >= nxt:
            out.append(it)
            continue

        def clip(group):
            """The group with its slack past `nxt` taken off, and the last
            moment it is still singing."""
            got = dict(group or {})
            at, done = got.get("StartTime"), got.get("EndTime")

            if isinstance(at, (int, float)) and at >= nxt:
                return got, (max(float(at), float(done))
                             if isinstance(done, (int, float)) else float(at))

            sung = float(at) if isinstance(at, (int, float)) else None
            syls = got.get("Syllables") or []
            last = len(syls) - 1
            fresh = []

            for i, y in enumerate(syls):
                st, en = y.get("StartTime"), y.get("EndTime")

                if isinstance(st, (int, float)) and isinstance(en, (int, float)):
                    if i == last and st < nxt < en:
                        y, en = {**y, "EndTime": nxt}, nxt

                    sung = en if sung is None else max(sung, en)

                fresh.append(y)

            syls = fresh

            if syls:
                got["Syllables"] = syls

            if isinstance(got.get("EndTime"), (int, float)) and got["EndTime"] > nxt:
                got["EndTime"] = nxt if sung is None else max(nxt, sung)

            return got, sung

        new = dict(it)
        floor = float(start) if isinstance(start, (int, float)) else None

        if isinstance(it.get("Lead"), dict):
            new["Lead"], sung = clip(it["Lead"])
            floor = later(floor, sung)

        bg = [g for g in (it.get("Background") or []) if isinstance(g, dict)]

        if bg:
            done = [clip(g) for g in bg]
            new["Background"] = [g for g, _ in done]

            for _, sung in done:
                floor = later(floor, sung)

        new["EndTime"] = nxt if floor is None else max(nxt, floor)

        out.append(new)

    return {**doc, key: out}


OPENING_MARKS = set("«“‘„‚¿¡([{")


def quiet_marks(doc):
    """Timing taken off a punctuation-only syllable, its text riding on a
    neighbour; masked words, spoken marks and marks-only lines excepted."""

    def fixed(group):
        syls = (group or {}).get("Syllables") or []

        if len(syls) < 2 or all(_mark_only(y.get("Text")) for y in syls):
            return group

        out, opening = [], ""

        for i, y in enumerate(syls):
            nxt = syls[i + 1] if i + 1 < len(syls) else None

            if (not _mark_only(y.get("Text")) or not out
                    or _spoken_mark(out[-1], y, nxt)):
                out.append(dict(y, Text=opening + str(y.get("Text") or "")) if opening else dict(y))

                opening = ""

                continue

            t = str(y.get("Text") or "").strip()

            if t and all(c in OPENING_MARKS for c in t) and nxt is not None and not _mark_only(nxt.get("Text")):
                opening += t                 # « “ ¿ ( open the next word, not close the last one
                continue

            out[-1]["Text"] = str(out[-1].get("Text") or "") + str(y.get("Text") or "")
            out[-1]["IsPartOfWord"] = bool(y.get("IsPartOfWord"))

        while len(out) > 1 and _mark_only(out[0].get("Text")):
            out[1] = dict(out[1], Text=str(out[0].get("Text") or "")
                          + str(out[1].get("Text") or ""))

            out.pop(0)

        if len(out) == len(syls):
            return group

        return {**group, "Syllables": out,
                "StartTime": out[0].get("StartTime", group.get("StartTime")),
                "EndTime": out[-1].get("EndTime", group.get("EndTime"))}

    doc = SL.payload(doc or {})
    key = "Content" if isinstance(doc.get("Content"), list) else "Lines"
    items = _items(doc)

    if not items:
        return doc

    out, touched = [], False

    for it in items:
        new = dict(it)

        if isinstance(it.get("Lead"), dict):
            new["Lead"] = fixed(it["Lead"])
            touched = touched or new["Lead"] is not it["Lead"]

        bg = [g for g in (it.get("Background") or []) if isinstance(g, dict)]

        if bg:
            new["Background"] = [fixed(g) for g in bg]
            touched = touched or any(a is not b for a, b in zip(new["Background"], bg))

        out.append(new)

    if not touched:
        return doc

    return {**doc, key: out}
