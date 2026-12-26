"""The Spicy Lyrics API, always through its relay: the pass and its proof of work, the
request window, and what a refusal means. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .asking import TIMEOUT
from .folders import _cache_root
from .web import _gate, _head_num, _head_secs, UA

SPICY_ID = re.compile(r"^[A-Za-z0-9]{22}$")

SPICY_RELAY_DECISION = "https://api.spikerko.org/relays/svc/decision"
SPICY_RELAY_KEEP = 3300.0
SPICY_RELAY_SOLVE_FOR = 120.0
SPICY_RELAY_STUCK = 300.0
SPICY_RELAY_PASS = _cache_root() / "spicy-relay-pass.json"

_spicy_hushed = 0.0
_spicy_hushed_why = ""

SPICY_LIMIT: dict = {}


class SpicyError(Exception):
    """Spicy Lyrics could not be asked or would not answer (not "no lyrics",
    which is None). `code`, `status` and `after` are the service's."""

    def __init__(self, why: str, code: str = "", status: int = 0,
                 after: float = 0.0):
        super().__init__(why)

        self.code, self.status, self.after = code, int(status), float(after)

    @property
    def temporary(self) -> bool:
        """An outage or a throttle that clears itself, not worth a toast.

        The next source in the chain answers for the song in the meantime,
        so "Upstream lyrics access is temporarily unavailable" said on the
        screen is news about somebody else's server and nothing to act on.
        """
        return (not self.key_fault
                and (self.status == 0 or self.status >= 500
                     or self.status == 429 or self.status == 408
                     or self.code.startswith("upstream")
                     or self.code == "rate_limited"))

    @property
    def limited(self) -> bool:
        """Whether this is the request limit, which clears after `after` seconds."""
        return self.code == "rate_limited" or (self.status == 429 and self.code != "blocked")

    @property
    def key_fault(self) -> bool:
        """Whether this is the key's fault, and so will not fix itself.

        Worth telling apart from an outage: retrying costs nothing when a host
        is down and is pure noise when the credential is wrong.
        """
        return self.status in (401, 403) or self.code.startswith("key_") or (
            self.code in ("missing_authorization", "malformed_authorization",
                          "missing_scope", "origin_not_allowed",
                          "origins_not_configured", "application_paused",
                          "application_suspended", "application_deleted",
                          "user_suspended", "sdk_only", "approved_only",
                          "not_approved", "wrong_app_type", "endpoint_disabled"))


_spicy_fault: list = [None]      # the last answer, where it refused the key


def spicy_fault() -> SpicyError | None:
    """Whether Spicy's last answer refused (a key_fault): that refusal, else None."""
    return _spicy_fault[0]


def _spicy_envelope(raw: bytes, status: int) -> dict:
    try:
        got = json.loads(raw.decode("utf-8", "replace") or "{}")
    except ValueError as exc:
        raise SpicyError(f"unreadable answer ({exc})", status=status) from None

    return got if isinstance(got, dict) else {}


def _spicy_refused(status: int, body: dict, after: float) -> SpicyError:
    """The error an unhappy status describes, with the service's own words."""
    if isinstance(body.get("relays"), str):
        return SpicyError(f"Spicy relay: {body['relays']}", code=f"relay_{body['relays']}",
                          status=status, after=after)

    err = body.get("Body") if isinstance(body.get("Body"), dict) else {}

    return SpicyError(str(err.get("message") or "").strip() or f"HTTP {status}",
                      code=str(err.get("error") or ""), status=status,
                      after=after)


_CF_PAGE = re.compile(r"just a moment|attention required|cf-chl|you have been blocked"
                      r"|error code: 10(?!15)\d\d", re.I)           # 1015 is a rate limit


def _cloudflare_blocked(status: int, headers, raw: bytes) -> bool:
    """Whether Cloudflare stopped this request as a bot's, with a page of its own in place
    of the service's answer."""
    if headers is not None and headers.get("cf-mitigated"):
        return True

    text = raw[:20000].decode("utf-8", "replace").lstrip()

    return status in (403, 429, 503) and not text.startswith("{") and bool(_CF_PAGE.search(text))


