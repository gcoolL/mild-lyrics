"""Lyric video export: the real lyrics window drawn off screen on a clock of its own,
frame by frame into ffmpeg. Run as a process of its own, never inside the player.
Notes: docs/notes/mild-lyrics/video_export.md.

    python video_export.py --ttml SONG.ttml --out SONG.mp4 [--audio FILE] [--cover IMG]
                           [--title T --artist A] [--size 1920x1080] [--fps 60]
                           [--from SECS] [--to SECS] [--settings gui.json]
                           [--video SONG_CLOCK.mp4 --video-info SONG_CLOCK.json]
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

SIZES = {"1080p": (1920, 1080), "720p": (1280, 720), "vertical": (1080, 1920), "square": (1080, 1080)}
TAIL = 4.0              # seconds kept after the last line when there is no sound to say how long
WARM = 1.5              # real seconds the window is given to build its background before frame one
LEAD_FRAMES = 30        # frames drawn and thrown away first: springs and fades settle where the video starts
PART_WARM = 4.0         # song seconds a later part plays through, unseen, before its own first frame
PART_MIN = 15.0         # no part shorter than this (each one starts the whole window)
# what a video must not do, whatever the settings say
OFF = {"discord": False, "update_check": False, "auto_update": False, "open_spotify": False,
       "port_hint": False, "spotify_lookup": False, "recognise": False, "tray": False,
       "music_video": False, "home_strip": False, "home_overlay": False, "lastfm": False}


def size_of(text: str) -> tuple[int, int]:
    """"1080p", "vertical", or WIDTHxHEIGHT; even numbers (the encoder needs them)."""
    if text in SIZES:
        return SIZES[text]

    w, _x, h = text.lower().partition("x")
    w, h = int(w), int(h)

    if not (160 <= w <= 7680 and 160 <= h <= 7680):
        raise ValueError(f"not a size a video can have: {text}")

    return w - w % 2, h - h % 2


def span(lines: list, start: float | None, end: float | None, sound: float = 0.0) -> tuple[float, float]:
    """(from, to) of the video in the song's time: what was asked, else the whole sound, else
    the lyric from its start to TAIL past its last sung moment."""
    ends = [float(ln.get("end") or ln.get("start") or 0.0) for ln in lines or [] if ln.get("start") is not None]
    a = max(0.0, float(start or 0.0))
    b = float(end) if end else (sound if sound > 0 else (max(ends) + TAIL if ends else 0.0))

    if sound > 0:
        b = min(b, sound)

    if b <= a:
        raise ValueError("nothing to export: no timed lines, or the end is before the start")

    return a, b


def sound_args(audio: str, start: float, secs: float, fx=None, workdir: str = "") -> list[str]:
    """The sound as input 1 from `start`, mapped after the video (input 0); through the Audio
    Enhancer's ffmpeg graph when `fx` (an enhancer.State, on) is given, its room's IR in `workdir`."""
    args = ["-ss", f"{start:.3f}", "-t", f"{secs:.3f}", "-i", audio]
    graph = ""

    if fx is not None and fx.on:
        from sound import enhancer

        extra, graph = enhancer.ffmpeg_graph(fx, 48000, workdir or tempfile.gettempdir(), "1:a", 2)

        args += extra

    if graph:
        args += ["-filter_complex", graph, "-map", "0:v:0", "-map", "[fx]"]
    else:
        args += ["-map", "0:v:0", "-map", "1:a:0"]

    return args + ["-c:a", "aac", "-b:a", "192k"]


def fx_of(text: str):
    """--fx: the enhancer's settings as JSON (or a file of it); None when off or unreadable."""
    if not text:
        return None

    try:
        from sound import enhancer

        raw = pathlib.Path(text).read_text(encoding="utf-8") if not text.lstrip().startswith("{") else text
        s = enhancer.State.from_dict(json.loads(raw))

        return s if s.on else None
    except Exception:                                   # noqa: BLE001  plain sound rather than none
        return None


def ffmpeg_args(ff: str, w: int, h: int, fps: int, out: str, audio: str = "", start: float = 0.0,
                secs: float = 0.0, fx=None, workdir: str = "") -> list[str]:
    """ffmpeg reading raw frames on stdin, and the sound from `start` when there is any."""
    args = [ff, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgra",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-"]

    if audio:
        args += sound_args(audio, start, secs, fx, workdir)

    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
             "-movflags", "+faststart", "-t", f"{secs:.3f}", out]
    return args


