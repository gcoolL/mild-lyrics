"""Settings read, changed and put into words."""

from __future__ import annotations

import math
import os
import pathlib
import threading
import traceback
from types import SimpleNamespace

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import QFileDialog

import lyric_sources as LS
import plugins as PL
import renderers as RD
from drawing import direct_canvas as DCV, gpu_canvas as GC, perf_opts as POPT
from online import discord_presence as DP, lastfm as FM, listen_along as LN
from sound import live_audio as LV, out_delay as OD
from system import memory_mode as MM, power as PW
from words import file_words as FW, saves
from renderers import TEXT
from ..config import _duet_mode
from ..defaults import (
    BATTERY_KEYS, BLEND_KEY, BLEND_LABEL, BLEND_OF, BLENDS, CLEAR_MODES, DUET_MODES, NP_LAYOUTS,
    OFF_AT_ZERO, PEOPLE_KEYS, SRC_ATTR, SRC_LABEL, SUNG_MODES, ZERO_WORD,
)
from ..menu_tables import MENU, MENU_SECTIONS, MENU_SPANS, SPOTIFY_ASK
from ..pictures import parse_colour
from ..text_shapes import advance, face_metrics
from ..tuning import mono
from .asking_first import SETTING_OF

ACTIONS = {key for _label, key, kind, _spec in MENU if kind == "action"}     # rows that do something, with no value

MENU_HINT = ("↑↓ pick   ←→ change   Tab section   ⇧↑↓ reorder sources"
             "   Enter types a value   Esc closes")
MENU_TAB_GAP = 6.0


