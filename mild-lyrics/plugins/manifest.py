"""plugin.json: read, checked, and said in words."""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import re
import sys

from plugins import plugin_scene as PS

API_VERSION = 8        # 3: api.listener(); 4: api.renderer(); 5: api.overlay(); 6: api.player();

                       # 7: api.audio_source(); 8: api.audio_effect()
KINDS = ("bool", "choice", "num", "text", "secret", "action")

# Keys the menu knows a plugin's rows by: "plug.<id>" is its switch,
# "plug.<id>.<key>" one of its settings.
PREFIX = "plug."
HOST_KEYS = ("plugins_browse", "plugins_folder", "plugins_install",
             "plugins_submit")
ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
VERSION_RE = re.compile(r"[0-9A-Za-z.+-]{1,32}")
SITE_RE = re.compile(r"(\*\.)?([a-z0-9-]+\.)+[a-z]{2,63}")
PERMISSIONS = ("network", "player", "spotify", "listen", "folders", "media", "audio",
               "home_servers", "audio_effect")
HOME = "_home"             # a plugin's Home servers switch: "plug.<id>._home", values["_home"]

# Left out of a plugin's zip, whoever makes it.
PACK_SKIP_DIRS = {"__pycache__", ".git", "tests"}
PACK_SKIP_ENDS = (".pyc", ".pyo")
UNPACKED_MAX = 50 * 1024 * 1024
MAX_LINE = 4 * 1024 * 1024
RUNNER = pathlib.Path(__file__).resolve().parent.parent / "plugin_runner.py"

CONTROLS = ("PlayPause", "Next", "Previous", "seek", "volume", "open")

CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")


def _named_exe(role: str) -> str:
    """The interpreter named for `role` in Task Manager (procname.py), or this one."""
    try:
        import procname

        return procname.exe(role)
    except Exception:                                       # noqa: BLE001
        return sys.executable


def _log(*bits) -> None:
    print("[plugins]", *bits, file=sys.stderr, flush=True)


def _top_names(lib: pathlib.Path) -> list[str]:
    """The modules and packages a plugin's lib/ holds, by import name."""
    out = []

    for e in lib.iterdir():
        name = e.name.split(".")[0]

        if (name.isidentifier() and not name.startswith("_")
                and (e.is_dir() or e.suffix in (".py", ".so", ".pyd"))):
            out.append(name)

    return sorted(set(out))


def _hidden(lib: pathlib.Path) -> list[tuple[str, str]]:
    """(name, where) for each lib/ module an import would find elsewhere."""
    out = []

    for name in _top_names(lib):
        try:
            spec = importlib.util.find_spec(name)
        except (ImportError, ValueError):
            continue

        if spec is None:
            continue

        where = spec.origin if spec.origin not in (None, "built-in", "frozen") \
            else next(iter(spec.submodule_search_locations or []), spec.origin)

        try:
            ours = pathlib.Path(str(where)).resolve().is_relative_to(lib.resolve())
        except (OSError, ValueError):
            ours = False

        if not ours:
            out.append((name, str(where)))

    return out


def folder() -> pathlib.Path:
    return (hooks._ROOT or pathlib.Path(".")) / "plugins"


def data_folder() -> pathlib.Path:
    return (hooks._ROOT or pathlib.Path(".")) / "plugin-data"


def kernel_walls() -> bool:
    """Whether this system fences a plugin in at the kernel (Linux Landlock)."""
    import plugin_sandbox as SB

    return SB.landlock_abi() >= 1


# ---------------------------------------------------------------- manifests
def _check_permissions(m: dict, keys: set) -> None:
    perms = m.get("permissions") or {}

    if not isinstance(perms, dict):
        raise ValueError("permissions is not an object")

    for k in perms:
        if k not in PERMISSIONS:
            raise ValueError(f"permission {k!r} is not one of {', '.join(PERMISSIONS)}")

    sites = perms.get("network") or []

    if not isinstance(sites, list) or not all(
            isinstance(s, str) and SITE_RE.fullmatch(s) for s in sites):
        raise ValueError("network lists sites, like example.com or *.example.com")

    for k in ("player", "spotify", "listen", "media", "audio", "home_servers", "audio_effect"):
        if not isinstance(perms.get(k, False), bool):
            raise ValueError(f"permission {k} is true or false")

    folders = perms.get("folders") or []

    if not isinstance(folders, list):
        raise ValueError("folders is not a list")

    for f in folders:
        if not isinstance(f, dict) or f.get("access") not in ("read", "write"):
            raise ValueError("a folder needs access: read or write")

        base, _, rel = str(f.get("path") or "").partition(":")

        if base not in ("config", "home") or not rel or not _stays_inside(rel):
            raise ValueError("a folder's path is config:<folder> or home:<folder>")

        if "setting" in f and str(f["setting"]) not in keys:
            raise ValueError(f"a folder names setting {f['setting']!r}, which it lacks")

        if not _stays_inside(str(f.get("within") or "")):
            raise ValueError("a folder's within stays inside it")


