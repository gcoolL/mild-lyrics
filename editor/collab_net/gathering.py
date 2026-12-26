"""This machine's own addresses, asked of STUN servers."""

from __future__ import annotations

import time

from PyQt6.QtCore import QTimer
from PyQt6.QtNetwork import QAbstractSocket, QHostInfo

from . import collab_turn as TURN
from .sockets import _addr, local_candidates, stun_request
from .tuning import GATHER_FOR, log, MAX_CANDS, RELAY_WAIT


class Gathering:
    """This machine's own addresses, asked of STUN servers."""

    # -------------------------------------------------------- gathering
    def _gather(self, then) -> None:
        self._after_gather = then

        self.status.emit("asking where this connection is on the internet…")

        self._gather_from = time.monotonic()

        self._start_relay()
        if not self.stun:
            QTimer.singleShot(0, self._gather_done)
            return

        for entry in self.stun:
            host, _, port = entry.rpartition(":")

            try:
                port = int(port)
            except ValueError:
                continue

            QHostInfo.lookupHost(host, lambda info, e=entry, p=port:
                                 self._resolved(e, info, p))

        QTimer.singleShot(int(GATHER_FOR * 1000), self._gather_done)

    def _resolved(self, entry: str, info, port: int) -> None:
        if self.closed:
            return

        v4 = [a for a in info.addresses()
              if a.protocol() == QAbstractSocket.NetworkLayerProtocol.IPv4Protocol]

        if not v4:
            return

        addr = (_addr(v4[0]), port)
        tx, req = stun_request()
        self._stun_tx[tx] = (entry, addr)

        for ms in (0, 400, 1000):
            QTimer.singleShot(ms, lambda r=req, a=addr: None if self.closed
                              else self._tx(r, a))

    def _gather_done(self) -> None:
        if self._gathered or self.closed:
            return

        if self.turn is not None and self.turn.relayed is None and \
                not self.turn_why and \
                time.monotonic() - self._gather_from < RELAY_WAIT:
            # The relay is still being made: a code without it would
            # be a code a symmetric NAT cannot use.
            QTimer.singleShot(200, self._gather_done)
            return

        self._gathered = True
        seen = list(self._mapped.values())
        cands = local_candidates(self.port.port(), self.port.v6) + list(self.extra)

        if self.loopback:
            cands.insert(0, ("127.0.0.1", self.port.port()))

        public = seen[0] if seen else None

        # Every one, not just the first: a mobile network can show a
        # different public address to each server, and a relay lets in only
        # the addresses the reply names -- which must include the one the
        # relay's own network sees (asked of the host's TURN server: "ts").
        for got in sorted(set(seen), key=seen.index):
            if got not in cands:
                cands.append(got)

        if seen:
            # Whether they agree, never the addresses: this terminal ends up
            # in screenshots and pasted logs.
            log(f"{self.role}: {len(seen)} STUN answer(s), "
                f"{len({a[0] for a in seen})} public address(es), "
                f"{len(set(seen))} address:port pair(s)")

        sym = None

        if len(seen) >= 2:
            sym = len(set(seen)) > 1

        relayed = self.turn.relayed if self.turn is not None else None

        if self.host_relay_only:
            # The host's relay is the only path, and it lets in public IPv4
            # alone: the home network's addresses and IPv6 would only tell
            # the host more about this computer, for nothing.
            cands = [c for c in cands
                     if TURN.TurnClient._permittable(c[0], self.loopback)]

        if self.relay_only:
            if relayed is None:
                # Not quietly direct instead: that would put the very
                # addresses this mode keeps private into the code.
                self.verdict = {"answers": 0, "symmetric": None, "relay": False,
                                "relay_why": self.turn_why or "it did not start",
                                "relay_only": True, "port": self.port.port()}

                self.nat.emit(dict(self.verdict))

                self._after_gather = None

                self.failed.emit(
                    f"the relay did not start ({self.turn_why or 'no answer'}), "
                    "so no code was made — check the TURN server in Settings ▸ "
                    "Multiplayer")
                return

            cands = []          # the relay's address alone, added below

        if relayed is not None:
            # Last, and always kept: it is the address that works when no
            # other does.
            self.cands = cands[:MAX_CANDS - 1] + [relayed]
            self._relay_in_cands = tuple(relayed)
        else:
            self.cands = cands[:MAX_CANDS]

        self.verdict = {"public": public, "answers": len(seen), "symmetric": sym,
                        "v6": any(":" in c[0] for c in self.cands),
                        "port": self.port.port(),
                        "relay": relayed is not None,
                        "relay_why": self.turn_why if self.turn_cfg else "",
                        "relay_only": self.relay_only}

        self.nat.emit(dict(self.verdict))

        then, self._after_gather = self._after_gather, None

        if then:
            then()
