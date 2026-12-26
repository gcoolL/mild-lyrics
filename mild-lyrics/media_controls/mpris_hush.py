"""A pause of Spotify's that is silent at once. Told to pause over the bus it plays on
for 0.26 s; its volume acts within a block (~20 ms). So: volume to 0, pause, and as it
says Paused its place is put back to where it was pressed and the volume to what it was,
all unheard. Notes: docs/notes/mild-lyrics/media_controls/mpris_hush.md."""

from __future__ import annotations

import json
import pathlib
import subprocess
import threading
import time

MOST = 1.0              # s at most that it is left at volume 0: it says Paused after ~0.26
TAIL = 0.05             # s after Paused that the last of it may still be in the output
SETTLE = 0.5            # s after the volume is back in which a reading may still say 0
SILENT = 0.01           # a volume under this is silent already: nothing to do, or to put back

_going: set = set()     # threads that still have a volume to put back


def sounds_here() -> bool:
    """Whether Spotify's sound comes from this computer: playing on a phone (Spotify Connect) it
    says Playing on the bus too, and its volume is the phone's. ~15 ms; not known is no."""
    try:
        got = subprocess.run(("pactl", "-f", "json", "list", "sink-inputs"),
                             capture_output=True, text=True, timeout=0.3)

        return any(not row.get("corked", True)
                   and "spotify" in str((row.get("properties") or {}).get("application.name")).lower()
                   for row in json.loads(got.stdout or "[]"))
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return False


class Hush:
    """One such pause. The calls are the transport's (made under its gate)."""

    def __init__(self, set_volume, pause, place, where: float, volume: float, left: pathlib.Path) -> None:
        self._set, self._place, self._left = set_volume, place, left
        self.where: float | None = where    # None: it has been sent elsewhere since
        self.volume = float(volume)         # to put back: what the slider shows meanwhile
        self.began, self.back = time.monotonic(), None

        try:
            left.parent.mkdir(parents=True, exist_ok=True)
            left.write_text(json.dumps({"volume": self.volume}), encoding="utf-8")
        except OSError:
            pass

        try:
            set_volume(0.0)
            pause()
        except Exception:
            self.end()
            raise

    @property
    def on(self) -> bool:
        return self.back is None

    def end(self) -> None:
        """The volume back, once."""
        if self.back is None:
            self._set(self.volume)          # raises where the player is gone: the file stays for the next start

            self.back = time.monotonic()

            try:
                self._left.unlink(missing_ok=True)
            except OSError:
                pass

    def shows(self, volume: float) -> float:
        """What a volume read from the player is to be taken for."""
        if self.on or (volume <= SILENT and time.monotonic() - self.back < SETTLE):
            return self.volume

        return volume

    def follow(self, heard, gate) -> None:
        """Wait for Paused on a thread of its own, then put everything back."""

        def run() -> None:
            try:
                paused = False

                while self.on and not paused and time.monotonic() - self.began < MOST:
                    said = heard.said
                    paused = said is not None and said[0] == "Paused" and said[1] >= self.began

                    if not paused:
                        time.sleep(0.004)

                with gate:
                    if self.on and paused and self.where is not None:
                        try:
                            self._place(self.where)
                        except Exception:                   # noqa: BLE001
                            pass

                if paused and self.on:
                    time.sleep(TAIL)

                for _ in range(5):
                    with gate:
                        try:
                            self.end()
                            return
                        except Exception:                   # noqa: BLE001
                            pass

                    time.sleep(0.1)
            finally:
                _going.discard(threading.current_thread())

        t = threading.Thread(target=run, name="hush")

        _going.add(t)
        t.start()


def finish() -> None:
    """Before the process ends without waiting for threads: no Spotify is left at 0."""
    for t in list(_going):
        t.join(MOST + 0.6)


def left_over(left: pathlib.Path, volume: float, set_volume) -> None:
    """At the start: a pause cut off by a crash left Spotify at 0, if it still is."""
    try:
        was = float(json.loads(left.read_text(encoding="utf-8"))["volume"])
    except (OSError, ValueError, KeyError, TypeError):
        return

    if volume <= SILENT < was <= 1.0:
        set_volume(was)

    left.unlink(missing_ok=True)
