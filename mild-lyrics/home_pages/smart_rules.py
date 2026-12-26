"""The window for a smart playlist's rules. Notes: docs/notes/mild-lyrics/music/smart_playlists.md."""

from __future__ import annotations

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from music.smart_playlists import clean, FIELDS, IS, LIMITS, LYRICS, ORDERS, pick


class Row(QWidget):
    """One rule: a field, a comparison and the value its field takes."""

    def __init__(self, dlg, rule: dict) -> None:
        super().__init__()

        lay = QHBoxLayout(self)

        lay.setContentsMargins(0, 0, 0, 0)

        self.field, self.op = QComboBox(), QComboBox()

        for k, (label, _o, _k) in FIELDS.items():
            self.field.addItem(label, k)

        self.num = QDoubleSpinBox(maximum=100000, decimals=0)
        self.text = QLineEdit(placeholderText="any part of it")
        self.words = QComboBox()

        self.words.addItems(list(LYRICS))

        gone = QPushButton("Remove")

        gone.setAutoDefault(False)
        gone.clicked.connect(lambda: dlg.drop(self))
        for w, stretch in ((self.field, 3), (self.op, 3), (self.num, 2), (self.text, 3), (self.words, 3)):
            lay.addWidget(w, stretch)

        lay.addStretch(1)
        lay.addWidget(gone)
        self.field.setCurrentIndex(max(0, self.field.findData(rule["f"])))
        self.shape()
        self.op.setCurrentText(rule["op"])

        kind = FIELDS[rule["f"]][2]

        if kind == "text":
            self.text.setText(str(rule["v"]))
        elif kind == "lyrics":
            self.words.setCurrentText(str(rule["v"]))
        elif kind:
            self.num.setValue(float(rule["v"]))

        self.field.currentIndexChanged.connect(lambda _i: (self.shape(), dlg.count()))
        self.op.currentIndexChanged.connect(lambda _i: dlg.count())
        self.num.valueChanged.connect(lambda _v: dlg.count())
        self.text.textChanged.connect(lambda _t: dlg.count())
        self.words.currentIndexChanged.connect(lambda _i: dlg.count())

    def shape(self) -> None:
        """The comparisons and the kind of value its field takes."""
        _label, ops, kind = FIELDS[self.field.currentData()]

        self.op.blockSignals(True)
        self.op.clear()
        self.op.addItems(ops)
        self.op.blockSignals(False)
        self.num.setVisible(kind in ("number", "days", "minutes"))
        self.num.setDecimals(1 if kind == "minutes" else 0)
        self.num.setSuffix({"days": " days", "minutes": " min"}.get(kind, ""))
        self.text.setVisible(kind == "text")
        self.words.setVisible(kind == "lyrics")

    def rule(self) -> dict:
        f = self.field.currentData()
        kind = FIELDS[f][2]

        return {"f": f, "op": self.op.currentText(), "v": self.text.text() if kind == "text" else
                self.words.currentText() if kind == "lyrics" else self.num.value() if kind else ""}


