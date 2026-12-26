"""The moving cover's frames as they are shown."""

from __future__ import annotations

import time

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QApplication

from drawing import motion_stream as MS
from system import memory_mode as MM
from .. import moving_covers
from ..moving_covers import MOTION_FPS, MOTION_PX, MOTION_SLICE_MS
from ..tuning import mono


class MovingCover:
    """The moving cover's frames as they are shown."""

    def bump_font(self, delta: float) -> None:
        self.font_scale = max(0.6, min(1.9, self.font_scale + delta))

        self.layout_cache.clear()
        self.drop_pixmaps()
        self.toast(f"text {self.font_scale * 100:.0f}%")

    def on_thumb(self, url: str, img) -> None:
        self.art_cache.put(url, img)
        if self.view == "browse":
            self.update()

    def motion_cap(self) -> int:
        """The widest a cover frame is ever drawn: what the screen could show
        of it, and never more than it was made at."""
        scr = self.screen() or QApplication.primaryScreen()

        if scr is None:
            return MOTION_PX

        avail = scr.geometry().height() * scr.devicePixelRatio()

        return max(240, min(MOTION_PX, int(avail * 0.45)))

    def on_motion(self, key: str, frames) -> None:
        """Frames arrive as QImages off the worker and are held as QPixmaps at
        the largest size this screen could draw."""
        if key != self.motion_key or not frames:
            return

        if isinstance(frames, MS.MotionStream):   # Memory use "low"
            self._motion_todo = []
            self._motion_for = key
            self.motion_frames = frames
            self.motion_fps = float(MOTION_FPS)
            self.motion_at = mono()

            self.update()
            return

        cap = self.motion_cap()
        step = getattr(frames, "step", None)

        if step is None:
            fits = max(1, moving_covers.MOTION_BUDGET // max(1, cap * cap * 4))
            step = max(1, -(-len(frames) // fits))
            frames = frames[::step]

        self._motion_todo = list(frames)
        self._motion_cap = cap
        self._motion_for = key
        self.motion_frames = []
        self.motion_fps = MOTION_FPS / step
        self.motion_at = mono()

        self._take_motion()

    def _take_motion(self) -> None:
        """Convert as many motion frames as fit in a slice of a frame, then
        yield; the animation plays while the list fills."""
        if self._motion_for != self.motion_key:
            self._motion_todo = []

            return

        cap = self._motion_cap
        until = time.perf_counter() + MOTION_SLICE_MS / 1000.0
        at = 0

        for img in self._motion_todo:
            if img.width() > cap:
                img = img.scaledToWidth(cap, Qt.TransformationMode.SmoothTransformation)

            self.motion_frames.append(QPixmap.fromImage(img))
            at += 1
            if time.perf_counter() >= until:
                break

        del self._motion_todo[:at]
        if self._motion_todo:
            QTimer.singleShot(0, self._take_motion)
        else:
            MM.trim_heap_soon()      # the worker's decoded QImages are gone now

        self.update()

    def mini_motion(self) -> bool:
        """Whether the mini player is open and its cover may move (home_mini_motion)."""
        if self._home is None or not self._home.mini:
            return False

        return self.home_mini_motion == "on" or bool(self.home_mini_motion == "auto" and self.motion_art)

    def motion_wanted(self) -> bool:
        """Whether anything shows the animated cover: the lyrics, or the mini player by itself."""
        return bool(self.motion_art) or self.mini_motion()

    def motion_frame(self, mini: bool = False):
        """The motion frame due now, or None; a picture dropped on the song
        beats the animation. `mini`: for the mini player, which has a setting of its own."""
        if self.dropped_art is not None and self.dropped_art == self.clock.tid:
            return None

        self._motion_read = mono()

        if (self._motion_parked and self._motion_ask
                and self._motion_ask[0] == self.motion_key):
            self._motion_parked = False            # drawn again: ask again

            self.motion.want(*self._motion_ask, self.motion_cap())

        if (not (self.mini_motion() if mini else self.motion_art) or not self.motion_frames
                or not self.kept("motion_art")):
            return None

        i = int((mono() - self.motion_at)
                * (self.motion_fps or MOTION_FPS))

        return self.motion_frames[i % len(self.motion_frames)]
