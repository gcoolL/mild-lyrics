"""The Learned split rule for English: every way to cut a word scored by its
pieces, so several can pass. No Qt, no packages; the weights are in
split_model.json. Notes: docs/notes/editor/splits/split_model.md."""

from __future__ import annotations

import functools
import heapq
import json
import math
import pathlib
import re
import unicodedata

LONGEST = 9                  # letters in one piece, a whole word aside
RATIO = 0.3                  # a way passes at this share of the best one's odds
LONGEST_WORD = 24
MOST = 4                     # ways kept for one word
_VOWELS = frozenset("aeiouy")
_PATH = pathlib.Path(__file__).with_suffix(".json")


def _plain(word: str) -> str:
    """The word as the features read it: lower case, accents off, letter for
    letter."""
    out = []

    for ch in word.lower():
        if ch in "\u2019\u2018":
            ch = "'"
        elif not ch.isascii():
            base = unicodedata.normalize("NFD", ch)[:1]
            ch = base if base.isascii() and base.isalpha() else ch

        out.append(ch)

    return "".join(out)


def _shape(text: str) -> str:
    return "".join("V" if c in _VOWELS else "'" if c == "'" else
                   c if c in "^$" else "C" for c in text)


def _is_word(text: str, known) -> bool:
    return len(text) > 1 and text in known


_PAIR = re.compile(r"(?:[bcdfgkpt]r|[bcfgkp]l)[aeiouy]")
_ENDS = frozenset(("ly", "less", "ness", "ful", "ment", "body", "ever"))
_STARTS = frozenset(("un", "dis", "mis", "out", "over", "under", "trans"))


def _joints(low: str, known) -> set:
    """Where two words, or a word and a full ending or prefix, meet:
    what+ever, close+ly, mis+informed."""
    n, out = len(low), set()

    for k in range(2, n - 1):
        a, b = low[:k], low[k:]

        if ((k > 2 and n - k > 2 and a in known and b in known)
                or (k > 2 and b in _ENDS and a in known)
                or (n - k > 3 and a in _STARTS and b in known)):
            out.add(k)

    return out - {k + 1 for k in out if low[k] == "s"}      # lip|stick, not lips|tick


# What a syllable can open with, where that is more than one consonant.
_OPENS = frozenset("""bl br ch chl chr ck ckl cl cr dr dw fl fr gh gl gn gr kh kl kn
kr kw ph phl phr pl pr q rh sc sch scl scr sh shr sk skl sl sm sn sp sph spl spr
sq st str sw th thr thw tr tw wh wr""".split())


def _barred(low: str) -> frozenset:
    """Seams inside one sound: qu|iet, e|urope, m|crae, kee|per's e|e."""
    return frozenset(c for c in range(1, len(low)) if (
        low[c - 2:c] == "qu" or low[c - 1:c + 1] in ("ck", "qu")
        and low[:c] != "mc") or (
        c == 1 and low[:2] in ("eu", "mc") and len(low) > 2) or (
        low[c - 1:c + 1] in ("ee", "oo") and low[:c] not in ("re", "pre", "de", "co", "zo")))


