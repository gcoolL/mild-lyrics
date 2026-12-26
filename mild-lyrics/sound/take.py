"""Your take: your singing over Sing's band, kept as two files, the mix and your voice alone.
Only the microphone is recorded; the band is made again from the song. Notes: docs/notes/mild-lyrics/sound/take.md."""

from __future__ import annotations

import atexit
import os
import pathlib
import re
import subprocess
import threading
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

SR = 44100
JUMP = 0.25             # s the song may be from where it should be before it counts as a jump
SPAN = 5.0              # s of the clock's readings taken as one, against their jitter
DRIFT = 5e-4            # the most a microphone's clock may differ from the speakers'
STEP = 0.1              # s between readings of the vocal level and the key
LAG = (-0.05, 0.40)     # s the voice may be late by, as the notes tell it
KEPT = 15 * 60          # s the last take can be mixed again: it holds its song, about 100 MB
LONGEST = 20 * 60       # s of singing one take holds
PEAK = 0.97
_QUIT = threading.Event()       # closing: what is still being saved waits for nothing more


class Mic(QObject):
    """The default microphone at its own rate, mono: `heard(samples, when they ended)`."""

    def __init__(self, heard, parent=None) -> None:
        super().__init__(parent)

        self.heard, self.rate, self.src, self.io, self.fmt = heard, SR, None, None, None

    def open(self) -> str:
        try:
            from PyQt6.QtMultimedia import QAudioSource, QMediaDevices
        except ImportError:
            return "recording needs PyQt6's QtMultimedia"

        from online import voice as VC

        dev = QMediaDevices.defaultAudioInput()

        if dev.isNull():
            return "no microphone was found"

        self.fmt = VC.Devices._format(dev)
        self.rate = self.fmt.sampleRate()
        self.src = QAudioSource(dev, self.fmt, self)
        self.io = self.src.start()

        if self.io is None:
            self.close()
            return "the microphone could not be opened (in use, or blocked in privacy settings)"

        self.io.readyRead.connect(self._pull)
        return ""

    def _pull(self) -> None:
        from online import voice as VC

        if self.io is not None:
            at = time.monotonic()

            self.heard(VC.Devices._samples(bytes(self.io.readAll()), self.fmt), at)

    def close(self) -> None:
        src, self.src, self.io = self.src, None, None

        if src is not None:
            src.stop()
            src.deleteLater()


