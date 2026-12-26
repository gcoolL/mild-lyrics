"""Braccato: Better Lyrics' word-by-word renderer (better-lyrics/braccato,
packages/core at 0079206), drawn here. Each word is swept letter by letter,
the letters ride a small wave, the first syllable of a word wobbles, and the
column scrolls with a stagger. See docs/notes/mild-lyrics/braccato.md."""

import math
import re
from collections import OrderedDict

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (QBrush, QColor, QImage, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPixmap)

from . import word_ink as WI
from .common import _blur, _playing, adv, blit, blit_faded, font_key, mono
from .easing import _bezier
from .spicy import Spicy
from .spicy_curves import _gauss, _rtl

# CSS's named curves, and the scroll's cubic-bezier(0.86, 0, 0.2, 1).
EASE = _bezier(0.25, 0.1, 0.25, 1.0)
EASE_IN = _bezier(0.42, 0.0, 1.0, 1.0)
EASE_OUT = _bezier(0.0, 0.0, 0.58, 1.0)
EASE_IN_OUT = _bezier(0.42, 0.0, 0.58, 1.0)
SCROLL_EASE = _bezier(0.86, 0.0, 0.2, 1.0)

# Scripts whose letters join: drawn whole, swept by a gradient, no wave
# (text.ts testJoiningScript: Arabic, Syriac, N'Ko, Mongolian, Adlam,
# Mandaic, Hanifi Rohingya).
_JOINING = re.compile("[؀-ۿ܀-ݏݐ-ݿ߀-߿"
                      "ࡀ-࡟ࡰ-ࣿ᠀-᢯ﭐ-﷿"
                      "ﹰ-﻿\U00010d00-\U00010d3f\U0001e900-\U0001e95f]")

# The instrumental icon (instrumental.ts), in its 24-unit viewBox.
NOTE_D = ("M10 21q-1.65 0-2.825-1.175T6 17t1.175-2.825T10 13q.575 0 1.063.138"
          "t.937.412V4q0-.425.288-.712T13 3h4q.425 0 .713.288T18 4v2q0 .425"
          "-.288.713T17 7h-3v10q0 1.65-1.175 2.825T10 21")
WAVE_CP = (2.0, 4.0, 2.0, 4.0)      # the wave's control y's, the "high" path


def svg_path(d: str) -> QPainterPath:
    """An SVG path's d (M L H V Q T Z, either case) as a QPainterPath."""
    toks = re.findall(r"[MmLlHhVvQqTtZz]|-?(?:\d+\.?\d*|\.\d+)", d)
    path = QPainterPath()
    x = y = 0.0
    cx = cy = None              # the last quadratic control, for T
    cmd, i = "M", 0
    sx = sy = 0.0

    def num():
        nonlocal i

        v = float(toks[i])

        i += 1
        return v

    while i < len(toks):
        if toks[i].isalpha():
            cmd = toks[i]

            i += 1
            if cmd in "Zz":
                path.closeSubpath()

                x, y, cx = sx, sy, None

                continue

        rel = cmd.islower()
        c = cmd.upper()

        if c == "M":
            nx, ny = num(), num()
            x, y = (x + nx, y + ny) if rel else (nx, ny)

            path.moveTo(x, y)

            sx, sy, cx = x, y, None
            cmd = "l" if rel else "L"
        elif c == "L":
            nx, ny = num(), num()
            x, y = (x + nx, y + ny) if rel else (nx, ny)

            path.lineTo(x, y)

            cx = None
        elif c == "H":
            v = num()
            x = x + v if rel else v

            path.lineTo(x, y)

            cx = None
        elif c == "V":
            v = num()
            y = y + v if rel else v

            path.lineTo(x, y)

            cx = None
        elif c == "Q":
            ax, ay, nx, ny = num(), num(), num(), num()

            if rel:
                ax, ay, nx, ny = x + ax, y + ay, x + nx, y + ny

            path.quadTo(ax, ay, nx, ny)

            cx, cy, x, y = ax, ay, nx, ny
        elif c == "T":
            nx, ny = num(), num()

            if rel:
                nx, ny = x + nx, y + ny

            ax, ay = (2 * x - cx, 2 * y - cy) if cx is not None else (x, y)

            path.quadTo(ax, ay, nx, ny)

            cx, cy, x, y = ax, ay, nx, ny
        else:
            i += 1

    return path


NOTE = svg_path(NOTE_D)


class _Part:
    """One timed piece of a line, as Braccato's word span: where it sits, its
    letters (None for a joining or right-to-left word), its word group."""

    __slots__ = ("row", "x", "w", "core", "s", "e", "letters", "group",
                 "long", "waves", "place")

    def __init__(self, row, x, w, core, s, e, letters, group, flat, place) -> None:
        self.row, self.x, self.w, self.core = row, x, w, core
        self.place = place          # as _Frag's
        self.s, self.e, self.letters, self.group = s, e, letters, group
        d = (e - s) if (s is not None and e is not None and not flat) else 0.0
        self.long = d > Braccato.LONG_WORD
        self.waves = Braccato.wave_plan(len(letters), max(0.0, d)) if letters else ()


class _Group:
    """A word (pieces glued together): the wobble moves all of it, started by
    its first piece, about its own middle."""

    __slots__ = ("row", "x0", "x1", "s")

    def __init__(self, row, x0, x1, s) -> None:
        self.row, self.x0, self.x1, self.s = row, x0, x1, s


class _Box:
    """One of Braccato's line divs: a main line, its background vocals under
    it, its timing and its place in the column."""

    __slots__ = ("members", "t", "d", "kind", "y", "h", "tops", "end")

    def __init__(self, members, kind) -> None:
        self.members, self.kind = members, kind
        self.t = self.d = None
        self.y = self.h = 0.0
        self.tops = []
        self.end = None


