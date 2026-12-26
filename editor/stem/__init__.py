"""The separated vocal for the vocal view: demucs and what is read off it.
Separating needs torch and demucs; everything after it (a vocal one has, or
one separated before) numpy and soundfile alone. `available` says whether,
without importing them. torchaudio is not asked for: dsp.py has its ops."""

from __future__ import annotations

import contextlib
import importlib.util
import os


def available(separate: bool = True) -> tuple[bool, str]:
    """(True, "") where the vocal view can run here, else (False, why).
    `separate` False: a vocal is supplied or kept, so torch is not needed."""
    want = (("torch", "demucs", "numpy", "soundfile") if separate
            else ("numpy", "soundfile"))
    missing = [name for name in want if importlib.util.find_spec(name) is None]

    if missing:
        return False, ("the vocal view needs " + ", ".join(missing)
                       + " installed alongside the editor — until then it "
                         "shows the waveform"
                       + (" (your own vocal needs neither torch nor demucs)"
                          if {"torch", "demucs"} >= set(missing) else ""))

    return True, ""


@contextlib.contextmanager
def spare_cores(keep: int = 2):
    """Let torch use all but `keep` cores while the body runs, restoring the
    count after; only ever lowered."""
    import torch

    was = torch.get_num_threads()
    want = max(1, (os.cpu_count() or 1) - keep)

    try:
        if want < was:
            torch.set_num_threads(want)

        yield
    finally:
        with contextlib.suppress(Exception):
            torch.set_num_threads(was)
