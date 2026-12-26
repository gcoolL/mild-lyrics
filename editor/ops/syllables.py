"""Words cut into syllables, joined again, and words made one note."""

from __future__ import annotations

import copy
import functools

import lyric_doc as SL
from ..model import _clean, Doc, Group, is_head, is_tail, Syl, words_in


def _tidy(g: Group) -> Group:
    g.syls = [s for s in g.syls if s.text.strip()]

    if g.syls:
        g.syls[-1].part = False

    return g


def _at(doc: Doc, idx: int, voice: int = 0) -> Group | None:
    return doc.group(idx, voice)


# --------------------------------------------------------------------- words
def split_word(doc: Doc, idx: int, voice: int, syl: int, cut: int) -> str | None:
    """Cut one syllable in two at character `cut`, keeping one word; the time
    is shared by letters. Here for the phone's editor, which is checked against it: this one
    uses split_at."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls):
        return None

    s = g.syls[syl]

    if not 0 < cut < len(s.text):
        return None

    left, right = s.text[:cut], s.text[cut:]
    a = b = None

    if s.timed and s.end is not None and s.end > s.start:
        a = s.start + (s.end - s.start) * cut / max(len(s.text), 1)
        b = a

    first = Syl(left, s.start, a if a is not None else s.end, True)
    second = Syl(right, b if b is not None else s.start, s.end, s.part)
    g.syls[syl:syl + 1] = [first, second]

    return f"split {left}|{right}"


def split_at(doc: Doc, idx: int, voice: int, syl: int,
             cuts: list[int]) -> str | None:
    """Cut one syllable at the given offsets (into the text as written),
    sharing the time out by letters."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls):
        return None

    s = g.syls[syl]
    want = sorted({int(c) for c in cuts if 0 < int(c) < len(s.text)})

    if not want:
        return None

    pieces, prev = [], 0

    for c in want:
        pieces.append(s.text[prev:c])

        prev = c

    pieces.append(s.text[prev:])

    made = _spread(pieces, s)
    made[-1].part = s.part
    g.syls[syl:syl + 1] = made

    _deal_roman(doc, idx, voice, syl, len(made), s.roman)
    return f"split {'|'.join(pieces)}"


def _deal_roman(doc: Doc, idx: int, voice: int, k: int, n: int,
                roman: str) -> None:
    """A piece's reading shared over the n pieces it was cut into (from k),
    seamed where the romaniser reads them. With no syllable read and a line
    reading (Genius'), that is shared over the syllables instead."""
    g = _at(doc, idx, voice)

    if not g:
        return

    if not roman.strip():
        if g.roman.strip() and not any(x.roman.strip() for x in g.syls):
            romanising.correct_reading(doc, idx, voice, g.roman)

        return

    guide = romanising.group_readings(g, romanising.japanese(doc))[k:k + n]
    have = [j for j, r in enumerate(guide) if r]
    got = (romanising._share([guide[j] for j in have], romanising._flat(roman))
           if have else None)

    if got is None:
        g.syls[k].roman = roman

        return

    for j, piece in zip(have, romanising._respaced(
            got, [w for w in map(romanising._flat, roman.split()) if w])):
        g.syls[k + j].roman = piece


def cut_syllable(doc: Doc, idx: int, voice: int, k: int,
                 method: str = "sung", lang: str = "en_US",
                 unit: str = "syllable") -> str | None:
    """Cut one piece of a word into syllables and leave the rest alone: a
    Japanese line is one word, and its other pieces may be timed."""
    from .. import syllables as SY

    g = _at(doc, idx, voice)

    if not g or not 0 <= k < len(g.syls):
        return None

    s = g.syls[k]
    pieces = SY.split(s.text, method, lang, unit, romanising.japanese(doc))

    if len(pieces) < 2:
        return None

    g.syls[k:k + 1] = _spread(pieces, s)

    _deal_roman(doc, idx, voice, k, len(pieces), s.roman)
    return f"cut {'|'.join(pieces)}"


