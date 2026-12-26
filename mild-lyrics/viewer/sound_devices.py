"""Which device is heard: PulseAudio, and Windows' own names."""

from __future__ import annotations

import functools
import json
import os
import queue
import re
import subprocess
import sys
import threading

from media_controls import macplayer as MP
from .defaults import DEVICE_APP
from .tuning import mono

_SINKS: dict[int, tuple[str, str]] = {}      # PulseAudio's index -> (id, name)


def _pactl(*argv: str) -> str:
    out = subprocess.run(("pactl",) + argv, capture_output=True, text=True,
                         timeout=2.0)

    return out.stdout if out.returncode == 0 else ""


def _sinks() -> None:
    """_SINKS read again: only when an unknown output turns up."""
    try:
        rows = json.loads(_pactl("-f", "json", "list", "sinks") or "[]")
    except Exception:                                       # noqa: BLE001
        return

    _SINKS.clear()
    for row in rows if isinstance(rows, list) else []:
        name = str((row or {}).get("name") or "")

        if name:
            _SINKS[row.get("index")] = (name, str(row.get("description") or "")
                                        or name)


def audio_sink(app: str = DEVICE_APP) -> tuple[str, str]:
    """Where the song's sound comes out, (id, name): the player app's own
    stream on Linux, the default output on macOS and Windows; ("", "") if
    unknown."""
    if sys.platform == "darwin":
        return MP.default_output()

    if os.name == "nt":
        return windows_output()

    if not sys.platform.startswith("linux"):
        return "", ""

    try:
        streams = json.loads(_pactl("-f", "json", "list", "sink-inputs") or "[]")
        sink = None

        for stream in streams if isinstance(streams, list) else []:
            props = (stream or {}).get("properties") or {}
            who = " ".join(str(props.get(k) or "") for k in
                           ("application.name", "application.process.binary"))

            if app in who.lower():
                sink = stream.get("sink")

                break

        if sink is None:
            name = (_pactl("get-default-sink") or "").strip()

            if not name:
                return "", ""

            if name not in {n for n, _ in _SINKS.values()}:
                _sinks()

            return name, dict(_SINKS.values()).get(name, name)

        if sink not in _SINKS:
            _sinks()

        return _SINKS.get(sink, ("", ""))
    except Exception:                                       # noqa: BLE001
        return "", ""


_WIN_OUT = ("", "")     # the last output Windows named: (id, name)

WIN_GUID = re.compile(r"\{[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}\}")

WIN_NAMED = ("{a45c254e-df1c-4efd-8020-67d146a850e0},2",
             "{b3f8fa53-0004-438e-9003-51a46e139bfc},6",
             "{a45c254e-df1c-4efd-8020-67d146a850e0},14")

WINRT_NAMESPACES = ("windows.media.control", "windows.foundation",
                    "windows.foundation.collections", "windows.storage.streams")
WINRT_FIX = ("Windows' media transport needs these winrt namespaces: "
             "pip install winrt-runtime winrt-Windows.Foundation "
             "winrt-Windows.Foundation.Collections winrt-Windows.Media "
             "winrt-Windows.Media.Control winrt-Windows.Storage.Streams "
             "winrt-Windows.Media.Devices winrt-Windows.Devices.Enumeration")


@functools.lru_cache(maxsize=1)
def winrt_projection() -> str:
    """"winsdk", "winrt" or "": the projection that answers for every
    namespace, cached."""
    import importlib

    for pkg in ("winsdk", "winrt"):
        try:
            for tail in WINRT_NAMESPACES:
                importlib.import_module(f"{pkg}.{tail}")

            return pkg
        except Exception:                                   # noqa: BLE001  mismatched runtime: AttributeError
            continue

    return ""


WINRT_WAIT = 3.0       # longest any WinRT operation is waited for
THUMB_WAIT = 0.75      # a cover read's two steps, each (no cover rather than a late one)
_WINRT_KEPT: list = []  # objects of operations that never finished: never freed (see _WinrtHome)


async def _await_winrt_operation(operation):
    """Await a WinRT operation when the projection has no synchronous get()."""
    return await operation


