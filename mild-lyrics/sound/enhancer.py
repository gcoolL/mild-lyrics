"""The Stereo Enhancer's sound: a graphic EQ, bass and clarity, a loudness compressor, stereo
width (by frequency) with mono bass and a centre level, fake stereo for mono songs, a room, plugin
stages, balance / mono / swap, laptop speaker widening and a limiter, run on the float samples Mild Lyrics' own player
writes (gapless_player's writer, Sing's). MusicBee's "Equaliser and DSP effects" is the model.
Headphone sound (crossfeed, spatial) is not here: gapless_player does it in ffmpeg as it decodes,
before this chain. Notes: docs/notes/mild-lyrics/sound/enhancer.md.

Chain(rate).process(block) takes and gives float32 [n, 2]. It works in BLOCK frames inside, so
what comes out is LATENCY frames (BLOCK + the limiter's look ahead) behind what went in; the
player's clock takes latency() off. Filter state runs on from block to block, so there are no
clicks at block edges and a gapless join stays exact; reset() only for a seek or a new output.
A change of settings is faded in over RAMP, so a dragged slider does not zip.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import math
import os
import pathlib

import numpy as np

BANDS_10 = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]
BANDS_15 = [25, 40, 63, 100, 160, 250, 400, 630, 1000, 1600, 2500, 4000, 6300, 10000, 16000]
Q_10, Q_15 = 1.41, 2.15         # an octave apart, and two thirds of one
GAIN_MOST = 12.0                # dB a band, the preamp, bass or clarity may move
BASS_F, CLARITY_F = 100.0, 6000.0
SPLIT_F = 120.0                 # Hz under which mono bass and the centre level leave the sound alone
CENTRE_LO, CENTRE_HI = -12.0, 6.0   # dB the centre may move
TOP_F = 2500.0                  # Hz over which "Highs" sets the width (relative to Width)
FAKE_HP = 250.0                 # fake stereo's side starts here, so the bass stays mono
FAKE_TAPS = ((0.013, 0.6), (0.023, -0.4))   # (seconds, gain) of the mid copies the side is made of
MONO_DB = -40.0                 # side this far under the mid: the song is mono
XTC_DELAY = 0.15e-3             # laptop speakers: how much later the far speaker reaches an ear
XTC_MOST = 0.6                  # how much of the crosstalk is cancelled at "100%"
BLOCK = 512                     # frames worked on inside are a multiple of this (the room's FFT partition)
LOOK = 128                      # frames the limiter looks ahead
LATENCY = BLOCK + LOOK
CEILING = 0.98                  # the limiter's most: -0.18 dBFS
RAMP = 0.03                     # seconds a change is faded in over
ROOMS = {"off": 0.0, "room": 0.45, "plate": 1.2, "hall": 2.2}     # kind -> decay (RT60) seconds


_WARM: list = []                # [threading.Event] once prewarm() has started


def prewarm() -> None:
    """scipy imported on a thread of its own: 1.26 s (12-13, i7-1255U), never on the player's
    writer, which waits for ready() before it opens an output with the chain."""
    import threading

    if _WARM:
        return

    ev = threading.Event()

    _WARM.append(ev)

    def work():
        try:
            import scipy.ndimage  # noqa: F401
            import scipy.signal  # noqa: F401
        except Exception:
            pass                        # Chain() says what is wrong, where it is made

        ev.set()

    threading.Thread(target=work, daemon=True, name="enhancer-warm").start()


def ready() -> bool:
    """scipy is imported (or failed to be): a Chain is made at once."""
    if not _WARM:
        prewarm()

    return _WARM[0].is_set()


_USABLE: list = []              # [""] once it was found usable: the Sound page asks at every paint


def usable() -> str:
    """"" when the enhancer can run here, else what is missing."""
    import importlib.util as U
    import shutil

    if _USABLE:
        return ""

    if U.find_spec("scipy") is None:
        return "the Stereo Enhancer needs scipy (Settings ▸ Updates ▸ Missing features)"

    if not shutil.which("ffmpeg"):
        return "the Stereo Enhancer needs ffmpeg"

    _USABLE.append("")

    return ""


# ------------------------------------------------------------------ settings
@dataclasses.dataclass
class State:
    on: bool = False
    bands: list = dataclasses.field(default_factory=lambda: [0.0] * 10)   # dB, 10 or 15 of them
    preamp: float = 0.0         # dB
    bass: float = 0.0           # dB of low shelf at BASS_F
    bass_harm: float = 0.0      # 0..1: harmonics of the low end, heard on small speakers
    clarity: float = 0.0        # dB of high shelf at CLARITY_F
    excite: float = 0.0         # 0..1: a little saturation of the top
    comp: float = 0.0           # 0..1: how much the loud and quiet are brought together (0 off)
    width: float = 1.0          # 0 mono .. 1 as it is .. 2 wide
    width_top: float = 1.0      # 0..2: the width over TOP_F, times Width (1: the same)
    bass_mono: bool = True      # widening pulls what is under SPLIT_F to the middle (all of it at 2)
    centre: float = 0.0         # dB of the middle (mid) above SPLIT_F: the voice, mostly
    balance: float = 0.0        # -1 left only .. 0 even .. 1 right only
    mono: bool = False          # both sides the same (after the room)
    swap: bool = False          # left and right exchanged
    mono_widen: float = 0.0     # 0..1: fake stereo, only while the song is mono
    speakers: float = 0.0       # 0..1: laptop speaker widening (crosstalk cancelled; not headphones)
    room: str = "off"           # ROOMS
    room_mix: float = 0.25      # 0..1 of the room heard
    plugins: list = dataclasses.field(default_factory=list)          # plugin stage ids, in order

    def freqs(self) -> list:
        return BANDS_15 if len(self.bands) == 15 else BANDS_10

    def flat(self) -> bool:
        """Nothing to do: the limiter alone, and at rest."""
        return (not any(self.bands) and not self.preamp and not self.bass and not self.bass_harm
                and not self.clarity and not self.excite and not self.comp and self.width == 1.0
                and not self.centre and not self.balance and not self.mono and not self.swap
                and self.width_top == 1.0 and not self.mono_widen and not self.speakers
                and self.room == "off" and not self.plugins)

    def to_dict(self) -> dict:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, d: dict | None) -> "State":
        s = cls()

        for f in dataclasses.fields(cls):
            if d and f.name in d:
                setattr(s, f.name, d[f.name])

        return s.clean()

    def clean(self) -> "State":
        """Every value in its range: a hand-edited or older file cannot make it blow up."""

        def num(v, lo, hi, default):
            try:
                v = float(v)
            except (TypeError, ValueError):
                return default

            return default if math.isnan(v) else max(lo, min(hi, v))

        b = list(self.bands) if isinstance(self.bands, (list, tuple)) else []

        if len(b) not in (10, 15):
            b = [0.0] * 10

        self.on = bool(self.on)
        self.bands = [num(x, -GAIN_MOST, GAIN_MOST, 0.0) for x in b]
        self.preamp = num(self.preamp, -GAIN_MOST, GAIN_MOST, 0.0)
        self.bass = num(self.bass, 0.0, GAIN_MOST, 0.0)
        self.bass_harm = num(self.bass_harm, 0.0, 1.0, 0.0)
        self.clarity = num(self.clarity, -GAIN_MOST, GAIN_MOST, 0.0)
        self.excite = num(self.excite, 0.0, 1.0, 0.0)
        self.comp = num(self.comp, 0.0, 1.0, 0.0)
        self.width = num(self.width, 0.0, 2.0, 1.0)
        self.bass_mono = bool(self.bass_mono)
        self.width_top = num(self.width_top, 0.0, 2.0, 1.0)
        self.mono_widen = num(self.mono_widen, 0.0, 1.0, 0.0)
        self.speakers = num(self.speakers, 0.0, 1.0, 0.0)
        self.centre = num(self.centre, CENTRE_LO, CENTRE_HI, 0.0)
        self.balance = num(self.balance, -1.0, 1.0, 0.0)
        self.mono = bool(self.mono)
        self.swap = bool(self.swap)
        self.room = self.room if self.room in ROOMS else "off"
        self.room_mix = num(self.room_mix, 0.0, 1.0, 0.25)
        self.plugins = [str(p) for p in self.plugins] if isinstance(self.plugins, list) else []

        return self


def ms_gains(s: State) -> tuple:
    """(mid above SPLIT_F, side SPLIT_F..TOP_F, side below, side over TOP_F) gains of the
    mid/side stage. Mono bass only acts past 100% width: the side under SPLIT_F goes from as is
    at 1 to none at 2."""
    w = s.width
    wl = max(0.0, 2.0 - w) if (s.bass_mono and w > 1.0) else w

    return 10 ** (s.centre / 20), w, wl, w * s.width_top


def ms_split(s: State) -> bool:
    """The mid/side stage needs its crossovers (else a plain side level)."""
    c, w, wl, wt = ms_gains(s)

    return c != 1.0 or wl != w or wt != w


def xtc_sos(amount: float, rate: int):
    """Laptop speaker widening as (mid, side) filters, or None at 0. Each speaker reaches the far
    ear XTC_DELAY later and head-shadowed (a 250 Hz..5 kHz band here: under it the speakers
    cannot help, over it the head does); cancelling that is, on mid and side,
    mid / (1 + a·D·H) and side / (1 - a·D·H), one IIR each."""
    if amount <= 0:
        return None

    from scipy import signal

    a = XTC_MOST * amount
    d = max(1, int(round(XTC_DELAY * rate)))
    bh, ah = signal.butter(1, [250.0, 5000.0], btype="band", fs=rate)
    out = []

    for sign in (1.0, -1.0):
        den = np.zeros(d + len(bh))

        den[:len(ah)] += ah
        den[d:d + len(bh)] += sign * a * bh
        out.append(signal.tf2sos(ah, den))

    return out


def out_matrix(s: State) -> tuple:
    """(L from L, L from R, R from L, R from R) at the very end: mono or swap, then balance."""
    if s.mono:
        m = [0.5, 0.5, 0.5, 0.5]
    elif s.swap:
        m = [0.0, 1.0, 1.0, 0.0]
    else:
        m = [1.0, 0.0, 0.0, 1.0]

    gl, gr = min(1.0, 1.0 - s.balance), min(1.0, 1.0 + s.balance)

    return m[0] * gl, m[1] * gl, m[2] * gr, m[3] * gr


IDENTITY = (1.0, 0.0, 0.0, 1.0)
LISTENER = ("on", "plugins", "bass_mono", "balance", "mono", "swap", "mono_widen", "speakers")  # kept through a preset


def hz_label(f: float) -> str:
    """A band's frequency as its label: 63, 1k, 1.6k, 16k."""
    if f < 1000:
        return f"{f:g}"

    k = f / 1000

    return f"{k:g}k" if k >= 10 or k == int(k) else f"{k:.1f}k"


