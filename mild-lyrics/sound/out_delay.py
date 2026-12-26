"""How long this process's own audio takes from its stream to the output
device, read off PipeWire. Qt's player position counts only Qt's own buffer,
so it runs ahead of the sound by this much. Notes: docs/notes/mild-lyrics/
out_delay.md."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

MODES = ("auto", "off")
mode = "auto"
REFRESH = 10.0          # seconds between readings, while someone asks
REFRESH_FIRST = 1.0     # ...until one was read off a playing stream
MOST = 0.5              # past this a reading is a fault, not a delay
EASE = 0.5              # seconds a changed reading is taken up over, while playing
UNSEEN = 0.5            # not asked for this long: nobody is watching, taken at once

# `ok`: something was read. `exact`: off a stream of ours, not only the output's own word.
# `block`: seconds of sound the output takes at once.
_got = {"sec": 0.0, "block": 0.0, "blocks": 1.0, "at": -1e9, "ok": False, "busy": False, "exact": False}
_out = {"name": ""}     # the output the song goes to, its PipeWire node name
# Each kind of clock's own (delay's `blocks`): what it was last told, easing.
_shown = {k: {"from": 0.0, "to": 0.0, "t0": -1e9, "seen": -1e9} for k in (False, True)}
# A stream of ours makes the output take less at once than it does for the song (hold):
# readings wait; `read`: one came in all the same.
_held = {"on": 0, "read": False}
_lock = threading.Lock()
_NEXT = re.compile(r"[\s,]*")


def delay(blocks: bool = False) -> float:
    """Seconds of output delay now (0 when off, unmeasured or not PipeWire).
    Never waits: a stale reading is refreshed on a thread, and one that changed
    is eased in, so the words and the playhead never step with it.
    `blocks`: for a clock that counts what the output has taken
    (gapless_player). PipeWire's figure is from the start of a block, such a
    clock runs through the middle of it: half a block more (2026-12-15, against
    the speakers' driver)."""
    if mode == "off" or not sys.platform.startswith("linux"):
        return 0.0

    now = time.monotonic()

    if now - _got["at"] > (REFRESH if _got["exact"] else REFRESH_FIRST) and not (_held["on"] and _got["ok"]):
        _ask()

    return _eased(now, blocks)


def hold(on: bool) -> None:
    """A stream that has the output take little at once is open (the editor's scrub): what is read
    meanwhile is not what the song will have, whose clock would be off by the difference."""
    with _lock:                 # one may open before the last has closed
        _held["on"] += 1 if on else -1

    if not _held["on"] and _held["read"]:
        _held["read"] = False
        _got["at"], _got["exact"] = -1e9, False


def at_block(block: float) -> float:
    """delay(blocks=True) for a stream of which the output takes `block` s at once, from the last
    reading: the device's own part is the same, the blocks counted in it are not (2026-12-26)."""
    if mode == "off" or not _got["ok"]:
        return 0.0

    return max(0.0, _got["sec"] + (block - _got["block"]) * _got["blocks"]) + block / 2.0


def _ask() -> None:
    if not _got["busy"]:
        _got["busy"] = True

        threading.Thread(target=_refresh, name="out-delay", daemon=True).start()


def _eased(now: float, blocks: bool = False) -> float:
    with _lock:
        s, sec = _shown[blocks], (_got["sec"] + (_got["block"] / 2.0 if blocks else 0.0) if _got["ok"] else 0.0)
        watched = now - s["seen"] <= UNSEEN
        s["seen"] = now

        if sec != s["to"]:
            s["from"] = _at(s, now) if watched else sec
            s["to"], s["t0"] = sec, now

        return _at(s, now)


def _at(s: dict, now: float) -> float:
    k = (now - s["t0"]) / EASE

    if k >= 1.0:
        return s["to"]

    return s["from"] + (s["to"] - s["from"]) * max(0.0, k)


def playing_to(device) -> None:
    """The song's output (a QAudioDevice) is, or is about to be, opened: its
    delay is read now where it is not known, so the first seconds of a song are
    not timed without one. Any thread; never waits."""
    if mode == "off" or not sys.platform.startswith("linux"):
        return

    try:
        name = bytes(device.id()).decode("utf-8", "replace")
    except Exception:                                   # noqa: BLE001
        return

    if name != _out["name"]:
        _out["name"], _got["exact"] = name, False
        _got["at"] = -1e9

    if not _got["exact"]:
        _ask()


LOSSLESS = frozenset({".wav", ".flac", ".aif", ".aiff", ".w64", ".wv", ".ape"})
LOSSLESS_GAP = 0.030    # Qt's position leads lossy sound by this much more


def is_lossless(path) -> bool:
    ext = os.path.splitext(str(path or "").split("?", 1)[0])[1].lower()

    return ext in LOSSLESS


def for_source(path, d: float) -> float:
    """The delay to take off for this file: Qt reads lossless files ~30 ms
    later than lossy ones (2026-11-26, docs/notes/mild-lyrics/sound/out_delay.md)."""
    return max(0.0, d - LOSSLESS_GAP) if is_lossless(path) else d


def lossy_lead(path, rate: float = 1.0) -> float:
    """Song seconds QMediaPlayer reads a lossy file ahead of the same audio as
    a lossless one, at `rate`: about LOSSLESS_GAP / rate (measured 2026-12-10
    on Windows: 29-36 ms at 1x, 41-46 at 0.69x, 58 at 0.5x). Applies however
    little `delay()` is, so it also holds where auto reads 0 (Windows)."""
    if mode == "off" or is_lossless(path):
        return 0.0

    return LOSSLESS_GAP / max(0.1, float(rate))


STRETCH_WINDOW = 0.12   # Qt's Signalsmith Stretch presetDefault block, seconds
# On Windows the whole chain, recorded from the speakers (2026-12-10), holds
# back less than that formula by this much times (1 - rate): 17 ms at 0.8x,
# 26 at 0.69x, 42 at 0.5x, with clicks and with sustained tones alike. Cause
# not pinned down (an output buffer counted in song seconds would do it).
# Linux keeps the formula: it was confirmed by ear there and not re-measured.
STRETCH_SLACK = 0.084 if sys.platform == "win32" else 0.0


def stretch(rate: float, compensated: bool = True) -> float:
    """Song seconds Qt's time-stretcher (pitch compensation, any rate but 1)
    holds back and Qt does not count: half a window in, half a window out,
    less STRETCH_SLACK * (1 - rate)."""
    if mode == "off" or not compensated or abs(rate - 1.0) < 1e-3:
        return 0.0

    return max(0.0, STRETCH_WINDOW / 2.0 * (1.0 + rate)
               - STRETCH_SLACK * (1.0 - rate))


def said() -> str:
    """What auto has measured, for a setting's note."""
    if mode == "off":
        return "off"

    if not sys.platform.startswith("linux"):
        return "auto · not measured on this system"

    if not _got["ok"]:
        return "auto · not measured yet"

    return f"auto · {_got['sec'] * 1000.0:.0f} ms"


def _refresh() -> None:
    name = _out["name"]

    try:
        got, exact, block, blocks = _read(os.getpid(), name)
    except Exception:                                   # noqa: BLE001
        got, exact, block, blocks = None, False, 0.0, 1.0

    if name == _out["name"]:                # else read off the output before this one
        if got is not None:
            _got["sec"], _got["block"], _got["ok"], _got["exact"] = got, block, True, exact
            _got["blocks"] = blocks
            _held["read"] = bool(_held["on"])

        _got["at"] = time.monotonic()

    _got["busy"] = False


def _run(*cmd: str) -> str:
    if not shutil.which(cmd[0]):
        return ""

    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=3.0).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _objects(text: str) -> list:
    """json.loads of a dump (a list), an object at a time: made in one call, half a megabyte of
    it held every other thread up, the window's too, every REFRESH while a song plays."""
    read, out = json.JSONDecoder().raw_decode, []
    at = text.index("[") + 1

    while (m := _NEXT.match(text, at)) and m.end() < len(text) and text[m.end()] != "]":
        got, at = read(text, m.end())

        out.append(got)

    return out


