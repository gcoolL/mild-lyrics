"""Songs downloaded to a folder of their own, tagged, with their lyrics beside them.
Notes: docs/notes/mild-lyrics/home_page.md, 2026-12-21."""

from __future__ import annotations

import collections
import errno
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.request

from PyQt6.QtCore import QObject, pyqtSignal

import lyric_sources as LS
import stream_source as SS

RATE = {"opus": 160, "aac": 128}    # kbps, where the upload does not say
DISK = (errno.ENOSPC, errno.EDQUOT, errno.EACCES, errno.EROFS)     # the folder's fault, not the song's
WAIT = 2.0                  # s between looks at whether the connection is back
AT_ONCE = 3                 # songs in hand together: each is mostly waiting on lookups (2026-12-21 notes)
BIG = 25                    # songs in one go from which the size is said first
YT = re.compile(r"[\w-]{11}")


class Stopped(Exception):
    """The download was cancelled."""


def clean_name(s: str, or_: str = "") -> str:
    """A title as a file or folder name on any system."""
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s or "").strip().rstrip(". ")[:100].strip()

    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", s) or s.startswith("."):
        s = "_" + s.lstrip(".")

    return s or or_


def place(folder: pathlib.Path, t: dict) -> pathlib.Path:
    """Artist/Album/Title under `folder`, without its ending."""
    by = clean_name(re.split(r",", t.get("artist") or "")[0], "Unknown artist")
    album = clean_name(t.get("album") or "")

    return folder / by / album / clean_name(t.get("title") or "", "Song") if album \
        else folder / by / clean_name(t.get("title") or "", "Song")


def ffmpeg() -> str:
    return shutil.which("ffmpeg") or ""


def best_of(vid: str) -> dict:
    """yt-dlp's best audio for an upload: {"url", "abr", "codec", "ext", "len"}. Without ffmpeg
    only what needs no rewrapping, so an M4A."""
    url = vid if vid.startswith("http") else "https://music.youtube.com/watch?v=" + vid

    if ".bandcamp.com/track/" in url:
        link, secs, _exp = SS._audio(url)

        return {"url": link, "abr": 128.0, "codec": "mp3", "ext": "mp3", "len": secs}

    if SS.yt_blocked() and YT.fullmatch(vid):
        raise SS.YouTubeBlocked("YouTube is refusing this address for now")

    fmt = SS.BEST_FMT if ffmpeg() else SS.AUDIO_FMT

    with SS._ytdl({"format": fmt, "extractor_args": {"youtube": {"skip": ["hls", "dash"]}}}) as y:
        i = y.extract_info(url, download=False)

    parts = not str(i.get("protocol") or "http").startswith("http")     # SoundCloud's: a playlist of pieces

    if i.get("is_live") or parts and not i.get("duration"):
        raise OSError("only offered as a live stream")

    if parts and not ffmpeg():
        raise OSError("only offered in pieces, which needs ffmpeg to save")

    codec = str(i.get("acodec") or "").split(".")[0].replace("mp4a", "aac")

    return {"url": i["url"], "abr": float(i.get("abr") or i.get("tbr") or RATE.get(codec, 128)), "codec": codec,
            "ext": i.get("ext") or "", "len": float(i.get("duration") or 0), "parts": parts}


