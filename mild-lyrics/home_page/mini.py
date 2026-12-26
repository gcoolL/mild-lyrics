"""The mini player: its size, its lyrics column and its links."""

from __future__ import annotations

import math
import time

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QLinearGradient, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QApplication

from popups import desktop_strip as DS
from .common import DARK, fmt_ms, INK, W_
from .mini_window import MiniWindow


SUNG = 19.0             # px of the sung line: the column is laid out at it, the other lines scaled down


class Mini:
    """The mini player: its size, its lyrics column and its links."""

    # ------------------------------------------------------------ mini
    def enter_mini(self) -> None:
        """The mini player: a window of its own, the big one hidden until it closes."""
        v = self.v

        if self.mini:
            return

        self.mini = True
        self._mini_was = v.isFullScreen()
        self.mini_win = MiniWindow(self)

        self.mini_win.show()
        if v.home_mini_top:
            QTimer.singleShot(400, lambda: self.mini_win is not None
                              and v.keep_window_above(self.mini_win, True))

        # Hidden, not minimised: KWin left a minimise request on screen.
        v.hide()
        v.rest_lyrics_soon()

    def exit_mini(self) -> None:
        v = self.v

        if not self.mini:
            return

        self.mini = False
        win, self.mini_win = self.mini_win, None

        if win is not None:
            if win._settle.isActive():      # a move or resize still settling: kept before it goes
                win._settle.stop()
                win._landed()

            DS.kwin_unload(win._script)
            win.hide()
            win.deleteLater()

        if self._mini_was:
            v.enter_fullscreen()
        else:
            v.showNormal()

        # KWin's keepAbove went with the surface the hide threw away.
        if getattr(v, "on_top", False) and QApplication.platformName().startswith("wayland"):
            v.keep_window_above(v, True)

        v.raise_()
        v.activateWindow()

    def mini_pos(self) -> float:
        """The lyric's own time, off the clock: the big window's frames stop while it is hidden."""
        v = self.v
        ed = v.editor_position()
        clock = ed - v.track_offset() if ed is not None else v.clock.position()   # as LyricsView.position

        return clock - v.track_offset()

    def mini_cover(self, side: float, dpr: float) -> QPixmap | None:
        """The animated cover's frame due now, scaled to `side` once and kept until the next; None: the still."""
        pm = self.v.motion_frame(mini=True)

        if pm is None:
            self._mini_cover = (None, None)

            return None

        px = max(1, round(side * dpr))
        key = (pm.cacheKey(), px)

        if self._mini_cover[0] != key:
            self._mini_cover = (key, pm.scaled(px, px, Qt.AspectRatioMode.IgnoreAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))

        return self._mini_cover[1]

    def mini_cover_due(self) -> bool:
        """Whether the animated cover has another frame to show than the one drawn."""
        pm, was = self.v.motion_frame(mini=True), self._mini_cover[0]

        return (pm.cacheKey() if pm is not None else None) != (was[0] if was else None)

    def mini_lines(self) -> tuple[str, str, float]:
        """The sung line, the next one, and how far through the first it is."""
        st = self.mini_state()

        if st is None:
            return (self.v.status_text or "…", "", 0.0)

        lead, _bg, nxt, pos = st
        start = lead.get("start")
        span = max(0.01, float(lead.get("end") or (start or 0) + 1) - float(start or 0))
        f = max(0.0, min(1.0, (pos - float(start)) / span)) if start is not None else 0.0

        return lead.get("text", ""), (nxt or {}).get("text", ""), f

    def mini_follow(self, lines: list, leads: list, pos: float) -> int:
        """Which of `leads` (indices into `lines`) the song is on. Unsynced lyrics have no
        times: there it moves through them with the song's progress."""
        if not any(lines[i].get("start") is not None for i in leads):
            f = self.v.static_progress() if hasattr(self.v, "static_progress") else None

            return 0 if f is None else max(0, min(len(leads) - 1, round(f * (len(leads) - 1))))

        k = 0

        for n, i in enumerate(leads):
            if (lines[i].get("start") or 0) <= pos:
                k = n
            else:
                break

        return k

    def mini_browsing(self) -> bool:
        """Whether a hand scroll still holds the mini player's column."""
        return time.monotonic() < self.mini_hold

    def mini_wheel(self, dy: float) -> None:
        """The wheel over the mini player: the column moves by pixels (it glides there), held a
        few seconds, then glides back to the song."""
        if not self.v.lines:
            return

        self.mini_goal -= dy * 0.5 * self.u                # a notch (120) is ~60px

        self.mini_hold = time.monotonic() + float(getattr(self.v, "HAND_HOLD", 4.0))

    def mini_jump(self, start) -> None:
        """A line clicked in the mini player: the song goes there, and the lines follow it again."""
        self.mini_hold = 0.0

        if isinstance(start, (int, float)):
            self.v.jump_to_line(float(start))

            self.v.user_scroll_until = 0.0

    def lead_at(self) -> list[int]:
        """Where the lyric's lead lines are in it: no ad-libs, no credits, nothing empty."""
        lines = self.v.lines or []

        return self.made("leads", (lines, len(lines)), lambda: [
            i for i, ln in enumerate(lines) if not ln.get("background") and not ln.get("credits")
            and (ln.get("text") or "").strip()])

    def mini_state(self):
        """(lead line, its ad-libs, next lead line, lyric time) -- or None with no lyric."""
        lines, leads = self.v.lines or [], self.lead_at()

        if not leads:
            return None

        pos = self.mini_pos()
        k = self.mini_follow(lines, leads, pos)
        cur = leads[k]
        stop = leads[k + 1] if k + 1 < len(leads) else len(lines)
        bg = [ln for ln in lines[cur + 1:stop] if ln.get("background") and (ln.get("text") or "").strip()]
        nxt = lines[leads[k + 1]] if k + 1 < len(leads) else None

        return lines[cur], bg, nxt, pos

    def mini_leads(self) -> list:
        """The lyric's lead lines, in order: what mini_state steps through."""
        return [self.v.lines[i] for i in self.lead_at()]

    def mini_credit_due(self, pos: float, leads: list):
        """"start" before the first line with Credits on top, "end" once the singing is over, else None."""
        if not any(ln.get("credits") for ln in self.v.lines or []):
            return None

        starts = [ln["start"] for ln in leads if isinstance(ln.get("start"), (int, float))]

        if getattr(self.v, "credits_top", False):
            return "start" if starts and pos < min(starts) else None

        ends = [t for ln in leads for t in [ln.get("end", ln.get("start"))] if isinstance(t, (int, float))]

        return "end" if ends and pos >= max(ends) else None

    def mini_credit(self, p: QPainter, x: float, y: float, w: float, bottom: float, alpha: float,
                    draw: bool = True, clip: QRectF | None = None) -> float:
        """The credit block's rows, wrapped, as far as `bottom`; returns the y under them
        (`draw` False: only measured, for the column's layout). The block's credit_links are
        links here as in the lyrics view: Spicy Lyrics' makers and uploaders to their pages, as
        its terms ask, and "Lyrics from Unison" to the song on Unison with its submitter, as
        Unison's do; hits only where the column shows them (`clip`)."""
        block = next((ln for ln in self.v.lines or [] if ln.get("credits")), None)
        px, wt = 12.5, W_.Medium
        fm = self.fm(px, wt)
        lh = fm.height() * 1.3
        rows = list((block or {}).get("credits") or ())
        links = list((block or {}).get("credit_links") or ())

        for n, row in enumerate(rows):
            fit = int((bottom - y) // lh)

            if fit < 1:
                break

            text = " ".join(str(row).split())
            hot = [(" ".join(str(t).split()), str(u)) for t, u in (links[n] if n < len(links) else ())
                   if str(t).strip() and str(u).startswith("https://")]

            if not hot or not draw:
                y += self.wrap(p, x, y, w, text, px, wt, self.a(alpha), min(3, fit), 1.3,
                               draw=draw) + self.S(2)
                continue

            y += self.mini_link_rows(p, x, y, w, text, hot, fm, lh, alpha, min(3, fit), clip) + self.S(2)

        return y

    def mini_link_rows(self, p: QPainter, x: float, y: float, w: float, text: str, hot: list,
                       fm, lh: float, alpha: float, rows: int, clip: QRectF | None) -> float:
        """One credit row wrapped as Home.wrap does it, its linked names lit and underlined on
        hover and opened on a click ("web" links, Home.open_item); returns the height used."""
        px, wt = 12.5, W_.Medium
        whole = self.lines_of(text, w, px, wt)[:rows]       # unelided, for where each name falls
        lines = self.lines_cut(text, w, px, wt, rows)

        # Each name's place in the whole row, so one wrapped onto the next line is a link on both
        # (the rows are its words joined by single spaces, as text is).
        spans, at = [], 0

        for name, url in hot:
            k = text.find(name, at)

            if k >= 0:
                at = k + len(name)

                spans.append((k, at, {"kind": "web", "name": name, "url": url}))

        off = 0

        for i, ln in enumerate(lines):
            ry = y + i * lh

            self.text(p, QRectF(x, ry, w, lh), ln, px, wt, self.a(alpha))

            full = whole[i]
            shown = fm.horizontalAdvance(ln) if ln != full else None   # elided: cut at the "…"

            for k0, k1, bit in spans:
                s0, s1 = max(k0, off) - off, min(k1, off + len(full)) - off

                if s1 <= s0:
                    continue

                piece = full[s0:s1].strip()

                if not piece:
                    continue

                s0 += len(full[s0:s1]) - len(full[s0:s1].lstrip())

                lx = x + fm.horizontalAdvance(full[:s0])
                pw = fm.horizontalAdvance(piece)

                if shown is not None:
                    pw = min(pw, x + shown - fm.horizontalAdvance(" \u2026") - lx)

                    if pw <= 0:
                        continue

                r = QRectF(lx, ry, pw, lh)
                on = self.hot("link", bit)

                if on:
                    p.save()
                    p.setClipRect(r, Qt.ClipOperation.IntersectClip)
                    self.text(p, QRectF(lx, ry, w, lh), piece, px, wt, self.a(min(1.0, alpha + 0.4)),
                              elide=False)
                    p.restore()

                p.fillRect(QRectF(lx, ry + (lh + fm.height()) / 2 - self.S(2), pw, 1),
                           self.a(0.6 if on else 0.25))
                if clip is None or clip.contains(r):
                    self.hit("link", bit, r)

            off += len(full) + 1

        return lh * len(lines)

    def sweep(self, p: QPainter, x: float, y: float, w: float, ln: dict, pos: float, px: float,
              weight, lit: QColor, dim: QColor, rows: int = 2, draw: bool = True) -> float:
        """A line laid out word by word and filled syllable by syllable; returns its height.
        A duet's second voice (`opposite`) hangs off the right, as in the lyrics view."""
        try:
            pieces = [pc for pc in self.v.pieces_of(ln) if pc[2]]
        except Exception:                                   # noqa: BLE001
            pieces = [(ln.get("start"), ln.get("end"), ln.get("text", ""), False)]

        # Wrapped a word at a time: syllables joined to the next one ("toge|ther") stay on one row.
        words, cur = [], []

        for pc in pieces:
            cur.append(pc)
            if not pc[3]:
                words.append(cur)

                cur = []

        if cur:
            words.append(cur)

        for _ in range(4):
            fm = self.fm(px, weight)
            space = fm.horizontalAdvance(" ")
            lay, cx, row = [], 0.0, 0

            for word in words:
                tws = [fm.horizontalAdvance(pc[2]) for pc in word]

                if cx > 0 and cx + sum(tws) > w:
                    row, cx = row + 1, 0.0

                for (s_, e_, t, joined), tw in zip(word, tws):
                    if cx > 0 and cx + tw > w:          # a word wider than the row
                        row, cx = row + 1, 0.0

                    lay.append((row, cx, tw, s_, e_, t))
                    cx += tw + (0.0 if joined else space)

            if row < rows or px <= 11:
                break

            px *= 0.86

        f = self.font(px, weight)
        fm = self.fm(px, weight)
        lh = fm.height() * 1.12

        if not draw:
            return min(rows, (lay[-1][0] + 1) if lay else 1) * lh

        p.setFont(f)

        ends: dict = {}

        for row, cx, tw, *_ in lay:
            ends[row] = max(ends.get(row, 0.0), cx + tw)

        right = bool(ln.get("opposite"))

        for row, cx, tw, s_, e_, t in lay:
            if row >= rows:
                break

            r = QRectF(x + (w - ends[row] if right else 0.0) + cx, y + row * lh, tw + 2, lh)

            if s_ is None or e_ is None:
                frac = 1.0 if (ln.get("start") or 0) <= pos else 0.0
            else:
                frac = max(0.0, min(1.0, (pos - s_) / max(0.01, e_ - s_)))

            al = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

            if frac <= 0.0 or frac >= 1.0:
                p.setPen(lit if frac >= 1.0 else dim)
            else:
                # One pass with a soft edge: drawing the word twice (dim, then lit clipped)
                # left a grey fringe round every lit glyph and cut letters in half.
                soft = min(0.35, max(0.08, fm.horizontalAdvance("n") / max(1.0, tw)))
                g = QLinearGradient(QPointF(r.x(), 0), QPointF(r.x() + tw, 0))

                g.setColorAt(max(0.0, frac - soft / 2), lit)
                g.setColorAt(min(1.0, frac + soft / 2), dim)
                p.setPen(QPen(QBrush(g), 1))

            p.drawText(r, al, t)

        used = min(rows, (lay[-1][0] + 1) if lay else 1)

        return used * lh

    @staticmethod
    def mix(a: QColor, b: QColor, t: float) -> QColor:
        t = max(0.0, min(1.0, t))

        return QColor(*(int(round(x + (y - x) * t)) for x, y in zip(a.getRgb(), b.getRgb())))

    def mini_column(self, p: QPainter, x: float, top: float, bottom: float, lw: float, rows: int,
                    light: QColor, pos: float, due=None) -> None:
        """Every line in one column that glides: the sung line grows to full size at the top as
        the one before it shrinks and slides up out of view, and the wheel moves it by pixels.
        Lines are laid out at the sung line's size and scaled down, so a size change is smooth.
        Unsynced lyrics: all one size, the column moving down with the song's progress.
        The credit block is in the column where the lyrics view has it, under the last line
        (above the first with Credits on top), dim until it is due (mini_credit_due): "start"
        holds the column at the top, "end" glides the credits up to it."""
        v = self.v
        lines = v.lines or []
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self._mini_t)) if self._mini_t else 0.0
        self._mini_t = now
        was_lines, was_len, was_w = self._mini_doc
        fresh = was_lines is not lines or was_len != len(lines)

        if fresh or was_w != int(lw) or len(self._mini_h) > 4000:
            self._mini_doc, self._mini_h = (lines, len(lines), int(lw)), {}

        if fresh:
            self.mini_act, self.mini_hold = {}, 0.0

        leads = self.lead_at()

        if not leads:
            return

        timed = any(lines[i].get("start") is not None for i in leads)
        focus = leads[self.mini_follow(lines, leads, pos)] if timed and not due else -1
        ease = 1.0 - math.exp(-dt * 10.0) if dt else 1.0
        items, total = self.mini_lay(p, lines, lw, rows, pos, focus, timed, due, fresh, ease)
        area = bottom - top

        self.mini_aim(items, total, area, lines[focus] if timed and focus >= 0 else None, timed, due)

        gap = self.mini_goal - self.mini_y

        if fresh or not dt or (abs(gap) > area * 2.5 and not self.mini_browsing()):
            self.mini_y = self.mini_goal                    # a new song or a long seek: there at once
        else:
            self.mini_y += gap * (1.0 - math.exp(-dt * 9.0))

        # Draw what shows, fading at the edges of the area.
        p.save()
        p.setClipRect(QRectF(0, top, x * 2 + lw, area))

        for ln, t, h, scale, lit in items:
            y = top + t - self.mini_y

            if y + h >= top and y <= bottom:
                self.mini_line(p, QRectF(x, y, lw, h), QRectF(x, top, lw, area), ln, scale, lit, light, pos,
                               rows, timed)

        p.restore()

    def mini_lay(self, p, lines: list, lw: float, rows: int, pos: float, focus: int, timed: bool, due,
                 fresh: bool, ease: float) -> tuple[list, float]:
        """The column laid out: (line, top in it, scaled height, scale, how lit), and how tall it is.
        A line's size and light go `ease` of the way to where the sung line, `focus`, has them."""
        S = self.S
        adlibs = bool(self.v.home_mini_adlibs)
        items, cy, owner, gap = [], 0.0, -1, S(4)

        for i, ln in enumerate(lines):
            if ln.get("credits"):
                want = 1.0 if due else 0.0
                a = self.mini_act.get(id(ln), want if fresh else 0.0)
                a = want if abs(want - a) < 0.004 else a + (want - a) * ease
                self.mini_act[id(ln)] = a
                key = ("credits", tuple(map(str, ln["credits"])), int(lw))
                h = self._mini_h.get(key)

                if h is None:
                    h = self._mini_h[key] = self.mini_credit(p, 0, 0, lw, 1e6, 0.0, draw=False)

                if items:
                    cy += S(6)                              # set off from the last line

                items.append((ln, cy, h, 1.0, a))
                cy += h + S(6)
                continue

            if not (ln.get("text") or "").strip():
                continue

            if ln.get("background"):
                if not adlibs or owner < 0:
                    continue

                a = self.mini_act.get(id(lines[owner]), 0.0)
                sc, r_, wt = 13.5 / SUNG, 1, W_.Bold
            else:
                owner = i
                want = 1.0 if i == focus else 0.0
                a = self.mini_act.get(id(ln), want if fresh else 0.0)
                a = want if abs(want - a) < 0.004 else a + (want - a) * ease
                self.mini_act[id(ln)] = a
                sc = (16.0 if not timed else 14.0 + 5.0 * a) / SUNG
                r_, wt = rows, W_.Black

            w_ = lw / sc
            key = (id(ln), int(w_), r_, wt)
            h = self._mini_h.get(key)

            if h is None:
                h = self._mini_h[key] = self.sweep(p, 0, 0, w_, ln, pos, SUNG, wt, INK, INK, r_, draw=False)

            items.append((ln, cy, h * sc, sc, a))
            cy += h * sc + (S(2) if lines[i + 1:i + 2] and lines[i + 1].get("background") else gap)

        return items, cy

    def mini_aim(self, items: list, total: float, area: float, sung: dict | None, timed: bool, due) -> None:
        """Where the column wants to be: the sung line at the top, unless the wheel or the credits have it."""
        S, v = self.S, self.v

        if self.mini_browsing():
            self.mini_goal = max(-S(20), min(self.mini_goal, max(0.0, total - S(30))))
        elif due == "end":
            self.mini_goal = next((t for ln, t, *_ in items if ln.get("credits")), 0.0)
        elif due == "start":
            self.mini_goal = 0.0
        elif timed:
            self.mini_goal = next((t for ln, t, *_ in items if ln is sung), 0.0)
        else:
            f = v.static_progress() if hasattr(v, "static_progress") else None
            self.mini_goal = (f or 0.0) * max(0.0, total - area * 0.6)

    def mini_line(self, p, r: QRectF, area: QRectF, ln: dict, sc: float, a: float, light: QColor, pos: float,
                  rows: int, timed: bool) -> None:
        """One line of the column in `r`, `a` lit, fading at the edges of the area."""
        edge = self.S(16)
        fade = min(1.0, (r.bottom() - area.top()) / edge, (area.bottom() - r.top()) / edge) if r.height() > 0 else 1.0

        if ln.get("credits"):
            p.save()
            p.setOpacity(max(0.0, fade))
            self.mini_credit(p, r.x(), r.y(), r.width(), 1e6, 0.3 + 0.2 * a,
                             clip=QRectF(0, area.y(), area.x() * 2 + area.width(), area.height()))
            p.restore()
            return

        timed_ln = isinstance(ln.get("start"), (int, float))
        hot = timed_ln and self.hot("mini_line", float(ln["start"]))

        if not timed:
            lit = dim = self.a(0.78)
        elif ln.get("background"):
            lit = self.mix(self.a(0.28), self.a(0.85, light), a)
            dim = self.a(0.25)
        else:
            base = self.a(0.55 if hot else 0.32)
            lit, dim = self.mix(base, light, a), self.mix(base, self.a(0.38), a)

        p.save()
        p.setOpacity(max(0.0, fade))
        p.translate(r.x(), r.y())
        p.scale(sc, sc)
        self.sweep(p, 0, 0, r.width() / sc, ln, pos, SUNG, W_.Bold if ln.get("background") else W_.Black,
                   lit, dim, 1 if ln.get("background") else rows)
        p.restore()
        if timed_ln and r.height() > 0:                 # an unsynced line has nowhere in the song to go
            self.hit("mini_line", float(ln["start"]), r.intersected(area))

    def paint_mini(self, p: QPainter, W: int, H: int) -> None:
        keep, self.hits = self.hits, []
        self.u = max(0.75, min(2.0, W / 400.0))
        S = self.S

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.paint_ground(p, W, H)
        p.fillRect(QRectF(0, 0, W, H), QColor(16, 16, 21, 110))

        pad = S(14)
        it = self.np_item()
        art = self.mini_art = QRectF(pad, pad, S(64), S(64))

        self.playing_cover(p, art, it, S(8), moving=self.mini_cover(art.width(), p.device().devicePixelRatioF()))
        self.hit("mini_exit", None, art)

        tx = art.right() + S(12)
        tw = W - tx - S(84)

        self.text(p, QRectF(tx, art.y() + S(8), tw, S(24)), it["name"] or "Nothing playing", 16, W_.Bold)
        self.text(p, QRectF(tx, art.y() + S(34), tw, S(20)), self.who(it), 13, W_.Medium, self.a(0.6))

        top = bool(self.v.home_mini_top)
        b = QRectF(W - pad - S(30), pad, S(30), S(30))

        self.rr(p, b, S(15), self.a(0.18 if self.hot("mini_exit2") else 0.10))
        self.icon(p, "expand", b.adjusted(S(8), S(8), -S(8), -S(8)))
        self.hit("mini_exit2", None, b)

        b2 = QRectF(b.x() - S(34), pad, S(30), S(30))

        self.rr(p, b2, S(15), INK if top else self.a(0.10))
        self.icon(p, "pin", b2.adjusted(S(8), S(8), -S(8), -S(8)), DARK if top else INK)
        self.hit("mini_pin", None, b2)

        ctl_y = H - pad - S(38)
        y = art.bottom() + S(12)
        room = ctl_y - S(6) - y
        _acc, light = self.accent()
        st = self.mini_state()
        lw = W - 2 * pad

        if st is None:
            self.text(p, QRectF(pad, y, lw, S(26)), self.v.status_text or "…", 16, W_.Bold, self.a(0.5))
        else:
            pos = st[3]
            bottom = ctl_y - S(4)
            due = None if self.mini_browsing() else self.mini_credit_due(pos, self.mini_leads())
            rows = 1 if room <= S(84) else 2 if room <= S(150) else 3

            if getattr(self.v, "_sung", None) is not None:
                light = QColor(255, 255, 255)        # Text ▸ Sung colour: white, as in the lyrics view

            self.mini_column(p, pad, y, bottom, lw, rows, light, pos, due)

        cy = ctl_y + S(19)
        playing = self.v.shown_playing()

        self.button(p, pad - S(2), cy - S(17), "", "t_prev", icon="prev", style="ghost", h=34)

        bp_ = QRectF(pad + S(38), cy - S(19), S(38), S(38))

        self.rr(p, bp_, S(19), INK)
        self.icon(p, "pause" if playing else "play", bp_.adjusted(S(10), S(10), -S(10), -S(10)), DARK)
        self.hit("t_play", None, bp_)
        self.button(p, pad + S(80), cy - S(17), "", "t_next", icon="next", style="ghost", h=34)

        bar = QRectF(pad + S(124), cy - S(2), W - pad * 2 - S(124) - S(52), S(4))

        self.seek_bar(p, bar, S(18))
        self.hit("seek", bar, bar.adjusted(0, -S(8), 0, S(8)))

        ln_ = float((self.v.clock.meta or {}).get("length", 0) or 0)
        left = max(0.0, ln_ - self.v.song_position())

        self.text(p, QRectF(bar.right() + S(6), cy - S(10), S(48), S(20)), "-" + fmt_ms(left * 1000) if ln_ else "",
                  12.5, W_.DemiBold, self.a(0.55), Qt.AlignmentFlag.AlignRight)

        grip = QRectF(W - S(14), H - S(14), S(14), S(14))

        p.setPen(QPen(self.a(0.3), 1))
        for k in (4, 8, 12):
            p.drawLine(QPointF(W - S(k), H - 1), QPointF(W - 1, H - S(k)))

        self.hit("mini_grip", None, grip)

        self.mhits, self.hits = self.hits, keep
