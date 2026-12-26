"""Everyone on the same song and the same second."""

from __future__ import annotations

import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMessageBox

from .. import collab as C, keys as K
from . import collab_panel as P
from .common import (
    _guarded, FOLLOW_TOL, FOLLOW_TOL_ELSE, HAND_TOL, log, PLAY_EVERY, PLAY_JUMP, STEER_GRACE,
    TICK_EVERY,
)


class Song:
    """Everyone on the same song and the same second."""

    # ------------------------------------------------- where the song is
    @_guarded
    def _play_tick(self) -> None:
        if not self.active() or getattr(self.ed, "player", None) is None:
            return

        now = time.monotonic()

        self._still(now)
        if self.following is not None:
            self._follow_song(now)

        if self.following is not None:
            # Following, this song is where the other one is: saying so
            # would only echo their every pause and seek back to everyone.
            # Taking over the song ends following, and is said from there.
            return

        pl = self.ed.player
        pos = max(0.0, float(pl.position() or 0.0))
        go, rate = bool(pl.playing()), float(pl.rate() or 1.0)
        last = self._play_sent

        if last is not None:
            want = last[0] + ((now - last[3]) * last[2] if last[1] else 0.0)

            if go == last[1] and abs(rate - last[2]) < 0.01 \
                    and abs(pos - want) < PLAY_JUMP \
                    and (now - last[3] < PLAY_EVERY or not go
                         or getattr(self.net, "via_worker", False)):
                # A stopped song does not drift. Through the relay neither
                # is a playing one repeated: the others carry it forward
                # themselves, and a jump past PLAY_JUMP is still said.
                return

        self._play_sent = (pos, go, rate, now)

        if self.session.role == "host":
            self.session.playhead(0, {"p": pos, "go": go, "r": rate})
        else:
            self.session.playhead(pos, go, rate)

        self._flush()

    def _still(self, now: float) -> None:
        """The host: cursors standing still let go. Anybody: a line being
        typed on is said to be in use, since typing sends nothing."""
        if now - self._ticked < TICK_EVERY:
            return

        self._ticked = now

        if now - self._here_at > C.HOLD_IDLE / 2 \
                and self._why_busy().startswith("typing"):
            self._here_said = None

            self._send_here()

        if self.session.role == "host" and self.session.tick():
            self._flush()
            self._paint()

    def _follow_song(self, now: float) -> None:
        """Put this song where the followed person's is. A jump, start or
        stop here that this did not make is a hand taking over: following
        ends, as it does when the cursor is moved."""
        got = self.session.where_playing(self.following)
        pl = self.ed.player

        if got is None or not pl.duration():
            return

        pos, go = float(pl.position() or 0.0), bool(pl.playing())
        steer = self._steer
        self._steer = (pos, go, now)

        if now < self._steer_grace:
            return                      # still taking what we last asked

        if steer is not None:
            want = steer[0] + ((now - steer[2]) * float(pl.rate() or 1.0)
                               if steer[1] else 0.0)

            if go != steer[1] or abs(pos - want) > HAND_TOL:
                self._unfollow("stopped following — you took over the song")
                return

        to, going, rate = got
        to = min(to, pl.duration())
        acted = False
        self._applying = True

        try:
            if pl.kind == "local" and abs(float(pl.rate() or 1.0) - rate) > 0.01:
                if self._own_rate is None:
                    self._own_rate = float(pl.rate() or 1.0)

                self._set_rate(rate)

            if abs(pos - to) > FOLLOW_TOL.get(pl.kind, FOLLOW_TOL_ELSE):
                pl.seek(to)

                acted = True

            if go != going:
                pl.toggle()

                acted = True
        finally:
            self._applying = False

        if acted:
            self._steer_grace = now + STEER_GRACE

        self._steer = (float(pl.position() or 0.0), bool(pl.playing()), now)

    def _reveal(self, at) -> None:
        doc, L = self.ed.doc, self.ed.list
        line = next((i for i, ln in enumerate(doc.lines) if ln.uid == at[0]), None)

        if line is None:
            return

        for r in L.rows:
            if (r.line, r.voice) == (line, at[1]) or (r.line == line and r.voice == 0):
                L.reveal_row(r)
                L.viewport().update()
                return

    def moved(self) -> None:
        """The cursor or selection moved by hand: from now on, where it is
        holds the line -- or was let go of (LineList.loose). Until then it
        holds nothing: everybody's cursor starts on line 1, which would
        otherwise belong to whoever happened to be there first."""
        if self.active():
            self._placed = not self.ed.list.loose

            self._here_soon()
            if self.following is not None and not self._applying:
                self._unfollow()            # the hand took over

    def _here_soon(self) -> None:
        if not self.active():
            return

        if time.monotonic() - self._edit_sent < 0.01:
            # Moved on by the edit just sent -- a tap stepping to the next
            # word: in the same message as the edit, not one of its own.
            self.here_timer.stop()
            self._send_here()
            return

        self.here_timer.start(60)

    def may_replace(self, what: str = "this lyric") -> bool:
        """A whole new lyric is about to replace the shared one."""
        if not self.active():
            return True

        if self.session.role == "member":
            self.ed.notify("in a session, only the host can replace the lyric "
                           "— leave the session first")
            return False

        if self.session.moving:
            self.ed.notify("the session is moving to a new host — wait until "
                           "it has")
            return False

        if len(self.session.peers) <= 1:
            # Nobody has joined yet: there is nobody to ask on behalf of.
            self._force = True

            QTimer.singleShot(0, lambda: setattr(self, "_force", False))
            return True

        got = QMessageBox.question(
            self.ed, "Replace the lyric for everyone?",
            f"Everyone in this session will get {what} in place of the "
            "lyric they are working on, including lines they are holding.")

        if got != QMessageBox.StandardButton.Yes:
            return False

        # For the replacement only, which redraws before control comes back
        # here. If it never happens, the next ordinary edit must not inherit
        # the right to walk over other people's lines.
        self._force = True

        QTimer.singleShot(0, lambda: setattr(self, "_force", False))
        return True

    def leave(self, closing: bool = False) -> None:
        if self.session is not None and self.session.role == "member" \
                and self.net is not None:
            self.net.send(None, {"t": "bye"})

        if self.session is not None and self.session.role == "host" \
                and self.net is not None:
            self.net.send(None, {"t": "end", "why": "the host left"})

        self._end("", redraw=not closing)

    # -- leaving, when that ends it for others
    def _asks_first(self) -> bool:
        s = self.session

        return s is not None and s.role == "host" and len(s.peers) > 1

    def _how_to_leave(self) -> tuple[str, int | None]:
        """("hand", who), ("end", None) or ("stay", None)."""
        s = self.session

        return P.ask_leave(self.ed, [(pid, p["n"]) for pid, p in
                                     sorted(s.peers.items())
                                     if pid != 0 and not p.get("ro")],
                           [p["n"] for pid, p in sorted(s.peers.items()) if pid])

    def ask_leave(self) -> str:
        """Leave -- asking first where that ends it for others. What to say."""
        if self._asks_first():
            what, pid = self._how_to_leave()

            if what == "hand":
                return self.hand_over(pid)

            if what != "end":
                return ""

        self.leave()
        return "left the session"

    def may_close(self) -> bool:
        """The window wants to close. Handing over first keeps it open until
        that is done, then closes it."""
        if not self._asks_first():
            return True

        if self._handover is None:
            what, pid = self._how_to_leave()

            if what != "hand":
                return what == "end"

            why = self.hand_over(pid)

            if self._handover is None:
                self.ed.notify(why)
                return False

        self._close_after = True

        self.ed.notify("handing the session over — the editor closes when "
                       "everyone has moved across", hold=True)
        return False

    # ------------------------------------------------------------ the song
    @staticmethod
    def seats() -> int:
        try:
            n = int(K.config().get("collab_seats", 4))
        except (TypeError, ValueError):
            n = 4

        return max(1, min(C.MAX_PEERS, n))

    def set_seats(self, n: int) -> None:
        K.remember(collab_seats=int(n))
        if self.net is not None and self.session is not None \
                and self.session.role == "host":
            self.net.set_seats(int(n))

        if self.panel:
            self.panel.show_seats()

    def song_info(self) -> dict:
        """What this editor is timing against, as the others can fetch it."""
        ed = self.ed
        meta = ed._audio_meta()
        spotify = ed.player.kind == "spotify"

        return {"t": "song",
                "url": "" if spotify else C.song_url(getattr(ed, "audio_url", "")),
                "title": meta["title"], "artist": meta["artist"],
                "dur": round(float(ed.player.duration() or 0.0), 2),
                "tid": (ed.player.track_id() or "") if spotify else ""}

    def song_changed(self) -> None:
        """The host's audio changed: tell everybody which song it is now."""
        if self.session is None or self.session.role != "host" or self.net is None:
            return

        info = self.song_info()

        if info == self._sent_song or not info["dur"]:
            return

        self._sent_song = info

        log(f"song: {info['title'] or '?'} ({info['dur']:.0f}s) "
            f"{info['url'] or 'no link — joiners search'}")
        self.net.send(None, info)

    def _song(self, info: dict) -> None:
        """A joiner told which song the host is timing against: get a copy
        of the same one, unless it is already open here."""
        from .. import sources

        self.host_song = info
        ed = self.ed
        mine = float(ed.player.duration() or 0.0) if ed.player.kind == "local" else 0.0

        if info["url"] and C.song_url(getattr(ed, "audio_url", "")) == info["url"]:
            return

        if not info["url"] and mine and info["dur"] and abs(mine - info["dur"]) < 0.5:
            return                      # a copy of the right length is open

        if not info["url"] and not info["title"]:
            ed.notify("the host has not said which song this is — "
                      "Fetch audio… to find one")
            return

        what = info["title"] or "the song"

        if info["url"]:
            def job(say):
                say(f"getting the host's copy of “{what}”…")
                return sources.fetch_audio_url(info["url"], info["title"],
                                               info["artist"], info["tid"])
        else:
            words = [w for ln in ed.doc.lines for g in ln.groups()
                     for w in g.text().split()]

            def job(say):
                say(f"finding “{what}” at the host's length…")
                return sources.fetch_audio(info["title"], info["artist"],
                                           info["dur"], info["tid"], words,
                                           say=say)[0]

        def done(path, err):
            if info is not self.host_song:
                return                  # the host is on another song by now

            if err or not path:
                from ..start import _reason

                why = _reason(err) or "nothing came back"

                log(f"could not get the host's song: {why}")
                ed.notify(f"could not get the host's song — {why}. "
                          "Fetch audio… to look for it yourself")

                self.song_state = f"not here — {why}"
            else:
                ed.open_audio(path, named=info)

                ed.audio_url = info["url"]

                ed.notify(f"opened the host's song, “{what}”")

                self.song_state = "here"

                if info["dur"] and abs(float(ed.player.duration() or 0)
                                       - info["dur"]) > 1.0:
                    ed.notify(f"this copy is {ed.player.duration():.0f}s and "
                              f"the host's is {info['dur']:.0f}s — the times "
                              "may not line up")

            if self.panel:
                self.panel.show_song()

        self.song_state = "fetching…"

        if self.panel:
            self.panel.show_song()

        if not ed.run(job, done, lane="audio"):
            self.song_state = "waiting — another download is running"

            QTimer.singleShot(3000, lambda: self._song(info)
                              if self.active() and info is self.host_song else None)

    # ---------------------------------------------- lining the copies up
    def envelope_ready(self) -> None:
        """This editor has its song's outline: the host sends it on, a
        joiner compares it with the host's."""
        if not self.active():
            return

        if self.session.role == "host":
            self._send_env(None)
        else:
            self._line_up()

    def _send_env(self, cid) -> None:
        env = getattr(self.ed.wave, "env", None)

        if env is None or self.net is None:
            return

        from . import collab_audio as CA

        if len(env) > CA.MAX_SECONDS * CA.HZ:
            return                      # a joiner's editor would refuse it, and leave

        if cid is None and self._sent_env is env:
            return

        self._sent_env = env

        self.net.send(cid, {"t": "env", "hz": CA.HZ, "d": CA.pack(env),
                            "u": self.song_info().get("url", "")})

    def _line_up(self) -> None:
        """Compare this copy with the host's, and line it up if it is
        clearly early or late. Once per pair of outlines."""
        theirs = self.host_env
        mine = getattr(self.ed.wave, "env", None)
        path = getattr(self.ed.wave, "_from", "")

        if theirs is None or mine is None:
            return

        last = self._lined_up

        if last is not None and last[0] == theirs and last[1] is mine:
            return

        self._lined_up = (theirs, mine)

        from . import collab_audio as CA

        ed = self.ed
        # A copy already lined up is not moved again: a second measurement a
        # reading off would otherwise shift it back and forth for ever.
        local = (ed.player.kind == "local" and bool(path)
                 and "mild-lyrics-aligned" not in str(path))

        def job(say):
            say("comparing your copy of the song with the host's…")

            host = CA.unpack(theirs[1], theirs[0])
            late, why = CA.measure(host, mine)
            out = ""

            if late is not None and abs(late) >= CA.NEGLIGIBLE and local:
                out = CA.shifted(path, late)

            return late, why, out

        def done(res, err):
            if err or not res:
                log(f"could not compare with the host's copy: {err}")
                return

            late, why, out = res

            if late is None:
                log(f"copies not compared: {why}")
                ed.notify("could not tell whether your copy of the song lines "
                          f"up with the host's ({why}) — check it by ear")
                return

            if abs(late) < CA.NEGLIGIBLE:
                log(f"your copy matches the host's ({late * 1000:+.0f}ms)")
                return

            said = (f"your copy started {abs(late):.2f}s "
                    f"{'later' if late > 0 else 'earlier'} than the host's")

            if out and getattr(ed.wave, "_from", "") != path:
                return                  # another song was opened meanwhile

            if out:
                url = getattr(ed, "audio_url", "")
                named = {"title": ed.player.title(),
                         "artist": ed.player.artist()}

                ed.open_audio(out, named=named)

                ed.audio_url = url          # still the host's song

                log(f"{said}; lined it up ({out})")
                ed.notify(f"{said} — lined it up, so your times match theirs")
            else:
                log(f"{said}; not shifted (timing against Spotify)")
                ed.notify(f"{said} — times you tap will be that far out from "
                          "theirs; use a local copy to have it lined up")

        ed.run(job, done, lane="align")

    def fetch_song_again(self) -> None:
        info = self.host_song

        if info and self.joined():
            self.ed.audio_url = ""

            self._song(info)

    def rename(self, name: str) -> str:
        """A new name, kept, and told to the session if there is one."""
        name = " ".join(str(name or "").split())

        K.remember(collab_name=name)

        clean = C.clean_name(name)

        if self.session is not None:
            if self.session.role == "host":
                self.session.rename(0, clean)
            else:
                self.session.rename(clean)

            self._flush()
            self._paint()

        if self.net is not None:
            self.net.name = clean

        return clean

    def place(self, lay) -> None:
        """Put the people strip into the status row (re-made on every
        change of interface, which takes everything out of it)."""
        lay.addWidget(self.strip)
