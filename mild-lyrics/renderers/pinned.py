"""Pinned, which keeps the sung line in place, and the pages built on it:
Spotlight, Karaoke, Word and Cards."""

from __future__ import annotations

import math
from collections import OrderedDict

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPixmap

from drawing import reduce_motion as RM
from . import word_ink as WI
from .base import Renderer
from .common import _SHIFTS, _smooth, adv, blit, font_key, mono, row_rtl, sung_grad, WORD_MARGIN
from .flow import Flow


class Pinned(Renderer):
    """Shared ground for the renderers that do not scroll: view.scroll stays 0
    and every word is drawn live."""

    scrolls = False
    few = True
    ADLIB_GAP = 0.22

    CREDIT_AFTER = 0.0

    def __init__(self, view) -> None:
        super().__init__(view)

        self._pairs: dict = {}      # face_pair: (font, metrics) by family, size and weight
        self._extras: dict = {}     # _with_extras, by line and size
        self._ikey = None           # the document `_idx` is of
        self._idx = ({}, {}, [], {})
        self._page = None
        self._endkey, self._end, self._first = None, None, None

    def song_end(self) -> float | None:
        """The last moment this document has words, or None; worked out once
        per document."""
        j = self.joined()

        if j is not None:           # of the song whose credits are due, or come next
            before = j.part == "a"
            self._endkey, self._first = None, None if before else j.until

            return j.end if before else self._last_words(j)

        key = (self.v.lines, len(self.v.lines))

        if not self._same_doc(self._endkey, key):
            end = first = None

            for ln in self.v.lines:
                if ln.get("credits") or ln.get("dots"):
                    continue

                t0 = ln.get("start")

                if isinstance(t0, (int, float)):
                    first = t0 if first is None else min(first, t0)

                for t in (ln.get("end"), ln.get("start")):
                    if isinstance(t, (int, float)):
                        end = t if end is None else max(end, t)

                        break

            self._endkey, self._end, self._first = key, end, first

        return self._end

    @staticmethod
    def _last_words(j) -> float:
        """The last moment of a joined column's second song."""
        return max((ln.get("end") or ln["start"] for ln in j.moved
                    if ln.get("start") is not None and not ln.get("dots")), default=j.end)

    def credits_due(self, pos: float) -> bool:
        """Whether the credit belongs on the screen: once the song is over,
        or with credits_top on, until its first line starts."""
        end = self.song_end()

        if getattr(self.v, "credits_top", False):
            return self._first is not None and pos < self._first

        return end is not None and pos >= end + self.CREDIT_AFTER

    def credits_here(self, p, x0: float, width: float, top: float, H: int,
                     pos: float) -> None:
        """The credit block at `top`, this renderer's place for it, once it
        is due; with Pin credits, held at the window's edge until then."""
        if self.credits_due(pos):
            self.credits_block(p, x0, width, top, H)
        elif self.credits_pinned():
            self.credits_block(p, x0, width, H, H, pin=True)

    def static_page(self, p, x0: float, width: float, H: int) -> bool:
        """A document with no clock, handed whole to a kept stack renderer to
        print as a page. True if it was."""
        if self.v.synced:
            return False

        if self._page is None:
            self._page = Flow(self.v)

        self._page.paint(p, x0, width, H)
        return True

    def font(self, px: float) -> QFont:
        """The lyric face at a size of this renderer's choosing."""
        return getattr(self.v, "face_font", self.v.ui_font)(px, QFont.Weight.Black)

    def face_pair(self, px: float):
        """(font, metrics) at this size, built once and shared, so the metrics'
        memos survive frames."""
        v = self.v
        key = (v.family, max(8, int(px)), v.font_weight)
        got = self._pairs.get(key)

        if got is None:
            if len(self._pairs) > 32:
                self._pairs.clear()
                self._extras.clear()

            font = self.font(px)
            got = self._pairs[key] = (font, QFontMetricsF(font))
            got[1]._px = max(8, int(px))

        return got

    # ------------------------------------- readings and romanisation "under"
    @staticmethod
    def _px_of(fm: QFontMetricsF) -> float:
        """The size `fm` was made at (face_pair), or a guess off its height."""
        return getattr(fm, "_px", 0) or fm.height() / 1.36

    NO_EXTRAS = ((), None, None, (), None, None)

    def extras(self, ln: dict, rows, fm: QFontMetricsF, width: float):
        """(readings per row, their font, metrics, romanisation rows, its font,
        metrics) for a line drawn at `fm`'s size: Readings above (and the
        periodic troll's) and Romanisation "under", sized off the line as the
        stack sizes them off its own (0.34 and 0.60)."""
        if not rows or ln.get("dots") or ln.get("credits"):
            return self.NO_EXTRAS

        return self._with_extras(ln, rows, fm, width)[0]

    def block_h(self, ln: dict, rows, fm: QFontMetricsF, width: float) -> float:
        """How tall draw_block will draw this line, readings and romanisation
        included."""
        if not rows or ln.get("dots") or ln.get("credits"):
            return self._height_with(self.NO_EXTRAS, rows, fm)

        return self._with_extras(ln, rows, fm, width)[1]

    def _with_extras(self, ln: dict, rows, fm: QFontMetricsF, width: float) -> tuple:
        """(extras, block height) of a line, kept by what its rows are made of, not by the
        list: most renderers wrap afresh each frame."""
        v = self.v
        pieces, roman = ln.get("pieces"), ln.get("pieces_roman")
        key = (id(ln), id(fm), int(width), len(rows), v.roman, v.furigana, v.periodic,
               getattr(v, "_ink_gen", 0))
        hit = self._extras.get(key)

        if (hit is not None and hit[0] is ln and hit[1] is fm and hit[2] is pieces
                and hit[3] is roman):
            return hit[4]

        out = self._extras_of(ln, rows, fm, width)
        got = (out, self._height_with(out, rows, fm))

        # Cards asks for every line of the document each frame.
        if len(self._extras) > max(64, 2 * len(v.lines)):
            self._extras.clear()

        self._extras[key] = (ln, fm, pieces, roman, got)

        return got

    def _extras_of(self, ln: dict, rows, fm: QFontMetricsF, width: float) -> tuple:
        """`extras`, worked out."""
        v = self.v
        px = self._px_of(fm)
        ruby, rufont, rufm = (), None, None
        got, _small = v.ruby_rows(ln, rows, fm)

        if got and any(got):
            ruby = got
            rufont, rufm = self.face_pair(px * 0.34)

        rrows, rfont, rfm = (), None, None

        if v.roman == "under" and ln.get("pieces_roman"):
            rfont, rfm = self.face_pair(px * 0.60)
            rrows = v.wrap_pieces(v.roman_pieces(ln), rfm, width,
                                  v.roman_align(ln, "centre"))

        return ruby, rufont, rufm, rrows, rfont, rfm

    def _height_with(self, extras: tuple, rows, fm: QFontMetricsF) -> float:
        ruby, _f, rufm, rrows, _rf, rfm = extras
        ruh = self.v.ruby_h(rufm)
        h = 0.0

        for r_i in range(len(rows)):
            h += fm.height() * 1.06 + (ruh if r_i < len(ruby) and ruby[r_i]
                                       else 0.0)

        if rrows:
            h += fm.height() * 0.10 + len(rrows) * rfm.height() * 1.04

        return h

    def _reads(self, p, marks, ruby, row, lifts, ox: float, ry: float,
               fm: QFontMetricsF, rufont, rufm, ruh: float, pos: float,
               act: float, alpha: float, sung, base, clear) -> None:
        """One row's readings over (or under) it, riding their word's rise and
        filled on their own clock as the stack fills them."""
        v = self.v
        was_font = p.font()

        p.setFont(rufont)

        by = v.ruby_base(ry, fm, ruh, rufm, ruby)

        for cx, read, s, e in marks:
            rw = adv(rufm, read)
            lift = 0.0

            for f_i, (x, w, _t, _s, _e) in enumerate(row):
                if x <= cx < x + w:
                    lift = lifts.get(f_i, 0.0)

                    break

            at = QPointF(ox + v.ruby_anchor(cx, read, rufm, ruby) - rw / 2,
                         by - lift)

            p.setPen(base)
            p.setOpacity(alpha)
            self.grad_text(p, at, read)

            frac = (0.0 if s is None or e is None or pos <= s else
                    (1.0 if pos >= e else (pos - s) / max(1e-6, e - s)))

            if frac > 0 and act > 0:
                if frac >= 1.0:
                    p.setPen(sung)
                else:
                    edge = at.x() + rw * frac
                    soft = max(0.75, v.edge * rufm.height() * 0.22)

                    p.setPen(sung_grad(edge, soft, sung, clear, False))

                p.setOpacity(act)
                self.grad_text(p, at, read)

        p.setOpacity(1.0)
        p.setFont(was_font)

    def rows_of(self, ln: dict, fm: QFontMetricsF, width: float,
                align: str = "centre"):
        return self.v.wrap_pieces(self.v.line_pieces(ln), fm, width, align)

    def singable(self, i: int) -> bool:
        """A line these renderers pick between: never the trailing credits
        block."""
        ln = self.v.lines[i]

        return not ln.get("credits")

    def _index(self):
        """The document sorted into heads (lines with a place of their own) and
        the rest, via `group`; once per document."""
        v = self.v
        key = (v.lines, len(v.lines))

        if not self._same_doc(self._ikey, key):
            lead: dict = {}
            extra: dict = {}

            for i, ln in enumerate(v.lines):
                g = ln.get("group")

                if g is None or not self.singable(i):
                    continue

                if ln.get("background"):
                    extra.setdefault(g, []).append(i)
                else:
                    lead.setdefault(g, i)

            heads = [i for i, ln in enumerate(v.lines)
                     if self.singable(i)
                     and (not ln.get("background")
                          or lead.get(ln.get("group")) is None)]
            self._ikey = key
            self._idx = (lead, extra, heads, {i: k for k, i in enumerate(heads)})

            self.forget()

        return self._idx

    @staticmethod
    def _same_doc(had, key) -> bool:
        """Whether (lines, count) is the document `had` was worked out for, the
        list compared with `is`."""
        return had is not None and had[0] is key[0] and had[1] == key[1]

    def forget(self) -> None:
        """The document was replaced: drop anything kept by line number.
        Default does nothing."""

    def head_of(self, i: int) -> int:
        """The line an ad-lib hangs off, or the line itself."""
        ln = self.v.lines[i]

        if ln.get("background"):
            return self._index()[0].get(ln.get("group"), i)

        return i

    def adlibs_of(self, i: int) -> list[int]:
        """The backing vocals written into a line, in the order they sound."""
        ln = self.v.lines[i]

        if ln.get("background"):
            return []

        return self._index()[1].get(ln.get("group"), [])

    def rank(self, i: int) -> int:
        """Which head this is, counting from the top of the document.

        Not the line's own index. With an ad-lib between them two lines sung
        one after the other are two apart, and anything alternating on the
        index alone then puts both of them in the same place.
        """
        return self._index()[3].get(i, i)

    def live(self, pos: float) -> list[int]:
        """Every line sounding at `pos` that these renderers can draw."""
        return [i for i in (self.v.sounding(pos) if self.v.synced else [])
                if self.singable(i)]

    def act_of(self, i: int, live) -> float:
        """How much of a line is on: sounding, or easing out of having been."""
        return 1.0 if i in live else self.v.activation.get(i, 0.0)

    def current(self, pos: float):
        """The line to build the frame around (view.focus_line, lead before its
        ad-libs) and the head after it."""
        live = self.live(pos)

        if not live:
            return None, None

        cur = self.v.focus_line(pos)

        if cur < 0 or cur >= len(self.v.lines) or not self.singable(cur):
            cur = next((i for i in live if not self.v.lines[i].get("background")),
                       None)

            if cur is None:
                cur = self.head_of(live[0])

        return cur, self.after(cur)

    def after(self, cur):
        """The next line that gets a place of its own -- never an ad-lib of
        this one, which is part of the line being sung and not what is next."""
        if cur is None:
            return None

        heads, rank = self._index()[2], self._index()[3]
        k = rank.get(cur)

        if k is None:
            return next((j for j in heads if j > cur), None)

        return heads[k + 1] if k + 1 < len(heads) else None

    def before(self, cur):
        """The line before the one being sung, if there is one to show."""
        if cur is None:
            return None

        heads, rank = self._index()[2], self._index()[3]
        k = rank.get(cur)

        if k is None:
            return next((j for j in reversed(heads) if j < cur), None)

        return heads[k - 1] if k > 0 else None

    def mark(self, i: int, top: float, h: float, x0: float, width: float) -> None:
        """Publish a line's box so a click seeks there, in stack space (scroll
        is 0 here)."""
        self.v.line_rects.append((i, top + self.v.scroll, h, x0, x0 + width))

    def line_lifts(self, rows, fm: QFontMetricsF, pos: float,
                   act: float) -> list:
        """How far each fragment has lifted, one dict per row, on the whole
        line's rise schedule (Renderer.rise_plan)."""
        if RM.value(self.v, "rise") <= 0 or act <= 0.01:
            return [{} for _ in rows]

        full = fm.height() * 0.055 * RM.value(self.v, "rise") * act

        return self.frag_lifts(rows, full, pos)

    def draw_row(self, p, row, ox: float, ry: float, fm: QFontMetricsF,
                 pos: float, act: float, alpha: float,
                 sung, base, clear, lifts: dict | None = None,
                 ln: dict | None = None, inks=None) -> None:
        """One wrapped row filled to the clock: unsung text then fill, under
        the pop and rise transform; `lifts` is this row's share of the
        line's rise. `ln` for the Glow colour. Float away lifts each piece
        off as it is sung (Renderer.float_of), as on the stack. `inks`: (list,
        which row, the row's pieces where it is their one word) for word_ink."""
        if lifts is None:
            lifts = self.line_lifts([row], fm, pos, act)[0]

        rtl = row_rtl(row)
        font = p.font()
        flying = float(getattr(self.v, "float_up", 0.0) or 0.0) > 0

        for f_i, (x, w, txt, s, e) in enumerate(row):
            px = ox + x
            fl = (self.float_of(s, pos, e, fm.height())
                  if flying and s is not None else None)

            if fl is not None and (fl[1] <= 0.01 or abs(fl[2]) < 0.002):
                continue                    # flown

            p.save()

            lift = lifts.get(f_i, 0.0)
            cx, cy = px + w * 0.5, ry - fm.ascent() * 0.35
            grow = 1.0
            left = 1.0

            if fl is not None:
                lift += fl[0]
                grow *= fl[2]

                left = fl[1]

            if s is not None and e is not None:
                frac = (1.0 if pos >= e else
                        (0.0 if pos <= s else (pos - s) / max(1e-6, e - s)))
                pg, poplift = self.pop_of(s, e, pos, act, fm)

                grow *= pg
                lift += poplift
                if fl is None:              # halos blit no negative sizes
                    self.long_glow(p, txt, font, fm, QPointF(px, ry), s, e,
                                   pos, act, lift, grow, act)
                    self.sung_halo(p, txt, font, fm, px, ry, s, e, pos, act, lift,
                                   grow, ln)
            else:
                frac = 0.0

            alpha_f, act_f = alpha * left, act * left

            if inks is not None:
                out, r_i, whole = inks

                for k, x_k in ([(f_i, px)] if whole is None else
                               [(k, ox + f[0]) for k, f in enumerate(whole)]):
                    WI.add_fragment(out, p, ln, r_i, row if whole is None else whole, k, x_k, ry,
                                    fm, max(alpha, act), left, lift, grow, cx, cy)

            p.setPen(base)
            p.setOpacity(alpha_f)
            self.lifted_word(p, QPointF(px, ry), txt, lift, fm, grow, cx, cy)
            # The fill is drawn at opacity `act`: at 0 it paints nothing.
            if frac > 0 and act_f > 0:
                if frac >= 1.0 or self.snap:
                    p.setPen(sung)
                else:
                    edge = px + w * ((1.0 - frac) if rtl else frac)
                    soft = max(0.75, self.v.edge * fm.height() * 0.22)

                    p.setPen(sung_grad(edge, soft, sung, clear, rtl))

                p.setOpacity(act_f)
                self.lifted_word(p, QPointF(px, ry), txt, lift, fm, grow, cx, cy)

            p.restore()

        p.setOpacity(1.0)

    def draw_block(self, p, ln, rows, fm: QFontMetricsF, x0: float,
                   width: float, top: float, pos: float, act: float,
                   alpha: float) -> float:
        """A whole line's rows, laid down from `top`, with its readings and
        romanisation (extras). Returns its height, which block_h foretells."""
        v = self.v
        sung = v.sung_colour(ln)
        base = v.base_colour(ln)
        clear = QColor(sung.red(), sung.green(), sung.blue(), 0)
        ruby, rufont, rufm, rrows, rfont, rfm = self.extras(ln, rows, fm, width)
        ruh = v.ruby_h(rufm)
        lifts = self.line_lifts(rows, fm, pos, act)
        inks = self.inks()
        y = top

        for r_i, row in enumerate(rows):
            marks = ruby[r_i] if r_i < len(ruby) else ()
            band = ruh if marks else 0.0
            ry = y + v.ruby_lead(band, ruby) + fm.ascent()

            self.draw_row(p, row, x0, ry, fm, pos, act, alpha, sung, base,
                          clear, lifts[r_i], ln, None if inks is None else (inks, r_i, None))
            if marks:
                self._reads(p, marks, ruby, row, lifts[r_i], x0, ry, fm,
                            rufont, rufm, band, pos, act, alpha, sung, base,
                            clear)

            y += fm.height() * 1.06 + band

        if rrows:
            y += fm.height() * 0.10

            was = p.font()

            p.setFont(rfont)

            rlifts = self.line_lifts(rrows, rfm, pos, act)

            for r_i, row in enumerate(rrows):
                self.draw_row(p, row, x0, y + rfm.ascent(), rfm, pos, act,
                              alpha, sung, base, clear, rlifts[r_i], ln)
                y += rfm.height() * 1.04

            p.setFont(was)

        return y - top

    def adlibs_h(self, of: int, live, fm: QFontMetricsF, width: float) -> float:
        """How much room draw_adlibs is going to want under a line.

        Asked before anything is drawn, because a renderer that centres a
        block has to know how tall the block is first.
        """
        h = 0.0

        for j in self.adlibs_of(of):
            if self.act_of(j, live) > 0.02:
                ln = self.v.lines[j]

                h += fm.height() * self.ADLIB_GAP + self.block_h(
                    ln, self.rows_of(ln, fm, width), fm, width)

        return h

    def draw_adlibs(self, p, of: int, live, font: QFont, fm: QFontMetricsF,
                    x0: float, width: float, top: float, pos: float,
                    fade: float = 1.0) -> float:
        """The backing vocals of one line, small, under it inside its block.
        Returns the drop."""
        drop = 0.0

        p.setFont(font)
        for j in self.adlibs_of(of):
            act = self.act_of(j, live)

            if act <= 0.02:
                continue

            rows = self.rows_of(self.v.lines[j], fm, width)

            drop += fm.height() * self.ADLIB_GAP

            h = self.draw_block(p, self.v.lines[j], rows, fm, x0, width,
                                top + drop, pos, act, act * 0.34 * fade)

            self.mark(j, top + drop, h, x0, width)
            drop += h

        return drop


