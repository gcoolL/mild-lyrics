"""How far Spotify's copy of a song sits from a local file: Spotify's own
analysis of the track it is playing (segments, through Spicetify on the debug
port) lined up against the file's onsets and loudness. Nothing is played.
No Qt here. Notes: docs/notes/editor/spotify_match.md."""
from __future__ import annotations

import json
import sys
import pathlib

_HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (_HERE.parent / "mild-lyrics", _HERE.parent)
                if str(p) not in sys.path]

SR = 16000
HOP = 80                # 5 ms a row: FPS rows a second
N = 512                 # 32 ms frames
FPS = SR / HOP
REACH = 60.0            # seconds either way looked at
SIGMA = 0.010           # onsets drawn as Gaussians this wide (s)
FINE = 0.25             # the onset peak is looked for this near the overall one (s)
RIVAL = 0.30            # a rival peak is one at least this far from the winner (s)
SURE_RATIO = 1.25       # the winner over that rival
WIN = 20.0              # stretches checked on their own: this long...
STEP = 10.0             # ...every this often
WIN_REACH = 1.0         # ...each looked for this near the overall answer (s)
AGREE = 0.030           # a stretch within this of the answer agrees with it...
ALIKE = 0.25            # ...and its onsets correlate this well there (same song 0.37-0.82, others to 0.38)
SURE_SHARE = 0.6        # sure: this share of the stretches agree...
EDIT_SHARE = 0.4        # not sure, but this share of the whole file fits: the copies differ inside (an edit)
COVER = 0.5             # sure only where Spotify's copy, so placed, covers this share of the file
DRIFT = 10.0            # ms a minute the answer moves along the song: a different speed...
LINE = 0.015            # ...where the stretches sit this near a straight line (s, median)
BIAS = 0.0              # what this reads on identical copies (measured; see notes)
SPEEDS = 0.02           # not sure as it is: speeds this far either side of 1 are tried...
SPEED_STEP = 0.0005     # ...this far apart (loudness smears 0.05% x a song well under its 3 s detrend)
SPEED_FAR = 0.5         # ...and round the two lengths' ratio, where that is past SPEEDS but within this
SETTLE = 2e-5           # warp refined until what is left runs under this (1.2 ms a minute)
WAIT_MS = 15000

# The current track (or `uri`), its names and its analysis' segments, in one ask.
JS = """(async () => {
  const S = window.Spicetify;
  if (!S || !S.getAudioData) return {err: "spicetify"};
  const d = S.Player && S.Player.data, it = d && (d.item || d.track);
  const uri = %s || (it && it.uri) || "";
  if (!uri.startsWith("spotify:track:")) return {err: "track", uri};
  const mine = !!it && it.uri === uri, md = (mine && it.metadata) || {};
  const names = (mine && (it.artists || []).map(a => a && a.name).filter(Boolean)) || [];
  const card = {uri, now: (it && it.uri) || "", name: (mine && it.name) || md.title || "",
                artist: names.join(", ") || md.artist_name || ""};
  const a = await Promise.race([S.getAudioData(uri).catch(() => null),
                                new Promise(r => setTimeout(() => r(null), %d))]);
  if (!a || !a.segments || !a.segments.length) return Object.assign(card, {err: "analysis"});
  return Object.assign(card, {dur: a.track.duration,
    segs: a.segments.map(s => [s.start, s.loudness_start, s.loudness_max_time,
                               s.loudness_max, s.loudness_end || 0])});
})()"""

WHY = {
    "spicetify": "Spicetify isn't loaded in Spotify, so its analysis can't be had",
    "track": "Spotify isn't playing a song (a podcast, an ad, or nothing)",
    "analysis": "Spotify gave no analysis for this track",
}


def spotify_track(port: int = 9222, uri: str = "") -> dict:
    """The analysis of what Spotify is playing (or `uri`): {uri, now, name,
    artist, dur, segs}. Raises with a reason anyone can read."""
    import spotify_dom as SD
    try:
        cdp = SD.connect(port)
    except SystemExit as e:
        raise ConnectionError("Spotify's debug port isn't answering — is "
                              "Spotify open (started by Mild Lyrics)?") from e
    except OSError as e:
        raise ConnectionError(f"Spotify's debug port {port} isn't answering "
                              f"({e.__class__.__name__}) — is Spotify open?") from e
    try:
        got = cdp.evaluate(JS % (json.dumps(uri or None), WAIT_MS))
    finally:
        cdp.close()
    if not isinstance(got, dict):
        raise RuntimeError("Spotify's page gave no answer")
    if got.get("err"):
        raise RuntimeError(WHY.get(got["err"], got["err"]))
    # a bogus uri quietly gets the CURRENT track's: only a duration says so
    return got