def keep_times(g: Group, at: int, was: list[Syl]) -> None:
    """Give the pieces from `at` back the times `was` (the word before it was
    re-cut) had at every seam the two share; new seams keep their share."""
    got = _recut([y.text for y in g.syls[at:]], was, was[-1]) if was else None

    if not got:
        return

    cut = [y.text for y in got]

    for m in range(1, len(g.syls) - at + 1):
        if [y.text for y in g.syls[at:at + m]] == cut:
            for y, r in zip(g.syls[at:at + m], got):
                y.start, y.end = r.start, r.end

            return


@functools.lru_cache(maxsize=8192)
def _bare_word(text: str) -> str:
    """A word as a repeat is recognised by: letters and digits only, any case."""
    return "".join(ch for ch in SL.unzwsp(text or "").casefold() if ch.isalnum())


def _bare_key(texts: list[str]) -> tuple | None:
    """A word's cut without case or surrounding punctuation, to compare by."""
    from .. import syllables as SY

    bits = SY.bare_pieces("".join(texts), list(texts))

    return tuple(b.lower() for b in bits) if bits else None


def copies_cut_as(doc: Doc, pieces: list[str], skip=()) -> list[tuple]:
    """Every copy of a word cut into these pieces (ignoring case and
    punctuation), as (line, voice, first syllable), leaving out `skip`."""
    key = _bare_key(pieces)

    if key is None:
        return []

    out = []

    for i, ln in enumerate(doc.lines):
        for v, g in enumerate(ln.groups()):
            for run in g.words():
                if (i, v, run[0]) not in skip and _bare_key(
                        [g.syls[k].text for k in run]) == key:
                    out.append((i, v, run[0]))

    return out


def split_everywhere(doc: Doc, word: str, pieces: list[str],
                     skip: tuple | None = None, only=None) -> int:
    """Spell every other copy of this word the same way, ignoring case and
    surrounding punctuation; re-cuts copies already split. `only`: just these
    (line, voice, first syllable) copies. Returns how many."""
    want = "".join(pieces)

    if not want or not word:
        return 0

    from .. import syllables as SY

    bits = SY.bare_pieces(word, list(pieces))

    if not bits:
        return 0

    key = SL.peel(word)[1].lower()
    lens, done = [len(x) for x in bits], 0

    for i, ln in enumerate(doc.lines):
        for v, g in enumerate(ln.groups()):
            # From the last word back: a cut only moves what is after it.
            for run in reversed(g.words()):
                if skip is not None and (i, v, run[0]) == skip:
                    continue

                if only is not None and (i, v, run[0]) not in only:
                    continue

                here = g.word_text(run)
                head, core, tail = SL.peel(here)

                if core.lower() != key or len(core) != sum(lens):
                    continue

                at, made = len(head), []

                for n in lens:
                    made.append(here[at:at + n])
                    at += n

                made[0] = head + made[0]
                made[-1] = made[-1] + tail

                if "".join(made) != here or not all(made):
                    continue

                was = [copy.copy(g.syls[k]) for k in run]

                if [y.text for y in was] == made:
                    continue                # already cut so: times stay

                if len(run) > 1:
                    merge_syllables(doc, i, v, run[0], run[-1])

                s = g.syls[run[0]]

                if s.text != here:
                    g.syls[run[0]:run[0] + 1] = was

                    continue

                got = _spread(made, s)
                got[-1].part = s.part
                g.syls[run[0]:run[0] + 1] = got

                _deal_roman(doc, i, v, run[0], len(got), s.roman)
                if len(was) > 1:
                    keep_times(g, run[0], was)

                done += 1

    return done


def split_piece_everywhere(doc: Doc, piece: str, pieces: list[str],
                           skip: tuple | None = None) -> int:
    """`split_everywhere` for one piece of an unspaced CJK line: every other
    syllable spelled like `piece` (ignoring surrounding punctuation) is cut
    into the same pieces, wherever in its line it stands. `skip`: (line,
    voice, syllable) to leave out. Returns how many."""
    from .. import syllables as SY

    bits = SY.bare_pieces(piece, list(pieces))
    key = SL.peel(piece)[1]

    if not bits or len(bits) < 2 or not SL.CJK.search(key):
        return 0

    lens, done = [len(x) for x in bits], 0

    for i, ln in enumerate(doc.lines):
        for v, g in enumerate(ln.groups()):
            for k in range(len(g.syls) - 1, -1, -1):
                if skip is not None and (i, v, k) == skip:
                    continue

                head, core, _tail = SL.peel(g.syls[k].text)

                if core.lower() != key.lower():
                    continue

                cuts, at = [], len(head)

                for n in lens[:-1]:
                    at += n
                    cuts.append(at)

                if split_at(doc, i, v, k, cuts) is not None:
                    done += 1

    return done


