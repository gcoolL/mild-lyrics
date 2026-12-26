"""LocalPlayer: Mild Lyrics' own player."""

from __future__ import annotations

import threading

from PyQt6.QtCore import pyqtSignal, QObject, QTimer

from sound import mixer_volume as MV
from .blending import Blending
from .casting import Casting
from .controls import Controls
from .fade_to import FadeTo
from .gapless import Gapless
from .history import History
from .loading import Loading
from .outputs import Outputs
from .sampling import Sampling
from .shared_files import SharedFiles
from .singing import Singing
from .tags import _mono, BLEND_STEP


class LocalPlayer(Outputs, History, Loading, SharedFiles, Singing, Gapless, Casting, Blending, FadeTo, Controls,
                  Sampling, QObject):
    """QtMultimedia underneath; made the first time something is played.

    A track is a file (`path`) or a stream (`stream`: title, artist, ms, maybe
    `spotify`), which `resolver` turns into a URL before it can start."""
    changed = pyqtSignal()

    failed = pyqtSignal(str)

    near_end = pyqtSignal()       # a song has started: autoplay checks how much is queued after it

    ran_out = pyqtSignal()        # it has ended and there is nothing after it

    sing_said = pyqtSignal(str)   # Sing has something to tell the listener

    levelled = pyqtSignal()       # the volume was set, or the mixer took it over (a station's sound shares both)

    shared_read = pyqtSignal(str, object)       # a paired device's song was read (shared_files)

    _cmd = pyqtSignal(str, float)

    starting = None               # () -> None: play was asked for; the window pauses whoever else plays

    def __init__(self) -> None:
        super().__init__()

        self.player = None
        self.out = None
        self.queue: list[dict] = []
        self.idx = -1
        self._unshuffled: list[dict] | None = None      # the order set_shuffle(False) goes back to
        self.active = False
        self.shuffle = False
        self.repeat = "off"
        self.past: list[dict] = []          # earlier queues, newest first (see _remember)
        self._past_dirty = False
        self.remember = True                # off while the queue is somebody else's (listening along)
        self.volume = 0.8           # the bar: mixer percent, cubic in amplitude (mixer_volume)
        self.mixer = MV.StreamVolume()

        self.mixer.heard.connect(self._mixer_moved)
        self.mixer.placed.connect(self._mixer_holds)

        self._gain_one = False      # the mixer holds our volume, so Qt's own gain stays at 1
        self.resolver = None
        self.ensure = None          # makes the resolver on demand (the home page holds it)
        self.ident = None           # local_identify.Identifier: which released song a file is
        self.art_dir = None         # where files' own covers are kept (the home page says)
        self._shared_at: dict[str, float] = {}      # a paired device's song -> when it may be read (again)
        self._shared_busy = False
        self.store = None           # heard_store.Store: streamed songs kept once heard (the home page holds it)
        self.keep_cap = None        # () -> bytes the store may hold
        self.ready = None           # (track) -> the track as it can play now, or None: offline (offline_songs)
        self.card_of = None         # (track) -> its names and cover, saved with a kept song
        self.ahead_n = lambda: 0    # () -> how many songs coming up are fetched whole ahead (the home page)
        self.file_of = lambda t: None   # (stream) -> the file on this computer that is that song (the home page)
        self.kept_any = lambda t: ""    # (stream) -> the kept copy that may stand in where no link is to be had (the home page)
        self.cover = lambda: "single"   # the Cover art setting: "single" or "album" (the home page holds it)
        self.level = None           # (track) -> its loudness in dB or None: evens out volume (the home page holds it)
        self.measure = None         # (file) -> its loudness in dB or None, measured from the file: for songs
                                    # `level` has none for (smart_fade.loudness through an Edges; the home page)
        self._cut = 0.0             # dB this song is turned down by (0 or less)
        self._cut_at = _mono()      # when the cut was last looked at
        self._fade = 1.0            # the sleep timer's fade-out, over the volume
        self.rate = 1.0             # playback speed, pitch kept; not saved
        self.key = 0                # semitones this song is moved by; the next one starts at 0
        self.fade_s = 0.0           # crossfade seconds between songs; 0 is none
        self.fade_smart = False     # the seconds are picked per pair of songs (smart_fade), fade_s until known
        self.edges = None           # (file) -> a song's ends or None: smart_fade.Edges.get (the home page holds it)
        self.gapless = False        # the next song loaded ahead, started the moment this one ends
        self.can_blend = None       # () -> bool: neither, e.g. in a listen-along room
        self._spare = None          # (player, output): the other pair, made at the first blend
        self._blend: dict | None = None     # the next song on the spare: t, src, t0 (fading since), n, swapped
        self.last_fade: dict | None = None  # the last song change with crossfade on: n (0 = none), why, at
        self._fade_kind, self._fade_skip = "", 0.0
        self._cross: dict | None = None     # the crossfade begun: see crossed()
        self._marks: dict = {}      # player -> (its position, when it said so): Qt's stands still in between
        self.cast = None            # (device, cast.Lan) while playing on a speaker or TV
        self._local_pair = None     # ...and this computer's own player and output, kept for after
        self.sing = None            # sing.Separator: finds songs' vocals (the home page holds it)
        self.sing_on = False
        self.sing_pct = 0           # the vocal left in, percent of the slider
        self._sing_pair = None      # (sing.SingPlayer, sing.SingOut), made the first time
        self._whole_pair = None     # the plain pair, while the Sing pair plays
        self._sing_spare = None     # a second Sing pair: the next song fades in on it, made at the first such fade
        self._sing_off = None       # QTimer: Sing off for SING_OFF_WAIT, then _sing_let_go
        self.gap_one = True         # gapless on one output (gapless_player) where it fits; False: two players
        self.space = "off"          # headphone sound (gapless_player.SPACES): played on that player
        self.native = False         # each song at its own rate, straight to PipeWire (pw_out): that player too
        self.fx = None              # the Stereo Enhancer's settings (enhancer.State): played on that player
        self.fx_on = False          # ...and whether it is on
        self._gap_pair = None       # (gapless_player.GaplessPlayer, GaplessOut), made the first time
        self._gap_whole = None      # the plain pair, while the gapless one plays
        self._bad_next: tuple | None = None     # (track, source, times, when): the next song that would not load
        self._gap_next = None       # (track, source, volume, fade, cut, skip) named to the gapless player to follow
        self._blend_tick = QTimer(self)

        self._blend_tick.setInterval(BLEND_STEP)
        self._blend_tick.timeout.connect(self._blend_step)

        self.stop_after = False     # the sleep timer: stop when this song ends
        self.slept = False          # ...and it did (sleep_timer reads and clears it)
        self._kept_for = None       # the song last offered to the store
        self._cued = False          # restored after a restart: nothing loaded until play
        self._floor = 0.0           # where the words last held: the output delay never takes them back past it
        self.bursts: list[int] = []            # songs skipped in a row, quickly, run by run (kept across restarts)
        self._changed_at = _mono()             # when the song last changed
        self._last_t: dict | None = None
        self._tid_held: tuple | None = None    # (song, the track id it was first reported as)
        self._by_skip = False                  # this song was reached by a skip
        self.last_step = 0                     # the last move: +1 Next or a song's end, -1 Previous, 0 a new queue
        self.loading: str | None = None
        self._resume_at: float | None = None   # a reload after a stream error goes back here
        self._resume_src = None                # ...once this source has loaded (not the old one stopping)
        self._refetch: str | None = None       # a fresh link being fetched while the buffered audio plays on
        self._heard = 0.0                      # where the audio last was while playing
        self._moved_at = _mono()               # when the position last changed (a stall, otherwise)
        self._paused_at: float | None = None
        self._seek: list | None = None         # [to, when, landed]: sought, not heard moving there yet
        self._stalled_at: float | None = None  # playing but not moving since then
        self._kicks = 0                        # same-place seeks sent to start this stall moving
        self.log = None                        # log(event, **fields): the window's follow.log
        self.ended = False
        self._stop_asked = 0.0                 # when this code last stopped the player itself
        self.can_grow = None                   # () -> bool: something (autoplay) will add songs after the last
        self.wants_next = False                # Next on the last song: play on, move on when songs land
        self._lock = threading.Lock()
        self._snap = (0.0, _mono(), False, 0.0)      # pos, at, playing, length

        self._cmd.connect(self._do)
        self.shared_read.connect(self._shared_land)

        self._files: dict = {}          # id(song) -> (song, (store's rev, file playing), when, its file): _file_of
        self._tick = QTimer(self)

        self._tick.setInterval(200)
        self._tick.timeout.connect(self._sample)