class Braccato(Spicy):
    """Better Lyrics' renderer, timed off the song clock alone (it is a set of
    Web Animations seeked to the song): a line is 95% until it plays; a word's
    highlight sweeps in letter by letter over 1.6x its length, glowing; its
    letters rise 0.05em and settle at 0.02em; past lines fade back."""

    name = "Braccato"
    scrolls = False

    # variables.css / animationConfig.ts defaults, ems where they were rems
    # against Braccato's 3rem lyric size.
    SCALE = 0.95
    SCALE_DUR = 0.166
    INACTIVE = 0.3
    BG_INACTIVE = 0.3 * 0.78
    BG_SIZE = 0.75
    LINE_HEIGHT = 1.333
    PAD = 2.0 / 3.0                 # 2rem a side, in ems
    SIDE_PAD = 0.25
    BG_GAP = 0.1
    SWIPE_LEAD = 0.1
    SWIPE_LEN = 1.6
    SOFT = 0.1                      # the sweep's soft edge, of the word
    FADE_IN = 0.33
    FADE_OUT = 0.5
    GLOW_R = 0.8 / 3.0              # 0.8rem
    GLOW_ALPHA = 0.5
    GLOW_RATIO = 1.2
    GLOW_MIN = 1.2
    WOBBLE_DUR = 1.0
    WOBBLE_X = 0.05
    WOBBLE_SX = 0.025
    WOBBLE_PEAK = 0.125
    WOBBLE_SETTLE = 0.75
    WAVE_UP = 0.05
    WAVE_SETTLE = 0.02
    WAVE_DUR = 0.9
    WAVE_CREST = 0.4
    EMPH_SCALE = 1.11
    LONG_WORD = 1.5
    LINE_GRACE = 0.05
    SCROLL_AHEAD = 0.5              # --blyrics-scroll-timing-offset
    EARLY_SCROLL = 0.54
    ENDING = 0.5
    SCROLL_RATIO = 0.37
    DEADBAND = 2.0
    HAND_RATE = 24.0                # hand scroll's ease, per second
    ROMAN_ALPHA = 0.6
    CREDITS_DIM, CREDITS_LIT = 0.2, 0.85
    FILL_FADE = 0.15
    WAVE_OSC = 1.25
    DRASTIC = 1.0

    def __init__(self, view) -> None:
        self._em_now = 48.0

        super().__init__(view)

    def rest(self) -> None:
        super().rest()
        self._stills.clear()

        self._still_bytes = 0

        self._notes.clear()
        self._warmed.clear()        # warmed into the word pictures just dropped

    def _reset(self) -> None:
        super()._reset()

        self.top = None             # the column's scrollTop, content px
        self.user_top = None        # where the hand has the column now
        self.user_want = None       # and where the wheel is taking it
        self._hand_at = None
        self.anims: dict = {}       # box index -> [(delta, t0, dur)]
        self.committed = ()
        self._stand = None          # after split_off: where the first box stands, screen px
        self._parts: dict = {}
        self._stills: OrderedDict = OrderedDict()
        self._still_bytes = 0
        self._notes: dict = {}
        self._boxes = []
        self._box_divs = None       # (lines, n, divs, gaps), see boxes
        self._warmed: dict = {}     # line -> its rows when _warm was done
        self._box_key = None

    # ------------------------------------------------------------- the type
    def em(self, width: float) -> float:
        return self._em_now

    def _em_for(self, width: float) -> float:
        """--blyrics-font-size 3rem (48px), narrowed with a small window, times
        Text size."""
        k = self.knob("font_scale", 1.0)

        if not self.v.synced:
            return max(14.0, min(32.0, width * 0.05)) * k

        return max(24.0, min(48.0, width * 0.075)) * k

    @classmethod
    def _pitch(cls, font, fm, px: float):
        """line-height 1.333, the glyph box centred in it."""
        pitch = px * cls.LINE_HEIGHT

        return pitch, (pitch - fm.height()) / 2 + fm.ascent()

    def _lay_width(self, width: float) -> float:
        """The width handed to Spicy.lay so it wraps at the content box,
        width less 0.25em a side (it wraps at 95% of what it is given)."""
        return max(1.0, width - 2 * self.SIDE_PAD * self._em_now) / 0.95

    # ----------------------------------------------------------- the words
    def parts_of(self, i: int, lay):
        """Line `i`'s pieces and word groups, cached against its layout. A
        line-synced line's pieces have no length (Braccato's zero-duration
        words): they fade in, and their letters rise together."""
        rows, fm, font = lay[0], lay[1], lay[5]
        flat = not self.v.lines[i].get("pieces")
        hit = self._parts.get(i)

        if hit is not None and hit[0] is rows:
            return hit[1], hit[2]

        parts, groups = [], []

        for r_i, row in enumerate(rows):
            for run in self.words_of(row):
                inked = [(k, f) for k, f in run if f[2].strip()]

                if not inked:
                    continue

                text = "".join(f[2] for _k, f in inked)
                lettered = not (_JOINING.search(text) or _rtl(text))
                g_at = len(groups)
                gx0 = gx1 = None

                for k, (x, _w, txt, s, e) in inked:
                    core = txt.strip()

                    x += adv(fm, txt[:len(txt) - len(txt.lstrip())])

                    w = adv(fm, core)
                    letters = self._letters(core, fm, font) if lettered else None

                    parts.append(_Part(r_i, x, w, core, s, e, letters, g_at, flat,
                                       (r_i, k, WI.split_before(row, k))))

                    gx0 = x if gx0 is None else min(gx0, x)
                    gx1 = x + w if gx1 is None else max(gx1, x + w)

                groups.append(_Group(r_i, gx0, gx1, inked[0][1][3]))

        self._parts[i] = (rows, parts, groups)

        return parts, groups

    @classmethod
    def wave_plan(cls, n: int, d: float):
        """letterPlans.planLetterWave: (delay after the piece's start, length)
        of each letter's wave, cresting as the sweep finishes lighting it."""
        if n <= 0:
            return ()

        if d <= 0:
            return tuple((0.0, cls.WAVE_DUR) for _ in range(n))

        rise = cls.WAVE_DUR * cls.WAVE_CREST
        out = []

        for k in range(n):
            begin = d * (k / n + 0.1)
            finish = d * ((k + 1) / n + 0.2)
            lighting = max(finish - begin, 0.001)
            touched = begin - d * cls.SWIPE_LEAD

            if lighting > rise:
                out.append((touched, lighting / cls.WAVE_CREST))
            else:
                out.append((touched + lighting - rise, cls.WAVE_DUR))

        return tuple(out)

    def wave_at(self, part: _Part, k: int, pos: float):
        """(lift in ems, scale) of letter `k` of `part` at `pos`."""
        delay, dur = part.waves[k]
        tau = pos - part.s - delay

        if tau <= 0:
            return 0.0, 1.0

        u = min(1.0, tau / dur)
        emph = (self.EMPH_SCALE - 1.0) * self.knob("pop", 1.0) if part.long else 0.0

        if u < self.WAVE_CREST:
            f = EASE_IN_OUT(u / self.WAVE_CREST)
            up, sc = self.WAVE_UP * f, 1.0 + emph * f
        else:
            f = EASE_OUT((u - self.WAVE_CREST) / (1.0 - self.WAVE_CREST))
            up = self.WAVE_UP + (self.WAVE_SETTLE - self.WAVE_UP) * f
            sc = 1.0 + emph * (1.0 - f)

        return up * self.knob("rise", 1.0), sc

    def wobble_at(self, g: _Group, pos: float):
        """(shift in ems, scaleX) of a word group's wobble at `pos`."""
        if g.s is None or pos <= g.s:
            return 0.0, 1.0

        p = EASE(min(1.0, (pos - g.s) / self.WOBBLE_DUR))
        k = self.knob("pop", 1.0)

        if p < self.WOBBLE_PEAK:
            f = p / self.WOBBLE_PEAK
        elif p < self.WOBBLE_SETTLE:
            f = 1.0 - EASE_IN_OUT((p - self.WOBBLE_PEAK)
                                  / (self.WOBBLE_SETTLE - self.WOBBLE_PEAK))
        else:
            return 0.0, 1.0

        return self.WOBBLE_X * f * k, 1.0 + self.WOBBLE_SX * f * k

    def sweep(self, part: _Part, pos: float, line_synced: bool, gone):
        """(start, end) of the highlight's gradient across the piece, in
        shares of its width: lit before start, clear past end."""
        if line_synced or gone is not None:
            return 2.0, 2.0

        d = (part.e - part.s) if part.e is not None else 0.0

        if d <= 0:
            return 2.0, 2.0

        e = min(1.5, (pos - part.s) / d)

        return e - self.SOFT * self.knob("edge", 1.0), e

    # ------------------------------------------------------------ the boxes
    def boxes(self, lays, H: float):
        """The column's line divs, laid out: main lines with their background
        vocals, the gaps, the credits; y from the content's top. Kept between
        frames: the divs and their times for the lines, their places for what
        they hang on (heights, size, spacing, the gaps' room). Built afresh
        every frame they cost ~0.6 ms of a 4 ms frame at 240 Hz."""
        v = self.v
        lines = v.lines
        em = self._em_now
        pad = self.PAD * em * self.knob("line_spacing", 1.0)
        pos = getattr(self, "_pos", 0.0)
        ratio = self.knob("focus_height", self.SCROLL_RATIO)
        held = self._box_divs

        # The list itself is held, so an equal id is the same list; lines are
        # built afresh on any change (build_lines), never retimed in place.
        if held is None or held[0] is not lines or held[1] != len(lines):
            held = self._box_divs = (lines, len(lines), *self._divs(lines))
            self._box_key = None        # new boxes: placed again though the heights be the same

        out, dots = held[2], held[3]
        key = (em, pad, H, ratio,
               tuple(v.gap_open(b.members[0], pos) for b in dots),
               tuple(lay[2] for lay in lays))

        if key == self._box_key:
            return out

        self._box_key = key
        first_h = None
        y = 0.0

        for b in out:
            room = v.gap_open(b.members[0], pos) if b.kind == "dots" else 1.0
            tops, yy = [], pad * room

            for n, i in enumerate(b.members):
                if n:
                    yy += self.BG_GAP * em

                tops.append(yy)
                yy += (em * self.LINE_HEIGHT * room if b.kind == "dots"
                       else lays[i][2])

            b.tops, b.h = tops, yy + pad * room

            if first_h is None:
                first_h = b.h

            b.y = y

            y += b.h

        ratio = self.knob("focus_height", self.SCROLL_RATIO)
        lead = max(0.0, H * ratio - (first_h or 0.0) / 2)

        for b in out:
            b.y += lead

        self._content = y + lead

        return out

    def _divs(self, lines):
        """boxes' divs for `lines`, timed, and the gaps among them: (divs,
        gaps)."""
        out = []

        for i, ln in enumerate(lines):
            if (ln.get("background") and out and out[-1].kind == "line"
                    and ln.get("_song") == lines[i - 1].get("_song")):
                out[-1].members.append(i)
                continue

            kind = ("credits" if ln.get("credits") else
                    "dots" if ln.get("dots") else "line")

            out.append(_Box([i], kind))

        for b in out:
            ss = [lines[i].get("start") for i in b.members
                  if lines[i].get("start") is not None]
            es = [lines[i].get("end") for i in b.members
                  if lines[i].get("end") is not None]

            if ss and b.kind != "credits":
                b.t = min(ss)
                b.d = max(0.0, (max(es) if es else b.t) - b.t)

        timed = [b for b in out if b.t is not None]

        for k, b in enumerate(timed):
            nxt = timed[k + 1].t if k + 1 < len(timed) else math.inf
            b.end = max(nxt, b.t + b.d + self.LINE_GRACE)

        return out, [b for b in out if b.kind == "dots"]

    def take_lines(self, pairs: dict, n: int, lines: list) -> None:
        super().take_lines(pairs, n, lines)

        if self.anims:              # kept by box
            box = {i: k for k, b in enumerate(self._divs(lines)[0]) for i in b.members}
            self.anims = {box[pairs[b.members[0]]]: self.anims[k] for k, b in enumerate(self._boxes)
                          if k in self.anims and pairs.get(b.members[0]) in box}

        self.committed = tuple(pairs[i] for i in self.committed if i in pairs)
        self._aimed_at = pairs.get(getattr(self, "_aimed_at", None))

    def split_off(self, pairs: dict, n: int, first: int, by: float, key, j) -> None:
        super().split_off(pairs, n, first, by, key, j)

        k = next((k for k, b in enumerate(self._boxes) if first in b.members), None)

        if not first or k is None or self.top is None:
            return

        self._stand = self._boxes[k].y - self.top

    def rest_top(self, i: int) -> float | None:
        for b in self._boxes:
            if i in b.members and self.top is not None:
                k = b.members.index(i)

                return b.y + (b.tops[k] if k else 0.0) - self.top

        return None

    def box_scale(self, b: _Box, pos: float) -> float:
        """The line's enter and exit transforms (scale 0.95 to 1 and back)."""
        if getattr(self.v, "calm", False):
            return 1.0

        if b.t is None or pos < b.t:
            return self.SCALE

        span = 1.0 - self.SCALE

        if pos < b.end:
            return self.SCALE + span * EASE(min(1.0, (pos - b.t) / self.SCALE_DUR))

        return 1.0 - span * EASE(min(1.0, (pos - b.end) / self.SCALE_DUR))

    # ------------------------------------------------------------ the scroll
    def _focused(self, boxes, st: float):
        # Overlapping lines scroll at "next start": a line still sung lets go
        # of the column once the next one begins, as the stack does.
        at_start = self.knob("scroll_when", "") == "next start"
        timed = [b for b in boxes if b.t is not None and b.kind != "credits"]
        out = []

        for k, b in enumerate(timed):
            nxt = timed[k + 1].t if k + 1 < len(timed) else math.inf

            if st >= b.t - self.EARLY_SCROLL and (
                    st < nxt or (not at_start and st < b.t + b.d)):
                out.append(b)

        return out

    def _aimed(self, boxes, followed):
        """The boxes the column aims at: `followed`, or the one holding the
        neighbour line Off by one picked instead (view.troll_aim)."""
        aim = getattr(self.v, "troll_aim", None)

        if aim is None or self.knob("off_by_one", 0.0) <= 0:
            return followed

        i = followed[-1].members[0]
        j = aim(i)

        if j == i:
            return followed

        for b in boxes:
            if j in b.members:
                return [b]

        return followed

    def _target(self, boxes, followed, st: float, H: float) -> float:
        """scrollViewport.computeActiveLinesScrollTop, with no insets."""
        lead = followed[-1]
        sung = [b for b in followed
                if b is lead or st < b.t + b.d - self.ENDING]
        running = [b for b in sung if b.t is not None and b.t <= st < b.t + b.d]
        begun = [b for b in sung if b.t is not None and b.t <= st]
        anchor = (running or begun or sung)[-1]

        def clamp_to(top, b):
            return min(max(top, b.y + b.h - H), b.y)

        ratio = self.knob("focus_height", self.SCROLL_RATIO)
        avg = sum(b.y + b.h / 2 for b in sung) / len(sung)
        last = clamp_to(avg - H * ratio, sung[-1])
        first = min(last, sung[0].y)

        return max(0.0, clamp_to(first, anchor))

    def _start_scroll(self, boxes, lead_i: int, frm: float, to: float,
                      H: float, now: float, continues: bool) -> None:
        """lineScroll.planLineScroll: every line in sight at either end jumps
        and glides back over its own time, those further below the latest."""
        delta = to - frm
        lead = boxes[lead_i]
        steps = [abs(lead.y - boxes[j].y) for j in (lead_i - 1, lead_i + 1)
                 if 0 <= j < len(boxes)]
        step = min(steps) if steps else lead.h
        stagger = 0.0 if getattr(self.v, "calm", False) else 1.0 if continues else min(1.0, step / max(1e-6, abs(delta)))
        lo, hi = min(frm, to), max(frm, to) + H
        active_ms = 750 + math.log(2) * 80 + 20

        for j, b in enumerate(boxes):
            if b.y + b.h < lo or b.y > hi:
                continue

            rel = j - lead_i
            n = abs(rel)
            above = (rel < 0) == (delta > 0) if rel else None

            if above is None:
                ms = active_ms
            elif above:
                ms = 750 + min(n, 6) * 20
            else:
                ms = 750 + math.log(n + 2) * 80 + (n + 1) * 20

            ms = active_ms + (ms - active_ms) * stagger

            self.anims.setdefault(j, []).append((delta, now, ms / 1000.0))

    def _glide(self, j: int, now: float) -> float:
        """What box `j`'s running scroll animations add to its y now."""
        runs = self.anims.get(j)

        if not runs:
            return 0.0

        off, keep = 0.0, []

        for delta, t0, dur in runs:
            k = (now - t0) / dur if dur > 0 else 1.0

            if k >= 1.0:
                continue

            keep.append((delta, t0, dur))
            off += delta * (1.0 - SCROLL_EASE(max(0.0, k)))

        if keep:
            self.anims[j] = keep
        else:
            self.anims.pop(j, None)

        return off

    def _scroll(self, boxes, pos: float, playing: bool, H: float, now: float):
        """autoScroll.scrollToFocusedLines on Braccato's clock; returns the
        lead box's index or None."""
        # Scroll ahead; the Braccato preset gives Braccato's own 0.5s.
        st = pos + float(self.knob("scroll_lead", self.SCROLL_AHEAD) or 0.0)
        last, self.last_pos = self.last_pos, pos
        jumped = last is not None and (abs(pos - last) > self.DRASTIC
                                       or (not playing and pos != last))
        v = self.v

        if jumped and self.user_top is not None:
            v.user_scroll_until = 0.0

        if mono() < getattr(v, "user_scroll_until", 0.0):
            return None

        was_user = self.user_top is not None

        if was_user:
            self.top, self.user_top, self.user_want = self.user_top, None, None

        focused = self._focused(boxes, st)
        followed = focused or [b for b in boxes if b.kind != "credits"][:1]

        if not followed:
            return None

        lead = followed[-1]
        lead_i = boxes.index(lead)
        fresh = any(b.t is not None and st >= b.t
                    and b.members[0] not in self.committed for b in focused)
        aimed = self._aimed(boxes, followed)

        if (self.knob("off_by_one", 0.0) > 0
                and aimed[0].members[0] != getattr(self, "_aimed_at", None)):
            fresh = True        # a re-roll (or back) is a move of its own

        self._aimed_at = aimed[0].members[0]

        if self.top is None:
            self.top = self._target(boxes, aimed, st, H)
            self.committed = tuple(b.members[0] for b in followed)

            return lead_i

        if not (jumped or fresh or was_user):
            return lead_i

        self.committed = tuple(b.members[0] for b in followed)
        to = self._target(boxes, aimed, st, H)

        if abs(to - self.top) > self.DEADBAND:
            self._start_scroll(boxes, lead_i, self.top, to, H, now,
                               not (jumped or was_user))

            self.top = to

        return lead_i

    def wheel(self, dy: float) -> bool:
        if not self.v.synced or self.top is None:
            return False

        if self.user_top is None:
            self.user_top, self._hand_at = self.top, self.now()

        base = self.user_want if self.user_want is not None else self.user_top
        hi = max(0.0, getattr(self, "_content", 0.0))
        self.user_want = max(0.0, min(hi, base - dy * 0.8))

        return True

    def _hand(self, now: float) -> None:
        """Ease the hand-held top toward where the wheel sent it."""
        if self.user_top is None or self.user_want is None:
            return

        dt = max(0.0, min(0.1, now - (self._hand_at or now)))

        self.user_top += ((self.user_want - self.user_top)
                          * (1.0 - math.exp(-dt * self.HAND_RATE)))
        if abs(self.user_want - self.user_top) < 0.3:
            self.user_top = self.user_want

    def animating(self) -> bool:
        return (bool(self.anims) or self.hunt_moving()
                or (self.user_want is not None
                    and self.user_top != self.user_want))

    # ------------------------------------------------------------ the paint
    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v
        self._em_now = self._em_for(width)

        if not v.synced:
            self._static(p, x0, width, H)
            return

        self._rebase()

        now = self.now()
        pos = v.position() - v.track_offset()
        self._pos = pos
        playing = _playing(v)
        lines = v.lines
        v.content_h = 0.0

        if not lines:
            v.line_rects = []

            return

        self._cq = width / 100.0
        self._em = self._em_now
        lw = self._lay_width(width)
        lays = self.lays_all(lw, len(lines))
        boxes = self._boxes = self.boxes(lays, H)
        stand, self._stand = self._stand, None

        if stand is not None and self.top is not None:
            up = boxes[0].y - stand - self.top

            self.top += up
            if self.user_top is not None:
                self.user_top += up

            if self.user_want is not None:
                self.user_want += up

        # Current line position too: a change re-aims now, not at the next line
        geom = (int(width), int(H), self.knob("focus_height", self.SCROLL_RATIO))

        if geom != getattr(self, "_geom", geom):
            self.top, self.anims = None, {}

        self._geom = geom
        lead = self._scroll(boxes, pos, playing, H, now)

        self._hand(now)

        self._hand_at = now
        v.focus_idx = boxes[lead].members[0] if lead is not None else -1
        top = self.user_top if self.user_top is not None else (self.top or 0.0)
        # Lost scrolling: the column looks away and back (Renderer.hunt_shift).
        ratio = self.knob("focus_height", self.SCROLL_RATIO)
        hunt = self.hunt_shift(top + H * ratio, -H * 0.25,
                               max(H * 0.25, self._content - H * 0.30), H)

        top += hunt

        ox = x0 + self.SIDE_PAD * self._em_now
        pair = self.joined()
        last_end = max((b.t + b.d for b in boxes if b.t is not None), default=None)
        pin_i = self.credits_index()
        new, came = self.coming_in()
        rects = []
        # Nearby lines shown and Depth blur count lines (not gaps or credits)
        # from the lead box, as Spicy counts them; neither while the column
        # is held by hand or hunting, when every line is being read.
        rank, r_ = [], -1

        for b in boxes:
            if b.kind == "line":
                r_ += 1

            rank.append(max(0, r_))

        reading = lead is None or self.user_top is not None or hunt != 0.0
        band = int(self.knob("focus", 0) or 0)
        depth = 0.0 if reading else _blur(v)
        flying = self.knob("float_up", 0.0) > 0
        self._blur_left = self.BLUR_BUILDS

        for j, b in enumerate(boxes):
            gy = b.y - top + self._glide(j, now)

            for n, i in enumerate(b.members):
                y0 = gy + (b.tops[n] if n else 0.0)
                y1 = gy + (b.tops[n + 1] if n + 1 < len(b.members) else b.h)

                rects.append((i, y0 + v.scroll, y1 - y0, x0, x0 + width))

            if b.kind == "credits":
                i = b.members[0]
                rows, fm = lays[i][0], lays[i][1]
                cy = gy + b.tops[0]

                if i == pin_i:
                    cy = self.pin_credits(cy, lays[i][2], fm, H)

                if cy > H + 40 or cy + lays[i][2] < -40:
                    continue

                lit = (last_end is not None and pos + self.SCROLL_AHEAD >= last_end if pair is None
                       else pair.quiet(pos))

                self._paint_credits(p, rows, fm, x0, cy, width,
                                    lines[i].get("credit_links") or (),
                                    (self.CREDITS_LIT if lit else self.CREDITS_DIM)
                                    * (came if i in new else 1.0))
                continue

            if gy > H + 40 or gy + b.h < -40:
                continue

            live = (b.kind == "line" and b.t is not None and pos >= b.t
                    and pos < b.end + self.FADE_OUT)
            dist = abs(rank[j] - rank[lead]) if lead is not None else 0
            dim = 1.0

            if band and not reading and not live and b.kind == "line":
                if dist > band + 1:
                    continue

                if dist == band + 1:
                    dim = 0.35

            if (flying and b.kind == "line" and not live and b.t is not None
                    and pos >= b.end):
                continue            # Float away: its words have flown

            sc = self.box_scale(b, pos)

            align = v.line_align(lines[b.members[0]])
            orx = {"left": x0, "right": x0 + width}.get(align, x0 + width / 2)

            if b.members[0] in new:
                dim *= came

            p.save()
            if dim != 1.0:
                p.setOpacity(p.opacity() * dim)

            p.translate(orx, gy + b.h / 2)
            p.scale(sc, sc)
            p.translate(-orx, -(gy + b.h / 2))
            if b.kind == "dots":
                self._paint_note(p, b, lines[b.members[0]], x0, width,
                                 gy + b.tops[0], pos)
            else:
                blur = min(self.BLUR_STEP * dist, self.BLUR_MAX) * depth

                for n, i in enumerate(b.members):
                    ty = gy + b.tops[n]

                    if live:
                        self._live_line(p, i, lines[i], lays[i], ox, ty, pos, b)
                    else:
                        self._still_line(p, i, lines[i], lays[i], ox, ty, width,
                                         blur)

            p.restore()

        v.line_rects = rects

        self._warm(boxes, lays, pos, ox)

    WARM_AHEAD = 1.5                # s before a line starts
    WARM_PER_FRAME = 3

    def _warm(self, boxes, lays, pos: float, ox: float) -> None:
        """Draw the resting words of the lines about to start into the word
        cache, a few a frame. A line at rest is one picture; the frame it
        starts, every word of it became a picture of its own at once (a
        texture each on the GPU canvas), 10-20 in one frame, a hitch on
        every line change (2026-12-10)."""
        left = self.WARM_PER_FRAME
        dpr = self.v.devicePixelRatioF() or 1.0
        lines = self.v.lines

        for b in boxes:
            if b.t is None or b.kind != "line" or b.t <= pos:
                continue

            if b.t - pos > self.WARM_AHEAD:
                return

            for i in b.members:
                lay = lays[i]

                if self._warmed.get(i) is lay[0]:
                    continue

                alpha = (self.BG_INACTIVE if lines[i].get("background")
                         else self.INACTIVE)
                colour = QColor(255, 255, 255, round(255 * alpha))
                parts, _groups = self.parts_of(i, lay)

                for part in parts:
                    if self.warm_word(lay[5], colour, ox + part.x, part.core,
                                      lay[1], dpr):
                        left -= 1
                        if left <= 0:
                            return

                self._warmed[i] = lay[0]    # this layout of it, all asked

    def _static(self, p, x0: float, width: float, H: int) -> None:
        """Unsynced lyrics: every line in the active colour, scrolled by hand."""
        v = self.v
        self._em = self._em_now
        self._cq = width / 100.0
        lw = self._lay_width(width)
        ox = x0 + self.SIDE_PAD * self._em_now
        pad = self.PAD * self._em_now * 0.5
        top0 = v.anchor() - v.scroll
        rects, off = [], 0.0

        for i, ln in enumerate(v.lines):
            lay = self.lay(i, lw)
            h = lay[2] + 2 * pad
            y = top0 + off

            rects.append((i, v.anchor() + off, h, x0, x0 + width))
            if ln.get("credits"):
                y = self.pin_credits(y + pad, lay[2], lay[1], H) - pad

            if -40 < y + h and y < H + 40:
                if ln.get("credits"):
                    self._paint_credits(p, lay[0], lay[1], x0, y + pad, width,
                                        ln.get("credit_links") or ())
                elif not ln.get("dots"):
                    p.save()
                    p.setFont(lay[5])
                    p.setPen(QColor(255, 255, 255))
                    self._text_rows(p, ln, lay, ox, y + pad)
                    p.restore()

            off += h

        v.line_rects = rects
        v.content_h = off

    # ---------------------------------------------------------- still lines
    def _ink_rows(self, p, ln, lay, ox: float, top: float, alpha: float) -> None:
        """A line at rest: its words and readings in the inactive colour, the
        romanisation under it in its pill."""
        p.setFont(lay[5])
        p.setPen(QColor(255, 255, 255, round(255 * alpha)))
        for r, row in enumerate(lay[0]):
            y = self._baseline(lay, top, r)

            for x, _w, txt, _s, _e in row:
                self.grad_text(p, QPointF(ox + x, y), txt)

        self._ruby_rows(p, lay, ox, top)
        self._roman(p, ln, lay, ox, top)

    def _roman(self, p, ln, lay, ox: float, top: float) -> None:
        """.blyrics--romanized: 60% white, in a faint rounded pill."""
        rows, rrows, rfm = lay[0], lay[3], lay[4]

        if not rrows or rfm is None:
            return

        em = self._em_now
        y0 = top + self._row_top(lay, len(rows)) + lay[7] * 0.1
        h = len(rrows) * rfm.height() * 1.04
        xs = [x for row in rrows for x, _w, _t, _s, _e in row]
        xe = [x + w for row in rrows for x, w, _t, _s, _e in row]

        if xs:
            px_, py_ = 0.75 * em / 3, 0.25 * em / 3
            box = QRectF(ox + min(xs) - px_, y0 - py_,
                         max(xe) - min(xs) + 2 * px_, h + 2 * py_)

            p.save()
            p.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
            p.setBrush(QColor(255, 255, 255, 13))

            r = min(em / 3, box.height() / 2)

            p.drawRoundedRect(box, r, r)
            p.restore()

        p.save()
        p.setPen(QColor(255, 255, 255, round(255 * self.ROMAN_ALPHA)))
        self._roman_rows(p, ln, lay, ox, top)
        p.restore()

    BLUR_BUILDS = 3     # blurred still pictures made a frame; see _blurred
    _blur_left = BLUR_BUILDS

    def _still_line(self, p, i, ln, lay, ox, top, width, blur=0.0) -> None:
        """A line not playing, drawn from a kept picture; `blur` px of Depth
        blur, through a kept blurred copy of it."""
        alpha = self.BG_INACTIVE if ln.get("background") else self.INACTIVE
        dpr = self.v.devicePixelRatioF() or 1.0
        m = math.ceil(lay[1].height() * 0.5)
        key = (i, int(width), dpr, font_key(lay[5]))
        hit = self._stills.get(key)
        pm = hit[2] if hit is not None and hit[0] is lay[0] and hit[1] is lay[3] else None

        if pm is None:
            if hit is not None:
                self._stills.pop(key)
                self._still_bytes -= hit[2].width() * hit[2].height() * 4

            pw = int(math.ceil((width + 2 * m) * dpr)) + 2
            ph = int(math.ceil((lay[2] + 2 * m) * dpr)) + 2
            pm = QPixmap(pw, ph)

            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)

            q = QPainter(pm)

            q.setRenderHint(QPainter.RenderHint.Antialiasing)
            q.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            q.translate(m, m)
            self._ink_rows(q, ln, lay, 0.0, 0.0, alpha)
            q.end()

            self._keep_still(key, (lay[0], lay[3], pm))
        else:
            self._stills.move_to_end(key)

        lvl = round(blur * 4) / 4

        if lvl >= 0.3:
            pm = self._blurred(key, pm, lvl, dpr)

        blit(p, QPointF(ox - m, top - m), pm)

        inks = self.inks()

        if inks is not None:
            for part in self.parts_of(i, lay)[0]:
                WI.add(inks, p, ln, part.place, part.s, self._baseline(lay, top, part.row), lay[1],
                       ox + part.x, ox + part.x + part.w, p.opacity() * alpha)

    def _keep_still(self, key, entry: tuple) -> None:
        """A line's picture (the entry's last) kept, the least recently drawn let go of."""
        self._stills[key] = entry

        self._still_bytes += entry[2].width() * entry[2].height() * 4

        while self._still_bytes > self.PIX_BUDGET // 2 and len(self._stills) > 1:
            _k, old = self._stills.popitem(last=False)

            self._still_bytes -= old[2].width() * old[2].height() * 4

    def _blurred(self, key, pm, lvl: float, dpr: float):
        """`pm` blurred `lvl` px (Spicy's _gauss), kept beside it. A line
        change moves every line a level at once, so only BLUR_BUILDS are made
        a frame; the rest show the nearest level already made, or sharp."""
        bkey = key + ("blur", lvl)
        src = pm.cacheKey()
        hit = self._stills.get(bkey)

        if hit is not None and hit[0] == src:
            self._stills.move_to_end(bkey)
            return hit[2]

        if self._blur_left <= 0:
            best = None

            for k2, got in self._stills.items():
                if (len(k2) == len(bkey) and k2[:-1] == bkey[:-1]
                        and got[0] == src and (best is None or abs(k2[-1] - lvl)
                                              < abs(best[0] - lvl))):
                    best = (k2[-1], got[2])

            return best[1] if best is not None else pm

        self._blur_left -= 1

        out = QPixmap.fromImage(_gauss(pm.toImage(), lvl * dpr))

        out.setDevicePixelRatio(dpr)
        if hit is not None:
            self._still_bytes -= hit[2].width() * hit[2].height() * 4

        self._keep_still(bkey, (src, None, out))

        return out

    # ----------------------------------------------------------- live lines
    def _live_line(self, p, i, ln, lay, ox, top, pos, box) -> None:
        """A line between its start and the end of its exit fade."""
        fm, font = lay[1], lay[5]
        parts, groups = self.parts_of(i, lay)
        em = self._em_now
        alpha = self.BG_INACTIVE if ln.get("background") else self.INACTIVE
        base_pen = QColor(255, 255, 255, round(255 * alpha))
        sung = self._sung(ln)
        line_synced = not ln.get("pieces")
        gone = pos - box.end if pos >= box.end else None
        fade = 1.0 if gone is None else 1.0 - EASE(min(1.0, gone / self.FADE_OUT))
        moving = gone is None
        inks = self.inks()

        p.save()
        p.setFont(font)
        for part in parts:
            g = groups[part.group]
            base = self._baseline(lay, top, part.row)
            bx = ox + part.x
            cy = self._row_mid(lay, top, part.row)
            shift, sx = (self.wobble_at(g, pos) if moving else (0.0, 1.0))
            fl = self._flight(part.s, part.e, pos, fm)

            if fl is not None and (fl[1] <= 0.01 or abs(fl[2]) < 0.002):
                continue                    # Float away: flown

            p.save()
            if fl is not None:
                self._flown(p, fl, bx + part.w / 2, cy)

            if sx != 1.0 or shift:
                gc = ox + (g.x0 + g.x1) / 2

                p.translate(gc + shift * em, 0.0)
                p.scale(sx, 1.0)
                p.translate(-gc, 0.0)

            started = (part.s is not None and pos >= part.s
                       and (gone is None or part.s <= box.end))
            lit = fade if started else 0.0

            if line_synced and started and gone is None:
                lit = EASE(min(1.0, (pos - part.s) / self.FADE_IN))

            a, b = self.sweep(part, pos, line_synced, gone)
            looks = None

            if part.letters:
                looks = [self.wave_at(part, k, pos) if (moving and part.s is not None)
                         else (0.0, 1.0) for k in range(len(part.letters))]

            even = self._even(looks)

            if inks is not None:
                self._ink_live(inks, p, ln, part, fm, bx, base, cy, max(alpha, lit), looks, even,
                               1.0 if fl is None else fl[1])

            p.setPen(base_pen)
            if part.letters and even is None:
                for (ch, lx, lw, *_r), (up, sc) in zip(part.letters, looks):
                    self.lifted_word(p, QPointF(bx + lx, base), ch, up * em, fm,
                                     sc, bx + lx + lw / 2, cy)
            else:
                self.lifted_word(p, QPointF(bx, base), part.core,
                                 (even or 0.0) * em, fm)

            if lit > 0.004 and gone is None:
                self._word_glow(p, part, ln, font, fm, bx, base, pos, lit,
                                line_synced, a, b, looks, em)

            if lit > 0.004:
                self._highlight(p, part, fm, bx, base, cy, a, b, sung, lit,
                                looks, em, even)

            p.restore()

        self._lit_ruby(p, lay, ox, top, pos, sung, alpha)
        self._roman(p, ln, lay, ox, top)
        p.restore()

    def _ink_live(self, inks: list, p, ln, part, fm, bx: float, base: float, cy: float,
                  light: float, looks, even, left: float) -> None:
        """Where the painter has a piece of a playing line, its letters as `looks` has them."""
        em, ends = self._em_now, None

        if part.letters and even is None:
            ends = [(bx + lt[1] + lt[2] / 2 + side * lt[2] * sc, up * em, sc, cy)
                    for lt, (up, sc), side in ((part.letters[0], looks[0], -0.5),
                                               (part.letters[-1], looks[-1], 0.5))]

        WI.add(inks, p, ln, part.place, part.s, base, fm, bx, bx + part.w, light, left,
               (even or 0.0) * em, ends=ends)

    def _row_mid(self, lay, top: float, row: int) -> float:
        return top + self._row_top(lay, row) + lay[7] / 2

    @staticmethod
    def _even(looks):
        """The one lift (ems) every letter has, none of them scaled, or None:
        then the word is drawn whole, one picture where it was one a letter
        (a word's letters sit at its own shaped offsets, so they land where
        the whole word's glyphs do). Every word but the few mid-wave is."""
        if not looks:
            return None

        up0 = looks[0][0]

        for up, sc in looks:
            if abs(sc - 1.0) > 1e-9 or abs(up - up0) > 1e-9:
                return None

        return up0

    def _highlight(self, p, part, fm, bx, base, cy, a, b, sung, lit, looks,
                   em, even=None) -> None:
        """The highlight span over the word: sung colour behind the sweep."""
        was = p.opacity()

        p.setOpacity(was * lit)

        solid = QColor(sung)

        if part.letters:
            n = len(part.letters)

            if even is not None and all((a * n - k) * lt[2] >= lt[2] + 2.0
                                        for k, lt in enumerate(part.letters)):
                p.setPen(solid)
                self.lifted_word(p, QPointF(bx, base), part.core, even * em, fm)
                p.setOpacity(was)
                return

            for k, ((ch, lx, lw, *_r), (up, sc)) in enumerate(zip(part.letters, looks)):
                xa, xb = (a * n - k) * lw, (b * n - k) * lw + 1.0

                if xb <= 0.0:
                    continue

                at = QPointF(bx + lx, base)

                if xa >= lw + 2.0:
                    p.setPen(solid)
                    self.lifted_word(p, at, ch, up * em, fm, sc,
                                     bx + lx + lw / 2, cy)
                    continue

                # The kept sung picture faded across the edge in strips, not
                # a gradient-filled copy made every frame (blit_faded).
                p.setPen(solid)
                self.lifted_word(p, at, ch, up * em, fm, sc, bx + lx + lw / 2,
                                 cy, fade=(bx + lx + xa, bx + lx + xb))
        else:
            rtl = _rtl(part.core)
            w = part.w

            if rtl:
                xa, xb = bx + w - a * w, bx + w - b * w - 1.0
            else:
                xa, xb = bx + a * w, bx + b * w + 1.0

            at = QPointF(bx, base)

            if a >= 1.0:
                p.setPen(solid)
                self.lifted_word(p, at, part.core, 0.0, fm)
            elif (xb > bx) if not rtl else (xb < bx + w):
                p.setPen(solid)
                self.lifted_word(p, at, part.core, 0.0, fm, fade=(xa, xb))

        p.setOpacity(was)


    def _word_glow(self, p, part, ln, font, fm, bx, base, pos, lit,
                   line_synced, a, b, looks, em) -> None:
        """drop-shadow(0 0 r glow) on the highlight, r 0.8rem to 0 over
        max(1.2x the piece, 1.2s), lit part only."""
        d = 0.0 if line_synced or part.e is None else part.e - part.s
        span = self.GLOW_MIN if line_synced else max(d * self.GLOW_RATIO,
                                                      self.GLOW_MIN)
        u = (pos - part.s) / span

        if u >= 1.0:
            return

        r = self.GLOW_R * em * (1.0 - EASE(u))

        if r < 0.25:
            return

        n = len(part.letters) if part.letters else 0
        w = part.w

        if a >= 1.0:
            cut = None
        elif part.letters:
            def x_of(idx):
                k = max(0, min(n - 1, int(math.floor(idx))))
                lt = part.letters[k]

                return bx + lt[1] + (idx - k) * lt[2]

            cut = (x_of(max(0.0, a * n)), x_of(max(0.0, b * n)) + 1.0)
        elif _rtl(part.core):
            cut = None
        else:
            cut = (bx + a * w, bx + b * w + 1.0)

        lift = (sum(up for up, _sc in looks) / len(looks) * em) if looks else 0.0

        self._glow_tinted(p, part.core, font, fm, QPointF(bx, base), r,
                          self.GLOW_ALPHA * lit, lift, cut, ln)

    def _glow_tinted(self, p, txt, font, fm, at, radius, alpha, lift, cut,
                     ln) -> None:
        """Spicy's _glow (two cached halos blended by radius), tinted as the
        Glow colour setting asks."""
        alpha = min(1.0, alpha) * self.knob("glow_scale", 1.0)

        if alpha <= 0.004:
            return

        posr = max(0.0, radius * 2.0)
        lo = int(posr)
        w = posr - lo
        was = p.opacity()

        for step, share in ((lo, 1.0 - w), (lo + 1, w)):
            if share <= 0.01:
                continue

            pm, pad = self._halo(txt, font, step)
            # The tint is kept against the halo; the cut to the lit part is
            # drawn, never made (once a new picture a frame, which the tint
            # then missed every time).
            pm = self._glow_in(pm, ln)

            p.setOpacity(was * alpha * share)

            to = QPointF(at.x() - pad, at.y() - fm.ascent() - pad - lift)

            if cut is None:
                blit(p, to, pm)
            else:
                blit_faded(p, to, pm, *cut)     # the lit part, no copy

        p.setOpacity(was)

    def _lit_ruby(self, p, lay, ox, top, pos, sung, alpha) -> None:
        if not lay[9] or lay[10] is None:
            return

        base = QColor(255, 255, 255, round(255 * alpha))

        def fill(x, w, gp, rtl=False):
            g = QLinearGradient(x + w * gp / 100, 0.0,
                                x + w * (gp + 10) / 100 + 0.5, 0.0)

            g.setColorAt(0.0, sung)
            g.setColorAt(1.0, base)
            return QPen(QBrush(g), 0)

        self._ruby_rows(p, lay, ox, top, (), pos, fill)

    # ------------------------------------------------------- instrumentals
    def _paint_note(self, p, b, ln, x0, width, top, pos) -> None:
        """The instrumental icon: a note in the inactive colour, filled from
        the bottom by a wave over the break, the wave flattening as it rises."""
        em = self._em_now
        room = self.v.gap_open(b.members[0], pos)

        if room <= 0.01:
            return

        k = em / 24.0
        align = self.v.line_align(ln)
        side = self.SIDE_PAD * em

        if align == "right":
            vx = x0 + width - side + em / 3 - em * 4 / 3 + em / 6
        elif align == "centre":
            vx = x0 + width / 2 - em / 2
        else:
            vx = x0 + side - em / 3 + em / 6

        vy = top + (em * self.LINE_HEIGHT - em) / 2 * room
        was = p.opacity()

        p.save()
        p.setOpacity(was * room)
        p.translate(vx, vy)
        p.scale(k, k * room)
        p.setPen(Qt.PenStyle.NoPen)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(QColor(255, 255, 255, round(255 * self.INACTIVE)))
        p.drawPath(NOTE)

        fill = 0.0

        if b.t is not None and pos >= b.t:
            if pos < b.end:
                fill = EASE(min(1.0, (pos - b.t) / self.FILL_FADE))
            else:
                fill = 1.0 - EASE(min(1.0, (pos - b.end) / self.FADE_OUT))

        if fill > 0.004:
            dur = max(b.d, 0.001)
            u = max(0.0, min(1.0, (pos - b.t) / dur))
            ty = (0.78 + (-0.04 - 0.78) * u) * 24.0
            sy = 1.2 + (0.0 - 1.2) * EASE_IN(u)
            ph = ((pos - b.t) % self.WAVE_OSC) / self.WAVE_OSC
            m = EASE_IN_OUT(ph)
            mix = m * 2 if m < 0.5 else 2 - m * 2      # high -> low -> high
            clip = QPainterPath()

            clip.moveTo(-4, 4 - sy)

            xs = (1, 10, 18, 26)
            ends = (5, 14, 22, 30)

            for cx_, ex, hy in zip(xs, ends, WAVE_CP):
                cyv = hy + (6.0 - 2 * hy) * mix         # 2 <-> 4 about 3

                clip.quadTo(cx_, 4 + (cyv - 4) * sy, ex, 4 + (3 - 4) * sy)

            clip.lineTo(30, 30)
            clip.lineTo(-4, 30)
            clip.closeSubpath()
            clip.translate(0, ty)

            sung = self._sung(ln)

            p.setOpacity(was * room * fill)
            p.setClipPath(clip)

            glow = self._note_glow(em, sung)

            p.save()
            p.scale(1 / k, 1 / k)

            pad = glow[1]

            blit(p, QPointF(-pad, -pad), glow[0])
            p.restore()
            p.setBrush(sung)
            p.drawPath(NOTE)

        p.restore()

    def _note_glow(self, em: float, sung: QColor):
        """The note blurred (stdDeviation 5 of 24, at 60%), kept per size."""
        dpr = self.v.devicePixelRatioF() or 1.0
        key = (round(em, 1), dpr, sung.rgba())
        hit = self._notes.get(key)

        if hit is not None:
            return hit

        if len(self._notes) > 8:
            self._notes.clear()

        k = em / 24.0
        pad = int(math.ceil(em * 0.75))
        side = int(math.ceil((em + 2 * pad) * dpr))
        img = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)

        img.setDevicePixelRatio(dpr)
        img.fill(0)

        q = QPainter(img)

        q.setRenderHint(QPainter.RenderHint.Antialiasing)
        q.translate(pad, pad)
        q.scale(k, k)
        q.setPen(Qt.PenStyle.NoPen)

        c = QColor(sung)

        c.setAlphaF(0.6)
        q.setBrush(c)
        q.drawPath(NOTE)
        q.end()

        pm = QPixmap.fromImage(_gauss(img, 5 * k * 2 * dpr))

        pm.setDevicePixelRatio(dpr)

        self._notes[key] = (pm, pad)

        return self._notes[key]
