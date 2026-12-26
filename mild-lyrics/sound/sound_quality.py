"""What a song's audio really is: its codec, with bit depth and sample rate where nothing was
thrown away, else its bitrate. Notes: docs/notes/mild-lyrics/local_player.md, 2026-12-21."""

from __future__ import annotations

import functools
import os
import threading
import urllib.parse

LOSSLESS = {"FLAC", "ALAC", "WAV", "AIFF", "WMA Lossless"}
# by the class mutagen opens the file as, whatever its name ends in
KINDS = {"MP3": "MP3", "EasyMP3": "MP3", "FLAC": "FLAC", "OggFLAC": "FLAC", "OggVorbis": "Vorbis", "OggOpus": "Opus",
         "WAVE": "WAV", "AIFF": "AIFF", "AAC": "AAC", "ASF": "WMA"}
MP4 = {"mp4a.40.5": "HE-AAC", "mp4a.40.29": "HE-AAC", "alac": "ALAC", "ac-3": "Dolby Digital",
       "ec-3": "Dolby Digital Plus", "fLaC": "FLAC", "Opus": "Opus", "opus": "Opus"}
_seen: dict[str, dict] = {}
_lock = threading.Lock()


def _tag_bytes(f) -> int:
    """About how much of a file is its tags, a cover mostly: not sound, so not bitrate."""
    n = 0

    try:
        for _k, v in f.tags.items() if hasattr(f.tags, "items") else f.tags or ():
            for x in v if isinstance(v, list) else [v]:
                if isinstance(x, (str, bytes)):
                    n += len(x)
    except Exception:                                    # noqa: BLE001
        pass

    return n


def of(f, path, size: int = 0) -> dict:
    """{"codec", "kbps", "rate", "bits"} of a file mutagen has open; {} when it cannot say.
    `size`: its bytes, for one that is not on this disk."""
    info = getattr(f, "info", None)

    if info is None:
        return {}

    said = str(getattr(info, "codec", "") or "")
    codec = KINDS.get(type(f).__name__) or MP4.get(said) or ("AAC" if said.startswith("mp4a") else "")

    if codec == "WMA" and "lossless" in str(getattr(info, "codec_name", "")).lower():
        codec = "WMA Lossless"

    if not codec:
        return {}

    kbps = float(getattr(info, "bitrate", 0) or 0) / 1000
    secs = float(getattr(info, "length", 0) or 0)

    if secs > 0 and (not kbps or codec in ("Vorbis", "Opus")):      # Vorbis names the rate it aimed at, not its own
        try:
            kbps = max(0, (size or os.path.getsize(path)) - _tag_bytes(f)) * 8 / 1000 / secs
        except OSError:
            pass

    out = {"codec": codec, "kbps": round(kbps),
           "rate": 48000 if codec == "Opus" else int(getattr(info, "sample_rate", 0) or 0)}

    if codec in LOSSLESS:
        out["bits"] = int(getattr(info, "bits_per_sample", 0) or getattr(info, "sample_size", 0) or 0)

    return out


def of_size(ext: str, size: float, secs: float) -> dict:
    """A kept copy's, from its size and length alone: hundreds are listed at once."""
    codec = {".m4a": "AAC", ".mp4": "AAC", ".webm": "Opus", ".opus": "Opus", ".mp3": "MP3"}.get(ext.lower(), "")

    return {"codec": codec, "kbps": round(size * 8 / 1000 / secs)} if codec and size and secs else {}


@functools.lru_cache(maxsize=64)
def of_link(url: str) -> dict:
    """A stream's, from what its link says of itself; {} where it says nothing."""
    u = urllib.parse.urlsplit(url or "")

    if (u.hostname or "").endswith(".googlevideo.com"):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        codec = {"audio/mp4": "AAC", "audio/webm": "Opus"}.get(q.get("mime", ""), "")

        try:
            return {"codec": codec, "kbps": round(int(q["clen"]) * 8 / 1000 / float(q["dur"]))} if codec else {}
        except (KeyError, ValueError, ZeroDivisionError):
            return {"codec": codec} if codec else {}

    if (u.hostname or "").endswith(".bcbits.com") and "/mp3-128/" in u.path:
        return {"codec": "MP3", "kbps": 128}

    return {}


def look(path: str) -> dict:
    """A file's, read on a thread the first time; {} until it is known (and for a link)."""
    if str(path).startswith(("http://", "https://")):
        return of_link(str(path))

    got = _seen.get(path)

    if got is None:
        with _lock:
            if path in _seen:
                return _seen[path]

            if len(_seen) > 500:
                _seen.clear()

            got = _seen[path] = {}

        def run() -> None:
            try:
                import mutagen

                _seen[path] = of(mutagen.File(path), path)
            except Exception:                            # noqa: BLE001
                pass

        threading.Thread(target=run, daemon=True, name="sound-quality").start()

    return got


def read(path: str) -> dict:
    """look(), read here and now (only the file's headers): for a song handed to another device."""
    if str(path).startswith(("http://", "https://")):
        return of_link(str(path))

    got = _seen.get(path)

    if got:
        return got

    try:
        import mutagen

        got = of(mutagen.File(path), path)
    except Exception:                                    # noqa: BLE001
        return {}

    _seen[path] = got

    return got


def said(q: dict | None, sep: str = " ", full: bool = False) -> str:
    """"FLAC 24-bit / 96 kHz", "MP3 320 kbps"; `full`: the bitrate and the sample rate both."""
    if not q or not q.get("codec"):
        return ""

    kbps = f"{q['kbps']:,} kbps" if q.get("kbps") else ""
    rate = f"{q['rate'] / 1000:g} kHz" if q.get("rate") else ""

    if q["codec"] in LOSSLESS:
        depth = " / ".join(x for x in (f"{q['bits']}-bit" if q.get("bits") else "", rate) if x)
        bits = [depth, kbps] if full else [depth or kbps]
    else:
        bits = [kbps, rate] if full else [kbps]

    return sep.join(x for x in (q["codec"], *bits) if x)


def rank(q: dict | None) -> tuple:
    """For sorting: lossless above the rest, then by depth and sample rate, or by bitrate."""
    if not q or not q.get("codec"):
        return (0,)

    if q["codec"] in LOSSLESS:
        return (2, q.get("bits") or 0, q.get("rate") or 0, q["codec"])

    return (1, q.get("kbps") or 0, q.get("rate") or 0, q["codec"])
