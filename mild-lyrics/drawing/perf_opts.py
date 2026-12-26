"""Opt-in savings that change the look a little (2026-12-08). Every default keeps
today's look; the numbers behind each are in docs/notes/mild-lyrics/performance.md.

viz_fps   How often the visualiser is redrawn: 0 is every frame the window draws.
          The NCS sphere is drawn by its own process for every frame asked (about
          a core at the window's rate); the crisp modes (lines, halo, bars, prism)
          are drawn by the CPU at the window's full size. Below the window's rate
          the last picture is shown again in between.
gpu_msaa  The GPU canvas's multisampling. Only GPU memory changes with it on an
          iGPU (where that memory is RAM): 4x to 2x saves about 25 MB at
          1600x900, off about 45 MB. Off, the edges of shapes (rounded art, the
          progress bar, circles) are stair-stepped.
gpu_present  How the GPU canvas's frames reach the screen (direct_canvas.py): direct
          skips Qt's compose -- a flip-model DXGI swap chain on Windows, the canvas's
          own GL window on Linux -- and classic is the QOpenGLWidget as before. Auto
          picks direct where it has been checked (AUTO_DIRECT), classic elsewhere.
          MILD_PRESENT=classic|direct|dxgi|glwindow overrides it."""

from __future__ import annotations

import os
import sys

MSAA = ["4x", "2x", "off"]
VIZ_FPS_MAX = 120

PRESENT = ["auto", "direct", "classic"]
# Where auto means direct: Windows once checked on a real screen (2026-12-12); Linux
# on KDE Wayland / Iris Xe, used on 60 and 240 Hz screens (2026-12-12,
# docs/notes/mild-lyrics/drawing/direct_present_linux.md): little to gain there, but no harm, and a
# failure still falls back to classic.
AUTO_DIRECT = {"win32": True, "linux": True}

DEFAULTS = {"viz_fps": 0, "gpu_msaa": "4x", "gpu_present": "auto"}


def clean(disk: dict) -> dict:
    """The settings from gui.json, defaulted and in range."""
    out = dict(DEFAULTS)

    try:
        fps = int(round(float(disk.get("viz_fps", 0) or 0)))
    except (TypeError, ValueError):
        fps = 0

    out["viz_fps"] = max(0, min(VIZ_FPS_MAX, fps))

    if disk.get("gpu_msaa") in MSAA:
        out["gpu_msaa"] = disk["gpu_msaa"]

    if disk.get("gpu_present") in PRESENT:
        out["gpu_present"] = disk["gpu_present"]

    return out


def present_chain(setting: str, clear: bool, broken, here: list[str],
                  env: str | None = None, platform: str | None = None) -> list[str]:
    """The presenters to try, best first, always ending in "classic": `here` is what this
    platform can try (direct_canvas.kinds_here), `broken` the ones that failed this session.
    Clear (see-through) mode is classic: per-pixel alpha would need DirectComposition."""
    env = (os.environ.get("MILD_PRESENT", "") if env is None else env).strip().lower()
    plat = sys.platform if platform is None else platform

    if clear:
        return ["classic"]

    if env in ("classic", "dxgi", "glwindow"):
        chain = [env] if env == "classic" or env in here else []
    elif env == "direct" or setting == "direct":
        chain = list(here)
    elif setting == "classic":
        chain = []
    else:
        chain = list(here) if AUTO_DIRECT.get(plat, False) else []

    return [k for k in chain if k != "classic" and k not in broken] + ["classic"]


def samples(mode: str) -> int:
    """The canvas's sample count for a gpu_msaa value."""
    return {"4x": 4, "2x": 2, "off": 0}.get(mode, 4)


class Pace:
    """Due times at `fps` a second, kept on their own grid so the rate averages
    out right whatever the window's own rate is; fps 0 is always due."""

    def __init__(self) -> None:
        self.due = 0.0

    def ready(self, now: float, fps: float) -> bool:
        if fps <= 0:
            return True

        if now < self.due:
            return False

        gap = 1.0 / fps
        # On the grid while keeping up; from now after a stall or a long gap.
        self.due = self.due + gap if now - self.due < gap else now + gap

        return True
