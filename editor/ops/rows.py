"""Syllables, words and backing rows moved about, one or a whole selection."""

from __future__ import annotations

from .. import song_parts as SP
from ..model import Doc, Group, Line, Syl
from .lines import merge_lines, move_lines, to_lead
from .syllables import _at, _tidy
from .timing import spread


# ------------------------------------------------------------- chips
def insert_syllable(doc: Doc, idx: int, voice: int, at: int,
                    text: str = "word") -> str | None:
    """A new untimed syllable at position `at`, its own word."""
    g = _at(doc, idx, voice)

    if not g or not text.strip():
        return None

    at = max(0, min(int(at), len(g.syls)))

    if at:
        g.syls[at - 1].part = False

    g.syls.insert(at, Syl(text.strip()))
    _tidy(g)
    return f"inserted {text.strip()}"


def delete_syllables(doc: Doc, idx: int, voice: int, lo: int, hi: int) -> str | None:
    """Remove syllables lo..hi (inclusive).

    A group emptied this way is removed with the voice it was: a backing group
    with no words in it renders as an empty <span>, and a lead with none is an
    empty line. The line itself only goes if it was the last voice in it.
    """
    g = _at(doc, idx, voice)

    if not g or not 0 <= lo <= hi < len(g.syls):
        return None

    gone = hi - lo + 1

    # Taking the last syllable off a word leaves the one before it ending
    # the word, or what is left of it runs straight on into the next one.
    if lo and not g.syls[hi].part:
        g.syls[lo - 1].part = False

    del g.syls[lo:hi + 1]
    _tidy(g)

    if not g.syls and drop_voice(doc, idx, voice):
        return f"deleted {gone} syllable(s) and the line with them"

    return f"deleted {gone} syllable(s)"


def drop_voice(doc: Doc, idx: int, voice: int) -> bool:
    """Take a voice with no words left off its line: the first ad-lib takes an
    emptied lead's place. True where the line went too, with nothing in it."""
    ln = doc.lines[idx]

    if voice and voice - 1 < len(ln.bg):
        del ln.bg[voice - 1]
    elif ln.bg:
        ln.lead = ln.bg.pop(0)

    if ln.lead.syls or ln.bg:
        return False

    del doc.lines[idx]
    return True


def move_word(doc: Doc, idx: int, voice: int, word: int, delta: int) -> str | None:
    """Send a word to the end of the line above or the start of the one below,
    times and all; leads only."""
    if not 0 <= idx < len(doc.lines) or delta not in (-1, 1):
        return None

    to = idx + delta

    if not 0 <= to < len(doc.lines):
        return None

    g = _at(doc, idx, voice)

    if not g:
        return None

    runs = g.words()

    if not 0 <= word < len(runs):
        return None

    run = runs[word]
    moving = g.syls[run[0]:run[-1] + 1]

    del g.syls[run[0]:run[-1] + 1]
    _tidy(g)

    dest = doc.lines[to].lead

    if delta < 0:
        dest.syls.extend(moving)
    else:
        dest.syls[:0] = moving

    _tidy(dest)
    if not g.syls and voice == 0 and not doc.lines[idx].bg:
        del doc.lines[idx]
        return "moved the last word out, and the line with it"

    return f"moved {''.join(s.text for s in moving)} to line {to + 1}"


# ------------------------------------------------------------ moving things
def reorder_lines(doc: Doc, indices: list[int], to: int,
                  onto: int | None = None) -> str | None:
    """Move the selected lines so the first of them lands at `to`, in the part
    of the song line `onto` is in.

    `to` is an index into the document AS IT IS NOW, which is what a drag
    reports: the lines being moved are taken out first, and the target slides
    up by however many of them came before it.
    """
    idx = sorted({i for i in indices if 0 <= i < len(doc.lines)})

    if not idx or not 0 <= to <= len(doc.lines):
        return None

    picked = [doc.lines[i] for i in idx]
    rest = [ln for j, ln in enumerate(doc.lines) if j not in set(idx)]
    at = max(0, min(len(rest), to - sum(1 for i in idx if i < to)))
    kept = SP.whole(doc, idx)
    into = () if onto is None else (doc.lines[onto].song_part,)

    if rest[:at] + picked + rest[at:] == doc.lines:
        # Dropped where it was, but across a heading: the next part over.
        return ("moved to the part beside it"
                if into and SP.settle(doc, picked, kept, into) else None)

    doc.lines = rest[:at] + picked + rest[at:]

    SP.settle(doc, picked, kept, into)
    return f"moved {len(picked)} line(s)"


