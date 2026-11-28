"""Sing: the vocal turned down in Mild Lyrics' own player. A small separation model finds the
vocal chunk by chunk, starting where the song is playing; SingPlayer plays the song's samples
minus as much of that vocal as the slider says, so the level moves at once.
Notes: docs/notes/mild-lyrics/sing.md."""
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
BUFFER = 0.12                # seconds of sound queued ahead in the output
RAMP = 0.03                  # seconds a change of vocal level or volume is spread over
_HEARD = re.compile(r"yt_([\w-]{11})_a\.")


def usable() -> str:
    """"" when a song can be split here, else what is missing."""
    import importlib.util as U
    for mod, name in (("numpy", "numpy"), ("onnxruntime", "onnxruntime")):
        if U.find_spec(mod) is None:
            return f"Sing needs {name} (pip install {name})"
    return "" if shutil.which("ffmpeg") else "Sing needs ffmpeg"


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
    """The vocal of chunk `i` of mix (2, n) float32: (2, <=STEP). Chunks do not depend on each other."""
    trim, n = N_FFT // 2, mix.shape[1]
    a = i * STEP - trim
    seg = np.zeros((2, CHUNK), np.float32)
    lo, hi = max(0, a), min(n, a + CHUNK)
    seg[:, lo - a:hi - a] = mix[:, lo:hi]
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


SLOW = 0.6          # a CPU chunk taking this share of its own length is too close to the play position


def more_threads() -> int:
    """The most the split takes when two fall behind: four, or half the machine if that is less."""
    return max(1, min(4, (os.cpu_count() or 2) // 2))


GPU_AGREE = 25.0    # dB: a GPU answer this close to the CPU's is the same vocal
GPU_TRIES = 2       # starts that may end mid-check (closed, hung, crashed) before the GPU is given up


def _gpu_mark(model: str, ort) -> tuple[str, pathlib.Path | None]:
    """The GPU provider to try and its verdict file beside the model: "ok", "bad …" or "trying N"."""
    have = ort.get_available_providers()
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
        try:
            cmd = cmds.get(timeout=IDLE) if job is None else cmds.get_nowait()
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
            elif op == "song":
                pcm = decode(cmd["src"], np)
                if pcm is None:
                    say(ev="failed", key=cmd["key"], why="could not read the song")
                    continue
                n = len(pcm)
                mm = np.lib.format.open_memmap(cmd["part"], mode="w+", dtype=np.int16, shape=(n, 2))
                job = {"key": cmd["key"], "mix": (pcm.T / 32768.0).astype(np.float32), "mm": mm, "n": n,
                       "todo": set(range(chunks_of(n))), "at": int(cmd.get("chunk", 0)), "out": cmd["out"],
                       "part": cmd["part"]}
                say(ev="open", key=job["key"], n=n)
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
            job["mm"].flush()
            try:
                got = subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-y", "-f", "s16le",
                                      "-ar", str(SR), "-ac", "2", "-i", "-", "-c:a", "flac", "-f", "flac",
                                      job["out"] + f".{os.getpid()}.part"],
                                     input=job["mm"].tobytes(), capture_output=True)
                if got.returncode == 0:
                    os.replace(job["out"] + f".{os.getpid()}.part", job["out"])
            except Exception:                               # noqa: BLE001
                pass
            say(ev="done", key=job["key"])
            job = None


def fetch_model(folder: pathlib.Path) -> str:
    """The model's path, downloaded on first use and checked against MODEL_SHA."""
    import urllib.request
    p = folder / MODEL
    if p.exists():
        return str(p)
    folder.mkdir(parents=True, exist_ok=True)
    tmp, h = p.with_suffix(".part"), hashlib.sha256()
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


