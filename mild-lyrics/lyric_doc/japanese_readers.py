"""The Japanese dictionaries: SudachiPy where it is installed, pykakasi otherwise. Both are
let go again when nothing has asked for a while (release_readers)."""

from __future__ import annotations

import pathlib
import re
import sys
import threading
import time

SOKUON = re.compile(r"[っッ]\s*$")
_KKS = None

PYLIBS = pathlib.Path(__file__).resolve().parent.parent.parent / "pylibs"

if PYLIBS.is_dir() and str(PYLIBS) not in sys.path:
    sys.path.append(str(PYLIBS))


class _PackedKanwa:
    """pykakasi's kanji table, each first kanji's entries kept pickled and
    unpickled on use: ~100MB loaded whole, ~16MB like this (2026-10-16).
    pykakasi only ever calls .get(ord(first char))."""
    HOT = 32

    def __init__(self, packed: dict, path=None) -> None:
        self.packed = packed
        self.path = path              # where to read it back after drop()
        self.hot: dict = {}
        self.lock = threading.Lock()

    def drop(self) -> bool:
        """Let the table go too (Memory use minimal); read again on use."""
        with self.lock:
            if self.path is None or self.packed is None:
                return False

            self.packed = None

            self.hot.clear()
            return True

    def get(self, key, default=None):
        with self.lock:
            hit = self.hot.pop(key, None)

            if hit is None:
                if self.packed is None:
                    import pickle

                    with open(self.path, "rb") as f:
                        self.packed = pickle.load(f)

                raw = self.packed.get(key)

                if raw is None:
                    return default

                import pickle

                hit = pickle.loads(raw)

                if len(self.hot) >= self.HOT:
                    self.hot.pop(next(iter(self.hot)))

            self.hot[key] = hit

            return hit


# The pid in the name: two asked at once (a worker and the window) each write their own
_PACK_KANWA = """import pickle, sys, os
d = pickle.load(open(sys.argv[1], "rb"))
tmp = f"{sys.argv[2]}.{os.getpid()}.tmp"
with open(tmp, "wb") as f:
    pickle.dump({k: pickle.dumps(v, 5) for k, v in d.items()}, f, 5)
os.replace(tmp, sys.argv[2])
"""


def _pack_kanwa() -> None:
    """Put a _PackedKanwa in front of pykakasi before it loads its own. Packed
    in a child once and cached: unpickling it whole here leaves ~100MB behind."""
    import pickle
    import subprocess
    from pykakasi import kanji
    from pykakasi.properties import Configurations
    import lyric_sources

    state = kanji.Kanwa._shared_state

    if state.get("_jisyo_table") is not None:
        return

    src = pathlib.Path(Configurations.dictpath(Configurations.jisyo_kanwa))
    st = src.stat()
    out = lyric_sources.CACHE_DIR.parent / f"kanwa-{st.st_size}-{int(st.st_mtime)}.pickle"

    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        try:
            import noconsole

            run = noconsole.run
        except ImportError:
            run = subprocess.run

        run([sys.executable, "-I", "-c", _PACK_KANWA, str(src), str(out)],
            timeout=60, check=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL)

    with open(out, "rb") as f:
        state["_jisyo_table"] = _PackedKanwa(pickle.load(f), out)


def _kakasi():
    """pykakasi if it is installed, else None. Optional on purpose: it is only
    used to rescue syllables the source failed to transliterate at all."""
    global _KKS, _READERS_USED

    _READERS_USED = time.monotonic()

    if _KKS is None:
        try:
            import pykakasi

            try:
                _pack_kanwa()
            except Exception:                            # noqa: BLE001
                pass                       # pykakasi loads its table whole

            _KKS = pykakasi.kakasi()
        except Exception:
            _KKS = False

    return _KKS or None


_SUDACHI = None
SUDACHI_OFF = False      # Memory use minimal: its ~80MB dictionary does not fit
_SUDACHI_LOCK = threading.Lock()

# Readings a lyric wants where Sudachi's dictionary gives another one --
# each checked against the Genius romaji saved here (docs/notes, 2026-10-15).
LYRIC_KANA = {"私": "ワタシ", "貴女": "アナタ", "貴方": "アナタ", "良い": "イイ",
              "金": "カネ", "言う": "イウ", "一回": "イッカイ"}

# Runs of morphemes Sudachi cuts or reads apart that are one reading.
LYRIC_RUNS = {"一歩": "イッポ", "手はずっと": "テワズット"}
_NANI_BEFORE = tuple("をがもかに")


def _sudachi():
    """Sudachi with its core dictionary if both are installed, else None.
    Optional: it reads words in context where pykakasi reads characters
    (お人好し o|hito|yoshi, not o|nin|kou|shi) -- see docs/notes."""
    global _SUDACHI, _READERS_USED

    _READERS_USED = time.monotonic()

    if SUDACHI_OFF:
        return None

    if _SUDACHI is None:
        try:
            import warnings
            from sudachipy import Dictionary, SplitMode

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")

                _SUDACHI = Dictionary(dict="core").create(SplitMode.C)
        except Exception:
            _SUDACHI = False

    return _SUDACHI or None


_READERS_USED = 0.0


def release_readers(idle: float, deep: bool = False) -> bool:
    """Let Sudachi (an ~80MB dictionary mapping) and pykakasi's decoded
    entries go if neither was asked for in `idle` seconds, and with `deep`
    its packed table and pypinyin (~45MB of dicts) too; all come back on
    the next line that needs them."""
    global _SUDACHI
    if time.monotonic() - _READERS_USED < idle:
        return False

    gone = False

    with _SUDACHI_LOCK:
        if _SUDACHI:
            _SUDACHI, gone = None, True

    try:
        from pykakasi import kanji

        table = kanji.Kanwa._shared_state.get("_jisyo_table")

        if isinstance(table, _PackedKanwa):
            with table.lock:
                gone = gone or bool(table.hot)

                table.hot.clear()

            if deep:
                gone = table.drop() or gone
    except Exception:                                    # noqa: BLE001
        pass

    if deep and "pypinyin" in sys.modules:
        romanise._PINYIN, gone = None, True

        for name in [n for n in sys.modules
                     if n == "pypinyin" or n.startswith("pypinyin.")]:
            sys.modules.pop(name, None)

        syl = sys.modules.get("editor.syllables")

        if syl is not None and hasattr(syl, "_zh_phrases"):
            syl._zh_phrases.cache_clear()

    return gone


def _split_a():
    from sudachipy import SplitMode

    return SplitMode.A


# Imported last: what is in there builds on this file.
from . import romanise  # noqa: E402