def move_backing(doc: Doc, line: int, voice: int, to_line: int,
                 at: int | None = None) -> str | None:
    """Move a backing voice to another line, or to another place on this one.

    Its times come with it: where an ad-lib SOUNDS is a measurement, and which
    line it belongs to is a reading of the song. Moving it is a statement
    about the second, never the first.
    """
    if not 0 <= line < len(doc.lines) or voice < 1:
        return None

    ln = doc.lines[line]
    k = voice - 1

    if k >= len(ln.bg) or not 0 <= to_line < len(doc.lines):
        return None

    g = ln.bg.pop(k)
    dest = doc.lines[to_line]
    at = len(dest.bg) if at is None else max(0, min(int(at), len(dest.bg)))

    dest.bg.insert(at, g)

    said = ("reordered the backing vocals" if to_line == line
            else f"moved it to line {to_line + 1}")

    if not ln.lead.syls and not ln.bg and line != to_line:
        del doc.lines[line]
        said += ", and the line it left was empty"

    return said


def split_off_backing(doc: Doc, line: int, voice: int) -> str | None:
    """Give a backing voice a line of its own, next to the one it was on.

    Still a backing voice -- a line with no lead is exactly how a TTML says
    "these words are only ever an answering voice" -- but its own row, so it
    can be moved, timed and read apart from anything else.
    """
    if not 0 <= line < len(doc.lines) or voice < 1:
        return None

    ln = doc.lines[line]
    k = voice - 1

    if k >= len(ln.bg):
        return None

    g = ln.bg.pop(k)
    made = Line(Group([]), [g], ln.agent, song_part=ln.song_part)
    made.start, made.end = g.span()

    doc.lines.insert(line if g.lead_in else line + 1, made)
    return "gave the backing vocal its own line"


def adlib_to_line(doc: Doc, line: int, voice: int) -> str | None:
    """Make a backing voice an ordinary line of its own, keeping its times."""
    if not 0 <= line < len(doc.lines) or voice < 1:
        return None

    ln = doc.lines[line]
    k = voice - 1

    if k >= len(ln.bg):
        return None

    g = ln.bg.pop(k)
    g.lead_in = False
    made = Line(_tidy(g), [], ln.agent, song_part=ln.song_part)
    made.start, made.end = made.span()
    at = line if (made.start is not None and (ln.lead.span()[0] is None
                  or made.start < ln.lead.span()[0])) else line + 1

    doc.lines.insert(at, made)
    if not ln.lead.syls and not ln.bg:
        del doc.lines[line if at > line else line + 1]
        return "made it a line of its own"

    return "made it an ordinary line"


def split_backing_on(doc: Doc, line: int, voice: int,
                     sep: str = ";") -> str | None:
    """Cut one backing voice into several wherever it is punctuated, times with
    the words, the separator dropped."""
    if not 0 <= line < len(doc.lines) or voice < 1:
        return None

    ln = doc.lines[line]
    k = voice - 1

    if k >= len(ln.bg):
        return None

    g = ln.bg[k]
    runs, cur = [], []

    for syl in g.syls:
        text = syl.text
        cut = sep in text

        if cut:
            text = text.replace(sep, "").rstrip()

        if text:
            cur.append(Syl(text, syl.start, syl.end, syl.part, syl.roman))

        if cut and cur:
            cur[-1].part = False

            runs.append(cur)

            cur = []

    if cur:
        runs.append(cur)

    runs = [r for r in runs if r]

    if len(runs) < 2:
        return None

    made = []

    for r in runs:
        piece = _tidy(Group(r, lead_in=g.lead_in))

        if piece.syls:
            made.append(piece)

    if len(made) < 2:
        return None

    ln.bg[k:k + 1] = made

    return f"split it into {len(made)} backing vocals"


