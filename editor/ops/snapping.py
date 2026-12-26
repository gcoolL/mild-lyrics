"""Times laid on the attacks heard in the vocal, tapped or worked out."""

from __future__ import annotations

import bisect
import collections
import math
import statistics

from ..model import Doc, Group
from .syllables import _at

# ------------------------------------------------------- snapping to a vocal
RADIUS = 0.18
MAX_GAP = 0.35


def _nearest(marks: list[float], t: float, floor: float | None = None):
    """The mark closest to `t`, searching from `floor` on."""
    lo = 0 if floor is None else bisect.bisect_left(marks, floor)

    if lo >= len(marks):
        return None

    k = bisect.bisect_left(marks, t, lo)
    best = None

    for c in (k - 1, k):
        if lo <= c < len(marks) and (best is None
                                     or abs(marks[c] - t) < abs(best - t)):
            best = marks[c]

    return best


SNAP_GAP = 0.06         # a snapped tap keeps this far from its neighbours
SNAP_WEAK = 0.5         # cost of a mark with no strength, in reaches
SNAP_CONTEST = 0.15     # a runner-up this close in cost: leave the tap alone
SNAP_SAME = 0.015       # nearer than this, the tap already is on it
SNAP_SURE_REACH = 1.75  # reach at full confidence, times the set reach
SNAP_JOIN = 0.03        # two candidates this close are one place
SNAP_SHARE = 0.35       # reach at most this much of the way from the last start
SNAP_QUICK = 0.25       # sung this soon after it, a start is its consonant's
SNAP_CLOSED = 0.012     # a tap this far before the consonant is on it

SNAP_BURST = 0.45       # least confidence of a burst ahead of its vowel
SNAP_BURST_AT = (0.03, 0.10)    # how far ahead of the vowel's attack it is


def own_attacks(starts, strength, pos: float, led: str, least: float = 0.0,
                lo: float | None = None, voiced=None) -> list:
    """The start marks without the ones on the vowel of a syllable that opens
    on a consonant, tapped at `pos`. `led` is syllables.consonant_led's:
    "voiced" drops an attack after the tap that `voiced(t)` says was sung
    into; "burst" drops a sure one with a fainter mark just ahead of it."""
    far, drop = pos + 0.6, set()

    if led == "voiced" and voiced is not None:
        drop = {m for m in starts if pos + SNAP_SAME < m < far and voiced(m)}
    elif led == "burst":
        a, b = SNAP_BURST_AT
        near = [m for m in starts if pos - 0.6 < m < far]
        faint = [m for m in near
                 if SNAP_BURST <= strength.get(m, 0.0) < least
                 and (lo is None or m >= lo)]
        drop = {m for m in near if strength.get(m, 0.0) >= least
                and any(a <= m - q <= b for q in faint)}

    return [m for m in starts if m not in drop]


SNAP_TAKEN = (0.05, 0.30)       # a hissed syllable's vowel, after its start


def taken_attack(starts, strength, pos: float, prev: float,
                 least: float = 0.0, hiss=None) -> float | None:
    """The attack before the tap that is the vowel of the syllable started at
    `prev`, which opens on a hiss: its first sure mark, if `hiss(t)` finds a
    hiss into it. The syllable tapped at `pos` cannot start there."""
    a, b = prev + SNAP_TAKEN[0], min(pos, prev + SNAP_TAKEN[1])
    first = min((m for m in starts
                 if a <= m < b and strength.get(m, 0.0) >= least), default=None)

    if first is None or hiss is None or hiss(first) is None:
        return None

    return first


