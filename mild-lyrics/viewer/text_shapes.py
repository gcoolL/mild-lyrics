"""Text measured and wrapped, right-to-left rows included."""

from __future__ import annotations

import bisect
import itertools
import re

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QFont, QFontMetricsF, QPainter, QPixmap, QTransform

from words import language as LANG
from renderers.common import font_key

FONT_STACK = ["Outfit", "Inter", "Poppins", "Noto Sans", "Cantarell",
              "Segoe UI Variable Display", "Segoe UI", "SF Pro Display",
              "Helvetica Neue", "DejaVu Sans", "Arial"]

try:
    WGHT_AXIS = QFont.Tag("wght")

    if not hasattr(QFont, "setVariableAxis"):
        WGHT_AXIS = None
except Exception:                                  # pragma: no cover
    WGHT_AXIS = None


def device_blit(p: QPainter, pm: QPixmap, src: QRectF | None = None) -> bool:
    """Copy `pm` (made at the device's pixel ratio), or its `src` pixels, onto the same device
    pixels: under a 1.25 device scale Qt would resample even a 1:1 draw (4x the CPU). False,
    drawing nothing, when the painter is moved or the ratios differ."""
    dev, k = p.device(), pm.devicePixelRatio()

    if (k == 1.0 or dev is None or abs(dev.devicePixelRatioF() - k) > 1e-6
            or not p.transform().isIdentity()):
        return False

    r = QRectF(pm.rect()) if src is None else src

    p.save()
    p.setTransform(QTransform.fromScale(1.0 / k, 1.0 / k))
    p.drawPixmap(r, pm, r)
    p.restore()
    return True


def advance(fm: QFontMetricsF, txt: str) -> float:
    """fm.horizontalAdvance, memoised on the QFontMetricsF so it survives
    layout cache flushes and dies with the face."""
    try:
        memo = fm._adv
    except AttributeError:
        memo = fm._adv = {}

    got = memo.get(txt)

    if got is None:
        if len(memo) > 8192:
            memo.clear()

        got = memo[txt] = (cell_sum(fm, txt) if _BRAILLE.fullmatch(txt)
                           else fm.horizontalAdvance(txt))

    return got


# Box, block and braille cells do not kern or shape: a run is as wide as its
# cells added up (0 px off in eight faces). Text-art files are millions.
_BRAILLE = re.compile("[\u2500-\u259f\u2800-\u28ff]+")


def cell_widths(fm: QFontMetricsF, txt: str) -> dict:
    """Each letter's own advance, kept on the metrics, filled for txt."""
    try:
        each = fm._ch
    except AttributeError:
        each = fm._ch = {}

    for ch in set(txt) - each.keys():
        each[ch] = fm.horizontalAdvance(ch)

    return each


def cell_sum(fm: QFontMetricsF, txt: str) -> float:
    try:
        return sum(map(fm._ch.__getitem__, txt))
    except (AttributeError, KeyError):
        return sum(map(cell_widths(fm, txt).__getitem__, txt))


_METRICS: dict = {}
SHAPES_KEPT = 2048         # wrap_shape results kept on one face: a few songs' lines at a few widths


def face_metrics(font: QFont) -> QFontMetricsF:
    """QFontMetricsF for `font`, one per face, so the advance and wrap_shape
    memos hung on it outlive a layout (the ruby and romaji rows made a new
    one every time)."""
    key = font_key(font)
    fm = _METRICS.get(key)

    if fm is None:
        if len(_METRICS) > 64:
            _METRICS.clear()

        fm = _METRICS[key] = QFontMetricsF(font)

    return fm


BREAK_AFTER = "-\u2010\u2013\u2014/"     # where a word too wide for the column may be cut

HYPHEN = "-"                             # drawn after a word cut between two letters
HYPHENATED = "hyphenated"                # split_to_fit's `part` for a chunk it drew HYPHEN after


