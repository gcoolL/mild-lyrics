#!/usr/bin/env python3
"""Spicy Lyrics through its client SDK, for a program that is not a browser.

From Spicy's move to approved apps, a client key (sl_pk_) works only through
the SDK, which runs only on a web page: it checks with Cloudflare Turnstile
that a person is there, from a frame of Spicy's own. So this hosts the one
page that does that -- docs/spicy-bridge/index.html, served from an https
address in the Website app's list of sites -- in the system's own webview
(Edge WebView2 on Windows, WebKitGTK on Linux, WKWebView on a Mac, through
pywebview), in a process of its own:

    the window  --ask()-->  this helper (--serve)  --evaluate_js-->  the page
                <--JSON--                           <--js_api.done--  (SDK)

The helper starts on the first call, stays hidden unless the check wants a
click (then it shows itself until it does not), and exits after IDLE seconds
with nothing asked. The check's pass is kept in the webview's own storage
(cache/spicy-bridge) for its six hours, so a helper started again does not
check again. Nothing here touches the check itself: the page is Spicy's SDK
used the way its documentation says, and the person at the machine is the
one it asks. See lyric_sources._spicy_sdk, which maps its answers onto /v1's.

    python spicy_bridge.py --serve           # the helper; the window starts it
    python spicy_bridge.py lyrics <trackid>  # one call, printed as JSON
"""
from __future__ import annotations

import itertools
import json
import os
import pathlib
import subprocess
import sys
import threading
import time

_HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (_HERE, _HERE.parent) if str(p) not in sys.path]

# Where the page is served: empty while it is a test page (docs/spicy-bridge/
# README.md), so the SDK route needs SPICY_BRIDGE_URL; set it here only once a
# Website app has this address in its list of sites and the route is wanted.
BRIDGE_URL = ""
IDLE = float(os.environ.get("SPICY_BRIDGE_IDLE") or 600)   # seconds with nothing asked before the helper exits
READY_WAIT = 30.0        # seconds for the page to load and say so
TITLE = "Mild Lyrics: Spicy Lyrics check"


class BridgeError(Exception):
    """A call that did not answer: the SDK's own SpicyLyricsError fields, or
    ours ("bridge_missing", "timeout", "network_error")."""

    def __init__(self, code: str, message: str = "", status: int = 0,
                 retryable: bool = False):
        super().__init__(message or code)
        self.code, self.message = str(code or "internal_error"), str(message or "")
        self.status, self.retryable = int(status or 0), bool(retryable)


def page_url() -> str:
    return (os.environ.get("SPICY_BRIDGE_URL") or BRIDGE_URL).strip()


def storage_dir() -> pathlib.Path:
    try:
        from lyric_sources import _cache_root
        return _cache_root() / "spicy-bridge"
    except Exception:                                    # noqa: BLE001
        return pathlib.Path.home() / ".cache" / "mild-lyrics" / "spicy-bridge"


def available() -> tuple[bool, str]:
    """Whether a helper can run here, and why not."""
    if not page_url():
        return False, ("no page to load: deploy docs/spicy-bridge and set "
                       "spicy_bridge.BRIDGE_URL (or SPICY_BRIDGE_URL)")
    if not _has_webview():
        return False, ("pywebview is not installed: mild-setup.py --add spicy-sdk:pywebview"
                       + (",spicy-sdk:pythonnet" if os.name == "nt" else
                          ",spicy-sdk:PyGObject" if sys.platform.startswith("linux") else ""))
    return True, ""


_webview_seen = [0.0, False]


def _has_webview() -> bool:
    """Whether pywebview can be imported here; looked up at most once a
    minute (the settings drawer asks on every paint)."""
    now = time.monotonic()
    if now - _webview_seen[0] > 60.0:
        import importlib.util
        _webview_seen[:] = [now, importlib.util.find_spec("webview") is not None]
    return _webview_seen[1]


# --------------------------------------------------------------------------
# The window's side.
# --------------------------------------------------------------------------
_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_waiting: dict = {}          # request id -> [threading.Event, answer]
_ids = itertools.count(1)


def _reader(proc: subprocess.Popen) -> None:
    """Hand each answer the helper prints to whoever is waiting for it."""
    for raw in proc.stdout:
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        slot = _waiting.get(msg.get("id"))
        if slot is not None:
            slot[1] = msg
            slot[0].set()
    for slot in list(_waiting.values()):          # the helper went: wake everyone
        if not slot[0].is_set():
            slot[1] = {"ok": False, "error": {"code": "network_error", "retryable": True,
                                              "message": "the SDK helper stopped"}}
            slot[0].set()


def _helper() -> subprocess.Popen:
    """The running helper, started if it is not."""
    global _proc
    with _lock:
        if _proc is not None and _proc.poll() is None:
            return _proc
        ok, why = available()
        if not ok:
            raise BridgeError("bridge_missing", why)
        try:
            from noconsole import popen
        except ImportError:
            popen = subprocess.Popen
        _proc = popen([sys.executable, str(pathlib.Path(__file__).resolve()), "--serve"],
                      stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                      stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                      bufsize=1)
        threading.Thread(target=_reader, args=(_proc,), daemon=True,
                         name="spicy-bridge-read").start()
        return _proc


