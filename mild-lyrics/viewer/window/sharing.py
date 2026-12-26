"""Settings shared as text, listening along, and Last.fm."""

from __future__ import annotations

import math
import re

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout,
)

from online import listen_along as LN
from ..config import OLD_VALUES
from ..menu_tables import MENU_SECTIONS, SHARE_OLD_LABELS, SHARE_SECTIONS, SHARE_SKIP
from ..pictures import parse_colour


class Sharing:
    """Settings shared as text, listening along, and Last.fm."""

    @staticmethod
    def share_rows() -> dict:
        """The menu rows settings text carries, by label, grouped by section."""
        return {name: {label: (key, kind, spec) for label, key, kind, spec in rows
                       if key not in SHARE_SKIP
                       and kind not in ("action", "preset")}
                for name, rows in MENU_SECTIONS if name in SHARE_SECTIONS}

    def share_text(self, key: str, kind: str) -> str:
        """One setting's value as it is written in shared settings."""
        v = self.menu_get(key)

        if kind == "bool":
            return "on" if v else "off"

        if kind == "num":
            return f"{v:g}"

        return str(v)

    def share_pick(self, title: str, note: str, rows: dict,
                   ok: str) -> set | None:
        """Let them untick what they want left out. The keys kept, or None.

        `rows` is {section: [(key, shown), ...]}. Every row starts ticked, and
        a section's own box ticks or clears all of its rows at once.
        """
        dlg = QDialog(self)

        dlg.setWindowTitle(title)

        lay = QVBoxLayout(dlg)
        lab = QLabel(note)

        lab.setWordWrap(True)
        lay.addWidget(lab)

        tree = QTreeWidget()

        tree.setHeaderHidden(True)

        on = Qt.CheckState.Checked

        for name, items in rows.items():
            top = QTreeWidgetItem(tree, [name])

            top.setFlags(top.flags() | Qt.ItemFlag.ItemIsUserCheckable
                         | Qt.ItemFlag.ItemIsAutoTristate)
            for key, shown in items:
                it = QTreeWidgetItem(top, [shown])

                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setData(0, Qt.ItemDataRole.UserRole, key)
                it.setCheckState(0, on)

            top.setExpanded(True)

        lay.addWidget(tree)

        btns = QHBoxLayout()

        btns.addStretch(1)

        cancel, go = QPushButton("Cancel"), QPushButton(ok)

        go.setDefault(True)
        cancel.clicked.connect(dlg.reject)
        go.clicked.connect(dlg.accept)
        btns.addWidget(cancel)
        btns.addWidget(go)
        lay.addLayout(btns)
        dlg.resize(440, 520)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None

        kept = set()

        for i in range(tree.topLevelItemCount()):
            top = tree.topLevelItem(i)

            for j in range(top.childCount()):
                it = top.child(j)

                if it.checkState(0) == on:
                    kept.add(it.data(0, Qt.ItemDataRole.UserRole))

        return kept

    def share_copy(self) -> None:
        """Put this window's look on the clipboard as one line of text.

        "[Text] Renderer: amll; Alignment: left; [Motion] Word pop: 1; ..."
        -- the menu's own section names and labels, so it reads in a chat and
        can be trimmed by hand. What goes in is picked first.
        """
        rows = {name: [(key, f"{label}: {self.share_text(key, kind)}")
                       for label, (key, kind, _spec) in sect.items()]
                for name, sect in self.share_rows().items()}

        self.pick_settings("Copy settings",
                           "Untick anything you want to leave out.", rows,
                           "Copy", self._share_copy_kept)

    def _share_copy_kept(self, kept: set) -> None:
        if not kept:
            self.toast("nothing ticked — nothing copied")
            return

        parts = []

        for name, sect in self.share_rows().items():
            got = [f"{label}: {self.share_text(key, kind)}"
                   for label, (key, kind, _spec) in sect.items() if key in kept]

            if got:
                parts.append(f"[{name}] " + "; ".join(got))

        QApplication.clipboard().setText("; ".join(parts))
        self.toast(f"settings copied — {len(kept)} settings")

    def share_read(self, text: str) -> dict | None:
        """Pasted settings text as the settings it can safely set, validated
        and clamped, or None."""
        rows = {label.casefold(): row for sect in self.share_rows().values()
                for label, row in sect.items()}

        for old, now in SHARE_OLD_LABELS.items():
            if now.casefold() in rows:
                rows.setdefault(old, rows[now.casefold()])

        text = re.sub(r"\[[^\]\n]*\]", ";", (text or "")[:20000])
        out = {}

        for piece in re.split(r"[;\n]", text):
            label, sep, v = piece.partition(":")
            row = rows.get(label.strip().casefold())

            if not sep or row is None:
                continue

            key, kind, spec = row
            v = v.strip()

            if kind == "bool" and v.casefold() in ("on", "off"):
                out[key] = v.casefold() == "on"
            elif kind == "choice":
                v = OLD_VALUES.get(v.casefold(), v)
                pick = next((c for c in spec if c.casefold() == v.casefold()),
                            None)

                if pick is None and key == "duet_colour":
                    pick = ("white" if v.casefold() == "off"
                            else v if parse_colour(v, None) else None)

                if pick is not None:
                    out[key] = pick
            elif kind == "num":
                try:
                    f = float(v)
                except ValueError:
                    continue

                if math.isfinite(f):
                    lo, hi, step, _fmt = spec
                    f = min(hi, max(lo, f))
                    out[key] = int(round(f)) if isinstance(step, int) else f
            elif kind == "text" and len(v) <= 200:
                out[key] = v

        return out or None

    def share_paste(self) -> None:
        """Take somebody's settings from the clipboard, only the ones picked."""
        vals = self.share_read(QApplication.clipboard().text())

        if not vals:
            self.toast("no settings on the clipboard")
            return

        self.take_settings(vals, "Paste settings")

    # -------------------------------------------------------- listen along
    def listen_share(self) -> None:
        if not self.agreed("server", self.listen_share):
            return

        self.listen.share(QApplication.clipboard())

    def listen_join(self, text: str | None = None) -> None:
        """Join at once when a link brought `text` (the click was the yes);
        from the menu, ask, with the clipboard's invite filled in."""
        if not self.agreed("server", lambda: self.listen_join(text)):
            return

        if text is not None:
            self.show_menu = False

            if self.isMinimized():
                self.showNormal()

            self.raise_()
            self.activateWindow()
            if self.listen.left_before(text):
                # a browser reopening the Discord button's page brings an old link back
                said = "You stopped listening along with this invite before."

                if self.classic():
                    if self.ask_yes("Listen along again?", said):
                        self.listen.join(text)

                    return

                self.ask({"title": "Listen along again?", "body": [said],
                          "yes": "Listen", "ok": lambda _d: self.listen.join(text)})
                return

            self.listen.join(text)
            return

        found = LN.read_invite(QApplication.clipboard().text())
        have = f"ml-listen:{LN.code_of(found)}" if found else ""

        if not self.classic():
            self.ask({"title": "Listen along",
                      "body": ["Paste the invite you were sent. Their songs "
                               "play in your Spotify, in step with theirs."],
                      "input": have, "ph": "ml-listen:…", "yes": "Listen",
                      "need": True, "ok": lambda d: self.listen.join(d["input"])})
            return

        text, ok = self.ask_text("Listen along", "Invite:", have)

        if ok:
            self.listen.join(text)

    def listen_stop(self) -> None:
        if self.listen.role:
            self.listen.stop(by_hand=True)

    VOICE_BODY = "Everyone in voice will hear you when you speak."

    def voice_ask(self, title: str, then) -> None:
        """The permission pop-up before voice chat: a name, and whether the
        microphone may be used. `then(mic, name)` only on a yes."""
        if self.dlg is not None:                   # another question is up: ask after it
            QTimer.singleShot(1500, lambda: self.voice_ask(title, then))
            return

        def yes(mic: bool, name: str) -> None:
            self.voice_name = " ".join(str(name or "").split())[:32]
            why = then(mic, self.voice_name)

            if why:
                self.toast(f"voice chat: {why}")

        if not self.classic():
            self.ask({"title": title, "body": [self.VOICE_BODY],
                      "input": self.voice_name, "ph": "your name in voice chat",
                      "pick": [("Microphone", [("mic", "Use my microphone", "others hear me")])],
                      "yes": "Join voice chat", "no": "Not now",
                      "ok": lambda d: yes(bool(d["ticked"].get("mic")), d.get("input", ""))})

            self.dlg["ticked"]["mic"] = False     # never on unless ticked here

            return

        box = QMessageBox(self)

        box.setWindowTitle("Voice chat")
        box.setText(title)
        box.setInformativeText(self.VOICE_BODY)

        mic = box.addButton("Join with microphone", QMessageBox.ButtonRole.AcceptRole)
        ear = box.addButton("Listen only", QMessageBox.ButtonRole.ActionRole)

        box.addButton("Not now", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(ear)
        box.exec()
        if box.clickedButton() in (mic, ear):
            yes(box.clickedButton() is mic, self.voice_name)

    def listen_voice(self) -> None:
        lv = self.listen.voice

        if lv.v is not None:
            lv.leave()
        elif self.listen.role == "host":
            self.voice_ask("Start voice chat with your listeners?", lv.start)
        elif self.listen.role == "hear" and lv.offered:
            room = lv.offered

            self.voice_ask("Join the sharer's voice chat?",
                           lambda mic, name: lv.join(room, mic, name))
        else:
            self.toast("voice chat goes with listen along — share or listen first")

    def listen_mic(self) -> None:
        v = self.listen.voice.v

        if v is None:
            return

        if v.mic:
            v.set_mic(False)
            self.toast("microphone muted")
            return

        if v.mic_ok:                               # allowed once already, this time in voice
            v.set_mic(True)
            self.toast("microphone on")
            return

        if not self.classic():
            self.ask({"title": "Turn your microphone on?",
                      "body": ["Everyone in voice will hear you while you speak."],
                      "yes": "Turn it on", "no": "Keep it off",
                      "ok": lambda _d: v.set_mic(True)})
            return

        if self.ask_yes("Voice chat", "Turn your microphone on? Everyone in voice "
                        "will hear you while you speak."):
            v.set_mic(True)

    # ------------------------------------------------------------- last.fm
    def lastfm_account(self) -> None:
        self.lastfm.account()

    def _lastfm_changed(self) -> None:
        self._dr_rev += 1                   # see _paint_drawer
        self.update()
