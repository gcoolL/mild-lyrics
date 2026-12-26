"""A sung song in another key: its band and its vocal moved together in one go, ahead of where
it plays, so Sing's level still moves at once. Notes: docs/notes/mild-lyrics/sound/key_shift.md."""

from __future__ import annotations

import subprocess
import threading
import time

BLOCK = 8192            # frames handed over at once
PRE = 11025             # frames before the start put through first: the filter's own run-in
AHEAD = 20.0            # seconds made ahead of where the song plays
PATIENCE = 1.5          # ...and how close it may come before an unsplit chunk goes as it is
ROOM = 2.0              # kept at 1/ROOM of full scale: a key can take Bibby 0.5 dB past it, and the int16 would clip


class Keyed:
    """`pcm` (n, 2) int16 with `voice` (sing.Voice) out of it, `key` semitones away, from frame
    `start` on. Frames are the song's own: what get(a, b) gives is that part of the song."""

    def __init__(self, pcm, voice, start: int, key: float, sr: int) -> None:
        import numpy as np

        self.pcm, self.voice, self.key, self.sr = pcm, voice, key, sr
        self.n = len(pcm)
        self.lo = self.hi = max(0, min(self.n, int(start)))     # made so far, one run
        self.at = self.lo               # where the song is written from: the feed moves it
        self.failed = ""
        self.gain = 1.0                 # what is kept is this much too quiet
        self.out = np.zeros((self.n, 4), np.int16)              # band L R, vocal L R; pages come as written
        self._closed = False

        threading.Thread(target=self._run, daemon=True, name="key-shift").start()

    def get(self, a: int, b: int):
        """(band, vocal) of frames a..b as float32, None while they are not made."""
        import numpy as np

        if a < self.lo or b > self.hi:
            return None

        x = self.out[a:b].astype(np.float32)

        if self.gain != 1.0:
            x *= np.float32(self.gain)

        return x[:, :2], x[:, 2:]

    def covers(self, frame: int) -> bool:
        """Whether a jump to `frame` goes on in what is made, or just past it."""
        return not self._closed and self.lo <= frame <= self.hi

    def close(self) -> None:
        self._closed = True

    def _block(self, a: int, b: int):
        """Band and vocal of a..b, waiting for the vocal's split while there is time to."""
        import numpy as np

        v = self.voice

        while v is not None and not v.failed and not (v.has(a) and v.has(b - 1)) and not self._closed \
                and a - self.at > PATIENCE * self.sr:
            time.sleep(0.05)

        x = np.zeros((b - a, 4), np.int16)
        mix = self.pcm[a:b].astype(np.int32)

        if v is not None and v.data is not None and v.has(a) and v.has(b - 1) and b <= len(v.data):
            voc = np.asarray(v.data[a:b])
            mix = mix - voc
            x[:, 2:] = voc

        x[:, :2] = np.clip(mix, -32768, 32767)

        return x

    def _run(self) -> None:
        from sound import bibby as BB

        if not BB.on():
            return self._in_ffmpeg()

        self.gain = ROOM

        try:
            self._in_bibby(BB)
        except (RuntimeError, MemoryError) as e:
            self.failed = str(e)[:160] or type(e).__name__

    def _in_bibby(self, BB) -> None:
        import numpy as np

        at = fed = self.lo

        def more():
            nonlocal fed

            if fed >= self.n or self._closed:
                return None

            a, fed = fed, min(self.n, fed + BLOCK)

            return self._block(a, fed).astype(np.float32) / np.float32(32768)      # full scale: Bibby limits to it

        st = BB.Stretch(more, 4, self.sr, 1.0, self.key)

        try:
            while not self._closed:
                if at - self.at > AHEAD * self.sr:
                    time.sleep(0.1)
                    continue

                x = st.take()

                if not len(x):
                    break

                self.out[at:at + len(x)] = np.clip(x * np.float32(32768 / ROOM), -32768, 32767)
                self.hi = at = at + len(x)
        finally:
            st.close()

    def _in_ffmpeg(self) -> None:
        import numpy as np
        import gapless_player as GP

        af, early = GP.pitched(self.key)
        first = max(0, self.lo - PRE)

        try:
            proc = subprocess.Popen(
                [GP._exe(), "-nostdin", "-v", "error", "-f", "s16le", "-ar", str(self.sr), "-ac", "4", "-i", "pipe:0",
                 "-af", af, "-f", "s16le", "-ar", str(self.sr), "-ac", "4", "pipe:1"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=GP._NO_WINDOW)
        except OSError as e:
            self.failed = str(e)[:160]

            return

        threading.Thread(target=self._feed, args=(proc, first), daemon=True, name="key-shift-in").start()

        # Frame j that comes out is the song's frame first + j + early: put back in its place.
        at, left = first + int(round(early * self.sr)), b""

        try:
            while not self._closed:
                data = proc.stdout.read1(1 << 16)

                if not data:
                    break

                data = left + data
                k = len(data) // 8
                left = data[k * 8:]
                x = np.frombuffer(data, np.int16, k * 4).reshape(-1, 4)
                a, b = max(at, self.lo), min(at + k, self.n)

                if b > a:
                    self.out[a:b] = x[a - at:b - at]
                    self.hi = b

                at += k
        except (OSError, ValueError):
            pass

        if self._closed:
            proc.kill()

        code = proc.wait()

        proc.stdout.close()
        if not self._closed:
            if code or at < self.n - self.sr:
                self.failed = f"ffmpeg ended early ({code})"
            else:
                self.hi = self.n            # the filter's last few ms, if it kept them: silence

    def _feed(self, proc, a: int) -> None:
        try:
            while a < self.n and not self._closed:
                if a - self.at > AHEAD * self.sr:
                    time.sleep(0.1)
                    continue

                b = min(self.n, a + BLOCK)

                proc.stdin.write(self._block(a, b).tobytes())

                a = b
        except (OSError, ValueError):
            pass

        try:
            proc.stdin.close()
        except OSError:
            pass
