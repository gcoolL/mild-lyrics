"""Bibby, the time-stretch and pitch engine (github.com/runner-66/bibby), over its C API: what every
other speed and key goes through unless switched off. Notes: docs/notes/mild-lyrics/sound/bibby.md."""

from __future__ import annotations

import ctypes as C
import os
import pathlib
import platform
import sys
import threading
import time
from types import SimpleNamespace

ENGINES = ("bibby", "classic")      # classic: ffmpeg's Rubber Band, Qt's own stretcher, the scrubber's grains
RATES = (8000, 384000)              # Hz it takes
TOP = 0.97                          # of full scale, the most it gives: a loud song at another speed is up to 6 dB over
MIN_FACTOR = 0.1                    # the shortest it stretches to: 10x speed
BLOCK = 2048                        # frames made at a time, the interpreter's lock held: under 1 ms
KEPT = 8192                         # frames of the song kept behind the last ones it read
_HERE = pathlib.Path(__file__).resolve().parent.parent / "bibby"
_FILL = C.CFUNCTYPE(None, C.c_void_p, C.c_int64, C.c_int, C.POINTER(C.c_void_p))
_LOCK = threading.Lock()
_GOT: list = []                     # (the library or None, why not), once looked for
_CHOSEN = ["bibby"]


def use(name: str) -> bool:
    """The engine from now on (ENGINES); whether that is a change."""
    name = name if name in ENGINES else ENGINES[0]
    was, _CHOSEN[0] = _CHOSEN[0], name

    return was != name


def on() -> bool:
    """Bibby is chosen, and it runs here."""
    return _CHOSEN[0] == "bibby" and not why()


def why() -> str:
    """What keeps it from running here, "" when nothing."""
    return _load()[1]


def _file() -> pathlib.Path | None:
    """The library built for this Python, None where there is none."""
    if sys.platform == "win32":
        import sysconfig                    # the Python's own kind: an x64 one also runs on ARM

        kind = {"win-amd64": "x64", "win-arm64": "arm64"}.get(sysconfig.get_platform())

        return _HERE / f"windows-{kind}" / "bibby.dll" if kind else None

    if sys.platform == "darwin":
        return _HERE / "macos" / "libbibby.dylib"

    kind = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())

    return _HERE / f"linux-{kind}" / "libbibby.so" if kind and sys.platform.startswith("linux") else None


def _unlocked(path: pathlib.Path) -> pathlib.Path:
    """Windows: a copy in the cache folder to load. A loaded DLL cannot be written over, and an update
    writes every file of the program while it runs. The file itself where no copy can be made."""
    import hashlib

    from sources.folders import _put, cache_root

    try:
        data = path.read_bytes()
        copy = cache_root() / "lib" / f"bibby-{hashlib.sha256(data).hexdigest()[:16]}.dll"

        if copy.is_file() and copy.read_bytes() == data:
            return copy

        return copy if _put(copy, data) else path
    except OSError:
        return path


def _load() -> tuple:
    with _LOCK:
        if not _GOT:
            _GOT.append(_open())

        return _GOT[0]


def _open() -> tuple:
    """The library's functions. The short ones keep the interpreter's lock: it reads the song in many
    small pieces, each of which would take the lock back and keep a waiting window out of it."""
    path = _file()

    if path is None:
        return None, "there is no Bibby for this system"

    if not path.is_file():
        return None, "its library is missing"

    try:
        path = str(_unlocked(path) if os.name == "nt" else path)
        free, held, lib = C.CDLL(path), C.PyDLL(path), SimpleNamespace()

        for dll, name, gives, takes in (
                (free, "create", C.c_void_p, [_FILL, C.c_void_p, C.c_int, C.c_double, C.c_double, C.c_float, C.c_int, C.c_int]),
                (free, "destroy", None, [C.c_void_p]),
                (held, "set_deck", None, [C.c_void_p, C.c_double, C.c_int, C.c_double, C.c_int, C.c_double]),
                (held, "seek_cut", None, [C.c_void_p, C.c_double]),
                (held, "set_limiter", None, [C.c_void_p, C.c_double]),
                (held, "process", C.c_double, [C.c_void_p, C.POINTER(C.c_void_p), C.c_int])):
            f = getattr(dll, "bibby_" + name)
            f.restype, f.argtypes = gives, takes

            setattr(lib, name, f)

        return lib, ""
    except (OSError, AttributeError) as e:      # an older system than it was built for, or a damaged file
        return None, f"its library would not load ({e})"[:200]


