"""The player's buffers, patience and pace, and the native output for this system."""

from __future__ import annotations

import os
import re
import shutil
import sys
import time

if sys.platform == "win32":                 # Exclusive mode: the output for it here (each imports only there)
    from sound import win_out as NATIVE  # noqa: F401
else:
    from sound import pw_out as NATIVE  # noqa: F401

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
