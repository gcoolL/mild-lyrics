"""The mouse, the wheel and the keys."""

from __future__ import annotations

import math
import os
import threading
import time
import urllib.parse

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtWidgets import QApplication, QMenu

import lyric_sources as LS
from online import listen_along as LN
from popups import debug_hud as DH
from sound import live_audio as LV
from system import keymap as KM
from words import genius_roman as GR
from renderers import TEXT
from ..defaults import ALIGNMENTS, BG_MODES, PEOPLE_KEYS, VIZ_MODES
from ..fields import Field
from ..menu_tables import DRAWER_FIELDS, MENU, SHARE_ACTIONS
from ..song_names import link_id, off_s
from ..text_shapes import fmt_time
from ..tuning import LINE_EARLY, mono
from ..window_styles import _no_dwm_border

# How far beside a thin control a press still counts as on it: (across, up and down).
BAR_SLACK = (0, 9)
VOL_SLACK = (8, 9)
GEAR_SLACK = (6, 6)


def _near(rect: QRectF | None, pos, slack: tuple) -> bool:
    """Whether the pointer is on a control, or within `slack` of it."""
    dx, dy = slack

    return bool(rect) and rect.adjusted(-dx, -dy, dx, dy).contains(pos)


def _along(rect: QRectF, pos) -> float:
    """How far along a bar the pointer is, 0 to 1."""
    return max(0.0, min(1.0, (pos.x() - rect.x()) / max(1.0, rect.width())))


