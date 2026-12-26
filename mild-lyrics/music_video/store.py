"""Whole videos cut to the song's clock with ffmpeg and kept on disk."""

from __future__ import annotations

import atexit
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time

from PyQt6.QtCore import pyqtSignal, QObject

import noconsole
from drawing import frame_clock as FCK
from . import common
from .common import keep_json, log, NVIDIA
from .segments import (
    CHUNK, clip, covered, cuts_of, GROUP, HEAD, head_plan, index_of, KEEP_BYTES, needed,
    plan_key, song_order, SPEED,
)
from .streams import stream

_TOOLS: dict = {}


def _tool(name: str) -> str | None:
    """Where a program is, looked for once a run."""
    if name not in _TOOLS:
        _TOOLS[name] = shutil.which(name)

    return _TOOLS[name]


def can_build() -> bool:
    """ffmpeg and ffprobe at hand (Windows may have neither): else whole videos, sought at cuts."""
    return bool(_tool("ffmpeg") and _tool("ffprobe"))


_SLOW_CPUS: list = []


def _slow_cpus() -> set | None:
    """A hybrid CPU's efficiency cores (Linux: those whose top clock is well under the fastest's),
    or None where every core is alike. Read once, in the app, not in the forked child."""
    if not _SLOW_CPUS:
        got = None

        try:
            mine = os.sched_getaffinity(0)
            top = {}

            for c in mine:
                p = pathlib.Path(f"/sys/devices/system/cpu/cpu{c}/cpufreq/cpuinfo_max_freq")
                top[c] = int(p.read_text().strip())

            hi = max(top.values())
            slow = {c for c, f in top.items() if f < 0.85 * hi}        # (AMD's preferred cores differ by a few %)
            got = slow if slow and slow != mine else None
        except Exception:                                # noqa: BLE001
            got = None

        _SLOW_CPUS.append(got)

    return _SLOW_CPUS[0]


def _quiet() -> dict:
    """Low priority and no console window, for ffmpeg. On Linux SCHED_IDLE on the E-cores only: at nice 19
    alone a build slowed the GUI thread 1.75-2.5x (2026-12-13)."""
    if sys.platform == "win32":
        return {"creationflags": 0x00004000 | 0x08000000}     # BELOW_NORMAL, NO_WINDOW

    slow = _slow_cpus() if sys.platform.startswith("linux") else None

    def pre():
        os.nice(19)
        try:
            os.sched_setscheduler(0, os.SCHED_IDLE, os.sched_param(0))
        except (AttributeError, OSError):
            pass

        if slow:
            try:
                os.sched_setaffinity(0, slow)
            except OSError:
                pass

    return {"preexec_fn": pre}


_AT_WORK: set = set()       # the ffmpegs and ffprobes running now
_OVER = threading.Event()   # the app is closing


def _quietly(args: list, timeout: float, **how) -> subprocess.CompletedProcess:
    """subprocess.run out of the GUI's way (_quiet), its output caught; ended with the app if it
    is still at it then (_end_tools), or a build ran on for minutes after."""
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **_quiet(), **how) as p:
        _AT_WORK.add(p)
        if _OVER.is_set():
            p.kill()

        try:
            out, err = p.communicate(timeout=timeout)
        except BaseException:
            p.kill()
            raise
        finally:
            _AT_WORK.discard(p)

    return subprocess.CompletedProcess(args, p.returncode, out, err)


@atexit.register
def _end_tools() -> None:
    _OVER.set()

    for p in list(_AT_WORK):
        p.kill()


RATES = ["24000/1001", "24/1", "25/1", "30000/1001", "30/1", "48/1", "50/1", "60000/1001", "60/1"]


