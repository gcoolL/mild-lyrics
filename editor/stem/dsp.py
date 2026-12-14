"""torchaudio's resample and mel spectrogram, op for op, in torch alone.

They are all the vocal view used torchaudio for. torchaudio stopped following
torch's version numbers after 2.11 (there is no torchaudio 2.15 for a torch
2.15), so asking for a matching pair turned working installs away -- a distro's
own torchaudio, built against its own torch, among them. These are written the
way torchaudio 2.x writes them, so the features, and every vocal map kept from
them (audio.py), come out the same: tests/test_stem_dsp.py holds them to
torchaudio wherever both are installed.
"""
from __future__ import annotations

import math


def _sinc_kernel(orig: int, new: int, gcd: int, width_zeros: int, rolloff: float,
                 device, dtype):
    """torchaudio.functional.functional._get_sinc_resample_kernel, Hann window."""
    import torch
    orig, new = int(orig) // gcd, int(new) // gcd
    base = min(orig, new) * rolloff
    width = math.ceil(width_zeros * orig / base)
    idx_dtype = dtype if dtype is not None else torch.float64
    idx = torch.arange(-width, width + orig, dtype=idx_dtype, device=device)[None, None] / orig
    t = torch.arange(0, -new, -1, dtype=dtype, device=device)[:, None, None] / new + idx
    t *= base
    t = t.clamp_(-width_zeros, width_zeros)
    window = torch.cos(t * math.pi / width_zeros / 2) ** 2
    t *= math.pi
    scale = base / orig
    kernels = torch.where(t == 0, torch.tensor(1.0).to(t), t.sin() / t)
    kernels *= window * scale
    if dtype is None:
        kernels = kernels.to(dtype=torch.float32)
    return kernels, width


def resample(wave, orig_freq: int, new_freq: int, lowpass_filter_width: int = 6,
             rolloff: float = 0.99):
    """torchaudio.functional.resample (sinc_interp_hann): `wave` (..., time)."""
    import torch
    if orig_freq <= 0 or new_freq <= 0:
        raise ValueError("sample rates must be positive")
    if orig_freq == new_freq:
        return wave
    if not wave.is_floating_point():
        raise TypeError(f"resample wants a floating point waveform, not {wave.dtype}")
    gcd = math.gcd(int(orig_freq), int(new_freq))
    kernel, width = _sinc_kernel(orig_freq, new_freq, gcd, lowpass_filter_width,
                                 rolloff, wave.device, wave.dtype)
    orig, new = int(orig_freq) // gcd, int(new_freq) // gcd
    shape = wave.size()
    flat = wave.reshape(-1, shape[-1])
    count, length = flat.shape
    flat = torch.nn.functional.pad(flat, (width, width + orig))
    out = torch.nn.functional.conv1d(flat[:, None], kernel, stride=orig)
    out = out.transpose(1, 2).reshape(count, -1)
    target = torch.ceil(torch.as_tensor(new * length / orig)).long()
    out = out[..., :target]
    return out.view(shape[:-1] + out.shape[-1:])


def _hz_to_mel(freq: float) -> float:
    return 2595.0 * math.log10(1.0 + (freq / 700.0))


def mel_fbanks(n_freqs: int, f_min: float, f_max: float, n_mels: int, sample_rate: int):
    """torchaudio.functional.melscale_fbanks: HTK scale, no norm. (n_freqs, n_mels)."""
    import torch
    all_freqs = torch.linspace(0, sample_rate // 2, n_freqs)
    m_pts = torch.linspace(_hz_to_mel(f_min), _hz_to_mel(f_max), n_mels + 2)
    f_pts = 700.0 * (10.0 ** (m_pts / 2595.0) - 1.0)
    f_diff = f_pts[1:] - f_pts[:-1]
    slopes = f_pts.unsqueeze(0) - all_freqs.unsqueeze(1)
    zero = torch.zeros(1)
    down = (-1.0 * slopes[:, :-2]) / f_diff[:-1]
    up = slopes[:, 2:] / f_diff[1:]
    return torch.max(zero, torch.min(down, up))


class MelSpectrogram:
    """torchaudio.transforms.MelSpectrogram with its defaults (periodic Hann
    window of n_fft, centred, reflect padding, one-sided, not normalised):
    (..., time) -> (..., n_mels, frames)."""

    def __init__(self, sample_rate: int, n_fft: int, hop_length: int, n_mels: int,
                 f_min: float = 0.0, f_max: float | None = None, power: float = 2.0) -> None:
        import torch
        self.n_fft, self.hop, self.power = n_fft, hop_length, power
        self.window = torch.hann_window(n_fft)
        self.fb = mel_fbanks(n_fft // 2 + 1, f_min,
                             float(sample_rate // 2) if f_max is None else f_max,
                             n_mels, sample_rate)

    def to(self, device) -> "MelSpectrogram":
        self.window, self.fb = self.window.to(device), self.fb.to(device)
        return self

    def __call__(self, wave):
        import torch
        shape = wave.size()
        spec = torch.stft(wave.reshape(-1, shape[-1]), n_fft=self.n_fft,
                          hop_length=self.hop, win_length=self.n_fft,
                          window=self.window, center=True, pad_mode="reflect",
                          normalized=False, onesided=True, return_complex=True)
        spec = spec.reshape(shape[:-1] + spec.shape[-2:])
        spec = spec.abs() if self.power == 1.0 else spec.abs().pow(self.power)
        return torch.matmul(spec.transpose(-1, -2), self.fb).transpose(-1, -2)
