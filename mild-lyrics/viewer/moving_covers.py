"""Apple Music's moving covers: found, fetched and played."""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import queue
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from collections import deque, OrderedDict

from PyQt6.QtCore import pyqtSignal, QObject
from PyQt6.QtGui import QImage

import lyric_sources as LS
import noconsole
from drawing import motion_stream as MS
from system import memory_mode as MM
from .artwork import QUIET
from .config import INDEX
from .pictures import cover_look

MOTION_DIR = INDEX.parent / "motion"
MOTION_FPS = 30
MOTION_SECS = 60.0              # a cap: a loop cut short jumps at its seam
MOTION_PX = 720
MOTION_BUDGET = 192 << 20
MOTION_SLICE_MS = 4.0
MOTION_MEMO = MOTION_DIR / "known.json"
MOTION_MISS_TTL = 30 * 86400
MOTION_MISS_SINCE = 1797089764   # misses before H.264 was preferred (2026-12-12) retry
MOTION_RULES = 2   # motion_url's matching: covers found under older rules are asked once more (2: no remix/live cut for the song)
AMP_VIDEO = re.compile(r"<amp-ambient-video[^>]+src=\"([^\"]+\.m3u8)\"")
HLS_VARIANT = re.compile(r"^#EXT-X-STREAM-INF:.*?RESOLUTION=(\d+)x(\d+)", re.M)
APPLE_UA = LS.APPLE_UA


def _apple_get(url: str) -> str:
    """An animated cover's page off Apple, refused while offline."""
    if QUIET[0]():
        raise OSError("offline")

    return LS._plain_page(url)


def best_variant(master_url: str) -> str:
    """The highest-resolution H.264 rendition in an HLS master playlist, so
    ffmpeg is handed one stream: Apple's largest are HEVC, which some builds
    (Fedora's ffmpeg-free) cannot decode. Any codec if there is no H.264."""
    try:
        text = _apple_get(master_url)
    except Exception:
        return master_url

    lines = text.splitlines()
    best, best_url = (False, 0), ""

    for i, line in enumerate(lines):
        m = HLS_VARIANT.match(line)

        if not m:
            continue

        for nxt in lines[i + 1:i + 4]:
            nxt = nxt.strip()

            if nxt and not nxt.startswith("#"):
                rank = ("avc1" in line, int(m.group(1)))

                if rank > best:
                    best, best_url = rank, urllib.parse.urljoin(master_url, nxt)

                break

    return best_url or master_url


def whole_file(media_url: str) -> str:
    """The one file behind a media playlist whose segments are all byte ranges
    of it, or the playlist's own url. Read through the playlist, ffmpeg can
    stop after the first segment."""
    try:
        text = _apple_get(media_url)
    except Exception:
        return media_url

    init = re.search(r'^#EXT-X-MAP:URI="([^"]+)"', text, re.M)
    lines = [ln.strip() for ln in text.splitlines()]
    parts = [ln for ln in lines if ln and not ln.startswith("#")]
    ranged = sum(ln.startswith("#EXT-X-BYTERANGE:") for ln in lines)

    if not init or not parts or ranged != len(parts) or set(parts) != {init[1]}:
        return media_url

    return urllib.parse.urljoin(media_url, init[1])


def _akey(s: str) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


def _loose(a: str, b: str) -> bool:
    """Same name allowing for editions and suffixes, in either direction."""
    ka, kb = _akey(a), _akey(b)

    if not ka or not kb:
        return False

    return ka == kb or (len(ka) >= 4 and ka in kb) or (len(kb) >= 4 and kb in ka)


EDITION = re.compile(
    r"\s*(?:[\(\[][^()\[\]]*(?:deluxe|edition|version|remaster|expanded|"
    r"anniversary|special|bonus|explicit|reissue)[^()\[\]]*[\)\]]"
    r"|-\s*(?:single|ep|deluxe\b.*|.*\bedition\b.*|.*\bversion\b.*))\s*$",
    re.I)
AM_ALBUM = re.compile(r"music\.apple\.com/[a-z]{2}/album/[^/\"?]+/(\d+)")


def _plain(name: str) -> str:
    """The record's name with its edition suffix off, or the name unchanged."""
    out = name

    for _ in range(2):
        out = EDITION.sub("", out)

    return out.strip() or name


def _itunes_albums(term: str) -> list:
    """What the iTunes Search API has for this term. Fast, and often enough.
    Raises when Apple could not be asked."""
    q = urllib.parse.urlencode({"term": term, "entity": "album", "limit": 10})
    raw = _apple_get(f"https://itunes.apple.com/search?{q}")

    return (json.loads(raw) or {}).get("results") or []


