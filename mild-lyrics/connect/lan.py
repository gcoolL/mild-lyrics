"""Paired devices found and spoken to on the local network."""

from __future__ import annotations

import secrets
import struct
import time

from PyQt6.QtCore import pyqtSignal, QObject, QTimer
from PyQt6.QtNetwork import (
    QAbstractSocket, QHostAddress, QNetworkInterface, QTcpServer, QTcpSocket, QUdpSocket,
)

from online import listen_along as LN
from .wire import (
    BEACON_MS, FRAME_MAX, FRESH, KIND, MAGIC, note, PEER_GONE, PING_MS, PORT, seal, unseal, wall,
)

HI_WAIT = 10.0              # seconds: a caller that has not said who it is by then is let go
STRANGERS = 16              # callers waiting to say so, at most: any host on the network can call
FOREIGN_MAX = 64            # addresses remembered as another key's, so each is logged once


# ------------------------------------------------------------------ the local network
class _Peer:
    def __init__(self, d: str) -> None:
        self.d = d
        self.name = ""
        self.kind = ""
        self.addr = ""                  # where its beacon came from
        self.port = 0                   # its TCP port
        self.sock: QTcpSocket | None = None
        self.buf = b""
        self.mine = secrets.token_hex(8)   # our challenge for this connection
        self.theirs = ""                # theirs, from its hi
        self.out = 0                    # our sequence
        self.inn = 0                    # theirs, highest seen
        self.up = False                 # hi heard both ways
        self.heard = 0.0                # monotonic, last word from it
        self.trips: list[tuple[float, float]] = []   # (round trip, their wall - ours)
        self.offset = 0.0
        self.dialled = 0.0


def _ifaces():
    for i in QNetworkInterface.allInterfaces():
        f = i.flags()

        if (f & QNetworkInterface.InterfaceFlag.IsUp and f & QNetworkInterface.InterfaceFlag.CanBroadcast
                and not f & QNetworkInterface.InterfaceFlag.IsLoopBack):
            for e in i.addressEntries():
                if e.ip().protocol() == QAbstractSocket.NetworkLayerProtocol.IPv4Protocol:
                    yield e


def _broadcasts() -> list[str]:
    """Each IPv4 interface's own broadcast address. 255.255.255.255 leaves Windows by one interface
    only, the lowest metric, which a VirtualBox or VPN adapter can win over Wi-Fi: the phone then
    never hears this device (it still hears the phone, so only the phone's beacons made links)."""
    out = []

    for e in _ifaces():
        b = e.broadcast().toString()

        if b and b != "255.255.255.255" and not b.startswith("169.254.") and b not in out:
            out.append(b)

    return out


def _own_addresses() -> set[str]:
    return {e.ip().toString() for e in _ifaces()}


