"""How far lyrics are off their song, from the words' starts and the sound's."""

from __future__ import annotations

import bisect
import hashlib
import math

from .beat import Beat

EST_REVISION = 1
ANCHOR_GAP = 0.35
EST_RANGE = 0.75
EST_STEP = 0.005
EST_SIGMA = 0.08
MIN_ANCHORS = 8
EST_CONF_MIN = 0.18
EST_MAX = 0.25
EST_AGREE = 0.12

# How near a hand correction has to land to a reading for the reading to count
# as heard right: one press of [ or ], the finest a correction by ear is ever
# made in. See LyricsView.heard_as_measured.
EST_EAR = 0.05


def onsets_of(beat: Beat) -> list[tuple[float, float]]:
    """Where the sound changes, weighted by how much the spectrum's shape
    changes, so a voice counts over percussion."""
    segs = beat.segs

    if len(segs) < MIN_ANCHORS * 2:
        return []

    rows = beat.timbre if len(beat.timbre) == len(segs) else []
    cols: list[float] = []

    if rows:
        width = min(len(r) for r in rows)
        rows = [r[:width] for r in rows]

        for c in range(width):
            vals = [r[c] for r in rows]
            mu = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals))

            cols.append(sd or 1.0)

    raw: list[tuple[float, float, float]] = []

    for i in range(1, len(segs)):
        rise = max(0.0, segs[i][1] - segs[i - 1][1])
        shape = 0.0

        if cols:
            shape = math.sqrt(sum(((rows[i][c] - rows[i - 1][c]) / cols[c]) ** 2
                                  for c in range(1, len(cols))))

        raw.append((segs[i][0], rise, shape))

    if not raw:
        return []

    def scaled(vals: list[float]) -> list[float]:
        """0..1 against this track's own 90th percentile, so a compressed master
        still produces contrast instead of a flat line of ones."""
        ref = sorted(vals)[int(len(vals) * 0.9)] or max(vals) or 1.0

        return [min(1.0, v / ref) for v in vals]

    rises = scaled([r for _, r, _ in raw])
    shapes = scaled([s for _, _, s in raw]) if cols else [0.0] * len(raw)
    out = [(t, 0.65 * shapes[i] + 0.35 * rises[i] if cols else rises[i])
           for i, (t, _, _) in enumerate(raw)]
    mid = sorted(w for _, w in out)[len(out) // 2]

    return [(t, w) for t, w in out if w >= mid]


def anchors_of(lines: list[dict]) -> list[float]:
    """Moments a vocal entry should be audible under: line and word starts
    after real silence (ANCHOR_GAP), as a sorted union."""
    out: set[float] = set()
    prev_line_end = prev_end = None

    for ln in lines:
        start = ln.get("start")

        if start is None or ln.get("dots") or not (ln.get("text") or "").strip():
            continue

        start = float(start)

        if prev_line_end is None or start - prev_line_end >= ANCHOR_GAP:
            out.add(start)

        for syl in (ln.get("syls") or ()):
            s, e = syl[0], syl[1]

            if s is None:
                continue

            s = float(s)

            if prev_end is not None and s - prev_end >= ANCHOR_GAP:
                out.add(s)

            prev_end = max(prev_end or 0.0, float(e if e is not None else s))

        end = ln.get("end")
        line_end = float(end if end is not None else start)
        prev_line_end = max(prev_line_end or 0.0, line_end)
        prev_end = max(prev_end or 0.0, line_end)

    return sorted(out)


def sung_spans(lines: list[dict]) -> list[tuple[float, float]]:
    """Where the lyrics have a voice: each syllable's span, or the line's where it has none."""
    out = []

    for ln in lines:
        start = ln.get("start")

        if start is None or ln.get("dots") or not (ln.get("text") or "").strip():
            continue

        syls = [(float(s[0]), float(s[1] if s[1] is not None else s[0]))
                for s in ln.get("syls") or () if s[0] is not None]
        end = ln.get("end")

        out += syls or [(float(start), float(end if end is not None else start))]

    return out


def lyric_fit(lines: list[dict]) -> str:
    """A short name for these timings: an offset heard against other ones is not theirs."""
    stamp = ",".join(f"{t:.2f}" for t in anchors_of(lines))

    return hashlib.sha1(stamp.encode()).hexdigest()[:12]


def _est_curves(anchors: list[float], onsets: list[tuple[float, float]],
                times: list[float], mid: int):
    """How well the anchors sit on the sound at every shift, summed over every nearby
    edge (not the nearest): of all of them, of the first `mid` and of the rest."""
    denom = 2.0 * EST_SIGMA * EST_SIGMA
    reach = EST_SIGMA * 3.0
    steps = int(EST_RANGE / EST_STEP)
    weights = [w for _, w in onsets]
    bisect_left, bisect_right, exp = bisect.bisect_left, bisect.bisect_right, math.exp
    whole: list[tuple[float, float]] = []
    first: list[tuple[float, float]] = []
    rest: list[tuple[float, float]] = []

    for k in range(-steps, steps + 1):
        d = k * EST_STEP
        a = b = c = 0.0

        for i, t in enumerate(anchors):
            at = t + d
            lo = bisect_left(times, at - reach)
            hi = bisect_right(times, at + reach)

            for j in range(lo, hi):
                term = weights[j] * exp(-((at - times[j]) ** 2) / denom)

                a += term
                if i < mid:
                    b += term
                else:
                    c += term

        whole.append((d, a))
        first.append((d, b))
        rest.append((d, c))

    return whole, first, rest


def _est_peak(curve: list[tuple[float, float]]):
    """The winning shift and how far it stood above its nearest rival, or None.

    A rival within 2 sigma of the winner is the same peak seen from the side,
    not a competing answer, so the runner-up is looked for outside that.
    """
    best_d, best = max(curve, key=lambda r: r[1])

    if best <= 0.0:
        return None

    rival = max((v for d, v in curve if abs(d - best_d) > EST_SIGMA * 2.0),
                default=0.0)

    return best_d, round((best - rival) / best, 3)


def estimate_offset(lines: list[dict], beat: Beat) -> dict:
    """How far the lyrics sit from the sound: {} or {delta, conf, n, spread},
    spread being how far the two halves disagree (see EST_AGREE)."""
    return estimate_from(anchors_of(lines), beat.segs, beat.timbre)


class _Heard:
    """The two fields of a Beat that onsets_of reads."""

    def __init__(self, segs, timbre):
        self.segs, self.timbre = segs, timbre


def estimate_from(anchors: list[float], segs: list, timbre: list) -> dict:
    """estimate_offset on plain values, so it can run in another process."""
    onsets = onsets_of(_Heard(segs, timbre))

    if len(anchors) < MIN_ANCHORS or not onsets:
        return {}

    times = [t for t, _ in onsets]
    mid = len(anchors) // 2
    curves = _est_curves(anchors, onsets, times, mid)
    whole = _est_peak(curves[0])

    if whole is None:
        return {}

    best_d, conf = whole
    halves = [_est_peak(curve) for curve in curves[1:]]
    spread = (round(abs(halves[0][0] - halves[1][0]), 3)
              if all(halves) else round(EST_RANGE * 2.0, 3))

    return {"delta": round(best_d, 3), "conf": conf, "spread": spread,
            "n": len(anchors), "rev": EST_REVISION}
