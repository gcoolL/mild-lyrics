"""The review of the lyrics: its rows, and the marks over the words."""

from __future__ import annotations

import math

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPen, QTransform

import lyric_doc as SL
import review as RV
from renderers import TEXT
from ..romaji_fit import _level_of, _worst_told
from ..text_shapes import wrap_parts, wrap_rows


WEIGHTS = (("error", "wrong"), ("warn", "doubtful"), ("note", "worth a look"))


def report_counts(win) -> dict:
    """What the review's heading and tabs count. A report never changes once made, so this is
    counted once for each tab and weight looked at, not on every frame."""
    rep, key = win.review, (win.review_tab, win.review_level, win.review_all)
    kept = getattr(win, "_rev_counts", None)

    if kept is None or kept[0] is not rep or kept[1] != key:
        kept = win._rev_counts = (rep, key, {
            "tabs": rep.group_counts(),
            "weights": {level: len(rep.in_group(win.review_tab, level)) for level, _name in WEIGHTS},
            "shown": len(win.review_shown()), "folded": len(win.review_folded()),
            "ignored": rep.ignored()})

    return kept[2]


def _paint_row_number(p, item: dict, box: QRectF, font: QFont, line_h: float) -> None:
    """The row's number, its time, and how many repeats are folded into it."""
    row = item["row"]
    right = int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

    p.setFont(font)
    p.setPen(QColor(234, 234, 234, 150 if row.kind == "lead" else 95))
    p.drawText(box, right, f"{row.n}" + ("" if row.kind == "lead" else " ad-lib"))
    p.setPen(QColor(234, 234, 234, 105))
    p.drawText(box.translated(0, line_h * 1.35), right, RV.stamp(row.first()))

    if item["also"]:
        p.setPen(QColor(234, 234, 234, 140))
        p.drawText(box.translated(0, line_h * 2.7), right, f"\u00d7{len(item['also']) + 1}")


def _paint_chip(win, p, chip, at: QPointF, w: float, fm: QFontMetricsF, sung: bool,
                background: bool) -> None:
    """One word of the document: what is marked in it, the word, and a line under it in the
    colour of the worst."""
    marks, worst = chip.shows(win.review_tab)

    for m in marks:
        a = fm.horizontalAdvance(chip.shown[:m.a])
        b = fm.horizontalAdvance(chip.shown[:m.b])
        ink = win.REV_INK.get(m.level, TEXT)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ink.red(), ink.green(), ink.blue(), 78))
        p.drawRoundedRect(QRectF(at.x() + a - 1.5, at.y() - fm.ascent() * 0.92,
                                 max(4.0, b - a + 3.0), fm.height() * 0.98), 3, 3)
        p.setBrush(Qt.BrushStyle.NoBrush)

    p.setPen(win.REV_SUNG if sung else QColor(234, 234, 234, 185) if background else TEXT)
    p.drawText(at, chip.shown)

    if worst:
        ink = win.REV_INK[worst]

        p.fillRect(QRectF(at.x(), at.y() + fm.descent() * 0.45, w, 1.8),
                   QColor(ink.red(), ink.green(), ink.blue(), 225))


def _faded(ink: QColor, alpha: float) -> QColor:
    return QColor(ink.red(), ink.green(), ink.blue(), max(0, min(255, round(alpha))))