# ---------------------------------------------------------------- signals
def _smooth(a, sigma_rows: float):
    import numpy as np
    r = int(max(1, round(sigma_rows * 4)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_rows) ** 2)
    return np.convolve(a, (k / k.sum()).astype(np.float32), mode="same")


def _detrend(a, seconds: float):
    """Less its own moving average over `seconds`, so a fade or a loud chorus
    does not outweigh the detail."""
    import numpy as np
    n = int(seconds * FPS) | 1
    c = np.cumsum(np.concatenate([[0.0], a.astype(np.float64)]))
    h = n // 2
    i = np.arange(len(a))
    lo = np.clip(i - h, 0, len(a))
    hi = np.clip(i + h + 1, 0, len(a))
    return (a - (c[hi] - c[lo]) / np.maximum(hi - lo, 1)).astype(np.float32)


def spotify_rows(segs: list, dur: float) -> dict:
    """Spotify's segments as rows at FPS: `onset` (each start, weighted by
    its attack in dB) and `loud` (the dB envelope the segments describe)."""
    import numpy as np
    n = int((dur + 1.0) * FPS)
    onset = np.zeros(n, np.float32)
    kt, kv = [], []
    for k, (start, l0, tmax, lmax, lend) in enumerate(segs):
        start, l0, lmax = float(start), float(l0 or -60), float(lmax or -60)
        at = start * FPS
        i = int(at)
        if 0 <= i < n - 1:
            w = max(0.0, lmax - l0) + 1.0
            f = at - i
            onset[i] += w * (1.0 - f)
            onset[i + 1] += w * f
        kt += [start, start + max(0.0, float(tmax or 0))]
        kv += [l0, lmax]
    if segs:
        last = segs[-1]
        kt.append(float(last[0]) + max(float(last[2] or 0), 0.0) + 0.05)
        kv.append(float(last[4] or -60) or -60.0)
    t = np.arange(n) / FPS
    loud = np.interp(t, np.asarray(kt), np.maximum(np.asarray(kv), -60.0)).astype(np.float32)
    return {"onset": _smooth(onset, SIGMA * FPS), "loud": _detrend(loud, 3.0),
            "dur": float(dur)}


