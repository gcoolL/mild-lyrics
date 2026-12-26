"""Genius' words, untimed, with the person's own token.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import pathlib
import re
import threading

from .asking import _blamed, _once, _why, TIMEOUT
from .folders import config_root
from .names import _norm

GENIUS_CONFIG = "gui.json"
GENIUS_KEY = "genius_token"

_genius_kept: dict = {}         # settings file -> ((written, size), the token in it)
_genius_lock = threading.Lock()


def _token_in(path: pathlib.Path) -> str:
    """The token a settings file holds, looked for in its bytes and kept until it is written again:
    the file is megabytes, and parsing it stopped the window for 50ms, several asks a song."""
    st = path.stat()
    now = (st.st_mtime_ns, st.st_size)

    with _genius_lock:
        had = _genius_kept.get(path)

        if had is None or had[0] != now:
            raw, field, got, at = path.read_bytes(), json.dumps(GENIUS_KEY).encode(), "", -1

            while not got and (at := raw.find(field, at + 1)) >= 0:
                m = re.compile(rb'\s*:\s*("(?:[^"\\]|\\.)*")').match(raw, at + len(field))

                if m and raw[at - 1:at] != b"\\":
                    got = str(json.loads(m.group(1))).strip()

            had = _genius_kept[path] = (now, got)

        return had[1]


def genius_token() -> str:
    """The Genius token from the player's settings file or its .bak."""
    live = config_root() / GENIUS_CONFIG

    for path in (live, live.with_suffix(".json.bak")):
        try:
            got = _token_in(path)
        except Exception:
            continue

        if got:
            return got

    return ""


def from_genius(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """Genius' words, untimed: wins only songs nobody else has; needs the
    user's token and answers nothing without one."""
    if not (meta.get("title") or "").strip():
        return None

    token = genius_token()

    if not token:
        return None

    return _once(("genius", _norm(meta.get("title") or ""),
                  _norm(meta.get("artist") or "")),
                 lambda: _genius(token, meta))


from_genius.wants_above = True
from_genius.untimed = True


def _genius(token: str, meta: dict) -> dict | None:
    """One Genius ask, filing a shut door through `genius_doc.last_error`."""
    from music import local_align as LA

    try:
        doc = LA.genius_doc(token, meta, timeout=TIMEOUT)
    except Exception as exc:                             # noqa: BLE001
        _blamed(_why(exc))
        return None

    if not isinstance(doc, dict):
        if LA.genius_doc.last_error:
            _blamed(LA.genius_doc.last_error)

        return None

    return {k: v for k, v in doc.items() if k != "_timing"}