def _bands(*db) -> list:
    return [float(x) for x in db]


# Built-in presets: the EQ part and the effects together. A preset leaves `on` and the plugin
# stages as they are (apply_preset).
PRESETS: dict = {
    "Flat": {},
    "Bass boost": {"bands": _bands(6, 5, 4, 2, 0, 0, 0, 0, 0, 0), "preamp": -4},
    "Vocal": {"bands": _bands(-2, -2, -1, 0, 2, 3, 3, 2, 0, -1), "preamp": -2},
    "Rock": {"bands": _bands(4, 3, 2, 0, -1, -1, 1, 2, 3, 3), "preamp": -3},
    "Pop": {"bands": _bands(-1, 0, 2, 3, 3, 1, 0, -1, -1, -1), "preamp": -2},
    "Classical": {"bands": _bands(3, 2, 1, 0, 0, 0, 0, 1, 2, 3), "preamp": -2, "room": "hall",
                  "room_mix": 0.15},
    "Electronic": {"bands": _bands(5, 4, 1, 0, -2, 0, 1, 2, 4, 4), "preamp": -4},
    "Acoustic": {"bands": _bands(2, 2, 1, 0, 1, 1, 2, 2, 1, 0), "preamp": -2, "room": "room",
                 "room_mix": 0.12},
    "Late night": {"comp": 0.7, "bands": _bands(-2, -1, 0, 0, 0, 1, 1, 0, -1, -2)},
    "Headphones": {"bass": 2, "clarity": 1, "width": 0.9},
    "Small speakers": {"bass_harm": 0.6, "bands": _bands(-6, -3, 1, 2, 1, 0, 1, 2, 1, 0),
                       "comp": 0.3, "preamp": -1},
}


