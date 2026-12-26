"""SessionTransport: a player read through the system's media controls."""

from __future__ import annotations

import statistics
import threading

import lyric_sources as LS
import plugins as PL
from ..artwork import ART_DIR
from ..song_names import looks_like_a_song, song_key, SONG_MAX, watchable
from ..tuning import mono

MPRIS_BUS = "org.mpris.MediaPlayer2."
SPOTIFY_BUS = MPRIS_BUS + "spotify"
BRIDGE_PLAYERS = ("plasma-browser-integration",)

STILL_FOR = 2.0         # a clock that plays and stands still this long does not say where it is
LOOK_EVERY = 0.5        # between two looks at who else plays

# How long another player has to have stopped before the window goes back to
# Spotify. Spotify is where the window lives; anything else is followed while
# it plays, and a player that has stopped is not one to sit on. Not at once:
# a seek over the bus reads not-Playing for a round, and a pause of a few
# seconds is somebody coming straight back.
HOME_AFTER = 5.0

# How often a window that started without Spotify's debug port asks for it
# again -- see watch_port. The same as BackupTransport.RETRY.
PORT_LOOK_MS = 5000
SMTC_CARRY = 10.0       # Windows: a position written this long ago is still a clock, whatever the length
SMTC_LIST_FOR = 1.0     # ...and its list of players is kept this long
VET_AGAIN = 5.0         # before a held-back track is looked up again


class NothingPlaying(RuntimeError):
    """No player here has a song to hand over: not a fault, so BackupTransport
    does not stand off."""


