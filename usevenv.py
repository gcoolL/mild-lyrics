"""Restart a launcher under the project's .venv, when there is one and this is not it.

mild-setup.py can put the packages in .venv, but a double-clicked .pyw, a
desktop shortcut or a mild-lyrics:// link starts whatever Python Windows or
the shortcut names. This makes all of them land in the venv's interpreter.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent
VENV = ROOT / ".venv"
WIN = os.name == "nt"
_GUARD = "MILD_VENV_HOPPED"


def _target() -> pathlib.Path | None:
    """The venv interpreter to restart with, or None to stay in this one."""
    if os.environ.get(_GUARD):
        return None

    try:
        if pathlib.Path(sys.prefix).resolve() == VENV.resolve():
            return None
    except OSError:
        return None

    bindir = VENV / ("Scripts" if WIN else "bin")
    # pythonw from pythonw, so a double-click still opens no console.
    windowless = WIN and pathlib.Path(sys.executable).stem.lower() == "pythonw"
    exe = bindir / (("pythonw.exe" if windowless else "python.exe") if WIN
                    else "python3")

    if not exe.exists():                # also false for a dangling symlink
        return None

    if WIN and not _base_present():
        return None

    return exe


def _base_present() -> bool:
    """A Windows venv's python.exe is a stub; its real one is pyvenv.cfg's home."""
    try:
        for line in (VENV / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")

            if key.strip().lower() == "home":
                return (pathlib.Path(value.strip()) / "python.exe").exists()
    except OSError:
        pass

    return False


_ROLE = "MILD_NAMED_ROLE"


def _named(role: str | None) -> pathlib.Path | None:
    """The venv interpreter named for `role` (procname.py: Task Manager on Windows, comm on
    Linux), when this is not already it; None to go on as before."""
    if not (WIN or sys.platform.startswith("linux")) or not role or os.environ.get(_ROLE) == role:
        return None

    try:
        import procname

        exe = pathlib.Path(procname.exe(role))
        # Linux: the named link resolves to python3 itself, so compared as written.
        same = ((lambda q: q.resolve()) if WIN else (lambda q: q.absolute()))

        if same(exe) == same(pathlib.Path(sys.executable)):
            return None

        return exe if procname.ours(exe) else None
    except Exception:                                       # noqa: BLE001
        return None


def _windowless() -> bool:
    """Running without a console: pythonw, or a named copy (made from pythonw)."""
    if pathlib.Path(sys.executable).stem.lower() == "pythonw":
        return True

    try:
        import procname

        return procname.ours()
    except Exception:                                       # noqa: BLE001
        return False


def hop(script: str, role: str | None = None) -> None:
    """Re-run `script` with the venv's interpreter and exit, or return to carry on. `role`: on
    Windows, the interpreter named for it (procname.ROLES), so Task Manager says what this is."""
    named = _named(role)
    exe = named or _target()

    if exe is None:
        return

    env = dict(os.environ, **{_GUARD: "1"})

    if role:
        env[_ROLE] = role

    argv = [str(exe), str(pathlib.Path(script).resolve()), *sys.argv[1:]]

    if WIN and named is not None and _windowless():
        # No terminal to keep: start it and go, rather than stay behind as a "Python" row.
        try:
            subprocess.Popen(argv, env=env, close_fds=True)
        except OSError:
            return

        raise SystemExit(0)

    if WIN:
        # No real exec on Windows: wait, so a terminal run keeps its prompt
        # until the app is done, and pass the exit code on.
        try:
            raise SystemExit(subprocess.call(argv, env=env))
        except OSError:
            return

    try:
        os.execve(argv[0], argv, env)
    except OSError:
        return
