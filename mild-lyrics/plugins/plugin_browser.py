"""The Browse plugins window of the classic interface."""

from __future__ import annotations

import threading
import zlib

from PyQt6.QtCore import pyqtSignal, QObject, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QApplication, QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

import plugins as PL
from plugins import plugin_store as ST


def rgba(c: QColor, a: float) -> str:
    return f"rgba({c.red()},{c.green()},{c.blue()},{a:.2f})"


def avatar(e: dict, size: int, dpr: float) -> QPixmap:
    """A rounded tile in the plugin's own colour, with its initials."""
    pm = QPixmap(int(size * dpr), int(size * dpr))

    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)

    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor.fromHsv(zlib.crc32(e["id"].encode()) % 360, 110, 200))
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.24, size * 0.24)

    words = [w for w in e["name"].replace("-", " ").split() if w[:1].isalnum()]
    initials = "".join(w[0] for w in words[:2]).upper() or "?"
    f = QFont(p.font())

    f.setBold(True)
    f.setPixelSize(int(size * (0.42 if len(initials) < 2 else 0.36)))
    p.setFont(f)
    p.setPen(QColor(255, 255, 255))
    p.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, initials)
    p.end()
    return pm


class Relay(QObject):
    listed = pyqtSignal()
    fetched = pyqtSignal(str, object, str)      # id, bytes, error


