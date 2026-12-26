"""After an update: the features whose packages this Python lacks, offered in the window.

`mild-setup.py --missing` says what is missing, `--add` installs it into the Python the app runs on.
Each package is offered once after an update; Settings ▸ Updates ▸ Missing features asks again.
"""

from __future__ import annotations

import importlib
import json
import os
import pathlib
import site
import sys
import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

import noconsole

ROOT = pathlib.Path(__file__).resolve().parents[2]
SETUP = ROOT / "mild-setup.py"


def _plain_exe() -> pathlib.Path:
    """This interpreter, or for one named for Task Manager (procname.py) the venv's pythonw.exe."""
    try:
        import procname

        return pathlib.Path(procname.plain())
    except Exception:                                       # noqa: BLE001
        return pathlib.Path(sys.executable)


def python() -> str:
    """The interpreter running the app, as one that prints (python.exe, not pythonw.exe)."""
    exe = _plain_exe()

    if os.name == "nt" and exe.name.lower() == "pythonw.exe" and exe.with_name("python.exe").exists():
        exe = exe.with_name("python.exe")

    return str(exe)


def look() -> dict | None:
    """What setup reports missing for Mild Lyrics, or None when it could not be asked."""
    if not SETUP.is_file():
        return None

    try:
        got = noconsole.run([python(), str(SETUP), "--missing", "--for", "lyrics"],
                            cwd=str(ROOT), capture_output=True, text=True, timeout=300)

        return json.loads(got.stdout.strip().splitlines()[-1])
    except Exception:                                   # noqa: BLE001
        return None


def where(use: str) -> str:
    """A use line that names a place ("Home, Playing, Sing.") as a path; a sentence stays one."""
    parts = use.rstrip(".").split(", ")

    if len(parts) > 1 and all(x[:1].isupper() and len(x.split()) <= 2 for x in parts):
        return "In " + " ▸ ".join(parts)

    return use.rstrip(".")


def pick_rows(groups: list[dict]) -> list:
    """The question's tick rows: one section per feature, ticked by group key."""
    return [(g["title"], [(g["key"], where(g["use"]),
                           ", ".join(i.get("show") or i["pip"] for i in g["items"]))]) for g in groups]


class Offer(QObject):
    found = pyqtSignal(object, bool)
    done = pyqtSignal(bool, str, object)

    def __init__(self, view, offered) -> None:
        super().__init__(view)

        self.v = view
        self.offered: set[str] = set(offered or [])
        self.state = ""                     # the settings row's text
        self.busy = False

        self.found.connect(self._show)
        self.done.connect(self._done)

    # ------------------------------------------------------------- asking
    def after_update(self) -> None:
        threading.Thread(target=lambda: self.found.emit(look(), False), daemon=True).start()

    def by_hand(self) -> None:
        if self.busy or self.state == "checking…":
            return

        self.state = "checking…"

        self.v.toast("checking which features need installing…")
        threading.Thread(target=lambda: self.found.emit(look(), True), daemon=True).start()

    def _show(self, rep, by_hand: bool) -> None:
        if rep is None:
            self.state = "could not check"

            if by_hand:
                self.v.toast("could not ask mild-setup.py what is missing")

            return

        groups = rep.get("groups") or []
        self.state = f"{len(groups)} not installed" if groups else "all installed"

        if not by_hand:
            seen = self.offered | set(rep.get("declined") or [])
            groups = [g for g in groups if any(i["id"] not in seen for i in g["items"])]

        if not groups:
            if by_hand:
                self.v.toast("every feature has what it needs")

            return

        if self.v.dlg is not None:          # another question is up: ask after it
            QTimer.singleShot(1500, lambda: self._show(rep, by_hand))
            return

        can = [g for g in groups if g["can"]]
        cant = [g for g in groups if not g["can"]]
        from_ver = self.v.app_version()
        body = [("Mild Lyrics " + from_ver + " has features that need packages this computer "
                 "does not have yet." if not by_hand else
                 "These features need packages this computer does not have yet.")
                + (" Tick what to install; it goes into the Python Mild Lyrics runs on." if can else "")]

        if cant:
            names = ", ".join(g["title"] for g in cant)

            body.append(f"{names}: pip cannot install into this Python"
                        + (" (the system manages it)" if rep.get("where") == "pylibs" else "")
                        + ". Running setup again (setup.sh or setup.cmd) can.")

        shown = [i["id"] for g in groups for i in g["items"]]

        def ok(d) -> None:
            self.offered |= set(shown)

            keys = {k for k, on in d["ticked"].items() if on}
            ids = [i["id"] for g in can if g["key"] in keys for i in g["items"]]
            left = [i for i in shown if i not in ids]

            if left:
                self._note_declined(left)

            if ids:
                self.install(ids, [g["title"] for g in can if g["key"] in keys])

        def cancel(_d) -> None:
            self.offered |= set(shown)
            self._note_declined(shown)

        self.v.ask({"title": "New features to install" if not by_hand else "Missing features",
                    "body": body, "pick": pick_rows(can),
                    "yes": "Install" if can else "OK", "no": "Not now",
                    "ok": ok, "cancel": cancel})

    def _note_declined(self, ids: list[str]) -> None:
        """Tell the installer's picks file, so a later setup starts from the same answer."""

        def go():
            try:
                noconsole.run([python(), str(SETUP), "--declined", ",".join(ids)],
                              cwd=str(ROOT), capture_output=True, timeout=60)
            except Exception:                           # noqa: BLE001
                pass

        threading.Thread(target=go, daemon=True).start()

    # ---------------------------------------------------------- installing
    def install(self, ids: list[str], titles: list[str]) -> None:
        self.busy = True
        self.state = "installing…"

        self.v.toast(f"installing {', '.join(titles)}…")

        def go():
            try:
                got = noconsole.run([python(), str(SETUP), "--add", ",".join(ids)], cwd=str(ROOT),
                                    capture_output=True, text=True, timeout=1800)
                lines = [x for x in (got.stdout + got.stderr).splitlines() if x.strip()]

                self.done.emit(got.returncode == 0, lines[-1] if lines else "", titles)
            except Exception as exc:                    # noqa: BLE001
                self.done.emit(False, f"{type(exc).__name__}: {exc}", titles)

        threading.Thread(target=go, daemon=True).start()

    def _done(self, ok: bool, line: str, titles) -> None:
        self.busy = False

        # Packages that landed in a folder this run had not looked in are found from now on.
        try:
            user = site.getusersitepackages()

            if os.path.isdir(user) and user not in sys.path:
                site.addsitedir(user)
        except Exception:                               # noqa: BLE001
            pass

        importlib.invalidate_caches()

        self.state = "installed" if ok else "install failed"

        self.v.toast(f"installed — {', '.join(titles)} ready" if ok
                     else f"could not install {', '.join(titles)} — {line[:120]}")
