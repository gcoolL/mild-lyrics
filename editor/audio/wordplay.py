"""One word of the song heard by itself, from the strip, through an output of
its own: the song stays where it is. Notes: docs/notes/editor/audio/wordplay.md."""

from __future__ import annotations

import subprocess
import time

from PyQt6.QtCore import QObject, Qt, QThread, QTimer, pyqtSignal

RATE = 48000
PAD = 0.25          # s decoded either side of the word and cut off again
SMEAR = (0.02, 0.05)    # s of song kept before and after a stretched word: what is smeared
BEFORE = 0.04       # s heard before the word, faded in over: cut at the edge it sounded clipped
AFTER = 0.06        # s heard after it, faded out over
EDGE = 0.002        # s: the least fade, where the song has no room for those
LEAD = 0.04         # s of silence first, for an output that swallows its start
TAIL = 0.15         # s of silence last: stopping the output cuts this, not the word
STUCK = 2.0         # s the output may take nothing before it is given up
TICK_MS = 4


def _ffmpeg(args: list, given: bytes | None = None):
    """What ffmpeg makes of `args`, float32 stereo at RATE; None when it fails."""
    import numpy as np
    import gapless_player as GP

    cmd = [GP._exe(), "-v", "error", *args, "-f", "f32le", "-ac", "2",
           "-ar", str(RATE), "pipe:1"]
    feed = {"stdin": subprocess.DEVNULL} if given is None else {"input": given}

    try:
        raw = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             check=True, creationflags=GP._NO_WINDOW, **feed).stdout
    except (OSError, subprocess.SubprocessError):
        return None

    return np.frombuffer(raw[:len(raw) - len(raw) % 8], dtype="<f4").reshape(-1, 2)


