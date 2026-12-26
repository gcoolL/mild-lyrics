"""Plugins that are players: what they play, and commands to them."""

from __future__ import annotations

import hashlib
import pathlib
import re
import time

from .hooks import _kept_art, _PLUGINS
from .overlay_specs import _num

PLAYER_STALE = 5.0          # seconds without a word before a plugin's player is gone
PLAYER_TEXT = ("title", "artist", "album", "album_artist")
PLAYER_QUEUE = 100          # songs after the playing one a reading may carry


def _uri(raw, look: bool = True) -> str:
    """An http(s) or file address, or a local file's path as one; else ''.
    `look=False` skips checking the file is there (a queue's many rows)."""
    raw = str(raw or "").strip()[:2000]

    if re.match(r"(https?|file)://", raw, re.I):
        return raw

    try:
        path = pathlib.Path(raw)

        return path.as_uri() if raw and path.is_absolute() and (not look or path.is_file()) else ""
    except (OSError, ValueError):
        return ""


def _keep_art(uri: str) -> str:
    """A player's local cover file, copied under its content's hash. MusicBee hands over a temp
    file it rewrites for each song: one address for many covers, so caches keyed by it showed
    the first picture, and the play log's rows pointed at the newest (2026-12-02)."""
    if hooks.PLAYER_ART is None or not uri.startswith("file:"):
        return uri

    try:
        import urllib.parse, urllib.request

        path = pathlib.Path(urllib.request.url2pathname(urllib.parse.urlparse(uri).path))
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)

        if key in _kept_art:
            return _kept_art[key]

        if not 0 < st.st_size <= 32 << 20:
            return uri

        raw = path.read_bytes()
        out = hooks.PLAYER_ART / (hashlib.sha1(raw).hexdigest() + (path.suffix.lower() or ".jpg"))

        if not out.exists():
            hooks.PLAYER_ART.mkdir(parents=True, exist_ok=True)

            part = out.with_name(out.name + ".part")

            part.write_bytes(raw)
            part.replace(out)
    except (OSError, ValueError):
        return uri

    if len(_kept_art) > 256:
        _kept_art.clear()

    _kept_art[key] = out.as_uri()

    return _kept_art[key]


def player_spec(p: process.Plugin, data, at) -> dict | None:
    """api.player()'s reading, checked; None takes the player away (API 6)."""
    if data is None:
        return None

    if not isinstance(data, dict):
        raise ValueError("a player reading is an object")

    out = {k: str(data.get(k) or "")[:500] for k in PLAYER_TEXT}

    if not out["title"]:
        return None

    out["app"] = str(data.get("app") or p.name)[:40]
    out["length"] = _num(data, "length", 0.0, 86400.0, 0.0)
    out["pos"] = _num(data, "pos", 0.0, 86400.0, 0.0)
    out["playing"] = bool(data.get("playing"))
    vol = data.get("volume")
    out["volume"] = None if vol is None else _num(data, "volume", 0.0, 1.0, None)
    out["art"], out["url"] = _keep_art(_uri(data.get("art"))), _uri(data.get("url"))
    out["path"], out["mt"] = "", 0.0          # the song's own file, for Identify songs

    if out["url"].startswith("file:"):
        try:
            import urllib.parse, urllib.request

            path = pathlib.Path(urllib.request.url2pathname(urllib.parse.urlparse(out["url"]).path))
            out["path"], out["mt"] = str(path), path.stat().st_mtime
        except (OSError, ValueError):
            out["path"] = ""

    out["identify"] = bool(data.get("identify"))
    out["queue"] = _queue(data.get("queue"))
    out["at"] = float(at) if at is not None else time.perf_counter()

    return out


def _queue(raw) -> tuple | None:
    """A reading's "queue": the songs after this one, in play order, as a
    tuple of {title, artist, album, length, url, art}; None when the plugin
    does not say (its player's queue is unknown), () when nothing follows."""
    if raw is None:
        return None

    if not isinstance(raw, list):
        raise ValueError("a player's queue is a list")

    out = []

    for it in raw[:PLAYER_QUEUE]:
        if not isinstance(it, dict):
            continue

        row = {k: str(it.get(k) or "")[:500] for k in ("title", "artist", "album")}

        if not row["title"]:
            continue

        row["length"] = _num(it, "length", 0.0, 86400.0, 0.0)
        row["url"], row["art"] = _uri(it.get("url"), look=False), _uri(it.get("art"), look=False)

        out.append(row)

    return tuple(out)


def players() -> dict[str, dict]:
    """Every running plugin's player still speaking: "plugin:<id>" -> reading."""
    now = time.perf_counter()
    out = {f"plugin:{p.id}": p.player for p in list(_PLUGINS.values())
           if p.running and p.player and now - p.player["at"] < PLAYER_STALE}

    for who, (read, _cmd) in list(VIRTUAL.items()):
        try:
            got = read()
        except Exception:                                   # noqa: BLE001
            got = None

        if got:
            out[who] = got

    return out


# Players that are not plugins but are read and driven the same way: who -> (reading(),
# command(name, value)). connect's "plugin:connect", the paired device that plays.
VIRTUAL: dict[str, tuple] = {}


def player_command(who: str, name: str, value=None) -> None:
    """Pass the window's PlayPause/Next/Previous/seek/volume to a plugin's player."""
    if who in VIRTUAL:
        VIRTUAL[who][1](name, value)
        return

    p = _PLUGINS.get(str(who).partition("plugin:")[2])

    if p is None or not p.running or not p.player:
        raise RuntimeError(f"{who} is not playing")

    p.send(t="command", name=str(name), value=value)


# Imported last: what is in there builds on this file.
from . import hooks, process  # noqa: E402
