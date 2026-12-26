"""Lines claimed, asked for, given and answered."""

from __future__ import annotations

from PyQt6.QtWidgets import QApplication

from .. import ops
from .common import _and, _lines, ASKS_EACH


class Claims:
    """Lines claimed, asked for, given and answered."""

    # ------------------------------------------------------------ claims
    def _picked(self) -> list[str]:
        """The selected lines, with the cursor's; none once it has let go."""
        doc, L = self.ed.doc, self.ed.list
        rows = {line for line, _v in L.selection} | (
            set() if L.loose else {L.cursor[0]})

        return [doc.lines[i].uid for i in sorted(rows)
                if 0 <= i < len(doc.lines)]

    def claim_selection(self) -> str:
        if not self.active():
            return ""

        return self._claim(self._picked()) if self._picked() \
            else "no line is selected"

    def release_selection(self) -> str:
        if not self.active():
            return ""

        claimed, me = self.claimed(), self.me()
        mine = [u for u in self._picked() if claimed.get(u) == me]

        return self._release(mine) if mine \
            else "you have not claimed any of the selected lines"

    def claim_part(self) -> str:
        """The whole of the grouped run the cursor is in -- every place it
        is sung, since a chorus timed once is timed everywhere."""
        if not self.active():
            return ""

        doc, i = self.ed.doc, self.ed.list.cursor[0]
        runs = ops.part_runs(doc)
        mine = next((r for r in runs if r[1] <= i < r[1] + r[2]), None)

        if mine is None:
            return "the cursor is not in a grouped part (Lines → Group)"

        rows = [line for r in runs if r[0] == mine[0]
                for line in range(r[1], r[1] + r[2])]

        return self._claim([doc.lines[k].uid for k in rows])

    def _claim(self, uids: list) -> str:
        if self._away():
            return self._away()

        owner = self.owner()
        taken = [u for u in uids if owner.get(u, self.me()) != self.me()]

        if self.session.role == "host":
            self.session.claim(0, uids)
        else:
            self.session.claim(uids)

        self._flush()
        self._paint()

        n = len(uids) - len(taken)

        return (f"claimed {n} line{'s' * (n != 1)}"
                + (f" — {len(taken)} already someone else's" if taken else ""))

    def _release(self, uids: list | None) -> str:
        """Let go of these claims (None: all of them)."""
        if self._away():
            return self._away()

        if self.session.role == "host":
            self.session.release(0, uids)
        else:
            self.session.release(uids)

        self._flush()
        self._paint()
        return "let go of " + ("everything you had claimed" if uids is None
                               else _lines(len(uids)))

    def release(self) -> str:
        return self._release(None) if self.active() else ""

    def follow_next(self) -> str:
        """The next person round, then nobody: what the Follow key does."""
        if not self.active():
            return ""

        round_ = [p for p in sorted(self.session.peers) if p != self.me()]

        if not round_:
            return "nobody else is here"

        at = round_.index(self.following) + 1 if self.following in round_ else 0

        if at >= len(round_):
            self.follow(None)
            return "not following anybody"

        self.follow(round_[at])
        return f"following {self.session.peers[round_[at]]['n']}"

    # ------------------------------------------- asking, giving, answering
    def ask_for(self, uids: list) -> str:
        """Ask whoever holds these lines for them; free ones are ours."""
        s, own, me = self.session, self.owner(), self.me()
        names = s.names()
        who = sorted({own[u] for u in uids if own.get(u, me) != me})

        if s.role == "host":
            s.ask(0, uids)

            why = ""
        else:
            why = self._away() or s.ask(uids)

        self._flush()
        self._paint()
        return why or (f"asked {_and([names.get(p, 'them') for p in who])} "
                       f"for {self._said_lines(uids)}" if who else "")

    def give(self, pid: int, uids: list) -> str:
        """Lines we hold (or that are free) become theirs."""
        s = self.session

        if s.role == "host":
            return self._gave(pid, uids, s.assign(pid, uids))

        owner, me = self.owner(), self.me()
        ours = [u for u in uids if owner.get(u, me) == me]
        why = self._away()

        if not why and [u for u in ours if u not in owner]:
            s.claim(ours)

        why = why or s.reply(pid, ours, True)

        if why:
            return why

        return self._gave(pid, uids, [u for u in uids if u not in ours])

    def _gave(self, pid: int, uids: list, taken: list) -> str:
        self._flush()
        self._paint()

        name = self.session.peers.get(pid, {}).get("n", "them")

        return (f"gave {name} {_lines(len(uids) - len(taken))}"
                + (f" — {len(taken)} held by someone else" if taken else ""))

    def _said_lines(self, uids: list | None) -> str:
        at = {ln.uid: i + 1 for i, ln in enumerate(self.ed.doc.lines)}
        nums = sorted(at[u] for u in uids or [] if u in at)

        if not nums:
            return "that line"

        if len(nums) == 1:
            return f"line {nums[0]}"

        if nums[-1] - nums[0] == len(nums) - 1:
            return f"lines {nums[0]}–{nums[-1]}"

        return f"{len(nums)} lines"

    def _told(self, t: dict) -> None:
        """Somebody asks for something, or answers what we asked."""
        s = self.session
        name, uids = s.names().get(t["by"], "someone"), t["u"]

        if t["k"] == "ask":
            ask = {"by": t["by"], "u": uids}

            if ask in self.asks:
                return

            theirs = [a for a in self.asks if a["by"] == t["by"]]

            if len(theirs) >= ASKS_EACH:
                self.asks.remove(theirs[0])

            self.asks.append(ask)
            self.ed.notify(self.ask_text(ask), hold=True)
            if QApplication.activeWindow() is None:
                QApplication.alert(self.ed.window())

            self._paint()
        elif uids is None:
            if not t["ok"]:
                self.ed.notify(f"{name} would rather everyone kept editing")
        elif t["ok"]:
            self.ed.notify(f"{name} gave you {self._said_lines(uids)}")
        else:
            self.ed.notify(f"{name} is keeping {self._said_lines(uids)}")

    def ask_text(self, ask: dict) -> str:
        name = self.session.names().get(ask["by"], "someone")

        return (f"{name} asks to edit everything" if ask["u"] is None
                else f"{name} asks for {self._said_lines(ask['u'])}")

    def answer(self, ask: dict, yes: bool) -> None:
        if ask not in self.asks or not self.active():
            return

        self.asks.remove(ask)

        s, by, uids = self.session, ask["by"], ask["u"]
        why = ""

        if uids is None:
            why = s.answer_all(by, yes)
        elif s.role == "host":
            s.reply(0, by, uids, yes)
        else:
            why = self._away() or s.reply(by, uids, yes)

        self._flush()
        self._paint()
        if why:
            self.ed.notify(why)

    def _settle_asks(self, peers: dict) -> None:
        """Forget what nobody waits for any more: they left, or the lines
        are not ours to give."""
        if not self.asks:
            return

        ours = {k.split("/")[0] for k, pid in self.owner().items()
                if pid == self.me()}
        self.asks = [a for a in self.asks if a["by"] in peers and (
            self.solo() != a["by"] if a["u"] is None
            else self.solo() is not None or ours & set(a["u"]))]

    # -- one person at everything
    def edit_everything(self, pid: int | None = None) -> str:
        """The whole lyric to one person: ours for the taking as the host,
        and theirs to give; a joiner asks for it."""
        if not self.active():
            return ""

        s = self.session

        if s.role != "host":
            why = self._away() or s.ask(None)

            self._flush()
            return why or "asked the host to let you edit everything"

        if s.moving:
            return "the session is moving to a new host"

        why = s.set_solo(0 if pid is None else pid)

        self._flush()
        self._paint()
        return why

    def everything_done(self) -> None:
        """Back to everybody: by whoever has it, or by the host."""
        if not self.active():
            return

        if self.session.role == "host":
            self.session.set_solo(None)
        else:
            self.session.solo_done()

        self._flush()
        self._paint()

    def banner(self) -> tuple[str, list]:
        """What needs an answer or explains why nothing can be edited: the
        text, and its buttons as (label, function)."""
        if not self.active():
            return "", []

        s = self.session

        if self.asks:
            a = self.asks[0]

            return self.ask_text(a), [
                ("Let them" if a["u"] is None else "Give",
                 lambda: self.answer(a, True)),
                ("Not now" if a["u"] is None else "Keep",
                 lambda: self.answer(a, False))]

        if s.moving or self._moving is not None:
            return "Moving to a new host…", []

        if s.role == "member" and s.offline:
            return "Reconnecting — carry on, your edits are kept", []

        solo = self.solo()

        if solo is None:
            return "", []

        if solo == s.me:
            return "You are editing everything", [("Done", self.everything_done)]

        said = f"{s.names().get(solo, 'Someone')} is editing everything"

        return said, ([("Take back", self.everything_done)]
                      if s.role == "host" else [])

    def set_role(self, pid: int, watch: bool) -> None:
        if self.session is None or self.session.role != "host":
            return

        self.session.set_role(pid, watch)
        self._flush()
        self._paint()
