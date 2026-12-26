"""A line sung again, and runs of lines sung as one, timed from each other."""

from __future__ import annotations

import bisect

from ..model import Doc, Group, SHAPE, Syl
from .romanising import japanese
from .syllables import _bare_word, _deal_roman


# ------------------------------------------------------ a line sung again
def _word_keys(g: Group) -> list[str]:
    return [_bare_word(g.word_text(run)) for run in g.words()]


def repeat_source(doc: Doc, idx: int) -> int | None:
    """The nearest earlier fully timed line singing the same words, or None."""
    if not 0 <= idx < len(doc.lines):
        return None

    keys = _line_keys(doc)
    want = keys[idx]

    if not any(want):
        return None

    return next((j for j in range(idx - 1, -1, -1)
                 if keys[j] == want and _full(doc.lines[j])), None)


def _recut_like(g: Group, src: Group) -> list | None:
    """Cut `g`'s words where `src` cuts the same words. None where a word
    cannot be spelled that way, which leaves `g` exactly as it was; else
    (first piece, pieces, reading) for each word recut that had a reading."""
    plan, deals = [], []

    for run, srun in zip(g.words(), src.words()):
        if len(run) == len(srun):
            plan.append([g.syls[k] for k in run])
            continue

        text = g.word_text(run)
        # Where the source's seams fall, counted in letters: the same word
        # in another line may differ in case and in the marks round it.
        seams, n = [], 0

        for k in srun[:-1]:
            n += sum(1 for ch in src.syls[k].text if ch.isalnum())
            seams.append(n)

        cuts, n = [], 0

        for i, ch in enumerate(text):
            if n in seams and ch.isalnum() and (not cuts or cuts[-1][0] != n):
                cuts.append((n, i))

            if ch.isalnum():
                n += 1

        if len(cuts) != len(seams):
            return None

        pieces, prev = [], 0

        for _n, at in cuts:
            pieces.append(text[prev:at])

            prev = at

        pieces.append(text[prev:])
        if not all(pieces) or "".join(pieces) != text:
            return None

        last = g.syls[run[-1]]
        made = [Syl(p, None, None, True) for p in pieces]
        made[-1].part = last.part
        gaps = g.roman_gaps() if any(g.syls[k].roman for k in run) else []
        roman = "".join(g.syls[k].roman.strip() + (" " if gaps and gaps[k] else "")
                        for k in run).strip()

        if roman:
            deals.append((sum(map(len, plan)), len(made), roman))

        plan.append(made)

    g.syls[:] = [s for word in plan for s in word]

    return deals


def fill_from_repeat(doc: Doc, idx: int) -> str | None:
    """Time a line that repeats an earlier one from its first timed syllable:
    the earlier line's times shifted, backing voices too."""
    j = repeat_source(doc, idx)

    if j is None:
        return None

    anchor = _anchor(doc.lines[idx].lead)

    if anchor is None or not _cut_like(doc, idx, j):
        return None

    delta = _delta(doc, j, anchor)

    _copy_times(doc, idx, j, delta)
    return f"line {idx + 1} timed from line {j + 1}, {delta:+.2f}s on"


def _anchor(lead: Group) -> tuple | None:
    """(word, syllable in it, its start, syllable in the line) of the first
    syllable with a time. Read before the line is recut: a recut makes its
    syllables afresh."""
    return next(((w, r, lead.syls[k].start, k)
                 for w, run in enumerate(lead.words())
                 for r, k in enumerate(run) if lead.syls[k].timed), None)


def _cut_like(doc: Doc, idx: int, j: int) -> bool:
    """Line idx's lead cut into the syllables line j's is cut into.

    Other words sung in as many syllables (a run grouped by its syllables)
    are copied syllable for syllable, each line left cut as it is -- by the
    sung syllables where the two are not cut alike (see _units)."""
    lead, src = doc.lines[idx].lead, doc.lines[j].lead

    if _word_keys(lead) != _word_keys(src):
        return (len(lead.syls) == len(src.syls)
                or len(_units(doc, lead)) == len(_units(doc, src)))

    if len(lead.syls) == len(src.syls) and [
            len(x) for x in lead.words()] == [len(x) for x in src.words()]:
        return True

    deals = _recut_like(lead, src)

    if deals is None:
        return False

    for k, n, roman in deals:
        _deal_roman(doc, idx, 0, k, n, roman)

    return True


def _delta(doc: Doc, j: int, anchor: tuple,
           dst: Group | None = None) -> float:
    """How far the anchor's line sits from line j, by the syllable `anchor`
    names -- read off it before it was recut, found in j's cut. `dst`, the
    anchor's own lead, for a line in other words: there only the sung
    syllables line up, and the anchor is the first of its chip's."""
    src = doc.lines[j].lead
    w, r, at, k = anchor

    if dst is not None:
        if len(dst.syls) == len(src.syls):
            return at - src.syls[min(k, len(src.syls) - 1)].start

        du, su = _units(doc, dst), _units(doc, src)
        n = next((n for n, u in enumerate(du) if u[0] == k), 0)

        return at - _when(src, su[min(n, len(su) - 1)], False)

    r = r if r < len(src.words()[w]) else 0

    return at - src.syls[src.words()[w][r]].start


