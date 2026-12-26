"""The moments Spotify says it paused and played (an MPRIS signal), heard
on a thread of their own: a poll knows them only to the quarter second between
two. Without QtDBus, or with no Qt application, nothing is known and the clock
reads as it did. Notes: docs/notes/mild-lyrics/media_controls/mpris_watch.md."""

from __future__ import annotations

import atexit
import threading
import time

PATH = "/org/mpris/MediaPlayer2"
PLAYER = "org.mpris.MediaPlayer2.Player"
PROPS = "org.freedesktop.DBus.Properties"

_lock = threading.Lock()
_heard: dict = {}       # bus name -> Heard, or None where it cannot be


class Heard:
    """What one player has said: its status, and since when (time.monotonic)."""

    def __init__(self) -> None:
        self.said: tuple | None = None      # (status, when), replaced whole

    def status(self, status: str, now: float) -> None:
        if self.said is None or self.said[0] != status:
            self.said = (status, now)

    def turned(self, status: str, at: float) -> float:
        """When the player became `status`, which a reading at `at` found it in. `at` itself
        where it has not been heard to: the signal is a moment behind, or it was so before we came."""
        said = self.said

        return min(at, said[1]) if said is not None and said[0] == status else at


def of(who: str) -> Heard | None:
    """The player's Heard, listening from the first time it is asked for. None: it cannot be."""
    with _lock:
        if who not in _heard:
            _heard[who] = _listen(who)

        return _heard[who]


def _listen(who: str) -> Heard | None:
    try:
        from PyQt6.QtCore import QCoreApplication, QObject, QThread, pyqtSlot
        from PyQt6.QtDBus import QDBusConnection, QDBusMessage
    except ImportError:
        return None

    if QCoreApplication.instance() is None:
        return None

    heard, up, ok = Heard(), threading.Event(), []

    class Ear(QObject):
        @pyqtSlot(QDBusMessage)
        def changed(self, msg) -> None:
            now = time.monotonic()

            try:
                iface, props = msg.arguments()[:2]

                if iface == PLAYER and "PlaybackStatus" in props:
                    heard.status(str(props["PlaybackStatus"]), now)
            except Exception:                           # noqa: BLE001
                pass

    class Listener(QThread):
        def run(self) -> None:
            ear, bus = Ear(), QDBusConnection.sessionBus()      # made here: its slots run here

            try:
                ok.append(bus.connect(who, PATH, PROPS, "PropertiesChanged", ear.changed))
            finally:
                up.set()

            if ok and ok[0]:
                self.exec()

    thread = heard.thread = Listener()

    def stop() -> None:
        thread.quit()
        thread.wait(1000)

    thread.start()
    atexit.register(stop)           # a QThread still running as it is destroyed aborts the process
    up.wait(1.0)
    return heard if ok and ok[0] else None
