"""Small jobs off the GUI thread, on one thread that is always there (starting a thread waits
until it runs, several ms while others are busy), and kept files written whole."""

from __future__ import annotations

import atexit
import heapq
import itertools
import json
import pathlib
import queue
import threading
import time

_q: queue.SimpleQueue = queue.SimpleQueue()
_lock = threading.Lock()
_thread: threading.Thread | None = None
_n = itertools.count()


ROWS = 100      # rows of a big file made into JSON in one go: under a millisecond


def json_text(d, row=None) -> str:
    """json.dumps(d), letter for letter, some rows at a time: made in one call, streams.json held
    every other thread up for 44 ms. `row`: what to write for (key, value) of a dict."""
    plain = isinstance(d, dict)
    rows = list(d.items()) if plain else list(d)

    if row is not None:
        make = lambda some: {k: row(k, v) for k, v in some}
    else:
        make = dict if plain else list

    text = ", ".join(json.dumps(make(rows[i:i + ROWS]))[1:-1] for i in range(0, len(rows), ROWS))

    return "{" + text + "}" if plain else "[" + text + "]"


def keep(path, text: str) -> None:
    """A kept file written beside itself and then put in place, so a stop midway leaves the old one
    whole; not written where it cannot be. One at a time per file: the caller holds its lock."""
    path = pathlib.Path(path)
    tmp = path.with_name(path.name + ".tmp")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _run(job) -> None:
    try:
        job()
    except Exception:                                    # noqa: BLE001 -- the next one still has to run
        pass


def _loop() -> None:
    due: list = []                      # (when, order, job)

    while True:
        try:
            # pushed straight on: a name here would hold the last job's data while waiting for the next
            heapq.heappush(due, _q.get(timeout=max(0.0, due[0][0] - time.monotonic())) if due else _q.get())
        except queue.Empty:
            pass

        while due and due[0][0] <= time.monotonic():
            _run(heapq.heappop(due)[2])


def soon(job, after: float = 0.0) -> None:
    """`job()` on the chores' thread, `after` seconds from now, in the order asked for."""
    global _thread
    if _thread is None:
        with _lock:
            if _thread is None:
                _thread = threading.Thread(target=_loop, name="chores", daemon=True)

                _thread.start()
                atexit.register(finish)

    _q.put((time.monotonic() + after, next(_n), job))


def finish(wait: float = 2.0) -> None:
    """What was asked for with no delay is done when this returns (at exit; `wait` s at most)."""
    if _thread is None or not _thread.is_alive() or threading.current_thread() is _thread:
        return

    done = threading.Event()

    _q.put((time.monotonic(), next(_n), done.set))
    done.wait(wait)
