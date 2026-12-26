"""The sound of scrubbing: the song heard from under the pointer while the strip's playhead is dragged.

The song is decoded once into memory (mono, 16-bit: about 6 MB a minute) and played through an output of
its own: a seek of the player itself starts a new decoder and is heard far too late. What is made is what
the pointer will be over when it is heard (scrub_voice.Aim), so the sound keeps up with the playhead
instead of chasing it. Notes, with the measurements: docs/notes/editor/audio/scrub.md."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import QObject, Qt, QThread, QTimer

from .scrub_voice import CATCH, CATCH_WHOLE, HOP, RATE, Aim, Limiter, Tape, Vocoder

LINUX = sys.platform.startswith("linux")
QUEUED = 0.014 if LINUX else 0.025      # s kept queued in the output...
QUEUED_MOST = 0.05                      # ...and the most, where it has run dry
BLOCK = 256         # frames PipeWire is asked to take at once: 5 ms, not its own 21
QUIET = 0.005       # speed (1: the song's own) below which nothing is heard
LOUD = 0.05         # speed from which it is heard at full loudness
RISE = 0.008        # s: to full loudness
FALL = 0.05         # s: to silence, the sound held where the pointer stopped
AHEAD = 0.15        # s ahead the pointer is aimed for at most: further, a turn is overshot by more than is gained
TICK_MS = 4


def _exe() -> str:
    try:
        import gapless_player as GP

        return GP._exe()
    except Exception:                                   # noqa: BLE001
        import shutil

        return shutil.which("ffmpeg") or "ffmpeg"


def _decode(path: str):
    """The song as mono int16 at RATE, or None."""
    import numpy as np

    cmd = [_exe(), "-nostdin", "-v", "quiet", "-i", path, "-vn", "-map", "0:a:0",
           "-f", "s16le", "-ac", "1", "-ar", str(RATE), "pipe:1"]

    try:
        kw = {"creationflags": 0x08000000} if os.name == "nt" else {}
        got = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, check=True, **kw).stdout
    except (OSError, subprocess.CalledProcessError):
        return None

    pcm = np.frombuffer(got, dtype="<i2")

    return pcm if len(pcm) else None


def _open(sink):
    """The output started, in small blocks where PipeWire has it: read from this variable as it starts."""
    was = os.environ.get("PIPEWIRE_LATENCY")

    if not LINUX or was is not None:
        return sink.start()

    os.environ["PIPEWIRE_LATENCY"] = f"{BLOCK}/{RATE}"

    try:
        return sink.start()
    finally:
        os.environ.pop("PIPEWIRE_LATENCY", None)


class _Voice(QThread):
    """The writer, on its own thread so a slow paint never starves it."""

    def __init__(self, owner: "Scrubber", device) -> None:
        super().__init__()

        self.o, self.device = owner, device
        self.stopping = False
        self.dry = 0                # times the output ran out under a scrub
        self.takes = BLOCK          # frames it takes at once, as seen

    def run(self) -> None:
        from sound import out_delay as OD, sound_out as SO
        from PyQt6.QtMultimedia import QAudio, QAudioSink, QMediaDevices

        dev = SO.fresh(self.device or QMediaDevices.defaultAudioOutput())
        fmt = SO.float_format(dev, RATE)        # mono for a headset in a call
        self.ch = fmt.channelCount()
        sink = QAudioSink(dev, fmt)

        sink.setBufferSize(int(0.2 * RATE) * 4 * self.ch)
        sink.setVolume(self.o.volume)

        io = _open(sink)

        if io is None or sink.error() != QAudio.Error.NoError:
            return

        OD.playing_to(dev)
        OD.hold(True)

        self.was, self.volume = 0, self.o.volume
        self.delay = OD.at_block
        timer = QTimer()

        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(lambda: self._tick(sink, io))
        timer.start(TICK_MS)
        self.exec()
        timer.stop()
        sink.setVolume(0.0)
        sink.reset()
        sink.stop()
        OD.hold(False)

        if self.dry:
            from viewer.event_log import follow_log

            follow_log("editor", "scrub-dry", times=self.dry, queued=round(self.o.queue, 3))

    def _tick(self, sink, io) -> None:
        import numpy as np

        o, now = self.o, time.perf_counter()

        if o.done(self):
            self.quit()
            return

        if o.volume != self.volume:
            self.volume = o.volume

            sink.setVolume(self.volume)

        held = (sink.bufferSize() - sink.bytesFree()) // (4 * self.ch)

        if not held and self.was and o.gain > 0.0:
            self.dry += 1

            o.queue = min(QUEUED_MOST, o.queue * 1.25)
        elif held < self.was:
            took = self.was - held          # one block, or two where this tick is late

            self.takes = took if took < self.takes else self.takes + (min(took, 4 * BLOCK) - self.takes) // 8

        delay, out = self.delay(self.takes / RATE), []

        while held < o.queue * RATE:
            out.append(o.render(now, held / RATE + delay))
            held += HOP

        self.was = held

        if out:
            io.write(np.repeat(np.concatenate(out), self.ch).astype("<f4").tobytes())


class Scrubber(QObject):
    """Decodes the heard file once (load), then plays what the pointer does
    between begin and end. Events come in on the GUI thread (begin, to, end)
    and the sound is made on the writer's (render), under one lock."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self.path = ""
        self.pcm = None
        self._loading = ""
        self.voice: _Voice | None = None
        self._old: list = []        # writers of another output, on their way out
        self.queue = QUEUED         # s kept in the output, what running dry has taught of it...
        self._queue_of = None       # ...this output
        self.volume = 1.0
        self._lock = threading.Lock()
        self.aim = Aim()
        self.pitch = True           # keep the pitch rather than let it go with the speed
        self.sound, self.limit = Vocoder(), Limiter()
        self.active = False         # the pointer is held down
        self.frame = 0.0            # of the song, what is heard or was last
        self.gain = 0.0

    # ------------------------------------------------------------ the file
    def ready(self, path: str) -> bool:
        return bool(path) and path == self.path and self.pcm is not None

    def load(self, path: str) -> None:
        """Decode `path` in the background, unless it is (being) decoded."""
        if not path or path in (self.path, self._loading):
            return

        self._loading = path

        def job() -> None:
            pcm = _decode(path)

            with self._lock:        # not under a block being rendered
                if self._loading == path:
                    self.pcm, self.path, self._loading = pcm, path, ""

        threading.Thread(target=job, daemon=True, name="scrub-decode").start()

    def forget(self) -> None:
        self.end()

        with self._lock:
            self.pcm, self.path, self._loading = None, "", ""

    # ------------------------------------------------------------- events
    def begin(self, t: float, device=None, volume: float = 1.0,
              pitch: bool = True, when: float | None = None) -> None:
        """The pointer pressed at `t`, at `when` (perf_counter's; None: now)."""
        self.volume = max(0.0, min(1.0, float(volume)))

        with self._lock:
            if bool(pitch) != self.pitch or self.gain == 0.0:
                self.pitch, self.gain = bool(pitch), 0.0
                self.sound = Vocoder() if self.pitch else Tape()

            self.aim.start(time.perf_counter() if when is None else when, self._on(t))

            self.active = True
            v = self.voice
            on = v is not None and v.isRunning() and not v.stopping and v.device == device

        if on:
            return                      # the last scrub's, still fading out

        self._drop()

        if device != self._queue_of:
            self.queue, self._queue_of = QUEUED, device

        self.voice = _Voice(self, device)

        self.voice.start(QThread.Priority.TimeCriticalPriority)

    def to(self, t: float, step: float = 0.0, when: float | None = None) -> None:
        """The pointer was at `t` at `when`; `step` is the seconds to a pixel where it moves in whole ones."""
        if self.active:
            with self._lock:
                self.aim.step = step * RATE

                if not self.pitch:
                    self.sound.late = CATCH_WHOLE if step else CATCH

                now = time.perf_counter()

                self.aim.add(now if when is None else min(when, now), self._on(t), now)

    def end(self) -> None:
        """Fade out; the writer then stops by itself."""
        self.active = False

    def close(self) -> None:
        self.end()
        self._drop()

        for v in self._old:
            v.wait(500)

    def _drop(self) -> None:
        """The writer told to end, if it has not; kept until it has, as Qt aborts on dropping one still running."""
        if self.voice is not None:
            self.voice.stopping = True

            self._old.append(self.voice)

        self.voice = None
        self._old = [v for v in self._old if v.isRunning()]

    def _on(self, t: float) -> float:
        n = len(self.pcm) if self.pcm is not None else 0

        return max(0.0, min(float(n), t * RATE))

    # -------------------------------------------------------------- sound
    def done(self, voice) -> bool:
        """Nothing more to hear: `voice` is to stop, and no scrub begins on it any more."""
        with self._lock:
            if not self.active and self.gain == 0.0:
                voice.stopping = True

        return voice.stopping

    def render(self, now: float, ahead: float):
        """The next HOP frames, float32 mono, the first of them heard `ahead` s from `now`."""
        import numpy as np

        with self._lock:
            pcm = self.pcm

            if pcm is None or not len(pcm):
                self.gain = 0.0         # nothing left to fade: the writer may stop

                return np.zeros(HOP, np.float32)

            frame, speed, moving = self.aim.at(now, min(AHEAD, ahead + self.sound.late + self.limit.late))
            want = 0.0

            if self.active:
                want = max(0.0, min(1.0, (abs(speed) * moving / RATE - QUIET) / (LOUD - QUIET)))

            if not want and not self.gain:
                return np.zeros(HOP, np.float32)

            if not self.gain:
                self.frame = max(0.0, min(float(len(pcm)), frame))

                self.sound.begin(pcm, self.frame)

                self.limit = Limiter()
            elif moving == 1.0 and self.active:     # else held where it was, under the fade
                self.frame = max(0.0, min(float(len(pcm)), frame))

            was = self.gain
            step = HOP / RATE
            self.gain = max(was - step / FALL, min(was + step / RISE, want))

            return self.limit.make(self.sound.make(pcm, self.frame)) * np.linspace(was, self.gain, HOP, dtype=np.float32)