def _hyphenates(a: str, b: str) -> bool:
    """Whether a word cut between letters a and b is marked with a hyphen: both
    letters of an alphabet whose words are (Latin, Greek, Cyrillic). Not CJK, Thai
    and the like, which break anywhere unmarked, nor digits or marks."""
    return all(c.isalpha() and (c < "\u0530" or "\u1e00" <= c < "\u2000") for c in (a, b))


def _greedy_chunks(txt: str, fm: QFontMetricsF, width: float) -> list[tuple[str, bool]]:
    """txt cut into the longest runs that fit, first to last, each with whether
    a hyphen goes after it (room is left for it). Each cut is guessed from
    per-letter advances and then measured to either side, so a long run costs a
    few measurements a cut, not one per letter."""
    try:
        cum = list(itertools.accumulate(map(fm._ch.__getitem__, txt), initial=0.0))
    except (AttributeError, KeyError):
        each = cell_widths(fm, txt)
        cum = list(itertools.accumulate(map(each.__getitem__, txt), initial=0.0))

    chunks, a, n = [], 0, len(txt)
    hy = None

    if _BRAILLE.fullmatch(txt):
        def wide(i, j):
            return cum[j] - cum[i]
    else:
        measure = fm.horizontalAdvance    # unmemoised: prefixes do not recur

        def wide(i, j):
            return measure(txt[i:j])

    while a < n:
        b = max(a + 1, bisect.bisect_right(cum, cum[a] + width) - 1)

        while b > a + 1 and wide(a, b) > width:
            b -= 1

        while b < n and wide(a, b + 1) <= width:
            b += 1

        if b < n:
            # Ended after its last hyphen or dash where it has one: "Na-na-na-na-" / "na",
            # not "Na-na-na-na-n" / "a".
            cut = next((k for k in range(b, a + 1, -1) if txt[k - 1] in BREAK_AFTER), None)
            mark = False

            if cut is not None:
                b = cut
            elif _hyphenates(txt[b - 1], txt[b]):
                # Cut between two letters: marked, "Supercalifragi-" / "listic" (2026-12-08:
                # was "Supercalifragil" / "istic", read as two words).
                if hy is None:
                    hy = fm.horizontalAdvance(HYPHEN)

                k = b

                while k > a + 1 and wide(a, k) + hy > width:
                    k -= 1

                if wide(a, k) + hy <= width and _hyphenates(txt[k - 1], txt[k]):
                    b, mark = k, True

            chunks.append((txt[a:b], mark))
        else:
            chunks.append((txt[a:b], False))

        a = b

    return chunks


def split_to_fit(piece: tuple, fm: QFontMetricsF, width: float) -> list[tuple]:
    """Break one timed fragment into chunks that each fit the column.

    Japanese and Chinese lines carry no spaces, so the whole line arrives as a
    single unbreakable token and used to run straight off the right edge. Split
    it per character and interpolate the timings across the pieces.
    """
    s, e, txt, part = piece

    if len(txt) < 2 or advance(fm, txt) <= width:
        return [piece]

    chunks = _greedy_chunks(txt, fm, width)

    if len(chunks) < 2:
        return [piece]

    timed = isinstance(s, (int, float)) and isinstance(e, (int, float)) and e > s
    out, t, total = [], s, len(txt)

    for i, (c, mark) in enumerate(chunks):
        last = i == len(chunks) - 1
        end = e if last or not timed else t + (e - s) * len(c) / total

        out.append((t, end, c + HYPHEN, HYPHENATED) if mark else (t, end, c, part if last else True))

        t = end

    return out


NO_LEAD = set(",.!?;:)]}\u2019\u201d\u3001\u3002\uff0c\uff0e\uff01\uff1f"
              "\uff1b\uff1a\uff09\u300d\u300f\u3011\u3009\u300b")


def _leads_badly(word) -> bool:
    txt = "".join(pc[2] for _i, _c, pc in word).lstrip()

    return bool(txt) and txt[0] in NO_LEAD


SPACED_MARKS = set("?!:;")


def _glues_back(word) -> bool:
    """Whether a word is drawn against the one before without a space: only a
    word that is nothing but marks (not ? ! : ;)."""
    txt = "".join(pc[2] for _i, _c, pc in word).strip()

    return (_leads_badly(word) and txt[0] not in SPACED_MARKS
            and not any(c.isalnum() for c in txt))