def cut(path: str, start: float, end: float, before: float = 0.0,
        after: float = 0.0):
    """The song from `start` to `end`, whole, faded in over the `before` s
    ahead of it and out over the `after` s behind; None when unreadable."""
    import numpy as np

    word, start, end = end - start, max(0.0, start - before), end + after
    first = max(0.0, start - PAD)
    pcm = _ffmpeg(["-ss", f"{first:.6f}", "-t", f"{end + PAD - first:.6f}",
                   "-i", path, "-vn", "-map", "0:a:0"])

    if pcm is None:
        return None

    pcm = pcm[round((start - first) * RATE):round((end - first) * RATE)].copy()

    if not len(pcm):
        return None

    after = len(pcm) / RATE - before - word         # less where the song ends

    for part, fade in ((pcm, before), (pcm[::-1], after)):
        n = min(int(max(EDGE, fade) * RATE), len(pcm) // 2)

        part[:n] *= (0.5 - 0.5 * np.cos(np.pi * (np.arange(n) + 0.5) / max(1, n))
                     ).astype("float32")[:, None]

    return pcm


def stretched(pcm, tempo: float):
    """A cut word at `tempo`, its pitch kept. Stretched by itself in silence:
    the stretcher smears over the edges, and would let the neighbours in."""
    import numpy as np
    import gapless_player as GP
    from sound import bibby as BB

    chain, shift = GP._sound(tempo, 0)

    if not chain:
        return pcm

    pad = np.zeros((int(PAD * RATE), 2), dtype="float32")
    pcm, word = np.concatenate([pad, pcm, pad]), len(pcm)

    if BB.on():
        got = BB.whole(pcm, RATE, tempo)
    else:
        got = _ffmpeg(["-f", "f32le", "-ar", str(RATE), "-ac", "2", "-i", "pipe:0",
                       "-af", ",".join(chain)], pcm.tobytes())

    if got is None:
        return None

    a = PAD - shift - SMEAR[0]
    b = PAD - shift + word / RATE + SMEAR[1]

    return got[max(0, round(a / tempo * RATE)):round(b / tempo * RATE)]


class _Voice(QThread):
    """Decodes one word, plays it, and ends."""

    failed = pyqtSignal(str)

    def __init__(self, path, start, end, tempo, device, volume, wait) -> None:
        super().__init__()

        self.word, self.tempo = (path, start, end), tempo
        self.device, self.volume, self.wait_s = device, volume, wait
        self.stopping = False
        self.clock = None       # (s of the sound the output has taken, when), once it plays
        self.lead = 0.0         # s of the sound before the word itself begins

    def run(self) -> None:
        import numpy as np

        born = time.perf_counter()
        path, start, end = self.word        # the margins as heard, whatever the tempo
        before = min(start, BEFORE * self.tempo)
        pcm = cut(path, start, end, before, AFTER * self.tempo)
        plain = pcm

        if pcm is not None:
            pcm = stretched(pcm, self.tempo)

        if self.stopping:
            return

        if pcm is None:
            self.failed.emit("could not read that word from the audio")
            return

        from sound import out_delay as OD, sound_out as SO
        from PyQt6.QtMultimedia import QAudio, QAudioSink, QMediaDevices

        dev = SO.fresh(self.device or QMediaDevices.defaultAudioOutput())
        fmt = SO.float_format(dev, RATE)        # mono for a headset in a call
        size = 4 * fmt.channelCount()
        sink = QAudioSink(dev, fmt)

        sink.setBufferSize(int(0.5 * RATE) * size)
        sink.setVolume(self.volume)

        io = sink.start()

        if io is None or sink.error() != QAudio.Error.NoError:
            self.failed.emit("no audio output to play the word on")
            return

        OD.playing_to(dev)

        lead = max(LEAD, self.wait_s - (time.perf_counter() - born))
        self.lead = lead + (before + (0.0 if pcm is plain else SMEAR[0])) / self.tempo
        quiet = [np.zeros((int(s * RATE), 2), dtype="float32") for s in (lead, TAIL)]
        self.left = memoryview(SO.packed(
            np.concatenate([quiet[0], pcm, quiet[1]]), fmt.channelCount()))
        self.wrote, self.took = 0, (-1, time.perf_counter())

        self._tick(sink, io, size)

        timer = QTimer()

        timer.setTimerType(Qt.TimerType.PreciseTimer)
        timer.timeout.connect(lambda: self._tick(sink, io, size))
        timer.start(TICK_MS)
        self.exec()
        timer.stop()
        sink.setVolume(0.0)
        sink.reset()
        sink.stop()

    def _tick(self, sink, io, size: int) -> None:
        if self.stopping:
            self.quit()
            return

        room = sink.bytesFree() // size * size

        if self.left and room:
            n = max(0, io.write(bytes(self.left[:room])))
            self.left, self.wrote = self.left[n:], self.wrote + n

        now, waiting = time.perf_counter(), sink.bufferSize() - sink.bytesFree()

        self._mark(now, (self.wrote - waiting) / size / RATE)

        state = (len(self.left), waiting)

        if state != self.took[0]:
            self.took = (state, now)

        if (not self.left and waiting < size) or now - self.took[1] > STUCK:
            self.quit()


    def _mark(self, now: float, taken: float) -> None:
        """The output takes the sound in blocks: a clock running on through
        the middle of them, only steered by what it has taken."""
        if self.clock is None:
            if taken > 0:
                self.clock = (0.5 * taken, now)

            return

        at = self.clock[0] + now - self.clock[1]
        off = taken - at
        self.clock = (at + off * 0.1 if abs(off) < 0.05 else taken, now)

    def place(self, late: float) -> float | None:
        """Song seconds into the word heard now, by an output `late` seconds
        behind; None before it is heard and once it is over."""
        clock = self.clock

        if clock is None or self.stopping:
            return None

        at = (clock[0] + time.perf_counter() - clock[1] - late - self.lead) * self.tempo

        return at if 0.0 <= at <= self.word[2] - self.word[1] else None


class WordPlayer(QObject):
    """Plays one word at a time; another one, or stop(), cuts the last off."""

    failed = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self._voices: list[_Voice] = []

    def play(self, path: str, start: float, end: float, tempo: float = 1.0,
             device=None, volume: float = 1.0, wait: float = 0.0) -> None:
        """`wait`: seconds from now before it may sound (what was playing drains)."""
        self.stop()

        self._voices = [v for v in self._voices if not v.isFinished()]
        v = _Voice(path, start, end, tempo, device,
                   max(0.0, min(1.0, float(volume))), wait)

        v.failed.connect(self.failed)
        self._voices.append(v)
        v.start()

    def going(self) -> bool:
        """Whether a word is being read or heard."""
        return any(not v.stopping and not v.isFinished() for v in self._voices)

    def place(self, late: float = 0.0) -> float | None:
        """_Voice.place, of the word last asked for."""
        return self._voices[-1].place(late) if self.going() else None

    def stop(self) -> None:
        for v in self._voices:
            v.stopping = True

    def close(self) -> None:
        self.stop()

        # One still running (a slow disk) is kept: Qt aborts on dropping it.
        self._voices = [v for v in self._voices if not v.wait(1000)]
