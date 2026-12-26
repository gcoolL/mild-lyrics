"""Ad-libs written inside a line, taken out to the backing."""

from __future__ import annotations

import copy

from ..model import Doc, from_text, Group
from .syllables import _tidy, cut_hyphens, hyphens_on


# ------------------------------------------------- ad-libs written in a line
def inline_adlibs(doc: Doc, idx: int) -> list[tuple[int, int]]:
    """Bracketed runs sitting inside a line's lead, as (first word, last word).

    "You (Okay) must (Uh) find (Your mind)" -- how a page writes ad-libs that
    are sung between the words. Only a run that closes is one, and a line that
    is nothing BUT brackets is left alone: there is no lead to take them out of.
    """
    g = doc.group(idx, 0) if 0 <= idx < len(doc.lines) else None

    if g is None:
        return []

    words = [g.word_text(run) for run in g.words()]
    runs, i = [], 0

    while i < len(words):
        if words[i][:1] not in ("(", "（"):
            i += 1
            continue

        depth, j = 0, i

        while j < len(words):
            depth += sum(words[j].count(c) for c in "(（")
            depth -= sum(words[j].count(c) for c in ")）")
            if depth <= 0:
                break

            j += 1

        if j < len(words) and depth == 0:
            runs.append((i, j))

            i = j + 1
        else:
            i += 1

    if sum(b - a + 1 for a, b in runs) >= len(words):
        return []

    return runs


def gather_adlibs(doc: Doc, idx: int, how: str = "gather") -> str | None:
    """Take a line's bracketed runs out of its lead as ad-libs: `how` is
    "gather" (one, comma-joined) or "separate"."""
    runs = inline_adlibs(doc, idx)

    if not runs or how not in ("gather", "separate"):
        return None

    ln = doc.lines[idx]
    g = ln.lead
    words = g.words()
    pieces, drop = [], set()

    for a, b in runs:
        syls = [g.syls[k] for w in range(a, b + 1) for k in words[w]]

        drop.update(id(s) for s in syls)

        syls[0].text = syls[0].text.lstrip("(（").lstrip()
        # A comma after the bracket belongs to the word before it: "You
        # (Okay), must" is "You, must" with an ad-lib, not an ad-lib that
        # ends in a comma. Anything else after the bracket stays with it.
        tail = syls[-1].text
        body = tail.rstrip(",;")
        commas = tail[len(body):]
        body = body.rstrip(")）").rstrip()
        syls[-1].text = body

        if commas and a > 0:
            prev = g.syls[words[a - 1][-1]]

            if id(prev) not in drop and not prev.text.endswith(","):
                prev.text += ","

        syls = [s for s in syls if s.text.strip()]

        if syls:
            syls[-1].part = False

            pieces.append(syls)

    g.syls = [s for s in g.syls if id(s) not in drop]

    _tidy(g)
    if not pieces:
        return None

    if how == "separate":
        at = next((n for n, b in enumerate(ln.bg) if not b.lead_in),
                  len(ln.bg))

        for syls in pieces:
            ln.bg.insert(at, Group(syls))
            at += 1
    else:
        old = next((b for b in ln.bg if not b.lead_in), None)

        if old is not None:
            ln.bg.remove(old)
            pieces.append(list(old.syls))

        for n, syls in enumerate(pieces):
            if n and syls[0].text not in ("I",) and not syls[0].text.startswith(
                    ("I'", "I’")):
                syls[0].text = syls[0].text[:1].lower() + syls[0].text[1:]

            if n < len(pieces) - 1 and syls[-1].text[-1:] not in ",;.!?…—-":
                syls[-1].text += ","

        ln.bg.append(Group([s for syls in pieces for s in syls]))

    if ln.start is not None:
        lo, hi = ln.span()

        if lo is not None:
            ln.start, ln.end = lo, hi

    return "moved the bracketed words into ad-libs"


def rewrite_line(doc: Doc, idx: int, text: str) -> str | None:
    """Replace a line with what was typed, keeping the times of each word still
    there (case and punctuation changes included)."""
    if not 0 <= idx < len(doc.lines):
        return None

    new = from_text(text)

    if len(new.lines) != 1:
        return None

    old = doc.lines[idx]
    line = new.lines[0]

    take_times(time_pool([old]), line)
    if hyphens_on():
        cut_hyphens([line])

    line.agent, line.song_part = old.agent, old.song_part

    if line.start is None:
        line.start, line.end = old.start, old.end

    doc.lines[idx] = line

    return "rewrote the line"


def _norm_word(t: str) -> str:
    return "".join(c for c in t.lower() if c.isalnum())


def time_pool(lines: list) -> dict:
    """Every word of these lines with its timed syllables, for take_times:
    {spelling: {which of the lines: [syllables of each]}}."""
    pool: dict = {}

    for n, ln in enumerate(lines):
        for g in ln.groups():
            for run in g.words():
                word = _norm_word(g.word_text(run))

                if word:
                    pool.setdefault(word, {}).setdefault(n, []).append(
                        [copy.copy(g.syls[k]) for k in run])

    return pool


def take_times(pool: dict, line, prefer: int | None = None) -> None:
    """Give each word of `line` the times of the same word in the pool, in
    order -- from line `prefer` of the pool first, where it says, so a line
    rewritten among others takes its own words' times before a neighbour's.
    A word whose spelling only changed in case or punctuation keeps them too;
    one that is really new stays untimed."""
    for g in line.groups():
        out = []

        for s in g.syls:
            free = pool.get(_norm_word(s.text))

            if not free:
                out.append(s)
                continue

            at_line = prefer if prefer in free else next(iter(free))
            olds = free[at_line].pop(0)

            if not free[at_line]:
                del free[at_line]

            if sum(len(o.text) for o in olds) == len(s.text):
                at = 0

                for o in olds:
                    o.text, at = s.text[at:at + len(o.text)], at + len(o.text)
                    o.part = True

                olds[-1].part = False

                out.extend(olds)
            else:
                s.start, s.end, s.roman = olds[0].start, (
                    olds[-1].end if olds[-1].end is not None else
                    olds[-1].start), " ".join(o.roman for o in olds).strip()

                out.append(s)

        g.syls = out

    line.start, line.end = line.span()
