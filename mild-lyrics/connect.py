"""Mild Connect: this computer and paired phones or computers share one player. One device plays;
the others show its song, lyrics and queue, steer it, and can take the playing over. Paired by a key
both keep (no account); found on the local network first, through the Worker's Connect room when not.
Notes: docs/notes/mild-lyrics/connect.md."""

from __future__ import annotations

import base64
import json
import re
import os
import pathlib
import platform
import secrets
import socket
import struct
import time
import zlib
from collections import deque

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket, QUdpSocket, QAbstractSocket, QNetworkInterface

import listen_along as LN

KIND = b"connect"
PORT = 45261                # the beacons' UDP port, the same on every device
BEACON_MS = 3000            # a beacon this often while on
MAGIC = b"MLC1"
FRESH = 30.0                # seconds a beacon or a Worker message stays believable
PEER_GONE = 12.0            # a LAN peer silent this long (no frame, no beacon) is gone
PING_MS = 4000              # LAN ping, for the clock and to notice a dead link
TICK_MS = 250
KEEP_ALIVE = 25.0           # the active device's state again after this long, on the LAN
SEND_GAP = 0.4              # seconds between two states, at least
JUMP = 0.2                  # a place this far from where the last state said: a seek
DRIFT = 0.08                # the place the others carry forward strays this far from ours: sent again
FRAME_MAX = 1 << 20
ROWS = 30                   # songs of the queue sent along
CLOUD_MAX = 48 * 1024
CLOUD_BUDGET = 50           # messages a minute over the Worker (it closes a socket past 60)
SEEN = 256
HAND_WAIT = 20.0            # a song handed here that has not started by then is let go
HAND_SURE = 15.0            # a hand-off neither answered nor followed by a state by then: played on here
STALE = 70.0                # the device that plays, silent this long (KEEP_ALIVE missed twice): gone
IDLE_TAKE = 4.0             # playing here while the device said to play has been paused this long: ours
CUT = 120

_log = [None]


def note(event: str, **kw) -> None:
    if _log[0] is not None:
        try:
            _log[0](event, **kw)
        except Exception:                                   # noqa: BLE001
            pass


def _compact(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def wall() -> float:
    return time.time()


def song_key(title: str, artist: str) -> str:
    """The window's id for a song with no Spotify id (lyrics_gui.song_key, stream_source.song_key)."""
    import hashlib
    return hashlib.sha1(f"{title} {artist}".encode("utf-8")).hexdigest()[:22]


def code_of(key: bytes) -> str:
    return "ml-connect:" + LN.code_of(key)


def link_of(key: bytes) -> str:
    """The QR code's link: the Worker's page, which opens the phone app. The code rides after
    '#', which a browser never sends, so the Worker serving the page never sees it."""
    return f"{LN.DP.ART_HOST.rstrip('/')}/c#{LN.code_of(key)}"


def read_code(text: str) -> bytes | None:
    import re
    m = re.search(r"(?:ml-connect:|mild-lyrics://connect/?|/c#)([A-Za-z0-9_-]{43})", text or "")
    if not m:
        return None
    try:
        got = base64.urlsafe_b64decode(m.group(1) + "=")
    except ValueError:
        return None
    return got if len(got) == 32 else None


def seal(key: bytes, obj: dict) -> bytes:
    return LN.seal(key, _compact(obj), KIND)


def unseal(key: bytes, blob: bytes) -> dict | None:
    raw = LN.unseal(key, blob, KIND)
    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        return None
    return got if isinstance(got, dict) else None


def pack_text(text: str) -> str:
    return base64.b64encode(zlib.compress(text.encode(), 9)).decode()


def unpack_text(z: str) -> str:
    try:
        return zlib.decompress(base64.b64decode(z), bufsize=1 << 16).decode()
    except (ValueError, zlib.error, UnicodeDecodeError):
        return ""


def doc_meta(body) -> dict:
    """A lyrics document's own fields besides its lines (source, writers, maker, how it was made),
    which TTML does not carry: sent beside it so the other device credits it the same way."""
    import lyric_doc as SPY
    out = {}
    for k, v in (SPY.payload(body).items() if body is not None else []):
        if k in ("Content", "Lines") or not isinstance(k, str):
            continue
        try:
            if len(json.dumps(v, ensure_ascii=False)) <= 4000:
                out[k] = v
        except (TypeError, ValueError):
            pass
    try:
        import lyric_sources as LS
        if body is not None and LS.spicy_made(body):
            out["_spicy"] = True       # the other end keeps Spicy Lyrics' terms too (no export)
    except Exception:                                    # noqa: BLE001
        pass
    return out


def same_credits(t: dict, title: str, artist: str) -> bool:
    """Whether a track credits the same people as a song asked for by name: its artists and any
    "(feat. X)" in the title (stream_source's own rule for telling a guest's version apart)."""
    import stream_source as SS
    have = SS._credits(t.get("artist") or "") | SS._feat_credits(t.get("title") or "")
    want = SS._credits(artist) | SS._feat_credits(title)
    return have == want


def song_row(t: dict) -> dict:
    """A song as it goes between devices: names, length and whichever ids it has."""
    row = {"t": str(t.get("title") or t.get("name") or "")[:CUT],
           "a": str(t.get("artist") or t.get("sub") or "")[:CUT],
           "l": str(t.get("album") or "")[:CUT],
           "len": round(float(t.get("ms") or 0) / 1000.0, 1)}
    for k, src in (("yt", "yt"), ("sp", "spotify"), ("isrc", "isrc")):
        v = str(t.get(src) or "")
        if v:
            row[k] = v
    art = str(t.get("art") or "")
    if art.startswith("https://") and len(art) <= 300:
        row["art"] = art
    # How the sender plays it: a stream plays as a stream on the other side, never as a file there.
    src = t.get("src") if t.get("lan") else ("s" if t.get("stream") else "f" if t.get("path") else "")
    if src in ("s", "f"):
        row["src"] = src
    return row


# ------------------------------------------------------------------ the key, kept
class Store:
    """config/connect.json: the key, this device's id and name, on or off, the devices seen."""

    def __init__(self, path: pathlib.Path | None) -> None:
        self.path = path
        self.key = b""
        self.me = secrets.token_hex(8)
        self.name = (platform.node() or "Computer").split(".")[0][:40]
        self.on = False
        self.cloud = True
        self.known: dict[str, dict] = {}     # id -> {name, kind}
        self.load()

    def load(self) -> None:
        if self.path is None:
            return
        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        k = read_code(str(got.get("key") or ""))
        self.key = k or b""
        self.me = str(got.get("me") or self.me)[:16]
        self.name = str(got.get("name") or self.name)[:40]
        self.on = bool(got.get("on")) and bool(self.key)
        self.cloud = got.get("cloud", True) is not False
        known = got.get("known")
        self.known = {str(d): {"name": str(v.get("name") or "")[:40], "kind": str(v.get("kind") or "")[:8]}
                      for d, v in (known.items() if isinstance(known, dict) else [])
                      if isinstance(v, dict)}

    def save(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"key": code_of(self.key) if self.key else "", "me": self.me,
                                       "name": self.name, "on": self.on, "cloud": self.cloud,
                                       "known": self.known}, indent=1), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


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

    def __init__(self, key: bytes, me: str, name: str, kind: str = "pc", port: int = PORT,
                 hints: list[tuple[str, int]] | None = None, parent=None) -> None:
        super().__init__(parent)
        self.key, self.me, self.name, self.kind = key, me, name, kind
        self.tag = LN._derive(key, b"lan", 8, KIND)
        self.port = port
        self.hints = list(hints or [])      # extra beacon targets (tests; known addresses)
        self.peers: dict[str, _Peer] = {}
        self.foreign: set[str] = set()      # addresses heard beaconing under another key (logged once)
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
        for p in list(self.peers.values()):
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
        targets = [to] if to else [("255.255.255.255", PORT)] + [(b, PORT) for b in _broadcasts()] + self.hints + [
            (p.addr, PORT) for p in self.peers.values() if p.addr and not p.up]
        for host, port in targets:
            self.udp.writeDatagram(data, QHostAddress(host), port)

    def _beacons(self) -> None:
        while self.udp.hasPendingDatagrams():
            dg = self.udp.receiveDatagram(2048)
            data = bytes(dg.data())
            if not data.startswith(MAGIC):
                continue
            if data[4:12] != self.tag:
                # Mild Connect under another key (a device paired elsewhere since): said once per address.
                host = dg.senderAddress().toString().removeprefix("::ffff:")
                if host not in self.foreign and host not in _own_addresses():
                    self.foreign.add(host)
                    note("connect-other-key", addr=host)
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
            # Who it is comes in its hi; until then it is nobody's.
            holder = _Peer("")
            holder.sock = s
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
            s.abort()
            s.deleteLater()
        if was and not quiet:
            note("connect-lan-down", d=p.d)
            self.peers_changed.emit()


