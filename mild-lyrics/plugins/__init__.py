"""Plugins: small programs in the plugins folder, each run in its own sandboxed
process and spoken to in JSON lines. Guide: docs/plugins/README.md."""

from .hooks import _PLUGINS  # noqa: F401
from .manifest import (  # noqa: F401
    _read_manifest, API_VERSION, describe, ID_RE, permissions, VERSION_RE,
)
from .overlay_specs import overlays  # noqa: F401
from .now_playing import player_command, players, VIRTUAL  # noqa: F401
from .sound import effect_stats, effects  # noqa: F401
from .host import attach, load, plugins, renderers, scene, start_all, stop_all, tick  # noqa: F401
from .menu import change, menu_sections, note, owns, run, said, text_keys, value, verb  # noqa: F401
from .installing import _unpacked, confirm, install, pack, pack_files, peek, uninstall  # noqa: F401
