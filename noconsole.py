"""Start a child program without a console window flashing up (Windows:
CREATE_NO_WINDOW and SW_HIDE). Elsewhere the identity function."""

from __future__ import annotations

import os
import subprocess
import sys

WIN = os.name == "nt"
# getattr rather than the attribute, because subprocess only defines it on
# Windows and this module is imported everywhere.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if WIN else 0
DETACHED = getattr(subprocess, "DETACHED_PROCESS", 0x8) if WIN else 0
# Windows shows the "working in background" cursor from a CreateProcess until the new process
# opens a window, or for seconds if it never does: every deno (yt-dlp's JavaScript) spun the
# cursor over the player (2026-12-08). None of our children opens a window.
NO_FEEDBACK = 0x80                                       # STARTF_FORCEOFFFEEDBACK

# Started with no console at all rather than a hidden one. A hidden console is still a
# console, hosted by its own conhost.exe: ~30 ms more per start (93.7 vs 63.7 ms median,
# 2026-12-08) and a row in Task Manager. Only programs that start no console programs of
# their own: a detached parent's console children each open a visible window (yt-dlp
# runs ffmpeg, so yt-dlp stays hidden, not detached).
DETACH = {"ffmpeg", "ffprobe", "deno"}   # deno: yt-dlp's JS runtime


def _detach(args) -> bool:
    """Whether the program in Popen's `args` (a list, or a command line) is one of DETACH."""
    try:
        if isinstance(args, (str, bytes)):
            line = os.fsdecode(args).strip()
            prog = line[1:].split('"', 1)[0] if line.startswith('"') else line.split(" ", 1)[0]
        else:
            prog = os.fsdecode(args[0])

        return os.path.basename(prog).lower().removesuffix(".exe") in DETACH
    except Exception:                                    # noqa: BLE001
        return False


def _flags(args, flags: int) -> int:
    """`flags` with no console window: DETACHED for DETACH, else NO_WINDOW. A caller that
    asked for a console of its own, or none, keeps its choice."""
    if flags & (getattr(subprocess, "CREATE_NEW_CONSOLE", 0x10) | DETACHED):
        return flags

    if _detach(args):
        return (flags & ~NO_WINDOW) | DETACHED

    return flags | NO_WINDOW


def hidden(args=None, **kw) -> dict:
    """`kw` with whatever it takes to keep a console off the screen added.

    Written as a filter over keyword arguments so a call site keeps its own
    timeout, capture_output, check and the rest unchanged -- the only edit a
    caller needs is to hand its arguments through here.
    """
    if not WIN:
        return kw

    kw["creationflags"] = _flags(args, int(kw.get("creationflags", 0) or 0))

    if "startupinfo" not in kw:
        info = subprocess.STARTUPINFO()

        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        info.wShowWindow = subprocess.SW_HIDE
        kw["startupinfo"] = info

    if kw["startupinfo"] is not None:
        kw["startupinfo"].dwFlags |= NO_FEEDBACK

    return kw


def app_id(name: str, display: str = "", desktop: str = "") -> None:
    """Windows: the taskbar button this process's windows group under. Both apps run as
    pythonw.exe, so without their own ID they stacked into one button.

    Linux (12-12): `desktop` is the .desktop file's stem, set as Qt's desktop file name (the
    Wayland app_id), so the task manager shows the app's own entry, name and icon rather than
    a Python's; QGuiApplication allows it before the application exists. No-op on a Mac.

    `display` is what Windows calls the ID where it names an app (the media flyout, Quick
    Settings, notifications). An unpackaged ID has no name of its own until one is written
    under HKCU\\Software\\Classes\\AppUserModelId\\<ID>; without it the flyout said "Unknown app"."""
    if not WIN:
        if desktop and sys.platform.startswith("linux"):
            try:
                from PyQt6.QtGui import QGuiApplication

                QGuiApplication.setDesktopFileName(desktop)
            except Exception:                            # noqa: BLE001 -- no Qt outside the venv
                pass

        return

    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(name))
    except Exception:                                    # noqa: BLE001
        pass

    if display:
        _register_id(name, display)

        import threading

        threading.Thread(target=_start_link, args=(name, display), daemon=True,
                         name="mild-start-link").start()


