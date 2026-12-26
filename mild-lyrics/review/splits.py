"""Checks on how words are cut, against the dictionaries and the corrections kept."""

from __future__ import annotations

import re

import lyric_doc as SL
from .report import (
    _around, _fmt, _md, _md_split, _ms, _said, _words, APOSTROPHES, DIGRAPHS, EPS, ERROR,
    group_of, NOTE, RANK, Report, Row, SEAM, VOWELS, WARN,
)

JOINERS = "-\u2010\u2011"


def _check_hyphen_side(rep: Report, row: Row) -> None:
    """A hyphen at the head of a piece instead of the tail of the one before
    (shake|-up), which lights with the wrong syllable."""
    for first, last in _words(row.chips):
        chips = row.chips[first:last + 1]
        pieces = [_said(c.text) for c in chips]

        for k, c in enumerate(chips):
            if not k:
                continue

            head = c.text.lstrip()
            n = len(head) - len(head.lstrip(JOINERS))

            if not n:
                continue

            core = SL.unzwsp("".join(x.text for x in chips)).strip()
            want = list(pieces)

            want[k - 1] += pieces[k][:n]

            want[k] = pieces[k][n:]
            want = [x for x in want if x]

            rep.say(row, ERROR, "hyphen-side",
                    f"“{core}” is split as {SEAM.join(pieces)} (hyphen goes "
                    f"before the cut). Correct split: {SEAM.join(want)}",
                    c.start, first + k, fix=_kept_of(chips), suggest=want,
                    md=_md_split(core, SEAM.join(pieces),
                                 " (hyphen goes before the cut)",
                                 SEAM.join(want), want))
            c.flag("hyphen-side", ERROR)


def _check_hyphens(rep: Report, row: Row) -> None:
    """A hyphen with nothing to join: the next piece a new word (space or
    missing IsPartOfWord), a space after it inside a piece, or the line
    ending on it."""
    last = len(row.chips) - 1

    for i, c in enumerate(row.chips):
        text = c.text

        for k, ch in enumerate(text):
            if ch not in JOINERS:
                continue

            tail = text[k + 1:]

            if tail.strip():
                if not tail[0].isspace():
                    continue

                rep.say(row, ERROR, "hyphen-gap",
                        f"hyphen then a space in “{_around(text, k)}”", c.start, i)
                c.mark(k, k + 1, "hyphen-gap", ERROR,
                       "a hyphen with a space after it")
                continue

            if i == last:
                rep.say(row, ERROR, "hyphen-gap",
                        f"line ends on a hyphen: “{_said(text)}”",
                        c.start, i)
                c.flag("hyphen-gap", ERROR)
                continue

            if c.glue:
                continue

            nxt = row.chips[i + 1]
            why = ("space after the hyphen" if c.part
                   else "next piece not marked part of the word")

            rep.say(row, ERROR, "hyphen-gap",
                    f"“{_said(c.text)} {_said(nxt.text)}”: gap after a "
                    f"hyphen ({why})",
                    c.start, i)
            c.flag("hyphen-gap", ERROR)


def _digraph_at(word: str, cut: int) -> str:
    """The sound this cut goes through, if it goes through one.

    Asked of the letters either side of the seam rather than of the word: a
    digraph is two or three letters that spell one sound, so a cut is through
    it when the letters it separates are the ones that spell it.
    """
    low = word.lower()

    for d in DIGRAPHS:
        for at in range(max(0, cut - len(d) + 1), cut + 1):
            if low[at:at + len(d)] == d and at < cut < at + len(d):
                return d

    return ""


DASHES = "-‐‑‒–—"


def _bare(piece: str) -> str:
    """A piece with the punctuation a lyric hangs off it taken away."""
    return piece.strip().strip(".,!?;:'\u2019\"" + DASHES)


def _spelled(piece: str) -> bool:
    """Whether this piece is a letter being said ("B-") rather than a syllable
    sung."""
    return bool(piece.strip()) and piece.strip()[-1:] in DASHES