def syllabify(doc: Doc, idx: int, voice: int, words: list[int] | None = None,
              method: str = "sung", lang: str = "en_US",
              resplit: bool = False, unit: str = "syllable") -> str | None:
    """Cut whole words into syllables by `method` (see editor/syllables.py).
    Words already cut are left alone unless `resplit`."""
    from .. import syllables as SY

    g = _at(doc, idx, voice)

    if not g:
        return None

    got = g.words()
    want = list(range(len(got))) if words is None else [w for w in words
                                                       if 0 <= w < len(got)]
    done = 0
    # Only a kanji is read differently for it, and finding out walks the song:
    # over every row of a long one that was most of a whole-song split.
    ja = (any(SY._HAN.search(s.text) for s in g.syls)
          and romanising.japanese(doc))

    for wi in sorted(want, reverse=True):
        run = got[wi]
        pieces = None

        if len(run) > 1 and not resplit:
            pieces = _past_hyphens(g, run, method, lang, unit, ja)

            if pieces is None:
                done += _join_ruby(doc, idx, voice, g, run)
                continue

        was = None

        if len(run) > 1:
            if pieces is None and SY.is_accepted(
                    g.word_text(run), [g.syls[i].text for i in run], lang,
                    method):
                continue

            was = [g.syls[i] for i in run]

            merge_syllables(doc, idx, voice, run[0], run[-1])

            run = [run[0]]

        s = g.syls[run[0]]

        if pieces is None:
            pieces = SY.split(s.text, method, lang, unit, ja)

        if len(pieces) < 2:
            continue

        made = (_recut(pieces, was, s) if was else None) or _spread(pieces, s)
        g.syls[run[0]:run[0] + 1] = made

        _deal_roman(doc, idx, voice, run[0], len(made), s.roman)
        done += 1

    return f"cut {done} word(s) into syllables" if done else None


def _past_hyphens(g: Group, run: list, method: str, lang: str, unit: str,
                  ja: bool) -> list[str] | None:
    """A word cut only after its hyphens ("n-|n-|nothing", Split after
    hyphens) is still whole to Auto split: its pieces cut further by the
    rule, every hyphen cut kept. None for any other cut, or nothing more to
    cut."""
    from .. import syllables as SY

    texts = [g.syls[k].text for k in run]
    word = "".join(texts)

    if texts != SY.hyphen_cut(word):
        return None

    pieces = SY.split(word, method, lang, unit, ja)

    if len(pieces) <= len(texts) or "".join(pieces) != word:
        return None

    seams, at = set(), 0

    for p in pieces[:-1]:
        at += len(p)
        seams.add(at)

    at = 0

    for t in texts[:-1]:
        at += len(t)
        if at not in seams:
            return None

    return pieces


def hyphens_on() -> bool:
    """Settings ▸ Words ▸ Split after hyphens (on unless turned off)."""
    from .. import keys as K

    return bool(K.config().get("split_hyphens", True))


def cut_hyphens(lines, only: tuple | None = None, timed: bool = False) -> int:
    """Cut whole words after their hyphens ("brand-|new"). `only`: (voice,
    first syllable, last syllable) of one group, for typed text. `timed`
    (an import): timed words too, their time shared by letters as `syllabify`
    does, unless romanised or without an end. Returns how many were cut."""
    from .. import syllables as SY

    done = 0

    for ln in lines:
        for v, g in enumerate(ln.groups()):
            if only is not None and v != only[0]:
                continue

            for run in reversed(g.words()):
                if len(run) != 1:
                    continue

                k = run[0]

                if only is not None and not only[1] <= k <= only[2]:
                    continue

                s = g.syls[k]

                if s.start is not None and not (
                        timed and not s.roman and s.end is not None
                        and s.end > s.start):
                    continue

                pieces = SY.hyphen_cut(s.text)

                if len(pieces) > 1:
                    g.syls[k:k + 1] = _spread(pieces, s)

                    done += 1

    return done


