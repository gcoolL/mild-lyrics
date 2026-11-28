"""The app's own yt-dlp, kept current from PyPI: YouTube changes its player often and an
installed yt-dlp falls behind (Just Like Fire "not available" on 2026.10.26, 2026-11-28).
Pure-Python wheels, sha256-checked, unpacked under the cache; used where newer. No Qt."""
from __future__ import annotations

import hashlib
import io
import json
import pathlib
import re
import shutil
import sys
import time
import urllib.request
import zipfile

PYPI = "https://pypi.org/pypi/{}/json"
EVERY = 12 * 3600                    # seconds between looks
TIMEOUT = 20.0
_used: list[str] = []                # the folder put on sys.path, if any


def home() -> pathlib.Path:
    import lyric_sources as LS
    return LS.cache_root() / "yt-dlp"


def _ver(v: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def installed() -> str:
    """The yt-dlp the Python itself has, or ""."""
    try:
        from importlib.metadata import distributions
        mine = str(home())
        path = [p for p in sys.path if not p.startswith(mine)]     # not the kept copy once in use
        return next((d.version for d in distributions(name="yt-dlp", path=path)), "")
    except Exception:                                        # noqa: BLE001
        return ""


def _state() -> dict:
    try:
        return json.loads((home() / "state.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _put_state(st: dict) -> None:
    try:
        p = home() / "state.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(st), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def folder() -> str:
    """The kept copy's folder when it is newer than the installed one, else ""."""
    v = _state().get("v", "")
    d = home() / v if v else None
    if d is None or not (d / "yt_dlp" / "__init__.py").is_file() or _ver(v) <= _ver(installed()):
        return ""
    return str(d)


def use() -> str:
    """Put the kept copy ahead of the installed one, before yt_dlp is imported. Its folder, or ""."""
    d = folder()
    if d and d not in sys.path and "yt_dlp" not in sys.modules:
        sys.path.insert(0, d)
        _used[:] = [d]
    return _used[0] if _used else ""


def version_in_use() -> str:
    if "yt_dlp" in sys.modules:
        try:
            return sys.modules["yt_dlp"].version.__version__
        except Exception:                                    # noqa: BLE001
            pass
    return _state().get("v", "") if _used else installed()


# --- the JavaScript runtime: yt-dlp solves YouTube's player challenges in one, enables only deno
# by default, and takes node from 23.5 and bun up to 1.3.14. Deno is fetched when none will do.
RUNTIMES = ("deno", "node", "quickjs", "bun")        # yt-dlp's own order of preference
DENO_MIN, NODE_MIN = (2, 3, 0), (23, 5, 0)
DENO_EVERY = 60 * 86400                              # a kept deno is renewed after this long


def _run_version(exe: str) -> tuple:
    import subprocess
    try:
        import noconsole
        out = noconsole.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout
    except Exception:                                        # noqa: BLE001
        try:
            out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10).stdout
        except Exception:                                    # noqa: BLE001
            return ()
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out or "")
    return tuple(int(x) for x in m.groups()) if m else ()


def kept_deno() -> str:
    """The deno this app fetched, as other programs see the path, or ""."""
    v = (_state().get("deno") or {}).get("v", "")
    exe = home() / f"deno-{v}" / ("deno.exe" if sys.platform == "win32" else "deno")
    if not v or not exe.is_file():
        return ""
    try:
        import noconsole
        return noconsole.real_path(exe)
    except Exception:                                        # noqa: BLE001
        return str(exe)


def _own_runtime() -> bool:
    """A deno or node on this machine new enough for yt-dlp."""
    for name, low in (("deno", DENO_MIN), ("node", NODE_MIN)):
        exe = shutil.which(name)
        if exe and _run_version(exe) >= low:
            return True
    return False


def js_runtimes() -> dict:
    """yt-dlp's js_runtimes option: all it supports, deno at the kept copy when there is one."""
    d = kept_deno()
    return {"deno": {"path": d} if d else {}, **{n: {} for n in RUNTIMES[1:]}}


def cli_args() -> list[str]:
    """The same for a yt-dlp command line."""
    d = kept_deno()
    return [x for n in RUNTIMES for x in ("--js-runtimes", f"{n}:{d}" if n == "deno" and d else n)]


def _deno_tag() -> str:
    """This machine's part of a deno wheel name, or "" where none is published."""
    import platform
    m = platform.machine().lower()
    if sys.platform == "win32":
        return "win_amd64" if m in ("amd64", "x86_64") else ""
    if sys.platform == "darwin":
        return "macosx_11_0_arm64" if m == "arm64" else "macosx_10_12_x86_64"
    if sys.platform.startswith("linux") and platform.libc_ver()[0] == "glibc":
        return {"x86_64": "manylinux_2_27_x86_64", "aarch64": "manylinux_2_27_aarch64"}.get(m, "")
    return ""


def refresh_deno(force: bool = False) -> str:
    """Fetch deno when this machine has no runtime yt-dlp takes. Its version once fetched, else ""."""
    st = _state()
    have = st.get("deno") or {}
    if have.get("v") and kept_deno() and not force and time.time() - have.get("t", 0) < DENO_EVERY:
        return ""
    if not have.get("v") and not force and _own_runtime():
        return ""
    tag = _deno_tag()
    if not tag:
        return ""
    info = json.loads(_get(PYPI.format("deno")))
    ver = (info.get("info") or {}).get("version", "")
    if not ver:
        return ""
    if ver == have.get("v") and kept_deno():
        st["deno"] = dict(have, t=time.time())
        _put_state(st)
        return ""
    name, data = _wheel("deno", ver, tag)
    exe_name = "deno.exe" if sys.platform == "win32" else "deno"
    root = home()
    tmp = root / f".deno-{ver}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        member = next((n for n in z.namelist() if n.rsplit("/", 1)[-1] == exe_name), "")
        if not member:
            shutil.rmtree(tmp, ignore_errors=True)
            raise ValueError(f"{name}: no {exe_name} inside")
        (tmp / exe_name).write_bytes(z.read(member))
    (tmp / exe_name).chmod(0o755)
    if _run_version(str(tmp / exe_name)) < DENO_MIN:
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError(f"deno {ver} does not run here")
    final = root / f"deno-{ver}"
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    old = have.get("v")
    st = _state()
    st["deno"] = {"v": ver, "t": time.time()}
    _put_state(st)
    if old and old != ver:
        shutil.rmtree(root / f"deno-{old}", ignore_errors=True)
    try:
        import local_align as LA
        LA._ytdlp_cache.clear()
    except Exception:                                        # noqa: BLE001
        pass
    return ver


def _get(url: str) -> bytes:
    import updater as UP
    req = urllib.request.Request(url, headers={"User-Agent": "mild-lyrics"})
    with UP._open(req, TIMEOUT) as r:
        return r.read()


def _wheel(name: str, ver: str, tag: str = "any") -> tuple[str, bytes]:
    """name's wheel at ver for tag (pure by default): (file name, bytes), checked against PyPI's sha256."""
    meta = json.loads(_get(PYPI.format(f"{name}/{ver}")))
    for f in meta.get("urls") or []:
        if f.get("packagetype") == "bdist_wheel" and f.get("filename", "").endswith(f"-py3-none-{tag}.whl"):
            data = _get(f["url"])
            if hashlib.sha256(data).hexdigest() != (f.get("digests") or {}).get("sha256"):
                raise ValueError(f"{f['filename']}: checksum differs")
            return f["filename"], data
    raise ValueError(f"{name} {ver}: no pure wheel")


def refresh(force: bool = False) -> str:
    """Fetch the newest yt-dlp (and the challenge solver it pins) when it beats what is here.
    The new version's string once fetched, "" when nothing changed. Takes effect at the next
    start; yt-dlp runs in child processes (local_align) take it at once."""
    st = _state()
    if not force and time.time() - st.get("checked", 0) < EVERY:
        return ""
    info = json.loads(_get(PYPI.format("yt-dlp")))
    latest = (info.get("info") or {}).get("version", "")
    st["checked"] = time.time()
    have = max((st.get("v", ""), installed()), key=_ver)
    if not latest or _ver(latest) <= _ver(have):
        _put_state(st)
        return ""
    # the JavaScript challenge scripts, pinned by yt-dlp's "default" extra
    pin = next((m.group(1) for r in (info.get("info") or {}).get("requires_dist") or []
                if (m := re.match(r"yt-dlp-ejs\s*==\s*([\w.]+)", r))), "")
    wheels = [_wheel("yt-dlp", latest)] + ([_wheel("yt-dlp-ejs", pin)] if pin else [])
    root = home()
    tmp = root / f".{latest}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    for _name, data in wheels:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                if n.startswith(("/", "..")) or "/../" in n or ".dist-info/" in n and n.endswith("RECORD"):
                    continue
                z.extract(n, tmp)
    final = root / latest
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    keep = {latest, st.get("v", "")} | {pathlib.Path(p).name for p in _used}
    for d in root.iterdir():
        if d.is_dir() and d.name not in keep and not d.name.startswith("deno-"):
            shutil.rmtree(d, ignore_errors=True)
    st["v"] = latest
    _put_state(st)
    try:
        import local_align as LA
        LA._ytdlp_cache.clear()          # the next child process runs the new copy
    except Exception:                                        # noqa: BLE001
        pass
    return latest
