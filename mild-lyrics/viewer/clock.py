"""Clock: where the song is now, between two readings. Pump: the thread that reads."""

from __future__ import annotations

import math
import threading

from PyQt6.QtCore import pyqtSignal, QThread

from media_controls import mpris_hush as HU
from .defaults import DEVICE_APP
from .event_log import follow_log
from .players.mpris import MprisTransport
from .song_names import plain_reading, song_key
from .tuning import (
    _measured_cap, _stated_push, _step_floor, _within, LEAP, LEAP_LEAST, mono, PIN_EDGE,
    POLL_MS, PORT_PAUSE_FREEZES, READ_MOVED, REST_MOVED, RESUME_MEASURE, RESUME_SETTLE,
    RESUME_START, RESYNC_NUDGE, SAMPLE_MS, SEEK_FAR, SEEK_GRACE, SEEK_JUMP, SLEW_MAX, SLEW_TIME,
    STALE_HOLD, STOP_NEAR, UNPAUSE_DELAY,
)


class Clock:
    """The song's place at any moment, carried on from the last reading of the player (`io`).
    What the odd fields are for: the 2026-12-03 and 2026-12-15 notes."""

    def __init__(self, transport=None) -> None:
        self.io = transport if transport is not None else MprisTransport()
        self.lock = threading.RLock()
        self.tid: str | None = None
        self.status = "Paused"
        self.last_error = ""        # why, while the status is "Error"
        self.meta: dict = {}

        # The anchor: `_pos` was shown at `_at` for `_pos_tid`; `_raw` is what the player said then.
        self._pos = 0.0
        self._raw = 0.0
        self._at = mono()
        self._pos_tid: str | None = None
        self._slew = 0.0            # how far off the anchor the words still are, gone SLEW_TIME after _slew_at
        self._slew_at = 0.0
        self._pinned: str | None = None     # tid already pinned in this pause
        self._resyncing = False
        self.volume: float | None = None
        self._vol_set_at = 0.0

        # The unpause hold: `_bias` is taken off every reading of `_bias_tid` until the next seek.
        self.unpause_delay = UNPAUSE_DELAY
        self.unpause_fixed = False
        self._resumed_at = 0.0
        self._bias = 0.0
        self._resume_pos = 0.0
        self._resume_lead = 0.0     # how far the player leapt at the resume beyond the time that went by
        self._bias_tid: str | None = None
        self._over_at = 0.0         # when the song last started over, as far as _count goes
        self._audio_held = False    # the player says its audio is not moving (Mild Lyrics' own)
        self._sought: tuple | None = None   # (to, when, tid) of the last hand seek, until a reading agrees
        self._sought_from = 0.0             # ...and where Spotify said it was before it
        self._stop: tuple | None = None     # (pos, tid): where the words stood when Spotify paused
        self._rest: tuple | None = None     # (tid, raw): Spotify's own word for it, over the bus
        self.dated = False          # the reading says when the player turned (MprisTransport._dated)
        self._played_at = 0.0               # when the last Playing reading was taken
        self._measuring = False             # the resume step is still being read (until a seek)
        self._starting = False              # "Playing" but held since a pause: not moving yet
        self._landing: str | None = None    # tid of a hand seek Spotify has not been seen play yet
        self._landing_to: tuple | None = None   # (to, when) of that seek, for clock-seek-landed
        self._stamp_said = -1e9             # when clock-stamp-rejected was last written (at most 1 / 10 s)
        self._settle_said = False           # clock-resume-settled still to write for this resume
        self._reseek: str | None = None  # tid paused inside that: send the seek again on play
        # (tid) -> whether another clock keeps this song's place and sends that seek itself: Mild
        # Lyrics', for the editor's. Sent by both, this one's is a jump the other never hears of.
        self.kept_by = None
        self._port: bool | None = None      # the readings come over Spotify's port (None: none yet)
        self.instant = True         # pauses Spotify silent at once where it can (the setting)
        self._pause_now = None      # the way to, from the last reading (MprisTransport.pause_now)
        self._quiet: tuple | None = None    # (where, tid, until, Paused seen) after such a pause
        self.rate = 1.0             # song seconds a second: Mild Lyrics' own player off 1x, else 1
        self.named: dict | None = None      # a song recognised by sound, for the reading in its "for"
        self.raw_key: tuple | None = None   # (who, id, title, artist, url) as the player itself said it
        # As the player says them, for the lyrics page's controls; None where it says nothing.
        self.shuffle: bool | None = None
        self.repeat: str | None = None      # "off", "all", "one"
        self.liked: bool | None = None      # Spotify's heart, over its port

    def _drop(self) -> None:
        self.io.drop()

    def _failed(self, exc: BaseException) -> None:
        """The player could not be read: whatever is held of it is let go, and the window told."""
        self._drop()

        self.status = "Error"
        self.last_error = str(exc) or exc.__class__.__name__

    def poll(self, pin_pause: bool = True) -> None:
        """Ask the player where it is and take the answer (`read` is the round
        trip, `apply` the arithmetic, for the editor's thread split)."""
        try:
            want_vol = self.wants_volume()
            got = self.io.read(want_vol)
        except Exception as e:
            follow_log("player", "clock-error", err=repr(e)[:200],
                       was_tid=self.tid)
            self._failed(e)
            return

        self.apply(got, want_vol, pin_pause)

    def wants_volume(self) -> bool:
        """Not just after it was set here: the player may still say the old one."""
        return mono() - self._vol_set_at > 1.0

    def apply(self, got: dict, want_vol: bool = True,
              pin_pause: bool = True) -> None:
        """Take a reading: arithmetic, and at most one seek of a player found paused (_pin)."""
        got = plain_reading(got)

        with self.lock:
            pin_at = self._apply(got, want_vol, pin_pause)

        if pin_at is not None:
            self._pin(pin_at)       # a round trip to the player: position() is not kept waiting for it

    def _name(self, got: dict) -> dict:
        """The reading under the name `named` gives it, while the player still says what it said
        when the song was recognised; a stream's place is moved onto the song's."""
        meta = got.get("meta") or {}
        key = (str(got.get("who") or ""), got.get("tid"), meta.get("title", ""), meta.get("artist", ""),
               meta.get("url", ""))
        self.raw_key = key
        n = self.named

        if not n or n.get("for") != key:
            return got

        out = dict(got)
        out["tid"] = song_key(n["title"], n["artist"])
        out["meta"] = {**meta, "title": n["title"], "artist": n["artist"], "artists": [], "album": "",
                       "isrc": n.get("isrc", ""), "heard": True}

        if "shift" in n:
            out["pos"] = max(0.0, float(got.get("pos") or 0.0) + n["shift"])
            length = float(meta.get("length") or 0.0)
            out["meta"]["length"] = 0.0 if n.get("stream") else max(0.0, length + n["shift"])

            out["meta"].pop("yt", None)           # the clock is the song's now: no caption retiming on top

        return out

    def _apply(self, got: dict, want_vol: bool, pin_pause: bool) -> float | None:
        """`apply`, under the lock. The place to _pin the player at, or None."""
        try:
            return self._take(self._name(got), want_vol, pin_pause)
        except Exception as e:
            follow_log("player", "clock-error", err=repr(e)[:200],
                       was_tid=self.tid)
            self._failed(e)

            return None

    def _take(self, got: dict, want_vol: bool, pin_pause: bool) -> float | None:
        """The reading weighed against what is expected of it, in this order: a pause of ours still
        under way, a seek not arrived yet, one to send again, where the sound stopped, the unpause
        hold, and then the new anchor."""
        self._pause_now = got.get("pause_now")

        if self._quiet is not None and self._still_quiet(got):
            return None

        self.shuffle, self.repeat, self.liked = got.get("shuffle"), got.get("repeat"), got.get("liked")

        tid, status, pos, at = got["tid"], got["status"], got["pos"], got["at"]
        rate, was_rate = float(got.get("rate") or 1.0), self.rate
        source, stalled = str(got.get("source") or ""), bool(got.get("held"))
        port = source in ("engine", "control")
        was_playing, stood = self.status == "Playing", self._raw

        if got.get("stamp_ok") is False and at - self._stamp_said > 10.0:
            self._stamp_said = at

            follow_log("player", "clock-stamp-rejected", age=got.get("stamp_age"),
                       engine_at=got.get("engine_at"), at=round(at, 3), status=status)

        # Over the port, "Playing" while held after a pause is still starting: no sound yet.
        # Held mid-play (a seek buffering) is the audio hold below, not a pause.
        was_moving = was_playing and not self._starting
        self._starting = port and status == "Playing" and stalled and not was_moving
        moving = status == "Playing" and not self._starting

        if self._sought is not None and self._before_seek(got, port, moving):
            return None

        if self._port is None and port and status != "Playing":
            self._reseek = tid                      # found paused: a jump before we came may be stuck

        self._port = port

        self._watch_landing(got, port, moving, was_playing)

        if self._seek_again(got):
            return None

        if port and not moving and was_moving and tid == self._pos_tid:
            # The sound stops at the last true reading and restarts there; Spotify's
            # paused position and its resume step are not where the sound is.
            self._stop = (self._pos + (self._played_at - self._at) * self.rate, tid)

        self.dated = got.get("turned") is not None
        dated = self.dated and not self.unpause_fixed

        if dated and not moving:
            self._at_rest(pos, tid, float(got["turned"]), was_moving)

        stop, self._stop = self._stop, None

        if stop is not None and tid == stop[1] and (
                moving or dated or abs(pos - stop[0]) <= STOP_NEAR):
            stood = stop[0]                         # farther while paused: a seek

            if not moving:
                pos, self._stop = stood, stop

        if want_vol:
            self.volume = got.get("volume")

        self.tid, self.status, self.meta = tid, status, got["meta"]

        resumed = moving and not was_moving and tid == self._pos_tid
        seeked = resumed and abs(pos - stood) > SEEK_JUMP
        resumed = resumed and not seeked

        # How far the reading is from where the last one leads, at the pace of then.
        off = pos - (self._raw + (at - self._at) * was_rate)
        jumped = (not resumed and status == "Playing" and was_playing
                  and tid == self._pos_tid and self._at
                  and at - self._resumed_at > RESUME_SETTLE and abs(off) > SLEW_MAX)

        if resumed:
            self._resume(got, pos, stood, stop is None, dated)
        elif status != "Playing" or tid != self._bias_tid or jumped or seeked or (port and stalled):
            self._bias, self._over_at = 0.0, at
            self._measuring = self._settle_said = False
        elif dated and self._at and was_moving:
            self._count(off, stalled, at)
        elif (self._at and not self.unpause_fixed and self._measuring
                and at - self._resumed_at <= RESUME_MEASURE):
            free = self._resume_pos + (at - self._resumed_at)

            self._hold(self._resume_lead + (pos - free), got)

        # Mild Lyrics' own player: its position is the decoder's, exact on resume and after a
        # seek. The resume hold is for players that lag their own clock (Spotify); here it only
        # measured noise, a new offset each pause. A device followed over Mild Connect says its
        # own exact place too, and pauses a moment to load a line clicked here (2026-12-24).
        own = source in ("local", "connect")

        self._say_resume(got, pos - stood, resumed and not own, dated)

        if own:
            self._bias = 0.0

        hold = stalled and status == "Playing"
        was_held, self._audio_held = self._audio_held, hold
        stale = (not resumed and not hold and status == "Playing" and tid == self._pos_tid
                 and pos == self._raw and at - self._at < STALE_HOLD)

        if not stale:
            self._anchor(pos, at, tid, rate, slide=(
                tid == self._pos_tid and status == "Playing" and was_playing and self._at
                and not hold and not was_held and at - self._resumed_at > RESUME_SETTLE),
                waiting=hold and was_held)

        if moving:
            self._played_at = at

        if status == "Playing" or tid != self._pinned:
            self._pinned = None

        if (pin_pause and not self._pinned and status == "Paused" and self._stop is None
                and not was_playing and tid and pos == stood):
            self._pinned = tid

            return pos

        return None

    def _before_seek(self, got: dict, port: bool, moving: bool) -> bool:
        """Whether this was read before the player got to the last hand seek: the words then stay
        at its line. The seek is done with once a reading agrees, or SEEK_GRACE is over."""
        to, when, sought_tid = self._sought
        tid, status, pos, at = got["tid"], got["status"], got["pos"], got["at"]

        if tid != sought_tid or at - when > SEEK_GRACE:
            self._sought = None                 # another song, or the seek never took: as it says

            return False

        rate = float(got.get("rate") or 1.0)
        want = to + max(0.0, at - when) * rate if status == "Playing" else to
        # Spotify's engine stamped this position before the seek was sent.
        stamped_before = got.get("since") is not None and at - float(got["since"]) < when
        # Paused, and not moved yet by a seek too short for SEEK_FAR to tell.
        unmoved = (port and status != "Playing"
                   and abs(pos - self._sought_from) < REST_MOVED < abs(to - self._sought_from))

        if not (at < when or abs(pos - want) > SEEK_FAR or stamped_before or unmoved):
            self._sought = None

            return False

        self.tid, self.status, self.meta = tid, status, got["meta"]

        if moving:
            self._played_at = at

        return True

    def _watch_landing(self, got: dict, port: bool, moving: bool, was_playing: bool) -> None:
        """A jump followed until it is heard playing; paused before that, it is to be sent again
        (_reseek). After _before_seek: a reading from before the jump is not it."""
        tid, pos, at, stalled = got["tid"], got["pos"], got["at"], got.get("held")

        if (port and moving and stalled and self._landing is None
                and (not self._at
                     or abs(pos - (self._raw + (at - self._at) * self.rate)) > STOP_NEAR)):
            # A jump made in Spotify itself, buffering. A pause stalls the engine too,
            # at the place it was already at: that is an ordinary pause, not a jump.
            self._landing, self._landing_to = tid, None

        if self._landing is None:
            return

        if tid != self._landing:
            self._landing, self._reseek = None, None
        elif moving and not stalled:
            self._landing = None                # the jump is playing
            to = self._landing_to

            follow_log("player", "clock-seek-landed", pos=round(pos, 3),
                       to=None if to is None else round(to[0], 3),
                       after=None if to is None else round(at - to[1], 3),
                       source=got.get("source"), since=got.get("since"),
                       stamp_age=got.get("stamp_age"))
        elif port and got["status"] != "Playing" and was_playing:
            # Paused while Spotify still buffered the jump: it reports the new place but
            # plays the old buffer on resume until it lands (measured 0.75s, 2026-12-03).
            self._landing, self._reseek = None, tid

    def _seek_again(self, got: dict) -> bool:
        """The first play after _reseek was set: the jump is sent once more, unless another clock
        does that (kept_by). Whether it was."""
        tid = got["tid"]

        if self._reseek is not None and self._reseek != tid:
            self._reseek = None                     # another song: nothing of the jump is left

        if self._reseek is None or got["status"] != "Playing":
            return False

        self._reseek = None

        if self.kept_by is not None and self.kept_by(tid):
            follow_log("player", "clock-reseek-left", pos=round(got["pos"], 3))

            return False

        stop = self._stop

        self._resend(stop[0] if stop is not None and stop[1] == tid
                     else max(0.0, got["pos"] - float(got.get("since") or 0.0)), got["at"], got)

        return True

    def _hold(self, lead: float, got: dict) -> None:
        """The hold for a measured `lead` of the player over its sound. Under the step floor it
        is jitter, and the hold stands."""
        if abs(lead) > _step_floor(got):
            self._bias = (_within(lead, _measured_cap(self.unpause_delay))
                          + _stated_push(self.unpause_delay))

    def _resume(self, got: dict, pos: float, stood: float, no_stop: bool, dated: bool) -> None:
        """An unpause, at `pos`, of a song that `stood` where the sound stopped (`no_stop`: that is
        not known): how far its position is ahead of the sound, and so the hold."""
        at = got["at"]
        self._resume_pos, self._resumed_at = pos, at

        if self.unpause_fixed:
            self._resume_lead = self._bias = self.unpause_delay

            return

        self._bias = _stated_push(self.unpause_delay)

        if dated:
            # The sound goes on from where it stopped, from the moment Spotify said so. Its
            # position leaps on besides (0.276 s, 1.3.12) and stays there: none of that is
            # sound. Moved while paused, it starts afresh and its position is right.
            self._resume_lead = 0.0 if no_stop else (pos - stood) - max(0.0, at - float(got["turned"]))

            self._bias += self._resume_lead

            self._rest = None
        elif self._port and PORT_PAUSE_FREEZES:
            self._resume_lead = 0.0
            self._measuring = False
        else:
            # The engine dates its own restart; otherwise the whole poll gap is play.
            ran = got.get("since")
            self._resume_lead = ((pos - stood) - ran + RESUME_START if ran is not None
                                 else (pos - stood) - max(0.0, at - self._at))
            self._measuring = True

            self._hold(self._resume_lead, got)

    def _say_resume(self, got: dict, step: float, resumed: bool, dated: bool) -> None:
        """follow.log rows for the timing reports (Linux, 2026-12-10): what a resume was read as,
        and what its hold had settled at once RESUME_MEASURE was over."""
        at = got["at"]

        if resumed:
            floor = 0.0 if dated else _step_floor(got)

            follow_log("player", "clock-resume", source=got.get("source"),
                       fixed=bool(self.unpause_fixed), since=got.get("since"),
                       stamp_age=got.get("stamp_age"), gap=round(at - self._at, 4),
                       step=round(step, 4), lead=round(self._resume_lead, 4),
                       bias=round(self._bias, 4), start=RESUME_START,
                       dated=dated, floor=floor if math.isfinite(floor) else None)

            self._settle_said = not self.unpause_fixed
        elif self._settle_said and at - self._resumed_at > RESUME_MEASURE:
            self._settle_said = False

            follow_log("player", "clock-resume-settled", bias=round(self._bias, 4),
                       after=round(at - self._resumed_at, 3))

    def _anchor(self, pos: float, at: float, tid, rate: float, slide, waiting: bool) -> None:
        """The words go on from this reading. `slide`: over SLEW_TIME where it is not far; the
        rest (a pause, another song, a seek, a resume, an audio hold) must not inherit a
        correction belonging to the anchor before. `waiting`: held at the same place as before."""
        held_back = pos - self._bias
        self._slew = 0.0 if not slide else self._slew

        if waiting and tid == self._pos_tid and abs(held_back - self._pos) < 0.01:
            held_back = self._pos               # stay exactly there

        if slide:
            # From the position actually being displayed, an unfinished slew included (and at
            # the rate it was shown with): readings can arrive faster than SLEW_TIME.
            behind = held_back - self.position(at)
            self._slew = -behind if abs(behind) <= SLEW_MAX else 0.0
            self._slew_at = at

        self._pos, self._at, self._pos_tid = held_back, at, tid
        self.rate = rate
        self._bias_tid = tid
        self._raw = pos

    def _count(self, leap: float, held: bool, at: float) -> None:
        """Spotify playing, over the bus: its position went `leap` further than the time did. A
        little forward is no sound (after a song starts, 0.10-0.25 s; a repeat switched, 0.13),
        and back again is that undone: the words count on. Anything else is a seek, as it says,
        and so is where it stands (`held`). Its first word after either can be a little early and
        is put right by the next one: that is the sound's."""
        if held:
            self._bias, self._over_at = 0.0, at

            return

        if abs(leap) < 0.04 and at - self._over_at < 0.06:
            return

        if abs(leap) < LEAP_LEAST or (self._audio_held and -LEAP < leap < 0.0):
            return                              # (the second: just off the place it stood at)

        if 0.0 < leap < LEAP or (-LEAP < leap < 0.0 and self._bias + leap > -2 * LEAP_LEAST):
            self._bias += leap
        elif abs(leap) >= LEAP:
            self._bias, self._over_at = 0.0, at

    def _at_rest(self, pos: float, tid, turned: float, was_moving: bool) -> None:
        """Spotify paused, over the bus (2026-12-15, recorded): it plays on for 0.26 s and says
        Paused as the sound ends, which is where the words stop and go on from. The position it
        gives meanwhile is only watched for a move."""
        if was_moving and tid == self._pos_tid:
            self._stop = (self.position(max(self._at, turned)), tid)
            self._rest = (tid, pos)
        elif self._rest is None or self._rest[0] != tid:
            # Found paused: where it says. A song not begun yet is not one that stopped.
            self._stop = (pos, tid) if pos > PIN_EDGE else None
            self._rest = (tid, pos)
        elif abs(pos - self._rest[1]) > REST_MOVED:
            self._stop, self._rest = None, (tid, pos)

    @property
    def held(self) -> bool:
        """Playing, but waiting at a seek's target for the sound (position())."""
        return self._audio_held and self.status == "Playing"

    @property
    def resumed_at(self) -> float:
        """When playback last resumed, by this clock's reckoning."""
        return self._resumed_at

    @property
    def resume_hold(self) -> float:
        """How far the words are moved for the last unpause: positive holds
        them back, negative pushes them on."""
        return self._bias

    def position(self, now: float | None = None) -> float:
        """Where the song is -- at `now` on the mono clock, which the window
        passes as the time of the frame it is making (LyricsView.frame_now),
        and otherwise this moment."""
        with self.lock:
            if self.status != "Playing":
                return self._pos

            if self._audio_held:
                return self._pos

            if now is None:
                now = mono()

            pos = self._pos + (now - self._at) * self.rate

            if self._slew:
                k = 1.0 - (now - self._slew_at) / SLEW_TIME

                if k <= 0.0:
                    self._slew = 0.0
                else:
                    pos += self._slew * k

            length = self.meta.get("length", 0.0)

            return min(pos, length) if length else pos

    def _pin(self, pos: float) -> None:
        """Silently seek a paused player to where it already says it is, to
        correct its audio drift; failure is ignored."""
        length = self.meta.get("length", 0.0)

        if pos < PIN_EDGE or (length and pos > length - PIN_EDGE):
            return

        if getattr(self.io, "app", DEVICE_APP) != DEVICE_APP:
            return

        try:
            self.io.seek(pos)
        except Exception:
            self._drop()

    def seek(self, seconds: float, keep_hold: bool = False) -> None:
        """Send the player somewhere; a hand seek drops the unpause hold,
        `keep_hold` (resyncs) keeps it."""
        self._slew = 0.0
        began = mono()

        try:
            self.io.seek(seconds)

            took = mono() - began

            if took > 0.1:
                follow_log("player", "clock-seek-slow", to=round(seconds, 3), took=round(took, 3))
        except Exception as e:
            follow_log("player", "clock-seek-failed", to=seconds,
                       err=repr(e)[:200])
            self._drop()
            return

        with self.lock:
            self._moved_to(seconds, began, began + (mono() - began) / 2, keep_hold)

    def _moved_to(self, seconds: float, began: float, at: float, keep_hold: bool = False) -> None:
        """The clock put where a seek sent at `began` goes (under the lock)."""
        self._sought_from, self._quiet = self._raw, None
        self._pos = self._raw = max(0.0, seconds)
        self._at = at
        # Over Spotify's port the words wait at the jump until it is heard playing: its first
        # readings sit at the target, and running ahead then stepping back restarts the word.
        self._audio_held = (bool(getattr(self.io, "holds_seeks", False)) or bool(self._port)
                            or self.dated)
        self._sought = (self._raw, began, self.tid)
        self._stop, self._rest = None, (self.tid, self._raw)
        self._measuring = False
        self._played_at = self._at
        self._landing, self._reseek = self.tid, None
        self._landing_to = (self._raw, began)

        if not keep_hold:
            self._bias = 0.0

    def can_hush(self) -> bool:
        """Whether a pause from here is silent at once (mpris_hush)."""
        return self.instant and self._pause_now is not None

    def _pause_quietly(self) -> bool:
        """Spotify paused with nothing heard after the press; the words stop there at once. Not
        while it waits for a seek's sound, nor at a song's end, where the next one may begin."""
        fn, at, length = self._pause_now, mono(), float(self.meta.get("length") or 0.0)

        if (not self.can_hush() or self.status != "Playing" or self._audio_held
                or length and self.position(at) > length - 2.0):
            return False

        where = fn(self.position)

        if where is None:
            return False

        took, at = mono() - at, mono()

        with self.lock:
            self._slew = self._bias = 0.0
            self._pos = self._raw = where
            self._at, self.status, self._pinned = at, "Paused", self.tid
            self._stop, self._rest, self._measuring = None, (self.tid, where), False
            self._quiet = (where, self.tid, at + HU.MOST + 0.3, False)

        follow_log("player", "clock-hushed", pos=round(where, 3), took=round(took, 4))
        return True

    def _still_quiet(self, got: dict) -> bool:
        """Whether this reading is still Spotify playing on unheard, or paused and not yet put back."""
        where, tid, until, seen = self._quiet
        at = float(got["at"])

        if got.get("tid") == tid and at < until:
            if got["status"] == "Playing":
                if not seen:
                    return True
            else:
                if not seen:
                    self._quiet = (where, tid, min(until, at + 0.3), True)

                if abs(float(got["pos"]) - where) > REST_MOVED:
                    return True

        self._quiet = None

        return False

    def sought(self, seconds: float, began: float, tid: str) -> bool:
        """A seek the editor sent Spotify itself at `began` (mono), taken as one of this clock's.
        Only over the port: left to the readings, one of under STOP_NEAR made while paused passed
        for pause bookkeeping and the words stayed where they were."""
        with self.lock:
            if not (self._port and tid and tid == self.tid and 0.0 <= mono() - began < SEEK_GRACE):
                return False

            follow_log("player", "clock-sought", to=round(seconds, 3), was=round(self._raw, 3),
                       status=self.status)

            self._slew = 0.0

            self._moved_to(seconds, began, began)
            return True

    def _resend(self, to: float, at: float, got: dict) -> None:
        """The click's seek again, off the reading thread, with the clock put where a seek puts it."""
        follow_log("player", "clock-reseek", to=round(to, 3))

        def run() -> None:
            try:
                self.io.seek(to)
            except Exception:                   # noqa: BLE001
                self._drop()

        threading.Thread(target=run, name="reseek", daemon=True).start()

        self.tid, self.status, self.meta = got["tid"], got["status"], got["meta"]
        self._pos = self._raw = to
        self._at = self._played_at = at
        self._pos_tid = self._bias_tid = got["tid"]
        self._sought = (to, at, got["tid"])
        self._stop, self._starting = None, False
        self._slew, self._bias, self._measuring = 0.0, 0.0, False
        self._audio_held = True

    def set_volume(self, v: float) -> None:
        v = max(0.0, min(1.0, v))

        try:
            self.io.set_volume(v)

            self.volume, self._vol_set_at = v, mono()
        except Exception:
            self._drop()

    def resync(self) -> None:
        """Seek to where we already are, re-read from the player, to flush
        Spotify's audio pipeline after a gapless hand-off."""
        if self.status != "Playing":
            return

        try:
            fresh = float(self.io.read(False).get("pos") or 0.0)
        except Exception:
            self._drop()
            return

        self.seek(max(0.0, fresh - RESYNC_NUDGE), keep_hold=True)

        self._pos_tid = None

    def resync_soon(self) -> None:
        """The same resync on a thread of its own, one at a time."""
        if self.status != "Playing" or self._resyncing:
            return

        self._resyncing = True

        def run() -> None:
            try:
                self.resync()
            except Exception:                   # noqa: BLE001
                pass
            finally:
                self._resyncing = False

        threading.Thread(target=run, name="resync", daemon=True).start()

    def command(self, name: str) -> bool:
        """PlayPause / Next / Previous / Shuffle / Repeat; False where the
        player would not."""
        try:
            if name == "PlayPause" and self._quiet is None and self._pause_quietly():
                return True

            if name not in ("Shuffle", "Repeat"):
                self._quiet = None

            self.io.command(name)
            return True
        except Exception:
            self._drop()
            return False