def _capitals(core: str) -> bool:
    """Whether this word is written in capitals throughout."""
    return (any(ch.isalpha() for ch in core)
            and not any(ch.islower() for ch in core))


def _tail(core: str) -> tuple:
    """A word in capitals with a small ending: ("SSRI", "s"); ("", "")
    otherwise."""
    letters = [ch for ch in core if ch.isalpha()]
    end = 0

    while end < len(letters) and letters[len(letters) - 1 - end].islower():
        end += 1

    head = letters[:len(letters) - end]

    if len(head) >= 2 and 0 < end <= 2 and all(ch.isupper() for ch in head):
        return "".join(head), "".join(letters[len(letters) - end:])

    return "", ""


def _spelled_shape(core: str) -> bool:
    """Whether the word LOOKS like one that is said a letter at a time."""
    return _capitals(core) or bool(_tail(core)[0])


def _letter_by_letter(core: str) -> str:
    """This word cut the way a word said letter by letter is cut: S|S|R|Is."""
    head, tail = _tail(core)

    if not head:
        return SEAM.join(ch for ch in core if not ch.isspace())

    return SEAM.join(list(head[:-1]) + [head[-1] + tail])


def _initialism(core: str, chips: list) -> bool:
    """Whether this whole word is spelled out ("O-D", "V-V-S"), a plural ending
    allowed (see _tail)."""
    pieces = [SL.unzwsp(c.text).strip() for c in chips]
    head, tail = _tail(core)

    if head and tail and pieces and pieces[-1].endswith(tail):
        pieces = pieces[:-1] + [pieces[-1][:-len(tail)]]

    return bool(pieces) and all(len(_bare(p)) <= 1 for p in pieces)


def _cuts_of(pieces: list) -> set:
    """Where a set of pieces puts its seams, as offsets into the word."""
    out, at = set(), 0

    for piece in pieces[:-1]:
        at += len(piece)
        out.add(at)

    return out


def _kept_of(chips: list) -> tuple | None:
    """The word these chips spell and how the document cuts it, ready for
    keep_split; None where it cannot be stored as a split."""
    pieces = [SL.unzwsp(c.text) for c in chips]
    word = "".join(pieces)

    if len(pieces) < 2 or not all(pieces) or not SL.peel(word)[1]:
        return None

    return word, pieces


def corrections() -> dict:
    """Every split correction kept by hand, filed by the bare word, from the
    editor's store; empty when the editor cannot be imported."""
    try:
        from editor import syllables as SY

        return SY.overrides()
    except Exception:                                    # noqa: BLE001
        return {}


def accepted(word: str, lang: str = "") -> list:
    """Every arrangement kept as right for this bare word, the usual one first.

    More than one where the word is sung more than one way; see
    `editor.syllables.also_right`. With `lang`, the shared dictionary's ways
    where nothing of yours is kept (`ways_known`). Empty where nothing was
    kept or the editor cannot be imported.
    """
    try:
        from editor import syllables as SY

        return SY.ways_known(word, lang) if lang else SY.accepted(word)
    except Exception:                                    # noqa: BLE001
        got = corrections().get(SL.peel(word)[1].lower())

        return [got] if got else []


def parse_ways(word: str, text: str) -> tuple:
    """What was typed about how `word` is cut: ([pieces, ...], "") or ([], the
    part that does not spell it). The editor's reading of it -- case and the
    word's punctuation may be left off, / between ways with or without spaces
    -- and a plain one where the editor cannot be imported: | or · between
    pieces, and - as well where the word has none of its own."""
    try:
        from editor import syllables as SY

        return SY.parse_ways(word, text)
    except Exception:                                    # noqa: BLE001
        pass

    ways = []

    for part in str(text or "").split("/"):
        if not part.strip():
            continue

        pieces = [x for x in re.split(r"[|·]", part.strip()) if x]

        if "".join(pieces) != word and "-" not in word:
            pieces = [x for x in re.split(r"[|·\-]", part.strip()) if x]

        if "".join(pieces) != word:
            return [], part.strip()

        ways.append(pieces)

    return ways, ""