def words_to_cut(doc: Doc, idx: int, voice: int, words: list[int] | None = None,
                 resplit: bool = False, lang: str = "en_US") -> list[str]:
    """The words `syllabify` would cut with these arguments, as written --
    so the ones with several right ways can be asked about first."""
    from .. import syllables as SY

    g = _at(doc, idx, voice)

    if not g:
        return []

    got = g.words()
    want = range(len(got)) if words is None else [w for w in words
                                                  if 0 <= w < len(got)]
    out = []

    for wi in want:
        run = got[wi]
        text = g.word_text(run)

        if len(run) > 1 and (not resplit or SY.is_accepted(
                text, [g.syls[i].text for i in run], lang)):
            continue

        out.append(text)

    return out


def _join_ruby(doc: Doc, idx: int, voice: int, g: Group, run: list) -> int:
    """Pieces cutting through 傾(かぶ) glued back, keeping their span: the
    bracket is the kanji's reading, sung as one syllable with it."""
    starts, at = [], 0

    for k in run:
        starts.append(at)
        at += len(g.syls[k].text)

    joined = 0

    for k0, _p0, p1 in reversed(SL.ruby_blocks(g.word_text(run))):
        hit = [k for k, x in zip(run, starts)
               if x < p1 and x + len(g.syls[k].text) > k0]

        if len(hit) > 1 and merge_syllables(doc, idx, voice, hit[0], hit[-1]):
            joined += 1

    return joined


def _recut(pieces: list[str], was: list[Syl], s: Syl) -> list[Syl] | None:
    """A timed word cut again: every boundary it already had keeps its
    times, and only a new cut inside an old syllable shares that syllable's
    time by letters. None when the pieces do not spell the old syllables."""
    if "".join(pieces) != "".join(y.text for y in was):
        return None

    edges, at = [], 0                     # (from, to, syllable) in letters

    for y in was:
        edges.append((at, at + len(y.text), y))
        at += len(y.text)

    def when(p: int, opening: bool):
        """The time at letter p, as a piece's start or as its end."""
        for a, b, y in edges:
            if not (a <= p < b if opening else a < p <= b):
                continue

            if not y.timed:
                return None

            if p == (a if opening else b):
                return y.start if opening or y.end is None else y.end

            if y.end is not None and y.end > y.start:
                return y.start + (y.end - y.start) * (p - a) / (b - a)

            return y.start

        return None

    out, at = [], 0

    for i, p in enumerate(pieces):
        a, b = when(at, True), when(at + len(p), False)

        if a is None:
            b = None
        elif b is None or b < a:
            b = a

        at += len(p)

        text, part = p, (True if i < len(pieces) - 1 else s.part)

        if p != p.rstrip() and p.strip():
            text, part = p.rstrip(), False

        out.append(Syl(text, a, b, part))

    return [y for y in out if y.text] or None


def _spread(pieces: list[str], s: Syl) -> list[Syl]:
    """One syllable's text and time shared over its pieces: trailing whitespace
    ends a word (flag cleared), a zero-width space stays as a gapless
    boundary."""
    out = []
    total = sum(len(p) for p in pieces) or 1
    at = 0

    for i, p in enumerate(pieces):
        a = b = None

        if s.timed and s.end is not None and s.end > s.start:
            a = s.start + (s.end - s.start) * at / total
            b = s.start + (s.end - s.start) * (at + len(p)) / total
        elif s.timed:
            a = b = s.start

        at += len(p)

        text, part = p, (True if i < len(pieces) - 1 else s.part)

        if p != p.rstrip() and p.strip():
            text, part = p.rstrip(), False

        out.append(Syl(text, a, b, part))

    return [y for y in out if y.text] or [Syl(s.text, s.start, s.end, s.part)]


