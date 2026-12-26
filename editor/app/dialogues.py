"""Song info, versions, writers, plain text and the caches."""

from __future__ import annotations

import bisect

from PyQt6 import sip
from PyQt6.QtCore import Qt, QThread
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from .. import model as M, ops, song_parts as SP, sources
from ..widgets import dashes
from .common import _confirm, _fit_screen, _freed, _rows_scroller, Work


class Dialogues:
    """Song info, versions, writers, plain text and the caches."""

    # ------------------------------------------------------------- dialogues
    def info_dialogue(self) -> None:
        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Song info")
        dlg.resize(520, 240)

        box = QVBoxLayout(dlg)
        grid = QGridLayout()
        fields = {}

        for r, (key, label) in enumerate((("Title", "Title"), ("Artist", "Artist"),
                                          ("SongWriters", "Songwriters"),
                                          ("LanguageISO2", "Language"))):
            grid.addWidget(QLabel(label), r, 0)

            ed = QLineEdit()
            got = (M.language(self.doc) if key == "LanguageISO2"
                   else self.doc.meta.get(key))

            ed.setText(", ".join(str(x) for x in got) if isinstance(got, list)
                       else str(got or ""))
            grid.addWidget(ed, r, 1)

            fields[key] = ed

        fields["SongWriters"].setToolTip("Comma separated.")
        fields["LanguageISO2"].setToolTip(
            "A code, like en or nl. Left empty, it is read from the words.")
        box.addLayout(grid)

        row = QHBoxLayout()
        look = QPushButton("Look up songwriters")

        look.setToolTip("Stage names, from Genius (or Apple Music).")
        look.clicked.connect(lambda: self.fetch_writers(fields["SongWriters"]))
        row.addWidget(look)

        legal = QPushButton("…as Apple credits them")

        legal.setToolTip("Legal names, from Apple Music's publishing "
                         "credits.")
        legal.clicked.connect(
            lambda: self.fetch_writers(fields["SongWriters"], apple=True))
        row.addWidget(legal)

        take = QPushButton("Title and artist from the player")

        take.clicked.connect(lambda: (fields["Title"].setText(self.player.title()),
                                      fields["Artist"].setText(self.player.artist())))
        row.addWidget(take)
        box.addLayout(row)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)

        btn.button(QDialogButtonBox.StandardButton.Ok).setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        self.push_undo()
        for key, ed in fields.items():
            text = ed.text().strip()

            if key == "SongWriters":
                names = [w.strip() for w in text.split(",") if w.strip()]

                if names:
                    self.doc.meta["SongWriters"] = names
                else:
                    self.doc.meta.pop("SongWriters", None)
            elif key == "LanguageISO2":
                for both in ("LanguageISO2", "Language"):
                    if text:
                        self.doc.meta[both] = text
                    else:
                        self.doc.meta.pop(both, None)
            elif text:
                self.doc.meta[key] = text
            else:
                self.doc.meta.pop(key, None)

        self.do("song info saved", structural=False)

    def versions_dialogue(self) -> None:
        """Every Spotify copy of the song, with their ids to copy (versions_ui)."""
        from ..versions.versions_ui import VersionsDialog

        VersionsDialog(self).exec()

    def fetch_writers(self, field: QLineEdit, apple: bool = False) -> None:
        from viewer.config import load_token

        token = load_token()
        meta = {"title": str(self.doc.meta.get("Title") or self.player.title()),
                "artist": str(self.doc.meta.get("Artist") or self.player.artist()),
                "length": self.player.duration()}

        pre = getattr(self, "_apple_writers", None)

        if apple and pre and pre[0] == self._song_gen:
            names, who = pre[1]

            field.setText(", ".join(names))
            self.say(f"{len(names)} songwriter(s) from {who}")
            return

        def job(say):
            say("looking up the credits…")
            if apple:
                return sources.apple_writers(meta)

            return sources.songwriters(meta, token, self.song_id)

        def got(res, err):
            if sip.isdeleted(field):
                return                  # Song info was closed meanwhile

            if err or not res or not res[0]:
                self.say(f"nobody found{' — ' + err if err else ''}")
                return

            names, who = res

            field.setText(", ".join(names))
            self.say(f"{len(names)} songwriter(s) from {who}")

        self.run(job, got)

    def text_dialogue(self) -> None:
        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Edit as text")
        dlg.resize(720, 640)

        box = QVBoxLayout(dlg)
        hint = QLabel("<b>&gt;</b> = duet voice   ·   <b>(brackets)</b> = "
                      "backing vocals   ·   <b>[Verse]</b> = song part")

        hint.setWordWrap(True)
        hint.setProperty("hint", "1")
        box.addWidget(hint)

        ed = dashes.watch(QPlainTextEdit(SP.as_text(self.doc)))

        ed.setFont(QFont("monospace", 11))
        box.addWidget(ed, 1)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)

        btn.button(QDialogButtonBox.StandardButton.Ok).setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.apply_text(ed.toPlainText())

    def apply_text(self, text: str) -> None:
        """Take edited text back into the document row by row: unchanged rows
        kept as they were, changed ones re-read with each word's old times."""
        from difflib import SequenceMatcher

        def key(row: str) -> str:
            return " ".join(row.split())

        old = [key(M.text_row(ln)) for ln in self.doc.lines]
        rows, starts = SP.rows_of(self.doc, text)
        new = [key(r) for r in rows]

        if old == new and starts == SP.named_rows(self.doc):
            self.say("nothing changed")
            return

        self.push_undo()

        out, kept = [], 0
        came = []                       # the row each line of `out` came from

        for tag, i1, i2, j1, j2 in SequenceMatcher(
                None, old, new, autojunk=False).get_opcodes():
            if tag == "equal":
                out.extend(self.doc.lines[i1:i2])
                came.extend(range(j1, j2))
                kept += i2 - i1
                continue

            was = self.doc.lines[i1:i2]
            pool = ops.time_pool(was)

            for n, row in enumerate(rows[j1:j2]):
                ln = M.parse_row(row)

                if ln is None:
                    continue

                ops.take_times(pool, ln, prefer=n)
                if ops.hyphens_on():
                    ops.cut_hyphens([ln])

                own = n < len(was) and not was[n].lead.syls

                if not ln.lead.syls and out and not own:
                    M.under(out[-1], ln.bg)
                else:
                    out.append(ln)
                    came.append(j1 + n)

        SP.take_names(out, {bisect.bisect_left(came, r): name
                            for r, name in starts.items()})

        self.doc.lines = out

        self.do(f"{len(out)} lines — {kept} unchanged")

    def detect(self, alternate: bool = False) -> None:
        self.push_undo()
        self.do(sources.detect_roles(self.doc, alternate))

    def b_swap_agents(self) -> None:
        """The selection, or the whole song when nothing is picked."""
        sel = self.selected()

        self.push_undo()
        self.do(ops.swap_agents(self.doc, sel or None))

    def run(self, job, done, lane: str = "main") -> bool:
        """An errand on a thread, one per `lane` ("audio", "lyrics", "main");
        returns whether it started. The lane is freed before `done` runs."""
        if lane in self._lanes:
            self.say("still busy with the last one")
            return False

        thread = QThread(self)
        worker = Work(job)

        worker.moveToThread(thread)
        worker.said.connect(self.say)
        thread.started.connect(worker.run)

        held = (thread, worker)
        self._lanes[lane] = held

        self._jobs.append(held)

        def finish(res, err):
            if self._lanes.get(lane) is held:
                del self._lanes[lane]

            thread.quit()
            done(res, err)

        def gone():
            if held in self._jobs:
                self._jobs.remove(held)

        worker.done.connect(finish)
        thread.finished.connect(gone)
        thread.finished.connect(thread.deleteLater)
        thread.start()
        return True

    def run_quiet(self, job, done) -> bool:
        """A silent background chore on a slot of its own; returns whether it
        started."""
        if self._chore is not None:
            return False

        thread, worker = QThread(self), Work(job)
        self._chore, self._chore_worker = thread, worker

        worker.moveToThread(thread)
        thread.started.connect(worker.run)

        def finish(res, err):
            thread.quit()
            done(res, err)

        def gone():
            self._chore = self._chore_worker = None

        worker.done.connect(finish)
        thread.finished.connect(gone)
        thread.finished.connect(thread.deleteLater)
        thread.start()
        return True

    # ---------------------------------------------------------------- storage
    def cache_dialogue(self) -> None:
        """Every cache, its size and a button to clear it; the `keep` ones
        warned about and left out of "clear everything"."""
        import caches

        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Storage")
        _fit_screen(dlg, 720, 520)

        box = QVBoxLayout(dlg)
        head = QLabel("")

        head.setProperty("hint", "1")
        head.setWordWrap(True)
        box.addWidget(head)

        page = QWidget()
        stack = QVBoxLayout(page)

        stack.setContentsMargins(0, 0, 0, 0)

        grid = QGridLayout()

        stack.addLayout(grid)
        stack.addStretch(1)
        box.addWidget(_rows_scroller(page), 1)

        def fill(got: dict) -> None:
            while grid.count():
                w = grid.takeAt(0).widget()

                if w is not None:
                    w.hide()
                    w.deleteLater()     # later: the button pressed is one of them

            rows = [r for r in got.values() if not r.get("training")]

            rows.sort(key=lambda r: -r["bytes"])
            for i, row in enumerate(rows):
                name = QLabel(row["label"] + ("  *" if row.get("keep") else ""))

                name.setToolTip(row["note"])
                grid.addWidget(name, i, 0)

                amount = QLabel(row["human"])

                amount.setAlignment(Qt.AlignmentFlag.AlignRight
                                    | Qt.AlignmentFlag.AlignVCenter)
                grid.addWidget(amount, i, 1)

                btn = QPushButton("Clear")

                btn.setEnabled(row["bytes"] > 0)
                btn.clicked.connect(
                    lambda _c=False, k=row["key"]: one(k))
                grid.addWidget(btn, i, 2)

            spare = sum(r["bytes"] for r in rows if not r.get("keep"))

            head.setText(
                f"{caches.cache_dir()}\n\n"
                f"{caches.human(sum(r['bytes'] for r in rows))} in total, "
                f"{caches.human(spare)} safe to clear. * = made on this "
                f"machine, cleared one at a time.")

        def one(key: str) -> None:
            row = caches.sizes().get(key) or {}

            if row.get("keep") and not _confirm(dlg, row):
                return

            walk(key)

        def walk(which: str | None = None) -> None:
            """The sizes counted on a thread, `which` cleared first ("*": all but the `keep` ones)."""

            def job(_said):
                why = ""

                if which == "*":
                    freed, said = caches.clear_all(include_kept=False)
                    why = f"{caches.human(freed)} freed" if said else "the caches were already empty"
                elif which:
                    _ok, _freed, why = caches.clear(which)

                return why, dict(caches.sizes(refresh=True))

            def done(got, err) -> None:
                why, rows = got or (err, None)

                if why:
                    self.say(why)

                if sip.isdeleted(dlg):
                    return

                page.setEnabled(True)
                allbtn.setEnabled(True)

                if rows is not None:
                    fill(rows)

            if not self.run(job, done, lane="storage"):
                self.say("still being cleared")
                return

            page.setEnabled(False)
            allbtn.setEnabled(False)
            head.setText("Clearing…" if which else "Counting…")

        bar = QHBoxLayout()
        creds = QPushButton("Forget credentials")

        creds.setToolTip("Your Genius access token and the saved Apple Music "
                         "key.")
        creds.clicked.connect(lambda: self._forget_creds(dlg))
        bar.addWidget(creds)
        bar.addStretch(1)

        allbtn = QPushButton("Clear everything safe")

        allbtn.clicked.connect(lambda: walk("*"))
        bar.addWidget(allbtn)

        done = QPushButton("Done")

        done.clicked.connect(dlg.accept)
        bar.addWidget(done)
        box.addLayout(bar)

        walk()
        dlg.exec()

    def _forget_creds(self, parent) -> None:
        import caches

        held = [c["label"] for c in caches.credentials() if c["present"]]

        if not held:
            self.say("nothing stored to forget")
            return

        if QMessageBox.question(
                parent, "Forget credentials",
                "Forget " + " and ".join(held) + "?\n\n"
                "The Apple key re-fetches itself. The Genius access token is yours "
                "and would have to be typed in again.") != \
                QMessageBox.StandardButton.Yes:
            return

        _n, said = caches.forget()

        self.say("; ".join(said))
