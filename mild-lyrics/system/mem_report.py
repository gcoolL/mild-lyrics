"""Where this process's memory is, written to mem_report.txt in the cache folder.

Opt-in only: on while a file named mem_report.on sits in the cache folder (12-12).
Each report freezes the window for a moment (every Python object is visited,
and on Windows every heap is walked under its lock), so it never runs unasked.

Three parts:
  * the window's own attributes (and Home's), each with what it alone reaches,
    pictures counted at their pixel size -- what a cache or a held picture costs;
  * Python objects by type, shallow sizes;
  * Windows heaps: bytes in use, bytes committed but free (kept, not given back),
    and the largest blocks in use by size, with a guess at picture dimensions;
    on Linux glibc malloc's own totals (mallinfo2), the same question (12-12).
"""

from __future__ import annotations

import collections
import gc
import os
import sys
import time

MB = 1 << 20


def enabled(cache_dir) -> bool:
    try:
        return (cache_dir / "mem_report.on").exists()
    except Exception:                                       # noqa: BLE001
        return False


def _pic_bytes(o) -> int:
    """Pixel bytes of a QImage / QPixmap, 0 for anything else."""
    name = type(o).__name__

    try:
        if name == "QImage":
            return int(o.sizeInBytes())

        if name == "QPixmap":
            return o.width() * o.height() * max(1, o.depth()) // 8
    except Exception:                                       # noqa: BLE001
        pass

    return 0


def _reach(root, seen: set, budget: list) -> tuple[int, int]:
    """(bytes, pictures' bytes) reachable from `root` not already in `seen`."""
    total = pics = 0
    stack = [root]

    while stack and budget[0] > 0:
        o = stack.pop()
        i = id(o)

        if i in seen:
            continue

        seen.add(i)
        budget[0] -= 1
        if isinstance(o, (type, type(sys), type(_reach))):   # classes, modules, functions: shared code
            continue

        try:
            total += sys.getsizeof(o)
        except Exception:                                   # noqa: BLE001
            pass

        pb = _pic_bytes(o)

        if pb:
            pics += pb
            continue

        if isinstance(o, dict):
            stack.extend(o.keys())
            stack.extend(o.values())
        elif isinstance(o, (list, tuple, set, frozenset, collections.deque)):
            stack.extend(o)
        elif isinstance(o, (str, bytes, bytearray, int, float, bool)) or o is None:
            continue
        else:
            nb = getattr(o, "nbytes", None)                 # numpy arrays

            if isinstance(nb, int) and type(o).__name__ == "ndarray":
                total += nb if getattr(o, "base", None) is None else 0
                continue

            d = getattr(o, "__dict__", None)

            if isinstance(d, dict):
                stack.append(d)

            slots = getattr(type(o), "__slots__", ())

            for s in (slots if isinstance(slots, (tuple, list)) else (slots,)):
                try:
                    stack.append(getattr(o, s))
                except Exception:                           # noqa: BLE001
                    pass

    return total + pics, pics


def _attrs(obj, label: str, seen: set, budget: list, top: int = 25, skip=()) -> list[str]:
    rows = []

    for k, v in list(vars(obj).items()):
        if k in skip:
            continue

        b, p = _reach(v, seen, budget)

        rows.append((b, p, k))

    rows.sort(reverse=True)

    out = [f"-- {label}: attributes by what each alone reaches (MB, of it pictures)"]

    out += [f"   {b / MB:8.2f}  {p / MB:8.2f}  {k}" for b, p, k in rows[:top] if b >= 64 << 10]
    return out


def _by_type(top: int = 20) -> list[str]:
    sizes, counts = collections.Counter(), collections.Counter()

    for o in gc.get_objects():
        t = type(o).__name__

        try:
            sizes[t] += sys.getsizeof(o)
        except Exception:                                   # noqa: BLE001
            pass

        counts[t] += 1

    out = ["-- Python objects the collector tracks, by type (shallow MB, count)"]

    out += [f"   {v / MB:8.2f}  {counts[t]:8d}  {t}" for t, v in sizes.most_common(top)]
    return out


