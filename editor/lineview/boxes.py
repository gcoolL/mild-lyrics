"""The little boxes a word or a reading is typed in."""

from __future__ import annotations

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtWidgets import QLineEdit

from ..widgets import dashes


class _WordBox(QLineEdit):
    """The box a word is typed into; it takes Enter so the list does not reopen
    it."""

    done = pyqtSignal(str)

    def __init__(self, *a) -> None:
        super().__init__(*a)
        dashes.watch(self)

    def keyPressEvent(self, ev) -> None:                  # noqa: N802 (Qt name)
        k = ev.key()

        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            ev.accept()
            self.done.emit("keep")
            return

        if k == Qt.Key.Key_Escape:
            ev.accept()
            self.done.emit("cancel")
            return

        super().keyPressEvent(ev)


class _ReadingBox(QLineEdit):
    """The box a reading is typed into. Tab is taken here rather than moving
    the focus, because the next thing to type is the next reading."""

    done = pyqtSignal(str)

    def keyPressEvent(self, ev) -> None:                  # noqa: N802 (Qt name)
        k = ev.key()

        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.done.emit("keep")
        elif k == Qt.Key.Key_Escape:
            self.done.emit("cancel")
        elif k == Qt.Key.Key_Tab:
            self.done.emit("next")
        elif k == Qt.Key.Key_Backtab:
            self.done.emit("back")
        else:
            super().keyPressEvent(ev)

    def event(self, ev) -> bool:                          # noqa: A003
        from PyQt6.QtCore import QEvent

        if ev.type() == QEvent.Type.KeyPress and ev.key() in (
                Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            self.keyPressEvent(ev)
            return True

        return super().event(ev)

    def focusOutEvent(self, ev) -> None:                  # noqa: N802 (Qt name)
        super().focusOutEvent(ev)
        if self.isVisible():
            self.done.emit("keep")
