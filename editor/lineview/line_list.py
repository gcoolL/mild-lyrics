"""LineList: the song as rows of words, put together from the files beside this one."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import QAbstractScrollArea, QLineEdit

from .. import model as M
from ..widgets import gpu as GPU, theme as T
from .alike import Alike
from .common import Head, LYRIC_PX, Row
from .cursor import Cursor
from .dragging import Dragging
from .laying import Laying
from .looking import Looking
from .menus import Menus
from .painting import Painting
from .pointer import Pointer
from .readings import Readings
from .sweeping import Sweeping
from .typing import Typing


class LineList(
        Looking, Laying, Painting, Readings, Dragging, Sweeping, Pointer, Typing, Menus, Alike, Cursor,
        QAbstractScrollArea):
    """The document, laid out and clickable."""
    will_edit = pyqtSignal()

    edited = pyqtSignal(str)

    cursor_changed = pyqtSignal(int, int, int)

    word_changed = pyqtSignal(int, int, int)

    selection_changed = pyqtSignal()

    seek_to = pyqtSignal(float)

    armed = pyqtSignal(int, int)

    roman_edited = pyqtSignal(int, int, int, str)

    said = pyqtSignal(str)

    # Asked when a word is typed: kwargs for ops.syllabify, or None for "off".
    auto_split = None

    # The split settings (method, lang, unit), for cutting one piece.
    split_args = None

    # ask_ways(words, lang=None) -> bool: which of several right ways (app).
    ask_ways = None

    # (line, voice) while a word is being typed onto the end of a row: it is
    # not in the document until it is written.
    _adding = None

    # The region a CPU repaint is for, while paintEvent runs -- see _clip_of.
    _paint_region = None

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        # First, so everything below that sets the viewport up sets this one
        # up: its repaints go to the GPU canvas over it -- see gpu.
        self.setViewport(GPU.GlViewport())

        vp = self.viewport()
        vp.gl_canvas = GPU.lay_over(vp, paint=self.paint_onto, owner=vp,
                                    partial=True)
        self.doc: M.Doc = M.Doc()
        self.mode = "edit"
        self.pos = 0.0
        self.follow = True
        self.cursor = (0, 0, 0)
        self.tap_mode = "all"
        self.selection: set = set()
        # Let go (Esc, or a click below the last line): nothing selected, the
        # cursor only an outline and, in a session, holding no line -- until
        # the next click or move.
        self.loose = False
        # Multiplayer: (line) -> somebody else's, for next_to_time.
        self.theirs = None
        # Rows the find bar matches, as (line, voice); `found` is the one
        # it is on. Drawn, never saved.
        self.finds: set = set()
        self.found: tuple | None = None
        self._anchor: tuple = (0, 0)
        self.word_sel: set = set()
        self._word_anchor: tuple | None = None
        self.rows: list[Row] = []
        self._row_at: dict = {}         # (line, voice) -> its row, from _layout
        self._shape_params: tuple | None = None     # what _shapes was laid out with
        self._shapes: dict = {}         # what a row says -> its layout at y = 0
        self._stamp_of: tuple | None = None         # see _doc_stamp
        self._follow_of: list | None = None         # see _row_playing
        self.heads: list[Head] = []     # song_parts.heads, laid out
        # line -> (group, first line of its run, last line), from _layout.
        self.runs: dict = {}
        # The lines of those runs grouped by their syllables, not their words.
        self.by_syl: set = set()
        # Waiting for a click on the lines these are sung like (pick_alike).
        self.picking: list | None = None
        self._pick_ok: set = set()
        self._pick_at: int | None = None
        self._pick_fit: bool | None = None
        self._pick_mates: set = set()
        self._key = None

        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.viewport().setBackgroundRole(self.backgroundRole())
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.verticalScrollBar().valueChanged.connect(
            lambda _v: self.viewport().update())
        self.setFont(T.font(LYRIC_PX, 500))

        self.m = self._metrics()
        self.editor: QLineEdit | None = None
        self._edit_at: tuple | None = None      # (line, voice, syllable) in the box
        self._edit_wide = False                 # the box holds a whole line
        self._drag: dict | None = None
        self.next_row: tuple | None = None
        # Multiplayer (collab_ui): lines held, line -> (colour, claimed,
        # yours) -- other people's, and your own claims -- where their
        # cursors are, (line, voice) -> (syl, colour), and who last timed
        # each line, line -> (colour, name).
        self.held: dict = {}
        self.held_at: dict = {}
        self.flashed: dict = {}     # (line, voice) -> syllable ringed amber
        self.synced: dict = {}
        # ...and notes: line -> (how many, the text shown on hover), the
        # pill each was drawn in, and more items for the line menu.
        self.noted: dict = {}
        self._note_at: dict = {}
        # What a click on a note pill opens: (line) -> None, set by the
        # multiplayer controller. The pill's own text is only a count.
        self.on_note = None
        self.menu_extra = None
        self._lit_row: tuple | None = None
        self._lit_at = -1
        self._lit_set: set = set()
        self.roman_show = False
        self.roman_detail = "per syllable"
        self.reditor: QLineEdit | None = None
        self._redit_at: tuple | None = None
        self._rom_h = 0.0

    @property
    def tap_adlibs(self) -> bool:
        """The old two-way switch, in terms of the three-way one."""
        return self.tap_mode != self.TAP_LEAD

    @tap_adlibs.setter
    def tap_adlibs(self, on) -> None:
        self.tap_mode = self.TAP_ALL if on else self.TAP_LEAD
