"""The sound sent to a device on the network."""

from __future__ import annotations


from PyQt6.QtCore import QTimer

from .tags import _mono


class Casting:
    """The sound sent to a device on the network."""

    def _swap_player(self, pair, why: str) -> None:
        """Onto another player and output, at the place and in the state this one is in."""
        with self._lock:
            pos, at, on, _length = self._snap

        pos = self._resume_at if self._resume_at is not None else pos + ((_mono() - at) * self.rate if on else 0.0)

        self._blend_drop(why)
        try:
            self._stop()
        except Exception:                                   # noqa: BLE001
            pass

        self.player, self.out = pair
        self._seek = None

        self._apply_volume()
        if self.current is not None and not self._cued:
            with self._lock:
                self._resume_at = max(0.0, pos)             # once it has loaded: carry on from here

            self._load()
            with self._lock:
                self._resume_at = max(0.0, pos)

            if not on:
                QTimer.singleShot(0, self.pause)

        self.changed.emit()

    def cast_to(self, device) -> bool:
        """Play on `device` (cast.Dlna or cast.Chromecast) instead of this computer."""
        from online import cast as CA

        if not self._make():
            return False

        self.cast_stop(quiet=True)
        try:
            lan = CA.Lan(CA.lan_ip(device.host))
        except OSError as e:
            self.failed.emit(f"could not serve the song to {device.name}: {e}")
            return False

        CA._log[0] = self._note

        self.set_rate(1.0)
        self.set_key(0)

        cp = CA.CastPlayer(device, lan, parent=self, meta=lambda: (
            (self.current or {}).get("title", ""), (self.current or {}).get("artist", ""),
            (self.current or {}).get("art", "")))

        cp.set_fx(self.fx if self.fx_on else None)      # the songs rendered through it for the device
        cp.mediaStatusChanged.connect(lambda st, pl=cp: pl is self.player and self._status(st))
        cp.playbackStateChanged.connect(lambda _s, pl=cp: pl is self.player and self._sample())
        cp.positionChanged.connect(lambda _p, pl=cp: pl is self.player and self._sample())
        cp.errorOccurred.connect(lambda _e, why, pl=cp: pl is self.player and self._cast_lost(why))

        self._local_pair, self.cast = (self.player, self.out), (device, lan)

        self._note("local-cast", kind=device.kind, exact=device.exact)
        self._swap_player((cp, CA.CastOut(cp)), "casting")
        return True

    def cast_stop(self, quiet: bool = False) -> None:
        """Back onto this computer, where the device was in the song."""
        if self.cast is None:
            return

        cp = self.player
        pair, self._local_pair, self.cast = self._local_pair, None, None

        self._note("local-cast-end")
        self._swap_player(pair, "casting ended")
        cp.close()                          # the device and the server with it
        cp.deleteLater()
        if quiet:
            self.pause()

    def _cast_lost(self, why: str) -> None:
        """The device stopped answering: the song carries on here, paused, and says why."""
        name = self.cast[0].name if self.cast else "the device"

        self.cast_stop(quiet=True)
        self.failed.emit(f"lost {name}: {why}")
