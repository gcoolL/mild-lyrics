"""Players on Windows, through its media controls."""

from __future__ import annotations

import os
import re
import time

from media_controls import win_smtc as WSM
from ..event_log import follow_log
from .session import NothingPlaying, SessionTransport, SMTC_CARRY, SMTC_LIST_FOR
from ..programs import _allows
from ..song_names import song_from_video, song_key, SONG_MAX
from ..sound_devices import (
    _run_async_call, _run_winrt_here, _WINRT, _WINRT_KEPT, THUMB_WAIT, WINRT_FIX,
    winrt_projection, WINRT_WAIT,
)
from ..tuning import mono

AUMID_NAMES = {
    "308046b0af4a39cb": "firefox",
    "e7cf176e110c211b": "firefox",
    "6f193ccc56814779": "firefox",
    "d5bbdc5e5eb9b1bb": "firefox",
    "7458cb0b8b2f1a1b": "waterfox",
}
SPOTIFY_AUMID = "spotify"


class SmtcTransport(SessionTransport):
    """Windows' system media transport: Spotify and the browsers in one list,
    with stamped timelines, a music/video kind and byte covers; no volume or
    track id."""

    LABEL = "Windows media"
    HOME = "spotify"
    WHERE = "Windows' media transport"

    def __init__(self, any_player: bool = False, longest: float = SONG_MAX) -> None:
        super().__init__(any_player, longest)

        self._mgr = None
        self._seen: dict = {}
        self._seen_at = 0.0
        self._prev: dict = {}       # who -> last reading's tid/pos/at/stamp/own length

    @staticmethod
    def _mod():
        """The session manager from whichever projection is whole; raises with
        WINRT_FIX."""
        import importlib

        pkg = winrt_projection()

        if not pkg:
            raise ImportError(WINRT_FIX)

        return importlib.import_module(
            f"{pkg}.windows.media.control"
        ).GlobalSystemMediaTransportControlsSessionManager

    @staticmethod
    def usable(any_player: bool = False) -> bool:
        return os.name == "nt" and bool(winrt_projection())

    # Every WinRT object here is made, used and freed on _WINRT's thread only.
    def read(self, want_volume: bool) -> dict:
        return _WINRT.call(super().read, want_volume, timeout=2 * WINRT_WAIT)

    def seek(self, seconds: float) -> None:
        _WINRT.call(self._seek_here, seconds)

    def command(self, name: str) -> None:
        _WINRT.call(self._command_here, name)

    def quiet(self) -> list:
        return _WINRT.call(super().quiet, timeout=2 * WINRT_WAIT)

    def quiet_all(self) -> list:
        return _WINRT.call(super().quiet_all, timeout=4 * WINRT_WAIT)

    def _pause(self, who) -> None:
        s = self._session(who)

        if s is not None:
            _run_async_call(s.try_pause_async)

    def drop(self) -> None:
        try:
            _WINRT.call(self._drop_here)
        except TimeoutError:
            pass                                # queued: it still runs there once the thread is free

    def _drop_here(self) -> None:
        with self._gate:
            self._ports.clear()

            self._seen, self._seen_at = {}, 0.0

            self._prev.clear()

            self._mgr = None

    def _forget(self, who) -> None:
        """That session would not answer. Take the list again before the next
        one is picked out of it -- it is the list that is wrong, not the
        player, and a stale entry would be chosen straight back."""
        super()._forget(who)

        self._seen_at = 0.0

    @staticmethod
    def _key(aumid: str) -> str:
        """The short name for a session: firefox, chrome, spotify, msedge."""
        got = str(aumid or "").strip()

        if not got:
            return ""

        named = AUMID_NAMES.get(got.lower())

        if named:
            return named

        got = got.split("!")[-1]
        got = re.sub(r"\.exe$", "", got, flags=re.I)
        got = got.split("_")[0]

        return (got.rsplit(".", 1)[-1] or got).lower()

    def _app_of(self, who) -> str:
        return str(who or self.HOME)

    @staticmethod
    def _rank(who) -> int:
        """Spotify first, everybody else level. No bridge here: on Windows the
        browser publishes its own session and there is nothing in front of it
        with a better view of the same page."""
        return 0 if str(who) == SmtcTransport.HOME else 2

    def _manager(self):
        with self._gate:
            if self._mgr is None:
                self._mgr = _run_async_call(self._mod().request_async)

            return self._mgr

    def _live(self) -> dict:
        """Short name -> session for everything open (session objects are fresh
        per call)."""
        now = mono()

        if self._seen and now - self._seen_at < SMTC_LIST_FOR:
            return self._seen

        out: dict = {}

        for s in self._manager().get_sessions():
            try:
                aumid = s.source_app_user_model_id
                key = self._key(aumid)
            except Exception:                               # noqa: BLE001
                continue

            if aumid in WSM.OWN_KEYS or key in WSM.OWN_KEYS:
                continue                                    # Mild Lyrics' own player (win_smtc)

            if key and key not in out:
                out[key] = s

        self._seen, self._seen_at = out, now

        return out

    def _sessions(self) -> list:
        return sorted(self._live(), key=self._rank)

    def _session(self, who=None):
        """The session to read, or None. Spotify-only never falls back to
        whoever else Windows calls current (a browser video, say): only a
        session that is Spotify's own is read."""
        who = who or self.who
        live = self._live()
        got = live.get(str(who))

        if got is not None:
            return got

        if str(who) == self.HOME and not self.any_player:
            for key, s in live.items():
                if SPOTIFY_AUMID in key:
                    return s

            # The list is cached for a moment; a Spotify that has only just
            # opened may be Windows' current session before it is listed.
            cur = self._manager().get_current_session()

            try:
                aumid = str(cur.source_app_user_model_id or "") if cur is not None else ""
            except Exception:                               # noqa: BLE001
                aumid = ""

            if SPOTIFY_AUMID in aumid.lower():
                return cur

        return None

    def _read_one(self, want_volume: bool, who=None) -> dict:
        who = who or self.who
        s = self._session(who)

        if s is None:
            if str(who) == self.HOME and not self.any_player:
                raise NothingPlaying("Spotify is not playing anything Windows knows about")

            raise RuntimeError(f"{who} is not playing anything Windows knows about")

        began = mono()
        info = _run_async_call(s.try_get_media_properties_async)
        tl, pb = s.get_timeline_properties(), s.get_playback_info()
        at = began + (mono() - began) / 2

        try:
            who = self._key(s.source_app_user_model_id) or who
        except Exception:                                   # noqa: BLE001
            pass

        title, artist = info.title or "", info.artist or ""

        if who != self.HOME:
            title, artist = song_from_video(title, artist)

        playing = int(getattr(pb.playback_status, "value",
                              pb.playback_status)) == 4
        start, end = _ticks(tl.start_time), _ticks(tl.end_time)
        raw = max(0.0, _ticks(tl.position) - start)
        tid = song_key(title, artist) if title else None
        anchored = self._tick(who, tid, raw, at, "Playing" if playing else "Paused")
        age = _since(tl.last_updated_time)
        lead = age if playing else 0.0
        stamp = time.time() - age if age >= 0.0 else None
        own = max(0.0, end - start)
        prev = self._prev.get(who)
        same = bool(tid) and prev is not None and prev["tid"] == tid
        # A YouTube ad keeps the video's name but brings its own short timeline.
        ad = same and prev["own"] >= 60.0 and 0.0 < own < min(prev["own"] / 2, 180.0)
        card = self._worn({
            "title": title, "artist": artist,
            "album": info.album_title or "",
            "album_artist": getattr(info, "album_artist", "") or "",
            "art": self._cover(tid, info),
            "length": prev["own"] if ad else own,
            "url": "",
        }, tid)

        if ad:
            self._held_note(who, prev, "ad", raw, own)
            return {"tid": tid, "status": "Paused", "pos": prev["pos"], "at": at,
                    "volume": None, "who": who, "grain": 0.0, "clocked": False,
                    "kind": _kind_of(pb), "meta": card}

        # A stamp inside the track is a clock: players that write the timeline
        # only on play/pause/seek (Firefox) are carried, not dropped. The
        # length is the catalogue's where the session left it at zero.
        length = card["length"]
        blank = own <= 0.0 and raw <= 0.0
        # A blank timeline with no length to bound it is clocked from its write
        # too: Firefox writes on pause, so playing since means no pause since.
        # Left unclocked, its 0 never moved and _moving dropped the tab until
        # Firefox next wrote (a pause, a seek, the next video).
        clocked = 0.0 <= lead and (lead <= SMTC_CARRY or (
            length > 0.0 and raw + lead <= length + 1.0) or (
            blank and playing and length <= 0.0 and lead <= self.longest * 60.0))
        # Same song, nothing new written: carry our own place rather than fall
        # back to the last write (often the video's start). An empty timeline's
        # length is the catalogue's, another cut's, so it bounds nothing.
        stale = (same and stamp is not None and prev["stamp"] is not None
                 and abs(stamp - prev["stamp"]) < 0.25)
        noted, kept = "", None

        if same and prev["clocked"] and (blank or (stale and not playing)):
            kept = prev["pos"] + (at - prev["at"] if playing and prev["playing"] else 0.0)

            if not blank and length > 0.0 and kept > length + 1.0:
                kept = None

        if kept is not None:
            if not clocked or abs(kept - (raw + lead)) > 2.0:
                self._held_note(who, prev, "blank" if blank else "stale", raw, own)

            pos, grain, clocked, noted = kept, 0.0, True, prev.get("noted", "")
        elif clocked:
            pos, grain = raw + lead, 0.0
        else:
            pos, grain = anchored, self._grain(who)

        self._prev[who] = {"tid": tid, "pos": max(0.0, pos), "at": at, "playing": playing,
                           "stamp": stamp, "own": own, "noted": noted,
                           "clocked": clocked}

        return {
            "tid": tid,
            "status": "Playing" if playing else "Paused",
            "pos": max(0.0, pos), "at": at,
            "volume": None,
            "who": who,
            "grain": grain,
            "clocked": clocked and playing,
            "kind": _kind_of(pb),
            **_loops_of(pb),
            "meta": card,
        }

    @staticmethod
    def _held_note(who, prev, why: str, raw: float, own: float) -> None:
        """One follow.log row per hold (ad/blank/stale), not one per reading."""
        if prev.get("noted") == why:
            return

        prev["noted"] = why

        follow_log("player", "smtc-held", app=who, why=why, kept=round(prev["pos"], 2),
                   said=round(raw, 2), own=round(own, 2), was_own=round(prev["own"], 2))

    def _cover(self, tid, info) -> str:
        """The cover as a cached file address, read from the stream once per
        track."""
        if not tid:
            return ""

        if tid in self._art:
            return self._art[tid]

        try:
            raw = _thumb_bytes(info.thumbnail)
        except Exception:                                   # noqa: BLE001
            raw = b""

        return self._keep_cover(tid, raw, "smtc")

    def _seek_here(self, seconds: float) -> None:
        with self._gate:
            s = self._session()

            if s is None:
                raise RuntimeError("nothing to seek")

            _run_async_call(s.try_change_playback_position_async,
                            int(max(0.0, seconds) * 1e7))
            self._clocks.pop(self.who, None)

            p = self._prev.get(self.who)

            if p is not None:       # our own seek is a known place, even on a blank timeline
                p.update(pos=max(0.0, seconds), at=mono(), stamp=None)

    def set_volume(self, v: float) -> None:
        raise NotImplementedError("Windows' media transport carries no volume")

    def _command_here(self, name: str) -> None:
        with self._gate:
            s = self._session()

            if s is None:
                return

            if name in ("Shuffle", "Repeat"):
                pb = s.get_playback_info()

                if name == "Shuffle":
                    _run_async_call(s.try_change_shuffle_active_async,
                                    not bool(pb.is_shuffle_active))
                    return

                mode = pb.auto_repeat_mode
                now = int(getattr(mode, "value", mode) or 0)
                want = SMTC_REPEAT_NEXT.get(now, 0)
                # pywinrt's enums are IntEnums: built back from the int as that type.
                kind = type(mode) if mode is not None and type(mode) is not int else None

                _run_async_call(s.try_change_auto_repeat_mode_async,
                                kind(want) if kind is not None else want)
                return

            call = {"PlayPause": s.try_toggle_play_pause_async,
                    "Next": s.try_skip_next_async,
                    "Previous": s.try_skip_previous_async}.get(name)

            if not call:
                return

            if not _allows(s, name):
                raise RuntimeError(f"{self.app} will not {name.lower()}")

            _run_async_call(call)


