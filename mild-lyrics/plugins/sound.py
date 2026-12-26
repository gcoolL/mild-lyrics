"""Plugins that find audio, and those that change it (API 8)."""

from __future__ import annotations

import os
import pathlib
import re
import socket
import struct
import threading
import time

from .hooks import _PLUGINS, _STAGES
from .manifest import _log, grant_path, permissions
from .overlay_specs import _num

# ------------------------------------------------------------ audio sources
AUDIO_URL_MAX = 8000
AUDIO_KEEP = 3600.0         # how long an answer's link is used when it gives no `expires`
AUDIO_KEEP_MAX = 7 * 86400.0
SLOW = "slow"               # Plugin.find_audio: no answer in time (asked again next time, unlike None)


def _audio_file(p: process.Plugin, raw: str) -> str:
    """A local file an audio answer names, as a file:// address: only inside
    the plugin's own folders or a folder it was granted."""
    import urllib.parse
    import urllib.request

    if raw.lower().startswith("file:"):
        parts = urllib.parse.urlsplit(raw)

        if parts.netloc not in ("", "localhost"):
            raise ValueError("a file:// address on another computer is refused")

        raw = urllib.request.url2pathname(parts.path)

    if os.name == "nt":
        # never resolve a UNC or device path a plugin names: opening one can
        # reach out over the network
        win = pathlib.PureWindowsPath(raw)

        if raw.startswith(("\\", "/")) or not win.drive or not win.is_absolute():
            raise ValueError("network, device and relative paths are refused")

    path = pathlib.Path(raw)

    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("a file is given by its absolute path")

    real = pathlib.Path(os.path.realpath(path))
    homes = [p.dir, p._file.parent]

    for f in permissions(p.manifest)["folders"]:
        try:
            homes.append(grant_path(f, p.values))
        except ValueError:
            pass

    if not any(real.is_relative_to(pathlib.Path(os.path.realpath(h))) for h in homes):
        raise ValueError(f"{raw} is outside the folders it may read")

    if not real.is_file():
        raise ValueError(f"{raw} is not a file")

    return real.as_uri()


def audio_answer(p: process.Plugin, data) -> dict | None:
    """api.audio_source()'s answer, checked: {"url", "len", "expires",
    "source"}, or None for no answer. An https link must be on a site its
    network permission lists; a file, in a folder it may read. Runs off the
    GUI thread (it looks at the disk)."""
    if data is None:
        return None

    if not isinstance(data, dict):
        raise ValueError("an audio answer is an object, or None")

    raw = str(data.get("url") or "").strip()

    if not raw:
        return None

    if len(raw) > AUDIO_URL_MAX or any(c in raw for c in "\0\r\n"):
        raise ValueError("an unreadable url")

    if raw.lower().startswith(("https://", "http://")):
        import urllib.parse
        from plugins import plugin_proxy as PX

        parts = urllib.parse.urlsplit(raw)

        # no user@ and no backslashes: one host, however the player reads it
        try:
            port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        except ValueError:
            raise ValueError("an unreadable port") from None

        if "@" in parts.netloc or "\\" in raw or not parts.hostname:
            raise ValueError("a link names its site plainly")

        listed = parts.scheme.lower() == "https" and port == 443 \
            and PX.allowed(parts.hostname, permissions(p.manifest)["network"])

        if not listed:
            if not p.home_on():
                raise ValueError(f"{parts.hostname} is not a site its network permission lists"
                                 + (" (Home servers is off)" if permissions(p.manifest)["home_servers"] else ""))

            if not PX.home_only(parts.hostname, port):
                raise ValueError(f"{parts.hostname} is not on the home network")

        url = raw
    elif re.match(r"[a-z][a-z0-9+.-]*:", raw, re.I) and not re.match(r"(file:|[a-z]:[\\/])", raw, re.I):
        raise ValueError("a link is https:// (http:// on a home server), or a local file")
    else:
        url = _audio_file(p, raw)

    now = time.time()
    expires = _num(data, "expires", 0.0, 1e11, 0.0) or now + AUDIO_KEEP

    return {"url": url, "len": _num(data, "length", 0.0, 86400.0, 0.0),
            "expires": min(expires, now + AUDIO_KEEP_MAX), "source": f"plugin:{p.id}"}


def audio_sources() -> list[str]:
    """The running plugins that offer audio, as "plugin:<id>", in load order."""
    return [f"plugin:{p.id}" for p in list(_PLUGINS.values())
            if p.running and p.audio and permissions(p.manifest)["audio"]]


def find_audio(track: dict, timeout: float, passed=lambda: False) -> tuple[dict | None, tuple]:
    """(the first audio a running plugin offers for `track`, or None; the
    sources that did not answer within `timeout`, as "plugin:<id>"). Asked in
    load order, each given `timeout` seconds; `passed()` true stops the asking:
    the song was skipped past. Blocks; never on the GUI thread."""
    slow = []

    for p in list(_PLUGINS.values()):
        if passed():
            break

        got = p.find_audio(track, timeout)

        if got is SLOW:
            _log(p.id, f"audio: no answer within {timeout:g}s")
            slow.append(f"plugin:{p.id}")
        elif got:
            return got, tuple(slow)

    return None, tuple(slow)


