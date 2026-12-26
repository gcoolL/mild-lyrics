"""Songs opened, saved, exported and recovered."""

from __future__ import annotations

import pathlib
import threading
import time

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel, QLineEdit, QMessageBox, QVBoxLayout,
    QWidget,
)

from .. import keys as K, model as M, ops, song_parts as SP, sources
from ..saving import backups, files
from ..widgets import dashes, glass as G, theme as T
from words import lyric_formats as F, saves
from ..start import read_lyric, StartPage
from .common import _fit_screen, _freed, _rows_scroller, _settle_heap


class Documents:
    """Songs opened, saved, exported and recovered."""

    # ---------------------------------------------------------------- files
    def ask_inline_adlibs(self, doc) -> None:
        """Ask what to do with ad-libs written between a line's words; each
        line offered with one gathered ad-lib at the end, to keep or retype."""
        import copy

        found = [i for i in range(len(doc.lines)) if ops.inline_adlibs(doc, i)]

        if not found:
            return

        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Ad-libs inside lines")

        box = QVBoxLayout(dlg)
        head = QLabel(
            f"{len(found)} line(s) have words in brackets between the others. "
            "Type each line the way it should be — brackets at the end "
            "become ad-libs.")

        head.setWordWrap(True)
        box.addWidget(head)

        # a song can have dozens of these; the rows scroll, the buttons stay
        rows = QWidget()
        lines = QVBoxLayout(rows)

        lines.setContentsMargins(0, 0, 0, 0)

        boxes = []

        for i in found:
            was = M.as_text(M.Doc([doc.lines[i]]))
            tmp = M.Doc([copy.deepcopy(doc.lines[i])])

            ops.gather_adlibs(tmp, 0)

            usual = M.as_text(tmp)
            lab = QLabel(f"{i + 1}.  {was}")

            lab.setWordWrap(True)
            lines.addWidget(lab)

            edit = dashes.watch(QLineEdit(usual))

            edit.setMinimumWidth(int(T.px(520)))
            lines.addWidget(edit)
            boxes.append((i, was, usual, edit))

        lines.addStretch(1)

        area = _rows_scroller(rows)

        box.addWidget(area, 1)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)

        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)

        edge = box.contentsMargins()
        bar = area.verticalScrollBar().sizeHint().width()

        _fit_screen(dlg, rows.sizeHint().width() + bar + edge.left()
                    + edge.right(),
                    dlg.sizeHint().height() - area.sizeHint().height()
                    + rows.sizeHint().height())
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        for i, was, usual, edit in boxes:
            text = edit.text().strip()

            if not text or text == was:
                continue

            if text == usual:
                ops.gather_adlibs(doc, i)
            else:
                ops.rewrite_line(doc, i, text)

    def take_doc(self, doc, said: str, append: bool = False,
                 path: str = "", cut: bool = True) -> None:
        """A document from the start screen or import window; drops the old
        one's path, title, artist, songwriters and Genius match. `cut`: its
        words split after their hyphens, when that setting is on."""
        if not (append and self.doc.lines) and not self.collab.may_replace(
                "this lyric"):
            return

        self.ask_inline_adlibs(doc)

        n = (ops.cut_hyphens(doc.lines, timed=True)
             if cut and ops.hyphens_on() else 0)

        if n:
            said += f" — {n} hyphenated word{'s' if n != 1 else ''} split"

        if append and self.doc.lines:
            self.push_undo()
            SP.fresh(doc.lines)
            self.doc.lines.extend(doc.lines)
            self.do(f"{said}, added to the end")
        else:
            self._stash_current("replaced")

            # A copy in the cache is not where to save: Save asks, in lyrics/made/.
            self._new_song(doc, pathlib.Path(path)
                           if path and not saves.in_cache(path) else None)
            self.do(said + self._check_language())

            self.dirty = not path or bool(n)

            self.refresh(relayout=False)

        self.show_editor()
        self._fill_writers()
        self._settle_heap_soon()

        win = getattr(self, "_import_window", None)

        if win is not None:
            QTimer.singleShot(0, win.accept)

    def _new_song(self, doc, path: pathlib.Path | None) -> None:
        """Another document in place of the open one, and nothing of the old
        song left with it: its undo steps, its Genius match, the splits kept
        for that song only, and any look-up still out for it."""
        from .. import syllables as SY

        SY.let_go_all()

        self.doc, self.path = doc, path

        self._song_gen += 1

        self.song_id = None

        SY.hold_once(self._song_name())

        self._undo.clear()
        self._redo.clear()

    def _check_language(self) -> str:
        """Overrule the language a new song came with where its words plainly
        disagree. Returns what to add to the status line, "" for nothing."""
        meta = self.doc.meta
        claimed = str(meta.get("LanguageISO2") or meta.get("Language") or "")

        if not claimed:
            return ""               # model.language works it out when asked

        got, why = M.LANG.check(claimed, M.sung(self.doc))

        if not why:
            return ""

        for key in ("LanguageISO2", "Language"):
            if meta.get(key):
                meta[key] = got

        return f" — language set to {got}: {why}"

    def _fill_writers(self, tries: int = 0) -> None:
        """Look the songwriters up as soon as there is a song, waiting its turn
        on the worker; names already in the file stay."""
        if not self.doc.lines:
            return

        from viewer.config import load_token

        token = load_token()
        meta = {"title": str(self.doc.meta.get("Title") or self.player.title()),
                "artist": str(self.doc.meta.get("Artist") or self.player.artist()),
                "length": self.player.duration()}

        if not meta["title"]:
            return

        # The song, not the line list: a copy of the list was never `is` the
        # list, so every answer was dropped (2026-10-16).
        want = self._song_gen

        have = bool(self.doc.meta.get("SongWriters"))
        self._apple_writers = None

        def job(_say):
            try:
                apple = sources.apple_writers(meta)
            except Exception:
                apple = ([], "")

            if have or apple[0]:
                return apple, apple

            return sources.songwriters(meta, token, self.song_id), apple

        def got(res, err):
            if err or not res or self._song_gen != want:
                return

            res, apple = res

            if apple and apple[0]:
                self._apple_writers = (want, apple)

            if not res or not res[0] or self.doc.meta.get("SongWriters"):
                return

            names, who = res
            self.doc.meta["SongWriters"] = names
            self.dirty = True

            self.say(f"{len(names)} songwriter(s) from {who}")

        if not self.run_quiet(job, got) and tries < 8:
            QTimer.singleShot(600, lambda: self._fill_writers(tries + 1))

    def show_editor(self) -> None:
        self.stack.setCurrentIndex(1)
        self.list.setFocus()

    def show_import(self) -> None:
        """The start screen again -- as a page when there is nothing to lose,
        and in a window of its own when there is."""
        if not self.doc.lines:
            self.stack.setCurrentIndex(0)
            self.start.refresh_track()
            return

        dlg = QDialog(self)

        dlg.setWindowTitle("Import lyrics")
        # The new look's card is 720 at least, and its margins: at 720 it opened cut off at the right.
        _fit_screen(dlg, T.px(900) if T.LOOK == "new" else 720, 620)

        page = StartPage(self, standalone=True, parent=dlg)

        page.loaded.connect(self.take_doc)
        page.refresh_track()

        box = QVBoxLayout(dlg)

        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(page)

        self._import_window, self._import_page = dlg, page

        dlg.exec()

        self._import_page = None
        gone, self._import_window = self._import_window, None

        if gone is not None:
            gone.setParent(None)
            gone.deleteLater()

    def _stash_current(self, why: str) -> None:
        """Keep unsaved work before something replaces it."""
        if self.dirty and self.doc.lines:
            backups.stash(self.doc, self._song_name(), why)

    def new_doc(self) -> None:
        if not self.collab.may_replace("an empty lyric"):
            return

        self._stash_current("replaced")

        self._new_song(M.Doc(), None)
        self.refresh()
        self.stack.setCurrentIndex(0)

    def open_lyric(self, path: str) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open lyric", "",
                "Lyrics (" + " ".join("*" + e for e in F.READS)
                + ");;All files (*)")

        if not path:
            return

        doc, said = read_lyric(path)

        if doc is None:
            self.say(said)
            return

        if not self.collab.may_replace(pathlib.Path(path).name):
            return

        self.ask_inline_adlibs(doc)

        cut = ops.cut_hyphens(doc.lines, timed=True) if ops.hyphens_on() else 0

        if cut:
            said += f" — {cut} hyphenated word{'s' if cut != 1 else ''} split"

        self._stash_current("replaced")

        # Mild Lyrics hands a song over as a copy in its cache (home_page.
        # time_in_editor); keeping that as the file sent every Ctrl+S there.
        # Opened, but not saved to: the first Save asks, in lyrics/made/.
        self._new_song(doc, None if saves.in_cache(path) else pathlib.Path(path))

        self.dirty = bool(cut)          # what is open is no longer the file

        said += self._check_language()
        self.refresh()
        self.show_editor()
        self.say(said)
        self._settle_heap_soon()

    def _settle_heap_soon(self) -> None:
        """Once a song is in and drawn: everything the program holds by then
        is set aside from the garbage collector's full passes, which walked
        the whole song (27ms at 5000 lines) in the middle of tapping."""
        QTimer.singleShot(300, _settle_heap)

    @staticmethod
    def _flash(btn) -> None:
        """Show a button pressed for a moment when its key did the work.

        Ctrl+S saved without a flicker anywhere, so a save by key looked no
        different from a key that did nothing. A click already shows itself.
        """
        if btn is None or btn.isDown() or not btn.isVisible():
            return

        btn.setDown(True)
        QTimer.singleShot(150, lambda: btn.setDown(False))

    def save(self, ask: bool = False) -> bool:
        """Write the TTML. Returns whether anything reached the disk: closing
        the window goes on only if it did."""
        self._flash(getattr(self, "save_btn", None))
        if ask or self.path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Save TTML",
                                                  self._suggest(), "TTML (*.ttml)")

            if not path:
                self.say("not saved — no file chosen")
                return False

            self.path = pathlib.Path(path)
        elif not self._same_song(self.path):
            other = self._names(self.path) or self.path.name
            box = _freed(QMessageBox(self))

            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("That file holds a different song")
            box.setText(f"{self.path.name} currently holds {other}.\n\n"
                        f"Save this lyric over it?")

            over = box.addButton(QMessageBox.StandardButton.Save)
            new = box.addButton("Save as…", QMessageBox.ButtonRole.AcceptRole)

            box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
            box.exec()
            if box.clickedButton() is new:
                return self.save(ask=True)

            if box.clickedButton() is not over:
                self.say("not saved — nothing was overwritten")
                return False

        backups.keep_copy(self.path)
        try:
            files.write_text(self.path, self.ttml_out() + "\n")
        except Exception as exc:                        # noqa: BLE001
            self.say(f"could not save — {exc}")
            return False

        self.dirty = False

        self.refresh()
        self.say(f"saved {self.path}")
        return True

    def ttml_out(self) -> str:
        """The TTML Save writes: as it always was, or on one line, with
        brackets around the ad-libs and/or without the readings, as the
        Saving settings say -- see lyric_formats.ttml."""
        cfg = K.config()
        body = M.to_body(self.doc, bool(cfg.get("save_roman", True)))

        return F.ttml(body, bool(cfg.get("save_compact", False)),
                      bool(cfg.get("save_parens", False)))

    def _save_items(self) -> list:
        """The ▾ beside Save."""

        def switch(label: str, key: str, default: bool, tip: str = "") -> dict:
            def on() -> bool:
                return bool(K.config().get(key, default))

            return {"label": label, "toggle": on, "tip": tip,
                    "fn": lambda: K.remember(**{key: not on()})}

        return [
            {"label": "Save as…", "fn": lambda: self.save(ask=True), "tip": ""},
            None,
            {"label": "Save a copy as", "key": "▸", "sub": self._format_items,
             "tip": "LRC, ASS, KRC, QRC, YRC, LYS, SRT or plain text."},
            None,
            switch("TTML on one line", "save_compact", False),
            switch("Brackets around ad-libs", "save_parens", False,
                   "Like Apple's files: “(oh yeah)”."),
            switch("Save romanisation", "save_roman", True),
        ]

    def _format_items(self) -> list:
        """The second dropdown: a copy in each of the other formats."""
        return [{"label": f"{label}…", "key": ext, "tip": what,
                 "fn": lambda k=key: self.export(k)}
                for key, label, ext, what in F.FORMATS]

    def _pop(self, items: list) -> None:
        """A save menu under the split button where it is on screen, else
        under the mouse (the classic ribbon)."""
        from PyQt6.QtGui import QCursor

        btn = getattr(self, "save_btn", None)
        menu = G.rich_menu(self, items, 420)

        if btn is not None and btn.isVisible():
            at = btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, T.px(8))
            more = self.save_more

            more.setDown(True)
            menu.exec(at)
            more.setDown(False)
        else:
            menu.exec(QCursor.pos())

    def save_menu(self) -> None:
        """The same menu, from the classic ribbon."""
        self._pop(self._save_items())

    def export(self, fmt: str) -> bool:
        """Save a copy of the lyric in another format. The TTML stays the file
        being worked on: a copy in a format that cannot hold everything the
        TTML does is not somewhere to go on saving to."""
        label, ext = F.LABEL[fmt], F.SUFFIX[fmt]
        start = pathlib.Path(str(self.path) if self.path else self._suggest())
        path, _ = QFileDialog.getSaveFileName(
            self, f"Save a copy as {label}", str(start.with_suffix(ext)),
            f"{label} (*{ext});;All files (*)")

        if not path:
            self.say("not saved — no file chosen")
            return False

        target = pathlib.Path(path)

        if not target.suffix:
            target = target.with_suffix(ext)

        try:
            data, said = F.write(M.to_body(self.doc), fmt,
                                 parens=bool(K.config().get("save_parens", False)))

            if self.doc.lines and said["lines"] >= len(self.doc.lines):
                # An empty file is not a copy of anything.
                self.say(f"not saved — no line has times yet, and {label} "
                         f"has no place for words without them")
                return False

            if isinstance(data, bytes):
                files.write_whole(target, data)
            else:
                files.write_text(target, data)
        except Exception as exc:                        # noqa: BLE001
            self.say(f"could not save the {label} — {exc}")
            return False

        gone = F.left_out(said)

        self.say(f"saved a {label} copy to {target}"
                 + (f" — {gone} left out: {label} has no place for "
                    f"words without times" if gone else ""))
        return True

    def _names(self, path: pathlib.Path) -> str:
        """What a file on disk says it holds, for saying so out loud."""
        try:
            doc = M.from_ttml(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return ""

        if doc is None or not doc.lines:
            return ""

        who = " — ".join(x for x in (str(doc.meta.get("Artist") or ""),
                                     str(doc.meta.get("Title") or "")) if x)

        return who or f"“{doc.lines[0].text()[:40]}…”"

    def _same_song(self, path: pathlib.Path) -> bool:
        """Whether the file at `path` holds what is open here.

        By the words, not by the metadata: a document fetched from one source
        and a file saved from another often disagree about the title while
        being the same song, and the words never do.
        """
        if not path.exists():
            return True

        try:
            doc = M.from_ttml(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return True

        if doc is None or not doc.lines or not self.doc.lines:
            return True

        def head(d):
            return [ln.text().strip().lower() for ln in d.lines
                    if ln.text().strip()][:6]

        theirs, ours = head(doc), head(self.doc)

        if not theirs or not ours:
            return True

        shared = len(set(theirs) & set(ours))

        return shared >= max(1, min(len(theirs), len(ours)) // 2)

    def _song_name(self) -> str:
        who = " - ".join(x for x in (str(self.doc.meta.get("Artist") or ""),
                                     str(self.doc.meta.get("Title") or "")) if x)

        return (who or (self.path.stem if self.path else "")
                or f"{self.player.artist()} - {self.player.title()}".strip(" -")
                or "untitled")

    def _autosave(self) -> None:
        if not self.dirty or not self.doc.lines:
            return

        # Any change at all: a re-timed syllable or a corrected word moves
        # neither how many lines there are nor how many are timed.
        stamp = (self._song_gen, M.rev(), repr(self.doc.meta))

        if stamp == getattr(self, "_saved_stamp", None):
            return

        self._saved_stamp = stamp

        # On a thread: a long song's TTML took 25-50 ms of the window's time.
        threading.Thread(
            target=backups.stash, daemon=True, name="editor-autosave",
            args=(M.snapshot(self.doc), self._song_name(), "working")).start()

    def recover_dialogue(self) -> None:
        """Everything the editor has kept, and a way back to any of it."""
        from PyQt6.QtWidgets import QComboBox, QListWidget, QListWidgetItem

        got = backups.entries()
        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Recover")
        dlg.resize(820, 520)

        box = QVBoxLayout(dlg)
        head = QLabel(f"Kept for two weeks in {backups.home()}.")

        head.setProperty("hint", "1")
        head.setWordWrap(True)
        box.addWidget(head)

        songs: dict[str, list[dict]] = {}

        for e in got:                       # newest first, so songs are too
            songs.setdefault(e["name"], []).append(e)

        picker = QComboBox()

        for name, rows in songs.items():
            picker.addItem(f"{name}  ({len(rows)})", name)

        if songs:
            box.addWidget(picker)

        listing = QListWidget()

        listing.setFont(T.font(12, 500, mono=True))

        def fill() -> None:
            listing.clear()
            for e in songs.get(picker.currentData(), []):
                when = time.strftime("%d %b %H:%M:%S",
                                     time.localtime(e["when"]))
                it = QListWidgetItem(
                    f"{when}  {e['why']:<9} {e['lines']:>3} lines, "
                    f"{e['timed']:>3} timed   {e['first']}")

                it.setData(Qt.ItemDataRole.UserRole, str(e["path"]))
                listing.addItem(it)

            if listing.count():
                listing.setCurrentRow(0)

        picker.currentIndexChanged.connect(lambda _i: fill())
        fill()
        box.addWidget(listing, 1)
        if not got:
            box.addWidget(QLabel("Nothing kept yet."))

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                               | QDialogButtonBox.StandardButton.Cancel)
        open_btn = btn.button(QDialogButtonBox.StandardButton.Open)

        open_btn.setText("Open this copy")
        open_btn.setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        it = listing.currentItem()

        if it is None:
            return

        doc, said = read_lyric(str(it.data(Qt.ItemDataRole.UserRole)))

        if doc is None:
            self.say(said)
            return

        self.take_doc(doc, f"recovered — {said}", False, cut=False)

    def _suggest(self) -> str:
        name = " - ".join(x for x in (str(self.doc.meta.get("Artist") or ""),
                                      str(self.doc.meta.get("Title") or "")) if x)
        name = name or (f"{self.player.artist()} - {self.player.title()}".strip(" -")
                        or "lyrics")
        safe = "".join(c for c in name if c not in '/\\:*?"<>|').strip()

        return str(saves.from_editor() / f"{safe}.ttml")
