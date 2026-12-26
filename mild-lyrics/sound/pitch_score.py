"""Pitch scoring in Sing: the split vocal's notes per syllable, your microphone's pitch
against them, a rating per line. Notes: docs/notes/mild-lyrics/sound/pitch_score.md."""

from __future__ import annotations

import os
import pathlib
import threading
import time

SR = 16000              # Hz pitch is read at
HOP = 160               # samples between two readings: 10 ms
WIN = 640               # samples one reading looks at: 40 ms
FMIN, FMAX = 70.0, 1000.0
THRESH = 0.15           # YIN's threshold on the cumulative mean normalised difference
MIC_THRESH = 0.3        # ...for the microphone: a hoarse or breathy voice is less periodic than a studio take
QUIET = 0.01            # RMS under which a frame has no pitch (the reference vocal)
MIC_QUIET = 0.0015      # the microphone's floor: its gate is FLOOR_OVER its own noise, at least this
FLOOR_OVER = 2.5
FLOOR_FALL = 0.2        # how fast the noise floor follows a quieter room (per second); it rises slower
NEAR = 1.0              # semitones from the note (in any octave) that count as on it
EASE = {"easy": 2.0, "normal": 1.0, "strict": 0.6}       # NEAR by the tolerance setting
HIT_SHARE = 0.5         # of a syllable's sung frames on the note, for the syllable to count
MIN_FRAMES = 4          # sung frames a syllable needs before it is judged (40 ms)
LAG_MOST = 0.3          # seconds the microphone may be late or early; measured per song
LAG_STEP = 0.02
LAG_EVERY = 4.0         # seconds between two measures of it
LAG_FRAMES = 150        # sung frames it needs first
RATINGS = [(0.9, "Perfect"), (0.7, "Great"), (0.45, "Good"), (0.0, "Missed")]
W = max(WIN, 2 * int(SR / FMIN) + 2)    # samples a reading really looks at (yin() widens WIN to this)
POLL = 0.25             # seconds between two looks at a split still under way
PIECE = 1000            # readings made at once from it: 10 s, a few MB of working arrays


def midi(f):
    import numpy as np

    return 69.0 + 12.0 * np.log2(np.asarray(f, dtype=np.float64) / 440.0)


def yin(x, sr: int = SR, hop: int = HOP, win: int = WIN, thresh: float = THRESH, quiet: float = QUIET,
        rms_out: list | None = None):
    """The pitch of `x` (mono float) every `hop` samples, in MIDI notes; NaN where there is
    none (quiet, or no period clear enough). One FFT per frame, all frames at once.
    `rms_out` gets each frame's RMS."""
    import numpy as np

    x = np.asarray(x, np.float32)
    tmax, tmin = int(sr / FMIN), max(2, int(sr / FMAX))
    win = max(win, 2 * tmax + 2)
    n = 1 + (len(x) - win) // hop if len(x) >= win else 0

    if n <= 0:
        return np.full(0, np.nan, np.float32)

    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    fr = x[idx].astype(np.float64)

    fr -= fr.mean(axis=1, keepdims=True)

    N = win - tmax                                  # the part every lag is compared over
    L = 1 << int(np.ceil(np.log2(2 * win)))
    a = np.fft.rfft(fr[:, :N], L)
    b = np.fft.rfft(fr, L)
    r = np.fft.irfft(np.conj(a) * b, L)[:, :tmax + 1]
    sq = np.cumsum(np.concatenate([np.zeros((n, 1)), fr ** 2], axis=1), axis=1)
    e1 = sq[:, N:N + 1]
    taus = np.arange(tmax + 1)
    e2 = sq[:, taus + N] - sq[:, taus]
    d = np.maximum(e1 + e2 - 2 * r, 0.0)
    cm = np.cumsum(d[:, 1:], axis=1)
    dn = np.ones_like(d)
    dn[:, 1:] = d[:, 1:] * taus[1:] / np.maximum(cm, 1e-12)
    below = dn[:, tmin:] < thresh
    has = below.any(axis=1)
    t = np.argmax(below, axis=1) + tmin
    rows = np.arange(n)

    for _ in range(40):                              # down to the bottom of the dip
        nxt = np.minimum(t + 1, tmax)
        go = (dn[rows, nxt] < dn[rows, t]) & (nxt > t)

        if not go.any():
            break

        t = np.where(go, nxt, t)

    lo, hi = np.maximum(t - 1, 1), np.minimum(t + 1, tmax)
    a_, b_, c_ = dn[rows, lo], dn[rows, t], dn[rows, hi]
    den = a_ - 2 * b_ + c_
    shift = np.where(np.abs(den) > 1e-12, 0.5 * (a_ - c_) / np.where(den == 0, 1, den), 0.0)
    period = t + np.clip(shift, -0.5, 0.5)
    rms = np.sqrt((fr ** 2).mean(axis=1))

    if rms_out is not None:
        rms_out.append(rms)

    ok = has & (rms > quiet)
    out = np.full(n, np.nan, np.float64)
    out[ok] = midi(sr / period[ok])

    return out.astype(np.float32)