# ---------------------------------------------------------------- audio effects (API 8)
class _Stage:
    """One plugin's api.audio_effect() as a stage of the Stereo Enhancer's chain (enhancer.
    STAGE_SOURCE), run on the player's writer thread. A block goes to the plugin over its
    socket and must come back within DEADLINE of the block's own time; else it passes by
    untouched (counted in missed), and nothing more is sent until the late answer is in."""
    DEADLINE = 0.5
    HEAD = struct.Struct("<IIII")       # sequence, frames, rate, flags (1: reset)
    FRAMES_MAX = 1 << 16                # an answer longer than this is not one

    def __init__(self, pid: str) -> None:
        self.id = pid
        self.lock = threading.Lock()
        self.seq = 0
        self.waiting: int | None = None # a sequence sent and not yet answered
        self.buf = bytearray()
        self.flags = 1
        self.missed = 0
        self.done = 0
        self.rate = 48000
        self.sock = None                # the channel `waiting` and `buf` belong to: a restarted plugin's is new
        self.broken = False             # it is out of step for good: no more blocks to this one

    def _plugin(self):
        p = _PLUGINS.get(self.id)

        return p if p is not None and p.running and p.effect is not None and p.fx_sock is not None else None

    def live(self) -> bool:
        return self._plugin() is not None

    @property
    def latency_s(self) -> float:
        p = self._plugin()

        return float(p.effect["latency"]) if p is not None else 0.0

    def reset(self) -> None:
        self.flags = 1

    def _answer(self, sock, until: float) -> tuple | None:
        """(sequence, data) of the next answer, read by `until`; None when not all in by then."""
        while True:
            if len(self.buf) >= self.HEAD.size:
                seq, frames, _r, _f = self.HEAD.unpack_from(self.buf)

                if frames > self.FRAMES_MAX:
                    self.broken = True

                    raise OSError("the plugin answered out of step")

                need = self.HEAD.size + frames * 8

                if len(self.buf) >= need:
                    data = bytes(self.buf[self.HEAD.size:need])

                    del self.buf[:need]
                    return seq, data

            sock.settimeout(max(0.0, until - time.monotonic()))   # past it: one look, not blocking
            try:
                got = sock.recv(1 << 16)
            except (socket.timeout, BlockingIOError, InterruptedError):
                return None

            if not got:
                raise OSError("the plugin closed its audio channel")

            self.buf += got

    def __call__(self, x):
        import numpy as np

        p = self._plugin()

        if p is None:
            return None

        n, rate = len(x), int(self.rate)

        with self.lock:
            sock = p.fx_sock

            if sock is not self.sock:
                self.sock, self.broken = sock, False
                self.waiting, self.flags = None, 1

                self.buf.clear()

            if sock is None or self.broken:
                return None

            try:
                if self.waiting is not None:            # a late one: in now, or still passed by
                    got = self._answer(sock, time.monotonic())

                    if got is None:
                        self.missed += 1
                        return None

                    self.waiting = None

                self.seq = (self.seq + 1) & 0xFFFFFFFF
                self.broken = True              # half a block sent leaves the two out of step

                sock.settimeout(0.05)
                sock.sendall(self.HEAD.pack(self.seq, n, rate, self.flags)
                             + np.ascontiguousarray(x, np.float32).tobytes())

                self.broken = False
                self.flags = 0
                got = self._answer(sock, time.monotonic() + max(0.002, n / rate * self.DEADLINE))

                if got is None:
                    self.waiting, self.missed = self.seq, self.missed + 1

                    return None

                seq, data = got

                if seq != self.seq or len(data) != n * 8:
                    return None

                self.done += 1
                return np.frombuffer(data, np.float32).reshape(n, 2)
            except OSError:
                self.missed += 1
                return None


def effect_stages(ids: list, rate: int) -> list:
    """The Stereo Enhancer's plugin stages for `ids`, in order (enhancer.STAGE_SOURCE). One stage
    per plugin, kept: a plugin started later is taken up by the stage already in the chain."""
    out = []

    for pid in ids:
        st = _STAGES.get(pid)

        if st is None:
            st = _STAGES[pid] = _Stage(pid)

        st.rate = rate

        out.append(st)

    return out


def effects() -> list[tuple[str, str, bool]]:
    """(id, name, running with an effect) of every installed plugin that may be one."""
    return [(p.id, p.name, p.running and p.effect is not None) for p in _PLUGINS.values()
            if permissions(p.manifest)["audio_effect"]]


def effect_stats(pid: str) -> tuple[int, int]:
    """(blocks done, blocks passed by) of a plugin's stage."""
    st = _STAGES.get(pid)

    return (st.done, st.missed) if st is not None else (0, 0)


def _hook_enhancer() -> None:
    try:
        from sound import enhancer

        enhancer.STAGE_SOURCE[0] = effect_stages
    except Exception:                                       # noqa: BLE001
        pass


_hook_enhancer()


# Imported last: what is in there builds on this file.
from . import process  # noqa: E402
