"""Notes on lines, and the chat."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication, QInputDialog

from .. import collab as C
from .common import _and


class Talk:
    """Notes on lines, and the chat."""

    # ------------------------------------------------------------ notes
    def notes(self) -> dict:
        return self.session.notes if self.session is not None else {}

    def add_note(self, line: int, text: str) -> str:
        if not self.active():
            return "not in a session"

        if self._away():
            return self._away()

        doc = self.ed.doc

        if not 0 <= line < len(doc.lines):
            return "no such line"

        try:
            if self.session.role == "host":
                self.session.note(0, doc.lines[line].uid, text)
            else:
                self.session.note(doc.lines[line].uid, text)
        except C.Bad as e:
            return str(e)

        self._flush()
        self._paint()
        return ""

    def remove_note(self, uid: str, i: int) -> None:
        if not self.active():
            return

        if self.session.role == "host":
            self.session.unnote(0, uid, i)
        else:
            self.session.unnote(uid, i)

        self._flush()
        self._paint()

    # ------------------------------------------------------------- chat
    def chat_log(self) -> list:
        return self.session.chat if self.session is not None else []

    def can_chat(self) -> str:
        """"" when chat works in this session, else why not."""
        if not self.active():
            return "not in a session"

        if self.session.role == "member" and "chat" not in self.session.host_can:
            return ("the host's editor is older and has no chat — they need "
                    "to update")

        return self._away()

    def send_chat(self, text: str) -> str:
        why = self.can_chat()

        if why:
            return why

        try:
            if self.session.role == "host":
                m = self.session.say(0, text)

                if m is not None:
                    self._chat_arrived([m])
            else:
                why = self.session.say(text)
        except C.Bad as e:
            return str(e)

        self._flush()
        return why

    def _chat_arrived(self, msgs: list) -> None:
        """New chat: onto the window, and a toast for what others said while
        it is not open -- chat nobody sees is not worth having. The text is
        never logged."""
        if self.panel:
            # One's own message is followed even when scrolled up.
            self.panel.show_chat(stick=any(m["by"] == self.me() for m in msgs))

        theirs = [m for m in msgs if m["by"] != self.me()]

        if not theirs or self._reading_chat():
            return

        for m in theirs:
            self.ed.notify(f"{m['n']}: {m['x'][:140]}", hold=True)

        if QApplication.activeWindow() is None:
            QApplication.alert(self.ed.window())

    def _reading_chat(self) -> bool:
        """Whether the chat is in front of whoever is at the keyboard."""
        d = self.panel

        return d is not None and d.isActiveWindow() and d.reading_chat()

    def _line_menu(self, menu, rows) -> None:
        """The line menu's own items, while in a session: whose these lines
        are, and what can be done about it."""
        if not self.active() or not rows:
            return

        s, doc, me = self.session, self.ed.doc, self.me()
        uids = [doc.lines[i].uid for i in rows]
        own, claimed, names = self.owner(), self.claimed(), s.names()
        others = sorted({pid for i in rows for pid in [self.holder(i)]
                         if pid is not None})
        free = [u for u in uids if own.get(u, me) == me]
        mine = [u for u in uids if claimed.get(u) == me]
        these = "this line" if len(rows) == 1 else f"these {len(rows)} lines"
        tell = self.ed.notify

        def act(where, label, fn):
            def go(_c=False):
                said = fn()

                if said:
                    tell(said)

            where.addAction(label.replace("&", "&&")).triggered.connect(go)

        menu.addSeparator()
        if not s.peers.get(me, {}).get("ro") and self.solo() is None:
            if len(mine) < len(free):
                act(menu, f"Claim {these}", lambda: self._claim(uids))

            if mine:
                act(menu, f"Let go of {these}", lambda: self._release(mine))

            who = [(pid, n) for pid, n in sorted(names.items()) if pid != me
                   and not s.peers[pid].get("ro")]

            if free and who:
                sub = menu.addMenu(f"Give {these} to")

                for pid, n in who:
                    act(sub, n, lambda p=pid: self.give(p, uids))

            if others:
                act(menu, f"Ask {_and([names.get(p, 'them') for p in others])}"
                    f" for {these}", lambda: self.ask_for(uids))

        line = rows[0]

        menu.addAction(f"Add a note to line {line + 1}…").triggered.connect(
            lambda _c=False, i=line: self.ask_note(i))

    def ask_note(self, line: int) -> None:
        text, ok = QInputDialog.getText(
            self.ed, "Note", f"A note on line {line + 1}, for everyone in "
            "the session:")

        if ok and text.strip():
            why = self.add_note(line, text)

            if why:
                self.ed.notify(f"no note — {why}")

    def _new_notes(self, uid: str) -> None:
        """Say so when somebody else leaves a note."""
        seen = self._seen_notes
        at = {ln.uid: i for i, ln in enumerate(self.ed.doc.lines)}

        for n in self.notes().get(uid, []):
            key = (uid, n["i"])

            if key in seen:
                continue

            seen.add(key)
            if n["by"] != self.me() and uid in at:
                self.ed.notify(f"{n['n']} left a note on line {at[uid] + 1}: "
                               f"{n['x'][:80]}")
