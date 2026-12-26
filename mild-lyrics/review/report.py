"""What a review says: marks, rows and the report they make up."""

from __future__ import annotations

import re
import unicodedata

import lyric_doc as SL

ERROR, WARN, NOTE = "error", "warn", "note"
RANK = {NOTE: 1, WARN: 2, ERROR: 3}
LEVELS = (ERROR, WARN, NOTE)

EPS = 0.0005

CLIP_SLIP = 0.050

# ---------------------------------------------------------------- characters
INVISIBLE = {
    "‌": "zero-width non-joiner",
    "‍": "zero-width joiner",
    "⁠": "word joiner",
    "﻿": "byte-order mark",
    "­": "soft hyphen",
    "᠎": "Mongolian vowel separator",
}
ZWSP = "​"
SPACES = {
    " ": "no-break space", " ": "narrow no-break space",
    " ": "figure space", " ": "thin space", " ": "hair space",
    " ": "en space", " ": "em space", " ": "three-per-em space",
    " ": "four-per-em space", " ": "six-per-em space",
    " ": "punctuation space", " ": "medium mathematical space",
    "　": "ideographic space", " ": "Ogham space mark",
    "\t": "tab", "": "vertical tab", "\f": "form feed",
}
BIDI = {
    "‎": "left-to-right mark", "‏": "right-to-left mark",
    "‪": "left-to-right embedding", "‫": "right-to-left embedding",
    "‬": "pop directional formatting", "‭": "left-to-right override",
    "‮": "right-to-left override", "⁦": "left-to-right isolate",
    "⁧": "right-to-left isolate", "⁨": "first strong isolate",
    "⁩": "pop directional isolate",
}
APOSTROPHES = {
    "’": "right single quotation mark",
    "‘": "left single quotation mark",
    "ʼ": "modifier letter apostrophe",
    "ʹ": "modifier letter prime",
    "´": "acute accent",
    "`": "grave accent",
    "′": "prime",
    "＇": "fullwidth apostrophe",
    "՚": "Armenian apostrophe",
    "‛": "single high-reversed-9 quotation mark",
}
QUOTES = {
    "“": "left double quotation mark",
    "”": "right double quotation mark",
    "„": "double low-9 quotation mark",
    "″": "double prime",
    "＂": "fullwidth quotation mark",
}
SHOWN = {"\t": "→", "\n": "↵", "\r": "↵"}
DOT = "·"
BOX = "␣"

SEAM = "|"

CONFUSABLE = ("CYRILLIC", "GREEK")

VOWELS = set("aeiouyàáâäãåèéê"
             "ëìíîïòóôöõ"
             "øùúûüæœ"
             "аеёиоуыэюя")
DIGRAPHS = ("sch", "th", "ch", "sh", "ph", "wh", "gh", "ck", "qu", "ij")

GROUPS = {
    "splits": ("split", "split-digraph", "split-whole", "no-vowel",
               "hyphen-gap", "hyphen-side", "half-spelled"),
    "sync": ("syl-overlap", "word-overlap", "line-overlap", "adlib-overlap",
             "out-of-order", "lines-out-of-order", "backwards", "zero-length",
             "very-short", "very-long", "hole", "outside", "line-end-short",
             "line-end-long",
             "untimed", "negative", "past-the-end", "unsynced"),
    "seams": ("seam",),
}
TABS = ("all", "words", "splits", "sync", "seams")
LEVEL_NAMES = {"error": "wrong", "warn": "doubtful", "note": "worth a look"}
LISTED = {"seams"}


def group_of(kind: str) -> str:
    """Which tab a finding belongs under."""
    for name, kinds in GROUPS.items():
        if kind in kinds:
            return name

    return "words"


def _under(group: str, kind: str) -> bool:
    """Whether a finding of `kind` is shown under the tab `group`."""
    mine = group_of(kind)

    if mine in LISTED:
        return group == mine

    return group in ("", "all") or group == mine


def _script(ch: str) -> str:
    """Which alphabet a letter is written in, by its Unicode name."""
    if not ch.isalpha():
        return ""

    try:
        return unicodedata.name(ch).split()[0]
    except ValueError:
        return ""


