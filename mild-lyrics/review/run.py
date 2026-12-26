"""Reading a timed lyric back for the things that are wrong with it.
Run: python3 mild-lyrics/review *.ttml"""

from __future__ import annotations

import functools
import pathlib

import lyric_doc as SL
from .characters import _check_line_text, _check_pairs, _check_text
from .report import _chips_of, Chip, ERROR, group_of, LEVELS, LISTED, Report, Row
from .splits import (
    _check_between, _check_hyphen_side, _check_hyphens, _check_splits, _cutter, _kept_here,
    _lang_of, _list_seams, _rule_for,
)
from .store import _flags_on, ignored, marks
from .timing import _check_times
from .wording import _check_case, _check_credits, _check_document, _check_i, _check_parens


def review(doc, *, whose: str = "", length: float = 0.0, rule: str = "auto",
           lang: str = "", title: str = "", artist: str = "",
           song: str = "") -> Report:
    """Read a document and say everything that looks wrong with it. `title` and
    `artist` are the player's, falling back to what the document carries."""
    doc = SL.payload(doc or {})
    items = [x for x in (doc.get("Content") or []) if isinstance(x, dict)]
    lang = _lang_of(doc, lang)
    rule, cut, other, second = _cutter(_rule_for(rule, lang), lang)

    if cut is not None:                 # a song says its words more than once, and each is asked for twice
        cut = functools.lru_cache(maxsize=4096)(cut)
        second = functools.lru_cache(maxsize=4096)(second) if second is not None else None

    rep = Report(rule, lang, whose)
    rep.second = other

    for n, item in enumerate(items, 1):
        lead = item.get("Lead") if isinstance(item.get("Lead"), dict) else None
        groups = [("lead", lead if lead is not None else item)]
        bg = item.get("Background")

        for g in (bg if isinstance(bg, list) else [bg] if isinstance(bg, dict) else []):
            if isinstance(g, dict):
                groups.append(("bg", g))

        for kind, group in groups:
            row = Row(n, kind, n)
            src = group if isinstance(group, dict) else {}
            start, end = src.get("StartTime"), src.get("EndTime")

            if not isinstance(start, (int, float)) and kind == "lead":
                start = item.get("StartTime")

            if not isinstance(end, (int, float)) and kind == "lead":
                end = item.get("EndTime")

            row.start = float(start) if isinstance(start, (int, float)) else None
            row.end = float(end) if isinstance(end, (int, float)) else None
            row.opposite = bool(item.get("OppositeAligned"))
            row.chips = _chips_of(src)

            if not row.chips:
                text = src.get("Text") if src is not item else item.get("Text")

                if isinstance(text, str) and text.strip():
                    row.chips = [Chip(text, row.start, row.end, False)]

            row.place = len(rep.rows)

            rep.rows.append(row)
            _check_text(rep, row)
            _check_hyphens(rep, row)
            _check_hyphen_side(rep, row)
            _check_times(rep, row)
            if cut is not None:
                _check_splits(rep, row, cut, second, (rule, other))

            _check_line_text(rep, row, item if kind == "lead" else src)

    _check_between(rep, rep.rows)
    _check_pairs(rep, rep.rows)
    _check_parens(rep, rep.rows)
    _check_case(rep, rep.rows)
    _check_i(rep, rep.rows)
    _check_document(rep, rep.rows, length)
    _check_credits(rep, doc, rep.rows, title, artist)
    if cut is not None:
        _list_seams(rep, cut, second, (rule, other))

    held = marks()

    _flags_on(rep, held, song)

    crossed = {f["row"] for f in rep.findings if f["kind"] == "line-overlap"}
    typed = {f["row"] for f in rep.findings if f["kind"] == "parens"}
    rep.findings = [
        f for f in rep.findings
        if not (f["kind"] == "line-end-short" and f["row"] in crossed)
        and not (f["kind"] == "brackets" and f["row"] in typed)]
    rep.kept = _kept_here(rep) if cut is not None else []
    rep.song = song

    for f in rep.findings:
        f["ignored"] = ignored(held, song, f, rep.rows)

    rep.counts = {lv: sum(1 for f in rep.findings if f["level"] == lv
                          and not f["ignored"]
                          and group_of(f["kind"]) not in LISTED)
                  for lv in LEVELS}

    rep.findings.sort(key=lambda f: (f["row"] if f["row"] is not None else 1 << 30,
                                     LEVELS.index(f["level"])))
    for row in rep.rows:
        row.found = []

    for k, f in enumerate(rep.findings):
        if f["row"] is not None:
            rep.rows[f["row"]].found.append(k)

    return rep


def main(argv: list[str]) -> int:
    import lyric_sources as LS

    if not argv:
        print(__doc__.strip().splitlines()[0])
        print("\n    python3 mild-lyrics/review <file.ttml> [...]")
        return 2

    worst = 0

    for name in argv:
        path = pathlib.Path(name)

        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            body = LS.parse_lrc(text) if path.suffix.lower() in (".lrc", ".elrc") \
                else LS.parse_ttml(text)
        except Exception as exc:                         # noqa: BLE001
            print(f"{path.name}: could not read it — {exc}")

            worst = max(worst, 1)

            continue

        rep = review(body, whose=path.name)

        print(rep.as_text())
        print()

        worst = max(worst, 1 if rep.counts[ERROR] else 0)

    return worst
