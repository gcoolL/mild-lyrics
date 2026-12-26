"""Questions asked inside the window."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPen

from renderers import TEXT
from ..text_shapes import wrap_rows


class Dialogues:
    """Questions asked inside the window."""

    # ------------------------------------------------------------ dialogues
    # A question the settings need answered, asked inside the window in the
    # new interface rather than in a window of the system's own: it looks like
    # the rest of the app, it cannot end up behind the player, and it keeps
    # the lyrics in view. The classic interface keeps the system dialogues.
    def ask(self, dlg: dict) -> None:
        """Put a question up. `dlg` holds: title, body (paragraphs), yes, no, danger,
        default_no; alt: (label, fn), a third button; input, ph, need; pick: [(section, [(key, label, change)])];
        ok(dlg) / cancel(dlg). own: one Home draws and answers itself (Onboarding.ob_ask)."""
        if self.dlg is not None and self.dlg.get("own"):
            self.dlg["then"] = dlg              # after it: that one has to be answered

            return

        dlg = dict(dlg)
        dlg["ticked"] = {k: True for _s, rows in dlg.get("pick") or []
                         for k, _l, _c in rows}

        if "input" in dlg:
            self.dlg_field.set_text(str(dlg.get("input") or ""))
            self.dlg_field.select_all()

        self.dlg_scroll = 0.0
        self.dlg = dlg
        self.dr_sel = None

        self.update()

    def dlg_done(self, ok: bool) -> None:
        dlg = self.dlg

        if dlg is None:
            return

        if "input" in dlg:
            dlg["input"] = self.dlg_field.text

        if ok and dlg.get("need") and not str(dlg.get("input") or "").strip():
            return

        self.dlg = None
        fn = dlg.get("ok" if ok else "cancel")

        if fn:
            fn(dlg)

        self.update()

    def _paint_dialogue(self, p, W: int, H: int) -> None:
        dlg = self.dlg

        if dlg.get("own"):
            self.homep().paint_ask(p, W, H)
            return

        u = self.dr_u(W, H)
        self.dlg_hits = []

        p.fillRect(self.rect(), QColor(6, 6, 9, 140))

        w = min(W - 32.0, 620 * u)
        ft = self.dr_font(25 * u, 800)
        fb = self.dr_font(16.5 * u, 500)
        fbtn = self.dr_font(16 * u, 700)
        fmt, fmb = QFontMetricsF(ft), QFontMetricsF(fb)
        inner = w - 60 * u
        title = wrap_rows(fmt, dlg.get("title", ""), inner, 3)
        paras = [wrap_rows(fmb, t, inner, 12) for t in dlg.get("body") or []]
        body_h = sum(len(r) * fmb.height() * 1.5 for r in paras) + \
            max(0, len(paras) - 1) * 12 * u
        field_h = (fmb.height() + 24 * u) if "input" in dlg else 0.0
        pick = dlg.get("pick") or []
        fp = self.dr_font(16 * u, 600)
        fmp = QFontMetricsF(fp)
        pick_h = sum(34 * u + len(rows) * (fmp.height() + 18 * u)
                     for _s, rows in pick)
        head_h = 28 * u + len(title) * fmt.height() * 1.15 + 14 * u
        foot_h = (24 + 26) * u + QFontMetricsF(fbtn).height() + 22 * u
        want = head_h + body_h + (16 * u + field_h if field_h else 0) + \
            (8 * u + pick_h if pick else 0)
        h = min(H - 32.0, 860 * u, want + foot_h)
        box = QRectF((W - w) / 2, (H - h) / 2, w, h)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 110))
        p.drawRoundedRect(box.translated(0, 24 * u), 20 * u, 20 * u)
        self._dr_pill(p, box, QColor(22, 22, 28, 244), self.W(0.14), radius=20 * u)
        self.dlg_hits.append((box, ("box",)))

        y = box.y() + 28 * u

        for line in title:
            self._dr_text(p, QRectF(box.x() + 30 * u, y, inner, fmt.height() * 1.15),
                          line, ft, self.W(0.96))
            y += fmt.height() * 1.15

        y += 14 * u

        view = QRectF(box.x(), y, w, box.bottom() - foot_h - y)
        span = max(0.0, want - head_h - view.height())
        self.dlg_scroll = max(0.0, min(span, self.dlg_scroll))

        p.save()
        p.setClipRect(view)

        yy = view.y() - self.dlg_scroll

        for rows in paras:
            for line in rows:
                self._dr_text(p, QRectF(box.x() + 30 * u, yy, inner,
                                        fmb.height() * 1.5), line, fb,
                              self.W(0.8))
                yy += fmb.height() * 1.5

            yy += 12 * u

        if "input" in dlg:
            yy += 4 * u

            r = QRectF(box.x() + 30 * u, yy, inner, field_h)

            self._dr_pill(p, r, QColor(0, 0, 0, 77), self.W(0.25), radius=10 * u)

            fi = self.dr_font(17 * u, 600)

            p.setFont(fi)
            p.setPen(TEXT)
            self._paint_field(p, self.dlg_field, r.adjusted(14 * u, 0, -14 * u, 0),
                              QFontMetricsF(fi), dlg.get("ph", ""))
            self.dlg_hits.append((r, ("field",)))
            yy += field_h + 12 * u

        for section, rows in pick:
            self._dr_text(p, QRectF(box.x() + 30 * u, yy + 12 * u, inner, 18 * u),
                          section.upper(), self._dr_spaced(13 * u), self.W(0.5))
            yy += 34 * u
            for key, label, change in rows:
                r = QRectF(box.x() + 30 * u, yy, inner, fmp.height() + 16 * u)

                self._paint_dlg_tick(p, r, label, change, bool(dlg["ticked"].get(key)), fp, u)

                if r.intersects(view):          # scrolled out of sight is not there to press
                    self.dlg_hits.append((r.intersected(view), ("tick", key)))

                yy += r.height() + 2 * u

        p.restore()

        self._paint_dlg_buttons(p, box, fbtn, u)

    def _paint_dlg_tick(self, p, r: QRectF, label: str, change: str, on: bool, font: QFont, u: float) -> None:
        """One row to leave ticked or not: its box, its name, and what it would change to."""
        if r.contains(self.mouse_pos):
            self._dr_pill(p, r, self.W(0.07), radius=9 * u)

        tick = QRectF(r.x() + 10 * u, r.center().y() - 10 * u, 20 * u, 20 * u)

        p.setPen(QPen(TEXT if on else self.W(0.4), 1.5 * u))
        p.setBrush(TEXT if on else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(tick, 5 * u, 5 * u)
        p.setBrush(Qt.BrushStyle.NoBrush)

        if on:
            self._dr_text(p, tick, "✓", self.dr_font(13 * u, 800),
                          QColor(20, 20, 25), Qt.AlignmentFlag.AlignCenter,
                          elide=False)

        small = self.dr_font(15 * u, 600)
        change_w = min(r.width() * 0.5, QFontMetricsF(small).horizontalAdvance(change) + 6)

        self._dr_text(p, QRectF(r.right() - 10 * u - change_w, r.y(), change_w, r.height()),
                      change, small, self.W(0.65),
                      Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._dr_text(p, QRectF(tick.right() + 12 * u, r.y(),
                                r.width() - change_w - 60 * u, r.height()),
                      label, font, self.W(0.92))

    def _paint_dlg_buttons(self, p, box: QRectF, font: QFont, u: float) -> None:
        dlg = self.dlg
        fmbt = QFontMetricsF(font)
        bh = fmbt.height() + 22 * u
        by = box.bottom() - 26 * u - bh
        yes, no = dlg.get("yes", "OK"), dlg.get("no", "Cancel")
        yw = fmbt.horizontalAdvance(yes) + 44 * u
        nw = fmbt.horizontalAdvance(no) + 40 * u
        yr = QRectF(box.right() - 30 * u - yw, by, yw, bh)
        nr = QRectF(yr.x() - 10 * u - nw, by, nw, bh)
        danger, dno = dlg.get("danger"), dlg.get("default_no")
        blocked = dlg.get("need") and not self.dlg_field.text.strip()
        red = QColor(232, 120, 105)

        self._dr_pill(p, nr, TEXT if dno else QColor(0, 0, 0, 0), self.W(0.22),
                      radius=11 * u)
        self._dr_text(p, nr, no, font, QColor(20, 20, 25) if dno else TEXT,
                      Qt.AlignmentFlag.AlignCenter, elide=False)
        if blocked:
            p.setOpacity(0.4)

        fill = red if danger else (self.W(0.1) if dno else TEXT)

        self._dr_pill(p, yr, fill, red if danger else (self.W(0.22) if dno else TEXT),
                      radius=11 * u)
        self._dr_text(p, yr, yes, font,
                      QColor(20, 10, 10) if danger else (TEXT if dno
                                                         else QColor(20, 20, 25)),
                      Qt.AlignmentFlag.AlignCenter, elide=False)
        p.setOpacity(1.0)
        self.dlg_hits.append((nr, ("no",)))
        self.dlg_hits.append((yr, ("yes",)))
        if dlg.get("alt"):                  # a third way, at the left: (label, what it does)
            aw = fmbt.horizontalAdvance(dlg["alt"][0]) + 40 * u
            ar = QRectF(box.x() + 30 * u, by, aw, bh)

            self._dr_pill(p, ar, QColor(0, 0, 0, 0), self.W(0.22), radius=11 * u)
            self._dr_text(p, ar, dlg["alt"][0], font, TEXT, Qt.AlignmentFlag.AlignCenter, elide=False)
            self.dlg_hits.append((ar, ("alt",)))

    # A question that need not stop everything (a listener's suggestion): a
    # card in the bottom-right corner. Only its buttons take clicks; keys and
    # clicks elsewhere go on to the window as usual.
    def nudge_ask(self, dlg: dict) -> None:
        """Put a corner question up: title, body, yes, no, ok(dlg) / cancel(dlg)."""
        self.nudge = dict(dlg)
        self.nudge_hits = []

        self.update()

    def nudge_done(self, ok: bool) -> None:
        nd, self.nudge = self.nudge, None
        self.nudge_hits = []
        fn = nd and nd.get("ok" if ok else "cancel")

        if fn:
            fn(nd)

        self.update()

    def nudge_at(self, pos):
        """What of the corner card is under pos: "yes", "no", "box" or None."""
        if self.nudge is None or pos is None:
            return None

        for rect, w in reversed(self.nudge_hits):
            if rect.contains(pos):
                return w

        return None

    def _paint_nudge(self, p, W: int, H: int) -> None:
        nd = self.nudge
        u = self.dr_u(W, H)
        self.nudge_hits = []
        ft = self.dr_font(20 * u, 800)
        fb = self.dr_font(17.5 * u, 500)
        fbtn = self.dr_font(17 * u, 700)
        fmt, fmb, fmbt = QFontMetricsF(ft), QFontMetricsF(fb), QFontMetricsF(fbtn)
        pad = 22 * u
        w = min(W - 32.0, 460 * u)
        inner = w - 2 * pad
        body = [r for t in nd.get("body") or [] for r in wrap_rows(fmb, t, inner, 2)][:3]
        bh = fmbt.height() + 20 * u
        h = pad + fmt.height() * 1.2 + len(body) * fmb.height() * 1.35 + 14 * u + bh + pad
        lift = (H * 0.122 + max(14.0, H * 0.033) + 12
                if self.np_layout == "bar" and not self.overlay() else 0.0)
        room = self.dr_free(W)[1]
        box = QRectF(room - w - 16 * u, H - h - 16 * u - lift, w, h)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 90))
        p.drawRoundedRect(box.translated(0, 10 * u), 16 * u, 16 * u)
        self._dr_pill(p, box, QColor(22, 22, 28, 246), self.W(0.16), radius=16 * u)
        self.nudge_hits.append((box, "box"))

        y = box.y() + pad

        self._dr_text(p, QRectF(box.x() + pad, y, inner, fmt.height() * 1.2),
                      nd.get("title", ""), ft, self.W(0.96))
        y += fmt.height() * 1.2
        for line in body:
            self._dr_text(p, QRectF(box.x() + pad, y, inner, fmb.height() * 1.35),
                          line, fb, self.W(0.8))
            y += fmb.height() * 1.35

        yes, no = nd.get("yes", "OK"), nd.get("no", "Cancel")
        yw = fmbt.horizontalAdvance(yes) + 32 * u
        nw = fmbt.horizontalAdvance(no) + 28 * u
        by = box.bottom() - pad - bh
        yr = QRectF(box.right() - pad - yw, by, yw, bh)
        nr = QRectF(yr.x() - 8 * u - nw, by, nw, bh)
        over = None

        if self.mouse_pos is not None:
            over = "yes" if yr.contains(self.mouse_pos) else (
                "no" if nr.contains(self.mouse_pos) else None)

        self._dr_pill(p, nr, self.W(0.08) if over == "no" else QColor(0, 0, 0, 0),
                      self.W(0.22), radius=10 * u)
        self._dr_text(p, nr, no, fbtn, TEXT, Qt.AlignmentFlag.AlignCenter, elide=False)
        p.setOpacity(0.88 if over == "yes" else 1.0)
        self._dr_pill(p, yr, TEXT, TEXT, radius=10 * u)
        self._dr_text(p, yr, yes, fbtn, QColor(20, 20, 25),
                      Qt.AlignmentFlag.AlignCenter, elide=False)
        p.setOpacity(1.0)
        self.nudge_hits.append((nr, "no"))
        self.nudge_hits.append((yr, "yes"))

    def dlg_press(self, ev) -> None:
        if self.dlg.get("own"):
            self.homep().press(ev)
            return

        pos = ev.position()
        what = None

        for rect, w in reversed(self.dlg_hits):
            if rect.contains(pos):
                what = w

                break

        if what is None:
            self.dlg_done(False)
            return

        if what[0] == "yes":
            self.dlg_done(True)
        elif what[0] == "no":
            self.dlg_done(False)
        elif what[0] == "alt":
            fn, self.dlg = self.dlg["alt"][1], None

            fn()
        elif what[0] == "tick":
            t = self.dlg["ticked"]
            t[what[1]] = not t.get(what[1])
        elif what[0] == "field":
            if self.dlg_field.press(pos, bool(ev.modifiers()
                                              & Qt.KeyboardModifier.ShiftModifier)):
                self.field_drag = self.dlg_field

        self.update()

    def dlg_key(self, ev) -> None:
        if self.dlg.get("own"):
            self.homep().key(ev)
            return

        k = ev.key()

        if k == Qt.Key.Key_Escape:
            self.dlg_done(False)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.dlg_done(not self.dlg.get("default_no")
                          or "input" in self.dlg)
        elif "input" in self.dlg:
            self.field_key(self.dlg_field, ev)

        self.update()
