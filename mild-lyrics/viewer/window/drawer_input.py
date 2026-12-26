"""The mouse and keys in the drawer."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, Qt, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QApplication

from system import keymap as KM
from ..defaults import VIZ_MODES
from ..menu_tables import DRAWER_FIELDS, DRAWER_NAV, DRAWER_TABS


class DrawerInput:
    """The mouse and keys in the drawer."""

    def dr_at(self, pos):
        """What was drawn under the pointer, as dr_hit was told it; None outside the drawer. With
        a list open, anything but the list comes back as ("unpop", ...): it closes first."""
        for rect, what in reversed(getattr(self, "dr_hits", [])):
            if rect.contains(pos):
                if self.dr_sel is not None and what[0] not in ("opt", "popover"):
                    return ("unpop",) + what

                return what

        return None

    def dr_open(self) -> bool:
        return self.show_menu and not self.classic()

    @property
    def show_menu(self) -> bool:
        return self.__dict__.get("_show_menu", False)

    @show_menu.setter
    def show_menu(self, on) -> None:
        """Opening the settings puts the cursor in their search, emptied."""
        if on and not self.__dict__.get("_show_menu", False) and hasattr(self, "dr_query"):
            self.dr_query.set_text("")

            self.dr_searching, self.dr_sel = True, None

        self.__dict__["_show_menu"] = on

    def dr_commit_field(self) -> None:
        if self.editing and self.edit_mode in DRAWER_FIELDS:
            self.commit_edit()

    def dr_press(self, ev) -> None:
        pos = ev.position()
        what = self.dr_at(pos)

        if what and what[0] == "unpop":
            self.dr_sel = None
            what = what[1:]

            if what and what[0] == "open":
                return

        if self.editing and self.edit_mode in DRAWER_FIELDS:
            if self.edit_field.press(pos, bool(ev.modifiers()
                                               & Qt.KeyboardModifier.ShiftModifier)):
                self.field_drag = self.edit_field

                return

            self.dr_commit_field()

        if what is None:
            self.show_menu = False
            self.dr_sel = None

            return

        kind = what[0]

        if kind != "search":
            self.dr_searching = False

        if kind != "mk":
            self.market.searching = False

        if kind == "search":
            self.dr_searching = True

            self.dr_query.press(pos)
        elif kind == "mk":
            self.market.press(what, pos)
        elif kind == "close":
            self.show_menu = False
            self.dr_sel = None
        elif kind == "dtab":
            self.dr_tab = DRAWER_TABS.get(what[1], "settings")
            self.dr_sel = self.dr_capture = None
            self.dr_kscroll = 0.0
        elif kind == "tab":
            self.dr_set_tab(what[1])
        elif kind == "iface":
            if what[1] == "Classic":
                self.set_interface("classic")
        elif kind == "row":
            self.menu_idx = what[1]["i"]
        elif kind == "toggle":
            self.menu_idx = what[1]["i"]

            self.menu_step(+1)
        elif kind == "pick":
            self.dr_pick(what[1], what[2])
        elif kind == "open":
            self.menu_idx = what[1]["i"]

            self._dr_open_list(what[1])
        elif kind == "opt":
            self.dr_pick(what[1], what[2])

            self.dr_sel = None
        elif kind == "slider":
            self.menu_idx = what[1]["i"]
            self.dr_slide = (what[1], what[2])

            self.dr_slide_to(pos.x())
        elif kind == "run":
            self.menu_idx = what[1]["i"]

            self.dr_run(what[1])
        elif kind == "field":
            r = what[1]
            self.menu_idx = r["i"]

            self.open_editor(self._editor_for(r["key"], r["kind"]))
            self.edit_field.press(pos)
        elif kind == "maker":
            self.dr_add_maker(what[1])
        elif kind == "viz":
            self.menu_idx = what[1]["i"]

            self.dr_press_viz(what[2])
        elif kind == "grip":
            r = what[1]
            self.menu_idx = r["i"]
            self.dr_srcdrag = {"from": r["src"], "over": None, "below": False}
        elif kind == "chip":
            self.dr_capture = None if self.dr_capture == what[1] else what[1]
            self.dr_news = ""
        elif kind == "copy":
            QApplication.clipboard().setText(str(what[2]))
            self.toast(f"copied {what[1].lower()}")
        elif kind == "link":
            QDesktopServices.openUrl(QUrl(str(what[2])))
            self.toast(f"opening the {what[1].lower()} in your browser")
        elif kind == "keys_default":
            self.keymap = {}
            self.key_actions = KM.resolve(self.keymap)
            self.dr_notes = {}
            self.dr_capture = None
            self.dr_news = "every key back where it started"

        self.update()

    def _dr_open_list(self, r: dict) -> None:
        """Open a row's list on the option it is at."""
        opts, now = self.dr_options(r), self.dr_current(r)
        self.dr_sel = r["key"]
        self.dr_sel_at = opts.index(now) if now in opts else 0

    def dr_move(self, pos) -> None:
        if self.dr_slide is not None:
            self.dr_slide_to(pos.x())
            return

        dg = self.dr_srcdrag

        if dg is not None:
            over = None

            for r, rect in getattr(self, "dr_row_rects", []):
                if (r.get("src") is not None and ("@" in r["src"]) == ("@" in dg["from"])
                        and rect.adjusted(0, -2, 0, 2).contains(
                            QPointF(rect.center().x(), pos.y()))):
                    over = (r["src"], pos.y() > rect.center().y())

            if over is not None and (dg.get("over"), dg.get("below")) != over:
                dg["over"], dg["below"] = over

                self._dr_rev += 1           # the drop mark moved

            self.set_cursor(Qt.CursorShape.ClosedHandCursor)
            return

        self._dr_hover_row(pos)

        what = self.dr_at(pos)
        kind = what[0] if what else None

        if kind == "unpop":
            kind = what[1] if len(what) > 1 else None

        if kind == "grip":
            self.set_cursor(Qt.CursorShape.OpenHandCursor)
        elif kind == "field" or (what or ())[:2] == ("mk", "search"):
            self.set_cursor(Qt.CursorShape.IBeamCursor)
        elif kind in ("row", "drawer", "popover", None) or (what or ())[:2] == ("mk", "card"):
            self.set_cursor(Qt.CursorShape.ArrowCursor)
        else:
            self.set_cursor(Qt.CursorShape.PointingHandCursor)

    def _dr_hover_row(self, pos) -> None:
        """The row under the mouse becomes the picked one, as the arrows make
        it: one highlight for both, where it had only ever followed the keys.
        Not while a list is open or a field is being typed in, which the
        mouse passing over another row would pull out from under."""
        if self.dr_sel is not None or self.editing or self.dr_tab != "settings":
            return

        g = getattr(self, "dr_g", None)

        if not g or not g["content"].contains(pos):
            return

        for r, rect in getattr(self, "dr_row_rects", ()):
            if r.get("ctl") in ("head", "rule") or "i" not in r:
                continue

            if rect.contains(pos):
                self.menu_idx = r["i"]      # no _dr_rev: a new highlight only, see _dr_relight

                return

    def dr_release(self) -> None:
        self.dr_slide = None
        dg, self.dr_srcdrag = self.dr_srcdrag, None

        if not dg or dg.get("over") is None or dg["over"] == dg["from"]:
            return

        if "@" in dg["from"]:                                # a Syncs row
            if "@" not in dg["over"]:
                return

            order = [n for n in self.sync_entries() if n != dg["from"]]

            order.insert(order.index(dg["over"]) + (1 if dg["below"] else 0), dg["from"])

            self.sync_custom = order

            self.apply_syncs()

            self.menu_idx = self.dr_menu_index().get(f"sync_slot{order.index(dg['from'])}", self.menu_idx)

            return

        if "@" in dg["over"]:
            return

        order = [n for n in self.src_order if n != dg["from"]]
        at = order.index(dg["over"]) + (1 if dg["below"] else 0)

        order.insert(at, dg["from"])

        self.src_order = order
        self.menu_idx = self.dr_menu_index()[f"src_slot{order.index(dg['from'])}"]

        self.toast_order()

    def dr_slide_to(self, x: float) -> None:
        r, track = self.dr_slide
        lo, hi, step, _f = r["spec"]
        t = max(0.0, min(1.0, (x - track.x()) / max(1.0, track.width())))
        v = lo + round(t * (hi - lo) / step) * step
        v = min(hi, max(lo, v))
        v = int(round(v)) if isinstance(step, int) else round(v, 4)

        if self.menu_get(r["key"]) != v:
            self.menu_set(r["key"], v)

    def dr_wheel(self, ev) -> bool:
        g = getattr(self, "dr_g", None)

        if not g or not g["box"].contains(ev.position()):
            return False

        dy = ev.angleDelta().y() / 120.0 * 48 * g["u"]

        if self.dr_tab in ("keys", "song", "plugins"):
            self.dr_kscroll = max(0.0, min(self.dr_scroll_max,
                                           self.dr_kscroll - dy))
        elif self.dr_nav_rect.contains(ev.position()):
            self.dr_nscroll = max(0.0, min(self.dr_nscroll_max,
                                           self.dr_nscroll - dy))
        else:
            self.dr_sel = None
            self.dr_scroll = max(0.0, min(self.dr_scroll_max,
                                          self.dr_scroll - dy))

        self.update()
        return True

    def dr_set_tab(self, s: int, step: int = 1) -> None:
        """Open page s; one with nothing showing is stepped over."""
        self.dr_query.set_text("")

        self.dr_searching = False

        for _ in DRAWER_NAV:
            s %= len(DRAWER_NAV)

            rows = [r for r in self.dr_rows(s) if "i" in r]

            if rows:
                self.menu_idx = rows[0]["i"]

                break

            s += step

        self.dr_nfollow = True
        self.dr_scroll = 0.0
        self.dr_sel = None

    def dr_step_row(self, delta: int) -> None:
        rows = [r for r in self.dr_rows_view() if "i" in r]

        if not rows:
            return

        at = next((k for k, r in enumerate(rows) if r["i"] == self.menu_idx), -1)
        at = (at + delta) % len(rows) if at >= 0 else 0
        self.menu_idx = rows[at]["i"]
        self.dr_follow = True

    def dr_row_now(self) -> dict | None:
        return next((r for r in self.dr_rows_view()
                     if r.get("i") == self.menu_idx), None)

    def dr_key(self, ev) -> None:
        k = ev.key()

        if self.dr_capture:
            self.dr_capture_key(ev)
            return

        if self.dr_tab == "plugins":
            if self.market.key(ev):
                return

            if k == Qt.Key.Key_Escape:
                self.show_menu = False

                return

        if k == Qt.Key.Key_Escape:
            if self.dr_query.text:
                self.dr_query.set_text("")

                self.dr_scroll = 0.0

            self.dr_sel, self.dr_searching = None, False
            self.show_menu = False

            return

        if self.dr_tab == "settings" and self._dr_search_key(ev):
            return

        name = KM.key_name(ev)
        act = self.key_actions.get(name) if name else None

        if act == "menu":
            if self.dr_tab in ("keys", "song", "plugins"):
                self.dr_tab = "settings"
            else:
                self.show_menu = False

            return

        if act in ("help", "info"):
            tab = "keys" if act == "help" else "song"

            if self.dr_tab == tab:
                self.show_menu = False
            else:
                self.dr_tab, self.dr_sel = tab, None
                self.dr_kscroll = 0.0

            return

        if act == "quit":
            self.close()
            return

        if self.dr_tab == "keys":
            self._dr_keys_key(k)
            return

        r = self.dr_row_now()

        if self.dr_sel is not None and r is not None:
            self._dr_list_key(r, k)
        else:
            self._dr_row_key(r, ev)

    def _dr_search_key(self, ev) -> bool:
        """A key for the settings' search: typed in it, or starting it. False passes it on."""
        k = ev.key()
        ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)

        if (k == Qt.Key.Key_Slash and not self.dr_searching) or (k == Qt.Key.Key_F and ctrl):
            self.dr_searching = True

            return True

        typed = ev.text() and ev.text().isprintable() and not ctrl

        if self.dr_searching:
            ours = (typed or k in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete, Qt.Key.Key_Home, Qt.Key.Key_End)
                    or (ctrl and k in (Qt.Key.Key_A, Qt.Key.Key_V, Qt.Key.Key_C, Qt.Key.Key_X))
                    or (self.dr_query.text and k in (Qt.Key.Key_Left, Qt.Key.Key_Right)))

            if k == Qt.Key.Key_Space and not self.dr_query.text:
                ours = False                    # it presses the row picked
        else:
            ours = (typed and ev.text().isalnum()
                    and self.key_actions.get(KM.key_name(ev)) not in ("menu", "help", "quit"))

        if not ours:
            return False

        self.dr_searching = True

        self.field_key(self.dr_query, ev)
        self._dr_first_hit()
        return True

    def _dr_keys_key(self, k: int) -> None:
        """The Keys tab: ↑ ↓ scroll, ← → and Tab go from section to section."""
        if k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.dr_kscroll = max(0.0, self.dr_kscroll + (-60 if k == Qt.Key.Key_Up else 60))

            return

        tops = self.dr_key_secs
        here = self.dr_kscroll + 1

        if not tops or k not in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            return

        if k in (Qt.Key.Key_Left, Qt.Key.Key_Backtab):
            want = max((y for y in tops if y < here - 2), default=0.0)
        else:
            want = min((y for y in tops if y > here + 2), default=tops[-1])

        self.dr_kscroll = max(0.0, min(self.dr_scroll_max, want))

    def _dr_list_key(self, r: dict, k: int) -> None:
        """A key while a row's list is open."""
        opts = self.dr_options(r)

        if k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.dr_sel_at = (self.dr_sel_at + (-1 if k == Qt.Key.Key_Up else 1)) % len(opts)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.dr_pick(r, opts[self.dr_sel_at])

            self.dr_sel = None
        elif k == Qt.Key.Key_Tab:
            self.dr_sel = None

            self.dr_set_tab(self.dr_page() + 1)

    def _dr_row_key(self, r: dict | None, ev) -> None:
        """A key on the page itself: another row, another page, or the picked row changed."""
        k = ev.key()

        if k in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            if ev.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.src_move(-1 if k == Qt.Key.Key_Up else +1)

                self.dr_follow = True
            else:
                self.dr_step_row(-1 if k == Qt.Key.Key_Up else +1)
        elif k == Qt.Key.Key_Tab:
            self.dr_set_tab(self.dr_page() + 1)
        elif k == Qt.Key.Key_Backtab:
            self.dr_set_tab(self.dr_page() - 1, -1)
        elif r is None:
            return
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            d = -1 if k == Qt.Key.Key_Left else +1

            if r["kind"] in ("text", "secret", "action"):
                return

            if r["key"] == "viz_mode":
                opts = ["off"] + VIZ_MODES
                cur = self.viz_mode if self.viz else "off"

                self.dr_press_viz(opts[(opts.index(cur) + d) % len(opts)])
                return

            self.menu_step(d)
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            ctl = self.dr_control(r)

            if ctl in ("field", "people"):
                self.open_editor(self._editor_for(r["key"], r["kind"]))
            elif ctl == "button":
                _v, _m, _d, off = self.dr_action_look(r)

                if not off:
                    self.dr_run(r)
            elif ctl == "select":
                self._dr_open_list(r)
            elif ctl == "switch" or k == Qt.Key.Key_Space:
                self.menu_step(+1)

    def dr_song_key(self, ev) -> bool:
        """The This song tab's own keys (Esc and tab moves); False passes the
        press on."""
        if ev.key() == Qt.Key.Key_Escape:
            self.show_menu = False

            return True

        name = KM.key_name(ev)
        act = self.key_actions.get(name) if name else None

        if act == "info":
            self.show_menu = False
        elif act == "menu":
            self.dr_tab = "settings"
        elif act == "help":
            self.dr_tab, self.dr_kscroll = "keys", 0.0
        else:
            return False

        return True

    def _dr_first_hit(self) -> None:
        """After the search changes, put the selection on its first result."""
        self.dr_scroll = 0.0
        rows = [r for r in self.dr_rows_view() if "i" in r]

        if rows and all(r["i"] != self.menu_idx for r in rows):
            self.menu_idx = rows[0]["i"]

    def dr_press_viz(self, o: str) -> None:
        """The visualiser's grid: one of its modes, or off (whose strength is kept for next time)."""
        if o == "off":
            if self.viz:
                self._viz_was = self.viz

            self.menu_set("viz", 0.0)
        else:
            self.menu_set("viz_mode", o)
            if not self.viz:
                self.menu_set("viz", self._viz_was or 1.0)

        self._scene_key = self._viz_key = None

    def dr_add_maker(self, r: dict) -> None:
        """Put whoever made the sync on screen on this list.

        The same thing the credit line's right-click does, and the same call:
        a name added this way carries the maker's id, so it goes on meaning
        them after a rename. Already on it, the button says so and waits."""
        self.menu_idx = r["i"]
        who = self.this_sync_by()

        if not who or not (who.get("name") or who.get("id")):
            self.toast("this document does not say who timed it")
            return

        if self.on_people(r["key"], who):
            self.toast(f"{who.get('name') or 'they'} are already on the list")
            return

        self.judge_sync(prefer=r["key"] == "people_pick")

    def dr_run(self, r: dict) -> None:
        """An action row's button: through menu_step, as the classic ‹ › does,
        except where the new interface asks first."""
        self.menu_idx = r["i"]

        if r["key"] == "clear_cache" and r["spec"] == "*":
            size = self._cache_size("*")

            self.ask({"title": "Clear all caches?",
                      "body": [f"Lyrics, covers, fonts and analysis this app "
                               f"has kept, {size} in all. They are fetched "
                               f"again the next time a song needs them. Your "
                               f"settings and credentials are kept."],
                      "yes": f"Clear {size}", "danger": True,
                      "ok": lambda _d: self.clear_cache("*")})
            return

        if r["key"] == "forget_creds":
            self.ask({"title": "Forget your credentials?",
                      "body": ["Your Genius access token, Spotify lookup and other "
                               "saved logins are deleted from this computer."],
                      "yes": "Forget", "danger": True,
                      "ok": lambda _d: self.forget_creds()})
            return

        self.menu_step(+1)
