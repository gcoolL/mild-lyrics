"""The pairing kept on disk."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import platform
import secrets

from PyQt6.QtCore import QSysInfo

from system.private_file import write_private
from .wire import code_of, OLD_KEYS, read_code


# ------------------------------------------------------------------ the key, kept
def whereabouts(path: pathlib.Path) -> tuple[str, str]:
    """(this computer, this file) as short hashes, "" for a computer that names itself nowhere."""

    def h(b: bytes) -> str:
        return hashlib.sha256(b"mild-connect:" + b).hexdigest()[:16] if b else ""

    return (h(bytes(QSysInfo.machineUniqueId())),
            h(os.path.normcase(os.path.realpath(path)).encode("utf-8", "surrogatepass")))


class Store:
    """config/connect.json: the key, this device's id and name, on or off, the devices seen."""

    def __init__(self, path: pathlib.Path | None) -> None:
        self.path = path
        self.key = b""
        self.me = secrets.token_hex(8)
        self.name = (platform.node() or "Computer").split(".")[0][:40]
        self.on = False
        self.cloud = True
        self.known: dict[str, dict] = {}     # id -> {name, kind}
        # Keys held before, newest first: a paired device still on one (it was off when the group
        # moved) is handed the new key. A new code or forgetting clears them, on purpose.
        self.old: list[bytes] = []

        self.load()

    def load(self) -> None:
        if self.path is None:
            return

        try:
            got = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return

        if not isinstance(got, dict):
            return

        k = read_code(str(got.get("key") or ""))
        self.key = k or b""
        self.me = str(got.get("me") or self.me)[:16]
        self.name = str(got.get("name") or self.name)[:40]
        self.on = bool(got.get("on")) and bool(self.key)
        self.cloud = got.get("cloud", True) is not False
        known = got.get("known")
        self.known = {str(d): {"name": str(v.get("name") or "")[:40], "kind": str(v.get("kind") or "")[:8]}
                      for d, v in (known.items() if isinstance(known, dict) else [])
                      if isinstance(v, dict)}
        old = got.get("old")
        self.old = [k for k in (read_code(str(c)) for c in (old if isinstance(old, list) else [])) if k][:OLD_KEYS]

        self._own(got)

    def _own(self, got: dict) -> None:
        """The id is this file's on this computer. In a copy of the settings (a test's, a restored
        backup) it would be two devices under one id: the others heard two songs from "one" computer
        and kept switching between them (2026-12-24). A copy on this computer gets an id of its own
        and stays off until it is switched on there; on another computer it is a new device, joined."""
        pc, at = whereabouts(self.path)
        was_pc, was_at = str(got.get("pc") or ""), str(got.get("at") or "")

        if (was_pc, was_at) == (pc, at):
            return

        if was_pc and pc and was_pc != pc:
            self.me, self.name = secrets.token_hex(8), (platform.node() or "Computer").split(".")[0][:40]
        elif was_at and was_at != at:
            self.me, self.on = secrets.token_hex(8), False

        if self.key or not got.get("key"):          # a key this build cannot read is left in the file
            self.save()

    def keep_old(self, was: bytes, now: bytes) -> None:
        """`was` to the front of the earlier keys, as this device moves to `now`."""
        if not was or was == now:
            return

        self.old = ([was] + [k for k in self.old if k not in (was, now)])[:OLD_KEYS]

    def save(self) -> None:
        if self.path is None:
            return

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)

            pc, at = whereabouts(self.path)

            write_private(self.path, json.dumps(
                {"key": code_of(self.key) if self.key else "", "me": self.me, "name": self.name, "on": self.on,
                 "cloud": self.cloud, "known": self.known, "old": [code_of(k) for k in self.old],
                 "pc": pc, "at": at}, indent=1))
        except OSError:
            pass