def merge_syllables(doc: Doc, idx: int, voice: int, lo: int, hi: int) -> str | None:
    """Glue syllables lo..hi (inclusive) into one timed piece, keeping any
    space between words in its text."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= lo < hi < len(g.syls):
        return None

    run = g.syls[lo:hi + 1]
    text = "".join(s.text + ("" if s.part else " ") for s in run[:-1])

    text += run[-1].text

    timed = [s for s in run if s.timed]
    start = min(s.start for s in timed) if timed else None
    end = (max(s.end if s.end is not None else s.start for s in timed)
           if timed else None)
    roman = " ".join("".join(s.roman.strip() + (" " if gap else "") for s, gap in zip(
        run, g.roman_gaps()[lo:hi + 1])).split())
    g.syls[lo:hi + 1] = [Syl(text, start, end, run[-1].part, roman)]

    return f"merged into {text}"


def _glue(prev: list[Syl], run: list[Syl], gap: str) -> None:
    """Fold `run`'s text and time onto the last syllable of `prev`."""
    tail = prev[-1]

    tail.text += gap + "".join(s.text for s in run)

    timed = [s for s in run if s.timed]

    if not timed:
        return

    lo = min(s.start for s in timed)
    hi = max(s.end if s.end is not None else s.start for s in timed)
    tail.start = lo if not tail.timed else min(tail.start, lo)
    tail.end = hi if tail.end is None else max(tail.end, hi)


def absorb_marks(doc: Doc, indices=None, gap: str = " ") -> str | None:
    """Take every lone ? ! : ; » back onto the word in front (« onto the one
    after), keeping the space and folding in the mark's time."""
    rows = range(len(doc.lines)) if indices is None else indices
    done = 0

    for i in rows:
        if not 0 <= i < len(doc.lines):
            continue

        for g in doc.lines[i].groups():
            runs = [[g.syls[k] for k in run] for run in g.words()]
            out: list[list[Syl]] = []
            hit = 0

            for run in runs:
                said = "".join(s.text for s in run)
                back = out and is_tail(said)
                fore = out and is_head("".join(s.text for s in out[-1]))

                if back or fore:
                    _glue(out[-1], run, gap)
                    hit += 1
                else:
                    out.append(run)

            if not hit:
                continue

            done += hit

            g.syls = []

            for run in out:
                for k, s in enumerate(run):
                    s.part = k < len(run) - 1

                    g.syls.append(s)

            _tidy(g)

    return f"put {done} mark(s) back on their word" if done else None


def join_words(doc: Doc, idx: int, voice: int, word: int) -> str | None:
    """Take the space out between a word and the one after it.

    The two stay separately timed -- they become one word made of two timed
    pieces, which is exactly what a word sung across a syllable boundary is.
    """
    g = _at(doc, idx, voice)

    if not g:
        return None

    got = g.words()

    if not 0 <= word < len(got) - 1:
        return None

    g.syls[got[word][-1]].part = True

    return f"joined {g.word_text(got[word])}{g.word_text(got[word + 1])}"


# ------------------------------------------------- the same, over a selection
def _by_group(doc: Doc, picks):
    """Selected words as {(line, voice): [word indices, ascending]}."""
    out: dict = {}

    for line, voice, word in picks:
        g = doc.group(int(line), int(voice))

        if g is None or not 0 <= int(word) < len(g.words()):
            continue

        out.setdefault((int(line), int(voice)), []).append(int(word))

    return {k: sorted(set(v)) for k, v in out.items()}


def join_run(doc: Doc, picks) -> str | None:
    """Take the spaces out between the selected words, each unbroken stretch on
    its own."""
    joined = set()

    for (line, voice), words in _by_group(doc, picks).items():
        g = doc.group(line, voice)

        for w in sorted(words, reverse=True):
            runs = g.words()

            if w + 1 >= len(runs) or (w + 1) not in words:
                continue

            g.syls[runs[w][-1]].part = True

            joined |= {(line, voice, w), (line, voice, w + 1)}

    return f"joined {len(joined)} words" if joined else None