def _stays_inside(rel: str) -> bool:
    """Whether `rel` names something under the folder it is joined to, on any system, and reads
    in the question before a plugin runs as what it is."""
    return ("\\" not in rel and ":" not in rel and rel.isprintable() and not rel.startswith("/")
            and ".." not in rel.split("/"))


def _read_manifest(d: pathlib.Path) -> dict:
    """plugin.json, checked. Raises ValueError saying what is wrong."""
    try:
        m = json.loads((d / "plugin.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError("no plugin.json") from None
    except (OSError, ValueError) as e:
        raise ValueError(f"plugin.json unreadable: {e}") from None

    if not isinstance(m, dict):
        raise ValueError("plugin.json is not an object")

    pid = str(m.get("id") or "")

    if not ID_RE.fullmatch(pid):
        raise ValueError(f"id {pid!r}: lower-case letters, digits, - and _")

    try:
        api = int(m.get("api", 1))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("api is not a number") from None

    if api > API_VERSION:
        raise ValueError(f"needs plugin API {api}; this app has "
                         f"{API_VERSION}. Update Mild Lyrics")

    rows = m.get("settings") or []

    if not isinstance(rows, list):
        raise ValueError("settings is not a list")

    keys = set()

    for s in rows:
        if not isinstance(s, dict):
            raise ValueError("a setting is not an object")

        if "heading" in s:
            continue

        key, kind = str(s.get("key") or ""), s.get("kind")

        if not ID_RE.fullmatch(key) or key in keys:
            raise ValueError(f"setting key {key!r} is bad or repeated")

        if kind not in KINDS:
            raise ValueError(f"setting {key}: kind {kind!r} is not one of "
                             f"{', '.join(KINDS)}")

        if kind == "choice" and not s.get("choices"):
            raise ValueError(f"setting {key}: a choice needs choices")

        if kind == "num" and not all(isinstance(s.get(k), (int, float)) for k in ("min", "max", "step")):
            raise ValueError(f"setting {key}: a num needs min, max and step")

        keys.add(key)

    _check_permissions(m, keys)
    PS.names(m)
    if not (d / "__init__.py").is_file():
        raise ValueError("no __init__.py")

    return m


def permissions(m: dict) -> dict:
    """A manifest's permissions, every key present."""
    p = m.get("permissions") or {}

    return {"network": sorted(p.get("network") or []),
            "player": bool(p.get("player")), "spotify": bool(p.get("spotify")),
            "listen": bool(p.get("listen")), "media": bool(p.get("media")),
            "audio": bool(p.get("audio")), "home_servers": bool(p.get("home_servers")),
            "audio_effect": bool(p.get("audio_effect")),
            "folders": list(p.get("folders") or [])}


def describe(m: dict) -> list[str]:
    """What a plugin may do, in words, for the question before it runs."""
    p = permissions(m)
    out = []

    if p["network"]:
        out.append("Connect to " + ", ".join(p["network"]) + " (and nowhere else)")

    if p["player"]:
        out.append("Control playback: play, pause, skip, seek, volume")

    if p["spotify"]:
        out.append("Run scripts inside Spotify's app, which can do anything your "
                   "Spotify account can")

    if p["listen"]:
        out.append("Accept connections from other apps on this computer")

    if p["media"]:
        out.append("Tell Mild Lyrics what another music player is playing, "
                   "and pass that player play, pause, skip and seek")

    if p["audio"]:
        out.append("Hand Mild Lyrics the audio to play for songs it streams, "
                   "from the sites or folders listed here")

    if p["audio_effect"]:
        out.append("Change the sound of the songs Mild Lyrics plays, as a stage of its "
                   "Stereo Enhancer, once you add it on the Sound page")

    if p["home_servers"]:
        out.append("Reach music servers on your home network (http too, any port), "
                   "but only while you switch on “Home servers” in its tab")

    first = {s.get("key"): str(s.get("default") or "").strip() for s in m.get("settings") or []
             if isinstance(s, dict)}

    for f in p["folders"]:
        where = f["path"].replace("config:", "your config folder/").replace(
            "home:", "~/")
        start = first.get(f.get("setting"), "")

        out.append(("Read and write " if f["access"] == "write" else "Read ") + where
                   + (f" (or the folder set in “{f['setting']}”" + (f", {start} until you change it" if start else "")
                      + ")" if f.get("setting") else ""))

    return out or ["Nothing beyond its own folder and settings"]


def walls_said() -> str:
    if kernel_walls():
        return ("It runs walled in by the system: it can't touch your other files, "
                "run programs or reach anything it doesn't list.")

    return ("This system can't wall plugins in. It runs in its own process behind "
            "checks that a plugin written to get past them could get past.")


def _spec(s: dict):
    kind = s["kind"]

    if kind == "choice":
        return [str(c) for c in s["choices"]]

    if kind == "num":
        lo, hi, step = s["min"], s["max"], s["step"]
        whole = all(isinstance(v, int) for v in (lo, hi, step))
        fmt = str(s.get("format") or "")

        return (lo, hi, step, fmt if _shows_number(fmt) else "{:.0f}" if whole else "{:.2f}")

    return None


def _shows_number(fmt: str) -> bool:
    """Whether a manifest's num format writes a number, and a short one: it is used at every paint."""
    if not fmt or len(fmt) > 40 or re.search(r"\d{3}", fmt):
        return False

    try:
        return fmt.format(1.0) != fmt and fmt.format(1) != fmt
    except (ValueError, IndexError, KeyError, AttributeError, TypeError):
        return False


def _fallback(s: dict):
    kind = s["kind"]

    if kind == "bool":
        return False

    if kind == "choice":
        return str(s["choices"][0])

    if kind == "num":
        return s["min"]

    return ""


def _clean(s: dict, v):
    """A stored or typed value as its setting allows, else its default."""
    kind = s["kind"]
    default = s.get("default", _fallback(s))

    try:
        if kind == "bool":
            return bool(v)

        if kind == "choice":
            return str(v) if str(v) in [str(c) for c in s["choices"]] else default

        if kind == "num":
            x = min(s["max"], max(s["min"], float(v)))

            return int(round(x)) if isinstance(s["step"], int) else x

        if kind in ("text", "secret"):
            return str(v if v is not None else "")
    except (TypeError, ValueError):
        return default

    return None


def _config_base() -> pathlib.Path:
    home = pathlib.Path.home()

    if sys.platform == "win32":
        return pathlib.Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")

    if sys.platform == "darwin":
        return home / "Library" / "Application Support"

    return pathlib.Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")


def grant_path(f: dict, values: dict) -> pathlib.Path:
    """Where a folder permission points, refusing anywhere too wide: the home
    or config folder themselves, anything above them, and Mild Lyrics' own."""
    if f.get("setting") and str(values.get(f["setting"]) or "").strip():
        p = pathlib.Path(str(values[f["setting"]]).strip()).expanduser() / str(
            f.get("within") or "")
    else:
        kind, _, rel = f["path"].partition(":")
        p = (_config_base() if kind == "config" else pathlib.Path.home()) / rel

    p = pathlib.Path(os.path.realpath(p))
    home, base = (pathlib.Path(os.path.realpath(x))
                  for x in (pathlib.Path.home(), _config_base()))
    mine = pathlib.Path(os.path.realpath(hooks._ROOT)) if hooks._ROOT else None

    if not p.is_absolute() or any(p == x or x.is_relative_to(p) for x in (home, base)):
        raise ValueError(f"{p} is too wide to hand a plugin")

    if mine is not None and (p.is_relative_to(mine) or mine.is_relative_to(p)):
        raise ValueError(f"{p} holds Mild Lyrics' own files")

    return p


def _owner(f: dict, values: dict) -> pathlib.Path:
    """The folder a permission's folder lives in (the other app's own): a
    write grant's folder is made only once that exists."""
    if f.get("setting") and str(values.get(f["setting"]) or "").strip():
        return pathlib.Path(str(values[f["setting"]]).strip()).expanduser()

    kind, _, rel = f["path"].partition(":")
    first = pathlib.PurePosixPath(rel).parts[0]

    return (_config_base() if kind == "config" else pathlib.Path.home()) / first


# Imported last: what is in there builds on this file.
from . import hooks  # noqa: E402