def _copy_times(doc: Doc, idx: int, j: int, delta: float) -> None:
    """Every time in line j, moved by delta, onto line idx -- whose lead is
    already cut like j's. A backing voice comes along only where j has the
    same one, in the same place, timed; any other is left exactly as it was,
    untimed if it was, for the tap that is the only thing that knows when."""
    ln, src = doc.lines[idx], doc.lines[j]

    def copy(dst: Group, frm: Group) -> None:
        if len(dst.syls) != len(frm.syls):
            # Cut differently, sung alike: each chip from the sung syllables
            # it holds -- its first one's start to its last one's end.
            du, su = _units(doc, dst), _units(doc, frm)

            if len(du) != len(su):
                return

            for k, d in enumerate(dst.syls):
                mine = [n for n, u in enumerate(du) if u[0] == k]
                a = _when(frm, su[mine[0]], False)
                b = _when(frm, su[mine[-1]], True)
                d.start = max(0.0, a + delta) if a is not None else None
                d.end = (max(d.start or 0.0, b + delta)
                         if b is not None else d.start)

            return

        for d, s in zip(dst.syls, frm.syls):
            d.start = max(0.0, s.start + delta) if s.start is not None else None
            d.end = (max(d.start or 0.0, s.end + delta)
                     if s.end is not None else d.start)

    copy(ln.lead, src.lead)
    for g, sg in zip(ln.bg, src.bg):
        if ([_bare_word(s.text) for s in g.syls]
                == [_bare_word(s.text) for s in sg.syls]
                and all(s.timed for s in sg.syls)):
            copy(g, sg)

    for attr in ("start", "end"):
        v = getattr(src, attr)

        if v is not None:
            setattr(ln, attr, max(0.0, v + delta))


# ----------------------------------------------- lines grouped as one
# A part holding LIKE is lines sung alike in other words (see make_alike); no
# line key can equal it.
LIKE = ("~",)


def line_key(ln) -> tuple:
    """A line as a group recognises it: its lead's words, as repeat_source
    compares them -- case, punctuation and the cut into syllables aside."""
    return tuple(_word_keys(ln.lead))


# The last answers of _line_keys and _counts, each with what it was worked out
# from: (document, SHAPE, ...). A tap asks for both and changes neither.
_LAST: dict = {"keys": None, "counts": None}


def _line_keys(doc: Doc) -> list:
    """Every line's line_key. Not to be changed: it is kept until a text or a
    cut in the song is."""
    got = _LAST["keys"]

    if got is None or got[0] is not doc or got[1] != SHAPE[0]:
        got = _LAST["keys"] = (doc, SHAPE[0], [line_key(ln) for ln in doc.lines])

    return got[2]


def _full(ln) -> bool:
    """Every syllable of the lead timed, to the end: a line to copy from."""
    return bool(ln.lead.syls) and all(s.timed and s.end is not None
                                      for s in ln.lead.syls)


def _pieces(word: str, ja: bool, memo: dict) -> list:
    """An uncut word as the rule cuts it; one with a space in it is one note."""
    got = memo.get((word, ja))

    if got is None:
        from .. import syllables as SY

        spaced = any(ch.isspace() or ch == "\u200b" for ch in word.strip())
        got = memo[(word, ja)] = [word] if spaced else SY.split(
            word, "sung", SY.DEFAULT_LANG, "syllable", ja)

    return got


def _count(g: Group, ja: bool, memo: dict) -> int:
    """How many _units a voice has, without working them out."""
    return sum(len(run) if len(run) > 1
               else len(_pieces(g.syls[run[0]].text, ja, memo))
               for run in g.words())


def _units(doc: Doc, g: Group) -> list:
    """A voice's sung syllables in order: (chip, start, end) as fractions of
    the chip by letters; an uncut word holds as many as the rule cuts."""
    ja, memo = japanese(doc), _split_memo()
    whole = {run[0] for run in g.words() if len(run) == 1}
    out = []

    for k, s in enumerate(g.syls):
        pieces = _pieces(s.text, ja, memo) if k in whole else [s.text]
        sizes = [sum(ch.isalnum() for ch in p) for p in pieces]
        total = sum(sizes)

        if not total:
            sizes, total = [1] * len(pieces), len(pieces)

        at = 0

        for n in sizes:
            out.append((k, at / total, (at + n) / total))
            at += n

    return out


_SPLITS: dict = {"at": None, "kept": None, "memo": {}}
_MOST_SPLITS = 20_000


