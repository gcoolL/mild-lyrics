"""Everything the editor remembers about how you like it, in one window: a tab
per kind, a row per setting. Measurements stay beside their numbers."""
from __future__ import annotations

from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QGridLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QTabWidget,
    QVBoxLayout, QWidget,
)

from . import keys as K, theme as T
from . import player as _player  # noqa: F401  (puts mild-lyrics on the path)
import out_delay as OD  # noqa: E402


ROMAN = [
    ("Show under the words", "roman_show", "bool", None, True,
     "Only for lines in a non-Latin script."),
    ("Detail", "roman_detail", "choice", ["per syllable", "per line"],
     "per syllable",
     "Per line is how amll-ttml-db stores it."),
    ("Particles", "roman_particles", "choice", ["as said", "as written"],
     "as said",
     "は, へ, を as wa, e, o (said) or ha, he, wo (written)."),
    ("Waveform shows the reading only", "roman_wave", "bool", None, False,
     ""),
    ("Fill in as you type", "roman_auto", "bool", None, True,
     "Your own readings are never replaced."),
]
ROMAN_DEFAULTS = {key: default for _l, key, _k, _s, default, _n in ROMAN}

# The output the editor's audio goes to, which "out_delay_ms" is kept for: set
# by the app (Editor._hand_sync), which also keeps that key at its entry in
# out_delay_by.
OUT_NAME = ""
# A "delay" spec is a "num" one; the row also has a Calibrate button.
HAND_SPEC = (-100.0, 800.0, 5.0, 0, " ms")
# Taps only, any source; a calibrated output delay already holds the hand's
# own timing, so it is for Spotify, which that delay does not touch.
TAP_LAG_NOTE = "Moves taps earlier. For Spotify; 0 once calibrated."


# What a number row shows at 0 instead of "0", as the player's ZERO_WORD.
ZERO_WORD = {"fps_cap": "screen", "fps_cap_play": "same"}
FPS_SPEC = (0.0, 240.0, 5.0, 0, " fps")         # the player's Frame rate cap


def fps_caps(cfg: dict) -> tuple[float, float]:
    """(the frame rate cap, the cap while the song plays), in frames a
    second, 0 for none ("screen"): what the editor's FrameClock is given.
    The playing one at 0 ("same") is the other's."""
    def hz(v) -> float:
        try:
            return max(0.0, float(v))
        except (TypeError, ValueError):
            return 0.0
    cap = hz(cfg.get("fps_cap", 0.0))
    return cap, (hz(cfg.get("fps_cap_play", 0.0)) or cap)


def hand_note() -> str:
    """Which output the number is for: the device part of Windows' "Kind
    (Device)" names, which are long for a note."""
    out = OUT_NAME or "this output"
    if out.endswith(")") and " (" in out:
        out = out[out.index(" (") + 2:-1]
    return f"Per output. Now: {out}."


def roman(key: str):
    """One romanisation setting, as it is now."""
    return K.config().get(key, ROMAN_DEFAULTS[key])


def discord_rows() -> list[tuple]:
    """discord_rpc's rows -- imported here, not at the top, as that module
    needs the player's folder on the path, which the editor puts there."""
    from . import discord_rpc
    return list(discord_rpc.SETTINGS)