class SettingsMenu:
    """Settings read, changed and put into words."""

    def pick_settings(self, title: str, note: str, rows: dict, ok: str,
                      then) -> None:
        """Let them untick what they want left out, then call then(kept).

        The new interface asks inside the window; the classic one keeps the
        tree in a window of its own (share_pick)."""
        if self.classic():
            kept = self.share_pick(title, note, rows, ok)

            if kept is not None:
                then(kept)

            return

        pick = []

        for name, items in rows.items():
            got = []

            for key, shown in items:
                label, sep, change = shown.partition(": ")

                got.append((key, label, change if sep else ""))

            pick.append((name, got))

        self.ask({"title": title, "body": [note], "pick": pick, "yes": ok,
                  "ok": lambda d: then({k for k, on in d["ticked"].items()
                                        if on})})

    def menu_section(self) -> int:
        """Which section the selected row lives in."""
        for s, (first, count) in enumerate(MENU_SPANS):
            if first <= self.menu_idx < first + count:
                return s

        return 0

    def menu_tab(self, delta: int) -> None:
        s = (self.menu_section() + delta) % len(MENU_SPANS)
        self.menu_idx = MENU_SPANS[s][0]

    def menu_move(self, delta: int) -> None:
        """Up/down stays inside the section -- crossing into another one by
        holding an arrow would change the page out from under you."""
        first, count = MENU_SPANS[self.menu_section()]
        self.menu_idx = first + (self.menu_idx - first + delta) % count

    def src_slot(self, key: str):
        """Which provider a Sources row stands for, or None for other rows."""
        if not str(key).startswith("src_slot"):
            return None

        try:
            return self.src_order[int(key[8:])]
        except (ValueError, IndexError):
            return None

    def blend_slot(self, key: str):
        """Which blend a Blends row stands for, or None (a family apart from
        src_slot)."""
        if not str(key).startswith("blend_slot"):
            return None

        try:
            return LS.blend_order(self.src_order)[int(key[10:])]
        except (ValueError, IndexError):
            return None

    def menu_row(self, i: int):
        """MENU[i] with the Sources and Blends rows resolved to their current
        order (LS.blend_order for blends)."""
        label, key, kind, spec = MENU[i]
        name = self.src_slot(key)

        if name is not None:
            return (f"{self.src_order.index(name) + 1}. {SRC_LABEL[name]}",
                    key, kind, spec)

        entry = self.sync_slot(key)

        if entry is not None:
            return f"{int(key[9:]) + 1}. {self.sync_label(entry)}", key, kind, spec

        blend = self.blend_slot(key)

        if blend is not None:
            at = LS.blend_order(self.src_order).index(blend) + 1

            return f"{at}. {BLEND_LABEL[blend]}", key, kind, spec

        return label, key, kind, spec

    def src_move(self, delta: int) -> None:
        """Shift the selected provider up or down the running order."""
        key = MENU[self.menu_idx][1]

        if self.blend_slot(key) is not None:
            self.toast("the blends follow the sources' order — reorder those")
            return

        entry = self.sync_slot(key)

        if entry is not None:
            order = self.sync_entries()
            at = order.index(entry)
            to = max(0, min(len(order) - 1, at + delta))

            if to != at:
                order.insert(to, order.pop(at))

                self.sync_custom = order

                self.apply_syncs()

                self.menu_idx = self.dr_menu_index().get(f"sync_slot{to}", self.menu_idx)

            return

        name = self.src_slot(key)

        if name is None:
            return

        at = self.src_order.index(name)
        to = max(0, min(len(self.src_order) - 1, at + delta))

        if to == at:
            return

        self.src_order.insert(to, self.src_order.pop(at))

        self.menu_idx = MENU_SPANS[self.menu_section()][0] + to

        self.toast_order()

    def toast_order(self) -> None:
        """Say the sources in the order they are now asked in."""
        self.toast(" → ".join(SRC_LABEL[n] for n in self.src_order if self.src_on(n)) or "all off")

    def _cache_size(self, which: str) -> str:
        """What this row would free, from the memo rather than the disk."""
        import caches

        if caches.clearing(which):
            return "…"

        got = caches.sizes_later(self.fetcher.caches_sized.emit)

        if got is None:
            return "…"

        if which == "*":
            n = sum(r["bytes"] for r in got.values()
                    if not r.get("training") and not r.get("keep"))

            return caches.human(n)

        row = got.get(which)

        return row["human"] if row else "—"

    def clear_cache(self, which: str) -> None:
        """Clear one cache, or every ordinary one ("*", not the `keep` ones), on a thread."""
        import caches

        if not caches.clear_later(which, self.fetcher.caches_cleared.emit):
            self.toast("still being cleared")
            return

        self._dr_rev += 1
        self.update()

    def on_caches_cleared(self, why: str) -> None:
        self.toast(why)
        self.drop_pixmaps()

        self._dr_rev += 1
        self.update()

    def _creds_held(self) -> int | None:
        """How many credentials are stored, counted on a thread: the settings
        file runs to MBs and is saved often, too slow to read in a paint."""
        d = self.__dict__

        if not d.get("_creds_busy") and mono() - d.get("_creds_at", -1e9) > 5.0:
            d["_creds_busy"] = True

            def count():
                import caches

                try:
                    d["_creds_n"] = sum(1 for c in caches.credentials() if c["present"])
                except Exception:
                    traceback.print_exc()
                finally:
                    d["_creds_at"], d["_creds_busy"] = mono(), False

            threading.Thread(target=count, name="mild-creds", daemon=True).start()

        return d.get("_creds_n")

    def forget_creds(self) -> None:
        """Drop the stored credentials, and stop using the Genius one now.

        Clearing the file is not enough on its own: this window read the token
        at startup and is still holding it, and would go on fetching with a
        credential the settings say is gone.
        """
        import caches

        self.genius_token = ""

        with self._save_lock:       # settings gathered before now still hold the token: not written
            _n, said = caches.forget()
            self._save_done, self._saved = self._save_asked, None

        self.lastfm.forget()
        self.__dict__.pop("_creds_at", None)    # count again
        self.toast("; ".join(said))
        self.update()

    def _folder_text(self) -> str:
        """What the folder row shows: the path chosen, or the default."""
        got = str(self.save_fetched_dir or "").strip()

        if got:
            home = str(pathlib.Path.home())

            return "~" + got[len(home):] if got.startswith(home + os.sep) else got

        base = saves.PLAYER

        return f"default ({base.parent.name}/{base.name})"

    def no_net(self) -> bool:
        """Offline, with no other player's song on: covers and videos come off the disk only."""
        lp = getattr(self, "local_player", None)

        return self._home is not None and self._home.offline and (not self.clock.tid or bool(lp and lp.active))

    def pick_download_dir(self) -> None:
        self.homep().pick_download_dir()

    def pick_fetched_dir(self) -> None:
        """Ask where saved TTMLs should go. Picking the default stores "", so
        it stays the default if the program is moved; cancelling changes
        nothing. An unwritable choice falls back the way --save-dir does."""
        default = saves.PLAYER
        picked = QFileDialog.getExistingDirectory(
            self, "Save TTMLs to", str(saves.chosen(self.save_fetched_dir)),
            QFileDialog.Option.ShowDirsOnly
            | QFileDialog.Option.DontResolveSymlinks)

        if not picked:
            return

        path = pathlib.Path(picked)

        try:
            same = path.resolve() == default.resolve()
        except OSError:
            same = path == default

        self.save_fetched_dir = "" if same else str(path)

        self.autosave()
        self.toast(f"TTMLs save to {default if same else path}")

    def menu_get(self, key: str):
        if PL.owns(key):
            return PL.value(key)

        name = self.src_slot(key)

        if name is not None:
            return getattr(self, SRC_ATTR[name])

        entry = self.sync_slot(key)

        if entry is not None:
            on = entry not in self.sync_off

            return on and self.src_on(entry.partition("@")[0]) if self.source_list == "extended" else on

        blend = self.blend_slot(key)

        if blend is not None:
            return getattr(self, BLEND_KEY[blend])

        if key in ACTIONS:
            return None

        if key == "sung_mode":
            return SUNG_MODES[0] if self._sung is not None else SUNG_MODES[1]

        return getattr(self, key)

    def menu_set(self, key: str, value) -> None:
        """Give a setting its value, then do what follows from it (AFTER_SET)."""
        self._dr_rev += 1                   # see _paint_drawer

        self._page_due = True               # the page behind the drawer may show it

        if PL.owns(key):
            PL.change(key, value)
            return

        if key == "interface":
            self.set_interface(value)
            return

        if key == "our_server":
            if not value:
                self.set_server(False)
            else:
                self.agreed("server", lambda: None)

            return

        if key == "np_layout" and value not in NP_LAYOUTS:
            value = "panel"

        if key == "auto_update" and value:
            self.update_check = True

        if key == "update_check" and not value:
            self.auto_update = False

        if (key == "spotify_lookup" and value and not self.spotify_lookup
                and not _lookup_agreed(self)):
            return

        if (key in SETTING_OF and value and not getattr(self, key)
                and not self.agreed(SETTING_OF[key], lambda: self.menu_set(key, True))):
            return

        if _set_slot(self, key, value):
            return

        if key == "sung_mode":
            self._sung = TEXT if value == SUNG_MODES[0] else None

            return

        setattr(self, key, value)

        after = AFTER_SET.get(key)

        if after is not None:
            after(self, value)

    def menu_step(self, delta: int) -> None:
        _label, key, kind, spec = self.menu_row(self.menu_idx)

        if kind in ("secret", "text", "preview"):
            return

        if kind == "action" and PL.owns(key):
            PL.run(key)
            return

        if kind == "action":
            run = getattr(self, key)

            run(spec) if spec is not None else run()
            return

        if kind == "preset":
            self.preset_step(delta)
            return

        cur = self.menu_get(key)

        if kind == "bool":
            self.menu_set(key, not cur)
        elif kind == "choice":
            i = spec.index(cur) if cur in spec else 0

            self.menu_set(key, spec[(i + delta) % len(spec)])
        else:
            lo, hi, step, _fmt = spec
            val = min(hi, max(lo, cur + delta * step))

            self.menu_set(key, int(round(val)) if isinstance(step, int) else round(val, 4))

    def menu_value(self, key: str, kind: str, spec) -> str:
        """What a row says its value is; the words for each kind of row are below the class."""
        if key == "play_key" and not self.play_key:
            return "0"

        if PL.owns(key):
            said = PL.said(key)

            if said is not None:
                return said

            if kind == "text":
                return str(PL.value(key) or "") or "empty"

        if kind == "action":
            return _action_said(self, key, spec)

        if kind == "preview":
            return self.discord_said(keyed=False)

        value = self.menu_get(key)

        if kind == "preset":
            return str(value)

        if kind == "secret":
            return "\u2022" * 10 if value else "not set"

        if kind == "text":
            return _text_said(self, key, value)

        if kind == "bool":
            return _switch_said(self, key, value)

        if kind == "choice":
            say = CHOICE_SAID.get(key)
            said = say(self, value) if say is not None else None

            return str(value) if said is None else said

        return _number_said(key, value, spec[3])

    def _menu_sizes(self, size: float, W: int, H: int, values: list) -> SimpleNamespace:
        """The classic menu's fonts and measures with its text at `size`; `fits` says whether
        all of it is inside the window."""
        m = SimpleNamespace(
            row_font=self.ui_font(size), value_font=self.ui_font(size, QFont.Weight.Black),
            title_font=self.ui_font(size * 1.25, QFont.Weight.Black),
            hint_font=self.ui_font(max(8.0, size * 0.8)),
            tab_font=self.ui_font(max(8.0, size * 0.88), QFont.Weight.Black))

        # face_metrics keeps a face's widths, so a frame does not measure 330 labels again
        m.row_fm, m.value_fm = face_metrics(m.row_font), face_metrics(m.value_font)
        m.tab_fm = face_metrics(m.tab_font)
        m.title_h = face_metrics(m.title_font).height() * 1.25
        m.hint_h = face_metrics(m.hint_font).height() * 1.25
        m.row_h = max(22.0, m.row_fm.height() * 1.75)
        m.tab_h = m.tab_fm.height() * 2.1

        m.label_w = max(advance(m.row_fm, row[0]) for row in MENU) + 30
        m.value_w = max(150.0, advance(m.value_fm, "album tint") + 96,
                        max((m.value_fm.horizontalAdvance(v) + 60 for v in values), default=0))

        def tab_widths(pad: float) -> list[float]:
            return [advance(m.tab_fm, name) + pad for name, _rows in MENU_SECTIONS]

        pad = 26.0
        m.tab_ws = tab_widths(pad)
        m.head_h = 18 + m.title_h + m.hint_h + 8

        gaps = MENU_TAB_GAP * (len(m.tab_ws) - 1)
        rows_w = m.label_w + m.value_w + 52
        wide = max(rows_w, sum(m.tab_ws) + gaps + 32)
        tall = m.head_h + m.tab_h + max(n for _first, n in MENU_SPANS) * m.row_h + 22

        if wide > W - 24:
            m.tab_ws = tab_widths(max(10.0, pad - (wide - (W - 24)) / len(m.tab_ws)))

        m.strip_w = sum(m.tab_ws) + gaps
        wide = max(rows_w, m.strip_w + 32)
        m.fits = wide <= W - 24 and tall <= H - 24
        m.box = QRectF(0, 0, min(W - 24, wide), min(H - 24, tall))

        return m

    def _paint_menu(self, p, W: int, H: int) -> None:
        first, count = MENU_SPANS[self.menu_section()]
        rows = [self.menu_row(first + n) for n in range(count)]
        values = [self.menu_value(key, kind, spec) for _label, key, kind, spec in rows]
        size = max(11.0, W * 0.0098)

        for _ in range(12):
            m = self._menu_sizes(size, W, H, values)

            if m.fits or size <= 8.0:
                break

            size = max(8.0, size * 0.9)

        room = m.box.width() - 52

        if m.label_w + m.value_w > room:
            m.label_w = max(60.0, room - m.value_w)

        m.box.moveCenter(QPointF(W / 2, H / 2))

        self._paint_menu_box(p, m)
        self._paint_menu_tabs(p, m)

        self.menu_rects = []

        for n, (row, value) in enumerate(zip(rows, values)):
            self._paint_menu_row(p, m, n, first + n, row, value)

            if (self.src_slot(row[1]) is not None and n + 1 < count
                    and self.src_slot(rows[n + 1][1]) is None):
                r = self.menu_rects[-1][1]

                p.fillRect(QRectF(r.x() + 14, r.bottom() - 0.5, r.width() - 28, 1),
                           QColor(234, 234, 234, 60))

    def _paint_menu_box(self, p, m: SimpleNamespace) -> None:
        """The dimmed window, the menu's box, its title and the line of keys."""
        box = m.box

        p.fillRect(self.rect(), QColor(6, 6, 9, 185))
        p.setPen(QColor(234, 234, 234, 40))
        p.setBrush(QColor(20, 20, 25, 243))
        p.drawRoundedRect(box, 18, 18)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(m.title_font)
        p.setPen(TEXT)
        p.drawText(QRectF(box.x(), box.y() + 18, box.width(), m.title_h),
                   int(Qt.AlignmentFlag.AlignCenter), "Settings")
        p.setFont(m.hint_font)
        p.setPen(QColor(234, 234, 234, 110))
        p.drawText(QRectF(box.x() + 12, box.y() + 18 + m.title_h, box.width() - 24, m.hint_h),
                   int(Qt.AlignmentFlag.AlignCenter),
                   face_metrics(m.hint_font).elidedText(MENU_HINT, Qt.TextElideMode.ElideRight,
                                                        box.width() - 24))

    def _paint_menu_tabs(self, p, m: SimpleNamespace) -> None:
        self.tab_rects = []

        open_tab = self.menu_section()
        x = m.box.x() + (m.box.width() - m.strip_w) / 2
        y = m.box.y() + m.head_h

        for s, ((name, _rows), w) in enumerate(zip(MENU_SECTIONS, m.tab_ws)):
            r = QRectF(x, y, w, m.tab_h - 8)
            on = s == open_tab

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 30) if on else QColor(234, 234, 234, 10))
            p.drawRoundedRect(r, 7, 7)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setFont(m.tab_font)
            p.setPen(QColor(234, 234, 234, 240 if on else 130))
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), name)

            if on:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 205))
                p.drawRect(QRectF(r.x() + 8, r.bottom() + 2, r.width() - 16, 2))
                p.setBrush(Qt.BrushStyle.NoBrush)

            self.tab_rects.append((s, r))
            x += w + MENU_TAB_GAP

    def _paint_menu_row(self, p, m: SimpleNamespace, n: int, i: int, row: tuple, value: str) -> None:
        """Row `n` of the open section, MENU's row `i`: label, ‹ value ›, a number's bar."""
        label, key, kind, spec = row
        picked = i == self.menu_idx
        y = m.box.y() + m.head_h + m.tab_h + n * m.row_h
        whole = QRectF(m.box.x() + 12, y, m.box.width() - 24, m.row_h)

        if picked:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 26))
            p.drawRoundedRect(whole, 8, 8)
            p.setBrush(Qt.BrushStyle.NoBrush)

        p.setFont(m.row_font)
        p.setPen(QColor(234, 234, 234, 235 if picked else 165))
        p.drawText(QRectF(whole.x() + 14, y, m.label_w, m.row_h),
                   int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                   m.row_fm.elidedText(label, Qt.TextElideMode.ElideRight, m.label_w - 8))

        x = whole.x() + 14 + m.label_w
        minus = QRectF(x, y + m.row_h * 0.14, 24, m.row_h * 0.72)
        plus = QRectF(x + m.value_w - 24, y + m.row_h * 0.14, 24, m.row_h * 0.72)
        number = self.menu_get(key) if kind == "num" else None
        at_lo = at_hi = kind in ("secret", "text")

        if number is not None:
            at_lo, at_hi = number <= spec[0] + 1e-9, number >= spec[1] - 1e-9

        p.setFont(m.value_font)
        p.setPen(QColor(234, 234, 234, 60 if at_lo else 190))
        p.drawText(minus, int(Qt.AlignmentFlag.AlignCenter), "‹")
        p.setPen(QColor(234, 234, 234, 60 if at_hi else 190))
        p.drawText(plus, int(Qt.AlignmentFlag.AlignCenter), "›")
        p.setPen(QColor(234, 234, 234, 235 if picked else 175))
        p.drawText(QRectF(x + 24, y, m.value_w - 48, m.row_h), int(Qt.AlignmentFlag.AlignCenter),
                   m.value_fm.elidedText(value, Qt.TextElideMode.ElideRight, m.value_w - 50))

        if number is not None:
            lo, hi = spec[0], spec[1]
            frac = (number - lo) / max(1e-9, hi - lo)
            bar = QRectF(x + 26, whole.bottom() - 5, m.value_w - 52, 2)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 40))
            p.drawRect(bar)
            p.setBrush(QColor(234, 234, 234, 150))
            p.drawRect(QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height()))
            p.setBrush(Qt.BrushStyle.NoBrush)

        self.menu_rects.append((i, whole, minus, plus))

    def menu_hit(self, pos) -> tuple[int, int] | None:
        """(row, delta) under the cursor; delta 0 means 'just select'."""
        for s, r in getattr(self, "tab_rects", []):
            if r.contains(pos):
                return MENU_SPANS[s][0], 0

        for i, row, minus, plus in self.menu_rects:
            if row.contains(pos):
                return i, (-1 if minus.contains(pos) else (1 if plus.contains(pos) else 0))

        return None

    def flip_view(self) -> None:
        """A toggles between the cover panel and the compact strip, via
        menu_set."""
        want = "compact" if self.view_mode == "regular" else "regular"

        self.menu_set("view_mode", want)
        self.toast("compact — the cover beside the title" if want == "compact"
                   else "regular — the cover in its own panel")


