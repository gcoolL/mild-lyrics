"""Stream links handed to Qt over loopback plain HTTP, fetched here and resumed
with a Range when cut short. Notes: docs/notes/mild-lyrics/home_page.md.

Each song's bytes are kept on disk while it is among the last CACHE_KEEP played (_Store): one
download a song, steered to where the player reads, then on to the end and back for any gap,
so a seek or a fresh ffmpeg (the Stereo Enhancer's engine opens one a seek) reads from disk
instead of asking YouTube again (0.45-0.7 s a seek before, 2026-12-13)."""

from __future__ import annotations

import atexit
import collections
import glob
import http.client
import http.server
import os
import re
import secrets
import select
import shutil
import socket
import tempfile
import threading
import time
import urllib.error
import urllib.request

ON = True
RESUMES = 5                  # upstream reopenings per request before Qt is let see the drop
KEEP = 64                    # links remembered (a queue's worth; the oldest go first)
CHUNK = 1 << 16
BUSY_WAIT = 2.0              # pause before the one retry of an upstream 5xx or refused connection
LINGER = 6 * 3600.0          # longest a sent body is held open for a paused player to read
LOG: list = [None]           # log(event, **fields): the local player's follow.log rows
CACHE = True                 # songs' bytes kept on disk (_Store); False: piped as they come
CACHE_KEEP = 6               # songs kept: the one playing, the next, a few back
NEAR = 1 << 20               # a read this far past the download waits for it rather than moving it
READ_WAIT = 25.0             # longest a read waits for bytes (a just-made link's 403s included)
IDLE = 15.0                  # a song nobody has read for this long stops downloading (a skip)

_lock = threading.Lock()
_server: list = [None]
_links: dict[str, str] = {}  # token -> upstream link
_tokens: dict[str, str] = {}


def _note(event: str, **kw) -> None:
    try:
        if LOG[0] is not None:
            LOG[0](event, **kw)
    except Exception:                                    # noqa: BLE001
        pass


def _open(url: str, rng: str | None, gone=None):
    headers = {"User-Agent": "Mozilla/5.0"}

    if rng:
        headers["Range"] = rng

    return open_new(url, headers, gone=gone)


