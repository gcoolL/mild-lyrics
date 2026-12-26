"""Windows: the gapless player's sound to the device in WASAPI exclusive mode (sounddevice, over
PortAudio), so the device runs at the song's own rate and takes its samples as they are. Other
apps are silent while it holds the device, so it lets go on a pause and takes it again on play.
It stands where Qt's QAudioSink does, with the part of it the gapless player uses.
Notes: docs/notes/mild-lyrics/gapless_player.md, 2026-12-22."""

from __future__ import annotations

import collections
import sys
import threading
import time

import numpy as np

FORMATS = ("float32", "int32", "int24", "int16")    # asked in this order: the first the device takes
LATENCY = 0.1           # s the device's own buffer holds
STALL = 0.35            # s with no call from the device, while playing, before it is opened again

_sd = None


def _lib():
    global _sd
    if _sd is None:
        import sounddevice

        _sd = sounddevice

    return _sd


def why() -> str:
    """Why it cannot run here; "" when it can."""
    if sys.platform != "win32":
        return "Windows only"

    try:
        _lib()
    except Exception:                                    # noqa: BLE001  (missing, or its DLL would not load)
        return "needs the sounddevice package"

    return ""


def usable() -> bool:
    return not why()


def device_index(dev) -> int:
    """The WASAPI device that is Qt's `dev` (by its name), else WASAPI's default output."""
    sd = _lib()
    apis = [i for i, a in enumerate(sd.query_hostapis()) if "WASAPI" in str(a.get("name", ""))]

    if not apis:
        raise OSError("no WASAPI here")

    name = dev.description() if dev is not None and hasattr(dev, "description") else ""

    for i, d in enumerate(sd.query_devices()):
        if d["hostapi"] == apis[0] and d["max_output_channels"] > 0 and name and d["name"] == name:
            return i

    got = sd.query_hostapis(apis[0])["default_output_device"]

    if got is None or got < 0:
        raise OSError("no output device")

    return got


def convert(x: np.ndarray, fmt: str) -> bytes:
    """Float samples in the device's format: exact for 16- and 24-bit sound (int16 only for 16)."""
    if fmt == "float32":
        return x.astype(np.float32, copy=False).tobytes()

    y = x.astype(np.float64)

    if fmt == "int32":
        return np.clip(np.round(y * 2147483648.0), -2147483648, 2147483647).astype("<i4").tobytes()

    if fmt == "int24":
        v = np.clip(np.round(y * 8388608.0), -8388608, 8388607).astype("<i4")

        return v.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    return np.clip(np.round(y * 32768.0), -32768, 32767).astype("<i2").tobytes()