def _live_quantum(driver: int) -> tuple[int, int] | None:
    """(quantum, rate) the driver runs at now, from pw-top's second sample."""
    rows = _run("pw-top", "-b", "-n", "2").splitlines()

    for line in reversed(rows):
        f = line.split()

        if len(f) > 3 and f[1] == str(driver) and f[2].isdigit() and f[3].isdigit():
            q, r = int(f[2]), int(f[3])

            return (q, r) if q and r else None

    return None


def measure(pid: int | None = None) -> float | None:
    """Seconds from this process's playback streams to the device. None when
    there is no such stream to read."""
    got, exact, *_ = _read(os.getpid() if pid is None else pid, "")

    return got if exact else None


def _read(pid: int, out: str) -> tuple[float | None, bool, float, float]:
    """(seconds to the device, whether a stream of ours said so, seconds of
    sound the graph takes at once, how many of those are in the first). Only streams
    that run and are linked: one just made says 0 until it is. The ones to the
    output `out` (its node name) first: a voice call's is not the song's. With
    none yet, the output's own word at the quantum the graph is set to."""
    text = _run("pw-dump")

    if not text:
        return None, False, 0.0, 1.0

    objs = _objects(text)
    meta: dict = {}

    for o in objs:
        if o.get("type", "").endswith("Metadata"):
            name = (o.get("props") or {}).get("metadata.name")
            meta[name] = {m.get("key"): m.get("value") for m in o.get("metadata") or []}

    settings = meta.get("settings") or {}
    nodes, links = {}, {}

    for o in objs:
        info = o.get("info") or {}

        if o.get("type", "").endswith("Node"):
            nodes[o.get("id")] = info
        elif o.get("type", "").endswith("Link"):
            links.setdefault(info.get("output-node-id"), set()).add(info.get("input-node-id"))

    def prop(i, key: str) -> str:
        return str(((nodes.get(i) or {}).get("props") or {}).get(key))

    mine = [i for i in nodes if prop(i, "media.class") == "Stream/Output/Audio"
            and prop(i, "application.process.id") == str(pid)
            and nodes[i].get("state") == "running" and links.get(i)]
    mine = [i for i in mine if any(prop(t, "node.name") == out for t in links[i])] or mine
    secs = [x for x in (_latency(nodes[i], settings, True) for i in mine) if x is not None]

    if secs:
        sec, block, blocks = max(secs)

        return sec, True, block, blocks

    if not out:
        said = (meta.get("default") or {}).get("default.audio.sink")
        out = str(said.get("name") or "") if isinstance(said, dict) else ""

    for i in nodes:
        if out and prop(i, "node.name") == out and prop(i, "media.class") == "Audio/Sink":
            sec, block, blocks = _latency(nodes[i], settings, False) or (None, 0.0, 1.0)

            return sec, False, block, blocks

    return None, False, 0.0, 1.0


def _latency(info: dict, settings: dict, live: bool) -> tuple[float, float, float] | None:
    """A node's downstream Latency param (quantum, samples, ns) and the quantum,
    in seconds, at the one its driver runs at now (`live`) or the one that is
    set; and how many quanta the first counts (a card 1, an effects chain more)."""
    lat = [x for x in (info.get("params") or {}).get("Latency") or [] if x.get("direction") == "Input"]

    if not lat:
        return None

    x = lat[0]
    now = _live_quantum(int((info.get("props") or {}).get("node.driver-id", -1))) if live else None
    q, rate = now or (int(settings.get("clock.force-quantum") or 0)
                      or int(settings.get("clock.quantum") or 1024),
                      int(settings.get("clock.rate") or 48000))
    blocks = (x.get("minQuantum", 0) + x.get("maxQuantum", 0)) / 2.0
    sec = (blocks * q
           + (x.get("minRate", 0) + x.get("maxRate", 0)) / 2.0) / rate \
        + (x.get("minNs", 0) + x.get("maxNs", 0)) / 2e9

    return (sec, q / rate, blocks) if 0.0 <= sec <= MOST else None


if __name__ == "__main__":
    args = sys.argv[1:]

    print(measure(int(args[0]) if args else None))
