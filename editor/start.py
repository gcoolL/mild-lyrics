"""Where a session begins: getting the words in. Hands back a Doc and a
sentence about where it came from; the fetching is in sources.py."""

from __future__ import annotations

import pathlib

from PyQt6 import sip
from PyQt6.QtCore import QSignalBlocker, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
    QFrame, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from . import model as M, sources
from .widgets import dashes, theme as T

LYRIC = "Lyrics (*.ttml *.xml *.lrc *.txt);;All files (*)"


def _reason(err: str) -> str:
    """A worker's error as a status-line sentence: a RuntimeError's message
    alone, anything else labelled with its class."""
    got = str(err or "").strip()

    return got[len("RuntimeError: "):] if got.startswith("RuntimeError: ") else got


class GeniusPick(QDialog):
    """Which Genius song this is, when the search is not sure."""

    def __init__(self, hits: list[dict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Which song?")
        self.resize(520, 320)

        box = QVBoxLayout(self)
        self.list = QListWidget()

        for h in hits:
            it = QListWidgetItem(h["title"] or h["artist"])

            it.setData(Qt.ItemDataRole.UserRole, h)
            self.list.addItem(it)

        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        box.addWidget(self.list)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)

        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        box.addWidget(btn)

    def chosen(self) -> dict | None:
        it = self.list.currentItem()

        return it.data(Qt.ItemDataRole.UserRole) if it else None


class GeniusRomanFind(QDialog):
    """Which Genius romanisation to read: the automatic pick, a search here, or
    a pasted link. `choice()` gives ("auto", None), ("link", url) or ("hit",
    hit)."""

    def __init__(self, owner, query: str, token: str, parent=None) -> None:
        super().__init__(parent or owner)

        from words import genius_roman as GR

        self.GR, self.owner, self.token = GR, owner, token

        self.setWindowTitle("Romanisation from Genius")
        self.resize(620, 420)

        box = QVBoxLayout(self)
        row = QHBoxLayout()
        self.query = QLineEdit(query)

        self.query.setPlaceholderText("Search Genius, or paste a genius.com link")
        self.query.returnPressed.connect(self._enter)

        go = QPushButton("Search")

        go.setAutoDefault(False)
        go.clicked.connect(self._search)
        row.addWidget(self.query, 1)
        row.addWidget(go)
        box.addLayout(row)

        self.list = QListWidget()

        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        box.addWidget(self.list, 1)

        self.note = QLabel("")

        self.note.setWordWrap(True)
        box.addWidget(self.note)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)

        btn.button(QDialogButtonBox.StandardButton.Ok).setText("Use")
        btn.button(QDialogButtonBox.StandardButton.Ok).setAutoDefault(False)
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        box.addWidget(btn)
        self._fill([])

    def _fill(self, hits: list) -> None:
        self.list.clear()

        auto = QListWidgetItem("Best match, found automatically")

        auto.setData(Qt.ItemDataRole.UserRole, ("auto", None))
        self.list.addItem(auto)
        for h in hits:
            name = h.get("full_title") or h.get("title") or str(h.get("id"))
            tag = "   (romanised)" if self.GR.is_romanisation(h) else ""
            it = QListWidgetItem(name + tag)

            it.setData(Qt.ItemDataRole.UserRole, ("hit", h))
            self.list.addItem(it)

        self.list.setCurrentRow(1 if hits else 0)

    def _enter(self) -> None:
        if self.GR.is_link(self.query.text()):
            self.accept()
        else:
            self._search()

    def _search(self) -> None:
        q = self.query.text().strip()

        if not q or self.GR.is_link(q):
            return

        self.note.setText("searching Genius…")

        def job(_say):
            return [h for h in self.GR.search(self.token, q, "")
                    if self.GR.is_song(h)]

        def got(hits, err):
            if sip.isdeleted(self):
                return                  # closed before Genius answered

            if err:
                self.note.setText(f"could not ask Genius — {_reason(err)}")
                return

            self._fill(hits or [])
            self.note.setText(f"{len(hits or [])} result(s) — romanised "
                              f"pages first" if hits else "Genius found nothing")

        if not self.owner.run(job, got, lane="lyrics"):
            self.note.setText("still busy with the last lookup")

    def choice(self) -> tuple:
        if self.GR.is_link(self.query.text()):
            return ("link", self.query.text().strip())

        it = self.list.currentItem()

        return it.data(Qt.ItemDataRole.UserRole) if it else ("auto", None)