def ask(method: str, arg, key: str, timeout: float = 30.0):
    """One SDK call ("getLyrics" with an id, "search" with a query dict): what
    its promise resolved to, or BridgeError."""
    proc = _helper()
    rid = next(_ids)
    slot = [threading.Event(), None]
    _waiting[rid] = slot
    try:
        try:
            proc.stdin.write(json.dumps({"id": rid, "method": method, "arg": arg,
                                         "key": key}) + "\n")
            proc.stdin.flush()
        except (OSError, ValueError):
            raise BridgeError("network_error", "the SDK helper is not running",
                              retryable=True) from None
        if not slot[0].wait(timeout):
            raise BridgeError("timeout", f"no answer in {timeout:g}s", retryable=True)
    finally:
        _waiting.pop(rid, None)
    msg = slot[1] or {}
    if msg.get("ok"):
        return msg.get("result")
    err = msg.get("error") or {}
    raise BridgeError(err.get("code"), err.get("message"), err.get("status"),
                      err.get("retryable"))


def stop() -> None:
    """End the helper, if one is running."""
    global _proc
    with _lock:
        proc, _proc = _proc, None
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.stdin.close()
        proc.wait(5)
    except Exception:                                    # noqa: BLE001
        proc.kill()


# --------------------------------------------------------------------------
# The helper's side.
# --------------------------------------------------------------------------
def serve() -> None:
    """Host the page and relay calls to it until stdin closes or IDLE passes."""
    if sys.platform == "win32":
        # Off the GPU: a page this small needs none, and an iGPU's memory is shared.
        os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "--disable-gpu")
    import webview

    out_lock = threading.Lock()
    ready = threading.Event()
    last = [time.monotonic()]
    pending: set = set()

    def say(msg: dict) -> None:
        with out_lock:
            sys.stdout.write(json.dumps(msg) + "\n")
            sys.stdout.flush()

    class Api:
        def ready(self):
            ready.set()

        def done(self, rid, ok, payload):
            pending.discard(rid)
            last[0] = time.monotonic()
            say({"id": rid, "ok": bool(ok), ("result" if ok else "error"): payload})

        def challenge(self, on):
            try:
                window.show() if on else window.hide()
            except Exception:                            # noqa: BLE001
                pass

    window = webview.create_window(TITLE, page_url(), js_api=Api(), hidden=True,
                                   width=420, height=520, resizable=False)

    def pump() -> None:
        if not ready.wait(READY_WAIT):
            for line in sys.stdin:          # answer everything with the reason
                try:
                    rid = json.loads(line).get("id")
                except ValueError:
                    continue
                say({"id": rid, "ok": False, "error": {
                    "code": "frame_blocked", "message": "the SDK page did not load"}})
            window.destroy()
            return
        for line in sys.stdin:
            try:
                req = json.loads(line)
            except ValueError:
                continue
            rid = req.get("id")
            pending.add(rid)
            last[0] = time.monotonic()
            call = "window.mildAsk({}, {}, {}, {})".format(*(json.dumps(req.get(k)) for k in
                                                            ("id", "method", "arg", "key")))
            try:
                window.evaluate_js(call)
            except Exception as exc:                     # noqa: BLE001
                pending.discard(rid)
                say({"id": rid, "ok": False, "error": {
                    "code": "internal_error", "message": str(exc), "retryable": True}})
        window.destroy()                   # the window's end of the pipe closed

    def idle() -> None:
        while True:
            time.sleep(min(15.0, IDLE / 2))
            if not pending and time.monotonic() - last[0] > IDLE:
                window.destroy()
                return

    def started() -> None:
        threading.Thread(target=pump, daemon=True, name="pump").start()
        threading.Thread(target=idle, daemon=True, name="idle").start()

    path = storage_dir()
    path.mkdir(parents=True, exist_ok=True)
    webview.start(started, private_mode=False, storage_path=str(path))


def main(argv: list[str]) -> int:
    if argv[:1] == ["--serve"]:
        serve()
        return 0
    if len(argv) == 2 and argv[0] in ("lyrics", "search"):
        from lyric_sources import spicy_sdk_key
        key = spicy_sdk_key()
        if not key:
            print("no client key for the SDK: set SPICY_LYRICS_SDK_KEY to a Website "
                  "app's sl_pk_ key (the API key is a Server app's)")
            return 1
        method, arg = (("getLyrics", argv[1]) if argv[0] == "lyrics"
                       else ("search", {"q": argv[1]}))
        try:
            print(json.dumps(ask(method, arg, key, 90.0), ensure_ascii=False)[:2000])
        except BridgeError as exc:
            print(f"{exc.code} (status {exc.status}, retryable {exc.retryable}): {exc.message}")
            return 1
        finally:
            stop()
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