def _heaps() -> list[str]:
    """Each process heap's totals from HeapSummary: allocated, committed, reserved. One call
    a heap, under its lock for a moment. Not HeapWalk: walking the live heap froze the window
    twice (12-12) -- Qt's, the decoder's and the audio's own threads keep allocating through
    the low-fragmentation front end while it is locked, and the walk never finished."""
    if sys.platform.startswith("linux"):
        return _glibc_heaps()

    if os.name != "nt":
        return []

    import ctypes
    from ctypes import wintypes as W

    class Summary(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("cbAllocated", ctypes.c_size_t), ("cbCommitted", ctypes.c_size_t),
                    ("cbReserved", ctypes.c_size_t), ("cbMaxReserve", ctypes.c_size_t)]

    k32 = ctypes.PyDLL("kernel32")                          # the GIL held: see the note above
    k32.GetProcessHeaps.argtypes = [W.DWORD, ctypes.POINTER(W.HANDLE)]
    k32.GetProcessHeaps.restype = W.DWORD
    k32.GetProcessHeap.restype = W.HANDLE

    if not hasattr(k32, "HeapSummary"):
        return ["-- heaps: HeapSummary not on this Windows"]

    k32.HeapSummary.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(Summary)]
    k32.HeapSummary.restype = W.BOOL
    n = k32.GetProcessHeaps(0, None)
    hs = (W.HANDLE * (n + 8))()
    n = k32.GetProcessHeaps(n + 8, hs)
    main = k32.GetProcessHeap()
    out = ["-- Windows heaps (MB): allocated, committed, committed but not allocated"]
    tot_a = tot_c = 0

    for i in range(n):
        sm = Summary()
        sm.cb = ctypes.sizeof(Summary)

        if not k32.HeapSummary(hs[i], 0, ctypes.byref(sm)):
            continue

        tot_a += sm.cbAllocated
        tot_c += sm.cbCommitted
        if sm.cbCommitted >= MB:
            tag = "  (the process heap: malloc, so Python's larger objects and Qt)" if hs[i] == main else ""

            out.append(f"   heap {i:2d}: {sm.cbAllocated / MB:8.1f} {sm.cbCommitted / MB:8.1f} "
                       f"{(sm.cbCommitted - sm.cbAllocated) / MB:8.1f}{tag}")

    out.append(f"   all heaps: {tot_a / MB:.1f} allocated of {tot_c / MB:.1f} committed")
    return out


def _mallinfo():
    """glibc's mallinfo2 as a dict of bytes, or mallinfo's (ints, wrap past 2 GB) where
    there is no mallinfo2 (glibc < 2.33); None off glibc."""
    import ctypes

    names = ("arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks",
             "uordblks", "fordblks", "keepcost")

    try:
        libc = ctypes.CDLL(None)
    except OSError:
        return None

    for fn, t in (("mallinfo2", ctypes.c_size_t), ("mallinfo", ctypes.c_int)):
        f = getattr(libc, fn, None)

        if f is None:
            continue

        class MI(ctypes.Structure):
            _fields_ = [(n, t) for n in names]

        f.restype = MI
        mi = f()

        return {n: int(getattr(mi, n)) & ((1 << 64) - 1 if t is ctypes.c_size_t else 0xFFFFFFFF)
                for n in names}

    return None


def _glibc_heaps() -> list[str]:
    """Linux: glibc malloc's totals -- what Qt and Python's larger objects hold through
    malloc, what it keeps free in its arenas (malloc_trim could give back), and the
    blocks mapped on their own (mmap: back to the system when freed)."""
    mi = _mallinfo()

    if mi is None:
        return ["-- heaps: no glibc mallinfo here"]

    used = mi["uordblks"] + mi["hblkhd"]

    return ["-- glibc malloc (MB): in use, arenas, free in arenas, mapped alone",
            f"   in use {used / MB:.1f}, arenas {mi['arena'] / MB:.1f} (free in them {mi['fordblks'] / MB:.1f}, "
            f"trimmable at the top {mi['keepcost'] / MB:.1f}), mapped alone {mi['hblkhd'] / MB:.1f} "
            f"in {mi['hblks']} blocks"]


