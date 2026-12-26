"""The Stereo Enhancer for every app, on Linux: a PipeWire filter-chain sink of its own,
run as a child `pipewire -c <conf>` (the person's own config is never touched), made the
default output while it is on and the old default put back after. Spotify and browsers
play through it; Mild Lyrics' own player skips its in-app chain meanwhile (fx_control).

What PipeWire's builtin nodes can do is kept: the equaliser, bass and clarity shelves,
the preamp, stereo width by frequency with mono bass and the centre (mid/side by mixers, split
by Linkwitz-Riley crossovers of biquads), the room (a convolver a side), balance / mono / swap
(a last mixer a side) and a hard ceiling (clamp). The compressor, harmonics, exciter, fake stereo (it listens to the song) and
laptop speaker widening (a feedback a graph cannot have) are left out. Knobs are changed live
(pw-cli set-param); a change of band count or room restarts the child, a moment of quiet.
Notes: docs/notes/mild-lyrics/sound/enhancer.md (2026-12-13)."""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

from sound import enhancer as E

NODE = "mild_lyrics_enhancer"           # the sink's node.name; its output's is NODE + "_out"
DESC = "Mild Lyrics Stereo Enhancer"
CEIL = 0.98


_FOUND: list = []                       # [""] once all of it was found: asked at every slider move


def available() -> str:
    """"" when the system-wide mode can run here, else why not."""
    if _FOUND:
        return ""

    if not sys.platform.startswith("linux"):
        return "system-wide needs Linux with PipeWire"

    for exe in ("pipewire", "pw-cli", "pw-dump", "wpctl"):
        if not shutil.which(exe):
            return f"system-wide needs PipeWire's {exe}"

    if not any(os.path.exists(os.path.join(d, "libpipewire-module-filter-chain.so"))
               for d in ("/usr/lib/pipewire-0.3", "/usr/lib64/pipewire-0.3",
                         "/usr/lib/x86_64-linux-gnu/pipewire-0.3", "/usr/lib/aarch64-linux-gnu/pipewire-0.3")):
        return "system-wide needs PipeWire's filter-chain module"

    _FOUND.append("")

    return ""


def _own_dir() -> str:
    """A folder no other user can write in: the child runs what the config in it says, and a name
    known beforehand in the shared temp folder could be made there first by someone else."""
    run = os.environ.get("XDG_RUNTIME_DIR") or ""

    try:
        if os.path.isdir(run) and os.stat(run).st_uid == os.getuid():
            path = os.path.join(run, "mild-lyrics-pw")

            os.makedirs(path, mode=0o700, exist_ok=True)

            return path
    except OSError:
        pass

    return tempfile.mkdtemp(prefix="mild-lyrics-pw-")


# ------------------------------------------------------------------ the graph
def _q(x: float) -> str:
    return f"{x:.6g}"


def controls(s: E.State) -> dict:
    """Every live control of the graph, "node:Control" -> value, for the state `s`."""
    q = E.Q_15 if len(s.bands) == 15 else E.Q_10
    pre = 10 ** (s.preamp / 20)
    c, w, wl, wt = E.ms_gains(s)
    m = E.out_matrix(s)
    room = s.room != "off" and s.room_mix > 0
    out = {}

    for side in "LR":
        out[f"pre{side}:Mult"] = pre

        for i, (f, g) in enumerate(zip(s.freqs(), s.bands)):
            out[f"eq{side}{i}:Freq"] = float(f)
            out[f"eq{side}{i}:Q"] = q
            out[f"eq{side}{i}:Gain"] = float(g)

        out[f"bass{side}:Gain"] = float(s.bass)
        out[f"treb{side}:Gain"] = float(s.clarity)
        sign = 1.0 if side == "L" else -1.0              # L = mid + side, R = mid - side
        out[f"wid{side}:Gain 1"] = 1.0                   # mid, low
        out[f"wid{side}:Gain 2"] = c                     # mid, middle: the centre
        out[f"wid{side}:Gain 3"] = c                     # mid, top
        out[f"wid{side}:Gain 4"] = sign * wl             # side, low: mono bass
        out[f"wid{side}:Gain 5"] = sign * w              # side, middle: the width
        out[f"wid{side}:Gain 6"] = sign * wt             # side, top: the highs' width
        out[f"mix{side}:Gain 1"] = (1 - s.room_mix * 0.5) if room else 1.0
        out[f"mix{side}:Gain 2"] = s.room_mix if room else 0.0
        a, b = (m[0], m[1]) if side == "L" else (m[2], m[3])
        out[f"out{side}:Gain 1"] = a                     # from the left
        out[f"out{side}:Gain 2"] = b                     # from the right

    out["mid:Gain 1"] = out["mid:Gain 2"] = 0.5
    out["side:Gain 1"], out["side:Gain 2"] = 0.5, -0.5

    return out