def _split_memo() -> dict:
    """The syllable rule's answers so far, (word, japanese) -> pieces: asked
    for every line on every layout, and the same words come round all song
    long. Forgotten when a kept or held split changes what it answers."""
    from .. import keys as K, syllables as SY
    from ..splits import shared_splits as SH

    got = K.config()
    at = (repr(SY._HELD), repr(SY._CHOSEN), SH.version(),
          bool(got.get("split_shared", True)))
    kept = (got.get("splits"), got.get("also_splits"))

    if (_SPLITS["at"] != at or _SPLITS["kept"] != kept
            or len(_SPLITS["memo"]) > _MOST_SPLITS):
        _SPLITS["at"], _SPLITS["memo"] = at, {}

    _SPLITS["kept"] = kept          # the same ones: found equal by identity

    return _SPLITS["memo"]


def sung(doc: Doc, ln) -> int:
    """How many syllables a line's lead is sung in (see _units)."""
    return _count(ln.lead, japanese(doc), _split_memo())


def _counts(doc: Doc) -> list:
    """`sung` of every line; kept as _line_keys is, and not to be changed."""
    ja, memo = japanese(doc), _split_memo()
    got = _LAST["counts"]

    if (got is None or got[0] is not doc or got[1] != SHAPE[0]
            or got[2] != ja or got[3] is not memo):
        got = _LAST["counts"] = (
            doc, SHAPE[0], ja, memo,
            [_count(ln.lead, ja, memo) for ln in doc.lines])

    return got[4]


def _when(g: Group, u: tuple, end: bool) -> float | None:
    """When a sung syllable (from _units) starts or ends, read off its chip."""
    s = g.syls[u[0]]

    if s.start is None:
        return None

    b = s.end if s.end is not None else s.start

    return s.start + (b - s.start) * (u[2] if end else u[1])


def _shared(a: tuple, b: tuple) -> float:
    """How much of two lines' words are the same ones, 0 to 1, any order."""
    if not a or not b:
        return 0.0

    from collections import Counter

    return sum((Counter(a) & Counter(b)).values()) / max(len(a), len(b))


def blocks(part: tuple) -> list:
    """A group's blocks of lines, sung alike: one for a group of repeats,
    one for each stretch of lines sung alike (LIKE between them). The first
    is the one picked -- a chorus, where lines are sung like the chorus."""
    out, cur = [], []

    for key in part:
        if key == LIKE:
            out.append(tuple(cur))

            cur = []
        else:
            cur.append(key)

    out.append(tuple(cur))
    return out


def _joined(bs: list) -> tuple:
    out: tuple = ()

    for n, b in enumerate(bs):
        out += ((LIKE,) if n else ()) + tuple(b)

    return out


def _shape(doc: Doc, keys: tuple, counts: list) -> list:
    """The syllable counts each line of `keys` is sung in, from every line
    of the song that sings its words."""
    want: dict = {k: set() for k in keys}

    for i, mine in enumerate(_line_keys(doc)):
        got = want.get(mine)

        if got is not None:
            got.add(counts[i])

    return [want[k] for k in keys]


def _shape_of(doc: Doc, bs: list, counts: list, keys: list) -> list:
    """_shape over every block of a group at once: the counts each line of
    it is sung in, line for line, whichever of them is sung."""
    want: dict = {}

    for block in bs:
        for o, k in enumerate(block):
            want.setdefault(k, set()).add(o)

    shape = [set() for _ in range(max((len(x) for x in bs), default=0))]

    for i, mine in enumerate(keys):
        for o in want.get(mine, ()):
            shape[o].add(counts[i])

    return shape


def _reach(doc: Doc, keys: tuple, at: int, shape: list, counts: list,
           free: set | None = None) -> int:
    """How many of the group's lines, from its first, are sung from line `at`:
    by words, or by syllable shape; a last line by shape keeps half the
    words."""
    n, lines = 0, _line_keys(doc)

    while (n < len(keys) and at + n < len(lines)
           and (free is None or at + n in free)):
        mine = lines[at + n]

        if mine != keys[n] and (n == 0 or not any(mine) or n >= len(shape)
                                or counts[at + n] not in shape[n]):
            break

        n += 1

    while n > 1:
        mine = lines[at + n - 1]

        if mine == keys[n - 1] or _shared(mine, keys[n - 1]) >= 0.5:
            break

        n -= 1

    return n


