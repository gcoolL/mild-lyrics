"""MusicVideo: the video playing behind the lyrics, kept on the song's clock."""

from __future__ import annotations

import threading

from PyQt6.QtCore import pyqtSignal, QObject, Qt, QTimer, QUrl

from drawing import frame_clock as FCK
from online import yt_captions as YC
from . import common
from .common import CUT_LEAD, DISK_LAND, DRIFT, FADE, FX, LAND, LEAD, log, SONG_LEAD
from .planes import _np, _rgb, Planes


class MusicVideo(QObject):
    """The muted player and its newest frame, as a QImage at most WIDE across."""

    changed = pyqtSignal()
    _done = pyqtSignal(object, int, float)

    def __init__(self) -> None:
        super().__init__()

        self.player = self.sink = None
        self.image = None           # the newest frame, None while there is nothing to show
        self.prev = None            # the picture before a cut (held, then faded under the new one) or
        self.prev_at = None         # ...fading out to the wall; when its fade began (None: still held)
        self.in_at = None           # when the picture appeared over the wall (fades in from then)
        self._outside = False       # the song is in a part the video lacks: late frames are not shown
        self.fx_start = None        # when the cut's effect began rising (None: no effect)
        self.fx_switch = None       # when the picture changed under it (it falls from there)
        self.effect = "flash"       # how a cut looks (CUT_EFFECTS)
        self._cut_b = None          # the song's second a known cut is at, once it is coming up
        self._cut_sent = False      # ...and whether the picture has been sent to its far side yet
        self.gen = 0                # bumped with every frame, for the wall's key
        self.decoded = 0            # frames the decoder handed over (the window's video-rate row)
        self.key = None
        self.runs: list | None = None
        self.length = 0.0
        self._next = None           # (planes, n): the newest frame for the worker; older ones are dropped
        self._slow_at = 0.0         # the last frame converted on the GUI thread (no numpy)
        self._cv = threading.Condition()
        self._sought = None         # (when, where) a seek went, until the picture moves on from it
        self.leads = {False: LEAD, True: 0.3, "song": SONG_LEAD}   # learnt per kind: YouTube takes seconds, a file ~0.1s
        self._disk = False
        self._rolling = False       # a frame has come since show(): only then does a seek land
        self._steady = False        # the picture is where the audio is: its frames are shown
        self._holding = False       # paused here to let the audio catch up
        self.song = None            # a song-clock file playing: {"covered": [(a, b)], "cuts": [t]}
        self.now_fn = None          # () -> (song position, playing): set by the window
        self.frame_dt = 1 / 30      # seconds between the video's frames, from their own times
        self._last_ts = -1.0
        self._cut_at = None         # song-clock file: the cut a frame at or past switches the picture
        self._n = 0
        self._rest = None           # resting (hidden in the tray): the show() to make again on wake()
        self.gpu = None             # () -> whether the window draws frames on the GPU (video_gl): planes, not converted

        self._done.connect(self._took)
        threading.Thread(target=self._convert, daemon=True, name="music-video").start()

    def _make(self) -> bool:
        if self.player is not None:
            return True

        try:
            from PyQt6.QtMultimedia import QMediaPlayer, QVideoSink
        except Exception:                                # noqa: BLE001
            return False

        self.player, self.sink = QMediaPlayer(self), QVideoSink(self)

        self.player.setVideoSink(self.sink)
        self.sink.videoFrameChanged.connect(self._frame)
        self.player.errorOccurred.connect(lambda *_a: self.stop())
        return True

    def show(self, key, url: str, length: float, runs: list, song: dict | None = None) -> None:
        """`song`: the file is a song-clock one (Store.build), on the song's own seconds."""
        if self._rest is not None:               # resting: opened on wake()
            self._rest = (key, url, length, runs, song)

            return

        if not self._make():
            return

        self.key, self.runs, self.length = key, runs, length

        self._set_song(song)

        self._disk = isinstance(url, QUrl) and url.isLocalFile()

        self._n += 1

        self._rolling = self._steady = self._holding = False
        self._sought = None

        self.player.setSource(url if isinstance(url, QUrl) else QUrl(url))

    def swap(self, url: QUrl, song: dict | None = None) -> None:
        """The same video from somewhere else (its file, once built): the picture up now stays
        until the new source's frames are at the song's moment."""
        if self._rest is not None:
            self._rest = self._rest[:1] + (url,) + self._rest[2:4] + (song,)

            return

        if self.player is None or self.key is None:
            return

        self._set_song(song)
        self._n += 1

        self._rolling = self._steady = self._holding = False
        self._sought = None
        self._disk = url.isLocalFile()

        self.player.setSource(url)

    def _set_song(self, song: dict | None) -> None:
        self.song, self._cut_at, self._cut_b, self._cut_sent = song, None, None, False

        if song is not None:
            self.runs, self.length = [(0.0, float("inf"), 0.0)], float(song.get("length") or 0.0)
            self.frame_dt = 1.0 / max(1.0, float(song.get("fps") or 30.0))

    def stop(self) -> None:
        if self._rest is not None:
            self._rest = ()                      # still resting, with nothing to open

        self.key = self.runs = self.song = None

        self._n += 1
        if self.player is not None:
            self.player.stop()
            self.player.setSource(QUrl())

        self.prev = None

        if self.image is not None:
            self.image = None

            self.gen += 1
            self.changed.emit()

    def rest(self) -> None:
        """Let go of the decoder while nothing is drawn (the tray); the last picture stays."""
        if self._rest is not None:
            return

        self._rest = ((self.key, self.player.source(), self.length, self.runs, self.song)
                      if self.player is not None and self.key is not None else ())

        self._n += 1
        if self.player is not None:
            p, s = self.player, self.sink
            self.player = self.sink = None

            p.stop()
            p.setSource(QUrl())
            p.deleteLater()
            s.deleteLater()

        self.prev = None

    def hold(self) -> None:
        """Paused where it is, not kept at the song: a paused sync() seeks after the clock."""
        if self.player is not None:
            from PyQt6.QtMultimedia import QMediaPlayer

            if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
                self.player.pause()

    def wake(self) -> None:
        """Out of rest: the same source opened again; sync() seeks it to the song."""
        got, self._rest = self._rest, None

        if got:
            self.show(*got)

    def _switched(self, now: float) -> None:
        """The picture changed (a cut landed, or it came or went): the effect peaks here."""
        if self.effect in FX:
            rise = FX[self.effect][0]                    # (at its height by the switch, even if it began late)
            self.fx_start = min(self.fx_start, now - rise) if self.fx_start is not None else now - rise
            self.fx_switch = now

    def _fade_out(self) -> None:
        """No picture for this part of the song: the last one goes, under the cut's effect."""
        if self.image is not None:
            now = FCK.mono()
            self.prev, self.prev_at, self.image = self.image, now, None

            self._switched(now)
            self.gen += 1
            self.changed.emit()

    def layers(self, now: float) -> list:
        """What the wall shows, bottom first, as [(image, opacity)]. The picture before a cut is held until the
        new one has landed; then fade cross-fades it (and fades the picture in and out), the other effects cover
        the change (fx()), and cut just changes."""
        fade = self.effect == "fade"

        if self.prev is not None:
            if self.prev_at is None:
                return [(self.prev, 1.0)]                 # held until the cut has landed

            k = (now - self.prev_at) / FADE if fade else 1.0

            if k < 1.0:
                return [(self.prev, 1.0), (self.image, k)] if self.image is not None else [(self.prev, 1.0 - k)]

            self.prev = None

        if self.image is None:
            return []

        a = min(1.0, (now - self.in_at) / FADE) if fade and self.in_at is not None else 1.0

        return [(self.image, a)]

    def fx(self, now: float) -> float:
        """How strong the cut's effect is, 0-1: rising to the switch, falling after it."""
        if self.fx_start is None or self.effect not in FX:
            return 0.0

        rise, fall = FX[self.effect]

        if self.fx_switch is None:                        # held at its height until the switch
            if now - self.fx_start > 3.0:                 # a cut that never landed
                self.fx_start = None

                return 0.0

            return min(1.0, (now - self.fx_start) / rise)

        k = (now - self.fx_switch) / fall

        if k >= 1.0:
            self.fx_start = self.fx_switch = None

            return 0.0

        return min(1.0, (self.fx_switch - self.fx_start) / rise) * (1.0 - max(0.0, k))

    def fading(self, now: float) -> bool:
        return (self.fx(now) > 0.0 or (self.prev is not None and self.prev_at is not None)
                or (self.effect == "fade" and self.in_at is not None and now - self.in_at < FADE))

    def _frame(self, frame) -> None:
        """Copy the frame's planes out here and convert them on the worker, or hand them on as they are when the
        window draws on the GPU (Planes). Without numpy, or for an odd pixel format, toImage() here, at most 15
        times a second."""
        if self.key is None:
            return

        self.decoded += 1

        from PyQt6.QtMultimedia import QVideoFrame, QVideoFrameFormat

        F = QVideoFrameFormat.PixelFormat
        fmt = frame.pixelFormat()
        ts = frame.startTime() / 1e6 if frame.startTime() >= 0 else -1.0    # the frame's own second

        if _np() is not None and fmt in (F.Format_NV12, F.Format_YUV420P) \
                and frame.map(QVideoFrame.MapMode.ReadOnly):
            try:
                planes = []

                for i in range(frame.planeCount()):
                    ptr = frame.bits(i)

                    ptr.setsize(frame.mappedBytes(i))
                    planes.append((bytes(ptr), frame.bytesPerLine(i)))

                job = ("nv12" if fmt == F.Format_NV12 else "i420", frame.width(), frame.height(), planes)
            finally:
                frame.unmap()

            if self.gpu is not None and self.gpu():      # drawn as they are: nothing to convert
                self._took(Planes(*job), self._n, ts)
                return

            with self._cv:
                self._next = (job, self._n, ts)

                self._cv.notify()

            return

        now = FCK.mono()

        if now - self._slow_at < 1 / 15:
            return

        self._slow_at = now
        img = frame.toImage()

        if not img.isNull():
            self._took(img.scaledToWidth(common.WIDE, Qt.TransformationMode.SmoothTransformation)
                       if img.width() > common.WIDE else img, self._n, ts)

    def _convert(self) -> None:
        """YUV planes to a half-size RGB image, off the GUI thread, one worker for good."""
        while True:
            with self._cv:
                while self._next is None:
                    self._cv.wait()

                job, n, ts = self._next
                self._next = None

            try:
                img = _rgb(*job)

                if img is not None and img.width() > common.WIDE:
                    img = img.scaledToWidth(common.WIDE, Qt.TransformationMode.SmoothTransformation)
            except Exception:                            # noqa: BLE001
                img = None

            self._done.emit(img, n, ts)

    def _took(self, img, n: int, ts: float = -1.0) -> None:
        if n != self._n:
            return

        if not self._rolling:
            self._rolling = True

            if self.song is not None and self.now_fn is not None:
                QTimer.singleShot(0, lambda: self._resync(n))     # to the song's moment now, not a poll on

        if ts >= 0.0:
            if self._last_ts >= 0.0 and 0.005 < ts - self._last_ts < 0.2:
                self.frame_dt += 0.2 * (ts - self._last_ts - self.frame_dt)

            self._last_ts = ts

        if self.song is not None and not self._song_frame(ts):
            return

        if img is not None and self.key is not None and self._steady and not self._outside:
            self._put(img)
            self.changed.emit()

    def _put(self, img) -> None:
        """`img` is the picture now, under the cut's effect where it follows a cut or the bare wall."""
        now = FCK.mono()

        if self.image is None and self.prev is None:
            self.in_at = now                              # out of the wall: its effect, or a fade in

            self._switched(now)

        if self.prev is not None and self.prev_at is None:
            self.prev_at = now                            # the cut has landed: the new picture shows

            self._switched(now)

        self.image = img

        self.gen += 1

    def _song_frame(self, ts: float) -> bool:
        """Song-clock file: whether a frame is at the song's moment (shown, else dropped); it also
        tells a seek's landing and a cut's switch, by the frame's own time."""
        if ts < 0.0 or self.now_fn is None:              # no frame times: by the seek alone
            self._steady = self._sought is None

            return True

        pos, _playing = self.now_fn()

        if self._sought is not None and abs(ts - self._sought[1]) < 0.25:
            took = FCK.mono() - self._sought[0]
            self.leads["song"] = max(0.03, min(1.0, 0.5 * self.leads["song"] + 0.5 * took))
            self._sought = None

            log("landed", took=round(took, 3), lead=round(self.leads["song"], 3))

        self._steady = abs(ts - pos) <= DRIFT

        if self._steady and self._cut_at is not None and ts >= self._cut_at - 0.01:
            self._cut_at = None

            if self.image is not None:                   # the picture before the cut, held under it
                self.prev, self.prev_at = self.image, None

        return self._steady

    def _resync(self, n: int) -> None:
        if n == self._n and self.now_fn is not None and self.key is not None:
            self.sync(*self.now_fn())

    def _cut_fx(self, n: int, c: float) -> None:
        """Song-clock file: a cut is coming up; its effect rises, and the frame at it switches."""
        if n != self._n or self._cut_b != c:
            return

        if self.effect in FX:
            self.fx_start, self.fx_switch = FCK.mono(), None

        self._cut_at = c

    def _sync_song(self, pos: float, playing: bool) -> None:
        """sync() on a song-clock file: its seconds are the song's, its cuts already in it. Seeks
        aim `lead` on and keep playing; frames show once at the song's moment (_song_frame)."""
        from PyQt6.QtMultimedia import QMediaPlayer

        P = QMediaPlayer.PlaybackState

        if not any(a - 0.01 <= pos < b for a, b in self.song.get("covered") or []):
            if self.player.playbackState() == P.PlayingState:
                self.player.pause()                      # a part of the song the video does not have

            self._outside = True

            self._fade_out()
            return

        self._outside = False
        now, have = FCK.mono(), self.player.position() / 1000.0

        if not playing:                                  # paused: the picture is where the audio is
            self._sought, self._cut_b, self._cut_at = None, None, None

            if self.player.playbackState() == P.PlayingState:
                self.player.pause()

            if abs(pos - have) > 0.05:
                self.player.setPosition(int(pos * 1000))

            return

        if self.player.playbackState() != P.PlayingState:
            self.player.play()

        if self._sought is not None and now - self._sought[0] < LAND:
            return                                       # landing is told by its frame (_song_frame)

        self._sought = None

        if self._cut_b is not None and not (self._cut_b - 2.0 < pos < self._cut_b + 1.0):
            self._cut_b = self._cut_at = None

        if self._cut_b is None and self.image is not None:
            c = next((c for c in self.song.get("cuts") or [] if pos < c <= pos + CUT_LEAD), None)

            if c is not None:
                self._cut_b, n = c, self._n
                rise = FX[self.effect][0] if self.effect in FX else 0.0

                QTimer.singleShot(int(max(0.0, c - pos - rise) * 1000), lambda: self._cut_fx(n, c))

        if abs(pos - have) > DRIFT:
            target = pos + self.leads["song"]
            self._sought, self._cut_b, self._cut_at = (now, target), None, None

            self.player.setPosition(int(target * 1000))
            log("seek", pos=round(pos, 2), was=round(have, 2), to=round(target, 2))

    @property
    def lead(self) -> float:
        return self.leads[self._disk]

    def drive(self, key, song: dict, effect: str) -> None:
        """Frames are handed in by feed(), not played: a renderer on its own clock (video_export)."""
        self.key, self.effect = key, effect

        self._set_song(song)

        self._steady, self._rolling = True, True

    def feed(self, img, pos: float) -> None:
        """The song-clock file's frame at `pos`, from feed()'s caller: shown as _took and
        _sync_song would show it, with the cuts' effects timed on the song's seconds."""
        if self.key is None or self.song is None:
            return

        if not any(a - 0.01 <= pos < b for a, b in self.song.get("covered") or []):
            self._cut_b = self._cut_at = None

            self._fade_out()                             # a part of the song the video does not have
            return

        if self._cut_b is not None and not (self._cut_b - 2.0 < pos < self._cut_b + 1.0):
            self._cut_b = self._cut_at = None

        rise = FX[self.effect][0] if self.effect in FX else 0.0

        if self._cut_b is None and self.image is not None:
            c = next((c for c in self.song.get("cuts") or [] if pos < c <= pos + max(rise, 1e-3)), None)

            if c is not None:
                self._cut_b = self._cut_at = c

                if self.effect in FX:
                    self.fx_start, self.fx_switch = FCK.mono(), None

        if self._cut_at is not None and pos >= self._cut_at - 0.01:
            self._cut_at = None

            if self.image is not None:                   # the picture before the cut, held under it
                self.prev, self.prev_at = self.image, None

        if img is not None:
            self._put(img)

    def _let_go(self, n: int) -> None:
        from PyQt6.QtMultimedia import QMediaPlayer

        if n == self._n and self._holding and self.player is not None:
            self._holding, self._steady = False, True

            if self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
                self.player.play()

    def _cut_go(self, n: int, b: float) -> None:
        """A known cut, from a file: to its far side now, landing as the song gets to it."""
        if n != self._n or self._cut_b != b or self.player is None or self.key is None:
            return

        target = b + YC.shift_at(self.runs, b + 0.01) + DISK_LAND

        if self.image is not None:
            self.prev, self.prev_at = self.image, None

        if self.effect in FX and self.effect != "dip":
            self.fx_start, self.fx_switch = FCK.mono(), None   # up now, over the ~0.1s the seek

        self._steady = self._holding = False                         # takes: no still frame before it
        self._cut_sent = True
        self._sought = (FCK.mono(), target)

        self.player.setPosition(int(target * 1000))
        self.player.play()

    def _dip_go(self, n: int, b: float) -> None:
        if n == self._n and self._cut_b == b and self.effect == "dip":
            self.fx_start, self.fx_switch = FCK.mono(), None     # dark by the cut

    def _see_cut(self, pos: float) -> None:
        """A cut the map knows of, within CUT_LEAD: the picture is sent to its far side in time."""
        here = YC.shift_at(self.runs, pos)
        far = lambda t: abs(YC.shift_at(self.runs, t) - here) > DRIFT
        lo, hi = pos, pos + CUT_LEAD

        if not far(hi):
            return

        for _ in range(12):              # the second it changes at
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if far(mid) else (mid, hi)

        b, n = hi, self._n
        self._cut_b, self._cut_sent = b, False

        if self._disk:                   # a file: sought on time by a timer, so it lands at the cut itself
            QTimer.singleShot(int(max(0.0, b - pos - DISK_LAND) * 1000), lambda: self._cut_go(n, b))
            if self.effect == "dip":
                QTimer.singleShot(int(max(0.0, b - pos - FX["dip"][0]) * 1000), lambda: self._dip_go(n, b))
        else:                            # YouTube: seeks take seconds; now, and held (see sync)
            self._cut_sent = True

            if self.effect == "dip":
                self.fx_start, self.fx_switch = FCK.mono(), None

    def sync(self, pos: float, playing: bool) -> None:
        """Keep the picture at the video's moment for the song's `pos`."""
        if self.key is None or not self.runs or self.player is None:
            return

        from PyQt6.QtMultimedia import QMediaPlayer

        P = QMediaPlayer.PlaybackState

        if not self._rolling:            # a seek before the first frame is dropped, or stalls it
            if self.player.playbackState() != P.PlayingState:
                self.player.play()

            return

        if self.song is not None:
            self._sync_song(pos, playing)
            return

        if playing and self._cut_b is None and len(self.runs) > 1 and self.image is not None:
            self._see_cut(pos)

        if self._cut_b is not None and not (self._cut_b - 2.0 < pos < self._cut_b + 1.0):
            self._cut_b, self._cut_sent = None, False

        if self._cut_b is not None and self._cut_sent:    # sent to the far side of the cut
            at = pos + YC.shift_at(self.runs, self._cut_b + 0.01)
        else:
            at = pos + YC.shift_at(self.runs, pos)

        if at < 0 or (self.length and at > self.length):
            if self.player.playbackState() == P.PlayingState:
                self.player.pause()      # a part of the song the video does not have: the wall shows

            self._outside = True

            self._fade_out()
            return

        self._outside = False
        now, have = FCK.mono(), self.player.position() / 1000.0

        if not playing:                  # paused: the picture stops where the audio is, and follows a scrub
            self._sought, self._holding = None, False   # (nothing moves while paused: nothing to wait for)

            if self.player.playbackState() == P.PlayingState:
                self.player.pause()

            if abs(at - have) > DRIFT:
                self.player.setPosition(int(at * 1000))

            self._steady = True

            return

        if self._sought is not None:     # a seek re-sent before it lands stalls it again, for good
            when, where = self._sought

            if self.player.playbackState() != P.PlayingState:
                self.player.play()       # landing is told by moving; a paused picture never would

            if abs(have - where) < 0.05 and now - when < LAND:
                return

            self._sought = None
            lo = 0.3 if self._disk else 1.0
            self.leads[self._disk] = max(lo, min(6.0, 0.5 * self.lead + 0.5 * (now - when + 0.5)))

        off = at - have                  # > 0: the picture is behind

        if off > DRIFT or -off > self.lead + 1.0:     # behind, or a seek back: aim past the audio by
                                                      # how long a seek takes to land, then hold
            self._steady = self._holding = False

            if self.image is not None:   # a cut (the video's extra part, a seek): hold the last
                self.prev, self.prev_at = self.image, None     # picture, cross-fade once landed

            self._sought = (now, at + self.lead)

            self.player.setPosition(int((at + self.lead) * 1000))
            self.player.play()
            return

        if off < -DRIFT or (self._holding and off < -0.05):
            self._holding = True         # a little ahead (a seek's lead): held until the audio is there,

            if self.player.playbackState() == P.PlayingState:      # not merely within DRIFT of it
                self.player.pause()

            if -off < 0.3:               # nearer than the next poll: let go on time, not up to 250ms late
                n = self._n

                QTimer.singleShot(int(-off * 1000), lambda: self._let_go(n))

            return

        self._holding, self._steady = False, True

        if self.player.playbackState() != P.PlayingState:
            self.player.play()