# ----------------------------------------------------- what follows from a setting
# Each is called as fn(window, value) once the setting holds its new value.
def _lookup_agreed(win) -> bool:
    """Whether Spotify lookup may be turned on. The new interface asks in the window and turns
    it on itself after a yes (_lookup_yes), so it answers False until then."""
    if win.classic():
        return win.ask_spotify_lookup()

    if getattr(win, "_lookup_ok", False):
        return True

    win.ask({**SPOTIFY_ASK, "default_no": True, "ok": lambda _d: win._lookup_yes()})
    return False


def _offline_changed(win, value) -> None:
    win.homep().offline_changed()

    if win.held() and value != "on":
        win.ask_sources()


def _set_slot(win, key: str, value) -> bool:
    """Switch the source, sync or blend a numbered row stands for; False for any other row."""
    name = win.src_slot(key)

    if name is not None:
        setattr(win, SRC_ATTR[name], value)
        win.apply_bases()
        return True

    entry = win.sync_slot(key)

    if entry is not None:
        (win.sync_off.discard if value else win.sync_off.add)(entry)

        if win.source_list == "extended":       # the Syncs are the only switches: a source is
            src = entry.partition("@")[0]       # asked while any of its syncs is wanted

            setattr(win, SRC_ATTR[src], any(e not in win.sync_off for e in win.sync_entries()
                                            if e.partition("@")[0] == src))
            win.apply_bases()

        win.apply_syncs()
        return True

    blend = win.blend_slot(key)

    if blend is not None:
        setattr(win, BLEND_KEY[blend], value)
        return True

    return False


