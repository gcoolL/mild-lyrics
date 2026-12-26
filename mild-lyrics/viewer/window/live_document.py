"""Files dropped on the window, and the editor's document shown as it is edited."""

from __future__ import annotations

import pathlib
import threading
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtGui import QImage

import lyric_doc as SL
import lyric_sources as LS
import offload
import renderers as RD
from words import lyric_formats as LF
from ..defaults import OWN_PLAYER_APP
from ..event_log import _flog_caller, follow_log
from ..pictures import _droppable, blurred_cover, LAY_SLICE_S, palette_of
from ..tuning import (
    FOLLOW_AGAIN, FOLLOW_CLOSE, FOLLOW_DRIFT, FOLLOW_END, FOLLOW_END_OWN, FOLLOW_GONE, FOLLOW_PARK,
    FOLLOW_REST, FOLLOW_STEADY, FOLLOW_TRIES, mono,
)


class LiveDocument:
    """Files dropped on the window, and the editor's document shown as it is edited."""

    def dragEnterEvent(self, ev) -> None:            # noqa: N802 (Qt name)
        if ev.mimeData().hasUrls() and any(
                _droppable(u) for u in ev.mimeData().urls()):
            ev.acceptProposedAction()

    def dragMoveEvent(self, ev) -> None:             # noqa: N802 (Qt name)
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev) -> None:                 # noqa: N802 (Qt name)
        for url in ev.mimeData().urls():
            path = url.toLocalFile()
            kind = _droppable(url)

            if kind == "lyric" and self.show_dropped_lyric(path):
                ev.acceptProposedAction()
                return

            if kind == "image" and self.show_dropped_art(path):
                ev.acceptProposedAction()
                return

        self.toast("nothing in that I can read")

    def timeline_of(self, body):
        """A parsed document as drawable lines, with the fetcher's syllable
        settings."""
        return SL.timeline(body, split=self.fetcher.split,
                           threshold=self.fetcher.threshold) if body else None

    def show_dropped_lyric(self, path: str) -> bool:
        """Put a lyric file from disk on screen (TTML or any lyric_formats
        format) and keep it for this track; R removes it."""
        try:
            body = LF.read(path)
            lines = self.timeline_of(body)
        except Exception as exc:                       # noqa: BLE001
            self.toast(f"could not read that file — {type(exc).__name__}: {exc}")
            return False

        if not lines:
            self.toast("no timed lines in that file")
            return False

        tid, name = self.clock.tid, pathlib.Path(path).name

        self.unfollow_editor(pause=False)

        self.dropped = tid
        self.dropped_from = name
        self.from_editor = False
        timed = sum(1 for ln in lines if ln.get("start") is not None)

        if tid:
            LS.forget(tid)
            LS.save_dropped(tid, SL.payload(body), name)

        def up(job) -> None:
            self.put_up_laid(tid, lines, body, job)
            if self.review_on_ttml:
                QTimer.singleShot(0, lambda: self.auto_review(name))

            self.toast(f"{name} — {timed}/{len(lines)} lines timed · Y to review it")

        self.lay_first(tid, lines, up, name)
        return True

    def lay_first(self, tid: str, lines, then, name: str = "") -> None:
        """then(job) once `lines` are laid out. A document longer than any
        song (RD.LONG_DOC: text art) is laid a slice a turn first, with the
        old words still moving, not in one first paint (lyrics_gui.md,
        2026-11-08); a song goes straight up, then(None)."""
        self._lay_job = None

        if len(lines) <= RD.LONG_DOC:
            then(None)
            return

        laid = self.build_lines(lines)
        job = {"tid": tid, "lines": laid, "cache": {}, "i": 0, "then": then,
               "width": self._lyr_width(),
               "japanese": any(SL.KANA.search(ln.get("text") or "")
                               for ln in laid)}
        self._lay_job = job

        self.toast(f"{name or 'lyrics'} — laying out {len(lines)} lines…")
        QTimer.singleShot(0, lambda: self._lay_step(job))

    def _lay_step(self, job) -> None:
        if self._lay_job is not job:
            return                          # replaced, or let go

        if self.dropped != job["tid"]:
            self._lay_job = None            # removed (R) while laying out

            return

        end = time.perf_counter() + LAY_SLICE_S
        laid = job["lines"]
        held = self.lines, self.japanese, self.layout_cache
        self.lines, self.japanese = laid, job["japanese"]
        self.layout_cache = job["cache"]

        try:
            while job["i"] < len(laid) and time.perf_counter() < end:
                self.layout_line(job["i"], job["width"])
                job["i"] += 1
        except Exception:                               # noqa: BLE001
            job["i"], job["cache"] = len(laid), {}      # the first paint will
        finally:
            self.lines, self.japanese, self.layout_cache = held

        if job["i"] < len(laid):
            QTimer.singleShot(1, lambda: self._lay_step(job))
            return

        self._lay_job = None

        job["then"](job)

    def put_up_laid(self, tid: str, lines, body, job) -> None:
        """on_lyrics, then the lay_first job's rows kept for every line laid
        from the same timed pieces at the same settings. The job's lines
        lack the credits row, so a top one shifts them by one."""
        self.on_lyrics(tid, lines, body, force=True)
        if not job or not job["cache"] or tid != self.clock.tid:
            return

        laid, now = job["lines"], self.lines
        shift = 1 if now and now[0].get("credits") else 0

        for key, out in job["cache"].items():
            i = key[0]

            if type(i) is not int or len(key) != 7 or not 0 <= i + shift < len(now):
                continue

            a, b = laid[i], now[i + shift]

            if (a.get("pieces") == b.get("pieces")
                    and a.get("pieces_roman") == b.get("pieces_roman")
                    and self.line_ink(a) == self.line_ink(b)):
                self.layout_cache.setdefault((i + shift, *key[1:]), out)

    def restore_dropped(self) -> bool:
        """Put this track's dropped file back up on returning to it, marked
        dropped."""
        tid = self.clock.tid

        if not tid or self.dropped == tid:
            return False

        got = LS.dropped_for(tid)

        if not got:
            return False

        body, name = got

        try:
            lines = self.timeline_of(body)
        except Exception:                                # noqa: BLE001
            return False

        if not lines:
            return False

        self.dropped = tid
        self.dropped_from = name

        self.lay_first(tid, lines,
                       lambda job: self.put_up_laid(tid, lines, body, job), name)
        return True

    def show_live_lyric(self, xml: str, name: str = "the editor") -> bool:
        """A document pushed over the live link, shown like a drop, quietly;
        says only when it could not be read."""
        try:
            body = LS.parse_ttml(xml)
            lines = self.timeline_of(body)
        except Exception as exc:                       # noqa: BLE001
            return self._take_live(None, None, name,
                                   f"{type(exc).__name__}: {exc}")

        return self._take_live(body, lines, name, "")

    def show_live_lyric_soon(self, xml: str, name: str = "the editor") -> None:
        """show_live_lyric with reading done in the offload pool, only the
        newest push waiting; failures go to the screen and the editor."""
        self._live_gen += 1

        job = (self._live_gen, xml, name, self.fetcher.split,
               self.fetcher.threshold)

        with self._live_lock:
            self._live_want = job

            if self._live_busy:
                return

            self._live_busy = True

        threading.Thread(target=self._live_work, name="live-read",
                         daemon=True).start()

    def _live_work(self) -> None:
        while True:
            with self._live_lock:
                job, self._live_want = self._live_want, None

                if job is None:
                    self._live_busy = False

                    return

            gen, xml, name, split, threshold = job

            try:
                # Out of this process where there is a pool (offload.py), so
                # the reading does not hold the window's GIL either.
                body, lines = offload.call(LS.read_pushed, xml, split,
                                           threshold)
                err = ""
            except Exception as exc:                   # noqa: BLE001
                body, lines, err = None, None, f"{type(exc).__name__}: {exc}"

            self.live_read.emit((gen, body, lines, name, err))

    def _live_read(self, got) -> None:
        gen, body, lines, name, err = got

        if gen != self._live_gen:
            return                      # a newer push is on its way

        if not self._take_live(body, lines, name, err):
            why = (f"could not read it — {err}" if err
                   else "no lines in it")
            link = getattr(self, "link", None)

            if link is not None:
                link.tell_editor({"ev": "push-failed", "why": why})

    def _take_live(self, body, lines, name: str, err: str) -> bool:
        """The rest of show_live_lyric, once the document has been read."""
        if err:
            self.toast(f"{name}: could not read that — {err}")
            return False

        if not lines:
            self.toast(f"{name}: no lines in that")
            return False

        follow_log("player", "push-shown", was_live=self.live_shown(),
                   tid=self.clock.tid, dropped=self.dropped,
                   from_editor=self.from_editor, lines=len(lines))
        if not self.live_shown():
            self.toast(f"following {name}")
            if self.body is not None:
                self.own_body = self.body

        if self._before_editor is None:
            self._before_editor = (self.review_marks, self.review_side,
                                   self.view == "review",
                                   self._rev_home_renderer or self.renderer,
                                   self.renderer)

        self.dropped = self.clock.tid
        self.dropped_from = str(name or "the editor")
        self.from_editor = True

        self.on_lyrics(self.clock.tid, lines, body, force=True)
        if self.review_on_editor and not self._rev_auto_editor:
            # Once per editor, not per push: closing the review while the
            # editor goes on pushing is a choice, and it stays made.
            self._rev_auto_editor = True

            QTimer.singleShot(0, lambda: self.auto_review("the TTML Editor"))

        return True

    def auto_review(self, why: str = "") -> None:
        """Start reviewing as the settings say, for documents from outside."""
        if not self.body:
            return

        how = self.review_auto_as

        if how == "marks":
            if not self.review_marks:
                self.toggle_review_marks()
        elif how == "page":
            if self.view != "review":
                if self.review_side:
                    self.toggle_review_side()

                self.open_review()
        elif not self.review_side and self.view != "review":
            self.toggle_review_side()

        self.update()

    def live_shown(self) -> bool:
        """Whether the words on screen came from outside (editor or drop) for
        the playing track; the editor's counts with no track."""
        return (bool(self.from_editor or self.dropped is not None)
                and self.dropped == self.clock.tid)

    def _editor_times(self, tid: str = "") -> bool:
        """Whether the song here is the one the editor has the sound of: its words are on screen,
        or `tid` (its last word on that) is this song, taken over from here with none timed yet."""
        tid = tid or self._editor_song

        return bool(self.from_editor and self.dropped == self.clock.tid
                    or tid and tid == self.clock.tid)

    def _editor_drives(self) -> bool:
        """Whether the editor's own audio is the clock drawn by (editor_position
        without the offset, which asks this)."""
        got = self._editor_clock

        return bool(got is not None and self._editor_times()
                    and mono() - got[3] <= FOLLOW_GONE)

    def editor_offset(self) -> float:
        """The offset for the editor's own audio: this output's own-player one
        ("mild lyrics@device"), not the followed player's (2026-11-27 notes)."""
        key = f"{OWN_PLAYER_APP}@{self.device}" if self.device else ""

        if not key or key == self.offset_key():
            return self.offset

        try:
            if key in self.dev_offsets:
                return round(float(self.dev_offsets[key]), 3)
        except (TypeError, ValueError):
            return self.offset

        guess = self._offset_guess(OWN_PLAYER_APP, self.device)

        return self.offset if guess is None else guess

    def editor_position(self, now: float | None = None) -> float | None:
        """Where the editor's own audio is, as this window's clock, or None;
        carried forward at the file's speed."""
        got = self._editor_clock

        if got is None or not self._editor_times():
            return None

        pos, playing, rate, at = got
        now = mono() if now is None else now

        if now - at > FOLLOW_GONE:
            return None

        if playing:
            pos += (now - at) * rate

        return max(0.0, pos) + self.track_offset()

    def editor_playing(self) -> bool:
        """Whether the editor's clock is the one drawn by, and running."""
        return bool(self._editor_clock and self._editor_clock[1]
                    and self.editor_position() is not None)

    def follow_editor(self, pos: float, playing: bool,
                      rate: float = 1.0, said_at: float = 0.0,
                      held: bool = False, tid: str = "") -> None:
        """Walk Spotify along with the editor's file: seek past FOLLOW_DRIFT,
        muted while playing, parked near its end (FOLLOW_END). Words follow
        editor_position. `tid`: the song the editor took over from here."""
        if not self._editor_times(tid):
            follow_log("player", "follow-IGNORED", pos=pos, playing=playing,
                       from_editor=self.from_editor, dropped=self.dropped, song=tid,
                       tid=self.clock.tid, status=self.clock.status)
            return

        self._editor_song = tid
        rate = float(rate) if rate and rate > 0 else 1.0
        self._follow_at = mono()
        # When the editor said it, where it says (perf_counter, the same
        # clock as mono() on every platform) -- a message that sat in the
        # socket while this window painted is carried forward from the
        # moment it was true. Anything implausible and the arrival stands.
        at = self._follow_at

        if said_at and 0.0 <= self._follow_at - said_at < 0.5:
            at = float(said_at)

        # Held: playing, but the editor's file has not moved off a seek yet.
        # Kept at speed 0 so the words wait there instead of running on and
        # being pulled back by the next message.
        self._editor_clock = (max(0.0, float(pos)), bool(playing),
                              0.0 if held else rate, at)

        self.wake_frames()
        self.update()
        if not self.clock.tid or self.clock.status == "Error":
            follow_log("player", "follow-no-spotify", pos=pos,
                       tid=self.clock.tid, status=self.clock.status)
            return

        want = max(0.0, float(pos)) + self.track_offset()
        length = float(self.clock.meta.get("length") or 0.0)
        end = FOLLOW_END_OWN if self.own_player_state()["mine"] else FOLLOW_END
        inside = not length or want < length - end
        walk = bool(playing) and abs(rate - 1.0) < 0.01 and inside

        follow_log("player", "follow", pos=round(float(pos), 3),
                   playing=playing, rate=rate, held=held, want=round(want, 3),
                   length=length, inside=inside, walk=walk,
                   spotify_pos=round(self.clock.position(), 3),
                   status=self.clock.status, tid=self.clock.tid,
                   io=getattr(getattr(self.clock, "io", None), "name", "?"))
        if inside and (walk or not playing or abs(
                self.clock.position() - want) > FOLLOW_PARK):
            self._follow_to(want)

        if walk:
            self._mute_for_editor()

        self._transport(walk)
        if not playing and self.clock.status != "Playing":
            self._unmute_for_editor()

    def _follow_to(self, want: float) -> None:
        """Put the player where the editor's audio is: one seek per
        FOLLOW_AGAIN; a try fails only if the player has not moved; give up
        for FOLLOW_REST."""
        now, here = mono(), self.clock.position()

        if abs(here - want) <= FOLLOW_CLOSE:
            self._arrived(want)
            return

        if abs(want - self._follow_want) > FOLLOW_DRIFT:
            self._follow_tries, self._follow_said = 0, False
            self._follow_gave_at = 0.0
        elif (self._follow_tries and self._follow_from is not None
                and abs(here - want) < abs(self._follow_from - want) - FOLLOW_DRIFT):
            self._follow_tries = 0
            self._follow_gave_at = 0.0

        if self._follow_tries >= FOLLOW_TRIES:
            if not self._follow_gave_at:
                self._follow_gave_at = now

            if now - self._follow_gave_at < FOLLOW_REST:
                # Not worth a word while it is only a little out -- a
                # Spotify that lands a fifth of a second off every time is
                # left there, not reported as refusing.
                if not self._follow_said and abs(here - want) > FOLLOW_DRIFT:
                    self._follow_said = True

                    follow_log("player", "follow-gave-up", want=want,
                               here=here, tries=self._follow_tries)
                    self.toast("the player will not go where the editor is — "
                               "waiting a moment and trying again")

                return

            self._follow_tries, self._follow_gave_at = 0, 0.0

        if now - self._follow_seek_at < FOLLOW_AGAIN:
            return

        self._follow_seek_at, self._follow_want = now, want
        self._follow_from = here

        self._follow_tries += 1
        follow_log("player", "spotify-seek", want=round(want, 3),
                   here=round(here, 3), tries=self._follow_tries)
        self.clock.seek(want)

    def _arrived(self, want: float) -> None:
        """The player is where the editor is. Nothing owed, nothing counted."""
        self._follow_tries, self._follow_said = 0, False
        self._follow_gave_at, self._follow_from = 0.0, None
        self._follow_want = want

    def _transport(self, playing: bool) -> None:
        """Put Spotify into the play state the editor is in, at most one
        command every FOLLOW_STEADY -- the status this reads is a poll or two
        behind the command that changes it, and without the wait a pause
        arriving eight times a second is eight PlayPauses."""
        if playing == (self.clock.status == "Playing"):
            return

        now = mono()

        if now - self._follow_cmd_at < FOLLOW_STEADY:
            return

        self._follow_cmd_at = now

        follow_log("player", "spotify-playpause", want_playing=playing,
                   status=self.clock.status)
        self.clock.command("PlayPause")

    def spotify_volume(self):
        """Spotify's volume as the person set it: the level it goes back to
        while this window has it muted for the editor. None where unknown."""
        if self._muted_from is not None:
            return float(self._muted_from)

        v = self.vol_want if self.vol_want is not None else self.clock.volume

        return None if v is None else float(v)

    def volume_from_editor(self, v: float) -> None:
        """The editor's volume slider when timing against Spotify, through here
        so a held mute unmutes to the new level."""
        v = max(0.0, min(1.0, float(v)))

        if self._muted_from is not None:
            self._muted_from = v

            return

        self.vol_want = v

        self.flush_volume()

    def _mute_for_editor(self) -> None:
        """Silence Spotify's own volume, remembering it; nothing where the
        transport has no volume."""
        if self._muted_from is not None:
            return

        was = self.clock.volume

        if was is None or was <= 0.0:
            return

        self._muted_from = float(was)

        follow_log("player", "spotify-mute", was=was)
        self.clock.set_volume(0.0)
        self.toast("following the editor's own audio — Spotify muted")

    def _unmute_for_editor(self) -> None:
        if self._muted_from is None:
            return

        was, self._muted_from = self._muted_from, None

        follow_log("player", "spotify-unmute", to=was)
        self.clock.set_volume(was)
        self.toast("Spotify unmuted")

    def check_editor_gone(self) -> None:
        """Hand playback back if the editor walking it has been silent for
        FOLLOW_GONE."""
        if (self._muted_from is not None
                and mono() - self._follow_at > FOLLOW_GONE):
            follow_log("player", "editor-gone-quiet",
                       silent_for=round(mono() - self._follow_at, 2))
            self.unfollow_editor()

    def unfollow_editor(self, pause: bool = True) -> None:
        """Give the player back, unmuted, and paused where this window set it
        playing."""
        follow_log("player", "unfollow", pause=pause, caller=_flog_caller())

        self._editor_clock = None
        self._editor_song = ""

        if self._muted_from is None:
            self._follow_at = 0.0

            return

        if pause and self.clock.status == "Playing":
            self._follow_cmd_at = mono()

            self.clock.command("PlayPause")

        self._unmute_for_editor()

        self._follow_at = 0.0
        self._follow_tries, self._follow_said = 0, False

    def drop_live_lyric(self) -> None:
        """Let go of the editor's document: back to a file dropped on this
        track before it (kept until R), else re-request the song's own."""
        if self.dropped is None:
            return

        follow_log("player", "drop_live_lyric", caller=_flog_caller())
        self.unfollow_editor()

        self.dropped = None
        self.dropped_from = ""
        self.from_editor = False
        self.own_body = None
        self.lines, self.raw, self.body, self.synced = [], [], None, False
        self._drawn_words = []

        self.layout_cache.clear()
        self.drop_pixmaps()

        self.line_rects = []

        if self.restore_dropped():
            self.toast(f"back to {self.dropped_from or 'the dropped file'}")
        else:
            self.toast("back to this song's own lyrics")

        if self.clock.tid:
            self.status_text = "looking for lyrics…"

            self.fetcher.request(self.clock.tid, self.fetch_meta(), self.sources(),
                                 self.source_order(), self.ne_graft, self.fold_adlibs,
                                 self.uncensor, self.roster(), why="own")

    def show_dropped_art(self, path: str) -> bool:
        """Use a picture from disk as this song's cover, until it changes."""
        img = QImage()

        if not img.load(path):
            self.toast("could not read that picture")
            return False

        self.dropped_art = self.clock.tid

        self.on_art("", (img, blurred_cover(img), palette_of(img)), dropped=True)
        self.toast(f"cover from {pathlib.Path(path).name}")
        return True
