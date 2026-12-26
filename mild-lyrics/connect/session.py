"""Connect: this device among its paired ones."""

from __future__ import annotations

import pathlib
import secrets
from collections import deque

from PyQt6.QtCore import pyqtSignal, QObject, QTimer

from .cloud import Cloud
from .covers import Covers
from .handover import HandOver
from .hearing import Hearing
from .lan import Lan
from .pairing import Pairing
from .playing import Playing
from .store import Store
from .wire import PORT, SEEN, TICK_MS


# ------------------------------------------------------------------ the session
class Connect(Pairing, Hearing, Covers, Playing, HandOver, QObject):
    """One player across the paired devices. `view` is the lyrics window."""
    changed = pyqtSignal()

    _lyrics_done = pyqtSignal(object)        # (key, body, lines, source), from the reading thread
    _cover_got = pyqtSignal(object)          # (link, file URI or ""), from the fetching thread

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
        self._cov_files: dict[str, str] = {}     # the playing device's own covers: link -> file URI here
        self._cov: tuple = (None, "")            # (song key, file URI) shown last
        self._cov_after: dict[str, float] = {}   # link -> mono before which it is not asked for again
        self.queue_rows: list = []
        self._vol_sent: tuple | None = None # (device, volume, mono) last set there from here (_vol_there)
        self.queue_key = ""                 # ...and which sending of them it is: a jump names it
        self._sent: dict | None = None
        self._sent_at = 0.0
        self._lk_sent = ""
        self._lk_body = None                     # the lyrics on screen, and which ones they are (_lyrics_key)
        self._lk_n = secrets.randbits(32)
        self._qk_sent = ""
        self._ok_sent = None            # the track offsets as last sent (see _send_offsets)
        self._hand: tuple | None = None          # (rows, pos, playing, since mono) handed to us
        self._handing: tuple | None = None       # (device, hand id, mono, player) we handed to, unanswered
        self._active_heard = 0.0                 # mono of the active peer's last state
        self._was_playing = False
        self._active_seen = ""                   # who was active at the last tick
        self._idle_at = 0.0                      # mono since the active peer has said it is paused, or 0
        self._shown = ""                         # the device this window was last set to follow
        self._left = ""                          # …and was then moved off by hand: not taken back
        self._sent_by_hand = 0.0                 # mono of a song sent or handed from here (followed there)
        self._seen_cmd: deque = deque(maxlen=SEEN)
        self._others: dict[str, float] = {}      # address heard under another code -> monotonic
        self._handed_key: dict[str, float] = {}  # device handed the key (or tried) -> monotonic
        self._hand_links: list = []              # handover links (Lan under an old key) still open
        self._files = None                       # cast.Lan serving our files to the others, once one is asked for
        self._here = False
        self._tick = QTimer(self, interval=TICK_MS, timeout=self.tick)

        self._lyrics_done.connect(lambda got: self._lyrics_read(*got))
        self._cover_got.connect(lambda got: self._cover_landed(*got))
        if self.store.on and self.store.key:
            QTimer.singleShot(0, self.start)