def _relayout(win, _value) -> None:
    win.layout_cache.clear()
    win.drop_pixmaps()


def _np_layout_changed(win, _value) -> None:
    _relayout(win, _value)

    win._marq.clear()


def _focus_rise_changed(win, _value) -> None:
    win.focus_guide_until = mono() + win.FOCUS_GUIDE


def _resume_button_changed(win, value) -> None:
    if not value and math.isinf(win.user_scroll_until):
        win.release_scroll()


def _remake_soon(win) -> None:
    """The window made again, for what is fixed when it (or its canvas) is made."""
    if win.windowHandle() is not None:
        QTimer.singleShot(0, win._remake_window)


def _gpu_changed(win, _value) -> None:
    win._gpu_broken = False

    win.apply_gpu()


def _gpu_present_changed(win, _value) -> None:
    win._present_broken.clear()

    want = win.present_kind() if win.gpu_wanted() else None
    have = getattr(win.gl_canvas, "kind", "classic") if win.gl_canvas is not None else None

    if want != have:
        _remake_soon(win)


def _gpu_msaa_changed(win, value) -> None:
    samples = POPT.samples(value)

    if GC.SAMPLES == samples:
        return

    GC.SAMPLES = samples

    if win.gl_canvas is not None:
        _remake_soon(win)


