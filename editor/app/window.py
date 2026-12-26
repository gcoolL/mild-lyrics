"""Editor: the window, put together from the files beside this one."""

from __future__ import annotations

import pathlib

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMainWindow, QMessageBox

import supervise as SV
from .. import collab_ui, keys as K, model as M, player as PLAYER, settings
from ..links import discord_rpc, mpris
from ..widgets import keytime, worddrag
from words import saves
from ..links.link import Link
from ..player import Player
from drawing.frame_clock import FrameClock
from sound import bibby as BB
from .arranging import Arranging
from .building import Building
from .common import _fit_screen
from .dialogues import Dialogues
from .documents import Documents
from .drag_sync import DragSync
from .editing import Editing
from .finding import Finding
from .history import History
from .lanes import Lanes
from .modes import Modes
from .romanising import Romanising
from .screen import Screen
from .selecting import Selecting
from .shortcuts import Shortcuts
from .sound import Sound
from .tapping import Tapping
from .vocal import Vocal


AUTOSAVE_MS = 30_000
STATE_MS = 120          # how often the player is asked, and told, where the song is


class Editor(
        Building, Arranging, Finding, Shortcuts, Tapping, DragSync, Modes, Sound, Documents, History,
        Screen, Selecting, Dialogues, Editing, Vocal, Romanising, Lanes, QMainWindow):
    def __init__(self, args) -> None:
        super().__init__()
        self.setWindowTitle("Mild Lyrics TTML Editor")
        worddrag.install()
        _fit_screen(self, 1340, 880)
        saves.ensure()

        self.args = args

        self._empty_state()
        self._connect_link()

        self.player: Player = Player(self)
        # Multiplayer. Before _build: the ribbon names it.
        self.collab = collab_ui.Controller(self)
        # What you are syncing, on your Discord profile.
        self.discord_status = discord_rpc.Status(self)

        self._build()

        # Read once: a player made later (Calibrate's) must play as this one.
        PLAYER.ENGINE = "qt" if str(K.config().get(
            "play_engine", "ffmpeg")).lower() == "qt" else "ffmpeg"

        BB.use(str(K.config().get("stretch", "Bibby")).lower())

        self.set_source(args.source)
        self._start_clocks()

        # In the desktop's media controls while a local file is being timed.
        self.mpris = mpris.attach(self)

        self._open_asked(args)

    def _empty_state(self) -> None:
        """What the window holds, before there is a song or a widget."""
        self.doc = M.Doc()
        self.path: pathlib.Path | None = None
        self.dirty = False
        self.song_id: int | None = None
        self.audio_url = ""         # where the open audio was downloaded from
        self._took = ""             # Mild Lyrics' song played here instead, by its id: _take_sound
        self._not_taken = ("", "")  # ...and the one, with its sound, that could not be
        self.meta_extra: dict = {}
        self._song_gen = 0          # moves whenever a different song is loaded
        self._saved_stamp = None    # what the last autosave kept
        self._auto_split_mark = (0, False, set())   # (song, whole, line uids)
        self._apple_writers = None  # (song, (names, whose credits))

        self._undo: list = []
        self._redo: list = []
        self._last_word = None      # (line, voice, syllable) last split or joined

        # Errands on threads: one a lane, every one not over yet, and the quiet one.
        self._lanes: dict = {}
        self._jobs: list = []
        self._chore = None
        self._chore_worker = None

        # Timing: a drag on the bar or the strip, and what the last taps left to settle.
        self._sweeping: dict | None = None
        self._dragging = False
        self._wave_pick = False     # the cursor is being moved by a press on the strip
        self._tap_started = None
        self._line_taps: dict = {}
        self._hiss_mid = None
        self._hiss_mids: list = []

        # The live link: what the player was last told.
        self._said_untimed = False
        self._repush_at = 0.0
        self._following = False
        self._follow_sent = None

        self._roman_note = ""
        self._import_window = self._import_page = None

    def _connect_link(self) -> None:
        self.link = Link(self)

        self.link.connected.connect(self._linked)
        self.link.state.connect(self._player_state)
        self.link.state.connect(self._say_link)
        self.link.state.connect(self._take_sound)
        self.link.refused.connect(
            lambda why: self.say(f"the player did not take that — {why}"))
        self.link.asked.connect(self._player_asked)

    def _start_clocks(self) -> None:
        # Once per refresh while anything moves -- see frame_clock -- and the
        # thirty a second the editor always ran at while nothing does.
        self._chrome_at = 0.0
        self._caps = settings.fps_caps(K.config())
        self._ahead = bool(K.config().get("frame_ahead", True))
        self._raw_left = 3          # bad stretches still written to follow.log moment by moment
        self.frames = FrameClock(self, self._frame, busy=self._moving,
                                 cap=self._frame_cap, ahead=lambda: self._ahead)

        self.frames.start()

        self.key_clock = keytime.KeyClock(self)
        self.push_timer = QTimer(self)

        self.push_timer.setSingleShot(True)
        self.push_timer.timeout.connect(self._push)

        self.save_timer = QTimer(self)

        self.save_timer.timeout.connect(self._autosave)
        self.save_timer.start(AUTOSAVE_MS)

        self.state_timer = QTimer(self)

        self.state_timer.timeout.connect(self.link.flush)
        self.state_timer.timeout.connect(self.link.ask_state)
        self.state_timer.timeout.connect(self._follow_tick)
        self.state_timer.start(STATE_MS)

    def _open_asked(self, args) -> None:
        """The lyric and the song named on the command line."""
        if args.open:
            self.open_lyric(args.open)

        ask = {"title": getattr(args, "title", "").strip(),
               "artist": getattr(args, "artist", "").strip()}

        # The caller's names win over the file's: Mild Lyrics knows which song it is playing.
        for k, v in (("Title", ask["title"]), ("Artist", ask["artist"])):
            if v:
                self.doc.meta[k] = v

        if args.audio:
            self.open_audio(args.audio, named=ask if ask["title"] else None)
        elif getattr(args, "fetch", False) and ask["title"]:
            # "Time in the editor" from the player.
            QTimer.singleShot(0, lambda: self.fetch_audio(ask=ask))

    def closeEvent(self, ev) -> None:                    # noqa: N802 (Qt name)
        if not self.collab.may_close():
            ev.ignore()
            return

        if self.dirty:
            got = QMessageBox.question(
                self, "Unsaved changes", "Save before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel)

            if got == QMessageBox.StandardButton.Cancel:
                ev.ignore()
                return

            if got == QMessageBox.StandardButton.Save and not self.save():
                ev.ignore()
                return

        if self._vol_save.isActive():
            self._vol_save.stop()
            self._keep_volume()

        K.flush()
        self.scrubber.close()
        self.word_player.close()
        # Before the player is let go: leaving must not redraw and push again.
        self.collab.leave(closing=True)
        self.discord_status.stop()
        if getattr(self, "mpris", None) is not None:
            self.mpris.close()

        if self._following:
            self.link.unfollow()

        if self.live.isChecked():
            self.link.release()
            self.link.wait_sent()

        if hasattr(self.player, "close"):
            self.player.close()

        SV.down()                                # quitting: a crash from here on is not restarted
        ev.accept()
