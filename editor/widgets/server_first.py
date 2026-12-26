"""Asking before the editor reaches Mild Lyrics' own server; the answer is the player's too (our_server.py)."""

from __future__ import annotations

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QMessageBox

from system import our_server as OS


def open_privacy() -> None:
    """PRIVACY.md, in the browser."""
    QDesktopServices.openUrl(QUrl(OS.PRIVACY))


def server_first(parent) -> bool:
    """Whether the server may be used, asking when it may not yet."""
    if OS.ok():
        return True

    box = QMessageBox(parent)

    box.setWindowTitle(OS.SAYS["title"])
    box.setText(OS.SAYS["title"])
    box.setInformativeText("\n\n".join(OS.SAYS["body"]))

    use = box.addButton(OS.SAYS["yes"], QMessageBox.ButtonRole.AcceptRole)
    leave = box.addButton(OS.SAYS["no"], QMessageBox.ButtonRole.RejectRole)

    more = box.addButton("Privacy…", QMessageBox.ButtonRole.ActionRole)

    more.clicked.disconnect()           # to read before answering: it does not close the question
    more.clicked.connect(open_privacy)
    box.setDefaultButton(leave)
    box.exec()
    if box.clickedButton() is use:
        OS.put(True)
    elif not OS.answer():
        OS.put(False)               # not asked at every start; what needs it asks again

    return OS.ok()


def at_start(win) -> None:
    """Once, where neither program was answered: the shared splits are fetched while words are split."""
    if not OS.answer():
        server_first(win)
