"""Spicy: Spicy Lyrics' own animation, letter by letter."""

from __future__ import annotations

import math
from collections import OrderedDict

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPen, QPixmap,
)

from drawing import reduce_motion as RM
from words import periodic as PT
from . import word_ink as WI
from .amll import Amll
from .base import Renderer
from .common import _blur, _playing, adv, blit, font_key, mono, row_rtl, TEXT
from .easing import _bezier
from .flow import Flow
from .spicy_curves import _css_linear, _Curve, _Frag, _gauss, _rtl, _Spr, _Tween, RowsRead


class Spicy(Renderer):
    """Spicy Lyrics' renderer as the Spicetify extension draws it (springs per
    syllable, letter splits, gradient fill, shadow-drawn idle lines). See
    `knob`."""

    name = "Spicy Lyrics"
    scrolls = False
    hunts = True

    def rest_top(self, i: int) -> float | None:
        offs = getattr(self, "_offs", None)

        if not offs or not 0 <= i < len(offs) or self.sy is None:
            return None

        end = (self.scroll_tw[1] if self.scroll_tw is not None
               else self.wheel_to if self.wheel_to is not None else self.sy)

        return end + offs[i]

    SCALE = _Curve([(0, 0.95), (0.7, 1.0505), (1, 1)])
    YOFF = _Curve([(0, 1 / 100), (0.9, -(1 / 60)), (1, 0)])
    GLOW = _Curve([(0, 0), (0.15, 1), (0.6, 1), (1, 0)])
    L_SCALE = _Curve([(0, 0.95), (0.7, 1.175), (1, 1)])
    L_YOFF = _Curve([(0, 1 / 100), (0.9, -(1 / 56)), (1, 0)])
    D_SCALE = _Curve([(0, 0.75), (0.7, 1.05), (1, 1)])
    D_YOFF = _Curve([(0, 0), (0.9, -0.12), (1, 0)])
    D_GLOW = _Curve([(0, 0), (0.6, 1), (1, 1)])
    D_OP = _Curve([(0, 0.35), (0.6, 1), (1, 1)])
    Y_SPR = (1.45, 0.4)
    SC_SPR = (0.88, 0.64)
    G_SPR = (1.18, 0.56)
    DOT_Y_SPR = (1.25, 0.4)
    DOT_SC_SPR = (0.7, 0.6)
    DOT_G_SPR = (1.0, 0.5)
    DOT_OP_SPR = (1.0, 0.5)
    SUNG_LETTER_GLOW = 0.2
    LETTER_GLOW_OP = 1.85

    LETTER_MIN = 1.0
    LETTER_TRIM = 0.25
    PRE_HIDDEN = 0.5
    DOT_PAD = -0.55

    BLUR_STEP = 1.25
    BLUR_MAX = BLUR_STEP * 5 + BLUR_STEP * 0.465
    NOT_SUNG_OP = 0.51
    SUNG_OP = 0.497
    ALPHA = (0.85, 0.5)
    BG_ALPHA = (0.6, 0.3)
    LINE_EASE = staticmethod(_bezier(0.61, 1.0, 0.88, 1.0))
    CSS_EASE = staticmethod(_bezier(0.25, 0.1, 0.25, 1.0))
    DOT_HIDE = staticmethod(_css_linear([
        (0, 0), (-0.006, .094), (-0.029, .18), (-0.157, .433),
        (-0.185, .514), (-0.189, .559), (-0.182, .60), (-0.163, .639),
        (-0.133, .676), (-0.074, .723), (0.006, .767), (0.238, .85),
        (0.566, .927), (1, 1)]))
    HOVER_GROW = staticmethod(_css_linear([
        (0, 0), (0.013, .01), (0.051, .022), (0.404, .098), (0.51, .126),
        (0.602, .155), (0.683, .187), (0.754, .222), (0.813, .26),
        (0.861, .302), (0.9, .348), (0.931, .40), (0.972, .527),
        (0.992, .702), (1, 1)]))

    LINE_GAP = 0.3

    BUILDS = 2

    COOLDOWN = 0.75
    DRASTIC = 1.0
    OVERSCAN = 5
    SCROLL_EASE = staticmethod(_bezier(0.42, 0.0, 0.58, 1.0))

    def __init__(self, view) -> None:
        super().__init__(view)

        self.now = getattr(view, "frame_now", mono)
        self._key = None
        self._builds = self.BUILDS

        self._reset()

    def _reset(self) -> None:
        self.sy = None
        self.scroll_tw = None
        self.wheel_to = None
        self.last_line = None
        self.last_pos = None
        self.last_user = -1e9
        self.hide_blur = False
        self.anim: dict = {}
        self.op: dict = {}
        self.dotline: dict = {}
        self.hover: dict = {}
        self._t = None
        self._pix: dict = {}
        self._pix_bytes = 0
        self._frags: dict = {}
        self._lays: dict = {}
        self._pairs: dict = {}
        self._halos: OrderedDict = OrderedDict()
        self._halo_bytes = 0

    # ------------------------------------------------------------ the model
    def _rebase(self) -> None:
        """A new song starts from nothing; a better source for the same one
        keeps what has already been sung. Keyed as Amll._rebase keys it."""
        v = self.v
        tid = getattr(getattr(v, "clock", None), "tid", None)
        j = self.joined()
        key = j.key if j is not None else ("tid", tid) if tid else (
            "ink", len(v.lines),
            hash(tuple((ln.get("text") or "") for ln in v.lines)))

        if key != self._key:
            self._key = key

            self._reset()

    def frags_of(self, i: int, lay):
        """Line `i`'s rows as Spicy's elements, cached against the layout."""
        rows, fm, font = lay[0], lay[1], lay[5]
        hit = self._frags.get(i)

        if hit is not None and hit[0] is rows:
            return hit[1]

        out = []
        rtl = any(_rtl(f[2]) for row in rows for f in row)

        for r_i, row in enumerate(rows):
            for run in self.words_of(row):
                inked = [(k, f) for k, f in run if f[2].strip()]

                for n, (k, (x, _w, txt, s, e)) in enumerate(inked):
                    core = txt.strip()

                    x += fm.horizontalAdvance(txt[:len(txt) - len(txt.lstrip())])

                    w = fm.horizontalAdvance(core)

                    if len(inked) == 1:
                        origin = 0.5
                    elif n == 0:
                        origin = 0.0 if rtl else 1.0
                    elif n == len(inked) - 1:
                        origin = 1.0 if rtl else 0.0
                    else:
                        origin = 0.5

                    letters = None

                    if (s is not None and e is not None
                            and e - s >= self.LETTER_MIN and not _rtl(core)):
                        letters = self._letters(core, fm, font)

                    out.append(_Frag(r_i, x, w, core, s, e, origin, letters,
                                     (r_i, k, WI.split_before(row, k))))

        if hit is not None:
            self._carry_frags(hit[1], out)

        self._frags[i] = (rows, out)

        return out

    @staticmethod
    def _carry_frags(old, new) -> None:
        """The springs of a line's words onto its rebuilt fragments, where the
        words are the same ones: another source's times for the same sync, or
        the same words laid out again. The words being sung carry on rather
        than rise again from their first frame."""
        if len(old) != len(new) or any(a.core != b.core for a, b in zip(old, new)):
            return

        for a, b in zip(old, new):
            b.sc, b.y, b.g, b.op, b.rest = a.sc, a.y, a.g, a.op, a.rest

            if a.letters and b.letters and len(a.letters) == len(b.letters):
                for la, lb in zip(a.letters, b.letters):
                    lb[3:] = la[3:]

    def remap_lines(self, pairs: dict, n: int) -> None:
        """Per-line state onto a retimed document's indices (LyricsView.
        carry_lines): a gap marker that came or went with the new times
        would otherwise hand every later line its neighbour's."""
        for name in ("op", "dotline", "hover", "_frags"):
            got = getattr(self, name)

            setattr(self, name, {pairs[i]: x for i, x in got.items() if i in pairs})

        if self.last_line is not None:
            self.last_line = pairs.get(self.last_line)

    def split_off(self, pairs: dict, n: int, first: int, by: float, key, j) -> None:
        super().split_off(pairs, n, first, by, key, j)

        self._key = key

        if self.last_pos is not None:
            self.last_pos -= by

        offs = getattr(self, "_offs", None)
        down = offs[first] if first and offs and first < len(offs) else 0.0

        if down and self.sy is not None:
            self.sy += down
            if self.scroll_tw is not None:
                a, b, *rest = self.scroll_tw
                self.scroll_tw = (a + down, b + down, *rest)

            if self.wheel_to is not None:
                self.wheel_to += down

        if self._pix_w is None:
            return

        # The resting lines' pictures too: drawn again they would sit another part of a pixel off.
        rows = {i: self._frags[k][0] for i, k in pairs.items() if k in self._frags}
        kept, self._pix = self._pix, {}

        for sig, got in kept.items():
            if sig[0] in rows and sig[8] == id(rows[sig[0]]):
                k = pairs[sig[0]]
                sig = (k, *sig[1:8], id(self.lay(k, self._pix_w)[0]), *sig[9:])

            self._pix[sig] = got

    _pix_w = None       # the width the resting lines' pictures are drawn for

    def _letters(self, core: str, fm, font):
        offs = self.shaped_offsets(core, font, fm)
        out, ci = [], 0

        for g in Amll.graphemes(core):
            lx = offs[ci] if ci < len(offs) else fm.horizontalAdvance(core[:ci])
            nx = (offs[ci + len(g)] if ci + len(g) < len(offs)
                  else fm.horizontalAdvance(core))

            out.append([g, lx, max(0.0, nx - lx), None, None, None])
            ci += len(g)

        return out

    @staticmethod
    def state(pos: float, s, e) -> str:
        if s is None or pos < s:
            return "N"

        return "S" if e is None or pos >= e else "A"

    def _by_place(self, states, frags, pos: float) -> set:
        """How each line is drawn by its place, not its own clock: above the
        current line finished, below it untouched; the current line is the
        last started."""
        lines = self.v.lines
        cur = -1

        for i, ln in enumerate(lines):
            if states[i] is not None and ln.get("start") is not None \
                    and ln["start"] <= pos:
                cur = i

        snap = set()

        for i, st in enumerate(states):
            if st is None:
                continue

            if st == "A":
                ends = [fr.e for fr in frags[i] if fr.e is not None]

                if i < cur and ends and max(ends) <= pos:
                    states[i] = "S"

                    snap.add(i)

                continue

            begun = lines[i].get("start") is None or lines[i]["start"] <= pos
            states[i] = "S" if i <= cur and begun else "N"

        return snap

    @staticmethod
    def progress(pos: float, s, e) -> float:
        if s is None or e is None or pos <= s:
            return 0.0

        return 1.0 if pos >= e else (pos - s) / (e - s)

    @staticmethod
    def dot_times(ln):
        """Syllable.ts: three dots across the gap, the last out 0.55s early."""
        s, e = ln["start"], ln["end"]
        total = e - s
        base, pad = total / 3, Spicy.DOT_PAD / 3
        d1 = max(s, s + base + pad)
        d2 = max(d1, s + base * 2 + pad * 2)
        d3 = max(d2, s + total + Spicy.DOT_PAD)

        return ((s, d1), (d1, d2), (d2, d3))

    # -------------------------------------------------------- the animator
    def _word(self, fr: _Frag, st: str, pct: float, dt: float) -> None:
        if fr.sc is None:
            fr.sc = _Spr(self.SCALE.at(0), *self.SC_SPR)
            fr.y = _Spr(self.YOFF.at(0), *self.Y_SPR)
            fr.g = _Spr(self.GLOW.at(0), *self.G_SPR)

        at = pct if st == "A" else (0.0 if st == "N" else 1.0)

        fr.sc.goal(self.SCALE.at(at))
        fr.y.goal(self.YOFF.at(at))
        fr.g.goal(self.GLOW.at(at))
        if st == "S":
            for spr in (fr.sc, fr.y, fr.g):
                spr.settle()

        fr.sc.step(dt)
        fr.y.step(dt)
        fr.g.step(dt)

    def _letter_springs(self, lt) -> None:
        if lt[3] is None:
            lt[3] = _Spr(self.L_SCALE.at(0), *self.SC_SPR)
            lt[4] = _Spr(self.L_YOFF.at(0), *self.Y_SPR)
            lt[5] = _Spr(self.GLOW.at(0), *self.G_SPR)

    def _group(self, fr: _Frag, pos: float, dt: float) -> None:
        """A letter group: the group moves as a word, each letter on its own."""
        s, e = fr.s, fr.e - self.LETTER_TRIM
        st = self.state(pos, s, e)

        self._word(fr, st, self.progress(pos, s, e), dt)

        n = len(fr.letters)
        step = (e - s) / n

        if st == "A":
            act, act_p = -1, 0.0

            for k in range(n):
                ls, le = s + k * step, s + (k + 1) * step

                if self.state(pos, ls, le) == "A":
                    act, act_p = k, self.progress(pos, ls, le)

                    break

            r_sc, r_y, r_g = self.L_SCALE.at(0), self.L_YOFF.at(0), self.GLOW.at(0)

            if act >= 0:
                b_sc, b_y = self.L_SCALE.at(act_p), self.L_YOFF.at(act_p)
                b_g = self.GLOW.at(act_p)

        for k, lt in enumerate(fr.letters):
            self._letter_springs(lt)

            ls, le = s + k * step, s + (k + 1) * step

            if st == "A":
                t_sc, t_y, t_g = r_sc, r_y, r_g
                lst = self.state(pos, ls, le)

                if act >= 0:
                    d = abs(k - act)
                    fall = 1 / (1 + d ** 2.8)
                    gfall = 1 / (1 + d * 0.9)
                    t_sc = r_sc + (b_sc - r_sc) * fall
                    t_y = r_y + (b_y - r_y) * fall
                    t_g = r_g + (b_g - r_g) * gfall

                if lst == "N":
                    t_sc, t_y, t_g = r_sc, r_y, r_g
                elif lst == "S" and act == -1:
                    t_g = self.GLOW.at(self.SUNG_LETTER_GLOW)
            else:
                at = 0.0 if st == "N" else 1.0
                t_sc, t_y, t_g = (self.L_SCALE.at(at), self.L_YOFF.at(at),
                                  self.GLOW.at(at))

            lt[3].goal(t_sc)
            lt[4].goal(t_y)
            lt[5].goal(t_g)
            if st == "S":
                for spr in lt[3:6]:
                    spr.settle()

            lt[3].step(dt)
            lt[4].step(dt)
            lt[5].step(dt)

    def _dot(self, fr: _Frag, st: str, pct: float, dt: float) -> None:
        if fr.sc is None:
            fr.sc = _Spr(self.D_SCALE.at(0), *self.DOT_SC_SPR)
            fr.y = _Spr(self.D_YOFF.at(0), *self.DOT_Y_SPR)
            fr.g = _Spr(self.D_GLOW.at(0), *self.DOT_G_SPR)
            fr.op = _Spr(self.D_OP.at(0), *self.DOT_OP_SPR)

        at = pct if st == "A" else (0.0 if st == "N" else 1.0)

        for spr, curve in ((fr.sc, self.D_SCALE), (fr.y, self.D_YOFF),
                           (fr.g, self.D_GLOW), (fr.op, self.D_OP)):
            spr.goal(curve.at(at))
            if st == "S":
                spr.settle()

            spr.step(dt)

    def dots_of(self, i: int):
        hit = self._frags.get(i)

        if hit is None or hit[0] != "dots":
            ln = self.v.lines[i]
            hit = ("dots", [_Frag(0, 0.0, 0.0, "•", s, e, 0.5, None)
                            for s, e in self.dot_times(ln)])
            self._frags[i] = hit

        return hit[1]

    def animate(self, pos: float, dt: float, frags, states) -> None:
        """One Animate() call: the Syllable branch of LyricsAnimator.ts."""
        lines = self.v.lines
        order = [i for i in range(len(lines)) if not lines[i].get("credits")]

        for k, i in enumerate(order):
            st = states[i]

            if st == "A":
                for fr in frags[i]:
                    fr.rest = False

                    if fr.letters and not lines[i].get("dots"):
                        self._group(fr, pos, dt)
                        continue

                    fst = self.state(pos, fr.s, fr.e)
                    pct = self.progress(pos, fr.s, fr.e)

                    if lines[i].get("dots"):
                        self._dot(fr, fst, pct, dt)
                    else:
                        self._word(fr, fst, pct, dt)
            elif st == "S":
                nxt = order[k + 1] if k + 1 < len(order) else None

                if nxt is not None and states[nxt] == "S":
                    for fr in frags[i]:
                        if fr.rest:
                            continue

                        if not self._resting(fr):
                            self._rest(fr, bool(lines[i].get("dots")))

                        fr.rest = True

                    continue

                for fr in frags[i]:
                    fr.rest = False

                    if fr.sc is None:
                        self._rest(fr, bool(lines[i].get("dots")))
                        continue

                    if lines[i].get("dots"):
                        self._dot(fr, "S", 1.0, dt)
                    elif fr.letters:
                        self._group(fr, max(pos, fr.e), dt)
                    else:
                        self._word(fr, "S", 1.0, dt)
            elif st == "N":
                for fr in frags[i]:
                    fr.rest = False
                    fr.sc = fr.y = fr.g = fr.op = None

                    for lt in fr.letters or ():
                        lt[3] = lt[4] = lt[5] = None

    def _resting(self, fr: _Frag) -> bool:
        """Already settled finished, as _rest leaves it."""
        return (fr.sc is not None and fr.sc.v == 0.0 and fr.y.v == 0.0
                and fr.g.v == 0.0 and fr.sc.p == fr.sc.g and fr.y.p == fr.y.g
                and fr.g.p == fr.g.g and fr.sc.g == (self.D_SCALE.end()
                if fr.op is not None else self.SCALE.end()))

    def _rest(self, fr: _Frag, dots: bool) -> None:
        """Springs already settled at the end of the syllable."""
        if dots:
            fr.sc = _Spr(self.D_SCALE.end(), *self.DOT_SC_SPR)
            fr.y = _Spr(self.D_YOFF.end(), *self.DOT_Y_SPR)
            fr.g = _Spr(self.D_GLOW.end(), *self.DOT_G_SPR)
            fr.op = _Spr(self.D_OP.end(), *self.DOT_OP_SPR)

            fr.op.settle()
        else:
            fr.sc = _Spr(self.SCALE.end(), *self.SC_SPR)
            fr.y = _Spr(self.YOFF.end(), *self.Y_SPR)
            fr.g = _Spr(self.GLOW.end(), *self.G_SPR)

            for lt in fr.letters or ():
                lt[3] = _Spr(self.L_SCALE.end(), *self.SC_SPR)
                lt[4] = _Spr(self.L_YOFF.end(), *self.Y_SPR)
                lt[5] = _Spr(self.GLOW.end(), *self.G_SPR)

                for spr in lt[3:6]:
                    spr.settle()

        for spr in (fr.sc, fr.y, fr.g):
            spr.settle()

    # ------------------------------------------------------------- scrolling
    def aim_line(self, pos: float):
        """The line to scroll to: the stack's, not Spicy's. See the class
        docstring. LyricsView.tick asks the same question the same way."""
        import lyric_doc as SL

        v = self.v

        if not v.lines:
            return None

        i = SL.focus_index(v.lines, pos, self.knob("scroll_lead", 0.0),
                           self.knob("scroll_when", "") == "next start")

        if i is None or i < 0:
            return None

        aim = getattr(v, "troll_aim", None)

        if aim is not None and self.knob("off_by_one", 0.0) > 0:
            i = aim(i)

        return max(0, min(len(v.lines) - 1, i))

    def _aim(self, i: int, offs, hs, H: int, now: float, instant: bool) -> None:
        want = H * self.knob("focus_height", 0.40) - hs[i] / 2 - offs[i]
        self.wheel_to = None

        if instant or self.sy is None:
            self.sy, self.scroll_tw = want, None

            return

        cur = self.sy
        dur = min(math.sqrt(abs(want - cur)), 12.0) / 60.0
        self.scroll_tw = (cur, want, now, dur)

    def _scroll(self, pos: float, playing: bool, offs, hs, H: int, now: float):
        """ScrollToActiveLine's mechanics, on the stack's choice of line."""
        cur = self.aim_line(pos)
        last, self.last_pos = self.last_pos, pos

        if cur is None:
            return None

        drastic = last is not None and abs(pos - last) > self.DRASTIC
        moved = last is not None and not playing and pos != last

        if self.last_line is None or drastic or moved:
            instant = self.last_line is None or drastic
            self.last_line = cur
            self.hide_blur, self.last_user = False, -1e9

            self._aim(cur, offs, hs, H, now, instant)
            return cur

        if math.isinf(getattr(self.v, "user_scroll_until", 0.0)):
            return cur          # held for the resume button

        recall, self._recall = getattr(self, "_recall", False), False

        # Asked only where it can change something: it looks at every line.
        if recall or ((self.hide_blur or cur != self.last_line)
                      and now - self.last_user > self.COOLDOWN
                      and self._near_view(cur, offs, hs, H)):
            self.hide_blur = False

            if cur != self.last_line or recall:
                self.last_line = cur

                self._aim(cur, offs, hs, H, now, False)

        return cur

    def _near_view(self, i: int, offs, hs, H: int) -> bool:
        """Visible, or inside the virtualizer's overscan of five lines."""
        sy = self.sy or 0.0
        shown = [j for j in range(len(offs))
                 if sy + offs[j] + hs[j] > 0 and sy + offs[j] < H]

        if not shown:
            return False

        return min(shown) - self.OVERSCAN <= i <= max(shown) + self.OVERSCAN

    def wheel(self, dy: float) -> bool:
        if not self.v.synced or self.sy is None:
            return False

        self.scroll_tw = None
        lo, hi = getattr(self, "_bounds", (-1e9, 1e9))
        to = self.sy if self.wheel_to is None else self.wheel_to
        self.wheel_to = max(lo, min(hi, to + dy * 0.8))
        self.last_user = self.now()
        self.hide_blur = True

        return True

    def release(self) -> None:
        self.last_user, self._recall = -1e9, True

    def animating(self) -> bool:
        now = self.now()

        if (self.scroll_tw is not None or self.wheel_to is not None
                or self.hunt_moving()):
            return True

        if any(t.moving(now) for t in self.op.values()):
            return True

        if any(a.moving(now) or b.moving(now)
               for a, b in list(self.dotline.values()) + list(self.hover.values())):
            return True

        for _rows, frs in self._frags.values():
            for fr in frs:
                if fr.rest:
                    continue

                if fr.sc is not None and not (fr.sc.asleep() and fr.y.asleep()
                                              and fr.g.asleep()):
                    return True

        return self.hide_blur and now - self.last_user <= self.COOLDOWN + 0.1

    # ------------------------------------------------------------- the type
    def em(self, width: float) -> float:
        """--DefaultLyricsSize: clamp(1.85rem, 7cqw, 3.5rem), times Text size."""
        k = self.knob("font_scale", 1.0)

        if not self.v.synced:
            return max(12.8, min(40.0, width * 0.05)) * k

        return max(29.6, min(56.0, width * 0.07)) * k

    def font(self, px: float, bg: bool = False) -> QFont:
        """The window's own lyric font -- the Font setting, its weight and
        all -- at Spicy's size. Spicy ships a face of its own and draws its
        lines at 700; neither is a reason to overrule what was picked here.
        """
        get = getattr(self.v, "lyric_font", None)
        f = QFont(get(bg)) if get is not None else QFont(self.v.family)

        f.setPixelSize(max(1, int(round(px))))
        try:
            for tag in ("liga", "clig"):
                f.setFeature(QFont.Tag(tag), 0)
        except (AttributeError, TypeError):
            pass

        return f

    def face(self) -> str:
        key = getattr(self.v, "lyric_font_key", None)

        return key() if key is not None else self.v.family

    def face_pair(self, px: float, bg: bool = False):
        """(font, metrics) shared by every line at this size, keyed by face,
        rounded size and background."""
        key = (self.face(), max(1, int(round(px))), bool(bg))
        got = self._pairs.get(key)

        if got is None:
            if len(self._pairs) > 32:
                self._pairs.clear()

            font = self.font(px, bg)
            got = self._pairs[key] = (font, QFontMetricsF(font))

        return got

    def lay(self, i: int, width: float):
        """A line set at Spicy's size (bg at 3/4, rows 1.18em apart, 5cqw padding):
        (rows, fm, h, rrows, rfm, font, rfont, pitch, ox-shift,
        ruby, rufont, rufm, row-tops, baseline-in-row)."""
        v = self.v
        ln = v.lines[i]
        fam = self.face()
        own = (ln.get("pieces"), ln.get("pieces_roman"))
        key = (i, int(width), fam, v.align, v.roman, v.furigana, v.periodic,
               v.synced,
               id(ln), id(own[0]), id(own[1]), getattr(v, "_ink_gen", 0),
               self.knob("font_scale", 1.0))
        hit = self._lays.get(key)

        if hit is not None:
            return hit[0]

        em = self.em(width)

        if ln.get("credits"):
            rows, fm, h = v.layout_line(i, width)[:3]
            out = (rows, fm, h, [], None, None, None, 0.0, 0.0,
                   [], None, None, None, fm.ascent())
        else:
            bg = bool(ln.get("background"))
            px = em * (0.75 if bg else 1.0)
            font, fm = self.face_pair(px, bg)
            pitch, row_base = self._pitch(font, fm, px)
            align = v.line_align(ln)
            avail = width * 0.95
            shift = {"left": 0.0, "centre": width * 0.025}.get(align, width * 0.05)

            if ln.get("dots"):
                out = ([], fm, 0.0, [], None, font, None, pitch, shift,
                       [], None, None, None, row_base)
            else:
                rows = v.wrap_pieces(v.line_pieces(ln), fm, avail, align)
                ruby, _ = v.ruby_rows(ln, rows, fm)
                rufont = rufm = None
                ruh = 0.0
                bands = [0.0] * len(rows)

                if ruby:
                    rufont, rufm = self.face_pair(px * 0.34, bg)
                    ruh = rufm.height() * 0.92
                    bands = [ruh if r_i < len(ruby) and ruby[r_i] else 0.0
                             for r_i in range(len(rows))]

                tops, y_ = [], 0.0

                for b in bands:
                    tops.append(y_)
                    y_ += pitch + b

                tops.append(y_)

                h = y_
                rrows, rfm, rfont = [], None, None

                if v.roman == "under" and ln.get("pieces_roman"):
                    rfont, rfm = self.face_pair(px * 0.6, bg)
                    rrows = RowsRead(v.wrap_pieces(v.roman_pieces(ln), rfm,
                                                   avail, v.roman_align(ln, align)))

                    if v.periodic in PT.READS:
                        rrows.rufont, rrufm = self.face_pair(px * 0.26, bg)
                        rrows.ruby, rrows.rufm = v.roman_ruby(ln, rrows, rfm,
                                                              rrufm)

                    h += pitch * 0.1 + len(rrows) * (rfm.height() * 1.04
                                                     + v.ruby_h(rrows.rufm))

                out = (rows, fm, h, rrows, rfm, font, rfont, pitch, shift,
                       ruby, rufont, rufm, tops, row_base)

        if len(self._lays) > max(4000, 2 * len(v.lines)):   # all of them are asked for each frame
            self._lays.clear()

        self._lays[key] = (out, ln, own)        # the last two held: they are in the key by id()

        return out

    _INK: dict = {}

    @classmethod
    def _pitch(cls, font, fm, px: float):
        """(row pitch, baseline below the row top): line-height 1.1818 with the
        glyph box centred, unless the font's ink would reach into the next row;
        then rows open to fit the ink plus 0.1em, the ink centred."""
        big = QFont(font)

        big.setPixelSize(200)

        key = big.key()
        ink = cls._INK.get(key)

        if ink is None:
            if len(cls._INK) > 256:
                cls._INK.clear()

            bm = QFontMetricsF(big)
            ink = cls._INK[key] = (-bm.tightBoundingRect("bdfhklt").top() / 200,
                                   bm.tightBoundingRect("gjpqy").bottom() / 200)

        up, dn = ink[0] * px, ink[1] * px
        pitch = px * 1.1818

        if up + dn + px * 0.1 <= pitch:
            return pitch, (pitch - fm.height()) / 2 + fm.ascent()

        pitch = up + dn + px * 0.1

        return pitch, (pitch - up - dn) / 2 + up

    def lays_all(self, width: float, n: int) -> list:
        """`lay` for every line, with the cache key's common part built once."""
        v = self.v
        lines = v.lines
        w, fam = int(width), self.face()
        mode = (v.align, v.roman, v.furigana, v.periodic, v.synced)
        ink = getattr(v, "_ink_gen", 0)
        scale = self.knob("font_scale", 1.0)
        get = self._lays.get
        out = []

        for i in range(n):
            ln = lines[i]
            hit = get((i, w, fam, *mode, id(ln), id(ln.get("pieces")),
                       id(ln.get("pieces_roman")), ink, scale))

            out.append(hit[0] if hit is not None else self.lay(i, width))

        return out

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v

        if not v.synced:
            self._static(p, x0, width, H)
            return

        self._rebase()

        self._builds = self.BUILDS
        now = self.now()
        dt = 0.0 if self._t is None else max(0.0, min(1.0, now - self._t))
        self._t = now
        pos = v.position() - v.track_offset()
        playing = _playing(v)
        lines = v.lines
        n = len(lines)
        v.content_h = 0.0

        if not n:
            v.line_rects = []

            return

        self._em = self.em(width)
        self._cq = width / 100.0
        self._pix_w = width
        lays = self.lays_all(width, n)
        states = [None if ln.get("credits")
                  else self.state(pos, ln.get("start"), ln.get("end"))
                  for ln in lines]
        frags = [self.dots_of(i) if ln.get("dots")
                 else ([] if ln.get("credits")
                       else self.frags_of(i, lays[i]))
                 for i, ln in enumerate(lines)]
        snap = self._by_place(states, frags, pos)

        self.animate(pos, dt, frags, states)
        for i in snap:
            dots = bool(lines[i].get("dots"))

            for fr in frags[i]:
                self._rest(fr, dots)

        ls = self.knob("line_spacing", 1.0)
        hs, offs, total, shows = self._places(lines, lays, states, pos, now, ls)
        self._bounds = (H / 2 - total, H / 2)
        # Current line position, Text size and Line spacing are part of where
        # the line goes: a change re-aims at once, as a resize does, not at
        # the next line.
        geom = (int(width), int(H), self.knob("focus_height", 0.40),
                round(self._em, 2), ls)

        if geom != getattr(self, "_geom", geom) and self.last_line is not None \
                and self.last_line < n:
            self.hide_blur, self.last_user = False, -1e9

            self._aim(self.last_line, offs, hs, H, now, True)

        self._geom = geom
        focal = self._scroll(pos, playing, offs, hs, H, now)

        self._move_column(dt, now, H)

        v.focus_idx = focal if focal is not None else -1
        # Lost scrolling: the column looks away and back (Renderer.hunt_shift).
        hunt = self.hunt_shift(H * self.knob("focus_height", 0.40) - self.sy,
                               -H * 0.25, max(H * 0.25, total - H * 0.30), H)
        act = [i for i in range(n) if states[i] == "A"]

        if act:
            self._blur_from = act[-1]

        here = focal if focal is not None else getattr(self, "_blur_from", None)
        self._offs = offs

        self._paint_column(p, x0, width, H, self.sy - hunt, offs, hs, lays, states, frags, shows,
                           snap, here, bool(hunt), pos, now)

    def _places(self, lines, lays, states, pos: float, now: float, spacing: float) -> tuple:
        """(heights, tops from the column's, its whole height, {interlude: its dots' state}) of
        the lines."""
        em = self._em
        n = len(lines)
        hs, offs, shows, off = [], [], {}, 0.0

        for i, ln in enumerate(lines):
            offs.append(off)

            if ln.get("dots"):
                shows[i] = self._dot_state(i, ln, states[i], pos, now)
                room = self.v.gap_open(i, pos)
                h, gap = em * 1.1818 * room, em * self.LINE_GAP * spacing * room
            else:
                over_bg = i + 1 < n and lines[i + 1].get("background")
                h, gap = lays[i][2], self._cq * 0.2 if over_bg else em * self.LINE_GAP * spacing

            hs.append(h)
            off += h + gap

        return hs, offs, off, shows

    def _move_column(self, dt: float, now: float, H: int) -> None:
        """`sy`, where the column's top is on screen, one frame on: along the scroll the song
        started, and after the wheel."""
        if self.scroll_tw is not None:
            a0, b0, t0, dur = self.scroll_tw
            k = 1.0 if dur <= 0 else min(1.0, (now - t0) / dur)
            self.sy = a0 + (b0 - a0) * self.SCROLL_EASE(k)

            if k >= 1.0:
                self.scroll_tw = None

        if self.wheel_to is not None and self.sy is not None:
            self.sy += (self.wheel_to - self.sy) * (1.0 - math.exp(-dt * 24.0))
            if abs(self.wheel_to - self.sy) < 0.3:
                self.sy, self.wheel_to = self.wheel_to, None

        if self.sy is None:
            self.sy = H * 0.4

    _rank = (None, 0, [])       # ranks, and the document they are of

    def _ranks(self, lines) -> list:
        """Each line's place counted in main lines, once per document."""
        if self._rank[0] is not lines or self._rank[1] != len(lines):
            out, at = [], -1

            for ln in lines:
                at += not (ln.get("background") or ln.get("dots") or ln.get("credits"))
                out.append(max(0, at))

            self._rank = (lines, len(lines), out)

        return self._rank[2]

    def _paint_column(self, p, x0, width, H, base, offs, hs, lays, states, frags, shows, snap,
                      here, hunting: bool, pos: float, now: float) -> None:
        """Every line in view with the column's top at `base`; `here`: the line the blur is
        counted from."""
        v = self.v
        lines = v.lines
        rank = self._ranks(lines)
        mouse = getattr(v, "mouse_pos", None)
        rects = []
        trolled = self._trolled()
        clouds = self.knob("clouds", 0.0) > 0
        deferred = []
        pin_i = self.credits_index()
        new, came = self.coming_in()

        for i, ln in enumerate(lines):
            top = base + offs[i]
            h = hs[i]

            rects.append((i, top + v.scroll, h, x0, x0 + width))
            if ln.get("dots"):
                a_, gs = shows[i]

                self._dot_line(p, i, ln, frags[i], x0, width, top, a_, gs)
                continue

            if trolled and not ln.get("credits"):
                dist = abs(rank[i] - rank[here]) if here is not None else 0
                args = (p, i, ln, lays[i], x0, width, top, pos, states[i],
                        dist, H)

                if clouds and states[i] == "A":
                    deferred.append(args)       # the sung line over the rest
                else:
                    self._troll_line(*args)

                continue

            if i == pin_i:
                top = self.pin_credits(top, h, lays[i][1], H)

            if top > H + 40 or top + h < -40:
                if i in self.op and states[i] is not None:
                    st = states[i]
                    self.op[i] = _Tween(1.0 if st == "A" else (
                        self.NOT_SUNG_OP if st == "N" else self.SUNG_OP))

                continue

            if ln.get("credits"):
                rows, fm = lays[i][0], lays[i][1]

                self._paint_credits(p, rows, fm, x0, top, width,
                                    ln.get("credit_links") or (),
                                    (came if i in new else 1.0)
                                    * self.credits_light(i, top + h / 2))
                continue

            hov = (mouse is not None and x0 <= mouse.x() <= x0 + width
                   and top <= mouse.y() <= top + h)

            self._hover_bg(p, i, hov, x0, width, top, h, now)

            st = states[i]
            tw = self.op.get(i)
            want = 1.0 if (st == "A" or hov) else (
                self.NOT_SUNG_OP if st == "N" else self.SUNG_OP)

            if tw is None:
                tw = self.op[i] = _Tween(want)

            tw.to(want, 0.0 if i in snap and not hov else 0.2,
                  self.LINE_EASE, now)

            opac = tw.value(now)

            if i in new:
                opac *= came

            dist = abs(rank[i] - rank[here]) if here is not None else 0
            band = self.knob("focus", 0)

            if band and st != "A" and not hov and not self.hide_blur:
                if dist > band + 1:
                    continue

                if dist == band + 1:
                    opac *= 0.35

            left = (self.float_gone(ln.get("end"), pos)
                    if st == "S" and not hov else None)

            if left is not None:
                if left <= 0.0:
                    continue        # floated away: the words are gone

                self._active_line(p, i, ln, lays[i], frags[i], x0, top,
                                  pos, 1.0)
                continue

            if st == "A":
                act_ = self.knob("activation", {}).get(i, 1.0)
                drop = (1.0 - act_) * 7.0 * self.knob("line_drop", 0.0)

                self._active_line(p, i, ln, lays[i], frags[i], x0, top + drop,
                                  pos, opac)
            else:
                k = _blur(self.v)

                if hunting:         # it reads every line, as the stack does
                    k *= 1.0 - getattr(v, "browse", 0.0)

                blur = min(self.BLUR_STEP * dist, self.BLUR_MAX) * k

                if hov or self.hide_blur:
                    blur = 0.0

                self._shadow_line(p, i, ln, lays[i], frags[i], x0, width, top,
                                  st, blur, opac)

        for args in deferred:
            self._troll_line(*args)

        v.line_rects = rects

    def _static(self, p, x0: float, width: float, H: int) -> None:
        """An unsynced document: every line solid white, scrolled by hand."""
        v = self.v
        top0 = v.anchor() - v.scroll
        self._em, self._cq = self.em(width), width / 100.0
        rects, off = [], 0.0

        for i, ln in enumerate(v.lines):
            lay = self.lay(i, width)
            rows, fm, h = lay[0], lay[1], lay[2]
            y = top0 + off

            rects.append((i, v.anchor() + off, h, x0, x0 + width))
            if ln.get("credits"):
                y = self.pin_credits(y, h, fm, H)

            if -40 < y + h and y < H + 40:
                if ln.get("credits"):
                    self._paint_credits(p, rows, fm, x0, y, width,
                                        ln.get("credit_links") or ())
                elif not ln.get("dots"):
                    p.save()
                    p.setFont(lay[5])
                    p.setPen(QColor(255, 255, 255))
                    self._text_rows(p, ln, lay, x0 + lay[8], y)
                    p.restore()

            off += h + self._em * self.LINE_GAP * self.knob("line_spacing", 1.0)

        v.line_rects = rects
        v.content_h = off

    def _text_rows(self, p, ln, lay, ox: float, top: float) -> None:
        """Plain text for a line, and its romanisation under it."""
        for r, row in enumerate(lay[0]):
            y = self._baseline(lay, top, r)

            for x, _w, txt, _s, _e in row:
                self.grad_text(p, QPointF(ox + x, y), txt)

        self._ruby_rows(p, lay, ox, top)
        self._roman_rows(p, ln, lay, ox, top)

    def _roman_rows(self, p, ln, lay, ox: float, top: float, pos=None,
                    fill=None) -> None:
        """The romanisation under a line. On the line being sung each piece
        is wiped across by its own clock, as the words above it are."""
        rows, fm, _h, rrows, rfm = lay[:5]

        if not rrows or rfm is None:
            return

        p.save()
        p.setFont(lay[6])

        rruh = self.v.ruby_h(getattr(rrows, "rufm", None))
        y = (top + self._row_top(lay, len(rows)) + lay[7] * 0.1
             + rfm.ascent() + self.v.ruby_lead(rruh, rrows.ruby))

        for r_i, row in enumerate(rrows):
            rtl = row_rtl(row)

            for x, w, txt, s, e in row:
                fl = self._flight(s, e, pos, rfm) if fill is not None else None

                if fl is not None and (fl[1] <= 0.01 or abs(fl[2]) < 0.002):
                    continue

                if fill is not None:
                    st = self.state(pos, s, e)
                    gp = (-20 + 120 * self.progress(pos, s, e) if st == "A"
                          else (-20.0 if st == "N" else 100.0))

                    p.setPen(fill(ox + x, w, gp, rtl))

                if fl is not None:
                    p.save()
                    self._flown(p, fl, ox + x + w / 2,
                                y - rfm.ascent() + rfm.height() / 2)

                self.grad_text(p, QPointF(ox + x, y), txt)
                if fl is not None:
                    p.restore()

            marks = rrows.ruby[r_i] if rruh and r_i < len(rrows.ruby) else ()

            if marks:
                p.setFont(rrows.rufont)

                by = self.v.ruby_base(y, rfm, rruh, rrows.rufm,
                                     rrows.ruby)

                for cx, read, s, e in marks:
                    rw = rrows.rufm.horizontalAdvance(read)

                    if fill is not None:
                        p.setPen(fill(ox + cx - rw / 2, rw,
                                      -20 + 120 * self.progress(pos, s, e)))

                    self.grad_text(p, QPointF(ox + cx - rw / 2, by), read)

                p.setFont(lay[6])

            y += rfm.height() * 1.04 + rruh

        p.restore()

    def _baseline(self, lay, top: float, row: int) -> float:
        """The baseline of a row: see _pitch."""
        pitch = lay[7]
        below = (Spicy._row_top(lay, row) if self.v.ruby_under(lay[9])
                 else Spicy._row_top(lay, row + 1) - pitch)

        return top + below + lay[13]

    @staticmethod
    def _row_top(lay, row: int) -> float:
        """Where row `row` starts, its reading band included."""
        tops = lay[12]

        if tops is None:
            return row * lay[7]

        return tops[min(row, len(tops) - 1)]

    def _ruby_rows(self, p, lay, ox: float, top: float, frags=(), pos=None,
                   fill=None) -> None:
        """The readings over each row. On the line being sung each follows
        the word under it -- its lift, and the wipe across it, measured where
        the wipe is on that word so a reading lights as its characters do."""
        ruby, rufont, rufm = lay[9], lay[10], lay[11]

        if not ruby or rufont is None:
            return

        fm = lay[1]

        p.save()
        p.setFont(rufont)
        for r_i, marks in enumerate(ruby):
            if r_i >= len(lay[0]):
                break

            if not marks:
                continue

            by = self.v.ruby_base(self._baseline(lay, top, r_i), fm,
                                  rufm.height() * 0.92, rufm, ruby)

            for cx, read, s, e in marks:
                rw = rufm.horizontalAdvance(read)
                rx = ox + cx - rw / 2
                at = self.v.ruby_anchor(cx, read, rufm, ruby)
                under = next((fr for fr in frags if fr.row == r_i
                              and fr.x <= at <= fr.x + fr.w), None)
                lift = 0.0

                if under is not None:
                    lift = -self._look(under)[1] * self._em

                if fill is not None:
                    frac = self.progress(pos, s, e)

                    if under is not None:
                        edge = ox + under.x + under.w * self.progress(
                            pos, under.s, under.e)
                        frac = max(0.0, min(1.0, (edge - rx) / max(1e-6, rw)))

                    p.setPen(fill(rx, rw, -20 + 120 * frac))

                fl = (self._flight(under.s, under.e, pos, fm)
                      if under is not None and pos is not None else None)

                if fl is not None and (fl[1] <= 0.01 or abs(fl[2]) < 0.002):
                    continue

                if fl is not None:
                    p.save()

                    bl = self._baseline(lay, top, r_i)

                    self._flown(p, fl, ox + under.x + under.w / 2,
                                bl - fm.ascent() + fm.height() / 2)

                self.grad_text(p, QPointF(rx, by - lift), read)
                if fl is not None:
                    p.restore()

        p.restore()

    # ---------------------------------------------------------- the knobs
    def knob(self, name: str, default):
        return RM.value(self.v, name, default)

    # ------------------------------------------------- the stack's trolls
    # No gravity and Clouds are the stack's own painters run on Spicy's
    # layout: a lay's rows are the stack's (x, w, text, start, end) rows, so
    # all they need is Spicy's faces (`fonts`).
    cloud_pixmap = Flow.cloud_pixmap
    cloud_of = Flow.cloud_of
    _paint_cloud = Flow._paint_cloud
    _paint_loose = Flow._paint_loose

    def _trolled(self) -> bool:
        return self.knob("clouds", 0.0) > 0 or self.knob("zero_g", 0.0) > 0

    def _troll_line(self, p, i, ln, lay, x0, width, top, pos, st, dist,
                    H) -> None:
        """Line `i` under No gravity or Clouds, in Spicy's own faces; sung and
        past words in the sung colour, as Spicy shows them."""
        rows, fm = lay[0], lay[1]

        if not rows or lay[5] is None:
            return

        clouds = self.knob("clouds", 0.0) > 0

        if clouds and dist > 3:
            return

        if not clouds and (top > 2 * H or top + lay[2] < -H):
            return

        act = 1.0 if st in ("A", "S") else 0.0
        alpha = 1.0 if st == "A" else (self.NOT_SUNG_OP if st == "N"
                                       else self.SUNG_OP)
        ox = x0 + lay[8]
        fonts = (lay[5], lay[6])

        p.save()
        if clouds:
            self._paint_cloud(p, i, ln, rows, fm, ox, top, pos, act, alpha,
                              dist, x0, width, lay[3], lay[4], (), None,
                              fonts=fonts)
        else:
            self._paint_loose(p, i, ln, rows, fm, ox, top, pos, act, alpha,
                              lay[3], lay[4], (), None, fonts=fonts)

        p.restore()

    def _spin_of(self, fr, pos: float) -> float:
        """Word spin: degrees the piece being sung has turned, else 0."""
        k = self.knob("spin", 0.0)

        if k <= 0 or fr.s is None or fr.e is None or not fr.s <= pos < fr.e:
            return 0.0

        return 360.0 * k * (pos - fr.s) / max(1e-6, fr.e - fr.s)

    def _gate(self, fr) -> float:
        """Pop only past: a syllable shorter than the bar does not swell."""
        bar = self.knob("pop_min", 0.0)

        if bar <= 0 or fr.s is None or fr.e is None:
            return 1.0

        return max(0.0, min(1.0, (fr.e - fr.s - bar) / 0.2))

    def _pop(self, sc: float, fr) -> float:
        """Word pop scales how far a size strays from 100%, idle 95% too."""
        return 1.0 + (sc - 1.0) * self.knob("pop", 1.0) * self._gate(fr)

    def _look(self, fr):
        """(scale, lift in ems) as drawn: the springs, through the knobs."""
        sc, yo = self._now_of(fr)

        return self._pop(sc, fr), yo * self.knob("rise", 1.0)

    def _sung(self, ln) -> QColor:
        """The sung colour: Spicy's white, or the album or duet tint."""
        sung = getattr(self.v, "sung_colour", None)

        if sung is None:
            return QColor(255, 255, 255)

        c = sung(ln)

        if TEXT is not None and c == TEXT:
            return QColor(255, 255, 255)

        return QColor(c)

    @staticmethod
    def _now_of(fr: _Frag, letter: bool = False):
        """(scale, lift in ems) an element was last left at."""
        if fr.sc is None:
            return 0.95, (0.02 if fr.letters or letter else 0.01)

        return fr.sc.p, fr.y.p

    def _put(self, p, at: QPointF, txt: str, fm, scale: float, lift: float,
             ox: float, cy: float, fill=None) -> None:
        """Text under a CSS `scale` about (ox, cy) after a translateY; a `fill`
        is laid into a solid mask so overlapping glyphs show no seams."""
        if fill is None:
            self.lifted_word(p, at, txt, lift, fm, scale, ox, cy)
            return

        dpr = self.v.devicePixelRatioF() or 1.0
        m = max(3.0, fm.height() * 0.22)
        x0 = math.floor((at.x() - m) * dpr) / dpr
        y0 = math.floor((at.y() - fm.ascent() - m) * dpr) / dpr
        pw = int(math.ceil((adv(fm, txt) + m * 2) * dpr)) + 2
        ph = int(math.ceil((fm.height() + m * 2) * dpr)) + 2

        if pw <= 0 or ph <= 0:
            return

        pm = QPixmap(pw, ph)

        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        pp = QPainter(pm)

        pp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pp.translate(-x0, -y0)
        pp.setFont(p.font())
        pp.setPen(QColor(255, 255, 255))
        pp.drawText(at, txt)
        pp.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        pp.fillRect(QRectF(x0, y0, pw / dpr, ph / dpr), fill)
        pp.end()
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(ox, cy)
        p.scale(scale, scale)
        p.translate(-ox, -cy)
        blit(p, QPointF(x0, y0 - lift), pm)
        p.restore()

    def _halo(self, txt: str, font, step: int):
        """The glyphs as a text-shadow of radius step/2, cached."""
        dpr = self.v.devicePixelRatioF() or 1.0
        key = (txt, font_key(font), step, dpr)
        hit = self._halos.get(key)

        if hit is not None:
            self._halos.move_to_end(key)
            return hit

        fm = QFontMetricsF(font)
        pad = int(step * 0.5 * 2.2) + 2
        img = QImage(int((fm.horizontalAdvance(txt) + pad * 2) * dpr) + 1,
                     int((fm.height() + pad * 2) * dpr) + 1,
                     QImage.Format.Format_ARGB32_Premultiplied)

        img.setDevicePixelRatio(dpr)
        img.fill(0)

        p = QPainter(img)

        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setFont(font)
        p.setPen(QColor(255, 255, 255))
        p.drawText(QPointF(pad, pad + fm.ascent()), txt)
        p.end()

        pm = QPixmap.fromImage(_gauss(img, step * 0.5 * dpr))

        pm.setDevicePixelRatio(dpr)

        self._halos[key] = (pm, pad)

        self._halo_bytes += pm.width() * pm.height() * 4
        while len(self._halos) > 1 and (len(self._halos) > 600
                                        or self._halo_bytes > self.HALO_BUDGET):
            _k, (old, _pad) = self._halos.popitem(last=False)

            self._halo_bytes -= old.width() * old.height() * 4

        return pm, pad

    def _glow(self, p, txt: str, font, fm, at: QPointF, radius: float,
              alpha: float, scale: float, lift: float, ox: float,
              cy: float, lit=None, ln=None) -> None:
        """A text-shadow (0 0 radius, white at alpha), blended between the two
        nearest half-pixel radii; `lit` (lit x, dark x) keeps it to the sung part.
        `ln`: the line, for the Glow colour setting (white stays Spicy's own)."""
        alpha = min(1.0, alpha) * self.knob("glow_scale", 1.0)

        if alpha <= 0.004:
            return

        pos = max(0.0, radius * 2.0)
        lo = int(pos)
        w = pos - lo

        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.translate(ox, cy)
        p.scale(scale, scale)
        p.translate(-ox, -cy)

        was = p.opacity()

        for step, share in ((lo, 1.0 - w), (lo + 1, w)):
            if share <= 0.01:
                continue

            pm, pad = self._halo(txt, font, step)

            if ln is not None:
                pm = self._glow_in(pm, ln)      # kept against the halo (_tinted)

            if lit is not None:
                pm = self._lit_part(pm, at.x() - pad, *lit)

            left = alpha

            while left > 0.004:
                p.setOpacity(was * min(1.0, left) * share)
                blit(p, QPointF(at.x() - pad, at.y() - fm.ascent() - pad - lift), pm)
                left -= 1.0

        p.setOpacity(was)
        p.restore()

    @staticmethod
    def _lit_part(pm: QPixmap, x0: float, xa: float, xb: float) -> QPixmap:
        """`pm` (its left edge at x0) faded out from xa to xb, as the fill is."""
        out = QPixmap(pm)

        out.detach()

        g = QLinearGradient(xa - x0, 0.0, xb - x0, 0.0)

        g.setColorAt(0.0, QColor(0, 0, 0, 255))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))

        q = QPainter(out)

        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        q.fillRect(QRectF(QPointF(0, 0), out.deviceIndependentSize()), QBrush(g))
        q.end()
        return out

    def _fill(self, x: float, w: float, gp: float, a1: float, a2: float,
              rtl: bool, sung: QColor | None = None):
        """The syllable's own gradient, from `gp`% to `gp`+20% of its width.

        Fill softness scales the 20%: 0 is a hard edge.
        """
        soft = 20.0 * self.knob("edge", 1.0)

        if rtl:
            xa, xb = x + w - w * gp / 100, x + w - w * (gp + soft) / 100
        else:
            xa, xb = x + w * gp / 100, x + w * (gp + soft) / 100

        if abs(xb - xa) < 0.5:
            xb = xa + (0.5 if xb >= xa else -0.5)

        g = QLinearGradient(xa, 0.0, xb, 0.0)
        c = QColor(sung) if sung is not None else QColor(255, 255, 255)

        c.setAlpha(int(255 * a1))
        g.setColorAt(0.0, c)
        g.setColorAt(1.0, QColor(255, 255, 255, int(255 * a2)))
        return QPen(QBrush(g), 0)

    def _lit_span(self, fr: _Frag, bx: float, pos: float, rtl: bool):
        """(lit x, dark x) of the fill's soft edge across `fr` now, or None
        when all of it is lit. A letter group's is its letter being sung's."""
        soft = 20.0 * self.knob("edge", 1.0)
        x, w, gp = bx, fr.w, None

        if fr.letters:
            s, e = fr.s, fr.e - self.LETTER_TRIM
            n = len(fr.letters)
            step = (e - s) / n

            for k, lt in enumerate(fr.letters):
                ls, le = s + k * step, s + (k + 1) * step

                if self.state(pos, ls, le) == "A":
                    x, w = bx + lt[1], lt[2]
                    gp = -20 + 120 * math.sin(self.progress(pos, ls, le)
                                              * math.pi / 2)

                    break

            if gp is None and pos < s:
                gp, x, w = -20.0, bx + fr.letters[0][1], fr.letters[0][2]
        elif self.state(pos, fr.s, fr.e) == "A":
            gp = -20 + 120 * self.progress(pos, fr.s, fr.e)
        elif pos < (fr.s if fr.s is not None else pos + 1):
            gp = -20.0

        if gp is None:
            return None

        if rtl:
            return x + w - w * gp / 100, x + w - w * (gp + soft) / 100

        return x + w * gp / 100, x + w * (gp + soft) / 100

    def _flight(self, s, e, pos: float, fm):
        """Float away's (lift, opacity left, scale) for one timed piece, or
        None: off, or not reached."""
        if self.knob("float_up", 0.0) <= 0 or s is None:
            return None

        return self.float_of(s, pos, e, fm.height())

    @staticmethod
    def _flown(p, fl, cx: float, cy: float) -> None:
        """Put a piece's flight on the painter: lifted, scaled (through zero
        to upside down) about its middle, faded."""
        lift, left, big = fl

        p.translate(cx, cy - lift)
        p.scale(big, big)
        p.translate(-cx, -cy)
        p.setOpacity(p.opacity() * left)

    def _active_line(self, p, i, ln, lay, frags, x0, top, pos, opac) -> None:
        fm = lay[1]
        ox = x0 + lay[8]
        font = lay[5]
        a1, a2 = self.BG_ALPHA if ln["background"] else self.ALPHA
        em = self._em
        rtl = any(_rtl(fr.core) for fr in frags)
        sung = self._sung(ln)
        every = self.knob("word_glow", 0.0)
        long_glow = self.knob("pop_glow", 0.0)
        inks = self.inks()

        p.save()
        p.setOpacity(opac)
        p.setFont(font)
        for fr in frags:
            base = self._baseline(lay, top, fr.row)
            bx = ox + fr.x
            cy = base - fm.ascent() + fm.height() / 2
            fl = self._flight(fr.s, fr.e, pos, fm)

            if fl is not None:
                if fl[1] <= 0.01 or abs(fl[2]) < 0.002:
                    continue

                p.save()
                self._flown(p, fl, bx + fr.w / 2, cy)

            turn = self._spin_of(fr, pos)

            if turn:
                p.save()
                p.translate(bx + fr.w / 2, cy)
                p.rotate(turn)
                p.translate(-(bx + fr.w / 2), -cy)

            scale, yoff = self._look(fr)
            lift = -yoff * em
            orx = bx + fr.w * fr.origin

            if inks is not None:
                self._ink(inks, p, ln, fr, bx, base, fm, opac * a1, 1.0 if fl is None else fl[1])

            held = self.swell_of(fr.s, fr.e, pos, 1.0) if long_glow > 0 else 0.0

            if (every > 0 and fr.s is not None and pos >= fr.s) or held > 0.004:
                lit = self._lit_span(fr, bx, pos, rtl)

                if every > 0 and fr.s is not None and pos >= fr.s:
                    self._glow(p, fr.core, font, fm, QPointF(bx, base), 6.0,
                               0.25 * every, scale, lift, orx, cy, lit, ln)

                if held > 0.004:
                    self._glow(p, fr.core, font, fm, QPointF(bx, base), 6.0,
                               0.35 * long_glow * held ** 0.7, scale, lift,
                               orx, cy, lit, ln)

            if fr.letters:
                self._active_letters(p, fr, font, fm, bx, base, scale, lift,
                                     orx, cy, pos, em, a1, a2, sung, ln)
            else:
                st = self.state(pos, fr.s, fr.e)
                gp = (-20 + 120 * self.progress(pos, fr.s, fr.e) if st == "A"
                      else (-20.0 if st == "N" else 100.0))
                g = fr.g.p if fr.g is not None else 0.0
                at = QPointF(bx, base)

                self._put(p, at, fr.core, fm, scale, lift, orx, cy,
                          self._fill(bx, fr.w, gp, a1, a2, rtl, sung).brush())
                self._glow(p, fr.core, font, fm, at, 4 + 2 * g, g * 0.35,
                           scale, lift, orx, cy, ln=ln)

            if turn:
                p.restore()

            if fl is not None:
                p.restore()

        fill = lambda x, w, gp, d=rtl: self._fill(x, w, gp, a1, a2, d, sung)

        self._ruby_rows(p, lay, ox, top, frags, pos, fill)
        self._roman_rows(p, ln, lay, ox, top, pos, fill)
        p.restore()

    def _ink(self, inks: list, p, ln, fr, bx: float, base: float, fm, light: float,
             left: float = 1.0) -> None:
        """Where the painter has the piece `fr`, at the size and height its springs have it."""
        scale, yoff = self._look(fr)
        cy = base - fm.ascent() + fm.height() / 2
        lift, ends = -yoff * self._em, None

        if fr.letters:
            ends = []

            for (_ch, lx, lw, sc, yo, _gl), side in ((fr.letters[0], -0.5), (fr.letters[-1], 0.5)):
                size, up = self._letter_look(fr, sc, yo)

                ends.append((bx + lx + lw / 2 + side * lw * size, lift - up * self._em, size, cy))

        WI.add(inks, p, ln, fr.place, fr.s, base, fm, bx, bx + fr.w, light, left, lift, scale,
               bx + fr.w * fr.origin, cy, ends=ends)

    def _letter_look(self, fr, sc, yo) -> tuple:
        """(scale, lift in ems) of one letter of `fr`, as _look is for the whole piece."""
        return (self._pop(sc.p if sc is not None else self.L_SCALE.at(0), fr),
                ((yo.p * 2) if yo is not None else 0.02) * self.knob("rise", 1.0))

    def _active_letters(self, p, fr, font, fm, bx, base, gscale, glift, gox,
                        gcy, pos, em, a1, a2, sung=None, ln=None) -> None:
        """A letter group: the group's transform, then each letter's own."""
        s, e = fr.s, fr.e - self.LETTER_TRIM
        n = len(fr.letters)
        step = (e - s) / n
        act = -1

        for k in range(n):
            if self.state(pos, s + k * step, s + (k + 1) * step) == "A":
                act = k

                break

        p.save()
        p.translate(gox, gcy)
        p.scale(gscale, gscale)
        p.translate(-gox, -gcy - glift)
        for k, (ch, lx, lw, sc, yo, gl) in enumerate(fr.letters):
            ls, le = s + k * step, s + (k + 1) * step
            lst = self.state(pos, ls, le)

            if lst == "N":
                gp = -20.0
            elif lst == "S":
                gp = 100.0
            else:
                gp = (-20 + 120 * math.sin(self.progress(pos, ls, le) * math.pi / 2)
                      if k == act else -20.0)

            lsc, lyo = self._letter_look(fr, sc, yo)
            lg = gl.p if gl is not None else 0.0
            x = bx + lx
            at = QPointF(x, base)
            cx = x + lw / 2
            lift = -lyo * em

            self._put(p, at, ch, fm, lsc, lift, cx, gcy,
                      self._fill(x, lw, gp, a1, a2, False, sung).brush())
            self._glow(p, ch, font, fm, at, 4 + 12 * lg,
                       lg * self.LETTER_GLOW_OP, lsc, lift, cx, gcy, ln=ln)

        p.restore()

    def _shadow_line(self, p, i, ln, lay, frags, x0, width, top, st, blur,
                     opac) -> None:
        """A line not being sung: only its text-shadow shows, blurred."""
        v = self.v
        a1, a2 = self.BG_ALPHA if ln["background"] else self.ALPHA
        alpha = a2 if st == "N" else a1
        pen = self._sung(ln) if st == "S" else QColor(255, 255, 255)

        pen.setAlpha(255)
        opac *= alpha

        inks = self.inks()

        if inks is not None:
            for fr in frags:
                self._ink(inks, p, ln, fr, x0 + lay[8] + fr.x, self._baseline(lay, top, fr.row),
                          lay[1], opac)

        lvl = round(blur * 4) / 4
        settled = all(fr.rest or fr.sc is None
                      or (fr.sc.asleep() and fr.y.asleep()) for fr in frags)

        if lvl < 0.3:
            lvl = 0.0

        sig = None

        if settled:
            sig = (i, pen.rgb(), int(width), int(self._em), v.align,
                   v.roman, self.face(),
                   v.devicePixelRatioF(), id(lay[0]),
                   self.knob("pop", 1.0), self.knob("rise", 1.0),
                   self.knob("pop_min", 0.0),
                   tuple((round(sc, 3), round(yo, 4))
                         for sc, yo in map(self._now_of, frags)))
            have = self._pix.get(sig) or {}

            if have:
                self._pix[sig] = self._pix.pop(sig)

            hit = have.get(lvl)

            if hit is None and self._builds <= 0 and have:
                hit = have[min(have, key=lambda k: abs(k - lvl))]

            if hit is not None:
                pm, pad = hit

                p.save()
                p.setOpacity(opac)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                blit(p, QPointF(x0 - pad, top - pad), pm)
                p.restore()
                return

        self._builds -= 1

        pad = 10 + int(lvl * 3)
        dpr = v.devicePixelRatioF() or 1.0
        pm = QPixmap(int((width + pad * 2) * dpr), int((lay[2] + pad * 2) * dpr))

        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        pp = QPainter(pm)

        pp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        pp.translate(pad - x0, pad - top)
        self._shadow_ink(pp, ln, lay, frags, x0, top, pen)
        pp.end()

        pm = QPixmap.fromImage(_gauss(pm.toImage(), lvl * dpr))

        pm.setDevicePixelRatio(dpr)
        if sig is not None:
            self._keep_pix(sig, lvl, pm, pad)

        p.save()
        p.setOpacity(opac)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        blit(p, QPointF(x0 - pad, top - pad), pm)
        p.restore()

    PIX_BUDGET = 96 << 20       # bytes of drawn lines (_keep_pix)
    HALO_BUDGET = 48 << 20      # and of halos (_halo)

    def rest(self) -> None:
        super().rest()
        self._pix.clear()

        self._pix_bytes = 0

        self._halos.clear()

        self._halo_bytes = 0

    def _keep_pix(self, sig, lvl, pm: QPixmap, pad: int) -> None:
        """Keep a drawn line within a count and a byte budget, dropping the
        least recently drawn."""
        room = self._pix

        if sig not in room and len(room) > 60:
            self._drop_pix(next(iter(room)))

        row = room.setdefault(sig, {})
        old = row.get(lvl)

        if old is not None:
            self._pix_bytes -= old[0].width() * old[0].height() * 4

        row[lvl] = (pm, pad)

        self._pix_bytes += pm.width() * pm.height() * 4
        if self._pix_bytes > self.PIX_BUDGET:
            for k in [k for k in room if k != sig]:
                if self._pix_bytes <= self.PIX_BUDGET:
                    break

                self._drop_pix(k)

    def _drop_pix(self, sig) -> None:
        for pm, _pad in (self._pix.pop(sig, None) or {}).values():
            self._pix_bytes -= pm.width() * pm.height() * 4

    def _shadow_ink(self, p, ln, lay, frags, x0, top, pen) -> None:
        fm = lay[1]
        ox = x0 + lay[8]
        em = self._em

        p.setFont(lay[5])
        p.setPen(pen)
        for fr in frags:
            base = self._baseline(lay, top, fr.row)
            bx = ox + fr.x
            cy = base - fm.ascent() + fm.height() / 2
            scale, yoff = self._look(fr)
            orx = bx + fr.w * fr.origin

            if not fr.letters:
                self._put(p, QPointF(bx, base), fr.core, fm, scale, -yoff * em,
                          orx, cy)
                continue

            p.save()
            p.translate(orx, cy)
            p.scale(scale, scale)
            p.translate(-orx, -cy + yoff * em)
            for ch, lx, lw, sc, yo, _gl in fr.letters:
                lsc, lyo = self._letter_look(fr, sc, yo)
                x = bx + lx

                self._put(p, QPointF(x, base), ch, fm, lsc, -lyo * em,
                          x + lw / 2, cy)

            p.restore()

        self._ruby_rows(p, lay, ox, top, frags)
        self._roman_rows(p, ln, lay, ox, top)

    def _hover_bg(self, p, i, hov, x0, width, top, h, now) -> None:
        """The line:hover::before highlight: a rounded wash that grows in."""
        tw = self.hover.get(i)

        if tw is None:
            if not hov:
                return

            tw = self.hover[i] = (_Tween(0.0), _Tween(0.9))

        op, sc = tw

        op.to(1.0 if hov else 0.0, 0.25, self.CSS_EASE, now)
        sc.to(1.05 if hov else 0.9, 0.4, self.HOVER_GROW, now)

        a = op.value(now)

        if a <= 0.004:
            if not hov and not op.moving(now):
                self.hover.pop(i, None)

            return

        cq = self._cq
        s = sc.value(now)
        box = QRectF(x0 - cq * 0.5, top + h / 2 - (h + cq * 1.7) / 2,
                     width + cq * 0.5, h + cq * 1.7)
        c = box.center()

        p.save()
        p.translate(c)
        p.scale(s, s)
        p.translate(-c)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int(255 * 0.1 * a)))
        p.drawRoundedRect(box, 16, 16)
        p.restore()

    def _dot_state(self, i, ln, st, pos, now):
        """(line opacity, group scale) of a musical line this frame."""
        tw = self.dotline.get(i)

        if tw is None:
            tw = self.dotline[i] = (_Tween(0.0), _Tween(0.0))

        op, grp = tw
        on = st == "A"
        early = on and pos > ln["end"] - self.PRE_HIDDEN

        op.to(1.0 if on else 0.0, 0.14, self.CSS_EASE, now)
        if on and not early:
            grp.to(1.0, 0.3, self.CSS_EASE, now)
        else:
            grp.to(0.0, 0.4, self.DOT_HIDE, now)

        return op.value(now), grp.value(now)

    def _dot_line(self, p, i, ln, frags, x0, width, top, a, gs) -> None:
        """A musical line: shown only while active, springing shut early."""
        if a <= 0.004 or abs(gs) <= 0.004:
            return

        beat = getattr(self.v, "beat_energy", None)
        e = beat() if beat is not None else 0.0

        if e > 0.004:
            gs *= 1.0 + 0.34 * e

        em = self._em
        font, fm = self.face_pair(em * 1.3)
        dot_w = adv(fm, "•")
        gap = max(0.08, min(self._cq * 1.7, 2.88))
        gw = dot_w * 3 + gap * 2
        align = self.v.line_align(ln)
        gx = (x0 if align == "left" else
              x0 + width - gw if align == "right" else x0 + (width - gw) / 2)
        cy = top + em * 1.1818 / 2
        base = cy - (fm.ascent() + fm.descent()) / 2 + fm.ascent()

        p.save()
        p.setOpacity(a)
        p.setFont(font)

        gc = QPointF(gx + gw / 2, cy)

        p.translate(gc)
        p.scale(gs, gs)
        p.translate(-gc)
        for k, fr in enumerate(frags):
            x = gx + k * (dot_w + gap)

            if fr.sc is None:
                sc, yo, g, o = self.D_SCALE.at(0), 0.0, 0.0, self.D_OP.at(0)
            else:
                sc, yo, g, o = fr.sc.p, fr.y.p, fr.g.p, fr.op.p

            at = QPointF(x, base)
            lift = -yo * em
            cx = x + dot_w / 2

            p.setOpacity(a * max(0.0, min(1.0, o)))
            p.setPen(QColor(255, 255, 255, int(255 * 0.85)))
            self._put(p, at, "•", fm, sc, lift, cx, cy)
            self._glow(p, "•", font, fm, at, 4 + 6 * g, g * 0.9, sc,
                       lift, cx, cy)

        p.restore()
