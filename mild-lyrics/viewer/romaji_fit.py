"""A romanisation laid under the words it reads, on their times."""

from __future__ import annotations

from difflib import SequenceMatcher

import lyric_doc as SL
import review as RV
from words import genius_roman as GR


def render_pieces(ln: dict) -> list[tuple]:
    """Timed fragments to lay out and fill for one line; line-level text is
    split into words with interpolated times."""
    if ln["syls"]:
        return ln["syls"]

    words = ln["text"].split()
    s, e = ln["start"], ln["end"]

    if not words:
        return [(s, e, ln["text"], False)]

    if s is None or e is None or e <= s:
        return [(s, e, w, False) for w in words]

    total = sum(len(w) for w in words) or 1
    out, t = [], s

    for i, w in enumerate(words):
        end = e if i == len(words) - 1 else t + (e - s) * len(w) / total

        out.append((t, end, w, False))

        t = end

    return out


DASHES = "-\u2010\u2011\u2012\u2013\u2014"

DRIFT = 2.0     # a merged run may stray DRIFT x tol from one sweep (docs/notes)
PACE = 0.25     # the syllable length the setting's ms are meant at (docs/notes)
PACE_MOST = 2.0 # slower syllables get up to this much more of it


def _flat_group(run: list[tuple], i: int, j: int, tol: float) -> float | None:
    """How far run[i..j]'s corners stray from one sweep giving each syllable
    an equal share of the time; the worst error in seconds, or None past `tol`
    (widened for syllables slower than PACE)."""
    s, e = run[i][0], run[j][1]
    span = e - s

    if span <= 0:
        return None

    share = span / (j - i + 1)

    tol *= min(PACE_MOST, max(1.0, share / PACE))

    worst = 0.0

    for k in range(i, j + 1):
        a, b = run[k][0], run[k][1]

        if b < a:
            return None

        at = s + share * (k - i)

        for t, want in ((a, at), (b, at + share)):
            err = abs(t - want)

            if err > tol:
                return None

            worst = max(worst, err)

    return worst


GAP_EPS = 0.0005  # float noise, not a break: TTML times are whole ms


def _join_flat(run: list[tuple], tol: float) -> list[tuple]:
    """One word's syllables with the flat splits taken out, each split judged
    against its two neighbours; a merged run may stray DRIFT x tol from one
    even sweep. Spelled-out and markless seams kept, and so is any seam with
    a break between its syllables."""
    n = len(run)

    if n < 2:
        return run

    if any(y[0] is None or y[1] is None for y in run):
        return run

    cores = [y[2].strip() for y in run]

    if not sum(len(c) for c in cores):
        return run

    walls = {k for k, (a, b) in enumerate(zip(cores, cores[1:]))
             if (a and a[-1] in DASHES) or (b and b[0] in DASHES)
             or not any(c.isalnum() for c in a)
             or not any(c.isalnum() for c in b)
             or any(c.isspace() for c in run[k][2])
             or any(c.isspace() for c in run[k + 1][2].rstrip())}

    walls |= {k for k in range(n - 1) if run[k + 1][0] - run[k][1] > GAP_EPS}
    walls |= {k for k in range(n - 1) if _flat_group(run, k, k + 1, tol) is None}

    best: list = [(0, 0.0, 0)] + [None] * n

    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            if i < j - 1 and i in walls:
                break

            if i == j - 1:
                err = 0.0
            else:
                err = _flat_group(run, i, j - 1, DRIFT * tol)

                if err is None:
                    continue

            prev = best[i]
            cand = (prev[0] + 1, max(prev[1], err), i)

            if best[j] is None or cand[:2] < best[j][:2]:
                best[j] = cand

    groups, j = [], n

    while j:
        i = best[j][2]

        groups.append((i, j - 1))

        j = i

    out: list[tuple] = []

    for i, j in reversed(groups):
        if i == j:
            out.append(run[i])
        else:
            out.append((run[i][0], run[j][1],
                        "".join(y[2] for y in run[i:j + 1]), run[j][3]))

    return out


def merge_flat_splits(pieces: list[tuple], tol: float) -> list[tuple]:
    """Fragments with uninformative splits merged per word (see _join_flat);
    the same list when the setting is off."""
    if tol <= 0 or not pieces:
        return pieces

    out: list[tuple] = []
    run: list[tuple] = []

    for y in pieces:
        run.append(y)
        if not y[3]:
            out.extend(_join_flat(run, tol))

            run = []

    if run:
        out.extend(_join_flat(run, tol))

    return out


def _pieces_text(pieces) -> str:
    """Timed pieces back into the words they spell."""
    return "".join(t + ("" if part else " ") for _s, _e, t, part in pieces).strip()


