"""Songs on this computer, played by Mild Lyrics itself: LocalLibrary scans,
LocalPlayer plays, LocalOverlay fronts the transport. Notes:
docs/notes/mild-lyrics/home_page.md."""
from __future__ import annotations

import hashlib
import json
import math
import os
import pathlib
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal

import frame_clock as FCK
import heard_store as HS
import mixer_volume as MV
import out_delay as OD
import stream_relay as SR

# Qt's FFmpeg backend probes every hardware video decoder the first time any player is
# made: 0.7s on the GUI thread here (froze the lyrics), for audio that never uses one.
# Before any QMediaPlayer exists; a value set by hand still wins.
os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", ",")
os.environ.setdefault("QT_FFMPEG_ENCODING_HW_DEVICE_TYPES", ",")

AUDIO = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".mp4", ".aac", ".wav", ".wma", ".aiff", ".aif"}
IMAGES = (".jpg", ".jpeg", ".png", ".webp")
FOLDER_ART = ("cover", "folder", "front", "album", "albumart")     # AlbumArt_{GUID}_Large.jpg too
APP = "Mild Lyrics"
TAGS_VERSION = 4          # 3: the ISRC tag; 4: the genre (the Stereo Enhancer's genre rules)
ISRC = re.compile(r"[A-Z]{2}[A-Z0-9]{3}\d{7}")
SCAN_WORKERS = min(8, max(2, os.cpu_count() or 4))
RATE_MIN, RATE_MAX = 0.5, 2.0
BLEND_LOAD = 4.0          # s before the end (or the fade) the next song is loaded on the spare player
BLEND_STEP = 30           # ms between a crossfade's volume steps
# Gapless: the next song is started this long before this one's end, not on its EndOfMedia. A
# player told to play takes about this long to be heard (0.17-0.18 s here, Windows, Qt 6.12's
# FFmpeg backend), which was the silence at every join (2026-12-08).
GAP_LEAD = 0.17           # s
GAP_LOOK = 0.25           # s: the watch (every 200 ms) sets the start's timer within this of it
SING_KEEP_AFTER = 2.0     # seconds into a stream before it is kept, while Sing is on
LEVEL_TARGET = -14.0      # dB (Deezer's gain scale): louder songs are turned down to this
LEVEL_MOST = -10.0        # dB: the most a song is turned down
LEVEL_GLIDE = 3.0         # dB a second, when a song's loudness lands while it plays


_mono = FCK.mono


def _key(title: str, artist: str) -> str:
    """The id a local song is known by: the same one other players' songs get."""
    return hashlib.sha1(f"{title} {artist}".encode("utf-8")).hexdigest()[:22]


def _from_name(path: pathlib.Path) -> tuple[str, str]:
    """(title, artist) out of "Artist - Title.ext", or the bare stem."""
    stem = re.sub(r"^\d{1,3}[\s.\-_]+", "", path.stem)
    if " - " in stem:
        a, t = stem.split(" - ", 1)
        return t.strip(), a.strip()
    return stem.strip(), ""


def read_tags(path: pathlib.Path, art_dir: pathlib.Path) -> dict:
    """One file's card. Never raises; a file mutagen cannot read keeps its name."""
    title, artist = _from_name(path)
    row = {"path": str(path), "title": title, "artist": artist, "album": "",
           "ms": 0, "fmt": path.suffix[1:].upper(), "art": "", "n": 0,
           "_tags_v": TAGS_VERSION}
    try:
        import mutagen
    except ImportError:
        return row
    try:
        f = mutagen.File(str(path))
    except Exception:                                    # noqa: BLE001
        f = None
    if f is None:
        return row
    info = getattr(f, "info", None)
    if info is not None:
        row["ms"] = int(float(getattr(info, "length", 0) or 0) * 1000)
        br = int(getattr(info, "bitrate", 0) or 0) // 1000
        if br and row["fmt"] in ("MP3", "OGG", "OPUS", "M4A", "AAC"):
            row["fmt"] += f" {br}"
    tags = getattr(f, "tags", None) or {}

    def values(*keys):
        for k in keys:
            try:
                v = tags.get(k)
            except Exception:                            # noqa: BLE001
                v = None
            if v is None:
                continue
            v = getattr(v, "text", v)
            if isinstance(v, (list, tuple)):
                out = [str(x).strip() for x in v if str(x).strip()]
            else:
                out = [str(v).strip()] if str(v).strip() else []
            if out:
                return out
        return []

    def first(*keys):
        return (values(*keys) or [""])[0]

    def joined(*keys):
        return ", ".join(dict.fromkeys(values(*keys)))

    row["title"] = first("TIT2", "title", "TITLE", "\xa9nam") or row["title"]
    row["_id_artist"] = first("TPE1", "artist", "ARTIST", "\xa9ART") or row["artist"]   # the id keeps the first, as before
    row["artist"] = joined("TPE1", "artist", "ARTIST", "\xa9ART") or row["artist"]
    row["album"] = first("TALB", "album", "ALBUM", "\xa9alb")
    row["isrc"] = _isrc(tags)
    genre = first("TCON", "genre", "GENRE", "\xa9gen")
    if genre:
        row["genre"] = re.sub(r"^\(\d+\)\s*", "", genre)[:60]     # ID3v1's "(17)Rock": the name
    try:
        row["n"] = int(re.split(r"[/\s]", first("TRCK", "tracknumber", "TRACKNUMBER") or "0")[0] or 0)
    except ValueError:
        row["n"] = 0
    raw = None
    try:
        pics = getattr(f, "pictures", None)
        if pics:
            raw = pics[0].data
        elif hasattr(tags, "getall"):
            got = tags.getall("APIC")
            raw = got[0].data if got else None
        elif "covr" in tags:
            raw = bytes(tags["covr"][0])
        elif "metadata_block_picture" in tags:
            import base64
            from mutagen.flac import Picture
            raw = Picture(base64.b64decode(tags["metadata_block_picture"][0])).data
    except Exception:                                    # noqa: BLE001
        raw = None
    if raw:
        out = art_dir / (hashlib.sha1(str(path).encode()).hexdigest() + ".img")
        try:
            if not out.exists():
                art_dir.mkdir(parents=True, exist_ok=True)
                out.write_bytes(raw)
            row["art"] = out.as_uri()
        except OSError:
            pass
    row["tag_art"] = row["art"]
    return row


def _isrc(tags) -> str:
    """The recording's ISRC from ID3 TSRC (or TXXX:ISRC), Vorbis ISRC, MP4's iTunes atom or WM/ISRC; "" if none or malformed."""
    for k in ("TSRC", "TXXX:ISRC", "isrc", "ISRC", "----:com.apple.iTunes:ISRC", "WM/ISRC"):
        try:
            v = tags.get(k)
        except Exception:                                # noqa: BLE001
            v = None
        v = getattr(v, "text", v)
        for x in (v if isinstance(v, (list, tuple)) else [v] if v is not None else []):
            x = bytes(x).decode("utf-8", "replace") if isinstance(x, (bytes, bytearray)) else str(x)
            x = re.sub(r"[\s-]", "", x).upper()             # "US-UM7-19-00764" is written too
            if ISRC.fullmatch(x):
                return x
    return ""


def side_art(base: str, files: list[str]) -> dict[str, str]:
    """A folder's pictures for its songs, {lower stem: uri} plus "" for the folder's own:
    "Song.jpg" (yt-dlp's thumbnail) for "Song.flac", else cover.jpg, folder.jpg..."""
    pics = sorted(f for f in files if f.lower().endswith(IMAGES))
    if not pics:
        return {}
    out = {}
    for f in pics:
        stem = f.rsplit(".", 1)[0].lower()
        out.setdefault(stem, (pathlib.Path(base) / f).as_uri())
    folder = next((u for name in FOLDER_ART for stem, u in out.items() if stem.startswith(name)), "")
    if folder:
        out[""] = folder
    return out


def _side_art_of(was: dict, p: pathlib.Path, pics: dict) -> dict:
    """A scanned row's cover: its tag's, else its folder's (side_art)."""
    tag = was.setdefault("tag_art", was.get("art", ""))   # rows kept before 1.2.2: art was the tag's
    was["art"] = tag or pics.get(p.stem.lower()) or pics.get("", "")
    return was


def _norm(path) -> str:
    """One spelling per path: Windows' case and either slash."""
    return os.path.normcase(os.path.normpath(str(path)))


class LocalLibrary(QObject):
    """What is in the chosen folders. `changed` fires when a scan lands."""

    changed = pyqtSignal()

    def __init__(self, cache: pathlib.Path) -> None:
        super().__init__()
        self.cache = cache / "local.json"
        self.art_dir = cache / "local-art"
        self.dirs: list[str] = []
        self.tracks: list[dict] = []
        self.scanning = False
        self.scanned_at = 0.0
        self._known: dict[str, dict] = {}
        self._rows: list[dict] = []         # the files as scanned; tracks are these through `overlay`
        self.overlay = None                 # row -> the row as shown (local_identify.Identifier.overlay)
        try:
            d = json.loads(self.cache.read_text(encoding="utf-8"))
            self._known = {r["path"]: r for r in d.get("rows", []) if isinstance(r, dict)}
        except Exception:                                # noqa: BLE001
            self._known = {}

    def set_dirs(self, dirs: list[str]) -> None:
        self.dirs = [d for d in dirs if d]
        rows = {}
        for p, r in self._known.items():           # the cache may hold one file under two spellings
            if self._inside(p):
                rows.setdefault(_norm(p), r)
        self._rows = list(rows.values())
        self.relist()

    def relist(self) -> None:
        """tracks again from the scanned rows, through `overlay` (identified songs)."""
        rows = [self.overlay(r) for r in self._rows] if self.overlay is not None else list(self._rows)
        self.tracks = sorted(rows, key=self._order)

    def _inside(self, path: str) -> bool:
        p = _norm(path)
        for d in self.dirs:
            d = _norm(pathlib.Path(d).expanduser())
            if p == d or p.startswith(d.rstrip(os.sep) + os.sep):
                return True
        return False

    @staticmethod
    def _order(r: dict):
        return (r.get("artist", "").lower(), r.get("album", "").lower(), r.get("n", 0),
                r.get("title", "").lower())

    def scan(self) -> None:
        if self.scanning:
            return
        self.scanning = True
        threading.Thread(target=self._scan, args=(list(self.dirs),), daemon=True).start()

    def _scan(self, dirs: list[str]) -> None:
        rows, known, walked, pending = [], dict(self._known), set(), []
        for d in dirs:
            root = pathlib.Path(d).expanduser()
            for base, subs, files in os.walk(root):
                real = _norm(os.path.realpath(base))
                if real in walked:                  # overlapping folders, other spellings, junctions
                    subs[:] = []
                    continue
                walked.add(real)
                pics = side_art(base, files)
                for name in files:
                    p = pathlib.Path(base) / name
                    if p.suffix.lower() not in AUDIO:
                        continue
                    try:
                        mt = p.stat().st_mtime
                    except OSError:
                        continue
                    was = known.get(str(p))
                    if was is None or was.get("mt") != mt or was.get("_tags_v") != TAGS_VERSION:
                        pending.append((p, mt, pics))
                    else:
                        rows.append(_side_art_of(was, p, pics))

        if pending:
            with ThreadPoolExecutor(max_workers=SCAN_WORKERS, thread_name_prefix="local-tags") as pool:
                got = pool.map(lambda job: read_tags(job[0], self.art_dir), pending)
                for (p, mt, pics), was in zip(pending, got):   # read_tags never raises
                    was["mt"] = mt
                    was["tid"] = _key(was["title"], was.pop("_id_artist", was["artist"]))
                    known[str(p)] = was
                    rows.append(_side_art_of(was, p, pics))
        self._known = known
        self._rows = [r for r in rows if self._inside(r["path"])]     # minus folders removed meanwhile
        self.relist()
        self.scanned_at = time.time()
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(json.dumps({"rows": list(known.values())}), encoding="utf-8")
        except OSError:
            pass
        self.scanning = False
        self.changed.emit()