class Sink:
    """A RawOutputStream in exclusive mode that asks for its sound (a callback): each call takes
    what the device needs off `ring` (float frames given), silence where there is none. Driven
    by writes instead, the device stalled for good about once in 36 opens, waiting room never
    came (2026-12-22, a Realtek laptop): the callback is PortAudio's own way. A watchdog opens it
    again should it ever stop asking. The queue is the ring and the song not yet heard of what
    was handed over, by the times PortAudio gives each block (`segs`). On a pause, and on a
    reopen, what was not heard yet goes back to the front of the ring."""

    def __init__(self, dev, rate: int, ch: int) -> None:
        self.dev, self.rate, self.ch = dev, int(rate), int(ch)
        self.fb = 4 * self.ch                   # bytes a float frame
        self.size = int(self.rate * 0.5) * self.fb
        self.vol = 1.0
        self.paused = False
        self.err = None
        self.stream = None
        self.fmt = ""
        self.ring = bytearray()
        self.hist = bytearray()                 # the last of the song handed over, as floats
        self.segs: collections.deque = collections.deque()     # [song's or silence, frames, heard from (stream s)]
        self.called = 0.0                       # when the device last asked (monotonic)
        self.reopened = 0                       # times the watchdog opened it again
        # Two locks: `_rl` only around the ring, segs and hist (the device's thread takes it, briefly),
        # `_lock` around opening and closing. PortAudio's abort and close wait for its thread: never
        # called holding `_rl`. `halt`: the callback hands over silence and takes nothing.
        self._rl = threading.Lock()
        self._lock = threading.Lock()
        self.halt = False
        self._closed = False
        self._t: threading.Thread | None = None
        self._awake = threading.Event()         # the watchdog looks only while not paused

    def setBufferSize(self, n: int) -> None:                # noqa: N802
        self.size = int(n)

    def bufferSize(self) -> int:                            # noqa: N802
        return self.size

    def _open_stream(self) -> bool:
        sd = _lib()
        last = None

        try:
            idx = device_index(self.dev)
        except Exception as e:                           # noqa: BLE001
            self.err = str(e)[:160]

            return False

        for fmt in FORMATS:
            s = None

            try:
                s = sd.RawOutputStream(samplerate=self.rate, channels=self.ch, dtype=fmt, device=idx,
                                       latency=LATENCY, callback=self._fill,
                                       extra_settings=sd.WasapiSettings(exclusive=True))

                with self._rl:
                    self.fmt, self.stream = fmt, s

                    self.segs.clear()
                    self.hist.clear()

                    self.halt = False

                self.called = time.monotonic()

                s.start()
            except Exception as e:                       # noqa: BLE001  (that format or rate refused)
                last = e

                with self._rl:
                    self.stream, self.halt = None, True

                if s is not None:
                    try:
                        s.close()
                    except Exception:                    # noqa: BLE001
                        pass

                continue

            self.err = None

            return True

        self.err = f"{type(last).__name__}: {last}"[:160] if last else "would not open"

        return False

    def start(self):
        with self._lock:
            if not self._open_stream():
                return None

        self._t = threading.Thread(target=self._watch, daemon=True, name="win-out")

        self._awake.set()
        self._t.start()
        return self

    def write(self, data) -> int:
        with self._rl:
            self.ring += data

        return len(data)

    def bytesFree(self) -> int:                             # noqa: N802
        return max(0, self.size - self.queued())

    def state(self):
        from PyQt6.QtMultimedia import QAudio

        if self._closed or (self.err and self.stream is None and not self.paused):
            return QAudio.State.StoppedState

        return QAudio.State.SuspendedState if self.paused else QAudio.State.ActiveState

    def error(self):
        from PyQt6.QtMultimedia import QAudio

        return QAudio.Error.OpenError if self.err and self.stream is None else QAudio.Error.NoError

    def setVolume(self, v: float) -> None:                  # noqa: N802
        self.vol = max(0.0, float(v))

    def volume(self) -> float:
        return self.vol

    def suspend(self) -> None:
        """Paused: the device let go of, so other apps have it; the song it still had kept."""
        with self._lock:
            if self.paused:
                return

            with self._rl:
                self.paused = True

            self._awake.clear()
            self._give_back()

    def resume(self) -> None:
        with self._lock:
            if not self.paused:
                return

            with self._rl:
                self.paused = False

            self._awake.set()
            if self.stream is None and not self._closed and not self._open_stream():
                self._closed = True             # taken by another app meanwhile: state() says so

    def reset(self) -> None:
        with self._rl:
            self.ring.clear()

    def stop(self) -> None:
        with self._lock:
            with self._rl:
                self._closed = self.halt = True

            self._awake.set()                   # to see that it is over
            self._drop_stream()

        if self._t is not None and self._t is not threading.current_thread():
            self._t.join(0.5)

    def _fill(self, out, frames, t, status) -> None:
        """PortAudio's thread: `frames` of sound into `out`, the song's where there is any."""
        self.called = time.monotonic()

        with self._rl:
            take = b"" if self.paused or self._closed or self.halt else bytes(self.ring[:frames * self.fb])
            n = len(take) // self.fb

            if n:
                del self.ring[:n * self.fb]
                self.hist += take
                if len(self.hist) > 4 * self.rate * self.fb * LATENCY + 8 * frames * self.fb:
                    del self.hist[:len(self.hist) - int(2 * self.rate * LATENCY + 4 * frames) * self.fb]

            at = getattr(t, "outputBufferDacTime", 0.0) or 0.0

            if not at:                          # no times from this driver: by the stream's latency
                st = self.stream
                at = (getattr(t, "currentTime", 0.0) or 0.0) + (st.latency if st is not None else LATENCY)

            if n:
                self.segs.append([True, n, at])

            if frames - n:
                self.segs.append([False, frames - n, at + n / self.rate])

            while len(self.segs) > 64:
                self.segs.popleft()

            vol = self.vol

        x = np.zeros(frames * self.ch, np.float32)

        if n:
            x[:n * self.ch] = np.frombuffer(take, np.float32)

            if vol != 1.0:
                x *= np.float32(vol)

        out[:] = convert(x, self.fmt)

    def _now(self) -> float:
        try:
            return float(self.stream.time)
        except Exception:                                # noqa: BLE001
            return 0.0

    def _songs_in_device(self, now: float | None = None) -> int:
        """Frames of the song handed over and not heard yet by `now` (stream seconds; `_rl` held)."""
        if self.stream is None:
            return 0

        now = self._now() if now is None else now
        left = 0

        while self.segs and now >= self.segs[0][2] + self.segs[0][1] / self.rate:
            self.segs.popleft()

        for song, n, at in self.segs:
            if song:
                heard = min(n, max(0, int(round((now - at) * self.rate))))

                left += n - heard

        return left

    def queued(self) -> int:
        """Bytes given and not yet heard: the ring and the song still in the device."""
        with self._rl:
            return len(self.ring) + self._songs_in_device() * self.fb

    def _give_back(self) -> None:
        """What the device had of the song and did not play yet, back to the front of the ring;
        the stream let go of (`_lock` held, not `_rl`)."""
        with self._rl:
            self.halt = True                    # from here the callback takes nothing more

        self._drop_stream(give_back=True)

    def _drop_stream(self, give_back: bool = False) -> None:
        """The stream aborted and closed; `give_back`: what it had not played by the abort put
        back at the front of the ring, read at that moment (`_lock` held, not `_rl`)."""
        s = self.stream

        if s is not None:
            with self._rl:
                self.halt = True

            now = self._now()                   # as near the abort as can be: after it, nothing plays

            try:
                s.abort()
            except Exception:                            # noqa: BLE001
                pass

            if give_back:
                with self._rl:
                    n = self._songs_in_device(now) * self.fb

                    if n:
                        self.ring[0:0] = self.hist[-n:]

        with self._rl:
            self.stream = None
            self.halt = True

            self.segs.clear()
            self.hist.clear()

        if s is not None:
            try:
                s.close()
            except Exception:                            # noqa: BLE001
                pass

    def _watch(self) -> None:
        """The device stopped asking while playing (or its stream ended): opened again where the
        song was, what it had not played given back first."""
        while not self._closed:
            self._awake.wait()
            time.sleep(0.05)
            with self._lock:
                if self._closed or self.paused or self.stream is None:
                    continue

                try:
                    alive = bool(self.stream.active)
                except Exception:                        # noqa: BLE001
                    alive = False

                if alive and time.monotonic() - self.called < STALL:
                    continue

                self._give_back()
                self.reopened += 1
                if not self._open_stream():
                    self._closed = True         # state() says stopped: the feed opens another