def _fmt(t) -> str:
    """A time as a person writes it down."""
    if t is None:
        return "—"

    t = float(t)
    sign = "-" if t < 0 else ""
    t = abs(t)

    return f"{sign}{int(t // 60)}:{t % 60:06.3f}"


stamp = _fmt


def _ms(x: float) -> str:
    """A duration, in the unit the document is written in."""
    return f"{x * 1000:.0f}ms" if abs(x) < 1.0 else f"{x:.3f}s"


def _said(text: str) -> str:
    """A syllable as it can be quoted in a sentence about it."""
    return SL._trim(SL.unzwsp(text or "")) or (text or "").strip() or "—"


def _around(text: str, i: int) -> str:
    """The word one character sits in, for quoting it back."""
    a = i

    while a > 0 and not text[a - 1].isspace():
        a -= 1

    b = i + 1

    while b < len(text) and not text[b].isspace():
        b += 1

    got = shown_text(text[a:b]).strip()

    if not any(ch.isalnum() for ch in got):
        return shown_text(text).strip() or got

    return got or shown_text(text[max(0, i - 8):i + 8])


# -------------------------------------------------------------------- shapes
class Mark:
    """One highlighted run of characters inside one chip.

    `a` and `b` index the SHOWN text, not the document's -- an invisible
    character is drawn as a visible stand-in and the mark has to land on what
    is actually on screen.
    """

    __slots__ = ("a", "b", "kind", "level", "says")

    def __init__(self, a: int, b: int, kind: str, level: str, says: str) -> None:
        self.a, self.b, self.kind, self.level, self.says = a, b, kind, level, says


class Chip:
    """One timed piece of the document -- a syllable, or a whole word.

    `glue` is whether the next chip is part of the same word, read the way the
    player reads it: the flag, unless the text itself carries the separator.
    See SL.word_ends.
    """

    __slots__ = ("text", "shown", "start", "end", "glue", "part", "marks",
                 "flags")

    def __init__(self, text: str, start, end, glue: bool, part: bool = False) -> None:
        self.text, self.start, self.end, self.glue = text, start, end, glue
        self.part = part
        self.shown = shown_text(text)
        self.marks: list[Mark] = []
        self.flags: list[tuple[str, str]] = []

    def mark(self, a: int, b: int, kind: str, level: str, says: str) -> None:
        self.marks.append(Mark(a, b, kind, level, says))

    def flag(self, kind: str, level: str) -> None:
        if (kind, level) not in self.flags:
            self.flags.append((kind, level))

    def worst(self) -> str:
        """The heaviest thing said about this chip, for the colour it draws in."""
        return _worst([m.level for m in self.marks] + [lv for _k, lv in self.flags])

    def shows(self, group: str = "all"):
        """(the marks to draw, the weight of the piece itself) under one tab,
        so the list and the words answer the same question."""
        if group in ("", "all"):
            return list(self.marks), self.flagged()

        return ([m for m in self.marks if group_of(m.kind) == group],
                _worst([lv for k, lv in self.flags if group_of(k) == group]))

    def flagged(self) -> str:
        """The heaviest thing said about the chip as a whole (not its
        characters; see `worst`)."""
        return _worst([lv for _k, lv in self.flags])


def _worst(levels) -> str:
    """The heaviest of a set of weights, or "" for nothing said at all."""
    for want in LEVELS:
        if want in levels:
            return want

    return ""


def shown_text(text: str) -> str:
    """`text` with everything invisible in it replaced by something visible."""
    out = []

    for ch in text or "":
        if ch in SHOWN:
            out.append(SHOWN[ch])
        elif ch == ZWSP or ch in INVISIBLE or ch in BIDI:
            out.append(DOT)
        elif ch in SPACES:
            out.append(BOX)
        else:
            out.append(ch)

    return "".join(out)


