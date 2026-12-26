"""Which line of one document is which line of another."""

from __future__ import annotations

import bisect
import functools

import lyric_doc as SL

from .judging import _are_times, _items, _key, _lead_syls
from .names import BRACKETED
from .relaying import _relay

BLEND_SAME = 0.55
BLEND_JUMP = 0.75


def _shared(a: list[str], b: list[str], pairs: dict, floor: float = BLEND_SAME) -> bool:
    """Whether two line sequences are the same song, measured against the
    shorter."""
    real = min(sum(1 for x in a if x), sum(1 for x in b if x))

    return bool(real) and len(pairs) >= floor * real


COHERE_MIN = 8
COHERE_TOL = 0.5
COHERE_SHARE = 0.9


def _coherent(pairs: dict, bit: list, dit: list) -> bool:
    """Whether the matched lines agree about where they are in the song."""
    off = []

    for i, j in pairs.items():
        s, d = SL.line_start(bit[i]), SL.line_start(dit[j])

        if isinstance(s, (int, float)) and isinstance(d, (int, float)):
            off.append(d - s)

    if len(off) < COHERE_MIN:
        return False

    off.sort()

    mid = off[len(off) // 2]

    return sum(1 for x in off if abs(x - mid) <= COHERE_TOL) >= COHERE_SHARE * len(off)


def _same_lines(a: list[str], b: list[str]) -> dict[int, int]:
    """Lines with the same letters in the same order, index in `a` -> index in `b`."""
    from difflib import SequenceMatcher

    sm = SequenceMatcher(None, a, b, autojunk=False)

    return {i + k: j + k for i, j, n in sm.get_matching_blocks() for k in range(n) if a[i + k]}


def _pair(base: list[dict], other: list[dict]):
    """base line index -> other's by text, or None if these are not one song;
    near pairs count toward the bar, filed-apart ad-libs removed first."""
    apart = _filed_apart({"Content": other})
    pairs = _pair_of(tuple(_key(_unaside(SL.line_text(i), apart)) for i in base),
                     tuple(_key(SL.line_text(i)) for i in other))

    return dict(pairs) if pairs else None


@functools.lru_cache(maxsize=48)
def _pair_of(base: tuple, other: tuple) -> dict | None:
    """_pair, of the lines' letters. Kept: the blends of one song ask for the same pairs over and
    over, several threads at once. The caller copies what it gets."""
    a, b = list(base), list(other)
    pairs = _same_lines(a, b)

    if not pairs:
        return None

    pairs.update(_near_pairs(a, b, pairs))

    return pairs if _shared(a, b, pairs) else None


def _filed_apart(doc) -> set:
    """The ad-libs a donor keeps out of its own line stream, by their words."""
    got = {_key(SL.syllables_text(g.get("Syllables") or []))
           for it in _items(SL.payload(doc or {}))
           for g in (it.get("Background") or []) if isinstance(g, dict)}

    got.discard("")

    return got


def _unaside(text: str, apart: set) -> str:
    """A line without the ad-libs the donor files apart (only those)."""
    if not apart:
        return text

    def take(m):
        key = _key(m.group(1))

        return "" if key and any(_kin(key, k) for k in apart) else m.group(0)

    return BRACKETED.sub(take, text)


def _timely(pairs: dict, bit: list, dit: list, tol: float = BLEND_JUMP) -> dict:
    """Drop pairings whose offset disagrees with their neighbours' median,
    judging only pairings that could be the wrong repeat."""
    from collections import Counter

    if not pairs:
        return pairs

    delta = {}

    for i, j in pairs.items():
        s, d = SL.line_start(bit[i]), SL.line_start(dit[j])

        if isinstance(s, (int, float)) and isinstance(d, (int, float)):
            delta[i] = d - s

    keys = sorted(delta)

    if len(keys) < 4:
        return pairs

    def nth(items):
        """Each line's key, which time it is said, and how many times in all."""
        seen, at = Counter(), []

        for x in items:
            k = _key(SL.line_text(x))

            seen[k] += 1
            at.append((k, seen[k]))

        return [(n, seen[k]) for k, n in at]

    a, b = nth(bit), nth(dit)
    out = dict(pairs)

    for pos, i in enumerate(keys):
        if a[i] == b[pairs[i]]:
            continue

        near = sorted(delta[k] for k in keys[max(0, pos - 3):pos + 4] if k != i)

        if near and abs(delta[i] - near[len(near) // 2]) > tol:
            out.pop(i, None)

    return out


def _between(anchors: list, t: float) -> float:
    """`t` on the base's clock, read onto the donor's.

    The two do not differ by a constant -- where they cut the song into lines
    differently the gap drifts -- so a time is placed by the matched lines
    either side of it, and held to the nearest one's offset beyond both ends.
    """
    if not anchors:
        return t

    if t <= anchors[0][0]:
        return t + anchors[0][1] - anchors[0][0]

    if t >= anchors[-1][0]:
        return t + anchors[-1][1] - anchors[-1][0]

    k = bisect.bisect_left([a[0] for a in anchors], t)
    (s0, d0), (s1, d1) = anchors[k - 1], anchors[k]

    if s1 == s0:
        return d1

    return d0 + (d1 - d0) * (t - s0) / (s1 - s0)


def _retime(a: list[str], b: list[str], bit: list, dit: list,
            mate: dict, tol: float = BLEND_JUMP) -> dict:
    """Re-pair lines left unpaired on the wrong repeat with a same-text donor
    line whose time fits the surviving anchors, within `tol`."""
    anchors = sorted(
        (s, d) for i, j in mate.items()
        for s in [SL.line_start(bit[i])] for d in [SL.line_start(dit[j])]
        if isinstance(s, (int, float)) and isinstance(d, (int, float)))

    if not anchors:
        return {}

    where = {}

    for j, key in enumerate(b):
        if key:
            where.setdefault(key, []).append(j)

    taken = set(mate.values())
    out: dict[int, int] = {}

    for i, key in enumerate(a):
        if i in mate or not key:
            continue

        s = SL.line_start(bit[i])

        if not isinstance(s, (int, float)):
            continue

        want = _between(anchors, s)
        best, gap = None, tol

        for j in where.get(key, ()):
            if j in taken:
                continue

            d = SL.line_start(dit[j])

            if isinstance(d, (int, float)) and abs(d - want) < gap:
                best, gap = j, abs(d - want)

        if best is not None:
            out[i] = best

            taken.add(best)

    return out


def _kin(one: str, two: str) -> bool:
    """Whether two shouts are the same however many times written
    ("yes"/"yesyes")."""
    if not one or not two:
        return False

    small, big = (one, two) if len(one) <= len(two) else (two, one)

    return small in big and len(big.replace(small, "")) <= 0.2 * len(big)


LIKE_LEN = 0.65
FRAGMENT = 0.95


def _fragment(one: str, other: str) -> bool:
    """Whether the shorter of two lines is a contiguous piece cut out of the
    longer."""
    from difflib import SequenceMatcher

    short, long = sorted((one, other), key=len)

    if not short:
        return False

    block = SequenceMatcher(None, short, long, autojunk=False)\
        .find_longest_match(0, len(short), 0, len(long))

    return block.size >= FRAGMENT * len(short)


def _ratio_over(a: str, b: str, bar: float, tie: bool = False):
    """SequenceMatcher(...).ratio(), or None where difflib's cheap bounds show
    it cannot clear `bar` (at it, with `tie`)."""
    from difflib import SequenceMatcher

    sm = SequenceMatcher(None, a, b, autojunk=False)

    for bound in (sm.real_quick_ratio, sm.quick_ratio):
        top = bound()

        if top < bar or (top == bar and not tie):
            return None

    return sm.ratio()


def _near_pairs(a: list[str], b: list[str], mate: dict, floor: float = 0.75) -> dict:
    """Line pairings the exact match missed, taken on length then similarity,
    only inside the window matched neighbours leave."""
    taken = set(mate.values())
    anchors = sorted(mate)
    out: dict[int, int] = {}

    for i, key in enumerate(a):
        if i in mate or not key:
            continue

        lo = max((mate[k] for k in anchors if k < i), default=-1)
        hi = min((mate[k] for k in anchors if k > i), default=len(b))
        best, score = None, floor

        for j in range(lo + 1, hi):
            if j in taken or not b[j]:
                continue

            if min(len(key), len(b[j])) < LIKE_LEN * max(len(key), len(b[j])):
                continue

            if len(key) != len(b[j]) and _fragment(key, b[j]):
                continue

            r = _ratio_over(key, b[j], score)

            if r is not None and r > score:
                best, score = j, r

        if best is not None:
            out[i] = best

            taken.add(best)

    return out


REGROUP_LIKE = 0.88
REGROUP_SPAN = 4
REGROUP_LONG = 1.4      # a run this many times the line's letters is no longer that line
REGROUP_SURE = 0.97
REGROUP_FAR = 2.5


class _Regrouping:
    """The lines two documents cut differently, being timed: one of ours from a run of
    theirs, or a run of ours from one of theirs. `a` and `b` are the letters of the base's
    lines `bit` and the donor's `dit`."""

    def __init__(self, a: list[str], b: list[str], bit: list, dit: list, mate: dict) -> None:
        self.a, self.b, self.bit, self.dit, self.mate = a, b, bit, dit, mate

        self.taken = set(mate.values())        # donor lines in use
        self.out: dict[int, tuple] = {}        # base line -> (start, end, syllables)
        self.anchors = sorted(mate)

        rows = [(SL.line_start(bit[i]), SL.line_start(dit[j])) for i, j in mate.items()]
        self.clock = sorted((s, d) for s, d in rows if _are_times(s, d))

    def window(self, i: int) -> range:
        """The donor lines base line `i` may be in: from past its matched neighbour before
        up to the one after."""
        lo = max((self.mate[k] for k in self.anchors if k < i), default=-1) + 1
        hi = min((self.mate[k] for k in self.anchors if k > i), default=len(self.b))

        return range(lo, min(hi + 1, len(self.b)))

    def free(self, j: int) -> bool:
        """Whether donor line `j` has words nobody has taken."""
        return j not in self.taken and bool(self.b[j])

    def near(self, i: int, j: int, within: float) -> bool:
        """Whether donor line `j` is where the matched lines say base line `i` should be, or
        nobody can tell. Against their clock, not zero: a donor may genuinely drift."""
        s, d = SL.line_start(self.bit[i]), SL.line_start(self.dit[j])

        return (not self.clock or not _are_times(s, d)
                or abs(d - _between(self.clock, s)) <= within)

    def runs(self, i: int) -> list[tuple]:
        """(likeness, first, last) of each run of donor lines that together say base line
        `i`, the most alike first."""
        key, out = self.a[i], []

        for j in self.window(i):
            said = ""

            for k in range(j, min(j + REGROUP_SPAN, len(self.b))):
                if not self.free(k):
                    break

                said += self.b[k]

                if len(said) > len(key) * REGROUP_LONG:
                    break

                r = _ratio_over(key, said, REGROUP_LIKE) if k > j else None

                if r is not None and r > REGROUP_LIKE:
                    out.append((r, j, k))

        return sorted(out, key=lambda run: -run[0])

    def run_of(self, i: int) -> tuple | None:
        """The first and last donor line of base line `i`: the likeliest run where the line
        is due, else the only sure one not far from there."""
        runs = self.runs(i)
        due = [run for run in runs if self.near(i, run[1], BLEND_JUMP)]

        if due:
            return due[0][1:]

        sure = [run for run in runs
                if run[0] >= REGROUP_SURE and self.near(i, run[1], REGROUP_FAR)]

        return sure[0][1:] if len(sure) == 1 else None

    def join(self, i: int) -> bool:
        """Base line `i` timed from the run of donor lines that says it, if there is one."""
        run = self.run_of(i)

        if not run:
            return False

        first, last = run
        cut = _relay(SL.line_text(self.bit[i]),
                     [y for j in range(first, last + 1) for y in _lead_syls(self.dit[j])])

        if not cut:
            return False

        end = self.dit[last].get("EndTime")
        self.out[i] = (SL.line_start(self.dit[first]),
                       end if _are_times(end) else cut[-1]["EndTime"], cut)

        self.taken.update(range(first, last + 1))
        return True

    def share(self, i: int) -> None:
        """Base lines `i` and on timed from the one donor line that says them all, if any."""
        for n in range(2, REGROUP_SPAN + 1):
            ours = range(i, i + n)

            if ours.stop > len(self.a) or any(
                    x in self.mate or x in self.out or not self.a[x] for x in ours):
                return

            j = self.line_saying(ours)
            cuts = self.dealt(ours, j) if j is not None else None

            if cuts is None:
                continue

            for x, cut in zip(ours, cuts):
                self.out[x] = (cut[0]["StartTime"], cut[-1]["EndTime"], cut)

            self.taken.add(j)
            return

    def line_saying(self, ours: range) -> int | None:
        """The donor line that says all these base lines, where the first of them is due."""
        said = "".join(self.a[x] for x in ours)

        for j in self.window(ours.start):
            if not self.free(j) or not self.near(ours.start, j, BLEND_JUMP):
                continue

            r = _ratio_over(said, self.b[j], REGROUP_LIKE, tie=True)

            if r is not None and r >= REGROUP_LIKE:
                return j

        return None

    def dealt(self, ours: range, j: int) -> list | None:
        """Donor line `j`'s syllables dealt out to these base lines by their letters, or None
        where one of them does not fit its share."""
        syls = _lead_syls(self.dit[j])
        letters = sum(len(self.a[x]) for x in ours)
        shares, at = [], 0

        for x in ours:
            n = max(1, round(len(self.a[x]) / letters * len(syls)))

            shares.append(syls[at:at + n])
            at += n

        shares[-1] = shares[-1] + syls[at:]
        cuts = [_relay(SL.line_text(self.bit[x]), share) for x, share in zip(ours, shares)]

        return None if any(cut is None for cut in cuts) else cuts


def _regroup(a: list[str], b: list[str], bit: list, dit: list, mate: dict) -> dict:
    """Time lines the two sides cut differently (one to several, several to
    one) as {base index: (start, end, syllables)}, inside matched windows."""
    work = _Regrouping(a, b, bit, dit, mate)

    for i, key in enumerate(a):
        if key and i not in mate and i not in work.out and not work.join(i):
            work.share(i)

    return work.out
