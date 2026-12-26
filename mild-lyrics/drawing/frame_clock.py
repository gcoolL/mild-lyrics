"""A window's animation stepped once per refresh: frame callbacks where the
platform paces them, a PreciseTimer elsewhere; `now()` sits on the refresh
grid."""

from __future__ import annotations

import time

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer
from PyQt6.QtWidgets import QApplication

from .frame_lock import Lock

WAIT_MS = 50          # the timer behind a frame callback that never comes
IDLE_HZ = 30.0        # nothing moving: what the editor always ran at
HIDDEN_HZ = 10.0
WOKEN_FOR = 1.0       # seconds of full rate after any input
AHEAD_HZ = 100.0      # slower than this a refresh has room for a paint begun at its callback

WAKE_EVENTS = frozenset({
    QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
    QEvent.Type.MouseButtonRelease, QEvent.Type.Wheel, QEvent.Type.KeyPress,
    QEvent.Type.KeyRelease, QEvent.Type.Resize})


def mono() -> float:
    """The one clock every elapsed-time reading in both programs uses: NOT
    time.monotonic, which moves in 15.6ms steps on Windows under CPython 3.12
    and earlier. Why: docs/notes/mild-lyrics/drawing/frame_clock.md."""
    return time.perf_counter()


# A callback this soon after the last one, in refreshes, has no refresh
# behind it. KWin's real ones were measured 3ms apart at the closest, at 240Hz.
NO_REFRESH = 0.25


def grid_step(ft, last_cb, now: float, period: float) -> tuple:
    """(frame time, last callback) for a callback at `now`: whole refreshes
    counted from the last callback; an instant answer counts nothing; kept
    near the wall clock."""
    if ft is None or last_cb is None or not 0.0 <= now - last_cb < 8 * period:
        return now, now

    if now - last_cb < NO_REFRESH * period:
        return ft, last_cb

    n = max(1, round((now - last_cb) / period))

    ft += n * period

    ahead = ft - now

    if ahead > 1.5 * period:
        ft -= period * max(1, round((ahead - 0.5 * period) / period))
    elif ahead < -period:
        ft += period * max(1, round(-ahead / period))

    return ft, now


# Callbacks to hear before naming the screen they come from, and how far off
# a screen's period they can run and still be taken for it.
HEARD_AFTER = 32
HEARD_NEAR = 0.1


def heard_refresh(gaps, rates, current: float) -> float | None:
    """The refresh the compositor is calling back at, where plainly not
    `current`, from the middle half of the callback `gaps`; None when they
    agree or cannot tell."""
    gaps = sorted(g for g in gaps if g > 0)

    if len(gaps) < HEARD_AFTER or current <= 0:
        return None

    q = len(gaps) // 4
    mid = gaps[q:len(gaps) - q]
    gap = sum(mid) / len(mid)

    if abs(gap * current - 1.0) <= HEARD_NEAR:
        return None

    rates = [r for r in rates if r > 0]
    near = [r for r in rates if abs(gap * r - 1.0) <= HEARD_NEAR]

    if near:
        best = min(near, key=lambda r: abs(gap * r - 1.0))
    elif gap * current >= 1.0 - HEARD_NEAR:
        return None
    else:
        could = [r for r in rates if gap * r >= 1.0 - HEARD_NEAR]

        if not could:
            return None

        best = min(could)

    return None if abs(best - current) < 0.5 else best


# The most refreshes between two frames that callbacks are counted for; further
# apart, what a timer is off by does not show.
STRIDE_MOST = 4


def stride_of(hz: float, rate: float) -> int:
    """How many refreshes apart frames at `rate` are on a screen at `hz`; 0
    where that is no whole number, or past STRIDE_MOST: a timer paces those."""
    n = round(hz / max(1.0, rate))

    return n if 1 <= n <= STRIDE_MOST and abs(hz / n - rate) < 0.5 else 0


class Aim:
    """When to begin a frame shown every `n`th refresh, in refreshes after the
    callback of the one before: later once one was shown early, earlier once
    late, so what a paint takes lands on the same refresh."""

    STEP = 0.08

    def __init__(self) -> None:
        self.n = 0
        self.at = 0.0

    def wait(self, n: int, gap: int | None) -> float:
        """`gap`: how many refreshes after the frame before the last was shown."""
        if n != self.n:
            self.n, self.at = n, (n - 1) * 0.5
        elif gap is not None and gap < n:
            self.at = min(n - 0.25, self.at + self.STEP)
        elif gap is not None and n < gap <= 2 * n:
            self.at = max(0.0, self.at - self.STEP)

        return self.at


