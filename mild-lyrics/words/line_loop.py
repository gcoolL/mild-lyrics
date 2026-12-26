"""Line loop and A-B repeat: the song goes back to the span's start each time it
reaches its end. Notes: docs/notes/mild-lyrics/words/line_loop.md."""

from __future__ import annotations

import time

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

import lyric_doc as SL
from popups import desktop_strip as DS

LEAD = 0.3          # seconds before the line's first syllable the loop starts
TAIL = 0.15         # ...and after its last one that it turns
SHORT = 0.6         # a span shorter than this is not looped
AWAY = 2.0          # this far outside the span is a seek elsewhere: the loop ends
SETTLE = 0.7        # seconds a player is given to act on a seek before another


def line_span(lines: list, pos: float) -> tuple[float, float] | None:
    """(from, to) of the lead line sung at `pos`, in the lyric's own time."""
    got = DS.state(lines, pos)

    if got is None:
        return None

    ln, nxt = got
    end = SL.last_moment(ln)

    if end is None:
        end = nxt["start"] if nxt is not None else None

    if end is None:
        return None

    if nxt is not None:
        end = min(end + TAIL, max(end, float(nxt["start"])))    # never into the next line's words
    else:
        end += TAIL

    a = max(0.0, float(ln["start"]) - LEAD)

    return (round(a, 3), round(float(end), 3)) if end - a >= SHORT else None


def verdict(a: float, b: float, pos: float) -> str:
    """What a loop over a..b does with the song at `pos`: "", "back" or "end"."""
    if pos < a - AWAY or pos > b + AWAY:
        return "end"

    return "back" if pos >= b else ""


class Loop(QObject):
    """`view` is the window: its position, lines and seek_song are the song."""
    changed = pyqtSignal()

    def __init__(self, view, now=time.monotonic) -> None:
        super().__init__(view)

        self.v, self.now = view, now
        self.span: tuple[float, float] | None = None
        self.mark: float | None = None          # a hand-set start waiting for its end
        self._song = ""
        self._sought = 0.0
        self._tick = QTimer(self, interval=40, timeout=self.tick)

    @property
    def on(self) -> bool:
        return self.span is not None

    def _pos(self) -> float:
        return self.v.position() - self.v.track_offset()

    def _key(self) -> str:
        return str(getattr(self.v.clock, "tid", "") or "")

    def refused(self) -> str:
        """Why nothing can be looped now, or ""."""
        if getattr(self.v.listen, "role", "") == "hear":
            return "listeners follow the sharer: no loop"

        if getattr(self.v.clock.io, "on_air", lambda: False)():
            return "a station cannot be looped"

        return ""

    def start(self, a: float, b: float) -> None:
        self.span, self.mark, self._song, self._sought = (a, b), None, self._key(), 0.0

        self._tick.start()
        self.changed.emit()

    def stop(self) -> None:
        if self.span is None and self.mark is None:
            return

        self.span = self.mark = None

        self._tick.stop()
        self.changed.emit()

    def toggle_line(self) -> str:
        """Loop the line being sung, or stop looping. Returns what to say."""
        if self.on or self.mark is not None:
            self.stop()
            return "loop off"

        why = self.refused()

        if why:
            return why

        if not getattr(self.v, "synced", False):
            return "no timed lyrics to loop a line of"

        span = line_span(self.v.lines, self._pos())

        if span is None:
            return "no line here to loop"

        self.start(*span)
        return "looping this line"

    def toggle_mark(self) -> str:
        """First press sets the start, the second the end, the third stops."""
        if self.on:
            self.stop()
            return "loop off"

        why = self.refused()

        if why:
            return why

        pos = max(0.0, self._pos())

        if self.mark is None or self._song != self._key():
            self.mark, self._song = pos, self._key()

            self.changed.emit()
            return "loop starts here: press again where it ends"

        a, b = sorted((self.mark, pos))

        if b - a < SHORT:
            self.mark = None

            self.changed.emit()
            return "too short to loop"

        self.start(a, b)
        return "looping"

    def tick(self) -> None:
        if self.span is None:
            self._tick.stop()
            return

        if self._key() != self._song or self.refused():
            self.stop()
            return

        if self.now() - self._sought < SETTLE:
            return

        a, b = self.span
        what = verdict(a, b, self._pos())

        if what == "end":
            self.stop()
        elif what == "back":
            self._sought = self.now()

            self.v.seek_song(a + self.v.track_offset())