def block_runs(doc: Doc) -> list:
    """part_runs, each with the block it is a run of: (part, block, first
    line, how many lines)."""
    if not doc.parts:
        return []

    keys = _line_keys(doc)
    counts = _counts(doc)
    found = []

    for n, part in enumerate(doc.parts):
        bs = blocks(part)
        shape = _shape_of(doc, bs, counts, keys)
        seen = set()

        for b, block in enumerate(bs):
            if not block or block in seen:
                continue

            seen.add(block)

            least = min(2, len(block))

            for at in range(len(keys)):
                if keys[at] != block[0]:
                    continue

                got = _reach(doc, block, at, shape, counts)

                if got >= least:
                    found.append((n, b, at, got))

    found.sort(key=lambda x: (-x[3], x[2], x[0]))

    taken: set = set()
    out = []

    for n, b, at, got in found:
        span = set(range(at, at + got))

        if span & taken:
            continue

        taken |= span
        out.append((n, b, at, got))

    return sorted(out, key=lambda x: x[2])


def part_runs(doc: Doc) -> list:
    """Every place a group is sung as (part, first line, count): from its first
    line, at least two lines, longest runs first, no line in two."""
    return [(n, at, got) for n, _b, at, got in block_runs(doc)]


def by_syllables(doc: Doc, runs: list | None = None,
                 groups: set | None = None) -> set:
    """The lines of every run (of `groups`, where given) that do not sing
    the words of their group's first block: grouped because they are sung
    in as many syllables. `runs` from block_runs, if in hand."""
    runs = block_runs(doc) if runs is None else runs

    if not runs:
        return set()

    out, keys = set(), _line_keys(doc)

    for n, _bl, at, got in runs:
        if groups is not None and n not in groups:
            continue

        first = blocks(doc.parts[n])[0]

        for o in range(got):
            if o >= len(first) or keys[at + o] != first[o]:
                out.add(at + o)

    return out


def _syl_note(doc: Doc, groups: set) -> str:
    """What of `groups` was grouped by its syllables, said after the rest."""
    got = sorted(by_syllables(doc, groups=groups))

    if not got:
        return ""

    return (f" — line{'s' * (len(got) > 1)} "
            + ", ".join(str(i + 1) for i in got)
            + " by syllables: other words, as many of them sung")


def run_at(doc: Doc, idx: int) -> tuple | None:
    """The (part, first line, length) run line idx is in, if any."""
    return next((r for r in part_runs(doc) if r[1] <= idx < r[1] + r[2]), None)


def _sung_at(doc: Doc, src: tuple, size: int, counts: list) -> list:
    """Every line the first `size` lines of block `src` are sung from, by
    its words -- in a run of its own group or of another's."""
    if len(src) < size:
        return []

    shape, keys = _shape(doc, src, counts), _line_keys(doc)

    return [q for q in range(len(doc.lines) - size + 1)
            if keys[q] == src[0]
            and _reach(doc, src, q, shape, counts) >= size]


def part_source(doc: Doc, n: int, at: int, size: int) -> int | None:
    """Where to copy a run of group n at line `at`, `size` lines long, from: a
    timed run of the same group, nearest before first, then after."""

    def timed(q: int) -> bool:
        return all(_full(doc.lines[q + o]) for o in range(size))

    ok = {q for m, q, got in part_runs(doc)
          if m == n and q != at and got >= size and timed(q)}
    part = doc.parts[n] if 0 <= n < len(doc.parts) else ()

    if LIKE in part:
        counts = _counts(doc)

        for block in blocks(part):
            ok |= {q for q in _sung_at(doc, block, size, counts)
                   if (q + size <= at or q >= at + size) and timed(q)}

    before = sorted(q for q in ok if q < at)

    if before:
        return before[-1]

    return min(ok) if ok else None


def make_part(doc: Doc, lines: list) -> str | None:
    """Group lines -- the first to the last of them, and all in between."""
    if not lines:
        return None

    a, b = min(lines), max(lines)

    if not (0 <= a and b < len(doc.lines)):
        return None

    keys = tuple(line_key(doc.lines[i]) for i in range(a, b + 1))

    if not all(any(k) for k in keys):
        return None

    if keys in doc.parts:
        return None

    doc.parts.append(keys)

    runs = [r for r in part_runs(doc) if r[0] == len(doc.parts) - 1]
    again = [r for r in runs if r[1] != a]
    span = f"line {a + 1}" if a == b else f"lines {a + 1}–{b + 1}"

    if not again:
        return f"grouped {span} — it is not sung anywhere else yet"

    return (f"grouped {span} — sung again {len(again)} time(s), from line"
            f"{'s' if len(again) > 1 else ''} "
            + ", ".join(str(r[1] + 1) for r in again)
            + _syl_note(doc, {len(doc.parts) - 1}))


# --------------------------------------------- lines sung like others
def _lines(a: int, size: int) -> str:
    return f"line {a + 1}" if size == 1 else f"lines {a + 1}–{a + size}"


def _repeated(doc: Doc, block: tuple, counts: list) -> bool:
    """A block sung by its own words in two places at least: a chorus, a
    group of repeats in its own right."""
    return len(_sung_at(doc, block, min(2, len(block)), counts)) >= 2


