"""Loading, starting and stopping them all, and what the window's tick asks of them."""

from __future__ import annotations

import pathlib
import sys

from . import hooks
from .hooks import _PLUGINS
from .manifest import _log, _read_manifest, folder
from .overlay_specs import overlays
from .process import Plugin


# --------------------------------------------------------------- discovery
def load(root: pathlib.Path, state=None, toast=None) -> None:
    """Find the installed plugins. Nothing runs here: that waits for
    start_all(), and for a switched-off plugin, for its switch."""
    hooks._ROOT, hooks._state, hooks._toast = pathlib.Path(root), state, toast

    _PLUGINS.clear()
    try:
        dirs = sorted(p for p in folder().iterdir() if p.is_dir())
    except OSError:
        return

    for d in dirs:
        if d.name.startswith((".", "_")):
            continue

        try:
            m = _read_manifest(d)
        except ValueError as e:
            _log(f"skipped {d.name}: {e}")
            continue

        if m["id"] in _PLUGINS:
            _log(f"skipped {d.name}: id {m['id']} is already {_PLUGINS[m['id']].dir.name}")
            continue

        _PLUGINS[m["id"]] = Plugin(d, m)


def attach(state, toast, control=None, spotify=None, lyrics=None) -> None:
    """The window's playback reader, toaster, player controls, Spotify page
    and lyrics, once it has them."""
    hooks._state, hooks._toast, hooks._control, hooks._spotify, hooks._lyrics = (state, toast, control,
                                                   spotify, lyrics)


def plugins() -> list[Plugin]:
    return list(_PLUGINS.values())


def renderers() -> list[str]:
    """Every installed plugin's renderer names, on or off, in load order."""
    return [n for p in _PLUGINS.values() for n in p.renderers]


def scene(name: str) -> dict | None:
    """The scene a running plugin last handed renderer `name`, or None."""
    for p in _PLUGINS.values():
        if p.running and name in p.renderers:
            return p.scenes.get(name)

    return None


def start_all() -> None:
    for p in _PLUGINS.values():
        if p.values["on"]:
            p.start()


def stop_all() -> None:
    for p in _PLUGINS.values():
        p.stop()


def tick() -> None:
    cache: list = []

    def playback():
        if not cache:
            try:
                cache.append(hooks._state() if hooks._state else {})
            except Exception as e:                       # noqa: BLE001
                _log("reading playback raised:", e)
                cache.append({})

        return cache[0]

    for p in _PLUGINS.values():
        if p.running:
            p.tick(playback)

    # Also prune resources when the lyrics view is hidden or not painting.
    overlay = sys.modules.get("plugins.plugin_overlay")

    if overlay is not None:
        overlay.sync(overlays())
