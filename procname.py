"""Each of Mild Lyrics' processes under its own name in Task Manager (Windows).

Every process was pythonw.exe, so Task Manager listed a row of "Python": the app, the
watchdog that restarts it, Sing's vocal separation, the plugins, the worker pool. Task
Manager names a process by its exe's FileDescription, so each role gets its own copy of
the interpreter in the venv's Scripts folder ("Mild Lyrics Sing.exe"), its version
resource saying what it is. A copy there finds the venv's pyvenv.cfg one folder up, so
it is the venv's Python as a single process (the venv's own pythonw.exe is a stub that
starts the real one, two "Python" rows per process).

`exe(role)` is that copy, made the first time, rebuilt when Python changes, and tried
once before it is used; anywhere it cannot be (no venv, not Windows, a copy Windows
will not run), it is sys.executable, as before. `plain()` is the interpreter the copies
were made from, for code that wants python.exe beside it.

Linux (2026-12-12): a process is named by its exe's file name (`comm`, what top, ps and
the system monitors show; 15 characters at most), so each role gets a symlink to the
venv's python3 in .venv/bin under a short name (LINUX_NAMES: "mild-sing"). A symlink
there finds pyvenv.cfg one folder up just as the venv's own python3 does. Forked
children, which never exec, are named with `title(role)` (prctl PR_SET_NAME).

Linux (2026-12-17): the two apps' own roles (COPIES) are real copies of the interpreter,
not symlinks. Mission Center (app-rummage) ties a process to a .desktop entry by its
canonical executable, and KDE's app-<id>@<uuid>.service cgroups are not read; with both
entries' Exec on python3 every Python process was claimed by whichever entry its HashMap
listed last, flipping "Mild Lyrics" <-> "Mild Lyrics TTML Editor" between refreshes. A
copy has a path of its own that the entry's Exec names (doctor.make_shortcut)."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import struct
import subprocess
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent
VENV = ROOT / ".venv"
SCRIPTS = VENV / "Scripts"
BIN = VENV / "bin"
STAMP = SCRIPTS / "mild-names.json"
WIN = os.name == "nt"
LINUX = sys.platform.startswith("linux")

# role: (file name, what Task Manager says)
ROLES = {
    "lyrics": ("Mild Lyrics", "Mild Lyrics"),
    "lyrics-watchdog": ("Mild Lyrics Watchdog", "Mild Lyrics: watchdog"),
    "sing": ("Mild Lyrics Sing", "Mild Lyrics: Sing"),
    "plugins": ("Mild Lyrics Plugins", "Mild Lyrics: plugins"),
    "plugin-images": ("Mild Lyrics Plugin Images", "Mild Lyrics: plugin images"),
    "worker": ("Mild Lyrics Worker", "Mild Lyrics: background worker"),
    "visualiser": ("Mild Lyrics Visualiser", "Mild Lyrics: visualiser"),
    "search": ("Mild Lyrics Search", "Mild Lyrics: song search"),
    "video": ("Mild Lyrics Video Export", "Mild Lyrics: video export"),
    "editor": ("TTML Editor", "TTML Editor"),
    "editor-watchdog": ("TTML Editor Watchdog", "TTML Editor: watchdog"),
    "editor-separation": ("TTML Editor Vocal Separation", "TTML Editor: vocal separation"),
}

# role: Linux file name, at most 15 characters (the kernel's comm). Display names as ROLES.
LINUX_NAMES = {
    "lyrics": "mild-lyrics",
    "lyrics-watchdog": "mild-watchdog",
    "sing": "mild-sing",
    "plugins": "mild-plugins",
    "plugin-images": "mild-plugimg",
    "worker": "mild-worker",
    "visualiser": "mild-visualiser",
    "search": "mild-search",
    "video": "mild-video",
    "editor": "ttml-editor",
    "editor-watchdog": "ttml-watchdog",
    "editor-separation": "ttml-separation",
}

# Linux roles made as real copies (see the module's docstring), each its .desktop's Exec.
COPIES = {"lyrics", "editor"}

_lock = threading.Lock()
_made: dict[str, str] = {}


def _home() -> pathlib.Path | None:
    """The base Python's folder, from the venv's pyvenv.cfg."""
    try:
        for line in (VENV / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")

            if key.strip().lower() == "home":
                return pathlib.Path(value.strip())
    except OSError:
        pass

    return None


def ours(path: str | os.PathLike | None = None) -> bool:
    """Whether `path` (default: this interpreter) is one of the named copies."""
    p = pathlib.Path(path or sys.executable)

    if LINUX:
        try:
            return p.name in LINUX_NAMES.values() and p.parent.resolve() == BIN.resolve()
        except OSError:
            return False

    names = {f"{n}.exe".lower() for n, _d in ROLES.values()}

    return p.name.lower() in names and p.parent.resolve() == SCRIPTS.resolve() if SCRIPTS.exists() else False


def plain() -> str:
    """This interpreter, or for a named copy the venv's own pythonw.exe: what code that
    swaps pythonw.exe for python.exe beside it expects."""
    if WIN and ours():
        stub = SCRIPTS / "pythonw.exe"

        if stub.exists():
            return str(stub)

    return sys.executable


def exe(role: str) -> str:
    """The named interpreter for `role`, or sys.executable where there cannot be one."""
    if not (WIN or LINUX) or role not in ROLES or os.environ.get("MILD_NO_NAMES"):
        return sys.executable

    with _lock:
        if role not in _made:
            try:
                _made[role] = (_make(role) if WIN else _make_posix(role)) or sys.executable
            except Exception:                               # noqa: BLE001
                _made[role] = sys.executable

        return _made[role]


def _source_stamp(home: pathlib.Path) -> list:
    st = (home / "pythonw.exe").stat()

    return [st.st_size, int(st.st_mtime), _VERSION]


def _make(role: str) -> str | None:
    home = _home()

    if home is None or not (home / "pythonw.exe").exists() or not SCRIPTS.is_dir():
        return None

    name, desc = ROLES[role]
    target = SCRIPTS / f"{name}.exe"
    src = _source_stamp(home)

    try:
        stamp = json.loads(STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stamp = {}

    if stamp.get("src") != src:
        stamp = {"src": src, "roles": {}}

    said = stamp["roles"].get(role)

    if said == "bad":
        return None

    if said == "ok" and target.exists():
        return str(target)

    # Python's DLLs beside the copies: a copy outside its own folder looks for them there.
    dlls = ["python3.dll", f"python{sys.version_info[0]}{sys.version_info[1]}.dll",
            "vcruntime140.dll", "vcruntime140_1.dll"]

    for d in dlls:
        s, t = home / d, SCRIPTS / d

        if s.exists() and (not t.exists() or t.stat().st_size != s.stat().st_size):
            shutil.copy2(s, t.with_suffix(".dll.part"))
            os.replace(t.with_suffix(".dll.part"), t)

    part = SCRIPTS / f"{name}.{os.getpid()}.part.exe"

    shutil.copyfile(home / "pythonw.exe", part)
    try:
        _set_version(part, name, desc, role)
        os.replace(part, target)                            # fails while the old copy runs
    finally:
        part.unlink(missing_ok=True)

    ok = _tried(target)
    stamp["roles"][role] = "ok" if ok else "bad"

    try:
        tmp = STAMP.with_suffix(f".{os.getpid()}.part")

        tmp.write_text(json.dumps(stamp), encoding="utf-8")
        os.replace(tmp, STAMP)
    except OSError:
        pass

    return str(target) if ok else None


def _make_posix(role: str) -> str | None:
    """Linux: .venv/bin/<name>, a symlink to the venv's python3 (a real copy of it for
    COPIES), tried once (stamped in .venv/bin/mild-names.json by what python3 points at)."""
    py = BIN / "python3"

    if not py.exists() or not BIN.is_dir():
        return None

    name = LINUX_NAMES[role]
    target = BIN / name
    stamp_path = BIN / "mild-names.json"
    copy = role in COPIES

    try:
        real = os.path.realpath(py)
        st = os.stat(real)
        src = [real, st.st_size, int(st.st_mtime), _VERSION]   # a Python update rebuilds the copies
    except OSError:
        return None

    try:
        stamp = json.loads(stamp_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stamp = {}

    if stamp.get("src") != src:
        stamp = {"src": src, "roles": {}}

    said = stamp["roles"].get(role)

    if said == "bad":
        return None

    right = ((lambda: target.is_file() and not target.is_symlink()) if copy
             else (lambda: target.is_symlink() and target.exists()))

    if said == "ok" and right():
        return str(target)

    part = BIN / f".{name}.{os.getpid()}.part"

    try:
        part.unlink(missing_ok=True)
        if copy:
            shutil.copy2(real, part)                    # a running copy keeps its old inode
        elif not (target.is_symlink() and os.readlink(target) == "python3"):
            os.symlink("python3", part)

        if os.path.lexists(part):
            os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)

    ok = _tried(target)
    stamp["roles"][role] = "ok" if ok else "bad"

    try:
        tmp = stamp_path.with_suffix(f".{os.getpid()}.part")

        tmp.write_text(json.dumps(stamp), encoding="utf-8")
        os.replace(tmp, stamp_path)
    except OSError:
        pass

    return str(target) if ok else None


def title(role: str) -> None:
    """Linux: this process's own name (comm) set to `role`'s, for a forked child that never
    ran a named interpreter. No-op elsewhere, or with MILD_NO_NAMES."""
    if not LINUX or role not in LINUX_NAMES or os.environ.get("MILD_NO_NAMES"):
        return

    try:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)

        libc.prctl(15, LINUX_NAMES[role].encode()[:15], 0, 0, 0)      # PR_SET_NAME
    except Exception:                                       # noqa: BLE001
        pass


def _tried(target: pathlib.Path) -> bool:
    """Run once: a copy Windows refuses (Smart App Control, a policy) is never used; on
    Linux, a link that does not land in the venv."""
    try:
        got = subprocess.run([str(target), "-I", "-c", "import sys; sys.exit(0 if sys.prefix != sys.base_prefix else 3)"],
                             capture_output=True, timeout=30, creationflags=0x08000000 if WIN else 0)

        return got.returncode == 0
    except Exception:                                       # noqa: BLE001
        return False


# ---------------------------------------------------------------- the version resource
_VERSION = 2        # bump to rebuild every copy


def _node(key: str, value: bytes = b"", text: bool = True, vlen: int | None = None, children=()) -> bytes:
    """One VS_VERSIONINFO block: header, key, value and children, each on four bytes."""
    k = (key + "\0").encode("utf-16-le")
    body = k + b"\0" * ((-(6 + len(k))) % 4) + value

    if children:
        body += b"\0" * ((-(6 + len(body))) % 4)
        for c in children:
            body += c + b"\0" * ((-len(c)) % 4)

    length = 6 + len(body)

    if vlen is None:
        vlen = len(value) // 2 if text else len(value)

    return struct.pack("<HHH", length, vlen, 1 if text else 0) + body


def version_info(name: str, desc: str, role: str) -> bytes:
    ver = (1, _VERSION, 0, 0)
    fixed = struct.pack("<13I", 0xFEEF04BD, 0x00010000,
                        (ver[0] << 16) | ver[1], (ver[2] << 16) | ver[3],
                        (ver[0] << 16) | ver[1], (ver[2] << 16) | ver[3],
                        0x3F, 0, 0x00040004, 1, 0, 0, 0)
    strings = [("CompanyName", "Mild Lyrics"), ("FileDescription", desc),
               ("FileVersion", "%d.%d.%d.%d" % ver), ("InternalName", role),
               ("OriginalFilename", f"{name}.exe"),
               ("ProductName", "TTML Editor" if role.startswith("editor") else "Mild Lyrics"),
               ("ProductVersion", "%d.%d.%d.%d" % ver),
               ("Comments", f"Python {sys.version.split()[0]}, named for Task Manager")]
    table = _node("040904B0", children=[_node(k, (v + "\0").encode("utf-16-le")) for k, v in strings])
    var = _node("VarFileInfo", children=[_node("Translation", struct.pack("<HH", 0x0409, 0x04B0), text=False)])

    return _node("VS_VERSION_INFO", fixed, text=False, children=[_node("StringFileInfo", children=[table]), var])


def _set_version(path: pathlib.Path, name: str, desc: str, role: str) -> None:
    import ctypes
    from ctypes import wintypes as W

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.LoadLibraryExW.restype = W.HMODULE
    k32.LoadLibraryExW.argtypes = [W.LPCWSTR, W.HANDLE, W.DWORD]
    k32.FreeLibrary.argtypes = [W.HMODULE]
    proc = ctypes.WINFUNCTYPE(W.BOOL, W.HMODULE, ctypes.c_void_p, ctypes.c_void_p, W.WORD, ctypes.c_void_p)
    k32.EnumResourceLanguagesW.argtypes = [W.HMODULE, ctypes.c_void_p, ctypes.c_void_p, proc, ctypes.c_void_p]
    k32.BeginUpdateResourceW.restype = W.HANDLE
    k32.BeginUpdateResourceW.argtypes = [W.LPCWSTR, W.BOOL]
    k32.UpdateResourceW.argtypes = [W.HANDLE, ctypes.c_void_p, ctypes.c_void_p, W.WORD, ctypes.c_void_p, W.DWORD]
    k32.EndUpdateResourceW.argtypes = [W.HANDLE, W.BOOL]
    RT_VERSION, ONE = ctypes.c_void_p(16), ctypes.c_void_p(1)

    langs: list[int] = []
    mod = k32.LoadLibraryExW(str(path), None, 0x2)          # LOAD_LIBRARY_AS_DATAFILE

    if mod:
        k32.EnumResourceLanguagesW(mod, RT_VERSION, ONE, proc(lambda _m, _t, _n, lang, _p: langs.append(lang) or True),
                                   None)
        k32.FreeLibrary(mod)

    h = k32.BeginUpdateResourceW(str(path), False)

    if not h:
        raise OSError(ctypes.get_last_error(), "BeginUpdateResource")

    ok = True

    for lang in langs:                                      # Python's own, gone
        ok &= bool(k32.UpdateResourceW(h, RT_VERSION, ONE, lang, None, 0))

    data = version_info(name, desc, role)
    buf = ctypes.create_string_buffer(data, len(data))

    ok &= bool(k32.UpdateResourceW(h, RT_VERSION, ONE, 0x0409, buf, len(data)))
    if not k32.EndUpdateResourceW(h, not ok) or not ok:
        raise OSError(ctypes.get_last_error(), "UpdateResource")
