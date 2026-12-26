"""What is let go when memory is short or the window is hidden."""

from __future__ import annotations

import gc
import os
import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

import lyric_doc as SL
import lyric_sources as LS
import music_video as MV
import renderers as RD
from drawing import motion_stream as MS
from plugins import plugin_overlay as PO
from system import memory_mode as MM, updater as UP
from .. import moving_covers, pictures
from ..art_cache import ArtCache
from ..config import app_dir
from ..event_log import follow_log
from ..tuning import (
    GC_EVERY, GC_FIRST_AFTER, GC_FIRST_FORCE, GC_FORCE_AFTER, GC_IDLE_FOR, MB_, mono,
)


def _drop_covers(cache: ArtCache) -> None:
    """Every cover let go, to be read again as it is next drawn."""
    cache.pix.clear()

    cache.bytes = 0

    with cache._lock:
        cache.seen.clear()                  # or every card let go stayed blank


class MemoryCare:
    """What is let go when memory is short or the window is hidden."""

    def video_width(self) -> int:
        """How wide music video frames are kept: Video sharpness, but 640 where Memory use
        is saving."""
        sharp = getattr(self, "mv_sharpness", MV.SHARPNESS[0])

        if sharp == MV.SHARPNESS[0] or MM.pick(self.memory) in ("minimal", "low"):
            return 640

        scr = self.screen() or QApplication.primaryScreen()
        sw = scr.geometry().width() * scr.devicePixelRatio() if scr is not None else 640

        return MV.width_for(sharp, int(sw))

    def apply_memory(self, first: bool = False) -> None:
        """Put Memory use's budgets in force (memory_mode.PROFILES). The
        offload worker count follows the mode at launch only."""
        prof = MM.profile(self.memory)
        pictures.PIX_BUDGET, pictures.GLOW_BUDGET = prof["pix"], prof["glow"]
        moving_covers.MOTION_BUDGET = prof["motion_budget"]
        ArtCache.BUDGET = prof["thumbs"]
        RD.base.WORD_CACHE_BYTES = prof["words"]
        RD.Cards.STILL_BYTES = prof["still"]
        RD.Spicy.PIX_BUDGET = prof["pix"]
        RD.Spicy.HALO_BUDGET = prof["halo"]
        RD.Renderer.TINT_BYTES = prof["glow"]

        PO.budgets(*prof["overlay"])

        self._lean_lines = prof["lean"]

        MM.mmap_threshold(prof["mmap_threshold"])
        MV.set_width(self.video_width())

        self.motion.stream = prof["motion"] == "stream"
        self.motion.ahead_max = prof["motion_ahead"]
        self.motion.keep_memo = not prof["lean"]
        MS.AHEAD = 1 if prof["lean"] else 3
        SL.japanese_readers.SUDACHI_OFF = prof["readers"] == "lean"
        SL.lines.READ_IN_JOB = prof["readers"] == "lean"
        self._shed = 0
        self._ceiling_said = False

        if prof["trim_every"]:
            self._memory_timer.start(int(prof["trim_every"] * 1000))
        else:
            self._memory_timer.stop()

        if first:
            return

        if prof["zygote"] or LS.offload.ZYGOTE:
            LS.offload.use_zygote(prof["zygote"])

        self.apply_gpu()
        if prof["gpu_off"] and self._gl_loaded:
            self.restart_lean()
            return

        self.drop_pixmaps()
        self.motion.forget_ahead()
        if self.motion_key:            # asked for again, in the new form
            self.motion_key, self.motion_frames = "", []

            self.apply_look()

        if prof["readers"] == "lean":
            SL.release_readers(0.0, deep=True)

        self._scene_key = self._scene_old = self._fade_key = None

        MM.trim_heap_soon(0.5)

    def restart_lean(self) -> None:
        """Into minimal after GPU drawing: the GL driver keeps ~100MB of
        own memory until the process ends (measured 2026-10-17), so start
        again in minimal, the way an update does."""
        self.toast("memory minimal — restarting to let go of the GPU driver")
        self.autosave()

        argv, skip = [], False

        for a in sys.argv:
            if skip or a.startswith("--memory="):
                skip = False

                continue

            skip = a == "--memory"

            if not skip:
                argv.append(a)

        UP.restart(argv + ["--memory", self.memory])
        QTimer.singleShot(400, self.close)

    def gc_chore(self) -> None:
        """Collect the whole heap and freeze what survives, at a moment no
        frame is moving. Python's own full collection walks every long-lived
        object -- 18ms at ~60k of them, the overlay's 17ms "worst" during
        lines, wherever in a song it fell. Frozen objects are not walked
        again, so the collections the song meets see only what is new.
        Unfrozen first, so whatever has become garbage since is still freed.
        Once GC_FORCE_AFTER has gone by without an idle moment (a long
        session of nothing but playing), done regardless: one hitch, not one
        every few seconds."""
        now = mono()
        moving = self.showing() and now - self._busy_at < GC_IDLE_FOR
        last = self._gc_born if self._gc_at is None else self._gc_at

        if now - last < (GC_FIRST_AFTER if self._gc_at is None else GC_EVERY):
            return

        if moving and now - last < (GC_FIRST_FORCE if self._gc_at is None
                                    else GC_FORCE_AFTER):
            return

        t = mono()

        gc.unfreeze()
        gc.collect()
        gc.freeze()

        self._gc_at = mono()

        follow_log("gc", "freeze", ms=round((self._gc_at - t) * 1000, 1),
                   frozen=gc.get_freeze_count(), forced=moving)

    def memory_chores(self) -> None:
        """Memory use low and minimal, every trim_every: idle readers and
        animations go, freed memory goes back to the OS, and minimal sheds
        down its ceiling (memory_mode.PROFILES, docs/notes memory_mode.md)."""
        prof = MM.profile(self.memory)

        if prof["readers_idle"] is not None:
            SL.release_readers(prof["readers_idle"], deep=prof["lean"])

        idle = prof["motion_idle"]

        if (idle and self.motion_frames and self._motion_ask
                and mono() - self._motion_read > idle):
            self.park_motion()

        if prof["lean"]:
            import linecache

            linecache.clearcache()

        if prof["ceiling"]:
            self.hold_ceiling(prof["ceiling"])

        MM.trim_heap_soon(0.0)

    def hold_ceiling(self, ceiling: tuple) -> None:
        """Shed by stages as own memory climbs past minimal's marks; each
        new stage is logged once (until back under the soft mark) and the
        ceiling is said once a session."""
        if LS.offload.busy():          # a reading job's ~60MB, gone in ~0.2s
            return

        own, _res, _ok = MM.own_memory()
        self._own_mem = own
        target, soft, hard, cap = ceiling
        level = sum(own > mark for mark in (target, soft, hard, cap))

        if level >= 2:
            self.shed_pixmaps()
            self.glow_cache.clear()

            self._glow_bytes = 0

            type(self.render).drop_tints()
            _drop_covers(self.art_cache)

            # Spicy's and Braccato's own line pictures and halos too, once a stage: their budgets
            # hold them after that, and at every check the lines on screen would be blurred again
            if level > self._shed and hasattr(self.render, "rest"):
                self.render.rest()

            words = getattr(self.render, "_words", None)

            if words is not None:
                words.clear()

                self.render._words_bytes = 0

        if level >= 3:
            self.park_motion()
            SL.release_readers(0.0, deep=True)

            self._scene_old = None

        if level > self._shed:
            follow_log("memory", "shed", level=level, own_mb=round(own / 2**20))
            if level >= 4 and not self._ceiling_said:
                self._ceiling_said = True

                self.toast(f"Memory ceiling reached — trimmed to "
                           f"{own / 2**20:.0f} MB")

        # stages count down only once back under the soft mark
        self._shed = level if own <= soft else max(level, self._shed)

    def tray_rest(self, on: bool) -> None:
        """Into the tray or back: reads and steps slow, the video pauses, and
        what is drawn is let go -- at every Memory use but more since 12-12
        (low and minimal only before; docs/notes tray.md)."""
        self._in_tray = on
        self.pump.every = self.sample_every()
        lean = MM.pick(self.memory) in ("low", "minimal")

        if not on:
            self.mv.wake()
            self.pump._wake.set()          # a fresh reading for the first frame back
            self._dev_wake.set()
            self.wake_frames()
            return

        self.mv_step()
        if MM.pick(self.memory) == "more":
            return

        self.mv.rest()
        if lean:
            SL.release_readers(0.0, deep=True)

        self.let_go_pictures("tray", home_too=True)

    REST_AFTER_MS = 3000

    def lyrics_hidden(self) -> bool:
        """Whether the lyrics page is out of sight: Home, or the mini player
        with this window hidden."""
        mini = self._home is not None and self._home.mini

        return self.view == "browse" or mini

    def rest_lyrics_soon(self) -> None:
        """Off the lyrics page: let go of what it drew a few seconds on, so a
        quick look at Home and back costs nothing redrawn (12-12)."""
        if MM.pick(self.memory) != "more":
            self._rest_timer.start(self.REST_AFTER_MS)

    def rest_lyrics(self) -> None:
        """The lyrics page's pictures let go while it is out of sight: drawn
        lines, glows, tints, the renderer's word pictures, the window-sized
        backdrops and the animated cover's stream -- all made again when the
        page is next drawn. Before 12-12 they stayed until the next song, so
        Home and the mini player sat at the lyrics page's memory. In the mini
        player Home's covers and moving cover go too, as nothing shows them."""
        if not self.lyrics_hidden() or self._in_tray:
            return

        mini = bool(self._home is not None and self._home.mini)

        self.let_go_pictures("mini" if mini else "home", home_too=mini)

    @staticmethod
    def _mem_mb() -> tuple[int, int]:
        """(private, working set) of this process alone, MB; (0, 0) where unread."""
        try:
            from system import proc_stats

            got = proc_stats._times_and_memory(os.getpid())

            return (round(got[2] / MB_), round(got[3] / MB_)) if got else (0, 0)
        except Exception:                                   # noqa: BLE001
            return 0, 0

    def let_go_pictures(self, where: str, home_too: bool) -> None:
        """What rest_lyrics and tray_rest let go: every picture the lyrics page
        drew, and with `home_too` Home's covers and moving cover. Logged with
        what was held and this process's memory before and 3 s after
        (follow.log memory/rest, rest-after)."""
        r = self.render
        held = {"lines_mb": (self._pix_bytes + self._glow_bytes) / MB_,
                "words_mb": getattr(r, "_words_bytes", 0) / MB_,
                "own_mb": (getattr(r, "_pix_bytes", 0) + getattr(r, "_still_bytes", 0)) / MB_,
                "tints_mb": getattr(type(r), "_tint_bytes", 0) / MB_,
                "covers_mb": self.art_cache.bytes / MB_ if home_too else 0,
                "motion_frames": len(self.motion_frames or [])}
        before = self._mem_mb()

        from system import mem_report as MR

        report = MR.enabled(app_dir("cache"))   # opt-in: mem_report.on in the cache folder

        if report:
            MR.write_safe(self, app_dir("cache"), f"{where}, before letting go")

        self.drop_pixmaps()
        type(r).drop_tints()
        try:
            r.rest()
        except Exception:                                   # noqa: BLE001
            pass

        if where != "mini" or not self.mini_motion():       # the mini player goes on showing it
            self.park_motion()

        self.motion.forget_ahead()
        self._viz_drop()

        self._viz_last = None                   # its fading copy; made again while it plays
        self._scene_key = self._scene_old = self._fade_key = self._glow_key = None
        self._scene_pm = self._fade_pm = self._glow_pm = None

        if self._kw is not None:
            self._kw.let_go()

        if home_too:
            # Nothing shows Home either: its window-sized layer (4 MB at 1920) and its wash
            # go too (mem_report, 12-12); both are made again on its next paint.
            self._browse_img = None

            if self._home is not None:
                self._home.motion.let_go()

                self._home._wash_pm = None

            _drop_covers(self.art_cache)

        gc.collect()
        MM.trim_heap_soon(0.0)
        follow_log("memory", "rest", where=where, priv_mb=before[0], ws_mb=before[1],
                   **{k: round(v, 1) for k, v in held.items()})

        def after() -> None:
            got = self._mem_mb()

            follow_log("memory", "rest-after", where=where, priv_mb=got[0], ws_mb=got[1])
            if report:
                MR.write_safe(self, app_dir("cache"), f"{where}, 3 s after")

        QTimer.singleShot(3000, after)

    def park_motion(self) -> None:
        """Let the animated cover's stream go while it is not drawn; the
        look stays, and motion_frame asks for it again when it is."""
        if self.motion_frames and self._motion_ask:
            self._motion_parked = True
            self.motion_frames = []

            MM.trim_heap_soon()
