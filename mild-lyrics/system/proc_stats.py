"""Per-process CPU, memory and GPU for the debug overlay, as Task Manager shows them.

Which processes: this one's family -- the tree under the topmost of our own ancestors
(the watchdog, when there is one) -- and the trees of any other player or editor
running (TOP). Not a lone worker: a script that imports the player's modules builds
its own named pool, and that is the script's, not the player's (2026-12-08). Each is named as Task Manager names it,
from procname.ROLES.

On Windows, read through ctypes (no psutil in the venv): Toolhelp for the tree,
GetProcessTimes / GetProcessMemoryInfo for CPU and memory, and PDH's "GPU Engine" and
"GPU Process Memory" counters -- the ones Task Manager reads -- for the GPU. On Linux
(2026-12-12), from /proc: stat for the tree, CPU and threads, smaps_rollup for private
memory (Private_Clean + Private_Dirty, as memory_mode.own_memory) and resident, and the
DRM fdinfo (drm-engine-*, drm-resident-*) for the GPU; names from procname.LINUX_NAMES. Sampled
once a second on its own thread, and only while someone asked in the last few seconds:
with the overlay off, nothing runs.
"""

from __future__ import annotations

import os
import sys
import threading
import time

WIN = os.name == "nt"
LINUX = sys.platform.startswith("linux")
EVERY = 1.0          # seconds between samples
IDLE_AFTER = 4.0     # stop sampling when nobody asked for this long
CAP = 40             # a family bigger than this went wrong (see Sampler._family)


# Roles that stand on their own: another player or the editor is shown with its tree.
# The rest (workers, Sing, plugins...) only as children of one of these -- a worker
# pool some script built by importing the player's modules is not the player's.
TOP = ("lyrics", "lyrics-watchdog", "editor", "editor-watchdog")


def _names() -> tuple[dict, set]:
    """(exe file name (lower) -> what Task Manager calls it, exe names of TOP roles)."""
    try:
        import procname

        if LINUX:
            return ({procname.LINUX_NAMES[r]: d for r, (_n, d) in procname.ROLES.items()
                     if r in procname.LINUX_NAMES},
                    {procname.LINUX_NAMES[r] for r in TOP if r in procname.LINUX_NAMES})

        return ({f"{n}.exe".lower(): d for n, d in procname.ROLES.values()},
                {f"{procname.ROLES[r][0]}.exe".lower() for r in TOP if r in procname.ROLES})
    except Exception:                                    # noqa: BLE001
        return {}, set()


