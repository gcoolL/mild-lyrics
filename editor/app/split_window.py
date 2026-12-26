"""Auto split's window: choose the rule, see what it would do, correct it, then do it."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel,
    QPushButton, QRadioButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from .. import keys as K, ops, syllables as SY
from ..splits import splits_ui as SU
from ..widgets import theme as T
from ..widgets.langpick import LangBox
from .common import _fit_screen

UNIT_SHOWN = {"syllable": "がっ | こう", "mora": "が | っ | こ | う", "word": "君の | 聞こえる"}


def _hint(text: str = "", indent: bool = False) -> QLabel:
    """A quiet line of text; `indent` sets it under the button above it."""
    lab = QLabel(text)

    lab.setProperty("hint", "1")
    if indent:
        lab.setWordWrap(True)
        lab.setContentsMargins(22, 0, 0, 6)

    return lab


def _picked(group: QButtonGroup, default: str) -> str:
    b = group.checkedButton()

    return str(b.property("key")) if b else default


class SplitWindow(QDialog):
    """What Auto split is to do. The answers are read off it once accepted:
    rule(), langs.code(), again, unit() and scope()."""

    def __init__(self, owner) -> None:
        super().__init__(owner)

        self.owner = owner

        self.setWindowTitle("Automatic split")
        _fit_screen(self, 680, 800)

        method, lang, resplit = owner.split_settings()
        box = QVBoxLayout(self)

        self._rules(box, method)
        self._units(box)
        self._reach(box, lang, resplit)
        self._table(box)
        self._under(box)

        # The window's own timer: a correction typed as it closes finds it gone.
        self._soon = QTimer(self)

        self._soon.setSingleShot(True)
        self._soon.setInterval(0)
        self._soon.timeout.connect(self.refresh)

        self.preview.itemChanged.connect(self._corrected)
        for w in (self.whole, self.again):
            w.toggled.connect(lambda _on: self.refresh())

        self.langs.picked.connect(lambda _c: self.refresh())
        self.rules.buttonClicked.connect(lambda _b: self.refresh())
        self.units.buttonClicked.connect(lambda _b: (self._unit_note(), self.refresh()))
        self.finished.connect(self._over)
        self._unit_note()
        self.refresh()

    # ------------------------------------------------------------- the parts
    def _rules(self, box, method: str) -> None:
        self.rules = QButtonGroup(self)

        for key, label, why in SY.METHODS:
            b = QRadioButton(label)

            b.setProperty("key", key)
            b.setToolTip(why)
            b.setChecked(key == method)
            if key == "hyphen" and not SY.available():
                b.setEnabled(False)
                b.setText(label + "  (needs pyphen)")

            self.rules.addButton(b)
            box.addWidget(b)
            box.addWidget(_hint(why, indent=True))

    def _units(self, box) -> None:
        """How the scripts that are not the Latin alphabet are cut."""
        head = QLabel("Japanese, Chinese, Korean, Cyrillic, Greek")

        head.setProperty("caption", "1")
        head.setContentsMargins(0, 6, 0, 0)
        box.addWidget(head)

        self.units = QButtonGroup(self)
        row = QHBoxLayout()

        for key, label, why in SY.UNITS:
            b = QRadioButton(label)

            b.setProperty("key", key)
            b.setToolTip(why)
            b.setChecked(key == self.owner.split_unit())
            self.units.addButton(b)
            row.addWidget(b)

        row.addStretch(1)
        box.addLayout(row)

        self.unit_note = _hint(indent=True)

        box.addWidget(self.unit_note)

    def _reach(self, box, lang: str, resplit: bool) -> None:
        """The language, and which words are to be cut."""
        row = QHBoxLayout()

        row.addWidget(QLabel("Language"))

        self.langs = LangBox(lang)

        self.langs.setMinimumWidth(T.px(240))
        row.addWidget(self.langs)
        row.addStretch(1)

        self.whole = QCheckBox("the whole song")

        self.whole.setChecked(len(self.owner.selected()) < 2)
        row.addWidget(self.whole)

        self.again = QCheckBox("re-split words already split")

        self.again.setChecked(resplit)
        row.addWidget(self.again)
        box.addLayout(row)

        self.learn = QCheckBox("Remember corrections")

        self.learn.setToolTip("Use the corrections typed here in future songs too, and any split "
                              "you make in two songs.")
        self.learn.setChecked(self.owner.split_learn())
        self.learn.toggled.connect(lambda on: K.remember(split_learn=bool(on)))
        box.addWidget(self.learn)

    def _table(self, box) -> None:
        self.shown = _hint()

        box.addWidget(self.shown)

        how = _hint("Type over a split to correct it, with <b>|</b> "
                    "between syllables. Several ways: <b>lone|lier / "
                    "lone|li|er</b>.")

        how.setWordWrap(True)
        box.addWidget(how)

        self.preview = QTableWidget(0, 3)

        self.preview.setHorizontalHeaderLabels(["word", "split", ""])
        self.preview.verticalHeader().setVisible(False)
        self.preview.setFont(T.font(13, 500, mono=True))

        head = self.preview.horizontalHeader()

        head.setStretchLastSection(False)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.preview.setColumnWidth(0, 190)
        self.preview.setColumnWidth(2, 74)
        box.addWidget(self.preview, 1)

        self.note = _hint()

        box.addWidget(self.note)

    def _under(self, box) -> None:
        row = QHBoxLayout()
        forget = QPushButton("Forget this correction")

        forget.setProperty("ghost", "1")
        forget.setToolTip("Undo your correction for this word.")
        forget.clicked.connect(self._forget)
        row.addWidget(forget)
        row.addStretch(1)

        share = QPushButton("Share to the shared splits…")

        share.setProperty("ghost", "1")
        share.setToolTip("Send your corrections to the shared splits. "
                         "You'll see the changes first.")
        share.clicked.connect(self._share)
        row.addWidget(share)
        box.addLayout(row)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        ok = btn.button(QDialogButtonBox.StandardButton.Ok)

        ok.setText("Split")
        ok.setProperty("primary", "1")
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)
        box.addWidget(btn)

    # ----------------------------------------------------------- the answers
    def rule(self) -> str:
        return _picked(self.rules, "sung")

    def unit(self) -> str:
        return _picked(self.units, "syllable")

    def scope(self) -> list[int]:
        """The lines to be cut."""
        ed = self.owner

        return (list(range(len(ed.doc.lines))) if self.whole.isChecked()
                else (ed.selected() or [ed.list.cursor[0]]))

    # ----------------------------------------------------------- the preview
    def _unit_note(self) -> None:
        said = UNIT_SHOWN[self.unit()]

        if self.unit() == "word" and not SY.chinese_words_complete():
            said += "  ·  install jieba for Chinese words"

        self.unit_note.setText(said)

    def _words(self) -> list[str]:
        """Every word that would be looked at, once each."""
        doc, seen = self.owner.doc, {}

        for i in self.scope():
            if not 0 <= i < len(doc.lines):
                continue

            for g in doc.lines[i].groups():
                for run in g.words():
                    if len(run) == 1 or self.again.isChecked():
                        word = g.word_text(run)

                        seen.setdefault(SY.key(word), word)

        return list(seen.values())

    def _said_ways(self, word: str, pieces: list[str]) -> str:
        """The split, and after it the other ways this word is sung."""
        low = [x.lower() for x in pieces]
        every = SY.ways_for(word, self.langs.code(), self.rule())

        return " / ".join(["|".join(pieces)] + [
            "|".join(way) for way in every if [x.lower() for x in way] != low])

    def refresh(self) -> None:
        kept, unsaved = SY.overrides(), SY.held()
        code, ja = self.langs.code(), ops.japanese(self.owner.doc)
        words = self._words()
        rows = []

        for word in words:
            pieces = SY.split(word, self.rule(), code, self.unit(), ja)
            shared = bool(SY.shared_ways(word, code))

            if len(pieces) > 1 or SY.key(word) in kept or shared:
                rows.append((word, pieces, shared))

        self.preview.blockSignals(True)
        self.preview.setRowCount(len(rows))
        for r, (word, pieces, shared) in enumerate(rows):
            key = SY.key(word)

            self._show_row(r, word, self._said_ways(word, pieces),
                           "this song" if key in unsaved else
                           "kept" if key in kept else "shared" if shared else "")

        self.preview.blockSignals(False)

        cut = sum(1 for _w, pieces, _s in rows if len(pieces) > 1)
        saved = len(kept) - sum(1 for k in unsaved if k not in SY._kept())

        self.shown.setText(
            f"{cut} of {len(words)} words would be cut, across {len(self.scope())} line(s)"
            + (f" — {saved} correction(s) remembered" if saved else "")
            + (f", {len(unsaved)} for this song only" if unsaved else ""))

    def _show_row(self, r: int, word: str, said: str, whose: str) -> None:
        first = QTableWidgetItem(word)

        first.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        first.setForeground(T.q(T.MUTE))
        self.preview.setItem(r, 0, first)

        cell = QTableWidgetItem(said)

        cell.setData(Qt.ItemDataRole.UserRole, word)
        self.preview.setItem(r, 1, cell)

        mark = QTableWidgetItem(whose)

        mark.setToolTip({"this song": "This song only.",
                         "shared": "From the shared splits."}.get(whose, ""))
        mark.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        mark.setForeground(T.q(T.LEAD))
        self.preview.setItem(r, 2, mark)

    # ------------------------------------------------------- the corrections
    def _corrected(self, item) -> None:
        """A split typed over."""
        word = str(item.data(Qt.ItemDataRole.UserRole) or "") if item.column() == 1 else ""

        if not word:
            return

        ways, bad = SY.parse_ways(word, item.text())

        self._soon.start()
        if bad or not ways:
            self.note.setText(f"“{bad or item.text()}” does not spell {word} "
                              f"— a split may be wrong, the lyric may not change")
            return

        said = " / ".join("|".join(w) for w in ways)

        if self.learn.isChecked():
            SY.let_go(word)
            SY.remember_split(word, ways[0], also=ways[1:])
            self.note.setText(f"remembered: {word} → {said}")
        else:
            SY.hold(word, ways)
            self.note.setText(f"for this song only: {word} → {said}")

    def _forget(self) -> None:
        items = self.preview.selectedItems()

        if not items:
            return

        word = str(self.preview.item(items[0].row(), 0).text())

        if SY.let_go(word):
            self.note.setText(f"let go: {word} is back under "
                              + ("its kept split" if SY.key(word) in SY._kept()
                                 else "the rule"))
            self._soon.start()
        elif SY.forget_split(word):
            self.note.setText(f"forgotten: {word}")
            self._soon.start()

    def _share(self) -> None:
        """The rows picked, or all of them."""
        rows = sorted({it.row() for it in self.preview.selectedItems()})
        words = [self.preview.item(r, 0).text()
                 for r in rows or range(self.preview.rowCount())
                 if self.preview.item(r, 0) is not None]

        SU.share_corrections(self, self.langs.code(), words, self.note.setText)

    def _over(self, _result: int) -> None:
        # Not while a share is out: its answer is written on this window.
        if not hasattr(self, "_share_relay"):
            self.deleteLater()