def _run_winrt_here(call, *args, timeout: float = WINRT_WAIT):
    """Create and finish a WinRT async operation on the current thread, for at most
    `timeout`. One that runs over is cancelled, kept for good and raised as TimeoutError."""
    operation = call(*args)
    wait = getattr(operation, "wait", None)

    if callable(wait):
        status = wait(timeout)

        if int(getattr(status, "value", status)) != 0:          # 0 = AsyncStatus.STARTED
            return operation.get()
    else:
        import asyncio

        try:
            return asyncio.run(asyncio.wait_for(_await_winrt_operation(operation), timeout))
        except asyncio.TimeoutError:
            pass

    try:
        operation.cancel()
    except Exception:                                       # noqa: BLE001
        pass

    _WINRT_KEPT.append(operation)
    raise TimeoutError("Windows' media service did not answer")


class _WinrtHome:
    """The one thread every WinRT call is made on and every WinRT object is freed on.
    See docs/notes/mild-lyrics/lyrics_gui.md, 2026-10-22 "Windows freeze at startup"."""

    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self._since = 0.0                   # when the running job began; 0 while idle
        self._lock = threading.Lock()

    def here(self) -> bool:
        return threading.current_thread() is self._thread

    def call(self, fn, *args, timeout: float = WINRT_WAIT):
        """fn(*args) on the WinRT thread. Only plain values should come back out."""
        if self.here():
            return fn(*args)

        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="mild-winrt", daemon=True)

                self._thread.start()

            if self._since and mono() - self._since > timeout:
                raise TimeoutError("Windows' media service is not answering")

        box: dict = {}
        done = threading.Event()

        self._jobs.put((fn, args, box, done))
        if not done.wait(timeout):
            raise TimeoutError("Windows' media service did not answer")

        if "error" in box:
            raise box.pop("error")

        return box.pop("value", None)

    def _run(self) -> None:
        while True:
            fn, args, box, done = self._jobs.get()
            self._since = mono()

            try:
                box["value"] = fn(*args)
            except BaseException as exc:            # noqa: BLE001
                # The traceback's frames hold WinRT locals: free them here, not on the caller.
                exc.__traceback__ = exc.__context__ = exc.__cause__ = None
                box["error"] = exc
            finally:
                self._since = 0.0

                done.set()

            del fn, args, box, done         # freed here, not when the next job comes


_WINRT = _WinrtHome()


def _run_async_call(call, *args):
    """A WinRT operation's result, made on the WinRT thread (see _WinrtHome)."""
    if _WINRT.here():
        return _run_winrt_here(call, *args)

    return _WINRT.call(_run_winrt_here, call, *args)


def _win_reg_name(dev: str) -> str:
    """An output's friendly name read off the registry, when the device lookup
    will not answer."""
    found = WIN_GUID.search(dev or "")

    if not found:
        return ""

    try:
        import winreg

        path = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio"
                "\\Render\\" + found.group(0) + r"\Properties")

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            for prop in WIN_NAMED:
                try:
                    got = winreg.QueryValueEx(key, prop)[0]
                except OSError:
                    continue

                if isinstance(got, str) and got.strip():
                    return got.strip()
    except Exception:                                       # noqa: BLE001
        return ""

    return ""


def _win_short(dev: str) -> str:
    """A short label for an output with no name: the endpoint guid's first
    block."""
    found = WIN_GUID.search(dev or "")

    return f"Windows output ({found.group(0)[1:9]})" if found else "Windows output"


def windows_output() -> tuple[str, str]:
    """_windows_output, on the WinRT thread; ("", "") when it does not answer."""
    try:
        return _WINRT.call(_windows_output)
    except Exception:                                       # noqa: BLE001
        return "", ""


def _windows_output() -> tuple[str, str]:
    """Windows' current output as (interface path, name); the name is asked for only when
    the output is another one."""
    global _WIN_OUT

    try:
        try:
            from winsdk.windows.media.devices import MediaDevice
        except ImportError:
            from winrt.windows.media.devices import MediaDevice

        dev = MediaDevice.get_default_audio_render_id(0)

        if not dev:
            return "", ""

        if _WIN_OUT[0] == dev:
            return _WIN_OUT

        name = ""

        try:
            try:
                from winsdk.windows.devices.enumeration import DeviceInformation
            except ImportError:
                from winrt.windows.devices.enumeration import DeviceInformation

            info = _run_async_call(DeviceInformation.create_from_id_async, dev)
            name = (getattr(info, "name", "") or "").strip()
        except Exception:                                   # noqa: BLE001
            name = ""

        name = name or _win_reg_name(dev) or _win_short(dev)
        _WIN_OUT = (dev, name)

        return _WIN_OUT
    except Exception:                                       # noqa: BLE001
        return "", ""
