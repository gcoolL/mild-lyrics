"""Players on Linux, over the session bus."""

from __future__ import annotations

import math
import pathlib

import lyric_sources as LS
from media_controls import mpris_hush as HU, mpris_player as MPR, mpris_watch as MW
from .session import BRIDGE_PLAYERS, MPRIS_BUS, SessionTransport, SPOTIFY_BUS
from .spotify_page import MPRIS_REPEAT, MPRIS_REPEAT_NEXT
from ..song_names import song_from_video, song_key, track_id
from ..text_shapes import SL_norm
from ..tuning import EVEN, LANDS, mono, MPRIS


class MprisTransport(SessionTransport):
    """Spotify over the session bus, or with `any_player` every MPRIS player
    (filtered by SessionTransport); adds volume and `_able`."""

    LABEL = "MPRIS"
    HOME = SPOTIFY_BUS
    WHERE = "the session bus"
    HAS_VOLUME = True

    @staticmethod
    def usable(any_player: bool = False) -> bool:
        try:
            import dbus
        except ImportError:
            return False

        try:
            bus = dbus.SessionBus()

            if not any_player:
                # The bus is enough: Spotify asked for here was only taken when it was already
                # running as this started, and Spotify opened after never came through MPRIS
                # unless "Any media player" was on (12-12). Read as nothing playing till it is.
                return True

            return bool(MprisTransport._on(bus))
        except Exception:
            return False

    @staticmethod
    def _spotify(who) -> bool:
        """Spotify's own name on the bus: some builds add ".instance<pid>" to it."""
        who = str(who)

        return who == SPOTIFY_BUS or who.startswith(SPOTIFY_BUS + ".")

    _home_at = 0.0
    _sent = (0.0, 0.0)          # our last seek: to where, when
    _ran: tuple | None = None   # (track, position, when) of the reading before
    _even = EVEN                # readings seen to go on by just the time between them, up to EVEN; 0: in steps
    _stood = (None, 0.0)        # (position, since when) as the reading before had it

    def read(self, want_volume: bool) -> dict:
        if not self.any_player and self.pinned is None and mono() - self._home_at > 2.0:
            self._home_at = mono()

            try:
                found = next((n for n in self._sessions() if self._spotify(n)), None)
            except Exception:                               # noqa: BLE001
                found = None

            if found and found != self.HOME:
                if self.who == self.HOME:
                    self.who = found

                self.HOME = found                           # this one's own, not the class's

        got = self._dated(super().read(want_volume))

        if self._hush is not None and got.get("volume") is not None:
            got["volume"] = self._hush.shows(float(got["volume"]))

        return got

    def _dated(self, got: dict) -> dict:
        """Spotify's reading with the moment it became what "status" says, by its signal
        ("turned", Clock._at_rest), and whether its position stands still ("held")."""
        who = str(got.get("who") or "")
        heard = MW.of(who) if self._spotify(who) else None

        if heard is None:
            return got

        at, status = float(got["at"]), str(got.get("status"))
        got["turned"], got["pause_now"] = heard.turned(status, at), self.pause_now

        if not self._hush_looked:
            self._hush_looked = True

            self._hush_left()

        if self._stands(who, got, at, got["turned"]):
            got["pos"], got["held"] = self._clocks[who]["raw"], True

        return got

    def _stands(self, who: str, got: dict, at: float, turned: float) -> bool:
        """Spotify starting its sound over -- a seek, a song opened, repeat switched off: it says
        Playing and its position stands still 0.02-0.18 s, then runs from there with the sound
        (recorded 2026-12-15, 35 times). Not a player that answers in steps (_tick): that one has
        caught up with the time it stood. It stands through most of a song's last second too, the
        sound going on."""
        last = self._clocks.get(who) or {}
        raw, since, tid = last.get("raw"), last.get("at") or 0.0, got.get("tid")
        was, self._ran = self._ran, (tid, raw, at)
        (stood, began), self._stood = self._stood, (raw, since)

        if got.get("status") != "Playing" or raw is None:
            return False

        if was is not None and was[0] == tid and 0.0 < at - was[2] < 0.3 \
                and abs(raw - was[1] - (at - was[2])) < 0.005:
            self._even = min(self._even + 1, EVEN)

        length = float((got.get("meta") or {}).get("length") or 0.0)

        if length and raw > length - 2.0:
            return False

        if was is not None and was[0] == tid and was[1] == stood and raw != stood \
                and was[2] - began > 0.04 and abs(raw - stood - (at - began)) < 0.03:
            self._even = 0

        to, when = self._sent

        return (when > 0.0 and abs(raw - to) < 0.002 and at - max(when, turned) < LANDS
                or self._even >= EVEN and 0.012 < at - since < LANDS)

    @staticmethod
    def _rank(who: str) -> int:
        """Which of two players saying the same thing to believe: Spotify, then
        the desktop bridge, then the players."""
        if MprisTransport._spotify(who):
            return 0

        name = who[len(MPRIS_BUS):]

        return 1 if any(name.startswith(b) for b in BRIDGE_PLAYERS) else 2

    @staticmethod
    def _on(bus) -> list[str]:
        """Every player on the bus, best first."""
        names = sorted(str(n) for n in bus.list_names()
                       if str(n).startswith(MPRIS_BUS) and str(n) not in MPR.OWN)

        return sorted(names, key=MprisTransport._rank)

    def _sessions(self) -> list[str]:
        import dbus

        return self._on(dbus.SessionBus())

    def _app_of(self, who) -> str:
        """The player's own name, as the bus spells it: spotify, firefox, mpv."""
        return str(who or SPOTIFY_BUS)[len(MPRIS_BUS):].split(".")[0]

    def _ifaces(self, who: str = ""):
        """Cached proxies -- poll() runs 4x/second and re-resolving the bus
        object each time is pure D-Bus round-trip for no gain."""
        import dbus

        who = who or self.who

        if who not in self._ports:
            obj = dbus.SessionBus().get_object(who, "/org/mpris/MediaPlayer2")
            self._ports[who] = (dbus.Interface(obj, "org.freedesktop.DBus.Properties"),
                                dbus.Interface(obj, MPRIS))

        return (dbus, *self._ports[who])

    def _read_one(self, want_volume: bool, who=None) -> dict:
        who = who or self.who
        _, props, _ = self._ifaces(who)

        if who in self._no_getall:
            return self._read_gets(props, want_volume, who)

        try:
            began = mono()
            got = props.GetAll(MPRIS)
            at = began + (mono() - began) / 2

            if all(k in got for k in ("Metadata", "Position", "PlaybackStatus")):
                return self._read_all(got, at, want_volume, who)
        except Exception:                                   # noqa: BLE001
            pass

        one = self._read_gets(props, want_volume, who)

        # Only now: a player that was just closed answers neither, and was then read a
        # property at a time, with no shuffle or repeat, for as long as this window ran.
        self._no_getall.add(who)

        return one

    def _read_all(self, got, at: float, want_volume: bool, who) -> dict:
        """One GetAll: every field from one moment, in one round trip (0.15ms
        against 0.44 for the four Gets it replaces, on Spotify, 2026-10-16)."""
        card, tid = self._song_of(got["Metadata"], who)
        status = str(got["PlaybackStatus"])
        pos = self._tick(who, tid, float(got["Position"]) / 1e6, at, status)
        vol = None

        if want_volume:
            try:
                vol = float(got["Volume"])
            except Exception:                               # noqa: BLE001
                vol = None

        # Optional in MPRIS: a player without them has no shuffle or repeat button.
        shuffle = bool(got["Shuffle"]) if "Shuffle" in got else None
        repeat = MPRIS_REPEAT.get(str(got["LoopStatus"])) if "LoopStatus" in got else None

        return {"tid": tid, "status": status, "pos": pos, "at": at,
                "volume": vol, "who": who, "grain": self._grain(who),
                "shuffle": shuffle, "repeat": repeat,
                "meta": self._worn(card, tid)}

    def _read_gets(self, props, want_volume: bool, who) -> dict:
        """The same reading a property at a time, for players without GetAll."""

        def position() -> tuple[float, float]:
            """The position and the middle of the bus call that asked for it."""
            began = mono()
            got = float(props.Get(MPRIS, "Position")) / 1e6

            return got, began + (mono() - began) / 2

        m = props.Get(MPRIS, "Metadata")
        card, tid = self._song_of(m, who)
        pos, at = position()
        status = str(props.Get(MPRIS, "PlaybackStatus"))
        pos = self._tick(who, tid, pos, at, status)
        card = self._worn(card, tid)
        grain = self._grain(who)
        vol = None

        if want_volume:
            try:
                vol = float(props.Get(MPRIS, "Volume"))
            except Exception:
                vol = None

        again, then = self._song_of(props.Get(MPRIS, "Metadata"), who)

        if then != tid:
            card, tid = self._worn(again, then), then
            pos, at = position()
            pos = self._tick(who, tid, pos, at, status)

        return {
            "tid": tid, "status": status, "pos": pos, "at": at, "volume": vol,
            "who": who,
            "grain": grain,
            "meta": card,
        }

    @staticmethod
    def _song_of(meta, who: str) -> tuple[dict, str | None]:
        """The card cleaned at the edge (song_from_video) and the id to key it
        by: Spotify's, else made from the cleaned words."""
        meta = meta or {}
        title = str(meta.get("xesam:title", ""))
        artist = ", ".join(str(x) for x in meta.get("xesam:artist", []) or [])
        spotify = MprisTransport._spotify(who)

        if not spotify:
            title, artist = song_from_video(title, artist)

        card = {
            "title": title, "artist": artist,
            "artists": ([str(x) for x in meta.get("xesam:artist", []) or [] if str(x).strip()]
                        if spotify else []),
            "album": str(meta.get("xesam:album", "")),
            "album_artist": ", ".join(
                str(x) for x in meta.get("xesam:albumArtist", []) or []),
            "art": str(meta.get("mpris:artUrl", "")),
            "length": float(meta.get("mpris:length", 0) or 0) / 1e6,
            "url": str(meta.get("xesam:url", "")),
        }

        if spotify:
            return card, track_id(meta)

        return card, (song_key(title, artist) if title else None)

    def _grain(self, who) -> float | None:
        """As the others', but None where it is not known yet (_step_floor):
        any player can be on the bus, the ones that answer once a second too."""
        return super()._grain(who) or None

    def _moved(self, who) -> None:
        """A seek was sent: its next answer is a fresh anchor, whatever it is.
        How coarsely it answers is its habit and is kept: forgotten, every
        resume after a seek read a step of it as a leap (2026-12-15)."""
        was = self._clocks.get(who)

        if was is not None:
            was["raw"], was["at"] = math.inf, 0.0

    CAN = {"Next": "CanGoNext", "Previous": "CanGoPrevious",
           "PlayPause": "CanPause", "seek": "CanSeek"}

    def _able(self, what: str) -> str:
        """Which player to tell for something the followed one may not do: one
        on the same thing (address or card) that can."""
        import dbus

        flag = self.CAN.get(what)

        if not flag:
            return self.who

        def asks(who: str):
            return self._ifaces(who)[1]

        try:
            if bool(asks(self.who).Get(MPRIS, flag)):
                return self.who
        except Exception:                                   # noqa: BLE001
            return self.who

        try:
            mine = asks(self.who).Get(MPRIS, "Metadata") or {}
            names = self._on(dbus.SessionBus())
        except Exception:                                   # noqa: BLE001
            return self.who

        for who in names:
            if who == self.who or self._spotify(who):
                continue

            try:
                props = asks(who)

                if not bool(props.Get(MPRIS, flag)):
                    continue

                theirs = props.Get(MPRIS, "Metadata") or {}
            except Exception:                               # noqa: BLE001
                self._ports.pop(who, None)
                continue

            if self._same_thing(mine, theirs):
                return who

        raise RuntimeError(f"{self.app} will not {what.lower()}")

    @staticmethod
    def _same_thing(mine, theirs) -> bool:
        """Whether two players are describing one piece of playback."""
        here = str((mine or {}).get("xesam:url", ""))
        there = str((theirs or {}).get("xesam:url", ""))

        if here and there:
            return here == there

        a = SL_norm(str((mine or {}).get("xesam:title", "")))
        b = SL_norm(str((theirs or {}).get("xesam:title", "")))

        return bool(a and b) and (a in b or b in a)

    def seek(self, seconds: float) -> None:
        with self._gate:
            who = self._able("seek")
            dbus, props, player = self._ifaces(who)
            trackid = props.Get(MPRIS, "Metadata")["mpris:trackid"]
            self._sent = (max(0.0, float(seconds)), mono())

            if self._hush is not None:
                self._hush.where = None

            player.SetPosition(trackid, dbus.Int64(int(max(0.0, seconds) * 1e6)))
            self._moved(who)
            self._moved(self.who)

    def set_volume(self, v: float) -> None:
        with self._gate:
            if self._hush is not None and self._hush.on:
                self._hush.volume = float(v)            # goes there as the pause ends

                return

            dbus, props, _ = self._ifaces()

            props.Set(MPRIS, "Volume", dbus.Double(v))

    _hush: HU.Hush | None = None        # the last pause of pause_now
    _hush_looked = False

    @staticmethod
    def _hush_file() -> pathlib.Path:
        return LS.CACHE_DIR.parent / "spotify-hushed.json"

    def _hush_left(self) -> None:
        try:
            if self._hush_file().exists():
                dbus, props, _ = self._ifaces()

                HU.left_over(self._hush_file(), float(props.Get(MPRIS, "Volume")),
                             lambda v: props.Set(MPRIS, "Volume", dbus.Double(v)))
        except Exception:                               # noqa: BLE001
            pass

    def pause_now(self, place_now) -> float | None:
        """Spotify paused and silent at once, to go on from where it was, which is returned (asked
        of `place_now` at that moment; mpris_hush). None: an ordinary pause is to be sent."""
        heard = MW.of(self.who) if self._spotify(self.who) else None

        if heard is None or not HU.sounds_here():
            return None

        with self._gate:
            if self._hush is not None and self._hush.on:
                return None

            dbus, props, player = self._ifaces(self.who)
            volume = float(props.Get(MPRIS, "Volume"))

            if volume <= HU.SILENT:                     # muted already, or by this window for the editor
                return None

            track = props.Get(MPRIS, "Metadata")["mpris:trackid"]

            def place(to: float) -> None:
                if props.Get(MPRIS, "Metadata")["mpris:trackid"] == track:
                    player.SetPosition(track, dbus.Int64(int(max(0.0, to) * 1e6)))

            where = place_now()
            self._hush = HU.Hush(lambda v: props.Set(MPRIS, "Volume", dbus.Double(v)), player.Pause,
                                 place, where, volume, self._hush_file())

            self._hush.follow(heard, self._gate)

        return where

    def command(self, name: str) -> None:
        with self._gate:
            if self._hush is not None and self._hush.on and name not in ("Shuffle", "Repeat"):
                # Pressed again before Spotify had stopped: heard again, and from where it is now.
                self._hush.where = None

                self._hush.end()
                if name == "PlayPause":
                    self._ifaces(self.who)[2].Play()    # it still says Playing: PlayPause is a guess
                    return

            if name in ("Shuffle", "Repeat"):
                # Properties, not methods: flipped from what the player says now.
                dbus, props, _ = self._ifaces()

                if name == "Shuffle":
                    props.Set(MPRIS, "Shuffle", dbus.Boolean(not bool(props.Get(MPRIS, "Shuffle"))))
                else:
                    now = str(props.Get(MPRIS, "LoopStatus"))

                    props.Set(MPRIS, "LoopStatus", dbus.String(MPRIS_REPEAT_NEXT.get(now, "None")))

                return

            _, _, player = self._ifaces(self._able(name))

            getattr(player, name)()

    def _pause(self, who) -> None:
        self._ifaces(who)[2].Pause()