if WIN:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)

    class _PE32(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]

    class _PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    *[(n, ctypes.c_size_t) for n in (
                        "PeakWorkingSetSize", "WorkingSetSize",
                        "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                        "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                        "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]]

    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    _k32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_PE32))
    _k32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(_PE32))
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _k32.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(ctypes.c_uint64),) * 4
    _psapi.GetProcessMemoryInfo.argtypes = (wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD)
    _psapi.GetProcessMemoryInfo.restype = wintypes.BOOL

    _INVALID = wintypes.HANDLE(-1).value
    _QUERY_LIMITED = 0x1000

    def _snapshot() -> dict:
        """pid -> (parent pid, exe name, threads)."""
        out = {}
        snap = _k32.CreateToolhelp32Snapshot(2, 0)       # TH32CS_SNAPPROCESS

        if not snap or snap == _INVALID:
            return out

        try:
            pe = _PE32()
            pe.dwSize = ctypes.sizeof(_PE32)
            ok = _k32.Process32FirstW(snap, ctypes.byref(pe))

            while ok:
                out[pe.th32ProcessID] = (pe.th32ParentProcessID, pe.szExeFile, pe.cntThreads)
                ok = _k32.Process32NextW(snap, ctypes.byref(pe))
        finally:
            _k32.CloseHandle(snap)

        return out

    def _times_and_memory(pid: int):
        """(created, cpu 100ns ticks, private bytes, working set) or None."""
        h = _k32.OpenProcess(_QUERY_LIMITED, False, pid)

        if not h:
            return None

        try:
            c, e, k, u = (ctypes.c_uint64() for _ in range(4))

            if not _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e),
                                        ctypes.byref(k), ctypes.byref(u)):
                return None

            pmc = _PMC()
            pmc.cb = ctypes.sizeof(_PMC)
            priv = ws = 0

            if _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                priv, ws = int(pmc.PrivateUsage), int(pmc.WorkingSetSize)

            return c.value, k.value + u.value, priv, ws
        finally:
            _k32.CloseHandle(h)

    def _created(pid: int) -> int | None:
        got = _times_and_memory(pid)

        return got[0] if got else None

    _TREE: dict = {"pid": None, "at": 0.0, "of": {}}    # pid -> created, for TREE_KEPT seconds
    TREE_KEPT = 10.0

    def tree_memory(pid: int | None = None) -> tuple[int, int, int]:
        """(private bytes, working set, processes) of `pid` (this one) and every process
        under it: what memory_mode.own_memory counts on Linux. A child counts only where it
        started after its parent, since a dead parent's pid can be reused (see _family).
        Which processes those are is looked up again every TREE_KEPT seconds: the snapshot
        of every process is most of the 6 ms a full look takes."""
        pid = os.getpid() if pid is None else pid
        now = time.monotonic()
        tree = _TREE

        if tree["pid"] == pid and now - tree["at"] < TREE_KEPT:
            priv = ws = n = 0

            for p, made in tree["of"].items():
                got = _times_and_memory(p)

                if got is not None and got[0] == made:          # still the same process
                    priv, ws, n = priv + got[2], ws + got[3], n + 1

            return priv, ws, n

        kids: dict = {}

        for p, (pp, _exe, _t) in _snapshot().items():
            if p != pp:
                kids.setdefault(pp, []).append(p)

        priv = ws = n = 0
        stack, seen, of = [(pid, None)], set(), {}

        while stack:
            p, parent_made = stack.pop()

            if p in seen:
                continue

            seen.add(p)

            got = _times_and_memory(p)

            if got is None or (parent_made is not None and got[0] < parent_made):
                continue

            of[p] = got[0]
            priv, ws, n = priv + got[2], ws + got[3], n + 1

            stack += [(k, got[0]) for k in kids.get(p, ())]

        tree.update(pid=pid, at=now, of=of)
        return priv, ws, n

    class _Gpu:
        """Task Manager's GPU columns, from PDH: per pid the busiest engine's
        utilisation, and dedicated + shared GPU memory."""

        class _Item(ctypes.Structure):
            _fields_ = [("name", wintypes.LPWSTR), ("status", wintypes.DWORD),
                        ("value", ctypes.c_double)]       # union, 8-aligned

        def __init__(self) -> None:
            self.ok = False

            try:
                self._pdh = pdh = ctypes.WinDLL("pdh")
                pdh.PdhOpenQueryW.argtypes = (wintypes.LPCWSTR, ctypes.c_size_t,
                                              ctypes.POINTER(wintypes.HANDLE))
                pdh.PdhAddEnglishCounterW.argtypes = (wintypes.HANDLE, wintypes.LPCWSTR,
                                                      ctypes.c_size_t,
                                                      ctypes.POINTER(wintypes.HANDLE))
                pdh.PdhCollectQueryData.argtypes = (wintypes.HANDLE,)
                pdh.PdhGetFormattedCounterArrayW.argtypes = (
                    wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                    ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p)
                pdh.PdhCloseQuery.argtypes = (wintypes.HANDLE,)
                self._q = wintypes.HANDLE()

                if pdh.PdhOpenQueryW(None, 0, ctypes.byref(self._q)) != 0:
                    return

                self._c = {}

                for key, path in (("eng", r"\GPU Engine(*)\Utilization Percentage"),
                                  ("ded", r"\GPU Process Memory(*)\Dedicated Usage"),
                                  ("sha", r"\GPU Process Memory(*)\Shared Usage")):
                    h = wintypes.HANDLE()

                    if pdh.PdhAddEnglishCounterW(self._q, path, 0, ctypes.byref(h)) == 0:
                        self._c[key] = h

                pdh.PdhCollectQueryData(self._q)

                self.ok = bool(self._c)
            except Exception:                            # noqa: BLE001
                self.ok = False

        def _array(self, h) -> list:
            pdh = self._pdh
            size, count = wintypes.DWORD(0), wintypes.DWORD(0)
            fmt = 0x200 | 0x8000                         # DOUBLE | NOCAP100

            pdh.PdhGetFormattedCounterArrayW(h, fmt, ctypes.byref(size), ctypes.byref(count), None)
            if not size.value:
                return []

            buf = ctypes.create_string_buffer(size.value)

            if pdh.PdhGetFormattedCounterArrayW(h, fmt, ctypes.byref(size),
                                                ctypes.byref(count), buf) != 0:
                return []

            items = ctypes.cast(buf, ctypes.POINTER(self._Item))

            return [(items[i].name or "", items[i].value)
                    for i in range(count.value) if items[i].status in (0, 1)]

        @staticmethod
        def _pid(name: str) -> int | None:
            if not name.startswith("pid_"):
                return None

            try:
                return int(name[4:].split("_", 1)[0])
            except ValueError:
                return None

        def sample(self) -> dict:
            """pid -> (busiest engine %, dedicated bytes, shared bytes)."""
            if not self.ok or self._pdh.PdhCollectQueryData(self._q) != 0:
                return {}

            out: dict = {}
            busy: dict = {}

            for name, v in self._array(self._c["eng"]) if "eng" in self._c else ():
                pid = self._pid(name)

                if pid is not None:
                    # Task Manager: per engine type summed over its instances, the busiest type shown.
                    etype = name.rsplit("engtype_", 1)[-1]

                    busy.setdefault(pid, {}).setdefault(etype, 0.0)
                    busy[pid][etype] += v

            for pid, per in busy.items():
                out[pid] = [min(100.0, max(per.values())), 0.0, 0.0]

            for slot, key in ((1, "ded"), (2, "sha")):
                for name, v in self._array(self._c[key]) if key in self._c else ():
                    pid = self._pid(name)

                    if pid is not None:
                        out.setdefault(pid, [0.0, 0.0, 0.0])[slot] += v

            return out