def put_roman(ln: dict, text: str, pieces: list) -> None:
    """Draw a line with this reading. Its own is kept in "roman_file" for the next
    build_lines: the dict is the song's, and a fix taken off must leave nothing."""
    ln.setdefault("roman_file", ln.get("text_roman") or "")

    ln["text_roman"], ln["pieces_roman"] = text, pieces


def _owners(words: list, base: list, theirs: str, gword: list, syl: list, at: list,
            abjad: bool) -> list[int | None]:
    """Which syllable each of the text's letters is sung in: its match's, and for a letter
    without one that of a neighbour."""
    owner: list[int | None] = [syl[p] if p is not None else None for p in at]
    claimed = {o for o in owner if o is not None}
    c0 = 0

    for w in range(len(words)):
        n = gword.count(w)
        span = range(c0, c0 + n)
        got = [owner[c] for c in span if owner[c] is not None]

        if got:
            head = got[0] - 1 if got[0] - 1 >= 0 and got[0] - 1 not in claimed \
                and (c0 == 0 or (owner[c0 - 1] or -1) < got[0] - 1) else got[0]
            tail = got[-1] + 1 if got[-1] + 1 < len(base) \
                and got[-1] + 1 not in claimed else got[-1]

            for c in span:
                if owner[c] is not None:
                    break

                owner[c] = head

            for c in reversed(span):
                if owner[c] is not None:
                    break

                owner[c] = tail

        c0 += n

    # Letters only Genius has, between two syllables of one word: a vowel,
    # the first of a doubled consonant or an ん close the syllable before
    # (tou|kyou, hak|ka); any other consonant opens the next (Ki|dzui).
    c = 0

    while not abjad and c < len(owner):
        if owner[c] is not None or not c:
            c += 1
            continue

        j = c

        while j < len(owner) and owner[j] is None:
            j += 1

        if (j < len(owner) and owner[c - 1] is not None
                and owner[c - 1] != owner[j] and gword[c - 1] == gword[j]):
            add, nxt = theirs[c:j], theirs[j]
            keep = (any(ch in "aeiou" for ch in add) or add[-1] == nxt
                    or (add == "n" and nxt not in "aeiouy")
                    or (add == "t" and theirs[j:j + 2] == "ch"))

            for d in range(c, j):
                owner[d] = owner[c - 1] if keep else owner[j]

        c = j

    last = None

    for c in range(len(owner)):
        if owner[c] is None:
            owner[c] = last
        else:
            last = owner[c]

    nxt = None

    for c in range(len(owner) - 1, -1, -1):
        if owner[c] is None:
            owner[c] = nxt
        else:
            nxt = owner[c]

    return owner


def _cut_words(words: list, base: list, theirs: str, mine: str, gword: list, gchar: list,
               syl: list, at: list, owner: list, anchored: set) -> list[list]:
    """The words as [word number, letters, syllable], cut where the syllable changes.
    Two texts too unlike to match go by their place in the line, and count as anchored."""
    whole = GR.similar(theirs, mine) < 0.6
    atoms = []
    c = 0

    for w, word in enumerate(words):
        n = gword.count(w)

        if not n:
            atoms.append([w, word, None])
            continue

        cuts = []

        if whole:
            mid = (c + n / 2) / len(theirs)

            atoms.append([w, word, syl[min(len(syl) - 1, int(mid * len(syl)))]])
            anchored.add(w)
            c += n
            continue

        for d in range(n):
            if d and owner[c + d] != owner[c + d - 1]:
                cuts.append(d)

        hits = sum(1 for x in range(c, c + n) if at[x] is not None)

        if cuts and hits < 3 and hits * 2 < n:
            first = owner[c]
            others = {syl[at[x]] for x in range(len(at))
                      if at[x] is not None and gword[x] != w}
            span = [first] if first is not None else []

            while (span and span[-1] + 1 < len(base)
                   and span[-1] + 1 not in others
                   and sum(len(GR.key(base[k][2])) for k in span) < n):
                span.append(span[-1] + 1)

            if len(span) > 1:
                sizes = [max(1, len(GR.key(base[k][2]))) for k in span]
                tot, acc, d = sum(sizes), 0, 0

                for k, size in zip(span, sizes):
                    acc += size

                    upto = round(n * acc / tot)

                    while d < upto:
                        owner[c + d] = k

                        d += 1

                cuts = [x for x in range(1, n) if owner[c + x] != owner[c + x - 1]]
            else:
                cuts = []

        starts = [0] + cuts

        for j, d in enumerate(starts):
            lo = gchar[c + d] if d else 0
            hi = gchar[c + starts[j + 1]] if j + 1 < len(starts) else len(word)
            frag = word[lo:hi]

            if frag:
                atoms.append([w, frag, owner[c + d]])

        c += n

    return atoms


