"""What the audio itself says about where the singing is: activity from frame
energy of the separated vocal, onsets from spectral flux, notes from pitch,
all on the 20 ms grid (audio.FRAME). numpy alone: torch is for separating."""

from __future__ import annotations

import numpy as np

from . import audio

# Below this many dB under the loudest frame, treat a frame as silence. A sung
# note and the room tone after it differ by far more than this; the value only
# has to sit in the gap.
FLOOR = -38.0
SOFT = 8.0            # dB over which "silent" fades into "singing"


def _to_frames(fine, frames: int | None = None):
    """A 10 ms series reduced to the 20 ms grid, by pairs."""
    fine = np.asarray(fine, dtype=np.float32)
    n = fine.shape[0] - (fine.shape[0] % audio.STRIDE)
    out = fine[:n].reshape(-1, audio.STRIDE).mean(axis=1, dtype=np.float32)

    if frames is None:
        return out

    if out.shape[0] < frames:                      # pad with the last value
        tail = (np.repeat(out[-1:], frames - out.shape[0]) if out.size
                else np.zeros(frames - out.shape[0], dtype=np.float32))

        return np.concatenate([out, tail])

    return out[:frames]


def activity(wave, frames: int | None = None):
    """Per frame, 0 where nothing is being sung and 1 where something is.

    Relative to the song's own loudest frame, not an absolute level, because
    two copies of the same song can differ by 10 dB of mastering and neither
    is wrong.
    """
    db = np.asarray(audio.loudness(wave), dtype=np.float32)

    if not db.size:
        return np.zeros(frames or 0, dtype=np.float32)

    quiet = db.max() + np.float32(FLOOR)
    # A soft edge, not a threshold: a hard gate would put a cliff in the
    # emissions at a frame chosen by a hair of level, and the path would take
    # the cliff seriously.
    x = (db - quiet) / np.float32(SOFT)

    return _to_frames(1.0 / (1.0 + np.exp(-x)), frames)


def onsets(wave, frames: int | None = None, device: str = "cpu", mel=None):
    """Per frame, how much the spectrum jumped -- 0..1, peaks at attacks.

    `mel` is `audio.mel(wave)` if the caller has it already, which it usually
    does: it was worked out a second time here for nothing.
    """
    if mel is None:
        mel = audio.mel(wave, device)

    mel = np.asarray(mel, dtype=np.float32)              # (fine frames, 80)

    if mel.shape[0] < 2:
        return np.zeros(frames or 0, dtype=np.float32)

    # Half-wave rectified: an attack is energy ARRIVING. Energy leaving is the
    # end of a note and belongs to the boundary head's other channel.
    flux = np.maximum(mel[1:] - mel[:-1], 0).sum(axis=1, dtype=np.float32)
    flux = np.concatenate([flux[:1], flux])
    top = max(float(np.quantile(flux, 0.99)), 1e-6)

    return _to_frames(np.clip(flux / np.float32(top), 0, 1), frames)


# ---------------------------------------------------------------- the notes
# A chopped vocal has no attacks but steps in pitch, so note onsets (YIN, via
# FFT autocorrelation) mark it.
PITCH_MIN = 70.0      # Hz. Below a bass voice; a bass line is not in the stem.
PITCH_MAX = 1200.0    # and above a whistle register or a pitched-up chop
PITCH_WIN = 1024      # 64 ms: two periods of the lowest pitch, and no more
# How periodic a frame has to be to be called a pitch at all. YIN's own
# threshold: the cumulative mean normalised difference at the chosen lag,
# where 0 is a perfect period and 1 is noise.
PITCH_APERIODIC = 0.20
# How far the pitch has to move to count as a new note, and over how long a
# window either side it is measured. A semitone is 100 cents; this is a bit
# over half of one, which is wider than vibrato (±30 c) and narrower than any
# interval anybody sings.
NOTE_STEP = 80.0
NOTE_WINDOW = 8       # frames of 10 ms either side
# How far past the threshold crossing to look for the bottom of the dip. The
# dip is a few samples wide at any pitch this reads, and stopping the walk
# keeps it from falling into the next one, an octave down.
DIP_REACH = 24