class LocalPlayer(QObject):
    """QtMultimedia underneath; made the first time something is played.

    A track is a file (`path`) or a stream (`stream`: title, artist, ms, maybe
    `spotify`), which `resolver` turns into a URL before it can start."""

    changed = pyqtSignal()
    failed = pyqtSignal(str)
    near_end = pyqtSignal()       # a song has started: autoplay checks how much is queued after it
    ran_out = pyqtSignal()        # it has ended and there is nothing after it
    sing_said = pyqtSignal(str)   # Sing has something to tell the listener
    _cmd = pyqtSignal(str, float)
    starting = None               # () -> None: play was asked for; the window pauses whoever else plays

    def __init__(self) -> None:
        super().__init__()
        self.player = None
        self.out = None
        self.queue: list[dict] = []
        self.idx = -1
        self.active = False
        self.shuffle = False
        self.repeat = "off"
        self.past: list[dict] = []          # earlier queues, newest first (see _remember)
        self._past_dirty = False
        self.remember = True                # off while the queue is somebody else's (listening along)
        self.volume = 0.8           # the bar: mixer percent, cubic in amplitude (mixer_volume)
        self.mixer = MV.StreamVolume()
        self.mixer.heard.connect(self._mixer_moved)
        self.mixer.placed.connect(self._mixer_holds)
        self._gain_one = False      # the mixer holds our volume, so Qt's own gain stays at 1
        self.resolver = None
        self.ensure = None          # makes the resolver on demand (the home page holds it)
        self.ident = None           # local_identify.Identifier: which released song a file is
        self.store = None           # heard_store.Store: streamed songs kept once heard (the home page holds it)
        self.keep_cap = None        # () -> bytes the store may hold
        self.cover = lambda: "single"   # the Cover art setting: "single" or "album" (the home page holds it)
        self.level = None           # (track) -> its loudness in dB or None: evens out volume (the home page holds it)
        self.measure = None         # (file) -> its loudness in dB or None, measured from the file: for songs
                                    # `level` has none for (smart_fade.loudness through an Edges; the home page)
        self._cut = 0.0             # dB this song is turned down by (0 or less)
        self._cut_at = _mono()      # when the cut was last looked at
        self._fade = 1.0            # the sleep timer's fade-out, over the volume
        self.rate = 1.0             # playback speed, pitch kept; not saved
        self.fade_s = 0.0           # crossfade seconds between songs; 0 is none
        self.fade_smart = False     # the seconds are picked per pair of songs (smart_fade), fade_s until known
        self.edges = None           # (file) -> a song's ends or None: smart_fade.Edges.get (the home page holds it)
        self.gapless = False        # the next song loaded ahead, started the moment this one ends
        self.can_blend = None       # () -> bool: neither, e.g. in a listen-along room
        self._spare = None          # (player, output): the other pair, made at the first blend
        self._blend: dict | None = None     # the next song on the spare: t, src, t0 (fading since), n, swapped
        self.last_fade: dict | None = None  # the last song change with crossfade on: n (0 = none), why, at
        self._fade_kind, self._fade_skip = "", 0.0
        self.cast = None            # (device, cast.Lan) while playing on a speaker or TV
        self._local_pair = None     # ...and this computer's own player and output, kept for after
        self.sing = None            # sing.Separator: finds songs' vocals (the home page holds it)
        self.sing_on = False
        self.sing_pct = 0           # the vocal left in, percent of the slider
        self._sing_pair = None      # (sing.SingPlayer, sing.SingOut), made the first time
        self._whole_pair = None     # the plain pair, while the Sing pair plays
        self._sing_spare = None     # a second Sing pair: the next song fades in on it, made at the first such fade
        self._sing_off = None       # QTimer: Sing off for SING_OFF_WAIT, then _sing_let_go
        self.gap_one = True         # gapless on one output (gapless_player) where it fits; False: two players
        self.space = "off"          # headphone sound (gapless_player.SPACES): played on that player
        self.fx = None              # the Stereo Enhancer's settings (enhancer.State): played on that player
        self.fx_on = False          # ...and whether it is on
        self._gap_pair = None       # (gapless_player.GaplessPlayer, GaplessOut), made the first time
        self._gap_whole = None      # the plain pair, while the gapless one plays
        self._gap_next = None       # (track, source, volume, fade, cut, skip) named to the gapless player to follow
        self._blend_tick = QTimer(self)
        self._blend_tick.setInterval(BLEND_STEP)
        self._blend_tick.timeout.connect(self._blend_step)
        self.stop_after = False     # the sleep timer: stop when this song ends
        self.slept = False          # ...and it did (sleep_timer reads and clears it)
        self._kept_for = None       # the song last offered to the store
        self._cued = False          # restored after a restart: nothing loaded until play
        self._floor = 0.0           # where the words last held: the output delay never takes them back past it
        self.bursts: list[int] = []            # songs skipped in a row, quickly, run by run (kept across restarts)
        self._changed_at = _mono()             # when the song last changed
        self._last_t: dict | None = None
        self._tid_held: tuple | None = None    # (song, the track id it was first reported as)
        self._by_skip = False                  # this song was reached by a skip
        self.last_step = 0                     # the last move: +1 Next or a song's end, -1 Previous, 0 a new queue
        self.loading: str | None = None
        self._resume_at: float | None = None   # a reload after a stream error goes back here
        self._resume_src = None                # ...once this source has loaded (not the old one stopping)
        self._refetch: str | None = None       # a fresh link being fetched while the buffered audio plays on
        self._heard = 0.0                      # where the audio last was while playing
        self._moved_at = _mono()               # when the position last changed (a stall, otherwise)
        self._paused_at: float | None = None
        self._seek: list | None = None         # [to, when, landed]: sought, not heard moving there yet
        self._stalled_at: float | None = None  # playing but not moving since then
        self._kicks = 0                        # same-place seeks sent to start this stall moving
        self.log = None                        # log(event, **fields): the window's follow.log
        self.ended = False
        self._stop_asked = 0.0                 # when this code last stopped the player itself
        self.can_grow = None                   # () -> bool: something (autoplay) will add songs after the last
        self.wants_next = False                # Next on the last song: play on, move on when songs land
        self._lock = threading.Lock()
        self._snap = (0.0, _mono(), False, 0.0)      # pos, at, playing, length
        self._cmd.connect(self._do)
        self._tick = QTimer(self)
        self._tick.setInterval(200)
        self._tick.timeout.connect(self._sample)

    # ------------------------------------------------------------ GUI side
    def _make(self) -> bool:
        if self.player is not None:
            return True
        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
        except Exception:                                # noqa: BLE001
            return False
        self.player, self.out = self._pair()
        self.devices = QMediaDevices(self)      # held: its signal goes with it
        self.devices.audioOutputsChanged.connect(self._outputs_changed)
        self._apply_volume()
        self.mixer.start()
        SR.LOG[0] = self._note
        return True

    def _pair(self) -> tuple:
        """A player and its output. Its signals count only while it is the one playing the song:
        the spare's are a blend's (an error drops the blend), the faded-out one's are nobody's."""
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        pl, out = QMediaPlayer(self), QAudioOutput(self)
        pl.setAudioOutput(out)
        pl.setPlaybackRate(self.rate)
        pl.mediaStatusChanged.connect(lambda st, pl=pl: pl is self.player and self._status(st))
        pl.playbackStateChanged.connect(lambda _s, pl=pl: pl is self.player and self._sample())
        pl.positionChanged.connect(lambda _p, pl=pl: pl is self.player and self._sample())
        pl.errorOccurred.connect(lambda err, why, pl=pl: self._error(err, why) if pl is self.player
                                 else self._blend_drop("the next song would not load"))
        return pl, out

    def _outputs_changed(self) -> None:
        """Onto the system's default output when it changes: Qt keeps the device it opened, so
        a headset or HDMI switch left the song playing, clock and all, where nobody hears it."""
        from PyQt6.QtMultimedia import QMediaDevices
        new = QMediaDevices.defaultAudioOutput()
        if self.out is None or new.isNull() or self.cast is not None or self.out.device() == new:
            return
        self._note("local-output", playing=self.playing())
        self.out.setDevice(new)
        for pair in (self._spare, self._whole_pair, self._sing_pair, self._sing_spare, self._gap_pair, self._gap_whole):
            if pair is not None and pair[1] is not self.out:
                pair[1].setDevice(new)

    def _stop(self) -> None:
        self._stop_asked = _mono()
        self.player.stop()

    def _unasked_stop(self, t, src, pos: float) -> None:
        """Qt stopped mid-stream on its own, no error or end of media (2026-11-20, 0:03.8 for
        5 minutes): fetched anew from where it was heard, as a stream cut short is."""
        from PyQt6.QtMultimedia import QMediaPlayer
        S = QMediaPlayer.MediaStatus
        pl = self.player
        if (pl is None or t is not self.current or pl.source() != src or self.cast is not None
                or pl.playbackState() != QMediaPlayer.PlaybackState.StoppedState
                or self.ended or self._cued or _mono() - self._stop_asked < 1.0
                or pl.mediaStatus() in (S.EndOfMedia, S.NoMedia, S.LoadingMedia, S.InvalidMedia)):
            return                              # (InvalidMedia: an error, told and dealt with)
        length = pl.duration() / 1000.0
        self._note("local-stopped", pos=round(pos, 3), heard=round(self._heard, 3),
                   st=pl.mediaStatus().name, stream=bool(t.get("stream")))
        if not t.get("stream") or src.isLocalFile() or (length and pos >= length - 5):
            return                              # a file (a kept one too), or the song's end: nothing to fetch
        with self._lock:
            if self._resume_at is None:
                self._resume_at = self._heard
        self._error(None, "the stream stopped by itself")

    def _error(self, _err, why: str) -> None:
        """A stream that will not play: its URL has gone stale (or dropped). A fresh link is
        fetched while what Qt already buffered plays on; _switch moves onto it from there."""
        self._blend_drop("error")
        t = self.current
        if self.loading is not None:
            # Still waiting for this song's first link, so nothing of it plays yet: the error is
            # the old source's, stopping. Taken as this song's, its refetch answered the first
            # lookup through _switch, `loading` was never cleared, and every reading said
            # Paused at the held seek while the audio played on (2026-12-12, In the End at 0:17).
            self._note("local-error-loading", why=why)
            return
        if self._refetch is None:
            self._note("local-error", why=why, pos=round(self._heard, 3))
        kept = self.heard_path()
        if kept and self.store is not None:
            self.store.drop(self.store.vid_of_path(kept))    # a kept file that will not play: a link instead
        then = t.get("then") if t is not None and t.get("lan") else None
        if isinstance(then, dict) and then.get("stream") and self.resolver is not None:
            # A handed song's link from the other device is gone: the song streams from here on.
            self._note("local-lan-lost", why=why, pos=round(self._heard, 3))
            self._resume_at = self._heard
            t.clear()
            t.update(then)
            self._load()
            return
        if t is None or not t.get("stream") or self.resolver is None:
            self.failed.emit(why or "it would not play")
            return
        if self._kept_instead(t):
            # Whole on disk already: no new link, which YouTube may refuse for a while (2026-12-15,
            # 403 for 20 s, three times). Not from inside the player's own error signal.
            self._refetch = None
            at, src = self._resume_at if self._resume_at is not None else self._heard, self.player.source()

            def go():
                if t is self.current and self.player.source() == src and not self._to_kept(at, _mono(), on=True):
                    self._error(None, why)      # gone meanwhile: a link after all
            QTimer.singleShot(0, go)
            return
        k = self.resolver.key(t)
        if self._refetch == k:
            return                              # already fetching (Qt says this every 100ms)
        if _mono() - t.get("_failed_at", 0.0) > 30.0:
            t["_retries"] = 0                   # it played on fine since the last one
        if t.get("_retries", 0) >= 3:
            self.failed.emit(why or "it would not play")
            return
        t["_retries"], t["_failed_at"] = t.get("_retries", 0) + 1, _mono()
        self._refetch = k
        self.resolver.live.pop(k, None)
        self.resolver.want(t, now=True)

    def _switch(self, got: dict) -> None:
        """Onto a fresh link, at the place the dropped one had played up to."""
        with self._lock:
            if self._resume_at is None:
                self._resume_at = self._heard
        self._resume_src = QUrl(SR.wrap(got["url"]))
        self.player.setSource(self._resume_src)
        self.player.play()
        self._tick.start()
        self._sample()

    @property
    def current(self) -> dict | None:
        return self.queue[self.idx] if 0 <= self.idx < len(self.queue) else None

    def loaded_url(self) -> str:
        """The http(s) link the current song is playing from (a stream), or ""."""
        try:
            u = self.player.source().toString() if self.player is not None else ""
        except Exception:                                   # noqa: BLE001
            return ""
        u = SR.unwrap(u)
        return u if u.startswith(("http://", "https://")) else ""

    def heard_path(self) -> str:
        """The kept file the current stream plays from (heard_store), or ""."""
        t = self.current
        try:
            src = self.player.source() if self.player is not None else None
        except Exception:                                   # noqa: BLE001
            return ""
        return src.toLocalFile() if src is not None and src.isLocalFile() and t and t.get("stream") else ""

    def _heard_file(self, t: dict, touch: bool = True) -> tuple[str | None, dict | None]:
        """(kept file, its pick) for a stream already heard, else (None, None): no lookup needed."""
        if (self.store is None or self.resolver is None or not t.get("stream")
                or (self.keep_cap is not None and self.keep_cap() <= 0)):
            return None, None
        pick = self.resolver.pick_of(t)
        path = self.store.path(pick["yt"], pick["lens"], touch) if pick else None
        return (path, pick) if path else (None, None)

    def _want(self, t: dict) -> None:
        """A stream's link resolved ahead, unless it is kept: then only its Spotify id."""
        if self._heard_file(t, touch=False)[0]:
            self.resolver.look_spotify(t)
        else:
            self.resolver.want(t, ahead=True)

    def _keep_heard(self) -> None:
        """The song playing from a link, past HEARD_AFTER: saved whole for next time."""
        t = self.current
        if t is None or self._kept_for is t or not t.get("stream") or self.resolver is None:
            return
        self._kept_for = t
        cap = self.keep_cap() if self.keep_cap is not None else HS.cap_of(HS.DEFAULT)
        self.store.shed(cap)
        url, got = self.loaded_url(), self.resolver.known(t)
        if cap > 0 and url and got and got.get("url") == url:
            self.store.keep(got.get("yt", ""), url, got.get("len") or 0.0, cap)

    def playing(self) -> bool:
        return self._snap[2]

    def paused_for(self) -> float:
        """How long it has sat paused after playing; 0 while loading or before it first plays."""
        if self.loading or self._paused_at is None:
            return 0.0
        return _mono() - self._paused_at

    def _starts(self) -> None:
        """Play was asked for by hand (not one song following another): followed from here, and
        whoever else plays is paused. No longer "long paused" either: a restored song takes a moment
        to load, and Spotify playing on took the window back meanwhile, so both played (2026-12-15)."""
        self._paused_at = None
        self.active = True
        if self.starting is not None:
            self.starting()

    def play(self, tracks: list[dict], i: int = 0) -> bool:
        if not tracks or not self._make():
            return False
        self._remember(tracks)
        self.queue = list(tracks)
        self._resume_at = None
        self._by_skip = False
        self.last_step = 0
        self._cued = False
        self.ended = False
        self._blend_drop("a new queue")
        self.idx = max(0, min(i, len(tracks) - 1))
        self._unshuffled = list(self.queue) if self.shuffle else None   # the order set_shuffle(False) goes back to
        if self.shuffle:
            first = self.queue.pop(self.idx)
            random.shuffle(self.queue)
            self.queue.insert(0, first)
            self.idx = 0
        self._starts()
        self._load()
        return True

    # ------------------------------------------------------------ earlier queues
    PAST_KEPT = 8        # earlier queues remembered
    PAST_SONGS = 300     # ...and the songs of each that are

    @staticmethod
    def _song_id(t: dict) -> str:
        """Which song a queued track is. A stream's `stream` is just True, so it is told apart by
        its uri, else its name (fields set when it was queued, not ones filled in later): keyed on
        `stream`, every streamed queue looked the same and playing a song from another list never
        put the old queue under Earlier queues."""
        if t.get("path"):
            return "f:" + str(t["path"])
        s = t.get("stream")
        if isinstance(s, str) and s:
            return "s:" + s
        if t.get("uri"):
            return "u:" + str(t["uri"])
        return "n:" + f"{t.get('title') or ''}|{t.get('artist') or ''}".casefold()

    def _as_past(self) -> dict | None:
        """The queue now as one to come back to: its chosen songs, where in them, where in the song."""
        st = self.state()
        q = st.get("queue") or []
        if not 0 <= st.get("idx", -1) < len(q):
            return None
        chosen = [n for n, t in enumerate(q) if n <= st["idx"] or not t.get("_auto")]
        if len(chosen) < 2:
            return None
        lo = max(0, st["idx"] - self.PAST_SONGS // 2)
        keep = [n for n in chosen if n >= lo][:self.PAST_SONGS]
        return {"queue": [q[n] for n in keep], "idx": keep.index(st["idx"]) if st["idx"] in keep else 0,
                "pos": st["pos"], "len": st["len"], "at": time.time()}

    def _remember(self, coming: list[dict] | None = None) -> None:
        """Called before the queue is replaced: the old one goes on `past`, unless `coming` is the
        same songs (another song of the same list was picked)."""
        if not self.remember or len(self.queue) < 2:
            return
        if coming is not None:
            mine = {self._song_id(t) for t in self.queue if not t.get("_auto")}
            if {self._song_id(t) for t in coming} == mine:
                return
        old = self._as_past()
        if old is None:
            return
        ids = [self._song_id(t) for t in old["queue"]]
        self.past = [o for o in self.past if [self._song_id(t) for t in o["queue"]] != ids]
        self.past.insert(0, old)
        del self.past[self.PAST_KEPT:]
        self._past_dirty = True

    def back_to(self, k: int) -> bool:
        """Earlier queue `k` plays on from where it was left; the queue now takes its place in `past`."""
        if not 0 <= k < len(self.past) or not self._make():
            return False
        old = self.past.pop(k)
        self._past_dirty = True
        self._remember()
        q = [t for t in old.get("queue") or [] if isinstance(t, dict) and (t.get("path") or t.get("stream"))]
        if not q:
            return False
        self.queue = q
        self.idx = max(0, min(int(old.get("idx") or 0), len(q) - 1))
        self._by_skip = False
        self.last_step = 0
        self._cued = False
        self.ended = False
        self._blend_drop("an earlier queue")
        pos = float(old.get("pos") or 0.0)
        length = float(old.get("len") or 0.0)
        at = pos if pos > 3 and not (length and pos > length - 3) else None
        self._starts()
        self._load()
        self._resume_at = at
        self.changed.emit()
        return True

    def forget_past(self, k: int) -> None:
        if 0 <= k < len(self.past):
            del self.past[k]
            self._past_dirty = True
            self.changed.emit()

    @staticmethod
    def _past_path(path):
        return path.with_name(path.stem + "-earlier.json")

    # ------------------------------------------------------------ across a restart
    KEEP_OUT = ("_retries", "_retried", "_failed_at", "_ord")

    def state(self) -> dict:
        """What to come back to: the volume, how you skip, the queue, where in it, and where in the song."""
        kept = {"volume": round(self.volume, 3), "volume_scale": "cubic", "bursts": self.bursts[-self.BURSTS_KEPT:]}
        if not self.queue:
            return kept
        with self._lock:
            pos, at, on, length = self._snap
        if self._resume_at is not None:
            pos = self._resume_at           # still loading to there
        elif on:
            pos += _mono() - at
        return {**kept, "queue": [{k: v for k, v in t.items() if k not in self.KEEP_OUT} for t in self.queue[:500]],
                "idx": self.idx, "pos": round(max(0.0, pos), 2), "len": length,
                "shuffle": self.shuffle, "repeat": self.repeat, "active": self.active, "at": time.time()}

    def hush(self) -> None:
        """Silence and pause every player at once on quit, unheard by the rest of the app:
        the shutdown after the window closes took seconds with the song still playing."""
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        with self._lock:
            pos, at, on, length = self._snap
            if on:
                self._snap = (pos + _mono() - at, _mono(), False, length)   # saved where it went quiet
        for out in self.findChildren(QAudioOutput):
            out.setMuted(True)
        for pl in self.findChildren(QMediaPlayer):
            pl.blockSignals(True)
            pl.pause()

    def save(self, path) -> None:
        st = self.state()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(st), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass
        if self._past_dirty:                # its own file: written when it changes, not every save
            try:
                text = json.dumps({"v": 1, "past": self.past})
                tmp = self._past_path(path).with_suffix(".tmp")
                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self._past_path(path))
                self._past_dirty = False
            except (OSError, TypeError, ValueError):
                pass

    def restore(self, path) -> bool:
        """The queue as it was when the app last closed, paused where it was; its songs are
        resolved after WARM_AFTER, so Play starts at once. Another player already playing
        keeps the window (HAND_BACK)."""
        try:
            got = json.loads(self._past_path(path).read_text(encoding="utf-8")).get("past") or []
            self.past = [o for o in got if isinstance(o, dict) and isinstance(o.get("queue"), list)
                         and len(o["queue"]) >= 2][:self.PAST_KEPT]
        except (OSError, ValueError, AttributeError):
            pass
        try:
            st = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        try:
            v = max(0.0, min(1.0, float(st.get("volume", self.volume))))
            # saved before 1.2: an amplitude; the same loudness on the bar's cubic scale
            self.volume = v if st.get("volume_scale") == "cubic" else v ** (1 / 3)
        except (TypeError, ValueError):
            pass
        self.bursts = [int(n) for n in st.get("bursts") or [] if isinstance(n, int) and n > 0][-self.BURSTS_KEPT:]
        q = [t for t in st.get("queue") or [] if isinstance(t, dict) and (t.get("path") or t.get("stream"))]
        if not q:
            return False
        for t in q:
            if self._heard_before_mark(t):
                t["heard"] = True
        self.queue = q
        self.idx = max(0, min(int(st.get("idx") or 0), len(q) - 1))
        self.shuffle = bool(st.get("shuffle"))
        self.repeat = st.get("repeat") if st.get("repeat") in ("off", "all", "one") else "off"
        pos = float(st.get("pos") or 0.0)
        length = float(st.get("len") or 0.0) or (q[self.idx].get("ms") or 0) / 1000.0
        if length and pos > length - 3:
            pos = 0.0
        self._resume_at = pos
        self._cued = True
        self.active = bool(st.get("active"))
        now = _mono()
        with self._lock:
            self._snap = (pos, now, False, length)
        self._paused_at = now - 3600          # long paused: a player that is playing keeps the window
        if any(t.get("stream") for t in q[self.idx:self.idx + 1 + self.AHEAD]):
            QTimer.singleShot(int((self.WARM_ACTIVE if self.active else self.WARM_AFTER) * 1000), self._warm)
        return True

    @staticmethod
    def _heard_before_mark(t: dict) -> bool:
        """A queued play-log row saved before `heard` was set: YouTube art, a length off Apple's.
        Hymn for the Weekend sat at 245.8s (Apple 258.8) and played a live upload (2026-10-31)."""
        import stream_source as SS
        art, ms, card = t.get("art") or "", t.get("ms") or 0, t.get("card_ms") or 0
        return (bool(t.get("stream")) and "heard" not in t and bool(ms and card)
                and abs(ms - card) / 1000.0 > SS.DURATION_SLACK
                and ("googleusercontent.com/" in art or "ytimg.com/" in art))

    WARM_AFTER = 4.0     # after startup settles: resolve the restored song and the next few
    WARM_ACTIVE = 0.5    # the queue last played here: its links at once, so Play does not wait

    def _warm(self) -> None:
        """The restored queue's links, fetched before Play is pressed (no audio, nothing loaded).
        Loading the song itself as well was tried and taken out; see home_page.md, 2026-10-22."""
        if not self._cued:
            return
        if self.resolver is None and self.ensure is not None:
            self.ensure()
        t = self.current
        if self.resolver is None or t is None:
            return
        if t.get("stream"):
            self._want(t)
        self._prefetch_quiet()

    def start_cued(self) -> None:
        """Play pressed on a restored queue: load where it was and carry on from there."""
        if not self._make():
            self.failed.emit("Qt Multimedia is not available")
            return
        self._cued = False
        self._starts()
        at = self._resume_at
        self._load()
        self._resume_at = at

    def replace_after(self, tracks: list[dict]) -> None:
        """Everything after the song playing becomes `tracks`; the song plays on."""
        self.queue[self.idx + 1:] = list(tracks)
        self.changed.emit()
        self._prefetch_quiet()

    def set_shuffle(self, on: bool) -> None:
        """Shuffle on or off now, not from the next queue: on, what is still to
        come is shuffled and the song playing stays where it is; off, the queue
        goes back to the order it was in, where it is still the same songs (one
        added or taken away since: it stays as it is)."""
        on = bool(on)
        if on == self.shuffle:
            return
        self.shuffle = on
        if not self.queue or not 0 <= self.idx < len(self.queue):
            self._unshuffled = None
            return
        cur = self.queue[self.idx]
        if on:
            self._unshuffled = list(self.queue)
            rest = self.queue[self.idx + 1:]
            random.shuffle(rest)
            self.queue[self.idx + 1:] = rest
        else:
            was, self._unshuffled = getattr(self, "_unshuffled", None), None
            if (not was or len(was) != len(self.queue)
                    or {id(t) for t in was} != {id(t) for t in self.queue}):
                return
            self.queue = was
            self.idx = next(i for i, t in enumerate(was) if t is cur)
        self.changed.emit()
        self._prefetch_quiet()

    def enqueue(self, tracks: list[dict], next_: bool = False) -> None:
        if not self.queue:
            self.play(tracks)
            return
        if next_:
            at = self.idx + 1
        else:
            # added by hand: after the other songs added by hand, before what autoplay found
            at = next((i for i in range(self.idx + 1, len(self.queue)) if self.queue[i].get("_auto")),
                      len(self.queue))
        self.queue[at:at] = list(tracks)
        self.changed.emit()
        self._prefetch_quiet()

    def _prefetch_quiet(self) -> None:
        """The next few: a stream resolved (its Spotify id looked for with it), a file's
        Spotify id looked for by its tags, so its lyrics can go to Spicy Lyrics at once."""
        if self.resolver is None:
            return
        upcoming = self.queue[self.idx + 1:self.idx + 1 + self.AHEAD]
        here = [self.current] if self.current is not None else []      # (warmed at startup the same way)
        self.resolver.set_ahead([t for t in here + upcoming if t.get("stream")])   # the rest give way
        for t in upcoming:
            if t.get("stream"):
                self._want(t)
            elif t.get("title") and not t.get("spotify"):
                self.resolver.look_spotify(self.seen(t))
        if self.ident is not None:
            for t in self.queue[self.idx + 1:self.idx + 2]:
                self.ident.want(t, now=True)

    IDENT_WAIT = 4.0     # s a file's song is waited for before it is reported by its tags

    def seen(self, t: dict) -> dict:
        """A queue item as the song it was identified as (Identify songs), else as it is."""
        return self.ident.overlay(t) if self.ident is not None and not t.get("stream") else t

    def resume_after_end(self) -> None:
        """Songs were added after the queue ran out: go on with the first of them, unless another
        player was followed since (it plays; this would start over it)."""
        if self.active and (self.ended or self.wants_next) and self.idx + 1 < len(self.queue):
            self.ended = self.wants_next = False
            self.idx += 1
            self._load()

    def _load(self, already: QUrl | None = None) -> None:
        """The current song, loaded and started; `already`: it plays from there (a blend), books only."""
        t = self.current
        if t is None or self.player is None:
            return
        if t is not self._last_t:           # a new song, not the same one reloaded after a stream error
            self._last_t, self._changed_at = t, _mono()
            t["_reached"] = True            # played once: going back and on again finds it where it was
            self._refetch = None
            self._tid_held = None
            self.wants_next = False
            # The last song's place is not this one's: a stale link reloaded from _heard
            # started the new song where the old one was (2026-10-24, "Could not open file").
            self._heard, self._resume_at, self._seek = 0.0, None, None
            with self._lock:
                self._snap = (0.0, self._changed_at, False, 0.0)
            self._level_song(glide=False)
        self.loading = None
        if t.get("stream") and self.resolver is None and self.ensure is not None:
            self.ensure()
        if t.get("stream"):
            kept, pick = self._heard_file(t)
            got = pick if kept else (self.resolver.known(t) if self.resolver else None)
            if got is not None:
                self.resolver.look_spotify(t, now=True)      # from a kept link: its id is still looked for (or checked)
                self.resolver.single_due(t)                  # and a single cover picked under older rules, asked again
            if got is None and already is None:
                self._stop()
                if self.resolver is None:
                    self.failed.emit("streaming is not set up")
                    return
                self.loading = self.resolver.key(t)
                self.resolver.want(t, now=True)
                self._sample()
                self.changed.emit()
                return
            if got is not None:
                self._take(t, got, self.cover() == "single")
            self._resume_src = already or (QUrl.fromLocalFile(kept) if kept else QUrl(SR.wrap(got["url"])))
        elif t.get("lan"):
            # A paired device's own file, served from it on this network (connect.py).
            self._resume_src = QUrl(t["path"])
        else:
            self._resume_src = QUrl.fromLocalFile(t["path"])
            if self.ident is None and self.ensure is not None:
                self.ensure()               # the home page holds the identifier too
            if self.ident is not None:
                self.ident.want(t, now=True)
        if already is None:
            self._gap_next = None
            self._gap_pick(self._resume_src)     # off it first, so the Sing player never keeps it as the plain one
            self._sing_pick(self._resume_src)
            self._gap_pick(self._resume_src)     # onto it, off the Sing player
            self.player.setSource(self._resume_src)
            self.player.play()
        self._tick.start()
        self._sample()
        self.changed.emit()
        self._prefetch()
        self._sing_want(say=True)

    # ------------------------------------------------------------ sing
    def _sing_src(self, t: dict | None) -> str:
        """The file `t` plays from on this computer (its own, or the kept one), or ""."""
        if not t:
            return ""
        if not t.get("stream"):
            return t.get("path") or ""
        return self._heard_file(t, touch=False)[0] or ""

    def _sing_fits(self, local: bool) -> bool:
        """Can the Sing player play the song: a file here, at 1x, on this computer."""
        return bool(local and self.sing_on and self.sing is not None and self.cast is None and self.rate == 1.0)

    def _sing_pick(self, src: QUrl) -> None:
        """A song is about to load: onto the Sing player when it can play `src`, else off it."""
        import sing as SG
        want = self._sing_fits(src.isLocalFile())
        if self.sing_on:
            # Which player the song is heard on, and what decided it: "Sing on but not heard"
            # (2026-12-08) left nothing in the log to tell why.
            self._note("local-sing-pick", sing=want, file=src.isLocalFile(), ready=self.sing is not None,
                       cast=self.cast is not None, rate=self.rate)
        if want == (self._sing_pair is not None and self.player is self._sing_pair[0]):
            return
        try:
            self._stop()
        except Exception:                                   # noqa: BLE001
            pass
        if want:
            self._sing_make()
            self._whole_pair = (self.player, self.out)
            self.player, self.out = self._sing_pair
        else:
            self._sing_pair[0].setSource(QUrl())            # its samples let go
            (self.player, self.out), self._whole_pair = self._whole_pair, None
            self.player.setPlaybackRate(self.rate)
        self._apply_volume()

    def _sing_new(self) -> tuple:
        """A Sing player and its output; like _pair, its signals count only while it plays the song."""
        import sing as SG
        sp = SG.SingPlayer(self.sing.voice, parent=self)
        sp.set_fx(self.fx if self.fx_on else None)      # the Stereo Enhancer, after the vocal
        sp.hint = self.sing.hint
        sp.follow = self.sing.follow
        sp.mediaStatusChanged.connect(lambda st, pl=sp: pl is self.player and self._status(st))
        sp.playbackStateChanged.connect(lambda _s, pl=sp: pl is self.player and self._sample())
        sp.positionChanged.connect(lambda _p, pl=sp: pl is self.player and self._sample())
        sp.no_output.connect(lambda what, secs, pl=sp: pl is self.player and self._no_output(what, secs))
        sp._gap.connect(lambda late, gap, was, now: self._note(
            "sing-gap", late=late, silent=gap, queue=was, queue_now=now))
        sp.errorOccurred.connect(lambda err, why, pl=sp: self._error(err, why) if pl is self.player
                                 else self._blend_drop("the next song would not load"))
        return sp, sp.out

    def _sing_make(self, spare: bool = False):
        """The Sing player (`spare`: the second one, for a fade between two sung songs), made the
        first time, at the set level."""
        import sing as SG
        if self._sing_pair is None:
            self._sing_pair = self._sing_new()
        if spare and self._sing_spare is None:
            self._sing_spare = self._sing_new()
        sp = (self._sing_spare if spare else self._sing_pair)[0]
        sp.keep = SG.gain(self.sing_pct / 100.0)
        return sp

    def _is_sing(self, pl) -> bool:
        return any(p is not None and p[0] is pl for p in (self._sing_pair, self._sing_spare))

    def set_sing(self, on: bool, pct: int) -> None:
        """Settings ▸ Home ▸ Sing and its vocal level. The level moves as it plays; turning Sing
        on or off reloads the song where it is, onto the Sing player or off it."""
        import sing as SG
        on, pct = bool(on) and self.sing is not None, max(0, min(100, int(pct)))
        was = self.sing_pct
        flipped, self.sing_on, self.sing_pct = on != self.sing_on, on, pct
        for p in (self._sing_pair, self._sing_spare):
            if p is not None:
                p[0].keep = SG.gain(pct / 100.0)
        if on and not flipped and pct != was:
            # heard: the Sing player is the one sounding; active: this machine plays at all
            self._note("local-sing-level", pct=pct, was=was, active=bool(self.active),
                       heard=self._sing_pair is not None and self.player is self._sing_pair[0])
        if flipped:
            self._note("local-sing", on=on, pct=pct, active=bool(self.active))
            self._blend_drop("sing")
            self._sing_apply()
            self._sing_want(say=True)
            self._sing_off_soon(not on)

    SING_OFF_WAIT = 10000    # ms Sing stays off before its split stops: off and straight back on keeps it going

    def _sing_off_soon(self, off: bool) -> None:
        if self._sing_off is None:
            self._sing_off = QTimer(self, singleShot=True, interval=self.SING_OFF_WAIT)
            self._sing_off.timeout.connect(self._sing_let_go)
        if off:
            self._sing_off.start()
        else:
            self._sing_off.stop()

    def _sing_let_go(self) -> None:
        """Sing has stayed off: its split stopped (sing.Separator.let_go) and the Sing players'
        songs and vocals let go. Turning it off only moved the song to the plain player: the
        split went on through that song and the next one, and the stopped Sing player kept its
        song and vocal (~45 MB each) until the quit (2026-12-10)."""
        if self.sing_on or self.sing is None:
            return
        stopped = self.sing.let_go()
        b = self._blend
        busy = [self.player] + ([x[0] for x in (b.get("come"), b.get("gone")) if x] if b else [])
        freed = 0
        for p in (self._sing_pair, self._sing_spare):
            # Not one still sounding: a song cued while Sing went off is moved off it as it loads.
            if p is not None and not any(p[0] is x for x in busy):
                freed += p[0].pcm is not None or p[0]._warm[1] is not None
                p[0].setSource(QUrl())      # its song, its vocal and any song decoded ahead let go
        self._note("local-sing-let-go", split_stopped=stopped, players_freed=freed)

    def _sing_apply(self, warm: bool = True) -> None:
        """The song playing, reloaded where it is when it should be on the other player. Onto the
        Sing player it is decoded first while the plain one plays on, so the sound does not stop."""
        if self.player is None or self._cued or self.current is None or self.loading is not None:
            return
        src = self._sing_src(self.current)
        want = self._sing_fits(bool(src))
        if want == (self._sing_pair is not None and self.player is self._sing_pair[0]):
            return
        if want and warm:
            t = self.current
            self._sing_make().warm(src, lambda: self.current is t and self._sing_apply(warm=False))
            return
        self._swap_player((self.player, self.out), "sing")

    SING_AHEAD_WAIT = 3000   # ms after the next link resolves before it is saved (fresh links 403 at first)

    def _sing_ahead(self) -> None:
        """Sing on: the next stream saved now from its resolved link, so its vocal is split
        before it plays and it starts on the Sing player."""
        if not self.sing_on or self.store is None or self.resolver is None or not 0 <= self.idx + 1 < len(self.queue):
            return
        t = self.queue[self.idx + 1]
        if not t.get("stream") or self._heard_file(t, touch=False)[0]:
            return
        cap = self.keep_cap() if self.keep_cap is not None else HS.cap_of(HS.DEFAULT)
        got = self.resolver.known(t)
        if cap > 0 and got and got.get("url") and got.get("yt"):
            self._note("local-sing-ahead", song=t.get("title", "")[:40])
            self.store.keep(got["yt"], got["url"], got.get("len") or 0.0, cap)

    def _sing_want(self, say: bool = False) -> None:
        """This song's vocal, and the next one's, asked for. `say`: tell the listener what it waits on."""
        if not self.sing_on or self.sing is None:
            return
        import sing as SG
        src = self._sing_src(self.current)
        if src:
            self.sing.want(src, first=True, frame=int(self._snap[0] * SG.SR))
        elif say and self.current is not None and not self._cued:
            self.sing_said.emit("Sing: " + ("streamed songs need Keep heard songs on"
                                            if self.keep_cap is not None and self.keep_cap() <= 0 else
                                            "fetching this song…"))
        if src and self.rate != 1.0 and say:
            self.sing_said.emit("Sing waits for 1x speed")
        if 0 <= self.idx + 1 < len(self.queue):
            nxt = self._sing_src(self.queue[self.idx + 1])
            if nxt:
                self.sing.want(nxt)
            else:
                self._sing_ahead()

    def sing_ready(self, _src: str) -> None:
        """A song's vocal is whole: the next one's turn."""
        self._sing_want()

    def sing_failed(self, src: str, why: str) -> None:
        import sing as SG
        if self.sing_on and src == SG.same_path(self._sing_src(self.current)):
            self.sing_said.emit(f"Sing: {why}")

    def sing_close(self) -> None:
        """At quit: the players with threads of their own (Sing's, the gapless one's) stopped."""
        for p in (self._sing_pair, self._sing_spare, self._gap_pair):
            if p is not None:
                p[0].close()

    # ------------------------------------------------------------ gapless on one output
    def _engine(self) -> bool:
        """Sound only the gapless player has is on: headphone sound (ffmpeg's filters) or the
        Stereo Enhancer (enhancer.Chain on its samples). It then plays everything, crossfades and
        other speeds too (one engine, 12-13); else only gapless joins at 1x."""
        return self.space != "off" or self.fx_on

    def _gap_fits(self, src: QUrl) -> bool:
        """Can the gapless player (gapless_player) play `src`: on this computer, not a song for the
        Sing player, ffmpeg here to decode with, and either headphone sound or the enhancer on
        (any crossfade, any speed ffmpeg can stretch to), or gapless on with crossfade off at 1x.
        Two players left tens of ms at each join, both songs or neither (2026-12-08); it leaves none."""
        if not self.gap_one or self.cast is not None:
            return False
        import gapless_player as GP
        if self._engine():
            if self.rate != 1.0 and not GP.stretcher():
                return False
        elif not (self.gapless and self.fade_s <= 0 and self.rate == 1.0):
            return False
        if src is None or src.isEmpty() or self._sing_fits(src.isLocalFile()):
            return False
        return not GP.usable()

    def _gap_new(self) -> tuple:
        """The gapless player and its output; like _pair, its signals count only while it plays the song."""
        import gapless_player as GP
        gp = GP.GaplessPlayer(self)
        gp.set_space(self.space)
        gp.set_fx(self.fx if self.fx_on else None)
        gp.fade_began.connect(lambda n, pl=gp: pl is self.player and self._gap_faded(n))
        gp.fx_failed.connect(lambda why: self._note("local-fx-failed", why=why))
        if self.out is not None and not self._is_sing(self.player) and self.cast is None:
            gp.dev = self.out.device()          # where the plain player plays
        gp.mediaStatusChanged.connect(lambda st, pl=gp: pl is self.player and self._status(st))
        gp.playbackStateChanged.connect(lambda _s, pl=gp: pl is self.player and self._sample())
        gp.positionChanged.connect(lambda _p, pl=gp: pl is self.player and self._sample())
        gp.errorOccurred.connect(lambda err, why, pl=gp: pl is self.player and self._error(err, why))
        gp.advanced.connect(lambda url, pl=gp: pl is self.player and self._gap_on(url))
        gp.next_failed.connect(lambda why: self._note("local-gap-next-failed", why=why))
        gp.gap.connect(lambda late, gap, was, now: self._note(
            "local-gap-late", late=late, silent=gap, queue=was, queue_now=now))
        gp.stuck.connect(lambda why, at, tries: self._note("local-gap-stuck", why=why, at=at, tries=tries))
        gp.no_output.connect(lambda what, secs, pl=gp: pl is self.player and self._no_output(what, secs))
        return gp, GP.GaplessOut(gp)

    def _no_output(self, what: str, secs: float) -> None:
        """No sound output would open (a headset gone, the next one not there yet): the song waits
        in the player, which tries again by itself, so nothing is fetched anew. Given up on, it is
        paused where it was and Play tries once more."""
        self._note("local-no-output", what=what, after=secs)
        if what == "gave up":
            self.failed.emit("no sound output would open, so it is paused")

    def _gap_pick(self, src: QUrl) -> None:
        """A song is about to load: onto the gapless player when it fits, off it when not. Not
        from the Sing player: _sing_pick moves off that first."""
        want = self._gap_fits(src)
        on = self._gap_pair is not None and self.player is self._gap_pair[0]
        if want == on or (want and (self._is_sing(self.player) or self.cast is not None)):
            return
        try:
            self._stop()
        except Exception:                                   # noqa: BLE001
            pass
        if want:
            if self._gap_pair is None:
                self._gap_pair = self._gap_new()
            self._gap_whole = (self.player, self.out)
            self.player, self.out = self._gap_pair
            self._gap_whole[0].setSource(QUrl())            # its stream let go
            self.player.setPlaybackRate(self.rate)
        else:
            self._gap_pair[0].setSource(QUrl())             # its ffmpeg let go
            (self.player, self.out), self._gap_whole = self._gap_whole or self._pair(), None
            self.player.setPlaybackRate(self.rate)
        self._gap_next = None
        self._note("local-gap-one", on=want)
        self._apply_volume()

    def _gap_leave(self, why: str) -> None:
        """Off the gapless player mid-song (the speed changed): onto the plain one, where it was."""
        if self._gap_pair is None or self.player is not self._gap_pair[0]:
            return
        gp, pair = self.player, self._gap_whole or self._pair()
        self._gap_whole, self._gap_next = None, None
        self._note("local-gap-one", on=False, why=why)
        self._swap_player(pair, why)
        gp.setSource(QUrl())

    def set_space(self, mode: str) -> None:
        """Headphone sound (gapless_player.SPACES): onto the gapless player, or off it, as the
        gapless setting moves it; the song decoded again through it where it is."""
        self.space = mode
        if self._gap_pair is not None:
            self._gap_pair[0].set_space(mode)
        self.gap_recheck()

    def set_fx(self, state) -> None:
        """The Stereo Enhancer (enhancer.State; None or not on: off). On or off moves the song onto
        the gapless player or off it, where it is; a change while on is heard at once."""
        on = state is not None and bool(state.on)
        self.fx = state
        was, self.fx_on = self.fx_on, on
        if on:
            import enhancer
            import gapless_player as GP
            enhancer.prewarm()
            GP.prewarm()                    # the stretcher looked for, for other speeds
        if self._gap_pair is not None:
            self._gap_pair[0].set_fx(state if on else None)
        for pair in (self._sing_pair, self._sing_spare):
            if pair is not None:
                pair[0].set_fx(state if on else None)
        if self.cast is not None and hasattr(self.player, "set_fx"):
            self.player.set_fx(state if on else None)      # rendered for the speaker
        if was != on:
            self._note("local-fx", on=on)
            self.gap_recheck()

    def fx_heard(self) -> str:
        """"" when the enhancer is heard now; else why not (for the toolbar and the Sound page)."""
        if not self.fx_on:
            return "off"
        if self.cast is not None:
            return "on the speaker"
        if self._is_sing(self.player):
            return "" if self.player.fx_heard() else "starting"
        if self._gap_pair is None or self.player is not self._gap_pair[0]:
            import gapless_player as GP
            if GP.usable():
                return "needs ffmpeg"
            if self.rate != 1.0 and not GP.stretcher():
                return "this speed needs ffmpeg's rubberband or atempo"
            return "not playing"
        return "" if self._gap_pair[0].fx_heard() else "starting"

    def fx_stats(self) -> dict:
        gp = self._gap_pair[0] if self._gap_pair is not None else None
        return gp.fx_stats() if gp is not None and self.player is gp else {}

    def _gap_faded(self, n: float) -> None:
        """The gapless player began a crossfade of `n` seconds of sound."""
        self.last_fade = {"n": round(n, 1), "why": self._fade_kind, "at": _mono(),
                          "title": str(((self._gap_next or (None,))[0] or {}).get("title") or "")[:60],
                          "skip": (self._gap_next or (0,) * 6)[5]}
        self._note("local-fade", over=round(n, 2), one_output=True,
                   **({"smart": self._fade_kind} if self.fade_smart else {}))
        self.changed.emit()

    def space_heard(self) -> bool:
        """Is headphone sound heard now: on, and the song on the player that has it."""
        return (self.space != "off" and self._gap_pair is not None
                and self.player is self._gap_pair[0])

    def gap_recheck(self) -> None:
        """Crossfade or gapless changed in the settings: the song playing moves onto the gapless
        player, or off it, where it is (as Sing's switch does). It used to wait for a song to load
        fresh, and songs that go on by themselves on two players never do: crossfade on and off
        again left every join after on two players (their log, 2026-12-09)."""
        if self.player is None or self._cued or self.current is None or self.loading is not None:
            return
        if self._is_sing(self.player) or self.cast is not None:
            return                           # those players' own rules: _load picks at the next song
        on = self._gap_pair is not None and self.player is self._gap_pair[0]
        src = self.player.source()
        want = not src.isEmpty() and self._gap_fits(src)
        if want == on:
            return
        if not want:
            self._gap_leave("the crossfade or gapless setting changed")
            return
        if self._gap_pair is None:
            self._gap_pair = self._gap_new()
        plain = (self.player, self.out)
        self._note("local-gap-one", on=True, why="the crossfade or gapless setting changed")
        self._gap_pair[0].setPlaybackRate(self.rate)    # before it loads: decoded at this speed
        self._swap_player(self._gap_pair, "the crossfade or gapless setting changed")
        self._gap_whole, self._gap_next = plain, None
        plain[0].setSource(QUrl())                      # its stream let go

    def _gap_watch(self, left: float) -> None:
        """The gapless player plays: the next song named to it BLEND_LOAD before this one ends,
        to be written straight after its last sample; or named no more (the queue, repeat,
        sleep or the settings changed: this song then ends and the next loads as before)."""
        pl, nxt = self.player, None
        fade = cut = skip = 0.0
        if self.fade_s > 0:                  # one engine: crossfaded on this output
            fade, cut = self._fade_for()
            skip = self._fade_skip if self.fade_smart else 0.0
        if left <= BLEND_LOAD + fade + cut / self.rate and (self.gapless or fade > 0):
            nxt = self._next_src()
            was = self._gap_next
            if (nxt is None and was is not None
                    and (self._seek is not None or self._resume_at is not None or self._refetch is not None)
                    and self.idx + 1 < len(self.queue) and self.queue[self.idx + 1] is was[0]
                    and not self.stop_after and self.repeat != "one"):
                return                       # a seek or a fresh link under way: what was named stands
            if nxt is not None and not self._gap_fits(nxt[1]):
                nxt = None                   # one for the Sing player
        if nxt is None:
            if self._gap_next is not None:
                self._gap_next = None
                pl.set_next(None)
                self._note("local-gap-next", song="")
            return
        vol = self._base(self._cut_of(nxt[0]))
        was = self._gap_next
        if (was is not None and was[0] is nxt[0] and was[1] == nxt[1] and abs(was[2] - vol) < 1e-4
                and abs(was[3] - fade) < 0.05 and abs(was[4] - cut) < 0.05 and abs(was[5] - skip) < 0.05):
            return
        self._gap_next = (nxt[0], nxt[1], vol, fade, cut, skip)
        pl.set_next(nxt[1], vol, fade=fade, cut=cut, skip=skip)
        if was is None or was[0] is not nxt[0]:
            self._note("local-gap-next", left=round(left, 2), song=nxt[0].get("title", "")[:40])

    def _gap_on(self, url: QUrl) -> None:
        """The gapless player went on into the song named next: the queue moves on with it, as at
        a song's end, with nothing to load. One it should no longer have gone on to (the queue,
        repeat or sleep changed in its last moments) gives way to what the queue says."""
        nx, self._gap_next = self._gap_next, None
        if (nx is None or url != nx[1] or self._cued or self.idx + 1 >= len(self.queue)
                or self.queue[self.idx + 1] is not nx[0] or self.stop_after or self.repeat == "one"):
            self._note("local-gap-wrong", named=nx is not None, sleep=self.stop_after, repeat=self.repeat)
            if self.repeat == "one" and not self.stop_after:
                self._load()                 # this song again, from the top
            else:
                self.step(1, ended=True)
            return
        if self.log is not None:
            self._note("local-step", d=1, ended=True, at=self.idx, of=len(self.queue),
                       song=(self.current or {}).get("title", "")[:40], caller="gapless")
        self._by_skip, self.last_step, self._resume_at = False, 1, None
        self.idx += 1
        self._cut = self._cut_of(nx[0])
        self._apply_gain()
        self._load(already=url)

    # ------------------------------------------------------------ casting
    def _swap_player(self, pair, why: str) -> None:
        """Onto another player and output, at the place and in the state this one is in."""
        with self._lock:
            pos, at, on, _length = self._snap
        pos = self._resume_at if self._resume_at is not None else pos + ((_mono() - at) * self.rate if on else 0.0)
        self._blend_drop(why)
        try:
            self._stop()
        except Exception:                                   # noqa: BLE001
            pass
        self.player, self.out = pair
        self._seek = None
        self._apply_volume()
        if self.current is not None and not self._cued:
            with self._lock:
                self._resume_at = max(0.0, pos)             # once it has loaded: carry on from here
            self._load()
            with self._lock:
                self._resume_at = max(0.0, pos)
            if not on:
                QTimer.singleShot(0, self.pause)
        self.changed.emit()

    def cast_to(self, device) -> bool:
        """Play on `device` (cast.Dlna or cast.Chromecast) instead of this computer."""
        import cast as CA
        if not self._make():
            return False
        self.cast_stop(quiet=True)
        try:
            lan = CA.Lan(CA.lan_ip(device.host))
        except OSError as e:
            self.failed.emit(f"could not serve the song to {device.name}: {e}")
            return False
        CA._log[0] = self._note
        self.set_rate(1.0)
        cp = CA.CastPlayer(device, lan, parent=self, meta=lambda: (
            (self.current or {}).get("title", ""), (self.current or {}).get("artist", ""),
            (self.current or {}).get("art", "")))
        cp.set_fx(self.fx if self.fx_on else None)      # the songs rendered through it for the device
        cp.mediaStatusChanged.connect(lambda st, pl=cp: pl is self.player and self._status(st))
        cp.playbackStateChanged.connect(lambda _s, pl=cp: pl is self.player and self._sample())
        cp.positionChanged.connect(lambda _p, pl=cp: pl is self.player and self._sample())
        cp.errorOccurred.connect(lambda _e, why, pl=cp: pl is self.player and self._cast_lost(why))
        self._local_pair, self.cast = (self.player, self.out), (device, lan)
        self._note("local-cast", kind=device.kind, exact=device.exact)
        self._swap_player((cp, CA.CastOut(cp)), "casting")
        return True

    def cast_stop(self, quiet: bool = False) -> None:
        """Back onto this computer, where the device was in the song."""
        if self.cast is None:
            return
        (device, lan), cp = self.cast, self.player
        pair, self._local_pair, self.cast = self._local_pair, None, None
        self._note("local-cast-end")
        self._swap_player(pair, "casting ended")
        cp.close()
        lan.close()
        threading.Thread(target=device.close, daemon=True).start()
        cp.deleteLater()
        if quiet:
            self.pause()

    def _cast_lost(self, why: str) -> None:
        """The device stopped answering: the song carries on here, paused, and says why."""
        name = self.cast[0].name if self.cast else "the device"
        self.cast_stop(quiet=True)
        self.failed.emit(f"lost {name}: {why}")

    # ------------------------------------------------------------ crossfade and gapless
    def _next_src(self):
        """(next track, where it plays from) when that is known this moment, else None."""
        if (self.cast is not None or self.idx + 1 >= len(self.queue) or self.repeat == "one"
                or self.stop_after or self._cued
                or self._refetch is not None or self._resume_at is not None or self._seek is not None
                or (self.can_blend is not None and not self.can_blend())):
            return None
        t = self.queue[self.idx + 1]
        if not t.get("stream"):
            if not t.get("path"):
                return None
            return t, QUrl(t["path"]) if t.get("lan") else QUrl.fromLocalFile(t["path"])
        kept, _pick = self._heard_file(t, touch=False)
        if kept:
            return t, QUrl.fromLocalFile(kept)
        got = self.resolver.known(t) if self.resolver is not None else None
        return (t, QUrl(SR.wrap(got["url"]))) if got else None

    def _loudness(self, t: dict | None) -> float | None:
        """A song's loudness in dB: Deezer's (`level`), else measured from its file on disk
        (`measure`): an own file, or a stream once kept. None while neither is known. Songs
        Deezer had no loudness for were not turned down at all, 3-6 dB over the songs around
        them (2026-12-08)."""
        if t is None or self.level is None:
            return None
        g = self.level(t)
        if g is None and self.measure is not None:
            f = self._file_of(t)
            g = self.measure(f) if f else None
        return g

    def _cut_of(self, t: dict) -> float:
        g = self._loudness(t)
        return 0.0 if g is None else min(0.0, max(LEVEL_MOST, LEVEL_TARGET - g))

    def _file_of(self, t: dict | None) -> str:
        """The file on disk a song plays from, or "": its own, or the kept copy of a stream."""
        if not t:
            return ""
        if not t.get("stream"):
            return t.get("path") or ""
        return self._heard_file(t, touch=False)[0] or ""

    def _fade_for(self) -> tuple[float, float]:
        """(seconds the coming crossfade lasts, seconds of this song's end left out of it)."""
        self._fade_kind, self._fade_skip = "", 0.0
        if not (self.fade_smart and self.fade_s > 0 and self.edges is not None) \
                or self.idx + 1 >= len(self.queue):
            return self.fade_s, 0.0
        import smart_fade as SF
        a, b = self._file_of(self.current), self._file_of(self.queue[self.idx + 1])
        if not a or not b:
            self._fade_kind = "not on disk"
            return self.fade_s, 0.0
        ea, eb = self.edges(a), self.edges(b)
        self._fade_kind, self._fade_skip = SF.kind(ea, eb), SF.lead_in(eb)
        return SF.pick(ea, eb, self.fade_s)

    def fading(self) -> tuple[float, float, str] | None:
        """(seconds long, done 0..1, why) while a crossfade runs, else None."""
        if self._gap_pair is not None and self.player is self._gap_pair[0]:
            f = self.player.fading()
            return (f[0], f[1], self._fade_kind) if f else None
        b = self._blend
        if b is None or b["t0"] is None or not b["n"]:
            return None
        return b["n"], max(0.0, min(1.0, (_mono() - b["t0"]) / b["n"])), self._fade_kind

    def no_fade_why(self) -> str:
        """Why the next song would not be crossfaded into, "" when it would."""
        if self.cast is not None:
            return "casting"
        if self.idx + 1 >= len(self.queue):
            return "nothing next"
        if self.repeat == "one":
            return "repeat one"
        if self.stop_after:
            return "stop after this song"
        if self.can_blend is not None and not self.can_blend():
            return "listen along"
        t = self.queue[self.idx + 1]
        if t.get("stream") and not self._heard_file(t, touch=False)[0] and not (
                self.resolver is not None and self.resolver.known(t)):
            return "next song not found in time"
        return ""

    def _blend_watch(self, left: float) -> None:
        """`left` wall seconds of this song remain: load the next on the spare, then start the fade."""
        if self._gap_pair is not None and self.player is self._gap_pair[0]:
            self._gap_watch(left)            # one output: the next song is named to it, no spare
            return
        b = self._blend
        if b is None or b["t0"] is None:
            fade, trim = self._fade_for()
            left -= trim / self.rate            # the silence after the song is not waited out
        else:
            fade = b["n"]
        if b is None:
            if not (fade > 0 or self.gapless) or left > fade + BLEND_LOAD:
                return
            nxt = self._next_src()
            if nxt is None:
                return
            pl, out = self._blend_pair(nxt[1])
            out.setVolume(0.0)
            pl.setPlaybackRate(self.rate)
            pl.setSource(nxt[1])
            pl.pause()                       # loads, and waits at 0:00
            b = self._blend = {"t": nxt[0], "src": nxt[1], "t0": None, "n": 0.0, "swapped": False, "skip": 0.0,
                             "come": (pl, out), "gone": None}
            self._note("local-blend-load", left=round(left, 2), song=nxt[0].get("title", "")[:40])
        # Files only: a stream waiting at 0:00 was heard ~0.2 s sooner than a file, and starting it
        # GAP_LEAD early had both songs sounding for 0.21 s (2026-12-09, from the speakers).
        if (b["t0"] is None and self.fade_s <= 0 and self.gapless and not b.get("early")
                and left <= GAP_LEAD + GAP_LOOK and b["src"].isLocalFile()):
            b["early"] = True
            QTimer.singleShot(max(0, int((left - GAP_LEAD) * 1000)), Qt.TimerType.PreciseTimer,
                              lambda: self._gap_start(b))
        if b["t0"] is None and self.fade_s > 0 and left <= fade:
            if self.idx + 1 >= len(self.queue) or self.queue[self.idx + 1] is not b["t"] or self._next_src() is None:
                self._blend_drop("the queue changed")
                return
            b["t0"], b["n"] = _mono(), max(0.5, min(fade, left))
            b["skip"] = getattr(self, "_fade_skip", 0.0) if self.fade_smart else 0.0
            if b["skip"] > 0:                    # its leading silence is not faded into (smart_fade.lead_in)
                b["come"][0].setPosition(int(b["skip"] * 1000))
            b["come"][0].play()
            self._blend_tick.start()
            self.last_fade = {"n": round(b["n"], 1), "why": self._fade_kind, "at": _mono(),
                              "title": str(b["t"].get("title") or "")[:60], "skip": b["skip"]}
            self._note("local-fade", over=round(b["n"], 2), **({"smart": self._fade_kind} if self.fade_smart else {}),
                       **({"skip": b["skip"]} if b["skip"] else {}))
            self.changed.emit()

    def _gap_start(self, b: dict) -> None:
        """Gapless: the waiting song plays now, GAP_LEAD before this one ends, at its own
        volume. This one plays out; its EndOfMedia hands over as before (_blend_swap)."""
        if (self._blend is not b or b["t0"] is not None or self.player is None
                or self.idx + 1 >= len(self.queue) or self.queue[self.idx + 1] is not b["t"]):
            return
        from PyQt6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            return
        pl, out = b["come"]
        out.setVolume(self._base(self._cut_of(b["t"])))
        pl.play()
        left = (self.player.duration() - self.player.position()) / 1000.0 / self.rate
        self._note("local-gapless", left=round(left, 3))

    def _base(self, cut: float) -> float:
        return self._level() * 10 ** (cut / 20.0) * self._fade

    def _level(self) -> float:
        """Qt's own gain for the bar: 1 while the mixer holds our volume, the
        cubic scale otherwise -- and 0 at 0 either way. A stream the mixer has
        not caught yet (every seek opens a new one, and the desktop gives it
        the volume it remembers for us, after a moment) is then still silent
        under a mute, such as the editor's."""
        if self.volume <= 0.0:
            return 0.0
        return 1.0 if self._gain_one else MV.gain(self.volume)

    def _blend_step(self) -> None:
        """A crossfade's volumes, equal power; the song changes hands half way."""
        b = self._blend
        if b is None or b["t0"] is None:
            self._blend_tick.stop()
            return
        k = max(0.0, min(1.0, (_mono() - b["t0"]) / b["n"]))
        if k >= 0.5 and not b["swapped"]:
            if not self._blend_swap():
                return
        out_gone, out_come = (b["gone"][1], self.out) if b["swapped"] else (self.out, b["come"][1])
        cut_gone, cut_come = (b["cut_was"], self._cut) if b["swapped"] else (self._cut, self._cut_of(b["t"]))
        out_gone.setVolume(self._base(cut_gone) * math.cos(k * math.pi / 2))
        out_come.setVolume(self._base(cut_come) * math.sin(k * math.pi / 2))
        if k >= 1.0:
            self._blend = None
            self._blend_tick.stop()
            b["gone"][0].stop()
            b["gone"][0].setSource(QUrl())
            self._apply_gain()

    def _blend_pair(self, src: QUrl) -> tuple:
        """The pair the next song fades in on: a Sing player when Sing can play it (the second
        one if the first is playing), else the plain spare. Two different songs need not be in
        step, so two Sing players at once is fine; two copies of one song is what is not."""
        if self._sing_fits(src is not None and src.isLocalFile()):
            spare = self.player is (self._sing_pair or (None,))[0]
            self._sing_make(spare=spare)
            return self._sing_spare if spare else self._sing_pair
        if self._spare is None:
            self._spare = self._pair()
        return self._spare

    def _blend_hand(self, old: tuple) -> None:
        """After a blend's hand-over, the pairs named for what they are again: `_spare` a plain
        pair not playing, `_sing_pair` the Sing one playing (or to play), `_whole_pair` the plain
        one to go back to while it does."""
        was, now = self._is_sing(old[0]), self._is_sing(self.player)
        if not was and not now:
            self._spare = old
        elif not was:
            self._whole_pair = old
        elif now:
            self._sing_pair, self._sing_spare = self._sing_spare, self._sing_pair
        else:
            self._spare, self._whole_pair = self._whole_pair, None

    def _blend_swap(self, start: bool = False) -> bool:
        """The spare becomes the player and the queue moves on; `start`: it was waiting (gapless)."""
        b = self._blend
        if self.idx + 1 >= len(self.queue) or self.queue[self.idx + 1] is not b["t"]:
            self._blend_drop("the queue changed")
            return False
        b["swapped"], b["cut_was"] = True, self._cut
        b["gone"] = (self.player, self.out)
        self.player, self.out = b["come"]
        self._blend_hand(b["gone"])
        self._by_skip, self.last_step, self._resume_at = False, 1, None
        self.idx += 1
        if start:
            self._blend = None
            b["gone"][0].stop()
            b["gone"][0].setSource(QUrl())
            self._cut = self._cut_of(b["t"])
            self._apply_gain()               # it waited at volume 0
            self.player.play()
        self._load(already=b["src"])
        return True

    def _blend_drop(self, why: str = "") -> None:
        """No blend after all: the spare is silenced, the song playing is at its own volume."""
        b, self._blend = self._blend, None
        if b is None:
            return
        self._blend_tick.stop()
        idle = b["gone"] if b["swapped"] else b["come"]
        if idle[0] is not self.player:
            idle[0].stop()
            idle[0].setSource(QUrl())
        self._note("local-blend-drop", why=why, fading=b["t0"] is not None, swapped=b["swapped"])
        self._apply_gain()

    @staticmethod
    def _take(t: dict, got: dict, single: bool = True) -> None:
        """A resolution's Spotify id and Apple's fuller name and credits, onto the track;
        the single's cover over the album's when `single` (the Cover art setting)."""
        import stream_source as SS
        t["spotify"] = got.get("spotify") or t.get("spotify", "")
        meta = got.get("meta") or {}
        for x, v in meta.items():
            # YouTube's art is a video frame or some copy's cover (maybe a compilation's): the release's beats it
            if v and x not in ("art", "single"):
                t[x] = v
        if single and meta.get("single") and meta.get("single_v") == SS.SINGLE_V:   # older rules' pick: not shown
            t["art"], t["art_single"] = meta["single"], True
        elif meta.get("art") and (not t.get("art") or SS.youtube_art(t.get("art", "")) or t.get("art_single")):
            t["art"] = meta["art"]
            t.pop("art_single", None)

    def recover(self) -> None:
        """The Cover art setting changed: the playing song's cover picked again from what is kept."""
        t = self.current
        if not t or not t.get("stream") or self.resolver is None:
            return
        kept = (self.resolver.ids.get(self.resolver.key(t)) or {}).get("meta") or {}
        if kept:
            self._take(t, {"spotify": t.get("spotify", ""), "meta": kept}, self.cover() == "single")
            self.changed.emit()

    AHEAD_MIN, AHEAD_MAX = 3, 10
    QUICK = 10.0         # a skip within this long of the song changing continues a run of skips
    BURSTS_KEPT = 20     # runs remembered: the longest of these sets how far ahead to resolve

    @property
    def AHEAD(self) -> int:                              # noqa: N802
        """Songs resolved ahead: the longest recent run of quick skips, so its last song is ready."""
        return max(self.AHEAD_MIN, min(self.AHEAD_MAX, max(self.bursts[-self.BURSTS_KEPT:], default=0)))

    def _note_skip(self) -> None:
        now = _mono()
        if self._by_skip and self.bursts and now - self._changed_at < self.QUICK:
            self.bursts[-1] += 1
        else:
            self.bursts.append(1)
            del self.bursts[:-self.BURSTS_KEPT]

    STALL = 0.6         # playing but not moving for this long: the clock waits instead of running on
    SEEK_WAIT = 3.0      # longest a seek holds the clock before the position is trusted again
    END_STUCK = 1.5      # at the end and not moving for this long: the song is over
    KICK_AFTER = 2.0     # playing, buffered and not moving this long: seek to the same place to start it
    KICKS = 2            # at most this many such seeks per stall (at 2 s, then 4 s)
    STOP_WAIT = 1500     # ms a stop nobody asked for must last before the stream is fetched anew

    def _prefetch(self) -> None:
        """Resolve the next few streams while this one plays, so skipping does not wait."""
        self.near_end.emit()          # every song: autoplay keeps the queue topped up
        if self.level is not None:
            for t in self.queue[self.idx + 1:self.idx + 3]:
                self._loudness(t)     # asked for ahead, so the next song starts at its level
        self._prefetch_quiet()

    def on_resolved(self, key: str, info) -> None:
        t = self.current
        if (self.sing_on and info and info.get("url") and 0 <= self.idx + 1 < len(self.queue)
                and key == self.resolver.key(self.queue[self.idx + 1])):
            QTimer.singleShot(self.SING_AHEAD_WAIT, self._sing_ahead)
        if t is not None and key == self._refetch and self.loading != key:
            self._refetch = None
            if info and info.get("url"):
                self._switch(info)
            else:
                self.failed.emit((info or {}).get("error") or "the stream dropped")
            return
        if t is None or self.loading != key:
            return
        self.loading, self._refetch = None, None
        if not info or not info.get("url"):
            self.failed.emit((info or {}).get("error") or "this song could not be found to stream")
            # blocked: the next song fails alike, and skipping through the queue asks YouTube again each time
            if self.idx + 1 < len(self.queue) and not (info or {}).get("blocked"):
                self.step(1)
            return
        self._load()

    def _note(self, event: str, **kw) -> None:
        if self.log is not None:
            try:
                self.log(event, **kw)
            except Exception:                            # noqa: BLE001
                pass

    def _status(self, st) -> None:
        from PyQt6.QtMultimedia import QMediaPlayer
        S = QMediaPlayer.MediaStatus
        if self.log is not None and (self._seek is not None or self._stalled_at is not None):
            self._note("local-status", st=st.name, pos=round(self.player.position() / 1000.0, 3))
        if (self._resume_at is not None and st in (S.LoadedMedia, S.BufferedMedia)
                and self._resume_src is not None and self.player.source() == self._resume_src):
            # The old stream's stop() reports LoadedMedia too; spending the place on it
            # started the new link at 0:00.
            at, self._resume_at = self._resume_at, None
            self._do("seek", at)            # held like a clicked line until the audio is heard there
            return
        if st == S.BufferedMedia and not self.player.hasAudio():
            self._note("local-silent", stream=bool((self.current or {}).get("stream")))
        if st == S.EndOfMedia:
            length = self.player.duration() / 1000.0
            if length and self._snap[0] < length - 5 and self.current and self.current.get("stream"):
                # the stream was cut short, not the song over: fetch it again and carry on
                with self._lock:
                    self._resume_at = self._heard   # stopped: hold the place, not Qt's
                self._error(None, "the stream ended early")
                return
            if self.fade_s > 0 and self._blend is None:
                self.last_fade = {"n": 0.0, "why": self.no_fade_why() or "next song not loaded in time",
                                  "at": _mono(), "title": ""}
            self.step(1, ended=True)

    def step(self, d: int, ended: bool = False) -> None:
        if not self.queue:
            return
        if self.log is not None:            # who moved the queue: Next/Previous, a song's end, a failed find
            import traceback
            who = " < ".join(f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_stack()[:-1][-4:]))
            self._note("local-step", d=d, ended=ended, at=self.idx, of=len(self.queue),
                       song=(self.current or {}).get("title", "")[:40], caller=who)
        skip = d > 0 and not ended
        if skip:
            self._note_skip()
        self._by_skip = skip
        self.last_step = 1 if d > 0 else -1
        if self._cued:                     # Next/Previous on a restored queue: start it moving
            if not self._make():
                return
            self._cued = False
            self._starts()
            self.idx = max(0, min(len(self.queue) - 1, self.idx + d))
            self._resume_at = None
            self._load()
            return
        self._resume_at = None
        if ended and self.stop_after:
            # Sleep at the song's end: the next one waits cued, as a restored queue does.
            self.stop_after, self.slept = False, True
            self._blend_drop("sleep")
            self._stop()
            if self.idx + 1 < len(self.queue):
                self.idx, self._cued = self.idx + 1, True
                with self._lock:
                    self._snap = (0.0, _mono(), False, 0.0)
            self._note("local-sleep", at=self.idx, of=len(self.queue))
            self._sample()
            self.changed.emit()
            return
        if ended and self.repeat == "one":
            self.player.setPosition(0)
            self.player.play()
            return
        if ended and self._blend is not None and self._blend["t0"] is None:
            if self._blend_swap(start=True):     # gapless: the next song was loaded and waiting
                return
        self._blend_drop("a step")
        if d < 0 and self._snap[0] > 3.0:
            self.player.setPosition(0)
            return
        n = self.idx + d
        if n >= len(self.queue):
            if self.repeat != "all" and skip and self.can_grow is not None and self.can_grow():
                # autoplay is still finding songs: stopping rewound this one to 0:00 (2026-10-28)
                self.wants_next = True
                self.ran_out.emit()
                return
            if self.repeat != "all":
                self._stop()
                self.ended = True
                self._sample()
                self.changed.emit()
                self.ran_out.emit()
                return
            n = 0
        self.idx = max(0, n)
        if not ended and self._paused_at is not None:      # skipped while paused: it plays from here
            self._starts()
        self._load()

    def jump(self, i: int) -> bool:
        """Queue row `i` plays now, as a click on it in Home does."""
        if not self.active or not 0 <= i < len(self.queue) or i == self.idx:
            return False
        self.last_step = 1 if i > self.idx else -1
        self.idx, self.ended = i, False
        if self._paused_at is not None:
            self._starts()
        self._load()
        return True

    def toggle(self) -> None:
        if self._cued:
            self.start_cued()
            return
        if self.player is None:
            return
        from PyQt6.QtMultimedia import QMediaPlayer
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._blend_drop("paused")
            self.player.pause()
        elif self._dead():
            self._starts()
            self._again()
        else:
            self._starts()
            self.player.play()
        self._sample()

    def _dead(self) -> bool:
        """The song would not play and was given up on: its source plays no more."""
        from PyQt6.QtMultimedia import QMediaPlayer
        return (self.current is not None and self.player is not None and self.cast is None and not self._cued
                and self.loading is None and self._refetch is None
                and self.player.mediaStatus() == QMediaPlayer.MediaStatus.InvalidMedia
                and self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState)

    def _again(self) -> None:
        """Play on a song given up on (_dead): loaded afresh, from where it was. Played as it
        stood, the dead source ended at once and the queue moved on (2026-12-15)."""
        t = self.current
        at = self._resume_at if self._resume_at is not None else self._heard
        self._note("local-again", at=round(at, 3))
        t["_retries"] = 0
        if t.get("stream") and self.resolver is not None:
            self.resolver.live.pop(self.resolver.key(t), None)      # the link that would not play
        with self._lock:
            self._resume_at = at if at > 0 else None
        self._load()

    def pause(self) -> None:
        self._blend_drop("paused")
        if self.player is not None:
            self.player.pause()
            self._sample()

    def stand_down(self) -> None:
        """Another player is wanted now: pause, and stop being followed. A link still on its way
        would start the song over that player when it lands: the song waits for Play instead."""
        self.pause()
        self.active = False
        if self.loading is not None or self._refetch is not None:
            if self.loading is None and self._resume_at is None:
                self._resume_at = self._heard
            self.loading = self._refetch = None
            self._cued = True

    def set_volume(self, v: float) -> None:
        self.volume = max(0.0, min(1.0, v))
        self._apply_volume()

    def _apply_volume(self) -> None:
        """Into the mixer where there is one (the desktop's per-app volume shows it), else as
        Qt's gain on the mixer's cubic scale -- straight amplitude puts all the quiet under 10%."""
        self.mixer.set(self.volume)
        self._apply_gain()

    def _apply_gain(self) -> None:
        if self.cast is not None:
            # The device's own volume is the bar; the desktop mixer has no say over it.
            self.out.setVolume(self.volume * 10 ** (self._cut / 20.0) * self._fade)
            return
        if self._blend is not None and self._blend["t0"] is not None:
            return                           # mid-crossfade: _blend_step sets both outputs
        if self.out is not None:
            self.out.setVolume(self._level()
                               * 10 ** (self._cut / 20.0) * self._fade)

    def set_rate(self, rate: float) -> None:
        """Playback speed, RATE_MIN..RATE_MAX. The snapshot is re-anchored first, so the words do not jump."""
        rate = 1.0 if self.cast is not None else max(RATE_MIN, min(RATE_MAX, round(float(rate), 2)))
        if rate == self.rate:
            return
        self._sample()
        self._blend_drop("the speed changed")
        self.rate = rate
        on_gap = self._gap_pair is not None and self.player is self._gap_pair[0]
        if on_gap and not self._gap_fits(self.player.source()):
            self._gap_leave("the speed changed")       # at 1x only, unless its own sound is on
        if self.player is not None:
            self.player.setPlaybackRate(rate)          # the gapless player: decoded again, stretched
        self.gap_recheck()
        self._note("local-rate", rate=rate)
        self._sing_apply()
        self.changed.emit()

    def _out_lag(self) -> float:
        """Song seconds Qt's position is ahead of the sound: the output's delay, and the stretcher's off 1x."""
        if self.cast is not None:
            return 0.0                       # the device says where its own sound is
        d = OD.delay()
        if d and self.player is not None:
            src = self.player.source()
            d = OD.for_source(src.toLocalFile() or src.path(), d)
        return d * self.rate + OD.stretch(self.rate) if d or self.rate != 1.0 else 0.0

    def set_fade(self, k: float) -> None:
        if k != self._fade:
            self._fade = k
            self._apply_gain()

    def _cut_want(self) -> float:
        """dB the current song should be turned down by: 0 when off or its loudness is not known."""
        g = self._loudness(self.current)
        return 0.0 if g is None else min(0.0, max(LEVEL_MOST, LEVEL_TARGET - g))

    def _level_song(self, glide: bool) -> None:
        """The cut for this song: at once on a new song, glided to when it changes mid-song."""
        now = _mono()
        if glide and now - self._cut_at < 0.2:
            return
        want, most = self._cut_want(), LEVEL_GLIDE * min(0.5, now - self._cut_at)   # a pause is not a glide
        self._cut_at = now
        if want == self._cut:
            return
        self._cut = max(self._cut - most, min(self._cut + most, want)) if glide else want
        self._apply_gain()

    def _mixer_holds(self) -> None:
        if not self._gain_one:
            self._gain_one = True
            self._apply_volume()

    def _mixer_moved(self, v: float) -> None:
        """Moved from the desktop's mixer: the bar follows."""
        self.volume = v
        self.changed.emit()

    def _do(self, what: str, arg: float) -> None:
        if what == "seek" and self.player is not None:
            to, now = max(0.0, arg), _mono()
            from PyQt6.QtMultimedia import QMediaPlayer
            early = self.loading is not None or self._dead() or (
                self.player.mediaStatus() == QMediaPlayer.MediaStatus.LoadingMedia
                and self._resume_src is not None and self.player.source() == self._resume_src)
            if self.log is not None:
                self._note("local-seek", to=round(to, 3), was=round(self._heard, 3),
                           st=self.player.mediaStatus().name, stream=bool((self.current or {}).get("stream")),
                           **({"held": True} if early else {}))
            if early:
                # not loaded yet (a lookup, a link not served yet): Qt drops the seek, so it starts there
                # (a song given up on: once Play loads it again)
                with self._lock:
                    self._resume_at = to
                    self._snap = (to, now, self._snap[2], self._snap[3])
                return
            self._blend_drop("a seek")
            if self._to_kept(to, now):
                return
            self._seek = [to, now, None]
            with self._lock:
                self._snap = (to, now, self._snap[2], self._snap[3])
            self.player.setPosition(int(to * 1000))
            self._sample()
        elif what == "PlayPause":
            self.toggle()
        elif what == "Next":
            self.step(1)
        elif what == "Previous":
            self.step(-1)
        elif what == "volume":
            self.set_volume(arg)
        elif what == "sing-want":      # a stream has just been kept: it can be sung over now
            self._sing_apply()
            self._sing_want()

    def _kept_instead(self, t: dict | None) -> str:
        """The kept file of the stream playing from a link, or ""."""
        if (t is None or not t.get("stream") or self.sing_on or self.cast is not None
                or self.player.source().isLocalFile()):
            return ""
        return self._heard_file(t)[0] or ""

    def _to_kept(self, to: float, now: float, on: bool | None = None) -> bool:
        """A seek in a stream already kept whole goes onto the file: a new request upstream
        held each stream seek 0.4-0.7 s (11-30), a file's are tens of ms. `on`: play after
        (None: as it is now)."""
        kept = self._kept_instead(self.current)
        if not kept:
            return False
        if on is None:
            on = self._snap[2]
        self._note("local-to-kept", to=round(to, 3))
        self._resume_src = QUrl.fromLocalFile(kept)
        with self._lock:
            self._resume_at = to                # _status seeks there once the file is loaded
            self._snap = (to, now, on, self._snap[3])
        self.player.setSource(self._resume_src)
        self.player.play() if on else self.player.pause()
        self._tick.start()
        self._sample()
        return True

    def _sample(self) -> None:
        if self.player is None:
            return
        from PyQt6.QtMultimedia import QMediaPlayer
        on = self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
        was_on = self._snap[2]
        if on:
            self._paused_at = None
            if not self._tick.isActive():      # a Qt stop then play with no load: the clock would hold
                self._tick.start()
                if not was_on:
                    self._moved_at = _mono()
                elif _mono() - self._snap[1] > 1.0:
                    self._note("local-tick-back", gap=round(_mono() - self._snap[1], 3),
                               st=self.player.mediaStatus().name)
        elif self._snap[2] and self._paused_at is None:
            self._paused_at = _mono()
        pos, length = self.player.position() / 1000.0, self.player.duration() / 1000.0
        now = _mono()
        if self._seek is not None:
            to, when, landed = self._seek
            if not on or now - when > self.SEEK_WAIT or (
                    landed is not None and abs(landed - to) < 1.0 and 0.001 < pos - landed < 1.0):
                self._seek = None              # heard moving on from where it landed (or given up on)
                self._note("local-seek-heard", to=round(to, 3), after=round(now - when, 3), pos=round(pos, 3),
                           why="paused" if not on else "gave up" if now - when > self.SEEK_WAIT else "moving")
            else:
                if landed is None or abs(pos - landed) >= 1.0:
                    self._seek[2] = pos        # the old place, then where the seek landed
                pos = to                       # refilling: the words wait at the line
        if on:
            if length > 0 and (self._blend is not None or self.fade_s > 0 or self.gapless
                               or self._gap_next is not None):
                self._blend_watch((length - pos) / self.rate)
            self._level_song(glide=True)
            # A new source on its way to the place says 0:00 till it is there: that is not heard
            # (taken for it, a song whose links failed lost its place, 2026-12-15).
            self._heard = pos if self._resume_at is None else self._resume_at
            # (Sing needs the file: with it on, a stream is kept as soon as it plays)
            if pos >= (SING_KEEP_AFTER if self.sing_on else HS.HEARD_AFTER) and self.store is not None \
                    and self._kept_for is not self.current:
                self._keep_heard()
        if abs(pos - self._snap[0]) > 0.001 or not on:
            if self._stalled_at is not None:
                self._note("local-stall-end", lasted=round(now - self._stalled_at, 3), pos=round(pos, 3),
                           playing=on)
                self._stalled_at = None
            self._kicks = 0
            self._moved_at = now
        elif self._stalled_at is None and now - self._moved_at > self.STALL:
            self._stalled_at = self._moved_at
            if self.log is not None:
                self._note("local-stall", pos=round(pos, 3), st=self.player.mediaStatus().name)
        elif (self._stalled_at is not None and self._seek is None and self.loading is None
                and self._kicks < self.KICKS and now - self._stalled_at > self.KICK_AFTER * (1 + self._kicks)
                and not (length and pos >= length - 1.0)
                and self.player.mediaStatus() in (QMediaPlayer.MediaStatus.BufferedMedia,
                                                  QMediaPlayer.MediaStatus.LoadedMedia)):
            # Playing, buffered, and the clock still: a stream sought while paused can resume
            # like this and never move (12-12, 6 s at 177.11 until a line was clicked). A seek
            # to the same place, as the click did, starts it.
            self._kicks += 1
            self._note("local-stall-kick", pos=round(pos, 3), n=self._kicks,
                       after=round(now - self._stalled_at, 3),
                       stream=bool((self.current or {}).get("stream")))
            self._seek = [pos, now, None]
            self.player.setPosition(int(pos * 1000))
        with self._lock:
            self._snap = (pos, now, on, length)
        if not on and self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState:
            self._tick.stop()
            if was_on and self.current is not None and _mono() - self._stop_asked > 1.0:
                t, src, at = self.current, self.player.source(), pos
                QTimer.singleShot(self.STOP_WAIT, lambda: self._unasked_stop(t, src, at))
        elif on and length and pos >= length - 1.0 and now - self._moved_at > self.END_STUCK:
            # at the end and not moving, but never said EndOfMedia: it has finished
            self._moved_at = now
            self.step(1, ended=True)

    # ------------------------------------------------------------ any thread
    def reading(self) -> dict:
        t = self.current or {}
        if t and not t.get("stream"):
            t = self.seen(t)
        with self._lock:
            pos, at, on, length = self._snap
        now = _mono()
        held = False
        if self._resume_at is not None:
            pos, at, held = self._resume_at, now, on      # loading to carry on from here: not Qt's 0:00
        elif on and self._seek is not None:
            pos, at, held = self._seek[0], now, True     # sought: words wait for the audio there
        elif on and now - self._moved_at < self.STALL:
            pos, at = pos + (now - at) * self.rate, now
        elif on:
            at, held = now, True            # stalled (buffering): hold where the audio is
        if held:
            self._floor = pos
        elif on and self._out_lag():
            # Qt's position is ahead of the sound by the output's delay; not back before a hold's end
            q = pos - self._out_lag()
            pos = max(q, self._floor) if self._floor <= pos else max(0.0, q)
        if t.get("stream"):
            sid = self.resolver.spotify_of(t) if self.resolver else t.get("spotify", "")
            # Unresolved, with no Spotify id yet: no track, rather than one id now and another in a second.
            tid = sid or (None if self.loading else _key(t.get("title", ""), t.get("artist", "")))
            # An id found mid-song reloads its lyrics: welcome where the name key had no Spotify id
            # (Spicy was never asked), not where the window had found its own (2026-10-30).
            kept = self._tid_held             # not `held`: that is the audio hold this reading sends
            if kept is None or kept[0] is not t:
                if tid:
                    self._tid_held = (t, tid)
            elif tid and tid != kept[1]:
                import lyric_sources as LS
                if LS.spotify_id_known(kept[1]) not in (None, "", tid):
                    tid = kept[1]
            if self.loading:
                pos, on, length = (self._resume_at or 0.0), False, (t.get("ms") or 0) / 1000.0
        else:
            tid = t.get("tid") or _key(t.get("title", ""), t.get("artist", ""))
            # being identified: no track for a moment, rather than the tags' id now and the song's next
            if self.ident is not None and self.ident.pending(t) and now - self._changed_at < self.IDENT_WAIT:
                tid = None
        return {"tid": tid,
                "status": "Playing" if on else "Paused", "pos": pos, "at": at, "held": held, "rate": self.rate,
                "volume": self.volume, "source": "local", "who": APP,
                "meta": {"title": t.get("title", ""), "artist": t.get("artist", ""),
                         "artists": [a.get("name", "") for a in t.get("artists") or [] if isinstance(a, dict)],
                         "album": t.get("album", ""), "album_artist": "",
                         "art": t.get("art", ""), "length": length or t.get("ms", 0) / 1000.0,
                         "art_single": bool(t.get("art_single")),   # a single's cover: its animation is the single's too
                         "path": t.get("path", ""),
                         # the YouTube upload the audio is: its captions put the lyrics on its clock
                         # the pick, not the live link: a kept file or an old link has none
                         "yt": (t.get("yt") or (self.resolver.yt_of(t)
                                if self.resolver is not None else "")) if t.get("stream") else "",
                         # an upload picked by hand (YouTube tab, a pasted link): its own recording, its own offset
                         "upload": t.get("yt", "") if t.get("stream") else "",
                         "url": (QUrl.fromLocalFile(t["path"]).toString() if t.get("path") else "")}}

    def tell(self, what: str, arg: float = 0.0) -> None:
        self._cmd.emit(what, float(arg))