def _time_atoms(atoms: list, base: list, anchored: set) -> list[list]:
    """[start, end, word number, letters, syllable] of each: those of one syllable share
    its time by their length, and a word with no matched letter has none."""
    out = []
    i = 0

    while i < len(atoms):
        j = i

        while (j + 1 < len(atoms) and atoms[j + 1][2] is not None
               and atoms[j + 1][2] == atoms[i][2]):
            j += 1

        run = atoms[i:j + 1]
        k = run[0][2]
        s, e = (base[k][0], base[k][1]) if k is not None else (None, None)

        if e is not None and s is not None and e < s:
            e = s

        timed_here = [a for a in run if a[0] in anchored]

        if len(timed_here) > 1 and s is not None and e is not None and e > s:
            total = sum(len(a[1]) for a in timed_here) or 1
            t = s
            left = len(timed_here)

            for a in run:
                if a[0] not in anchored:
                    out.append([None, None, a[0], a[1], k])
                    continue

                left -= 1

                nx = e if not left else t + (e - s) * len(a[1]) / total

                out.append([t, nx, a[0], a[1], k])

                t = nx
        else:
            for a in run:
                if a[0] in anchored:
                    out.append([s, e, a[0], a[1], k])
                else:
                    out.append([None, None, a[0], a[1], k])

        i = j + 1

    return out


def _fill_free(out: list, base: list, anchored: set) -> None:
    """Words with no matched letter take the syllables nobody took between their
    neighbours', in place."""
    used = {o[4] for o in out if o[2] in anchored and o[4] is not None}
    i = 0

    while i < len(out):
        if out[i][2] in anchored:
            i += 1
            continue

        j = i

        while j + 1 < len(out) and out[j + 1][2] not in anchored:
            j += 1

        lo = max((o[4] for o in out[:i] if o[2] in anchored and o[4] is not None),
                 default=-1)
        hi = min((o[4] for o in out[j + 1:] if o[2] in anchored and o[4] is not None),
                 default=len(base))
        free = [x for x in range(lo + 1, hi) if x not in used]

        if free and all(base[x][0] is not None and base[x][1] is not None
                        for x in free):
            run = out[i:j + 1]
            letters = [(n, ch) for n, o in enumerate(run) for ch in o[3]]
            sizes = [max(1, len(GR.key(base[x][2]))) for x in free]
            tot, acc, cut = sum(sizes), 0, []

            for x, size in zip(free, sizes):
                acc += size
                cut.append((round(len(letters) * acc / tot), x))

            at_syl, c_i = [], 0

            for L_i in range(len(letters)):
                while c_i < len(cut) - 1 and L_i >= cut[c_i][0]:
                    c_i += 1

                at_syl.append(cut[c_i][1])

            pieces = []

            for (n, ch), x in zip(letters, at_syl):
                if pieces and pieces[-1][0] == n and pieces[-1][1] == x:
                    pieces[-1][2] += ch
                else:
                    pieces.append([n, x, ch])

            fresh = []

            for x in free:
                here = [p_ for p_ in pieces if p_[1] == x]
                s0, e0 = base[x][0], base[x][1]
                tot_h = sum(len(p_[2]) for p_ in here) or 1
                t = s0

                for m, (n, _x, txt) in enumerate(here):
                    nx = e0 if m == len(here) - 1 else t + (e0 - s0) * len(txt) / tot_h

                    fresh.append([t, nx, run[n][2], txt, x])

                    t = nx

            out[i:j + 1] = fresh

            anchored |= {o[2] for o in run}

            j = i + len(fresh) - 1

        i = j + 1


