"""What the sound is coming out of now: headphones, speakers or a display, and its name. The
Stereo Enhancer's "Speakers" (crosstalk cancelled) is for speakers only, so it holds off on
headphones by itself and the Sound page says where the sound is going.

Mild Lyrics' own player follows the system's default output (local_player._outputs_changed), so
that is the one asked about. Linux: PipeWire's default sink and its device (wpctl): the
form-factor, the profile, the icon. Elsewhere, or when that fails: the device's name as Qt
gives it ("Headphones (Realtek…)", "Speakers…", HDMI). Notes: docs/notes/mild-lyrics/sound/enhancer.md."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys

HEADPHONES, SPEAKERS, DISPLAY = "headphones", "speakers", "display"

_HP_FORMS = {"headset", "headphone", "hands-free", "handset", "earbuds"}
_SPK_FORMS = {"internal", "speaker", "computer", "hifi", "portable", "car"}


def _props(text: str) -> dict:
    return {m[1]: m[2] for m in re.finditer(r'^\s*\*?\s*([\w.\-]+) = "(.*)"\s*$', text, re.M)}


def classify(desc: str, props: dict | None = None) -> str:
    """HEADPHONES, SPEAKERS, DISPLAY or "" (not known) from a device's name and, where there are
    some, its PipeWire properties (the sink's and its device's together)."""
    p = {k: str(v).lower() for k, v in (props or {}).items()}
    form = p.get("device.form-factor", "")

    if form in _HP_FORMS:
        return HEADPHONES

    icons = " ".join(p.get(k, "") for k in ("device.icon-name", "device.icon_name"))
    profile = " ".join(p.get(k, "") for k in ("device.profile.name", "device.profile.description",
                                              "node.name", "api.alsa.pcm.name"))

    if "headset" in icons or "headphone" in icons or "headphone" in profile or "headset" in profile:
        return HEADPHONES

    if "video-display" in icons or "hdmi" in profile or "displayport" in profile or form in ("tv", "monitor"):
        return DISPLAY

    if form in _SPK_FORMS or "audio-speakers" in icons or "speaker" in profile:
        return SPEAKERS

    d = desc.lower()

    if any(w in d for w in ("headphone", "headset", "earphone", "earbud", "airpods", "buds")):
        return HEADPHONES

    if any(w in d for w in ("hdmi", "displayport", "display audio", "monitor", " tv")):
        return DISPLAY

    if "speaker" in d:
        return SPEAKERS

    return ""


def nice_name(kind: str, desc: str, props: dict | None = None) -> str:
    """A short name for the page: the headset's own, "laptop speakers", the monitor's."""
    p = props or {}

    if kind == DISPLAY:
        m = re.search(r"\[([^\]]+)\]", p.get("node.description", "") or desc)

        return m[1] if m else "the display"

    if kind == SPEAKERS and (p.get("device.form-factor") == "internal" or "Speaker" in p.get("device.profile.name", "")
                             or "audio-speakers" in p.get("device.icon_name", "")) and p.get("device.bus") == "pci":
        return "the laptop speakers"

    name = p.get("device.description") or desc
    name = re.sub(r"\s+(Analog|Analoog|Digital)\s+Stereo$", "", name, flags=re.I)

    return name.strip() or "this output"


def _run(args: list) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _behind(out_name: str) -> int | None:
    """The node the stream called `out_name` plays into (pw-dump's links)."""
    try:
        objs = json.loads(_run(["pw-dump"]) or "[]")
    except ValueError:
        return None

    names = {o["id"]: ((o.get("info") or {}).get("props") or {}).get("node.name", "")
             for o in objs if o.get("type") == "PipeWire:Interface:Node"}
    src = next((i for i, n in names.items() if n == out_name), None)

    if src is None:
        return None

    for o in objs:
        info = o.get("info") or {}

        if o.get("type") == "PipeWire:Interface:Link" and info.get("output-node-id") == src:
            return info.get("input-node-id")

    return None


def _pipewire() -> dict | None:
    if not sys.platform.startswith("linux") or not shutil.which("wpctl"):
        return None

    sink = _props(_run(["wpctl", "inspect", "@DEFAULT_AUDIO_SINK@"]))

    if not sink.get("node.name"):
        return None

    if sink["node.name"].startswith("mild_lyrics_enhancer"):     # system-wide: the device it sends to
        nid = _behind(sink["node.name"] + "_out")
        sink = _props(_run(["wpctl", "inspect", str(nid)])) if nid is not None else {}

        if not sink.get("node.name"):
            return None

    dev = _props(_run(["wpctl", "inspect", sink["device.id"]])) if sink.get("device.id", "").isdigit() else {}

    return {**dev, **{k: v for k, v in sink.items() if k not in dev or k.startswith(("node.", "device.profile"))}}


def current(qt_desc: str = "") -> dict:
    """{"kind": HEADPHONES | SPEAKERS | DISPLAY | "", "name": str} of the default output. Runs
    wpctl on Linux (about 40 ms): call it off the window's thread."""
    props = _pipewire()
    desc = (props or {}).get("node.description", "") or qt_desc
    kind = classify(desc, props)

    return {"kind": kind, "name": nice_name(kind, desc, props) if (desc or props) else ""}