def splits_version() -> int:
    """Changes when the shared splits list does, so a report can be redone."""
    try:
        from editor.splits import shared_splits as SH

        return SH.version()
    except Exception:                                    # noqa: BLE001
        return 0


def _kept_right(chips: list, lang: str = "") -> bool:
    """Whether the document cuts this word one of the ways kept as right --
    yours, or with `lang` the shared dictionary's."""
    got = _kept_of(chips)

    if got is None:
        return False

    word, pieces = got
    head, core, _tail = SL.peel(word)

    if not core:
        return False

    lo, hi = len(head), len(head) + len(core)
    mine = {c - lo for c in _cuts_of(pieces) if lo < c < hi}

    return any(_cuts_of(bits) == mine for bits in accepted(core, lang))


def _passes(chips: list, rep) -> bool:
    """Whether the learned rule passes this cut as one of a word's several
    ways (gam|b|ling); a kept or shared entry answers instead where one is."""
    if rep.rule != LEARNED:
        return False

    try:
        from editor import syllables as SY

        return SY.is_accepted("".join(c.text for c in chips),
                              [c.text for c in chips], rep.lang or "en", "learned")
    except Exception:                                    # noqa: BLE001
        return False


def keep_split(word: str, pieces: list, also=None) -> str:
    """Rule that this is how the word is cut, in the editor's store; "" if
    kept, else why not. One piece means leave it alone."""
    try:
        from editor import syllables as SY
    except Exception as exc:                             # noqa: BLE001
        return f"the editor is not importable from here — {exc}"

    try:
        if not SY.remember_split(word, list(pieces),
                                 None if also is None else
                                 [list(x) for x in also]):
            return f"“{SEAM.join(pieces)}” does not spell “{word}”"
    except Exception as exc:                             # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"

    return ""


def forget_split(word: str) -> bool:
    """Put this word back under the rule. False if nothing was kept for it."""
    try:
        from editor import syllables as SY

        return SY.forget_split(word)
    except Exception:                                    # noqa: BLE001
        return False


def _kept_here(rep: Report) -> list[str]:
    """The words in this document a kept correction already answers for."""
    got = corrections()

    if not got:
        return []

    out, seen = [], set()

    for row in rep.rows:
        for first, last in _words(row.chips):
            word = SL.peel(SL.unzwsp(
                "".join(c.text for c in row.chips[first:last + 1])))[1]

            if word and word.lower() in got and word.lower() not in seen:
                seen.add(word.lower())
                out.append(word)

    return out