def _traced(cache_dir, where: str) -> list[str]:
    """What Python itself holds, where tracemalloc was started at launch (tracemalloc.on,
    mild-lyrics.pyw): the snapshot is saved beside the report (~1.3 s at 1.9M blocks) and
    read outside the app -- filtering and grouping it here took 37 s, past the watchdog."""
    import tracemalloc

    if not tracemalloc.is_tracing():
        return []

    cur, peak = tracemalloc.get_traced_memory()
    name = "mem_trace-" + "".join(c if c.isalnum() else "_" for c in where) + ".snap"

    tracemalloc.take_snapshot().dump(str(cache_dir / name))
    return [f"-- Python allocations (tracemalloc since launch): {cur / MB:.1f} MB live, "
            f"peak {peak / MB:.1f}, the tracer's own {tracemalloc.get_tracemalloc_memory() / MB:.1f}; "
            f"snapshot in {name}"]


def _qt_probe(heap_now) -> list[str]:
    """Qt's own pixmap cache: the heap's allocated bytes before and after emptying it."""
    try:
        from PyQt6.QtGui import QPixmapCache

        a = heap_now()
        limit = QPixmapCache.cacheLimit()

        QPixmapCache.clear()

        b = heap_now()

        return [f"-- QPixmapCache (limit {limit // 1024} MB): emptying it freed {(a - b) / MB:.1f} MB of heap"]
    except Exception as e:                                  # noqa: BLE001
        return [f"-- QPixmapCache not probed: {e}"]


def _heap_allocated() -> int:
    if sys.platform.startswith("linux"):
        mi = _mallinfo()

        return mi["uordblks"] + mi["hblkhd"] if mi else 0

    if os.name != "nt":
        return 0

    import ctypes
    from ctypes import wintypes as W

    class Summary(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("cbAllocated", ctypes.c_size_t), ("cbCommitted", ctypes.c_size_t),
                    ("cbReserved", ctypes.c_size_t), ("cbMaxReserve", ctypes.c_size_t)]

    k32 = ctypes.PyDLL("kernel32")
    k32.GetProcessHeap.restype = W.HANDLE
    k32.HeapSummary.argtypes = [W.HANDLE, W.DWORD, ctypes.POINTER(Summary)]
    sm = Summary()
    sm.cb = ctypes.sizeof(Summary)

    return sm.cbAllocated if k32.HeapSummary(k32.GetProcessHeap(), 0, ctypes.byref(sm)) else 0


