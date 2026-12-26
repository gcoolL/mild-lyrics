"""Listening stats and the recap picture."""

from __future__ import annotations

import os
import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPixmap

from music import play_log as PLG
from .common import _row_of, INK, join_names, W_


class Stats:
    """Listening stats and the recap picture."""

    # ============================================================ Stats
    def page_stats(self, p, x, y, w, L) -> float:
        S = self.S
        yh = y
        y = self.title(p, x, y, w, "Your stats", "From every player Mild Lyrics follows, on this computer")

        self.seg(p, x + w, yh + S(14), [(k, k) for k in ("Week", "Month", "Year", "Recap")], self.stat_per,
                 "stat_per", right=True)
        if self.stat_per == "Recap":
            return self.page_recap(p, x, y, w)

        st = self.log.stats(self.stat_per)

        y += S(20)

        y = self.stat_numbers(p, x, y, w, st)

        if not st["plays"] and not st["secs"]:
            return self.empty(p, x, y, w, "Nothing logged for this period yet. Mild Lyrics keeps this on this "
                                          "computer only, from the songs you play while it is open.")

        two = self.bp in ("L", "M")
        lw = w * 0.56 if two else w
        rw = w - lw - S(24) if two else w
        top_a = st["top_artists"]
        y1 = y
        card_h = S(70) + max(1, len(top_a)) * S(53)

        self.stat_artists(p, x, y, lw, card_h, top_a)

        ry = y if two else y + card_h + S(24)
        rx = x + lw + S(24) if two else x
        songs = st["top_songs"]
        ch = S(70) + max(1, len(songs)) * S(58)

        self.stat_songs(p, rx, ry, rw, ch, songs)

        y = max(y1 + card_h, ry + ch) + S(24)
        # when you listen; both cards grow to fit the share legends when they wrap
        _acc, light = self.accent()
        kinds = st["kinds"]
        tot = sum(kinds.values()) or 1
        lyr = [("Word-by-word", kinds.get("w", 0) / tot, light), ("Line", kinds.get("l", 0) / tot, self.a(0.6)),
               ("No lyrics", kinds.get("n", 0) / tot, self.a(0.2))]
        pl = st["players"]
        tot = sum(pl.values()) or 1
        cols_ = [INK, light, self.a(0.45), self.accent()[0]]
        plays = [(k, n / tot, cols_[i % 4]) for i, (k, n) in enumerate(pl.most_common(4))]
        bw_ = rw - S(48)
        need = self.share_bar(None, 0, self.share_bar(None, 0, S(58), bw_, lyr) + S(46), bw_, plays) + S(16)
        ph = max(S(220), need)
        hh = ph if two else S(220)

        self.stat_hours(p, x, y, lw, hh, st["hours"], light)

        ry = y if two else y + hh + S(24)

        self.rr(p, QRectF(rx, ry, rw, ph), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(rx + S(24), ry + S(20), rw, S(28)), "Lyrics you followed", 19, W_.Black)

        yy = self.share_bar(p, rx + S(24), ry + S(58), bw_, lyr)

        self.text(p, QRectF(rx + S(24), yy + S(10), rw, S(28)), "Players", 19, W_.Black)
        self.share_bar(p, rx + S(24), yy + S(46), bw_, plays)
        return max(y + hh, ry + ph) + S(10)

    def stat_numbers(self, p, x, y, w, st: dict) -> float:
        """How long, how many songs, artists and lines; returns the y under them."""
        S = self.S

        hrs = st["secs"] / 3600
        nums = [(f"{int(hrs)} h {int((hrs % 1) * 60)} m" if hrs < 10 else f"{int(hrs)} h", "listened"),
                (f"{st['plays']:,}", "songs"), (f"{st['artists']:,}", "artists"),
                (f"{st['lines']:,}", "lyric lines followed")]
        cols = 4 if self.bp in ("L", "M") else 2
        cw = (w - S(18) * (cols - 1)) / cols

        for i, (val, lab) in enumerate(nums):
            r, c = divmod(i, cols)
            card = QRectF(x + c * (cw + S(18)), y + r * S(112), cw, S(96))

            self.rr(p, card, S(12), self.a(0.06), self.a(0.10))
            self.text(p, QRectF(card.x() + S(20), card.y() + S(14), cw - S(40), S(44)), val, 32, W_.Black)
            self.text(p, QRectF(card.x() + S(20), card.y() + S(58), cw - S(40), S(22)), lab, 14, W_.Medium,
                      self.a(0.62))

        y += ((len(nums) + cols - 1) // cols) * S(112) + S(12)

        return y

    def stat_artists(self, p, x, y, w, h, top: list) -> None:
        """The card of the artists played most, a bar each."""
        S = self.S

        self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(24), y + S(20), w, S(28)), "Top artists", 19, W_.Black)

        yy = y + S(64)
        mx = max([n for _a, n in top] or [1])

        for a, n in top:
            self.text(p, QRectF(x + S(24), yy, w - S(140), S(22)), a, 15.5, W_.DemiBold)
            self.text(p, QRectF(x, yy, w - S(24), S(22)), f"{n} play{'s' if n != 1 else ''}", 13.5, W_.Medium,
                      self.a(0.55), Qt.AlignmentFlag.AlignRight)

            bar = QRectF(x + S(24), yy + S(28), w - S(140), S(5))

            self.rr(p, bar, S(2.5), self.a(0.10))
            self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * n / mx, bar.height()), S(2.5), INK)
            yy += S(53)

    def stat_songs(self, p, x, y, w, h, songs: list) -> None:
        """The card of the songs played most."""
        S = self.S

        self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(24), y + S(20), w, S(28)), "Top songs", 19, W_.Black)

        yy = y + S(62)

        for i, (r, n) in enumerate(songs):
            it = _row_of(r)
            rr = QRectF(x + S(12), yy, w - S(24), S(54))

            if self.hot("item", it):
                self.rr(p, rr, S(8), self.a(0.06))

            self.text(p, QRectF(rr.x() + S(8), rr.y(), S(20), rr.height()), str(i + 1), 14.5, W_.DemiBold,
                      self.a(0.55))
            self.cover(p, QRectF(rr.x() + S(34), rr.y() + S(5), S(44), S(44)), it["art"], S(6), it["name"],
                       label=False)
            self.text(p, QRectF(rr.x() + S(90), rr.y() + S(6), rr.width() - S(180), S(22)), it["name"], 15, W_.Bold)
            self.text(p, QRectF(rr.x() + S(90), rr.y() + S(28), rr.width() - S(180), S(20)), it["sub"], 13,
                      W_.Medium, self.a(0.55))
            self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(8), rr.height()), f"{n} play{'s' if n != 1 else ''}", 13.5, W_.Medium,
                      self.a(0.55), Qt.AlignmentFlag.AlignRight)
            self.hit("item", it, rr)
            yy += S(58)

    def stat_hours(self, p, x, y, w, h, hours: list, light: QColor) -> None:
        """The card of when you listen, a bar for each hour of the day."""
        S = self.S

        self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(24), y + S(20), w, S(28)), "When you listen", 19, W_.Black)

        peak = max(range(24), key=lambda i: hours[i]) if any(hours) else 0

        self.text(p, QRectF(x + S(24), y + S(48), w - S(48), S(20)),
                  f"Most of it around {peak:02d}:00" if any(hours) else "", 13.5, W_.Medium, self.a(0.55))

        mx = max(hours) or 1
        bw = (w - S(48)) / 24

        for i, s in enumerate(hours):
            bh = max(S(3), (h - S(110)) * s / mx)
            r = QRectF(x + S(24) + i * bw + S(2), y + h - S(30) - bh, bw - S(4), bh)

            self.rr(p, r, S(3), light if abs(i - peak) <= 1 else self.a(0.35))

        for i in (0, 6, 12, 18):
            self.text(p, QRectF(x + S(24) + i * bw, y + h - S(26), S(40), S(18)), f"{i}:00", 11.5, W_.Medium,
                      self.a(0.45))

    # ------------------------------------------------------------ recap
    RECAP_W = 520.0          # the card's width at scale 1; the saved image is this at RECAP_SCALE

    RECAP_SCALE = 2.0

    def recap_data(self):
        """(label, figures) for the chosen period, the newest by default; (None, None) with an empty log."""
        rows, spans = self.log.load(), self.recap_spans()

        if not spans:
            return None, None

        label, start, end = next((sp for sp in spans if sp[0] == self.recap_span), spans[0])

        return label, self.made("recap", (self.log.rev, rows, len(rows), label, start),
                                lambda: PLG.recap(rows, start, end))

    def recap_spans(self) -> list[tuple[str, float, float]]:
        rows = self.log.load()

        return self.made("recap spans", (self.log.rev, rows, len(rows), time.strftime("%Y-%m-%d")),
                         lambda: PLG.spans(rows))

    def page_recap(self, p, x, y, w) -> float:
        S = self.S
        spans = self.recap_spans()

        if not spans:
            return self.empty(p, x, y + S(20), w, "Nothing logged yet. A recap is made from the songs you play "
                                                  "while Mild Lyrics is open, on this computer only.")

        label, d = self.recap_data()

        y += S(16)

        box = self.seg(p, x, y, [(sp[0], sp[0]) for sp in spans], label, "recap_span")

        self.button(p, x + w, y - S(2), "Save image", "recap_save", icon="", style="soft", h=40, right=True)

        y = box.bottom() + S(20)
        cw = min(w, S(self.RECAP_W))

        return self.paint_recap(p, QRectF(x + (w - cw) / 2 if self.bp in ("L", "M") else x, y, cw, 0), label, d) + S(10)

    def paint_recap(self, p, r: QRectF, label: str, d: dict, measure: bool = False) -> float:
        """The recap card, `r` wide from r.top(); returns its bottom. `measure`: nothing is drawn."""
        S = self.S
        x, w = r.x() + S(28), r.width() - S(56)
        _acc, light = self.accent()
        hrs = d["secs"] / 3600
        took = f"{hrs:.0f} hours" if hrs >= 10 else f"{int(hrs)} h {int(hrs % 1 * 60)} m"
        facts = []

        if d["top_day"]:
            day = time.strftime("%-d %B" if os.name != "nt" else "%#d %B",
                                time.strptime(d["top_day"][0], "%Y-%m-%d"))

            facts.append(("Biggest day", f"{day} · {d['top_day'][1] / 3600:.1f} h"))

        if d["streak"] > 1:
            facts.append(("Longest streak", f"{d['streak']} days in a row"))

        if d["peak_hour"] is not None:
            facts.append(("Mostly around", f"{d['peak_hour']:02d}:00"))

        if d["new_count"]:
            names = join_names(d["new_artists"])
            more = d["new_count"] - len(d["new_artists"])

            facts.append((f"{d['new_count']} new artist{'s' if d['new_count'] != 1 else ''}",
                          names + (f" and {more} more" if more > 0 else "")))

        if d["first"]:
            facts.append(("Started with", f"{d['first'].get('title', '')} · {d['first'].get('artist', '')}"))

        if d["skipped"]:
            facts.append(("Most skipped", f"{d['skipped'][0].get('title', '')} · {d['skipped'][1]} times"))

        if d["lines"]:
            facts.append(("Lyric lines followed", f"{d['lines']:,}"))

        h = (S(150) + (S(44) + len(d["top_artists"]) * S(30) if d["top_artists"] else 0)
             + (S(44) + len(d["top_songs"]) * S(46) if d["top_songs"] else 0)
             + (S(20) + len(facts) * S(44) if facts else 0) + S(56))

        if measure:
            return r.y() + h

        card = QRectF(r.x(), r.y(), r.width(), h)

        self.rr(p, card, S(20), self.a(0.06), self.a(0.12))

        y = card.y() + S(24)

        self.text(p, QRectF(x, y, w, S(20)), "YOUR " + label.upper(), 12.5, W_.Bold, light)
        self.text(p, QRectF(x, y + S(22), w, S(52)), took, 40, W_.Black)
        self.text(p, QRectF(x, y + S(76), w, S(22)),
                  " · ".join(f"{n:,} {word}{'s' if n != 1 else ''}" for n, word in (
                      (d["plays"], "play"), (d["songs"], "song"), (d["artists"], "artist"), (d["days"], "day"))),
                  14, W_.Medium, self.a(0.62))
        y += S(126)
        if not d["plays"]:
            self.text(p, QRectF(x, y - S(14), w, S(22)), "No song played through in this period.", 14, W_.Medium,
                      self.a(0.55))

        if d["top_artists"]:
            self.text(p, QRectF(x, y, w, S(24)), "Top artists", 17, W_.Black)
            y += S(36)
            for i, (a, n, _s) in enumerate(d["top_artists"]):
                self.text(p, QRectF(x, y, S(22), S(24)), str(i + 1), 14, W_.DemiBold, self.a(0.5))
                self.text(p, QRectF(x + S(26), y, w - S(120), S(24)), a, 15.5, W_.Bold if i == 0 else W_.DemiBold)
                self.text(p, QRectF(x, y, w, S(24)), f"{n} play{'s' if n != 1 else ''}", 13, W_.Medium, self.a(0.55),
                          Qt.AlignmentFlag.AlignRight)
                y += S(30)

            y += S(8)

        if d["top_songs"]:
            self.text(p, QRectF(x, y, w, S(24)), "Top songs", 17, W_.Black)
            y += S(36)
            for i, (row, n) in enumerate(d["top_songs"]):
                self.text(p, QRectF(x, y, S(22), S(40)), str(i + 1), 14, W_.DemiBold, self.a(0.5))
                self.text(p, QRectF(x + S(26), y, w - S(120), S(22)), row.get("title", ""), 15, W_.Bold)
                self.text(p, QRectF(x + S(26), y + S(20), w - S(120), S(20)), row.get("artist", ""), 12.5,
                          W_.Medium, self.a(0.55))
                self.text(p, QRectF(x, y, w, S(40)), f"{n} play{'s' if n != 1 else ''}", 13, W_.Medium, self.a(0.55),
                          Qt.AlignmentFlag.AlignRight)
                y += S(46)

            y += S(8)

        if facts:
            p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
            y += S(20)
            for k, v in facts:
                self.text(p, QRectF(x, y, w, S(18)), k.upper(), 11, W_.Bold, self.a(0.5))
                self.text(p, QRectF(x, y + S(17), w, S(22)), v, 14.5, W_.DemiBold)
                y += S(44)

        self.text(p, QRectF(x, card.bottom() - S(40), w, S(20)), "Mild Lyrics", 12.5, W_.Bold, self.a(0.45))
        return card.bottom()

    def recap_image(self):
        """The recap card as a picture of its own, or None with an empty log."""
        label, d = self.recap_data()

        if d is None:
            return None, ""

        was = self.u
        self.u = self.RECAP_SCALE

        try:
            m = self.S(24)
            wide = self.S(self.RECAP_W)
            tall = self.paint_recap(None, QRectF(m, m, wide, 0), label, d, measure=True)
            pm = QPixmap(int(wide + 2 * m), int(tall + m))

            pm.fill(QColor(27, 20, 32))            # home_page.BASE

            p = QPainter(pm)

            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            try:
                self.paint_recap(p, QRectF(m, m, wide, 0), label, d)
            finally:
                p.end()
        finally:
            self.u = was

        return pm, label

    def share_bar(self, p, x, y, w, share: list) -> float:
        """A split bar with its legend under it; returns the y below. With p None it only measures."""
        S = self.S
        bar = QRectF(x, y, w, S(10))

        if p is not None:
            path = QPainterPath()

            path.addRoundedRect(bar, S(5), S(5))
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            p.fillRect(bar, self.a(0.08))

            cx = x

            for _n, f, c in share:
                p.fillRect(QRectF(cx, y, w * f, bar.height()), c)
                cx += w * f

            p.restore()

        cx = x
        yy = y + S(20)

        for n, f, c in share:
            if round(f * 100) < 1:
                continue

            label = f"{n}  {int(round(f * 100))}%"
            fm = self.fm(13.5, W_.DemiBold)
            lw = fm.horizontalAdvance(label) + S(28)

            if cx + lw > x + w and cx > x:
                cx, yy = x, yy + S(24)

            if p is not None:
                self.rr(p, QRectF(cx, yy + S(6), S(9), S(9)), S(2), c)
                self.text(p, QRectF(cx + S(15), yy, lw, S(22)), label, 13.5, W_.DemiBold, self.a(0.8), elide=False)

            cx += lw

        return yy + S(30)

    # ======================================================= item pages
    def link_line(self, p, x, y, w, bits: list, px: float, weight, colour: QColor, hot_colour: QColor,
              h: float = 24, underline: bool = True, upper: bool = False) -> float:
        """A line of text and links ({"kind": ..., "name": ...} bits, each a "link" hit); returns its
        right end. A {"tip": ..., "name": ...} bit is text whose tip shows while the pointer is on it
        (Home.paint_tip: a release year's day). `upper`: in capitals, as the album page's caption."""
        S = self.S
        cx, right = x, x + w

        for bit in bits:
            s = str(bit.get("name", "") if isinstance(bit, dict) else bit)

            if upper:
                s = s.upper()

            fmb = self.fm(px, weight)
            bw = min(fmb.horizontalAdvance(s), max(0.0, right - cx))

            if bw <= 0:
                break

            r = QRectF(cx, y, bw, S(h))

            if isinstance(bit, dict) and bit.get("tip"):
                self.text(p, r, s, px, weight, hot_colour if self.hot("tip", bit["tip"]) else colour)
                self.hit("tip", bit["tip"], r)
            elif isinstance(bit, dict):
                hot = self.hot("link", bit)

                self.text(p, r, s, px, weight, hot_colour if hot else colour)
                if underline or hot:
                    p.fillRect(QRectF(cx, r.bottom() - S(3), bw, 1), self.a(0.6 if hot else 0.3, colour))

                self.hit("link", bit, r)
            else:
                self.text(p, r, s, px, weight, colour)

            cx += bw

        return cx