def spicy_why(exc: SpicyError) -> str:
    """Why Spicy gave no answer, short enough for the debug overlay's row: a block is told
    apart from a limit, an outage and no connection."""
    http = f"HTTP {exc.status}" if exc.status else ""
    more = " ".join(x for x in (http, exc.code if exc.code != "relay_refused" else "") if x)
    wait = f", {exc.after:.0f}s left" if exc.after else ""

    if exc.code == "blocked":
        return f"BLOCKED as a bot by Cloudflare ({http})"

    if exc.code == "relay_redecide":
        return f"BLOCKED: relay turned its own pass down ({http})"

    if exc.code == "relay_work":
        return f"bot check not passed: {exc}"

    if exc.code == "reserved":
        return "held back for the song on screen"

    if exc.limited:
        return f"rate limited{wait}"

    if exc.status in (401, 403):
        return f"BLOCKED by Spicy Lyrics ({more})"

    if exc.status >= 500:
        return f"Spicy Lyrics' server failed ({more})"

    if not exc.status:
        return f"unreachable: {exc}"

    return f"refused ({more})"


def _spicy_after(headers) -> float:
    """How long the service asked to be left alone, in seconds.

    Retry-After where it sent one, the window's own reset where it did not,
    and a minute where it said neither -- a limit with no stated window is
    still a limit, and hammering it is how a key gets suspended.
    """
    return (_head_secs(headers, "Retry-After")
            or _head_secs(headers, "RateLimit-Reset") or 60.0)


def _spicy_hush(after: float, why: str) -> None:
    global _spicy_hushed, _spicy_hushed_why

    _spicy_hushed = time.monotonic() + max(after, 1.0)
    _spicy_hushed_why = why


def _spicy_budget(headers) -> None:
    """Note what is left of this application's Spicy window, and stop when it
    is spent."""
    left = _head_num(headers, "RateLimit-Remaining")

    if left is None:
        return

    limit = _head_num(headers, "RateLimit-Limit")
    reset = _head_secs(headers, "RateLimit-Reset")

    SPICY_LIMIT.update({"limit": int(limit or 0), "left": int(left),
                        "reset": reset, "at": time.time()})
    if left <= 0:
        _spicy_hush(reset or 60.0,
                    f"out of requests ({int(limit or 0) or '?'} a window)")


def _spicy_ask(path: str, timeout: float = TIMEOUT) -> dict:
    """One GET of the API (path with its query), always through the Spicy
    Lyrics relay (_spicy_relayed). The envelope of a 200; any other answer
    raises SpicyError, and a 429 hushes every Spicy request for its wait."""
    left = _spicy_hushed - time.monotonic()

    if left > 0:
        raise SpicyError(f"{_spicy_hushed_why or 'asked to wait'}; "
                         f"{left:.0f}s left", code="rate_limited", after=left)

    low = _spicy_reserved()

    if low is not None:
        raise low

    return _spicy_relayed(path, timeout)


def _spicy_open(req: urllib.request.Request, base: str, timeout: float) -> dict:
    """The envelope of a 200 from `base`; any other answer raises SpicyError."""
    try:
        with _gate(base):
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()

                _spicy_budget(r.headers)

                _spicy_fault[0] = None

                return _spicy_envelope(raw, r.status)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read()
        except Exception:                                # noqa: BLE001
            raw = b""

        _spicy_budget(exc.headers)
        if _cloudflare_blocked(exc.code, exc.headers, raw):
            raise SpicyError("blocked as a bot by Cloudflare", code="blocked", status=exc.code,
                             after=_spicy_after(exc.headers)) from None

        body = _spicy_envelope(raw, exc.code) if raw else {}
        wait = _spicy_after(exc.headers)
        bad = _spicy_refused(exc.code, body, wait)

        if exc.code == 429 and bad.code in ("rate_limited", ""):
            _spicy_hush(wait, str(bad) or "rate limited")

        if bad.key_fault:
            _spicy_fault[0] = bad

        raise bad from None
    except urllib.error.URLError as exc:
        raise SpicyError(f"could not reach {base} ({exc.reason})") from None
    except (TimeoutError, OSError) as exc:
        raise SpicyError(f"could not reach {base} ({exc})") from None