def _settle(doc: Doc, groups: list, touched: set) -> None:
    """doc.parts from `groups` (each a list of blocks, None for one taken
    out). A touched group left with one block keeps it only where that
    block is a chorus -- it was there for the lines sung like it otherwise
    -- and one left with none goes."""
    counts = _counts(doc)
    out = []

    for n, bs in enumerate(groups):
        bs = list(dict.fromkeys(x for x in bs if x))

        if not bs:
            continue

        if n in touched and len(bs) == 1 and not _repeated(doc, bs[0], counts):
            continue

        out.append(_joined(bs))

    doc.parts[:] = out


def alike_blocked(doc: Doc, lines: list, runs: list | None = None) -> str | None:
    """Why lines cannot be picked as sung like others, whoever with: one of
    them is in the middle of a group's run. A run that STARTS at their first
    line is theirs -- picking them adds to its group -- and lines sung like
    others that they cover are taken over by them."""
    a, b = min(lines), max(lines)
    size = b - a + 1
    runs = block_runs(doc) if runs is None else runs

    for n, _bl, at, got in runs:
        if at > b or at + got <= a:
            continue

        like = LIKE in doc.parts[n]

        if at == a and (got >= size or like):
            continue

        if like and a <= at and at + got - 1 <= b:
            continue

        if at == a:
            return (f"the group here is only {_lines(at, got)} long — pick "
                    "those, or ungroup it first")

        i = max(a, at)

        return (f"line {i + 1} is in the middle of a group "
                f"({_lines(at, got)}) — pick from its first line, or "
                "ungroup it first")

    return None


def alike_why(doc: Doc, lines: list, q: int, counts: list | None = None,
              runs: list | None = None) -> str | None:
    """Why the lines from the first of `lines` to the last cannot be sung
    like the as many lines from q -- None where they can. Each line must be
    sung in as many syllables as its partner, the two stretches must not
    overlap, and they must not sing all the same words (that is a repeat,
    and Group's). Neither may start in the middle of a group (alike_blocked);
    q's lines may be inside a chorus, where they have it to copy from."""
    if not lines:
        return "no lines picked"

    a, b = min(lines), max(lines)
    size = b - a + 1

    if not (0 <= a and b < len(doc.lines)):
        return "no such lines"

    if not 0 <= q or q + size > len(doc.lines):
        return f"there are not {size} lines from line {q + 1} on"

    if a < q + size and q <= b:
        return ("those are the lines being paired" if q == a else
                f"{_lines(q, size)} overlap{'s' * (size == 1)} "
                f"{_lines(a, size)}")

    keys = _line_keys(doc)
    mine, theirs = keys[a:b + 1], keys[q:q + size]

    if not all(any(k) for k in mine + theirs):
        return "a line with no words in it cannot be sung like anything"

    if theirs == mine:
        return (f"{_lines(q, size)} sing{'s' * (size == 1)} the same words "
                "— that is a repeat: Group them instead")

    counts = _counts(doc) if counts is None else counts

    for o in range(size):
        if counts[a + o] != counts[q + o]:
            return (f"line {q + o + 1} is sung in {counts[q + o]} "
                    f"syllables, line {a + o + 1} in {counts[a + o]}")

    groups = [blocks(p) for p in doc.parts]
    like = [LIKE in p for p in doc.parts]
    mine = _owner(groups, like, tuple(mine))

    if mine is not None and mine == _owner(groups, like, tuple(theirs)):
        return (f"{_lines(q, size)} {'is' if size == 1 else 'are'} sung "
                f"alike with {_lines(a, size)} already — Ungroup on "
                f"{'it' if size == 1 else 'them'} takes "
                f"{'it' if size == 1 else 'them'} out")

    runs = block_runs(doc) if runs is None else runs

    for n, _bl, at, got in runs:
        if LIKE in doc.parts[n] and at < q < at + got:
            return (f"line {q + 1} is in the middle of {_lines(at, got)}, "
                    f"sung like others — click line {at + 1}")

    return alike_blocked(doc, lines, runs)


def alike_candidates(doc: Doc, lines: list) -> list:
    """Every q the lines could be sung like (alike_why), timed blocks first,
    then by nearness -- before the lines, then after them."""
    if not lines:
        return []

    a, b = min(lines), max(lines)
    size = b - a + 1
    counts, runs = _counts(doc), block_runs(doc)
    out = [q for q in range(len(doc.lines) - size + 1)
           if alike_why(doc, lines, q, counts, runs) is None]

    return sorted(out, key=lambda q: (
        not all(_full(doc.lines[q + o]) for o in range(size)),
        q > a, abs(q - a)))


def _owner(groups: list, like: list, keys: tuple) -> int | None:
    """The group lines singing `keys` belong to as lines sung alike: one
    with a block that starts with them, or a chorus that does."""
    for n, bs in enumerate(groups):
        if like[n] and any(x and x[:len(keys)] == keys for x in bs):
            return n

    for n, bs in enumerate(groups):
        if bs and bs[0] and bs[0][:len(keys)] == keys:
            return n

    return None


