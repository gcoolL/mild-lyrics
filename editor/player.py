"""What the words are timed against, a local file or Spotify, behind one
interface. Times written for Spotify are lyric times (clock minus offset)."""

from __future__ import annotations

import math
import pathlib
import sys
import os
import time

import queue
import threading

# The clock a local file is carried on: perf_counter (monotonic steps 15.6ms on
# older Windows CPython), the same clock as the player's mono().
_now = time.perf_counter

from PyQt6.QtCore import QObject, QThread, QTimer, QUrl, pyqtSignal

from sound import out_delay as OD  # noqa: E402
from viewer.tuning import mono

# Seconds of output delay set by hand, by output name: what out_delay cannot
# see (a Bluetooth headset's radio and codec; anything off PipeWire). The app
# fills it from editor.json's out_delay_by. Notes: mild-lyrics/out_delay.md.
BY_HAND: dict[str, float] = {}

# What a local file plays through, for players made from now on (editor.json's
# play_engine; the app sets it): "ffmpeg", Mild Lyrics' gapless_player -- ffmpeg
# decoding ahead into one output written by a high-priority thread, slowed down
# through Bibby or ffmpeg's rubberband (editor.json's stretch) -- or "qt", Qt's QMediaPlayer, as before 12-10.
# Qt's dropped out on Windows (a 40 ms hole recorded 12-10) and its clock needs
# the guessed corrections in out_delay; ffmpeg's says where its own sound is.
ENGINE = "ffmpeg"

# On a pause, how much of ffmpeg's sound past its clock stays in Qt's output
# unplayed (it plays first on resume). 2026-12-11, Realtek speakers, matching
# the recorded sound to the song: 34-38 ms; the resume picked up within ~7 ms
# of the last sound out. Likely Qt's own buffer, so similar on other outputs,
# but only that one was measured. Off Windows, unmeasured: None keeps the
# paused playhead a full output delay back, as before.
PAUSE_HELD = 0.036 if sys.platform == "win32" else None


def default_out() -> str:
    """The system's default output, by name ("" with none)."""
    from PyQt6.QtMultimedia import QMediaDevices

    return QMediaDevices.defaultAudioOutput().description()


class Player(QObject):
    """The shape both ends share. Times are always seconds, always lyric time."""

    changed = pyqtSignal()

    kind = "none"

    def position(self) -> float:
        return 0.0

    def place(self, ahead: float) -> float:
        """position() as it will be `ahead` seconds from now: moved on only by a song that moves."""
        return self.position() + (ahead * self.rate() if self.playing() else 0.0)

    def duration(self) -> float:
        return 0.0

    def playing(self) -> bool:
        return False

    def seek(self, sec: float) -> None:
        pass

    def toggle(self) -> None:
        pass

    def set_rate(self, rate: float) -> None:
        pass

    def rate(self) -> float:
        return 1.0

    def restretch(self) -> None:
        """Another engine for other speeds was chosen (sound.bibby.use)."""

    def volume(self) -> float:
        return 1.0

    def set_volume(self, v: float) -> None:
        pass

    def can_volume(self) -> bool:
        return False

    def heard(self) -> str:
        return self.audio_path()

    def hear(self, path: str) -> bool:
        return False

    def can_hear(self) -> bool:
        return False

    def title(self) -> str:
        return ""

    def artist(self) -> str:
        return ""

    def track_id(self) -> str:
        return ""

    def audio_path(self) -> str:
        """A file the aligner can read, when there is one."""
        return ""

    def nudge(self, delta: float) -> None:
        self.seek(max(0.0, self.position() + delta))

    def out_name(self) -> str:
        """The output this plays to, which the hand-set delay is kept by."""
        return default_out()