class Spotlight(Pinned):
    """The sung line alone and large between its neighbours, cross-faded on
    this renderer's own FADE clock; neighbours hung off its real height."""

    name = "spotlight"
    FADE = 0.22

    def __init__(self, view) -> None:
        super().__init__(view)

        self.cur = None
        self.gone: dict[int, float] = {}

    def forget(self) -> None:
        self.cur, self.gone = None, {}

    def leaving(self, cur):
        """{line: how much is left} for the one line on its way out, always the
        latest."""
        now = mono()

        if cur is not None and cur != self.cur:
            self.gone = {} if self.cur is None else {self.cur: now}
            self.cur = cur

        out = {}

        for i, t in list(self.gone.items()):
            f = 1.0 - (now - t) / self.FADE

            if f <= 0.02 or i == cur:
                del self.gone[i]
            else:
                out[i] = _smooth(f)

        return out

    def animating(self) -> bool:
        return bool(self.gone)

    def settled(self) -> bool:
        return not self.gone

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v

        if self.static_page(p, x0, width, H):
            return

        v.line_rects = []
        v.content_h = 0.0
        pos = v.position() - v.track_offset()
        cur, nxt = self.current(pos)
        prv = self.before(cur)
        live = self.live(pos)
        big, fm_big = self.face_pair(v.lyric_px() * 1.5)
        small, fm_sm = self.face_pair(v.lyric_px() * 0.62)
        out = self.leaving(cur)

        head = foot = H * 0.46

        p.setFont(big)
        for i in sorted(out, key=lambda k: out[k]) + ([] if cur is None else [cur]):
            ln = v.lines[i]
            act = 1.0 if i == cur else out[i]

            if ln.get("dots"):
                self._paint_dots(p, ln, fm_big, x0, H * 0.42, pos, act,
                                 act * 0.9, width, "centre")
                continue

            rows = self.rows_of(ln, fm_big, width)
            h = self.block_h(ln, rows, fm_big, width)
            top = H * 0.46 - h / 2

            self.draw_block(p, ln, rows, fm_big, x0, width, top, pos,
                            act, act * 0.34)
            if i == cur:
                head, foot = top, top + h

                self.mark(i, top, h, x0, width)

        if cur is None:
            return

        p.setFont(small)
        foot += self.draw_adlibs(p, cur, live, small, fm_sm, x0, width, foot,
                                 pos)

        under = foot

        for i, below in ((prv, False), (nxt, True)):
            if i is None or v.lines[i].get("dots"):
                continue

            rows = self.rows_of(v.lines[i], fm_sm, width)
            h = self.block_h(v.lines[i], rows, fm_sm, width)
            top = (foot + fm_sm.height() * 0.9 if below
                   else head - fm_sm.height() * 0.9 - h)

            self.draw_block(p, v.lines[i], rows, fm_sm, x0, width, top, pos,
                            0.0, 0.30)
            self.mark(i, top, h, x0, width)
            if below:
                under = top + h

        self.credits_here(p, x0, width, under + fm_sm.height() * 0.5, H, pos)


