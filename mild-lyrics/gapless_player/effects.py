"""Tempo, key and room as ffmpeg filters."""

from __future__ import annotations

import os
import subprocess
import threading

from sound import bibby as BB
from .tuning import _exe, _NO_WINDOW

# Off 1x, and in another key: Bibby (sound/bibby.py), on what ffmpeg decoded, its onsets where they
# belong. Switched off, or where it does not run, in ffmpeg's own filters:
# rubberband, pitch kept, else atempo. Where each puts an onset, measured offline
# 2026-12-10 (half level of 300 ms tone bursts, from 0 or after -ss, 44.1 or 48 kHz):
# rubberband 28 ms x (tempo - 1) of song away from it (8 ms early at 0.69x, 14 at 0.5x),
# atempo 16-20 ms early at any tempo. The shift _tempo() gives puts the clock there.
_STRETCH: list = []        # which of them, looked for once
_STRETCH_LOCK = threading.Lock()
_PREWARMED: list = []
# The rates a song may have on its way to Bibby: one above them comes down to the highest.
BIBBY_RATES = "aformat=sample_rates=" + "|".join(str(r) for r in (
    8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 64000, 88200, 96000, 176400, 192000, 352800, 384000))


def stretcher() -> str:
    """What other speeds and keys go through: "bibby", ffmpeg's "rubberband" or "atempo", or ""."""
    return "bibby" if BB.on() else _filter()


def _filter() -> str:
    """ffmpeg's time-stretch filter here: "rubberband", "atempo", or "" (asked of it once)."""
    with _STRETCH_LOCK:
        if not _STRETCH:
            found = ""

            try:
                out = subprocess.run([_exe(), "-hide_banner", "-filters"], capture_output=True,
                                     text=True, timeout=15, creationflags=_NO_WINDOW).stdout
                names = {w[1] for w in (ln.split() for ln in out.splitlines()) if len(w) > 2}
                found = next((n for n in ("rubberband", "atempo") if n in names), "")
            except (OSError, subprocess.SubprocessError):
                pass

            _STRETCH.append(found)

        return _STRETCH[0]


def prewarm() -> None:
    """Ask ffmpeg for its filters on a thread now, so the first slow-down does not wait for it.
    Once: the enhancer calls this on every change, a slider's drag included."""
    if _PREWARMED:
        return

    _PREWARMED.append(True)
    threading.Thread(target=stretcher, daemon=True, name="gapless-filters").start()


def pitched(key: float) -> tuple[str, float]:
    """In ffmpeg, whatever is chosen: (the -af that moves the sound `key` semitones at its own speed, seconds its onsets come
    early by), measured on noise and tone bursts at -6..6 (key_shift.md)."""
    r = 2.0 ** (key / 12.0)

    if _filter() == "rubberband":
        return f"rubberband=pitch={r:.6f}:pitchq=quality:channels=together", 0.0016 * key

    return (f"aresample=48000,asetrate={48000 * r:.0f},aresample=48000,atempo={1.0 / r:.6f}",
            0.018 + 0.0007 * key)


def _sound(tempo: float, key: float) -> tuple[list[str], float]:
    """(ffmpeg's filters for a tempo and a key, the clock's shift); none and 0 for a song as it is."""
    off = abs(tempo - 1.0) > 1e-6

    if (off or key) and BB.on():            # only its rate is ffmpeg's to see to
        return [BIBBY_RATES], 0.0

    af, shift = _tempo(tempo) if off else ("", 0.0)

    if not key:
        return [af] if off else [], shift

    alter, more = pitched(key)

    if off and _filter() == "rubberband":       # both in one pass
        return [alter.replace("rubberband=", f"rubberband=tempo={tempo:.6f}:", 1)], shift + more * tempo

    return ([af] if off else []) + [alter], shift + more * tempo


def _tempo(tempo: float) -> tuple[str, float]:
    """(the -af for `tempo`, seconds of song its onsets come early by: the clock's shift)."""
    if _filter() == "rubberband":
        # Both channels stretched together: apart (ffmpeg's default) they drift in phase, and
        # music slowed down swirled between the ears (12-12, reported from Linux).
        return f"rubberband=tempo={tempo:.6f}:channels=together", 0.028 * (1.0 - tempo)

    parts, t = [], tempo                # atempo: 0.5..2 per instance in older ffmpeg

    while t < 0.5:
        parts.append(0.5)
        t /= 0.5

    while t > 2.0:
        parts.append(2.0)
        t /= 2.0

    parts.append(t)
    return ",".join(f"atempo={p:.6f}" for p in parts), 0.017


# Headphone sound (2026-12-13), in ffmpeg's own filters, so in every build of it:
#   crossfeed: some of each side into the other, low end mostly: speakers' blend, no hard L/R.
#   spatial:   each side straight to its own ear, and to the other ear as around a real head
#              (MIT's KEMAR at 30 degrees: 0.25 ms later, its head shadow, 10-25 dB down) at half
#              strength; the whole EQ'd so a centred sound is flat (+1.3/-1.9 dB), a hard-panned
#              one within ~2 dB at its own ear. hrtf/, 48 kHz, 4 channels: FL>L, FL>R, FR>L, FR>R.
# The headphone filter takes ~5.8 dB off: SPACE_GAIN puts it back (RMS within 0.1 dB of plain on
# three loud masters), and a limiter with its delay made up holds the peaks to -0.5 dBFS. Two
# earlier tries, worse by ear: gapless_player.md, 2026-12-13 later.
SPACES = ["off", "crossfeed", "spatial"]
SPACE_GAIN = 5.7          # dB
SPACE_RATE = 48000
SPACE_LIMIT = "alimiter=limit=0.944:attack=2:release=40:level=0:latency=1"
_HRIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "hrtf", "kemar-crossfeed-48k.wav")


def space_lacks() -> str:
    """What the spatial mode lacks here, "" when nothing (else crossfeed stands in)."""
    if not os.path.isfile(_HRIR):
        return "its HRTF file (hrtf/kemar-crossfeed-48k.wav)"

    return ""


def _space(mode: str, chain: list) -> list:
    """ffmpeg's arguments from the inputs on for headphone mode `mode`, after `chain` (filters
    such as the stretcher's) on the song's first audio stream."""
    if mode == "spatial" and not space_lacks():
        pre = ",".join(chain + [f"aresample={SPACE_RATE}", "aformat=channel_layouts=stereo"])
        post = f"headphone=map=FL|FR:hrir=multich:gain={SPACE_GAIN},{SPACE_LIMIT}"

        return ["-i", _HRIR, "-vn", "-filter_complex", f"[0:a:0]{pre}[s];[s][1:a]{post}[o]", "-map", "[o]"]

    if mode in ("crossfeed", "spatial"):
        chain = chain + ["crossfeed=strength=0.25"]

    return ["-vn", "-map", "0:a:0"] + (["-af", ",".join(chain)] if chain else [])
