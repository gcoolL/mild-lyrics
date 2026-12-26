"""What each frame shows, and the live link to the player."""

from __future__ import annotations

import time

from drawing.frame_clock import stride_of

from .. import keys as K, model as M
from ..audio import waveform
from ..links import push_render as PR
from ..widgets import glass as G
from .common import _flog, _fmt, _send_push, CHROME_HZ, PUSH_MS
from .widgets import RATE_DETENT, RATE_MAX, RATE_MIN


class Screen:
    """What each frame shows, and the live link to the player."""

    # ------------------------------------------------------------- painting
    def refresh(self, relayout: bool = True) -> None:
        """Redraw, and push to the player: every change comes through here, not
        only do()."""
        self.list.doc = self.doc
        self.wave.doc = self.doc

        self.fill_bar()
        if relayout:
            self.list.relayout(force=True)
            self.list.viewport().update()
        else:
            # A tap or a nudge: only the rows it changed (see LineList.touch).
            self.list.touch()

        self.wave.shown = self.list.selected_rows()
        self.wave.cursor = self.list.cursor

        if relayout:
            self._mark_words()

        self._mark_claims()
        self.wave.update()
        self._who()

        self._roman_note = self._roman_count()

        self.roman_wave_sw.setVisible(not self.classic() and self._doc_japanese())
        self._lane_note()

        who = " — ".join(x for x in (str(self.doc.meta.get("Artist") or ""),
                                     str(self.doc.meta.get("Title") or "")) if x)

        self.setWindowTitle(
            f"{'*' if self.dirty else ''}"
            f"{self.path.name if self.path else 'unsaved'}"
            + (f"   ({who})" if who else "")
            + "   —   Mild Lyrics TTML Editor")
        self.schedule_push()
        self.collab.after_refresh()

    def schedule_push(self) -> None:
        """Ask for a push soon, never putting one off: a running countdown is
        left alone, so the player is at most PUSH_MS behind."""
        if self.live.isChecked() and not self.push_timer.isActive():
            self.push_timer.start(PUSH_MS)

    def say(self, text: str) -> None:
        text = G.unnamed(text)

        self.status.setText(text)

        note = getattr(getattr(self, "start", None), "note", None)

        if note is not None:
            note.setText(text)
            note.setVisible(bool(text))

    def _moving(self) -> bool:
        """Whether the frames have anything to animate: the song, or a drag."""
        return (self.player.playing() or self.bar.dragging()
                or self.word_player.going()
                or getattr(self.player, "gliding", lambda: None)() is not None)

    def _wave_scroll(self) -> None:
        """Setting "wave_scroll": how the waveform moves (waveform.SCROLLS)."""
        got = str(K.config().get("wave_scroll", "sharp"))
        self.wave.scroll = got if got in waveform.SCROLLS else "sharp"

        self.wave.update()

    def _frame_cap(self) -> float:
        """The most frames a second, 0 for the screen's rate: the settings
        "fps_cap", or "fps_cap_play" while the song plays. Asked before every
        frame, so kept from the config file rather than read from it."""
        cap, playing = self._caps

        return playing if self.player.playing() else cap

    def frame_pos(self) -> float:
        """Where the song is at the time of the frame being drawn -- see
        frame_clock -- rather than at whatever moment this was asked. The
        playhead, the preview and the sync bar move by the same amount every
        refresh, which is what makes a stamp's place readable against them."""
        return max(0.0, self.player.place(self.frames.lag()))

    def hear_word(self, line: int, voice: int, k: int) -> None:
        """Play one word, and light it up on the strip, through an output of
        its own: the song is paused, and stays where it is."""
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls):
            return

        s = g.syls[k]

        if s.start is None or s.end is None or s.end <= s.start:
            return

        p = self.player
        was_playing = p.playing()
        path = p.heard() or getattr(self.wave, "_from", "")

        self.frames.wake()
        if not path:
            self._hear_word_there(s.start, s.end)

            self._word_lit = (line, voice, k, s)

            return

        self._word_lit = (line, voice, k, s)
        self._word_stop = None

        if was_playing:
            p.toggle()

        out = getattr(p, "out", None)

        if out is not None:
            device, volume = out.device(), out.volume()
        else:
            from PyQt6.QtMultimedia import QAudio

            device, volume = None, QAudio.convertVolume(
                p.volume(), QAudio.VolumeScale.LogarithmicVolumeScale,
                QAudio.VolumeScale.LinearVolumeScale)

        self.word_player.play(
            path, s.start, s.end, p.rate(), device, volume,
            wait=getattr(p, "DRAIN", 0.0) if was_playing else 0.0)

    def _hear_word_there(self, start: float, end: float) -> None:
        """hear_word with no file to cut the word from (Spotify, no copy kept):
        the player goes there and, the word over, back to where it was."""
        p = self.player

        from ..audio import wordplay as WP

        back = self._word_stop[2] if self._word_stop else p.position()

        if p.playing():
            p.toggle()

        start, end = max(0.0, start - WP.BEFORE), end + WP.AFTER

        self.seek(start)

        self._word_stop = (start, end, back)

        p.toggle()

    def _word_light(self) -> None:
        """How far into the word being played alone the sound is, to the strip."""
        got = None

        if self._word_lit is not None:
            i, v, k, s = self._word_lit
            g = self.doc.group(i, v)

            if g is None or not k < len(g.syls) or g.syls[k] is not s or not s.timed:
                self._word_lit = None       # edited away under it
            elif self.word_player.going():
                from sound import out_delay as OD

                by_hand = getattr(self.player, "by_hand", None)
                at = self.word_player.place(
                    OD.delay(blocks=True) + (by_hand() if by_hand else 0.0)
                    - self.frames.lag())

                if at is not None:
                    got = (i, v, k, at / max(1e-3, (s.end or s.start) - s.start))
            elif self._word_stop is not None:
                at = self.frame_pos() - s.start

                if 0.0 <= at <= s.end - s.start and self.player.playing():
                    got = (i, v, k, at / max(1e-3, s.end - s.start))
            else:
                self._word_lit = None

        self.wave.light(got)

    def _word_check(self) -> None:
        """Pause and go back once a word played by _hear_word_there is over."""
        a, b, back = self._word_stop
        pos = self.player.position()

        if pos < a - 0.5 or pos > b + 1.0:
            self._word_stop = None          # moved off by something else
        elif pos >= b:
            if self.player.playing():
                self.player.toggle()

            self.seek(back)

    def _pace(self) -> tuple[float, float, float, int]:
        """(this frame's time, refreshes a second, the song's speed, how many
        refreshes a frame is up while it plays), for the strip."""
        f = self.frames
        cap = self._frame_cap() if self.player.playing() else 0.0
        n = stride_of(f.hz, min(f.hz, cap) if cap > 0 else f.hz) or 1

        if self.player.playing() or not hasattr(self, "_paced"):
            self._paced = n

        return f.now(), f.hz, float(
            getattr(self.player, "_rate", 1.0) or 1.0), self._paced

    def _frame(self) -> None:
        if self._word_stop is not None:
            self._word_check()

        self._word_light()

        pos = self.frame_pos()

        self.wave.set_pos(pos, self.player.playing(), *self._pace())
        if self.list.mode == "drag":
            self.bar.set_pos(pos)

        if self.list.mode == "preview" or self.player.playing():
            self.list.set_pos(pos)

        # Everything else at the thirty a second it always had: a label set
        # every refresh is a relayout and a repaint of the glass under it,
        # and the clock's milliseconds change on every one.
        now = time.perf_counter()

        if now - self._chrome_at < 1.0 / CHROME_HZ:
            return

        self._chrome_at = now
        even = self.wave.even.told()

        if even is not None:
            _flog("strip-frames", span=round(self.wave.span, 3), hz=round(self.frames.hz, 2),
                  full=self.isFullScreen(), **even, **self.frames.told())

            late = sum(n for by, n in even["gaps"].items() if by > 1)

            if late > 100 and self._raw_left:       # one frame in ten a refresh late
                self._raw_left -= 1

                _flog("strip-raw", hz=round(self.frames.hz, 2), full=self.isFullScreen(),
                      late=late, **self.frames.raw())

        self._follow_tick(moved_only=True)
        self.clock_lbl.setText(_fmt(pos))
        self._set_play_btn()

        i, v, k = self.list.cursor
        g = self.doc.group(i, v)

        if self.list.mode == "drag":
            self.tap_lbl.setText(self._drag_hint())
        elif g and 0 <= k < len(g.syls):
            self.tap_lbl.setText(f"next: “{g.syls[k].text}”  "
                                 f"(line {i + 1}, syllable {k + 1}/{len(g.syls)})"
                                 + getattr(self, "_roman_note", ""))
        else:
            self.tap_lbl.setText(getattr(self, "_roman_note", "").lstrip(" ·"))

        off = float(getattr(self.player, "offset", lambda: 0.0)())

        self.offset_lbl.setText(f"offset {off:+.2f}s" if abs(off) >= 0.005 else "")
        if self.player.kind == "spotify" and not self.vol_slider.isSliderDown():
            self.sync_volume()

    def _drag_hint(self) -> str:
        """What the corner says in drag sync: the word under the pointer while
        one is running, and which row is up next while none is."""
        row = self.list.next_row

        if self.bar.dragging():
            g = self.doc.group(*row) if row else None
            k = self.bar.at

            return (f"dragging: “{g.syls[k].text}”"
                    if g and 0 <= k < len(g.syls) else "dragging")

        if row is None:
            return ""

        g = self.doc.group(*row)

        if g is None:
            return ""

        left = sum(1 for s in g.syls if not s.timed)

        return (f"next: {'ad-lib of ' if row[1] else ''}line {row[0] + 1}  "
                + (f"({left} of {len(g.syls)} untimed)" if left
                   else "(all timed — drag it again to redo it)"))

    _link_said: tuple | None = None         # what link_dot shows

    def _say_link(self, _state=None) -> None:
        """What the dot at the bottom says of Mild Lyrics: gone, silent, there, or the clock.
        Asked at every state row, since what it follows changes while the link stays up."""
        said = ("● no player", "Mild Lyrics is not running: using the editor's own clock.", False)

        if self.link.alive():
            if not self.link.last_state:
                said = "● Mild Lyrics", "Connected, but it has not answered yet.", False
            elif self.player.kind != "spotify":
                said = "● Mild Lyrics", "Connected. The words are timed against the local file.", True
            elif getattr(self.player, "following_player", bool)():
                where = self.player.where()
                said = ("● Mild Lyrics' clock", "Following what Mild Lyrics "
                        + ("plays." if where == "Mild Lyrics" else f"is on: {where}."), True)
            else:
                said = "● Mild Lyrics", "Connected. No song there: using the editor's own clock.", True

        if said == self._link_said:
            return

        self._link_said = said
        text, tip, good = said

        self.link_dot.setText(text)
        self.link_dot.setToolTip(tip)
        self.link_dot.setStyleSheet("color: #6fd08c" if good else "color: #8b8f9c")

    def _linked(self, on: bool) -> None:
        _flog("link", on=on)

        self._say_link()
        if on:
            self.link.flush()
            self._push()

    def _rate(self, v: int) -> None:
        """The speed slider moved. Snaps to 1x so full speed is one flick."""
        rate = v / 100.0

        if abs(rate - 1.0) < RATE_DETENT and v != 100:
            self.rate_slider.setValue(100)
            return

        self.rate_lbl.setText(f"{rate:.2f}×")
        self.player.set_rate(rate)
        if bool(K.config().get("rate_keep", False)):
            K.remember_soon(rate=round(rate, 3))

    def _rate_enabled(self, on: bool) -> None:
        for w in (self.speed_lbl, self.rate_slider, self.rate_lbl):
            w.setEnabled(on)

    def bump_rate_to(self, rate: float) -> None:
        """Put the slider at a speed, clamped to what it can say."""
        self.rate_slider.setValue(
            int(round(max(RATE_MIN, min(RATE_MAX, rate)) * 100)))

    def _volume(self, v: int) -> None:
        """The slider was moved -- unless it was this window that moved it."""
        self.vol_lbl.setText(f"{v}%")
        if self._vol_quiet:
            return

        self.player.set_volume(v / 100.0)
        if self.player.kind == "local" and bool(
                K.config().get("volume_keep", True)):
            self._vol_save.start()

    def _keep_volume(self) -> None:
        """Write the volume down, whenever the delay above has run out.

        Reads the slider rather than taking a number, so whatever fires it --
        the timer, or `closeEvent` on the way out -- keeps the same thing:
        where the slider was left.
        """
        if self.player.kind == "local" and bool(
                K.config().get("volume_keep", True)):
            K.remember(volume=self.vol_slider.value() / 100.0)

    def sync_volume(self) -> None:
        """Put the slider where the player really is, without answering back."""
        on = self.player.can_volume()

        self.vol_slider.setEnabled(on)
        self.vol_lbl.setEnabled(on)
        if not on:
            return

        want = int(round(self.player.volume() * 100))

        if want != self.vol_slider.value():
            self._vol_quiet = True

            self.vol_slider.setValue(want)

            self._vol_quiet = False

    FOLLOW_SLIP = 0.08

    def _follow_tick(self, moved_only: bool = False) -> None:
        """Tell the player where the local file is (and when it stops), only
        while showing there; `moved_only` speaks only after a jump."""
        want = self.live.isChecked() and self.player.kind == "local"

        if not want:
            if self._following:
                self._following = False
                self._follow_sent = None

                _flog("unfollow-sent", live=self.live.isChecked(),
                      kind=self.player.kind)
                self.link.unfollow()

            return

        pos, going = self.player.position(), self.player.playing()
        rate = float(getattr(self.player, "rate", lambda: 1.0)() or 1.0)
        # Held after a seek until the file moves: said, so the player does
        # not run the words on and then snap them back (the double-take).
        held = bool(getattr(self.player, "held", lambda: False)())
        now = time.monotonic()
        was = self._follow_sent

        if moved_only and was is not None:
            w_pos, w_going, w_rate, w_at, w_held = was
            guess = w_pos + ((now - w_at) * w_rate
                             if w_going and not w_held else 0.0)

            if (going == w_going and rate == w_rate and held == w_held
                    and abs(pos - guess) < self.FOLLOW_SLIP):
                return

        self._following = True
        self._follow_sent = (pos, going, rate, now, held)
        sent = self.link.follow(pos, going, rate, held, self._song_tid())

        _flog("follow-sent", pos=round(pos, 3), playing=going, rate=rate,
              held=held,
              moved=moved_only, sent=sent,
              queued=int(getattr(getattr(self.link, "sock", None),
                                 "bytesToWrite", lambda: -1)()))

    def _player_state(self, got: dict) -> None:
        """Put this document back when the player has stopped showing it, while
        "Show in Mild Lyrics" is on."""
        if not self.live.isChecked() or got.get("live"):
            return

        tid = self._song_tid()

        if tid and str(got.get("tid") or "") != tid:
            return

        now = time.monotonic()

        if now - self._repush_at < 1.0:
            return

        self._repush_at = now

        _flog("repush", state_tid=got.get("tid"), state_live=got.get("live"),
              state_pos=got.get("pos"))
        self._push()

    def _player_asked(self, got: dict) -> None:
        """A seek or pause made in Mild Lyrics, for the file timed here."""
        if got.get("ev") == "push-failed":
            self.say(f"the player did not take that — "
                     f"{got.get('why') or 'refused'}")
            return

        if self.player.kind != "local":
            return

        ev = str(got.get("ev") or "")

        if ev == "seek":
            try:
                to = float(got.get("to"))
            except (TypeError, ValueError):
                return

            self.seek(max(0.0, min(to, self.player.duration() or to)))
        elif ev == "toggle":
            self.toggle()

    def _live_toggled(self, on: bool) -> None:
        _flog("live-toggled", on=on)
        if on:
            self._push()
        else:
            self.link.release()

    def _push(self) -> None:
        """Show the player the timed lines (model.timed_only), nothing while
        nothing is timed; the track id only when timing against Spotify or a
        song taken over from there."""
        if not self.live.isChecked() or not self.doc.lines:
            return

        tid = self._song_tid()
        name = self.path.name if self.path else "unsaved"

        if len(self.doc.lines) >= PR.LONG:
            # A long song's render took 25-50ms of every tap's turn.
            if getattr(self, "_renderer", None) is None:
                self._renderer = PR.Renderer(self)

                self._renderer.ready.connect(self._pushed)

            self._push_n = getattr(self, "_push_n", 0) + 1
            self._push_to = (self._push_n, tid, name)

            self._renderer.ask(self._push_n, M.snapshot(self.doc))
            return

        shown = M.timed_only(self.doc)

        _send_push(self, len(shown.lines), M.to_ttml(shown) if shown.lines
                   else "", tid, name)

    def _pushed(self, n: int, lines: int, text: str) -> None:
        to = getattr(self, "_push_to", None)

        if to is None or to[0] != n or not self.live.isChecked():
            return                  # a newer push is on its way, or none wanted

        _send_push(self, lines, text, to[1], to[2])
