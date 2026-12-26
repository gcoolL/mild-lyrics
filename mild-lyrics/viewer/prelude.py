"""What has to happen before the rest of the program is imported. Import it first."""

from __future__ import annotations

import os
import pathlib
import sys
import time

IMPORTED_AT = time.perf_counter()       # when the program began loading, for the start-up marks

_CODE = pathlib.Path(__file__).resolve().parent.parent

sys.path[:0] = [str(p) for p in (_CODE, _CODE.parent) if str(p) not in sys.path]

# Before anything can load numpy: OpenBLAS starts a thread per core, each with a
# ~32MB buffer -- 368MB private on import at 12 cores against 15MB with one.
# Its work here (small colour/FFT products) gains nothing from more threads.
# Child processes (offload, zygote) inherit it.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

from online import shared_tls  # noqa: E402
from online import ytdlp_fresh  # noqa: E402

shared_tls.install()    # one TLS context for urllib: a fresh one parsed Windows' certificates each time
ytdlp_fresh.use()       # before anything imports yt_dlp