if LINUX:
    _TICK = os.sysconf("SC_CLK_TCK") or 100

    def _stat(pid: int):
        """(ppid, comm, threads, start ticks, utime + stime ticks) from /proc/<pid>/stat."""
        with open(f"/proc/{pid}/stat", "rb") as f:
            raw = f.read().decode("utf-8", "replace")

        lp, rp = raw.find("("), raw.rfind(")")
        rest = raw[rp + 2:].split()                     # field 3 (state) onwards

        return (int(rest[1]), raw[lp + 1:rp], int(rest[17]), int(rest[19]),
                int(rest[11]) + int(rest[12]))

    def _snapshot() -> dict:
        """pid -> (parent pid, comm, threads)."""
        out = {}

        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    ppid, comm, threads, _s, _c = _stat(int(d))
                    out[int(d)] = (ppid, comm, threads)
                except (OSError, ValueError, IndexError):
                    continue

        return out

    def _created(pid: int) -> int | None:
        """When it started, without its memory: smaps_rollup takes ~10 ms at 500 MB, and holds
        that process's page faults up meanwhile."""
        try:
            return _stat(pid)[3]
        except (OSError, ValueError, IndexError):
            return None

    def _times_and_memory(pid: int):
        """(created, cpu 100ns ticks, private bytes, resident) or None: the same units as on
        Windows, so the sampler's sums hold. Created is the start time in clock ticks."""
        try:
            _pp, _c, _t, start, cpu = _stat(pid)
        except (OSError, ValueError, IndexError):
            return None

        priv = res = 0

        try:
            with open(f"/proc/{pid}/smaps_rollup") as f:
                for line in f:
                    k, _, v = line.partition(":")

                    if k in ("Private_Clean", "Private_Dirty"):
                        priv += int(v.split()[0]) << 10
                    elif k == "Rss":
                        res = int(v.split()[0]) << 10
        except (OSError, ValueError):
            try:
                with open(f"/proc/{pid}/statm") as f:
                    res = priv = int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
            except (OSError, ValueError):
                pass

        return start, cpu * 10_000_000 // _TICK, priv, res

    def tree_memory(pid: int | None = None) -> tuple[int, int, int]:
        """(private bytes, resident, processes) of `pid` (this one) and every process under it."""
        from system import memory_mode

        pid = os.getpid() if pid is None else pid
        n = len(memory_mode._descendants(pid))
        own, res = memory_mode._linux_own(pid)

        return own, res, n

    class _Gpu:
        """Per pid the busiest DRM engine's share of the last interval, and GPU memory, from
        /proc/<pid>/fdinfo (i915, xe, amdgpu, nouveau...: drm-usage-stats). One DRM client
        can sit behind several fds: counted once, by drm-client-id."""

        _UNIT = {"KiB": 1 << 10, "MiB": 1 << 20, "GiB": 1 << 30, "": 1}

        def __init__(self) -> None:
            self.ok = os.path.isdir("/dev/dri")
            self._prev: dict = {}      # (pid, client, engine) -> ns
            self._at = 0.0
            self.pids: set = set()     # whose fdinfo to read: set by the sampler (the family)

        def _clients(self, pid: int) -> dict:
            """client id -> {"eng": {engine: ns}, "mem": bytes}."""
            out: dict = {}
            base = f"/proc/{pid}/fd"

            try:
                fds = os.listdir(base)
            except OSError:
                return out

            for fd in fds:
                try:
                    if not os.readlink(f"{base}/{fd}").startswith("/dev/dri/"):
                        continue

                    with open(f"/proc/{pid}/fdinfo/{fd}") as f:
                        lines = f.read().splitlines()
                except OSError:
                    continue

                info = dict(line.split(":", 1) for line in lines if ":" in line)
                cid = info.get("drm-client-id", "").strip()

                if not cid or cid in out:
                    continue

                eng, mem = {}, 0

                for k, v in info.items():
                    v = v.split()

                    if not v:
                        continue

                    try:
                        if k.startswith("drm-engine-") and not k.startswith("drm-engine-capacity"):
                            eng[k[11:]] = int(v[0])
                        elif k.startswith("drm-resident-"):
                            mem += int(v[0]) * self._UNIT.get(v[1] if len(v) > 1 else "", 1)
                    except ValueError:
                        continue

                out[cid] = {"eng": eng, "mem": mem}

            return out

        def sample(self) -> dict:
            """pid -> (busiest engine %, 0, resident GPU bytes): shared memory on an iGPU."""
            if not self.ok:
                return {}

            now = time.monotonic()
            gap_ns = (now - self._at) * 1e9 if self._at else 0.0
            out, prev = {}, {}

            for pid in self.pids:
                busy: dict = {}
                mem = 0

                for cid, c in self._clients(pid).items():
                    mem += c["mem"]
                    for e, ns in c["eng"].items():
                        key = (pid, cid, e)
                        prev[key] = ns
                        old = self._prev.get(key)

                        if old is not None and gap_ns > 0 and ns >= old:
                            busy[e] = busy.get(e, 0.0) + (ns - old) / gap_ns * 100.0

                if busy or mem:
                    out[pid] = (min(100.0, max(busy.values(), default=0.0)), 0.0, float(mem))

            self._prev, self._at = prev, now

            return out


