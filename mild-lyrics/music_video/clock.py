"""The video's clock laid on the song's, by listening to both."""

from __future__ import annotations

import json
import pathlib
import threading
import time

from drawing import frame_clock as FCK
from online import yt_captions as YC
from .common import KEEP_FOR, keep_json, log, SAME_LEN
from .planes import _np
from .streams import _STREAMS, AUDIO, stream


def clock_map(body, vid: str, video_len: float, song_len: float, cache: pathlib.Path,
              song_src: str = "") -> list | None:
    """Stretches mapping the song's seconds onto the video's; None where they cannot be told.
    By its sound against the song's (`song_src`, what our player plays), else by its captions,
    which are less exact (uploaded subtitles lead by ~0.2s)."""
    try:
        runs = audio_map(vid, song_src, song_len, cache) if song_src else []
    except Exception:                                    # noqa: BLE001
        runs = []                                        # (no lookup to be had: the bot check)

    if runs:
        return runs

    caps = YC.captions(vid, cache)
    base = YC._base_words(YC._items(YC.SL.payload(body))) if body else []
    runs = YC.stretches(base, caps) if base and (caps.get("words") or caps.get("lines")) else []

    if runs:
        return runs

    if video_len and song_len and abs(video_len - song_len) <= SAME_LEN:
        return [(0.0, float("inf"), 0.0)]

    return None


