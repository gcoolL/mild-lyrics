"""Words and lines typed in place."""

from __future__ import annotations

from PyQt6.QtCore import Qt

from .. import ops
from .boxes import _WordBox
from .common import _box_style, Row


class Typing:
    """Words and lines typed in place."""

    # -------------------------------------------------------- inline editing
    def edit_chip(self, r: Row, k: int, wide: bool = False) -> None:
        """A text box over the chip, committing on Enter and on losing focus."""
        g = self.doc.group(r.line, r.voice)

        if g is None or not 0 <= k < len(g.syls):
            return

        self.commit_edit()

        self._edit_wide = bool(wide)
        self.cursor = (r.line, r.voice, k)
        ed = _WordBox(g.syls[k].text, self.viewport())

        if wide:
            ed.setPlaceholderText("type the line — spaces make the words")
        else:
            ed.setAlignment(Qt.AlignmentFlag.AlignCenter)

        ed.setFont(self.font())
        ed.setStyleSheet(_box_style(self.font()))
        ed.selectAll()
        ed.done.connect(self._word_done)
        ed.editingFinished.connect(self.commit_edit)

        self.editor = ed
        self._edit_at = (r.line, r.voice, k)

        self._place_editor()
        ed.show()
        ed.setFocus()

    def _place_editor(self) -> None:
        """Sit the edit box over the chip, or across the row when `_edit_wide`
        (always for a new line)."""
        if not self.editor:
            return

        line, voice, k = self._edit_at

        off = self.verticalScrollBar().value()

        if self._adding:
            r = self.row_of(*self._adding)

            if r is not None and r.plus is not None:
                box = r.plus.translated(0, -off)

                self.editor.setGeometry(int(box.left()), int(box.top()),
                                        max(90, int(box.width()) + 60),
                                        int(box.height()))

            return

        r = self.row_of(line, voice)

        if r is None or k >= len(r.chips):
            return

        box = r.chips[k].translated(0, -off)

        if self._edit_wide:
            room = (self.viewport().width() - int(box.left())
                    - int(self.m["times"] if self.mode != "edit" else 0) - 16)
            wide = max(240, room)
        else:
            wide = max(60, int(box.width()) + 40)

        self.editor.setGeometry(int(box.left()), int(box.top()), wide,
                                int(box.height()))

    def edit_line(self, line: int, voice: int = 0) -> None:
        """Open a line-wide box on a line's first chip, everything selected.

        Wide, because what goes in here is a LINE. Spaces in it make the
        words, so the whole thing can be typed in one go -- which is the
        point of the box appearing by itself when a line is inserted.
        """
        self.relayout()

        r = self.row_of(line, voice)

        if r is None or not r.chips:
            return

        self.edit_chip(r, 0, wide=True)
        if self.editor is not None:
            self.editor.selectAll()

    def _word_done(self, how: str) -> None:
        """Enter keeps what was typed and Esc does not; either way the box
        goes, and the keys come back to the list."""
        if how == "cancel" and self.editor is not None:
            ed, self.editor = self.editor, None
            self._edit_wide = False
            self._adding = None

            ed.hide()
            ed.deleteLater()
        else:
            self.commit_edit()

        self.setFocus()
        self.viewport().update()

    def commit_edit(self) -> None:
        ed, self.editor = self.editor, None
        self._edit_wide = False

        if ed is None:
            return

        text = ed.text()

        # Hidden now, not when the deferred delete comes round: until then it
        # sat over the chip it had just rewritten, the old text in the box
        # and the new one on the chip beside it.
        ed.hide()
        ed.deleteLater()
        if self._adding:
            self._commit_added(text)
            self.viewport().update()
            return

        line, voice, k = self._edit_at
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls) or text == g.syls[k].text:
            return

        self.will_edit.emit()

        before = len(g.syls)
        said = ops.set_text(self.doc, line, voice, k, text) or "edited"
        said = self._auto_cut(line, voice, k, len(g.syls) - before) or said

        if 0 <= line < len(self.doc.lines):
            ln = self.doc.lines[line]

            if voice and 0 < voice <= len(ln.bg) and not ln.bg[voice - 1].syls:
                del ln.bg[voice - 1]

                said = "empty ad-lib removed"

            if not ln.lead.syls and not ln.bg:
                del self.doc.lines[line]

                said = "empty line removed"

        self.edited.emit(said)

    def _auto_cut(self, line: int, voice: int, k: int, added: int):
        """Cut the words just typed into syllables, if the setting is on."""
        ask = self.auto_split(line) if self.auto_split else None
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls):
            return None

        if not ask:
            if ops.hyphens_on() and ops.cut_hyphens(
                    [self.doc.lines[line]], (voice, k, k + max(0, added))):
                return "cut after the hyphen"

            return None

        runs = g.words()
        first = next((w for w, run in enumerate(runs) if k in run), None)
        last = next((w for w, run in enumerate(runs)
                     if k + max(0, added) in run), first)

        if first is None:
            return None

        return ops.syllabify(self.doc, line, voice,
                             list(range(first, (last or first) + 1)), **ask)