def _start_link(name: str, display: str) -> None:
    """The Start menu shortcut "<display>.lnk", carrying `name` as its AppUserModelID.

    The media flyout names an unpackaged app only through a Start menu shortcut with the
    same ID (the registry DisplayName alone still read "Unknown app"). An existing
    shortcut keeps its target and icon and only gains the ID; a missing one is made,
    pointing at the script that started this process."""
    try:
        import sys
        import pythoncom
        from win32com.propsys import propsys, pscon
        from win32com.shell import shell
    except Exception:                                    # noqa: BLE001
        return

    pythoncom.CoInitialize()
    try:
        programs = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows",
                                "Start Menu", "Programs")
        path = os.path.join(programs, f"{display}.lnk")
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        persist = link.QueryInterface(pythoncom.IID_IPersistFile)

        if os.path.exists(path):
            persist.Load(path, 2)                        # STGM_READWRITE: Load is read-only otherwise
        else:
            script = os.path.abspath(sys.argv[0])
            stub = os.path.join(os.path.dirname(script), ".venv", "Scripts", "pythonw.exe")

            link.SetPath(stub if os.path.exists(stub) else sys.executable)
            link.SetArguments(f'"{script}"')
            link.SetWorkingDirectory(os.path.dirname(script))

        store = link.QueryInterface(propsys.IID_IPropertyStore)

        try:
            have = store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
        except Exception:                                # noqa: BLE001
            have = None

        if have == name and os.path.exists(path):
            return

        store.SetValue(pscon.PKEY_AppUserModel_ID,
                       propsys.PROPVARIANTType(name, pythoncom.VT_LPWSTR))
        store.Commit()
        persist.Save(path, True)
    except Exception:                                    # noqa: BLE001
        pass
    finally:
        pythoncom.CoUninitialize()


def _register_id(name: str, display: str) -> None:
    """The ID's DisplayName for the current user, written only when it differs."""
    try:
        import winreg

        path = rf"Software\Classes\AppUserModelId\{name}"

        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0,
                                winreg.KEY_READ | winreg.KEY_WRITE) as key:
            try:
                have = winreg.QueryValueEx(key, "DisplayName")[0]
            except OSError:
                have = None

            if have != display:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, display)
    except Exception:                                    # noqa: BLE001
        pass


def no_dialogs() -> None:
    """Windows: a DLL that fails to load raises OSError in Python instead of the loader's own
    "Entry Point Not Found" box (a torchaudio built for another torch did that), so the app can
    say what broke and how to fix it. No-op elsewhere."""
    if not WIN:
        return

    try:
        import ctypes

        k32 = ctypes.windll.kernel32

        # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX, kept with what was set; a crash
        # still gets Windows' own box (SEM_NOGPFAULTERRORBOX would make it silent, and would
        # also skip Windows Error Reporting, whose LocalDumps the crash notes rely on)
        k32.SetErrorMode(k32.SetErrorMode(0) | 0x0001 | 0x8000)
    except Exception:                                    # noqa: BLE001
        pass


def guard() -> None:
    """Every child this process starts gets no console window, library ones included.

    Under pythonw there is no console to share, so any console program started
    without CREATE_NO_WINDOW opens a window of its own. Python 3.11's
    platform.win32_ver() runs `cmd /c ver` that way, and soundcard and
    platform.node() call it: a terminal flashing up at start and when the
    visualiser loads. From a terminal (a console is attached) nothing changes,
    so children still print there. Idempotent; a no-op off Windows.
    """
    if not WIN or getattr(subprocess.Popen, "_mild_guarded", False):
        return

    try:
        import ctypes

        if ctypes.windll.kernel32.GetConsoleWindow():
            return
    except Exception:                                   # noqa: BLE001
        return

    init = subprocess.Popen.__init__

    def __init__(self, *args, **kw):
        prog = args[0] if args else kw.get("args")
        kw["creationflags"] = _flags(prog, int(kw.get("creationflags", 0) or 0))

        if kw.get("startupinfo") is None:
            kw["startupinfo"] = subprocess.STARTUPINFO()

        kw["startupinfo"].dwFlags |= NO_FEEDBACK
        init(self, *args, **kw)

    subprocess.Popen.__init__ = __init__
    subprocess.Popen._mild_guarded = True

    # multiprocessing (offload's workers, the visualiser's process, restarted after it idles)
    # calls CreateProcess itself with no STARTUPINFO: no NO_FEEDBACK, and the cursor spun while
    # a new Python started (2026-12-08). subprocess always hands one, so only those get this.
    try:
        import _winapi

        create = _winapi.CreateProcess

        def create_process(app, cmd, pattr, tattr, inherit, flags, env, cwd, info):
            if info is None:
                info = subprocess.STARTUPINFO(dwFlags=NO_FEEDBACK)

            return create(app, cmd, pattr, tattr, inherit, flags, env, cwd, info)

        _winapi.CreateProcess = create_process
    except Exception:                                   # noqa: BLE001
        pass


def run(*args, **kw):
    """subprocess.run, with no console window."""
    return subprocess.run(*args, **hidden(args[0] if args else kw.get("args"), **kw))


def popen(*args, **kw):
    """subprocess.Popen, with no console window."""
    return subprocess.Popen(*args, **hidden(args[0] if args else kw.get("args"), **kw))


def real_path(path) -> str:
    """`path` as another program sees it. The Microsoft Store's Python writes new files under
    AppData into its own package folder, which only it sees at the usual path; os.path.realpath
    finds the real one (Python's docs, using/windows). A file not made yet: its folder's."""
    p = os.fspath(path)

    if not WIN or "://" in p:
        return p

    if os.path.exists(p):
        return os.path.realpath(p)

    head, tail = os.path.split(p)

    return os.path.join(os.path.realpath(head), tail) if head and os.path.exists(head) else p