class Row:
    """One drawable row of the review: a lead line, or one ad-lib inside it."""

    __slots__ = ("n", "kind", "start", "end", "background", "opposite",
                 "chips", "found", "group", "place")

    def __init__(self, n: int, kind: str, group: int) -> None:
        self.n, self.kind, self.group = n, kind, group
        self.start = self.end = None
        self.background = kind == "bg"
        self.opposite = False
        self.chips: list[Chip] = []
        self.found: list[int] = []
        self.place: int | None = None       # where it is in the report's rows

    def text(self) -> str:
        """What this row spells, the way the player would draw it."""
        out = ""

        for c in self.chips:
            out += c.text if c.glue else SL._trim(c.text) + " "

        return out.strip()

    def first(self):
        """When this row's first word starts, which is when the lyric column
        lights the line; `start` is the <p>'s own statement."""
        starts = [c.start for c in self.chips if c.start is not None]

        return min(starts) if starts else self.start

    def sung_to(self):
        """When this row's last word stops: the line's end as it is drawn."""
        ends = [c.end for c in self.chips if c.end is not None]

        return max(ends) if ends else self.end

    def last(self):
        """When the last of this row's words stops, whatever the row says."""
        ends = [c.end for c in self.chips if c.end is not None]

        if self.end is not None:
            ends.append(self.end)

        return max(ends) if ends else None


class Report:
    """Everything one pass over one document saw."""

    def __init__(self, rule: str, lang: str, whose: str = "") -> None:
        self.rule, self.lang, self.whose = rule, lang, whose
        self.second = ""
        self.kept: list[str] = []
        self.rows: list[Row] = []
        self.findings: list[dict] = []
        self.counts = {ERROR: 0, WARN: 0, NOTE: 0}

    def say(self, row, level: str, kind: str, says: str,
            at=None, chip: int | None = None, fix=None, suggest=None,
            md: str | None = None) -> int:
        """File one finding and return where it went. `fix` is how it can be
        answered (a seam's word and arrangement, for keep_split)."""
        k = len(self.findings)

        self.findings.append({
            "level": level, "kind": kind,
            "says": says if kind in ("seam", "custom") else sentence(says),
            "suggest": suggest, "ignored": False,
            "row": None if row is None else row.place,
            "line": None if row is None else row.n, "chip": chip,
            "at": at if at is not None else (row.start if row else None),
            "fix": fix, "md": md,
        })
        self.counts[level] += 1
        if row is not None:
            row.found.append(k)

        return k

    def total(self) -> int:
        return sum(1 for f in self.findings if not f["ignored"]
                   and group_of(f["kind"]) not in LISTED)

    def ignored(self) -> int:
        """How many findings an ignore rule is keeping off the page."""
        return sum(1 for f in self.findings if f["ignored"])

    def summary(self) -> str:
        if not self.total():
            return "nothing to report"

        return ", ".join(
            f"{self.counts[lv]} {name}" for lv, name in
            ((ERROR, "wrong"), (WARN, "doubtful"), (NOTE, "worth a look"))
            if self.counts[lv])

    def told(self, row: Row, group: str = "all", level: str = "") -> list[tuple]:
        """What to print under one row: (level, kind, sentence, 0), one line
        per kind; splits listed once per bare word."""
        out, seen, said = [], {}, set()

        for k in row.found:
            f = self.findings[k]

            if f["ignored"]:
                continue

            if not _under(group, f["kind"]):
                continue

            if level and f["level"] != level:
                continue

            twice = (f["kind"], f["says"].casefold()
                     if group_of(f["kind"]) == "splits" else f["says"])

            if twice in said:
                continue

            said.add(twice)

            at = seen.get(f["kind"])

            if (at is None or group_of(f["kind"]) in ("splits",) + tuple(LISTED)
                    or f["kind"] == "custom"):
                seen[f["kind"]] = len(out)

                out.append([f["level"], f["kind"], f["says"], 0, k])
            else:
                first, more = out[at][2].rstrip("."), f["says"].rstrip(".")

                if more not in first.split("; "):
                    out[at][2] = f"{first}; {more}."

        return [tuple(x) for x in out]

    def in_group(self, group: str, level: str = "") -> list:
        """The findings under one tab, in list order; `level` narrows to one
        weight."""
        return [f for f in self.findings if not f["ignored"]
                and _under(group, f["kind"])
                and (not level or f["level"] == level)]

    def group_counts(self) -> dict:
        """How many findings each tab holds, for the strip that names them."""
        out = {name: 0 for name in TABS}

        for f in self.findings:
            if f["ignored"]:
                continue

            mine = group_of(f["kind"])

            if mine not in LISTED:
                out["all"] += 1

            out[mine] += 1

        return out

    def kinds(self) -> list[tuple[str, int]]:
        """What was found, commonest first."""
        got: dict = {}

        for f in self.findings:
            if f["ignored"]:
                continue

            got[f["kind"]] = got.get(f["kind"], 0) + 1

        return sorted(got.items(), key=lambda kv: (-kv[1], kv[0]))

    def as_text(self) -> str:
        """The whole review as Discord markdown for the clipboard: a line, then
        its faults, repeats written once."""
        out, groups, at = [], [], {}

        for row in self.rows:
            told = self.told(row, "all")

            if not told:
                continue

            key = (row.kind, row.text(),
                   tuple((kind, says) for _lv, kind, says, _m, _k in told))

            if key in at:
                groups[at[key]][0].append(row)
            else:
                at[key] = len(groups)

                groups.append(([row], told))

        for rows, told in groups:
            if out:
                out.append("")

            what = "Line" if rows[0].kind == "lead" else "Ad-lib in line"

            if len(rows) > 1:
                what += "s"

            where = ", ".join([str(r.n) for r in rows]
                              + [_fmt(r.first()) for r in rows])

            out.append(f"**{what} {where}:** {_md(rows[0].text())}")
            for _level, _kind, says, _more, k in told:
                out.extend((self.findings[k].get("md") or says).split("\n"))

        loose = [f for f in self.findings if f["row"] is None and not f["ignored"]]

        if loose:
            if out:
                out.append("")

            for f in loose:
                out.extend(f["says"].split("\n"))

        return "\n".join(out)


