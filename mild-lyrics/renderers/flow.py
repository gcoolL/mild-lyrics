"""Flow, the default stack of lines, and Snap, the same without the glide."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QPaintEngine, QPainter, QPixmap, QRadialGradient,
    QRegion, QTransform,
)

from drawing import reduce_motion as RM
from . import common, word_ink as WI
from .base import INK_SOFT, Renderer
from .common import (
    _blur, _NUDGE_T, _pad_of, _SHIFTS, _smooth, _SMOOTH, _TX_SCALE, adv, blit, MAX_BLUR, mono,
    NUDGE, row_ink, row_rtl, STAYING, sung_grad, TEXT, WARM_EDGE,
)


def _free_blocks(v, ln, rows, fm, y: float, rrows, rfm, ruby, rufm, fonts) -> list:
    """What Clouds and No gravity draw of a line, with no readings: (rows, metrics, first
    baseline, row height, font, whether it is the romanisation)."""
    ruh = v.ruby_h(rufm)
    rowh = fm.height() * 1.06 + ruh
    lead = v.ruby_lead(ruh, ruby)
    first = y + lead + fm.ascent()
    font = fonts[0] if fonts else v.lyric_font(ln["background"])
    blocks = [(rows, fm, first, rowh, font, False)]

    if rrows and rfm is not None:
        rruh, rruby, _rrufm = v.roman_band(rrows)
        rfirst = (first + len(rows) * rowh + fm.height() * 0.10 - fm.ascent() - lead
                  + rfm.ascent() + v.ruby_lead(rruh, rruby))
        rfont = fonts[1] if fonts and fonts[1] is not None else v.roman_font(ln)

        blocks.append((rrows, rfm, rfirst, rfm.height() * 1.04 + rruh, rfont, True))

    return blocks


def _free_word(r, p, row, txt: str, x: float, y: float, w: float, s, e, pos: float,
               alpha: float, h: float, sung, clear, lit: int) -> None:
    """A word cut loose, its baseline at (x, y): at rest at `alpha`, then its sung part at
    `lit` (0-255). `r` is the renderer, not always a Flow (Spicy borrows these painters)."""
    at = QPointF(x, y)

    p.setPen(QColor(TEXT.red(), TEXT.green(), TEXT.blue(),
                    max(0, min(255, int(alpha * 255)))))
    r.grad_text(p, at, txt)

    if lit <= 0 or s is None or e is None or pos <= s:
        return

    ink = QColor(sung.red(), sung.green(), sung.blue(), lit)

    if pos >= e or r.snap:
        p.setPen(ink)
    else:
        frac = (pos - s) / max(1e-6, e - s)
        rtl = row_rtl(row)
        edge = x + w * ((1.0 - frac) if rtl else frac)

        p.setPen(sung_grad(edge, max(0.75, r.v.edge * h * 0.22), ink, clear, rtl))

    r.grad_text(p, at, txt)


class Flow(Renderer):
    """The scrolling stack: the window's own look, and the default.

    Lines are all one size. Distance from the line being sung is carried by
    opacity and by a blur that is baked into a cached pixmap per line, so the
    only text drawn live is the line actually being sung.
    """

    name = "flow"

    def __init__(self, view) -> None:
        super().__init__(view)

        self._rk = self._rects = None
        self._rtop = self._rx0 = None
        self._warm_at: int | None = None
        self._warm_done = False

    HALO = True             # a halo behind the syllable being sung (sung_halo)
    HALO_SCALE = 1.0        # emph_glow: its strength
    HALO_SIZE = 1.0         # and its size

    ALL_GLOW_SPREAD = 2     # all_glow: blur levels past the line's own
    ALL_GLOW_LEVEL = 0.8    # its opacity at the edge of the fill
    ALL_GLOW_PAST = 0.4     # share of that left behind the voice
    ALL_GLOW_TRAIL = 1.6    # how far behind it that takes, in line heights
    TRAIL_STEPS = 7         # and in how many steps

    def emph_plan(self, rows, pos: float, fm: QFontMetricsF,
                  bg: bool = False, font: QFont | None = None,
                  fade: float = 1.0) -> dict:
        """Which words of this line are held and how they move: empty for the
        stack (see Amll.emph_plan)."""
        return {}

    def left_hold(self, idx: int, ln: dict, rows, fm: QFontMetricsF,
                  pos: float, live) -> tuple:
        """(hold, sink) for a line the voice has left -- (0, 0) here, where
        nothing outlasts its line. See Amll.left_hold."""
        return 0.0, 0.0

    def sweep_of(self, row, ox: float, pos: float, fm: QFontMetricsF):
        """What the row needs to know about the fill before it draws a word.

        Nothing, for the stack: each word is filled from its own clock and
        knows everything it needs. See Amll.sweep_of for the other answer.
        """
        return None

    def fill_shows(self, sweep, px: float, w: float, frac: float,
                   fm: QFontMetricsF) -> bool:
        """Whether this fragment has any sung ink to draw at all."""
        return frac > 0

    def fill_pen(self, sweep, sung: QColor, clear: QColor, px: float,
                 w: float, frac: float, fm: QFontMetricsF, rtl: bool = False):
        """The pen the sung half of this fragment is drawn with.

        A word part way through is drawn with a gradient that goes from the
        sung colour to nothing across the point the voice has reached, so the
        boundary is a soft edge rather than a cut between two letters.
        """
        if frac >= 1.0 or self.snap:
            return sung

        edge = px + w * ((1.0 - frac) if rtl else frac)
        soft = max(0.75, self.v.edge * fm.height() * 0.22)

        return sung_grad(edge, soft, sung, clear, rtl)

    _gap_base = _gap_opens = _gap_plan = None       # plan's last, and what it was made of

    def plan(self, width: float):
        """The column, with each gap line at the room Hide idle gaps leaves
        it. The layout under it is cached; this pass is not, but it hands
        back the same plan while nothing is opening or shutting, so the
        rectangles built on it stay kept."""
        base = self.layout_plan(width)
        v = self.v

        if not getattr(v, "hide_gaps", False):
            return base

        pos = v.position() - v.track_offset()
        opens = tuple((i, v.gap_open(i, pos)) for i, ln in enumerate(v.lines)
                      if ln.get("dots"))

        # The base itself, held, and not its id(): a resize throws the base
        # away and the one laid out at the new size can be born at the same
        # address, which handed back the old size's rows and metrics -- words
        # spaced for the smaller font, drawn in the bigger one, on top of each
        # other.
        if self._gap_base is base and self._gap_opens == opens:
            return self._gap_plan

        rows, total = base
        room = dict(opens)
        out, off = [], 0.0

        for i, (o, h, *rest) in enumerate(rows):
            step = (rows[i + 1][0] if i + 1 < len(rows) else total) - o
            k = room.get(i, 1.0)

            out.append((off, h * k, *rest))
            off += step * k

        self._gap_base, self._gap_opens = base, opens
        self._gap_plan = (out, off)

        return self._gap_plan

    def layout_plan(self, width: float):
        """Every line's place down the column, worked out once per document and
        kept in the window's layout cache; offsets relative to the column
        top and x0."""
        v = self.v
        key = ("flowplan", int(width), int(v.lyric_px()), v.align, v.roman,
               v.furigana, v.periodic, v.line_spacing)
        hit = v.layout_cache.get(key)

        if hit is not None:
            return hit

        out: list[tuple] = []
        off = 0.0
        n = len(v.lines)

        for i, ln in enumerate(v.lines):
            rows, fm, h, rrows, rfm, ruby, rufm = v.layout_line(i, width)
            ox = v.line_ox(ln, fm, 0.0)
            grab = fm.height() * 0.45

            if ln.get("credits"):
                lo = hi = ox
            elif ln.get("dots"):
                span = fm.height() * 0.19 * 3.4 * 2
                lo, hi = ox - grab, ox + span + grab
            else:
                ink = [row_ink(r) for r in rows if r]
                lo = ox + min(a for a, _ in ink) - grab if ink else ox
                hi = ox + max(b for _, b in ink) + grab if ink else ox

            nxt_bg = i + 1 < n and v.lines[i + 1]["background"]
            gap = fm.height() * (0.16 if (ln["background"] or nxt_bg) else 0.42)

            out.append((off, h, lo, hi, rows, fm, rrows, rfm, ruby, rufm))
            off += h + gap * v.line_spacing

        plan = (out, off)
        v.layout_cache[key] = plan

        return plan

    def rects(self, plan, top: float, x0: float):
        """line_rects in content space, rebuilt only when the anchor or x0
        move."""
        if (self._rk is not plan or self._rtop != top or self._rx0 != x0):
            self._rk, self._rtop, self._rx0 = plan, top, x0
            self._rects = [(i, top + off, h, x0 + lo, x0 + hi)
                           for i, (off, h, lo, hi, *_r) in enumerate(plan)]

        return self._rects

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v
        pos = v.position() - v.track_offset()
        live = v.sounding(pos) if v.synced else []
        top = v.anchor()
        plan, total = self.plan(width)
        v.line_rects = self.rects(plan, top, x0)
        v.content_h = total
        base = top - v.scroll
        m = H if (v.zero_g > 0 or v.clouds > 0) else 40
        clouds = v.clouds > 0
        lo_y, hi_y = -m - base, H + m - base
        pin_i = self.credits_index() if self.credits_pinned() else None
        new, fade = self.coming_in()
        deferred: list[tuple] = []

        for i, (off, h, _lo, _hi, rows, fm, rrows, rfm, ruby, rufm) in enumerate(plan):
            if i == pin_i:
                self._paint_line(p, i, v.lines[i], rows, fm, x0,
                                 self.pin_credits(base + off, h, fm, H), pos, live)
                continue

            if off >= hi_y or off + h <= lo_y:
                continue

            if clouds and live and self.away(i, live) > 3:
                continue

            ln = v.lines[i]
            args = (i, ln, rows, fm, x0, base + off, pos, live,
                    rrows, rfm, ruby, rufm)

            if i in new:
                self.faded(p, fade, lambda: self._paint_line(p, *args))
            elif clouds and (i in live or v.activation.get(i, 0.0) > 0.02):
                deferred.append(args)
            else:
                self._paint_line(p, *args)

        for args in deferred:
            self._paint_line(p, *args)

        self._warm_next(plan, live, width, H)

    WARM_REACH = 5

    def _warm_next(self, plan, live, width: float, H: int = 0) -> None:
        """On a frame with ration to spare, build the blur pictures the next
        line switch will want, only for lines that will land inside the
        window."""
        v = self.v

        if (v._pix_left <= 0 or not live or v.clouds > 0 or v.zero_g > 0
                or not v.lines):
            return

        here = v.focus_idx if v.focus_idx is not None and v.focus_idx >= 0 \
            else min(live)
        leads, at = self.adlib_leads(), self.places()
        nf = here + 1

        while nf in leads:
            nf += 1

        if nf >= len(plan):
            return

        if nf == self._warm_at:
            if self._warm_done:
                return
        else:
            self._warm_at, self._warm_done = nf, False

        had = v._pix_left
        scale = _blur(v) * (1.0 - v.browse)
        top, here_off = v.anchor(), plan[nf][0]

        for i in range(max(0, nf - self.WARM_REACH),
                       min(len(plan), nf + self.WARM_REACH + 1)):
            if v._pix_left <= 0:
                return

            ln = v.lines[i]

            if ln.get("credits") or ln.get("dots"):
                continue

            if H:
                y = top + plan[i][0] - here_off

                if y >= H + WARM_EDGE or y + plan[i][1] <= -WARM_EDGE:
                    continue

            # The ad-libs on the way there are sung sharp too.
            dist = 0 if here < i <= nf else max(1, abs(at[i] - at[nf]))

            if v.focus and self.focus_trim(dist) is None:
                continue

            blur = 0.0 if dist == 0 else min(float(MAX_BLUR), 1.4 * dist ** 1.35)

            blur *= scale

            lo = int(blur)

            v.line_pixmap(i, width, lo)
            if v._pix_left > 0 and blur - lo > 0.01:
                v.line_pixmap(i, width, lo + 1)

            if v.word_glow > 0 and v._pix_left > 0:
                v.line_pixmap(i, width, min(MAX_BLUR, lo + self.ALL_GLOW_SPREAD),
                              v.glow_colour(ln))

        self._warm_done = v._pix_left > 0 or v._pix_left == had

    def spin_frag(self, rows, fm, ox: float, y: float, ruh: float, pos: float,
                  ruby=()):
        """The word being sung right now, and the box it occupies.

        Only one at a time: whichever fragment the clock is inside. Returns
        (row, x, box) so the base layer can be cut around it and the overlay can
        turn it about the same centre.
        """
        if self.v.spin <= 0:
            return None

        for r_i, row in enumerate(rows):
            for x, w, txt, s, e in row:
                if s is None or e is None or not (s <= pos < e) or not txt.strip():
                    continue

                lead = self.v.ruby_lead(ruh, ruby)
                ry = y + lead + fm.ascent() + r_i * (fm.height() * 1.06 + ruh)
                box = QRectF(ox + x - 2, ry - fm.ascent() - lead - 2,
                             w + 4, fm.height() + ruh + 4)

                return (r_i, x, box)

        return None

    DOT_STAGGER = 0.34

    def dot_flights(self, ln, pos: float):
        """Where each of an interlude's three dots has got to, or None: they
        leave one after another at the end of the break."""
        if self.v.float_up <= 0 or ln.get("end") is None:
            return None

        span = (self.FLIP_SHRINK + self.FLIP) / max(0.25, self.v.float_up)
        start = ln.get("start")
        out = []

        for k in range(3):
            at = ln["end"] - span * (1.0 + (2 - k) * self.DOT_STAGGER)

            out.append(self.float_of(at if start is None else max(start, at),
                                     pos))

        return out

    def float_lifts(self, rows, rrows, ln, pos: float) -> dict:
        """Every fragment already shrinking or on its way out, keyed
        (romaji?, row, index): one flight per syllable."""
        if self.v.float_up <= 0:
            return {}

        start = ln.get("start")
        out = {}

        for is_rom, rws in ((False, rows), (True, rrows or ())):
            for r_i, row in enumerate(rws):
                for f_i, (_x, _w, _txt, s, e) in enumerate(row):
                    flight = (self.float_of(s, pos, e) if s is not None
                              else self.float_of(start, pos))

                    if flight is not None:
                        out[(is_rom, r_i, f_i)] = flight

        return out

    @staticmethod
    def glow_of(core: str, fm: QFontMetricsF, held: float):
        """(blur radius, strength) of a word's halo: radius by drawn width in
        line-heights, a little brightness, both scaled by `held`."""
        span = adv(fm, core) / max(1.0, fm.height())
        lenf = min(1.0, max(0.0, (span - 0.35) / 3.4))
        radius = max(1, min(26, round(
            fm.height() * (0.055 + 0.13 * lenf) * (0.45 + 0.55 * held))))

        return radius, held * (0.62 + 0.38 * lenf)

    @staticmethod
    def frag_under(row, cx: float):
        """Which fragment of a row a reading is sitting over, or None.

        Furigana is placed by its centre rather than by an index, so the only
        way to ask what it belongs to is to ask what is underneath it.
        """
        for f_i, (x, w, _t, _s, _e) in enumerate(row):
            if x <= cx < x + w:
                return f_i

        return None

    def ruby_lift(self, row, lifted: dict, r_i: int, cx: float) -> float:
        """The lift of the fragment a reading is sitting over.

        A reading left on the baseline while the kanji climbs out from under
        it is the same detachment as a glow left behind in the hole.
        """
        f_i = self.frag_under(row, cx)

        return 0.0 if f_i is None else lifted.get((r_i, f_i), 0.0)

    def roman_reads(self, p, ln, row, rruby, rr_i: int, ox: float, gy: float,
                    rfm, rruh: float, rrufm, gone: dict, alpha: float,
                    fill=None) -> None:
        """The periodic readings of one romanisation row; with `fill`
        ((sweep, sung, clear, pos)) only their sung part, as the fill does."""
        marks = rruby[rr_i]

        p.setFont(self.v.roman_ruby_font(ln))

        by = self.on_grid(self.v.ruby_base(gy, rfm, rruh, rrufm, rruby))

        for cx, read, s, e in marks:
            at = self.v.ruby_anchor(cx, read, rrufm, rruby)
            flew, left, big = gone.get((True, rr_i, self.frag_under(row, at)),
                                       STAYING)
            fade = alpha if left is None else alpha * left

            if fade <= 0.01:
                continue

            rw = adv(rrufm, read)
            rx = ox + cx - rw / 2

            if fill is not None:
                sweep, sung, clear, pos = fill

                if s is None or e is None:
                    continue

                frac = 1.0 if pos >= e else (
                    0.0 if pos <= s else (pos - s) / max(1e-6, e - s))

                if not self.fill_shows(sweep, rx, rw, frac, rrufm):
                    continue

                p.setPen(self.fill_pen(sweep, sung, clear, rx, rw, frac, rrufm))

            p.setOpacity(fade)
            self.lifted_word(p, QPointF(rx, by), read, flew, rrufm, big,
                             ox + cx, by - rrufm.ascent() * 0.35 - flew)

        p.setOpacity(alpha)

    def word_lifts(self, rows, fm: QFontMetricsF, pos: float, act: float,
                   blur: float, bg: bool = False) -> dict:
        """How far each fragment has been lifted, keyed (row, index): one lift
        per syllable on rise_plan. See renderers.md, "the rise schedule"."""
        if RM.value(self.v, "rise") <= 0 or act <= 0.01 or blur >= 1.0:
            return {}

        unit = self.v.lyric_fm(False).height()
        full = unit * 0.055 * RM.value(self.v, "rise") * act * (1.0 - blur)
        rows_lifts = self.frag_lifts(rows, full, pos)

        return {(r_i, f_i): lift
                for r_i, d in enumerate(rows_lifts) for f_i, lift in d.items()}

    def sung_edge(self, row, pos: float) -> float | None:
        """How far along a row the voice has got, in line-local pixels: the end
        of the run of reached fragments from the row's start; None if not
        reached."""
        edge = None
        rtl = row_rtl(row)

        for x, w, _txt, s, e in row:
            if s is None or e is None or pos <= s:
                break

            if pos >= e:
                edge = x if rtl else x + w

                continue

            f = (pos - s) / max(1e-6, e - s)
            edge = x + w * ((1.0 - f) if rtl else f)

            break

        return edge

    GLOW_REACH = 20000.0    # past any glow picture's pad

    def glow_lifts(self, rows, ox: float, lifted: dict, emphs: dict,
                   font: QFont, fm: QFontMetricsF) -> list:
        """(row, x0, x1, dy, dx) stretches for all_glow, alike neighbours
        merged; spread gaps bridged by _glow_bridged."""
        out = []
        ends = {}

        for r_i, row in enumerate(rows):
            if row:
                ends[r_i] = (ox + min(f[0] for f in row),
                             ox + max(f[0] + f[1] for f in row))

            cur = None

            for f_i, frag in enumerate(row):
                lift = lifted.get((r_i, f_i), 0.0)
                x = ox + frag[0]
                em = emphs.get((r_i, f_i))
                units = (self.shaped_units(frag[2].strip(), font, fm)
                         if em is not None and em.parts else ())

                if units and len(units) == len(em.parts):
                    edges = [x + ux for _u, ux in units] + [x + frag[1]]
                    dxs = [c[1] - (edges[k] - x) for k, c in enumerate(em.parts)]
                    ups = [lift + c[2] for c in em.parts]
                    bits = (self._glow_bridged(edges, dxs, ups)
                            if any(u >= 0.25 or abs(d) >= 0.25
                                   for u, d in zip(ups, dxs)) else [])
                else:
                    up = (sum(c[2] for c in em.parts) / len(em.parts)
                          if em is not None and em.parts else 0.0)
                    bits = [(x, x + frag[1], lift + up, 0.0)]

                    if lift + up < 0.25:
                        bits = []

                if not bits:
                    if cur is not None:
                        out.append(cur)

                        cur = None

                    continue

                # Joined on the screen's own edges, then handed back in the
                # picture's: (row, x0, x1, dy, dx), drawn at x0 + dx.
                for s0, s1, dy, dx in bits:
                    if (cur is not None and abs(cur[3] - dy) < 0.25
                            and abs(cur[4] - dx) < 0.25):
                        cur = (r_i, cur[1], s1, cur[3], cur[4])
                    else:
                        if cur is not None:
                            out.append(cur)

                        cur = (r_i, s0, s1, dy, dx)

            if cur is not None:
                out.append(cur)

        # A stretch at a row's end reaches past it: ink overhangs the advance
        # (a j's tail), and its glow there was left in the plain pass, unlifted.
        for i, (r, s0, s1, dy, dx) in enumerate(out):
            lo, hi = ends.get(r, (s0, s1))
            out[i] = (r, s0 - self.GLOW_REACH if s0 <= lo + 0.5 else s0,
                      s1 + self.GLOW_REACH if s1 >= hi - 0.5 else s1, dy, dx)

        return [(r, s0 - dx, s1 - dx, dy, dx) for r, s0, s1, dy, dx in out]

    @staticmethod
    def _glow_bridged(edges: list, dxs: list, ups: list) -> list:
        """(s0, s1, dy, dx) screen spans for a held word's letters, tiling it:
        each letter's own columns, and every gap the spread opens filled with
        the light that sat between those two letters at rest."""
        n = len(dxs)
        lo = [edges[k] + dxs[k] for k in range(n)]
        hi = [edges[k + 1] + dxs[k] for k in range(n)]
        out = []

        for k in range(n):
            s0, s1 = lo[k], hi[k]

            if k and lo[k] < hi[k - 1]:            # squeezed: meet halfway
                s0 = (lo[k] + hi[k - 1]) * 0.5

            if k + 1 < n and lo[k + 1] < hi[k]:
                s1 = (lo[k + 1] + hi[k]) * 0.5

            out.append((s0, s1, ups[k], dxs[k]))
            if k + 1 < n and lo[k + 1] > hi[k]:
                gap = lo[k + 1] - hi[k]
                m = min(4, math.ceil(gap))
                w = gap / m

                for j in range(m):
                    a = hi[k] + j * w
                    t = (j + 0.5) / m

                    out.append((a, a + w, ups[k] + (ups[k + 1] - ups[k]) * t,
                                a - (edges[k + 1] - w * 0.5)))

        return out

    def all_glow(self, p, idx: int, ln: dict, rows, fm: QFontMetricsF,
                 ox: float, y: float, width: float, lo: int, act: float,
                 ruh: float, pos: float, rrows, gone: dict, spin,
                 lifts=()) -> None:
        """A halo behind every word already sung, in the line's colour at full
        brightness, added (Plus), from the line's own blurred pixmap."""
        v = self.v

        if v.word_glow <= 0 or act <= 0.01 or gone or spin is not None:
            return

        pitch = fm.height() * 1.06 + ruh
        soft = max(0.75, v.edge * fm.height() * 0.22)
        lit = [self.sung_edge(row, pos) for row in rows]
        last = max((i for i, e in enumerate(lit) if e is not None), default=None)

        if last is None:
            return

        level = min(MAX_BLUR, lo + self.ALL_GLOW_SPREAD)
        pm = v.line_pixmap(idx, width, level, v.glow_colour(ln))

        if pm is None:
            return

        pad = _pad_of(pm, width)
        at = QPointF(ox - pad, y - pad)

        full = min(1.0, act * self.ALL_GLOW_LEVEL * v.word_glow)
        past = full * self.ALL_GLOW_PAST
        bands = self._glow_bands(ln, rows, rrows, fm, lit, last, pad, pitch, float(pm.height()), pos)
        strips = self._glow_strips(p, at, pm, bands, pad, self.ALL_GLOW_TRAIL * fm.height(), soft,
                                   full, past)

        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        if lifts:
            self._glow_lifted(p, at, pm, bands, strips, lifts)
        else:
            self._glow_flush(p, at, pm, strips)

        p.restore()

    def _glow_bands(self, ln, rows, rrows, fm: QFontMetricsF, lit: list, last: int, pad: float,
                    pitch: float, H: float, pos: float) -> list:
        """The glow picture's rows as (row, how far along it is sung, top, bottom, whether the
        voice is past it). Romanisation shares the last row's band, but where a row reads right
        to left: there it fills its own way, on bands of its own."""
        split = bool(rrows) and any(row_rtl(row) for row in rows)
        bands = []

        for r_i, edge in enumerate(lit):
            top = 0.0 if r_i == 0 else pad + r_i * pitch
            bot = (pad + (r_i + 1) * pitch
                   if split or r_i < len(rows) - 1 or rrows else H)

            bands.append((rows[r_i], edge, top, bot, r_i < last))

        if not split:
            return bands

        rfm = QFontMetricsF(self.v.roman_font(ln))
        rpitch = rfm.height() * 1.04 + self.v.roman_band(rrows)[0]
        rlit = [self.sung_edge(row, pos) for row in rrows]
        rlast = max((i for i, e in enumerate(rlit) if e is not None), default=-1)
        rtop = pad + len(rows) * pitch

        for r_i, edge in enumerate(rlit):
            top = rtop + (fm.height() * 0.10 if r_i else 0.0) + r_i * rpitch
            bot = (rtop + fm.height() * 0.10 + (r_i + 1) * rpitch
                   if r_i < len(rrows) - 1 else H)

            bands.append((rrows[r_i], edge, top, bot, r_i < rlast))

        return bands

    def _glow_strips(self, p, at: QPointF, pm: QPixmap, bands: list, pad: float, trail: float,
                     soft: float, full: float, past: float) -> list:
        """What of the glow picture is lit, as _glow_strip's strips: `full` at the voice, down
        to `past` across `trail` behind it, and out across the fill's `soft` edge."""
        acc: list = []

        for row, edge, top, bot, behind in bands:
            if edge is None:
                continue

            if behind:
                self._glow_strip(p, at, pm, 0.0, float(pm.width()), top, bot, past, acc)
                continue

            here = pad + edge

            if row_rtl(row):
                self._glow_strip(p, at, pm, here + trail, float(pm.width()), top, bot, past, acc)
                self._glow_ramp(p, at, pm, here + soft, here + trail, top, bot, full, past,
                                self.TRAIL_STEPS, acc)
                self._glow_ramp(p, at, pm, here - soft, here + soft, top, bot, 0.0, full,
                                max(1, int(soft)), acc)
                continue

            self._glow_strip(p, at, pm, 0.0, here - trail, top, bot, past, acc)
            self._glow_ramp(p, at, pm, here - trail, here - soft, top, bot, past, full,
                            self.TRAIL_STEPS, acc)
            self._glow_ramp(p, at, pm, here - soft, here + soft, top, bot, full, 0.0,
                            max(1, int(soft)), acc)

        return acc

    def _glow_lifted(self, p, at: QPointF, pm: QPixmap, bands: list, every: list, lifts) -> None:
        """The glow of a line with words off the row: `lifts` (row, x0, x1, dy, dx), held words
        included, are each drawn at their own height and cut out of the plain pass."""

        def span(r_i, x0, x1, dy):
            # Sides on whole pixels, so neighbouring passes abut: aligned
            # outwards, they shared a column and it was lit twice.
            band = bands[min(r_i, len(bands) - 1)]
            reach = dy + 2.0

            return QRectF(round(x0), at.y() + band[2] - reach,
                          round(x1) - round(x0), band[3] - band[2] + reach).toAlignedRect()

        def strips_near(clip, dy, dx) -> list:
            # Those a lifted pass's clip lets through (a held word is a dozen
            # passes): the clip in the picture's pixels, under the lift's
            # translate, with room for the rect's and the nudge's rounding.
            m = 3.0
            left, right = clip.left() - dx - at.x() - m, clip.right() + 1 - dx - at.x() + m
            up, down = clip.top() + dy - at.y() - m, clip.bottom() + 1 + dy - at.y() + m

            return [s for s in every if s[0] < right and s[1] > left
                    and s[2] < down and s[3] > up]

        keep = QRegion(-100000, -100000, 200000, 200000)
        clips = []

        for r_i, x0, x1, dy, dx in lifts:
            clip = span(r_i, x0 + dx, x1 + dx, dy)

            keep -= QRegion(span(r_i, x0, x1, dy))
            keep -= QRegion(clip)

            clips.append((clip, dy, dx))

        p.save()
        p.setClipRegion(keep)
        self._glow_flush(p, at, pm, every)
        p.restore()

        gl = None if p.hasClipping() else self._glow_gl(p, pm)

        if gl is None:
            for clip, dy, dx in clips:
                p.save()
                p.setClipRect(clip)
                p.translate(dx, -dy)
                self._glow_flush(p, at, pm, strips_near(clip, dy, dx))
                p.restore()

            return

        # One drawPixmapFragments for every lifted pass, each cut by hand to
        # the scissor its clip rect would have set (Qt 6.11's GL engine rounds
        # each mapped edge). The passes' own calls were ~0.3ms a frame.
        t = p.transform()
        frags: list = []

        for clip, dy, dx in clips:
            c = t.mapRect(QRectF(clip))
            cut = (round(c.left()), round(c.left() + c.width()),
                   round(c.top()), round(c.top() + c.height()))

            self._glow_frags(frags, QTransform.fromTranslate(dx, -dy) * t,
                             gl[0], at, strips_near(clip, dy, dx), cut, dx, -dy / gl[0])

        self._glow_draw(p, pm, frags, gl[1])

    def _glow_ramp(self, p, at: QPointF, pm: QPixmap, x0: float, x1: float,
                   top: float, bot: float, a0: float, a1: float,
                   steps: int, out: list | None = None) -> None:
        """The glow across `x0`..`x1`, stepped from opacity `a0` to `a1` in
        clipped blits."""
        if x1 <= x0:
            return

        step = (x1 - x0) / steps

        for i in range(steps):
            self._glow_strip(p, at, pm, x0 + i * step, x0 + (i + 1) * step,
                             top, bot, a0 + (a1 - a0) * (i + 0.5) / steps, out)

    @staticmethod
    def _glow_flush(p, at: QPointF, pm: QPixmap, strips: list) -> None:
        """`strips` from _glow_strip, drawn. On the GL engine under a shift or
        a plain scale they go as one drawPixmapFragments, each cut to the
        device pixels its clip would have let through (within 1/255 of the
        clipped blits); elsewhere one clipped blit each."""
        gl = Flow._glow_gl(p, pm)

        if gl is None:
            for s in strips:
                Flow._glow_strip(p, at, pm, *s)

            return

        frags: list = []

        Flow._glow_frags(frags, p.transform(), gl[0], at, strips)
        Flow._glow_draw(p, pm, frags, gl[1])

    @staticmethod
    def _glow_gl(p, pm: QPixmap):
        """(nudge, transform) where glow strips can go as fragments: the GL
        engine under a shift or a plain scale at dpr 1; else None."""
        eng = p.paintEngine()
        t = p.transform()
        typ = t.type()

        if typ in _SHIFTS:
            nud, nt = NUDGE, _NUDGE_T * t           # as blit puts it
        elif typ == _TX_SCALE and t.m11() > 0 and t.m22() > 0:
            nud, nt = 1.0, t
        else:
            return None

        if (not common.GLOW_FRAGMENTS or eng is None
                or eng.type() != QPaintEngine.Type.OpenGL2
                or abs(pm.devicePixelRatio() - 1.0) > 1e-6
                or abs(p.device().devicePixelRatioF() - 1.0) > 1e-6):
            return None

        return nud, nt

    @staticmethod
    def _glow_frags(frags: list, t: QTransform, nud: float, at: QPointF,
                    strips: list, cut=None, mx: float = 0.0,
                    my: float = 0.0) -> None:
        """Append `strips` as fragments under `t`, each cut to the device
        pixels its clip would have let through, and to `cut` (left, right,
        top, bottom device pixels) if given; placed `mx`, `my` over from where
        `t` has them, for drawing under a transform without that shift."""
        # Plain floats, in mapRect's own order: Qt rects cost ~8us a strip.
        sx, sy, dx, dy = t.m11(), t.m22(), t.dx(), t.dy()
        ax, ay = at.x(), at.y()
        make = QPainter.PixmapFragment.create

        for x0, x1, top, bot, opacity in strips:
            # The scissor a clip would have set: each edge rounded.
            lx, uy = sx * (ax + x0) + dx, sy * (ay + top) + dy
            left, right = round(lx), round(lx + sx * (x1 - x0))
            up, down = round(uy), round(uy + sy * (bot - top))

            if cut is not None:
                left, right = max(left, cut[0]), min(right, cut[1])
                up, down = max(up, cut[2]), min(down, cut[3])

            if right <= left or down <= up:
                continue

            ux0, ux1 = (left - dx) / sx, (right - dx) / sx
            uy0, uy1 = (up - dy) / sy / nud, (down - dy) / sy / nud

            frags.append(make(
                QPointF((ux0 + ux1) * 0.5 + mx, (uy0 + uy1) * 0.5 + my),
                QRectF(ux0 - ax, uy0 - ay, ux1 - ux0, uy1 - uy0),
                1.0, 1.0, 0.0, opacity))

    @staticmethod
    def _glow_draw(p, pm: QPixmap, frags: list, nt: QTransform) -> None:
        """`frags` from _glow_frags, in one call under `nt`."""
        if not frags:
            return

        p.save()
        p.setOpacity(1.0)
        p.setRenderHint(_SMOOTH)
        p.setTransform(nt)
        p.drawPixmapFragments(frags, pm)
        p.restore()

    @staticmethod
    def _glow_strip(p, at: QPointF, pm: QPixmap, x0: float, x1: float,
                    top: float, bot: float, opacity: float,
                    out: list | None = None) -> None:
        """One horizontal slice of the glow, clipped (not cropped) out of the
        cached picture; `at` is the picture's corner."""
        if opacity <= 0.004 or x1 <= x0 or bot <= top:
            return

        if out is not None:
            out.append((x0, x1, top, bot, opacity))
            return

        p.save()
        p.setClipRect(QRectF(at.x() + x0, at.y() + top, x1 - x0, bot - top),
                      Qt.ClipOperation.IntersectClip)
        p.setOpacity(opacity)
        blit(p, at, pm)
        p.restore()

    def draw_base(self, p, ln, rows, fm: QFontMetricsF, ox: float, y: float,
                  alpha: float, lifted: dict, rrows, rfm, ruby, rufm,
                  spin, gone: dict, emphs: dict | None = None,
                  pos: float | None = None, act: float = 0.0) -> None:
        """The line's unsung text drawn live (the line being sung, with lifted
        words); words in `gone` at their height and opacity."""
        emphs = emphs or {}

        p.save()
        p.setPen(self.v.base_colour(ln))
        p.setOpacity(alpha)

        font = self.v.lyric_font(ln["background"])
        ruh = self.v.ruby_h(rufm)
        rufont = self.v.ruby_font(ln) if rufm is not None else None
        lead = self.v.ruby_lead(ruh, ruby)
        ry = y + lead + fm.ascent()
        inks = self.inks()

        for r_i, row in enumerate(rows):
            gy = self.on_grid(ry)

            if rufont is not None and r_i < len(ruby):
                p.setFont(rufont)

                by = self.on_grid(self.v.ruby_base(gy, fm, ruh, rufm, ruby))

                for cx, read, _s, _e in ruby[r_i]:
                    at = self.v.ruby_anchor(cx, read, rufm, ruby)
                    flew, left, big = gone.get(
                        (False, r_i, self.frag_under(row, at)), STAYING)

                    if left is not None and left <= 0.01:
                        continue

                    p.setOpacity(alpha if left is None else alpha * left)

                    lift = self.ruby_lift(row, lifted, r_i, at) + flew

                    self.lifted_word(
                        p, QPointF(ox + cx - adv(rufm, read) / 2, by),
                        read, lift, rufm, big,
                        ox + cx, by - rufm.ascent() * 0.35 - lift)

                p.setOpacity(alpha)

            p.setFont(font)
            for f_i, (x, w, txt, s, e) in enumerate(row):
                if spin is not None and (r_i, x) == (spin[0], spin[1]):
                    continue

                flew, left, big = gone.get((False, r_i, f_i), STAYING)

                if left is not None:
                    if left <= 0.01:
                        continue

                    p.setOpacity(alpha * left)

                grow, poplift = ((1.0, 0.0) if pos is None else
                                 self.pop_of(s, e, pos, act, fm))
                lift = lifted.get((r_i, f_i), 0.0) + flew + poplift
                cx, cy = ox + x + w * 0.5, gy - fm.ascent() * 0.35 - lift
                emph = emphs.get((r_i, f_i))

                self.place_word(p, QPointF(ox + x, gy), txt, lift, fm, big * grow, cx, cy, emph)

                if inks is not None:
                    WI.add_fragment(inks, p, ln, r_i, row, f_i, ox + x, gy, fm, max(alpha, act),
                                    1.0 if left is None else left, lift, big * grow, cx, cy,
                                    emph=emph)

                if left is not None:
                    p.setOpacity(alpha)

            ry += fm.height() * 1.06 + ruh

        if rrows and rfm is not None:
            rfont = self.v.roman_font(ln)

            p.setFont(rfont)

            rruh, rruby, rrufm = self.v.roman_band(rrows)

            ry += (fm.height() * 0.10 - fm.ascent() - lead + rfm.ascent()
                   + self.v.ruby_lead(rruh, rruby))
            for rr_i, row in enumerate(rrows):
                for rf_i, (x, w, txt, _s, _e) in enumerate(row):
                    flew, left, big = gone.get((True, rr_i, rf_i), STAYING)

                    if left is not None:
                        if left <= 0.01:
                            continue

                        p.setOpacity(alpha * left)

                    self.lifted_word(p, QPointF(ox + x, ry), txt, flew, rfm, big,
                                     ox + x + w * 0.5,
                                     ry - rfm.ascent() * 0.35 - flew)
                    if left is not None:
                        p.setOpacity(alpha)

                if rr_i < len(rruby):
                    self.roman_reads(p, ln, row, rruby, rr_i, ox, ry,
                                     rfm, rruh, rrufm, gone, alpha)
                    p.setFont(rfont)

                ry += rfm.height() * 1.04 + rruh

        p.restore()
        p.setOpacity(1.0)

    def cloud_pixmap(self) -> QPixmap:
        """One soft puff, drawn once and blitted behind every word.

        A radial gradient per word would be dozens of full gradient fills a
        frame -- the same cost that made setOpacity under a transform expensive.
        One pixmap stretched to each word is a plain blit.
        """
        hit = self.v.pix_cache.get("cloud")

        if hit:
            return hit

        R = 384
        pm = QPixmap(R, R)

        pm.fill(Qt.GlobalColor.transparent)

        q = QPainter(pm)

        q.setRenderHint(QPainter.RenderHint.Antialiasing)

        lobes = ((0.50, 0.50, 0.44), (0.24, 0.56, 0.34), (0.76, 0.56, 0.34),
                 (0.37, 0.42, 0.30), (0.63, 0.42, 0.30), (0.12, 0.58, 0.22),
                 (0.88, 0.58, 0.22))

        for cx, cy, rr in lobes:
            g = QRadialGradient(R * cx, R * cy, R * rr)

            g.setColorAt(0.0, QColor(255, 255, 255, 96))
            g.setColorAt(0.5, QColor(255, 255, 255, 54))
            g.setColorAt(1.0, QColor(255, 255, 255, 0))
            q.fillRect(0, 0, R, R, QBrush(g))

        q.end()

        self.v.pix_cache["cloud"] = pm

        return pm

    def cloud_of(self, key, W: int, H: int):
        """Drift state for one whole line, its path from a hash of the key: [born, where it
        comes in from (x, y), where it goes out to (x, y), phase, last drawn, since when it is
        leaving or 0, its home's lean across and down (-1..1)]."""
        st = self.v.cloudy.get(key)

        if st is None:
            n = hash(key)
            a1 = (n % 6283) / 1000.0
            a2 = ((n >> 11) % 6283) / 1000.0
            far = max(W, H) * 1.15
            st = [mono(),
                  math.cos(a1) * far, math.sin(a1) * far,
                  math.cos(a2) * far, math.sin(a2) * far,
                  (n >> 5) % 628 / 100.0, 0.0, 0.0,
                  (((n >> 17) % 200) / 100.0 - 1.0),
                  (((n >> 23) % 200) / 100.0 - 1.0)]
            self.v.cloudy[key] = st

        st[6] = mono()

        return st

    def _paint_cloud(self, p, idx, ln, rows, fm, ox, y, pos, act, alpha, dist,
                     x0=0.0, colw=0.0, rrows=(), rfm=None, ruby=(),
                     rufm=None, fonts=None) -> None:
        """Every word adrift in its own cloud; no depth blur or furigana.
        `fonts` (line, romanisation): a renderer's own faces, for rows laid
        out in them (Spicy); the stack's otherwise."""
        now = mono()
        W, H = self.v.width(), self.v.height()
        k = max(0.25, self.v.clouds)
        font = fonts[0] if fonts else self.v.lyric_font(ln["background"])

        p.setFont(font)
        p.setOpacity(1.0)

        sung = self.v.sung_colour(ln)
        clear = QColor(sung.red(), sung.green(), sung.blue(), 0)
        puff = self.cloud_pixmap()
        blocks = _free_blocks(self.v, ln, rows, fm, y, rrows, rfm, ruby, rufm, fonts)
        st = self.cloud_of((idx, ln.get("text", "")), W, H)
        span = 3.2 / max(0.4, k)

        if dist > 1 and st[7] == 0.0:
            st[7] = now
        elif dist <= 1:
            st[7] = 0.0

        tin = _smooth(min(1.0, (now - st[0]) / span))
        out = _smooth(min(1.0, (now - st[7]) / span)) if st[7] else 0.0

        if out >= 1.0:
            return

        colw = colw or float(W)
        home_x = st[8] * colw * 0.16
        home_y = (H * 0.42 - y) + st[9] * H * 0.20

        t, ph = now * 0.055 * k, st[5]
        dx = home_x + (math.sin(t + ph) * W * 0.17
                       + math.sin(t * 0.41 + ph * 2.1) * W * 0.06)
        dy = home_y + (math.cos(t * 0.77 + ph * 1.3) * H * 0.11
                       + math.cos(t * 0.29 + ph) * H * 0.04)
        dx = (home_x + st[1]) + (dx - home_x - st[1]) * tin
        dy = (home_y + st[2]) + (dy - home_y - st[2]) * tin

        if out > 0.0:
            dx += (home_x + st[3] - dx) * out
            dy += (home_y + st[4] - dy) * out

        if out <= 0.0 and tin >= 1.0 and not ln.get("dots"):
            ink = [row_ink(r) for r in rows if r]

            if ink:
                lo_x = ox + min(a2 for a2, _ in ink)
                hi_x = ox + max(b for _, b in ink)
                left = x0 + 8.0
                right = (x0 + colw - 8.0) if colw else (W - 8.0)

                if hi_x - lo_x < right - left:
                    dx = min(max(dx, left - lo_x), right - hi_x)
                else:
                    dx = max(min(dx, left - lo_x), right - hi_x)

                dy = min(max(dy, 8.0 - y), H - 8.0 - (y + fm.height()))

        a = alpha * tin * (1.0 - out)
        lit = max(0, min(255, int(act * (1.0 - out) * tin * 255)))

        inks = self.inks()

        for rws, met, top, step, fnt, is_rom in blocks:
            p.setFont(fnt)

            mh = met.height()

            for r_i, row in enumerate(rws):
                by = top + r_i * step

                if row:
                    rx0, rx1 = row_ink(row)
                    rx0, rx1 = ox + rx0 + dx, ox + rx1 + dx
                    ry0 = by - met.ascent() + dy

                    if a > 0.01 and rx1 > 0 and rx0 < W and ry0 + mh > 0 and ry0 < H:
                        size = mh * 2.6
                        span = (rx1 - rx0) + mh * 1.4
                        n = max(2, int(span / (size * 0.42)))

                        p.setOpacity(min(1.0, a * 1.35))

                        cx0 = rx0 - mh * 0.7

                        for i2 in range(n):
                            f = i2 / max(1, n - 1)
                            bob = math.sin(f * 3.1 + ph * 2.0) * mh * 0.22
                            sc = 0.78 + 0.34 * math.sin(f * 5.3 + ph)
                            sw = size * sc

                            blit(p,
                                QRectF(cx0 + f * (span - sw),
                                       ry0 + mh * 0.5 - sw * 0.5 + bob, sw, sw),
                                puff, QRectF(puff.rect()))

                        p.setOpacity(1.0)

                for f_i, (x, w, txt, s, e) in enumerate(row):
                    if not txt.strip():
                        continue

                    cx, cy = ox + x + dx, by - met.ascent() + dy

                    if cx + w < 0 or cx > W or cy + mh < 0 or cy > H:
                        continue

                    if a <= 0.01:
                        continue

                    _free_word(self, p, row, txt, cx, cy + met.ascent(), w, s, e, pos, a, mh,
                               sung, clear, lit if act > 0.01 else 0)

                    if inks is not None and not is_rom:
                        WI.add_fragment(inks, p, ln, r_i, row, f_i, cx, cy + met.ascent(), met,
                                        max(alpha, act), tin * (1.0 - out))

        if len(self.v.cloudy) > 400:
            cut = now - 4.0

            for key in [k2 for k2, v in self.v.cloudy.items() if v[6] < cut]:
                self.v.cloudy.pop(key, None)

    def _paint_loose(self, p, idx, ln, rows, fm, ox, y, pos, act, alpha,
                     rrows=(), rfm=None, ruby=(), rufm=None,
                     fonts=None) -> None:
        """One line with every word cut loose, at rest plus physics offset; no
        depth blur or ruby, layout untouched. `fonts` as _paint_cloud."""
        font = fonts[0] if fonts else self.v.lyric_font(ln["background"])

        p.setFont(font)
        p.setOpacity(1.0)

        sung = self.v.sung_colour(ln)
        clear = QColor(sung.red(), sung.green(), sung.blue(), 0)
        blocks = _free_blocks(self.v, ln, rows, fm, y, rrows, rfm, ruby, rufm, fonts)
        lit = max(0, min(255, int(act * 255))) if act > 0.01 else 0
        W, H = self.v.width(), self.v.height()
        inks = self.inks()

        for rws, met, top, step, fnt, is_rom in blocks:
            p.setFont(fnt)

            mh = met.height()

            for r_i, row in enumerate(rws):
                by = top + r_i * step

                for f_i, (x, w, txt, s, e) in enumerate(row):
                    if not txt.strip():
                        continue

                    key = (idx, is_rom, r_i, round(x, 1), txt)
                    st = self.v.drift_of(key, ox + x, by - met.ascent(),
                                       w, met.height())

                    if st is None:
                        continue

                    px, py = st[0], st[1] + met.ascent()

                    if (px + w < 0 or px > W or py < -mh or py - mh > H):
                        continue

                    p.save()
                    if st[4]:
                        cx, cy = px + w * 0.5, py - met.ascent() * 0.35

                        p.translate(cx, cy)
                        p.rotate(st[4])
                        p.translate(-cx, -cy)

                    _free_word(self, p, row, txt, px, py, w, s, e, pos, alpha, mh, sung, clear,
                               lit)

                    if inks is not None and not is_rom:
                        WI.add_fragment(inks, p, ln, r_i, row, f_i, px, py, met, max(alpha, act))

                    p.restore()

    def focus_trim(self, dist: int):
        """What focus mode does to a line `dist` from the sung one: (hush,
        mute), or None to drop it; a hard edge, fine in a scrolling column."""
        edge = self.v.focus + 1

        if dist > edge:
            return None

        return (0.35, True) if dist == edge else (1.0, False)

    @staticmethod
    def falloff(dist: int) -> float:
        """How bright a line at rest is, `dist` lines from the sung one."""
        return max(0.10, 0.32 - 0.055 * max(0, dist - 1))

    _leads = (None, {})         # adlib_leads, and the document it is of
    _places = (None, ())        # places, and the leads they are from

    def adlib_leads(self) -> dict:
        """{ad-lib line: its lead} -- the group's lead line, or the nearest
        lead above where there is no group. Ad-libs without one never fold.
        See docs/notes/mild-lyrics/renderers.md, 2026-10-19."""
        v = self.v
        had = self._leads[0]

        if had is not None and had[0] is v.lines and had[1] == len(v.lines):
            return self._leads[1]

        lead_of: dict = {}

        for i, ln in enumerate(v.lines):
            g = ln.get("group")

            if g is not None and not ln.get("background"):
                lead_of.setdefault(g, i)

        out, above = {}, None

        for i, ln in enumerate(v.lines):
            if not ln.get("background"):
                if not ln.get("dots") and not ln.get("credits"):
                    above = i

                continue

            g = ln.get("group")
            lead = lead_of.get(g) if g is not None else above

            if lead is not None:
                out[i] = lead

        self._leads = ((v.lines, len(v.lines)), out)

        return out

    def places(self) -> list:
        """Each line's place counted in main lines: an ad-lib has that of the
        line it hangs off, so it puts nothing further from the sung one."""
        leads = self.adlib_leads()

        if self._places[0] is not leads:
            out, at = [], -1

            for i in range(len(self.v.lines)):
                lead = leads.get(i)

                at += lead is None
                out.append(at if lead is None or lead < i else at + 1)

            self._places = (leads, out)

        return self._places[1]

    def away(self, i: int, live) -> int:
        """How many main lines `i` is from the sung one. An ad-lib being sung
        lights itself only, or its neighbours dimmed as it ended (docs/notes,
        2026-12-24)."""
        here = self.v.focus_idx

        if i in live or i == here:
            return 0

        leads, at = self.adlib_leads(), self.places()
        n = len(at)
        near = [at[k] for k in (*live, -1 if here is None else here)
                if 0 <= k < n and k not in leads]

        if not near:
            near = [at[k] for k in live if 0 <= k < n]

        if not near or not 0 <= i < n:
            return 6

        return max(1, min(abs(at[i] - k) for k in near))

    def resting(self, i: int, mid: float) -> float:
        v = self.v
        live = v.sounding(v.position() - v.track_offset())
        dist = self.away(i, live)
        light = self.falloff(dist)

        if v.focus and live and v.browse < 0.5:
            light *= (self.focus_trim(dist) or (0.0,))[0]

        light += (0.60 - light) * v.browse
        return light / self.falloff(1) * v.vfade(mid)

    # Whether a line between two rows of pixels is drawn there whole -- see
    # _paint_line_at. Only the renderer that moves its lines on springs.
    GLIDE = False

    def _paint_line(self, p, *args, **kw) -> None:
        """_paint_line_at, with the painter put back as it was found -- the
        glide leaves a translation on it that no return path may leak."""
        p.save()
        try:
            self._paint_line_at(p, *args, **kw)
        finally:
            p.restore()

    def _paint_line_at(self, p, idx, ln, rows, fm, x0, y, pos, live, rrows=(),
                       rfm=None, ruby=(), rufm=None) -> None:
        width = self.v._lyr_width()
        act = self.v.activation.get(idx, 0.0)
        ox = self.v.line_ox(ln, fm, x0)

        if ln.get("credits"):
            self._paint_credits(p, rows, fm, x0, y, width, ln.get("credit_links") or (),
                                self.credits_light(idx, y + fm.height() * 0.7 * (len(rows) + 1)))
            return

        if not self.v.synced:
            flat = self.v.line_pixmap(idx, width, 0)

            if flat is not None:
                p.setOpacity(0.82)
                self._put_line(p, flat, width, ox, y)
                p.setOpacity(1.0)

            return

        dist = self.away(idx, live)
        hush = 1.0

        if self.v.focus and live and self.v.browse < 0.5:
            trim = self.focus_trim(dist)

            if trim is None:
                return

            hush, mute = trim

            if mute:
                act = 0.0

        blur = 0.0 if dist == 0 else min(float(MAX_BLUR), 1.4 * dist**1.35)

        blur *= (1.0 - act) * _blur(self.v) * (1.0 - self.v.browse)

        # A held word still moving after its line (Amll.left_hold) keeps the
        # line sharp -- a blurred line is one still picture -- and its float
        # coming down at `sink` rather than with the activation's 60ms.
        hold, sink = self.left_hold(idx, ln, rows, fm, pos, live)

        blur *= 1.0 - hold

        falloff = self.falloff(dist) * hush

        falloff += (0.60 - falloff) * self.v.browse if falloff < 0.60 else 0.0

        alpha = (falloff + 0.14 * act) * (0.8 if ln["background"] else 1.0)

        if idx == self.v.hover_idx:
            alpha = min(1.0, alpha + 0.22)

        alpha_free = alpha      # for Clouds and No gravity, whose words are not at the line's height

        alpha *= self.v.vfade(y + fm.height() * 0.5)

        y = y + (1.0 - act) * 7.0 * RM.value(self.v, "line_drop") * (1 if idx in live else 0)

        # A moving line is drawn at the pixel and the painter carries the
        # fraction, so text, glow and lifted pictures move together; at rest
        # the springs land on a whole pixel.
        if self.GLIDE:
            snapped = self.on_grid(y)

            if abs(y - snapped) > 0.02:
                p.translate(0.0, y - snapped)

                y = snapped

        if ln.get("dots"):
            self._paint_dots(p, ln, fm, ox, y, pos, act,
                             self.v.vfade(y + fm.height() * 0.5)
                             * self.v.gap_open(idx, pos), width,
                             None, self.dot_flights(ln, pos))
            return

        if self.v.clouds > 0:
            self._paint_cloud(p, idx, ln, rows, fm, ox, y, pos, act, alpha_free,
                              dist, x0, width, rrows, rfm, ruby, rufm)
            return

        if self.v.zero_g > 0:
            self._paint_loose(p, idx, ln, rows, fm, ox, y, pos, act, alpha_free,
                              rrows, rfm, ruby, rufm)
            return

        gone = {}

        if self.v.float_up > 0:
            last = (self.float_of(ln["end"], pos, ln["end"])
                    if ln.get("end") is not None
                    else self.float_of(ln.get("start"), pos))

            if last is not None and last[1] <= 0.01:
                return

            gone = self.float_lifts(rows, rrows, ln, pos)

        spin = self.spin_frag(rows, fm, ox, y, self.v.ruby_h(rufm), pos,
                              ruby)
        floats = max(act, sink)
        lifted = self.word_lifts(rows, fm, pos, floats, blur, ln["background"])
        # Faded out with the line rather than dropped; a line held for its word
        # is not faded, so the word runs to rest.
        stays = max(act, hold)
        emphs = (self.emph_plan(rows, pos, fm, ln["background"],
                                fade=min(1.0, stays * (1.0 - blur)))
                 if stays > 0.01 and blur < 1.0 else {})
        popping = (act > 0.01 and any(
            self.pop_of(f[3], f[4], pos, act, fm)[0] > 1.0
            for row in rows for f in row))
        own_text = ((RM.value(self.v, "rise") > 0 and floats > 0.01 and blur < 1.0)
                    or bool(gone) or bool(emphs) or popping)
        lo = int(blur)

        if self.v.word_glow > 0 and act > 0.01 and not gone and spin is None:
            self.all_glow(p, idx, ln, rows, fm, ox, y, width, lo, act, self.v.ruby_h(rufm), pos,
                          rrows, gone, spin,
                          self.glow_lifts(rows, ox, lifted, emphs,
                                          self.v.lyric_font(ln["background"]), fm))

        p.save()
        if own_text:
            self.draw_base(p, ln, rows, fm, ox, y, alpha, lifted,
                           rrows, rfm, ruby, rufm, spin, gone, emphs,
                           pos, act)
        else:
            if spin is not None:
                p.setClipRegion(QRegion(self.v.rect())
                                - QRegion(spin[-1].toAlignedRect()))

            self._paint_resting(p, idx, width, ox, y, alpha, lo, blur - lo)
            self._ink_resting(p, ln, rows, fm, ox, y, max(alpha, act), ruby, rufm, spin)

        p.restore()
        p.setOpacity(1.0)

        if act <= 0.01 and not gone:
            return

        p.save()
        self._paint_sung(p, ln, rows, fm, ox, y, pos, act, alpha, lifted, emphs, gone, spin,
                         rrows, rfm, ruby, rufm)
        p.restore()

    @staticmethod
    def _put_line(p, pm: QPixmap, width: float, ox: float, y: float) -> None:
        """A line's kept picture in its place, less the margin it was built with."""
        pad = _pad_of(pm, width)

        blit(p, QPointF(ox - pad, y - pad), pm)

    def _paint_resting(self, p, idx: int, width: float, ox: float, y: float, alpha: float,
                       level: int, between: float) -> None:
        """A line with nothing moving in it: its kept picture at blur `level`, crossed over
        `between` (0..1) into the next level up."""
        p.setOpacity(alpha * (1.0 - between))

        flat = self.v.line_pixmap(idx, width, level)

        if flat is not None:
            self._put_line(p, flat, width, ox, y)

        if between <= 0.01:
            return

        over = self.v.line_pixmap(idx, width, level + 1)

        if over is not None:
            p.setOpacity(alpha * between)
            self._put_line(p, over, width, ox, y)

    def _ink_resting(self, p, ln, rows, fm, ox: float, y: float, light: float, ruby, rufm,
                     spin) -> None:
        """Where a line's kept picture has its words, but the one `spin` cut out of it."""
        inks = self.inks()

        if inks is None:
            return

        ruh = self.v.ruby_h(rufm)
        ry = y + self.v.ruby_lead(ruh, ruby) + fm.ascent()

        for r_i, row in enumerate(rows):
            for f_i, frag in enumerate(row):
                if spin is None or (r_i, frag[0]) != spin[:2]:
                    WI.add_fragment(inks, p, ln, r_i, row, f_i, ox + frag[0], ry, fm, light)

            ry += fm.height() * 1.06 + ruh

    def _paint_sung(self, p, ln, rows, fm, ox: float, y: float, pos: float, act: float,
                    alpha: float, lifted: dict, emphs: dict, gone: dict, spin,
                    rrows, rfm, ruby, rufm) -> None:
        """The sung ink over a line's own, word by word up to the voice, with its halos,
        readings and romanisation (caller has saved the painter)."""
        font = self.v.lyric_font(ln["background"])

        p.setFont(font)

        sung = self.v.sung_colour(ln)
        clear = QColor(sung.red(), sung.green(), sung.blue(), 0)
        ruh = self.v.ruby_h(rufm)
        rufont = self.v.ruby_font(ln) if rufm is not None else None
        lead = self.v.ruby_lead(ruh, ruby)
        ry = y + lead + fm.ascent()
        inks = self.inks()

        for r_i, row in enumerate(rows):
            gy = self.on_grid(ry)
            sweep = self.sweep_of(row, ox, pos, fm)
            rtl = row_rtl(row)

            if rufont is not None and r_i < len(ruby):
                p.setFont(rufont)
                self._sung_reads(p, row, r_i, ruby, rufm,
                                 self.on_grid(self.v.ruby_base(gy, fm, ruh, rufm, ruby)), ox,
                                 pos, act, lifted, gone, sweep, sung, clear)
                p.setFont(font)

            for f_i, (x, w, txt, s, e) in enumerate(row):
                px = ox + x

                if s is None or e is None:
                    continue

                flew, left, big = gone.get((False, r_i, f_i), STAYING)
                fade = act if left is None else left

                if fade <= 0.01:
                    continue

                frac = 1.0 if pos >= e else (0.0 if pos <= s else (pos - s) / max(1e-6, e - s))

                if not self.fill_shows(sweep, px, w, frac, fm):
                    continue

                popgrow, poplift = self.pop_of(s, e, pos, act, fm)
                rise = lifted.get((r_i, f_i), 0.0) + flew + poplift
                grow = popgrow * big
                emph = emphs.get((r_i, f_i))

                if left is None:        # no halo on a word in flight
                    self.long_glow(p, txt, font, fm, QPointF(px, gy), s, e,
                                   pos, act, rise, grow, fade, ln)

                if emph is not None:
                    self._sung_held(p, ln, emph, txt, font, fm, px, gy, w, rise, grow, fade,
                                    self.fill_edge(sweep, px, w, frac, rtl), left is None,
                                    sung, clear, rtl)
                    continue

                if left is None and self.HALO and s <= pos < e:
                    self.sung_halo(p, txt, font, fm, px, gy, s, e, pos, fade, rise, big, ln)

                p.save()

                wcx, wcy = px + w * 0.5, gy - fm.ascent() * 0.35
                pen = self.fill_pen(sweep, sung, clear, px, w, frac, fm, rtl)

                if spin is not None and (r_i, x) == (spin[0], spin[1]):
                    self._spun_word(p, txt, px, gy, wcx, wcy, rise, grow, frac, pen, fade,
                                    alpha if left is None else alpha * left)

                    if inks is not None:        # the painter still has the turn on it
                        WI.add_fragment(inks, p, ln, r_i, row, f_i, px, gy, fm, max(alpha, act),
                                        1.0 if left is None else left)
                else:
                    p.setPen(pen)
                    p.setOpacity(fade)
                    self.lifted_word(p, QPointF(px, gy), txt, rise, fm, grow, wcx, wcy - rise)

                p.restore()

            ry += fm.height() * 1.06 + ruh

        if rrows and rfm is not None:
            self._sung_roman(p, ln, rrows, rfm, fm, lead, ox, ry, pos, act, gone, sung, clear)

    def _sung_reads(self, p, row, r_i: int, ruby, rufm, by: float, ox: float, pos: float,
                    act: float, lifted: dict, gone: dict, sweep, sung, clear) -> None:
        """One row's readings filled, on the baseline `by`: with the word each stands over."""
        for cx, read, s, e in ruby[r_i]:
            if s is None or e is None:
                continue

            at = self.v.ruby_anchor(cx, read, rufm, ruby)
            f_i = self.frag_under(row, at)
            flew, left, big = gone.get((False, r_i, f_i), STAYING)
            fade = act if left is None else left

            if fade <= 0.01:
                continue

            rw = adv(rufm, read)
            rx = ox + cx - rw / 2
            frac = 1.0 if pos >= e else (0.0 if pos <= s else (pos - s) / max(1e-6, e - s))

            if f_i is not None and 0.0 < frac < 1.0:
                edge = ox + row[f_i][0] + row[f_i][1] * frac
                frac = max(0.0, min(1.0, (edge - rx) / max(1e-6, rw)))

            if not self.fill_shows(sweep, rx, rw, frac, rufm):
                continue

            p.setPen(self.fill_pen(sweep, sung, clear, rx, rw, frac, rufm))
            p.setOpacity(fade)

            lift = self.ruby_lift(row, lifted, r_i, at) + flew

            self.lifted_word(p, QPointF(rx, by), read, lift, rufm, big,
                             ox + cx, by - rufm.ascent() * 0.35 - lift)

        p.setOpacity(1.0)

    def _sung_held(self, p, ln, emph, txt: str, font: QFont, fm: QFontMetricsF, px: float,
                   gy: float, w: float, rise: float, grow: float, fade: float, edge, halo: bool,
                   sung, clear, rtl: bool) -> None:
        """A held word filled up to `edge` (fill_edge), letter by letter: the edge travels with
        the letters, by each one's own shift. The light first, the letters over it (emph_glow)."""
        soft = self._fade(fm)
        shifts = self.emph_shifts(emph, txt, font, fm)

        def pen_at(i):
            if edge is None:
                return sung

            if edge == float("-inf"):
                return None

            # A gradient pen is a new picture (a texture upload) every frame: only for a
            # letter whose ink the edge is crossing.
            at, (ch, dx, *_rest) = edge + shifts[i], emph.parts[i]
            left, right = self.ink_of(ch, font, fm)

            if not rtl and px + dx + left - INK_SOFT >= at + soft:
                return None

            if not rtl and px + dx + right + INK_SOFT <= at - soft:
                return sung

            return sung_grad(at, soft, sung, clear, rtl)

        if halo:
            tint = (self.v.glow_colour(ln)
                    if hasattr(self.v, "glow_colour") else None)

            self.emph_glow(p, emph, QPointF(px, gy), font, fm, rise, fade, edge, soft, shifts,
                           tint)

        p.save()
        p.setOpacity(fade)
        self.place_word(p, QPointF(px, gy), txt, rise, fm, grow, px + w * 0.5,
                        gy - fm.ascent() * 0.35 - rise, emph, pen_at)
        p.restore()

    def _spun_word(self, p, txt: str, px: float, gy: float, cx: float, cy: float, rise: float,
                   grow: float, frac: float, pen, fade: float, alpha: float) -> None:
        """Word spin: the word being sung, its own ink (spin_frag cut it out of the line) and
        the fill, turned about its middle (caller has saved the painter)."""
        if rise:
            p.translate(0.0, -rise)

        p.translate(cx, cy)
        p.scale(grow, grow)
        p.rotate(360.0 * self.v.spin * frac)
        p.translate(-cx, -cy)
        p.setPen(TEXT)
        p.setOpacity(alpha)
        p.drawText(QPointF(px, gy), txt)
        p.setPen(pen)
        p.setOpacity(fade)
        p.drawText(QPointF(px, gy), txt)

    def _sung_roman(self, p, ln, rrows, rfm, fm: QFontMetricsF, lead: float, ox: float,
                    ry: float, pos: float, act: float, gone: dict, sung, clear) -> None:
        """The romanisation rows filled; `ry` is where the line's next own row would have its
        baseline, `lead` the room its readings take, as in draw_base."""
        rfont = self.v.roman_font(ln)

        p.setFont(rfont)

        rruh, rruby, rrufm = self.v.roman_band(rrows)

        ry += (fm.height() * 0.10 - fm.ascent() - lead + rfm.ascent()
               + self.v.ruby_lead(rruh, rruby))

        for rr_i, row in enumerate(rrows):
            sweep = self.sweep_of(row, ox, pos, rfm)
            rtl = row_rtl(row)

            for rf_i, (x, w, txt, s, e) in enumerate(row):
                if s is None or e is None:
                    continue

                flew, left, big = gone.get((True, rr_i, rf_i), STAYING)
                fade = act if left is None else left

                if fade <= 0.01:
                    continue

                frac = 1.0 if pos >= e else (0.0 if pos <= s else (pos - s) / max(1e-6, e - s))
                px = ox + x

                if not self.fill_shows(sweep, px, w, frac, rfm):
                    continue

                p.setPen(self.fill_pen(sweep, sung, clear, px, w, frac, rfm, rtl))
                p.setOpacity(fade * 0.85)
                self.lifted_word(p, QPointF(px, ry), txt, flew, rfm, big,
                                 px + w * 0.5, ry - rfm.ascent() * 0.35 - flew)

            if rr_i < len(rruby):
                self.roman_reads(p, ln, row, rruby, rr_i, ox, ry, rfm, rruh, rrufm, gone, act,
                                 (sweep, sung, clear, pos))
                p.setFont(rfont)

            ry += rfm.height() * 1.04 + rruh


class Snap(Flow):
    """The stack again, with the fill switched off.

    A word does not fill in as it is held -- it takes the sung colour whole at
    the moment it starts. Everything else about the stack is inherited: the
    blur, the focus band, the pop and the rise, the troll knobs.
    """

    name = "snap"
    snap = True
