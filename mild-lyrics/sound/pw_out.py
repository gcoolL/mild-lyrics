"""The gapless player's sound straight to PipeWire through pw-cat, the card run at the song's own
rate (node.force-rate) with no change to the system's settings; other sounds are mixed in at it.
It stands where Qt's QAudioSink does, with the part of it the gapless player uses.
Notes: docs/notes/mild-lyrics/gapless_player.md, 2026-12-22."""

from __future__ import annotations

import array
import collections
import os
import shutil
import subprocess
import sys
import threading
import time

import numpy as np

F_SETPIPE_SZ = 1031
PIPE_S = 0.1            # seconds the pipe to pw-cat holds: the queue's part nothing can take back
QUIET_MOST = 2          # steps of silence kept in it at most while nothing is given (paused, dry)
LATENCY = "40ms"        # the stream's own block
LOOK_LEAST = 0.004      # s between looks at the pipe at least; an eighth of what it still holds when that is more

_usable: bool | None = None


def usable() -> bool:
    """Linux with PipeWire running and pw-cat installed."""
    global _usable
    if _usable is None:
        if not sys.platform.startswith("linux"):
            _usable = False
        else:
            run = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
            _usable = os.path.exists(os.path.join(run, os.environ.get("PIPEWIRE_REMOTE", "pipewire-0"))) \
                and bool(shutil.which("pw-cat"))

    return _usable


def why() -> str:
    """Why it cannot run here; "" when it can."""
    if not sys.platform.startswith("linux"):
        return "Linux only"

    if not usable():
        return "needs PipeWire and pw-cat"

    return ""


def _state():
    from PyQt6.QtMultimedia import QAudio

    return QAudio.State, QAudio.Error