def snap_tap(pos: float, kind: str, starts, strength=None, ends=(),
             lo: float | None = None, hi: float | None = None,
             reach: float = 0.05, hiss=None, least: float = 0.0,
             notes=None, reach_sure: float | None = None, place=None,
             open_next: bool = False,
             taken: float | None = None, gap=None) -> tuple[float, str]:
    """A tapped time and how it moved: "" (left), "attack", "hiss",
    "contested" or "kept clear" (held at `lo`). `lo`/`hi` bound the result,
    unless the tap is over SNAP_GAP past one (lines meant to overlap);
    `hiss(t, lo)` finds the hiss into an attack; starts under `least` are never
    taken; reach grows to `reach_sure` at full strength; `place(t, is_hiss)`
    fine-tunes the pick; `open_next`: a late tap leaves the next attack alone;
    `taken` is another syllable's attack: never landed on, still passed over.
    `gap(t)` is where the consonant opening at the attack `t` starts: in quick
    singing a tap from there on is on the word and stays."""
    if lo is not None and pos < lo - SNAP_GAP:
        lo = None                  # well before its neighbour: an overlap

    if hi is not None and pos > hi + SNAP_GAP:
        hi = None

    if lo is not None and pos < lo:
        return float(lo), "kept clear"

    since = (pos - lo + SNAP_GAP if lo is not None and kind == "start"
             else None)                      # from the start before this one

    if since is not None:
        reach = min(reach, SNAP_SHARE * since)
        reach_sure = min(reach_sure or reach, SNAP_SHARE * since)

    strength = strength or {}

    if notes is None:
        notes = {t for t, v in strength.items() if v <= 0.25 + 1e-9}

    notes = set(notes)
    pts = sorted(set(starts or ()) | (set(ends or ()) if kind == "end"
                                      else set()))
    back = 0.25 if hiss is not None else 0.0
    top = max(reach, reach_sure or reach)
    a = bisect.bisect_left(pts, pos - top)
    b = bisect.bisect_right(pts, pos + top + back)
    cands = []                               # (cost, target, is_hiss, mark)

    for m in pts[a:b]:
        if m == taken:
            continue

        target, d, via = m, abs(m - pos), False

        if hiss is not None:
            h = hiss(m, lo)

            if h is not None and h < m:
                target, via = h, True
                d = min(d, abs(h - pos))

        sure = float(strength.get(m, 0.5 if kind != "end" else 1.0))
        far = reach

        if top > reach and m in strength:
            far += (top - reach) * min(1.0, max(0.0, (sure - least)
                                                / max(1e-9, 1.0 - least)))

        if d > far:
            continue

        if (lo is not None and target < lo) or (hi is not None and target > hi):
            continue

        if sure < least and not via:         # a found hiss is its own evidence
            continue

        weak = 1.0 - sure

        cands.append((d / far + SNAP_WEAK * weak, target, via, m))

    if any(c[3] not in notes for c in cands):
        cands = [c for c in cands if c[3] not in notes]

    if open_next and kind == "start" and lo is not None:
        # a sure attack passed over between lo and the tap: the tap is late,
        # and an attack after it is the next (untimed) syllable's
        i, j = bisect.bisect_left(pts, lo), bisect.bisect_left(pts, pos - SNAP_SAME)

        if any(strength.get(m, 0.5) >= max(least, 1e-9) and m not in notes
               for m in pts[i:j]):
            cands = [c for c in cands if c[1] <= pos]

    if not cands:
        return pos, ""

    cands.sort()

    best = cands[0]
    rival = next((c for c in cands[1:]
                  if abs(c[1] - best[1]) > SNAP_JOIN), None)

    if rival is not None and rival[0] - best[0] < SNAP_CONTEST:
        return pos, "contested"

    got = float(best[1])

    if place is not None:
        got = float(place(got, best[2]))

        if lo is not None:
            got = max(got, lo)

        if hi is not None:
            got = min(got, hi)

    if (gap is not None and since is not None and since < SNAP_QUICK
            and got > pos and not best[2]):
        shut = gap(got)

        if shut is not None and pos >= shut - SNAP_CLOSED:
            return pos, ""

    if abs(got - pos) < SNAP_SAME:
        return pos, ""

    return max(0.0, got), ("hiss" if best[2] else "attack")