_spicy_relay_lock = threading.Lock()
_spicy_relay_held: dict = {}
_spicy_relay_pause: dict = {"until": 0.0, "error": None}
_spicy_relay_turned: dict = {}      # the last pass the relay turned down; see spicy_relay_refusal


def spicy_relay_refusal() -> dict:
    """The last pass the relay turned down, for the debug overlay: at (epoch), status, code,
    then (what came of it) and held (epoch when deciding may resume); {} if none this run."""
    return dict(_spicy_relay_turned)


def _spicy_relay_turned_down(bad: SpicyError, then: str, held: float = 0.0) -> None:
    _spicy_relay_turned.update(at=time.time(), status=bad.status, code=bad.code,
                               then=then, held=held)


def _spicy_relay_kept() -> dict:
    """The pass an earlier run kept on disk, or {} when there is none still good."""
    try:
        got = json.loads(SPICY_RELAY_PASS.read_text(encoding="utf-8"))
        until = float(got["until"])

        if got.get("host") and got.get("pass") and time.time() < until:
            return {"host": str(got["host"]), "pass": str(got["pass"]), "until": until}
    except Exception:                                    # noqa: BLE001
        pass

    return {}


def _spicy_relay_keep(held: dict) -> None:
    """Keep the pass on disk for the next start, as the Spotify session is; {} deletes it."""
    try:
        if not held:
            SPICY_RELAY_PASS.unlink(missing_ok=True)
            return

        SPICY_RELAY_PASS.parent.mkdir(parents=True, exist_ok=True)
        SPICY_RELAY_PASS.write_text(json.dumps(held), encoding="utf-8")
        os.chmod(SPICY_RELAY_PASS, 0o600)
    except Exception:                                    # noqa: BLE001
        pass


def _spicy_relay_headers() -> dict:
    """What the relay checks on every call: this program's User-Agent and version."""
    from viewer.about import APP_VERSION       # names only: nothing of the window is loaded

    return {"User-Agent": UA, "mildlyrics-version": APP_VERSION,
            "Accept": "application/json"}


def _altcha_solve(work: dict) -> str:
    """The answer to the relay's ALTCHA challenge (v2, scrypt): base64 JSON of the
    challenge and the counter whose key starts with keyPrefix."""
    p = work.get("parameters") if isinstance(work.get("parameters"), dict) else {}

    if p.get("algorithm") != "SCRYPT":
        raise SpicyError(f"the relay asked for {p.get('algorithm')!r} work", code="relay_work")

    try:
        nonce, salt = bytes.fromhex(p["nonce"]), bytes.fromhex(p["salt"])
        n, r = int(p["cost"]), int(p.get("memoryCost") or 8)
        par, size = int(p.get("parallelism") or 1), int(p.get("keyLength") or 32)
        prefix = str(p["keyPrefix"]).lower()
    except (KeyError, TypeError, ValueError):
        raise SpicyError("the relay's challenge is malformed", code="relay_work") from None

    if not (1 < n <= 1 << 16 and n & (n - 1) == 0 and 1 <= r <= 32
            and 1 <= par <= 4 and 16 <= size <= 64):
        raise SpicyError("the relay asked for more work than it should", code="relay_work")

    until = time.monotonic() + SPICY_RELAY_SOLVE_FOR
    counter = 0

    while time.monotonic() < until:
        key = hashlib.scrypt(nonce + counter.to_bytes(4, "big"), salt=salt, n=n, r=r,
                             p=par, dklen=size, maxmem=2 * 128 * n * r * par)

        if key.hex().startswith(prefix):
            solution = {"counter": counter, "derivedKey": key.hex()}

            return base64.b64encode(json.dumps(
                {"challenge": work, "solution": solution}).encode()).decode()

        counter += 1

    raise SpicyError("the relay's challenge took too long", code="relay_work")


