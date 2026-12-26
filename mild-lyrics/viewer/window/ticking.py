"""What moves each frame."""

from __future__ import annotations

import math

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

import lyric_doc as SL
import plugins as PL
from plugins import plugin_overlay as PO
from ..tuning import IDLE_PAINT_HZ, mono, PAGE_UNDER_HZ


class Ticking:
    """What moves each frame."""

    def tick(self) -> None:
        # Measured frame time, not eff_hz, clamped after idle; on the frame's
        # own time (see _vsync_frame), hence the floor.
        now = self.frame_now()
        self.frame_dt = (max(0.0, min(self.MAX_FRAME_DT, now - self._tick_at))
                         if self._tick_at else 1.0 / 60.0)
        self._tick_at = now

        if not self.showing():
            self.step_drift()
            if not self._quit_if_asked():
                self._autosave_if_due()

            return

        self.step_drift()
        self.joins.step()
        with self.joins.column():
            moving = self.tick_column()

        if self.beat_scale:
            sec = self.beat.section(self.position())

            if sec != self._section:
                self._section = sec
                self._scene_key = self._glow_key = None
                moving = True

        if self._quit_if_asked():
            return

        self._autosave_if_due()

        if self.isFullScreen() and mono() - self.last_move > 2.5:
            self.set_cursor(Qt.CursorShape.BlankCursor)

        page_moves = False

        if self.view == "browse":
            self.browse_scroll_target = max(
                0.0, min(self.browse_scroll_target,
                         max(0.0, getattr(self, "content_h_browse", 0.0))))

            if abs(self.browse_scroll_target - self.browse_scroll) > 0.4:
                self.browse_scroll += (self.browse_scroll_target
                                       - self.browse_scroll) * self.per_frame(0.18)

                moving = page_moves = True
            else:
                self.browse_scroll = self.browse_scroll_target

            if self.classic() and (self.browse_hover is not None
                                   or mono() - self.last_move < 1.0
                                   or self.bq_busy or self.backfill_total):
                moving = True

            if self._home is not None and self._home.tick():
                moving = page_moves = True

        if self.view == "review" or self.review_side_w():
            if abs(self.review_scroll_target - self.review_scroll) > 0.4:
                self.review_scroll += (self.review_scroll_target
                                       - self.review_scroll) * self.per_frame(0.25)

                moving = True
            else:
                self.review_scroll = self.review_scroll_target

        if self.step_viz_mix() or self.scene_prev() is not None or self.cover_turns():
            moving = True

        self.flush_volume()

        idle_view = self.view == "detail" or (self.view == "browse"
                                              and not self.scene_moves())
        busy = (moving or (self.clock.status == "Playing" and not idle_view)
                or self._marq_live
                or self.editor_playing()
                or self.vol_want is not None
                or bool(self.motion_art and self.motion_frames
                        and self.kept("motion_art"))
                or self.halo_live()
                or self.toast_until > mono()
                or self.focus_guide_until > mono()
                or self.upnext_pop.showing()
                or (self.clouds > 0 and self.view == "lyrics" and bool(self.lines))
                or (self.view == "lyrics" and self.render.animating())
                or PO.take_fresh()
                # A plugin's picture moves with the song in every view.
                or (self.clock.status == "Playing" and bool(PL.overlays())))
        now = mono()
        wanted, self._paint_wanted = self._paint_wanted, False

        due = (wanted or page_moves
               or now - self._idle_paint_at >= 1.0 / (PAGE_UNDER_HZ if busy else IDLE_PAINT_HZ))

        if due:
            self._idle_paint_at = now
            self._page_due = True           # until a paint draws it: _paint_drawer_over

        if busy or self.show_menu:          # settings: full rate to navigate
            self._busy_at = now
            self._idle_frames = 0

            self._paint_now()
        else:
            self._idle_frames += 1
            if due:
                self._paint_now()

    def _quit_if_asked(self) -> bool:
        """Close the app where something outside the window asked for it; True where it did."""
        if not self.quit_requested:
            return False

        self.quit_requested = False

        self.close()
        QApplication.instance().quit()

        return True

    def _autosave_if_due(self) -> None:
        if mono() > self._save_at:
            self._save_at = mono() + 2.0

            self.autosave(later=True)

    def tick_column(self) -> bool:
        """tick's part for the lines: how lit each is, and where the column scrolls. True while
        any of it moves."""
        pos = self.position() - self.track_offset()
        was, self._tick_pos = getattr(self, "_tick_pos", pos), pos

        if math.isinf(self.user_scroll_until) and abs(pos - was) > 1.5:
            self.release_scroll()           # a seek ends the hold

        live = set(self.sounding(pos)) if self.synced else set()
        moving = False

        lit, count = self.activation, len(self.lines)

        # Only the lines sung or still going out: an unlit one has no entry (text art has thousands).
        for i in live.union(lit):
            if i >= count:
                continue

            cur = lit.get(i, 0.0)
            goal = 1.0 if i in live else 0.0

            if abs(cur - goal) > 0.004:
                lit[i] = cur + (goal - cur) * self.per_frame(0.2)
                moving = True
            elif goal:
                lit[i] = goal
            else:
                lit.pop(i, None)

        hunting = self.searching_now()
        goal = 1.0 if hunting or mono() < self.user_scroll_until else 0.0

        if abs(self.browse - goal) > 0.004:
            self.browse += (goal - self.browse) * self.per_frame(0.18)

            moving = True
        else:
            self.browse = goal

        if live and self.render.scrolls:
            self.focus_idx = SL.focus_index(self.lines, pos, self.scroll_lead,
                                            self.scroll_at_start())
        elif not live:
            self.focus_idx = -1

        if hunting:
            # A renderer that moves its own column hunts with it
            # (Renderer.hunt_shift); the view's scroll is the stack's.
            if self.render.scrolls:
                self.troll_search()

            moving = True
        elif (self.render.scrolls and mono() > self.user_scroll_until
                and (live or getattr(self, "resnap", False))):
            at = self.focus_idx if live else (
                SL.focus_index(self.lines, pos, self.scroll_lead,
                               self.scroll_at_start())
                if self.synced and self.lines else None)
            want = self.troll_aim(at) if at is not None and at >= 0 else None

            for i, top, h, _lo, _hi in self.line_rects:
                if i == want:
                    self.scroll_target = top - self.anchor() + h / 2

                    break
        elif (self.render.scrolls and not self.synced and self.lines
                and mono() > self.user_scroll_until):
            # Unsynced: no line to follow, so the page moves down with the song,
            # the last lines reaching the lower part of the window as it ends.
            done = self.static_progress()

            if done is not None:
                self.scroll_target = done * max(0.0, self.content_h - self.height() * 0.75)

        self.scroll_target = max(
            -self.height() * (0.25 if self.synced else 0.02),
            min(self.scroll_target, max(0.0, self.content_h - self.height() * 0.30)),
        )
        gap = self.scroll_target - self.scroll

        if abs(gap) > 0.4:
            moving = True

        resnap, self.resnap = getattr(self, "resnap", False), False

        if ((abs(gap) > self.height() or resnap) and self.synced
                and not hunting and mono() > self.user_scroll_until):
            self.scroll = self.scroll_target
        else:
            self.scroll += gap * self.per_frame(0.55 if hunting else 0.12)

        return moving

    def drop_pixmaps(self) -> None:
        """Let go of every drawn line and glow, for memory only (keys never go
        stale); on a track change."""
        self.pix_cache.clear()
        self.glow_cache.clear()

        self._pix_bytes = self._glow_bytes = 0