class Engine:
    """One source. `read(pos, n, back)` gives the song's `n` frames from `pos` on (`back`: from `pos`
    backwards) as [channels, n] float32, silence outside it. One thread at a time."""

    def __init__(self, read, channels: int, rate: int) -> None:
        lib, bad = _load()

        if lib is None:
            raise RuntimeError(f"Bibby: {bad}")

        self._lib, self._read, self.ch = lib, read, channels
        self._bad: Exception | None = None
        self._fill = _FILL(self._on_fill)       # held here: the library has only its address
        self._s = lib.create(self._fill, None, channels, float(rate), float(rate), MIN_FACTOR, 0, 0)

        if not self._s:
            raise RuntimeError(f"Bibby would not start ({channels} channels at {rate} Hz)")

        lib.set_limiter(self._s, TOP)           # from the first seek on

    def _on_fill(self, _user, pos: int, n: int, chans) -> None:
        import numpy as np

        k = abs(n)

        try:
            x = np.ascontiguousarray(self._read(pos, k, n < 0), np.float32)

            if x.shape != (self.ch, k):
                raise ValueError(f"{x.shape} given for {(self.ch, k)}")
        except Exception as e:                  # noqa: BLE001  (nothing may be raised into the library)
            self._bad, x = e, np.zeros((self.ch, k), np.float32)

        at = x.ctypes.data

        for c in range(self.ch):
            C.memmove(chans[c], at + c * k * 4, k * 4)

    def deck(self, speed: float, key: float = 0.0) -> None:
        """`speed` times the song's own (0: held, below: backwards) and `key` semitones away."""
        self._lib.set_deck(self._s, float(speed), 1, float(key), 0, 0.0)

    def seek(self, pos: float) -> None:
        self._lib.seek_cut(self._s, float(pos))

    def make(self, n: int):
        """The next `n` frames, [channels, n] float32, under full scale but for what a key adds (0.5 dB)."""
        import numpy as np

        out = np.zeros((self.ch, n), np.float32)
        at = out.ctypes.data

        self._lib.process(self._s, (C.c_void_p * self.ch)(*(at + c * n * 4 for c in range(self.ch))), n)

        if self._bad is not None:
            bad, self._bad = self._bad, None

            raise RuntimeError(f"Bibby: {type(bad).__name__}: {bad}") from bad

        return out

    def close(self) -> None:
        s, self._s = self._s, None

        if s:
            self._lib.destroy(s)

        self._fill = self._read = None

    def __del__(self) -> None:
        if getattr(self, "_s", None):
            self.close()


class Stretch:
    """Sound read on from `read()` ([n, channels] float32 at a time; None or empty: over), at `tempo`
    times its speed and `key` semitones away. Frame i of it is the song's `i * tempo`: nothing to correct."""

    def __init__(self, read, channels: int, rate: int, tempo: float = 1.0, key: float = 0.0) -> None:
        import numpy as np

        self._pull, self.tempo = read, tempo
        self._x, self._lo = np.zeros((channels, 0), np.float32), 0      # what is held of it, from which frame
        self._end: int | None = None                                    # its length, once that is known
        self._made = 0
        self.engine = Engine(self._frames, channels, rate)

        self.engine.deck(tempo, key)
        self.engine.seek(0)

    def _frames(self, pos: int, n: int, _back: bool):
        """Read on until frame pos + n is here, however long that takes."""
        import numpy as np

        while self._end is None and self._lo + self._x.shape[1] < pos + n:
            got = self._pull()

            if got is None or not len(got):
                self._end = self._lo + self._x.shape[1]

                break

            drop = max(0, min(self._x.shape[1], pos - KEPT - self._lo))
            self._x, self._lo = np.concatenate([self._x[:, drop:], got.T], axis=1), self._lo + drop

        a, b = max(pos, self._lo), min(pos + n, self._lo + self._x.shape[1])

        if a == pos and b == pos + n:
            return self._x[:, a - self._lo:b - self._lo]

        out = np.zeros((len(self._x), n), np.float32)

        if b > a:
            out[:, a - pos:b - pos] = self._x[:, a - self._lo:b - self._lo]

        return out

    def _left(self, n: int) -> int:
        """`n`, or what there is to the song's end once that is known."""
        if self._end is None:
            return n

        return max(0, min(n, int(-(-self._end // self.tempo)) - self._made))

    def take(self, n: int = BLOCK):
        """The next frames, at most `n`: [k, channels] float32, none at the end."""
        import numpy as np

        n = self._left(n)

        if not n:
            return np.zeros((0, self.engine.ch), np.float32)

        out = self.engine.make(n)
        out = np.ascontiguousarray(out[:, :self._left(n)].T)        # it reads ahead: the end may be known by now

        self._made += len(out)

        time.sleep(0)               # the lock to whoever waits for it

        return out

    def close(self) -> None:
        self.engine.close()


def whole(pcm, rate: int, tempo: float = 1.0, key: float = 0.0):
    """All of `pcm` ([n, channels] float32) at a tempo and a key."""
    import numpy as np

    given = iter([pcm])
    st = Stretch(lambda: next(given, None), pcm.shape[1], rate, tempo, key)
    out = []

    try:
        while len(got := st.take()):
            out.append(got)
    finally:
        st.close()

    return np.concatenate(out) if out else np.zeros((0, pcm.shape[1]), np.float32)