class Lan(QObject):
    """Beacons on UDP, one TCP link per peer (the lower id dials), frames sealed with the key."""
    got = pyqtSignal(str, dict)         # peer id, message
    peers_changed = pyqtSignal()
    other = pyqtSignal(bytes, str, int)  # a Mild Connect beacon under another key: datagram, sender, its port

    def __init__(self, key: bytes, me: str, name: str, kind: str = "pc", port: int = PORT,
                 hints: list[tuple[str, int]] | None = None, parent=None, wide: bool = True) -> None:
        super().__init__(parent)

        self.key, self.me, self.name, self.kind = key, me, name, kind
        self.wide = wide                    # beacon to the whole network (False: to the hints only)
        self.tag = LN._derive(key, b"lan", 8, KIND)
        self.port = port
        self.hints = list(hints or [])      # extra beacon targets (tests; known addresses)
        self.peers: dict[str, _Peer] = {}
        self.foreign: set[str] = set()      # addresses heard beaconing under another key (logged once)
        self.strangers: dict[QTcpSocket, tuple[_Peer, float]] = {}  # callers yet to say who they are, since when
        self.server = QTcpServer(self)

        self.server.newConnection.connect(self._accept)
        self.server.listen(QHostAddress.SpecialAddress.AnyIPv4, 0)

        self.udp = QUdpSocket(self)
        self.udp_ok = self.udp.bind(QHostAddress.SpecialAddress.AnyIPv4, port,
                                    QUdpSocket.BindFlag.ShareAddress | QUdpSocket.BindFlag.ReuseAddressHint)

        self.udp.readyRead.connect(self._beacons)

        self._beat = QTimer(self, interval=BEACON_MS, timeout=self.beacon)

        self._beat.start()

        self._ping = QTimer(self, interval=PING_MS, timeout=self._pings)

        self._ping.start()
        QTimer.singleShot(0, self.beacon)

    def close(self) -> None:
        self._beat.stop()
        self._ping.stop()
        for p in list(self.peers.values()) + [h for h, _at in self.strangers.values()]:
            self._drop(p, quiet=True)

        self.peers.clear()
        self.udp.close()
        self.server.close()

    def linked(self) -> list[str]:
        return [d for d, p in self.peers.items() if p.up]

    # ----------------------------------------------------------- beacons
    def _beacon_bytes(self) -> bytes:
        return MAGIC + self.tag + seal(self.key, {"d": self.me, "p": self.server.serverPort(),
                                                  "n": self.name, "k": self.kind, "w": round(wall(), 3)})

    def beacon(self, to: tuple[str, int] | None = None) -> None:
        data = self._beacon_bytes()
        wide = [("255.255.255.255", PORT)] + [(b, PORT) for b in _broadcasts()] if self.wide else []
        targets = [to] if to else wide + self.hints + [
            (p.addr, PORT) for p in self.peers.values() if p.addr and not p.up and self.wide]

        for host, port in targets:
            self.udp.writeDatagram(data, QHostAddress(host), port)

    def _beacons(self) -> None:
        while self.udp.hasPendingDatagrams():
            dg = self.udp.receiveDatagram(2048)
            data = bytes(dg.data())

            if not data.startswith(MAGIC):
                continue

            if data[4:12] != self.tag:
                # Mild Connect under another key (a device paired elsewhere since): logged once each,
                # without the address.
                host = dg.senderAddress().toString().removeprefix("::ffff:")

                if host not in self.foreign and len(self.foreign) < FOREIGN_MAX and host not in _own_addresses():
                    self.foreign.add(host)
                    note("connect-other-key", heard=len(self.foreign))

                self.other.emit(data, host, int(dg.senderPort() or 0))
                continue

            m = unseal(self.key, data[12:])

            if not m or not isinstance(m.get("d"), str) or m["d"] == self.me:
                continue

            if not isinstance(m.get("w"), (int, float)) or abs(wall() - m["w"]) > FRESH + 3600:
                continue                # far-off clocks still pair; a beacon from yesterday does not

            d = m["d"][:16]
            host = dg.senderAddress().toString().removeprefix("::ffff:")
            p = self.peers.get(d)
            new = p is None

            if new:
                p = self.peers[d] = _Peer(d)

            p.name, p.kind = str(m.get("n") or "")[:40], str(m.get("k") or "")[:8]
            p.addr, p.port = host, int(m.get("p") or 0)

            # A beacon is not the link: refreshing `heard` from it kept a dead link "up"
            # for as long as the peer beaconed, and only the lower id redials.
            if new:
                self.beacon((host, dg.senderPort() or PORT))      # answer at once: no 3 s wait
                self.peers_changed.emit()

            self._maybe_dial(p)

    def _maybe_dial(self, p: _Peer) -> None:
        if p.sock is not None or not p.port or self.me > p.d:
            return                       # the lower id dials; the other waits for it

        if time.monotonic() - p.dialled < 2.0:
            return

        p.dialled = time.monotonic()
        s = QTcpSocket(self)

        self._wire(p, s)
        s.connected.connect(lambda p=p, s=s: self._hello(p) if p.sock is s else None)
        s.connectToHost(p.addr, p.port)

    def _accept(self) -> None:
        while self.server.hasPendingConnections():
            s = self.server.nextPendingConnection()

            if len(self.strangers) >= STRANGERS:
                s.abort()
                s.deleteLater()
                continue

            # Who it is comes in its hi; until then it is nobody's.
            holder = _Peer("")
            holder.sock = s

            self.strangers[s] = (holder, time.monotonic())

            s.readyRead.connect(lambda s=s, h=holder: self._read(h, s))
            s.disconnected.connect(lambda s=s, h=holder: self._closed(h, s))
            self._hello(holder)

    def _wire(self, p: _Peer, s: QTcpSocket) -> None:
        p.sock, p.buf, p.up, p.theirs, p.inn, p.out = s, b"", False, "", 0, 0
        p.mine = secrets.token_hex(8)

        s.readyRead.connect(lambda p=p, s=s: self._read(p, s))
        s.disconnected.connect(lambda p=p, s=s: self._closed(p, s))
        s.errorOccurred.connect(lambda _e, p=p, s=s: self._closed(p, s))

    def _hello(self, p: _Peer) -> None:
        self._frame(p.sock, {"t": "hi", "d": self.me, "n": self.name, "k": self.kind, "ch": p.mine, "v": 1})

    def _frame(self, s: QTcpSocket | None, obj: dict) -> None:
        if s is None or s.state() != QAbstractSocket.SocketState.ConnectedState:
            return

        blob = seal(self.key, obj)

        s.write(struct.pack("!I", len(blob)) + blob)

    def _read(self, p: _Peer, s: QTcpSocket) -> None:
        if p.sock is not s:
            return

        p.buf += bytes(s.readAll())
        while len(p.buf) >= 4:
            n = struct.unpack("!I", p.buf[:4])[0]

            if n > FRAME_MAX:
                s.abort()
                return

            if len(p.buf) < 4 + n:
                return

            blob, p.buf = p.buf[4:4 + n], p.buf[4 + n:]
            m = unseal(self.key, blob)

            if m is None:
                s.abort()               # not one of ours
                return

            p = self._take(p, s, m) or p

            if p.sock is not s:
                return

    def _take(self, p: _Peer, s: QTcpSocket, m: dict) -> _Peer | None:
        if m.get("t") == "hi":
            d = str(m.get("d") or "")[:16]

            if not d or d == self.me or not isinstance(m.get("ch"), str):
                s.abort()
                return None

            if not p.d:                 # an incoming link: now we know whose
                real = self.peers.get(d) or _Peer(d)

                if real.sock is not None and real.sock is not s:
                    old = real.sock
                    real.sock = None

                    old.abort()

                self.peers[d] = real

                self.strangers.pop(s, None)
                try:
                    s.readyRead.disconnect()
                    s.disconnected.disconnect()
                except TypeError:
                    pass

                real.sock, real.buf, real.mine = s, p.buf, p.mine
                real.out, real.inn = 0, 0

                s.readyRead.connect(lambda r=real, s=s: self._read(r, s))
                s.disconnected.connect(lambda r=real, s=s: self._closed(r, s))
                if not real.addr:
                    real.addr = s.peerAddress().toString().removeprefix("::ffff:")

                p = real

            p.theirs = m["ch"][:32]
            p.name, p.kind = str(m.get("n") or p.name)[:40], str(m.get("k") or p.kind)[:8]
            was = p.up
            p.up, p.heard = True, time.monotonic()

            if not was:
                note("connect-lan-up", d=p.d, name=p.name)
                self.peers_changed.emit()
                self._ping_one(p)

            return p

        # Everything after hi: for this link only, in order (a frame replayed from another fails).
        if not p.up or m.get("re") != p.mine or not isinstance(m.get("s"), int) or m["s"] <= p.inn:
            return p

        p.inn = m["s"]
        p.heard = time.monotonic()
        t = m.get("t")

        if t == "ping":
            self.send(p.d, {"t": "pong", "w": m.get("w"), "x": round(wall(), 4)})
        elif t == "pong":
            sent, back, x = m.get("w"), wall(), m.get("x")

            if isinstance(sent, (int, float)) and isinstance(x, (int, float)) and 0 <= back - sent < 5:
                p.trips = (p.trips + [(back - sent, x - (sent + back) / 2.0)])[-8:]
                p.offset = min(p.trips)[1]
        else:
            self.got.emit(p.d, m)

        return p

    def send(self, d: str, obj: dict) -> bool:
        p = self.peers.get(d)

        if p is None or not p.up:
            return False

        p.out += 1
        self._frame(p.sock, {**obj, "re": p.theirs, "s": p.out})
        return True

    def _ping_one(self, p: _Peer) -> None:
        self.send(p.d, {"t": "ping", "w": round(wall(), 4)})

    def _pings(self) -> None:
        now = time.monotonic()

        for holder, since in list(self.strangers.values()):
            if now - since > HI_WAIT:
                self._drop(holder)

        for p in list(self.peers.values()):
            if p.up and now - p.heard > PEER_GONE:
                self._drop(p)
            elif p.up:
                self._ping_one(p)
            elif p.sock is None:
                self._maybe_dial(p)

    def _closed(self, p: _Peer, s: QTcpSocket) -> None:
        if p.sock is not s:
            return

        self._drop(p)

    def _drop(self, p: _Peer, quiet: bool = False) -> None:
        s, p.sock = p.sock, None
        was = p.up
        p.up, p.trips = False, []

        if s is not None:
            self.strangers.pop(s, None)
            s.abort()
            s.deleteLater()

        if was and not quiet:
            note("connect-lan-down", d=p.d)
            self.peers_changed.emit()
