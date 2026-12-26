"""Whole lines: split, merged, copied, moved, given to a singer or the backing."""

from __future__ import annotations

import copy

import lyric_doc as SL
from .. import song_parts as SP
from ..model import Doc, Group, Line, Syl, words_in
from .syllables import _tidy


# --------------------------------------------------------------------- lines
def split_line(doc: Doc, idx: int, word: int) -> str | None:
    """Break a line in two before word `word` of its lead.

    Backing voices follow the half they sound in, by time where the line is
    timed and the first half otherwise -- an ad-lib whose line has been split
    belongs with whichever part it answers, and there is nothing else to go on.
    """
    if not 0 <= idx < len(doc.lines):
        return None

    ln = doc.lines[idx]
    got = ln.lead.words()

    if not 0 < word < len(got):
        return None

    cut = got[word][0]
    first = Line(_tidy(Group(ln.lead.syls[:cut])), [], ln.agent,
                 song_part=ln.song_part)
    second = Line(_tidy(Group(ln.lead.syls[cut:])), [], ln.agent,
                  song_part=ln.song_part)
    said, read = ln.lead.roman, ln.lead.roman.split()
    spots = SL.reading_spots([s.text for s in ln.lead.syls],
                             [s.roman for s in ln.lead.syls], said) if said else None
    at = next((s[0] for s in (spots or [])[cut:] if s), None)

    if at is not None:                  # cut where the syllables' own readings are
        first.lead.roman, second.lead.roman = said[:at].strip(), said[at:].strip()
    elif len(read) == len(got):         # a whole line's reading, word for word
        first.lead.roman = " ".join(read[:word])
        second.lead.roman = " ".join(read[word:])

    edge = second.lead.span()[0]

    for g in ln.bg:
        gs = g.span()[0]

        (second if edge is not None and gs is not None and gs >= edge
         else first).bg.append(g)

    first.start, first.end = first.span()
    second.start, second.end = second.span()
    doc.lines[idx:idx + 1] = [first, second]

    return "split the line"


def merge_lines(doc: Doc, idx: int, count: int = 2) -> str | None:
    """Run `count` lines together from `idx`, in the order they are written."""
    if not 0 <= idx < len(doc.lines) or count < 2:
        return None

    run = doc.lines[idx:idx + count]

    if len(run) < 2:
        return None

    lead = Group([s for ln in run for s in ln.lead.syls])

    # A reading typed for a whole line has no syllable to come along with.
    if any(ln.lead.roman.strip() for ln in run):
        lead.roman = " ".join(filter(None, (ln.lead.roman_text() for ln in run)))

    out = Line(_tidy(lead), [g for ln in run for g in ln.bg], run[0].agent,
               song_part=run[0].song_part)
    out.start, out.end = out.span()

    if out.start is None:
        out.start = next((ln.start for ln in run if ln.start is not None), None)
        out.end = next((ln.end for ln in reversed(run) if ln.end is not None), None)

    doc.lines[idx:idx + count] = [out]

    return f"merged {len(run)} lines"


def duplicate_lines(doc: Doc, indices: list[int]) -> str | None:
    """Copy lines in place, keeping their times. Here for the phone's editor, which is checked
    against it and delete_lines: this one uses duplicate_rows and delete_rows.

    Kept rather than cleared on purpose: a duplicated chorus is nearly always
    about to be moved somewhere else in time, and starting from the times it
    had is a shorter trip than starting from nothing.
    """
    idx = sorted(i for i in indices if 0 <= i < len(doc.lines))

    if not idx:
        return None

    for i in reversed(idx):
        doc.lines.insert(i + 1, copy.deepcopy(doc.lines[i]))

    return f"duplicated {len(idx)} line(s)"


def duplicate_rows(doc: Doc, rows) -> str | None:
    """Copy what is selected in place, times and all; a backing voice alone, a
    lead with its whole line."""
    want: dict = {}

    for row in rows:
        line, voice = row if isinstance(row, tuple) else (row, 0)

        if 0 <= line < len(doc.lines):
            want.setdefault(line, set()).add(voice)

    if not want:
        return None

    lines = voices = 0

    for line in sorted(want, reverse=True):
        picked = want[line]

        if 0 in picked:
            doc.lines.insert(line + 1, copy.deepcopy(doc.lines[line]))
            lines += 1
            continue

        ln = doc.lines[line]

        for voice in sorted(picked, reverse=True):
            if 1 <= voice <= len(ln.bg):
                ln.bg.insert(voice, copy.deepcopy(ln.bg[voice - 1]))
                voices += 1

    said = []

    if lines:
        said.append(f"duplicated {lines} line(s)")

    if voices:
        said.append(f"duplicated {voices} backing vocal(s)")

    return ", ".join(said) if said else None


