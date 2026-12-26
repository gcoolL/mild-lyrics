"""Every web request goes through here: at most a few at once per host, none to a host that
asked to be left alone. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import functools
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .asking import _blamed, _walking, _why, MISSED, TIMEOUT

if os.name == "nt":
    # Windows' proxy bypass check resolves the host (getfqdn) on every
    # request when a system proxy is set, which can take seconds each; the
    # answer for a host does not change within a session.
    urllib.request.proxy_bypass = functools.lru_cache(maxsize=512)(
        urllib.request.proxy_bypass)

UA = "mild-lyrics/1.0 (+personal lyrics viewer)"

# {host: the User-Agent its terms ask for}, its subdomains included; lyric_sources fills it.
HOST_UA: dict[str, str] = {}


def _agent(host: str) -> str:
    """How to introduce this program to `host`: its own entry in HOST_UA, else UA."""
    return next((ua for h, ua in HOST_UA.items() if host == h or host.endswith("." + h)), UA)


_HOST_CAP: dict[str, int] = {}
_HOST_CAP_DEFAULT = 4
_HOST_PATIENCE: dict[str, float] = {}


def _patience(url: str) -> float:
    return _HOST_PATIENCE.get(urllib.parse.urlsplit(url).netloc, TIMEOUT)


_gates: dict[str, "threading.Semaphore"] = {}
_gates_lock = threading.Lock()


def _gate(url: str):
    host = urllib.parse.urlsplit(url).netloc

    with _gates_lock:
        g = _gates.get(host)

        if g is None:
            g = _gates[host] = threading.Semaphore(
                _HOST_CAP.get(host, _HOST_CAP_DEFAULT))

    return g


_host_hush: dict[str, float] = {}
_HUSH_DEFAULT = 30.0
_HUSH_MAX = 3600.0


def _hushed(url: str) -> bool:
    """Whether this URL's host has asked to be left alone for now."""
    until = _host_hush.get(urllib.parse.urlsplit(url).netloc)

    if until is None:
        return False

    if time.monotonic() >= until:
        _host_hush.pop(urllib.parse.urlsplit(url).netloc, None)

        return False

    return True


def _hush_from(url: str, e) -> None:
    """Note a refusal's asked-for wait against its host, if it is one."""
    if getattr(e, "code", None) not in (429, 503):
        return

    heads = getattr(e, "headers", None) or {}
    after = (_head_secs(heads, "Retry-After")
             or _head_secs(heads, "RateLimit-Reset")
             or (_HUSH_DEFAULT if e.code == 429 else 0.0))

    if after > 0:
        host = urllib.parse.urlsplit(url).netloc
        _host_hush[host] = max(_host_hush.get(host, 0.0),
                               time.monotonic() + min(after, _HUSH_MAX))


def _get(url: str, accept: str = "*/*", body: bytes | None = None, headers: dict | None = None,
         denied=None) -> bytes | None:
    """The URL's answer, or None; `body` makes it a POST of that JSON, `headers` go over the usual
    ones. `denied(code)` hears an HTTP refusal, and says True where it is no fault of the host's."""
    if not _walking():
        return None

    if _hushed(url):
        _blamed("asked to wait")

        return None

    host = urllib.parse.urlsplit(url).hostname or ""
    ua = _agent(host)
    heads = {"User-Agent": ua, "Accept": accept}

    if body is not None:
        heads["Content-Type"] = "application/json"

    heads.update(headers or {})

    req = urllib.request.Request(url, data=body, headers=heads)
    wait = _patience(url)

    with _gate(url):
        if not _walking():
            return None

        if _hushed(url):
            _blamed("asked to wait")

            return None

        try:
            with urllib.request.urlopen(req, timeout=wait) as r:
                if r.status == 200:
                    return r.read()

                _blamed(f"HTTP {r.status}")

                return None

        except urllib.error.HTTPError as e:
            _hush_from(url, e)

            if e.code not in MISSED and not (denied is not None and denied(e.code)):
                _blamed(_why(e, wait))

            return None
        except Exception as e:                           # noqa: BLE001
            _blamed(_why(e, wait))

            return None


def _qs(**kw) -> str:
    return urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "", 0)})


def _head_num(headers, name: str):
    """One header as a number, or None where it was not sent or not one."""
    try:
        return float((headers.get(name) or "").strip())
    except (TypeError, ValueError, AttributeError):
        return None


def _head_secs(headers, name: str) -> float:
    """One header as a wait in seconds, capped at an hour, or 0."""
    got = _head_num(headers, name)

    return min(got, 3600.0) if got and got > 0 else 0.0


def _json(url: str, accept: str = "application/json", body: bytes | None = None, **how):
    """A JSON GET (a POST with `body`) that answers None instead of raising, the way
    _get does; `how` is _get's own."""
    raw = _get(url, accept, body, **how)

    if not raw:
        return None

    try:
        return json.loads(raw)
    except Exception:
        return None


APPLE_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


def _plain_page(url: str) -> str:
    """A plain browser-like fetch of a page or bundle, gzip included (not
    _get)."""
    req = urllib.request.Request(url, headers={
        "User-Agent": APPLE_UA, "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip"})

    with urllib.request.urlopen(req, timeout=TIMEOUT * 2) as r:
        raw = r.read()

    if raw[:2] == b"\x1f\x8b":
        import gzip

        raw = gzip.decompress(raw)

    return raw.decode("utf-8", "replace")
