"""The settings drawer: its rows, values and layout."""

from __future__ import annotations

import math

from PyQt6.QtCore import QRectF, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetricsF

import plugins as PL
from online import discord_presence as DP, lastfm as FM, listen_along as LN
from system import interface as IFACE, power as PW
from ..defaults import (
    BATTERY_KEYS, BLEND_LABEL, DISCORD_NOTE_ROWS, INTERFACES, PEOPLE_KEYS, SRC_LABEL,
)
from ..menu_tables import (
    DRAWER_FIELDS, DRAWER_LABEL, DRAWER_NAV, DRAWER_PAGE_OF, DRAWER_TILE_NOTE, DRAWER_TILES,
    DRAWER_WHEN, DRAWER_WHY, MENU, SEARCH_ALSO,
)
from ..text_shapes import wrap_rows


# The word on an action's button ("Run" for one not here), and the red ones: they delete or replace.
ACTION_VERB = {
    "preset_save": "Save as…", "preset_remove": "Remove",
    "share_copy": "Copy…", "share_paste": "Paste…",
    "pick_fetched_dir": "Choose…", "pick_download_dir": "Choose…",
    "start_backfill": "Start", "features_check": "Check", "privacy_open": "Read", "update_now": "Check now",
    "clear_cache": "Clear", "forget_creds": "Forget",
    "home_key": "Keys…", "home_pick_folder": "Add folder…", "home_drop_folder": "Remove…",
    "home_remote": "Show code…", "home_connect": "Devices…", "fx_open": "Open…",
    "home_overlay_link": "Copy", "home_cast": "Choose…", "home_tidy": "Look…",
    "home_take_mix": "Mix again", "home_import": "Choose a file…", "home_backup": "Save…",
    "home_restore": "Choose a backup…", "home_forget": "Forget…", "home_setup": "Open",
    "home_clear_hidden": "Start over",
}
ACTION_RED = {"clear_cache", "forget_creds", "home_restore", "home_drop_folder", "home_forget"}

# What an action says of itself (menu_value) when there is nothing for it to do.
ACTION_DONE = {
    "start_backfill": "done", "clear_cache": "—", "forget_creds": "none", "home_drop_folder": "none",
    "home_forget": "nothing logged", "home_clear_hidden": "nothing dismissed",
}


