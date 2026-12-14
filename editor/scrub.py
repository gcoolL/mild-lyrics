"""The sound of scrubbing: the song heard from under the pointer while the
strip's playhead is dragged, at the speed and in the direction it moves.

Seeking the player itself cannot do it. The ffmpeg engine starts a new decoder
for every seek and then waits out the output delay, so seeks that come every
few tens of milliseconds are never heard. Instead the whole song is decoded
once into memory (mono, 16-bit: about 6 MB a minute) and played through an
output of its own.

The motion is the Spicy Lyrics TTML Tool's (tool.spicylyrics.org, its
audio.worklet scrub voice), with its constants. With `pitch` on (its default
too) the pitch is kept whatever the speed; off, the sound is resampled and
its pitch goes with the speed, like tape.
- Each pointer event is timestamped. The speed it asks for is the last two
  events' distance over their time, at most FASTEST.
- The speed played closes on that over SMOOTH. The play position trails the
  pointer by what that smoothing costs, and is pulled onto it over PULL
  (PULL_STILL once the pointer has stopped).
- The pointer counts as stopped when no event has come for 1.5 times the
  longest recent gap between events, kept between HOLD_MIN and HOLD_MAX.
- Loudness goes with speed: silent below QUIET, full from LOUD up.
- Further than JUMP from where it should be, the sound fades out over FADE,
  goes there, and fades back in.

Keeping the pitch: Spicy uses Signalsmith Stretch, which it re-seeks every
block. Its Python binding (python-stretch) only works on whole buffers: fed
as a stream, the pitch wandered and the level reached 1.4-1.9 at 2x. So the
pitch is kept here by WSOLA. Every GRAIN_HOP frames of output, a GRAIN of
the song around the play position is laid in, played at the song's own
speed under a Hann window, overlapping the last grain by half. Its start is
moved by up to GRAIN_SEEK to where it best matches the last grain's natural
continuation, so the two join in phase. The speed only decides how far the
play position moves between grains.
"""
from __future__ import annotations

import math
import subprocess
import threading
import time

from PyQt6.QtCore import QObject, Qt, QThread, QTimer

RATE = 48000
BLOCK = 128         # frames rendered at a time
SMOOTH = 0.05       # s: the speed played follows the pointer's over this
HOLD_MIN = 0.12     # s: the least time without events that counts as stopped (Spicy: 0.06)
HOLD_MAX = 0.25     # s: ...and the most; also the longest gap still a drag
WINDOW = 0.6        # s: events older than this are let go
PULL = 0.15         # s: the play position is pulled onto the pointer over this
PULL_STILL = 0.04   # s: ...over this once the pointer has stopped
FASTEST = 8.0       # speed, 1 = the song's own
JUMP = 0.25         # s: further off than this, it fades and goes there
FADE = 0.012        # s: that fade, and the fade at the start and end of a scrub
QUIET = 0.005       # speed below which nothing is heard (Spicy: 0.02)
LOUD = 0.05         # speed from which it is heard at full loudness (Spicy: 0.25)
QUEUED = 0.03       # s: kept queued in the output -- the scrub's own delay
GRAIN = 1536        # frames (32 ms) a grain of the song lasts, when the pitch is kept
GRAIN_HOP = GRAIN // 2
GRAIN_SEEK = 192    # frames (4 ms) a grain's start may move to join in phase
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
    import os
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


class _Voice(QThread):
    """The writer, on its own thread so a slow paint never starves it."""

    def __init__(self, owner: "Scrubber") -> None:
        super().__init__()
        self.o = owner

    def run(self) -> None:
        from PyQt6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
        fmt = QAudioFormat()
        fmt.setSampleRate(RATE)
        fmt.setChannelCount(2)
        fmt.setChannelConfig(QAudioFormat.ChannelConfig.ChannelConfigStereo)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        dev = self.o.device or QMediaDevices.defaultAudioOutput()
        sink = QAudioSink(dev, fmt)
        sink.setBufferSize(int(0.2 * RATE) * 8)
        sink.setVolume(self.o.volume)
        io = sink.start()
        if io is None or sink.error() != QAudio.Error.NoError:
            self.o.failed = True
            return
        timer = QTimer()
        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(lambda: self._tick(sink, io))
        timer.start(TICK_MS)
        self.exec()
        timer.stop()
        sink.setVolume(0.0)
        sink.reset()
        sink.stop()

    def _tick(self, sink, io) -> None:
        import numpy as np
        o = self.o
        if o.stopping:
            self.quit()
            return
        want = int(QUEUED * RATE) - (sink.bufferSize() - sink.bytesFree()) // 8
        out = []
        while want > 0:
            out.append(o.render(BLOCK))
            want -= BLOCK
        if out:
            io.write(np.repeat(np.concatenate(out), 2).astype("<f4").tobytes())
        if not o.audible():
            self.quit()


