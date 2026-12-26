"""Joining a session, and punching through to it."""

from __future__ import annotations

import base64
import hmac
import struct
import time
import traceback

from PyQt6.QtCore import QTimer

from .. import collab as C, collab_ws as WS
from .invites import (
    _cands, _cert_in, _hex, _iid_of, _pack, _pin, _reply_mac, _room_of, _unpack, _unshort,
    BadCode, NeedsPass, norm_pass, seal, unlock_invite,
)
from .sockets import _punch, _punch_ok, stun_parse
from .tuning import (
    CERT, JOIN_WAIT, LOCKED, log, PUNCH, PUNCH_FOR, PUNCH_MS, RELAY_AFTER, STUN_MAGIC, VOICE,
    x25519,
)


class Joining:
    """Joining a session, and punching through to it."""

    # ------------------------------------------------------------ joiner
    def join(self, code: str, passphrase: str = "") -> None:
        """Read an invite and start making the reply. Raises BadCode, and
        NeedsPass for a locked invite without its passphrase."""
        short = _unshort(code)

        if short is not None:
            token, pin = short
            self.peer_invite = {"iid": _iid_of(token), "token": token,
                                "cert": None, "pin": pin, "box": None,
                                "targets": [], "name": "", "sym": None,
                                "heard": set(), "from": 0.0}

            self._through_room(_room_of(pin))
            return

        obj = _unpack("i", code)

        if obj.get("v") == LOCKED:
            if not norm_pass(passphrase):
                who = C.clean_name(obj.get("n"))

                raise NeedsPass(f"this invite is locked — type the passphrase "
                                f"{who} gave you" if who != "someone" else
                                "this invite is locked — type its passphrase")

            obj = unlock_invite(obj, passphrase)

        iid = _hex(obj.get("i"), 8)
        token = _hex(obj.get("k"), 16)

        try:
            cert = _cert_in(base64.b64decode(obj.get("c") or "", validate=True))
        except Exception:                        # noqa: BLE001
            raise BadCode("that invite's certificate is damaged") from None

        # The key to seal the reply to. An invite from an editor older than
        # sealing has none, and its reply goes out readable, as it did then.
        box = None

        if obj.get("x") is not None:
            try:
                box = base64.b64decode(obj["x"], validate=True)

                x25519.X25519PublicKey.from_public_bytes(box)
            except Exception:                    # noqa: BLE001
                raise BadCode("that invite is damaged") from None

        sym = obj.get("s") if obj.get("s") in (True, False, None) else None
        self.peer_invite = {"iid": iid, "token": token, "cert": cert, "box": box,
                            "targets": _cands(obj.get("a"), self.loopback),
                            "name": C.clean_name(obj.get("n")), "sym": sym,
                            "heard": set(), "from": 0.0}
        room = obj.get("w")

        if room is not None:
            if not (isinstance(room, str) and len(room) == 32
                    and all(ch in "0123456789abcdef" for ch in room)):
                raise BadCode("that invite is damaged")

            self._through_room(room)
            return

        if not obj.get("r") and not self.loopback:
            # An invite of addresses: the direct route, which is gone.
            raise BadCode("that invite would connect directly to the host's "
                          "IP address, which this editor no longer does — "
                          "ask them to update and send a new one")

        self._their_relay(obj.get("r"))
        try:
            ts = _cands([obj.get("ts")], self.loopback) if obj.get("ts") else []
        except BadCode:
            ts = []

        if self.relay_only and obj.get("r"):
            # The host has a relay: that one carries the session. Ours would
            # make it relay to relay, which a TURN service will not carry
            # between its own allocations -- measured on ExpressTURN, where
            # it sat silent until "no answer". So ours stands down, and our
            # reply (to the host alone, never posted) carries our address.
            self.relay_only = False
            self.turn_cfg = None
            self.stun = list(self._stun_given)
            self.host_relay_only = True
        elif obj.get("r") and self.turn_cfg:
            # Direct, but the host has a relay too: plain UDP reaches it from
            # any network, so ours would add nothing but a relay-to-relay
            # path ExpressTURN refuses ("403 Forbidden IP" on every join).
            self.turn_cfg = None

        if ts and not self.relay_only:
            # The host's relay lets in our address as ITS network sees it:
            # ask its server, as a STUN server, alongside the others.
            entry = f"{ts[0][0]}:{ts[0][1]}"

            if entry not in self.stun:
                self.stun.append(entry)

        self._open_port()
        self._gather(self._reply)
        self._permit(self.peer_invite["targets"])

    def _through_room(self, room: str) -> None:
        """Joiner, on Mild Lyrics' relay: no addresses either way, no reply."""
        self.via_worker = True
        self.turn_cfg = None
        self.relay_only = False
        self.stun = []
        self.peer_invite["targets"] = [WS.HOST]

        self._open_room(room, "", self._knock)

    def _knock(self) -> None:
        """Joiner, through the relay: knock at the host (the invite's token
        proves we hold it), and dial as soon as it knocks back."""
        p = self.peer_invite
        p["from"] = time.monotonic()
        p["ticks"] = 0

        self.status.emit(f"knocking at {p['name']}'s session…" if p["name"]
                         else "knocking at the host's session…")
        self.punch_timer.start(PUNCH_MS)

        self._attempt += 1

        QTimer.singleShot(int(PUNCH_FOR * 1000),
                          lambda a=self._attempt: self._join_gave_up(a))

    def host_name(self) -> str:
        return (self.peer_invite or {}).get("name", "")

    def _reply(self) -> None:
        p = self.peer_invite
        cands = [list(c) for c in self.cands]
        sym = self.verdict.get("symmetric")
        inner = {"a": cands, "n": self.name, "s": sym, "r": self._my_relay(),
                 "m": _reply_mac(p["token"], p["iid"].hex(), cands, self.name, sym)}

        if p.get("box"):
            inner = seal(p["box"], p["iid"], inner)

        code = _pack("r", {"v": C.PROTO, "i": p["iid"].hex(), **inner})

        self.code.emit("reply", code)
        self.status.emit(f"send the reply to {p['name']} — connecting as soon "
                         "as they paste it")

        p["from"] = time.monotonic()

        self.punch_timer.start(PUNCH_MS)

        # The host may take a while to paste: punch for as long as an invite
        # lives, not just PUNCH_FOR after the reply was made.
        self._attempt += 1

        QTimer.singleShot(int(JOIN_WAIT * 1000),
                          lambda a=self._attempt: self._join_gave_up(a))

    def _join_gave_up(self, attempt: int = 0) -> None:
        if attempt and attempt != self._attempt:
            return                      # an earlier try's clock, not this one's

        if not self.closed and not self.conns:
            p = self.peer_invite or {}

            self.failed.emit(self._why_not(bool(p.get("heard")), p.get("sym")))

    def _why_not(self, heard: bool, theirs) -> str:
        mine = self.verdict.get("symmetric")

        if self.via_worker:
            return ("the host's editor did not answer through the relay — "
                    "check their session is still open, and that the invite "
                    "is from this session")

        if self.host_relay_only and not heard:
            return ("the host's relay never answered. It lets this computer "
                    "in only once the host pastes your reply, within "
                    f"{JOIN_WAIT / 60:.0f} minutes of it being made; if they "
                    "did, this network (or an antivirus) may be stopping UDP "
                    "to the relay")

        if self.verdict.get("relay"):
            return ("no answer, even through the relay — check the other "
                    "window is still open and the code was the latest; on "
                    "Windows, the firewall must let Python in")

        if heard:
            return ("the two editors heard each other but could not finish "
                    "connecting — try again, and if it repeats, a firewall "
                    "is in the way")

        relay = ("A relay (a TURN server, e.g. a free ExpressTURN account) set "
                 "in Settings ▸ Multiplayer by the host connects anyone"
                 + (f" (this time the relay failed: {self.verdict['relay_why']})"
                    if self.verdict.get("relay_why") else "") + ".")

        if mine and theirs:
            return ("both connections give a new port for every destination "
                    "(symmetric NAT), which nothing can punch through. " + relay)

        if mine or theirs:
            who = "yours" if mine else "theirs"

            return (f"no answer — {who} is a connection that gives a new port "
                    "for every destination (symmetric NAT). It works against "
                    "some routers and not others. " + relay)

        if not self.verdict.get("answers"):
            return ("no answer, and the STUN servers did not answer either, so "
                    "UDP may be blocked on this network (or, on Windows, by the "
                    "firewall prompt for Python)")

        return ("no answer from the other side. Check both windows are still "
                "open; on Windows, the firewall must let Python in")

    # ---------------------------------------------------------- punching
    def _punch_tick(self) -> None:
        if self.closed:
            self.punch_timer.stop()
            return

        now = time.monotonic()
        busy = False

        if self.role == "host":
            for inv in self.invites.values():
                if inv.why_shut():
                    continue

                for reply in inv.replies:
                    if now - reply["from"] > PUNCH_FOR + RELAY_AFTER \
                            or reply.get("in"):
                        continue

                    busy = True

                    for t in reply["targets"]:
                        self._tx(_punch(b"H", inv.iid, inv.token), t)

                    if self._relay_ok(reply["from"], reply.get("direct")):
                        # Through the relay: to where they said they are,
                        # and to wherever they were heard knocking from.
                        ips = {t[0] for t in reply["targets"]}

                        for t in reply["targets"]:
                            self._tx(_punch(b"H", inv.iid, inv.token),
                                     ("r:" + t[0], t[1]))

                        for a in inv.heard:
                            if self.relayed(a) and a[0][2:] in ips:
                                self._tx(_punch(b"H", inv.iid, inv.token), a)
        else:
            p = self.peer_invite

            if p and not self.conns and now - p["from"] < JOIN_WAIT:
                busy = True
                # Fast while the host is likely to be punching back, then
                # once a second: a router's opening lasts far longer, and
                # the host may take minutes to paste the reply.
                p["ticks"] = p.get("ticks", 0) + 1

                if self.via_worker:
                    # The relay loses nothing: once a second is plenty, and
                    # every knock is a message the free plan counts.
                    if p["ticks"] % 10 == 1 and self.link is not None \
                            and self.link.mid is not None:
                        self._tx(_punch(b"J", p["iid"], p["token"]), WS.HOST)
                elif now - p["from"] < PUNCH_FOR or p["ticks"] % 10 == 0:
                    for t in p["targets"]:
                        self._tx(_punch(b"J", p["iid"], p["token"]), t)

                    if self._relay_ok(p["from"], p.get("direct")):
                        for t in p["targets"]:
                            self._tx(_punch(b"J", p["iid"], p["token"]),
                                     ("r:" + t[0], t[1]))

        if not busy:
            self.punch_timer.stop()

    # ---------------------------------------------------------- datagrams
    def _got(self, data: bytes, addr) -> None:
        """Every datagram. A slot that raises aborts the editor, so nothing
        a datagram can cause is allowed out of here."""
        if self.closed or not data:
            return

        try:
            self._sort(data, addr)
        except Exception:                        # noqa: BLE001
            traceback.print_exc()

    def _sort(self, data: bytes, addr) -> None:
        if data[:4] == PUNCH:
            self._punched(data, addr)
        elif data[:4] == CERT:
            self._certified(data, addr)
        elif data[:4] == VOICE:
            conn = next((c for c in self.conns.values() if c.ready and c.via == addr), None)

            if conn is not None:
                self.voice.emit(conn.cid, data)
        elif len(data) >= 20 and data[0] == 0x01 and \
                data[4:8] == struct.pack("!I", STUN_MAGIC):
            self._stun_answer(data, addr)
        elif data[0] & 0x40:
            self._quic(data, addr)

    def _stun_answer(self, data: bytes, addr) -> None:
        tx = data[8:20]
        asked = self._stun_tx.get(tx)

        if asked is None or asked[1] != addr:
            return

        got = stun_parse(data, tx)

        if got:
            self._mapped[asked[0]] = got

    def _certified(self, data: bytes, addr) -> None:
        """The host's certificate, for a short invite: taken only if it is
        the one the invite pins."""
        p = self.peer_invite

        if self.role == "host" or not p or p["cert"] is not None \
                or not hmac.compare_digest(_pin(data[4:]), p.get("pin") or b""):
            return

        try:
            p["cert"] = _cert_in(data[4:])
        except Exception:                        # noqa: BLE001
            return

        if p.get("met") and not self.conns:
            self._dial(p["met"])

    def _punched(self, data: bytes, addr) -> None:
        if self.role == "host":
            inv = self.invites.get(data[5:13])

            if inv is None or not _punch_ok(data, b"J", inv.iid, inv.token):
                return

            if inv.why_shut():
                if WS.is_ours(addr):        # said, rather than left to time out
                    self._tx(_punch(b"N", inv.iid, inv.token), addr)

                return

            if WS.is_ours(addr):
                # Through the room: the token is all there is to check, and
                # one knock back is enough -- nothing is lost on the way.
                if addr not in inv.heard:
                    inv.heard.add(addr)
                    log("host: a joiner knocked through the relay")

                if inv.resume_of is None:           # in the same relay message
                    self._tx(CERT + self._der(), addr)

                self._tx(_punch(b"H", inv.iid, inv.token), addr)
                return

            via = self.relayed(addr)
            ip = addr[0][2:] if via else addr[0]
            mine = [r for r in inv.replies if ip in {t[0] for t in r["targets"]}]

            if not via:
                for r in mine:
                    r["direct"] = True

            if addr not in inv.heard:
                inv.heard.add(addr)
                if via or self.relay_only:
                    log("host: heard a joiner through the relay")

                if via:
                    pass            # their reply is what lets them through
                elif not any(addr in r["targets"] for r in inv.replies):
                    # Their router picked a port STUN did not see -- or they
                    # came straight here without a reply at all: answer where
                    # they actually are, for as long as a reply would get.
                    inv.replies.append({"targets": [addr], "name": "",
                                        "sym": None, "from": time.monotonic(),
                                        "before": inv.joined})
                    if not self.punch_timer.isActive():
                        self.punch_timer.start(PUNCH_MS)

            if via and not any(self._relay_ok(r["from"], r.get("direct"))
                               for r in mine):
                return              # direct still has its chance; the tick answers

            self._tx(_punch(b"H", inv.iid, inv.token), addr)
        else:
            p = self.peer_invite

            if p and not self.conns and self.punch_timer.isActive() \
                    and _punch_ok(data, b"N", p["iid"], p["token"]):
                self.punch_timer.stop()

                self._attempt += 1

                self.failed.emit("this invite lets nobody else in — ask the "
                                 "host for a new one")
                return

            if not p or not _punch_ok(data, b"H", p["iid"], p["token"]):
                return

            p["heard"].add(addr)
            if self.relayed(addr):
                if not self._relay_ok(p["from"], p.get("direct")):
                    return          # direct still has its chance
            else:
                p["direct"] = True

            if self.conns:
                # Already dialled: a knock back now would only be knocked
                # back again -- through the room, as fast as it can travel,
                # for as long as the invite has places left.
                return

            if p["cert"] is None:
                p["met"] = addr             # its certificate is on its way

                return

            self._tx(_punch(b"J", p["iid"], p["token"]), addr)
            self._dial(addr)