def _md(text: str) -> str:
    """Lyric text made safe to paste into Discord's markdown."""
    for ch in "\\*_~`":
        text = text.replace(ch, "\\" + ch)

    return text


def _md_split(core: str, as_cut: str, why: str, right: str, sung) -> str:
    """A split finding as the copy writes it, the pieces in italics:
    *like, "Who* is split as *like, "**|**Who*. Correct split: *like, **|**"Who*

    with each seam in bold, so the cut stands out from the letters."""

    def cut(text: str) -> str:
        return _md(text).replace(SEAM, f"**{SEAM}**")

    head = f"*{_md(core)}* is split as *{cut(as_cut)}*{why}. "

    if len(sung) <= 1:
        return head + "Should not be split."

    return head + f"Correct split: *{cut(right)}*"


def sentence(says: str) -> str:
    """A finding as the review prints it: straight quotes, a capital first.

    The quotes are the ones the review wraps round what it quotes; a curly
    apostrophe INSIDE a lyric it is quoting is the lyric's, and stays.
    """
    says = (says or "").replace("\u201c", '"').replace("\u201d", '"')
    head, nl, rest = says.partition("\n")

    if head and (head[-1].isalnum() or head[-1] in ')"') \
            and "Correct split:" not in head:
        head += "."

    says = head + nl + rest

    if says[:1].isalpha():
        says = says[0].upper() + says[1:]

    return says


# --------------------------------------------------------------- the checks
def _chips_of(group: dict) -> list[Chip]:
    """A group's syllables as chips, with the word boundaries already read."""
    syls = [y for y in (group or {}).get("Syllables") or [] if isinstance(y, dict)]
    out = []

    for i, y in enumerate(syls):
        text = y.get("Text")
        text = text if isinstance(text, str) else ""
        nxt = syls[i + 1].get("Text", "") if i + 1 < len(syls) else ""
        glue = bool(y.get("IsPartOfWord")) and not SL.word_ends(text, nxt)
        start, end = y.get("StartTime"), y.get("EndTime")

        out.append(Chip(text,
                        float(start) if isinstance(start, (int, float)) else None,
                        float(end) if isinstance(end, (int, float)) else None,
                        glue and i + 1 < len(syls),
                        bool(y.get("IsPartOfWord"))))

    return out


def _words(chips: list[Chip]) -> list[tuple[int, int]]:
    """Where each word begins and ends in the chip list, as [first, last]."""
    out, first = [], 0

    for i, c in enumerate(chips):
        if not c.glue or i == len(chips) - 1:
            out.append((first, i))

            first = i + 1

    return out


NUMBERS = re.compile(r"\d+(?:[:.,]\d+)*")


def shape(says: str) -> str:
    """A finding with its numbers taken out, which is what "the same" means
    when ignoring every one like it: "runs 117ms into the next line" and
    "runs 300ms into the next line" are one complaint."""
    return NUMBERS.sub("#", says or "")
