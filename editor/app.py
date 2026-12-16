"""The TTML Editor's window: the lyric line per line, and the audio under it.
Ribbon, transport, waveform, drag-sync bar and lyric list; modes decide what is
shown. Every change goes through `do()`."""
from __future__ import annotations

import itertools
import pathlib
import sys
import time
import traceback

from PyQt6.QtCore import QObject, QPoint, QRectF, QSize, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import (QAction, QColor, QFont, QIcon, QKeySequence,
                         QPainter, QPainterPath, QPalette, QPixmap)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QScrollArea, QSizePolicy,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QPushButton, QSlider, QStackedWidget,
    QVBoxLayout, QWidget,
)

PUSH_MS = 180
CHROME_HZ = 30.0

_HERE = pathlib.Path(__file__).resolve().parent
_ROOT = _HERE.parent
sys.path[:0] = [str(p) for p in (_ROOT / "mild-lyrics", _ROOT)
                if str(p) not in sys.path]

import saves  # noqa: E402  (mild-lyrics/saves.py, on the path above)
from frame_clock import FrameClock  # noqa: E402  (mild-lyrics/frame_clock.py)
from . import (backups, collab_ui, dashes, keys as K,                # noqa: E402
               lineview as lineview_mod, model as M, ops, settings, sources,
               syncbar as syncbar_mod, vocalmap, waveform, worddrag)
from .lineview import LineList                                        # noqa: E402
from .link import Link                                                # noqa: E402
from .player import LocalPlayer, Player, SpotifyPlayer                # noqa: E402
from . import player as PLAYER                                        # noqa: E402
from .ribbon import Ribbon                                            # noqa: E402
from .syncbar import SyncBar                                          # noqa: E402
from .start import (AudioPick, GeniusRomanFind, StartPage,             # noqa: E402
                    _reason, read_lyric)

AUDIO = "Audio (*.wav *.flac *.mp3 *.m4a *.ogg *.opus *.aac *.webm);;All files (*)"
from . import theme as T
from . import glass as G
from . import gpu as GPU
from . import keytime
from . import push_render as PR
from . import splits_ui as SU
from . import vocal_look as VL
from . import history as H
import interface as IFACE  # noqa: E402  (mild-lyrics/interface.py)
import lyric_doc as SL  # noqa: E402
import lyric_formats as F  # noqa: E402  (mild-lyrics/lyric_formats.py)
import audio_analysis as AA  # noqa: E402  (mild-lyrics/audio_analysis.py)
import out_delay as OD  # noqa: E402  (mild-lyrics/out_delay.py)