class Take:
    """What was sung, in runs of unbroken playing, each with readings of where the song was."""

    def __init__(self, pcm, voice, track: dict, rate: int) -> None:
        self.pcm, self.voice, self.track, self.rate = pcm, voice, dict(track), rate
        self.runs: list[dict] = []      # {"x": [int16...], "n": samples, "at": [(samples, song s)]}
        self.how: dict[int, tuple] = {}     # song time in STEPs -> (vocal left in, key) as it was heard
        self.n = 0                      # samples in all
        self.open = False               # the last run goes on

    def add(self, x, song: float, keep: float, key: int) -> None:
        """Samples that ended when the song was at `song`."""
        import numpy as np

        n, r = len(x), self.runs[-1] if self.open else None

        if r is not None and r["at"]:
            at, was = r["at"][-1]

            if abs(song - was - (r["n"] + n - at) / self.rate) > JUMP:
                r = None

        if r is None:
            r = {"x": [], "n": 0, "at": []}

            self.runs.append(r)

            self.open = True

        r["x"].append((np.clip(x, -1, 1) * 32767).astype(np.int16))
        r["n"] += n
        self.n += n
        r["at"].append((r["n"], song))

        a, b = int(max(0, song - n / self.rate) / STEP), int(max(0, song) / STEP)

        for i in range(a, b + 1):
            self.how[i] = (keep, key)

    def pause(self) -> None:
        self.open = False

    def secs(self) -> float:
        return self.n / self.rate

    def full(self) -> bool:
        return self.secs() > LONGEST

    # ------------------------------------------------------------ made into sound
    def placed(self, to_sr=None):
        """(frame the take starts at, the voice from there as float32 at SR). A part sung again
        stands over what was there before."""
        import numpy as np

        to_sr = to_sr or resample
        parts = []

        for r in self.runs:
            if r["n"] < self.rate // 4:
                continue

            start, slope = line(r["at"], self.rate)
            x = to_sr(np.concatenate(r["x"]), self.rate)

            if abs(slope - 1.0) * len(x) / SR > 0.003:      # the two clocks drift: drawn out onto the song's
                m = int(len(x) * slope)
                x = np.interp(np.arange(m) / slope, np.arange(len(x)), x).astype(np.float32)

            parts.append((int(round(start * SR)), x))

        if not parts:
            return 0, np.zeros(0, np.float32)

        lo = max(0, min(a for a, _x in parts))
        hi = min(len(self.pcm), max(a + len(x) for a, x in parts))
        out = np.zeros(max(0, hi - lo), np.float32)

        for a, x in parts:
            x = x[max(0, lo - a):max(0, hi - a)]
            a = max(a, lo) - lo
            m = min(len(x), SR // 100)

            if m:
                ramp = np.linspace(0, 1, m, dtype=np.float32)
                x = x.copy()
                x[:m] = x[:m] * ramp + out[a:a + m] * (1 - ramp)    # no click where it was sung over

                x[-m:] *= ramp[::-1]

            out[a:a + len(x)] = x

        return lo, out

    def levels(self, a: int, n: int):
        """The vocal left in and the key for frames a..a+n: [(from, to, key)], and the level per frame."""
        import numpy as np

        ks = np.arange(a // int(STEP * SR), (a + n) // int(STEP * SR) + 1)
        last = next(iter([self.how[k] for k in sorted(self.how)]), (0.0, 0))
        got = []

        for k in ks:
            last = self.how.get(int(k), last)

            got.append(last)

        keep = np.interp(np.arange(a, a + n), ks * STEP * SR, [g[0] for g in got]).astype(np.float32)
        spans = []

        for k, (_v, key) in zip(ks, got):
            f = max(0, int(k * STEP * SR) - a)

            if not spans or spans[-1][2] != key:
                if spans:
                    spans[-1][1] = f

                spans.append([f, n, key])

        return [tuple(s) for s in spans if s[1] > s[0]], keep

    def band(self, a: int, n: int):
        """The song's frames a..a+n as they were heard: its vocal as low, its key as moved."""
        import numpy as np

        spans, keep = self.levels(a, n)
        out = np.zeros((n, 2), np.float32)

        for f, t, key in spans:
            mix, voc = keyed(self.pcm, self.voice, a + f, a + t, key)
            out[f:t] = mix + voc * keep[f:t, None]

        return out

    def vocal(self, a: int, n: int):
        """The song's own vocal there, mono float32, or None while none of it is split."""
        import numpy as np

        v = self.voice

        if v is None or v.data is None or v.failed:
            return None

        return np.asarray(v.data[a:a + n]).astype(np.float32).mean(axis=1) / 32768.0


def line(at: list, rate: int) -> tuple[float, float]:
    """(song time of the run's first sample, song seconds per second of microphone)."""
    import numpy as np

    n = np.array([a for a, _s in at], np.float64) / rate
    d = np.array([s for _a, s in at], np.float64) - n
    # The first readings of a run come while the sound is still starting; the rest say it better.
    use = n > 0.5 if n[-1] > 2.0 else n >= 0
    n, d = n[use], d[use]

    if n[-1] < 4 * SPAN:
        return float(np.median(d)), 1.0

    bins = (n // SPAN).astype(int)
    xs = [(np.median(n[bins == b]), np.median(d[bins == b])) for b in np.unique(bins)]
    x, y = np.array(xs).T
    k = float(np.clip(np.polyfit(x, y, 1)[0], -DRIFT, DRIFT))

    return float(np.median(y - k * x)), 1.0 + k


def resample(x, rate: int):
    """int16 at `rate` as float32 at SR."""
    import numpy as np

    if rate == SR:
        return x.astype(np.float32) / 32768.0

    out = _ffmpeg(["-f", "s16le", "-ar", str(rate), "-ac", "1", "-i", "pipe:0", "-ar", str(SR), "-f", "f32le", "pipe:1"],
                  x.tobytes())

    return np.frombuffer(out, np.float32)


def _ffmpeg(args: list, data: bytes) -> bytes:
    import gapless_player as GP

    r = subprocess.run([GP._exe(), "-nostdin", "-v", "error", "-y", *args], input=data, capture_output=True,
                       creationflags=GP._NO_WINDOW)

    if r.returncode:
        raise RuntimeError((r.stderr.decode("utf-8", "replace").strip().splitlines() or ["ffmpeg failed"])[-1][:160])

    return r.stdout


def keyed(pcm, voice, a: int, b: int, key: int):
    """(band, vocal) float32 of frames a..b, `key` semitones away."""
    import numpy as np
    from sound import bibby as BB

    pad = SR // 4 if key else 0         # the filter's run-in and what it holds at the end
    lo, hi = max(0, a - pad), min(len(pcm), b + pad)
    mix, voc = pcm[lo:hi].astype(np.float32), np.zeros((hi - lo, 2), np.float32)

    if voice is not None and voice.data is not None and voice.ready is not None:
        from sound import sing as SG

        v = voice.data[lo:hi]
        voc[:len(v)] = v

        for i in range(lo // SG.STEP, (hi - 1) // SG.STEP + 1):
            if not voice.ready[min(i, len(voice.ready) - 1)]:       # not split yet: left in the band
                voc[max(0, i * SG.STEP - lo):(i + 1) * SG.STEP - lo] = 0.0

    mix -= voc
    if key and BB.on():
        x = BB.whole(np.concatenate([mix, voc], axis=1) / np.float32(32768), SR, 1.0, key) * np.float32(32768)
        mix, voc = x[:, :2], x[:, 2:]
    elif key:
        import gapless_player as GP

        af, early = GP.pitched(key)
        x = np.clip(np.concatenate([mix, voc], axis=1), -32768, 32767).astype(np.int16)
        got = _ffmpeg(["-f", "s16le", "-ar", str(SR), "-ac", "4", "-i", "pipe:0", "-af", af, "-f", "s16le",
                       "-ar", str(SR), "-ac", "4", "pipe:1"], x.tobytes())
        y = np.frombuffer(got, np.int16).reshape(-1, 4)
        x, s = np.zeros((hi - lo, 4), np.float32), int(round(early * SR))
        y = y[max(0, -s):]
        s = max(0, s)
        m = min(len(y), len(x) - s)
        x[s:s + m] = y[:m]
        mix, voc = x[:, :2], x[:, 2:]

    return mix[a - lo:b - lo], voc[a - lo:b - lo]


def pitch(x):
    """pitch_score's notes of mono samples at SR, made a piece at a time."""
    from sound import pitch_score as PS

    return PS.yin_long(PS.span16k(x, SR, 0, int(len(x) / SR * PS.SR)), quiet=0.005)


def late(mine, vocal, key: int) -> float | None:
    """Seconds `mine` is behind `vocal` (both mono at SR), by where the most sung notes agree;
    None when they do not say it clearly."""
    import numpy as np
    from sound import pitch_score as PS

    n = min(len(mine), len(vocal))

    if n < 5 * SR:
        return None

    a, b = pitch(mine[:n]), pitch(vocal[:n]) + key
    hop = PS.HOP / PS.SR
    tries = range(int(round(LAG[0] / hop)), int(round(LAG[1] / hop)) + 1)
    pad = max(abs(t) for t in tries)
    n = min(len(a), len(b))
    score, both = [], []

    for t in tries:
        x, y = a[pad + t:n - pad + t], b[pad:n - pad]
        ok = ~np.isnan(x) & ~np.isnan(y)
        d = np.abs(PS.fold(x[ok] - y[ok]))

        score.append(float(np.clip(1.0 - d, 0, None).sum()))
        both.append(int(ok.sum()))

    k = int(np.argmax(score))

    # Clear: a good part of what was sung is on the notes there, and other places are worse.
    if both[k] * hop < 3.0 or score[k] < 0.3 * both[k] or score[k] < 1.08 * float(np.median(score)):
        return None

    if k in (0, len(score) - 1):
        return None

    return tries[k] * hop


def loud(x) -> float:
    """The RMS of the parts of `x` (mono) that are sung."""
    import numpy as np

    n = len(x) // 2048

    if not n:
        return 0.0

    r = np.sqrt((x[:n * 2048].reshape(n, 2048) ** 2).mean(axis=1))
    top = float(np.percentile(r, 95))

    return float(np.sqrt((r[r > top * 0.25] ** 2).mean())) if top > 1e-4 else 0.0


def names(folder: pathlib.Path, artist: str, title: str) -> tuple[pathlib.Path, pathlib.Path, int]:
    """The two files of the next take of a song; none that is there is written over."""
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"{artist} - {title}".strip(" -"))[:120].rstrip(". ") or "Take"
    k = 1

    while (folder / f"{base} (take {k}).flac").exists() or (folder / f"{base} (take {k}, voice).flac").exists():
        k += 1

    return folder / f"{base} (take {k}).flac", folder / f"{base} (take {k}, voice).flac", k


def write(path: pathlib.Path, x, track: dict, title: str) -> None:
    """Float samples into a FLAC with the song's names, whole or not at all."""
    import numpy as np

    part = path.with_name(path.name + ".part")

    try:
        _ffmpeg(["-f", "s16le", "-ar", str(SR), "-ac", str(x.shape[1] if x.ndim > 1 else 1), "-i", "pipe:0",
                 "-metadata", f"title={title}", "-metadata", f"artist={track.get('artist') or ''}",
                 "-metadata", f"album={track.get('album') or ''}", "-f", "flac", str(part)],
                (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def save(take: Take, folder: pathlib.Path, level: float = 100.0, nudge: float = 0.0, wait: float = 60.0) -> tuple:
    """The mix and the voice alone: (mix path, voice path, what the voice was moved by in s).
    `level`: percent of the song's own vocal's loudness. `nudge`: s the voice is made later by."""
    import numpy as np

    v, end = take.voice, time.monotonic() + wait

    while v is not None and not v.done and not v.failed and not _QUIT.is_set() and time.monotonic() < end:
        time.sleep(0.2)

    a, mine = take.placed()

    if len(mine) < SR or not loud(mine):
        raise ValueError("nothing was heard from the microphone")

    n = len(mine)
    ref = take.vocal(a, n)
    keys = take.levels(a, n)[0]
    lag = late(mine, ref, max(keys, key=lambda s: s[1] - s[0])[2]) if ref is not None else None
    move = int(round((nudge - (lag or 0.0)) * SR))

    if move < 0:
        mine = np.concatenate([mine[-move:], np.zeros(-move, np.float32)])
    elif move:
        mine = np.concatenate([np.zeros(move, np.float32), mine])[:n]

    band = take.band(a, n)              # 85 MB for four minutes: worked on in place

    band /= 32768.0

    want = loud(ref) if ref is not None else 0.0

    if want < 0.01:                     # hardly any vocal there: as loud as a voice usually is in a mix
        want = 0.7 * loud(band.mean(axis=1)) or 0.1

    voice = mine * (want / loud(mine))
    mix = band

    mix += voice[:, None] * (level / 100.0)

    top = float(np.abs(mix).max())

    if top > PEAK:
        mix *= PEAK / top

    folder.mkdir(parents=True, exist_ok=True)

    t = take.track
    to_mix, to_voice, k = names(folder, t.get("artist") or "", t.get("title") or "")
    name = t.get("title") or "Take"

    write(to_mix, mix, t, f"{name} (take {k})")
    write(to_voice, mine * (PEAK * 0.8 / max(1e-6, float(np.abs(mine).max()))), t, f"{name} (take {k}, voice)")
    return to_mix, to_voice, move / SR


class Recorder(QObject):
    """Recording switched on in the window, and the last take, kept to be mixed again."""

    saved = pyqtSignal(object, str)     # (mix, voice, moved) or None, why not
    changed = pyqtSignal()

    def __init__(self, view, folder, mic=Mic) -> None:
        super().__init__(view)

        self.v, self.folder, self._mic = view, folder, mic
        self.mic = self.take = self.last = None
        self.player = None
        self.busy: threading.Thread | None = None
        self._watch = QTimer(self, interval=250, timeout=self._look)
        self._drop = QTimer(self, singleShot=True, interval=KEPT * 1000, timeout=self._let_go)

    @property
    def on(self) -> bool:
        return self.take is not None

    def refused(self) -> str:
        """Why nothing can be recorded now, or ""."""
        lp = getattr(self.v, "local_player", None)

        if lp is None or not getattr(self.v.clock.io, "mine", lambda: False)():
            return "a take is recorded over songs Mild Lyrics plays itself"

        if not lp.sing_on:
            return "turn Sing on first (K): your take is sung over its band"

        if getattr(lp.player, "pcm", None) is None or not hasattr(lp.player, "voice"):
            return "Sing is still fetching this song: try again in a moment"

        if self.busy is not None and self.busy.is_alive():
            return "the last take is still being saved"

        return ""

    def start(self) -> str:
        why = self.refused()

        if why:
            return why

        lp = self.v.local_player
        mic = self._mic(self._heard, self)
        why = mic.open()

        if why:
            return why

        self.mic, self.player = mic, lp.player
        self.take = Take(lp.player.pcm, lp.player.voice, lp.current or {}, mic.rate)

        self._watch.start()
        self.changed.emit()
        return ""

    def _here(self) -> bool:
        """Whether the song the take is of is still the one loaded."""
        lp = self.v.local_player

        return lp.player is self.player and self.player.pcm is self.take.pcm

    def _heard(self, x, at: float) -> None:
        if self.take is None or not len(x) or not self._here():
            return

        lp = self.v.local_player

        if not lp.playing() or self.player.position() <= 0:
            self.take.pause()
            return

        song = self.player.position() / 1000.0 - lp._out_lag() - (time.monotonic() - at)

        self.take.add(x, song, self.player.keep, lp.key)

    def _look(self) -> None:
        if self.take is None:
            self._watch.stop()
        elif not self._here() or self.take.full():
            self.stop()
        else:
            self.changed.emit()

    def quit(self) -> None:
        """Mild Lyrics is closing: a take being sung is saved first."""
        self.stop()
        _QUIT.set()

    def stop(self) -> None:
        """The recording over, and its two files being written."""
        take, self.take, self.player = self.take, None, None

        self._watch.stop()
        if self.mic is not None:
            self.mic.close()
            self.mic.deleteLater()

            self.mic = None

        if take is None:
            return

        self.last = take

        self.mix()

    def _let_go(self) -> None:
        self.last = None

        self.changed.emit()

    def mix(self) -> str:
        """The last take written (again), at the level and timing set now. Returns why not."""
        if self.last is None:
            return "nothing was recorded in the last 15 minutes"

        if self.busy is not None and self.busy.is_alive():
            return "the last take is still being saved"

        args = (self.last, pathlib.Path(self.folder()), float(self.v.take_level), self.v.take_shift / 1000.0)
        self.busy = threading.Thread(target=self._save, args=args, name="take-save")

        atexit.register(self.busy.join, 90)     # the program ends once it is written
        self.busy.start()
        self._drop.start()
        self.changed.emit()
        return ""

    def _save(self, *args) -> None:
        try:
            got, why = save(*args), ""
        except Exception as e:                          # noqa: BLE001
            got, why = None, str(e)[:200] or type(e).__name__

        try:
            self.saved.emit(got, why)
        except RuntimeError:                            # the window closed meanwhile: the files are written
            pass