def sections(classic: bool = True) -> list[tuple[str, list[tuple]]]:
    """The settings, in tabs; a function because some choices depend on the
    machine. `classic` is which interface is asking."""
    import interface as IFACE
    head = [("Interface", "interface", "choice", list(IFACE.CHOICES),
             IFACE.get(), "Shared with Mild Lyrics.")
            ] if classic else []
    accent_note = ""
    return [
        ("Look", head + [
            ("Text size", "scale", "num", (0.7, 2.2, 0.05, 2, "×"), 1.0,
             "Ctrl+= and Ctrl+−"),
            (("Accent", "accent", "choice", list(T.ACCENTS), "blue",
              accent_note) if classic else
             ("Accent", "accent_new", "choice", list(T.NEW_ACCENTS), "white",
              accent_note)),
            ("Waveform height", "wave_height", "num",
             (110.0, 320.0, 10.0, 0, " px"), 210.0, ""),
            ("Every voice on the waveform", "lanes_all", "bool", None, True,
             "Off shows at most three lanes."),
            ("Untimed words on the waveform", "wave_loose", "bool", None,
             True,
             "Drag one to place the whole line."),
        ]),
        ("Spectrogram", [
            ("Show the spectrogram", "spec_on", "bool", None, False,
             "The full mix. No demucs needed."),
            ("Start with the vocal view on", "vocal_on", "bool", None, False,
             "Isolates the vocal when a song opens. Needs demucs."),
            ("Faster separation", "voc_quick", "bool", None, False,
             "About a sixth less work, a slightly rougher vocal. Counts from "
             "the next song separated."),
            ("Brightness", "voc_bright", "num", (0.0, 100.0, 5.0, 0, "%"),
             50.0, ""),
            ("Contrast", "voc_contrast", "num", (0.0, 100.0, 5.0, 0, "%"),
             50.0, ""),
            ("Lowest pitch", "voc_low_hz", "num",
             (40.0, 6000.0, 10.0, 0, " Hz"), 40.0,
             "Raise to hide bass."),
            ("Highest pitch", "voc_high_hz", "num",
             (150.0, 20000.0, 50.0, 0, " Hz"), 20000.0,
             "Lower to hide hiss."),
            ("Levels", "voc_levels", "choice", ["Each band", "Whole song"],
             "Each band",
             "Each band shows quiet highs better."),
            ("Colours", "voc_colours", "choice",
             ["Accent", "Heat", "Ice", "Grey"], "Accent", ""),
            ("Onset line", "voc_trace", "num", (0.0, 100.0, 5.0, 0, "%"),
             42.0,
             "Height of the line marking where sounds start. 0 hides it."),
        ]),
        ("Timing", [
            ("Drag timings on the waveform", "wave_drag", "bool", None, True,
             "Right-drag or Ctrl-drag a shared edge to move one side only. "
             "Shift turns off snapping."),
            ("Show beats", "beat_on", "bool", None, True, ""),
            ("Snap to beats", "beat_snap", "choice",
             ["Off", "Beats", "Half beats"], "Half beats",
             "Hold Shift to place freely."),
            ("Tap lag", "tap_lag_ms", "num",
             (-500.0, 500.0, 10.0, 0, " ms"), 0.0,
             TAP_LAG_NOTE),
            ("Snap taps to vocal attacks", "tap_attack_snap", "bool", None,
             False,
             "With the vocal view on, F, G and H land on a clear attack "
             "in the separated vocal (H also on where it stops); a syllable "
             "opening on s, sh, ch or f lands where its hiss begins. V "
             "turns it on and off."),
            ("Snap ad-libs too", "tap_attack_adlibs", "bool", None, False,
             "Backing vocals rarely make attacks of their own; off, their "
             "taps stay where they were pressed."),
            ("Attack snap reach", "tap_attack_reach", "num",
             (10.0, 300.0, 10.0, 0, " ms"), 40.0,
             "A tap further than this from every attack stays where it was. "
             "This is the reach at the confidence floor; a surer attack "
             "reaches further, up to 1.75 times this at full confidence."),
            ("Attack snap confidence", "tap_attack_sure", "num",
             (0.0, 100.0, 5.0, 0, " %"), 60.0,
             "Each attack is scored for how likely it is a syllable start "
             "(how far it stands out, and whether singing follows). Taps "
             "only snap to attacks scoring at least this; a hiss into an s "
             "or f counts on its own. Lower snaps more often, and more often "
             "wrongly."),
            ("Output delay", "out_delay", "choice", list(OD.MODES), "auto",
             f"Audio latency of local files. Auto: {OD.said()}."),
            ("Extra output delay", "out_delay_ms", "delay", HAND_SPEC, 0.0,
             hand_note()),
            ("Audio engine", "play_engine", "choice", ["ffmpeg", "Qt"],
             "ffmpeg",
             "ffmpeg is harder to starve, so fewer dropouts. Qt is the "
             "player used before. Applies after a restart."),
            ("Replay lead-in", "drag_preroll", "num",
             (0.0, 10.0, 0.5, 1, " s before"), 1.5,
             "How long before a line a replay starts."),
            ("Ad-libs get their own pass", "tap_adlibs", "bool", None, True,
             "Lines with a backing vocal are played twice."),
            ("Repeated lines from one tap", "repeat_fill", "bool", None, True,
             "Tapping the first word of a repeated line times the whole "
             "line like the earlier one."),
            ("Commit starts a line", "commit_starts_line", "bool", None,
             False,
             "On an untimed first word, Commit only starts it."),
        ]),
        ("Drag sync", [
            ("Slice width", "bar_cell", "num", (32.0, 160.0, 2.0, 0, " px"),
             52.0, ""),
            ("Width by word length", "bar_stretch", "num",
             (0.0, 2.0, 0.1, 1, "× the word"), 0.0,
             "0 = every slice the same width."),
        ]),
        ("Romanisation", list(ROMAN)),
        ("Audio", [
            ("Speed", "rate", "num", (0.25, 2.0, 0.05, 2, "×"), 1.0,
             "Local audio only."),
            ("Remember the speed", "rate_keep", "bool", None, False, ""),
            ("Remember the volume", "volume_keep", "bool", None, True,
             "Local files only."),
            ("Scrub on the waveform", "wave_scrub", "bool", None, True,
             "Off: a click still jumps there, dragging does nothing."),
            ("Hear audio while scrubbing", "scrub_audio", "bool", None, True,
             "Dragging the playhead on the waveform plays the song under it, "
             "at the speed you drag. Local files only."),
            ("Scrubbing keeps the pitch", "scrub_pitch", "bool", None, True,
             "Off: the pitch rises and falls with the drag's speed, like "
             "tape."),
        ]),
        ("Saving", [
            ("TTML on one line", "save_compact", "bool", None, False, ""),
            ("Brackets around ad-libs", "save_parens", "bool", None, False,
             "Like Apple's files: “(oh yeah)”."),
            ("Save romanisation", "save_roman", "bool", None, True, ""),
        ]),
        ("Display", [
            ("GPU drawing", "gpu", "choice", ["auto", "on", "off"], "auto",
             "Auto uses the GPU on Wayland and Windows."),
            ("Frame rate cap", "fps_cap", "num", FPS_SPEC, 0.0,
             "Lower uses less CPU. Screen = no cap."),
            ("Frame rate cap while playing", "fps_cap_play", "num", FPS_SPEC,
             0.0, "Same = the cap above."),
            ("Waveform scrolling", "wave_scroll", "choice",
             ["sharp", "smooth", "redraw"], "sharp",
             "Sharp moves by whole pixels; smooth glides, a little soft. "
             "Redraw draws every word every frame: most CPU."),
        ]),
        ("Discord", discord_rows()),
        ("Voice chat", [
            ("Voice volume", "voice_volume", "num", (0.0, 2.0, 0.1, 1, "×"), 1.0,
             ""),
            ("Microphone sensitivity", "voice_sense", "choice", ["low", "normal", "high"],
             "normal",
             "Low for noisy rooms, high for quiet voices."),
            ("Remove background noise", "voice_denoise", "bool", None, True,
             ""),
        ]),
        ("Words", [
            ("Syllable rule", "split_method", "choice", ["sung", "hyphen"],
             "sung", "Sung matches the player. Hyphen is TeX hyphenation."),
            ("Other scripts", "split_unit", "choice",
             ["syllable", "mora", "word"],
             "syllable", "Japanese, Chinese, Korean, Cyrillic and Greek."),
            ("Language", "split_lang", "lang", None, "en", ""),
            ("Split words as I type them", "split_auto", "bool", None, False,
             ""),
            ("…only after Auto split", "split_auto_after", "bool", None,
             False, "Typed words are split only in lines Auto split has cut."),
            ("Split after hyphens", "split_hyphens", "bool", None, True,
             "brand-new → brand-|new"),
            ("Re-split after an edit", "split_resplit", "bool", None, True,
             ""),
            ("Split every word", "split_everywhere", "bool", None, False,
             "Not just the longer ones."),
            ("Type --- as an em dash", "em_dash", "bool", None, True, ""),
            ("Remember corrections", "split_learn", "bool", None, True,
             "Use your split corrections in future songs."),
            ("Shared dictionary", "split_shared", "bool", None, True,
             "Use the shared splits. Your corrections still win."),
        ]),
    ]


