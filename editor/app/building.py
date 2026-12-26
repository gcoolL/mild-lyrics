"""The window built: pages, bars and tools."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget,
)

from .. import keys as K, settings
from ..audio import scrub as SCRUB, vocal_look as VL, waveform, wordplay as WP
from ..splits import splits_ui as SU
from ..widgets import glass as G, gpu as GPU, theme as T
from system import interface as IFACE
from ..lineview import LineList
from ..widgets.ribbon import MODES, Ribbon
from ..start import StartPage
from ..widgets.syncbar import SyncBar
from .common import _scroller
from .widgets import _hrule, _shrinkable, Caption, Row


class Building:
    """The window built: pages, bars and tools."""

    # ------------------------------------------------------------- building
    def _build(self) -> None:
        T.scale()
        T.accent()
        T.set_look(IFACE.get())
        self._repalette()

        app = QApplication.instance()

        if app is not None:
            app.setFont(T.font(13, 500))

        self.setStyleSheet(self._sheet())

        self.backdrop = G.Backdrop()

        self.setCentralWidget(self.backdrop)

        floor = QVBoxLayout(self.backdrop)

        floor.setContentsMargins(0, 0, 0, 0)

        self.stack = QStackedWidget()
        row = QHBoxLayout()

        row.setSpacing(0)
        row.addWidget(self.stack, 1)

        # The multiplayer panel's place while the start page shows; on the
        # editing page it is beside the lyric (list_row) -- see collab.dock.
        self.start_side = QVBoxLayout()

        self.start_side.setContentsMargins(0, 0, 0, 0)
        row.addLayout(self.start_side)
        floor.addLayout(row)

        self.start = StartPage(self)

        self.start.loaded.connect(self.take_doc)
        self.stack.addWidget(self.start)

        self.keys = K.Keys(self, self._key_handlers(), self.key_possible)

        self.stack.addWidget(self._editor_page())
        self.stack.setCurrentIndex(0)

        self.drawer = G.Drawer(self.keys,
                               lambda: settings.sections(classic=False),
                               self.backdrop,
                               extra=("Splits", lambda: SU.SplitsPage(
                                   lambda: self.split_settings()[1])))

        self.drawer.changed.connect(self.apply_settings)
        self.drawer.interface.connect(self.set_interface)

        self.toast = G.Toast(self.backdrop)

        # Both come up over the waveform and the list -- see gpu.overlay.
        GPU.overlay(self.drawer)
        GPU.overlay(self.toast)
        self.backdrop.installEventFilter(self)

        self._iface_watch = IFACE.Watch(self, self._iface_from_player)

        self.set_mode("edit")
        self._file_actions()
        self._lay_page()

    @staticmethod
    def _sheet() -> str:
        return T.sheet_new() if T.LOOK == "new" else T.sheet()

    def classic(self) -> bool:
        return T.LOOK != "new"

    def _editor_page(self) -> QWidget:
        """The editing page, built once: `_lay_page` arranges the same widgets
        classic or new."""
        page = QWidget()
        self.page_box = QVBoxLayout(page)

        self.page_box.setSpacing(0)

        self._build_ribbon()
        self._transport()
        self._build_holders()
        self._build_waveform()
        self._build_sync_pad()
        self._build_drag_bar()
        self._bring_split_settings_up()
        self._build_list()
        self._build_status()
        self._roman_look()

        if K.config().get("wave_folded"):
            self.toggle_fold()

        return page

    def _build_ribbon(self) -> None:
        self.ribbon = Ribbon(self._ribbon_spec())

        self.ribbon.mode_changed.connect(self.set_mode)

        self._tips = {label: b.toolTip()
                      for g, _modes in self.ribbon.groups
                      for label, b in g.buttons.items()}

        self.keys.changed.connect(self.retip)
        self.retip()
        self.ribbon.setMinimumWidth(self.ribbon.sizeHint().width())

        self.ribbon_scroll = _scroller(self.ribbon)

        for name in ("Save", "Time selection"):
            b = self.ribbon.button(name)

            if b is not None:
                b.setProperty("primary", "1")

        self.ribbon_rule = _hrule()

    def _build_holders(self) -> None:
        """What the transport's controls and the new toolbar are laid in."""
        self.transport_holder = QWidget()
        self.tc_lay = QHBoxLayout(self.transport_holder)
        self.transport_scroll = _scroller(self.transport_holder)
        self.transport_new = G.glass()
        # Wraps where the window is narrower than the bar -- see G.Wrap.
        self.tn_lay = G.Wrap(self.transport_new)
        self.nudge_well = QFrame()

        self.nudge_well.setProperty("well", "1")

        self.nw_lay = QHBoxLayout(self.nudge_well)
        self.link_frame = QFrame()

        self.link_frame.setProperty("splitl", "1")

        self.lf_lay = QHBoxLayout(self.link_frame)
        self.toolbar = self._toolbar()

    def _build_waveform(self) -> None:
        self.strip_w = Row()
        self.strip_lay = QHBoxLayout(self.strip_w)
        self.wave_box = QFrame()
        wl = self.wave_lay = QVBoxLayout(self.wave_box)

        wl.setSpacing(2)
        self._build_wave_head(wl)

        self.wave = waveform.Wave()

        self._wire_waveform()
        wl.addWidget(self.wave, 1)
        self.strip_lay.addWidget(self.wave_box, 1)

    def _build_wave_head(self, wl) -> None:
        """The line over the waveform: its name, its switches and its fold."""
        head = self.wave_head = QHBoxLayout()
        self.wave_cap = QLabel("Waveform")

        self.wave_cap.setProperty("caption", "1")
        self.wave_cap.setFont(T.font(10, 600, caps=True))
        head.addWidget(self.wave_cap)
        head.addStretch(1)

        self.roman_wave_sw = G.Switch("Reading only")

        self.roman_wave_sw.setToolTip("Label the blocks with the romanisation "
                                      "instead of the words")
        self.roman_wave_sw.setChecked(bool(settings.roman("roman_wave")))
        self.roman_wave_sw.toggled.connect(
            lambda on: self.apply_settings(self._keep(roman_wave=bool(on))))
        head.addWidget(self.roman_wave_sw)

        self.lanes_note = QLabel("")

        self.lanes_note.setProperty("faint", "1")
        head.addWidget(self.lanes_note)

        self.lanes_btn = QPushButton("")

        self.lanes_btn.setProperty("ghost", "1")
        self.lanes_btn.setToolTip("Voices that overlap get a lane each")
        self.lanes_btn.clicked.connect(self.toggle_lanes)
        head.addWidget(self.lanes_btn)

        self.fold_btn = QPushButton("fold ▲")

        self.fold_btn.setProperty("ghost", "1")
        self.fold_btn.clicked.connect(self.toggle_fold)
        head.addWidget(self.fold_btn)
        wl.addLayout(head)

    def _wire_waveform(self) -> None:
        """The waveform's settings, and what plays, scrubs and moves with it."""
        self.wave.lanes_all = bool(K.config().get("lanes_all", True))
        self.wave.show_loose = bool(K.config().get("wave_loose", True))
        self.wave.drag_edit = bool(K.config().get("wave_drag", True))
        self.wave.scrubs = bool(K.config().get("wave_scrub", True))

        self._wave_scroll()
        self._beat_setup(K.config())

        self.wave.look = VL.look()

        self.wave.set_tall(T.px(float(K.config().get("wave_height",
                                                     waveform.TALL))))
        self.wave.seeked.connect(self.seek)
        self._scrub_pace()

        self.scrubber = SCRUB.Scrubber(self)
        self._scrub_resume = None
        self._scrub_from = 0.0
        self._scrub_voiced = False

        self.wave.scrub_began.connect(self._scrub_began)
        self.wave.scrubbed.connect(self._scrubbed)
        self.wave.scrub_ended.connect(self._scrub_ended)
        self.wave.follow_changed.connect(
            lambda on: self.follow_box.setChecked(on))
        self.wave.retimed.connect(self._dragged)
        self.wave.let_go.connect(lambda: setattr(self, "_dragging", False))
        self.wave.picked.connect(self._wave_picked)

        self._word_stop = None

        self.word_player = WP.WordPlayer(self)

        self.word_player.failed.connect(self.say)

        self._word_lit = None           # (line, voice, syl, the Syl) being played alone

        self.wave.word_heard.connect(self.hear_word)

    def _build_sync_pad(self) -> None:
        self.sync_pad = K.SyncPad(self.keys)

        self.sync_pad.fired.connect(self.fire)
        self.strip_lay.addWidget(self.sync_pad, 0, Qt.AlignmentFlag.AlignBottom)
        self._fold_look()
        self.strip_w.resized.connect(self._fit_pad)
        self.keys.changed.connect(self._fold_look)

    def _build_drag_bar(self) -> None:
        self.bar = SyncBar()
        self.bar.ok = self._sweep_ok

        self.bar.begin.connect(self._sweep_begin)
        self.bar.moved.connect(self._sweep_to)
        self.bar.done.connect(self._sweep_done)
        self.bar.cancelled.connect(self._sweep_cancelled)
        self._dress_bar()

        self.bar_box = QFrame()
        bl = QVBoxLayout(self.bar_box)

        bl.setContentsMargins(0, 0, 0, 0)
        bl.addWidget(self.bar)
        self.bar_box.setVisible(False)

    @staticmethod
    def _bring_split_settings_up() -> None:
        """Settings kept by an older version, brought to today's defaults."""
        if not K.config().get("split_auto_on_1218"):
            # Once: both on. A config written by the Settings window before
            # 12-18 holds the old defaults (off).
            K.remember(split_auto=True, split_auto_after=True,
                       split_auto_on_1218=True)

        if not K.config().get("split_learned_1223"):
            # Once: Auto split saves the rule each time it runs, so a stored
            # "sung" is the old default rather than a choice.
            if K.config().get("split_method") == "sung":
                K.remember(split_method="learned", split_learned_1223=True)
            else:
                K.remember(split_learned_1223=True)

    def _build_list(self) -> None:
        self.list = LineList()
        self.list.auto_split = self.auto_split_args
        self.list.split_args = self.split_args
        self.list.ask_ways = lambda words, lang=None: SU.ask_ways(
            self, words, lang or self.split_settings()[1])
        self.list.tap_mode = self._tap_mode()

        self.list.will_edit.connect(self.push_undo)
        self.list.edited.connect(self._list_edited)
        self.list.cursor_changed.connect(self._cursor_moved)
        self.list.word_changed.connect(self.remember_word)
        self.list.selection_changed.connect(self._selection_changed)
        self.list.seek_to.connect(self.seek)
        self.list.armed.connect(lambda _i, _v: self.fill_bar())
        self.list.roman_edited.connect(self._roman_typed)
        self.list.said.connect(self.say)

        self.list_box = QFrame()
        ll = self.list_lay = QVBoxLayout(self.list_box)

        ll.setContentsMargins(0, 0, 0, 0)
        self._find_bar(ll)
        ll.addWidget(self.list)

        self.list_row = QWidget()
        self.list_row_lay = QHBoxLayout(self.list_row)

        self.list_row_lay.setContentsMargins(0, 0, 0, 0)
        self.list_row_lay.addWidget(self.list_box, 1)

    def _build_status(self) -> None:
        self.status = QLabel("")

        self.status.setProperty("hint", "1")
        _shrinkable(self.status, 16777215)

        self.status_row = QWidget()
        self.sr_lay = QHBoxLayout(self.status_row)

    # ------------------------------------------------------ the new toolbar
    NEW_BAR = {
        "edit": ([("Words", "Auto split…")],
                 [("Lines", ["Lines"]), ("Words", ["Words"]),
                  ("Voices", ["Voices"]), ("Romanisation", ["Romanisation"])]),
        "timing": ([("Timing", "−0.05s"), ("Timing", "−0.01s"),
                    ("Timing", "Offset…"),
                    ("Timing", "+0.01s"), ("Timing", "+0.05s")],
                   [("Timing", ["Timing", "Timing 2"]), ("Vocal", ["Vocal"]),
                    ("Lines", ["Lines"])]),
        "drag": ([("Drag sync", "Clear the row"),
                  ("Drag sync", "Where I left off")],
                 [("Drag sync", ["Drag sync"]), ("Timing", ["Timing"]),
                  ("Lines", ["Lines"])]),
        "preview": ([("Preview", "From the top"),
                     ("Preview", "From this line")], []),
    }

    ACT_KEYS = {"Split": "split_line", "Merge": "merge_lines",
                "Duplicate": "duplicate", "Main / duet": "flip_agent",
                "Song part…": "song_part",
                "Start": "sync_start", "Commit": "sync_next",
                "End": "sync_end", "Snap taps": "snap_taps",
                "Play the row": "drag_replay",
                "Skip it": "drag_skip"}

    DANGER = {"Delete", "Clear", "Clear the row", "Clear romanisation"}

    def _groups_by_name(self) -> dict:
        """The ribbon's groups by name; a second group of the same name is
        "Timing 2"."""
        out: dict = {}

        for name, _modes, items in self._ribbon_spec():
            key = name if name not in out else f"{name} 2"
            out[key] = items

        return out

    def _item(self, label: str, fn, tip: str) -> dict:
        key = ""
        act = self.ACT_KEYS.get(label)

        if act:
            key = self.keys.label(act)
        elif label in ("Import…", "Save"):
            key = {"Import…": "Ctrl+I", "Save": "Ctrl+S"}[label]

        toggle = {"Vocal view": lambda: bool(self.wave.show_vocal),
                  "Spectrogram": lambda: bool(self.wave.show_spec
                                              and not self.wave.show_vocal),
                  "Marks": lambda: bool(self.wave.show_marks),
                  "Snap taps": lambda: bool(
                      K.config().get("tap_attack_snap", False)),
                  "Show romanisation": lambda: bool(
                      settings.roman("roman_show"))}.get(label)
        first = tip.split("\n\n")[0]

        return {"label": {"↑": "Move up", "↓": "Move down"}.get(label, label),
                "tip": first, "fn": fn, "key": key, "toggle": toggle,
                "danger": label in self.DANGER}

    def _toolbar(self) -> QWidget:
        bar = QWidget()
        # Wraps where the window is narrower than the bar -- see G.Wrap.
        lay = G.Wrap(bar, T.px(10))
        groups = self._groups_by_name()

        def file_items():
            skip = {"Save", "Save as / export…", "Keys…", "Settings…"}

            return [self._item(label, fn, tip)
                    for label, fn, tip in groups["File"] if label not in skip]

        self.file_btn = G.MenuButton("File", file_items, 380)

        lay.add(self.file_btn)

        self.save_btn = QPushButton("Save")

        self.save_btn.setProperty("primary", "1")
        self.save_btn.setToolTip("Save the TTML.  (Ctrl+S)")
        self.save_btn.clicked.connect(lambda: self.save())

        # One split button: Save is still one click, and everything else
        # about saving is under its ▾ -- the two halves of one pill.
        self.save_more = QPushButton("▾")

        self.save_more.setProperty("primary", "1")
        self.save_more.setCursor(Qt.CursorShape.PointingHandCursor)
        self.save_more.setToolTip("Save as / export")
        self.save_more.clicked.connect(lambda: self._pop(self._save_items()))
        self.save_btn.setProperty("split", "left")
        self.save_more.setProperty("split", "right")

        split = QWidget()
        sl = QHBoxLayout(split)

        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        sl.addWidget(self.save_btn)
        sl.addWidget(self.save_more)
        lay.add(split, glue=True)
        lay.add(G.rule(), sep=True)

        self.mode_seg = G.Segmented([k for k, _l, _t in MODES], "edit", big=True,
                                    labels={k: l for k, l, _t in MODES})

        for k, _l, tip in MODES:
            self.mode_seg.buttons[k].setToolTip(tip)

        self.mode_seg.picked.connect(self.ribbon.set_mode)
        lay.add(self.mode_seg, glue=True)
        lay.add(G.rule(), sep=True)

        self.tool_inline = QStackedWidget()

        lay.add(self.tool_inline, glue=True)

        who_w = QWidget()
        who = QVBoxLayout(who_w)

        who.setContentsMargins(0, 0, 0, 0)
        who.setSpacing(1)

        # One line each, cut short with an ellipsis and whole in the tooltip.
        # The artists used to wrap, and squeezed they went a word to a line
        # down the side of the toolbar, which grew to fit them.
        self.title_lbl = Caption("", floor=T.px(160))

        self.title_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.title_lbl.setStyleSheet(f"font-size:{T.px(15)}px; font-weight:700;")

        self.artist_lbl = Caption("", floor=T.px(160))

        self.artist_lbl.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.artist_lbl.setStyleSheet(f"font-size:{T.px(13)}px; font-weight:500;"
                                      " color: rgba(234,234,234,153);")
        for w in (self.title_lbl, self.artist_lbl):
            w.setMaximumWidth(T.px(560))
            w.setMinimumWidth(0)
            w.setSizePolicy(QSizePolicy.Policy.Preferred,
                            QSizePolicy.Policy.Preferred)
            who.addWidget(w)

        lay.add(who_w, right=True)
        lay.add(G.rule(), glue=True)

        self.keys_btn = QPushButton("Keys")

        self.keys_btn.setProperty("quiet", "1")
        self.keys_btn.clicked.connect(lambda: self.drawer.open("Keys"))
        lay.add(self.keys_btn, glue=True)

        self.settings_btn = QPushButton("Settings")

        self.settings_btn.setProperty("quiet", "1")
        self.settings_btn.clicked.connect(lambda: self.drawer.open("Settings"))
        lay.add(self.settings_btn, glue=True)
        return bar

    def _fill_toolbar(self) -> None:
        """The two or three commands each mode uses most and ▾ for the rest,
        one stacked page per mode so switching modes never resizes the
        window."""
        stack = self.tool_inline

        while stack.count():
            page = stack.widget(0)

            stack.removeWidget(page)
            page.hide()
            page.deleteLater()

        groups = self._groups_by_name()

        for mode in self.NEW_BAR:
            stack.addWidget(self._tool_page(mode, groups))

        self._show_tools()

    def _tool_page(self, mode: str, groups: dict) -> QWidget:
        page = QWidget()
        lay = QHBoxLayout(page)

        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(T.px(10))

        inline, menus = self.NEW_BAR[mode]
        shown = set()

        for group, label in inline:
            got = next(((lb, fn, tip) for lb, fn, tip in groups.get(group, [])
                        if lb == label), None)

            if got is None:
                continue

            lb, fn, tip = got
            b = QPushButton(lb)

            b.setToolTip(tip.split("\n\n")[0] + self._hint(
                self.ACT_KEYS.get(lb, "")) if self.ACT_KEYS.get(lb) else tip)
            b.clicked.connect(lambda _c=False, f=fn: f())
            lay.addWidget(b)
            shown.add(lb)

        for name, parts in menus:
            def items(parts=parts, mode=mode):
                out = []

                for part in parts:
                    for lb, fn, tip in groups.get(part, []):
                        if lb in shown:
                            continue

                        if mode != "edit" and lb in ("Start", "Commit", "End"):
                            continue

                        out.append(self._item(lb, fn, tip))

                return out

            lay.addWidget(G.MenuButton(name, items))

        lay.addStretch(1)
        return page

    def _show_tools(self) -> None:
        mode = self.list.mode if hasattr(self, "list") else "edit"
        modes = list(self.NEW_BAR)

        if mode in modes and self.tool_inline.count() == len(modes):
            self.tool_inline.setCurrentIndex(modes.index(mode))
