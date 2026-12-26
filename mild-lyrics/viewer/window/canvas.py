"""What frames are drawn on, the CPU's window or the GPU's."""

from __future__ import annotations

import os

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QWidget

from drawing import direct_canvas as DCV, frame_trace as FTR, gpu_canvas as GC, perf_opts as POPT
from system import memory_mode as MM
from ..crash_log import note_swap_stall
from ..defaults import CLEAR_MODES
from ..event_log import follow_log
from ..tuning import mono


class Canvas:
    """What frames are drawn on, the CPU's window or the GPU's."""

    def showEvent(self, ev) -> None:
        super().showEvent(ev)

        wh = self.windowHandle()

        # The handle, not a flag: _remake_window gives the window a new one,
        # and a new one hooked by nobody left the frame rate on whatever
        # screen the window was first shown on -- 60 on a 240Hz panel.
        if wh is not None and wh is not self._screen_hooked:
            self._screen_hooked = wh

            wh.screenChanged.connect(self.follow_screen)

        if wh is not None and wh is not self._vsync_handle:
            self._vsync_live = False
            self._vsync_handle = wh

            wh.installEventFilter(self._vsync_filter)
            self.apply_vblank()

        self.follow_screen(self.screen())

    def gpu_wanted(self) -> bool:
        if MM.profile(getattr(self, "memory", "auto"))["gpu_off"]:
            return False                 # Memory use minimal: the GL stack is ~140MB

        return GC.wanted(self.gpu) and not self._gpu_broken

    def apply_gpu(self) -> None:
        """Lay the GPU canvas over the window or remove it to match the
        setting, via _remake_window on an existing window; after a failure
        the CPU draws."""
        if self.gpu_wanted() == (self.gl_canvas is not None):
            return

        if self.windowHandle() is None:
            self._set_canvas(self.gpu_wanted())
        else:
            QTimer.singleShot(0, self._remake_window)

    def present_kind(self) -> str:
        """How the GPU canvas's frames reach the screen: "dxgi" or "glwindow"
        (direct_canvas), or "classic" (GpuCanvas) -- perf_opts.present_chain."""
        return POPT.present_chain(getattr(self, "gpu_present", "auto"),
                                  getattr(self, "bg_mode", "") in CLEAR_MODES,
                                  getattr(self, "_present_broken", set()), DCV.kinds_here())[0]

    def _set_canvas(self, want: bool) -> None:
        canvas, self.gl_canvas = self.gl_canvas, None

        if canvas is not None:
            close = getattr(canvas, "close_gpu", None)

            if close is not None:
                close()                     # its D3D and GL objects, before its window goes

            canvas.hide()
            canvas.deleteLater()

        if want:
            self._gl_loaded = True
            kind = self.present_kind()

            if kind == "classic":
                self.gl_canvas = GC.GpuCanvas(self, held=self.held_wanted())
            else:
                self.gl_canvas = DCV.DirectCanvas(
                    self, kind, held=self.held_wanted(),
                    log=lambda ev, **kw: follow_log("gpu", ev, **kw))
                self.gl_canvas.stall_report = note_swap_stall

            follow_log("gpu", "present", kind=kind, setting=self.gpu_present,
                       env=os.environ.get("MILD_PRESENT", ""))
            self.gl_canvas.failed.connect(self.gpu_failed)
            # Queued: the swap is signalled from inside Qt's flush, and the
            # step paints again.
            self.gl_canvas.frameSwapped.connect(
                self._ahead_frame, Qt.ConnectionType.QueuedConnection)
            if FTR.ON:
                self.gl_canvas.frameSwapped.connect(lambda: FTR.mark("swap"))

        QWidget.update(self)

    def gpu_failed(self) -> None:
        c = self.gl_canvas

        if isinstance(c, DCV.DirectCanvas):
            # One step down the chain (dxgi -> glwindow -> classic), not to the CPU.
            why = c.why or f"{DCV.LABEL[c.kind]} did not start here"

            self._present_broken.add(c.kind)

            nxt = self.present_kind()

            follow_log("gpu", "present-fell-back", was=c.kind, now=nxt, why=why[:300])
            if self.windowHandle() is None:
                self._set_canvas(self.gpu_wanted())
            else:
                QTimer.singleShot(0, self._remake_window)

            self.toast(f"{why} — presenting via {DCV.LABEL.get(nxt, nxt)} until restart")
            return

        why = getattr(self.gl_canvas, "why", "") or "GPU drawing did not start here"

        follow_log("gpu", "fell-back", why=why)

        self._gpu_broken = True

        self.apply_gpu()
        self.toast(f"{why} — drawing on the CPU until restart")

    _paint_wanted = False

    _paint_cost = 0.0

    _laid_first = None      # (tid, lines) last taken after LayoutAhead.now

    def update(self, *a) -> None:
        """A repaint, asked for: drawn by the next frame step, never beside
        it. A paint asked straight of Qt lands between two steps and is a
        second whole frame in that period -- the overlay read 70 fps against
        a cap of 60, and on an iGPU each one is time the frames do not have.
        The step is pulled in when it is further off than one period, so an
        ask is never slower to show than a frame."""
        timer = getattr(self, "frame_timer", None)

        if timer is None:
            self._paint_now(*a)
            return

        self._paint_wanted = True

        if self._vsync_live or self._ahead_live or self._held or self._turn:
            return                          # the display's next frame is due anyway

        if timer.remainingTime() > 1000.0 / max(1.0, self.eff_hz) + 2.0:
            self._frame_due = mono()

            timer.start(0)

    def _paint_now(self, *a) -> None:
        """The paint itself: of the canvas, while there is one -- the window
        paints nothing under it. Only the frame step (tick) calls this."""
        if self.gl_canvas is not None:
            # Drawing ahead (_held_step): painted now, shown on its blank.
            if not (self._drawing_ahead and self.gl_canvas.draw_ahead()):
                self.gl_canvas.update()
        else:
            super().update(*a)

    def repaint(self, *a) -> None:
        if self.gl_canvas is not None:
            self.gl_canvas.repaint()
        else:
            super().repaint(*a)

    def follow_screen(self, scr) -> None:
        """Retime, and carry the refresh subscription onto the new screen.

        Dragging the window between panels is one way the rate changes; the
        other is the mode changing under a window that never moved, which only
        the screen's own signal reports.
        """
        if scr is not self._watched_screen:
            follow_log("frames", "screen-changed",
                       to=(scr.name() or "screen") if scr is not None else None,
                       hz=scr.refreshRate() if scr is not None else None)

            self._heard_screen = None

            self._heard_gaps.clear()
            if self._watched_screen is not None:
                try:
                    self._watched_screen.refreshRateChanged.disconnect(
                        self.retune_frames)
                except TypeError:
                    pass

            if scr is not None:
                scr.refreshRateChanged.connect(self.retune_frames)

            self._watched_screen = scr
            fw = getattr(self, "_font_watch", None)

            if fw is not None:
                fw.soon()            # fonts were lost after screen changes (font_watch.py)

        self.retune_frames()