def _spicy_relay_decide(item: dict, timeout: float) -> tuple[int, dict, float]:
    """One POST to the decision: its status, JSON and asked wait, whatever the status."""
    req = urllib.request.Request(
        SPICY_RELAY_DECISION, method="POST",
        data=json.dumps({"client": "mildlyrics", "work": [item]}).encode(),
        headers={**_spicy_relay_headers(), "Content-Type": "application/json"})

    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, raw, wait = r.status, r.read(), 0.0
    except urllib.error.HTTPError as exc:
        status, raw, wait = exc.code, exc.read() or b"{}", _spicy_after(exc.headers)

        if _cloudflare_blocked(status, exc.headers, raw):
            return status, {"error": "blocked", "message": "blocked as a bot by Cloudflare"}, wait
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SpicyError(f"could not reach the Spicy relay ({exc})") from None

    try:
        got = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        got = {}

    return status, got if isinstance(got, dict) else {}, wait


def _spicy_relay_stop(bad: SpicyError, wait: float) -> SpicyError:
    """Hold off deciding for `wait` seconds: every ask until then gets `bad` again."""
    bad.after = wait

    _spicy_relay_pause.update(until=time.monotonic() + wait, error=bad)
    return bad


def _spicy_relay_paused() -> None:
    """Raise the last refusal again while deciding is held off."""
    bad, left = _spicy_relay_pause["error"], _spicy_relay_pause["until"] - time.monotonic()

    if bad is not None and left > 0:
        raise SpicyError(str(bad), code=bad.code, status=bad.status, after=left)


def _spicy_relay_decided(timeout: float) -> dict:
    """A new pass from the decision, solving the challenge it answers 428 with."""
    item = {"tag": "api.hostrelay"}

    for _ in range(4):
        status, got, wait = _spicy_relay_decide(item, timeout)
        mine = next((d for d in got.get("decisions") or []
                     if isinstance(d, dict) and d.get("tag") == "api.hostrelay"), {})
        data = mine.get("data")

        if status == 200 and isinstance(data, dict) and data.get("host") and data.get("pass"):
            return {"host": str(data["host"]), "pass": str(data["pass"]),
                    "until": time.time() + SPICY_RELAY_KEEP}

        if status == 428 and isinstance(mine.get("work"), dict):
            try:
                item = {"tag": "api.hostrelay", "altcha": _altcha_solve(mine["work"])}
            except SpicyError as bad:
                raise _spicy_relay_stop(bad, 60.0) from None

            continue

        if status == 429 and "altcha" in item and wait <= 30 and got.get("error") != "blocked":
            time.sleep(wait)
            continue

        raise _spicy_relay_stop(SpicyError(str(got.get("message") or f"HTTP {status}"),
                                           code=str(got.get("error") or "relay_refused"),
                                           status=status), wait or 60.0)

    raise _spicy_relay_stop(SpicyError("the relay kept asking for work", code="relay_work"), 60.0)


def _spicy_relay_good(held: dict, refused: str) -> bool:
    return bool(held.get("pass")) and held["pass"] != refused and time.time() < held.get("until", 0)


def _spicy_relay_pass(timeout: float, refused: str = "") -> tuple[str, str]:
    """A relay host and pass: the one in hand or on disk, or a new decision.
    `refused` is a pass the relay turned down; whoever asks first replaces it,
    and the rest take that replacement."""
    held = dict(_spicy_relay_held)

    if _spicy_relay_good(held, refused):
        return held["host"], held["pass"]

    with _spicy_relay_lock:
        if not _spicy_relay_held:
            _spicy_relay_held.update(_spicy_relay_kept())

        held = dict(_spicy_relay_held)

        if _spicy_relay_good(held, refused):
            return held["host"], held["pass"]

        _spicy_relay_held.clear()
        _spicy_relay_keep({})
        _spicy_relay_paused()

        held = _spicy_relay_decided(timeout)

        _spicy_relay_held.update(held)
        _spicy_relay_keep(held)
        return held["host"], held["pass"]