# --------------------------------------------------------------------------
class LocalPlayer(Player):
    """A file on disk: through ffmpeg into one output (gapless_player), or
    Qt's own player -- see ENGINE."""

    kind = "local"
    # Just after a pause: (when, where the playhead was); see gliding.
    _glide: tuple | None = None
    GLIDE = 0.3

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        from PyQt6.QtCore import QCoreApplication
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

        self.engine, self._closed = "qt", False

        if ENGINE == "ffmpeg":
            import gapless_player as GP

            if not GP.usable():
                self.engine = "ffmpeg"

        if self.engine == "ffmpeg":
            GP.prewarm()

            self.mp = GP.GaplessPlayer(self)
            self.out = GP.GaplessOut(self.mp)

            self.mp.gap.connect(self._gap)
            self.mp.stuck.connect(self._stuck)
            self.mp.no_output.connect(self._no_output)

            app = QCoreApplication.instance()

            if app is not None:             # its writer thread stopped before Qt goes
                app.aboutToQuit.connect(self.close)
        else:
            self.out = QAudioOutput(self)
            self.mp = QMediaPlayer(self)

        self.mp.setAudioOutput(self.out)

        # Qt keeps the device it opened, so the name is read once.
        self._out = self.out.device().description()

        OD.playing_to(self.out.device())        # its delay read before the first play

        self.hand = True        # BY_HAND applies; the calibration turns it off
        self._vol = 0.9

        self._apply_volume()

        self.path = self._heard = ""
        self._named = None
        self._resume_at, self._resume_going = None, False
        self._rate = 1.0

        self._restart(0.0)
        if self.engine == "qt":             # ffmpeg's position is read as it is
            self.mp.positionChanged.connect(self._moved)
            self.mp.playbackStateChanged.connect(lambda *_: self._moved(
                self.mp.position()))

        self.mp.durationChanged.connect(lambda *_: self.changed.emit())
        self.mp.errorOccurred.connect(lambda *_: self.changed.emit())

    def close(self) -> None:
        """Stop ffmpeg's writer thread (a QThread must not outlive the app)."""
        if self.engine == "ffmpeg" and not self._closed:
            self._closed = True

            try:
                self.mp.close()
            except RuntimeError:                         # already gone with its parent
                pass

    def _gap(self, late: float, silent: float, was: float, now: float) -> None:
        """The writer ran later than its queue lasted: a hole in the sound."""
        try:                                            # TEMPORARY follow log
            from viewer.event_log import follow_log

            follow_log("editor", "engine-gap", late=late, silent=silent,
                         queue_was=was, queue_now=now, rate=self._rate)
        except Exception:                               # noqa: BLE001
            pass

    def _stuck(self, why: str, at: float, tries: int) -> None:
        """No sound could come any more: the engine opened its output again."""
        try:                                            # TEMPORARY follow log
            from viewer.event_log import follow_log

            follow_log("editor", "engine-stuck", why=why, at=at, tries=tries,
                         out=self._out, rate=self._rate)
        except Exception:                               # noqa: BLE001
            pass

    def _no_output(self, what: str, secs: float) -> None:
        """No output opens (a headset gone): the engine goes on trying, then pauses."""
        try:                                            # TEMPORARY follow log
            from viewer.event_log import follow_log

            follow_log("editor", "engine-no-output", what=what, after=secs)
        except Exception:                               # noqa: BLE001
            pass

        self.changed.emit()

    def open(self, path: str) -> bool:
        p = pathlib.Path(path).expanduser()

        if not p.exists():
            return False

        self.path = self._heard = str(p)
        self._named = None

        self.mp.setSource(QUrl.fromLocalFile(self.path))
        self._restart(0.0)
        self.changed.emit()
        return True

    # ------------------------------------------------------ what is heard
    def heard(self) -> str:
        return getattr(self, "_heard", "") or self.path

    def hear(self, path: str) -> bool:
        """Play this rendering instead, from where we already are: swapped
        under GRACE, position and play state put back once the media is
        ready."""
        p = pathlib.Path(path).expanduser()

        if not p.exists():
            return False

        if str(p) == self.heard():
            return True

        was, going = self._file_pos(), self.playing()
        lag = 0.0 if going else self._lag
        self._heard = str(p)
        self._resume_at, self._resume_going = was, going

        self.mp.setSource(QUrl.fromLocalFile(self._heard))
        self.mp.setPlaybackRate(self._rate)
        self._restart(was, lag=lag)
        self._place()
        return True

    def _place(self) -> None:
        """Put the new source where the old one was, once it will take it."""
        from PyQt6.QtMultimedia import QMediaPlayer

        at, going = getattr(self, "_resume_at", None), getattr(
            self, "_resume_going", False)

        if at is None:
            return

        st = self.mp.mediaStatus()

        # ffmpeg's takes a seek straight after the load, in order: not decoded
        # from 0:00 first only to be thrown away.
        if self.engine == "qt" and st in (QMediaPlayer.MediaStatus.LoadingMedia,
                                          QMediaPlayer.MediaStatus.NoMedia):
            QTimer.singleShot(20, self._place)
            return

        self._resume_at = None

        self._restart(at, wait=going, lag=0.0 if going else self._lag)
        self.mp.setPosition(int(at * 1000))
        if going:
            self.mp.play()

        self.changed.emit()

    # -------------------------------------------------------------- the clock
    # Each Qt reading pulls our own clock toward it (time constant LOCK), and
    # after a seek or resume the clock waits for the file to move (WAIT).
    JUMP = 0.25
    GRACE = 0.5
    LOCK = 0.25
    WAIT = 0.3

    def _restart(self, pos: float, wait: bool = False, lag: float = 0.0) -> None:
        """Set the clock; only a move of ours calls this. `wait` holds at `pos`
        until the file is heard to move (or WAIT passes): for resumes and
        seeks while playing. `lag`: see toggle."""
        self._pos = self._floor = max(0.0, float(pos))
        self._lag = max(0.0, float(lag))
        self._glide = None
        self._at = self._set_at = _now()
        self._waiting = self._at + self.WAIT if wait else None
        self._read_at = None

    def _moved(self, ms: int) -> None:
        got = max(0.0, ms / 1000.0)
        now = _now()

        if not self.playing():
            # Paused: Qt's word is the position, except in the moment after
            # our own seek, when it can still be reporting where it was.
            if now - self._set_at >= self.GRACE or abs(got - self._pos) < 0.05:
                self._pos, self._at = got, now

            self._waiting = None

            return

        if self._waiting is not None:
            # Held at _pos until the file moves off it. Readings from before
            # a seek (anywhere else) and the echo of the seek itself (exactly
            # _pos) are neither of them the sound starting.
            ahead = got - self._pos

            if 0.0005 < ahead <= (now - self._set_at) * self._rate + 0.15:
                self._pos, self._at = got, now
                self._waiting = None
                self._read_at = now

            return

        err = got - self._reading(now)

        if abs(err) > self.JUMP:
            if now - self._set_at < self.GRACE:
                return

            try:                                        # TEMPORARY follow log
                from viewer.event_log import follow_log

                follow_log("editor", "file-clock-jump", reported=got,
                             reading=round(self._reading(now), 3))
            except Exception:                           # noqa: BLE001
                pass

            self._restart(got)
            return

        dt = (now - self._read_at) if self._read_at is not None else 0.05
        self._read_at = now

        self._pos += err * (1.0 - math.exp(-min(dt, 1.0) / self.LOCK))

    def _reading(self, now: float) -> float:
        return self._pos + (now - self._at) * self._rate

    def held(self) -> bool:
        """Playing, but holding still until the file is heard to move (a
        seek or a resume -- see WAIT)."""
        if self.engine == "ffmpeg":
            return self.playing() and not self.mp.sounding()

        return (self.playing() and self._waiting is not None
                and _now() < self._waiting)

    def position(self) -> float:
        """Where the sound is heard: the file clock less the output's own
        delay (out_delay, plus this output's BY_HAND), while playing; never
        back before a seek or resume."""
        return self.place(0.0)

    def place(self, ahead: float) -> float:
        p = self._file_pos()

        if not self.playing():
            x = self.gliding(ahead)

            return max(0.0, p - self._lag) if x is None else x

        if not self.held():
            p += ahead * self._rate

        if self.engine == "ffmpeg":
            # Its clock is where its sound leaves Qt's output, whatever the
            # file or the speed: only the output's own delay is left, from the
            # middle of the block the output took (`blocks`). The
            # floor within 2 ms: a seek reaches the engine in whole ms, so it
            # can start up to 1 ms short of it, and without the slack the
            # playhead waited the whole delay back, then skipped ahead.
            d = (OD.delay(blocks=True) + self.by_hand()) * self._rate

            return (max(p - d, self._floor) if d and self._floor <= p + 0.002
                    else p - d)

        # Auto is taken as for a lossless file (what Calibrate's click track
        # is), and a lossy file's own lead added on top: before 12-10 that
        # lead came only out of auto, so on Windows (auto 0) an m4a ran ~30 ms
        # early at 1x and ~45 at 0.69x.
        d = ((OD.for_source(".wav", OD.delay()) + self.by_hand()) * self._rate
             + OD.stretch(self._rate, self._compensated())
             + OD.lossy_lead(self.heard(), self._rate))

        return max(p - d, self._floor) if d and self._floor <= p else p - d

    def gliding(self, ahead: float = 0.0) -> float | None:
        """For GLIDE seconds after a pause, where the playhead is `ahead`
        seconds from now on its way to where the sound stops; else None."""
        g = self._glide

        if g is None or self.playing():
            return None

        run = _now() + ahead - g[0]

        if run >= self.GLIDE:
            return None

        stop = max(0.0, self._file_pos() - self._lag)

        return min(g[1] + max(0.0, run) * self._rate, stop)

    def by_hand(self) -> float:
        """Seconds of output delay set by hand for this output."""
        return BY_HAND.get(self._out, 0.0) if self.hand else 0.0

    def out_name(self) -> str:
        return self._out

    def use_device(self, dev) -> None:
        """Play to this QAudioDevice."""
        self.out.setDevice(dev)

        self._out = self.out.device().description()

        OD.playing_to(self.out.device())

    def _compensated(self) -> bool:
        """Qt keeps the pitch at other rates (its default), through the stretcher."""
        got = getattr(self.mp, "pitchCompensation", None)

        try:
            return bool(got()) if callable(got) else False
        except Exception:                                # noqa: BLE001
            return False

    def _file_pos(self) -> float:
        """Where Qt is in the file: ahead of the sound by the output delay."""
        if self.engine == "ffmpeg":
            if self._resume_at is not None:              # a rendering swapped in
                return self._resume_at

            return min(self.duration() or 1e9, self.mp.position_s())

        if not self.playing():
            return self._pos

        now = _now()

        if self._waiting is not None:
            if now < self._waiting:
                return self._pos

            # Nothing heard to move in WAIT: run from here and let the
            # readings pull it in.
            self._at, self._waiting = self._waiting, None

        return min(self.duration() or 1e9, self._reading(now))

    def duration(self) -> float:
        return max(0.0, self.mp.duration() / 1000.0)

    def playing(self) -> bool:
        from PyQt6.QtMultimedia import QMediaPlayer

        return self.mp.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def seek(self, sec: float) -> None:
        sec = max(0.0, float(sec))
        going = self.playing()

        # The clock first: Qt answers setPosition with a positionChanged of
        # its own before it returns, and that has to find the clock already
        # moved, or it reads as the file jumping away from it.
        self._restart(sec, wait=going)
        self.mp.setPosition(int(sec * 1000))

    def toggle(self) -> None:
        if self.playing():
            # Frozen where the clock says, before Qt reports its own reading
            # of the pause -- which is within a few milliseconds of it now.
            # Shown where the sound was, not the file: the output delay held.
            heard = self.position()
            self._lag = self._file_pos() - heard

            if self.engine == "ffmpeg" and PAUSE_HELD is not None:
                # Not all of the output delay: most of what is past the clock
                # still plays out, so held back that much the playhead sat
                # behind the last sound heard (~30 ms at a 65 ms delay). Shown
                # where that sound ends; on resume the floor holds it there
                # until the sound comes back.
                self._lag = min(self._lag, PAUSE_HELD * self._rate)
                # Run on there with the sound rather than step: stepped, it
                # skipped ahead twice (at the press, then ~25 ms on when the
                # engine said where it stopped).
                self._glide = (_now(), heard)

            self._pos, self._at = self._file_pos(), _now()
            self._waiting = None

            self.mp.pause()
        else:
            # The heard clock runs on from where it stopped while the
            # file's next sound comes through the output.
            lag = self._lag
            here = self._file_pos() if self.engine == "ffmpeg" else self._pos

            self._restart(here, wait=True)

            self._floor = max(0.0, here - lag)

            self.mp.play()

        self.changed.emit()

    def set_rate(self, rate: float) -> None:
        if self.engine == "ffmpeg":
            # Decoded again at the new speed from where the engine is (what
            # is already on its way to the ears plays out first: nothing
            # heard twice), held there as after a seek until it sounds.
            self._rate = max(0.1, float(rate))

            self.mp.set_tempo(self._rate)
            return

        here = self._file_pos()
        self._rate = max(0.1, float(rate))
        self._pos, self._at = here, _now()

        self.mp.setPlaybackRate(self._rate)

    def rate(self) -> float:
        return self._rate

    def restretch(self) -> None:
        if self.engine == "ffmpeg":
            self.mp.restretch()

    def _apply_volume(self) -> None:
        """Set Qt's output amplitude from the slider's loudness, through Qt's
        own conversion."""
        from PyQt6.QtMultimedia import QAudio

        self.out.setVolume(QAudio.convertVolume(
            self._vol, QAudio.VolumeScale.LogarithmicVolumeScale,
            QAudio.VolumeScale.LinearVolumeScale))

    def volume(self) -> float:
        return self._vol

    def set_volume(self, v: float) -> None:
        self._vol = max(0.0, min(1.0, float(v)))

        self._apply_volume()

    def can_volume(self) -> bool:
        return True

    def can_hear(self) -> bool:
        return True

    def name_as(self, title: str, artist: str = "") -> None:
        """The song this file is, when its name does not say (a fetched copy)."""
        self._named = (title.strip(), artist.strip())

        self.changed.emit()

    def title(self) -> str:
        """The song's name: as named, else the file's -- never a kept copy's,
        which is a storage key (a track id or slug-hash)."""
        if self._named:
            return self._named[0]

        if not self.path or _kept_copy(self.path):
            return ""

        return pathlib.Path(self.path).stem

    def artist(self) -> str:
        return self._named[1] if self._named else ""

    def audio_path(self) -> str:
        return self.path


