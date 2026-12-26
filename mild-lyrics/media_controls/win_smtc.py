"""Mild Lyrics' own player in Windows' media controls (the media-key flyout, Quick
Settings), while the local player has a queue: the Windows side of mpris_player.
Notes: docs/notes/mild-lyrics/media_controls/win_smtc.md."""

from __future__ import annotations

import datetime
import importlib
import os
import pathlib
import sys
import threading
import time
from urllib.parse import urlparse
from urllib.request import url2pathname

from PyQt6.QtCore import QObject, pyqtSignal

OWN_KEYS: set = set()       # session short names that are this process (lyrics_gui never follows them)
TICK = 5.0                  # a playing timeline is re-sent this often; jumps and changes at once
JUMP = 0.75                 # seconds off the expected place that count as a seek


def available(pkg: str) -> bool:
    if os.name != "nt" or not pkg:
        return False

    try:
        importlib.import_module(f"{pkg}.windows.media.playback")
        importlib.import_module(f"{pkg}.windows.media")
        return True
    except Exception:                                        # noqa: BLE001
        return False


def _span(seconds: float) -> datetime.timedelta:
    return datetime.timedelta(seconds=max(0.0, float(seconds)))


class _Inbox(QObject):
    """Button presses arrive on a Windows thread pool thread; this hands them to the GUI thread."""
    pressed = pyqtSignal(str, float)


