"""A lyric video made in the background."""

from __future__ import annotations

import json
import pathlib
import queue
import shutil
import subprocess
import tempfile
import threading

from PyQt6.QtCore import QTimer

import lyric_doc as SL
import lyric_sources as LS
import music_video as MV
import noconsole
from words import saves
from ..artwork import export_credit
from ..config import CONFIG, save_dir
from ..defaults import CLEAR_MODES
from ..programs import _named_exe
from ..tuning import mono
from .info_panel import safe_name


class VideoExportJob:
    """A lyric video made in the background."""

    def export_video(self) -> None:
        """This song's lyrics as a video in the window's look, drawn by a process of its own
        (video_export.py). Pressed again while one runs, it is cancelled."""
        job = getattr(self, "_video_job", None)

        if job is not None:
            job["cancelled"] = True

            job["proc"].kill()
            self.toast("video export cancelled")
            return

        if getattr(self, "_video_held", None) is not None:
            shutil.rmtree(self._video_unhold()["tmp"], ignore_errors=True)
            self.toast("video export cancelled")
            return

        if not self.body or not self.synced:
            self.toast("no timed lyrics to make a video of")
            return

        if LS.spicy_made(self.body):
            self.toast("Spicy Lyrics syncs aren't exported")
            return

        if not shutil.which("ffmpeg"):
            self.toast("a lyric video needs ffmpeg")
            return

        size, ok = self.ask_item("Lyric video", "Size:", self.VIDEO_SIZES)

        if not ok:
            return

        m = self.clock.meta
        name = safe_name(f"{self.artist()} - {m.get('title', '')}".strip(" -"), 120) or "lyrics"
        where, _asked = save_dir(self.args.save_dir or str(saves.from_player(self.save_fetched_dir)))
        tmp = pathlib.Path(tempfile.mkdtemp(prefix="mild-video-"))

        try:
            (tmp / "song.ttml").write_text(SL.render(self.body, "ttml") + "\n", encoding="utf-8")
            (tmp / "credit.json").write_text(json.dumps(export_credit(SL.payload(self.body))), encoding="utf-8")

            cover = ""

            if getattr(self, "art_full", None) is not None and not self.art_full.isNull():
                cover = str(tmp / "cover.png")

                self.art_full.save(cover)
        except Exception as exc:                            # noqa: BLE001
            shutil.rmtree(tmp, ignore_errors=True)
            self.toast(f"video export failed: {exc}")
            return

        lp = getattr(self, "local_player", None)
        audio = lp._file_of(lp.current) if lp is not None and getattr(self.clock.io, "mine", lambda: False)() else ""
        ctx = {"tmp": tmp, "cover": cover, "audio": audio, "out": where / f"{name}.mp4", "size": size,
               "title": str(m.get("title", "")), "artist": self.artist(), "tid": self.clock.tid}
        video, why_not = self._video_for_export(tmp)

        if video is None and self._mv_coming():
            self._video_held = {**ctx, "until": mono() + self.VIDEO_WAIT,
                                "timer": QTimer(self, interval=1000, timeout=self._video_hold_step)}

            self._video_held["timer"].start()
            self.toast("lyric video waits for the music video to be built (Ctrl+E cancels)")
            return

        self._video_launch(ctx, video, why_not)

    VIDEO_WAIT = 180.0      # seconds an export waits for the song's music video file before going without

    def _mv_coming(self) -> bool:
        """Whether this song's song-clock video is on its way: a video was found for it and
        no finished file is there yet."""
        return bool(self.music_video and self.bg_mode not in CLEAR_MODES and self._mv_want
                    and getattr(self, "_mv_got", None) and getattr(self, "_mv_unmapped", None) != self._mv_want)

    def _video_hold_step(self) -> None:
        """A held export: started with the video once its file is built, without it when the
        song changes, the video falls through, or VIDEO_WAIT runs out."""
        held = self._video_held

        if held is None:
            return

        if self.clock.tid != held["tid"]:          # never the next song's video
            video, why_not = None, "the music video"
        else:
            video, why_not = self._video_for_export(held["tmp"])

            if video is None:
                if self._mv_coming() and mono() < held["until"]:
                    return

                why_not = why_not or "the music video"

        self._video_launch(self._video_unhold(), video, why_not)

    def _video_unhold(self) -> dict:
        """The held export, waiting no longer."""
        held, self._video_held = self._video_held, None

        held["timer"].stop()
        held["timer"].deleteLater()
        return held

    def stop_video(self) -> None:
        """Quitting: an export under way is cancelled as Ctrl+E cancels it, and its files go. Left
        alone it would die on its next word to this program, half a file behind it."""
        if getattr(self, "_video_held", None) is not None:
            shutil.rmtree(self._video_unhold()["tmp"], ignore_errors=True)

        job = getattr(self, "_video_job", None)

        if job is None:
            return

        job["cancelled"] = True

        job["proc"].kill()

        try:                                # its ffmpeg finishes the file it has, then lets go of it
            while job["rows"].get(timeout=1.0) is not None:
                pass
        except queue.Empty:
            pass

        self._video_end(job)

    def _video_launch(self, ctx: dict, video, why_not: str) -> None:
        """Start video_export.py on what export_video gathered (see there)."""
        tmp, cover, audio, out, size = ctx["tmp"], ctx["cover"], ctx["audio"], ctx["out"], ctx["size"]

        if video is None and why_not and ctx["tid"] != self.clock.tid:
            why_not = "the music video (the song changed before it was built)"

        cmd = [_named_exe("video"), str(pathlib.Path(__file__).parents[2] / "video_export.py"), "--ttml", str(tmp / "song.ttml"),
               "--out", noconsole.real_path(out), "--size", size, "--title", ctx["title"],
               "--artist", ctx["artist"], "--settings", str(CONFIG), "--credit", str(tmp / "credit.json"),
               "--tmp", str(tmp)]

        cmd += ["--cover", cover] if cover else []
        cmd += ["--audio", noconsole.real_path(audio)] if audio else []
        if audio and self.fx_on and self.fx_video:     # Sound page ▸ "Lyric videos carry these settings"
            (tmp / "fx.json").write_text(json.dumps(self.homep().fx.state().to_dict()), encoding="utf-8")
            cmd += ["--fx", str(tmp / "fx.json")]

        cmd += ["--video", noconsole.real_path(video[0]), "--video-info", str(video[1])] if video else []
        try:
            proc = noconsole.popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError as exc:
            shutil.rmtree(tmp, ignore_errors=True)
            self.toast(f"video export failed: {exc}")
            return

        rows: queue.Queue = queue.Queue()

        threading.Thread(target=lambda: ([rows.put(ln) for ln in proc.stdout], rows.put(None)),
                         name="video-export", daemon=True).start()

        timer = QTimer(self, interval=250, timeout=self._video_step)
        self._video_job = {"proc": proc, "rows": rows, "timer": timer, "out": out, "tmp": tmp, "sound": bool(audio),
                           "said": -1, "end": "", "video": bool(video), "cancelled": False}

        timer.start()

        missing = ([] if audio else ["sound (the song is not a file here)"]) + ([why_not] if why_not else [])

        self.toast("exporting a lyric video" + (f" without {' or '.join(missing)}" if missing else "")
                   + (" with its music video" if video else ""))

    def _video_for_export(self, tmp: pathlib.Path) -> tuple[tuple | None, str]:
        """(song-clock file, its info written into `tmp`) of the music video behind this song, or
        None and why not ("" when Music video is off: nothing is missing)."""
        if not (self.music_video and self.bg_mode not in CLEAR_MODES):
            return None, ""

        job = getattr(self, "_mv_job", None)

        if not job or self.mv.key is None or self.mv.key != self._mv_want or self.mv.song is None:
            return None, "the music video (none on screen on the song's clock)"

        key = MV.plan_key(*job)
        path, info = self.mv_store.song_path(key), self.mv_store.song_info(key)

        if path is None or info is None:
            return None, "the music video (still being fetched)"

        try:
            (tmp / "video.json").write_text(json.dumps(info), encoding="utf-8")
        except OSError:
            return None, "the music video"

        return (str(path), tmp / "video.json"), ""

    def _video_step(self) -> None:
        """The exporter's rows, read on the window's thread: progress, then how it ended."""
        job = self._video_job

        while True:
            try:
                ln = job["rows"].get_nowait()
            except queue.Empty:
                return

            if ln is None:
                break

            try:
                row = json.loads(ln)
            except ValueError:
                continue

            if row.get("ev") == "frame" and row.get("of"):
                pct = int(100 * row["k"] / row["of"]) // 10 * 10

                if pct != job["said"]:
                    job["said"] = pct

                    self.toast(f"lyric video {pct}%")
            elif row.get("ev") in ("done", "error"):
                job["end"] = "done" if row["ev"] == "done" else str(row.get("why") or "it failed")

        self._video_end(job)

    def _video_end(self, job: dict) -> None:
        """The exporter is gone: its scratch folder too, and how it went is said."""
        job["timer"].stop()
        job["timer"].deleteLater()

        self._video_job = None

        shutil.rmtree(job["tmp"], ignore_errors=True)

        code = job["proc"].wait()

        if job["end"] == "done":
            self.toast(f"saved {job['out']}" + (" with its music video" if job["video"] else ""))
        elif job["cancelled"] or code < 0 or code == 137:
            try:
                pathlib.Path(job["out"]).unlink(missing_ok=True)   # no half a file
            except OSError:                 # Windows, its ffmpeg not gone yet
                pass
        else:
            self.toast(f"video export failed: {job['end'] or 'the exporter stopped'}")
