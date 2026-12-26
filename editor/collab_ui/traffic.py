"""Changes sent and taken in, and everyone's places drawn."""

from __future__ import annotations

import html
import time
import traceback

from .. import collab as C, model as M
from ..saving import history as H
from .common import _guarded, _lines, _moves_lines, DOC_MSGS_HOST, DOC_MSGS_MEMBER, HOLD_FOR, log


class Traffic:
    """Changes sent and taken in, and everyone's places drawn."""

    # ---------------------------------------------------------- traffic
    def _flush(self) -> None:
        if self.session is None:
            return

        out, self.session.outbox = self.session.outbox, []
        told = []

        if self.session.role == "host":
            told, self.session.told = self.session.told, []

        if self.net is None:
            return

        for pid, msg in out:
            if self.session.role == "host":
                if pid == 0:
                    continue

                self.net.send(pid, msg)
            else:
                self.net.send(None, msg)

        if self.session.role == "host" and any(
                m.get("t") == "who" for _p, m in out):
            self._role_said()
            self._paint()

        for t in told:
            self._told(t)

    def _busy(self) -> bool:
        return bool(self._why_busy())

    def _why_busy(self) -> str:
        L = self.ed.list

        for name, on in (("typing", L.editor is not None),
                         ("typing a reading",
                          getattr(L, "reditor", None) is not None),
                         ("dragging in the list", bool(getattr(L, "_drag", None))),
                         ("drag sync", self.ed.bar.dragging()),
                         ("dragging on the waveform",
                          getattr(self.ed.wave, "_grab", None) is not None),
                         ("sweeping", bool(getattr(self.ed, "_sweeping", None)))):
            if on:
                return name

        return ""

    @_guarded
    def _message(self, cid: int, msg) -> None:
        if self.session is None:
            return

        kind = msg.get("t") if isinstance(msg, dict) else None
        doc_msg = isinstance(kind, str) and kind in (DOC_MSGS_HOST if self.session.role == "host"
                           else DOC_MSGS_MEMBER)

        if doc_msg and (self.queue or (self._busy() and _moves_lines(msg))):
            # Behind a gesture, or behind something already waiting -- order
            # matters. A change to other people's lines alone never waits:
            # it cannot move anything under this hand.
            if not self.queue:
                self._held_since = time.monotonic()

            self.queue.append((cid, msg))
            self.drain.start()
            return

        self._handle(cid, msg)

    @_guarded
    def _drain(self) -> None:
        if not self.queue:
            self.drain.stop()
            return

        late = time.monotonic() - self._held_since > HOLD_FOR

        if self._busy() and not late:
            return

        if late and self._busy():
            log(f"applied {len(self.queue)} waiting change(s) mid-gesture "
                f"after {HOLD_FOR}s (busy: {self._why_busy()})")

        while self.queue and self.session is not None:
            cid, msg = self.queue.pop(0)

            self._handle(cid, msg)

        if not self.queue:
            self.drain.stop()

    def _handle(self, cid: int, msg) -> None:
        if self.session.role == "host":
            if isinstance(msg, dict) and msg.get("t") in ("moved", "moving",
                                                          "done"):
                self._handover_msg(cid, msg)
                return

            n = len(self.session.outbox)
            last = self.session._chat_id

            try:
                why = self.session.on_message(cid, msg)
            except Exception:                    # noqa: BLE001
                # What one joiner sends must never end it for everybody.
                traceback.print_exc()

                why = "sent something that could not be read"

            new = [m for m in self.session.chat if m["i"] > last]

            if new:
                self._chat_arrived(new)

            timed = False

            for _pid, out in self.session.outbox[n:]:
                if out.get("t") == "applied" and out.get("by") != 0:
                    self._remote(out["ops"])
                    self._credit()

                    timed = timed or bool(out.get("sy") or out.get("usy"))
                elif out.get("t") == "notes":
                    self._new_notes(out["u"])

            self._flush()
            if why:
                log(f"dropped a joiner: {why}")
                self.session.leave(cid)
                if self.net is not None:
                    self.net.drop(cid, why)

                self._flush()

            if cid not in self.session.peers or (isinstance(msg, dict) and msg.get("t") == "name"):
                self.voice.peers()                  # a bye, a rename: the hub's roster follows

            if timed or (msg.get("t") in ("here", "claim", "release", "note",
                                          "unnote", "name", "ask", "give")
                         if isinstance(msg, dict) else False):
                self._paint()

            return

        if isinstance(msg, dict) and msg.get("t") == "voice":
            self.voice.member_key(msg.get("k"))     # never reaches Member: older ones call it wrong
            return

        try:
            got = self.session.on_message(msg)
        except C.Bad as e:
            log(f"the host sent something wrong: {e}")
            self.leave()
            self.ed.notify("left the session — the host sent something "
                           "this editor does not understand")
            return

        if "doc" in got or got.get("back"):
            self._here_said = None      # a host that (re)welcomes us knows nothing yet

        if "doc" in got:
            self._take(got["doc"])

        if "ops" in got:
            self._remote(got["ops"], resync=got.get("resync", False))

        if got.get("back"):
            self._back_in()

        if got.get("settled"):
            self.session.settle()
            self.after_refresh()

        if "told" in got:
            self._told(got["told"])

        if "resume" in got:
            self._resume = got["resume"]

        if "fix" in got:
            log(f"refused by the host: {got['why'] or '(no reason)'}")
            self._remote(got["fix"], snapshots=False)
            self.ed.notify(f"not changed — {got['why']}" if got["why"]
                           else "not changed")

        if "end" in got:
            self._end(got["end"])
            return

        if "who" in got or "doc" in got:
            self._role_said()

        if "become" in got:
            self._become(got["become"])
            return

        if "move" in got:
            self._move(got["move"], got.get("host", ""))

        if "handover_off" in got:
            self._move_off(got["handover_off"])

        if "song" in got:
            self._song(got["song"])

        if "env" in got:
            self.host_env = got["env"]

            self._line_up()

        if "notes" in got:
            self._new_notes(got["notes"])

        if "said" in got:
            self._chat_arrived([got["said"]])

        self._flush()
        self._paint()

    def _back_in(self) -> None:
        """Back after a gap -- reconnected, or across to a new host: the
        host's lyric, with what was edited here meanwhile put onto it and
        sent. Where both changed the same words theirs stay, and this
        version goes to Recover."""
        from ..saving import backups

        s, ed = self.session, self.ed
        mine = ed.doc.clone()
        ops_, lost = s.rejoin(ed.doc)

        if lost:
            backups.stash(mine, ed._song_name(), "before getting back in")

        self._remote(ops_, resync=True)

        sent = len(C.touched(C.diff(s.shared, ed.doc)))
        self._play_sent = None

        self.after_refresh()
        log(f"back in the session: {sent} line(s) of this editor's sent, "
            f"{len(lost)} had changed there too")

        said = "back in the session"

        if sent:
            said += f" — {_lines(sent)} you worked on {'was' if sent == 1 else 'were'} sent"

        if lost:
            said += (f". {_lines(len(lost)).capitalize()} had been changed "
                     "there too, so theirs stay; your version is in File ▸ "
                     "Recover…")

        ed.notify(said, hold=bool(lost))
        self._here_soon()

    def _role_said(self) -> None:
        """Say what changed about who may edit, once."""
        s = self.session
        solo = s.solo
        now = (bool(s.peers.get(s.me, {}).get("ro")), solo,
               s.role == "member" and s.frozen and solo is None
               and not s.moving)
        was, self._role_seen = self._role_seen, now
        tell = self.ed.notify

        if now[0] and not was[0]:
            tell("you are watching this session — the host lets you see it, "
                 "not edit it")
        elif was[0] and not now[0]:
            tell("the host lets you edit now")

        if solo != was[1]:
            if solo is None:
                tell("everyone can edit again")
            elif solo == s.me:
                tell("the whole lyric is yours to edit — press Done when you "
                     "are finished", hold=True)
            else:
                tell(f"{s.names().get(solo, 'someone')} is editing everything "
                     "— you can edit again when they are done")

        if now[2] != was[2]:
            tell("the host has frozen the lyric for now" if now[2] else
                 "the lyric is open for editing again")

    def _take(self, doc: M.Doc) -> None:
        """Joining: the host's lyric replaces this one, kept safe first."""
        from ..saving import backups

        ed = self.ed
        kept = bool(ed.doc.lines) and backups.stash(
            ed.doc, ed._song_name(), "before joining a session") is not None
        ed.doc = doc
        ed.path = None
        ed.song_id = None

        ed._undo.clear()
        ed._redo.clear()

        ed.dirty = True

        self._redraw(True)
        ed.show_editor()

        host = self.session.names().get(0) or (
            self.net.host_name() if self.net else "")

        ed.notify((f"joined {host}'s session" if host else "joined")
                  + (" — the lyric you had open is in File ▸ Recover…"
                     if kept else ""), hold=kept)
        if self.panel:
            self.panel.joined()

        self._placed = False

        self._here_soon()

    def _remote(self, ops_: list, snapshots: bool = True,
                resync: bool = False) -> None:
        """Somebody else's change: on screen, and in every snapshot."""
        if not ops_:
            return

        ed = self.ed
        moved = C.structural(ops_)
        kept = self._places() if moved else None

        C.apply(ed.doc, ops_)
        if snapshots:
            for snap in (*ed._undo, *ed._redo):
                H.apply(snap, ops_)

        if kept is not None:
            self._put(kept)

        self._check_places()

        ed.dirty = True

        self._redraw(moved or resync)

    def _redraw(self, relayout: bool) -> None:
        self._applying = True

        try:
            self.ed.refresh(relayout=relayout)
        finally:
            self._applying = False

    # ---------------------------------------------------- where people are
    @_guarded
    def _send_here(self) -> None:
        if not self.active():
            return

        L, doc = self.ed.list, self.ed.doc
        i, v, k = L.cursor
        cur = [doc.lines[i].uid, int(v), int(k)] if 0 <= i < len(doc.lines) \
            else None
        sel = sorted({doc.lines[line].uid for line, _v in L.selection
                      if 0 <= line < len(doc.lines)})

        if len(sel) > C.SEL_HOLD:
            sel = []                        # nobody works on that many at once

        if not self._placed:
            cur, sel = None, []

        said = self._here_said

        if said is not None and said[0] is self.session and said[1:] == (cur, sel):
            pass                            # the same place twice is said once
        elif self.session.role == "host":
            self.session.here(0, cur, sel)
        else:
            self.session.here(cur, sel)

        # Held with the session itself: a new one -- hosting, joining, a
        # hand-over -- has heard nothing yet.
        self._here_said = (self.session, cur, sel)
        self._here_at = time.monotonic()

        self._flush()
        self._paint()

    def _places(self) -> dict:
        L, doc = self.ed.list, self.ed.doc

        def u(i):
            return doc.lines[i].uid if 0 <= i < len(doc.lines) else None

        return {"cursor": (u(L.cursor[0]), L.cursor[0], *L.cursor[1:]),
                "sel": [(u(a), b) for a, b in L.selection],
                "anchor": (u(L._anchor[0]), L._anchor[1]),
                "words": [(u(a), b, c) for a, b, c in L.word_sel],
                "next": (u(L.next_row[0]), L.next_row[1]) if L.next_row else None}

    def _put(self, kept: dict) -> None:
        L, doc = self.ed.list, self.ed.doc
        at = {ln.uid: i for i, ln in enumerate(doc.lines)}
        uid, was, v, k = kept["cursor"]
        line = at.get(uid, min(was, max(0, len(doc.lines) - 1)))
        L.cursor = (line, v if uid in at else 0, k if uid in at else 0)
        L.selection = {(at[a], b) for a, b in kept["sel"] if a in at}
        a, b = kept["anchor"]
        L._anchor = (at[a], b) if a in at else (line, 0)
        L.word_sel = {(at[a], b, c) for a, b, c in kept["words"] if a in at}
        nxt = kept["next"]
        L.next_row = (at[nxt[0]], nxt[1]) if nxt and nxt[0] in at else None

    def _check_places(self) -> None:
        """Whatever the list remembers by number must still point at
        something: a remote change can shorten a line it does not hold."""
        L, doc = self.ed.list, self.ed.doc
        i, v, k = L.cursor
        g = doc.group(i, v)

        if g is None:
            i = min(max(0, i), max(0, len(doc.lines) - 1))
            v, k = 0, 0
            g = doc.group(i, 0)

        if g is not None and g.syls:
            k = min(max(0, k), len(g.syls) - 1)

        L.cursor = (i, v, k)
        L.selection = {(a, b) for a, b in L.selection if doc.group(a, b)}
        L.word_sel = {(a, b, c) for a, b, c in L.word_sel
                      if doc.group(a, b) and 0 <= c < len(doc.group(a, b).words())}

    def _paint(self) -> None:
        """Other people's lines and cursors onto the list, names onto the
        strip."""
        if not self.active():
            return

        doc, me = self.ed.doc, self.me()
        at = {ln.uid: i for i, ln in enumerate(doc.lines)}
        peers = self.session.peers
        claimed = self.claimed()
        held = {}

        for uid, pid in self.owner().items():
            if uid not in at or pid not in peers:
                continue

            if pid == me:
                # Your own: only what you claimed (or were given), not the
                # line your cursor is on -- that one you can already see.
                if uid in claimed:
                    held[at[uid]] = (peers[pid]["c"], True, True)

                continue

            held[at[uid]] = (peers[pid]["c"], uid in claimed, False)

        synced = {at[u]: (v["c"], v["n"]) for u, v in self.synced().items()
                  if u in at}
        held_at = {}
        people = []

        for pid, p in sorted(peers.items()):
            where = ""

            if p.get("at") and p["at"][0] in at:
                line = at[p["at"][0]]
                where = f"line {line + 1}"

                if pid != me:
                    held_at[(line, p["at"][1])] = (p["at"][2], p["c"])

            people.append((pid, p["c"], "you" if pid == me else p["n"],
                           where
                           + (" (watching)" if p.get("ro") else "")
                           + (" (following)" if pid == self.following
                              else "")))

        noted = {}

        for uid, ns in self.notes().items():
            if uid in at and ns:
                tip = "<qt>" + "<br>".join(
                    f"<b>{html.escape(n['n'])}</b>: {html.escape(n['x'])}"
                    for n in ns) + "</qt>"
                noted[at[uid]] = (len(ns), tip)

        L = self.ed.list
        L.on_note = self.open_notes

        if noted != L.noted:
            L.noted = noted

            L._note_at.clear()
            L.viewport().update()

        if held != L.held or held_at != L.held_at or synced != L.synced:
            L.held, L.held_at, L.synced = held, held_at, synced

            L.viewport().update()

        self.strip.show_people(people)
        self._settle_asks(peers)
        self.strip.show_note(*self.banner())
        if self.panel:
            self.panel.show_notes()
            self.panel.show_chat()

        if self.following is not None:
            p = peers.get(self.following)

            if p is None:
                self._unfollow(paint=False)     # they left
            elif p.get("at") and p["at"] != self._followed_at:
                self._followed_at = p["at"]

                self._reveal(p["at"])

        if self.panel:
            self.panel.refresh_people()