def wrap_shape(pieces, fm: QFontMetricsF, width: float, align: str):
    """Where the words go, with no clock: rows of (x, advance, text, piece,
    chunk) plus split piece lengths, memoised on the font metrics."""
    try:
        memo = fm._shape
    except AttributeError:
        memo = fm._shape = {}

    key = (tuple((pc[2], bool(pc[3])) for pc in pieces), int(width), align)
    got = memo.get(key)

    if got is not None:
        return got

    if len(memo) > SHAPES_KEPT:          # every line of every song played stayed (2026-12-06)
        memo.clear()

    words: list[list] = []
    cur: list = []

    for i, pc in enumerate(pieces):
        cur.append((i, 0, pc))
        if not pc[3]:
            words.append(cur)

            cur = []

    if cur:
        words.append(cur)

    chunks: dict = {}
    rows: list[list] = [[]]
    x = 0.0
    last_word = len(words) - 1
    glued = [wi + 1 < len(words) and _glues_back(words[wi + 1])
             for wi in range(len(words))]
    prev_at = None

    for wi, word in enumerate(words):
        adv = [advance(fm, pc[2]) for _i, _c, pc in word]
        core = sum(adv)
        atomic = True

        if core > width:
            grown = []

            for i, _c, pc in word:
                subs = split_to_fit(pc, fm, width)

                if len(subs) > 1:              # its letters' count: the timing's share
                    chunks[i] = [len(sub[2]) - (sub[3] is HYPHENATED) for sub in subs]

                grown += [(i, ci, sub) for ci, sub in enumerate(subs)]

            word = grown
            adv = None
            atomic = False
        elif x + core > width and rows[-1]:
            carry = []

            if (_leads_badly(word) and prev_at is not None
                    and prev_at[0] == len(rows) - 1 and prev_at[1] > 0):
                carry = rows[-1][prev_at[1]:]

                del rows[-1][prev_at[1]:]

            rows.append([])

            x = 0.0

            for _x, w, t, i, ci in carry:
                rows[-1].append((x, w, t, i, ci))
                x += w

        prev_at = (len(rows) - 1, len(rows[-1]))
        last_piece = len(word) - 1

        for j, (i, ci, (s, e, txt, part)) in enumerate(word):
            if j == last_piece and wi < last_word and not glued[wi]:
                txt += " "

                w = advance(fm, txt)
            elif adv is not None:
                w = adv[j]
            else:
                w = advance(fm, txt)

            if not atomic and x + w > width and rows[-1]:
                rows.append([])

                x = 0.0

            rows[-1].append((x, w, txt, i, ci))
            x += w

    if LANG.is_rtl("".join(pc[2] for pc in pieces)):
        rows = [rtl_row(row, fm, width, align) for row in rows]
    elif align != "left":
        for row in rows:
            if not row:
                continue

            rw = row[-1][0] + advance(fm, row[-1][2].rstrip())
            slack = max(0.0, width - rw)
            dx = slack if align == "right" else slack / 2
            row[:] = [(x + dx, w, t, i, ci) for x, w, t, i, ci in row]

    memo[key] = (rows, chunks)

    return rows, chunks