def yin_long(x, **how):
    """yin() of a whole song at SR, PIECE readings at a time: all at once its working arrays
    are over a gigabyte for four minutes."""
    import numpy as np

    n = frames_of(len(x))
    out = np.empty(n, np.float32)

    for a in range(0, n, PIECE):
        b = min(n, a + PIECE)
        out[a:b] = yin(x[a * HOP:(b - 1) * HOP + W], **how)

    return out


def _kernel(sr: int) -> int:
    """Width of the low-pass to_mono16k() puts on sound at `sr`."""
    return max(1, int(round(sr / SR / 2)) * 2 + 1)


def span16k(pcm, sr: int, a: int, b: int):
    """Samples a..b at SR of what to_mono16k(pcm, sr) gives, reading only the part of `pcm`
    they need: a split vocal is read chunk by chunk as it lands."""
    import numpy as np

    n, r, k = len(pcm), sr / SR, _kernel(sr)

    if sr == SR:
        lo, hi = max(0, a), max(0, min(n, b))
    else:
        # A margin past the low-pass's reach, so the edges of the part read are not the ones used.
        lo, hi = max(0, int(a * r) - k - 2), min(n, int(np.ceil((b - 1) * r)) + k + 2)

    x = np.asarray(pcm[lo:hi])
    x = x.astype(np.float32) / (32768.0 if x.dtype == np.int16 else 1.0)

    if x.ndim == 2:
        x = x.mean(axis=1)

    if sr == SR:
        return x

    if k > 1:
        x = np.convolve(x, np.ones(k, np.float32) / k, mode="same")

    t = np.arange(a, b) * r - lo

    return np.interp(t, np.arange(len(x)), x).astype(np.float32)


def to_mono16k(pcm, sr: int):
    """int16 or float (n,) or (n, ch) at `sr` as mono float32 at SR, lightly low-passed."""
    return span16k(pcm, sr, 0, len(pcm) if sr == SR else int(len(pcm) * SR / sr))


def frames_of(n16: int) -> int:
    """How many readings yin() makes of `n16` samples at SR."""
    return 1 + (n16 - W) // HOP if n16 >= W else 0


def _runs(mask, most: int) -> list[tuple[int, int]]:
    """(start, end) of each run of True in `mask`, cut to `most` long."""
    import numpy as np

    idx = np.flatnonzero(mask)

    if not len(idx):
        return []

    cut = np.flatnonzero(np.diff(idx) > 1)
    out = []

    for a, b in zip(np.r_[idx[0], idx[cut + 1]], np.r_[idx[cut], idx[-1]] + 1):
        out += [(s, min(int(b), s + most)) for s in range(int(a), int(b), most)]

    return out


def fold(d):
    """Semitone distance folded into -6..6: an octave apart is the same note to sing."""
    import numpy as np

    return (np.asarray(d) + 6.0) % 12.0 - 6.0


