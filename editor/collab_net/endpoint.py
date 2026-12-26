"""Endpoint: one editor's end of a session."""

from __future__ import annotations

import secrets
import time

from PyQt6.QtCore import pyqtSignal, QObject, QTimer

from .. import collab as C
from .gathering import Gathering
from .hosting import Hosting
from .invites import _iid_of
from .joining import Joining
from .relaying import Relaying
from .sockets import UdpPort
from .streams import Streams
from .tuning import KEEPALIVE_MS, MISSING, STUN_SERVERS


class _Conn:
    def __init__(self, cid: int, quic, addr, invite=None) -> None:
        self.cid = cid
        self.quic = quic
        self.addr = addr
        self.invite = invite
        self.resume = None          # host: the invite they can come back on
        self.buf = bytearray()
        self.ready = False          # host: token checked. joiner: handshake done
        self.timer = QTimer()

        self.timer.setSingleShot(True)

        self.window_at = 0.0
        self.window_n = 0
        self.stream = 0
        self.heard = time.monotonic()
        self.via = addr             # where it was last heard from
        self.slow_acks = False      # see ROOM_ACK_DELAY
        self.unacked = 0


class _Invite:
    """One code, good for `seats` people; the count is the host's, and a place
    is not given back when someone leaves."""

    def __init__(self, seats: int = 1, watch: bool = False) -> None:
        self.watch = bool(watch)          # lets people watch, not edit
        self.resume_of: int | None = None  # a joiner's own way back in
        self.token = secrets.token_bytes(16)
        self.iid = _iid_of(self.token)
        self.stopped = False
        self.seats = max(1, min(C.MAX_PEERS, int(seats)))
        self.joined = 0
        self.burnt = False
        self.fails = 0
        self.replies: list[dict] = []     # {targets, from, before, name}
        self.heard: set = set()

    def why_shut(self) -> str:
        """'' while the invite still lets people in, else why not."""
        if self.burnt:
            return "that invite was shut after wrong tokens — make another"

        if self.stopped:
            return "that invite was stopped — make another"

        if self.joined >= self.seats:
            return (f"that invite has let in the {self.seats} "
                    f"{'person' if self.seats == 1 else 'people'} it was for "
                    "— make another")

        return ""


class Endpoint(Gathering, Relaying, Hosting, Joining, Streams, QObject):
    """One side of a session's network: the host's or a joiner's.

    Speaks in dicts. `message(cid, msg)` is one checked JSON object from a
    peer; `send(cid, msg)` is the other way. Who may do what with them is
    collab.py's business, not this one's.
    """
    status = pyqtSignal(str)

    nat = pyqtSignal(dict)

    code = pyqtSignal(str, str)          # "invite" | "reply", the code

    joined = pyqtSignal(int, dict)       # cid, the joiner's hello (host only)

    connected = pyqtSignal()             # joiner: in, and the hello has gone

    message = pyqtSignal(int, object)

    left = pyqtSignal(int, str)

    voice = pyqtSignal(int, bytes)       # a voice datagram, and whose connection

    failed = pyqtSignal(str)

    def __init__(self, role: str, name: str, stun=None, parent=None, *,
                 loopback: bool = False, extra=(), port_factory=None,
                 turn=None, relay_only: bool = False, worker=None) -> None:
        super().__init__(parent)
        if MISSING:
            raise RuntimeError(f"multiplayer needs {MISSING}")

        self.role = role
        self.name = C.clean_name(name)
        self.stun = list(STUN_SERVERS if stun is None else stun)
        self._stun_given = list(self.stun)
        self.loopback = loopback
        self.extra = list(extra)
        self._port_factory = port_factory or UdpPort
        self.port = None                  # the UDP socket; none through the room
        self.conns: dict[int, _Conn] = {}
        self.by_cid: dict[bytes, int] = {}
        self._next = 1
        self.invites: dict[bytes, _Invite] = {}
        self.cands: list = []
        self.verdict: dict = {}
        self._stun_tx: dict[bytes, tuple] = {}
        self._mapped: dict[str, tuple] = {}
        self._gathered = False
        self._after_gather = None
        self.key = self.cert = None
        self.box = None                   # host: the key replies are sealed to
        self.peer_invite: dict | None = None
        self.closed = False
        self.seats = 1
        self.watch = False
        self.latest = None
        self._attempt = 0                 # joiner: which try a give-up clock is for
        self.gone_resume: dict = {}       # cid -> (last address, its invite)
        # A relay of our own: (server, username, password) for a TURN server,
        # or a callable making a TurnClient (tests). Made when this side
        # gathers.
        self.turn_cfg = turn
        self.turn = None
        self.turn_why = ""
        self._relay_in_cands = None       # our relay's address, as the invite has it
        # Relay only: this side's own addresses never leave it -- not in the
        # code, not as the source of anything sent to the other side. Every
        # datagram to a peer goes out through the relay, so all they ever
        # learn is the relay's address. No STUN either: nothing to find out.
        self.relay_only = bool(relay_only and turn)

        if self.relay_only:
            self.stun = []

        # Mild Lyrics' relay (collab_ws): its address, or a callable making a
        # RoomLink (tests). A host uses it unless it was given a TURN server;
        # a joiner uses it when the invite names a room.
        self.worker_cfg = worker
        self.via_worker = bool(worker and role == "host" and not turn)
        self.link = None
        self.room = ""

        if self.via_worker:
            self.stun = []

        self._peer_relays: set = set()    # the other side's relay, from its code
        self.host_relay_only = False      # joiner: the host's relay is the path
        self._lock = None                 # host: (salt, key) invites are locked with

        self.punch_timer = QTimer(self)

        self.punch_timer.timeout.connect(self._punch_tick)

        self.keepalive = QTimer(self)

        self.keepalive.timeout.connect(self._ping)

        self._closing: list = []
        self._closing_timer = QTimer(self)

        self._closing_timer.timeout.connect(self._flush_closing)

        if role == "host" and not self.via_worker:
            self._open_port()

    def _open_port(self) -> None:
        """The UDP socket, and the pings that keep a router's way to it open.
        Never opened for a session through the room. Raises OSError."""
        if self.port is None:
            self.port = self._port_factory(self)

            self.port.got.connect(self._got)
            self.keepalive.start(KEEPALIVE_MS)