# A word that makes a record another cut of the song or album, with a cover of
# its own: beside "Illusion - Single", which has no animated cover, Apple has
# "Illusion (Creepy Nuts Remix) - Single", which has one. Editions (Deluxe,
# Remastered, Taylor's Version) are the same record and pass.
OTHER_CUT = re.compile(
    r"\b(?:re-?mix(?:es|ed)?|rmx|mix|live|acoustic|sessions?|unplugged|"
    r"instrumentals?|karaoke|covers?|tribute|sped|slowed|nightcore|"
    r"(?:a )?cappella|acapella|demos?|rework(?:ed)?|reprise|orchestral|"
    r"symphonic|stripped|piano|lullaby|reimagined|re-?recorded|dub|vip)\b",
    re.I)


def _other_cut(name: str, theirs: str) -> bool:
    """`theirs` is another cut of `name`: it has a word like remix or live that
    `name` has not."""
    mine = set(re.findall(r"\w+", name.casefold()))
    extra = [w for w in re.findall(r"\w+", theirs.casefold()) if w not in mine]

    return bool(OTHER_CUT.search(" ".join(extra)))


def _web_albums(term: str) -> list:
    """Albums from music.apple.com's search page, looked up to come out like
    Search API hits. Raises when Apple could not be asked."""
    html = _apple_get("https://music.apple.com/us/search?term="
                      + urllib.parse.quote(term))
    ids: list[str] = []

    for m in AM_ALBUM.finditer(html):
        if m.group(1) not in ids:
            ids.append(m.group(1))

        if len(ids) >= 12:
            break

    if not ids:
        return []

    raw = _apple_get("https://itunes.apple.com/lookup?id=" + ",".join(ids))
    hits = (json.loads(raw) or {}).get("results") or []

    return [h for h in hits if h.get("wrapperType") == "collection"]


def _compiled(artist: str, album: str, cid) -> bool:
    """A compilation filed under its own name (Various Artists) is this
    artist's when one of them plays on it or is the album's own name."""
    parts = [p for p in re.split(r"\s*(?:,|&|\bfeat\.?|\bx\b)\s*", artist or "",
                                 flags=re.I) if len(_akey(p)) >= 2]

    if any(len(_akey(p)) >= 4 and _akey(p) in _akey(album) for p in parts):
        return True

    if not cid:
        return False

    try:
        raw = _apple_get(f"https://itunes.apple.com/lookup?id={cid}"
                         "&entity=song&limit=200")
        hits = (json.loads(raw) or {}).get("results") or []
    except Exception:
        return False

    on = [h.get("artistName") or "" for h in hits
          if h.get("wrapperType") == "track"]

    return any(_loose(p, by) for p in parts for by in on)


def motion_url(artist: str, album: str, title: str = "",
               old: str = "") -> str | None:
    """The animated cover's stream for this record, "" when it has none, or
    None when Apple could not be asked and nothing was found (ask again): album
    search (title and artist checked), then the album page. `old`, a stream
    found under older rules, is the answer unless it is another cut's (a remix
    single's): Apple's search and pages move on, and what it gave then was the
    record's own (M83's album page has since lost its video)."""
    single = not album or _loose(_plain(album), _plain(title))
    name = album or title

    if not name.strip() or not artist.strip():
        return ""

    terms = []

    for term in (f"{artist} {name}", f"{artist} {_plain(name)}",
                 f"{artist} {title}" if single and title else ""):
        term = " ".join(term.split())

        if term and term not in terms:
            terms.append(term)

    # Each finder's albums are tried before the next finder runs: the Search
    # API can list only a clean reissue with no video (Gemini Rights). Only a
    # name that merely holds this one's waits for the next finder: the Search
    # API has just "Meteora" for "Meteora 20th Anniversary Edition".
    seen = set()
    failed = False
    cuts: list[str] = []          # other cuts' pages: where `old` may be from
    loose = ""

    for finder in (_itunes_albums, _web_albums):
        keep = []

        for term in terms:
            try:
                hits = finder(term)
            except Exception:
                failed, hits = True, []

            for hit in hits:
                url = (hit.get("collectionViewUrl") or "").split("?")[0]
                theirs = hit.get("collectionName") or ""
                by = hit.get("artistName") or ""

                if not url or url in seen or not _loose(name, theirs):
                    continue

                if _other_cut(name, theirs):
                    if old and url not in cuts and _loose(artist, by):
                        cuts.append(url)

                    continue

                rank = 2

                if _akey(theirs) == _akey(name):
                    rank = 0
                elif _akey(_plain(theirs)) == _akey(_plain(name)):
                    rank = 1

                if not (_loose(artist, by) or (
                        rank < 2 and _akey(by) == "variousartists"
                        and _compiled(artist, theirs, hit.get("collectionId")))):
                    continue

                seen.add(url)
                keep.append((rank, url))

        keep.sort(key=lambda r: r[0])
        for rank, url in keep:
            if rank == 2 and loose:
                break

            try:
                found = AMP_VIDEO.search(_apple_get(url))
            except Exception:
                failed = True

                continue

            if found and rank < 2:
                return _kept_motion(found.group(1), old, cuts)

            if found:
                loose = found.group(1)

                break

    if loose:
        return _kept_motion(loose, old, cuts)

    return None if failed else _kept_motion("", old, cuts)