def local_rows(x) -> dict:
    """Mono samples at SR as the same two rows: spectral flux (log
    magnitude, rises only) and the frame's level in dB. A row stands for its
    frame's centre."""
    import numpy as np
    x = np.asarray(x, np.float32)
    pad = np.concatenate([np.zeros(N // 2, np.float32), x, np.zeros(N, np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(pad, N)[::HOP]
    win = np.hanning(N).astype(np.float32)
    n = len(frames)
    flux = np.zeros(n, np.float32)
    loud = np.empty(n, np.float32)
    prev = None
    for a in range(0, n, 2048):
        spec = np.abs(np.fft.rfft(frames[a:a + 2048] * win, axis=1)).astype(np.float32)
        power = (spec ** 2).mean(axis=1)
        loud[a:a + len(spec)] = 10.0 * np.log10(power + 1e-10)
        lg = np.log1p(1000.0 * spec)
        first = lg[:1] if prev is None else prev[None]
        flux[a:a + len(lg)] = np.maximum(np.diff(lg, axis=0, prepend=first), 0.0).sum(axis=1)
        prev = lg[-1]
    loud = np.maximum(loud, loud.max() - 60.0)
    return {"onset": _smooth(flux, SIGMA * FPS), "loud": _detrend(loud, 3.0)}


# ---------------------------------------------------------------- matching
def _xcorr(a, b, reach: int):
    """c[d] = sum a[t] b[t + d] for d in [-reach, reach], each lag's sum over
    the rows both have, scaled up to the shorter length (a lag that only
    overlaps half the song is not half as likely)."""
    import numpy as np
    a = (a - a.mean()) / (a.std() + 1e-9)
    b = (b - b.mean()) / (b.std() + 1e-9)
    m = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    c = np.fft.irfft(np.conj(np.fft.rfft(a, m)) * np.fft.rfft(b, m), m)
    lags = np.arange(-reach, reach + 1)
    got = c[lags % m]
    over = np.minimum(len(a), np.minimum(len(b) - lags, len(a) + lags)).clip(1)
    return lags, got / over


def _z(c):
    return (c - c.mean()) / (c.std() + 1e-9)


def _vertex(c, i: int) -> float:
    """The peak at i, to a fraction of a row (a parabola through three)."""
    if 0 < i < len(c) - 1:
        a, b, d = c[i - 1], c[i], c[i + 1]
        den = a - 2 * b + d
        if den < 0:
            return i + max(-0.5, min(0.5, 0.5 * (a - d) / den))
    return float(i)


def _window(lo_rows: dict, sp: dict, a: int, b: int, centre: int, reach: int):
    """The best lag of local rows [a, b) against Spotify's within `reach` of
    `centre`, or None where Spotify's copy does not cover it: (lag in rows,
    the onsets' correlation there, -1..1)."""
    import numpy as np
    lo, hi = a + centre - reach, b + centre + reach
    if lo < 0 or hi > len(sp["onset"]):
        return None
    best = onset = None
    for key, wgt in (("onset", 1.0), ("loud", 0.5)):
        x = lo_rows[key][a:b]
        y = sp[key][lo:hi].astype(np.float64)
        if x.std() < 1e-6 or y.std() < 1e-6:
            return None
        x = (x - x.mean()) / x.std()
        c = np.correlate(y, x, mode="valid")[: 2 * reach + 1] / len(x)
        y1 = np.cumsum(np.concatenate([[0.0], y]))
        y2 = np.cumsum(np.concatenate([[0.0], y * y]))
        k = np.arange(len(c))
        mu = (y1[k + len(x)] - y1[k]) / len(x)
        c = c / np.sqrt(np.maximum((y2[k + len(x)] - y2[k]) / len(x) - mu * mu, 1e-12))
        if key == "onset":
            onset = c
        best = c * wgt if best is None else best + c * wgt
    i = int(np.argmax(best))
    return _vertex(best, i) - reach + centre, float(onset[i])


def _scaled(rows: dict, scale: float) -> dict:
    """The file's rows on a timeline `scale` times as long (as if played at
    1/scale speed): row u of it is row u/scale of the file."""
    import numpy as np
    n = len(rows["onset"])
    src = np.arange(int(n * scale)) / scale
    have = np.arange(n)
    return {k: np.interp(src, have, rows[k]).astype(np.float32) for k in ("onset", "loud")}


def _speed_search(local: dict, sp: dict, reach: int) -> float:
    """The speed (as a scale of the file's timeline) whose loudness lines up
    best with Spotify's: near 1, and near the two lengths' ratio."""
    import numpy as np
    k = int(round(SPEEDS / SPEED_STEP))
    tries = list(1.0 + SPEED_STEP * np.arange(-k, k + 1))
    ratio = sp.get("dur", 0.0) / max(1e-9, len(local["onset"]) / FPS)
    if SPEEDS < abs(ratio - 1.0) <= SPEED_FAR:
        tries += list(ratio * (1.0 + SPEED_STEP * np.arange(-k, k + 1)))
    best, at = -np.inf, 1.0
    for scale in tries:
        _, c = _xcorr(_scaled(local, scale)["loud"], sp["loud"], reach)
        if c.max() > best:
            best, at = float(c.max()), float(scale)
    return at


def match(local: dict, sp: dict, reach_s: float = REACH) -> dict:
    """Seconds to ADD to times on the local file to put them on Spotify's
    copy, and how far to trust it: {delta, sure, why, ratio, stretches,
    agree, drift_ms_min, alike, warp}. `why`: "sure", "edit" (most of it
    fits, not all), "speed" (the two run at different speeds) or "unlike".
    `warp` (with "speed"): {scale, at, ...}, Spotify's time = scale x the
    file's + at, checked stretch by stretch like a shift."""
    got = _once(local, sp, reach_s)
    slope = got.pop("_slope")
    if got["why"] == "sure" and abs(slope) * 60000.0 < DRIFT:
        return dict(got, warp=None)
    scale = (1.0 + slope) if slope else _speed_search(local, sp, int(reach_s * FPS))
    seen = None
    for _ in range(5):
        if abs(scale - 1.0) * 60000.0 < DRIFT:
            break
        seen = _once(_scaled(local, scale), sp, reach_s)
        left = seen.pop("_slope")
        if abs(left) < SETTLE:
            break
        scale *= 1.0 + left
    if (seen is None or seen["why"] != "sure"
            or abs(scale - 1.0) * 60000.0 < DRIFT):
        return dict(got, warp=None)
    warp = {"scale": round(scale, 6), "at": seen["delta"],
            **{k: seen[k] for k in ("ratio", "stretches", "agree", "spread_ms", "alike")}}
    return dict(got, why="speed", sure=False,
                drift_ms_min=round((scale - 1.0) * 60000.0, 1), warp=warp)


def _once(local: dict, sp: dict, reach_s: float = REACH) -> dict:
    """match() for one timeline: the best shift alone, and `_slope`, how fast
    the stretches' shift grows along the song where they sit on a clean line
    (0 where they do not)."""
    import numpy as np
    reach = int(reach_s * FPS)
    lags, c1 = _xcorr(local["onset"], sp["onset"], reach)
    _, c2 = _xcorr(local["loud"], sp["loud"], reach)
    both = _z(c1) + _z(c2)
    i = int(np.argmax(both))
    near = np.abs(lags - lags[i]) <= int(FINE * FPS)
    j = int(np.argmax(np.where(near, c1, -np.inf)))     # the onsets place it finely
    lag = (_vertex(c1, j) + lags[0]) / FPS
    far = np.abs(lags - lags[i]) > int(RIVAL * FPS)
    rival = float(both[far].max()) if far.any() else 0.0
    ratio = float(both[i] / rival) if rival > 0 else 99.0
    # each stretch of the file on its own, near the overall answer
    win, step, wr = int(WIN * FPS), int(STEP * FPS), int(WIN_REACH * FPS)
    wins = []
    n = len(local["onset"])
    starts = range(0, max(1, n - win + 1), step)
    for a in starts:
        got = _window(local, sp, a, min(n, a + win), int(round(lag * FPS)), wr)
        if got is not None:
            wins.append(((a + win / 2) / FPS, got[0] / FPS, got[1]))
    fits = [w for w in wins if abs(w[1] - lag) <= AGREE and w[2] >= ALIKE]
    # a different speed: the stretches near the answer on a clean straight line
    drift = slope = 0.0
    near = [w for w in wins if abs(w[1] - lag) <= 0.2 and w[2] >= ALIKE]
    if len(near) >= 4:
        t = np.array([w[0] for w in near])
        d = np.array([w[1] for w in near])
        fit, at = np.polyfit(t, d, 1)
        if float(np.median(np.abs(d - (fit * t + at)))) <= LINE:
            slope = float(fit)
            drift = slope * 60000.0
    share = len(fits) / len(wins) if wins else 0.0
    whole = len(fits) / max(1, len(starts))
    if (ratio >= SURE_RATIO and len(fits) >= 2 and share >= SURE_SHARE
            and len(wins) >= COVER * len(starts)):
        why = "sure"
    elif abs(drift) >= DRIFT and len(near) >= SURE_SHARE * len(wins):
        why = "speed"
    elif whole >= EDIT_SHARE:
        why = "edit"
    else:
        why = "unlike"
    return {"delta": round(float(lag) - BIAS, 3), "sure": why == "sure", "why": why,
            "ratio": round(ratio, 2), "stretches": len(wins), "agree": len(fits),
            "drift_ms_min": round(drift, 1),
            "alike": round(float(np.median([w[2] for w in wins])), 2) if wins else 0.0,
            "spread_ms": round(1000 * float(np.median([abs(w[1] - lag) for w in fits])), 1)
            if fits else None,
            "fits": (round(fits[0][0] - WIN / 2, 1), round(fits[-1][0] + WIN / 2, 1))
            if fits else None,
            "each": [(round(t, 1), round(d - BIAS, 4), round(sc, 2)) for t, d, sc in wins],
            "_slope": slope}


def measure(path: str, track: dict) -> dict:
    """match() of the file at `path` against Spotify's `track` (spotify_track's
    answer), with both lengths; {} when the file cannot be read."""
    import audio_analysis as AA
    x = AA.decode(path, SR)
    if x is None or len(x) < SR * 4:
        return {}
    got = match(local_rows(x), spotify_rows(track["segs"], float(track["dur"])))
    got.update(local_len=round(len(x) / SR, 3), spotify_len=round(float(track["dur"]), 3))
    return got
