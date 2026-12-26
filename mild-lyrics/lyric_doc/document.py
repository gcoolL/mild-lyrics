"""The document itself: its lines, their text and starts, and the zero-width spaces taken out."""

from __future__ import annotations

import re

from .scripts import CJK


def payload(body):
    """The lyrics document itself, unwrapping the old Spicetify cache envelope."""
    if isinstance(body, dict) and isinstance(body.get("Content"), dict):
        return body["Content"]

    return body if isinstance(body, dict) else {}


ZWSP = "\u200b"

_BETWEEN = re.compile(r"(?<=[^\s" + ZWSP + r"])" + ZWSP + r"(?=[^\s" + ZWSP + r"])")


def unzwsp(text, spaced: bool = False) -> str:
    """`text` without zero-width spaces; `spaced` turns one between letters
    into a space (a whole line), never between CJK characters."""
    got = str(text or "")

    if ZWSP not in got:
        return got

    if not spaced:
        return got.replace(ZWSP, "")

    def gap(m):
        return "" if (CJK.match(got[m.start() - 1])
                      and CJK.match(got[m.end()])) else " "

    return _BETWEEN.sub(gap, got).replace(ZWSP, "")


def _trim(text) -> str:
    """A syllable's text, without the whitespace or the invisible characters."""
    got = unzwsp(text)

    return got.strip() or got


def unzwsp_body(body):
    """A whole document with every zero-width space removed (never widened),
    every string in it; the same object back when there was nothing to take
    out."""
    if isinstance(body, str):
        return body.replace(ZWSP, "") if ZWSP in body else body

    if isinstance(body, dict):
        out, hit = {}, False

        for k, v in body.items():
            got = unzwsp_body(v)
            hit = hit or got is not v
            out[k] = got

        return out if hit else body

    if isinstance(body, list):
        rows = [unzwsp_body(v) for v in body]

        return rows if any(a is not b for a, b in zip(rows, body)) else body

    return body


SEPS = " \t\r\n\f\v" + ZWSP


def word_ends(text, nxt) -> bool:
    """Whether the word ends after `text`, from a separator in the text on
    either side of the join, whatever IsPartOfWord says."""
    text, nxt = str(text or ""), str(nxt or "")

    if not text.strip(SEPS) or not nxt.strip(SEPS):
        return False

    return text != text.rstrip(SEPS) or nxt != nxt.lstrip(SEPS)


def syllables_text(syls) -> str:
    """The words a run of syllables spells, spaced from IsPartOfWord, each
    syllable's edges trimmed."""
    out = ""

    for s in syls or []:
        if not isinstance(s, dict):
            continue

        text = str(s.get("Text", ""))

        out += text if s.get("IsPartOfWord") else _trim(text) + " "

    return out.strip()


def line_text(item, background: bool = False) -> str:
    """The words a line spells, from its own Text (minus invisible characters)
    or from its syllables."""
    if not isinstance(item, dict):
        return unzwsp(item, True).strip()

    text = item.get("Text")

    if isinstance(text, str):
        text = unzwsp(text, True).strip()
    else:
        lead = item.get("Lead")
        text = syllables_text(lead.get("Syllables") if isinstance(lead, dict) else None)

    if background:
        bg = item.get("Background")
        parts = []

        for b in bg if isinstance(bg, list) else ([bg] if isinstance(bg, dict) else []):
            t = (unzwsp(b["Text"], True).strip() if isinstance(b.get("Text"), str)
                 else syllables_text(b.get("Syllables")))

            if t:
                parts.append(t)

        if parts:
            text = (text + " " + " ".join(f"({p})" for p in parts)).strip()

    return text


def line_start(item) -> float | None:
    """Start time in seconds, or None for unsynced lines."""
    for src in (item, item.get("Lead") if isinstance(item, dict) else None):
        if isinstance(src, dict) and isinstance(src.get("StartTime"), (int, float)):
            return float(src["StartTime"])

    return None
