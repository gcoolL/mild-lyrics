"""The settings drawer drawn."""

from __future__ import annotations

import math
import traceback

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QLinearGradient, QPaintEngine, QPainter, QPainterPath,
    QPen, QPixmap, QRadialGradient,
)

import lyric_sources as LS
import plugins as PL
from drawing import gpu_canvas as GC, kawarp as KW
from online import discord_presence as DP
from system import keymap as KM
from renderers import TEXT
from ..defaults import CLEAR_MODES, PEOPLE_KEYS
from ..menu_tables import DRAWER_NAV, DRAWER_TABS, DRAWER_TILE_NAME, DRAWER_TILE_NOTE, PLUGIN_TEXT
from ..text_shapes import wrap_rows
from ..tuning import DRAWER_REFRESH, mono
from .drawer_picture import DrawerPicture


class DrawerPainting:
    """The settings drawer drawn."""

    def _dr_key(self, W: int, H: int, x0: int) -> tuple:
        """What the drawer is drawn from, but for what the pointer lights (_dr_lit)."""
        page = -1 if self.dr_query.text.strip() else self.dr_page()

        return (W, H, x0, self.nav_side, self.devicePixelRatioF(), self.dr_tab, page,
                self.dr_scroll, self.dr_kscroll, self.dr_nscroll, self._dr_rev)

    # Hits that look the same with the pointer on them.
    DR_UNLIT = ("drawer", "popover", "row")

    def _dr_lit(self) -> frozenset:
        """The rectangles drawn lit: the picked row's, and what is under the pointer."""
        pos = self.mouse_pos
        lit = {("hit", *r.getRect()) for r, what in self.dr_hits
               if what[0] not in self.DR_UNLIT and r.contains(pos)}

        if self.dr_tab == "settings":
            lit.update(("row", *rect.getRect()) for r, rect in self.dr_row_rects
                       if r.get("i") == self.menu_idx)

        return frozenset(lit)

    def _paint_drawer(self, p, W: int, H: int) -> None:
        """The settings drawer from a kept CPU picture: all of it redrawn when its size, page,
        scroll, input (_dr_rev) or shown values (_dr_said) change, and only the rectangles that
        lit or went out when the pointer moves."""
        g = self.dr_geometry(W, H)
        x0 = max(0, math.floor(g["box"].x() - 80 * g["u"]))
        x1 = min(W, math.ceil(g["box"].right() + 80 * g["u"]))
        now = mono()
        eng = p.paintEngine()
        gpu = eng is not None and eng.type() == QPaintEngine.Type.OpenGL2
        c = self._dr_cache

        if c is not None and c.banded == gpu and c.key == self._dr_key(W, H, x0):
            self.__dict__.update(c.state)

            # Checked now and then rather than redrawn on a clock: a redraw
            # is ~7ms, and ten a second were ten dropped frames a second.
            due = now - c.at >= DRAWER_REFRESH

            if not due or c.said == self._dr_said():
                if due:
                    c.at = now

                self._dr_relight(c, W, H)
                c.draw(p)
                return

            self._dr_memo_d = None          # changed with no input: rows may have too

        c = DrawerPicture(x0, x1 - x0, H, self.devicePixelRatioF() or 1.0, gpu)

        c.redraw(lambda pp, _shown: self._paint_drawer_now(pp, W, H))

        c.state = {k: getattr(self, k) for k in self.DRAWER_STATE if hasattr(self, k)}
        c.key, c.said, c.lit, c.at = self._dr_key(W, H, x0), self._dr_said(), self._dr_lit(), now
        self._dr_cache = c

        c.draw(p)

    def _dr_relight(self, c: DrawerPicture, W: int, H: int) -> None:
        """Bring the kept picture up to where the pointer is now."""
        lit = self._dr_lit()

        if lit == c.lit:
            return

        def paint(pp, shown: QRectF) -> None:
            self._dr_area = shown

            try:
                self._paint_drawer_now(pp, W, H)
            finally:
                self._dr_area = None

                self.__dict__.update(c.state)       # the rest was left out, its hits too

        areas: list[QRectF] = []

        for _what, *box in lit ^ c.lit:
            area = QRectF(*box)

            # A row and what is in it, or the row next to it, are drawn in one go.
            for near in [a for a in areas if a.adjusted(-4, -4, 4, 4).intersects(area)]:
                areas.remove(near)

                area = area.united(near)

            areas.append(area)

        for area in areas:
            c.redraw(paint, area)

        c.lit = lit

    def _dr_off(self, r: QRectF, over: float = 4.0) -> bool:
        """Whether `r` is clear of the part being redrawn (_dr_relight); False when all of it is."""
        area = self._dr_area

        return area is not None and not r.adjusted(-over, -over, over, over).intersects(area)

    def _dr_said(self) -> tuple:
        """Every value the drawer's rows show, as text: what can change with
        no input at all -- an update's progress, a cache's size, what GPU
        drawing fell back to."""
        if self.dr_tab == "song":
            return (self.art_gen,) + tuple(self.info_rows())

        if self.dr_tab == "plugins":
            return self.market.said()

        if self.dr_tab != "settings":
            return ()

        return tuple(self.dr_value_text(r) for r in getattr(self, "dr_rows_now", ())
                     if "key" in r and "kind" in r)

    def warm_drawer(self) -> None:
        """Draw the drawer once where nobody sees it, then once more with a
        search open, so neither the first open nor the first letter typed
        pays for fonts and values. Leaves the window as it found it."""
        if self.dr_open() or self.classic():
            return

        W, H = self.width(), self.height()

        if W < 50 or H < 50:
            return

        saved = {k: getattr(self, k) for k in self.DRAWER_STATE
                 if hasattr(self, k)}
        tab, query = self.dr_tab, self.dr_query.text
        pm = QPixmap(W, H)

        pm.fill(Qt.GlobalColor.transparent)

        pp = QPainter(pm)

        pp.setRenderHint(QPainter.RenderHint.Antialiasing)
        pp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        try:
            for q in (query, "e"):          # "e": nearly every row, every page's heading
                self.dr_tab = "settings" if q != query else tab

                self.dr_query.set_text(q)
                self._paint_drawer_now(pp, W, H)
                self._dr_said()             # the values a kept picture checks
        except Exception:
            traceback.print_exc()
        finally:
            pp.end()

            self.dr_tab = tab

            self.dr_query.set_text(query)
            for k, val in saved.items():
                setattr(self, k, val)

            self._dr_cache = None

    def _paint_drawer_now(self, p, W: int, H: int) -> None:
        g = self.dr_geometry(W, H)
        u, box = g["u"], g["box"]
        self.dr_hits = []
        self.dr_g = g

        p.save()
        if self.nav_side == "left":
            shade = QLinearGradient(box.right() + 80 * u, 0, box.right(), 0)
            band = QRectF(box.right(), 0, 80 * u, H)
            edge = box.right() - 1
        else:
            shade = QLinearGradient(box.x() - 80 * u, 0, box.x(), 0)
            band = QRectF(box.x() - 80 * u, 0, 80 * u, H)
            edge = box.x()

        shade.setColorAt(0.0, QColor(0, 0, 0, 0))
        shade.setColorAt(1.0, QColor(0, 0, 0, 90))
        p.fillRect(band, shade)
        p.fillRect(box, QColor(16, 16, 21, 226))
        p.fillRect(QRectF(edge, 0, 1, H), self.W(0.1))
        self.dr_hit(box, ("drawer",))
        if not self._dr_off(QRectF(box.x(), 0, box.width(), g["head_h"])):
            self._paint_dr_head(p, g)

        if self.dr_tab == "keys":
            self._paint_dr_keys(p, g)
        elif self.dr_tab == "song":
            self._paint_dr_song(p, g)
        elif self.dr_tab == "plugins":
            self.market.paint(p, g)
        else:
            if not self._dr_off(g["nav"]):
                self._paint_dr_nav(p, g)

            if not self._dr_off(g["content"]) or self.dr_sel is not None:
                self._paint_dr_content(p, g)

        if not self._dr_off(QRectF(box.x(), box.bottom() - g["foot_h"], box.width(), g["foot_h"])):
            self._paint_dr_foot(p, g)

        p.restore()

    def dr_hit(self, rect: QRectF, what: tuple) -> None:
        self.dr_hits.append((QRectF(rect), what))

    def _dr_pill(self, p, r: QRectF, fill, line=None, radius=None) -> None:
        p.setPen(QPen(line, 1) if line is not None else Qt.PenStyle.NoPen)
        p.setBrush(fill if fill is not None else Qt.BrushStyle.NoBrush)

        rad = r.height() / 2 if radius is None else radius

        p.drawRoundedRect(r, rad, rad)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _dr_text(self, p, r: QRectF, text: str, font, colour, align=None,
                 elide: bool = True) -> None:
        p.setFont(font)
        p.setPen(colour)

        if self._dr_off(r, r.height() if elide else max(r.width(), r.height())):
            return

        fm = QFontMetricsF(font)

        if elide:
            text = fm.elidedText(text, Qt.TextElideMode.ElideRight, r.width())

        p.drawText(r, int(align if align is not None else
                          Qt.AlignmentFlag.AlignLeft
                          | Qt.AlignmentFlag.AlignVCenter), text)

    def _dr_segmented(self, p, x: float, cy: float, opts, cur, u: float,
                      font, what, big: bool = False) -> QRectF:
        """Side-by-side buttons, the picked one filled. Returns its box."""
        fm = QFontMetricsF(font)
        padx, pady = (20 if big else 12) * u, (9 if big else 6) * u
        h = fm.height() + pady * 2
        widths = [fm.horizontalAdvance(str(o)) + padx * 2 for o in opts]
        inner = (4 if big else 3) * u
        total = sum(widths) + 2 * u * (len(opts) - 1) + inner * 2
        outer = QRectF(x, cy - h / 2 - inner, total, h + inner * 2)

        self._dr_pill(p, outer, self.W(0.07 if big else 0.08),
                      radius=(12 if big else 10) * u)

        ox = x + inner

        for o, w in zip(opts, widths):
            r = QRectF(ox, cy - h / 2, w, h)
            on = str(o) == str(cur)

            if on:
                self._dr_pill(p, r, self.W(0.92), radius=(9 if big else 7) * u)
            elif r.contains(self.mouse_pos):
                self._dr_pill(p, r, self.W(0.06), radius=(9 if big else 7) * u)

            self._dr_text(p, r, str(o), font,
                          QColor(20, 20, 25) if on else self.W(0.75),
                          Qt.AlignmentFlag.AlignCenter, elide=False)
            self.dr_hit(r, what + (o,))
            ox += w + 2 * u

        return outer

    def _paint_dr_head(self, p, g: dict) -> None:
        u, box = g["u"], g["box"]
        cy = (24 + 23) * u

        self._dr_segmented(p, box.x() + 28 * u, cy, list(DRAWER_TABS),
                           next((k for k, v in DRAWER_TABS.items()
                                 if v == self.dr_tab), "Settings"),
                           u, self.dr_font(18 * u, 700), ("dtab",), big=True)

        close = QRectF(box.right() - 24 * u - 40 * u, cy - 20 * u, 40 * u, 40 * u)
        hot = close.contains(self.mouse_pos)

        if hot:
            self._dr_pill(p, close, self.W(0.1))

        self._dr_text(p, close, "✕", self.dr_font(20 * u, 600),
                      self.W(1.0 if hot else 0.75), Qt.AlignmentFlag.AlignCenter,
                      elide=False)
        self.dr_hit(close, ("close",))
        p.fillRect(QRectF(box.x(), g["body"].y(), box.width(), 1), self.W(0.08))

    def _paint_dr_search(self, p, box: QRectF, u: float) -> None:
        """The search over the list of pages."""
        live = self.dr_searching

        self._dr_pill(p, box, QColor(0, 0, 0, 70),
                      QColor(234, 234, 234, 150) if live else self.W(0.16),
                      radius=9 * u)

        font = self.dr_font(14.5 * u, 600)

        self._dr_text(p, QRectF(box.x() + 10 * u, box.y(), 16 * u, box.height()),
                      "⌕", self.dr_font(16 * u, 600), self.W(0.55),
                      Qt.AlignmentFlag.AlignCenter, elide=False)

        inner = box.adjusted(30 * u, 0, -8 * u, 0)

        if live:
            p.setFont(font)
            p.setPen(TEXT)
            self._paint_field(p, self.dr_query, inner, QFontMetricsF(font),
                              "Search")
        else:
            self._dr_text(p, inner, self.dr_query.text or "Search", font,
                          self.W(0.92 if self.dr_query.text else 0.42))

        self.dr_hit(box, ("search",))

    def _dr_nav_follow(self, shown: list, tab: int, labh: float, step: float, room: float) -> None:
        """Scroll the list of pages so that page `tab` is in it."""
        at, seen = 0.0, None

        for k in shown:
            if DRAWER_NAV[k][0] != seen:
                seen = DRAWER_NAV[k][0]

                at += labh

            if k == tab:
                break

            at += step

        if at - labh < self.dr_nscroll:
            self.dr_nscroll = at - labh
        elif at + step > self.dr_nscroll + room:
            self.dr_nscroll = at + step - room

    def _dr_scrollbar(self, p, track: QRectF, frac: float, at: float) -> None:
        """The knob of a list showing `frac` of itself, scrolled `at` (0 to 1) of the way."""
        self._dr_pill(p, QRectF(track.x(), track.y() + track.height() * (1 - frac) * at,
                                track.width(), track.height() * frac), self.W(0.18))

    def _paint_dr_nav(self, p, g: dict) -> None:
        u, nav = g["u"], g["nav"]
        box = QRectF(nav.x() + 10 * u, nav.y() + 14 * u, nav.width() - 20 * u,
                     36 * u)

        self._paint_dr_search(p, box, u)

        nav = QRectF(nav.x(), box.bottom(), nav.width(),
                     nav.bottom() - box.bottom())
        f = self.dr_font(16 * u, 600)
        fg = self._dr_spaced(12 * u)
        rowh = QFontMetricsF(f).height() + 20 * u
        labh = QFontMetricsF(fg).height() + 22 * u
        shown = [k for k in range(len(DRAWER_NAV)) if self.dr_page_has(k)]
        groups = len({DRAWER_NAV[k][0] for k in shown})
        room = nav.height() - 20 * u
        total = (rowh + 2 * u) * len(shown) + labh * groups
        step = rowh + 2 * u                 # full size always: the nav scrolls
        span = max(0.0, total - room)
        self.dr_nscroll_max = span
        tab = -1 if self.dr_query.text.strip() else self.dr_page()

        if self.dr_nfollow and tab in shown and self._dr_area is None:
            self.dr_nfollow = False

            self._dr_nav_follow(shown, tab, labh, step, room)

        self.dr_nscroll = max(0.0, min(span, self.dr_nscroll))

        p.save()
        p.setClipRect(nav.adjusted(0, 6 * u, 0, -6 * u))

        y = nav.y() + 6 * u - self.dr_nscroll
        seen = None

        for k in shown:
            group, name, _items = DRAWER_NAV[k]

            if group != seen:
                seen = group

                self._dr_text(p, QRectF(nav.x() + 24 * u, y, nav.width() - 34 * u,
                                        labh - 7 * u), group.upper(), fg, self.W(0.4),
                              Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
                y += labh

            r = QRectF(nav.x() + 10 * u, y, nav.width() - 20 * u, rowh)

            y += step
            if r.bottom() < nav.y() or r.y() > nav.bottom() or self._dr_off(r):
                continue

            on = k == tab

            if on:
                self._dr_pill(p, r, self.W(0.13), radius=9 * u)
            elif r.intersected(nav).contains(self.mouse_pos):
                self._dr_pill(p, r, self.W(0.05), radius=9 * u)

            self._dr_text(p, r.adjusted(14 * u, 0, -6 * u, 0), name, f,
                          QColor(255, 255, 255) if on else self.W(0.62))
            self.dr_hit(r.intersected(nav), ("tab", k))

        p.restore()

        self.dr_nav_rect = QRectF(nav)

        if span > 1:
            self._dr_scrollbar(p, QRectF(nav.right() - 5 * u, nav.y() + 8 * u, 3 * u,
                                         nav.height() - 16 * u),
                               room / (room + span), self.dr_nscroll / span)

        p.fillRect(QRectF(nav.right(), nav.y(), 1, nav.height()), self.W(0.08))

    def _paint_dr_content(self, p, g: dict) -> None:
        u, cr = g["u"], g["content"]
        rows = self.dr_layout(g) if self._dr_area is None else self.dr_rows_now
        self.dr_rows_now = rows
        ftitle = self.dr_font(24 * u, 800)
        fnote = self.dr_font(14 * u, 500)
        name = DRAWER_NAV[self.dr_page()][1]
        query = self.dr_query.text.strip()

        if query:
            name = (f"Results for “{query}”" if rows
                    else f"Nothing matches “{query}”")

        top = 18 * u + QFontMetricsF(ftitle).height() + 10 * u
        note = ("Drag to reorder." if name == "Sources" else
                "Lines from one source, timing from another." if name == "Blends" else
                "Lines can use {line}, {next}, {title}, {artist} and {album}."
                if name == "Discord"
                else
                "Esc closes the settings." if query else PL.note(name))
        note_rows = wrap_rows(QFontMetricsF(fnote), note, cr.width() - 56 * u,
                              8 if PL.note(name) else 3) if note else []

        top += len(note_rows) * QFontMetricsF(fnote).height() * 1.25 + (
            10 * u if note_rows else 0)

        total = top + (rows[-1]["y"] + rows[-1]["h"] if rows else 0) + 24 * u
        span = max(0.0, total - cr.height())
        self.dr_scroll_max = span
        self.dr_scroll = max(0.0, min(span, self.dr_scroll))

        if self.dr_follow and self._dr_area is None:
            self.dr_follow = False
            at = next((r for r in rows if r.get("i") == self.menu_idx), None)

            if at is not None:
                ry = top + at["y"]

                if ry - self.dr_scroll < 0:
                    self.dr_scroll = max(0.0, ry - 8 * u)
                elif ry + at["h"] - self.dr_scroll > cr.height():
                    self.dr_scroll = min(span, ry + at["h"] - cr.height() + 8 * u)

        p.save()
        p.setClipRect(cr)

        oy = cr.y() - self.dr_scroll
        x0 = cr.x() + 16 * u

        self._dr_text(p, QRectF(x0 + 12 * u, oy + 18 * u, cr.width() - 56 * u,
                                QFontMetricsF(ftitle).height()),
                      name, ftitle, self.W(0.94))

        ny = oy + 18 * u + QFontMetricsF(ftitle).height() + 10 * u

        for line in note_rows:
            h = QFontMetricsF(fnote).height() * 1.25

            self._dr_text(p, QRectF(x0 + 12 * u, ny, cr.width() - 56 * u, h),
                          line, fnote, self.W(0.55))
            ny += h

        self.dr_row_rects = []
        popover = None

        for r in rows:
            rect = QRectF(x0, oy + top + r["y"], cr.width() - 32 * u, r["h"])

            if rect.bottom() < cr.y() - 4 or rect.y() > cr.bottom() + 4:
                if r.get("src"):
                    self.dr_row_rects.append((r, rect))

                continue

            self.dr_row_rects.append((r, rect))

            # An open list hangs below its row, over the others.
            if self._dr_off(rect, 0.0) and (self.dr_sel is None or r.get("key") != self.dr_sel):
                continue

            got = self._paint_dr_row(p, r, rect, u)

            if got:
                popover = got

        self._paint_dr_srcdrop(p, u)
        p.restore()
        if span > 1:
            self._dr_scrollbar(p, QRectF(cr.right() - 6 * u, cr.y() + 6 * u, 3 * u,
                                         cr.height() - 12 * u),
                               cr.height() / (cr.height() + span), self.dr_scroll / span)

        if popover is not None:
            self._paint_dr_popover(p, *popover)

    def _paint_dr_row(self, p, r: dict, rect: QRectF, u: float):
        """One row. Returns a popover to draw on top, if its list is open."""
        ctl = r["ctl"]

        if ctl == "rule":
            p.fillRect(QRectF(rect.x() + 12 * u, rect.center().y(),
                              rect.width() - 24 * u, max(1.0, u)), self.W(0.18))
            return None

        if ctl == "head":
            self._dr_text(p, QRectF(rect.x() + 12 * u, rect.y() + 20 * u,
                                    rect.width() - 24 * u,
                                    rect.height() - 26 * u),
                          r["head"].upper(), self._dr_spaced(13 * u),
                          self.W(0.55))
            return None

        key = r["key"]
        focus = r["i"] == self.menu_idx
        dragging = self.dr_srcdrag and self.dr_srcdrag.get("from") == r.get("src")

        if focus:
            self._dr_pill(p, rect, self.W(0.085), radius=10 * u)

        self.dr_hit(rect, ("row", r))

        hidden = r.get("hidden")
        wrap = ctl in ("tiles", "vizgrid", "people", "discord")

        if hidden:                          # a search hit DRAWER_WHEN leaves out
            fnote = self.dr_font(12.5 * u, 600)
            nh = QFontMetricsF(fnote).height() * 1.3
            ny = rect.y() + (8 + 24 + 2) * u if wrap else rect.bottom() - nh - 6 * u

            self._dr_text(p, QRectF(rect.x() + 12 * u, ny, rect.width() - 24 * u, nh),
                          f"Hidden · {hidden}", fnote, QColor(255, 196, 110))
            if not wrap:
                rect = QRectF(rect.x(), rect.y(), rect.width(), rect.height() - nh - 8 * u)

        if dragging or hidden:
            p.setOpacity(0.4 if dragging else 0.5)

        flab = self.dr_font(16.5 * u, 600)
        lx = rect.x() + 12 * u

        if r.get("src") is not None:
            grip = QRectF(lx, rect.center().y() - 15 * u, 22 * u, 30 * u)

            self._paint_dr_grip(p, grip, dragging, u)
            self.dr_hit(grip, ("grip", r))

            lx = grip.right() + 12 * u

        right = rect.right() - 12 * u
        cy = rect.y() + (8 + 12) * u if wrap else rect.center().y()
        fml = QFontMetricsF(flab)
        self._dr_want = lx + fml.horizontalAdvance(r["label"]) + 16 * u
        ctl_left = self._paint_dr_control(p, r, ctl, rect, right, cy, u) \
            if not wrap else right
        room = max(10.0, ctl_left - lx - 16 * u)
        lines = [r["label"]] if fml.horizontalAdvance(r["label"]) <= room \
            else wrap_rows(fml, r["label"], room, 2)
        lab_h = fml.height() * 1.1
        ly = cy - lab_h * len(lines) / 2

        for line in lines:
            self._dr_text(p, QRectF(lx, ly, room, lab_h), line, flab,
                          self.W(0.92))
            ly += lab_h

        pop = None

        if wrap:
            top = (8 + 24 + 10) * u

            if hidden:
                top += QFontMetricsF(self.dr_font(12.5 * u, 600)).height() * 1.3 + 2 * u

            below = QRectF(rect.x() + 12 * u, rect.y() + top,
                           rect.width() - 24 * u, rect.height() - top)

            if ctl == "tiles":
                self._paint_dr_tiles(p, r, below, u)
            elif ctl == "vizgrid":
                self._paint_dr_vizgrid(p, r, below, u)
            elif ctl == "discord":
                self._paint_dr_discord(p, r, below, u)
            else:
                self._paint_dr_people(p, r, below, u)
        elif ctl == "select" and self.dr_sel == key:
            pop = (r, self._dr_sel_rect, u)

        p.setOpacity(1.0)
        return pop

    def _paint_dr_grip(self, p, grip: QRectF, dragging: bool, u: float) -> None:
        """The six dots a source row is dragged by."""
        if grip.contains(self.mouse_pos) or dragging:
            self._dr_pill(p, grip, self.W(0.1), radius=5 * u)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.W(0.55))
        for gy in (-8, 0, 8):
            for gx in (-4, 4):
                p.drawEllipse(QPointF(grip.center().x() + gx * u,
                                      grip.center().y() + gy * u),
                              2 * u, 2 * u)

        p.setBrush(Qt.BrushStyle.NoBrush)

    def _dr_spaced(self, px: float) -> QFont:
        f = self.dr_font(px, 700)

        f.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
        return f

    def _paint_dr_control(self, p, r, ctl, rect, right, cy, u) -> float:
        """The control at the right of a one-line row. Returns its left edge."""
        if ctl == "switch":
            return self._paint_dr_switch(p, r, right, cy, u)

        if ctl == "seg":
            return self._paint_dr_seg(p, r, right, cy, u)

        if ctl == "select":
            return self._paint_dr_select(p, r, right, cy, u)

        if ctl == "slider":
            return self._paint_dr_slider(p, r, right, cy, u)

        if ctl == "button":
            return self._paint_dr_button(p, r, rect, right, cy, u)

        if ctl == "field":
            box = QRectF(right - 220 * u, cy - 18 * u, 220 * u, 36 * u)

            self._paint_dr_field(p, r, box, u)
            return box.x()

        return right

    def _dr_note_w(self, note: str, u: float) -> float:
        return QFontMetricsF(self.dr_font(14 * u, 500)).horizontalAdvance(note) + 4

    def _paint_dr_note(self, p, note: str, w: float, left: float, cy: float, u: float) -> float:
        """What a setting came to ("GPU" for auto), said at the left of its control, `w` wide.
        Returns the new left edge."""
        self._dr_text(p, QRectF(left - 12 * u - w, cy - 12 * u, w, 24 * u), note,
                      self.dr_font(14 * u, 500), self.W(0.55))
        return left - (12 * u + w)

    def _paint_dr_fitted(self, p, note: str, left: float, cy: float, u: float) -> float:
        """The same, no wider than the label leaves: the note is elided, the name of the setting
        is not. Left out where that is next to nothing."""
        w = min(self._dr_note_w(note, u), left - 12 * u - self._dr_want)

        return self._paint_dr_note(p, note, w, left, cy, u) if w >= 40 * u else left

    def _paint_dr_switch(self, p, r, right, cy, u) -> float:
        on = bool(self.menu_get(r["key"]))
        box = QRectF(right - 46 * u, cy - 13 * u, 46 * u, 26 * u)

        self._dr_pill(p, box, self.W(0.92) if on else self.W(0.18))

        knob = 20 * u
        x = box.right() - 3 * u - knob if on else box.x() + 3 * u

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 22, 27) if on else self.W(0.75))
        p.drawEllipse(QRectF(x, box.y() + 3 * u, knob, knob))
        p.setBrush(Qt.BrushStyle.NoBrush)
        self.dr_hit(box.adjusted(-6 * u, -6 * u, 6 * u, 6 * u), ("toggle", r))

        said = self.dr_value_text(r)

        return box.x() if said in ("on", "off") else self._paint_dr_fitted(p, said, box.x(), cy, u)

    def _paint_dr_seg(self, p, r, right, cy, u) -> float:
        font = self.dr_font(14.5 * u, 600)
        opts = self.dr_options(r)
        box = self._dr_segmented(p, right - self._dr_seg_w(opts, font, u), cy, opts,
                                 self.dr_current(r), u, font, ("pick", r))
        note = self.dr_value_text(r).partition(" · ")[2]

        if not note:
            return box.x()

        return self._paint_dr_note(p, note, self._dr_note_w(note, u), box.x(), cy, u)

    def _paint_dr_select(self, p, r, right, cy, u) -> float:
        font = self.dr_font(15 * u, 600)
        fm = QFontMetricsF(font)
        now = self.dr_current(r)
        w = max(170 * u, min(260 * u, fm.horizontalAdvance(now) + 60 * u))
        h = fm.height() + 16 * u
        box = QRectF(right - w, cy - h / 2, w, h)
        hot = box.contains(self.mouse_pos) or self.dr_sel == r["key"]

        self._dr_pill(p, box, self.W(0.13 if hot else 0.08), self.W(0.16), radius=9 * u)
        self._dr_text(p, box.adjusted(14 * u, 0, -30 * u, 0), now, font, self.W(0.92))
        self._dr_text(p, QRectF(box.right() - 26 * u, box.y(), 16 * u, h),
                      "▾", self.dr_font(12 * u, 600), self.W(0.7),
                      Qt.AlignmentFlag.AlignCenter, elide=False)
        self.dr_hit(box, ("open", r))

        self._dr_sel_rect = box
        note = self.dr_value_text(r).partition(" · ")[2] if r["kind"] == "choice" else ""

        return self._paint_dr_fitted(p, note, box.x(), cy, u) if note else box.x()

    def _paint_dr_slider(self, p, r, right, cy, u) -> float:
        lo, hi = r["spec"][0], r["spec"][1]
        frac = max(0.0, min(1.0, (self.menu_get(r["key"]) - lo) / max(1e-9, hi - lo)))
        value_w = 84 * u

        self._dr_text(p, QRectF(right - value_w, cy - 12 * u, value_w, 24 * u),
                      self.dr_value_text(r), self.dr_font(15 * u, 600), self.W(0.85),
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                      elide=False)

        w = getattr(self, "_dr_track", 170 * u)
        track = QRectF(right - value_w - 14 * u - w, cy - 2 * u, w, 4 * u)

        self._dr_pill(p, track, self.W(0.16))
        self._dr_pill(p, QRectF(track.x(), track.y(), w * frac, track.height()), self.W(0.86))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawEllipse(QPointF(track.x() + w * frac, cy + 1 * u), 8 * u, 8 * u)
        p.setBrush(TEXT)
        p.drawEllipse(QPointF(track.x() + w * frac, cy), 7 * u, 7 * u)
        p.setBrush(Qt.BrushStyle.NoBrush)
        self.dr_hit(QRectF(track.x() - 8 * u, cy - 11 * u, w + 16 * u, 22 * u),
                    ("slider", r, QRectF(track)))
        return track.x() - 8 * u

    def _paint_dr_button(self, p, r, rect, right, cy, u) -> float:
        verb, note, danger, off = self.dr_action_look(r)
        font = self.dr_font(15 * u, 700)
        fm = QFontMetricsF(font)
        w = fm.horizontalAdvance(verb) + 32 * u
        h = fm.height() + 16 * u
        box = QRectF(right - w, cy - h / 2, w, h)
        hot = box.contains(self.mouse_pos) and not off

        if off:
            p.setOpacity(0.4)

        self._dr_pill(p, box, self.W(0.14 if hot else 0.06),
                      QColor(240, 150, 140, 115) if danger else self.W(0.2), radius=9 * u)
        self._dr_text(p, box, verb, font, QColor(240, 150, 140) if danger else TEXT,
                      Qt.AlignmentFlag.AlignCenter, elide=False)
        p.setOpacity(1.0)
        if not off:
            self.dr_hit(box, ("run", r))

        if not note:
            return box.x()

        note_w = min(self._dr_note_w(note, u), rect.width() * 0.35)

        if r["key"] in ("pick_fetched_dir", "pick_download_dir"):       # a folder's end says most
            note = QFontMetricsF(self.dr_font(14 * u, 500)).elidedText(
                note, Qt.TextElideMode.ElideLeft, note_w)

        return self._paint_dr_note(p, note, note_w, box.x(), cy, u)

    def _paint_dr_field(self, p, r, box: QRectF, u: float, hint: str = "") -> None:
        """A text box, typed into where it is rather than in a window of its
        own; see DRAWER_FIELDS."""
        key, kind = r["key"], r["kind"]
        live = self.editing and self.edit_mode == self._editor_for(key, kind)

        self._dr_pill(p, box, QColor(0, 0, 0, 64),
                      QColor(234, 234, 234, 150) if live else self.W(0.16),
                      radius=9 * u)

        f = self.dr_font(15 * u, 600)
        inner = box.adjusted(12 * u, 0, -12 * u, 0)

        if live:
            p.setFont(f)
            p.setPen(TEXT)
            self._paint_field(p, self.edit_field, inner, QFontMetricsF(f))
        else:
            v = self.menu_get(key)

            if kind == "secret":
                shown, dim = ("•" * 10, False) if v else ("not set", True)
            elif key in PEOPLE_KEYS:
                named = ", ".join(LS.name_list(v))
                shown, dim = (named, False) if named else ("nobody", True)
            elif key in DP.TEXT_KEYS:
                shown, dim = (str(v), False) if v else (
                    "Mild Lyrics' own" if key == "discord_app" else "empty",
                    True)
            elif key in PLUGIN_TEXT:
                shown, dim = (str(v), False) if v else ("empty", True)
            else:
                shown, dim = (str(v), False) if v else (f"auto ({self.family.replace(GC.ALIAS, '')})",
                                                         True)

            self._dr_text(p, inner, shown, f, self.W(0.4 if dim else 0.92))

        self.dr_hit(box, ("field", r))

    def _paint_dr_people(self, p, r, box: QRectF, u: float) -> None:
        who = self.this_sync_by()
        name = str((who or {}).get("name") or "").strip()
        f = self.dr_font(14.5 * u, 700)
        fm = QFontMetricsF(f)
        on = bool(who and self.on_people(r["key"], who))
        label = (f"{name} added" if on else f"Add {name}") if name \
            else "No maker named"
        bw = fm.horizontalAdvance(label) + 24 * u
        btn = QRectF(box.right() - bw, box.y(), bw, 38 * u)
        field = QRectF(box.x(), box.y(), box.width() - bw - 10 * u, 38 * u)

        self._paint_dr_field(p, r, field, u)

        dim = on or not name

        if dim:
            p.setOpacity(0.45)

        hot = btn.contains(self.mouse_pos) and not dim

        self._dr_pill(p, btn, self.W(0.14 if hot else 0.06), self.W(0.2),
                      radius=9 * u)
        self._dr_text(p, btn, label, f, TEXT, Qt.AlignmentFlag.AlignCenter,
                      elide=False)
        p.setOpacity(1.0)
        self.dr_hit(btn, ("maker", r))

    @staticmethod
    def dr_tile_grid(n: int) -> tuple[int, int]:
        """(tiles across, rows): one row up to four, two rows past that, so a
        tile's note has room."""
        across = n if n <= 4 else -(-n // 2)

        return max(1, across), -(-n // max(1, across)) or 1

    def _paint_dr_tiles(self, p, r, box: QRectF, u: float) -> None:
        opts = self.dr_options(r)
        cur = self.dr_current(r)
        gap = 10 * u
        across, tr = self.dr_tile_grid(len(opts))
        colw = (box.width() - gap * (across - 1)) / across
        rowh = box.height() / tr
        fl = self.dr_font(14.5 * u, 700)
        fn = self.dr_font(12.5 * u, 500)
        fmn = QFontMetricsF(fn)

        for k, o in enumerate(opts):
            x = box.x() + (k % across) * (colw + gap)
            top = box.y() + (k // across) * rowh
            pic = QRectF(x, top, colw, 62 * u)
            col = QRectF(x, top, colw, rowh - 6 * u)
            on = o == cur

            self._paint_tile_pic(p, o, pic, u)
            # Lit over the whole tile, which is what a click takes -- and what
            # the kept drawer picture watches for a hover (_dr_key).
            p.setPen(QPen(TEXT if on else self.W(0.12 if not col.contains(
                self.mouse_pos) else 0.3), 2 * u))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(pic.adjusted(u, u, -u, -u), 9 * u, 9 * u)

            ty = pic.bottom() + 7 * u

            self._dr_text(p, QRectF(x, ty, colw, 18 * u),
                          DRAWER_TILE_NAME.get(o, o), fl,
                          QColor(255, 255, 255) if on else self.W(0.8))
            ty += 19 * u
            for line in wrap_rows(fmn, DRAWER_TILE_NOTE.get(o, ""), colw, 3):
                self._dr_text(p, QRectF(x, ty, colw, fmn.height() * 1.3), line,
                              fn, self.W(0.5))
                ty += fmn.height() * 1.3

            self.dr_hit(col, ("pick", r, o))

    def _paint_tile_pic(self, p, o: str, pic: QRectF, u: float) -> None:
        """A small kept picture of a background or layout tile, keyed by what
        it reads and its sub-pixel offset."""
        t = p.deviceTransform()

        if t.type().value > t.TransformationType.TxScale.value:
            self._draw_tile_pic(p, o, pic, u)
            return

        dpr = t.m11() or 1.0
        dev = t.map(pic.topLeft())
        fx = round((dev.x() - math.floor(dev.x())) * 8) / 8
        fy = round((dev.y() - math.floor(dev.y())) * 8) / 8
        pal = tuple(c.rgba() for c in (self.palette or [])[:3])
        key = (o, round(pic.width() * 8), round(pic.height() * 8),
               round(u * 1000), round(dpr * 1000), fx, fy, pal,
               self.art_gen if o == "kawarp" else 0)          # drawn from the cover itself
        cache = self.__dict__.setdefault("_tile_pics", {})
        pm = cache.get(key)

        if pm is None:
            if len(cache) > 48:
                cache.clear()

            pm = QPixmap(math.ceil(fx + pic.width() * dpr) + 1,
                         math.ceil(fy + pic.height() * dpr) + 1)

            pm.setDevicePixelRatio(dpr)
            pm.fill(Qt.GlobalColor.transparent)

            pp = QPainter(pm)

            pp.setRenderHint(QPainter.RenderHint.Antialiasing)
            pp.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            pp.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            try:
                self._draw_tile_pic(pp, o, QRectF(fx / dpr, fy / dpr,
                                                  pic.width(), pic.height()), u)
            finally:
                pp.end()

            cache[key] = pm

        p.drawPixmap(QPointF(pic.x() - fx / dpr, pic.y() - fy / dpr), pm)

    def _draw_tile_pic(self, p, o: str, pic: QRectF, u: float) -> None:
        path = QPainterPath()

        path.addRoundedRect(pic, 9 * u, 9 * u)
        p.save()
        p.setClipPath(path)
        p.fillRect(pic, QColor(20, 20, 24))

        L = lambda a: QColor(234, 234, 234, int(a * 255))  # noqa: E731

        def blob(cx, cy, rad, col, a=1.0):
            gr = QRadialGradient(QPointF(pic.x() + pic.width() * cx,
                                         pic.y() + pic.height() * cy),
                                 rad * pic.width())
            c = QColor(col)

            c.setAlphaF(a)
            gr.setColorAt(0.0, c)

            c2 = QColor(col)

            c2.setAlphaF(0.0)
            gr.setColorAt(1.0, c2)
            p.fillRect(pic, QBrush(gr))

        def bar(x, y, w, h, a, from_right=None):
            rr = QRectF(pic.x() + x * u, pic.y() + y * u,
                        (pic.width() - x * u - from_right * u) if from_right
                        is not None else w * u, h * u)

            self._dr_pill(p, rr, L(a), radius=2 * u)

        pal = self.palette or []
        c0 = pal[0] if len(pal) > 0 else QColor("#7a3b5c")
        c1 = pal[1] if len(pal) > 1 else QColor("#28506f")
        c2 = pal[2] if len(pal) > 2 else QColor("#c9852f")

        if o == "kawarp" and self.art_bg and not KW.usable():
            img = KW.render(KW.prepare(self.art_bg.toImage()),
                            *KW.grid(int(pic.width()), int(pic.height()), 64), 40.0)

            p.drawImage(pic, img, QRectF(img.rect()))
        elif o in ("art", "kawarp"):
            p.fillRect(pic, QColor("#1b1420"))
            blob(0.25, 0.3, 0.6, c0)
            blob(0.8, 0.7, 0.6, c1)
        elif o == "mesh":
            p.fillRect(pic, QColor("#140f18"))
            blob(0.25, 0.35, 0.38, c0)
            blob(0.72, 0.65, 0.4, c1)
            blob(0.6, 0.15, 0.3, c2)
        elif o == "solid":
            p.fillRect(pic, QColor(18, 18, 22))
        elif o in CLEAR_MODES:
            s = 6 * u

            for yy in range(int(pic.height() / s) + 1):
                for xx in range(int(pic.width() / s) + 1):
                    p.fillRect(QRectF(pic.x() + xx * s, pic.y() + yy * s, s, s),
                               QColor(28, 28, 34) if (xx + yy) % 2
                               else QColor(42, 42, 49))

            if o == "clear-framed":
                p.fillRect(QRectF(pic.x(), pic.y(), pic.width(), 9 * u),
                           QColor(58, 58, 66))
        elif o == "panel":
            bar(10, 12, 26, 26, 0.35)
            bar(48, 14, 0, 4, 0.35, 10)
            bar(48, 26, 0, 6, 0.8, 20)
            bar(48, 40, 0, 4, 0.35, 16)
            bar(10, 44, 26, 2, 0.5)
        elif o == "card":
            card = QRectF(pic.x() + 7 * u, pic.y() + 7 * u, 34 * u,
                          pic.height() - 14 * u)

            self._dr_pill(p, card, L(0.14), L(0.25), radius=5 * u)
            bar(12, 11, 24, 22, 0.4)
            bar(50, 18, 0, 6, 0.8, 10)
            bar(50, 32, 0, 4, 0.35, 18)
        elif o == "bar":
            bar(12, 10, 0, 6, 0.8, 12)
            bar(12, 22, 0, 4, 0.35, 24)

            dock = QRectF(pic.x() + 5 * u, pic.bottom() - 17 * u,
                          pic.width() - 10 * u, 12 * u)

            self._dr_pill(p, dock, L(0.2), L(0.3), radius=4 * u)
        elif o == "backdrop":
            blob(0.3, 0.4, 0.65, c0, 0.8)
            bar(10, 8, 22, 3, 0.5)
            bar(10, 22, 0, 7, 0.85, 12)
            bar(10, 35, 0, 5, 0.35, 22)
            bar(10, (pic.height() / u) - 9, 0, 2, 0.45, 10)

        p.restore()

    def _paint_dr_vizgrid(self, p, r, box: QRectF, u: float) -> None:
        opts = ["off"] + list(r["spec"])
        cols = 5
        gap = 6 * u
        cw = (box.width() - gap * (cols - 1)) / cols
        f = self.dr_font(14 * u, 600)

        for k, o in enumerate(opts):
            rr = QRectF(box.x() + (k % cols) * (cw + gap),
                        box.y() + (k // cols) * 40 * u, cw, 34 * u)
            on = (not self.viz) if o == "off" else (bool(self.viz)
                                                     and self.viz_mode == o)
            hot = rr.contains(self.mouse_pos)

            self._dr_pill(p, rr, self.W(0.92) if on else self.W(0.1 if hot else 0.06),
                          TEXT if on else self.W(0.14), radius=8 * u)
            self._dr_text(p, rr, o, f, QColor(20, 20, 25) if on else self.W(0.8),
                          Qt.AlignmentFlag.AlignCenter, elide=False)
            self.dr_hit(rr, ("viz", r, o))

    def _paint_dr_popover(self, p, r, anchor: QRectF, u: float) -> None:
        """The open ▾ list, over everything else in the drawer."""
        opts = self.dr_options(r)
        cur = self.dr_current(r)
        f = self.dr_font(15 * u, 600)
        fm = QFontMetricsF(f)
        rowh = fm.height() + 16 * u
        w = max(200 * u, anchor.width(),
                max(fm.horizontalAdvance(str(o)) for o in opts) + 60 * u)
        h = len(opts) * (rowh + u) + 10 * u
        g = self.dr_g
        x = max(g["box"].x() + 12 * u,
                min(anchor.right(), g["box"].right() - 12 * u) - w)
        y = anchor.bottom() + 6 * u

        if y + h > g["body"].bottom():
            y = max(g["body"].y() + 4 * u, anchor.y() - 6 * u - h)

        box = QRectF(x, y, w, h)

        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawRoundedRect(box.translated(0, 10 * u), 11 * u, 11 * u)
        self._dr_pill(p, box, QColor(30, 30, 37, 250), self.W(0.14), radius=11 * u)
        self.dr_hit(box, ("popover",))

        yy = box.y() + 5 * u

        for k, o in enumerate(opts):
            rr = QRectF(box.x() + 5 * u, yy, w - 10 * u, rowh)
            on = o == cur
            hot = rr.contains(self.mouse_pos) or k == self.dr_sel_at

            if on or hot:
                self._dr_pill(p, rr, self.W(0.1 if hot else 0.08), radius=7 * u)

            self._dr_text(p, QRectF(rr.x() + 12 * u, rr.y(), 16 * u, rowh),
                          "✓" if on else "", self.dr_font(13 * u, 700), TEXT)
            self._dr_text(p, rr.adjusted(36 * u, 0, -8 * u, 0), str(o), f,
                          self.W(0.92))
            self.dr_hit(rr, ("opt", r, o))
            yy += rowh + u

        p.restore()

    def _paint_dr_srcdrop(self, p, u: float) -> None:
        """Where a dragged source would land: a line between two rows."""
        dg = self.dr_srcdrag

        if not dg or dg.get("over") is None:
            return

        for r, rect in self.dr_row_rects:
            if r.get("src") == dg["over"] and dg["over"] != dg["from"]:
                y = rect.bottom() + u if dg["below"] else rect.y() - u

                p.fillRect(QRectF(rect.x() + 8 * u, y - u, rect.width() - 16 * u,
                                  2 * u), TEXT)

    def _paint_dr_foot(self, p, g: dict) -> None:
        u, box = g["u"], g["box"]
        top = box.bottom() - g["foot_h"]

        p.fillRect(QRectF(box.x(), top, box.width(), 1), self.W(0.1))

        x = box.x() + 28 * u
        y = top + 16 * u

        self._dr_text(p, QRectF(x, y, box.width() * 0.5, 22 * u), "Interface",
                      self.dr_font(16.5 * u, 700), self.W(0.94))
        self._dr_text(p, QRectF(x, y + 22 * u, box.width() * 0.5, 20 * u),
                      "Shared with the TTML Editor", self.dr_font(13.5 * u, 500),
                      self.W(0.55))

        f = self.dr_font(14.5 * u, 600)
        w = self._dr_seg_w(["New", "Classic"], f, u) + 4 * u

        self._dr_segmented(p, box.right() - 28 * u - w, y + 21 * u,
                           ["New", "Classic"], "New", u, f, ("iface",))

        info = KM.current(self.keymap).get("info") or ""
        hint = ("↑↓ pick   ←→ change   Tab next page   Enter runs   Esc closes"
                if self.dr_tab == "settings" else
                "Click a row to copy it, a link to open it (right-click: its id)   Other keys work as usual   "
                + (f"{info} closes   " if info else "") + "Esc closes"
                if self.dr_tab == "song" else
                "Type to search   Tab All · Installed · Updates   ↑↓ scroll   "
                "Esc closes"
                if self.dr_tab == "plugins" else
                "Click a key, then press the new one   H closes   Esc closes")

        self._dr_text(p, QRectF(x, y + 54 * u, box.width() - 56 * u, 20 * u),
                      hint, self.dr_font(13.5 * u, 500), self.W(0.45))
