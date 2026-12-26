"""One line's words laid on another's syllables, letter by letter."""

from __future__ import annotations

import functools
import re

import lyric_doc as SL

from .judging import _items, _key
from .ttml import OPENS


def _slide(node, by):
    """Every stamp in a group, moved by the same amount."""
    node = dict(node)

    for attr in ("StartTime", "EndTime"):
        if isinstance(node.get(attr), (int, float)):
            node[attr] = node[attr] + by

    if isinstance(node.get("Syllables"), list):
        node["Syllables"] = [_slide(y, by) for y in node["Syllables"]
                             if isinstance(y, dict)]

    return node


RELAY_LIKE = 0.75
RECUT_LIKE = 0.65


@functools.lru_cache(maxsize=1024)
def _letter_ops(theirs: str, ours: str, floor: float):
    """The opcodes aligning `theirs` with `ours`, or None if not alike enough
    (cheap bounds first); per pair."""
    from difflib import SequenceMatcher

    sm = SequenceMatcher(None, theirs, ours, autojunk=False)

    if sm.real_quick_ratio() < floor or sm.quick_ratio() < floor:
        return None

    if sm.ratio() < floor:
        return None

    return tuple(sm.get_opcodes())


def _recut(theirs: str, ours: str, bounds: list[int], breaks: set[int],
           floor: float = RELAY_LIKE) -> list[int] | None:
    """Cut positions in the donor's letters moved onto ours; `breaks` decides
    which side of an inserted run a cut goes."""
    ops = _letter_ops(theirs, ours, floor)

    if ops is None:
        return None

    at = [0] * (len(theirs) + 1)
    lo, hi = list(at), list(at)
    loose = None

    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            for k in range(i2 - i1):
                at[i1 + k] = lo[i1 + k] = hi[i1 + k] = j1 + k

            if loose:
                lo[i1] = loose
        elif i2 > i1:
            for k in range(i2 - i1):
                at[i1 + k] = j1 + round(k * (j2 - j1) / (i2 - i1))
                lo[i1 + k], hi[i1 + k] = j1, j2

        loose = None if tag == "equal" else j1

    at[-1] = lo[-1] = hi[-1] = len(ours)

    if loose is not None:
        lo[-1] = loose

    out = []

    for b in bounds:
        free = [p for p in range(lo[b], hi[b] + 1) if p in breaks]

        out.append(min(free, key=lambda p: (abs(p - at[b]), -p)) if free else at[b])

    return out


CONTRACTED = "'\u2019"


def _unsplit(syls: list[dict]) -> list[dict]:
    """Pieces of one word cut at an apostrophe put back together, where the
    word runs on."""
    out: list[dict] = []

    for y in syls:
        was = out[-1] if out else None

        if (was and was.get("IsPartOfWord")
                and str(was.get("Text") or "").rstrip()[-1:] in CONTRACTED):
            out[-1] = {**was,
                       "Text": str(was.get("Text") or "") + str(y.get("Text") or ""),
                       "EndTime": max(float(was["EndTime"]), float(y["EndTime"])),
                       "IsPartOfWord": bool(y.get("IsPartOfWord"))}

            continue

        out.append(dict(y))

    return out


TAIL_ASIDE = re.compile(r"\s*[(（\[【][^)）\]】]{1,60}[)）\]】]\s*$")


def _relay(text: str, syls: list[dict],
           floor: float = RELAY_LIKE) -> list[dict] | None:
    """_cut_along, or failing that the line without a trailing bracket the
    donor does not sing, the bracket riding on the last word as a guess.
    See lyric_sources.md, 2026-10-24 (LUV U NEED U's "Okay (oh-ooh)")."""
    got = _cut_along(text, syls, floor)
    tail = None if got is not None else TAIL_ASIDE.search(text or "")

    if tail is None or not _key(text[:tail.start()]):
        return got

    got = _cut_along(text[:tail.start()], syls, floor)

    if not got:
        return None

    got[-1] = {**got[-1], "Text": got[-1]["Text"] + text[tail.start():].rstrip()}

    return _unlump(got)


