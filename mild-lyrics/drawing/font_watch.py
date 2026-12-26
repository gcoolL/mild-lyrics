"""Text drawn as boxes: a long-running process can lose its fonts.

2026-12-10, 00:36: the player had been up a day, through a sleep, a hibernate
with Linux booted in between, and three screen changes ending in an HDMI
replug. It then drew every new piece of text as hollow squares: lyrics, title,
artist, the pill. The HUD and the time labels still drew. Each square is Qt's
last-resort engine (QFontEngineBox), which it uses only when the font database
finds nothing at all for a request. A fresh process on the same machine at the
same moment drew the same strings in Outfit, so the break lived inside the
process. It also grew about 2 MB a second at 1.5 cores until restarted. What
broke inside Qt was not found; only a restart was seen to mend it.

check() asks three cheap things (about 0.2 ms together; nothing kept):
  * whether the font database still lists any family;
  * whether the lyric font, the very QFont the window draws with, still
    measures as a font (a box engine cached during a passing failure stays);
  * whether the same families at a pixel size this process has not asked for,
    so no cached engine answers, still find a font: new lookups still work.
A box is one em wide and one em tall for every character; an "i" in any real
font is far narrower than its line is tall (0.18 in Outfit and Segoe UI).
Measured on a process with no fonts at all (offscreen, an empty font folder):
exactly the squares in the screenshots, family '' and i == height.

Watch checks every CHECK_S, and SCREEN_DELAY_S after a screen comes, goes or
changes under the window. Only a change counts: fonts that never worked in this
process (a headless run) are logged once and left alone. Broken twice in a row,
at least CONFIRM_S apart (a display change can be half done), it calls
`restart`, at most once per AGAIN_S counting the process before (the note): if
a fresh process is just as broken, the trouble is the system's fonts, and
restarting again would only stop the music.
"""

from __future__ import annotations

import json
import os
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QFont, QFontDatabase, QFontMetricsF

CHECK_S = 30.0
SCREEN_DELAY_S = 3.0
CONFIRM_S = 1.5
AGAIN_S = 600.0
BOX_SHARE = 0.9                  # an "i" this wide for its line's height is a box
FRESH_PX = (1000, 9000)          # sizes asked once each in turn; nothing draws this big
NOTE_ENV = "MILD_FONTS_RESTARTED"
NOTE_FRESH_S = 180.0             # older: inherited by some later start, not this restart's

_asked = [0]


def boxed(font: QFont) -> bool:
    """Whether `font` resolves to Qt's box engine: every character a square."""
    fm = QFontMetricsF(font)
    h = fm.height()

    return h > 0 and fm.horizontalAdvance("iiiiiiii") / 8.0 >= BOX_SHARE * h


def check(font: QFont | None, families: list[str]) -> str:
    """'' while text can be drawn; otherwise what failed."""
    if not QFontDatabase.families():
        return "no font families"

    if font is not None and boxed(font):
        return "the lyric font is a box"

    lo, hi = FRESH_PX
    fresh = QFont()

    fresh.setFamilies([f for f in families if f] or [QFont().family()])
    fresh.setPixelSize(lo + _asked[0] % (hi - lo))
    _asked[0] += 1
    if boxed(fresh):
        return "new font lookups find nothing"

    return ""


def leave_note(**state) -> None:
    """For the process `restart` starts: why, when, and what to come back to."""
    os.environ[NOTE_ENV] = json.dumps({**state, "at": time.time()})


def taken_note() -> dict | None:
    """The note a font restart left this process, taken out of the environment
    so programs this one starts do not see it; None if there is none or it is
    stale."""
    raw = os.environ.pop(NOTE_ENV, "")

    if not raw:
        return None

    try:
        note = json.loads(raw)
    except ValueError:
        return None

    if not isinstance(note, dict) or time.time() - float(note.get("at") or 0) > NOTE_FRESH_S:
        return None

    return note


class Watch:
    """The checks on a timer, on the window's thread. `font` and `families` are
    asked each time (the font setting can change); `restart(why)` is called once."""

    def __init__(self, parent, font, families, restart, log, last_restart: float | None = None):
        self.font, self.families, self.restart, self.log = font, families, restart, log
        self.last_restart = last_restart
        self.suspect, self.suspect_at, self.done, self.told = "", 0.0, False, False
        why = self._why()
        self.worked = not why

        if why:
            self.log("never", why=why)

        self.timer = QTimer(parent, interval=int(CHECK_S * 1000), timeout=self.look)

        self.timer.start()

    def _why(self) -> str:
        try:
            return check(self.font(), self.families())
        except Exception as e:                          # noqa: BLE001
            return f"check failed: {e!r}"

    def soon(self, *_args) -> None:
        """A screen came, went or changed: look once it has settled."""
        QTimer.singleShot(int(SCREEN_DELAY_S * 1000), self.look)

    def look(self) -> None:
        if self.done:
            return

        why = self._why()
        now = time.monotonic()

        if not why:
            if self.suspect:
                self.log("back", was=self.suspect)

            self.suspect, self.worked = "", True

            return

        if not self.worked:
            return

        if not self.suspect:
            self.suspect, self.suspect_at = why, now

            self.log("suspect", why=why)
            QTimer.singleShot(int(CONFIRM_S * 1000) + 100, self.look)
            return

        if now - self.suspect_at < CONFIRM_S:
            return

        if self.last_restart is not None and time.time() - self.last_restart < AGAIN_S:
            if not self.told:
                self.told = True

                self.log("lost-again", why=why,
                         since_restart=round(time.time() - self.last_restart))

            return

        self.done = True

        self.timer.stop()
        self.log("lost", why=why)
        self.restart(why)