def spicy_relay_drop() -> None:
    """Let go of the pass in hand, as its file is forgotten."""
    with _spicy_relay_lock:
        _spicy_relay_held.clear()


def spicy_warm() -> bool:
    """Get a relay pass now, so the first song does not wait on the challenge.
    False if the relay could not be asked: the first lyrics request tries again."""
    try:
        _spicy_relay_pass(TIMEOUT)
        return True
    except SpicyError:
        return False


def _spicy_relayed(path: str, timeout: float) -> dict:
    """GET `path` through the Spicy Lyrics relay. A pass the relay no longer takes
    is replaced once; a new one it turns down too holds off deciding a while."""

    def ask(host: str, pass_: str) -> dict:
        base = f"https://{host}"
        req = urllib.request.Request(f"{base}/rl/pathfor{path}", data=b"", method="POST",
                                     headers={**_spicy_relay_headers(), "relays-pass": pass_})

        return _spicy_open(req, base, timeout)

    host, pass_ = _spicy_relay_pass(timeout)

    try:
        return ask(host, pass_)
    except SpicyError as bad:
        if not bad.code.startswith("relay_"):
            raise

        if bad.code != "relay_redecide":
            _spicy_relay_turned_down(bad, "not replaced")
            raise

        _spicy_relay_turned_down(bad, "replacing")

    try:
        host, again = _spicy_relay_pass(timeout, refused=pass_)
    except SpicyError as no:
        _spicy_relay_turned.update(then="no new pass: " + spicy_why(no))
        raise

    try:
        got = ask(host, again)
    except SpicyError as bad:
        if bad.code != "relay_redecide":            # relay_*: about the pass; else it got past it
            _spicy_relay_turned.update(then=("new pass refused: " + spicy_why(bad))
                                       if bad.code.startswith("relay_") else "replaced")
            raise

        _spicy_relay_turned_down(bad, "new pass refused too",
                                 held=time.time() + SPICY_RELAY_STUCK)
        with _spicy_relay_lock:
            if _spicy_relay_held.get("pass") == again:
                _spicy_relay_held.clear()
                _spicy_relay_keep({})

            raise _spicy_relay_stop(bad, SPICY_RELAY_STUCK) from None

    _spicy_relay_turned.update(then="replaced")
    return got


SPICY_RESERVE = 10        # of the window, kept for lyrics: a look-ahead search waits below it
# The relay's window is small (30 a minute, shared by everything on this machine), so
# every request made off the screen (spicy_background) stops at SPICY_RESERVE too, not
# only look-ahead searches: fetch-ahead spent it, and the song on screen got another
# source first and Spicy only after the window reset (2026-12-13).
_spicy_bg = threading.local()


class spicy_background:
    """`with LS.spicy_background():` -- Spicy requests made in it on this thread
    leave SPICY_RESERVE of the window for the song on screen."""

    def __enter__(self):
        self.was = getattr(_spicy_bg, "on", False)
        _spicy_bg.on = True

        return self

    def __exit__(self, *_exc):
        _spicy_bg.on = self.was

        return False


def _spicy_reserved() -> SpicyError | None:
    """The refusal for a background request while the window is low, else None."""
    if not getattr(_spicy_bg, "on", False):
        return None

    lim = SPICY_LIMIT
    reset_in = float(lim.get("reset") or 0) - (time.time() - float(lim.get("at") or 0))

    if lim.get("limit") and lim.get("left", 0) < SPICY_RESERVE and reset_in > 0:
        return SpicyError(f"{lim['left']} of the window left, kept for the song on screen",
                          code="reserved", after=reset_in)

    return None


SPICY_FAIL_WAIT = 30.0


def _fail_wait(exc: SpicyError) -> float:
    """How long a failed ask is remembered: a rate limit only until its window resets."""
    return max(exc.after, 1.0) if exc.limited else max(exc.after, SPICY_FAIL_WAIT)