def _check_splits(rep: Report, row: Row, cut, second, names) -> None:
    """The document's own seams inside a word, against the sung rule; words
    with a kept correction are never raised."""
    for first, last in _words(row.chips):
        if last <= first:
            continue

        chips = row.chips[first:last + 1]
        word = "".join(c.text for c in chips)
        core = SL.unzwsp(word).strip()

        if not core or not any(ch.isascii() and ch.isalpha() for ch in core):
            continue

        if any(k in ("hyphen-side", "hyphen-gap")
               for c in chips for k, _lv in c.flags):
            continue

        if _initialism(core, chips):
            continue

        if any(ch.isdigit() for ch in core):
            continue

        raw, at = [], 0

        for c in chips[:-1]:
            at += len(c.text)
            raw.append(at)

        core, inside = _inside(word)
        mine = [m for m in raw if inside(m) is not None]

        if not mine:
            continue

        try:
            pieces = cut(word)
            other = second(word) if second is not None else None
        except Exception:                                # noqa: BLE001
            continue

        sung = (pieces if names[0] == "the sung rule" or other is None
                else other if names[1] == "the sung rule" else pieces)
        sung = _same_size(word, sung, mine)
        theirs = [m for m in _cuts_of(sung) if inside(m) is not None]
        said = _letter_seams(core, [inside(m) for m in theirs])

        if (_letter_seams(core, [inside(m) for m in mine]) == said
                or _kept_right(chips, rep.lang)
                or _passes(chips, rep)):
            continue

        fix = _kept_of(chips)
        as_cut = _cut_at(core, [inside(m) for m in mine])
        right = _cut_at(core, [inside(m) for m in theirs])
        sung_shown = right.split(SEAM)
        bare = []

        for k, c in enumerate(chips):
            piece = SL.unzwsp(c.text).strip()

            if piece and any(ch.isalpha() for ch in piece) \
                    and not any(ch.lower() in VOWELS for ch in piece) \
                    and not any(a in piece for a in APOSTROPHES) and "'" not in piece \
                    and not _spelled(piece) \
                    and any(ch.lower() in VOWELS for ch in core):
                bare.append((k, piece))

        if bare:
            k = bare[0][0]
            piece = "”, “".join(x for _k, x in bare)

            if _spelled_shape(core):
                rep.say(row, ERROR, "half-spelled",
                        f"“{core}” is split as {as_cut} (spelled out: {core} "
                        f"or {_letter_by_letter(core)}). "
                        + _correct(right, sung_shown),
                        chips[k].start, first + k, fix=fix, suggest=list(sung),
                        md=_md_split(core, as_cut,
                                     f" (spelled out: *{_md(core)}* or "
                                     f"*{_md(_letter_by_letter(core))}*)",
                                     right, sung_shown))
                for kk, _x in bare:
                    chips[kk].flag("half-spelled", ERROR)
            else:
                rep.say(row, ERROR, "no-vowel",
                        f"“{core}” is split as {as_cut} (no vowel in "
                        f"“{piece}”). " + _correct(right, sung_shown),
                        chips[k].start, first + k, fix=fix, suggest=list(sung),
                        md=_md_split(core, as_cut,
                                     f' (no vowel in "{_md(piece)}")',
                                     right, sung_shown))
                for kk, _x in bare:
                    chips[kk].flag("no-vowel", ERROR)

            continue

        bad = []

        for seam in [m for m in mine
                     if _letter_seams(core, [inside(m)]) - said]:
            k, at = 0, 0

            for k, chip in enumerate(chips):
                at += len(chip.text)
                if at == seam:
                    break

            bad.append((k, _digraph_at(word, seam)))

        if not bad:
            continue

        k = bad[0][0]
        through = next((t for _k, t in bad if t), "")
        why = ""

        if through:
            kind, level = "split-digraph", ERROR
            says = f"“{core}” is split as {as_cut}, through “{through}”. "
            why = f', through "{through}"'
        elif len(pieces) == 1 and (other is None or len(other) == 1):
            kind, level = "split-whole", NOTE
            says = f"“{core}” is split as {as_cut}. "
        else:
            kind, level = "split", WARN
            says = f"“{core}” is split as {as_cut}. "

        rep.say(row, level, kind, says + _correct(right, sung_shown),
                chips[k].start, first + k, fix=fix, suggest=list(sung),
                md=_md_split(core, as_cut, why, right, sung_shown))
        for kk, _t in bad:
            chips[kk].flag(kind, level)


def _inside(word: str):
    """(core, where): the word without punctuation or zero-width spaces, and a
    map from document offsets into it (None for a seam outside the letters)."""
    flat_at = []
    n = 0

    for ch in word:
        flat_at.append(n)
        if ch != SL.ZWSP:
            n += 1

    flat_at.append(n)

    head, core, _tail = SL.peel(SL.unzwsp(word))

    def where(m: int):
        at = flat_at[max(0, min(len(word), m))] - len(head)

        if not 0 < at < len(core):
            return None

        if not (any(ch.isalnum() for ch in core[:at])
                and any(ch.isalnum() for ch in core[at:])):
            return None

        return at

    return core, where


def _letter_seams(core: str, seams) -> set:
    """Seams as how many letters come before them, so two cuts that differ
    only in which side of an apostrophe or a comma the mark went on are the
    same cut: `like,|"Who` and `like, |"Who` both come after "like"."""
    return {sum(1 for ch in core[:at] if ch.isalnum())
            for at in seams if at is not None}