LINE_SPREAD = 0.045     # how far taps scatter at full speed; slower, less
LINE_MARK = 0.3         # least confidence of an attack weighed for a line
LINE_VOWEL = {"hiss": 0.6, "voiced": 0.25, "burst": 0.25}   # else 0.06:
LINE_VOWEL_AT = (0.05, 0.23)    # an attack this far in is the vowel's own


def snap_line(taps, marks, led=(), reach: float = 0.07, sure: float = 0.6,
              prev: float | None = None, land=None) -> list:
    """A whole line's taps matched to the attacks at once: [(time, mark)],
    the mark an index into `marks`, or None where the tap stays.

    `taps` is [(time, spread)] in order, spread None for a start that is not
    to move; `marks` is [(time, chance, sung into)] in order. Each attack goes
    to one syllable at most, as its start or as the vowel inside it, and a
    start moves only when `sure` of its attack over every way to share them
    out. `land(i, j)` is where syllable i lands for mark j (None: nowhere)."""
    at = [m[0] for m in marks]
    ways = []                       # per syllable: (time, mark used, weight,

    for i, (p, spread) in enumerate(taps):               # mark landed on)
        own, kind = [(p, None, 1.0, None)], led[i] if i < len(led) else ""
        s = math.hypot(spread or 0.0, 0.012)
        far = 0.025 if spread is None else min(reach, 3.2 * s)

        for j in range(bisect.bisect_left(at, p - far - 0.25),
                       bisect.bisect_right(at, p + LINE_VOWEL_AT[1])):
            m, chance, into = marks[j]
            odds = chance / max(0.05, 1.0 - chance)
            goal = m if spread is None or land is None else land(i, j)
            inside = p + LINE_VOWEL_AT[0] <= m

            if goal is not None:
                d = min(abs(m - p), abs(goal - p))
                late = kind == "voiced" and into and m > p + SNAP_SAME

                if d <= far and not (late and spread is not None):
                    # The hiss before its vowel: one and the same finding.
                    inside = inside and m - goal < SNAP_SAME

                    own.append((p if spread is None else goal, j, odds
                                * math.exp(-d * d / 2 / s / s) / (s * 2.5066),
                                None if spread is None else j))

            if inside:
                own.append((p, j, odds * LINE_VOWEL.get(kind, 0.06)
                            / (LINE_VOWEL_AT[1] - LINE_VOWEL_AT[0]), None))

        ways.append(own)

    slack = [spread or 0.0 for _p, spread in taps]

    def fits(i, x, y) -> bool:              # way x of i, then way y of i + 1
        if x[1] is not None and y[1] is not None and y[1] <= x[1]:
            return False

        if y[3] is not None or x[3] is not None:
            both = y[3] is not None and x[3] is not None

            if y[0] < x[0] + 0.05 - (0.0 if both else slack[i]):
                return False

        return (x[1] is None or x[3] is not None
                or y[0] >= at[x[1]] + 0.02 - slack[i])

    def even(row):
        top = max(row, default=0.0)

        return [v / top for v in row] if top > 0.0 else row

    if not ways:
        return []

    fore = [even([w if prev is None or j is None or t >= prev + 0.05 else 0.0
                  for t, _u, w, j in ways[0]])]

    for i in range(1, len(ways)):
        fore.append(even([y[2] * sum(f for f, x in zip(fore[-1], ways[i - 1])
                                     if fits(i - 1, x, y)) for y in ways[i]]))

    back = [[1.0] * len(ways[-1])]

    for i in range(len(ways) - 2, -1, -1):
        back.insert(0, even([sum(b * y[2] for b, y in zip(back[0], ways[i + 1])
                                 if fits(i, x, y)) for x in ways[i]]))

    out, odds_of = [], []

    for (p, _s), own, f, b in zip(taps, ways, fore, back):
        total, by = sum(x * y for x, y in zip(f, b)), {}

        for (t, _u, _w, j), x, y in zip(own, f, b):
            if j is not None:
                by[j] = (by.get(j, (0.0,))[0] + x * y, t)

        j = max(by, key=lambda q: by[q][0], default=None)
        won = (total > 0.0 and j is not None and by[j][0] >= sure * total
               and abs(by[j][1] - p) >= SNAP_SAME)

        out.append((by[j][1], j) if won else (p, None))
        odds_of.append(by[j][0] / total if won else 1.0)

    for i in range(1, len(out)):            # two likely picks may still clash
        if out[i][0] - out[i - 1][0] < min(0.04, taps[i][0] - taps[i - 1][0]):
            k = i if (out[i - 1][1] is None or out[i][1] is not None
                      and odds_of[i] <= odds_of[i - 1]) else i - 1
            out[k] = (taps[k][0], None)

    return out


