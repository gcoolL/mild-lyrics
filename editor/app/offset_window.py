"""Offset's window: a typed shift, or one measured from the audio or against Spotify's copy."""

from __future__ import annotations

import pathlib

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton,
    QVBoxLayout, QWidget,
)

from ..widgets import glass as G
from sound import audio_analysis as AA
from viewer.offset_fit import anchors_of, sung_spans
from ..start import _reason
from .common import _offset_lines, _spotify_said

WHOLE = "Whole song"


class OffsetWindow(QDialog):
    """How far to move which lines. Accepted, the answers are `rows` (empty for
    every line), shift() and warp()."""

    def __init__(self, owner) -> None:
        super().__init__(owner)

        self.owner = owner

        self.setWindowTitle("Offset")

        self.picked = owner.list.selected_rows()
        self.rows = list(self.picked)       # what it moves; empty for every line
        # By uid too: in a session, lines can move while this is open.
        self._ids = [(owner.doc.lines[i].uid, v) for i, v in self.picked]

        self._alive = True                  # the measuring may answer after it closed
        self._asked = False                 # the host, for everyone's lines
        self._delta = 0.0                   # what was measured last
        self._warp = None                   # spotify_match's warp, while its box is offered

        box = QVBoxLayout(self)

        self._reach(box)
        self._in_the_way_row(box)
        self._amount(box)
        self._answers(box)

        self.which.picked.connect(lambda _w: self.in_the_way())
        if owner.collab.active():
            self.in_the_way()

            watch = QTimer(self)

            watch.setInterval(300)
            watch.timeout.connect(self.in_the_way)
            watch.start()

    # ------------------------------------------------------------- the parts
    def _reach(self, box) -> None:
        n = len({i for i, _v in self.picked})

        self.some = "Selected line" if n == 1 else f"{n} selected lines"
        self.which = G.Segmented(([self.some] if self.picked else []) + [WHOLE],
                                 self.some if self.picked else WHOLE)

        box.addWidget(self.which, 0, Qt.AlignmentFlag.AlignLeft)

    def _in_the_way_row(self, box) -> None:
        """In a session: whose lines are in the way, and the way round it."""
        self.away = QWidget()
        lay = QHBoxLayout(self.away)

        lay.setContentsMargins(0, 0, 0, 0)

        self.whose = QLabel("")

        self.whose.setTextFormat(Qt.TextFormat.PlainText)
        self.whose.setWordWrap(True)
        lay.addWidget(self.whose, 1)

        self.take = QPushButton("")

        self.take.clicked.connect(self._take_all)
        lay.addWidget(self.take)
        self.away.hide()
        box.addWidget(self.away)

    def _amount(self, box) -> None:
        bar = QHBoxLayout()

        self.spin = QDoubleSpinBox()

        self.spin.setRange(-90.0, 90.0)
        self.spin.setDecimals(3)
        self.spin.setSingleStep(0.01)
        self.spin.setSuffix(" s")
        bar.addWidget(self.spin, 1)

        self.meas = QPushButton("Measure")

        self.meas.setToolTip("Measure the offset from the audio.")
        self.meas.clicked.connect(self._measure)
        bar.addWidget(self.meas)

        self.spot = QPushButton("Match Spotify")

        self.spot.setToolTip(
            "How far Spotify's copy of the song sits from the file these words "
            "were timed on. Have Spotify on this song (playing or paused): its "
            "own analysis of the track is lined up with the file. Nothing is played.")
        self.spot.clicked.connect(self._match_spotify)
        bar.addWidget(self.spot)

        self.use = QPushButton("Use")

        self.use.setEnabled(False)
        self.use.clicked.connect(lambda: self.spin.setValue(self._suggested()))
        bar.addWidget(self.use)
        box.addLayout(bar)

    def _answers(self, box) -> None:
        self.heard = QLabel("")

        self.heard.setProperty("hint", "1")
        self.heard.setWordWrap(True)
        box.addWidget(self.heard)

        self.stretch = QCheckBox("")

        self.stretch.setToolTip(
            "Spotify's copy plays at another speed: stretch every time to it "
            "(time × the factor + the shift in the box) instead of only shifting.")
        self.stretch.hide()
        self.stretch.stateChanged.connect(self._flip)
        box.addWidget(self.stretch)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                | QDialogButtonBox.StandardButton.Cancel)

        self.ok = btns.button(QDialogButtonBox.StandardButton.Ok)

        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        box.addWidget(btns)

    # ----------------------------------------------------------- the answers
    def ask(self) -> bool:
        """Show it. False if it was cancelled, or its lines were all deleted meanwhile."""
        ok = self.exec() == QDialog.DialogCode.Accepted
        self._alive = False

        self._find()

        gone = self.picked and self.which.value() == self.some and not self.rows

        return ok and not gone

    def shift(self) -> float:
        return round(self.spin.value(), 3)

    def warp(self) -> dict | None:
        return self._warp if self.stretch.isChecked() else None

    def _find(self) -> None:
        """Where the selected lines are by now."""
        at = {ln.uid: i for i, ln in enumerate(self.owner.doc.lines)}
        self.rows = ([(at[u], v) for u, v in self._ids if u in at]
                     if self.picked and self.which.value() == self.some else [])

    # ------------------------------------------------------------- a session
    def in_the_way(self) -> None:
        """Holds come and go while this is open."""
        self._find()

        collab = self.owner.collab
        held = collab.held([i for i, _v in self.rows] if self.rows else None)

        self.ok.setEnabled(not held)
        if held and not self.away.isVisible():
            self.away.show()
        elif not held and self.away.isVisible():
            self.away.hide()

            self._asked = False

        if held:
            host = collab.session.role == "host"

            self.whose.setText(f"Cannot move them yet: {held}.")
            self.take.setText("Edit everything" if host else
                              "Asked the host…" if self._asked else "Ask the host")
            self.take.setToolTip("Everyone else waits, and gets their lines "
                                 "back when you are done.")
            self.take.setEnabled(not self._asked)
            self.take.setVisible(collab.solo() is None or host)

    def _take_all(self) -> None:
        collab = self.owner.collab
        self._asked = collab.session is not None and collab.session.role != "host"
        said = collab.edit_everything()

        if said and not self._asked:
            self.heard.setText(said)

        self.in_the_way()

    # ----------------------------------------------------------- measuring it
    def _no_warp(self) -> None:
        self._warp = None

        self.stretch.hide()

    def _suggested(self) -> float:
        w = self._warp

        return float(w["at"]) if w and self.stretch.isChecked() else self._delta

    def _flip(self, _state) -> None:
        """The box's other answer in the spin, if it still holds this one's."""
        w = self._warp

        if w is None:
            return

        was = self._delta if self.stretch.isChecked() else float(w["at"])

        if abs(self.spin.value() - was) < 5e-4:
            self.spin.setValue(self._suggested())

    def _idle(self, on: bool) -> None:
        self.meas.setEnabled(on)
        self.spot.setEnabled(on)

    def _audio(self, missing: str) -> str:
        """The open audio file, or "" with `missing` said."""
        path = (self.owner.player.audio_path()
                or getattr(self.owner.wave, "_from", ""))

        if not path:
            self.heard.setText(missing)

        return path

    def _measure(self) -> None:
        """Hear the voice's lateness against these timings (AA.lyric_offset)."""
        path = self._audio("Open the audio file first — there is nothing to hear.")

        if not path:
            return

        owner = self.owner
        lines = _offset_lines(owner.doc, self.rows)
        held = getattr(owner, "_heard_rows", None)

        def job(_say):
            vr = held[1] if held and held[0] == path else AA.song_vocals(path)

            if vr:
                owner._heard_rows = (path, vr)

            return AA.lyric_offset(vr, sung_spans(lines), anchors_of(lines)) if vr else {}

        if owner.run(job, self._measured, lane="offset"):
            self._idle(False)
            self.heard.setText("Listening…")

    def _measured(self, res, err) -> None:
        if not self._alive:
            return

        self._idle(True)
        self._no_warp()
        if err or not res:
            few = f"needs {AA.OFFSET_MIN_ANCHORS}+ entries after a silence in these lines"

            self.heard.setText(f"Nothing heard — {_reason(err) or few}.")
            return

        d = self._delta = float(res["delta"])

        self.use.setEnabled(True)
        self.heard.setText(
            f"Heard {d:+.3f}s (peak {res['ratio']}× the next, halves "
            f"{res['spread']:.2f}s apart, {res['n']} entries) — "
            + ("sure." if res["sure"] else
               "within what it can tell apart from right; use with care."
               if abs(d) <= AA.OFFSET_NEAR else "not sure."))

    def _match_spotify(self) -> None:
        """Find how far Spotify's copy sits from the file (spotify_match)."""
        path = self._audio("Open the audio these words were timed on first — "
                           "it is what Spotify's copy is compared with.")

        if not path:
            return

        port = int(getattr(self.owner.args, "port", 9222) or 9222)

        def job(_say):
            from ..versions import spotify_match as SM

            track = SM.spotify_track(port)
            got = SM.measure(path, track)

            return dict(got, track=track) if got else {}

        def done(res, err) -> None:
            if self._alive:
                self._matched(pathlib.Path(path).name, res, err)

        if self.owner.run(job, done, lane="offset"):
            self._idle(False)
            self.use.setEnabled(False)
            self._no_warp()
            self.heard.setText("Lining the file up with what Spotify is playing…")

    def _matched(self, name: str, res, err) -> None:
        self._idle(True)
        if err or not res:
            why = (err.split(": ", 1)[-1] if err else f"couldn't read {name}").rstrip()

            self.heard.setText("Couldn't match Spotify — " + why
                               + ("" if why.endswith(("?", "!", ".")) else "."))
            return

        text, usable = _spotify_said(res, name)

        if self.owner.player.kind == "spotify":
            text += (" (The editor is following Spotify: lines tapped along "
                     "to it are already on its clock.)")

        self.heard.setText(text)
        if usable:
            self._delta = float(res["delta"])

            self.use.setEnabled(True)

        w = res.get("warp")

        if w:
            self._warp = w

            self.stretch.setText(f"Warp to Spotify's speed: times × {float(w['scale']):.5f}, "
                                 f"plus the shift in the box")
            self.stretch.setChecked(True)
            self.stretch.show()