def _cut_at(core: str, seams) -> str:
    """`core` with a SEAM at each of these offsets into it."""
    out, prev = [], 0

    for at in sorted({a for a in seams if a is not None}):
        out.append(core[prev:at])

        prev = at

    out.append(core[prev:])
    return SEAM.join(out).strip()


HIATUS = ("ia", "io", "iu", "eo", "ua", "uo")


def _same_size(word: str, sung: list, mine: list) -> list:
    """The rule's split, or another right one with as many pieces as the file,
    keeping the most of the file's seams."""
    want = len(mine)
    base = _cuts_of(sung)

    if len(base) == want:
        return sung

    lw = word.lower()
    free = [p for p in range(1, len(lw))
            if lw[p - 1:p + 1] in HIATUS]

    if not free:
        return sung

    add = [p for p in free if p not in base]
    drop = [p for p in free if p in base]
    best, score = None, -1

    from itertools import combinations

    if want > len(base):
        choices = [base | set(c) for c in combinations(add, want - len(base))]
    else:
        choices = [base - set(c) for c in combinations(drop, len(base) - want)]

    for seams in choices:
        hit = len(seams & set(mine))

        if hit > score:
            best, score = seams, hit

    if best is None:
        return sung

    cuts = [0, *sorted(best), len(word)]

    return [word[a:b] for a, b in zip(cuts, cuts[1:])]


def _correct(right: str, sung: list) -> str:
    """The answer to a split finding, on the same line as it."""
    if len(sung) <= 1:
        return "Should not be split."

    return f"Correct split: {right}"


def _check_between(rep: Report, rows: list[Row]) -> None:
    """Lines running through each other or out of order: lead lines crossing
    are worth a look (words still going, or only the <p> end); ad-libs are
    not raised."""
    lead = [r for r in rows if r.kind == "lead" and r.start is not None]
    sung_to: dict = {}                  # a line's number -> when its last word stops, ad-libs too

    for r in rows:
        for c in r.chips:
            if c.end is not None:
                sung_to[r.group] = max(c.end, sung_to.get(r.group, c.end))

    for i in range(len(lead) - 1):
        a, b = lead[i], lead[i + 1]

        if b.start < a.start - EPS:
            rep.say(b, ERROR, "lines-out-of-order",
                    f"starts at {_fmt(b.start)}, before the line above "
                    f"({_fmt(a.start)})")
            continue

        last = a.last()

        if last is None:
            continue

        over = last - b.start

        if over <= EPS:
            continue

        sung = sung_to.get(a.group)
        says = f"runs {_ms(over)} into the next line"

        if sung is not None and a.end is not None and sung - b.start <= EPS:
            rep.say(a, NOTE, "line-end-long", says)
            continue

        rep.say(a, NOTE, "line-overlap", says)

    spans = [(x, x.start - EPS, last - EPS) for x in lead if (last := x.last()) is not None]

    for r in rows:
        if r.kind != "bg" or r.start is None:
            continue

        for x, begins, stops in spans:
            if begins < r.start < stops and x.group != r.group:
                rep.say(r, NOTE, "adlib-overlap",
                        f"ad-lib starts inside line {x.n} ({_fmt(r.start)})")
                break


# ----------------------------------------------------------------- the whole
LEARNED = "the learned rule"


def _cutter(rule: str, lang: str):
    """Who says where a word comes apart: (rule, cut, other rule, cut), the
    editor's splitter with kept corrections first; the other method when
    pyphen has one."""
    if rule == "off":
        return "not checked", None, "", None

    try:
        from editor import syllables as SY

        if not SY.split("forever", rule, lang):
            raise ValueError("the splitter answered with nothing")
    except Exception:                                    # noqa: BLE001
        return "sung", (lambda word: SL.syllabify(word)), "", None

    other = "sung" if rule == "hyphen" else "hyphen"
    hyph = _hyphens_for(lang)

    def name(which: str) -> str:
        """What to call a splitter, naming the patterns where they differ from
        the document's language."""
        if which == "sung":
            return "the sung rule"

        if which == "learned":
            return LEARNED

        return "hyphenation" + (f" ({hyph} patterns)"
                                if hyph.split("_")[0] != lang.split("_")[0] else "")

    if not hyph:
        rule = "sung" if rule == "hyphen" else rule

        return name(rule), (lambda word: SY.split(word, rule, lang)), "", None

    use = lang if other == "sung" else hyph
    first = hyph if rule == "hyphen" else lang

    return (name(rule), (lambda word: SY.split(word, rule, first)),
            name(other), (lambda word: SY.split(word, other, use)))


