"""Players on a Mac."""

from __future__ import annotations

import sys
import threading

import noconsole
from media_controls import macplayer as MP
from .session import SessionTransport
from ..song_names import song_from_video, song_key, SONG_MAX
from ..tuning import mono

MAC_PROCS = {
    "spotify": "Spotify", "music": "Music", "safari": "Safari",
    "chrome": "Google Chrome", "msedge": "Microsoft Edge",
    "brave": "Brave Browser", "vivaldi": "Vivaldi", "arc": "Arc",
    "chromium": "Chromium", "opera": "Opera",
}
MAC_EVERY = 0.25        # between two Apple Events asks of one player
MAC_APPS_FOR = 5.0      # the list of open players is kept this long
MR_DOUBT = 3.0          # MediaRemote silent this long while somebody plays: shut, not quiet


class MacTransport(SessionTransport):
    """Whoever is playing on a Mac, through macplayer's three doors; Apple
    Events doors read in the background at MAC_EVERY, MediaRemote inline."""

    LABEL = "macOS"
    HOME = "spotify"
    WHERE = "this Mac"

    def __init__(self, any_player: bool = False, longest: float = SONG_MAX) -> None:
        super().__init__(any_player, longest)

        self._mr = None
        self._mr_shut = False
        self._mr_quiet = 0.0
        self._mr_card: dict | None = None
        self._mr_at = 0.0
        self._slots: dict = {}
        self._apps: list = []
        self._apps_at = 0.0

    @staticmethod
    def usable(any_player: bool = False) -> bool:
        if sys.platform != "darwin":
            return False

        if MP.MediaRemote().ok:
            return True

        return bool(MacTransport._open_apps())

    def _app_of(self, who) -> str:
        return str(who or self.HOME)

    @staticmethod
    def _rank(who) -> int:
        """Spotify first, then the other music player, then the browsers.

        The same order as everywhere else and for the same reason: what is
        playing in a music player was chosen in one.
        """
        who = str(who)

        return 0 if who == MacTransport.HOME else 1 if who == "music" else 2

    @staticmethod
    def _open_apps() -> list:
        """The players that are running, off `ps` (System Events would raise a
        consent prompt)."""
        try:
            got = noconsole.run(["ps", "-Ao", "comm="], capture_output=True,
                                text=True, timeout=3.0)
        except Exception:                                   # noqa: BLE001
            return []

        lines = (got.stdout or "")
        out = []

        for key, proc in MAC_PROCS.items():
            if f"/{proc}.app/" in lines or lines.endswith(f"/{proc}") \
                    or f"/{proc}\n" in lines:
                out.append(key)

        return out

    def _running(self) -> list:
        now = mono()

        if now - self._apps_at > MAC_APPS_FOR:
            self._apps_at = now
            self._apps = self._open_apps()

        return self._apps

    def _sessions(self) -> list:
        out = []
        who = (self._card() or {}).get("who") or ""

        if who:
            out.append(who)

        if self._mr_shut or self._doubted():
            out += [w for w in self._running() if w not in out]

        return sorted(out, key=self._rank)

    def _doubted(self) -> bool:
        """Whether MediaRemote has been quiet long enough to be suspected."""
        return bool(self._mr_quiet
                    and mono() - self._mr_quiet > MR_DOUBT)

    def _card(self) -> dict | None:
        """MediaRemote's now-playing card, at most once per sampler tick.

        None where the framework is shut or said nothing. The distinction it
        cannot draw -- shut versus silent -- is drawn by _read_one, which
        notices somebody else playing while this says nobody is.
        """
        if self._mr_shut or sys.platform != "darwin":
            return None

        if self._mr is None:
            self._mr = MP.MediaRemote()

            if not self._mr.ok:
                self._mr_shut = True

                return None

        now = mono()

        if now - self._mr_at < MAC_EVERY / 4.0:
            return self._mr_card

        self._mr_at = now
        got = self._mr.read()

        if got:
            self._mr_quiet = 0.0
            got = dict(got, who=self._mr.who() or "")
        else:
            self._mr_quiet = self._mr_quiet or now

        self._mr_card = got or None

        return self._mr_card

    def _slot(self, who: str) -> dict | None:
        """The last thing that player said, and a fetch for the next one.

        Never blocks. The first ask for a player comes back empty and the
        reading after it has an answer -- which costs one sampler tick at the
        moment a new player is picked up, and nothing at all thereafter.
        """
        now = mono()
        slot = self._slots.get(who)

        if slot is None:
            slot = self._slots[who] = {"got": None, "at": 0.0, "busy": False}

        if not slot["busy"] and now - slot["at"] >= MAC_EVERY:
            slot["busy"] = True

            threading.Thread(target=self._refill, args=(who, slot),
                             daemon=True).start()

        return slot["got"]

    @staticmethod
    def _ask(who: str) -> dict | None:
        return (MP.music_app(who) if who in MP.MUSIC_APPS
                else MP.browser(who) if who in MP.BROWSERS else None)

    def _refill(self, who: str, slot: dict) -> None:       # pragma: no cover
        try:
            slot["got"] = self._ask(who)
        except Exception:                                   # noqa: BLE001
            slot["got"] = None
        finally:
            slot["at"] = mono()
            slot["busy"] = False

    def _read_one(self, want_volume: bool, who=None) -> dict:
        who = str(who or self.who)
        card = self._card()
        got = card if card and card.get("who") == who else None

        if got is None:
            got = self._slot(who)

            if got is not None and card is not None and self._doubted():
                if got.get("playing"):
                    self._mr_shut = True

        if got is None:
            raise RuntimeError(f"{who} is not playing anything that can be read")

        return self._shape(got, who)

    def _shape(self, got: dict, who: str) -> dict:
        title, artist = got.get("title") or "", got.get("artist") or ""

        if who != self.HOME and who != "music":
            title, artist = song_from_video(title, artist)

        tid = song_key(title, artist) if title else None
        at = mono()
        status = "Playing" if got.get("playing") else "Paused"
        raw = float(got.get("pos") or 0.0)

        return {
            "tid": tid, "status": status,
            "pos": max(0.0, self._tick(who, tid, raw, at, status)),
            "at": at,
            "volume": None,
            "who": who,
            "grain": self._grain(who),
            "kind": str(got.get("kind") or ""),
            "meta": self._worn({
                "title": title, "artist": artist,
                "album": got.get("album") or "",
                "art": self._cover(tid, got),
                "length": max(0.0, float(got.get("length") or 0.0)),
                "url": got.get("url") or "",
            }, tid),
        }

    def _cover(self, tid, got: dict) -> str:
        """The cover as an address. A browser gives one; MediaRemote gives
        bytes (_keep_cover)."""
        if got.get("art"):
            return str(got["art"])

        raw = got.get("art_bytes") or b""

        if not tid or not raw:
            return ""

        if tid in self._art:
            return self._art[tid]

        return self._keep_cover(tid, raw, "mac")

    def _tell(self, what: str, who=None) -> None:
        who = who or self.who
        app = MP.MUSIC_APPS.get(who) or ""

        if not app or not what:
            raise RuntimeError(f"{self._app_of(who)} cannot be controlled from here")

        if MP.run_script(f'tell application "{app}" to {what}\n"ok"') != "ok":
            raise RuntimeError(f"{self._app_of(who)} would not take that")

    def _pause(self, who) -> None:
        self._tell("pause", who)

    def seek(self, seconds: float) -> None:
        with self._gate:
            self._tell(f"set player position to {max(0.0, float(seconds)):.3f}")
            self._clocks.pop(self.who, None)

            slot = self._slots.get(self.who)

            if slot:
                slot["at"] = 0.0

    def set_volume(self, v: float) -> None:
        raise NotImplementedError("no player on a Mac publishes a volume here")

    def command(self, name: str) -> None:
        with self._gate:
            self._tell({"PlayPause": "playpause", "Next": "next track",
                        "Previous": "previous track"}.get(name, ""))
