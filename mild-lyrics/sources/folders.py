"""Where things are kept on disk, and for how long. The cache and settings folders per
platform. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import os
import pathlib
import sys
import threading


def cache_root() -> pathlib.Path:
    """The cache directory, per platform: Local on Windows, ~/Library/Caches on a
    Mac, XDG_CACHE_HOME elsewhere. Both programs ask here (lyrics_gui.app_dir);
    why each: docs/notes/mild-lyrics/lyric_sources.md, 2026-10-24."""
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or (
            pathlib.Path.home() / "AppData" / "Local")

        return _migrated(pathlib.Path(root))

    root = os.environ.get("XDG_CACHE_HOME")

    if not root and sys.platform == "darwin":
        return _mac_root(".cache", "Caches")

    return _migrated(pathlib.Path(root or (pathlib.Path.home() / ".cache")))


def config_root() -> pathlib.Path:
    """The settings directory, the same way: Roaming on Windows, ~/Library/
    Application Support on a Mac, XDG_CONFIG_HOME elsewhere."""
    if os.name == "nt":
        root = os.environ.get("APPDATA") or (
            pathlib.Path.home() / "AppData" / "Roaming")

        return _migrated(pathlib.Path(root))

    root = os.environ.get("XDG_CONFIG_HOME")

    if not root and sys.platform == "darwin":
        return _mac_root(".config", "Application Support")

    return _migrated(pathlib.Path(root or (pathlib.Path.home() / ".config")))


def _mac_root(legacy: str, library: str) -> pathlib.Path:
    """A Mac's own directory, unless an older copy is already in the XDG one."""
    here = pathlib.Path.home() / legacy

    for slug in ("mild-lyrics", "spicy-lyrics"):
        if (here / slug).is_dir():
            return _migrated(here)

    return _migrated(pathlib.Path.home() / "Library" / library)


def _migrated(root: pathlib.Path) -> pathlib.Path:
    """<root>/mild-lyrics, carrying over the old name's contents once."""
    new, old = root / "mild-lyrics", root / "spicy-lyrics"

    try:
        if old.is_dir() and not new.exists():
            old.rename(new)

    except Exception:
        pass

    return new


_cache_root = cache_root


CACHE_DIR = _cache_root() / "sources"
COMMUNITY_TTL = 3 * 86400.0
MISS_TTL = 6 * 3600
HIT_TTL = 30 * 86400
SPICY_MAX_AGE = 28 * 86400.0   # Spicy's terms: refetch or discard within 30 days of fetching
SWEEP_EVERY = 86400


def _unlink(path: pathlib.Path) -> None:
    """Delete one cache file. Never raises."""
    try:
        path.unlink()
    except OSError:
        pass


def _put(path: pathlib.Path, text: str | bytes, mode: int = 0o644) -> bool:
    """Write a file beside `path`, then put it in its place: a stop midway leaves the old one whole,
    and two threads never share a half. `mode` holds from the first byte. Whether it went down."""
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)

        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "wb") as f:
            f.write(text.encode("utf-8") if isinstance(text, str) else text)

        os.replace(tmp, path)

        return True
    except (OSError, UnicodeEncodeError):
        _unlink(tmp)

        return False


def _dict_in(path: pathlib.Path) -> dict:
    """The JSON object a file holds; {} where it holds none."""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}

    return got if isinstance(got, dict) else {}


def _touch(path: pathlib.Path) -> None:
    """Mark a cache entry as used just now. Never raises."""
    try:
        os.utime(path, None)
    except OSError:
        pass
