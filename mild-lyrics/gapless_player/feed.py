"""The writer: a thread that keeps the output fed and joins one song to the next."""

from __future__ import annotations

import os
import time

import numpy as np
from PyQt6.QtCore import QMetaObject, Qt, QThread, QTimer

from sound import out_delay as OD, sound_out as SO
from .commands import Commands
from .decode import _Song
from .joins import Joins
from .tuning import (
    _now, BUFFER, BUFFER_MOST, CHUNK, FX_CHUNK, FX_LEAST, HOLD_MOST, LOST_FOR, LOST_STEP,
    NATIVE, NEXT_WAIT, RAMP, RATE, STALLED, START_FOR, START_MS, STUCK_MOST, STUCK_OVER,
    TICK_MS, TRIM_MOST, UNDECODED, VOL_FLOOR,
)


class _Feed(Commands, Joins, QThread):
    """The writer, on its own thread: the songs' samples into one QAudioSink, each song's
    first sample straight after the last song's last (sing._Feed's way, for a run of songs)."""

    def __init__(self, owner) -> None:
        super().__init__(owner)

        self.o = owner
        self.cmds: list = []
        self.t = None
        self.sink = self.io = None
        self.ch = 2                         # channels the output was opened with (sound_out)
        self.songs: list[_Song] = []        # the heard one first, then any written after it
        self.nxt: _Song | None = None       # named to follow, decoding, not yet written
        self.heard: _Song | None = None
        self.on = False
        self.ended = False
        self.told = None                    # the song whose readiness (or failure) was told
        self.gen = 0
        self.pos_gen = 0
        self.rate = RATE
        self.tempo = 1.0                    # what songs are decoded at (the editor slows them)
        self.space = "off"                  # ...and through: SPACES (headphone sound)
        self.fixed = False                  # the output's rate is set (by the first song played)
        # Each song at its own rate (pw_out, Exclusive mode): decoded as it is, and a
        # song of another rate is not joined on: the output plays out, then opens again at its
        # rate (`switching`: since when it has been empty, waiting out the stream's own block).
        self.native = False
        self.native_why = ""                # why the last output for it would not open ("" when it did)
        self.switching: float | None = None
        self.switch_set = False
        self.written = 0                    # frames written since the output opened
        self.g = 0.0                        # the gain the last frame was written at
        # The volume is the output's (`R`), set as it plays: written into the samples it waited
        # out the queue, 0.25 s and more (2026-12-09). The samples carry each song's level over R,
        # so a join still steps exactly at its first sample.
        self.R = 1.0
        self.vols: list = []                # (song, volume) from the GUI, newest last
        self.poke = None                    # a 0 ms single shot on this thread: applies them at once
        self.last = None                    # (when the last tick ended, s queued then, wrote then)
        self.ahead = BUFFER
        self.waiting = None                 # since when the output is dry, waiting on the next song
        # The Stereo Enhancer (enhancer.Chain), on the samples after each song's level and before
        # the output's volume. Made with the output, at its rate; LATENCY frames behind what goes
        # in, which _where() takes off. `fx` its settings (None: off); `fx_next` a change from the
        # GUI thread, taken up at the next write without a restart (on or off restarts: "fx").
        self.fx = None
        self.fx_next = None
        self.chain = None
        self.flushed = False                # the chain's last LATENCY frames written at the end
        # A crossfade being written: {outs: [(song, its level as the fade began, gone within this many
        # frames instead or 0)], b, n frames, i done, from: i as it began}
        self.fading: dict | None = None
        self.coming: _Song | None = None    # asked for by a click (_turn), not heard yet: the clock is its already
        self.turn_n = 0.0                   # ...and the seconds what sounds fades out over under it
        self.turn_left: _Song | None = None     # ...and the same song at its old place, if it is a seek
        self.fade_by: float | None = None   # the last one: how far a's clock is ahead of b's, song seconds
        # A seek (and a speed, headphone or enhancer change) while playing: what is queued plays
        # on until the new place has sound, then the output is emptied and written from there.
        # Emptied at once, each lyric-line click was 0.18 s of silence (0.35 s 1 in 10, 12-13),
        # ffmpeg's start; Qt's player, 0.02. Since when (None: not holding).
        self.hold: float | None = None
        # The output sounds once it has taken more than `taken0` frames: what it had when it
        # opened, resumed or ran dry. Queued is not heard yet (an output takes 10-130 ms to
        # start): counted as heard, the clock ran ahead of the sound and was pulled back.
        self.taken0 = 0
        self.moving = False                 # it has: seen by the last mark
        self.began = 0.0                    # when it was last waited for (START_FOR)
        # An output can die by itself. Qt's sink then has no stream: it takes nothing, a pause and
        # a resume do nothing to it, and the clock stood still until the next seek opened another
        # (the editor, 2026-12-15, filmed after a click on its strip; read in Qt's source and made
        # to happen here, the cause on that machine not seen). _stuck looks for it at every tick,
        # _revive opens it again.
        self.took = (0, 0.0)                # (frames it had taken, since when no more)
        self.tries, self.revived = 0, 0.0   # times opened again in a row, when last
        self.place = (None, 0.0)            # (song, second of it) last known to be heard
        # No output opens for a moment while a headset goes and the system moves on to another.
        # Told as an error of the song, its good link was thrown away for new ones (2026-12-15,
        # a Bluetooth headset dropping out: nothing played again). The song waits instead.
        self.lost: float | None = None      # since when none has opened (None: not so)
        self.lost_n, self.again = 0, 0.0    # tries since then, when the next is due
        self.opened = 0                     # the rate an output last opened at
        self.fx_late = False                # the enhancer asked for before scipy was in: plain till then
        self.fade_heard = None              # (s long, done 0..1) of the one heard: for the GUI

    def send(self, what: str, arg=None) -> None:
        """A command, waking the writer where it sleeps (paused or stopped it does not tick)."""
        self.cmds.append((what, arg))

        t = self.t

        if t is not None:
            QMetaObject.invokeMethod(t, "start", Qt.ConnectionType.QueuedConnection)

    def run(self) -> None:
        self.t = QTimer()

        self.t.setInterval(TICK_MS)
        # Direct: this QThread object belongs to the GUI thread, and a slot of it is queued there
        # -- the writer ran on the GUI thread, and close()'s wait() kept it from ever quitting.
        self.t.timeout.connect(self.tick, Qt.ConnectionType.DirectConnection)

        # Not send(): restarting the tick's timer for each of a drag's volumes would hold it off.
        self.poke = QTimer()

        self.poke.setSingleShot(True)
        self.poke.setInterval(0)
        self.poke.timeout.connect(self._volume, Qt.ConnectionType.DirectConnection)
        self.t.start()
        self.exec()
        self.t.stop()
        self._close()
        self._drop_all()

    def set_volume(self, song, v: float) -> None:
        """GUI thread: `song`'s volume is now `v` (None: only the mute changed)."""
        self.vols.append((song, v))

        p = self.poke

        if p is not None:
            QMetaObject.invokeMethod(p, "start", Qt.ConnectionType.QueuedConnection)

    def _volume(self) -> None:
        """The volumes asked for, at once. One for a song being heard or written scales the
        output (R), and the songs queued after it with it: the change is heard now, on all of
        them. Any other song's level is only kept, for when it is written."""
        while self.vols:
            song, v = self.vols.pop(0)

            if song is None:
                continue

            v = max(VOL_FLOOR, v)

            if song is self.coming and song not in self.songs:
                k = v / (song.vol if song.vol > 0 else VOL_FLOOR)       # what sounds until it does, as well

                self.R *= k
                for s in self.songs:
                    s.vol *= k
            elif song in self.songs:
                k = v / (song.vol if song.vol > 0 else VOL_FLOOR)

                self.R *= k
                for s in self.songs[self.songs.index(song) + 1:] + ([self.nxt] if self.nxt else []):
                    s.vol *= k              # not floored: to 0 and back keeps their own levels

            song.vol = v

        self._sink_volume()

    # Off Windows Qt scales the samples by the output's volume as they are written (not the
    # stream's volume: PulseAudio's flat volumes), so a change is heard only once what is queued
    # (0.25-1 s) has played. To or from silence -- a mute, the editor's own audio taking over --
    # the queue is thrown away and written again at the new level (12-12: Mild Lyrics went on
    # being heard under the editor's file on Linux). Other steps are left to lag.
    SILENT = 0.02
    _said_vol = None

    def _sink_volume(self) -> None:
        if self.sink is None:
            return

        v = 0.0 if self.o._muted else min(1.0, self.R)
        was, self._said_vol = self._said_vol, v

        if (os.name != "nt" and self.on and was is not None and self.songs
                and (was <= self.SILENT) != (v <= self.SILENT) and self._queued() > 0):
            self._mark_heard()              # a song only just crossed into is told first
            self._restart(self.place[1])    # reopens the output, which comes back here
            return

        self.sink.setVolume(v)

    def _drop_all(self) -> None:
        """Every song let go of, with its ffmpeg."""
        self._drop_fade()
        for s in self.songs + [x for x in (self.nxt, self.coming) if x is not None]:
            s.close()

        self.songs, self.nxt, self.heard, self.coming = [], None, None, None

    def _close(self) -> None:
        self.hold = None

        if self.sink is not None:
            from PyQt6.QtMultimedia import QAudio

            # Qt 6.12 on Windows: stop() on a suspended sink leaves its stream thread running for
            # good, with ~0.5 MB and ~28 handles: one for each seek or song change made while
            # paused (411 in 5 hours, 2026-12-10). Emptied first (nothing is heard), it goes.
            # Emptied when playing too: Qt's PulseAudio/PipeWire output plays its queue out on
            # stop() (up to BUFFER_MOST), under the output opened next -- a seek on Linux was
            # heard as two copies of the song for a second (12-12).
            if self.sink.state() in (QAudio.State.SuspendedState, QAudio.State.ActiveState,
                                     QAudio.State.IdleState):
                self.sink.setVolume(0.0)
                self.sink.reset()

            self.sink.stop()

            self.sink = self.io = None

    def _open(self) -> bool:
        from PyQt6.QtMultimedia import QAudio, QAudioSink, QMediaDevices

        self._close()

        dev = self.o.dev

        if dev is None or (self.lost is not None and dev not in QMediaDevices.audioOutputs()):
            dev = QMediaDevices.defaultAudioOutput()    # none named, or the named one is gone

        dev = SO.fresh(dev)
        fmt = SO.float_format(dev, self.rate)       # mono for a headset in a call
        self.ch = fmt.channelCount()
        self.io = None

        if self.native:
            self.sink = NATIVE.Sink(dev, self.rate, self.ch)

            self.sink.setBufferSize(int(BUFFER_MOST * self.rate) * 4 * self.ch)

            self.io = self.sink.start()

            if self.io is None:             # refused (the rate, the device held by another app): Qt's, as without it
                self.native_why = getattr(self.sink, "err", "") or "it would not open"

                self.o._native_bad.emit(self.native_why)
                self.sink.stop()
            else:
                self.native_why = ""

        if self.io is None:
            self.sink = QAudioSink(dev, fmt)

            # Room for the most it may queue; how much is kept queued is `ahead`, grown in place.
            self.sink.setBufferSize(int(BUFFER_MOST * self.rate) * 4 * self.ch)

            self.io = self.sink.start()

        self.written, self.last, self.waiting = 0, None, None

        self._await_sound()
        OD.playing_to(dev)
        for s in self.songs:
            s.at = None

        self.chain, self.flushed = None, False
        self.fx_late = self.fx is not None and not self._fx_ready()

        if self.fx is not None and not self.fx_late:
            try:
                from sound import enhancer

                self.chain = enhancer.Chain(self.rate, self.fx)
            except Exception as e:          # scipy missing or broken: plain sound, said once
                self.fx = None

                self.o._fx_bad.emit(f"{type(e).__name__}: {e}"[:200])

        if self.io is None or self.sink.error() != QAudio.Error.NoError:
            self._close()
            return False

        self._sink_volume()

        self.opened = self.rate

        if self.lost is not None:
            away, self.lost, self.lost_n = time.monotonic() - self.lost, None, 0

            self.o._no_out.emit(self.gen, "back", round(away, 2))

        return True

    def _no_output(self) -> None:
        """None would open, while playing: the song keeps its place and tick() tries again, sooner
        when another is picked ("device"). After LOST_FOR it is paused there: an output that turns
        up much later does not start it by itself."""
        now = time.monotonic()

        if self.lost is None:
            self.lost, self.lost_n = now, 0

            self.o._no_out.emit(self.gen, "lost", 0.0)

        self.lost_n += 1

        self.again = now + min(LOST_STEP[1], LOST_STEP[0] * 2 ** (self.lost_n - 1))

        if now - self.lost > LOST_FOR:
            away, self.lost, self.on = now - self.lost, None, False

            self.o._no_out.emit(self.gen, "gave up", round(away, 2))

    def _await_sound(self) -> None:
        """The output is started (opened, resumed, or given sound after running dry): not heard
        until it has taken some of what is queued."""
        self.taken0 = self.written - self._queued()
        self.moving, self.began = False, time.monotonic()
        self.took = (self.taken0, self.began)

    def _gone(self) -> bool:
        """The output's stream has ended by itself: nothing it says of its queue is true."""
        if self.sink is None:
            return False

        from PyQt6.QtMultimedia import QAudio

        return self.sink.state() == QAudio.State.StoppedState

    def _stuck(self) -> str:
        """While playing: why no sound can come any more, "" while it can."""
        now, more = time.monotonic(), 2 ** min(self.tries, STUCK_MOST)
        head = self.songs[0]

        if self._gone():
            return "the output stopped"

        queued = self._queued()
        taken = self.written - queued

        if taken != self.took[0] or queued == 0:
            self.took = (taken, now)

            if self.moving and self.tries and now - self.revived > STUCK_OVER:
                self.tries = 0
        elif now - self.took[1] > STALLED * more:
            return "the output took nothing"

        for s in (head, self.coming):
            if (s is not None and s.url.isLocalFile() and s.dec is not None and not s.dec.ready()
                    and now - s.dec.born > UNDECODED * more):
                return "nothing was decoded"

        return ""

    def _revive(self, why: str) -> None:
        """Opened (and decoded) again from where it was last heard. At once the first time; an
        output that keeps dying is left alone a while longer before each try."""
        now = time.monotonic()

        if self.tries and now - self.revived < 0.25 * 2 ** min(self.tries, STUCK_MOST):
            return

        song, secs = self.place

        if self.coming is not None:
            song, secs = self.coming, self.coming.start_s
        elif song not in self.songs:
            song, secs = self.songs[0], self.songs[0].start_s

        self.tries, self.revived = self.tries + 1, now

        self.o._was_stuck.emit(why, round(secs, 3), self.tries)

        self.heard = song

        self._restart(secs)

    def _pace(self) -> None:
        """Look often while the first sound is waited for, so the clock starts with it."""
        soon = self.on and not self.moving and time.monotonic() - self.began < START_FOR
        ms = START_MS if soon else TICK_MS

        if self.t is not None and self.t.interval() != ms:
            self.t.setInterval(ms)

    def _queued(self) -> int:
        """Frames written and not yet taken by the output."""
        return (self.sink.bufferSize() - self.sink.bytesFree()) // (4 * self.ch) if self.sink is not None else 0

    def _lag(self) -> int:
        """Frames the enhancer holds back of what was given it."""
        return self.chain.latency() if self.chain is not None else 0

    def _rate_for_new(self) -> int | None:
        """The rate a song is decoded at now: the output's once that is set, else (None) its own."""
        return self.rate if self.fixed and not self.native else None

    SWITCH_AFTER = 0.15     # s the output stays open once empty: the stream's block is still sounding

    def _switch_rate(self) -> None:
        """The song written out and heard to its end: the output opened again at the next one's rate."""
        nxt, self.switching, self.switch_set = self.nxt, None, False

        if nxt is None or nxt.dec is None or not nxt.dec.ready():
            self.ended = True

            return

        for s in self.songs:
            s.close()

        self.songs, self.nxt, self.waiting = [nxt], None, None

        self._close()

        self.rate, self.fixed = nxt.dec.rate or RATE, True

        if not self._open():
            self._no_output()

    def _where(self):
        """(the song heard now, the second of it heard now, whether sound is coming out)."""
        if not self.songs:
            return None, 0.0, False

        if self.place[0] in self.songs and self._gone():
            return (*self.place, False)     # what its queue says is no longer true

        q = self._queued()
        taken = self.written - q
        h = taken - self._lag()
        heard = self.songs[0]

        for s in self.songs[1:]:
            if s.at is not None and (s.cross if s.cross is not None else s.at) <= h:
                heard = s

        if heard.at is None:
            return heard, heard.start_s, False

        return heard, heard.at_out(max(0, h - heard.at), self.rate), \
            q > 0 and self.on and taken > self.taken0

    def _mark(self, song, secs: float, on: bool) -> None:
        """Where the GUI thread's position() counts on from, not over a seek it made since. The
        output says where it is in steps of its period: a clock running on is only steered."""
        if self.coming is not None and song is not self.coming:
            song, secs, on = self.coming, self.coming.start_s, False    # what still sounds is not told

        o = self.o
        self.place = (song, secs)

        if o._pos_gen != self.pos_gen:
            return

        now = _now()
        s0, p0, t0, on0 = o._at

        if on and on0 and s0 is song:
            guess = p0 + (now - t0) * song.tempo
            err = secs - guess

            if abs(err) < 0.05:
                secs = guess + err * 0.1

        o._at = (song, secs, now, on)

    def _mark_heard(self) -> None:
        """Where the sound is, for the GUI's clock (and in `place`); a song just crossed into is told."""
        song, secs, on = self._where()

        if song is None:
            self.fade_heard = None

            return

        if on and not self.moving:
            # The first of it, just taken: the output takes it in blocks, and the clock runs
            # through the middle of them (_mark steers to their mean), not along their tops.
            step = self.written - self._queued() - self.taken0
            secs = max(song.start_s, secs - 0.5 * step * song.tempo / float(self.rate))

        self.moving = on

        self._fade_seen(self.written - self._queued() - self._lag())

        if self.coming is not None and song is not self.coming:
            self._mark(song, secs, on)
            return

        asked, self.coming = self.coming is not None, None
        crossed = song is not self.heard

        if crossed or asked:
            # The next song is heard now: the ones before it are done with.
            i = self.songs.index(song)
            outs = self.fading["outs"] if self.fading is not None else ()

            for s in self.songs[:i]:
                if not any(s is x[0] for x in outs):   # still fading out under it: _write_fade closes it
                    s.close()

            del self.songs[:i]

            self.heard = song

        self._mark(song, secs, on)          # before it is told: position() reads the new song's place
        if crossed and not asked:           # (one asked for is the GUI thread's song since it asked)
            self.o._crossed.emit(self.gen, song)

    def _restart(self, at_s: float, hold: bool = False) -> None:
        """The heard song from `at_s`, the output emptied of what was queued. A song already
        begun after it is named to follow again from 0:00, so a seek back keeps the join.
        `hold`: playing, what is queued plays on till the new place has sound (_held).
        Paused, the output is let go of, and opened when it plays, not opened to be suspended at
        once and resumed a moment later (every click on the editor's strip: see _stuck)."""
        if not self.songs:
            return

        if self.coming is not None:
            self._only(self.coming)

        if self.heard in self.songs:
            del self.songs[:self.songs.index(self.heard)]

        self._drop_fade()
        for s in self.songs[1:]:
            if self.nxt is None:
                self.nxt = s

                self._next_again(self._rate_for_new())
            else:
                s.close()

        del self.songs[1:]

        song = self.heard = self.songs[0]

        song.start(at_s, self._rate_for_new(), self.tempo, self.space)

        self.ended, self.told, self.waiting = False, None, None
        self.switching, self.switch_set = None, False

        if self.sink is not None:
            if hold and self.on and self.fading is None and self._queued() > 0:
                if self.hold is None:
                    self.hold = time.monotonic()

                for s in self.songs:
                    s.at = None             # nothing of it written yet: position() holds at at_s
            elif not self.on:
                self._close()
            elif not self._open():
                self._no_output()

        self._mark(song, song.start_s, False)

    def _held(self) -> bool:
        """Still holding: the old sound plays on. Once the new place has sound (or it has failed,
        or the queue has run out, or HOLD_MOST went by), the output is emptied and opened again."""
        if self.hold is None:
            return False

        head = self.songs[0] if self.songs else None
        dec = head.dec if head is not None else None

        if (dec is not None and not dec.ready() and not head.failed() and self.on
                and self._queued() > 0 and time.monotonic() - self.hold < HOLD_MOST):
            return True

        self.hold = None

        if not self._open():
            self._no_output()
            return True

        return False

    def _open_first(self) -> bool:
        """The output opened for the song at the head, at its own rate once that is known.
        False while it is not; an output that will not take the rate is opened at 48 kHz, the
        song decoded to it again. A rate that opened before is not what is wrong, at first: the
        output is gone (_no_output)."""
        head = self.songs[0]

        if head.dec is None or not head.dec.ready():
            return False

        if self.lost is not None and time.monotonic() < self.again:
            return False

        if not self.fixed:
            self.rate = head.dec.rate or RATE
            self.fixed = True

            if not self.native and self.nxt is not None and (self.nxt.dec is None or self.nxt.dec.asked != self.rate):
                self._next_again(self.rate)

        if self._open():
            return True

        if self.rate != RATE and (self.opened != self.rate or self.lost_n > 2):
            self.rate = RATE

            head.start(head.start_s, RATE, self.tempo, self.space)
            if self.nxt is not None:
                self._next_again(RATE)

            return False                    # opened next tick, when decoded at 48 kHz

        self._no_output()
        return False

    def tick(self) -> None:
        """The writer's round: what was asked, whether the songs decode and the output lives, then
        the output filled. With nothing playing and nothing left to tell, it goes to sleep."""
        o = self.o

        while self.cmds:
            what, arg = self.cmds.pop(0)

            if not self._command(what, arg):
                return

        if self.nxt is not None and self.nxt.failed():
            o._next_bad.emit(self.gen, self.nxt.failed())
            self.nxt.close()

            self.nxt = None

        head = self.songs[0] if self.songs else None

        if head is not None and self.told is not head and head.dec is not None:
            if head.failed():
                self.told = head
                self.on = False

                o._bad.emit(self.gen, head.failed())
            elif head.dec.ready():
                self.told = head

                o._ready.emit(self.gen, head)

        self._pace()
        if not self.on or head is None:
            self.last = None

            if not self.cmds and (head is None or head.dec is None or self.told is head):
                self.t.stop()               # asleep until send()

            return

        if self.hold is not None and self.moving:
            self.moving, self.began = False, time.monotonic()     # the new place is looked for often

        why = self._stuck()

        if why:
            self._revive(why)
            return

        if self.sink is None and not self._open_first():
            return

        if self._held():
            return

        if self.fx_late and self._fx_ready() and self.songs:
            self._mark_heard()               # scipy is in: the enhancer from where it is heard
            self._restart(self.place[1], hold=True)
            if self._held():
                return

        if self._turn_due():
            self._write()

    def _fx_ready(self) -> bool:
        """The chain can be made without importing scipy here (1.26 s on this thread)."""
        if self.fx is None:
            return True

        from sound import enhancer

        return enhancer.ready()

    def _fx_chunk(self) -> int:
        """Frames given to the enhancer at once, at most: more as the queue is grown for being late."""
        return max(FX_CHUNK, int(self.ahead * self.rate) // 2)

    def _write(self) -> None:
        """The output topped up to `ahead`, and what follows from it: the end, or another rate."""
        now = time.monotonic()
        queued = self._queued()

        if self.last is not None and self.last[2]:
            late, was_q = now - self.last[0], self.last[1]

            # Not run for longer than the queue lasted. (Not when it ran on time and the queue was
            # short: a song only starting to decode.)
            if late > was_q + 0.01 and late > 2.5 * TICK_MS / 1000.0:
                self._ran_dry(late, late - was_q)

        if self.switch_set:
            if queued:
                self.switching = None
            elif self.switching is None:
                self.switching = now
            elif now - self.switching >= self.SWITCH_AFTER:
                self._switch_rate()
                return

        if queued == 0 and self.moving:
            self._await_sound()             # ran dry: what is written now is not heard yet

        wrote, silent = self._top_up(queued, now)

        if self.ended and self.chain is not None and not self.flushed \
                and self.sink.bytesFree() // (4 * self.ch) >= self.chain.latency():
            # The song's last LATENCY frames are still in the chain: out after it, with silence.
            self.flushed = True
            n = self.chain.latency()

            self.io.write(SO.packed(self.chain.process(np.zeros((n, 2), np.float32)), self.ch))
            self.written += n

        if silent > 0.01:
            # The enhancer took longer than the queue lasted: not seen above, which times only the
            # wait between two writes (2026-12-16: half the sound gone, nothing logged).
            self._ran_dry(time.monotonic() - now, silent)

        self._mark_heard()

        q = self._queued()
        self.last = (time.monotonic(), q / float(self.rate), wrote)

        if self.waiting is not None and q == 0 and time.monotonic() - self.waiting > NEXT_WAIT:
            if self.nxt is not None:
                self.o._next_bad.emit(self.gen, "the next song was not decoded in time")
                self.nxt.close()

            self.nxt, self.ended, self.waiting = None, True, None

        if self.ended and q == 0 and (self.chain is None or self.flushed):
            if self.native:                 # pw-cat's own block is still sounding: SWITCH_AFTER more
                if self.switching is None:
                    self.switching = time.monotonic()

                if time.monotonic() - self.switching < self.SWITCH_AFTER:
                    return

                self.switching = None

            self.on = False

            self._close()
            self._mark_heard()
            self.o._done.emit(self.gen)

    def _ran_dry(self, late: float, silent: float) -> None:
        """The sound stopped for `silent` s, a write having come `late` s after the last one:
        more is kept queued from now on."""
        was, self.ahead = self.ahead, min(BUFFER_MOST, self.ahead * 2)

        self.o._gap.emit(round(late, 3), round(silent, 3), was, self.ahead)

    def _top_up(self, queued: int, now: float) -> tuple[bool, float]:
        """Sound written until `ahead` is queued or none is decoded: (whether there was any, how
        long the first of it came after the queue had run out, s)."""
        free = min(self.sink.bytesFree() // (4 * self.ch), int(self.ahead * self.rate) - queued)
        wrote, silent = False, None
        chunk = CHUNK

        if self.chain is not None:
            chunk = self._fx_chunk()

            if free < FX_LEAST and queued > int(self.ahead * self.rate) // 2:
                free, wrote = 0, True       # enough is queued: more at once later (not a short queue)

        fx, self.fx_next = self.fx_next, None

        if fx is not None and self.fx is not None:
            self.fx = fx

            if self.chain is not None:
                self.chain.set_state(fx)

        while free >= 256:
            fading = self.fading is not None
            k = self._write_fade(free) if fading else self._write_song(free, chunk)

            if k is None:
                continue

            if not k:
                break

            wrote = True

            free -= k
            if silent is None and self.chain is not None and not fading:
                silent = time.monotonic() - now - queued / float(self.rate) if queued else 0.0

        return wrote, silent or 0.0

    def _write_song(self, free: int, chunk: int) -> int | None:
        """A piece of the stream's last song, at its level and through the enhancer: frames written,
        0 when none are decoded, None to look again (a crossfade began, or the next song joined on)."""
        song, nxt = self.songs[-1], self.nxt
        dec = song.dec

        if song.at is None:
            song.at = self.written

            if len(self.songs) > 1:         # a new song in the stream: its own level at once
                self.g = song.vol / self.R

        if dec is None:
            return 0

        most = min(free, chunk)

        if nxt is not None and nxt.fade > 0:
            left = self._frames_left(song, nxt.cut)

            if left is not None and nxt.dec is not None and nxt.dec.ready() and nxt.dec.got \
                    and nxt.dec.rate == self.rate:
                n = int(nxt.fade * self.rate)      # seconds of sound: the speed is in `left`

                if left <= n:
                    self._begin_fade(song, nxt, max(int(0.5 * self.rate), left))
                    return None

                most = min(most, left - n)      # up to the fade's first frame exactly

        if dec.eof and not song.trimmed and nxt is not None and nxt.fade <= 0:
            song.trimmed = True

            dec.trim_end(int(TRIM_MOST * self.rate))

        data = dec.take(most)

        if not data:
            if dec.done():
                self._at_end(song)
                if self.songs[-1] is not song:
                    return None             # the next song's first sample, straight after

            return 0

        x = np.frombuffer(data, np.float32).reshape(-1, 2)
        out = self._levelled(x, song.vol / self.R)

        if self.chain is not None:
            out = self.chain.process(out)

        self.io.write(SO.packed(out, self.ch))
        if self.o._tap_on:
            self._tap(x, song)

        self.written += len(x)

        return len(x)

    def _levelled(self, x, want: float):
        """`x` at the song's level `want`, reached from the last piece's over RAMP, however long `x` is."""
        k = len(x)
        slew = k / (RAMP * self.rate)
        g0, g1 = self.g, self.g + max(-slew, min(slew, want - self.g))
        self.g = g1

        if g1 == g0:
            return x if g1 == 1.0 else x * np.float32(g1)

        r = min(k, int(RAMP * self.rate))
        out = x * np.float32(g1)
        out[:r] = x[:r] * np.linspace(g0, g1, r, dtype=np.float32)[:, None]

        return out

    def _tap(self, x, song) -> None:
        """What is about to count as written, for the visualiser: before the volume, as Qt's own
        tap has it (loudness is read from it)."""
        m = x.mean(axis=1).astype(np.float32, copy=False)

        for i in range(0, len(m), CHUNK):
            pos = song.at_out(self.written + i - song.at, self.rate)

            self.o._tapped.emit(self.gen, m[i:i + CHUNK].tobytes(), pos)
