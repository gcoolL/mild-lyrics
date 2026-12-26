"""Rows, tiles, rails and tables: what pages are built from."""

from __future__ import annotations

import os
import pathlib
import re
import time
from typing import NamedTuple

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath

import local_player as LP
import lyric_doc as SL
import stream_source as SS
from sound import sound_quality as SQ
from .common import Ctx, DARK, INK, KIND_LABEL, shade, SORTS, TITLES, W_, words_key


class Cols(NamedTuple):
    """How wide each column of a list is; 0 for one it has not."""

    number: float
    art: float
    title: float
    names: list                 # the extra columns' names
    each: float                 # ...and their width
    plays: float
    lyrics: float
    end: float
    heart: float


class Parts:
    """Rows, tiles, rails and tables: what pages are built from."""

    def _local_index(self) -> tuple[dict, dict]:
        """The library by path and by (title, artist), tags' and file name's; kept per scan."""
        tracks = getattr(self.lib, "tracks", None) or []

        if self._local_idx[0] is not tracks or self._local_idx[1] != len(tracks):
            by_path, by_name = {}, {}

            for t in tracks:
                path = str(t.get("path") or "")

                if not path:
                    continue

                by_path[os.path.normcase(os.path.normpath(path))] = t
                ft, fa = LP._from_name(pathlib.Path(path))
                artist = str(t.get("artist") or "")

                for ti, ar in ((t.get("title") or "", artist),
                               (t.get("title") or "", artist.split(", ")[0]), (ft, fa)):
                    by_name.setdefault((SS.norm(str(ti)), SS.norm(str(ar))), t)

            self._local_idx = (tracks, len(tracks), by_path, by_name)

        return self._local_idx[2], self._local_idx[3]

    def heard_key(self) -> tuple:
        """What rows made from the play log (local_history) rest on, for made()."""
        rows, files = self.log.load(), getattr(self.lib, "tracks", None)

        return self.log.rev, rows, len(rows), files, len(files or ())

    def local_history(self, row: dict) -> dict:
        """A play-log row with the library file it was: by path, else by title and artist."""
        if row.get("uri"):
            return row

        by_path, by_name = self._local_index()

        if not by_path:
            return row

        found = None

        if row.get("path"):
            found = by_path.get(os.path.normcase(os.path.normpath(str(row["path"]))))

        if found is None:
            title, artist = SS.norm(row.get("title") or ""), SS.norm(row.get("artist") or "")

            if title and (artist or row.get("player") == LP.APP):   # no artist: only our own plays
                found = by_name.get((title, artist))

        if found is None:
            return row

        out = dict(row)

        for key in ("path", "title", "artist", "album", "art"):
            if found.get(key):
                out[key] = found[key]

        if found.get("ms") and not out.get("len"):
            out["len"] = found["ms"] / 1000.0

        out["_track"] = found

        return out

    # ============================================================ dispatch
    def paint_page(self, p: QPainter, x: float, y: float, w: float, L: dict) -> float:
        fn = getattr(self, "page_" + self.page, None)

        if fn is None:
            fn = self.page_home

        return fn(p, x, y, w, L) - y

    def vis(self, r: QRectF) -> bool:
        return r.bottom() >= self.content.top() and r.top() <= self.content.bottom()

    # ========================================================== components
    def title(self, p, x, y, w, s: str, sub: str = "") -> float:
        S = self.S
        px = {"L": 34, "M": 30, "S": 26, "XS": 22}[self.bp]

        self.text(p, QRectF(x, y, w, S(px * 1.3)), s, px, W_.Black)
        y += S(px * 1.3)
        if sub:
            self.text(p, QRectF(x, y + S(4), w, S(22)), sub, 14.5, W_.Medium, self.a(0.55))
            y += S(28)

        return y

    def head(self, p, x, y, w, s: str, sub: str = "", link: str = "", link_kind: str = "",
             link_arg=None, px: float = 22, go: tuple | None = None) -> float:
        """A shelf's heading; `go` (kind, payload): the title itself opens it, a › after it,
        as Apple Music's "More By The Beatles ›"."""
        S = self.S
        lw = 0.0

        if go is not None:
            hot = self.hot(*go)
            tw = self.text(p, QRectF(x, y, w - S(40), S(px * 1.35)), s, px, W_.Black, INK)
            ic = S(px * 0.7)

            self.icon(p, "right", QRectF(x + tw + S(6), y + (S(px * 1.35) - ic) / 2, ic, ic),
                      INK if hot else self.a(0.55))
            self.hit(go[0], go[1], QRectF(x, y, tw + S(8) + ic, S(px * 1.35)))
            y += S(px * 1.35)
            if sub:
                self.text(p, QRectF(x, y, w, S(20)), sub, 13.5, W_.Medium, self.a(0.55))
                y += S(22)

            return y + S(10)

        if link:
            fm = self.fm(14.5, W_.DemiBold)
            lw = fm.horizontalAdvance(link)
            lr = QRectF(x + w - lw, y + S(4), lw, S(24))

            self.text(p, lr, link, 14.5, W_.DemiBold, self.a(0.95 if self.hot(link_kind, link_arg) else 0.62),
                      elide=False)
            self.hit(link_kind, link_arg, lr)

        self.text(p, QRectF(x, y, w - lw - S(12), S(px * 1.35)), s, px, W_.Black)
        y += S(px * 1.35)
        if sub:
            self.text(p, QRectF(x, y, w - lw - S(12), S(20)), sub, 13.5, W_.Medium, self.a(0.55))
            y += S(22)

        return y + S(10)

    def tiles(self, p, x, y, w, items: list, cols: int, round_: bool = False, dismiss: bool = False,
              why: bool = False, lines: int = 2, px: float = 15.5, max_rows: int = 1000) -> float:
        S = self.S

        if not items:
            return y

        gap = S(16)
        cw = (w - gap * (cols - 1)) / cols
        th = cw + S(8) + S(22) + (S(20) if lines > 1 else 0) + (S(36) if why else 0)

        for i, it in enumerate(items[:cols * max_rows]):
            r, c = divmod(i, cols)
            tx, ty = x + c * (cw + gap), y + r * (th + S(14))
            card = QRectF(tx, ty, cw, th)

            if not self.vis(card):
                continue

            art = QRectF(tx, ty, cw, cw)
            hot = self.hot("item", it)

            if hot:
                self.rr(p, card.adjusted(-S(8), -S(8), S(8), S(4)), S(10), self.a(0.06))

            if it.get("uri") == "liked":
                self.liked_art(p, art, S(8))
            else:
                self.cover(p, art, it.get("art", ""), S(8), it.get("name", ""), round_=round_)

            self.hit("item", it, card)
            if hot and it.get("kind") in ("track", "local", "song"):
                pb = QRectF(art.right() - S(50), art.bottom() - S(50), S(40), S(40))

                self.rr(p, pb, S(20), INK)
                self.icon(p, "play", pb.adjusted(S(12), S(11), -S(10), -S(11)), DARK)

            if dismiss and (hot or self.hot("dismiss", it)):
                xb = QRectF(art.right() - S(34), art.y() + S(8), S(26), S(26))

                self.rr(p, xb, S(13), QColor(16, 16, 21, 190))
                self.icon(p, "x", xb.adjusted(S(7), S(7), -S(7), -S(7)))
                self.hit("dismiss", it, xb)

            cov = it.get("_cov")

            if cov is not None:
                self.cov_badge(p, art, cov, round_)

            ty2 = art.bottom() + S(8)

            self.text(p, QRectF(tx, ty2, cw, S(22)), it.get("name", ""), px, W_.Bold,
                      align=Qt.AlignmentFlag.AlignHCenter if round_ else Qt.AlignmentFlag.AlignLeft)
            if lines > 1:
                self.text(p, QRectF(tx, ty2 + S(22), cw, S(20)), self.who(it), 13.5, W_.Medium,
                          self.a(0.55),
                          align=Qt.AlignmentFlag.AlignHCenter if round_ else Qt.AlignmentFlag.AlignLeft)

            if why and it.get("why"):
                self.wrap(p, tx, ty2 + S(44), cw, it["why"], 12, W_.Medium, self.a(0.5), rows=2, lh=1.3)

        rows = (min(len(items), cols * max_rows) + cols - 1) // cols

        return y + rows * (th + S(14))

    def rail(self, p, x, y, w, items: list, cols: int, key: str, round_: bool = False, lines: int = 2) -> float:
        """Tiles in one row that scrolls sideways, Apple Music's shelf: `cols` show at a time, the
        same size as tiles() makes them; a sideways swipe or Shift and the wheel moves it, and
        arrows at its ends while the pointer is on it. Returns the y below it."""
        S = self.S

        if not items:
            return y

        if len(items) <= cols:
            return self.tiles(p, x, y, w, items, cols, round_=round_, lines=lines, max_rows=1)

        gap = S(16)
        cw = (w - gap * (cols - 1)) / cols
        step = cw + gap
        th = cw + S(8) + S(22) + (S(20) if lines > 1 else 0)
        most = max(0.0, len(items) * step - gap - w)
        off = max(0.0, min(most, self.scroll_off.get(key, 0.0)))
        self.scroll_off[key] = off
        box = QRectF(x - S(8), y - S(10), w + S(16), th + S(20))

        self.scrollers.append((key, box, most, "x"))

        first = max(0, int(off // step))
        last = min(len(items), int((off + w) // step) + 1)
        shown = items[first:last]

        p.save()
        p.setClipRect(box, Qt.ClipOperation.IntersectClip)

        was, self._hit_clip = self._hit_clip, box.intersected(self.content)

        try:
            self.tiles(p, x - off + first * step, y, len(shown) * step - gap, shown, len(shown), round_=round_,
                       lines=lines, max_rows=1)
        finally:
            self._hit_clip = was

            p.restore()

        if self._under == key:
            ay = y + cw / 2 - S(18)

            for d, ic, ax in ((-1, "back", x - S(4)), (1, "right", x + w - S(32))):
                if (off <= 0 and d < 0) or (off >= most and d > 0):
                    continue

                ar = QRectF(ax, ay, S(36), S(36))
                hot = self.hot("rail", (key, d))

                self.rr(p, ar, S(18), QColor(16, 16, 21, 235 if hot else 200), self.a(0.18))
                self.icon(p, ic, ar.adjusted(S(9), S(9), -S(9), -S(9)), INK if hot else self.a(0.85))
                self.hit("rail", (key, d), ar)

        return y + th + S(14)

    RAIL_GLIDE = 0.38        # s an arrow's step takes to slide, easing out

    RAIL_NOTCH = 0.18        # s a wheel notch's step takes

    def rail_glide_to(self, key: str, to: float, most: float, dur: float) -> None:
        """Slide shelf `key` to `to` over `dur` seconds, on from where a slide under way was going."""
        now = self.scroll_off.get(key, 0.0)
        self._glides[key] = {"from": now, "to": max(0.0, min(most, to)), "t0": self.v.frame_now(), "at": now,
                             "dur": dur}

        self.v.update()

    def rail_aim(self, key: str) -> float:
        """Where shelf `key` is headed: a slide's end, else where it is."""
        g = self._glides.get(key)
        now = self.scroll_off.get(key, 0.0)

        return g["to"] if g and abs(g["at"] - now) <= 0.5 else now

    def rail_step(self, key: str, d: int) -> None:
        """An arrow at a shelf's end: on by most of what shows, sliding there (rail_glide)."""
        for k, box, most, _axis in self.scrollers:
            if k == key:                    # a second click: on from where the first was going
                self.rail_glide_to(key, self.rail_aim(key) + d * (box.width() - self.S(16)) * 0.8, most,
                                   self.RAIL_GLIDE)
                return

    def rail_glide(self) -> bool:
        """Move each shelf an arrow sent sliding a frame on; True while any still moves. A wheel or
        swipe on it meanwhile (its offset no longer the one set here) takes over. Timed on the frame's
        own time (frame_now), not time.monotonic, which moves in 15.6ms steps on Windows: the slide
        stuttered at 60Hz and up."""
        glides = self._glides

        if not glides:
            return False

        t = self.v.frame_now()

        for key, g in list(glides.items()):
            if abs(self.scroll_off.get(key, 0.0) - g["at"]) > 0.5:
                del glides[key]
                continue

            k = max(0.0, min(1.0, (t - g["t0"]) / g.get("dur", self.RAIL_GLIDE)))
            e = 1 - (1 - k) ** 3
            g["at"] = self.scroll_off[key] = g["from"] + (g["to"] - g["from"]) * e

            if k >= 1.0:
                del glides[key]

        return True

    BOX_WHEEL = 0.18        # of the way there each 1/240 s, after the wheel: as the page itself goes

    BOX_FOLLOW = 0.037      # ...and after the song: as the mini player's column goes

    def box_to(self, key: str, to: float, ease: float) -> None:
        """Send box `key`, one that scrolls down on its own, to `to`: eased there (box_glide)."""
        self._boxes[key] = (to, ease)

        self.v.update()

    def box_aim(self, key: str) -> float:
        """Where box `key` is headed, else where it is."""
        return self._boxes[key][0] if key in self._boxes else self.scroll_off.get(key, 0.0)

    def box_off(self, key: str, most: float) -> float:
        """How far box `key` is scrolled, it and where it is headed kept within `most`."""
        if key in self._boxes:
            to, ease = self._boxes[key]
            self._boxes[key] = (max(0.0, min(most, to)), ease)

        off = self.scroll_off[key] = max(0.0, min(most, self.scroll_off.get(key, 0.0)))

        return off

    def box_glide(self) -> bool:
        """Move each box on by a frame; True while any moved."""
        moved = bool(self._boxes)

        for key, (to, ease) in list(self._boxes.items()):
            gap = to - self.scroll_off.get(key, 0.0)

            if abs(gap) <= 0.4:
                self.scroll_off[key] = to

                del self._boxes[key]
            else:
                self.scroll_off[key] = to - gap * (1.0 - self.v.per_frame(ease))

        return moved

    ABOUT_ROWS = 6          # lines an About shows before "Read more"

    def about(self, p, x, y, w, title: str, text: str, source: str, key: str) -> float:
        """An "About" part of a page, Apple Music's: a hairline, the heading, the text in its
        paragraphs, ABOUT_ROWS lines of it until "Read more" ("Show less" folds it again), and
        where it is from. Set for reading: 16px, a line about 75 characters long, room between
        lines and paragraphs; folded, the last line fades out instead of stopping at "…".
        Returns the y below it; nothing without text."""
        if not text:
            return y

        S = self.S

        p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
        y += S(22)
        self.text(p, QRectF(x, y, w, S(28)), title, 19, W_.Black, self.a(0.62))
        y += S(42)

        px = 16
        fm = self.fm(px, W_.Medium)
        bw = min(w, fm.horizontalAdvance("x") * 75 * 1.05)
        row = fm.height() * 1.45
        opened = key in self.blurb_open
        # Apple writes some bios as one block (Linkin Park's, sixteen lines): a long paragraph is
        # broken at sentence ends into ones of about four lines. Its words are left as they are.
        paras = []

        for q in (q.strip() for q in text.split("\n")):
            if not q:
                continue

            lines = self.lines_of(q, bw, px, W_.Medium)

            if len(lines) <= 6:
                paras.append(lines)
                continue

            per = len(q) / len(lines) * 3.5         # characters in about three and a half lines
            chunk = ""

            for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“‘(])", q):
                if chunk and len(chunk) + len(sent) > per:
                    paras.append(self.lines_of(chunk, bw, px, W_.Medium))

                    chunk = sent
                else:
                    chunk = (chunk + " " + sent).strip()

            if chunk:
                paras.append(self.lines_of(chunk, bw, px, W_.Medium))

        total = sum(len(q) for q in paras)
        long_ = total > self.ABOUT_ROWS
        left = total if opened or not long_ else self.ABOUT_ROWS
        top = y

        for i, lines in enumerate(paras):
            if left <= 0:
                break

            for j, ln in enumerate(lines[:left]):
                last = not opened and long_ and left - j == 1

                self.text(p, QRectF(x, y, bw + S(20), row), ln, px, W_.Medium,
                          self.a(0.32 if last else 0.86), elide=False)
                y += row

            left -= len(lines)
            if left > 0 and i < len(paras) - 1:
                y += S(12)                          # between paragraphs

        if long_:
            hot = self.hot("act", ("blurb", key))
            say = "Show less" if opened else "Read more"
            tw = self.fm(14, W_.Bold).horizontalAdvance(say)
            mr = QRectF(x, y + S(8), tw + S(22), S(24))
            light = self.tint_now[1] if getattr(self, "tint_now", None) else INK

            self.text(p, QRectF(mr.x(), mr.y(), tw + S(2), mr.height()), say, 14, W_.Bold,
                      light if not hot else INK, elide=False)
            self.icon(p, "up" if opened else "down", QRectF(mr.x() + tw + S(6), mr.center().y() - S(7), S(14), S(14)),
                      light if not hot else INK)
            self.hit("act", ("blurb", key), QRectF(x, top, bw, mr.bottom() - top))

            y = mr.bottom()

        if source:
            self.text(p, QRectF(x, y + S(12), bw, S(20)), f"From {source}", 12.5, W_.Medium, self.a(0.4))
            y += S(32)

        return y + S(30)

    def liked_art(self, p, r: QRectF, rad: float, heart: float = 0.0) -> None:
        """Liked songs' cover; `heart`: how wide its heart is, else three tenths of it."""
        g = QLinearGradient(r.topLeft(), r.bottomRight())

        g.setColorAt(0, QColor(106, 74, 176))
        g.setColorAt(1, QColor(150, 170, 220))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, rad, rad)
        p.setBrush(Qt.BrushStyle.NoBrush)

        side = heart or r.width() * 0.3

        self.icon(p, "heartF", QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side), INK)

    def cov_badge(self, p, art: QRectF, cov: float, round_: bool) -> None:
        S = self.S
        s = f"{int(round(cov * 100))}%"
        fm = self.fm(11.5, W_.Bold)
        w = fm.horizontalAdvance(s) + S(26)
        r = (QRectF(art.center().x() - w / 2, art.bottom() - S(28), w, S(20)) if round_
             else QRectF(art.x() + S(8), art.y() + S(8), w, S(20)))

        self.rr(p, r, S(6), QColor(16, 16, 21, 190))
        self.icon(p, "mic", QRectF(r.x() + S(6), r.center().y() - S(6), S(12), S(12)))
        self.text(p, QRectF(r.x() + S(20), r.y(), w - S(22), r.height()), s, 11.5, W_.Bold, elide=False)

    def table(self, p, x, y, w, rows: list, extra: list[str] = (), end: str = "TIME",
              ctx_uri: str = "", numbers: bool = True, art: bool = True, panel: bool = True,
              context: list | None = None, sort: str = "", bare: bool = False) -> float:
        """The design's list: #, cover, title and artist, extra columns, lyrics, time, heart.
        `sort`: the by_sort list its headers sort, "" for fixed headers. `bare`: Apple Music's
        album list, no box and no header row, a hairline between songs, ▶ for the number on hover."""
        S = self.S
        cols = self.table_cols(w, rows, extra, numbers, art, bare)
        top = y
        self.row_rects = []

        y += S(12)
        if context is None:
            context = [r for r in rows if "head" not in r]
            plain = len(context) == len(rows)
        else:                                   # (a list that is its own context has no headings)
            plain = context is rows or not any("head" in r for r in rows)

        context = Ctx(context)

        self._tables.append(rows)
        if panel and not bare:
            y = self.table_head(p, x, y, w, cols, end, sort)

        rh = S(60) if art else S(46 if bare else 44)
        span, end_y = range(len(rows)), None
        first_row = True

        if len(rows) > 200 and plain:
            # one row height all the way down: only the rows on screen are walked
            step, c = rh + S(2), self.content
            first = max(0, int((c.top() - y) // step) - 1)
            span = range(first, min(len(rows), int((c.bottom() - y) // step) + 2))
            end_y, y = y + len(rows) * step, y + first * step

        for i in span:
            r = rows[i]

            if "head" in r:
                self.text(p, QRectF(x + S(12), y + S(8), w, S(24)), r["head"], 13, W_.Bold, self.a(0.62))
                y += S(36)
                continue

            rr = QRectF(x + S(8), y, w - S(16), rh)

            self.row_rects.append((r, rr))
            if bare and not first_row:
                p.fillRect(QRectF(rr.x() + cols.number, y - S(1), rr.width() - cols.number, 1), self.a(0.08))

            first_row = False

            if self.vis(rr):
                self.table_row(p, rr, r, i, cols, bare, ctx_uri, context)

            y += rh + S(2)

        if end_y is not None:
            y = end_y

        y += S(12)
        if panel and not bare:
            self.rr(p, QRectF(x, top, w, y - top), S(12), self.a(0.04), self.a(0.10))

        return y

    def table_cols(self, w: float, rows: list, extra: list[str], numbers: bool, art: bool, bare: bool) -> Cols:
        """How wide each column of a list `w` wide is, at this window's size."""
        S = self.S
        rail = self.bp in ("S", "XS")
        names = [] if rail else list(extra)
        number, cover, end, heart = S(32) if numbers else 0.0, S(52) if art else 0.0, S(64), S(36)
        lyrics = 0.0 if self.bp == "XS" else S(110)
        plays = S(96) if bare and not rail and any(r.get("_plays") for r in rows) else 0.0
        rest = w - S(24) - number - cover - lyrics - end - heart - plays
        title = rest * (1.6 / (1.6 + len(names))) if names else rest

        return Cols(number, cover, title, names, (rest - title) / max(1, len(names)), plays, lyrics, end, heart)

    def table_head(self, p, x, y, w, cols: Cols, end: str, sort: str) -> float:
        """The columns' names, those of the by_sort list `sort` sorting it; returns the y under them."""
        S = self.S
        hx = x + S(12)
        named = [("#" if cols.number else "", cols.number), ("", cols.art), ("TITLE", cols.title)]

        named += [(e, cols.each) for e in cols.names]
        named += [("LYRICS" if cols.lyrics else "", cols.lyrics), (end, cols.end)]
        for label, cw in named:
            al = Qt.AlignmentFlag.AlignRight if label == end else Qt.AlignmentFlag.AlignLeft

            if sort and label in SORTS:
                self.sort_head(p, QRectF(hx, y, cw, S(24)), sort, label, al)
                if label == "TITLE" and cols.art:
                    self.sort_head(p, QRectF(hx + self.fm(13, W_.Bold).horizontalAdvance("TITLE ▲") + S(16),
                                             y, cw, S(24)), sort, "ARTIST", al)
            else:
                self.text(p, QRectF(hx, y, cw, S(24)), label, 13, W_.Bold, self.a(0.55), al)

            hx += cw

        y += S(32)
        p.fillRect(QRectF(x + S(12), y, w - S(24), 1), self.a(0.08))
        return y + S(8)

    def table_row(self, p, rr: QRectF, r: dict, i: int, cols: Cols, bare: bool, ctx_uri: str, context: list) -> None:
        """One song of a list, its `i`th row: fainter when it cannot be played here."""
        hot = self.hot("item", r) or self.hot("heart", r)
        lit, gone = p.opacity(), self.away(r)

        if gone:                        # offline, and not on this computer
            p.setOpacity(lit * 0.35)

        self.row_back(p, rr, r, hot)

        x = self.row_cells(p, rr, r, i, cols, bare, hot)

        if not r.get("locked"):         # a pre-release's song not out yet: nothing to play
            S = self.S

            self.heart(p, QRectF(x + S(12), rr.center().y() - S(8), S(16), S(16)), r)
            if ctx_uri and "_ctx" not in r:
                r["_ctx"] = ctx_uri

            r["_list"] = context

            self.hit("item", r, QRectF(rr.x(), rr.y(), rr.width() - cols.heart, rr.height()))

        if gone:
            p.setOpacity(lit)

    def row_back(self, p, rr: QRectF, r: dict, hot: bool) -> None:
        """What a row stands on: picked, playing or found, or under the pointer."""
        S = self.S
        sel = r.get("_on") or (self.page == "search" and self.sel == r.get("_i", -9))

        if self.is_picked(r):
            tint = QColor(self.accent()[1])

            tint.setAlphaF(0.30 if hot else 0.24)
            self.rr(p, rr, S(4), tint)
        elif hot or sel:
            self.rr(p, rr, S(8), self.a(0.08 if sel else 0.06))

    def row_cells(self, p, rr: QRectF, r: dict, i: int, cols: Cols, bare: bool, hot: bool) -> float:
        """A row's number, cover, names and columns; returns the x after them."""
        S = self.S
        cx = rr.x() + S(4)

        if cols.number:
            self.row_number(p, cx, rr, r, r.get("_n", i + 1), cols, bare, hot)
            cx += cols.number

        if cols.art:
            self.cover(p, QRectF(cx, rr.y() + (rr.height() - S(44)) / 2, S(44), S(44)), r.get("art", ""), S(6),
                       r.get("name", ""), label=False)
            cx += cols.art

        self.row_name(p, cx, rr, r, cols, bare)

        cx += cols.title

        said = r.get("_x") or []

        for k in range(len(cols.names)):
            val = said[k] if k < len(said) else ""

            self.text(p, QRectF(cx, rr.y(), cols.each - S(12), rr.height()), val, 14.5, W_.Medium, self.a(0.62))
            cx += cols.each

        if cols.plays:
            self.text(p, QRectF(cx, rr.y(), cols.plays - S(12), rr.height()), r.get("_plays", ""), 13.5, W_.Medium,
                      self.a(0.45), Qt.AlignmentFlag.AlignRight)
            cx += cols.plays

        if cols.lyrics and r.get("locked"):
            self.text(p, QRectF(cx, rr.y(), cols.lyrics, rr.height()), r.get("_out") or "Not out yet", 13.5,
                      W_.DemiBold, self.a(0.4))
            cx += cols.lyrics
        elif cols.lyrics:
            kl = KIND_LABEL.get(self.kind_of(r) or "", "")

            if kl:
                self.badge(p, cx, rr.center().y(), kl)

            cx += cols.lyrics

        endv = r.get("_end")

        if endv is None:
            endv = self.fmt(r.get("ms", 0))

        self.text(p, QRectF(cx, rr.y(), cols.end, rr.height()), endv, 14, W_.DemiBold,
                  self.a(0.3 if r.get("locked") else 0.55), Qt.AlignmentFlag.AlignRight)
        return cx + cols.end

    def row_number(self, p, cx: float, rr: QRectF, r: dict, n: int | str, cols: Cols, bare: bool, hot: bool) -> None:
        """Its number, or ▶ on an album's playing row and the one under the pointer."""
        S = self.S

        if bare and not r.get("locked") and (hot or r.get("_on")):
            ic = S(13)

            self.icon(p, "play", QRectF(cx + S(2), rr.center().y() - ic / 2, ic, ic),
                      self.tint_now[1] if r.get("_on") else INK)
        else:
            self.text(p, QRectF(cx, rr.y(), cols.number, rr.height()), str(n) if n != "" else "", 14.5, W_.DemiBold,
                      self.a(0.3 if r.get("locked") else 0.55))

    def row_name(self, p, cx: float, rr: QRectF, r: dict, cols: Cols, bare: bool) -> None:
        """Its title, and who by under it when the list has covers."""
        S = self.S
        name = r.get("name", "")
        sub = self.who(r)

        if cols.art and sub:
            self.text(p, QRectF(cx, rr.y() + S(8), cols.title - S(12), S(24)), name, 15.5, W_.Bold,
                      INK if not r.get("_on") else self.accent()[1])
            self.text(p, QRectF(cx, rr.y() + S(31), cols.title - S(12), S(20)), sub, 13.5, W_.Medium,
                      self.a(0.55))
        elif cols.art:
            self.text(p, QRectF(cx, rr.y(), cols.title - S(12), rr.height()), name, 15.5, W_.Bold,
                      INK if not r.get("_on") else self.accent()[1])
        else:
            tw = self.text(p, QRectF(cx, rr.y(), cols.title - S(12), rr.height()), r.get("_title") or name, 15.5,
                           W_.DemiBold if bare else W_.Bold,
                           self.a(0.4) if r.get("locked") else self.tint_now[1] if bare and r.get("_on")
                           else INK)

            if r.get("feat"):           # a little fainter than the title
                self.text(p, QRectF(cx + tw + S(6), rr.y(), cols.title - tw - S(18), rr.height()), r["feat"], 14.5,
                          W_.Medium, self.a(0.25 if r.get("locked") else 0.5))

    def sort_head(self, p, r: QRectF, sort: str, label: str, al) -> None:
        """One clickable header: its arrow while the list is sorted by it."""
        col = SORTS[label]
        now = self.sorts.get(sort, "")
        said = label + (" ▲" if now == col else " ▼" if now == "-" + col else "")
        w = self.fm(13, W_.Bold).horizontalAdvance(said) + self.S(4)
        tight = QRectF(r.right() - w if al == Qt.AlignmentFlag.AlignRight else r.x(), r.y(), w, r.height())
        lit = now.lstrip("-") == col or self.hot("sort", (sort, col))

        self.text(p, tight, said, 13, W_.Bold, self.a(0.9 if lit else 0.55), al)
        self.hit("sort", (sort, col), tight)

    def sort_click(self, sort: str, col: str) -> None:
        """Up, then down, then the list's own order again."""
        now = self.sorts.get(sort, "")
        nxt = "-" + col if now == col else "" if now == "-" + col else col

        if nxt:
            self.sorts[sort] = nxt
        else:
            self.sorts.pop(sort, None)

        self.v.home_sorts = ";".join(f"{k}={c}" for k, c in self.sorts.items())

        self.v.autosave()

    def by_sort(self, sort: str, rows: list) -> list:
        """`rows` in the order its list's header was clicked to, empty values last; else as given."""
        how = self.sorts.get(sort, "")
        col, down = how.lstrip("-"), how.startswith("-")

        if not col:
            return rows

        fold = lambda s: str(s or "").casefold()                    # noqa: E731

        def n(r):
            return int((r.get("_track") or r).get("n") or 0)

        key = {"title": lambda r: fold(r.get("name")),
               "artist": lambda r: (fold(self.who(r)), fold(r.get("album")), n(r), fold(r.get("name"))),
               "album": lambda r: (fold(r.get("album")), n(r), fold(r.get("name"))),
               "fmt": lambda r: SQ.rank((r.get("_track") or {}).get("q")),
               "plays": lambda r: SS.plays_of(r.get("plays_text", "")),
               "lyrics": lambda r: "wlrn".find(self.kind_of(r) or "-") + 1,
               "ms": lambda r: r.get("ms") or 0}.get(col)

        if key is None:
            return rows

        lead = (lambda k: k[0] if isinstance(k, tuple) else k)       # noqa: E731
        have = [r for r in rows if "head" not in r and lead(key(r))]
        gone = [r for r in rows if "head" not in r and not lead(key(r))]

        return sorted(have, key=key, reverse=down) + gone

    def fmt(self, ms: float) -> str:
        s = int(round((ms or 0) / 1000))

        return f"{s // 60}:{s % 60:02d}" if s else ""

    def empty(self, p, x, y, w, s: str) -> float:
        S = self.S
        r = QRectF(x, y, w, S(90))

        self.rr(p, r, S(12), self.a(0.04), self.a(0.10))
        self.wrap(p, x + S(24), y + S(24), w - S(48), s, 15, W_.Medium, self.a(0.62), rows=2)
        return y + S(110)

    def filters_bar(self, p, x, y, w, page: str, opts: list[str], action: str = "",
                    action_kind: str = "", default: str = "", more: tuple = ()) -> None:
        S = self.S
        right = x + w

        if action:
            b = self.button(p, right, y, action, "act", action_kind, right=True)
            right = b.x() - S(10)

        if more:                                # a second button, left of the first: (label, act)
            right = self.button(p, right, y, more[0], "act", more[1], right=True).x() - S(10)

        if opts and self.bp not in ("XS",):
            cur = self.filters.get(page, default or opts[0])

            self.seg(p, right, y, [(o, o) for o in opts], cur, "filter:" + page, right=True, h=40)   # the button's

    def matches(self, r: dict, f: str) -> bool:
        if f in ("All", "", None):
            return True

        k = self.kind_of(r)

        if f == "Word-by-word":
            return k == "w"

        if f == "Line":
            return k in ("l", "r")

        if f == "No lyrics":
            return k == "n" or (k is None and r.get("kind") == "local")

        return True

    # ========================================================== list pages
    def list_head(self, p, x, y, w, page: str, sub: str, opts: list[str] = (), action: str = "",
                  action_kind: str = "", more: tuple = ()) -> float:
        S = self.S
        title = TITLES.get(page, page)
        right_w = 0.0

        if opts or action or more:
            fm = self.fm(15, W_.DemiBold)
            right_w = sum(fm.horizontalAdvance(o) + S(28) for o in opts) + S(8)

            right_w += (self.fm(16, W_.Bold).horizontalAdvance(action) + S(42)) if action else 0
            right_w += (self.fm(16, W_.Bold).horizontalAdvance(more[0]) + S(52)) if more else 0

        wide = w - right_w > S(360)
        y1 = self.title(p, x, y, w - (right_w if wide else 0), title, sub)

        self.filters_bar(p, x, (y + S(20)) if wide else y1 + S(6), w, page, list(opts), action, action_kind,
                         more=more)
        return (y1 if wide else y1 + S(52)) + S(20)

    def page_glow(self, p, y: float, tint: QColor, bg: str = "") -> None:
        """The top of an item page in its cover's colour, fading into the page: Apple's own colour
        for the artwork when it gave one (From Zero's dark teal), else a soft wash of the cover's."""
        S, c = self.S, self.content
        band = QRectF(c.x(), min(c.y(), y - S(60)), c.width(), (y - S(60) - min(c.y(), y - S(60))) + S(560))

        if not band.intersects(c):
            return

        base = QColor(bg) if bg else QColor()

        if base.isValid() and base.lightnessF() > 0.34:
            # A white or pale cover's own colour put white under white text: its hue, kept dark.
            base = shade(base, 0.24 if base.hslSaturationF() > 0.12 else 0.16)

        p.save()
        p.setClipRect(c, Qt.ClipOperation.IntersectClip)
        if base.isValid():
            g = QLinearGradient(band.topLeft(), band.bottomLeft())

            for at, a in ((0.0, 235), (0.55, 170), (1.0, 0)):
                k = QColor(base)

                k.setAlpha(a)
                g.setColorAt(at, k)

            p.fillRect(band, g)
        else:
            k = shade(tint, 0.26, 0.40)
            g = QLinearGradient(band.topLeft(), band.bottomLeft())

            for at, a in ((0.0, 190), (0.45, 120), (1.0, 0)):
                kk = QColor(k)

                kk.setAlpha(a)
                g.setColorAt(at, kk)

            p.fillRect(band, g)

        p.restore()

    def hero(self, p, x, y, w, art: str, label: str, name: str, meta_bits: list, round_: bool = False,
             mosaic: list | None = None, second: list | None = None, caption: str | list = "", blurb: str = "",
             blurb_key: str = "", tint: QColor | None = None, motion: str = "",
             caps: bool = False, spare=None) -> tuple[float, float, float]:
        """Apple Music's head of an album, song or playlist: a large shadowed cover (or its moving
        one), the title, the artist as a second line in the cover's colour, a small caption
        ("ROCK · 2024") and the editorial note; returns (y for buttons, x of text, bottom of cover).
        Without `second` the old line of `meta_bits` goes under the title (the playlist page's).
        `spare`: a picture to show while `art` has none. `caps`: a caption given as bits (links, tips) still in the small capitals of a plain one."""
        S = self.S
        side = S({"L": 270, "M": 220, "S": 160, "XS": 110}[self.bp])
        art_r = QRectF(x, y, side, side)
        rad = S(10)
        # A soft shadow, a little low, as Apple's: many faint layers a pixel or two apart (four
        # strong ones 4px apart read as rings round the cover).
        n = 12

        for k in range(n, 0, -1):
            g = S(k * 1.5)

            self.rr(p, art_r.adjusted(-g, -g + S(8), g, g + S(8)), rad + g, QColor(0, 0, 0, 9))

        if mosaic:
            q = side / 2

            for i, m in enumerate(mosaic[:4]):
                self.cover(p, QRectF(x + (i % 2) * q, y + (i // 2) * q, q, q), m.get("art", ""), 0,
                           m.get("name", ""), label=False)
        else:
            frame = self.motion.image(motion, side * self.v.devicePixelRatioF(), art_r) if motion else None

            if frame is not None:
                path = QPainterPath()

                path.addRoundedRect(art_r, rad, rad)
                p.save()
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(art_r, frame, QRectF(frame.rect()))
                p.restore()
            else:
                self.cover(p, art_r, art, rad, name, round_=round_, spare=spare)

        tx = art_r.right() + S({"L": 36, "M": 28, "S": 20, "XS": 14}[self.bp])
        tw = x + w - tx
        _acc, light = tint if tint is not None else self.accent()

        if second is None:                          # the playlist page's: kicker, big title, a line
            ty = y + max(0.0, side - S(170))

            self.text(p, QRectF(tx, ty, tw, S(20)), label, 13.5, W_.Bold, self.a(0.62))

            big = {"L": 60, "M": 48, "S": 38, "XS": 28}[self.bp]
            fm = self.fm(big, W_.Black)

            while big > 26 and fm.horizontalAdvance(name) > tw:
                big -= 4

                fm = self.fm(big, W_.Black)

            self.text(p, QRectF(tx, ty + S(20), tw, S(big * 1.25)), name, big, W_.Black)

            my = ty + S(20 + big * 1.25)

            self.link_line(p, tx, my, tw, meta_bits, 15, W_.Medium, self.a(0.62), INK)
            return max(my + S(36), y), tx, art_r.bottom()

        big, sec = {"L": (38, 28), "M": (32, 24), "S": (26, 20), "XS": (21, 17)}[self.bp]
        fm = self.fm(big, W_.Black)

        while big > 18 and fm.horizontalAdvance(name) > tw:
            big -= 2

            fm = self.fm(big, W_.Black)

        nh, sh, ch = S(big * 1.3), S(sec * 1.3), S(20) if caption else 0.0
        brows = 0 if not blurb or self.bp == "XS" else (12 if blurb_key in self.blurb_open else
                                                        3 if self.bp in ("L", "M") else 2)
        bh = self.fm(14, W_.Medium).height() * 1.35 * min(brows, max(1, len(blurb) // 60 + 1)) if brows else 0.0
        block = nh + sh + ch + (S(14) + bh if bh else 0.0) + S(22) + S(40)
        ty = y + max(0.0, (side - block) / 2)

        self.text(p, QRectF(tx, ty, tw, nh), name, big, W_.Black)
        ty += nh
        self.link_line(p, tx, ty, tw, second, sec, W_.Medium, light, shade(light, 0.92), h=sec * 1.3, underline=False)
        ty += sh
        if isinstance(caption, list) and caption and caps:     # the album's genre link and year
            self.link_line(p, tx, ty, tw, caption, 12.5, W_.Bold, self.a(0.55), INK, h=20, underline=False,
                           upper=True)
            ty += ch
        elif isinstance(caption, list) and caption:     # with links: the song's album
            self.link_line(p, tx, ty, tw, caption, 13.5, W_.DemiBold, self.a(0.62), INK, h=20, underline=False)
            ty += ch
        elif caption:
            self.text(p, QRectF(tx, ty, tw, S(20)), caption.upper(), 12.5, W_.Bold, self.a(0.55))
            ty += ch

        if bh:
            ty += S(14)

            bw_ = min(tw, S(560))
            used = self.wrap(p, tx, ty, bw_, blurb, 14, W_.Medium, self.a(0.72), rows=brows)
            hot = self.hot("act", ("blurb", blurb_key))

            if len(blurb) > 60 * brows * 0.9 or blurb_key in self.blurb_open:
                more = "LESS" if blurb_key in self.blurb_open else "MORE"
                mr = QRectF(tx, ty + used, self.fm(12, W_.Bold).horizontalAdvance(more) + S(4), S(20))

                self.text(p, mr, more, 12, W_.Bold, INK if hot else self.a(0.8), elide=False)
                used += S(20)

            self.hit("act", ("blurb", blurb_key), QRectF(tx, ty, bw_, used))
            ty += used

        return max(ty + S(22), y), tx, art_r.bottom()

    def section(self, p, x, y, w, label: str, note: str = "", copy: str = "") -> tuple[float, float, float, float]:
        """Apple's labelled part of a song page: a hairline, the label in a left column, the content
        to its right; under each other on a narrow window. Returns (content x, content width,
        content y, bottom of the label column). `copy`: a click on the label copies it."""
        S = self.S

        p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
        y += S(22)

        hot = bool(copy) and self.hot("act", ("copy_names", copy))
        lw_ = self.text(p, QRectF(x, y, w * 0.28, S(28)), label, 19, W_.Black, INK if hot else self.a(0.62))

        if copy:
            if hot:
                self.icon(p, "list", QRectF(x + lw_ + S(8), y + S(6), S(16), S(16)), self.a(0.7))

            self.hit("act", ("copy_names", copy), QRectF(x, y, lw_ + S(28), S(28)))

        ly = y + S(30)

        if note:
            ly += self.wrap(p, x, ly, (w * 0.28 - S(24)) if self.bp in ("L", "M") else w, note, 13, W_.Medium,
                            self.a(0.45), rows=3) + S(6)

        if self.bp in ("L", "M"):
            cx = x + w * 0.30

            return cx, x + w - cx, y, ly

        return x, w, ly + S(8), ly

    def countdown(self, p, x, y, w, at: float) -> QRectF:
        """Days, hours, minutes and seconds left until `at`, in one dark box."""
        S = self.S
        left = max(0, int(at - time.time()))
        self.cd_sec = int(time.time())
        parts = [(left // 86400, "Days"), (left // 3600 % 24, "Hours"), (left // 60 % 60, "Minutes"),
                 (left % 60, "Seconds")]
        cw = min(S(84), (w - S(16)) / 4)
        box = QRectF(x, y, cw * 4 + S(16), S(72))

        self.rr(p, box, S(8), QColor(0, 0, 0, 105))
        for i, (n, label) in enumerate(parts):
            c = QRectF(box.left() + S(8) + i * cw, box.top(), cw, box.height())

            if i:
                p.fillRect(QRectF(c.left(), c.top() + S(17), 1, S(16)), self.a(0.25))

            self.text(p, QRectF(c.left(), c.top() + S(10), cw, S(30)), str(n), 22, W_.Black,
                      align=Qt.AlignmentFlag.AlignHCenter, elide=False)
            self.text(p, QRectF(c.left(), c.top() + S(42), cw, S(20)), label, 12.5, W_.Medium, self.a(0.62),
                      align=Qt.AlignmentFlag.AlignHCenter)

        return box

    def fetch_source(self, arg: dict, tid: str, name: str, cur: bool) -> None:
        """One source's lyrics for this song, to compare with the ones in use."""
        import threading

        key = f"src|{tid}|{name}"
        self.words[key] = None
        v = self.v
        meta = dict(v.clock.meta or {}) if cur else {
            "title": arg.get("name", ""), "artist": arg.get("sub", ""), "album": arg.get("album", ""),
            "length": (arg.get("ms") or 0) / 1000.0}
        split, threshold = v.lyric_split()

        def work():
            got = {"lines": [], "source": name, "tid": tid, "kind": ""}

            try:
                import lyric_sources as LS
                import lyric_doc as SL

                fn = dict(LS.PROVIDERS).get(name)

                if name == "file":
                    from words import file_words as FW

                    doc = FW.read(meta.get("path") or arg.get("path") or "")
                else:
                    doc = LS._asks(name, lambda: fn(tid, meta), tid) if fn and v.fetcher.asks() else None

                if isinstance(doc, dict):
                    shaped = doc if name == "file" else v.fetcher.shaped_copy(doc)   # as the lyrics view would draw it

                    got.update(lines=SL.timeline(shaped, split=split, threshold=threshold), kind=LS.quality(doc),
                               spicy=LS.spicy_made(doc), people=self.sync_people(doc))
            except Exception as e:                          # noqa: BLE001
                got["error"] = str(e)[:120]

            self.words_ready.emit(key, got)

        threading.Thread(target=work, daemon=True, name="lyrics-compare").start()

    @staticmethod
    def sync_people(body) -> tuple:
        """(makers, uploaders) of a sync, as lyrics_gui.credited gives them for the lyrics
        view's credit block: Spicy Lyrics' TTMLUploadMetadata, else Unison's submitter."""
        import lyric_sources as LS

        try:
            doc = SL.payload(body) if isinstance(body, dict) else None
            doc = doc if isinstance(doc, dict) else (body if isinstance(body, dict) else {})
            meta = doc.get("TTMLUploadMetadata")
            meta = meta if isinstance(meta, dict) else {}
            makers = LS.people_of(meta.get("Maker")) or LS.people_of(LS.maker_slot(doc))

            return makers, LS.people_of(meta.get("Uploader"))
        except Exception:                                    # noqa: BLE001
            return [], []

    @staticmethod
    def people_bits(people) -> list:
        """The song page's made-by credit as link_line bits: "Made by A · Uploaded by B", each
        name with a page linked as Spicy Lyrics' terms ask; the uploader is the maker when
        Maker is empty, as in the lyrics view."""
        makers, uploaders = people or ([], [])
        bits: list = []

        def add(lead: str, who: list) -> None:
            bits.append((" · " if bits else "") + lead)
            for i, one in enumerate(who):
                if i:
                    bits.append(", ")

                url = str(one.get("url") or "")

                bits.append({"kind": "web", "name": one["name"], "url": url}
                            if url.startswith("https://") else one["name"])

        if makers:
            add("Made by ", makers)

        if uploaders:
            add("Uploaded by " if makers else "Made by ", uploaders)

        return bits

    def song_lines(self, arg: dict, cur: bool) -> tuple[list[dict], str, str]:
        """(lines, source label, track id) for a song's page: the playing song's own,
        else its lyrics fetched as the page opened (the same walk as playing would)."""
        v = self.v

        if cur and v.lines:
            return [ln for ln in v.lines if (ln.get("text") or "").strip()], v.lyric_source_label(), v.clock.tid or ""

        key = words_key(arg)
        got = self.words.get(key)

        if key not in self.words:
            self.fetch_words(arg)
            return [], "", ""

        if got is None:
            return [], "", ""

        src = got.get("source", "")

        try:                                # as the playing song's is named: "Spicy Lyrics · Spotify"
            label = v.source_name_of(src, SL.payload(got["doc"]) or {}) if got.get("doc") else ""
        except Exception:                                    # noqa: BLE001
            label = ""

        label = label if label and label != "—" else {"spicy": "Spicy Lyrics", "apple": "Apple Music"}.get(src, src)

        return [ln for ln in got.get("lines") or [] if (ln.get("text") or "").strip()], label, got.get("tid", "")

    @staticmethod
    def is_single(arg: dict) -> bool:
        """A release that is the song on its own: "LV Sandals - Single" for "LV Sandals"."""
        album, title = arg.get("album") or "", arg.get("name") or arg.get("title") or ""

        if re.search(r"\s-\s(single|ep)$", album, re.I):
            return bool(re.search(r"\s-\ssingle$", album, re.I)) or SS.norm(album[:album.rfind(" - ")]) == SS.norm(title)

        return bool(album) and SS.norm(album) == SS.norm(title)