def _kept_copy(path: str) -> bool:
    """Whether this file sits in the fetched-copies store."""
    try:
        from music import local_align as LA

        return pathlib.Path(path).resolve().parent == LA.AUDIO_DIR.resolve()
    except Exception:                                    # noqa: BLE001
        return False


# --------------------------------------------------------------------------
class _Pump(QThread):
    """The one thread allowed to wait for Spotify: polls and commands go
    through it, so the GUI thread never blocks; a seek is believed at once
    (`_assume`)."""

    read = pyqtSignal()

    EVERY = 0.25
    EVERY_ALONE = 0.03      # while this clock is the one timed against, and runs or was just told to
    EVERY_HELD = 0.02       # ...and the sound is about to start at a seek

    def __init__(self, clock, parent=None) -> None:
        super().__init__(parent)

        self.clock = clock
        self.every = self.EVERY
        self._say: queue.Queue = queue.Queue()
        self._wake = threading.Event()
        self._going = True

    def tell(self, what: str, arg=None) -> None:
        """Ask the player for something, from any thread. Never blocks."""
        self._say.put((what, arg))
        self._wake.set()

    def stop(self) -> None:
        self._going = False

        self._wake.set()
        self.wait(2000)

    def _due(self) -> list:
        """Everything asked for since the last pass, minus volumes another
        volume follows; seeks and commands are all kept."""
        got = []

        while True:
            try:
                got.append(self._say.get_nowait())
            except queue.Empty:
                break

        last = max((i for i, (what, _) in enumerate(got) if what == "volume"),
                   default=-1)

        return [m for i, m in enumerate(got) if m[0] != "volume" or i == last]

    def run(self) -> None:                                  # pragma: no cover
        while self._going:
            for what, arg in self._due():
                try:
                    if what == "seek":
                        self.clock.seek(float(arg))
                    elif what == "command":
                        self.clock.command(str(arg))
                    elif what == "volume":
                        self.clock.set_volume(float(arg))
                except Exception:               # noqa: BLE001
                    pass

                if not self._going:
                    return

            try:
                want_vol = self.clock.wants_volume()
                got = self.clock.io.read(want_vol)
            except Exception as e:              # noqa: BLE001
                self.clock._drop()

                self.clock.status = "Error"
                self.clock.last_error = str(e) or e.__class__.__name__
                got = None
            except BaseException:
                self.clock.status = "Error"
                got = None

            if got is not None:
                self.clock.apply(got, want_vol, pin_pause=False)

            if self._going:
                self.read.emit()

            self._wake.wait(self.every)
            self._wake.clear()


