"""A video's file index, and which pieces of it a song needs."""

from __future__ import annotations

import hashlib
import json
import re
import struct

from . import common
from .common import _squash, DRIFT

SPEED = 2.0                # MB/s a download may take (Settings ▸ Background ▸ Video download speed)
KEEP_BYTES = 600 * 2 ** 20 # the videos folder is kept under this, oldest first, never the wanted ones
CHUNK = 2 ** 20            # one ranged request; googlevideo cuts long unranged reads short

FEAT = re.compile(r"\s*[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]|\s+(?:feat\.?|ft\.?|featuring)\s.*$", re.I)


def song_key(title: str, artist: str) -> str:
    """What a song's pick is kept under: its name, since the next song has no track id yet. Not its
    credits: the queue says "Mansion", and once playing the catalogue's "Mansion (feat. Fleurie)"."""
    return f"{_squash(FEAT.sub('', title or '') or title)}|{_squash((artist or '').split(',')[0])}"


REFILL = 1.5               # a hole between stretches this short is filled with footage shown twice, not faded
HEAD = 64 * 1024           # first ask for a video's head: its moov and segment index (sidx)
GROUP = 8 * 2 ** 20        # needed segments next to each other are asked for together, up to this


def index_of(head: bytes):
    """A fragmented MP4's segments, read off its head's sidx: [(t0, t1, byte0, byte1)]. An int
    when the head must be that long to hold it; None when there is no index to read."""
    off = 0

    while off + 8 <= len(head):
        size, typ = struct.unpack(">I4s", head[off:off + 8])
        hdr = 8

        if size == 1:
            if off + 16 > len(head):
                return off + 16

            size, hdr = struct.unpack(">Q", head[off + 8:off + 16])[0], 16

        if size < hdr or typ in (b"moof", b"mdat"):
            return None

        if typ == b"sidx":
            if off + size > len(head):
                return off + size

            b = head[off + hdr:off + size]
            scale = struct.unpack(">I", b[8:12])[0]

            if b[0] == 0:
                early, first = struct.unpack(">II", b[12:20])
                p = 20
            else:
                early, first = struct.unpack(">QQ", b[12:28])
                p = 28

            count = struct.unpack(">H", b[p + 2:p + 4])[0]

            p += 4
            if not scale or len(b) < p + 12 * count:
                return None

            at, t, segs = off + size + first, early / scale, []

            for _ in range(count):
                ref, dur, _sap = struct.unpack(">III", b[p:p + 12])

                p += 12
                if ref >> 31:                            # an index of indexes: not read
                    return None

                n = ref & 0x7FFFFFFF

                segs.append((t, t + dur / scale, at, at + n))

                t, at = t + dur / scale, at + n

            return segs or None

        off += size

    return off + 8 + 4096


def pieces(runs: list, song_len: float, video_len: float) -> list:
    """The song's seconds in order as [(a, b, shift)], shift None where the video has nothing.
    Between two stretches it switches half way, as shift_at() does, but fills only with footage
    no stretch shows itself (a short film's re-edit), unless that leaves a hole under REFILL."""
    rs = sorted(runs, key=lambda r: r[0])
    spans, a = [], 0.0                                   # [a, b, shift, its own first, last]

    for r, b in zip(rs, [(r[1] + q[0]) / 2 for r, q in zip(rs, rs[1:])] + [song_len]):
        b = min(b, song_len)

        if b > a:
            if spans and abs(spans[-1][2] - r[2]) < 1e-3:
                spans[-1][1], spans[-1][4] = b, r[1]
            else:
                spans.append([a, b, r[2], r[0], r[1]])

            a = b

    own = [(f + d, l + d) for _a, _b, d, f, l in spans]
    shown, heads = [], []                                # fills given out so far: lead-ins first, in song order

    for i, s in enumerate(spans):                        # (a film's run into a verse is that verse's, not
        a, d, f = s[0], s[2], min(max(s[3], s[0]), s[1])  # the last one's tail: Thriller 2:26)

        for v0, v1 in [v for k, v in enumerate(own) if k != i] + shown:
            if v0 < f + d and v1 > a + d:
                a = max(a, min(f, v1 - d))

        heads.append(a)
        shown.append((a + d, f + d))

    for i, s in enumerate(spans):
        b, d, l = s[1], s[2], max(min(s[4], s[1]), s[0])

        for v0, v1 in [v for k, v in enumerate(own) if k != i] + shown[:i] + shown[i + 1:]:
            if v0 < b + d and v1 > l + d:
                b = min(b, max(l, v0 - d))

        s.append((heads[i], b))
        shown.append((l + d, b + d))

    for p, q in zip([None] + spans, spans + [None]):     # a short hole is filled after all
        lo, hi = (p[5][1] if p else 0.0), (q[5][0] if q else song_len)

        if 0.0 < hi - lo < REFILL:
            if p:
                p[5] = (p[5][0], p[1])

            if q:
                q[5] = (q[0], q[5][1])

    out: list = []

    def put(a, b, d):
        if b - a <= 1e-3:
            return

        if out and d is None and out[-1][2] is None:
            out[-1] = (out[-1][0], b, None)
        else:
            out.append((a, b, d))

    for a0, b0, d, _f, _l, (a, b) in spans:
        put(a0, a, None)

        lo, hi = max(a, -d), (min(b, video_len - d) if video_len else b)

        if hi - lo < 0.1:
            put(a, b, None)
        else:
            put(a, lo, None)
            put(lo, hi, d)
            put(hi, b, None)

        put(b, b0, None)

    return [(round(a, 3), round(b, 3), None if d is None else round(d, 3)) for a, b, d in out]