def to_backing(doc: Doc, line: int, voice: int, to_line: int) -> str | None:
    """Make a whole line into a backing voice of another line."""
    if not 0 <= line < len(doc.lines) or not 0 <= to_line < len(doc.lines):
        return None

    if line == to_line or voice != 0:
        return None

    ln = doc.lines[line]

    if not ln.lead.syls:
        return None

    g = ln.lead
    a = g.span()[0]
    dest = doc.lines[to_line]
    b = dest.lead.span()[0]
    g.lead_in = bool(a is not None and b is not None and a < b)

    dest.bg.extend([g] + ln.bg)
    del doc.lines[line]
    return f"made it a backing vocal of line {to_line + (0 if to_line < line else -1) + 1}"


# ------------------------------------------- the same, over a row selection
def _rows_now(doc: Doc, rows) -> list:
    """Selected rows as (line object, group object) pairs, in order."""
    out = []

    for row in rows:
        line, voice = row if isinstance(row, tuple) else (row, 0)

        if not 0 <= int(line) < len(doc.lines):
            continue

        ln = doc.lines[int(line)]
        got = ln.groups()

        if 0 <= int(voice) < len(got):
            out.append((ln, got[int(voice)]))

    return out


def _where(doc: Doc, ln: Line, g: Group):
    """Where a remembered row sits NOW, or None if it has gone."""
    for i, other in enumerate(doc.lines):
        if other is ln:
            for v, grp in enumerate(other.groups()):
                if grp is g:
                    return i, v

            return None

    return None


def spread_rows(doc: Doc, rows) -> str | None:
    """Share each selected row's span out over its own syllables."""
    done = 0

    for row in rows:
        line, voice = row if isinstance(row, tuple) else (row, 0)

        if spread(doc, int(line), int(voice)):
            done += 1

    return f"spread {done} row(s)" if done else None


def merge_runs(doc: Doc, lines) -> str | None:
    """Run each unbroken stretch of the selected lines together."""
    idx = sorted({int(i) for i in lines if 0 <= int(i) < len(doc.lines)})
    runs: list[list[int]] = []

    for i in idx:
        if runs and runs[-1][-1] == i - 1:
            runs[-1].append(i)
        else:
            runs.append([i])

    runs = [r for r in runs if len(r) > 1]

    if not runs:
        return None

    done = 0

    for run in reversed(runs):
        if merge_lines(doc, run[0], len(run)):
            done += len(run)

    return (f"merged {done} lines" if len(runs) == 1
            else f"merged {done} lines into {len(runs)}")


def move_rows(doc: Doc, rows, delta: int) -> str | None:
    """Move what is selected up or down: backing voices among their line's
    voices, otherwise whole lines."""
    picks = [(int(i), int(v)) for i, v in
             ((row if isinstance(row, tuple) else (row, 0)) for row in rows)
             if 0 <= int(i) < len(doc.lines)]

    if not picks or delta == 0:
        return None

    if all(v for _i, v in picks):
        line, voice = picks[0]

        return move_backing(doc, line, voice, line,
                            voice - 2 if delta < 0 else voice)

    return move_lines(doc, sorted({i for i, _v in picks}), delta)


def adlibs_to_lines(doc: Doc, rows) -> str | None:
    """Make every selected backing voice an ordinary line of its own."""
    done = 0

    for ln, g in reversed(_rows_now(doc, rows)):
        at = _where(doc, ln, g)

        if at is None or at[1] == 0:
            continue

        if adlib_to_line(doc, at[0], at[1]):
            done += 1

    return f"made {done} ad-lib(s) ordinary lines" if done else None


def split_off_backings(doc: Doc, rows) -> str | None:
    """Give every selected backing voice a row of its own."""
    done = 0

    for ln, g in reversed(_rows_now(doc, rows)):
        at = _where(doc, ln, g)

        if at is None or at[1] == 0:
            continue

        if split_off_backing(doc, at[0], at[1]):
            done += 1

    return f"gave {done} ad-lib(s) a row of their own" if done else None


def split_backings_on(doc: Doc, rows, sep: str = ";") -> str | None:
    """Cut every selected backing voice at its punctuation."""
    done = 0

    for ln, g in reversed(_rows_now(doc, rows)):
        at = _where(doc, ln, g)

        if at is None or at[1] == 0:
            continue

        if split_backing_on(doc, at[0], at[1], sep):
            done += 1

    return f"split {done} backing vocal(s)" if done else None