class DrawerRows:
    """The settings drawer: its rows, values and layout."""

    # ------------------------------------------------------------ interface
    def classic(self) -> bool:
        """Whether this window is drawn the way it was before the redesign.

        One switch for the player and the TTML Editor together, kept in a
        file of its own beside both programs' settings; see interface.py."""
        return self.interface == "classic"

    def set_interface(self, value: str) -> None:
        if value not in INTERFACES or value == self.interface:
            return

        self.interface = value

        IFACE.put(value)
        self._iface_watch.seen(value)
        self._iface_moved()
        self.toast("classic interface — Settings ▸ Text ▸ Interface switches "
                   "back" if value == "classic" else "new interface")

    def on_interface(self, value: str) -> None:
        """The TTML Editor flipped the shared switch."""
        if value not in INTERFACES or value == self.interface:
            return

        self.interface = value

        self._iface_moved()
        self.toast(f"{value} interface — switched in the TTML Editor")

    def _iface_moved(self) -> None:
        self.dr_sel = None
        self.dr_capture = None

        if (self.dlg or {}).get("own"):
            self.homep().ob_shut()
            QTimer.singleShot(0, self.ask_sources)      # the other interface has its own way to ask

        self.dlg = None

        if self.show_help or (self.show_menu and self.dr_tab in ("keys", "song")):
            self.show_help = self.show_menu = False

        self.dr_tab = "settings"

        if self.editing and self.edit_mode in DRAWER_FIELDS:
            self.editing = False

        self.update()

    # ------------------------------------------------------------ the drawer
    # The settings in the new interface: a right-hand panel built from the
    # menu's own rows (MENU, menu_get, menu_set), with headings.
    def dr_u(self, W: int, H: int) -> float:
        """How big the drawer is drawn: 1 on a 1920x1080 window."""
        return max(0.74, min(1.3, min(W / 1920.0, H / 1080.0)))

    def dr_font(self, px: float, weight: int = 600) -> QFont:
        weight = min(900, weight + 100)
        w = {500: QFont.Weight.Medium, 600: QFont.Weight.DemiBold,
             700: QFont.Weight.Bold, 800: QFont.Weight.ExtraBold,
             900: QFont.Weight.Black}.get(weight, QFont.Weight.DemiBold)
        f = QFont(self.ui_family)

        f.setPixelSize(max(9, int(round(px))))

        pinned = self.ui_weight is not None and w >= QFont.Weight.Black

        return self._weigh(f, self._weight(w) if pinned else w)

    @staticmethod
    def W(a: float) -> QColor:
        return QColor(234, 234, 234, max(0, min(255, int(round(a * 255)))))

    def dr_menu_index(self) -> dict:
        """{key: flat MENU index}, and the Sources and Blends slots in order."""
        got = getattr(self, "_dr_index", None)

        if got is None:
            got = {}

            for i, (_label, key, _kind, spec) in enumerate(MENU):
                if key == "clear_cache":
                    got[f"clear_cache:{spec}"] = i
                else:
                    got.setdefault(key, i)

            self._dr_index = got

        return got

    def dr_page(self) -> int:
        """Which page of the drawer the selected row is on."""
        return DRAWER_PAGE_OF.get(self.menu_idx, 0)

    def _dr_memo(self) -> dict:
        """Rows worked out since the last input (_dr_rev); read-only to callers.
        A key press asked for every page's rows three times over."""
        rev = (self._dr_rev, tuple(self.src_order), self.source_list,
               tuple(getattr(self, "sync_custom", None) or ()),
               len(getattr(self, "sync_off", ())))     # reorders land on a release
        m = self.__dict__.get("_dr_memo_d")

        if m is None or m.get("rev") != rev:
            m = self._dr_memo_d = {"rev": rev}

        return m

    def dr_rows(self, tab: int, found: bool = False) -> list[dict]:
        """The rows the drawer shows for one page, headings included;
        found (a search) keeps DRAWER_WHY rows, marked hidden."""
        m = self._dr_memo()
        got = m.get((tab, found))

        if got is None:
            got = m[(tab, found)] = self._dr_rows(tab, found)

        return got

    def dr_page_has(self, tab: int) -> bool:
        """Whether page tab shows any row; read off a search's rows when it has them."""
        hit = self._dr_memo().get((tab, True))

        if hit is not None:
            return any("i" in r and "hidden" not in r for r in hit)

        return any("i" in r for r in self.dr_rows(tab))

    def _dr_rows(self, tab: int, found: bool) -> list[dict]:
        _group, name, items = DRAWER_NAV[tab]
        out = [{"head": it[1]} if isinstance(it, tuple) else self._dr_row(it)
               for it in items]
        shown = []

        for r in out:
            test = DRAWER_WHEN.get(r.get("key"))

            if test is not None and not test(self):
                why = DRAWER_WHY.get(r.get("key")) if found else None

                if why is None or (r["key"] in BATTERY_KEYS and not PW.has_battery()):
                    continue

                r = {**r, "hidden": why}

            shown.append(r)

        if name == "Sources" and self.source_list == "extended":
            plain = [r for r in shown if self.src_slot(r.get("key", "")) is not None]
            shown = [r for r in shown if r not in plain and r.get("head") != "Sources, in order"]

            if plain:                       # under the Syncs, which stand in for them
                at = max((k for k, r in enumerate(shown) if self.sync_slot(r.get("key", "")) is not None),
                         default=len(shown) - 1) + 1
                shown[at:at] = plain

        if name == "Sources":               # after the rows hidden by DRAWER_WHEN are gone
            last = max((k for k, r in enumerate(shown) if r.get("src") is not None),
                       default=-1)

            if last >= 0:
                shown.insert(last + 1, {"rule": True})

        while shown and "head" in shown[-1]:
            shown.pop()

        return [r for k, r in enumerate(shown)
                if not ("head" in r and k + 1 < len(shown)
                        and "head" in shown[k + 1])]

    # Half-typed British endings and the American text they stand for, the
    # longest first. Whole words are already folded by dr_fold.
    DR_PART_TAILS = (("colou", "colo"), ("centr", "cent"), ("gre", "gra"),
                     ("isatio", "izatio"), ("isati", "izati"), ("isat", "izat"),
                     ("isa", "iza"), ("is", "iz"))

    @staticmethod
    def dr_fold(text: str) -> str:
        """Text as a search compares it: British and American spellings of
        the same word are the same word, so "color" finds "colour"."""
        t = str(text or "").casefold().replace("_", " ")

        for a, b in (("colour", "color"), ("centre", "center"),
                     ("isation", "ization"), ("ise", "ize"), ("grey", "gray")):
            t = t.replace(a, b)

        return t

    def dr_rows_view(self) -> list[dict]:
        """What the drawer lists: the open section, or what the search found
        in every section, under the name of the section each came from."""
        q = self.dr_fold(self.dr_query.text.strip())

        if not q:
            return self.dr_rows(self.dr_page())

        m = self._dr_memo()
        got = m.get(("find", q))

        if got is not None:
            return got

        out, words = [], q.split()
        # The last word may be a British spelling still being typed:
        # "colou" or "romanis" is in no row, which all say "color" and
        # "romaniz" by now. Try it as typed and with its half-typed
        # British tail swapped for the American one.
        last = {words[-1]}

        for a, b in self.DR_PART_TAILS:
            if words[-1].endswith(a):
                last.add(words[-1][:-len(a)] + b)
                break

        words = words[:-1]

        for s_, (_group, name, _items) in enumerate(DRAWER_NAV):
            hits = []

            for r in self.dr_rows(s_, found=True):
                if "i" not in r:
                    continue

                hay = self._dr_hay(r, name)

                if all(w in hay for w in words) and any(w in hay for w in last):
                    hits.append(r)

            if hits:
                out.append({"head": name})
                out += hits

        m[("find", q)] = out

        return out

    def _dr_hay(self, r: dict, name: str) -> str:
        """The folded text a search looks through for one row, kept by its words."""
        opts = r["spec"] if r["kind"] == "choice" and r["spec"] else []
        parts = (r["label"], r["key"], name, SEARCH_ALSO.get(r["key"], ""),
                 *(str(o) for o in opts))
        kept = self.__dict__.setdefault("_dr_hays", {})
        got = kept.get(parts)

        if got is None:
            if len(kept) > 4000:
                kept.clear()

            got = kept[parts] = self.dr_fold(" ".join(parts))

        return got

    def _dr_row(self, i: int) -> dict:
        label, key, kind, spec = self.menu_row(i)
        name = self.src_slot(key)

        if name is not None:
            label = SRC_LABEL[name]

        entry = self.sync_slot(key)

        if entry is not None:
            label, name = self.sync_label(entry), entry      # dragged like a source row

        blend = self.blend_slot(key)

        if blend is not None:
            label = BLEND_LABEL[blend]

        label = DRAWER_LABEL.get(key, label)

        if key == "clear_cache" and spec != "*":            # under "Caches"; the button says Clear
            label = label.removeprefix("Clear ").capitalize()

        return {"i": i, "label": label, "key": key, "kind": kind,
                "spec": spec, "src": name}

    def dr_control(self, r: dict) -> str:
        """Which control a row is drawn with."""
        kind, key, spec = r["kind"], r["key"], r["spec"]

        if kind == "bool":
            return "switch"

        if kind == "num":
            return "slider"

        if kind == "action":
            return "button"

        if kind == "preview":
            return "discord"

        if key in PEOPLE_KEYS:
            return "people"

        if kind in ("text", "secret"):
            return "field"

        if key in DRAWER_TILES:
            return "tiles"

        if key == "viz_mode":
            return "vizgrid"

        if kind == "preset" or len(spec) > 4:
            return "select"

        return "seg"

    def dr_value_text(self, r: dict) -> str:
        if r["kind"] == "preview":
            return self.discord_said()

        return self.menu_value(r["key"], r["kind"], r["spec"])

    def dr_options(self, r: dict) -> list[str]:
        if r["kind"] == "preset":
            return self.preset_names()

        return [str(o) for o in r["spec"] or []]

    def dr_current(self, r: dict) -> str:
        v = self.menu_get(r["key"])

        return str(v)

    def dr_pick(self, r: dict, value) -> None:
        """Set a row to one of its options, however it is drawn."""
        self.menu_idx = r["i"]

        if r["kind"] == "preset":
            if value == self.preset:
                return

            self.preset = value
            vals = self.preset_values(value)

            if vals:
                self.put_settings(vals)

            self.toast(f"preset: {value}")
            return

        if str(self.menu_get(r["key"])) != str(value):
            self.menu_set(r["key"], value)

    def dr_action_look(self, r: dict) -> tuple[str, str, bool, bool]:
        """(verb on the button, what it says beside it, red, dimmed)."""
        key, spec = r["key"], r["spec"]
        meta = self.menu_value(key, "action", spec)

        if key in LN.KEYS:
            verb, off = self.listen.look(key)
        elif key in FM.KEYS:
            verb, off = self.lastfm.look()
        elif PL.owns(key):
            verb, off = PL.verb(key), False
        else:
            verb = "Clear…" if key == "clear_cache" and spec == "*" else ACTION_VERB.get(key, "Run")
            off = (meta == ACTION_DONE.get(key)
                   or key == "preset_remove" and self.preset not in self.presets
                   or key == "features_check" and self.features.busy
                   or key == "home_overlay_link" and not self.overlay_page.on()
                   or key == "home_take_mix" and self.taker.last is None)

        if meta == "run" or meta == "check" and key in ("features_check", "update_now"):
            meta = ""

        return verb, meta, key in ACTION_RED, bool(off)

    # ---------------------------------------------------------- layout
    def dr_free(self, W: float) -> tuple[float, float]:
        """The span of the window the open drawer leaves uncovered."""
        g = getattr(self, "dr_g", None)

        if not (g and self.dr_open()):
            return 0.0, float(W)

        if self.nav_side == "left":
            return g["box"].right(), float(W)

        return 0.0, W - g["box"].width()

    def dr_geometry(self, W: int, H: int) -> dict:
        u = self.dr_u(W, H)
        dw = min(W - 24.0, 660.0 * u)
        left = getattr(self, "nav_side", "right") == "left"
        box = QRectF(0 if left else W - dw, 0, dw, H)
        head_h = (24 + 46 + 18) * u
        foot_h = (16 + 44 + 10 + 20 + 20) * u
        body = QRectF(box.x(), head_h, dw, H - head_h - foot_h)
        nav_w = min(180.0 * u, dw * 0.3)

        return {"u": u, "box": box, "head_h": head_h, "foot_h": foot_h,
                "body": body, "nav": QRectF(body.x(), body.y(), nav_w,
                                            body.height()),
                "content": QRectF(body.x() + nav_w, body.y(),
                                  dw - nav_w, body.height())}

    def _dr_seg_w(self, opts, f, u) -> float:
        fm = QFontMetricsF(f)

        return sum(fm.horizontalAdvance(str(o)) + 24 * u for o in opts) \
            + 2 * u * (len(opts) - 1) + 6 * u

    def dr_layout(self, g: dict) -> list[dict]:
        """Every row of the open section, with where it goes and how tall."""
        u = g["u"]
        cw = g["content"].width() - 32 * u
        rows = self.dr_rows_view()
        flab = self.dr_font(16.5 * u, 600)
        fseg = self.dr_font(14.5 * u, 600)
        fnote = self.dr_font(12.5 * u, 500)
        fmn = QFontMetricsF(fnote)
        fml = QFontMetricsF(flab)
        labs = [fml.horizontalAdvance(r["label"]) for r in rows
                if "i" in r and r["kind"] == "num"]
        widest = min(math.ceil(max(labs, default=0.0)) + 1, cw * 0.48)
        self._dr_track = max(90 * u, min(170 * u, cw - 24 * u - 84 * u
                                         - 14 * u - 16 * u - 8 * u - widest))
        y = 0.0
        out = []

        for r in rows:
            if "head" in r:
                h = (20 + 6) * u + QFontMetricsF(self.dr_font(13 * u, 700)).height()

                out.append({**r, "y": y, "h": h, "ctl": "head"})
                y += h + 2 * u
                continue

            if r.get("rule"):
                out.append({**r, "y": y, "h": 18 * u, "ctl": "rule"})
                y += 18 * u + 2 * u
                continue

            ctl = self.dr_control(r)

            if ctl == "seg":
                wide = self._dr_seg_w(self.dr_options(r), fseg, u)
                said = self.dr_value_text(r)

                if " · " in said:              # the note beside them takes room too
                    wide += 12 * u + 4 + QFontMetricsF(self.dr_font(14 * u, 500)) \
                        .horizontalAdvance(said.split(" · ", 1)[1])

                room = cw - 24 * u - 16 * u - min(
                    QFontMetricsF(flab).horizontalAdvance(r["label"]), 150 * u)

                if wide > room:
                    ctl = "select"

            if ctl == "tiles":
                n, tr = self.dr_tile_grid(len(self.dr_options(r)))
                colw = (cw - 24 * u - 10 * u * (n - 1)) / n
                note = max(len(wrap_rows(fmn, DRAWER_TILE_NOTE.get(o, ""),
                                         colw, 3, elide=False))
                           for o in self.dr_options(r))
                h = (8 + 24 + 10) * u + tr * ((62 + 7 + 18) * u + note * fmn.height() * 1.3
                                              + 10 * u)
            elif ctl == "vizgrid":
                n = len(r["spec"]) + 1
                h = (8 + 24 + 10) * u + ((n + 4) // 5) * 40 * u + 8 * u
            elif ctl == "people":
                h = (8 + 24 + 10 + 38 + 8) * u
            elif ctl == "discord":
                act, _st, _sample = self.discord_preview()
                h = ((8 + 24 + 10 + 8) * u + DP.preview_height(act, u)
                     + DISCORD_NOTE_ROWS * fmn.height() * 1.3 + 10 * u)
            else:
                h = 54 * u

            if r.get("hidden"):
                h += fmn.height() * 1.3 + 8 * u     # the "Hidden · …" note

            out.append({**r, "y": y, "h": h, "ctl": ctl})
            y += h + 2 * u

        return out