def _kept_motion(now: str, old: str, cuts: list) -> str | None:
    """`now`, or `old` when that was not taken from one of the other cuts'
    pages; None when a page could not be read."""
    if not old or now == old:
        return now

    failed = False

    for url in cuts[:12]:
        try:
            found = AMP_VIDEO.search(_apple_get(url))
        except Exception:
            failed = True

            continue

        if found and found.group(1) == old:
            return now

    return None if failed else old


def frame_files(out: pathlib.Path) -> list:
    """The decoded frames in playing order: by number, as ffmpeg's %03d runs
    on past 999 and as text f_1000 sorts before f_101."""
    return sorted(out.glob("f_*.jpg"), key=lambda p: int(p.stem[2:]))


class Thinned(list):
    """Frames already cut down to what the screen can hold, with the step
    that was used -- the animation plays at 1/step of the rate it was made at
    -- and the middle frame of the whole animation, which is what the wall
    and the palette are drawn from."""
    step = 1
    middle = None


class MotionArt(QObject):
    """The animated cover as frames, fetched and decoded off the GUI thread;
    any failure leaves the still cover."""
    ready = pyqtSignal(str, object)
    looked = pyqtSignal(str, object)

    def __init__(self) -> None:
        super().__init__()

        self.q: queue.Queue = queue.Queue()
        self.seen: set[str] = set()
        self.stop = False
        self._known: dict | None = None
        self._lock = threading.Lock()
        # Memory use (apply_memory): "low" hands out a MotionStream instead
        # of frames; "more" decodes up to ahead_max queued albums early.
        self.stream = False
        self.ahead_max = 0
        self.keep_memo = True                 # minimal reads known.json per job
        self._later: deque = deque()          # ahead jobs, run when idle
        self._ahead: OrderedDict = OrderedDict()   # key -> (frames, look)
        self._promote: set[str] = set()       # ahead in flight, now playing

        threading.Thread(target=self._work, daemon=True).start()

    def want(self, key: str, artist: str, album: str, title: str = "",
             cap: int = MOTION_PX) -> None:
        """Ask for this album's animation unless it is in flight (`seen`);
        `cap` is the widest a frame will be drawn."""
        with self._lock:
            early = self._ahead.pop(key, None)

            if early is None and key in self.seen:
                self._promote.add(key)
                return

            if early is None:
                self.seen.add(key)

        if early is not None:          # decoded while the track before played
            frames, look = early

            if look is not None:
                self.looked.emit(key, look)

            self.ready.emit(key, frames)
            return

        self.q.put((key, artist, album, title, cap, self.stream, False))

    def want_ahead(self, key: str, artist: str, album: str, title: str,
                   cap: int) -> None:
        """Decode a queued album's animation now and keep it for when it
        plays (Memory use "more"); runs only while nothing else is asked."""
        with self._lock:
            if (not self.ahead_max or key in self.seen or key in self._ahead
                    or any(j[0] == key for j in self._later)):
                return

            self._later.append((key, artist, album, title, cap, False, True))

        self.q.put(())                  # wake the worker

    def forget_ahead(self) -> None:
        with self._lock:
            self._ahead.clear()
            self._later.clear()

    def _dir(self, key: str) -> pathlib.Path:
        return MOTION_DIR / hashlib.sha1(key.encode()).hexdigest()[:16]

    def _next(self):
        """The next job: anything asked for now before anything ahead. An
        empty tuple on the queue only wakes the worker."""
        while True:
            try:
                job = self.q.get_nowait()
            except queue.Empty:
                with self._lock:
                    if self._later:
                        job = self._later.popleft()

                        self.seen.add(job[0])
                        return job

                job = self.q.get()

            if job != ():
                return job

    def _work(self) -> None:
        while not self.stop:
            job = self._next()

            if job is None or self.stop:
                return

            self._job(*job)

    def _job(self, key: str, artist: str, album: str, title: str, cap: int,
              stream: bool, ahead: bool) -> None:
        """One album. Its own frame so its frames die with it: held in
        _work's locals they outlived the album until the next one."""
        try:
            frames = self._frames(key, artist, album, title, cap, stream)
        except Exception:
            frames = []

        if not self.keep_memo:
            self._known = None

        look = None

        if frames and not self.stop:
            mid = frames.middle

            if mid is None and not isinstance(frames, MS.MotionStream):
                mid = frames[len(frames) // 2]      # a stream makes QPixmaps

            try:
                look = cover_look(mid) if mid is not None else None
            except Exception:                               # noqa: BLE001
                look = None

            frames.middle = mid = None     # full size, needed only for the look

        with self._lock:
            self.seen.discard(key)

            keep = ahead and key not in self._promote

            self._promote.discard(key)
            if keep and frames:
                self._ahead[key] = (frames, look)

                while len(self._ahead) > max(1, self.ahead_max):
                    self._ahead.popitem(last=False)

        if keep or not frames or self.stop:
            if keep:
                MM.trim_heap_soon()

            return

        if look is not None:
            self.looked.emit(key, look)

        self.ready.emit(key, frames)

    def _memo(self) -> dict:
        """What Apple has already answered, album by album. Read once."""
        if self._known is None:
            try:
                self._known = json.loads(MOTION_MEMO.read_text())
            except Exception:
                self._known = {}

        return self._known

    def _remember(self, key: str, url: str, artist: str, album: str) -> None:
        """Record the answer. An empty url is a miss, and that is the entry
        worth having -- it is the one that saves a search next time."""
        memo = self._memo()
        memo[key] = {"url": url, "at": int(time.time()),
                     "artist": artist, "album": album,
                     "dir": self._dir(key).name, "rules": MOTION_RULES}

        try:
            MOTION_MEMO.parent.mkdir(parents=True, exist_ok=True)

            tmp = MOTION_MEMO.with_suffix(".tmp")

            tmp.write_text(json.dumps(memo, indent=1))
            tmp.replace(MOTION_MEMO)
        except Exception:
            pass

    def _decode(self, url: str, out: pathlib.Path) -> list:
        """The stream, turned into frames on disk. Empty if that did not work."""
        out.mkdir(parents=True, exist_ok=True)

        # Two decode threads, one filter thread and low priority, so a first
        # decode does not slow the window's paints.
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error",
               "-threads", "2", "-filter_threads", "1",
               "-user_agent", APPLE_UA, "-i", whole_file(best_variant(url)),
               "-t", str(MOTION_SECS),
               "-vf", f"fps={MOTION_FPS},scale={MOTION_PX}:-1",
               "-q:v", "2",
               "-frames:v", str(int(MOTION_FPS * MOTION_SECS)),
               os.path.join(noconsole.real_path(out), "f_%03d.jpg")]
        flags = 0x00004000 if os.name == "nt" else 0     # BELOW_NORMAL_PRIORITY_CLASS

        if os.name != "nt" and shutil.which("nice"):
            cmd = ["nice", "-n", "10", *cmd]

        try:
            noconsole.run(cmd, timeout=120, check=False, creationflags=flags,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except FileNotFoundError:
            return []
        except Exception:
            return []

        return frame_files(out)

    def _frames(self, key: str, artist: str, album: str, title: str = "",
                cap: int = MOTION_PX, stream: bool = False):
        """The animation's frames, only as many as the screen budget keeps,
        each at most `cap` wide; a MotionStream over the files where
        `stream`."""
        out = self._dir(key)
        have = frame_files(out) if out.is_dir() else []
        memo = self._memo().get(key) or {}

        if memo.get("url") and int(memo.get("rules") or 0) < MOTION_RULES:
            # Found under looser matching (Illusion got its remix single's
            # animation): asked once more, dropped if it was another cut's.
            again = motion_url(artist, album, title, old=memo["url"])

            if again is not None:
                if again != memo["url"]:
                    for f in have:
                        try:
                            f.unlink()
                        except OSError:
                            pass

                    have = []

                self._remember(key, again, artist, album)

                memo = self._memo().get(key) or {}

        if not have:
            at = float(memo.get("at") or 0)
            recent = time.time() - at < MOTION_MISS_TTL and at > MOTION_MISS_SINCE

            if memo and not memo.get("url") and recent:
                return []

            url = memo.get("url") or ""

            if QUIET[0]():
                return []                   # nothing kept to show, and nothing asked

            have = self._decode(url, out) if url else []

            if not have:
                url = motion_url(artist, album, title)

                if url is None:      # Apple not reached: nothing kept, asked next play
                    return []

                have = self._decode(url, out) if url else []

            self._remember(key, url if have else "", artist, album)

        if not have:
            return []

        # The look (wall, palette) comes off the middle frame at full size,
        # as it always has; the frames themselves are held at `cap`.
        middle = QImage()

        if not middle.load(str(have[len(have) // 2])) or middle.isNull():
            middle = None

        if stream:
            return MS.MotionStream(have, cap, middle)

        fits = max(1, MOTION_BUDGET // max(1, cap * cap * 4))
        step = max(1, -(-len(have) // fits))
        imgs = Thinned()
        imgs.step = step

        for path in have[::step]:
            img = MS.decode(path, cap)

            if img is not None:
                imgs.append(img)

        imgs.middle = middle

        return imgs