def vocal_bias(doc: Doc, indices, starts: list[float],
               radius: float = RADIUS) -> tuple[float, int]:
    """How far this document's words sit from the landmarks (the median, a
    house style kept, not corrected), and how many voted."""
    gaps = []

    for i, _v, g in _scope(doc, indices):
        for run in g.words():
            s = g.syls[run[0]]

            if not s.timed:
                continue

            m = _nearest(starts, s.start)

            if m is not None and abs(s.start - m) <= radius:
                gaps.append(s.start - m)

    if len(gaps) < 8:
        return 0.0, len(gaps)

    return float(statistics.median(gaps)), len(gaps)


def _scope(doc: Doc, indices):
    """(line, voice, group) for everything the caller asked for.

    `indices` is line numbers or (line, voice) pairs, the same as `shift` and
    `clear_times` take.
    """
    for row in indices:
        i, voice = row if isinstance(row, tuple) else (row, None)

        if not 0 <= i < len(doc.lines):
            continue

        gs = doc.lines[i].groups()

        for v, g in enumerate(gs):
            if voice is None or v == voice:
                yield i, v, g


CONTEST = 0.10
TIGHT = 20              # ms: a word whose marks scatter less than this is tight


def claims(doc: Doc, indices, starts: list[float],
           bias: float | None = None,
           contest: float = CONTEST) -> dict:
    """Which mark belongs to which syllable, where only one timed syllable is
    within `contest`; contested and orphan marks are dropped. Keyed biased
    and unbiased."""
    if bias is None:
        bias, _voted = vocal_bias(doc, indices, starts)

    aimed = sorted(m + bias for m in starts)
    syls = sorted(s.start for _i, _v, g in _scope(doc, indices)
                  for s in g.syls if s.timed)
    owner, contested, orphan = {}, [], []

    for m in aimed:
        lo = bisect.bisect_left(syls, m - contest)
        hi = bisect.bisect_right(syls, m + contest)

        if hi - lo == 1:
            owner[m] = syls[lo]
        elif hi - lo == 0:
            orphan.append(m)
        else:
            contested.append(m)

    return {"owner": owner, "contested": contested, "orphan": orphan,
            "bias": bias, "usable": {m - bias for m in owner}}


def consistency(doc: Doc, indices, starts: list[float],
                bias: float | None = None,
                contest: float = CONTEST) -> dict:
    """How far this song's marks can be trusted, from repeated words: coverage,
    per-word offsets and spreads, how many are tight, the median spread."""
    mine = claims(doc, indices, starts, bias, contest)
    owner = mine["owner"]
    mark_of = {round(syl, 3): m for m, syl in owner.items()}
    heads = []

    for _i, _v, g in _scope(doc, indices):
        for run in g.words():
            h = g.syls[run[0]]

            if h.timed:
                heads.append((g.word_text(run), h.start))

    if not heads:
        return {"covered": 0.0, "words": [], "tight": 0, "spread": 0.0,
                "heads": 0}

    by = collections.defaultdict(list)

    for text, at in heads:
        m = mark_of.get(round(at, 3))

        by[text.strip(",.\"'!?").lower()].append(
            None if m is None else round((m - at) * 1000))

    rows = []

    for word, offs in by.items():
        real = [o for o in offs if o is not None]

        if len(offs) < 3 or len(real) < 2:
            continue

        rows.append((word, len(offs), offs, max(real) - min(real)))

    rows.sort(key=lambda r: -r[3])

    spreads = [r[3] for r in rows]

    return {"covered": sum(1 for _t, a in heads
                           if round(a, 3) in mark_of) / len(heads),
            "heads": len(heads), "words": rows,
            "tight": sum(1 for s in spreads if s <= TIGHT),
            "spread": statistics.median(spreads) if spreads else 0.0}