def _transport_icon(playing: bool, color: QColor, h: int, dpr: float) -> QIcon:
    """Pause bars or play triangle drawn h px tall: the glyphs came from a
    fallback font with bars of unequal width."""
    pm = QPixmap(round(h * dpr), round(h * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if playing:
        w, r = h * 0.3, h * 0.08
        p.drawRoundedRect(QRectF(h * 0.12, 0, w, h), r, r)
        p.drawRoundedRect(QRectF(h * 0.88 - w, 0, w, h), r, r)
    else:
        path = QPainterPath()
        path.moveTo(h * 0.14, 0)
        path.lineTo(h * 0.96, h / 2)
        path.lineTo(h * 0.14, h)
        path.closeSubpath()
        p.drawPath(path)
    p.end()
    return QIcon(pm)


def _fmt(t: float | None) -> str:
    if t is None:
        return "—"
    return f"{int(t) // 60}:{int(t) % 60:02d}.{int(round(t * 1000)) % 1000:03d}"


class Work(QObject):
    """One background errand, on a thread of its own.

    Everything slow here is either the network or the timing model, and both
    would freeze a window whose whole job is following audio in real time.
    """

    done = pyqtSignal(object, str)
    said = pyqtSignal(str)

    def __init__(self, fn) -> None:
        super().__init__()
        self.fn = fn

    def run(self) -> None:
        try:
            got = self.fn(self.said.emit)
        except Exception as exc:                        # noqa: BLE001
            traceback.print_exc()
            self.done.emit(None, f"{type(exc).__name__}: {exc}")
            return
        self.done.emit(got, "")


def _settle_heap() -> None:
    """gc.freeze what is held now, after a collection: the frozen are left
    out of every later pass, and freed by their counts as before; a cycle
    among them waits for the next settle, which unfreezes first."""
    import gc
    gc.unfreeze()
    gc.collect()
    gc.freeze()


def _send_push(ed, lines: int, text: str, tid: str, name: str) -> None:
    """Editor._push's last step, for a render made here or on its thread."""
    if not lines:
        if not ed._said_untimed:
            ed._said_untimed = True
            ed.say("nothing timed yet — the player keeps its own lyrics "
                   "until something is")
        return
    ed._said_untimed = False
    sent = ed.link.push(text, tid, name)
    _flog("push", sent=sent, lines=lines, tid=tid)


def _confirm(parent, row: dict) -> bool:
    """Ask before clearing one of the caches that is not merely derived.

    Only these get a question. Everything else on that dialogue comes back by
    itself and asking about it would train people to click through the one
    that matters.
    """
    return QMessageBox.question(
        parent, "Clear " + row["label"].lower() + "?",
        f"{row['label']} — {row['human']}\n\n{row['note']}\n\n"
        "This one is not just re-fetched. Clear it?") == \
        QMessageBox.StandardButton.Yes


# --------------------------------------------------------------------------
class Editor(QMainWindow):
    def __init__(self, args) -> None:
        super().__init__()
        self.setWindowTitle("Mild Lyrics TTML Editor")
        worddrag.install()
        _fit_screen(self, 1340, 880)
        saves.ensure()
        self.args = args
        self.doc = M.Doc()
        self._song_gen = 0          # moves whenever a different song is loaded
        self._auto_split_mark = (0, False, set())   # (song, whole, line uids)
        self.path: pathlib.Path | None = None
        self.dirty = False
        self._undo: list = []
        self._redo: list = []
        self._lanes: dict = {}
        self._jobs: list = []
        self._chore = None
        self._chore_worker = None
        self.song_id: int | None = None
        self.audio_url = ""      # where the open audio was downloaded from
        self.meta_extra: dict = {}
        self._said_untimed = False
        self._sweeping: dict | None = None

        self.link = Link(self)
        self.link.connected.connect(self._linked)
        self.link.state.connect(self._player_state)
        self._repush_at = 0.0
        self._following = False
        self._follow_sent = None
        self.link.refused.connect(
            lambda why: self.say(f"the player did not take that — {why}"))
        self.link.asked.connect(self._player_asked)
        self.player: Player = Player(self)
        # Multiplayer (collab_ui.py). Before _build: the ribbon names it.
        self.collab = collab_ui.Controller(self)
        # What you are syncing, on your Discord profile (discord_rpc.py).
        from . import discord_rpc
        self.discord_status = discord_rpc.Status(self)

        self._build()
        # Read once: a player made later (Calibrate's) must play as this one.
        PLAYER.ENGINE = "qt" if str(K.config().get(
            "play_engine", "ffmpeg")).lower() == "qt" else "ffmpeg"
        self.set_source(args.source)

        # Once per refresh while anything moves -- see frame_clock -- and the
        # thirty a second the editor always ran at while nothing does.
        self._chrome_at = 0.0
        self._caps = settings.fps_caps(K.config())
        self.frames = FrameClock(self, self._frame, busy=self._moving,
                                 cap=self._frame_cap)
        self.frames.start()
        self.key_clock = keytime.KeyClock(self)
        self.push_timer = QTimer(self)
        self.push_timer.setSingleShot(True)
        self.push_timer.timeout.connect(self._push)
        self.save_timer = QTimer(self)
        self.save_timer.timeout.connect(self._autosave)
        self.save_timer.start(30000)
        self.state_timer = QTimer(self)
        self.state_timer.timeout.connect(self.link.flush)
        self.state_timer.timeout.connect(self.link.ask_state)
        self.state_timer.timeout.connect(self._follow_tick)
        self.state_timer.start(120)
        # In the desktop's media controls while a local file is being timed (editor/mpris.py).
        from . import mpris as ED_MPRIS
        self.mpris = ED_MPRIS.attach(self)

        if args.open:
            self.open_lyric(args.open)
        ask = {"title": getattr(args, "title", "").strip(),
               "artist": getattr(args, "artist", "").strip()}
        # The caller's names win over the file's: Mild Lyrics knows which song it is playing.
        for k, v in (("Title", ask["title"]), ("Artist", ask["artist"])):
            if v:
                self.doc.meta[k] = v
        if args.audio:
            self.open_audio(args.audio, named=ask if ask["title"] else None)
        elif getattr(args, "fetch", False) and ask["title"]:
            QTimer.singleShot(0, lambda: self.fetch_audio(ask=ask))   # "Time in the editor" from the player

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
        floor.addWidget(self.stack)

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
        self._transport()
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

        self.strip_w = QWidget()
        strip = self.strip_lay = QHBoxLayout(self.strip_w)
        self.wave_box = QFrame()
        wl = self.wave_lay = QVBoxLayout(self.wave_box)
        wl.setSpacing(2)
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
        self.wave = waveform.Wave()
        self.wave.lanes_all = bool(K.config().get("lanes_all", True))
        self.wave.show_loose = bool(K.config().get("wave_loose", True))
        self.wave.drag_edit = bool(K.config().get("wave_drag", True))
        self.wave.scrubs = bool(K.config().get("wave_scrub", True))
        self._wave_scroll()
        self._beat_setup(K.config())
        self.wave.look = VL.look()
        self.wave.setMinimumHeight(T.px(120))
        self.wave.setMaximumHeight(
            T.px(float(K.config().get("wave_height", 210.0))))
        self.wave.seeked.connect(self.seek)
        self._scrub_pace()
        from . import scrub as SCRUB
        self.scrubber = SCRUB.Scrubber(self)
        self._scrub_resume = None
        self._scrub_voiced = False
        self.wave.scrub_began.connect(self._scrub_began)
        self.wave.scrubbed.connect(self.scrubber.to)
        self.wave.scrub_ended.connect(self._scrub_ended)
        self.wave.follow_changed.connect(
            lambda on: self.follow_box.setChecked(on))
        self.wave.retimed.connect(self._dragged)
        self.wave.let_go.connect(lambda: setattr(self, "_dragging", False))
        self.wave.picked.connect(self._wave_picked)
        wl.addWidget(self.wave, 1)
        strip.addWidget(self.wave_box, 1)

        self.sync_pad = K.SyncPad(self.keys)
        self.sync_pad.fired.connect(self.fire)
        self.sync_pad.setFixedWidth(max(T.px(300),
                                        self.sync_pad.sizeHint().width()))
        strip.addWidget(self.sync_pad, 0, Qt.AlignmentFlag.AlignBottom)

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

        self.status = QLabel("")
        self.status.setProperty("hint", "1")
        _shrinkable(self.status, 16777215)
        self.status_row = QWidget()
        self.sr_lay = QHBoxLayout(self.status_row)
        self._roman_look()

        if K.config().get("wave_folded"):
            self.toggle_fold()
        return page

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
        from .ribbon import MODES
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
            box.addWidget(self.list_box, 1)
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
            box.addWidget(self.list_box, 1)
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
        self.sync_pad.setFixedWidth(max(T.px(360 if new else 300),
                                        self.sync_pad.sizeHint().width()))
        folded = self.wave.isHidden()
        self.fold_btn.setText(("Show ▼" if folded else "Hide ▲") if new
                              else ("unfold ▼" if folded else "fold ▲"))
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
                 "starts and stops. Needs torch and demucs."),
                ("Spectrogram", self.b_spectrogram, "Show the full mix's "
                 "spectrogram. Vocal view is better for finding word starts."),
                ("Marks", self.b_vocal_marks, "Show or hide the marks."),
                ("Snap taps", self.b_snap_taps, "Land F, G and H on the "
                 "nearest attack in the separated vocal."),
                ("Vocal report…", self.vocal_report, "Which marks are "
                 "unreliable, and which words are far from any singing."),
                ("Use own vocal…", self.b_vocal_own, "Use an isolated vocal "
                 "file you already have. It must be the same cut as the "
                 "song."),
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
        items: list = []
        put = items.append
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
        self._classic_items = items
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

    # ----------------------------------------------------------------- find
    def _find_bar(self, lay) -> None:
        """Ctrl+F: a bar over the list that walks every row matching a phrase.

        Lyrics repeat -- a chorus is the same words on many lines -- so a
        match is a ROW, not a phrase: each row that holds it is its own hit,
        counted "3 of 9", and Enter steps to the next one in document order.
        """
        self.find_box = QFrame()
        rows = QVBoxLayout(self.find_box)
        rows.setContentsMargins(6, 4, 6, 4)
        rows.setSpacing(4)
        row = QHBoxLayout()
        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Find in lyrics or their reading")
        self.find_count = QLabel("")
        self.find_count.setProperty("hint", "1")
        prev, nxt, swap, close = (QPushButton(t) for t in ("↑", "↓", "Replace…", "✕"))
        prev.setToolTip("Previous match (Shift+Enter)")
        nxt.setToolTip("Next match (Enter)")
        swap.setToolTip("Replace what is found (Ctrl+H)")
        swap.setCheckable(True)
        close.setToolTip("Close (Esc)")
        for w in (self.find_edit, self.find_count, prev, nxt, swap, close):
            row.addWidget(w, 1 if w is self.find_edit else 0)
        rows.addLayout(row)
        prev.clicked.connect(lambda: self.find_step(-1))
        nxt.clicked.connect(lambda: self.find_step(1))
        close.clicked.connect(self.find_close)
        self.find_edit.textChanged.connect(lambda _t: self.find_run())
        self.find_edit.installEventFilter(self)
        self.find_hits: list = []
        # The second row: what the found words become, a word or a whole line.
        self.replace_row = QWidget()
        row = QHBoxLayout(self.replace_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText(
            "Replace with (empty removes the words)")
        one, every = QPushButton("Replace"), QPushButton("Replace all")
        one.setToolTip("Replace in the row shown, and go to the next (Enter)")
        every.setToolTip("Replace in every row that has it")
        for w in (self.replace_edit, one, every):
            row.addWidget(w, 1 if w is self.replace_edit else 0)
        rows.addWidget(self.replace_row)
        one.clicked.connect(self.replace_one)
        every.clicked.connect(self.replace_every)
        self.replace_edit.installEventFilter(self)
        self.replace_swap = swap
        swap.toggled.connect(self._replace_shown)
        self.replace_row.setVisible(False)
        self.find_box.setVisible(False)
        lay.addWidget(self.find_box)

    @staticmethod
    def _fold(text: str) -> str:
        """Case, accents and punctuation set aside, so `don't` finds `Dont`."""
        return ops.fold(text)

    def _read_has(self, g, bare: str) -> bool:
        """Whether the row's romanisation says `bare` (folded, spaces out):
        Genius' spacing and the syllables' never agree on where words end."""
        said = {g.roman, g.roman_text_of_syls()}
        return any(bare in self._fold(r).replace(" ", "") for r in said if r)

    def find_open(self, replace: bool = False) -> None:
        self.find_box.setVisible(True)
        if replace:
            self.replace_swap.setChecked(True)
        self.find_edit.setFocus()
        self.find_edit.selectAll()
        self.find_run(jump=False)

    def _replace_shown(self, on: bool) -> None:
        self.replace_row.setVisible(on)
        if on and self.find_edit.text():
            self.replace_edit.setFocus()
            self.replace_edit.selectAll()
        elif not on:
            self.find_edit.setFocus()

    def _replace(self, rows) -> list:
        """Replace in these rows as one undo step; the rows that changed."""
        want, new = self.find_edit.text(), self.replace_edit.text()
        if not want.strip():
            self.say("type what to find first")
            return []
        self.list.commit_edit()
        self.push_undo()
        was = len(self.doc.lines)
        done, changed = ops.replace_all(self.doc, rows, want, new)
        if not done:
            self.do(None)
            self.say("nothing to replace: it is only in the reading"
                     if rows else "no matches")
            return []
        if settings.roman("roman_auto") and len(self.doc.lines) == was:
            ops.fill_roman(self.doc, settings.roman("roman_detail"),
                           settings.roman("roman_particles"),
                           sorted({i for i, _v in changed}))
        n = len(changed)
        self.do(f"replaced {done} in {n} row{'s' if n != 1 else ''}"
                if done > 1 else "replaced 1")
        return changed

    def replace_one(self) -> None:
        """The row shown: every match in it, then on to the next row."""
        if not self.find_hits:
            self.find_run()
        cur = self.list.found
        if cur not in self.find_hits:
            if self.find_hits:
                self.find_step(1)
            else:
                self.say("no matches")
            return
        was = len(self.doc.lines)
        changed = self._replace([cur])
        self.find_run(jump=False)
        if not self.find_hits:
            return
        # A row that went took its place in the list with it.
        stay = not changed or len(self.doc.lines) == was
        at = next((n for n, h in enumerate(self.find_hits)
                   if (h > cur if stay else h >= cur)), 0)
        self._find_go(at)

    def replace_every(self) -> None:
        if not self.find_hits:
            self.find_run(jump=False)
        self._replace(list(self.find_hits))
        self.find_run(jump=False)

    def find_close(self) -> None:
        self.find_box.setVisible(False)
        self.list.finds, self.list.found = set(), None
        self.find_hits = []
        self.list.viewport().update()
        self.list.setFocus()

    def find_run(self, jump: bool = True) -> None:
        """Re-scan every row (leads and backing voices alike)."""
        typed = self.find_edit.text()
        want = self._fold(typed)
        hits = []
        if want:
            bare = want.replace(" ", "")
            for i, ln in enumerate(self.list.doc.lines):
                for v, g in enumerate(ln.groups()):
                    if want in self._fold(g.text()) or self._read_has(g, bare):
                        hits.append((i, v))
        elif typed.strip():
            # Punctuation alone (’ or ...): the fold has nothing, so as written.
            hits = [(i, v) for i, ln in enumerate(self.list.doc.lines)
                    for v, g in enumerate(ln.groups()) if ops.row_has(g, typed)]
            want = typed.strip()
        self.find_hits = hits
        self.list.finds = set(hits)
        self.list.found = None
        if not hits:
            self.find_count.setText("no matches" if want else "")
            self.list.viewport().update()
            return
        if jump:
            # From where the cursor is, so typing more of a phrase does not
            # throw you to the top of the song.
            here = self.list.cursor[:2]
            at = next((n for n, h in enumerate(hits) if h >= here), 0)
            self._find_go(at)
        else:
            self.find_count.setText(f"{len(hits)} rows")
            self.list.viewport().update()

    def _find_go(self, n: int) -> None:
        self._find_at = n % len(self.find_hits)
        line, voice = self.find_hits[self._find_at]
        self.list.found = (line, voice)
        self.find_count.setText(f"{self._find_at + 1} of {len(self.find_hits)}")
        self.list.set_cursor(line, voice, 0)
        self.list.viewport().update()

    def find_step(self, d: int) -> None:
        if not self.find_hits:
            self.find_run()
            return
        cur = self.list.found
        at = self.find_hits.index(cur) if cur in self.find_hits else -1 if d > 0 else 0
        self._find_go(at + d)

    def eventFilter(self, obj, ev):                       # noqa: N802 (Qt name)
        if obj is getattr(self, "backdrop", None) and ev.type() == ev.Type.Resize:
            drawer = getattr(self, "drawer", None)
            if drawer is not None and drawer.isVisible():
                drawer.place()
            return False
        if obj is getattr(self, "find_edit", None) and ev.type() == ev.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Escape:
                self.find_close()
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.find_step(-1 if ev.modifiers()
                               & Qt.KeyboardModifier.ShiftModifier else 1)
                return True
        if obj is getattr(self, "replace_edit", None) and ev.type() == ev.Type.KeyPress:
            k = ev.key()
            if k == Qt.Key.Key_Escape:
                self.find_close()
                return True
            if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.replace_one()
                return True
        return super().eventFilter(obj, ev)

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
            "drag_replay": self.replay_row,
            "drag_skip": self.d_skip,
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
        return True, ""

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
        if not self.classic():
            self._lay_page()
        self.fit_bars()
        if not quiet:
            self.notify(f"text at {T.SCALE * 100:.0f}%")

    @staticmethod
    def _repalette() -> None:
        """Push the palette into the modules that cached it at import."""
        for mod in (waveform, lineview_mod, syncbar_mod):
            inks = getattr(mod, "_inks", None)
            if inks is not None:
                inks()

    def keys_dialogue(self) -> None:
        if not self.classic():
            self.drawer.open("Keys")
            return
        K.KeyDialogue(self.keys, self).exec()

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
            self.wave.setMaximumHeight(T.px(float(cfg.get("wave_height",
                                                          210.0))))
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

    def fire(self, action: str) -> None:
        """One of the three timing actions, wherever it was asked for."""
        if action in ("prev_word", "next_word"):
            self.list.step(-1 if action == "prev_word" else 1)
            return
        line, voice, k = self.list.settle_cursor()
        g = self.doc.group(line, voice)
        if g is None or not 0 <= k < len(g.syls):
            self.say("nothing to time — click a word first")
            return
        if not self.list.taps(voice):
            # Not even a start: the tapping choice says this voice is not
            # being timed, and a word half-timed by a stray key is worse
            # than one not timed at all. The colours say what to switch.
            self._tap_refused(voice, g.syls[k].text)
            return
        self.stamp_offset()
        # A key that waited for a busy window is stamped when it was pressed.
        waited = self.key_clock.waited() if hasattr(self, "key_clock") else 0.0
        if waited and self.player.playing():
            waited *= float(getattr(self.player, "_rate", 1.0) or 1.0)
        else:
            waited = 0.0
        pos = max(0.0, self.player.position() - self.tap_lag() - waited)
        if self.wave.scrub_at is not None:
            # Scrubbing: the word goes where the playhead is (and the sound
            # with it), no reaction time to take off.
            pos, waited = self.wave.scrub_at, 0.0
        if waited:
            _flog("tap-waited", ms=round(waited * 1000.0, 1))
        self.push_undo()
        s = g.syls[k]
        # Committing a word that never started has nothing to end: it is
        # the first tap of a run -- after a line filled from a repeat, the
        # cursor waits on the next line's first word -- so it starts it.
        if action == "sync_next" and not s.timed:
            action = "sync_start"
        # With the setting, a line's first word that only has a start (no
        # end past it yet) is started by Commit too, unless the last tap
        # was the one that started it. A fully timed word commits as usual.
        here = (self.doc.lines[line].uid, voice, k)
        if (action == "sync_next" and k == 0
                and (s.end is None or s.end <= s.start)
                and getattr(self, "_tap_started", None) != here
                and bool(K.config().get("commit_starts_line", False))):
            action = "sync_start"
        started = None
        raw = pos
        snapped = ""
        if action == "sync_start":
            pos, snapped = self._tap_snap(pos, "start", (line, voice, k))
            ops.set_time(self.doc, line, voice, k, pos, max(pos, s.end or pos))
            said = f"{s.text} starts at {_fmt(pos)}"
            started = (line, voice, k)
        else:
            # Commit ends this syllable where the next one starts: snapped as
            # that one's start, so its own letters decide the hiss look-back.
            moved = self.list.step(1)
            nxt_at = (tuple(self.list.cursor)
                      if action == "sync_next" and moved else None)
            pos, snapped = self._tap_snap(
                pos, "end" if action == "sync_end" else "start",
                nxt_at, after=s.start, voice=voice)
            ops.set_time(self.doc, line, voice, k, None, pos)
            said = f"{s.text} ends at {_fmt(pos)}"
            if nxt_at is not None:
                i2, v2, k2 = nxt_at
                nxt = self.doc.group(i2, v2).syls[k2]
                ops.set_time(self.doc, i2, v2, k2, pos,
                             max(pos, nxt.end or pos))
                said += f", {nxt.text} starts"
                started = (i2, v2, k2)
        if snapped == "kept clear":
            said += (f" (kept {ops.SNAP_GAP * 1000:.0f} ms after the one "
                     f"before, {(pos - raw) * 1000:+.0f} ms)")
        elif pos != raw:
            said += (f" (on the {'hiss' if snapped == 'hiss' else 'vocal'}, "
                     f"{(pos - raw) * 1000:+.0f} ms)")
        elif snapped == "contested":
            said += " (left: two attacks in reach)"
        self._tap_started = None
        if started is not None:
            i3, v3, k3 = started
            self._tap_started = (self.doc.lines[i3].uid, v3, k3)
            said = self._repeat_after_tap(*started) or said
        self.do(said, structural=False)

    def _tap_snap(self, pos: float, kind: str, at: tuple | None = None,
                  after: float | None = None,
                  voice: int | None = None) -> tuple[float, str]:
        """A tapped time for the syllable `at` (line, voice, k), moved onto a
        vocal attack by ops.snap_tap with the setting and vocal view on, and
        how; otherwise (pos, ""). Only attacks over the confidence floor."""
        cfg = K.config()
        vocal = getattr(self.wave, "vocal", None)
        if voice is None:
            voice = at[1] if at is not None else 0
        if vocal is None or not bool(cfg.get("tap_attack_snap", False)):
            return pos, ""
        if self.wave.scrub_at is not None:
            return pos, ""          # placed by hand at the playhead: left there
        if voice and not bool(cfg.get("tap_attack_adlibs", False)):
            return pos, ""
        reach = float(cfg.get("tap_attack_reach", 40.0)) / 1000.0
        try:
            marks = vocal.marks()
            if vocal.onset is not None and len(vocal.onset):
                strength = vocal.confidence()
                least = float(cfg.get("tap_attack_sure", 60.0)) / 100.0
                notes = marks.get("notes") or ()
            else:
                strength, least, notes = vocal.strengths(), 0.0, None
        except Exception:                                    # noqa: BLE001
            return pos, ""
        lo, hi = self._snap_bounds(at) if kind == "start" else (None, None)
        if after is not None:
            lo = max(lo or 0.0, after + ops.SNAP_GAP)
        from . import syllables as SY
        hiss = None
        if kind == "start" and at is not None:
            g = self.doc.group(at[0], at[1])
            s = g.syls[at[2]] if g is not None and at[2] < len(g.syls) else None
            if s is not None and SY.hiss_led(s.text, s.roman,
                                                     self._snap_lang()):
                hiss = vocal.hiss_start
        src = self._refine_src(vocal)
        place = ((lambda t, via: vocalmap.refine(src, t, hiss=via, side=pos))
                 if src else None)
        try:
            return ops.snap_tap(pos, kind, marks.get("starts") or (),
                                strength, marks.get("ends") or (), lo, hi,
                                reach, hiss, least, notes,
                                reach * ops.SNAP_SURE_REACH, place,
                                kind == "start" and self._next_open(at))
        except Exception:                                    # noqa: BLE001
            return pos, ""

    def _next_open(self, at: tuple | None) -> bool:
        """Whether the syllable after `at` (in its voice, or the next line's
        first for a lead's last) is still untimed."""
        if at is None:
            return False
        line, voice, k = at
        g = self.doc.group(line, voice)
        if g is not None and k + 1 < len(g.syls):
            return not g.syls[k + 1].timed
        if voice == 0 and line + 1 < len(self.doc.lines):
            nxt = self.doc.lines[line + 1].lead.syls
            return bool(nxt) and not nxt[0].timed
        return False

    def _refine_src(self, vocal) -> str:
        """The audio a snapped time is refined on: the kept stem for a vocal
        view, the song itself for a mixture one; "" when neither is here."""
        try:
            path = self.player.audio_path()
            if not path:
                return ""
            if getattr(vocal, "stems", True):
                stem = vocalmap.stem_path(path)
                return str(stem) if stem.exists() else ""
            return str(path)
        except Exception:                                    # noqa: BLE001
            return ""

    def _snap_bounds(self, at: tuple | None):
        """(lo, hi) for a start of syllable `at`: SNAP_GAP after the timed
        syllable before it in its voice, and before the timed one after."""
        if at is None:
            return None, None
        line, voice, k = at
        g = self.doc.group(line, voice)
        if g is None:
            return None, None
        prev = next((s.start for s in reversed(g.syls[:k]) if s.timed), None)
        if prev is None and k == 0 and voice == 0 and line > 0:
            prev = next((s.start for s in reversed(
                self.doc.lines[line - 1].lead.syls) if s.timed), None)
        nxt = next((s.start for s in g.syls[k + 1:] if s.timed), None)
        return (None if prev is None else prev + ops.SNAP_GAP,
                None if nxt is None else nxt - ops.SNAP_GAP)

    def _snap_lang(self) -> str:
        """The document's language for hiss_led, worked out once per doc."""
        got = getattr(self, "_snap_lang_of", None)
        if got is None or got[0] is not self.doc:
            got = (self.doc, self._lang())
            self._snap_lang_of = got
        return got[1]

    def _repeat_after_tap(self, line: int, voice: int, k: int) -> str | None:
        """A tap that opened a line sung earlier: time the rest from there,
        only while nothing else in that lead is timed; then move to the next
        untimed thing."""
        if voice != 0 or k != 0 or not bool(K.config().get("repeat_fill",
                                                            True)):
            return None
        said = self._run_after_tap(line)
        if said:
            return said
        lead = self.doc.lines[line].lead
        if any(s.timed for s in lead.syls[1:]):
            return None
        said = ops.fill_from_repeat(self.doc, line)
        if not said:
            return None
        self.list.relayout()
        # The walk from here on, a line at a time, as far as it needs to go.
        own = self.list.walk(range(line, line + 1))
        if own:
            first = None
            for c in itertools.chain(self.list.chips_from(line + 1), own):
                first = first or c
                i, v, kk = c
                g = self.doc.group(i, v)
                if g is not None and kk < len(g.syls) and not g.syls[kk].timed:
                    self.list.set_cursor(i, v, kk)
                    break
            else:
                if first is not None and first[0] != line:
                    self.list.set_cursor(*first)
        return said + " — the next tap starts what comes after it"

    def _run_after_tap(self, line: int) -> str | None:
        """A tap that opened a line of a grouped run: time the whole run (same
        guard), then move to its first untimed thing or past it."""
        run = ops.run_at(self.doc, line)
        if run is None:
            return None
        _n, at, size = run
        for o in range(size):
            for v, g in enumerate(self.doc.lines[at + o].groups()):
                for kk, s in enumerate(g.syls):
                    if s.timed and (at + o, v, kk) != (line, 0, 0):
                        return None
        said = ops.fill_part(self.doc, line)
        if not said:
            return None
        self.list.relayout()
        last = at + size - 1
        inside = [c for c in self.list.walk(range(at, last + 1))
                  if not self.doc.group(c[0], c[1]).syls[c[2]].timed]
        after = next(iter(self.list.chips_from(last + 1)), None)
        after = [after] if after is not None else []
        if inside:
            self.list.set_cursor(*inside[0])
            g = self.doc.group(inside[0][0], inside[0][1])
            return (said + f" — the next tap times “{g.text()}” on line "
                    f"{inside[0][0] + 1}, which the copy did not have")
        if after:
            self.list.set_cursor(*after[0])
        return said + " — the next tap starts what comes after it"

    def b_repeat(self) -> None:
        """Timing ▸ From a repeat: the same, by hand, over the selection."""
        sel = self.selected() or [self.list.cursor[0]]
        self.push_undo()
        done, why, runs = [], "", set()
        for i in sel:
            run = ops.run_at(self.doc, i)
            if run is not None:
                if run[1] in runs:
                    continue
                got = ops.fill_part(self.doc, i)
                if got:
                    runs.add(run[1])
                    done.append(got)
                    continue
            if ops.repeat_source(self.doc, i) is None:
                why = why or (f"line {i + 1} repeats no line timed before it")
                continue
            got = ops.fill_from_repeat(self.doc, i)
            if got:
                done.append(got)
            else:
                why = why or (f"line {i + 1} needs one syllable timed first "
                              f"— tap its first word, then this")
        if not done:
            self.say(why or "nothing to do")
            return
        self.do(done[0] if len(done) == 1
                else f"{len(done)} lines and runs timed from earlier repeats",
                structural=True)

    def b_group(self) -> None:
        """Lines ▸ Group: the selected lines, to be timed as one wherever
        they are sung again. Again on a line of a group: ungroup it."""
        sel = self.selected() or [self.list.cursor[0]]
        self.push_undo()
        if len(sel) == 1 and ops.run_at(self.doc, sel[0]) is not None:
            self.do(ops.drop_parts(self.doc, sel))
            return
        if len(sel) < 2:
            self.do(None)
            self.say("select the lines to group — the chorus, timed once — "
                     "then Group")
            return
        said = ops.make_part(self.doc, sel)
        if said is None:
            self.do(None)
            self.say("those lines are grouped already" if tuple(
                ops.line_key(self.doc.lines[i])
                for i in range(min(sel), max(sel) + 1)) in self.doc.parts
                else "a line with no words in it cannot be grouped")
            return
        self.do(said)

    def b_alike(self) -> None:
        """Lines ▸ Sung like: the selection, sung like whichever lines are
        clicked next in the lyric (LineList.pick_alike)."""
        sel = self.selected() or [self.list.cursor[0]]
        self.list.pick_alike(sel)

    def b_auto_group(self) -> str | None:
        """Lines ▸ Group repeats: ops.auto_parts on the whole song."""
        self.push_undo()
        try:
            said = ops.auto_parts(self.doc)
        except ops.TooRepetitive as why:
            self.do(None)               # nothing changed: no undo step
            self.say(str(why))
            return None
        self.do(said)
        if said is None:
            self.say("nothing to group — no block of two or more lines is "
                     "sung again, or it is grouped already")
        return said

    # ------------------------------------------------------------ drag sync
    def _sweep_ok(self) -> bool:
        """Whether a drag has a clock to be stamped against at all."""
        if self.player.duration() <= 0:
            self.say("nothing to drag against — open or fetch the audio first")
            return False
        return True

    def now(self) -> float:
        """The moment a gesture just happened, in lyric time."""
        if self.wave.scrub_at is not None:
            return self.wave.scrub_at
        return max(0.0, self.player.position() - self.tap_lag())

    def preroll(self) -> float:
        try:
            return float(self.preroll_box.value())
        except Exception:                                    # noqa: BLE001
            return float(K.config().get("drag_preroll", 1.5))

    def fill_bar(self) -> None:
        """Put the armed row on the bar with the line's span behind it; only in
        drag sync."""
        if not hasattr(self, "bar") or self.list.mode != "drag":
            return
        row = self.list.next_row
        g = self.doc.group(*row) if row else None
        if g is None:
            self.bar.show_row([], "")
            return
        line, voice = row
        left = sum(1 for s in g.syls if not s.timed)
        self.bar.show_row(
            g.syls,
            f"{'ad-lib of ' if voice else ''}line {line + 1}"
            + (f"  ·  {left} of {len(g.syls)} without times" if left
               else "  ·  all timed"),
            self.doc.lines[line].span())

    def _sweep_begin(self, k: int) -> None:
        row = self.list.next_row
        if row is None:
            return
        line, voice = row
        if not self.player.playing():
            self.toggle()
        self.stamp_offset()
        now = self.now()
        self.push_undo()
        self._sweeping = {"row": row, "at": k, "t": now, "stamped": {k}}
        ops.set_time(self.doc, line, voice, k, now, now)
        self.list.show_pass(row, k, {k})
        self.do("", structural=False)

    def _sweep_to(self, k: int) -> None:
        s = self._sweeping
        if not s:
            return
        line, voice = s["row"]
        now, at = self.now(), s["at"]
        if k > at:
            ops.sweep(self.doc, line, voice, at, k, s["t"], now)
            s["stamped"].update(range(at, k + 1))
        else:
            gone = [j for j in range(k + 1, at + 1) if j in s["stamped"]]
            ops.untime(self.doc, line, voice, gone)
            s["stamped"].difference_update(gone)
            ops.set_time(self.doc, line, voice, k, None, now)
        s["at"], s["t"] = k, now
        self.list.show_pass(s["row"], k, s["stamped"])
        self.do("", structural=False)

    def _sweep_done(self, k: int) -> None:
        s, self._sweeping = self._sweeping, None
        self.list.show_pass(None)
        if not s:
            return
        line, voice = s["row"]
        ops.set_time(self.doc, line, voice, k, None, self.now())
        n = len(s["stamped"])
        said = f"dragged {n} syllable{'' if n == 1 else 's'}"
        self.do(said, structural=False)
        self.advance_drag(line, voice, said)

    def _sweep_cancelled(self) -> None:
        """Escape mid-drag: the row goes back to what it was before the press."""
        self.list.show_pass(None)
        if self._sweeping is None:
            return
        self._sweeping = None
        self.undo()
        self.say("drag dropped — the row is as it was")

    def advance_drag(self, line: int, voice: int, said: str = "") -> None:
        """Arm what wants timing next, replaying the line if that is inside the
        line just finished (its ad-lib); wrap to the top; an unfinished row
        keeps the bar."""
        def tail(text: str) -> None:
            self.say(f"{said} — {text}" if said else text)

        g = self.doc.group(line, voice)
        left = sum(1 for s in g.syls if not s.timed) if g else 0
        if left:
            self.list.arm(line, voice)
            tail(f"{left} still without times in this row — drag on from the "
                 f"mark, or play the row again{self._hint('drag_replay')}")
            return
        nxt = self.list.next_to_time((line, voice)) or self.list.next_to_time()
        if nxt is None:
            self.list.arm(line, voice)
            tail("every row has times now")
            return
        self.list.arm(*nxt)
        if nxt[0] == line:
            self.replay_row()
            tail(f"the {'ad-lib' if nxt[1] else 'line'} next — playing the "
                 f"line again, drag it when it comes")
        else:
            tail(f"next: {'ad-lib of ' if nxt[1] else ''}line {nxt[0] + 1}")

    def replay_row(self) -> None:
        """Play the armed row's line from a little before it starts."""
        row = self.list.next_row or self.list.cursor[:2]
        line, voice = row
        if not 0 <= line < len(self.doc.lines):
            return
        a, _b = self.doc.lines[line].span()
        if a is None:
            self.say("nothing in this line is timed yet — play on and drag "
                     "the bar where the words fall")
            return
        g = self.doc.group(line, voice)
        lead_in = bool(voice and getattr(g, "lead_in", False))
        self.seek(max(0.0, a - self.preroll() * (3.0 if lead_in else 1.0)))
        if not self.player.playing():
            self.toggle()

    def armed_row(self) -> tuple:
        return self.list.next_row or self.list.cursor[:2]

    def d_clear(self) -> None:
        row = self.armed_row()
        self.push_undo()
        self.do(ops.clear_times(self.doc, [row]))
        self.list.arm(*row)

    def d_skip(self) -> None:
        """Leave this row and take up the next that wants times.

        Round the end of the song as well, the same way finishing a row does:
        past the last row the work left over is at the top, and stopping dead
        there would be a button that does nothing on a song with holes in it.
        """
        row = self.armed_row()
        nxt = self.list.next_to_time(row) or self.list.step_row(1, row)
        wrapped = False
        if nxt is None:
            nxt, wrapped = self.list.next_to_time(), True
        if nxt is None or nxt == row:
            self.say("that is the last row, and nothing before it wants times")
            return
        self.list.arm(*nxt)
        self.say(("back round to " if wrapped else "")
                 + f"{'the ad-lib of ' if nxt[1] else ''}line {nxt[0] + 1}")

    def d_step(self, delta: int) -> None:
        nxt = self.list.step_row(delta, self.armed_row())
        if nxt is None:
            self.say("no row that way")
            return
        self.list.arm(*nxt)

    def d_resume(self) -> None:
        nxt = self.list.next_to_time()
        if nxt is None:
            self.say("every row has times")
            return
        self.list.arm(*nxt)
        self.say(f"line {nxt[0] + 1}" + (" (ad-lib)" if nxt[1] else "")
                 + " is the first without times")

    def stamp_offset(self) -> float:
        """The offset the clock runs on, reporting at once if it changes
        mid-session (the two halves would be stamped against different
        clocks)."""
        got = round(float(getattr(self.player, "offset", lambda: 0.0)()), 3)
        seen = getattr(self, "_offsets_seen", None)
        if seen is None:
            seen = self._offsets_seen = set()
        if got not in seen:
            if seen and self.doc.timed_lines():
                was = ", ".join(f"{x:+.3f}s" for x in sorted(seen))
                self.say(f"⚠ the player's offset moved to {got:+.3f}s (was "
                         f"{was}) — times placed before and after this are "
                         f"stamped against different clocks")
            seen.add(got)
        return got

    def tap_lag(self) -> float:
        """Seconds to take off a tapped time, from the transport's box."""
        try:
            return float(self.lag_box.value()) / 1000.0
        except Exception:
            return float(K.config().get("tap_lag_ms", 0.0)) / 1000.0

    def step_play(self, delta: int) -> None:
        if self.list.step(delta):
            line, voice, k = self.list.cursor
            s = self.doc.group(line, voice).syls[k]
            if s.timed:
                self.seek(s.start)

    def bump_rate(self, delta: int) -> None:
        """The speed keys, a step of the slider at a time."""
        self.rate_slider.setValue(
            self.rate_slider.value() + delta * self.rate_slider.singleStep())

    # ---------------------------------------------------------------- modes
    def fit_bars(self) -> None:
        if not self.classic():
            return
        holder = self.transport_scroll.widget()
        if holder is not None:
            holder.setMinimumWidth(holder.sizeHint().width())
            self.transport_scroll.setFixedHeight(
                holder.sizeHint().height() + 4)
        self.fit_ribbon()

    def fit_ribbon(self) -> None:
        """Give the scroller exactly the ribbon's height, and no more.

        Recomputed rather than fixed: the height follows the zoom, and a
        scroller left at last size clips the captions after Ctrl+=.
        """
        want = self.ribbon.sizeHint().height()
        bar = self.ribbon_scroll.horizontalScrollBar()
        if bar is not None and bar.isVisible():
            want += bar.sizeHint().height()
        self.ribbon.setMinimumWidth(self.ribbon.sizeHint().width())
        self.ribbon_scroll.setFixedHeight(want + 2)

    def set_mode(self, mode: str) -> None:
        if mode != "drag":
            self.bar.cancel()
        self.list.set_mode(mode)
        self.sync_pad.setVisible(mode == "timing")
        self.bar_box.setVisible(mode == "drag")
        self.mode_seg.set_value(mode)
        self._set_mode_bits()
        self._tap_hint()
        if not self.classic():
            self._show_tools()
        self.fit_bars()
        if mode == "preview":
            self.list.follow = self.follow_box.isChecked()
        if mode == "drag":
            row = self.list.next_row or self.list.next_to_time()
            if row is not None:
                self.list.arm(*row)
            self.fill_bar()
            self.say("drag sync — drag across the bar as the row is sung")
        self.list.viewport().update()

    def _tap_mode(self) -> str:
        """Which voices tapping walks, from the settings.

        The old boolean is read where the new key is missing, so a session
        that had ad-libs switched off keeps them off.
        """
        got = K.config()
        want = str(got.get("tap_mode") or "")
        if want in TAP_LABELS:
            return want
        return "all" if got.get("tap_adlibs", True) else "lead"

    def _tapping(self, label: str) -> None:
        mode = next((k for k, v in TAP_LABELS.items() if v == label), "all")
        self.list.tap_mode = mode
        K.remember(tap_mode=mode, tap_adlibs=(mode != "lead"))
        self.say(f"tapping: {label.lower()}")
        self._tap_hint()

    def _tap_hint(self) -> None:
        """Amber, while the cursor is on a word the tapping choice leaves out:
        the timing keys (which will not time it), and the tapping choices
        that would. Put back the moment it is on a word that is tapped, or
        the choice is switched."""
        if not hasattr(self, "sync_pad"):
            return
        voice = self.list.cursor[1]
        off = (self.list.mode in ("timing", "drag") and self.doc.lines
               and not self.list.taps(voice))
        want = {"all"} | ({"bg"} if voice else {"lead"})
        marks = [(b, off) for name, (b, _l) in self.sync_pad.buttons.items()
                 if name.startswith("sync_")]
        marks += [(b, off and mode in want)
                  for mode, b in self.tap_seg.buttons.items()]
        marks.append((self.tap_box, off))
        for w, on in marks:
            if (w.property("warn") == "1") != bool(on):
                w.setProperty("warn", "1" if on else "")
                G.restyle(w)

    def _tap_refused(self, voice: int, text: str) -> None:
        """A timing key on a word the tapping choice leaves out: nothing
        stamped, a line saying why, and the tapping choice flashed amber --
        the thing to change, where the eye will find it."""
        kind = "an ad-lib" if voice else "a line word"
        now = TAP_LABELS.get(self.list.tap_mode, "")
        self.say(f"not timed — “{text}” is {kind}, and tapping is set to "
                 f"{now}. Switch Tapping (amber) to time it.")
        self._tap_hint()
        for w in (self.tap_seg, self.tap_box):
            w.setProperty("flash", "1")
            G.restyle(w)

        def done():
            for w in (self.tap_seg, self.tap_box):
                w.setProperty("flash", "")
                G.restyle(w)
        QTimer.singleShot(1200, done)

    def _follow(self, on: bool) -> None:
        self.wave.follow = on
        self.list.follow = on

    def toggle_fold(self) -> None:
        folded = not self.wave.isHidden()
        self.wave.setVisible(not folded)
        self.fold_btn.setText(("Show ▼" if folded else "Hide ▲")
                              if not self.classic() else
                              ("unfold ▼" if folded else "fold ▲"))
        K.remember(wave_folded=folded)

    # -------------------------------------------------------------- sources
    def _scrub_pace(self) -> None:
        """How often scrubbing the strip seeks: a local file every frame or
        so; Spotify goes through its client, so far less often."""
        wave, player = getattr(self, "wave", None), getattr(self, "player", None)
        if wave is not None and player is not None:
            local = getattr(player, "kind", None) == "local"
            wave.scrub_every = 0.05 if local else 0.25

    def _scrub_began(self, t: float) -> None:
        """A local file is heard from under the pointer through the scrubber
        (see scrub), the player paused meanwhile and only seeked on letting
        go. Spotify, or a file not decoded for it yet, seeks as it goes."""
        self._scrub_resume = None
        self._scrub_voiced = False
        p = self.player
        if getattr(p, "kind", None) != "local":
            return
        # A local song never plays on under a scrub, heard or not.
        self._scrub_resume = p.playing()
        if self._scrub_resume:
            p.toggle()
        cfg = K.config()
        if not cfg.get("scrub_audio", True):
            return
        path = p.heard()
        if not self.scrubber.ready(path):
            self.scrubber.load(path)        # heard from the next scrub on
            return
        self.wave.scrub_seeks = False
        self._scrub_voiced = True
        out = getattr(p, "out", None)
        self.scrubber.begin(t, out.device() if out is not None else None,
                            out.volume() if out is not None else 1.0,
                            pitch=bool(cfg.get("scrub_pitch", True)))

    def _scrub_ended(self, t: float) -> None:
        if self._scrub_resume is None:
            return
        if self._scrub_voiced:
            self.scrubber.end()
            self.seek(t)                    # the strip seeked as it went otherwise
        self._scrub_voiced = False
        if self._scrub_resume:
            self.player.toggle()
        self._scrub_resume = None

    def set_source(self, kind: str) -> None:
        """Swap what the words are timed against; a no-op when nothing changes,
        so the player is not rebuilt."""
        old = getattr(self, "player", None)
        if old is not None and getattr(old, "kind", None) == kind:
            self._rate_enabled(kind == "local")
            return
        if isinstance(old, (LocalPlayer, SpotifyPlayer)):
            try:
                if hasattr(old, "close"):
                    old.close()
                old.deleteLater()
            except Exception:
                pass
        if kind == "local":
            self.player = LocalPlayer(self)
        else:
            try:
                self.player = SpotifyPlayer(self.args.port, self.link, self)
            except Exception as exc:                    # noqa: BLE001
                self.say(f"cannot reach Spotify — {exc}")
                self.player = Player(self)
        self._rate_enabled(kind == "local")
        self._scrub_pace()
        if kind == "local":
            self.player.set_volume(float(K.config().get("volume", 0.9)))
        self.sync_volume()
        self.sync_vocal_mix()
        self._hand_sync()
        self.player.changed.connect(self._track_changed)
        self._track_changed()

    # ------------------------------------------- output delay set by hand
    # editor.json keeps out_delay_by {output name: ms}; out_delay_ms is the
    # entry of the output in use, the key both settings windows show and set.
    @staticmethod
    def _hand_table() -> dict:
        got = K.config().get("out_delay_by")
        out = {}
        for name, ms in (got.items() if isinstance(got, dict) else ()):
            try:
                out[str(name)] = float(ms)
            except (TypeError, ValueError):
                pass
        return out

    def _hand_sync(self) -> None:
        """Load the table into the player and show this output's entry."""
        by = self._hand_table()
        PLAYER.BY_HAND.clear()
        PLAYER.BY_HAND.update({k: v / 1000.0 for k, v in by.items()})
        name = self.player.out_name()
        settings.OUT_NAME = name
        want = by.get(name, 0.0)
        try:
            shown = float(K.config().get("out_delay_ms", 0.0) or 0.0)
        except (TypeError, ValueError):
            shown = None
        if shown != want:
            K.remember(out_delay_ms=want)

    def _hand_keep(self, ms) -> None:
        """A new value for the output in use, from either settings window."""
        try:
            ms = float(ms or 0.0)
        except (TypeError, ValueError):
            return
        name = self.player.out_name()
        by = self._hand_table()
        if abs(by.get(name, 0.0) - ms) < 1e-6:
            return
        by[name] = ms
        # Soon: the drawer's slider sends one per step while it is dragged.
        K.remember_soon(out_delay_by=by)
        PLAYER.BY_HAND[name] = ms / 1000.0
        said = f"extra output delay for {name or 'this output'}: {ms:.0f} ms"
        if self.player.kind == "local" and self.doc.timed_lines():
            said += " — times already placed were tapped against the old one"
        self.say(said)

    def _track_changed(self) -> None:
        name = " — ".join(x for x in (self.player.artist(), self.player.title()) if x)
        self.track.setText(name or "nothing playing")
        self._who()
        self.start.refresh_track()
        page = getattr(self, "_import_page", None)      # the import window's own, while open
        if page is not None:
            page.refresh_track()
        self.wave.length = self.player.duration()
        if self.player.kind == "spotify":
            got = self.player.audio_path()
            if got and got != getattr(self.wave, "_from", ""):
                self.load_envelope(got)
        self.collab.song_changed()

    def open_audio(self, path: str, named: dict | None = None) -> None:
        """Open a song file; `named` (title, artist) for a fetched copy, whose
        filename is only a storage key."""
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open audio", "", AUDIO)
        if not path:
            return
        # Where it was downloaded from, if it is a copy this app kept: those
        # are named by the key their upload is pinned under. Anything else is
        # a file of one's own, and fetch_audio says otherwise when it opens one.
        self.audio_url = sources.kept_source(path)
        if self.player.kind != "local":
            self.set_source("local")
        if not self.player.open(path):
            self.say(f"could not open {path}")
            return
        if named and named.get("title"):
            self.player.name_as(named["title"], named.get("artist") or "")
        self.load_envelope(path)
        self._track_changed()
        if bool(K.config().get("vocal_on", False)) and self.wave.vocal is None:
            self.b_vocal_view()

    def fetch_audio(self, then=None, ask=None) -> None:
        """Find a copy of this song to time against and open it. `then` gets
        the path or "" either way; `ask` (typed title and artist) wins over
        the lyric's own."""
        meta = self._audio_meta()
        meta.update({k: v.strip() for k, v in (ask or {}).items()
                     if k in ("title", "artist") and v and v.strip()})
        if not meta["title"]:
            self.say("name the song first — Song info…, or type a title")
            return
        # The player's length, Spotify id and stream are this song's only while
        # it is on this very song: fetched under another, it was searched for
        # at the other's length, and kept as it.
        here = self.plays(meta["title"], meta["artist"])
        spotify = self.player.kind == "spotify"
        tid = self.player.track_id() if spotify and here else ""
        mild = getattr(self.player, "_mild", dict)()
        lasts = self.player.duration() if here else 0.0
        about = self.doc.meta.get("Title")
        ends = (self._doc_length() if not about or sources.same_cut(
            meta["title"], meta["artist"], str(about), str(self.doc.meta.get("Artist") or ""))
            else 0.0)
        kept = sources.LA._kept(tid or sources.audio_key(meta["artist"], meta["title"]))

        def done(path, err=None):
            if err or not path:
                why = _reason(err) or "nothing came back"
                self.say(f"no copy could be fetched — {why}")
                # A dialogue and not only the status line: the line is cut
                # to one row on the editor page, and a fetch started from the
                # start page used to end with the button coming back and not
                # a word about why.
                QMessageBox.warning(
                    self, "Could not fetch the song",
                    f"No copy of “{meta['title']}” could be fetched.\n\n"
                    f"{why[:1].upper() + why[1:]}.")
                if then is not None:
                    then("")
                return
            self.open_audio(path, named=meta)
            # Which upload it is, for multiplayer to hand the others.
            self.audio_url = sources.source_of(meta["title"], meta["artist"],
                                               tid)
            self.collab.song_changed()
            self.say(f"opened {pathlib.Path(path).name}")
            if then is not None:
                then(path)

        def job(say):
            say(f"searching SoundCloud and YouTube for “{meta['title']}”…")
            length, against = sources.song_length(
                meta["title"], meta["artist"], lasts if spotify else 0.0,
                "Mild Lyrics" if mild else "Spotify",
                0.0 if spotify else lasts, ends)
            return (sources.audio_hits(meta["title"], meta["artist"], length),
                    length, against)

        def got(res, err):
            hits, length, against = res or ([], 0.0, "")
            if err or not (hits or kept):
                done("", err or "nothing found for that search")
                return
            gated = [u for u, why in sources.audio_hits.gated
                     if why == sources.LA.GO_PLUS]
            dlg = AudioPick(hits or [], length, against, kept, self,
                            gated=len(gated), ends=ends)
            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.chosen():
                if then is not None:
                    then("")
                return
            pick = dlg.chosen()
            if pick.get("kept"):
                done(pick["kept"])
                return

            def job2(say):
                say(f"downloading {pick.get('title') or pick['url']}…")
                return sources.fetch_audio_url(pick["url"], meta["title"],
                                               meta["artist"], tid)

            if (not self.run(job2, lambda p, e: done(p, e), lane="audio")
                    and then is not None):
                then("")

        def search() -> None:
            if kept and not self._fetch_again(meta, kept, tid):
                if self._fetch_answer == "use":
                    done(str(kept))
                elif then is not None:
                    then("")
                return
            self.say(f"looking for “{meta['title']}”…")
            if not self.run(job, got, lane="audio") and then is not None:
                then("")

        # Mild Lyrics' own player streaming this song: that very stream, not a search.
        own = str(mild.get("audio") or "")
        if own.startswith(("http://", "https://")) and here and not ask:
            def job0(say):
                say(f"taking “{meta['title']}” from Mild Lyrics…")
                import stream_source
                return stream_source.save_stream(own, sources.LA.AUDIO_DIR.parent / "from-mild-lyrics",
                                                 f"{meta['artist']} - {meta['title']}")
            if self.run(job0, lambda p, e: done(p) if p and not e else search(), lane="audio"):
                return
        search()

    def _fetch_again(self, meta: dict, kept, tid: str) -> bool:
        """A copy of this song was fetched before: use it, or search again?
        True to search; otherwise `_fetch_answer` says "use" or "cancel"."""
        name = pathlib.Path(str(kept)).name
        url = sources.source_of(meta["title"], meta["artist"], tid)
        box = QMessageBox(self)
        box.setWindowTitle("Already fetched")
        box.setText(f"“{meta['title']}” was fetched before. Use that copy "
                    f"again?")
        box.setInformativeText(f"{name}" + (f"\nfrom {url}" if url else ""))
        use = box.addButton("Use it", QMessageBox.ButtonRole.AcceptRole)
        again = box.addButton("Fetch again", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(use)
        box.exec()
        hit = box.clickedButton()
        self._fetch_answer = ("use" if hit is use else
                              "again" if hit is again else "cancel")
        return hit is again

    def _audio_meta(self) -> dict:
        """Which song to look for: the file's header, then the player, then an
        `Artist - Title` filename."""
        title = str(self.doc.meta.get("Title") or self.player.title() or "")
        artist = str(self.doc.meta.get("Artist") or self.player.artist() or "")
        if (not self.doc.meta.get("Title") and not artist.strip()
                and self.player.kind == "local" and " - " in title):
            # The title came from an audio file's NAME, which is
            # "Artist - Title" as often as a lyric's is: a multiplayer host
            # sent "Lil Nas X, Jack Harlow - INDUSTRY BABY (feat. Jack
            # Harlow)" as the title, no artist, and every joiner searched
            # for that whole string.
            artist, _, title = title.partition(" - ")
        if not title.strip() and self.path:
            stem = self.path.stem
            artist, _, rest = stem.partition(" - ") if " - " in stem \
                else ("", "", stem)
            title = rest or stem
        return {"title": title.strip(), "artist": artist.strip()}

    def plays(self, title: str, artist: str) -> bool:
        """Whether the player is on this very song, in this version of it."""
        name, by = self.player.title(), self.player.artist()
        if self.player.kind == "local" and not by.strip() and " - " in name:
            by, _, name = name.partition(" - ")         # a file's own name
        return sources.same_cut(title, artist, name, by)

    def _doc_length(self) -> float:
        """Where the document's last timed word ends, 0 with none: the song is
        at least that long."""
        ends = [s.end for ln in self.doc.lines for g in ln.groups()
                for s in g.syls if s.timed and s.end is not None]
        return max(ends) if ends else 0.0

    def load_envelope(self, path: str) -> None:
        if path != getattr(self.wave, "_from", ""):
            self.wave.vocal = self.wave.spec = None
            self.wave.show_vocal = self.wave.show_marks = False
            self.wave.show_spec = False
            self.wave.claimed = None
            self.wave._pix = None
            if bool(K.config().get("spec_on", False)):
                QTimer.singleShot(0, lambda: self._spec_show(True, auto=True))
        if path != getattr(self.wave, "_from", ""):
            self.wave.set_beats(None)
            QTimer.singleShot(0, lambda: self._load_beats(path))
        self.wave._from = path
        self.sync_vocal_mix()
        self.say("reading the audio…")

        def job(_say):
            return waveform.envelope(path)

        def got(res, err):
            if err or not res or res[0] is None:
                self.say(f"no waveform for that file{' — ' + err if err else ''}")
                return
            self.wave.env, length = res
            self.wave.length = length or self.player.duration()
            if getattr(self.player, "kind", None) == "local" and self.wave.scrubs:
                self.scrubber.load(self.player.heard())
            self.wave.update()
            self.say(f"waveform ready — {self.wave.length:.0f}s")
            self.collab.envelope_ready()

        self.run(job, got)

    SNAPS = {"Off": 0, "Beats": 1, "Half beats": 2}

    def _beat_setup(self, cfg: dict) -> None:
        """Beat lines and beat snapping, as the settings say."""
        self.wave.show_beats = bool(cfg.get("beat_on", True))
        self.wave.beat_snap = self.SNAPS.get(cfg.get("beat_snap"), 2)
        self.wave._pix = None
        self.wave.update()

    def _load_beats(self, path: str) -> None:
        """Find the song's beats on their own lane, kept beside the vocal
        view's files; a song changed meanwhile is started again."""
        from . import beats as B
        if "beats" in self._lanes:
            return                  # the one running starts this song when done
        try:
            keep = vocalmap.cache_dir() / f"{vocalmap._key(path)}-beats{B.KEPT}.npz"
        except OSError:
            return

        def got(res, err):
            now = getattr(self.wave, "_from", "")
            if now != path:
                if now:
                    self._load_beats(now)
                return
            if err or res is None or not len(res[0]):
                return
            self.wave.set_beats(res[0])
            self.say(f"beats ready — {res[1]:.0f} bpm")

        self.run(lambda _say: B.for_song(path, keep), got, lane="beats")

    # ---------------------------------------------------------------- files
    def ask_inline_adlibs(self, doc) -> None:
        """Ask what to do with ad-libs written between a line's words; each
        line offered with one gathered ad-lib at the end, to keep or retype."""
        import copy
        found = [i for i in range(len(doc.lines)) if ops.inline_adlibs(doc, i)]
        if not found:
            return
        from PyQt6.QtWidgets import (QDialogButtonBox, QLabel, QLineEdit,
                                     QVBoxLayout)
        dlg = QDialog(self)
        dlg.setWindowTitle("Ad-libs inside lines")
        box = QVBoxLayout(dlg)
        head = QLabel(
            f"{len(found)} line(s) have words in brackets between the others. "
            "Type each line the way it should be — brackets at the end "
            "become ad-libs.")
        head.setWordWrap(True)
        box.addWidget(head)
        # a song can have dozens of these; the rows scroll, the buttons stay
        rows = QWidget()
        lines = QVBoxLayout(rows)
        lines.setContentsMargins(0, 0, 0, 0)
        boxes = []
        for i in found:
            was = M.as_text(M.Doc([doc.lines[i]]))
            tmp = M.Doc([copy.deepcopy(doc.lines[i])])
            ops.gather_adlibs(tmp, 0)
            usual = M.as_text(tmp)
            lab = QLabel(f"{i + 1}.  {was}")
            lab.setWordWrap(True)
            lines.addWidget(lab)
            edit = dashes.watch(QLineEdit(usual))
            edit.setMinimumWidth(int(T.px(520)))
            lines.addWidget(edit)
            boxes.append((i, was, usual, edit))
        lines.addStretch(1)
        area = _rows_scroller(rows)
        box.addWidget(area, 1)
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        edge = box.contentsMargins()
        bar = area.verticalScrollBar().sizeHint().width()
        _fit_screen(dlg, rows.sizeHint().width() + bar + edge.left()
                    + edge.right(),
                    dlg.sizeHint().height() - area.sizeHint().height()
                    + rows.sizeHint().height())
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        for i, was, usual, edit in boxes:
            text = edit.text().strip()
            if not text or text == was:
                continue
            if text == usual:
                ops.gather_adlibs(doc, i)
            else:
                ops.rewrite_line(doc, i, text)

    def take_doc(self, doc, said: str, append: bool = False,
                 path: str = "", cut: bool = True) -> None:
        """A document from the start screen or import window; drops the old
        one's path, title, artist, songwriters and Genius match. `cut`: its
        words split after their hyphens, when that setting is on."""
        if not (append and self.doc.lines) and not self.collab.may_replace(
                "this lyric"):
            return
        self.ask_inline_adlibs(doc)
        n = (ops.cut_hyphens(doc.lines, timed=True)
             if cut and ops.hyphens_on() else 0)
        if n:
            said += f" — {n} hyphenated word{'s' if n != 1 else ''} split"
        if append and self.doc.lines:
            self.push_undo()
            self.doc.lines.extend(doc.lines)
            self.do(f"{said}, added to the end")
        else:
            if self.dirty and self.doc.lines:
                backups.stash(self.doc, self._song_name(), "replaced")
            self.push_undo()
            self.doc = doc
            self._song_gen += 1
            # A copy in the cache is not where to save: Save asks, in lyrics/made/.
            self.path = (pathlib.Path(path) if path and not saves.in_cache(path)
                         else None)
            self.song_id = None
            from . import syllables as SY
            SY.let_go_all()
            self._undo.clear()
            self._redo.clear()
            self.do(said)
            self.dirty = not path or bool(n)
            self.refresh(relayout=False)
            self._check_language()
        self.show_editor()
        self._fill_writers()
        self._settle_heap_soon()
        win = getattr(self, "_import_window", None)
        if win is not None:
            QTimer.singleShot(0, win.accept)

    def _check_language(self) -> None:
        """Overrule a provider's language guess where the words disagree."""
        claimed = str(self.doc.meta.get("LanguageISO2")
                      or self.doc.meta.get("Language") or "")
        if not claimed:
            return
        try:
            import language as LANG
        except Exception:
            return
        said = " ".join(ln.text() for ln in self.doc.lines[:80])
        got, why = LANG.check(claimed, said)
        if got == claimed or not why:
            return
        for key in ("LanguageISO2", "Language"):
            if self.doc.meta.get(key):
                self.doc.meta[key] = got
        self.say(f"language set to {got} — {why}")

    def _fill_writers(self, tries: int = 0) -> None:
        """Look the songwriters up as soon as there is a song, waiting its turn
        on the worker; names already in the file stay."""
        if not self.doc.lines:
            return
        import lyrics_gui as L
        token = L.load_token()
        meta = {"title": str(self.doc.meta.get("Title") or self.player.title()),
                "artist": str(self.doc.meta.get("Artist") or self.player.artist()),
                "length": self.player.duration()}
        if not meta["title"]:
            return
        # The song, not the line list: a copy of the list was never `is` the
        # list, so every answer was dropped (2026-10-16).
        want = self._song_gen

        have = bool(self.doc.meta.get("SongWriters"))
        self._apple_writers = None

        def job(_say):
            try:
                apple = sources.apple_writers(meta)
            except Exception:
                apple = ([], "")
            if have or apple[0]:
                return apple, apple
            return sources.songwriters(meta, token, self.song_id), apple

        def got(res, err):
            if err or not res or self._song_gen != want:
                return
            res, apple = res
            if apple and apple[0]:
                self._apple_writers = (want, apple)
            if not res or not res[0] or self.doc.meta.get("SongWriters"):
                return
            names, who = res
            self.doc.meta["SongWriters"] = names
            self.dirty = True
            self.say(f"{len(names)} songwriter(s) from {who}")

        if not self.run_quiet(job, got) and tries < 8:
            QTimer.singleShot(600, lambda: self._fill_writers(tries + 1))

    def show_editor(self) -> None:
        self.stack.setCurrentIndex(1)
        self.list.setFocus()

    def show_import(self) -> None:
        """The start screen again -- as a page when there is nothing to lose,
        and in a window of its own when there is."""
        if not self.doc.lines:
            self.stack.setCurrentIndex(0)
            self.start.refresh_track()
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Import lyrics")
        # The new look's card is 720 at least, and its margins: at 720 it opened cut off at the right.
        _fit_screen(dlg, T.px(900) if T.LOOK == "new" else 720, 620)
        page = StartPage(self, standalone=True, parent=dlg)
        page.loaded.connect(self.take_doc)
        page.refresh_track()
        box = QVBoxLayout(dlg)
        box.setContentsMargins(0, 0, 0, 0)
        box.addWidget(page)
        self._import_window, self._import_page = dlg, page
        dlg.exec()
        self._import_page = None
        gone, self._import_window = self._import_window, None
        if gone is not None:
            gone.setParent(None)
            gone.deleteLater()

    def _stash_current(self, why: str) -> None:
        """Keep unsaved work before something replaces it.

        take_doc has always done this and these two never did, so Ctrl+N and
        Ctrl+O -- one key away from Ctrl+B and Ctrl+P -- threw away an
        afternoon with no prompt and nothing to recover.
        """
        if self.dirty and self.doc.lines:
            backups.stash(self.doc, self._song_name(), why)

    def new_doc(self) -> None:
        if not self.collab.may_replace("an empty lyric"):
            return
        self._stash_current("replaced")
        self.doc = M.Doc()
        self._song_gen += 1
        from . import syllables as SY
        SY.let_go_all()
        self.path = None
        self.song_id = None
        self._undo.clear()
        self._redo.clear()
        self.refresh()
        self.stack.setCurrentIndex(0)

    def open_lyric(self, path: str) -> None:
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open lyric", "",
                "Lyrics (" + " ".join("*" + e for e in F.READS)
                + ");;All files (*)")
        if not path:
            return
        doc, said = read_lyric(path)
        if doc is None:
            self.say(said)
            return
        if not self.collab.may_replace(pathlib.Path(path).name):
            return
        self.ask_inline_adlibs(doc)
        cut = ops.cut_hyphens(doc.lines, timed=True) if ops.hyphens_on() else 0
        if cut:
            said += f" — {cut} hyphenated word{'s' if cut != 1 else ''} split"
        self._stash_current("replaced")
        # Mild Lyrics hands a song over as a copy in its cache (home_page.
        # time_in_editor); keeping that as the file sent every Ctrl+S there.
        # Opened, but not saved to: the first Save asks, in lyrics/made/.
        self.doc = doc
        self.path = None if saves.in_cache(path) else pathlib.Path(path)
        self.song_id = None
        self._undo.clear()
        self._redo.clear()
        self.dirty = bool(cut)          # what is open is no longer the file
        self.refresh()
        self.show_editor()
        self.say(said)
        self._settle_heap_soon()

    def _settle_heap_soon(self) -> None:
        """Once a song is in and drawn: everything the program holds by then
        is set aside from the garbage collector's full passes, which walked
        the whole song (27ms at 5000 lines) in the middle of tapping."""
        QTimer.singleShot(300, _settle_heap)

    @staticmethod
    def _flash(btn) -> None:
        """Show a button pressed for a moment when its key did the work.

        Ctrl+S saved without a flicker anywhere, so a save by key looked no
        different from a key that did nothing. A click already shows itself.
        """
        if btn is None or btn.isDown() or not btn.isVisible():
            return
        btn.setDown(True)
        QTimer.singleShot(150, lambda: btn.setDown(False))

    def save(self, ask: bool = False) -> bool:
        """Write the TTML. Returns whether anything reached the disk.

        The answer matters to closeEvent, which used to close regardless:
        "Save before closing?" -> Save -> cancel the file picker -> the
        window shut anyway and the work went with it.
        """
        self._flash(getattr(self, "save_btn", None))
        if ask or self.path is None:
            path, _ = QFileDialog.getSaveFileName(self, "Save TTML",
                                                  self._suggest(), "TTML (*.ttml)")
            if not path:
                self.say("not saved — no file chosen")
                return False
            self.path = pathlib.Path(path)
        elif not self._same_song(self.path):
            other = self._names(self.path) or self.path.name
            got = QMessageBox.warning(
                self, "That file holds a different song",
                f"{self.path.name} currently holds {other}.\n\n"
                f"Save this lyric over it?",
                QMessageBox.StandardButton.Save
                | QMessageBox.StandardButton.SaveAll
                | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if got == QMessageBox.StandardButton.Cancel:
                self.say("not saved — nothing was overwritten")
                return False
            if got == QMessageBox.StandardButton.SaveAll:
                return self.save(ask=True)
        backups.keep_copy(self.path)
        try:
            self.path.write_text(self.ttml_out() + "\n", encoding="utf-8")
        except Exception as exc:                        # noqa: BLE001
            self.say(f"could not save — {exc}")
            return False
        self.dirty = False
        self.refresh()
        self.say(f"saved {self.path}")
        return True

    def ttml_out(self) -> str:
        """The TTML Save writes: as it always was, or on one line, with
        brackets around the ad-libs and/or without the readings, as the
        Saving settings say -- see lyric_formats.ttml."""
        cfg = K.config()
        body = M.to_body(self.doc, bool(cfg.get("save_roman", True)))
        return F.ttml(body, bool(cfg.get("save_compact", False)),
                      bool(cfg.get("save_parens", False)))

    def _save_items(self) -> list:
        """The ▾ beside Save."""
        def flip(key):
            return lambda: K.remember(**{key: not bool(K.config().get(key, False))})

        def flip_on(key):
            return lambda: K.remember(**{key: not bool(K.config().get(key, True))})
        items = [{"label": "Save as…", "fn": lambda: self.save(ask=True),
                  "tip": ""}, None]
        items.append({"label": "Save a copy as", "key": "▸",
                      "sub": self._format_items,
                      "tip": "LRC, ASS, KRC, QRC, YRC, LYS, SRT or plain text."})
        items += [None,
                  {"label": "TTML on one line", "fn": flip("save_compact"),
                   "toggle": lambda: bool(K.config().get("save_compact", False)),
                   "tip": ""},
                  {"label": "Brackets around ad-libs", "fn": flip("save_parens"),
                   "toggle": lambda: bool(K.config().get("save_parens", False)),
                   "tip": "Like Apple's files: “(oh yeah)”."},
                  {"label": "Save romanisation", "fn": flip_on("save_roman"),
                   "toggle": lambda: bool(K.config().get("save_roman", True)),
                   "tip": ""}]
        return items

    def _format_items(self) -> list:
        """The second dropdown: a copy in each of the other formats."""
        return [{"label": f"{label}…", "key": ext, "tip": what,
                 "fn": lambda k=key: self.export(k)}
                for key, label, ext, what in F.FORMATS]

    def _pop(self, items: list) -> None:
        """A save menu under the split button where it is on screen, else
        under the mouse (the classic ribbon)."""
        from PyQt6.QtGui import QCursor
        btn = getattr(self, "save_btn", None)
        menu = G.rich_menu(self, items, 420)
        if btn is not None and btn.isVisible():
            at = btn.mapToGlobal(btn.rect().bottomLeft()) + QPoint(0, T.px(8))
            more = self.save_more
            more.setDown(True)
            menu.exec(at)
            more.setDown(False)
        else:
            menu.exec(QCursor.pos())

    def save_menu(self) -> None:
        """The same menu, from the classic ribbon."""
        self._pop(self._save_items())

    def export(self, fmt: str) -> bool:
        """Save a copy of the lyric in another format. The TTML stays the file
        being worked on: a copy in a format that cannot hold everything the
        TTML does is not somewhere to go on saving to."""
        label, ext = F.LABEL[fmt], F.SUFFIX[fmt]
        start = pathlib.Path(str(self.path) if self.path else self._suggest())
        path, _ = QFileDialog.getSaveFileName(
            self, f"Save a copy as {label}", str(start.with_suffix(ext)),
            f"{label} (*{ext});;All files (*)")
        if not path:
            self.say("not saved — no file chosen")
            return False
        target = pathlib.Path(path)
        if not target.suffix:
            target = target.with_suffix(ext)
        try:
            data, said = F.write(M.to_body(self.doc), fmt,
                                 parens=bool(K.config().get("save_parens", False)))
            if self.doc.lines and said["lines"] >= len(self.doc.lines):
                # An empty file is not a copy of anything.
                self.say(f"not saved — no line has times yet, and {label} "
                         f"has no place for words without them")
                return False
            if isinstance(data, bytes):
                target.write_bytes(data)
            else:
                target.write_text(data, encoding="utf-8")
        except Exception as exc:                        # noqa: BLE001
            self.say(f"could not save the {label} — {exc}")
            return False
        gone = F.left_out(said)
        self.say(f"saved a {label} copy to {target}"
                 + (f" — {gone} left out: {label} has no place for "
                    f"words without times" if gone else ""))
        return True

    def _names(self, path: pathlib.Path) -> str:
        """What a file on disk says it holds, for saying so out loud."""
        try:
            doc = M.from_ttml(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return ""
        if doc is None or not doc.lines:
            return ""
        who = " — ".join(x for x in (str(doc.meta.get("Artist") or ""),
                                     str(doc.meta.get("Title") or "")) if x)
        return who or f"“{doc.lines[0].text()[:40]}…”"

    def _same_song(self, path: pathlib.Path) -> bool:
        """Whether the file at `path` holds what is open here.

        By the words, not by the metadata: a document fetched from one source
        and a file saved from another often disagree about the title while
        being the same song, and the words never do.
        """
        if not path.exists():
            return True
        try:
            doc = M.from_ttml(path.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return True
        if doc is None or not doc.lines or not self.doc.lines:
            return True
        def head(d):
            return [ln.text().strip().lower() for ln in d.lines
                    if ln.text().strip()][:6]
        theirs, ours = head(doc), head(self.doc)
        if not theirs or not ours:
            return True
        shared = len(set(theirs) & set(ours))
        return shared >= max(1, min(len(theirs), len(ours)) // 2)

    def _song_name(self) -> str:
        who = " - ".join(x for x in (str(self.doc.meta.get("Artist") or ""),
                                     str(self.doc.meta.get("Title") or "")) if x)
        return (who or (self.path.stem if self.path else "")
                or f"{self.player.artist()} - {self.player.title()}".strip(" -")
                or "untitled")

    def _autosave(self) -> None:
        if not self.dirty or not self.doc.lines:
            return
        stamp = (len(self.doc.lines), self.doc.timed_lines(),
                 round(self.doc.duration(), 2), self.collab.stamp())
        if stamp == getattr(self, "_saved_stamp", None):
            return
        self._saved_stamp = stamp
        backups.stash(self.doc, self._song_name(), "working")

    def recover_dialogue(self) -> None:
        """Everything the editor has kept, and a way back to any of it."""
        from PyQt6.QtWidgets import QComboBox, QListWidget, QListWidgetItem
        got = backups.entries()
        dlg = QDialog(self)
        dlg.setWindowTitle("Recover")
        dlg.resize(820, 520)
        box = QVBoxLayout(dlg)
        head = QLabel(f"Kept for two weeks in {backups.home()}.")
        head.setProperty("hint", "1")
        head.setWordWrap(True)
        box.addWidget(head)
        songs: dict[str, list[dict]] = {}
        for e in got:                       # newest first, so songs are too
            songs.setdefault(e["name"], []).append(e)
        picker = QComboBox()
        for name, rows in songs.items():
            picker.addItem(f"{name}  ({len(rows)})", name)
        if songs:
            box.addWidget(picker)
        listing = QListWidget()
        listing.setFont(T.font(12, 500, mono=True))

        def fill() -> None:
            listing.clear()
            for e in songs.get(picker.currentData(), []):
                when = time.strftime("%d %b %H:%M:%S",
                                     time.localtime(e["when"]))
                it = QListWidgetItem(
                    f"{when}  {e['why']:<9} {e['lines']:>3} lines, "
                    f"{e['timed']:>3} timed   {e['first']}")
                it.setData(Qt.ItemDataRole.UserRole, str(e["path"]))
                listing.addItem(it)
            if listing.count():
                listing.setCurrentRow(0)

        picker.currentIndexChanged.connect(lambda _i: fill())
        fill()
        box.addWidget(listing, 1)
        if not got:
            box.addWidget(QLabel("Nothing kept yet."))
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Open
                               | QDialogButtonBox.StandardButton.Cancel)
        open_btn = btn.button(QDialogButtonBox.StandardButton.Open)
        open_btn.setText("Open this copy")
        open_btn.setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        it = listing.currentItem()
        if it is None:
            return
        doc, said = read_lyric(str(it.data(Qt.ItemDataRole.UserRole)))
        if doc is None:
            self.say(said)
            return
        self.take_doc(doc, f"recovered — {said}", False, cut=False)

    def _suggest(self) -> str:
        name = " - ".join(x for x in (str(self.doc.meta.get("Artist") or ""),
                                      str(self.doc.meta.get("Title") or "")) if x)
        name = name or (f"{self.player.artist()} - {self.player.title()}".strip(" -")
                        or "lyrics")
        safe = "".join(c for c in name if c not in '/\\:*?"<>|').strip()
        return str(saves.from_editor() / f"{safe}.ttml")

    # ----------------------------------------------------------------- undo
    def do(self, said: str | None, *, structural: bool = True) -> None:
        """Finish an edit: remember it, redraw it, and show it in the player."""
        if said is None:
            if self._undo:
                self._undo.pop()
            return
        self.dirty = True
        self.refresh(relayout=structural)
        if said:
            self.say(said)

    def _list_edited(self, said: str) -> None:
        if said and settings.roman("roman_auto"):
            rows = set(self.list.selected()) | {self.list.cursor[0]}
            ops.fill_roman(self.doc, settings.roman("roman_detail"),
                           settings.roman("roman_particles"), sorted(rows))
        self.do(said or None)
        if said and self.find_box.isVisible():
            self.find_run(jump=False)

    def _relearn(self) -> None:
        """After an undo, the word is whatever it is now -- so is the store."""
        at = getattr(self, "_last_word", None)
        if at is None:
            return
        line, voice, syl = at
        g = self.doc.group(line, voice)
        if g is None or not g.syls:
            return
        self.remember_word(line, voice, min(syl, len(g.syls) - 1))

    def push_undo(self) -> None:
        self._undo.append(M.snapshot(self.doc))
        del self._undo[:-80]
        H.put_away(self._undo)
        self._redo.clear()

    def undo(self) -> None:
        if not self._undo:
            self.say("nothing to undo")
            return
        self._redo.append(M.snapshot(self.doc))
        H.put_away(self._redo)
        if self._back_in_time(self._undo.pop(), "undone", dirty=True):
            return
        self.dirty = True
        self.refresh()
        self.say("undone")
        self._relearn()

    def _back_in_time(self, snap, said: str, dirty: bool) -> bool:
        """Undo or redo by setting times back in place, when times are all
        that changed since `snap`: the views then redo only those lines,
        not the whole song as they do for a new document. False, with
        self.doc taken from `snap`, when that cannot be done."""
        moved = (None if isinstance(snap, H.Kept)
                 else M.times_only_since(self.doc, snap))
        if moved is None:
            self.doc = H.take(snap)
            return False
        for i in moved:
            M.copy_times(snap.lines[i], self.doc.lines[i])
        if dirty:
            self.dirty = True
        self.refresh(relayout=False)
        self.say(said)
        self._relearn()
        return True

    def redo(self) -> None:
        if not self._redo:
            return
        self._undo.append(M.snapshot(self.doc))
        H.put_away(self._undo)
        if self._back_in_time(self._redo.pop(), "redone", dirty=False):
            return
        self.refresh()
        self.say("redone")
        self._relearn()

    # ------------------------------------------------------------- painting
    def refresh(self, relayout: bool = True) -> None:
        """Redraw, and push to the player: every change comes through here, not
        only do()."""
        self.list.doc = self.doc
        self.wave.doc = self.doc
        self.fill_bar()
        if relayout:
            self.list.relayout(force=True)
            self.list.viewport().update()
        else:
            # A tap or a nudge: only the rows it changed (see LineList.touch).
            self.list.touch()
        self.wave.shown = self.list.selected_rows()
        self.wave.cursor = self.list.cursor
        if relayout:
            self._mark_words()
        self._mark_claims()
        self.wave.update()
        self._who()
        self._roman_note = self._roman_count()
        self.roman_wave_sw.setVisible(not self.classic() and self._doc_japanese())
        self._lane_note()
        who = " — ".join(x for x in (str(self.doc.meta.get("Artist") or ""),
                                     str(self.doc.meta.get("Title") or "")) if x)
        self.setWindowTitle(
            f"{'*' if self.dirty else ''}"
            f"{self.path.name if self.path else 'unsaved'}"
            + (f"   ({who})" if who else "")
            + "   —   Mild Lyrics TTML Editor")
        self.schedule_push()
        self.collab.after_refresh()

    def schedule_push(self) -> None:
        """Ask for a push soon, never putting one off: a running countdown is
        left alone, so the player is at most PUSH_MS behind."""
        if self.live.isChecked() and not self.push_timer.isActive():
            self.push_timer.start(PUSH_MS)

    def say(self, text: str) -> None:
        self.status.setText(text)
        note = getattr(getattr(self, "start", None), "note", None)
        if note is not None:
            note.setText(text)
            note.setVisible(bool(text))

    def _moving(self) -> bool:
        """Whether the frames have anything to animate: the song, or a drag."""
        return (self.player.playing() or self.bar.dragging()
                or self.list.mode == "preview"
                or getattr(self.player, "gliding", lambda: None)() is not None)

    def _wave_scroll(self) -> None:
        """Setting "wave_scroll": how the waveform moves (waveform.SCROLLS)."""
        got = str(K.config().get("wave_scroll", "sharp"))
        self.wave.scroll = got if got in waveform.SCROLLS else "sharp"
        self.wave.update()

    def _frame_cap(self) -> float:
        """The most frames a second, 0 for the screen's rate: the settings
        "fps_cap", or "fps_cap_play" while the song plays. Asked before every
        frame, so kept from the config file rather than read from it."""
        cap, playing = self._caps
        return playing if self.player.playing() else cap

    def frame_pos(self) -> float:
        """Where the song is at the time of the frame being drawn -- see
        frame_clock -- rather than at whatever moment this was asked. The
        playhead, the preview and the sync bar move by the same amount every
        refresh, which is what makes a stamp's place readable against them."""
        pos = self.player.position()
        if self.player.playing():
            rate = float(getattr(self.player, "_rate", 1.0) or 1.0)
            pos = max(0.0, pos + self.frames.lag() * rate)
        else:
            # Just after a pause the playhead runs on to where the sound stops.
            glide = getattr(self.player, "gliding", None)
            got = glide(self.frames.lag()) if glide is not None else None
            if got is not None:
                pos = got
        return pos

    def _frame(self) -> None:
        pos = self.frame_pos()
        self.wave.set_pos(pos, self.player.playing())
        if self.list.mode == "drag":
            self.bar.set_pos(pos)
        if self.list.mode == "preview" or self.player.playing():
            self.list.set_pos(pos)
        # Everything else at the thirty a second it always had: a label set
        # every refresh is a relayout and a repaint of the glass under it,
        # and the clock's milliseconds change on every one.
        now = time.perf_counter()
        if now - self._chrome_at < 1.0 / CHROME_HZ:
            return
        self._chrome_at = now
        self._follow_tick(moved_only=True)
        self.clock_lbl.setText(_fmt(pos))
        self._set_play_btn()
        i, v, k = self.list.cursor
        g = self.doc.group(i, v)
        if self.list.mode == "drag":
            self.tap_lbl.setText(self._drag_hint())
        elif g and 0 <= k < len(g.syls):
            self.tap_lbl.setText(f"next: “{g.syls[k].text}”  "
                                 f"(line {i + 1}, syllable {k + 1}/{len(g.syls)})"
                                 + getattr(self, "_roman_note", ""))
        else:
            self.tap_lbl.setText(getattr(self, "_roman_note", "").lstrip(" ·"))
        off = float(getattr(self.player, "offset", lambda: 0.0)())
        self.offset_lbl.setText(f"offset {off:+.2f}s" if abs(off) >= 0.005 else "")
        if self.player.kind == "spotify" and not self.vol_slider.isSliderDown():
            self.sync_volume()

    def _drag_hint(self) -> str:
        """What the corner says in drag sync: the word under the pointer while
        one is running, and which row is up next while none is."""
        row = self.list.next_row
        if self.bar.dragging():
            g = self.doc.group(*row) if row else None
            k = self.bar.at
            return (f"dragging: “{g.syls[k].text}”"
                    if g and 0 <= k < len(g.syls) else "dragging")
        if row is None:
            return ""
        g = self.doc.group(*row)
        if g is None:
            return ""
        left = sum(1 for s in g.syls if not s.timed)
        return (f"next: {'ad-lib of ' if row[1] else ''}line {row[0] + 1}  "
                + (f"({left} of {len(g.syls)} untimed)" if left
                   else "(all timed — drag it again to redo it)"))

    def _linked(self, on: bool) -> None:
        _flog("link", on=on)
        following = (on and self.player.kind == "spotify"
                     and getattr(self.player, "following_player", bool)())
        self.link_dot.setText("● Mild Lyrics' clock" if following else
                              "● Mild Lyrics" if on else "● no player")
        self.link_dot.setToolTip(
            "Using the player's clock." if following else
            "Using the editor's own clock.")
        self.link_dot.setStyleSheet("color: #6fd08c" if on else "color: #8b8f9c")
        if on:
            self.link.flush()
            self._push()

    def _rate(self, v: int) -> None:
        """The speed slider moved. Snaps to 1x so full speed is one flick."""
        rate = v / 100.0
        if abs(rate - 1.0) < RATE_DETENT and v != 100:
            self.rate_slider.setValue(100)
            return
        self.rate_lbl.setText(f"{rate:.2f}×")
        self.player.set_rate(rate)
        if bool(K.config().get("rate_keep", False)):
            K.remember_soon(rate=round(rate, 3))

    def _rate_enabled(self, on: bool) -> None:
        for w in (self.speed_lbl, self.rate_slider, self.rate_lbl):
            w.setEnabled(on)

    def bump_rate_to(self, rate: float) -> None:
        """Put the slider at a speed, clamped to what it can say."""
        self.rate_slider.setValue(
            int(round(max(RATE_MIN, min(RATE_MAX, rate)) * 100)))

    def _volume(self, v: int) -> None:
        """The slider was moved -- unless it was this window that moved it."""
        self.vol_lbl.setText(f"{v}%")
        if self._vol_quiet:
            return
        self.player.set_volume(v / 100.0)
        if self.player.kind == "local" and bool(
                K.config().get("volume_keep", True)):
            self._vol_save.start()

    def _keep_volume(self) -> None:
        """Write the volume down, whenever the delay above has run out.

        Reads the slider rather than taking a number, so whatever fires it --
        the timer, or `closeEvent` on the way out -- keeps the same thing:
        where the slider was left.
        """
        if self.player.kind == "local" and bool(
                K.config().get("volume_keep", True)):
            K.remember(volume=self.vol_slider.value() / 100.0)

    def sync_volume(self) -> None:
        """Put the slider where the player really is, without answering back."""
        on = self.player.can_volume()
        self.vol_slider.setEnabled(on)
        self.vol_lbl.setEnabled(on)
        if not on:
            return
        want = int(round(self.player.volume() * 100))
        if want != self.vol_slider.value():
            self._vol_quiet = True
            self.vol_slider.setValue(want)
            self._vol_quiet = False

    FOLLOW_SLIP = 0.08

    def _follow_tick(self, moved_only: bool = False) -> None:
        """Tell the player where the local file is (and when it stops), only
        while showing there; `moved_only` speaks only after a jump."""
        want = self.live.isChecked() and self.player.kind == "local"
        if not want:
            if self._following:
                self._following = False
                self._follow_sent = None
                _flog("unfollow-sent", live=self.live.isChecked(),
                      kind=self.player.kind)
                self.link.unfollow()
            return
        pos, going = self.player.position(), self.player.playing()
        rate = float(getattr(self.player, "rate", lambda: 1.0)() or 1.0)
        # Held after a seek until the file moves: said, so the player does
        # not run the words on and then snap them back (the double-take).
        held = bool(getattr(self.player, "held", lambda: False)())
        now = time.monotonic()
        was = self._follow_sent
        if moved_only and was is not None:
            w_pos, w_going, w_rate, w_at, w_held = was
            guess = w_pos + ((now - w_at) * w_rate
                             if w_going and not w_held else 0.0)
            if (going == w_going and rate == w_rate and held == w_held
                    and abs(pos - guess) < self.FOLLOW_SLIP):
                return
        self._following = True
        self._follow_sent = (pos, going, rate, now, held)
        sent = self.link.follow(pos, going, rate, held)
        _flog("follow-sent", pos=round(pos, 3), playing=going, rate=rate,
              held=held,
              moved=moved_only, sent=sent,
              queued=int(getattr(getattr(self.link, "sock", None),
                                 "bytesToWrite", lambda: -1)()))

    def _player_state(self, got: dict) -> None:
        """Put this document back when the player has stopped showing it, while
        "Show in Mild Lyrics" is on."""
        if not self.live.isChecked() or got.get("live"):
            return
        tid = self.player.track_id() if self.player.kind == "spotify" else ""
        if tid and str(got.get("tid") or "") != tid:
            return
        now = time.monotonic()
        if now - self._repush_at < 1.0:
            return
        self._repush_at = now
        _flog("repush", state_tid=got.get("tid"), state_live=got.get("live"),
              state_pos=got.get("pos"))
        self._push()

    def _player_asked(self, got: dict) -> None:
        """A seek or pause made in Mild Lyrics, for the file timed here."""
        if got.get("ev") == "push-failed":
            self.say(f"the player did not take that — "
                     f"{got.get('why') or 'refused'}")
            return
        if self.player.kind != "local":
            return
        ev = str(got.get("ev") or "")
        if ev == "seek":
            try:
                to = float(got.get("to"))
            except (TypeError, ValueError):
                return
            self.seek(max(0.0, min(to, self.player.duration() or to)))
        elif ev == "toggle":
            self.toggle()

    def _live_toggled(self, on: bool) -> None:
        _flog("live-toggled", on=on)
        if on:
            self._push()
        else:
            self.link.release()

    def _push(self) -> None:
        """Show the player the timed lines (model.timed_only), nothing while
        nothing is timed; the track id only when timing against Spotify."""
        if not self.live.isChecked() or not self.doc.lines:
            return
        tid = self.player.track_id() if self.player.kind == "spotify" else ""
        name = self.path.name if self.path else "unsaved"
        if len(self.doc.lines) >= PR.LONG:
            # A long song's render took 25-50ms of every tap's turn.
            if getattr(self, "_renderer", None) is None:
                self._renderer = PR.Renderer(self)
                self._renderer.ready.connect(self._pushed)
            self._push_n = getattr(self, "_push_n", 0) + 1
            self._push_to = (self._push_n, tid, name)
            self._renderer.ask(self._push_n, M.snapshot(self.doc))
            return
        shown = M.timed_only(self.doc)
        _send_push(self, len(shown.lines), M.to_ttml(shown) if shown.lines
                   else "", tid, name)

    def _pushed(self, n: int, lines: int, text: str) -> None:
        to = getattr(self, "_push_to", None)
        if to is None or to[0] != n or not self.live.isChecked():
            return                  # a newer push is on its way, or none wanted
        _send_push(self, lines, text, to[1], to[2])

    # ------------------------------------------------------------ selection
    def selected(self) -> list[int]:
        return self.list.selected()

    def _selection_changed(self) -> None:
        self.wave.shown = self.list.selected_rows()
        self._mark_words()
        self.wave.update()
        self.collab.moved()

    def _mark_words(self) -> None:
        """Tell the strip which syllables belong to the picked words, so a
        run picked in the lyric is picked on the strip as well -- and can be
        dragged there as one."""
        got = set()
        picks = self.list.selected_words()
        if len(picks) > 1:
            for line, voice, w in picks:
                g = self.doc.group(line, voice)
                runs = g.words() if g is not None else []
                if 0 <= w < len(runs):
                    got.update((line, voice, k) for k in runs[w])
        self.wave.chosen = got

    def _wave_picked(self, i: int, v: int, k: int) -> None:
        """A block pressed on the strip: the same choosing as in the lyric.

        Ctrl adds the word to the words picked or takes it away; a press on
        a word already among several keeps them all, since that is how a run
        is picked up to drag; anything else picks the one word.
        """
        w = self.list.word_at(i, v, k)
        sel = self.list.word_sel
        if w is not None:
            if self.wave.press_mods & Qt.KeyboardModifier.ControlModifier:
                self.list.word_sel = sel ^ {w}
                self.list._word_anchor = w
            elif not (w in sel and len(sel) > 1):
                self.list.word_sel = {w}
                self.list._word_anchor = w
        # Not centred on the word: the strip moving under a press is what
        # threw a drag off.
        self._wave_pick = True
        try:
            self.list.set_cursor(i, v, k)
        finally:
            self._wave_pick = False
        self._mark_words()
        self.list.viewport().update()
        self.wave.update()

    def _cursor_moved(self, i: int, v: int, k: int) -> None:
        self.collab.moved()
        self._mark_words()
        self._tap_hint()
        self.wave.cursor = (i, v, k)
        s = self.doc.group(i, v).syls[k] if self.doc.group(i, v) else None
        if (s is not None and s.timed and not self.player.playing()
                and not getattr(self, "_wave_pick", False)):
            self.wave.centre(s.start)
        self.wave.update()

    def _dragged(self, changes: list) -> None:
        """A drag on the strip: one undo step per drag, however many moves."""
        if not changes:
            return
        if self.wave._grab and not getattr(self, "_dragging", False):
            self._dragging = True
            self.push_undo()
        i, v, k, a, _b = changes[-1]
        grab = self.wave._grab
        if grab is not None and grab[3] == "body" and (i, v, k) in self.wave.chosen:
            # One of several picked words, taken by its middle: they all go,
            # by the same amount, so what was sung against what stays put.
            s = self.doc.group(i, v).syls[k]
            if s.start is not None:
                delta = float(a) - s.start
                syls = [self.doc.group(li, vo).syls[kk]
                        for li, vo, kk in self.wave.chosen
                        if self.doc.group(li, vo) is not None
                        and kk < len(self.doc.group(li, vo).syls)]
                timed = [x for x in syls if x.timed]
                if timed:
                    delta = max(delta, -min(x.start for x in timed))
                    for x in timed:
                        x.start += delta
                        if x.end is not None:
                            x.end += delta
                self.do("", structural=False)
                return
        for li, vo, kk, a, b in changes:
            ops.set_time(self.doc, li, vo, kk, a, b)
        self.do("", structural=False)

    def play_from_line(self) -> None:
        sel = self.selected()
        if not sel:
            return
        a, _b = self.doc.lines[sel[0]].span()
        if a is not None:
            self.seek(max(0.0, a - 0.3))
            if not self.player.playing():
                self.toggle()

    # ------------------------------------------------------------- dialogues
    def info_dialogue(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Song info")
        dlg.resize(520, 240)
        box = QVBoxLayout(dlg)
        grid = QGridLayout()
        fields = {}
        for r, (key, label) in enumerate((("Title", "Title"), ("Artist", "Artist"),
                                          ("SongWriters", "Songwriters"),
                                          ("LanguageISO2", "Language"))):
            grid.addWidget(QLabel(label), r, 0)
            ed = QLineEdit()
            got = self.doc.meta.get(key)
            if got is None and key == "LanguageISO2":
                got = self.doc.meta.get("Language")
            ed.setText(", ".join(str(x) for x in got) if isinstance(got, list)
                       else str(got or ""))
            grid.addWidget(ed, r, 1)
            fields[key] = ed
        fields["SongWriters"].setToolTip("Comma separated.")
        box.addLayout(grid)
        row = QHBoxLayout()
        look = QPushButton("Look up songwriters")
        look.setToolTip("Stage names, from Genius (or Apple Music).")
        look.clicked.connect(lambda: self.fetch_writers(fields["SongWriters"]))
        row.addWidget(look)
        legal = QPushButton("…as Apple credits them")
        legal.setToolTip("Legal names, from Apple Music's publishing "
                         "credits.")
        legal.clicked.connect(
            lambda: self.fetch_writers(fields["SongWriters"], apple=True))
        row.addWidget(legal)
        take = QPushButton("Title and artist from the player")
        take.clicked.connect(lambda: (fields["Title"].setText(self.player.title()),
                                      fields["Artist"].setText(self.player.artist())))
        row.addWidget(take)
        box.addLayout(row)
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        btn.button(QDialogButtonBox.StandardButton.Ok).setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.push_undo()
        for key, ed in fields.items():
            text = ed.text().strip()
            if key == "SongWriters":
                names = [w.strip() for w in text.split(",") if w.strip()]
                if names:
                    self.doc.meta["SongWriters"] = names
                else:
                    self.doc.meta.pop("SongWriters", None)
            elif key == "LanguageISO2":
                for both in ("LanguageISO2", "Language"):
                    if text:
                        self.doc.meta[both] = text
                    else:
                        self.doc.meta.pop(both, None)
            elif text:
                self.doc.meta[key] = text
            else:
                self.doc.meta.pop(key, None)
        self.do("song info saved", structural=False)

    def fetch_writers(self, field: QLineEdit, apple: bool = False) -> None:
        import lyrics_gui as L
        token = L.load_token()
        meta = {"title": str(self.doc.meta.get("Title") or self.player.title()),
                "artist": str(self.doc.meta.get("Artist") or self.player.artist()),
                "length": self.player.duration()}

        pre = getattr(self, "_apple_writers", None)
        if apple and pre and pre[0] == self._song_gen:
            names, who = pre[1]
            field.setText(", ".join(names))
            self.say(f"{len(names)} songwriter(s) from {who}")
            return

        def job(say):
            say("looking up the credits…")
            if apple:
                return sources.apple_writers(meta)
            return sources.songwriters(meta, token, self.song_id)

        def got(res, err):
            if err or not res or not res[0]:
                self.say(f"nobody found{' — ' + err if err else ''}")
                return
            names, who = res
            field.setText(", ".join(names))
            self.say(f"{len(names)} songwriter(s) from {who}")

        self.run(job, got)

    def text_dialogue(self) -> None:
        dlg = QDialog(self)
        dlg.setWindowTitle("Edit as text")
        dlg.resize(720, 640)
        box = QVBoxLayout(dlg)
        hint = QLabel("<b>&gt;</b> = duet voice   ·   <b>(brackets)</b> = "
                      "backing vocals")
        hint.setWordWrap(True)
        hint.setProperty("hint", "1")
        box.addWidget(hint)
        ed = dashes.watch(QPlainTextEdit(M.as_text(self.doc)))
        ed.setFont(QFont("monospace", 11))
        box.addWidget(ed, 1)
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        btn.button(QDialogButtonBox.StandardButton.Ok).setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self.apply_text(ed.toPlainText())

    def apply_text(self, text: str) -> None:
        """Take edited text back into the document row by row: unchanged rows
        kept as they were, changed ones re-read with each word's old times."""
        from difflib import SequenceMatcher

        def key(row: str) -> str:
            return " ".join(row.split())

        old = [key(M.text_row(ln)) for ln in self.doc.lines]
        rows = [r for r in text.replace("\r\n", "\n").split("\n")
                if r.strip()]
        new = [key(r) for r in rows]
        if old == new:
            self.say("nothing changed")
            return
        self.push_undo()
        out, kept = [], 0
        for tag, i1, i2, j1, j2 in SequenceMatcher(
                None, old, new, autojunk=False).get_opcodes():
            if tag == "equal":
                out.extend(self.doc.lines[i1:i2])
                kept += i2 - i1
                continue
            was = self.doc.lines[i1:i2]
            pool = ops.time_pool(was)
            for n, row in enumerate(rows[j1:j2]):
                ln = M.parse_row(row)
                if ln is None:
                    continue
                ops.take_times(pool, ln, prefer=n)
                if ops.hyphens_on():
                    ops.cut_hyphens([ln])
                own = n < len(was) and not was[n].lead.syls
                if not ln.lead.syls and out and not own:
                    M.under(out[-1], ln.bg)
                else:
                    out.append(ln)
        self.doc.lines = out
        self.do(f"{len(out)} lines — {kept} unchanged")

    def detect(self, alternate: bool = False) -> None:
        self.push_undo()
        self.do(sources.detect_roles(self.doc, alternate))

    def b_swap_agents(self) -> None:
        """The selection, or the whole song when nothing is picked."""
        sel = self.selected()
        self.push_undo()
        self.do(ops.swap_agents(self.doc, sel or None))

    def run(self, job, done, lane: str = "main") -> bool:
        """An errand on a thread, one per `lane` ("audio", "lyrics", "main");
        returns whether it started. The lane is freed before `done` runs."""
        if lane in self._lanes:
            self.say("still busy with the last one")
            return False
        thread = QThread(self)
        worker = Work(job)
        worker.moveToThread(thread)
        worker.said.connect(self.say)
        thread.started.connect(worker.run)
        held = (thread, worker)
        self._lanes[lane] = held
        self._jobs.append(held)

        def finish(res, err):
            if self._lanes.get(lane) is held:
                del self._lanes[lane]
            thread.quit()
            done(res, err)

        def gone():
            if held in self._jobs:
                self._jobs.remove(held)

        worker.done.connect(finish)
        thread.finished.connect(gone)
        thread.start()
        return True

    def run_quiet(self, job, done) -> bool:
        """A silent background chore on a slot of its own; returns whether it
        started."""
        got = getattr(self, "_chore", None)
        if got is not None and got.isRunning():
            return False
        self._chore = QThread(self)
        self._chore_worker = Work(job)
        self._chore_worker.moveToThread(self._chore)
        self._chore.started.connect(self._chore_worker.run)

        def finish(res, err):
            self._chore.quit()
            done(res, err)

        self._chore_worker.done.connect(finish)
        self._chore.start()
        return True

    # -------------------------------------------------------------- editing
    def _cursor_word(self):
        """(line, voice, syllable, word) for wherever the cursor is."""
        i, v, k = self.list.cursor
        g = self.doc.group(i, v)
        if g is None or not 0 <= k < len(g.syls):
            return None
        for w, run in enumerate(g.words()):
            if k in run:
                return i, v, k, w
        return None

    def b_split_line(self) -> None:
        got = self._cursor_word()
        if not got:
            self.say("click a word first")
            return
        i, _v, _k, w = got
        self.push_undo()
        self.do(ops.split_line(self.doc, i, w))

    def b_merge_lines(self) -> None:
        """Run the selected lines together -- each unbroken run of them.

        Not the span from the first to the last. A selection with a gap in
        it used to swallow the lines nobody had picked, and a merged line is
        the one edit here whose damage cannot be seen at a glance afterwards.
        """
        sel = self.selected()
        if len(sel) < 2:
            self.say("select two or more lines (ctrl or shift-click)")
            return
        self.push_undo()
        self.do(self.list.merge_selected(sel))

    def b_duplicate(self) -> None:
        self.push_undo()
        self.do(ops.duplicate_rows(self.doc, self.list.selected_rows()
                                   or [self.list.cursor[:2]]))

    def b_delete(self) -> None:
        """Delete what is selected: a syllable, the words, else the rows."""
        self.push_undo()
        one = self.list.picked_syllable()
        if one:
            self.list.word_sel = set()
            self.do(ops.delete_syllables(self.doc, *one, one[2]))
            return
        words = self.list.selected_words()
        if words:
            self.list.word_sel = set()
            self.do(ops.delete_words(self.doc, words))
            return
        self.do(ops.delete_rows(self.doc, self.list.selected_rows()
                                or [self.list.cursor[:2]]))

    def b_insert(self) -> None:
        """A new line, with the cursor already in it waiting for the words.

        One implementation, in the list, so the ribbon and the right-click
        menu cannot drift apart -- which they had: the menu inserted a line
        and stopped, leaving an empty one and no way to type into it.
        """
        sel = self.selected()
        self.list.insert_below((sel[-1] + 1) if sel else len(self.doc.lines))

    def b_move(self, delta: int) -> None:
        """Up and down (among neighbours for a backing voice); the moved lines
        stay selected and the cursor goes with them."""
        rows = self.list.selected_rows() or [self.list.cursor[:2]]
        self.push_undo()
        if rows and all(v for _i, v in rows):
            self.do(ops.move_rows(self.doc, rows, delta))
            return
        lines = sorted({i for i, _v in rows})
        said = ops.move_rows(self.doc, rows, delta)
        if said:
            moved = {i + delta for i in lines}
            self.list.select(sorted(moved))
            i, v, k = self.list.cursor
            if i in lines:
                self.list.set_cursor(i + delta, v, k, reveal=True)
        self.do(said)

    @staticmethod
    def split_learn() -> bool:
        """Whether a split corrected or made by hand is written down for the
        word -- the automatic split's "Remember corrections"."""
        return bool(K.config().get("split_learn", True))

    def split_settings(self) -> tuple[str, str, bool]:
        got = K.config()
        return (str(got.get("split_method") or "sung"),
                str(got.get("split_lang") or self._lang()),
                bool(got.get("split_resplit")))

    def split_args(self) -> dict:
        """The split settings, as kwargs for ops.cut_syllable."""
        method, lang, _again = self.split_settings()
        return {"method": method, "lang": lang, "unit": self.split_unit()}

    def auto_split_args(self, line: int | None = None):
        """What to cut a typed word with, or None when the setting is off --
        or, with "only after Auto split", when that has not cut this line."""
        got = K.config()
        if got.get("split_auto_after", False):
            if not self._auto_split_used(line):
                return None
        elif not got.get("split_auto", False):
            return None
        method, lang, _again = self.split_settings()
        return {"method": method, "lang": lang, "unit": self.split_unit()}

    def _auto_split_used(self, line: int | None) -> bool:
        """Whether Auto split has cut this line (any line, with None) in the
        song open now: the whole song counts for lines added later too."""
        gen, whole, uids = self._auto_split_mark
        if gen != self._song_gen:
            return False
        if whole:
            return True
        if line is None:
            return bool(uids)
        return (0 <= line < len(self.doc.lines)
                and self.doc.lines[line].uid in uids)

    def _mark_syllabify(self, lines: set) -> None:
        """Syllabify counts as Auto split of the whole song only when it cut
        most of the lines."""
        n = len(self.doc.lines)
        if n and sum(1 for i in lines if 0 <= i < n) * 2 > n:
            self._mark_auto_split(None)

    def _mark_auto_split(self, lines) -> None:
        gen, whole, uids = self._auto_split_mark
        if gen != self._song_gen:
            whole, uids = False, set()
        if lines is None:
            whole = True
        else:
            uids = uids | {self.doc.lines[i].uid for i in lines
                           if 0 <= i < len(self.doc.lines)}
        self._auto_split_mark = (self._song_gen, whole, uids)

    @staticmethod
    def split_unit() -> str:
        """How a script that is not the Latin alphabet is cut: "syllable",
        "mora" or "word" -- see syllables.UNITS."""
        got = str(K.config().get("split_unit") or "syllable")
        return got if got in ("syllable", "mora", "word") else "syllable"

    def _lang(self):
        """The document's own language, where it says, else English.

        A file that says it is Dutch should not be cut by English patterns,
        and pyphen has the patterns for both.
        """
        from . import syllables as SY
        want = str(self.doc.meta.get("LanguageISO2")
                   or self.doc.meta.get("Language") or "").replace("-", "_")
        try:
            import language as LANG
            want = LANG.check(want, " ".join(ln.text() for ln in
                                             self.doc.lines[:80]))[0] or want
        except Exception:
            pass
        if not want:
            return SY.DEFAULT_LANG
        have = SY.languages()
        for name in (want, want.split("_")[0]):
            for cand in have:
                if cand.lower() == name.lower() or cand.lower().startswith(
                        name.lower() + "_"):
                    return cand
        return SY.DEFAULT_LANG

    def b_syllabify(self, lines=None, method=None, lang=None,
                    resplit=None, unit=None, dialogue=False) -> None:
        want_m, want_l, want_r = self.split_settings()
        method = method or want_m
        lang = lang or want_l
        resplit = want_r if resplit is None else resplit
        unit = unit or self.split_unit()
        picked = self._picked_words() if lines is None else []
        if picked:
            asked = [w for (i, v), words in ops._by_group(self.doc, picked).items()
                     for w in ops.words_to_cut(self.doc, i, v, words, resplit, lang)]
            if not SU.ask_ways(self, asked, lang):
                return
            self.push_undo()
            done = 0
            for (i, v), words in ops._by_group(self.doc, picked).items():
                if ops.syllabify(self.doc, i, v, words, method=method,
                                 lang=lang, resplit=resplit, unit=unit):
                    done += 1
            self._mark_syllabify({i for (i, _v) in
                                  ops._by_group(self.doc, picked)})
            self.do(f"cut the selected words in {done} voice(s)"
                    if done else None)
            return
        sel = lines if lines is not None else (
            self.selected() or [self.list.cursor[0]])
        asked = [w for i in sel if 0 <= i < len(self.doc.lines)
                 for v in range(len(self.doc.lines[i].groups()))
                 for w in ops.words_to_cut(self.doc, i, v, None, resplit, lang)]
        if not SU.ask_ways(self, asked, lang):
            return
        self.push_undo()
        done = 0
        for i in sel:
            if not 0 <= i < len(self.doc.lines):
                continue
            for v in range(len(self.doc.lines[i].groups())):
                if ops.syllabify(self.doc, i, v, method=method, lang=lang,
                                 resplit=resplit, unit=unit):
                    done += 1
        if dialogue:
            self._mark_auto_split(None if len(sel) == len(self.doc.lines)
                                  else sel)
        else:
            self._mark_syllabify(set(sel))
        self.do(f"split {done} voice(s) across {len(sel)} line(s)"
                if done else None)

    def split_dialogue(self) -> None:
        """Choose the rule, see what it would do, then do it."""
        from . import syllables as SY
        from PyQt6.QtWidgets import (QButtonGroup, QRadioButton, QTableWidget,
                                     QTableWidgetItem, QHeaderView)
        method, lang, resplit = self.split_settings()
        dlg = QDialog(self)
        dlg.setWindowTitle("Automatic split")
        _fit_screen(dlg, 680, 800)
        box = QVBoxLayout(dlg)

        group = QButtonGroup(dlg)
        for key, label, why in SY.METHODS:
            b = QRadioButton(label)
            b.setProperty("key", key)
            b.setToolTip(why)
            b.setChecked(key == method)
            if key == "hyphen" and not SY.available():
                b.setEnabled(False)
                b.setText(label + "  (needs pyphen)")
            group.addButton(b)
            box.addWidget(b)
            note = QLabel(why)
            note.setProperty("hint", "1")
            note.setWordWrap(True)
            note.setContentsMargins(22, 0, 0, 6)
            box.addWidget(note)

        units = QButtonGroup(dlg)
        head = QLabel("Japanese, Chinese, Korean, Cyrillic, Greek")
        head.setProperty("caption", "1")
        head.setContentsMargins(0, 6, 0, 0)
        box.addWidget(head)
        urow = QHBoxLayout()
        for key, label, why in SY.UNITS:
            b = QRadioButton(label)
            b.setProperty("key", key)
            b.setToolTip(why)
            b.setChecked(key == self.split_unit())
            units.addButton(b)
            urow.addWidget(b)
        urow.addStretch(1)
        box.addLayout(urow)
        unote = QLabel("")
        unote.setProperty("hint", "1")
        unote.setWordWrap(True)
        unote.setContentsMargins(22, 0, 0, 6)
        box.addWidget(unote)

        def unit():
            b = units.checkedButton()
            return str(b.property("key")) if b else "syllable"

        def unit_note():
            why = ("がっ | こう" if unit() == "syllable" else
                   "が | っ | こ | う" if unit() == "mora" else
                   "君の | 聞こえる")
            if unit() == "word" and not SY.chinese_words_complete():
                why += ("  ·  install jieba for Chinese words")
            unote.setText(why)

        row = QHBoxLayout()
        row.addWidget(QLabel("Language"))
        from .langpick import LangBox
        langs = LangBox(lang)
        langs.setMinimumWidth(T.px(240))
        langs.setToolTip("")
        row.addWidget(langs)
        row.addStretch(1)
        whole = QCheckBox("the whole song")
        whole.setChecked(not self.selected() or len(self.selected()) < 2)
        row.addWidget(whole)
        again = QCheckBox("re-split words already split")
        again.setToolTip("")
        again.setChecked(resplit)
        row.addWidget(again)
        box.addLayout(row)
        learn = QCheckBox("Remember corrections")
        learn.setToolTip("Use your corrections in future songs too.")
        learn.setChecked(self.split_learn())
        box.addWidget(learn)

        shown = QLabel("")
        shown.setProperty("hint", "1")
        box.addWidget(shown)
        hint = QLabel("Type over a split to correct it, with <b>|</b> "
                      "between syllables. Several ways: <b>lone|lier / "
                      "lone|li|er</b>.")
        hint.setProperty("hint", "1")
        hint.setWordWrap(True)
        box.addWidget(hint)
        preview = QTableWidget(0, 3)
        preview.setHorizontalHeaderLabels(["word", "split", ""])
        preview.verticalHeader().setVisible(False)
        preview.setFont(T.font(13, 500, mono=True))
        preview.horizontalHeader().setStretchLastSection(False)
        preview.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch)
        preview.setColumnWidth(0, 190)
        preview.setColumnWidth(2, 74)
        box.addWidget(preview, 1)
        note = QLabel("")
        note.setProperty("hint", "1")
        box.addWidget(note)

        def scope():
            return (list(range(len(self.doc.lines))) if whole.isChecked()
                    else (self.selected() or [self.list.cursor[0]]))

        def chosen():
            b = group.checkedButton()
            return str(b.property("key")) if b else "sung"

        def refresh():
            words = []
            for i in scope():
                if not 0 <= i < len(self.doc.lines):
                    continue
                for g in self.doc.lines[i].groups():
                    for run in g.words():
                        if len(run) > 1 and not again.isChecked():
                            continue
                        words.append(g.word_text(run))
            seen, uniq = set(), []
            for w in words:
                if SY.key(w) not in seen:
                    seen.add(SY.key(w))
                    uniq.append(w)
            kept = SY.overrides()
            unsaved = SY.held()
            rows = []
            ja = ops.japanese(self.doc)
            for w in uniq:
                pieces = SY.split(w, chosen(), langs.code(), unit(), ja)
                if (len(pieces) > 1 or SY.key(w) in kept
                        or SY.shared_ways(w, langs.code())):
                    rows.append((w, pieces))
            ways, shared = {}, set()
            for w, pieces in rows:
                every = SY.ways_for(w, langs.code())
                if (every and SY.key(w) not in kept
                        and SY.shared_ways(w, langs.code())):
                    shared.add(SY.key(w))
                low = [x.lower() for x in pieces]
                more = [m for m in every if [x.lower() for x in m] != low]
                if more:
                    ways[w] = "|".join(pieces) + "".join(
                        " / " + "|".join(m) for m in more)
                if len(rows) >= 400:
                    break
            preview.blockSignals(True)
            preview.setRowCount(len(rows))
            for r, (w, pieces) in enumerate(rows):
                first = QTableWidgetItem(w)
                first.setFlags(Qt.ItemFlag.ItemIsEnabled
                               | Qt.ItemFlag.ItemIsSelectable)
                first.setForeground(T.q(T.MUTE))
                preview.setItem(r, 0, first)
                cell = QTableWidgetItem(ways.get(w, "|".join(pieces)))
                cell.setData(Qt.ItemDataRole.UserRole, w)
                preview.setItem(r, 1, cell)
                mark = QTableWidgetItem(
                    "this song" if SY.key(w) in unsaved
                    else "kept" if SY.key(w) in kept
                    else "shared" if SY.key(w) in shared else "")
                if SY.key(w) in unsaved:
                    mark.setToolTip("This song only.")
                elif SY.key(w) in shared:
                    mark.setToolTip("From the shared splits.")
                mark.setFlags(Qt.ItemFlag.ItemIsEnabled
                              | Qt.ItemFlag.ItemIsSelectable)
                mark.setForeground(T.q(T.LEAD))
                preview.setItem(r, 2, mark)
            preview.blockSignals(False)
            cut = sum(1 for _w, p in rows if len(p) > 1)
            saved = len(kept) - sum(1 for k in unsaved if k not in SY._kept())
            shown.setText(f"{cut} of {len(uniq)} words would be cut, across "
                          f"{len(scope())} line(s)"
                          + (f" — {saved} correction(s) remembered"
                             if saved else "")
                          + (f", {len(unsaved)} for this song only"
                             if unsaved else ""))

        def corrected(item):
            if item.column() != 1:
                return
            word = str(item.data(Qt.ItemDataRole.UserRole) or "")
            if not word:
                return
            ways, bad = SY.parse_ways(word, item.text())
            if bad or not ways:
                note.setText(f"“{bad or item.text()}” does not spell {word} "
                             f"— a split may be wrong, the lyric may not "
                             f"change")
                QTimer.singleShot(0, refresh)
                return
            said = " / ".join("|".join(w) for w in ways)
            if learn.isChecked():
                SY.let_go(word)
                SY.remember_split(word, ways[0], also=ways[1:])
                note.setText(f"remembered: {word} → {said}")
            else:
                SY.hold(word, ways)
                note.setText(f"for this song only: {word} → {said}")
            QTimer.singleShot(0, refresh)

        preview.itemChanged.connect(corrected)

        for w in (whole, again):
            w.toggled.connect(refresh)
        learn.toggled.connect(lambda on: K.remember(split_learn=bool(on)))
        langs.picked.connect(lambda _c: refresh())
        group.buttonClicked.connect(refresh)
        units.buttonClicked.connect(lambda _b: (unit_note(), refresh()))
        unit_note()
        refresh()

        under = QHBoxLayout()
        forget = QPushButton("Forget this correction")
        forget.setProperty("ghost", "1")
        forget.setToolTip("Undo your correction for this word.")

        def drop():
            items = preview.selectedItems()
            if not items:
                return
            word = str(preview.item(items[0].row(), 0).text())
            if SY.let_go(word):
                note.setText(f"let go: {word} is back under "
                             + ("its kept split" if SY.key(word) in SY._kept()
                                else "the rule"))
                QTimer.singleShot(0, refresh)
            elif SY.forget_split(word):
                note.setText(f"forgotten: {word}")
                QTimer.singleShot(0, refresh)

        forget.clicked.connect(drop)
        under.addWidget(forget)
        under.addStretch(1)
        share = QPushButton("Share to the shared splits…")
        share.setProperty("ghost", "1")
        share.setToolTip("Send your corrections to the shared splits. "
                         "You'll see the changes first.")

        def share_mine():
            rows = sorted({it.row() for it in preview.selectedItems()})
            rows = rows or range(preview.rowCount())
            words = [preview.item(r, 0).text() for r in rows
                     if preview.item(r, 0) is not None]
            SU.share_corrections(dlg, langs.code(), words, note.setText)

        share.clicked.connect(share_mine)
        under.addWidget(share)
        box.addLayout(under)
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        ok = btn.button(QDialogButtonBox.StandardButton.Ok)
        ok.setText("Split")
        ok.setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        K.remember(split_method=chosen(), split_lang=langs.code(),
                   split_resplit=again.isChecked(), split_unit=unit())
        self.b_syllabify(scope(), chosen(), langs.code(),
                         again.isChecked(), unit(), dialogue=True)

    def remember_word(self, line: int, voice: int, syl: int) -> None:
        """Keep how this word was split for the next song; a word taken back
        apart or undone is forgotten again."""
        from . import syllables as SY
        g = self.doc.group(line, voice)
        if g is None or not 0 <= syl < len(g.syls):
            return
        run = next((r for r in g.words() if syl in r), None)
        if not run:
            return
        word = g.word_text(run)
        pieces = [g.syls[i].text for i in run]
        self._last_word = (line, voice, run[0])
        also, self.list.split_also = getattr(self.list, "split_also",
                                             False), False
        if not self.split_learn():
            # Remember corrections is off: the split is this song's alone.
            # Held rather than dropped, so Syllabify and the automatic split
            # answer the same way for the rest of the song -- and nothing in
            # the store is added to or taken away.
            if len(pieces) > 1:
                low = [x.lower() for x in pieces]
                ways = [w for w in SY.ways_for(word)
                        if [x.lower() for x in w] != low]
                SY.hold(word, ways + [pieces] if also else [pieces] + ways)
            else:
                SY.let_go(word)
            return
        if len(pieces) > 1:
            if SY.is_accepted(word, pieces):
                return
            if also:
                if SY.add_also(word, pieces):
                    self.say(f"remembered: {word} → {'|'.join(pieces)}, "
                             f"as well as the usual way")
            elif SY.remember_split(word, pieces):
                self.say(f"remembered: {word} → {'|'.join(pieces)}")
        elif SY.forget_split(word):
            self.say(f"forgotten: {word} is one piece again")

    def b_split_word(self) -> None:
        i, v, k = self.list.cursor
        self.push_undo()
        self.do(self.list._split_prompt(i, v, k))
        self.remember_word(i, v, k)

    def b_absorb_marks(self) -> None:
        """Whole song, not the selection: it is a repair, not an edit."""
        self.push_undo()
        self.do(ops.absorb_marks(self.doc)
                or "no marks standing on their own")

    def _picked_words(self) -> list:
        """The selected words when more than one, else nothing (one word is the
        cursor's job)."""
        got = self.list.selected_words()
        return got if len(got) > 1 else []

    def b_join(self) -> None:
        picked = self._picked_words()
        if picked:
            self.push_undo()
            self.do(ops.join_run(self.doc, picked))
            return
        got = self._cursor_word()
        if not got:
            return
        i, v, _k, w = got
        self.push_undo()
        self.do(ops.join_words(self.doc, i, v, w))
        self.remember_word(i, v, _k)

    def b_join_one(self) -> None:
        glued: list[str] = []
        picked = self._picked_words()
        if picked:
            self.push_undo()
            self.do(ops.join_run_as_one(self.doc, picked, note=glued.extend))
            self.keep_whole(glued)
            return
        got = self._cursor_word()
        if not got:
            return
        i, v, _k, w = got
        self.push_undo()
        self.do(ops.join_as_one(self.doc, i, v, w, note=glued.extend))
        self.keep_whole(glued)

    def keep_whole(self, phrases: list[str]) -> None:
        """Keep these phrases from being cut up by the automatic split (a kept
        one-piece split), carried to the next song."""
        from . import syllables as SY
        if not self.split_learn():
            for p in phrases:
                SY.hold(p, [[p]])
            return
        kept = [p for p in phrases if SY.remember_split(p, [p])]
        if kept:
            self.say(f"sung as one: {kept[0]}"
                     + (f" (+{len(kept) - 1} more)" if len(kept) > 1 else "")
                     + " — remembered, so the automatic split leaves it")

    def b_end_word(self) -> None:
        picked = self._picked_words()
        if picked:
            self.push_undo()
            self.do(ops.break_words(self.doc, picked))
            return
        i, v, k = self.list.cursor
        self.push_undo()
        self.do(ops.end_word(self.doc, i, v, k))
        self.remember_word(i, v, k)

    def b_merge_syls(self) -> None:
        picked = self._picked_words()
        if picked:
            self.push_undo()
            self.do(self.list.merge_words(picked))
            return
        i, v, k = self.list.cursor
        self.push_undo()
        self.do(self.list.merge_syllable(i, v, k))
        self.remember_word(i, v, k)

    def b_flip_agent(self) -> None:
        sel = self.selected()
        if not sel:
            return
        now = self.doc.lines[sel[0]].agent
        self.push_undo()
        self.do(ops.set_agent(self.doc, sel, "v2" if now == "v1" else "v1"))

    def b_to_bg(self) -> None:
        i, v, k = self.list.cursor
        if v != 0:
            self.say("that is already a backing vocal")
            return
        g = self.doc.group(i, 0)
        if g is None:
            return
        self.push_undo()
        self.do(ops.to_background(self.doc, i, k, len(g.syls) - 1))

    def b_to_lead(self) -> None:
        rows = self.list.selected_rows() or [self.list.cursor[:2]]
        self.push_undo()
        self.do(ops.to_leads(self.doc, rows))

    def b_spread(self) -> None:
        """Every selected row, not the one the cursor is in."""
        rows = self.list.selected_rows() or [self.list.cursor[:2]]
        self.push_undo()
        self.do(ops.spread_rows(self.doc, rows))

    def b_shift(self, delta: float) -> None:
        sel = self.list.selected_rows() or [self.list.cursor[:2]]
        self.push_undo()
        self.do(ops.shift(self.doc, sel, delta), structural=False)

    def b_offset(self) -> None:
        """Shift the selection (or every line) by a typed amount; Measure hears
        the voice's lateness against these timings (AA.lyric_offset); Match
        Spotify finds how far Spotify's copy sits from the file (spotify_match)."""
        rows = self.list.selected_rows()
        dlg = QDialog(self)
        dlg.setWindowTitle("Offset")
        box = QVBoxLayout(dlg)
        what = QLabel(f"Moves the {len(rows)} selected line(s)." if rows
                      else "Moves every line in the song.")
        what.setProperty("hint", "1")
        box.addWidget(what)
        bar = QHBoxLayout()
        spin = QDoubleSpinBox()
        spin.setRange(-90.0, 90.0)
        spin.setDecimals(3)
        spin.setSingleStep(0.01)
        spin.setSuffix(" s")
        bar.addWidget(spin, 1)
        meas = QPushButton("Measure")
        meas.setToolTip("Measure the offset from the audio.")
        bar.addWidget(meas)
        spot = QPushButton("Match Spotify")
        spot.setToolTip(
            "How far Spotify's copy of the song sits from the file these words "
            "were timed on. Have Spotify on this song (playing or paused): its "
            "own analysis of the track is lined up with the file. Nothing is played.")
        bar.addWidget(spot)
        use = QPushButton("Use")
        use.setEnabled(False)
        bar.addWidget(use)
        box.addLayout(bar)
        heard = QLabel("")
        heard.setProperty("hint", "1")
        heard.setWordWrap(True)
        box.addWidget(heard)
        stretch = QCheckBox("")
        stretch.setToolTip(
            "Spotify's copy plays at another speed: stretch every time to it "
            "(time × the factor + the shift in the box) instead of only shifting.")
        stretch.hide()
        box.addWidget(stretch)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        box.addWidget(btns)
        alive = [True]
        got_delta = [0.0]
        got_warp = [None]       # spotify_match's warp, while its box is offered

        def no_warp() -> None:
            got_warp[0] = None
            stretch.hide()

        def suggested() -> float:
            w = got_warp[0]
            return float(w["at"]) if w and stretch.isChecked() else got_delta[0]

        def flip(_state) -> None:
            """The box's other answer in the spin, if it still holds this one's."""
            w = got_warp[0]
            if w is None:
                return
            was = got_delta[0] if stretch.isChecked() else float(w["at"])
            if abs(spin.value() - was) < 5e-4:
                spin.setValue(suggested())

        stretch.stateChanged.connect(flip)

        def idle(on: bool) -> None:
            meas.setEnabled(on)
            spot.setEnabled(on)

        def measured(res, err) -> None:
            if not alive[0]:
                return
            idle(True)
            no_warp()
            if err or not res:
                heard.setText(f"Nothing heard — {err or f'needs {AA.OFFSET_MIN_ANCHORS}+ entries after a silence in these lines'}.")
                return
            d = float(res["delta"])
            got_delta[0] = d
            use.setEnabled(True)
            heard.setText(
                f"Heard {d:+.3f}s (peak {res['ratio']}× the next, halves "
                f"{res['spread']:.2f}s apart, {res['n']} entries) — "
                + ("sure." if res["sure"] else
                   "within what it can tell apart from right; use with care."
                   if abs(d) <= AA.OFFSET_NEAR else "not sure."))

        def measure() -> None:
            path = self.player.audio_path() or getattr(self.wave, "_from", "")
            if not path:
                heard.setText("Open the audio file first — there is nothing to hear.")
                return
            lines = _offset_lines(self.doc, rows)
            held = getattr(self, "_heard_rows", None)

            def job(_say):
                vr = held[1] if held and held[0] == path else AA.song_vocals(path)
                if vr:
                    self._heard_rows = (path, vr)
                L = __import__("lyrics_gui")
                return AA.lyric_offset(vr, L.sung_spans(lines), L.anchors_of(lines)) if vr else {}

            if self.run(job, measured, lane="offset"):
                idle(False)
                heard.setText("Listening…")

        file_name = [""]

        def matched(res, err) -> None:
            if not alive[0]:
                return
            idle(True)
            if err or not res:
                why = (err.split(": ", 1)[-1] if err else
                       f"couldn't read {file_name[0]}").rstrip()
                heard.setText("Couldn't match Spotify — " + why
                              + ("" if why.endswith(("?", "!", ".")) else "."))
                return
            text, usable = _spotify_said(res, file_name[0])
            if self.player.kind == "spotify":
                text += (" (The editor is following Spotify: lines tapped along "
                         "to it are already on its clock.)")
            heard.setText(text)
            if usable:
                got_delta[0] = float(res["delta"])
                use.setEnabled(True)
            w = res.get("warp")
            if w:
                got_warp[0] = w
                stretch.setText(f"Warp to Spotify's speed: times × {float(w['scale']):.5f}, "
                                f"plus the shift in the box")
                stretch.setChecked(True)
                stretch.show()

        def match_spotify() -> None:
            path = self.player.audio_path() or getattr(self.wave, "_from", "")
            if not path:
                heard.setText("Open the audio these words were timed on first — "
                              "it is what Spotify's copy is compared with.")
                return
            file_name[0] = pathlib.Path(path).name
            port = int(getattr(self.args, "port", 9222) or 9222)

            def job(_say):
                from . import spotify_match as SM
                track = SM.spotify_track(port)
                got = SM.measure(path, track)
                return dict(got, track=track) if got else {}

            if self.run(job, matched, lane="offset"):
                idle(False)
                use.setEnabled(False)
                no_warp()
                heard.setText("Lining the file up with what Spotify is playing…")

        meas.clicked.connect(measure)
        spot.clicked.connect(match_spotify)
        use.clicked.connect(lambda: spin.setValue(suggested()))
        ok = dlg.exec() == QDialog.DialogCode.Accepted
        alive[0] = False
        delta = round(spin.value(), 3)
        warp = got_warp[0] if stretch.isChecked() else None
        if ok and warp:
            self.push_undo()
            self.do(ops.warp(self.doc, rows or range(len(self.doc.lines)),
                             float(warp["scale"]), delta), structural=False)
        elif ok and delta:
            self.push_undo()
            self.do(ops.shift(self.doc, rows or range(len(self.doc.lines)), delta),
                    structural=False)

    def b_nudge_syl(self, delta: float) -> None:
        i, v, k = self.list.cursor
        g = self.doc.group(i, v)
        if g is None or not 0 <= k < len(g.syls) or not g.syls[k].timed:
            return
        s = g.syls[k]
        self.push_undo()
        self.do(ops.set_time(self.doc, i, v, k, s.start + delta,
                             (s.end or s.start) + delta), structural=False)

    def b_clear(self) -> None:
        self.push_undo()
        self.do(ops.clear_times(self.doc, self.list.selected_rows()
                                or [self.list.cursor[:2]]))

    def b_snap(self) -> None:
        self.push_undo()
        self.do(ops.snap_line_ends(self.doc))

    def seek(self, t: float) -> None:
        _flog("seek", to=round(t, 3), was=round(self.player.position(), 3),
              caller=__import__("lyrics_gui")._flog_caller())
        self.player.seek(t)
        self.wave.pos = t
        self.wave.update()

    def toggle(self) -> None:
        if self.wave.scrub_at is not None:
            # Not under a scrub: the playhead is the pointer's until let go.
            self.say("let go of the playhead to play")
            return
        self.player.toggle()

    # ---------------------------------------------------------------- storage
    def cache_dialogue(self) -> None:
        """Every cache, its size and a button to clear it; the `keep` ones
        warned about and left out of "clear everything"."""
        import caches
        dlg = QDialog(self)
        dlg.setWindowTitle("Storage")
        _fit_screen(dlg, 720, 520)
        box = QVBoxLayout(dlg)
        head = QLabel("")
        head.setProperty("hint", "1")
        head.setWordWrap(True)
        box.addWidget(head)
        page = QWidget()
        stack = QVBoxLayout(page)
        stack.setContentsMargins(0, 0, 0, 0)
        grid = QGridLayout()
        stack.addLayout(grid)
        stack.addStretch(1)
        box.addWidget(_rows_scroller(page), 1)

        def fill(refresh: bool = True) -> None:
            while grid.count():
                w = grid.takeAt(0).widget()
                if w is not None:
                    w.setParent(None)
            got = caches.sizes(refresh=refresh)
            rows = [r for r in got.values() if not r.get("training")]
            rows.sort(key=lambda r: -r["bytes"])
            for i, row in enumerate(rows):
                name = QLabel(row["label"] + ("  *" if row.get("keep") else ""))
                name.setToolTip(row["note"])
                grid.addWidget(name, i, 0)
                amount = QLabel(row["human"])
                amount.setAlignment(Qt.AlignmentFlag.AlignRight
                                    | Qt.AlignmentFlag.AlignVCenter)
                grid.addWidget(amount, i, 1)
                btn = QPushButton("Clear")
                btn.setEnabled(row["bytes"] > 0)
                btn.clicked.connect(
                    lambda _c=False, k=row["key"]: one(k))
                grid.addWidget(btn, i, 2)
            spare = sum(r["bytes"] for r in rows if not r.get("keep"))
            head.setText(
                f"{caches.cache_dir()}\n\n"
                f"{caches.human(sum(r['bytes'] for r in rows))} in total, "
                f"{caches.human(spare)} safe to clear. * = made on this "
                f"machine, cleared one at a time.")

        def one(key: str) -> None:
            row = caches.sizes().get(key) or {}
            if row.get("keep") and not _confirm(dlg, row):
                return
            _ok, _freed, why = caches.clear(key)
            self.say(why)
            fill()

        def everything() -> None:
            freed, said = caches.clear_all(include_kept=False)
            self.say(f"{caches.human(freed)} freed" if said
                     else "the caches were already empty")
            fill()

        bar = QHBoxLayout()
        creds = QPushButton("Forget credentials")
        creds.setToolTip("Your Genius access token and the saved Apple Music "
                         "key.")
        creds.clicked.connect(lambda: self._forget_creds(dlg))
        bar.addWidget(creds)
        bar.addStretch(1)
        allbtn = QPushButton("Clear everything safe")
        allbtn.clicked.connect(everything)
        bar.addWidget(allbtn)
        done = QPushButton("Done")
        done.clicked.connect(dlg.accept)
        bar.addWidget(done)
        box.addLayout(bar)
        fill()
        dlg.exec()

    def _forget_creds(self, parent) -> None:
        import caches
        held = [c["label"] for c in caches.credentials() if c["present"]]
        if not held:
            self.say("nothing stored to forget")
            return
        if QMessageBox.question(
                parent, "Forget credentials",
                "Forget " + " and ".join(held) + "?\n\n"
                "The Apple key re-fetches itself. The Genius access token is yours "
                "and would have to be typed in again.") != \
                QMessageBox.StandardButton.Yes:
            return
        _n, said = caches.forget()
        self.say("; ".join(said))

    # ------------------------------------------------------------ the model
    def _vocal_ready(self) -> str:
        """The song whose separated vocal (map and stem) is on disk, or ""."""
        wave = getattr(self, "wave", None)
        if wave is None or wave.vocal is None or not self.player.can_hear():
            return ""
        path = self.player.audio_path()
        if not path:
            return ""
        try:
            return path if vocalmap.stem_path(path).exists() else ""
        except Exception:                                # noqa: BLE001
            return ""

    def sync_vocal_mix(self) -> None:
        """Offer the control, or explain why it is not on offer."""
        path = self._vocal_ready()
        on = bool(path)
        for w in (self.voc_slider, self.voc_amt, self.voc_lbl):
            w.setEnabled(on)
        tip = "How much of the backing to turn down, leaving the vocal."
        if not on:
            if not self.player.can_hear():
                tip = "Local audio only."
            elif getattr(getattr(self, "wave", None), "vocal", None) is None:
                tip = "Turn on Vocal view first."
            else:
                tip = "Turn Vocal view off and on again to enable this."
            if self.voc_slider.value():
                self.voc_slider.setValue(0)
        for w in (self.voc_slider, self.voc_amt, self.voc_lbl):
            w.setToolTip(tip)
        self._vocal_label()
        # Shown as the vocal arrives or goes, not at the next mode switch.
        self._set_mode_bits()

    def _restore_vocal_mix(self) -> None:
        """Put the vocal slider back where it was left, on a freshly separated
        song when the setting is not 0, and say so."""
        want = int(K.config().get("vocal_mix", 0) or 0)
        want = max(0, min(100, want))
        if not want or not self.voc_slider.isEnabled():
            return
        if self.voc_slider.value() == want:
            self._vocal_apply()
        else:
            self.voc_slider.setValue(want)

    def _vocal_label(self) -> None:
        v = self.voc_slider.value()
        self.voc_amt.setText("mix" if not v else
                             ("stem" if v >= 100 else f"{v}%"))

    def _vocal_mix(self, v: int) -> None:
        """The slider moved. The render waits for the hand to stop."""
        self._vocal_label()
        if not self.voc_slider.isEnabled():
            return
        K.remember_soon(vocal_mix=int(v))
        if v <= 0 or v >= 100:
            self._voc_render.stop()
            self._vocal_apply()
            return
        self._voc_render.start()

    def _vocal_apply(self) -> None:
        """Put the mix the slider is asking for onto the speakers."""
        path = self._vocal_ready()
        if not path or self._voc_busy:
            return
        level = self.voc_slider.value() / 100.0
        want = str(path)
        if level > 0:
            try:
                if level >= 1.0:
                    want = str(vocalmap.stem_path(path))
                else:
                    ready = vocalmap.blend_path(path, level)
                    if not ready.exists():
                        self._vocal_render(path, level)
                        return
                    want = str(ready)
            except Exception as exc:                     # noqa: BLE001
                self.say(f"could not use the separated vocal — {exc}")
                return
        if self.player.heard() != want:
            self.player.hear(want)
        self.say("the song as it is" if level <= 0 else
                 ("the separated vocal alone" if level >= 1.0 else
                  f"the vocal up, the backing at {100 - self.voc_slider.value()}%"))

    def _vocal_render(self, path: str, level: float) -> None:
        """Mix one off the main thread, then come back and play it."""
        self._voc_busy = True

        def job(say):
            return vocalmap.blend(path, level, say)

        def got(res, err):
            self._voc_busy = False
            if err or not res:
                self.say(f"could not mix the vocal — {err or 'nothing came back'}")
                return
            if abs(self.voc_slider.value() / 100.0 - level) > 1e-6:
                self._vocal_apply()
                return
            self.player.hear(str(res))
            self.say(f"the vocal up, the backing at "
                     f"{100 - self.voc_slider.value()}%")

        self.run(job, got)

    def b_vocal_view(self) -> None:
        """Put the separated vocal's spectrogram behind the words.

        The separation is the slow part and it is done once per song, kept on
        disk by `vocalmap` -- so this is a minute the first time somebody
        opens a song and nothing the second.
        """
        if self.wave.vocal is not None:
            self.wave.show_vocal = not self.wave.show_vocal
            self.wave.show_marks = self.wave.show_vocal
            if self.wave.show_vocal:
                self.wave.show_spec = False
            self.wave.update()
            self._set_mode_bits()
            self.say("vocal view on" if self.wave.show_vocal
                     else "back to the envelope")
            if not self.wave.show_vocal and K.config().get("spec_on", False):
                self._spec_show(True)
            return
        path = self.player.audio_path() or getattr(self.wave, "_from", "")
        if not path:
            self.say("open the audio file first — there is nothing to separate")
            return
        own = "" if vocalmap.has_map(path) else vocalmap.find_own(path)
        self._vocal_build(path, own)

    def b_spectrogram(self) -> None:
        """Menu: the mixture's spectrogram on or off, kept for next time."""
        on = not (self.wave.show_spec and not self.wave.show_vocal)
        K.remember(spec_on=on)
        self._spec_show(on)
        if self.drawer.isVisible():
            self.drawer.refresh()

    def _spec_show(self, on: bool, auto: bool = False) -> None:
        """Show or hide the spectrogram, building it first if need be.
        `auto`: a song opening, which never takes the strip from Vocal view."""
        if not on:
            if self.wave.show_spec:
                self.wave.show_spec = False
                self.wave.update()
                self.say("back to the envelope")
            return

        def show(res) -> None:
            self.wave.spec = res
            if auto and self.wave.show_vocal:
                return
            self.wave.show_spec = True
            self.wave.show_vocal = self.wave.show_marks = False
            self.wave.claimed = None
            self.wave.update()
            self._set_mode_bits()
            self.say("spectrogram — the whole mix, so drums and all")

        if self.wave.spec is not None:
            show(self.wave.spec)
            return
        path = self.player.audio_path() or getattr(self.wave, "_from", "")
        if not path:
            if not auto:
                self.say("open the audio file first — there is nothing to draw")
            return

        def job(say):
            return vocalmap.VocalMap.mixture(path, say=say)

        def got(res, err):
            if err or res is None:
                self.say(f"no spectrogram — {err or 'nothing came back'}")
                return
            if path != (self.player.audio_path()
                        or getattr(self.wave, "_from", "")):
                return              # another song was opened meanwhile
            show(res)

        self.say("drawing the spectrogram…")
        # Its own lane: on the main one a song opening refused it, the
        # waveform being read there at the same moment.
        self.run(job, got, lane="spec")

    def b_vocal_own(self) -> None:
        """Use a vocal somebody already has (a stem pack, UVR, the artist's)
        instead of separating one with demucs."""
        path = self.player.audio_path() or getattr(self.wave, "_from", "")
        if not path:
            self.say("open the audio file first — the vocal is lined up with it")
            return
        own, _f = QFileDialog.getOpenFileName(
            self, "Your separated vocal", str(pathlib.Path(path).parent), AUDIO)
        if not own:
            return
        self.wave.vocal = None
        self._vocal_build(path, own)

    def b_vocal_separate(self) -> None:
        """Throw away this song's kept vocal and separate it with demucs."""
        path = self.player.audio_path() or getattr(self.wave, "_from", "")
        if not path:
            self.say("open the audio file first — there is nothing to separate")
            return
        vocalmap.forget(path)
        self.wave.vocal = None
        self.sync_vocal_mix()
        self._vocal_build(path, "", separate=True)

    def _vocal_build(self, path: str, own: str = "", separate: bool = False) -> None:
        """Build (or read back) the vocal view, from `own` when given."""
        from . import stem
        ok, why = stem.available(separate=separate or not (
            own or vocalmap.has_map(path)))
        if not ok:
            self.say(why + "; Spectrogram draws the song without them")
            return

        quick = bool(K.config().get("voc_quick", False))

        def job(say):
            got = vocalmap.VocalMap.build(path, stems=True, say=say, own=own,
                                          quick=quick)
            # Worked out here, off the window's thread: the marks are a
            # second of pitch tracking, and asked for first by the strip's
            # paint they froze the editor for that second the moment the
            # view came on.
            got.marks()
            got.flux()
            return got

        def got(res, err):
            if err or res is None:
                self.say(f"no vocal view — {err or 'nothing came back'}")
                return
            spans = self._sung_spans()
            fit = res.agrees(spans)
            if spans and not fit.get("trusted"):
                ask = QMessageBox.question(
                    self, "This may not be the same recording",
                    f"This audio doesn't seem to match the recording this "
                    f"lyric was timed against.\n\n"
                    f"{fit.get('why') or ''}\n\n"
                    f"Show it anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)
                if ask != QMessageBox.StandardButton.Yes:
                    self.wave.vocal = None
                    self.sync_vocal_mix()
                    self.say(f"vocal view not shown — "
                             f"{fit.get('why') or 'wrong song'}")
                    return
                self.say("vocal view — shown at your say-so; the audio and "
                         "the lyric do not agree")
            self.wave.vocal = res
            self.wave.show_vocal = self.wave.show_marks = True
            self.wave.show_spec = False
            self.wave._pix = None
            self._mark_claims()
            self.wave.update()
            self.sync_vocal_mix()
            self._restore_vocal_mix()
            marks = res.marks()
            agree = fit.get("separation")
            self.say(f"vocal view — {len(marks['starts'])} place(s) the "
                     f"singing starts, {len(marks['entrances'])} of them out "
                     f"of silence"
                     + (f"; the audio agrees with the lyric by {agree} points"
                        if agree is not None else ""))

        self.say(f"reading your vocal — {pathlib.Path(own).name}…" if own
                 else "separating the vocal…")
        self.run(job, got)

    def b_snap_taps(self) -> None:
        """Snap taps to vocal attacks, on or off (V by default)."""
        on = not bool(K.config().get("tap_attack_snap", False))
        K.remember(tap_attack_snap=on)
        said = "taps snap to vocal attacks" if on else "taps land where pressed"
        if on and self.wave.vocal is None:
            said += " — once the vocal view is on"
        self.say(said)

    def b_vocal_marks(self) -> None:
        if self.wave.vocal is None:
            self.say("nothing to mark yet — turn the vocal view on first")
            return
        self.wave.show_marks = not self.wave.show_marks
        self._mark_claims()
        self.wave.update()
        self.say("marks on" if self.wave.show_marks else "marks off")

    def _mark_claims(self) -> None:
        """Work out which marks the document accounts for, for the strip;
        recomputed per edit while marks are shown."""
        if self.wave.vocal is None or not self.wave.show_marks:
            self.wave.claimed = None
            return
        rows = list(range(len(self.doc.lines)))
        got = ops.claims(self.doc, rows, self.wave.vocal.marks()["starts"])
        self.wave.claimed = got["usable"]

    def _sung_spans(self) -> list:
        """Every stretch the document says somebody is singing in."""
        return [(s.start, s.end if s.end is not None else s.start + 0.1)
                for ln in self.doc.lines for g in ln.groups()
                for s in g.syls if s.timed]

    def vocal_report(self) -> None:
        """What the vocal does and does not say about this document: trust on
        this song, ambiguous marks, stranded words. Changes no timing."""
        if self.wave.vocal is None:
            self.say("separate the vocal first — Vocal view")
            return
        vm = self.wave.vocal
        rows = self._timing_scope()
        marks = vm.marks()
        dlg = QDialog(self)
        dlg.setWindowTitle("Vocal report")
        dlg.resize(720, 560)
        box = QVBoxLayout(dlg)
        head = QLabel("")
        head.setProperty("hint", "1")
        head.setWordWrap(True)
        box.addWidget(head)

        row = QHBoxLayout()
        row.addWidget(QLabel("count a word as near a mark within"))
        reach = QDoubleSpinBox()
        reach.setRange(0.02, 1.0)
        reach.setSingleStep(0.01)
        reach.setDecimals(2)
        reach.setSuffix(" s")
        reach.setValue(float(K.config().get("snap_reach", ops.RADIUS)))
        row.addWidget(reach)
        row.addStretch(1)
        box.addLayout(row)

        report = QLabel("")
        report.setWordWrap(True)
        report.setFont(QFont("monospace", 10))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(report)
        box.addWidget(scroll, 1)

        def measure():
            far = reach.value()
            got = ops.claims(self.doc, rows, marks["starts"])
            fit = ops.consistency(self.doc, rows, marks["starts"])
            bias, voted = ops.vocal_bias(self.doc, rows, marks["starts"], far)
            head.setText(
                f"{len(marks['starts'])} place(s) the vocal starts something, "
                f"{len(marks['entrances'])} of them out of real silence. "
                f"{voted} of your words sit within {far:.2f}s of one, "
                f"{bias * 1000:+.0f} ms from it on average. Nothing here "
                f"changes a timing — to move words, use Time selection, "
                f"which knows what the words are.")
            out = [
                "HOW FAR THE MARKS CAN BE TRUSTED ON THIS SONG",
                f"  {fit['covered'] * 100:.0f}% of your words have a mark of "
                f"their own ({fit['heads']} words)",
                f"  of {len(fit['words'])} words sung three times or more, "
                f"{fit['tight']} agree across their repeats to within "
                f"{ops.TIGHT} ms",
                f"  median spread between repeats: {fit['spread']:.0f} ms",
                "",
            ]
            if fit["words"]:
                out.append("  the least repeatable, worst first —")
                for word, n, offs, sp in fit["words"][:8]:
                    shown = " ".join("  —  " if o is None else f"{o:+4d}"
                                     for o in offs[:8])
                    out.append(f"    {word:<10} sung {n:>2}   {shown}"
                               f"   spread {sp:>3} ms")
                out.append("")
            out += [
                "WHICH MARKS ARE READABLE",
                f"  {len(got['owner'])} belong to one syllable and no other",
                f"  {len(got['contested'])} have two syllables near them — "
                f"drawn dotted, and read as evidence for neither",
                f"  {len(got['orphan'])} have no timed syllable near them at "
                f"all — a breath, a leak, or a word not timed yet",
                "",
            ]
            adrift = ops.stranded(self.doc, rows, marks["starts"], reach=far,
                                  bias=bias)
            if adrift:
                out.append(f"WORDS SITTING MORE THAN {far:.2f}s FROM ANYTHING "
                           f"THE VOCAL DOES  ({len(adrift)})")
                out.append("  worth another listen; nothing has been moved —")
                for i, v, w, d in adrift[:14]:
                    g = self.doc.group(i, v)
                    runs = g.words() if g else []
                    text = g.word_text(runs[w]) if g and w < len(runs) else "?"
                    out.append(f"    line {i + 1:<4} {text:<16} {d:.2f}s away")
                if len(adrift) > 14:
                    out.append(f"    … and {len(adrift) - 14} more")
            report.setText("\n".join(out))

        reach.valueChanged.connect(lambda _v: measure())
        measure()
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btn.rejected.connect(dlg.reject)
        btn.accepted.connect(dlg.reject)
        box.addWidget(btn)
        dlg.exec()
        K.remember(snap_reach=reach.value())

    def _timing_scope(self):
        """The lines a timing command applies to: the selection, or all."""
        return self.selected() or list(range(len(self.doc.lines)))

    def b_from_first(self) -> None:
        """Time the lines whose first word has been placed; others are passed
        over."""
        rows = self._timing_scope()
        vocal = self.wave.vocal
        starts = ends = notes = bias = None
        voted = 0
        if vocal is not None:
            marks = vocal.marks()
            starts, ends = marks["starts"], marks["ends"]
            notes = set(vocal.notes())
            bias, voted = ops.vocal_bias(self.doc, list(range(len(self.doc.lines))),
                                         starts)
        self.push_undo()
        said, done = [], 0
        for i in rows:
            got = (ops.from_first(self.doc, i, 0, starts, bias, ends=ends, weak=notes)
                   if vocal is not None else ops.from_first(self.doc, i, 0))
            if got:
                done += 1
                said.append(got)
        if not done:
            self.say("no line here has its first word timed and the rest not")
            return
        self.do(said[0] if done == 1 else
                f"timed {done} line(s) from their first words"
                + (f", aimed {bias:+.3f}s off the attack the way this file "
                   f"does ({voted} words voted)" if voted >= 8 else ""),
                structural=False)

    def b_fill_gaps(self) -> None:
        rows = self._timing_scope()
        self.push_undo()
        self.do(ops.fill_gaps(self.doc, rows,
                              float(K.config().get("snap_gap", ops.MAX_GAP))),
                structural=False)

    # ------------------------------------------------------------- shutdown
    # -------------------------------------------------------- romanisation
    def _doc_japanese(self) -> bool:
        return bool(self.doc.lines) and ops.japanese(self.doc)

    def _roman_look(self) -> None:
        """Hand the romanisation settings to the widgets that draw them."""
        self.list.roman_show = bool(settings.roman("roman_show"))
        self.list.roman_detail = str(settings.roman("roman_detail"))
        self.wave.roman_only = bool(settings.roman("roman_wave"))
        self.list.relayout(force=True)
        self.wave.update()

    def _roman_count(self) -> str:
        key = (settings.roman("roman_show"), settings.roman("roman_detail"))
        got = getattr(self, "_roman_said", None)
        if got is not None and got[0] is self.doc and got[1:3] == (
                M.shape_rev(), key):
            return got[3]       # readings are text: times leave this alone
        said = self._roman_count_now()
        self._roman_said = (self.doc, M.shape_rev(), key, said)
        return said

    def _roman_count_now(self) -> str:
        if not settings.roman("roman_show") or not ops.needs_roman(self.doc):
            return ""
        have, want = ops.roman_count(self.doc)
        if settings.roman("roman_detail") == "per line":
            lines = [g for ln in self.doc.lines for g in ln.groups()
                     if SL.needs_roman(g.text())]
            done = sum(1 for g in lines if g.roman_text())
            return f"  ·  {done} of {len(lines)} lines romanised"
        return f"  ·  {have} of {want} syllables romanised" if want else ""

    def _roman_typed(self, line: int, voice: int, syl: int, text: str) -> None:
        """A reading typed into the list: -1 as `syl` is the whole line's."""
        self.push_undo()
        said = (ops.set_line_roman(self.doc, line, voice, text) if syl < 0
                else ops.set_roman(self.doc, line, voice, syl, text))
        if said is None and self._undo:
            self._undo.pop()
            return
        self.do(said, structural=True)

    def b_roman_show(self) -> None:
        on = not settings.roman("roman_show")
        self.apply_settings(self._keep(roman_show=on))
        self.say("romanisation shown under the words" if on
                 else "romanisation hidden")

    def b_roman_fill(self) -> None:
        if not ops.needs_roman(self.doc):
            self.say("nothing in this lyric needs a reading")
            return
        self.push_undo()
        said = ops.fill_roman(self.doc, settings.roman("roman_detail"),
                              settings.roman("roman_particles"))
        if said is None:
            if self._undo:
                self._undo.pop()
            import lyric_doc as SLx
            words = [s.text for ln in self.doc.lines for g in ln.groups()
                     for s in g.syls]
            self.say("every syllable already has a reading" if
                     SLx.can_read(words, ops.japanese(self.doc)) else
                     "the romaniser for this script is not installed — "
                     "pykakasi for Japanese, pypinyin for Chinese")
            return
        self.do(said)

    def b_roman_clear(self) -> None:
        if not any(g.roman or any(s.roman for s in g.syls)
                   for ln in self.doc.lines for g in ln.groups()):
            self.say("there is no romanisation to take off")
            return
        if self.classic():
            ok = QMessageBox.question(
                self, "Clear romanisation?",
                "Take every reading off the lyric — the ones you typed "
                "too?") == QMessageBox.StandardButton.Yes
            if not ok:
                return
        self.push_undo()
        self.do(ops.clear_roman(self.doc))

    def b_roman_genius(self) -> None:
        """Genius' romanised lyric lined up with these words (as the player
        does), every change listed first, existing readings offered as
        corrections."""
        import genius_roman as GR
        import lyrics_gui as L
        token = L.load_token()
        title = str(self.doc.meta.get("Title") or self.player.title() or "")
        artist = str(self.doc.meta.get("Artist") or self.player.artist() or "")
        if not token:
            self.say("From Genius needs a Genius access token — set one in Mild "
                     "Lyrics' Settings ▸ Romanisation")
            return
        ja = ops.japanese(self.doc)
        # Every line is aligned, the English ones as themselves: Genius writes
        # "Unhappy? Nayameru…" as one line, and only a line of ours can take
        # its "Unhappy?" back off the Japanese one.
        rows = [(i, v, g) for i, ln in enumerate(self.doc.lines)
                for v, g in enumerate(ln.groups()) if g.text().strip()]
        if not any(SL.needs_roman(g.text()) for _i, _v, g in rows):
            self.say("nothing in this lyric needs a reading")
            return
        ours = [ops.line_reading(g, ja) or g.text() for _i, _v, g in rows]
        dlg = GeniusRomanFind(self, f"{title} {artist}".strip(), token)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        how, what = dlg.choice()
        if how == "auto" and not title:
            self.say("finding it automatically needs the song's title — Song "
                     "info… first, or search for it")
            return

        def fetch(say):
            if how == "link":
                say("reading the Genius page…")
                sid = GR.song_from_link(what, token=token)
                if not sid:
                    raise RuntimeError("that link is not a Genius song page")
                return GR.romanisation_of(token, sid)
            if how == "hit":
                say("reading the Genius page…")
                return GR.romanisation_of(token, what.get("id"))
            say("looking for a romanised lyric on Genius…")
            return GR.find_romanisation(token, title, artist)

        def job(say):
            # Aligned here, off the GUI thread: up to 1.3s on a long song.
            res = fetch(say)
            if not res:
                return res
            lines, hit = res
            return lines, hit, GR.align(
                ours, lines, asides={n for n, r in enumerate(rows) if r[1]})

        def got(res, err):
            if (err or not res) and GR.site_shut():
                # Not "has none": the pages were never read. Only time lets
                # the script past Cloudflare's check, so no browser is opened.
                self.say(f"{GR.CHALLENGE} — Genius' pages are left alone for "
                         f"{GR.SHUT_FOR // 60} minutes; try again after that")
                return
            if err or not res:
                self.say(f"Genius has no romanised lyric for this song"
                         f"{' — ' + _reason(err) if err else ''}")
                return
            lines, hit, mapping = res
            change = []
            for n, text in sorted(mapping.items()):
                if not SL.needs_roman(rows[n][2].text()):
                    continue
                text = ops.sung_reading(rows[n][2], text, ours[n])
                if not text:
                    continue
                was = rows[n][2].roman_text()
                if was and ops.reading_key(was) == ops.reading_key(text):
                    continue
                change.append((rows[n], text, was))
            if not change:
                self.say(f"Genius' “{hit.get('full_title', 'romanisation')}” "
                         f"agrees with every reading already here")
                return
            picked = self._pick_readings(hit.get("full_title", "Genius"),
                                         change)
            if not picked:
                return
            self.push_undo()
            new = fixed = 0
            for (i, v, _g), text, was in picked:
                done = bool(ops.correct_reading(self.doc, i, v, text))
                if was:
                    fixed += done
                else:
                    new += done
            self.do(", ".join(x for x in (
                f"{new} reading(s) from Genius" if new else "",
                f"{fixed} put right from Genius" if fixed else "") if x)
                or "nothing changed")

        self.run(job, got, lane="lyrics")

    def _pick_readings(self, title: str, change: list) -> list:
        """Every reading Genius would give or put right, one tick each.

        New readings and corrections both start ticked -- the corrections
        are what was asked for -- and untick whatever was typed by hand and
        should stay. Returns the ticked rows of `change`.
        """
        from PyQt6.QtWidgets import QListWidget, QListWidgetItem
        dlg = QDialog(self)
        dlg.setWindowTitle("Romanisation from Genius")
        dlg.resize(720, 520)
        box = QVBoxLayout(dlg)
        adds = sum(1 for *_x, was in change if not was)
        head = QLabel(f"{title}: {adds} line(s) with no reading yet, "
                      f"{len(change) - adds} where Genius reads it "
                      f"differently. Untick any to leave as it is.")
        head.setWordWrap(True)
        box.addWidget(head)
        lst = QListWidget()
        lst.setFont(T.font(13, 500))
        for (_i, _v, g), text, was in change:
            label = (f"{g.text()}\n    was  {was}\n    now  {text}" if was
                     else f"{g.text()}\n    new  {text}")
            it = QListWidgetItem(label)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            lst.addItem(it)
        box.addWidget(lst, 1)
        row = QHBoxLayout()
        for label, on in (("Tick all", True), ("Untick all", False)):
            b = QPushButton(label)
            b.setProperty("ghost", "1")
            b.clicked.connect(lambda _c=False, on=on: [
                lst.item(n).setCheckState(Qt.CheckState.Checked if on
                                          else Qt.CheckState.Unchecked)
                for n in range(lst.count())])
            row.addWidget(b)
        row.addStretch(1)
        box.addLayout(row)
        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        take = btn.button(QDialogButtonBox.StandardButton.Ok)
        take.setText("Take them")
        take.setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return []
        return [c for n, c in enumerate(change)
                if lst.item(n).checkState() == Qt.CheckState.Checked]

    # --------------------------------------------------------------- lanes
    def toggle_lanes(self) -> None:
        self.wave.lanes_all = not self.wave.lanes_all
        K.remember(lanes_all=self.wave.lanes_all)
        self._lane_note()
        self.wave.update()

    def _lane_note(self) -> None:
        """"+1 hidden · Show all 4 voices", or nothing when all of them fit."""
        total, shown = self.wave.lane_counts()
        cap = self.wave.MAX_LANES
        many = total > cap
        self.lanes_btn.setVisible(many)
        self.lanes_note.setVisible(many and not self.wave.lanes_all
                                   and not self.classic())
        self.lanes_note.setText(f"+{total - cap} hidden")
        self.lanes_btn.setText(f"Show {cap} voices" if self.wave.lanes_all
                               else f"Show all {total} voices")
        want = self.wave.want_height()
        base = T.px(float(K.config().get("wave_height", 210.0)))
        self.wave.setMaximumHeight(max(base, want))
        self.wave.setMinimumHeight(max(T.px(120), min(want, T.px(420))))

    def _who(self) -> None:
        """The song's name at the right of the new toolbar."""
        title = str(self.doc.meta.get("Title") or self.player.title() or "")
        artist = str(self.doc.meta.get("Artist") or self.player.artist() or "")
        album = str(self.doc.meta.get("Album") or "")
        self.title_lbl.setText(title or "untitled")
        self.artist_lbl.setText(" · ".join(x for x in (artist, album) if x))

    def closeEvent(self, ev) -> None:                    # noqa: N802 (Qt name)
        if self.dirty:
            got = QMessageBox.question(
                self, "Unsaved changes", "Save before closing?",
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                | QMessageBox.StandardButton.Cancel)
            if got == QMessageBox.StandardButton.Cancel:
                ev.ignore()
                return
            if got == QMessageBox.StandardButton.Save and not self.save():
                ev.ignore()
                return
        if self._vol_save.isActive():
            self._vol_save.stop()
            self._keep_volume()
        K.flush()
        self.scrubber.close()
        # Before the player is let go: leaving must not redraw and push again.
        self.collab.leave(closing=True)
        self.discord_status.stop()
        if getattr(self, "mpris", None) is not None:
            self.mpris.close()
        if self._following:
            self.link.unfollow()
        if self.live.isChecked():
            self.link.release()
            self.link.wait_sent()
        if hasattr(self.player, "close"):
            self.player.close()
        import supervise as SV
        SV.down()                                # quitting: a crash from here on is not restarted
        ev.accept()


def _scroller(widget) -> QScrollArea:
    """A widget that keeps its natural width and scrolls when there is less.

    A layout's minimum width is a hard floor under the window in Qt; putting
    a bar inside one of these takes the floor away without squashing the bar.
    """
    area = QScrollArea()
    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setStyleSheet(f"QScrollArea {{ background: {T.INK_0}; }}")
    return area


def _rows_scroller(widget) -> QScrollArea:
    """Rows that scroll up and down when there are more than the screen holds.

    The other way round from `_scroller`: a window whose rows come from the
    song or the disk has no height of its own, and a layout's minimum height
    is a floor Qt will put below the bottom of the screen, buttons and all.
    """
    area = QScrollArea()
    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return area


def _spotify_said(res: dict, name: str) -> tuple[str, bool]:
    """spotify_match's answer in a sentence, and whether its shift is worth
    offering (not when the two do not look like one recording)."""
    def mmss(s: float) -> str:
        return f"{int(s // 60)}:{s % 60:04.1f}"

    tr = res.get("track") or {}
    song = f"“{tr['name']}”" if tr.get("name") else "copy"
    if tr.get("name") and tr.get("artist"):
        song += f" by {tr['artist']}"
    d, why = float(res["delta"]), res.get("why")
    n, ok = int(res.get("stretches") or 0), int(res.get("agree") or 0)
    if why == "sure":
        text = (f"Spotify's {song} sits {d:+.3f}s from {name}: {ok} of {n} "
                f"stretches agree, within {res.get('spread_ms') or 0:.0f} ms. Sure.")
    elif why == "edit":
        a, b = res.get("fits") or (0.0, 0.0)
        text = (f"Spotify's {song} fits {d:+.3f}s from {name} only from "
                f"{mmss(a)} to {mmss(b)} ({ok} of {n} stretches): the two look "
                f"like different edits, so no one shift fits it all.")
    elif why == "speed":
        ms = float(res.get("drift_ms_min") or 0.0)
        w = res.get("warp")
        rate = (f"{abs(ms):.0f} ms a minute" if abs(ms) < 600
                else f"{abs(ms) / 600:.1f}%")
        text = (f"Spotify's {song} runs {'slower' if ms > 0 else 'faster'} than "
                f"{name}, by about {rate}")
        if w:
            text += (f" (×{float(w['scale']):.5f}). Warped to that and shifted "
                     f"{float(w['at']):+.3f}s, {w['agree']} of {w['stretches']} "
                     f"stretches agree, within {w.get('spread_ms') or 0:.0f} ms. Sure.")
        else:
            text += f": {d:+.3f}s fits only part of the song."
    else:
        text = (f"Spotify's {song} doesn't line up with {name}. Is Spotify "
                f"on this same song?")
    a, b = res.get("local_len"), res.get("spotify_len")
    if a and b and abs(a - b) >= 0.5:
        text += f" (Lengths: {mmss(a)} here, {mmss(b)} on Spotify.)"
    return text, why != "unlike"


def _offset_lines(doc, rows) -> list[dict]:
    """The player's line dicts (start, end, text, syls) for anchors_of / sung_spans."""
    pick = {r if isinstance(r, int) else r[0] for r in rows} if rows else None
    out = []
    for i, ln in enumerate(doc.lines):
        if pick is not None and i not in pick:
            continue
        for g in ln.groups():
            a, b = g.span()
            if a is not None:
                out.append({"start": a, "end": b, "text": g.text(),
                            "syls": [(x.start, x.end) for x in g.syls if x.timed]})
    return sorted(out, key=lambda d: d["start"])


def _fit_screen(dlg, width: int, height: int) -> None:
    """Size a window as asked, but no bigger than the screen it opens on."""
    # not shown yet, the dialog only knows its parent's screen
    scr = (dlg.parentWidget() or dlg).screen() or QApplication.primaryScreen()
    if scr is None:
        dlg.resize(width, height)
        return
    room = scr.availableGeometry()
    # leave the window manager its title bar and a little air
    dlg.resize(min(width, room.width() - 40), min(height, room.height() - 80))


RATE_MIN, RATE_MAX, RATE_DETENT = 0.25, 2.0, 0.05

VOL_NOTCH = 5.0


class VolumeStrip(QWidget):
    """The word "volume", the slider and the readout as one wheel target."""

    def __init__(self, slider: QSlider, parts: list, parent=None) -> None:
        super().__init__(parent)
        self.slider = slider
        self._owed = 0.0
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        for w in parts[:1] + [slider] + parts[1:]:
            if w is not slider:
                w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row.addWidget(w)

    def wheelEvent(self, ev) -> None:                     # noqa: N802 (Qt name)
        if not self.slider.isEnabled():
            return
        self._owed += VOL_NOTCH * ev.angleDelta().y() / 120.0
        step = int(self._owed)
        self._owed -= step
        if step:
            self.slider.setValue(self.slider.value() + step)
        ev.accept()


class VolumeSlider(QSlider):
    """The volume slider, handing its wheel to the strip by name."""

    def wheelEvent(self, ev) -> None:                     # noqa: N802 (Qt name)
        strip = self.parent()
        if isinstance(strip, VolumeStrip):
            strip.wheelEvent(ev)
        else:
            super().wheelEvent(ev)


TAP_LABELS = {"all": "Lines and ad-libs", "lead": "Lines only",
              "bg": "Ad-libs only"}


def _shrinkable(label: QLabel, most: int) -> None:
    """Let a label give up its width when the window is narrow."""
    label.setMinimumWidth(0)
    label.setMaximumWidth(most)
    label.setSizePolicy(QSizePolicy.Policy.Ignored,
                        QSizePolicy.Policy.Preferred)


class Clock(QLabel):
    """The transport's time, which changes thirty times a second while the
    song plays. A QLabel's setText asks its layout to measure again on every
    change; here that was the toolbar's Wrap packed twelve times over, ~360
    packings a second. The text Qt knows stays a widest-case template, so
    the label's size never changes, and the time is drawn over its style
    sheet's box by paintEvent: a new time is a repaint of the clock only.

    The template is the time with every digit a 0 -- the font is mono, so it
    is exactly as wide -- and changes, with one measuring, only when the time
    gains or loses a digit (past 10:00)."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(self._shape(text), parent)
        self._shown = text

    @staticmethod
    def _shape(text: str) -> str:
        return "".join("0" if c.isdigit() else c for c in text)

    def text(self) -> str:                               # noqa: D102
        return self._shown

    def setText(self, text: str) -> None:                # noqa: N802 (Qt name)
        if text == self._shown:
            return
        self._shown = text
        shape = self._shape(text)
        if shape != super().text():
            super().setText(shape)          # a new width: measured once
        self.update()

    def paintEvent(self, _ev) -> None:                    # noqa: N802 (Qt name)
        p = QPainter(self)
        # The style sheet's background, border and radius: QLabel's own way.
        self.drawFrame(p)
        self.style().drawItemText(p, self.contentsRect(), int(self.alignment()),
                                  self.palette(), self.isEnabled(), self._shown,
                                  QPalette.ColorRole.WindowText)
        p.end()


class Caption(QLabel):
    """A one-line label that asks for its width but is cut with an ellipsis
    rather than widening the window."""

    def __init__(self, text: str = "", parent=None, floor: int = 0) -> None:
        super().__init__(parent)
        self._full, self._tip = "", ""
        self._floor = floor or T.px(24)
        self.setText(text)

    def text(self) -> str:                               # noqa: D102
        return self._full

    def setText(self, text) -> None:                     # noqa: N802 (Qt name)
        """Nothing at all for the same text: the offset is set thirty times a
        second, and a relayout of the window with every one is a stutter."""
        text = str(text or "")
        if text == self._full and QLabel.text(self):
            return
        self._full = text
        self._fit()
        self.updateGeometry()

    def _fit(self) -> None:
        fm = self.fontMetrics()
        room = self.contentsRect().width()
        shown = self._full
        if room > 0 and fm.horizontalAdvance(shown) > room:
            shown = fm.elidedText(shown, Qt.TextElideMode.ElideRight, room)
        QLabel.setText(self, shown)
        cut = shown != self._full
        QLabel.setToolTip(self, "\n\n".join(x for x in (
            self._full if cut else "", self._tip) if x))

    def sizeHint(self):                                  # noqa: N802 (Qt name)
        got = super().sizeHint()
        fm = self.fontMetrics()
        got.setWidth(got.width() + fm.horizontalAdvance(self._full)
                     - fm.horizontalAdvance(QLabel.text(self)))
        return got

    def minimumSizeHint(self):                           # noqa: N802 (Qt name)
        """Measured on the whole text, never on what is showing: that is
        shorter whenever the label is squeezed, and a floor that moves with
        the squeezing moves the window."""
        got = super().minimumSizeHint()
        whole = self.sizeHint().width()
        got.setWidth(min(whole, self._floor))
        return got

    def setToolTip(self, tip: str) -> None:              # noqa: N802 (Qt name)
        """The caller's own tip, shown whenever the text is not cut short."""
        self._tip = str(tip or "")
        self._fit()

    def resizeEvent(self, ev) -> None:                   # noqa: N802 (Qt name)
        super().resizeEvent(ev)
        self._fit()

    def changeEvent(self, ev) -> None:                   # noqa: N802 (Qt name)
        super().changeEvent(ev)
        if ev.type() in (ev.Type.FontChange, ev.Type.StyleChange):
            self._fit()


def _flog(event: str, **kw) -> None:
    """TEMPORARY: the editor's half of lyrics_gui.follow_log."""
    try:
        import lyrics_gui as L
        L.follow_log("editor", event, **kw)
    except Exception:                                   # noqa: BLE001
        pass


def _watch_for_crashes(win: "Editor") -> None:
    """Started by supervise.py's parent: tell it what is open, and after a crash
    open it again -- the last autosave (30s at most) when it had unsaved work."""
    import os
    import supervise as SV
    import lyrics_gui as L
    if not SV.supervised():
        return

    def tell() -> None:
        SV.up(log=str(L.LOG_FILE[0]) if L.LOG_FILE else None,
              lyric=str(win.path) if win.path else "",
              audio=str(getattr(win.player, "path", "") or "") if win.player.kind == "local" else "",
              dirty=bool(win.dirty and win.doc.lines))

    tell()
    win._crash_watch = QTimer(win, interval=2000, timeout=tell)
    win._crash_watch.start()
    note = SV.recovered()
    if not note:
        return

    def back() -> None:
        audio, lyric = note.get("audio") or "", note.get("lyric") or ""
        if audio and os.path.exists(audio):
            win.open_audio(audio)
        if note.get("dirty"):
            started = float(note.get("started") or 0)
            kept = next((e for e in backups.entries()
                         if e["why"] == "working" and e["when"] >= started), None)
            doc = read_lyric(str(kept["path"]))[0] if kept else None
            if doc is not None:
                win.take_doc(doc, "the editor closed unexpectedly — your last autosave is back",
                             False, path=lyric if lyric and os.path.exists(lyric) else "", cut=False)
                win.dirty = True                 # not saved to the file yet
                return
        if lyric and os.path.exists(lyric):
            win.open_lyric(lyric)
        win.say("the editor closed unexpectedly and was restarted")

    QTimer.singleShot(500, back)


def _hrule() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.Shape.HLine)
    f.setStyleSheet("color:#2c2f39;")
    return f


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("open", nargs="?", default="", help="a lyric file to open")
    ap.add_argument("--audio", default="", help="the song to time against")
    ap.add_argument("--source", default="spotify", choices=["spotify", "local"])
    ap.add_argument("--port", type=int, default=9222,
                    help="Spotify's debug port, as the player uses it")
    ap.add_argument("--title", default="", help="the song's title, where the lyric does not say")
    ap.add_argument("--artist", default="", help="the song's artist, where the lyric does not say")
    ap.add_argument("--fetch", action="store_true", help="find the song's audio and open it")
    args = ap.parse_args(argv)
    import lyrics_gui as L
    L.install_excepthook()
    import gpu_canvas as GC
    GC.no_vsync_wait()
    import os                   # its own name on its sound (PipeWire), not the player's it may inherit
    os.environ["PIPEWIRE_PROPS"] = ('{ application.name = "Mild Lyrics TTML Editor" application.icon_name = '
                                    f'"multimedia-player" application.process.binary = "ttml-editor" '
                                    f'application.process.id = "{os.getpid()}" }}')
    app = QApplication(sys.argv[:1] + GC.platform_args())
    GC.settle_fonts(app)
    app.setApplicationName("Mild Lyrics TTML Editor")
    app.setDesktopFileName("ttml-editor")   # Wayland app_id: ttml-editor.desktop's name and icon in the task manager
    win = Editor(args)
    win.show()
    _watch_for_crashes(win)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