# ------------------------------------------------------------------ the Worker
class Cloud(QObject):
    """The Worker's Connect room: every peer's message goes to every other. Used for the peers the
    local network does not reach. Sealed like the LAN's; a message carries the room's time."""
    got = pyqtSignal(str, dict)
    peers_changed = pyqtSignal()

    def __init__(self, key: bytes, me: str, base: str = "", parent=None) -> None:
        super().__init__(parent)
        self.key, self.me = key, me
        self.room = LN.room_of(key, KIND)
        self.offset = 0.0               # the room's clock minus ours
        self.count = 0
        self.why = ""
        self.seen: deque = deque(maxlen=SEEN)
        self.out: deque = deque()
        self.heard: dict[str, float] = {}       # peer -> monotonic of last message
        self.names: dict[str, tuple[str, str]] = {}
        self.link = LN.Link(self.room, url=f"{(base or LN.WORKER).rstrip('/')}/connect/{self.room}?d={me}",
                            parent=self)
        self.link.ready.connect(self._ready)
        self.link.clocked.connect(self._clocked)
        self.link.got.connect(self._got)
        self.link.said.connect(self._said)
        self.link.failed.connect(self._failed)

    def close(self) -> None:
        self.link.close()

    @property
    def up(self) -> bool:
        return self.link.up

    def _ready(self, offset: float) -> None:
        self.offset, self.why = offset, ""
        for i in range(3):
            QTimer.singleShot(400 * i, self.link.time_room)

    def _clocked(self, offset: float) -> None:
        self.offset = offset

    def _said(self, msg: dict) -> None:
        if msg.get("t") in ("n", "you") and isinstance(msg.get("n"), int):
            self.count = msg["n"]
            self.peers_changed.emit()

    def _failed(self, why: str) -> None:
        self.why = LN.plain(why)
        note("connect-cloud-failed", why=self.why)
        self.peers_changed.emit()

    def send(self, obj: dict) -> bool:
        now = time.monotonic()
        while self.out and now - self.out[0] > 60:
            self.out.popleft()
        if len(self.out) >= CLOUD_BUDGET and obj.get("t") not in ("hand", "take", "cmd"):
            return False
        # One plain byte first: 1, a state the room keeps for whoever joins next; 0, passed on once.
        blob = bytes([1 if obj.get("t") == "st" else 0]) + seal(
            self.key, {**obj, "d": self.me, "rt": round((wall() + self.offset) * 1000)})
        if len(blob) > CLOUD_MAX:
            return False
        if self.link.send(blob):
            self.out.append(now)
            return True
        return False

    def _got(self, blob: bytes) -> None:
        blob = blob[1:]                 # the room's keep-or-pass byte
        if blob[:16] in self.seen:
            return
        m = unseal(self.key, blob)
        if not m or not isinstance(m.get("d"), str) or m["d"] == self.me:
            return
        rt = m.get("rt")
        if not isinstance(rt, (int, float)) or abs((wall() + self.offset) - rt / 1000.0) > FRESH:
            if m.get("t") != "st":      # a kept state handed to a joiner may be old: still the state
                return
        self.seen.append(blob[:16])
        d = m["d"][:16]
        self.heard[d] = time.monotonic()
        # Its wall clock minus ours, from its own stamp and the room's: what its "at"s mean here.
        if isinstance(m.get("w"), (int, float)) and isinstance(rt, (int, float)):
            m["_off"] = m["w"] - (rt / 1000.0 - self.offset)
        self.got.emit(d, m)