def _ticks(value) -> float:
    """Seconds, out of whatever the transport put in a duration field.

    The projection hands these over as timedeltas where it can and as raw
    hundred-nanosecond counts where it cannot, and which of the two you get
    depends on the binding rather than on Windows.
    """
    if value is None:
        return 0.0

    if hasattr(value, "total_seconds"):
        return float(value.total_seconds())

    try:
        return float(value) / 1e7
    except (TypeError, ValueError):
        return 0.0


def _since(stamp) -> float:
    """How long ago the transport wrote that timeline down, in seconds.

    Negative or absurd where the session has not set it -- a player that
    leaves it at zero reports something in 1601 -- so the caller checks the
    answer rather than trusting it. -1.0 says there is no answer at all.
    """
    if stamp is None:
        return -1.0

    try:
        import datetime as _dt

        if hasattr(stamp, "timestamp"):
            now = _dt.datetime.now(stamp.tzinfo or _dt.timezone.utc)

            return (now - stamp).total_seconds()

        secs = float(stamp) / 1e7 - 11644473600.0

        return time.time() - secs
    except Exception:                                       # noqa: BLE001
        return -1.0


def _kind_of(playback) -> str:
    """"music", "video" or "" -- what Windows was told this session is."""
    try:
        got = playback.playback_type

        if got is None:
            return ""

        return {1: "music", 2: "video"}.get(
            int(getattr(got, "value", got)), "")
    except Exception:                                       # noqa: BLE001
        return ""