def save_parts(url: str, folder: pathlib.Path, secs: float, codec: str = "aac", on=None) -> pathlib.Path:
    """An upload offered in pieces (HLS), joined by ffmpeg into one file, nothing encoded again.
    `on(got, want)` as it comes in, as SS.save_stream's. A piece that never came is an error:
    ffmpeg skips it and ends well. (2026-12-22 notes)"""
    import mutagen
    import noconsole

    out = folder / ("song" + {"opus": ".opus", "mp3": ".mp3"}.get(codec, ".m4a"))
    said = folder / "ffmpeg.txt"

    with open(said, "wb") as err:
        run = noconsole.popen([ffmpeg(), "-v", "error", "-nostdin", "-y", "-rw_timeout", "20000000", "-i", url, "-vn",
                               "-c:a", "copy", "-progress", "pipe:1", str(out)],
                              stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, text=True)

        try:
            for line in run.stdout:
                k, _, v = line.strip().partition("=")

                if k == "out_time_us" and v.isdigit() and on is not None:
                    on(min(int(v) / 1e6, secs), secs)

            code = run.wait(timeout=30)
        finally:
            if run.poll() is None:
                run.kill()
                run.wait()

            run.stdout.close()

    why = said.read_text(encoding="utf-8", errors="replace").strip()

    if code or not out.exists():
        raise OSError(why[-160:] or "ffmpeg could not save it")

    got = float(mutagen.File(str(out)).info.length)

    if got < secs - 2:
        raise OSError(f"the stream ended early: {got:.0f} of {secs:.0f} seconds")

    return out


def better(got: dict, kept_abr: float) -> bool:
    """Whether an offered format beats a kept AAC copy: Opus at about its rate or more, or a
    clearly higher rate."""
    return got["abr"] >= kept_abr * 0.9 if got["codec"] == "opus" else got["abr"] > kept_abr * 1.1


def kind_of(path) -> str:
    """A sound file's ending, by its first bytes."""
    with open(path, "rb") as f:
        head = f.read(12)

    return ".webm" if head[:4] == b"\x1aE\xdf\xa3" else ".m4a" if head[4:8] == b"ftyp" else \
        ".opus" if head[:4] == b"OggS" else ".mp3" if head[:3] == b"ID3" or head[:1] == b"\xff" else \
        pathlib.Path(path).suffix


def abr_of(path) -> float:
    """A file's bitrate in kbps, 0 when it cannot be read."""
    try:
        import mutagen

        info = mutagen.File(str(path)).info

        return float(getattr(info, "bitrate", 0) or 0) / 1000 or os.path.getsize(path) * 8 / 1000 / info.length
    except Exception:                                    # noqa: BLE001
        return 0.0


def cover_bytes(url: str) -> bytes:
    if not url:
        return b""

    if url.startswith("file:"):
        return pathlib.Path(urllib.request.url2pathname(url[7:])).read_bytes()

    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=10) as r:
        return r.read()


deezer_row = SS.deezer_row


def isrc_of(t: dict) -> str:
    """The recording's ISRC off Deezer; "" when no song there is it."""
    return str(deezer_row(t).get("isrc") or "")


CUT = re.compile(r"\b(live|remix|mix|acoustic|demo|version|edit|instrumental|session|unplugged|"
                 r"orchestral|reprise|radio|extended|sped up|slowed|bbc|stripped|piano)\b", re.I)


def own_title(row: str, card: str) -> str:
    """The file's title: the catalogue's tidier one, unless it dropped which cut this is
    ("Papercut - Live at BBC1" is not "Papercut")."""
    if not row or not card:
        return card or row

    extra = SS.norm(row)[len(SS.norm(card)):] if SS.norm(row).startswith(SS.norm(card)) else SS.norm(row)

    return row if extra and CUT.search(extra) and not CUT.search(card) else card


