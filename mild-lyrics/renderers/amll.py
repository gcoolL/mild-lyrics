"""Amll: Apple Music-like Lyrics' look, its springs, word pop and interlude dots."""

from __future__ import annotations

import math
import unicodedata

from PyQt6.QtGui import QColor, QFont, QFontMetricsF

from drawing import reduce_motion as RM
from .common import (
    _playing, _smooth, adv, font_key, LONG_DOC, mono, RISE_LEAD, RISE_TIME, row_rtl, sung_grad,
)
from .easing import (
    _BEZ_IN, _BEZ_OUT, _CJK, _EASE_OUT, _EM, _emp_easing, _ja_starts, _knee, _letters_of,
    _spring_policy, Emph, Spring, Sweep,
)
from .flow import Flow
from .spicy_curves import _rtl


class Amll(Flow):
    """The stack, moved like Apple Music-like Lyrics: each line springs to its
    own place, released in order down the column. view.scroll stays 0."""

    name = "amll"
    scrolls = False
    hunts = True

    def rest_top(self, i: int) -> float | None:
        if not 0 <= i < len(self.ys):
            return None

        sp = self.ys[i]

        return sp._queued[1] if sp._queued is not None else sp.target

    HALO = False
    # The emphasis light behind the letters (emph_glow) is faint and wide,
    # the way AMLL's text-shadow is. Strong and tight, in the fill's own
    # colour, it ran into the glyph edges and the lit letters looked
    # fattened and out of focus: 5% more ink than unlit ones at 54px, +2%
    # at this, with as much light round them.
    HALO_SCALE = 0.4
    HALO_SIZE = 2.0
    # AMLL's per-letter emphasis: each letter of a held word grows by up to a
    # tenth of `amount` (SWELL) and lifts on its own (BOB), in slots as wide as
    # its grown advance.
    SWELL = 1.0
    BOB = 1.0

    ALIGN = 0.40            # the sung line's middle, down the window, where focus_height is not set
    SCALE = 0.97            # a line at rest
    GLIDE = True
    STAGGER = 0.05          # s between one line setting off and the next below it
    STAGGER_DECAY = 1.05    # past the sung line, each wait this much shorter
    MAX_STEP = 0.10         # s the springs move in one frame at most
    FADE = 0.25             # the fill's soft edge, of the line height
    JITTER = 0.15
    DRIFT = 0.5
    UNTRUSTED = 0.8
    FOCUS_FADE = 3

    def __init__(self, view) -> None:
        super().__init__(view)

        self._key = None
        self.ys: list[Spring] = []
        self.scales: list[Spring] = []
        self._last_pos = None
        self._last_t = None
        self._wall = 0.0
        self.offset = 0.0
        self._bounds = (0.0, 0.0)
        self._sought = None
        self._focal_was = None
        self._early = 0
        self._jolt = False
        self._last_top = None
        self._held = None
        self._leaving: dict = {}
        self._leads = (None, {})
        self._offs: list = []       # each line's place down the column, as last drawn
        self._placed = frozenset()  # lines put at their place, not swung to it
        self._shut_memo = []
        self._shown: dict[int, float] = {}
        self._lift = 0.0
        self.now = getattr(view, "frame_now", mono)

    def focus_trim(self, dist: int):
        """The focus band faded out over FOCUS_FADE more lines instead of cut,
        since this column does not scroll; hard cut under zero-g or clouds."""
        edge = self.v.focus + 1

        if dist <= edge:
            return (0.35, True) if dist == edge else (1.0, False)

        if self.v.zero_g > 0 or self.v.clouds > 0:
            return None

        over = dist - edge

        if over > self.FOCUS_FADE:
            return None

        return (0.35 * (1.0 - over / (self.FOCUS_FADE + 1)) ** 2, True)

    def animating(self) -> bool:
        """Whether any line is still on its way. A spring with no curve and
        nothing queued has arrived, which is nearly all of them nearly always,
        so that is looked at first and `arrived` only asked of the rest."""
        if self.offset != 0.0 or self.hunt_moving():
            return True

        if any(0.0 < o < 1.0 for o in self._shown.values()):
            return True

        for springs in (self.ys, self.scales):
            for s in springs:
                if (s._f is not None or s._queued is not None) and not s.arrived():
                    return True

        return False

    def wheel(self, dy: float) -> bool:
        """Take the wheel while the column is this renderer's to move (not for
        unsynced documents, which the stack draws); the step lands whole and
        springs carry it."""
        if not self.v.synced:
            return False

        lo, hi = self._bounds
        was = self.offset
        self.offset = max(lo, min(hi, self.offset - dy * 0.7))
        self._jolt = self._jolt or self.offset != was

        return True

    def _rebase(self, plan, H: int) -> bool:
        """A new song under the renderer means new springs, starting two
        windows below; keyed on the track id (the words only without a
        clock)."""
        v = self.v
        tid = getattr(getattr(v, "clock", None), "tid", None)
        j = self.joined()
        key = j.key if j is not None else ("tid", tid) if tid else (
            "ink", len(v.lines),
            hash(tuple((ln.get("text") or "") for ln in v.lines)))
        same = self._key == key
        self._key = key

        if same and len(self.ys) == len(plan):
            return False

        if same and self.ys:
            if j is not None:
                self._placed = frozenset(range(len(self.ys), len(plan)))

            hold = self.ys[-1].value
            self.ys = [self.ys[i] if i < len(self.ys) else Spring(hold)
                       for i in range(len(plan))]
            self.scales = [self.scales[i] if i < len(self.scales)
                           else Spring(1.0) for i in range(len(plan))]

            return False

        below = float(H * 2)
        self.ys = [Spring(below) for _ in plan]
        self.scales = [Spring(1.0) for _ in plan]
        self._last_pos = self._last_t = None
        self.offset, self._held, self._jolt = 0.0, None, False
        self._shown, self._lift = {}, 0.0
        self._last_top = self._sought = self._focal_was = None
        self._early = 0
        self._leaving = {}

        return True

    def remap_lines(self, pairs: dict, n: int) -> None:
        """Springs and per-line state onto a retimed document's indices
        (LyricsView.carry_lines): a gap marker that came or went with the new
        times would otherwise hand every later line its neighbour's spring.
        A line with nothing before it (the new marker) starts where the line
        above it is."""

        def moved(seq, fill):
            out = [None] * n

            for i, j in pairs.items():
                if i < len(seq) and j < n:
                    out[j] = seq[i]

            above = next((x for x in out if x is not None), None)

            for k in range(n):
                if out[k] is None:
                    out[k] = fill(above)

                above = out[k]

            return out

        if self.ys:
            self.ys = moved(self.ys, lambda up: Spring(up.value if up is not None else 0.0))

        if self.scales:
            self.scales = moved(self.scales, lambda _up: Spring(1.0))

        self._shown = {pairs[i]: x for i, x in self._shown.items() if i in pairs}
        self._leaving = {pairs[i]: x for i, x in self._leaving.items() if i in pairs}
        self._focal_was = pairs.get(self._focal_was) if self._focal_was is not None else None
        self._held = pairs.get(self._held) if self._held is not None else None
        self._sought = pairs.get(self._sought) if self._sought is not None else None

    def take_lines(self, pairs: dict, n: int, lines: list) -> None:
        super().take_lines(pairs, n, lines)

        if self.ys:
            self._placed = frozenset(range(n)).difference(pairs.values())

    def split_off(self, pairs: dict, n: int, first: int, by: float, key, j) -> None:
        super().split_off(pairs, n, first, by, key, j)

        self._key = key

        if self._last_pos is not None:
            self._last_pos -= by

        if first and self._last_top is not None and first < len(self._offs):
            self._last_top += self._offs[first]

    def _step(self) -> float:
        """Seconds since the last frame, clamped (MAX_STEP); the unclamped
        figure is kept as `self._wall` for the seek detector."""
        now = self.now()
        last, self._last_t = self._last_t, now

        if last is None:
            self._wall = 0.0

            return 0.0

        self._wall = max(0.0, now - last)

        return min(self.MAX_STEP, self._wall)

    def _seeking(self, pos: float, wall: float, playing: bool) -> bool:
        """Did the song JUMP, or did it just play on? See JITTER."""
        last, self._last_pos = self._last_pos, pos

        if last is None:
            return True

        if wall > self.UNTRUSTED:
            return False

        want = wall if playing else 0.0

        return abs((pos - last) - want) > self.JITTER + want * self.DRIFT

    def _focal(self, pos: float, n: int, seeking: bool = False) -> int:
        """The line the column is built around: the stack's focus line with
        Scroll ahead (view.focus_line has none; it is the pinned renderers'
        answer), except that a seek landing on a line's own start pins the
        column there until playback catches up."""
        import lyric_doc as SL                       # noqa: PLC0415

        v = self.v
        scroll_lead = float(getattr(v, "scroll_lead", 0.0) or 0.0)
        at_start = getattr(v, "scroll_at_start", None)
        i = (SL.focus_index(v.lines, pos, scroll_lead,
                            bool(at_start()) if at_start is not None else False)
             if v.lines else None)

        if i is None or i < 0 or i >= n:
            live = self.v.sounding(pos)
            i = min(live) if live else 0

        i = max(0, min(n - 1, i))

        if self._sought is not None and self._sought >= n:
            self._sought = None

        if self._focal_was is not None and self._focal_was >= n:
            self._focal_was, self._early = None, 0

        if seeking:
            self._sought = self._clicked(pos, n)

        if self._sought is not None:
            if i >= self._sought:
                self._sought = None
            else:
                i = self._sought

            self._focal_was, self._early = i, 0

            return i

        if self._focal_was is not None and i < self._focal_was - 1:
            self._early += 1
            if self._early < 3:
                return self._focal_was
        else:
            self._early = 0

        self._focal_was = i

        return i

    def _aim_of(self, focal: int, n: int) -> int:
        """The line the column scrolls to for `focal`: itself, or a
        neighbour under the Off by one troll (view.troll_aim, which the view
        only asks itself for the renderers it scrolls)."""
        aim = getattr(self.v, "troll_aim", None)

        if aim is None or float(getattr(self.v, "off_by_one", 0.0) or 0.0) <= 0:
            return focal

        return max(0, min(n - 1, aim(focal)))

    # An ad-lib still opens as it is sung, but this much ahead, so it is half
    # out as its first word starts rather than 0.17s into it.
    ADLIB_EARLY = 0.12

    def shut_adlibs(self, live, focal: int, pos: float | None = None) -> frozenset:
        """The ad-libs folded away this frame (Ad-libs only with their line):
        every one whose lead (unless an interlude parts them) and own line are
        neither sounding nor focal, nor itself about to start, nor still to be
        sung after its lead."""
        if not getattr(self.v, "adlibs_with_line", False):
            return frozenset()

        on = set(live)

        on.add(focal)

        lines = self.v.lines

        if pos is not None:
            for i in self.adlib_leads():
                s = lines[i].get("start")

                if s is not None and 0.0 < s - pos <= self.ADLIB_EARLY:
                    on.add(i)

        def stray(i, lead):
            # An interlude between them: it opens on its own clock, not with
            # the lead (Self Aware's "Oh", 5s after its lead).
            return any(ln.get("dots")
                       for ln in lines[min(i, lead) + 1:max(i, lead)])

        def waiting(i, lead):
            # The next line took over before this one was sung: folded now, it
            # would only come straight back.
            begun = lines[lead].get("start")
            over = lines[i].get("end") or lines[i].get("start")

            return None not in (pos, begun, over) and begun <= pos < over

        return frozenset(i for i, lead in self.adlib_leads().items()
                         if i not in on and (not (lead in on or waiting(i, lead))
                                             or stray(i, lead)))

    def shut_offs(self, plan, shut: frozenset):
        """The plan's offsets with shut ad-libs taking no room: each sits under
        the line after it, and its lead gets the ordinary gap back. Two kept:
        paint also asks for the column without the ad-libs opening ahead."""
        key = (plan, shut, self.v.line_spacing)

        for k, got in self._shut_memo:
            if k[0] is plan and k[1:] == key[1:]:
                return got

        v, n = self.v, len(plan)
        offs, cur = [0.0] * n, 0.0

        for i, entry in enumerate(plan):
            offs[i] = cur

            if i in shut:
                continue

            j = i + 1

            while j in shut:
                j += 1

            nxt_bg = j < n and v.lines[j]["background"]
            gap = entry[5].height() * (
                0.16 if (v.lines[i]["background"] or nxt_bg) else 0.42)

            cur += entry[1] + gap * v.line_spacing

        self._shut_memo = [(key, (offs, cur))] + self._shut_memo[:1]

        return offs, cur

    # How much of the room an ad-lib opening ahead of its lead takes from
    # above: the lines above go up this much of it, the lines below down the
    # rest.
    ADLIB_LIFT = 0.65

    def adlib_lift(self, plan, shut: frozenset, focal: int, total: float) -> float:
        """How far the column goes up for the ad-libs below the focal line
        that are out before their lead is."""
        leads = self.adlib_leads()
        ahead = [i for i, lead in leads.items()
                 if i > focal and lead != focal and i not in shut]

        if not ahead:
            return 0.0

        _offs, folded = self.shut_offs(plan, shut | frozenset(ahead))

        return self.ADLIB_LIFT * max(0.0, total - folded)

    ADLIB_IN, ADLIB_OUT = 0.15, 0.6

    def show_adlibs(self, shut: frozenset, step: float) -> dict:
        """{ad-lib: how far it has faded in}, eased towards out or in. Out is
        slow: a folding one fades as the gap closes (adlib_fade), this is the
        backstop."""
        out = {}

        for i in self.adlib_leads() if getattr(self.v, "adlibs_with_line",
                                                False) else ():
            want = 0.0 if i in shut else 1.0
            o = self._shown.get(i)

            if o is None:
                o = want
            elif o < want:
                o = min(want, o + step / self.ADLIB_IN)
            elif o > want:
                o = max(want, o - step / self.ADLIB_OUT)

            out[i] = o

        self._shown = out

        return out

    # The fade waits for this much of the room (in ad-lib heights), then
    # comes in over this much more: in step with the lines moving off.
    ROOM_FROM, ROOM_OVER = 0.3, 0.6

    def adlib_fade(self, i: int, y: float, h: float) -> float:
        """How strongly an ad-lib is drawn: its fade, held down until the line
        below has moved off far enough not to be printed through."""
        o = self._shown.get(i, 1.0)

        if o <= 0.0:
            return 0.0

        room = self.ys[i + 1].value - y if i + 1 < len(self.ys) else h

        return _smooth(o) * _smooth((room - self.ROOM_FROM * h)
                                    / (self.ROOM_OVER * h))

    CLICK_SNAP = 0.05

    def _clicked(self, pos: float, n: int):
        """The line a seek landed on the start of, if it landed on one."""
        for i, ln in enumerate(self.v.lines[:n]):
            start = ln.get("start")

            if start is None or ln.get("background") or ln.get("credits"):
                continue

            if abs(start - pos) <= self.CLICK_SNAP:
                return i

            if start > pos + self.CLICK_SNAP:
                break

        return None

    def _gap(self, focal: int) -> float | None:
        """Seconds between the line being sung and the one before it."""
        lines = self.v.lines

        if focal <= 0 or focal >= len(lines):
            return None

        here, prev = lines[focal].get("start"), lines[focal - 1].get("start")

        if here is None or prev is None:
            return None

        return max(0.0, here - prev)

    def _fade(self, fm: QFontMetricsF) -> float:
        return max(0.75, self.v.edge * fm.height() * self.FADE)

    def sweep_of(self, row, ox: float, pos: float, fm: QFontMetricsF):
        """Every light along this row, or None before any: the whole row is
        read; each finished word's end stays a light, so an unreached word
        keeps the glow of the one before it while a word sung out of order
        further along is lit."""
        edges, done = [], set()
        rtl = row_rtl(row)

        for x, w, txt, s, e in row:
            if s is None or e is None or not txt.strip():
                continue

            if pos >= e:
                done.add(ox + x if rtl else ox + x + w)
            elif pos > s:
                f = (pos - s) / max(1e-6, e - s)

                edges.append(ox + x + w * ((1.0 - f) if rtl else f))

        if not edges and not done:
            return None

        edges.extend(done)
        edges.sort()
        return Sweep(edges, rtl)

    def fill_shows(self, sweep, px: float, w: float, frac: float,
                   fm: QFontMetricsF) -> bool:
        if sweep is None:
            return False

        if frac > 0:
            return True

        soft = self._fade(fm)
        ed = sweep.near(px, w)

        if ed is None:
            return False

        return px + w > ed - soft if sweep.rtl else px < ed + soft

    def fill_pen(self, sweep, sung: QColor, clear: QColor, px: float,
                 w: float, frac: float, fm: QFontMetricsF, rtl: bool = False):
        soft = self._fade(fm)

        if frac >= 1.0:
            return sung

        if frac > 0.0:
            ed = px + w * ((1.0 - frac) if rtl else frac)
        else:
            ed = sweep.near(px, w)

            if ed is None:
                return clear

        return sung_grad(ed, soft, sung, clear, rtl)

    # Held words (the emphasis) and every word's float.
    EMP_MIN = 1.0           # s a word is held at least
    EMP_LETTERS = 4.5       # past this many letters it must be held longer,
    EMP_POW = 0.6           # by this power of how many,
    EMP_SHORT = 0.8         # and one with fewer never under this share
    LATE_POP = 1.0          # share of the first letter's pop a late one gets
    FLOAT_MIN = RISE_TIME
    EMP_LEAD = RISE_LEAD
    RISE = 0.055            # how high a sung word floats, of the line height
    # A letter's light runs this share of its grow, from the same start: it
    # flares as the fill reaches the letter and is out while the letter is
    # still up. On the grow's own envelope it peaked 1.4s behind the voice
    # on a 3.4s note and was still lit 2.9s on -- "lasts too long".
    EMP_GLOW = 0.4

    _GRAPHEMES: dict = {}

    def syll_bar(self) -> float:
        """How long a syllable must be held to be one, or 0 for the word (read
        through a default for the test stubs)."""
        return max(0.0, float(getattr(self.v, "syll_hold", 0.0) or 0.0))

    def held_bar(self) -> float:
        """How long a WORD must be held to be emphasised: Pop only past, or
        AMLL's own second where that is 0. The letter rate in `emphasised`
        still applies on top, so a long word spoken is not a note held."""
        if self.jelly() > 0.0:
            return self.JELLY_BAR

        return self.note_bar()

    def note_bar(self) -> float:
        """held_bar without the jelly troll: what makes a word a held note."""
        bar = float(getattr(self.v, "pop_min", 0.0) or 0.0)

        return bar if bar > 0.0 else self.EMP_MIN

    # The Jelly lines troll: what Pop only past at 0.05s did before the
    # bend was scaled by length -- every word of the line sung bends in
    # full, a quick "in" as far as a held note. It looked funny, so it stays.
    JELLY_BAR = 0.05
    JELLY_LEN = 0.5
    LEAN_MAX = 0.6

    @staticmethod
    def emp_tail(held: float) -> float:
        """How long a held word goes on moving after the note: it may lag
        behind a little, never by seconds -- 30% of the note, 0.3s to 0.6s."""
        return min(0.6, max(0.3, 0.3 * held))

    def jelly(self) -> float:
        return max(0.0, float(getattr(self.v, "jelly", 0.0) or 0.0))

    def pop_of(self, s, e, pos: float, act: float, fm: QFontMetricsF) -> tuple:
        """No whole-syllable pop here: AMLL has none. A held syllable moves
        through its emphasis (emph_of), and every other word only floats."""
        return 1.0, 0.0

    def long_glow(self, *_a, **_k) -> None:
        """Glow long words is the emphasis' own per-letter light here -- see
        emph_of, which adds `pop_glow` to the glow it gives each letter."""
        return None

    @classmethod
    def graphemes(cls, txt: str) -> tuple:
        """A word split into graphemes, a base character keeping its marks."""
        hit = cls._GRAPHEMES.get(txt)

        if hit is None:
            out, cur, join = [], "", False

            for ch in txt:
                if cur and (join or ch in "\u200d\ufe0f"
                            or unicodedata.combining(ch)):
                    cur += ch
                else:
                    if cur:
                        out.append(cur)

                    cur = ch

                join = ch == "\u200d"

            if cur:
                out.append(cur)

            if len(cls._GRAPHEMES) > 4096:
                cls._GRAPHEMES.clear()

            hit = cls._GRAPHEMES[txt] = tuple(out)

        return hit

    @classmethod
    def emphasised(cls, core: str, dur: float, bar: float = 0.0,
                   least: float | None = None) -> bool:
        """Whether this word (or syllable, with `bar`) is held rather than
        merely long: a per-letter bar from EMP_LETTERS and EMP_POW, CJK by
        reading, never RTL."""
        if _rtl(core):
            return False

        if bar > 0.0:
            return bool(core) and dur >= bar

        least = cls.EMP_MIN if least is None else least

        if _CJK.search(core):
            n = _letters_of(core)
        else:
            n = sum(1 for g in cls.graphemes(core)
                    if any(c.isalnum() for c in g))

        return 1 < n and dur >= least * max(
            cls.EMP_SHORT, (n / cls.EMP_LETTERS) ** cls.EMP_POW)

    # After the held word settles, the line's blur comes back over this long
    # rather than in a frame; a line is only asked about this long after it
    # ends.
    HOLD_EASE = 0.25
    LEAVE_SPAN = 12.0

    def left_hold(self, idx: int, ln: dict, rows, fm: QFontMetricsF,
                  pos: float, live) -> tuple:
        """(hold, sink) for a line the voice has just left, so a held word
        still moving finishes before the line blurs and sinks."""
        if idx in live or not rows:
            self._leaving.pop(idx, None)
            return 0.0, 0.0

        got = self._leaving.get(idx)

        if got is not None and pos < got[0]:
            del self._leaving[idx]

            got = None

        if got is None:
            end = ln.get("end")

            if end is None or not end <= pos <= end + self.LEAVE_SPAN:
                return 0.0, 0.0

            # Asked once, the frame the line is first seen left: after that
            # nothing in it starts, so the answer does not change.
            plan = self.emph_plan(rows, pos, fm, ln["background"])
            until = max((em.until for em in plan.values()
                         if em.until is not None), default=None)
            got = (pos, until if until is not None and until > pos else None)
            self._leaving[idx] = got

        left, until = got

        if until is None:
            return 0.0, 0.0

        if pos <= until:
            x = (pos - left) / max(1e-6, until - left)

            return 1.0, 0.5 + 0.5 * math.cos(math.pi * min(1.0, x))

        return max(0.0, 1.0 - (pos - until) / self.HOLD_EASE), 0.0

    @staticmethod
    def cjk_words(run):
        """`run` cut where unspaced CJK meets: a line written without spaces
        is one word to words_of. Japanese is cut where pykakasi starts a word,
        other CJK a syllable at a time. Punctuation stays with the one before."""
        text = "".join(f[2] for _k, f in run)
        starts = _ja_starts(text)
        out, cur, at = [], [], 0

        for k, f in run:
            core = f[2].strip()
            ink = at + len(f[2]) - len(f[2].lstrip())

            at += len(f[2])
            if cur and any(c.isalnum() for c in core):
                a = _CJK.match(cur[-1][1][2].strip()[-1:])
                b = _CJK.match(core[:1])

                if (a or b) and (starts is None or not (a and b)
                                 or ink in starts):
                    out.append(cur)

                    cur = []

            cur.append((k, f))

        if cur:
            out.append(cur)

        return out

    def emph_plan(self, rows, pos: float, fm: QFontMetricsF,
                  bg: bool = False, font: QFont | None = None,
                  fade: float = 1.0) -> dict:
        """Held words, not held syllables: syllables grouped by words_of, the
        gate asked of the word, characters dealt back out; `syll_hold` makes
        it per syllable."""
        font = font or self.v.lyric_font(bg)
        width = getattr(self.v, "_lyr_width", None)
        edge = width() if callable(width) else float("inf")
        runs_by_row, tail, words = self._emph_prep(rows, fm, font)
        linger = bool(float(getattr(self.v, "pop_linger", 0.0) or 0.0))

        out = {}

        for r_i, w_i, run, core, s, e, chars, flat, arrive, voiced, spans in words:
            if pos <= s - self.EMP_LEAD or (pos >= e and not linger):
                continue                    # emph_of's own first answers

            got = self.emph_of(core, s, e, pos, fm,
                               (r_i, w_i) == tail, bg, flat, arrive,
                               voiced, fade)

            if got is None:
                continue

            left = spans[0][0]
            plain = (spans[-1][0] + spans[-1][1]) - left
            lo, hi = self._word_room(runs_by_row[r_i], w_i, left, plain, fm, edge)
            shift = self._letter_shifts(got, spans, plain, fm.height() * _EM * 0.1, lo, hi,
                                        w_i == 0)
            placed = {}

            for i, sp in enumerate(spans):
                placed[sp[3]] = sp[0] + shift[i] - sp[2]

            at = 0

            for (k, _f), g in zip(run, chars):
                if g:
                    out[(r_i, k)] = Emph(
                        [(c[0], placed[at + gi], c[2], c[3], c[4])
                         for gi, c in enumerate(got.parts[at:at + len(g)])],
                        got.radius, got.held, got.lit, got.until)

                at += len(g)

        return out

    @staticmethod
    def _word_room(runs, w_i: int, left: float, plain: float, fm: QFontMetricsF,
                   edge: float) -> tuple[float, float]:
        """(from, to) that word `w_i` of a row may spread over, `plain` wide from `left` at
        rest: half the space either side, never past the row's start or the column's edge."""
        lo = left

        if w_i > 0:
            before = runs[w_i - 1][-1][1]
            lo = left - max(0.0, left - (before[0] + adv(fm, before[2].rstrip()))) * 0.5

        if w_i + 1 >= len(runs):
            return lo, max(left + plain, edge)

        after = runs[w_i + 1][0][1]
        start = after[0] + adv(fm, after[2][:len(after[2]) - len(after[2].lstrip())])

        return lo, left + plain + max(0.0, start - left - plain) * 0.5

    @staticmethod
    def _letter_shifts(got: Emph, spans: list, plain: float, push: float, lo: float, hi: float,
                       first: bool) -> list:
        """How far each letter of a held word stands from its place at rest, the word kept
        between `lo` and `hi`. `push`: AMLL's sideways push on top of the grown slot, a third
        of it (0.01 * amount em at full swell); `first`: the word starts its row."""

        def scale_of(i):
            sc = got.parts[i][3]

            return sc if got.room is None else max(sc, got.room)

        # Outward from the word's middle: each letter moves by what the
        # letters between it and the middle have grown, plus half its own.
        left = spans[0][0]
        centre = left + plain * 0.5
        extra = []

        for sp in spans:
            sc = scale_of(sp[3])

            extra.append(sp[1] * sc + (sc - 1.0) * push - sp[1])

        mid = next((i for i, sp in enumerate(spans)
                    if sp[0] < centre < sp[0] + sp[1]), None)
        shift = [0.0] * len(spans)

        if mid is None:
            right = next((i for i, sp in enumerate(spans) if sp[0] >= centre), len(spans))
            inner_r = inner_l = 0.0
            back, on = right - 1, right
        else:
            inner_r = inner_l = extra[mid] * 0.5
            back, on = mid - 1, mid + 1

        for i in range(on, len(spans)):
            shift[i] = inner_r + extra[i] * 0.5

            inner_r += extra[i]

        for i in range(back, -1, -1):
            shift[i] = -(inner_l + extra[i] * 0.5)

            inner_l += extra[i]

        # At the row's edge the first letter sits flush, so its own size, not
        # the word's, says how far it reaches.
        sc0 = got.parts[spans[0][3]][3] if first else scale_of(spans[0][3])
        scn = scale_of(spans[-1][3])

        def reach(sh):
            return (spans[0][0] + sh[0] - spans[0][1] * (sc0 - 1) * 0.5,
                    spans[-1][0] + sh[-1]
                    + spans[-1][1] * (1 + (scn - 1) * 0.5))

        # Eased into rather than hit: at a hard limit the outer letter stopped
        # dead mid-movement and jumped when let go. Never wider than the room
        # the word has at rest, so a word standing still is not moved by it.
        l_e, r_e = reach(shift)
        over = (r_e - l_e) - plain
        room = max(0.0, (hi - lo) - plain)

        if over > 0:
            keep = (over - _knee(over - room, min(push, room))) / over

            if keep < 1.0:
                shift = [x * keep for x in shift]
                l_e, r_e = reach(shift)

        d = (_knee(lo - l_e, min(push, left - lo))
             - _knee(r_e - hi, min(push, hi - left - plain)))

        return [x + d for x in shift] if d else shift

    # emph_plan's words, worked out once per laid-out line rather than every
    # frame: grouping, shaping, arrival times and letter slots do not move
    # with the song, and were ~0.6ms of every frame of a line being sung.
    EMPH_PREP_KEEP = 256
    _emph_preps: dict | None = None

    def _emph_prep(self, rows, fm: QFontMetricsF, font: QFont) -> tuple:
        """(runs by row, the last word's place, the words that can be held):
        each word as (row, index, run, text, start, end, characters by
        fragment, characters, arrival per character, voiced, letter slots).
        A word emph_of would turn away at any position is left out. Kept by
        the rows' identity -- the window's layout cache hands the same list
        until the layout changes -- and the settings that decide them."""
        bar, least = self.syll_bar(), self.held_bar()
        key = (font_key(font), fm.height(), bar, least)
        cache = self._emph_preps

        if cache is None:
            cache = self._emph_preps = {}

        hit = cache.get(id(rows))

        if hit is not None and hit[0] is rows and hit[1] == key:
            return hit[2]

        tail = None
        runs_by_row = []

        for r_i, row in enumerate(rows):
            runs = [[(k, f) for k, f in run if f[2].strip()]
                    for run in self.words_of(row)]
            runs = [r for run in runs if run for r in self.cjk_words(run)]

            if bar > 0.0:
                runs = [[piece] for run in runs for piece in run]
            else:
                runs = [r for run in runs for r in self.held_parts(run)]

            runs_by_row.append(runs)
            if runs:
                tail = (r_i, len(runs) - 1)

        words = []

        for r_i, runs in enumerate(runs_by_row):
            for w_i, run in enumerate(runs):
                core = "".join(f[2] for _k, f in run).strip()
                s, e = self.span_of(run)
                voiced = self.voiced_of(run)

                if s is None or e is None or not core:
                    continue

                if not self.emphasised(core, (e - s) if voiced is None else voiced,
                                       bar, least):
                    continue

                units = [self.shaped_units(f[2].strip(), font, fm)
                         for _k, f in run]
                chars = [tuple(u[0] for u in us) for us in units]
                flat = tuple(c for g in chars for c in g)
                # A letter sets off when the fill reaches it, so the bend is
                # one slope moving with the colour.
                arrive = []
                spans, at = [], 0

                for (_k2, frag), us in zip(run, units):
                    fs = frag[3] if frag[3] is not None else s
                    fe = frag[4] if frag[4] is not None and frag[4] > fs else fs
                    total_f = adv(fm, frag[2].strip())
                    wide = max(1e-6, total_f)

                    arrive += [fs + (fe - fs) * (ux / wide) for _u, ux in us]
                    for gi, (_u, ux) in enumerate(us):
                        end = us[gi + 1][1] if gi + 1 < len(us) else total_f

                        spans.append([frag[0] + ux, max(0.0, end - ux),
                                      frag[0], at + gi])

                    at += len(us)

                if not spans:
                    continue

                words.append((r_i, w_i, run, core, s, e, chars, flat,
                              tuple(arrive), voiced, spans))

        got = (runs_by_row, tail, words)

        if len(cache) >= self.EMPH_PREP_KEEP:
            cache.clear()

        cache[id(rows)] = (rows, key, got)

        return got

    # A silence longer than this inside a word splits it for the emphasis.
    HOLE_MIN = 0.02

    def held_parts(self, run) -> list:
        """A word with a silence inside it, as the runs the emphasis judges:
        the whole word where every part is held, else each part on its own
        (only a held one moves). See docs/notes/mild-lyrics/renderers.md."""
        parts, last_end = [], None

        for k, f in run:
            if (parts and last_end is not None and f[3] is not None
                    and f[3] - last_end > self.HOLE_MIN):
                parts.append([])

            if not parts:
                parts.append([])

            parts[-1].append((k, f))
            if f[4] is not None:
                last_end = f[4]

        if len(parts) < 2:
            return [run]

        held = [self.emphasised("".join(f[2] for _k, f in part).strip(),
                                self.voiced_of(part) or 0.0, 0.0,
                                self.held_bar())
                for part in parts]

        return [run] if all(held) else parts

    def emph_of(self, txt: str, s, e, pos: float, fm: QFontMetricsF,
                last: bool, bg: bool, parts=None, arrive=None, voiced=None,
                fade: float = 1.0):
        """Where every character of a held word is this frame: grow with
        matching spacing, a sine float from EMP_LEAD, a bezier glow,
        staggered per character."""
        core = txt.strip()

        if s is None or e is None or not core:
            return None

        if pos <= s - self.EMP_LEAD:
            return None                     # no letter has set off yet

        # Pop linger 0: over the moment the word ends.
        if pos >= e and not float(getattr(self.v, "pop_linger", 0.0) or 0.0):
            return None

        held_for = (e - s) if voiced is None else voiced

        if not self.emphasised(core, held_for, self.syll_bar(),
                               self.held_bar()):
            return None

        if parts is None:
            parts = self.graphemes(core)

        n = len(parts)

        if not n:
            return None

        # Under the jelly troll a word that is only in because of it moves
        # as one held EMP_MIN would, however long it really is: going by its
        # length, a slow song's ordinary words bent harder and slower than a
        # fast song's. A held note is still a held note and rises through it.
        jelly = self.jelly()
        uniform = jelly > 0.0 and not self.emphasised(
            core, held_for, self.syll_bar(), self.note_bar())
        du = self.EMP_MIN if uniform else max(self.EMP_MIN, held_for)

        amount = du / 2.0
        amount = math.sqrt(amount) if amount > 1.0 else amount ** 3

        amount *= 0.6

        held = min(1.0, max(0.0, (held_for - 0.18) / 1.1))
        radius, lit = self.glow_of(core, fm, held)

        if last:
            amount, lit, du = amount * 1.6, lit * 1.5, du * 1.2

        # How far a word bends answers to how long it is held, full from
        # EMP_MIN up: with Pop only past turned low every word of a line can
        # pass, and a quick "in" bending as far as a held note had the whole
        # line wobbling. Not under the jelly troll, which is exactly that.
        reach = 1.0 if jelly > 0.0 else min(1.0, held_for / self.EMP_MIN)
        amount = min(1.2, amount) * RM.value(self.v, "pop") * reach
        lit = min(1.0, lit) * (self.v.glow_scale
                               + float(getattr(self.v, "pop_glow", 0.0) or 0.0))

        em = fm.height() * _EM
        # The bend: AMLL's stagger, swell and 1.4x float, squeezed to end
        # emp_tail after the note; Pop linger runs from that (0) to AMLL's own
        # lengths (1).
        linger = max(0.0, min(1.0, float(getattr(self.v, "pop_linger", 0.0)
                                         or 0.0)))

        # A letter sets off at its own syllable, staggered by two fifths of the
        # syllable, and runs on to the word's end (capped at AMLL's du).
        if arrive is None:
            arrive = [s + (du / 2.5 / n) * i for i in range(n)]

        offs = [max(0.0, a - s) for a in arrive]
        leans, lens, floats = self._letter_times(offs, e - s, held_for, du, linger, uniform)

        # Word pop is how far the word bends, so it scales the bob too: the
        # bob is most of what the eye reads as the bend, and with `amount`
        # alone the knob only reached the grow and a fraction of a pixel of
        # lift. 1 is AMLL's own 0.05em.
        swell = (em * 0.05 * min(1.0, RM.value(self.v, "rise"))
                 * (jelly if jelly > 0.0 else max(0.0, RM.value(self.v, "pop")) * reach))

        # At linger 0 the letters rise as ever and the word settles as one
        # over the last 60% of the note, at rest as it ends (emph_of notes).
        held_up = linger <= 0.0

        if held_up:
            w = max(1e-3, (e - s) * 0.6)
            down = 1.0 - _BEZ_OUT(max(0.0, min(1.0, (pos - (e - w)) / w)))

        out, alive = [], False

        for i, ch in enumerate(parts):
            de = s + offs[i]

            if held_up:
                r = max(0.0, min(1.0, (pos - de) / lens[i]))
                k = (_BEZ_IN(min(1.0, r / 0.5)) if r > 0.0 else 0.0) * down * fade
            else:
                k = _emp_easing(max(0.0, min(1.0, (pos - de) / lens[i]))) * fade

            kg = _emp_easing(max(0.0, min(1.0, (pos - de)
                                          / (lens[i] * self.EMP_GLOW)))) * fade
            x = (pos - (de - leans[i] - self.EMP_LEAD)) / (floats[i] * 1.4)

            # sin squared, not AMLL's sin: the same peak, landing at rest; the
            # grow's lift rides the same curve.
            if held_up:
                x = min(x, 0.5)

                kg *= down

            up = (math.sin(math.pi * x) ** 2
                  * (swell + 0.025 * amount * em) * fade
                  * (down if held_up else 1.0)
                  if 0.0 < x < 1.0 else 0.0)

            if k > 1e-3 or up > 0.01:
                alive = True

            out.append((ch,
                        0.0,
                        up * self.BOB,
                        1.0 + k * 0.1 * amount * self.SWELL,
                        kg * lit))

        # The word opens on one curve: out with the first letter's grow and
        # back in as the letters come down. Spaced for each letter's own grow,
        # a letter out at the edge moved by the sum of every grow between it
        # and the middle -- one push per letter, each starting when the fill
        # got there, so it went out (and back) in stops and starts.
        until = s + max(max(o + ln, o - l - self.EMP_LEAD + fl * 1.4)
                        for o, l, ln, fl in zip(offs, leans, lens, floats))
        # On the grows' own curves, started with the first and ended with the
        # last, so it is never under any letter's grow: a letter's grow is
        # the same curve set off later and run shorter.
        t0, p0 = s - self.EMP_LEAD, s + offs[0] + lens[0] * 0.5
        p1 = max(p0, s + offs[-1] + lens[-1] * 0.5)

        if held_up:
            until = e
            opens = _BEZ_IN(max(0.0, min(1.0, (pos - t0) / max(1e-6, p0 - t0)))) * down
        elif pos < p1:
            opens = _BEZ_IN(max(0.0, min(1.0, (pos - t0) / max(1e-6, p0 - t0))))
        else:
            opens = 1.0 - _BEZ_OUT(min(1.0, (pos - p1) / max(1e-6, until - p1)))

        room = 1.0 + opens * 0.1 * amount * self.SWELL * fade

        if not alive and room - 1.0 < 1e-5:
            return None

        return Emph(out, radius, held, until=until, room=room)

    def _letter_times(self, offs: list, length: float, held_for: float, du: float,
                      linger: float, uniform: bool) -> tuple[list, list, list]:
        """How long each letter of a held word moves, `offs` seconds after the word starts:
        (how far ahead of its grow it starts to float, the grow, the float)."""
        end = length + self.emp_tail(held_for)

        end += (max(end, 1.8 * du) - end) * linger

        # A letter's float sets off when the one before it arrives (LEAN_MAX);
        # only the float leans, the grow and light wait for the fill.
        leans = [0.0] + [min(self.LEAN_MAX, max(0.0, b - a))
                         for a, b in zip(offs, offs[1:])]

        if uniform:
            # What a jelly letter ran for before, typically: 0.48s median
            # over lyrics/fetched, and only the held 5% ran a second.
            leans = [min(l, self.JELLY_LEN * 0.25) for l in leans]

            return leans, [self.JELLY_LEN] * len(offs), [self.JELLY_LEN + l / 1.4 for l in leans]

        lens = [max(0.15, min(du, (end - o + self.EMP_LEAD) / 1.4))
                for o in offs]
        floats = [max(0.15, min(du, (end - o + l + self.EMP_LEAD) / 1.4))
                  for o, l in zip(offs, leans)]

        if len(offs) > 1:
            # A late syllable (the y of happ|y) gets as long a pop as the first
            # letter's pop, running at most one more emp_tail past the word.
            past = end + self.emp_tail(held_for) + self.EMP_LEAD
            lens = [max(ln, min(du, self.LATE_POP * lens[0], (past - o) / 1.4))
                    for ln, o in zip(lens, offs)]
            floats = [max(fl, min(du, self.LATE_POP * floats[0],
                                  (past - o + l) / 1.4))
                      for fl, o, l in zip(floats, offs, leans)]

        return leans, lens, floats

    def word_lifts(self, rows, fm: QFontMetricsF, pos: float, act: float,
                   blur: float, bg: bool = False) -> dict:
        """How far each word has floated on AMLL's schedule: over its own
        length, one float per word, floored at FLOAT_MIN. See renderers.md,
        "the rise schedule"."""
        if RM.value(self.v, "rise") <= 0 or act <= 0.01 or blur >= 1.0:
            return {}

        unit = self.v.lyric_fm(False).height()
        # The resting height on the grid, faded off it: rounding the faded
        # height stepped a settling line down a whole pixel at a time.
        full = self.on_grid(unit * self.RISE * RM.value(self.v, "rise")) * act * (1.0 - blur)
        out = {}
        last_s, cap = None, 1.0

        for r_i, row in enumerate(rows):
            for run in self.words_of(row):
                run = [(k, f) for k, f in run if f[2].strip()]

                if not run:
                    continue

                s, e = self.span_of(run)

                if s is None:
                    continue

                s = s if last_s is None else max(s, last_s)
                last_s = s
                span = (e - s) if e is not None and e > s else 0.0
                du = max(self.FLOAT_MIN, span)
                cap = k = min(cap, _EASE_OUT(max(0.0, min(1.0, (pos - s) / du))))

                if k <= 0.001:
                    continue

                lift = k * full

                for f_i, _frag in run:
                    out[(r_i, f_i)] = lift

        return out

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v

        if not v.synced:
            self.offset = 0.0
            self._last_top = None

            super().paint(p, x0, width, H)
            return

        pos = v.position() - v.track_offset()
        live = v.sounding(pos)
        plan, total = self.plan(width)
        v.content_h = 0.0

        if not plan:
            v.line_rects = []

            return

        fresh = self._rebase(plan, H)
        playing = _playing(v)
        step = self._step()
        seeking = self._seeking(pos, self._wall, playing)
        focal = self._focal(pos, len(plan), seeking)

        reading = mono() < getattr(v, "user_scroll_until", 0.0)

        if reading:
            if self._held is None:
                self._held, self._jolt = focal, True

            focal = min(self._held, len(plan) - 1)
        else:
            if self._held is not None or self.offset != 0.0:
                self._jolt = True

            self._held = None
            self.offset = 0.0

        v.focus_idx = focal

        stiff, damp = _spring_policy(seeking, self._gap(focal))

        # Scrolled away, every ad-lib is out; back in sync they fold again.
        shut = frozenset() if reading else self.shut_adlibs(live, focal, pos)

        if fresh:
            self._shown = {}

        self.show_adlibs(shut, step)
        if shut:
            offs, total = self.shut_offs(plan, shut)
        else:
            offs = [entry[0] for entry in plan]

        self._offs = offs
        lift = (self.adlib_lift(plan, shut, focal, total)
                if not reading and getattr(v, "adlibs_with_line", False)
                else 0.0)

        if lift > self._lift + 0.5:
            self._jolt = True       # one move with the ad-lib, not staggered

        self._lift = lift
        # Off by one moves only where the column sits, as on the stack: the
        # sung line keeps its scale and its sharpness.
        aim = focal if reading else self._aim_of(focal, len(plan))
        base = (H * getattr(self.v, "focus_height", self.ALIGN)
                - plan[aim][1] / 2 - offs[aim] - lift)
        self._bounds = (min(0.0, -offs[aim]),
                        max(0.0, base + total - H / 2))
        self.offset = max(self._bounds[0], min(self._bounds[1], self.offset))
        # Lost scrolling: the column looks away and back (Renderer.hunt_shift).
        hunt = self.hunt_shift(offs[aim], -H * 0.25,
                               max(H * 0.25, total - H * 0.30), H)

        if hunt:
            self._jolt = True       # one sweep, not a staggered wave

        top = base - self.offset - hunt

        stride = plan[focal][1] * 2.0
        shift = 0.0 if self._last_top is None else top - self._last_top
        gentle = self._last_top is not None and -stride <= shift <= 0.01
        self._last_top = top
        spacing = (self.STAGGER
                   if gentle and not getattr(v, "calm", False) and not (seeking or fresh or self._jolt)
                   else 0.0)
        self._jolt = False
        small = 1.0 if getattr(v, "calm", False) else 1.0 + (self.SCALE - 1.0) * (1.0 - v.browse)
        placed, self._placed = self._placed, frozenset()

        self._swing(plan, offs, top, H, step, (stiff, damp), spacing, small, focal, live, playing,
                    fresh, placed)

        v.line_rects = self._paint_lines(p, plan, live, pos, x0, width, H)

        self._warm_next(plan, live, width)

    def _swing(self, plan, offs: list, top: float, H: int, step: float, springs: tuple,
               spacing: float, small: float, focal: int, live, playing: bool, fresh: bool,
               placed: frozenset) -> None:
        """Every line's springs aimed at its place, the column's top at `top`, and moved on by
        `step`: the lines set off one after another, `spacing` seconds apart. Those of
        `placed` are put there."""
        stiff, damp = springs
        delay = 0.0
        # Only a document far longer than a song (text art, an hour-long
        # file) or two songs in one column: a song's own moves as it always has.
        long_doc = len(plan) > LONG_DOC or self.joined() is not None

        for i, entry in enumerate(plan):
            # Aimed at a whole pixel, so that a line which has arrived has no
            # fraction left to glide by -- see _paint_line_at -- and is drawn
            # as sharp glyphs, not pictures. Half a pixel, once, at rest.
            sp, sc = self.ys[i], self.scales[i]
            goal = 1.0 if (i == focal or i in live or not playing) else small

            if long_doc:
                raw, h_i = top + offs[i], entry[1]

                if ((raw + h_i < -H and sp.value + h_i < -H)
                        or (raw > 2 * H and sp.value > 2 * H)):
                    # Out of sight a screen away at both ends of its move:
                    # put there, not swung (renderers.md, 2026-11-08).
                    if (sp._f is not None or sp._queued is not None
                            or abs(sp.value - raw) > 0.5):  # on_grid moves <= .5
                        sp.set_position(self.on_grid(raw))

                    if sc._f is not None or sc._queued is not None or sc.value != goal:
                        sc.set_position(goal)

                    continue

            y = self.on_grid(top + offs[i])

            if i in placed:
                sp.set_position(y)
                sc.set_position(small)

            if not (sp._f is None and sp._queued is None
                    and abs(sp.target - y) < 0.001 and sp.stiffness == stiff
                    and sp.damping == damp and sp.mass == 0.9):
                sp.set_params(stiff, damp, 0.9)
                if fresh and i == focal:
                    sp.set_target(y)
                else:
                    sp.set_target(y, delay)

                sp.update(step)

            if not (sc._f is None and sc._queued is None
                    and abs(sc.target - goal) < 0.001 and sc.stiffness == 100.0
                    and sc.damping == 25.0 and sc.mass == 2.0):
                sc.set_params(100.0, 25.0, 2.0)
                sc.set_target(goal, delay)
                sc.update(step)

            if y + entry[1] >= 0:
                delay += spacing
                if i >= focal:
                    spacing /= self.STAGGER_DECAY

    def _paint_lines(self, p, plan, live, pos: float, x0: float, width: float, H: int) -> list:
        """The lines in view, each where its spring has got to; every line's box (line_rects)."""
        v = self.v
        m = H if (v.zero_g > 0 or v.clouds > 0) else 40
        clouds = v.clouds > 0
        rects, deferred = [], []
        new, came = self.coming_in()
        pin_i = self.credits_index() if self.credits_pinned() else None

        for i, (_off, h, lo, hi, rows, fm, rrows, rfm, ruby, rufm) in enumerate(plan):
            y = self.ys[i].value

            if i == pin_i:
                rects.append((i, y + v.scroll, h, x0 + lo, x0 + hi))

                y = self.pin_credits(y, h, fm, H)

                self._scaled(p, (i, v.lines[i], rows, fm, x0, y, pos, live),
                             self.scales[i].value, x0, width, y, h)
                continue

            fade = self.adlib_fade(i, y, h) if i in self._shown else 1.0

            if i in new:
                fade *= came

            if fade <= 0.01:
                rects.append((i, y + v.scroll, 0.0, x0 + lo, x0 + hi))
                continue

            rects.append((i, y + v.scroll, h, x0 + lo, x0 + hi))
            if y >= H + m or y + h <= -m:
                continue

            if fade < 0.99:
                args = (i, v.lines[i], rows, fm, x0, y, pos, live,
                        rrows, rfm, ruby, rufm)
                s_i = self.scales[i].value

                self.faded(p, fade, lambda: self._scaled(
                    p, args, s_i, x0, width, y, h))
                continue

            if clouds and live and self.away(i, live) > 3:
                continue

            args = (i, v.lines[i], rows, fm, x0, y, pos, live,
                    rrows, rfm, ruby, rufm)

            if clouds and (i in live or v.activation.get(i, 0.0) > 0.02):
                deferred.append((args, self.scales[i].value, y, h))
            else:
                self._scaled(p, args, self.scales[i].value, x0, width, y, h)

        for args, s, y, h in deferred:
            self._scaled(p, args, s, x0, width, y, h)

        return rects

    def _scaled(self, p, args, s: float, x0: float, width: float,
                y: float, h: float) -> None:
        """One line under its own scale if it has one; no transform at full
        size, so the sung line stays sharp."""
        if abs(s - 1.0) < self.SCALE_EPS:
            self._paint_line(p, *args)
            return

        p.save()
        self.scale_about(p, s, x0, width, y, h)
        self._paint_line(p, *args)
        p.restore()