class Karaoke(Pinned):
    """Two lines in the middle: being sung and coming, alternating by lines
    that take a band; ad-libs drawn under their line; the next brightens
    toward its turn."""

    name = "karaoke"
    LEAD = 2.0

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v

        if self.static_page(p, x0, width, H):
            return

        v.line_rects = []
        v.content_h = 0.0
        pos = v.position() - v.track_offset()
        cur, nxt = self.current(pos)

        if cur is None:
            return

        font, fm = self.face_pair(v.lyric_px() * 0.94)
        small, fm_sm = self.face_pair(v.lyric_px() * 0.58)
        live = self.live(pos)

        slots: dict[int, int] = {}

        for i in [cur] + [j for j in live if self.head_of(j) == j]:
            slots.setdefault(self.rank(i) % 2, i)

        if nxt is not None and len(slots) < 2:
            slots.setdefault(self.rank(nxt) % 2, nxt)

        band = fm.height() * 2.6
        low = H * 0.5
        divide = fm.height() * 0.35
        under = low + divide

        for slot, i in sorted(slots.items()):
            ln = v.lines[i]
            coming = i not in live
            act = 0.0 if coming else self.act_of(i, live)
            rows = self.rows_of(ln, fm, width)
            own = self.block_h(ln, rows, fm, width)
            h = own + self.adlibs_h(i, live, fm_sm, width)
            top = (max(low + (band - h) / 2, low + divide) if slot
                   else min(low - band + (band - h) / 2, low - divide - h))

            if ln.get("dots"):
                p.setFont(font)
                self._paint_dots(p, ln, fm, x0, top, pos, act,
                                 0.20 if coming else 0.34, width, "centre")
                continue

            alpha = (0.18 + 0.14 * self.run_up(ln, pos)) if coming else 0.34

            p.setFont(font)
            self.draw_block(p, ln, rows, fm, x0, width, top, pos, act, alpha)
            self.mark(i, top, own, x0, width)
            self.draw_adlibs(p, i, live, small, fm_sm, x0, width, top + own,
                             pos, 0.6 if coming else 1.0)

            under = max(under, top + h)

        self.credits_here(p, x0, width, under + fm_sm.height() * 0.7, H, pos)

    def run_up(self, ln: dict, pos: float) -> float:
        """How far into its run-up a line that has not started yet is."""
        s = ln.get("start")

        if s is None or pos >= s:
            return 1.0

        return 1.0 - max(0.0, min(1.0, (s - pos) / self.LEAD))


