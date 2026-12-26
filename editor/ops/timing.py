"""Times set, shifted, stretched and cleared."""

from __future__ import annotations

from ..model import Doc
from .syllables import _at


# -------------------------------------------------------------------- timing
def set_time(doc: Doc, idx: int, voice: int, syl: int,
             start: float | None = None, end: float | None = None) -> str | None:
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls):
        return None

    s = g.syls[syl]

    if start is not None:
        s.start = max(0.0, float(start))

        if s.end is None or s.end < s.start:
            s.end = s.start

    if end is not None:
        s.end = max(float(end), s.start if s.start is not None else 0.0)

    return "timed"


def sweep(doc: Doc, idx: int, voice: int, frm: int, to: int,
          t_from: float, t_to: float) -> str | None:
    """Stamp the syllables crossed between two moments of one drag, shared out
    evenly; `to` is left open. Backwards is `untime`."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= frm < len(g.syls) or not 0 <= to < len(g.syls):
        return None

    if to <= frm:
        return None

    n = to - frm
    span = max(0.0, float(t_to) - float(t_from))

    for j in range(1, n + 1):
        at = float(t_from) + span * j / n

        set_time(doc, idx, voice, frm + j - 1, None, at)
        set_time(doc, idx, voice, frm + j, at, at)

    return "timed"


def untime(doc: Doc, idx: int, voice: int, syls) -> str | None:
    """Forget the times of the named syllables only, for a drag wound back over
    its own tracks."""
    g = _at(doc, idx, voice)

    if not g:
        return None

    hit = 0

    for k in syls:
        if 0 <= k < len(g.syls):
            g.syls[k].start = g.syls[k].end = None

            hit += 1

    return "cleared" if hit else None


def _voices(doc: Doc, rows):
    """(line, the voices meant, whether its own times are too) for each row: a
    line number is all of it, (line, voice) that voice, the line's own times
    going with its lead."""
    for row in rows:
        i, voice = row if isinstance(row, tuple) else (row, None)

        if 0 <= i < len(doc.lines):
            ln = doc.lines[i]
            groups = ln.groups()

            yield (ln, groups if voice is None else groups[voice:voice + 1],
                   voice in (None, 0))


def _move(doc: Doc, rows, to) -> int:
    """Every time t in these rows made to(t); how many syllables had one."""
    hit = 0

    for ln, groups, whole in _voices(doc, rows):
        for g in groups:
            for s in g.syls:
                if s.timed:
                    s.start = to(s.start)

                    if s.end is not None:
                        s.end = to(s.end)

                    hit += 1

        if whole:
            if ln.start is not None:
                ln.start = to(ln.start)

            if ln.end is not None:
                ln.end = to(ln.end)

    return hit


def shift(doc: Doc, indices, delta: float) -> str | None:
    """Move lines in time, syllables and all: line numbers, or (line, voice)
    pairs, so a late ad-lib is nudged without the words it answers."""
    hit = _move(doc, indices, lambda t: max(0.0, t + delta))

    return (f"{delta:+.2f}s" if round(delta, 2) == round(delta, 3)
            else f"{delta:+.3f}s") if hit else None


def warp(doc: Doc, indices, scale: float, at: float) -> str | None:
    """Put lines on a copy of the song played at another speed: every time t
    becomes t * scale + at (shift's rows, line and voice alike)."""
    hit = _move(doc, indices, lambda t: max(0.0, t * scale + at))

    return f"warped ×{scale:.5f}, {at:+.3f}s" if hit else None


def spread(doc: Doc, idx: int, voice: int = 0) -> str | None:
    """Share a line's span out evenly over its syllables."""
    g = _at(doc, idx, voice)
    ln = doc.lines[idx] if 0 <= idx < len(doc.lines) else None

    if not g or not g.syls or ln is None:
        return None

    a, b = g.span()

    if a is None:
        a, b = ln.start, ln.end

    if a is None or b is None or b <= a:
        return None

    n = len(g.syls)
    weights = [max(len(s.text), 1) for s in g.syls]
    total = sum(weights)
    at = a

    for s, w in zip(g.syls, weights):
        s.start = at

        at += (b - a) * w / total

        s.end = at

    g.syls[-1].end = b

    return f"spread {n} syllables"


def clear_times(doc: Doc, indices) -> str | None:
    """Forget times. Line numbers clear the whole line; (line, voice) pairs
    clear that voice only."""
    hit = 0

    for ln, groups, whole in _voices(doc, indices):
        for g in groups:
            for s in g.syls:
                s.start = s.end = None

                hit += 1

        if whole:
            ln.start = ln.end = None

    return f"cleared {hit} syllable(s)" if hit else None


def snap_line_ends(doc: Doc) -> str | None:
    """End every lead line before the next lead starts, moving only ends that
    were too late; ad-libs are left where they ring."""
    hit = 0

    for i, ln in enumerate(doc.lines[:-1]):
        a, b = ln.lead.span()
        nxt = doc.lines[i + 1].lead.span()[0]

        if nxt is None:
            nxt = doc.lines[i + 1].start

        if a is None or b is None or nxt is None or nxt <= a or b <= nxt:
            continue

        for s in ln.lead.syls:
            if s.end is not None and s.end > nxt:
                s.end = max(s.start or nxt, nxt)

                hit += 1

        if ln.end is not None and ln.end > nxt:
            ln.end = nxt

    return f"pulled {hit} ending(s) back" if hit else None
