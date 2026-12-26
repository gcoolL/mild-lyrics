"""Whether anything online answers, and what happens when it does again."""

from __future__ import annotations

import os

from PyQt6.QtCore import QTimer

import stream_source as SS
from .common import NET_POLL, NET_RETRIES, NET_RETRY, NET_WATCH


class Online:
    """Whether anything online answers, and what happens when it does again."""

    # ------------------------------------------------------------ nothing online answered
    def when_online(self, then, offline: str, gave_up: str) -> None:
        """Nothing online answered: see whether there is a connection at all. Offline, say
        so and run `then` once it is back; connected, the sources failed, so try again a
        few times. Never a queue made out of nothing."""
        self._net_then, self._net_say = then, (offline, gave_up)

        self.net.ask()

    def net_watch(self) -> None:
        """The connection check behind Offline's auto: every NET_POLL while down, NET_WATCH up."""
        if self.v.held():
            return                          # (told() starts it)

        if self.v.home_offline == "auto" or (self.v.home_offline == "on" and self.v.home_offline_words):
            self.net.ask()

        self._net_watch.start(int((NET_POLL if not self.net_ok else NET_WATCH) * 1000))

    def here_isrc(self, isrc: str, length: float = 0.0) -> dict | None:
        """The file on this computer that is this recording by its ISRC (its tag, or the song
        Identify songs found), and as long as `length` to DURATION_SLACK when one is given."""
        isrc = (isrc or "").upper()

        if not isrc:
            return None

        for t in self.lib.tracks:
            if t.get("path") and (t.get("isrc") or "").upper() == isrc and (
                    not length or not t.get("ms") or abs(t["ms"] / 1000.0 - length) <= SS.DURATION_SLACK) \
                    and os.path.isfile(t["path"]):
                return t

        return None

    def on_net(self, up: bool) -> None:
        if up != self.net_ok:
            self.net_ok = up

            if self.v.home_offline != "off":
                self._net_watch.start(int((NET_POLL if not up else NET_WATCH) * 1000))
                self.offline_changed()
        elif not up and self.offline:
            self.player.went_offline()          # (a song failed since: the next one here)

        then = self._net_then

        if then is None:
            self.net_down = False

            return

        if not up:
            if not self.net_down:
                self.net_down = True

                self.say(self._net_say[0])
                self.v.update()

            QTimer.singleShot(int(NET_POLL * 1000), self.net.ask)
            return

        self._net_then = None

        if self.net_down:                                    # back online: ask everything again
            self.net_down = False
            self._net_tries = 0

            self.spot.fails.clear()
            self.dz.fails.clear()
            self.yt.fails.clear()
            self.v.update()
            then()
            return

        self._net_tries += 1
        if self._net_tries > NET_RETRIES:
            self._net_tries = 0

            self.say(self._net_say[1])
            return

        if self._net_tries == 1:
            self.say("The song sources are not answering: trying again shortly")

        QTimer.singleShot(int(NET_RETRY * 1000), then)