# ------------------------------------------------------------------ the session
class Connect(QObject):
    """One player across the paired devices. `view` is the lyrics window."""
    changed = pyqtSignal()
    _lyrics_done = pyqtSignal(object)        # (key, body, lines, source), from the reading thread

    def __init__(self, view, path: pathlib.Path | None = None, base: str = "") -> None:
        super().__init__(view)
        self.v = view
        self.base = base
        self.store = Store(path)
        self.lan: Lan | None = None
        self.cloud: Cloud | None = None
        self.hints: list[tuple[str, int]] = []
        self.port = PORT
        self.devices: dict[str, dict] = {}      # id -> {name, kind, via, off, seen}
        self.active = ""                         # who plays: our id, a peer's, or ""
        self.since = 0.0                         # when the active device became so (its wall clock, as ours)
        self.state: dict | None = None           # the active peer's last state, with "_mono", "_off"
        self.lyrics: dict | None = None          # {"k", "body", "lines"} of the active peer's song
        self.queue_rows: list = []
        self._sent: dict | None = None
        self._sent_at = 0.0
        self._lk_sent = ""
        self._qk_sent = ""
        self._hand: tuple | None = None          # (rows, pos, playing, since mono) handed to us
        self._handing: tuple | None = None       # (device, hand id, mono, player) we handed to, unanswered
        self._active_heard = 0.0                 # mono of the active peer's last state
        self._was_playing = False
        self._active_seen = ""                   # who was active at the last tick
        self._idle_at = 0.0                      # mono since the active peer has said it is paused, or 0
        self._seen_cmd: deque = deque(maxlen=SEEN)
        self._here = False
        self._tick = QTimer(self, interval=TICK_MS, timeout=self.tick)
        self._lyrics_done.connect(lambda got: self._lyrics_read(*got))
        if self.store.on and self.store.key:
            QTimer.singleShot(0, self.start)

    # ------------------------------------------------------------ the key
    @property
    def key(self) -> bytes:
        return self.store.key

    def paired(self) -> bool:
        return bool(self.store.key)

    def code(self) -> str:
        return code_of(self.store.key) if self.store.key else ""

    def link(self) -> str:
        return link_of(self.store.key) if self.store.key else ""

    def new_key(self) -> str:
        """A fresh key: the devices that had the old one are left behind (they keep it, unheard)."""
        self.stop()
        self.store.key, self.store.known = secrets.token_bytes(32), {}
        self.store.on = True
        self.store.save()
        self.start()
        return self.code()

    def use_code(self, text: str) -> bool:
        """Join the devices that hold this key. The devices paired here so far are told to come along
        ("key", sealed with the old key), so pairing a new device joins everyone into one group
        instead of trading one for the other."""
        k = read_code(text)
        if k is None:
            return False
        moving = bool(self.store.key) and k != self.store.key
        self.stop(move_to=k if moving else None)
        self.store.key, self.store.on = k, True
        self.store.save()
        self.start()
        return True

    def _move_to(self, d: str, z) -> None:
        """The others moved to a new key: follow them (after this message is done with)."""
        try:
            k = bytes.fromhex(str(z))
        except ValueError:
            return
        if len(k) != 32 or k == self.store.key:
            return
        note("connect-moved", by=d, name=self.name_of(d))

        def go():
            self.stop(keep_on=True)
            self.store.key, self.store.on = k, True
            self.store.save()
            self.start()
        QTimer.singleShot(0, go)

    def forget_device(self, d: str) -> None:
        """Drop a paired device that is not seen right now (a phone reinstalled under a new
        id leaves its old one behind). One still around comes back when it is next heard."""
        if d == self.store.me or (self.devices.get(d) or {}).get("via"):
            return
        self.store.known.pop(d, None)
        self.devices.pop(d, None)
        self.store.save()
        self.changed.emit()

    def forget(self) -> None:
        self.stop()
        self.store.key, self.store.on, self.store.known = b"", False, {}
        self.store.save()
        self.changed.emit()

    # ------------------------------------------------------------ on and off
    def on(self) -> bool:
        return self.lan is not None

    def start(self) -> bool:
        if self.on() or not self.store.key:
            return self.on()
        self.store.on = True
        self.store.save()
        self.lan = Lan(self.store.key, self.store.me, self.store.name, "pc", self.port, self.hints, self)
        self.lan.got.connect(lambda d, m: self._got(d, m, "lan"))
        self.lan.peers_changed.connect(self._peers_changed)
        if self.store.cloud and not LN.MISSING:
            try:
                self.cloud = Cloud(self.store.key, self.store.me, self.base, self)
                self.cloud.got.connect(lambda d, m: self._got(d, m, "cloud"))
                self.cloud.peers_changed.connect(self._peers_changed)
                self.cloud.link.ready.connect(lambda _o: QTimer.singleShot(300, self._hello_cloud))
            except Exception as e:                   # noqa: BLE001
                note("connect-cloud-error", why=str(e))
                self.cloud = None
        self._tick.start()
        note("connect-on", me=self.store.me, lan=self.lan.udp_ok)
        self.changed.emit()
        return True

    def stop(self, keep_on: bool = False, move_to: bytes | None = None) -> None:
        """Disconnect; the key stays, so Connect again joins the same devices. [move_to]: a new key the
        devices paired so far are told to follow."""
        if move_to and (self.lan is not None or self.cloud is not None):
            self._broadcast({"t": "key", "z": move_to.hex()})
        if self.lan is not None or self.cloud is not None:
            self._broadcast({"t": "bye"})
        self._tick.stop()
        for t in (self.lan, self.cloud):
            if t is not None:
                t.close()
                t.deleteLater()
        self.lan = self.cloud = None
        self._leave_remote()
        self.devices.clear()
        self.active = "" if self.active != self.store.me else self.active
        if not keep_on:
            self.store.on = False
            self.store.save()
        self.changed.emit()

    def set_cloud(self, on: bool) -> None:
        self.store.cloud = bool(on)
        self.store.save()
        if self.on():
            self.stop(keep_on=True)
            self.start()

    def rename(self, name: str) -> None:
        self.store.name = (name.strip() or self.store.name)[:40]
        self.store.save()
        if self.on():
            self.stop(keep_on=True)
            self.start()

    def said(self) -> str:
        if not self.store.key:
            return "not paired"
        if not self.on():
            return "disconnected"
        n = len([d for d in self.devices.values() if d.get("via")])
        if n:
            who = self.name_of(self.active) if self.active and self.active != self.store.me else ""
            return f"{n} device{'s' if n != 1 else ''}" + (f" · playing on {who}" if who else "")
        if self.cloud is not None and self.cloud.why:
            return f"looking on this network · {self.cloud.why}"
        return "looking for your devices…"

    def name_of(self, d: str) -> str:
        if d == self.store.me:
            return self.store.name
        return (self.devices.get(d) or self.store.known.get(d) or {}).get("name") or "another device"

    def device_list(self) -> list[dict]:
        """For the menu: this one first, then the others seen, with whether each plays."""
        out = [{"d": self.store.me, "name": self.store.name, "kind": "pc", "here": True,
                "on": True, "active": self.active == self.store.me}]
        for d, info in sorted(self.store.known.items(), key=lambda kv: kv[1].get("name", "")):
            live = self.devices.get(d) or {}
            out.append({"d": d, "name": live.get("name") or info.get("name") or "a device",
                        "kind": live.get("kind") or info.get("kind") or "", "here": False,
                        "on": bool(live.get("via")), "active": self.active == d})
        return out

    # ------------------------------------------------------------ peers
    def _peers_changed(self) -> None:
        lan = set(self.lan.linked()) if self.lan is not None else set()
        for d, p in (self.lan.peers.items() if self.lan is not None else []):
            if p.up:
                if (self.devices.get(d) or {}).get("via") != "lan" and self.active == self.store.me:
                    self._sent, self._lk_sent, self._qk_sent = None, "", ""   # it hears all of it
                self._saw(d, p.name, p.kind, "lan", p.offset)
        for d, info in self.devices.items():
            if info.get("via") == "lan" and d not in lan:
                cloud_seen = self.cloud is not None and time.monotonic() - self.cloud.heard.get(d, -1e9) < 90
                info["via"] = "cloud" if cloud_seen else ""
                if not info["via"] and d == self.active:
                    self._active_gone(d)
        self.changed.emit()

    def _saw(self, d: str, name: str, kind: str, via: str, off: float | None = None) -> None:
        info = self.devices.setdefault(d, {})
        if via == "lan" or info.get("via") != "lan":
            info["via"] = via
        if name:
            info["name"] = name
        if kind:
            info["kind"] = kind
        if off is not None and (via == "lan" or info.get("via") == via):
            info["off"] = off
        info["seen"] = time.monotonic()
        k = self.store.known.get(d)
        if k is None or (name and k.get("name") != name):
            self.store.known[d] = {"name": name or (k or {}).get("name", ""), "kind": kind or (k or {}).get("kind", "")}
            self.store.save()

    def _hello_cloud(self) -> None:
        if self.cloud is not None:
            self.cloud.send({"t": "hi", "n": self.store.name, "k": "pc", "w": round(wall(), 3)})

    def _via(self, d: str) -> str:
        if self.lan is not None and d in self.lan.linked():
            return "lan"
        # Not on the network this moment (a Wi-Fi link drops now and then): every device of ours is in
        # the Worker's room too, so a message for it goes there rather than nowhere.
        return "cloud" if self.cloud is not None and self.cloud.up else ""

    def _send(self, d: str, obj: dict) -> bool:
        obj = {**obj, "to": d, "w": round(wall(), 3)}
        via = self._via(d)
        if via == "lan":
            return self.lan.send(d, obj)
        if via == "cloud":
            return self.cloud.send(obj)
        return False

    def _broadcast(self, obj: dict) -> None:
        obj = {**obj, "w": round(wall(), 3)}
        far = False
        for d in list(self.devices):
            via = self._via(d)
            if via == "lan":
                self.lan.send(d, obj)
            elif via == "cloud":
                far = True
        if far or (obj.get("t") == "st" and self.cloud is not None and self.cloud.up
                   and not self.devices):
            if self.cloud is not None and self.cloud.up:
                self.cloud.send(obj)

    # ------------------------------------------------------------ hearing
    def _got(self, d: str, m: dict, via: str) -> None:
        if m.get("to") not in (None, self.store.me):
            return
        t = m.get("t")
        off = m.pop("_off", None)
        if via == "lan" and self.lan is not None and d in self.lan.peers:
            off = self.lan.peers[d].offset
        if t == "hi":
            self._saw(d, str(m.get("n") or ""), str(m.get("k") or ""), via, off)
        else:
            self._saw(d, str(m.get("n") or "") if t == "st" else "", "", via, off)
        if t == "hi":
            if via == "cloud":
                if not m.get("re"):     # answer once, so it learns our name
                    self.cloud.send({"t": "hi", "n": self.store.name, "k": "pc", "re": 1,
                                     "w": round(wall(), 3)})
            if self.active == self.store.me:
                self._sent = None       # it hears our state at the next tick
                self._lk_sent = self._qk_sent = ""
            self.changed.emit()
        elif t == "bye":
            info = self.devices.get(d)
            if info is not None and via == (info.get("via") or via):
                info["via"] = ""
            if d == self.active:
                self._active_gone(d)
            self.changed.emit()
        elif t == "st":
            self._their_state(d, m)
        elif t == "lyr":
            self._their_lyrics(d, m)
        elif t == "que":
            if d == self.active and isinstance(m.get("rows"), list):
                self.queue_rows = [r for r in m["rows"][:ROWS] if isinstance(r, dict)]
                self.changed.emit()
        elif t == "cmd":
            self._command(d, m)
        elif t == "hand":
            if m.get("n"):
                self._send(d, {"t": "got", "n": m["n"]})     # at once: the sender stops waiting
            self._handed(d, m)
        elif t == "got":
            if self._handing is not None and self._handing[0] == d and self._handing[1] == m.get("n"):
                self._handing = None
                self._active_heard = time.monotonic()    # its first state is on the way
        elif t == "key":
            self._move_to(d, m.get("z"))
        elif t == "take":
            to = str(m.get("x") or d)
            if self.active == self.store.me:
                self.hand_to(to)

    def _their_state(self, d: str, m: dict) -> None:
        since = m.get("since")
        if not isinstance(since, (int, float)):
            return
        off = (self.devices.get(d) or {}).get("off") or 0.0
        since_here = since - off
        if self.active == self.store.me and since_here < self.since:
            self._sent = None           # we took over after it did: it hears so at the next tick
            return
        if self.active != d:
            note("connect-active", dev=d, was=self.active)
        if self.active == self.store.me:
            self._stand_down()
        self.active, self.since = d, since_here
        self._active_heard = time.monotonic()
        if self._handing is not None and self._handing[0] == d:
            self._handing = None                # it plays: the hand-off landed (an older build sends no "got")
        m["_mono"] = time.monotonic()
        m["_off"] = off
        old = self.state
        self.state = m
        if old is None or (old.get("k") != m.get("k")):
            if self.lyrics is not None and self.lyrics.get("k") != m.get("k"):
                self.lyrics = None
        self._show_remote()
        self.changed.emit()

    def _their_lyrics(self, d: str, m: dict) -> None:
        if d != self.active or not isinstance(m.get("z"), str):
            return
        ttml = unpack_text(m["z"])
        k = str(m.get("k") or "")
        if not ttml:
            self.lyrics = {"k": k, "body": None, "lines": None, "none": True}
            return
        import threading
        import lyric_sources as LS

        def work():
            try:
                body, lines = LS.read_pushed(ttml, self.v.fetcher.split, self.v.fetcher.threshold)
            except Exception:                                # noqa: BLE001
                body, lines = None, None
            meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            self._lyrics_done.emit((k, body, lines, meta))
        threading.Thread(target=work, name="connect-lyrics", daemon=True).start()

    def _lyrics_read(self, k: str, body, lines, meta: dict) -> None:
        if self.state is None or self.state.get("k") != k:
            return
        if isinstance(body, dict) and meta:
            # The sender's own document fields (its source, writers, maker): TTML has no room for them.
            import lyric_doc as SPY
            doc = SPY.payload(body)
            for key, val in meta.items():
                if isinstance(key, str) and key not in ("Content", "Lines"):
                    doc[key] = val
        self.lyrics = {"k": k, "body": body, "lines": lines}
        tid = self.v.clock.tid
        if tid and tid == self.remote_tid() and lines:
            self.v.on_lyrics(tid, lines, body, force=True)

    def remote_tid(self) -> str:
        """The window's id for the other device's song: its Spotify id where it sent one (the very
        version, what Spicy Lyrics is asked by), else the name key every player without one gets."""
        st = self.state
        if not st or self.active in ("", self.store.me):
            return ""
        sp = str(st.get("sp") or "")
        if re.fullmatch(r"[A-Za-z0-9]{22}", sp) and not re.fullmatch(r"[0-9a-f]{22}", sp):
            return sp
        return song_key(st.get("title") or "", st.get("artist") or "")

    def transport_reading(self, want_volume: bool) -> dict | None:
        """The playing device as the window's transport reads a player (LocalOverlay, when pinned)."""
        r = self.reading()
        if r is None:
            return None
        return {"tid": self.remote_tid(), "status": "Playing" if r["playing"] else "Paused",
                "pos": r["pos"], "at": r["at"], "volume": r["volume"] if want_volume else None,
                "who": self.WHO, "grain": 0.0, "clocked": r["playing"], "kind": "music",
                "meta": {"title": r["title"], "artist": r["artist"], "album": r["album"],
                         "album_artist": "", "art": r["art"], "length": r["length"], "url": ""}}

    def lyrics_for(self, tid: str):
        """(body, lines) the playing device sent for this song, when the window follows it."""
        lz = self.lyrics
        if lz and lz.get("lines") and tid and tid == self.remote_tid():
            return lz["body"], lz["lines"]
        return None

    def _active_gone(self, d: str) -> None:
        if self.active == d:
            note("connect-active-gone", dev=d)
            self.active = ""
            self._leave_remote()

    # ------------------------------------------------------------ the remote player here
    WHO = "plugin:connect"

    def reading(self) -> dict | None:
        """The playing device, as plugins.players() hears a plugin's player."""
        st = self.state
        if not st or self.active in ("", self.store.me) or not self.on():
            return None
        if not (self.devices.get(self.active) or {}).get("via"):
            return None
        playing = bool(st.get("playing"))
        off = st.get("_off") or 0.0
        at_wall = float(st.get("at") or 0.0) - off
        pos = float(st.get("pos") or 0.0)
        if playing:
            pos += max(0.0, wall() - at_wall)
        length = float(st.get("len") or 0.0)
        if length:
            pos = min(pos, length)
        rows = tuple({"title": r.get("t", ""), "artist": r.get("a", ""), "album": r.get("l", ""),
                      "length": float(r.get("len") or 0.0), "url": "", "art": r.get("art", "")}
                     for r in self.queue_rows)
        fx = st.get("fx") if isinstance(st.get("fx"), dict) else None
        return {"title": str(st.get("title") or ""), "artist": str(st.get("artist") or ""),
                "fx": fx,                                       # the playing device's Stereo Enhancer
                "album": str(st.get("album") or ""), "album_artist": "",
                "art": str(st.get("art") or ""), "url": "", "length": length, "pos": pos,
                "playing": playing, "volume": st.get("vol") if isinstance(st.get("vol"), (int, float)) else None,
                "app": f"Mild Lyrics on {self.name_of(self.active)}", "path": "", "mt": 0.0,
                "identify": False, "queue": rows, "at": time.perf_counter()}

    def command(self, name: str, value=None) -> None:
        """The window's PlayPause/Next/Previous/seek/volume, for the playing device."""
        if self.active in ("", self.store.me):
            raise RuntimeError("nothing plays on another device")
        c = {"PlayPause": "toggle", "Next": "next", "Previous": "prev",
             "seek": "seek", "volume": "vol", "fx": "fx"}.get(name)
        if c is None:
            return
        msg = {"t": "cmd", "c": c, "n": secrets.token_hex(6)}
        if c == "fx":                   # value: True/False (on, off), or a preset's name (on, with it)
            if isinstance(value, str):
                msg["p"] = value[:60]
                value = 1.0
            value = 1.0 if value else 0.0
        if value is not None:
            msg["x"] = float(value)
        self._send(self.active, msg)

    def _show_remote(self) -> None:
        """Have the window follow the playing device (it is listed as a player while it plays)."""
        io = getattr(self.v.clock, "io", None)
        if io is not None and hasattr(io, "pin"):
            io.remote = self             # read and steered in front of everything (LocalOverlay._remote)
        pin = getattr(io, "pin", None)
        if callable(pin) and getattr(io, "pinned", None) != self.WHO:
            try:
                pin(self.WHO, f"Mild Lyrics on {self.name_of(self.active)}")
            except Exception:                                # noqa: BLE001
                pass

    def _leave_remote(self) -> None:
        self.state, self.lyrics, self.queue_rows = None, None, []
        io = getattr(self.v.clock, "io", None)
        if getattr(io, "pinned", None) == self.WHO:
            try:
                io.pin(None)
            except Exception:                                # noqa: BLE001
                pass

    # ------------------------------------------------------------ playing here
    def _own(self) -> tuple | None:
        """(track, local player) when Mild Lyrics' own player is the one followed and has a song."""
        lp = getattr(self.v, "local_player", None)
        io = getattr(self.v.clock, "io", None)
        if lp is None or not getattr(io, "mine", lambda: False)():
            return None
        t = lp.current
        if not t:
            return None
        return (lp.seen(t) if not t.get("stream") and hasattr(lp, "seen") else t), lp

    def _rows_here(self, lp, n: int = ROWS) -> list[dict]:
        out = []
        for t in lp.queue[lp.idx + 1:lp.idx + 1 + n]:
            t = lp.seen(t) if not t.get("stream") and hasattr(lp, "seen") else t
            out.append(self._row_of(t))
        return out

    def _row_of(self, t: dict) -> dict:
        row = song_row(t)
        path = t.get("path")
        if t.get("lan") and str(path or "").startswith("http://"):
            row["url"] = path               # the first device's own link, not one more hop through here
            return row
        if path and not t.get("stream") and not row.get("isrc") and not row.get("yt"):
            url = self._serve(path)
            if url:
                row["url"] = url
        return row

    def _serve(self, path: str) -> str:
        """A local file, for a device on this network that has no copy: cast.py's server."""
        try:
            import cast as CA
            if getattr(self, "_files", None) is None:
                peer = next((p.addr for p in (self.lan.peers.values() if self.lan else []) if p.up), "")
                self._files = CA.Lan(CA.lan_ip(peer or "192.168.0.1"))
                self._files.KEEP = 300      # a whole handed queue's files, not casting's newest four
            return self._files.url_for(path)
        except Exception:                                    # noqa: BLE001
            return ""

    def _key_of(self, t: dict) -> str:
        return song_key(str(t.get("title") or ""), str(t.get("artist") or ""))

    def _my_state(self) -> dict | None:
        own = self._own()
        if own is None:
            return None
        t, lp = own
        st = self.v.plugin_state()
        row = song_row(t)
        tid = str(st.get("tid") or "")
        if not tid:
            return None
        # The song as the window has it -- the version it identified (its card, its Spotify id), which
        # is what its lyrics were found for -- not the queue row's own words, which can name another
        # version. `k` is the window's id for it, the same one the lyrics are sent under.
        card = self._card_is(t, st)
        sp = str((st.get("spotify") or st.get("spotify_match") if card else "") or row.get("sp") or "")
        out = {"t": "st", "k": tid, "title": str((st.get("title") if card else "") or row["t"])[:CUT],
               "artist": str((st.get("artist") if card else "") or row["a"])[:CUT],
               "album": str((st.get("album") if card else "") or row["l"])[:CUT],
               "len": round(float(st.get("length") or row["len"] or 0.0), 2),
               "pos": round(float(st.get("pos") or 0.0), 3), "at": round(wall(), 3),
               "playing": bool(st.get("playing")), "since": round(self.since, 3),
               "n": self.store.name, "k2": "pc"}
        for k in ("yt", "isrc", "art"):
            if row.get(k):
                out[k] = row[k]
        if sp:
            out["sp"] = sp
        art = str(st.get("art") or "")
        if art.startswith("https://") and len(art) <= 300:
            out["art"] = art
        if isinstance(st.get("volume"), (int, float)):
            out["vol"] = round(float(st["volume"]), 3)
        fx = self._fx_here()
        if fx is not None:
            out["fx"] = fx
        lk = self._lyrics_key()
        if lk:
            out["lk"] = lk
        out["qk"] = self._queue_key(lp)
        return out

    def _fx_here(self) -> dict | None:
        """This device's Stereo Enhancer for the others: on, and the preset's name."""
        try:
            fx = self.v.homep().fx
            return {"on": bool(self.v.fx_on), "p": fx.preset_name()[:60]}
        except Exception:                                    # noqa: BLE001  (no home page yet)
            return None

    def _fx_set(self, on: bool, preset: str = "") -> None:
        """Another device switched this one's enhancer (and maybe picked a preset of this one's)."""
        try:
            fx = self.v.homep().fx
        except Exception:                                    # noqa: BLE001
            return
        if on and preset:
            fx.use_preset(preset)           # one this device has; another name changes nothing
        if bool(self.v.fx_on) != on:
            fx.toggle(on)

    @staticmethod
    def _card_is(t: dict, st: dict) -> bool:
        """Whether the window's card for the song playing names this very version of the track:
        the same people credited (a guest's single is another version)."""
        title, artist = str(st.get("title") or ""), str(st.get("artist") or "")
        return bool(title) and same_credits(t, title, artist)

    def _lyrics_key(self) -> str:
        body = getattr(self.v, "body", None)
        origin = getattr(self.v, "_origin", None)
        tid = self.v.clock.tid or ""
        if body is None or not origin or origin[0] != tid:
            return ""           # what is on screen is still the last song's
        return f"{tid}:{id(body):x}"

    def _queue_key(self, lp) -> str:
        ids = [self._key_of(t) for t in lp.queue[lp.idx + 1:lp.idx + 1 + ROWS]]
        return f"{len(lp.queue)}:{lp.idx}:{hash(tuple(ids)) & 0xffffffff:x}"

    def tick(self) -> None:
        try:
            self._tick_once()
        except Exception as e:                               # noqa: BLE001
            note("connect-tick-error", why=f"{type(e).__name__}: {e}")

    def _tick_once(self) -> None:
        if self._hand is not None:
            self._hand_wait()
        if self._handing is not None:
            self._hand_check()
        if (self.active not in ("", self.store.me) and self._handing is None
                and time.monotonic() - self._active_heard > STALE):
            note("connect-active-stale", dev=self.active)
            self._active_gone(self.active)
            self.changed.emit()
        own = self._own()
        playing = bool(own and own[1].playing())
        if self.active != self._active_seen:
            self._active_seen, self._idle_at = self.active, 0.0
        if self.active in ("", self.store.me) or (self.state or {}).get("playing"):
            self._idle_at = 0.0
        elif not self._idle_at:
            self._idle_at = time.monotonic()
        if playing and self.active != self.store.me and (not self._was_playing or self._other_idle()):
            self._claim()                # started here, or plays here while the other is idle: ours now
        self._was_playing = playing
        if self.active != self.store.me:
            if self.state is not None and self.active and self.v.clock.tid \
                    and self.lyrics and self.lyrics.get("lines") \
                    and self.v.clock.tid == self.remote_tid() and self.v.body is not self.lyrics["body"]:
                self.v.on_lyrics(self.v.clock.tid, self.lyrics["lines"], self.lyrics["body"], force=True)
            return
        if not self.devices or not any(i.get("via") for i in self.devices.values()):
            return
        st = self._my_state()
        if st is None:
            return
        now = time.monotonic()
        last = self._sent
        changed = last is None or any(st.get(k) != last.get(k) for k in
                                      ("k", "playing", "vol", "lk", "qk", "since", "title", "fx"))
        if not changed and last is not None and st["playing"]:
            expect = last["pos"] + (st["at"] - last["at"])
            changed = abs(expect - st["pos"]) > DRIFT
        elif not changed and last is not None:
            changed = abs(st["pos"] - last["pos"]) > JUMP
        # Again every KEEP_ALIVE on every route: the others let a silent player go after STALE.
        if changed and now - self._sent_at >= SEND_GAP or now - self._sent_at > KEEP_ALIVE:
            self._broadcast(st)
            self._sent, self._sent_at = st, now
        if st.get("lk") and st["lk"] != self._lk_sent:
            self._send_lyrics(st)
        if st.get("qk") != self._qk_sent and own is not None:
            self._qk_sent = st["qk"]
            self._broadcast({"t": "que", "k": st["qk"], "rows": self._rows_here(own[1])})

    def _send_lyrics(self, st: dict) -> None:
        self._lk_sent = st["lk"]
        body = getattr(self.v, "body", None)
        try:
            import lyric_doc as SPY
            ttml = SPY.render_ttml(body, background=True) if body is not None else ""
        except Exception:                                    # noqa: BLE001
            ttml = ""
        src = ""
        try:
            src = self.v.source_name(__import__("lyric_doc").payload(body)) if body is not None else ""
        except Exception:                                    # noqa: BLE001
            pass
        self._broadcast({"t": "lyr", "k": st["k"], "z": pack_text(ttml), "src": src, "meta": doc_meta(body)})

    def _other_idle(self) -> bool:
        """Nobody plays, or the device said to play has been paused a while (a stand-down's pause
        lands within it). Without this a song that played on here through a missed claim was never
        sent: each side waited for the other."""
        if not self.active:
            return True
        st = self.state or {}
        return not st.get("playing") and bool(self._idle_at) and time.monotonic() - self._idle_at > IDLE_TAKE

    def _claim(self) -> None:
        note("connect-claim", was=self.active)
        if self.active and self.active != self.store.me:
            self._leave_remote()
        self.active, self.since = self.store.me, wall()
        self._sent, self._lk_sent, self._qk_sent = None, "", ""
        self.changed.emit()

    def _stand_down(self) -> None:
        """Another device plays now: pause here (Spotify's rule)."""
        own = self._own()
        if own is not None and own[1].playing():
            own[1].pause()
        # As if still playing: the player's reading says so until the pause lands, and a start seen
        # in that moment took the playing straight back. Only a new start here claims.
        self._was_playing = True
        self._sent = None

    # ------------------------------------------------------------ commands
    def _command(self, d: str, m: dict) -> None:
        # Taken unless another device is known to play: after a restart this one may not know yet that
        # it plays, and the other's presses were dropped (skip and previous "did nothing").
        if self.active not in ("", self.store.me):
            return
        n = m.get("n")
        if n in self._seen_cmd:
            return
        self._seen_cmd.append(n)
        c, x = m.get("c"), m.get("x")
        num = isinstance(x, (int, float)) and not isinstance(x, bool)
        if c == "toggle":
            self.v.plugin_control("PlayPause")
        elif c in ("play", "pause"):
            own = self._own()
            if own is not None and own[1].playing() != (c == "play"):
                self.v.plugin_control("PlayPause")
        elif c == "next":
            self.v.plugin_control("Next")
        elif c == "prev":
            self.v.plugin_control("Previous")
        elif c == "seek" and num:
            self.v.plugin_control("seek", max(0.0, float(x)))
        elif c == "vol" and num:
            self.v.plugin_control("volume", max(0.0, min(1.0, float(x))))
        elif c == "jump" and num and m.get("k") == self._qk_sent:
            own = self._own()
            if own is not None:
                own[1].jump(own[1].idx + 1 + int(x))
        elif c == "rows" and isinstance(m.get("rows"), list):
            self._play_rows(m["rows"], 0.0, True)
        elif c == "fx" and num:
            self._fx_set(bool(x), m.get("p") if isinstance(m.get("p"), str) else "")
        self._sent = None
        QTimer.singleShot(300, self.tick)

    # ------------------------------------------------------------ handing over
    def hand_to(self, d: str) -> bool:
        """The song playing here, with what comes after it, plays on device `d` from here."""
        if d == self.store.me:
            return False
        if self.active not in ("", self.store.me):
            # Another device plays: ask it to hand over to `d` (or to us).
            return self._send(self.active, {"t": "take", "x": d})
        own = self._own()
        if own is None:
            return False
        t, lp = own
        st = self.v.plugin_state()
        first = self._row_of(t)
        # The window's card fills in what the row lacks -- but only when it is this very version: a
        # card matched by name can be another cut (the Ado single for the solo), and the recording
        # playing (its YouTube id) is the truth.
        if self._card_is(t, st):
            for key, val in (("t", st.get("title")), ("a", st.get("artist")), ("l", st.get("album")),
                             ("sp", st.get("spotify") or st.get("spotify_match"))):
                if val:
                    first[key] = str(val)[:CUT]
        # On this network, the song itself from here -- the kept file, or the link it plays from,
        # relayed -- so the other device starts at once and asks YouTube nothing for it.
        if self._via(d) == "lan" and t.get("stream"):
            link = lp.loaded_url()
            relayed = __import__("stream_relay").wrap(link) if link else ""
            src = lp.heard_path() or (relayed if relayed.startswith("http://127.0.0.1:") else "")
            url = self._serve(src) if src else ""
            if url:
                first["url"] = url
        rows = [first] + self._rows_here(lp)
        n = secrets.token_hex(6)
        msg = {"t": "hand", "rows": rows, "pos": round(float(st.get("pos") or 0.0), 2),
               "playing": bool(st.get("playing")) or True, "n": n}
        if not self._send(d, msg):
            return False
        note("connect-hand", to=d, song=rows[0].get("t"))
        self._handing = (d, n, time.monotonic(), lp)
        self._active_heard = time.monotonic()
        lp.pause()
        self._was_playing = True          # (see _stand_down)
        self.active, self.since = d, wall()
        self.changed.emit()
        return True

    def _hand_check(self) -> None:
        """A hand-off nobody answered (a link that died unnoticed): the song plays on here."""
        d, _n, at, lp = self._handing
        if self.active != d:
            self._handing = None
            return
        if time.monotonic() - at < HAND_SURE:
            return
        self._handing = None
        note("connect-hand-lost", to=d)
        self._claim()
        try:
            if not lp.playing():
                lp.toggle()
        except Exception:                                    # noqa: BLE001
            pass
        self.toast(f"Could not reach {self.name_of(d)}: playing here")

    def play_there(self, item: dict, rows: list) -> bool:
        """A song picked in this window while another device plays: it changes the song there (as
        Spotify Connect does), with what follows it. False when nothing plays elsewhere."""
        if self._here or self.reading() is None:
            return False
        at = next((n for n, r in enumerate(rows) if r is item), 0)
        out = []
        for r in rows[at:at + ROWS + 1]:
            t = r.get("_track") or {}
            uri = str(r.get("uri") or "")
            row = song_row({"title": r.get("title") or r.get("name") or t.get("title"),
                            "artist": r.get("artist") or r.get("sub") or t.get("artist"),
                            "album": r.get("album") or t.get("album"), "ms": r.get("ms") or t.get("ms"),
                            "yt": r.get("yt"), "isrc": r.get("isrc"), "art": r.get("art"),
                            "spotify": uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else ""})
            path = r.get("path") or t.get("path")
            if path and not row.get("isrc") and not row.get("yt"):
                url = self._serve(path)
                if url:
                    row["url"] = url
            if row["t"]:
                out.append(row)
        if not out:
            return False
        self._send(self.active, {"t": "cmd", "c": "rows", "rows": out, "n": secrets.token_hex(6)})
        self.toast(f"Playing on {self.name_of(self.active)}")
        return True

    def take_here(self) -> bool:
        """Play here what the other device plays."""
        if self.active in ("", self.store.me):
            return False
        return self._send(self.active, {"t": "take", "x": self.store.me})

    def _handed(self, d: str, m: dict) -> None:
        rows = [r for r in (m.get("rows") or []) if isinstance(r, dict)][:ROWS + 1]
        if not rows:
            return
        pos = float(m.get("pos") or 0.0) if isinstance(m.get("pos"), (int, float)) else 0.0
        self._play_rows(rows, pos, bool(m.get("playing", True)))
        self.toast(f"Playing here, from {self.name_of(d)}")

    def _play_rows(self, rows: list[dict], pos: float, playing: bool) -> None:
        hp = self.v.homep()
        items = []
        for r in rows:
            item = {"kind": "track", "name": str(r.get("t") or ""), "sub": str(r.get("a") or ""),
                    "album": str(r.get("l") or ""), "ms": int(float(r.get("len") or 0) * 1000),
                    # A Spotify id only without a YouTube id: the recording sent is the truth, and
                    # an id matched by name on the other side can be another cut.
                    "uri": f"spotify:track:{r['sp']}" if r.get("sp") and not r.get("yt") else "",
                    "yt": str(r.get("yt") or ""), "isrc": str(r.get("isrc") or ""),
                    "pressing": bool(r.get("isrc")),
                    "art": str(r.get("art") or "") if str(r.get("art") or "").startswith("https://") else ""}
            # As the sender plays it: its link first, a file here only for a song it plays from a
            # file. A handed-back stream swapped for a same-ISRC file here played a deleted WAV.
            stream = r.get("src") == "s" or (not r.get("src") and bool(r.get("yt")))
            url = str(r.get("url") or "")
            own = None
            if not stream and not url.startswith("http://"):
                own = hp.here_isrc(item["isrc"], item["ms"] / 1000.0) if item["isrc"] else None
                # A file here by the same name only when it credits the same people: here_track's names
                # drop "(feat. X)", and "Take Me to the Beach" by name alone was the Ado single for every cut.
                named = hp.here_track(dict(item)) if own is None else None
                if named is not None and same_credits(named, item["name"], item["sub"]):
                    own = named
            if own is not None:
                item["_track"] = own
            elif url.startswith("http://"):
                item["_track"] = {"path": url, "title": item["name"], "artist": item["sub"],
                                  "album": item["album"], "art": item["art"], "ms": item["ms"], "lan": True,
                                  "src": "s" if stream else "f", "yt": item["yt"], "isrc": item["isrc"],
                                  "then": hp.stream_of(dict(item))}   # streamed if the link is lost
            if item["name"] or item["uri"] or item["yt"] or item.get("_track"):
                items.append(item)
        if not items:
            return
        pl = getattr(hp, "player", None)
        was = getattr(pl, "shuffle", False)
        if pl is not None:
            pl.shuffle = False
        self._here = True                # handed here: plays here, not passed on (play_there)
        try:
            hp.play_stream(items[0], items)
        finally:
            self._here = False
            if pl is not None:
                pl.shuffle = was
        self._claim()
        self._hand = (items[0], pos, playing, time.monotonic())

    def _hand_wait(self) -> None:
        """Once the handed song plays here, put it where the other device was."""
        item, pos, playing, at = self._hand
        own = self._own()
        if time.monotonic() - at > HAND_WAIT:
            self._hand = None
            return
        if own is None or not own[1].playing():
            return
        self._hand = None
        if pos > 1.0:
            self.v.plugin_control("seek", pos + (time.monotonic() - at) * 0.0)
        if not playing:
            own[1].pause()

    def toast(self, text: str) -> None:
        say = getattr(self.v, "toast", None)
        if callable(say):
            say(text)