class SessionTransport:
    """Whoever is playing, off a service that knows every player (bus, SMTC,
    macOS): choosing, vetting, renaming, stepped and frozen clocks,
    dressing."""

    LABEL = "player"
    HOME = ""
    HOLD = 3.0
    HAS_VOLUME = False
    WHERE = "this machine"

    def __init__(self, any_player: bool = False, longest: float = SONG_MAX) -> None:
        self.any_player = bool(any_player)
        self.longest = float(longest)
        self.who = self.HOME
        self._ports: dict = {}
        self._no_getall: set = set()     # MPRIS players GetAll failed on
        self._looked = 0.0
        self.vetting = False
        self.subs_videos = False         # a browser's YouTube video is held for its subtitles
        self.pending: dict | None = None
        self._swept = False
        self._ok: dict = {}
        self._dressed: dict = {}
        self._held: dict | None = None
        self._clocks: dict = {}
        self.trouble = ""
        self._last: dict | None = None
        self._here: dict | None = None
        self._gate = threading.RLock()
        self._playing_at = 0.0
        self.pinned = None          # a player the user pinned: followed whatever plays elsewhere
        self._art: dict = {}        # tid -> the address of a cover that came as bytes
        self._ident_first: tuple | None = None      # (path, since when) of the song being identified

    def __init_subclass__(cls, **kw) -> None:
        """Every platform's transport also lists the players plugins offer
        (api.player, "plugin:<id>"): docs/notes/mild-lyrics/plugins.md."""
        super().__init_subclass__(**kw)
        for name in ("_sessions", "_read_one", "_app_of", "_rank",
                     "seek", "command", "set_volume"):
            own = cls.__dict__.get(name)

            if own is not None and not getattr(own, "_plugin_aware", False):
                setattr(cls, name, _with_plugin_players(name, own))

    def _plugin_reading(self, who: str, want_volume: bool) -> dict:
        """A plugin's player in `_read_one`'s shape; its clock runs from when
        its last word was heard."""
        got = PL.players().get(who)

        if got is None:
            raise RuntimeError(f"{who} is not playing")

        got, waiting = self._identified(got)
        title, artist = got["title"], got["artist"]
        tid = None if waiting else song_key(title, artist)
        now = mono()
        pos = got["pos"] + (max(0.0, now - got["at"]) if got["playing"] else 0.0)

        if got["length"]:
            pos = min(pos, got["length"])

        card = self._worn({
            "title": title, "artist": artist, "album": got["album"],
            "album_artist": got["album_artist"], "art": got["art"],
            "length": got["length"], "url": got["url"],
        }, tid)
        worn = self._dressed.get(tid) or {}
        same = LS._album_of(got["album"])

        if got["art"] and worn.get("art") and not (same and LS._album_of(worn.get("album") or "") == same):
            card["art"] = got["art"]    # the card is another release: the player's cover; same album: the catalogue's

        return {"tid": tid, "status": "Playing" if got["playing"] else "Paused",
                "pos": pos, "at": now,
                "volume": got["volume"] if want_volume else None,
                "who": who, "grain": 0.0, "clocked": got["playing"],
                "kind": "music", "meta": card}

    def _identified(self, got: dict) -> tuple[dict, bool]:
        """A plugin player's song as Identify songs found it, as local files are; and
        whether it is still being asked about (no track for up to IDENT_WAIT)."""
        ident = PLAYER_IDENT

        if not got.get("identify") or not got.get("path") or ident is None:
            return got, False

        t = {"path": got["path"], "mt": got["mt"], "ms": got["length"] * 1000.0,
             "title": got["title"], "artist": got["artist"], "album": got["album"],
             "tag_art": bool(got["art"])}
        seen = ident.overlay(t)

        if seen is not t:
            return dict(got, title=seen["title"], artist=seen["artist"],
                        album=seen.get("album") or got["album"], art=seen.get("art") or got["art"]), False

        ident.want(t, now=True)

        first = self._ident_first

        if first is None or first[0] != t["path"]:
            first = self._ident_first = (t["path"], mono())

        from local_player import LocalPlayer

        return got, ident.pending(t) and mono() - first[1] < LocalPlayer.IDENT_WAIT

    def _sessions(self) -> list:
        """Every player the service knows about, best first."""
        raise NotImplementedError

    def _read_one(self, want_volume: bool, who=None) -> dict:
        """One reading off one session, in the shape `read` returns."""
        raise NotImplementedError

    def _forget(self, who) -> None:
        """Drop whatever was being held for this session. It has gone."""
        self._ports.pop(who, None)
        self._no_getall.discard(who)

    def _app_of(self, who) -> str:
        """The player's own short name: spotify, firefox, mpv."""
        return str(who or "")

    @staticmethod
    def _rank(who) -> int:
        """Which of two sessions saying the same thing to believe. Low wins."""
        return 0

    def drop(self) -> None:
        with self._gate:
            self._ports.clear()

    @property
    def name(self) -> str:
        if self.who == self.HOME:
            return self.LABEL

        return f"{self.LABEL}: {self.app}"

    @property
    def app(self) -> str:
        """Whose sound is playing, for audio_sink.

        What the platform's mixer files a playback stream under, near enough
        to match on -- see audio_sink, which needs to know whose sound to
        follow now that it is not always Spotify's.
        """
        return self._app_of(self.who or self.HOME)

    def read(self, want_volume: bool) -> dict:
        with self._gate:
            if self.pinned is not None:
                return self._read_pinned(want_volume)

            if not self.any_player:
                return self._read_one(want_volume, self.HOME)

            return self._read_any(want_volume)

    def quiet(self) -> list:
        """Pause Spotify and the player followed here, where they play: Mild Lyrics is about to
        play itself. Anything else (a video in a tab) plays on. The names of those paused."""
        with self._gate:
            followed = self.pinned or (self.who if self.any_player else self.HOME)

            return self._pause_those((self.HOME, followed), songs=True)

    def quiet_all(self) -> list:
        """Pause everything that plays, not only Spotify and the followed player: Exclusive mode
        holds the device, and the rest would play on unheard. The names of those paused."""
        with self._gate:
            try:
                return self._pause_those(self._sessions())
            except Exception:                               # noqa: BLE001
                return []

    def _pause_those(self, whos, songs: bool = False) -> list:
        """Whichever of these players plays (`songs`: a song) paused, under the gate; their names."""
        out, held = [], self._held

        for who in dict.fromkeys(whos):
            if not who or who in PL.VIRTUAL:        # (Mild Connect's device pauses itself)
                continue

            try:
                got = self._read_one(False, who)

                if got.get("status") != "Playing" or (songs and not self._worth(got)):
                    continue

                if str(who).startswith(PLUGIN_WHO):
                    PL.player_command(who, "PlayPause")
                else:
                    self._pause(who)

                out.append(self._app_of(who))
            except Exception:                               # noqa: BLE001
                continue                                    # not running, or it will not be told

        self._held = held           # _worth holds back what it would not follow: nobody asked here

        return out

    def _pause(self, who) -> None:
        """Pause this one player (never a toggle: it may have stopped since it was read)."""
        raise NotImplementedError

    def _read_pinned(self, want_volume: bool) -> dict:
        """Only the pinned player, playing or paused; nobody else is looked at.

        A pinned player that has gone (closed, tab shut) is unpinned here, and
        the next reading follows whoever plays again."""
        who = self.pinned
        self.who = who

        try:
            got = self._read_one(want_volume, who)
        except Exception:                                   # noqa: BLE001
            self._forget(who)
            try:
                gone = who not in self._sessions()
            except Exception:                               # noqa: BLE001
                gone = True

            if gone:
                self.pinned = None

            raise NothingPlaying(f"the pinned player ({self._app_of(who)}) is not answering")

        self._held = None

        if self._worth(got):
            self._last = got

            return got

        if self._held is not None:
            self.pending = self._held

        if self._last is not None and self._last.get("who") == who:
            return dict(self._last, status="Paused", at=mono())

        raise NothingPlaying(f"{self._app_of(who)} is not playing a song")

    def _read_any(self, want_volume: bool) -> dict:
        """A reading off whichever player is worth following: the followed one
        first; others only when it stops, at LOOK_EVERY."""
        self._held = None
        self._swept = False
        got = None

        try:
            got = self._read_one(want_volume)
        except Exception:                                   # noqa: BLE001
            self._forget(self.who)

        self._here = got
        now = mono()

        if got is not None and got["status"] == "Playing":
            self._playing_at = now

        if (got is not None and got["status"] != "Playing"
                and now - self._playing_at < self.HOLD and self._worth(got)):
            self._last = got

            return got

        if got is None or got["status"] != "Playing" or not self._worth(got):
            other = self._look(want_volume)

            if other is not None:
                got = other
            elif self._swept:
                got = self._home(want_volume, got, now)
        elif self._rank(self.who) > 1:
            better = self._look(want_volume, outrank=True)

            if better is not None:
                got = better

        if self._held is not None:
            self.pending = self._held
        elif self._swept:
            self.pending = None

        if got is not None and self._worth(got):
            self._last = got

            return got

        if self._last is not None:
            return dict(self._last, status="Paused", at=mono())

        raise NothingPlaying(f"no player on {self.WHERE} is playing a song")

    def _home(self, want_volume: bool, got: dict | None, now: float):
        """Back to Spotify once whatever was followed has stopped for
        HOME_AFTER or gone, checked at LOOK_EVERY; not off a player keeps_paused is true of."""
        if (not self.HOME or self.who == self.HOME or keeps_paused(got)
                or now - self._playing_at < HOME_AFTER):
            return got

        try:
            home = self._read_one(want_volume, self.HOME)
        except Exception:                                   # noqa: BLE001
            return got

        self.who = self.HOME

        return home

    def _worth(self, got: dict) -> bool:
        """Whether a reading is one to hand over: a song (looks_like_a_song,
        not for the music player) and, when vetting, cleared; uncleared ones
        wait in `pending`."""
        who = got.get("who")

        if who == self.HOME:
            return True

        if str(who).startswith(PLUGIN_WHO):     # a music player someone installed: no vetting
            return True

        app = self._app_of(who)
        song = looks_like_a_song(got.get("meta") or {}, app, self.longest,
                                 str(got.get("kind") or ""))

        # Not a song, but a YouTube video: held like an unvetted song, and
        # let through once its subtitles are found (LyricsView.want_subs).
        if not song and not (self.subs_videos
                             and watchable(app, got.get("meta") or {})):
            return False

        if not self._moving(got):
            return False

        tid = got.get("tid")

        if tid in self._ok or (song and not self.vetting):
            return True

        if got.get("status") == "Playing" and self._held is None and tid:
            self._held = {"tid": tid, "meta": dict(got.get("meta") or {}),
                          "who": who, "app": app, "video": not song}

        return False

    def _tick(self, who, tid, pos: float, at: float, status: str) -> float:
        """Where the song is, from a player that steps: a changed answer is a
        fresh anchor, a repeat carries the last anchor forward at 1x (up to
        STILL_FOR)."""
        was = self._clocks.get(who)

        if (status != "Playing" or was is None or was["tid"] != tid
                or abs(pos - was["raw"]) > 1e-6):
            gaps = (was or {}).get("gaps") or []

            if (was is not None and status == "Playing"
                    and was["tid"] == tid and was["at"]):
                gaps = (gaps + [at - was["at"]])[-8:]

            self._clocks[who] = {"raw": pos, "at": at, "tid": tid, "gaps": gaps}

            return pos

        return pos + min(max(0.0, at - was["at"]), STILL_FOR)

    def _grain(self, who) -> float:
        """The player's resolution in seconds, or 0 where it is not known yet."""
        gaps = (self._clocks.get(who) or {}).get("gaps") or []

        return statistics.median(gaps) if len(gaps) >= 3 else 0.0

    def _moving(self, got: dict) -> bool:
        """Whether this player's clock has been seen to move while it claims to
        play."""
        who = got.get("who")

        if got.get("status") != "Playing" or got.get("clocked"):
            return True

        was = self._clocks.get(who)

        # The song already up, at 0 and never seen to move, is a mirror of
        # it (KDE Connect relaying the phone's Spotify), not it starting.
        if (was is not None and was["raw"] == 0.0 and not was.get("gaps")
                and self._same_song(got)):
            return False

        if was is None or got["at"] - was["at"] < STILL_FOR:
            if was is not None:
                self.trouble = ""

            return True

        app = self._app_of(who) or str(who)
        self.trouble = f"{app} is playing but will not say where — not following it"

        return False

    def _same_song(self, got: dict) -> bool:
        """Whether another player's reading names the song this one is on."""

        def key(card):
            return (LS._key(card.get("title") or ""),
                    LS._key(card.get("artist") or ""))

        mine = (got.get("meta") or {})

        if not mine.get("title"):
            return False

        for seen in (self._here, self._last):
            if (seen is not None and seen.get("who") != got.get("who")
                    and key(seen.get("meta") or {}) == key(mine)):
                return True

        return False

    def dress(self, tid: str, extra: dict) -> None:
        """Fill in what the player left out; the cover and the name are
        replaced (see LyricsView.on_card for when renaming is allowed)."""
        keep = {k: v for k, v in (extra or {}).items() if v not in ("", None)}

        if not keep:
            return

        if len(self._dressed) > 256:
            self._dressed.clear()

        self._dressed[tid] = keep

    def allow(self, tid: str) -> None:
        """This track is a song; stop holding it back.

        Said by the window once a provider has words for it. Kept per track
        rather than per player: the next thing in the same tab is a fresh
        question, which is the point.
        """
        self._ok.pop(tid, None)

        self._ok[tid] = True

        while len(self._ok) > 256:
            self._ok.pop(next(iter(self._ok)))

        if (self.pending or {}).get("tid") == tid:
            self.pending = None

        self._looked = 0.0

    def _keep_cover(self, tid: str, raw: bytes, maker: str) -> str:
        """A cover handed over as bytes, written into the art cache once per song: its
        address there, or ""."""
        url = ""

        if raw:
            try:
                ART_DIR.mkdir(parents=True, exist_ok=True)

                path = ART_DIR / f"{maker}-{tid}.img"

                path.write_bytes(raw)

                url = path.as_uri()
            except Exception:                               # noqa: BLE001
                url = ""

        if len(self._art) > 256:
            self._art.clear()

        self._art[tid] = url

        return url

    def _look(self, want_volume: bool, outrank: bool = False) -> dict | None:
        """Whoever else is playing a song, or None.

        `outrank` narrows it to the players worth leaving this one FOR, which
        is how a browser hands over to the desktop's bridge mid-song. See
        _rank.
        """
        now = mono()

        if now - self._looked < LOOK_EVERY:
            return None

        self._looked = now
        self._swept = True

        try:
            names = self._sessions()
        except Exception:                                   # noqa: BLE001
            return None

        for who in names:
            if who == self.who or (outrank
                                   and self._rank(who) >= self._rank(self.who)):
                continue

            try:
                got = self._read_one(want_volume, who)
            except Exception:                               # noqa: BLE001
                self._forget(who)
                continue

            if got["status"] == "Playing" and self._worth(got):
                self.who = who

                return got

        return None

    def _worn(self, card: dict, tid) -> dict:
        """The card with whatever dress() was told about the track on it."""
        extra = self._dressed.get(tid)

        if not extra:
            return card

        out = dict(card)

        for key, value in extra.items():
            if key in ("art", "title", "artist") or not out.get(key):
                out[key] = value

        return out


