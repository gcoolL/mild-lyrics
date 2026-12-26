"""The plugin marketplace: the listing on Mild Lyrics' Worker, installs, and
submissions for review. The guide for authors is docs/plugins/README.md.

The listing and zips are written by tools/publish_plugin.py. A
zip is installed only if its size and sha256 are the listing's.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import sys
import tempfile
import threading
import pathlib
import urllib.error
import urllib.request

import plugins as PL
from online.discord_presence import ART_HOST

HOST = ART_HOST
NOT_ALLOWED = "Mild Lyrics' server is switched off"
TIMEOUT = 15
MAX_INDEX = 1_000_000
MAX_ZIP = 25 * 1024 * 1024          # a KV value's own limit
UA = {"User-Agent": "Mild Lyrics"}
SUBMIT_MAX = 5 * 1024 * 1024         # the Worker's own limit
GUIDE = "https://github.com/gcoolL/mild-lyrics/blob/main/docs/plugins/README.md"
# Under both lists of plugins.
FOOTNOTE = ("Every plugin here was reviewed, and only gets the access shown before you install it. "
            "The server counts one download per person a day, and does not keep who.")
# Names that usually hold somebody's keys or settings, asked about first.
PRIVATE = (".env", "*.key", "*.pem", "*secret*", "*token*", "*credential*",
           "settings.json", "config.json", "*.sqlite", "*.db")

_index: dict | None = None          # id -> listing entry, once fetched
_error = ""                         # why the last look failed
_busy = threading.Lock()
_fresh: set = set()                 # ids installed this run, not yet loaded
_dialog = None                      # the open Browse window, held
_sending = None                     # the submit relay while one is sent
_window = None                      # the drawer's Plugins tab (market_tab)


def _log(*bits) -> None:
    print("[plugin store]", *bits, file=sys.stderr, flush=True)


# ------------------------------------------------------------------ listing
def version_key(v: str) -> tuple:
    """Dotted numbers first; a release sorts after its own pre-releases."""
    m = re.match(r"(\d+(?:\.\d+)*)(.*)", v)

    if not m:
        return ((), 0, v)

    return (tuple(int(x) for x in m.group(1).split(".")), m.group(2) == "",
            m.group(2))


def _entry_ok(e) -> bool:
    if not isinstance(e, dict):
        return False

    pid, ver = str(e.get("id") or ""), str(e.get("version") or "")

    return bool(PL.ID_RE.fullmatch(pid) and PL.VERSION_RE.fullmatch(ver)
                and e.get("zip") == f"plugins/{pid}/{ver}.zip"
                and isinstance(e.get("size"), int) and 0 < e["size"] <= MAX_ZIP
                and re.fullmatch(r"[0-9a-f]{64}", str(e.get("sha256") or ""))
                and isinstance(e.get("name"), str) and isinstance(e.get("permissions") or {}, dict)
                and all(isinstance(e.get(k) or "", str) for k in ("description", "author", "homepage", "published"))
                and all(isinstance(e.get(k, 0), int) for k in ("api", "downloads")))


def fetch_index() -> dict:
    """The listing, {id: entry}; {} when nothing is published. Blocking."""
    req = urllib.request.Request(f"{HOST}/plugins/index.json", headers=UA)

    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            got = json.loads(r.read(MAX_INDEX))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return {}

        raise

    out = {}

    for e in (got.get("plugins") if isinstance(got, dict) else None) or []:
        if _entry_ok(e):
            out[e["id"]] = e
        else:
            _log("skipped a malformed listing entry:", str(e)[:120])

    return out


def allowed() -> bool:
    """Whether our own server may be used; the player's window puts its answer here (AskingFirst)."""
    return True


def refresh(done=None) -> bool:
    """Look at the listing on a thread; done() after, on that thread. One
    look at a time, never retried. False when one is already going."""
    global _error

    if not allowed():
        _error = NOT_ALLOWED

        if done:
            done()

        return False

    if not HOST or not _busy.acquire(blocking=False):
        return False

    def run():
        global _index, _error
        try:
            _index, _error = fetch_index(), ""
        except (OSError, ValueError) as e:
            _error = str(getattr(e, "reason", None) or e)[:160]

            _log("could not read the listing:", _error)
        finally:
            _busy.release()

        if done:
            done()

    threading.Thread(target=run, daemon=True, name="plugin-store").start()
    return True


def update_for(pid: str, version: str) -> dict | None:
    """The listing's entry for `pid` when it is newer than `version`."""
    e = (_index or {}).get(pid)

    if e and version_key(e["version"]) > version_key(version or "0"):
        return e

    return None


def said() -> str:
    """What the Browse plugins row reads."""
    if _index is None:
        return "can't reach it" if _error else "marketplace"

    ups = sum(1 for p in PL.plugins() if update_for(p.id, p.version))

    if ups:
        return f"{ups} update{'s' * (ups > 1)}"

    return f"{len(_index)} listed"