class PointerAndKeys:
    """The mouse, the wheel and the keys."""

    def overlay(self) -> str | None:
        """Which panel is up, as one name: the single source of truth for paint
        and input."""
        if self.editing:
            if (self.show_menu and not self.classic()
                    and self.edit_mode in DRAWER_FIELDS):
                return "menu"

            return "editor"

        if self.show_help:
            return "help"

        if self.show_menu:
            return "menu"

        if self.show_search:
            return "search"

        if self.show_info:
            return "info"

        return None

    def wheelEvent(self, ev) -> None:
        if self.dlg is not None:
            self.dlg_scroll = max(0.0, self.dlg_scroll
                                  - ev.angleDelta().y() / 120.0 * 40)

            return

        if self.dr_open() and self.dr_wheel(ev):
            return

        if self.view == "browse" and not self.overlay():
            if self.classic():
                self.browse_wheel(ev)
            else:
                self.homep().wheel(ev)

            return

        if (self.view == "review" or self.in_review_side(ev.position())) \
                and not self.overlay():
            self.review_wheel(ev)
            self.update()
            return

        if self.view == "detail" and not self.overlay():
            rows = len(self.detail_rows)
            span = max(0.0, rows * 36 - (self.height() - 260))
            self.detail_scroll = max(
                0.0, min(span, self.detail_scroll - ev.angleDelta().y() * 0.6))

            self.update()
            return

        if self.show_search:
            step = -1 if ev.angleDelta().y() > 0 else 1
            self.hit_idx = max(0, min(max(0, len(self.hits) - 1), self.hit_idx + step))

            return

        if self.show_info or self.show_help or self.editing:
            return

        if self.show_menu:
            hit = self.menu_hit(ev.position())

            if hit:
                self.menu_idx = hit[0]

                self.menu_step(1 if ev.angleDelta().y() > 0 else -1)

            return

        if self.vol_wheel(ev) or self.sing_wheel(ev):
            return

        if (self.view == "lyrics" and self.lines
                and self.render.wheel(ev.angleDelta().y())):
            self.hold_scroll()
            self.update()
            return

        self.scroll_target -= ev.angleDelta().y() * 0.7
        self.hold_scroll()

    HAND_HOLD = 4.0

    def hold_scroll(self) -> None:
        """Scrolled by hand: hold the column 4s, or until Resume is pressed."""
        self.user_scroll_until = (math.inf if self.resume_button
                                  else mono() + self.HAND_HOLD)

    def release_scroll(self) -> None:
        """Follow the song again (the Resume button, a seek, a new song)."""
        if self.user_scroll_until:
            self.user_scroll_until = 0.0

            self.render.release()
            self.update()

    def scroll_held(self) -> bool:
        """Whether the Resume button is up."""
        return (math.isinf(self.user_scroll_until) and self.view == "lyrics"
                and bool(self.lines) and self.synced)

    VOL_NOTCH = 0.05

    VOL_GAP = 0.065

    def flush_volume(self) -> None:
        """Send what the wheel has asked for, at most every `VOL_GAP`.

        Called from the wheel, so the first notch of a turn goes out at once,
        and again from `tick`, which is what gets the LAST one out: the wheel
        has stopped by then and there is nobody else to send it.
        """
        if self.vol_want is None:
            return

        now = mono()

        if now - self._vol_sent_at < self.VOL_GAP:
            return

        want, self.vol_want = self.vol_want, None
        self._vol_sent_at = now

        self.clock.set_volume(want)

    def sing_bar(self) -> QRectF | None:
        """The Sing pill's level bar (with its slack), where it was drawn this frame."""
        return next((r for k, r in getattr(self, "entry_rects", []) if k == "sing_level"), None)

    def sing_level(self, pct: float) -> None:
        """Set the vocal level in the settings' own 5% steps; heard at once."""
        pct = max(0, min(100, int(round(pct / 5.0)) * 5))

        if pct != self.home_sing_vocal:
            self.menu_set("home_sing_vocal", pct)

        self.update()

    def sing_slide(self, pos) -> None:
        """The level bar pressed or dragged at `pos`."""
        r = self.sing_bar()

        if r is None:
            self.sing_drag = None

            return

        pad = self.homep().SING_SLACK * self.homep().u      # beside the bar, where a press still counts
        frac = (pos.x() - r.x() - pad) / max(1.0, r.width() - 2 * pad)

        self.sing_level(frac * 100)

        self.sing_drag = int(self.home_sing_vocal)

    def sing_wheel(self, ev) -> bool:
        """The wheel over the Sing pill's bar: 5% a notch."""
        r = self.sing_bar()

        if r is None or not r.contains(ev.position()) or not ev.angleDelta().y():
            return False

        self.sing_level(self.home_sing_vocal + (5 if ev.angleDelta().y() > 0 else -5))

        self.last_move = mono()

        return True

    def toggle_sing(self) -> None:
        """Sing on or off (its pill over the lyrics, or its key)."""
        on = not self.home_sing
        self.toast_until = 0.0

        self.menu_set("home_sing", on)
        if self.toast_until > mono():           # set_sing said what is missing
            return

        mine = getattr(self.clock.io, "mine", lambda: False)()

        self.toast("Sing off" if not on else f"Sing on — vocals {int(self.home_sing_vocal)}%" if mine
                   else "Sing on — for songs Mild Lyrics plays itself")

        self.last_move = mono()

    def sing_away(self) -> str:
        """The Mild Connect device playing the sound, whose player Sing here does not reach; else ""."""
        remote = getattr(type(self.clock.io), "remote_name", None)
        name = self.clock.io.remote_name() if remote is not None else ""

        return name.removeprefix("Mild Lyrics on ") if name else ""

    def vol_wheel(self, ev) -> bool:
        """The volume, if the pointer is on its bar (with slack); otherwise not
        ours. Checked last."""
        if self.vol_rect is None or self.clock.volume is None:
            return False

        if not (_near(self.vol_rect, ev.position(), VOL_SLACK)
                or self.transport_at(ev.position()) in ("volume", "mute", "pop")):
            return False

        at = self.vol_want if self.vol_want is not None else self.clock.volume
        self.vol_want = max(0.0, min(1.0, at + self.VOL_NOTCH
                                     * ev.angleDelta().y() / 120.0))

        self.toast(f"volume {self.vol_want * 100:.0f}%")

        self.last_move = mono()

        self.flush_volume()
        self.update()
        return True

    def mouseMoveEvent(self, ev) -> None:
        self.last_move = mono()
        pos = self.mouse_pos = ev.position()

        if self.field_drag is not None:
            self.field_drag.drag_to(pos)
            self.update()
            return

        if self.dlg is not None and self.dlg.get("own"):
            self.homep().move(pos)
            return

        if self.dlg is not None:
            over = any(r.contains(pos) and w[0] in ("yes", "no", "alt", "tick")
                       for r, w in self.dlg_hits)

            self.hand_if(over)
            return

        if self.nudge is not None:
            self.update()                      # its buttons light under the pointer

            hit = self.nudge_at(pos)

            if hit is not None:
                self.hand_if(hit != "box")
                return

        if self.dr_open():
            self.dr_move(pos)
            return

        if self.drag_frac is not None and self.bar_rect:
            self.drag_frac = _along(self.bar_rect, pos)

            return

        if self.vol_drag is not None and self.vol_rect:
            self._drag_volume(pos)
            return

        if self.sing_drag is not None:
            self.sing_slide(pos)
            return

        if self.view == "detail" and not self.overlay():
            kind, _ = self.hot_at(pos)
            over = kind is not None or any(r.contains(pos) and t.get("uri")
                                           for r, t in self.detail_rows)

            self.hand_if(over)
            self.update()
            return

        if self.view == "browse" and not self.overlay():
            if self.classic():
                self.browse_move(ev)
            else:
                if self.homep().drag and not ev.buttons() & Qt.MouseButton.LeftButton:
                    self.homep().let_go()        # released where this window did not hear it

                self.homep().move(ev.position())

            return

        if (self.view == "review" or self.in_review_side(pos)) \
                and not self.overlay():
            self.review_move(ev)
            self.update()
            return

        if self.editing:
            self.set_cursor(
                Qt.CursorShape.PointingHandCursor
                if ((self.paste_rect and self.paste_rect.contains(pos))
                    or (self.judge_rect and self.judge_rect.contains(pos)))
                else (Qt.CursorShape.IBeamCursor if self.edit_field.under(pos)
                      else Qt.CursorShape.ArrowCursor))
            return

        if self.show_search:
            if self.q_field.under(pos):
                self.set_cursor(Qt.CursorShape.IBeamCursor)
                return

            over = any(r.contains(pos) for _, r in self.search_rects)

            self.hand_if(over)
            return

        if self.show_menu:
            hit = self.menu_hit(pos)

            if hit:
                self.menu_idx = hit[0]

            self.hand_if(hit)
            return

        self._move_over_lyrics(pos)

    def hand_if(self, over) -> None:
        """The pointing hand over something that can be pressed, else the arrow."""
        self.set_cursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor)

    def _drag_volume(self, pos) -> None:
        self.vol_drag = _along(self.vol_rect, pos)

        self.clock.set_volume(self.vol_drag)

    def _move_over_lyrics(self, pos) -> None:
        """What the pointer is on in the lyrics view: a control, a credit, or a line."""
        ctl = self.transport_at(pos)

        if ctl != self._ctl_hot:
            self._ctl_hot = ctl                 # lit at once, not at the next paused frame

            self.update()

        over_bar = ctl is None and _near(self.bar_rect, pos, BAR_SLACK)
        over_ctl = (ctl not in (None, "box") or _near(self.vol_rect, pos, VOL_SLACK)
                    or _near(self.gear_rect, pos, GEAR_SLACK)
                    or any(r.contains(pos) for _k, r in getattr(self, "entry_rects", []))
                    or bool(self.held_rect and self.held_rect.contains(pos))
                    or bool(self.listen.role and self.listen_badge_rect
                            and self.listen_badge_rect.contains(pos)))
        over_credit = not (over_bar or over_ctl or ctl) and bool(self.credit_at(pos))
        taken = over_bar or over_ctl or over_credit or bool(ctl)
        idx = -1 if taken else self.line_at(pos.x(), pos.y())
        self.hover_idx = idx
        other = -1

        if self.joins.now is not None:
            other = self.joins.now.hover = (
                -1 if taken or idx >= 0 else self.joins.other_at(pos.x(), pos.y()))

        self.hand_if(over_bar or over_ctl or over_credit or (idx >= 0 and self.synced) or other >= 0)

    def mousePressEvent(self, ev) -> None:
        if self.frame_press(ev):
            return

        pos = ev.position()
        btn = ev.button()
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)

        if self.autoscroll_at is not None:
            self.stop_autoscroll()
            return

        if self.dlg is not None:
            if btn == Qt.MouseButton.LeftButton:
                self.dlg_press(ev)

            return

        hit = self.nudge_at(pos)

        if hit is not None:
            if btn == Qt.MouseButton.LeftButton and hit in ("yes", "no"):
                self.nudge_done(hit == "yes")

            return

        if self.dr_open():
            if btn == Qt.MouseButton.LeftButton:
                self.dr_press(ev)
            elif btn == Qt.MouseButton.RightButton:
                self._copy_link_id(self.dr_at(pos))

            return

        if btn == Qt.MouseButton.MiddleButton:
            self.middle_click(pos)
            return

        if self.view == "browse" and not self.overlay() and not self.classic():
            self.homep().press(ev)
            return

        if (self.held_rect is not None and self.view == "lyrics" and not self.overlay()
                and btn == Qt.MouseButton.LeftButton and self.held_rect.contains(pos)):
            self.ask_sources()
            return

        badge = getattr(self, "listen_badge_rect", None)

        if (badge is not None and self.view == "lyrics" and not self.overlay()
                and badge.contains(pos) and self.listen.role):
            self.listen_menu(ev.globalPosition().toPoint())
            return

        if btn == Qt.MouseButton.RightButton:
            self.right_click(pos, ev.globalPosition().toPoint())
            return

        if (btn == Qt.MouseButton.LeftButton and self.view == "lyrics" and not self.overlay()
                and self._press_lyrics_control(pos)):
            return

        if (btn == Qt.MouseButton.LeftButton and self.view == "lyrics" and not self.show_menu
                and _near(self.gear_rect, pos, GEAR_SLACK)):
            self.show_menu, self.show_help = True, False

            self.update()
            return

        if self.view == "detail" and not self.overlay():
            self._press_detail(pos)
            return

        if self.view == "browse" and not self.overlay():
            self.browse_press(ev)
            return

        if (self.view == "review" or self.in_review_side(pos)) \
                and not self.overlay():
            self.review_press(ev)
            return

        if self.show_help or self.show_info:
            self._press_help(pos)
            return

        if self.editing:
            if self.judge_rect and self.judge_rect.contains(pos):
                self.judge_into_edit()
            elif self.paste_rect and self.paste_rect.contains(pos):
                self.paste_into_edit()
            elif self.edit_field.press(pos, shift):
                self.field_drag = self.edit_field

            return

        if self.show_search:
            self._press_search(pos, shift)
            return

        if self.show_menu:
            self._press_classic_menu(pos)
            return

        self._press_column(pos)

    def _copy_link_id(self, what) -> None:
        """A right click in the drawer: on This song's links it copies the id, not the page."""
        if what and what[0] == "link":
            QApplication.clipboard().setText(link_id(str(what[2])))
            self.toast(f"copied the {what[1].lower()}'s id")

    def _press_lyrics_control(self, pos) -> bool:
        """A click on what is drawn over the lyrics; False when it is on none of it."""
        up = self.upnext_pop

        if up.showing() and up.rect is not None and up.rect.contains(pos):
            up.hide()                       # a click puts the up-next card away
            self.update()
            return True

        if self.resume_rect is not None and self.resume_rect.contains(pos):
            self.release_scroll()
            return True

        ctl = self.transport_at(pos)

        if ctl == "pop":
            if _near(self.vol_rect, pos, VOL_SLACK):
                self._drag_volume(pos)

            return True

        if ctl is not None:
            if ctl != "box":
                self.transport_press(ctl)

            return True

        kind = next((k for k, r in getattr(self, "entry_rects", []) if r.contains(pos)), None)

        if kind is None:
            return False

        if kind == "sing":
            self.toggle_sing()
        elif kind == "take":
            self.toggle_take()
        elif kind == "loop":
            self.looper.stop()
            self.toast("loop off")
        elif kind == "sing_level":
            self.sing_slide(pos)
        else:
            self.open_browse(kind)

        return True

    def _press_detail(self, pos) -> None:
        kind, payload = self.hot_at(pos)

        if kind in ("album", "artist"):
            self.open_detail(kind, payload)
            return

        for r, track in self.detail_rows:
            if r.contains(pos) and track.get("uri"):
                if not self.listen.holds("play"):
                    self.fetcher.request_play(track["uri"])

                return

    def _press_help(self, pos) -> None:
        """A tab, a copied row, or else the page closes."""
        for i, r in self.help_tab_rects:
            if r.contains(pos):
                self.help_tab = i

                self.update()
                return

        if self.show_info and self.copy_info_row(pos):
            return

        self.show_help = self.show_info = False

    def _press_search(self, pos, shift: bool) -> None:
        if self.q_field.press(pos, shift):
            self.field_drag = self.q_field

            return

        for i, r in self.search_rects:
            if r.contains(pos):
                self.hit_idx = i

                self.activate_hit()
                return

        self.show_search = False

    def _press_classic_menu(self, pos) -> None:
        hit = self.menu_hit(pos)

        if hit is None:
            self.show_menu = False

            return

        self.menu_idx, delta = hit
        _label, key, kind, _spec = MENU[self.menu_idx]

        if kind in ("secret", "text"):
            self.open_editor(self._editor_for(key, kind))
        elif kind == "preset" and not delta:
            self.preset_step(+1)
        elif delta or key in SHARE_ACTIONS:
            self.menu_step(delta or 1)

    def _press_column(self, pos) -> None:
        """A click with nothing over the lyrics: a bar, a name, a credit, else the line there."""
        if _near(self.bar_rect, pos, BAR_SLACK):
            self.drag_frac = _along(self.bar_rect, pos)

            return

        if _near(self.vol_rect, pos, VOL_SLACK):
            self._drag_volume(pos)
            return

        kind, payload = self.hot_at(pos)

        if kind == "song":
            self.open_detail("song")
            return

        if kind in ("album", "artist"):
            self.open_detail(kind, payload)
            return

        url = self.credit_at(pos)

        if url:
            self.open_url(url)
            self.toast("opened their page")
            return

        if not self.synced:
            return

        idx = self.line_at(pos.x(), pos.y())

        if idx >= 0:
            self.jump_to_line(self.lines[idx]["start"])

            self.user_scroll_until = 0.0

            return

        other = self.joins.other_at(pos.x(), pos.y())

        if other >= 0:                      # a line of the song before, or of the one coming up
            self.joins.go(other, LINE_EARLY)

            self.user_scroll_until = 0.0

    def line_text_at(self, pos) -> str:
        idx = self.line_at(pos.x(), pos.y())

        if idx < 0 or idx >= len(self.lines):
            return ""

        return (self.lines[idx].get("text") or "").strip()

    def middle_click(self, pos) -> None:
        """Middle click opens the thing under it, wherever that lives."""
        if self.overlay():
            return

        if self.view == "browse":                   # its pages (the Queue most) scroll; `hot` is the lyrics view's
            if self.middle_scroll:
                self.start_autoscroll(pos)

            return

        kind, payload = self.hot_at(pos)

        if kind == "song":
            self.open_url(self.web_url(f"spotify:track:{payload}") if payload else "")
            self.toast("opened on Spotify")
            return

        if kind in ("artist", "album") and self.web_url(payload):
            self.open_url(self.web_url(payload))
            self.toast(f"opened {kind} on Spotify")
            return

        if self.middle_scroll:
            if self.view == "lyrics" and self.lines:
                self.start_autoscroll(pos)

            return

        if self.line_text_at(pos):
            self.open_genius_page()

    def open_genius_page(self) -> None:
        """The playing song's page on Genius, looked up off the GUI thread.

        Where Genius has nothing that is clearly this song, its search for the
        title and artist is opened instead, so the click still lands somewhere.
        """
        tid = self.clock.tid or ""
        title = str(self.clock.meta.get("title") or "").strip()
        artist = str(self.clock.meta.get("artist") or "").strip()

        if not title:
            return

        known = self.genius_pages.get(tid)

        if known:
            self.open_url(known)
            self.toast("opened on Genius")
            return

        self.toast("finding it on Genius")

        token = self.genius_token

        def look() -> None:
            try:
                url = GR.song_page(token, title, artist)
            except Exception:                            # noqa: BLE001
                url = ""

            q = urllib.parse.quote(f"{title} {artist}".strip())

            self.genius_page_ready.emit(
                tid, url or f"https://genius.com/search?q={q}")

        threading.Thread(target=look, daemon=True).start()

    def on_genius_page(self, tid: str, url: str) -> None:
        if "/search?" not in url:
            self.genius_pages[tid] = url

        self.open_url(url)
        self.toast("opened on Genius" if "/search?" not in url
                   else "not found; searching Genius")

    AUTOSCROLL_DEAD = 12.0

    def start_autoscroll(self, pos) -> None:
        self.autoscroll_at = self.mouse_pos = QPointF(pos)      # the pointer is there, moved yet or not
        self.autoscroll_moved = False

        self.autoscroll_timer.start()
        self.set_cursor(Qt.CursorShape.SizeVerCursor)

    def autoscroll_tick(self) -> None:
        """Scroll by the cursor's distance from where the middle press was."""
        if self.autoscroll_at is None or self.view not in ("lyrics", "browse"):
            self.stop_autoscroll()
            return

        dy = self.mouse_pos.y() - self.autoscroll_at.y() \
            if self.mouse_pos is not None else 0.0

        if abs(dy) <= self.AUTOSCROLL_DEAD:
            self.update()
            return

        self.autoscroll_moved = True

        dy -= self.AUTOSCROLL_DEAD if dy > 0 else -self.AUTOSCROLL_DEAD

        # A wheel notch is 120; this is a fraction of one per tick, growing
        # with the distance so a long pull runs quickly.
        step = -dy * 0.35 * (1.0 + abs(dy) / 120.0)

        if self.view == "browse":
            self.browse_scroll_target -= step * 0.7     # as a wheel step there; clamped in the frame tick
            self.update()
            return

        if not self.render.wheel(step):
            self.scroll_target -= step * 0.7

        self.hold_scroll()
        self.update()

    def stop_autoscroll(self) -> None:
        self.autoscroll_timer.stop()

        self.autoscroll_at = None

        self.set_cursor(Qt.CursorShape.ArrowCursor)
        self.update()

    def listen_menu(self, gpos) -> None:
        """Listen along's own menu, from its badge: the session and what can be done to it."""
        ln = self.listen

        if not ln.role:
            return

        menu = QMenu(self)
        since = time.strftime("%H:%M", time.localtime(ln.started)) if ln.started else ""

        if ln.role == "host":
            self._listen_host_menu(menu, since, gpos)
        else:
            self._listen_guest_menu(menu, since, gpos)

        self.update()

    def _listen_host_menu(self, menu: QMenu, since: str, gpos) -> None:
        """The sharer's: invite, lock, the Discord button, drop everyone, end."""
        ln = self.listen
        head = "Sharing · connecting…"

        if ln.link is not None and ln.link.up:
            head = f"{ln.heard} listening along" if ln.heard else "Sharing · nobody listening yet"

        head += (f" · since {since}" if since else "") + (" · locked" if ln.locked else "")
        menu.addAction(head).setEnabled(False)
        menu.addSeparator()

        act_copy = menu.addAction("Copy invite link (unlock first)" if ln.locked else "Copy invite link")

        act_copy.setEnabled(not ln.locked)

        act_lock = menu.addAction("Unlock: let new people join" if ln.locked
                                  else "Lock: no one new can join")
        act_card = None

        if getattr(self, "discord", False):
            act_card = menu.addAction("Show the Listen along button on my Discord card")

            act_card.setCheckable(True)
            act_card.setChecked(bool(getattr(self, "discord_listen", False)))
            act_card.setEnabled(not ln.locked)

        menu.addSeparator()

        act_new = menu.addAction("Drop everyone, make a new invite")

        act_new.setEnabled(bool(ln.heard))

        act_end = menu.addAction("End listen along")
        chosen = menu.exec(gpos)

        if chosen is None:
            return

        if chosen is act_copy:
            ln.share(QApplication.clipboard())
        elif chosen is act_lock:
            ln.unlock() if ln.locked else ln.lock()
        elif chosen is act_card:
            self.menu_set("discord_listen", not bool(getattr(self, "discord_listen", False)))
            self.autosave()
        elif chosen is act_new:
            ln.restart(QApplication.clipboard())
        elif chosen is act_end:
            ln.stop(by_hand=True)

    def _listen_guest_menu(self, menu: QMenu, since: str, gpos) -> None:
        """A listener's: the same invite, and leaving."""
        ln = self.listen
        title = (ln.want or {}).get("title")
        waiting = ln.link is None or not ln.link.up or ln._host_gone_at
        head = "Listening along · waiting for the sharer" if waiting else (
            "Listening along" + (f" · {title}" if title else ""))

        menu.addAction(head + (f" · since {since}" if since else "")).setEnabled(False)
        menu.addSeparator()

        act_copy = menu.addAction("Copy invite link")
        act_end = menu.addAction("Stop listening along")
        chosen = menu.exec(gpos)

        if chosen is act_copy:
            QApplication.clipboard().setText(LN.invite_text(ln.secret))
            self.toast("invite copied")
        elif chosen is act_end:
            ln.stop(by_hand=True)

    def right_click(self, pos, gpos) -> None:
        idx = self.line_at(pos.x(), pos.y())

        if self.overlay() or idx < 0 or idx >= len(self.lines):
            return

        ln = self.lines[idx]
        text = (ln.get("text") or "").strip()

        if not text:
            return

        menu = QMenu(self)
        act_copy = menu.addAction("Copy line")
        act_stamp = menu.addAction("Copy with timestamp")
        act_roman = menu.addAction("Edit romanisation")
        who = self.this_sync_by()
        named = str((who or {}).get("name") or "").strip()
        act_pick = act_skip = None

        if who and (named or who.get("id")):
            shown = named or "this maker"

            menu.addSeparator()

            act_pick = menu.addAction(
                f"Stop preferring {shown}" if self.on_people("people_pick", who)
                else f"Prefer {shown}'s syncs")
            act_skip = menu.addAction(
                f"Stop refusing {shown}" if self.on_people("people_skip", who)
                else f"Refuse {shown}'s syncs")

        chosen = menu.exec(gpos)

        if chosen is None:
            return

        if chosen is act_pick:
            self.judge_sync(prefer=True)
        elif chosen is act_skip:
            self.judge_sync(prefer=False)
        elif chosen is act_copy:
            QApplication.clipboard().setText(text)
            self.toast("copied")
        elif chosen is act_stamp:
            start = ln.get("start")
            stamp = f"[{fmt_time(start)}] " if isinstance(start, (int, float)) else ""

            QApplication.clipboard().setText(f"{stamp}{text}")
            self.toast("copied with timestamp")
        elif chosen is act_roman:
            self.open_editor("romaji", idx)

    def mouseReleaseEvent(self, ev) -> None:
        self.field_drag = None

        if self._home is not None and self.view == "browse" and not self.overlay() and not self.classic():
            self._home.release(ev)

        if self.dr_slide is not None or self.dr_srcdrag is not None:
            self.dr_release()

        # Held and dragged, it stops on release; a plain click leaves it on
        # until the next press, the way Windows does both.
        if (self.autoscroll_at is not None and self.autoscroll_moved
                and ev.button() == Qt.MouseButton.MiddleButton):
            self.stop_autoscroll()

        if self.drag_frac is not None:
            dur = self.clock.meta.get("length", 0.0)

            if dur:
                self.seek_song(self.drag_frac * dur)

            self.drag_frac = None
            self.user_scroll_until = 0.0

        self.vol_drag = self.sing_drag = None

    def mouseDoubleClickEvent(self, ev) -> None:
        if self.dlg is None and self.nudge_at(ev.position()) is not None:
            return

        if self.dlg is not None and self.dlg.get("own"):
            self.dlg_press(ev)          # a quick second click is a press too
            return

        fld = self.field_at(ev.position())

        if fld is not None:
            fld.pick_word(ev.position())

            self.field_drag = fld

            self.update()
            return

        if (self.view == "browse" and not self.overlay() and not self.classic()
                and self.dlg is None and not self.dr_open()):
            self.homep().press(ev)      # a quick second click is a press too: it was dropped (queue button twice)
            return

        if (self.view == "lyrics" and not self.overlay() and self.dlg is None
                and ev.button() == Qt.MouseButton.LeftButton):
            ctl = self.transport_at(ev.position())

            if ctl is not None:
                if ctl not in ("box", "pop"):
                    self.transport_press(ctl)   # a quick second click is a press too

                return

        if (self.show_menu or self.show_search or self.show_info
                or self.show_help or self.editing
                or self.view in ("browse", "review")):
            return

        if self.on_panel(ev.position().x()):
            self.toggle_fullscreen()

    def field_key(self, fld, ev) -> tuple[bool, bool]:
        """One key into a hand-drawn box: (whether the box used it, whether the
        text changed)."""
        was = fld.text
        used = fld.key(ev)

        self.said_clipped(fld)
        return used, fld.text != was

    def said_clipped(self, fld) -> None:
        """Say so if the last thing put in a box was too long for it."""
        if not fld.clipped:
            return

        fld.clipped = False

        self.toast(f"that is longer than this box takes "
                   f"({fld.limit} characters)")

    def field_at(self, pos) -> Field | None:
        """The text box under the pointer, if one is both on show and hit.

        Which box is on show is asked the same way every other input handler
        asks it -- the editor first, then the overlay, then the view -- so a
        click cannot land in a field that is not being drawn.
        """
        if self.dlg is not None:
            fld = self.dlg_field if "input" in self.dlg else None

            return fld if fld is not None and fld.under(pos) else None

        if self.editing:
            fld = self.edit_field
        elif self.show_search:
            fld = self.q_field
        elif (self.view == "browse" and not self.overlay()
                and self.browse_tab == "search"
                and (self.classic() or self.homep().page == "search")):
            fld = self.bq_field
        else:
            return None

        return fld if fld.under(pos) else None

    def enter_fullscreen(self) -> None:
        """Fill the screen; on Windows also turn off DWM's rounding and border
        colour, set the geometry to the screen's rectangle, and leave the GPU
        canvas a row short of it (screen_row.py)."""
        self.showFullScreen()
        if os.name == "nt":
            _no_dwm_border(self)

            scr = self.screen() or QApplication.primaryScreen()

            if scr is not None and self.geometry() != scr.geometry():
                self.setGeometry(scr.geometry())

            if self.gl_canvas is not None:
                self.gl_canvas.fit()

    def leave_fullscreen(self) -> None:
        """Back to a window. Nothing to undo here: this route never re-creates
        the window -- only a change of background mode does, see
        `_remake_window` -- and its own frame was never taken off, so the
        corner and border attributes are all there is, and they are set again
        on the way back out of fullscreen because Windows re-decorates the
        frame it restores."""
        self.showNormal()
        if os.name == "nt":
            _no_dwm_border(self, rounded=True)

    def on_panel(self, x: float) -> bool:
        """Whether a click at this x landed on the album art panel."""
        panel = self.panel_width()

        return bool(panel) and self.panel_x() <= x < self.panel_x() + panel

    def toggle_fullscreen(self) -> None:
        self.leave_fullscreen() if self.isFullScreen() else self.enter_fullscreen()
        self.set_cursor(Qt.CursorShape.ArrowCursor)

        self.last_move = mono()

    def dead_key_taken(self, name: str) -> bool:
        """Whether keyPressEvent would take a dead key's press as a key, not the start of
        an accent: binding one, or a bound key in the lyrics (deadkeys.py)."""
        if self.dlg is not None:
            return False

        if self.dr_capture and self.dr_open():
            return True

        if (self.view != "lyrics" or self.editing or self.show_search or self.show_menu
                or self.review_mode_on()):
            return False

        return bool(self.key_actions.get(name))

    def keyPressEvent(self, ev) -> None:
        k = ev.key()

        if k == Qt.Key.Key_F11:
            self.toggle_fullscreen()
            return

        if self.dlg is not None:
            self.dlg_key(ev)
            return

        if self.dr_capture and self.dr_open():
            self.dr_capture_key(ev)
            return

        if self.view == "browse" and not self.overlay():
            if self.classic():
                self.browse_key(ev)
            else:
                self.homep().key(ev)

            return

        if self.view == "review" and not self.overlay():
            self.review_key(ev)
            return

        if self.view == "detail" and not self.overlay():
            if k == Qt.Key.Key_Escape:
                self.close_detail()
            elif k in (Qt.Key.Key_M, Qt.Key.Key_Question):
                self.do_action("menu" if k == Qt.Key.Key_M else "help")

            return

        if self.editing:
            self._key_in_editor(ev)
            return

        if self.show_search:
            self._key_in_search(ev)
            return

        if self.show_menu and not self.classic():
            if self.dr_tab != "song":
                self.dr_key(ev)
                return

            if self.dr_song_key(ev):
                return
        elif self.show_menu:
            self._key_in_classic_menu(ev)
            return

        if self.show_help and k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab,
                                    Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.help_tab_step(
                -1 if k in (Qt.Key.Key_Backtab, Qt.Key.Key_Left) else +1)
            return

        if (self.view == "lyrics" and self.review_mode_on()
                and not self.show_help and not self.show_info
                and not self.show_menu and self.review_live_key(ev)):
            return

        if self.game is not None and self.view == "lyrics" and not self.show_help and not self.show_info:
            if self._key_in_game(ev):
                return

        if k == Qt.Key.Key_Escape:
            if self.show_help or self.show_info:
                self.show_help = self.show_info = False
            elif self.isFullScreen():
                self.leave_fullscreen()
            else:
                self.close()

            return

        if (k == Qt.Key.Key_Y
                and ev.modifiers() & Qt.KeyboardModifier.ControlModifier):
            self.toggle_review_side()
            return

        name = KM.key_name(ev)
        act = self.key_actions.get(name) if name else None

        if act:
            self.do_action(act)

    def _key_in_editor(self, ev) -> None:
        """The box a token, a font, a list of names or a romanisation is typed in."""
        k = ev.key()
        ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)

        if k == Qt.Key.Key_Escape:
            self.editing = False
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.commit_edit()
        elif k == Qt.Key.Key_V and ctrl:
            self.paste_into_edit()
        elif k == Qt.Key.Key_K and ctrl and self.edit_mode in PEOPLE_KEYS:
            self.judge_into_edit()
        elif self.field_key(self.edit_field, ev)[1]:
            self.edit_pristine = False

    def _key_in_search(self, ev) -> None:
        k = ev.key()

        if k == Qt.Key.Key_Escape:
            self.show_search = False
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.activate_hit()
        elif k == Qt.Key.Key_Up:
            self.hit_idx = max(0, self.hit_idx - 1)
        elif k == Qt.Key.Key_Down:
            self.hit_idx = min(max(0, len(self.hits) - 1), self.hit_idx + 1)
        elif self.field_key(self.q_field, ev)[1]:
            self.hit_idx = 0

            self.refresh_hits()

    def _key_in_classic_menu(self, ev) -> None:
        k = ev.key()
        shift = ev.modifiers() & Qt.KeyboardModifier.ShiftModifier
        _label, key, kind, _spec = MENU[self.menu_idx]

        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and kind in ("secret", "text"):
            self.open_editor(self._editor_for(key, kind))
        elif k in (Qt.Key.Key_Escape, Qt.Key.Key_M, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.show_menu = False
        elif k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            (self.src_move if shift else self.menu_move)(-1 if k == Qt.Key.Key_Up else +1)
        elif k == Qt.Key.Key_Tab:
            self.menu_tab(+1)
        elif k == Qt.Key.Key_Backtab:
            self.menu_tab(-1)
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Minus):
            self.menu_step(-1)
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Space):
            self.menu_step(+1)
        elif k in (Qt.Key.Key_H, Qt.Key.Key_Question):
            self.show_menu, self.show_help = False, True
        elif k == Qt.Key.Key_Q:
            self.close()

    def _key_in_game(self, ev) -> bool:
        """Letters are the game's while it runs, and Esc ends it; False for any other key."""
        if ev.key() == Qt.Key.Key_Escape:
            self.end_game(say=True)
            return True

        mods = ev.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
                                 | Qt.KeyboardModifier.MetaModifier)

        return not mods and bool(self.game.key(ev.text(), ev.key() == Qt.Key.Key_Tab))

    def do_action(self, act: str) -> None:
        """What a key does, by the name the keymap gives it (ACTS, below the class)."""
        do = ACTS.get(act)

        if do is not None:
            do(self)

    def _toggle_drawer(self, tab: str) -> None:
        """The drawer open on one of its other tabs, or closed again."""
        on = not (self.show_menu and self.dr_tab == tab)
        self.show_menu, self.show_help = on, False
        self.dr_tab = tab if on else "settings"

    def _act_menu(self) -> None:
        self.show_menu, self.show_help = True, False
        self.dr_tab = "settings"

    def _act_help(self) -> None:
        if not self.classic():
            self._toggle_drawer("keys")
            return

        self.show_help = not self.show_help
        self.show_menu = False

    def _act_info(self) -> None:
        if not self.classic():
            self._toggle_drawer("song")

            self.show_info, self.dr_sel = False, None
            self.dr_kscroll = 0.0

            return

        self.show_info = not self.show_info
        self.show_menu = self.show_help = False

    def _act_tray(self) -> None:
        if self.tray_icon.on():
            self.tray_icon.hide_window()
        else:
            self.toast("the tray icon is off" if self.tray == "off" else "no system tray here")

    def _act_clear_offset(self) -> None:
        self.offset = 0.0

        self.toast("global offset reset")

    def _act_clear_track_offset(self) -> None:
        self.offsets.pop(self.hand_key(), None)
        self.clear_measured(self.clock.tid or "")

        rest = self.track_offset()

        self.toast(f"track offset cleared ({off_s(rest)} remaining)"
                   if abs(rest) > 1e-6 else "track offset cleared")

    def _act_skip(self, what: str) -> None:
        self.skip_at = mono()

        self.player_do(what)

    def _act_resync(self) -> None:
        self.clock.resync()
        self.toast("resynced")

    def _act_background(self) -> None:
        self.bg_mode = _next(BG_MODES, self.bg_mode)

        self.toast(f"background: {self.bg_mode}")
        self.apply_clear(say=True)

    def _act_viz_mode(self) -> None:
        self.viz_mode = _next(VIZ_MODES, self.viz_mode)
        self._scene_key = self._viz_key = None

        if not self.viz:
            self.viz = self._viz_was or self.args.viz or 1.0

        self.toast(f"visualiser: {self.viz_mode}")

    def _act_viz(self) -> None:
        if self.viz:
            self._viz_was, self.viz = self.viz, 0.0
        else:
            self.viz = self._viz_was or self.args.viz or 1.0

        self._scene_key = None
        need = self.VIZ_NEEDS.get(self.viz_mode, "pitch")

        if self.viz and not getattr(self.beat, need):
            why = LV.usable()

            self.toast("visualiser: on, listening to the song" if not why
                       else f"visualiser: on, no analysis ({why})")
        else:
            self.toast(f"visualiser: {'on' if self.viz else 'off'}")

    def _act_align(self) -> None:
        self.align = _next(ALIGNMENTS, self.align)

        self.layout_cache.clear()
        self.drop_pixmaps()
        self.toast(f"align: {self.align}")

    def _act_pop(self) -> None:
        self.pop = 0.0 if self.pop else (self.args.pop or 1.0)

        self.toast(f"word pop {'on' if self.pop else 'off'}")

    def _act_focus(self) -> None:
        if self.focus:
            self._focus_on, self.focus = self.focus, 0
        else:
            self.focus = self._focus_on

        self.toast(f"focus ±{self.focus} lines" if self.focus else "focus off")

    def _act_sung(self) -> None:
        self._sung = None if self._sung else TEXT

        self.toast(f"sung colour: {'album tint' if self._sung is None else 'white'}")

    def _act_glow(self) -> None:
        self.glow_scale = 0.0 if self.glow_scale else self.args.glow or 1.0

        self.toast(f"glow {'on' if self.glow_scale else 'off'}")

    def _act_blur(self) -> None:
        self.blur_scale = 0.0 if self.blur_scale else self.args.blur or 1.0

        self.drop_pixmaps()
        self.toast(f"depth blur {'on' if self.blur_scale else 'off'}")

    def _act_review(self) -> None:
        if self.review_side:
            self.toggle_review_side()

        self.open_review()

    def _act_reload(self) -> None:
        if self.clock.tid:
            LS.refresh(self.clock.tid)
            LS.forget_dropped(self.clock.tid)

        whose = (self.dropped_from or "the editor") if self.live_shown() else ""

        self.reset_track("Reloading…", keep=True)
        self.toast(f"reloading this song's own lyrics — {whose} draws over it again" if whose
                   else "reloading lyrics")

    def _act_debug(self) -> None:
        self.debug = DH.next_level(self.debug)

        self.toast(f"debug overlay: {self.debug}")


