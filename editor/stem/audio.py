"""Sound into what the vocal view reads, and back into seconds: 16 kHz mono, 80
log-mel bands every 10 ms, a vocal-map frame of 20 ms. Changing these
invalidates every kept map."""

from __future__ import annotations

RATE = 16000
N_MELS = 80
N_FFT = 400          # 25 ms
HOP = 160            # 10 ms
STRIDE = 2           # frames the model folds together
FRAME = HOP * STRIDE / RATE   # 0.02 s -- the resolution of every answer


def mel(wave, device: str = "cpu"):
    """(frames, 80) log-mel for a mono 16 kHz waveform, normalised per clip.
    numpy: the vocal view needs torch only to separate (`device` is unused)."""
    import numpy as np
    from . import dsp

    wave = np.asarray(wave, dtype=np.float32)

    if wave.ndim > 1:
        wave = wave.mean(axis=0)

    spec = dsp.mel_power_np(wave, RATE, N_FFT, HOP, N_MELS, 40.0, 7600.0)
    spec = np.log(spec + np.float32(1e-6))

    return ((spec - spec.mean()) / (spec.std() + 1e-5)).astype(np.float32)


def seconds(frame: int | float) -> float:
    """A model frame index as a time in seconds."""
    return float(frame) * FRAME


def frames(secs: float) -> int:
    """A time in seconds as a model frame index."""
    return int(round(float(secs) / FRAME))


def read(path: str):
    """(wave, rate) for a file on disk, as a (channels, samples) float32 array."""
    import numpy as np

    try:
        import soundfile

        data, sr = soundfile.read(str(path), dtype="float32", always_2d=True)

        return np.ascontiguousarray(data.T), int(sr)
    except Exception:
        pass

    import os
    import tempfile

    import noconsole

    # What soundfile cannot open (m4a, so every fetched YouTube song). Its own rate and both
    # channels since 12-16: this was 16 kHz mono, and demucs separated that. Float, as AAC
    # decodes past full scale and 16-bit would clip it.
    fd, tmp = tempfile.mkstemp(prefix="sync-read-", suffix=".wav")

    os.close(fd)
    try:
        noconsole.run(["ffmpeg", "-nostdin", "-v", "quiet", "-y", "-i", str(path), "-vn",
                       "-ac", "2", "-c:a", "pcm_f32le", tmp], check=True)

        import soundfile

        data, sr = soundfile.read(tmp, dtype="float32", always_2d=True)

        return np.ascontiguousarray(data.T), int(sr)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def mono16k(wave, rate: int):
    """`wave` downmixed to one channel at 16 kHz."""
    import numpy as np
    from . import dsp

    wave = np.asarray(wave, dtype=np.float32)

    if wave.ndim > 1 and wave.shape[0] > 1:
        wave = wave.mean(axis=0, keepdims=True)

    if rate != RATE:
        wave = dsp.resample_np(wave, rate, RATE)

    return wave.reshape(-1)


def loudness(wave, hop: int = HOP):
    """Frame energy in dB, for the offset work. Model-free on purpose."""
    import numpy as np

    wave = np.asarray(wave, dtype=np.float32)
    n = wave.shape[-1] // hop

    if n < 1:
        return np.zeros(1, dtype=np.float32)

    trimmed = wave[: n * hop].reshape(n, hop)

    return (10.0 * np.log10((trimmed ** 2).mean(axis=1) + 1e-10)).astype(np.float32)