def _frame_ahead_changed(win, _value) -> None:
    win._ahead_broken = False

    win._ahead_swaps.clear()

    canvas = win.gl_canvas

    if canvas is not None and canvas.held != win.held_wanted():     # held is made with the canvas
        _remake_soon(win)


def _battery_changed(win, _value) -> None:
    win._saving = not win.saving()              # so that check_power does it all again

    win.check_power()
    win.retune_frames()


def _joins_changed(win, _value, always_say: bool = False) -> None:
    """How songs follow each other. Why headphone sound is not heard is said when it is the row
    changed, or on."""
    win.homep().set_blend()

    note = win.homep().space_note()

    if note and (always_say or win.home_space != "off"):
        win.toast(note)


def _home_cover_changed(win, _value) -> None:
    if getattr(win, "local_player", None) is not None:
        win.local_player.recover()


def _strip_place_changed(win, _value) -> None:
    win.home_strip_xy = ""                      # a place picked: the dragged spot is let go

    win.apply_strip()


def _memory_changed(win, _value) -> None:
    win.apply_strip()
    win.apply_memory()


def _renderer_changed(win, value) -> None:
    """Chosen by hand: this is the renderer from now on, also once the review ends and the TTML
    Editor closes, and the one saved. The home held for those was saved and put back over it, so
    a machine could start in Flow with Snap chosen (2026-12-18)."""
    win.render = RD.RENDERERS[value](win)
    win._rev_home_renderer = None

    if win._before_editor is not None:
        win._before_editor = win._before_editor[:3] + (value, value)

    _relayout(win, value)

    win.scroll = win.scroll_target = 0.0
    win.content_h = 0.0


