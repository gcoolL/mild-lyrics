"""The player that is read, and the one behind it when Spotify's port is silent."""

from __future__ import annotations

import os
import sys

from ..defaults import DEVICE_APP
from ..event_log import follow_log
from .mac import MacTransport
from .mpris import MprisTransport
from .session import HOME_AFTER, keeps_paused, NothingPlaying
from .spotify_page import CdpTransport
from .windows import SmtcTransport
from ..song_names import SONG_MAX
from ..tuning import mono


class BackupTransport:
    """Primary, with a stand-in while it is down; the primary is retried at an
    interval. `handover` follows whoever is playing instead."""

    RETRY = 5.0
    LOOK = 0.5
    BLIP = 2.0

    def __init__(self, primary, backup, handover: bool = False) -> None:
        self.primary, self.backup = primary, backup
        self.on_backup = False
        self._next_try = 0.0
        self.handover = handover
        self._next_look = 0.0
        self._good: dict | None = None
        self._good_at = 0.0
        self._backup_played = 0.0
        self.primary_err = ""
        self.pin_side: str | None = None     # "primary" or "backup": read that side only

    @property
    def name(self) -> str:
        return self.backup.name if self.on_backup else self.primary.name

    def _primary_said(self, exc=None) -> None:
        """Keep what the primary last failed with, for the Player row: on
        the stand-in, it is the only thing that says why."""
        self.primary_err = "" if exc is None else first_line(exc)

    @property
    def pending(self) -> dict | None:
        """A track one side is holding back, from whichever side has one.

        Asked of both, and normally answered by the one NOT being followed:
        holding a track back is what stops it being followed in the first
        place. See MprisTransport._worth.
        """
        return (getattr(self.backup, "pending", None)
                or getattr(self.primary, "pending", None))

    @property
    def trouble(self) -> str:
        return (getattr(self.backup, "trouble", "")
                or getattr(self.primary, "trouble", ""))

    @property
    def app(self) -> str:
        """Whose sound is playing, for audio_sink."""
        side = self.backup if self.on_backup else self.primary

        return getattr(side, "app", DEVICE_APP)

    @property
    def HAS_VOLUME(self) -> bool:
        """Whether a volume can be set right now, which side by side is not
        the same question as whether either side has one: a slider that works
        until the debug port hiccups and then stops is worse than no slider."""
        return bool(getattr(self.primary, "HAS_VOLUME", False)
                    and getattr(self.backup, "HAS_VOLUME", False))

    def allow(self, tid: str) -> None:
        for side in (self.primary, self.backup):
            if hasattr(side, "allow"):
                side.allow(tid)

        self._next_look = 0.0

    def dress(self, tid: str, extra: dict) -> None:
        for side in (self.primary, self.backup):
            if hasattr(side, "dress"):
                side.dress(tid, extra)

    def drop(self) -> None:
        (self.backup if self.on_backup else self.primary).drop()

    def _io(self, call: str, *a):
        now = mono()

        if self.pin_side is not None:
            # Pinned to one side (a player picked by hand, a plugin's, Mild Connect's): a
            # pause or seek goes there, not to Spotify retried underneath.
            return getattr(self.backup if self.pin_side == "backup" else self.primary, call)(*a)

        if not self.on_backup or (not self.handover and now >= self._next_try):
            try:
                out = getattr(self.primary, call)(*a)
                self.on_backup = False

                self._primary_said()
                return out
            except Exception as exc:
                follow_log("player", "transport-primary-failed",
                           call=call, err=repr(exc)[:200])
                self._primary_said(exc)
                self.primary.drop()

                self.on_backup = True
                self._next_try = now + self.RETRY

        return getattr(self.backup, call)(*a)

    def read(self, want_volume: bool):
        if self.pin_side is not None:
            self.on_backup = self.pin_side == "backup"
            side = self.backup if self.on_backup else self.primary

            try:
                return side.read(want_volume)
            except NothingPlaying:
                raise
            except Exception:
                side.drop()
                raise

        if not self.handover:
            return self._io("read", want_volume)

        return self._follow(want_volume)

    def _follow(self, want_volume: bool):
        """Read whoever is playing; glance at the other side only while this
        one is silent, at most every LOOK. A raise hands over at once."""
        here, there = ((self.backup, self.primary) if self.on_backup
                       else (self.primary, self.backup))
        down = False

        try:
            got = here.read(want_volume)

            if here is self.primary:
                self._primary_said()
        except NothingPlaying:
            got = None
        except Exception as exc:
            follow_log("player", "transport-read-failed",
                       side="backup" if self.on_backup else "primary",
                       err=repr(exc)[:200])
            if here is self.primary:
                self._primary_said(exc)

            here.drop()

            got, down = None, True

        now = mono()

        if got is not None:
            self._good, self._good_at = got, now

            if self.on_backup and got.get("status") == "Playing":
                self._backup_played = now
        elif self._good is not None and now - self._good_at < self.BLIP:
            return self._good

        if got is not None and got.get("status") == "Playing" and not self.on_backup:
            return got

        if (got is not None and got.get("status") == "Playing"
                and now < self._next_look):
            return got

        if now >= self._next_look:
            try:
                other = there.read(want_volume)
            except NothingPlaying:
                other = None
                self._next_look = now + self.LOOK
            except Exception as exc:
                if there is self.primary:
                    self._primary_said(exc)

                there.drop()

                other = None
                self._next_look = now + self.RETRY
            else:
                if there is self.primary:
                    self._primary_said()

                self._next_look = now + self.LOOK

            same = (got is not None and other is not None
                    and other.get("tid") == got.get("tid"))
            playing = other is not None and other.get("status") == "Playing"
            # Spotify is where the window lives when nothing is playing.
            # Off it, only for a stand-in that is playing -- or one that is
            # Spotify itself, read over the bus while the port is shut; a
            # paused video tab is not a reason to leave. Back to it, once the
            # stand-in has stopped for HOME_AFTER, or gone; a plugin's music
            # player keeps the window through a pause (keeps_paused).
            spotify = (not self.on_backup and other is not None
                       and bool(getattr(there, "HOME", ""))
                       and other.get("who") == there.HOME)
            stopped = (self.on_backup and other is not None
                       and (got is None or got.get("status") != "Playing")
                       and not keeps_paused(got)
                       and now - self._backup_played >= HOME_AFTER)

            if (other is not None and not (same and not self.on_backup)
                    and (playing or stopped
                         or (got is None and down
                             and (self.on_backup or spotify)))):
                follow_log("player", "transport-switch",
                           to="backup" if not self.on_backup else "primary",
                           got_tid=(got or {}).get("tid"),
                           got_status=(got or {}).get("status"),
                           other_tid=other.get("tid"),
                           other_status=other.get("status"),
                           other_who=other.get("who"), down=down,
                           stopped=stopped)

                self.on_backup = not self.on_backup

                if self.on_backup and playing:
                    self._backup_played = now

                return other

        if got is None and not down and self._good is not None:
            return dict(self._good, status="Paused", at=now)

        if got is None:
            raise RuntimeError(f"neither {self.primary.name} nor "
                               f"{self.backup.name} is answering")

        return got

    def seek(self, seconds: float) -> None:
        self._io("seek", seconds)

    def set_volume(self, v: float) -> None:
        self._io("set_volume", v)

    def command(self, name: str) -> None:
        self._io("command", name)

    def quiet(self, every: bool = False) -> list:
        """SessionTransport.quiet on both sides: whichever is not followed may be the one playing."""
        out = []

        for side in (self.primary, self.backup):
            try:
                out += side.quiet_all() if every and hasattr(side, "quiet_all") else side.quiet()
            except Exception:                               # noqa: BLE001
                pass

        return out

    def quiet_all(self) -> list:
        return self.quiet(every=True)


