"""Spotify and the interpreters this starts."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QFont, QFontMetricsF
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout,
)

import noconsole
from media_controls.spotify_dom import connect as _connect


def _named_exe(role: str) -> str:
    """The interpreter named for `role` in Task Manager (procname.py), or this one."""
    try:
        import procname

        return procname.exe(role)
    except Exception:                                       # noqa: BLE001
        return sys.executable


def connect(port: int, match: str | None = None):
    """spotify_dom.connect as a function that raises instead of exiting, since
    it is called from the GUI thread where SystemExit would end the window."""
    try:
        return _connect(port, match)
    except SystemExit as e:
        raise ConnectionError(str(e) or "Spotify's debug port is not answering")


def spotify_running() -> bool:
    """Whether a Spotify process is up, whatever started it."""
    try:
        if os.name == "nt":
            got = noconsole.run(["tasklist", "/FI", "IMAGENAME eq Spotify.exe",
                                 "/NH"], capture_output=True, text=True,
                                timeout=5)

            return "spotify.exe" in (got.stdout or "").lower()

        name = "Spotify" if sys.platform == "darwin" else "spotify"
        got = subprocess.run(["pgrep", "-x", name], capture_output=True,
                             timeout=5)

        return got.returncode == 0
    except Exception:                                    # noqa: BLE001
        return False


class PortHelp(QDialog):
    """How to put the debug-port flag in Spicetify's config, step by step.

    The path is a link and says so; the flag sits in its own box with a Copy
    button beside it. Shown without blocking: the lyrics go on underneath.
    """

    def __init__(self, flag: str, path: str, flags: str, view) -> None:
        super().__init__(view)

        self.view = view

        self.setWindowTitle("Spotify's debug port is off")
        self.setFixedWidth(max(560, round(QFontMetricsF(self.font()).horizontalAdvance("M") * 46)))

        box = QVBoxLayout(self)

        box.setSpacing(10)

        head = QLabel("<b>Spotify's debug port flag is not set.</b><br>"
                      "Mild Lyrics reads Spotify through it — without it the "
                      "search, the queue and the visualiser are missing and "
                      "the timing is rougher.")

        head.setWordWrap(True)
        box.addWidget(head)

        box.addWidget(self._wrapped("<b>1.</b> Open Spicetify's config file "
                                    "(click the path):"))

        where = pathlib.Path(path) if path else None
        link = self._wrapped(f'<a href="file">{self._breakable(path)}</a> '
                             f'&nbsp;(opens its folder)'
                             if path else "run <code>spicetify -c</code> to "
                             "find it")

        link.setTextFormat(Qt.TextFormat.RichText)
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.setToolTip("Opens the folder the file is in")
        link.linkActivated.connect(lambda _h: self._open(where.parent))

        row = QHBoxLayout()

        row.addWidget(link, 1)
        if where is not None:
            opener = QPushButton("Open file")

            opener.clicked.connect(lambda: self._open(where))
            row.addWidget(opener)

        box.addLayout(row)

        box.addWidget(self._wrapped("<b>2.</b> On the line that starts with "
                                    "<code>spotify_launch_flags</code>, add "
                                    "this (click Copy):"))

        row = QHBoxLayout()
        edit = QLineEdit(flag)

        edit.setReadOnly(True)
        edit.setFont(QFont("monospace"))
        edit.setToolTip("Copyable")
        row.addWidget(edit, 1)

        copy = QPushButton("Copy")

        copy.clicked.connect(lambda: (QApplication.clipboard().setText(flag),
                                      copy.setText("Copied ✓")))
        row.addWidget(copy)
        box.addLayout(row)

        now = flags or "(nothing yet)"
        note = self._wrapped(f"If the line already has flags, put a "
                             f"<code>|</code> between them. It says now: "
                             f"<code>{self._breakable(now)}</code>")

        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(note)

        last = self._wrapped("<b>3.</b> Save it, close Spotify, and run "
                             "<code>spicetify auto</code> — or turn on "
                             "<i>Open Spotify</i> under Player and let Mild "
                             "Lyrics start it.")

        box.addWidget(last)
        box.addStretch(1)

        bottom = QHBoxLayout()
        self.never = QCheckBox("Don't show this again")

        bottom.addWidget(self.never)
        bottom.addStretch(1)

        done = QPushButton("Close")

        done.clicked.connect(self.close)
        bottom.addWidget(done)
        box.addLayout(bottom)
        self.resize(self.width(), max(200, box.heightForWidth(self.width())))

    @staticmethod
    def _wrapped(html: str) -> QLabel:
        """A label that wraps instead of running off the window's edge."""
        got = QLabel(html)

        got.setWordWrap(True)
        got.setTextFormat(Qt.TextFormat.RichText)
        return got

    @staticmethod
    def _breakable(text: str) -> str:
        """Allow a line break after | , and / -- the flags and the path have
        no spaces, so without these they cannot wrap at all."""
        import html as _html

        out = _html.escape(text)

        for ch in ("|", ",", "/"):
            out = out.replace(ch, ch + "&#8203;")

        return out

    @staticmethod
    def _open(path) -> None:
        if path is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(noconsole.real_path(path)))

    def closeEvent(self, ev) -> None:                    # noqa: N802 (Qt name)
        if self.never.isChecked():
            self.view.port_hint = False

        super().closeEvent(ev)


def _linux_spotify_env() -> dict:
    """How Spotify runs here, for the spotify-env row: Flatpak or Snap (read off
    its processes' command lines), and PulseAudio's or PipeWire's server and
    default sink (pactl info)."""
    out: dict = {"flatpak": False, "snap": False, "exe": ""}

    try:
        for d in os.listdir("/proc"):
            if not d.isdigit():
                continue

            try:
                with open(f"/proc/{d}/cmdline", "rb") as fh:
                    raw = fh.read()
            except OSError:
                continue

            first = raw.split(b"\0", 1)[0]

            if b"spotify" not in first.lower() and b"com.spotify.Client" not in raw:
                continue

            out["flatpak"] = out["flatpak"] or b"/app/extra" in raw or b"com.spotify.Client" in raw
            out["snap"] = out["snap"] or b"/snap/" in raw

            if not out["exe"] and b"spotify" in first.lower():
                out["exe"] = first.decode("utf-8", "replace")[:160]
    except Exception as e:                                  # noqa: BLE001
        out["proc_error"] = repr(e)[:120]

    try:
        info = subprocess.run(["pactl", "info"], capture_output=True, text=True, timeout=2).stdout

        for line in info.splitlines():
            key, _, val = line.partition(":")

            if key.strip() in ("Server Name", "Default Sink", "Default Sample Specification"):
                out[key.strip().lower().replace(" ", "_")] = val.strip()
    except Exception as e:                                  # noqa: BLE001
        out["pactl_error"] = repr(e)[:120]

    return out


def _allows(session, what: str) -> bool:
    """Whether the session says it will take this instruction (a yes or a
    message)."""
    try:
        c = session.get_playback_info().controls

        return bool({"PlayPause": c.is_pause_enabled or c.is_play_enabled,
                     "Next": c.is_next_enabled,
                     "Previous": c.is_previous_enabled}.get(what, True))
    except Exception:                                       # noqa: BLE001
        return True
