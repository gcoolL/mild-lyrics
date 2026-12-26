"""The parts of a song (Verse, Chorus, ...): which lines are in which, and every
edit to that. A part is a run of neighbouring lines with one Line.song_part,
(key, name). Not Doc.parts, which are lines timed together.
Notes: docs/notes/editor/song_parts.md."""

from __future__ import annotations

import re

from lyric_doc.writing import part_runs
from . import model as M
from .model import PN

NAMES, NONE = PN.NAMES, PN.NONE


def runs(doc) -> list[tuple]:
    """Every run of lines in one part, as (first, last, part or None)."""
    parts = [ln.song_part for ln in doc.lines]

    return [(a, b - 1, parts[a]) for a, b in part_runs(parts)]


def heads(doc) -> dict:
    """{line: (first, last, name)} for every line with a heading over it: each
    run, less the lines before the first part."""
    got = runs(doc)

    if got and got[0][2] is None:
        got = got[1:]

    return {a: (a, b, part[1] if part else "") for a, b, part in got}


def run_of(doc, idx: int) -> tuple:
    return next(r for r in runs(doc) if r[0] <= idx <= r[1])


def used(doc) -> list[str]:
    """The names in this song that are not the usual ones, in order."""
    return list(dict.fromkeys(
        ln.song_part[1] for ln in doc.lines
        if ln.song_part and ln.song_part[1] and ln.song_part[1] not in NAMES))


def stretches(doc, lines) -> list[tuple]:
    """What naming `lines` covers, as (first, last): the lines themselves, and
    for one line alone everything from it to the end of its part."""
    idx = sorted({i for i in lines if 0 <= i < len(doc.lines)})

    if len(idx) == 1:
        return [(idx[0], run_of(doc, idx[0])[1])]

    cuts = [n for n, i in enumerate(idx) if not n or i != idx[n - 1] + 1]

    return [(idx[a], idx[b - 1]) for a, b in zip(cuts, cuts[1:] + [len(idx)])]


def _put(doc, a: int, b: int, part) -> int:
    hit = 0

    for ln in doc.lines[a:b + 1]:
        if ln.song_part != part:
            ln.song_part = part

            hit += 1

    return hit


def _said(name: str, spans: list) -> str:
    where = ", ".join(str(a + 1) if a == b else f"{a + 1}–{b + 1}"
                      for a, b in spans)
    many = len(spans) > 1 or spans[0][0] != spans[0][1]

    return f"{name or NONE}: line{'s' if many else ''} {where}"


def put_name(doc, lines, name: str) -> str | None:
    """Name the part `lines` are in; a whole part is renamed, and fewer lines
    than that become a part of their own."""
    name = PN.clean(name)

    if not name:
        return clear(doc, lines)

    spans, hit = stretches(doc, lines), 0

    for a, b in spans:
        first, last, part = run_of(doc, a)
        key = part[0] if part and (first, last) == (a, b) else M.new_uid()

        hit += _put(doc, a, b, (key, name))

    return _said(name, spans) if hit else None


def clear(doc, lines) -> str | None:
    """Take lines out of any part."""
    spans = stretches(doc, lines)

    return _said("", spans) if sum(_put(doc, a, b, None)
                                   for a, b in spans) else None


def join_above(doc, idx: int) -> str | None:
    """Make the part `idx` is in the rest of the one above it."""
    a, b, _part = run_of(doc, idx)

    if not a:
        return None

    above = doc.lines[a - 1].song_part

    _put(doc, a, b, above)
    return _said(above[1] if above else "", [run_of(doc, idx)[:2]])


# ------------------------------------------------ lines that come and go
def beside(doc, at: int):
    """The part a new line at `at` belongs to: the one it is written after,
    else the one it is written before."""
    near = doc.lines[at - 1:at] if at else doc.lines[:1]

    return near[0].song_part if near else None


def whole(doc, lines) -> set:
    """The keys of the parts that are wholly among `lines`."""
    picked = set(lines)
    ours = {ln.song_part[0] for i, ln in enumerate(doc.lines)
            if i in picked and ln.song_part}

    return ours - {ln.song_part[0] for i, ln in enumerate(doc.lines)
                   if i not in picked and ln.song_part}


def settle(doc, moved: list, kept: set, onto=()) -> bool:
    """Put moved lines (the Line objects) in the part they landed in, unless
    their whole part came along (`kept`). `onto`: the part of the line they
    were dropped on, as a one-tuple; without it, their own where it is next to
    them, else the one above."""
    ids, hit = {id(ln) for ln in moved}, False

    for i, ln in enumerate(doc.lines):
        if id(ln) not in ids or (ln.song_part and ln.song_part[0] in kept):
            continue

        below = next((x for x in doc.lines[i + 1:] if id(x) not in ids), None)
        near = [x.song_part for x in (doc.lines[i - 1] if i else None, below)
                if x is not None]

        if onto:
            part = onto[0]
        elif not near or ln.song_part in near:
            continue
        else:
            part = near[0]

        if ln.song_part != part:
            ln.song_part, hit = part, True

    return hit


def fresh(lines: list) -> None:
    """New keys for lines from another document, so its parts are not taken
    for ones with the same key here."""
    keys: dict = {}

    for ln in lines:
        if ln.song_part:
            key, name = ln.song_part
            ln.song_part = (keys.setdefault(key, M.new_uid()), name)


# -------------------------------------------------------- the text tab
def as_text(doc) -> str:
    """The lyric as text, each part under a [Verse] row of its own."""
    at, out = heads(doc), []

    for i, ln in enumerate(doc.lines):
        if i in at:
            out += ([""] if out else []) + [f"[{at[i][2] or NONE}]"]

        out.append(M.text_row(ln))

    return "\n".join(out)


def rows_of(doc, text: str) -> tuple[list, dict]:
    """Edited text as (rows of words, {row number: name of the part it
    starts}); a name with no words under it is dropped."""
    more, rows, at = set(used(doc)), [], {}
    head = None

    for row in re.split(r"\r?\n", text):
        name = PN.heading(row, more)

        if name is not None:
            head = name
        elif row.strip():
            if head is not None:
                at[len(rows)] = head
                head = None

            rows.append(row)

    return rows, at


def named_rows(doc) -> dict:
    """The {row number: name} that `as_text` writes for this document."""
    return {i: name for i, (_a, _b, name) in heads(doc).items()}


def take_names(lines: list, starts: dict) -> None:
    """Put `lines` in the parts `starts` ({line number: name}) says begin
    there; a part still starting where it did keeps its key."""
    part = above = None

    for i, ln in enumerate(lines):
        was = ln.song_part

        if i in starts:
            name = starts[i]
            same = was is not None and was[1] == name and was != above
            part = was if same else (M.new_uid(), name) if name else None

        above = was

        if ln.song_part != part:
            ln.song_part = part
