"""Plugins: folders under <config>/plugins/, each run in its own sandboxed
process and spoken to in JSON lines. Guide: docs/plugins/README.md."""

from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import importlib.util
import itertools
import io
import json
import math
import os
import pathlib
import queue
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

import plugin_scene as PS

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
RUNNER = pathlib.Path(__file__).resolve().parent / "plugin_runner.py"

_ROOT: pathlib.Path | None = None
_PLUGINS: dict[str, "Plugin"] = {}
_state = None              # () -> the playback dict, given by the window
_toast = None              # (text) -> None, given by the window
_control = None            # (name, value) -> None, given by the window
_spotify = None            # (expression) -> value, given by the window
_lyrics = None             # () -> the playing song's lyrics, given by the window
_notes: dict = {}          # drawer section name -> its plugin's "note"
_pool = concurrent.futures.ThreadPoolExecutor(max_workers=2,
                                              thread_name_prefix="plugin-spotify")
CONTROLS = ("PlayPause", "Next", "Previous", "seek", "volume", "open")
_serials = itertools.count(1)       # Plugin objects, for overlay cache keys
CORNERS = ("bottom-right", "bottom-left", "top-right", "top-left")
OVERLAY_MAX = 16 * 1024 * 1024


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
    return (_ROOT or pathlib.Path(".")) / "plugins"


def data_folder() -> pathlib.Path:
    return (_ROOT or pathlib.Path(".")) / "plugin-data"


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
    for f in perms.get("folders") or []:
        if not isinstance(f, dict) or f.get("access") not in ("read", "write"):
            raise ValueError("a folder needs access: read or write")
        if not re.fullmatch(r"(config|home):[^\0]+", str(f.get("path") or "")) \
                or ".." in pathlib.PurePosixPath(str(f["path"]).split(":", 1)[1]).parts:
            raise ValueError("a folder's path is config:<folder> or home:<folder>")
        if "setting" in f and f["setting"] not in keys:
            raise ValueError(f"a folder names setting {f['setting']!r}, which it lacks")
        if ".." in pathlib.PurePosixPath(str(f.get("within") or "")).parts:
            raise ValueError("a folder's within stays inside it")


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
    except (TypeError, ValueError):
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
        if kind == "num" and not all(k in s for k in ("min", "max", "step")):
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
    for f in p["folders"]:
        where = f["path"].replace("config:", "your config folder/").replace(
            "home:", "~/")
        out.append(("Read and write " if f["access"] == "write" else "Read ") + where
                   + (f" (or the folder set in “{f['setting']}”)" if f.get("setting")
                      else ""))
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
        fmt = str(s.get("format") or ("{:.0f}" if whole else "{:.2f}"))
        return (lo, hi, step, fmt)
    return None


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
    mine = pathlib.Path(os.path.realpath(_ROOT)) if _ROOT else None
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


