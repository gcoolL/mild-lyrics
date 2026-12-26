"""Inks, and what is drawn over the lyrics: the resume button, toasts, help."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPen

from system import keymap as KM
from renderers import TEXT
from ..menu_tables import HELP_MARGIN, HELP_SECTIONS
from ..text_shapes import face_metrics
from ..tuning import mono


class Notices:
    """Inks, and what is drawn over the lyrics: the resume button, toasts, help."""

    def credit_font(self) -> QFont:
        return self._weigh(QFont(self.family, max(9, int(self.lyric_px() * 0.30))), QFont.Weight.DemiBold)

    def sung_colour(self, ln: dict | None = None) -> QColor:
        """The sung fill colour: white unless set; 'auto' lifts a tint from the
        cover; a duet's second voice may have its own."""
        if ln is not None and ln.get("opposite"):
            if self.duet_colour == "white":
                return QColor(TEXT)

            return self._duet_tint(ln)

        if self._sung is not None:
            return self._sung

        c = self.line_palette(ln)[0]
        h, s, v, _ = c.getHsv()

        return QColor.fromHsv(h, min(90, int(s * 0.45)), 255)

    def glow_colour(self, ln: dict | None = None) -> QColor:
        """The ink a line's halo is drawn in: its sung colour at full value."""
        h, sat, _v, a = self.sung_colour(ln).getHsv()

        if getattr(self, "glow_tint", "word") == "white":
            return QColor(255, 255, 255, a)

        return QColor.fromHsv(h, sat, 255, a)

    def glow_tint_of(self, ln: dict | None) -> QColor | None:
        """The tint for a glow cut in flat white, or None to leave it white."""
        return (None if getattr(self, "glow_tint", "word") == "white"
                else self.glow_colour(ln))

    def base_colour(self, ln: dict) -> QColor:
        """The unsung pen: white, except a duet's second voice on an untimed
        line in an otherwise timed document (never in a static one)."""
        if not (ln.get("opposite") and self.duet_colour != "white"
                and ln.get("start") is None and self.synced):
            return TEXT

        h, sat, _v, _a = self._duet_tint(ln).getHsv()

        return QColor.fromHsv(h, sat, TEXT.value())

    def line_palette(self, ln: dict | None) -> list:
        """The cover colours a line is drawn in: its own song's, where a crossfade has two songs
        in the column (lyric_join)."""
        return (self.joins.palette(ln) if ln is not None and "_song" in ln else None) or self.palette

    def _duet_tint(self, ln: dict | None = None) -> QColor:
        """The second voice's fill. A palette entry away from the lead's, so the
        two still belong to the same cover rather than one being pasted on.

        Falls back to the lead's own colour on a single-colour cover, where
        palette[1] does not exist and there is no second tint to be had.
        """
        if self._duet_rgb is not None:
            return self._duet_rgb

        pal = self.line_palette(ln)
        c = pal[min(1, len(pal) - 1)] if pal else TEXT
        h, s, v, _ = c.getHsv()

        return QColor.fromHsv(h, min(140, int(s * 0.8)), 255)

    def _paint_resume(self, p, W: int, H: int) -> None:
        """The Resume button, under the lyrics while they are held by hand."""
        text = "Resume auto-scroll"
        f = self.ui_font(max(11, W * 0.011), QFont.Weight.DemiBold)
        fm = face_metrics(f)
        w, h = fm.horizontalAdvance(text) + 40, fm.height() + 20
        x0, lw = self._lyr_x(), self._lyr_width()
        lift = (H * 0.122 + max(14.0, H * 0.033) + 12
                if self.np_layout == "bar" else 0.0)
        y = H - h - max(24.0, H * 0.04) - lift

        for top in (self._pill_top, self._np_floor):
            if top is not None:
                y = min(y, top - h - 10)

        box = QRectF(x0 + (lw - w) / 2, y, w, h)
        hov = self.mouse_pos is not None and box.contains(self.mouse_pos)

        p.setPen(QColor(234, 234, 234, 70 if hov else 45))
        p.setBrush(QColor(44, 44, 52, 240) if hov else QColor(24, 24, 29, 225))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.setFont(f)
        p.setPen(QColor(234, 234, 234, 245))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

        self.resume_rect = box

    FOCUS_GUIDE = 1.6           # s the Current line position guide stays up after a change

    focus_guide_until = 0.0

    def _paint_focus_guide(self, p, H: int) -> None:
        """Current line position, shown: a line where the sung line's middle
        sits, labelled, fading out FOCUS_GUIDE after the last change."""
        a = min(1.0, (self.focus_guide_until - mono()) / 0.4)

        if a <= 0.0:
            return

        y = round(H * self.focus_height) + 0.5
        lo, hi = self.dr_free(self.width())
        x0 = max(lo + 16, self._lyr_x())
        w = min(hi - 16, self._lyr_x() + self._lyr_width()) - x0

        if w < 80:
            x0, w = lo + 16, hi - lo - 32

        u = max(1.0, H / 900)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        pen = QPen(QColor(255, 255, 255, int(170 * a)), 1.5 * u)

        pen.setDashPattern([6, 4])
        p.setPen(pen)
        p.drawLine(QPointF(x0, y), QPointF(x0 + w, y))

        f = self.ui_font(max(10, 12 * u), QFont.Weight.DemiBold)
        fm = face_metrics(f)
        text = f"Current line · {self.focus_rise:.2f}"
        bw, bh = fm.horizontalAdvance(text) + 20 * u, fm.height() + 8 * u
        box = QRectF(x0, y - bh - 6 * u, bw, bh)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(24, 24, 29, int(225 * a)))
        p.drawRoundedRect(box, bh / 2, bh / 2)
        p.setFont(f)
        p.setPen(QColor(234, 234, 234, int(240 * a)))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        p.restore()

    def _paint_toast(self, p, W: int, H: int) -> None:
        left = self.toast_until - mono()
        a = min(1.0, left / 0.35)
        f = self.ui_font(max(11, W * 0.011))
        fm = face_metrics(f)
        w = fm.horizontalAdvance(self.toast_text) + 36
        h = fm.height() + 18
        lo, hi = self.dr_free(W)
        room = hi - lo
        w = min(w, room - 24)
        lift = (H * 0.122 + max(14.0, H * 0.033) + 12
                if self.np_layout == "bar" and not self.overlay() else 0.0)
        y = H - h - max(38.0, H * 0.085) - lift

        for top in (self._pill_top, self._np_floor):
            if top is not None:
                y = min(y, top - h - 10)

        box = QRectF(lo + (room - w) / 2, y, w, h)

        p.setPen(QColor(234, 234, 234, int(45 * a)))
        p.setBrush(QColor(24, 24, 29, int(235 * a)))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.setFont(f)
        p.setPen(QColor(234, 234, 234, int(240 * a)))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter),
                   fm.elidedText(self.toast_text, Qt.TextElideMode.ElideRight,
                                 box.width() - 24))

    def _help_fit(self, W: int, H: int, rows: list, head: float,
                  tries: tuple, force: bool = False):
        """A Keys panel layout for `rows` that fits, or None: column counts in
        `tries`, sizes largest first; `force` returns the last try."""
        base = max(11.0, W * 0.0105)
        got = None

        for px in (base, base * 0.92, base * 0.84, base * 0.76):
            f = self.ui_font(max(9.0, px))
            fk = self.ui_font(max(9.0, px), QFont.Weight.Black)
            fm, fmk = face_metrics(f), face_metrics(fk)
            rowh = fm.height() * 1.62
            keyw = max(fmk.horizontalAdvance(k) for k, _ in rows) + 20
            descw = max(fm.horizontalAdvance(d) for _, d in rows) + 24
            colw = keyw + descw

            for cols in tries:
                n = (len(rows) + cols - 1) // cols
                got = {"rows": rows, "cols": cols, "f": f, "fk": fk,
                       "rowh": rowh, "keyw": keyw, "descw": descw, "colw": colw,
                       "head": head, "lines": n,
                       "w": colw * cols + 56, "h": n * rowh + head + 24}

                if (got["w"] <= W - 2 * HELP_MARGIN
                        and got["h"] <= H - 2 * HELP_MARGIN):
                    return got

        return got if force else None

    def help_layout(self, W: int, H: int) -> dict:
        """What the Keys panel draws at this window size: everything if it
        fits, else a section at a time with tabs."""
        th = face_metrics(self.help_title_font(W)).height()
        tab_h = face_metrics(self.ui_font(max(10, W * 0.0095),
                                          QFont.Weight.Bold)).height() + 10
        sections = KM.help_rows(self.keymap)
        every = [row for _name, rows in sections for row in rows]
        whole = self._help_fit(W, H, every, max(62.0, 20 + th + 16), (2, 3))

        if whole is not None:
            return {**whole, "tabs": [], "tab": -1, "th": th}

        tab = max(0, min(len(sections) - 1, self.help_tab))
        rows = sections[tab][1]
        got = self._help_fit(W, H, rows, max(100.0, 20 + th + 10 + tab_h + 16),
                             (2, 1), force=True)

        return {**got, "tabs": [n for n, _r in sections], "tab": tab,
                "th": th}

    def help_title_font(self, W: int) -> QFont:
        return self.ui_font(max(12, W * 0.0125), QFont.Weight.Black)

    def help_tab_step(self, delta: int) -> None:
        """Round the sections, and only where they are on show."""
        n = len(HELP_SECTIONS)
        self.help_tab = (max(0, self.help_tab) + delta) % n

        self.update()

    def _paint_help(self, p, W: int, H: int) -> None:
        m = self.help_layout(W, H)
        box = QRectF(0, 0, m["w"], m["h"])

        box.moveCenter(QPointF(W / 2, H / 2))
        p.fillRect(self.rect(), QColor(6, 6, 9, 175))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(20, 20, 25, 240))
        p.drawRoundedRect(box, 18, 18)
        p.setFont(self.help_title_font(W))
        p.setPen(TEXT)
        p.drawText(QRectF(box.x(), box.y() + 20, box.width(), m["th"]),
                   int(Qt.AlignmentFlag.AlignCenter), "Keys")

        self.help_tab_rects = []

        if m["tabs"]:
            ft = self.ui_font(max(10, W * 0.0095), QFont.Weight.Bold)
            fmt = face_metrics(ft)
            pads = [fmt.horizontalAdvance(t) + 26 for t in m["tabs"]]
            x = box.x() + (box.width() - sum(pads)) / 2
            y = box.y() + 20 + m["th"] + 10

            p.setFont(ft)
            for i, (name, wide) in enumerate(zip(m["tabs"], pads)):
                r = QRectF(x, y, wide, fmt.height() + 10)
                on = i == m["tab"]

                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 30) if on
                           else QColor(0, 0, 0, 0))
                p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
                p.setPen(QColor(234, 234, 234, 235 if on else 120))
                p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), name)
                self.help_tab_rects.append((i, r))
                x += wide

        keyw, descw, colw, rowh = m["keyw"], m["descw"], m["colw"], m["rowh"]

        for i, (k, d) in enumerate(m["rows"]):
            cx = box.x() + 28 + (i % m["cols"]) * colw
            cy = box.y() + m["head"] + (i // m["cols"]) * rowh

            p.setFont(m["fk"])
            p.setPen(QColor(234, 234, 234, 235))
            p.drawText(QRectF(cx, cy, keyw, rowh), int(Qt.AlignmentFlag.AlignLeft), k)
            p.setFont(m["f"])
            p.setPen(QColor(234, 234, 234, 150))
            p.drawText(QRectF(cx + keyw, cy, descw, rowh),
                       int(Qt.AlignmentFlag.AlignLeft), d)
