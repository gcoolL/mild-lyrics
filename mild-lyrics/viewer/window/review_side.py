"""The review beside the lyrics."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor

import renderers as RD
import review as RV
from ..tuning import mono


class ReviewSide:
    """The review beside the lyrics."""

    def toggle_review_marks(self) -> None:
        """Turn the column's review marks on or off, saying how many words will
        be marked."""
        was = self.review_mode_on()
        self.review_marks = not self.review_marks
        self._rev_spans = None

        if was != self.review_mode_on():
            self.review_mode_renderer()

        if not self.review_marks:
            self.toast("review marks off")
            return

        if not self.marking():
            self.toast("review marks on — no lyrics on screen to mark yet")
            return

        self.build_review()

        n = self.review.total() if self.review else 0

        if not n:
            self.toast("review marks on — nothing to mark on this copy")
        elif n > self.REVIEW_LOUD:
            self.toast(f"review marks on — {n} things to mark on this copy; "
                       f"Y, then a tab or 1, marks fewer")
        else:
            self.toast(f"review marks on — {n} thing{'' if n == 1 else 's'} "
                       f"to mark")

    def review_mode_on(self) -> bool:
        """Whether the lyrics are being reviewed as they play."""
        return bool(self.review_marks or self.review_side)

    def _use_renderer(self, name: str) -> None:
        self.renderer = name
        self.render = RD.RENDERERS[name](self)
        self.user_scroll_until = 0.0

        self.layout_cache.clear()
        self.drop_pixmaps()

        self.scroll = self.scroll_target = 0.0
        self.content_h = 0.0

    def review_mode_renderer(self) -> None:
        """Swap the review renderer in while reviewing, holding the saved one
        in _rev_home_renderer."""
        getattr(self, "adlibs_order_step", lambda: None)()

        want = self.review_renderer if self.review_mode_on() else "keep"

        if want in RD.RENDERERS:
            if self._rev_home_renderer is None:
                if want == self.renderer:
                    return

                self._rev_home_renderer = self.renderer

            if want != self.renderer:
                self._use_renderer(want)
        elif self._rev_home_renderer is not None:
            home, self._rev_home_renderer = self._rev_home_renderer, None

            if home != self.renderer and home in RD.RENDERERS:
                self._use_renderer(home)

    def editor_closed(self) -> None:
        """Put the renderer and review back as they were before the editor's
        first push, once the last editor has gone."""
        before, self._before_editor = self._before_editor, None

        if before is None:
            return

        marks, side, page, home, shown = before

        if self.view == "review" and not page:
            self.close_review()

        if self.review_side != side:
            self.review_side = side
            self._rev_follow = None
            self._rev_fresh = True
            self._rev_key = None

            self.layout_cache.clear()
            self.drop_pixmaps()

        self.review_marks = marks
        self._rev_spans = None
        self._rev_home_renderer = home if home != shown else None

        if shown != self.renderer and shown in RD.RENDERERS:
            self._use_renderer(shown)

        getattr(self, "adlibs_order_step", lambda: None)()
        if self.review_mode_on():
            self.build_review()

        self.update()

    def toggle_review_side(self) -> None:
        """The review beside the lyrics, rather than instead of them."""
        was = self.review_mode_on()
        self.review_side = not self.review_side
        self._rev_follow = None
        self._rev_fresh = True
        self._rev_key = None

        self.layout_cache.clear()
        self.drop_pixmaps()
        if was != self.review_mode_on():
            self.review_mode_renderer()

        if self.review_side:
            self.build_review()

        self.toast("review beside the lyrics — Esc closes it, Y the full page"
                   if self.review_side else "review sidebar closed")

    def review_side_w(self) -> float:
        """How wide the sidebar is, 0 when there is none on screen."""
        if not (self.review_side and self.view == "lyrics" and self.body):
            return 0.0

        return max(320.0, min(560.0, self.width() * 0.36))

    def review_side_x(self) -> float:
        """The sidebar sits on the side the art panel does not."""
        return 0.0 if self.art_side == "right" else \
            self.width() - self.review_side_w()

    def _rev_W(self) -> int:
        """The width the review list is laid out in: the page, or the sidebar."""
        side = self.review_side_w()

        return int(side) if side else self.width()

    def _rev_local(self, pos):
        """A window position as the sidebar's own coordinates."""
        if self.view == "lyrics" and self.review_side_w():
            return QPointF(pos.x() - self.review_side_x(), pos.y())

        return pos

    def in_review_side(self, pos) -> bool:
        side = self.review_side_w()

        return bool(side) and self.review_side_x() <= pos.x() \
            <= self.review_side_x() + side

    def _paint_review_side(self, p, W: int, H: int) -> None:
        """The review list, drawn in a strip beside the lyrics.

        Follows the song: when a new line starts, the selection moves to it
        if the list has it, and the arrows move it off again until the next.
        """
        side = self.review_side_w()

        if not side:
            return

        self.build_review()

        playing = self.review_playing_row()

        if playing is not self._rev_follow:
            self._rev_follow = playing
            plan, *_rest = self.review_plan(int(side))

            for i, item in enumerate(plan):
                if item["row"] is playing or playing in item["also"]:
                    self.review_sel = i

                    self.review_show_sel()
                    break

        self._rev_level = self.review_level_with_lyrics(int(side))
        sx = self.review_side_x()
        held = self.mouse_pos
        self.mouse_pos = QPointF(held.x() - sx, held.y())

        p.save()
        p.translate(sx, 0)
        p.setClipRect(QRectF(0, 0, side, H))
        try:
            self._paint_review(p, int(side), H)
            p.fillRect(QRectF(0 if sx else side - 1, 0, 1, H),
                       QColor(234, 234, 234, 40))
        finally:
            p.restore()

            self.mouse_pos = held

    def review_level_with_lyrics(self, W: int) -> bool:
        """Scroll the review sidebar so the sung line's row sits level with it,
        aimed at where the column is going; True while following."""
        if mono() < self._rev_hand_until or not self.synced:
            return False

        own = type(self.render).rest_top is not RD.Renderer.rest_top
        has = self.focus_idx is not None and self.focus_idx >= 0
        aim = (self.troll_aim(self.focus_idx) if self.render.scrolls and has
               else self.focus_idx if own and has else None)
        at = None

        if aim is None:
            playing = self.review_playing_row()

            if playing is None or playing.first() is None:
                return False

            at = playing.first()

        want = None

        for i, top, h, _lo, _hi in self.line_rects:
            ln = self.lines[i] if i < len(self.lines) else None

            if not ln or ln.get("start") is None:
                continue

            if (i == aim if aim is not None else
                    not ln.get("background") and abs(ln["start"] - at) < 0.002):
                at = ln["start"]
                rest = self.render.rest_top(i)
                want = (rest if rest is not None else
                        top - (self.scroll_target if self.render.scrolls
                               else self.scroll))

                break

        if want is None:
            return False

        if not self.render.scrolls and not own:
            want = self.anchor()

        plan, *_rest = self.review_plan(W)
        item = None

        for it in plan:
            if it["row"].first() is not None and it["row"].first() <= at + 0.002:
                item = it

        if item is None:
            return False

        goal = item["y"] - (want - getattr(self, "_rev_top", 0.0))
        back = at < getattr(self, "_rev_at", at) - 0.002
        self._rev_at = at

        if self._rev_fresh:
            back, self._rev_fresh = True, False

        if not back and goal < self.review_scroll_target:
            return True

        if abs(goal - self.review_scroll_target) > 0.5:
            self.review_scroll_target = goal

        return True

    LIVE_KEYS = (Qt.Key.Key_I, Qt.Key.Key_U, Qt.Key.Key_F, Qt.Key.Key_K,
                 Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_0,
                 Qt.Key.Key_Tab, Qt.Key.Key_Backtab, Qt.Key.Key_S,
                 Qt.Key.Key_L, Qt.Key.Key_C, Qt.Key.Key_V)

    SIDE_KEYS = (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_PageUp,
                 Qt.Key.Key_PageDown, Qt.Key.Key_Return, Qt.Key.Key_Enter,
                 Qt.Key.Key_A)

    def review_live_key(self, ev) -> bool:
        """The review's keys, over the lyrics while they are being reviewed.

        With the marks on they act on the line being sung; with the sidebar
        up, on the line selected in it. Anything the review has no use for
        is left to the lyrics. True if the key was taken.
        """
        k = ev.key()
        mods = ev.modifiers()

        if mods & Qt.KeyboardModifier.AltModifier:
            return False

        if k == Qt.Key.Key_Escape:
            if self.review_side:
                self.toggle_review_side()
            else:
                self.toggle_review_marks()

            self.update()
            return True

        if k not in self.LIVE_KEYS and not (self.review_side
                                            and k in self.SIDE_KEYS):
            return False

        if k == Qt.Key.Key_V and mods & Qt.KeyboardModifier.ControlModifier:
            return False

        self.build_review()
        if self.review is None:
            return False

        self.review_key(ev)
        return True

    def _paint_review_fold(self, p, i: int, item, x0: float, ny: float,
                           textw: float, fs, fms) -> float:
        """The repeats of one line: one sentence with their times, or a row
        each."""
        also, noteh = item["also"], item["noteh"]

        p.setFont(fs)

        arrow = "\u25be" if item["open"] else "\u25b8"
        head = (f"{arrow} the same line {len(also) + 1} times"
                if item["open"] else
                f"{arrow} again at "
                + ", ".join(RV.stamp(r.first()) for r in also[:4])
                + (f" and {len(also) - 4} more" if len(also) > 4 else "")
                + " \u2014 the same words, and the same thing to say")
        rect = QRectF(x0 + 14, ny, textw - 16, noteh)

        p.setPen(QColor(234, 234, 234, 150 if rect.contains(self.mouse_pos)
                        else 110))
        p.drawText(rect, int(Qt.AlignmentFlag.AlignLeft
                             | Qt.AlignmentFlag.AlignVCenter), head)
        self.review_fold_rects.append((i, rect))
        ny += noteh
        if not item["open"]:
            return ny

        for other in [item["row"]] + list(also):
            r = QRectF(x0 + 34, ny, textw - 36, noteh)
            on = r.contains(self.mouse_pos)

            p.setPen(QColor(234, 234, 234, 190 if on else 130))
            p.drawText(r, int(Qt.AlignmentFlag.AlignLeft
                              | Qt.AlignmentFlag.AlignVCenter),
                       f"line {other.n}   {RV.stamp(other.first())}"
                       + ("   \u2014 play from here" if on else ""))
            self.review_also_rects.append((other, r))
            ny += noteh

        return ny

    def _paint_review_keep(self, p, k: int, right: float, y: float,
                           h: float, fm) -> None:
        """The button that answers one seam finding, at the end of its
        sentence."""
        wide = fm.horizontalAdvance(self.REV_KEEP) + 22
        box = QRectF(right - wide, y + 1, wide, max(12.0, h - 2))
        hot = box.contains(self.mouse_pos)
        r, g, b = (self.REV_SEAM.red(), self.REV_SEAM.green(),
                   self.REV_SEAM.blue())

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(r, g, b, 46 if hot else 22))
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QColor(r, g, b, 255 if hot else 200))
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), self.REV_KEEP)
        self.review_keep_rects.append((k, box))
