"""Who is here, who holds which lines, and following someone."""

from __future__ import annotations

import time

from .. import collab as C, keys as K
from ..saving import history as H
from .common import log


class People:
    """Who is here, who holds which lines, and following someone."""

    # ------------------------------------------------------------- state
    def active(self) -> bool:
        return self.session is not None and (
            self.session.role == "host" or self.session.shared is not None)

    def joined(self) -> bool:
        return self.active() and self.session.role == "member"

    def me(self):
        return self.session.me if self.session else None

    def name(self) -> str:
        return C.clean_name(K.config().get("collab_name") or "")

    def owner(self) -> dict:
        if not self.session:
            return {}

        if self.session.role == "host":
            return self.session.holds()

        return self.session.owner

    def holder(self, line: int, voice: int | None = None,
               syl: int = 0) -> int | None:
        """Who else holds this line -- or, given a syllable, its word."""
        doc = self.ed.doc

        if not self.active() or not 0 <= line < len(doc.lines):
            return None

        own, uid = self.owner(), doc.lines[line].uid
        pid = own.get(uid)

        if pid is None and voice is not None and self.session.hold_words:
            g = doc.group(line, voice)
            w = next((n for n, run in enumerate(g.words() if g else [])
                      if syl in run), 0)
            pid = own.get(f"{uid}/{voice}/{w}")

        return None if pid == self.me() else pid

    def held(self, rows=None) -> str:
        """Why these lines (None: all of them) cannot be changed together
        just now: "line 3 is Sam's (and 2 more)", or ''."""
        if not self.active():
            return ""

        s, doc = self.session, self.ed.doc
        no = s.may_edit(0) if s.role == "host" else s.may_edit()

        if no:
            return no

        uids = {doc.lines[i].uid for i in (range(len(doc.lines))
                                           if rows is None else rows)}
        got = {k: pid for k, pid in self.owner().items()
               if pid != self.me() and k.split("/")[0] in uids}

        return C._who(got, doc, s.names()) if got else ""

    def next_free(self, at: tuple) -> tuple | None:
        """The first untimed syllable after `at` that nobody else holds: on a
        line claimed here if there is one, else on any."""
        doc, me = self.ed.doc, self.me()
        mine = {u for u, pid in self.claimed().items() if pid == me}
        first, past = None, False

        for i, v, k in self.ed.list.chips_from(at[0]):
            if not past:
                past = (i, v, k) == tuple(at)

                continue

            if doc.group(i, v).syls[k].timed or self.holder(i, v, k) is not None:
                continue

            if doc.lines[i].uid in mine:
                return i, v, k

            first = first or (i, v, k)

            if not mine:
                break

        return first

    def synced(self) -> dict:
        """Who last timed each line: uid -> {n, c}."""
        return self.session.synced if self.session is not None else {}

    def claimed(self) -> dict:
        if not self.session:
            return {}

        if self.session.role == "host":
            return self.session.claims_now()

        return self.session.claims

    def solo(self) -> int | None:
        """Who is editing everything just now."""
        return self.session.solo if self.active() else None

    def _away(self) -> str:
        """Why nothing can be sent just now, or ''."""
        if self.session is not None and self.session.role == "member" \
                and self.session.waits():
            return "not connected to the host just now"

        return ""

    # ------------------------------------------------------ editor hooks
    def after_refresh(self) -> None:
        """The editor redrew -- maybe after an edit. Share what changed."""
        if self._applying or not self.active():
            return

        ops_, why = self.session.local(self.ed.doc, force=self._force)
        self._force = False

        if ops_:
            self._credit()

        if why:
            undo = self.ed._undo

            if undo and C.same_lines(H.take(undo[-1]), self.ed.doc):
                undo.pop()      # the edit never happened: nothing to undo

            self._redraw(True)
            log(f"refused here: {why}")
            self.ed.notify(f"not changed — {why}")

        if ops_:
            self._edit_sent = time.monotonic()

            if self.here_timer.isActive():
                # The cursor moved first: it goes with the edit, not after.
                self.here_timer.stop()
                self._send_here()

        self._flush()
        if ops_ and C.structural(ops_):
            self._here_soon()

        self._paint()

    def stamp(self) -> str:
        """For the autosave: in a session, whether the lyric changed at all.
        Its usual test -- how many lines, how many timed, how long -- does
        not move when somebody re-times the syllables inside a line, which
        is most of what a session does."""
        return C.digest(self.ed.doc) if self.active() else ""

    def _credit(self) -> None:
        """Host only: SyncedBy names everyone whose edits went in. Written as
        an ordinary edit of the header, so it travels like one."""
        s = self.session

        if s is None or s.role != "host" or not s.contributors:
            return

        want = C.credit(self.ed.doc.meta.get("SyncedBy"), s.contributors)

        if want == str(self.ed.doc.meta.get("SyncedBy") or ""):
            return

        self.ed.doc.meta["SyncedBy"] = want

        s.local(self.ed.doc)
        self._flush()

    def go_to(self, pid: int) -> None:
        """Show where somebody is -- the list scrolled to their line, the
        cursor left alone: going to look at somebody's line must not take it
        from them, and the cursor is what holds a line."""
        if not self.active():
            return

        if pid == self.me():
            self.ed.list.reveal_cursor()
            return

        p = self.session.peers.get(pid)

        if not p or not p.get("at"):
            self.ed.notify(f"{p['n'] if p else 'they'} have not picked a "
                           "line yet")
            return

        self._reveal(p["at"])

    def follow(self, pid: int | None) -> None:
        """Keep somebody's line in view as they move, and this song where
        theirs is -- playing or paused with them, at their speed -- until
        this hand moves the cursor or the song."""
        if pid is None or pid == self.following:
            self._unfollow()
            return

        self.following = pid
        self._followed_at = None
        self._steer, self._steer_grace = None, 0.0

        self.go_to(pid)
        if self.session is not None and self.session.where_playing(pid) is None:
            p = self.session.peers.get(pid, {})

            self.ed.notify(f"following {p.get('n', 'them')}'s line — their "
                           "editor does not share where their song is")

        self._paint()

    def _unfollow(self, why: str = "", paint: bool = True) -> None:
        was = self.following
        self.following = None
        self._steer = None

        if self._own_rate is not None:
            self._set_rate(self._own_rate)

            self._own_rate = None

        if why and was is not None:
            self.ed.notify(why)

        if paint:
            self._paint()

    def _set_rate(self, rate: float) -> None:
        """The player's speed, with the slider and its label saying so but
        not remembering it: a speed borrowed while following is not this
        person's own."""
        ed = self.ed

        ed.player.set_rate(rate)

        sl, lbl = getattr(ed, "rate_slider", None), getattr(ed, "rate_lbl", None)

        if sl is not None:
            sl.blockSignals(True)
            sl.setValue(int(round(rate * 100)))
            sl.blockSignals(False)

        if lbl is not None:
            lbl.setText(f"{rate:.2f}×")
