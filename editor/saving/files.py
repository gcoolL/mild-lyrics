"""Files written so that a crash half way never leaves half a file."""

from __future__ import annotations

import os
import pathlib
import shutil


def write_whole(path, data: bytes) -> None:
    """Write beside `path`, then put it in its place: a crash or a full disk
    leaves the old file as it was. Straight into it where that is refused
    (Windows, while another program has it open; a folder closed to us)."""
    path = pathlib.Path(path).resolve()     # a link stays one: what it names is written
    part = path.with_name(f".{path.name}.{os.getpid()}.part")

    try:
        try:
            part.write_bytes(data)
            if path.exists():
                shutil.copymode(path, part)

            os.replace(part, path)
        except PermissionError:
            path.write_bytes(data)
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


def write_text(path, text: str) -> None:
    """write_whole, with the line ends this system's text files have."""
    write_whole(path, text.replace("\n", os.linesep).encode("utf-8"))
