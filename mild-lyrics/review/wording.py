"""Checks on casing, brackets round ad-libs, credits and the header."""

from __future__ import annotations

import re

from sources.contributors import writers_of
from .report import _fmt, _words, ERROR, NOTE, Report, Row, WARN
from .splits import _bare, DASHES


def _worded(rows: list[Row]) -> bool:
    """Whether this document is timed word by word, judged from the data, not
    its Type."""
    return any(len([c for c in r.chips if c.start is not None]) > 1
               for r in rows if r.kind == "lead")


PARENS = "()"


def _check_parens(rep: Report, rows: list[Row]) -> None:
    """Ad-libs typed into a lead line in a word-timed document, which has
    Background groups for them."""
    if not _worded(rows):
        return

    for row in rows:
        if row.kind != "lead":
            continue

        said = row.text()

        if not any(ch in said for ch in PARENS):
            continue

        inside = re.findall(r"\([^)]*\)?", said) or ["()"]

        rep.say(row, ERROR, "parens",
                f"“{inside[0]}” is typed into the line; make it an ad-lib")
        for ci, chip in enumerate(row.chips):
            for i, ch in enumerate(chip.text):
                if ch in PARENS:
                    chip.mark(i, i + 1, "parens", ERROR,
                              "a bracket in the line's own words")


def _spelled_word(word: str) -> bool:
    """Whether a whole word is being spelled out: B-A-B-Y, F-R-I-E-N-D-S."""
    parts = [p for p in re.split("[" + re.escape(DASHES) + "]", word) if p]

    return len(parts) > 1 and all(len(_bare(p)) <= 1 for p in parts)


def _case_of(text: str) -> str:
    """How a line is cased: "upper", "lower", "title" (four words or more), or
    "". Spelled-out words, caseless scripts and the first word are not
    counted."""
    words = [w for w in re.split(r"\s+", text.strip())
             if any(c.isupper() or c.islower() for c in w)]
    cased = [c for c in "".join(words) if c.isupper() or c.islower()]

    if len(words) < 2 or not cased:
        return ""

    first = next((c for c in text if c.isalpha()), "")

    if not any(c.isupper() for c in cased):
        return "lower" if first.isupper() or first.islower() else ""

    spoken = [w for w in words if not _spelled_word(w)]
    said = [c for c in "".join(spoken) if c.isupper() or c.islower()]

    if len(spoken) < 2 or not said:
        return ""

    if not any(c.islower() for c in said):
        return "upper"

    rest = [w for w in words[1:] if not _spelled_word(w)]
    heads = [w for w in rest if next((c for c in w if c.isalpha()), "").isupper()]

    if rest and len(heads) == len(rest) and len(words) >= 4:
        return "title"

    return ""


CASE_SAYS = {
    "upper": "line is all capitals",
    "lower": "line has no capitals, not even the first letter",
    "title": "every word is capitalised, like a title",
}
CASE_STYLE = {
    "upper": "lines in capitals",
    "lower": "lines with no capitals",
    "title": "lines in title case",
}
CASE_STYLE_AT = 0.5
CASE_STYLE_MIN = 7

ENGLISH_ENOUGH = {"en", "eng", "pcm", "sco", "jam"}

LONE_I = re.compile(r"^i(?:['\u2019](?:m|ve|ll|d))?$")


def _check_i(rep: Report, rows: list[Row]) -> None:
    """A lone lower-case "i" in an English (or English-lexifier) lyric; a note
    when the whole lyric is lower case."""
    if not str(rep.lang or "en").lower().split("_")[0] in ENGLISH_ENOUGH:
        return

    lead = [r for r in rows if r.kind == "lead" and r.text().strip()]
    lower = sum(1 for r in lead if _case_of(r.text()) == "lower")
    style = len(lead) >= CASE_STYLE_MIN and lower >= len(lead) * CASE_STYLE_AT
    level = NOTE if style else WARN

    for row in rows:
        for first, last in _words(row.chips):
            core = "".join(c.text for c in row.chips[first:last + 1])
            bare = core.strip().strip(BARE_PUNCT)

            if not LONE_I.match(bare):
                continue

            chip = row.chips[first]
            at = chip.text.find("i")
            said = f"“{bare}” should be capital I"

            rep.say(row, level, "lower-i", said, chip.start, first)
            if at >= 0:
                chip.mark(at, at + 1, "lower-i", level, said)
            else:
                chip.flag("lower-i", level)


