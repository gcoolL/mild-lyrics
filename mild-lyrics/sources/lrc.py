"""LRC, and the word-stamped formats grown from it (NetEase's YRC, Kugou's KRC, QQ's QRC),
read into timed lines."""

from __future__ import annotations

import html
import re

import lyric_doc as SL

from .furniture import NE_WROTE
from .ttml import BG_PAIRS

LRC_TAG = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")


def parse_lrc(text: str, plain: str = "") -> dict | None:
    """LRC -> a Line-timed document, or a Static one from the plain text."""
    rows: list[tuple[float, str]] = []

    for raw in (text or "").splitlines():
        stamps = list(LRC_TAG.finditer(raw))

        if not stamps:
            continue

        body = raw[stamps[-1].end():].strip()

        for m in stamps:
            rows.append((int(m.group(1)) * 60 + float(m.group(2).replace(":", ".")), body))

    rows.sort(key=lambda r: r[0])

    if len({t for t, _ in rows}) < 2:
        plain = plain or "\n".join(b for _, b in rows)
        rows = []

    if rows:
        items = []

        for i, (t, body) in enumerate(rows):
            if not body:
                continue

            nxt = next((at for at, _ in rows[i + 1:] if at > t), None)    # the same stamp: sung together
            end = min(nxt, t + 10.0) if nxt is not None else t + 6.0

            items.append({"Text": body, "StartTime": t, "EndTime": end})

        if items:
            return {"Type": "Line", "Content": items,
                    "HasTransliterations": any(SL.SCRIPTED.search(i["Text"]) for i in items)}

    lines = [l.strip() for l in (plain or "").splitlines() if l.strip()]

    if not lines:
        return None

    return {"Type": "Static", "Lines": [{"Text": l} for l in lines],
            "HasTransliterations": any(SL.SCRIPTED.search(l) for l in lines)}


# Word-stamped lines: `[start,length]`, then a stamp per word.
STAMP_LINE = re.compile(r"^\[(\d+),(\d+)\]")
YRC_STAMP = re.compile(r"\((\d+),(\d+),\d+\)")    # NetEase: (start,length,0)word
KRC_STAMP = re.compile(r"<(\d+),(\d+),\d+>")      # Kugou: <offset,length,0>word
QRC_STAMP = re.compile(r"\((\d+),(\d+)\)")        # QQ: word(start,length)


def _words_between(raw: str, start: int, stamps, before: bool):
    """(word, stamp) for a line's stamps: each word after its stamp (KRC, YRC)
    or before it (QRC, LYS). Read between the stamps rather than matched as
    tokens, so a word may hold a bracket -- KiiiKiii's "Phone (" did."""
    out = []
    stamps = list(stamps)

    for k, m in enumerate(stamps):
        if before:
            lo = stamps[k - 1].end() if k else start
            word = raw[lo:m.start()]
        else:
            hi = stamps[k + 1].start() if k + 1 < len(stamps) else len(raw)
            word = raw[m.end():hi]

        out.append((word, m))

    return out


def _stamped_rows(text: str, stamp, before: bool = False, relative: bool = False,
                  unescape: bool = False):
    """(line start, line end, [(word, start, end)]) per word-stamped line, in
    seconds from the song; `relative` stamps count from the line (KRC)."""
    for raw in (text or "").splitlines():
        raw = raw.lstrip("﻿")
        m = STAMP_LINE.match(raw)

        if not m:
            continue

        at = int(m.group(1)) / 1000.0
        base = at if relative else 0.0
        words = []

        for word, s in _words_between(raw, m.end(), stamp.finditer(raw, m.end()), before):
            s_at = base + int(s.group(1)) / 1000.0

            words.append((html.unescape(word) if unescape else word,
                          s_at, s_at + int(s.group(2)) / 1000.0))

        if words:
            yield at, at + int(m.group(2)) / 1000.0, words