def _off(d: float) -> float:
    """fold() of one plain number: the lane asks for up to a thousand a frame, and an array of
    one costs twenty times this."""
    return (d + 6.0) % 12.0 - 6.0


def targets(track, lines: list, known=None) -> list[dict]:
    """[{"line": i, "notes": [(start, end, midi or None)]}] for each timed line: a syllable's
    note is the median of the vocal's pitch over it, None where the vocal has none. `known`:
    which readings of `track` are made yet; a line not wholly among them is left out."""
    import numpy as np

    out = []

    for i, ln in enumerate(lines or []):
        syls = ln.get("syls") or []

        if ln.get("start") is None or ln.get("background") or ln.get("credits") or not syls:
            continue

        notes = []

        for s, e, *_rest in syls:
            if s is None or e is None or e <= s:
                notes.append((s, e, None))
                continue

            a, b = int(s * SR / HOP), max(int(s * SR / HOP) + 1, int(e * SR / HOP))

            if known is not None and not known[a:b].all():
                notes = None

                break

            seg = track[a:b]
            seg = seg[~np.isnan(seg)]

            notes.append((float(s), float(e), float(np.median(seg)) if len(seg) >= max(2, (b - a) // 3) else None))

        if notes and any(n[2] is not None for n in notes):
            out.append({"line": i, "start": float(ln["start"]),
                        "end": float(max(n[1] for n in notes if n[1] is not None)), "notes": notes})

    return out


def rating(share: float) -> str:
    return next(name for floor, name in RATINGS if share >= floor)


class Scorer:
    """Your pitch, frame by frame on the song's time, judged against `rows` (targets()). The rows
    may grow while it runs (a vocal still being split), so what is judged is kept by lyric line."""

    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.heard: list[tuple[float, float]] = []      # (song seconds, midi) of every sung mic frame
        self.lag = 0.0
        self._lag_at = 0.0
        self.judged: dict[int, tuple[str, float]] = {}  # lyric line -> (rating, share)
        self.hits = self.notes = 0
        self.near = NEAR

    def add(self, t: float, notes) -> None:
        """Mic pitches (MIDI, NaN unsung), the first heard at song time `t`, one every HOP."""
        import numpy as np

        for k, m in enumerate(np.asarray(notes, np.float64)):
            if not np.isnan(m):
                self.heard.append((t + k * HOP / SR, float(m)))

        if len(self.heard) > 60000:
            del self.heard[:20000]

    def _frames(self, s: float, e: float, lag: float):
        import bisect

        lo = bisect.bisect_left(self.heard, (s + lag, -1e9))
        hi = bisect.bisect_left(self.heard, (e + lag, -1e9))

        return self.heard[lo:hi]

    def measure_lag(self, now: float) -> None:
        """The microphone's lag behind the song, as the shift that puts the most of what was
        sung on its notes; kept unless a clear answer comes."""
        import bisect
        import numpy as np

        if now - self._lag_at < LAG_EVERY or len(self.heard) < LAG_FRAMES:
            return

        self._lag_at = now
        lags = np.arange(-LAG_MOST, LAG_MOST + 1e-9, LAG_STEP)
        rows = [r for r in self.rows if r["start"] <= now and r["end"] + lags[-1] >= now - 30]
        notes = [(s, e, m, r["end"] + lags >= now - 30) for r in rows for s, e, m in r["notes"] if m is not None]

        if not notes:
            return

        since = bisect.bisect_left(self.heard, (min(n[0] for n in notes) + lags[0] - 1.0, -1e9))
        heard = np.array(self.heard[since:], np.float64).reshape(-1, 2)
        times, on_it = np.maximum.accumulate(heard[:, 0]) if len(heard) else heard[:, 0], np.zeros(len(lags), np.int64)

        for s, e, m, counts in notes:           # at every lag at once: this is on the window's thread
            lo, hi = np.searchsorted(times, s + lags), np.searchsorted(times, e + lags)
            a, b = int(lo[0]), int(hi[-1])

            if a >= b:
                continue

            near = np.concatenate([[0], np.cumsum(np.abs(fold(heard[a:b, 1] - m)) <= self.near)])

            on_it += np.where(counts, near[hi - a] - near[lo - a], 0)

        best = int(np.argmax(on_it))

        if on_it[best] >= LAG_FRAMES // 3:
            self.lag = round(float(lags[best]), 3)

    def note_share(self, s: float, e: float, m: float) -> tuple[float, int]:
        got = self._frames(s, e, self.lag)

        if not got:
            return 0.0, 0

        on = sum(1 for _t, h in got if abs(_off(h - m)) <= self.near)

        return on / len(got), len(got)

    def judge(self, now: float) -> list[tuple[int, str]]:
        """Rows whose end has passed (with the lag) and that are not judged yet: [(line, rating)]."""
        out = []

        for r in self.rows:
            k = r["line"]

            if k in self.judged or r["end"] + self.lag + 0.2 > now:
                continue

            notes = [(s, e, m) for s, e, m in r["notes"] if m is not None]
            hit = 0

            for s, e, m in notes:
                share, n = self.note_share(s, e, m)

                hit += n >= MIN_FRAMES and share >= HIT_SHARE

            share = hit / len(notes) if notes else 0.0
            self.judged[k] = (rating(share), share)

            self.hits += hit
            self.notes += len(notes)
            out.append((k, rating(share)))

        return out

    def forget_after(self, t: float) -> None:
        """The song went back to `t`: what was sung after it and the judgements of its rows go."""
        self.heard = [h for h in self.heard if h[0] < t + self.lag]
        self._lag_at = min(self._lag_at, t)     # else not measured again until where it had got to

        for r in self.rows:
            k = r["line"]

            if r["end"] >= t:
                if k in self.judged:
                    self.hits -= round(self.judged[k][1] * sum(1 for n in r["notes"] if n[2] is not None))
                    self.notes -= sum(1 for n in r["notes"] if n[2] is not None)

                self.judged.pop(k, None)

    def score(self) -> int:
        return int(round(10000 * self.hits / self.notes)) if self.notes else 0


def track_for(vocal: str, cache: str, decode=None):
    """The vocal file's pitch track, read from `cache` when it was made before."""
    import numpy as np

    try:
        if os.path.getmtime(cache) >= os.path.getmtime(vocal):
            with open(cache, "rb") as f:
                return np.load(f).astype(np.float32)
    except (OSError, ValueError):
        pass

    from sound import sing as SG

    pcm = decode(vocal) if decode is not None else SG.decode(vocal, np)

    if pcm is None:
        return None

    track = yin_long(to_mono16k(pcm, SG.SR))

    try:
        tmp = cache + ".tmp"

        with open(tmp, "wb") as f:
            np.save(f, track.astype(np.float16))

        os.replace(tmp, cache)
    except OSError:
        pass

    return track


class Mic:
    """The default microphone at SR, mono, handed to `on_frames(t, notes)` as pitch every HOP."""

    def __init__(self, on_frames, now=time.monotonic) -> None:
        self.on_frames, self.now = on_frames, now
        self.src = self.io = None
        self.rs = None
        self.fmt = None
        self.buf = None
        self.floor = None           # the room's noise RMS, followed slowly
        self.level = 0.0            # the last frames' RMS over the gate: 0 quiet, 1 at the gate, more above
        self.pitched = False        # ...and whether any of them had a clear note

    def open(self, parent=None) -> str:
        import numpy as np

        try:
            from PyQt6.QtMultimedia import QAudioSource, QMediaDevices
        except ImportError:
            return "pitch scoring needs PyQt6's QtMultimedia"

        from online import voice as VC

        dev = QMediaDevices.defaultAudioInput()

        if dev.isNull():
            return "no microphone was found"

        self.fmt = VC.Devices._format(dev)
        self.rs = VC._Resample(self.fmt.sampleRate(), SR)
        self.src = QAudioSource(dev, self.fmt, parent)
        self.io = self.src.start()

        if self.io is None:
            self.close()
            return "the microphone could not be opened (in use, or blocked in privacy settings)"

        self.buf = np.zeros(0, np.float32)

        self.io.readyRead.connect(self._pull)
        return ""

    def _pull(self) -> None:
        import numpy as np
        from online import voice as VC

        if self.io is None:
            return

        at = self.now()
        x = self.rs(VC.Devices._samples(bytes(self.io.readAll()), self.fmt))

        self.feed(np.asarray(x, np.float32), at)

    def feed(self, x, at: float) -> None:
        """Samples at SR that ended at `at`: pitch for every whole hop they complete."""
        import numpy as np

        self.buf = np.concatenate([self.buf, x]) if self.buf is not None else np.asarray(x, np.float32)
        n = (len(self.buf) - WIN) // HOP + 1 if len(self.buf) >= max(WIN, 2 * int(SR / FMIN) + 2) else 0

        if n <= 0:
            return

        use = self.buf[:(n - 1) * HOP + max(WIN, 2 * int(SR / FMIN) + 2)]
        gate = max(MIC_QUIET, (self.floor or 0.0) * FLOOR_OVER)
        rms: list = []
        notes = yin(use, thresh=MIC_THRESH, quiet=gate, rms_out=rms)

        if rms and len(rms[0]):
            r = rms[0]
            low = float(np.percentile(r, 10))
            secs = len(r) * HOP / SR

            if self.floor is None:
                self.floor = low
            elif low < self.floor:          # a quieter room is believed quickly, a louder one slowly (that is singing)
                self.floor += (low - self.floor) * min(1.0, FLOOR_FALL * 10 * secs)
            else:
                self.floor += (low - self.floor) * min(1.0, FLOOR_FALL * 0.1 * secs)

            self.level = float(r.max()) / gate
            self.pitched = bool(np.any(~np.isnan(notes)))

        first = at - (len(self.buf) - WIN / 2) / SR     # the first frame's middle, on the wall clock
        self.buf = self.buf[len(notes) * HOP:]

        self.on_frames(first, notes)

    def close(self) -> None:
        if self.src is not None:
            self.src.stop()
            self.src.deleteLater()

        self.src = self.io = None


class Run:
    """Pitch scoring switched on in the window: the reference, the mic, the lane."""

    def __init__(self, view, src: str, vocal: str, mic_factory=Mic, voice=None) -> None:
        """`voice`: the song's sing.Voice, read as it is split while `vocal` is not written yet."""
        self.v, self.src = view, src
        self.scorer: Scorer | None = None
        self.why = ""
        self.last: tuple[int, str] | None = None
        self.mic = mic_factory(self._heard)
        self.recent: list[tuple[float, float]] = []     # (song t, midi) for the lane's trail
        self._track = None
        self._voice = None          # the Voice followed while it is split (held, so Sing keeps the same one)
        self._rows = None           # ...the rows its split part gives, for tick() to hand the scorer
        self._whole = False         # ...and whether all of it is read
        self._stopped = False
        cache = str(pathlib.Path(vocal).with_name(pathlib.Path(vocal).name.replace("_vocal.flac", "_pitch.f0")))

        if voice is not None and not os.path.exists(vocal):
            # Shift+K said "still being split" for the whole split, minutes on a CPU, while Sing
            # already took the vocal out where it played (2026-12-10). The notes come as it lands.
            self._voice = voice
            self.scorer = Scorer([])                # your singing heard from the start

            threading.Thread(target=self._follow, args=(voice,), daemon=True, name="pitch-ref").start()
        else:
            threading.Thread(target=self._load, args=(vocal, cache), daemon=True, name="pitch-ref").start()

    def _load(self, vocal: str, cache: str) -> None:
        try:
            self._track = track_for(vocal, cache)

            if self._track is None:
                self.why = "the vocal could not be read"
        except Exception as e:                          # noqa: BLE001
            self.why = f"{type(e).__name__}: {e}"[:120]

    def _follow(self, v) -> None:
        """The vocal's notes read chunk by chunk as the split lands them, until all are. A reading
        is made once every chunk its window (and the low-pass's reach) touches is in."""
        import numpy as np
        from sound import sing as SG

        try:
            r, k = SG.SR / SR, _kernel(SG.SR)
            full = known = c0 = c1 = None
            seen = -1

            while not self._stopped:
                if v.failed:
                    self.why = "the vocal could not be split"

                    return

                data, ready = v.data, v.ready
                n = int(ready.sum()) if data is not None and ready is not None else -1

                if n == seen:
                    time.sleep(POLL)
                    continue

                seen = n

                if full is None:
                    n44 = len(data)
                    nf = frames_of(int(n44 * SR / SG.SR))
                    full, known = np.full(nf, np.nan, np.float32), np.zeros(nf, bool)
                    j = np.arange(nf, dtype=np.int64)
                    lo = np.maximum(0, (j * HOP * r).astype(np.int64) - k - 2)
                    hi = np.minimum(n44, np.ceil((j * HOP + W - 1) * r).astype(np.int64) + k + 2)
                    c0, c1 = lo // SG.STEP, np.maximum(lo, hi - 1) // SG.STEP

                have = np.concatenate([[0], np.cumsum(ready, dtype=np.int64)])
                todo = (have[c1 + 1] - have[c0] == c1 - c0 + 1) & ~known

                for j0, j1 in _runs(todo, PIECE):
                    if self._stopped:
                        return

                    full[j0:j1] = yin(span16k(data, SG.SR, j0 * HOP, (j1 - 1) * HOP + W))
                    known[j0:j1] = True

                self._rows = targets(full, self.v.raw, known)

                if n == len(ready):
                    self._whole = True

                    return
        except Exception as e:                          # noqa: BLE001
            self.why = f"{type(e).__name__}: {e}"[:120]

    def start(self) -> str:
        return self.mic.open(self.v)

    def song_at(self, wall: float) -> float:
        """The song's time that wall-clock moment was, by the window's clock now."""
        v = self.v
        pos = v.position() - v.track_offset()

        return pos - (time.monotonic() - wall) * (getattr(v.clock, "rate", 1.0) or 1.0)

    def _heard(self, wall: float, notes) -> None:
        if self.scorer is None or not self.v.song_playing():
            return

        import numpy as np

        t = self.song_at(wall)
        # Judged in the song's own key: what is sung to it moved is moved back.
        notes = np.asarray(notes, np.float64) - (getattr(getattr(self.v, "local_player", None), "key", 0) or 0)

        self.scorer.add(t, notes)
        for k, m in enumerate(np.asarray(notes, np.float64)):
            self.recent.append((t + k * HOP / SR, float(m)))

        del self.recent[:-120]

    def tick(self) -> None:
        if self.scorer is None and self._track is not None:
            self.scorer = Scorer(targets(self._track, self.v.raw))

        if self.scorer is None:
            return

        rows = self._rows

        if rows is not None and rows is not self.scorer.rows:
            self.scorer.rows = rows                 # more of the vocal split: its lines join

        self.scorer.near = EASE.get(getattr(self.v, "home_pitch_ease", "normal"), NEAR)
        pos = self.v.position() - self.v.track_offset()

        self.scorer.measure_lag(pos)
        for k, name in self.scorer.judge(pos):
            self.last = (k, name)

    def stop(self) -> None:
        self._stopped = True

        self.mic.close()

    def summary(self) -> str:
        s = self.scorer

        if s is None or not s.notes:
            return "pitch: nothing judged"

        return f"pitch: {s.hits}/{s.notes} notes · {s.score()} points"

    def paint(self, p, W: int, H: int) -> None:
        """One lane over the bottom of the lyrics: the line's notes as bars on time, your pitch
        as a trail, the last line's rating."""
        from PyQt6.QtCore import QPointF, QRectF, Qt
        from PyQt6.QtGui import QColor, QFont

        s = self.scorer
        u = max(0.8, min(1.6, min(W / 1440.0, H / 900.0)))
        lane = QRectF(W * 0.18, H - 92 * u, W * 0.64, 64 * u)     # under the now-playing panel's bar

        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(10, 10, 14, 170))
        p.drawRoundedRect(lane.adjusted(-14 * u, -26 * u, 14 * u, 10 * u), 14 * u, 14 * u)

        f = QFont(self.v.family)

        f.setPixelSize(int(13 * u))
        self.v._weigh(f, QFont.Weight.DemiBold)
        p.setFont(f)
        if s is None:
            p.setPen(QColor(255, 255, 255, 150))
            p.drawText(lane, int(Qt.AlignmentFlag.AlignCenter), self.why or "reading the vocal's notes…")
            p.restore()
            return

        pos = self.v.position() - self.v.track_offset()
        row = next((r for r in s.rows if r["start"] - 1.0 <= pos <= r["end"] + 0.5), None)

        if row is None:
            row = next((r for r in s.rows if r["start"] > pos), None)

        if row is not None:
            ms = [m for _s, _e, m in row["notes"] if m is not None]
            mid = (min(ms) + max(ms)) / 2
            span = max(8.0, max(ms) - min(ms) + 4)
            t0, t1 = row["start"] - 0.3, row["end"] + 0.3
            X = lambda t: lane.x() + (t - t0) / (t1 - t0) * lane.width()                   # noqa: E731
            Y = lambda m: lane.center().y() - (m - mid) / span * lane.height()             # noqa: E731
            bh = lane.height() / span

            for a, b, m in row["notes"]:
                if m is None:
                    continue

                share, n = s.note_share(a, b, m) if pos > a else (0.0, 0)
                good = n >= MIN_FRAMES and share >= HIT_SHARE

                p.setBrush(QColor(120, 230, 150, 230) if good else QColor(255, 255, 255, 70 if pos < b else 40))
                p.drawRoundedRect(QRectF(X(a), Y(m) - bh / 2, max(3.0, X(b) - X(a) - 2), bh), bh / 2, bh / 2)

            p.setBrush(QColor(255, 214, 90))
            for t, m in self.recent:
                if t0 <= t - s.lag <= t1 and m == m:
                    near = min(ms, key=lambda x: abs(_off(m - x)))
                    mm = near + _off(m - near)                  # into the lane's octave

                    p.drawEllipse(QPointF(X(t - s.lag), Y(mm)), 2.6 * u, 2.6 * u)

            p.setPen(QColor(255, 255, 255, 120))
            p.drawLine(QPointF(X(pos), lane.top()), QPointF(X(pos), lane.bottom()))
        elif self.why or (self._voice is not None and not self._whole):
            p.setPen(QColor(255, 255, 255, 150))
            p.drawText(lane, int(Qt.AlignmentFlag.AlignCenter), self.why or "the notes come as the vocal is split…")

        p.setPen(QColor(255, 255, 255, 170))

        said = f"{s.score()} points"

        if self.last is not None:
            said = f"{self.last[1]} · " + said

        p.drawText(QRectF(lane.x(), lane.top() - 24 * u, lane.width(), 20 * u),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), said)

        lvl = float(getattr(self.mic, "level", 0.0) or 0.0)
        heard = "hearing you" if getattr(self.mic, "pitched", False) else (
            "hearing you · no clear note" if lvl >= 1.0 else "not hearing you")

        p.drawText(QRectF(lane.x(), lane.top() - 24 * u, lane.width() - 70 * u, 20 * u),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), f"{heard} · Shift+K stops")

        meter = QRectF(lane.right() - 60 * u, lane.top() - 17 * u, 60 * u, 6 * u)      # the mic's level

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(meter, 3 * u, 3 * u)
        p.setBrush(QColor(120, 230, 150, 220) if lvl >= 1.0 else QColor(255, 255, 255, 120))
        p.drawRoundedRect(QRectF(meter.x(), meter.y(), meter.width() * min(1.0, lvl / 4.0), meter.height()), 3 * u, 3 * u)
        p.restore()