def _hyphens_for(lang: str) -> str:
    """The pattern set to hyphenate this language with, or "" for none; English
    as the last resort, since it only ever excuses a seam."""
    try:
        import pyphen

        have = set(pyphen.LANGUAGES)
    except Exception:                                    # noqa: BLE001
        return ""

    for want in (PREFER.get(lang, lang), lang,
                 PREFER.get(lang.split("_")[0], lang.split("_")[0]), "en_US"):
        if want and want in have:
            return want

    return ""


PREFER = {"en": "en_US"}


def _lang_of(doc: dict, want: str = "") -> str:
    """The document's own language tag, in the shape pyphen names them."""
    got = str(want or (doc or {}).get("Language") or "").strip().replace("-", "_")

    return got or "en"


LANGUAGES = ("en_US", "nl", "fr", "de", "es", "it", "pt", "sv", "pl", "ru",
             "tr", "id", "da", "nb")


def languages(doc=None) -> list:
    """What the language can be set to here: the file's own tag, then these."""
    have = []

    try:
        import pyphen

        known = set(pyphen.LANGUAGES)
    except Exception:                                    # noqa: BLE001
        known = set()

    own = _lang_of(SL.payload(doc or {}))

    for lang in (own,) + LANGUAGES:
        if lang not in have and (lang == own or lang in known):
            have.append(lang)

    return have


def _rule_for(rule: str, lang: str) -> str:
    """Which splitter to hold the document to: "auto" (and "learned" where it
    knows nothing) is the learned rule for English and for Dutch, which has
    rules of its own there, and hyphenation elsewhere."""
    if rule in ("sung", "hyphen", "off"):
        return rule

    if lang.split("_")[0] in ("en", "nl", ""):
        return "learned"

    return "hyphen" if _hyphens_for(lang) == lang.split("_")[0] \
        or _hyphens_for(lang) == lang else "sung"


# ------------------------------------------------ seams, ignores, own flags
def _list_seams(rep: Report, cut, second, names) -> None:
    """Every word the document splits, one finding each, at the splits tab's
    weight; never counted."""
    judged: dict = {}

    for f in rep.findings:
        if group_of(f["kind"]) == "splits" and f["row"] is not None \
                and f["chip"] is not None:
            at = (f["row"], f["chip"])

            if RANK.get(f["level"], 0) > RANK.get(judged.get(at, ""), 0):
                judged[at] = f["level"]

    for n, row in enumerate(rep.rows):
        for first, last in _words(row.chips):
            if last <= first:
                continue

            chips = row.chips[first:last + 1]
            word = "".join(c.text for c in chips)
            core, inside = _inside(word)
            raw, at = [], 0

            for c in chips[:-1]:
                at += len(c.text)
                raw.append(at)

            seams = [inside(m) for m in raw if inside(m) is not None]

            if not core or not seams:
                continue

            try:
                pieces = cut(word)
                other = second(word) if second is not None else None
            except Exception:                            # noqa: BLE001
                pieces, other = [word], None

            sung = (pieces if names[0] == "the sung rule" or other is None
                    else other if names[1] == "the sung rule" else pieces)
            level = max((judged.get((n, k), NOTE)
                         for k in range(first, last + 1)),
                        key=lambda lv: RANK.get(lv, 0))

            rep.say(row, level, "seam", _cut_at(core, seams),
                    chips[0].start, first, fix=_kept_of(chips), suggest=list(sung))
