"""Checks on characters, brackets, quotes and the ends of lines."""

from __future__ import annotations

import re
import unicodedata

import lyric_doc as SL
from .report import (
    _around, _fmt, _said, _script, APOSTROPHES, BIDI, CONFUSABLE, ERROR, INVISIBLE, NOTE,
    QUOTES, Report, Row, SPACES, WARN, ZWSP,
)


def _check_text(rep: Report, row: Row) -> None:
    """Every character in the row that has no business being in a lyric."""
    for ci, chip in enumerate(row.chips):
        text = chip.text

        if not text:
            rep.say(row, ERROR, "empty-chip",
                    f"empty timed piece at {_fmt(chip.start)}",
                    chip.start, ci)
            chip.flag("empty-chip", ERROR)
        elif not text.strip():
            rep.say(row, WARN, "blank-chip",
                    f"whitespace-only piece at {_fmt(chip.start)}",
                    chip.start, ci)
            chip.flag("blank-chip", WARN)

        scripts = {_script(c) for c in text}

        scripts.discard("")

        latin = "LATIN" in scripts

        for i, ch in enumerate(text):
            name, kind, level = "", "", ERROR

            if ch == ZWSP:
                name, kind = "zero-width space", "invisible"
            elif ch in INVISIBLE:
                name, kind = INVISIBLE[ch], "invisible"
            elif ch in BIDI:
                name, kind = BIDI[ch], "bidi"
            elif ch in SPACES:
                name, kind = SPACES[ch], "space"
            elif ch in ("\n", "\r"):
                name, kind = "line break", "space"
            elif ch in APOSTROPHES:
                name, kind, level = APOSTROPHES[ch], "apostrophe", WARN
            elif ch in QUOTES:
                name, kind, level = QUOTES[ch], "quote", NOTE
            elif ord(ch) < 0x20 or ord(ch) == 0x7f:
                name, kind = f"control character U+{ord(ch):04X}", "control"
            elif latin and _script(ch) in CONFUSABLE:
                name, kind = f"{_script(ch).capitalize()} {ch}", "homoglyph"
            elif not latin and _script(ch) == "LATIN" and scripts & set(CONFUSABLE):
                name, kind = f"Latin {ch}", "homoglyph"

            if not name:
                continue

            said = {
                "invisible": f"invisible {name} (U+{ord(ch):04X})",
                "bidi": f"{name} (U+{ord(ch):04X})",
                "space": f"{name} (U+{ord(ch):04X}), not a plain space",
                "control": f"{name}",
                "apostrophe": f"{name} (U+{ord(ch):04X}) as apostrophe, not '",
                "quote": f"typographic {name} (U+{ord(ch):04X})",
                "homoglyph": f"{name} (U+{ord(ch):04X}) from another alphabet",
            }[kind]

            rep.say(row, level, kind, f"{said}, in “{_around(text, i)}”",
                    chip.start, ci)
            chip.mark(i, i + 1, kind, level, said)

        for m in ELLIPSIS.finditer(text):
            rep.say(row, WARN, "ellipsis",
                    f"ellipsis in “{_around(text, m.start())}”", chip.start, ci)
            chip.mark(m.start(), m.end(), "ellipsis", WARN, "an ellipsis")

        for m in DASH_COMMA.finditer(text):
            rep.say(row, ERROR, "dash-comma",
                    f"comma after a dash in “{_around(text, m.start())}”", chip.start, ci)
            chip.mark(m.start(), m.end(), "dash-comma", ERROR,
                      "a comma after an em dash")

        for i, ch in enumerate(text):
            if ch not in "/\\":
                continue

            rep.say(row, WARN, "slash",
                    f"{'backslash' if ch == chr(92) else 'slash'} in "
                    f"“{_around(text, i)}”",
                    chip.start, ci)
            chip.mark(i, i + 1, "slash", WARN,
                      f"a {'backslash' if ch == chr(92) else 'slash'}")

        if text and text != unicodedata.normalize("NFC", text):
            rep.say(row, WARN, "nfc",
                    f"“{_said(text)}” uses combining marks (not NFC)", chip.start, ci)
            chip.flag("nfc", WARN)

        if text.strip() and not chip.glue and text != text.rstrip():
            rep.say(row, NOTE, "double-space",
                    f"“{_said(text)}” ends in a space: double gap",
                    chip.start, ci)
            chip.flag("double-space", NOTE)


ELLIPSIS = re.compile(r"\.{2,}|\u2026+")
DASH_COMMA = re.compile("\u2014,")

BRACKETS = {"(": ")", "[": "]", "{": "}", "\u201c": "\u201d"}
QUOTE = '"'


def _check_pairs(rep: Report, rows: list[Row]) -> None:
    """Brackets and quotation marks counted over the whole document (lead lines
    in order, ad-libs alone); only one still open at the end is reported."""

    def walk(rows_here: list[Row], shut: bool) -> None:
        stack: list = []
        quote = None

        for row in rows_here:
            for ch in row.text():
                if ch in BRACKETS:
                    stack.append((ch, row))
                elif ch in BRACKETS.values():
                    if stack and BRACKETS[stack[-1][0]] == ch:
                        stack.pop()
                    else:
                        rep.say(row, NOTE, "brackets",
                                f"a closing {ch} with nothing open before it")
                elif ch == QUOTE:
                    quote = None if quote else row

        if not shut:
            return

        for ch, row in stack:
            rep.say(row, NOTE, "brackets",
                    f"{ch} is opened here and never closed")

        if quote is not None:
            rep.say(quote, NOTE, "brackets",
                    'a " is opened here and never closed')

    walk([r for r in rows if r.kind == "lead"], True)
    for row in rows:
        if row.kind != "lead":
            walk([row], True)


def _check_line_text(rep: Report, row: Row, item: dict) -> None:
    """The line's own Text against what its syllables actually spell."""
    said = row.text()
    own = item.get("Text") if isinstance(item, dict) else None

    if isinstance(own, str) and own.strip() and row.chips and len(row.chips) > 1:
        a = re.sub(r"\s+", " ", SL.unzwsp(own, True)).strip()
        b = re.sub(r"\s+", " ", said).strip()

        if a != b:
            rep.say(row, WARN, "text-mismatch",
                    f"line text “{a}” ≠ syllables “{b}”")