def _cut_along(text: str, syls: list[dict],
               floor: float = RELAY_LIKE) -> list[dict] | None:
    """Re-cut `text` along `syls`' boundaries by letter alignment, keeping our
    characters; `floor` is how alike they must be (see RECUT_LIKE)."""
    idx = [i for i, c in enumerate(text or "") if c.isalnum()]
    spans = [(s, _key(s.get("Text") or "")) for s in syls or []]
    spans = [(s, k) for s, k in spans if k]
    ours = _key(text)

    if not spans or not idx or len(ours) != len(idx):
        return None

    theirs, bounds, n = "", [], 0

    for _, k in spans:
        theirs, n = theirs + k, n + len(k)

        bounds.append(n)

    if theirs == ours:
        cuts = bounds
    else:
        breaks = {0, len(ours)} | {p for p in range(1, len(ours))
                                   if idx[p] - idx[p - 1] > 1}
        cuts = _recut(theirs, ours, bounds, breaks, floor)

    if cuts is None:
        return None

    out, cut, held = [], 0, None

    for (s, _k), at in zip(spans, cuts):
        st, en = s.get("StartTime"), s.get("EndTime")

        if not isinstance(st, (int, float)) or not isinstance(en, (int, float)):
            return None

        stop = idx[at] if at < len(idx) else len(text)

        if 0 < at < len(idx):
            lo, j = idx[at - 1] + 1, stop

            while j > lo and (text[j - 1].isspace()
                              or text[j - 1] in OPENS and text[j - 2].isspace()):
                j -= 1

            while j < stop and text[j].isspace():
                j += 1

            stop = j

        piece = text[cut:stop]

        if not _key(piece):
            if out:
                out[-1]["EndTime"] = max(out[-1]["EndTime"], float(en))
            else:
                held = float(st) if held is None else min(held, float(st))

            continue

        body = piece.rstrip()

        out.append({"Text": body,
                    "StartTime": float(st) if held is None else held,
                    "EndTime": float(en), "IsPartOfWord": piece == body})

        held, cut = None, stop

    if not out:
        return None

    if cut < len(text):
        out[-1]["Text"] += text[cut:].rstrip()

    out[-1]["IsPartOfWord"] = False

    return _unlump(_unsplit(out))


def unlump(doc):
    """Every group in a document with no syllable holding two words (see
    _unlump)."""
    body = SL.payload(doc or {})
    items = _items(body)

    if not items:
        return doc

    out, touched = [], False

    for it in items:
        got = dict(it)

        for key in ("Lead",):
            g = got.get(key)

            if isinstance(g, dict) and g.get("Syllables"):
                fresh = _unlump(g["Syllables"])

                if len(fresh) != len(g["Syllables"]):
                    touched = True
                    got[key] = {**g, "Syllables": fresh}

        bg = got.get("Background")

        if isinstance(bg, list) and bg:
            rows = []

            for g in bg:
                if isinstance(g, dict) and g.get("Syllables"):
                    fresh = _unlump(g["Syllables"])

                    if len(fresh) != len(g["Syllables"]):
                        touched = True
                        g = {**g, "Syllables": fresh}

                rows.append(g)

            got["Background"] = rows

        out.append(got)

    if not touched:
        return doc

    made = {k: v for k, v in body.items() if k not in ("Content", "Lines")}
    made["Content"] = out

    return made


def _unlump(syls: list[dict]) -> list[dict]:
    """One timing covering several words shared out among them by character
    count, within the group's span."""
    out = []

    for y in syls:
        text = y.get("Text") or ""
        parts = re.findall(r"[^\s\u200b]+[\s\u200b]*", text)
        s, e = y.get("StartTime"), y.get("EndTime")

        if len(parts) < 2 or not isinstance(s, (int, float)) or not isinstance(e, (int, float)):
            out.append(y)
            continue

        joined: list[str] = []
        opened = ""

        for piece in parts:
            if not any(c.isalnum() for c in piece) and set(piece.strip()) <= set(OPENS):
                opened += piece
            elif opened or not joined or any(c.isalnum() for c in piece):
                joined.append(opened + piece)

                opened = ""
            else:
                joined[-1] += piece

        if opened:
            if joined:
                joined[-1] += opened
            else:
                joined.append(opened)

        parts = joined

        if len(parts) < 2:
            out.append(y)
            continue

        span = max(0.0, float(e) - float(s))
        total = sum(len(p.strip()) for p in parts) or 1
        at = float(s)
        # The lump's reading is cut where its words are, when it has as many
        # words as they do. Otherwise there is no telling which letters are
        # whose, and copying the whole reading onto every word drew Spicy's
        # "esu" for 「エエ ス」 twice -- under エエ, and again under ス -- so
        # each word goes without and is read from its own text instead.
        said = str(y.get("TransliteratedText") or "").split()

        for k, piece in enumerate(parts):
            body = piece.rstrip()
            last = k == len(parts) - 1
            end = float(e) if last else at + span * len(body) / total
            made = {**y, "Text": body if last else piece,
                    "StartTime": at, "EndTime": max(end, at),
                    "IsPartOfWord": bool(y.get("IsPartOfWord")) if last
                    else piece == body}

            if "TransliteratedText" in y:
                if len(said) == len(parts):
                    made["TransliteratedText"] = said[k]
                else:
                    made.pop("TransliteratedText")

            if k:
                made["Guess"] = True

            out.append(made)

            at = end

    return out