# --------------------------------------------- one note, more than one word
def join_as_one(doc: Doc, idx: int, voice: int, word: int,
                note=None) -> str | None:
    """This word and the next, sung on one note, with the space kept."""
    g = _at(doc, idx, voice)

    if not g:
        return None

    got = g.words()

    if not 0 <= word < len(got) - 1:
        return None

    lo, hi = got[word][0], got[word + 1][-1]

    if not merge_syllables(doc, idx, voice, lo, hi):
        return None

    said = g.syls[lo].text

    if note is not None:
        note([said])

    return f"sung as one: {said}"


def join_run_as_one(doc: Doc, picks, note=None) -> str | None:
    """Each selected run of neighbouring words, sung on one note.

    Like join_run, a selection with a gap in it does each unbroken stretch on
    its own rather than swallowing what nobody picked -- and a stretch of one
    word is nothing to glue, so it is left alone rather than reported.
    """
    glued = []

    for (line, voice), words in _by_group(doc, picks).items():
        runs: list[list[int]] = []

        for w in sorted(words):
            if runs and runs[-1][-1] == w - 1:
                runs[-1].append(w)
            else:
                runs.append([w])

        for run in reversed([r for r in runs if len(r) > 1]):
            g = doc.group(line, voice)
            got = g.words()

            if run[-1] >= len(got):
                continue

            lo = got[run[0]][0]

            if merge_syllables(doc, line, voice, lo, got[run[-1]][-1]):
                glued.append(g.syls[lo].text)

    if note is not None:
        note(glued)

    return f"sung as one: {len(glued)} run(s) of words" if glued else None


def break_words(doc: Doc, picks) -> str | None:
    """Put the spaces back inside each selected word: every join within it, so
    it undoes join_run."""
    done = 0

    for (line, voice), words in _by_group(doc, picks).items():
        g = doc.group(line, voice)

        for w in sorted(words, reverse=True):
            runs = g.words()

            if not 0 <= w < len(runs) or len(runs[w]) < 2:
                continue

            for k in runs[w]:
                g.syls[k].part = False

            done += 1

    _tidy_all(doc, {(line, voice) for line, voice in _by_group(doc, picks)})
    return f"broke {done} word(s) apart" if done else None


def _tidy_all(doc: Doc, rows) -> None:
    for line, voice in rows:
        g = doc.group(line, voice)

        if g is not None:
            _tidy(g)


def merge_words(doc: Doc, picks) -> str | None:
    """Glue each selected word's syllables back into one timed piece."""
    done = 0

    for (line, voice), words in _by_group(doc, picks).items():
        for w in sorted(words, reverse=True):
            g = doc.group(line, voice)
            runs = g.words()

            if not 0 <= w < len(runs) or len(runs[w]) < 2:
                continue

            if merge_syllables(doc, line, voice, runs[w][0], runs[w][-1]):
                done += 1

    return f"merged {done} word(s) back together" if done else None


def end_word(doc: Doc, idx: int, voice: int, syl: int) -> str | None:
    """Put a space back after this syllable: two words where there was one (the
    inverse of join_words)."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls) - 1 or not g.syls[syl].part:
        return None

    g.syls[syl].part = False

    return f"split after {g.syls[syl].text}"


def set_text(doc: Doc, idx: int, voice: int, syl: int, text: str) -> str | None:
    """Rewrite one syllable keeping its times; a typed space makes two words,
    except French's space before ? or !."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls):
        return None

    old = g.syls[syl]
    parts = words_in(_clean(text))

    if not parts:
        del g.syls[syl]
        _tidy(g)
        return "removed a syllable"

    if len(parts) == 1:
        was = old.text

        if parts[0] != was and old.roman and old.roman == romanising.derived_reading(
                doc, idx, voice, syl):
            old.roman = ""

        old.text = parts[0]

        return None if parts[0] == was else "edited"

    made = _spread(parts, old)

    for s in made[:-1]:
        s.part = False

    made[-1].part = old.part
    g.syls[syl:syl + 1] = made

    return "edited"


# Imported last: what is in there builds on this file.
from . import romanising  # noqa: E402