def kept_map(vid: str, song_len: float, cache: pathlib.Path, heard: bool = False) -> list | None:
    """The sound map audio_map() kept for this video and song length, read with no lookup;
    `heard`: another player's, heard off the mixer on its clock (keep_heard), first."""
    try:
        kept = json.loads((cache / f"{vid}.audio.json").read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        return None

    for at in ([f"{song_len:.0f}h"] if heard else []) + [f"{song_len:.0f}"]:
        got = kept.get(at)

        if got and time.time() - float(got.get("at") or 0) < KEEP_FOR:
            return [tuple(r) for r in got["runs"]]

    return None


HEARD_FIRST = 20.0         # s of the song heard (not silent) before it is first matched
HEARD_AGAIN = 30.0         # ...and heard on top of that before each match after
HEARD_GIVE_UP = 45.0       # heard this long with nothing found: its sound is looked up instead
HEARD_DEAF = 30.0          # played this long with under HEARD_DEAF_S heard (muted, no tap): likewise
HEARD_DEAF_S = 3.0
HEARD_KEEP = 0.7           # this share of the song heard: its map is kept for next time
HEARD_SKIP = 1.0           # s after a change of song whose sound is still the last song's tail
SETTLE = 0.08              # s: a shift this near the last match's is that one (no rebuild for jitter)
QUIET = 1e-8               # rms under this is silence: a muted stream's monitor records zeros (and
                           # volume is cubic: a player at 10% is ~1e-4, the 1% test stream ~2e-7)


class Heard:
    """Another player's song as heard off the mixer, laid on its own seconds: each block where
    the player's clock said it was when it was heard, so its reporting lag is in the map too."""

    def __init__(self, tid: str, length: float, t0: float) -> None:
        from sound import audio_analysis as AA

        np = _np()
        self.tid, self.length, self.t0, self.sr = tid, length, t0, AA.MATCH_SR
        self.x = np.zeros(int(length * self.sr) + self.sr, np.float32)
        self.bins = np.zeros(int(length * 10) + 11, bool)         # tenths heard, not silent
        self.lock = threading.Lock()
        self.runs: list | None = None          # the last match's
        self.failed = False                    # heard enough, nothing found: looked up instead
        self.played = 0.0                      # s the player played while this was the song
        self.rounds = 0                        # matches asked so far

    def feed(self, x, pos_end: float, sr: int) -> None:
        """Samples at `sr` whose last was heard at the song's `pos_end`."""
        np = _np()
        x = np.asarray(x, np.float32)
        k = max(1, round(sr / self.sr))

        if k > 1:
            x = x[: len(x) - len(x) % k].reshape(-1, k).mean(axis=1)

        n = len(x)

        if not n or float(np.sqrt(np.mean(x * x))) < QUIET:
            return                             # (silence never covers what was heard before)

        a = int(round(pos_end * self.sr)) - n
        lo, hi = max(0, a), min(len(self.x), a + n)

        if hi <= lo:
            return

        with self.lock:
            self.x[lo:hi] = x[lo - a:hi - a]
            self.bins[lo * 10 // self.sr:hi * 10 // self.sr] = True

    def heard(self) -> float:
        return float(self.bins.sum()) / 10.0

    def due(self) -> int:
        """How many matches what is heard so far asks for."""
        n = self.heard()

        return 0 if n < HEARD_FIRST else 1 + int((n - HEARD_FIRST) // HEARD_AGAIN)

    def deaf(self) -> bool:
        return self.played >= HEARD_DEAF and self.heard() < HEARD_DEAF_S

    def sound(self):
        with self.lock:
            return self.x[: int(self.length * self.sr)].copy()


_SOUNDS: dict = {}          # vid -> its sound at MATCH_SR, decoded once (the last two kept)


def video_sound(vid: str):
    """The video's own sound, decoded from its sound-only link (stream()'s lookup), or None."""
    got = _SOUNDS.get(vid)

    if got is not None:
        return got

    from sound import audio_analysis as AA

    if vid not in AUDIO:
        stream(vid)

    if not AUDIO.get(vid):
        return None

    got = AA.decode(AUDIO[vid], AA.MATCH_SR)

    if got is not None:
        _SOUNDS[vid] = got

        while len(_SOUNDS) > 2:
            _SOUNDS.pop(next(iter(_SOUNDS)))

    return got


def settle(runs: list, old: list | None) -> list:
    """Each shift that is within SETTLE of the last match's taken as that one, so a map that
    only grew keeps its plan (and its built file)."""
    olds = sorted({r[2] for r in old or []})
    out = []

    for f, l, d in runs:
        near = min(olds, key=lambda o: abs(o - d)) if olds else None

        out.append((f, l, near if near is not None and abs(near - d) <= SETTLE else d))

    return out


def heard_map(vid: str, heard: Heard) -> list:
    """The video's sound found in what has been heard of the song ([] where none is)."""
    from sound import audio_analysis as AA

    if AA.usable():
        return []

    sound = video_sound(vid)

    if sound is None:
        return []

    t0 = FCK.mono()
    runs = AA.match(heard.sound(), sound)

    log("heard-map", vid=vid, heard=round(heard.heard(), 1), match=round(FCK.mono() - t0, 2), found=len(runs))
    return settle(runs, heard.runs) if runs else []


def keep_heard(vid: str, song_len: float, runs: list, cache: pathlib.Path) -> None:
    """A heard map kept beside the sound maps, under its own key (it carries that player's lag)."""
    path = cache / f"{vid}.audio.json"

    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        kept = {}

    kept[f"{song_len:.0f}h"] = {"at": time.time(), "runs": [list(r) for r in runs]}

    keep_json(path, kept)


def video_len(vid: str) -> float:
    """A video's length, from a stream() lookup already made (0 where none was)."""
    kept = _STREAMS.get(vid)

    return float(kept[1]) if kept else 0.0


def audio_map(vid: str, song_src: str, song_len: float, cache: pathlib.Path) -> list:
    """The video's sound found in the song's (2026-10-22: Leave a Light On's video has no
    captions and a 12.5s intro). Kept on disk per song length; a miss is not kept, since the
    player's source may still have been the last song's."""
    from sound import audio_analysis as AA

    path, at = cache / f"{vid}.audio.json", f"{song_len:.0f}"

    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
    except Exception:                                    # noqa: BLE001
        kept = {}

    got = kept.get(at)

    if got and time.time() - float(got.get("at") or 0) < KEEP_FOR:
        return [tuple(r) for r in got["runs"]]

    if AA.usable():
        return []

    if vid not in AUDIO:
        stream(vid)                                      # (a video played from disk: one lookup, kept)

    if not AUDIO.get(vid):
        return []

    t0, took, got = FCK.mono(), {}, {}

    def dec(name, src):                                  # (both at once: each is mostly waiting on the network)
        got[name] = AA.decode(src, AA.MATCH_SR)
        took[name] = round(FCK.mono() - t0, 2)

    th = threading.Thread(target=dec, args=("video", AUDIO[vid]), daemon=True)

    th.start()
    dec("song", song_src)
    th.join()

    song, sound = got.get("song"), got.get("video")
    t1 = FCK.mono()
    runs = AA.match(song, sound) if song is not None and sound is not None else []

    log("audio-map", vid=vid, song=took.get("song"), video=took.get("video"),
        match=round(FCK.mono() - t1, 2), found=len(runs))
    if runs:
        kept[at] = {"at": time.time(), "runs": runs}

        keep_json(path, kept)

    return runs