def _waiting(doc: Doc, at: int, size: int) -> bool:
    """A run with nothing timed in it but the first syllable of its first
    line -- one tap, waiting for the rest to follow it (as a tap on a run
    is answered in the editor)."""
    for o in range(size):
        for v, g in enumerate(doc.lines[at + o].groups()):
            for k, s in enumerate(g.syls):
                if s.timed != ((o, v, k) == (0, 0, 0)):
                    return False

    return True


def make_alike(doc: Doc, lines: list, q: int) -> str | None:
    """Make the lines from the first of `lines` to the last sung like as many
    lines from q, merging with existing alike groups."""
    if not lines:
        return None

    a, b = min(lines), max(lines)
    size = b - a + 1
    runs = block_runs(doc)

    if alike_why(doc, lines, q, None, runs) is not None:
        return None

    k_s = tuple(line_key(doc.lines[i]) for i in range(a, b + 1))
    k_q = tuple(line_key(doc.lines[q + o]) for o in range(size))
    groups = [list(blocks(p)) for p in doc.parts]
    like = [LIKE in p for p in doc.parts]
    counts = _counts(doc)

    def done(said: str, n: int) -> str:
        _settle(doc, groups, {n})
        return said + _fill_waiting(doc, a)

    # Carrying on a pairing: the stretches just before both, of one group.
    for n, bl, at, got in runs:
        if not like[n] or len(groups[n][bl]) != got:
            continue

        for n2, bl2, at2, got2 in runs:
            if n2 != n or bl2 == bl or len(groups[n][bl2]) != got2:
                continue

            if at + got == a and at2 + got2 == q and got2 == got:
                groups[n][bl] = groups[n][bl] + k_s
                groups[n][bl2] = groups[n][bl2] + k_q
            elif b + 1 == at and q + size == at2 and got2 == got:
                groups[n][bl] = k_s + groups[n][bl]
                groups[n][bl2] = k_q + groups[n][bl2]
            else:
                continue

            lo = min(a, at)

            return done(f"{_lines(lo, got + size)} sung like "
                        f"{_lines(min(q, at2), got + size)} — the pairing "
                        "grown", n)

    def owner(keys: tuple) -> int | None:
        return _owner(groups, like, keys)

    # Stretches sung like others that these lines cover: theirs now.
    took = [(n, bl) for n, bl, at, got in runs
            if like[n] and a <= at and at + got - 1 <= b
            and (at != a or got < size)]
    n_s = owner(k_s)

    if n_s is None and took:
        n_s = took[0][0]

    for n, bl in took:
        groups[n][bl] = None

    n_q = owner(k_q)

    def add(n: int, keys: tuple) -> None:
        if not any(x and x[:len(keys)] == keys for x in groups[n]):
            groups[n].append(keys)

    if n_s is None and n_q is None:
        groups.append([k_q, k_s])
        like.append(True)

        n = len(groups) - 1
    elif n_s is None:
        add(n_q, k_s)

        n = n_q
    elif n_q is None:
        add(n_s, k_q)

        n = n_s
    elif n_s == n_q:
        n = n_s
    else:
        # Two groups sung alike are one: into the chorus, where one is.
        n, gone = ((n_s, n_q) if any(x and _repeated(doc, x, counts)
                                     for x in groups[n_s][:1])
                   else (n_q, n_s))

        for x in groups[gone]:
            if x:
                add(n, x)

        groups[gone] = []

    key = groups[n][0]
    said = (f"{_lines(a, size)} sung like {_lines(q, size)} ("
            + "·".join(str(counts[i]) for i in range(a, b + 1))
            + " syllables)")

    _settle(doc, groups, {n})

    n = next((m for m, p in enumerate(doc.parts) if blocks(p)[0] == key),
             None)

    if n is not None:
        where = places(doc, n)

        if len(where) > 2:
            said += (f" — sung alike in {len(where)} places: "
                     + ", ".join(_lines(at, got) for at, got in where))

    return said + _fill_waiting(doc, a)


def places(doc: Doc, n: int) -> list:
    """Every (first line, how many) group n is sung at: its runs, and where
    lines sung alike are sung inside another group's run -- two lines of a
    chorus that a verse is sung like are still sung there."""
    got = {(r[1], r[2]) for r in part_runs(doc) if r[0] == n}

    if LIKE in doc.parts[n]:
        counts = _counts(doc)

        for block in blocks(doc.parts[n]):
            got |= {(q, len(block)) for q in _sung_at(doc, block, len(block),
                                                     counts)}

    out = []

    for at, size in sorted(got, key=lambda x: (x[0], -x[1])):
        if not out or at >= out[-1][0] + out[-1][1]:
            out.append((at, size))

    return out