def write_tags(path: pathlib.Path, t: dict, cover: bytes = b"") -> None:
    """Title, artists, album, ISRC and cover into an M4A, Opus or MP3."""
    mime = "image/png" if cover[:4] == b"\x89PNG" else "image/jpeg" if cover[:2] == b"\xff\xd8" else ""
    artists = [a.strip() for a in (t.get("artist") or "").split(",") if a.strip()]
    text = {"title": t.get("title") or "", "album": t.get("album") or "", "isrc": t.get("isrc") or ""}
    end = path.suffix.lower()

    if end == ".m4a":
        from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm

        f = MP4(str(path))
        f["\xa9nam"], f["\xa9ART"], f["\xa9alb"] = [text["title"]], [", ".join(artists)], [text["album"]]

        if text["isrc"]:
            f["----:com.apple.iTunes:ISRC"] = [MP4FreeForm(text["isrc"].encode())]

        if mime:
            f["covr"] = [MP4Cover(cover, MP4Cover.FORMAT_PNG if "png" in mime else MP4Cover.FORMAT_JPEG)]
    elif end == ".opus":
        import base64
        from mutagen.flac import Picture
        from mutagen.oggopus import OggOpus

        f = OggOpus(str(path))

        f.update({k: [v] for k, v in text.items() if v})

        f["artist"] = artists

        if mime:
            pic = Picture()
            pic.type, pic.mime, pic.data = 3, mime, cover
            f["metadata_block_picture"] = [base64.b64encode(pic.write()).decode()]
    elif end == ".mp3":
        from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TSRC

        f = ID3()

        f.add(TIT2(3, text["title"]))
        f.add(TPE1(3, artists))
        f.add(TALB(3, text["album"]))
        if text["isrc"]:
            f.add(TSRC(3, text["isrc"]))

        if mime:
            f.add(APIC(3, mime, 3, "", cover))

        f.save(str(path))
        return
    else:
        return

    f.save()


def rewrap(src: pathlib.Path) -> pathlib.Path:
    """A WebM's Opus moved into an .opus file as it is, nothing encoded again."""
    out = src.with_suffix(".opus")

    import noconsole

    got = noconsole.run([ffmpeg(), "-v", "error", "-y", "-i", str(src), "-vn", "-c:a", "copy", str(out)],
                        capture_output=True, text=True, timeout=120)

    if got.returncode or not out.exists():
        raise OSError((got.stderr or "ffmpeg could not rewrap it").strip()[:160])

    src.unlink(missing_ok=True)
    return out