class SettingsDialogue(QDialog):
    """The settings, and nothing that needs a measurement to choose.

    Shaped like the Keys dialogue on purpose -- tabs, one scrolling grid each,
    a way back to the defaults, Ok and Cancel -- because it is the same kind
    of window and there is no reason for a person to learn two.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.rows: dict = {}
        self.spec: dict = {}
        got = K.config()
        box = QVBoxLayout(self)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Search the settings")
        self.find.setClearButtonEnabled(True)
        self.find.textChanged.connect(self._filter)
        box.addWidget(self.find)
        self._words: list = []          # (tab, caption, control, text)
        self.tabs = tabs = QTabWidget()
        for group, rows in sections():
            page = QWidget()
            grid = QGridLayout(page)
            grid.setColumnStretch(0, 1)
            for r, (label, key, kind, spec, default, note) in enumerate(rows):
                self.spec[key] = (kind, spec, default)
                cap = QLabel(f"{label}<br><span style='color:{T.FAINT}'>"
                             f"{note}</span>" if note else label)
                cap.setWordWrap(True)
                grid.addWidget(cap, r, 0)
                ctl = self._control(key, kind, spec, default,
                                    got.get(key, default))
                grid.addWidget(ctl, r, 1)
                said = [group, label, note or "",
                        *(map(str, spec) if kind == "choice" else ())]
                self._words.append((tabs.count(), cap, ctl,
                                    " ".join(said).casefold()))
            grid.setRowStretch(len(rows), 1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            scroll.setWidget(page)
            tabs.addTab(scroll, group)
        box.addWidget(tabs)
        back = QPushButton("Back to the defaults")
        back.clicked.connect(self._defaults)
        box.addWidget(back)
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        btn.button(QDialogButtonBox.StandardButton.Ok).setProperty(
            "primary", "1")
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        box.addWidget(btn)
        self.resize(T.px(560), T.px(460))

    def _filter(self, query: str) -> None:
        """Show only the rows holding every word of `query`, and their tabs."""
        words = query.casefold().split()
        shown = set()
        for tab, cap, ctl, text in self._words:
            hit = all(w in text for w in words)
            cap.setVisible(hit)
            ctl.setVisible(hit)
            if hit:
                shown.add(tab)
        for i in range(self.tabs.count()):
            self.tabs.setTabVisible(i, i in shown or not shown)
        if shown and self.tabs.currentIndex() not in shown:
            self.tabs.setCurrentIndex(min(shown))

    def _control(self, key, kind, spec, default, value):
        if kind == "bool":
            w = QCheckBox()
            w.setChecked(bool(value))
        elif kind == "lang":
            from .langpick import LangBox
            w = LangBox(str(value or default))
        elif kind == "choice":
            w = QComboBox()
            w.addItems([str(x) for x in spec])
            w.setCurrentText(str(value))
            if w.currentIndex() < 0:
                w.setCurrentText(str(default))
        elif kind in ("num", "delay"):
            low, high, step, places, suffix = spec
            w = QDoubleSpinBox()
            w.setRange(float(low), float(high))
            w.setSingleStep(float(step))
            w.setDecimals(int(places))
            w.setSuffix(str(suffix))
            if key in ZERO_WORD:            # shown at the minimum, 0
                w.setSpecialValueText(ZERO_WORD[key])
            w.setValue(float(value))
            w.setKeyboardTracking(False)
        else:
            w = QLineEdit(str(value or ""))
        self.rows[key] = w
        if kind == "delay":
            # Into this window's own Tap lag box: kept on Ok, like the rest.
            return _with_calibrate(w, w.value, w.setValue, lambda: (
                self.rows["tap_lag_ms"].setValue(0.0)
                if "tap_lag_ms" in self.rows else None))
        return w

    def _defaults(self) -> None:
        for key, (kind, _spec, default) in self.spec.items():
            w = self.rows[key]
            if kind == "bool":
                w.setChecked(bool(default))
            elif kind == "lang":
                w.set_code(str(default))
            elif kind == "choice":
                w.setCurrentText(str(default))
            elif kind in ("num", "delay"):
                w.setValue(float(default))
            else:
                w.setText(str(default or ""))

    def values(self) -> dict:
        """What the window says, in the types the config file keeps."""
        out = {}
        for key, (kind, _spec, _default) in self.spec.items():
            w = self.rows[key]
            if kind == "bool":
                out[key] = bool(w.isChecked())
            elif kind == "lang":
                out[key] = w.code()
            elif kind == "choice":
                out[key] = w.currentText()
            elif kind in ("num", "delay"):
                out[key] = round(float(w.value()), 4)
            else:
                out[key] = w.text().strip()
        return out


def calibrate_button(get, put, zero_lag=None) -> QPushButton:
    """Calibrate…, for a "delay" row: `get` reads the control, a result is put
    in with `put` (both settings windows keep it as from the control), and
    `zero_lag` sets the window's Tap lag to 0 when the person asks."""
    b = QPushButton("Calibrate…")
    b.setToolTip("Tap along to a click to find this output's delay.")

    def go(_c=False):
        from . import calibrate
        got = calibrate.run(b, float(get()))
        if got is None:
            return
        ms, zero = got
        put(max(HAND_SPEC[0], min(HAND_SPEC[1], ms)))
        if zero and zero_lag is not None:
            zero_lag()
    b.clicked.connect(go)
    return b


def _with_calibrate(ctl, get, put, zero_lag=None) -> QWidget:
    """`ctl` with Calibrate… after it (the classic dialogue has the room; the
    drawer puts it under the slider, see glass.Drawer._control)."""
    from PyQt6.QtWidgets import QHBoxLayout
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(T.px(10))
    lay.addWidget(ctl)
    lay.addWidget(calibrate_button(get, put, zero_lag))
    return box


def ask(parent, section: str = "") -> dict | None:
    """Run the dialogue. Returns what changed, or None if it was cancelled.

    The interface is not the editor's to keep -- it is shared with the
    player, in a file of its own -- so it is handed back as a change and
    written by whoever acts on it, not stored in editor.json."""
    import interface as IFACE
    dlg = SettingsDialogue(parent)
    for i in range(dlg.tabs.count()):
        if dlg.tabs.tabText(i) == section:
            dlg.tabs.setCurrentIndex(i)
    before = dict(K.config())
    before["interface"] = IFACE.get()
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return None
    got = dlg.values()
    iface = got.pop("interface", before["interface"])
    K.remember(**got)
    got["interface"] = iface
    return {k: v for k, v in got.items() if before.get(k) != v}