# ------------------------------------------------------------------ plugins
class Plugin:
    def __init__(self, d: pathlib.Path, m: dict) -> None:
        self.dir, self.manifest = d, m
        self.id = m["id"]
        self.name = str(m.get("name") or self.id)
        self.version = str(m.get("version") or "")
        self.about = str(m.get("description") or "")
        self.settings = {s["key"]: s for s in m.get("settings") or []
                         if "heading" not in s}
        self.running = False
        self.error = ""
        self.stale = False                  # its files were replaced under it
        self.removed = False                # uninstalled; its rows stay till restart
        self.level = ""                     # "kernel" or "guards", once it said
        self.net = ""                       # "namespace", "ports" or "guards"
        self.status_text = ""
        self.overlay: dict | None = None    # what api.overlay() shows, checked
        self._overlay_epoch = 0
        self._serial = next(_serials)       # never reused, unlike id()
        self.renderers = PS.names(m)
        self.scenes: dict = {}              # renderer name -> api.renderer()'s scene
        self.player: dict | None = None     # what api.player() last said, checked
        self.audio = False                  # api.audio_source() is set (API 7)
        self.effect: dict | None = None     # api.audio_effect() is set: {"latency": s} (API 8)
        self.fx_sock = None                 # our end of its audio effect's channel
        self._asks: dict = {}               # audio asks waiting: id -> [Event, answer]
        self._ask_ids = itertools.count(1)
        self.proc = None
        self._lock = threading.Lock()
        self._inbox: collections.deque = collections.deque()
        self._out: queue.Queue | None = None
        self._wants: set = set()
        self._lyrics_key = None
        self._proxy = ""
        self._tail: collections.deque = collections.deque(maxlen=8)
        self._toasted = 0.0
        self._file = data_folder() / self.id / "settings.json"
        self.values = self._load()

    # -- stored values
    def _load(self) -> dict:
        try:
            got = json.loads(self._file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            got = {}
        if not isinstance(got, dict):
            got = {}
        out = {"on": got.get("on") is True}         # never the manifest's say
        for k in ("_granted", "_unguarded", HOME):
            if k in got:
                out[k] = got[k]
        for k, s in self.settings.items():
            if s["kind"] != "action":
                out[k] = _clean(s, got.get(k, s.get("default", _fallback(s))))
        return out

    def save(self) -> None:
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                tmp = self._file.with_suffix(".tmp")
                tmp.write_text(json.dumps(self.values, indent=2), encoding="utf-8")
                tmp.chmod(0o600)            # a secret row is kept in here
                tmp.replace(self._file)
        except OSError as e:
            _log(self.id, "could not save settings:", e)

    def settings_values(self) -> dict:
        return {k: v for k, v in self.values.items() if k in self.settings}

    def put(self, key: str, value) -> None:
        s = self.settings.get(key)
        if s is None or s["kind"] == "action":
            raise KeyError(key)
        value = _clean(s, value)
        if self.values.get(key) == value:
            return
        self.values[key] = value
        self.save()
        self.send(t="changed", key=key, value=value)

    # -- what it is allowed
    def home_on(self) -> bool:
        """Whether it may reach the home network now: it asks to, and the person's
        Home servers switch is on (off until they turn it on)."""
        return bool(permissions(self.manifest)["home_servers"] and self.values.get(HOME) is True)

    def granted(self) -> bool:
        return self.values.get("_granted") == permissions(self.manifest)

    def allowed(self) -> bool:
        """Its permissions allowed, and -- where the system can't wall it in --
        running without the walls allowed too."""
        return self.granted() and (kernel_walls() or bool(self.values.get("_unguarded")))

    def grant(self) -> None:
        self.values["_granted"] = permissions(self.manifest)
        if not kernel_walls():
            self.values["_unguarded"] = True
        self.save()

    def walls(self) -> dict:
        import plugin_sandbox as SB
        perms = permissions(self.manifest)
        data = self._file.parent
        read = SB.python_paths() + [str(RUNNER.parent), str(self.dir), "/dev/urandom"]
        write = [str(data), "/dev/null"]
        for f in perms["folders"]:
            p = grant_path(f, self.values)
            if f["access"] == "write" and not p.exists() and _owner(f, self.values).is_dir():
                p.mkdir(parents=True, exist_ok=True)    # a grant needs a folder to hold
            (write if f["access"] == "write" else read).append(str(p))
        return {"read": read, "write": write, "listen": perms["listen"],
                "proxy_port": 0, "bridge_fd": None, "listener_fd": None}

    # -- running
    def send(self, **msg) -> None:
        """To the plugin's process, without waiting: a backed-up plugin loses
        playback updates rather than holding the window up."""
        out = self._out
        if out is None or not self.running:
            return
        try:
            out.put_nowait(msg)
        except queue.Full:
            if msg.get("t") != "playback":
                _log(self.id, "is not keeping up; a message was dropped")

    def start(self) -> None:
        if self.running or self.stale or self.removed:
            return
        self.error, self.status_text, self.level = "", "", ""
        self.overlay = None
        self._overlay_epoch += 1
        self.scenes = {}
        self.player = None
        self.audio = False
        if not self.allowed():
            self.error = "needs your OK · switch it off and on"
            return
        lib = self.dir / "lib"
        if lib.is_dir():
            app = pathlib.Path(__file__).resolve().parent
            for name, where in _hidden(lib):
                if pathlib.Path(where).resolve().parent == app:
                    self.error = f"lib/{name} is hidden by Mild Lyrics' own {name}"
                    return
                _log(self.id, f"lib/{name} is not used: {where} is found first")
        try:
            walls = self.walls()
        except ValueError as e:
            self.error = str(e)
            return
        perms = permissions(self.manifest)
        data = self._file.parent
        (data / "tmp").mkdir(parents=True, exist_ok=True)
        # Where things are, as names only: the walls decide what it may open.
        env = {"TMPDIR": str(data / "tmp"), "TEMP": str(data / "tmp"),
               "TMP": str(data / "tmp"), "LANG": os.environ.get("LANG", "C.UTF-8"),
               "PYTHONIOENCODING": "utf-8"}
        for k in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA",
                  "SYSTEMROOT", "WINDIR", "LC_ALL", "PATH"):
            if k in os.environ:
                env[k] = os.environ[k]
        if perms["network"] or perms["home_servers"]:
            import plugin_proxy as PX
            self._proxy = PX.admit(self.id, perms["network"],
                                   lambda why: _log(self.id, "network refused:", why),
                                   home=self.home_on)
            walls["proxy_port"] = PX.port()
            for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
                env[k] = self._proxy
        # Sockets it is handed rather than makes: a channel to ask for proxy
        # connections through, from inside a network namespace of its own;
        # a listener, made here, that other apps on this computer can reach.
        handed, keep = [], []
        if os.name == "posix":
            if (perms["network"] or perms["home_servers"]) and kernel_walls():
                mine, theirs = socket.socketpair()
                walls["bridge_fd"] = theirs.fileno()
                handed.append(theirs)
                keep.append(mine)
            if perms["listen"]:
                lst = socket.create_server(("127.0.0.1", 0))
                walls["listener_fd"] = lst.fileno()
                handed.append(lst)
        fx_theirs = None
        if perms["audio_effect"]:               # the Stereo Enhancer's blocks, there and back
            self.fx_sock, fx_theirs = socket.socketpair()
            if os.name == "posix":
                walls["fx_fd"] = fx_theirs.fileno()
                handed.append(fx_theirs)
        spec = {"id": self.id, "dir": str(self.dir), "data": str(data),
                "api_version": API_VERSION, "values": self.settings_values(),
                "perms": perms, "walls": walls, "kernel": kernel_walls(),
                "path": [str(RUNNER.parent)] + [p for p in sys.path if p]}
        flags = 0x08000000 if sys.platform == "win32" else 0     # CREATE_NO_WINDOW
        try:
            self.proc = subprocess.Popen(
                [_named_exe("plugins"), "-I", "-B", str(RUNNER)], stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(data),
                env=env, close_fds=True, creationflags=flags,
                **({"pass_fds": [h.fileno() for h in handed]} if handed else {}))
            if fx_theirs is not None and os.name != "posix":
                import base64                   # Windows: the socket shared with that process
                walls["fx_share"] = base64.b64encode(fx_theirs.share(self.proc.pid)).decode("ascii")
                fx_theirs.close()
            self.proc.stdin.write((json.dumps(spec) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except OSError as e:
            self.error = f"could not start: {e}"
            self._forget_proxy()
            for h in handed + keep + [x for x in (fx_theirs, self.fx_sock) if x is not None]:
                h.close()
            self.fx_sock = None
            return
        finally:
            for h in handed:
                h.close()                       # the plugin's now, not ours
        self._inbox = collections.deque()       # this process's own: an old one's
        self._wants, self._lyrics_key = set(), None   # last words can't land here
        self._asks = {}                         # and its answers can't either
        self._out = queue.Queue(maxsize=256)
        self.running = True
        proc = self.proc
        threading.Thread(target=self._read, args=(proc, self._inbox, self._asks), daemon=True,
                         name=f"plugin-{self.id}-out").start()
        threading.Thread(target=self._read_err, args=(proc,), daemon=True,
                         name=f"plugin-{self.id}-err").start()
        threading.Thread(target=self._write, args=(proc, self._out), daemon=True,
                         name=f"plugin-{self.id}-in").start()
        for mine in keep:
            threading.Thread(target=self._bridge, args=(mine, walls["proxy_port"]),
                             daemon=True, name=f"plugin-{self.id}-bridge").start()
        _log(self.id, "started", self.version)

    @staticmethod
    def _read(proc, inbox: collections.deque, asks: dict) -> None:
        for raw in proc.stdout:
            if len(raw) > MAX_LINE:
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                continue
            if isinstance(msg, dict):
                if msg.get("t") == "audio_reply":
                    # answered here, not at the GUI thread's tick: a resolver
                    # thread is waiting on it
                    slot = asks.get(msg.get("id"))
                    if slot is not None:
                        slot[1] = msg.get("data")
                        slot[0].set()
                    continue
                if msg.get("t") == "player":
                    msg["_at"] = time.perf_counter()    # frame_clock.mono: heard, not handled
                inbox.append(msg)
        inbox.append({"t": "exited"})

    def _read_err(self, proc) -> None:
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()[:2000]
            if line:
                self._tail.append(line)
                _log(self.id, line)

    @staticmethod
    def _write(proc, out: queue.Queue) -> None:
        while True:
            msg = out.get()
            if msg is None:
                break
            try:
                proc.stdin.write((json.dumps(msg, default=str) + "\n").encode("utf-8"))
                proc.stdin.flush()
            except (OSError, ValueError):
                break
            if msg.get("t") == "stop":
                break
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass

    @staticmethod
    def _bridge(ctl: socket.socket, proxy_port: int) -> None:
        """Each "c" from the plugin: a fresh connection to the proxy, made
        here and handed over. The proxy still decides where it may go."""
        with ctl:
            while True:
                try:
                    if ctl.recv(1) != b"c":
                        return
                    with socket.create_connection(("127.0.0.1", proxy_port),
                                                  timeout=10) as up:
                        up.settimeout(None)
                        socket.send_fds(ctl, [b"k"], [up.fileno()])
                except OSError:
                    try:
                        ctl.sendall(b"e")
                    except OSError:
                        return

    def _forget_proxy(self) -> None:
        if self._proxy:
            import plugin_proxy as PX
            PX.forget(self._proxy)
            self._proxy = ""

    def stop(self) -> None:
        if not self.running:
            return
        self.running = False
        self.overlay = None
        overlay = sys.modules.get("plugin_overlay")
        if overlay is not None:
            overlay.sync(overlays())
        self.scenes = {}
        self.player = None
        self.audio = False
        self.effect = None
        sock, self.fx_sock = self.fx_sock, None
        if sock is not None:
            st = _STAGES.get(self.id)
            if st is not None:
                with st.lock:                   # never closed under a block on its way
                    sock.close()
            else:
                sock.close()
        for slot in list(self._asks.values()):
            slot[0].set()                       # nobody waits on a stopped plugin
        proc, out = self.proc, self._out
        self._out = None
        if out is not None:
            try:
                out.put_nowait({"t": "stop"})
            except queue.Full:
                out = None
        self._forget_proxy()

        def reap():
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        threading.Thread(target=reap, daemon=True).start()

    def fail(self, why: str) -> None:
        self.error = why.splitlines()[0][:200] if why else "failed"
        _log(self.id, "stopped:", self.error)
        self.stop()

    def tick(self, playback) -> None:
        """On the GUI thread: what the plugin asked for, then what it hears."""
        while self._inbox and self.running:
            self._handle(self._inbox.popleft())
        if not self.running:
            return
        if "playback" in self._wants:
            self.send(t="playback", data=playback())
        if "lyrics" in self._wants and _lyrics:
            try:
                lyr = _lyrics()
            except Exception:                            # noqa: BLE001
                lyr = None
            key = None if lyr is None else (lyr.get("tid"), lyr.get("state"),
                                            id(lyr.get("doc")))
            if key != self._lyrics_key:
                self._lyrics_key = key
                self.send(t="lyrics", data=lyr)

    def _handle(self, msg: dict) -> None:
        t = msg.get("t")
        perms = permissions(self.manifest)
        if t == "ready":
            self.level = str(msg.get("level"))
            self.net = str(msg.get("net") or "")
            if perms["network"] and self.level == "kernel" and self.net != "namespace":
                _log(self.id, "no network namespace here; the kernel limits it to "
                              "the proxy's port instead")
            if self.level != "kernel" and kernel_walls():
                self.fail("the system's walls could not be put up")
        elif t == "status":
            self.status_text = str(msg.get("text") or "")[:200]
        elif t == "set":
            try:
                self.put(str(msg.get("key")), msg.get("value"))
            except KeyError:
                _log(self.id, "tried to set", str(msg.get("key"))[:60])
        elif t == "reset":
            for k, s in self.settings.items():
                if s["kind"] != "action":
                    self.put(k, s.get("default", _fallback(s)))
        elif t == "toast":
            now = time.monotonic()
            if _toast and now - self._toasted > 1.0:
                self._toasted = now
                _toast(f"{self.name}: {str(msg.get('text'))[:300]}")
        elif t == "log":
            _log(self.id, str(msg.get("text"))[:4000])
        elif t == "want" and msg.get("what") in ("playback", "lyrics"):
            self._wants.add(msg["what"])
        elif t == "control":
            name = msg.get("name")
            if perms["player"] and name in CONTROLS and _control:
                try:
                    _control(name, msg.get("value"))
                except Exception as e:                   # noqa: BLE001
                    _log(self.id, f"control {name} raised: {e}")
        elif t == "spotify":
            self._spotify(msg, perms)
        elif t == "player":
            if not perms["media"]:
                return
            try:
                self.player = player_spec(self, msg.get("data"), msg.get("_at"))
            except (ValueError, TypeError, OverflowError) as e:
                self.player = None
                _log(self.id, "player refused:", e)
        elif t == "audio_source":
            self.audio = bool(perms["audio"] and msg.get("on"))
        elif t == "audio_effect":
            lat = msg.get("latency")
            ok = perms["audio_effect"] and msg.get("on") and self.fx_sock is not None
            self.effect = {"latency": max(0.0, min(1.0, float(lat)))
                           if isinstance(lat, (int, float)) and math.isfinite(lat) else 0.0} if ok else None
        elif t == "overlay":
            try:
                self.overlay = overlay_spec(self, msg.get("data"))
                if self.overlay is not None:
                    self.overlay["epoch"] = (self._serial, self._overlay_epoch)
            except (ValueError, TypeError, OSError, OverflowError) as e:
                self.overlay = None
                _log(self.id, "overlay refused:", e)
        elif t == "scene":
            name = msg.get("name")
            if name not in self.renderers:
                _log(self.id, "scene for a renderer plugin.json does not declare:",
                     str(name)[:40])
                return
            try:
                got = PS.check(msg.get("data"))
            except ValueError as e:
                _log(self.id, "scene refused:", e)
                return
            if got is None:
                self.scenes.pop(name, None)
            else:
                self.scenes[name] = got
        elif t == "failed":
            self.fail(str(msg.get("why") or "failed"))
        elif t == "exited":
            if self.running:
                tail = next((x for x in reversed(self._tail) if x.strip()), "")
                self.fail(f"its process ended{': ' + tail if tail else ''}")

    def _spotify(self, msg: dict, perms: dict) -> None:
        rid = msg.get("id")
        if not perms["spotify"]:
            self.send(t="reply", id=rid, ok=False, kind="script",
                      error="this plugin did not ask to run scripts in Spotify")
            return
        js = str(msg.get("js") or "")[:1_000_000]
        # A late reply belongs to this process, never the next enable. Request
        # IDs start over in each runner; self.send() would target the new queue.
        proc, out = self.proc, self._out

        def reply(**fields):
            if (out is None or not self.running or self.proc is not proc
                    or self._out is not out):
                return
            try:
                out.put_nowait(dict(t="reply", id=rid, **fields))
            except queue.Full:
                _log(self.id, "is not keeping up; a Spotify reply was dropped")

        def run():
            try:
                if not self.running or self.proc is not proc or self._out is not out:
                    return
                if not _spotify:
                    raise ConnectionError("Mild Lyrics has no Spotify page to ask")
                reply(ok=True, value=_spotify(js))
            except (ConnectionError, OSError) as e:
                reply(ok=False, kind="connection", error=str(e))
            except Exception as e:                       # noqa: BLE001
                reply(ok=False, kind="script", error=str(e))
        _pool.submit(run)

    def find_audio(self, track: dict, timeout: float):
        """Its api.audio_source()'s answer for `track`, checked (audio_answer);
        SLOW when it did not answer within `timeout`; None when it has none or
        answers wrong. Blocks: call it from a resolver thread, never the GUI's."""
        if not (self.running and self.audio and permissions(self.manifest)["audio"]):
            return None
        asks, out = self._asks, self._out
        if out is None:
            return None
        rid = next(self._ask_ids)
        slot = asks[rid] = [threading.Event(), None]
        try:
            try:
                out.put_nowait({"t": "audio", "id": rid, "track": track})
            except queue.Full:
                return SLOW                     # backed up: as good as no answer in time
            if not slot[0].wait(timeout):
                return SLOW
            if slot[1] is None:
                return None
            if not self.running or self._asks is not asks:
                return None                     # switched off (or off and on) meanwhile
            try:
                return audio_answer(self, slot[1])
            except (ValueError, TypeError, OverflowError, OSError) as e:
                _log(self.id, "audio refused:", e)
                return None
        finally:
            asks.pop(rid, None)

    def said(self) -> str:
        """What the switch's row reads beside on/off."""
        if self.removed:
            return "removed · restart Mild Lyrics"
        if self.stale:
            return "updated · restart Mild Lyrics"
        if self.error:
            return f"failed · {self.error}"
        store = sys.modules.get("plugin_store")
        new = store.update_for(self.id, self.version) if store else None
        more = f" · {new['version']} in Browse plugins" if new else ""
        if not self.values["on"]:
            return "off" + more
        if not self.running:
            return "on" + more
        text = self.status_text
        return (f"on · {text}" if text else "on") + more

    def reload(self) -> bool:
        """Take up new files in place. False when only a restart can: the menu
        was built from its old settings and name."""
        try:
            m = _read_manifest(self.dir)
        except ValueError:
            return False
        if (m.get("settings") != self.manifest.get("settings")
                or m.get("name") != self.manifest.get("name")):
            return False
        was = self.running
        self.stop()
        self.manifest, self.stale = m, False
        self.version = str(m.get("version") or "")
        self.about = str(m.get("description") or "")
        if was or self.values["on"]:
            self.start()
        return True


# ---------------------------------------------------------------- overlays
def _num(d: dict, key: str, lo: float, hi: float, default):
    v = d.get(key, default)
    if v is None:
        return default
    try:
        v = float(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{key} is not a number") from None
    if not math.isfinite(v):
        raise ValueError(f"{key} is not a number")
    return min(hi, max(lo, v))


def overlay_spec(p: Plugin, data) -> dict | None:
    """api.overlay()'s picture and how to show it, checked: None hides it.
    The picture is a file in the plugin's own folder (a path relative to it)
    or in its data folder; nowhere else."""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("not an object")
    raw = str(data.get("image") or "")
    if not raw:
        raise ValueError("no image")
    # No filesystem operations here: this runs on the GUI thread. In
    # particular never resolve an untrusted UNC/device path on Windows.
    if len(raw) > 2048 or "\0" in raw:
        raise ValueError("invalid image path")
    if os.name == "nt":
        win = pathlib.PureWindowsPath(raw)
        if raw.startswith(("\\", "/")) or (win.drive and not win.is_absolute()):
            raise ValueError("network, device and drive-relative paths are refused")
        for part in win.parts[1:] if win.drive else win.parts:
            if ":" in part or part.endswith((" ", ".")) or pathlib.PureWindowsPath(part).is_reserved():
                raise ValueError("invalid Windows image path")
    path = pathlib.Path(raw)
    if ".." in path.parts:
        raise ValueError("image path cannot contain ..")
    if not path.is_absolute():
        path = p.dir / path
    homes = [pathlib.Path(os.path.abspath(x)) for x in (p.dir, p._file.parent)]
    home = next((h for h in homes if path.is_relative_to(h)), None)
    if home is None:
        raise ValueError(f"{raw} is outside the plugin's folders")
    corner = str(data.get("corner") or CORNERS[0])
    if corner not in CORNERS:
        raise ValueError(f"corner is one of {', '.join(CORNERS)}")
    motion = data.get("motion", "stationary")
    if motion not in ("stationary", "dvd"):
        raise ValueError("motion is stationary or dvd")
    frames = data.get("frames")
    if frames is not None:
        if (not isinstance(frames, list) or len(frames) > 4096
                or not all(isinstance(i, int) and 0 <= i < 4096 for i in frames)):
            raise ValueError("frames lists frame numbers")
    beats = _num(data, "beats", 0.0, 64.0, 0.0)
    return {"image": str(path), "root": str(home),
            "size": _num(data, "size", 8.0, 2048.0, 96.0),
            "margin": _num(data, "margin", 0.0, 1000.0, 16.0),
            "corner": corner, "frames": frames,
            "motion": motion, "speed": _num(data, "speed", 5.0, 600.0, 90.0),
            "beats": beats if beats >= 0.25 else None,
            "bpm": _num(data, "bpm", 30.0, 300.0, None),
            "fallback_bpm": _num(data, "fallback_bpm", 30.0, 300.0, None),
            "offset": _num(data, "offset", -64.0, 64.0, 0.0),
            "opacity": _num(data, "opacity", 0.0, 1.0, 1.0),
            "mirror": bool(data.get("mirror")),
            "pixelated": bool(data.get("pixelated"))}


PLAYER_STALE = 5.0          # seconds without a word before a plugin's player is gone
PLAYER_TEXT = ("title", "artist", "album", "album_artist")
PLAYER_QUEUE = 100          # songs after the playing one a reading may carry


def _uri(raw, look: bool = True) -> str:
    """An http(s) or file address, or a local file's path as one; else ''.
    `look=False` skips checking the file is there (a queue's many rows)."""
    raw = str(raw or "").strip()[:2000]
    if re.match(r"(https?|file)://", raw, re.I):
        return raw
    try:
        path = pathlib.Path(raw)
        return path.as_uri() if raw and path.is_absolute() and (not look or path.is_file()) else ""
    except (OSError, ValueError):
        return ""


PLAYER_ART: pathlib.Path | None = None     # players' cover files, kept by content (the window sets it)
_kept_art: dict = {}


def _keep_art(uri: str) -> str:
    """A player's local cover file, copied under its content's hash. MusicBee hands over a temp
    file it rewrites for each song: one address for many covers, so caches keyed by it showed
    the first picture, and the play log's rows pointed at the newest (2026-12-02)."""
    if PLAYER_ART is None or not uri.startswith("file:"):
        return uri
    try:
        import urllib.parse, urllib.request
        path = pathlib.Path(urllib.request.url2pathname(urllib.parse.urlparse(uri).path))
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
        if key in _kept_art:
            return _kept_art[key]
        if not 0 < st.st_size <= 32 << 20:
            return uri
        raw = path.read_bytes()
        out = PLAYER_ART / (hashlib.sha1(raw).hexdigest() + (path.suffix.lower() or ".jpg"))
        if not out.exists():
            PLAYER_ART.mkdir(parents=True, exist_ok=True)
            part = out.with_name(out.name + ".part")
            part.write_bytes(raw)
            part.replace(out)
    except (OSError, ValueError):
        return uri
    if len(_kept_art) > 256:
        _kept_art.clear()
    _kept_art[key] = out.as_uri()
    return _kept_art[key]


def player_spec(p: Plugin, data, at) -> dict | None:
    """api.player()'s reading, checked; None takes the player away (API 6)."""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("a player reading is an object")
    out = {k: str(data.get(k) or "")[:500] for k in PLAYER_TEXT}
    if not out["title"]:
        return None
    out["app"] = str(data.get("app") or p.name)[:40]
    out["length"] = _num(data, "length", 0.0, 86400.0, 0.0)
    out["pos"] = _num(data, "pos", 0.0, 86400.0, 0.0)
    out["playing"] = bool(data.get("playing"))
    vol = data.get("volume")
    out["volume"] = None if vol is None else _num(data, "volume", 0.0, 1.0, None)
    out["art"], out["url"] = _keep_art(_uri(data.get("art"))), _uri(data.get("url"))
    out["path"], out["mt"] = "", 0.0          # the song's own file, for Identify songs
    if out["url"].startswith("file:"):
        try:
            import urllib.parse, urllib.request
            path = pathlib.Path(urllib.request.url2pathname(urllib.parse.urlparse(out["url"]).path))
            out["path"], out["mt"] = str(path), path.stat().st_mtime
        except (OSError, ValueError):
            out["path"] = ""
    out["identify"] = bool(data.get("identify"))
    out["queue"] = _queue(data.get("queue"))
    out["at"] = float(at) if at is not None else time.perf_counter()
    return out


def _queue(raw) -> tuple | None:
    """A reading's "queue": the songs after this one, in play order, as a
    tuple of {title, artist, album, length, url, art}; None when the plugin
    does not say (its player's queue is unknown), () when nothing follows."""
    if raw is None:
        return None
    if not isinstance(raw, list):
        raise ValueError("a player's queue is a list")
    out = []
    for it in raw[:PLAYER_QUEUE]:
        if not isinstance(it, dict):
            continue
        row = {k: str(it.get(k) or "")[:500] for k in ("title", "artist", "album")}
        if not row["title"]:
            continue
        row["length"] = _num(it, "length", 0.0, 86400.0, 0.0)
        row["url"], row["art"] = _uri(it.get("url"), look=False), _uri(it.get("art"), look=False)
        out.append(row)
    return tuple(out)


def players() -> dict[str, dict]:
    """Every running plugin's player still speaking: "plugin:<id>" -> reading."""
    now = time.perf_counter()
    out = {f"plugin:{p.id}": p.player for p in list(_PLUGINS.values())
           if p.running and p.player and now - p.player["at"] < PLAYER_STALE}
    for who, (read, _cmd) in list(VIRTUAL.items()):
        try:
            got = read()
        except Exception:                                   # noqa: BLE001
            got = None
        if got:
            out[who] = got
    return out


# Players that are not plugins but are read and driven the same way: who -> (reading(),
# command(name, value)). connect.py's "plugin:connect", the paired device that plays.
VIRTUAL: dict[str, tuple] = {}


def player_command(who: str, name: str, value=None) -> None:
    """Pass the window's PlayPause/Next/Previous/seek/volume to a plugin's player."""
    if who in VIRTUAL:
        VIRTUAL[who][1](name, value)
        return
    p = _PLUGINS.get(str(who).partition("plugin:")[2])
    if p is None or not p.running or not p.player:
        raise RuntimeError(f"{who} is not playing")
    p.send(t="command", name=str(name), value=value)


# ------------------------------------------------------------ audio sources
AUDIO_URL_MAX = 8000
AUDIO_KEEP = 3600.0         # how long an answer's link is used when it gives no `expires`
AUDIO_KEEP_MAX = 7 * 86400.0
SLOW = "slow"               # Plugin.find_audio: no answer in time (asked again next time, unlike None)


def _audio_file(p: Plugin, raw: str) -> str:
    """A local file an audio answer names, as a file:// address: only inside
    the plugin's own folders or a folder it was granted."""
    import urllib.parse
    import urllib.request
    if raw.lower().startswith("file:"):
        parts = urllib.parse.urlsplit(raw)
        if parts.netloc not in ("", "localhost"):
            raise ValueError("a file:// address on another computer is refused")
        raw = urllib.request.url2pathname(parts.path)
    if os.name == "nt":
        # never resolve a UNC or device path a plugin names: opening one can
        # reach out over the network
        win = pathlib.PureWindowsPath(raw)
        if raw.startswith(("\\", "/")) or not win.drive or not win.is_absolute():
            raise ValueError("network, device and relative paths are refused")
    path = pathlib.Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("a file is given by its absolute path")
    real = pathlib.Path(os.path.realpath(path))
    homes = [p.dir, p._file.parent]
    for f in permissions(p.manifest)["folders"]:
        try:
            homes.append(grant_path(f, p.values))
        except ValueError:
            pass
    if not any(real.is_relative_to(pathlib.Path(os.path.realpath(h))) for h in homes):
        raise ValueError(f"{raw} is outside the folders it may read")
    if not real.is_file():
        raise ValueError(f"{raw} is not a file")
    return real.as_uri()


def audio_answer(p: Plugin, data) -> dict | None:
    """api.audio_source()'s answer, checked: {"url", "len", "expires",
    "source"}, or None for no answer. An https link must be on a site its
    network permission lists; a file, in a folder it may read. Runs off the
    GUI thread (it looks at the disk)."""
    if data is None:
        return None
    if not isinstance(data, dict):
        raise ValueError("an audio answer is an object, or None")
    raw = str(data.get("url") or "").strip()
    if not raw:
        return None
    if len(raw) > AUDIO_URL_MAX or any(c in raw for c in "\0\r\n"):
        raise ValueError("an unreadable url")
    if raw.lower().startswith(("https://", "http://")):
        import urllib.parse
        import plugin_proxy as PX
        parts = urllib.parse.urlsplit(raw)
        # no user@ and no backslashes: one host, however the player reads it
        try:
            port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        except ValueError:
            raise ValueError("an unreadable port") from None
        if "@" in parts.netloc or "\\" in raw or not parts.hostname:
            raise ValueError("a link names its site plainly")
        listed = parts.scheme.lower() == "https" and port == 443 \
            and PX.allowed(parts.hostname, permissions(p.manifest)["network"])
        if not listed:
            if not p.home_on():
                raise ValueError(f"{parts.hostname} is not a site its network permission lists"
                                 + (" (Home servers is off)" if permissions(p.manifest)["home_servers"] else ""))
            if not PX.home_only(parts.hostname, port):
                raise ValueError(f"{parts.hostname} is not on the home network")
        url = raw
    elif re.match(r"[a-z][a-z0-9+.-]*:", raw, re.I) and not re.match(r"(file:|[a-z]:[\\/])", raw, re.I):
        raise ValueError("a link is https:// (http:// on a home server), or a local file")
    else:
        url = _audio_file(p, raw)
    now = time.time()
    expires = _num(data, "expires", 0.0, 1e11, 0.0) or now + AUDIO_KEEP
    return {"url": url, "len": _num(data, "length", 0.0, 86400.0, 0.0),
            "expires": min(expires, now + AUDIO_KEEP_MAX), "source": f"plugin:{p.id}"}


def audio_sources() -> list[str]:
    """The running plugins that offer audio, as "plugin:<id>", in load order."""
    return [f"plugin:{p.id}" for p in list(_PLUGINS.values())
            if p.running and p.audio and permissions(p.manifest)["audio"]]


def find_audio(track: dict, timeout: float, passed=lambda: False) -> tuple[dict | None, tuple]:
    """(the first audio a running plugin offers for `track`, or None; the
    sources that did not answer within `timeout`, as "plugin:<id>"). Asked in
    load order, each given `timeout` seconds; `passed()` true stops the asking:
    the song was skipped past. Blocks; never on the GUI thread."""
    slow = []
    for p in list(_PLUGINS.values()):
        if passed():
            break
        got = p.find_audio(track, timeout)
        if got is SLOW:
            _log(p.id, f"audio: no answer within {timeout:g}s")
            slow.append(f"plugin:{p.id}")
        elif got:
            return got, tuple(slow)
    return None, tuple(slow)


def overlays() -> list[dict]:
    """What the running plugins show over the lyrics, in load order."""
    return [p.overlay for p in _PLUGINS.values() if p.running and p.overlay]


# --------------------------------------------------------------- discovery
def load(root: pathlib.Path, state=None, toast=None) -> None:
    """Find the installed plugins. Nothing runs here: that waits for
    start_all(), and for a switched-off plugin, for its switch."""
    global _ROOT, _state, _toast
    _ROOT, _state, _toast = pathlib.Path(root), state, toast
    _PLUGINS.clear()
    try:
        dirs = sorted(p for p in folder().iterdir() if p.is_dir())
    except OSError:
        return
    for d in dirs:
        if d.name.startswith((".", "_")):
            continue
        try:
            m = _read_manifest(d)
        except ValueError as e:
            _log(f"skipped {d.name}: {e}")
            continue
        if m["id"] in _PLUGINS:
            _log(f"skipped {d.name}: id {m['id']} is already {_PLUGINS[m['id']].dir.name}")
            continue
        _PLUGINS[m["id"]] = Plugin(d, m)


def attach(state, toast, control=None, spotify=None, lyrics=None) -> None:
    """The window's playback reader, toaster, player controls, Spotify page
    and lyrics, once it has them."""
    global _state, _toast, _control, _spotify, _lyrics
    _state, _toast, _control, _spotify, _lyrics = (state, toast, control,
                                                   spotify, lyrics)


def plugins() -> list[Plugin]:
    return list(_PLUGINS.values())


# ---------------------------------------------------------------- audio effects (API 8)
class _Stage:
    """One plugin's api.audio_effect() as a stage of the Stereo Enhancer's chain (enhancer.
    STAGE_SOURCE), run on the player's writer thread. A block goes to the plugin over its
    socket and must come back within DEADLINE of the block's own time; else it passes by
    untouched (counted in missed), and nothing more is sent until the late answer is in."""
    DEADLINE = 0.5
    HEAD = struct.Struct("<IIII")       # sequence, frames, rate, flags (1: reset)

    def __init__(self, pid: str) -> None:
        self.id = pid
        self.lock = threading.Lock()
        self.seq = 0
        self.waiting: int | None = None # a sequence sent and not yet answered
        self.buf = bytearray()
        self.flags = 1
        self.missed = 0
        self.done = 0

    def _plugin(self):
        p = _PLUGINS.get(self.id)
        return p if p is not None and p.running and p.effect is not None and p.fx_sock is not None else None

    def live(self) -> bool:
        return self._plugin() is not None

    @property
    def latency_s(self) -> float:
        p = self._plugin()
        return float(p.effect["latency"]) if p is not None else 0.0

    def reset(self) -> None:
        self.flags = 1

    def _answer(self, sock, until: float) -> tuple | None:
        """(sequence, data) of the next answer, read by `until`; None when not all in by then."""
        while True:
            if len(self.buf) >= self.HEAD.size:
                seq, frames, _r, _f = self.HEAD.unpack_from(self.buf)
                need = self.HEAD.size + frames * 8
                if len(self.buf) >= need:
                    data = bytes(self.buf[self.HEAD.size:need])
                    del self.buf[:need]
                    return seq, data
            sock.settimeout(max(0.0, until - time.monotonic()))   # past it: one look, not blocking
            try:
                got = sock.recv(1 << 16)
            except (socket.timeout, BlockingIOError, InterruptedError):
                return None
            if not got:
                raise OSError("the plugin closed its audio channel")
            self.buf += got

    def __call__(self, x):
        import numpy as np
        p = self._plugin()
        if p is None:
            return None
        n, rate = len(x), 48000
        with self.lock:
            sock = p.fx_sock
            if sock is None:
                return None
            try:
                if self.waiting is not None:            # a late one: in now, or still passed by
                    got = self._answer(sock, time.monotonic())
                    if got is None:
                        self.missed += 1
                        return None
                    self.waiting = None
                rate = int(getattr(self, "rate", rate))
                self.seq = (self.seq + 1) & 0xFFFFFFFF
                sock.settimeout(0.05)
                sock.sendall(self.HEAD.pack(self.seq, n, rate, self.flags)
                             + np.ascontiguousarray(x, np.float32).tobytes())
                self.flags = 0
                got = self._answer(sock, time.monotonic() + max(0.002, n / rate * self.DEADLINE))
                if got is None:
                    self.waiting, self.missed = self.seq, self.missed + 1
                    return None
                seq, data = got
                if seq != self.seq or len(data) != n * 8:
                    return None
                self.done += 1
                return np.frombuffer(data, np.float32).reshape(n, 2)
            except OSError:
                self.missed += 1
                return None


_STAGES: dict[str, _Stage] = {}


def effect_stages(ids: list, rate: int) -> list:
    """The Stereo Enhancer's plugin stages for `ids`, in order (enhancer.STAGE_SOURCE). One stage
    per plugin, kept: a plugin started later is taken up by the stage already in the chain."""
    out = []
    for pid in ids:
        st = _STAGES.get(pid)
        if st is None:
            st = _STAGES[pid] = _Stage(pid)
        st.rate = rate
        out.append(st)
    return out


def effects() -> list[tuple[str, str, bool]]:
    """(id, name, running with an effect) of every installed plugin that may be one."""
    return [(p.id, p.name, p.running and p.effect is not None) for p in _PLUGINS.values()
            if permissions(p.manifest)["audio_effect"]]


def effect_stats(pid: str) -> tuple[int, int]:
    """(blocks done, blocks passed by) of a plugin's stage."""
    st = _STAGES.get(pid)
    return (st.done, st.missed) if st is not None else (0, 0)


def _hook_enhancer() -> None:
    try:
        import enhancer
        enhancer.STAGE_SOURCE[0] = effect_stages
    except Exception:                                       # noqa: BLE001
        pass


_hook_enhancer()


def renderers() -> list[str]:
    """Every installed plugin's renderer names, on or off, in load order."""
    return [n for p in _PLUGINS.values() for n in p.renderers]


def scene(name: str) -> dict | None:
    """The scene a running plugin last handed renderer `name`, or None."""
    for p in _PLUGINS.values():
        if p.running and name in p.renderers:
            return p.scenes.get(name)
    return None


def start_all() -> None:
    for p in _PLUGINS.values():
        if p.values["on"]:
            p.start()


def stop_all() -> None:
    for p in _PLUGINS.values():
        p.stop()


def tick() -> None:
    cache: list = []

    def playback():
        if not cache:
            try:
                cache.append(_state() if _state else {})
            except Exception as e:                       # noqa: BLE001
                _log("reading playback raised:", e)
                cache.append({})
        return cache[0]

    for p in _PLUGINS.values():
        if p.running:
            p.tick(playback)
    # Also prune resources when the lyrics view is hidden or not painting.
    overlay = sys.modules.get("plugin_overlay")
    if overlay is not None:
        overlay.sync(overlays())


# -------------------------------------------------------------------- menu
def _section_name(p: Plugin, taken: set) -> str:
    name = p.name if p.name not in taken else f"{p.name} (plugin)"
    taken.add(name)
    return name


def menu_sections(taken: set) -> tuple[list, dict]:
    """(MENU_SECTIONS entries, DRAWER_ORDER entries): a Plugins tab with the
    folder and installer, then one tab per plugin -- its switch and then its
    settings in plugin.json's order, headings included."""
    sections = [("Plugins", [
        ("Browse plugins", "plugins_browse", "action", None),
        ("Plugins folder", "plugins_folder", "action", None),
        ("Install a plugin", "plugins_install", "action", None),
        ("Submit a plugin", "plugins_submit", "action", None),
    ])]
    order = {}
    _notes.clear()
    for p in _PLUGINS.values():
        name = _section_name(p, taken)
        if p.manifest.get("note"):
            _notes[name] = str(p.manifest["note"])
        rows = [(p.name, PREFIX + p.id, "bool", None)]
        keys = [PREFIX + p.id]
        if permissions(p.manifest)["home_servers"]:
            rows.append(("Home servers", f"{PREFIX}{p.id}.{HOME}", "bool", None))
            keys.append(f"{PREFIX}{p.id}.{HOME}")
        for s in p.manifest.get("settings") or []:
            if "heading" in s:
                keys.append(("h", str(s["heading"])))
                continue
            key = f"{PREFIX}{p.id}.{s['key']}"
            rows.append((str(s.get("label") or s["key"]), key, s["kind"],
                         _spec(s)))
            keys.append(key)
        sections.append((name, rows))
        order[name] = keys
    return sections, order


def note(section: str) -> str:
    """The line under a plugin's tab title, from its plugin.json."""
    return _notes.get(section, "")


def owns(key) -> bool:
    return isinstance(key, str) and (key.startswith(PREFIX) or key in HOST_KEYS)


def _split(key: str) -> tuple[Plugin | None, str | None]:
    rest = key[len(PREFIX):]
    pid, _, sub = rest.partition(".")
    return _PLUGINS.get(pid), (sub or None)


def text_keys() -> dict:
    """{menu key: hint} for every text and secret row, for the text box."""
    out = {}
    for p in _PLUGINS.values():
        for k, s in p.settings.items():
            if s["kind"] in ("text", "secret"):
                out[f"{PREFIX}{p.id}.{k}"] = str(
                    s.get("hint") or f"{p.name}: {s.get('label') or k}")
    return out


def value(key: str):
    if key in HOST_KEYS:
        return None
    p, sub = _split(key)
    if p is None:
        return None
    if sub is None:
        return p.values["on"] and not p.error
    if sub == HOME:
        return p.home_on()
    s = p.settings.get(sub)
    return None if s is None or s["kind"] == "action" else p.values.get(sub)


def change(key: str, value) -> None:
    p, sub = _split(key)
    if p is None:
        return
    if sub is None:
        on = bool(value)
        p.values["on"] = on
        p.save()
        if on and (p.stale or p.removed):
            if _toast:
                _toast(f"{p.name} was {'removed' if p.removed else 'updated'}"
                       " · restart Mild Lyrics")
        elif on and not p.allowed():
            p.values["on"] = False
            p.save()

            def ok(_d=None):
                p.grant()
                change(key, True)
            import plugin_store as ST
            ST.ask({"title": f"Let {p.name} run?",
                    "body": [f"{p.name} {p.version} asks to:"]
                    + [f"• {line}" for line in describe(p.manifest)] + [walls_said()],
                    "yes": "Allow", "default_no": True, "ok": ok})
        elif on:
            p.error = ""
            p.start()
            if p.error and _toast:
                _toast(f"{p.name} failed: {p.error}")
        else:
            p.error = ""
            p.stop()
        return
    if sub == HOME:
        if permissions(p.manifest)["home_servers"]:
            p.values[HOME] = bool(value)        # the proxy and audio_answer ask at each use
            p.save()
        return
    if sub in p.settings:
        p.put(sub, value)


def said(key: str) -> str | None:
    """What the Plugins rows and a plugin's switch read beside their labels;
    None for a plugin's own settings, which read as any row of their kind."""
    if key == "plugins_folder":
        n = len(_PLUGINS)
        return f"{n} installed" if n else "none installed"
    if key == "plugins_install":
        return "folder or .zip"
    if key == "plugins_browse":
        import plugin_store
        return plugin_store.said()
    if key == "plugins_submit":
        return "for the marketplace"
    p, sub = _split(key)
    if p is None:
        return ""
    return p.said() if sub is None else None


def verb(key: str) -> str:
    if key == "plugins_folder":
        return "Open"
    if key == "plugins_install":
        return "Install…"
    if key == "plugins_browse":
        return "Browse…"
    if key == "plugins_submit":
        return "Submit…"
    p, sub = _split(key)
    s = p.settings.get(sub) if p is not None and sub else None
    return str((s or {}).get("verb") or "Run")


def run(key: str) -> None:
    """An action row was pressed."""
    if key == "plugins_folder":
        open_folder()
        return
    if key == "plugins_install":
        pick_and_install()
        return
    if key == "plugins_browse":
        import plugin_store
        plugin_store.browse()
        return
    if key == "plugins_submit":
        import plugin_store
        plugin_store.pick_and_submit()
        return
    p, sub = _split(key)
    if p is None or sub is None:
        return
    if not p.running:
        if _toast:
            _toast(f"{p.name}: switch it on first")
        return
    p.send(t="action", key=sub)


# ---------------------------------------------------------------- installs
def open_folder() -> None:
    from PyQt6.QtCore import QUrl
    from PyQt6.QtGui import QDesktopServices
    folder().mkdir(parents=True, exist_ok=True)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder())))


def pick_and_install() -> None:
    import plugin_store as ST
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
        if _toast:
            _toast(f"installed into {where.name} · restart Mild Lyrics to see it")
    confirm(m, go)


def confirm(m: dict, then) -> None:
    """What it may do, asked before it is installed; then() on yes. A yes
    allows those permissions (install(..., grant=True) keeps the answer)."""
    import plugin_store as ST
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
    with zipfile.ZipFile(path) as z:
        for n in z.namelist():
            t = pathlib.PurePosixPath(n)
            if t.is_absolute() or ".." in t.parts:
                raise ValueError(f"the zip holds a path outside itself: {n}")
        if sum(i.file_size for i in z.infolist()) > UNPACKED_MAX:
            raise ValueError("the zip unpacks to more than 50 MB")
        z.extractall(into)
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
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(got, indent=2), encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(f)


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
