"""The renderers by name, as the menu lists them, and plugins' added to them."""

from __future__ import annotations

import re

from .braccato import Braccato
from .amll import Amll
from .flow import Flow, Snap
from .pinned import Cards, Karaoke, Spotlight, Word
from .plugin_scene import PluginScene
from .spicy import Spicy

RENDERERS = {r.name: r for r in (Flow, Snap, Amll, Spotlight, Karaoke, Word,
                                 Cards, Spicy, Braccato)}
RENDER_MODES = list(RENDERERS)


def add_plugin_renderers(names, fetch) -> list[str]:
    """Plugins' renderers into RENDERERS and RENDER_MODES (in place, so the
    menu's lists see them), each drawing what `fetch(name)` hands it; a
    name a built-in already has is left out. Returns the names added."""
    PluginScene.fetch = staticmethod(fetch)
    added = []

    for n in names:
        if n in RENDERERS:
            continue

        RENDERERS[n] = type("PluginScene_" + re.sub(r"\W", "_", n),
                            (PluginScene,), {"name": n})

        RENDER_MODES.append(n)
        added.append(n)

    return added