def _fill_waiting(doc: Doc, at: int) -> str:
    """Every run of the group line `at` is in that has had its first
    syllable tapped and nothing else, timed from the rest of the group now
    -- said after what made it so."""
    run = run_at(doc, at)

    if run is None:
        return ""

    timed = []

    for n, first, got in part_runs(doc):
        if n == run[0] and _waiting(doc, first, got):
            said = fill_part(doc, first)

            if said:
                timed.append(_lines(first, got))

    if timed:
        return "; timed " + ", ".join(timed) + " from the others"

    if not any(all(_full(doc.lines[at + o]) for o in range(size))
               for at, size in places(doc, run[0])):
        return "; once one of them is timed, a tap on another's first " \
               "syllable times it"

    return "; a tap on a first syllable now times the rest of that line" \
           + ("s" if run[2] > 1 else "")


def _blocks(doc: Doc, keys: list, free: set) -> dict:
    """Every block of two or more lines sung again, as its keys -> where it
    starts, counting only lines in `free` and no line twice. Sung again from
    its first line's words, with any line after that sung in as many
    syllables (see _reach)."""
    found = {}
    n = len(keys)
    counts = _counts(doc)
    where: dict = {}            # each line key -> the lines that have it

    for i, k in enumerate(keys):
        if k:
            where.setdefault(k, []).append(i)

    work = 0

    for i in range(n):
        if i not in free or not keys[i]:
            continue

        same = where[keys[i]]

        for j in same[bisect.bisect_right(same, i):]:
            if j not in free:
                continue

            size = 0

            while (i + size < j and j + size < n and keys[i + size]
                   and keys[j + size]
                   and (keys[i + size] == keys[j + size]
                        or (size and counts[i + size] == counts[j + size]))
                   and i + size in free and j + size in free):
                size += 1

            work += size + 1
            if work > WORK:
                raise TooRepetitive(_too_many(where))

            while size > 1 and keys[i + size - 1] != keys[j + size - 1] and \
                    _shared(keys[i + size - 1], keys[j + size - 1]) < 0.5:
                size -= 1

            if size >= 2:
                found.setdefault(tuple(keys[i:i + size]), None)

    out = {}

    for block in found:
        shape = _shape(doc, block, counts)
        at, starts = 0, []

        # Only the lines that start like the block can start it.
        for p in where.get(block[0], ()):
            if p + len(block) > n:
                break

            if p < at:
                continue

            got = _reach(doc, block, p, shape, counts, free)

            work += got + 1
            if work > WORK:
                raise TooRepetitive(_too_many(where))

            if got >= len(block):
                starts.append(p)

                at = p + len(block)

        if len(starts) >= 2:
            out[block] = starts

    return out


# How much matching Lines ▸ Group may do, about 2s of it (2026-11-03: the
# slowest of 910 real songs took 0.13s, 400 copies of one line 1.3s; 5000
# copies would take most of an hour).
WORK = 10_000_000


class TooRepetitive(Exception):
    """auto_parts gave up: what it says is the reason, for the status line."""


def _too_many(where: dict) -> str:
    most = max(len(v) for v in where.values())

    return (f"too repetitive to group by itself — one line is sung "
            f"{most} times; group it by hand (Lines ▸ Group)")


def auto_parts(doc: Doc) -> str | None:
    """Lines ▸ Group for the whole song: every repeated block of two or more
    lines becomes a group, biggest saving first; hand groups kept."""
    keys = _line_keys(doc)
    free = set(range(len(keys)))

    for _n, at, got in part_runs(doc):
        free -= set(range(at, at + got))

    made, new = [], set()
    had = len(doc.parts)

    while True:
        try:
            found = _blocks(doc, keys, free)
        except TooRepetitive:
            del doc.parts[had:]         # all or nothing
            raise

        if not found:
            break

        block, starts = max(found.items(),
                            key=lambda kv: (len(kv[0]) * (len(kv[1]) - 1),
                                            len(kv[0]), -kv[1][0]))

        if block not in doc.parts:
            doc.parts.append(block)
            new.add(len(doc.parts) - 1)
            made.append((starts[0], len(block), len(starts)))

        for at in starts:
            free -= set(range(at, at + len(block)))

    if not made:
        return None

    made.sort()
    return (f"grouped {len(made)} repeated part{'s' * (len(made) != 1)}: "
            + "; ".join(f"lines {a + 1}–{a + n} ×{k}" for a, n, k in made)
            + _syl_note(doc, new))