def _voice_changed(name: str, kind):
    """A voice chat setting, given to the voice that is running."""

    def give(win, value) -> None:
        if win.listen.voice.v is not None:
            setattr(win.listen.voice.v, name, kind(value))

    return give


def _duet_colour_changed(win, value) -> None:
    value = win.duet_colour = _duet_mode(value)
    win._duet_rgb = None if value in DUET_MODES else parse_colour(value, None)


def _spotify_lookup_changed(win, value) -> None:
    win.fetcher.spotify_lookup = bool(value)

    win.fetcher._sid_cache.clear()

    if not value:
        LS.forget_spotify_session()


def _file_first_changed(win, value) -> None:
    win.fetcher.file_first = bool(value)

    if FW.KNOWN.get(str((win.clock.meta or {}).get("path") or ""), ("",))[0]:
        win.reset_track("Switching lyrics…", keep=True)


def _genius_auto_changed(win, value) -> None:
    if value:
        win.maybe_auto_genius()


def _recognise_changed(win, value) -> None:
    why = LV.can_hear() if value else ""

    if why:
        win.toast(f"cannot listen: {why}")
    elif value:
        win.toast("a player with no usable song name is listened to for ten seconds; a fingerprint "
                  "of that goes to Shazam, never the sound")
    else:
        win.toast("recognise by sound: off")

        win.clock.named = None

    win.recog_step()


AFTER_SET = {
    **dict.fromkeys(LS.BASE_KEY.values(), lambda win, _v: win.apply_bases()),
    "source_list": lambda win, _v: win.apply_syncs(),
    "spotify_lookup": _spotify_lookup_changed,
    "file_first": _file_first_changed,
    "genius_auto": _genius_auto_changed,
    "recognise": _recognise_changed,
    "any_player": lambda win, _v: win.follow_players(say=True),
    **dict.fromkeys(("song_max", "yt_subs"), lambda win, _v: win.follow_players(say=False)),

    "np_layout": _np_layout_changed,
    "focus_rise": _focus_rise_changed,
    "resume_button": _resume_button_changed,
    "renderer": _renderer_changed,
    "review_renderer": lambda win, _v: win.review_mode_renderer(),
    "duet_colour": _duet_colour_changed,
    "blur_scale": lambda win, _v: win.drop_pixmaps(),
    **dict.fromkeys(("bg_mode", "backdrop"), lambda win, _v: win.apply_clear(say=True)),
    **dict.fromkeys(("align", "font_scale", "line_spacing", "show_panel", "roman", "furigana",
                     "periodic", "view_mode", "art_side", "font_where"), _relayout),
    **dict.fromkeys(("interlude", "merge_ms", "credits_top", "credit_faces_on", "lone_adlibs"),
                    lambda win, _v: win.rebuild_lines()),
    **dict.fromkeys(("adlibs_reorder", "review_adlibs_written", "review_marks"),
                    lambda win, _v: win.adlibs_order_step()),

    "fps_cap": lambda win, _v: win.retune_frames(),
    "gpu": _gpu_changed,
    "gpu_present": _gpu_present_changed,
    "gpu_msaa": _gpu_msaa_changed,
    "frame_ahead": _frame_ahead_changed,
    "vblank": lambda win, _v: win.apply_vblank(),
    "reduce_motion": lambda win, _v: win.check_calm(),
    "memory": _memory_changed,
    **dict.fromkeys(BATTERY_KEYS, _battery_changed),

    "tray": lambda win, value: win.tray_icon.apply(value),
    "instances": lambda win, value: win.tray_icon.set_single(value == "one"),
    "sleep_timer": lambda win, value: win.sleeper.set(value),
    "play_speed": lambda win, value: win.set_speed(value),
    "play_key": lambda win, value: win.set_play_key(value),
    "home_space": lambda win, value: _joins_changed(win, value, always_say=True),
    "home_stretch": lambda win, value: win.homep().player.set_stretch(value),
    **dict.fromkeys(("home_fade", "home_gapless", "home_native_rate"), _joins_changed),
    "home_cover": _home_cover_changed,
    **dict.fromkeys(("home_sing", "home_sing_vocal"), lambda win, _v: win.homep().set_sing()),
    "home_overlay": lambda win, _v: win.apply_overlay(say=True),
    "home_strip_at": _strip_place_changed,
    **dict.fromkeys(("home_strip", "home_strip_size", "home_strip_xy", "home_strip_lock",
                     "home_strip_back", "home_strip_glow"), lambda win, _v: win.apply_strip()),
    **dict.fromkeys(("home_offline_words", "home_offline"), _offline_changed),
    "home_identify": lambda win, value: win.homep().set_identify(value),

    "voice_volume": _voice_changed("volume", float),
    "voice_denoise": _voice_changed("denoise", bool),
    "voice_sense": _voice_changed("sense", str),
}


