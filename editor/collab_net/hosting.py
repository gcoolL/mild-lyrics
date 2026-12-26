"""Opening a session, inviting, and coming back to one."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time

from PyQt6.QtCore import QTimer

from .. import collab as C
from . import collab_turn as TURN
from .invites import (
    _cands, _hex, _pack, _pass_key, _pin, _reply_mac, _room_of, _short, _unpack, BadCode,
    lock_invite, norm_pass, unseal,
)
from .sockets import make_cert
from .tuning import JOIN_WAIT, log, PUNCH_FOR, PUNCH_MS, PW_MIN, serialization, x25519


class Hosting:
    """Opening a session, inviting, and coming back to one."""

    # ------------------------------------------------------------- host
    def host(self, invite: bool = True) -> None:
        """Start hosting. `invite` False when taking a session over: the
        invites are then one per person moving across (invite_for), made
        once `nat` says this side knows where it is."""
        self.key, self.cert = make_cert()
        self.box = x25519.X25519PrivateKey.generate()

        if self.via_worker:
            self._open_room(_room_of(_pin(self._der())), secrets.token_hex(16),
                            self.new_invite if invite else None)
            return

        self._gather(self.new_invite if invite else None)

    def _der(self) -> bytes:
        return self.cert.public_bytes(serialization.Encoding.DER)

    def stop_inviting(self) -> None:
        """Nobody else gets in on any invite sent so far. Whoever is in stays,
        and whoever dropped can still come back."""
        for inv in self.invites.values():
            if inv.resume_of is None:
                inv.stopped = True

    def set_passphrase(self, text: str) -> str:
        """Lock this host's invites from now on. '' or why not. The key is
        made once, here: making it is the slow part, on purpose."""
        if len(norm_pass(text)) < PW_MIN:
            return f"a passphrase needs at least {PW_MIN} characters"

        if not hasattr(hashlib, "scrypt"):
            return "this Python has no scrypt, so invites cannot be locked"

        salt = secrets.token_bytes(16)
        self._lock = (salt, _pass_key(text, salt))

        return ""

    def locked(self) -> bool:
        return self._lock is not None

    def new_invite(self) -> str:
        inv = endpoint._Invite(self.seats, self.watch)
        self.invites[inv.iid] = inv
        self.latest = inv
        code = self._code_for(inv)

        self.status.emit("invite ready — send it; whoever pastes it joins"
                         if self.via_worker else
                         "invite ready — send it, then paste their reply")
        self.code.emit("invite", code)
        return code

    def invite_for(self, who: int) -> str:
        """A one-person invite that brings `who` back as who they were --
        for a session moving to a new host, where everybody comes across
        on one of these, handed to them by the old host."""
        inv = endpoint._Invite(1, False)
        inv.resume_of = who
        self.invites[inv.iid] = inv

        return self._code_for(inv)

    def _code_for(self, inv: endpoint._Invite) -> str:
        if self.via_worker and self._lock is None and inv.resume_of is None:
            return _short(inv.token, _pin(self._der()))

        der = self._der()
        obj = {"v": C.PROTO, "i": inv.iid.hex(), "k": inv.token.hex(),
               "c": base64.b64encode(der).decode(),
               "a": [list(c) for c in self.cands], "n": self.name,
               "s": self.verdict.get("symmetric"),
               "r": self._my_relay(), "ts": self._turn_server(),
               "w": self.room or None,
               "x": base64.b64encode(self.box.public_key().public_bytes(
                   serialization.Encoding.Raw,
                   serialization.PublicFormat.Raw)).decode()}

        # Locked, unless it is a private one (handed over inside the
        # encrypted session, to someone moving to a new host).
        if self._lock is not None and inv.resume_of is None:
            obj = lock_invite(obj, *self._lock)

        return _pack("i", obj)

    def take_reply(self, code: str) -> str:
        """Start punching towards the joiner this reply describes. Returns
        their name, or raises BadCode with something to show."""
        obj = _unpack("r", code)
        iid = _hex(obj.get("i"), 8)
        inv = self.invites.get(iid)

        if inv is None:
            raise BadCode("that reply is for an invite from another session")

        if inv.why_shut():
            raise BadCode(inv.why_shut())

        if "x" in obj:
            obj = {**unseal(self.box, iid, obj), "i": obj["i"]}

        name = obj.get("n") if isinstance(obj.get("n"), str) else ""
        sym = obj.get("s") if obj.get("s") in (True, False, None) else None
        mac = obj.get("m")
        raw = obj.get("a")

        # compare_digest raises on a string that is not plain ASCII.
        if not isinstance(mac, str) or not mac.isascii() or not hmac.compare_digest(
                mac, _reply_mac(inv.token, obj["i"], raw, name, sym)):
            raise BadCode("that reply does not belong to this invite")

        reply = {"targets": _cands(raw, self.loopback), "name": C.clean_name(name),
                 "sym": sym, "from": time.monotonic(), "before": inv.joined}

        inv.replies.append(reply)
        self._their_relay(obj.get("r"))
        # Not their own relay: a TURN service will not relay to its own
        # allocations, and refuses to let one in. (On loopback, every
        # address is the one IP, theirs included.)
        try:
            theirs = ({a[0] for a in _cands([obj["r"]], False)}
                      if obj.get("r") and not self.loopback else set())
        except BadCode:
            theirs = set()

        self._permit([t for t in reply["targets"] if t[0] not in theirs])
        if self.turn is not None:
            reply["let_in"] = sorted({t[0] for t in reply["targets"]
                                      if t[0] not in theirs
                                      and TURN.TurnClient._permittable(t[0], self.loopback)})

            log(f"host: the relay lets in {reply['name'] or 'the joiner'} from "
                + (f"{len(reply['let_in'])} address(es)" if reply["let_in"]
                   else "no address at all — their reply had no public IPv4"))

        if not self.punch_timer.isActive():
            self.punch_timer.start(PUNCH_MS)

        self.status.emit(f"reaching {reply['name']}…")
        QTimer.singleShot(int(PUNCH_FOR * 1000) + 500,
                          lambda i=inv, r=reply: self._gave_up(i, r))
        return reply["name"]

    # ------------------------------------------------------- coming back
    def make_resume(self, cid: int) -> tuple[str, str]:
        """Host: a one-person invite for this joiner alone, to come back
        with if the connection drops. Handed to them over the encrypted
        session, never shown -- nobody else ever has it."""
        inv = endpoint._Invite(1, False)
        inv.resume_of = cid
        self.invites[inv.iid] = inv
        conn = self.conns.get(cid)

        if conn is not None:
            conn.resume = inv

        return inv.iid.hex(), inv.token.hex()

    def revoke(self, cid: int) -> None:
        """Host: this joiner left or was removed. The way back they were given
        leads nowhere from now on."""
        conn = self.conns.get(cid)

        if conn is not None:
            inv, conn.resume = conn.resume, None
        else:
            inv = self.gone_resume.pop(cid, (None, None))[1]

        if inv is not None:
            self.invites.pop(inv.iid, None)

    def reopen(self, conn_addr, inv: endpoint._Invite) -> None:
        """Host: a joiner dropped. Keep their way back open from now, and
        knock at where they last were while they knock here."""
        if self.via_worker:
            return                  # they knock again through the room

        inv.replies.append({"targets": [conn_addr], "name": "", "sym": None,
                            "from": time.monotonic(), "before": inv.joined})
        if not self.punch_timer.isActive():
            self.punch_timer.start(PUNCH_MS)

    def resume(self, iid_hex: str, token_hex: str) -> None:
        """Joiner: knock again, with the resume invite, at the host's same
        addresses, under the same pinned certificate."""
        p = self.peer_invite

        if p is None:
            return

        p["iid"] = _hex(iid_hex, 8)
        p["token"] = _hex(token_hex, 16)
        p["heard"] = set()
        p["from"] = time.monotonic()
        p["ticks"] = 0

        self.punch_timer.start(PUNCH_MS)

        self._attempt += 1

        QTimer.singleShot(int(JOIN_WAIT * 1000),
                          lambda a=self._attempt: self._join_gave_up(a))

    def set_seats(self, n: int) -> None:
        """How many the newest invite lets in, changed after it was made --
        the code itself does not change, since it never said."""
        self.seats = max(1, min(C.MAX_PEERS, int(n)))

        if self.latest is not None:
            self.latest.seats = self.seats

    def set_watch(self, on: bool) -> None:
        """Whether the newest invite brings people in to watch only. Like
        the number of places, the host's to say and not the code's."""
        self.watch = bool(on)

        if self.latest is not None:
            self.latest.watch = self.watch

    def invite_state(self) -> tuple[int, int, str]:
        """(joined, seats, why shut) for the newest invite."""
        inv = self.latest

        if inv is None:
            return 0, self.seats, ""

        return inv.joined, inv.seats, inv.why_shut()

    def _gave_up(self, inv: endpoint._Invite, reply: dict) -> None:
        if self.closed or inv.joined > reply["before"]:
            return

        why = self._why_not(bool(inv.heard), reply.get("sym"))

        if self.turn is not None and not inv.heard:
            # No addresses here: this is shown on screen. Their reply was
            # read (its name is how the window knew them), but not one
            # datagram of theirs came through the relay.
            why = ("their reply was read, but nothing from their editor "
                   "reached the relay in "
                   f"{PUNCH_FOR:.0f}s. Usually their window was closed, or "
                   f"their reply is over {JOIN_WAIT / 60:.0f} minutes old "
                   "(they stop knocking then — start again from a fresh "
                   "invite). While their window still says it is connecting, "
                   "pasting the same reply again tries once more"
                   if reply.get("let_in") else
                   "their reply named no public IPv4 address, so the relay "
                   "had nothing to let in — their STUN check failed; ask "
                   "them to start again from a fresh invite")

        log(f"host: gave up — {why}")
        self.failed.emit(why)


# Imported last: what is in there builds on this file.
from . import endpoint  # noqa: E402
