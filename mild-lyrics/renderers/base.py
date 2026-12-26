"""Renderer: the contract every way of drawing the column keeps, and what they all share
(kept word pictures, the credits, the focus line)."""

from __future__ import annotations

import math
import random
from collections import OrderedDict

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPen, QPixmap, QTextLayout,
    QTransform,
)

from drawing import reduce_motion as RM
from .common import (
    _gl_grad, _gl_scaled, _Hand, _row_of, _rows_snap, _smooth, _WIN, _wipe_of, adv,
    blit, blit_faded, FACE_GAP, face_spot, font_key, mono, RISE_LEAD, RISE_TIME, row_rtl, STAYING,
    whole_find, WIPE_SPLIT, word_box,
)

WORD_CACHE_BYTES = 8 * 2**20    # of kept word pictures, at 1x


def _grow_about(p, grow: float, cx: float, cy: float) -> None:
    """Scale the painter about a point (caller has saved)."""
    p.translate(cx, cy)
    p.scale(grow, grow)
    p.translate(-cx, -cy)


INK_SOFT = 2.0      # px a letter's soft edge reaches past its ink
HALO_STEP = 2.0     # px of each strip a halo is faded out in, across the fill's edge


class Renderer:
    """The contract. See the module docstring for what has to be left behind."""

    name = ""
    scrolls = True
    snap = False
    few = False         # only the sung line and its neighbours are ever on screen
    SCALE_EPS = 5e-4

    def __init__(self, view) -> None:
        self.v = view
        self._words: OrderedDict = OrderedDict()
        self._words_bytes = 0
        self._lights: dict = {}     # credits_light: {whose: (how bright, when)}

    def rest(self) -> None:
        """The lyrics page is out of sight (Home, the mini player): let go of
        drawn pictures, drawn again when next wanted. Layout and animation
        state stay, so coming back does not jump."""
        self._words.clear()

        self._words_bytes = 0

    FLIP = 0.18         # the flip-out after the word, at speed 1, seconds
    FLIP_SHRINK = 0.14  # the shrink when there is no sung length to use

    def float_span(self) -> float:
        """How long the flip-out lasts, from the word's end to gone."""
        return self.FLIP / max(0.25, self.v.float_up)

    def float_of(self, at, pos: float, end=None, unit=None):
        """(lift, opacity left, scale) of a word sung from `at` to `end`, or
        None before `at`; song clock. Shrinks in place over its own length,
        then flips upside down, growing, rising and fading (Spicy's flip)."""
        if at is None or pos <= at:
            return None

        if end is None or end <= at:
            end = at + self.FLIP_SHRINK / max(0.25, self.v.float_up)

        if pos < end:
            return (0.0, 1.0, 1.0 - (pos - at) / (end - at))

        u = min(1.0, (pos - end) / self.float_span())

        if unit is None:
            unit = self.v.lyric_fm(False).height()

        return (unit * 3.0 * u ** 1.3, 1.0 if u <= 0.0 else 0.6 * (1.0 - u),
                -2.2 * u ** 1.2)

    def float_gone(self, end, pos: float) -> float | None:
        """Seconds a line's last flight still has to run after its `end`, or
        None if it has none (0 once it is over)."""
        if end is None or getattr(self.v, "float_up", 0.0) <= 0:
            return None

        k = max(0.25, self.v.float_up)

        return max(0.0, end + (self.FLIP_SHRINK + self.FLIP) / k - pos)

    def rest_top(self, i: int) -> float | None:
        """Where line `i`'s top will SETTLE on screen, for a renderer whose
        lines travel on their own -- springs, tweens -- so that something
        kept level with a line (the review sidebar) can aim at where it is
        going instead of copying every overshoot on the way. None means
        line_rects less the scroll is already the answer."""
        return None

    def paint(self, p, x0: float, width: float, H: int) -> None:
        raise NotImplementedError

    def inks(self) -> list | None:
        """Where to put what word_ink.py makes of each word drawn, or None: nobody asked."""
        return getattr(self.v, "word_ink", None)

    @staticmethod
    def scale_about(p, s: float, x0: float, width: float,
                    y: float, h: float) -> None:
        """Put the painter under a line's scale, about its middle (caller has saved)."""
        _grow_about(p, s, x0 + width * 0.5, y + h * 0.5)

    @staticmethod
    def words_of(row):
        """A wrapped row's fragments grouped into words, [[(index, fragment),
        ...]]: a word ends at a trailing space or a trailing hyphen."""
        out, run = [], []
        rtl = row_rtl(row)

        for k, frag in enumerate(row):
            run.append((k, frag))

            txt = frag[2]

            if ((txt.startswith(" ") if rtl else txt.endswith(" "))
                    or txt.rstrip().endswith(("-", "\u2010", "\u2011"))):
                out.append(run)

                run = []

        if run:
            out.append(run)

        return out

    @staticmethod
    def span_of(run):
        """When a word starts and stops, out of the syllables that spell it."""
        starts = [f[3] for _k, f in run if f[3] is not None]
        ends = [f[4] for _k, f in run if f[4] is not None]

        return (min(starts) if starts else None, max(ends) if ends else None)

    @staticmethod
    def voiced_of(run):
        """How long the word was sung: its fragments' lengths added up, holes
        left out."""
        got = [f[4] - f[3] for _k, f in run
               if f[3] is not None and f[4] is not None and f[4] > f[3]]

        return sum(got) if got else None

    def rise_plan(self, rows) -> list:
        """When every inked fragment of the line sets off, as (row, index,
        start), held to reading order. See renderers.md, "the rise
        schedule"."""
        plan, last = [], None

        for r_i, row in enumerate(rows):
            for f_i, (_x, _w, txt, s, _e) in enumerate(row):
                if s is None or not txt.strip():
                    continue

                last = s if last is None else max(s, last)

                plan.append((r_i, f_i, last - RISE_LEAD))

        return plan

    def lifted_word(self, p, at, txt: str, lift: float, fm: QFontMetricsF,
                    grow: float = 1.0, cx: float = 0.0, cy: float = 0.0,
                    exact: bool = False, fade=None) -> None:
        """drawText for a word between two pixel rows: drawn into a small
        picture at a whole pixel, then blitted at its true height (`grow` is
        the pop). `fade` (xa, xb): faded out from xa to xb, as blit_faded."""
        y = at.y() - lift
        dpr = self.v.devicePixelRatioF() or 1.0
        # Whether it lands on a screen row: a gliding line carries its fraction
        # in the painter's translation, and under a scale it never does (Amll's
        # arriving line), so those words are drawn as pictures.
        t = p.transform()
        shift = not t.isScaling()           # t.type() in _SHIFTS; see blit
        dy = t.dy() if shift else 0.0
        on_row = (shift
                  and abs((y + dy) * dpr - round((y + dy) * dpr)) < 0.02)

        # Faded text goes through the word's picture: drawn straight, each
        # glyph is blended at the painter's opacity on its own, and where two
        # glyphs' edges touch the ink adds up to a brighter seam ("rt").
        if (fade is None and grow == 1.0 and on_row and not exact
                and p.opacity() >= 0.999
                and (dpr == 1.0 or not _gl_scaled(p)) and not _gl_grad(p)):
            row = round((y + dy) * dpr) / dpr

            if dy == round(dy):
                p.drawText(QPointF(at.x(), row - dy), txt)
                return

            # Qt's GL engine sets text a pixel high under a translate of 0 to
            # 0.5px, so a settling letter hopped up for the frames it landed
            # on a row. Drawn with the fraction taken off the painter instead.
            p.setTransform(QTransform.fromTranslate(t.dx(), 0.0))
            p.drawText(QPointF(at.x(), row), txt)
            p.setTransform(t)
            return

        # `exact`: a letter of a held word pushed sideways is a picture every
        # frame carrying the fraction (Qt places glyphs in quarter pixels);
        # nothing else is. On Windows, where that smears a popping letter, the
        # glyph takes the nearest quarter pixel and the picture only the rest,
        # an eighth at most (renderers.md, 2026-12-24).
        rest_x = 0.0

        if exact and _WIN:
            q = round(at.x() * dpr * 4.0) / (4.0 * dpr)
            rest_x, at = at.x() - q, QPointF(q, at.y())
            exact = False

        ox, oy, pw, ph = word_box(at.x(), at.y(), txt, p.font(), fm, dpr, exact)

        if pw <= 0 or ph <= 0:
            p.drawText(QPointF(at.x(), y), txt)
            return

        wipe = _wipe_of(p.pen()) if WIPE_SPLIT and fade is None else None

        if wipe is not None:
            self._wipe_word(p, at, txt, ox, oy, pw, ph, dpr, wipe, lift, grow, cx, cy, rest_x)
            return

        pm = self._word_picture(p, at, txt, ox, oy, pw, ph, dpr)

        p.save()
        if grow != 1.0:
            _grow_about(p, grow, cx, cy)

        if fade is None:
            blit(p, QPointF(ox + rest_x, oy - lift), pm)
        else:
            blit_faded(p, QPointF(ox + rest_x, oy - lift), pm, *fade)

        p.restore()

    def _wipe_word(self, p, at, txt, ox, oy, pw, ph, dpr, wipe, lift, grow, cx, cy, rest_x) -> None:
        """lifted_word under a sung_grad pen (see WIPE_SPLIT), from two kept pictures: the
        gradient's fainter colour whole, then the stronger faded out from its own end to the
        other. Coordinates as the gradient's: the painter's, before `grow`."""
        xa, ca, xb, cb = wipe

        if ca.alphaF() < cb.alphaF():
            xa, ca, xb, cb = xb, cb, xa, ca

        pen = p.pen()
        width = pen.widthF()
        tgt = QPointF(ox + rest_x, oy - lift)
        x = tgt.x() - ox            # the picture is drawn at ox; it lands at tgt

        p.save()
        if grow != 1.0:
            _grow_about(p, grow, cx, cy)

        if cb.alphaF() > 0.002:
            p.setPen(QPen(cb, width))
            blit(p, tgt, self._word_picture(p, at, txt, ox, oy, pw, ph, dpr))

        p.setPen(QPen(ca, width))
        blit_faded(p, tgt, self._word_picture(p, at, txt, ox, oy, pw, ph, dpr), xa + x, xb + x)
        p.restore()
        p.setPen(pen)

    def grad_text(self, p, at: QPointF, txt: str) -> None:
        """drawText, except where _gl_scaled: then the same word as a CPU
        picture put in its place."""
        if not _gl_scaled(p) and not _gl_grad(p):
            p.drawText(at, txt)
            return

        fm = QFontMetricsF(p.font())
        dpr = self.v.devicePixelRatioF() or 1.0
        ox, oy, pw, ph = word_box(at.x(), at.y(), txt, p.font(), fm, dpr)

        if pw <= 0 or ph <= 0:
            return

        blit(p, QPointF(ox, oy), self._word_picture(p, at, txt, ox, oy,
                                                     pw, ph, dpr))

    def _word_picture(self, p, at, txt: str, ox: float, oy: float,
                      pw: int, ph: int, dpr: float) -> QPixmap:
        """lifted_word's picture of `txt`, kept between frames by text, font, pen and
        sub-pixel offset (gradient pens never). Where the font sets on rows, that is the
        row and the sideways offset in 64ths of a pixel, Qt's own step, drawn at exactly
        that place."""
        pen = p.pen()
        key = None
        row = None

        if pen.brush().style() == Qt.BrushStyle.SolidPattern:
            font = p.font()
            row = _row_of(at.y() - oy, font, dpr)

            if row is not None:
                xq = round((at.x() - ox) * dpr * 64.0)
                at = QPointF(ox + xq / (64.0 * dpr), oy + row / dpr)

            key = (txt, font_key(font), pen.color().getRgbF(), pen.widthF(),
                   at.x() - ox if row is None else ("q", xq),
                   at.y() - oy if row is None else ("row", row),
                   pw, ph, dpr)
            pm = self._words.get(key)

            if pm is not None:
                self._words.move_to_end(key)
                return pm

        pm = QPixmap(pw, ph)

        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        pp = QPainter(pm)

        pp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        pp.translate(-ox, -oy)
        pp.setFont(p.font())
        pp.setPen(pen)
        pp.drawText(at, txt)
        pp.end()
        if key is not None:
            self._words[key] = pm

            self._words_bytes += pw * ph * 4
            while (self._words_bytes > WORD_CACHE_BYTES * max(1.0, dpr * dpr)
                   and len(self._words) > 1):
                _k, old = self._words.popitem(last=False)

                self._words_bytes -= old.width() * old.height() * 4

        return pm

    def warm_word(self, font: QFont, colour: QColor, x: float, txt: str,
                  fm: QFontMetricsF, dpr: float) -> bool:
        """Make the picture lifted_word will want for `txt` at `x`, unlifted
        and unscaled, in `font` and a plain `colour` pen, ahead of need;
        True if one was made. Only where the font sets on rows: there
        (_top_of, _row_of) the picture is the same at any height, so a line
        can be drawn before it is where it will be drawn."""
        if not _rows_snap(font, dpr):
            return False

        ox, oy, pw, ph = word_box(x, 0.0, txt, font, fm, dpr)

        if pw <= 0 or ph <= 0:
            return False

        had = self._words_bytes, len(self._words)

        self._word_picture(_Hand(font, QPen(colour)), QPointF(x, 0.0), txt, ox, oy, pw, ph, dpr)
        return (self._words_bytes, len(self._words)) != had

    _SHAPED: dict = {}      # shaped_offsets, of every text and face
    _UNITS: dict = {}       # shaped_units

    @classmethod
    def shaped_units(cls, txt: str, font: QFont, fm: QFontMetricsF) -> tuple:
        """`txt` cut where the font lets it be: ((piece, x), ...), ligatures
        kept whole."""
        key = (txt, font_key(font))
        hit = cls._UNITS.get(key)

        if hit is not None:
            return hit

        starts = {0}

        try:
            lay = QTextLayout(txt, font)

            lay.beginLayout()

            line = lay.createLine()

            if line.isValid():
                line.setLineWidth(1e6)

            lay.endLayout()

            fl = QTextLayout.GlyphRunRetrievalFlag
            want = fl(fl.RetrieveGlyphIndexes.value
                      | fl.RetrieveGlyphPositions.value
                      | fl.RetrieveStringIndexes.value)
            got = {}
            runs = lay.glyphRuns(-1, -1, want)

            if len(runs) > 1:
                # A word in more than one font (a fallback glyph) comes back
                # with its string indexes all 0, so each character is asked
                # on its own (Qt counts UTF-16). One that lands where the one
                # before it did is inside its cluster: a ligature.
                u16, last = 0, None

                for i, ch in enumerate(txt):
                    n = 2 if ord(ch) > 0xFFFF else 1
                    xs = [pt.x() for r in lay.glyphRuns(u16, n, want)
                          for pt in r.positions()]

                    if xs and (last is None or min(xs) != last):
                        got[i] = last = min(xs)

                    u16 += n

                runs = ()

            for run in runs:
                for si, pt in zip(run.stringIndexes(), run.positions()):
                    got[si] = min(got.get(si, pt.x()), pt.x())

            if got:
                starts = set(got) | {0}
        except Exception:
            got = {}

        offs = cls.shaped_offsets(txt, font, fm)
        out, at = [], 0

        for g in amll.Amll.graphemes(txt):
            if at in starts or not out:
                out.append([g, got.get(at, offs[at] if at < len(offs) else 0.0)])
            else:
                out[-1][0] += g

            at += len(g)

        hit = tuple((p, x) for p, x in out)

        if len(cls._UNITS) > 4096:
            cls._UNITS.clear()

        cls._UNITS[key] = hit

        return hit

    @classmethod
    def shaped_offsets(cls, txt: str, font: QFont, fm: QFontMetricsF) -> tuple:
        """Where a drawText of `txt` actually puts each character (kerning
        included), cached per text and face; prefix widths as fallback."""
        key = (txt, font_key(font))
        hit = cls._SHAPED.get(key)

        if hit is None:
            hit = tuple(fm.horizontalAdvance(txt[:j]) for j in range(len(txt)))

            try:
                lay = QTextLayout(txt, font)

                lay.beginLayout()

                line = lay.createLine()

                if line.isValid():
                    line.setLineWidth(1e6)

                lay.endLayout()

                xs = sorted(pt.x() for run in lay.glyphRuns()
                            for pt in run.positions())

                if len(xs) == len(txt):
                    hit = tuple(xs)
            except Exception:
                pass

            if len(cls._SHAPED) > 4096:
                cls._SHAPED.clear()

            cls._SHAPED[key] = hit

        return hit

    def place_word(self, p, at, txt: str, lift: float, fm: QFontMetricsF,
                   grow: float = 1.0, cx: float = 0.0, cy: float = 0.0,
                   emph=None, pen_at=None) -> None:
        """A fragment drawn as one word or as separate characters, the same way
        in the unsung and sung layers."""
        if emph is None:
            self.lifted_word(p, at, txt, lift, fm, grow, cx, cy)
            return

        if p.opacity() < 0.999 and self._faded_word(p, at, txt, lift, fm, grow, cx, cy,
                                                    emph, pen_at):
            return

        # A letter at a time, each in the slot emph_plan gave it, at its own
        # height and its own size about its own middle -- AMLL's per-letter
        # emphasis. `grow` is the whole word's (a troll's flight), so it goes
        # on the painter first and the letters move inside it.
        p.save()
        if grow != 1.0:
            _grow_about(p, grow, cx, cy)

        # Placed exactly only while a letter is really off its rest place or
        # size: standing where the word put it, it is drawn as the word would
        # draw it, so a word starting or ending its emphasis does not change
        # by a pixel (the kern checks hold it to that).
        units = self.shaped_units(txt.strip(), p.font(), fm)
        rest = ([ux for _u, ux in units] if len(units) == len(emph.parts)
                else None)

        for i, (ch, dx, up, scale, _lit) in enumerate(emph.parts):
            if pen_at is not None:
                pen = pen_at(i)

                if pen is None:         # none of it sung yet
                    continue

                p.setPen(pen)

            x = at.x() + dx
            rise = lift + up
            moved = (scale != 1.0 or rest is None
                     or abs(dx - rest[i]) > 0.01)

            self.lifted_word(p, QPointF(x, at.y()), ch, rise, fm, scale,
                             x + adv(fm, ch) * 0.5,
                             at.y() - fm.ascent() * 0.35 - rise, exact=moved)

        p.restore()

    def _faded_word(self, p, at, txt, lift, fm, grow, cx, cy, emph, pen_at) -> bool:
        """A faded held word: its letters drawn solid into one picture, then
        faded as one, so letters that touch do not add up where they meet."""
        dpr = self.v.devicePixelRatioF() or 1.0
        t = p.transform()
        h = fm.height()
        m = h * 0.6                     # room for the rise, the grow and the glyphs' overhang
        # Sized to the letters' planned places, not the word at rest: a long
        # word spreads past 0.6em and lost its end letters to the edge.
        x0, x1, up = 0.0, adv(fm, txt), 0.0

        for ch, dx, u, sc, _lit in emph.parts:
            w = adv(fm, ch)
            x0 = min(x0, dx - w * (sc - 1.0) * 0.5)
            x1 = max(x1, dx + w * (1.0 + (sc - 1.0) * 0.5))
            up = max(up, u)

        local = QRectF(at.x() + x0 - m, at.y() - fm.ascent() - lift - up - m,
                       x1 - x0 + 2 * m, h + 2 * m + abs(lift) + up)

        if grow != 1.0:
            local = (QTransform.fromTranslate(cx, cy).scale(grow, grow)
                     .translate(-cx, -cy).mapRect(local))

        box = t.mapRect(local)
        ox = math.floor(box.x() * dpr) / dpr
        oy = math.floor(box.y() * dpr) / dpr
        pw = int(math.ceil((box.right() - ox) * dpr)) + 2
        ph = int(math.ceil((box.bottom() - oy) * dpr)) + 2

        if pw <= 0 or ph <= 0 or pw * ph > 4_000_000:
            return False

        pm = QPixmap(pw, ph)

        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)

        pp = QPainter(pm)

        pp.setRenderHints(p.renderHints())
        pp.setTransform(t * QTransform.fromTranslate(-ox, -oy))
        pp.setFont(p.font())
        pp.setPen(p.pen())
        self.place_word(pp, at, txt, lift, fm, grow, cx, cy, emph, pen_at)
        pp.end()
        p.save()
        p.setTransform(QTransform())
        blit(p, QPointF(ox, oy), pm)
        p.restore()
        return True

    def swell_of(self, s, e, pos: float, act: float) -> float:
        """How far into its swell a syllable is (0..1), on its own clock, only
        when held at least `pop_min`; shared by the pop and the glow."""
        if s is None or e is None or act <= 0.01 or not s <= pos < e:
            return 0.0

        bar = float(getattr(self.v, "pop_min", 0.0) or 0.0)
        gate = 1.0 if bar <= 0 else min(1.0, (e - s - bar) / 0.2)

        if gate <= 0:
            return 0.0

        return math.sin(math.pi * (pos - s) / max(1e-6, e - s)) * act * gate

    def pop_of(self, s, e, pos: float, act: float,
               fm: QFontMetricsF) -> tuple:
        """(grow, lift in pixels) of a syllable's pop this frame.

        Asked by every layer that draws the syllable -- the un-sung text, the
        fill and the glow -- because a layer that leaves the pop out is a
        second copy of the word sitting still under the one that swells.
        """
        pop = float(RM.value(self.v, "pop") or 0.0)
        k = self.swell_of(s, e, pos, act) if pop > 0 else 0.0

        if k <= 0:
            return 1.0, 0.0

        return 1.0 + k * pop * 0.035, k * pop * fm.height() * 0.055

    def long_glow(self, p, txt: str, font: QFont, fm: QFontMetricsF,
                  at: QPointF, s, e, pos: float, act: float, lift: float,
                  grow: float, fade: float, ln: dict | None = None) -> None:
        """Glow long words: a halo behind a syllable only while it swells.

        The same syllables the pop picks, lit on the same curve, so with
        `pop_glow` up and `glow` at 0 the light is on the held notes and
        nowhere else.
        """
        amount = float(getattr(self.v, "pop_glow", 0.0) or 0.0)
        core = txt.strip()

        if amount <= 0 or not core:
            return

        k = self.swell_of(s, e, pos, act)

        if k <= 0.004:
            return

        held = min(1.0, max(0.0, (e - s - 0.18) / 1.1))
        radius, strength = flow.Flow.glow_of(core, fm, max(0.35, held))

        p.setOpacity(min(1.0, fade * (0.35 + 0.65 * strength)
                         * k ** 0.7 * amount))
        self._put_halo(p, txt, core, font, fm, at.x(), at.y(), lift, radius,
                       grow * (1.0 + 0.25 * k), ln)
        p.setOpacity(1.0)

    def sung_halo(self, p, txt: str, font: QFont, fm: QFontMetricsF, px: float, ry: float,
                  s: float, e: float, pos: float, act: float, lift: float,
                  grow: float, ln: dict | None) -> None:
        """Glow: the halo behind the syllable being sung, in the Glow colour; swells with it
        and shimmers, wider and stronger the longer it is held."""
        k = float(getattr(self.v, "glow_scale", 0.0) or 0.0)
        core = txt.strip()

        if k <= 0 or act <= 0.01 or not core or not s <= pos < e:
            return

        held = min(1.0, max(0.0, (e - s - 0.18) / 1.1))

        if held <= 0.02:
            return

        radius, strength = flow.Flow.glow_of(core, fm, held)
        swell = math.sin(math.pi * ((pos - s) / max(1e-6, e - s))) ** 0.7
        shimmer = 0.86 + 0.14 * math.sin(mono() * 6.5 + s * 4.0)
        was = p.opacity()

        p.setOpacity(min(1.0, act * (0.16 + 0.66 * strength) * swell
                         * shimmer * k))
        self._put_halo(p, txt, core, font, fm, px, ry, lift, radius,
                       (1.0 + 0.38 * swell * strength) * grow, ln)
        p.setOpacity(was)

    def _put_halo(self, p, txt: str, core: str, font: QFont, fm: QFontMetricsF, x: float,
                  y: float, lift: float, radius: int, grow: float, ln: dict | None) -> None:
        """The blurred picture of `core` (`txt` less its spaces) behind the word whose
        baseline starts at (x, y), lifted, scaled by `grow` about its own middle."""
        gp = self._glow_in(self.v.glow_pixmap(core, font, radius), ln)
        gw, gh = gp.width(), gp.height()
        pad = radius * 3
        cx = x + adv(fm, txt[:len(txt) - len(txt.lstrip())]) - pad + gw / 2
        cy = y - fm.ascent() - pad + gh / 2 - lift

        blit(p, QRectF(cx - gw * grow / 2, cy - gh * grow / 2, gw * grow, gh * grow),
             gp, QRectF(gp.rect()))

    def emph_shifts(self, emph, txt: str, font: QFont,
                    fm: QFontMetricsF) -> list:
        """How far each letter of a held fragment stands from where it sits
        at rest -- the spread, which the fill edge and its light have to be
        carried along by. See the held-word branch of _paint_line_at."""
        units = self.shaped_units(txt.strip(), font, fm)

        if len(units) != len(emph.parts):
            return [0.0] * len(emph.parts)

        return [c[1] - ux for c, (_u, ux) in zip(emph.parts, units)]

    _INKS: dict = {}

    def ink_of(self, ch: str, font: QFont, fm: QFontMetricsF) -> tuple[float, float]:
        """Where a letter's ink starts and ends, from where it is drawn. Kept."""
        key = (font_key(font), ch)
        got = self._INKS.get(key)

        if got is None:
            if len(self._INKS) > 4096:
                self._INKS.clear()

            box = fm.tightBoundingRect(ch)
            got = self._INKS[key] = box.left(), box.right()

        return got

    def _halo_cut(self, p, gp: QPixmap, box: QRectF, edge: float, soft: float) -> bool:
        """The halo `gp` in `box`, faded out across `edge` as _masked has it, in strips of the kept
        picture: no new one (a texture upload) a frame. False where they cannot go as one call."""
        fl, k = flow.Flow, box.width() / max(1, gp.width())

        p.save()

        try:
            p.setTransform(QTransform(k, 0.0, 0.0, box.height() / gp.height(), box.x(), box.y()), True)

            gl = fl._glow_gl(p, gp)

            if gl is None:
                return False

            o, w, h = p.opacity(), float(gp.width()), float(gp.height())
            mid, half = (edge - box.left()) / k, max(0.5, soft / k)
            lo, hi = max(0.0, mid - half), min(w, mid + half)
            strips = [(0.0, lo, 0.0, h, o)] if lo > 0.0 else []
            n = max(1, math.ceil((hi - lo) * k / HALO_STEP))

            for i in range(n):
                a, b = lo + (hi - lo) * i / n, lo + (hi - lo) * (i + 1) / n
                seen = o * min(1.0, max(0.0, (mid + half - (a + b) * 0.5) / (2.0 * half)))

                if b > a and seen > 0.001:
                    strips.append((a, b, 0.0, h, seen))

            frags: list = []

            fl._glow_frags(frags, p.transform(), gl[0], QPointF(0.0, 0.0), strips)
            fl._glow_draw(p, gp, frags, gl[1])

            return True
        finally:
            p.restore()

    def emph_glow(self, p, emph, at, font: QFont, fm: QFontMetricsF,
                  lift: float, fade: float, edge: float | None = None,
                  soft: float = 0.0, shifts=None,
                  tint: QColor | None = None) -> None:
        """The light behind each character of a held word, masked at the fill
        `edge`."""
        # The light spills past the edge across `soft`, and is added (Plus)
        # before the letters so their ink covers it; in the line's glow colour
        # (`tint`), sized by HALO_SIZE / HALO_SCALE.
        p.save()
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        for i, (ch, dx, up, scale, lit) in enumerate(emph):
            x = at.x() + dx
            edge_i = (edge if edge is None or shifts is None
                      else edge + shifts[i])

            if edge_i is not None and edge_i + soft <= x:
                continue

            radius = max(1, round(self.glow_of(ch, fm, emph.held)[0]
                                  * self.HALO_SIZE * 0.5))
            pad = radius * 3
            gw = adv(fm, ch) + pad * 2
            box_l = x - pad + gw / 2 - gw * scale / 2
            box_r = box_l + gw * scale
            straddles = edge_i is not None and edge_i - soft < box_r

            if straddles:
                # The word's own level spills onto the letter the edge is
                # reaching, handed back to the letter's own as the edge moves
                # on past it. Switched at once, it was a flash and a drop on
                # every letter in turn.
                hand = max(0.0, min(1.0, (box_r + soft - edge_i)
                                    / max(1e-6, 2.0 * soft)))

                lit += (max(lit, emph.lit) - lit) * hand

            if lit <= 0.004:
                continue

            gp = self.v.glow_pixmap(ch, font, radius)

            if tint is not None:
                gp = self._tinted(gp, tint)

            gw, gh = gp.width(), gp.height()
            ccx = x - pad + gw / 2
            ccy = at.y() - fm.ascent() - pad + gh / 2 - lift - up
            box = QRectF(ccx - gw * scale / 2, ccy - gh * scale / 2,
                         gw * scale, gh * scale)

            if straddles:
                if edge_i + soft <= box.left():
                    continue

            p.setOpacity(min(1.0, fade * lit * self.HALO_SCALE))

            if straddles:
                if self._halo_cut(p, gp, box, edge_i, soft):
                    continue

                gp = self._masked(gp, box, edge_i, soft)

            blit(p, box, gp, QRectF(gp.rect()))

        p.restore()
        p.setOpacity(1.0)

    _TINTS: "OrderedDict" = None
    TINT_BYTES = 16 << 20       # Memory use sets it to the glow budget
    _tint_bytes = 0

    def _glow_in(self, gp: QPixmap, ln: dict | None) -> QPixmap:
        """A flat-white glow in the colour the Glow colour setting asks for."""
        tint = getattr(self.v, "glow_tint_of", lambda _ln: None)(ln)

        return gp if tint is None else self._tinted(gp, tint)

    @classmethod
    def _tinted(cls, gp: QPixmap, tint: QColor) -> QPixmap:
        """The white glow picture `gp` in `tint`, kept: a handful of letters
        a frame, the same few frame after frame."""
        if cls._TINTS is None:
            cls._TINTS = OrderedDict()

        key = (gp.cacheKey(), tint.rgba())
        hit = cls._TINTS.get(key)

        if hit is not None:
            cls._TINTS.move_to_end(key)
            return hit

        out = QPixmap(gp.size())

        # At the picture's own scale. Braccato's halos are drawn at the
        # screen's (1.25x on a laptop): a 1x copy held the halo at 80% and was
        # shown 1.25x, the right size but resampled twice, and Braccato now
        # cuts the tinted copy to the lit part, which needs its true scale.
        out.setDevicePixelRatio(gp.devicePixelRatio())
        out.fill(Qt.GlobalColor.transparent)

        q = QPainter(out)

        q.drawPixmap(0, 0, gp)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        q.fillRect(out.rect(), tint)
        q.end()

        cls._TINTS[key] = out

        cls._tint_bytes += out.width() * out.height() * 4
        while len(cls._TINTS) > 1 and (len(cls._TINTS) > 256
                                       or cls._tint_bytes > cls.TINT_BYTES):
            _k, old = cls._TINTS.popitem(last=False)

            cls._tint_bytes -= old.width() * old.height() * 4

        return out

    @classmethod
    def drop_tints(cls) -> None:
        if cls._TINTS:
            cls._TINTS.clear()

        cls._tint_bytes = 0

    @staticmethod
    def _masked(gp: QPixmap, box: QRectF, edge: float,
                soft: float) -> QPixmap:
        """`gp` faded out to the right of `edge`, across `soft` either side,
        where `box` is where it will be put. Only the one letter the fill is
        crossing comes through here, so it is a copy a frame for that one."""
        out = QPixmap(gp.size())

        out.fill(Qt.GlobalColor.transparent)

        q = QPainter(out)

        q.drawPixmap(0, 0, gp)
        q.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)

        per = gp.width() / max(1e-6, box.width())
        mid = (edge - box.left()) * per
        half = max(0.5, soft * per)
        g = QLinearGradient(mid - half, 0.0, mid + half, 0.0)

        g.setColorAt(0.0, QColor(255, 255, 255, 255))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        q.fillRect(out.rect(), QBrush(g))
        q.end()
        return out

    def fill_edge(self, sweep, px: float, w: float, frac: float,
                  rtl: bool = False):
        """Where the fill has got to in a fragment, as fill_pen reads it: None
        for all of it, -inf for none of it."""
        if frac >= 1.0 or rtl:
            return None

        if frac > 0.0:
            return px + w * frac

        ed = sweep.near(px, w) if sweep is not None else None

        return float("-inf") if ed is None else ed

    def on_grid(self, dy: float) -> float:
        """A vertical distance rounded onto the pixel grid, for where a rise
        ends."""
        dpr = self.v.devicePixelRatioF()

        return round(dy * dpr) / dpr if dpr > 0 else round(dy)

    def frag_lifts(self, rows, full: float, pos: float) -> list:
        """How far each fragment has lifted in pixels, one dict per row, held
        below the one in front; the destination snapped to the grid, the
        travel not."""
        full = self.on_grid(full)
        out = [{} for _ in rows]
        cap = 1.0

        for r_i, f_i, off in self.rise_plan(rows):
            cap = k = min(cap, _smooth((pos - off) / RISE_TIME))
            lift = k * full

            if lift > 0.01:
                out[r_i][f_i] = lift

        return out

    def _paint_dots(self, p, ln, fm, ox, y, pos, act, alpha, width,
                    align: str | None = None, flights=None) -> None:
        """The instrumental break's three filling dots. `align` for renderers
        that set their own; `flights` from Flow.dot_flights."""
        r = fm.height() * 0.19
        gap = r * 3.4
        span = max(1e-6, ln["end"] - ln["start"])
        t = max(0.0, min(1.0, (pos - ln["start"]) / span))
        run = gap * 2
        slack = {"left": 0.0, "centre": (width - run) / 2, "right": width - run - r}
        cx = ox + r + slack[align or self.v.line_align(ln)]
        cy = y + fm.height() * 0.55
        now = mono()
        cue = max(0.0, (t - 0.88) / 0.12) if t > 0.88 else 0.0

        p.save()
        p.setPen(Qt.PenStyle.NoPen)

        e = self.v.beat_energy()

        for k in range(3):
            lift, left, big = (flights[k] if flights else None) or STAYING

            if left is not None and left <= 0.01:
                continue

            fill = max(0.0, min(1.0, t * 3 - k))

            if e > 0.004:
                breathe = 1.0 + 0.34 * e * act
            else:
                breathe = 1.0 + 0.10 * math.sin(now * 2.4 + k * 0.8) * act

            rad = r * (0.62 + 0.40 * fill + 0.25 * cue) * breathe * abs(big)
            a = alpha * (0.22 + 0.78 * fill) * (0.30 + 0.70 * act)

            if left is not None:
                a *= left

            p.setBrush(QColor(234, 234, 234, int(255 * max(0.0, min(1.0, a)))))
            p.drawEllipse(QPointF(cx + k * gap, cy - lift), rad, rad)

        p.restore()

    def animating(self) -> bool:
        """True while there is motion of the renderer's own still to draw.

        tick() stops repainting an idle window, and it cannot see motion that
        lives in here rather than in the scroll or the activations.
        """
        return False

    # ------------------------------------------------- Lost scrolling (hunt)
    # The view hunts by moving its own scroll, which only the renderers it
    # scrolls (Flow, Snap, Cards) draw by. A renderer that moves its own
    # column sets `hunts` and adds hunt_shift to where it puts it.
    hunts = False
    _hunt_shift = 0.0
    _hunt_pos = None
    _hunt_goal = None
    _hunt_at = None
    _hunt_speed = 0.0

    def hunt_shift(self, here: float, lo: float, hi: float, H: float) -> float:
        """Lost scrolling for a column this renderer moves itself: how far
        (px, down the column) to look away from `here`, the column position
        the window's anchor would show. While view.searching_now(), it
        travels between random places in [lo, hi] at the view's pace (as
        LyricsView.troll_search does); after, it eases back to 0 as the
        stack's scroll catches up."""
        v = self.v
        ask = getattr(v, "searching_now", None)
        hunting = bool(ask()) if ask is not None else False

        if not hunting:
            self._hunt_pos = self._hunt_goal = self._hunt_at = None
            shift = self._hunt_shift

            if abs(shift) < 0.5:
                self._hunt_shift = 0.0

                return 0.0

            per = getattr(v, "per_frame", None)
            k = per(0.12) if per is not None else 0.12
            self._hunt_shift = shift * (1.0 - k)

            return self._hunt_shift

        now = mono()
        at = self._hunt_at
        dt = min(0.05, now - at) if at is not None else 0.016
        self._hunt_at = now
        hi = max(hi, lo)
        cur = self._hunt_pos if self._hunt_pos is not None else here + self._hunt_shift
        goal = self._hunt_goal

        if goal is None or not lo <= goal <= hi:
            goal = self._hunt_leg(cur, lo, hi, H)

        step = self._hunt_speed * dt

        for _ in range(8):
            left = goal - cur

            if step < abs(left):
                break

            cur = goal
            step = max(0.0, step - abs(left))
            goal = self._hunt_leg(cur, lo, hi, H)

        left = goal - cur

        if left:
            cur += math.copysign(min(step, abs(left)), left)

        self._hunt_pos, self._hunt_goal = cur, goal
        self._hunt_shift = cur - here

        return self._hunt_shift

    def _hunt_leg(self, cur: float, lo: float, hi: float, H: float) -> float:
        """Somewhere else to look, and the pace (LyricsView._search_leg)."""
        mid = (lo + hi) / 2

        if random.random() < 0.75:
            a, b = (lo, mid) if cur > mid else (mid, hi)
        else:
            a, b = lo, hi

        k = max(0.0, float(getattr(self.v, "searching", 0.0) or 0.0))
        self._hunt_speed = max(1.0, H) * random.uniform(3.0, 7.0) * (0.75 + 0.25 * k)

        return random.uniform(a, b)

    def hunt_moving(self) -> bool:
        """Still easing back from a hunt (see animating)."""
        return self._hunt_shift != 0.0

    def wheel(self, dy: float) -> bool:
        """One wheel notch offered to the renderer first; True means taken.
        Default declines."""
        return False

    # ------------------------------------- two songs in one column (lyric_join)
    joins = True        # whether they can share this renderer's

    def joined(self):
        """The Join being drawn, or None."""
        return getattr(self.v, "join", None)

    def coming_in(self) -> tuple:
        """(which lines, how far) of the next song's lines while they fade in, or ((), 1.0)."""
        j = self.joined()

        if j is None or j.enter is None:
            return (), 1.0

        return frozenset(j.at_b), _smooth(j.enter)

    @staticmethod
    def faded(p, fade: float, draw) -> None:
        """draw(), with every opacity it sets scaled by `fade`.

        QPainter.setOpacity is absolute and the fill, glow and base each set
        their own, so the painter's own setter is shadowed for the call."""
        QPainter.setOpacity(p, fade)

        p.setOpacity = lambda a: QPainter.setOpacity(p, a * fade)
        p.faded_by = fade

        try:
            draw()
        finally:
            del p.setOpacity, p.faded_by
            QPainter.setOpacity(p, 1.0)

    def settled(self) -> bool:
        """Whether nothing is on its way out that leaving the column would cut short."""
        return True

    def take_lines(self, pairs: dict, n: int, lines: list) -> None:
        """The column's `n` lines are others (`lines`): what is kept by line number onto the new ones."""
        remap = getattr(self, "remap_lines", None)

        if remap is not None:
            remap(pairs, n)

    def split_off(self, pairs: dict, n: int, first: int, by: float, key, j) -> None:
        """The column goes back to one song's `n` lines (`pairs`: from the column's), of which
        `first` was the first, on a clock `by` seconds behind: they stay where they stand."""
        self.take_lines(pairs, n, self.v.lines)

        light = getattr(self, "_lights", {}).get(first > 0)
        self._lights = {} if light is None else {None: light}
        top = next((r[1] for r in j.rects if r[0] == first), None)

        if first and self.scrolls and top is not None:
            up = top - self.v.anchor()

            self.v.scroll -= up
            self.v.scroll_target -= up

    def release(self) -> None:
        """The resume button was pressed: follow the song again."""

    # ----------------------------------------------------------- the credits
    def credits_index(self):
        """Which line is the credit block, found rather than assumed, or None."""
        j = self.joined()

        for i in range(len(self.v.lines) - 1, -1, -1):
            ln = self.v.lines[i]

            if ln.get("credits") and (j is None or ln.get("_song") == j.part):
                return i

        return None

    CREDITS_BESIDE = 0.5    # how bright credits are beside another song's lines, of their own: as those at rest
    CREDITS_TURN = 0.35     # s they take to change

    def resting(self, i: int, mid: float) -> float:
        """How bright a line at rest is at line `i`'s place (its middle at `mid`), of the brightest."""
        return 1.0

    def credits_light(self, i: int, mid: float) -> float:
        """How bright the credits are: their own light, but in a column of two songs only while
        neither is sung there, else as the lines at rest around them."""
        j, was = self.joined(), getattr(self, "_lights", None)

        if j is None and not was:
            return 1.0

        v, whose = self.v, None if j is None else j.is_b(i)
        now = v.frame_now()
        want = 1.0

        if j is not None and not self._pin_held and not j.quiet(v.position() - v.track_offset()):
            want = min(1.0, self.CREDITS_BESIDE * self.resting(i, mid))

        # First seen: at full light if they were on screen as the column went up
        # (this song's), else already at what they come to.
        shown = whose is None or (not whose and now - j.born < 0.1)
        light, at = was.get(whose) or (1.0 if shown else want, now)
        step = max(0.0, now - at) / self.CREDITS_TURN
        light = min(want, light + step) if light < want else max(want, light - step)

        if whose is None and light >= 1.0:
            was.clear()
        else:
            was[whose] = (light, now)

        return round(light * 50.0) / 50.0       # few enough steps for the kept picture

    PIN_INSET = 0.08    # pinned credits stand this share of the height off the edge
    _pin_held = False   # pin_credits just moved the block to the edge
    _held_credits = None    # that block's paint, kept to go on after the vignette

    def credits_pinned(self) -> bool:
        """Pin credits: the one credit block held at the window's edge
        (the bottom, or the top with credits_top) while its own place is
        off screen."""
        return bool(getattr(self.v, "credits_pin", False))

    def pin_credits(self, y: float, h: float, fm, H: float) -> float:
        """Where to draw a credit block whose own top is `y`: there, unless
        Pin credits is on and that is past the window's edge, then at the
        edge. Once the lyrics end (start, on top) its own place is inside and
        wins, so it settles where it would have been unpinned."""
        self._pin_held = False

        if not H or not self.credits_pinned():
            return y

        inset = H * self.PIN_INSET          # same as credits_block's top place

        if getattr(self.v, "credits_top", False):
            out = max(y, inset)
        else:
            floor = H - inset
            dock = getattr(self.v, "dock_top", None)
            dock = dock(H) if dock else None

            if dock is not None:            # the bar layout's dock: above it
                floor = min(floor, dock - max(12.0, H * 0.015))

            out = min(y, floor - h)

        self._pin_held = out != y

        return out

    def credits_block(self, p, x0: float, width: float, top: float,
                      H: int = 0, fade: float = 1.0,
                      align: str = "centre", pin: bool = False, i=None) -> float:
        """The credit block drawn with its top at `top`, held inside `H`,
        centred; returns its height. `pin`: held at the window's edge, for a
        renderer whose own place for it is not due yet (Pin credits)."""
        i = self.credits_index() if i is None else i

        if i is None:
            return 0.0

        rows, fm, h = self.v.layout_line(i, width)[:3]

        if H and getattr(self.v, "credits_top", False):
            top = H * self.PIN_INSET

        if H:
            top = min(top, H - h)

            if pin:
                top = self.pin_credits(top, h, fm, H)
                self._pin_held = True

        fade *= self.credits_light(i, top + h / 2)
        self._paint_credits(p, rows, fm, x0, top, width,
                            self.v.lines[i].get("credit_links") or (), fade,
                            align)
        return h

    def _paint_credits(self, p, rows, fm, x0: float, y: float, width: float,
                       links=(), fade: float = 1.0, align: str = "") -> None:
        """The footer under the last line, dim and still; songwriters brighter,
        `links` underlined over the same row and recorded for credit_at."""
        align = {"centre": Qt.AlignmentFlag.AlignHCenter,
                 "right": Qt.AlignmentFlag.AlignRight}.get(
                     align or self.v.align, Qt.AlignmentFlag.AlignLeft)
        held, self._pin_held = self._pin_held, False
        on = getattr(self.v, "vignette_on", None)

        if held and (on() if on else getattr(self.v, "vignette", False)):
            # Held at the edge, it sits in the vignette's band and would be
            # faded with the lyrics there: kept, to go on after the vignette.
            clip = p.clipPath() if p.hasClipping() else None
            self._held_credits = (p.transform(), p.opacity(), clip,
                                  (rows, fm, x0, y, width, links, fade, align))

            return

        if fade <= 0.01:
            return

        font = self.v.credit_font()
        step = fm.height() * 1.4
        at = getattr(self.v, "mouse_pos", None)
        lit = set()
        t = p.transform()

        for part, n, cut, url, box in self._credit_links(rows, fm, x0, y,
                                                         width, links, align):
            box = t.mapRect(box)        # the painter is scrolled; the mouse is not

            self.v.credit_hot.append((box, url))
            if at is not None and box.contains(at):
                lit.add((n, cut))

        dpr = self.v.devicePixelRatioF() or 1.0
        shift = (t.type().value
                 <= QTransform.TransformationType.TxTranslate.value)
        dev = (y + (t.dy() if shift else 0.0)) * dpr

        if shift and abs(dev - round(dev)) < 0.02:
            self._credit_ink(p, rows, fm, font, x0, y, width, links, fade,
                             align, lit)
            return

        self._credits_picture(p, rows, fm, font, x0, y, width, links, fade,
                              align, lit, step, dpr)

    def paint_held_credits(self, p) -> None:
        """The pinned credit block kept back by _paint_credits, drawn over
        the vignette with the painter as it was then."""
        held, self._held_credits = self._held_credits, None

        if held is None:
            return

        t, opacity, clip, args = held

        p.save()
        try:
            p.setTransform(t)
            p.setOpacity(opacity)
            if clip is not None:
                p.setClipPath(clip)

            self._paint_credits(p, *args)
        finally:
            p.restore()

    def _credit_links(self, rows, fm, x0: float, y: float, width: float,
                      links, align):
        """Where each clickable stretch of the credits lands:
        (credit, row, text, url, box), the box the ink plus a little."""
        step = fm.height() * 1.4
        ry = y + step

        for n, (part, row) in enumerate(rows):
            for text, url, cut in self._link_cuts(row, links, part):
                lx = (self._credit_left(fm, row, x0, width, align)
                      + adv(fm, row[:cut]))

                yield (part, n, cut, url,
                       QRectF(lx - 3, ry, adv(fm, text) + 6, step))

            ry += step

    @staticmethod
    def _link_cuts(row: str, links, part: int):
        """(text, url, where) for each link in `row`; a name linked twice
        ("by Gary · approved by Gary") takes its next appearance each time."""
        after = {}

        for text, url in (links[part] if part < len(links) else ()):
            cut = whole_find(row, text, after.get(text, 0)) if text else -1

            if cut < 0 or not url:
                continue

            after[text] = cut + len(text)

            yield text, url, cut

    @staticmethod
    def _credit_left(fm, row: str, x0: float, width: float, align) -> float:
        run = adv(fm, row)

        return (x0 if align == Qt.AlignmentFlag.AlignLeft else
                x0 + (width - run) / 2
                if align == Qt.AlignmentFlag.AlignHCenter
                else x0 + width - run)

    def _credit_ink(self, p, rows, fm, font, x0: float, y: float,
                    width: float, links, fade: float, align, lit) -> None:
        """The credit block's text, links and faces, drawn with its top at
        `y`. `lit` holds the (row, where) of the link under the pointer."""
        p.save()
        p.setFont(font)

        under = QFont(font)

        under.setUnderline(True)

        step = fm.height() * 1.4
        ry = y + step

        for n, (part, row) in enumerate(rows):
            dim = int((120 if part == 0 else 88) * fade)

            p.setPen(QColor(234, 234, 234, dim))
            p.drawText(QRectF(x0, ry, width, step),
                       int(align | Qt.AlignmentFlag.AlignVCenter), row)

            left = self._credit_left(fm, row, x0, width, align)

            for text, url, cut in self._link_cuts(row, links, part):
                lx = left + adv(fm, row[:cut])
                lw = adv(fm, text)

                p.setFont(under)
                p.setPen(QColor(234, 234, 234,
                                min(255, dim + (95 if (n, cut) in lit
                                                else int(45 * fade)))))
                p.drawText(QRectF(lx, ry, lw + 2, step),
                           int(Qt.AlignmentFlag.AlignLeft
                               | Qt.AlignmentFlag.AlignVCenter), text)
                p.setFont(font)

            for name, url in getattr(self.v, "credit_faces", ()):
                cut = face_spot(row, name)
                face = self.v.credit_face(url) if cut >= 0 else None

                if face is None:
                    continue

                gx = left + adv(fm, row[:cut])
                gw = adv(fm, FACE_GAP)
                d = min(fm.height() * 0.95, gw * 0.8)

                p.setOpacity(0.85 * fade)
                blit(p, QRectF(gx + (gw - d) / 2, ry + (step - d) / 2, d, d),
                     face, QRectF(face.rect()))
                p.setOpacity(1.0)

            ry += step

        p.restore()

    def _credits_picture(self, p, rows, fm, font, x0: float, y: float,
                         width: float, links, fade: float, align, lit,
                         step: float, dpr: float) -> None:
        """The credit block as one kept picture placed at its fractional
        height; at rest it is plain text again."""
        m = 4
        left = math.floor(x0 * dpr) / dpr - m
        faces = []

        for name, url in getattr(self.v, "credit_faces", ()):
            face = self.v.faces.get(url) if hasattr(self.v, "faces") else None

            faces.append((name, url, face.cacheKey()
                          if hasattr(face, "cacheKey") else None))

        key = (tuple(rows), tuple(tuple(tuple(k) for k in l) for l in links),
               font_key(font), fm.height(), x0 - left, width, round(fade, 3),
               int(align.value) if hasattr(align, "value") else int(align),
               frozenset(lit), tuple(faces), dpr)
        got = getattr(self, "_credit_pic", None)

        if got is not None and got[0] == key:
            pm = got[1]
        else:
            pw = int(math.ceil((width + 2 * m + 8) * dpr)) + 2
            ph = int(math.ceil((step * (len(rows) + 1) + 2 * m) * dpr)) + 2
            pm = QPixmap(max(1, pw), max(1, ph))

            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)

            q = QPainter(pm)

            q.setRenderHints(p.renderHints())
            try:
                self._credit_ink(q, rows, fm, font, x0 - left, m, width,
                                 links, fade, align, lit)
            finally:
                q.end()

            self._credit_pic = (key, pm)

        blit(p, QPointF(left, y - m), pm)


# Imported last: what is in there builds on this file.
from . import amll, flow  # noqa: E402
