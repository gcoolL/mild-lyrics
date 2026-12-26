"""Checks on the times: overlaps, gaps and lines out of order."""

from __future__ import annotations

from .report import _fmt, _ms, _said, CLIP_SLIP, EPS, ERROR, NOTE, Report, Row, WARN


def _check_times(rep: Report, row: Row) -> None:
    """The arithmetic of one row: order, length, and things running together."""
    chips = row.chips
    timed = [c for c in chips if c.start is not None and c.end is not None]

    for ci, c in enumerate(chips):
        if c.start is None or c.end is None:
            if timed:
                rep.say(row, ERROR, "untimed",
                        f"“{_said(c.text)}” is untimed", row.start, ci)
                c.flag("untimed", ERROR)

            continue

        if c.end < c.start - EPS:
            rep.say(row, ERROR, "backwards",
                    f"“{_said(c.text)}” ends {_ms(c.start - c.end)} before "
                    f"it starts ({_fmt(c.start)} → {_fmt(c.end)})", c.start, ci)
            c.flag("backwards", ERROR)
        elif abs(c.end - c.start) <= EPS:
            rep.say(row, WARN, "zero-length",
                    f"“{_said(c.text)}” has no length ({_fmt(c.start)})", c.start, ci)
            c.flag("zero-length", WARN)
        elif c.end - c.start < 0.04:
            rep.say(row, NOTE, "very-short",
                    f"“{_said(c.text)}” lasts {_ms(c.end - c.start)}: too short", c.start, ci)
            c.flag("very-short", NOTE)
        elif c.end - c.start > 10.0:
            rep.say(row, NOTE, "very-long",
                    f"“{_said(c.text)}” lasts {c.end - c.start:.1f}s",
                    c.start, ci)
            c.flag("very-long", NOTE)

        if c.start < -EPS:
            rep.say(row, ERROR, "negative",
                    f"“{_said(c.text)}” starts before 0:00 ({_fmt(c.start)})", c.start, ci)
            c.flag("negative", ERROR)

    weight = ERROR if row.kind == "lead" else WARN
    voices = "" if row.kind == "lead" else " (two voices?)"

    for i in range(len(chips) - 1):
        a, b = chips[i], chips[i + 1]

        if a.end is None or b.start is None:
            continue

        if a.start is not None and b.start < a.start - EPS:
            rep.say(row, weight, "out-of-order",
                    f"“{_said(b.text)}” starts before "
                    f"“{_said(a.text)}” ({_fmt(b.start)} vs "
                    f"{_fmt(a.start)}){voices}", b.start, i + 1)
            b.flag("out-of-order", weight)
            continue

        over = a.end - b.start

        if over > EPS:
            same = a.glue
            heavy = weight if over <= CLIP_SLIP else WARN
            held = "" if over <= CLIP_SLIP else " (held note?)"

            rep.say(row, heavy, "syl-overlap" if same else "word-overlap",
                    (f"“{_said(a.text)}” and “{_said(b.text)}” "
                     f"run through each other by {_ms(over)}" if same else
                     f"“{_said(a.text)}” runs {_ms(over)} into "
                     f"“{_said(b.text)}”") + f", at {_fmt(b.start)}"
                    + (voices or held), b.start, i + 1)
            a.flag("syl-overlap" if same else "word-overlap", heavy)
            b.flag("syl-overlap" if same else "word-overlap", heavy)
        elif a.glue and -over > 0.12:
            rep.say(row, NOTE, "hole",
                    f"{_ms(-over)} gap inside “{_said(a.text)}"
                    f"{_said(b.text)}”", a.end, i)
            a.flag("hole", NOTE)

    if row.start is not None and timed:
        first = min(c.start for c in timed)
        last = max(c.end for c in timed)

        if first < row.start - EPS:
            rep.say(row, WARN, "outside",
                    f"first word starts {_ms(row.start - first)} before the line")

        if row.end is not None and last > row.end + EPS:
            rep.say(row, NOTE, "line-end-short",
                    f"last word ends {_ms(last - row.end)} after the line "
                    f"({_fmt(last)} vs {_fmt(row.end)})")
