"""Smart fades: how long two songs overlap, from how the first ends and the next
begins. Notes: docs/notes/mild-lyrics/sound/smart_fade.md."""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from system import chores as CH

SR = 8000               # Hz the ends are read at: loudness only
FRAME = 0.05            # seconds per loudness frame
TAIL = 40.0             # seconds of the end that are read
HEAD = 25.0             # ...and of the start
SILENT = -55.0          # dBFS under which a frame is silence whatever the song
UNDER = 40.0            # dB under the song's body that is silence too
NEAR = 14.0             # dB under the body that still counts as the song at full (measured: see the notes)
SMOOTH = 0.5            # seconds the loudness is smoothed over before it is judged

LONG = 3.0              # a fade-out or a soft intro this long is one to overlap
HARD = 0.8              # an ending or a start shorter than this is a hard one
QUICK = 0.8             # the overlap of a hard ending into a hard start
MID = 2.5               # ...of anything in between
MOST = 10.0             # the longest overlap
SOFT_MOST = 5.0         # ...when it is the next song's quiet intro that is overlapped: more would bury it
TRIM_MOST = 12.0        # trailing silence left out of a song, at most
SKIP_KEEP = 0.15        # seconds of the next song's leading silence kept before its first sound
SKIP_LEAST = 0.4        # leading silence shorter than this is played as it is
DEFAULT = 4.0           # the overlap while a song's ends are not known

# Where a fade-out begins: from the last frame within NEAR of the body, stepped back while the
# loudness (smoothed over FADE_SMOOTH) still falls by FADE_STEP a hop, and kept only when that
# walk covers FADE_DROP. A gentle fade spends its first half within NEAR of the body: a 6 s
# fade squared to nothing measured 2.1 s, "in between", before (2026-12-08).
FADE_HOP = 0.5          # seconds a step back
FADE_SMOOTH = 1.0       # seconds the loudness is smoothed over for it
FADE_STEP = 0.25        # dB it must fall over each hop
FADE_DROP = 3.0         # dB the whole walk must cover

RETRY = 600.0           # seconds before a song whose ends could not be read is tried again
# The rule songs' ends are read by; a song read by an older one is read again (its old reading
# used meanwhile). 2: where a fade-out begins (_fade_start), 2026-12-08.
READ_REV = 2
KEY_KEPT = 2.0          # seconds a file is taken to be the same one without asking the disk
SAVE_AFTER = 30.0       # seconds after a read that the readings are written (and at exit)


def _db(x, np):
    n = int(SR * FRAME)
    k = len(x) // n

    if k == 0:
        return np.zeros(0, np.float32)

    rms = np.sqrt((x[:k * n].reshape(k, n).astype(np.float64) ** 2).mean(axis=1))

    return (20 * np.log10(np.maximum(rms, 1e-7))).astype(np.float32)


