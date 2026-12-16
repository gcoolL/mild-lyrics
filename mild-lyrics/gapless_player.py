"""Gapless playback: one output, the songs written into it back to back.

Two QMediaPlayers, the next started as the last one ends, left tens of ms at every join, both
songs sounding or neither: each opens its own output and is heard ~0.17 s after play(), by an
amount that varies (2026-12-08, recorded from the speakers: ~30 ms of both, up to a 19 ms dip).
Here ffmpeg decodes each song to float PCM and one QAudioSink is fed, the next song's samples
written straight after the last one's, so the join is exact to the sample.

GaplessPlayer stands where LocalPlayer's QMediaPlayer does (the calls and signals it uses, as
sing.SingPlayer does), at 1x; GaplessOut where its QAudioOutput does. set_next() names the song
to follow; `advanced` says when it is heard. Files and streams alike: ffmpeg reads the stream
relay's URL as Qt's player does. A song is decoded at most AHEAD seconds ahead, not held whole.

The output runs at the first song's own sample rate and the songs after it are decoded to that
rate, so an album at one rate is joined bit for bit: resampling each song on its own leaves an
edge at the join, and the system resamples the one stream after (as it does Sing's 44.1 kHz).
"""
from __future__ import annotations

import collections
import os
import re
import shutil
import subprocess
import threading
import time

import numpy as np
from PyQt6.QtCore import QByteArray, QMetaObject, QObject, Qt, QThread, QTimer, QUrl, pyqtSignal

import out_delay as OD

RATE = 48000              # frames a second when a song's own rate is not known
AHEAD = 2.0               # seconds a song is decoded ahead of what is written out
REFILL = 0.5              # ...topped up once this much of it is used: not woken for every write
BUFFER = 0.25             # seconds kept queued in the output, at first
BUFFER_MOST = 1.0         # ...doubled each time the writer was late and it ran dry, up to this
HOLD_MOST = 0.6           # a seek: the longest what is queued plays on, waiting for the new sound
TICK_MS = 20              # the writer's interval
START_MS = 3              # ...while it waits to see the output take the first sound
START_FOR = 1.0           # seconds it looks that often, at most
RAMP = 0.03               # seconds a change of a song's own level in the samples is spread over
VOL_FLOOR = 1e-5          # -100 dB: the least level in the sums, so one back from silence scales too
CHUNK = 2048              # frames written at a time, at most
FX_CHUNK = 8192           # ...with the enhancer on, whose cost under a busy window is per piece, not per frame
FX_LEAST = 4096           # ...and the least it is given, while half of what is kept queued is still there
STALLED = 1.5             # seconds an output may take nothing of what is queued before it is opened again...
UNDECODED = 5.0           # ...and a file's decoder give nothing before it is started again...
STUCK_MOST = 4            # ...each doubled for every try in a row, this many times at most
STUCK_OVER = 5.0          # seconds of sound after which the next try counts as the first again
LOST_STEP = (0.1, 1.0)    # seconds between tries at an output that will not open: at first, at most
LOST_FOR = 10.0           # ...and how long it is tried before the song is paused where it is
NEXT_WAIT = 3.0           # seconds the next song may keep the output silent before it is given up
EARLY = 5.0               # a stream that ends this far before its length was cut short, not over
# At a join, a song's last (and the next one's first) near-silent stretch is left out when it is
# this short: the encoder's padding, which YouTube's m4a does not mark for the decoder to drop.
# 8 of 40 kept songs ended in 5-22 ms of it, Easier to Run in 10 ms (2026-12-09): a hole in an
# album's unbroken join. A song that really ends in silence has far more than this of it.
TRIM_MOST = 0.03          # seconds
TRIM_FLOOR = 10 ** (-45 / 20)     # RMS of each 1 ms: its peaks reach -50 dB (Easier to Run's: -57 dB RMS)
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_DUR = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_OUT_RATE = re.compile(r"Audio: pcm_f32le.*?(\d+) Hz")


# The clock position() counts on with: time.monotonic steps 15.6 ms on Windows (CPython < 3.13).
_now = time.perf_counter

_FFMPEG: list = []         # where ffmpeg is, looked for once


def _exe() -> str:
    if not _FFMPEG:
        _FFMPEG.append(shutil.which("ffmpeg") or "")
    return _FFMPEG[0] or "ffmpeg"


def usable() -> str:
    """What gapless playback on one output lacks here, "" when nothing."""
    _exe()
    return "" if _FFMPEG[0] else "ffmpeg"


# Off 1x (the editor's slowed-down timing; Mild Lyrics' own player moves off this one instead):
# ffmpeg's rubberband, pitch kept, else atempo. Where each puts an onset, measured offline
# 2026-12-10 (half level of 300 ms tone bursts, from 0 or after -ss, 44.1 or 48 kHz):
# rubberband 28 ms x (tempo - 1) of song away from it (8 ms early at 0.69x, 14 at 0.5x),
# atempo 16-20 ms early at any tempo. `SHIFT` puts the clock there.
_STRETCH: list = []
_STRETCH_LOCK = threading.Lock()


def stretcher() -> str:
    """ffmpeg's time-stretch filter here: "rubberband", "atempo", or "" (asked of it once)."""
    with _STRETCH_LOCK:
        if not _STRETCH:
            found = ""
            try:
                out = subprocess.run([_exe(), "-hide_banner", "-filters"], capture_output=True,
                                     text=True, timeout=15, creationflags=_NO_WINDOW).stdout
                names = {w[1] for w in (ln.split() for ln in out.splitlines()) if len(w) > 2}
                found = next((n for n in ("rubberband", "atempo") if n in names), "")
            except (OSError, subprocess.SubprocessError):
                pass
            _STRETCH.append(found)
        return _STRETCH[0]


def prewarm() -> None:
    """Ask ffmpeg for its filters on a thread now, so the first slow-down does not wait for it.
    Once: the enhancer calls this on every change, a slider's drag included."""
    if _PREWARMED:
        return
    _PREWARMED.append(True)
    threading.Thread(target=stretcher, daemon=True, name="gapless-filters").start()


_PREWARMED: list = []


def _tempo(tempo: float) -> tuple[str, float]:
    """(the -af for `tempo`, seconds of song its onsets come early by: the clock's shift)."""
    if stretcher() == "rubberband":
        # Both channels stretched together: apart (ffmpeg's default) they drift in phase, and
        # music slowed down swirled between the ears (12-12, reported from Linux).
        return f"rubberband=tempo={tempo:.6f}:channels=together", 0.028 * (1.0 - tempo)
    parts, t = [], tempo                # atempo: 0.5..2 per instance in older ffmpeg
    while t < 0.5:
        parts.append(0.5)
        t /= 0.5
    while t > 2.0:
        parts.append(2.0)
        t /= 2.0
    parts.append(t)
    return ",".join(f"atempo={p:.6f}" for p in parts), 0.017


# Headphone sound (2026-12-13), in ffmpeg's own filters, so in every build of it:
#   crossfeed: some of each side into the other, low end mostly: speakers' blend, no hard L/R.
#   spatial:   each side straight to its own ear, and to the other ear as around a real head
#              (MIT's KEMAR at 30 degrees: 0.25 ms later, its head shadow, 10-25 dB down) at half
#              strength; the whole EQ'd so a centred sound is flat (+1.3/-1.9 dB), a hard-panned
#              one within ~2 dB at its own ear. hrtf/, 48 kHz, 4 channels: FL>L, FL>R, FR>L, FR>R.
# Two earlier tries, both by the user's ears on their headset: a 5.1 upmix through raw KEMAR
# was "really horrible" (smeared, the dummy's ear canal +11 dB at 2 kHz, peaks +7 dBFS); full
# virtual speakers, diffuse-field EQ'd, "just lower-quality" (filtered, and 4 dB quieter). Mixing
# the plain sound back over the latter was no cure: 0.2 ms apart they cancel (-8 dB at 60 Hz).
# The headphone filter takes ~5.8 dB off: SPACE_GAIN puts it back (RMS within 0.1 dB of plain on
# three loud masters), and a limiter with its delay made up holds the peaks to -0.5 dBFS (plain
# decoding of the same went over full scale; with it, ~0.4-1 dB under plain's RMS on dense
# metal). Onsets exact to the sample, length the same.
SPACES = ["off", "crossfeed", "spatial"]
SPACE_GAIN = 5.7          # dB
SPACE_RATE = 48000
SPACE_LIMIT = "alimiter=limit=0.944:attack=2:release=40:level=0:latency=1"
_HRIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "hrtf", "kemar-crossfeed-48k.wav")


def space_lacks() -> str:
    """What the spatial mode lacks here, "" when nothing (else crossfeed stands in)."""
    if not os.path.isfile(_HRIR):
        return "its HRTF file (hrtf/kemar-crossfeed-48k.wav)"
    return ""


def _space(mode: str, chain: list) -> list:
    """ffmpeg's arguments from the inputs on for headphone mode `mode`, after `chain` (filters
    such as the stretcher's) on the song's first audio stream."""
    if mode == "spatial" and not space_lacks():
        pre = ",".join(chain + [f"aresample={SPACE_RATE}", "aformat=channel_layouts=stereo"])
        post = f"headphone=map=FL|FR:hrir=multich:gain={SPACE_GAIN},{SPACE_LIMIT}"
        return ["-i", _HRIR, "-vn", "-filter_complex", f"[0:a:0]{pre}[s];[s][1:a]{post}[o]", "-map", "[o]"]
    if mode in ("crossfeed", "spatial"):
        chain = chain + ["crossfeed=strength=0.25"]
    return ["-vn", "-map", "0:a:0"] + (["-af", ",".join(chain)] if chain else [])


class _Decode:
    """One song from `start` seconds: ffmpeg decoding it to float32 stereo on two threads of its
    own, at most AHEAD seconds ahead of what take() has had. At `asked` Hz, or (None) at the
    song's own rate, read from ffmpeg's report into `rate`; at `tempo` (1: as it is); through
    headphone mode `space` (SPACES)."""

    def __init__(self, src: str, start: float, asked: int | None, tempo: float = 1.0,
                 space: str = "off") -> None:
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
        cmd = [_exe(), "-nostdin", "-hide_banner", "-nostats"]
        if self.start > 0:
            cmd += ["-ss", f"{self.start:.3f}"]
        cmd += ["-i", src]
        cmd += _space(space, [_tempo(tempo)[0]] if abs(tempo - 1.0) > 1e-6 else [])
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
        try:
            for raw in self._proc.stderr:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                self._tail.append(line)
                if self.duration is None:
                    m = _DUR.search(line)
                    if m:
                        h, mi, s = m.groups()
                        self.duration = int(h) * 3600 + int(mi) * 60 + float(s)
                if self.rate is None:
                    m = _OUT_RATE.search(line)
                    if m:
                        self.rate = int(m.group(1))
        except (OSError, ValueError):
            pass

    def _pump(self) -> None:
        out = self._proc.stdout
        try:
            while True:
                data = out.read1(65536)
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
        if self._closed and self._proc.poll() is None:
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
            if not self._closed and not self.got and code != 0:
                self.error = (self._tail[-1] if self._tail else f"ffmpeg ended ({code})")[:200]
            self.eof = True
            self._cv.notify_all()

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
                    if len(c) - (self._head if len(self._chunks) == 1 else 0) <= drop:
                        drop -= len(c) - (self._head if len(self._chunks) == 1 else 0)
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
        self.shift = 0.0                    # the stretcher's: see _tempo
        # Crossfaded into (one engine, 12-13): over `fade` seconds of sound, the song before it
        # left `cut` seconds short (its silent end, smart_fade), this one from `skip` (its
        # silent start). `cross`: the stream frame it is heard from, half way through the fade
        # (the two-player crossfade's hand-over); None: from `at`.
        self.fade = self.cut = self.skip = 0.0
        self.cross: int | None = None

    def start(self, at_s: float, rate: int | None, tempo: float = 1.0, space: str = "off") -> None:
        self.close()
        self.dec = _Decode(self.src, at_s, rate, tempo, space)
        self.start_s, self.at, self.trimmed, self.cross = max(0.0, at_s), None, False, None
        self.tempo = tempo
        self.shift = _tempo(tempo)[1] if abs(tempo - 1.0) > 1e-6 else 0.0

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


