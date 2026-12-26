"""The mouse and the keys."""

from __future__ import annotations

import time

from PyQt6.QtCore import Qt

from music import autoplay as AP, play_log as PLG
from sound import sound_page as SP
from .common import hit_key, LP_hex


class Input:
    """The mouse and the keys."""

    # =============================================================== input
    def at(self, pos):
        for kind, payload, r in reversed(self.hits):
            if r.contains(pos):
                return (kind, payload)

        return None

    def move(self, pos) -> None:
        h = self.at(pos)

        if self.press_at is not None and self.pressed and self.pressed[0] == "vol":
            r = next((r for k, _p, r in reversed(self.hits) if k == "vol"), None)     # dragged along the bar

            if r is not None:
                self.player.set_volume(max(0.0, min(1.0, (pos.x() - r.x()) / max(1.0, r.width()))))
                self.v.update()

        if self.press_at is not None and self.pressed and self.pressed[0].startswith("fxd_"):
            self.fx_drag(self.pressed, pos)
            return

        if self.press_at is not None and self.pressed and not (self.drag and self.drag.get("live")):
            if (pos - self.press_at).manhattanLength() > 8 and (item := self.drag_item(self.press_at)):
                self.drag_start(item)

        self.mouse_pos = pos
        under = next((k for k, r, most, _a in reversed(self.scrollers) if most > 0 and r.contains(pos)), None)

        if under != self._under:                    # a shelf's arrows show while the pointer is on it
            self._under = under

            self.v.update()

        if hit_key(h) != hit_key(self.hover):
            self.hover = h

            self.v.update()
            self.warm(h)

        if self.drag and self.drag.get("live"):
            self.v.update()

        field = self.page == "search" and self.v.bq_field.under(pos)

        self.v.set_cursor(Qt.CursorShape.IBeamCursor if field else
                          Qt.CursorShape.PointingHandCursor if h and not h[0].endswith("_bg") and h[0] != "tip"
                          else Qt.CursorShape.ArrowCursor)

    def press(self, ev) -> None:
        pos = ev.position()
        right = ev.button() == Qt.MouseButton.RightButton

        self.drag_over()

        self._shut_menu = False

        if self.ob_step is not None:
            h = self.at(pos)

            if h and h[0].startswith("ob_") and h[0] != "ob_bg":
                self.ob_do(*h)

            self.v.update()
            return

        h = self.at(pos)

        if self.ctx and (not h or not h[0].startswith("ctx")):
            self.ctx = None

            self.v.update()
            if not right:                       # closes it and clicks nothing, but can start a drag
                self.press_at, self.pressed, self._shut_menu = pos, h, True

                return

        if self.popover and (not h or not h[0].startswith("pop")) and (not h or h[0] != "follow"):
            self.popover = False

            self.v.update()
            return

        if self.page == "search" and self.v.bq_field.press(
                pos, bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            self.v.field_drag = self.v.bq_field

            return

        if right:
            if h and h[0] in ("vol", "t_fx"):          # the enhancer, by the volume (MusicBee's way)
                self.v.fx_menu()
                return

            if h and h[0] == "lyr_line":
                self.copy_menu(h[1][1], ev.globalPosition().toPoint())
                return

            if h and isinstance(h[1], dict) and h[1].get("kind") in ("track", "local", "album", "artist",
                                                                       "playlist"):
                if self.picked and not self.is_picked(h[1]):
                    self.unpick()

                self.ctx = {"x": pos.x(), "y": pos.y(), "item": self.bundle(h[1]), "sub": False}

                self.v.update()

            return

        self.press_at, self.pressed = pos, h

        if h and h[0].startswith("fxd_"):
            self.fx_drag(h, pos)

    def release(self, ev) -> None:
        if ev.button() != Qt.MouseButton.LeftButton:
            return                              # a drag goes on through another button's click

        pos = ev.position()
        h, self.pressed, self.press_at = self.pressed, None, None
        shut, self._shut_menu = self._shut_menu, False

        if self.drag and self.drag.get("live"):
            item, target = self.drag["item"], self.drop_at(pos)

            self.drag_over()
            if target:
                self.drop_on(target, item)
                self.unpick()

            self.v.update()
            return

        if shut or h is None or hit_key(self.at(pos)) != hit_key(h):
            return

        ctrl, shift = self.press_mods(ev)

        if (ctrl or shift) and h[0] == "item" and self.pick(h[1], ctrl, shift):
            self.v.update()
            return

        if h[0] in ("item", "act", "sort", "stab", "nav", "play_item") or h[0].startswith("filter:"):
            self.unpick()                       # a plain click is about one thing again

        self.click(*h, pos=pos)
        self.v.update()

    def click(self, kind: str, payload, pos=None) -> None:
        v = self.v

        if kind.startswith("ctx"):
            if kind == "ctx":
                self.ctx_do(payload)

            return

        if kind.startswith("pop"):
            self.pop_do(kind, payload)
            return

        if kind.startswith("fxd_"):         # the Sound page's sliders: set as they were dragged
            return

        if kind.startswith("fx_"):
            self.fx_click(kind, payload)
            return

        if kind == "nav":
            self.go(payload)
            if payload == "search":
                self.v.bq_field.select_all()
        elif kind == "side_pl":
            self.go("liked" if payload["uri"] == "liked" else "playlist",
                    None if payload["uri"] == "liked" else payload)
        elif kind == "settings":
            v.show_menu, v.show_help = True, False
            v.dr_tab = "settings"

            v.dr_section_to("Home")
        elif kind == "offline":
            self.flip_offline()
        elif kind == "follow":
            self.popover = not self.popover
        elif kind == "listen":
            from PyQt6.QtGui import QCursor

            v.listen_menu(QCursor.pos())
        elif kind == "lyrics":
            self.open_lyrics()
        elif kind == "lcd":
            if v.clock.tid or self.player.active:
                self.go("song", self.np_item_full())      # the song's page, not the lyrics
        elif kind == "np_artist":
            self.open_item(payload)
        elif kind == "t_play":
            v.player_do("PlayPause")
        elif kind == "t_prev":
            v.skip_at = time.monotonic()

            v.player_do("Previous")
        elif kind == "t_next":
            v.skip_at = time.monotonic()

            v.player_do("Next")
        elif kind == "t_queue":
            self.toggle_queue()
        elif kind == "t_mini":
            self.enter_mini()
        elif kind == "t_devices":
            v.connect_menu()                # Mild Connect: where it plays, and moving it
        elif kind == "t_fx":
            v.fx_menu()                     # the Stereo Enhancer's popover
        elif kind == "t_shuffle":
            self.player.set_shuffle(not self.player.shuffle)

            v.home_shuffle = self.player.shuffle
        elif kind == "t_repeat":
            self.player.repeat = v.home_repeat = {"off": "all", "all": "one", "one": "off"}[self.player.repeat]
        elif kind == "vol" and pos is not None:
            r = next(r for k, _p, r in reversed(self.hits) if k == "vol")

            self.player.set_volume((pos.x() - r.x()) / max(1.0, r.width()))
        elif kind == "seek" and pos is not None:
            f = max(0.0, min(1.0, (pos.x() - payload.x()) / max(1.0, payload.width())))
            ln = float((v.clock.meta or {}).get("length", 0) or 0)

            if ln:
                v.seek_song(f * ln)
        elif kind == "heart":
            self.like(payload)
        elif kind == "undo":
            if self.note and self.note[1]:
                self.note[1]()

            self.note = None
        elif kind == "key_ok":
            v.home_key_told = True

            v.autosave()
        elif kind == "key_keep":
            self.set_home_key(keep_home=True)

            v.home_key_told = True

            v.autosave()
            self.say("Home stays on the Home key; B is the depth blur again")
        else:
            self.click_page(kind, payload, pos)

    def pop_do(self, kind: str, payload) -> None:
        v = self.v

        if kind == "pop_any":
            v.menu_set("any_player", not v.any_player)
            v.follow_players(say=False)
        elif kind == "pop_auto":
            self.set_pin(None)
            self.say("Following whoever plays")
        elif kind == "pop_pick":
            row = next((r for r in self._pop_rows if r["who"] == payload), None)

            if self.pinned() and self.pinned() != payload:
                self.set_pin(None)

            if payload == "mild":
                if self.player.current is not None:
                    self.player.active = True
                else:
                    self.go("local")
            elif row is not None:
                if self.player.active:
                    self.player.stand_down()

                if row.get("sess") is not None:
                    row["sess"].who = row["who"]
        elif kind == "pop_pin":
            row = next((r for r in self._pop_rows if r["who"] == payload), None)

            if row is None:
                return

            if self.pinned() == payload:
                self.set_pin(None)
                self.say(f"Unpinned {row['name']}: following whoever plays")
            else:
                self.set_pin(row)
                self.say(f"Pinned to {row['name']}: other players are not followed")

    def pinned(self) -> str:
        ov = self.overlay()

        return (ov.pinned or "") if ov is not None else ""

    def set_pin(self, row) -> None:
        ov = self.overlay()

        if ov is None:
            return

        if row is None:
            ov.pin(None)
        else:
            ov.pin(row["who"], row["name"])

    def warm(self, h) -> None:
        """The pointer is on an artist: ask for their page now, behind anything a page waits
        on, so a click finds it read (it took the page's whole first second, and YouTube's
        top songs another two)."""
        if not h or h[0] not in ("item", "link") or not isinstance(h[1], dict):
            return

        it = h[1]
        uri = it.get("uri") or ""

        if it.get("_single") and uri and not self.offline and not (uri.startswith("spotify:") and not self.online):
            self.src(uri).album(uri, first=False)       # a single: its song, for open_single
            return

        if it.get("kind") != "artist" or self.offline:
            return

        if uri and not (uri.startswith("spotify:") and not self.online):
            self.src(uri).artist(uri, first=False)

        if it.get("name"):
            self.yt.artist_top(it["name"])

    def release_pin_for(self, target: str) -> None:
        """Playing something picked here is choosing a player: a pin on another one gives way."""
        pin = self.pinned()

        if pin and pin != target:
            self.set_pin(None)

    side_scroll = 0.0

    _side_max = 0.0

    _side_box = None

    def wheel(self, ev) -> None:
        if self.ob_step is not None or self.ctx:
            return

        b = self._side_box

        if b is not None and b.contains(ev.position()):
            self.side_scroll = max(0.0, min(self._side_max, self.side_scroll - ev.angleDelta().y() * 0.5))

            self.v.update()
            return

        dx, dy = ev.angleDelta().x(), ev.angleDelta().y()
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        now_ = time.monotonic()
        paging = now_ - self._page_wheel_at < 0.6

        for key, r, most, axis in reversed(self.scrollers):
            if most <= 0 or not r.contains(ev.position()):
                continue

            if axis == "y" and paging:
                # The page is being scrolled and a box (the song page's lyrics) came under the
                # pointer: the page goes on. A box takes the wheel only when it starts there.
                continue

            # A shelf takes a sideways swipe, or Shift and the wheel; the wheel alone still
            # scrolls the page. A box down takes the wheel until its end, then the page does.
            d = (dx or (dy if shift else 0)) if axis == "x" else (0 if shift else dy)

            if not d:
                continue

            was = self.scroll_off.get(key, 0.0)

            if axis == "x" and abs(d) >= 120 and d % 120 == 0:
                # a mouse wheel's notch (Shift and the wheel): slid there, not jumped; a trackpad's
                # small steps already come smooth and stay direct
                aim = self.rail_aim(key)
                to = max(0.0, min(most, aim - d * 0.7))

                if to != aim:
                    self.rail_glide_to(key, to, most, self.RAIL_NOTCH)

                    self.scroll_at[key] = now_
                    self._page_wheel_at = 0.0

                    return

                continue

            if axis == "y":
                aim = self.box_aim(key)
                to = max(0.0, min(most, aim - d * 0.5))

                if to != aim:
                    self.box_to(key, to, self.BOX_WHEEL)

                    self.scroll_at[key] = now_
                    self._page_wheel_at = 0.0

                    return

                continue

            now = max(0.0, min(most, was - d * 0.7))

            if now != was:
                self.scroll_off[key] = now
                self.scroll_at[key] = now_
                self._page_wheel_at = 0.0

                self.v.update()
                return

        if dy:
            self._page_wheel_at = now_

        self.v.browse_scroll_target -= dy * 0.7

    def key(self, ev) -> None:
        v = self.v
        k = ev.key()
        text = ev.text()
        mods = ev.modifiers()

        if self.ob_step is not None:
            if k == Qt.Key.Key_Escape:
                self.ob_do("ob_esc", None)
            elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.ob_read():
                self.ob_do("ob_next", None)

            v.update()
            return

        if k == Qt.Key.Key_Escape:
            if self.drag:
                self.let_go()
            elif self.ctx or self.popover:
                self.ctx, self.popover = None, False
            elif self.picked:
                self.unpick()
            elif self.page == "search" and v.bq_field.text:
                v.bq_field.set_text("")
                self.search_changed()
            elif not self.back():
                v.close_browse()

            v.update()
            return

        if self.page == "search":
            if self.search_key(ev):
                v.update()
                return

        if text == "/" or k == Qt.Key.Key_F3:
            self.go("search")
            v.bq_field.select_all()
            return

        if v.key_matches(ev, "paste"):        # a link pasted anywhere here: what it is, on the search page
            self.go("search")
            v.bq_field.set_text("")
            if v.bq_field.paste():
                self.search_changed()

            return

        if v.key_matches(ev, "browse") and self.page != "search":
            self.go("home")
            return

        if v.key_matches(ev, "queue") and self.page != "search":
            self.toggle_queue()
            return

        if v.key_matches(ev, "quit"):
            v.close()
            return

        if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            v.browse_scroll_target += 150 * (1 if k == Qt.Key.Key_Down else -1)
            return

        if k in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            v.browse_scroll_target += self.content.height() * 0.85 * (1 if k == Qt.Key.Key_PageDown else -1)
            return

        if text and text.isprintable() and text != " " and not (mods & Qt.KeyboardModifier.ControlModifier):
            self.go("search")
            v.bq_field.set_text(text)
            self.search_changed()
            return

        v.transport_key(k, bool(mods & Qt.KeyboardModifier.ShiftModifier))

    def tick(self) -> bool:
        """Per-frame upkeep; True while something on the page is moving."""
        now = time.monotonic()

        if self.drag:
            self.drag_scroll()

        slid, moved = self.rail_glide(), self.box_glide()

        if slid or moved:
            return True

        if self.ob_step == self.OB_INDEX and self.ob_pct < 1.0:
            got = len(self.v.index.songs or [])
            self.ob_pct = 1.0 if (got and not self.v.indexing) else min(0.95, self.ob_pct + 0.004)

            return True

        if self.page == "album" and self.cd_at and int(time.time()) != self.cd_sec:
            return True                     # the release countdown's next second: one frame

        if self.page == "sound" and now - self._meter_at >= 1.0 / SP.METER_HZ \
                and self.meter_live():
            self._meter_at = now            # the stereo image's next frame

            return True

        return bool(self.note and self.note[2] > now) or bool(self.drag)

    def observe(self) -> None:
        """Feed the play log; called from the window's poll."""
        v = self.v
        ov = self.overlay()

        if ov is not None and ov.pin_lost:
            self.say(f"{ov.pin_lost} closed: following whoever plays again")

            ov.pin_lost = ""

        if self._seek_when is not None:
            song, at, until = self._seek_when

            if time.monotonic() > until:
                self._seek_when = None
            elif v.clock.status == "Playing" and v.clock.tid and self.is_current(song):
                self._seek_when = None

                v.seek_song(at + v.track_offset())

        meta = v.clock.meta or {}
        kind = ""

        if v.body is not None:
            try:
                kind = v.lyric_quality()
            except Exception:                               # noqa: BLE001
                kind = ""

        line = None

        if v.lines:
            pos = v.position() - v.track_offset()
            line = sum(1 for ln in v.lines if (ln.get("start") or 0) <= pos) - 1

        player = "Mild Lyrics" if self.player.active else (
            (getattr(v.clock.io, "app", "") or "spotify").replace("-", " ").title())
        uri = f"spotify:track:{v.clock.tid}" if v.clock.tid and not LP_hex(v.clock.tid) else ""

        if v.body is not None and v.clock.tid and v.clock.tid not in self.kinds.map:
            self.kinds.note(v.clock.tid, v.body)

        cur = self.player.current if self.player.active else None
        auto = bool(cur and cur.get("_auto"))

        self.tracker.observe(v.clock.tid, meta, v.clock.status == "Playing", v.clock.position(),
                             player, kind, line, uri, auto)
        v.lastfm.observe(self.tracker.cur, meta, v.clock.status == "Playing",
                         v.lastfm_scrobble, v.lastfm_spotify, v.lastfm_names)

        now = self.tracker.cur or {}

        if auto and not cur.get("_heard") and now.get("s", 0) >= PLG.SKIP_BEFORE \
                and AP.norm(now.get("title", "")) == AP.title_of(cur):
            cur["_heard"] = True                # listened to, not skipped: it seeds autoplay too

    def close(self) -> None:
        self.tracker.flush()
        for src in (self.spot, self.spot_q, self.dz, self.dz_q, self.ups, self.yt, self.links):
            src.close()

        self.resolver.close()
