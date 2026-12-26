"""Keys, the settings that change them, and the look they apply."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QApplication

from .. import keys as K, lineview as lineview_mod, settings
from ..audio import vocal_look as VL, waveform
from ..splits import splits_ui as SU
from ..widgets import gpu as GPU, syncbar as syncbar_mod, theme as T
from sound import bibby as BB, out_delay as OD
from .common import _freed
from .widgets import TAP_LABELS


class Shortcuts:
    """Keys, the settings that change them, and the look they apply."""

    # ----------------------------------------------------------------- keys
    def _key_handlers(self) -> dict:
        return {
            "sync_start": lambda: self.fire("sync_start"),
            "sync_next": lambda: self.fire("sync_next"),
            "sync_next_alt": lambda: self.fire("sync_next"),
            "sync_end": lambda: self.fire("sync_end"),
            "snap_taps": self.b_snap_taps,
            "prev_word": lambda: self.list.step(-1),
            "next_word": lambda: self.list.step(1),
            "prev_word_play": lambda: self.step_play(-1),
            "next_word_play": lambda: self.step_play(1),
            "prev_line": lambda: self.list.step_line(-1),
            "next_line": lambda: self.list.step_line(1),
            "play_pause": self.toggle,
            "seek_back": lambda: self.player.nudge(-0.25),
            "seek_fwd": lambda: self.player.nudge(0.25),
            "rate_down": lambda: self.bump_rate(-1),
            "rate_up": lambda: self.bump_rate(1),
            "rate_reset": lambda: self.bump_rate_to(1.0),
            "nudge_back": lambda: self.b_nudge_syl(-0.02),
            "nudge_on": lambda: self.b_nudge_syl(0.02),
            "split_line": self.b_split_line,
            "merge_lines": self.b_merge_lines,
            "duplicate": self.b_duplicate,
            "flip_agent": self.b_flip_agent,
            "song_part": lambda: self.list.ask_part(),
            "drag_replay": self.replay_row,
            "drag_skip": self.d_skip,
            "mp_claim": lambda: self.say(self.collab.claim_selection()),
            "mp_release": lambda: self.say(self.collab.release_selection()),
            "mp_follow": lambda: self.say(self.collab.follow_next()),
        }

    TIP_KEYS = {"Play the row": "drag_replay",
                "Skip it": "drag_skip",
                "Split": "split_line",
                "Merge": "merge_lines",
                "Duplicate": "duplicate",
                "Save": "Ctrl+S"}

    def _hint(self, name: str) -> str:
        """`  (R)`, or nothing at all if that action has no key."""
        key = self.keys.label(name)

        return f"  ({key})" if key else ""

    def retip(self) -> None:
        """Put today's keys back into the tooltips of `TIP_KEYS` buttons, so
        none names a key it no longer has."""
        for label, name in self.TIP_KEYS.items():
            b = self.ribbon.button(label)

            if b is None:
                continue

            tip = self._tips.get(label, "")
            key = name if name not in K.DEFAULTS else self.keys.label(name)

            b.setToolTip(f"{tip}  ({key})" if key else tip)

        if hasattr(self, "tool_inline") and not self.classic():
            self._fill_toolbar()

    def key_possible(self, name: str) -> tuple:
        if name in ("rate_up", "rate_down", "rate_reset"):
            if getattr(getattr(self, "player", None), "kind", "") != "local":
                return False, "speed is for local audio — Spotify plays at 1×"

        if name in ("drag_replay", "drag_skip"):
            if getattr(getattr(self, "list", None), "mode", "") != "drag":
                return False, "drag sync only — switch the mode to Drag sync"

        if name.startswith("mp_") and not self.collab.active():
            return False, "only while in a multiplayer session"

        return True, ""

    def keyPressEvent(self, ev) -> None:                 # noqa: N802 (Qt name)
        """Esc, wherever the keyboard is on the editing page: nothing is
        selected any more, and in a session nothing held."""
        if ev.key() == Qt.Key.Key_Escape and self.stack.currentIndex() == 1 \
                and self.list.picking is None:
            self.list.let_go()
            ev.accept()
            return

        super().keyPressEvent(ev)

    def bump_scale(self, delta: float) -> None:
        T.set_scale(T.SCALE + delta)
        self.apply_scale()

    def apply_scale(self, quiet: bool = False) -> None:
        """Re-dress the whole window at the current zoom and palette."""
        app = QApplication.instance()

        if app is not None:
            app.setFont(T.font(13, 500))

        self.setStyleSheet(self._sheet())
        self.list.restyle()
        self.bar.restyle()

        self.wave._pix = None

        self.wave.update()
        self.ribbon.apply()
        self.backdrop.update()
        if self.classic():
            self._fold_look()
            self._lane_note()
        else:
            self._lay_page()

        self.fit_bars()
        if not quiet:
            self.notify(f"text at {T.SCALE * 100:.0f}%")

    @staticmethod
    def _repalette() -> None:
        """Push the palette into the modules that cached it at import."""
        for mod in (waveform, lineview_mod, syncbar_mod):
            mod._inks()

    def keys_dialogue(self) -> None:
        if not self.classic():
            self.drawer.open("Keys")
            return

        _freed(K.KeyDialogue(self.keys, self)).exec()

    def splits_dialogue(self) -> None:
        if not self.classic():
            self.drawer.open("Splits")
            return

        SU.dialogue(self, lambda: self.split_settings()[1])

    def settings_dialogue(self, section: str = "") -> None:
        """Everything the editor remembers about how you like it, opened at
        `section` when one is named."""
        if not self.classic():
            names = [n for n, _rows in settings.sections(classic=False)]

            if section in names:
                self.drawer.tab = names.index(section)

                self.drawer.find.clear()

            self.drawer.open("Settings")
            return

        changed = settings.ask(self, section)

        if changed is None:
            return

        self.apply_settings(changed)

    def apply_settings(self, changed: dict) -> None:
        """Put the settings on screen. Only what actually changed.

        Some of these are cheap and some re-dress the whole window, and the
        dialogue is a place somebody opens to change one thing -- so a run
        through it that altered nothing should cost nothing.
        """
        cfg = K.config()

        if "interface" in changed:
            self.set_interface(str(changed["interface"]))

        if {"roman_show", "roman_detail", "roman_wave"} & set(changed):
            self._roman_look()
            self.roman_wave_sw.blockSignals(True)
            self.roman_wave_sw.setChecked(bool(settings.roman("roman_wave")))
            self.roman_wave_sw.blockSignals(False)

        if {"accent", "accent_new"} & set(changed):
            T.accent()
            self._repalette()

            self.wave._pix = None

        if "scale" in changed:
            T.set_scale(float(cfg.get("scale", 1.0)))

        if {"accent", "accent_new", "scale"} & set(changed):
            self.apply_scale(quiet="scale" not in changed)

        if "wave_height" in changed:
            self._lane_note()

        if {"voice_volume", "voice_sense", "voice_denoise"} & set(changed):
            self.collab.voice.settings_changed()

        if "lanes_all" in changed:
            self.wave.lanes_all = bool(cfg.get("lanes_all", True))

            self._lane_note()
            self.wave.update()

        if "wave_loose" in changed:
            self.wave.show_loose = bool(cfg.get("wave_loose", True))

            self.wave.update()

        if "spec_on" in changed:
            self._spec_show(bool(cfg.get("spec_on", False)))

        if any(k in VL.DEFAULT for k in changed):
            self.wave.set_look(VL.look())

        if "beat_on" in changed or "beat_snap" in changed:
            self._beat_setup(cfg)

        if "wave_drag" in changed:
            self.wave.drag_edit = bool(cfg.get("wave_drag", True))

            self.wave.unsetCursor()

        if "wave_scrub" in changed:
            self.wave.scrubs = bool(cfg.get("wave_scrub", True))

        if "out_delay" in changed:
            OD.mode = str(cfg.get("out_delay", "auto"))

        if "out_delay_ms" in changed:
            self._hand_keep(cfg.get("out_delay_ms", 0.0))

        if "play_engine" in changed:
            self.say("the audio engine changes when the editor next starts")

        if "stretch" in changed and BB.use(str(cfg.get("stretch", "Bibby")).lower()):
            self.player.restretch()

        if "tap_lag_ms" in changed:
            self.lag_box.setValue(float(cfg.get("tap_lag_ms", 0.0)))

        if "drag_preroll" in changed:
            self.preroll_box.setValue(float(cfg.get("drag_preroll", 1.5)))

        if "tap_adlibs" in changed:
            K.remember(tap_mode="all" if cfg.get("tap_adlibs", True) else "lead")
            self.tap_box.setCurrentText(TAP_LABELS[self._tap_mode()])

            self.list.tap_mode = self._tap_mode()

        if {"bar_cell", "bar_stretch"} & set(changed):
            self._dress_bar()
            self.fill_bar()

        if "rate" in changed and not self.rate_slider.isSliderDown():
            self.bump_rate_to(float(cfg.get("rate", 1.0)))

        if {"fps_cap", "fps_cap_play"} & set(changed):
            self._caps = settings.fps_caps(cfg)

        self._ahead = bool(cfg.get("frame_ahead", True))

        if "take_sound" in changed and self._took and not cfg.get("take_sound", True):
            self.set_source("spotify")

        if "wave_scroll" in changed:
            self._wave_scroll()

        if "gpu" in changed:
            # After the click that changed it has been handled: turning it
            # on throws the native window away.
            QTimer.singleShot(0, lambda: GPU.relay(self))

        if any(str(k).startswith("discord") for k in changed):
            self.discord_status.tick()      # now, not at the next second

        if changed and self.classic():
            self.say("settings saved")

    def _dress_bar(self) -> None:
        """The drag bar's own two settings, on the widget that draws it."""
        cfg = K.config()
        self.bar.cell = float(cfg.get("bar_cell", syncbar_mod.CELL_W))
        self.bar.stretch = float(cfg.get("bar_stretch", 0.0))

        self.bar.restyle()