# How many 10 ms frames are worked on at once. Every step of the pitch is
# per frame, so this changes what is held in memory and nothing about the
# answer: a four-minute song is 24,000 frames, and one FFT matrix of them is
# 197MB -- six of those were alive at the peak, over a gigabyte, and a ten
# minute song three times that.
PITCH_ROWS = 1024


def pitch(wave, hop: int = audio.HOP):
    """f0 per 10 ms frame in Hz by YIN (the first lag under PITCH_APERIODIC),
    NaN where the frame is not periodic."""
    wave = np.asarray(wave, dtype=np.float32)

    if wave.ndim > 1:
        wave = wave.mean(axis=0)

    win = PITCH_WIN

    if wave.shape[0] < win + hop:
        return np.full((max(1, wave.shape[0] // hop),), np.nan, dtype=np.float32)

    frames = np.lib.stride_tricks.sliding_window_view(wave, win)[::hop]   # a view
    half = win // 2
    lo = max(2, int(audio.RATE / PITCH_MAX))
    hi = min(half - 1, int(audio.RATE / PITCH_MIN))

    if hi <= lo:
        return np.full((frames.shape[0],), np.nan, dtype=np.float32)

    return np.concatenate([_yin(frames[a:a + PITCH_ROWS], half, lo, hi)
                           for a in range(0, frames.shape[0], PITCH_ROWS)])


def _yin(frames, half: int, lo: int, hi: int):
    """`pitch` for some of the frames -- see there."""
    f32 = np.float32
    win = frames.shape[1]
    frames = (frames - frames.mean(axis=1, keepdims=True, dtype=f32)).astype(f32)
    # r(tau) for every lag through the FFT, correlating the analysis window
    # with the whole frame so the energy terms match.
    size = 1 << (2 * win - 1).bit_length()
    full = np.fft.rfft(frames, size, axis=1)
    head = np.fft.rfft(frames[:, :half], size, axis=1)
    acf = np.fft.irfft(full * head.conj(), size, axis=1)[:, :half + 1].astype(f32)

    del full, head

    # the energy of the window and of the same window shifted by tau
    sq = frames ** 2
    cum = np.concatenate([np.zeros((frames.shape[0], 1), f32),
                          np.cumsum(sq, axis=1, dtype=f32)], axis=1)
    first = cum[:, half:half + 1] - cum[:, :1]            # x[0:half]
    taus = np.arange(half + 1)
    shifted = cum[:, taus + half] - cum[:, taus]          # x[tau:tau+half]
    diff = np.maximum(first + shifted - 2 * acf, f32(0.0))
    # cumulative mean normalisation: d(tau) against the mean of d(1..tau)
    run = np.cumsum(diff[:, 1:], axis=1, dtype=f32)
    means = run / np.arange(1, half + 1, dtype=f32)
    cmnd = np.ones_like(diff)
    cmnd[:, 1:] = diff[:, 1:] / np.maximum(means, f32(1e-12))
    band = cmnd[:, lo:hi + 1]
    under = band < PITCH_APERIODIC
    # The FIRST lag under the threshold, not the best one: the best is as
    # likely to be an octave down, where the signal also repeats.
    idx = np.where(under.any(axis=1), under.argmax(axis=1), band.argmin(axis=1))
    # ...then down to the bottom of that dip. The threshold is crossed on the
    # way INTO the dip, a few samples before the period itself, and stopping
    # at the crossing reads every pitch about 5% sharp -- 98 Hz as 103.
    walk = np.minimum(idx[:, None] + np.arange(DIP_REACH), band.shape[1] - 1)
    vals = np.take_along_axis(band, walk, axis=1)
    rising = np.zeros(vals.shape, dtype=bool)
    rising[:, 1:] = vals[:, 1:] > vals[:, :-1]
    after = np.maximum.accumulate(rising, axis=1)
    vals = np.where(after, np.inf, vals)
    idx = np.take_along_axis(walk, vals.argmin(axis=1)[:, None], axis=1)[:, 0]
    best = band[np.arange(band.shape[0]), idx]
    lag = (idx + lo).astype(f32)
    # parabolic interpolation around the dip, for a period between samples
    rows = np.arange(frames.shape[0])
    li = np.clip(idx + lo, 1, half - 1)
    y0 = cmnd[rows, li - 1]
    y1 = cmnd[rows, li]
    y2 = cmnd[rows, li + 1]
    denom = y0 - 2 * y1 + y2

    with np.errstate(divide="ignore", invalid="ignore"):
        shift = np.where(np.abs(denom) > 1e-12, f32(0.5) * (y0 - y2) / denom, f32(0.0))

    lag = lag + np.clip(shift, -1.0, 1.0).astype(f32)
    f0 = (f32(audio.RATE) / np.maximum(lag, f32(1e-6))).astype(f32)
    ok = (best < PITCH_APERIODIC) & (f0 >= PITCH_MIN) & (f0 <= PITCH_MAX)

    return np.where(ok, f0, f32(np.nan)).astype(f32)


# Two note onsets closer together than this are the same one: a chop spliced
# onto the one before it steps in pitch AND leaves a frame or two unvoiced at
# the join, and both of those are the same chop starting. It is also about the
# shortest a sung syllable gets, so nothing real is lost by merging.
NOTE_LEAST = 0.05


def notes(f0, floor: float = NOTE_STEP, window: int = NOTE_WINDOW,
          hop_secs: float = audio.HOP / audio.RATE,
          least: float = NOTE_LEAST) -> list[float]:
    """The times a new note starts, in seconds: a pitch step over `floor` cents
    (medians either side) or voicing resuming after a gap."""
    f0 = np.asarray(f0, dtype=np.float32)
    n = int(f0.shape[0])

    if n < window * 2 + 2:
        return []

    good = np.isfinite(f0)

    if int(good.sum()) < window:
        return []

    with np.errstate(invalid="ignore"):
        cents = np.float32(1200.0) * np.log2(np.maximum(f0, np.float32(1e-6))
                                             / np.float32(55.0))

    # The last known pitch is carried across an unvoiced gap rather than the
    # gap being left as a hole: a hole reads as a step at both of its edges,
    # so every breath would have arrived as two notes.
    held = np.where(good, cents, np.float32(0.0)).astype(np.float32)
    keep = np.maximum.accumulate(np.where(good, np.arange(n), 0))
    filled = held[keep]
    before = np.pad(filled, (window, 0), mode="edge")
    after = np.pad(filled, (0, window), mode="edge")
    # torch's median: the lower of the two middles for an even window
    mid = (window - 1) // 2
    left = np.sort(np.lib.stride_tricks.sliding_window_view(before, window)[:n], axis=1)[:, mid]
    right = np.sort(np.lib.stride_tricks.sliding_window_view(after, window)[:n], axis=1)[:, mid]
    step = np.where(good, np.abs(right - left), np.float32(0.0)).tolist()
    voiced = good.tolist()
    # A step measured between two medians does not peak on one frame: it is
    # flat for about `window` frames either side of the join, because that is
    # how long both windows straddle it. Taking every frame at the top gives
    # one note per frame of the plateau, and taking the first gives one half a
    # window early -- so the run is found and its middle is the onset.
    half = max(1, window // 2)
    peaks: list[int] = []

    for i in range(1, n - 1):
        if step[i] < floor:
            continue

        lo, hi = max(0, i - half), min(n, i + half + 1)

        if step[i] >= max(step[lo:hi]):
            peaks.append(i)

    out: list[float] = []
    run: list[int] = []

    for i in peaks + [10 ** 9]:
        if run and i - run[-1] > window:
            out.append(sum(run) / len(run) * hop_secs)

            run = []

        if i < 10 ** 9:
            run.append(i)

    for i in range(1, n):
        if voiced[i] and not voiced[i - 1]:
            out.append(i * hop_secs)

    kept: list[float] = []

    for t in sorted(set(round(t, 3) for t in out)):
        if not kept or t - kept[-1] >= least:
            kept.append(t)

    return kept


PEAK = 0.25           # how strong a flux peak must be to count as an attack


def attacks(onset, floor: float = PEAK) -> list[float]:
    """The times of the sung attacks in an onset track, in seconds."""
    if onset is None or not len(onset):
        return []

    out = []

    for i in range(len(onset)):
        if onset[i] < floor:
            continue

        lo, hi = max(0, i - 2), min(len(onset), i + 3)

        if onset[i] >= float(onset[lo:hi].max()):
            out.append(i * audio.FRAME)

    return out