def fill_gaps(doc: Doc, indices, max_gap: float = MAX_GAP) -> str | None:
    """Close small holes between words (up to `max_gap`), leaving rests and
    overlaps alone. No audio."""
    closed = 0

    for _i, _v, g in _scope(doc, indices):
        runs = [r for r in g.words() if g.syls[r[0]].timed]

        for n in range(len(runs) - 1):
            a, b = g.syls[runs[n][-1]], g.syls[runs[n + 1][0]]

            if a.end is None or b.start is None:
                continue

            gap = b.start - a.end

            if 1e-6 < gap <= max_gap:
                a.end = b.start

                closed += 1

    return f"closed {closed} gap(s) under {max_gap:.2f}s" if closed else None


def stranded(doc: Doc, indices, starts: list[float], reach: float = 0.15,
             bias: float | None = None) -> list[tuple[int, int, int, float]]:
    """The words further than `reach` from anything the vocal does, as (line,
    voice, word, distance), worst first. A question, not an edit."""
    if not starts:
        return []

    if bias is None:
        bias, _voted = vocal_bias(doc, indices, starts)

    aimed = sorted(m + bias for m in starts)
    out = []

    for i, v, g in _scope(doc, indices):
        for w, run in enumerate(g.words()):
            s = g.syls[run[0]]

            if not s.timed:
                continue

            m = _nearest(aimed, s.start)

            if m is None:
                continue

            d = abs(s.start - m)

            if d > reach:
                out.append((i, v, w, round(d, 3)))

    return sorted(out, key=lambda r: -r[3])


WALK_REACH = 0.15
WEAK = 0.5
WALK_STEP = 0.06


def _next_start(doc: Doc, i: int) -> float | None:
    """When the next timed line after `i` starts, if there is one."""
    for j in range(i + 1, len(doc.lines)):
        a, _b = doc.lines[j].span()

        if a is not None:
            return a

    return None


def _walk_dp(guesses: list[float], cands: list[list[tuple[float, float]]],
             floor: float, ceiling: float, step: float) -> list[float] | None:
    """Pick one candidate per word, in order, for the least total cost (a
    shortest path, not a greedy walk)."""
    rows: list[list[tuple[float, float, int]]] = []

    for j, layer in enumerate(cands):
        lo = floor + step * (j + 1)
        hi = ceiling - step * (len(guesses) - j)
        row: list[tuple[float, float, int]] = []

        for t, own in layer:
            if not (lo - 1e-9 <= t <= hi + 1e-9):
                continue

            if j == 0:
                row.append((t, own, -1))
                continue

            best, at = None, -1

            for k, (pt, pc, _pk) in enumerate(rows[j - 1]):
                if t >= pt + step and (best is None or pc < best):
                    best, at = pc, k

            if best is not None:
                row.append((t, best + own, at))

        if not row:
            return None

        rows.append(row)

    at = min(range(len(rows[-1])), key=lambda k: rows[-1][k][1])
    out = []

    for j in range(len(rows) - 1, -1, -1):
        t, _c, back = rows[j][at]

        out.append(t)

        at = back

    return out[::-1]


def _bound(doc: Doc, idx: int, a: float, ends, least: float):
    """When the line starting at `a` must end: the earliest of its own end, the
    next timed line, and where the vocal stops (after `least`)."""
    room = [t for t in (doc.lines[idx].end, _next_start(doc, idx))
            if t is not None and t > a]

    room += [t for t in (ends or ()) if t >= a + least]
    return min(room) if room else None