BARE_PUNCT = " \t.,!?;:()[]{}\"\u201c\u201d\u2018\u2019-\u2014\u2013"


def _check_case(rep: Report, rows: list[Row]) -> None:
    """Lines shouting, whispering or dressed as titles, said once when it is
    how the whole document is written."""
    lead = [r for r in rows if r.kind == "lead" and r.text().strip()]
    seen = [(r, _case_of(r.text())) for r in lead]
    counts: dict = {}

    for _r, kind in seen:
        if kind:
            counts[kind] = counts.get(kind, 0) + 1

    style = {k for k, n in counts.items()
             if len(seen) >= CASE_STYLE_MIN and n >= len(seen) * CASE_STYLE_AT}

    style.discard("upper")
    for kind in sorted(style):
        rep.say(None, NOTE, f"case-{kind}",
                f"{CASE_STYLE[kind]}: {counts[kind]} of {len(seen)}, so a style")

    for row, kind in seen:
        if kind and kind not in style:
            rep.say(row, WARN, f"case-{kind}", CASE_SAYS[kind])


def _check_document(rep: Report, rows: list[Row], length: float) -> None:
    """The things that are about the file rather than about any one line."""
    timed = [r for r in rows if r.start is not None]

    if not timed:
        rep.say(None, NOTE, "unsynced", "nothing in this document is timed")
        return

    if length and length > 0:
        ends = [c.end for r in rows for c in r.chips if c.end is not None]
        over = [e for e in ends if e > length + 0.05]

        if over:
            rep.say(None, ERROR, "past-the-end",
                    f"{len(over)} piece{'' if len(over) == 1 else 's'} past the "
                    f"track's end ({_fmt(max(ends))} vs {_fmt(length)})")

    seen: dict = {}

    for r in rows:
        if r.kind != "lead" or r.start is None:
            continue

        key = (r.text().strip().lower(), round(r.start, 3))

        if not key[0]:
            continue

        if key in seen:
            rep.say(r, WARN, "duplicate",
                    f"same words, same time as line {seen[key]}")
        else:
            seen[key] = r.n

    for r in rows:
        if r.start is not None and not r.text().strip():
            rep.say(r, WARN, "empty-line",
                    f"timed line with no words ({_fmt(r.start)})")


FEAT = re.compile(r"[\(\[]\s*(?:feat|ft|featuring|with)\.?\s+([^\)\]]+)[\)\]]",
                  re.I)
FEAT_APART = re.compile(r"\s*(?:,|&|\bx\b|\band\b)\s*", re.I)


def _featured(*texts) -> list[str]:
    """The guests named in any of these, in the order they are named."""
    out: list[str] = []

    for text in texts:
        for chunk in FEAT.findall(str(text or "")):
            for name in FEAT_APART.split(chunk):
                name = name.strip(" .\u2014-")

                if name and name.lower() not in [o.lower() for o in out]:
                    out.append(name)

    return out


def _check_credits(rep: Report, doc: dict, rows: list[Row],
                   title: str, artist: str) -> None:
    """The header against the song: missing songwriters, and a "(feat. ...)"
    song with no second voice (a note, one way only)."""
    if not writers_of(doc):
        rep.say(None, WARN, "no-writers",
                "no songwriter credits")

    named = _featured(title or doc.get("Title"), artist or doc.get("Artist"),
                      rep.whose)

    if named and not any(r.opposite for r in rows):
        who = named[0] if len(named) == 1 else (
            ", ".join(named[:-1]) + " and " + named[-1])

        rep.say(None, NOTE, "one-voice",
                f"{who} is a guest, but every line is one voice "
                f"(guest lines use agent v2)")
