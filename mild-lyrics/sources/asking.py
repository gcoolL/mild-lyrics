"""Who is asking, whether they still want the answer, and what went wrong: a walk's cancel
token, its faults and its trace; one ask shared by many callers, several run side by side.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import threading
import time
import urllib.error

from .judging import wordless

TIMEOUT = 8.0


_WALK = threading.local()


def _walking() -> bool:
    """Whether this thread's walk is still wanted; True where nobody said.
    Never raises."""
    alive = getattr(_WALK, "alive", None)

    if alive is None:
        return True

    try:
        return bool(alive())
    except Exception:                                    # noqa: BLE001
        return True


def _latched(alive):
    """A walk's cancel token, made final: once told no it stays told and stores
    nothing, so a blink of "not wanted" cannot leave a half answer on disk."""
    if alive is None:
        return None

    gone: list = []

    def still() -> bool:
        if gone:
            return False

        try:
            ok = bool(alive())
        except Exception:                                # noqa: BLE001
            ok = True

        if not ok:
            gone.append(True)

        return ok

    return still


def _under(alive, fn, faults=None, who=None, people=None):
    """`fn`, run as part of the walk `alive` speaks for; `people` rides along
    for from_unison, which chooses before the walk sees anything."""
    was = (getattr(_WALK, "alive", None), getattr(_WALK, "faults", None),
           getattr(_WALK, "who", ""), getattr(_WALK, "people", None))
    _WALK.alive = alive

    if faults is not None:
        _WALK.faults = faults

    if who is not None:
        _WALK.who = who

    if people is not None:
        _WALK.people = people

    try:
        return fn()
    finally:
        _WALK.alive, _WALK.faults, _WALK.who, _WALK.people = was


MISSED = {404}


def _why(exc: BaseException, limit: float = TIMEOUT) -> str:
    """One short line for what a request did instead of answering."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"

    inner = getattr(exc, "reason", None)

    if isinstance(inner, BaseException):
        exc, inner = inner, getattr(inner, "reason", None)

    if isinstance(exc, TimeoutError):
        return f"timed out after {limit:g}s"

    return str(inner or exc).strip() or type(exc).__name__


def _blamed(why: str, whom: str = "") -> None:
    """File one failure against whoever the walk is asking, keeping only the
    first; `whom` names it where the walk has not."""
    faults = getattr(_WALK, "faults", None)
    who = getattr(_WALK, "who", "") or whom

    if faults is not None and who:
        faults.setdefault(who, why)

    _WALK.blamed = getattr(_WALK, "blamed", 0) + 1     # counted on this thread; see _lrcred_fetch


# Told about every provider a walk asks, as TRACE(tid, name, seconds, answer,
# why) -- `why` the fault filed against it, or "". Set by the player's debug
# overlay; see debug_hud. Called on the walk's own threads, and never allowed
# to break the walk.
TRACE = None


def _asks(name: str, fn, tid: str = ""):
    """`fn`, with whatever it does to the network filed under `name`.

    `tid` is only for TRACE: a blend's nested ask for its donor passes none,
    and is counted in the blend's own time.
    """
    tell = TRACE if tid else None
    ask = fn

    def fn():
        """A note saying there are no words is no answer: see wordless."""
        got = ask()

        return None if wordless(got) else got

    if tell is None:
        return _under(getattr(_WALK, "alive", None), fn, who=name)

    began, got, why = time.perf_counter(), None, ""
    part = {"name": name, "told": False,
            "tell": lambda who, secs, doc, why: tell(tid, who, secs, doc, why)}
    was, _WALK.part = getattr(_WALK, "part", None), part

    try:
        got = _under(getattr(_WALK, "alive", None), fn, who=name)
    except Exception as e:                               # noqa: BLE001
        why = _why(e)

        raise
    finally:
        _WALK.part = was
        why = why or (getattr(_WALK, "faults", None) or {}).get(name, "")

        try:
            if not part["told"]:
                tell(tid, name, time.perf_counter() - began, got, why)

        except Exception:                                # noqa: BLE001
            pass

    return got


# The doors a provider reports to TRACE one by one rather than as itself, in
# the order it asks them. See _door.
PROVIDER_PARTS = {"bini": ("lrc.red", "bini")}


def _door(provider: str, name: str, fn):
    """`fn`, one door of `provider`, traced under its own `name` when the walk
    asks `provider` itself; its fault is then handed on to the provider's."""
    part = getattr(_WALK, "part", None)

    if not part or part["name"] != provider:
        return fn()

    outer, mine = getattr(_WALK, "faults", None), {}
    began, got, why = time.perf_counter(), None, ""

    try:
        got = _under(getattr(_WALK, "alive", None), fn, faults=mine, who=provider)
    except Exception as e:                               # noqa: BLE001
        why = _why(e)

        raise
    finally:
        if outer is not None:
            for k, v in mine.items():
                outer.setdefault(k, v)

        part["told"] = True

        try:
            part["tell"](name, time.perf_counter() - began,
                         None if wordless(got) else got, why or mine.get(provider, ""))
        except Exception:                                # noqa: BLE001
            pass

    return got


