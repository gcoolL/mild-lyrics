"""The "Spotify: find all versions" window: every Spotify copy of the song
(spotify_versions), the recording this lyric fits on one list and other cuts on another,
each id copyable, or a list's ids all at once as "a, b, c". Copies a little off the
original's length sit apart at the bottom. Notes: docs/notes/editor/versions/spotify_versions.md."""

from __future__ import annotations

from PyQt6.QtCore import QObject, QPointF, Qt, QTimer, pyqtSignal
from PyQt6.QtWidgets import (
    QApplication, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..widgets import glass as G, theme as T
from . import spotify_versions as SV

AMBER = "#e8a05c"         # a length off the original's (theme.BACK)

# How a copy was found, in the words shown: the first of these it has.
HOW = (("given", "the copy given"), ("search", "search"), ("region copy", "a region link"),
       ("catalogue", "an artist's releases"), ("played in its place", "a link to it"),
       ("seen before", "remembered"), ("linked", "a link to it"))


def found_by(how) -> str:
    return next((words for key, words in HOW if key in (how or ())), "")


class Partial(QObject):
    """What a background errand has so far, handed to the window's thread."""

    got = pyqtSignal(object)


def mmss(ms: int) -> str:
    """4:16.8: tenths shown, since copies a few tenths apart are told apart here."""
    s = max(0, ms) / 1000.0

    return f"{int(s // 60)}:{s % 60:04.1f}"


def _chip(text: str, colour: str = "", strong: bool = False) -> QLabel:
    """A small rounded tag."""
    lab = QLabel(text)
    fg = colour or ("#141419" if strong else "rgba(234,234,234,190)")
    bg = ("#eaeaea" if strong else
          ("rgba(232,160,92,40)" if colour == AMBER else "rgba(234,234,234,24)"))

    lab.setStyleSheet(f"QLabel {{ background:{bg}; color:{fg}; border-radius:{T.px(7)}px;"
                      f" padding:{T.px(2)}px {T.px(8)}px; font-size:{T.px(12)}px;"
                      f" font-weight:{700 if strong else 600}; }}")
    lab.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    return lab


class MoreButton(G.MenuButton):
    """G.MenuButton whose menu keeps a background inside a dialog: the new look's
    "QDialog QWidget { background: transparent }" reaches the menu too, which then showed
    its text over whatever was behind it."""

    def pop(self) -> None:
        menu = G.rich_menu(self, self.items(), self.width_)

        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        menu.setStyleSheet(
            f"QMenu {{ background: rgb(28,28,35); border: 1px solid rgba(234,234,234,36);"
            f" border-radius: {T.px(12)}px; padding: 6px; }}")
        self.setDown(True)
        menu.exec(self.mapToGlobal(self.rect().bottomLeft() + QPointF(0, T.px(8)).toPoint()))
        self.setDown(False)


class CopyButton(QPushButton):
    """"Copy", which says "Copied" for a moment after."""

    def __init__(self, text: str, what, said, parent=None) -> None:
        super().__init__(text, parent)

        self._text, self._what, self._said = text, what, said

        self.setProperty("ghost", "1")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(self._copy)

        # The button's own timer: a list filled again takes its buttons away.
        self._back = QTimer(self)

        self._back.setSingleShot(True)
        self._back.setInterval(1200)
        self._back.timeout.connect(lambda: self.setText(self._text))

    def _copy(self) -> None:
        ids = self._what()

        if not ids:
            return

        QApplication.clipboard().setText(", ".join(ids))
        self._said(f"Copied {len(ids)} id{'s' if len(ids) != 1 else ''}"
                   if len(ids) > 1 else f"Copied {ids[0]}")
        self.setText("Copied")
        self._back.start()


class Row(QFrame):
    """One copy: its title and artists, its release, length and how it was found, its
    tags, its id and a Copy button."""

    def __init__(self, r: dict, original: bool, said, same_tab: bool) -> None:
        super().__init__()

        self.id = r["id"]
        lay = QHBoxLayout(self)

        lay.setContentsMargins(T.px(12), T.px(8), T.px(8), T.px(8))
        lay.setSpacing(T.px(10))

        col = QVBoxLayout()

        col.setSpacing(T.px(2))

        name = QLabel(f"<span style='font-weight:650'>{_esc(r['name'])}</span>"
                      f"<span style='color:rgba(234,234,234,140)'>  ·  "
                      f"{_esc(', '.join(r['artists']))}</span>")

        name.setStyleSheet(f"font-size:{T.px(15)}px;")

        off = abs(r.get("delta_ms") or 0) > SV.SAME_LENGTH_MS
        bits = [r["album"] + (f" ({r['year']})" if r["year"] else ""),
                mmss(r["ms"]) if r["ms"] else "",
                "via " + found_by(r["how"])]
        sub = QLabel("   ·   ".join(_esc(b) for b in bits if b))

        sub.setStyleSheet(f"font-size:{T.px(13)}px; color:rgba(234,234,234,125);")
        for lab in (name, sub):
            lab.setTextFormat(Qt.TextFormat.RichText)
            lab.setMinimumWidth(1)
            lab.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        col.addWidget(name)
        col.addWidget(sub)
        lay.addLayout(col, 1)

        tags = []

        if original:
            tags.append(_chip("original", strong=True))

        if off:
            d = r["delta_ms"] / 1000.0

            tags.append(_chip(f"{d:+.1f} s", AMBER))

        for w in r.get("why") or []:
            if not (w.endswith("s long") and off):
                tags.append(_chip(w))

        if r["hidden"]:
            tags.append(_chip("not in search"))

        if r["where"] != "everywhere":
            tags.append(_chip(r["where"]))

        for t in tags:
            lay.addWidget(t, 0, Qt.AlignmentFlag.AlignVCenter)

        ident = QLabel(r["id"])

        ident.setFont(T.font(12, 500, mono=True))
        ident.setStyleSheet("color:rgba(234,234,234,110);")
        ident.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        lay.addWidget(ident, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(CopyButton("Copy", lambda: [self.id], said), 0,
                      Qt.AlignmentFlag.AlignVCenter)
        if off and same_tab:
            self.setStyleSheet("Row { background: rgba(232,160,92,10); }")


class Section(QFrame):
    """A heading inside a list, with a button copying the copies under it."""

    def __init__(self, title: str, note: str, ids: list, said) -> None:
        super().__init__()

        lay = QHBoxLayout(self)

        lay.setContentsMargins(T.px(12), T.px(14), T.px(8), T.px(4))

        col = QVBoxLayout()

        col.setSpacing(0)

        head = QLabel(title)

        head.setStyleSheet(f"font-size:{T.px(13.5)}px; font-weight:700;"
                           f" color:rgba(234,234,234,170);")
        col.addWidget(head)
        if note:
            n = QLabel(note)

            n.setWordWrap(True)
            n.setStyleSheet(f"font-size:{T.px(12.5)}px; color:rgba(234,234,234,115);")
            col.addWidget(n)

        lay.addLayout(col, 1)
        if len(ids) > 1:
            lay.addWidget(CopyButton(f"Copy these {len(ids)}", lambda: list(ids), said), 0,
                          Qt.AlignmentFlag.AlignBottom)


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class VersionsDialog(QDialog):
    """The window. `owner`: the editor (its run(), args.port, doc and player)."""

    def __init__(self, owner) -> None:
        super().__init__(owner)

        self.owner = owner

        self.setWindowTitle("Spotify versions")
        self.resize(T.px(960), T.px(680))

        self.got: dict = {"same": [], "other": []}
        self.alive = True

        self.finished.connect(lambda _r: setattr(self, "alive", False))
        self.finished.connect(self.deleteLater)     # else kept until the editor closes

        box = QVBoxLayout(self)

        box.setContentsMargins(T.px(18), T.px(16), T.px(18), T.px(14))
        box.setSpacing(T.px(10))

        # what to look for: one row
        bar = QHBoxLayout()

        bar.setSpacing(T.px(8))

        meta = owner.doc.meta
        spotify = owner.player.kind == "spotify"
        self.title = QLineEdit(str(meta.get("Title") or owner.player.title() or ""))

        self.title.setPlaceholderText("Title")

        self.artist = QLineEdit(str(meta.get("Artist") or owner.player.artist() or ""))

        self.artist.setPlaceholderText("Artist")

        self.link = QLineEdit(owner.player.track_id() if spotify else "")

        self.link.setPlaceholderText("Spotify link or id (optional)")
        self.link.setToolTip("A copy to start from. Spotify links a withdrawn copy only "
                             "from its own side, so search can't find it: give its id here "
                             "once and later searches remember it.")
        for ed, stretch in ((self.title, 3), (self.artist, 2), (self.link, 2)):
            ed.returnPressed.connect(lambda: self.go())
            bar.addWidget(ed, stretch)

        self.find = QPushButton("Find")

        self.find.setProperty("primary", "1")
        self.find.setCursor(Qt.CursorShape.PointingHandCursor)
        self.find.clicked.connect(lambda: self.go())
        bar.addWidget(self.find)

        self.more = MoreButton("More", lambda: [{
            "label": "Search every release",
            "tip": "Also opens every release of each credited artist's, one by one: finds the few "
                   "compilation copies Spotify's search leaves out (Counting Stars: 6 "
                   "more). A big artist takes a minute or more and over a thousand "
                   "requests, and Spotify may lag for a few minutes after.",
            "fn": lambda: self.go(True),
            "enabled": self.find.isEnabled()}], width=380)

        bar.addWidget(self.more)
        box.addLayout(bar)

        # what was found
        self.summary = QLabel("Looks through Spotify for every copy of the song, "
                              "region-locked and unsearchable ones too. Needs Spotify open "
                              "(started by Mild Lyrics) with Spicetify.")

        self.summary.setWordWrap(True)
        self.summary.setProperty("hint", "1")
        box.addWidget(self.summary)

        top = QHBoxLayout()
        self.seg = G.Segmented(["same", "other"], "same", big=True,
                               labels={"same": "Same recording", "other": "Other cuts"})

        self.seg.picked.connect(lambda _v: self.show_list())
        self.seg.buttons["same"].setToolTip(
            "The copies this lyric's timing fits: the same audio, on any release.")
        self.seg.buttons["other"].setToolTip(
            "Sped up, slowed, remixes, live, edits, other versions and copies with an "
            "added guest: the timing will not fit as it is.")
        top.addWidget(self.seg)
        top.addStretch(1)

        self.copy_sel = CopyButton("Copy selected", self.selected, self.note)

        self.copy_sel.setProperty("ghost", "0")

        self.copy_all = CopyButton("Copy all", self.all_ids, self.note)

        self.copy_all.setProperty("ghost", "0")
        top.addWidget(self.copy_sel)
        top.addWidget(self.copy_all)
        box.addLayout(top)

        self.list = QListWidget()

        self.list.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setStyleSheet(
            "QListWidget { background: rgba(0,0,0,60); border: 1px solid rgba(234,234,234,26);"
            f" border-radius: {T.px(12)}px; padding: {T.px(4)}px; }}"
            f"QListWidget::item {{ border-radius: {T.px(9)}px; }}"
            "QListWidget::item:hover { background: rgba(234,234,234,14); }"
            "QListWidget::item:selected { background: rgba(234,234,234,34); }")
        self.list.itemSelectionChanged.connect(self._selection)
        box.addWidget(self.list, 1)

        foot = QHBoxLayout()
        self.status = QLabel("")

        self.status.setProperty("hint", "1")
        foot.addWidget(self.status, 1)

        close = QPushButton("Close")

        close.clicked.connect(self.reject)
        foot.addWidget(close)
        box.addLayout(foot)
        self._selection()
        self.show_list()
        if self.title.text().strip() or self.link.text().strip():
            QTimer.singleShot(0, self.go)

    # ---------------------------------------------------------------- asking
    def note(self, text: str) -> None:
        self.status.setText(text)

    def go(self, everything: bool = False) -> None:
        title, artist = self.title.text().strip(), self.artist.text().strip()
        uri = SV.track_id(self.link.text().strip())

        if not title and not uri:
            self.note("Give a title, or a Spotify copy to start from.")
            return

        port = self.owner.args.port

        self.find.setEnabled(False)
        self.more.setEnabled(False)
        self.note("Searching every release — slow; Spotify may lag meanwhile…" if everything
                  else "Searching Spotify…")

        so_far = Partial()           # no parent: it outlives the window while the errand ends

        so_far.got.connect(lambda res: self.alive and self.fill(res))

        def job(say):
            return SV.find(port, title, artist, uri, say=say, everything=everything,
                           partial=so_far.got.emit)

        def done(res, err):
            if not self.alive:
                return

            self.find.setEnabled(True)
            self.more.setEnabled(True)
            if err or not res:
                self.note("Couldn't search Spotify — "
                          + (err.split(": ", 1)[-1] if err else "no answer"))
                return

            self.fill(res)

        if not self.owner.run(job, done, lane="versions"):
            self.find.setEnabled(True)
            self.more.setEnabled(True)
            self.note("Still searching from the last time.")

    # --------------------------------------------------------------- showing
    def fill(self, got: dict) -> None:
        self.got = got
        same, other = got.get("same") or [], got.get("other") or []

        self.seg.buttons["same"].setText(f"Same recording  {len(same)}")
        self.seg.buttons["other"].setText(f"Other cuts  {len(other)}")

        orig = next((r for r in same if r["id"] == got.get("original")), None)
        hidden = sum(r["hidden"] for r in same + other)
        bits = []

        if orig:
            bits.append(f"Original: {orig['album']}"
                        + (f" ({orig['year']})" if orig["year"] else "")
                        + f", {mmss(orig['ms'])}")
        elif got.get("ref_ms"):
            bits.append(f"Original length {mmss(got['ref_ms'])}")

        if hidden:
            bits.append(f"{hidden} not in Spotify's search")

        if got.get("country"):
            bits.append(f"you're in {got['country']}")

        self.summary.setText("   ·   ".join(bits))
        self.summary.setToolTip("\n".join(got.get("notes") or []))
        self.note(f"Still searching: {got['progress']}…" if got.get("progress") else "")
        self.show_list()

    def show_list(self) -> None:
        side = self.seg.value() or "same"
        rows = self.got.get(side) or []
        keep = self.list.verticalScrollBar().value()

        self.list.clear()

        orig = self.got.get("original", "")

        if not rows:
            it = QListWidgetItem("Nothing here yet." if side == "same" or not self.got.get("same")
                                 else "No other cuts found.")

            it.setFlags(Qt.ItemFlag.NoItemFlags)
            it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.list.addItem(it)
            self._selection()
            return

        near = [r for r in rows if abs(r.get("delta_ms") or 0) <= SV.SAME_LENGTH_MS]

        near.sort(key=lambda r: r["id"] != orig)                 # the original first
        if side == "same":
            far: dict = {}

            for r in rows:
                if r not in near:                                # by length, a tenth apart
                    far.setdefault(round(r["delta_ms"] / 100.0), []).append(r)

            groups = [("Same length as the original", "", near)] if far and near else [("", "", near)]

            for n, (tenths, group) in enumerate(sorted(far.items(), key=lambda kv: abs(kv[0]))):
                groups.append((f"{abs(tenths) / 10:.1f} s {'longer' if tenths > 0 else 'shorter'}"
                               f"  ·  {mmss(group[0]['ms'])}",
                               "Lengths that differ from the original: the same recording, a "
                               "little longer or shorter, so the timing may be off by about "
                               "that much." if n == 0 else "", group))
        else:
            groups = [("", "", rows)]

        for title, note, group in groups:
            if not group:
                continue

            if title:
                self._add(Section(f"{title}  ·  {len(group)} cop{'ies' if len(group) != 1 else 'y'}", note,
                                  [r["id"] for r in group], self.note), None)

            for r in group:
                self._add(Row(r, r["id"] == orig, self.note, side == "same"), r["id"])

        self.list.verticalScrollBar().setValue(keep)
        self._selection()

    def _add(self, w: QWidget, ident) -> None:
        it = QListWidgetItem()

        if ident is None:
            it.setFlags(Qt.ItemFlag.NoItemFlags)
        else:
            it.setData(Qt.ItemDataRole.UserRole, ident)

        w.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        it.setSizeHint(w.sizeHint())
        self.list.addItem(it)
        self.list.setItemWidget(it, w)

    def selected(self) -> list:
        return [it.data(Qt.ItemDataRole.UserRole) for it in self.list.selectedItems()
                if it.data(Qt.ItemDataRole.UserRole)]

    def all_ids(self) -> list:
        return [r["id"] for r in self.got.get(self.seg.value() or "same") or []]

    def _selection(self) -> None:
        n = len(self.selected())

        self.copy_sel.setEnabled(bool(n))

        self.copy_sel._text = f"Copy {n} selected" if n else "Copy selected"

        self.copy_sel.setText(self.copy_sel._text)

        total = len(self.all_ids())

        self.copy_all.setEnabled(bool(total))

        self.copy_all._text = f"Copy all {total}" if total else "Copy all"

        self.copy_all.setText(self.copy_all._text)