def _room(doc: Doc, idx: int, a: float) -> float | None:
    """The hard end: the next timed line, or what the document already says. No
    vocal."""
    room = [t for t in (doc.lines[idx].end, _next_start(doc, idx))
            if t is not None and t > a]

    return min(room) if room else None


SPEED_WORDS = 24

LAST_WORD = 0.12


def _sung_syls(g: Group, run: list[int]) -> int:
    """How many syllables the singer gets through in this word: its pieces if
    cut, else `syllables.split`."""
    if len(run) > 1:
        return len(run)

    from .. import syllables

    try:
        return max(len(syllables.split(g.word_text(run).strip())), 1)
    except Exception:
        return 1


def speed(doc: Doc, idx: int, voice: int = 0,
          want: int = SPEED_WORDS) -> tuple[float | None, int]:
    """Seconds per syllable nearest line `idx` from start-to-start steps,
    line-final words left out: (seconds, voters), or (None, 0)."""
    got: list[float] = []

    for j in sorted(range(len(doc.lines)), key=lambda j: abs(j - idx)):
        if j == idx:
            continue

        g = _at(doc, j, voice)

        if g is None or not g.syls:
            continue

        runs = g.words()

        if len(runs) < 2:
            continue

        step = []

        for n, run in enumerate(runs[:-1]):
            here, nxt = g.syls[run[0]], g.syls[runs[n + 1][0]]

            if not here.timed or not nxt.timed or nxt.start <= here.start:
                step = []

                break

            step.append((nxt.start - here.start) / _sung_syls(g, run))

        got += step
        if len(got) >= want:
            break

    if not got:
        return None, 0

    return float(statistics.median(got)), len(got)


def rate_from_marks(a: float, need: list[int], marks: list[float],
                    lo: float = 0.08, hi: float = 0.80,
                    reach: float = 0.12) -> float | None:
    """How fast this one line is sung, by fitting speeds to the vocal's
    landmarks; for a first line with no house speed."""
    marks = sorted(marks or ())

    if not marks or len(need) < 2:
        return None

    body = need[:-1]

    def miss(at: float) -> float:
        k = bisect.bisect(marks, at)
        near = []

        if k:
            near.append(marks[k - 1])

        if k < len(marks):
            near.append(marks[k])

        return min((abs(at - m) for m in near), default=reach)

    best, cheapest = None, None
    rate = lo

    while rate <= hi + 1e-9:
        at, cost = a, 0.0

        for syls in body:
            at += rate * syls
            cost += min(miss(at), reach)

        cost /= len(body)
        if cheapest is None or cost < cheapest:
            best, cheapest = rate, cost

        rate *= 1.03

    return best


def _at_speed(a: float, hard: float | None, share: list) -> tuple | None:
    """The words after the first at the file's speed, squeezed in where the
    line has less room than that: (starts, lengths, ceiling)."""
    guess, at = [], a

    for w in share[:-1]:
        at += w
        guess.append(at)

    if hard is not None and guess and guess[-1] > hard - LAST_WORD:
        room = max(hard - LAST_WORD - a, WALK_STEP)

        if guess[-1] - a <= 0:
            return None

        k = room / (guess[-1] - a)
        guess = [a + (t - a) * k for t in guess]
        share = [w * k for w in share]

    ceiling = max((hard if hard is not None else guess[-1] + LAST_WORD),
                  guess[-1] + WALK_STEP + 1e-6)

    return guess, share, ceiling


def _even_share(g: Group, runs: list, a: float, b: float) -> tuple:
    """The words after the first by their letters, a to b: (starts, lengths)."""
    weight = [max(sum(len(g.syls[k].text.strip()) for k in r), 1) for r in runs]
    total = sum(weight)
    share = [(b - a) * w / total for w in weight]
    guess, at = [], a

    for w in share[:-1]:
        at += w
        guess.append(at)

    return guess, share


