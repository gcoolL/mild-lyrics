"""GaplessPlayer: QMediaPlayer's shape over the writer."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, QByteArray, QObject, QThread, QTimer, QUrl

from .decode import _Song
from .effects import SPACES, stretcher
from .feed import _Feed
from .tuning import _now


class GaplessOut(QObject):
    """Stands where LocalPlayer's QAudioOutput does."""

    def __init__(self, player) -> None:
        super().__init__(player)

        self.p = player

    def setVolume(self, v: float) -> None:                  # noqa: N802
        self.p._set_vol(max(0.0, float(v)))

    def volume(self) -> float:
        return self.p._vol

    def setMuted(self, m: bool) -> None:                    # noqa: N802
        self.p._muted = bool(m)

        self.p.feed.set_volume(None, 0.0)                   # the output's, at once

    def isMuted(self) -> bool:                              # noqa: N802
        return self.p._muted

    def setDevice(self, d) -> None:                         # noqa: N802
        self.p.dev = d

        self.p.feed.send("device")

    def device(self):
        from PyQt6.QtMultimedia import QMediaDevices

        return self.p.dev if self.p.dev is not None else QMediaDevices.defaultAudioOutput()


class GaplessPlayer(QObject):
    """Stands where LocalPlayer's QMediaPlayer does: the calls and signals it uses, and
    set_next(). `advanced` (the next song's QUrl) once the next song is heard; `next_failed` when
    the song named would not play. Other speeds (set_tempo) go through effects.stretcher()."""

    mediaStatusChanged = pyqtSignal(object)
    durationChanged = pyqtSignal(int)
    playbackStateChanged = pyqtSignal(object)
    positionChanged = pyqtSignal(int)
    errorOccurred = pyqtSignal(object, str)
    advanced = pyqtSignal(object)
    next_failed = pyqtSignal(str)
    gap = pyqtSignal(float, float, float, float)    # late, silent, queue was, queue now (s)
    stuck = pyqtSignal(str, float, int)             # opened again: why, from where (s), tries in a row
    # No output opens: "lost" (still trying, the song waits where it is), then "back", or
    # "gave up" (paused there), and how many seconds it has been.
    no_output = pyqtSignal(str, float)
    # From the writer's thread; the slots they reach are this object's, so on the GUI thread.
    _gap = pyqtSignal(float, float, float, float)
    _was_stuck = pyqtSignal(str, float, int)
    _crossed = pyqtSignal(int, object)
    _ready = pyqtSignal(int, object)
    _done = pyqtSignal(int)
    _bad = pyqtSignal(int, str)
    _no_out = pyqtSignal(int, str, float)
    _next_bad = pyqtSignal(int, str)
    _tapped = pyqtSignal(int, bytes, float)
    _fx_bad = pyqtSignal(str)
    _native_bad = pyqtSignal(str)
    native_failed = pyqtSignal(str)                 # Exclusive mode would not open: Qt's output instead
    _fade_began = pyqtSignal(int, float)
    fade_began = pyqtSignal(float)                  # a crossfade of so many seconds is written
    fx_failed = pyqtSignal(str)                     # the enhancer would not run: playing plain

    def __init__(self, parent=None) -> None:
        from PyQt6.QtMultimedia import QMediaPlayer

        super().__init__(parent)

        self.M = QMediaPlayer
        self.dev = None
        self._vol = 1.0
        self._muted = False
        self._src = QUrl()
        self._song: _Song | None = None
        self._gen = 0
        self._pos_gen = 0
        self.seek_fade = 0.0                # s a song sounding under another is faded over when this one is sought
        self._at = (None, 0.0, _now(), False)     # (song, its second, when, running on)
        self._status = QMediaPlayer.MediaStatus.NoMedia
        self._state = QMediaPlayer.PlaybackState.StoppedState
        self._go = False
        self._tempo = 1.0
        self._key = 0                       # semitones the song loaded next starts in (set_key)
        self._space = "off"
        self._native = False
        self._fx_on = False
        self._fx_kept = False               # the chain stays after off (flat): on and off restart nothing
        self._dur_said = 0
        self._tap = None
        self._tap_on = False
        self._tap_fmt = None
        self.feed = _Feed(self)

        # Above the GUI thread, so a busy window still has it write in time.
        self.feed.start(QThread.Priority.TimeCriticalPriority)
        self._crossed.connect(self._on_crossed)
        self._ready.connect(self._on_ready)
        self._done.connect(self._on_done)
        self._bad.connect(self._on_bad)
        self._no_out.connect(self._on_no_out)
        self._next_bad.connect(self._on_next_bad)
        self._gap.connect(self._on_gap)
        self._was_stuck.connect(self.stuck)
        self._tapped.connect(self._on_tapped)
        self._fx_bad.connect(self._on_fx_bad)
        self._native_bad.connect(self.native_failed)
        self._fade_began.connect(lambda gen, n: gen == self._gen and self.fade_began.emit(n))

        self._beat = QTimer(self, interval=100, timeout=self._tick)

    # Told by the writer, on the GUI thread
    def _on_crossed(self, gen: int, song) -> None:
        if gen != self._gen:
            return

        self._song, self._src = song, QUrl(song.url)

        if self._at[0] is not song:         # its place not marked (a seek was under way): 0:00
            self._at = (song, 0.0, _now(), self._go)

        self._say_duration()
        self.advanced.emit(QUrl(song.url))

    def _say_duration(self) -> None:
        d = self.duration()

        if d != self._dur_said:
            self._dur_said = d

            self.durationChanged.emit(d)

    def _on_ready(self, gen: int, _song) -> None:
        if gen != self._gen:
            return

        self._say_duration()
        if self._go:
            self._set(self.M.MediaStatus.BufferedMedia, self.M.PlaybackState.PlayingState)
        elif self._status == self.M.MediaStatus.LoadingMedia:
            self._set(self.M.MediaStatus.LoadedMedia)

    def _on_done(self, gen: int) -> None:
        if gen != self._gen:
            return

        self._go = False

        self._beat.stop()
        self._set(self.M.MediaStatus.EndOfMedia, self.M.PlaybackState.StoppedState)

    def _on_next_bad(self, gen: int, why: str) -> None:
        if gen == self._gen:
            self.next_failed.emit(why)

    def _on_gap(self, *a) -> None:
        self.gap.emit(*a)

    def _on_bad(self, gen: int, why: str) -> None:
        if gen != self._gen:
            return

        self._go = False

        self._beat.stop()
        self._set(self.M.MediaStatus.InvalidMedia, self.M.PlaybackState.StoppedState)
        self.errorOccurred.emit(None, why)

    def _on_no_out(self, gen: int, what: str, secs: float) -> None:
        """The song is fine, so its status stays: only "gave up" shows, as a pause."""
        if gen != self._gen:
            return

        if what == "gave up" and self._go:
            self.pause()

        self.no_output.emit(what, secs)

    def _on_tapped(self, gen: int, data: bytes, pos: float) -> None:
        out = self._tap

        if out is None or gen != self._gen:
            return

        from PyQt6.QtMultimedia import QAudioBuffer, QAudioFormat

        rate = self.feed.rate

        if self._tap_fmt is None or self._tap_fmt.sampleRate() != rate:
            f = QAudioFormat()

            f.setSampleRate(rate)
            f.setChannelCount(1)
            f.setSampleFormat(QAudioFormat.SampleFormat.Float)

            self._tap_fmt = f

        try:
            out.audioBufferReceived.emit(QAudioBuffer(QByteArray(data), self._tap_fmt, int(pos * 1e6)))
        except RuntimeError:                                # the tap was deleted
            self._tap, self._tap_on = None, False

    def _tick(self) -> None:
        if self._state == self.M.PlaybackState.PlayingState:
            self.positionChanged.emit(self.position())
            self._say_duration()

    def _set(self, status=None, state=None) -> None:
        if status is not None and status != self._status:
            self._status = status

            self.mediaStatusChanged.emit(status)

        if state is not None and state != self._state:
            self._state = state

            self.playbackStateChanged.emit(state)

    def _set_vol(self, v: float) -> None:
        self._vol = v

        if self._song is not None:
            self.feed.set_volume(self._song, v)

    # What LocalPlayer calls
    def close(self) -> None:
        self.feed.send("quit")
        self.feed.wait(1500)

    def set_next(self, url: QUrl | None, vol: float = 1.0, fade: float = 0.0, cut: float = 0.0,
                 skip: float = 0.0) -> None:
        """The song to follow this one with no gap (None: none), at output volume `vol`. Named
        a few seconds before the end, so it is decoded before this one's last sample is written.
        `fade` > 0: crossfaded into over that many seconds of sound (wall seconds, whatever the
        speed), this one's last `cut` seconds of song left out and the next one from `skip`
        seconds of song (smart_fade's silent ends)."""
        self.feed.send("next", (self._gen, QUrl(url) if url is not None and not url.isEmpty() else None,
                                vol, float(fade), float(cut), float(skip)))

    def fading(self) -> tuple[float, float] | None:
        """(seconds long, done 0..1) while a crossfade is heard, else None."""
        return self.feed.fade_heard

    def setAudioOutput(self, _o) -> None:                   # noqa: N802
        pass

    def setAudioBufferOutput(self, out) -> None:            # noqa: N802
        """The live tap (live_audio): fed what is written, as Qt's player feeds it."""
        self._tap, self._tap_on = out, out is not None

    def setPlaybackRate(self, r) -> None:                   # noqa: N802
        self.set_tempo(r)

    def set_tempo(self, r: float, at_s: float | None = None) -> None:
        """Play at `r` (1: as it is), from `at_s` seconds (None: from where it is): the song is
        decoded again through the stretcher from there, held until that is heard, as a seek is."""
        r = max(0.1, min(4.0, float(r)))

        if abs(r - self._tempo) < 1e-6 and at_s is None:
            return

        if abs(r - 1.0) > 1e-6 and not stretcher():
            self.errorOccurred.emit(None, "ffmpeg has no time-stretch filter (rubberband or atempo)")
            return

        at = self.position_s() if at_s is None else max(0.0, float(at_s))
        self._tempo = r

        self._pos_gen += 1

        self._at = (self._song, at, _now(), False)

        self.feed.send("tempo", (self._gen, self._pos_gen, r, at))

    def restretch(self) -> None:
        """Another engine for other speeds and keys was chosen: the song through it, from where it is."""
        if self._song is not None and (abs(self._tempo - 1.0) > 1e-6 or self._song.key):
            self.set_tempo(self._tempo, self.position_s())

    def set_space(self, mode: str) -> None:
        """Headphone sound (SPACES): the song decoded again through it from where it is, held
        until that is heard, as a seek is. A song named to follow is decoded through it too."""
        mode = mode if mode in SPACES else "off"

        if mode == self._space:
            return

        self._space = mode
        at = self.position_s()

        self._pos_gen += 1

        self._at = (self._song, at, _now(), False)

        self.feed.send("space", (self._gen, self._pos_gen, mode, at))

    def set_key(self, key: float, heard: bool = True) -> None:
        """The song `key` semitones up or down from where it is, held until that is heard, as a
        seek is. `heard` False: only what the next setSource starts in."""
        was, self._key = self._key, key

        if not heard or key == was or self._song is None:
            return

        at = self.position_s()

        self._pos_gen += 1

        self._at = (self._song, at, _now(), False)

        self.feed.send("key", (self._gen, self._pos_gen, key, at))

    def set_native(self, on: bool) -> None:
        """Each song at its own rate, straight to PipeWire (pw_out); from where it is, as a seek."""
        on = bool(on)

        if on == self._native:
            return

        self._native = on
        at = self.position_s()

        self._pos_gen += 1

        self._at = (self._song, at, _now(), False)

        self.feed.send("native", (self._gen, self._pos_gen, on, at))

    def set_fx(self, state) -> None:
        """The Stereo Enhancer's settings (enhancer.State; None or not `on`: off). On or off, the
        song is written again from where it is, as a seek is (the chain's delay comes or goes);
        a change while on is taken up at the next write, ~20 ms, and heard once what is queued
        has played (0.25-1 s)."""
        import copy

        on = state is not None and bool(state.on)

        if on:
            from sound import enhancer

            enhancer.prewarm()

        st = copy.deepcopy(state) if on else None

        if on == self._fx_on:
            if on:
                self.feed.fx_next = st

            return

        if not on or self._fx_kept:
            # Off: the chain stays, flat, so nothing is written again (that took up to a second on a
            # stream); on again: the kept chain takes the settings at once. In order with "fx".
            from sound import enhancer

            self._fx_on, self._fx_kept = on, True

            self.feed.send("fxs", st if on else enhancer.State(on=True))
            return

        self._fx_on = on
        at = self.position_s()

        self._pos_gen += 1

        self._at = (self._song, at, _now(), False)

        self.feed.send("fx", (self._gen, self._pos_gen, st, at))

    def fx_heard(self) -> bool:
        """The enhancer runs on what is written now (not just kept, flat)."""
        return self.feed.chain is not None and self._fx_on

    def fx_stats(self) -> dict:
        """What the limiter did lately, for the Sound page's read-out."""
        c = self.feed.chain

        if c is None:
            return {}

        return {"reduced_db": round(c.reduced, 1), "limited_blocks": c.clipped,
                "latency_ms": round(c.latency() * 1000.0 / c.rate, 1),
                "scope": c.scope, "corr": float(c.corr), "mono_src": bool(c.mono_src)}   # the meter

    def _on_fx_bad(self, why: str) -> None:
        self._fx_on = self._fx_kept = False

        self.fx_failed.emit(why)

    def playbackRate(self) -> float:                        # noqa: N802
        return self._tempo

    def sounding(self) -> bool:
        """Its sound is coming out (not held after a seek, a speed change or a resume)."""
        return bool(self._at[3])

    def hasAudio(self) -> bool:                             # noqa: N802
        return True

    def source(self) -> QUrl:
        return QUrl(self._src)

    def setSource(self, url: QUrl) -> None:                 # noqa: N802
        self._gen += 1
        self._pos_gen += 1

        self._go = False

        self._beat.stop()
        if url.isEmpty():
            self._src, self._song = QUrl(), None
            self._at = (None, 0.0, _now(), False)

            self.feed.send("load", (self._gen, self._pos_gen, None))
            self._set(self.M.MediaStatus.NoMedia, self.M.PlaybackState.StoppedState)
            return

        song = _Song(url, self._vol)
        song.key = self._key
        self._src, self._song = QUrl(url), song
        self._at = (song, 0.0, _now(), False)

        self.feed.send("load", (self._gen, self._pos_gen, song))
        self._set(self.M.MediaStatus.LoadingMedia, self.M.PlaybackState.StoppedState)
        self._say_duration()

    def play(self) -> None:
        if self._src.isEmpty():
            return

        self._go = True

        self.feed.send("play")
        self._beat.start()
        if self._status in (self.M.MediaStatus.LoadedMedia, self.M.MediaStatus.EndOfMedia,
                            self.M.MediaStatus.BufferedMedia):
            self._set(self.M.MediaStatus.BufferedMedia, self.M.PlaybackState.PlayingState)
        else:
            self._set(state=self.M.PlaybackState.PlayingState)

    def pause(self) -> None:
        self._go = False

        self.feed.send("pause")

        self._at = (self._song, self.position_s(), _now(), False)

        self._beat.stop()
        if not self._src.isEmpty():
            self._set(state=self.M.PlaybackState.PausedState)

    def stop(self) -> None:
        self._go = False

        self._pos_gen += 1
        self.feed.send("stop", self._pos_gen)
        self._beat.stop()

        self._at = (self._song, 0.0, _now(), False)

        self._set(state=self.M.PlaybackState.StoppedState)

    def setPosition(self, ms: int) -> None:                 # noqa: N802
        if self._src.isEmpty():
            return

        self._pos_gen += 1

        at = max(0.0, ms / 1000.0)
        d = self._duration_s()

        if d:
            at = min(at, d)

        self._at = (self._song, at, _now(), False)

        self.feed.send("seek", (self._gen, self._pos_gen, at, self.seek_fade))

    def turn_to(self, url: QUrl, at: float, vol: float, n: float) -> None:
        """The song `url` from second `at`, at output volume `vol`, while playing: what sounds now
        goes on until it is decoded, then fades out under it over `n` s. The place stays `at` till
        then, and `advanced` is not said: whoever asks knows."""
        self._pos_gen += 1

        song = _Song(url, vol)
        self._src, self._song, self._vol = QUrl(url), song, vol
        self._at = (song, max(0.0, at), _now(), False)

        self.feed.send("turn", (self._gen, self._pos_gen, song, max(0.0, at), n))
        self._say_duration()

    def _duration_s(self) -> float:
        s = self._song

        return (s.duration() or 0.0) if s is not None else 0.0

    def position_s(self) -> float:
        """Seconds of the song heard now (the output's own delay aside), unrounded."""
        song, secs, at, on = self._at
        d = self._duration_s()

        if song is not None and self._song is not None and song is not self._song:
            return d                                        # heard on, not yet told: this one is over

        if on:
            secs += (_now() - at) * self._tempo

        return min(secs, d) if d else secs

    def position(self) -> int:
        return int(self.position_s() * 1000)

    def duration(self) -> int:
        return int(self._duration_s() * 1000)

    def mediaStatus(self):                                  # noqa: N802
        return self._status

    def playbackState(self):                                # noqa: N802
        return self._state
