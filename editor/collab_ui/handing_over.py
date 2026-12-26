"""The session handed to another host, and the panel's own buttons."""

from __future__ import annotations

from PyQt6.QtCore import QTimer

from .. import collab as C, ops
from . import collab_panel as P
from .common import _guarded, _retire, _unwire, HANDOVER_WAIT, log


class HandingOver:
    """The session handed to another host, and the panel's own buttons."""

    # ------------------------------------------ handing the session over
    def hand_over(self, pid: int) -> str:
        """Host: make somebody else the host, so the session outlives this
        editor leaving. Everybody else moves across to them -- through here,
        since this is the only editor already talking to all of them."""
        s = self.session

        if s is None or s.role != "host" or self.net is None:
            return ""

        p = s.peers.get(pid)

        if not p:
            return ""

        if p.get("ro"):
            return f"{p['n']} can only watch — let them edit first"

        if self._handover:
            return "already handing the session over"

        self._handover = {"to": pid, "name": p["n"],
                          "others": [q for q in s.peers if q not in (0, pid)],
                          "moved": False}

        s.move(True)                    # nobody edits while it moves
        self._flush()
        self.net.send(pid, {"t": "become", "state": s.handover_state(pid)})
        log(f"handing the session to {p['n']}")
        QTimer.singleShot(int(HANDOVER_WAIT * 1000),
                          lambda h=self._handover: self._handover_late(h))
        return f"handing the session to {p['n']}…"

    def _handover_msg(self, cid: int, msg: dict) -> None:
        h = self._handover

        if not h:
            return

        kind = msg["t"]

        if kind == "moved" and cid == h["to"]:
            codes = msg.get("codes")

            if not isinstance(codes, dict) or msg.get("fail"):
                self._cancel_handover(C._plain(msg.get("fail"))
                                      or "they could not start hosting")
                return

            h["moved"] = True

            for q in h["others"]:
                code = codes.get(str(q))

                if isinstance(code, str) and 0 < len(code) <= 8192:
                    self.net.send(q, {"t": "move", "code": code,
                                      "host": h["name"]})

            if not h["others"]:
                self._finish_handover()
        elif kind == "moving" and cid in h["others"]:
            code = msg.get("code")

            if isinstance(code, str) and 0 < len(code) <= 8192:
                self.net.send(h["to"], {"t": "reply", "code": code})
        elif kind == "done" and cid == h["to"]:
            self._finish_handover()

    def _cancel_handover(self, why: str) -> None:
        h, self._handover = self._handover, None
        self._close_after = False

        if not h or self.session is None:
            return

        self.session.move(False)
        self._flush()
        self.net.send(None, {"t": "handover_off", "why": why})
        log(f"handover cancelled: {why}")
        self.ed.notify(f"the session stays here — {why}")

    def _handover_late(self, h) -> None:
        if self._handover is not h:
            return

        if h["moved"]:
            self._finish_handover()     # whoever did not come across is told
        else:
            self._cancel_handover(f"{h['name']} did not start hosting in time")

    def _finish_handover(self) -> None:
        h = self._handover

        if not h or self.net is None:
            return

        self.net.send(None, {"t": "end", "why": f"the session moved to "
                             f"{h['name']} — if you were not moved across, "
                             "ask them for an invite"})
        log(f"the session is now hosted by {h['name']}")
        self._end(f"handed the session to {h['name']}")
        if self._close_after:
            self._close_after = False

            QTimer.singleShot(0, self.ed.close)

    # -- the new host's side
    def _become(self, state: dict) -> None:
        from .. import collab_net as NET
        from ..saving import backups

        ed, old = self.ed, self.net
        # The old host's lyric, with whatever was edited here on the way.
        mine = ed.doc.clone()
        self.session.landed = state["doc"]
        ops_, lost = self.session.rejoin(ed.doc)

        if lost:
            backups.stash(mine, ed._song_name(), "before hosting")

        self._remote(ops_)
        try:
            net2 = NET.Endpoint("host", self.name(), stun=self._stun(), parent=self,
                                turn=self._host_turn(), relay_only=self.relay_only(),
                                worker=self._worker())
        except OSError as e:
            old.send(None, {"t": "moved", "codes": {}, "fail": f"no port: {e}"})
            return

        host = C.Host(ed.doc, self.name())
        expect = host.take_over(state)

        _unwire(old)
        old.message.connect(self._old_message)

        self._old_net = old
        self.session, self.net = host, net2
        self._sent_song = None
        self._placed = False
        self._here_said = None
        self._role_seen = (False, None, False)
        self._expect = set(expect)

        self._wire(None)
        net2.joined.connect(self._joined)
        net2.joined.connect(lambda _c, h: self._arrived(h))
        net2.nat.connect(lambda _v, e=list(expect), o=old: o.send(None, {
            "t": "moved", "codes": {str(q): self.net.invite_for(q) for q in e}}))
        net2.host(invite=False)
        self.voice.close("the host changed — join voice again")
        self.voice.host_started()
        log(f"taking over as host for {len(expect)} other(s)")
        self.ed.notify("you are the host now — the others are moving across")
        QTimer.singleShot(int((HANDOVER_WAIT - 5) * 1000), self._took_over)
        if self.panel:
            self.panel.refresh_people()

        self._paint()

    def _arrived(self, hello: dict) -> None:
        back = hello.get("_resume")
        self._expect = self._expect - {back}

        if not self._expect:
            self._took_over()

    def _took_over(self) -> None:
        old, self._old_net = self._old_net, None

        if old is None:
            return

        old.send(None, {"t": "done"})
        QTimer.singleShot(1000, lambda: _retire(old))       # once that has gone

    @_guarded
    def _old_message(self, _cid: int, msg) -> None:
        """The old session, while it lasts: only its replies matter now."""
        if isinstance(msg, dict) and msg.get("t") == "reply" and self.net:
            from .. import collab_net as NET

            try:
                self.net.take_reply(str(msg.get("code") or ""))
            except NET.BadCode as e:
                log(f"a reply relayed by the old host did not take: {e}")

    # -- everybody else's side
    def _move(self, code: str, host: str) -> None:
        from .. import collab_net as NET

        if self._moving is not None:
            return

        net2 = None

        try:
            net2 = NET.Endpoint("member", self.name(), stun=self._stun(),
                                parent=self, turn=self._host_turn(),
                                relay_only=self.relay_only(),
                                worker=self._worker())

            net2.join(code)
        except (OSError, NET.BadCode) as e:
            log(f"could not move to the new host: {e}")

            if net2 is not None:
                _retire(net2)

            return

        self.session.offline = True
        self._moving = net2
        old = self.net

        net2.code.connect(lambda kind, r, o=old: kind == "reply" and o.send(
            None, {"t": "moving", "code": r}))
        net2.connected.connect(lambda n=net2: self._moved(n))
        log(f"moving to {host or 'the new host'}")
        self.ed.notify(f"the session is moving to {host or 'a new host'} — "
                       "carry on, your edits go with you")

    def _moved(self, net2) -> None:
        """Across: the new host is who we talk to now."""
        old = self.net
        self._moving = None
        self.net = net2

        _unwire(net2)
        self._wire(None)
        if old is not None:
            _unwire(old)
            QTimer.singleShot(500, lambda: _retire(old))

    def _move_off(self, why: str) -> None:
        net2, self._moving = self._moving, None

        if net2 is not None:
            _retire(net2)

        if self.session is not None and self.session.offline:
            self.session.offline = False

            self.session.settle()
            self.after_refresh()

        self.ed.notify(f"the session stays with its host — {why}")

    def set_hold(self, words: bool) -> None:
        """Host: a cursor holds its whole line (the default), or only the
        word it is on -- so two people can time different words of one
        line, and their edits are merged."""
        if self.session is None or self.session.role != "host":
            return

        self.session.set_hold(words)
        self._flush()
        self._paint()
        self.ed.notify("a cursor now holds only its word" if words
                       else "a cursor holds its whole line again")

    def give_selection(self, pid: int) -> str:
        """The selected lines become theirs, as a claim of theirs."""
        if not self.active():
            return ""

        uids = self._picked()

        return self.give(pid, uids) if uids else "no line is selected"

    def share_out(self) -> str:
        """Host: group what is sung twice (Lines ▸ Group repeats), cut the
        song into sections and share them out -- every place one group is
        sung to the same person -- replacing everybody's claims."""
        s = self.session

        if s is None or s.role != "host" or not self.active():
            return ""

        grouped = self.ed.b_auto_group()

        self._flush()

        people = [pid for pid, p in sorted(s.peers.items()) if not p.get("ro")]
        doc = self.ed.doc
        plan = ops.share_out(doc, people)

        s.share({pid: [doc.lines[i].uid for i in rows] for pid, rows in plan.items()})
        self._flush()
        self._paint()

        parts = ", ".join(
            f"{'you' if pid == s.me else s.peers[pid]['n']} {len(rows)}"
            for pid, rows in plan.items())

        return ((grouped + ". " if grouped else "")
                + f"shared out by section, lines each: {parts}")

    def kick(self, pid: int) -> None:
        if self.session is None or self.session.role != "host":
            return

        self.session.kick(pid)
        self._flush()

        if self.net is not None:
            self.net.revoke(pid)        # or their editor could walk back in
            QTimer.singleShot(300, lambda: self.net and self.net.drop(pid, "removed"))

        self._paint()

    def open(self) -> None:
        if self.panel is None:
            self.panel = P.Panel(self)

            self.ed.stack.currentChanged.connect(lambda _i: self.dock())

        self.dock(True)
        self.panel.open()

    def toggle(self) -> None:
        if self.panel is not None and self.panel.isVisible():
            self.panel.close_up()
        else:
            self.open()

    def dock(self, show: bool | None = None) -> None:
        """Put the panel beside the lyric -- or, on the start page, beside
        that -- dressed for the interface that is on."""
        if self.panel is None:
            return

        ed = self.ed
        shown = not self.panel.isHidden() if show is None else show

        (ed.list_row_lay if ed.stack.currentIndex() == 1
         else ed.start_side).addWidget(self.panel)

        # Around it on the start page, as around that page's own card.
        m = P.T.px(24) if P.T.LOOK == "new" and shown \
            and ed.stack.currentIndex() != 1 else 0

        ed.start_side.setContentsMargins(0, m, m, m)
        self.panel.dress()
        self.panel.setVisible(shown)

    def open_notes(self, line: int) -> None:
        """A line's ✎ pill, clicked: its notes, in the panel.

        The line is only scrolled to, as Go does: moving the cursor there is
        presence, and would take the line (and stop a Follow) just for
        reading what was said about it. A note added from here goes on the
        clicked line instead -- see Panel._add_note."""
        self.open()
        self.panel.go_line(line)
        self.panel.to_notes(line)