# ---------------------------------------------------------------- the files
class Store:
    """`<key>_vocal.flac` per split song, and `<key>.npy` while one is being split; no index,
    the files' times order them."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder = folder

    @staticmethod
    def key(src: str) -> str:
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

    def part(self, src: str) -> str:
        return str(self.folder / f"{self.key(src)}.{os.getpid()}.npy")

    def has(self, src: str) -> bool:
        return os.path.exists(self.vocal(src))

    def drop(self, src: str) -> None:
        pathlib.Path(self.vocal(src)).unlink(missing_ok=True)

    def shed(self, cap: int = CAP, spare: str = "") -> None:
        """Least recently sung first until the vocals fit in `cap`; and what dead splits left."""
        try:
            for p in list(self.folder.glob("*.npy")) + list(self.folder.glob("*.part")) \
                    + list(self.folder.glob("*.m4a")):
                if time.time() - p.stat().st_mtime > 3600:
                    p.unlink(missing_ok=True)
            rows = [(p.stat().st_mtime, p.stat().st_size, p) for p in self.folder.glob("*_vocal.flac")]
        except OSError:
            return
        total, keep = sum(r[1] for r in rows), self.key(spare) if spare else None
        for _at, size, p in sorted(rows, key=lambda r: r[0]):
            if total <= cap:
                break
            if keep and p.name.startswith(keep + "_"):
                continue
            p.unlink(missing_ok=True)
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

    def has(self, frame: int) -> bool:
        r = self.ready
        return r is not None and self.data is not None and bool(r[min(len(r) - 1, max(0, frame) // STEP)])


QObject = None
if not (__name__ == "__main__" and sys.argv[1:2] == ["--serve"]):   # the splitting process needs no Qt
    try:
        from PyQt6.QtCore import QObject, QThread, QTimer, QUrl, pyqtSignal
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
            self._queue: list[str] = []
            self._now: str | None = None
            self._proc = None
            self._t0 = 0.0
            self._gpu_try = self._hung = None     # the child checking its GPU; one killed for hanging

        def voice(self, src: str) -> Voice:
            """`src`'s Voice: loading from its kept file, or empty until want() has it split."""
            import numpy as np
            with self._lock:
                v = self._voices.pop(src, None)
                if v is None:
                    v = Voice(src, self.store.key(src))
                    if self.store.has(src):
                        threading.Thread(target=self._read, args=(v, np), daemon=True, name="sing-read").start()
                self._voices[src] = v
                for old in list(self._voices)[:-3]:
                    if old != self._now and old not in self._queue:
                        del self._voices[old]
            return v

        def _read(self, v: Voice, np) -> None:
            pcm = decode(self.store.vocal(v.src), np)
            if pcm is None:
                self.store.drop(v.src)      # unreadable: split again
                self.want(v.src, first=True)
                return
            try:
                os.utime(self.store.vocal(v.src))
            except OSError:
                pass
            v.n, v.ready = len(pcm), np.ones(chunks_of(len(pcm)), bool)
            v.data, v.done = pcm, True

        def want(self, src: str, first: bool = False, frame: int = 0) -> None:
            """Any thread. `first`: the song playing now, at `frame`; it goes ahead of anything else."""
            if not src:
                return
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
            with self._lock:
                if src == self._now:
                    self._send(op="at", key=self.store.key(src), chunk=max(0, frame) // STEP)

        def close(self) -> None:
            with self._lock:
                self._queue.clear()
                proc, self._proc, self._now = self._proc, None, None
            if proc is not None:
                try:
                    proc.kill()
                except OSError:
                    pass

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
                        self._proc = popen([sys.executable, os.path.abspath(__file__), "--serve", real(model),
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
                    src = self._now
                    v = self._voices.get(src) if src else None
                if v is None or ev.get("key") != v.key:
                    continue                # a song given up on
                what = ev.get("ev")
                if what == "open":
                    v.n = int(ev["n"])
                    v.ready = np.zeros(chunks_of(v.n), bool)
                    v.data = np.load(v.part, mmap_mode="r")
                elif what == "chunk" and v.ready is not None:
                    v.gpu = bool(ev.get("gpu"))
                    if not v.ready.any():
                        self._note("sing-first", after=round(time.monotonic() - self._t0, 2), gpu=v.gpu)
                    v.ready[int(ev["i"])] = True
                elif what == "done":
                    v.done = True
                    with self._lock:
                        self._now = None
                    try:
                        os.unlink(v.part)   # (still mapped: it goes when the Voice does)
                    except OSError:
                        pass
                    self._note("sing-split", ok=True, took=round(time.monotonic() - self._t0, 1), gpu=v.gpu)
                    self.store.shed(spare=src)
                    self.ready.emit(src)
                    self._pump()
                elif what == "failed":
                    self._fail(src, str(ev.get("why", "")))
            with self._lock:
                src = self._now if self._proc is proc else None
                if self._proc is proc:
                    self._proc = None
            if src and self._hung is proc:
                with self._lock:            # the GPU hung: the next child starts on the CPU
                    self._now = None
                self.want(src, first=True)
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

        def run(self) -> None:
            self.t = QTimer()
            self.t.setInterval(5)
            self.t.timeout.connect(self.tick)
            self.t.start()
            self.exec()
            self.t.stop()
            self._close()

        def _close(self) -> None:
            if self.sink is not None:
                self.sink.stop()
                self.sink, self.io = None, None

        def _open(self) -> bool:
            from PyQt6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
            self._close()
            fmt = QAudioFormat()
            fmt.setSampleRate(SR)
            fmt.setChannelCount(2)
            # Named stereo: without it the stream is aux0,aux1, which the volume bar leaves to voice chat.
            fmt.setChannelConfig(QAudioFormat.ChannelConfig.ChannelConfigStereo)
            fmt.setSampleFormat(QAudioFormat.SampleFormat.Float)
            dev = self.o.dev if self.o.dev is not None else QMediaDevices.defaultAudioOutput()
            self.sink = QAudioSink(dev, fmt)
            self.sink.setBufferSize(int(BUFFER * SR) * 8)
            self.io = self.sink.start()
            self.wrote = 0
            self.g = self.o.vol     # a fresh output starts at its volume: a fade-in starts at 0, not at the last song's
            return self.io is not None

        def tick(self) -> None:
            import numpy as np
            o = self.o
            while self.cmds:
                what, arg = self.cmds.pop(0)
                if what == "quit":
                    self.quit()
                    return
                if what == "stop":
                    self._close()
                    o._on = False
                elif what == "seek":
                    o._frame = arg
                    if self.sink is not None:
                        on = o._on
                        self._open()        # what was queued belongs to the old place
                        if not on:
                            self.sink.suspend()
                    o._mark(arg)
                elif what == "play":
                    if self.sink is None:
                        if not self._open():
                            o._failed.emit("the output would not open")
                            return
                    else:
                        self.sink.resume()
                    o._on = True
                elif what == "pause" and self.sink is not None:
                    self.sink.suspend()
                    o._on = False
                    o._mark(self._heard())
                elif what == "device" and self.sink is not None:
                    on, o._frame = o._on, self._heard()
                    self._open()
                    if not on:
                        self.sink.suspend()
            if not o._on or self.sink is None or o.pcm is None:
                return
            pcm, voice, n = o.pcm, o.voice, len(o.pcm)
            free = self.sink.bytesFree() // 8
            while free >= 256 and o._frame < n:
                a = o._frame
                b = min(n, a + min(free, 2048), (a // STEP + 1) * STEP)
                k = b - a
                slew = k / (RAMP * SR)
                want = (1.0 - o.keep) if voice is not None and voice.has(a) else 0.0
                r1 = self.r + max(-slew, min(slew, want - self.r))
                g1 = self.g + max(-slew, min(slew, o.vol - self.g))
                out = pcm[a:b].astype(np.float32)
                if (self.r or r1) and voice is not None and voice.data is not None and b <= len(voice.data):
                    out -= voice.data[a:b] * np.linspace(self.r, r1, k, dtype=np.float32)[:, None]
                out *= np.linspace(self.g, g1, k, dtype=np.float32)[:, None] / 32768.0
                self.r, self.g = r1, g1
                self.io.write(out.tobytes())
                o._frame, free = b, free - k
                self.wrote += k
            o._mark(self._heard())
            if o._frame >= n and self.sink.bytesFree() >= self.sink.bufferSize() - 8 * 64:
                o._on = False
                self._close()
                o._ended.emit()

        r, g, wrote = 0.0, 0.0, 0

        def _heard(self) -> int:
            """The frame the output has reached: what was written, less what is still queued."""
            if self.sink is None:
                return self.o._frame
            return max(0, self.o._frame - (self.sink.bufferSize() - self.sink.bytesFree()) // 8)

    class SingOut(QObject):
        """Stands where LocalPlayer's QAudioOutput does."""

        def __init__(self, player) -> None:
            super().__init__(player)
            self.p = player

        def setVolume(self, v: float) -> None:              # noqa: N802
            self.p.vol = max(0.0, float(v))

        def setDevice(self, d) -> None:                     # noqa: N802
            self.p.dev = d
            self.p.feed.cmds.append(("device", None))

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
        _failed = pyqtSignal(str)

        def __init__(self, voices, parent=None) -> None:
            from PyQt6.QtMultimedia import QMediaPlayer
            super().__init__(parent)
            self.M = QMediaPlayer
            self.voices = voices            # (source path) -> Voice, asked for when a song loads
            self.hint = None                # hint(path, frame): the song is playing from there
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
            self.out = SingOut(self)
            self.feed = _Feed(self)
            self.feed.start()
            self._warm = ("", None)         # (path, pcm) decoded ahead of setSource
            self._loaded.connect(self._took)
            self._warmed.connect(self._warm_took)
            self._ended.connect(self._end)
            self._failed.connect(lambda why: self.errorOccurred.emit(None, why))
            self._beat = QTimer(self, interval=100, timeout=lambda: self._on and self.positionChanged.emit(
                self.position()))

        def close(self) -> None:
            self.feed.cmds.append(("quit", None))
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
            self.feed.cmds.append(("stop", None))
            self._src, self.pcm, self.voice, self._go, self._frame = url, None, None, False, 0
            self._mark(0)
            self._beat.stop()
            path, pcm = self._warm
            self._warm = ("", None)
            if url.isEmpty():
                self._set(self.M.MediaStatus.NoMedia, self.M.PlaybackState.StoppedState)
                return
            self._set(self.M.MediaStatus.LoadingMedia, self.M.PlaybackState.StoppedState)
            if pcm is not None and path == url.toLocalFile():
                QTimer.singleShot(0, lambda: self._took(url, pcm))
                return
            threading.Thread(target=self._read, args=(url,), daemon=True, name="sing-decode").start()

        def warm(self, path: str, then) -> None:
            """`path` decoded ahead while another player plays it; then() once it is in hand
            (or could not be read: setSource then fails as it would have)."""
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
            self.voice = self.voices(url.toLocalFile())
            self.pcm = pcm
            self._set(self.M.MediaStatus.LoadedMedia)
            if self._go:
                self.play()

        def play(self) -> None:
            self._go = True
            if self.pcm is None:
                return
            if self._frame >= len(self.pcm):
                self._frame = 0
            if self.hint is not None:
                self.hint(self._src.toLocalFile(), self._frame)
            self.feed.cmds.append(("play", None))
            self._beat.start()
            self._set(self.M.MediaStatus.BufferedMedia, self.M.PlaybackState.PlayingState)

        def pause(self) -> None:
            self._go = False
            self.feed.cmds.append(("pause", None))
            if self.pcm is not None:
                self._set(state=self.M.PlaybackState.PausedState)

        def stop(self) -> None:
            self._go = False
            self.feed.cmds.append(("stop", None))
            self._beat.stop()
            self._set(state=self.M.PlaybackState.StoppedState)

        def setPosition(self, ms: int) -> None:             # noqa: N802
            if self.pcm is None:
                return
            f = max(0, min(len(self.pcm), int(ms * SR / 1000)))
            self._mark(f)
            self._frame = f
            self.feed.cmds.append(("seek", f))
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

        def _end(self) -> None:
            self._go = False
            self._beat.stop()
            self._set(self.M.MediaStatus.EndOfMedia, self.M.PlaybackState.StoppedState)


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--serve":
    try:
        os.nice(5)
    except (AttributeError, OSError):
        pass
    serve(sys.argv[2], int(sys.argv[3]))