def conf(s: E.State, ir_path: str | None, target: str = "") -> str:
    """The child's whole config: the modules it needs and one filter-chain sink running `s`;
    its output goes to `target` (a node.name), the old default sink."""
    nodes, links = [], []
    c = controls(s)
    room = bool(ir_path) and s.room != "off"

    def node(label: str, name: str, extra: str = "") -> None:
        ctl = " ".join(f'"{k.split(":", 1)[1]}" = {_q(v)}' for k, v in c.items() if k.split(":")[0] == name)

        nodes.append(f'{{ type = builtin name = {name} label = {label}'
                     + (f" control = {{ {ctl} }}" if ctl else "") + (f" {extra}" if extra else "") + " }")

    def chain(side: str) -> str:
        """This side's mono nodes in order, linked; its last node's name."""
        names = [f"pre{side}"]

        node("linear", f"pre{side}")
        for i in range(len(s.bands)):
            node("bq_peaking", f"eq{side}{i}")
            names.append(f"eq{side}{i}")

        nodes.append(f'{{ type = builtin name = bass{side} label = bq_lowshelf control = '
                     f'{{ "Freq" = {_q(E.BASS_F)} "Q" = 0.7071 "Gain" = {_q(s.bass)} }} }}')
        nodes.append(f'{{ type = builtin name = treb{side} label = bq_highshelf control = '
                     f'{{ "Freq" = {_q(E.CLARITY_F)} "Q" = 0.7071 "Gain" = {_q(s.clarity)} }} }}')
        names += [f"bass{side}", f"treb{side}"]
        for a, b in zip(names, names[1:]):
            links.append(f'{{ output = "{a}:Out" input = "{b}:In" }}')

        return names[-1]

    ends = {side: chain(side) for side in "LR"}

    for ms in ("mid", "side"):                           # mid and side, each split in two
        node("mixer", ms)
        links.append(f'{{ output = "{ends["L"]}:Out" input = "{ms}:In 1" }}')
        links.append(f'{{ output = "{ends["R"]}:Out" input = "{ms}:In 2" }}')
        for band, label, freq, src in (("lo", "bq_lowpass", E.SPLIT_F, ms), ("hi", "bq_highpass", E.SPLIT_F, ms),
                                       ("mh", "bq_lowpass", E.TOP_F, f"{ms}hi2"),
                                       ("th", "bq_highpass", E.TOP_F, f"{ms}hi2")):
            prev = f"{src}:Out"

            for k in (1, 2):                             # twice: Linkwitz-Riley 4
                nodes.append(f'{{ type = builtin name = {ms}{band}{k} label = {label} control = '
                             f'{{ "Freq" = {_q(freq)} "Q" = 0.7071 }} }}')
                links.append(f'{{ output = "{prev}" input = "{ms}{band}{k}:In" }}')

                prev = f"{ms}{band}{k}:Out"

    for side in "LR":                                    # width by frequency, mono bass, centre
        node("mixer", f"wid{side}")
        for n, src in enumerate(("midlo2", "midmh2", "midth2", "sidelo2", "sidemh2", "sideth2"), 1):
            links.append(f'{{ output = "{src}:Out" input = "wid{side}:In {n}" }}')

    for i, side in enumerate("LR"):
        node("mixer", f"mix{side}")
        links.append(f'{{ output = "wid{side}:Out" input = "mix{side}:In 1" }}')
        if room:
            nodes.append(f'{{ type = builtin name = room{side} label = convolver config = '
                         f'{{ filename = "{ir_path}" channel = {i} gain = 1.0 }} }}')
            links.append(f'{{ output = "wid{side}:Out" input = "room{side}:In" }}')
            links.append(f'{{ output = "room{side}:Out" input = "mix{side}:In 2" }}')

    for side in "LR":                                    # balance, mono, swap
        node("mixer", f"out{side}")
        links.append(f'{{ output = "mixL:Out" input = "out{side}:In 1" }}')
        links.append(f'{{ output = "mixR:Out" input = "out{side}:In 2" }}')
        nodes.append(f'{{ type = builtin name = lim{side} label = clamp control = '
                     f'{{ "Min" = {-CEIL} "Max" = {CEIL} }} }}')
        links.append(f'{{ output = "out{side}:Out" input = "lim{side}:In" }}')

    target_line = f'target.object = "{target}"' if target else ""

    return f"""# Mild Lyrics' Stereo Enhancer, system-wide (made by enhancer_pw.py; not the person's own)
context.properties = {{ log.level = 1 }}
context.spa-libs = {{
    audio.convert.* = audioconvert/libspa-audioconvert
    support.* = support/libspa-support
}}
context.modules = [
    {{ name = libpipewire-module-rt args = {{ }} flags = [ ifexists nofail ] }}
    {{ name = libpipewire-module-protocol-native }}
    {{ name = libpipewire-module-client-node }}
    {{ name = libpipewire-module-adapter }}
    {{ name = libpipewire-module-filter-chain
        args = {{
            node.description = "{DESC}"
            media.name = "{DESC}"
            filter.graph = {{
                nodes = [
                    {chr(10).join("                    " + n for n in nodes).lstrip()}
                ]
                links = [
                    {chr(10).join("                    " + ln for ln in links).lstrip()}
                ]
                inputs = [ "preL:In" "preR:In" ]
                outputs = [ "limL:Out" "limR:Out" ]
            }}
            audio.channels = 2
            audio.position = [ FL FR ]
            capture.props = {{
                node.name = "{NODE}"
                media.class = Audio/Sink
            }}
            playback.props = {{
                node.name = "{NODE}_out"
                node.passive = true
                node.dont-reconnect = true
                {target_line}
            }}
        }}
    }}
]
"""


