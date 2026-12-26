"""The player seen from the window: position, seeking, its own player, and Spotify started."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import threading
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

import local_player as LP
import noconsole
from media_controls import mpris_player as MPR, win_smtc as WSM
from music import radio as RDO
from popups import debug_hud as DH, desktop_strip as DS
from system import memory_mode as MM
from ..config import app_dir
from ..event_log import _flog_caller, follow_log
from ..players.choosing_player import make_transport
from ..players.session import SessionTransport
from ..players.spotify_page import CdpTransport
from ..programs import spotify_running
from ..song_names import song_key
from ..sound_devices import _run_winrt_here, _WINRT, winrt_projection
from ..tuning import LINE_EARLY, mono


class PlayerControl:
    """The player seen from the window: position, seeking, its own player, and Spotify started."""

    def on_reading(self) -> None:
        """A reading has landed; only a track change needs the window, at once."""
        tid = self.pump.last_tid

        if tid != self._read_tid:
            self._read_tid = tid
            stamp = getattr(self.pump, "last_stamp", 0.0)
            lag = time.time() - stamp if stamp > 0 else None

            DH.TRACE.seen(tid, lag if lag is not None and 0 <= lag < 120
                          else None)
            self.poll()

        self._dev_wake.set()
        self.wake_frames()
        self.update()

    def song_position(self) -> float:
        """Where the song is -- the editor's own file while that is what the
        words are drawn by, else the player's. What a relative seek (five
        seconds back) is counted from."""
        ed = self.editor_position()

        return ed if ed is not None else self.clock.position()

    def static_progress(self):
        """How far down unsynced lyrics should be, 0..1, off the song's progress: held a little
        at the start (an intro) and done a little before the end (an outro). None with no
        known length."""
        span = float((self.clock.meta or {}).get("length", 0) or 0)

        if span <= 0:
            return None

        intro, outro = min(15.0, span * 0.08), min(20.0, span * 0.10)

        return max(0.0, min(1.0, (self.song_position() - intro) / max(1.0, span - intro - outro)))

    def song_playing(self) -> bool:
        if self.editor_position() is not None:
            return self.editor_playing()

        return self.clock.status == "Playing"

    def hushes(self) -> bool:
        """Whether play and pause for Spotify go through here for the editor: silent at once."""
        return self.clock.can_hush() and self.editor_position() is None

    def shown_playing(self) -> bool:
        """What the play button shows: what was just pressed, else song_playing()."""
        return bool(self.held_ctl("play", self.song_playing()))

    def seek_song(self, to: float) -> None:
        """Go to `to` in the song, in the editor's audio when following it,
        else the player."""
        follow_log("player", "seek-song", to=round(float(to), 3), caller=_flog_caller())
        if self.editor_position() is not None and self.link.tell_editor(
                {"ev": "seek", "to": max(0.0, float(to) - self.track_offset())}):
            # Held (speed 0) until the editor says its file has moved: it
            # waits for the seek to be heard before running on.
            _pos, going, _rate, _at = self._editor_clock
            self._editor_clock = (max(0.0, float(to) - self.track_offset()),
                                  going, 0.0, mono())

            self.update()
            return

        self.joins.sought()
        self.clock.seek(to)

    def jump_to_line(self, start: float) -> None:
        """Jump to a line: a hair before its start, so its first word waits unfilled while
        Spotify loads the jump (AMLL keeps a clicked line in focus, Amll._clicked)."""
        self.seek_song(max(0.0, max(0.0, start) - LINE_EARLY + self.track_offset()))

    def _listen_first(self) -> None:
        """Somebody joined the share: what was free alone goes back to what a room can carry."""
        if abs(getattr(self, "play_speed", 1.0) - 1.0) > 1e-3:
            self.set_speed(1.0)

        radio = getattr(self, "radio", None)

        if radio is not None and radio.active:
            radio.stop()
            self.toast("someone joined — stations are not shared, so the station stopped")

    def set_speed(self, rate: float, say: bool = False) -> None:
        """Mild Lyrics' own player's speed; 1x while listening along, where the room has one clock."""
        lp = getattr(self, "local_player", None)

        if self.listen.binds() and abs(rate - 1.0) > 1e-3:
            rate = 1.0

            self.toast("speed stays at 1x while listening along")
        elif lp is None or not lp.active:
            if abs(rate - 1.0) > 1e-3:      # kept for when it plays; Spotify and the rest stay at their own
                self.toast("speed is for songs played in Mild Lyrics")

            rate = 1.0 if lp is None else rate

        self.play_speed = max(LP.RATE_MIN, min(LP.RATE_MAX, round(float(rate), 2)))

        if lp is not None:
            self._speed_soon()

        if say:
            self.toast(f"speed {self.play_speed:.2f}x")

        self._dr_rev += 1

    SPEED_REST_MS = 160     # a dragged slider is heard once it rests this long

    def _speed_soon(self) -> None:
        """The speed onto the player: at once, or for steps in a row (a drag) once they stop,
        because each one decodes the song again and the sound waits for it."""
        timer = self._speed_timer

        if timer is None:
            timer = self._speed_timer = QTimer(self, singleShot=True, interval=self.SPEED_REST_MS,
                                               timeout=self._speed_now)

        if not timer.isActive():
            self._speed_now()

        timer.start()

    def _speed_now(self) -> None:
        if self.local_player is not None:
            self.local_player.set_rate(self.play_speed)

    def set_play_key(self, key: float, say: bool = False) -> None:
        """This song higher or lower by semitones, in Mild Lyrics' own player."""
        lp = getattr(self, "local_player", None)
        why = lp.set_key(round(float(key))) if lp is not None else "the key is for songs played in Mild Lyrics"

        self._key_moved()
        if why:
            self.toast(why)
        elif say:
            self.toast(f"key {self.play_key:+d}" if self.play_key else "the song's own key")

    def _key_moved(self) -> None:
        """The key as the player has it (0 again once a new song starts)."""
        lp = getattr(self, "local_player", None)
        now = lp.key if lp is not None else 0

        if now != self.play_key:
            self.play_key = now

            self._dr_rev += 1

    def apply_strip(self) -> None:
        """Desktop lyrics as the settings say; not at Memory use minimal (a second window's surfaces)."""
        on = bool(self.home_strip) and MM.pick(self.memory) != "minimal"

        if self.strip is None:
            if not on:
                return

            self.strip = DS.Strip(self)

        self.strip.apply(on, self.home_strip_size, self.home_strip_at, self.home_strip_xy, self.home_strip_lock,
                         self.home_strip_back, self.home_strip_glow)

    def apply_overlay(self, say: bool = False) -> None:
        """The stream overlay as its setting says; switched on by hand, its link is copied."""
        ov = self.overlay_page

        if not self.home_overlay or self.args.no_persist and not say:
            ov.stop()
            return

        if not ov.start():
            self.toast(f"stream overlay: {ov.why or 'no free port'}")
        elif say:
            QApplication.clipboard().setText(ov.url())
            self.toast("stream overlay on — link copied, add it in OBS as a browser source")

    def home_overlay_link(self) -> None:
        if not self.overlay_page.on():
            self.toast("the stream overlay is off")
            return

        QApplication.clipboard().setText(self.overlay_page.url())
        self.toast("overlay link copied")

    def toggle_strip(self) -> None:
        self.menu_set("home_strip", not self.home_strip)
        self.toast(f"desktop lyrics {'on' if self.home_strip else 'off'}")

    def wave_room(self) -> bool:
        """Whether the progress bar may be the waveform this song (seek_wave's
        conditions, not whether its bars have come yet): room is kept above
        the bar for it from the start, so nothing jumps when they come."""
        lp = getattr(self, "local_player", None)

        return bool(self.home_seek_wave and lp is not None and lp.active
                    and self.editor_position() is None and MM.pick(self.memory) != "minimal")

    def seek_wave(self) -> bytes | None:
        """The playing song's waveform bars, when Mild Lyrics plays it from a file on disk."""
        lp = getattr(self, "local_player", None)

        if not self.home_seek_wave or lp is None or not lp.active or self.editor_position() is not None \
                or MM.pick(self.memory) == "minimal":
            return None

        t, now = lp.current, mono()

        if t is not self._wave_at[1] or (not self._wave_at[2] and now - self._wave_at[0] > 1.0):
            path = ""

            if t is not None:           # a file of yours, or a stream once the heard store holds it
                path = lp._heard_file(t, touch=False)[0] or "" if t.get("stream") else t.get("path", "")

            self._wave_at = (now, t, path)

        return self.waves.get(self._wave_at[2]) if self._wave_at[2] else None

    def set_sleep(self, choice: str) -> None:
        self.sleeper.set(choice)
        self.toast("sleep timer off" if self.sleeper.choice == "off" else f"sleep timer: {self.sleeper.choice}")

    def _sleep_changed(self) -> None:
        self.sleep_timer = self.sleeper.choice

        self.tray_icon._sync()
        if self.show_menu or self.view == "browse":
            self.update()

    def player_do(self, name: str) -> None:
        """Tell the player, and say so where it would not (see
        MprisTransport._able)."""
        if name in ("Next", "Previous") and self.listen.holds(name):
            return

        if name in ("Next", "Previous") and getattr(self.clock.io, "on_air", lambda: False)():
            self.toast("a station has no next or previous")
            return

        if name == "PlayPause" and self.editor_position() is not None:
            # The words are drawn by the editor's own file, and that is what
            # a pause here means: the editor pauses it (Spotify, walked along
            # muted underneath, follows the editor as it always does).
            if self.link.tell_editor({"ev": "toggle"}):
                pos, going, rate, _at = self._editor_clock
                here = self.editor_position() - self.track_offset()
                self._editor_clock = (max(0.0, here), not going, rate, mono())

                return

        want = not self.shown_playing()

        if self.clock.command(name):
            if name == "PlayPause":     # Spotify says Paused only 0.26 s after it is told to
                self._ctl_held["play"] = (want, mono() + self.CTL_HOLD, None)

                self.update()

            return

        self.toast({"Next": "this player cannot skip",
                    "Previous": "this player cannot go back",
                    "PlayPause": "this player cannot be paused from here"}
                   .get(name, "the player would not take that"))

    def make_player(self) -> object:
        """The way in to the player as the settings have it, with `vetting` set
        since this window can look tracks up."""
        io = make_transport(self.args.port, getattr(self.args, "player", "auto"),
                            self.any_player, self.song_max)

        for part in (io, getattr(io, "backup", None), getattr(io, "primary", None)):
            if isinstance(part, SessionTransport):
                part.vetting = self.any_player
                part.longest = self.song_max
                part.subs_videos = self.yt_subs

        if getattr(self, "local_player", None) is None:
            self.local_player = LP.LocalPlayer()
            self.local_player.starting = self.quiet_others
            self._quieting = False
            self._exclusive_timer = QTimer(self, interval=self.EXCLUSIVE_LOOK_MS)

            self._exclusive_timer.timeout.connect(self.exclusive_look)
            if os.name == "nt":
                self._exclusive_timer.start()

            self.local_player.ensure = self.homep
            self.local_player.log = lambda ev, **kw: follow_log("local", ev, **kw)

            if not self.args.no_persist and not getattr(self.args, "fixture", None):
                # Mild Lyrics' own queue as it was at the last close, paused where it was.
                self.local_player.restore(self.player_state_path())

                self._player_saver = QTimer(self, interval=15000,
                                            timeout=lambda: self.local_player.queue
                                            and self.local_player.save(self.player_state_path()))

                self._player_saver.start()

            self.mpris = None

            if (MPR.available() and not self.args.no_persist and not getattr(self.args, "fixture", None)
                    and not os.environ.get("MILD_NO_MPRIS")):
                # The desktop's media controls see Mild Lyrics' own player as "Mild Lyrics".
                self.mpris = MPR.Mpris(self.local_player, self.raise_window, shown=self.own_on_offer)
            elif (os.name == "nt" and not self.args.no_persist and not getattr(self.args, "fixture", None)
                    and not os.environ.get("MILD_NO_MPRIS") and WSM.available(winrt_projection())):
                # Windows' media flyout and Quick Settings see Mild Lyrics' own player.
                self.mpris = WSM.WinSmtc(self.local_player, winrt_projection(), _WINRT.call,
                                         _run_winrt_here, lambda ev, **kw: follow_log("smtc", ev, **kw),
                                         shown=self.own_on_offer)

            if self.mpris is not None:
                self.local_player.changed.connect(self.mpris.changed)

                self._mpris_tick = QTimer(self, interval=1000, timeout=self.mpris.changed)

                self._mpris_tick.start()
                QTimer.singleShot(0, self.mpris.changed)

        ov = LP.LocalOverlay(io, self.local_player)

        if getattr(self, "radio", None) is None:
            from sound import mixer_volume as MXV

            self.radio = RDO.RadioPlayer(self, self.local_player.volume, MXV.gain, song_key,
                                         lambda ev, **kw: follow_log("radio", ev, **kw))

            self.radio.share(self.local_player)

            self.radio.starting = self.station_starts

            self.radio.changed.connect(self.update)
            self.local_player.changed.connect(self._key_moved)
            self.radio.failed.connect(self.toast)
            # one sound at a time: the own player starting takes the station off air
            self.local_player.changed.connect(
                lambda: self.radio.active and self.local_player.active and self.local_player.playing()
                and self.radio.stop())

        ov.radio = self.radio

        return ov

    def own_on_offer(self) -> bool:
        """Whether the desktop's media controls get Mild Lyrics' own player: not a queue left paused
        while the window is on Spotify, whose Play there started it over Spotify's song."""
        return self.local_player.active or self.local_player.playing()

    def quiet_others(self, every: bool | None = None) -> None:
        """Mild Lyrics is about to play: Spotify and the player the window was on are paused, so
        two songs never play through each other; with Exclusive mode holding the device (`every`,
        by default whether it does), everything that plays. On a thread: a player can be slow."""
        io = self.clock.io
        every = self.exclusive_holds(soon=True) if every is None else every

        if every and getattr(self, "_quieting", False):
            return

        self._quieting = getattr(self, "_quieting", False) or every

        def work() -> None:
            try:
                names = io.quiet_all() if every and hasattr(io, "quiet_all") else io.quiet()
            except Exception as exc:                        # noqa: BLE001
                follow_log("local", "others-not-paused", err=repr(exc)[:200])
                return
            finally:
                if every:
                    self._quieting = False

            if names:
                follow_log("local", "others-paused", names=names, every=every)

        threading.Thread(target=work, name="quiet-others", daemon=True).start()

    EXCLUSIVE_LOOK_MS = 3000    # how often other players are looked at while Exclusive mode holds the device

    def exclusive_holds(self, soon: bool = False) -> bool:
        """Windows, Exclusive mode on, and Mild Lyrics' own player holding the device for a song
        (`soon`: about to: it is being started)."""
        lp = getattr(self, "local_player", None)

        if os.name != "nt" or not getattr(self, "home_native_rate", False) or lp is None or not lp.native:
            return False

        if soon:
            return True

        gp = lp._gap_pair[0] if lp._gap_pair is not None else None
        sink = gp.feed.sink if gp is not None and lp.player is gp else None

        return sink is not None and type(sink).__module__ == "sound.win_out" and getattr(sink, "stream", None) is not None \
            and not getattr(sink, "paused", True)

    def exclusive_look(self) -> None:
        """While Exclusive mode holds the device, anything that starts playing elsewhere is
        paused: it would play on unheard."""
        if self.exclusive_holds():
            self.quiet_others(every=True)

    def station_starts(self) -> None:
        """A station is about to play: the own player stands down, and the others are paused."""
        if self.local_player.active:
            self.local_player.stand_down()

        self.quiet_others()

    def raise_window(self) -> None:
        if self._home is not None and self._home.mini:
            self._home.exit_mini()

        self.showNormal() if self.isMinimized() else None
        self.raise_()
        self.activateWindow()

    @staticmethod
    def player_state_path() -> pathlib.Path:
        return app_dir("config") / "player.json"

    SPOTIFY_WAIT = 45

    def launch_spotify(self) -> None:
        """With "Open Spotify" on, start Spotify via `spicetify auto` only when
        it is not running, then take up the port (follow_players,
        watch_port). On a thread: the port dial and tasklist each held the
        window up to 5s on Windows."""
        if not self.open_spotify or getattr(self.args, "fixture", None):
            return

        port = int(getattr(self.args, "port", 9222) or 9222)

        threading.Thread(target=self._launch_spotify, args=(port,),
                         name="spotify-launch", daemon=True).start()

    @staticmethod
    def _cdp_answers(port: int) -> bool:
        """Whether Spotify's debug port takes a connection. The probe's own connection is
        closed again: each one left open was a socket into Spotify for the session."""
        probe = CdpTransport(port)

        try:
            return probe.usable()
        finally:
            probe.drop()

    def _launch_spotify(self, port: int) -> None:
        if self._cdp_answers(port):
            return

        if spotify_running():
            self.toast("Spotify is running without the debug port — close it "
                       "and let Mild Lyrics open it")
            return

        exe = shutil.which("spicetify")

        if not exe:
            self.toast("Open Spotify needs spicetify — run the setup")
            return

        try:
            noconsole.popen([exe, "auto"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            start_new_session=os.name != "nt")
        except Exception as exc:                            # noqa: BLE001
            self.toast(f"could not start Spotify ({exc})")
            return

        for _ in range(self.SPOTIFY_WAIT):
            time.sleep(1.0)
            if self._cdp_answers(port):
                self.spotify_up.emit()
                return