def _census(view) -> list[str]:
    """Qt objects by class, to see what builds up between reports: every QObject the
    application or a window reaches as a child (Qt-made ones too), plus every one Python
    holds a wrapper for (parentless players, timers, replies). Also Python and native
    thread counts and the handle count -- a leaked player or audio sink shows there first."""
    out = []

    try:
        from PyQt6.QtCore import QObject
        from PyQt6.QtWidgets import QApplication

        app = QApplication.instance()
        found: dict = {}
        roots = [app] + list(QApplication.topLevelWidgets()) + [view]

        for r in roots:
            if r is None:
                continue

            found[id(r)] = r

            for c in r.findChildren(QObject):
                found[id(c)] = c

        for o in gc.get_objects():
            try:
                if isinstance(o, QObject):
                    found.setdefault(id(o), o)
            except Exception:                               # noqa: BLE001 -- deleted C++ side
                pass

        by = collections.Counter()

        for o in found.values():
            try:
                by[o.metaObject().className()] += 1
            except Exception:                               # noqa: BLE001
                by["(deleted)"] += 1

        out.append(f"-- Qt objects: {len(found)} in all, by class (count)")
        out += [f"   {n:7d}  {c}" for c, n in by.most_common(40)]
    except Exception as e:                                  # noqa: BLE001
        out.append(f"-- Qt objects not counted: {e}")

    import threading

    native = handles = 0

    if os.name == "nt":
        try:
            import ctypes
            from system import proc_stats

            native = proc_stats._snapshot().get(os.getpid(), (0, "", 0))[2]

            from ctypes import wintypes as W

            hc = W.DWORD()
            k32 = ctypes.WinDLL("kernel32")
            k32.GetCurrentProcess.restype = W.HANDLE
            k32.GetProcessHandleCount.argtypes = [W.HANDLE, ctypes.POINTER(W.DWORD)]

            if k32.GetProcessHandleCount(k32.GetCurrentProcess(), ctypes.byref(hc)):
                handles = hc.value
        except Exception:                                   # noqa: BLE001
            pass
    elif sys.platform.startswith("linux"):
        try:                                                # native threads, open fds (Linux's handles)
            with open("/proc/self/status") as f:
                native = next((int(l.split()[1]) for l in f if l.startswith("Threads:")), 0)

            handles = len(os.listdir("/proc/self/fd"))
        except Exception:                                   # noqa: BLE001
            pass

    names = collections.Counter(t.name.rstrip("0123456789-_ ") or "?" for t in threading.enumerate())

    out.append(f"-- threads: {threading.active_count()} Python, {native} native in all; handles {handles}")
    out.append("   Python threads by name: " + ", ".join(f"{n} x{c}" if c > 1 else n
                                                       for n, c in names.most_common()))
    return out


class _Skip(Exception):
    pass


def write(view, cache_dir, where: str) -> None:
    """One report, appended to mem_report.txt."""
    t0 = time.perf_counter()
    lines = [f"===== {time.strftime('%H:%M:%S')}  {where}"]

    try:
        own = view._mem_mb()

        lines.append(f"private {own[0]} MB, working set {own[1]} MB")
    except Exception:                                       # noqa: BLE001
        pass

    if "after" in where:                                    # the state that stays: traced once
        try:
            t1 = time.perf_counter()

            lines += _traced(cache_dir, where)
            if len(lines) > 2:
                lines.append(f"(tracemalloc part took {time.perf_counter() - t1:.2f} s)")
        except Exception as e:                              # noqa: BLE001
            lines.append(f"tracemalloc part failed: {e}")

        lines += _qt_probe(_heap_allocated)

    import tracemalloc

    tracing = tracemalloc.is_tracing()
    frozen = gc.get_freeze_count()

    if not tracing:                     # traced, every allocation of the walk costs more: skipped
        gc.unfreeze()                                       # frozen objects are not listed otherwise

    try:
        if tracing:
            raise _Skip

        home = getattr(view, "_home", None)
        seen: set = {id(view), id(home)}
        budget = [1_500_000]

        if home is not None:                                # Home first: the window reaches it too
            lines += _attrs(home, "Home", seen, budget, top=15)

        lines += _attrs(view, "window", seen, budget, skip=("_home",))
        lines += _by_type()
    except _Skip:
        pass
    finally:
        if frozen and not tracing:
            gc.freeze()

    lines.append(f"(Python part took {time.perf_counter() - t0:.2f} s)")

    t1 = time.perf_counter()

    lines += _census(view)
    lines.append(f"(Qt count took {time.perf_counter() - t1:.2f} s)")
    try:
        lines += _heaps()
    except Exception as e:                                  # noqa: BLE001
        lines.append(f"heaps not read: {e}")

    lines.append(f"(report took {time.perf_counter() - t0:.2f} s)")
    try:
        with open(cache_dir / "mem_report.txt", "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n\n")
    except Exception:                                       # noqa: BLE001
        pass


def write_safe(view, cache_dir, where: str) -> None:
    """write, never raising: an exception out of a Qt slot ends PyQt6's process."""
    try:
        write(view, cache_dir, where)
    except Exception:                                       # noqa: BLE001
        import traceback

        traceback.print_exc()
