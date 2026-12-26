"""The slow tick: which song it is, and what follows from a new one."""

from __future__ import annotations

import shutil
import threading

from PyQt6.QtCore import QTimer

import lyric_sources as LS
import noconsole
from system import memory_mode as MM
from ..defaults import DEVICE_APP
from ..event_log import follow_log
from ..players.choosing_player import port_trouble
from ..players.session import SPOTIFY_BUS, VET_AGAIN
from ..players.spotify_page import CdpTransport
from ..programs import PortHelp
from ..text_shapes import SL_norm
from ..tuning import mono, POLL_MS, POLL_MS_EDGE


class Polling:
    """The slow tick: which song it is, and what follows from a new one."""

    def check_debug_flag(self) -> None:
        """Say as the window opens if Spicetify's launch flags lack the debug
        port, and how to add it; silent when set."""
        if getattr(self.args, "fixture", None) or not self.port_hint:
            return

        port = int(getattr(self.args, "port", 9222) or 9222)

        def ask() -> None:
            # On a thread: two runs of spicetify held the window still for
            # ~80ms (up to their 8s timeouts) a moment after it opened.
            exe = shutil.which("spicetify")

            if not exe:
                return

            try:
                flags = noconsole.run([exe, "config", "spotify_launch_flags"],
                                      capture_output=True, text=True,
                                      timeout=8).stdout.strip()
                path = noconsole.run([exe, "-c"], capture_output=True, text=True,
                                     timeout=8).stdout.strip().splitlines()
            except Exception:                               # noqa: BLE001
                return

            want = f"--remote-debugging-port={port}"

            if want not in flags.split("|"):
                self.port_flags_read.emit((want, path[-1] if path else "", flags))

        threading.Thread(target=ask, name="spicetify-flags", daemon=True).start()

    def on_port_flags(self, got) -> None:
        """check_debug_flag's answer, back on the window's thread."""
        want, path, flags = got
        self._port_help = PortHelp(want, path, flags, self)

        self._port_help.show()

    def has_port(self) -> bool:
        """Whether the player in use reads Spotify's debug port at all."""
        io = getattr(self.clock.io, "inner", self.clock.io)

        return (isinstance(io, CdpTransport)
                or isinstance(getattr(io, "primary", None), CdpTransport))

    def watch_port(self) -> None:
        """While the player has no port, ask it every PORT_LOOK_MS on a thread
        and rebuild the player once it answers."""
        if getattr(self.args, "player", "auto") not in (None, "auto"):
            return

        if self.has_port():
            self.port_said = ""
            self._port_seen = False

            return

        if self._port_seen:
            self._port_seen = False

            self.follow_players(say=False)
            if self.has_port():
                follow_log("player", "port-taken-up")
                self.toast("Spotify's debug port answered — reading Spotify there")

            return

        if self._port_busy:
            return

        self._port_busy = True
        port = int(getattr(self.args, "port", 9222) or 9222)

        def look() -> None:
            try:
                said = port_trouble(port)
                self.port_said = said
                self._port_seen = not said
            finally:
                self._port_busy = False

        threading.Thread(target=look, name="port-look", daemon=True).start()

    def follow_players(self, say: bool = True) -> None:
        """Take up the any-player setting mid-session by rebuilding the
        transport; the old one is released after."""
        was = self.clock.io
        self.clock.io = self.make_player()

        self.vet_at.clear()
        self.vet_meta.clear()
        self.vet_sent.clear()
        self.card_asked.clear()             # what the catalogue said is worn by the transport, which is new
        self.card_art_only.clear()
        self.card_done.clear()

        self.vet_body = None

        try:
            was.drop()
        except Exception:                                    # noqa: BLE001
            pass

        if say:
            self.toast("following whoever is playing" if self.any_player
                       else "following Spotify only")

    def vet_pending(self) -> None:
        """Look up a held-out track without showing it: catalogue first
        (on_card), then the providers (vet_answer); not on every poll
        (VET_AGAIN)."""
        want = getattr(self.clock.io, "pending", None)

        if not want:
            return

        tid, m = want["tid"], want["meta"]
        now = mono()

        if now - self.vet_at.get(tid, -VET_AGAIN) < VET_AGAIN:
            return

        self.vet_at[tid] = now
        self.vet_meta[tid] = dict(m)

        self.vet_sent.discard(tid)

        self._subs_meta[tid] = (dict(m), str(want.get("app") or ""))

        if len(self._subs_meta) > 64:
            self._subs_meta.pop(next(iter(self._subs_meta)))

        if want.get("video"):
            # Not a song (too long, or a page that says video): no lyrics
            # to look for, only its subtitles.
            self.want_subs(tid, m, str(want.get("app") or ""))
            return

        if want.get("who") != SPOTIFY_BUS and tid not in self.card_asked:
            self.want_card(tid, m, True)
            if tid in self.card_asked:
                return

        self.ask_lyrics(tid)

    def ask_lyrics(self, tid: str) -> None:
        """Put a held-back track to the providers once, with the best names
        known."""
        m = self.vet_meta.get(tid)

        if m is None or tid in self.vet_sent:
            return

        self.vet_sent.add(tid)
        self.fetcher.request(tid,
                             {"title": m.get("title", ""),
                              "artist": m.get("artist", ""),
                              "album": m.get("album", ""),
                              "length": self.card_len.get(tid,
                                                          m.get("length", 0.0)),
                              "explicit": None},
                             self.sources(), self.source_order(), self.ne_graft,
                             self.fold_adlibs, self.uncensor, self.roster())

    def want_card(self, tid: str, meta: dict, other: bool | None = None) -> None:
        """Ask a catalogue what a track looks like, for other players only;
        `other` says whether the track is one of theirs."""
        if not tid or tid in self.card_asked or not meta.get("title") or self.held():
            return

        if other is None:
            other = getattr(self.clock.io, "app", DEVICE_APP) != DEVICE_APP

        if not other:
            # Spotify through Windows media: its cover is a local file, which
            # Discord cannot load (a "?" on the card). The catalogue's, only.
            if not str(meta.get("art") or "").startswith("file:"):
                return

            if len(self.card_art_only) > 256:
                self.card_art_only.clear()

            self.card_art_only.add(tid)

        self.card_asked.add(tid)
        self.fetcher.request_card(tid, {
            "title": meta.get("title", ""), "artist": meta.get("artist", ""),
            "album": meta.get("album", ""), "length": meta.get("length", 0.0)})

    def on_card(self, tid: str, card) -> None:
        """What the catalogue had. Worn by the track from the next reading on.

        Put on the TRANSPORT rather than on the clock: the clock's card is
        rewritten from the player sixty times a second, so anything written
        there is gone by the next frame. See SessionTransport.dress.
        """
        if not isinstance(card, dict) or not card.get("sure"):
            self.ask_lyrics(tid)
            return

        dress = getattr(self.clock.io, "dress", None)

        if dress is None:
            self.ask_lyrics(tid)
            return

        if tid in self.card_art_only and tid not in self.vet_meta:
            if str(card.get("art") or "").startswith("https://"):
                dress(tid, {"art": card["art"]})

            return

        dress(tid, {"art": card.get("art") or "",
                    "album": card.get("album") or "",
                    "title": card.get("title") or "",
                    "artist": card.get("artist") or "",
                    "length": float(card.get("length") or 0.0)})
        if tid in self.vet_meta:
            for key in ("title", "artist", "album"):
                if card.get(key):
                    self.vet_meta[tid][key] = card[key]

        secs = float(card.get("length") or 0.0)

        if secs > 0:
            self.card_len[tid] = secs

        if tid in self.vet_at and tid != self.clock.tid:
            self.clock.io.allow(tid)

        if (tid == self.clock.tid and tid not in self.card_done
                and self.better_question(tid, card, secs)):
            self.card_done.add(tid)
            LS.forget(tid)
            self.fetcher.request(tid, self.fetch_meta(), self.sources(),
                                 self.source_order(), self.ne_graft,
                                 self.fold_adlibs, self.uncensor,
                                 self.roster(), why="card")

        self.ask_lyrics(tid)

    def better_question(self, tid: str, card: dict, secs: float) -> bool:
        """Whether the catalogue improved on what the player said.

        A different name or a different length is a different question, and
        the providers are searched by both. The same card said twice is not
        worth another walk.
        """
        was = self.clock.meta if tid == self.clock.tid else self.vet_meta.get(tid, {})

        if secs > 0 and abs(secs - float(was.get("length") or 0)) > 1.5:
            return True

        return any(card.get(key) and SL_norm(card[key]) != SL_norm(was.get(key, ""))
                   for key in ("title", "artist"))

    def vet_answer(self, tid: str, lines, body=None) -> bool:
        """Words came back for a held-out track, so it is a song: let it
        through. True means handled; a miss is retried by the fetcher."""
        if tid == self.clock.tid or tid not in self.vet_at:
            return False

        if not lines:
            m, app = self._subs_meta.get(tid) or ({}, "")

            self.want_subs(tid, m, app)          # no lyrics: perhaps a video's subtitles
            return True

        self.vet_at.pop(tid, None)

        self.vet_body = (tid, lines, body)

        self.clock.io.allow(tid)
        return True

    def _flog_sample(self, prev) -> None:
        """In follow.log: a track change, and twice a second under the editor which clock the
        words are drawn by."""
        now = mono()
        tid = self.clock.tid

        if tid != prev:
            follow_log("player", "tid-change", prev=prev, tid=tid,
                       status=self.clock.status,
                       io=getattr(getattr(self.clock, "io", None), "name", "?"),
                       live=self.live_shown())

        if now - self._flog_at < 0.5:
            return

        self._flog_at = now

        if not (self.from_editor or self._editor_clock is not None):
            return

        ed = self.editor_position()
        got = self._editor_clock

        follow_log("player", "sample",
                   drawn="editor" if ed is not None else "spotify",
                   pos=round(self.position(), 3),
                   editor=None if ed is None else round(ed, 3),
                   spotify=round(self.clock.position(), 3),
                   msg_age=None if got is None else round(now - got[3], 3),
                   live=self.live_shown(), from_editor=self.from_editor,
                   dropped=self.dropped, tid=tid, status=self.clock.status,
                   io=getattr(getattr(self.clock, "io", None), "name", "?"),
                   muted=self._muted_from is not None)

    def poll(self) -> None:
        """Everything the window keeps up with except the clock; `prev` is the
        track this method last saw."""
        prev = self._seen_tid

        self._flog_sample(prev)
        self.check_editor_gone()
        self.on_player(getattr(self.clock.io, "app", DEVICE_APP))
        self.plugin_queue_step()
        self.mv_step()
        self.recog_step()
        if self.any_player:
            self._other_player_step()

        if (self.ahead_now() and self.clock.status == "Playing"
                and mono() - self._ahead_at > 60.0):
            self._ahead_at = mono()

            self.fetcher.request_queue()

        if getattr(self.args, "track", None):
            self.clock.tid = self.args.track

        self._seen_tid = self.clock.tid
        song = self.song_key()

        if self.clock.tid and self.clock.tid != prev:
            self._new_track(prev, song)

        if song is not None:
            self._seen_song = song
        else:
            self._ask_nameless()

        self._set_poll_pace()

        if self.clock.tid and self.clock.meta.get("title") and self.index.songs:
            self.index.note_title(self.clock.tid, self.clock.meta["title"],
                                  self.artist())

        if not getattr(self.args, "fixture", None):
            self.homep().observe()

        self._browse_follows()
        self._cover_follows()
        self._moving_cover_follows()
        self.joins.look()

    def _other_player_step(self) -> None:
        """A held-out track looked up, the card of the one playing, and the player's trouble said."""
        self.vet_pending()
        self.want_card(self.clock.tid or "", self.clock.meta)

        say = getattr(self.clock.io, "trouble", "")

        if say and say != self._said_player:
            self._said_player = say

            self.toast(say)

    def _new_track(self, prev, song) -> None:
        """The track changed: the last one's lyrics away (or kept, for the same song under another
        id), and whatever is already known of this one up."""
        same = bool(self.lines) and self.same_song(song, self._seen_song)
        onto = self.joins.turn(same)
        same = same and not onto            # the queue's next row, whatever it is called
        self._seen_song = song              # nameless too: the one before is not this one

        self.reset_track("Loading lyrics…", keep=same, onto=onto)
        if onto:
            self.joins.take_over()

        self._ahead_at = 0.0

        if self.vet_body and self.vet_body[0] == self.clock.tid:
            self.on_lyrics(*self.vet_body)
            self.yt_retime(self.vet_body[0], self.vet_body[2])

            self.vet_body = None
        elif self.clock.tid in self._subs_docs:      # let through by its subtitles, but another
            self.on_subs_ready(self.clock.tid, self._subs_docs[self.clock.tid], True)   # held one's took vet_body

        handed_over = (prev is not None and mono() - self.skip_at > 3.0
                       and not same)

        if handed_over and self.resync:
            QTimer.singleShot(800, self.clock.resync_soon)

    def _ask_nameless(self) -> None:
        """The lyrics of a track the player has not named yet, by its id alone, while nothing is
        up and nobody is looking."""
        if (self.clock.tid and not self.lines and not self.searched()
                and not self.fetcher.walking(self.clock.tid)):
            self.fetcher.request(self.clock.tid, self.fetch_meta(), self.sources(),
                                 self.source_order(), self.ne_graft, self.fold_adlibs,
                                 self.uncensor, self.roster(), why="poll")

    def _set_poll_pace(self) -> None:
        """Quicker near the end of a song and while its lyrics are awaited."""
        length = self.clock.meta.get("length", 0.0)
        left = length - self.clock.position() if length else 99.0
        want = (POLL_MS_EDGE if left < 3.0
                or (not self.lines and not self.searched()) else POLL_MS)

        if self.poll_timer.interval() != want:
            self.poll_timer.setInterval(want)

    def _browse_follows(self) -> None:
        """The browse page's own rows for the song now playing."""
        if self.view == "browse" and self.clock.tid != self._browse_tid:
            self._browse_tid = self.clock.tid

            if self._home is not None:
                self._home._recs_at.pop("song", None)

            self.build_home()
            self.fetcher.request_suggest("")
            if self.browse_tab == "queue":
                self.fetcher.request_queue()

    def _cover_follows(self) -> None:
        url = self.clock.meta.get("art", "")

        if url and url != self.art_url:
            self.art_url = url

            threading.Thread(target=self._load_art, args=(url,), daemon=True).start()

    def _moving_cover_follows(self) -> None:
        """The album's animated cover asked for when the album changes, and dropped with it."""
        # a single's cover on screen: the animated cover is the single's (looked up by title), not the album's
        album = "" if self.clock.meta.get("art_single") else self.clock.meta.get("album", "")
        title = self.clock.meta.get("title", "")

        if self.motion_wanted() and (album or title):
            by = self.record_artist()
            key = f"{by}|{album or title}"

            if key != self.motion_key:
                self.motion_key, self.motion_frames = key, []
                self._motion_ask, self._motion_parked = (key, by, album, title), False
                self._motion_read = mono()

                self.apply_look()
                self.motion.want(key, by, album, title, self.motion_cap())
                MM.trim_heap_soon()
        elif self.motion_frames or self.motion_key:
            self.motion_key, self.motion_frames = "", []
            self._motion_ask, self._motion_parked = None, False

            self.apply_look()
            MM.trim_heap_soon()