def sections(doc: Doc, most: int = 0) -> list:
    """The song cut into sections, in order: (first line, how many, group or
    None). A section is a run of a group -- a chorus where it is sung -- or
    the lines between two of them (a verse, a bridge). Those are cut further
    where the singer changes, when both sides keep two lines, and into even
    pieces of at most `most` lines when given, so a song with nothing sung
    twice can still be shared out."""
    out = []
    runs = part_runs(doc)
    at = 0

    def loose(a: int, b: int) -> None:
        cuts = [a]

        for i in range(a + 2, b - 1):
            if doc.lines[i].agent != doc.lines[i - 1].agent and i - cuts[-1] >= 2:
                cuts.append(i)

        cuts.append(b)
        for x, y in zip(cuts, cuts[1:]):
            size = y - x
            pieces = max(1, -(-size // most)) if most else 1

            for k in range(pieces):
                lo = x + size * k // pieces
                hi = x + size * (k + 1) // pieces

                if hi > lo:
                    out.append((lo, hi - lo, None))

    for n, first, got in runs:
        if first > at:
            loose(at, first)

        out.append((first, got, n))

        at = first + got

    if at < len(doc.lines):
        loose(at, len(doc.lines))

    return out


def share_out(doc: Doc, people: list, most: int = 0) -> dict:
    """Sections shared between `people` (in the order given, the first
    taking ties): person -> line numbers. Every place a group is sung goes
    to ONE person, since timing it once times them all; it weighs as its
    first run plus a quarter of each repeat, for the checking. The heaviest
    goes first, each to whoever has least so far."""
    if not people:
        return {}

    if not most:
        # About two pieces each, rounded down: rounded up, the last piece
        # comes out short and one person is left with half a share.
        most = max(3, len(doc.lines) // (2 * len(people)))

    units: dict = {}

    for first, size, n in sections(doc, most):
        key = ("g", n) if n is not None else ("s", first)

        units.setdefault(key, []).append(range(first, first + size))

    load = {p: 0.0 for p in people}
    got: dict = {p: [] for p in people}

    def weight(runs):
        return len(runs[0]) + 0.25 * sum(len(r) for r in runs[1:])

    for key, runs in sorted(units.items(),
                            key=lambda kv: (-weight(kv[1]), kv[1][0].start)):
        who = min(people, key=lambda p: (load[p], people.index(p)))

        load[who] += weight(runs)
        for r in runs:
            got[who].extend(r)

    return {p: sorted(v) for p, v in got.items()}


def drop_parts(doc: Doc, lines: list) -> str | None:
    """Ungroup whatever group any of these lines is a run of -- or, on
    lines sung alike, just those lines: the rest of them stay together."""
    hit = {(n, bl) for n, bl, at, got in block_runs(doc)
           if any(at <= i < at + got for i in lines)}

    if not hit:
        return None

    whole = {n for n, bl in hit if LIKE not in doc.parts[n]}
    alike = {(n, bl) for n, bl in hit if n not in whole}
    groups = [list(blocks(p)) for p in doc.parts]

    for n in whole:
        groups[n] = []

    for n, bl in alike:
        groups[n][bl] = None

    _settle(doc, groups, {n for n, _bl in alike})
    if not whole:
        return (f"took {len(alike)} stretch{'es' * (len(alike) > 1)} of "
                "lines sung like others out of their group")

    return f"ungrouped {len(whole)} group(s)"


def fill_part(doc: Doc, idx: int) -> str | None:
    """Time a whole run of a group from one syllable in it, with one shift for
    the run; lines that cannot be cut alike are named and left."""
    run = run_at(doc, idx)

    if run is None:
        return None

    n, at, size = run
    q = part_source(doc, n, at, size)

    if q is None:
        return None

    first = next((o for o in range(size)
                  if any(s.timed for s in doc.lines[at + o].lead.syls)), None)

    if first is None:
        return None

    anchor = _anchor(doc.lines[at + first].lead)

    if not _cut_like(doc, at + first, q + first):
        return None

    other = line_key(doc.lines[at + first]) != line_key(doc.lines[q + first])
    delta = _delta(doc, q + first, anchor,
                   doc.lines[at + first].lead if other else None)
    kept, sung = [], []

    for o in range(size):
        if o != first and not _cut_like(doc, at + o, q + o):
            kept.append(at + o + 1)
            continue

        if line_key(doc.lines[at + o]) != line_key(doc.lines[q + o]):
            sung.append(at + o + 1)

        _copy_times(doc, at + o, q + o, delta)

    def span(a: int) -> str:
        return (f"line {a + 1}" if size == 1
                else f"lines {a + 1}–{a + size}")

    said = (f"{span(at)} timed {'as one ' * (size > 1)}from {span(q)}, "
            f"{delta:+.2f}s on")

    if sung:
        said += (" — by syllables, other words: line"
                 f"{'s' if len(sung) > 1 else ''} "
                 + ", ".join(map(str, sung)))

    if kept:
        said += (" — left as they were, cut differently: line"
                 f"{'s' if len(kept) > 1 else ''} "
                 + ", ".join(map(str, kept)))

    return said