# ------------------------------------------------------------------ installs
def download(e: dict) -> bytes:
    """The entry's zip, checked against its size and sha256. Blocking."""
    if not allowed():
        raise ValueError(NOT_ALLOWED)

    req = urllib.request.Request(f"{HOST}/{e['zip']}", headers=UA)

    with urllib.request.urlopen(req, timeout=TIMEOUT * 4) as r:
        data = r.read(e["size"] + 1)

    if len(data) != e["size"] or hashlib.sha256(data).hexdigest() != e["sha256"]:
        raise ValueError("the download is not the file the listing names")

    return data


def install_bytes(e: dict, data: bytes) -> str:
    """Install a checked zip; what happened, for the Browse row."""
    with tempfile.TemporaryDirectory() as tmp:
        z = pathlib.Path(tmp) / f"{e['id']}.zip"

        z.write_bytes(data)

        m = PL.peek(z)

        if m["id"] != e["id"] or str(m.get("version") or "") != e["version"]:
            raise ValueError("the zip's plugin.json is not the listing's")

        if PL.permissions(m) != PL.permissions(e):
            raise ValueError("the zip asks for other permissions than the listing shows")

        PL.install(z, grant=True)       # its permissions were just shown

    p = PL._PLUGINS.get(e["id"])

    if p is None:
        _fresh.add(e["id"])
        return "installed · restart Mild Lyrics to see it"

    return "updated · restart Mild Lyrics" if p.stale else "updated"


# ---------------------------------------------------------------- asking
def _here():
    """The drawer's Plugins tab, when the window draws its own questions."""
    return _window if _window is not None and _window.in_window() else None


def ask(dlg: dict) -> None:
    """A question in LyricsView.ask's shape: asked inside the window in the
    new interface, in a system box in the classic one."""
    w = _here()

    if w is not None:
        w.view.ask(dlg)
        return

    from PyQt6.QtWidgets import QMessageBox

    box = QMessageBox(QMessageBox.Icon.Question, dlg["title"],
                      "\n\n".join(dlg.get("body") or []))

    box.setStandardButtons(QMessageBox.StandardButton.Yes
                           | QMessageBox.StandardButton.Cancel)
    box.button(QMessageBox.StandardButton.Yes).setText(dlg.get("yes") or "OK")
    box.setDefaultButton(QMessageBox.StandardButton.Cancel)
    if box.exec() == QMessageBox.StandardButton.Yes and dlg.get("ok"):
        dlg["ok"](dlg)


def tell(title: str, text: str) -> None:
    """Something went wrong: a toast in the window, else a system box."""
    w = _here()

    if w is not None:
        w.view.toast(f"{title}: {text}")
        return

    from PyQt6.QtWidgets import QMessageBox

    QMessageBox.warning(None, title, text)


# --------------------------------------------------------------- submitting
def private_files(folder: pathlib.Path) -> list[str]:
    return [f.relative_to(folder).as_posix() for f in PL.pack_files(folder)
            if any(fnmatch.fnmatch(f.name.lower(), g) for g in PRIVATE)]


def submit(data: bytes, pid: str, version: str) -> str:
    """Send a packed plugin for review; the Worker's answer. Blocking."""
    req = urllib.request.Request(
        f"{HOST}/plugins/submit", data=data, method="POST",
        headers={**UA, "Content-Type": "application/zip",
                 "X-Plugin": f"{pid} {version}"})

    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT * 4) as r:
            return r.read(500).decode("utf-8", "replace").strip()
    except urllib.error.HTTPError as e:
        raise ValueError(e.read(500).decode("utf-8", "replace").strip()
                         or f"HTTP {e.code}") from None


def pick_and_submit() -> None:
    from PyQt6.QtWidgets import QFileDialog

    if _sending is not None:
        if PL.hooks._toast:
            PL.hooks._toast("a plugin is already being sent")

        return

    path, _f = QFileDialog.getOpenFileName(
        None, "Submit a plugin: the plugin.json in its folder",
        str(pathlib.Path.home()), "Plugin (plugin.json)")

    if not path:
        return

    folder = pathlib.Path(path).parent

    try:
        m = PL._read_manifest(folder)
    except ValueError as e:
        tell("Not a plugin", str(e))
        return

    version = str(m.get("version") or "")

    if not PL.VERSION_RE.fullmatch(version):
        tell("Not a plugin", "plugin.json needs a version: digits, letters, . + -")
        return

    data = PL.pack(folder, m["id"])

    if len(data) > SUBMIT_MAX:
        tell("Too big", f"{len(data) // 1024} KB zipped; 5 MB at most")
        return

    files = PL.pack_files(folder)
    risky = private_files(folder)
    body = [f"{m.get('name') or m['id']} {version}: {len(files)} files, "
            f"{len(data) // 1024 + 1} KB zipped.",
            "The whole folder is sent to Mild Lyrics' server and will be public once reviewed: make "
            "sure it has no keys or personal settings, and that you may share what is in it. "
            "It can be refused, or taken off the list later.",
            "It is kept up to 30 days while it waits, then for as long as it is listed. "
            "The Privacy page (Settings ▸ Updates) says who to ask to delete it."]

    if risky:
        body.append("These look private; check them first: " + ", ".join(risky))

    ask({"title": "Submit for review?", "body": body, "yes": "Submit",
         "default_no": True,
         "ok": lambda _d: _send(m["id"], version, data)})


