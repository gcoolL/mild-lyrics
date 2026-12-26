"""Find an output's delay by ear: a click plays through the editor's own
output, you tap along, and where the taps land against the clicks (on the
editor's clock without the hand-set delay) is the delay to set. A dot that
flashes on the clicks as the delay places them checks it by eye. Notes:
docs/notes/editor/audio/calibrate.md."""

from __future__ import annotations

import array
import math
import os
import pathlib
import statistics
import tempfile
import wave

from PyQt6.QtCore import QEvent, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import keys as K
from ..widgets import keytime, theme as T
from ..player import LocalPlayer

RATE = 48000
PERIOD = 0.75       # seconds between clicks: 80 a minute
LEAD = 1.0          # silence before the first click, while the output opens
CLICKS = 160        # two minutes of them; a take needs about twenty seconds
EARLY = 0.15        # a delay is read in [-EARLY, PERIOD - EARLY)
WARM = 4            # first taps left out, while the hand finds the beat
WANT = 16           # taps counted after those
STRAY = 0.10        # a tap this far from the others' middle is left out
SCATTERED = 0.035   # past this spread the result is said to be unsure
FLASH = 0.07        # how long the check dot stays lit
CLICK_HZ = (1760.0, 2640.0)     # a beat, the first of four


def click_file() -> pathlib.Path:
    """The click track (written once, in the temp folder): a short tone at
    LEAD + k * PERIOD, its first sample on the beat."""
    p = pathlib.Path(tempfile.gettempdir()) / "ttml-editor-click-1.wav"

    if p.exists():
        return p

    n = int((LEAD + CLICKS * PERIOD + 1.0) * RATE)
    out = array.array("h", bytes(2 * n))
    shapes = [_click(hz) for hz in CLICK_HZ]

    for k in range(CLICKS):
        at = int(round((LEAD + k * PERIOD) * RATE))
        one = shapes[1 if k % 4 == 0 else 0]
        out[at:at + len(one)] = one

    tmp = p.with_name(f"{p.stem}.{os.getpid()}.part")

    with wave.open(str(tmp), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(out.tobytes())

    os.replace(tmp, p)
    return p


def _click(hz: float) -> array.array:
    """40 ms of tone: up in half a millisecond, then dying away."""
    n = int(0.040 * RATE)
    rise = 0.0005 * RATE

    return array.array("h", (
        int(32767 * 0.3 * min(1.0, i / rise) * math.exp(-i / (0.008 * RATE))
            * math.sin(2 * math.pi * hz * i / RATE))
        for i in range(n)))


def off_beat(at: float) -> float | None:
    """How far a tap at clock time `at` falls after the click it is for, in
    [-EARLY, PERIOD - EARLY); None before the clicks begin."""
    if at < LEAD - EARLY:
        return None

    return (at - LEAD + EARLY) % PERIOD - EARLY


def estimate(errs: list[float]) -> tuple[float, float] | None:
    """(delay, spread) in seconds from the taps' offsets, or None when too few
    agree. Read round the beat, so a delay near the edge of the window does
    not split the taps in two; the spread is a robust standard deviation."""
    if len(errs) < 3:
        return None

    ang = [2 * math.pi * e / PERIOD for e in errs]
    mid = math.atan2(sum(map(math.sin, ang)), sum(map(math.cos, ang)))
    centre = mid / (2 * math.pi) * PERIOD
    near = [centre + (e - centre + PERIOD / 2) % PERIOD - PERIOD / 2
            for e in errs]
    m = statistics.median(near)
    kept = [e for e in near if abs(e - m) <= STRAY]

    if len(kept) < max(3, (len(near) + 1) // 2):
        return None

    m = statistics.median(kept)
    spread = 1.4826 * statistics.median(abs(e - m) for e in kept)
    m = (m + EARLY) % PERIOD - EARLY

    return m, spread


def _host(w):
    """The editor window over `w`: the first parent holding a player."""
    while w is not None:
        if hasattr(w, "player") and hasattr(w, "say"):
            return w

        w = w.parent()

    return None


class _Pad(QLabel):
    """Where taps land: Space while it has the focus, or a click on it."""

    def __init__(self, tapped) -> None:
        super().__init__()

        self._tapped = tapped

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        self.setMinimumHeight(T.px(120))
        self.setStyleSheet(
            f"QLabel {{ border: 1px solid {T.LINE}; border-radius: {T.px(12)}px;"
            f" font-size: {T.px(16)}px; padding: {T.px(12)}px; }}"
            f" QLabel:focus {{ border-color: {T.LEAD}; }}")

    def event(self, ev) -> bool:                            # noqa: N802
        # Space is a tap here, never a shortcut.
        if ev.type() == QEvent.Type.ShortcutOverride and \
                ev.key() == Qt.Key.Key_Space:
            ev.accept()
            return True

        return super().event(ev)

    def keyPressEvent(self, ev) -> None:                    # noqa: N802
        if ev.key() == Qt.Key.Key_Space:
            if not ev.isAutoRepeat():
                self._tapped(True)

            return

        super().keyPressEvent(ev)

    def mousePressEvent(self, ev) -> None:                  # noqa: N802
        self.setFocus()
        self._tapped(False)


class _Dot(QWidget):
    def __init__(self) -> None:
        super().__init__()

        self.lit = False

        self.setFixedSize(T.px(28), T.px(28))

    def paintEvent(self, _ev) -> None:                      # noqa: N802
        p = QPainter(self)

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(T.LEAD) if self.lit else QColor(T.LINE))
        p.drawEllipse(self.rect().adjusted(2, 2, -2, -2))
        p.end()


class Calibrate(QDialog):
    """The click, the taps and the check. `value()` is the delay in ms."""

    def __init__(self, parent=None, ms: float = 0.0) -> None:
        super().__init__(parent)
        self.setWindowTitle("Calibrate output delay")

        self.phase = "idle"             # idle, taps, check
        self.errs: list[float] = []
        self.got: tuple[float, float] | None = None
        self.redo = False               # the last take was too scattered
        host = _host(parent)
        self.host = host
        self.player = LocalPlayer(self)
        self.player.hand = False        # measured without what is being set
        main = getattr(host, "player", None)

        if isinstance(main, LocalPlayer):
            self.player.use_device(main.out.device())

            vol = main.volume()
        else:
            vol = float(K.config().get("volume", 0.9))

        self.player.set_volume(vol)

        self.keys = keytime.KeyClock(self)

        box = QVBoxLayout(self)
        out = QLabel(f"Plays to: <b>{self.player.out_name() or 'the default output'}</b>")

        box.addWidget(out)

        how = QLabel(
            "Press Start, then tap Space on each click as you hear it. Tap "
            "with the beat, the way you would tap along to a song, not as a "
            "reaction to it. Nothing on screen moves in time with the clicks "
            "while you tap, so only your ears can lead.")

        how.setWordWrap(True)
        box.addWidget(how)

        self.pad = _Pad(self.tap)

        box.addWidget(self.pad)

        self.result = QLabel("")

        self.result.setWordWrap(True)
        box.addWidget(self.result)

        # A tapped result takes in the hand's own timing, Tap lag's job.
        self.zero_lag = QCheckBox("")

        self.zero_lag.setChecked(True)
        self.zero_lag.setToolTip("The delay found already includes your tap timing.")
        self.zero_lag.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.zero_lag.hide()
        box.addWidget(self.zero_lag)

        check = QHBoxLayout()
        self.dot = _Dot()

        check.addWidget(self.dot)

        self.spin = QDoubleSpinBox()

        self.spin.setRange(-100.0, 800.0)
        self.spin.setSingleStep(5.0)
        self.spin.setDecimals(0)
        self.spin.setSuffix(" ms")
        self.spin.setValue(float(ms))
        self.spin.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.spin.setFixedWidth(T.px(110))
        self.spin.valueChanged.connect(self._said_use)
        check.addWidget(self.spin)

        self.check_note = QLabel("")

        self.check_note.setWordWrap(True)
        check.addWidget(self.check_note, 1)
        box.addLayout(check)

        row = QHBoxLayout()
        self.start_btn = QPushButton("Start")

        self.start_btn.clicked.connect(self.start)

        self.check_btn = QPushButton("Check only")

        self.check_btn.setToolTip("Play the click and flash the dot with the "
                                  "number as it is, without tapping.")
        self.check_btn.clicked.connect(lambda: self.start(check=True))
        row.addWidget(self.start_btn)
        row.addWidget(self.check_btn)
        row.addStretch(1)

        cancel = QPushButton("Cancel")

        cancel.clicked.connect(self.reject)

        self.use_btn = QPushButton("")

        self.use_btn.setProperty("primary", "1")
        self.use_btn.clicked.connect(self.accept)
        row.addWidget(cancel)
        row.addWidget(self.use_btn)
        for b in (self.start_btn, self.check_btn, cancel, self.use_btn):
            b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            b.setAutoDefault(False)

        box.addLayout(row)

        self.tick = QTimer(self)

        self.tick.setTimerType(Qt.TimerType.PreciseTimer)
        self.tick.setInterval(4)
        self.tick.timeout.connect(self._tick)
        self._said_use()
        self._show()
        self.resize(T.px(520), self.sizeHint().height())

    # ------------------------------------------------------------- playing
    def start(self, check: bool = False) -> None:
        """From the top: taps (or straight to the check)."""
        main = getattr(self.host, "player", None)

        if main is not None and main is not self.player and main.playing():
            main.toggle()

        if not self.player.path:
            self.player.open(str(click_file()))

        self.errs, self.got, self.redo = [], None, False
        self.phase = "check" if check else "taps"

        self.player.seek(0.0)
        if not self.player.playing():
            self.player.toggle()

        self.tick.start()
        self.start_btn.setText("Start over")
        self.pad.setFocus()
        self._show()

    def _tick(self) -> None:
        p = self.player

        if not p.playing():
            lit = False
        else:
            if p.duration() and p.position() > p.duration() - 1.5:
                p.seek(LEAD - 0.5)      # round again

            heard = p.position() - self.spin.value() / 1000.0
            lit = (self.phase == "check" and heard >= LEAD - 0.01
                   and (heard - LEAD) % PERIOD < FLASH)

        if lit != self.dot.lit:
            self.dot.lit = lit

            self.dot.update()

    def tap(self, by_key: bool) -> None:
        waited = self.keys.waited() if by_key else 0.0

        if self.phase != "taps" or not self.player.playing():
            return

        off = off_beat(self.player.position() - waited)

        if off is None:
            return

        self.errs.append(off)

        counted = self.errs[WARM:]

        if len(counted) >= WANT:
            self.got = estimate(counted)

            if self.got is not None:
                self.spin.setValue(round(self.got[0] * 1000.0))

                self.phase = "check"
            else:
                self.errs, self.redo = [], True     # too scattered: again

        self._show()

    # ------------------------------------------------------------- saying
    def _show(self) -> None:
        n = len(self.errs)
        taps = self.phase == "taps"

        self.dot.setVisible(self.phase != "taps")
        self.check_note.setText(
            "The dot should flash with each click. If it comes early or "
            "late, nudge the number." if self.phase == "check" else
            "The delay set now. Check only flashes the dot with it."
            if self.phase == "idle" else "")
        self.spin.setEnabled(not taps)
        if self.phase == "idle":
            self.pad.setText("Press Start")
        elif taps and n < WARM:
            self.pad.setText(f"Tap here or press Space\n\nsettling in: {n} of {WARM}")
        elif taps:
            now = estimate(self.errs[WARM:])
            so_far = f"  ·  ≈ {now[0] * 1000:.0f} ms so far" if now else ""

            self.pad.setText(f"Tap here or press Space\n\n"
                             f"{n - WARM} of {WANT} counted{so_far}")
        else:
            self.pad.setText("Done tapping. Start over for another take.")

        if self.got is not None:
            ms, spread = self.got[0] * 1000.0, self.got[1] * 1000.0
            text = f"Delay ≈ <b>{ms:.0f} ms</b>, taps within ±{spread:.0f} ms."

            if self.got[1] > SCATTERED:
                text += (" That is a wide spread: another take, tapping on "
                         "the click rather than after it, may be closer.")

            self.result.setText(text)
        elif self.redo:
            self.result.setText("Those taps were too scattered to read. "
                                "Once more, on the beat.")
        else:
            self.result.setText("")

        lag = float(K.config().get("tap_lag_ms", 0.0) or 0.0)

        self.zero_lag.setText(f"Also set Tap lag to 0 (now {lag:.0f} ms)")
        self.zero_lag.setVisible(self.got is not None and lag != 0.0)

    def _said_use(self, *_a) -> None:
        self.use_btn.setText(f"Use {self.value():.0f} ms")

    def value(self) -> float:
        return float(self.spin.value())

    def zero_tap_lag(self) -> bool:
        """Whether Use should set Tap lag to 0 as well."""
        return not self.zero_lag.isHidden() and self.zero_lag.isChecked()

    # ------------------------------------------------------------- closing
    def done(self, r: int) -> None:                         # noqa: N802
        self.tick.stop()
        try:
            self.player.mp.stop()
            self.player.close()             # ffmpeg's writer thread, before the dialog goes
        except Exception:                                    # noqa: BLE001
            pass

        super().done(r)


def run(parent, ms: float = 0.0) -> tuple[float, bool] | None:
    """Show the calibration: (the delay chosen in ms, whether to set Tap lag
    to 0 too), or None if cancelled. Nothing is kept here: the settings
    window asking keeps both, the way it keeps its own controls."""
    dlg = Calibrate(parent, ms)

    try:
        if dlg.exec() == QDialog.DialogCode.Accepted:
            return dlg.value(), dlg.zero_tap_lag()

        return None
    finally:
        dlg.deleteLater()