def _onto_marks(guess: list, a: float, ceiling: float, starts, weak,
                bias: float, reach: float) -> list:
    """The guessed starts nudged onto the marks within `reach`, a weak one at a
    cost, all in order; the guess itself where there is no way through."""
    hurt = {round(m + bias, 6) for m in (weak or ())}
    marks = sorted(m + bias for m in (starts or []))
    cands = []

    for want in guess:
        near = [(m, abs(m - want)
                 + (WEAK * reach if round(m, 6) in hurt else 0.0))
                for m in marks if abs(m - want) <= reach]

        cands.append(sorted(near + [(want, reach)]))

    return _walk_dp(guess, cands, a, ceiling, WALK_STEP) or guess


def _write_words(g: Group, runs: list, heads: list, share: list, b: float,
                 gap: float) -> None:
    """Each word from its start for its share, or up to the next one where that
    leaves less than `gap`; its syllables by letters."""
    for n, run in enumerate(runs):
        s0 = heads[n]
        nxt = heads[n + 1] if n + 1 < len(heads) else b
        stop = min(s0 + share[n], nxt)

        if nxt - stop <= gap:
            stop = nxt

        inner = [max(len(g.syls[k].text.strip()), 1) for k in run]
        span, cut = stop - s0, sum(inner)
        t = s0

        for k, w in zip(run, inner):
            g.syls[k].start = t

            t += span * w / cut

            g.syls[k].end = t

        g.syls[run[-1]].end = stop


def from_first(doc: Doc, idx: int, voice: int = 0,
               starts: list[float] | None = None, bias: float | None = None,
               reach: float = WALK_REACH, gap: float = MAX_GAP,
               ends: list[float] | None = None,
               rate: float | None = None,
               weak: set | None = None) -> str | None:
    """Time the rest of a line from its first word at the file's speed, then
    nudge words to landmarks within `reach`. A first pass, not a placement."""
    g = _at(doc, idx, voice)
    ln = doc.lines[idx] if 0 <= idx < len(doc.lines) else None

    if not g or not g.syls or ln is None:
        return None

    runs = g.words()

    if len(runs) < 2 or not g.syls[runs[0][0]].timed:
        return None

    if any(g.syls[r[0]].timed for r in runs[1:]):
        return None

    a = g.syls[runs[0][0]].start
    bias = bias or 0.0
    least = WALK_STEP * len(runs)
    exits = sorted(t + bias for t in (ends or ()))
    hard = _room(doc, idx, a)

    if rate is None:
        rate, _voted = speed(doc, idx, voice)

    if rate is None:
        rate = rate_from_marks(
            a, [_sung_syls(g, r) for r in runs],
            sorted({m + bias for m in (starts or ())}
                   | {m + bias for m in (weak or ())}))

    if hard is not None and hard - a < least:
        return None

    if rate:
        laid = _at_speed(a, hard, [rate * _sung_syls(g, r) for r in runs])

        if laid is None:
            return None

        guess, share, ceiling = laid
        picked = _onto_marks(guess, a, ceiling, starts, weak, bias, reach)
        stops = [t for t in exits if t >= picked[-1] + LAST_WORD
                 and (hard is None or t <= hard)]
        b = min(stops) if stops else (
            hard if hard is not None else picked[-1] + share[-1])
        b = max(b, picked[-1] + WALK_STEP)

        if stops:
            share[-1] = max(share[-1], b - picked[-1])
    else:
        b = _bound(doc, idx, a, exits, least)

        if b is None or b - a < least:
            return None

        guess, share = _even_share(g, runs, a, b)
        picked = _onto_marks(guess, a, b, starts, weak, bias, reach)

    moved = sum(1 for t, w in zip(picked, guess) if abs(t - w) > 1e-6)

    _write_words(g, runs, [a] + list(picked), share, b, gap)

    ln.start = a

    if ln.end is None or ln.end < g.syls[-1].end:
        ln.end = g.syls[-1].end

    return (f"timed {len(runs) - 1} word(s) from the first"
            + (f" at {rate:.2f}s a syllable" if rate else
               " as an even share — nothing else here is timed and the vocal "
               "has no marks to read a speed off either")
            + (f", {moved} of them on the vocal" if moved else
               ", none of them on an attack"))