def _clock(sec: float) -> str:
    sec = int(round(sec))

    return f"{sec // 60}:{sec % 60:02d}"


class AudioPick(QDialog):
    """Which recording to time against, out of everything the search found.
    Each row gives its length next to the one being matched (`against` says
    whose), which is what tells a radio edit or a live take from the record."""

    def __init__(self, hits: list[dict], length: float = 0.0,
                 against: str = "Spotify", kept: str = "",
                 parent=None, gated: int = 0, ends: float = 0.0) -> None:
        super().__init__(parent)
        self.setWindowTitle("Which recording?")
        self.resize(760, 420)

        box = QVBoxLayout(self)

        if length:
            head = QLabel(f"{against}: {_clock(length)}")
        else:
            head = QLabel("This song's length isn't known, so check these "
                          "yourself." + (f" The lyric's last word ends at "
                                         f"{_clock(ends)}." if ends else ""))

            head.setWordWrap(True)

        head.setProperty("hint", "1")
        box.addWidget(head)
        if gated:
            left = QLabel(f"Left out: {gated} SoundCloud "
                          f"upload{'' if gated == 1 else 's'} that "
                          f"{'is' if gated == 1 else 'are'} Go+ only, which "
                          f"cannot be downloaded.")

            left.setProperty("hint", "1")
            box.addWidget(left)

        self.list = QListWidget()

        if kept:
            it = QListWidgetItem(f"the copy kept from last time — "
                                 f"{pathlib.Path(kept).name}")

            it.setData(Qt.ItemDataRole.UserRole, {"kept": kept})
            self.list.addItem(it)

        for h in hits:
            place = "YouTube" if h.get("where") == "ytsearch" else "SoundCloud"
            dur = float(h.get("dur") or 0)
            # YouTube gives whole seconds: under a second off is the same cut.
            off = dur - length
            off = int(off) if dur.is_integer() else round(off)
            gap = (f"  ({'+' if off >= 0 else '-'}{abs(off)}s vs {against})"
                   if length and dur else "")
            who = h.get("uploader") or "?"
            tags = [t for t, on in (("streaming release", h.get("topic")),
                                    ("artist's own", h.get("mine")),
                                    ("other version", h.get("alt")),
                                    ("length off", not h.get("fits", True)))
                    if on]
            text = (f"{_clock(dur) if dur else '?:??'}{gap}   "
                    f"{h.get('title') or h.get('url')}  —  {who} · {place}"
                    + (f"   [{', '.join(tags)}]" if tags else ""))
            it = QListWidgetItem(text)

            it.setToolTip(h.get("url") or "")
            it.setData(Qt.ItemDataRole.UserRole, h)
            self.list.addItem(it)

        self.list.setCurrentRow(0)
        self.list.itemDoubleClicked.connect(lambda _i: self.accept())
        box.addWidget(self.list)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)

        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        box.addWidget(btn)

    def chosen(self) -> dict | None:
        it = self.list.currentItem()

        return it.data(Qt.ItemDataRole.UserRole) if it else None


class _Name(QLabel):
    """One line that gives way to what is beside it: cut short with an ellipsis where the room
    is less than its text, which is then its tooltip."""

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setIndent(0)           # a framed label's own indent is not in contentsRect

        self._whole = ""

        self.setText(text)

    def setText(self, text: str) -> None:
        self._whole = str(text)

        self._fit()
        self.updateGeometry()

    def _fit(self) -> None:
        shown = self.fontMetrics().elidedText(self._whole, Qt.TextElideMode.ElideRight,
                                              self.contentsRect().width())

        if shown != self.text():
            super().setText(shown)

        self.setToolTip(self._whole if shown != self._whole else "")

    def sizeHint(self) -> QSize:
        fm, got = self.fontMetrics(), super().sizeHint()

        return QSize(got.width() + fm.horizontalAdvance(self._whole)
                     - fm.horizontalAdvance(self.text()) + 1, got.height())

    def minimumSizeHint(self) -> QSize:
        got = self.sizeHint()

        return QSize(min(T.px(70), got.width()), got.height())

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self._fit()