# Windows' MediaPlaybackAutoRepeatMode: 0 none, 1 the track, 2 the list; the button steps off -> all -> one.
SMTC_REPEAT = {0: "off", 1: "one", 2: "all"}
SMTC_REPEAT_NEXT = {0: 2, 2: 1, 1: 0}


def _loops_of(playback) -> dict:
    """{"shuffle", "repeat"} as a session states them, each None where the
    session does not offer it (no button for it then)."""
    out = {"shuffle": None, "repeat": None}

    try:
        c = playback.controls

        if c.is_shuffle_enabled and playback.is_shuffle_active is not None:
            out["shuffle"] = bool(playback.is_shuffle_active)

        mode = playback.auto_repeat_mode

        if c.is_repeat_enabled and mode is not None:
            out["repeat"] = SMTC_REPEAT.get(int(getattr(mode, "value", mode)))
    except Exception:                                       # noqa: BLE001
        pass

    return out


def _thumb_bytes(ref) -> bytes:
    """A cover's bytes off the transport's stream, by buffer or reader (the two
    bindings differ); failure means no cover. Runs on the WinRT thread."""
    if ref is None:
        return b""

    stream = buf = None

    try:
        stream = _run_winrt_here(ref.open_read_async, timeout=THUMB_WAIT)
        size = int(getattr(stream, "size", 0) or 0)

        if not size:
            return b""

        try:
            from winsdk.windows.storage.streams import Buffer, InputStreamOptions
        except ImportError:
            from winrt.windows.storage.streams import Buffer, InputStreamOptions

        buf = Buffer(size)

        _run_winrt_here(stream.read_async, buf, size, InputStreamOptions.NONE,
                        timeout=THUMB_WAIT)
        try:
            return bytes(buf)
        except TypeError:
            try:
                from winsdk.windows.storage.streams import DataReader
            except ImportError:
                from winrt.windows.storage.streams import DataReader

            return bytes(DataReader.from_buffer(buf).read_bytes(size))
    except TimeoutError:
        _WINRT_KEPT.extend(x for x in (ref, stream, buf) if x is not None)
        return b""
    except Exception:                                       # noqa: BLE001
        return b""
