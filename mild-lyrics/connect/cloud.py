"""Paired devices that share no network, through the Worker."""

from __future__ import annotations

import time
from collections import deque

from PyQt6.QtCore import pyqtSignal, QObject, QTimer

from online import listen_along as LN
from .wire import CLOUD_BUDGET, CLOUD_MAX, FRESH, KIND, note, seal, SEEN, unseal, wall


AGAIN_MS = 5 * 60_000       # the link gave up (started offline, say): tried again this much later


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
        self.url = f"{(base or LN.WORKER).rstrip('/')}/connect/{self.room}?d={me}"
        self.link = None
        self._later = QTimer(self, singleShot=True, interval=AGAIN_MS, timeout=self._join)

        self._join()

    def _join(self) -> None:
        if self.link is not None:
            self.link.deleteLater()         # it gave up for good

        self.link = LN.Link(self.room, url=self.url, parent=self)

        self.link.ready.connect(self._ready)
        self.link.clocked.connect(self._clocked)
        self.link.got.connect(self._got)
        self.link.said.connect(self._said)
        self.link.failed.connect(self._failed)

    def close(self) -> None:
        self._later.stop()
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
        self._later.start()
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
