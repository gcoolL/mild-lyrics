"""What goes between paired devices: codes, sealing, and songs and lyrics as rows."""

from __future__ import annotations

import base64
import json
import time
import zlib

from online import listen_along as LN

KIND = b"connect"
PORT = 45261                # the beacons' UDP port, the same on every device
BEACON_MS = 3000            # a beacon this often while on
MAGIC = b"MLC1"
FRESH = 30.0                # seconds a beacon or a Worker message stays believable
OLD_KEYS = 4                # earlier keys kept, to bring a device along that missed a move
HAND_KEY_AGAIN = 600.0      # seconds one device is left alone after being handed the key (or tried)
HAND_KEY_WAIT = 20.0        # seconds a handover link waits for the other device
OTHER_FOR = 20.0            # seconds an address heard under another code stays in other_codes()
PEER_GONE = 12.0            # a LAN peer silent this long (no frame, no beacon) is gone
PING_MS = 4000              # LAN ping, for the clock and to notice a dead link
TICK_MS = 250
KEEP_ALIVE = 25.0           # the active device's state again after this long, on the LAN
SEND_GAP = 0.4              # seconds between two states, at least
JUMP = 0.2                  # a place this far from where the last state said: a seek
DRIFT = 0.08                # the place the others carry forward strays this far from ours: sent again
FRAME_MAX = 1 << 20
TEXT_MAX = 8 << 20          # lyrics a peer sends, unpacked: a small blob can hold gigabytes
ROWS = 30                   # songs of the queue sent along
CLOUD_MAX = 48 * 1024
CLOUD_BUDGET = 50           # messages a minute over the Worker (it closes a socket past 60)
SEEN = 256
HAND_WAIT = 20.0            # a song handed here that has not started by then is let go
HAND_SURE = 15.0            # a hand-off neither answered nor followed by a state by then: played on here
STALE = 70.0                # the device that plays, silent this long (KEEP_ALIVE missed twice): gone
IDLE_TAKE = 4.0             # playing here while the device said to play has been paused this long: ours
CUT = 120

_log = [None]


def note(event: str, **kw) -> None:
    if _log[0] is not None:
        try:
            _log[0](event, **kw)
        except Exception:                                   # noqa: BLE001
            pass


def _compact(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def wall() -> float:
    return time.time()


def song_key(title: str, artist: str) -> str:
    """The window's id for a song with no Spotify id (lyrics_gui.song_key, stream_source.song_key)."""
    import hashlib

    return hashlib.sha1(f"{title} {artist}".encode("utf-8")).hexdigest()[:22]


def code_of(key: bytes) -> str:
    return "ml-connect:" + LN.code_of(key)


def link_of(key: bytes) -> str:
    """The QR code's link: the Worker's page, which opens the phone app. The code rides after
    '#', which a browser never sends, so the Worker serving the page never sees it."""
    return f"{LN.DP.ART_HOST.rstrip('/')}/c#{LN.code_of(key)}"


def read_code(text: str) -> bytes | None:
    import re

    m = re.search(r"(?:ml-connect:|mild-lyrics://connect/?|/c#)([A-Za-z0-9_-]{43})", text or "")

    if not m:
        return None

    try:
        got = base64.urlsafe_b64decode(m.group(1) + "=")
    except ValueError:
        return None

    return got if len(got) == 32 else None


def seal(key: bytes, obj: dict) -> bytes:
    return LN.seal(key, _compact(obj), KIND)


def unseal(key: bytes, blob: bytes) -> dict | None:
    raw = LN.unseal(key, blob, KIND)

    try:
        got = json.loads(raw) if raw else None
    except ValueError:
        return None

    return got if isinstance(got, dict) else None


def pack_text(text: str) -> str:
    return base64.b64encode(zlib.compress(text.encode(), 9)).decode()


def unpack_text(z: str) -> str:
    try:
        unzip = zlib.decompressobj()
        text = unzip.decompress(base64.b64decode(z), TEXT_MAX)

        return text.decode() if unzip.eof else ""
    except (ValueError, zlib.error):
        return ""


def doc_meta(body) -> dict:
    """A lyrics document's own fields besides its lines (source, writers, maker, how it was made),
    which TTML does not carry: sent beside it so the other device credits it the same way."""
    import lyric_doc as SPY

    out = {}

    for k, v in (SPY.payload(body).items() if body is not None else []):
        if k in ("Content", "Lines") or not isinstance(k, str):
            continue

        try:
            if len(json.dumps(v, ensure_ascii=False)) <= 4000:
                out[k] = v
        except (TypeError, ValueError):
            pass

    try:
        import lyric_sources as LS

        if body is not None and LS.spicy_made(body):
            out["_spicy"] = True       # the other end keeps Spicy Lyrics' terms too (no export)
    except Exception:                                    # noqa: BLE001
        pass

    return out


def same_credits(t: dict, title: str, artist: str) -> bool:
    """Whether a track credits the same people as a song asked for by name: its artists and any
    "(feat. X)" in the title (stream_source's own rule for telling a guest's version apart)."""
    import stream_source as SS

    have = SS._credits(t.get("artist") or "") | SS._feat_credits(t.get("title") or "")
    want = SS._credits(artist) | SS._feat_credits(title)

    return have == want


def song_row(t: dict) -> dict:
    """A song as it goes between devices: names, length and whichever ids it has."""
    row = {"t": str(t.get("title") or t.get("name") or "")[:CUT],
           "a": str(t.get("artist") or t.get("sub") or "")[:CUT],
           "l": str(t.get("album") or "")[:CUT],
           "len": round(float(t.get("ms") or 0) / 1000.0, 1)}

    for k, src in (("yt", "yt"), ("sp", "spotify"), ("isrc", "isrc")):
        v = str(t.get(src) or "")

        if v:
            row[k] = v

    art = str(t.get("art") or "")

    if art.startswith("https://") and len(art) <= 300:
        row["art"] = art

    # How the sender plays it: a stream plays as a stream on the other side, never as a file there.
    src = t.get("src") if t.get("lan") else ("s" if t.get("stream") else "f" if t.get("path") else "")

    if src in ("s", "f"):
        row["src"] = src

    return row
