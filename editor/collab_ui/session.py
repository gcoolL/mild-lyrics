"""Starting, joining, inviting and leaving."""

from __future__ import annotations

from .. import collab as C, keys as K, settings
from .common import _guarded, _Quiet, _retire, log


class Session:
    """Starting, joining, inviting and leaving."""

    # ----------------------------------------------------- the session
    def _passphrase(self) -> tuple[str | None, str]:
        """(the passphrase an invite gets, None for none; why it cannot).
        Only for invites through one's own TURN server, which name it."""
        if self.route() != "turn" or not K.config().get("collab_lock_turn"):
            return None, ""

        text = str(K.config().get("collab_lock_pass") or "")

        if text.strip():
            return text, ""

        return None, ("no passphrase is set — type one in Settings ▸ "
                      "Multiplayer, or turn Passphrase on TURN invites off")

    def host(self, dialog) -> str:
        """The panel's Host button: as Settings ▸ Multiplayer says."""
        passphrase, why = self._passphrase()

        return why or self.start_host(dialog, passphrase)

    def new_invite(self) -> str:
        """Another invite; the ones before it stay as they are."""
        if self.net is None or self.session is None or self.session.role != "host":
            return ""

        if not self.net.via_worker and not self.net.locked():
            # A session taken over from somebody starts without one.
            passphrase, why = self._passphrase()
            why = why or (self.net.set_passphrase(passphrase) if passphrase else "")

            if why:
                return why

        self.net.new_invite()
        return ""

    def stop_inviting(self) -> None:
        if self.net is not None:
            self.net.stop_inviting()

        if self.panel:
            self.panel.show_seats()

    def start_host(self, dialog, passphrase: str | None = None) -> str:
        from .. import collab_net as NET

        if NET.available():
            return f"multiplayer needs {NET.available()} — run setup"

        if self.route() == "turn" and self._turn() is None:
            return ("no TURN server is set — fill it in under Settings ▸ "
                    "Multiplayer, or turn Host through my own TURN server off")

        session = C.Host(self.ed.doc, self.name())

        try:
            C.doc_in(C.doc_out(session.shared))
        except C.Bad as e:
            # Every joiner's editor would refuse it, and leave.
            return f"this lyric is more than a session takes ({e})"

        self.leave()
        try:
            self.net = NET.Endpoint("host", self.name(), stun=self._stun(),
                                    parent=self, turn=self._host_turn(),
                                    relay_only=self.relay_only(),
                                    worker=self._worker())
        except OSError as e:
            return f"could not open a network port: {e}"

        if passphrase is not None:
            why = self.net.set_passphrase(passphrase)

            if why:
                _retire(self.net)

                self.net = None

                return why

        self.session = session
        self._placed = False
        self._here_said = None
        self._sent_song = None
        self.net.seats = self.seats()
        self.net.watch = False

        self._wire(dialog)
        self.net.joined.connect(self._joined)
        self.net.host()
        self.voice.host_started()
        self._after_start()
        return ""

    def start_join(self, dialog, code: str, passphrase: str = "") -> str:
        from .. import collab_net as NET

        if NET.available():
            return f"multiplayer needs {NET.available()} — run setup"

        self.leave()
        try:
            self.net = NET.Endpoint("member", self.name(), stun=self._stun(),
                                    parent=self, turn=self._host_turn(),
                                    relay_only=self.relay_only(),
                                    worker=self._worker())
        except OSError as e:
            return f"could not open a network port: {e}"

        try:
            self.net.join(code, passphrase)
        except (NET.BadCode, OSError) as e:
            _retire(self.net)

            self.net = None

            return str(e) if isinstance(e, NET.BadCode) else \
                f"could not open a network port: {e}"

        self.session = C.Member(self.name())
        self._here_said = None
        self._resume = None
        self.host_env = None
        self._placed = False
        self.host_song = None
        self.song_state = ""

        self._wire(dialog)
        self.net.connected.connect(lambda: dialog.say("connected — getting "
                                                      "the lyric…"))
        self.net.connected.connect(
            lambda: log(f"connected to the host — {self._how(0)}"))
        return ""

    def path_of(self, pid: int) -> str:
        """"direct" or "via relay" for one person, "" where this editor has
        no connection of its own to them (a joiner is connected to the host
        alone) -- and on Mild Lyrics' relay, where everybody is on it."""
        net, s = self.net, self.session

        if net is None or s is None or pid == s.me or net.via_worker:
            return ""

        if s.role == "host":
            got = net.path(pid)
        elif pid == 0 and net.conns:
            got = net.path(next(iter(net.conns)))
        else:
            return ""

        return {"relay": "via relay", "direct": "direct"}.get(got, "")

    def _how(self, pid: int) -> str:
        """path_of for the log."""
        return self.path_of(pid) or (
            "Mild Lyrics' relay" if self.net is not None
            and self.net.via_worker else "?")

    @_guarded
    def _failed(self, why: str) -> None:
        """A joiner who never got in has no session left to be in; one who
        dropped and cannot get back keeps the lyric, and works on alone."""
        log(f"could not connect: {why}")
        if self.session is None or self.session.role != "member":
            return

        if not self.active():
            self._end("")
        elif self.session.offline and self._moving is None:
            self._end("could not get back to the host, so this editor has left "
                      "the session — the lyric is still here, with your edits")

    def _wire(self, dialog) -> None:
        dialog = dialog or self.panel or _Quiet()
        self.ed.list.menu_extra = self._line_menu
        self.ed.list.theirs = lambda line: self.holder(line) is not None
        self._seen_notes = set()

        self.asks.clear()

        n = self.net

        n.status.connect(dialog.say)
        n.nat.connect(dialog.show_nat)
        n.code.connect(dialog.show_code)
        n.failed.connect(dialog.failed)
        n.failed.connect(self._failed)
        n.message.connect(self._message)
        n.left.connect(self._left)
        n.voice.connect(self.voice.got)
        self.play_timer.start()

    def _after_start(self) -> None:
        self._paint()

    def _stun(self) -> list:
        raw = str(K.config().get("collab_stun") or "").split()

        return raw or None

    @staticmethod
    def route() -> str:
        """How this editor hosts: "worker", through Mild Lyrics' relay (the
        default), or "turn", through a TURN server of its own (Settings ▸
        Multiplayer). A joiner goes however the invite says."""
        return "turn" if settings.own_turn() else "worker"

    def relay_only(self) -> bool:
        """TURN chosen and set up: this side's addresses stay out of every
        code and everything goes through the TURN server."""
        return self.route() == "turn" and self._turn() is not None

    def _host_turn(self):
        """The TURN server, only when that is the route: on Mild Lyrics'
        relay, a TURN server set up earlier is not used at all."""
        return self._turn() if self.route() == "turn" else None

    @staticmethod
    def _worker() -> str:
        """Mild Lyrics' relay -- or another, for someone running the Worker
        themselves ("collab_worker" in editor.json)."""
        from .. import collab_net as NET

        return str(K.config().get("collab_worker") or "").strip() or NET.WORKER

    @staticmethod
    def _turn():
        """(server, username, password) of a TURN server, or None: the relay
        a session falls back on when no direct path connects. See
        collab_turn -- only the side hosting needs one."""
        cfg = K.config()
        server = str(cfg.get("collab_turn_server") or "").strip()
        user = str(cfg.get("collab_turn_user") or "").strip()
        password = str(cfg.get("collab_turn_pass") or "")

        return (server, user, password) if server and user else None

    @_guarded
    def _joined(self, cid: int, hello: dict) -> None:
        back = hello.get("_resume")
        back = back if isinstance(back, int) and not isinstance(back, bool) else None

        if not self.session.join(cid, hello, watch=hello.get("_watch") is True,
                                 back=back):
            self.net.drop(cid, "the session is full")
            return

        self._flush()

        # Their own way back in, should this connection drop.
        iid, tok = self.net.make_resume(cid)

        self.net.send(cid, {"t": "resume", "i": iid, "k": tok})

        name = self.session.peers[cid]["n"]

        log(f"{name} joined — {self._how(cid)}")

        info = self.song_info()

        if info["dur"]:
            self.net.send(cid, info)
            self._send_env(cid)

        if "voice" in self.session.can.get(cid, ()) and self.voice.key:
            self.net.send(cid, self.voice.key_msg())

        self.voice.peers()
        self.ed.notify(f"{name} joined")
        if self.panel:
            self.panel.say(f"{name} joined")
            self.panel.show_seats()

        if self.panel:
            self.panel.refresh_people()

        self._paint()

    @_guarded
    def _left(self, cid: int, why: str) -> None:
        if self.session is None:
            return

        if self.session.role == "host":
            peer = self.session.peers.get(cid)

            if peer is None:                        # dropped or removed from here
                if self.net is not None:
                    self.net.gone_resume.pop(cid, None)

                return

            h = self._handover

            if h and cid == h["to"] and not h["moved"]:
                self._cancel_handover(f"{peer['n']} left before taking over")

            gone = self.net.gone_resume.get(cid) if self.net else None

            if why not in ("left", "removed") and gone is not None:
                # Dropped rather than gone: keep their place for them.
                del self.net.gone_resume[cid]

                self.session.step_away(cid)
                self.net.reopen(*gone)
                self._flush()
                self.voice.peers()
                log(f"{peer['n']} dropped ({why}); their way back is open")
                self.ed.notify(f"{peer['n']} dropped — they can come back by "
                               "themselves")
                if self.panel:
                    self.panel.refresh_people()

                self._paint()
                return

            if self.net is not None:
                self.net.revoke(cid)

            self.session.leave(cid)
            self._flush()
            self.voice.peers()
            log(f"{peer['n']} left: {why}")
            self.ed.notify(f"{peer['n']} left" + (f" ({why})" if why not in
                                                  ("left", "") else ""))
            if self.panel:
                self.panel.refresh_people()

            self._paint()
        else:
            way = self._resume

            if way and why not in ("left", "removed") and self.active():
                self._resume = None              # one use
                self.session.offline = True

                log(f"lost the host ({why}); reconnecting")
                self.ed.notify("lost the connection to the host — reconnecting. "
                               "Carry on: your edits are sent once it is back",
                               hold=True)
                self.net.resume(*way)
                self._paint()
                return

            self._end("the connection to the host was lost — the lyric is "
                      "still here" if why not in ("left",)
                      else "the session ended")

    def _end(self, why: str, redraw: bool = True) -> None:
        # Both let go of BEFORE the port closes: closing says `left`, which
        # comes straight back in here.
        if self.following is not None:
            self._unfollow()

        self._play_sent = None

        self.voice.close(why)

        net, self.net = self.net, None
        was, self.session = self.session, None
        self._handover = None
        self._role_seen = (False, None, False)

        self.asks.clear()

        self.ed.list.menu_extra = self.ed.list.theirs = None

        for spare in (self._moving, self._old_net):
            if spare is not None and spare is not net:
                _retire(spare)

        self._moving = self._old_net = None

        if net is not None:
            net.close()
            net.deleteLater()

        self.queue.clear()
        self.drain.stop()
        self.play_timer.stop()

        self._lined_up = self._sent_env = None

        self.ed.list.held, self.ed.list.held_at = {}, {}
        self.ed.list.synced = {}
        self.ed.list.noted = {}

        self.ed.list._note_at.clear()
        self.ed.list.viewport().update()
        self.strip.show_people([])
        self.strip.show_note("", [])
        if why:
            self.ed.notify(why)

        if was is not None and was.role == "member" and redraw:
            self.ed.dirty = True        # what they were working on is theirs now

            self.ed.refresh(relayout=False)

        if self.panel:
            self.panel.refresh_people()
