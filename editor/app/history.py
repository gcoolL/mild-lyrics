"""Undo."""

from __future__ import annotations

from .. import model as M, ops, settings
from ..saving import history as H


class History:
    """Undo."""

    # ----------------------------------------------------------------- undo
    def do(self, said: str | None, *, structural: bool = True) -> None:
        """Finish an edit: remember it, redraw it, and show it in the player."""
        if said is None:
            if self._undo:
                self._undo.pop()

            return

        self.dirty = True

        said += self._hiss_recheck()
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
        self._hiss_mids = []

        if not self._undo:
            self.say("nothing to undo")
            return

        self._redo.append(M.snapshot(self.doc))
        H.put_away(self._redo)
        if self._back_in_time(self._undo.pop(), "undone"):
            return

        self.dirty = True

        self.refresh()
        self.say("undone")
        self._relearn()

    def _back_in_time(self, snap, said: str) -> bool:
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

        self.dirty = True

        self.refresh(relayout=False)
        self.say(said)
        self._relearn()
        return True

    def redo(self) -> None:
        self._hiss_mids = []

        if not self._redo:
            return

        self._undo.append(M.snapshot(self.doc))
        H.put_away(self._undo)
        if self._back_in_time(self._redo.pop(), "redone"):
            return

        self.dirty = True               # saved between the undo and this, it was not

        self.refresh()
        self.say("redone")
        self._relearn()