def _busy(e: Exception) -> bool:
    """An upstream refusal worth one more try: a 5xx or a failed connection, not a timeout."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code >= 500

    if isinstance(e, urllib.error.URLError):
        return not isinstance(e.reason, TimeoutError)

    return isinstance(e, ConnectionError)


def _open_again(url: str, rng: str | None, what: str, gone=None):
    """_open, tried once more after BUSY_WAIT when upstream was busy (503s seen 2026-12-03)."""
    try:
        return _open(url, rng, gone)
    except Exception as e:                               # noqa: BLE001
        if not _busy(e):
            raise

        _note("relay-retry", what=what, range=rng, err=repr(e)[:160])
        time.sleep(BUSY_WAIT)
        return _open(url, rng, gone)


# A just-made googlevideo link answers 403 until it is served. 2026-12-10, yt-dlp 2026.12.6:
# c=TVHTML5 links 4.3-12.7s after they were made (7 timed, 2 at 12.6-12.7s), c=VISIONOS at once;
# on 11-03 1.4-2.1s, once 4.3s. A 6s wait from opening failed songs ("Borderline" three times).
YOUNG = 20.0                 # a link's 403 is waited out until it is this old
YOUNG_STEP = (0.25, 0.5)     # pause between asks: at first, then once YOUNG_SLOW has gone by
YOUNG_SLOW = 3.0
LIFE = 6 * 3600.0            # googlevideo's expire= is the moment it was made plus this


def age(url: str) -> float | None:
    """Seconds since a googlevideo link was made (None for any other link)."""
    m = re.search(r"[?&]expire=(\d+)", url)

    return time.time() - (int(m.group(1)) - LIFE) if m and "googlevideo.com/" in url else None


# Some c=VISIONOS links serve their first 1 MB and answer 403 past it, so to a whole-file ask
# too, and never get better (2026-12-16): no use waiting on one.
FREE = 1 << 20


def _status(url: str, a: int) -> int:
    """The HTTP status of a two-byte ask at `a`; 0 when there was no answer."""
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Range": f"bytes={a}-{a + 1}"})

    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:                                    # noqa: BLE001
        return 0


def refused_past(url: str) -> bool:
    """Whether a fresh googlevideo link is refused past its first 1 MB (~0.06 s to ask), by its
    last bytes: a small ask at 1 MB itself is still served on a capped link. False for a shorter
    file, another host, or no clear answer."""
    m = re.search(r"[?&]clen=(\d+)", url)

    if "googlevideo.com/" not in url or not m or int(m.group(1)) <= FREE + 2:
        return False

    return _status(url, int(m.group(1)) - 2) == 403


def _capped(url: str) -> bool:
    """Whether a link that just answered 403 is a VISIONOS one that still serves its start."""
    return bool(re.search(r"[?&]c=VISIONOS\b", url)) and _status(url, 0) in (200, 206)


def open_new(url: str, headers: dict, timeout: float = 20, gone=None):
    """urlopen, waiting out the 403 a just-made link answers until it is YOUNG old; `gone()` True
    (the player hung up) ends the wait, and a capped link (_capped) has none. A 403 raised carries
    `age` (when first asked) and `tries`. Notes: stream_source.md 2026-11-03, 2026-12-10."""
    a, t0, tries = age(url), time.monotonic(), 0

    while True:
        tries += 1
        try:
            r = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout)
        except urllib.error.HTTPError as e:
            waited = time.monotonic() - t0
            step = YOUNG_STEP[0] if waited < YOUNG_SLOW else YOUNG_STEP[1]

            if (e.code != 403 or a is None or a + waited + step > YOUNG
                    or (gone is not None and gone()) or (tries == 1 and _capped(url))):
                e.age, e.tries = a, tries

                raise

            time.sleep(step)
            continue

        if a is not None and time.monotonic() - t0 > 0.1:     # a=None (SoundCloud): round() raised, relay 502'd
            _note("relay-wait", age=round(a, 2), waited=round(time.monotonic() - t0, 2), tries=tries)

        return r


def _total(r) -> int | None:
    """The whole file's size from an upstream answer, when it says."""
    cr = r.headers.get("Content-Range") or ""
    m = re.fullmatch(r"bytes \d+-\d+/(\d+)", cr.strip())

    if m:
        return int(m[1])

    n = r.headers.get("Content-Length")

    return int(n) if r.status == 200 and n and n.isdigit() else None


_dir: list = [None]          # the folder the songs' bytes are kept in, once made
_stores: "collections.OrderedDict[str, _Store]" = collections.OrderedDict()


def big_room() -> str:
    """The folder for big passing files: /var/tmp where the usual one is /tmp, which on many Linux
    systems is memory (a long mix is ~60 MB an hour of it)."""
    usual = tempfile.gettempdir()

    return "/var/tmp" if usual == "/tmp" and os.access("/var/tmp", os.W_OK | os.X_OK) else usual


def _cache_dir() -> str:
    if _dir[0] is None:
        room = big_room()

        for old in glob.glob(os.path.join(room, "mild-relay-*")):
            try:                                        # a crashed run's, a day on
                if time.time() - os.path.getmtime(old) > 86400:
                    shutil.rmtree(old, ignore_errors=True)
            except OSError:
                pass

        _dir[0] = tempfile.mkdtemp(prefix="mild-relay-", dir=room)

    return _dir[0]


@atexit.register
def _drop_all() -> None:
    with _lock:
        stores = list(_stores.values())

        _stores.clear()

    for st in stores:
        st.close()

    if _dir[0] is not None:
        shutil.rmtree(_dir[0], ignore_errors=True)

        _dir[0] = None


