"""Lines laid out: wrapped, placed, and scrolled to."""

from __future__ import annotations

import math
import random
import re

from PyQt6.QtGui import QFont, QFontMetricsF

import lyric_doc as SL
import renderers as RD
from words import language as LANG, periodic as PT
from ..defaults import DEFAULTS, SCROLL_WHEN
from ..fields import _spread, Readings, ReadRows
from ..text_shapes import advance, face_metrics, stamp_rows, wrap_rows, wrap_shape
from ..tuning import mono, SETTLE


class ColumnLayout:
    """Lines laid out: wrapped, placed, and scrolled to."""

    def scroll_at_start(self) -> bool:
        """Whether the view leaves a still-sung line when the next begins."""
        return getattr(self, "scroll_when", SCROLL_WHEN[0]) == SCROLL_WHEN[1]

    def focus_line(self, pos: float) -> int:
        """The line the song is on at `pos` (as the scroll uses, without
        scroll-ahead), not every line covering it."""
        return SL.focus_index(self.lines, pos, 0.0, self.scroll_at_start())

    focus_height = DEFAULTS["focus_height"]

    hide_gaps = DEFAULTS["hide_gaps"]

    @property
    def focus_rise(self) -> float:
        """Line height as the menu shows it: the same place measured up from
        the bottom, so turning it up moves the lines up. focus_height, from
        the top, is still what is kept, put in presets and drawn with."""
        return round(1.0 - self.focus_height, 4)

    @focus_rise.setter
    def focus_rise(self, v: float) -> None:
        self.focus_height = round(1.0 - v, 4)

    GAP_EASE = 0.1

    def gap_open(self, i: int, pos: float) -> float:
        """How much of its room gap line `i` takes: 1 unless Hide idle gaps
        is on, and then none until it starts and none again once it ends,
        as Spicy Lyrics collapses a musical line it is not on. Eased over
        GAP_EASE at both ends so the lines under it glide rather than jump,
        and a function of the position alone so a seek lands on it exactly."""
        if not self.hide_gaps or not self.synced:
            return 1.0

        ln = self.lines[i]
        s, e = ln.get("start"), ln.get("end")

        if s is None or e is None:
            return 1.0

        t = max(0.0, min(1.0, min(pos - s, e - pos) / self.GAP_EASE))

        return t * t * (3 - 2 * t)

    def anchor(self) -> float:
        """Where line 0 starts. Synced lyrics scroll the line being sung so its
        middle sits here -- Line height, the same for every scrolling
        renderer; unsynced ones never scroll themselves, so they start near
        the top instead of leaving half a window of dead space above."""
        return self.height() * (self.focus_height if self.synced else 0.13)

    def vfade(self, y: float) -> float:
        """Opacity multiplier by vertical distance from the focus band."""
        H = max(1, self.height())
        d = abs(y - H * self.focus_height) / (H * 0.62)

        if d <= 0.35:
            return 1.0

        t = min(1.0, (d - 0.35) / 0.65)
        f = max(0.0, 1.0 - t * t * (3 - 2 * t))

        return f + (0.62 - f) * self.browse if f < 0.62 else f

    def position(self, at: float | None = None) -> float:
        """Where the song is drawn, in this window's clock: at the time of the
        frame being made, or at `at` (mono) for whoever is told that time with
        it -- the frame's is up to a refresh or more away from now."""
        frozen = getattr(self.args, "freeze", None)

        if frozen is not None:
            return frozen

        if self.drag_frac is not None:
            to = self.drag_frac * self.clock.meta.get("length", 0.0)

            return to if self.join is None else self.joins.at(to, None)

        # Both clocks read for the frame's own time: the editor's was read
        # for "now", a frame earlier than it is seen.
        if at is None:
            at = self.frame_now()

        editor_at = self.editor_position(at)

        if editor_at is not None:
            # The file's own time: drawn less the global offset, as the
            # finished file will be (docs/notes, 2026-10-26).
            return editor_at - self.track_offset()

        pos = self.clock.position(at)

        return pos if self.join is None else self.joins.at(pos, at)

    def troll_aim(self, idx: int) -> int:
        """Which line the column scrolls to for the sung one (the off-by-one
        troll), re-rolled per line with stickiness."""
        lines = self.lines

        if idx < 0 or not lines or self.off_by_one <= 0:
            self.troll_skew, self.troll_at = 0, None

            return idx

        at = (idx, lines[idx].get("start") if idx < len(lines) else None)

        if at != self.troll_at:
            self.troll_at = at
            keep = self.off_by_one

            if self.troll_skew:
                keep = max(keep, 0.62)

            if random.random() >= min(0.95, keep):
                self.troll_skew = 0
            else:
                want = [-1, 1]

                random.shuffle(want)
                if self.troll_skew and random.random() < 0.75:
                    want.insert(0, self.troll_skew)

                self.troll_skew = next(
                    (d for d in want if 0 <= idx + d < len(lines)), 0)

        j = idx + self.troll_skew

        return j if 0 <= j < len(lines) else idx

    def searching_now(self) -> bool:
        """Whether the column is hunting for the lyrics (random bouts scaled by
        the knob); never while scrolling by hand or pinned."""
        if (self.searching <= 0 or not self.lines or not self.synced
                or not (self.render.scrolls
                        or getattr(self.render, "hunts", False))):
            self.search_until = self.search_next = 0.0

            return False

        now = mono()

        if now < self.user_scroll_until:
            self.search_until = 0.0
            self.search_next = now + 4.0

            return False

        if now < self.search_until:
            return True

        if not self.search_next:
            self.search_next = now + random.uniform(6.0, 20.0) / self.searching

            return False

        if now < self.search_next:
            return False

        self.search_next = 0.0
        self.search_until = now + random.uniform(3.0, 4.0 + 2.5 * self.searching)
        self.search_goal = self.scroll_target
        self.search_at = 0.0

        return True

    def _search_leg(self) -> None:
        """Somewhere else to look, across the song, and the pace in windows a
        second."""
        H = max(1.0, float(self.height()))
        lo = -H * 0.25
        hi = max(lo + H * 0.5, self.content_h - H * 0.30)
        mid = (lo + hi) / 2

        if random.random() < 0.75:
            a, b = (lo, mid) if self.scroll_target > mid else (mid, hi)
        else:
            a, b = lo, hi

        self.search_goal = random.uniform(a, b)
        self.search_speed = H * random.uniform(3.0, 7.0) * (0.75 + 0.25 * self.searching)

    def troll_search(self) -> float:
        """Travel between hunt places as a velocity, never stopping at one."""
        now = mono()
        dt = min(0.05, now - self.search_at) if self.search_at else 0.016
        self.search_at = now

        if not self.search_speed:
            self._search_leg()

        step = self.search_speed * dt

        for _ in range(8):
            left = self.search_goal - self.scroll_target

            if self.search_speed and step < abs(left):
                break

            self.scroll_target = self.search_goal
            step = max(0.0, step - abs(left))

            self._search_leg()

        left = self.search_goal - self.scroll_target

        if left:
            self.scroll_target += math.copysign(min(step, abs(left)), left)

        return self.scroll_target

    def instrumental(self) -> bool:
        """Nothing to show for this track and nothing still coming (the fetcher
        has finished asking, and was allowed to)."""
        return (bool(self.clock.tid) and not self.lines and not self.held()
                and self.clock.status != "Error"
                and self.fetcher.done == self.clock.tid
                and (mono() - self.track_at > SETTLE or self.fetcher._gave_up == self.clock.tid))

    def panel_width(self) -> float:
        """Left art panel width: collapsed on narrow windows and in compact
        mode, the whole window for a track with no lyrics."""
        if self.np_layout in ("bar", "backdrop"):
            return 0.0

        if self.instrumental() and (self.show_panel or self.np_layout == "card"):
            return float(self.width())

        if self.np_layout == "card":
            return self.width() * 0.42 if self.width() >= 980 else 0.0

        if self.view_mode != "regular" or not self.show_panel:
            return 0.0

        return self.width() * 0.42 if self.width() >= 980 else 0.0

    def margin(self) -> float:
        return max(28.0, self.width() * 0.034)

    def panel_x(self) -> float:
        """The panel's left edge, 0 unless sent to the other side or filling
        the window."""
        panel = self.panel_width()

        return self.width() - panel if panel and self.art_side == "right" else 0.0

    NP_MARGIN = {"bar": 0.083, "backdrop": 0.0625}

    def _lyr_x(self) -> float:
        """The lyric column's left edge: the panel where the panel is in the
        way, and the plain margin where it is not."""
        wide = self.NP_MARGIN.get(self.np_layout)

        if wide:
            side = self.review_side_w() if self.art_side == "right" else 0.0

            return side + self.width() * wide

        panel = self.panel_width()

        if panel and self.art_side != "right":
            return panel

        side = self.review_side_w() if self.art_side == "right" else 0.0

        return side + self.margin()

    def _lyr_width(self) -> float:
        wide = self.NP_MARGIN.get(self.np_layout)

        if wide:
            return self.width() * (1 - 2 * wide) - self.review_side_w()

        panel = self.panel_width()
        other = panel if panel and self.art_side == "right" else self.margin()
        side = self.review_side_w() if self.art_side != "right" else 0.0

        return self.width() - self._lyr_x() - other - side

    def line_ox(self, ln: dict, fm: QFontMetricsF, x0: float) -> float:
        """Left origin the line's row offsets are measured from. A backing-vocal
        indent pushes inward from whichever edge the line hangs off."""
        align = self.line_align(ln)
        indent = fm.height() * 0.55 if ln["background"] else 0.0

        return x0 + (0.0 if align == "centre" else (-indent if align == "right" else indent))

    def line_align(self, ln: dict) -> str:
        """The second voice of a duet hangs off the opposite side, whatever the
        base alignment is -- that contrast is the whole point of the flag."""
        if not ln["opposite"]:
            return self.align

        return {"left": "right", "centre": "right", "right": "left"}[self.align]

    @staticmethod
    def roman_align(ln: dict, align: str) -> str:
        """The romanisation under a right-to-left line reads left to right,
        but it belongs under its line: set it off the same edge the line
        starts from, which rtl_row has mirrored."""
        if align == "centre" or not LANG.is_rtl("".join(
                pc[2] for pc in ln.get("pieces") or ())):
            return align

        return "right" if align == "left" else "left"

    def wrap_pieces(self, pieces, fm: QFontMetricsF, width: float, align: str):
        """Timed fragments -> rows of (x, advance, text, start, end)."""
        return stamp_rows(wrap_shape(pieces, fm, width, align), pieces)

    def line_ink(self, ln: dict):
        """Everything about a line that changes the glyphs (no times, no line
        number), memoised on the line."""
        key = (self.roman, self.furigana, self.periodic, self._ink_gen)
        got = ln.get("_ink")

        if got is not None and got[0] == key:
            return got[1]

        out = self._line_ink(ln)
        ln["_ink"] = (key, out)

        return out

    def _line_ink(self, ln: dict):
        if ln.get("dots"):
            return ("dots",)

        if ln.get("credits"):
            return ("credits", tuple(ln["credits"]),
                    tuple(tuple(row) for row in (ln.get("credit_links") or ())),
                    bool(ln.get("opposite")))

        return (tuple((pc[2], bool(pc[3])) for pc in self.line_pieces(ln)),
                tuple((pc[2], bool(pc[3]))
                      for pc in (ln.get("pieces_roman") or ())),
                bool(ln.get("background")), bool(ln.get("opposite")),
                bool(self.furigana), self.periodic)

    def line_pieces(self, ln: dict):
        """Which script to lay out -- the original, or its romanisation."""
        if self.roman == "instead" and ln.get("pieces_roman"):
            base = ln["pieces_roman"]
        else:
            base = ln["pieces"] or [(ln["start"], ln["end"], ln["text"], False)]

        return self.periodic_pieces(ln, base, "_pt")

    def roman_pieces(self, ln: dict):
        """The romanisation set under the line, spelled the same way."""
        return self.periodic_pieces(ln, ln["pieces_roman"], "_ptr")

    def periodic_pieces(self, ln: dict, base, slot: str):
        """`base` re-cased or numbered for the periodic troll, kept on the line."""
        if self.periodic == "off":
            return base

        numbers = self.periodic in PT.NUMBERED
        got = ln.get(slot)

        if got is not None and got[0] is base and got[1] == numbers:
            return got[2]

        if numbers:
            texts = PT.numbered([pc[2] for pc in base],
                                [not pc[3] for pc in base])
            out = []

            for pc, txt in zip(base, texts):
                if not txt and out:         # all of it went into the symbol before
                    out[-1] = (out[-1][0], pc[1], out[-1][2], *pc[3:])
                else:
                    out.append((pc[0], pc[1], txt, *pc[3:]))

            ln[slot] = (base, numbers, out)

            return out

        # a piece not glued to the next ends its word, with no space written
        spelt, _ = PT.spell("".join(pc[2] + ("" if pc[3] else " ")
                                    for pc in base))
        out, at = [], 0

        for pc in base:
            out.append((pc[0], pc[1], spelt[at:at + len(pc[2])], *pc[3:]))
            at += len(pc[2]) + (0 if pc[3] else 1)

        ln[slot] = (base, numbers, out)

        return out

    def layout_line(self, idx: int, width: float):
        key = (idx, int(width), int(self.lyric_px()), self.align, self.roman,
               self.furigana, self.periodic)
        hit = self.layout_cache.get(key)

        if hit:
            return hit

        ln = self.lines[idx]
        fm = self.lyric_fm(ln["background"])

        if ln.get("dots"):
            out = ([], fm, fm.height() * 1.35, [], None, [], None)
            self.layout_cache[key] = out

            return out

        if ln.get("credits"):
            cfm = QFontMetricsF(self.credit_font())
            held = "⠀" * len(RD.FACE_GAP)
            rows = [(n, r.replace(held, RD.FACE_GAP))
                    for n, row in enumerate(ln["credits"])
                    for r in wrap_rows(cfm, row.replace(RD.FACE_GAP, held),
                                       width, maxrows=3, elide=False)]
            out = (rows, cfm, cfm.height() * (1.4 * len(rows) + 1.6),
                   [], None, [], None)
            self.layout_cache[key] = out

            return out

        align = self.line_align(ln)
        rows = self.wrap_pieces(self.line_pieces(ln), fm, width, align)
        ruby, rufm = self.ruby_rows(ln, rows, fm)
        h = len(rows) * (fm.height() * 1.06 + self.ruby_h(rufm))
        rrows, rfm = [], None

        if self.roman == "under" and ln.get("pieces_roman"):
            rfm = face_metrics(self.roman_font(ln))
            rrows = ReadRows(self.wrap_pieces(self.roman_pieces(ln), rfm, width,
                                              self.roman_align(ln, align)))
            rrows.ruby, rrows.rufm = self.roman_ruby(ln, rrows, rfm)

            h += (fm.height() * 0.10
                  + len(rrows) * (rfm.height() * 1.04 + self.ruby_h(rrows.rufm)))

        out = (rows, fm, h, rrows, rfm, ruby, rufm)
        self.layout_cache[key] = out

        return out

    def ruby_font(self, ln: dict) -> QFont:
        return self._small_face(0.26 if ln["background"] else 0.34)

    @staticmethod
    def ruby_h(rufm) -> float:
        return 0.0 if rufm is None else rufm.height() * 0.92

    @staticmethod
    def ruby_under(ruby) -> bool:
        """Whether these readings' band goes under the row (periodic troll)."""
        return getattr(ruby, "place", "over") == "under"

    def ruby_lead(self, ruh: float, ruby) -> float:
        """How far a row's text sits below its top: the reading band, unless
        the band goes under the row."""
        return 0.0 if self.ruby_under(ruby) else ruh

    def ruby_base(self, gy: float, fm, ruh: float, rufm, ruby) -> float:
        """The reading's baseline, from its row's text baseline."""
        place = getattr(ruby, "place", "over")

        if place == "under":
            return gy + fm.descent() + rufm.ascent() * 0.9

        if place == "corner":               # clear of the rise and the bob
            return gy - fm.capHeight() - fm.height() * 0.12

        return gy - fm.ascent() - ruh + rufm.ascent()

    @staticmethod
    def ruby_anchor(cx: float, read: str, rufm, ruby) -> float:
        """Where a reading belongs in its row: a top-right number starts
        where its symbol ends, so it is looked up just inside the symbol."""
        if getattr(ruby, "place", "over") == "corner":
            return cx - advance(rufm, read) / 2 - 1.0

        return cx

    def periodic_rows(self, rows, fm: QFontMetricsF, rufm) -> list:
        """Atomic numbers under or at the top right of their symbols; in
        numbers mode, the symbols under their numbers."""
        frags = [(r_i, x, txt, s, e) for r_i, row in enumerate(rows)
                 for x, _w, txt, s, e in row]
        where, text = [], []                # per character: (frag, offset)

        for k, f in enumerate(frags):
            if k and f[0] != frags[k - 1][0]:
                where.append(None)          # a row ends its word
                text.append("\n")

            where.extend((k, o) for o in range(len(f[2])))
            text.append(f[2])

        joined = "".join(text)
        place = "corner" if self.periodic == "top right" else "under"

        if self.periodic == "numbers":      # the numbers are the text; read them back
            marks = [(m.start(), m.end(), PT.SYMBOLS[int(m.group()) - 1])
                     for m in re.finditer(r"\d+", joined)
                     if 1 <= int(m.group()) <= len(PT.SYMBOLS)]
        else:
            marks = [(a, b, str(num)) for a, b, num in PT.spell(joined)[1]]

        out = [[] for _ in rows]

        for a, b, read in marks:
            ka, oa = where[a]
            kb, ob = where[b - 1]
            r_i, x, txt, s, e = frags[ka]
            left = x + advance(fm, txt[:oa])

            if frags[kb][0] == r_i:
                right = frags[kb][1] + advance(fm, frags[kb][2][:ob + 1])
            else:
                right = x + advance(fm, txt)

            cx = ((left + right) / 2 if place == "under"
                  else right + advance(rufm, read) / 2)  # see ruby_anchor

            out[r_i].append((cx, read, s, e))

        got = Readings(_spread(marks, rufm, (row[-1][0] + row[-1][1]) if row else 0.0)
                       for marks, row in zip(out, rows))
        got.place = place

        return got

    def ruby_rows(self, ln: dict, rows, fm: QFontMetricsF):
        """Readings placed over the characters they belong to, row by row,
        against the wrapped fragments."""
        if self.periodic in PT.READS and rows:
            rufm = face_metrics(self.ruby_font(ln))
            out = self.periodic_rows(rows, fm, rufm)

            if any(out):
                return out, rufm

        if not self.furigana or not rows or self.roman == "instead":
            return [], None

        japanese = ln.get("_ja", self.japanese)     # a joined column's lines say it of their own song

        if not japanese:
            return [], None

        frags = [e[2] for row in rows for e in row]

        try:
            ann = SL.ruby(frags, japanese, ("ja",))
        except Exception:
            return [], None

        if not any(ann):
            return [], None

        rufm = face_metrics(self.ruby_font(ln))
        out, k = [], 0

        for row in rows:
            marks = []

            for x, _w, txt, s, e in row:
                for a, b, read in ann[k]:
                    cx = x + advance(fm, txt[:a])
                    cw = advance(fm, txt[a:b])

                    marks.append((cx + cw / 2, read, s, e))

                k += 1

            edge = (row[-1][0] + row[-1][1]) if row else 0.0

            out.append(_spread(marks, rufm, edge))

        return out, rufm

    def roman_ruby(self, ln: dict, rrows, rfm: QFontMetricsF,
                   rufm=None) -> tuple:
        """The periodic readings for the romanisation's rows, if any."""
        if self.periodic not in PT.READS or not rrows:
            return (), None

        rufm = rufm or face_metrics(self.roman_ruby_font(ln))
        out = self.periodic_rows(rrows, rfm, rufm)

        return (out, rufm) if any(out) else ((), None)

    def roman_ruby_font(self, ln: dict) -> QFont:
        return self._small_face(0.20 if ln["background"] else 0.26)

    def roman_band(self, rrows) -> tuple:
        """(band height, readings, their metrics) for romanisation rows."""
        rufm = getattr(rrows, "rufm", None)

        return self.ruby_h(rufm), getattr(rrows, "ruby", ()), rufm

    def roman_font(self, ln: dict) -> QFont:
        return self._small_face(0.44 if ln["background"] else 0.60)

    def drift_of(self, key, x0: float, y0: float, w: float, h: float):
        """Physics state for one loose word, in absolute window position,
        heading from a hash of the key."""
        st = self.drift.get(key)

        if st is None:
            if (y0 + h < 0 or y0 > self.height()
                    or x0 + w < 0 or x0 > self.width()):
                return None

            n = hash(key)
            ang = (n % 6283) / 1000.0
            speed = 18.0 + (n >> 13) % 46
            st = [x0, y0,
                  math.cos(ang) * speed, math.sin(ang) * speed,
                  0.0, ((n >> 7) % 61 - 30) / 1.4, None, 0.0]
            self.drift[key] = st

        st[6] = (w, h)
        st[7] = mono()

        return st

    def step_drift(self) -> None:
        """Integrate the loose words. No gravity, so they only ever coast and
        bounce -- nothing accelerates them downward."""
        now = mono()
        dt = min(0.05, now - self.drift_at) if self.drift_at else 0.016
        self.drift_at = now

        if self.zero_g <= 0:
            if self.drift:
                self.drift.clear()

            return

        k = self.zero_g
        W, H = self.width(), self.height()

        for st in self.drift.values():
            if st[6] is None:
                continue

            (w, h), st[6] = st[6], None

            st[0] += st[2] * k * dt
            st[1] += st[3] * k * dt
            st[4] += st[5] * k * dt
            if st[0] < 0.0 or st[0] > W - w:
                st[0] = min(W - w, max(0.0, st[0]))
                st[2] = -st[2]

            if st[1] < 0.0 or st[1] > H - h:
                st[1] = min(H - h, max(0.0, st[1]))
                st[3] = -st[3]

        if len(self.drift) > 400:
            cut = now - 4.0

            for key in [k2 for k2, st in self.drift.items() if st[7] < cut]:
                self.drift.pop(key, None)

    MAX_FRAME_DT = 0.1

    EASE_HZ = 240.0

    def per_frame(self, k: float) -> float:
        """How far an ease of `k` per frame at EASE_HZ gets over the frame just
        gone, so eases run at one speed at any frame rate."""
        return 1.0 - (1.0 - k) ** (self.frame_dt * self.EASE_HZ)
