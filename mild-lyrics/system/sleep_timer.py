"""The sleep timer: pause whatever is playing after some minutes, or when this song ends."""

from __future__ import annotations

import math
import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

CHOICES = ["off", "15 min", "30 min", "45 min", "60 min", "end of song"]
SONG = "end of song"
FADE = 6.0          # s Mild Lyrics' own player fades out over (other players keep their own volume)


def minutes_of(choice: str) -> float:
    return float(choice.split()[0]) if choice.endswith(" min") else 0.0


class SleepTimer(QObject):
    """`view` is the window: its clock says what plays, its local_player is faded and stopped."""
    changed = pyqtSignal()

    def __init__(self, view, now=time.monotonic) -> None:
        super().__init__(view)

        self.v, self.now = view, now
        self.choice = "off"
        self.until: float | None = None
        self._song: tuple | None = None        # the song "end of song" was asked on
        self._said = ""
        self._tick = QTimer(self, interval=250, timeout=self.tick)

    def _local(self):
        return getattr(self.v, "local_player", None)

    def _own(self) -> bool:
        """Mild Lyrics' own player is the one playing."""
        lp = self._local()

        return lp is not None and lp.active and lp.playing()

    def _playing_song(self) -> tuple:
        meta = getattr(self.v.clock, "meta", None) or {}

        return (str(meta.get("title") or ""), str(meta.get("artist") or ""))

    def set(self, choice: str) -> None:
        self._release()

        self.choice = choice if choice in CHOICES else "off"
        self.until = self._song = None

        if self.choice == SONG:
            self._song = self._playing_song()
            lp = self._local()

            if lp is not None and self._own():
                lp.stop_after = True
        elif self.choice != "off":
            self.until = self.now() + 60.0 * minutes_of(self.choice)

        if self.choice == "off":
            self._tick.stop()
        else:
            self._tick.start()

        self.changed.emit()

    def _release(self) -> None:
        lp = self._local()

        if lp is not None:
            lp.stop_after = False

            lp.set_fade(1.0)

    def left(self) -> float | None:
        return None if self.until is None else max(0.0, self.until - self.now())

    def said(self) -> str:
        """The row's value: what is left, not what was picked."""
        left = self.left()

        if left is None:
            return self.choice

        return f"{math.ceil(left / 60)} min left" if left >= 60 else "under a minute left"

    def tick(self) -> None:
        if self.choice == SONG:
            lp = self._local()

            if lp is not None and lp.slept:
                lp.slept = False

                self._done()                     # the player stopped itself at the song's end
            elif not self._own() and self._playing_song() != self._song:
                self._pause()                    # another player: paused as its next song starts
                self._done()
            elif lp is not None:
                lp.stop_after = self._own()
        elif self.until is not None:
            left = self.until - self.now()
            lp = self._local()

            if lp is not None and self._own():
                lp.set_fade(max(0.0, min(1.0, left / FADE)))

            if left <= 0:
                self._pause()
                self._done()

        if self.said() != self._said:
            self._said = self.said()

            self.changed.emit()

    def _pause(self) -> None:
        if self._own():
            self._local().pause()
        elif self.v.clock.status == "Playing":
            self.v.clock.command("PlayPause")

    def _done(self) -> None:
        self._release()

        self.choice, self.until, self._song = "off", None, None

        self._tick.stop()
        self.changed.emit()