class Pump(QThread):
    """The thread that reads Spotify's position every frame, so a seek in
    Spotify's own window is stale for one frame; reads only, writes go
    direct."""

    read = pyqtSignal()

    def __init__(self, clock, every: float = SAMPLE_MS / 1000.0,
                 pin_pause=True, parent=None) -> None:
        super().__init__(parent)

        self.clock = clock
        self.every = every
        self.pin_pause = pin_pause
        self.last_tid: str | None = None
        self.last_stamp = 0.0           # when Spotify says it last changed (time.time()); 0: it did not say
        self._seen: tuple | None = None
        self._wake = threading.Event()
        self._going = True

    def stop(self) -> None:
        self._going = False

        self._wake.set()
        self.wait(2000)

    def _news(self) -> bool:
        """Whether the reading just taken needs the GUI thread: track or status
        changed, or a position moved while paused."""
        with self.clock.lock:
            now = (self.clock.tid, self.clock.status, self.clock._raw)

        was, self._seen = self._seen, now

        if was is None or now[:2] != was[:2]:
            return True

        return now[1] != "Playing" and abs(now[2] - was[2]) > READ_MOVED

    def run(self) -> None:                                  # pragma: no cover
        while self._going:
            try:
                want_vol = self.clock.wants_volume()
                got = self.clock.io.read(want_vol)
            except Exception as e:              # noqa: BLE001
                self.clock._failed(e)

                got = None
            except BaseException:
                self.clock.status = "Error"
                got = None

            if got is not None:
                pin = self.pin_pause

                self.clock.apply(got, want_vol,
                                 bool(pin() if callable(pin) else pin))

                self.last_tid = got.get("tid") or None
                self.last_stamp = float(got.get("stamp") or 0.0)

            if self._going and self._news():
                self.read.emit()

            self._wake.wait(self.every if self.clock.status != "Error"
                            else POLL_MS / 1000.0)
            self._wake.clear()
