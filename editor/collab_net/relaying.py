"""The relays used when two editors cannot reach each other directly."""

from __future__ import annotations

import time

from PyQt6.QtCore import QTimer

from .. import collab_ws as WS
from . import collab_turn as TURN
from .invites import _cands, BadCode
from .tuning import GONE_GRACE, IDLE, log, MAX_CANDS, RELAY_AFTER, ROOM_IDLE, WORKER


class Relaying:
    """The relays used when two editors cannot reach each other directly."""

    # ------------------------------------------------------------ relay
    def _start_relay(self) -> None:
        if self.turn is not None or not self.turn_cfg:
            return

        try:
            if callable(self.turn_cfg):
                self.turn = self.turn_cfg(self)
            else:
                server, user, password = self.turn_cfg
                self.turn = TURN.TurnClient(server, user, password, self,
                                            local=self.loopback)
        except Exception as exc:                 # noqa: BLE001
            self.turn_why = f"the relay could not start — {exc}"
            self.turn = None

            return

        # Relay only: every peer is behind the relay, so there is nothing to
        # tell apart and the plain address is the one QUIC keeps throughout.
        self.turn.got.connect(lambda d, a: self._got(
            d, (a[0], a[1]) if self.relay_only else ("r:" + a[0], a[1])))
        self.turn.failed.connect(self._relay_failed)
        self.turn.lost.connect(self._relay_lost)

    def _relay_failed(self, why: str) -> None:
        self.turn_why = why

        self.status.emit(f"no relay this time: {why}")

    def _relay_lost(self, why: str) -> None:
        """The relay went away under a live session. Everyone on it is cut
        off, and every code naming it leads nowhere -- the way it failed on
        2026-10-03, with two joiners dropped at once and no rejoin taking.
        So make a new one, and put it in the invite in place of the old."""
        if self.closed:
            return

        old, self.turn = self.turn, None
        old_addr = self._relay_in_cands

        if old is not None:
            old.close()
            old.deleteLater()

        self.status.emit(f"the relay was lost ({why}) — making a new one…")
        self._start_relay()
        if self.turn is None:
            self.status.emit(f"the relay was lost ({why}) and could not be "
                             f"made again: {self.turn_why}")
            return

        self.turn.ready.connect(lambda addr, o=old_addr: self._relay_back(o, addr))

    def _relay_back(self, old_addr, addr) -> None:
        if self.closed:
            return

        new = tuple(addr)
        self.cands = [c for c in self.cands if tuple(c) != old_addr][:MAX_CANDS - 1] + [new]
        self._relay_in_cands = new

        # Whoever was let in before is let in again (the new allocation
        # starts with no permissions); their rejoin still needs the new
        # invite, since their editors only know the old relay's address.
        for inv in self.invites.values():
            for reply in inv.replies:
                self._permit(reply["targets"])

        log("relay remade; the invite now carries the new one")
        if self.role == "host" and self.latest is not None:
            self.code.emit("invite", self._code_for(self.latest))
            self.status.emit("the relay was lost and remade — anyone who "
                             "dropped needs this new invite")

    @staticmethod
    def relayed(addr) -> bool:
        """An address reached through our relay rather than directly: the
        peer's own address, marked "r:" -- so QUIC, the invites and the
        punching can tell the two paths apart while knowing nothing else
        about the relay."""
        return isinstance(addr[0], str) and addr[0].startswith("r:")

    def _tx(self, data: bytes, addr) -> None:
        if WS.is_ours(addr):
            if self.link is not None:
                self.link.send(data, addr)

            return

        if self.via_worker:
            return                  # nothing of ours goes out any other way

        if self.relay_only:
            # Never from our own address: through the relay, or not at all.
            if self.turn is not None:
                ip = addr[0][2:] if self.relayed(addr) else addr[0]

                self.turn.send(data, (ip, addr[1]))

            return

        if self.relayed(addr):
            if self.turn is not None:
                self.turn.send(data, (addr[0][2:], addr[1]))

            return

        if self.port is not None:
            self.port.send(data, addr)

    def _permit(self, targets) -> None:
        """Let the other side's addresses through our relay -- each of them,
        since which one their packets will come from is not known yet."""
        if self.turn is not None:
            self.turn.permit({t[0] for t in targets})

    def _relay_ok(self, since: float, direct: bool) -> bool:
        """Whether to answer through the relay yet: only once a direct path
        has had its chance (RELAY_AFTER) and not been heard."""
        return (self.turn is not None and self.turn.relayed is not None
                and not direct and time.monotonic() - since >= RELAY_AFTER)

    def path(self, cid: int) -> str:
        """"relay" or "direct" for a connection, "" if there is none: shown
        beside each person, so whoever set a relay up can see it in use."""
        conn = self.conns.get(cid)

        if conn is None:
            return ""

        if WS.is_ours(conn.addr):
            return "relay"

        if self.relay_only or self.relayed(conn.addr) \
                or tuple(conn.addr) in self._peer_relays:
            return "relay"

        return "direct"

    # ---------------------------------------------------- Mild Lyrics' relay
    def _open_room(self, room: str, host_key: str = "", then=None) -> None:
        """Connect to a room on Mild Lyrics' relay; `then` once it says who
        we are. A host makes the room (and holds its key); a joiner knocks."""
        self.room = room

        self.status.emit("connecting to Mild Lyrics' relay…")
        try:
            if callable(self.worker_cfg):
                self.link = self.worker_cfg(self, room, host_key)
            else:
                self.link = WS.RoomLink(str(self.worker_cfg or WORKER), room,
                                        host_key, self)
        except Exception as exc:                 # noqa: BLE001
            why = f"Mild Lyrics' relay could not start — {exc}"

            QTimer.singleShot(0, lambda: self.failed.emit(why))
            return

        self.link.got.connect(self._got)
        self.link.failed.connect(lambda why: None if self.closed else
                                 self.failed.emit(self._room_why(why)))
        self.link.lost.connect(self._room_lost)
        self.link.ready.connect(lambda: self._room_ready(then))
        if hasattr(self.link, "gone"):
            self.link.gone.connect(self._room_gone)

    def _idle(self) -> float:
        return ROOM_IDLE if self.via_worker else IDLE

    def _room_gone(self, addr) -> None:
        """The room says the socket at `addr` closed: give it GONE_GRACE to
        come back -- a joiner on a new number, the host on its own -- and
        let the connection go if nothing has been heard from it since."""
        at = time.monotonic()

        QTimer.singleShot(int(GONE_GRACE * 1000),
                          lambda: self._gone_check(addr, at))

    def _gone_check(self, addr, at: float) -> None:
        if self.closed:
            return

        for cid, conn in list(self.conns.items()):
            if conn.via == addr and conn.heard <= at:
                log(f"{self.role}: nothing back from a closed socket in "
                    f"{GONE_GRACE:.0f}s — letting the connection go")
                self.drop(cid, "left the session" if self.role == "host"
                          else "the host left the relay")

    @staticmethod
    def _room_why(why: str) -> str:
        """What a failed connection to the relay comes to, said plainly --
        Qt's own text is about HTTP status codes."""
        if " 403" in why:
            return "that session's room belongs to another host"

        if " 429" in why:
            return "that session is full"

        return ("Mild Lyrics' relay could not be reached — check this "
                f"computer is online ({why})")

    def _room_ready(self, then) -> None:
        if self.closed:
            return

        first = not self._gathered
        self._gathered = True

        if first:
            self.cands = []
            self.verdict = {"worker": True, "relay": True, "relay_only": True,
                            "answers": 0, "symmetric": None}

            self.nat.emit(dict(self.verdict))
            log(f"{self.role}: in a room on Mild Lyrics' relay")
            if then:
                then()
        else:
            log(f"{self.role}: back in the room")
            self.status.emit("back on the relay")
            # Say so at once: the other side was told this socket closed,
            # and a joiner is on a new number its host has to hear it from.
            for conn in list(self.conns.values()):
                conn.quic.send_ping(int(time.monotonic()))
                self._pump(conn)

    def _room_lost(self, why: str) -> None:
        if self.closed:
            return

        if why.startswith("flooded:"):
            log(f"{self.role}: the relay closed this session — {why[9:]}")
            self.status.emit("the relay closed this session: this editor sent "
                             "far more than a session needs — please report it")

            # The link stays shut, so nobody here is reached any more: a
            # session that looked alive would go on taking edits for nobody.
            for cid in list(self.conns):
                self.drop(cid, "left")

            return

        log(f"{self.role}: lost the relay ({why}); trying again")
        self.status.emit("lost the connection to the relay — trying again…")

    def _turn_server(self):
        """Where our TURN server listens (not the relay itself): a joiner
        asks it, like any STUN server, what address it sees them at -- the
        address our relay will see their packets come from."""
        if self.turn is None or self.turn.server is None or self.turn.relayed is None:
            return None

        return list(self.turn.server)

    def _my_relay(self):
        relayed = self.turn.relayed if self.turn is not None else None

        return list(relayed) if relayed else None

    def _their_relay(self, raw) -> None:
        """The other side's relay address, as its code says -- only for
        telling the paths apart."""
        try:
            got = _cands([raw], True) if raw else []
        except BadCode:
            got = []

        self._peer_relays.update(tuple(a) for a in got)