# ----------------------------------------------------- a row's value in words
def _folders_said(win) -> str:
    dirs = win.homep().local_dirs()

    return (", ".join(pathlib.Path(d).name or d for d in dirs) or "none") + \
        f" · {len(win.homep().lib.tracks)} songs"


def _drop_folder_said(win) -> str:
    n = len(win.homep().local_dirs())

    return f"{n} folder{'s' if n != 1 else ''}" if n else "none"


def _plays_said(win) -> str:
    n = len(win.homep().log.load())

    return f"{n} plays logged" if n else "nothing logged"


def _hidden_said(win) -> str:
    hidden = win.homep().hidden()
    artists = sum(1 for x in hidden if x.startswith("*|"))

    return f"{len(hidden) - artists} songs, {artists} artists dismissed" if hidden else "nothing dismissed"


def _creds_said(win) -> str:
    n = win._creds_held()

    return "…" if n is None else f"{n} stored" if n else "none"


def _backfill_said(win) -> str:
    if win.backfill_total:
        return f"{win.backfill_n}/{win.backfill_total}"

    todo = sum(1 for x in (win.index.songs or []) if not x.get("title"))

    return f"{todo} to do" if todo else "done"


ACTION_SAID = {             # fn(window); an action not here says "run", which no button shows
    "update_now": lambda win: win.update_state or "check",
    "features_check": lambda win: win.features.state or "check",
    "pick_fetched_dir": lambda win: win._folder_text(),
    "pick_download_dir": lambda win: win.homep().downloads.folder_text(),
    "home_key": lambda win: win.key_name("browse") or "none",
    "home_pick_folder": _folders_said,
    "home_drop_folder": _drop_folder_said,
    "home_remote": lambda win: win.remote.said(),
    "home_connect": lambda win: win.connect.said(),
    "home_overlay_link": lambda win: win.overlay_page.url() or win.overlay_page.why or "off",
    "home_cast": lambda win: win.homep().cast_said(),
    "home_tidy": lambda _win: "copies, moved files",
    "home_take_mix": lambda win: "nothing recorded" if win.taker.last is None else "both files again",
    "home_import": lambda _win: "M3U, or a CSV from Exportify or TuneMyMusic",
    "home_backup": lambda _win: "library, history and settings in one file",
    "home_restore": lambda _win: "replaces what is here",
    "home_forget": _plays_said,
    "home_clear_hidden": _hidden_said,
    "fx_open": lambda win: win.homep().fx.status(),
    "forget_creds": _creds_said,
    "preset_remove": lambda win: win.preset if win.preset in win.presets else "built-in",
    "start_backfill": _backfill_said,
}


def _action_said(win, key: str, spec) -> str:
    if key in LN.KEYS:
        return win.listen.said(key)

    if key in FM.KEYS:
        return win.lastfm.said()

    if key == "clear_cache":
        return win._cache_size(spec)

    say = ACTION_SAID.get(key)

    return "run" if say is None else say(win)


def _text_said(win, key: str, value) -> str:
    if key in PEOPLE_KEYS:
        if not value:
            return "nobody"

        named = LS.name_list(value)

        return named[0] if len(value) == 1 and named else f"{len(value)} people"

    if value:
        return str(value)

    if key in DP.TEXT_KEYS:
        return "Mild Lyrics' own" if key == "discord_app" else "empty"

    return f"auto ({win.family.replace(GC.ALIAS, '')})"


def _switch_said(win, key: str, on) -> str:
    if key == "discord" and on:
        return f"on · {win.presence.said_short()}"

    if key == "home_native_rate":
        import gapless_player as GPL

        why = GPL.NATIVE.why()

        if why:
            return ("on" if on else "off") + " · " + why

        return win.homep().native_said() if on else "off"

    blend = win.blend_slot(key)

    if blend is not None and on:
        missing = [u for u in BLENDS[blend] if u != BLEND_OF and not win.src_on(u)]

        if missing:
            return f"needs {SRC_LABEL[missing[0]]}"

    return "on" if on else "off"