def covered(ps: list) -> list:
    """The song's stretches the video has a picture for."""
    return [(a, b) for a, b, d in ps if d is not None]


def cuts_of(ps: list) -> list:
    """Where the picture jumps (two stretches meet, more than DRIFT apart): an effect goes there."""
    return [p[1] for p, q in zip(ps, ps[1:]) if p[2] is not None and q[2] is not None and abs(p[2] - q[2]) > DRIFT]


def needed(segs: list, ps: list) -> list[int]:
    """Which segments hold the video the song uses."""
    spans = [(a + d - 0.05, b + d + 0.05) for a, b, d in ps if d is not None]

    return [i for i, (t0, t1, _b0, _b1) in enumerate(segs) if any(t0 < hi and t1 > lo for lo, hi in spans)]


def song_order(segs: list, ps: list, idx: list, start: float = 0.0) -> list[int]:
    """Segments `idx` in the order the song reaches them from `start` on; those it has passed last."""
    end = ps[-1][1] if ps else 0.0

    def when(i):
        t0, t1 = segs[i][0], segs[i][1]
        spans = [(max(a, t0 - d - 0.05), min(b, t1 - d + 0.05)) for a, b, d in ps if d is not None]
        spans = [(lo, hi) for lo, hi in spans if hi > lo]                  # (as needed() reaches)
        later = [max(lo, start) for lo, hi in spans if hi > start]

        return min(later) if later else end + min((lo for lo, _hi in spans), default=0.0)

    return sorted(idx, key=when)


HEAD_GAIN = 12.0           # a head file only when the whole one is further off than this (seconds)
HEAD_PAST = 10.0           # ...and it runs this far past where the song should be once the whole one is up


def head_plan(segs: list, ps: list, want: list, start: float, rate: float, build_rate: float) -> float | None:
    """The song's second a head file should end at, so the whole file is built before the song gets
    there, at `rate` bytes/s and `build_rate` build seconds per song second; None: not worth one."""
    end = ps[-1][1] if ps else 0.0
    whole = sum(segs[i][3] - segs[i][2] for i in want) / max(1.0, rate) + build_rate * end
    stop = start + 1.25 * whole + HEAD_PAST

    return round(stop, 3) if whole >= HEAD_GAIN and stop < end - HEAD_PAST else None


def clip(ps: list, a: float, b: float) -> list:
    """`ps` cut to the song's [a, b], black before `a` (a song-clock file starts at the song's 0)."""
    out = [(0.0, round(a, 3), None)] if a > 1e-3 else []

    for p, q, d in ps:
        lo, hi = max(p, a), min(q, b)

        if hi - lo > 1e-3:
            out.append((round(lo, 3), round(hi, 3), d))

    return out


def plan_key(vid: str, ps: list) -> str:
    made = ps if common.WIDE == 640 else [common.WIDE, ps]             # a file built smaller is not this one

    return f"{vid}-" + hashlib.sha1(json.dumps(made).encode()).hexdigest()[:8]