_ONCE: dict = {}
_ONCE_LOCK = threading.Lock()
ONCE_TTL = 25.0


def _waited(done, limit: float) -> bool:
    """Another caller's answer, waited for -- unless this walk is dropped.

    A flat wait here was the longest single stall in the chain: TIMEOUT * 3,
    spent on an answer for a track the user had already skipped past, while
    the walk for the one they were listening to sat behind it.
    """
    end = time.monotonic() + limit

    while True:
        left = end - time.monotonic()

        if left <= 0:
            return False

        if done.wait(min(0.25, left)):
            return True

        if not _walking():
            return False


def _once(key: tuple, fn):
    """Ask an upstream once however many callers want it: later callers wait on the first; kept
    ONCE_TTL; each gets a copy of a document. A failure is filed against every one of them: an
    empty answer with no fault would be kept as "has nothing" (MISS_TTL)."""
    import copy

    now = time.time()

    with _ONCE_LOCK:
        for k, rec in [(k, r) for k, r in _ONCE.items() if now - r["at"] > ONCE_TTL]:
            _ONCE.pop(k, None)

        rec, mine = _ONCE.get(key), False

        if rec is None:
            rec = {"at": now, "done": threading.Event(), "value": None, "why": ""}
            _ONCE[key], mine = rec, True

    if mine:
        faults: dict = {}
        outer = getattr(_WALK, "faults", None)

        try:
            rec["value"] = _under(getattr(_WALK, "alive", None), fn, faults=faults)
        except Exception as e:                           # noqa: BLE001
            rec["why"] = _why(e)

            raise
        finally:
            if rec["value"] is None:
                rec["why"] = rec["why"] or next(iter(faults.values()), "")

            if outer is not None:
                for who, why in faults.items():
                    outer.setdefault(who, why)

            rec["done"].set()

            if rec["value"] is None and not _walking():
                with _ONCE_LOCK:
                    if _ONCE.get(key) is rec:
                        _ONCE.pop(key, None)

    elif not _waited(rec["done"], TIMEOUT * 3):
        return fn() if _walking() else None

    got = rec["value"]

    if not mine and got is None and rec["why"]:
        _blamed(rec["why"])

    return copy.deepcopy(got) if isinstance(got, dict) else got


def _guarded(each):
    """guard(key, thunk) for a pool's threads: runs the thunk as part of the asking walk, files what
    it raises against `key`, and tells `each(key, value)` as it lands."""
    alive = getattr(_WALK, "alive", None)
    faults = getattr(_WALK, "faults", None)
    who = getattr(_WALK, "who", "")
    people = getattr(_WALK, "people", None)

    def guard(k, fn):
        got = None

        try:
            got = _under(alive, fn, faults, who, people)
        except Exception as e:                           # noqa: BLE001
            why = _why(e)

            _under(alive, lambda: _blamed(why, k), faults, who, people)

        if each is not None:
            try:
                each(k, got)
            except Exception:                            # noqa: BLE001
                pass

        return got

    return guard


def _parallel(jobs: dict, each=None) -> dict:
    """Run {key: thunk} at once and return {key: result} (None for a raise);
    `each(key, value)` hears each as it lands."""
    if not jobs:
        return {}

    guard = _guarded(each)

    if len(jobs) == 1:
        (k, fn), = jobs.items()

        return {k: guard(k, fn)}

    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {k: pool.submit(guard, k, fn) for k, fn in jobs.items()}

        return {k: f.result() for k, f in futures.items()}


class _Fan:
    """Jobs already running and what they have answered so far, so a round can
    be read early and stragglers collected later."""

    def __init__(self, pool, futures: dict, order: list) -> None:
        self._pool, self._futures, self._order = pool, futures, order

    def so_far(self, hold: float) -> dict:
        """What has landed within `hold` seconds, waiting no longer than that.

        A dropped walk stops the waiting early, the same way _waited does:
        the answer is nobody's now, and the thread is wanted for the track
        the user did move to.
        """
        from concurrent.futures import wait

        end = time.monotonic() + max(0.0, hold)

        while True:
            left = end - time.monotonic()
            outstanding = [f for f in self._futures if not f.done()]

            if left <= 0 or not outstanding or not _walking():
                break

            wait(outstanding, timeout=min(0.25, left))

        return {self._futures[f]: f.result()
                for f in self._futures if f.done()}

    def all(self) -> dict:
        """Every job, waited out. A row for each, None where nothing came."""
        out = {}

        for f, k in self._futures.items():
            out[k] = f.result()

        self._pool.shutdown(wait=True)

        return {k: out.get(k) for k in self._order}


def _fan(jobs: dict, each=None) -> "_Fan":
    """`jobs` started at once and returned still running; the caller closes the
    pool (see _Fan.all)."""
    from concurrent.futures import ThreadPoolExecutor

    guard = _guarded(each)
    pool = ThreadPoolExecutor(max_workers=max(1, len(jobs)))
    futures = {pool.submit(guard, k, fn): k for k, fn in jobs.items()}

    return _Fan(pool, futures, list(jobs))
