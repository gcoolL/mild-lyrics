"""Plugin: one plugin's own process, spoken to in JSON lines."""

from __future__ import annotations

import collections
import itertools
import json
import math
import os
import pathlib
import queue
import socket
import subprocess
import sys
import threading
import time

from plugins import plugin_scene as PS
from system.private_file import write_private
from .hooks import _pool, _serials, _STAGES
from .manifest import (
    _clean, _fallback, _hidden, _log, _named_exe, _owner, _read_manifest, API_VERSION, CONTROLS,
    data_folder, grant_path, HOME, kernel_walls, MAX_LINE, permissions, RUNNER,
)
from .now_playing import player_spec
from .overlay_specs import overlay_spec, overlays
from .sound import audio_answer, SLOW


INBOX_MAX = 256             # messages held for the next tick; past that its process waits to say more


# ------------------------------------------------------------------ plugins
def _lines(pipe):
    """A process's lines, none over MAX_LINE: a longer one is skipped as it comes, never held whole."""
    skipping = False

    while True:
        raw = pipe.readline(MAX_LINE + 1)

        if not raw:
            return

        if not skipping and len(raw) <= MAX_LINE:
            yield raw

        skipping = not raw.endswith(b"\n")


def _folder_keys(perms: dict) -> set:
    """Its settings that say what folder it may open. Set by the plugin itself, one would be a
    grant nobody gave."""
    return {f["setting"] for f in perms["folders"] if f.get("setting")}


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
        self._lyrics_sent: tuple | None = None      # (tid, state, doc) last sent; the document itself, not its id()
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
                write_private(self._file, json.dumps(self.values, indent=2))    # a secret row is kept in here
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
        """Its permissions are the ones OK'd. A permission newer than the OK was not asked for
        then, so it counts as not given: a plugin that does not want it keeps its OK."""
        was = self.values.get("_granted")

        return isinstance(was, dict) and permissions({}) | was == permissions(self.manifest)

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

        self.error = self._lib_clash()

        if self.error:
            return

        try:
            walls = self.walls()
        except ValueError as e:
            self.error = str(e)

            return

        perms = permissions(self.manifest)
        data = self._file.parent

        (data / "tmp").mkdir(parents=True, exist_ok=True)

        env = self._environment(data / "tmp")

        self._admit(perms, walls, env)

        handed, keep = [], []                   # sockets for the plugin; their other ends, ours

        try:
            fx_theirs = self._sockets(perms, walls, handed, keep)
            proc = self._launch(perms, walls, env, handed, fx_theirs)
        except OSError as e:
            self.error = f"could not start: {e}"

            self._forget_proxy()
            for h in keep + ([self.fx_sock] if self.fx_sock is not None else []):
                h.close()

            self.fx_sock = None

            return
        finally:
            for h in handed:
                h.close()                       # the plugin's now, not ours

        self.proc = proc
        self._inbox = collections.deque()       # this process's own: an old one's
        self._wants, self._lyrics_sent = set(), None  # last words can't land here
        self._asks = {}                         # and its answers can't either
        self._out = queue.Queue(maxsize=256)
        self.running = True

        self._tail.clear()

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

    def _lib_clash(self) -> str:
        """What stops it when a module in its lib/ has the name of one of ours, else ""."""
        lib = self.dir / "lib"

        if not lib.is_dir():
            return ""

        app = pathlib.Path(__file__).resolve().parent.parent

        for name, where in _hidden(lib):
            if pathlib.Path(where).resolve().is_relative_to(app):
                return f"lib/{name} is hidden by Mild Lyrics' own {name}"

            _log(self.id, f"lib/{name} is not used: {where} is found first")

        return ""

    @staticmethod
    def _environment(tmp: pathlib.Path) -> dict:
        """Where things are, as names only: the walls decide what it may open."""
        env = {"TMPDIR": str(tmp), "TEMP": str(tmp), "TMP": str(tmp),
               "LANG": os.environ.get("LANG", "C.UTF-8"), "PYTHONIOENCODING": "utf-8"}

        for k in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA", "LOCALAPPDATA",
                  "SYSTEMROOT", "WINDIR", "LC_ALL", "PATH"):
            if k in os.environ:
                env[k] = os.environ[k]

        return env

    def _admit(self, perms: dict, walls: dict, env: dict) -> None:
        """A way out through the proxy, for one that asks for sites or home servers."""
        if not (perms["network"] or perms["home_servers"]):
            return

        from plugins import plugin_proxy as PX

        self._proxy = PX.admit(self.id, perms["network"],
                               lambda why: _log(self.id, "network refused:", why),
                               home=self.home_on)
        walls["proxy_port"] = PX.port()

        for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
            env[k] = self._proxy

    def _sockets(self, perms: dict, walls: dict, handed: list, keep: list):
        """Sockets it is handed rather than makes: a channel to ask for proxy connections through,
        from inside a network namespace of its own; a listener that other apps on this computer can
        reach; its audio effect's channel, whose other end is returned."""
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

        if not perms["audio_effect"]:           # the Stereo Enhancer's blocks, there and back
            return None

        self.fx_sock, fx_theirs = socket.socketpair()

        handed.append(fx_theirs)
        if os.name == "posix":
            walls["fx_fd"] = fx_theirs.fileno()

        return fx_theirs

    def _launch(self, perms: dict, walls: dict, env: dict, handed: list, fx_theirs):
        """Its process, told what it is and what it may do."""
        data = self._file.parent
        spec = {"id": self.id, "dir": str(self.dir), "data": str(data),
                "api_version": API_VERSION, "values": self.settings_values(),
                "perms": perms, "walls": walls, "kernel": kernel_walls(),
                "path": [str(RUNNER.parent)] + [p for p in sys.path if p]}
        flags = 0x08000000 if sys.platform == "win32" else 0     # CREATE_NO_WINDOW
        proc = subprocess.Popen(
            [_named_exe("plugins"), "-I", "-B", str(RUNNER)], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(data),
            env=env, close_fds=True, creationflags=flags,
            **({"pass_fds": [h.fileno() for h in handed]} if handed and os.name == "posix" else {}))

        try:
            if fx_theirs is not None and os.name != "posix":
                import base64                   # Windows: the socket shared with that process

                walls["fx_share"] = base64.b64encode(fx_theirs.share(proc.pid)).decode("ascii")

            proc.stdin.write((json.dumps(spec) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except OSError:
            proc.kill()                         # it would wait for its first line for ever
            proc.wait()
            raise

        return proc

    @staticmethod
    def _read(proc, inbox: collections.deque, asks: dict) -> None:
        for raw in _lines(proc.stdout):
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

                while len(inbox) >= INBOX_MAX and proc.poll() is None:
                    time.sleep(0.02)                    # it says more than the window can take in

                inbox.append(msg)

        inbox.append({"t": "exited"})

    def _read_err(self, proc) -> None:
        for raw in _lines(proc.stderr):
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
            from plugins import plugin_proxy as PX

            PX.forget(self._proxy)

            self._proxy = ""

    def stop(self) -> None:
        if not self.running:
            return

        self.running = False
        self.overlay = None
        overlay = sys.modules.get("plugins.plugin_overlay")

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
        for _ in range(len(self._inbox)):       # what is there now: one that never stops waits a tick
            if self.running:
                self._handle(self._inbox.popleft())

        if not self.running:
            return

        if "playback" in self._wants:
            self.send(t="playback", data=playback())

        if "lyrics" in self._wants and hooks._lyrics:
            try:
                lyr = hooks._lyrics()
            except Exception:                            # noqa: BLE001
                lyr = None

            now = None if lyr is None else (lyr.get("tid"), lyr.get("state"), lyr.get("doc"))
            was = self._lyrics_sent

            if (now is None) != (was is None) or now is not None and (
                    now[:2] != was[:2] or now[2] is not was[2] and (now[2] or was[2])):
                self._lyrics_sent = now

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
            key = str(msg.get("key"))

            if key in _folder_keys(perms):
                _log(self.id, f"tried to set {key[:60]}, which says what folder it may open: only the person sets it")
                return

            try:
                self.put(key, msg.get("value"))
            except KeyError:
                _log(self.id, "tried to set", key[:60])
        elif t == "reset":
            for k, s in self.settings.items():
                if s["kind"] != "action" and k not in _folder_keys(perms):
                    self.put(k, s.get("default", _fallback(s)))
        elif t == "toast":
            now = time.monotonic()

            if hooks._toast and now - self._toasted > 1.0:
                self._toasted = now

                hooks._toast(f"{self.name}: {str(msg.get('text'))[:300]}")
        elif t == "log":
            _log(self.id, str(msg.get("text"))[:4000])
        elif t == "want" and msg.get("what") in ("playback", "lyrics"):
            self._wants.add(msg["what"])
        elif t == "control":
            name = msg.get("name")

            if perms["player"] and name in CONTROLS and hooks._control:
                try:
                    hooks._control(name, msg.get("value"))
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

                if not hooks._spotify:
                    raise ConnectionError("Mild Lyrics has no Spotify page to ask")

                reply(ok=True, value=hooks._spotify(js))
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

        store = sys.modules.get("plugins.plugin_store")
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


# Imported last: what is in there builds on this file.
from . import hooks  # noqa: E402