def _next(names: list, now: str) -> str:
    """The one after `now`, round again; after an unknown one, the second."""
    at = names.index(now) if now in names else 0

    return names[(at + 1) % len(names)]


# What a key does: the keymap's name for it, and fn(window).
ACTS = {
    "menu": PointerAndKeys._act_menu,
    "help": PointerAndKeys._act_help,
    "info": PointerAndKeys._act_info,
    "search": lambda win: win.open_browse("search"),
    "search_lines": lambda win: win.open_search(),
    "browse": lambda win: win.open_browse("home"),
    "queue": lambda win: win.open_browse("queue"),
    "fullscreen": lambda win: win.toggle_fullscreen(),
    "on_top": lambda win: win.set_on_top(not win.on_top),
    "tray": PointerAndKeys._act_tray,
    "quit": lambda win: win.close(),
    "debug": PointerAndKeys._act_debug,

    "play_pause": lambda win: win.player_do("PlayPause"),
    "next_track": lambda win: win._act_skip("Next"),
    "prev_track": lambda win: win._act_skip("Previous"),
    "seek_back": lambda win: win.seek_song(win.song_position() - 5),
    "seek_fwd": lambda win: win.seek_song(win.song_position() + 5),
    "prev_line": lambda win: win.seek_line(-1),
    "next_line": lambda win: win.seek_line(+1),
    "loop_line": lambda win: win.toast(win.looper.toggle_line()),
    "loop_mark": lambda win: win.toast(win.looper.toggle_mark()),
    "speed_down": lambda win: win.set_speed(win.play_speed - 0.05, say=True),
    "speed_up": lambda win: win.set_speed(win.play_speed + 0.05, say=True),
    "speed_reset": lambda win: win.set_speed(1.0, say=True),
    "key_down": lambda win: win.set_play_key(win.play_key - 1, say=True),
    "key_up": lambda win: win.set_play_key(win.play_key + 1, say=True),
    "sing": lambda win: win.toggle_sing(),
    "take": lambda win: win.toggle_take(),
    "game": lambda win: win.start_game(),
    "pitch": lambda win: win.toggle_pitch(),
    "fx": lambda win: win.fx_toggle(),
    "fx_panel": lambda win: win.fx_menu(),
    "recognise": lambda win: win.recognise_now(),
    "paste": lambda win: win.paste_to_play(),

    "offset_back": lambda win: win.nudge_offset(-0.05),
    "offset_back_fine": lambda win: win.nudge_offset(-0.01),
    "offset_fwd": lambda win: win.nudge_offset(+0.05),
    "offset_fwd_fine": lambda win: win.nudge_offset(+0.01),
    "clear_offset": PointerAndKeys._act_clear_offset,
    "clear_track_offset": PointerAndKeys._act_clear_track_offset,
    "resync": PointerAndKeys._act_resync,

    "bg": PointerAndKeys._act_background,
    "viz": PointerAndKeys._act_viz,
    "viz_mode": PointerAndKeys._act_viz_mode,
    "align": PointerAndKeys._act_align,
    "pop": PointerAndKeys._act_pop,
    "focus": PointerAndKeys._act_focus,
    "sung": PointerAndKeys._act_sung,
    "glow": PointerAndKeys._act_glow,
    "blur": PointerAndKeys._act_blur,
    "view": lambda win: win.flip_view(),
    "bigger": lambda win: win.bump_font(+0.1),
    "smaller": lambda win: win.bump_font(-0.1),

    "genius": lambda win: win.fetch_genius(),
    "fix_romaji": lambda win: win.open_editor(),
    "reload": PointerAndKeys._act_reload,
    "copy_line": lambda win: win.copy_lyrics(False),
    "copy_all": lambda win: win.copy_lyrics(True),
    "save_ttml": lambda win: win.save_lyrics(),
    "save_card": lambda win: win.share_card(),
    "export_video": lambda win: win.export_video(),
    "review": PointerAndKeys._act_review,
    "review_marks": lambda win: win.toggle_review_marks(),
}