class Word(Pinned):
    """One word at a time, very large: syllables rejoined into words, ad-libs
    as a small word below, unworded lines drawn whole."""

    name = "word"
    CREDIT_AFTER = 0.6

    def __init__(self, view) -> None:
        super().__init__(view)

        self._wextras: dict = {}    # word_extras

    def timed_words(self, ln: dict, fm: QFontMetricsF, width: float):
        """A line's whole words, each with the span of what spells it.

        Laid out against a width nothing can wrap at, so the line comes back
        as one row and every word in it is whole.
        """
        flat = self.rows_of(ln, fm, width * 8)
        out = []

        for run in self.words_of(flat[0] if flat else []):
            s, e = self.span_of(run)
            txt = "".join(f[2] for _k, f in run).strip()

            if s is not None and e is not None and txt:
                out.append((txt, s, e))

        return out

    @staticmethod
    def pick(timed, pos: float):
        """The word sounding, or the last one the clock went past. Never the
        one coming: this renderer says where the song IS."""
        got = None

        for word in timed:
            if word[1] <= pos:
                got = word

            if word[1] <= pos < word[2]:
                break

        return got

    def word_extras(self, ln: dict, word, fm: QFontMetricsF, width: float):
        """(readings over the word as (x from its left, reading, start,
        end), the readings' list, font, metrics; the word's romanisation as
        one row from 0, its font, metrics; the pieces it is written in, as a
        row from its left), for Readings above, Romanisation "under" and
        word_ink. Cut out of the whole line laid out flat, so a reading lands
        on the characters it reads; kept per word."""
        v = self.v
        txt, s, e = word
        key = (id(ln), id(ln.get("pieces")), id(ln.get("pieces_roman")),
               id(fm), txt, s, e, v.roman, v.furigana, v.periodic,
               getattr(v, "_ink_gen", 0))
        hit = self._wextras.get(key)

        if hit is not None and hit[0] is ln and hit[1] is fm:
            return hit[2]

        px = self._px_of(fm)
        marks, ruby, rufont, rufm = [], (), None, None
        flat = self.rows_of(ln, fm, width * 8)
        row = flat[0] if flat else []
        x_at, bits = None, []

        for run in self.words_of(row):
            if self.span_of(run) == (s, e):
                x, _w, first = run[0][1][:3]
                x_at = x + adv(fm, first[:len(first) - len(first.lstrip())])
                bits = [(f[0] - x_at, *f[1:]) for _k, f in run]

                break

        if x_at is not None and row:
            got, _small = v.ruby_rows(ln, [row], fm)

            if got and got[0]:
                w = fm.horizontalAdvance(txt)
                marks = [(cx - x_at, read, ms, me) for cx, read, ms, me in got[0]
                         if x_at - 0.5 <= cx <= x_at + w + 0.5]

                if marks:
                    ruby = got
                    rufont, rufm = self.face_pair(px * 0.34)

        rrow, rfont, rfm = [], None, None

        if v.roman == "under" and ln.get("pieces_roman"):
            rfont, rfm = self.face_pair(px * 0.45)
            rflat = v.wrap_pieces(v.roman_pieces(ln), rfm, width * 8, "left")
            picked = [f for f in (rflat[0] if rflat else [])
                      if f[3] is not None and s <= f[3] < e and f[2].strip()]

            if picked:
                x0r = picked[0][0]
                rrow = [(x - x0r, w_, t, fs, fe) for x, w_, t, fs, fe in picked]
                last = rrow[-1]
                rrow[-1] = (last[0], rfm.horizontalAdvance(last[2].rstrip()),
                            last[2].rstrip(), last[3], last[4])

        out = (marks, ruby, rufont, rufm, rrow, rfont, rfm, bits)

        if len(self._wextras) > 64:
            self._wextras.clear()

        self._wextras[key] = (ln, fm, out)

        return out

    def show_word(self, p, ln: dict, word, x0: float, width: float, mid: float,
                  px: float, pos: float, alpha: float):
        """One word, centred on `mid`, with its readings over it and its
        romanisation under it. Returns (left, width, height, drop below the
        word's box that the romanisation took)."""
        font, fm = self.face_pair(px)

        p.setFont(font)

        txt, s, e = word
        w = adv(fm, txt)
        v = self.v
        sung = v.sung_colour(ln)
        base = v.base_colour(ln)
        clear = QColor(sung.red(), sung.green(), sung.blue(), 0)
        ox = x0 + (width - w) / 2
        row = [(0.0, w, txt, s, e)]
        ry = mid + fm.ascent() / 2
        lifts = self.line_lifts([row], fm, pos, 1.0)[0]
        marks, ruby, rufont, rufm, rrow, rfont, rfm, bits = self.word_extras(ln, word, fm, width)
        inks = self.inks()

        self.draw_row(p, row, ox, ry, fm, pos, 1.0, alpha, sung, base, clear,
                      lifts, ln, None if inks is None else (inks, 0, bits or None))

        if marks:
            self._reads(p, marks, ruby, row, lifts, ox, ry, fm, rufont, rufm,
                        v.ruby_h(rufm), pos, 1.0, alpha, sung, base, clear)

        below = 0.0

        if rrow:
            rw = rrow[-1][0] + rrow[-1][1]
            top = mid + fm.height() * 0.5

            p.setFont(rfont)
            self.draw_row(p, rrow, x0 + (width - rw) / 2, top + rfm.ascent(),
                          rfm, pos, 1.0, alpha, sung, base, clear, None, ln)
            p.setFont(font)

            below = rfm.height() * 1.1

        return ox, w, fm.height(), below

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v

        if self.static_page(p, x0, width, H):
            return

        v.line_rects = []
        v.content_h = 0.0
        pos = v.position() - v.track_offset()
        cur, _nxt = self.current(pos)

        if cur is None:
            return

        ln = v.lines[cur]
        line_font, fm_line = self.face_pair(v.lyric_px() * 1.1)

        if ln.get("dots"):
            p.setFont(line_font)
            self._paint_dots(p, ln, fm_line, x0, H * 0.46, pos, 1.0, 0.9, width,
                             "centre")
            self.credits_here(p, x0, width, H * 0.46 + fm_line.height() * 1.6, H, pos)
            return

        live = self.live(pos)
        timed = self.timed_words(ln, fm_line, width)

        if not timed:
            p.setFont(line_font)

            rows = self.rows_of(ln, fm_line, width)
            h = self.block_h(ln, rows, fm_line, width)

            self.draw_block(p, ln, rows, fm_line, x0, width, H * 0.46 - h / 2,
                            pos, 1.0, 0.34)
            self.mark(cur, H * 0.46 - h / 2, h, x0, width)
            self.credits_here(p, x0, width, H * 0.46 + h / 2
                              + fm_line.height() * 0.35, H, pos)
            return

        subs = []

        for j in self.adlibs_of(cur):
            if j not in live:
                continue

            said = self.timed_words(v.lines[j], fm_line, width)
            got = self.pick(said, pos) or (said[0] if said else None)

            if got:
                subs.append((j, got))

        big, of = self.pick(timed, pos), cur

        if big is None and subs:
            of, big = subs.pop(0)

        if big is None:
            big, of = timed[0], cur

        mid = H * 0.46 if not subs else H * 0.42
        ox, w, h, below = self.show_word(p, v.lines[of], big, x0, width, mid,
                                         v.lyric_px() * 2.6, pos, 0.34)

        self.mark(of, mid - h / 2, h, ox, w)

        sub_px = v.lyric_px() * 1.15
        sub_h = self.face_pair(sub_px)[1].height()
        y = mid + h * 0.55 + below

        for j, word in subs:
            ox, w, _h, below = self.show_word(p, v.lines[j], word, x0, width,
                                              y + sub_h / 2, sub_px, pos, 0.30)

            self.mark(j, y, sub_h, ox, w)
            y += sub_h * 1.15 + below

        self.credits_here(p, x0, width, y + sub_h * 0.35, H, pos)


