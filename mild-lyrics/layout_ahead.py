"""Lay out fetched-ahead songs before they start, a slice at a time, so the
first paint of a new song finds its measurements already made. See
docs/notes/mild-lyrics/layout_ahead.md."""
from __future__ import annotations

import time
from collections import OrderedDict

from PyQt6.QtCore import QTimer

import lyric_doc as SL

SLICE_S = 0.0006    # work per turn; one long line can overrun it, once
GAP_MS = 30         # between turns
KEEP = 16           # songs remembered as done
# The song just come on, cold (not fetched ahead): laid out between frames
# before its lines are taken, NOW_SLICE_S a turn, and taken regardless once
# NOW_MAX_S has gone -- its first paint laying out every line at once was a
# 50-110ms frame at every such song change.
NOW_SLICE_S = 0.002
NOW_MAX_S = 0.6


class _Job:
    def __init__(self, tid: str, raw: list) -> None:
        self.tid, self.raw = tid, raw
        self.lines = None
        self.japanese = False
        self.cache: dict = {}
        self.i = 0
        self.width = 0.0


class LayoutAhead:
    """Fed by Fetcher.ahead_ready; works on the window's main thread."""

    def __init__(self, view) -> None:
        self.v = view
        self.jobs: list[_Job] = []
        self.done: OrderedDict = OrderedDict()
        self.timer = QTimer()
        self.timer.setInterval(GAP_MS)
        self.timer.timeout.connect(self.step)
        self._now = None                # (job, then, began)
        self.now_timer = QTimer()
        self.now_timer.setInterval(0)
        self.now_timer.timeout.connect(self._now_step)

    def needs(self, tid: str) -> bool:
        """Whether the song on now would be laid out cold by its first paint."""
        return (bool(tid) and self.done.get(tid) != self.key()
                and not self.v.instrumental())

    def now(self, tid: str, raw, then) -> None:
        """Lay the playing song out in slices between frames, then call
        `then` -- which takes the lines, now mostly measured. A second ask
        replaces the first, whose `then` is dropped."""
        self._now = (_Job(tid, list(raw)), then, time.perf_counter())
        self.now_timer.start()

    def _now_step(self) -> None:
        if self._now is None:
            self.now_timer.stop()
            return
        job, then, began = self._now
        end = time.perf_counter() + NOW_SLICE_S
        done = False
        try:
            while time.perf_counter() < end:
                if job.lines is None:
                    job.lines = self.v.build_lines(job.raw)
                    job.japanese = any(SL.KANA.search(ln.get("text") or "")
                                       for ln in job.lines)
                    job.width = self.v._lyr_width()
                elif job.i < len(job.lines):
                    self.lay(job, job.i)
                    job.i += 1
                else:
                    done = True
                    break
        except Exception:                               # noqa: BLE001
            done = True                                 # a warm-up: take the lines as they are
        if not done and time.perf_counter() - began < NOW_MAX_S:
            return
        self._now = None
        self.now_timer.stop()
        if job.lines is not None and job.i >= len(job.lines):
            self.done[job.tid] = self.key()
            self.done.move_to_end(job.tid)
            while len(self.done) > KEEP:
                self.done.popitem(last=False)
        then()

    def key(self) -> tuple:
        """What a layout depends on besides the words."""
        v = self.v
        return (int(v._lyr_width()), int(v.lyric_px()), v.align, v.roman,
                v.furigana, v.periodic, v.lyric_font_key())

    def want(self, tid: str, raw) -> None:
        if not tid or not raw or tid == self.v.clock.tid:
            return
        if self.done.get(tid) == self.key():
            return
        self.jobs = [j for j in self.jobs if j.tid != tid]
        self.jobs.append(_Job(tid, list(raw)))
        if not self.timer.isActive():
            self.timer.start()

    def step(self) -> None:
        v = self.v
        end = time.perf_counter() + SLICE_S
        while self.jobs and time.perf_counter() < end:
            job = self.jobs[0]
            if job.tid == v.clock.tid or v.instrumental():
                # Playing already (its own first paint did the work), or the
                # column is not its usual width: nothing to warm against.
                self.jobs.pop(0)
                continue
            try:
                if job.lines is None:
                    job.lines = v.build_lines(job.raw)
                    job.japanese = any(SL.KANA.search(ln.get("text") or "")
                                       for ln in job.lines)
                    job.width = v._lyr_width()
                elif job.i < len(job.lines):
                    self.lay(job, job.i)
                    job.i += 1
                else:
                    self.finish(job)
            except Exception:                           # noqa: BLE001
                self.jobs.pop(0)                        # a warm-up, not a duty
        if not self.jobs:
            self.timer.stop()

    def lay(self, job: _Job, i: int) -> None:
        """The window's layout_line on one of the job's lines, with the
        job's lines and a scratch cache standing in for the song's."""
        v = self.v
        held = v.lines, v.japanese, v.layout_cache
        v.lines, v.japanese, v.layout_cache = job.lines, job.japanese, job.cache
        try:
            v.layout_line(i, job.width)
        finally:
            v.lines, v.japanese, v.layout_cache = held

    def finish(self, job: _Job) -> None:
        self.jobs.pop(0)
        self.done[job.tid] = self.key()
        self.done.move_to_end(job.tid)
        while len(self.done) > KEEP:
            self.done.popitem(last=False)