def probe(path, at: float = 0.0) -> tuple[int, int, str] | None:
    """(width, height, frame rate as ffmpeg writes it) of a video file. A parts file has no rate
    to read up front, so it is told from frame times one second at `at` (a part it has)."""

    def ask(*args) -> list[str]:
        return _quietly([_tool("ffprobe"), "-v", "error", "-select_streams", "v:0", *args, "-of", "csv=p=0",
                         noconsole.real_path(path)], timeout=30, text=True).stdout.split()

    try:
        w, h, fps = ask("-show_entries", "stream=width,height,avg_frame_rate")[0].split(",")[:3]
        w, h = int(w), int(h)

        if fps.startswith("0/") or not 1.0 <= _rate(fps) <= 121.0:
            ts = sorted(float(t.strip(",")) for t in ask("-read_intervals", f"{at:.3f}%+1", "-show_entries", "frame=pts_time")
                        if t.strip(","))
            gaps = sorted(b - a for a, b in zip(ts, ts[1:]) if b > a)

            if not gaps:
                return None

            fps = min(RATES, key=lambda r: abs(_rate(r) - 1.0 / gaps[len(gaps) // 2]))

        return (w, h, fps) if w > 0 and h > 0 else None
    except Exception:                                    # noqa: BLE001
        return None


def _rate(fps: str) -> float:
    n, _s, d = fps.partition("/")

    return float(n) / float(d or 1)


def build_args(src, ps: list, out, w: int, h: int, fps: str, codec: str = "libx264") -> list[str]:
    """ffmpeg's arguments for a song-clock file: each stretch cut exactly out of `src`, black
    where the video has nothing, one after the other for the song's whole length."""
    ow = max(2, min(common.WIDE, w) // 2 * 2)
    oh = max(2, round(h * ow / w / 2) * 2)
    args, graph, labels, k = [_tool("ffmpeg") or "ffmpeg", "-v", "error", "-y"], [], [], 0
    # Each stretch is an input with a decoder of its own, by default a thread per core each. Linux:
    # one thread each, on the E-cores (_quiet). 2026-12-13: about 2.4x the build time, and the GUI
    # thread no slower while it runs, against 1.7-2.1x slower with ffmpeg's own thread counts.
    lin = sys.platform.startswith("linux")
    dec = ["-threads", "1"] if lin else []
    made = ["-threads", "1", "-filter_complex_threads", "1"] if lin else ["-threads", "2"]

    for i, (a, b, d) in enumerate(ps):
        if d is None:
            graph.append(f"color=c=black:s={ow}x{oh}:r={fps}:d={b - a:.3f}[p{i}]")
        else:
            args += [*dec, "-ss", f"{a + d:.3f}", "-t", f"{b - a:.3f}", "-i", noconsole.real_path(src)]
            graph.append(f"[{k}:v]scale={ow}:{oh},fps={fps},setsar=1,format=yuv420p,setpts=PTS-STARTPTS[p{i}]")
            k += 1

        labels.append(f"[p{i}]")

    graph.append("".join(labels) + f"concat=n={len(ps)}:v=1:a=0[o]")

    enc = {"h264_nvenc": ["-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-bf", "0",
                          "-maxrate", str(ow * oh * 3), "-bufsize", str(ow * oh * 6)],
           "libx264": ["-preset", "veryfast", "-crf", "26"],
           "mpeg4": ["-q:v", "5"]}[codec]

    return args + ["-filter_complex", ";".join(graph), "-map", "[o]", "-c:v", codec, *enc,
                   "-g", str(max(1, round(_rate(fps)))), "-an", *made, "-movflags", "+faststart", "-f", "mp4", noconsole.real_path(out)]


def build(src, ps: list, out) -> bool:
    """Write the song-clock file (a keyframe a second, so a seek lands at once)."""
    got = probe(src, next((a + d for a, b, d in ps if d is not None), 0.0))

    if got is None or not covered(ps):
        log("build-error", why="probe" if got is None else "not covered")
        return False

    # (Fedora's ffmpeg is built without x264)
    for codec in (*(("h264_nvenc",) if NVIDIA else ()), "libx264", "mpeg4"):
        try:
            # Linux builds one-threaded on the E-cores: 1080p60 ran ~0.9x the song's length
            # (2026-12-14), so a long video at a fixed 600s was killed and begun again as mpeg4.
            r = _quietly(build_args(src, ps, out, *got, codec=codec), timeout=max(600.0, 3.0 * ps[-1][1]))
        except Exception:                                # noqa: BLE001
            continue

        if r.returncode == 0 and pathlib.Path(out).exists() and pathlib.Path(out).stat().st_size > 0:
            return True

        log("build-error", codec=codec, code=r.returncode,
            err=(r.stderr or b"").decode("utf-8", "replace").strip()[-300:])

    return False


TRIES = 3                  # a fetch or build that failed this often is not tried again this run


class Store(QObject):
    """The current song's video and the next one's on disk, fetched at a capped speed: a job (vid, pieces) is
    the parts the song uses built into a song-clock file, a bare vid (no ffmpeg) the whole video. `ready(key)`
    once one is done; `head(key)` says a file of the current song's next stretch is up before that."""

    ready = pyqtSignal(str)
    head = pyqtSignal(str)

    def __init__(self, folder: pathlib.Path) -> None:
        super().__init__()

        self.folder = folder
        self.speed = SPEED
        self.want: list = []
        self.tries: dict = {}            # key -> failed attempts; given up on at TRIES
        self.at = None                   # (song position, FCK.mono, playing) of the current song: set by the window
        self.seen = None                 # bytes/s fetches have been getting
        self.build_rate = (0.3 if sys.platform.startswith("linux")      # build seconds per song second (measured
                           else 0.06)    # 0.03-0.05 here, 10-28; Linux one-thread builds 0.26-0.3, 12-13)
        self._heads: dict = {}           # key -> the thread building its head file
        self._cv = threading.Condition()

        try:
            self.lengths = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            self.lengths = {}

        threading.Thread(target=self._run, daemon=True, name="video-store").start()

    def _whole(self, vid: str, end: str = "mp4") -> pathlib.Path:
        """The whole video's file, by size: a copy fetched smaller is not the sharp one, and a
        part download resumes by its length."""
        return self.folder / (f"{vid}.1080.{end}" if common.WIDE > 1280 else f"{vid}.{end}")

    def path(self, vid: str) -> pathlib.Path | None:
        p = self._whole(vid)

        return p if vid and p.exists() else None

    def length(self, vid: str) -> float:
        return float(self.lengths.get(vid) or 0.0)

    def song_path(self, key: str, kind: str = "song") -> pathlib.Path | None:
        """`kind` "head": the file of the stretch played while the whole one is fetched."""
        p = self.folder / f"{key}.{kind}.mp4"

        return p if key and p.exists() and (self.folder / f"{key}.{kind}.json").exists() else None

    def song_info(self, key: str, kind: str = "song") -> dict | None:
        """A built song-clock file's {"covered", "cuts", "fps", "length"}, or None."""
        if self.song_path(key, kind) is None:
            return None

        try:
            return json.loads((self.folder / f"{key}.{kind}.json").read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            return None

    def _pos(self) -> float:
        """Where the current song is now, by the last position the window gave."""
        at = self.at

        if not at:
            return 0.0

        return max(0.0, at[0] + (FCK.mono() - at[1] if at[2] else 0.0))

    def _current(self, key: str) -> bool:
        with self._cv:
            return bool(self.want) and self._key(self.want[0]) == key

    @staticmethod
    def _key(item) -> str:
        return item if isinstance(item, str) else plan_key(*item)

    def wish(self, items: list) -> None:
        """These, in this order (current first): a vid, or a job (vid, pieces). Anything else being
        fetched stops (what it has is kept)."""
        keys = [self._key(i) if i else "" for i in items]
        items = [i for k, i in enumerate(items) if i and keys[k] not in keys[:k]]

        with self._cv:
            if [self._key(i) for i in items] != [self._key(i) for i in self.want]:
                self.want = items

                self._cv.notify_all()

    def _wanted(self, key: str) -> bool:
        with self._cv:
            return key in [self._key(i) for i in self.want]

    def _done(self, item) -> bool:
        return bool(self.path(item) if isinstance(item, str) else self.song_path(plan_key(*item)))

    def _run(self) -> None:
        self._sweep()

        while True:
            with self._cv:
                todo = next((i for i in self.want if not self._done(i)
                             and self.tries.get(self._key(i), 0) < TRIES), None)

                if todo is None:
                    self._cv.wait(5.0)
                    continue

            try:
                ok = self._fetch(todo) if isinstance(todo, str) else self._job(*todo)
            except Exception as e:                       # noqa: BLE001
                log("store-error", item=self._key(todo), err=repr(e)[:200])

                ok = False

            if ok:
                self._tidy()
                self.ready.emit(self._key(todo))
                continue

            if self._wanted(self._key(todo)):      # (stopped because no longer wanted: not a failure)
                self.tries[self._key(todo)] = self.tries.get(self._key(todo), 0) + 1

                time.sleep(10.0)         # failed: not straight back at it (stopped: on to what is wanted)

    def _job(self, vid: str, ps: list) -> bool:
        """The segments the song uses (or a whole file already here), then the song-clock file."""
        key = plan_key(vid, ps)
        src = self.path(vid) or self._fetch_parts(vid, ps, key)

        if src is None or not self._wanted(key):
            return False

        th = self._heads.pop(key, None)

        if th is not None:
            th.join()                    # (it reads the parts file, which goes once this is built)

        t0 = FCK.mono()
        tmp = self.folder / f"{key}.tmp.mp4"

        if not self._build(src, ps, tmp, key, "song"):
            log("build-failed", key=key)
            return False

        secs = FCK.mono() - t0
        self.build_rate = 0.5 * self.build_rate + 0.5 * secs / max(1.0, ps[-1][1])

        if src.name.endswith(".frags"):                  # its parts are in the song file now
            src.unlink(missing_ok=True)
            src.with_name(src.name + ".json").unlink(missing_ok=True)

        log("built", key=key, secs=round(secs, 2), size=(self.folder / f"{key}.song.mp4").stat().st_size)
        return True

    def _build(self, src, ps: list, tmp: pathlib.Path, key: str, kind: str) -> bool:
        """build() into `tmp`, then kept as `<key>.<kind>.mp4` with its info beside it."""
        if not build(src, ps, tmp):
            tmp.unlink(missing_ok=True)
            return False

        info = {"covered": covered(ps), "cuts": cuts_of(ps), "length": ps[-1][1],
                "fps": round(_rate((probe(tmp) or (0, 0, "30/1"))[2]), 3)}

        (self.folder / f"{key}.{kind}.json").write_text(json.dumps(info), encoding="utf-8")
        tmp.replace(self.folder / f"{key}.{kind}.mp4")
        return True

    def _head(self, src: pathlib.Path, ps: list, key: str) -> None:
        """The head file built beside the fetch (its parts are all in), then head(key)."""

        def run():
            t0 = FCK.mono()

            if self._build(src, ps, self.folder / f"{key}.head.tmp.mp4", key, "head"):
                log("head-built", key=key, start=covered(ps)[0][0], end=ps[-1][1], secs=round(FCK.mono() - t0, 2))
                if self.song_path(key) is None:
                    self.head.emit(key)
            else:
                log("build-failed", key=key, kind="head")

        th = threading.Thread(target=run, daemon=True, name="video-head")
        self._heads[key] = th

        th.start()

    def _get(self, url: str, a: int, b: int):
        from online import stream_relay as SR

        return SR.open_new(url, {"User-Agent": "Mozilla/5.0", "Range": f"bytes={a}-{b}"})

    def _parts_index(self, url: str, frags: pathlib.Path, meta_p: pathlib.Path) -> dict | None:
        """{"itag", "segs", "held"} of a video's parts file: kept from before, else read off the video's
        head and the empty file laid out; None for a video with no index to read."""
        itag = (re.search(r"[?&]itag=(\d+)", url) or [None, ""])[1]

        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            meta = {}

        if meta.get("segs") and meta.get("itag") == itag and frags.exists():
            return meta

        head, size = b"", HEAD

        for _ in range(4):
            with self._get(url, 0, size - 1) as r:
                head = r.read()

            got = index_of(head)

            if not isinstance(got, int) or got <= size:
                break

            size = got

        if not isinstance(got, list):
            return None

        with open(frags, "wb") as out:
            out.write(head[:got[0][2]])
            out.truncate(got[-1][3])                     # its whole length (left sparse): else ffmpeg will not seek it

        meta = {"itag": itag, "segs": got, "held": []}

        meta_p.write_text(json.dumps(meta), encoding="utf-8")
        return meta

    def _keep_length(self, vid: str, length: float) -> None:
        self.lengths[vid] = length

        keep_json(self.folder / "index.json", self.lengths)

    def _fetch_parts(self, vid: str, ps: list, key: str) -> pathlib.Path | None:
        """The needed segments, written where they sit in the video (`<vid>.frags`, the rest left
        empty): ffmpeg reads it as the video, by its own index. Resumed from `.frags.json`."""
        url, length = stream(vid)

        if not url:
            return None

        self.folder.mkdir(parents=True, exist_ok=True)

        frags, meta_p = self.folder / f"{vid}.frags", self.folder / f"{vid}.frags.json"
        meta = self._parts_index(url, frags, meta_p)

        if meta is None:                                 # not an indexed file: the whole video
            log("fetch-whole", vid=vid)
            return self.path(vid) if self._fetch(vid, key) else None

        segs, held = meta["segs"], set(meta["held"])
        current = self._current(key)
        start = max(0.0, self._pos() - 1.0) if current else 0.0          # (where a head file would start)
        want = song_order(segs, ps, [i for i in needed(segs, ps) if i not in held], start)
        rate = min(self.seen or float("inf"), self.speed * 2 ** 20)
        end = (head_plan(segs, ps, want, start, rate, self.build_rate)
               if current and self.song_path(key, "head") is None and key not in self._heads else None)
        hps = clip(ps, start, end) if end else None
        hneed = set(needed(segs, hps)) if hps and covered(hps) else None

        log("fetch", vid=vid, segs=len(want), bytes=sum(segs[i][3] - segs[i][2] for i in want),
            whole=segs[-1][3], held=len(held), start=round(start, 1), head=end)

        groups: list[list[int]] = []

        for i in want:
            if groups and groups[-1][-1] == i - 1 and segs[i][3] - segs[groups[-1][0]][2] <= GROUP:
                groups[-1].append(i)
            else:
                groups.append([i])

        if hneed is not None and hneed <= held:          # (its parts in from before)
            self._head(frags, hps, key)

            hneed = None

        retried = False

        with open(frags, "r+b") as out:
            for g in groups:
                a, b = segs[g[0]][2], segs[g[-1]][3]

                while a < b:
                    if not self._wanted(key):
                        return None

                    try:
                        r = self._get(url, a, b - 1)
                    except Exception:                    # noqa: BLE001
                        if retried:
                            return None

                        retried = True                   # a link gone stale on a slow fetch: one fresh one
                        url, length = stream(vid, fresh=True)

                        continue

                    with r:
                        if getattr(r, "status", 206) != 206:
                            return None                  # not the range asked for: never written in place

                        out.seek(a)

                        t0, got = FCK.mono(), 0

                        while a < b:
                            if not self._wanted(key):
                                meta_p.write_text(json.dumps({**meta, "held": sorted(held)}), encoding="utf-8")
                                return None

                            block = r.read(min(64 * 1024, b - a))

                            if not block:
                                break

                            out.write(block)
                            a += len(block)
                            got += len(block)
                            held.update(i for i in g if segs[i][3] <= a)
                            if hneed is not None and hneed <= held:
                                out.flush()              # (ffmpeg reads the file as it is on disk)
                                self._head(frags, hps, key)

                                hneed = None

                            ahead = got / (self.speed * 2 ** 20) - (FCK.mono() - t0)

                            if ahead > 0:
                                time.sleep(ahead)        # the cap: never faster than speed MB/s

                    if got > 2 ** 18:
                        r_now = got / max(1e-3, FCK.mono() - t0)
                        self.seen = r_now if self.seen is None else 0.5 * self.seen + 0.5 * r_now

                    if not got:                          # an empty answer: once more, then given up
                        if retried:
                            return None

                        retried = True

                meta_p.write_text(json.dumps({**meta, "held": sorted(held)}), encoding="utf-8")

        self._keep_length(vid, length)
        return frags

    def _fetch(self, vid: str, key: str = "") -> bool:
        """The whole video at the capped speed, a CHUNK at a time, resumed from its `.part`."""
        import urllib.request

        key = key or vid
        url, length = stream(vid)

        if not url:
            return False

        self.folder.mkdir(parents=True, exist_ok=True)

        part = self._whole(vid, "part")
        have = part.stat().st_size if part.exists() else 0
        total, retried = None, False

        with open(part, "ab") as out:
            while total is None or have < total:
                if not self._wanted(key):
                    return False         # no longer current or next: kept for later, not finished

                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                                           "Range": f"bytes={have}-{have + CHUNK - 1}"})

                try:
                    r = urllib.request.urlopen(req, timeout=20)
                except Exception:                        # noqa: BLE001
                    if retried:
                        return False

                    retried = True       # a link gone stale on a slow fetch: one fresh one
                    url, length = stream(vid, fresh=True)

                    continue

                with r:
                    span = r.headers.get("Content-Range") or ""

                    if "/" in span and span.rsplit("/", 1)[1].isdigit():
                        total = int(span.rsplit("/", 1)[1])
                    elif total is None:
                        total = have + int(r.headers.get("Content-Length") or 0)

                    t0, got = FCK.mono(), 0

                    while True:
                        if not self._wanted(key):
                            return False

                        block = r.read(64 * 1024)

                        if not block:
                            break

                        out.write(block)
                        have += len(block)
                        got += len(block)

                        ahead = got / (self.speed * 2 ** 20) - (FCK.mono() - t0)

                        if ahead > 0:
                            time.sleep(ahead)    # the cap: never faster than speed MB/s

                if have >= (total or 0) and total:
                    break

        part.rename(self._whole(vid))

        self._keep_length(vid, length)
        return True

    def _sweep(self) -> None:
        """Half-built files left by an app stopped midway: _tidy neither counts nor removes them."""
        for p in self.folder.glob("*.tmp.mp4"):
            try:
                if time.time() - p.stat().st_mtime > 3600.0:       # not one another Mild Lyrics is building
                    p.unlink()
            except OSError:
                pass

    def _tidy(self) -> None:
        """The folder kept under KEEP_BYTES, oldest first, never what is wanted (its parts neither)."""

        def used(p):                                     # a .frags file is sparse: its blocks, not its length
            st = p.stat()

            return st.st_blocks * 512 if getattr(st, "st_blocks", None) is not None else st.st_size

        for p in self.folder.glob("*.head.mp4"):         # a head is spent once its whole file is built
            key = p.name[:-len(".head.mp4")]

            if self.song_path(key) is not None:
                try:
                    p.unlink()
                    p.with_name(key + ".head.json").unlink(missing_ok=True)
                except OSError:                          # (Windows: still open in the player; next time)
                    pass

        files = sorted((p for p in self.folder.iterdir() if p.name.endswith((".mp4", ".frags", ".part"))
                        and not p.name.endswith(".tmp.mp4")), key=lambda p: p.stat().st_mtime)
        size = sum(used(p) for p in files)
        limit = KEEP_BYTES * (3 if common.WIDE > 640 else 1)    # sharper files are over twice the size

        with self._cv:
            keep = {self._key(i) for i in self.want} | {i if isinstance(i, str) else i[0] for i in self.want}

        for p in files:
            if size <= limit:
                break

            stem = p.name.split(".")[0]

            if stem not in keep:
                size -= used(p)
                p.unlink(missing_ok=True)
                for side in (p.with_name(p.name + ".json"), p.with_name(stem + ".song.json"),
                             p.with_name(stem + ".head.json")):
                    if p.name.endswith((".frags", ".song.mp4", ".head.mp4")):
                        side.unlink(missing_ok=True)
