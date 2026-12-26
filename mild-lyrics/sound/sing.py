"""Sing: the vocal turned down in Mild Lyrics' own player. A small separation model finds the
vocal chunk by chunk, starting where the song is playing; SingPlayer plays the song's samples
minus as much of that vocal as the slider says, so the level moves at once.
Notes: docs/notes/mild-lyrics/sound/sing.md."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
import weakref

if __name__ == "__main__":     # the splitting process, started by this path: the program's folder, not sound/
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SR, HOP, FRAMES = 44100, 1024, 256
# UVR's MDX-Net "9482": 30 MB, the vocal out of a stereo spectrogram.
MODEL = "UVR_MDXNET_9482.onnx"
MODEL_URL = "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/" + MODEL
MODEL_SHA = "f4f365207c56deb115bceedff3ad8fe98a751c745f9e370cecec6226b8b47184"
N_FFT, BINS, COMPENSATE = 6144, 2048, 1.035
CAP = 1 << 30                # bytes of vocals kept; the least recently sung go first
CHUNK = HOP * (FRAMES - 1)   # samples the model sees at once
STEP = CHUNK - N_FFT         # ...and the samples of them that are kept: a chunk of the song, 5.8 s
IDLE = 8.0                   # seconds the splitting process waits for another song before it goes
BUFFER = 0.2                 # seconds of sound queued ahead in the output, at first
BUFFER_MOST = 0.8            # ...doubled after each gap (the queue ran dry) up to this
LOST_STEP = (0.1, 1.0)       # an output that will not open: as gapless_player's (numpy is not imported for them here)
LOST_FOR = 10.0
FEED_MS = 10                 # the player's writer looks at its queue this often
RAMP = 0.03                  # seconds a change of vocal level is spread over (the volume: the output's)
_HEARD = re.compile(r"yt_([\w-]{11})_a\.")


def side_python() -> str | None:
    """Sing's own Python (.sing-python, made by mild-setup.py where this Python has no onnxruntime
    build), or None."""
    d = pathlib.Path(__file__).resolve().parents[2] / ".sing-python"

    for exe in (("Scripts/pythonw.exe", "Scripts/python.exe") if os.name == "nt" else ("bin/python",)):
        if (d / exe).is_file():
            return str(d / exe)

    return None


def usable() -> str:
    """"" when a song can be split here, else what is missing."""
    import importlib.util as U

    if U.find_spec("numpy") is None:
        return "Sing needs numpy (Settings ▸ Updates ▸ Missing features)"

    if U.find_spec("onnxruntime") is None and side_python() is None:
        return "Sing needs onnxruntime (Settings ▸ Updates ▸ Missing features)"

    return "" if shutil.which("ffmpeg") else "Sing needs ffmpeg"


def child_python() -> str:
    """The interpreter for the splitting process: this one when it has onnxruntime, else Sing's own."""
    import importlib.util as U

    if U.find_spec("onnxruntime") is None:
        return side_python() or _named_exe("sing")

    return _named_exe("sing")


def gain(level: float) -> float:
    """The vocal's amplitude for a 0..1 slider: squared, so half the bar is -12 dB."""
    return max(0.0, min(1.0, float(level))) ** 2


