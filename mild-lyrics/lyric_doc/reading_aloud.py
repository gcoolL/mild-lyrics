"""A line's reading in whatever script it is in, and the ruby drawn over it."""

from __future__ import annotations

import re

from .japanese import furigana, line_readings
from .japanese_readers import _kakasi
from .romanise import _pypinyin, hangul_pieces, LETTERWISE, pinyin_reading
from .scripts import canon, HAN, HANGUL, script_of, SCRIPTED


def readings(texts: list[str], japanese: bool = False, cont=None):
    """Romanisation per piece for a line in any readable script, as (readings,
    owner), a run of one script at a time; owner is -1 outside Japanese."""
    n = len(texts)

    if not n:
        return [], []

    kinds = {script_of(t, japanese) for t in texts if str(t or "").strip()}

    if kinds <= {"ja", ""} and "ja" in kinds:
        return line_readings(texts)

    out, owner = [""] * n, [-1] * n

    for kind, run in _runs(texts, japanese):
        if not kind:
            continue

        if kind == "ja":
            got, _own = line_readings([texts[i] for i in run])

            for i, r in zip(run, got):
                out[i] = r

            continue

        if kind in LETTERWISE:
            read = LETTERWISE[kind]
            word = ""

            for i in run:
                word = word + texts[i] if cont and cont[i] and word else texts[i]
                head = read(word[:len(word) - len(texts[i])])
                full = read(word)
                out[i] = (full[len(head):] if head and full.startswith(head)
                          else read(texts[i]))

            continue

        joined = "".join(canon(texts[i]) for i in run)
        marks = (_ko_spans(joined) if kind == "ko" else
                 [(k, k + 1, r) for k, r in enumerate(pinyin_reading(joined))
                  if r and HAN.match(joined[k])])
        at = 0

        for i in run:
            here = len(canon(texts[i]))
            got = [r for a, _b, r in marks if at <= a < at + here]
            out[i] = " ".join(got) if kind == "zh" else "".join(got)

            at += here

    return out, owner


def _runs(texts: list[str], japanese: bool = False):
    """The pieces of a line grouped into runs of one script; scriptless pieces
    join the run they are in."""
    out: list[tuple[str, list[int]]] = []

    for i, t in enumerate(texts):
        kind = script_of(t, japanese)

        if out and (kind == out[-1][0] or (not kind and out[-1][0])):
            out[-1][1].append(i)
        else:
            out.append((kind, [i]))

    return out


def read_line(text: str, japanese: bool = False) -> str:
    """A whole line's romanisation from its text, a word at a time, or ""."""
    words = canon(str(text or "")).split()

    if not words or not can_read(words, japanese):
        return ""

    derived, _owner = readings(words, japanese)
    got = " ".join(
        ((r or "").strip() + re.search(r"[^\w]*$", w).group()) if (r or "").strip()
        and not re.search(r"[^\w]$", r.strip()) else ((r or "").strip() or w)
        for w, r in zip(words, derived))
    got = re.sub(r"\s+", " ", got).strip()

    return "" if not got or SCRIPTED.search(got) else got


def can_read(texts: list[str], japanese: bool = False) -> bool:
    """Whether this machine can read anything in `texts`: Korean always,
    Japanese and Chinese only with their package."""
    for kind, _run in _runs(texts, japanese):
        if kind == "ko" or kind in LETTERWISE:
            return True

        if kind == "ja" and _kakasi():
            return True

        if kind == "zh" and _pypinyin():
            return True

    return False


def ruby(texts: list[str], japanese: bool = False,
         scripts=("ja", "zh", "ko")):
    """Ruby per piece for every script that has one (furigana, pinyin, Hangul),
    read a run at a time; `scripts` narrows which."""
    out: list[list[tuple[int, int, str]]] = [[] for _ in texts]
    kinds = {script_of(t, japanese) for t in texts if str(t or "").strip()}

    if kinds <= {"ja", ""}:
        return furigana(texts)

    for kind, run in _runs(texts, japanese):
        if kind == "ja":
            # Its own run only: pykakasi handed Hangul drops characters
            # around it (めっちゃ배고파見て loses the 見), and the kanji
            # after a Korean word went without their reading.
            for i, marks in zip(run, furigana([texts[i] for i in run])):
                out[i] = marks

            continue

        if kind not in ("zh", "ko") or kind not in scripts:
            continue

        joined = "".join(str(texts[i] or "") for i in run)
        marks = (_ko_spans(joined) if kind == "ko" else
                 [(k, k + 1, r) for k, r in enumerate(pinyin_reading(joined))
                  if r and HAN.match(joined[k])])
        at = 0

        for i in run:
            here = len(str(texts[i] or ""))
            out[i] = [(a - at, b - at, r) for a, b, r in marks
                      if at <= a < at + here]

            at += here

    return out


def _ko_spans(text: str) -> list[tuple[int, int, str]]:
    """One reading per Hangul block, the whole piece read for context."""
    return [(k, k + 1, r) for k, r in enumerate(hangul_pieces(text))
            if r and HANGUL.match(text[k])]


def geminate(cur: str, nxt: str) -> tuple[str, str] | None:
    """Make っ a doubled consonant carried onto the next syllable, exactly once;
    returns the corrected pair."""
    base = re.sub(r"(tsu|tu)\s*$", "", cur).rstrip()

    if not base or not nxt:
        return None

    head = nxt.lstrip()

    if not head or not head[0].isalpha() or head[0].lower() in "aeiou":
        return None

    dbl = "t" if head[:2].lower() == "ch" else head[0].lower()

    if head[:2].lower() == dbl * 2:
        head = head[1:]

    if base[-1:].lower() != dbl:
        base += dbl

    return base, head
