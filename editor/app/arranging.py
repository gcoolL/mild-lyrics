"""Where the transport and the bars go in each look."""

from __future__ import annotations

from PyQt6.QtCore import QSize, Qt, QTimer
from PyQt6.QtGui import QAction, QKeySequence, QPalette
from PyQt6.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QLabel, QPushButton, QSizePolicy, QSlider,
)

from .. import keys as K, settings
from ..widgets import glass as G, theme as T
from sound import out_delay as OD
from system import interface as IFACE
from .common import _transport_icon
from .widgets import (
    _shrinkable, Caption, Clock, RATE_MAX, RATE_MIN, TAP_LABELS, VolumeSlider, VolumeStrip,
)


class Arranging:
    """Where the transport and the bars go in each look."""

    # --------------------------------------------------------- arrangement
    def _lay_transport(self) -> None:
        """Put the transport's controls where this interface wants them."""
        for lay in (self.tc_lay, self.tn_lay, self.nw_lay, self.lf_lay,
                    self.sr_lay):
            while lay.count():
                it = lay.takeAt(0)
                w = it.widget()

                if w is not None:
                    w.setParent(None)

        new = not self.classic()
        hide = (self.lag_lbl, self.lag_box, self.preroll_lbl,
                self.preroll_box, self.tap_box, *self.size_btns)

        if not new:
            self.tc_lay.setContentsMargins(8, 5, 8, 5)
            self.tc_lay.setSpacing(7)
            for it in self._classic_items:
                if isinstance(it, tuple):
                    if it[0] == "space":
                        self.tc_lay.addSpacing(it[1])
                    else:
                        self.tc_lay.addStretch(1)
                else:
                    self.tc_lay.addWidget(it)
                    it.show()

            self.tapping_lbl.setText("tapping")
            self.speed_lbl.setText("speed")
            self.voc_lbl.setText("vocal")
            self.vol_word.setText("volume")
            self.tap_lbl.setSizePolicy(QSizePolicy.Policy.Ignored,
                                       QSizePolicy.Policy.Preferred)
            self.tap_lbl.setMaximumWidth(260)
            self.tap_lbl.setStyleSheet("")
            for b in self.nudge_btns:
                b.setProperty("seg", "")
                G.restyle(b)

            self.tap_seg.setParent(None)
            self.sr_lay.setContentsMargins(T.EDGE // 2, 5, T.EDGE // 2, 6)
            self.sr_lay.addWidget(self.status, 1)
            self.status.setStyleSheet("")
            self.status_row.setStyleSheet(
                f"background:{T.INK_2}; color:{T.MUTE};")
            self.status.setWordWrap(False)
            self.collab.place(self.sr_lay)
            self._set_mode_bits()
            self.fit_bars()
            return

        L = self.tn_lay

        L.setContentsMargins(T.px(14), T.px(10), T.px(14), T.px(10))
        L.setSpacing(T.px(16))
        self.play_btn.setMinimumHeight(T.px(42))
        L.add(self.play_btn)
        L.add(self.clock_lbl, glue=True)
        self.nw_lay.setContentsMargins(T.px(3), T.px(3), T.px(3), T.px(3))
        self.nw_lay.setSpacing(T.px(2))
        for b in self.nudge_btns:
            b.setProperty("seg", "1")
            G.restyle(b)
            self.nw_lay.addWidget(b)
            b.show()

        L.add(self.nudge_well, glue=True)
        self.speed_lbl.setText("Speed")
        self.voc_lbl.setText("Vocal")
        self.vol_word.setText("Volume")
        self.tapping_lbl.setText("Tapping")
        self.tap_lbl.setSizePolicy(QSizePolicy.Policy.Preferred,
                                   QSizePolicy.Policy.Preferred)
        self.tap_lbl.setMaximumWidth(T.px(900))
        # Each label stays with its control when the bar wraps.
        for w in (self.speed_lbl, self.rate_slider, self.rate_lbl):
            L.add(w, glue=w is not self.speed_lbl)
            w.show()

        L.add(self.vol_strip)
        for w in (self.voc_lbl, self.voc_slider, self.voc_amt):
            L.add(w, glue=w is not self.voc_lbl)

        L.add(self.tapping_lbl)
        L.add(self.tap_seg, glue=True)
        L.add(self.follow_box)
        self.lf_lay.setContentsMargins(T.px(16), 0, 0, 0)
        self.lf_lay.setSpacing(T.px(14))
        for w in (self.live, self.link_dot, self.offset_lbl):
            self.lf_lay.addWidget(w)
            w.show()

        L.add(self.link_frame, right=True)
        for w in hide + (self.track,):
            w.hide()

        self.sr_lay.setContentsMargins(T.px(4), T.px(8), T.px(4), T.px(10))
        self.sr_lay.setSpacing(T.px(16))
        self.status_row.setStyleSheet("")
        self.status.setStyleSheet(f"font-size:{T.px(14)}px; font-weight:500;"
                                  " color: rgba(234,234,234,166);")
        self.tap_lbl.setStyleSheet(f"font-size:{T.px(14)}px; font-weight:500;"
                                   " color: rgba(234,234,234,128);")
        self.sr_lay.addWidget(self.status, 1)
        self.sr_lay.addWidget(self.tap_lbl)
        self.tap_lbl.show()
        self.collab.place(self.sr_lay)
        self._set_mode_bits()

    def _lay_page(self) -> None:
        """The whole editing page, in whichever interface is on."""
        box = self.page_box

        while box.count():
            it = box.takeAt(0)

            if it.widget() is not None:
                it.widget().setParent(None)

        new = not self.classic()

        self._lay_transport()
        for f, on in ((self.wave_box, new), (self.list_box, new),
                      (self.bar_box, new)):
            f.setProperty("glass", "1" if on else "")
            G.restyle(f)

        self.link_dot.setStyleSheet(self.link_dot.styleSheet())
        self.roman_wave_sw.setVisible(new and self._doc_japanese())
        self.wave_cap.setFont(T.font(12 if new else 10, 700 if new else 600,
                                     caps=True))
        if new:
            box.setContentsMargins(T.px(24), T.px(16), T.px(24), 0)
            box.setSpacing(T.px(12))
            self.wave_lay.setContentsMargins(0, 0, 0, T.px(4))
            self.wave_head.setContentsMargins(T.px(14), T.px(4), T.px(8), 0)
            self.list_lay.setContentsMargins(0, T.px(6), 0, T.px(6))
            self.bar_box.layout().setContentsMargins(T.px(6), T.px(6),
                                                     T.px(6), T.px(6))
            self.strip_lay.setContentsMargins(0, 0, 0, 0)
            self.strip_lay.setSpacing(T.px(16))
            box.addWidget(self.toolbar)
            box.addWidget(self.transport_new)
            box.addWidget(self.strip_w)
            box.addWidget(self.bar_box)
            self.list_row_lay.setSpacing(T.px(12))
            box.addWidget(self.list_row, 1)
            box.addWidget(self.status_row)
            # Again, now the transport is back inside the window: measured
            # out of it, the tapping choice had none of the window's style
            # sheet and came up short of the room it really takes.
            self._set_mode_bits()
            self.clock_lbl.setFont(T.font(22, 700, mono=True))
            self.clock_lbl.setStyleSheet("background: transparent; border: none;"
                                         " padding: 0;")
            self.play_btn.setStyleSheet("")
            self.play_btn.setProperty("play", "1")
            G.restyle(self.play_btn)
            self._fill_toolbar()
        else:
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(0)
            self.wave_lay.setContentsMargins(0, 0, 0, 0)
            self.wave_head.setContentsMargins(0, 0, 0, 0)
            self.list_lay.setContentsMargins(0, 0, 0, 0)
            self.bar_box.layout().setContentsMargins(0, 0, 0, 0)
            self.strip_lay.setContentsMargins(T.EDGE // 2, 4, T.EDGE // 2, T.GAP)
            self.strip_lay.setSpacing(T.GROUP)
            box.addWidget(self.ribbon_scroll)
            box.addWidget(self.ribbon_rule)
            box.addWidget(self.transport_scroll)
            box.addWidget(self.strip_w)
            box.addWidget(self.bar_box)
            self.list_row_lay.setSpacing(0)
            box.addWidget(self.list_row, 1)
            box.addWidget(self.status_row)
            self.clock_lbl.setFont(T.font(15, 500, mono=True))
            self.clock_lbl.setStyleSheet(
                f"background:{T.INK_1}; border:1px solid {T.LINE};"
                f" border-radius:{T.R_BUTTON}px; padding:6px 8px; color:{T.TEXT};")
            self.play_btn.setStyleSheet("")
            self.play_btn.setProperty("play", "")
            G.restyle(self.play_btn)
            self.play_btn.setMinimumHeight(T.px(34))

        self.sync_pad.set_look(new)
        self.collab.dock()

        self._fold_look()
        self._lane_note()
        self.fit_bars()

    def _set_mode_bits(self) -> None:
        """What the mode decides in the transport: the tapping choice, the
        drag run-up, and -- in the new look -- whether the vocal slider shows."""
        mode = self.list.mode if hasattr(self, "list") else "edit"
        new = not self.classic()
        tapping = mode in ("timing", "drag")

        if new:
            # The transport wraps (G.Wrap), and its floor is its widest run,
            # which the tapping choice is not: Timing no longer widens the
            # window the moment it is picked.
            for w in (self.tapping_lbl, self.tap_seg):
                w.setVisible(tapping)

            vocal = self.wave.vocal is not None and self.wave.show_vocal

            for w in (self.voc_lbl, self.voc_slider, self.voc_amt):
                w.setVisible(vocal)
        else:
            for w in (self.preroll_lbl, self.preroll_box):
                w.setVisible(mode == "drag")

    # ------------------------------------------------------------ interface
    def set_interface(self, value: str) -> None:
        """Flip the switch both programs share, and redraw in the other look."""
        if value not in IFACE.CHOICES:
            return

        if value == IFACE.get() and value == T.LOOK:
            return

        IFACE.put(value)
        self._iface_watch.seen(value)
        self.apply_interface(value)
        self.notify("classic interface — Settings… ▸ Look ▸ Interface switches "
                    "back" if value == "classic" else "new interface")

    def _iface_from_player(self, value: str) -> None:
        self.apply_interface(value)
        self.notify(f"{value} interface — switched in Mild Lyrics")

    def apply_interface(self, value: str) -> None:
        self.drawer.hide()
        T.set_look(value)
        self._repalette()

        app = QApplication.instance()

        if app is not None:
            app.setFont(T.font(13, 500))

        self.setStyleSheet(self._sheet())
        self.ribbon.apply()
        self.list.restyle()
        self.bar.restyle()
        self.backdrop.update()
        self.start.relook()
        self._lay_page()

        self.wave._pix = None

        self.wave.update()
        self.drawer.iface.set_value(value)

    def notify(self, text: str, hold: bool = False) -> None:
        """A toast in the new look; the status line in the classic one.
        `hold` keeps the toast up until somebody acts (see Toast.say)."""
        if self.classic():
            self.say(text)
        else:
            self.toast.say(text, hold=hold)

    @staticmethod
    def _keep(**values) -> dict:
        K.remember(**values)
        return values

    def _ribbon_spec(self) -> list:
        ALL = ["edit", "timing", "drag", "preview"]

        return [
            ("File", ALL, [
                ("Import…", self.show_import, "Fetch or paste lyrics."),
                ("Save", self.save, "Save the TTML."),
                ("Save as / export…", self.save_menu, "Save as TTML, LRC, "
                 "ASS, KRC, QRC, YRC, LYS, SRT or plain text."),
                ("Fetch audio…", self.fetch_audio, "Download this song to "
                 "time against."),
                ("Song info…", self.info_dialogue, "Title, artist, language "
                 "and songwriters."),
                ("Spotify: find all versions…", self.versions_dialogue,
                 "Every Spotify copy of this song, region-locked and "
                 "unsearchable ones too, with their ids to copy."),
                ("Edit as text…", self.text_dialogue, "Unchanged lines keep "
                 "their timing."),
                ("Multiplayer…", self.collab.open, "Edit this lyric with "
                 "someone else."),
                ("Recover…", self.recover_dialogue, "Unsaved work, and files "
                 "that were overwritten."),
                ("Shared splits…", self.splits_dialogue, "The shared "
                 "syllable-split dictionary."),
                ("Keys…", self.keys_dialogue, ""),
                ("Settings…", self.settings_dialogue, ""),
                ("Storage…", self.cache_dialogue, "Disk space used, and "
                 "clearing it."),
            ]),
            ("Drag sync", ["drag"], [
                ("Play the row", self.replay_row, "Replay this row's line."),
                ("Skip it", self.d_skip, "Go to the next untimed row."),
                ("Clear the row", self.d_clear, "Clear this row's times."),
                ("Where I left off", self.d_resume, "Go to the first untimed "
                 "row."),
                ("Previous row", lambda: self.d_step(-1), ""),
                ("Next row", lambda: self.d_step(1), ""),
            ]),
            ("Lines", ["edit", "timing", "drag"], [
                ("Split", self.b_split_line, "Split the line before the "
                 "selected word."),
                ("Merge", self.b_merge_lines, ""),
                ("Insert", self.b_insert, "Add an empty line below."),
                ("Delete", self.b_delete, ""),
                ("Duplicate", self.b_duplicate, ""),
                ("↑", lambda: self.b_move(-1), ""),
                ("↓", lambda: self.b_move(1), ""),
                ("Song part…", lambda: self.list.ask_part(), "Name the part "
                 "of the song that starts at this line, or the selected "
                 "lines: Verse, Chorus and so on. Each is saved as a part of "
                 "its own."),
                ("Group repeats", self.b_auto_group, "Group every repeated "
                 "block of lines in the song. Groups you made are kept."),
                ("Group", self.b_group, "Group lines that repeat, like a "
                 "chorus: tapping the first word of a repeat times all of "
                 "it. On a grouped line, ungroups it."),
                ("Same melody as…", self.b_alike, "Link the selected lines "
                 "to other lines sung to the same tune, then click those "
                 "lines (Esc when done). Tapping a linked line's first "
                 "syllable times it."),
            ]),
            ("Words", ["edit"], [
                ("Auto split…", self.split_dialogue, "Split the song into "
                 "syllables, with a preview."),
                ("Split word", self.b_split_word, "Choose where to split this "
                 "word."),
                ("Merge syllables", self.b_merge_syls, "Merge this syllable "
                 "with the next."),
                ("Join words", self.b_join, "Remove the space after this "
                 "word. Both parts keep their own timing."),
                ("Break word", self.b_end_word, "Add a space after this "
                 "syllable."),
                ("Time as one", self.b_join_one, "Give this word and the next "
                 "a single timing, keeping the space."),
                ("Syllabify", self.b_syllabify, "Split the selected lines "
                 "into syllables."),
                ("Attach punctuation", self.b_absorb_marks, "Attach "
                 "punctuation that stands alone (French « ? ! : ; ») to its "
                 "word, in the whole song."),
            ]),
            ("Voices", ["edit"], [
                ("Make backing", self.b_to_bg, "Make this syllable and the "
                 "rest of the line a backing vocal."),
                ("Make lead", self.b_to_lead, "Turn this line's backing vocal "
                 "back into lead."),
                ("Main / duet", self.b_flip_agent, "Switch the selected lines "
                 "between main and duet."),
                ("Find ad-libs", self.detect, "Turn bracketed text at the end "
                 "of lines into backing vocals."),
                ("Swap voices", self.b_swap_agents, "Switch main and duet in "
                 "the selection, or the whole song."),
            ]),
            ("Romanisation", ["edit"], [
                ("Show romanisation", self.b_roman_show, ""),
                ("Fill in missing", self.b_roman_fill, "Romanise syllables "
                 "that have none. Your own readings are kept."),
                ("From Genius…", self.b_roman_genius, "Use Genius' "
                 "romanisation, with a preview of the changes."),
                ("Clear romanisation", self.b_roman_clear, ""),
            ]),
            ("Timing", ["timing", "drag"], [
                ("Start", lambda: self.fire("sync_start"), "Start this word "
                 "at the playhead."),
                ("Commit", lambda: self.fire("sync_next"), "End this word and "
                 "start the next one at the playhead."),
                ("End", lambda: self.fire("sync_end"), "End this word at the "
                 "playhead."),
                ("Clear", self.b_clear, "Clear the selected lines' times."),
                ("Copy from repeat", self.b_repeat, "Time this line like the "
                 "earlier line it repeats, starting from its first timed "
                 "syllable."),
                ("Tidy ends", self.b_snap, "End each line before the next "
                 "one starts."),
                ("Offset…", self.b_offset, "Shift the selected lines, or the "
                 "whole song, by a set amount, by the offset measured from "
                 "the audio, or to match Spotify's copy of the song."),
                ("−0.05s", lambda: self.b_shift(-0.05), ""),
                ("+0.05s", lambda: self.b_shift(0.05), ""),
                ("−0.01s", lambda: self.b_shift(-0.01), ""),
                ("+0.01s", lambda: self.b_shift(0.01), ""),
                ("Spread", self.b_spread, "Spread the line's time over its "
                 "syllables."),
            ]),
            ("Vocal", ["timing"], [
                ("Vocal view", self.b_vocal_view, "Isolate the vocal with "
                 "demucs and show its spectrogram, with marks where singing "
                 "starts and stops. Separating needs torch and demucs; "
                 "your own vocal, or one kept from before, does not."),
                ("Spectrogram", self.b_spectrogram, "Show the full mix's "
                 "spectrogram. Vocal view is better for finding word starts."),
                ("Marks", self.b_vocal_marks, "Show or hide the marks."),
                ("Snap taps", self.b_snap_taps, "Land F, G and H on the "
                 "nearest attack in the separated vocal."),
                ("Vocal report…", self.vocal_report, "Which marks are "
                 "unreliable, and which words are far from any singing."),
                ("Use own vocal…", self.b_vocal_own, "Use an isolated vocal "
                 "file you already have. It must be the same cut as the "
                 "song. Needs neither torch nor demucs."),
                ("Separate again", self.b_vocal_separate, "Isolate the vocal "
                 "again with demucs."),
                ("Spectrogram settings…",
                 lambda: self.settings_dialogue("Spectrogram"), ""),
            ]),
            ("Timing", ["timing"], [
                ("Close gaps", self.b_fill_gaps, "Extend each word to the "
                 "next one across short gaps."),
                ("Time from first word", self.b_from_first, "Roughly time "
                 "the rest of the line from its first word."),
            ]),
            ("Preview", ["preview"], [
                ("From the top", lambda: self.seek(0.0), ""),
                ("From this line", self.play_from_line, ""),
            ]),
        ]

    def _set_play_btn(self):
        """Play/Pause text plus a drawn icon in the button's own ink, sized
        to its cap height; the icon is remade only when one of those moves."""
        b = self.play_btn
        player = getattr(self, "player", None)
        playing = bool(player and player.playing())
        ink = b.palette().color(QPalette.ColorRole.ButtonText)
        h = max(6, round(b.fontMetrics().capHeight()))
        key = (playing, ink.rgba(), h, b.devicePixelRatioF())

        if key != self._play_icon_key:
            self._play_icon_key = key

            b.setIcon(_transport_icon(playing, ink, h, key[3]))
            b.setIconSize(QSize(h, h))

        b.setText(" Pause" if playing else " Play")

    def _transport(self):
        """Every control on the transport bar, made once and laid out by
        `_lay_transport` (classic: `_classic_items` in one row)."""
        items = self._classic_items = []
        put = items.append

        self._play_controls(put)
        self._speed_controls(put)
        self._volume_controls(put)
        self._vocal_controls(put)
        self._nudge_controls(put)
        self._lag_controls(put)
        self._tapping_controls(put)
        self._link_controls(put)
        self._tapping_choice()

    def _play_controls(self, put) -> None:
        self.play_btn = QPushButton(" Play")
        self._play_icon_key = None

        self.play_btn.setProperty("primary", "1")
        self.play_btn.setMinimumHeight(T.px(34))
        self.play_btn.setMinimumWidth(T.px(104))
        self.play_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.play_btn.clicked.connect(self.toggle)
        self._set_play_btn()
        put(self.play_btn)

        self.clock_lbl = Clock("0:00.000")

        self.clock_lbl.setFont(T.font(15, 500, mono=True))
        self.clock_lbl.setMinimumWidth(T.px(108))
        self.clock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.clock_lbl.setStyleSheet(
            f"background:{T.INK_1}; border:1px solid {T.LINE};"
            f" border-radius:{T.R_BUTTON}px; padding:6px 8px; color:{T.TEXT};")
        put(self.clock_lbl)
        put(("space", 6))

    def _speed_controls(self, put) -> None:
        speed = self.speed_lbl = QLabel("speed")

        speed.setProperty("hint", "1")
        put(speed)

        self.rate_slider = QSlider(Qt.Orientation.Horizontal)

        self.rate_slider.setRange(int(RATE_MIN * 100), int(RATE_MAX * 100))
        self.rate_slider.setSingleStep(5)
        self.rate_slider.setPageStep(25)
        self.rate_slider.setValue(int(round(100 * max(RATE_MIN, min(
            RATE_MAX, float(K.config().get("rate", 1.0)))))))
        self.rate_slider.setFixedWidth(T.px(118))
        self.rate_slider.setTickInterval(25)
        self.rate_slider.setTickPosition(QSlider.TickPosition.NoTicks)
        self.rate_slider.setToolTip("Playback speed. Local audio only.")
        self.rate_slider.valueChanged.connect(self._rate)
        put(self.rate_slider)

        self.rate_lbl = QLabel("1.00×")

        self.rate_lbl.setProperty("hint", "1")
        self.rate_lbl.setMinimumWidth(T.px(44))
        self.rate_lbl.setFont(T.font(12, 500, mono=True))
        put(self.rate_lbl)
        put(("space", 6))

    def _volume_controls(self, put) -> None:
        vol = self.vol_word = QLabel("volume")

        vol.setProperty("hint", "1")

        self._vol_quiet = False
        self._vol_save = QTimer(self)

        self._vol_save.setSingleShot(True)
        self._vol_save.setInterval(500)
        self._vol_save.timeout.connect(self._keep_volume)

        self.vol_slider = VolumeSlider(Qt.Orientation.Horizontal)

        self.vol_slider.setRange(0, 100)
        self.vol_slider.setFixedWidth(T.px(104))
        self.vol_slider.setValue(int(round(
            float(K.config().get("volume", 0.9)) * 100)))
        self.vol_slider.setToolTip("Volume. With Spotify, this is Spotify's "
                                   "own volume.")
        self.vol_slider.valueChanged.connect(self._volume)

        self.vol_lbl = QLabel(f"{self.vol_slider.value()}%")

        self.vol_lbl.setProperty("hint", "1")
        self.vol_lbl.setMinimumWidth(T.px(44))
        self.vol_lbl.setFont(T.font(12, 500, mono=True))

        self.vol_strip = VolumeStrip(self.vol_slider, [vol, self.vol_lbl])

        self.vol_strip.setSizePolicy(QSizePolicy.Policy.Fixed,
                                     QSizePolicy.Policy.Preferred)
        self.vol_strip.setToolTip(self.vol_slider.toolTip())
        put(self.vol_strip)
        put(("space", 6))

    def _vocal_controls(self, put) -> None:
        """How much of the backing plays under the separated vocal."""
        self.voc_lbl = QLabel("vocal")

        self.voc_lbl.setProperty("hint", "1")
        put(self.voc_lbl)

        self.voc_slider = QSlider(Qt.Orientation.Horizontal)

        self.voc_slider.setRange(0, 100)
        self.voc_slider.setSingleStep(5)
        self.voc_slider.setPageStep(25)
        self.voc_slider.setFixedWidth(T.px(104))
        self.voc_slider.setValue(0)
        self.voc_slider.valueChanged.connect(self._vocal_mix)
        put(self.voc_slider)

        self.voc_amt = QLabel("mix")

        self.voc_amt.setProperty("hint", "1")
        self.voc_amt.setMinimumWidth(T.px(40))
        self.voc_amt.setFont(T.font(12, 500, mono=True))
        put(self.voc_amt)

        self._voc_render = QTimer(self)

        self._voc_render.setSingleShot(True)
        self._voc_render.setInterval(350)
        self._voc_render.timeout.connect(self._vocal_apply)

        self._voc_busy = False

    def _nudge_controls(self, put) -> None:
        self.nudge_btns: list = []

        for label, fn in (("−5s", lambda: self.player.nudge(-5)),
                          ("−1s", lambda: self.player.nudge(-1)),
                          ("+1s", lambda: self.player.nudge(1)),
                          ("+5s", lambda: self.player.nudge(5))):
            b = QPushButton(label)

            b.setProperty("ghost", "1")
            b.clicked.connect(fn)
            self.nudge_btns.append(b)
            put(b)

        put(("space", 6))

    def _lag_controls(self, put) -> None:
        """The tap lag, drag sync's lead-in and the text size: classic only."""
        lag = self.lag_lbl = QLabel("tap lag")

        lag.setProperty("hint", "1")
        put(lag)

        self.lag_box = QDoubleSpinBox()

        self.lag_box.setRange(-500.0, 500.0)
        self.lag_box.setSingleStep(10.0)
        self.lag_box.setDecimals(0)
        self.lag_box.setSuffix(" ms")
        self.lag_box.setValue(float(K.config().get("tap_lag_ms", 0.0)))

        OD.mode = str(K.config().get("out_delay", "auto"))

        self.lag_box.setToolTip(settings.TAP_LAG_NOTE)
        self.lag_box.valueChanged.connect(
            lambda v: K.remember(tap_lag_ms=float(v)))
        put(self.lag_box)

        self.preroll_lbl = QLabel("replay lead-in")

        self.preroll_lbl.setProperty("hint", "1")
        put(self.preroll_lbl)

        self.preroll_box = QDoubleSpinBox()

        self.preroll_box.setRange(0.0, 10.0)
        self.preroll_box.setSingleStep(0.5)
        self.preroll_box.setDecimals(1)
        self.preroll_box.setSuffix(" s before")
        self.preroll_box.setValue(float(K.config().get("drag_preroll", 1.5)))
        self.preroll_box.setToolTip(
            "How long before a line a replay starts.")
        self.preroll_box.valueChanged.connect(
            lambda v: K.remember(drag_preroll=float(v)))
        put(self.preroll_box)
        put(("space", 6))

        self.size_btns: list = []

        for label, delta, tip in (("A−", -0.1, "Smaller text.  (Ctrl+−)"),
                                  ("A+", 0.1, "Bigger text.  (Ctrl+=)")):
            b = QPushButton(label)

            b.setProperty("ghost", "1")
            b.setToolTip(tip)
            b.clicked.connect(lambda _c=False, d=delta: self.bump_scale(d))
            self.size_btns.append(b)
            put(b)

    def _tapping_controls(self, put) -> None:
        """Which voices are tapped, and whether the page follows."""
        tapping = self.tapping_lbl = QLabel("tapping")

        tapping.setProperty("hint", "1")
        put(tapping)

        self.tap_box = QComboBox()

        for label in TAP_LABELS.values():
            self.tap_box.addItem(label)

        self.tap_box.setCurrentText(TAP_LABELS[self._tap_mode()])
        self.tap_box.setToolTip("Which voices the timing keys step through.")
        self.tap_box.currentTextChanged.connect(self._tapping)
        put(self.tap_box)

        self.follow_box = G.Switch("follow")

        self.follow_box.setChecked(True)
        self.follow_box.setToolTip("Scroll with the playhead.")
        self.follow_box.toggled.connect(self._follow)
        put(self.follow_box)
        put(("stretch",))

    def _link_controls(self, put) -> None:
        """What comes next, the song, and the link to the player."""
        self.tap_lbl = QLabel("")

        self.tap_lbl.setProperty("hint", "1")
        _shrinkable(self.tap_lbl, 260)
        self.tap_lbl.setAlignment(Qt.AlignmentFlag.AlignRight
                                  | Qt.AlignmentFlag.AlignVCenter)
        put(self.tap_lbl)
        put(("space", 14))

        self.track = QLabel("—")

        self.track.setProperty("hint", "1")
        _shrinkable(self.track, 320)
        put(self.track)
        put(("space", 10))

        self.live = G.Switch("Show in Mild Lyrics")

        self.live.setChecked(True)
        self.live.setToolTip("Show your edits live in Mild Lyrics.")
        self.live.toggled.connect(self._live_toggled)
        put(self.live)

        self.link_dot = Caption("● no player")

        self.link_dot.setProperty("hint", "1")
        put(self.link_dot)

        self.offset_lbl = Caption("")

        self.offset_lbl.setProperty("hint", "1")
        self.offset_lbl.setToolTip(
            "Mild Lyrics' timing offset. It is not saved into the file.")
        put(self.offset_lbl)

    def _tapping_choice(self) -> None:
        """The new look's buttons for the tapping box, each following the other."""
        self.tap_seg = G.Segmented(list(TAP_LABELS), self._tap_mode(),
                                   labels=TAP_LABELS)

        self.tap_seg.setToolTip(self.tap_box.toolTip())
        self.tap_seg.picked.connect(
            lambda k: self.tap_box.setCurrentText(TAP_LABELS[k]))
        self.tap_box.currentTextChanged.connect(
            lambda t: self.tap_seg.set_value(next(
                (k for k, v in TAP_LABELS.items() if v == t), "all")))

    def _file_actions(self) -> None:
        """The file shortcuts, with no menu bar to hang them off."""
        does = {
            "Bigger text": lambda: self.bump_scale(0.1),
            "Smaller text": lambda: self.bump_scale(-0.1),
            "Text back to its own size": lambda: (T.set_scale(1.0),
                                                  self.apply_scale()),
            "New lyric": self.new_doc,
            "Open a lyric": lambda: self.open_lyric(""),
            "Import words": self.show_import,
            "Save": self.save,
            "Save a copy": lambda: self.save(True),
            "Open audio": lambda: self.open_audio(""),
            "Undo": self.undo,
            "Redo": self.redo,
            "Find lyrics": self.find_open,
            "Replace in lyrics": lambda: self.find_open(replace=True),
        }

        for keyseq, what in K.FIXED:
            fn = does.get(what)

            if fn is None:
                continue

            act = QAction(what, self)

            act.setShortcut(QKeySequence(keyseq))
            act.triggered.connect(fn)
            self.addAction(act)