class LocalOverlay:
    """The window's transport with the local player in front while it is in use."""

    HAND_BACK = 2.0

    def __init__(self, inner, local: LocalPlayer) -> None:
        self.inner, self.local = inner, local
        self.pinned: str | None = None      # "mild", "spotify", a session's name, or None
        self.pin_name = ""
        self.pin_lost = ""                  # set when a pinned player went away (for a toast)
        self.radio = None                   # radio.RadioPlayer once the window has one: in front of both

    def on_air(self) -> bool:
        """A radio station is what the window follows."""
        return self.radio is not None and self.radio.active

    def _session(self):
        """The part that lists every player (bus / media transport / now-playing), if any."""
        for part in (self.inner, getattr(self.inner, "backup", None)):
            if part is not None and hasattr(part, "_sessions"):
                return part
        return None

    def pin(self, who: str | None, name: str = "") -> None:
        """Follow only this player until unpinned: "mild", "spotify", or a session's name."""
        sess, inner = self._session(), self.inner
        if sess is not None:
            sess.pinned = None
        if hasattr(inner, "pin_side"):
            inner.pin_side = None
        self.pinned, self.pin_name, self.pin_lost = who, name if who else "", ""
        if who is None or who == "mild":
            if who == "mild" and self.local.current is not None:
                self.local.active = True
            return
        self.local.stand_down() if self.local.active else None
        home = getattr(sess, "HOME", "") if sess is not None else ""
        if who == "spotify" or (home and who == home):
            if hasattr(inner, "pin_side"):
                inner.pin_side = "primary"
            elif sess is not None and home:
                sess.pinned = home
        elif sess is not None:
            sess.pinned = who
            sess.who = who
            if hasattr(inner, "pin_side"):
                inner.pin_side = "backup"

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def mine(self) -> bool:
        return self.local.active and self.local.current is not None

    def remote_name(self) -> str:
        """"Mild Lyrics on <device>" while Mild Connect's playing device is followed, else ""."""
        return (self.pin_name or "Mild Connect") if self._remote() is not None else ""

    @property
    def name(self) -> str:
        if self._remote() is not None:
            return self.remote_name()
        return APP if self.mine() or self.on_air() else getattr(self.inner, "name", "")

    @property
    def app(self) -> str:
        # as its sound is named in the mixer (PULSE_PROP application.name), for audio_sink;
        # another device's sound is in no mixer here, so its name matches none
        if self._remote() is not None:
            return self.remote_name().lower()
        return "mild lyrics" if self.mine() or self.on_air() else getattr(self.inner, "app", "spotify")

    @property
    def HAS_VOLUME(self) -> bool:                       # noqa: N802
        if self._remote() is not None:
            return True                                 # Connect carries the device's volume
        return True if self.mine() or self.on_air() else bool(getattr(self.inner, "HAS_VOLUME", False))

    def _remote(self):
        """Mild Connect's playing device, while it is the one pinned: read and steered here, in front of
        everything, so it is followed whatever else this machine can read (no bus, no Spotify)."""
        r = getattr(self, "remote", None)
        return r if r is not None and self.pinned == getattr(r, "WHO", "") else None

    def read(self, want_volume: bool) -> dict:
        r = self._remote()
        if r is not None:
            got = r.transport_reading(want_volume)
            if got is not None:
                return got
            self.pin_lost, self.pinned = self.pin_name or "the other device", None
        if self.pinned not in (None, "mild", "spotify"):
            sess = self._session()
            if sess is not None and sess.pinned is None:
                # the pinned player went away: follow whoever plays again
                self.pin_lost, self.pinned = self.pin_name or "the pinned player", None
                if hasattr(self.inner, "pin_side"):
                    self.inner.pin_side = None
        if self.on_air():
            if not self.radio.playing and self.radio.paused_for() > self.HAND_BACK:
                # the station is paused and something plays elsewhere (the own player too): follow that
                try:
                    got = self.local.reading() if self.mine() else self.inner.read(want_volume)
                except Exception:                            # noqa: BLE001
                    got = None
                if got is not None and got.get("status") == "Playing":
                    self.radio.active = False       # only the flag: this is the clock's thread
                    return got
            return self.radio.reading()
        if self.mine():
            if (self.pinned != "mild" and not self.local.playing()
                    and self.local.paused_for() > self.HAND_BACK):
                # paused here and something started elsewhere: follow that again
                try:
                    got = self.inner.read(want_volume)
                except Exception:                            # noqa: BLE001
                    got = None
                if got is not None and got.get("status") == "Playing":
                    self.local.active = False
                    return got
            return self.local.reading()
        return self.inner.read(want_volume)

    @property
    def holds_seeks(self) -> bool:
        """Its readings say "held" until a seek is heard: the clock waits from the seek on."""
        return self.mine() and not self.on_air()

    def seek(self, seconds: float) -> None:
        if self._remote() is not None:
            self.remote.command("seek", seconds)
            return
        if self.on_air():
            return                              # a live stream has no other place
        if self.mine():
            self.local.tell("seek", seconds)
        else:
            self.inner.seek(seconds)

    def set_volume(self, v: float) -> None:
        if self._remote() is not None:
            self.remote.command("volume", v)
        elif self.on_air():
            self.radio.set_volume(v)
        elif self.mine():
            self.local.tell("volume", v)
        else:
            self.inner.set_volume(v)

    def command(self, name: str) -> None:
        if self._remote() is not None:
            self.remote.command(name)
        elif self.on_air():
            self.radio.command(name)            # PlayPause; the window says a station has no next
        elif self.mine():
            self.local.tell(name)
        else:
            self.inner.command(name)

    def drop(self) -> None:
        self.inner.drop()