def context(word: str, sung: tuple, known=frozenset()) -> list:
    """The features of each seam 0..len(word) (the word's own ends are None).
    `known`: words, so a seam between two of them can be told (blue|print)."""
    n = len(word)
    low = _plain(word)
    pad = "^^^" + low + "$$$"
    sung = set(sung)
    joints = _joints(low, known)
    out: list = [None]

    for c in range(1, n):
        left, right = pad[c:c + 3], pad[c + 3:c + 6]
        rest = pad[c + 3:n + 3]
        f = ["b", f"L{left[2]}", f"R{right[0]}", f"m{left[2]}{right[0]}",
             f"l{left[1:]}", f"r{right[:2]}", f"x{left[1:]}.{right[0]}",
             f"y{left[2]}.{right[:2]}", f"z{left[1:]}.{right[:2]}",
             f"u{left}", f"v{right}",
             f"s{_shape(left)}{_shape(right)}",
             "S1" if c in sung else "S0",
             ("T" if c in sung else "F") + _shape(left[1:]) + _shape(right[:2])]
        before, after = _is_word(low[:c], known), _is_word(low[c:], known)

        if before:
            f.append(f"kb{min(c, 5)}")
            if n - c <= 4:
                f.append(f"kb.{low[c:]}")

        if after:
            f.append(f"ka{min(n - c, 5)}")
            if c <= 5:
                f.append(f"ka.{low[:c]}")

        if before and after:
            f.append(f"kk{min(c, 4)}{min(n - c, 4)}")
            f.append("kk")

        # A silent e: the seam before nose|bugs' "se" is not one.
        if (c + 1 < n and low[c - 1] in _VOWELS and low[c] not in _VOWELS
                and low[c + 1] == "e" and low[c + 2:c + 3] not in _VOWELS
                and not after):
            f.append("E" + (low[c + 2:] if n - c - 2 <= 4 else "+"))
            if _is_word(low[:c + 2], known):
                f.append("Ew" + ("k" if _is_word(low[c + 2:], known) else ""))

        if rest[:-3] == "ed" or rest[1:-3] == "ed":
            f.append("d" + rest[:-5] + ("t" if low[n - 3] in "td" else ""))

        if (low[c - 1] == "y" and low[c] in _VOWELS
                and low[c - 2:c - 1] not in _VOWELS):
            f.append("Y" + ("e" if c == n - 1 and low[c] == "e" else ""))   # hy|e|na, not bye

        # A stop and the l or r after it: a seam before them (pro|blem) or
        # between them (ug|ly).
        if c > 1 and _PAIR.match(low, c - 1) and low[c - 2] in _VOWELS:
            f.append("K|")
        elif low[c - 1] in _VOWELS and _PAIR.match(low, c):
            f.append("K<")

        if c in joints:
            f.append("J")
            f.append(f"J{min(c, 4)}{min(n - c, 4)}{'v' if low[c] in _VOWELS else ''}")
        elif c - 1 in joints or c + 1 in joints:
            f.append("X-" if c + 1 in joints else "X+")

        if len(rest) <= 5:
            f.append(f"e{rest}")

        if c <= 5:
            f.append(f"h{pad[3:c + 3]}")

        out.append(f)

    out.append(None)
    return out


def piece_features(word: str, i: int, j: int, ctx: list) -> list:
    """What the piece word[i:j] is scored by: the seam it ends on, its letters
    and its shape."""
    text = _plain(word)[i:j]
    n = len(word)
    whole = i == 0 and j == n
    f = [] if j == n else list(ctx[j])
    a = 0

    while a < len(text) and text[a] not in _VOWELS:
        a += 1

    b = len(text)

    while b > a and text[b - 1] not in _VOWELS:
        b -= 1

    groups = sum(1 for k, ch in enumerate(text) if ch in _VOWELS
                 and (k == 0 or text[k - 1] not in _VOWELS
                      or (k > 1 and text[k - 1] == "y" and text[k - 2] not in _VOWELS
                          and (ch != "e" or i + k < n - 1))))
    place = "w" if whole else "a" if i == 0 else "z" if j == n else "m"

    f.append(f"g{min(groups, 4)}{place}")
    f.append(f"n{min(len(text), 7)}")
    if groups == 2 and text[-1:] == "e":
        f.append(f"q{place}")

    if i and a > 1 and text[:a] not in _OPENS and "'" not in text:
        f.append("I")                           # fir|mly, cor|nrows

    if not whole:
        f.append(f"p{text}")
        f.append(f"p{text}.{place}")
        f.append(f"o{text[:a]}{'' if a == len(text) else '-'}{place}")
        f.append(f"c{text[b:]}{place}")

    return f


# An opening "hy", "cry", "fly" before a vowel: its y is a vowel, so a seam
# follows it (hy|e|na); "bye", "dyed" and "eyes" are one sound.
_OPEN_Y = re.compile(r"[^aeiouy']+y(?=[aeiou])(?!e(?:[sd]?$|bye))")


def ways_of(word: str, weights: dict, sung: tuple, ratio: float = RATIO,
            most: int = MOST, known=frozenset()) -> list[tuple[tuple, float]]:
    """[(cuts, chance)], the best first: every way whose odds are at least
    `ratio` of the best one's."""
    n = len(word)
    ctx = context(word, sung, known)
    get = weights.get
    opening = _OPEN_Y.match(_plain(word))
    seam = opening.end() if opening else 0
    barred = _barred(_plain(word))
    best: list = [[(0.0, ())]] + [[] for _ in range(n)]
    total = [0.0] + [-math.inf] * n

    for j in range(1, n + 1):
        found, sums = [], []

        if j in barred:
            continue

        for i in range(0, j):
            if (j - i > LONGEST and not (i == 0 and j == n)) or i < seam < j:
                continue

            s = sum(get(f, 0.0) for f in piece_features(word, i, j, ctx))

            sums.append(total[i] + s)
            for got, cuts in best[i]:
                found.append((got + s, cuts + (i,) if i else cuts))

        if not sums:
            continue

        top = max(sums)

        if top == -math.inf:
            continue

        total[j] = top + math.log(sum(math.exp(x - top) for x in sums))
        best[j] = heapq.nlargest(most, found)

    lead = best[n][0][0]

    return [(cuts, math.exp(s - total[n])) for s, cuts in best[n]
            if s - lead >= math.log(ratio)]