class StartPage(QWidget):
    """The landing screen, and the import window -- the same widget both times."""

    loaded = pyqtSignal(object, str, bool, str)

    def __init__(self, owner, standalone: bool = False, parent=None) -> None:
        super().__init__(parent)

        self.owner = owner
        self.standalone = standalone
        self.song_id: int | None = None

        self._build()

    def relook(self) -> None:
        """Rebuild in the interface that is on, keeping what was typed."""
        keep = (self.f_title.text(), self.f_artist.text(),
                self.text.toPlainText())
        lay = self.layout()

        if lay is not None:
            while lay.count():
                it = lay.takeAt(0)

                if it.widget() is not None:
                    it.widget().setParent(None)

            QWidget().setLayout(lay)

        self._build()
        self.f_title.setText(keep[0])
        self.f_artist.setText(keep[1])
        self.text.setPlainText(keep[2])
        self.refresh_track()

    def _scrolled(self) -> QWidget:
        """The page's content in a scroll area, so its card does not hold the
        editor window at its own minimum size."""
        shell = QVBoxLayout(self)

        shell.setContentsMargins(0, 0, 0, 0)

        area = QScrollArea()

        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setStyleSheet("QScrollArea { background: transparent;"
                           " border: none; }")
        area.viewport().setAutoFillBackground(False)

        inner = QWidget()

        inner.setAutoFillBackground(False)
        area.setWidget(inner)
        shell.addWidget(area)
        return inner

    def _build(self) -> None:
        self.source_seg = None          # the new look's only; a relook deletes the old one

        if T.LOOK == "new":
            self._build_new()
            return

        outer = QHBoxLayout(self._scrolled())

        outer.setContentsMargins(0, 0, 0, 0)
        outer.addStretch(1)

        middle = QWidget()

        middle.setMaximumWidth(T.px(920))
        if not self.standalone:
            T.card(middle)

        outer.addWidget(middle, 6)
        outer.addStretch(1)

        box = QVBoxLayout(middle)

        box.setContentsMargins(24, 22, 24, 22)
        box.setSpacing(10)
        if not self.standalone:
            title = QLabel("Mild Lyrics TTML Editor")

            title.setFont(T.font(26, 600))
            title.setStyleSheet("background:transparent;")
            box.addWidget(title)

            sub = QLabel("Get the words in, then time them against the song.")

            sub.setProperty("hint", "1")
            box.addWidget(sub)
            box.addSpacing(10)

        row = QHBoxLayout()

        from .widgets.glass import scroll_past

        row.addWidget(QLabel("Timing against"))

        self.source_box = scroll_past(QComboBox())

        self.source_box.addItems(["Spotify", "Local file"])
        self.source_box.currentTextChanged.connect(
            lambda t: self.owner.set_source("local" if t == "Local file" else "spotify"))
        row.addWidget(self.source_box)

        self.audio_btn = QPushButton("Open audio…")

        self.audio_btn.clicked.connect(lambda: self.owner.open_audio(""))
        row.addWidget(self.audio_btn)

        self.fetch_btn = QPushButton("Fetch audio")

        self.fetch_btn.setToolTip("Download this song to time against.")
        self.fetch_btn.clicked.connect(self.fetch_audio)
        row.addWidget(self.fetch_btn)

        self.track = QLabel("—")

        self.track.setProperty("hint", "1")
        row.addWidget(self.track, 1)
        box.addLayout(row)
        box.addWidget(self._note())

        grid = QGridLayout()
        self.f_title, self.f_artist = QLineEdit(), QLineEdit()

        grid.addWidget(QLabel("Title"), 0, 0)
        grid.addWidget(self.f_title, 0, 1)
        grid.addWidget(QLabel("Artist"), 0, 2)
        grid.addWidget(self.f_artist, 0, 3)

        take = QPushButton("From the player")

        take.setToolTip("")
        take.clicked.connect(self.from_player)
        grid.addWidget(take, 0, 4)
        box.addLayout(grid)

        row = QHBoxLayout()

        for label, fn, tip in (
                ("From Genius", self.fetch_genius, ""),
                ("From Mild Lyrics", self.fetch_chain,
                 "What Mild Lyrics is showing, or what its sources find."),
                ("Open a file…", self.open_file, "TTML, LRC or plain text."),
        ):
            b = QPushButton(label)

            b.setToolTip(tip)
            b.setMinimumHeight(T.px(44))
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(fn)
            row.addWidget(b)
            if label == "From Mild Lyrics":
                pick = QPushButton("▾")

                pick.setToolTip("Ask one source by name instead.")
                pick.setMaximumWidth(T.px(34))
                pick.setMinimumHeight(T.px(44))
                pick.clicked.connect(self.source_menu)
                row.addWidget(pick)

        box.addLayout(row)

        hint = QLabel("…or paste the words below.   "
                      "<b>&gt;</b> = duet voice   ·   <b>(brackets)</b> = "
                      "backing vocals   ·   <b>[Verse]</b> = song part")

        hint.setProperty("hint", "1")
        box.addWidget(hint)

        self.text = dashes.watch(QPlainTextEdit())

        self.text.setFont(QFont("monospace", 11))
        self.text.setMinimumHeight(T.px(180))
        box.addWidget(self.text, 1)

        row = QHBoxLayout()

        self._multiplayer(row)
        row.addStretch(1)
        if self.standalone:
            add = QPushButton("Add to the end")

            add.setToolTip("Keep what is open and put these lines after it.")
            add.clicked.connect(lambda: self.take_text(append=True))
            row.addWidget(add)

            go = QPushButton("Replace the lyric")
        else:
            go = QPushButton("Start editing  →")

        go.setMinimumHeight(T.px(38))
        go.setProperty("primary", "1")
        go.setCursor(Qt.CursorShape.PointingHandCursor)
        go.setDefault(True)
        go.clicked.connect(lambda: self.take_text(append=False))
        row.addWidget(go)
        box.addLayout(row)

    def _build_new(self) -> None:
        """The start page in the new interface: two steps, the song and then
        its words, each saying what the choices on it do."""
        from .widgets import glass as G

        outer = QHBoxLayout(self._scrolled())

        outer.setContentsMargins(T.px(24), T.px(24), T.px(24), T.px(24))

        card = G.glass()

        card.setMaximumWidth(T.px(980))
        if self.standalone:
            outer.addWidget(card)       # the import window: its whole width
        else:
            outer.addStretch(1)
            outer.addWidget(card, 8)
            outer.addStretch(1)

        box = QVBoxLayout(card)

        box.setContentsMargins(T.px(36), T.px(30), T.px(36), T.px(28))
        box.setSpacing(T.px(12))
        # 720 wide at least. Not the card's setMinimumWidth: that stands in place of what its rows
        # need, and in a narrow window cut the buttons' words ("ocal fil").
        box.addStrut(T.px(720) - 2 * T.px(36))

        def caps(text):
            lab = QLabel(text.upper())

            lab.setStyleSheet(f"font-size:{T.px(13)}px; font-weight:800;"
                              " letter-spacing:1px; color:rgba(234,234,234,150);"
                              f" padding-top:{T.px(8)}px;")
            return lab

        def note(text):
            lab = QLabel(text)

            lab.setWordWrap(True)
            lab.setStyleSheet(f"font-size:{T.px(13.5)}px; font-weight:500;"
                              " color:rgba(234,234,234,150);")
            return lab

        if not self.standalone:
            title = QLabel("Mild Lyrics TTML Editor")

            title.setStyleSheet(f"font-size:{T.px(30)}px; font-weight:800;")
            box.addWidget(title)


        box.addWidget(caps("1 · The song"))

        grid = QGridLayout()

        grid.setHorizontalSpacing(T.px(12))
        grid.setVerticalSpacing(T.px(6))

        self.f_title, self.f_artist = QLineEdit(), QLineEdit()

        self.f_title.setPlaceholderText("Title")
        self.f_artist.setPlaceholderText("Artist")
        grid.addWidget(self.f_title, 0, 0)
        grid.addWidget(self.f_artist, 0, 1)

        take = QPushButton("From the player")

        take.setProperty("quiet", "1")
        take.clicked.connect(self.from_player)
        grid.addWidget(take, 0, 2)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        box.addLayout(grid)

        row = QHBoxLayout()

        row.setSpacing(T.px(12))

        lab = QLabel("Timing against")

        lab.setStyleSheet(f"font-size:{T.px(14)}px; font-weight:600;"
                          " color:rgba(234,234,234,166);")
        row.addWidget(lab)

        self.source_box = QComboBox()

        self.source_box.addItems(["Spotify", "Local file"])
        self.source_box.currentTextChanged.connect(
            lambda t: self.owner.set_source("spotify" if t == "Spotify" else "local"))
        self.source_box.hide()

        self.source_seg = G.Segmented(["Spotify", "Local file"], "Spotify")

        self.source_seg.picked.connect(self.source_box.setCurrentText)
        self.source_box.currentTextChanged.connect(self.source_seg.set_value)
        row.addWidget(self.source_seg)

        self.audio_btn = QPushButton("Open audio…")

        self.audio_btn.clicked.connect(lambda: self.owner.open_audio(""))
        row.addWidget(self.audio_btn)

        self.fetch_btn = QPushButton("Fetch audio")

        self.fetch_btn.setToolTip("Download this song to time against.")
        self.fetch_btn.clicked.connect(self.fetch_audio)
        row.addWidget(self.fetch_btn)
        row.addStretch(1)

        self.track = _Name("—")

        self.track.setStyleSheet(
            f"padding:{T.px(5)}px {T.px(12)}px; border-radius:{T.px(13)}px;"
            " border:1px solid rgba(234,234,234,41);"
            f" font-size:{T.px(13.5)}px; font-weight:600;"
            " color:rgba(234,234,234,191);")
        row.addWidget(self.track)
        box.addLayout(row)
        box.addWidget(self._note())

        box.addWidget(caps("2 · The words"))

        tiles = QHBoxLayout()

        tiles.setSpacing(T.px(12))
        for label, fn, tip in (
                ("From Genius", self.fetch_genius, "Genius lyrics."),
                ("From Mild Lyrics", self.fetch_chain,
                 "What Mild Lyrics is showing, or what its sources find."),
                ("Open a file…", self.open_file, "TTML, LRC or plain text."),
        ):
            tile = G.Tile(label, tip)

            tile.clicked.connect(fn)
            if label == "From Mild Lyrics":
                pick = QPushButton("One source ▾")

                pick.setProperty("ghost", "1")
                pick.setToolTip("Ask one source by name instead.")
                pick.clicked.connect(self.source_menu)
                tile.head.addWidget(pick)

            tiles.addWidget(tile, 1)

        box.addLayout(tiles)

        self.text = dashes.watch(QPlainTextEdit())

        self.text.setFont(T.font(15, 500))
        self.text.setPlaceholderText(
            "…or paste the words here.\n\n"
            "> = duet voice\n"
            "(brackets) = backing vocals\n"
            "[Verse] = song part")
        self.text.setMinimumHeight(T.px(170))
        box.addWidget(self.text, 1)

        row = QHBoxLayout()

        self._multiplayer(row)
        row.addStretch(1)
        if self.standalone:
            add = QPushButton("Add to the end")

            add.setToolTip("Keep what is open and put these lines after it.")
            add.clicked.connect(lambda: self.take_text(append=True))
            row.addWidget(add)

            go = QPushButton("Replace the lyric")
        else:
            go = QPushButton("Start editing  →")

        go.setProperty("primary", "1")
        go.setCursor(Qt.CursorShape.PointingHandCursor)
        go.setDefault(True)
        go.clicked.connect(lambda: self.take_text(append=False))
        row.addWidget(go)
        box.addLayout(row)

    def _multiplayer(self, row) -> None:
        """Host or join a session from here too: a joiner has no lyric of
        their own to open first, so the File menu was one screen too far."""
        if self.standalone or not hasattr(self.owner, "collab"):
            return

        b = QPushButton("Multiplayer…")

        b.setToolTip("Edit this lyric with someone else.")
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.clicked.connect(self.owner.collab.open)
        row.addWidget(b)

    def _note(self) -> QLabel:
        """The page's own status line: the editor's is on the editing page,
        out of sight while this one shows."""
        self.note = QLabel("")

        self.note.setProperty("hint", "1")
        self.note.setWordWrap(True)
        self.note.hide()
        return self.note

    # ----------------------------------------------------------------- audio
    def fetch_audio(self) -> None:
        """Find the song these words belong to, from the title and artist
        boxes, so it can be fetched before the words."""
        meta = self.meta()

        if not meta["title"]:
            self.owner.say("type a title first, or take one from the player")
            return

        # The boxes win over the lyric's own names: they are what is on
        # screen. Except a box that only repeats a LOCAL player, whose
        # "title" is the open file's name.
        player = self.owner.player
        ask = {k: box.text().strip() for k, box, said in
               (("title", self.f_title, player.title()),
                ("artist", self.f_artist, player.artist()))
               if box.text().strip() and not (player.kind == "local"
                                              and box.text().strip() == said)}
        # A lyric with no names takes these -- but never a file name.
        named = meta if player.kind != "local" else ask

        if named.get("title"):
            self.owner.doc.meta.setdefault("Title", named["title"])

        if named.get("artist"):
            self.owner.doc.meta.setdefault("Artist", named["artist"])

        self.fetch_btn.setEnabled(False)
        self.owner.fetch_audio(then=lambda _p: self._fetched(), ask=ask)

    def _fetched(self) -> None:
        if sip.isdeleted(self):
            return                      # the import window, closed meanwhile

        self.fetch_btn.setEnabled(True)
        self.refresh_track()

    # ------------------------------------------------------------------ meta
    def from_player(self) -> None:
        self.f_title.setText(self.owner.player.title())
        self.f_artist.setText(self.owner.player.artist())

        self._filled = (self.f_title.text(), self.f_artist.text())

    def _follows_player(self) -> bool:
        """Whether the boxes hold only what the player last put there. Then
        they go on following it: left, they name the song before this one,
        and the next lyric opened from here is stamped with that name."""
        boxes = (self.f_title.text().strip(), self.f_artist.text().strip())

        return boxes == ("", "") or boxes == tuple(
            x.strip() for x in getattr(self, "_filled", ("", "")))

    def refresh_track(self) -> None:
        """Show what is playing, and which source it is coming from. The combo
        is set with its signal blocked: this reports the source, and letting
        it fire would tear the live player down and make another."""
        name = " — ".join(x for x in (self.owner.player.artist(),
                                      self.owner.player.title()) if x)

        self.track.setText(name or "nothing playing")

        # The first choice is whatever is playing, and named after it: Spotify, or Mild Lyrics.
        local = self.owner.player.kind == "local"
        where = getattr(self.owner.player, "where", lambda: "Spotify")()

        with QSignalBlocker(self.source_box):
            if self.source_seg is None:
                self.source_box.setItemText(0, where)

            self.source_box.setCurrentIndex(1 if local else 0)

        # The new look's buttons listen to the combo, blocked just now: told here.
        if self.source_seg is not None:
            self.source_seg.buttons["Spotify"].setText(where)
            self.source_seg.set_value("Local file" if local else "Spotify")

        self.fetch_btn.setEnabled(True)
        if self.owner.player.title() and self._follows_player():
            self.from_player()

    def meta(self) -> dict:
        """The song the boxes name, else the player's. Its length and Spotify
        id are the player's, and only while the player is on that very song."""
        player = self.owner.player
        title = self.f_title.text().strip() or player.title()
        artist = self.f_artist.text().strip() or player.artist()
        here = self.owner.plays(title, artist)

        return {"title": title, "artist": artist,
                "length": player.duration() if here else 0.0,
                "tid": player.track_id() if here else ""}

    # --------------------------------------------------------------- sources
    def take_text(self, append: bool) -> None:
        raw = self.text.toPlainText().strip()
        doc = M.from_text(raw) if raw else M.Doc()

        self._hand(doc, f"{len(doc.lines)} lines typed in"
                   if doc.lines else "an empty lyric", append)

    def open_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open lyric", "", LYRIC)

        if not path:
            return

        doc, said = read_lyric(path)

        if doc is None:
            self.owner.say(said)
            return

        self._hand(doc, said, False, path)

    def fetch_genius(self) -> None:
        from viewer.config import CONFIG, load_token

        token = load_token()

        if not token:
            self.owner.say(f"no Genius access token — put one in the player's "
                           f"settings, which are {CONFIG}")
            return

        meta = self.meta()

        if not meta["title"]:
            self.owner.say("name the song first")
            return

        def job(say):
            say("searching Genius…")
            return sources.genius_hits(token, meta["title"], meta["artist"])

        def got(hits, err):
            if err:
                self.owner.say(f"could not ask Genius — {_reason(err)}")
                return

            if not hits:
                self.owner.say("Genius has nothing for that")
                return

            pick = hits[0]

            if len(hits) > 1:
                dlg = GeniusPick(hits, self)

                dlg.finished.connect(dlg.deleteLater)
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    return

                pick = dlg.chosen() or hits[0]

            self.song_id = pick["id"]
            self.owner.song_id = pick["id"]

            def job2(say):
                say("reading the lyrics…")
                return sources.genius_doc(token, pick["id"])

            def got2(doc, err2):
                if err2 and sources.GR.CHALLENGE in str(err2):
                    # Cloudflare stops anything but a browser; the user's own
                    # browser opens the page and the words come back pasted.
                    from PyQt6.QtCore import QUrl
                    from PyQt6.QtGui import QDesktopServices

                    url = pick.get("url") or f"https://genius.com/songs/{pick['id']}"

                    QDesktopServices.openUrl(QUrl(url))
                    self.text.setFocus()
                    self.owner.say("Genius wants a browser check — opened the "
                                   "song in your browser; paste its lyrics below")
                    return

                if err2:
                    self.owner.say(f"could not read that page — "
                                   f"{_reason(err2)}")
                    return

                if doc is None:
                    self.owner.say("that page has no lyrics on it yet")
                    return

                self._hand(doc, f"{len(doc.lines)} lines from Genius", False)

            self._run(job2, got2)

        self._run(job, got)

    def source_menu(self) -> None:
        from PyQt6.QtWidgets import QMenu

        order, on = sources.player_sources()
        menu = QMenu(self)
        live = menu.addAction("what the player is showing now")

        live.setEnabled(self.owner.link.alive())
        live.triggered.connect(lambda _c=False: self.fetch_from_player())
        menu.addSeparator()
        for name in [n for n in sources.with_doors(order)
                     if n in sources.providers()]:
            src = "bini" if name in sources.DOORS else name
            act = menu.addAction(name + ("" if src in on else "   (off in the "
                                                             "player)"))

            act.triggered.connect(lambda _c=False, n=name: self.fetch_chain(n))

        at = self.sender()

        menu.exec(at.mapToGlobal(at.rect().bottomLeft())
                  if isinstance(at, QPushButton)
                  else self.mapToGlobal(self.rect().center()))
        menu.deleteLater()

    def fetch_from_player(self, fall_back: bool = False, own: bool = True) -> None:
        """Ask the running player for this song's own document (`source_doc`,
        falling back to `doc` on older players); reaches local alignments."""
        link = self.owner.link

        if not link.alive():
            if fall_back:
                self.fetch_chain(force_chain=True)
            else:
                self.owner.say("no player to ask — is Mild Lyrics running?")

            return

        self._asked = getattr(self, "_asked", 0) + 1
        token = self._asked

        def finish():
            """Stop listening. Any later answer to this question is stale."""
            self._asked += 1
            try:
                link.doc.disconnect(answered)
            except Exception:
                pass

        def give_up(why: str):
            self.owner.say(why + (" — asking the sources instead"
                                  if fall_back else ""))
            if fall_back:
                self.fetch_chain(force_chain=True)

        def answered(got: dict):
            if token != self._asked:
                return

            if sip.isdeleted(self):
                finish()                # the import window, closed meanwhile
                return

            why = str(got.get("why") or "")

            if got.get("ok") is False:
                finish()
                if got.get("spicy") or got.get("community"):
                    self.owner.say("the player's lyrics came from Spicy "
                                   "Lyrics — asking Apple Music instead")
                    self.fetch_chain("bini")
                    return

                if own and "unknown command" in why:
                    self.fetch_from_player(fall_back=fall_back, own=False)
                    return

                give_up(f"the player could not: {why or 'refused'}")
                return

            if got.get("live"):
                finish()
                give_up("the player is showing this editor's own document")
                return

            doc = M.from_ttml(str(got.get("ttml") or ""))

            if doc is None or not doc.lines:
                finish()
                give_up("the player could not hand its lyrics over")
                return

            finish()

            where = str(got.get("source") or "the player")

            self._hand(doc, f"{len(doc.lines)} lines from {where} — what the "
                            f"player has for this song", False)

        def gave_up():
            if token != self._asked:
                return

            finish()
            if sip.isdeleted(self):
                return

            give_up("the player did not answer")

        link.doc.connect(answered)
        QTimer.singleShot(1200, gave_up)
        link.ask_doc(own=own)

    def fetch_chain(self, only: str = "", force_chain: bool = False) -> None:
        from viewer.defaults import unreached

        if not only and not force_chain and self.owner.link.alive():
            self.fetch_from_player(fall_back=True)
            return

        meta = self.meta()
        tid = meta.pop("tid")

        trouble = []

        def job(say):
            say(f"asking {only}…" if only
                else "asking the sources the player is set to…")
            if not meta["length"]:
                meta["length"] = sources.song_length(meta["title"], meta["artist"])[0]

            return sources.chain_doc(tid, meta, only=only, note=trouble.extend)

        def got(res, err):
            missed = unreached(trouble)
            missed = f" — could not reach {missed}" if missed else ""

            if err:
                self.owner.say(f"the lookup failed — {_reason(err)}")
                return

            if not res or res[0] is None:
                asked = only or "the sources the player is set to"

                self.owner.say(f"{asked} had nothing for "
                               f"“{meta['artist']} — {meta['title']}”".strip()
                               + missed)
                return

            doc, name = res

            self._hand(doc, f"{len(doc.lines)} lines from "
                            f"{name or only or 'the chain'} "
                            f"({sources.quality(doc)}-timed){missed}", False)

        self._run(job, got)

    def _run(self, job, done) -> None:
        """An errand for this page. Its answer is dropped where the import
        window was closed meanwhile, and this page went with it."""
        self.owner.run(job, lambda res, err: None if sip.isdeleted(self)
                       else done(res, err), lane="lyrics")

    def _hand(self, doc, said: str, append: bool, path: str = "") -> None:
        for key, w in (("Title", self.f_title), ("Artist", self.f_artist)):
            if w.text().strip():
                doc.meta.setdefault(key, w.text().strip())

        self.loaded.emit(doc, said, append, path)


def read_lyric(path: str):
    """A file from disk as a document, or (None, why not)."""
    from words import lyric_formats as F

    p = pathlib.Path(path)

    try:
        raw = p.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:                        # noqa: BLE001
        return None, f"could not read it — {exc}"

    end = p.suffix.lower()

    if end == ".txt":
        doc = M.from_text(raw)
    elif end in (".ttml", ".xml"):
        doc = M.from_ttml(raw)
    else:
        # LRC, enhanced LRC, ASS, KRC, QRC, YRC, LYS, SRT -- see lyric_formats.
        try:
            body = F.read(p)
        except Exception as exc:                    # noqa: BLE001
            return None, f"could not read it — {type(exc).__name__}: {exc}"

        doc = M.from_body(body) if body else None

    if doc is None or not doc.lines:
        return None, "nothing readable in that file"

    return doc, (f"{p.name} — {len(doc.lines)} lines, "
                 f"{doc.timed_lines()} timed")
