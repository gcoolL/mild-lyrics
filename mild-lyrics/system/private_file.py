"""Files only this user may read: keys, secrets, what a plugin was allowed."""

from __future__ import annotations

import os
import pathlib


def write_private(path: pathlib.Path, text: str) -> None:
    """`text` as `path`, whole or not at all, and never readable by others, not even for a moment."""
    tmp = path.with_suffix(".tmp")

    tmp.unlink(missing_ok=True)             # one left by a crash keeps the mode it was made with

    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)

    os.replace(tmp, path)
