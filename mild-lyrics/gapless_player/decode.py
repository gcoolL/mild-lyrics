"""One file decoded by ffmpeg, and a song as the writer holds it."""

from __future__ import annotations

import collections
import subprocess
import threading
import time

import numpy as np
from PyQt6.QtCore import QUrl

from sound import bibby as BB
from .effects import _sound, _space, BIBBY_RATES
from .tuning import _DUR, _exe, _NO_WINDOW, _OUT_RATE, AHEAD, RATE, REFILL, TRIM_FLOOR


class _Decode:
    """One song from `start` seconds: ffmpeg decoding it to float32 stereo on two threads of its
    own, at most AHEAD seconds ahead of what take() has had. At `asked` Hz, or (None) at the
    song's own rate, read from ffmpeg's report into `rate`; at `tempo` (1: as it is) and `key`
    semitones away, in ffmpeg or (Bibby) on what it decoded; through headphone mode `space` (SPACES)."""

    def __init__(self, src: str, start: float, asked: int | None, tempo: float = 1.0,
                 space: str = "off", key: float = 0) -> None:
        self.src, self.start, self.asked = src, max(0.0, float(start)), asked
        self.rate = asked
        self.duration: float | None = None      # the whole song's, from ffmpeg's report
        self.error = ""
        self.eof = False
        self.born = time.monotonic()
        self.got = 0                            # bytes ever decoded
        self._chunks: collections.deque = collections.deque()
        self._have = 0                          # bytes not yet taken
        self._head = 0                          # bytes of _chunks[0] already taken
        self._cv = threading.Condition()
        self._cap = int(AHEAD * (asked or RATE)) * 8
        self._low = self._cap - int(REFILL * (asked or RATE)) * 8
        self._closed = False
        self._tail: collections.deque = collections.deque(maxlen=6)    # ffmpeg's last words
        chain, self.shift = _sound(tempo, key)
        self._bibby = (tempo, key) if chain == [BIBBY_RATES] else None      # as chosen when it was asked
        cmd = [_exe(), "-nostdin", "-hide_banner", "-nostats"]

        if self.start > 0:
            cmd += ["-ss", f"{self.start:.3f}"]

        cmd += ["-i", src]
        cmd += _space(space, chain)
        cmd += ["-f", "f32le", "-ac", "2"]
        cmd += (["-ar", str(asked)] if asked else []) + ["pipe:1"]
        try:
            self._proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
        except OSError as e:
            self._proc, self.error, self.eof = None, f"ffmpeg would not start: {e}", True

            return

        self._talker = threading.Thread(target=self._talk, daemon=True, name="gapless-ffmpeg")

        self._talker.start()
        threading.Thread(target=self._pump, daemon=True, name="gapless-decode").start()

    def _talk(self) -> None:
        """ffmpeg's report, read as it comes: the song's length and rate, and why it failed."""
        out = False                     # past the input's lines: a float WAV's rate reads like the output's

        try:
            for raw in self._proc.stderr:
                line = raw.decode("utf-8", "replace").strip()

                if not line:
                    continue

                self._tail.append(line)

                out = out or line.startswith("Output #")

                if self.duration is None:
                    m = _DUR.search(line)

                    if m:
                        h, mi, s = m.groups()
                        self.duration = int(h) * 3600 + int(mi) * 60 + float(s)

                if out and self.rate is None:
                    m = _OUT_RATE.search(line)

                    if m:
                        self.rate = int(m.group(1))
        except (OSError, ValueError):
            pass

    def _pump(self) -> None:
        """ffmpeg's sound into `_chunks`, waiting while there is enough; then its end seen to."""
        read, st = self._raw, None

        try:
            if self._bibby is not None:
                st = BB.Stretch(self._frames, 2, self._rate_known(), *self._bibby)
                read = lambda: st.take().tobytes()      # noqa: E731

            while True:
                data = read()

                if not data:
                    break

                with self._cv:
                    if self._have >= self._cap:
                        while self._have > self._low and not self._closed:
                            self._cv.wait(1.0)

                    if self._closed:
                        break

                    self._chunks.append(data)
                    self._have += len(data)
                    self.got += len(data)
        except (OSError, ValueError):
            pass
        except (RuntimeError, MemoryError) as e:        # Bibby's
            self.error = str(e)[:200] or type(e).__name__

        if st is not None:
            st.close()

        if (self._closed or self.error) and self._proc.poll() is None:
            try:
                self._proc.kill()
            except OSError:
                pass

        code = self._proc.wait()

        self._talker.join(1.0)          # its report read to the end: the rate is known if it ever was
        for f in (self._proc.stdout, self._proc.stderr):
            try:
                f.close()
            except OSError:
                pass

        with self._cv:
            if not self._closed and not self.got and code != 0 and not self.error:
                self.error = (self._tail[-1] if self._tail else f"ffmpeg ended ({code})")[:200]

            self.eof = True

            self._cv.notify_all()

    def _raw(self) -> bytes:
        return self._proc.stdout.read1(65536)

    def _frames(self):
        """What ffmpeg decoded next, [n, 2] float32 (for Bibby); None at its end."""
        data = self._part

        while len(data) < 8:
            more = b"" if self._closed else self._raw()

            if not more:
                return None

            data += more

        k = len(data) - len(data) % 8
        self._part = data[k:]

        return np.frombuffer(data[:k], np.float32).reshape(-1, 2)

    _part = b""                             # of a frame, the pipe having cut it in two

    def _rate_known(self) -> int:
        """The rate, once ffmpeg has said it (before its first sound, but on the other thread)."""
        while self.rate is None and self._talker.is_alive() and not self._closed:
            time.sleep(0.001)

        return self.rate or RATE

    def ready(self) -> bool:
        """Sound to write (its rate known), or the end."""
        return self.eof or (self.got > 0 and self.rate is not None)

    def take(self, frames: int) -> bytes:
        """Up to `frames` frames decoded by now, b"" when none are."""
        parts = []

        with self._cv:
            k = min(frames * 8, self._have - self._have % 8)
            left = k

            while left:
                c = self._chunks[0]
                avail = len(c) - self._head

                if avail <= left:
                    parts.append(c[self._head:] if self._head else c)
                    self._chunks.popleft()

                    self._head = 0

                    left -= avail
                else:
                    parts.append(c[self._head:self._head + left])
                    self._head += left

                    left = 0

            self._have -= k
            if self._have <= self._low:
                self._cv.notify_all()

        return b"".join(parts)

    def _cut(self, frames: int, end: bool) -> int:
        """The near-silent run at the start or `end` of what is not yet taken, dropped when it is
        at most `frames` long (and something louder follows it). How many frames were dropped."""
        b = max(1, (self.rate or RATE) // 1000)             # 1 ms

        with self._cv:
            have = self._have // 8
            n = min(have, frames + b)

            if n < 2 * b:
                return 0

            parts, left = [], n * 8

            if end:
                for c in reversed(self._chunks):
                    parts.append(c[-left:] if len(c) > left else c)
                    left -= len(parts[-1])
                    if left <= 0:
                        break

                raw = b"".join(reversed(parts))[-n * 8:]
            else:
                for i, c in enumerate(self._chunks):
                    c = c[self._head:] if i == 0 else c

                    parts.append(c[:left])
                    left -= len(parts[-1])
                    if left <= 0:
                        break

                raw = b"".join(parts)[:n * 8]

            y = (np.frombuffer(raw, np.float32).reshape(-1, 2) ** 2).mean(axis=1)

            if end:
                y = y[::-1]

            m = len(y) // b
            loud = np.nonzero(y[:m * b].reshape(m, b).mean(axis=1) >= TRIM_FLOOR ** 2)[0]

            if not len(loud):
                return 0                    # quiet all through what was looked at: a real silence

            run = int(loud[0]) * b          # whole quiet milliseconds at the edge

            if run <= 0 or run > frames:
                return 0

            drop = run * 8

            self._have -= drop
            if end:
                while drop:
                    c = self._chunks[-1]
                    left = len(c) - (self._head if len(self._chunks) == 1 else 0)

                    if left <= drop:
                        drop -= left

                        self._chunks.pop()
                        if not self._chunks:
                            self._head = 0
                    else:
                        self._chunks[-1] = c[:len(c) - drop]
                        drop = 0
            else:
                self._head += drop
                while self._chunks and self._head >= len(self._chunks[0]):
                    self._head -= len(self._chunks.popleft())

            return run

    def trim_end(self, frames: int) -> int:
        """At a join: the padding after the song's last sound, when decoded to the end and not
        yet written."""
        return self._cut(frames, True) if self.eof else 0

    def trim_start(self, frames: int) -> int:
        """At a join: the padding before the song's first sound, before any of it is written."""
        return self._cut(frames, False)

    def avail(self) -> int:
        """Frames decoded and not yet taken."""
        with self._cv:
            return self._have // 8

    def done(self) -> bool:
        """Decoded to its end, and all of it taken."""
        with self._cv:
            return self.eof and self._have < 8

    def close(self) -> None:
        with self._cv:
            self._closed = True

            self._chunks.clear()

            self._have = 0

            self._cv.notify_all()

        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.kill()
            except OSError:
                pass


class _Song:
    """A song in the output's stream: where it is read from, its volume, the second of it its
    decoder starts at, and the stream frame (frames written before it) it was first written at."""

    def __init__(self, url: QUrl, vol: float) -> None:
        self.url, self.vol = QUrl(url), vol
        self.src = url.toLocalFile() if url.isLocalFile() else url.toString()
        self.dec: _Decode | None = None
        self.start_s = 0.0
        self.at: int | None = None
        self.dur: float | None = None
        self.trimmed = False                # its end looked at for padding, the next song joining
        self.tempo = 1.0                    # song seconds per second of its sound
        self.shift = 0.0                    # the stretcher's: see effects._sound
        self.key = 0                        # semitones: this song's alone, the next one starts at 0
        # Crossfaded into (one engine, 12-13): over `fade` seconds of sound, the song before it
        # left `cut` seconds short (its silent end, smart_fade), this one from `skip` (its
        # silent start). `cross`: the stream frame it is heard from, half way through the fade
        # (the two-player crossfade's hand-over); None: from `at`.
        self.fade = self.cut = self.skip = 0.0
        self.cross: int | None = None
        self.fade_n = self.fade_from = 0    # frames the fade it came in under lasts, and where in it that began

    def start(self, at_s: float, rate: int | None, tempo: float = 1.0, space: str = "off") -> None:
        self.close()

        self.dec = _Decode(self.src, at_s, rate, tempo, space, self.key)
        self.start_s, self.at, self.trimmed, self.cross = max(0.0, at_s), None, False, None
        self.tempo = tempo
        self.shift = self.dec.shift

    def at_out(self, frames: int, rate: int) -> float:
        """The second of the song `frames` of its sound after its first."""
        return self.start_s + self.shift + frames * self.tempo / float(rate)

    def duration(self) -> float | None:
        dec = self.dec

        if self.dur is None and dec is not None and dec.duration:
            self.dur = dec.duration

        return self.dur

    def failed(self) -> str:
        dec = self.dec

        return dec.error if dec is not None and dec.error and not dec.got else ""

    def close(self) -> None:
        if self.dec is not None:
            self.dec.close()

            self.dec = None