PLUGIN_WHO = "plugin:"
PLAYER_IDENT = None     # local_identify.Identifier for plugin players' files (LyricsView makes it)


def keeps_paused(got: dict | None) -> bool:
    """Whether a paused reading keeps the window until something else plays: a music player
    followed through its plugin, while it is still there. A paused browser tab does not."""
    who = str((got or {}).get("who") or "")

    return who.startswith(PLUGIN_WHO) and who not in PL.VIRTUAL and who in PL.players()


def _with_plugin_players(name: str, own):
    """`own` (a SessionTransport method) with plugins' players in front: listed
    first, read and driven through plugins/, ranked above all but Spotify."""
    if isinstance(own, staticmethod):              # _rank
        inner = own.__func__

        def rank(who):
            return 1 if str(who).startswith(PLUGIN_WHO) else inner(who)

        rank._plugin_aware = True

        return staticmethod(rank)

    def mine(who) -> bool:
        return str(who or "").startswith(PLUGIN_WHO)

    if name == "_sessions":
        def wrapped(self):
            theirs = [w for w in PL.players() if self.any_player or self.pinned == w]

            return theirs + own(self)
    elif name == "_read_one":
        def wrapped(self, want_volume, who=None):
            who = who or self.who

            if mine(who):
                return self._plugin_reading(who, want_volume)

            return own(self, want_volume, who)
    elif name == "_app_of":
        def wrapped(self, who):
            if mine(who):
                got = PL.players().get(who)

                return got["app"] if got else str(who)[len(PLUGIN_WHO):]

            return own(self, who)
    else:                                           # seek, command, set_volume
        def wrapped(self, value):
            if mine(self.who):
                if name == "command":               # PlayPause / Next / Previous
                    PL.player_command(self.who, value)
                else:                               # seek seconds / volume 0-1
                    PL.player_command(self.who, "seek" if name == "seek"
                                      else "volume", value)

                self._clocks.pop(self.who, None)
                return None

            return own(self, value)

    wrapped._plugin_aware = True
    wrapped.__name__, wrapped.__doc__ = own.__name__, own.__doc__

    return wrapped


for _method in ("_sessions", "_read_one", "_app_of", "_rank"):    # for what subclasses inherit
    setattr(SessionTransport, _method,
            _with_plugin_players(_method, SessionTransport.__dict__[_method]))
