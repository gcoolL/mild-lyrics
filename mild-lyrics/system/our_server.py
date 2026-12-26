"""Whether Mild Lyrics' own server (server/worker, on Cloudflare) may be used: "yes", "no", or "" while
nobody was asked. One answer for the player and the editor, in a file of its own like interface.py's."""

from __future__ import annotations

import json
import os
import pathlib
import time

SAYS = {
    "title": "Use Mild Lyrics' own server?",
    "body": ["It runs on Cloudflare. It sees your IP address and which of these you use, and Cloudflare "
             "records that for about a month. Messages between devices are encrypted.",
             "It is for listen along, the phone remote, Connect away from home, multiplayer, plugins, "
             "word splits and Discord covers."],
    "yes": "Use it", "no": "Not now",
}
PRIVACY = "https://github.com/gcoolL/mild-lyrics/blob/main/PRIVACY.md"
FRESH = 2.0             # seconds an answer read from the file is good for: the editor asks per word

_read = ["", -1e9]


def path() -> pathlib.Path:
    from viewer.config import app_dir

    return app_dir("config") / "server.json"


def answer() -> str:
    now = time.monotonic()

    if now - _read[1] > FRESH:
        try:
            got = json.loads(path().read_text(encoding="utf-8")).get("server")
        except Exception:                                    # noqa: BLE001
            got = ""

        _read[:] = got if got in ("yes", "no") else "", now

    return _read[0]


def ok() -> bool:
    """Whether it may be reached. (Any thread.)"""
    return answer() == "yes"


def put(on: bool) -> None:
    _read[:] = "yes" if on else "no", time.monotonic()

    try:
        p = path()

        p.parent.mkdir(parents=True, exist_ok=True)

        new = p.with_suffix(".json.new")

        new.write_text(json.dumps({"server": _read[0]}), encoding="utf-8")
        os.replace(new, p)
    except Exception:                                        # noqa: BLE001
        pass