class ReviewPage:
    """The review of the lyrics: its rows, and the marks over the words."""

    def open_review(self) -> None:
        """Open the review of the document on screen (see review/), meant for
        files from outside."""
        if not self.body:
            self.toast("no lyrics to review")
            return

        self.editing = self.show_info = self.show_search = self.show_menu = False
        self.show_help = False
        self.view = "review"
        self.review_scroll = self.review_scroll_target = 0.0
        self.review_sel = 0

        self.build_review()
        self.update()

    def close_review(self) -> None:
        self.view = "lyrics"

        self.set_cursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def review_key_of(self) -> tuple:
        """What the report in hand was made from, apart from the document."""
        return (self.review_rule, self.review_lang, self.clock.tid or "",
                RV.splits_version())

    def build_review(self) -> None:
        """Read the document unless the same object was already read (held,
        compared by identity)."""
        key = self.review_key_of()

        if (self.review is not None and self.review_at == key
                and self.review_body is self.body):
            return

        whose = (self.dropped_from if self.live_shown() and self.dropped_from
                 else self.source_name(SL.payload(self.body or {})))

        try:
            self.review = RV.review(
                self.body, whose=whose, rule=self.review_rule,
                lang=self.review_lang,
                length=float(self.clock.meta.get("length") or 0.0),
                title=str(self.clock.meta.get("title") or ""),
                artist=str(self.clock.meta.get("artist") or ""),
                song=self.clock.tid or "")
        except Exception as exc:                         # noqa: BLE001
            self.review = self.review_at = self.review_body = None

            self.toast(f"could not review this — {type(exc).__name__}: {exc}")
            self.close_review()
            return

        self.review_at, self.review_body = key, self.body
        self._rev_plan = self._rev_key = self._rev_spans = None

    def review_shown(self) -> list:
        """The rows the review lists: rows with findings, plus the line an
        ad-lib with findings belongs to."""
        rep = self.review

        if rep is None:
            return []

        if self.review_all:
            return rep.rows

        said = {r: bool(rep.told(r, self.review_tab, self.review_level))
                for r in rep.rows}
        keep = {r.group for r in rep.rows if said[r] and r.kind == "bg"}

        return [r for r in rep.rows
                if said[r] or (r.kind == "lead" and r.group in keep)]

    def review_folded(self) -> list:
        """The listed rows with repeats folded by what is on screen: [(row,
        [others])]; `A` unfolds."""
        rows = self.review_shown()

        if self.review_all or self.review is None:
            return [(r, []) for r in rows]

        out, at = [], {}

        for row in rows:
            key = (row.kind, row.text(),
                   tuple((lv, kind, says) for lv, kind, says, _more, _k
                         in self.review.told(row, self.review_tab,
                                             self.review_level)))

            if key in at:
                out[at[key]][1].append(row)
            else:
                at[key] = len(out)

                out.append((row, []))

        return out

    def review_fonts(self, W: int):
        f = self.ui_font(max(12, W * 0.0125), QFont.Weight.Medium)
        fs = self.ui_font(max(9, W * 0.0086))
        fn = self.ui_font(max(9, W * 0.0082), QFont.Weight.Black)

        return f, fs, fn

    def review_plan(self, W: int):
        """Every listed review row laid out down the page, rebuilt only when
        its key changes."""
        key = (self.review, int(W), self.review_all, self.review_rule,
               self.review_tab, self.review_level,
               tuple(sorted(self.review_open)))

        if self._rev_key == key and self._rev_plan is not None:
            return self._rev_plan

        f, fs, _fn = self.review_fonts(W)
        fm, fms = QFontMetricsF(f), QFontMetricsF(fs)
        gut = max(34.0, W * 0.045)
        numw = max(96.0, W * 0.10)
        textw = max(120.0, W - gut * 2 - numw)
        sep = fm.horizontalAdvance(RV.SEAM)
        space = fm.horizontalAdvance(" ")
        lineh = fm.height() * 1.28
        noteh = fms.height() * 1.30
        out, y = [], 0.0

        for row, also in self.review_folded():
            placed, x = [[]], 0.0

            for chip in row.chips:
                w = fm.horizontalAdvance(chip.shown)
                slot = w

                if x > 0 and x + slot > textw:
                    placed.append([])

                    x = 0.0

                placed[-1].append((x, w, chip, slot))
                x += slot + (sep if chip.glue else space)

            notes = []
            keepw = fms.horizontalAdvance(self.REV_KEEP) + 30

            for level, _kind, says, more, k in (
                    self.review.told(row, self.review_tab, self.review_level)
                    if row.found else []):
                said = says + (f"  (and {more} more like it in this line)"
                               if more else "")
                keep = bool(self.review.findings[k].get("fix")
                            or self.review.findings[k].get("suggest"))
                wide = textw - 22 - (keepw if keep else 0)
                r_i = 0

                for part in said.split("\n"):
                    for text in wrap_rows(fms, part, wide, 4, elide=False):
                        notes.append((level, text, k if r_i == 0 else -1,
                                      keep and r_i == 0))
                        r_i += 1

            open_ = bool(also) and (row.n, row.kind) in self.review_open
            extra = (2 + len(also)) if open_ else (1 if also else 0)
            h = (len(placed) * lineh + (len(notes) + extra) * noteh
                 + lineh * 0.42)

            out.append({"row": row, "also": also, "open": open_, "y": y,
                        "h": h, "placed": placed, "notes": notes,
                        "lineh": lineh, "noteh": noteh})
            y += h

        plan = (out, y, gut, numw, textw)
        self._rev_key, self._rev_plan = key, plan

        return plan

    def _paint_review(self, p, W: int, H: int) -> None:
        """The review, as a page of the document with what is wrong marked on it."""
        p.fillRect(QRectF(0, 0, W, H), self.page_ink())
        if self.art_bg and self.bg_mode in ("art", "kawarp") and self.view == "review":
            p.setOpacity(0.18)
            p.drawPixmap(QRectF(0, 0, W, H), self.art_bg,
                         self._art_src(self.art_bg, 0.0))
            p.setOpacity(1.0)
            p.fillRect(QRectF(0, 0, W, H), QColor(9, 9, 12, 215))

        self.build_review()

        rep = self.review

        if rep is None:
            return

        f, fs, fn = self.review_fonts(W)
        fm, fms, fmn = QFontMetricsF(f), QFontMetricsF(fs), QFontMetricsF(fn)
        sepw = fm.horizontalAdvance("·")
        plan, total, gut, numw, textw = self.review_plan(W)
        self.review_sel = max(0, min(self.review_sel, len(plan) - 1))
        top = self._rev_top = self._paint_review_head(p, W, rep, gut)

        view_h = max(40.0, H - top - 12)

        if not (self._rev_level and self.view == "lyrics"):
            self.review_scroll_target = max(0.0, min(self.review_scroll_target,
                                                     max(0.0, total - view_h)))

        pos = self.position() - self.track_offset()
        self.review_rects = []
        self.review_fold_rects = []
        self.review_also_rects = []
        self.review_keep_rects = []

        if not plan:
            p.setFont(f)
            p.setPen(QColor(234, 234, 234, 150))
            p.drawText(QRectF(gut, top + 30, W - gut * 2, fm.height() * 2.2),
                       int(Qt.AlignmentFlag.AlignLeft),
                       "nothing timed here to read"
                       if not rep.rows else
                       "nothing to report — Tab reads the document anyway")
            return

        p.save()
        p.setClipRect(QRectF(0, top, W, view_h))
        for i, item in enumerate(plan):
            y = top + item["y"] - self.review_scroll

            if y > H or y + item["h"] < top:
                continue

            row = item["row"]
            x0 = gut + numw
            here = QRectF(gut - 10, y - 4, W - gut * 2 + 20, item["h"])

            self.review_rects.append((i, here))
            if i == self.review_sel:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 20))
                p.drawRoundedRect(here, 10, 10)
                p.setBrush(Qt.BrushStyle.NoBrush)

            first, last = row.first(), row.sung_to()

            if first is not None and last is not None and first <= pos < last:
                p.fillRect(QRectF(gut - 10, y - 4, 3.0, item["h"]),
                           QColor(234, 234, 234, 190))

            _paint_row_number(p, item, QRectF(gut, y, numw - 16, fmn.height() * 1.4), fn,
                              fmn.height())
            p.setFont(f)

            ty = y + fm.ascent() + fm.height() * 1.28 * 0.12

            for line in item["placed"]:
                for x, w, chip, slot in line:
                    cx = x0 + x
                    sung = (chip.start is not None and chip.end is not None
                            and chip.start <= pos < chip.end)

                    _paint_chip(self, p, chip, QPointF(cx, ty), w, fm, sung, row.background)

                    if chip.glue:
                        tick = max(1.5, fm.height() * 0.055)

                        p.setPen(Qt.PenStyle.NoPen)
                        p.setBrush(self.REV_SEAM)
                        p.drawRoundedRect(
                            QRectF(cx + slot + (sepw - tick) / 2,
                                   ty - fm.ascent() * 0.78,
                                   tick, fm.ascent() * 0.92),
                            tick / 2, tick / 2)
                        p.setBrush(Qt.BrushStyle.NoBrush)

                ty += item["lineh"]

            ny = y + len(item["placed"]) * item["lineh"]

            p.setFont(fs)
            for level, text, found, keep in item["notes"]:
                ink = self.REV_INK.get(level, TEXT)

                p.setPen(QColor(ink.red(), ink.green(), ink.blue(), 235))
                p.drawText(QRectF(x0 + 2, ny, 8, item["noteh"]),
                           int(Qt.AlignmentFlag.AlignLeft
                               | Qt.AlignmentFlag.AlignVCenter),
                           "•" if found >= 0 and level else "")
                self._draw_seamed(p, QRectF(x0 + 20, ny, textw - 22,
                                            item["noteh"]), text, fms,
                                  QColor(234, 234, 234, 205 if level == "error"
                                         else 110 if not level else 165))
                if keep:
                    self._paint_review_keep(p, found, x0 + textw, ny,
                                            item["noteh"], fms)

                ny += item["noteh"]

            if item["also"]:
                ny = self._paint_review_fold(p, i, item, x0, ny, textw, fs, fms)

        p.restore()
        if total > view_h:
            frac = max(0.0, min(1.0, self.review_scroll
                                / max(1.0, total - view_h)))
            bar = max(40.0, view_h * view_h / total)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 45))
            p.drawRoundedRect(QRectF(W - 10, top + (view_h - bar) * frac, 4, bar),
                              2, 2)
            p.setBrush(Qt.BrushStyle.NoBrush)

    def _draw_seamed(self, p, box: QRectF, text: str, fm, ink: QColor) -> None:
        """A line of text with its seam marks (RV.SEAM) in the seam colour,
        the same one the splits are drawn in above it."""
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if RV.SEAM not in text:
            p.setPen(ink)
            p.drawText(box, flags, text)
            return

        x = box.x()

        for n, part in enumerate(text.split(RV.SEAM)):
            if n:
                p.setPen(self.REV_SEAM)
                p.drawText(QRectF(x, box.y(), box.right() - x, box.height()),
                           flags, RV.SEAM)
                x += fm.horizontalAdvance(RV.SEAM)

            if part:
                p.setPen(ink)
                p.drawText(QRectF(x, box.y(), max(0.0, box.right() - x),
                                  box.height()), flags, part)
                x += fm.horizontalAdvance(part)

    def _paint_review_head(self, p, W: int, rep, gut: float) -> float:
        """The heading, and where the list underneath it starts."""
        ft = self.ui_font(max(17, W * 0.0205), QFont.Weight.Black)
        fa = self.ui_font(max(11, W * 0.0105), QFont.Weight.Medium)
        fs = self.ui_font(max(9, W * 0.0086))
        fmt, fma, fms = QFontMetricsF(ft), QFontMetricsF(fa), QFontMetricsF(fs)
        y = 20.0
        side = self.view == "lyrics"

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 120))
        p.drawText(QRectF(gut, y, W - gut * 2, fms.height()),
                   int(Qt.AlignmentFlag.AlignLeft),
                   "Esc  close   Y  full review" if side
                   else "Esc  back to the lyrics")
        y += fms.height() + 14
        p.setFont(ft)
        p.setPen(TEXT)

        title = rep.whose or self.song_title() or "this document"

        p.drawText(QRectF(gut, y, W - gut * 2, fmt.height() * 1.15),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   fmt.elidedText(f"Review · {title}", Qt.TextElideMode.ElideRight,
                                  W - gut * 2))
        y += fmt.height() * 1.25

        y = self._paint_review_tabs(p, W, rep, gut, y)

        p.setFont(fa)

        x = gut
        counts = report_counts(self)
        self.review_level_rects = []

        for level, name in WEIGHTS:
            n = counts["weights"][level]
            ink = self.REV_INK[level]
            said = f"{n} {name}"
            wide = 14 + fma.horizontalAdvance(said) + 18
            box = QRectF(x - 6, y - 1, wide, fma.height() * 1.2 + 2)
            on = self.review_level == level

            if on or box.contains(self.mouse_pos):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 30 if on else 14))
                p.drawRoundedRect(box, box.height() / 2, box.height() / 2)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ink.red(), ink.green(), ink.blue(),
                              235 if n else 70))
            p.drawEllipse(QPointF(x + 4, y + fma.height() * 0.55), 4.0, 4.0)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(234, 234, 234,
                            235 if on else 215 if n else 95))
            p.drawText(QRectF(x + 14, y, fma.horizontalAdvance(said) + 8,
                              fma.height() * 1.2),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       said)
            self.review_level_rects.append((level, box))
            x += wide + 10

        said, gone = counts["folded"], counts["ignored"]
        quiet = len(rep.rows) - counts["shown"]
        again = counts["shown"] - said

        p.setPen(QColor(234, 234, 234, 120))

        tail = (f"{said} line{'' if said == 1 else 's'}"
                + (f", {gone} ignored (U brings the last back)" if gone else "")
                + (f", {again} repeat{'' if again == 1 else 's'} folded in"
                   if again else "")
                + (f", {quiet} clean one{'' if quiet == 1 else 's'} hidden"
                   if quiet else ""))

        p.drawText(QRectF(x, y, W - x - gut, fma.height() * 1.2),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   tail)
        y += fma.height() * 1.5
        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 95))
        for text in ([] if side else
                     wrap_parts(fms, self.REVIEW_KEYS, "   ", W - gut * 2)):
            p.drawText(QRectF(gut, y, W - gut * 2, fms.height() * 1.3),
                       int(Qt.AlignmentFlag.AlignLeft), text)
            y += fms.height() * 1.3

        y += fms.height() * 0.3

        y = self._paint_review_loose(p, W, rep, gut, y)

        p.fillRect(QRectF(gut, y, W - gut * 2, 1.0), QColor(234, 234, 234, 28))
        return y + 14

    def _paint_review_loose(self, p, W: int, rep, gut: float, y: float) -> float:
        """Findings about the document itself (no line), through the same
        filter."""
        loose = [f for f in rep.in_group(self.review_tab, self.review_level)
                 if f["row"] is None]

        if not loose:
            return y

        fs = self.ui_font(max(9, W * 0.0086))
        fms = QFontMetricsF(fs)

        p.setFont(fs)
        for f in loose[:4]:
            ink = self.REV_INK.get(f["level"], TEXT)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(ink.red(), ink.green(), ink.blue(), 235))
            p.drawEllipse(QPointF(gut + 4, y + fms.height() * 0.6), 3.5, 3.5)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QColor(234, 234, 234, 190))
            for row, text in enumerate(
                    wrap_rows(fms, f["says"], W - gut * 2 - 20, 3, elide=True)):
                p.drawText(QRectF(gut + 16, y, W - gut * 2 - 18,
                                  fms.height() * 1.3),
                           int(Qt.AlignmentFlag.AlignLeft), text)
                y += fms.height() * 1.3

        if len(loose) > 4:
            p.setPen(QColor(234, 234, 234, 110))
            p.drawText(QRectF(gut + 16, y, W - gut * 2 - 18, fms.height() * 1.3),
                       int(Qt.AlignmentFlag.AlignLeft),
                       f"and {len(loose) - 4} more about the document")
            y += fms.height() * 1.3

        return y + 10

    REVIEW_NEAR = 2

    def marking(self) -> bool:
        """Whether the words drawn should carry their review marks: any
        document, under the review page's filters."""
        return bool(self.review_marks and self.body is not None and self.lines)

    def review_spans(self):
        """Where this document's faults are: ({line key: [(start, end,
        level)]}, {line key: level}), keyed by time, built once per
        document."""
        self.build_review()

        rep = self.review
        want = (self.review_tab, self.review_level)
        got = self._rev_spans

        if got is not None and got[0] is rep and got[3] == want:
            return got[1], got[2]

        spans: dict = {}
        worst: dict = {}

        for row in (rep.rows if rep else []):
            if row.first() is None:
                continue

            key = (round(row.first(), 3), bool(row.background))
            here = spans.setdefault(key, [])

            for c in row.chips:
                if c.start is not None:
                    here.append((c.start, max(c.end or c.start, c.start),
                                 _level_of(c, self.review_tab, self.review_level)))

            here.sort()
            if not any(level for _s, _e, level in here):
                spans.pop(key, None)

            said = _worst_told(rep, row, self.review_tab, self.review_level)

            if said and (worst.get(key) is None
                         or RV.LEVELS.index(said) < RV.LEVELS.index(worst[key])):
                worst[key] = said

        self._rev_spans = (rep, spans, worst, want)

        return spans, worst

    @staticmethod
    def _mark_level(spans, t: float) -> str:
        """What is wrong with the piece sounding at `t`: one beginning at `t`
        (the last of several), else the last started."""
        got, here, found = "", "", False

        for start, end, level in spans or ():
            if start > t + 0.002:
                break

            if abs(start - t) <= 0.002:
                found = True

                if level and (not here or RV.LEVELS.index(level)
                              < RV.LEVELS.index(here)):
                    here = level
            elif t <= max(end, start) + 0.002:
                got = level
            else:
                got = ""

        return here if found else got

    def _paint_review_marks(self, p, x0: float, H: int) -> None:
        """The review over the lyrics: a bar in the margin by each line with a fault, a stroke
        where a word is split, and near the sung line a rule under each word with a fault. They
        stand on the words as the renderer drew them this frame (word_ink), and fade with them."""
        spans, worst = self.review_spans()
        number = {id(ln): i for i, ln in enumerate(self.lines)}     # for this frame, in which none is freed
        placed, seen = {}, {}

        for w in self.word_ink or ():
            i = number.get(id(w.ln))

            if i is not None and w.ln.get("start") is not None:
                placed[i, w.row, w.k] = w
                seen[i] = max(seen.get(i, 0.0), w.seen)

        keys = {i: (round(self.lines[i]["start"], 3), bool(self.lines[i]["background"]
                                                           or self.lines[i].get("lone_adlib")))
                for i in seen}

        p.save()
        p.setPen(Qt.PenStyle.NoPen)

        for i, top, h, lo, _hi in self.line_rects:
            level = worst.get(keys.get(i), "")
            y = top - self.scroll

            if level and y <= H and y + h >= 0:
                p.setBrush(_faded(self.REV_INK[level], 135 * seen[i]))
                p.drawRoundedRect(QRectF(max(x0 - 16, lo - 8), y + 3, 3.0, max(8.0, h - 8)), 1.5, 1.5)

        p.setTransform(QTransform())        # word_ink's places are the window's
        p.setOpacity(1.0)

        strokes = {}                # by alpha and width: as few pens, and GL draws, as there are looks

        for (i, r_i, k), w in placed.items():
            if w.cut and (i, r_i, k - 1) in placed:
                self._mark_split(strokes, placed[i, r_i, k - 1], w)

        for (alpha, wide), lines in strokes.items():
            p.setPen(QPen(_faded(self.REV_SEAM, alpha), wide, Qt.PenStyle.SolidLine,
                          Qt.PenCapStyle.RoundCap))
            p.drawLines(lines)

        live = self.sounding(self.position() - self.track_offset()) if self.synced else ()
        near = {i: self._mark_strength(i, live) for i in seen}

        for (i, _r_i, _k), w in placed.items():
            if not near[i] or w.start is None:
                continue

            level = self._mark_level(spans.get(keys[i]), w.start)

            if level:
                thick = max(1.6, w.fm.height() * 0.055)

                p.setPen(QPen(_faded(self.REV_INK[level], near[i] * w.seen), thick * w.size(),
                              Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
                p.drawLine(QLineF(*w.under(thick)))

        p.restore()

    def _mark_strength(self, i: int, live) -> int:
        """The alpha of the rules under line `i`'s words: less further from the lines being sung
        (`live`), none past REVIEW_NEAR unless the column is being scrolled by hand."""
        here = self.focus_idx if self.focus_idx is not None and self.focus_idx >= 0 \
            else min(live, default=-1)
        dist = min((abs(i - j) for j in (*live, here) if j >= 0), default=9)

        if self.render.few:
            dist = min(dist, self.REVIEW_NEAR)

        near = (215, 130, 80)[dist] if dist <= self.REVIEW_NEAR else 0

        return max(near, int(165 * self.browse) if self.browse >= 0.2 else 0)

    def _mark_split(self, strokes: dict, a, b) -> None:
        """Into `strokes`, the one between two pieces of one word, midway between where they were
        drawn; fainter as they part, and gone once they are not one word to look at."""
        size, tall = b.size(), b.fm.height()
        tick = max(1.3, tall * 0.045)
        ends = (a.right, b.left) if b.cut > 0 else (a.left, b.right)
        one, two = a.post(ends[0], tick / 2), b.post(ends[1], tick / 2)
        apart = math.hypot(one[0] + one[2] - two[0] - two[2], one[1] + one[3] - two[1] - two[3]) / 2
        near = min(1.0, 2.0 - apart / max(1e-6, 0.25 * tall * size))

        if near <= 0.0:
            return

        look = round(self.REV_SEAM.alpha() * near * min(a.seen, b.seen)), round(tick * size, 1)

        strokes.setdefault(look, []).append(
            QLineF((one[0] + two[0]) / 2, (one[1] + two[1]) / 2,
                   (one[2] + two[2]) / 2, (one[3] + two[3]) / 2))