class Browser(QDialog):
    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowTitle("Plugins")
        self.resize(680, 640)

        self.relay = Relay()                    # held: see its signals

        self.relay.listed.connect(self.listed)
        self.relay.fetched.connect(self.fetched)

        self.notes: dict = {}                   # id -> (text, ok)
        self.working: set = set()
        pal = QApplication.palette()
        self.text = pal.color(QPalette.ColorRole.Text)
        self.hi = pal.color(QPalette.ColorRole.Highlight)
        self.muted = rgba(self.text, 0.62)
        self.grey = QColor(self.text)

        self.grey.setAlphaF(0.62)

        dark = pal.color(QPalette.ColorRole.Window).lightness() < 128
        self.good = QColor("#5fbf7a" if dark else "#2e8b4e")
        self.bad = QColor("#e0726b" if dark else "#c0392b")

        self.setStyleSheet(f"""
            QFrame#card {{ background: {rgba(pal.color(QPalette.ColorRole.Base), 1)};
                border: 1px solid {rgba(self.text, 0.12)}; border-radius: 10px; }}
            QFrame#card:hover {{ border-color: {rgba(self.hi, 0.7)}; }}
            QLabel#muted {{ color: {self.muted}; }}
            QPushButton#seg {{ padding: 4px 12px; border-radius: 12px;
                border: 1px solid {rgba(self.text, 0.18)}; background: transparent; }}
            QPushButton#seg:checked {{ background: {rgba(self.hi, 0.9)};
                color: {pal.color(QPalette.ColorRole.HighlightedText).name()};
                border-color: transparent; }}
            QPushButton#quiet {{ border: none; background: transparent;
                color: {self.muted}; padding: 2px 6px; }}
            QPushButton#quiet:hover {{ color: {self.bad.name()}; }}
        """)

        top = QVBoxLayout(self)

        top.setContentsMargins(16, 16, 16, 12)
        top.setSpacing(10)

        bar = QHBoxLayout()
        self.search = QLineEdit()

        self.search.setPlaceholderText("Search plugins")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.fill)
        bar.addWidget(self.search, 1)

        self.sort = QComboBox()

        self.sort.addItems(ST.SORTS)
        self.sort.currentTextChanged.connect(self.fill)
        bar.addWidget(self.sort)

        self.again = QToolButton()

        self.again.setText("↻")
        self.again.setToolTip("Look at the marketplace again")
        self.again.clicked.connect(lambda: self.load(force=True))
        bar.addWidget(self.again)
        top.addLayout(bar)

        segs = QHBoxLayout()

        segs.setSpacing(6)

        self.shows = QButtonGroup(self)
        self.seg_buttons = {}

        for i, name in enumerate(ST.SHOWS):
            b = QPushButton(name)

            b.setObjectName("seg")
            b.setCheckable(True)
            b.setChecked(i == 0)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.shows.addButton(b, i)

            self.seg_buttons[name] = b

            segs.addWidget(b)

        self.shows.idClicked.connect(lambda _i: self.fill())
        segs.addStretch(1)

        self.count = QLabel("")

        self.count.setObjectName("muted")
        segs.addWidget(self.count)
        top.addLayout(segs)

        scroll = QScrollArea()

        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self.inner = QWidget()
        self.rows = QVBoxLayout(self.inner)

        self.rows.setContentsMargins(0, 0, 4, 0)
        self.rows.setSpacing(8)
        self.rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(self.inner)
        top.addWidget(scroll, 1)

        warn = QLabel(ST.FOOTNOTE)

        warn.setObjectName("muted")
        warn.setWordWrap(True)
        top.addWidget(warn)

        foot = QHBoxLayout()
        guide = QLabel(f'<a href="{ST.GUIDE}">Write your own</a>')

        guide.setOpenExternalLinks(True)
        foot.addWidget(guide)

        send = QPushButton("Submit a plugin…")

        send.clicked.connect(ST.pick_and_submit)
        foot.addWidget(send)
        foot.addStretch(1)

        close = QPushButton("Close")

        close.clicked.connect(self.close)
        foot.addWidget(close)
        top.addLayout(foot)
        QShortcut(QKeySequence.StandardKey.Find, self, self.search.setFocus)

    # -- the listing
    def load(self, force: bool = False) -> None:
        self.search.setFocus()
        if ST._index is not None and not force:
            self.fill()
            return

        if ST.refresh(self.relay.listed.emit):
            self.again.setEnabled(False)
            self.message("Looking at the marketplace…")

    def listed(self) -> None:
        self.again.setEnabled(True)
        self.fill()

    def message(self, text: str) -> None:
        self.clear()
        self.count.setText("")

        m = QLabel(text)

        m.setObjectName("muted")
        m.setWordWrap(True)
        m.setAlignment(Qt.AlignmentFlag.AlignCenter)
        m.setMinimumHeight(160)
        self.rows.addWidget(m)

    def clear(self) -> None:
        while self.rows.count():
            w = self.rows.takeAt(0).widget()

            if w is not None:
                w.setParent(None)           # gone now, not at the next loop
                w.deleteLater()

    def fill(self) -> None:
        if ST._index is None:
            self.message(f"Couldn't reach the marketplace.\n{ST._error}\n\n"
                         "↻ looks again." if ST._error else
                         "Looking at the marketplace…")
            return

        items = ST.entries()
        ups = sum(1 for e in items if ST.state_of(e) == "update")

        self.seg_buttons["Updates"].setText(f"Updates ({ups})" if ups else "Updates")

        show = ST.SHOWS[max(0, self.shows.checkedId())]
        got = ST.shown(items, self.search.text(), show, self.sort.currentText())
        listed = len(ST._index)
        counted = f"{listed} plugin{'s' * (listed != 1)} listed"

        self.clear()
        if not got:
            self.message({"Updates": "Everything is up to date.",
                          "Installed": "Nothing installed yet."}.get(show, "")
                         if not self.search.text().strip() else
                         "No plugin matches that.")
            self.count.setText(counted)
            return

        self.count.setText(counted)
        for e in got:
            self.rows.addWidget(self.card(e))

        self.rows.addStretch(1)

    # -- one plugin
    def badge(self, text: str, colour: QColor) -> QLabel:
        b = QLabel(text)

        b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        b.setStyleSheet(f"color: {rgba(colour, colour.alphaF())}; background: {rgba(colour, 0.14)};"
                        "border-radius: 8px; padding: 1px 7px; font-size: 11px;")
        return b

    def card(self, e: dict) -> QFrame:
        st = ST.state_of(e)
        box = QFrame()

        box.setObjectName("card")

        h = QHBoxLayout(box)

        h.setContentsMargins(12, 12, 12, 12)
        h.setSpacing(12)

        pic = QLabel()

        pic.setPixmap(avatar(e, 44, self.devicePixelRatioF()))
        pic.setAlignment(Qt.AlignmentFlag.AlignTop)
        h.addWidget(pic, 0, Qt.AlignmentFlag.AlignTop)

        text = QVBoxLayout()

        text.setSpacing(3)

        head = QHBoxLayout()

        head.setSpacing(6)

        name = QLabel(_esc(e["name"]))
        f = QFont(name.font())

        f.setBold(True)
        f.setPointSizeF(f.pointSizeF() * 1.15)
        name.setFont(f)
        head.addWidget(name)

        p = PL._PLUGINS.get(e["id"])
        ver = QLabel(_esc(f"{p.version} → {e['version']}" if st == "update"
                          else e.get("version") or ""))

        ver.setObjectName("muted")
        head.addWidget(ver)
        for label, colour in self.badges(e, st):
            head.addWidget(self.badge(label, colour))

        head.addStretch(1)
        text.addLayout(head)
        if e.get("description"):
            about = QLabel(_esc(e["description"]))

            about.setWordWrap(True)
            about.setSizePolicy(QSizePolicy.Policy.Ignored,
                                QSizePolicy.Policy.Preferred)
            text.addWidget(about)

        meta = self.meta(e)

        if not e.get("local"):
            meta = (meta + "<br>" if meta else "") + "asks for: " + _esc(ST.asks_for(e))

        if meta:
            m = QLabel(meta)

            m.setObjectName("muted")
            m.setOpenExternalLinks(True)
            m.setWordWrap(True)
            text.addWidget(m)

        note = self.notes.get(e["id"])

        if note:
            n = QLabel(_esc(note[0]))

            n.setWordWrap(True)
            n.setStyleSheet(f"color: {(self.good if note[1] else self.bad).name()};")
            text.addWidget(n)

        h.addLayout(text, 1)

        side = QVBoxLayout()

        side.setSpacing(2)

        verb, live = self.verb(e, st)

        if verb:
            b = QPushButton(verb)

            b.setEnabled(live)
            b.setMinimumWidth(110)
            if live:
                b.setDefault(st == "update")
                b.clicked.connect(lambda _c=False, e=e: self.want(e))

            side.addWidget(b)

        if st in ("installed", "update", "stale", "local", "fresh"):
            rm = QPushButton("Uninstall")

            rm.setObjectName("quiet")
            rm.setCursor(Qt.CursorShape.PointingHandCursor)
            rm.clicked.connect(lambda _c=False, e=e: self.remove(e))
            side.addWidget(rm, 0, Qt.AlignmentFlag.AlignRight)

        side.addStretch(1)
        h.addLayout(side)
        return box

    def badges(self, e: dict, st: str) -> list:
        return {"installed": [("Installed", self.good)],
                "fresh": [("Installed · restart to use", self.good)],
                "update": [("Update available", self.hi)],
                "stale": [("Restart to use", self.hi)],
                "removed": [("Removed · restart to drop its tab", self.grey)],
                "local": [("Not in the marketplace", self.grey)],
                "too-new": [("Needs a newer Mild Lyrics", self.bad)]}.get(st, [])

    def meta(self, e: dict) -> str:
        if e.get("local"):
            return ""

        n = e.get("downloads")
        bits = []

        if isinstance(n, int):
            bits.append(f"⬇ {ST.short_count(n)} download{'s' * (n != 1)}")

        if e.get("author"):
            bits.append(f"by {_esc(e['author'])}")

        if e.get("size"):
            bits.append(ST.size_text(e["size"]))

        day = ST.day_text(e.get("published") or "")

        if day:
            bits.append(f"updated {day}")

        home = e.get("homepage") or ""

        if home.startswith("https://"):
            bits.append(f'<a href="{_esc(home)}">homepage ↗</a>')

        return " · ".join(bits)

    def verb(self, e: dict, st: str) -> tuple[str, bool]:
        if e["id"] in self.working:
            return "Installing…", False

        if st == "removed":
            return ("", False) if e.get("local") else ("Install", True)

        return {"new": ("Install", True), "update": ("Update", True),
                "installed": ("", False), "fresh": ("", False),
                "stale": ("", False), "local": ("", False),
                "too-new": ("Install", False)}[st]

    # -- doing
    def want(self, e: dict) -> None:
        PL.confirm(e, lambda: self.go(e))

    def go(self, e: dict) -> None:
        self.working.add(e["id"])
        self.notes.pop(e["id"], None)
        self.fill()

        def run():
            try:
                self.relay.fetched.emit(e["id"], ST.download(e), "")
            except (OSError, ValueError) as err:
                self.relay.fetched.emit(
                    e["id"], None, str(getattr(err, "reason", None) or err))

        threading.Thread(target=run, daemon=True,
                         name="plugin-download").start()

    def fetched(self, pid: str, data, err: str) -> None:
        self.working.discard(pid)

        e = (ST._index or {}).get(pid)

        if e is not None and data is not None:
            try:
                ST.install_bytes(e, data)          # its badge says how it went
            except (OSError, ValueError) as x:
                err = str(x)

        if err:
            self.notes[pid] = (f"Not installed: {err}", False)

            ST._log(pid, "not installed:", err)

        self.fill()

    def remove(self, e: dict) -> None:
        ST.ask({"title": f"Uninstall {e['name']}?",
             "body": [f"{e['name']} is stopped and its files deleted. Its "
                      "settings are kept, so installing it again keeps them."],
             "yes": "Uninstall", "ok": lambda _d: self.drop(e)})

    def drop(self, e: dict) -> None:
        try:
            PL.uninstall(e["id"])
            self.notes.pop(e["id"], None)
        except OSError as x:
            self.notes[e["id"]] = (str(x), False)

        ST._fresh.discard(e["id"])
        self.fill()


def _esc(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))