def retime_roman(ln: dict, text: str, _thin: bool | None = None) -> list[tuple]:
    """Hang a replacement romanisation on the line's syllable timings, cut
    letter by letter where the syllable changes."""
    words = text.split()
    base = ln.get("syls_roman") or ln.get("syls") or []
    syls = ln.get("syls") or []

    if (ln.get("syls_roman") and len(syls) == len(base)
            and SL.CJK.search(str(ln.get("text") or ""))):
        # Read again where Genius says the dictionary guessed wrong (相 ai,
        # not sou), so there is a right guide to line its letters up with.
        fit = SL.fit_readings([y[2] for y in syls], [b[2] for b in base], text)
        base = [(b[0], b[1], r, b[3]) for b, r in zip(base, fit)]

    blank = {"syls": [], "text": text, "start": ln["start"], "end": ln["end"]}

    if not words or not base:
        return render_pieces(blank)

    aside = GR.asides(words, str(ln.get("text") or ""),
                      " ".join(t for _s, _e, t, _p in base))

    if _thin is None:
        if SL.script_of(str(ln.get("text") or "")) not in ("ar", "he"):
            return retime_roman(ln, text, False)

        plain = retime_roman(ln, text, False)
        thinned = retime_roman(ln, text, True)
        untimed = lambda got: sum(1 for pc in got if pc[0] is None)

        return thinned if untimed(thinned) < untimed(plain) else plain

    abjad = _thin

    def thin(k, idx):
        if not abjad:
            return k, idx

        keep = [(ch, i) for ch, i in zip(k, idx) if ch not in "aeiou"]

        if not keep:
            return k, idx

        return "".join(ch for ch, _i in keep), [i for _ch, i in keep]

    def keyed(w, word):
        return ("", []) if w in aside else thin(*GR.key_map(word))

    theirs, gword, gchar = [], [], []

    for w, word in enumerate(words):
        k, idx = keyed(w, word)

        theirs.append(k)
        gword.extend([w] * len(k))
        gchar.extend(idx)

    theirs = "".join(theirs)
    mine, syl = [], []

    for i, b in enumerate(base):
        k = GR.key(b[2])
        k = thin(k, range(len(k)))[0]

        mine.append(k)
        syl.extend([i] * len(k))

    mine = "".join(mine)

    if not theirs or not mine:
        return render_pieces(blank)

    at: list[int | None] = [None] * len(theirs)

    for a, b, size in SequenceMatcher(None, theirs, mine, autojunk=False).get_matching_blocks():
        for d in range(size):
            at[a + d] = b + d

    anchored = {gword[c] for c in range(len(theirs)) if at[c] is not None}
    owner = _owners(words, base, theirs, gword, syl, at, abjad)
    atoms = _cut_words(words, base, theirs, mine, gword, gchar, syl, at, owner, anchored)
    out = _time_atoms(atoms, base, anchored)

    _fill_free(out, base, anchored)

    for i in range(1, len(out)):
        if out[i][0] is not None and out[i - 1][0] is not None and out[i][0] < out[i - 1][0]:
            out[i][0] = out[i - 1][0]
            out[i][1] = max(out[i][0], out[i][1] if out[i][1] is not None else out[i][0])

        if (out[i - 1][1] is not None and out[i][0] is not None
                and out[i - 1][1] > out[i][0]):
            out[i - 1][1] = max(out[i - 1][0], out[i][0])

    timed = {w for s, e, w, _, _ in out if s is not None} & anchored

    return [
        (s if w in timed else None, e if w in timed else None, txt,
         i + 1 < len(out) and out[i + 1][2] == w)
        for i, (s, e, w, txt, _) in enumerate(out)
    ]


def _level_of(chip, tab: str, level: str) -> str:
    """What the column marks one piece of the document with, by the review
    page's tab and `level` filters."""
    _marks, worst = chip.shows(tab)
    said = [m.level for m in _marks] + ([worst] if worst else [])

    if level:
        said = [x for x in said if x == level]

    for want in RV.LEVELS:
        if want in said:
            return want

    return ""


def _worst_told(rep, row, tab: str, level: str) -> str:
    """The heaviest thing the page would say about this line, under its filter."""
    for want in RV.LEVELS:
        if any(lv == want for lv, *_rest in rep.told(row, tab, level)):
            return want

    return ""


def prepare(lines: list[dict], min_gap: float, merge: float = 0.0) -> list[dict]:
    """Clamp open-ended lines and insert interlude markers. `merge` affects
    only the drawn pieces, never `syls`."""
    for i, ln in enumerate(lines):
        if ln["end"] is None and ln["start"] is not None:
            nxt = next(
                (l["start"] for l in lines[i + 1:]
                 if l["start"] is not None and l["start"] > ln["start"]), None
            )
            ln["end"] = nxt if nxt is not None else ln["start"] + 4.0

        ln["pieces"] = merge_flat_splits(render_pieces(ln), merge)
        ln["pieces_roman"] = ln.get("syls_roman") or (
            render_pieces({"syls": [], "text": ln["text_roman"],
                           "start": ln["start"], "end": ln["end"]})
            if ln.get("text_roman") else [])

    if min_gap <= 0 or not any(ln["start"] is not None for ln in lines):
        return lines

    out: list[dict] = []
    prev_end = 0.0

    for ln in lines:
        start = ln["start"]

        if start is not None and start - prev_end >= min_gap:
            out.append({
                "start": prev_end, "end": start, "text": "", "syls": [], "pieces": [],
                "opposite": bool(ln.get("opposite")),
                "background": False, "dots": True,
                "syls_roman": [], "pieces_roman": [],
            })

        out.append(ln)
        if ln["end"] is not None:
            prev_end = max(prev_end, ln["end"])
        elif start is not None:
            prev_end = max(prev_end, start)

    return out