class WinSmtc:
    """Publishes the local player as a media session. All WinRT runs on the app's one WinRT
    thread (`call`); the GUI thread only builds a plain state and hands it to a sender
    thread, so a slow media service never holds the window."""

    BUTTONS = {0: "Play", 1: "Pause", 6: "Next", 7: "Previous"}   # SystemMediaTransportControlsButton

    def __init__(self, player, pkg: str, call, run_async, log=None, shown=None) -> None:
        self.player, self.pkg, self.call, self.run_async = player, pkg, call, run_async
        self.shown = shown                     # () -> bool: whether a queue is on offer (mpris_player.Mpris)
        self.log = log or (lambda ev, **kw: None)
        self.inbox = _Inbox()

        self.inbox.pressed.connect(self._pressed)

        self._mp = self._smtc = None           # WinRT objects: made, used, freed on the WinRT thread
        self._tokens: list = []
        self._sent: dict = {}                  # the last state sent (WinRT thread)
        self._art_for = None
        self._want = None                      # latest state not yet sent
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._dead = False
        self._was = None                       # (pos, monotonic, rate) of the last timeline sent
        self._timeline_at = 0.0
        self._owned = False
        self._tries = 0
        self._t, self._n = None, 0
        self._thread = threading.Thread(target=self._send_loop, name="mild-smtc", daemon=True)

        self._thread.start()

    # ------------------------------------------------------------ GUI thread
    def changed(self) -> None:
        """The player changed (or the 1s tick): queue what the controls should say."""
        if self._dead:
            return

        pl = self.player

        if not pl.queue or (self.shown is not None and not self.shown()):
            state = {"on": False}
            self._was = None
        else:
            t = pl.current or {}

            if t is not self._t:                       # the object, held: a freed id() comes straight back
                self._t, self._n = t, self._n + 1

            r = pl.reading()
            meta = r.get("meta") or {}
            playing = r.get("status") == "Playing"
            pos = float(r.get("pos") or 0.0)
            now = time.monotonic()
            rate = float(r.get("rate") or 1.0) if playing else 0.0
            jump = self._was is None or abs(pos - (self._was[0] + (now - self._was[1]) * self._was[2])) > JUMP
            state = {"on": True, "playing": playing,
                     "title": meta.get("title") or t.get("title", ""),
                     "artist": meta.get("artist") or t.get("artist", ""),
                     "album": meta.get("album") or t.get("album", ""),
                     "art": meta.get("art") or t.get("art", ""),
                     "length": float(meta.get("length") or 0.0), "tid": self._n, "pos": pos}
            state["timeline"] = bool(jump or (playing and now - self._timeline_at > TICK)
                                     or self._differs(state))

            if state["timeline"]:
                self._was, self._timeline_at = (pos, now, rate), now

        with self._lock:
            prev = self._want or {}

            if prev.get("timeline") and state.get("on"):
                state["timeline"] = True           # an unsent timeline is not dropped by a later tick

            self._want = state

        self._wake.set()

    def _differs(self, state: dict) -> bool:
        last = self._want or self._sent

        return any(last.get(k) != state.get(k) for k in ("on", "playing", "tid", "length"))

    def _pressed(self, what: str, arg: float) -> None:
        pl = self.player

        if what == "seek":
            pl.tell("seek", max(0.0, arg))
        elif what in ("Next", "Previous"):
            pl.tell(what)
        elif what in ("Play", "Pause"):
            if (what == "Play") != pl.playing():
                pl.tell("PlayPause")

        self.changed()

    def close(self) -> None:
        self._dead = True
        self._want = None

        self._wake.set()
        try:
            self.call(self._close_here, timeout=1.5)
        except Exception:                                    # noqa: BLE001
            pass

    # --------------------------------------------------------- sender thread
    def _send_loop(self) -> None:
        while not self._dead:
            self._wake.wait()
            self._wake.clear()
            with self._lock:
                state, self._want = self._want, None

            if state is None or self._dead:
                continue

            try:
                self.call(self._apply, state)
            except TimeoutError:
                continue                        # still queued there; the next state follows it
            except Exception as exc:                         # noqa: BLE001
                self.log("smtc-off", error=f"{type(exc).__name__}: {exc}"[:200])

                self._dead = True

                try:
                    self.call(self._close_here, timeout=1.5)
                except Exception:                            # noqa: BLE001
                    pass

    # ----------------------------------------------------------- WinRT thread
    def _mod(self, tail: str):
        return importlib.import_module(f"{self.pkg}.{tail}")

    def _open_here(self) -> None:
        playback = self._mod("windows.media.playback")
        mp = playback.MediaPlayer()
        mp.command_manager.is_enabled = False      # the controls are ours to drive, not this silent player's
        smtc = mp.system_media_transport_controls
        smtc.is_play_enabled = smtc.is_pause_enabled = True
        smtc.is_next_enabled = smtc.is_previous_enabled = True
        smtc.is_stop_enabled = False
        inbox, names = self.inbox, self.BUTTONS

        def on_button(_sender, args) -> None:
            try:
                what = names.get(int(getattr(args.button, "value", args.button)))
            except Exception:                                # noqa: BLE001
                return

            if what:
                inbox.pressed.emit(what, 0.0)

        def on_seek(_sender, args) -> None:
            try:
                to = args.requested_playback_position
                to = to.total_seconds() if hasattr(to, "total_seconds") else float(to) / 1e7
            except Exception:                                # noqa: BLE001
                return

            inbox.pressed.emit("seek", float(to))

        self._tokens = [("button_pressed", smtc.add_button_pressed(on_button)),
                        ("playback_position_change_requested",
                         smtc.add_playback_position_change_requested(on_seek))]
        self._mp, self._smtc = mp, smtc

        self.log("smtc-on")

    def _apply(self, state: dict) -> None:
        if not state.get("on"):
            if self._smtc is not None:
                self._smtc.display_updater.clear_all()

                self._smtc.is_enabled = False

            self._sent = state

            return

        if self._smtc is None:
            self._open_here()

        media = self._mod("windows.media")
        smtc, last = self._smtc, self._sent

        if not last.get("on"):
            smtc.is_enabled = True

        if last.get("playing") != state["playing"] or not last.get("on"):
            smtc.playback_status = (media.MediaPlaybackStatus.PLAYING if state["playing"]
                                    else media.MediaPlaybackStatus.PAUSED)

        said = ("title", "artist", "album", "art", "tid")

        if any(last.get(k) != state.get(k) for k in said) or not last.get("on"):
            du = smtc.display_updater
            du.type = media.MediaPlaybackType.MUSIC
            mus = du.music_properties
            mus.title, mus.artist, mus.album_title = state["title"], state["artist"], state["album"]

            if state["art"] != self._art_for:
                self._art_for = state["art"]
                du.thumbnail = self._thumb(state["art"])

            du.update()

        if state["timeline"] or last.get("length") != state["length"]:
            tl = media.SystemMediaTransportControlsTimelineProperties()
            length = max(state["length"], state["pos"])
            tl.start_time = tl.min_seek_time = _span(0)
            tl.end_time = tl.max_seek_time = _span(length)
            tl.position = _span(state["pos"])

            smtc.update_timeline_properties(tl)

        self._sent = state

        if not self._owned and state["title"]:
            self._owned = True

            self._own_keys(state["title"])

    def _thumb(self, art: str):
        """The cover as a stream reference: Windows fetches web covers itself; a local file's
        bytes are copied into memory. None when there is none."""
        if not art:
            return None

        streams = self._mod("windows.storage.streams")

        try:
            if art.startswith(("http://", "https://")):
                uri = self._mod("windows.foundation").Uri(art)

                return streams.RandomAccessStreamReference.create_from_uri(uri)

            path = pathlib.Path(url2pathname(urlparse(art).path) if art.startswith("file:") else art)
            data = path.read_bytes()

            if not data or len(data) > 16 << 20:
                return None

            mem = streams.InMemoryRandomAccessStream()
            w = streams.DataWriter(mem)

            w.write_bytes(data)
            self.run_async(w.store_async)
            w.detach_stream()
            mem.seek(0)
            return streams.RandomAccessStreamReference.create_from_stream(mem)
        except Exception as exc:                             # noqa: BLE001
            self.log("smtc-art", error=f"{type(exc).__name__}: {exc}"[:160])
            return None

    def _own_keys(self, title: str) -> None:
        """Measure which session is ours (by its title) so the window never follows itself;
        the exe's own name stands in until it answers. Logged: it is what Windows calls us."""
        stem = pathlib.Path(sys.executable).stem.lower()

        OWN_KEYS.add(stem)
        try:
            ctl = self._mod("windows.media.control")
            mgr = self.run_async(ctl.GlobalSystemMediaTransportControlsSessionManager.request_async)
            hits = []

            for s in mgr.get_sessions():
                info = self.run_async(s.try_get_media_properties_async)

                if (info.title or "") == title:
                    hits.append(str(s.source_app_user_model_id or ""))

            if len(hits) > 1:                  # the same song elsewhere too: only our exe's own name
                hits = [h for h in hits if pathlib.Path(h.split("!")[-1]).stem.lower() == stem]

            OWN_KEYS.update(hits)
            self.log("smtc-own", aumid=",".join(hits) or "-")
            if not hits and self._tries < 5:
                self._tries += 1

                self._owned = False            # not listed yet: look again at the next change
        except Exception as exc:                             # noqa: BLE001
            self.log("smtc-own", error=f"{type(exc).__name__}: {exc}"[:160])

    def _close_here(self) -> None:
        smtc = self._smtc

        if smtc is None:
            return

        try:
            for name, token in self._tokens:
                getattr(smtc, f"remove_{name}")(token)

            smtc.display_updater.clear_all()

            smtc.is_enabled = False
        except Exception:                                    # noqa: BLE001
            pass

        self._tokens = []

        # kept, not freed: this thread may be the one the process exits on
        _KEPT.append((self._mp, smtc))

        self._mp = self._smtc = None


_KEPT: list = []
