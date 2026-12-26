"""When a frame is due: the display's own rhythm where it can be had, a timer otherwise."""

from __future__ import annotations

import math
import os

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtWidgets import QApplication

from drawing import (
    frame_clock as FCK, frame_trace as FTR, gpu_canvas as GC, reduce_motion as CALM,
    win_vblank as WVB,
)
from system import deadkeys as DK, keymap as KM, power as PW
from ..defaults import POWER_SAMPLE_MS, TRAY_SAMPLE_MS
from ..event_log import follow_log
from ..tuning import (
    AHEAD_PACED, FRAME_IDLE_HZ, FRAME_STRETCH_HZ, FRAME_TRAY_HZ, HEARD_SLOW_COST, HELD_FITS,
    HELD_JUDGE, HELD_STRIDE_MOST, HELD_STRIDE_ON, HELD_TRY_MOST, HELD_TRY_S, HELD_WARM_S,
    IDLE_STRETCH_AFTER, mono, SAMPLE_MS, VSYNC_WAIT_MS,
)


class Frames:
    """When a frame is due: the display's own rhythm where it can be had, a timer otherwise."""

    def retune_frames(self, *_) -> None:
        """Settle the frame rate: min(cap, refresh), a whole divisor of the
        refresh where one lands, else the cap; the screen is the one
        callbacks come from."""
        heard = (self._heard_screen if self._heard_screen in QApplication.screens()
                 else None)
        scr = heard or self.screen() or QApplication.primaryScreen()
        hz = scr.refreshRate() if scr is not None else 0.0
        # Where the rate came from, for the debug overlay and the log: a wrong
        # rate after moving between panels is otherwise unexplainable.
        self._rate_from = (f"{(scr.name() if scr is not None else '') or 'screen'} "
                           f"{hz:.0f}Hz {'heard' if heard else 'Qt'}")

        if hz <= 0:
            hz = 60.0

        cap = self.fps_cap if self.fps_cap and self.fps_cap > 0 else 0.0

        if getattr(self, "_saving", False) and self.battery_fps > 0:
            cap = min(cap, self.battery_fps) if cap else self.battery_fps

            if self.battery_unfocused > 0 and not self.isActiveWindow():
                cap = min(cap, self.battery_unfocused)

        target = max(1.0, min(cap, hz) if cap else hz)
        even = hz / max(1, round(hz / target))
        self.eff_hz = min(even, target) if abs(even - target) < 0.5 else target

        if abs(hz - self._refresh_hz) >= 0.5:
            # A give-up was judged against the old screen's period: 240Hz
            # swaps timed for a 60Hz panel just left look unpaced. Try again.
            self._ahead_swaps.clear()
            if self._ahead_broken:
                self._ahead_broken = False

                follow_log("frames", "ahead-retry", hz=round(hz, 2))

        self._refresh_hz = hz
        said = (self._rate_from, round(self.eff_hz, 2))

        if said != self._rate_said:
            self._rate_said = said
            qt = self.screen()

            follow_log("frames", "retune", rate_from=self._rate_from,
                       eff=round(self.eff_hz, 2), cap=cap,
                       qt_screen=qt.name() if qt is not None else None)

        if not self.frame_timer.isActive() and not self._vsync_live:
            self._frame_due = mono()

            self.frame_timer.start(0)

    def apply_throttle(self) -> None:
        """Keep Windows from slowing this process down (EcoQoS) unless
        saving power; see power.throttle."""
        allow = bool(self._saving)

        if PW.throttle(allow):
            follow_log("power", "throttle", allowed=allow)

    def saving(self) -> bool:
        """Whether to save power now: on, or auto on battery / battery saver."""
        if self.power_save == "on":
            return True

        return (self.power_save == "auto"
                and PW.low_power(getattr(self, "battery_below", 100.0)))

    def kept(self, what: str) -> bool:
        """Whether a costly extra stays on: always, unless saving with its
        Keep row (battery_<what>) off."""
        if getattr(self, "calm", False) and what in ("motion", "motion_art"):
            return False

        return (not getattr(self, "_saving", False)
                or bool(getattr(self, f"battery_{what}", True)))

    def blur_now(self) -> float:
        return self.blur_scale if self.kept("blur") else 0.0

    def motion_now(self) -> float:
        return self.bg_motion if self.kept("motion") else 0.0

    def ahead_now(self) -> int:
        n = max(0, int(self.fetch_ahead))

        return min(n, max(0, int(self.battery_ahead))) if self._saving else n

    def sample_every(self) -> float:
        """Seconds between player reads: the tray's, power saving's, or the frames' -- always the
        frames' while an editor times against it: Spotify stands still only ~0.1s (_stands)."""
        return (SAMPLE_MS if self.link.timed else TRAY_SAMPLE_MS if self._in_tray
                else POWER_SAMPLE_MS if self._saving else SAMPLE_MS) / 1000.0

    def calm_now(self) -> bool:
        """Whether motion is reduced: on, or auto where the system asks for it."""
        return self.reduce_motion == "on" or self.reduce_motion == "auto" and CALM.asked()

    def check_calm(self) -> None:
        """Follow the row and the system: words stand still, lines move together, the wall and the
        covers rest. What each row was set to is not touched."""
        now = self.calm_now()

        if now == self.calm:
            return

        self.calm = now

        self.drop_pixmaps()
        self.layout_cache.clear()

        self._scene_key = None

        self._dr_rev += 1
        self.update()

    def check_power(self) -> None:
        """Follow the plug: lower the frame cap and the player reads while
        saving, and put them back when not."""
        self.check_calm()

        now = self.saving()

        if now == self._saving:
            return

        self._saving = now

        self.apply_throttle()

        self.pump.every = self.sample_every()

        self.retune_frames()
        if not self.battery_blur:
            self.drop_pixmaps()

        self._scene_key = None

        self._dr_rev += 1

    def showing(self) -> bool:
        """Whether painted frames reach a screen (isExposed and widget flags);
        occlusion is not detectable."""
        if self.isHidden() or self.isMinimized():
            return False

        wh = self.windowHandle()

        return wh is None or wh.isExposed()

    def frame_rate(self) -> float:
        """How often the next step is due: full rate while moving,
        FRAME_STRETCH_HZ after IDLE_STRETCH_AFTER, FRAME_IDLE_HZ when not
        showing."""
        if not self.showing():
            return FRAME_TRAY_HZ if self._in_tray else FRAME_IDLE_HZ

        if mono() - self._busy_at > IDLE_STRETCH_AFTER:
            return min(self.eff_hz, FRAME_STRETCH_HZ)

        return self.eff_hz

    def wake_frames(self) -> None:
        """Something outside the frames has happened: step now, at full rate.

        Cheap enough to call from every input event. It only touches the
        timer when the next step is further off than one full period, so a
        stream of mouse moves does not keep restarting it.
        """
        now = mono()
        self._busy_at = now
        self._idle_frames = 0

        if self._vsync_live or self._ahead_live or self._held or self._turn:
            return

        timer = self.frame_timer

        if (timer is not None
                and timer.remainingTime() > 1000.0 / max(1.0, self.eff_hz) + 2.0):
            self._frame_due = now

            timer.start(0)

    WAKE_EVENTS = frozenset({
        QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick,
        QEvent.Type.Wheel, QEvent.Type.KeyPress, QEvent.Type.Resize,
        QEvent.Type.Enter, QEvent.Type.WindowActivate, QEvent.Type.FocusIn,
        QEvent.Type.DragEnter, QEvent.Type.Drop, QEvent.Type.Show,
        QEvent.Type.WindowStateChange})

    def saw_event(self, ev) -> None:
        """An event on its way in (_WakeFilter): wake the frames, and what else it asks for."""
        if ev.type() in self.WAKE_EVENTS:
            self.wake_frames()
            self._dev_wake.set()
            if ev.type() != QEvent.Type.MouseMove:
                self._dr_rev += 1           # see _paint_drawer

        if ev.type() == QEvent.Type.KeyboardLayoutChange:
            KM.forget_layout()              # keys are named by the layout
            DK.sync()
            self._dr_rev += 1
            self.update()

        if (ev.type() in (QEvent.Type.WindowActivate,
                          QEvent.Type.WindowDeactivate)
                and getattr(self, "_saving", False)):
            QTimer.singleShot(0, self.retune_frames)    # Unfocused frame cap

    def _frame(self) -> None:
        """One animation step, re-armed against a float-seconds deadline; at
        the refresh rate itself the compositor paces frames (_vsync_frame)."""
        if self._held is None and self.held_ok():
            # Windows' Draw ahead takes over: the first frame, for n
            # refreshes on (see _held_put).
            g = self._held_grid(mono())

            if g is not None:
                self._held_step(g + self.held_every() * self._blank_period())
                return

        turn, self._turn = self._turn, None
        self._ft = self._turn_ft if turn == "wait" else None

        if FTR.ON:
            FTR.mark("timer")

        try:
            self.tick()
        finally:
            self._next_frame()

    def _next_frame(self) -> None:
        """Arm the next step: on the compositor's frame callback where that
        is the rate, on the timer everywhere else."""
        self._ahead_live = False
        self._held = self._turn = None
        held = self.held_ok()
        c = self.gl_canvas

        if not held and c is not None and c.has_ahead():
            # A frame drawn ahead (_held_step) whose step found nothing moving: the
            # frames go idle, so no blank will put it up -- shown now. Home's hovers
            # sat unseen until the next busy frame (~1 s, 12-12), once the lyrics'
            # moving cover no longer kept Home at full rate.
            c.present()

        if self.paced_ok() and self.ahead_ok():
            # The canvas's swap says when; see _ahead_frame.
            self._vsync_live = False
            self._ahead_live = True

            self.frame_timer.start(VSYNC_WAIT_MS)
            return

        if held:
            # Windows: the frame drawn ahead goes up when its swap will come
            # back mid-refresh; see _held_put.
            self._vsync_live = False

            self._vblank.keep()

            period = self._blank_period()

            if not self.gl_canvas.has_ahead():
                # Painted the usual way (or none): drawing ahead starts again
                # from the timer, a refresh on.
                self.frame_timer.start(max(1, round(period * 1000)))
                return

            cost = self._held_cost()
            at = self._held_due + period / 2 - cost
            now = mono()
            self._held = "wait"

            if at - now > 0.0003:
                self._held_at = at

                self._pacer_at(at)
                # The watchdog, as below, past the wait.
                self.frame_timer.start(round((at - now) * 1000) + VSYNC_WAIT_MS)
                return

            # Drawn after its turn: up at once, the next due n refreshes after
            # the one this lands in. Waiting for a turn made a slow paint
            # slower than the timer (39fps against 53 at a 16ms paint).
            g = self._held_grid(now + cost)

            if g is not None:
                self._held_due = g

            self._held_at = now

            self._held_put(now)
            return

        if self.stride():
            # Asked for once this frame is swapped: see _ahead_frame, _stride_frame.
            self._vsync_live = False
            self._turn = "swap"

            self.frame_timer.start(VSYNC_WAIT_MS)
            return

        if self.vsync_ok():
            self._vsync_live = True

            if self._vblank_ok():
                self._vblank.want()
            else:
                self.windowHandle().requestUpdate()

            # The watchdog: a compositor that stops calling back (a window
            # it has stopped showing) leaves the timer to carry on.
            self.frame_timer.start(VSYNC_WAIT_MS)
            return

        self._vsync_live = False
        self._ft = None
        period = 1.0 / max(1.0, self.frame_rate())

        self._frame_due += period

        delay = self._frame_due - mono()

        if delay < -period:
            self._frame_due = mono() + period
            delay = period

        self.frame_timer.start(max(0, round(delay * 1000)))

    def vsync_ok(self) -> bool:
        """Whether the next step can wait for the compositor's frame callback:
        Wayland, at the refresh rate, while moving, after a step that asked
        for a frame."""
        return ((QApplication.platformName().startswith("wayland") or self._vblank_ok())
                and self.paced_ok())

    def _vblank_ok(self) -> bool:
        """Windows: the display's vertical blank is being heard (win_vblank)."""
        return self.vblank != "off" and self._vblank is not None and self._vblank.ok()

    def apply_vblank(self) -> None:
        """Start or stop hearing the vertical blank, per the Frame timing
        setting; off leaves the window on its timer."""
        if os.name != "nt":
            return

        if self.vblank == "off":
            if self._vblank is not None:
                self._vblank.stop()

                self._vblank = None

                follow_log("frames", "vblank-off")

            return

        if self._vblank is None:
            self._vblank = WVB.VBlank(self)

            self._vblank.blank.connect(self._vblank_frame,
                                       Qt.ConnectionType.QueuedConnection)
            self._vblank.note.connect(lambda ev, kw: follow_log("frames", ev, **kw))

        if self._vsync_handle is not None:
            self._vblank.watch(int(self.winId()))

    def _vblank_frame(self, t: float) -> None:
        """One step on a Windows vertical blank at `t`, timed for the next
        blank after now: that is when DWM shows what this step draws."""
        if not self._vsync_live or self._vblank is None:   # turned off with a blank queued
            return

        self._vsync_live = False
        now = mono()
        period = 1.0 / max(1.0, self._vblank.hz or self._refresh_hz)
        self._ft = t + period * max(1, math.ceil((now - t) / period))

        if FTR.ON:
            FTR.mark("vblank", self._ft)

        try:
            self.tick()
        finally:
            self._next_frame()

    def paced_ok(self) -> bool:
        """Whether the next step may wait on the display rather than the
        timer, on any platform: a window hooked, a step that asked for a
        frame, and frames wanted at the screen's own rate."""
        if self._vsync_handle is None or self._vsync_handle is not self.windowHandle():
            return False

        return (self._idle_frames == 0
                and abs(self.eff_hz - self._refresh_hz) < 0.5
                and self.frame_rate() >= self.eff_hz)

    def _vsync_frame(self) -> None:
        """One step on the frame callback, timed on the refresh grid
        (frame_clock.grid_step)."""
        self._vsync_live = False

        self._listen(mono())

        self._ft, self._vsync_cb = FCK.grid_step(
            self._ft, self._vsync_cb, mono(), 1.0 / max(1.0, self._refresh_hz))

        if FTR.ON:
            FTR.mark("cb", self._ft)

        try:
            self.tick()
        finally:
            self._next_frame()

    # A frame under a cap (stride), by what it waits for: "swap", the last one handed
    # over; "callback", that one shown; "wait", its turn after that (FCK.Aim).
    _turn = None
    _turn_ft = 0.0                      # the time the waiting frame is for
    _turn_grid = None                   # the last callback, on the refresh grid
    _turn_window = None                 # the native window those callbacks are for

    def stride(self) -> int:
        """Every how many refreshes a frame is due under a cap that divides the
        refresh, on Wayland with a GPU canvas; else 0. Windows: held_every."""
        if (self.gl_canvas is None or GC.swap_unpaced() or self._idle_frames
                or self._vsync_handle is None
                or self._vsync_handle is not self.windowHandle()
                or self.frame_rate() < self.eff_hz
                or not QApplication.platformName().startswith("wayland")):
            return 0

        n = FCK.stride_of(self._refresh_hz, self.eff_hz)

        return n if n > 1 else 0

    def _stride_ask(self) -> None:
        """The last frame is handed over: hear when it is shown, from the
        window it was swapped onto."""
        w = getattr(self.gl_canvas, "_surface", None) or self.windowHandle()

        if w is not self._turn_window:
            self._turn_window = w

            w.installEventFilter(self._vsync_filter)

        self._turn = "callback"

        w.requestUpdate()
        self.frame_timer.start(VSYNC_WAIT_MS)

    def _stride_frame(self) -> None:
        """The last frame is shown: the next begins at its turn (_frame). Not
        listened to (_listen): these come at the cap, not the screen's rate."""
        self._turn = None
        now, period = mono(), 1.0 / max(1.0, self._refresh_hz)
        last, n = self._vsync_cb, self.stride()

        if n and last is not None and 0.0 <= now - last < FCK.NO_REFRESH * period:
            # Answered at once, with no refresh behind it: waited out.
            self.frame_timer.start(max(1, round((last + n * period - now) * 1000)))
            return

        gap = None if last is None else round((now - last) / period)
        self._turn_grid, self._vsync_cb = FCK.grid_step(self._turn_grid, last, now, period)

        if not n:                       # the cap went meanwhile
            self.frame_timer.start(0)
            return

        self._turn, self._turn_ft = "wait", self._turn_grid + (n - 1) * period

        if FTR.ON:
            FTR.mark("cb", self._turn_ft)

        self.frame_timer.start(round(self._aim.wait(n, gap) * period * 1000))

    def ahead_ok(self) -> bool:
        """Whether to draw a frame ahead on the swap (see _ahead_frame): GPU
        canvas only, where the swap waits for the display; "auto" where
        tested, "on" anywhere else. Windows draws ahead on the vertical
        blank instead (held_ok)."""
        if (self.gl_canvas is None or self.frame_ahead == "off"
                or self._ahead_broken or GC.swap_unpaced()):
            return False

        return self.frame_ahead == "on" or self.ahead_tested()

    def _held_note(self, v: str) -> str:
        """The Draw ahead row's note on Windows, where it is held_ok's."""
        c = self.gl_canvas

        if not self.held_wanted():
            return "auto · untested here, off"

        if getattr(c, "held_failed", False):
            return f"{v} · failed, off"

        if not getattr(c, "held", False):
            return f"{v} · starting"

        if self.vblank == "off":
            return f"{v} · needs Frame timing"

        if not self._vblank_ok():
            vb = self._vblank

            return (f"{v} · checking" if vb is not None and not vb.broken
                    else f"{v} · no blank, off")

        n = self.held_every()

        if not n:
            return f"{v} · cap must divide {1.0 / self._blank_period():.0f}"

        if n == 1:
            return f"{v} · every blank"

        return f"{v} · every {n}{ {2: 'nd', 3: 'rd'}.get(n, 'th')} blank"

    @staticmethod
    def ahead_tested() -> bool:
        plat = QApplication.platformName() or ""

        return bool(GC.TESTED) and plat.startswith(GC.TESTED)

    def ahead_here(self) -> bool:
        """Whether drawing ahead can run in this window at all: the GPU canvas,
        and frames at the screen's own rate (a cap below it stays on the
        timer). For the menu, which should not flicker with every pause the
        way paced_ok does."""
        return (self.gl_canvas is not None and not self._ahead_broken
                and abs(self.eff_hz - self._refresh_hz) < 0.5)

    def held_wanted(self) -> bool:
        """Whether the GPU canvas is made `held` (GC.GpuCanvas): Draw ahead
        where the swap does not wait for the display -- Windows -- on, or
        auto where tested."""
        return (GC.swap_unpaced() and self.frame_ahead != "off"
                and (self.frame_ahead == "on" or self.ahead_tested()))

    def _blank_period(self) -> float:
        hz = (self._vblank.hz if self._vblank is not None and self._vblank.hz
              else self._refresh_hz)

        return 1.0 / max(1.0, hz)

    def held_every(self) -> int:
        """Every how many blanks a frame drawn ahead goes up: the refresh over
        the frame rate, where that is a whole number (a 120 cap at 240Hz: 2);
        else 0, and the timer paces."""
        hz = 1.0 / self._blank_period()
        n = round(hz / max(1.0, self.eff_hz))

        return n if n >= 1 and abs(hz / n - self.eff_hz) < 0.5 else 0

    def held_ok(self) -> bool:
        """Whether the next step draws ahead on the vertical blank (Windows;
        see _held_put): a held canvas, the blank heard, the window hooked,
        a step that asked for a frame, and a frame rate that divides the
        refresh."""
        c = self.gl_canvas

        if c is None or not c.held or not self._vblank_ok():
            return False

        if self._vsync_handle is None or self._vsync_handle is not self.windowHandle():
            return False

        return (self._idle_frames == 0 and self.frame_rate() >= self.eff_hz
                and self.held_every() > 0)

    def _held_grid(self, t: float) -> float | None:
        """The last blank at or before `t`, on DWM's grid (win_vblank)."""
        g = self._vblank.grid() if self._vblank is not None else None

        if g is None:
            return None

        last, period = g

        return last + period * math.floor((t - last) / period)

    def _held_cost(self) -> float:
        """How long a frame drawn ahead takes from its turn to its swap coming
        back (_held_put to _ahead_frame): the median of the last HELD_COSTS,
        half a refresh until there are a few."""
        period = self._blank_period()
        c = self._held_costs

        if len(c) < 5:
            return period / 2

        return min(2.0 * period, sorted(c)[len(c) // 2])

    def _held_pace(self, gap: float) -> None:
        """A frame drawn ahead landed `gap` refreshes after the one before: the stride
        (HELD_FITS)."""
        now = mono()
        size = (self.width(), self.height())

        if size != self._held_size:                 # another size, another cost: judged again
            self._held_size = size
            self._held_gaps, self._held_try_wait = [], HELD_TRY_S
            self._held_warm = now + HELD_WARM_S

            if self._held_stride > 1:
                self._held_try_at = now

        if self._held_stride > 1:
            if now >= self._held_try_at:
                self._held_stride, self._held_warm, self._held_gaps = 1, now + HELD_WARM_S, []

            return

        if now < self._held_warm:
            return

        if not 0.5 < gap < 3 * HELD_STRIDE_MOST:    # a pause or a seek: nothing to go by
            return

        self._held_gaps.append(round(gap))
        if len(self._held_gaps) < HELD_JUDGE:
            return

        got = sorted(self._held_gaps)
        self._held_gaps = []
        need = min(HELD_STRIDE_MOST, got[math.ceil(HELD_FITS * len(got)) - 1])

        if need <= 1:
            self._held_try_wait = HELD_TRY_S

            return

        mean = sum(got) / len(got)
        tried = self._held_try_at > 0.0 and now - self._held_try_at < 2 * HELD_TRY_MOST
        self._held_try_wait = (min(HELD_TRY_MOST, self._held_try_wait * 2) if tried
                               else HELD_TRY_S)
        self._held_try_at = now + self._held_try_wait
        self._held_stride = need

        follow_log("frames", "held-stride", stride=need, mean_gap=round(mean, 2),
                   next_try_s=round(self._held_try_wait, 1))

    def _pacer_at(self, at: float) -> None:
        if self._pacer is None:
            self._pacer = WVB.Pacer(self)

            self._pacer.due.connect(self._held_put, Qt.ConnectionType.QueuedConnection)
            QApplication.instance().aboutToQuit.connect(self._pacer.stop)

        self._pacer.at(at)

    def _held_put(self, at: float) -> None:
        """Windows' Draw ahead: the frame drawn ahead handed over at `at` --
        its due blank, plus half a refresh, less what the hand-over takes
        (_held_cost) -- so that its swap comes back mid-refresh and DWM takes
        it at the next blank, whatever the paint cost. A copy, so the GUI
        thread is free again at once. The swap does not wait for the display
        here, so it cannot say when, as it does on Wayland; the next frame is
        drawn once it is back (_ahead_frame -> _held_step), for n refreshes
        later (held_every), and has until its own turn to be done."""
        if self._held != "wait" or at != self._held_at:
            return                              # the watchdog went first, or an old turn

        c = self.gl_canvas

        if c is None:
            return

        # Before present(), which composes and swaps there and then: its swap
        # signal is queued to _ahead_frame, which tells it from older ones by
        # this count having moved on.
        self._held, self._held_shown, self._held_from = "swap", c.shown, at

        if FTR.ON:
            FTR.mark("shown", at)

        self.frame_timer.start(VSYNC_WAIT_MS)           # the swap's watchdog
        if not c.present():
            self._held = None

            self.frame_timer.start(0)

    def _held_step(self, due: float) -> None:
        """One step drawn ahead into the canvas's own framebuffer, for the
        refresh from the blank at `due`; timed for when DWM shows it, the
        blank after (as _vblank_frame)."""
        self._held = None
        self._held_due = due
        self._ft = due + self._blank_period()

        if FTR.ON:
            FTR.mark("held", self._ft)

        self._drawing_ahead = True

        try:
            self.tick()
        finally:
            self._drawing_ahead = False

            self._next_frame()

    def _ahead_frame(self) -> None:
        """One step as soon as the last frame is swapped, for the refresh
        after, so it is committed the moment the next callback comes; timed
        one period later. On Windows, the swap of a frame drawn ahead
        (_held_put): its cost is noted, and the next is drawn."""
        if self._held == "swap":
            c = self.gl_canvas

            if c is not None and c.shown == self._held_shown:
                return                          # a swap from before it went up

            self._held_costs.append(c.swapped_at - self._held_from if c is not None
                                    and c.swapped_at > self._held_from
                                    else mono() - self._held_from)

            prev, self._held_prev = self._held_prev, self._held_due

            if prev is not None and HELD_STRIDE_ON:
                self._held_pace((self._held_due - prev) / self._blank_period())

            self._held_step(self._held_due
                            + max(1, self.held_every(), self._held_stride) * self._blank_period())
            return

        if self._turn == "swap":
            self._stride_ask()
            return

        if not self._ahead_live:
            return

        self._ahead_live = False
        now = mono()

        self._listen(now)

        period = 1.0 / max(1.0, self._refresh_hz)
        # A swap that does not wait would run this as fast as a step and a
        # paint take -- 3ms of a 4.2ms refresh at 240Hz, so no single gap
        # gives it away. The rate does: AHEAD_GIVE_UP swaps in a row coming
        # faster than the screen refreshes mean they are not paced here, and
        # the session goes back to the frame callback or the timer.
        sw = self._ahead_swaps

        if sw and now - sw[-1] > 4 * period:
            sw.clear()                      # a gap: idle, or the watchdog

        sw.append(now)
        if (len(sw) == sw.maxlen
                and (sw[-1] - sw[0]) / (len(sw) - 1) < AHEAD_PACED * period):
            self._ahead_broken = True

            follow_log("frames", "ahead-gave-up",
                       gap_ms=round((sw[-1] - sw[0]) / (len(sw) - 1) * 1000, 2),
                       hz=round(self._refresh_hz, 2), rate_from=self._rate_from)

        self._ag, self._ag_cb = FCK.grid_step(self._ag, self._ag_cb, now,
                                              period)
        self._ft = self._ag + period

        if FTR.ON:
            FTR.mark("ahead", self._ft)

        try:
            self.tick()
        finally:
            self._next_frame()

    def _listen(self, now: float) -> None:
        """Hear one frame callback -- or one swap, which waits on one -- and,
        every FCK.HEARD_AFTER of them, ask whether they are coming at the
        rate of the screen the frames are being timed for. Where they are
        plainly another screen's, that screen's rate is the one used, until
        Qt next says the window has changed screens. See FCK.heard_refresh.
        """
        last, self._heard_at = self._heard_at, now

        if last is None or not 0.0 < now - last < 0.1:
            return

        gaps = self._heard_gaps

        gaps.append(now - last)
        if len(gaps) < FCK.HEARD_AFTER:
            return

        screens = QApplication.screens()
        hz = FCK.heard_refresh(gaps, [s.refreshRate() for s in screens],
                               self._refresh_hz)

        gaps.clear()
        if hz is None:
            return

        cost = self._paint_cost

        if hz < self._refresh_hz and cost > HEARD_SLOW_COST / self._refresh_hz:
            # Frames that take longer to draw than this screen's period come
            # slower than its refresh on their own: that says nothing of the
            # screen. Taken as one, a 240Hz panel next to a 60Hz one was
            # judged the 60Hz one whenever a frame cost ~14ms, and capped.
            follow_log("frames", "heard-ignored", hz=hz, was=self._refresh_hz,
                       paint_ms=round(cost * 1000, 2))
            return

        self._heard_screen = next(s for s in screens if s.refreshRate() == hz)

        follow_log("frames", "heard", hz=hz, was=self._refresh_hz,
                   screen=self._heard_screen.name())
        self._ahead_swaps.clear()           # timed against the wrong period
        self.retune_frames()

    def frame_now(self) -> float:
        """The time the frame being made is for -- see _vsync_frame. The wall
        clock wherever frames are not paced by the compositor. Never earlier
        than it has said before: the grid can be half a period ahead of the
        wall clock when the timer takes over again, and a spring handed a
        step backwards moves backwards."""
        t = self._ft if self._ft is not None else mono()

        if t < self._ft_floor:
            t = self._ft_floor

        self._ft_floor = t

        return t
