"""The drawer's keys and song tabs."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFontMetricsF, QPainterPath, QPen

from system import keymap as KM
from renderers import TEXT
from ..text_shapes import wrap_rows


class DrawerTabs:
    """The drawer's keys and song tabs."""

    # ---------------------------------------------------------- the keys tab
    def dr_key_rows(self) -> list:
        """[(section, [(what, [(slot, key) or fixed label, ...]), ...])]; a
        row named like the one before joins it, as help_rows does (F + F11)."""
        out = []

        for section, rows in KM.TABLE:
            got = []

            for desc, slots in rows:
                chips = [slots] if isinstance(slots, str) else list(slots)

                if got and got[-1][0] == desc:
                    got[-1][1].extend(chips)
                else:
                    got.append((desc, chips))

            out.append((section, got))

        return out

    def _paint_dr_keys(self, p, g: dict) -> None:
        u, body = g["u"], g["body"]
        x0, w = body.x() + 28 * u, body.width() - 56 * u
        fi = self.dr_font(14 * u, 500)
        fmi = QFontMetricsF(fi)
        fd = self.dr_font(16 * u, 500)
        fn = self.dr_font(13 * u, 500)
        fc = self.dr_font(14.5 * u, 700)
        fmc = QFontMetricsF(fc)
        bf = self.dr_font(14.5 * u, 700)
        bw = QFontMetricsF(bf).horizontalAdvance("Back to the defaults") + 28 * u
        intro = wrap_rows(fmi, "Click a key to change it, then press the new one. "
                          "Backspace leaves it with no key, Esc keeps it as it "
                          "was.", w - bw - 16 * u, 4)
        lay, y = [], 14 * u
        ih = max(len(intro) * fmi.height() * 1.4, 36 * u)

        lay.append(("intro", y, ih))
        y += ih
        if self.dr_news:
            lay.append(("news", y + 12 * u, 36 * u))
            y += 48 * u

        self.dr_key_secs = []

        for section, rows in self.dr_key_rows():
            self.dr_key_secs.append(y)
            lay.append(("sec", y, 18 * u + 22 * u, section))
            y += 40 * u
            for desc, slots in rows:
                notes = [self.dr_notes[c[0]] for c in slots
                         if not isinstance(c, str) and c[0] in self.dr_notes]
                h = max(44 * u, fmi.height() + 8 * u + (len(notes) * 18 * u))

                lay.append(("row", y, h, desc, slots, notes))
                y += h

        total = y + 24 * u
        span = max(0.0, total - body.height())
        self.dr_scroll_max = span
        self.dr_kscroll = max(0.0, min(span, self.dr_kscroll))

        p.save()
        p.setClipRect(body)

        oy = body.y() - self.dr_kscroll

        for item in lay:
            kind, iy, ih = item[0], oy + item[1], item[2]

            if iy > body.bottom() or iy + ih < body.y():
                continue

            if kind == "intro":
                ty = iy

                for line in intro:
                    self._dr_text(p, QRectF(x0, ty, w - bw - 16 * u,
                                            fmi.height() * 1.4),
                                  line, fi, self.W(0.6))
                    ty += fmi.height() * 1.4

                btn = QRectF(x0 + w - bw, iy, bw, 36 * u)
                hot = btn.contains(self.mouse_pos)

                self._dr_pill(p, btn, self.W(0.14 if hot else 0.06), self.W(0.2),
                              radius=9 * u)
                self._dr_text(p, btn, "Back to the defaults", bf, TEXT,
                              Qt.AlignmentFlag.AlignCenter, elide=False)
                self.dr_hit(btn, ("keys_default",))
            elif kind == "news":
                r = QRectF(x0, iy, w, ih)

                self._dr_pill(p, r, self.W(0.08), radius=9 * u)
                self._dr_text(p, r.adjusted(12 * u, 0, -12 * u, 0), self.dr_news,
                              self.dr_font(14 * u, 600), self.W(0.9))
            elif kind == "sec":
                self._dr_text(p, QRectF(x0, iy + 18 * u, w, 20 * u),
                              item[3].upper(), self._dr_spaced(14 * u),
                              self.W(0.55))
            else:
                desc, slots, notes = item[3], item[4], item[5]

                p.fillRect(QRectF(x0, iy + ih - 1, w, 1), self.W(0.06))

                cx = x0 + w
                rects = []

                for c in reversed(slots):
                    fixed = isinstance(c, str)
                    c = c if fixed else c[0]
                    cap = self.dr_capture == c
                    key = c if fixed else KM.current(self.keymap).get(c, "")
                    label = "Press a key…" if cap else (key or "no key")
                    cw = max(34 * u, fmc.horizontalAdvance(label) + 20 * u)

                    cx -= cw
                    rects.append((c, QRectF(cx, iy + ih / 2 - 14 * u, cw, 28 * u),
                                  label, fixed, cap, bool(key)))
                    cx -= 6 * u

                for c, r, label, fixed, cap, has in rects:
                    if cap:
                        self._dr_pill(p, r, TEXT, TEXT, radius=6 * u)
                    elif fixed:
                        pass
                    else:
                        hot = r.contains(self.mouse_pos)

                        if has:
                            self._dr_pill(p, r, self.W(0.16 if hot else 0.1),
                                          self.W(0.16), radius=6 * u)
                        else:
                            pen = QPen(self.W(0.3), 1, Qt.PenStyle.DashLine)

                            p.setPen(pen)
                            p.setBrush(self.W(0.06) if hot else Qt.BrushStyle.NoBrush)
                            p.drawRoundedRect(r, 6 * u, 6 * u)
                            p.setBrush(Qt.BrushStyle.NoBrush)

                    self._dr_text(p, r, label, fc,
                                  QColor(20, 20, 25) if cap else
                                  self.W(0.55) if fixed else
                                  TEXT if has else self.W(0.5),
                                  Qt.AlignmentFlag.AlignCenter, elide=False)
                    if not fixed:
                        self.dr_hit(r, ("chip", c))

                dy = iy + (ih - fmi.height() - len(notes) * 18 * u) / 2

                self._dr_text(p, QRectF(x0, dy, cx - x0 - 8 * u, fmi.height() + 4),
                              desc, fd, self.W(0.85))
                for note in notes:
                    dy += 18 * u
                    self._dr_text(p, QRectF(x0, dy + 4 * u, cx - x0 - 8 * u, 18 * u),
                                  note, fn, self.W(0.5))

        p.restore()

    # ------------------------------------------------------- the song tab
    # What the classic interface shows as the "This song" box, as a tab of
    # the drawer: the cover and the names on top, then the same rows
    # (info_rows) under headings. A click on any of them copies it, as the
    # box always has.
    SONG_HEAD = ("Title", "Artist", "Album")

    SONG_GROUPS = (
        ("Lyrics", ("Lyrics", "Language", "Lines", "Romanised", "Songwriters",
                    "Source", "Credited")),
        ("Timing", ("Track offset", "Resume hold", "Measured")),
        ("Audio analysis", ("Analysis", "Spectral")),
        ("Playback", ("Output", "Player", "Sound quality", "Audio", "Music video", "Track id")),
    )

    # A row's name where its heading would say it twice.
    SONG_SAY = {"Lyrics": "Sync"}

    def dr_song_groups(self) -> tuple[dict, list]:
        """({Title/Artist/Album: value}, [(heading, [(key, value), ...])])."""
        rows = self.info_rows()
        head = {k: v for k, v in rows if k in self.SONG_HEAD}
        placed = {k for _h, keys in self.SONG_GROUPS for k in keys}
        out = [(name, [(k, v) for k, v in rows if k in keys])
               for name, keys in self.SONG_GROUPS]
        rest = [(k, v) for k, v in rows
                if k not in placed and k not in self.SONG_HEAD]

        if rest:
            out.append(("More", rest))

        return head, [(name, got) for name, got in out if got]

    def _paint_dr_song(self, p, g: dict) -> None:
        u, body = g["u"], g["body"]
        x0, w = body.x() + 28 * u, body.width() - 56 * u
        head, groups = self.dr_song_groups()
        ft = self.dr_font(26 * u, 800)
        fa = self.dr_font(17 * u, 600)
        fb = self.dr_font(15 * u, 500)
        fk = self.dr_font(15 * u, 600)
        fv = self.dr_font(15.5 * u, 500)
        fmt, fma, fmb = QFontMetricsF(ft), QFontMetricsF(fa), QFontMetricsF(fb)
        fmv = QFontMetricsF(fv)
        art = self.art_full if self.art_full and not self.art_full.isNull() \
            else None
        side = 112 * u if art is not None else 0.0
        tx = x0 + (side + 20 * u if side else 0.0)
        tw = x0 + w - tx
        title = wrap_rows(fmt, head.get("Title", "") or "Nothing playing", tw, 2)
        names = [(k, head[k], f, m, c) for k, f, m, c in (
            ("Artist", fa, fma, self.W(0.78)), ("Album", fb, fmb, self.W(0.5)))
            if head.get(k)]
        text_h = (len(title) * fmt.height() * 1.08 + 6 * u
                  + sum(m.height() * 1.3 for _k, _v, _f, m, _c in names))
        head_h = max(side, text_h) + 20 * u
        kw = min(170 * u, w * 0.32)
        vw = w - kw - 24 * u
        lay, y = [("head", 18 * u, head_h)], 18 * u + head_h

        for name, got in groups:
            lay.append(("sec", y, 40 * u, name))
            y += 40 * u
            for k, v in got:
                k = self.SONG_SAY.get(k, k)
                lines = wrap_rows(fmv, v, vw, 4)
                h = max(44 * u, len(lines) * fmv.height() * 1.3 + 20 * u)

                lay.append(("row", y, h, k, v, lines))
                y += h

        total = y + 24 * u
        span = max(0.0, total - body.height())
        self.dr_scroll_max = span
        self.dr_kscroll = max(0.0, min(span, self.dr_kscroll))

        p.save()
        p.setClipRect(body)

        oy = body.y() - self.dr_kscroll

        for item in lay:
            kind, iy, ih = item[0], oy + item[1], item[2]

            if iy > body.bottom() or iy + ih < body.y():
                continue

            if kind == "head":
                if art is not None:
                    r = QRectF(x0, iy, side, side)
                    path = QPainterPath()

                    path.addRoundedRect(r, 10 * u, 10 * u)
                    p.save()
                    p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                    p.drawPixmap(r, art, QRectF(art.rect()))
                    p.restore()

                ty = iy + max(0.0, (side - text_h) / 2)

                for line in title:
                    r = QRectF(tx, ty, tw, fmt.height() * 1.08)

                    self._dr_text(p, r, line, ft, self.W(0.96))
                    if head.get("Title"):
                        self.dr_hit(r, ("copy", "Title", head["Title"]))

                    ty += fmt.height() * 1.08

                ty += 6 * u
                for k, v, f, m, c in names:
                    r = QRectF(tx, ty, tw, m.height() * 1.3)
                    hot = r.contains(self.mouse_pos)

                    self._dr_text(p, r, v, f, TEXT if hot else c)
                    self.dr_hit(r, ("copy", k, v))
                    ty += m.height() * 1.3
            elif kind == "sec":
                self._dr_text(p, QRectF(x0, iy + 18 * u, w, 20 * u),
                              item[3].upper(), self._dr_spaced(14 * u),
                              self.W(0.55))
            else:
                k, v, lines = item[3], item[4], item[5]
                r = QRectF(x0 - 12 * u, iy, w + 24 * u, ih)

                if r.contains(self.mouse_pos):
                    self._dr_pill(p, r.adjusted(0, 2 * u, 0, -2 * u),
                                  self.W(0.06), radius=9 * u)
                else:
                    p.fillRect(QRectF(x0, iy + ih - 1, w, 1), self.W(0.06))

                link = str(v).startswith("https://")      # Audio, Music video: opened, not copied

                self.dr_hit(r, ("link" if link else "copy", k, v))

                lh = fmv.height() * 1.3
                ly = iy + (ih - len(lines) * lh) / 2

                self._dr_text(p, QRectF(x0, ly, kw, lh), k, fk, self.W(0.55))
                for line in lines:
                    self._dr_text(p, QRectF(x0 + kw + 24 * u, ly, vw, lh),
                                  line, fv, QColor(140, 190, 255) if link else self.W(0.9))
                    ly += lh

        p.restore()

    def dr_bind(self, slot: str, key: str) -> None:
        kept, said, notes = KM.bind(self.keymap, slot, key)

        if said.endswith("kept by the window"):
            self.dr_news = said
            self.dr_capture = None

            return

        self.keymap = kept
        self.key_actions = KM.resolve(self.keymap)

        self.dr_notes.pop(slot, None)
        self.dr_notes.update(notes)

        self.dr_news = said if notes or not key else ""
        self.dr_capture = None

    def dr_capture_key(self, ev) -> None:
        k = ev.key()

        if k == Qt.Key.Key_Escape:
            self.dr_capture = None

            return

        if k in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and not (
                ev.modifiers() & (Qt.KeyboardModifier.ControlModifier
                                  | Qt.KeyboardModifier.AltModifier)):
            self.dr_bind(self.dr_capture, "")
            return

        name = KM.key_name(ev)

        if not name:
            return

        if name in KM.FIXED or name in ("Tab", "Shift+Tab", "Esc"):
            self.dr_news = f"{name} is kept by the window"
            self.dr_capture = None

            return

        self.dr_bind(self.dr_capture, name)
