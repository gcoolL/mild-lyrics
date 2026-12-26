"""Controller: a session as the editor sees it, put together from the files beside this one."""

from __future__ import annotations

from PyQt6.QtCore import QObject, QTimer

from . import collab_panel as P
from .claims import Claims
from .handing_over import HandingOver
from .people import People
from .session import Session
from .song import Song
from .talk import Talk
from .traffic import Traffic


class Controller(People, Song, Session, Talk, Traffic, Claims, HandingOver, QObject):
    def __init__(self, ed) -> None:
        super().__init__(ed)

        self.ed = ed
        self.session = None
        self.net = None
        self.panel: P.Panel | None = None
        self.strip = P.Strip()

        self.strip.picked.connect(self.go_to)

        self.asks: list[dict] = []        # who asks for what: {"by", "u"}
        self._role_seen = (False, None, False)
        self._close_after = False         # the window waits for a hand-over
        self._ticked = self._here_at = 0.0
        self._edit_sent = self._held_since = 0.0
        self._placed = False              # a hand has put the cursor somewhere
        self._here_said = None            # (session, cursor, selection) last sent
        self._seen_notes: set = set()     # (line uid, note id)

        # Moving between hosts: the old host's record of it, the new host's
        # line to the old one, and a joiner's line to the new one.
        self._handover: dict | None = None
        self._expect: set = set()
        self._old_net = self._moving = None
        self._resume = None               # a joiner's way back: (invite, token)

        # The song: what was sent of ours, and what the host said of theirs.
        self._sent_song = self._sent_env = None
        self.host_song = self.host_env = None
        self.song_state = ""
        self._lined_up = None             # the two outlines last compared
        self._followed_at = None
        self.following: int | None = None
        self.queue: list = []
        self._applying = False
        self._force = False
        self.drain = QTimer(self)

        self.drain.setInterval(60)
        self.drain.timeout.connect(self._drain)

        self.here_timer = QTimer(self)

        self.here_timer.setSingleShot(True)
        self.here_timer.timeout.connect(self._send_here)

        self._play_sent = None
        self._steer = None
        self._steer_grace = 0.0
        self._own_rate = None
        self.play_timer = QTimer(self)

        self.play_timer.setInterval(250)
        self.play_timer.timeout.connect(self._play_tick)

        from . import collab_voice as CV

        self.voice = CV.SessionVoice(self)