class Scrubber(QObject):
    """Decodes the heard file once (load), then plays what the pointer does
    between begin and end. Events come in on the GUI thread (begin, to, end)
    and the sound is made on the writer's (render), under one lock."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.pitch = True           # keep the pitch (WSOLA) rather than resample
        self._st_reset = True       # the grains start afresh on the next block
        self._acc = None            # grains overlapping, not yet all laid in
        self._fifo = None           # output finished, not yet rendered
        self._prev = None           # the last grain's start, frames
        self.path = ""
        self.pcm = None
        self._loading = ""
        self.voice: _Voice | None = None
        self.stopping = False
        self.failed = False
        self.device = None
        self.volume = 1.0
        self._lock = threading.Lock()
        self.active = False
        self.target = 0.0           # frames, where the pointer is
        self.position = 0.0         # frames, where the sound is
        self.gain = 0.0
        self.motion = 0.0           # loudness for the speed, 0..1
        self.jumping = False
        self.speed = 0.0
        self.target_speed = 0.0
        self.last_time = 0.0
        self.since_input = 0        # frames rendered since the last event
        self.input_gap = 0.0        # frames, the longest recent gap between events
        self.samples: list = []     # (time, frame) of recent events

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
            if self._loading == path:
                self.pcm, self.path, self._loading = pcm, path, ""

        threading.Thread(target=job, daemon=True, name="scrub-decode").start()

    def forget(self) -> None:
        self.end()
        self.pcm, self.path, self._loading = None, "", ""

    # ------------------------------------------------------------- events
    def begin(self, t: float, device=None, volume: float = 1.0,
              pitch: bool = True) -> None:
        if self.voice is not None and not self.active:
            self.voice.wait(300)    # the last scrub's writer, fading out and stopping
        self.device, self.volume = device, max(0.0, min(1.0, float(volume)))
        self.pitch = bool(pitch)
        self._event(True, t)
        if self.voice is None or not self.voice.isRunning():
            self.stopping = False
            self.voice = _Voice(self)
            self.voice.start()

    def to(self, t: float) -> None:
        if self.active:
            self._event(True, t)

    def end(self) -> None:
        """Fade out; the writer stops itself once quiet."""
        if self.active:
            self._event(False, self.target / RATE)

    def close(self) -> None:
        self.end()
        self.stopping = True
        if self.voice is not None:
            self.voice.wait(500)
            self.voice = None

    def _event(self, active: bool, t: float) -> None:
        now = time.perf_counter()
        n = len(self.pcm) if self.pcm is not None else 0
        e = max(0.0, min(float(n), t * RATE))
        with self._lock:
            if active and not self.active:
                if self.gain == 0.0:
                    self.position = e
                    self._st_reset = True
                self.motion, self.jumping = 0.0, False
                self.speed = self.target_speed = 0.0
                self.input_gap = 0.0
                self.samples = [(now, e)]
            elif active and now > self.last_time:
                if now - self.last_time > HOLD_MAX:
                    self.samples = self.samples[-1:]
                sm = self.samples
                sm.append((now, e))
                while len(sm) > 2 and sm[1][0] <= now - WINDOW:
                    sm.pop(0)
                pt, pf = sm[-2]
                self.target_speed = max(-FASTEST, min(
                    FASTEST, (e - pf) / ((now - pt) * RATE)))
                gap = max((b[0] - a[0] for a, b in zip(sm, sm[1:])
                           if b[0] - a[0] <= HOLD_MAX), default=0.0)
                if gap > 0:
                    self.input_gap = gap * RATE
            if active:
                self.last_time, self.since_input = now, 0
            self.active, self.target = active, e

    # -------------------------------------------------------------- sound
    def audible(self) -> bool:
        return self.active or self.gain > 0.0

    def render(self, s: int):
        """The next `s` frames, as float32 mono."""
        import numpy as np
        pcm = self.pcm
        if pcm is None or not len(pcm):
            return np.zeros(s, dtype="float32")
        with self._lock:
            if not self.audible():
                return np.zeros(s, dtype="float32")
            n = len(pcm)
            self.since_input += s
            hold = max(HOLD_MIN * RATE, min(HOLD_MAX * RATE, self.input_gap * 1.5))
            still = self.since_input > hold
            if still:
                self.target_speed = 0.0
            self.speed += (self.target_speed - self.speed) * (
                1.0 - math.exp(-s / (SMOOTH * RATE)))
            lag = self.speed * SMOOTH * RATE
            if abs(self.target - lag - self.position) > JUMP * RATE:
                self.jumping = True
            if self.jumping and self.gain == 0.0:
                self.position = max(0.0, min(float(n), self.target - lag))
                self.jumping = False
                self._st_reset = True
            pull = (self.target - lag - self.position) / (
                (PULL_STILL if still else PULL) * RATE)
            c = max(-FASTEST, min(FASTEST, self.speed + pull))
            after = max(0.0, min(float(n), self.position + c * s))
            if self.pitch:
                snd = self._granular(s)
            else:
                x = self.position + np.arange(s) * c
                np.clip(x, 0, n - 1, out=x)
                i = np.floor(x).astype("int64")
                f = (x - i).astype("float32")
                a = pcm[i].astype("float32")
                b = pcm[np.minimum(i + 1, n - 1)].astype("float32")
                snd = (a + (b - a) * f) / 32768.0
            was_motion = self.motion
            motion = max(0.0, min(1.0, (abs(c) - QUIET) / (LOUD - QUIET)))
            step = s / (FADE * RATE)
            g0 = self.gain
            g1 = (min(1.0, g0 + step) if self.active and not self.jumping
                  else max(0.0, g0 - step))
            p = np.arange(1, s + 1, dtype="float32") / s
            snd *= (g0 + (g1 - g0) * p) * (was_motion + (motion - was_motion) * p)
            self.motion, self.gain = motion, g1
            self.position = after
            return snd

    # ------------------------------------------------------- keeping pitch
    def _seg(self, a: int, k: int):
        """`k` frames of the song from frame a, backwards from a when k < 0,
        as float32; silence outside the song."""
        import numpy as np
        pcm = self.pcm
        lo, hi = (a, a + k) if k > 0 else (a + k, a)
        out = np.zeros(hi - lo, dtype="float32")
        g0, g1 = max(lo, 0), min(hi, len(pcm))
        if g1 > g0:
            out[g0 - lo:g1 - lo] = pcm[g0:g1].astype("float32") / 32768.0
        return out if k > 0 else out[::-1].copy()

    def _granular(self, s: int):
        """`s` frames from the grains, the pitch kept."""
        import numpy as np
        if self._st_reset or self._acc is None:
            self._st_reset = False
            self._acc = np.zeros(GRAIN, dtype="float32")
            self._fifo = np.zeros(0, dtype="float32")
            self._prev = None
        while len(self._fifo) < s:
            self._grain()
        out, self._fifo = self._fifo[:s], self._fifo[s:]
        return out

    _win = None

    def _grain(self) -> None:
        """One more grain, from around the play position, laid in."""
        import numpy as np
        if self._win is None:
            n = np.arange(GRAIN)
            Scrubber._win = (0.5 - 0.5 * np.cos(2 * np.pi * n / GRAIN)).astype("float32")
        start = int(self.position) - GRAIN // 2
        if self._prev is not None:
            # The last grain, run on at the song's speed, is what this one's
            # first half should sound like: the start that matches it best.
            ref = self._seg(self._prev + GRAIN_HOP, GRAIN - GRAIN_HOP)
            if np.any(ref):
                near = self._seg(start - GRAIN_SEEK, GRAIN - GRAIN_HOP + 2 * GRAIN_SEEK)
                fit = np.correlate(near, ref, "valid")
                start += int(np.argmax(fit)) - GRAIN_SEEK
        self._acc += self._seg(start, GRAIN) * self._win
        self._fifo = np.concatenate([self._fifo, self._acc[:GRAIN_HOP]])
        self._acc = np.concatenate([self._acc[GRAIN_HOP:],
                                    np.zeros(GRAIN_HOP, dtype="float32")])
        self._prev = start