def first_line(exc) -> str:
    """An exception as one short line: its message's first, or its name."""
    said = next((ln.strip() for ln in str(exc).splitlines() if ln.strip()), "")
    said = said or exc.__class__.__name__

    return said if len(said) <= 160 else said[:159] + "…"


def port_trouble(port: int) -> str:
    """'' when Spotify's debug port answers, or what it said instead.

    A connect and nothing more, on whatever thread asks: on Windows a port
    nobody is listening on takes a couple of seconds to refuse, which is
    why the window asks from a thread of its own (watch_port).
    """
    t = CdpTransport(port)

    try:
        t._conn()
        return ""
    except Exception as exc:                                # noqa: BLE001
        return first_line(exc)
    finally:
        t.drop()


def session_transport():
    if os.name == "nt":
        return SmtcTransport

    if sys.platform == "darwin":
        return MacTransport

    return MprisTransport


def make_transport(port: int, prefer: str = "auto", any_player: bool = False,
                   longest: float = SONG_MAX):
    """Whichever way in is available: the debug port leads everywhere
    (Spotify's own clock), the platform service stands in; `any_player`
    follows whoever plays."""
    here = session_transport()

    if prefer in ("smtc", "mpris", "macos"):
        pinned = {"smtc": SmtcTransport, "mpris": MprisTransport,
                  "macos": MacTransport}[prefer]

        return pinned(any_player, longest)

    if prefer == "cdp":
        return CdpTransport(port)

    cdp = CdpTransport(port)

    if here.usable(any_player):
        theirs = here(any_player, longest)

        return BackupTransport(cdp, theirs, handover=any_player) \
            if cdp.usable() else theirs

    return cdp