class _Feed(QThread):
    """The writer, on its own thread: the songs' samples into one QAudioSink, each song's
    first sample straight after the last song's last (sing._Feed's way, for a run of songs)."""

    def __init__(self, owner) -> None:
        super().__init__(owner)
        self.o = owner
        self.cmds: list = []
        self.t = None
        self.sink = self.io = None
        self.songs: list[_Song] = []        # the heard one first, then any written after it
        self.nxt: _Song | None = None       # named to follow, decoding, not yet written
        self.heard: _Song | None = None
        self.on = False
        self.ended = False
        self.told = None                    # the song whose readiness (or failure) was told
        self.gen = 0
        self.pos_gen = 0
        self.rate = RATE
        self.tempo = 1.0                    # what songs are decoded at (the editor slows them)
        self.space = "off"                  # ...and through: SPACES (headphone sound)
        self.fixed = False                  # the output's rate is set (by the first song played)
        self.written = 0                    # frames written since the output opened
        self.g = 0.0                        # the gain the last frame was written at
        # The volume is the output's (`R`), set as it plays: written into the samples it waited
        # out the queue, 0.25 s and more (2026-12-09). The samples carry each song's level over R,
        # so a join still steps exactly at its first sample.
        self.R = 1.0
        self.vols: list = []                # (song, volume) from the GUI, newest last
        self.poke = None                    # a 0 ms single shot on this thread: applies them at once
        self.last = None                    # (when the last tick ended, s queued then, wrote then)
        self.ahead = BUFFER
        self.waiting = None                 # since when the output is dry, waiting on the next song
        self.trims: list = []               # (end or start, frames) left out at joins, newest last
        # The Stereo Enhancer (enhancer.Chain), on the samples after each song's level and before
        # the output's volume. Made with the output, at its rate; LATENCY frames behind what goes
        # in, which _where() takes off. `fx` its settings (None: off); `fx_next` a change from the
        # GUI thread, taken up at the next write without a restart (on or off restarts: "fx").
        self.fx = None
        self.fx_next = None
        self.chain = None
        self.flushed = False                # the chain's last LATENCY frames written at the end
        self.fading: dict | None = None     # a crossfade being written: {a, b, n frames, i done}
        # A seek (and a speed, headphone or enhancer change) while playing: what is queued plays
        # on until the new place has sound, then the output is emptied and written from there.
        # Emptied at once, each lyric-line click was 0.18 s of silence (0.35 s 1 in 10, 12-13),
        # ffmpeg's start; Qt's player, 0.02. Since when (None: not holding).
        self.hold: float | None = None
        # The output sounds once it has taken more than `taken0` frames: what it had when it
        # opened, resumed or ran dry. Queued is not heard yet (an output takes 10-130 ms to
        # start): counted as heard, the clock ran ahead of the sound and was pulled back.
        self.taken0 = 0
        self.moving = False                 # it has: seen by the last mark
        self.began = 0.0                    # when it was last waited for (START_FOR)
        # An output can die by itself. Qt's sink then has no stream: it takes nothing, a pause and
        # a resume do nothing to it, and the clock stood still until the next seek opened another
        # (the editor, 2026-12-15, filmed after a click on its strip; read in Qt's source and made
        # to happen here, the cause on that machine not seen). _stuck looks for it at every tick,
        # _revive opens it again.
        self.took = (0, 0.0)                # (frames it had taken, since when no more)
        self.tries, self.revived = 0, 0.0   # times opened again in a row, when last
        self.place = (None, 0.0)            # (song, second of it) last known to be heard
        # No output opens for a moment while a headset goes and the system moves on to another.
        # Told as an error of the song, its good link was thrown away for new ones (2026-12-15,
        # a Bluetooth headset dropping out: nothing played again). The song waits instead.
        self.lost: float | None = None      # since when none has opened (None: not so)
        self.lost_n, self.again = 0, 0.0    # tries since then, when the next is due
        self.opened = 0                     # the rate an output last opened at
        self.fx_late = False                # the enhancer asked for before scipy was in: plain till then
        self.fade_heard = None              # (s long, done 0..1) of the one heard: for the GUI

    def send(self, what: str, arg=None) -> None:
        """A command, waking the writer where it sleeps (paused or stopped it does not tick)."""
        self.cmds.append((what, arg))
        t = self.t
        if t is not None:
            QMetaObject.invokeMethod(t, "start", Qt.ConnectionType.QueuedConnection)

    def run(self) -> None:
        self.t = QTimer()
        self.t.setInterval(TICK_MS)
        # Direct: this QThread object belongs to the GUI thread, and a slot of it is queued there
        # -- the writer ran on the GUI thread, and close()'s wait() kept it from ever quitting.
        self.t.timeout.connect(self.tick, Qt.ConnectionType.DirectConnection)
        # Not send(): restarting the tick's timer for each of a drag's volumes would hold it off.
        self.poke = QTimer()
        self.poke.setSingleShot(True)
        self.poke.setInterval(0)
        self.poke.timeout.connect(self._volume, Qt.ConnectionType.DirectConnection)
        self.t.start()
        self.exec()
        self.t.stop()
        self._close()
        self._drop_all()

    def set_volume(self, song, v: float) -> None:
        """GUI thread: `song`'s volume is now `v` (None: only the mute changed)."""
        self.vols.append((song, v))
        p = self.poke
        if p is not None:
            QMetaObject.invokeMethod(p, "start", Qt.ConnectionType.QueuedConnection)

    def _volume(self) -> None:
        """The volumes asked for, at once. One for a song being heard or written scales the
        output (R), and the songs queued after it with it: the change is heard now, on all of
        them. Any other song's level is only kept, for when it is written."""
        while self.vols:
            song, v = self.vols.pop(0)
            if song is None:
                continue
            v = max(VOL_FLOOR, v)
            if song in self.songs:
                k = v / (song.vol if song.vol > 0 else VOL_FLOOR)
                self.R *= k
                for s in self.songs[self.songs.index(song) + 1:] + ([self.nxt] if self.nxt else []):
                    s.vol *= k              # not floored: to 0 and back keeps their own levels
            song.vol = v
        self._sink_volume()

    # Off Windows Qt scales the samples by the output's volume as they are written (not the
    # stream's volume: PulseAudio's flat volumes), so a change is heard only once what is queued
    # (0.25-1 s) has played. To or from silence -- a mute, the editor's own audio taking over --
    # the queue is thrown away and written again at the new level (12-12: Mild Lyrics went on
    # being heard under the editor's file on Linux). Other steps are left to lag.
    SILENT = 0.02
    _said_vol = None

    def _sink_volume(self) -> None:
        if self.sink is None:
            return
        v = 0.0 if self.o._muted else min(1.0, self.R)
        was, self._said_vol = self._said_vol, v
        if (os.name != "nt" and self.on and was is not None and self.songs
                and (was <= self.SILENT) != (v <= self.SILENT) and self._queued() > 0):
            song, secs, _on = self._where()
            if song is not None:
                self.heard = song
                self._restart(secs)         # reopens the output, which comes back here
                return
        self.sink.setVolume(v)

    def _drop_fade(self) -> None:
        """No crossfade: the song fading out let go of if it has left the list already (it does
        half way), or its ffmpeg would run on."""
        f, self.fading = self.fading, None
        if f is not None and f["a"] not in self.songs:
            f["a"].close()

    def _drop_all(self) -> None:
        for s in self.songs + ([self.nxt] if self.nxt else []):
            s.close()
        self.songs, self.nxt, self.heard = [], None, None

    # ---- the output
    def _close(self) -> None:
        self.hold = None
        if self.sink is not None:
            from PyQt6.QtMultimedia import QAudio
            # Qt 6.12 on Windows: stop() on a suspended sink leaves its stream thread running for
            # good, with ~0.5 MB and ~28 handles: one for each seek or song change made while
            # paused (411 in 5 hours, 2026-12-10). Emptied first (nothing is heard), it goes.
            # Emptied when playing too: Qt's PulseAudio/PipeWire output plays its queue out on
            # stop() (up to BUFFER_MOST), under the output opened next -- a seek on Linux was
            # heard as two copies of the song for a second (12-12).
            if self.sink.state() in (QAudio.State.SuspendedState, QAudio.State.ActiveState,
                                     QAudio.State.IdleState):
                self.sink.setVolume(0.0)
                self.sink.reset()
            self.sink.stop()
            self.sink = self.io = None

    def _open(self) -> bool:
        from PyQt6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices
        self._close()
        fmt = QAudioFormat()
        fmt.setSampleRate(self.rate)
        fmt.setChannelCount(2)
        # Named stereo: without it the stream is aux0,aux1, which the volume bar leaves to voice chat.
        fmt.setChannelConfig(QAudioFormat.ChannelConfig.ChannelConfigStereo)
        fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
        dev = self.o.dev
        if dev is None or (self.lost is not None and dev not in QMediaDevices.audioOutputs()):
            dev = QMediaDevices.defaultAudioOutput()    # none named, or the named one is gone
        self.sink = QAudioSink(dev, fmt)
        # Room for the most it may queue; how much is kept queued is `ahead`, grown in place.
        self.sink.setBufferSize(int(BUFFER_MOST * self.rate) * 8)
        self.io = self.sink.start()
        self.written, self.last, self.waiting = 0, None, None
        self._await_sound()
        OD.playing_to(dev)
        for s in self.songs:
            s.at = None
        self.chain, self.flushed = None, False
        self.fx_late = self.fx is not None and not self._fx_ready()
        if self.fx is not None and not self.fx_late:
            try:
                import enhancer
                self.chain = enhancer.Chain(self.rate, self.fx)
            except Exception as e:          # scipy missing or broken: plain sound, said once
                self.fx = None
                self.o._fx_bad.emit(f"{type(e).__name__}: {e}"[:200])
        if self.io is None or self.sink.error() != QAudio.Error.NoError:
            self._close()
            return False
        self._sink_volume()
        self.opened = self.rate
        if self.lost is not None:
            away, self.lost, self.lost_n = time.monotonic() - self.lost, None, 0
            self.o._no_out.emit(self.gen, "back", round(away, 2))
        return True

    def _no_output(self) -> None:
        """None would open, while playing: the song keeps its place and tick() tries again, sooner
        when another is picked ("device"). After LOST_FOR it is paused there: an output that turns
        up much later does not start it by itself."""
        now = time.monotonic()
        if self.lost is None:
            self.lost, self.lost_n = now, 0
            self.o._no_out.emit(self.gen, "lost", 0.0)
        self.lost_n += 1
        self.again = now + min(LOST_STEP[1], LOST_STEP[0] * 2 ** (self.lost_n - 1))
        if now - self.lost > LOST_FOR:
            away, self.lost, self.on = now - self.lost, None, False
            self.o._no_out.emit(self.gen, "gave up", round(away, 2))

    def _await_sound(self) -> None:
        """The output is started (opened, resumed, or given sound after running dry): not heard
        until it has taken some of what is queued."""
        self.taken0 = self.written - self._queued()
        self.moving, self.began = False, time.monotonic()
        self.took = (self.taken0, self.began)

    def _gone(self) -> bool:
        """The output's stream has ended by itself: nothing it says of its queue is true."""
        if self.sink is None:
            return False
        from PyQt6.QtMultimedia import QAudio
        return self.sink.state() == QAudio.State.StoppedState

    def _stuck(self) -> str:
        """While playing: why no sound can come any more, "" while it can."""
        now, more = time.monotonic(), 2 ** min(self.tries, STUCK_MOST)
        head = self.songs[0]
        if self._gone():
            return "the output stopped"
        queued = self._queued()
        taken = self.written - queued
        if taken != self.took[0] or queued == 0:
            self.took = (taken, now)
            if self.moving and self.tries and now - self.revived > STUCK_OVER:
                self.tries = 0
        elif now - self.took[1] > STALLED * more:
            return "the output took nothing"
        if (head.url.isLocalFile() and head.dec is not None and not head.dec.ready()
                and now - head.dec.born > UNDECODED * more):
            return "nothing was decoded"
        return ""

    def _revive(self, why: str) -> None:
        """Opened (and decoded) again from where it was last heard. At once the first time; an
        output that keeps dying is left alone a while longer before each try."""
        now = time.monotonic()
        if self.tries and now - self.revived < 0.25 * 2 ** min(self.tries, STUCK_MOST):
            return
        song, secs = self.place
        if song not in self.songs:
            song, secs = self.songs[0], self.songs[0].start_s
        self.tries, self.revived = self.tries + 1, now
        self.o._was_stuck.emit(why, round(secs, 3), self.tries)
        self.heard = song
        self._restart(secs)

    def _pace(self) -> None:
        """Look often while the first sound is waited for, so the clock starts with it."""
        soon = self.on and not self.moving and time.monotonic() - self.began < START_FOR
        ms = START_MS if soon else TICK_MS
        if self.t is not None and self.t.interval() != ms:
            self.t.setInterval(ms)

    def _queued(self) -> int:
        return (self.sink.bufferSize() - self.sink.bytesFree()) // 8 if self.sink is not None else 0

    def _rate_for_new(self) -> int | None:
        return self.rate if self.fixed else None

    # ---- where it is
    def _where(self):
        """(the song heard now, the second of it heard now, whether sound is coming out)."""
        if not self.songs:
            return None, 0.0, False
        if self.place[0] in self.songs and self._gone():
            return (*self.place, False)     # what its queue says is no longer true
        q = self._queued()
        taken = self.written - q
        h = taken - (self.chain.latency() if self.chain is not None else 0)
        heard = self.songs[0]
        for s in self.songs[1:]:
            if s.at is not None and (s.cross if s.cross is not None else s.at) <= h:
                heard = s
        if heard.at is None:
            return heard, heard.start_s, False
        return heard, heard.at_out(max(0, h - heard.at), self.rate), \
            q > 0 and self.on and taken > self.taken0

    def _mark(self, song, secs: float, on: bool) -> None:
        """Where the GUI thread's position() counts on from, not over a seek it made since. The
        output says where it is in steps of its period: a clock running on is only steered."""
        o = self.o
        self.place = (song, secs)
        if o._pos_gen != self.pos_gen:
            return
        now = _now()
        s0, p0, t0, on0 = o._at
        if on and on0 and s0 is song:
            guess = p0 + (now - t0) * song.tempo
            err = secs - guess
            if abs(err) < 0.05:
                secs = guess + err * 0.1
        o._at = (song, secs, now, on)

    def _mark_heard(self) -> None:
        song, secs, on = self._where()
        if song is None:
            self.fade_heard = None
            return
        if on and not self.moving:
            # The first of it, just taken: the output takes it in blocks, and the clock runs
            # through the middle of them (_mark steers to their mean), not along their tops.
            step = self.written - self._queued() - self.taken0
            secs = max(song.start_s, secs - 0.5 * step * song.tempo / float(self.rate))
        self.moving = on
        self._fade_seen(self.written - self._queued() - (self.chain.latency() if self.chain is not None else 0))
        crossed = song is not self.heard
        if crossed:
            # The next song is heard now: the ones before it are done with.
            i = self.songs.index(song)
            going = self.fading["a"] if self.fading is not None else None
            for s in self.songs[:i]:
                if s is not going:          # still fading out under it: _write_fade closes it
                    s.close()
            del self.songs[:i]
            self.heard = song
        self._mark(song, secs, on)          # before it is told: position() reads the new song's place
        if crossed:
            self.o._crossed.emit(self.gen, song)

    # ---- what the songs are
    def _restart(self, at_s: float, hold: bool = False) -> None:
        """The heard song from `at_s`, the output emptied of what was queued. A song already
        begun after it is named to follow again from 0:00, so a seek back keeps the join.
        `hold`: playing, what is queued plays on till the new place has sound (_held).
        Paused, the output is let go of, and opened when it plays, not opened to be suspended at
        once and resumed a moment later (every click on the editor's strip: see _stuck)."""
        if not self.songs:
            return
        if self.heard in self.songs:
            del self.songs[:self.songs.index(self.heard)]
        self._drop_fade()
        for s in self.songs[1:]:
            if self.nxt is None:
                self.nxt = s
                s.start(s.skip, self._rate_for_new(), self.tempo, self.space)
            else:
                s.close()
        del self.songs[1:]
        song = self.heard = self.songs[0]
        song.start(at_s, self._rate_for_new(), self.tempo, self.space)
        self.ended, self.told, self.waiting = False, None, None
        if self.sink is not None:
            if hold and self.on and self.fading is None and self._queued() > 0:
                if self.hold is None:
                    self.hold = time.monotonic()
                for s in self.songs:
                    s.at = None             # nothing of it written yet: position() holds at at_s
            elif not self.on:
                self._close()
            elif not self._open():
                self._no_output()
        self._mark(song, song.start_s, False)

    def _held(self) -> bool:
        """Still holding: the old sound plays on. Once the new place has sound (or it has failed,
        or the queue has run out, or HOLD_MOST went by), the output is emptied and opened again."""
        if self.hold is None:
            return False
        head = self.songs[0] if self.songs else None
        dec = head.dec if head is not None else None
        if (dec is not None and not dec.ready() and not head.failed() and self.on
                and self._queued() > 0 and time.monotonic() - self.hold < HOLD_MOST):
            return True
        self.hold = None
        if not self._open():
            self._no_output()
            return True
        return False

    def _command(self, what: str, arg) -> bool:
        o = self.o
        if what == "quit":
            self.quit()
            return False
        if what == "load":                  # (gen, pos_gen, _Song or None)
            self.gen, self.pos_gen, song = arg
            self._close()
            self._drop_fade()
            self._drop_all()
            self.on, self.ended, self.told, self.fixed, self.waiting = False, False, None, False, None
            self.lost = None
            if song is not None:
                song.start(0.0, None, self.tempo, self.space)
                self.songs, self.heard = [song], song
                song.vol = min(1.0, max(VOL_FLOOR, song.vol))
                self.R = song.vol           # its samples at 1, its volume the output's
                self._mark(song, 0.0, False)
        elif what == "seek":                # (gen, pos_gen, seconds)
            gen, self.pos_gen, at_s = arg
            if gen == self.gen and self.songs:
                self._restart(at_s, hold=True)
        elif what == "tempo":               # (gen, pos_gen, tempo, seconds): from there at it
            gen, pos_gen, self.tempo, at_s = arg
            if gen == self.gen and self.songs:
                self.pos_gen = pos_gen
                if self.songs[0].dec is not None:
                    self._restart(at_s, hold=True)
                else:                       # stopped: play() decodes from here
                    self.songs[0].start_s = at_s
        elif what == "space":               # (gen, pos_gen, mode, seconds): from there through it
            gen, pos_gen, self.space, at_s = arg
            if gen == self.gen and self.songs:
                self.pos_gen = pos_gen
                if self.nxt is not None:    # decoded ahead the old way: again, the new
                    self.nxt.start(self.nxt.skip, self._rate_for_new(), self.tempo, self.space)
                if self.songs[0].dec is not None:
                    self._restart(at_s, hold=True)
                else:
                    self.songs[0].start_s = at_s
        elif what == "fxs":                 # enhancer.State: the chain's settings, no restart
            if self.fx is not None:
                self.fx = arg
                if self.chain is not None:
                    self.chain.set_state(arg)
        elif what == "fx":                  # (gen, pos_gen, enhancer.State or None, seconds)
            gen, pos_gen, self.fx, at_s = arg
            self.fx_next = None
            if gen == self.gen and self.songs:
                self.pos_gen = pos_gen
                if self.songs[0].dec is not None:
                    # Reopens the output, with or without the chain; before scipy is in, plain
                    # until it is (tick): closed until then, a song was silent 2.3 s at start.
                    self._restart(at_s, hold=True)
                else:
                    self.songs[0].start_s = at_s
        elif what == "next":                # (gen, url or None, vol, fade s, cut s, skip s)
            gen, url, vol, fade, cut, skip = arg
            if gen != self.gen:
                return True
            if self.nxt is not None and (url is None or self.nxt.url != url):
                self.nxt.close()
                self.nxt = None
            if url is None or (len(self.songs) > 1 and self.songs[-1].url == url):
                return True                 # none, or already being written
            if self.nxt is None:
                self.nxt = _Song(url, max(VOL_FLOOR, vol))
                self.nxt.skip = skip
                self.nxt.start(skip, self._rate_for_new(), self.tempo, self.space)
            else:
                self.nxt.vol = max(VOL_FLOOR, vol)
                if abs(self.nxt.skip - skip) > 1e-3:
                    self.nxt.skip = skip
                    self.nxt.start(skip, self._rate_for_new(), self.tempo, self.space)
            self.nxt.fade, self.nxt.cut = max(0.0, fade), max(0.0, cut)
        elif what == "play":
            if not self.songs:
                return True
            head = self.songs[0]
            if self.ended or head.dec is None:      # played out, or stopped: from where it is
                self._restart(0.0 if self.ended else head.start_s)
            self.on, self.lost, self.again = True, None, 0.0
            if self.sink is not None:
                self._await_sound()
                self.sink.resume()
            elif self.fixed and self.songs[0].dec is not None:
                # Now, not once there is sound: an output takes 10-130 ms to start, the decoder
                # its own time, and so both run at once. Not opened, the tick tries (_open_first).
                if not self._open():
                    self._no_output()
        elif what == "pause":
            if self.hold is not None:
                self._close()               # at the new place already: opened there when it plays
            if self.sink is not None:
                self.sink.suspend()
            self.on, self.lost = False, None
            self._mark_heard()
        elif what == "stop":                # pos_gen: from 0:00, nothing decoded till it plays
            self.pos_gen = arg
            self.on, self.lost = False, None
            self._drop_fade()
            self._close()
            if self.songs:
                if self.heard in self.songs:
                    del self.songs[:self.songs.index(self.heard)]
                for s in self.songs:
                    s.close()
                del self.songs[1:]
                self.songs[0].start_s, self.songs[0].at = 0.0, None
                self.ended, self.waiting = False, None
                self._mark(self.songs[0], 0.0, False)
        elif what == "device":
            self.again = 0.0                # none would open: this one is tried at once
            if self.songs and self.sink is not None:
                song, secs, _on = self._where()
                self.heard = song
                self._close()
                self._restart(secs)
                if self.on and not self._open():
                    self._no_output()
        return True

    def _open_first(self) -> bool:
        """The output opened for the song at the head, at its own rate once that is known.
        False while it is not; an output that will not take the rate is opened at 48 kHz, the
        song decoded to it again. A rate that opened before is not what is wrong, at first: the
        output is gone (_no_output)."""
        head = self.songs[0]
        if head.dec is None or not head.dec.ready():
            return False
        if self.lost is not None and time.monotonic() < self.again:
            return False
        if not self.fixed:
            self.rate = head.dec.rate or RATE
            self.fixed = True
            if self.nxt is not None and (self.nxt.dec is None or self.nxt.dec.asked != self.rate):
                self.nxt.start(self.nxt.skip, self.rate, self.tempo, self.space)
        if self._open():
            return True
        if self.rate != RATE and (self.opened != self.rate or self.lost_n > 2):
            self.rate = RATE
            head.start(head.start_s, RATE, self.tempo, self.space)
            if self.nxt is not None:
                self.nxt.start(self.nxt.skip, RATE, self.tempo, self.space)
            return False                    # opened next tick, when decoded at 48 kHz
        self._no_output()
        return False

    def tick(self) -> None:
        o = self.o
        while self.cmds:
            what, arg = self.cmds.pop(0)
            if not self._command(what, arg):
                return
        if self.nxt is not None and self.nxt.failed():
            o._next_bad.emit(self.gen, self.nxt.failed())
            self.nxt.close()
            self.nxt = None
        head = self.songs[0] if self.songs else None
        if head is not None and self.told is not head and head.dec is not None:
            if head.failed():
                self.told = head
                self.on = False
                o._bad.emit(self.gen, head.failed())
            elif head.dec.ready():
                self.told = head
                o._ready.emit(self.gen, head)
        self._pace()
        if not self.on or head is None:
            self.last = None
            if not self.cmds and (head is None or head.dec is None or self.told is head):
                self.t.stop()               # asleep until send()
            return
        if self.hold is not None and self.moving:
            self.moving, self.began = False, time.monotonic()     # the new place is looked for often
        why = self._stuck()
        if why:
            self._revive(why)
            return
        if self.sink is None and not self._open_first():
            return
        if self._held():
            return
        if self.fx_late and self._fx_ready() and self.songs:
            song, secs, _on = self._where()  # scipy is in: the enhancer from where it is heard
            if song is not None:
                self.heard = song
                self._restart(secs, hold=True)
                if self._held():
                    return
        self._write()

    def _fx_ready(self) -> bool:
        """The chain can be made without importing scipy here (1.26 s on this thread)."""
        if self.fx is None:
            return True
        import enhancer
        return enhancer.ready()

    def _fx_chunk(self) -> int:
        """Frames given to the enhancer at once, at most: more as the queue is grown for being late."""
        return max(FX_CHUNK, int(self.ahead * self.rate) // 2)

    def _write(self) -> None:
        o = self.o
        now = time.monotonic()
        queued = self._queued()
        if self.last is not None and self.last[2]:
            late, was_q = now - self.last[0], self.last[1]
            if late > was_q + 0.01 and late > 2.5 * TICK_MS / 1000.0:
                # Not run for longer than the queue lasted: the sound stopped. More is kept queued.
                # (Not when it ran on time and the queue was short: a song only starting to decode.)
                was, self.ahead = self.ahead, min(BUFFER_MOST, self.ahead * 2)
                o._gap.emit(round(late, 3), round(late - was_q, 3), was, self.ahead)
        if queued == 0 and self.moving:
            self._await_sound()             # ran dry: what is written now is not heard yet
        free = min(self.sink.bytesFree() // 8, int(self.ahead * self.rate) - queued)
        wrote = False
        chunk, dry = CHUNK, None            # dry: how long the first sound written came too late (s)
        if self.chain is not None:
            chunk = self._fx_chunk()
            if free < FX_LEAST and queued > int(self.ahead * self.rate) // 2:
                free, wrote = 0, True       # enough is queued: more at once later (not a short queue)
        fx, self.fx_next = self.fx_next, None
        if fx is not None and self.fx is not None:
            self.fx = fx
            if self.chain is not None:
                self.chain.set_state(fx)
        while free >= 256:
            if self.fading is not None:
                k = self._write_fade(free)
                if not k:
                    break
                wrote = True
                free -= k
                continue
            song = self.songs[-1]
            dec = song.dec
            if song.at is None:
                song.at = self.written
                if len(self.songs) > 1:     # a new song in the stream: its own level at once
                    self.g = song.vol / self.R
            most = min(free, chunk)
            nxt = self.nxt
            if nxt is not None and nxt.fade > 0 and dec is not None:
                left = self._frames_left(song, nxt.cut)
                if left is not None and nxt.dec is not None and nxt.dec.ready() and nxt.dec.got \
                        and nxt.dec.rate == self.rate:
                    n = int(nxt.fade * self.rate)      # seconds of sound: the speed is in `left`
                    if left <= n:
                        self._begin_fade(song, nxt, max(int(0.5 * self.rate), left))
                        continue
                    most = min(most, left - n)      # up to the fade's first frame exactly
            if dec is not None and dec.eof and not song.trimmed and self.nxt is not None \
                    and self.nxt.fade <= 0:
                song.trimmed = True
                cut = dec.trim_end(int(TRIM_MOST * self.rate))
                if cut:
                    self.trims.append(("end", cut))
            data = dec.take(most) if dec is not None else b""
            if not data:
                if dec is not None and dec.done():
                    self._at_end(song)
                    if self.songs[-1] is not song:
                        continue            # the next song's first sample, straight after
                break
            wrote = True
            x = np.frombuffer(data, np.float32).reshape(-1, 2)
            k = len(x)
            want = song.vol / self.R
            slew = k / (RAMP * self.rate)
            g1 = self.g + max(-slew, min(slew, want - self.g))
            if g1 == self.g:
                out = x if g1 == 1.0 else x * np.float32(g1)
            else:
                r = min(k, int(RAMP * self.rate))       # over RAMP, however long the piece is
                out = x * np.float32(g1)
                out[:r] = x[:r] * np.linspace(self.g, g1, r, dtype=np.float32)[:, None]
            self.g = g1
            if self.chain is not None:
                out = self.chain.process(out)
            if dry is None and self.chain is not None:
                dry = time.monotonic() - now - queued / float(self.rate) if queued else 0.0
            self.io.write(out.tobytes())
            if o._tap_on:                   # before the volume, as Qt's tap has it: the visualiser reads loudness
                m = x.mean(axis=1).astype(np.float32)
                for i in range(0, k, CHUNK):
                    pos = song.at_out(self.written + i - song.at, self.rate)
                    o._tapped.emit(self.gen, m[i:i + CHUNK].tobytes(), pos)
            self.written += k
            free -= k
        if self.ended and self.chain is not None and not self.flushed \
                and self.sink.bytesFree() // 8 >= self.chain.latency():
            # The song's last LATENCY frames are still in the chain: out after it, with silence.
            self.flushed = True
            n = self.chain.latency()
            self.io.write(self.chain.process(np.zeros((n, 2), np.float32)).tobytes())
            self.written += n
        if dry is not None and dry > 0.01:
            # The enhancer took longer than the queue lasted: as above, and not seen there, which
            # times only the wait between two writes (2026-12-16: half the sound gone, nothing logged).
            was, self.ahead = self.ahead, min(BUFFER_MOST, self.ahead * 2)
            o._gap.emit(round(time.monotonic() - now, 3), round(dry, 3), was, self.ahead)
        self._mark_heard()
        q = self._queued()
        self.last = (time.monotonic(), q / float(self.rate), wrote)
        if self.waiting is not None and q == 0 and time.monotonic() - self.waiting > NEXT_WAIT:
            if self.nxt is not None:
                o._next_bad.emit(self.gen, "the next song was not decoded in time")
                self.nxt.close()
            self.nxt, self.ended, self.waiting = None, True, None
        if self.ended and q == 0 and (self.chain is None or self.flushed):
            self.on = False
            self._close()
            self._mark_heard()
            o._done.emit(self.gen)

    # ---- crossfade on one output
    def _frames_left(self, song, cut: float) -> int | None:
        """Frames of `song`'s sound still to write, its last `cut` seconds left out; None while
        its length is not known (it then joins the next one with no fade)."""
        dur = song.duration()
        if not dur or song.at is None:
            return None
        pos = song.at_out(self.written - song.at, self.rate)
        return max(0, int((dur - cut - pos) / song.tempo * self.rate))

    def _begin_fade(self, a, b, n: int) -> None:
        """`b` starts under `a`, which is gone `n` frames from now; heard half way."""
        b.at, b.cross = self.written, self.written + n // 2
        self.songs.append(b)
        self.nxt, self.waiting = None, None
        self.fading = {"a": a, "b": b, "n": n, "i": 0}
        self.o._fade_began.emit(self.gen, n / float(self.rate))

    def _write_fade(self, free: int) -> int:
        """A part of the crossfade written, equal power: frames written, 0 when neither song has
        sound decoded yet. Each song keeps its own level (vol over R) under the curve."""
        f = self.fading
        a, b = f["a"], f["b"]
        if b.dec is None or (b.dec.done() and b.dec.avail() == 0):
            self._drop_fade()               # nothing to fade into: the stream ends as it would
            return 0
        k = min(free, CHUNK if self.chain is None else self._fx_chunk(), f["n"] - f["i"], b.dec.avail())
        a_on = a.dec is not None and not a.dec.done()
        if a_on and not a.dec.eof:
            k = min(k, a.dec.avail())       # a still decoding: in step with it
        if k <= 0:
            return 0
        xb = np.frombuffer(b.dec.take(k), np.float32).reshape(-1, 2)
        k = len(xb)
        xa = np.zeros((k, 2), np.float32)
        if a_on:
            got = np.frombuffer(a.dec.take(k), np.float32).reshape(-1, 2)
            xa[:len(got)] = got
        t = (f["i"] + np.arange(k, dtype=np.float32) + 0.5) / f["n"]
        ca, cb = np.cos(t * np.pi / 2), np.sin(t * np.pi / 2)
        mix = xa * ca[:, None] + xb * cb[:, None]
        out = (xa * (ca * (a.vol / self.R))[:, None] + xb * (cb * (b.vol / self.R))[:, None]).astype(np.float32)
        if self.chain is not None:
            out = self.chain.process(out)
        self.io.write(out.tobytes())
        if self.o._tap_on:
            m = mix.mean(axis=1).astype(np.float32)
            for i in range(0, k, CHUNK):
                pos = b.at_out(self.written + i - b.at, self.rate)
                self.o._tapped.emit(self.gen, m[i:i + CHUNK].tobytes(), pos)
        self.written += k
        f["i"] += k
        if f["i"] >= f["n"]:
            a.close()                       # what is left of it is the cut-off end
            self.fading = None
            self.g = b.vol / self.R
        return k

    def _fade_seen(self, h: int) -> None:
        """Writer thread: the crossfade heard at stream frame `h`, kept for fading() to read."""
        f = self.fading
        b = f["b"] if f is not None else (self.songs[-1] if self.songs and self.songs[-1].cross is not None else None)
        if b is None or b.at is None or b.cross is None:
            self.fade_heard = None
            return
        n = 2 * (b.cross - b.at)
        done = (h - b.at) / float(max(1, n))
        self.fade_heard = (n / float(self.rate), max(0.0, min(1.0, done))) if done < 1.0 else None

    def _at_end(self, song) -> None:
        """`song` is written to its last sample: the next one follows when it is decoded, or the
        stream ends. A stream that stopped well short of its length ends here, the next song
        not joined on: LocalPlayer fetches it again from where it was heard."""
        nxt = self.nxt
        dur = song.duration()
        reached = song.at_out(self.written - (song.at or 0), self.rate)
        if not song.url.isLocalFile() and dur and reached < dur - EARLY:
            self.ended = True
            return
        if nxt is None:
            self.ended = True
            return
        if nxt.dec is not None and nxt.dec.ready() and nxt.dec.got:
            if nxt.dec.rate != self.rate:   # named before the output's rate was set
                nxt.start(nxt.skip, self.rate, self.tempo, self.space)
                return
            if song.trimmed:                # a join with the padding looked for: the next one's too
                cut = nxt.dec.trim_start(int(TRIM_MOST * self.rate))
                if cut:
                    nxt.start_s += cut * nxt.tempo / float(self.rate)      # its clock where its sound is
                    self.trims.append(("start", cut))
            self.songs.append(nxt)
            self.nxt, self.waiting = None, None
            return
        if nxt.dec is not None and nxt.dec.eof:     # nothing in it
            nxt.close()
            self.nxt, self.ended = None, True
            return
        if self.waiting is None:
            self.waiting = time.monotonic()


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
    the song named would not play. Mild Lyrics plays it at 1x; the editor also slows it down
    (set_tempo), through ffmpeg's stretcher."""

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
        self._at = (None, 0.0, _now(), False)     # (song, its second, when, running on)
        self._status = QMediaPlayer.MediaStatus.NoMedia
        self._state = QMediaPlayer.PlaybackState.StoppedState
        self._go = False
        self._tempo = 1.0
        self._space = "off"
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
        self._fade_began.connect(lambda gen, n: gen == self._gen and self.fade_began.emit(n))
        self._beat = QTimer(self, interval=100, timeout=self._tick)

    # ---- from the writer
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

    # ---- what LocalPlayer calls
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
        decoded again through ffmpeg's stretcher from there, held until that is heard, as a seek
        is. Mild Lyrics' LocalPlayer moves off this player instead of slowing it."""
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

    def set_fx(self, state) -> None:
        """The Stereo Enhancer's settings (enhancer.State; None or not `on`: off). On or off, the
        song is written again from where it is, as a seek is (the chain's delay comes or goes);
        a change while on is taken up at the next write, ~20 ms, and heard once what is queued
        has played (0.25-1 s)."""
        import copy
        on = state is not None and bool(state.on)
        if on:
            import enhancer
            enhancer.prewarm()
        st = copy.deepcopy(state) if on else None
        if on == self._fx_on:
            if on:
                self.feed.fx_next = st
            return
        if not on or self._fx_kept:
            # Off: the chain stays, flat, so nothing is written again (that took up to a second on a
            # stream); on again: the kept chain takes the settings at once. In order with "fx".
            import enhancer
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
        self.feed.send("seek", (self._gen, self._pos_gen, at))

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
