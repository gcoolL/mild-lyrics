"""Whether the desktop asks for less motion, each platform's own setting; read at most every TTL
seconds. Notes: docs/notes/mild-lyrics/drawing/reduce_motion.md."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import threading
import time

MODES = ["auto", "on", "off"]
TTL = 15.0
# What is still while motion is reduced, whatever its own row says (that row is kept as it was).
STILL = frozenset(("pop", "rise", "line_drop", "beat_scale"))

_seen: tuple[float, bool] | None = None


def _run(*cmd) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _kde(home: pathlib.Path) -> bool:
    """Plasma's Animation speed at Instant."""
    try:
        text = (home / "kdeglobals").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False

    part = ""

    for line in text.splitlines():
        if line.startswith("["):
            part = line.strip()
        elif part == "[KDE]" and line.startswith("AnimationDurationFactor="):
            try:
                return float(line.partition("=")[2]) == 0.0
            except ValueError:
                return False

    return False


def _ask() -> bool:
    if os.name == "nt":
        import ctypes

        on = ctypes.c_int(1)            # SPI_GETCLIENTAREAANIMATION: Animation effects, in Accessibility
        ok = ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(on), 0)

        return bool(ok) and not on.value

    if sys.platform == "darwin":
        return _run("defaults", "read", "com.apple.universalaccess", "reduceMotion") == "1"

    if "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper():
        return _kde(pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config"))

    return _run("gsettings", "get", "org.gnome.desktop.interface", "enable-animations") == "false"


def asked(now: float | None = None) -> bool:
    """Whether the system asks for less motion. Read here the first time, then on a thread: an
    answer over TTL old is given while the next is on its way."""
    global _seen

    now = time.monotonic() if now is None else now

    if _seen is None:
        _look(now)
    elif now - _seen[0] > TTL:
        _seen = (now, _seen[1])

        threading.Thread(target=_look, args=(now,), daemon=True, name="reduce-motion").start()

    return _seen[1]


def _look(now: float) -> None:
    global _seen
    try:
        _seen = (now, _ask())
    except Exception:                                   # noqa: BLE001
        _seen = (now, False)


def value(v, name: str, default: float = 0.0) -> float:
    """The window's number `name`, or 0 while motion is reduced."""
    return 0.0 if getattr(v, "calm", False) and name in STILL else getattr(v, name, default)
