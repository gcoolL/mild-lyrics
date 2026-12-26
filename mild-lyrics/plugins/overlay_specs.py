"""What a plugin may put over the lyrics."""

from __future__ import annotations

import math
import os
import pathlib

from .hooks import _PLUGINS
from .manifest import CORNERS


# ---------------------------------------------------------------- overlays
def _num(d: dict, key: str, lo: float, hi: float, default):
    v = d.get(key, default)

    if v is None:
        return default

    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} is not a number") from None

    if not math.isfinite(v):
        raise ValueError(f"{key} is not a number")

    return min(hi, max(lo, v))


def overlay_spec(p: process.Plugin, data) -> dict | None:
    """api.overlay()'s picture and how to show it, checked: None hides it.
    The picture is a file in the plugin's own folder (a path relative to it)
    or in its data folder; nowhere else."""
    if data is None:
        return None

    if not isinstance(data, dict):
        raise ValueError("not an object")

    raw = str(data.get("image") or "")

    if not raw:
        raise ValueError("no image")

    # No filesystem operations here: this runs on the GUI thread. In
    # particular never resolve an untrusted UNC/device path on Windows.
    if len(raw) > 2048 or "\0" in raw:
        raise ValueError("invalid image path")

    if os.name == "nt":
        win = pathlib.PureWindowsPath(raw)

        if raw.startswith(("\\", "/")) or (win.drive and not win.is_absolute()):
            raise ValueError("network, device and drive-relative paths are refused")

        for part in win.parts[1:] if win.drive else win.parts:
            if ":" in part or part.endswith((" ", ".")) or pathlib.PureWindowsPath(part).is_reserved():
                raise ValueError("invalid Windows image path")

    path = pathlib.Path(raw)

    if ".." in path.parts:
        raise ValueError("image path cannot contain ..")

    if not path.is_absolute():
        path = p.dir / path

    homes = [pathlib.Path(os.path.abspath(x)) for x in (p.dir, p._file.parent)]
    home = next((h for h in homes if path.is_relative_to(h)), None)

    if home is None:
        raise ValueError(f"{raw} is outside the plugin's folders")

    corner = str(data.get("corner") or CORNERS[0])

    if corner not in CORNERS:
        raise ValueError(f"corner is one of {', '.join(CORNERS)}")

    motion = data.get("motion", "stationary")

    if motion not in ("stationary", "dvd"):
        raise ValueError("motion is stationary or dvd")

    frames = data.get("frames")

    if frames is not None:
        if (not isinstance(frames, list) or len(frames) > 4096
                or not all(isinstance(i, int) and 0 <= i < 4096 for i in frames)):
            raise ValueError("frames lists frame numbers")

    beats = _num(data, "beats", 0.0, 64.0, 0.0)

    return {"image": str(path), "root": str(home),
            "size": _num(data, "size", 8.0, 2048.0, 96.0),
            "margin": _num(data, "margin", 0.0, 1000.0, 16.0),
            "corner": corner, "frames": frames,
            "motion": motion, "speed": _num(data, "speed", 5.0, 600.0, 90.0),
            "beats": beats if beats >= 0.25 else None,
            "bpm": _num(data, "bpm", 30.0, 300.0, None),
            "fallback_bpm": _num(data, "fallback_bpm", 30.0, 300.0, None),
            "offset": _num(data, "offset", -64.0, 64.0, 0.0),
            "opacity": _num(data, "opacity", 0.0, 1.0, 1.0),
            "mirror": bool(data.get("mirror")),
            "pixelated": bool(data.get("pixelated"))}


def overlays() -> list[dict]:
    """What the running plugins show over the lyrics, in load order."""
    return [p.overlay for p in _PLUGINS.values() if p.running and p.overlay]


# Imported last: what is in there builds on this file.
from . import process  # noqa: E402
