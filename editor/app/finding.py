"""Find and replace."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from .. import model as M, ops, settings


class Finding:
    """Find and replace."""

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

    def _fold_rows(self) -> list:
        """[(line, voice, folded words, folded readings)] for the whole song,
        kept until a word changes: folding goes letter by letter, too slow to
        do again for every key typed. A reading's spaces are out: Genius'
        spacing and the syllables' never agree on where words end."""
        doc = self.list.doc
        got = getattr(self, "_folded", None)

        if got is not None and got[0] is doc and got[1] == M.shape_rev():
            return got[2]

        rows = [(i, v, self._fold(g.text()),
                 [self._fold(r).replace(" ", "")
                  for r in {g.roman, g.roman_text_of_syls()} if r])
                for i, ln in enumerate(doc.lines)
                for v, g in enumerate(ln.groups())]

        self._folded = (doc, M.shape_rev(), rows)

        return rows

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
        self._folded = None

        self.list.viewport().update()
        self.list.setFocus()

    def find_run(self, jump: bool = True) -> None:
        """Search every row again (leads and backing voices alike)."""
        typed = self.find_edit.text()
        want = self._fold(typed)
        hits = []

        if want:
            bare = want.replace(" ", "")
            hits = [(i, v) for i, v, words, readings in self._fold_rows()
                    if want in words or any(bare in r for r in readings)]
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

        finding = obj is getattr(self, "find_edit", None)

        if ev.type() != ev.Type.KeyPress or not (
                finding or obj is getattr(self, "replace_edit", None)):
            return super().eventFilter(obj, ev)

        if ev.key() == Qt.Key.Key_Escape:
            self.find_close()
            return True

        if ev.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            back = ev.modifiers() & Qt.KeyboardModifier.ShiftModifier

            if finding:
                self.find_step(-1 if back else 1)
            else:
                self.replace_one()

            return True

        return super().eventFilter(obj, ev)