class Sink:
    """pw-cat fed through a pipe by a thread of its own: what is given waits in `ring`, goes into
    the pipe only while it has room (whole writes of at most PIPE_BUF, never blocking), and
    silence goes in instead while nothing is given, so pw-cat never waits on its input. What is
    queued is the ring and the song's part of the pipe, silence told apart in `segs`."""

    def __init__(self, dev, rate: int, ch: int) -> None:
        self.target = bytes(dev.id()).decode(errors="replace") if dev is not None else ""
        self.rate, self.ch = int(rate), int(ch)
        self.frame = 4 * self.ch
        self.size = int(self.rate * 0.5) * self.frame
        self.vol = 1.0
        self.paused = False
        self.proc: subprocess.Popen | None = None
        self.fd = -1
        self.err = None
        self.ring = bytearray()
        self.segs: collections.deque = collections.deque()     # [song's or silence, bytes] in the pipe, oldest first
        self.sent = 0                       # bytes ever put in the pipe
        self.gone = 0                       # ...of which pw-cat has read
        self.pipe = 0
        self.step = 0
        self._lock = threading.Lock()
        self._closed = False
        self._t: threading.Thread | None = None

    def setBufferSize(self, n: int) -> None:                # noqa: N802
        self.size = int(n)

    def bufferSize(self) -> int:                            # noqa: N802
        return self.size

    def start(self):
        props = ("{ node.force-rate = 0, application.name = \"Mild Lyrics\", node.name = \"mild-lyrics\", "
                 f"node.description = \"Mild Lyrics\", media.role = \"Music\", application.process.id = {os.getpid()} }}")
        cmd = [shutil.which("pw-cat") or "pw-cat", "--playback", "--raw", "--format", "f32",
               "--rate", str(self.rate), "--channels", str(self.ch), "--latency", LATENCY, "-P", props]

        if self.target:
            cmd += ["--target", self.target]

        try:
            self.proc = subprocess.Popen(cmd + ["-"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL)
        except OSError as e:
            self.err = str(e)

            return None

        import fcntl

        self.fd = self.proc.stdin.fileno()
        want = max(4096, int(PIPE_S * self.rate) * self.frame)
        want = 1 << (want.bit_length() - 1)     # the kernel rounds up to a power of two: down instead

        try:
            self.pipe = fcntl.fcntl(self.fd, F_SETPIPE_SZ, want)
        except OSError:
            self.pipe = 65536

        os.set_blocking(self.fd, False)

        # whole frames, at most PIPE_BUF: a write is all in the pipe or none of it
        self.step = max(self.frame, min(4096, self.pipe // 8) // self.frame * self.frame)
        self._t = threading.Thread(target=self._run, daemon=True, name="pw-out")

        self._t.start()
        return self

    def write(self, data) -> int:
        with self._lock:
            self.ring += data

        return len(data)

    def bytesFree(self) -> int:                             # noqa: N802
        return max(0, self.size - self.queued())

    def state(self):
        S, _E = _state()

        if self._closed or self.proc is None or self.proc.poll() is not None:
            return S.StoppedState

        return S.SuspendedState if self.paused else S.ActiveState

    def error(self):
        _S, E = _state()

        return E.OpenError if self.err else E.NoError

    def setVolume(self, v: float) -> None:                  # noqa: N802
        self.vol = max(0.0, float(v))

    def volume(self) -> float:
        return self.vol

    def suspend(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def reset(self) -> None:
        with self._lock:
            self.ring.clear()

    def stop(self) -> None:
        self._closed = True
        p = self.proc

        if p is not None and p.poll() is None:
            try:
                p.kill()
            except OSError:
                pass

        if self._t is not None and self._t is not threading.current_thread():
            self._t.join(0.5)

        if p is not None:
            try:
                p.stdin.close()
            except OSError:
                pass

            try:
                p.wait(0.5)
            except subprocess.TimeoutExpired:
                pass

    def _in_pipe(self) -> int:
        """Bytes pw-cat has not read yet."""
        import fcntl
        import termios

        b = array.array("i", [0])

        fcntl.ioctl(self.fd, termios.FIONREAD, b)
        return b[0]

    def queued(self) -> int:
        """Bytes given and not yet read by pw-cat: the ring and the song's part of the pipe."""
        with self._lock:
            return len(self.ring) + self._songs_in_pipe()

    def _songs_in_pipe(self) -> int:
        if self.fd < 0 or self._closed:
            return 0

        try:
            inp = self._in_pipe()
        except OSError:
            return 0

        read = self.sent - inp - self.gone          # read since last looked: off the oldest

        while read > 0 and self.segs:
            if self.segs[0][1] <= read:
                read -= self.segs[0][1]
                self.gone += self.segs.popleft()[1]
            else:
                self.segs[0][1] -= read
                self.gone += read

                read = 0

        return sum(n for song, n in self.segs if song)

    def _run(self) -> None:
        """The thread that keeps the pipe filled, with the song or with silence."""
        quiet = bytes(self.step)

        while not self._closed:
            with self._lock:
                try:
                    room = self.pipe - self._in_pipe()
                except OSError:
                    return

                data = b""

                if room >= self.step:
                    if self.ring and not self.paused:
                        data = bytes(self.ring[:self.step])
                        song = True
                    elif self.pipe - room < QUIET_MOST * self.step:   # nothing given: enough to ride on
                        data, song = quiet, False

                if data:
                    out = data if self.vol == 1.0 or not song else \
                        (np.frombuffer(data, np.float32) * np.float32(self.vol)).tobytes()

                    try:
                        n = os.write(self.fd, out)
                    except BlockingIOError:
                        n = 0
                    except OSError:                 # pw-cat is gone: state() says so
                        return

                    if n:
                        if song:
                            del self.ring[:n]

                        self.sent += n
                        if self.segs and self.segs[-1][0] == song:
                            self.segs[-1][1] += n
                        else:
                            self.segs.append([song, n])

            if not data:
                time.sleep(max(LOOK_LEAST, (self.pipe - room) / (8.0 * self.rate * self.frame)))