def _stamped_items(rows, credit) -> tuple[list[dict], list[str]]:
    """Timed items from _stamped_rows, and whoever the credit lines named.
    `credit(body)` says a line is a credit rather than a lyric."""
    items, wrote = [], []

    for start, end, words in rows:
        body = "".join(w for w, _s, _e in words).strip()

        if not body or credit(body):
            said = NE_WROTE.match(body) if body else None

            for name in (re.split(r"\s*[/、,，&]\s*", said.group(2)) if said else []):
                name = name.strip()

                if name and name not in wrote:
                    wrote.append(name)

            continue

        syls = []

        for word, s, e in words:
            got = word.rstrip()

            if not got:
                if syls:
                    syls[-1]["IsPartOfWord"] = False

                continue

            syls.append({"Text": got, "StartTime": s, "EndTime": e,
                         "IsPartOfWord": word == got})

        if not syls:
            continue

        lead, bg = _ne_bg(syls)

        if not lead:
            lead, bg = syls, []

        lead[-1] = {**lead[-1], "IsPartOfWord": False}
        last = max([end, lead[-1]["EndTime"]] + [g["EndTime"] for g in bg])
        item = {"Text": SL.syllables_text(lead), "StartTime": start, "EndTime": last,
                "Lead": {"StartTime": start, "EndTime": end, "Syllables": lead}}

        if bg:
            item["Background"] = bg

        items.append(item)

    return items, wrote


def _ne_lead_cap(text: str) -> str:
    """Capitalise the first letter, leaving any punctuation before it alone."""
    for i, c in enumerate(text or ""):
        if c.isalpha():
            return text[:i] + c.upper() + text[i + 1:]

    return text


def _cut(y: dict, at: int):
    """One syllable split in two at a character, its time shared by length."""
    text = y.get("Text") or ""

    if at <= 0:
        return None, y

    if at >= len(text):
        return y, None

    s = float(y.get("StartTime") or 0.0)
    e = float(y.get("EndTime") or s)
    mid = s + (e - s) * (at / len(text))

    return ({**y, "Text": text[:at], "EndTime": mid, "IsPartOfWord": False},
            {**y, "Text": text[at:], "StartTime": mid})


def _despace(rows: list[dict]) -> list[dict]:
    """Close the gap a lifted bracket leaves behind.

    "Do (hey) anybody" is cut into "Do " and " anybody" with the ad-lib taken
    out from between them, and the two spaces that were on either side of it
    are now next to each other.
    """
    out = []

    for y in rows:
        text = y.get("Text") or ""

        if out and text[:1].isspace() and (out[-1].get("Text") or "")[-1:].isspace():
            text = text.lstrip()

            if not text:
                continue

            y = {**y, "Text": text}

        out.append(y)

    return out


def _ne_bg(syls: list[dict], cap: bool = True):
    """A line's syllables split into the lead and its bracketed backing vocals
    (NetEase, Kugou), brackets found inside syllables; unclosed ones go
    back."""
    lead, groups, cur, want, opened = [], [], None, None, ""
    rest = list(syls)

    while rest:
        y = rest.pop(0)
        text = y.get("Text") or ""

        if cur is None:
            at = next((i for i, c in enumerate(text) if c in BG_PAIRS), -1)

            if at < 0:
                lead.append(y)
                continue

            before, after = _cut(y, at)

            if before is not None and (before.get("Text") or "").strip():
                lead.append(before)

            opened = (after.get("Text") or "")[0]
            want, cur = BG_PAIRS[opened], []
            after = _cut(after, 1)[1]

            if after is not None:
                rest.insert(0, after)

            continue

        at = text.find(want)

        if at < 0:
            if text:
                cur.append(y)

            continue

        before, after = _cut(y, at)

        if before is not None and (before.get("Text") or "").strip():
            cur.append(before)

        if cur:
            groups.append(cur)

        cur, want = None, None
        after = _cut(after, 1)[1] if after is not None else None

        if after is not None:
            rest.insert(0, after)

    if cur:
        cur[0] = {**cur[0], "Text": opened + (cur[0].get("Text") or "")}

        lead.extend(cur)

    lead = _despace(lead)
    out = []

    for cur in groups:
        cur = _despace(cur)
        cur = [y for y in cur if (y.get("Text") or "").strip()]

        if not cur:
            continue

        if cap:
            # NetEase's own lowercase; a file from disk keeps what it says
            # (lyric_formats passes cap=False).
            cur[0] = {**cur[0], "Text": _ne_lead_cap(cur[0].get("Text") or "")}

        cur[-1] = {**cur[-1], "IsPartOfWord": False}

        out.append({"Syllables": cur, "StartTime": cur[0]["StartTime"],
                    "EndTime": max(y["EndTime"] for y in cur)})

    return lead, out