class Rules(QDialog):
    """A name, rows of rules, order and limit, and how many songs fit now."""

    def __init__(self, parent, name: str, rules: dict, songs: list[dict], kind_of, more=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Smart playlist")

        self.songs, self.kind_of, self.more = songs, kind_of, more
        self.rows: list[Row] = []
        box = QVBoxLayout(self)

        box.setSpacing(12)
        self.lay_rules(box, name, rules)
        self.lay_order(box, rules)

        self.note = QLabel()

        box.addWidget(self.note)
        box.addStretch(1)
        self.lay_end(box)

        self.late = QTimer(self, singleShot=True, interval=150)     # not at every letter typed

        self.late.timeout.connect(self.told)
        self.join.currentIndexChanged.connect(lambda _i: self.count())
        self.limit.currentIndexChanged.connect(lambda _i: self.count())
        self.name.textChanged.connect(lambda _t: self.yes.setEnabled(bool(self.name.text().strip())))
        self.yes.setEnabled(bool(name.strip()))
        for r in rules["rules"]:
            self.add(r)

        self.resize(660, 380)
        self.told()

    def lay_rules(self, box: QVBoxLayout, name: str, rules: dict) -> None:
        """Its name, the rules' rows, and whether songs not played yet come in."""
        self.name = QLineEdit(name, placeholderText="Name")

        box.addWidget(self.name)

        self.join = QComboBox()

        self.join.addItems(["Songs that fit every rule", "Songs that fit any rule"])
        self.join.setCurrentIndex(int(bool(rules.get("any"))))
        box.addWidget(self.join)

        self.room = QVBoxLayout()

        box.addLayout(self.room)

        another = QPushButton("Add a rule")

        another.setAutoDefault(False)
        another.clicked.connect(lambda: (self.add({"f": "liked", "op": IS, "v": ""}), self.count()))
        box.addWidget(another, 0, Qt.AlignmentFlag.AlignLeft)

        self.fresh = QCheckBox("Also songs not played yet, by the artists named (or the ones that fit)")

        self.fresh.setToolTip("From the catalogue as well as your own. Rules about plays, skips and "
                              "when a song was last played do not count for these.")
        self.fresh.setChecked(bool(rules.get("fresh")))
        self.fresh.toggled.connect(lambda _on: self.count())
        box.addWidget(self.fresh)

    def lay_order(self, box: QVBoxLayout, rules: dict) -> None:
        line = QHBoxLayout()
        self.order, self.limit = QComboBox(), QComboBox()

        for k, label in ORDERS.items():
            self.order.addItem(label, k)

        for n in LIMITS:
            self.limit.addItem(f"At most {n} songs" if n else "Every song", n)

        self.order.setCurrentIndex(self.order.findData(rules["order"]))
        self.limit.setCurrentIndex(self.limit.findData(rules["limit"]))
        line.addWidget(QLabel("Order"))
        line.addWidget(self.order, 1)
        line.addWidget(self.limit, 1)
        box.addLayout(line)

    def lay_end(self, box: QVBoxLayout) -> None:
        end = QHBoxLayout()

        end.addStretch(1)

        no, self.yes = QPushButton("Cancel"), QPushButton("Save")

        no.setAutoDefault(False)
        self.yes.setDefault(True)
        no.clicked.connect(self.reject)
        self.yes.clicked.connect(self.accept)
        end.addWidget(no)
        end.addWidget(self.yes)
        box.addLayout(end)

    def add(self, rule: dict) -> None:
        row = Row(self, rule)

        self.rows.append(row)
        self.room.addWidget(row)

    def drop(self, row) -> None:
        self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self.count()

    def count(self) -> None:
        self.late.start(600 if self.fresh.isChecked() else 150)     # each name typed is asked for

    def rules(self) -> dict:
        return clean({"any": self.join.currentIndex() == 1, "fresh": self.fresh.isChecked(),
                      "order": self.order.currentData(), "limit": self.limit.currentData(),
                      "rules": [r.rule() for r in self.rows]})

    def told(self) -> None:
        rules, most = self.rules(), self.limit.currentData()
        new, waits = self.more(rules) if rules["fresh"] and self.more is not None else ((), False)
        old = len(pick(self.songs, dict(rules, limit=0, order="title"), kind_of=self.kind_of))
        n = len(pick(self.songs, dict(rules, limit=0, order="title"), kind_of=self.kind_of, new=new))

        self.note.setText(f"{old:,} of {len(self.songs):,} songs fit now"
                          + (f", and {n - old:,} not played yet" if rules["fresh"] else "")
                          + (", looking for more…" if waits else f"; {most} are kept" if most and n > most else ""))
        if waits:
            self.late.start(500)

    def answer(self) -> tuple[str, dict]:
        return self.name.text().strip(), self.rules()
