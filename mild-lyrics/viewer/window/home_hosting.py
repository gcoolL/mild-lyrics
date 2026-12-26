"""The home page in this window, and what it asks for."""

from __future__ import annotations

import json
import pathlib
import re
import shutil
import threading

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QCursor, QPixmap
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

import connect as CN
import home_page as HP
import lyric_doc as SL
import lyric_sources as LS
import music_video as MV
import noconsole
from online import remote as RM
from system import keymap as KM
from words import file_words as FW
from ..about import APP_VERSION
from ..artwork import art_bytes, art_url, QUIET
from ..config import app_dir
from ..defaults import BLEND_LABEL, BLENDS, SRC_LABEL
from ..event_log import follow_log
from ..menu_tables import DRAWER_NAV, MENU_SECTIONS, MENU_SPANS
from ..romaji_fit import render_pieces
from ..song_names import song_from_video
from ..tuning import mono
from ..window_styles import kwin_keep_above


class HomeHosting:
    """The home page in this window, and what it asks for."""

    def open_browse(self, tab: str = "home") -> None:
        """Leave the lyrics for the home/search screen."""
        was_browse = self.view == "browse"
        self.editing = self.show_info = self.show_search = False
        self.view, self.browse_tab = "browse", tab
        self.browse_scroll = self.browse_scroll_target = 0.0
        self.browse_hover = None

        if not self.index.songs and not self.index.load() and not self.indexing:
            self.indexing = True

            self.toast("indexing your cached lyrics…")
            self.fetcher.request_index()
        elif self.index.stale and not self.indexing:
            self.indexing = True

            self.toast("refreshing your lyric index…")
            self.fetcher.request_index()

        if mono() - self.recents_at > 120:
            self.fetcher.request_recents()

        if not self.suggest:
            self.fetcher.request_suggest("")

        if mono() - self.discover_at > 600:
            self.fetcher.request_discover()

        songs = self.index.songs or []
        # Songs already looked for this run count as done: the ones that cannot be found kept
        # the named under a quarter, and every visit here looked them all up again, toasting
        # "x could not be found" each time (12-12).
        tried = getattr(self, "_backfill_tried", set())

        if songs and sum(1 for x in songs if x.get("title") or x["id"] in tried) < len(songs) * 0.25 \
                and not self.backfill_total:
            self.start_backfill(auto=True)

        self.build_home()
        if not was_browse:
            self.rest_lyrics_soon()

        if not self.classic():
            home = self.homep()

            if not was_browse:
                home.stack.clear()

            if tab != home.page or home.arg is not None:
                home.go(tab, push=home.page != "home")

            if tab == "search":
                self.bq_field.select_all()

            home.opened()

        self.update()

    def look_net(self) -> None:
        """Whether there is a connection, asked as lyrics are asked for: without one they would take
        every source's timeout to fail. (Any thread.)"""
        if self.home_offline != "off":
            (self._home.net if self._home is not None else self.net_check).ask()

    def on_net_seen(self, up: bool) -> None:
        was, self.net_seen = self.net_seen, up

        if self._home is not None:
            return                              # its own check says from here on (Home.on_net)

        if not up:
            self.fetcher.give_up()
            QTimer.singleShot(int(HP.NET_POLL * 1000), self.net_check.ask)
        elif not was:
            self.fetcher.wake_words()

    def homep(self) -> "HP.Home":
        """The 1.2.0 home page, made the first time it is wanted."""
        if self._home is None:
            self._home = HP.Home(self)
            QUIET[0] = MV.OFF[0] = self.no_net
            self._home.resolver.warm = lambda u: self.home_cover == "single" and art_bytes(u)

        return self._home

    @staticmethod
    def art_url_of(u: str) -> str:
        return art_url(u)

    @staticmethod
    def config_dir() -> pathlib.Path:
        return app_dir("config")

    @staticmethod
    def cache_dir() -> pathlib.Path:
        return app_dir("cache") / "home"

    @staticmethod
    def sources_dir() -> pathlib.Path:
        return LS.CACHE_DIR

    @staticmethod
    def quality_of(doc) -> str:
        return LS.quality(doc)

    def key_name(self, slot: str) -> str:
        return KM.current(self.keymap).get(slot, "") or ""

    def key_matches(self, ev, act: str) -> bool:
        name = KM.key_name(ev)

        return bool(name) and self.key_actions.get(name) == act

    def set_keymap(self, km: dict) -> None:
        self.keymap = dict(km)
        self.key_actions = KM.resolve(self.keymap)

        self.autosave()

    def dr_section_to(self, name: str) -> None:
        """Open a drawer page by name, or the page a menu section starts on."""
        for k, (_g, n, _items) in enumerate(DRAWER_NAV):
            if n == name:
                rows = [r for r in self.dr_rows(k) if "i" in r]

                if rows:
                    self.menu_idx = rows[0]["i"]

                    return

        for s, (n, _rows) in enumerate(MENU_SECTIONS):
            if n == name:
                self.menu_idx = MENU_SPANS[s][0]

                return

    def show_port_help(self) -> None:
        """How to open Spotify's port (on_port_flags shows it), once spicetify said where its settings are."""
        want = f"--remote-debugging-port={int(getattr(self.args, 'port', 9222) or 9222)}"

        def ask() -> None:
            path, exe = "", shutil.which("spicetify")

            if exe:
                try:
                    path = (noconsole.run([exe, "-c"], capture_output=True, text=True, timeout=8)
                            .stdout.strip().splitlines() or [""])[-1]
                except Exception:                               # noqa: BLE001
                    pass

            self.port_flags_read.emit((want, path, ""))

        threading.Thread(target=ask, name="spicetify-path", daemon=True).start()

    def lyric_quality(self) -> str:
        return LS.quality(self.body) if self.body is not None else ""

    def lyric_source_label(self) -> str:
        try:
            return self.source_name(SL.payload(self.body)) if self.body is not None else ""
        except Exception:                                       # noqa: BLE001
            return ""

    SYNC_SAY = {"syllable": "Word-by-word", "line": "Line by line", "static": "Not timed",
                "none": "Nothing for this song", "failed": "Did not answer"}

    def source_rows_for_home(self, tid: str | None = None, path: str = "", shown: str = "") -> list[dict]:
        """A song's sources for its page: the one in use, then its own file's lyrics (`path`)
        and every other asked, with what each had (its sync, or why nothing). `tid` None: the
        song playing. `shown`: the source the page's own look settled on, for one that is not."""
        cur = tid is None or tid == (self.clock.tid or "")
        tid = (self.clock.tid or "") if tid is None else tid

        try:
            rec = json.loads((LS.CACHE_DIR / f"{tid}.json").read_text(encoding="utf-8"))
        except Exception:                                       # noqa: BLE001
            rec = {}

        label = {**SRC_LABEL, **BLEND_LABEL, "bini": "BiniLyrics"}
        kinds = rec.get("kinds") or {}
        used = str(rec.get("source") or "")
        pick = LS.song_pick(tid)
        rows = []
        kind, name = FW.KNOWN.get(str((cur and (self.clock.meta or {}).get("path")) or path or ""), ("", ""))
        doc = rec.get("doc") if used and isinstance(rec.get("doc"), dict) else None

        if kind:
            label["file"], kinds = self.source_name_of("file", {"_file": name}), {**kinds, "file": kind}

            if shown == "file":
                used, doc = "file", None
        elif pick == "file":                # picked on the file, played from somewhere without it
            pick = ""

        if cur and self.body is not None:
            # Spicy's answer is stored with no source name ("nothing beat it"): listed twice before.
            key = self.source or "spicy"
            q = self.SYNC_SAY.get(self.lyric_quality(), "")

            rows.append({"name": self.lyric_source_label() or label.get(key, key), "note": q or "In use",
                         "on": True, "key": key, "kind": self.lyric_quality(), "picked": key == pick})
        elif pick or doc is not None or used == "file":
            key = pick or used
            q = LS.quality(doc) if key == used and doc is not None else kinds.get(key, "")

            rows.append({"name": label.get(key, key), "note": self.SYNC_SAY.get(q, ""), "on": True,
                         "key": key, "kind": q, "picked": key == pick})

        for n in (["file"] if kind else []) + list(rec.get("names") or []):
            if n in {r["key"] for r in rows} or n not in label:
                continue

            k = kinds.get(n, "")

            rows.append({"name": label[n], "note": self.SYNC_SAY.get(k, "asked"), "on": False, "key": n, "kind": k})

        listed = {r["key"] for r in rows}

        for n, _fn in sorted(LS.PROVIDERS, key=lambda p: p[0] in BLENDS):   # the rest, blends last
            if n not in listed and n in label:
                rows.append({"name": label[n], "note": "not asked · click to fetch", "on": False, "key": n,
                             "kind": "", "unasked": True})

        order = {"syllable": 0, "line": 1, "static": 2, "": 3, "none": 4, "failed": 5}

        return rows[:1] + sorted(rows[1:], key=lambda r: 9 if r.get("unasked") else order.get(r["kind"], 3))

    @staticmethod
    def clean_video(title: str, channel: str) -> tuple[str, str]:
        """A video's song and artist, as the bus players' cards are cleaned."""
        return song_from_video(title, re.sub(r"\s*-\s*Topic$", "", channel or ""))

    @staticmethod
    def pieces_of(ln: dict) -> list[tuple]:
        return render_pieces(ln)

    def keep_window_above(self, w, on: bool) -> bool:
        """set_on_top for another window of this program (the mini player)."""
        if QApplication.platformName().startswith("wayland"):
            return kwin_keep_above(w.windowTitle(), on)

        w.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on)
        w.show()
        return True

    def lyric_split(self) -> tuple:
        return getattr(self.fetcher, "split", "none"), getattr(self.fetcher, "threshold", 0.7)

    def home_key(self) -> None:
        self.dr_tab = "keys"

    def home_clear_hidden(self) -> None:
        self.homep().clear_hidden()

    def home_pick_folder(self) -> None:
        self.homep().add_folder()

    def home_tidy(self) -> None:
        self.homep().tidy()

    def home_drop_folder(self) -> None:
        self.homep().remove_folders()

    def home_cast(self) -> None:
        self.homep().cast_pick()

    def home_remote(self) -> None:
        """Phone remote: switch it on and show its code, or show the code again."""
        if self.remote.on() and self.remote.ready:
            self.show_remote_code()
            return

        if not self.agreed("server", self.home_remote):
            return

        self._remote_show = True

        if not self.remote.start():
            self._remote_show = False

            self.toast(f"phone remote: {self.remote.why}")

    def _remote_changed(self) -> None:
        self._dr_rev += 1
        self.update()
        if self._remote_show and self.remote.ready:
            self._remote_show = False

            QTimer.singleShot(0, self.show_remote_code)
        elif self._remote_show and not self.remote.on():
            self._remote_show = False

            self.toast(f"phone remote: {self.remote.why or 'could not start'}")

    def _show_code(self, title: str, text: str, link: str, copy: str, off: str = "") -> str:
        """`link` as a QR code under `text`, with a `copy` button, an `off` one where named, and
        Close. The label of the button pressed, "" for Close."""
        box = QMessageBox(self)

        box.setWindowTitle(title)
        box.setText(text)

        img = RM.qr_image(link)

        if img is not None:
            box.setIconPixmap(QPixmap.fromImage(img))
        else:
            box.setInformativeText("No QR code: the optional package segno is not installed (run setup again).")

        copy_button = box.addButton(copy, QMessageBox.ButtonRole.ActionRole)
        off_button = box.addButton(off, QMessageBox.ButtonRole.DestructiveRole) if off else None

        box.addButton(QMessageBox.StandardButton.Close)
        box.exec()

        pressed = box.clickedButton()

        box.deleteLater()           # the window's child: it and its picture stayed until the window closed
        if pressed is copy_button:
            return copy

        return off if off and pressed is off_button else ""

    def show_remote_code(self) -> None:
        """The remote's QR code and link, with Copy and Switch off."""
        url = self.remote.url()
        pressed = self._show_code(
            "Phone remote",
            "Scan this with your phone, or open the link on it.\n"
            "Whoever has the code can play, pause, skip and seek until you switch it off.",
            url, "Copy link", "Switch off")

        if pressed == "Copy link":
            QApplication.clipboard().setText(url)
            self.toast("remote link copied")
        elif pressed == "Switch off":
            self.remote.stop()
            self.toast("phone remote off")

    def fx_open(self) -> None:
        """Settings ▸ Stereo Enhancer: the Sound page."""
        self.show_menu = False

        self.homep().open_sound()

    def fx_menu(self) -> None:
        """The Stereo Enhancer's popover, where the pointer is (toolbar, transport, volume, key)."""
        from sound import fx_popup as FP

        FP.show(self, QCursor.pos())

    def fx_toggle(self) -> None:
        c = getattr(self, "connect", None)

        if c is not None and c.reading() is not None:      # another device plays: its enhancer
            fx = (c.state or {}).get("fx")

            if isinstance(fx, dict):
                on = not fx.get("on")

                try:
                    c.command("fx", on)
                except RuntimeError:
                    return

                self.toast(f"Stereo Enhancer on {c.name_of(c.active)}: {'on' if on else 'off'}")
                return

        on = self.homep().fx.toggle()

        self.toast(f"Stereo Enhancer {'on' if on else 'off'}" + (f": {self.homep().fx.preset_name()}" if on else ""))

    def home_connect(self) -> None:
        self.connect_menu()

    def _connect_changed(self) -> None:
        self._dr_rev += 1
        self.update()

    def connect_menu(self) -> None:
        """Mild Connect's devices: play on one, play here, pair, disconnect, forget."""
        from popups import connect_popup as CP

        CP.show(self, QCursor.pos())

    def _connect_hand(self, d: str) -> None:
        if not self.connect.hand_to(d):
            self.toast("Mild Connect: play a song in Mild Lyrics' own player first"
                       if self.connect.active in ("", self.connect.store.me) else "Mild Connect: could not reach it")

    def connect_pair(self, show_only: bool = False) -> None:
        """The key as a QR code for the phone to scan (Mild Lyrics ▸ Settings ▸ Connect ▸ Scan), and as text."""
        cn = self.connect
        code = cn.code() if cn.paired() else cn.new_key()

        if not cn.on():
            cn.start()

        pressed = self._show_code(
            "Pair with Mild Connect",
            "Scan this with your phone's camera, or in Mild Lyrics ▸ Settings ▸ Mild Connect ▸ Scan.\n"
            "Another computer: Enter a pairing code, and paste this one.\n\n"
            "Whoever has this code can see and steer what you play, until you forget the key.",
            cn.link(), "Copy code")          # a link: the phone's camera opens the app with it

        if pressed == "Copy code":
            QApplication.clipboard().setText(code)
            self.toast("pairing code copied")

    def connect_enter(self) -> None:
        clip = QApplication.clipboard().text() or ""
        text, ok = QInputDialog.getText(self, "Enter a pairing code",
                                        "The ml-connect: code from your other device:",
                                        text=clip if CN.read_code(clip) else "")

        if not ok:
            return

        if self.connect.use_code(text):
            self.toast("Mild Connect: paired, looking for your devices")
        else:
            self.toast("that is not a Mild Connect code")

    def connect_rename(self) -> None:
        text, ok = QInputDialog.getText(self, "Rename this computer", "Shown on your other devices as:",
                                        text=self.connect.store.name)

        if ok and text.strip():
            self.connect.rename(text)

    def connect_forget(self) -> None:
        self.ask({"title": "Forget the Mild Connect key?",
                  "body": ["This computer leaves your paired devices. To come back, pair again with a code from one of them."],
                  "yes": "Forget it", "no": "Keep it", "default_no": True,
                  "ok": lambda _d: (self.connect.forget(), self.toast("Mild Connect key forgotten"))})

    def home_import(self) -> None:
        self.homep().import_playlists()

    def home_backup(self) -> None:
        self.homep().backup_to()

    def home_take_mix(self) -> None:
        self.toast(self.taker.mix() or "mixing your take…")

    def home_restore(self) -> None:
        self.homep().restore_from()

    @staticmethod
    def app_version() -> str:
        return APP_VERSION

    def restored(self, n: int, was) -> None:
        """A backup is in place: say so and close, so nothing of the old state is used again."""
        follow_log("home", "restored", files=n)
        QMessageBox.information(self, "Backup restored",
                                f"{n} files restored. What was there before is in\n{was}\n\n"
                                "Mild Lyrics closes now. Start it again.")
        self.close()

    def home_forget(self) -> None:
        self.ask({"title": "Forget your listening history?",
                  "body": ["Your stats, Recently played and the reasons on suggestions all come from it. "
                           "It is kept on this computer only."],
                  "yes": "Forget it", "no": "Keep it", "default_no": True,
                  "ok": lambda _d: (self.homep().log.forget(), self.toast("listening history forgotten"))})

    def home_setup(self) -> None:
        self.show_menu = False

        self.open_browse("home")

        self.homep().ob_step = 0

    def close_browse(self) -> None:
        self._rest_timer.stop()

        self.view = "lyrics"
        self.browse_hover = None

        self.set_cursor(Qt.CursorShape.ArrowCursor)
        self.update()
        if self.sends_told in ("setup", "ask"):         # left before it was answered
            self.ask_sources()