class Cards(Pinned):
    """A card per line for the whole song, scrolling like the stack; ad-libs
    inset smaller, the credit at the foot of the column."""

    name = "cards"
    scrolls = True
    few = False
    INSET = 0.10
    # Unlit cards as one kept picture each (see still_card); off to A/B it.
    STILL_CACHE = True
    STILL_BYTES = 16 * 2**20

    CREDITS_BESIDE = 0.3        # a card's words at rest

    def __init__(self, view) -> None:
        super().__init__(view)

        self._still: OrderedDict = OrderedDict()
        self._still_bytes = 0

    def rest(self) -> None:
        super().rest()
        self._still.clear()

        self._still_bytes = 0

    def resting(self, i: int, mid: float) -> float:
        return self.v.vfade(mid)

    def rows(self, i: int, fm: QFontMetricsF, width: float):
        """This renderer's wrapped rows for a line, kept in the window's layout
        cache."""
        v = self.v
        key = ("cards", i, int(width), int(v.lyric_px()), v.align, v.roman,
               v.furigana, v.periodic)
        hit = v.layout_cache.get(key)

        if hit is None:
            hit = v.layout_cache[key] = self.rows_of(v.lines[i], fm, width)

        return hit

    def paint(self, p, x0: float, width: float, H: int) -> None:
        v = self.v
        v.line_rects = []
        pos = v.position() - v.track_offset()
        live = self.live(pos)
        font, fm = self.face_pair(v.lyric_px())
        small, fm_sm = self.face_pair(v.lyric_px() * 0.66)
        pad = fm.height() * 0.55
        gap = fm.height() * 0.5 * float(getattr(v, "line_spacing", 1.0) or 1.0)

        top = v.anchor()
        y = top - v.scroll
        hushes = self._hushes(live)
        new, came = self.coming_in()

        for i, ln in enumerate(v.lines):
            fade_in = came if i in new else 1.0

            if ln.get("credits"):
                _r, cfm, ch = v.layout_line(i, width)[:3]
                at = self.pin_credits(y, ch, cfm, H) if i == self.credits_index() else y

                if -fm.height() * 8 < at < H + gap:
                    self.credits_block(p, x0, width, at, fade=fade_in, i=i)

                self.mark(i, y, ch, x0, width)
                y += ch + gap
                continue

            if not self.singable(i):
                continue

            bg = bool(ln.get("background"))
            f = fm_sm if bg else fm
            inset = width * self.INSET if bg else 0.0
            cx, cw = x0 + inset, width - inset * 2
            rows = self.rows(i, f, cw - pad * 2)
            h = self.block_h(ln, rows, f, cw - pad * 2) + pad * 2
            room = v.gap_open(i, pos) if ln.get("dots") else 1.0

            h *= room

            hush = 1.0 if hushes is None else hushes[i]

            if room > 0.0 and hush > 0.0 and -h - gap < y < H + gap:
                p.setFont(small if bg else font)

                act = self.act_of(i, live) if hush == 1.0 else 0.0
                dist = v.vfade(y + h / 2) * fade_in

                if ln.get("dots"):
                    lit = act if v.synced else 1.0

                    self._paint_dots(p, ln, f, cx + pad, y + pad, pos, act,
                                     (0.38 + 0.62 * lit) * dist * 0.9 * room,
                                     cw - pad * 2, "centre")
                else:
                    self._paint_card(p, i, ln, rows, f, QRectF(cx, y, cw, h), pad, pos, act,
                                     dist, hush)

            self.mark(i, y, h, cx, cw)
            y += h + gap * room

        v.content_h = y + v.scroll - top

    def _hushes(self, live) -> list | None:
        """Nearby lines shown: how bright each line's card is, 0 for not at all; None while
        there is no band, or the column is browsed. Cards are counted (ad-libs ride with their
        line) from the one the column is on, to the stack's hard edge (focus_trim)."""
        v = self.v
        band, here = int(getattr(v, "focus", 0) or 0), v.focus_idx

        if (not band or not v.synced or not live or getattr(v, "browse", 0.0) >= 0.5
                or here is None or not 0 <= here < len(v.lines)):
            return None

        places, at = [], -1

        for ln in v.lines:
            at += not (ln.get("background") or ln.get("credits"))
            places.append(max(0, at))

        edge, mid = band + 1, places[here]

        return [1.0 if abs(k - mid) < edge else 0.35 if abs(k - mid) == edge else 0.0
                for k in places]

    def _paint_card(self, p, i: int, ln: dict, rows, fm: QFontMetricsF, box: QRectF, pad: float,
                    pos: float, act: float, dist: float, hush: float) -> None:
        """One card in `box`: its panel, then its words, kept as a picture while nothing in
        them moves. `dist`: how bright the page is there; `hush`: how bright the card."""
        still = not self.v.synced
        lit = 1.0 if still else act

        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, int((14 + 16 * lit) * dist * hush)))
        p.drawRoundedRect(box, pad * 0.7, pad * 0.7)
        p.restore()

        x, top, width = box.x() + pad, box.y() + pad, box.width() - pad * 2
        alpha = (0.82 if still else 0.34) * ((0.38 + 0.62 * lit) * dist) * hush

        if act == 0 and self.STILL_CACHE:
            # The kept picture is the words alone, unflown.
            ruby, _f, _fm, rrows, _rf, _rfm = self.extras(ln, rows, fm, width)
            flown = (float(getattr(self.v, "float_up", 0.0) or 0.0) > 0
                     and ln.get("start") is not None and pos >= ln["start"])

            if not (ruby or rrows or flown) and self.still_card(p, i, ln, rows, fm, x, width,
                                                                top, alpha):
                return

        self.draw_block(p, ln, rows, fm, x, width, top, pos, act, alpha)

    def still_card(self, p, i, ln, rows, fm, x0: float, width: float,
                   top: float, alpha: float) -> bool:
        """An unlit card's words as one kept picture drawn on whole device
        pixels; False where it cannot. Kept while the column rests."""
        t = p.transform()

        if t.type() not in _SHIFTS:
            return False

        v = self.v
        dpr = v.devicePixelRatioF() or 1.0
        m = max(3.0, fm.height() * WORD_MARGIN) + 2.0
        gx, gy = (x0 + t.dx()) * dpr, (top + t.dy()) * dpr
        ox, oy = math.floor(gx - m * dpr), math.floor(gy - m * dpr)
        base = v.base_colour(ln)
        key = (i, font_key(p.font()), base.rgba(), dpr, round(width, 2),
               round(gx - ox, 4), round(gy - oy, 4))
        cache = self._still
        got = cache.get(key)

        if got is not None and got[0] is rows:
            cache.move_to_end(key)

            pm = got[1]
        else:
            rowh = fm.height() * 1.06
            pw = int(math.ceil((width + m * 2) * dpr)) + 2
            ph = int(math.ceil((len(rows) * rowh + m * 2) * dpr)) + 2
            pm = QPixmap(max(1, pw), max(1, ph))

            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)

            pp = QPainter(pm)

            pp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            pp.translate(t.dx() - ox / dpr, t.dy() - oy / dpr)
            pp.setFont(p.font())
            pp.setPen(base)

            ry = top + fm.ascent()

            for row in rows:
                for x, w, txt, _s, _e in row:
                    px = x0 + x

                    self.lifted_word(pp, QPointF(px, ry), txt, 0.0, fm, 1.0,
                                     px + w * 0.5, ry - fm.ascent() * 0.35)

                ry += rowh

            pp.end()
            if got is not None:
                self._still_bytes -= got[1].width() * got[1].height() * 4

            cache[key] = (rows, pm)

            cache.move_to_end(key)
            self._still_bytes += pm.width() * pm.height() * 4
            while self._still_bytes > self.STILL_BYTES and len(cache) > 1:
                _k, (_r, old) = cache.popitem(last=False)

                self._still_bytes -= old.width() * old.height() * 4

        p.save()
        p.setOpacity(alpha)
        blit(p, QPointF(ox / dpr - t.dx(), oy / dpr - t.dy()), pm)
        p.restore()

        inks = self.inks()

        if inks is not None:
            WI.add_rows(inks, p, ln, rows, fm, x0, top + fm.ascent(), fm.height() * 1.06, alpha)

        return True