def lines_to_backing(doc: Doc, lines, delta: int) -> str | None:
    """Make each selected lead line an ad-lib of its neighbour, walking outward
    so a block all answers the line outside it."""
    got = [(ln, g) for ln, g in _rows_now(doc, lines) if g is ln.lead]

    if delta > 0:
        got.reverse()

    done = 0

    for ln, g in got:
        at = _where(doc, ln, g)

        if at is None or at[1] != 0:
            continue

        if to_backing(doc, at[0], 0, at[0] + delta):
            done += 1

    return f"made {done} line(s) backing vocals" if done else None


def to_leads(doc: Doc, lines) -> str | None:
    """Fold each selected line's first backing voice into its lead."""
    done = 0

    for ln, _g in _rows_now(doc, lines):
        at = _where(doc, ln, ln.lead)

        if at is None or not ln.bg:
            continue

        if to_lead(doc, at[0], 0):
            done += 1

    return f"folded {done} backing vocal(s) into the lead" if done else None


# ------------------------------------------------------------------- words
def _word_syls(doc: Doc, line: int, voice: int, word: int):
    g = doc.group(line, voice)

    if g is None:
        return None, None

    runs = g.words()

    if not 0 <= word < len(runs):
        return g, None

    return g, runs[word]


def _with_lead(doc: Doc, lines: set) -> set:
    """Those of `lines` whose lead has words. The others are an ad-lib's own
    row (split_off_backing), and stay one whatever is taken out of them."""
    return {i for i in lines
            if 0 <= i < len(doc.lines) and doc.lines[i].lead.syls}


def _drop_empty(doc: Doc, lines: set, led: set) -> None:
    """Take the emptied voices off `lines`, and the lines left with none; in
    `led` (_with_lead, before) the first ad-lib takes an emptied lead's place."""
    for line in sorted(lines, reverse=True):
        if not 0 <= line < len(doc.lines):
            continue

        ln = doc.lines[line]
        ln.bg = [b for b in ln.bg if b.syls]

        if ln.lead.syls:
            continue

        if not ln.bg:
            del doc.lines[line]
        elif line in led:
            ln.lead, ln.bg = ln.bg[0], ln.bg[1:]


def delete_words(doc: Doc, picks) -> str | None:
    """Remove whole words, wherever they are, and a line or a voice left with
    nothing in it. Back to front: one taken out renumbers all after it."""
    want = sorted({(int(a), int(b), int(c)) for a, b, c in picks},
                  key=lambda p: (-p[0], -p[1], -p[2]))
    touched = {p[0] for p in want}
    led = _with_lead(doc, touched)
    gone = 0

    for line, voice, word in want:
        g, run = _word_syls(doc, line, voice, word)

        if g is None or not run:
            continue

        del g.syls[run[0]:run[-1] + 1]
        _tidy(g)
        gone += 1

    _drop_empty(doc, touched, led)
    return f"deleted {gone} word(s)" if gone else None


def move_words(doc: Doc, picks, to_line: int, to_voice: int,
               at: int) -> str | None:
    """Move whole words to a place among another group's words.

    The times go with them, as they do everywhere here: which words a line
    holds is a reading of the song, and when they were sung is a measurement.
    """
    want = sorted({(int(a), int(b), int(c)) for a, b, c in picks})
    dest = doc.group(to_line, to_voice)

    if dest is None or not want:
        return None

    touched = {p[0] for p in want} | {to_line}
    led = _with_lead(doc, touched)
    runs = dest.words()
    at = max(0, min(int(at), len(runs)))
    anchor = (runs[at][0] if at < len(runs) else len(dest.syls))
    taken: list = []

    for line, voice, word in sorted(want, key=lambda p: (-p[0], -p[1], -p[2])):
        g, run = _word_syls(doc, line, voice, word)

        if g is None or not run:
            continue

        if g is dest and run[0] < anchor:
            anchor -= len(run)

        taken.insert(0, g.syls[run[0]:run[-1] + 1])
        del g.syls[run[0]:run[-1] + 1]
        _tidy(g)

    if not taken:
        return None

    flat = [s for run in taken for s in run]

    for s in flat:
        s.part = True

    for run in taken:
        run[-1].part = False

    dest.syls[anchor:anchor] = flat

    _tidy(dest)
    _drop_empty(doc, touched, led)
    return f"moved {len(taken)} word(s)"