def apply_preset(s: State, values: dict) -> State:
    """`s` with a preset's values over a flat start; `on`, the plugin stages and the listener's
    own (LISTENER: balance, mono and the like) kept."""
    out = State.from_dict({**State().to_dict(), **values, **{k: getattr(s, k) for k in LISTENER}})

    if len(out.bands) != len(s.bands):
        out.bands = resample_bands(out.bands, len(s.bands))

    return out


def resample_bands(bands: list, n: int) -> list:
    """A curve carried from 10 bands to 15, or back, at the new bands' frequencies (log)."""
    src = BANDS_15 if len(bands) == 15 else BANDS_10
    dst = BANDS_15 if n == 15 else BANDS_10

    return [round(float(np.interp(math.log(f), np.log(src), bands)), 1) for f in dst]


def load_presets(path: pathlib.Path) -> dict:
    """The user's own presets (name -> values) kept at `path` (the GUI's config folder,
    fx_presets.json), {} when there are none or the file is bad."""
    try:
        got = json.loads(path.read_text("utf-8"))

        return {str(k): State.from_dict(v).to_dict() for k, v in got.items() if isinstance(v, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def save_presets(mine: dict, path: pathlib.Path) -> None:
    tmp = path.with_suffix(".tmp")

    tmp.write_text(json.dumps(mine, indent=1, ensure_ascii=False), "utf-8")
    os.replace(tmp, path)


# ------------------------------------------------------------------ filter design (RBJ cookbook)
def _peak(f: float, q: float, db: float, rate: int) -> np.ndarray:
    a = 10 ** (db / 40)
    w = 2 * math.pi * f / rate
    al = math.sin(w) / (2 * q)
    c = math.cos(w)
    b0, b1, b2 = 1 + al * a, -2 * c, 1 - al * a
    a0, a1, a2 = 1 + al / a, -2 * c, 1 - al / a

    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def _shelf(f: float, db: float, rate: int, high: bool) -> np.ndarray:
    a = 10 ** (db / 40)
    w = 2 * math.pi * f / rate
    c, s = math.cos(w), math.sin(w)
    al = s / 2 * math.sqrt(2)               # slope S = 1
    k = 2 * math.sqrt(a) * al

    if high:
        b0, b1, b2 = a * ((a + 1) + (a - 1) * c + k), -2 * a * ((a - 1) + (a + 1) * c), a * ((a + 1) + (a - 1) * c - k)
        a0, a1, a2 = (a + 1) - (a - 1) * c + k, 2 * ((a - 1) - (a + 1) * c), (a + 1) - (a - 1) * c - k
    else:
        b0, b1, b2 = a * ((a + 1) - (a - 1) * c + k), 2 * a * ((a - 1) - (a + 1) * c), a * ((a + 1) - (a - 1) * c - k)
        a0, a1, a2 = (a + 1) + (a - 1) * c + k, -2 * ((a - 1) + (a + 1) * c), (a + 1) + (a - 1) * c - k

    return np.array([b0, b1, b2, a0, a1, a2]) / a0


def tone_sos(s: State, rate: int) -> np.ndarray | None:
    """The EQ, bass and clarity as one cascade of biquads (None: nothing to filter). Bands at
    0 dB are left out, not run as do-nothing filters, so flat is exact."""
    q = Q_15 if len(s.bands) == 15 else Q_10
    rows = [_peak(f, q, g, rate) for f, g in zip(s.freqs(), s.bands) if g and f < rate * 0.45]

    if s.bass:
        rows.append(_shelf(BASS_F, s.bass, rate, high=False))

    if s.clarity:
        rows.append(_shelf(CLARITY_F, s.clarity, rate, high=True))

    return np.array(rows) if rows else None


def response(s: State, rate: int = 48000, n: int = 256) -> tuple[np.ndarray, np.ndarray]:
    """(frequencies, dB) of the tone part, preamp included: the curve the Sound page draws.
    Plain numpy, never scipy: it is drawn on the window's thread, and importing scipy there
    froze the window 2.5-4.4 s the first time the page or popover showed (stalls.log, 12-13)."""
    f = np.geomspace(20, 20000, n)
    sos = tone_sos(s, rate)

    if sos is None:
        return f, np.full(n, s.preamp)

    z = np.exp(-2j * np.pi * f / rate)
    h = np.ones(n, complex)

    for b0, b1, b2, a0, a1, a2 in np.asarray(sos, float):
        h *= (b0 + b1 * z + b2 * z * z) / (a0 + a1 * z + a2 * z * z)

    return f, 20 * np.log10(np.maximum(np.abs(h), 1e-9)) + s.preamp


@functools.lru_cache(maxsize=2)          # 8-15 ms for a hall, and Sing makes a Chain at each seek
def room_ir(kind: str, rate: int, seed: int = 7) -> np.ndarray | None:
    """[n, 2] impulse response of a made-up room: early reflections, then decaying noise that
    darkens as it goes, the two sides different. Unit energy, so the mix sets the level. Kept: read only."""
    rt = ROOMS.get(kind, 0.0)

    if rt <= 0:
        return None

    from scipy import signal

    rng = np.random.default_rng(seed)
    n = int(rate * min(2.5, rt * 1.1))
    t = np.arange(n) / rate
    env = 10 ** (-3 * t / rt)                           # -60 dB at rt
    out = np.empty((n, 2))

    for ch in range(2):
        x = rng.standard_normal(n) * env
        # darker later on: a split into bright and dark parts, the bright one dying faster
        bright = 0.6 if kind == "plate" else 0.35
        lo = signal.sosfilt(signal.butter(2, 3000, fs=rate, output="sos"), x)
        hi = x - lo
        x = lo + hi * bright * 10 ** (-3 * t / (rt * 0.4))
        pre = int(rate * (0.004 if kind == "plate" else 0.012))
        x = np.concatenate([np.zeros(pre), x[:n - pre]])

        for d, g in ((0.011, 0.5), (0.019, 0.35), (0.027, 0.25)) if kind != "plate" else ():
            k = int(rate * (d + 0.002 * ch))

            if k < n:
                x[k] += g

        out[:, ch] = x

    out /= math.sqrt(np.sum(out ** 2) / 2)

    out.flags.writeable = False

    return out


def ffmpeg_af(s: State, rate: int = 48000, ir_path: str | None = None, ir_in: str = "1:a") -> str:
    """The chain as an ffmpeg graph, for cast and export (no plugin stages). With no room (or no
    `ir_path`) a plain -af chain; with one, a -filter_complex body whose room reads its IR from
    input `ir_in` (ffmpeg_graph puts the two together). "" when there is nothing to do."""
    if not s.on:
        return ""

    q = Q_15 if len(s.bands) == 15 else Q_10
    parts = []

    if s.preamp:
        parts.append(f"volume={s.preamp:.2f}dB")

    for f, g in zip(s.freqs(), s.bands):
        if g and f < rate * 0.45:
            parts.append(f"equalizer=f={f}:t=q:w={q}:g={g:.2f}")

    if s.bass:
        parts.append(f"bass=f={BASS_F:.0f}:t=s:w=1:g={s.bass:.2f}")

    if s.clarity:
        parts.append(f"treble=f={CLARITY_F:.0f}:t=s:w=1:g={s.clarity:.2f}")

    if s.excite:
        parts.append(f"aexciter=amount={1 + 2 * s.excite:.2f}:freq=7500")

    if s.comp:
        th, ratio, mk = _comp_params(s.comp)

        parts.append(f"acompressor=threshold={10 ** (th / 20):.4f}:ratio={ratio:.2f}"
                     f":attack=20:release=250:makeup={10 ** (mk / 20):.3f}")

    if ms_split(s):
        # 5.1's six channels: (mid, side) low on FL FR, middle on FC LFE, top on BL BR, each
        # split by Linkwitz-Riley 4 crossovers (every filter twice), folded back to two
        c, w, wl, wt = ms_gains(s)
        m, sd = "0.5*c0+0.5*c1", "0.5*c0-0.5*c1"

        parts.append(f"pan=5.1|c0={m}|c1={sd}|c2={m}|c3={sd}|c4={m}|c5={sd}")
        for _ in range(2):
            parts.append(f"lowpass=f={SPLIT_F:.0f}:p=2:t=q:w=0.7071:c=FL+FR")
            parts.append(f"highpass=f={SPLIT_F:.0f}:p=2:t=q:w=0.7071:c=FC+LFE+BL+BR")

        for _ in range(2):
            parts.append(f"lowpass=f={TOP_F:.0f}:p=2:t=q:w=0.7071:c=FC+LFE")
            parts.append(f"highpass=f={TOP_F:.0f}:p=2:t=q:w=0.7071:c=BL+BR")

        parts.append(f"pan=stereo|c0=c0+{c:.5f}*c2+{c:.5f}*c4+{wl:.5f}*c1+{w:.5f}*c3+{wt:.5f}*c5"
                     f"|c1=c0+{c:.5f}*c2+{c:.5f}*c4-{wl:.5f}*c1-{w:.5f}*c3-{wt:.5f}*c5")
    elif s.width != 1.0:
        parts.append(f"stereotools=slev={s.width:.3f}")

    graph = ",".join(parts)

    if s.room != "off" and ir_path and s.room_mix > 0:
        head = graph + "," if graph else ""
        graph = (f"{head}asplit[dry][w];[w][{ir_in}]afir=irnorm=-1[wet];"
                 f"[dry][wet]amix=inputs=2:weights={1 - s.room_mix * 0.5:.3f} {s.room_mix:.3f}:normalize=0")

    m = out_matrix(s)

    if m != IDENTITY:
        pan = (f"pan=stereo|c0={m[0]:.5f}*c0+{m[1]:.5f}*c1|c1={m[2]:.5f}*c0+{m[3]:.5f}*c1")
        graph = f"{graph},{pan}" if graph else pan

    lim = f"alimiter=limit={CEILING}:attack=3:release=50:level=disabled"

    return f"{graph},{lim}" if graph else lim


# Where plugin stages come from: (ids, rate) -> [stage], each a callable block -> block (None:
# passed by) with live() and latency_s; set by plugins/ so the chain never imports it.
STAGE_SOURCE: list = [None]

_AFIR: list = []        # [whether this ffmpeg's afir takes irnorm (6.1+)], asked once


def afir_ok() -> bool:
    """ffmpeg's afir can be told not to normalise the room (irnorm, 6.1+); older ones would play
    it at another level, so the room is left out of the graph there."""
    if not _AFIR:
        import shutil
        import subprocess

        try:
            got = subprocess.run([shutil.which("ffmpeg") or "ffmpeg", "-hide_banner", "-h", "filter=afir"],
                                 capture_output=True, text=True, timeout=10).stdout

            _AFIR.append("irnorm" in got)
        except Exception:                                   # noqa: BLE001
            _AFIR.append(False)

    return _AFIR[0]


def ffmpeg_graph(s: State, rate: int, workdir: str, audio_in: str = "0:a",
                 ir_index: int = 1) -> tuple[list, str]:
    """(inputs to add after the others, -filter_complex text) running the chain on `audio_in`
    into [fx], the room's IR written as a wav in `workdir` and read as input `ir_index`.
    ([], "") when the enhancer is off. Its graph is the chain's within 1 dB (test_enhancer)."""
    if not s.on:
        return [], ""

    extra, ir_path = [], None

    if s.room != "off" and s.room_mix > 0 and afir_ok():
        ir = room_ir(s.room, rate)

        if ir is not None:
            from scipy.io import wavfile

            ir_path = os.path.join(workdir, f"room-{s.room}-{rate}.wav")

            if not os.path.exists(ir_path):
                import threading

                tmp = f"{ir_path}.{os.getpid()}-{threading.get_ident()}.part"

                wavfile.write(tmp, rate, ir.astype(np.float32))
                os.replace(tmp, ir_path)

            extra = ["-i", ir_path]

    af = ffmpeg_af(s, rate, ir_path, f"{ir_index}:a")

    return extra, f"[{audio_in}]aresample={rate},{af}[fx]"      # at the rate the IR and bands are for


def _comp_params(amount: float) -> tuple[float, float, float]:
    """(threshold dB, ratio, makeup dB) for a compressor `amount` 0..1."""
    th = -10 - 20 * amount
    ratio = 1.5 + 4.5 * amount
    makeup = -th * (1 - 1 / ratio) * 0.5

    return th, ratio, makeup


# ------------------------------------------------------------------ the chain
class _Fade:
    """A filter cascade whose coefficients can change: the old one runs on for the ramp and is
    faded out under the new, which starts from the old one's state when their shapes match.
    State is scipy's for x [n, 2] on axis 0: [sections, 2, channels]."""

    def __init__(self, ch: int = 2) -> None:
        self.ch = ch
        self.sos = None
        self.zi = None
        self.old = None                 # [sos, zi, frames of fade done, frames of fade in all]

    def set(self, sos, ramp: int) -> None:
        if sos is None and self.sos is None:
            return

        if sos is not None and self.sos is not None and sos.shape == self.sos.shape \
                and np.array_equal(sos, self.sos):
            return

        zi = None

        if sos is not None:
            zi = (self.zi.copy() if self.zi is not None and self.zi.shape[0] == len(sos)
                  else np.zeros((len(sos), 2, self.ch)))

        self.old = [self.sos, self.zi, 0, ramp] if ramp > 0 else None
        self.sos, self.zi = sos, zi

    @staticmethod
    def _run(sos, zi, x):
        from scipy import signal

        if sos is None:
            return x, zi

        return signal.sosfilt(sos, x, axis=0, zi=zi)

    def run(self, x: np.ndarray) -> np.ndarray:
        y, self.zi = self._run(self.sos, self.zi, x)

        if self.old is not None:
            sos, zi, done, total = self.old
            yo, zi = self._run(sos, zi, x)
            w = np.minimum(1.0, (done + np.arange(1, len(x) + 1)) / total)[:, None]
            y = yo * (1 - w) + y * w

            done += len(x)

            self.old = [sos, zi, done, total] if done < total else None

        return y

    def reset(self) -> None:
        if self.zi is not None:
            self.zi = np.zeros_like(self.zi)

        self.old = None


class _Glide:
    """A number that moves to a new value over RAMP, frame by frame."""

    def __init__(self, v: float) -> None:
        self.v = self.to = float(v)
        self.step = 0.0

    def set(self, v: float, ramp: int) -> None:
        self.to = float(v)

        if ramp <= 0:
            self.v = self.to

        self.step = (self.to - self.v) / max(1, ramp)

    def take(self, n: int) -> np.ndarray | float:
        if self.v == self.to:
            return self.v

        out = self.v + self.step * np.arange(1, n + 1)
        out = np.minimum(out, self.to) if self.step > 0 else np.maximum(out, self.to)
        self.v = float(out[-1])

        return out


class _Ols:
    """Uniform-partitioned overlap-save convolution of [k * size, 2] frames with `ir`
    (complex64: a room does not need more). All k partitions are worked on in the same few calls."""

    def __init__(self, ir: np.ndarray, size: int) -> None:
        P = max(1, -(-len(ir) // size))
        pad = np.zeros((P * size, 2), np.float32)
        pad[:len(ir)] = ir
        parts = pad.reshape(P, size, 2)
        H = np.fft.rfft(np.concatenate([parts, np.zeros_like(parts)], axis=1), axis=1).astype(np.complex64)
        self.H = H[::-1].copy()                         # last partition first, as the spectra lie
        self.X = np.zeros_like(H[1:])                   # the spectra of the P - 1 blocks before, oldest first
        self.prev = np.zeros((1, size, 2), np.float32)
        self.size = size

    def run(self, x: np.ndarray) -> np.ndarray:
        P, S = len(self.H), self.size
        new = np.array(x, np.float32).reshape(-1, S, 2)     # a copy: the caller reuses its buffer
        k = len(new)
        old = np.concatenate([self.prev, new[:-1]])
        self.prev = new[-1:].copy()
        X = np.concatenate([self.X, np.fft.rfft(np.concatenate([old, new], axis=1), axis=1).astype(np.complex64)])
        self.X = X[k:]
        Y = np.einsum("kfcp,pfc->kfc", np.lib.stride_tricks.sliding_window_view(X, P, axis=0), self.H)

        return np.fft.irfft(Y, n=2 * S, axis=1)[:, S:].reshape(-1, 2)


class _Room:
    """A room's impulse response, convolved in two parts: its first TAIL frames in BLOCK-frame
    partitions, the rest in TAIL-frame ones. The rest starts TAIL frames in, so a whole TAIL
    block of input can be gathered before its share is due: no latency, ~6x less work for a hall
    than BLOCK partitions all through (2026-12-13: 24.5% of a core down to ~4%)."""

    TAIL = 8 * BLOCK

    def __init__(self, ir: np.ndarray) -> None:
        T = self.TAIL
        self.head = _Ols(ir[:T], BLOCK)
        self.tail = _Ols(ir[T:], T) if len(ir) > T else None
        self.gather = np.zeros((T, 2), np.float32)       # this big block's input so far
        self.due = np.zeros((T, 2), np.float32)          # the tail's share for this big block
        self.at = 0

    def run(self, x: np.ndarray) -> np.ndarray:
        """Any whole number of BLOCKs."""
        T = self.TAIL
        y = self.head.run(x)

        if self.tail is None:
            return y

        i = 0

        while i < len(x):                                # up to the end of each big block
            n = min(len(x) - i, T - self.at)

            y[i:i + n] += self.due[self.at:self.at + n]

            self.gather[self.at:self.at + n] = x[i:i + n]

            self.at += n
            i += n
            if self.at >= T:
                self.due = self.tail.run(self.gather).astype(np.float32)
                self.at = 0

        return y


class Chain:
    """The enhancer on one output, at `rate`. process() may be given any number of frames."""

    def __init__(self, rate: int, state: State | None = None) -> None:
        self.rate = int(rate)
        self.ramp = max(1, int(RAMP * self.rate))
        self.state = State()
        self.tone = _Fade()
        self.harm_sos = None
        self.ex_sos = None
        self.harm_zi = self.ex_zi = None
        self.pre = _Glide(1.0)
        self.harm = _Glide(0.0)
        self.ex = _Glide(0.0)
        self.width = _Glide(1.0)
        self.cen = _Glide(1.0)                      # the mid above SPLIT_F
        self.wtop = _Glide(1.0)                     # the side over TOP_F
        self.wlo = _Glide(1.0)                      # the side under SPLIT_F
        self.split_sos = None                       # the crossover (LR4): (low pass, high pass)
        self.split_zi = None                        # their states: [sections, 2, (mid, side)] each
        self.split_k = _Glide(0.0)                  # 0 the plain side level .. 1 the crossover
        self.mat = [_Glide(v) for v in IDENTITY]    # balance / mono / swap, at the end
        self.top_sos = None                         # the second crossover, at TOP_F (LR4)
        self.top_zi = None
        self.fake = _Glide(0.0)                     # fake stereo's amount heard now
        self.fake_amt = 0.0
        self.fake_hp = None                         # [sos, zi]: its side's high pass
        self.fake_hist = np.zeros(0)                # the mid of lately, for the taps
        self.e_mid = self.e_side = 0.0              # the input's mid / side energy, eased
        self.mono_src = False                       # the song playing is mono
        self.xtc_m, self.xtc_s = _Fade(1), _Fade(1)  # laptop speakers: on mid, on side
        self.xtc_amt = -1.0
        self.scope = np.zeros((0, 2), np.float32)   # the last output, every 4th frame (the meter)
        self.corr = 1.0                             # left/right correlation, eased: 1 mono .. -1
        self.mix = _Glide(0.0)
        self.comp_on = False
        self.env_zi = None
        self.gain_zi = None
        self.room: _Room | None = None
        self.room_kind = "off"
        self.stages: list = []          # callables block -> block (plugin stages), set by the owner
        self.inbuf = np.zeros((0, 2))
        self.outbuf = np.zeros((BLOCK, 2))          # the BLOCK frames of delay, silent at first
        self.lim_tail = np.zeros((LOOK, 2))         # the last LOOK frames, held for the look ahead
        self.lim_req = np.ones(2 * LOOK)            # needed gains of the frames before this block
        self.lim_g = np.ones(LOOK)
        self.reduced = 0.0                          # dB the limiter took off at most, lately
        self.clipped = 0                            # blocks the limiter had to work on

        self.set_state(state or State(on=True), now=True)

    def latency(self) -> int:
        """Frames between a sample going in and coming out: the chain's own, and what the
        plugin stages running now say theirs is."""
        extra = 0

        for st in self.stages:
            try:
                if st.live():
                    extra += int(round(float(st.latency_s) * self.rate))
            except Exception:                   # noqa: BLE001
                pass

        return LATENCY + extra

    def _stages_for(self, ids: list) -> None:
        src = STAGE_SOURCE[0]

        try:
            self.stages = list(src(list(ids), self.rate)) if src is not None and ids else []
        except Exception:                       # noqa: BLE001  the sound goes on without them
            self.stages = []

    def set_state(self, s: State, now: bool = False) -> None:
        from scipy import signal

        s = State.from_dict(s.to_dict())
        ramp = 0 if now else self.ramp

        self.tone.set(tone_sos(s, self.rate), ramp)
        self.pre.set(10 ** (s.preamp / 20), ramp)
        if s.bass_harm and self.harm_sos is None:
            self.harm_sos = (signal.butter(2, 120, fs=self.rate, output="sos"),
                             signal.butter(2, [150, 600], btype="band", fs=self.rate, output="sos"))
            self.harm_zi = [np.zeros((1, 2, 2)), np.zeros((2, 2, 2))]

        self.harm.set(s.bass_harm * 0.5, ramp)
        if s.excite and self.ex_sos is None:
            self.ex_sos = signal.butter(2, 5000, btype="high", fs=self.rate, output="sos")
            self.ex_zi = np.zeros((1, 2, 2))

        self.ex.set(s.excite * 0.3, ramp)

        c, w, wl, wt = ms_gains(s)

        self.width.set(w, ramp)
        self.cen.set(c, ramp)
        self.wlo.set(wl, ramp)
        self.wtop.set(wt, ramp)
        if wt != w and self.top_sos is None:
            lp = signal.butter(2, TOP_F, fs=self.rate, output="sos")
            hp = signal.butter(2, TOP_F, btype="high", fs=self.rate, output="sos")
            self.top_sos = (np.vstack([lp, lp]), np.vstack([hp, hp]))
            self.top_zi = [np.zeros((2, 2, 2)), np.zeros((2, 2, 2))]

        self.fake_amt = s.mono_widen

        if s.mono_widen and self.fake_hp is None:
            hp = signal.butter(2, FAKE_HP, btype="high", fs=self.rate, output="sos")
            self.fake_hp = [hp, np.zeros((1, 2, 1))]

        if s.speakers != self.xtc_amt:
            got = xtc_sos(s.speakers, self.rate)

            self.xtc_m.set(got[0] if got else None, ramp * 4)
            self.xtc_s.set(got[1] if got else None, ramp * 4)

            self.xtc_amt = s.speakers

        if ms_split(s) and self.split_sos is None:
            lp = signal.butter(2, SPLIT_F, fs=self.rate, output="sos")
            hp = signal.butter(2, SPLIT_F, btype="high", fs=self.rate, output="sos")
            self.split_sos = (np.vstack([lp, lp]), np.vstack([hp, hp]))      # Linkwitz-Riley 4
            self.split_zi = [np.zeros((2, 2, 2)), np.zeros((2, 2, 2))]

        self.split_k.set(1.0 if ms_split(s) else 0.0, ramp)
        for g, v in zip(self.mat, out_matrix(s)):
            g.set(v, ramp)

        if s.comp and not self.comp_on:
            self.env_zi = np.zeros(1)
            self.gain_zi = np.zeros(1)

        self.comp_on = s.comp > 0

        if s.room != self.room_kind:
            ir = room_ir(s.room, self.rate)
            self.room = _Room(ir) if ir is not None else None
            self.room_kind = s.room
            self.mix.v = 0.0                    # a new room comes in from nothing

        self.mix.set(s.room_mix if self.room is not None else 0.0, ramp * 4)
        if getattr(self, "state", None) is None or s.plugins != self.state.plugins:
            self._stages_for(s.plugins)

        self.state = s

    def reset(self) -> None:
        """A seek or a new output: what is held is not the next sound."""
        self.tone.reset()
        for z in (self.harm_zi or []):
            z[:] = 0

        if self.ex_zi is not None:
            self.ex_zi[:] = 0

        for z in (self.split_zi or []) + (self.top_zi or []):
            z[:] = 0

        if self.fake_hp is not None:
            self.fake_hp[1][:] = 0

        self.fake_hist = np.zeros(0)

        self.xtc_m.reset()
        self.xtc_s.reset()
        if self.env_zi is not None:
            self.env_zi[:] = 0
            self.gain_zi[:] = 0

        if self.room is not None:
            self.room = _Room(room_ir(self.room_kind, self.rate))

        self.inbuf = np.zeros((0, 2))
        self.outbuf = np.zeros((BLOCK, 2))
        self.lim_tail = np.zeros((LOOK, 2))
        self.lim_req = np.ones(2 * LOOK)
        self.lim_g = np.ones(LOOK)

        for st in self.stages:
            if hasattr(st, "reset"):
                st.reset()

    def process(self, x: np.ndarray) -> np.ndarray:
        """float32 [n, 2] in, float32 [n, 2] out, LATENCY frames later.

        All whole BLOCKs of it go through in one pass. Every numpy call here lets go of Python's
        lock and waits for it again, up to ~1 ms each while the window draws the lyrics: a BLOCK
        (10.7 ms) at a time that was 0.36x real time, and half the sound was missing (2026-12-16).
        The calls are as many for 8192 frames as for 512, so give it long pieces."""
        n = len(x)

        if n == 0:
            return np.zeros((0, 2), np.float32)

        self.inbuf = np.concatenate([self.inbuf, np.asarray(x, np.float64).reshape(-1, 2)])
        k = len(self.inbuf) // BLOCK * BLOCK

        if k:
            blk, self.inbuf = self.inbuf[:k], self.inbuf[k:]
            self.outbuf = np.concatenate([self.outbuf, self._block(blk)])

        out, self.outbuf = self.outbuf[:n], self.outbuf[n:]

        return out.astype(np.float32)

    def _block(self, x: np.ndarray) -> np.ndarray:
        from scipy import signal

        B = len(x)
        pre = self.pre.take(B)
        x = x * (pre[:, None] if isinstance(pre, np.ndarray) else pre)
        x = self.tone.run(x)
        h = self.harm.take(B)

        if self.harm_sos is not None and (np.any(h) if isinstance(h, np.ndarray) else h):
            lo, self.harm_zi[0] = signal.sosfilt(self.harm_sos[0], x, axis=0, zi=self.harm_zi[0])
            rich = np.abs(lo) * 2.0                 # full-wave: the octave above, and more
            rich, self.harm_zi[1] = signal.sosfilt(self.harm_sos[1], rich, axis=0, zi=self.harm_zi[1])
            x = x + rich * (h[:, None] if isinstance(h, np.ndarray) else h)

        e = self.ex.take(B)

        if self.ex_sos is not None and (np.any(e) if isinstance(e, np.ndarray) else e):
            top, self.ex_zi = signal.sosfilt(self.ex_sos, x, axis=0, zi=self.ex_zi)
            x = x + np.tanh(top * 3.0) / 3.0 * (e[:, None] if isinstance(e, np.ndarray) else e)

        if self.comp_on:
            x = self._compress(x)

        x = self._mid_side(x, B)

        if self.room is not None:
            wet = self.room.run(x)
            m = self.mix.take(B)
            m = m[:, None] if isinstance(m, np.ndarray) else m
            x = x * (1 - m * 0.5) + wet * m

        for stage in self.stages:
            parts = []                  # a plugin gets a BLOCK at a time, whatever came in

            for i in range(0, B, BLOCK):
                p = x[i:i + BLOCK]

                try:
                    y = stage(p)

                    if y is not None and y.shape == p.shape and np.all(np.isfinite(y)):
                        p = y
                except Exception:       # a plugin's fault never stops the sound
                    pass

                parts.append(p)

            x = np.concatenate(parts)

        m = [g.take(B) for g in self.mat]

        if any(isinstance(v, np.ndarray) for v in m) or tuple(m) != IDENTITY:
            m = [v[:, None] if isinstance(v, np.ndarray) else v for v in m]
            L, R = x[:, :1], x[:, 1:]
            x = np.concatenate([L * m[0] + R * m[1], L * m[2] + R * m[3]], axis=1)

        if self.xtc_m.sos is not None or self.xtc_m.old is not None:
            mid = (x[:, :1] + x[:, 1:]) * 0.5
            side = (x[:, :1] - x[:, 1:]) * 0.5
            mid, side = self.xtc_m.run(mid), self.xtc_s.run(side)
            x = np.concatenate([mid + side, mid - side], axis=1)

        out = self._limit(x)

        self._meter(out)
        return out

    def _meter(self, y: np.ndarray) -> None:
        """For the Sound page's stereo image: the output lately (every 4th frame, the last 2048)
        and how alike the sides are. Swapped whole, so the window reads it while this writes."""
        self.scope = np.concatenate([self.scope, y[::4].astype(np.float32)])[-2048:]
        L, R = y[:, 0], y[:, 1]
        e = float(np.sqrt(np.dot(L, L) * np.dot(R, R)))

        if e > 1e-9:
            k = 1 - math.exp(-len(y) / (0.3 * self.rate))

            self.corr += (float(np.dot(L, R)) / e - self.corr) * k

    def _mid_side(self, x: np.ndarray, B: int) -> np.ndarray:
        """Width (by frequency), mono bass, the centre and fake stereo. Without the crossovers at
        work it is a plain side level (exact at 100%); with them, mid and side are split at
        SPLIT_F and TOP_F by Linkwitz-Riley crossovers (the bands add up flat, a little later in
        phase), and moving between the two is crossfaded over the ramp."""
        from scipy import signal

        w, c, wl, wt = self.width.take(B), self.cen.take(B), self.wlo.take(B), self.wtop.take(B)
        k = self.split_k.take(B)

        if self.split_sos is None and not self.fake_amt and self.fake.v == 0.0 \
                and isinstance(w, float) and w == 1.0:
            self.mono_src = False

            return x                                # nothing here at all: at once

        mid = (x[:, :1] + x[:, 1:]) * 0.5
        side = (x[:, :1] - x[:, 1:]) * 0.5
        fake = self._fake(mid, side, B)

        if self.split_sos is None and fake is None and isinstance(w, float) and w == 1.0:
            return x

        col = lambda v: v[:, None] if isinstance(v, np.ndarray) else v     # noqa: E731
        th = None

        if self.split_sos is not None:              # kept running, so it is ready to fade in
            ms = np.concatenate([mid, side], axis=1)
            lo, self.split_zi[0] = signal.sosfilt(self.split_sos[0], ms, axis=0, zi=self.split_zi[0])
            hi, self.split_zi[1] = signal.sosfilt(self.split_sos[1], ms, axis=0, zi=self.split_zi[1])
            mh = hi

            if self.top_sos is not None:
                mh, self.top_zi[0] = signal.sosfilt(self.top_sos[0], hi, axis=0, zi=self.top_zi[0])
                th, self.top_zi[1] = signal.sosfilt(self.top_sos[1], hi, axis=0, zi=self.top_zi[1])

        if isinstance(k, float) and k == 0.0:
            m2, s2 = mid, side * col(w)
        else:
            if th is None:
                m2 = lo[:, :1] + hi[:, :1] * col(c)
                s2 = lo[:, 1:] * col(wl) + hi[:, 1:] * col(w)
            else:
                m2 = lo[:, :1] + (mh[:, :1] + th[:, :1]) * col(c)
                s2 = lo[:, 1:] * col(wl) + mh[:, 1:] * col(w) + th[:, 1:] * col(wt)

            if not (isinstance(k, float) and k == 1.0):
                kk = col(k)
                m2 = mid * (1 - kk) + m2 * kk
                s2 = side * col(w) * (1 - kk) + s2 * kk

        if fake is not None:
            s2 = s2 + fake

        return np.concatenate([m2 + s2, m2 - s2], axis=1)

    def _fake(self, mid: np.ndarray, side: np.ndarray, B: int):
        """Fake stereo: while the input's side stays MONO_DB under its mid (a mono song), a side
        made of the mid's delayed copies (FAKE_TAPS) over FAKE_HP is faded in. Only the side is
        added, so the sides summed are the song as it was. None when nothing is added."""
        from scipy import signal

        if not self.fake_amt and self.fake.v == 0.0:
            self.mono_src = False

            return None

        em, es = float(np.mean(mid * mid)), float(np.mean(side * side))

        if em > 1e-7:                               # not silence: the level says something
            a = 1 - math.exp(-B / (1.5 * self.rate))

            self.e_mid += (em - self.e_mid) * a
            self.e_side += (es - self.e_side) * a
            if es > em * 10 ** ((MONO_DB + 10) / 10):   # stereo now (a gapless next song): at once
                self.e_side = max(self.e_side, es)

            self.mono_src = self.e_side < self.e_mid * 10 ** (MONO_DB / 10)

        want = 0.5 * self.fake_amt if self.mono_src else 0.0

        if want != self.fake.to:                    # only on a change: else the glide never lands
            self.fake.set(want, int(0.5 * self.rate))

        g = self.fake.take(B)
        most = int(max(t for t, _g in FAKE_TAPS) * self.rate) + 1
        hist = np.concatenate([self.fake_hist, mid[:, 0]])

        if len(hist) < most + B:
            hist = np.concatenate([np.zeros(most + B - len(hist)), hist])

        self.fake_hist = hist[-most:]
        made = np.zeros(B)

        for t, tg in FAKE_TAPS:
            d = int(t * self.rate)

            made += tg * hist[len(hist) - B - d: len(hist) - d]

        made, self.fake_hp[1] = signal.sosfilt(self.fake_hp[0], made[:, None], axis=0, zi=self.fake_hp[1])

        if isinstance(g, float) and g == 0.0:
            return None

        return made * (g[:, None] if isinstance(g, np.ndarray) else g)

    def _compress(self, x: np.ndarray) -> np.ndarray:
        """RMS over ~50 ms, both sides together; the gain eased over ~120 ms."""
        from scipy import signal

        th, ratio, mk = _comp_params(self.state.comp)
        a = math.exp(-1 / (0.05 * self.rate))
        ms, self.env_zi = signal.lfilter([1 - a], [1, -a], np.mean(x * x, axis=1), zi=self.env_zi)
        lvl = 10 * np.log10(np.maximum(ms, 1e-12))
        over = np.maximum(lvl - th, 0.0)
        gr = -over * (1 - 1 / ratio)
        b = math.exp(-1 / (0.12 * self.rate))
        gr, self.gain_zi = signal.lfilter([1 - b], [1, -b], gr, zi=self.gain_zi)

        return x * (10 ** ((gr + mk) / 20))[:, None]

    def _limit(self, x: np.ndarray) -> np.ndarray:
        """Look-ahead limiter: the least gain any of the next LOOK frames needs, then averaged
        over LOOK frames, so the gain is down by the time the peak arrives and never over it."""
        from scipy.ndimage import minimum_filter1d

        B, L = len(x), LOOK
        peak = np.max(np.abs(x), axis=1)
        req = np.minimum(1.0, CEILING / np.maximum(peak, 1e-12))

        if req.min() >= 1.0 and self.lim_req.min() >= 1.0 and self.lim_g.min() >= 1.0:
            out = np.concatenate([self.lim_tail, x])[:B]       # at rest: delayed, untouched
            self.lim_tail = x[B - L:]
            self.lim_req = np.ones(2 * L)

            return out

        allreq = np.concatenate([self.lim_req, req])           # 2L before, B now
        # forward min over [i, i+L] for every frame from L before this block to L before its end
        fwd = minimum_filter1d(allreq, size=L + 1, origin=-(L // 2), mode="nearest")
        # the frames written now are the ones from L before this block: indices L .. L+B-1 in allreq
        g_in = np.concatenate([self.lim_g, fwd[L:L + B]])      # L earlier ones for the average
        c = np.cumsum(np.concatenate([[0.0], g_in]))
        g = (c[L + 1:] - c[1:B + 1]) / L                       # mean of the L+... frames ending here
        src = np.concatenate([self.lim_tail, x])[:B]
        out = src * g[:, None]
        self.lim_tail = x[B - L:]
        self.lim_req = allreq[-2 * L:]
        self.lim_g = fwd[L:L + B][-L:]
        lo = float(g.min())

        if lo < 0.999:
            self.clipped += 1

            self.reduced = max(self.reduced * 0.9, -20 * math.log10(max(lo, 1e-6)))

        return np.clip(out, -1.0, 1.0)