def video_args(ff: str, path: str, start: float, fps: float, w: int, h: int) -> list[str]:
    """ffmpeg decoding a song-clock file (its seconds are the song's) from `start`, one frame per
    video frame, as raw pixels at w x h."""
    return [ff, "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-i", path, "-an",
            "-vf", f"fps={fps},scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgra", "-"]


class Frames:
    """The music video's frames, one per call, as QImages; None once the file has run out."""

    def __init__(self, ff: str, path: str, start: float, fps: float) -> None:
        import music_video as MV

        got = MV.probe(path, start)

        if got is None:
            raise ValueError("the music video file cannot be read")

        vw = max(2, min(MV.common.WIDE, got[0]) // 2 * 2)
        self.w, self.h = vw, max(2, round(got[1] * vw / got[0] / 2) * 2)
        self.n = self.w * self.h * 4
        self.proc = subprocess.Popen(video_args(ff, path, start, fps, self.w, self.h),
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def next(self):
        from PyQt6.QtGui import QImage

        buf = self.proc.stdout.read(self.n) if self.proc.stdout else b""

        if len(buf) < self.n:
            return None

        return QImage(buf, self.w, self.h, self.w * 4, QImage.Format.Format_RGB32).copy()

    def close(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(5)
        except (OSError, subprocess.SubprocessError):
            pass


def sound_length(path: str) -> float:
    """Seconds of sound in a file, by ffprobe; 0 when it cannot say."""
    probe = shutil.which("ffprobe")

    if not probe or not path:
        return 0.0

    try:
        got = subprocess.run([probe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                             capture_output=True, text=True, timeout=30)

        return max(0.0, float(got.stdout.strip() or 0.0))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def say(kind: str, **kw) -> None:
    """One JSON line to the process that started us."""
    print(json.dumps({"ev": kind, **kw}), flush=True)


def run(a) -> int:
    ff = shutil.which("ffmpeg")

    if not ff:
        say("error", why="ffmpeg is not installed")
        return 2

    W, H = size_of(a.size)
    fps = max(10, min(120, int(a.fps)))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["MILD_LYRICS_LINK_PORT"] = "0"
    here = str(pathlib.Path(__file__).resolve().parent)
    sys.path[:0] = [here]
    fake = [1000.0]
    real_sleep = time.sleep
    time.perf_counter = lambda: fake[0]             # the window's springs and fades run on these
    time.monotonic = lambda: fake[0]

    import plugins as PL

    PL.start_all = lambda: None                     # a plugin's own work has no place in a render

    from system import interface as IFACE

    IFACE.put = lambda *_a, **_k: None

    import offload

    # no helper processes: their start-up wait is timed on the clock faked above, and never ends
    offload._off, offload._why = True, "a video export draws in one process"

    from viewer import prelude  # noqa: F401  (first: it readies the process for the rest)
    from viewer.defaults import DEFAULTS
    from viewer.pictures import blurred_cover, palette_of
    from viewer.start_up import main as open_window
    from viewer.window.lyrics_view import LyricsView

    import lyric_doc as SL

    LyricsView.paintEvent = lambda self, e: None  # nothing draws but the frames below
    LyricsView._paint_gear = lambda self, p, W: None      # the settings button is not part of the song

    try:
        credit = json.loads(pathlib.Path(a.credit).read_text(encoding="utf-8")) if a.credit else {}
    except (OSError, ValueError):
        credit = {}

    if isinstance(credit, dict) and credit:         # the TTML loses where the sync came from
        real_on_lyrics = LyricsView.on_lyrics

        def on_lyrics(self, tid, lines, body, force=False):
            if tid == "fixture" and isinstance(SL.payload(body), dict):
                SL.payload(body).update(credit)

            return real_on_lyrics(self, tid, lines, body, force)

        LyricsView.on_lyrics = on_lyrics

    try:
        saved = json.loads(pathlib.Path(a.settings).read_text(encoding="utf-8")) if a.settings else {}
    except (OSError, ValueError):
        saved = {}

    real_parse = argparse.ArgumentParser.parse_args

    def parse_args(self, args=None, namespace=None):
        ns = real_parse(self, ["--no-persist", "--gpu", "off", "--fixture", a.ttml], namespace)

        for key in DEFAULTS:
            attr = {"panel": "art"}.get(key, key)

            if hasattr(ns, attr) and getattr(ns, attr) is None:
                setattr(ns, attr, OFF.get(key, saved.get(key, DEFAULTS[key])))

        return ns

    argparse.ArgumentParser.parse_args = parse_args

    from PyQt6.QtCore import QTimer
    from PyQt6.QtGui import QImage, QPainter
    from PyQt6.QtWidgets import QApplication

    done = {"code": 1}

    def start() -> None:
        app = QApplication.instance()
        w = next(x for x in app.topLevelWidgets() if isinstance(x, LyricsView))

        try:
            done["code"] = render(app, w)
        except Exception as e:                      # noqa: BLE001
            say("error", why=f"{type(e).__name__}: {e}"[:300])

            done["code"] = 1
        finally:
            sys.stdout.flush()
            os._exit(done["code"])                  # workers of the window are still running: no teardown

    def render(app, w) -> int:
        if a.part:                                  # a part of a split render: gone when its parent is
            threading.Thread(target=lambda: (sys.stdin.read(), os._exit(3)), name="parent-gone", daemon=True).start()

        w.resize(W, H)
        for k, v in OFF.items():
            if isinstance(getattr(w, k, None), bool):   # a setting's flag; never an object of the same name
                setattr(w, k, v)                        # (w.lastfm is the Last.fm client: replacing it broke the drawer)

        w.view = "lyrics"
        w.show_menu = w.show_help = False
        video, vfps = None, float(fps)

        if a.video:                                 # the music video behind, from its song-clock file
            try:
                info = json.loads(pathlib.Path(a.video_info).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = None

            if isinstance(info, dict) and info.get("covered"):
                w.mv_step = lambda: None            # nothing is looked up or fetched: frames come from here
                w.music_video = True

                w.mv.drive("export", info, saved.get("mv_cuts", DEFAULTS.get("mv_cuts", "flash")))

                video = True
                vfps = max(1.0, min(float(fps), float(info.get("fps") or fps)))

        if a.cover:
            img = QImage(a.cover)

            if not img.isNull():
                w.on_art("", (img, blurred_cover(img), palette_of(img)), dropped=True)

        t_end = time.time() + WARM                  # real time: covers and backgrounds are built on threads

        while time.time() < t_end:
            app.processEvents()
            real_sleep(0.01)

        if a.title or a.artist:                     # the fixture named the song after its file
            with w.clock.lock:
                w.clock.meta = {**(w.clock.meta or {}), "title": a.title or "", "artist": a.artist or ""}

        if not w.lines or w.clock.tid != "fixture":   # (else these are a player's lyrics, not the file's)
            say("error", why="that file has no lyrics this window can draw")
            return 2

        sound = sound_length(a.audio) if a.audio else 0.0
        t0, t1 = span(w.lines, a.start, a.end, sound)
        frames = max(1, int(round((t1 - t0) * fps)))

        with w.clock.lock:                          # the bar runs to the sound's end, else the video's
            w.clock.meta = {**(w.clock.meta or {}), "length": a.length or (sound if sound > 0 else t1)}

        warm = max(0, int(round(min(a.warm, t0) * fps)))    # a later part: the song played up to its start
        lead = LEAD_FRAMES + warm
        fake[0] = 1000.0 + a.skew                   # on the whole render's clock, so motion meets at the joins

        w.frame_timer.stop()

        LyricsView._next_frame = lambda self: None
        w.last_move = -1e9                          # no pointer: none of the hover controls
        w.transport = "off"                         # nor the playback buttons
        tv0 = max(0.0, t0 - lead / fps) if warm else t0     # where the song is at the first frame drawn
        tv0 = int(tv0 * vfps + 1e-6) / vfps           # on the file's own frames: every part shows the same ones
        proc = subprocess.Popen(ffmpeg_args(ff, W, H, fps, a.out, a.audio or "", t0, (t1 - t0),
                                            fx_of(a.fx), a.tmp or tempfile.gettempdir()),
                                stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        img = QImage(W, H, QImage.Format.Format_RGB32)

        if video:
            try:
                video = Frames(ff, a.video, tv0, vfps)
            except ValueError:
                video = None

        say("start", frames=frames, fps=fps, size=[W, H], secs=round(t1 - t0, 2), sound=bool(a.audio and sound),
            video=video is not None)

        told = 0.0
        first = video.next() if video is not None else None
        shown = 0                                   # the video frame on the wall: frame j is at tv0 + j/vfps
        # ffmpeg is fed by a thread of its own: the next frame is drawn while it takes this one
        q: queue.Queue = queue.Queue(maxsize=3)
        broken = threading.Event()

        def feed() -> None:
            while (buf := q.get()) is not None:
                if broken.is_set():
                    continue

                try:
                    proc.stdin.write(buf)
                except (BrokenPipeError, OSError):
                    broken.set()

            try:
                proc.stdin.close()
            except (BrokenPipeError, OSError):
                pass

        writer = threading.Thread(target=feed, name="video-feed", daemon=True)

        writer.start()
        try:
            for k in range(-lead, frames):
                pos = max(0.0, t0 + (k if k >= 0 or warm else 0) / fps)    # a later part plays on through

                fake[0] += 1.0 / fps
                with w.clock.lock:
                    w.clock._pos, w.clock._at, w.clock.status = pos, fake[0], "Playing"

                if video is not None:               # frame one is held through the lead-in
                    img_v = first if k == -lead else None   # (a new picture only when the song

                    while (shown + 1) / vfps <= pos - tv0 + 1e-6:       # reaches the next one)
                        shown += 1

                        img_v = video.next()

                        if img_v is None:
                            break

                    w.mv.feed(img_v, pos)

                w.tick()
                img.fill(0xFF000000)
                w.paint_onto(QPainter(img))
                if k < 0:
                    continue

                if broken.is_set():
                    break

                q.put(img.constBits().asstring(img.sizeInBytes()))     # a copy: img is drawn over next
                if k % 15 == 0:
                    app.processEvents()             # workers' results land between frames

                if time.time() - told > 0.5:
                    told = time.time()

                    say("frame", k=k + 1, of=frames)
        finally:
            q.put(None)
            writer.join()

        if video is not None:
            video.close()

        err = proc.stderr.read().decode("utf-8", "replace").strip()
        code = proc.wait()

        if code != 0:
            say("error", why=(err.splitlines() or ["ffmpeg failed"])[-1][:300])
            return 1

        say("done", out=a.out, frames=frames)
        return 0

    QTimer.singleShot(0, start)

    sys.argv = [sys.argv[0]]

    open_window()
    return done["code"]


def jobs_for(a, secs: float) -> int:
    """How many parts to draw at once: one for a short song, a lean memory setting or under
    8 cores, else two (more did no better: drawing and x264 share the cores and memory)."""
    if a.jobs:
        return max(1, min(8, a.jobs, int(secs // PART_MIN) or 1))

    try:
        saved = json.loads(pathlib.Path(a.settings).read_text(encoding="utf-8")) if a.settings else {}
    except (OSError, ValueError):
        saved = {}

    if saved.get("memory") in ("minimal", "low"):
        return 1

    return 2 if (os.cpu_count() or 2) >= 8 and secs >= 2 * PART_MIN else 1


def lyric_span(a, sound: float) -> tuple[float, float]:
    """span() read straight from the TTML, without a window."""
    here = pathlib.Path(__file__).resolve().parent
    sys.path[:0] = [str(here)]

    import lyric_sources as LS
    import lyric_doc as SL

    body = LS.parse_ttml(pathlib.Path(a.ttml).read_text(encoding="utf-8"))

    return span(SL.timeline(body) if body else [], a.start, a.end, sound)


def run_parts(a, n: int, t0: float, t1: float, sound: float) -> int:
    """The video drawn as n parts at once by children of this script, then joined, with the
    sound put on once over the whole."""
    ff = shutil.which("ffmpeg")
    fps = max(10, min(120, int(a.fps)))
    F = max(1, int(round((t1 - t0) * fps)))
    cuts = [round(i * F / n) for i in range(n + 1)]
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="parts-", dir=a.tmp or None))
    sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent.parent)]

    try:
        import noconsole

        popen = noconsole.popen
    except ImportError:
        popen = subprocess.Popen

    base = list(a.argv)
    kids, rows = [], queue.Queue()

    say("start", frames=F, fps=fps, size=list(size_of(a.size)), secs=round(t1 - t0, 2), sound=bool(a.audio and sound),
        video=bool(a.video), parts=n)
    try:
        for i in range(n):
            g0, g1 = cuts[i], cuts[i + 1]
            warm = min(PART_WARM, g0 / fps)
            cmd = [sys.executable, str(pathlib.Path(__file__).resolve()), *base, "--part", "--jobs", "1",
                   "--out", str(tmp / f"{i:02d}.mp4"), "--audio", "", "--from", f"{t0 + g0 / fps:.6f}",
                   "--to", f"{t0 + g1 / fps:.6f}", "--warm", f"{warm:.6f}", "--skew", f"{g0 / fps - warm:.6f}",
                   "--length", f"{sound if sound > 0 else t1:.6f}"]
            kid = popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)

            kids.append(kid)
            threading.Thread(target=lambda i=i, kid=kid: ([rows.put((i, ln)) for ln in kid.stdout], rows.put((i, None))),
                             daemon=True).start()

        got, ended, why, told = [0] * n, 0, "", 0.0

        while ended < n:
            i, ln = rows.get()

            if ln is None:
                ended += 1
                if kids[i].wait() != 0 and not why:
                    why = "a part of the video stopped"

                continue

            try:
                row = json.loads(ln)
            except ValueError:
                continue

            if row.get("ev") == "frame":
                got[i] = int(row.get("k") or 0)
            elif row.get("ev") == "error":
                why = str(row.get("why") or "a part of the video failed")
            elif row.get("ev") == "done":
                got[i] = cuts[i + 1] - cuts[i]

            if why:
                for kid in kids:
                    kid.kill()
            elif time.time() - told > 0.5:
                told = time.time()

                say("frame", k=sum(got), of=F)

        if why:
            say("error", why=why[:300])
            return 1

        (tmp / "parts.txt").write_text("".join(f"file '{tmp / f'{i:02d}.mp4'}'\n" for i in range(n)), encoding="utf-8")

        cmd = [ff, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(tmp / "parts.txt")]

        if a.audio:
            cmd += sound_args(a.audio, t0, t1 - t0, fx_of(a.fx), str(tmp))

        cmd += ["-c:v", "copy", "-movflags", "+faststart", "-t", f"{t1 - t0:.3f}", a.out]

        joined = subprocess.run(cmd, capture_output=True, text=True, **({} if popen is subprocess.Popen
                                                                         else noconsole.hidden(cmd)))

        if joined.returncode != 0:
            say("error", why=((joined.stderr or "").strip().splitlines() or ["joining the parts failed"])[-1][:300])
            return 1

        say("done", out=a.out, frames=F, parts=n)
        return 0
    finally:
        for kid in kids:
            if kid.poll() is None:
                kid.kill()

        shutil.rmtree(tmp, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Render a lyric file as a video in Mild Lyrics' own look.")

    ap.add_argument("--ttml", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--audio", default="")
    ap.add_argument("--fx", default="", help="the Stereo Enhancer's settings (JSON, or a file of it): the sound through them")
    ap.add_argument("--cover", default="")
    ap.add_argument("--title", default="")
    ap.add_argument("--artist", default="")
    ap.add_argument("--size", default="1080p", help="1080p, 720p, vertical, square or WIDTHxHEIGHT")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--from", dest="start", type=float, default=None)
    ap.add_argument("--to", dest="end", type=float, default=None)
    ap.add_argument("--settings", default="", help="a gui.json whose look to use")
    ap.add_argument("--credit", default="", help="a JSON of the lyric's source fields, for its credit rows")
    ap.add_argument("--jobs", type=int, default=0, help="parts drawn at once (0: by cores and the memory setting)")
    ap.add_argument("--tmp", default="", help="where the parts are kept while they are drawn")
    ap.add_argument("--part", action="store_true", help=argparse.SUPPRESS)       # (a child of a split render)
    ap.add_argument("--warm", type=float, default=0.0, help=argparse.SUPPRESS)
    ap.add_argument("--skew", type=float, default=0.0, help=argparse.SUPPRESS)
    ap.add_argument("--length", type=float, default=0.0, help=argparse.SUPPRESS)
    ap.add_argument("--video", default="", help="the song's music video as a song-clock file (music_video.Store)")
    ap.add_argument("--video-info", default="", help="...and its .json: covered stretches, cuts, fps")

    a = ap.parse_args(argv)
    a.argv = list(sys.argv[1:] if argv is None else argv)

    try:
        size_of(a.size)
    except ValueError as e:
        say("error", why=str(e))
        return 2

    try:
        text = pathlib.Path(a.ttml).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        say("error", why=f"could not read {pathlib.Path(a.ttml).name}: {getattr(e, 'strerror', None) or e}")
        return 2

    sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent)]

    import lyric_sources as LS

    if LS.parse_ttml(text) is None:     # the window would keep whatever lyrics a player gave it first
        say("error", why="that file has no lyrics this window can draw")
        return 2

    if not a.part and shutil.which("ffmpeg"):
        sound = sound_length(a.audio) if a.audio else 0.0

        try:
            t0, t1 = lyric_span(a, sound)
        except Exception:                           # noqa: BLE001  (the window says what is wrong)
            t0 = t1 = 0.0

        n = jobs_for(a, t1 - t0) if t1 > t0 else 1

        if n > 1:
            return run_parts(a, n, t0, t1, sound)

    return run(a)


if __name__ == "__main__":
    sys.exit(main())