def _store(tok: str, url: str) -> "_Store | None":
    """The kept bytes for link `tok`, made on its first ask, with the asker counted among its
    readers; the least recently asked past CACHE_KEEP (with nobody reading) dropped."""
    with _lock:
        st = _stores.get(tok)

        if st is not None and st.url == url and not st.dead:
            _stores.move_to_end(tok)
            with st.cv:
                st.readers += 1

            return st

        try:
            st = _Store(url, os.path.join(_cache_dir(), f"{tok}.part"))
        except OSError as e:
            _note("relay-cache-off", err=repr(e)[:160])
            return None

        st.readers = 1
        _stores[tok] = st
        drop = [k for k, v in _stores.items() if v.readers == 0][:max(0, len(_stores) - CACHE_KEEP)]
        gone = [_stores.pop(k) for k in drop]

    for old in gone:
        old.close()

    return st


class _Store:
    """One song's bytes as far as they are in: a sparse file and the spans of it held. One
    download fills it (`_fill`), from where a reader last needed (`want`) to the end, then any
    gap left; a reader past what it is about to bring moves it."""

    def __init__(self, url: str, path: str) -> None:
        self.url, self.path = url, path
        self.out = open(path, "w+b")
        self.held: list[list[int]] = []         # sorted, merged [start, end) spans
        self.size: int | None = None
        self.ctype = ""
        self.err: tuple | None = None           # (HTTP status or None, what) of the download's end
        self.ranged = True                      # upstream answers ranges (else: piped as before)
        self.cv = threading.Condition()
        self.want = 0
        self.at: int | None = None              # where the download is now
        self.moved = False
        self.running = False
        self.readers = 0
        self.last_read = time.monotonic()
        self.dead = False
        self.t0 = time.monotonic()

    def close(self) -> None:
        with self.cv:
            self.dead = True

            self.cv.notify_all()

        try:
            self.out.close()
        except OSError:
            pass

        try:
            os.remove(self.path)
        except OSError:
            pass

    def run_from(self, a: int) -> int:
        """Bytes held in one run from `a` (0: `a` is not in). This, gap_from, _add and need: under `cv`."""
        for s0, s1 in self.held:
            if s0 <= a < s1:
                return s1 - a

            if s0 > a:
                break

        return 0

    def gap_from(self, a: int) -> tuple[int, int | None] | None:
        """The first missing span at or after `a`, then from 0: (start, end or None); None: all in."""
        end = self.size

        for start in ((a, 0) if a else (0,)):
            pos = start

            for s0, s1 in self.held:
                if s1 <= pos:
                    continue

                if s0 > pos:
                    return pos, s0

                pos = s1

            if end is None or pos < end:
                return pos, end

        return None

    def _add(self, a: int, n: int) -> None:
        spans = self.held + [[a, a + n]]

        spans.sort()

        merged = [spans[0]]

        for s0, s1 in spans[1:]:
            if s0 <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], s1)
            else:
                merged.append([s0, s1])

        self.held = merged

    def need(self, a: int) -> None:
        """A reader waits for byte `a`: the download brought here unless it is about to come."""
        self.last_read = time.monotonic()

        if self.dead:
            return

        if self.running and self.at is not None and self.at <= a <= self.at + NEAR:
            return

        if self.want != a or not self.running:
            self.want, self.moved = a, True

        if not self.running:
            self.running = True

            threading.Thread(target=self._fill, name="stream-relay-fill", daemon=True).start()

    def _gone(self) -> bool:
        return self.dead or (self.readers == 0 and time.monotonic() - self.last_read > 30.0)

    def _fill(self) -> None:
        """The download, on a thread of its own: gap by gap until all of it is in, or nobody reads."""
        tries = 0

        while True:
            with self.cv:
                self.moved = False
                gap = None if self.dead else self.gap_from(self.want)

                if gap is None:
                    self.running, self.at = False, None

                    if not self.dead and self.size is not None:
                        _note("relay-cached", bytes=self.size, took=round(time.monotonic() - self.t0, 2))

                    self.cv.notify_all()
                    return

                a, b = gap
                self.at = a

            rng = f"bytes={a}-" + (f"{b - 1}" if b is not None else "")

            try:
                r = _open_again(self.url, rng, "fill", self._gone)
            except Exception as e:                       # noqa: BLE001
                with self.cv:
                    code = e.code if isinstance(e, urllib.error.HTTPError) else None
                    self.err = (code, e)
                    self.running, self.at = False, None

                    self.cv.notify_all()

                return

            try:
                with self.cv:
                    if self.size is None:
                        self.size = _total(r)
                        self.ctype = r.headers.get("Content-Type") or "application/octet-stream"

                    if r.status != 206 and a > 0 or self.size is None:
                        self.ranged = False     # no ranges, or no size: piped as before
                        self.running, self.at = False, None

                        self.cv.notify_all()
                        return

                    self.err = None

                    self.cv.notify_all()

                pos, stop = _span(r)[0], (b if b is not None else self.size)

                while pos < stop:
                    try:
                        chunk = r.read(min(CHUNK, stop - pos))
                    except (OSError, http.client.HTTPException):
                        chunk = b""

                    if not chunk:
                        break

                    with self.cv:
                        if self.dead:
                            return

                        try:
                            self.out.seek(pos)
                            self.out.write(chunk)
                            self.out.flush()
                        except OSError as e:    # the disk is full: piped from here on, as without the cache
                            _note("relay-cache-off", err=repr(e)[:160])

                            self.ranged = False
                            self.running, self.at = False, None

                            self.cv.notify_all()
                            return

                        self._add(pos, len(chunk))
                        pos += len(chunk)

                        self.at = pos

                        self.cv.notify_all()
                        if self.moved or self.run_from(pos):
                            break               # a reader is elsewhere, or these bytes are in

                        if self.readers == 0 and time.monotonic() - self.last_read > IDLE:
                            self.running, self.at = False, None     # skipped: on again if asked

                            return

                if pos < stop and not self.moved and not self.run_from(pos):
                    tries += 1                  # cut short upstream: on from here
                    _note("relay-resume", at=pos, of=self.size, n=tries)
                    if tries > RESUMES:
                        with self.cv:
                            self.err = (None, "cut short")
                            self.running, self.at = False, None

                            self.cv.notify_all()

                        return

                    with self.cv:
                        self.want = pos
            finally:
                r.close()


def _range(text: str | None, size: int) -> tuple[int, int] | None:
    """(first, last) bytes a Range asks of a `size` file; None when it asks for none in it."""
    if not text:
        return 0, size - 1

    m = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", text)

    if not m or not (m[1] or m[2]):
        return 0, size - 1

    if not m[1]:
        n = int(m[2])

        return (max(0, size - n), size - 1) if n else None

    a = int(m[1])
    b = min(size - 1, int(m[2])) if m[2] else size - 1

    return (a, b) if a <= b else None


def _span(r) -> tuple[int, int | None]:
    """(first byte, last byte or None) of an upstream answer's body."""
    cr = r.headers.get("Content-Range") or ""

    if r.status == 206 and cr.startswith("bytes ") and "-" in cr:
        a, _, rest = cr[6:].partition("-")

        try:
            return int(a), int(rest.partition("/")[0])
        except ValueError:
            return 0, None

    n = r.headers.get("Content-Length")

    return 0, (int(n) - 1 if n and n.isdigit() else None)


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a) -> None:
        pass

    def do_HEAD(self) -> None:
        self._serve(False)

    def do_GET(self) -> None:
        self._serve(True)

    def _serve(self, body: bool) -> None:
        tok = self.path.rsplit("/", 1)[-1]
        url = _links.get(tok)

        if url is None:
            self.send_error(404)
            return

        st = _store(tok, url) if CACHE else None

        if st is not None:
            with st.cv:
                if not st.running:
                    st.err = None               # a new ask tries the download again

            try:
                if self._serve_kept(st, body):
                    return
            finally:
                with st.cv:
                    st.readers -= 1

        self._serve_piped(url, body)

    def _fail(self, st: "_Store", rng) -> None:
        """The download failed before this read had an answer: as the piped way says it."""
        code, e = st.err
        a, tries = getattr(e, "age", None), getattr(e, "tries", 1)
        more = {"age": round(a, 2)} if a is not None else {}

        if self._gone():
            _note("relay-left", range=rng, err=f"status {code}" if code else repr(e)[:120], tries=tries, **more)

            self.close_connection = True

            return

        _note("relay-open-failed", range=rng, err=f"status {code}" if code else repr(e)[:160], tries=tries, **more)
        with st.cv:
            st.err = None                       # the next ask tries again

        try:
            if code:
                self.send_response(code)        # a stale link: Qt errors and the player fetches anew
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_error(502)
        except OSError:
            pass

        self.close_connection = True

    def _wait_for(self, st: "_Store", a: int) -> bool:
        """Until byte `a` is in (True), or the download failed, the reader left or READ_WAIT
        went by (False). Under st.cv."""
        until = time.monotonic() + READ_WAIT

        while not st.run_from(a):
            if st.dead or st.err is not None or not st.ranged or (st.size is not None and a >= st.size):
                return False

            st.need(a)
            st.cv.wait(0.25)
            if time.monotonic() > until or self._gone():
                return False

        return True

    def _serve_kept(self, st: "_Store", body: bool) -> bool:
        """The answer from the kept bytes; False when this link is to be piped instead (upstream
        takes no ranges), with nothing sent."""
        rng = self.headers.get("Range")
        m = re.match(r"\s*bytes=(\d+)-", rng or "")
        first = int(m[1]) if m else 0

        with st.cv:
            if st.size is None and st.err is None:
                st.need(first)                  # the first ask: the size comes with its answer

                until = time.monotonic() + READ_WAIT

                while st.size is None and st.err is None and st.ranged and not st.dead:
                    if not st.running:
                        st.need(first)          # refused, and another reader took the answer: asked again

                    st.cv.wait(0.25)
                    if time.monotonic() > until or self._gone():
                        break

            if not st.ranged:
                return False

            if st.size is None:
                if st.err is not None:
                    self._fail(st, rng)
                else:
                    _note("relay-left", range=rng, err="before the answer")

                    self.close_connection = True

                return True

            size, ctype = st.size, st.ctype
            span = _range(rng, size)

            # The first byte in before the answer: a link gone stale is told as its status
            # (the player fetches a new one), as the piped way did.
            if span is not None and body and not self._wait_for(st, span[0]):
                if not st.ranged:
                    return False

                if st.err is not None:
                    self._fail(st, rng)
                else:
                    self.close_connection = True

                return True

        try:
            if span is None:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()

                self.close_connection = True

                return True

            a, b = span

            self.send_response(206 if rng else 200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(b - a + 1))
            if rng:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")

            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Connection", "close")
            self.end_headers()
        except OSError:
            self.close_connection = True

            return True

        if not body:
            self.close_connection = True

            return True

        pos = a

        # Unbuffered: a buffered reader reads ahead into the file's holes and later hands
        # those zeros out as the song (seen in test_stream_relay).
        with open(st.path, "rb", buffering=0) as f:
            while pos <= b:
                with st.cv:
                    if not self._wait_for(st, pos):
                        if st.err is not None:
                            _note("relay-dropped", at=pos, of=size, err=str(st.err[1])[:120])

                        break

                    n = min(st.run_from(pos), b + 1 - pos, CHUNK)
                    st.last_read = time.monotonic()

                f.seek(pos)

                chunk = f.read(n)

                if not chunk:
                    break

                try:
                    self.wfile.write(chunk)
                except OSError:
                    break                       # Qt or ffmpeg let go: a seek, a stop, another song

                pos += len(chunk)

        if pos > b:
            self._linger()

        self.close_connection = True

        return True

    def _serve_piped(self, url: str, body: bool) -> None:
        """Upstream straight to the player, as before the cache (and still where it cannot be)."""
        rng = self.headers.get("Range")

        try:
            r = _open_again(url, rng, "open", self._gone)
        except urllib.error.HTTPError as e:
            a, tries = getattr(e, "age", None), getattr(e, "tries", 1)
            more = {"age": round(a, 2)} if a is not None else {}

            if self._gone():                            # moved on while its link was waited for
                _note("relay-left", range=rng, err=f"status {e.code}", tries=tries, **more)

                self.close_connection = True

                return

            _note("relay-open-failed", range=rng, err=f"status {e.code}", tries=tries, **more)
            try:
                self.send_response(e.code)              # a stale link: Qt errors and the player fetches anew
                self.send_header("Content-Length", "0")
                self.end_headers()
            except OSError:
                self.close_connection = True

            return
        except Exception as e:                           # noqa: BLE001
            _note("relay-open-failed", range=rng, err=repr(e)[:160])
            try:
                self.send_error(502)
            except OSError:
                self.close_connection = True

            return

        try:
            try:
                self.send_response(r.status)
                for h in ("Content-Type", "Content-Length", "Content-Range", "Last-Modified"):
                    if r.headers.get(h):
                        self.send_header(h, r.headers[h])

                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Connection", "close")
                self.end_headers()
            except OSError:                              # hung up while its link was waited for
                _note("relay-left", range=rng, err="before the answer")

                self.close_connection = True

                return

            if body and self._pipe(r, url):
                r.close()
                self._linger()
        finally:
            r.close()

        self.close_connection = True

    def _gone(self) -> bool:
        """Whether the player has hung up on this request (a skip, a stop): its socket reads
        as closed. Asked between asks for a just-made link, so a skipped song's wait ends."""
        try:
            ready, _, _ = select.select([self.connection], [], [], 0)

            return bool(ready) and not self.connection.recv(1, socket.MSG_PEEK)
        except (OSError, ValueError):
            return True

    def _linger(self) -> None:
        """Held open, half-closed, until the player hangs up. A closed socket's unsent bytes are
        dropped by the kernel once a paused player has not read for ~6 minutes (measured 2026-10-27)."""
        try:
            self.connection.shutdown(socket.SHUT_WR)
            self.connection.settimeout(LINGER)
            while self.connection.recv(1 << 12):
                pass
        except OSError:
            pass

    def _pipe(self, r, url: str) -> bool:
        """Upstream to the player; True when the whole body was handed over."""
        pos, end = _span(r)
        resumes = 0

        while True:
            try:
                chunk = r.read(CHUNK)
            except (OSError, http.client.HTTPException):
                chunk = b""

            if chunk:
                try:
                    self.wfile.write(chunk)
                except OSError:
                    _note("relay-dropped", at=pos, of=None if end is None else end + 1)
                    return False                        # Qt let go: a seek, a stop, another song

                pos += len(chunk)
                continue

            if end is None or pos > end:
                return True

            resumes += 1
            _note("relay-resume", at=pos, of=end + 1, n=resumes)
            if resumes > RESUMES:
                return False

            r.close()
            try:
                r = _open_again(url, f"bytes={pos}-{end}", "resume")
            except Exception as e:                       # noqa: BLE001
                _note("relay-resume-failed", at=pos, err=repr(e)[:160])
                return False

            if r.status != 206 or _span(r)[0] != pos:
                _note("relay-resume-failed", at=pos, err=f"status {r.status}")
                r.close()
                return False


def _port() -> int:
    with _lock:
        if _server[0] is None:
            try:
                s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
            except OSError as e:
                _note("relay-off", err=repr(e)[:160])
                return 0

            s.daemon_threads = True

            threading.Thread(target=s.serve_forever, name="stream-relay", daemon=True).start()

            _server[0] = s

        return _server[0].server_address[1]


def wrap(url: str) -> str:
    """The link Qt is given for `url`: through the relay when it is on, `url` itself otherwise."""
    if not ON or not url.startswith("https://"):
        return url

    port = _port()

    if not port:
        return url

    with _lock:
        tok = _tokens.get(url)

        if tok is None:
            tok = secrets.token_hex(8)
            _tokens[url], _links[tok] = tok, url

            while len(_links) > KEEP:
                old = next(iter(_links))

                _tokens.pop(_links.pop(old), None)

    return f"http://127.0.0.1:{port}/s/{tok}"


def unwrap(url: str) -> str:
    """The upstream link behind a relayed one (anything else unchanged)."""
    if url.startswith("http://127.0.0.1:") and "/s/" in url:
        return _links.get(url.rsplit("/", 1)[-1], url)

    return url
