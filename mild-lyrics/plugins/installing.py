"""A plugin installed from a zip or folder, packed, and removed."""

from __future__ import annotations

import io
import json
import pathlib
import shutil
import tempfile
import zipfile
import zlib

from system.private_file import write_private
from . import hooks
from .hooks import _PLUGINS
from .manifest import (
    _read_manifest, data_folder, describe, folder, kernel_walls, PACK_SKIP_DIRS, PACK_SKIP_ENDS,
    permissions, UNPACKED_MAX, walls_said,
)


# ---------------------------------------------------------------- installs
def open_folder() -> None:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices

    folder().mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder())))


def pick_and_install() -> None:
    from plugins import plugin_store as ST
    from PyQt6.QtWidgets import QFileDialog

    path, _f = QFileDialog.getOpenFileName(
        None, "Install a plugin: its .zip, or the plugin.json in its folder",
        str(pathlib.Path.home()), "Plugins (*.zip plugin.json)")

    if not path:
        return

    try:
        m = peek(pathlib.Path(path))
    except ValueError as e:
        ST.tell("Not a plugin", str(e))
        return

    def go():
        try:
            where = install(pathlib.Path(path), grant=True)
        except (OSError, ValueError) as e:
            ST.tell("Not installed", str(e))
            return

        if hooks._toast:
            hooks._toast(f"installed into {where.name} · restart Mild Lyrics to see it")

    confirm(m, go)


def confirm(m: dict, then) -> None:
    """What it may do, asked before it is installed; then() on yes. A yes
    allows those permissions (install(..., grant=True) keeps the answer)."""
    from plugins import plugin_store as ST

    name = m.get("name") or m["id"]

    ST.ask({"title": f"Install {name}?",
            "body": [f"{name} {m.get('version') or ''}: {m.get('description') or ''}",
                     "It asks to:"] + [f"• {line}" for line in describe(m)]
            + [walls_said()],
            "yes": "Install", "default_no": True, "ok": lambda _d: then()})


def _unpacked(path: pathlib.Path, into: pathlib.Path) -> pathlib.Path:
    """The plugin folder `path` names: a plugin.json's folder, a folder, or a
    .zip unpacked under `into` (whose plugin.json may sit one level down)."""
    if path.name == "plugin.json":
        return path.parent

    if path.is_dir():
        return path

    try:
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                t = pathlib.PurePosixPath(n)

                if t.is_absolute() or ".." in t.parts:
                    raise ValueError(f"the zip holds a path outside itself: {n!r}")

            if sum(i.file_size for i in z.infolist()) > UNPACKED_MAX:
                raise ValueError("the zip unpacks to more than 50 MB")

            z.extractall(into)
    except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as e:     # RuntimeError: a password on it
        raise ValueError(f"the zip can't be read: {e}") from None

    if (into / "plugin.json").is_file():
        return into

    inner = [d for d in into.iterdir() if d.is_dir()]

    if len(inner) == 1 and (inner[0] / "plugin.json").is_file():
        return inner[0]

    raise ValueError("no plugin.json at the top of the zip, or in the one "
                     "folder it holds")


def pack_files(d: pathlib.Path) -> list[pathlib.Path]:
    return sorted(p for p in d.rglob("*") if p.is_file()
                  and not PACK_SKIP_DIRS.intersection(p.relative_to(d).parts)
                  and not p.name.endswith(PACK_SKIP_ENDS))


def pack(d: pathlib.Path, pid: str) -> bytes:
    """The folder as a zip under <id>/, in name order with one fixed date:
    the same files always make the same bytes."""
    buf = io.BytesIO()

    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in pack_files(d):
            info = zipfile.ZipInfo(f"{pid}/{p.relative_to(d).as_posix()}",
                                   (2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16

            z.writestr(info, p.read_bytes())

    return buf.getvalue()


def peek(path: pathlib.Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        return _read_manifest(_unpacked(path, pathlib.Path(tmp)))


def _grant_new(m: dict) -> None:
    """Keep the answer to confirm() for a plugin not loaded yet."""
    f = data_folder() / m["id"] / "settings.json"

    try:
        got = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        got = {}

    got = got if isinstance(got, dict) else {}
    got["_granted"] = permissions(m)

    if not kernel_walls():
        got["_unguarded"] = True

    f.parent.mkdir(parents=True, exist_ok=True)
    write_private(f, json.dumps(got, indent=2))


def install(path: pathlib.Path, grant: bool = False) -> pathlib.Path:
    """Copy a plugin in, replacing the code of one with the same id. Its
    settings live in plugin-data/, so an update keeps them. grant: the
    person was shown its permissions and said yes."""
    with tempfile.TemporaryDirectory() as tmp:
        src = _unpacked(path, pathlib.Path(tmp))
        m = _read_manifest(src)
        dest = folder() / m["id"]

        if dest.resolve() == src.resolve():
            return dest

        folder().mkdir(parents=True, exist_ok=True)

        stage = folder() / f".{m['id']}.new"
        old = folder() / f".{m['id']}.old"

        for d in (stage, old):
            shutil.rmtree(d, ignore_errors=True)

        shutil.copytree(src, stage, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", ".git"))

        # Renamed aside rather than deleted, so a file Windows holds open
        # fails the swap whole instead of leaving half a plugin.
        was = _PLUGINS.get(m["id"])

        if was is not None:
            was.stop()

        try:
            if dest.exists():
                try:
                    dest.rename(old)
                except OSError as e:
                    shutil.rmtree(stage, ignore_errors=True)
                    raise OSError(f"{dest.name} is in use ({e.strerror}); quit "
                                  "Mild Lyrics and install it again") from None

            try:
                stage.rename(dest)
            except OSError:
                if old.exists():
                    old.rename(dest)

                raise
        except OSError:
            if was is not None and was.values["on"]:
                was.start()             # still its old files: carry on

            raise

        shutil.rmtree(old, ignore_errors=True)

    if was is not None:
        was.removed = False

        if grant:
            was.values["_granted"] = permissions(m)

            if not kernel_walls():
                was.values["_unguarded"] = True

            was.save()

        if not was.reload():
            was.stale = True
    elif grant:
        _grant_new(m)

    return dest


def uninstall(pid: str) -> None:
    """Stop a plugin and delete its code; its settings in plugin-data/ stay,
    so installing it again keeps them."""
    p = _PLUGINS.get(pid)
    dest, old = folder() / pid, folder() / f".{pid}.old"

    if p is not None:
        p.stop()

    shutil.rmtree(old, ignore_errors=True)
    try:
        dest.rename(old)
    except FileNotFoundError:
        pass
    except OSError as e:
        if p is not None and p.values["on"]:
            p.start()

        raise OSError(f"{pid} is in use ({e.strerror}); quit Mild Lyrics "
                      "and remove it from the plugins folder") from None

    shutil.rmtree(old, ignore_errors=True)
    if p is not None:
        p.removed = True