# ---------------------------------------------------------------- the split (a child process)
def _stft(x, np):
    w = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    x = np.pad(x, [(0, 0)] * (x.ndim - 1) + [(N_FFT // 2,) * 2], mode="reflect")
    fr = np.lib.stride_tricks.sliding_window_view(x, N_FFT, axis=-1)[..., ::HOP, :]

    return np.fft.rfft(fr * w, axis=-1).swapaxes(-1, -2)


def _istft(X, np):
    w = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    fr = np.fft.irfft(X.swapaxes(-1, -2), n=N_FFT, axis=-1) * w
    n = N_FFT + HOP * (fr.shape[-2] - 1)
    out, ws = np.zeros(fr.shape[:-2] + (n,), np.float32), np.zeros(n, np.float32)

    for t in range(fr.shape[-2]):
        out[..., t * HOP:t * HOP + N_FFT] += fr[..., t, :]
        ws[t * HOP:t * HOP + N_FFT] += w * w

    return (out / np.maximum(ws, 1e-8))[..., N_FFT // 2:n - N_FFT // 2]


def chunks_of(n: int) -> int:
    return max(1, -(-n // STEP))


def chunk_vocal(mix, i: int, run, np):
    """The vocal of chunk `i` of mix (2, n), float32 or int16 samples: (2, <=STEP). Chunks do not
    depend on each other."""
    trim, n = N_FFT // 2, mix.shape[1]
    a = i * STEP - trim
    seg = np.zeros((2, CHUNK), np.float32)
    lo, hi = max(0, a), min(n, a + CHUNK)
    seg[:, lo - a:hi - a] = mix[:, lo:hi]

    if mix.dtype == np.int16:           # a chunk at a time: the song as floats is twice its size
        seg /= np.float32(32768.0)

    X = _stft(seg, np)[:, :BINS]
    got = run(np.stack([X.real, X.imag], 1).reshape(1, 4, BINS, FRAMES).astype(np.float32))
    got = got.reshape(2, 2, BINS, FRAMES)
    Y = np.zeros((2, N_FFT // 2 + 1, FRAMES), np.complex64)
    Y[:, :BINS] = got[:, 0] + 1j * got[:, 1]

    return (_istft(Y, np)[:, trim:-trim] * COMPENSATE)[:, :max(0, min(STEP, n - i * STEP))]


def decode(src: str, np):
    """A file as (n, 2) int16 at SR by ffmpeg, or None. The app and its splitting process both
    read a song this way, so they agree on its length to the sample."""
    ff = shutil.which("ffmpeg")

    if not ff:
        return None

    try:
        import noconsole

        run, real = noconsole.run, noconsole.real_path
    except Exception:                                       # noqa: BLE001
        run, real = subprocess.run, str

    try:
        got = run([ff, "-nostdin", "-v", "error", "-i", real(src), "-vn", "-ac", "2", "-ar", str(SR),
                   "-f", "s16le", "-"], capture_output=True, timeout=300)
    except Exception:                                       # noqa: BLE001
        return None

    if got.returncode != 0 or len(got.stdout) < SR * 4:
        return None

    return np.frombuffer(got.stdout, np.int16).reshape(-1, 2)


# ---------------------------------------------------------------- the splitting process
def split_threads() -> int:
    """Two threads: a 5.8 s chunk still lands well ahead of the play position, and the split
    no longer takes a third of a laptop for a minute a song (docs/notes sing.md, 2026-11-28)."""
    return 1 if (os.cpu_count() or 2) <= 4 else 2


# The GPU is the one that draws the desktop on a laptop: a DirectML chunk is half a second it
# cannot be taken off, and chunks back to back froze the window and the whole screen. After
# BURST chunks from where the song is playing, each one is followed by REST times its length.
BURST, REST = 3, 2.0
SLOW = 0.6          # a CPU chunk taking this share of its own length is too close to the play position


def more_threads() -> int:
    """The most the split takes when two fall behind: four, or half the machine if that is less."""
    return max(1, min(4, (os.cpu_count() or 2) // 2))


GPU_AGREE = 25.0    # dB: a GPU answer this close to the CPU's is the same vocal
GPU_TRIES = 2       # starts that may end mid-check (closed, hung, crashed) before the GPU is given up


SHARED_GPU = 1 << 30    # bytes of its own memory under which a GPU is the integrated one


def _first_adapter():
    """Windows: (name, dedicated video memory in bytes) of DXGI adapter 0, the one DirectML's
    device 0 is; None where it cannot be asked."""
    import ctypes

    class GUID(ctypes.Structure):
        _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16),
                    ("d", ctypes.c_ubyte * 8)]

    class DESC(ctypes.Structure):
        _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint),
                    ("DeviceId", ctypes.c_uint), ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                    ("Dedicated", ctypes.c_size_t), ("DedicatedSys", ctypes.c_size_t),
                    ("Shared", ctypes.c_size_t), ("Luid", ctypes.c_int64)]

    def call(obj, slot, *args):         # a COM method by its vtable slot
        vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents

        return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *[type(a) for a in args])(vt[slot])(obj, *args)

    try:
        iid = GUID(0x7b7166ec, 0x21c7, 0x44ae,           # IID_IDXGIFactory
                   (ctypes.c_ubyte * 8)(0xb2, 0x1a, 0xc9, 0xae, 0x32, 0x1a, 0xe3, 0x69))
        fac = ctypes.c_void_p()

        if ctypes.WinDLL("dxgi").CreateDXGIFactory(ctypes.byref(iid), ctypes.byref(fac)) != 0:
            return None

        try:
            ad = ctypes.c_void_p()

            if call(fac, 7, ctypes.c_uint(0), ctypes.pointer(ad)) != 0:     # EnumAdapters
                return None

            try:
                d = DESC()

                return (d.Description, d.Dedicated) if call(ad, 8, ctypes.pointer(d)) == 0 else None
            finally:
                call(ad, 2)                                                 # Release
        finally:
            call(fac, 2)
    except Exception:                                       # noqa: BLE001
        return None


def _gpu_mark(model: str, ort) -> tuple[str, pathlib.Path | None]:
    """The GPU provider to try and its verdict file beside the model: "ok", "bad …" or "trying N".
    DirectML only on a GPU with memory of its own: an integrated one (a laptop's Iris Xe) also
    draws the screen, and its half-second chunks froze the window and the desktop while the CPU
    split the same song without touching it (docs/notes sing.md, 2026-12-07)."""
    have = ort.get_available_providers()

    if "DmlExecutionProvider" in have and "CUDAExecutionProvider" not in have:
        got = _first_adapter()

        if got is None or got[1] < SHARED_GPU:
            have = [p for p in have if p != "DmlExecutionProvider"]

    prov = next((p for p in ("CUDAExecutionProvider", "DmlExecutionProvider") if p in have), "")

    return prov, (pathlib.Path(model).with_name(f"gpu-{prov[:-17]}-{ort.__version__}.txt") if prov else None)


def _runner(model: str, threads: int, say=None):
    """run(x) -> the model's answer. On a GPU where onnxruntime can use it: CUDA on NVIDIA (a chunk
    in 0.1 s), DirectML on any Windows GPU. DirectML's first answer is checked against the CPU's once;
    a mismatch, an error, or starts that never finished the check leave this machine on the CPU."""
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = threads
    opts.enable_cpu_mem_arena = False        # 1.3 GB -> 0.8 GB at the peak, for 6% of the speed
    box = {"said": [], "check": False}
    prov, mark = _gpu_mark(model, ort)
    said = ""

    if mark is not None:
        try:
            said = mark.read_text().strip()
        except OSError:
            pass

    def note(text: str) -> None:
        try:
            mark.write_text(text)
        except OSError:
            pass

    def cpu():
        box["s"], box["gpu"] = ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"]), False

    tries = int(said.split()[1]) if said.startswith("trying ") and said.split()[1].isdigit() else 0

    if prov and not said.startswith("bad") and tries < GPU_TRIES:
        box["check"] = prov == "DmlExecutionProvider" and said != "ok"

        if box["check"]:
            note(f"trying {tries + 1}")
            if say is not None:
                say(ev="gpu-try", gpu=prov, mark=str(mark))     # the app gives up on it if it hangs

        try:
            if hasattr(ort, "preload_dlls"):
                ort.preload_dlls()

            g = ort.SessionOptions()
            g.intra_op_num_threads, g.enable_cpu_mem_arena = threads, False

            if prov == "DmlExecutionProvider":      # DirectML needs both
                g.enable_mem_pattern, g.execution_mode = False, ort.ExecutionMode.ORT_SEQUENTIAL

            box["s"] = ort.InferenceSession(model, g, providers=[prov, "CPUExecutionProvider"])
            box["gpu"] = prov if prov in box["s"].get_providers() else False

            if box["check"] and not box["gpu"]:             # opened on the CPU alone: nothing to check
                box["check"] = False

                note("bad not taken")
                box["said"].append({"ev": "gpu-check", "gpu": prov, "agree": None, "ok": False})
        except Exception as e:                              # noqa: BLE001
            if box["check"]:
                note(f"bad {type(e).__name__}")

            box["check"] = False

            cpu()
    else:
        if tries >= GPU_TRIES:
            note("bad never finished the check")

        cpu()

    def once(x):
        return box["s"].run(None, {box["s"].get_inputs()[0].name: x})[0]

    def run(x):
        try:
            y = once(x)
        except Exception as e:                              # noqa: BLE001
            if not box["gpu"]:
                raise

            if box["check"]:
                note(f"bad {type(e).__name__}")

                box["check"] = False

            cpu()
            return once(x)

        if box["check"]:
            import numpy as np

            box["check"] = False
            gs, gpu = box["s"], box["gpu"]

            cpu()

            ref = once(x)
            err = float(np.sum((ref - y) ** 2)) if np.isfinite(y).all() else float("inf")
            agree = float(10 * np.log10(max(1e-20, float(np.sum(ref * ref))) / max(1e-20, err)))
            ok = agree >= GPU_AGREE

            box["said"].append({"ev": "gpu-check", "gpu": gpu, "agree": round(agree, 1), "ok": ok})
            note("ok" if ok else f"bad agreed {agree:.1f} dB")
            if ok:
                box["s"], box["gpu"] = gs, gpu

                return y

            return ref

        return y

    run.box = box

    return run


def _open_job(cmd: dict, np) -> dict:
    """The split of the song `cmd` names, its vocal's working file made; ValueError says why not."""
    pcm = decode(cmd["src"], np)

    if pcm is None:
        raise ValueError("could not read the song")

    try:
        mm = np.lib.format.open_memmap(cmd["part"], mode="w+", dtype=np.int16, shape=pcm.shape)
    except OSError as e:
        raise ValueError(f"the vocal's working file would not open: {e}"[:200]) from e

    n = len(pcm)

    return {"key": cmd["key"], "mix": pcm.T, "mm": mm, "n": n, "todo": set(range(chunks_of(n))),
            "at": int(cmd.get("chunk", 0)), "out": cmd["out"], "burst": BURST, "rest": 0.0}


def _keep_vocal(job: dict) -> None:
    """A finished split's vocal as FLAC beside its working file; not kept if ffmpeg cannot."""
    part = job["out"] + f".{os.getpid()}.part"

    job["mm"].flush()

    try:
        got = subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "s16le",
                              "-ar", str(SR), "-ac", "2", "-i", "-", "-c:a", "flac", "-f", "flac", part],
                             input=memoryview(job["mm"]).cast("B"), capture_output=True)

        if got.returncode == 0:
            os.replace(part, job["out"])
    except Exception:                                       # noqa: BLE001
        pass


def serve(model: str, threads: int) -> None:
    """Songs named on stdin, one JSON line each; their vocal written chunk by chunk into a file the
    app has mapped, nearest the playing position first; what happened said on stdout."""
    import queue
    import numpy as np

    cmds: queue.Queue = queue.Queue()

    def read() -> None:
        for line in sys.stdin:
            try:
                cmds.put(json.loads(line))
            except ValueError:
                pass

        cmds.put({"op": "quit"})

    def say(**kw) -> None:
        sys.stdout.write(json.dumps(kw) + "\n")
        sys.stdout.flush()

    threading.Thread(target=read, daemon=True).start()

    run, job = None, None

    while True:
        wait = IDLE if job is None else max(0.0, job.get("rest", 0.0) - time.monotonic())

        try:
            cmd = cmds.get(timeout=wait) if wait > 0 else cmds.get_nowait()
        except queue.Empty:
            cmd = None

            if job is None:
                return

        if cmd is not None:
            op = cmd.get("op")

            if op == "quit":
                return

            if op == "stop":
                job = None
            elif op == "at" and job is not None and cmd.get("key") == job["key"]:
                job["at"] = int(cmd.get("chunk", 0))
                job["burst"], job["rest"] = BURST, 0.0      # a seek: catch up first
            elif op == "pos" and job is not None and cmd.get("key") == job["key"]:
                # Playing into a new chunk. The split only heard the position on a play or a seek, and
                # after a stall (a busy machine, the CPU barely ahead of the song) worked on through
                # chunks already heard while the vocal played on (2026-12-08). The chunk playing
                # if it can still be done before it ends, else the next.
                f = int(cmd.get("frame", 0))
                p = f // STEP
                late = p in job["todo"] and (p + 1) * STEP - f <= job.get("took", 3.0) * SR
                job["at"] = p + 1 if late else p
            elif op == "song":
                job = None              # the last song's samples go before this one's come

                try:
                    job = _open_job(cmd, np)
                except ValueError as e:
                    say(ev="failed", key=cmd["key"], why=str(e))
                    continue

                say(ev="open", key=job["key"], n=job["n"])

            continue

        if time.monotonic() < job.get("rest", 0.0):
            continue

        if run is None:
            try:
                run = _runner(model, threads, say)
            except Exception as e:                          # noqa: BLE001
                say(ev="failed", key=job["key"], why=f"the Sing model would not load: {e}")
                return

        todo = job["todo"]
        ahead = [i for i in todo if i >= job["at"]]
        i = min(ahead) if ahead else min(todo)
        t0 = time.perf_counter()
        checking = run.box["check"]

        try:
            v = chunk_vocal(job["mix"], i, run, np)
        except Exception as e:                              # noqa: BLE001
            say(ev="failed", key=job["key"], why=f"{type(e).__name__}: {e}"[:200])

            job = None

            continue

        took = time.perf_counter() - t0
        job["took"] = took

        if run.box["gpu"]:
            job["burst"] -= 1
            if job["burst"] <= 0:
                job["rest"] = time.monotonic() + REST * took

        job["mm"][i * STEP:i * STEP + v.shape[1]] = np.clip(v.T * 32768.0, -32768, 32767).astype(np.int16)

        todo.discard(i)

        job["at"] = i + 1

        for ev in run.box["said"]:
            say(**ev)

        run.box["said"].clear()
        say(ev="chunk", key=job["key"], i=i, gpu=bool(run.box["gpu"]))
        if not run.box["gpu"] and not checking and took > SLOW * STEP / SR and threads < more_threads():
            # behind the song (a busy laptop on battery took 6.4 s a 5.8 s chunk on two): more threads
            threads = more_threads()
            run = None

            say(ev="threads", n=threads, took=round(took, 2))

        if not todo:
            _keep_vocal(job)
            say(ev="done", key=job["key"])

            job = None


_FETCH = threading.Lock()


def fetch_model(folder: pathlib.Path) -> str:
    """The model's path, downloaded on first use and checked against MODEL_SHA. One download at a
    time: a song skipped while it runs has the next song ask for the model too."""
    with _FETCH:
        p = folder / MODEL

        return str(p) if p.exists() else _download_model(p)


def _download_model(p: pathlib.Path) -> str:
    import urllib.request

    p.parent.mkdir(parents=True, exist_ok=True)

    tmp, h = p.with_suffix(f".{os.getpid()}.part"), hashlib.sha256()
    req = urllib.request.Request(MODEL_URL, headers={"User-Agent": "mild-lyrics"})

    with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as f:
        while True:
            b = r.read(1 << 16)

            if not b:
                break

            h.update(b)
            f.write(b)

    if h.hexdigest() != MODEL_SHA:
        tmp.unlink(missing_ok=True)
        raise RuntimeError("the Sing model did not download whole")

    tmp.replace(p)
    return str(p)


def _named_exe(role: str) -> str:
    """The interpreter named for `role` in Task Manager (procname.py), or this one."""
    try:
        import procname

        return procname.exe(role)
    except Exception:                                       # noqa: BLE001
        return sys.executable


# ---------------------------------------------------------------- the files
def same_path(src: str) -> str:
    """One spelling per file. Qt hands the player C:/a/b.m4a where the app asks for C:\a\b.m4a:
    two Voices for one song on Windows, the player's never filled (2026-12-08)."""
    return os.path.normpath(src) if src else src


class Store:
    """`<key>_vocal.flac` per split song, and `<key>.npy` while one is being split; no index,
    the files' times order them."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder = folder

    @staticmethod
    def key(src: str) -> str:
        src = same_path(src)
        m = _HEARD.search(os.path.basename(src))

        if m:
            return "yt_" + m.group(1)

        try:
            st = os.stat(src)
            mark = f"{src}|{st.st_size}|{int(st.st_mtime)}"
        except OSError:
            mark = src

        return "f_" + hashlib.sha1(mark.encode("utf-8", "replace")).hexdigest()[:20]

    def vocal(self, src: str) -> str:
        return str(self.folder / f"{self.key(src)}_vocal.flac")

    _tries = 0

    def part(self, src: str) -> str:
        """A new working file for each split: a song split again (a split given way, then wanted
        back) must not reopen the last one, which the app may still have mapped -- on Windows
        that open fails ("Invalid argument") and the child went down with it."""
        Store._tries += 1
        return str(self.folder / f"{self.key(src)}.{os.getpid()}.{Store._tries}.npy")

    def has(self, src: str) -> bool:
        return os.path.exists(self.vocal(src))

    def drop(self, src: str) -> None:
        pathlib.Path(self.vocal(src)).unlink(missing_ok=True)

    def shed(self, cap: int = CAP, spare: str = "") -> None:
        """Least recently sung first until the vocals fit in `cap`; and what dead splits left."""
        try:
            for p in list(self.folder.glob("*.npy")) + list(self.folder.glob("*.part")) \
                    + list(self.folder.glob("*.m4a")):
                try:
                    if time.time() - p.stat().st_mtime > 3600:
                        p.unlink(missing_ok=True)
                except OSError:             # Windows: still mapped by a Voice; the next shed has it
                    pass

            rows = [(p.stat().st_mtime, p.stat().st_size, p) for p in self.folder.glob("*_vocal.flac")]
        except OSError:
            return

        total, keep = sum(r[1] for r in rows), self.key(spare) if spare else None

        for _at, size, p in sorted(rows, key=lambda r: r[0]):
            if total <= cap:
                break

            if keep and p.name.startswith(keep + "_"):
                continue

            try:
                p.unlink(missing_ok=True)
            except OSError:
                continue

            total -= size


class Voice:
    """One song's vocal as it lands: `data` (n, 2) int16 once known, `ready[i]` per chunk."""

    def __init__(self, src: str, key: str) -> None:
        self.src, self.key = src, key
        self.data = None
        self.ready = None
        self.n = 0
        self.done = False
        self.failed = ""
        self.gpu = False
        self.reading = False

    def has(self, frame: int) -> bool:
        r = self.ready

        return r is not None and self.data is not None and bool(r[min(len(r) - 1, max(0, frame) // STEP)])


QObject = None

if not (__name__ == "__main__" and sys.argv[1:2] == ["--serve"]):   # the splitting process needs no Qt
    try:
        from PyQt6.QtCore import QByteArray, QMetaObject, QObject, Qt, QThread, QTimer, QUrl, pyqtSignal
    except Exception:                                       # noqa: BLE001
        QObject = None

if QObject is not None:
    class Separator(QObject):
        """Hands out each song's Voice and keeps one child process filling them in: the song
        playing first, from where it is playing, then the next in the queue."""

        ready = pyqtSignal(str)             # a source's vocal is whole
        failed = pyqtSignal(str, str)       # source, why

        def __init__(self, folder: pathlib.Path) -> None:
            super().__init__()

            self.store = Store(folder)
            self.log = None                 # log(event, **fields)
            self.allowed = None             # () -> bool: may a split start now (not in the minimal memory mode)
            self._lock = threading.RLock()
            self._voices: dict[str, Voice] = {}     # by source, the last few
            # Every Voice still held, by a player above all: a song keeps ONE Voice while anything
            # holds it. A second one for the same song (after a split ahead gave way, or the last
            # few moved on) was filled by the split while the player read the first, half-empty,
            # so the song kept its vocal until it was loaded again.
            self._held: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
            self._queue: list[str] = []
            self._now: str | None = None
            self._proc = None
            self._t0 = 0.0
            self._gpu_try = self._hung = None     # the child checking its GPU; one killed for hanging

        def voice(self, src: str) -> Voice:
            """`src`'s Voice: loading from its kept file, or empty until want() has it split."""
            import numpy as np

            src = same_path(src)

            with self._lock:
                v = self._voices.pop(src, None) or self._held.get(src)

                if v is None:
                    v = Voice(src, self.store.key(src))

                if (not v.done and not v.reading and src != self._now and self.store.has(src)):
                    v.reading = True        # kept whole now (or before), with this Voice part-filled

                    threading.Thread(target=self._read, args=(v, np), daemon=True, name="sing-read").start()

                self._voices[src] = v
                self._held[src] = v

                for old in list(self._voices)[:-3]:
                    if old != self._now and old not in self._queue:
                        del self._voices[old]

            return v

        def peek(self, src: str) -> Voice | None:
            """`src`'s Voice if one is held (split or being split), without asking for it."""
            src = same_path(src)

            with self._lock:
                return self._voices.get(src) or self._held.get(src)

        def _read(self, v: Voice, np) -> None:
            pcm = decode(self.store.vocal(v.src), np)

            if pcm is None:
                v.reading = False

                self.store.drop(v.src)      # unreadable: split again
                self.want(v.src, first=True)
                return

            try:
                os.utime(self.store.vocal(v.src))
            except OSError:
                pass

            v.data = pcm                    # before ready, so no chunk is marked over the old map
            v.n, v.ready = len(pcm), np.ones(chunks_of(len(pcm)), bool)
            v.done, v.reading = True, False

        def want(self, src: str, first: bool = False, frame: int = 0) -> None:
            """Any thread. `first`: the song playing now, at `frame`; it goes ahead of anything else."""
            if not src:
                return

            src = same_path(src)
            v = self.voice(src)

            if v.done or v.failed or self.store.has(src):
                return

            with self._lock:
                if src == self._now:
                    return

                if src in self._queue:
                    self._queue.remove(src)

                self._queue.insert(0 if first else len(self._queue), src)
                del self._queue[2:]
                if first and self._now is not None:
                    self._send(op="stop")   # the song being split ahead gives way

                    old, self._now = self._now, None

                    self._voices.pop(old, None)

                v.at = frame // STEP

            self._pump()

        def hint(self, src: str, frame: int) -> None:
            """The song is playing at `frame`: split from there on."""
            src = same_path(src)

            with self._lock:
                if src == self._now:
                    self._send(op="at", key=self.store.key(src), chunk=max(0, frame) // STEP)

        def follow(self, src: str, frame: int) -> None:
            """The song has played into a new chunk at `frame`: the split keeps up with it."""
            src = same_path(src)

            with self._lock:
                if src == self._now:
                    self._send(op="pos", key=self.store.key(src), frame=max(0, int(frame)))

        def close(self) -> None:
            with self._lock:
                self._queue.clear()

                proc, self._proc, self._now = self._proc, None, None

            if proc is not None:
                try:
                    proc.kill()
                except OSError:
                    pass

        def let_go(self) -> bool:
            """Sing has stayed off: nothing more is split, the child is stopped mid-song (its model's
            ~600-750 MB and the cores it splits on given back) and the vocals kept here let go (~45 MB
            a song, the last three). Turned off at 17:44, the child split on through that song and
            then the next to past 17:53, at ~2 cores (2026-12-10). On again, a song's vocal is read
            from its kept file, or split anew from where it plays. True when a child was stopped."""
            with self._lock:
                had = self._proc is not None and self._proc.poll() is None

            self.close()
            with self._lock:
                self._voices.clear()        # a Voice something still holds stays in _held

            return had

        def _send(self, **kw) -> bool:
            try:
                self._proc.stdin.write((json.dumps(kw) + "\n").encode())
                self._proc.stdin.flush()
                return True
            except Exception:                               # noqa: BLE001
                return False

        def _pump(self) -> None:
            """The next queued song handed to the child, started if it is not running."""
            with self._lock:
                if self._now is not None or not self._queue:
                    return

                src = self._queue.pop(0)
                v = self._voices.get(src) or self.voice(src)
                why = ("not in the minimal memory mode" if self.allowed is not None and not self.allowed()
                       else usable())

                if why:
                    v.failed = why

                    self.failed.emit(src, why)
                    return

                self._now, self._t0 = src, time.monotonic()

            threading.Thread(target=self._begin, args=(src, v), daemon=True, name="sing-begin").start()

        def _begin(self, src: str, v: Voice) -> None:
            try:
                import noconsole

                popen, real = noconsole.popen, noconsole.real_path
            except Exception:                               # noqa: BLE001
                popen, real = subprocess.Popen, str

            try:
                model = fetch_model(self.store.folder / "model")

                with self._lock:
                    if self._now != src:
                        return

                    if self._proc is None or self._proc.poll() is not None:
                        self._proc = popen([child_python(), os.path.abspath(__file__), "--serve", real(model),
                                            str(split_threads())], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.DEVNULL,
                                           creationflags=0x00004000 if os.name == "nt" else 0)   # BELOW_NORMAL

                        threading.Thread(target=self._listen, args=(self._proc,), daemon=True,
                                         name="sing-listen").start()

                    v.part = self.store.part(src)
                    ok = self._send(op="song", src=real(src), key=v.key, part=real(v.part),
                                    out=real(self.store.vocal(src)), chunk=getattr(v, "at", 0))

                if not ok:
                    raise RuntimeError("the splitting process would not start")
            except Exception as e:                          # noqa: BLE001
                self._fail(src, f"{e}"[:200])

        def _fail(self, src: str, why: str) -> None:
            with self._lock:
                v = self._voices.get(src)

                if v is not None:
                    v.failed = why

                if self._now == src:
                    self._now = None

            self._note("sing-split", ok=False, err=why[:160])
            self.failed.emit(src, why)
            self._pump()

        def _listen(self, proc) -> None:
            """The child's words: a song's map opened, a chunk landed, a song whole."""
            import numpy as np

            for line in proc.stdout:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue

                if ev.get("ev") == "gpu-try":
                    self._gpu_try = proc

                    threading.Thread(target=self._gpu_watch, args=(proc, str(ev.get("mark", ""))),
                                     daemon=True, name="sing-gpu-watch").start()
                    continue

                if ev.get("ev") == "gpu-check":
                    self._gpu_try = None

                    self._note("sing-gpu-check", gpu=ev.get("gpu"), agree=ev.get("agree"), ok=ev.get("ok"))
                    continue

                if ev.get("ev") == "threads":
                    self._note("sing-threads", n=ev.get("n"), took=ev.get("took"))
                    continue

                with self._lock:
                    # A child let go of (close, let_go) speaks for nothing now: its last lines name
                    # the same key as a split of the same song the next child may have begun.
                    src = self._now if self._proc is proc else None
                    v = self._voices.get(src) if src else None

                if v is None or ev.get("key") != v.key:
                    continue                # a song given up on

                what = ev.get("ev")

                if what == "open":
                    v.n = int(ev["n"])
                    v.ready = np.zeros(chunks_of(v.n), bool)

                    try:
                        v.data = np.load(v.part, mmap_mode="r")
                    except (OSError, ValueError) as e:      # raised here, nobody heard the child again
                        with self._lock:
                            self._send(op="stop")

                        self._fail(src, f"the vocal's working file would not open: {e}"[:200])
                elif what == "chunk" and v.ready is not None:
                    v.gpu = bool(ev.get("gpu"))

                    if not v.ready.any():
                        self._note("sing-first", after=round(time.monotonic() - self._t0, 2), gpu=v.gpu)

                    v.ready[int(ev["i"])] = True
                elif what == "done":
                    v.done = True

                    with self._lock:
                        if self._now == src:        # not a song asked for since
                            self._now = None

                    # Windows will not delete a mapped file (POSIX would, and free it with the map):
                    # the vocal goes into memory, which the map's pages already took, and the map
                    # is let go first. A reader holding the map that instant leaves it to shed().
                    mapped = v.data
                    v.data = np.array(mapped)

                    del mapped
                    try:
                        os.unlink(v.part)
                    except OSError:
                        pass

                    self._note("sing-split", ok=True, took=round(time.monotonic() - self._t0, 1), gpu=v.gpu)
                    self.store.shed(spare=src)
                    self.ready.emit(src)
                    self._pump()
                elif what == "failed":
                    self._fail(src, str(ev.get("why", "")))

            # Its output has ended: collected, not left a zombie. Ended by itself (0) with a song in
            # hand, it had gone idle just as the song was sent, and never read it: sent to a new one.
            idle = proc.wait() == 0

            with self._lock:
                src = self._now if self._proc is proc else None

                if self._proc is proc:
                    self._proc = None

                again = bool(src) and (idle or self._hung is proc)      # hung: the next starts on the CPU

                if again:
                    self._now = None
                    at = getattr(self._voices.get(src), "at", 0)

            if again:
                self.want(src, first=True, frame=at * STEP)
            elif src:
                self._fail(src, "the splitting process stopped")

        GPU_WAIT = 60.0     # seconds a GPU's first answer may take before it is given up for good

        def _gpu_watch(self, proc, mark: str) -> None:
            time.sleep(self.GPU_WAIT)
            if self._gpu_try is not proc or proc.poll() is not None:
                return

            try:
                pathlib.Path(mark).write_text("bad no answer")
            except OSError:
                pass

            self._note("sing-gpu-check", ok=False, hung=True)

            self._hung = proc

            try:
                proc.kill()
            except OSError:
                pass

        def _note(self, event: str, **kw) -> None:
            try:
                if self.log is not None:
                    self.log(event, **kw)
            except Exception:                               # noqa: BLE001
                pass

    class _Feed(QThread):
        """The sound, on its own thread: the song's samples minus the wanted share of the vocal,
        written a little ahead into a QAudioSink."""

        def __init__(self, owner) -> None:
            super().__init__(owner)

            self.o = owner
            self.cmds: list = []
            self.sink = None
            self.io = None
            self.ch = 2                 # channels the output was opened with (sound_out)
            # An output that died (a headset gone) or would not open: gapless_player._no_output.
            self.lost = None            # since when none has opened
            self.again, self.pause_s = 0.0, 0.0     # when the next try is due, the wait after it

        def send(self, what: str, arg=None) -> None:
            """A command for the feed, waking it where it sleeps: paused or stopped it does
            not tick at all (2026-12-08: an idle 5ms tick at TimeCritical was 5% of a core
            for every Sing player made, and kept Windows' timer at 1ms). The start is
            queued behind the append, so a tick that saw no command and stopped is
            started again after."""
            self.cmds.append((what, arg))

            t = getattr(self, "t", None)

            if t is not None:
                QMetaObject.invokeMethod(t, "start", Qt.ConnectionType.QueuedConnection)

        def run(self) -> None:
            self.t = QTimer()

            self.t.setInterval(FEED_MS)
            # Direct: this QThread object belongs to the GUI thread, and a slot of it was queued
            # there -- the writer ran on the GUI thread (a 0.4 s busy window: 179 ms of silence),
            # and close()'s wait() kept the quit from being seen (2026-12-09).
            self.t.timeout.connect(self.tick, Qt.ConnectionType.DirectConnection)

            # The volume is the output's, set the moment it moves (in the samples it waited out
            # the queue, 0.2 s and more, 2026-12-09); not through send(), whose restart of the
            # tick's timer for each of a drag's volumes would hold the writing off.
            self.poke = QTimer()

            self.poke.setSingleShot(True)
            self.poke.setInterval(0)
            self.poke.timeout.connect(self._sink_volume, Qt.ConnectionType.DirectConnection)
            self.t.start()
            self.exec()
            self.t.stop()
            self._close()

        def volume_moved(self) -> None:
            """GUI thread: the player's volume changed."""
            p = getattr(self, "poke", None)

            if p is not None:
                QMetaObject.invokeMethod(p, "start", Qt.ConnectionType.QueuedConnection)

        def _sink_volume(self) -> None:
            if self.sink is not None:
                self.sink.setVolume(max(0.0, min(1.0, self.o.vol)))

        def _close(self) -> None:
            if self.sink is not None:
                from PyQt6.QtMultimedia import QAudio

                # A suspended sink stopped keeps its stream thread on Windows (Qt 6.12): see
                # gapless_player._Feed._close. Emptied first, nothing heard, it goes.
                # Playing too: Qt's PulseAudio output plays its queue out on stop() (12-12).
                if self.sink.state() in (QAudio.State.SuspendedState, QAudio.State.ActiveState,
                                         QAudio.State.IdleState):
                    self.sink.reset()

                self.sink.stop()

                self.sink, self.io = None, None

        def _open(self) -> bool:
            from sound import sound_out as SO
            from PyQt6.QtMultimedia import QAudioSink, QMediaDevices

            self._close()

            dev = self.o.dev

            if dev is None or (self.lost is not None and dev not in QMediaDevices.audioOutputs()):
                dev = QMediaDevices.defaultAudioOutput()    # none named, or the named one is gone

            dev = SO.fresh(dev)
            fmt = SO.float_format(dev, SR)          # mono for a headset in a call
            self.ch = fmt.channelCount()
            self.sink = QAudioSink(dev, fmt)

            self.sink.setBufferSize(int(self.ahead * SR) * 4 * self.ch)

            self.io = self.sink.start()
            self.wrote = 0
            self.last = None        # (when the last tick ended, seconds still queued then)
            # The Stereo Enhancer, after the vocal is turned down; made with each output (a seek
            # opens one), only once scipy is in (enhancer.ready): until then the sound is plain.
            self.chain, self.flushed = None, False
            fx = self.fx

            if fx is not None:
                from sound import enhancer

                if enhancer.ready():
                    try:
                        self.chain = enhancer.Chain(SR, fx)
                    except Exception:               # noqa: BLE001  scipy broken: plain sound
                        self.chain = None

            if self.io is None:
                self._close()           # written to, it raised at every tick (2026-12-15)
                return False

            self._sink_volume()         # a fresh output starts at its volume: a fade-in starts at 0, not at the last song's
            return True

        def _gone(self) -> bool:
            """The output's stream has ended by itself: it takes nothing more."""
            from PyQt6.QtMultimedia import QAudio

            return self.sink is None or self.sink.state() == QAudio.State.StoppedState

        def _reopen(self) -> bool:
            """Playing with no output: another opened from where it was last heard, tried for
            LOST_FOR while the song waits there (2026-12-15: it stood still, or was told as an
            error of the song, whose kept file was then thrown away)."""
            o, now = self.o, time.monotonic()
            o._frame = o._at[0]

            o._mark(o._frame)               # the clock waits with it
            if self.lost is None:
                self.lost, self.pause_s = now, LOST_STEP[0]

            if now < self.again:
                return False

            if self._open():
                away, self.lost = now - self.lost, None
                self.again = now + LOST_STEP[1]     # one that dies at once is not opened without end

                o._no_out.emit("back", round(away, 2))
                return True

            if self.pause_s == LOST_STEP[0]:
                o._no_out.emit("lost", 0.0)

            self.again = now + self.pause_s
            self.pause_s = min(LOST_STEP[1], 2 * self.pause_s)

            if now - self.lost > LOST_FOR:
                away, self.lost, o._on = now - self.lost, None, False

                o._no_out.emit("gave up", round(away, 2))

            return False

        def tick(self) -> None:
            # The player's calls on the GUI thread change the same things (the song, the place)
            # in several steps: one at a time with them.
            with self.o._lock:
                self._step()

        def _obey(self) -> bool:
            """The commands waiting, in order; False once told to quit."""
            o = self.o

            while self.cmds:
                what, arg = self.cmds.pop(0)

                if what == "quit":
                    self.quit()
                    return False

                if what == "stop":
                    self._close()

                    o._on = False
                elif what == "seek":
                    o._frame = arg

                    if o.keyed is not None:
                        o.keyed.at = arg

                    if self.sink is not None:
                        on = o._on          # what was queued belongs to the old place

                        if self._open() and not on:
                            self.sink.suspend()

                    o._mark(arg)
                elif what == "play":
                    self.lost, self.again = None, 0.0

                    if self.sink is None:
                        self._open()        # if not, _reopen goes on trying
                    else:
                        self.sink.resume()

                    o._on = True
                elif what == "pause":
                    if self.sink is not None and not self._gone():
                        self.sink.suspend()
                        o._mark(self._heard())

                    o._on, self.lost = False, None
                elif what == "device":
                    self.again = 0.0        # none would open: this one is tried at once

                    if self.sink is not None:
                        on, o._frame = o._on, (o._at[0] if self._gone() else self._heard())

                        if self._open() and not on:
                            self.sink.suspend()

            return True

        def _step(self) -> None:
            import numpy as np
            from sound import sound_out as SO

            o = self.o

            if not self._obey():
                return

            if o._on and o.pcm is not None and self._gone() and not self._reopen():
                self.last = None

                return

            if not o._on or self.sink is None or o.pcm is None:
                self.last = None

                if not o._on and not self.cmds:
                    self.t.stop()           # asleep until send(): only a command sets _on

                return

            if self.fx is not None and self.chain is None and not self.flushed:
                from sound import enhancer

                if enhancer.ready():                # scipy came in after the output opened:
                    o._frame = self._heard()        # opened again where it is, with the chain

                    if not self._open():
                        return

            voice, n = o.voice, len(o.pcm)
            now = time.monotonic()

            if self.last is not None and o._frame < n:
                late, queued = now - self.last[0], self.last[1]

                if late > queued + 0.01:
                    # The thread was not run for longer than the queue lasted: the sound stopped.
                    # The queue is empty now, so a longer one opens with nothing lost.
                    was, self.ahead = self.ahead, min(BUFFER_MOST, self.ahead * 2)

                    o._gap.emit(round(late, 3), round(late - queued, 3), was, self.ahead)
                    if self.ahead != was and not self._open():
                        return

            fb = 4 * self.ch                # bytes a frame, of the output open now
            free, most = self.sink.bytesFree() // fb, 2048

            if self.chain is not None:
                # The enhancer costs per piece, not per frame, while the window is busy (enhancer.
                # Chain.process): long pieces, and none while over half the queue is still there.
                room = self.sink.bufferSize() // fb
                most = max(8192, room // 2)

                if free < min(4096, room // 2):
                    free = 0

            waits = False

            while free >= 256 and o._frame < n:
                a = o._frame
                b = min(n, a + min(free, most), (a // STEP + 1) * STEP)
                k = b - a

                if o.key_next is not None and o._key_ready(a, k):
                    old, o.keyed, o.key_next = (o.keyed,), o.key_next[0], None
                    turn = self._part(old[0], a, b)     # the old sound under the new one's first 10 ms

                    if old[0] is not None:
                        old[0].close()
                else:
                    turn = None

                if o.keyed is not None:
                    o.keyed.at = a

                    if o.keyed.failed and o.keyed.get(a, b) is None:
                        o._key_bad.emit(o.keyed.failed)

                        o.keyed = None
                    elif o.keyed.get(a, b) is None:
                        self.last = None        # not made yet: waited for, no gap of the queue's own
                        waits = True

                        break

                slew = k / (RAMP * SR)
                want = (1.0 - o.keep) if voice is not None and voice.has(a) else 0.0
                r1 = self.r + max(-slew, min(slew, want - self.r))
                g = np.full((k, 1), r1, np.float32)
                m = min(k, int(RAMP * SR))          # over RAMP, however long the piece is
                g[:m, 0] = np.linspace(self.r, r1, m, dtype=np.float32)
                out = self._part(o.keyed, a, b, g if self.r or r1 else None)

                if turn is not None:
                    m = min(k, SR // 100)
                    w = np.linspace(0, 1, m, dtype=np.float32)[:, None]

                    if self.r or r1:
                        turn = self._part(old[0], a, b, g)

                    out[:m] = out[:m] * w + turn[:m] * (1 - w)

                out *= np.float32(1.0 / 32768.0)
                if o._tap_on:               # what is sung along to, before the volume, as Qt's tap has it
                    m = out.mean(axis=1).astype(np.float32, copy=False)

                    for i in range(0, k, 2048):
                        o._tapped.emit(o._gen, m[i:i + 2048].tobytes(), (a + i) / SR)

                self.r = r1
                nxt, self.fx_next = self.fx_next, None

                if nxt is not None and self.chain is not None:
                    self.chain.set_state(nxt)

                if self.chain is not None:
                    out = self.chain.process(out)

                self.io.write(SO.packed(out, self.ch))        # at full level: the volume is the output's

                o._frame, free = b, free - k

                self.wrote += k

            if o._frame >= n and self.chain is not None and not self.flushed \
                    and self.sink.bytesFree() // fb >= self.chain.latency():
                self.flushed = True             # the song's last frames still in the chain: out
                tail = self.chain.process(np.zeros((self.chain.latency(), 2), np.float32))

                self.io.write(SO.packed(tail, self.ch))

            o._mark(self._heard())

            self.last = None if waits else (
                time.monotonic(), (self.sink.bufferSize() - self.sink.bytesFree()) / fb / SR)

            if o._frame >= n and (self.chain is None or self.flushed) \
                    and self.sink.bytesFree() >= self.sink.bufferSize() - fb * 64:
                o._on = False

                self._close()
                o._ended.emit()

        def _part(self, keyed, a: int, b: int, g=None):
            """Frames a..b with the share `g` of the vocal taken out (None: whole), in `keyed`'s key
            or (None) the song's own."""
            import numpy as np

            o = self.o

            if keyed is not None and (got := keyed.get(a, b)) is not None:
                band, voc = got

                return band + voc * (1.0 - g) if g is not None else band + voc

            out, v = o.pcm[a:b].astype(np.float32), o.voice

            if g is not None and v is not None and v.data is not None and b <= len(v.data):
                out -= v.data[a:b] * g

            return out

        r, wrote, last, ahead, poke = 0.0, 0, None, BUFFER, None
        fx = fx_next = chain = None             # the Stereo Enhancer: settings, a change, the chain
        flushed = False

        def _heard(self) -> int:
            """The frame the output has reached: what was written, less what is still queued
            and what the enhancer holds (its delay; after the end, its flushed tail)."""
            if self.sink is None:
                return self.o._frame

            lat = self.chain.latency() if self.chain is not None and not self.flushed else 0

            return max(0, self.o._frame - (self.sink.bufferSize() - self.sink.bytesFree()) // (4 * self.ch) - lat)

    class SingOut(QObject):
        """Stands where LocalPlayer's QAudioOutput does."""

        def __init__(self, player) -> None:
            super().__init__(player)

            self.p = player

        def setVolume(self, v: float) -> None:              # noqa: N802
            self.p.vol = max(0.0, float(v))

            self.p.feed.volume_moved()

        def setDevice(self, d) -> None:                     # noqa: N802
            self.p.dev = d

            self.p.feed.send("device")

        def device(self):
            return self.p.dev

    class SingPlayer(QObject):
        """Stands where LocalPlayer's QMediaPlayer does, for a song on disk at 1x: the calls and
        signals it uses. `keep` is the share of the vocal left in, and may move while it plays."""

        mediaStatusChanged = pyqtSignal(object)
        playbackStateChanged = pyqtSignal(object)
        positionChanged = pyqtSignal(int)
        errorOccurred = pyqtSignal(object, str)
        _loaded = pyqtSignal(object, object)
        _warmed = pyqtSignal(str, object, object)
        _ended = pyqtSignal()
        no_output = pyqtSignal(str, float)              # as GaplessPlayer's
        _no_out = pyqtSignal(str, float)
        _gap = pyqtSignal(float, float, float, float)   # late, silent, queue was, queue now (s)
        _key_bad = pyqtSignal(str)                      # the key could not be made: the song's own is heard
        _tapped = pyqtSignal(int, bytes, float)         # the song or place it belongs to, mono float32, its second

        def __init__(self, voices, parent=None) -> None:
            from PyQt6.QtMultimedia import QMediaPlayer

            super().__init__(parent)

            self.M = QMediaPlayer
            self.voices = voices            # (source path) -> Voice, asked for when a song loads
            self.hint = None                # hint(path, frame): the song is playing from there
            self.follow = None              # follow(path, frame): ...and has played into a new chunk
            self._told = -1                 # the chunk follow() last heard of
            self.keep = 0.0                 # gain(level): the vocal's amplitude left in
            self.vol = 1.0
            self.dev = None
            self.pcm = None                 # (n, 2) int16 of the source
            self.voice = None
            self._src = QUrl()
            self._status = QMediaPlayer.MediaStatus.NoMedia
            self._state = QMediaPlayer.PlaybackState.StoppedState
            self._on = False                # the feed is writing
            self._frame = 0                 # the next frame to write
            self._at = (0, time.monotonic())    # a frame heard, and when
            self._go = False
            self._key = 0                   # semitones (key_shift): this song's
            self.keyed = None               # key_shift.Keyed while it plays in another key
            self.key_next = None            # (Keyed or None,) taken over at the next write it is ready for
            self._lock = threading.RLock()  # the writer's tick, and the calls below that change what it reads
            self._gen = 0                   # one more at each new song or place: the tap's older sound dropped
            self._tap, self._tap_on, self._tap_fmt = None, False, None
            self.out = SingOut(self)
            self.feed = _Feed(self)

            # Above the GUI and the split's threads, so a busy machine still runs it in time.
            self.feed.start(QThread.Priority.TimeCriticalPriority)

            self._warm = ("", None)         # (path, pcm) decoded ahead of setSource

            self._loaded.connect(self._took)
            self._warmed.connect(self._warm_took)
            self._ended.connect(self._end)
            self._no_out.connect(self._on_no_out)
            self._tapped.connect(self._on_tapped)

            self._beat = QTimer(self, interval=100, timeout=self._tick)

        def setAudioBufferOutput(self, out) -> None:        # noqa: N802
            """The live tap (live_audio): fed what is written, the vocal taken out, before the
            volume. It had none: the visualiser's ask failed every 250 ms, and each try left a
            QAudioBufferOutput behind on this player (2026-12-09)."""
            self._tap, self._tap_on = out, out is not None

        def _on_tapped(self, gen: int, data: bytes, pos: float) -> None:
            out = self._tap

            if out is None or gen != self._gen:
                return

            from PyQt6.QtMultimedia import QAudioBuffer, QAudioFormat

            if self._tap_fmt is None:
                f = QAudioFormat()

                f.setSampleRate(SR)
                f.setChannelCount(1)
                f.setSampleFormat(QAudioFormat.SampleFormat.Float)

                self._tap_fmt = f

            try:
                out.audioBufferReceived.emit(QAudioBuffer(QByteArray(data), self._tap_fmt, int(pos * 1e6)))
            except RuntimeError:                            # the tap was deleted
                self._tap, self._tap_on = None, False

        def set_key(self, key: float, heard: bool = True) -> None:
            """`key` semitones away, from where it is written to; the sound so far plays until the
            new one is made. `heard` False: only what the next setSource starts in."""
            was, self._key = self._key, key

            if not heard or key == was or self.pcm is None:
                return

            with self._lock:
                self._key_from(self._frame, turn=True)

        def restretch(self) -> None:
            """Another engine for keys was chosen: this song's key made again in it."""
            if self._key and self.pcm is not None:
                with self._lock:
                    self._key_from(self._frame, turn=True)

        def _key_from(self, frame: int, turn: bool = False) -> None:
            """The song's key made from `frame` on (holding _lock). `turn`: what plays goes on till then."""
            from sound import key_shift as KS

            if self.key_next is not None and self.key_next[0] is not None:
                self.key_next[0].close()

            new = KS.Keyed(self.pcm, self.voice, frame, self._key, SR) if self._key else None
            self.key_next = (new,) if turn else None

            if not turn:
                if self.keyed is not None:
                    self.keyed.close()

                self.keyed = new

        def _key_ready(self, a: int, k: int) -> bool:
            """Whether the key asked for can take over at frame `a`: a quarter second of it made."""
            new = self.key_next[0]

            if new is None:
                return True

            new.at = a

            if new.failed:
                self._key_bad.emit(new.failed)

                self.key_next = None

                return False

            return new.lo <= a and new.hi >= min(new.n, a + max(k, SR // 4))

        def _tick(self) -> None:
            if not self._on:
                return

            ms = self.position()

            self.positionChanged.emit(ms)

            v, f = self.voice, int(ms * SR / 1000)

            if self.follow is not None and v is not None and not v.done and f // STEP != self._told:
                self._told = f // STEP

                self.follow(self._src.toLocalFile(), f)

        def close(self) -> None:
            self.feed.send("quit")
            self.feed.wait(1000)

        def _mark(self, frame: int) -> None:
            self._at = (frame, time.monotonic())

        def _set(self, status=None, state=None) -> None:
            if status is not None and status != self._status:
                self._status = status

                self.mediaStatusChanged.emit(status)

            if state is not None and state != self._state:
                self._state = state

                self.playbackStateChanged.emit(state)

        # ---- what LocalPlayer calls
        def setAudioOutput(self, _o) -> None:               # noqa: N802
            pass

        def setPlaybackRate(self, _r) -> None:              # noqa: N802
            pass

        def hasAudio(self) -> bool:                         # noqa: N802
            return True

        def source(self) -> QUrl:
            return self._src

        def setSource(self, url: QUrl) -> None:             # noqa: N802
            with self._lock:                # not mid-write: it would put the old song's place back
                self.feed.send("stop")
                for x in (self.keyed, self.key_next[0] if self.key_next else None):
                    if x is not None:
                        x.close()

                self.keyed = self.key_next = None
                self._src, self.pcm, self.voice, self._go, self._frame = url, None, None, False, 0

                self._gen += 1
                self._mark(0)

            self._beat.stop()

            path, pcm = self._warm
            self._warm = ("", None)

            if url.isEmpty():
                self._set(self.M.MediaStatus.NoMedia, self.M.PlaybackState.StoppedState)
                return

            self._set(self.M.MediaStatus.LoadingMedia, self.M.PlaybackState.StoppedState)
            if pcm is not None and path == same_path(url.toLocalFile()):
                QTimer.singleShot(0, lambda: self._took(url, pcm))
                return

            threading.Thread(target=self._read, args=(url,), daemon=True, name="sing-decode").start()

        def warm(self, path: str, then) -> None:
            """`path` decoded ahead while another player plays it; then() once it is in hand
            (or could not be read: setSource then fails as it would have)."""
            path = same_path(path)              # Windows: "C:\\a" here, "C:/a" out of the QUrl

            if self._warm[0] == path:
                if self._warm[1] is not None:
                    then()

                return

            self._warm = (path, None)

            def run():
                import numpy as np

                self._warmed.emit(path, decode(path, np), then)

            threading.Thread(target=run, daemon=True, name="sing-warm").start()

        def _warm_took(self, path: str, pcm, then) -> None:
            if self._warm[0] != path:
                return

            self._warm = (path, pcm) if pcm is not None else ("", None)

            then()

        def _read(self, url: QUrl) -> None:
            import numpy as np

            self._loaded.emit(url, decode(url.toLocalFile(), np))

        def _took(self, url: QUrl, pcm) -> None:
            if url != self._src:
                return

            if pcm is None:
                self._set(self.M.MediaStatus.InvalidMedia)
                self.errorOccurred.emit(None, "could not read the song")
                return

            voice = self.voices(url.toLocalFile())

            with self._lock:
                self.voice, self.pcm = voice, pcm

                self._key_from(self._frame)

            self._set(self.M.MediaStatus.LoadedMedia)
            if self._go:
                self.play()

        def play(self) -> None:
            self._go = True

            if self.pcm is None:
                return

            with self._lock:
                if self._frame >= len(self.pcm):
                    self._frame = 0

                frame = self._frame

            if self.hint is not None:
                self.hint(self._src.toLocalFile(), frame)

            self.feed.send("play")
            self._beat.start()
            self._set(self.M.MediaStatus.BufferedMedia, self.M.PlaybackState.PlayingState)

        def pause(self) -> None:
            self._go = False

            self.feed.send("pause")
            self._beat.stop()

            if self.pcm is not None:
                self._set(state=self.M.PlaybackState.PausedState)

        def stop(self) -> None:
            self._go = False

            self.feed.send("stop")
            self._beat.stop()
            self._set(state=self.M.PlaybackState.StoppedState)

        def set_fx(self, state) -> None:
            """The Stereo Enhancer (enhancer.State, None: off). On or off, the output is opened
            again where it is, as a seek does (the chain's delay comes or goes); a change while
            on is taken up at the next write."""
            import copy

            on = state is not None and bool(state.on)
            st = copy.deepcopy(state) if on else None

            if on:
                from sound import enhancer

                enhancer.prewarm()

            was = self.feed.fx is not None
            self.feed.fx = st

            if on and was:
                self.feed.fx_next = st

                return

            if on != was and self.pcm is not None:
                self.setPosition(self.position())

        def fx_heard(self) -> bool:
            return self.feed.chain is not None

        def setPosition(self, ms: int) -> None:             # noqa: N802
            if self.pcm is None:
                return

            f = max(0, min(len(self.pcm), int(ms * SR / 1000)))

            with self._lock:                # the seek queued with the place: written from nowhere else
                self._mark(f)

                self._frame = f

                self._gen += 1
                if self._key and not (self.key_next is None and self.keyed is not None and self.keyed.covers(f)):
                    self._key_from(f)

                self.feed.send("seek", f)

            if self.hint is not None:
                self.hint(self._src.toLocalFile(), f)

        def position(self) -> int:
            f, at = self._at

            if self._on and self.pcm is not None:
                f = min(len(self.pcm), f + int((time.monotonic() - at) * SR))

            return int(f * 1000 / SR)

        def duration(self) -> int:
            return int(len(self.pcm) * 1000 / SR) if self.pcm is not None else 0

        def mediaStatus(self):                              # noqa: N802
            return self._status

        def playbackState(self):                            # noqa: N802
            return self._state

        def _on_no_out(self, what: str, secs: float) -> None:
            if what == "gave up" and self._go:
                self.pause()

            self.no_output.emit(what, secs)

        def _end(self) -> None:
            self._go = False

            self._beat.stop()
            self._set(self.M.MediaStatus.EndOfMedia, self.M.PlaybackState.StoppedState)


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--serve":
    # This child runs under pythonw with no console, so onnxruntime's import (platform.system()
    # runs `cmd /c ver`) opened a terminal window when Sing was switched on.
    try:
        sys.path.append(os.path.dirname(sys.path[0]))

        import noconsole

        noconsole.guard()
    except Exception:                                       # noqa: BLE001
        pass

    try:
        os.nice(5)
    except (AttributeError, OSError):
        pass

    try:
        # Windows 11 takes a windowless below-normal process for background work and slows it
        # (EcoQoS: E-cores, low clocks): 3.8 s a chunk on two threads, 2.5 s with this opted out.
        # Below-normal priority still yields to the app. Left to Windows when saving power.
        from system import power

        if not power.low_power():
            power.throttle(False)
    except Exception:                                       # noqa: BLE001
        pass

    serve(sys.argv[2], int(sys.argv[3]))
