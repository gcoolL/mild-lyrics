"""LocalOverlay: the local player where the window expects a transport."""

from __future__ import annotations

from .player import LocalPlayer
from .tags import APP


class LocalOverlay:
    """The window's transport with the local player in front while it is in use."""

    HAND_BACK = 2.0

    def __init__(self, inner, local: LocalPlayer) -> None:
        self.inner, self.local = inner, local
        self.pinned: str | None = None      # "mild", "spotify", a session's name, or None
        self.pin_name = ""
        self.pin_lost = ""                  # set when a pinned player went away (for a toast)
        self.radio = None                   # radio.RadioPlayer once the window has one: in front of both

    def on_air(self) -> bool:
        """A radio station is what the window follows."""
        return self.radio is not None and self.radio.active

    def _session(self):
        """The part that lists every player (bus / media transport / now-playing), if any."""
        for part in (self.inner, getattr(self.inner, "backup", None)):
            if part is not None and hasattr(part, "_sessions"):
                return part

        return None

    def pin(self, who: str | None, name: str = "") -> None:
        """Follow only this player until unpinned: "mild", "spotify", or a session's name."""
        sess, inner = self._session(), self.inner

        if sess is not None:
            sess.pinned = None

        if hasattr(inner, "pin_side"):
            inner.pin_side = None

        self.pinned, self.pin_name, self.pin_lost = who, name if who else "", ""

        if who is None or who == "mild":
            if who == "mild" and self.local.current is not None:
                self.local.active = True

            return

        if self.local.active:
            self.local.stand_down()

        home = getattr(sess, "HOME", "") if sess is not None else ""

        if who == "spotify" or (home and who == home):
            if hasattr(inner, "pin_side"):
                inner.pin_side = "primary"
            elif sess is not None and home:
                sess.pinned = home
        elif sess is not None:
            sess.pinned = who
            sess.who = who

            if hasattr(inner, "pin_side"):
                inner.pin_side = "backup"

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def mine(self) -> bool:
        return self.local.active and self.local.current is not None

    def remote_name(self) -> str:
        """"Mild Lyrics on <device>" while Mild Connect's playing device is followed, else ""."""
        return (self.pin_name or "Mild Connect") if self._remote() is not None else ""

    @property
    def name(self) -> str:
        if self._remote() is not None:
            return self.remote_name()

        return APP if self.mine() or self.on_air() else getattr(self.inner, "name", "")

    @property
    def app(self) -> str:
        # as its sound is named in the mixer (PULSE_PROP application.name), for audio_sink;
        # another device's sound is in no mixer here, so its name matches none
        if self._remote() is not None:
            return self.remote_name().lower()

        return "mild lyrics" if self.mine() or self.on_air() else getattr(self.inner, "app", "spotify")

    @property
    def HAS_VOLUME(self) -> bool:                       # noqa: N802
        if self._remote() is not None:
            return True                                 # Connect carries the device's volume

        return True if self.mine() or self.on_air() else bool(getattr(self.inner, "HAS_VOLUME", False))

    def _remote(self):
        """Mild Connect's playing device, while it is the one pinned: read and steered here, in front of
        everything, so it is followed whatever else this machine can read (no bus, no Spotify)."""
        r = getattr(self, "remote", None)

        return r if r is not None and self.pinned == getattr(r, "WHO", "") else None

    def read(self, want_volume: bool) -> dict:
        r = self._remote()

        if r is not None:
            got = r.transport_reading(want_volume)

            if got is not None:
                return got

            self.pin_lost, self.pinned = self.pin_name or "the other device", None

        if self.pinned not in (None, "mild", "spotify"):
            sess = self._session()

            if sess is not None and sess.pinned is None:
                # the pinned player went away: follow whoever plays again
                self.pin_lost, self.pinned = self.pin_name or "the pinned player", None

                if hasattr(self.inner, "pin_side"):
                    self.inner.pin_side = None

        if self.on_air():
            if not self.radio.playing and self.radio.paused_for() > self.HAND_BACK:
                # the station is paused and something plays elsewhere (the own player too): follow that
                try:
                    got = self.local.reading() if self.mine() else self.inner.read(want_volume)
                except Exception:                            # noqa: BLE001
                    got = None

                if got is not None and got.get("status") == "Playing":
                    self.radio.active = False       # only the flag: this is the clock's thread

                    return got

            return self.radio.reading()

        if self.mine():
            if (self.pinned != "mild" and not self.local.playing()
                    and self.local.paused_for() > self.HAND_BACK):
                # paused here and something started elsewhere: follow that again
                try:
                    got = self.inner.read(want_volume)
                except Exception:                            # noqa: BLE001
                    got = None

                if got is not None and got.get("status") == "Playing":
                    self.local.active = False

                    return got

            return self.local.reading()

        return self.inner.read(want_volume)

    @property
    def holds_seeks(self) -> bool:
        """Its readings say "held" until a seek is heard: the clock waits from the seek on."""
        return self.mine() and not self.on_air()

    def seek(self, seconds: float) -> None:
        if self._remote() is not None:
            self.remote.command("seek", seconds)
            return

        if self.on_air():
            return                              # a live stream has no other place

        if self.mine():
            self.local.tell("seek", seconds)
        else:
            self.inner.seek(seconds)

    def set_volume(self, v: float) -> None:
        if self._remote() is not None:
            self.remote.command("volume", v)
        elif self.on_air():
            self.radio.set_volume(v)
        elif self.mine():
            self.local.tell("volume", v)
        else:
            self.inner.set_volume(v)

    def command(self, name: str) -> None:
        if self._remote() is not None:
            self.remote.command(name)
        elif self.on_air():
            self.radio.command(name)            # PlayPause; the window says a station has no next
        elif self.mine():
            self.local.tell(name)
        else:
            self.inner.command(name)

    def drop(self) -> None:
        self.inner.drop()