def delete_rows(doc: Doc, rows) -> str | None:
    """Delete what is selected, by rows: a backing voice alone; a line only
    when its lead is selected."""
    want: dict = {}

    for row in rows:
        line, voice = row if isinstance(row, tuple) else (row, 0)

        if 0 <= line < len(doc.lines):
            want.setdefault(line, set()).add(voice)

    if not want:
        return None

    lines = gone = 0

    for line in sorted(want, reverse=True):
        voices = want[line]

        if 0 in voices:
            del doc.lines[line]
            lines += 1
            continue

        ln = doc.lines[line]

        for voice in sorted(voices, reverse=True):
            if 1 <= voice <= len(ln.bg):
                del ln.bg[voice - 1]
                gone += 1

        if not ln.lead.syls and not ln.bg:
            del doc.lines[line]
            lines += 1

    said = []

    if lines:
        said.append(f"deleted {lines} line(s)")

    if gone:
        said.append(f"deleted {gone} backing vocal(s)")

    return ", ".join(said) if said else None


def delete_lines(doc: Doc, indices: list[int]) -> str | None:
    idx = sorted((i for i in indices if 0 <= i < len(doc.lines)), reverse=True)

    if not idx:
        return None

    for i in idx:
        del doc.lines[i]

    return f"deleted {len(idx)} line(s)"


def insert_line(doc: Doc, at: int, text: str = "") -> str | None:
    at = max(0, min(at, len(doc.lines)))

    doc.lines.insert(at, Line(Group([Syl(w) for w in words_in(text)]),
                              song_part=SP.beside(doc, at)))
    return "new line"


def insert_adlib(doc: Doc, line: int, text: str = "") -> str | None:
    """A new ad-lib under a line: its last backing voice, drawn below it."""
    if not 0 <= line < len(doc.lines):
        return None

    doc.lines[line].bg.append(Group([Syl(w) for w in words_in(text)]))
    return "new ad-lib"


def move_lines(doc: Doc, indices: list[int], delta: int) -> str | None:
    idx = sorted(i for i in indices if 0 <= i < len(doc.lines))

    if not idx or delta == 0:
        return None

    if delta < 0 and idx[0] + delta < 0:
        return None

    if delta > 0 and idx[-1] + delta >= len(doc.lines):
        return None

    moved, kept = [doc.lines[i] for i in idx], SP.whole(doc, idx)
    order = idx if delta < 0 else list(reversed(idx))

    for i in order:
        doc.lines[i], doc.lines[i + delta] = doc.lines[i + delta], doc.lines[i]

    SP.settle(doc, moved, kept)
    return "moved"


def set_agent(doc: Doc, indices: list[int], agent: str) -> str | None:
    hit = 0

    for i in indices:
        if 0 <= i < len(doc.lines) and doc.lines[i].agent != agent:
            doc.lines[i].agent = agent

            hit += 1

    return f"{hit} line(s) -> {agent}" if hit else None


def swap_agents(doc: Doc, indices=None) -> str | None:
    """Put every line on the other side: main becomes duet, duet becomes main."""
    rows = (range(len(doc.lines)) if indices is None
            else [i for i in indices if 0 <= i < len(doc.lines)])
    hit = 0

    for i in rows:
        ln = doc.lines[i]
        ln.agent, hit = ("v1" if ln.agent != "v1" else "v2"), hit + 1

    return f"swapped the voices on {hit} line(s)" if hit else None


def to_background(doc: Doc, idx: int, lo: int, hi: int) -> str | None:
    """Move a run of the lead's syllables into a backing voice of its own."""
    if not 0 <= idx < len(doc.lines):
        return None

    ln = doc.lines[idx]

    if not 0 <= lo <= hi < len(ln.lead.syls):
        return None

    run = ln.lead.syls[lo:hi + 1]

    del ln.lead.syls[lo:hi + 1]
    _tidy(ln.lead)
    ln.bg.append(_tidy(Group(run)))
    if not ln.lead.syls and len(ln.bg) == 1:
        ln.lead, ln.bg = ln.bg[0], []

        return "made it a backing line"

    return "moved to backing vocals"


def to_lead(doc: Doc, idx: int, which: int) -> str | None:
    """Fold a backing voice back into the words the lead sings."""
    if not 0 <= idx < len(doc.lines):
        return None

    ln = doc.lines[idx]

    if not 0 <= which < len(ln.bg):
        return None

    g = ln.bg.pop(which)

    ln.lead.syls.extend(g.syls)
    ln.lead.syls.sort(key=lambda s: (s.start is None, s.start or 0.0))
    _tidy(ln.lead)
    return "moved into the lead"