def _number_said(key: str, value, shape: str) -> str:
    if not value and key in OFF_AT_ZERO:
        return "off"

    if not value and key in ZERO_WORD:
        return ZERO_WORD[key]

    if key == "home_ahead":
        return "next song" if round(value) == 1 else f"next {value:.0f} songs"

    if key == "battery_below":
        at = f"at {PW.charge():.0f}%"

        return f"always · {at}" if value >= 100 else f"{value:.0f}% · {at}"

    return shape.format(value)


# Choices that say more than the option picked; None leaves the option's own name.
def _play_in_said(win, value) -> str | None:
    if value != "auto":
        return None

    return "auto · " + ("Spotify" if win.homep().play_in() == "spotify" else "Mild Lyrics")


def _fade_said(win, value) -> str | None:
    last = getattr(getattr(win, "local_player", None), "last_fade", None)

    if value == "off" or not last:
        return None

    if not last["n"]:
        return f"{value} · last: none, {last['why']}"

    return (f"{value} · last: {last['n']:g} s" + (f", {last['why']}" if last["why"] else "")
            + (f", {last['skip']:g} s of silence skipped" if last.get("skip") else ""))


def _offline_said(win, value) -> str | None:
    if win.held():
        return f"{value} · offline until you agree"

    return "auto · " + ("offline" if win.homep().offline else "online") if value == "auto" else None


def _backdrop_said(win, value) -> str | None:
    if win.bg_mode in CLEAR_MODES and not win._clear_live:
        return f"{value} · no alpha here"

    if not win.clear_bg():
        return f"{value} · unused"

    if value == "auto":
        return "auto · none"

    if value == "none":
        return None

    if not win.backdrop_on:
        return f"{value} · not here"

    return None if os.name == "nt" else f"{value} · KWin blur"


def _gpu_present_said(win, value) -> str:
    canvas = win.gl_canvas

    if canvas is None:
        return f"{value} · needs GPU"

    live = DCV.LABEL.get(getattr(canvas, "kind", "classic"), "classic")

    if win.bg_mode in CLEAR_MODES and value != "classic":
        return f"{value} · classic (clear mode)"

    if win._present_broken and live == "classic" and value != "classic":
        return f"{value} · failed, classic"

    return f"{value} · {live}"


def _gpu_said(win, value) -> str | None:
    """What is drawing, not what was asked for: auto decides by platform, and on falls back by
    itself if the GL never starts."""
    live = win.gl_canvas is not None

    if value != "off" and MM.profile(win.memory)["gpu_off"]:
        return f"{value} · CPU (memory minimal)"

    if value == "auto":
        return f"auto · {'GPU' if live else 'CPU'}"

    if value == "on" and not live:
        return "on · failed, CPU" if win._gpu_broken else "on · CPU"

    return None


def _memory_said(win, value) -> str | None:
    now = MM.pick(value)

    if (MM.profile(now)["workers"] and win._memory_boot != now
            and not MM.profile(win._memory_boot)["workers"]):
        return f"{value} · workers after restart"

    return f"auto · {now}" if value == "auto" else None


def _frame_ahead_said(win, value) -> str | None:
    if value == "off":
        return None

    if win.gl_canvas is None:
        return f"{value} · needs GPU"

    if GC.swap_unpaced():
        return win._held_note(value)

    if win._ahead_broken:
        return f"{value} · swap not paced, off"

    if not win.ahead_here():
        return f"{value} · not here"

    if value != "auto":
        return None

    return "auto · drawing ahead" if win.ahead_tested() else "auto · untested here, off"


def _stretch_said(_win, value) -> str | None:
    """Bibby where it does not run: what is heard instead."""
    from sound import bibby

    return "bibby · not here, classic" if value == "bibby" and bibby.why() else None


def _vblank_said(win, value) -> str | None:
    if value != "auto":
        return None

    if os.name != "nt":
        return "auto · not here"

    if win._vblank_ok():
        return f"auto · blank {win._vblank.hz:.0f}Hz"

    if win._vblank is None or win._vblank.broken:
        return "auto · timer"

    return "auto · checking"


CHOICE_SAID = {
    "tray": lambda win, _v: win.tray_icon.said(),
    "sleep_timer": lambda win, _v: win.sleeper.said(),
    "out_delay": lambda _win, _v: OD.said(),
    "home_play_in": _play_in_said,
    "home_fade": _fade_said,
    "home_offline": _offline_said,
    "home_stretch": _stretch_said,
    "home_mini_motion": lambda win, v: f"auto · {'on' if win.motion_art else 'off'}" if v == "auto" else None,
    "backdrop": _backdrop_said,
    "gpu": _gpu_said,
    "gpu_present": _gpu_present_said,
    "reduce_motion": lambda win, v: f"auto · {'reduced' if win.calm else 'full'}" if v == "auto" else None,
    "power_save": lambda win, v: f"auto · {'saving' if win._saving else 'off'}" if v == "auto" else None,
    "memory": _memory_said,
    "frame_ahead": _frame_ahead_said,
    "vblank": _vblank_said,
}
