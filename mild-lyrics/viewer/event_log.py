"""follow.log: what the player did and why, a line each."""

from __future__ import annotations

import atexit
import json
import os
import pathlib
import queue
import sys
import threading
import time

from .config import app_dir
from .tuning import mono

# The player and the TTML Editor append to the same file, one JSON object a line: what the
# editor sent, what this window did with it, and every track change, reset and command.
FLOG_MAX = 20_000_000       # bytes; the file before this one is kept as follow.log.1
_FLOG_LOCK = threading.Lock()
_FLOG_PATH: pathlib.Path | None = None
_FLOG_Q: queue.SimpleQueue | None = None


def _flog_write(lines: list[str]) -> None:
    global _FLOG_PATH
    with _FLOG_LOCK:
        try:
            if _FLOG_PATH is None:
                _FLOG_PATH = app_dir("cache") / "follow.log"

                _FLOG_PATH.parent.mkdir(parents=True, exist_ok=True)

            try:
                if _FLOG_PATH.stat().st_size > FLOG_MAX:
                    _FLOG_PATH.replace(_FLOG_PATH.with_name("follow.log.1"))
            except OSError:
                pass

            with open(_FLOG_PATH, "a", encoding="utf-8") as f:
                f.write("".join(lines))
        except Exception:                               # noqa: BLE001
            pass


def _flog_drain(block: bool) -> None:
    q = _FLOG_Q
    lines: list[str] = []

    try:
        if block:
            lines.append(q.get())

        while len(lines) < 5000:
            lines.append(q.get_nowait())
    except queue.Empty:
        pass

    if lines:
        _flog_write(lines)


def _flog_flush() -> None:
    """At exit: everything still queued."""
    while _FLOG_Q is not None and not _FLOG_Q.empty():
        _flog_drain(False)


def _flog_writer() -> None:
    while True:
        _flog_drain(True)
        time.sleep(0.25)            # rows come in bursts: one open a quarter second


_SAID_FOLD = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u2032": "'",
                            "`": "'", "\u00b4": "'", "\u201c": '"', "\u201d": '"',
                            "\u201e": '"', "\u2010": "-", "\u2011": "-", "\u2012": "-",
                            "\u2013": "-", "\u2014": "-", "\u2015": "-", "\u2212": "-",
                            "\u2026": "..."})


def words_said(text) -> str:
    """A lyric line's words as two sources both write them: NFKC, case
    folded, curly and straight quotes and the dashes alike, spaces collapsed.
    For LyricsView.words_key, which asks whether two documents say the same."""
    if not text:
        return ""

    import unicodedata

    folded = unicodedata.normalize("NFKC", str(text)).translate(_SAID_FOLD).casefold()

    return " ".join(folded.split())


def follow_log(who: str, event: str, **kw) -> None:
    """Queue one row; a writer thread appends it. The GUI thread never opens
    the file: on Windows an open waited 10s behind a virus scan of it."""
    global _FLOG_Q
    try:
        row = {"t": round(mono(), 3), "wall": time.strftime("%H:%M:%S"),
               "who": who, "ev": event, **kw}
        line = json.dumps(row, default=str, ensure_ascii=False) + "\n"

        if _FLOG_Q is None:
            with _FLOG_LOCK:
                if _FLOG_Q is None:
                    _FLOG_Q = queue.SimpleQueue()

                    threading.Thread(target=_flog_writer, name="follow-log",
                                     daemon=True).start()
                    atexit.register(_flog_flush)

        _FLOG_Q.put(line)
    except Exception:                                   # noqa: BLE001
        pass


def process_age() -> float | None:
    """Seconds since the OS started this process, the interpreter's own start included."""
    try:
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes

            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            ft = [wintypes.FILETIME() for _ in range(5)]

            if not k.GetProcessTimes(k.GetCurrentProcess(), *map(ctypes.byref, ft[:4])):
                return None

            k.GetSystemTimeAsFileTime(ctypes.byref(ft[4]))

            v = lambda f: (f.dwHighDateTime << 32) | f.dwLowDateTime

            return (v(ft[4]) - v(ft[0])) / 1e7

        with open("/proc/self/stat") as f:
            ticks = int(f.read().rsplit(")", 1)[1].split()[19])

        with open("/proc/uptime") as f:
            return float(f.read().split()[0]) - ticks / os.sysconf("SC_CLK_TCK")
    except Exception:                                   # noqa: BLE001
        return None


def boot_mark(what: str, **kw) -> None:
    """A startup phase into follow.log ("boot" rows), timed from the process's start."""
    age = process_age()

    follow_log("boot", what, age=None if age is None else round(age, 3), **kw)


def _flog_caller(skip: int = 2, depth: int = 4) -> str:
    """Who called, a few frames up, for the follow log. Walked by hand: extract_stack
    read each file's source for lines this never shows, lyrics_gui.py's 1.3MB the first
    time, in the window's first second (2026-12-05)."""
    try:
        f = sys._getframe(skip)
        out = []

        while f is not None and len(out) < depth:
            out.append(f"{f.f_code.co_name}:{f.f_lineno}")

            f = f.f_back

        return " < ".join(out)
    except Exception:                                   # noqa: BLE001
        return "?"