def rtl_row(row, fm: QFontMetricsF, width: float, align: str) -> list:
    """A row turned round for a right-to-left line: leading spaces, ZWJ at
    Arabic joins, LTR runs kept in order; alignment mirrored."""
    ents = [list(en) for en in row]

    for a, b in zip(ents, ents[1:]):
        if not a[2].endswith(" ") and LANG.joins(a[2], b[2]):
            a[2] += LANG.ZWJ

            b[2] = LANG.ZWJ + b[2]

    words, cur = [], []

    for en in ents:
        txt = en[2]

        if txt.endswith(" "):
            en[2] = " \u200e" + txt[:-1]

        cur.append(en)
        if txt.endswith(" "):
            words.append(cur)

            cur = []

    if cur:
        words.append(cur)

    ltr = [LANG.strong_ltr("".join(en[2] for en in wd)) for wd in words]
    segs, k = [], 0

    while k < len(words):
        if ltr[k]:
            end = k

            for j in range(k + 1, len(words)):
                if ltr[j]:
                    end = j
                elif LANG.is_rtl("".join(en[2] for en in words[j])):
                    break

            segs.append([en for wd in words[k:end + 1] for en in wd])

            k = end + 1
        else:
            segs.append(list(reversed(words[k])))
            k += 1

    out, x = [], 0.0

    for seg in reversed(segs):
        for _x, _w, txt, i, ci in seg:
            w = advance(fm, txt)

            out.append((x, w, txt, i, ci))
            x += w

    if not out:
        return out

    lead = out[0][1] - advance(fm, out[0][2].lstrip())
    ink = x - lead

    if align == "right":
        dx = -lead
    elif align == "centre":
        dx = max(0.0, width - ink) / 2 - lead
    else:
        dx = max(-lead, width - x)

    return sorted(((x + dx, w, t, i, ci) for x, w, t, i, ci in out),
                  key=lambda en: (en[3], en[4]))


def stamp_rows(shape, pieces):
    """A shape, with this document's times written onto it.

    The arithmetic for a split piece is split_to_fit's own, character by
    character, and the untimed case falls out the same way it does there: the
    first chunk carries the whole span and the rest are empty at the end of it.
    """
    rows, chunks = shape
    times: dict = {}

    for i, lens in chunks.items():
        s, e, txt, _part = pieces[i]
        timed = (isinstance(s, (int, float)) and isinstance(e, (int, float))
                 and e > s)
        total = sum(lens)
        out, t = [], s

        for ci, n in enumerate(lens):
            last = ci == len(lens) - 1
            end = e if last or not timed else t + (e - s) * n / total

            out.append((t, end))

            t = end

        times[i] = out

    out_rows = []

    for row in rows:
        line = []

        for x, w, txt, i, ci in row:
            got = times.get(i)

            if got is None:
                s, e = pieces[i][0], pieces[i][1]
            else:
                s, e = got[ci]

            line.append((x, w, txt, s, e))

        out_rows.append(line)

    return out_rows


def SL_norm(t: str) -> str:
    return re.sub(r"[^0-9a-z\u3040-\u30ff\u4e00-\u9fff]", "", (t or "").lower())


def fmt_time(sec: float) -> str:
    sec = max(0, int(sec))

    return f"{sec // 60}:{sec % 60:02d}"


def wrap_parts(fm: QFontMetricsF, parts, sep: str, width: float,
               maxrows: int = 3) -> list:
    """Wrap a line that is a row of parts, keeping the parts apart; the last
    row may run long rather than elide."""
    rows, cur = [], ""

    for part in parts:
        joined = f"{cur}{sep}{part}" if cur else part

        if cur and fm.horizontalAdvance(joined) > width \
                and len(rows) + 1 < maxrows:
            rows.append(cur)

            cur = part
        else:
            cur = joined

    if cur:
        rows.append(cur)

    return rows or [""]


def wrap_rows(fm: QFontMetricsF, text: str, width: float, maxrows: int = 2,
              elide: bool = True) -> list[str]:
    """Greedy word wrap. Overflow piles onto the last row, which is then elided.

    `elide=False` leaves that row over-long on purpose, for a caller that would
    rather scroll it than cut it. A still image has no such option, so the share
    card keeps the ellipsis.
    """
    rows, cur = [], ""

    for w in text.split():
        joined = f"{cur} {w}".strip()

        if cur and advance(fm, joined) > width:
            if len(rows) + 1 == maxrows:
                cur = joined
            else:
                rows.append(cur)

                cur = w
        else:
            cur = joined

    if cur:
        rows.append(cur)

    if elide and rows and advance(fm, rows[-1]) > width:
        rows[-1] = fm.elidedText(rows[-1], Qt.TextElideMode.ElideRight, width)

    return rows[:maxrows] or [""]