def _send(pid: str, version: str, data: bytes) -> None:
    from PyQt6.QtCore import QObject, pyqtSignal

    global _sending

    class Relay(QObject):
        said = pyqtSignal(str)

    relay = _sending = Relay()

    def done(text: str) -> None:
        global _sending

        _sending = None

        if PL.hooks._toast:
            PL.hooks._toast(text)

    relay.said.connect(done)

    def run():
        try:
            relay.said.emit(f"{pid} {version} sent · {submit(data, pid, version)}")
        except (OSError, ValueError) as e:
            relay.said.emit(f"{pid} not sent: {getattr(e, 'reason', None) or e}")

    threading.Thread(target=run, daemon=True, name="plugin-submit").start()


# ------------------------------------------------------------------- window
SORTS = ("Most downloaded", "Recently updated", "Name")
SHOWS = ("All", "Installed", "Updates")


def short_count(n: int) -> str:
    if n < 1000:
        return str(n)

    if n < 10_000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"

    if n < 1_000_000:
        return f"{n // 1000}k"

    return f"{n / 1e6:.1f}".rstrip("0").rstrip(".") + "M"


def asks_for(e: dict) -> str:
    """A listing's permissions in a few words, for its card."""
    p = PL.permissions(e)
    bits = []

    if p["network"]:
        bits.append("internet (" + ", ".join(p["network"]) + ")")

    if p["player"]:
        bits.append("player controls")

    if p["spotify"]:
        bits.append("scripts in Spotify")

    if p["listen"]:
        bits.append("local connections")

    if p["home_servers"]:
        bits.append("home servers, once you switch them on")

    if p["media"]:
        bits.append("showing another player's song")

    if p["audio"]:
        bits.append("songs' audio")

    if p["audio_effect"]:
        bits.append("the sound, as an effect")

    if p["folders"]:
        bits.append("a folder outside its own")

    return ", ".join(bits) or "nothing beyond its own folder"


def size_text(b: int) -> str:
    return f"{b / 1024:.0f} KB" if b < 1024 * 1024 else f"{b / 1048576:.1f} MB"


def day_text(iso: str) -> str:
    import datetime

    try:
        d = datetime.date.fromisoformat(iso[:10])
    except ValueError:
        return ""

    return f"{d.day} {d:%b %Y}"                 # %-d is not on Windows


def state_of(e: dict) -> str:
    """new, fresh (installed this run), installed, update, stale, removed,
    local (installed, not listed) or too-new (needs a newer Mild Lyrics)."""
    p = PL._PLUGINS.get(e["id"])

    if p is not None and p.removed:
        return "removed"

    if e.get("local"):
        return "local"

    if p is None:
        if e.get("api", 1) > PL.API_VERSION:
            return "too-new"

        return "fresh" if e["id"] in _fresh else "new"

    if p.stale:
        return "stale"

    if update_for(p.id, p.version):
        return "too-new" if e.get("api", 1) > PL.API_VERSION else "update"

    return "installed"


def entries() -> list[dict]:
    """The listing, and installed plugins it does not list."""
    out = list((_index or {}).values())

    for p in PL.plugins():
        if p.id not in (_index or {}):
            out.append({"id": p.id, "name": p.name, "version": p.version,
                        "description": p.about, "local": True})

    return out


def shown(items: list[dict], query: str, show: str, sort: str) -> list[dict]:
    q = query.strip().lower()

    def hit(e):
        text = " ".join(str(e.get(k) or "") for k in
                        ("name", "id", "description", "author")).lower()

        return all(w in text for w in q.split())

    st = {e["id"]: state_of(e) for e in items}
    keep = {"All": lambda e: not e.get("local") or st[e["id"]] == "local",
            "Installed": lambda e: st[e["id"]] in ("installed", "update",
                                                   "stale", "local", "fresh"),
            "Updates": lambda e: st[e["id"]] == "update"}[show]
    got = [e for e in items if keep(e) and hit(e)]
    name = lambda e: e["name"].lower()                       # noqa: E731

    if sort == "Name":
        return sorted(got, key=name)

    if sort == "Recently updated":
        return sorted(sorted(got, key=name), key=lambda e: e.get("published", ""),
                      reverse=True)

    return sorted(sorted(got, key=name), key=lambda e: e.get("downloads", 0),
                  reverse=True)


def browse() -> None:
    """The drawer's Plugins tab in the new interface; a window in the classic."""
    global _dialog

    w = _here()

    if w is not None:
        w.open()
        return

    if not allowed() and not _window.view.agreed("server", browse):
        return

    if _dialog is None:
        from plugins import plugin_browser

        _dialog = plugin_browser.Browser()

    _dialog.show()
    _dialog.raise_()
    _dialog.activateWindow()
    _dialog.load()