class FrameClock(QObject):
    """Calls `step()` once per refresh while `busy()` says something moves.

    `window` is the top-level widget the frames are shown in. Read `now()`
    inside a step for the time that step is for. `cap` is the most frames a
    second, 0 for the screen's rate, or a function asked it before each
    frame (the editor's differs while the song plays). `ahead` says whether
    frames may begin before their callback, not to be late (Lock).
    """

    def __init__(self, window, step, busy=None, cap=0.0, ahead=None) -> None:
        super().__init__(window)

        self.window = window
        self.step = step
        self.busy = busy or (lambda: True)
        self.cap = cap
        self.hz = 60.0
        self._ft = None
        self._grid = None           # the last callback, on the refresh grid
        self._cb = None
        self._turn = None           # a capped frame's time, waiting for its turn (Aim)
        self._aim = Aim()
        self.ahead = ahead or (lambda: False)
        self.lock = Lock()
        self._led = [0, 0]          # frames begun by the lock, and by a callback
        self._begun = None          # (when to begin, for which callback) of the frame waited for
        self._began = 0.0
        self._listening = False     # a callback asked for, only to be heard
        self._flushed = False       # the window was drawn since the last step
        self._floor = 0.0
        self._live = False
        self._painting = False      # stepped; armed again once that is painted
        self._handle = None
        self._screen = None
        self._woke = 0.0
        self._due = mono()
        self.timer = QTimer(self)

        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timer_step)

        app = QApplication.instance()

        if app is not None:
            app.installEventFilter(self)

    # ------------------------------------------------------------- reading
    def now(self) -> float:
        t = self._ft if self._ft is not None else mono()

        if t < self._floor:
            t = self._floor

        self._floor = t

        return t

    def lag(self) -> float:
        """How far the frame's time is from this moment: what to add to a
        clock read now to have it at the frame's time."""
        return self.now() - mono()

    def told(self) -> dict:
        """How the lock did since this was last asked, for follow.log."""
        k, (led, other) = self.lock, self._led
        got = {"ahead": round(led / max(1, led + other), 2), "handed_ms": round(k.phase * 1000, 2),
               "cost_ms": round(k.usual * 1000, 2), "shown": dict(sorted(k.gaps.items())), "fits": round(k.fits(), 2)}
        self._led, k.gaps = [0, 0], {}

        return got

    def raw(self) -> dict:
        """The last seconds' callbacks, asks and frames as they came, in ms, for follow.log:
        what the lock's guesses can be tried on for a screen they do not fit."""
        got = self.lock.raw
        out: dict = {}

        if not got:
            return out

        t0 = got[0][1]

        for what, at in got:
            out.setdefault(what, []).append(round((at - t0) * 1000, 2))

        return out

    # ------------------------------------------------------------- running
    def start(self) -> None:
        self._due = mono()

        self.timer.start(0)

    def stop(self) -> None:
        self.timer.stop()

        self._live = self._listening = False
        self._turn = self._begun = self.lock.asked = None

    def wake(self) -> None:
        """Something happened: full rate for a while, starting now."""
        self._woke = mono()

        if self._live or self._turn is not None or self._begun is not None:
            return

        if self.timer.remainingTime() > 1000.0 / max(1.0, self.hz) + 2.0:
            self._due = mono()

            self.timer.start(0)

    def _hook(self) -> None:
        """Follow the window's native handle and screen, which change."""
        wh = self.window.windowHandle()

        if wh is not None and wh is not self._handle:
            self._live = False
            self._handle = wh

            wh.installEventFilter(self)
            wh.screenChanged.connect(lambda *_: self._retune())

        scr = self.window.screen()

        if scr is not self._screen:
            self._screen = scr

            self._retune()

    def _retune(self) -> None:
        scr = self.window.screen() or QApplication.primaryScreen()
        hz = scr.refreshRate() if scr is not None else 0.0
        self.hz = hz if hz > 0 else 60.0

    def _showing(self) -> bool:
        w = self.window

        if w.isHidden() or w.isMinimized():
            return False

        wh = w.windowHandle()

        return wh is None or wh.isExposed()

    def rate(self) -> float:
        if not self._showing():
            return HIDDEN_HZ

        cap = self.cap() if callable(self.cap) else self.cap
        full = min(self.hz, cap) if cap > 0 else self.hz

        if self.busy() or mono() - self._woke < WOKEN_FOR:
            return full

        return min(full, IDLE_HZ)

    def _vsync_ok(self) -> bool:
        # Only while something moves: a step that repaints nothing commits
        # nothing, and Qt answers requestUpdate at once -- see grid_step.
        return (self._handle is not None
                and self._handle is self.window.windowHandle()
                and QApplication.platformName().startswith("wayland")
                and stride_of(self.hz, self.rate()) > 0
                and self.busy())

    def _arm(self) -> None:
        self._painting = False

        self._hook()
        if self._vsync_ok():
            n = stride_of(self.hz, self.rate())

            # A capped one's callback comes when the compositor gets to it, not on the grid: Aim.
            if n == 1 and self.hz >= AHEAD_HZ and self.ahead() and self._flushed and self.lock.fresh(mono()):
                self._listening = True

                self._handle.requestUpdate()
                self.lock.ask(mono())

                self.lock.shown(self.window.isFullScreen())

                self._begun = self.lock.next(mono())

                self.timer.start(max(0, int((self._begun[0] - mono()) * 1000)))
                return

            self._live = True

            self._handle.requestUpdate()
            self.lock.ask(mono())
            self.timer.start(WAIT_MS)
            return

        self._live = False
        self._ft = self._grid = None
        period = 1.0 / max(1.0, self.rate())

        self._due += period

        delay = self._due - mono()

        if delay < -period:
            self._due = mono() + period
            delay = period

        self.timer.start(max(0, round(delay * 1000)))

    def _timer_step(self) -> None:
        if self._painting:
            self._painting = False

            if self._began:
                self.lock.spent(self._began, mono())

            self._arm()
            return

        if self._begun is not None:
            (at, self._ft), self._begun = self._begun, None

            self._led[0] += 1

            self.lock.busy = mono()

            self.lock.note("led", at)

            left = at - self.lock.busy

            if left > 0.0001:           # the timer counts whole ms
                time.sleep(min(left, 0.001))

            self._stepped()
            return

        if self._turn is not None:
            self._ft, self._turn = self._turn, None

            self._stepped()
            return

        self._ft = self._grid = None

        try:
            self.step()
        finally:
            self._arm()

    def _vsync_step(self) -> None:
        """One step on the frame callback, timed on the refresh grid; under a
        cap, at its turn after it."""
        self._live = False

        now, period = mono(), 1.0 / max(1.0, self.hz)

        if self._flushed and stride_of(self.hz, self.rate()) == 1:
            self.lock.hear(now, period, self._painting)

        if self._cb is not None and 0.0 <= now - self._cb < NO_REFRESH * period:
            # Answered at once: the last step painted nothing, so no frame is on
            # its way to wait for. Asked again now it would only spin.
            self.timer.start(max(1, round((self._cb + period - now) * 1000)))
            return

        gap = None if self._cb is None else round((now - self._cb) / period)
        self._grid, self._cb = grid_step(self._grid, self._cb, now, period)
        n = stride_of(self.hz, self.rate())

        if n > 1:
            self._turn = self._grid + (n - 1) * period

            self.timer.start(round(self._aim.wait(n, gap) * period * 1000))
            return

        self._ft = self._grid
        self.lock.busy = mono()

        self._led[1] += 1

        self._stepped()

    def _stepped(self) -> None:
        self._began, self._flushed = mono(), False

        try:
            self.step()
        finally:
            self.lock.done = mono()     # busy until now: a callback read next waited for it

            # Asked for before the paint is handed over, the next callback comes
            # at once and is a second step for the same refresh.
            self._painting = True

            self.timer.start(0)

    def eventFilter(self, obj, ev) -> bool:               # noqa: N802 (Qt name)
        kind = ev.type()

        if kind == QEvent.Type.UpdateRequest:
            if obj is self.window:
                self._flushed = True
            elif self._listening and obj is self._handle:
                self._listening = False

                self.lock.hear(mono(), 1.0 / max(1.0, self.hz), self._painting)
                return True
            elif self._live and obj is self._handle:
                self._vsync_step()
                # Ours, so it stops here: let through, Qt repaints the whole
                # top-level widget on every step.
                return True
        elif kind in WAKE_EVENTS:
            self.wake()

        return False
