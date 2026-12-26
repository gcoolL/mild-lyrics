"""The vocal out of a mixture with demucs, loaded and released inside one call,
on the GPU where there is room, else the CPU."""

from __future__ import annotations

import contextlib

MODEL = "htdemucs"
# Seconds of audio demucs holds at once: the most the model was trained on,
# halved on each out-of-memory down to the least that still sounds right.
WINDOW = (2.0, 7.8)
# How much of each window the next one does again: demucs' own, and "Faster separation".
OVERLAP, OVERLAP_QUICK = 0.25, 0.1


def _device(want: str = "auto") -> str:
    if want == "cpu":
        return "cpu"

    import torch

    return "cuda" if torch.cuda.is_available() else "cpu"


def _vocals_only(model, mix, dev: str, seg: float, overlap: float = OVERLAP):
    """The vocal row of `apply_model(model, mix[None], split=True,
    shifts=0)[0]`, bit for bit, without summing the other sources; None if
    demucs lacks what this needs."""
    import torch

    try:
        from demucs.apply import BagOfModels, TensorChunk, apply_model
    except ImportError:
        return None

    row = list(model.sources).index("vocals")
    length = mix.shape[-1]

    def one(sub):
        batch, channels, _n = mix.shape
        seg_len = int(sub.samplerate * seg)
        stride = int((1 - overlap) * seg_len)
        weight = torch.cat([torch.arange(1, seg_len // 2 + 1, device=dev),
                            torch.arange(seg_len - seg_len // 2, 0, -1, device=dev)])
        weight = (weight / weight.max()) ** 1.0
        out = torch.zeros(batch, 1, channels, length)
        sum_weight = torch.zeros(length)

        for offset in range(0, length, stride):
            chunk = TensorChunk(mix, offset, seg_len)
            got = apply_model(sub, chunk, shifts=0, split=False, overlap=overlap,
                              progress=False, device=dev, segment=seg)
            n = got.shape[-1]

            out[..., offset:offset + seg_len] += (
                weight[:n] * got[:, row:row + 1]).to(mix.device)
            sum_weight[offset:offset + seg_len] += weight[:n].to(mix.device)
            del got

        out /= sum_weight
        return out

    if not isinstance(model, BagOfModels):
        model.to(dev)
        model.eval()
        return one(model)[0, 0]

    total, est = 0.0, 0.0

    for sub, weights in zip(model.models, model.weights):
        was = next(iter(sub.parameters())).device

        sub.to(dev)
        sub.eval()

        out = one(sub)

        sub.to(was)
        out[:, 0] *= weights[row]
        total += weights[row]
        est += out
        del out

    est[:, 0] /= total
    return est[0, 0]


def vocal(wave, rate: int, device: str = "auto", say=None, overlap: float = OVERLAP):
    """(stem, rate): the vocal of `wave` (channels, samples), at demucs' rate."""
    import torch
    from demucs.apply import apply_model
    from demucs.pretrained import get_model

    tell = say or (lambda _m: None)
    wave = torch.as_tensor(wave)                    # audio.read gives numpy
    model = get_model(MODEL)

    model.eval()
    if rate != model.samplerate:
        from . import dsp

        wave = dsp.resample(wave, rate, model.samplerate)

    if wave.shape[0] == 1 and model.audio_channels == 2:
        wave = wave.expand(2, -1)
    elif wave.shape[0] > model.audio_channels:
        wave = wave[:model.audio_channels]

    ref = wave.mean(dim=0)
    mix = (wave - ref.mean()) / (ref.std() + 1e-8)

    del wave                    # some 20 MB a minute of song, held for the whole separation

    dev = _device(device)
    seg = min(WINDOW[1], float(getattr(model, "segment", WINDOW[1]) or WINDOW[1]))

    if "vocals" not in list(model.sources):
        raise RuntimeError(f"{MODEL} has no vocal stem: {list(model.sources)}")

    try:
        # Windows slows a process it judges background (EcoQoS: E-cores, low clocks) -- the
        # editor waiting in another window's shadow: 30 s of audio took 48 s on 8 threads, 36 s
        # unthrottled. Off for the separation, back to Windows' judgement after; not on battery saving.
        from system import power

        unthrottled = not power.low_power() and power.throttle(False)
    except Exception:                                       # noqa: BLE001
        power, unthrottled = None, False

    try:
        while True:
            tell(f"separating the vocal on the {'GPU' if dev == 'cuda' else 'CPU'}"
                 " — this is the slow part…")
            try:
                with torch.no_grad():
                    only = _vocals_only(model, mix[None], dev, seg, overlap)

                    if only is None:
                        got = apply_model(model, mix[None], device=dev, split=True,
                                          overlap=overlap, shifts=0, progress=False,
                                          segment=seg)[0]
                        only = got[list(model.sources).index("vocals")]

                        del got

                break
            except RuntimeError as exc:
                if "out of memory" not in str(exc).lower():
                    raise

                with contextlib.suppress(Exception):
                    torch.cuda.empty_cache()

                if dev == "cuda" and seg > WINDOW[0]:
                    seg = max(WINDOW[0], seg / 2)
                elif dev == "cuda":
                    dev, seg = "cpu", WINDOW[1]
                else:
                    raise

        stem = only * (ref.std() + 1e-8) + ref.mean()

        return stem.clone().cpu(), model.samplerate
    finally:
        if unthrottled:
            with contextlib.suppress(Exception):
                power.throttle(True)

        del model
        with contextlib.suppress(Exception):
            torch.cuda.empty_cache()


def vocal_apart(wave, rate: int, device: str = "auto", say=None, overlap: float = OVERLAP):
    """vocal(), in a process of its own on Windows: "TTML Editor: vocal separation" in Task
    Manager (procname.py), and torch's memory back to the system the moment it ends. Where
    that process cannot be started, the editor's own, as before; one that fails says why."""
    import os

    # Off Windows too, since 12-12 (this interpreter, unnamed): run in the editor's own process,
    # demucs had every core and left its gigabytes with glibc, and the editor lagged from then
    # on (reported on Linux).
    try:
        import procname

        # Named on Linux too since 12-12 (comm "ttml-separation"); unnamed it is this interpreter.
        exe = procname.exe("editor-separation")

        if os.name == "nt" and not procname.ours(exe):
            return vocal(wave, rate, device, say, overlap)
    except Exception:                                       # noqa: BLE001
        return vocal(wave, rate, device, say, overlap)

    if not exe:
        return vocal(wave, rate, device, say, overlap)

    import shutil
    import subprocess
    import tempfile

    import numpy as np
    import torch

    tell = say or (lambda _m: None)
    root = procname.ROOT
    tmp = tempfile.mkdtemp(prefix="ttml-separation-")

    try:
        src, out = os.path.join(tmp, "mix.npy"), os.path.join(tmp, "vocal.npy")

        np.save(src, np.ascontiguousarray(np.asarray(wave), dtype=np.float32))
        del wave                                   # read back should no process start

        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            [str(root), str(root / "mild-lyrics"), os.environ.get("PYTHONPATH", "")]).rstrip(os.pathsep))
        errs = os.path.join(tmp, "stderr.txt")     # a file: a full pipe nobody reads would hang it

        try:
            with open(errs, "wb") as err_to:
                proc = subprocess.Popen([exe, "-m", "editor.stem.separate", src, str(int(rate)), device, out,
                                         str(float(overlap)), str(os.getpid())],
                                        cwd=str(root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                        stderr=err_to,     # CREATE_NO_WINDOW; POSIX takes no flags
                                        creationflags=0x08000000 if os.name == "nt" else 0)
        except OSError:
            return vocal(np.load(src), rate, device, say, overlap)

        got_rate, why = None, ""

        try:
            for raw in proc.stdout:
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                kind, _, rest = line.partition(" ")

                if kind == "say":
                    tell(rest)
                elif kind == "done":
                    got_rate = int(rest)
                elif kind == "error":
                    why = rest

            proc.wait()
            with open(errs, "rb") as f:
                err = f.read().decode("utf-8", "replace").strip()
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()     # Windows keeps the folder below while it is alive

            proc.stdout.close()

        if got_rate is None or not os.path.exists(out):
            raise RuntimeError(why or (err.splitlines()[-1] if err else
                                       f"the separating process ended ({proc.returncode})"))

        return torch.from_numpy(np.load(out)), got_rate
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _child(argv: list[str]) -> int:
    """`-m editor.stem.separate MIX.npy RATE DEVICE OUT.npy [OVERLAP [EDITOR_PID]]`: vocal_apart's other end."""
    import os
    import sys
    import threading

    try:
        import noconsole                # onnx/torch imports call `cmd /c ver`: no window for it

        noconsole.guard()
    except Exception:                                       # noqa: BLE001
        pass

    def orphaned(pid: int) -> None:
        """The editor gone: stop. Its process waited on, not a read of stdin: a thread blocked
        reading a pipe hangs Windows' CreateProcess, which torch's imports call (`cmd /c ver`)."""
        import ctypes

        k32 = ctypes.WinDLL("kernel32")
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        h = k32.OpenProcess(0x00100000, False, pid)         # SYNCHRONIZE

        if h:
            k32.WaitForSingleObject(h, 0xFFFFFFFF)
            os._exit(1)

    def orphaned_posix(pid: int) -> None:
        """The same off Windows: the editor gone, this is handed to another parent."""
        import time

        while os.getppid() == pid:
            time.sleep(1.0)

        os._exit(1)

    if len(argv) > 5:
        pid = int(argv.pop())

        threading.Thread(target=orphaned if os.name == "nt" else orphaned_posix,
                         args=(pid,), daemon=True).start()

    try:
        sys.stdout.reconfigure(encoding="utf-8")        # what vocal_apart reads; pythonw says cp1252
    except Exception:                                   # noqa: BLE001
        pass

    def say(msg: str) -> None:
        sys.stdout.write("say " + str(msg).replace("\n", " ") + "\n")
        sys.stdout.flush()

    try:
        import numpy as np
        import torch
        from editor.stem import spare_cores

        src, rate, device, out, *rest = argv

        def handed():
            """The mix, and its file gone: /tmp is memory on many a Linux."""
            mix = np.load(src)

            with contextlib.suppress(OSError):
                os.remove(src)

            return torch.from_numpy(mix)

        with spare_cores():
            stem, srate = vocal(handed(), int(rate), device, say, float(rest[0]) if rest else OVERLAP)

        np.save(out, stem.numpy().astype(np.float32))
        sys.stdout.write(f"done {int(srate)}\n")
    except Exception as e:                                  # noqa: BLE001
        sys.stdout.write("error " + f"{type(e).__name__}: {e}".replace("\n", " ")[:300] + "\n")
        sys.stdout.flush()
        return 1

    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    import sys as _sys

    raise SystemExit(_child(_sys.argv[1:]))