def _smooth(db, np, secs: float = SMOOTH):
    w = max(1, int(secs / FRAME))

    if len(db) < w:
        return db

    pad = np.concatenate([np.full(w // 2, db[0]), db, np.full(w - 1 - w // 2, db[-1])])

    return np.convolve(pad, np.ones(w) / w, mode="valid")


def _fade_start(db, at: int, np) -> int:
    """The frame a fade-out begins at, for an ending last within NEAR of the body at frame
    `at`: stepped back while the loudness keeps falling (see FADE_HOP); `at` itself when the
    walk is short of FADE_DROP, as a quieter outro's is."""
    if at <= 0 or at > len(db):
        return at

    # Each frame's mean over the FADE_SMOOTH before it, never after: a centred mean reaches
    # past the last sound, and a hard stop read as the start of a fall.
    w = max(1, int(FADE_SMOOTH / FRAME))
    cum = np.concatenate([[0.0], np.cumsum(db[:at], dtype=np.float64)])
    idx = np.arange(at)
    lo = np.maximum(0, idx - w + 1)
    sm = (cum[idx + 1] - cum[lo]) / (idx + 1 - lo)
    hop = max(1, int(FADE_HOP / FRAME))
    last = at - 1
    i = last

    while i - hop >= 0 and sm[i - hop] - sm[i] >= FADE_STEP:
        i -= hop

    return i if sm[i] - sm[last] >= FADE_DROP else at


def tail_of(x, np) -> dict:
    """{"out", "trim"} of a song's last seconds: how long its ending takes to fall from full
    to nothing, and the silence after that."""
    db = _db(x, np)

    if len(db) < int(4 / FRAME):
        return {"out": 0.0, "trim": 0.0}

    body = float(np.percentile(db[:max(1, len(db) // 2)], 90))
    floor = max(SILENT, body - UNDER)
    loud = np.nonzero(db > floor)[0]

    if not len(loud):
        return {"out": 0.0, "trim": 0.0}

    end = int(loud[-1]) + 1                         # frames; everything after is silence
    sm = _smooth(db[:end], np)
    full = np.nonzero(sm >= body - NEAR)[0]
    last_full = int(full[-1]) + 1 if len(full) else 0

    if (end - last_full) * FRAME >= HARD:
        # Falling to nothing, not cut off: where did the fall begin? (A song that grows
        # quieter and then stops while still loud is a hard ending, and is left one.)
        last_full = _fade_start(db[:end], last_full, np)

    return {"out": round((end - last_full) * FRAME, 2),
            "trim": round(min(TRIM_MOST, (len(db) - end) * FRAME), 2)}


def head_of(x, np) -> dict:
    """{"in", "skip"} of a song's first seconds: how long it takes to reach full, and the
    silence before it starts."""
    db = _db(x, np)

    if len(db) < int(4 / FRAME):
        return {"in": 0.0, "skip": 0.0}

    body = float(np.percentile(db[len(db) // 2:], 90))
    floor = max(SILENT, body - UNDER)
    loud = np.nonzero(db > floor)[0]

    if not len(loud):
        return {"in": 0.0, "skip": 0.0}

    start = int(loud[0])
    sm = _smooth(db[start:], np)
    full = np.nonzero(sm >= body - NEAR)[0]
    first_full = int(full[0]) if len(full) else len(sm)

    return {"in": round(first_full * FRAME, 2), "skip": round(start * FRAME, 2)}


def pick(a: dict | None, b: dict | None, default: float = DEFAULT) -> tuple[float, float]:
    """(seconds the two overlap, seconds of the first song's end left out) for `a` ending into
    `b`; the default when either is not known."""
    if not a or not b:
        return default, 0.0

    out, into = float(a.get("out") or 0.0), float(b.get("in") or 0.0)

    if out >= LONG:                     # a recorded fade-out: the next song comes in under it
        n = min(MOST, out)
    elif into >= LONG:                  # a soft intro: it starts under the firm ending
        n = min(SOFT_MOST, max(MID, into * 0.75))
    elif out < HARD and into < HARD:    # hard into hard: nearly a cut
        n = QUICK
    else:
        n = MID

    return round(n, 2), float(a.get("trim") or 0.0)


def lead_in(b: dict | None) -> float:
    """Seconds of the next song's leading silence its crossfade starts past; 0 for a song whose
    sound starts at once, or whose start is not known."""
    skip = float((b or {}).get("skip") or 0.0)

    if skip < SKIP_LEAST:
        return 0.0

    return round(min(TRIM_MOST, skip) - SKIP_KEEP, 2)


def kind(a: dict | None, b: dict | None) -> str:
    """Why pick() chose its length, in a few words."""
    if not a or not b:
        return "ends not read yet"

    out, into = float(a.get("out") or 0.0), float(b.get("in") or 0.0)

    if out >= LONG:
        return "fade-out"

    if into >= LONG:
        return "soft intro"

    if out < HARD and into < HARD:
        return "hard ends"

    return "in between"


def _ffmpeg(args: list[str]):
    """Mono float32 at SR from ffmpeg run with `args` before the output, or None."""
    import numpy as np

    ff = shutil.which("ffmpeg")

    if not ff:
        return None

    try:
        import noconsole

        run = noconsole.run
    except Exception:                               # noqa: BLE001
        run = subprocess.run

    try:
        got = run([ff, "-nostdin", "-v", "error", *args, "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                  capture_output=True, timeout=60)
    except Exception:                               # noqa: BLE001
        return None

    if got.returncode != 0 or len(got.stdout) < SR * 4:
        return None

    return np.frombuffer(got.stdout, np.float32)


def read(path: str) -> dict | None:
    """A file's ends: {"out", "trim", "in", "skip"}; None when it cannot be read."""
    import numpy as np

    try:
        import noconsole

        src = noconsole.real_path(path)
    except Exception:                               # noqa: BLE001
        src = path

    tail = _ffmpeg(["-sseof", f"-{TAIL:g}", "-i", src])
    head = _ffmpeg(["-t", f"{HEAD:g}", "-i", src])

    if tail is None or head is None:
        return None

    return {**tail_of(tail, np), **head_of(head, np)}


def loudness(path: str) -> dict | None:
    """{"lufs": dB}: a file's integrated loudness, the whole song through ffmpeg's EBU R128
    meter (about 0.3 s a song); None when it cannot be read. Deezer's `gain`, which Even out
    volume levels by, is the same measure: within 1.6 dB on six songs, median 0 (2026-12-08)."""
    import re

    ff = shutil.which("ffmpeg")

    if not ff:
        return None

    try:
        import noconsole

        src, run = noconsole.real_path(path), noconsole.run
    except Exception:                               # noqa: BLE001
        src, run = path, subprocess.run

    try:
        got = run([ff, "-nostdin", "-hide_banner", "-nostats", "-i", src, "-vn",
                   "-af", "ebur128=framelog=quiet", "-f", "null", "-"],
                  capture_output=True, timeout=120)
    except Exception:                               # noqa: BLE001
        return None

    said = re.findall(r"I:\s+(-?\d+(?:\.\d+)?) LUFS", got.stderr.decode("utf-8", "replace"))

    if got.returncode != 0 or not said:
        return None

    lufs = float(said[-1])

    return {"lufs": lufs} if -70.0 < lufs < 0.0 else None


def usable() -> str:
    """"" when smart fades can read songs here, else what is missing."""
    if not shutil.which("ffmpeg"):
        return "ffmpeg"

    try:
        import numpy  # noqa: F401
    except Exception:                               # noqa: BLE001
        return "numpy"

    return ""


class Edges:
    """Songs' ends by file, read once on a worker and kept on disk; get() never waits. With
    `reader=loudness, need="lufs"`, songs' loudness the same way. A failed read is tried again
    after RETRY; one by an older `rev` is read again, the old reading given until then."""

    def __init__(self, path: pathlib.Path | None, reader=read, need: str = "out",
                 rev: int | None = None) -> None:
        self.path, self.reader, self.need = path, reader, need
        self.rev = rev if rev is not None else READ_REV if reader is read else 1
        self._lock = threading.Lock()
        self._writing = threading.Lock()
        self._dirty = False
        self._save_at: threading.Timer | None = None

        if path is not None:
            atexit.register(self.save)        # the window's exit runs these (lyrics_gui.main)

        self._asked: set[str] = set()
        self._keys: dict[str, tuple] = {}       # file -> (when, its key): asked several times a second
        self._pool = ThreadPoolExecutor(1, thread_name_prefix="mild-fades")

        try:
            d = json.loads(path.read_text(encoding="utf-8")) if path else {}
            self.known: dict[str, dict] = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            self.known = {}

    @staticmethod
    def key(file: str) -> str:
        try:
            st = os.stat(file)
            mark = f"{os.path.basename(file)}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            mark = file

        return hashlib.sha1(mark.encode("utf-8", "replace")).hexdigest()[:20]

    def get(self, file: str) -> dict | None:
        """The file's ends, or None while they are read (or cannot be)."""
        if not file:
            return None

        now = time.monotonic()
        had = self._keys.get(file)

        if had is None or not 0.0 <= now - had[0] < KEY_KEPT:
            if len(self._keys) > 64:
                self._keys.clear()

            had = self._keys[file] = (now, self.key(file))

        k = had[1]
        got = self.known.get(k)
        old = None

        if got is not None:
            if self.need in got:
                if int(got.get("r") or 1) >= self.rev:
                    return got

                old = got                           # read by an older rule: given until read again
            elif time.time() - float(got.get("t") or 0) < RETRY:
                return None

        with self._lock:
            if k in self._asked and (got is None or old is not None):
                return old

            if got is not None and old is None:     # a failed read, old enough to try again
                if self.known.get(k) is not got:
                    return None

                self.known.pop(k, None)

            self._asked.add(k)

        self._pool.submit(self._read, k, file)
        return old

    def _read(self, k: str, file: str) -> None:
        try:
            got = self.reader(file)
        except Exception:                           # noqa: BLE001
            got = None

        with self._lock:
            prev = self.known.get(k)

            if got:
                self.known[k] = dict(got, t=round(time.time()), r=self.rev)
            elif prev and self.need in prev:        # an older reading, not readable now: kept
                self.known[k] = dict(prev, r=self.rev)
            else:
                self.known[k] = {"t": round(time.time())}

            if len(self.known) > 5000:
                for old in sorted(self.known, key=lambda q: self.known[q].get("t", 0))[:2500]:
                    self.known.pop(old, None)

            if self.path is None:
                return

            self._dirty = True

            if self._save_at is None:
                self._save_at = threading.Timer(SAVE_AFTER, self.save)
                self._save_at.daemon = True

                self._save_at.start()

    def save(self) -> None:
        """Write what was read since the last write: SAVE_AFTER after a read, and at exit.
        Each song's read used to rewrite the whole file (up to 5000 songs, ~4.7 ms holding
        the GIL here, 2026-12-08)."""
        with self._lock:
            if self._save_at is not None:
                self._save_at.cancel()

                self._save_at = None

            if not self._dirty or self.path is None:
                return

            self._dirty = False
            known = dict(self.known)          # its values are replaced, never changed

        with self._writing:
            try:
                text = CH.json_text(known)

                self.path.parent.mkdir(parents=True, exist_ok=True)

                tmp = self.path.with_suffix(".tmp")

                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass
