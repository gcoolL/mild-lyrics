"""Recognise by sound: a song a player gives no usable name for, named from ten seconds of what
it plays by Shazam's lookup. Notes: docs/notes/mild-lyrics/music/recognise.md."""

from __future__ import annotations

import base64
import gzip
import json
import math
import struct
import threading
import time
import urllib.error
import urllib.request
import uuid
import zlib

from PyQt6.QtCore import QObject, pyqtSignal

SR = 16000              # what a signature is made of
TAKE = 10.0             # seconds of sound in one question
QUIET = 0.004           # RMS under this is silence
QUIET_FOR = 1.5         # this long under it is a gap between two songs
ASK_GAP = 30.0          # seconds between two questions, at least
HAND_GAP = 8.0          # ... and between two asked for by hand
REST = 900.0            # no question by itself for this long after Shazam says too many (429)
OFF_BY = 1.5            # a player this far from where Shazam heard the song is moved onto the song's clock
STREAM = 1200.0         # a player with no length, or one this long, is a stream: its place is not the song's
TIMEOUT = 8.0
MAX_SKEW = 1.5e-3       # a match stretched in time or pitch by more is taken as no match
URL = ("https://amp.shazam.com/discovery/v5/en-US/GB/iphone/-/tag/{a}/{b}?sync=true&webv3=true"
       "&sampling=true&connected=&shazamapiversion=v3&sharehub=true&hubv5minorversion=v5.1"
       "&hidelb=true&video=v3")
HEADERS = {"X-Shazam-Platform": "IPHONE", "X-Shazam-AppVersion": "14.1.0", "Accept": "*/*",
           "Accept-Language": "en-US", "Accept-Encoding": "gzip", "Content-Type": "application/json",
           "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 6.0.1; SM-G920F Build/MMB29K)"}

# The signature's shape (after SongRec's description of it): 2048-sample Hann frames every 128
# samples, peaks kept in four bands.
FRAME, STEP, BINS, RING = 2048, 128, 1025, 256
# Before that, each band is brought to one loudness (`even`): over 7 frames of 16 ms, and 9 bins of 15.6 Hz.
EVEN_FRAME, EVEN_FRAMES, EVEN_BINS, EVEN_FLOOR = 1024, 7, 9, 0.5
BANDS = (250.0, 520.0, 1450.0, 3500.0, 5500.0)
NEAR = (-10, -7, -4, -3, 1, 2, 5, 8)
OTHER = (-53, -45, 165, 172, 179, 186, 193, 200, 214, 221, 228, 235, 242, 249)


def resample(x, rate: int):
    """`x` at `rate` as float32 at SR, band-limited (the spectrum cut, not samples dropped)."""
    import numpy as np

    x = np.asarray(x, np.float32)

    if rate == SR or not len(x):
        return x

    m = int(round(len(x) * SR / rate))
    spec = np.fft.rfft(x)
    keep = min(len(spec), m // 2 + 1)
    out = np.fft.irfft(spec[:keep], m) * (m / len(x))

    return out.astype(np.float32)


def even(x):
    """`x` with every narrow band brought to the same loudness from moment to moment, so a song under
    somebody talking keeps its peaks: the talker's are brought down, and between words, and in the bands
    the voice is not in, the song's come up. What is far under the rest is left there (EVEN_FLOOR)."""
    import numpy as np

    x = np.asarray(x, np.float64)
    n, hop = EVEN_FRAME, EVEN_FRAME // 4

    if len(x) < n:
        return x

    win = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)
    pad = np.concatenate([np.zeros(n), x, np.zeros(n)])
    spec = np.fft.rfft(np.lib.stride_tricks.sliding_window_view(pad, n)[::hop] * win, axis=1)
    power = spec.real ** 2 + spec.imag ** 2
    around = power

    for axis, wide in ((0, EVEN_FRAMES), (1, EVEN_BINS)):       # the mean over the frames and bins around each
        edge = [(0, 0), (0, 0)]
        edge[axis] = (wide // 2 + 1, wide // 2)
        run = np.cumsum(np.pad(around, edge, mode="edge"), axis=axis)
        around = (np.take(run, range(wide, run.shape[axis]), axis) - np.take(run, range(run.shape[axis] - wide), axis)) / wide

    spec /= np.sqrt(np.maximum(around, 0) + np.median(power) * EVEN_FLOOR + 1e-12)

    parts = np.fft.irfft(spec, n, axis=1) * win
    out = np.zeros((len(parts) + 3) * hop)

    for q in range(4):                                          # four frames lie over every sample
        out[q * hop: q * hop + len(parts) * hop] += parts[:, q * hop: (q + 1) * hop].ravel()

    out = out[n: n + len(x)]
    top = np.abs(out).max(initial=0.0)

    return (out * (0.95 / top) if top > 0 else out).astype(np.float32)


def peaks(x) -> dict[int, list[tuple[int, int, int]]]:
    """{band: [(frame, magnitude, bin*64)]} for mono float samples at SR in -1..1."""
    import numpy as np

    pcm = np.clip(np.asarray(x, np.float64) * 32768.0, -32768, 32767).astype(np.int16).astype(np.float64)
    n = len(pcm) // STEP

    if n < 50:
        return {}

    pad = np.concatenate([np.zeros(FRAME - STEP), pcm[: n * STEP]])
    win = np.hanning(FRAME + 2)[1:-1]
    fft_ring = np.zeros((RING, BINS))
    spread = np.zeros((RING, BINS))
    out: dict[int, list] = {}
    near = np.array(NEAR)
    bins = np.arange(10, 1015)

    for k in range(n):
        spec = np.fft.rfft(pad[k * STEP: k * STEP + FRAME] * win)
        mag = np.maximum((spec.real ** 2 + spec.imag ** 2) / (1 << 17), 1e-10)
        fft_ring[k % RING] = mag
        s = mag.copy()
        s[:1023] = np.maximum(np.maximum(mag[:1023], mag[1:1024]), mag[2:1025])
        top = s

        for back in (1, 3, 6):                  # a peak also shades the frames just before it
            row = spread[(k - back) % RING]

            np.maximum(row, top, out=row)

            top = row

        spread[k % RING] = s
        done = k + 1

        if done < 46:
            continue

        f46 = fft_ring[(done - 46) % RING]
        s49 = spread[(done - 49) % RING]
        v = f46[bins]
        ok = (v >= 1 / 64) & (v >= s49[bins - 1])

        if not ok.any():
            continue

        b = bins[ok]
        around = s49[b[:, None] + near[None, :]].max(axis=1)
        louder = f46[b] > around
        b, around = b[louder], around[louder]

        if not len(b):
            continue

        rest = np.max([spread[(done + o) % RING][b - 1] for o in OTHER], axis=0)
        b = b[f46[b] > np.maximum(rest, around)]

        for i in b:
            i = int(i)
            m = math.log(max(1 / 64, f46[i])) * 1477.3 + 6144
            lo = math.log(max(1 / 64, f46[i - 1])) * 1477.3 + 6144
            hi = math.log(max(1 / 64, f46[i + 1])) * 1477.3 + 6144
            bend = m * 2 - lo - hi

            if bend <= 0:
                continue

            at = i * 64 + (hi - lo) * 32 / bend
            hz = at * (SR / 2 / 1024 / 64)

            if hz < BANDS[0] or hz > BANDS[-1]:
                continue

            band = 0 if hz < BANDS[1] else 1 if hz < BANDS[2] else 2 if hz < BANDS[3] else 3

            out.setdefault(band, []).append((done - 46, int(m), int(at)))

    return out


def pack(found: dict[int, list], samples: int) -> bytes:
    """The peaks as the signature file Shazam's lookup reads."""
    body = b""

    for band in sorted(found):
        buf, last = b"", 0

        for frame, mag, at in found[band]:
            if frame - last >= 255:
                buf += b"\xff" + struct.pack("<I", frame)

                last = frame

            buf += struct.pack("<BHH", frame - last, mag & 0xFFFF, at & 0xFFFF)

            last = frame

        body += struct.pack("<II", 0x60030040 + band, len(buf)) + buf + b"\0" * (-len(buf) % 4)

    size = len(body) + 8
    rest = struct.pack("<II3II2III", size, 0x94119C00, 0, 0, 0, 3 << 27, 0, 0,
                       int(samples + SR * 0.24), (15 << 19) + 0x40000)

    rest += struct.pack("<II", 0x40000000, size) + body
    return struct.pack("<II", 0xCAFE2580, zlib.crc32(rest) & 0xFFFFFFFF) + rest


def signature(x) -> tuple[bytes, int]:
    """(signature, samples it covers) for mono float samples at SR; (b"", 0) with nothing in it."""
    found = peaks(x)

    if sum(len(v) for v in found.values()) < 20:
        return b"", 0

    n = len(x) // STEP * STEP

    return pack(found, n), n


def read_answer(got: dict) -> dict | None:
    """Shazam's answer as {title, artist, isrc, offset, key}, or None for no (sure) match."""
    track = got.get("track") if isinstance(got, dict) else None
    matches = got.get("matches") if isinstance(got, dict) else None

    if not isinstance(track, dict) or not matches or not isinstance(matches[0], dict):
        return None

    m = matches[0]

    try:
        skew = max(abs(float(m.get("timeskew") or 0)), abs(float(m.get("frequencyskew") or 0)))
        offset = float(m.get("offset") or 0)
    except (TypeError, ValueError):
        return None

    title, artist = str(track.get("title") or "").strip(), str(track.get("subtitle") or "").strip()

    if not title or not artist or skew > MAX_SKEW:
        return None

    return {"title": title, "artist": artist, "isrc": str(track.get("isrc") or "").upper(),
            "offset": offset, "key": str(track.get("key") or "")}


def ask(sig: bytes, samples: int, timeout: float = TIMEOUT) -> tuple[dict | None, str]:
    """One question, never repeated: (answer or None, why not: "" for a plain no match)."""
    body = json.dumps({"timezone": "Europe/London", "context": {}, "geolocation": {},
                       "signature": {"uri": "data:audio/vnd.shazam.sig;base64," + base64.b64encode(sig).decode(),
                                     "samplems": int(samples / SR * 1000)},
                       "timestamp": int(time.time() * 1000)}).encode()
    req = urllib.request.Request(URL.format(a=str(uuid.uuid4()).upper(), b=str(uuid.uuid4()).upper()),
                                 data=body, headers=HEADERS, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(2_000_000)

            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)

        return read_answer(json.loads(raw.decode("utf-8"))), ""
    except urllib.error.HTTPError as e:
        return None, f"Shazam answered {e.code}"
    except (OSError, ValueError, EOFError) as e:
        return None, f"Shazam was not reached ({e.__class__.__name__})"


class Ear(QObject):
    """Keeps the newest TAKE seconds the tap hears and, when `want` is set, asks once about them.
    `named(want, answer or None, why)` comes back on the GUI thread's queue."""
    named = pyqtSignal(object, object, str)

    def __init__(self, asker=ask) -> None:
        super().__init__()

        self.asker = asker
        self.lock = threading.Lock()
        self.rate = 22050
        self._parts: list = []          # (samples, mono at their end)
        self._held = 0                  # samples in _parts
        self._quiet = 0.0               # seconds of silence running
        self.fresh = True               # sound began after a silence and has not been asked about
        self.want = None                # what the answer is for (the window's key), or None
        self.hand = False               # asked for by hand: the gap between questions is shorter
        self.busy = False
        self.asked_at = 0.0
        self.rest_until = 0.0

    def clear(self) -> None:
        with self.lock:
            self._parts, self._held, self._quiet, self.fresh = [], 0, 0.0, True

    def feed(self, x, t: float) -> None:
        """The tap's thread: `x` mono float at self.rate, ending at mono time `t`."""
        import numpy as np

        if not len(x):
            return

        loud = float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) >= QUIET

        with self.lock:
            if loud:
                self._quiet = 0.0
            else:
                self._quiet += len(x) / self.rate
                if self._quiet >= QUIET_FOR:    # a gap: what was heard before it is another song
                    self._parts, self._held, self.fresh = [], 0, True

                    return

            self._parts.append((np.array(x, np.float32), t))
            self._held += len(x)

            most = int(self.rate * (TAKE + 2.0))

            while self._held - len(self._parts[0][0]) >= most:
                self._held -= len(self._parts.pop(0)[0])

            ready = (self.want is not None and not self.busy and self._held >= int(self.rate * TAKE)
                     and time.monotonic() - self.asked_at >= (HAND_GAP if self.hand else ASK_GAP)
                     and (self.hand or time.monotonic() >= self.rest_until))

            if not ready:
                return

            x = np.concatenate([p for p, _t in self._parts])[-int(self.rate * TAKE):]
            end, want = self._parts[-1][1], self.want
            self.busy, self.want, self.hand, self.fresh = True, None, False, False
            self.asked_at = time.monotonic()

        threading.Thread(target=self._ask, args=(x, end, want, self.rate), name="recognise",
                         daemon=True).start()

    def _ask(self, x, end: float, want, rate: int) -> None:
        got, why = None, ""

        try:
            sig, n = signature(even(resample(x, rate)))

            if sig:
                got, why = self.asker(sig, n)

                if got is not None:
                    got["began"] = end - len(x) / rate      # mono time of the sample's first moment
            else:
                why = "nothing to hear"
        except Exception as e:                              # noqa: BLE001
            why = f"recognising failed ({e!r})"[:120]

        if why.endswith(" 429"):
            self.rest_until = time.monotonic() + REST
            why = "Shazam is taking no more questions for now"

        self.busy = False

        self.named.emit(want, got, why)