class Downloads(QObject):
    """The run of downloads: AT_ONCE lanes, a thread each, a song at a time. State is read by the page."""

    changed = pyqtSignal()
    landed = pyqtSignal(str)            # a song's file is in its folder
    ended = pyqtSignal(int, int)        # the run is over: (songs saved, songs that failed)

    def __init__(self, resolver, store, folder, words=None, off=lambda: False, cover=lambda: "single",
                 left: pathlib.Path | None = None) -> None:
        super().__init__()

        self.left = left                # songs not saved yet, kept for the next start (resume)
        self._quit = False
        self._writing = threading.Lock()   # one write at a time, each of the state as it is then
        self.cover = cover              # () -> "single" or "album": the Cover art setting
        self.off = off                  # () -> bool: offline, so nothing is fetched until it ends
        self.held = False               # waiting on that
        self.resolver, self.store, self._folder, self.words = resolver, store, folder, words
        self._lock = threading.Lock()
        self.todo: collections.deque = collections.deque()
        self.hand: dict[int, list] = {}         # lane -> [song, how much of it has come, 0..1]
        self.done = self.total = 0
        self.failed: list[tuple[dict, str]] = []
        self._stop = False
        self._lanes = 0                 # lanes running
        self._saved = 0
        self._here = threading.local()

    @property
    def now(self) -> dict | None:
        """The first song in hand."""
        got = sorted(self.hand.items())

        return got[0][1][0] if got else None

    @property
    def part(self) -> float:
        """How many songs in hand have come, in songs (0..AT_ONCE)."""
        return sum(p for _t, p in list(self.hand.values()))

    @staticmethod
    def default() -> pathlib.Path:
        return pathlib.Path.home() / "Music" / "Mild Lyrics"

    def folder(self) -> pathlib.Path:
        want = str(self._folder() or "").strip()

        return pathlib.Path(want) if want and os.path.isabs(want) else self.default()

    def folder_text(self) -> str:
        home, got = str(pathlib.Path.home()), str(self.folder())

        return "~" + got[len(home):] if got.startswith(home + os.sep) else got

    @property
    def running(self) -> bool:
        return self._lanes > 0

    def waiting(self, t: dict) -> bool:
        k = SS.Resolver.key(t)

        with self._lock:
            return k in self._keys()

    def _keys(self) -> set[str]:
        """The songs queued and in hand, by the key each was queued with: a page asks for 30 rows a
        paint, and working the keys out again took 300 ms with 500 songs queued."""
        return {t.get("_k") or SS.Resolver.key(t) for t in [*self.todo, *(h[0] for h in self.hand.values())]}

    def add(self, tracks: list[dict]) -> int:
        """Queue songs not queued yet; how many were."""
        with self._lock:
            had = self._keys()

        new = [dict(t, _k=k) for t in tracks if (k := SS.Resolver.key(t)) not in had]

        if not new:
            return 0

        with self._lock:
            if not self._lanes:
                self.done = self.total = self._saved = 0
                self._stop = False

            keys = {t["_k"] for t in new}
            self.failed = [f for f in self.failed if SS.Resolver.key(f[0]) not in keys]

            self.todo.extend(new)
            self.total += len(new)

            for _ in range(min(AT_ONCE - self._lanes, len(self.todo))):
                self._lanes += 1
                threading.Thread(target=self._run, args=(self._lanes,), daemon=True, name="downloads").start()

        self._keep()
        self.changed.emit()
        return len(new)

    def cancel(self) -> None:
        with self._lock:
            self.todo.clear()

            self._stop = True

        self._keep()
        self.changed.emit()

    def quit(self) -> None:
        """The app closing: the run stops, and what was left of it is kept for the next start."""
        with self._lock:
            self._quit = self._stop = True

    def resume(self) -> int:
        """The songs a closed app left unsaved, queued again; how many. Half-fetched songs a
        closed app left behind (its .mild- folders) go first, while nothing is fetching."""
        if not self.running:
            try:
                for d in self.folder().glob(".mild-*"):
                    if d.is_dir():
                        shutil.rmtree(d, ignore_errors=True)
            except OSError:
                pass

        try:
            got = json.loads(self.left.read_text(encoding="utf-8")) if self.left else []
        except (OSError, ValueError):
            return 0

        return self.add([t for t in got if isinstance(t, dict) and t.get("title")]) if isinstance(got, list) else 0

    def _keep(self) -> None:
        """The songs in hand and still to come, written for resume; none: the file goes."""
        if self.left is None or self._quit:
            return

        with self._writing:
            self._write()

    def _write(self) -> None:
        with self._lock:
            songs = [h[0] for _l, h in sorted(self.hand.items())] + list(self.todo)

        try:
            if not songs:
                self.left.unlink(missing_ok=True)
                return

            text = json.dumps([{k: v for k, v in t.items() if not k.startswith("_")} for t in songs],
                              default=lambda _o: None)

            self.left.parent.mkdir(parents=True, exist_ok=True)

            tmp = self.left.with_suffix(".tmp")

            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, self.left)
        except OSError:
            pass

    def retry(self) -> None:
        with self._lock:
            again, self.failed = [t for t, _why in self.failed], []

        self.add(again)

    def forget_failed(self) -> None:
        self.failed = []

        self.changed.emit()

    def _run(self, lane: int) -> None:
        """One lane: songs off the list until it is empty; the last lane out ends the run."""
        self._here.lane = lane

        while True:
            with self._lock:
                if self._stop or not self.todo:
                    self.hand.pop(lane, None)
                    self._lanes -= 1

                    last = not self._lanes

                    break

                t = self.todo.popleft()
                self.hand[lane] = [t, 0.0]

            self.changed.emit()
            if not self._online():
                continue

            try:
                path = SS.in_lane(True, self.one, t)

                with self._lock:
                    self._saved += 1

                self.landed.emit(str(path))
            except Stopped:
                continue
            except Exception as e:                       # noqa: BLE001
                if getattr(e, "errno", None) not in DISK and not SS.net_up():
                    with self._lock:                     # the connection went, not the song: once it is back
                        if not self._stop:
                            self.todo.appendleft(t)

                    self._online(down=True)
                    continue

                why = self._why(e)

                with self._lock:
                    self.failed.append((t, why))
                    if isinstance(e, SS.YouTubeBlocked) or getattr(e, "errno", None) in DISK:
                        self.failed += [(x, why) for x in self.todo]     # the rest would fail alike
                        self.todo.clear()

            with self._lock:
                self.done += 1
                self.hand.pop(lane, None)       # off the kept list: picked up again next time round

            self._keep()

        self._keep()                            # a cancelled run's songs in hand go off the list
        self.changed.emit()
        if last:
            self.ended.emit(self._saved, len(self.failed))

    def _online(self, down: bool = False) -> bool:
        """Waits out offline (`down`: until a connection answers); False once cancelled."""
        while not self._stop and (self.off() or down and not SS.net_up()):
            if not self.held:
                self.held = True

                self.changed.emit()

            time.sleep(WAIT)

        self.held = False

        return not self._stop

    @staticmethod
    def _why(e: Exception) -> str:
        return {errno.ENOSPC: "the disk is full", errno.EDQUOT: "the disk is full",
                errno.EACCES: "that folder cannot be written to",
                errno.EROFS: "that folder cannot be written to"}.get(getattr(e, "errno", None)) \
            or re.sub(r"^ERROR:\s*(\[\S+\]\s*\S+:\s*)?", "", str(e))[:140] or type(e).__name__

    def _heard(self, got: int, want: int) -> None:
        if self._stop:
            raise Stopped

        part = got / want if want else 0.0
        mine = self.hand.get(getattr(self._here, "lane", 0))

        if mine is not None and part - mine[1] >= 0.02:
            mine[1] = part

            self.changed.emit()

    def upload_of(self, t: dict) -> tuple[str, dict]:
        """(the upload the player would use, the song with its full names), looked up when new."""
        rs, k = self.resolver, self.resolver.key(t)

        def picked():
            saved = rs.ids.get(k) or {}         # a plugin's audio is its own: the upload under it is what is saved

            return rs.pick_of(t) or ({"yt": saved["yt"], "spotify": saved.get("spotify", ""),
                                      "meta": saved.get("meta") or {}}
                                     if saved.get("yt") and saved.get("v", 0) >= SS.PICK_V else None)

        pick = picked()

        if pick is None:
            try:
                info = rs._resolve(k, dict(t), False, {})
            except SS._Passed:                  # looked ahead for, and skipped past: still wanted here
                rs._ahead_asked.discard(k)

                info = rs._resolve(k, dict(t), False, {})

            pick = picked()

            if pick is None:
                raise OSError(info.get("error") or "no copy of it was found")

        t = dict(t, spotify=pick.get("spotify") or t.get("spotify", ""))
        old = pick.get("meta") or {}
        meta = rs.mend_card(t) or old
        row_title, row_album, row_art = t.get("title") or "", t.get("album") or "", t.get("art") or ""

        if row_album and row_album == old.get("album") != meta.get("album"):
            row_album = meta["album"]                    # a queue row carries the card it had: the compilation's

        for k, v in meta.items():
            if v and k in ("title", "artist", "album", "art"):
                t[k] = v

        # The cover is the filed album's: the row's own, where Apple's match is on another one
        album_of = LS._album_of

        if row_album and album_of(row_album) != album_of(meta.get("album", "")) \
                and row_art.startswith("http") and not SS.youtube_art(row_art) and row_art != meta.get("set_art"):
            t["art"] = row_art

        # The album it was downloaded from, else Deezer's (Apple's match can be a compilation's:
        # My December under "US Alt"); the cut the row names. (2026-12-21 notes)
        t["title"] = own_title(row_title, t.get("title") or "")

        if row_album:
            t["album"] = row_album
        else:
            try:
                dz = deezer_row(t)
            except Exception:                            # noqa: BLE001
                dz = {}

            if (dz.get("album") or {}).get("title"):
                t["album"] = re.sub(r"\s-\s(single|ep)$", "", dz["album"]["title"], flags=re.I)

                if album_of(t["album"]) != album_of(meta.get("album", "")):
                    t["art"] = SS._dz_cover(dz["album"]) or t.get("art") or ""

            if dz.get("isrc") and not t.get("isrc"):
                t["isrc"] = str(dz["isrc"])

        if meta.get("single_v") == SS.SINGLE_V:      # looked up under today's rules ("" = no single)
            t["single"], t["single_v"] = meta.get("single", ""), SS.SINGLE_V

        return pick["yt"], t

    def single_of(self, t: dict) -> str:
        """The single's cover, asked now where the lookup beside the upload search has not answered
        (it comes after a new song starts playing); kept for the player too. "" for none."""
        if t.get("single_v") == SS.SINGLE_V:
            return t.get("single") or ""

        got = SS.single_art(t.get("title") or "", t.get("artist") or "")

        if got is None:
            return ""                                   # no answer: the album's cover, asked again on its next play

        rs, k = self.resolver, self.resolver.key(t)

        with rs._lock:
            m = (rs.ids.get(k) or {}).get("meta")

            if m is not None and m.get("single_v") != SS.SINGLE_V:
                m["single"], m["single_v"] = got, SS.SINGLE_V

        rs._save()
        return got

    def one(self, t: dict) -> pathlib.Path:
        """One song, looked up, fetched, tagged and moved into place; its path."""
        vid, t = self.upload_of(t)
        folder = self.folder()

        folder.mkdir(parents=True, exist_ok=True)

        want = place(folder, t)

        for end in (".opus", ".m4a", ".mp3"):
            if want.with_name(want.name + end).exists():
                return want.with_name(want.name + end)

        self._heard(0, 0)

        kept = self.store.path(vid, (), touch=False) if self.store is not None and YT.fullmatch(vid) else None

        with tempfile.TemporaryDirectory(prefix=".mild-", dir=folder) as tmp:
            src = self._fetch(vid, kept, pathlib.Path(tmp))

            self._heard(1, 1)
            try:
                single = self.single_of(t) if self.cover() == "single" else ""
            except Exception:                            # noqa: BLE001
                single = ""

            art = b""

            for url in filter(None, (single, t.get("art"))):
                try:
                    art = cover_bytes(url)

                    break
                except Exception:                        # noqa: BLE001
                    continue

            if not t.get("isrc"):
                try:
                    t["isrc"] = isrc_of(t)
                except Exception:                        # noqa: BLE001
                    pass

            write_tags(src, t, art)

            words = ""

            if self.words is not None:
                try:
                    words = self.words(t)
                except Exception:                        # noqa: BLE001
                    words = ""

            if self._stop:
                raise Stopped

            want.parent.mkdir(parents=True, exist_ok=True)
            if words:
                side = want.with_name(want.name + ".ttml")

                if not side.exists():
                    side.write_text(words, encoding="utf-8")

            out = want.with_name(want.name + src.suffix)

            os.replace(src, out)

        return out

    def _fetch(self, vid: str, kept: str | None, tmp: pathlib.Path) -> pathlib.Path:
        """The upload's best audio in `tmp`: the kept copy where nothing better is offered (or
        nothing can be asked), else a new save."""
        got = why = None

        try:
            got = best_of(vid)
        except Exception as e:                           # noqa: BLE001
            why = e

        if kept and (got is None or not better(got, abr_of(kept) or 128)):
            out = tmp / ("song" + pathlib.Path(kept).suffix)

            shutil.copyfile(kept, out)
            return out

        if got is None:
            raise why

        if got.get("parts"):
            return save_parts(got["url"], tmp, got["len"], got["codec"], self._heard)

        out = pathlib.Path(SS.save_stream(got["url"], tmp, "song", on=self._heard))
        out = out.replace(out.with_suffix(kind_of(out)))

        return rewrap(out) if out.suffix == ".webm" else out