class Sampler:
    """Samples on its own thread while asked; `latest()` returns the last sample."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._asked = 0.0
        self._thread: threading.Thread | None = None
        self._rows: list = []
        self._prev: dict = {}          # pid -> (created, cpu ticks, when)
        self._names = None
        self._top: set = set()
        self._gpu = None
        self._ncpu = os.cpu_count() or 1

    def latest(self) -> list:
        """[{name, pid, me, cpu, priv, ws, gpu, gmem, threads}], busiest first; [] where
        neither Windows nor Linux."""
        if not (WIN or LINUX):
            return []

        with self._lock:
            self._asked = time.monotonic()

            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="proc-stats", daemon=True)

                self._thread.start()

            return list(self._rows)

    def _run(self) -> None:
        if self._names is None:
            self._names, self._top = _names()

        if self._gpu is None:
            self._gpu = _Gpu()

        while time.monotonic() - self._asked < IDLE_AFTER:
            try:
                rows = self._sample()

                with self._lock:
                    self._rows = rows
            except Exception:                            # noqa: BLE001
                pass

            time.sleep(EVERY)

        with self._lock:
            self._prev.clear()

    def _family(self, procs: dict) -> set:
        """The player's tree, and any other player's or editor's.

        Parent pids are only numbers: a parent that exited leaves its pid free for any
        program to take, and a walk through it adopted that program's whole tree (all 59
        of the session's processes, 2026-12-08). So a step up or down is taken only to a
        process that started before its child, up only through our own programs and
        Python, and a family past CAP is not believed: the named processes alone then."""
        me = os.getpid()
        ours = set(self._names)
        pythons = {"python.exe", "pythonw.exe", "python", "python3",
                   f"python3.{sys.version_info[1]}"}
        born: dict = {}

        def made(pid: int):
            if pid not in born:
                born[pid] = _created(pid)

            return born[pid]

        def parent_of(pid: int) -> bool:
            """Whether procs' parent of `pid` really is its parent (started first)."""
            ppid = procs[pid][0]
            a, b = made(ppid), made(pid)

            return a is not None and b is not None and a <= b

        root, seen = me, {me}

        while root in procs:
            parent = procs[root][0]

            if parent in seen or parent not in procs or not parent_of(root):
                break

            exe = procs[parent][1].lower()

            if exe not in ours and exe not in pythons:
                break

            root = parent

            seen.add(parent)

        # Other players / editors running now, each from the top of its own tree.
        roots = {root} | {pid for pid, (ppid, exe, _t) in procs.items()
                          if exe.lower() in self._top
                          and not (procs.get(ppid, (0, ""))[1].lower() in self._top
                                   and parent_of(pid))}
        family = set(roots)
        kids: dict = {}

        for pid, (ppid, _exe, _t) in procs.items():
            if pid != ppid:
                kids.setdefault(ppid, []).append(pid)

        stack = list(roots)

        while stack:
            for kid in kids.get(stack.pop(), ()):
                if kid not in family and kid != 0 and parent_of(kid):
                    family.add(kid)
                    stack.append(kid)

        if len(family) > CAP:
            family = {me} | {pid for pid, (_p, exe, _t) in procs.items() if exe.lower() in ours}

        return family

    def _sample(self) -> list:
        procs = _snapshot()
        family = self._family(procs)

        if LINUX and self._gpu:
            self._gpu.pids = family

        gpu = self._gpu.sample() if self._gpu else {}
        now = time.monotonic()
        me = os.getpid()
        rows, prev = [], {}

        for pid in family:
            got = _times_and_memory(pid)

            if got is None:
                continue

            made, ticks, priv, ws = got
            cpu = None
            old = self._prev.get(pid)

            if old and old[0] == made and now > old[2]:
                cpu = (ticks - old[1]) / 1e7 / (now - old[2]) / self._ncpu * 100.0

            prev[pid] = (made, ticks, now)
            ppid, exe, threads = procs[pid]
            g = gpu.get(pid, (0.0, 0.0, 0.0))

            rows.append({"pid": pid, "ppid": ppid, "me": pid == me,
                         "name": self._names.get(exe.lower(), exe),
                         "cpu": cpu, "priv": priv, "ws": ws, "threads": threads,
                         "gpu": g[0], "gmem": g[1] + g[2]})

        self._prev = prev

        rows.sort(key=lambda r: (not r["me"], -(r["cpu"] or 0.0), -r["priv"]))
        return rows


SAMPLER = Sampler()
