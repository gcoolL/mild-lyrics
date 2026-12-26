"""The old browse pages drawn."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap

import lyric_doc as SL
import lyric_sources as LS
from renderers import TEXT
from ..artwork import art_bytes, art_path, sized_art, split_artists
from ..defaults import CLEAR_PAGE
from ..text_shapes import face_metrics, fmt_time, wrap_rows


class BrowsePainting:
    """The old browse pages drawn."""

    def browse_metrics(self, W: int) -> dict:
        """One place for every browse dimension, so paint and hit-test agree."""
        gutter = max(18.0, W * 0.022)
        cw = max(118.0, min(190.0, W / 6.5))
        t_h = face_metrics(self.ui_font(max(10, cw * 0.098))).height()
        s_h = face_metrics(self.ui_font(max(9, cw * 0.086))).height()
        r_t = face_metrics(self.ui_font(max(11, W * 0.0105))).height()
        r_s = face_metrics(self.ui_font(max(9, W * 0.0086))).height()

        return {"gutter": gutter, "cw": cw, "gap": 14.0,
                "card_h": cw + 8 + t_h * 1.2 + s_h * 1.3,
                "bar_h": max(52.0, W * 0.042),
                "row_h": max(56.0, self.ROW_PAD * 2 + r_t * 1.2 + r_s * 1.3)}

    def _paint_browse(self, p, W: int, H: int) -> None:
        m = self.browse_metrics(W)
        scene = self.scene_layer()

        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(QRectF(0, 0, W, H), scene, QRectF(scene.rect()))
        p.restore()
        p.fillRect(self.rect(), QColor(8, 8, 11, CLEAR_PAGE if self.clear_bg() else 168))

        self.browse_rects = []

        p.save()
        p.setClipRect(QRectF(0, m["bar_h"], W, H - m["bar_h"]))
        if self.browse_tab == "home":
            self.content_h_browse = self._paint_shelves(p, W, H, m)
        elif self.browse_tab == "queue":
            self.content_h_browse = self._paint_browse_queue(p, W, H, m)
        else:
            self.content_h_browse = self._paint_browse_search(p, W, H, m)

        p.restore()
        self._paint_browse_bar(p, W, H, m)

    def _paint_browse_bar(self, p, W: int, H: int, m: dict) -> None:
        bh = m["bar_h"]

        p.fillRect(QRectF(0, 0, W, bh), QColor(12, 12, 14, 232))
        p.setPen(QColor(234, 234, 234, 22))
        p.drawLine(QPointF(0, bh), QPointF(W, bh))
        p.setPen(Qt.PenStyle.NoPen)

        ft = self.ui_font(max(11, W * 0.0105), QFont.Weight.Black)
        fmt = face_metrics(ft)

        p.setFont(ft)

        x = m["gutter"]

        for tab, label in (("home", "Home"), ("search", "Search"), ("queue", "Queue")):
            w = fmt.horizontalAdvance(label) + 30
            r = QRectF(x, (bh - fmt.height() * 1.7) / 2, w, fmt.height() * 1.7)
            on = self.browse_tab == tab

            p.setBrush(QColor(234, 234, 234, 30 if on else 10))
            p.drawRoundedRect(r, 7, 7)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(234, 234, 234, 240 if on else 130))
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), label)
            if on:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 205))
                p.drawRect(QRectF(r.x() + 8, r.bottom() + 1, r.width() - 16, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)

            self.browse_rects.append(("tab", tab, r))
            p.setPen(Qt.PenStyle.NoPen)
            x += w + 6

        label = "♪  Lyrics"
        w = fmt.horizontalAdvance(label) + 40
        r = QRectF(W - m["gutter"] - w, (bh - fmt.height() * 1.8) / 2,
                   w, fmt.height() * 1.8)
        acc = self.palette[0] if self.palette else QColor(90, 90, 100)
        hot = self.browse_hover and self.browse_hover[0] == "lyrics_btn"

        p.setBrush(QColor(acc.red(), acc.green(), acc.blue(), 235 if hot else 200))
        p.drawRoundedRect(r, 9, 9)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QColor(255, 255, 255, 245))
        p.setFont(ft)
        p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), label)
        self.browse_rects.append(("lyrics_btn", None, r))

        if self.backfill_total:
            frac = min(1.0, self.backfill_n / max(1, self.backfill_total))

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 150))
            p.drawRect(QRectF(0, bh, W * frac, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)

    def _shelf_label(self, item: dict, kind: str) -> tuple[str, str, str]:
        """(primary, secondary, artwork url) for one card, whatever it is."""
        if kind == "local":
            title = item.get("title") or ""

            if not title:
                title = (item.get("lines") or [""])[0][:40] or item.get("id", "")

            return title, item.get("artist") or "", ""

        return item.get("name", ""), item.get("sub", ""), item.get("art", "")

    def _paint_shelves(self, p, W: int, H: int, m: dict) -> float:
        y = m["bar_h"] + 18 - self.browse_scroll
        gut, cw, gap = m["gutter"], m["cw"], m["gap"]
        fh = self.ui_font(max(13, W * 0.0125), QFont.Weight.Black)
        ft = self.ui_font(max(10, cw * 0.098))
        fs = self.ui_font(max(9, cw * 0.086))
        fmh, fmt_, fms = face_metrics(fh), face_metrics(ft), face_metrics(fs)
        per = max(1, int((W - 2 * gut + gap) // (cw + gap)))

        if not self.shelves:
            p.setFont(ft)
            p.setPen(QColor(234, 234, 234, 140))
            p.drawText(QRectF(gut, m["bar_h"] + 60, W - 2 * gut, 40),
                       int(Qt.AlignmentFlag.AlignLeft),
                       "Nothing to show yet — press Tab to search.")
            return 0.0

        for sh in self.shelves:
            items = sh["items"][:per] if sh["kind"] != "now" else sh["items"]

            if not items:
                continue

            if y + 40 > m["bar_h"] and y < H:
                p.setFont(fh)
                p.setPen(QColor(234, 234, 234, 235))
                p.drawText(QRectF(gut, y, W - 2 * gut, fmh.height() * 1.4),
                           int(Qt.AlignmentFlag.AlignLeft), sh["title"])

            y += fmh.height() * 1.4 + 8

            if sh["kind"] == "now":
                h = self._paint_now_card(p, gut, y, W - 2 * gut, m, ft, fs)

                y += h + 26
                continue

            for i, item in enumerate(items):
                x = gut + i * (cw + gap)
                r = QRectF(x, y, cw, m["card_h"])

                if r.bottom() > m["bar_h"] and r.top() < H:
                    self._paint_card(p, r, item, sh["kind"], cw, ft, fs, fmt_, fms)

                self.browse_rects.append((sh["kind"], item, r))

            y += m["card_h"] + 26

        return max(0.0, y + self.browse_scroll - H + 40)

    def _paint_card(self, p, r: QRectF, item: dict, kind: str, cw: float,
                    ft, fs, fmt_, fms) -> None:
        primary, secondary, url = self._shelf_label(item, kind)
        art = QRectF(r.x(), r.y(), cw, cw)
        hot = (self.browse_hover and self.browse_hover[1] is item)

        if hot:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 20))
            p.drawRoundedRect(r.adjusted(-8, -8, 8, 8), 10, 10)
            p.setBrush(Qt.BrushStyle.NoBrush)

        pm = self.thumb(url) if url else None
        path = QPainterPath()

        path.addRoundedRect(art, cw * 0.05, cw * 0.05)
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        if pm is not None:
            p.drawPixmap(art, pm, QRectF(pm.rect()))
        else:
            p.fillRect(art, QColor(255, 255, 255, 14))

        p.restore()
        p.setFont(ft)
        p.setPen(QColor(234, 234, 234, 232))
        p.drawText(QRectF(r.x(), art.bottom() + 6, cw, fmt_.height() * 1.2),
                   int(Qt.AlignmentFlag.AlignLeft),
                   fmt_.elidedText(primary, Qt.TextElideMode.ElideRight, cw))
        if secondary:
            p.setFont(fs)
            p.setPen(QColor(234, 234, 234, 130))
            p.drawText(QRectF(r.x(), art.bottom() + 6 + fmt_.height() * 1.2, cw,
                              fms.height() * 1.2),
                       int(Qt.AlignmentFlag.AlignLeft),
                       fms.elidedText(secondary, Qt.TextElideMode.ElideRight, cw))

    def _paint_now_card(self, p, x: float, y: float, w: float, m: dict, ft, fs) -> float:
        """The current track, as a wide card that doubles as 'back to lyrics'."""
        side = min(112.0, m["cw"] * 0.8)
        r = QRectF(x, y, w, side)
        hot = self.browse_hover and self.browse_hover[0] == "now"

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(234, 234, 234, 26 if hot else 16))
        p.drawRoundedRect(r, 12, 12)
        p.setBrush(Qt.BrushStyle.NoBrush)

        art = QRectF(x + 10, y + 10, side - 20, side - 20)

        if self.art_full:
            path = QPainterPath()

            path.addRoundedRect(art, 6, 6)
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            p.drawPixmap(art, self.art_full, QRectF(self.art_full.rect()))
            p.restore()
        else:
            p.fillRect(art, QColor(255, 255, 255, 14))

        meta = self.clock.meta
        tx = art.right() + 16
        fmt_, fms = face_metrics(ft), face_metrics(fs)

        p.setFont(ft)
        p.setPen(QColor(234, 234, 234, 235))
        p.drawText(QRectF(tx, y + side * 0.28, w - (tx - x) - 16, fmt_.height() * 1.2),
                   int(Qt.AlignmentFlag.AlignLeft),
                   fmt_.elidedText(meta.get("title", "—"),
                                   Qt.TextElideMode.ElideRight, w - (tx - x) - 16))
        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 140))
        p.drawText(QRectF(tx, y + side * 0.28 + fmt_.height() * 1.2,
                          w - (tx - x) - 16, fms.height() * 1.3),
                   int(Qt.AlignmentFlag.AlignLeft),
                   fms.elidedText(self.artist() or "", Qt.TextElideMode.ElideRight,
                                  w - (tx - x) - 16))
        self.browse_rects.append(("now", None, r))
        return side

    def _paint_detail(self, p, W: int, H: int) -> None:
        """The song or album page. Cover, credits, and what can be opened next."""
        d = self.detail or {}
        gut = max(40.0, W * 0.06)
        self.detail_rows = []
        self.hot = []

        p.fillRect(QRectF(0, 0, W, H), self.page_ink())

        ft = self.ui_font(max(20, W * 0.026), QFont.Weight.Black)
        fa = self.ui_font(max(13, W * 0.0135), QFont.Weight.Medium)
        fs = self.ui_font(max(10, W * 0.0092))
        fm_t, fm_a, fm_s = face_metrics(ft), face_metrics(fa), face_metrics(fs)

        back = "back" if self.detail_stack else "close"

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 120))
        p.drawText(QRectF(gut, 22, W - 2 * gut, fm_s.height()),
                   int(Qt.AlignmentFlag.AlignLeft), f"Esc  {back}")

        y = 22 + fm_s.height() + 26
        side = min(W * 0.20, H * 0.30)
        album = self.albums.get(self.clock.tid or "") or {}
        data = d.get("data")
        is_album = d.get("kind") in ("album", "artist")

        pm = self.art_full

        if is_album and isinstance(data, dict) and data.get("art"):
            pm = self.thumb(data["art"]) or self.art_full

        if pm:
            self._rounded_cover(p, QRectF(gut, y, side, side), side * 0.04, pm)

        tx = gut + side + 28
        tw = W - tx - gut
        ty = y + 6

        if is_album:
            name = (data or {}).get("name") or "…"
            who = ", ".join(a["name"] for a in ((data or {}).get("artists") or []))

            if d.get("kind") == "artist":
                who = "Artist"

            extra = (data or {}).get("year") or ""
        else:
            name = self.song_title()
            who, guests = self.artist_split()
            extra = guests

        p.setFont(ft)
        p.setPen(TEXT)
        for row in wrap_rows(fm_t, name, tw, 2, elide=False)[:2]:
            self._scroll_text(p, row, QRectF(tx, ty, tw, fm_t.height() * 1.15), fm_t,
                              f"detail.title{ty:.0f}")
            ty += fm_t.height() * 1.15

        ty += 8
        p.setFont(fa)

        feats_d = []
        hot_a = False

        if not is_album:
            leads_d, feats_d = split_artists(self.clock.meta.get("title", ""),
                                             self.credits())
            hot_a = self._hot_names(
                leads_d, QRectF(tx, ty, tw, fm_a.height() * 1.2), fm_a)

        p.setPen(QColor(234, 234, 234, 235 if hot_a else 180))
        self._scroll_text(p, who, QRectF(tx, ty, tw, fm_a.height() * 1.2), fm_a,
                          "detail.artist")
        ty += fm_a.height() * 1.35
        if extra:
            p.setFont(fs)

            erect = QRectF(tx, ty, tw, fm_s.height() * 1.2)
            hot_e = (not is_album and extra.endswith(
                ", ".join(a["name"] for a in feats_d)) and feats_d
                and self._hot_names(feats_d, erect, fm_s,
                                    extra[:len(extra) - len(", ".join(
                                        a["name"] for a in feats_d))]))

            p.setPen(QColor(234, 234, 234, 200 if hot_e else 120))
            self._scroll_text(p, extra, erect, fm_s, "detail.extra")
            ty += fm_s.height() * 1.5

        if not is_album:
            label = album.get("name") or self.clock.meta.get("album", "")

            if label:
                p.setFont(fa)

                box = QRectF(tx, ty, min(tw, fm_a.horizontalAdvance(label) + 26),
                             fm_a.height() * 1.4)
                hot = box.contains(self.mouse_pos)

                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 34 if hot else 20))
                p.drawRoundedRect(box, 8, 8)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QColor(234, 234, 234, 235 if hot else 175))
                p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), label)
                if album.get("uri"):
                    self.hot.append((box, "album", album["uri"]))

                ty += fm_a.height() * 1.7

            dur = self.clock.meta.get("length", 0.0)
            bits = [fmt_time(dur)] if dur else []

            if self.body is not None:
                bits.append(self.source_name(SL.payload(self.body)))
                bits.append({"syllable": "word-synced", "line": "line-synced",
                             "static": "unsynced"}.get(LS.quality(self.body), "—"))

            if bits:
                p.setFont(fs)
                p.setPen(QColor(234, 234, 234, 130))
                p.drawText(QRectF(tx, ty, tw, fm_s.height() * 1.4),
                           int(Qt.AlignmentFlag.AlignLeft), "  ·  ".join(bits))

        y += side + 34
        if is_album:
            tracks = (data or {}).get("tracks") if isinstance(data, dict) else None

            p.setFont(fs)
            p.setPen(QColor(234, 234, 234, 130))
            p.drawText(QRectF(gut, y, W - 2 * gut, fm_s.height() * 1.4),
                       int(Qt.AlignmentFlag.AlignLeft),
                       "loading…" if data is None else
                       (f"{len(tracks)} "
                        + ("popular tracks" if d.get("kind") == "artist" else "tracks")
                        if tracks else "no tracks"))
            y += fm_s.height() * 2.0 - self.detail_scroll

            here = self.clock.tid or ""

            p.save()
            p.setClipRect(QRectF(0, 90, W, H - 90))
            for i, t in enumerate(tracks or []):
                r = QRectF(gut, y, W - 2 * gut, 34)

                if r.bottom() > 90 and r.top() < H:
                    playing = t.get("uri", "").split(":")[-1] == here

                    if r.contains(self.mouse_pos) or playing:
                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(QColor(234, 234, 234, 30 if playing else 18))
                        p.drawRoundedRect(r, 7, 7)
                        p.setBrush(Qt.BrushStyle.NoBrush)

                    p.setFont(fs)
                    p.setPen(QColor(234, 234, 234, 110))
                    p.drawText(QRectF(r.x() + 10, r.y(), 30, r.height()),
                               int(Qt.AlignmentFlag.AlignVCenter), str(i + 1))
                    p.setFont(fa)
                    p.setPen(TEXT if playing else QColor(234, 234, 234, 205))
                    p.drawText(QRectF(r.x() + 46, r.y(), r.width() - 130, r.height()),
                               int(Qt.AlignmentFlag.AlignVCenter),
                               fm_a.elidedText(t.get("name", ""),
                                               Qt.TextElideMode.ElideRight,
                                               r.width() - 140))

                    ms = t.get("ms") or 0

                    if ms:
                        p.setFont(fs)
                        p.setPen(QColor(234, 234, 234, 110))
                        p.drawText(QRectF(r.x(), r.y(), r.width() - 12, r.height()),
                                   int(Qt.AlignmentFlag.AlignRight
                                       | Qt.AlignmentFlag.AlignVCenter),
                                   fmt_time(ms / 1000.0))

                self.detail_rows.append((r, t))
                y += 36

            p.restore()

    def _paint_browse_search(self, p, W: int, H: int, m: dict) -> float:
        gut = m["gutter"]
        fq = self.ui_font(max(15, W * 0.016), QFont.Weight.Black)
        ft = self.ui_font(max(11, W * 0.0105))
        fs = self.ui_font(max(9, W * 0.0086))
        fmq, fmt_, fms = face_metrics(fq), face_metrics(ft), face_metrics(fs)
        y = m["bar_h"] + 20

        p.setFont(fq)
        p.setPen(TEXT)
        self._paint_field(p, self.bq_field,
                          QRectF(gut, y, W - 2 * gut, fmq.height() * 1.4),
                          fmq, "Search Spotify…")
        y += fmq.height() * 1.5
        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 120))

        note = ("searching…" if self.bq_busy else
                (f"{len(self.bq_hits)} results" if self.bq_hits else
                 ("no results" if len(self.bq) >= 2 else "type to search")))

        if self.gq_busy:
            note += " · asking Genius…"

        p.drawText(QRectF(gut, y, W - 2 * gut, fms.height() * 1.4),
                   int(Qt.AlignmentFlag.AlignLeft),
                   f"{note}   ↑↓ pick   Enter play   Esc back")
        y += fms.height() * 1.8 - self.browse_scroll

        rh = m["row_h"]
        section = None

        for i, hit in enumerate(self.bq_hits):
            if hit.get("section") != section:
                section = hit.get("section")

                if y + 30 > m["bar_h"] and y < H:
                    p.setFont(self.ui_font(max(10, W * 0.0092), QFont.Weight.Black))
                    p.setPen(QColor(234, 234, 234, 190))
                    p.drawText(QRectF(gut, y, W - 2 * gut, 26),
                               int(Qt.AlignmentFlag.AlignLeft), section or "")

                y += 30

            r = QRectF(gut, y, W - 2 * gut, rh)

            if r.bottom() > m["bar_h"] and r.top() < H:
                self._paint_hit_row(p, r, hit, i == self.bq_sel, ft, fs, fmt_, fms)

            self.browse_rects.append(("hit", hit, r))
            y += rh

        return max(0.0, y + self.browse_scroll - H + 40)

    def _paint_browse_queue(self, p, W: int, H: int, m: dict) -> float:
        """What is playing and what comes after it.

        Two sections, as Spotify has them: things put there by hand, then what
        the current context would play anyway.
        """
        gut = m["gutter"]
        ft = self.ui_font(max(11, W * 0.0105))
        fs = self.ui_font(max(9, W * 0.0086))
        fh = self.ui_font(max(10, W * 0.0092), QFont.Weight.Black)
        fmt_, fms = face_metrics(ft), face_metrics(fs)
        y = m["bar_h"] + 18 - self.browse_scroll
        rh = m["row_h"]

        def header(text: str, yy: float) -> float:
            if yy + 30 > m["bar_h"] and yy < H:
                p.setFont(fh)
                p.setPen(QColor(234, 234, 234, 190))
                p.drawText(QRectF(gut, yy, W - 2 * gut, 26),
                           int(Qt.AlignmentFlag.AlignLeft), text)

            return yy + 32

        if self.queue_cur:
            y = header("Now playing", y)
            r = QRectF(gut, y, W - 2 * gut, rh)

            if r.bottom() > m["bar_h"] and r.top() < H:
                self._paint_hit_row(p, r, self.queue_cur, True, ft, fs, fmt_, fms,
                                    inline=True)

            self.browse_rects.append(("now", None, r))
            y += rh + 14

        if not self.queue_items:
            p.setFont(ft)
            p.setPen(QColor(234, 234, 234, 140))
            p.drawText(QRectF(gut, y + 10, W - 2 * gut, 40),
                       int(Qt.AlignmentFlag.AlignLeft),
                       "Nothing queued." if self.queue_at else "Reading the queue…")
            return 0.0

        section = ""

        for item in self.queue_items:
            src = item.get("src")

            if src != section:
                section = src
                y = header({"queued": "Next in queue", "autoplay": "Autoplay"}.get(src, "Next up"), y)

            r = QRectF(gut, y, W - 2 * gut, rh)

            if r.bottom() > m["bar_h"] and r.top() < H:
                self._paint_hit_row(p, r, item, False, ft, fs, fmt_, fms,
                                    inline=True)

            self.browse_rects.append(("queue", item, r))
            y += rh

        return max(0.0, y + self.browse_scroll - H + 40)

    def _paint_hit_row(self, p, r: QRectF, hit: dict, sel: bool,
                       ft, fs, fmt_, fms, inline: bool = False) -> None:
        if sel or (self.browse_hover and self.browse_hover[1] is hit):
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 26))
            p.drawRoundedRect(r, 8, 8)
            p.setBrush(Qt.BrushStyle.NoBrush)

        side = r.height() - 12
        art = QRectF(r.x() + 6, r.y() + 6, side, side)
        pm = self.thumb(hit.get("art", ""))
        path = QPainterPath()

        path.addRoundedRect(art, 4, 4)
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        if pm is not None:
            p.drawPixmap(art, pm, QRectF(pm.rect()))
        else:
            p.fillRect(art, QColor(255, 255, 255, 14))

        p.restore()

        tx = art.right() + 12
        tw = r.right() - tx - 70
        name, sub = hit.get("name", ""), hit.get("sub", "")

        if inline:
            box = QRectF(tx, r.y(), tw, r.height())
            align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

            p.setFont(ft)
            p.setPen(QColor(234, 234, 234, 235 if sel else 205))
            if not sub:
                p.drawText(box, align,
                           fmt_.elidedText(name, Qt.TextElideMode.ElideRight, tw))
            else:
                sep = "   ·   "
                sep_w = fmt_.horizontalAdvance(sep)
                sw = min(fms.horizontalAdvance(sub), max(60.0, tw * 0.45))
                nw = max(40.0, min(fmt_.horizontalAdvance(name), tw - sep_w - sw))

                p.drawText(QRectF(tx, r.y(), nw, r.height()), align,
                           fmt_.elidedText(name, Qt.TextElideMode.ElideRight, nw))
                p.setPen(QColor(234, 234, 234, 105))
                p.drawText(QRectF(tx + nw, r.y(), sep_w, r.height()), align, sep)
                p.setFont(fs)
                p.setPen(QColor(234, 234, 234, 150))

                rest = max(0.0, tw - nw - sep_w)

                p.drawText(QRectF(tx + nw + sep_w, r.y(), rest, r.height()), align,
                           fms.elidedText(sub, Qt.TextElideMode.ElideRight, rest))
        else:
            nh, sh = fmt_.height() * 1.2, fms.height() * 1.3
            ty = r.y() + max(0.0, (r.height() - nh - sh) / 2)

            p.setFont(ft)
            p.setPen(QColor(234, 234, 234, 235 if sel else 200))
            p.drawText(QRectF(tx, ty, tw, nh),
                       int(Qt.AlignmentFlag.AlignLeft),
                       fmt_.elidedText(name, Qt.TextElideMode.ElideRight, tw))
            p.setFont(fs)
            p.setPen(QColor(234, 234, 234, 130))
            p.drawText(QRectF(tx, ty + nh, tw, sh),
                       int(Qt.AlignmentFlag.AlignLeft),
                       fms.elidedText(sub, Qt.TextElideMode.ElideRight, tw))

        if hit.get("ms"):
            p.setPen(QColor(234, 234, 234, 110))
            p.drawText(QRectF(r.right() - 64, r.y(), 56, r.height()),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                       fmt_time(hit["ms"] / 1000.0))

    @staticmethod
    def cover_kept(url: str):
        """A cover onto the disk: False when it was there, True once fetched, None when it cannot be had."""
        if art_path(url).exists():
            return False

        return True if art_bytes(url, tries=1) else None

    @staticmethod
    def cover_here(url: str) -> bool:
        """Whether a cover shows without a connection: a file's own, or one on disk at any size."""
        if url.startswith("file:"):
            return True

        return any(art_path(u).exists() for u in {url, *(sized_art(url, n) for n in (1000, 500, 250, 120))})

    def cover_now(self) -> QPixmap | None:
        """The lyrics view's own still cover, once it is the playing song's."""
        tid, url = self.art_full_of
        mine = tid == self.clock.tid if tid else bool(url) and url == self.clock.meta.get("art")

        return self.art_full if mine else None

    def thumb(self, url: str, px: float = 0.0):
        """Cached cover for a card, or None while it is still being fetched; `px`,
        the size it is drawn at in device pixels, picks a smaller copy to fetch."""
        if not url or not self.browse_art:
            return None

        return self.art_cache.get(url, px)

    def open_detail(self, kind: str, payload=None) -> None:
        """The song, or the album it is on, as a page of its own.

        One view for both: an album opened from a song is the same screen with a
        different subject, so going song -> album -> back is a stack rather than
        two screens that each have to know about the other.
        """
        if not self.classic():
            self.homep().open_from_lyrics(kind, payload)
            return

        if kind in ("album", "artist"):
            uri = "" if str(payload or "").startswith("name:") else payload

            if kind == "album" and not uri:
                uri = (self.albums.get(self.clock.tid or "") or {}).get("uri")

            if not uri:
                self.toast(f"no {kind} for this track")
                return

            if self.detail:
                self.detail_stack.append(self.detail)

            self.detail = {"kind": kind, "uri": uri, "data": None}

            self.fetcher.request_album(uri, kind)
        else:
            self.detail = {"kind": "song", "uri": self.clock.tid or "", "data": None}
            self.detail_stack = []

        self.editing = self.show_info = self.show_search = False
        self.view = "detail"
        self.detail_scroll = 0.0

        self.update()

    def close_detail(self) -> None:
        """Back one step, or out to the lyrics if this was the first page."""
        if self.detail_stack:
            self.detail = self.detail_stack.pop()

            if self.detail.get("kind") in ("album", "artist") \
                    and not self.detail.get("data"):
                self.fetcher.request_album(self.detail["uri"], self.detail["kind"])
        else:
            self.detail = None
            self.view = "lyrics"

        self.detail_scroll = 0.0

        self.set_cursor(Qt.CursorShape.ArrowCursor)
        self.update()