def shape(s: E.State) -> tuple:
    """What a live change cannot alter: the band count and the room (its level can go to 0 live,
    so the enhancer switched off keeps the same graph)."""
    return len(s.bands), s.room


# ------------------------------------------------------------------ PipeWire, asked
def _run(args: list, timeout: float = 5.0) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def node_id(name: str) -> int | None:
    """The id of the node called `name` now, or None."""
    try:
        objs = json.loads(_run(["pw-dump"], 8.0) or "[]")
    except ValueError:
        return None

    for o in objs:
        if o.get("type") == "PipeWire:Interface:Node":
            props = ((o.get("info") or {}).get("props") or {})

            if props.get("node.name") == name:
                return int(o["id"])

    return None


def default_sink() -> str:
    """node.name of the default output now ("" when none)."""
    return _name_of("@DEFAULT_AUDIO_SINK@")


def _name_of(what: str) -> str:
    m = re.search(r'node\.name = "([^"]+)"', _run(["wpctl", "inspect", what]))

    return m[1] if m else ""


def best_sink() -> str:
    """node.name of the output PipeWire would pick itself, ours left out (highest priority)."""
    try:
        objs = json.loads(_run(["pw-dump"], 8.0) or "[]")
    except ValueError:
        return ""

    best, most = "", -1

    for o in objs:
        props = ((o.get("info") or {}).get("props") or {})
        name = props.get("node.name", "")

        if o.get("type") == "PipeWire:Interface:Node" and props.get("media.class") == "Audio/Sink" \
                and not name.startswith(NODE):
            pri = int(props.get("priority.session", 0) or 0)

            if pri > most:
                best, most = name, pri

    return best


