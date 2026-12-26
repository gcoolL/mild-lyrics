"""Find and replace."""

from __future__ import annotations

import difflib
import unicodedata

from ..model import _clean_line, Doc, Group, Syl, words_in
from .adlibs import _norm_word
from .romanising import _share
from .rows import drop_voice
from .syllables import _at, _tidy

# ------------------------------------------------------------ find / replace
_APOS = "'’‘`"


def fold_map(text: str) -> tuple[str, list[int]]:
    """`text` as the find bar compares it (case, accents and punctuation set
    aside), and for each folded character where it came from."""
    out, at = [], []

    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKD", ch.casefold()):
            if unicodedata.combining(c) or c in _APOS:
                continue

            c = c if c.isalnum() else " "

            if c == " " and (not out or out[-1] == " "):
                continue

            out.append(c)
            at.append(i)

    if out and out[-1] == " ":
        out.pop()
        at.pop()

    return "".join(out), at


def fold(text: str) -> str:
    return fold_map(text)[0]


def find_spans(text: str, query: str) -> list[tuple[int, int]]:
    """Where `query` is in `text`, folded, as (from, to) in `text` itself.
    Punctuation the query starts or ends with is taken where the text has it;
    a query of punctuation alone is matched as written."""
    folded, at = fold_map(text)
    want = fold(query)
    raw = query.strip()

    if not want:
        # Nothing but punctuation: found as written, since the fold drops it.
        out, p = [], text.find(raw) if raw else -1

        while p >= 0:
            out.append((p, p + len(raw)))

            p = text.find(raw, p + len(raw))

        return out

    inner = [n for n, c in enumerate(raw) if c.isalnum()]
    head, tail = (raw[:inner[0]], raw[inner[-1] + 1:]) if inner else ("", "")
    out, p = [], folded.find(want)

    while p >= 0:
        a, b = at[p], at[p + len(want) - 1] + 1

        while b < len(text) and unicodedata.combining(text[b]):
            b += 1

        if tail and text.startswith(tail, b):
            b += len(tail)

        if head and text.endswith(head, 0, a):
            a -= len(head)

        if not out or a >= out[-1][1]:
            out.append((a, b))

        p = folded.find(want, p + len(want))

    return out


def row_has(g: Group, query: str) -> bool:
    """Whether the row's text holds `query`, as replace_in would find it."""
    return bool(find_spans(_flat_group(g)[0], query))


def _flat_group(g: Group) -> tuple[str, list[tuple[int, int]]]:
    """The group written out, and each syllable's (from, to) in it."""
    flat, where = "", []

    for k, s in enumerate(g.syls):
        t = s.text if s.part else s.text.rstrip()

        where.append((len(flat), len(flat) + len(t)))
        flat += t
        if not s.part and k < len(g.syls) - 1:
            flat += " "

    return flat, where


def _reword(old: list[Syl], new: str) -> list[Syl]:
    """A word respelled over its own syllables: cut where it was when it is
    still much the same word, else one syllable over the word's whole time."""
    was = "".join(s.text for s in old)

    if was == new:
        return old

    alike = difflib.SequenceMatcher(None, was.casefold(), new.casefold(),
                                    autojunk=False).ratio() >= 0.6
    pieces = _share([s.text for s in old], new) if alike else None

    if pieces:
        for s, p in zip(old, pieces):
            if s.text != p:
                s.text, s.roman = p, ""

        return old

    starts = [s.start for s in old if s.start is not None]
    ends = [s.end if s.end is not None else s.start for s in old
            if s.start is not None]

    return [Syl(new, min(starts) if starts else None,
                max(ends) if ends else None)]


def _replace_span(g: Group, a: int, b: int, new: str) -> None:
    """Characters a..b of the written-out group become `new`.

    Words outside the span are not touched. The same number of words keeps
    each word's times; otherwise only words still spelled as before do."""
    flat, where = _flat_group(g)
    runs = [r for r in g.words()
            if where[r[0]][0] < b and where[r[-1]][1] > a]

    if not runs:
        return

    lo, hi = where[runs[0][0]][0], where[runs[-1][-1]][1]
    words = words_in(_clean_line(flat[lo:a] + new + flat[b:hi]))
    olds = [[g.syls[k] for k in r] for r in runs]

    if len(words) == len(olds):
        made = [_reword(o, w) for o, w in zip(olds, words)]
    else:
        made = []
        was = [_norm_word("".join(s.text for s in o)) for o in olds]
        now = [_norm_word(w) for w in words]

        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
                None, was, now, autojunk=False).get_opcodes():
            if tag == "equal":
                made += [_reword(olds[i1 + n], words[j1 + n])
                         for n in range(i2 - i1)]
            else:
                made += [[Syl(w)] for w in words[j1:j2]]

    for syls in made:
        for s in syls[:-1]:
            s.part = True

        syls[-1].part = False

    g.syls[runs[0][0]:runs[-1][-1] + 1] = [s for syls in made for s in syls]


def replace_in(doc: Doc, idx: int, voice: int, query: str, new: str) -> int:
    """Replace every `query` in one row's text with `new`; how many were.
    A row left with no words goes the way delete_syllables takes it."""
    g = _at(doc, idx, voice)

    if not g:
        return 0

    spans = find_spans(_flat_group(g)[0], query)

    for a, b in reversed(spans):
        _replace_span(g, a, b, new)

    if not spans:
        return 0

    _tidy(g)

    ln = doc.lines[idx]

    if not g.syls and drop_voice(doc, idx, voice):
        return len(spans)

    if ln.start is not None:
        lo, hi = ln.span()

        if lo is not None:
            ln.start, ln.end = lo, hi

    return len(spans)


def replace_all(doc: Doc, rows, query: str, new: str) -> tuple[int, list]:
    """replace_in over `rows` of (line, voice), last first so a removed row
    moves nobody else: (how many replaced, the rows changed)."""
    done, changed = 0, []

    for i, v in sorted(set(rows), reverse=True):
        n = replace_in(doc, i, v, query, new)

        if n:
            done += n
            changed.append((i, v))

    return done, changed[::-1]