# --------------------------------------------------------------------------
class SpotifyPlayer(Player):
    """Whatever Spotify is playing, on Mild Lyrics' own clock. Only the global
    offset applies: per-track corrections belong to another document."""

    kind = "spotify"

    def __init__(self, port: int = 9222, link=None, parent=None) -> None:
        super().__init__(parent)

        from viewer.clock import Clock
        from viewer.config import load_settings
        from viewer.players.choosing_player import make_transport

        self.link = link
        self.clock = Clock(make_transport(port))
        self.clock.kept_by = self._player_keeps
        self.settings = load_settings()
        self.clock.instant = bool(self.settings.get("instant_pause", True))
        self._last = None
        self._assumed: tuple = (None, 0.0, False, 0.0)     # pos, when, playing, wait: see _assumption
        self._moved = False                 # sought while paused
        self._shown: tuple | None = None    # (pos, at, track, running): see _steady
        self.pump = _Pump(self.clock)

        self.pump.read.connect(self._poll)
        if link is not None:
            # Heard from there too: the pump may be waiting for a Spotify that does not answer.
            link.state.connect(self._poll)

        self.pump.start()

    def _said(self) -> dict:
        """What a running Mild Lyrics says it is on, while that is fresh and a song; else {}.
        Its window is where the lyrics show, so its song is the song, whatever this clock reads."""
        link = self.link
        got = (link.last_state if link is not None else {}) or {}

        if (got.get("tid") and got.get("status") != "Error"
                and time.monotonic() - link.last_at < self.LINK_STALE):
            return got

        return {}

    def _mild(self) -> dict:
        """...while the link is the only way to that song: its own player, a browser, another
        device, or Spotify under an id this clock does not know it by. {} when both are on the same."""
        got = self._said()

        return got if got.get("mine") or got.get("tid") != self.clock.tid else {}

    def _on_spotify(self) -> bool:
        """Whether the song is Spotify's, here (a player from before "who": by the ids agreeing)."""
        got = self._said()

        if not got:
            return True

        if got.get("mine"):
            return False

        return ("spotify" in str(got["who"]).lower() if "who" in got
                else got["tid"] == self.clock.tid)

    def where(self) -> str:
        """The player the song is in, as it is called: "Spotify", "Mild Lyrics", "Firefox"."""
        if self._on_spotify():
            return "Spotify"

        got = self._said()
        who = "Mild Lyrics" if got.get("mine") else str(got.get("who") or "another player")

        return who[:1].upper() + who[1:]

    def _player_keeps(self, tid) -> bool:
        """Whether a running Mild Lyrics has this very song of Spotify's on its clock: then that
        clock alone sends a seek again after a pause (Clock.kept_by). Asked on the pump's thread."""
        link = self.link
        got = (link.last_state if link is not None else {}) or {}

        return bool(tid and got.get("tid") == tid and not got.get("mine")
                    and time.monotonic() - link.last_at < self.LINK_STALE)

    def _poll(self) -> None:
        alone = ((self.clock.status == "Playing" or self._assumed[0] is not None)
                 and not self.following_player())
        self.pump.every = (_Pump.EVERY if not alone else _Pump.EVERY_HELD if self.clock.held
                           else _Pump.EVERY_ALONE)
        mild = self._mild()
        # Where it plays and its file too: the same song goes from Spotify to Mild Lyrics' own player.
        now = (self.track_id(), mild.get("status") if mild else self.clock.status,
               round(self.duration(), 2), self.where(), mild.get("audio"))

        if now != self._last:
            self._last = now

            self.changed.emit()

    def close(self) -> None:
        if self.link is not None:
            try:
                self.link.state.disconnect(self._poll)
            except TypeError:
                pass                                    # closed before

        self.pump.stop()

    def offset(self) -> float:
        """The global offset alone: the player's `base`, since its `offset` sum
        changes with what is on screen."""
        got = self._said()

        if "base" in got:
            return float(got["base"])

        try:
            return float(self.settings.get("offset", 0.0) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    LINK_STALE = 1.2
    CARRY = LINK_STALE
    ASSUME = 1.5
    LOCK = 0.3              # s: the clock shown closes on the readings over this
    SNAP = 0.5              # s: further off than this the song has moved: taken whole
    # Spotify over the bus, recorded 2026-12-15 (1.3.12): what is queued plays on after a
    # pause, a seek made while playing is heard this much later, and so is a play: more where
    # the place was moved while paused.
    DRAIN = 0.258
    LAND = 0.13
    START, START_MOVED = 0.015, 0.085

    def position(self) -> float:
        """Where the sound is, in lyric time: from the running player when
        linked, so there is one clock, else this process's own."""
        now = time.monotonic()
        got = self._said()
        held = bool(got.get("held")) if got else self.clock.held

        if got:
            where = float(got.get("pos", 0.0)) - self.offset()

            if str(got.get("status")) == "Playing" and not held:
                since = now - float(got.get("at", 0.0) or (now - 0.0))

                if not 0.0 <= since <= self.CARRY:
                    since = max(0.0, min(self.CARRY, now - self.link.last_at))

                where += since
        else:
            where = self.clock.position() - self.offset()
            got = {"at": self.clock._at, "status": self.clock.status}

        mine = self._assumption(now, got)

        return max(0.0, self._steady(where, now, mine, held))

    def place(self, ahead: float) -> float:
        at = self.position()
        pos, since, playing, wait = self._assumed

        if pos is not None:
            on = self.gliding(ahead)

            if playing:
                on = pos + max(0.0, time.monotonic() + ahead - since - wait)

            return at if on is None else max(0.0, on)

        return at + ahead if self._shown[3] else at     # [3]: it runs (_steady)

    def _steady(self, where: float, now: float, mine: float | None, held: bool = False) -> float:
        """The position as it is shown and stamped: one clock at 1x, pulled
        toward the readings, as the player does with Spotify's own
        (CdpTransport._smooth). Each reading is a few ms off in its own way and
        about eight come a second: taken as they came, the playhead hopped with
        every one. A pause, a new track, an action of ours (`mine`), a wait for
        the sound (`held`) and a real seek (SNAP) are taken whole, and so is the
        first reading after them."""
        tid, was = self.track_id(), self._shown
        runs = mine is None and not held and self.playing()

        if mine is not None:
            at = mine
        elif not runs or was is None or was[2] != tid or not was[3]:
            at = where
        else:
            run = max(0.0, now - was[1])
            at = was[0] + run
            off = where - at
            at = (where if abs(off) > self.SNAP
                  else at + off * (1.0 - math.exp(-run / self.LOCK)))

        self._shown = (at, now, tid, runs)

        return at

    def _assume(self, pos: float, playing: bool, wait: float = 0.0) -> None:
        """An action of ours, believed until the player answers it. `wait`: seconds the sound
        takes to follow -- a pause plays on that long, anything else starts that much later."""
        if not self.clock.dated or self._mild():
            wait = 0.0

        self._assumed = (float(pos), time.monotonic(), bool(playing), wait)

    def gliding(self, ahead: float = 0.0) -> float | None:
        """Just after a pause, where the playhead is `ahead` seconds from now on its way to
        where the sound stops; else None. As LocalPlayer's."""
        pos, at, playing, wait = self._assumed
        run = time.monotonic() + ahead - at

        if pos is None or playing or not wait or run > wait + 0.1:
            return None

        return pos + max(0.0, min(run, wait))

    def _assumption(self, now: float, got: dict):
        """Where this window believes the song is, or None to trust the player.

        Dropped the moment the player samples AFTER the action -- by its own
        timestamp, not by comparing positions, because a seek that lands a
        little off is still a seek that happened.
        """
        pos, at, playing, wait = self._assumed

        if pos is None:
            return None

        sampled = float(got.get("at", 0.0) or 0.0)
        settled = sampled > at + 0.02 and (
            (str(got.get("status")) == "Playing") == playing)

        if settled or now - at > self.ASSUME:
            self._assumed = (None, 0.0, False, 0.0)

            return None

        run = now - at

        return pos + (max(0.0, run - wait) if playing else min(run, wait))

    def following_player(self) -> bool:
        """Whether the clock above is the player's rather than ours."""
        return bool(self._said())

    def duration(self) -> float:
        mild = self._mild()

        return float((mild.get("length") if mild else self.clock.meta.get("length", 0.0)) or 0.0)

    def playing(self) -> bool:
        """The PLAYER's answer where there is one -- the two disagree for a
        poll or two around a pause, and this is the flag that decides whether
        a position is carried forward."""
        if self._assumed[0] is not None:
            return bool(self._assumed[2])

        got = (self.link.last_state if self.link else {}) or {}

        if self.following_player() and got.get("status"):
            return str(got["status"]) == "Playing"

        return self.clock.status == "Playing"

    def seek(self, sec: float) -> None:
        sec = max(0.0, float(sec))
        was = self.playing()

        self._assume(sec, was, self.LAND if was else 0.0)

        self._moved = not was
        mild = self._mild()

        if mild:            # the window adds its track offset back: send its clock less that
            self.link.seek(sec + self.offset() - float(mild.get("offset", 0.0) or 0.0))
            self.link.ask_state()
            return

        to, sent = max(0.0, sec + self.offset()), time.perf_counter()

        self.pump.tell("seek", to)
        if self.link is not None:
            self.link.sought(to, self.clock.tid or "", sent)

    def toggle(self) -> None:
        at = self.position()
        going = not self.playing()
        mild = self._mild()
        # Silent at once (mpris_hush), by the running player where it does that, so only one of
        # the two has Spotify's volume in hand. Put back while paused: plays like one moved.
        through = not mild and self.following_player() and bool(self.link.last_state.get("hush"))
        quick = not going and not mild and (through or self.clock.can_hush())

        self._assume(at, going, (0.0 if quick else self.DRAIN) if not going else
                     self.START_MOVED if self._moved else self.START)

        self._moved = quick

        if mild or through:
            self.link.control("PlayPause")
        else:
            self.pump.tell("command", "PlayPause")

        if self.link is not None:
            self.link.ask_state()

    def volume(self) -> float:
        """Spotify's own volume, as the pump last read it."""
        got = self.clock.volume
        state = (self.link.last_state if self.link else {}) or {}

        if (self.following_player() and state.get("volume") is not None
                and self.clock.wants_volume()):
            # The player's word where there is a player: it may be holding
            # Spotify muted under a take, and the level that counts is the
            # one it goes back to.
            got = state["volume"]

        return 1.0 if got is None else max(0.0, min(1.0, float(got)))

    def set_volume(self, v: float) -> None:
        """Spotify's volume, set through the running player where there is one
        (it owns the level), else straight to Spotify."""
        v = max(0.0, min(1.0, float(v)))

        with self.clock.lock:
            self.clock.volume, self.clock._vol_set_at = v, mono()

        if (self.link is not None and self.link.alive()
                and self.following_player() and self.link.volume(v)):
            return

        self.pump.tell("volume", v)

    def can_volume(self) -> bool:
        """Whether the way in to this player carries a volume at all: only the
        session bus and the debug port do. No slider otherwise."""
        return bool(getattr(self.clock.io, "HAS_VOLUME", False)) and self._on_spotify()

    def title(self) -> str:
        mild = self._mild()

        return str((mild.get("title") if mild else self.clock.meta.get("title")) or "")

    def artist(self) -> str:
        mild = self._mild()

        return str((mild.get("artist") if mild else self.clock.meta.get("artist")) or "")

    def track_id(self) -> str:
        return str(self._mild().get("tid") or self.clock.tid or "")

    def audio_path(self) -> str:
        """The copy the aligner keeps for this track in `fetched/`, if it has
        one."""
        own = str(self._mild().get("audio") or "")

        if own and "://" not in own and os.path.exists(own):
            return own                      # Mild Lyrics is playing a file: that very file

        tid = self.track_id()

        if not tid:
            return ""

        try:
            from music import local_align as LA

            got = LA._kept(tid)
        except Exception:
            got = None

        return str(got) if got else ""