def set_default(name: str) -> bool:
    nid = node_id(name)

    if nid is None:
        return False

    try:                                # a limit: it is asked at quit too
        return subprocess.run(["wpctl", "set-default", str(nid)], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def set_controls(nid: int, values: dict) -> bool:
    body = " ".join(f'"{k}" {_q(v)}' for k, v in values.items())

    return subprocess.run(["pw-cli", "set-param", str(nid), "Props", f"{{ params = [ {body} ] }}"],
                          capture_output=True, timeout=5).returncode == 0


def _die_with_us():
    """What the child runs before exec, so it is killed when Mild Lyrics goes, however it goes; or
    None. Looked up here: between fork and exec a lock another thread held is never let go."""
    try:
        import ctypes

        prctl = ctypes.CDLL("libc.so.6", use_errno=True).prctl
    except Exception:                                       # noqa: BLE001
        return None

    return lambda: prctl(1, int(signal.SIGTERM))            # PR_SET_PDEATHSIG


# ------------------------------------------------------------------ the mode
class SystemWide:
    """The child sink, its default-output swap, and live changes; every call off the GUI
    thread (a worker of its own), the last state asked for winning."""

    def __init__(self, workdir: str | None = None, make_default: bool = True) -> None:
        self.dir = workdir or _own_dir()

        os.makedirs(self.dir, exist_ok=True)

        self.make_default = make_default
        self.proc: subprocess.Popen | None = None
        self.nid: int | None = None
        self.was = ""                   # the default sink before ours
        self.shape = None
        self.sent: dict = {}
        self.why = ""                   # why it is not running, when it is not
        self._want = None               # (state or None,) waiting for the worker
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._hands = threading.Lock()  # held while the child is started, changed or stopped
        self._over = False              # stop_now was asked: nothing is started
        self._was_at = ("", None)       # `was` and its node's id
        self.state: E.State | None = None   # what runs now

        threading.Thread(target=self._work, name="enhancer-pw", daemon=True).start()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self.nid is not None

    def want(self, state: E.State | None) -> None:
        """Run `state` system-wide, or stop (None)."""
        with self._lock:
            self._want = (E.State.from_dict(state.to_dict()) if state is not None and state.on else None,)
            self._over = False

        self._wake.set()

    def stop_now(self) -> None:
        """At quit: stopped and the old default back, before returning."""
        with self._lock:
            self._want, self._over = None, True

        # The worker first ends what it is at: a sink started after this put itself back as the
        # default, and the person's own choice of output was gone with it.
        held = self._hands.acquire(timeout=8.0)

        try:
            self._stop()
        finally:
            if held:
                self._hands.release()

    FOLLOW_S = 2.0                      # how often the default output is looked at, while running

    def _work(self) -> None:
        while True:
            woke = self._wake.wait(self.FOLLOW_S if self.running() and self.make_default else None)

            self._wake.clear()

            with self._hands:
                self._work_once(woke)

    def _work_once(self, woke: bool) -> None:
        if not woke:
            try:
                if not self._over:
                    self._follow()
            except Exception:                               # noqa: BLE001
                pass

            return

        with self._lock:
            want, self._want = self._want, None

        if want is None:
            return

        try:
            self._apply(want[0])
        except Exception as e:                              # noqa: BLE001
            self.why = f"system-wide failed: {e}"

            self._stop()

    def _still_there(self) -> bool:
        """The output ours sends to is still there, asked by its id: a small answer every FOLLOW_S,
        where pw-dump's is the whole graph, half a megabyte or more."""
        if self._was_at[0] != self.was:
            self._was_at = (self.was, node_id(self.was) if self.was else None)

        nid = self._was_at[1]

        if nid is not None and _name_of(str(nid)) == self.was:
            return True

        self._was_at = ("", None)

        return False

    def _follow(self) -> None:
        """The person picked another output (the desktop's sound menu, a headset turned on):
        ours sends to that one now, and is the default again, so every app stays enhanced."""
        if not self.running() or self.state is None:
            return

        now = default_sink()

        if now == NODE:
            if self._still_there():
                return

            from sound import output_kind as OK

            if OK._behind(NODE + "_out") is None:   # what it sent to is gone (a headset off)
                best = best_sink()

                if best and best != self.was:
                    self.was = best

                    self._start(self.state)

            return

        if not now or now == NODE + "_out":
            return

        if now != self.was:
            self.was = now

            self._start(self.state)     # its output to the new one (a moment of quiet)
        else:
            set_default(NODE)           # the same device chosen again: just ours back on top

    def _apply(self, s: E.State | None) -> None:
        if s is None:
            self._stop()
            return

        self.state = s

        if self.running() and shape(s) == self.shape:
            vals = controls(s)
            diff = {k: v for k, v in vals.items() if self.sent.get(k) != v}

            if diff and set_controls(self.nid, diff):
                self.sent.update(diff)

            return

        self._start(s)

    def _start(self, s: E.State) -> None:
        live = self.running()
        target = self.was if live else default_sink()

        if target == NODE or not target:
            target = self.was or ""

        self._stop(restore=False)

        ir_path = None

        if s.room != "off":
            ir = E.room_ir(s.room, 48000)

            if ir is not None:
                from scipy.io import wavfile

                ir_path = os.path.join(self.dir, f"room-{s.room}.wav")

                wavfile.write(ir_path, 48000, ir.astype("float32"))

        path = os.path.join(self.dir, "enhancer.conf")

        with open(path, "w", encoding="utf-8") as f:
            f.write(conf(s, ir_path, target))

        said = os.path.join(self.dir, "enhancer.log")

        with open(said, "wb") as err:       # a file: a pipe nobody reads fills up, and the sound stops with it
            self.proc = subprocess.Popen(["pipewire", "-c", path], stdout=subprocess.DEVNULL,
                                         stderr=err, preexec_fn=_die_with_us())

        until = time.monotonic() + 5.0

        while time.monotonic() < until and self.proc.poll() is None and not self._over:
            self.nid = node_id(NODE)

            if self.nid is not None:
                break

            time.sleep(0.15)

        if self.nid is None:
            err = b""

            if self.proc.poll() is not None:
                with open(said, "rb") as f:
                    err = f.read()[-300:]

            self._stop()

            self.why = "the enhancer's sink did not start" + (f": {err.decode('utf-8', 'replace')}" if err else "")

            return

        self.why, self.shape, self.sent = "", shape(s), controls(s)
        self.was = target

        if self.make_default:
            set_default(NODE)

    def _stop(self, restore: bool = True) -> None:
        proc, self.proc, self.nid = self.proc, None, None

        if proc is not None:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(3.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()

        if restore and self.make_default and self.was:
            set_default(self.was)

        if restore:
            self.shape, self.sent = None, {}