@functools.lru_cache(maxsize=1)
def _load() -> dict | None:
    try:
        got = json.loads(_PATH.read_text(encoding="utf-8"))

        return {"weights": got["weights"], "ratio": float(got["ratio"]),
                "words": got["words"], "known": frozenset(got["known"].split()),
                "more": frozenset(got.get("more", "").split()),
                "counted": {way.partition("/")[0].replace("|", ""): way.split("/")
                            for way in got.get("counted", "").split()}}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return None                     # the sung rule answers instead


# An e that is not sung: flames, gates, burned; but roses, faces, wanted.
_SILENT = re.compile(r"[^aeiouy]*(?<![szxcgl])(?<!sh)(?<!ch)es|[^aeiouy]*(?<![tdl])ed"
                     r"|[^aeiouyl']+e")


def _fair(low: str, cuts: tuple) -> bool:
    """Whether a way that is not the best is worth passing: every piece can be
    sung, so no fla|mes, x|xx or heart|beat'|s."""
    if not cuts:
        return True

    ends = (0,) + cuts + (len(low),)
    pieces = [low[a:b] for a, b in zip(ends, ends[1:])]

    for i, piece in enumerate(pieces):
        if not _VOWELS & set(piece) and not piece.endswith("n't") and not (
                0 < i < len(pieces) - 1 and pieces[i + 1][0] in "lr"):
            return False

    return not _SILENT.fullmatch(pieces[-1])


# A last i said on its own or run into the vowel after it (stu|di|o, stu|dio):
# both are right. Not after an r (glo|ri|a).
_GLIDE = re.compile(r"[^aeiouyr'][iy]\|(?:os?|as?|ons?|ans?|ac|um)$")


def passed(word: str, got: list) -> list:
    """The ways worth passing of those found, the best first, with the one
    that runs a last i into its vowel."""
    low = _plain(word)
    out = [cuts for i, cuts in enumerate(got) if not i or _fair(low, cuts)]
    top = out[0] if out else ()

    if len(top) > 1 and _GLIDE.search(low[:top[-1]] + "|" + low[top[-1]:]):
        if top[:-1] not in out:
            out.insert(1, top[:-1])

    return out[:MOST]


@functools.lru_cache(maxsize=8192)
def _ways(word: str, sung: tuple) -> tuple:
    model = _load()
    low = _plain(word)

    if (model is None or not 1 < len(word) <= LONGEST_WORD or len(low) != len(word)
            or not all(c == "'" or "a" <= c <= "z" for c in low)):
        return ()

    odd = model["words"].get(low) or model["counted"].get(low)

    if odd:
        ways = []

        for way in odd:
            at, cuts = 0, []

            for piece in way.split("|")[:-1]:
                at += len(piece)
                cuts.append(at)

            ways.append(tuple(cuts))

        return tuple(ways)

    got = [cuts for cuts, _p in ways_of(
        word, model["weights"], sung, model["ratio"], known=model["known"])]

    return tuple(passed(word, got))


# After these an 's or -s is a syllable of its own: face's, boss's, roses.
_ADDED = re.compile(r"[a-z]{2}[^aeioutdl]ed$|[a-z]{2}[^'sui]s$")
_HISS = re.compile(r"(?:[sxz]|[scgxz]e|[cs]h|she)$")


def stem(word: str, words=None) -> str:
    """The word an 's, or a silent -s or -d, was added to, which is cut as if
    it weren't there (life's, li|ars, ma|naged); "" where there is none.
    `words`: the words it may have been added to."""
    low = _plain(word)

    if low.endswith("'s"):
        base = low[:-2]
    elif _ADDED.search(low):
        base = low[:-1]
    else:
        return ""

    if len(base) < 2 or (low[-1] == "s" and _HISS.search(base)):
        return ""

    if words is None:
        model = _load()

        if (model is None or low in model["words"] or low in model["counted"]
                or not (low[-2] == "'" or english(base) or base in model["counted"])):
            return ""
    elif low[-2] != "'" and base not in words:
        return ""

    return word[:len(base)]


def english(word: str) -> bool:
    """Whether this is a word of the English songs or the shared list."""
    model = _load()
    low = _plain(word)

    return model is not None and (low in model["known"] or low in model["more"])


def ways(word: str, sung: tuple) -> list[list[str]]:
    """Every way `word` (bare, no hyphen) may be cut, the best first; [] where
    the model has nothing to say. `sung`: where the sung rule cuts it."""
    out = []

    for cuts in _ways(word, sung):
        ends = (0,) + cuts + (len(word),)

        out.append([word[a:b] for a, b in zip(ends, ends[1:])])

    return out
