"""What the window hands the plugins, and the plugins that are loaded. Read as hooks.NAME:
attach() and load() set these."""

from __future__ import annotations

import concurrent.futures
import itertools
import pathlib

_ROOT: pathlib.Path | None = None
_PLUGINS: dict = {}       # id -> process.Plugin
_state = None              # () -> the playback dict, given by the window
_toast = None              # (text) -> None, given by the window
_control = None            # (name, value) -> None, given by the window
_spotify = None            # (expression) -> value, given by the window
_lyrics = None             # () -> the playing song's lyrics, given by the window
_notes: dict = {}          # drawer section name -> its plugin's "note"
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2,
                                              thread_name_prefix="plugin-spotify")

_serials = itertools.count(1)       # Plugin objects, for overlay cache keys

PLAYER_ART: pathlib.Path | None = None     # players' cover files, kept by content (the window sets it)
_kept_art: dict = {}

_STAGES: dict = {}        # plugin id -> sound._Stage
