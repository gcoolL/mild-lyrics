"""Host: the one copy that decides."""

from __future__ import annotations

import time

from .. import model as M
from .diffing import adopt, apply, blocking, diff, digest, merge_line, touched, word_key
from .limits import (
    ASK_GAP, Bad, CAN, CHAT_BURST, COLOURS, HOLD_IDLE, MAX_CHAT_KEPT, MAX_CONTRIBUTORS,
    MAX_LINES, MAX_META_STR, MAX_NOTES, MAX_NOTES_LINE, MAX_PEERS, PLAY_GAP, SEL_HOLD,
    STATE_GAP, STRIKES,
)
from .locks import _any_time, _who, Locks, timing
from .wire import (
    _list, _uid, can_in, chat_text, clean_name, doc_out, line_in, line_out, merge_part,
    note_text, ops_in, play_in, playing_now,
)


class Host:
    """The authority. The host's own edits go through `local` like anybody's.

    Everything to be sent is put in `outbox` as (pid, message), pid None for
    everyone; the window drains it after every call.
    """

    role = "host"

    def __init__(self, doc: M.Doc, name: str) -> None:
        M.ensure_unique(doc)

        self.shared = doc.clone()
        self.me = 0
        self.rev = 0
        self.peers: dict[int, dict] = {0: {"n": clean_name(name),
                                           "c": COLOURS[0], "at": None}}
        self.locks = Locks()
        self.outbox: list[tuple[int | None, dict]] = []
        self.strikes: dict[int, int] = {}
        self._hashed_at = 0.0
        self.contributors: list[str] = []     # names, in order of first edit
        self.notes: dict[str, list[dict]] = {}  # line uid -> notes on it
        # Who last timed each line: uid -> {n: name, c: colour}. Kept by
        # name and colour, not id, so it outlives them leaving. The
        # session's, never the file's, as notes are.
        self.synced: dict[str, dict] = {}
        self._note_id = 0
        self.chat: list[dict] = []
        self._chat_id = 0
        self._chat_times: dict[int, list] = {}
        self.can: dict[int, set] = {}         # pid -> what their editor knows
        self.play: dict[int, dict] = {}       # pid -> playhead, as heard
        self.solo: int | None = None   # who is editing everything, if anyone
        self.moving = False       # being handed to a new host: nobody edits
        self.told: list[dict] = []     # what this window must be asked or told
        self._busy_at: dict[int, float] = {0: time.monotonic()}
        self._rested: set[int] = set()     # cursors that let go by standing still
        self._asked_at: dict[int, float] = {}
        self._stated_at: dict[int, float] = {}   # when each was last sent it all
        self._owed: set[int] = set()       # who asked for it again too soon
        self.away: dict[int, dict] = {}       # dropped, and may come back
        self.hold_words = False   # True: a cursor holds its word, not its line
        self._sel: dict[int, list] = {}

    # -- people
    def names(self) -> dict[int, str]:
        return {pid: p["n"] for pid, p in self.peers.items()}

    def join(self, pid: int, hello: dict, watch: bool = False,
             back: int | None = None) -> bool:
        """`watch` comes from the invite they used, never from the hello.
        `back` is who they were before a dropped connection, said by the
        resume invite they came in on -- also never by the hello."""
        if len(self.peers) >= MAX_PEERS + 1 or pid in self.peers:
            return False

        was = self.away.pop(back, None) if back is not None else None
        used = {p["c"] for p in self.peers.values()}
        colour = next((c for c in COLOURS if c not in used), COLOURS[pid % 8])

        if was is not None and was["c"] not in used:
            colour = was["c"]

        self.peers[pid] = {"n": clean_name(hello.get("name")), "c": colour,
                           "at": None,
                           "ro": was["ro"] if was is not None else bool(watch)}
        self.can[pid] = can_in(hello.get("can"))
        self._busy_at[pid] = time.monotonic()

        if was is not None:
            if was["claims"]:
                self.locks.claim(pid, was["claims"] & self._uids())

            for notes in self.notes.values():       # theirs still, to take away
                for n in notes:
                    if n["by"] == _gone_by(back):
                        n["by"] = pid

        self.outbox.append((pid, {"t": "welcome", "you": pid, "rev": self.rev,
                                  "doc": doc_out(self.shared),
                                  "h": digest(self.shared),
                                  "notes": self.notes, "synced": self.synced,
                                  "can": list(CAN), "chat": self.chat,
                                  "who": self._who_msg(),
                                  "play": self._playheads(but=pid)}))
        self._tell_who()
        return True

    def step_away(self, pid: int) -> None:
        """Their connection dropped: they are gone for now, but who they
        were -- colour, role, the lines they claimed -- is kept for when
        they come back on their resume invite."""
        p = self.peers.get(pid)

        if p is None:
            return

        self.away[pid] = {"n": p["n"], "c": p["c"], "ro": p.get("ro", False),
                          "claims": set(self.locks.claims.get(pid, set()))}

        for notes in self.notes.values():
            for n in notes:
                if n["by"] == pid:
                    n["by"] = _gone_by(pid)

        self.leave(pid)

    def leave(self, pid: int) -> None:
        self.can.pop(pid, None)
        self.play.pop(pid, None)
        self._chat_times.pop(pid, None)
        self._busy_at.pop(pid, None)
        self._rested.discard(pid)
        self._asked_at.pop(pid, None)
        self._stated_at.pop(pid, None)
        self._owed.discard(pid)

        if self.solo == pid:
            self.solo = None

        if self.peers.pop(pid, None) is not None:
            self.locks.drop(pid)
            self.strikes.pop(pid, None)
            self._tell_who()

    def _tell_who(self, skip: int | None = None) -> None:
        """Who is where and holds what, to everyone -- or everyone but
        `skip` (to 0 alone, the host itself, so its window still redraws)."""
        msg = self._who_msg()

        if skip is None:
            self.outbox.append((None, msg))
        else:
            self.outbox.extend((to, msg) for to in self.peers if to != skip)

    def _who_msg(self) -> dict:
        """`frozen` is what an editor from before `solo` understands."""
        return {"t": "who", "peers": {
            str(pid): p for pid, p in self.peers.items()},
            "locks": self.holds(), "claims": self.claims_now(),
            "frozen": self.moving or self.solo is not None,
            "words": self.hold_words, "solo": self.solo,
            "moving": self.moving}

    # -- who holds what, as it counts now
    def holds(self) -> dict[str, int]:
        """The lock table -- empty while somebody edits everything: cursors
        and claims are kept, and count again afterwards."""
        return {} if self.solo is not None else self.locks.table()

    def claims_now(self) -> dict[str, int]:
        return {} if self.solo is not None else self.locks.claimed()

    def set_solo(self, pid: int | None) -> str:
        """Give one person the whole lyric (None: back to everybody). '' or
        why not."""
        if pid is not None:
            p = self.peers.get(pid)

            if p is None:
                return "they are not here"

            if p.get("ro"):
                return f"{p['n']} can only watch"

            if pid != 0 and "solo" not in self.can.get(pid, ()):
                return f"{p['n']}'s editor is older and cannot"

        if pid != self.solo:
            self.solo = pid

            self._tell_who()

        return ""

    def tick(self, now: float | None = None) -> bool:
        """Every few seconds: cursors standing still for HOLD_IDLE let their
        lines go (claims stay). True if there is anything to send."""
        now = time.monotonic() if now is None else now
        owed, went = bool(self._owed), False

        for pid in list(self._owed):
            self._send_state(pid)

        for pid, held in list(self.locks.presence.items()):
            if held and now - self._busy_at.get(pid, now) > HOLD_IDLE:
                self._rested.add(pid)
                self.locks.set_presence(pid, set())

                went = True

        if went:
            self._tell_who()

        return went or owed

    def _wake(self, pid: int) -> bool:
        """They did something: a rested cursor holds its line again. True if
        that is news."""
        self._busy_at[pid] = time.monotonic()

        if pid not in self._rested:
            return False

        self._rested.discard(pid)
        self.locks.set_presence(pid, self._wants(pid))
        return True

    # -- what arrives
    def on_message(self, pid: int, msg) -> str | None:
        """Handle one message from a joiner. Returns a reason to disconnect
        them, or None."""
        if pid not in self.peers:
            return "not joined"

        try:
            if not isinstance(msg, dict):
                raise Bad("message")

            kind = msg.get("t")

            if kind == "ops":
                self._their_ops(pid, ops_in(msg.get("ops")), msg.get("n"))
            elif kind == "here":
                self.here(pid, msg.get("c"), msg.get("s"))
            elif kind == "claim":
                self.claim(pid, [_uid(u) for u in
                                 _list(msg.get("u"), MAX_LINES, "claim")])
            elif kind == "release":
                raw = msg.get("u")

                self.release(pid, None if raw is None else
                             [_uid(u) for u in _list(raw, MAX_LINES, "release")])
            elif kind == "name":
                self.rename(pid, msg.get("n"))
            elif kind == "note":
                self.note(pid, _uid(msg.get("u")), msg.get("x"))
            elif kind == "unnote":
                i = msg.get("i")

                if not isinstance(i, int) or isinstance(i, bool):
                    raise Bad("note id")

                self.unnote(pid, _uid(msg.get("u")), i)
            elif kind == "chat":
                self.say(pid, msg.get("x"))
            elif kind == "ask":
                self.ask(pid, None if msg.get("all") is True else
                         [_uid(u) for u in _list(msg.get("u"), MAX_LINES, "ask")])
            elif kind in ("give", "keep"):
                to = msg.get("to")

                if not isinstance(to, int) or isinstance(to, bool):
                    raise Bad("give")

                self.reply(pid, to, [_uid(u) for u in _list(
                    msg.get("u"), MAX_LINES, "give")], kind == "give")
            elif kind == "solo":
                if pid == self.solo:
                    self.set_solo(None)
            elif kind == "play":
                self.playhead(pid, msg)
            elif kind == "resync":
                self._resync(pid)
            elif kind == "bye":
                return "left"
            else:
                raise Bad("message kind")
        except Bad as e:
            self.strikes[pid] = self.strikes.get(pid, 0) + 1

            if self.strikes[pid] >= STRIKES:
                return f"sent nonsense ({e})"

        return None

    def _uids(self) -> set[str]:
        return {ln.uid for ln in self.shared.lines}

    def _resync(self, pid: int) -> None:
        """They have drifted and ask for all of it. Asked again within
        STATE_GAP it waits for tick(): writing out the whole lyric as often as
        one person asks would hold everybody up."""
        if time.monotonic() - self._stated_at.get(pid, -STATE_GAP) < STATE_GAP:
            self._owed.add(pid)
        else:
            self._send_state(pid)

    def _send_state(self, pid: int) -> None:
        self._owed.discard(pid)

        self._stated_at[pid] = time.monotonic()

        self.outbox.append((pid, {"t": "state", "rev": self.rev,
                                  "doc": doc_out(self.shared),
                                  "h": digest(self.shared),
                                  "synced": self.synced}))

    def may_edit(self, pid: int) -> str:
        """'' if this person may change the lyric now, else why not."""
        if pid != 0 and self.peers.get(pid, {}).get("ro"):
            return "you can watch this session but not edit it"

        if self.moving:
            return "the session is moving to a new host"

        if self.solo is not None and self.solo != pid:
            return _solo_said(self.names().get(self.solo))

        return ""

    def _their_ops(self, pid: int, ops: list[dict], seq) -> None:
        seq = seq if isinstance(seq, int) and not isinstance(seq, bool) else 0

        if self.moving and "solo" in self.can.get(pid, ()):
            return      # unanswered, so they send it again when it has moved

        if self._wake(pid):
            self._tell_who()

        no = self.may_edit(pid)

        if no:
            self.outbox.append((pid, {"t": "fix", "ack": seq, "why": no,
                                      "ops": diff(_after(self.shared, ops),
                                                  self.shared)}))
            return

        # Holds are judged on what THIS edit changed (each line against the
        # version it started from), before any merging: merged, a line also
        # carries other people's words, and those are not this edit's.
        held = blocking(self.holds(), pid, ops, self.shared)

        if not held:
            merged = self._merge(ops)

            if merged is None:
                self.outbox.append((pid, {"t": "fix", "ack": seq,
                                          "why": "somebody changed the same "
                                                 "words at the same time",
                                          "ops": []}))
                self.outbox.append((pid, {"t": "state", "rev": self.rev,
                                          "doc": doc_out(self.shared),
                                          "h": digest(self.shared)}))
                return

            ops = merged

        if held:
            # All of it or none of it: the joiner's whole edit goes back.
            self.outbox.append((pid, {"t": "fix", "ack": seq,
                                      "why": _who(held, self.shared, self.names()),
                                      "ops": diff(_after(self.shared, ops),
                                                  self.shared)}))
            return

        if len(self.shared.lines) - sum(o["o"] == "del" for o in ops) \
                + sum(o["o"] == "set" for o in ops) > MAX_LINES:
            self.outbox.append((pid, {"t": "fix", "ack": seq,
                                      "why": "the lyric is at its size limit",
                                      "ops": diff(_after(self.shared, ops),
                                                  self.shared)}))
            return

        self._commit(pid, ops, seq)

    def _merge(self, ops: list[dict]) -> list[dict] | None:
        """A line somebody else changed while this edit was on its way:
        merged word by word where the two touched different words, None
        where they cannot be told apart."""
        lines = {ln.uid: ln for ln in self.shared.lines}
        out = []

        for op in ops:
            base = op.get("b")

            if op["o"] != "set" or base is None or op["u"] not in lines:
                # Never a joiner's own word for "merged": only the host says so.
                out.append({k: v for k, v in op.items()
                            if not (op["o"] == "set" and k in ("b", "m"))})
                continue

            now = lines[op["u"]]
            b, new = line_in(base, op["u"]), line_in(op["l"], op["u"])

            if b == now:                       # nothing happened meanwhile
                out.append({"o": "set", "u": op["u"], "l": op["l"], "b": base})
                continue

            merge_part(b, new, now)
            if b == now:                       # only the part was named
                out.append({"o": "set", "u": op["u"], "l": line_out(new),
                            "b": base, "m": True})
                continue

            got = merge_line(b, new, now)

            if got is None:
                return None

            out.append({"o": "set", "u": op["u"], "l": line_out(got),
                        "b": base, "m": True})

        return out

    def _commit(self, pid: int, ops: list[dict], seq: int = 0) -> None:
        ops = [{k: v for k, v in op.items() if k != "b"} for op in ops]

        edited = touched(ops)

        if edited and pid in self.peers:
            name = self.peers[pid]["n"]

            if name != "someone" and name not in self.contributors \
                    and len(self.contributors) < MAX_CONTRIBUTORS:
                self.contributors.append(name)

        before = self._uids()
        was = {ln.uid: timing(ln) for ln in self.shared.lines if ln.uid in edited}

        apply(self.shared, ops)

        now = {ln.uid: ln for ln in self.shared.lines}
        sy, unsy = [], []

        for o in ops:
            if o["o"] != "set" or o["u"] not in now:
                continue

            t = timing(now[o["u"]])

            if t == was.get(o["u"]) or (o["u"] not in was and not _any_time(t)):
                continue

            if _any_time(t) and pid in self.peers:
                self.synced[o["u"]] = {"n": self.peers[pid]["n"],
                                       "c": self.peers[pid]["c"]}

                sy.append(o["u"])
            elif self.synced.pop(o["u"], None) is not None:
                unsy.append(o["u"])

        if any(o["o"] == "order" for o in ops) or any(
                o["o"] == "del" for o in ops) or any(
                o["o"] == "set" and o["u"] not in before for o in ops):
            # Whatever order the sender proposed, everyone is told the order
            # the host ended up with -- so they all end up with it too.
            ops = [o for o in ops if o["o"] != "order"] + [
                {"o": "order", "u": [ln.uid for ln in self.shared.lines]}]

        gone = {o["u"] for o in ops if o["o"] == "del"}

        if gone:
            self.locks.forget(gone)

            for u in gone:
                self.synced.pop(u, None)

            for u in gone & set(self.notes):
                del self.notes[u]
                self.outbox.append((None, {"t": "notes", "u": u, "n": []}))

        self.rev += 1

        msg = {"t": "applied", "rev": self.rev, "by": pid, "ack": seq,
               "ops": ops}

        if sy:
            msg["sy"] = sy

        if unsy:
            msg["usy"] = unsy

        now = time.monotonic()

        if now - self._hashed_at > 0.5:
            self._hashed_at = now
            msg["h"] = digest(self.shared)

        self.outbox.append((None, msg))
        if gone:
            self._tell_who()

    # -- the host's own hands
    def local(self, doc: M.Doc, force: bool = False) -> tuple[list, str]:
        """The host edited `doc`. Returns (ops sent, why refused or '').
        Refused, the edit is undone in `doc` before this returns."""
        M.ensure_unique(doc)
        adopt(self.shared, doc)

        ops = diff(self.shared, doc)

        if not ops:
            return [], ""

        self._wake(0)

        no = "" if force else self.may_edit(0)
        held = {} if force or no else blocking(self.holds(), 0, ops, self.shared)

        if no or held:
            apply(doc, diff(doc, self.shared))
            return [], no or _who(held, self.shared, self.names())

        self._commit(0, ops)
        return ops, ""

    def here(self, pid: int, cursor, selection) -> None:
        at = None

        if cursor is not None:
            c = _list(cursor, 3, "cursor")

            if len(c) != 3 or not all(isinstance(x, int) and not isinstance(x, bool)
                                      and 0 <= x < 100000 for x in c[1:]):
                raise Bad("cursor")

            at = [_uid(c[0]), c[1], c[2]]

        sel = [_uid(u) for u in _list(selection or [], MAX_LINES, "selection")]
        self.peers[pid]["at"] = at
        self._sel[pid] = sel

        self._wake(pid)

        before = self.locks.table()

        self.locks.set_presence(pid, self._wants(pid))

        after = self.locks.table()
        # Their own move is nothing to tell them unless it moved a line to
        # somebody else -- letting go of one another cursor was on, say.
        # Their own holds they know (a window paints only its claimed lines,
        # and claims go to everyone); the others still see where they are.
        mine = all(before.get(u) in (pid, None) and after.get(u) in (pid, None)
                   for u in set(before) ^ set(after) | {
                       u for u in before if before[u] != after.get(u)})

        self._tell_who(skip=pid if pid and mine else None)

    def _wants(self, pid: int) -> set[str]:
        """What somebody's cursor and selection hold, in the mode the host
        chose: their lines, or -- holding single words -- the word their
        cursor is on and any OTHER lines they have selected."""
        p = self.peers.get(pid) or {}

        if p.get("ro") or pid in self._rested:
            return set()        # watching holds nothing, nor does standing still

        at, sel = p.get("at"), set(self._sel.get(pid, []))

        if len(sel) > SEL_HOLD:
            sel = set()

        if not self.hold_words:
            return sel | ({at[0]} if at else set())

        want = sel - ({at[0]} if at else set())

        if at:
            key = word_key(self.shared, at[0], at[1], at[2])

            want.add(key or at[0])

        return want

    # -- handing it over
    def handover_state(self, to: int) -> dict:
        """Everything a new host needs that is not already on its screen:
        who everybody is, what they hold, the notes, the session's rules."""
        people = {}

        for pid, p in self.peers.items():
            if pid in (0, to):
                continue

            people[str(pid)] = {"n": p["n"], "c": p["c"],
                                "ro": bool(p.get("ro")),
                                "claims": sorted(self.locks.claims.get(pid, ()))}

        return {"doc": doc_out(self.shared), "notes": self.notes,
                "synced": self.synced, "chat": self.chat,
                "contributors": list(self.contributors),
                "frozen": False, "words": self.hold_words, "people": people,
                "mine": sorted(self.locks.claims.get(to, ()))}

    def take_over(self, state: dict) -> list[int]:
        """Become the host of a session handed over: everybody else is
        'away' until they come across on the invite made for them, then
        returns as who they were. Returns their old ids."""
        self.notes = {u: [{**n, "by": _gone_by(n["by"])} for n in notes]
                      for u, notes in state["notes"].items()}
        self._note_id = max((n["i"] for notes in self.notes.values()
                             for n in notes), default=0)
        self.synced = dict(state.get("synced") or {})
        self.chat = list(state.get("chat") or [])
        self._chat_id = max((m["i"] for m in self.chat), default=0)
        self.contributors = list(state["contributors"])
        self.hold_words = bool(state["words"])
        uids = self._uids()

        for pid, p in state["people"].items():
            self.away[pid] = {"n": p["n"], "c": p["c"], "ro": p["ro"],
                              "claims": {u for u in p["claims"] if u in uids}}

        mine = [u for u in state["mine"] if u in uids]

        if mine:
            self.locks.claim(0, mine)

        return list(state["people"])

    def set_hold(self, words: bool) -> None:
        """Whole lines (the default) or single words."""
        self.hold_words = bool(words)

        for pid in list(self.peers):
            self.locks.set_presence(pid, self._wants(pid))

        self._tell_who()

    def claim(self, pid: int, uids) -> list[str]:
        if self.peers.get(pid, {}).get("ro"):
            return list(uids)

        self._wake(pid)

        there = self._uids()            # a claim on nothing would stay for ever
        taken = self.locks.claim(pid, [u for u in uids if u in there])

        self._tell_who()
        return taken

    def assign(self, pid: int, uids) -> list[str]:
        """The host hands lines to somebody: theirs, as if they had claimed
        them -- and theirs to let go of. Returns what somebody else holds."""
        if pid not in self.peers or self.peers[pid].get("ro"):
            return list(uids)

        taken = self.locks.give(pid, uids, self.me)

        self._tell_who()
        self._answer(pid, 0, True, [u for u in uids if u not in set(taken)],
                     gift=True)
        return taken

    # -- asking for lines, and for the whole lyric
    def ask(self, pid: int, uids: list | None) -> None:
        """Somebody asks for lines others hold (free ones are theirs at once),
        or with None, for the whole lyric -- which is the host's to answer."""
        now = time.monotonic()

        if self.peers.get(pid, {}).get("ro") \
                or now - self._asked_at.get(pid, -ASK_GAP) < ASK_GAP:
            return

        self._asked_at[pid] = now

        if uids is None:
            self.told.append({"k": "ask", "by": pid, "u": None})
            return

        there = self._uids()
        holds: dict[str, int] = {}

        for k, who in self.holds().items():
            holds.setdefault(k.split("/")[0], who)
            if who != pid:
                holds[k.split("/")[0]] = who

        free, want = [], {}

        for u in uids:
            who = holds.get(u, pid)

            if u in there and who == pid:
                free.append(u)
            elif u in there:
                want.setdefault(who, []).append(u)

        if free:
            self.claim(pid, free)

        for who, us in want.items():
            if who == 0:
                self.told.append({"k": "ask", "by": pid, "u": us})
            elif "solo" in self.can.get(who, ()):
                self.outbox.append((who, {"t": "asked", "by": pid, "u": us}))
            else:
                self._answer(pid, who, False, us)

    def reply(self, pid: int, to: int, uids: list, give: bool) -> None:
        """`pid` answers an ask, or hands lines over unasked: what they hold
        of `uids` becomes `to`'s claim."""
        if to not in self.peers or self.peers[to].get("ro") or to == pid:
            return

        if give:
            mine = {k.split("/")[0] for k, who in self.locks.table().items()
                    if who == pid}
            uids = [u for u in uids if u in mine]

            if not uids:
                return

            self.locks.give(to, uids, pid)
            self._tell_who()

        self._answer(to, pid, give, uids)

    def answer_all(self, to: int, yes: bool) -> str:
        """The host answers somebody who asked for the whole lyric."""
        why = self.set_solo(to) if yes else ""

        if not why:
            self._answer(to, 0, yes, None)

        return why

    def _answer(self, to: int, by: int, ok: bool, uids: list | None,
                gift: bool = False) -> None:
        msg = {"by": by, "ok": bool(ok), "u": uids, "gift": bool(gift)}

        if to == 0:
            self.told.append({"k": "answer", **msg})
        elif "solo" in self.can.get(to, ()):
            self.outbox.append((to, {"t": "answer", **msg}))

    def share(self, plan: dict[int, list]) -> None:
        """The host shares the song out (ops.share_out): every claim is
        replaced. Watchers and people not here get nothing."""
        uids = self._uids()

        self.locks.share({pid: {u for u in us if u in uids}
                          for pid, us in plan.items()
                          if pid in self.peers and not self.peers[pid].get("ro")})
        self._tell_who()

    def set_role(self, pid: int, watch: bool) -> None:
        if pid == 0 or pid not in self.peers:
            return

        self.peers[pid]["ro"] = bool(watch)

        if watch:
            self.locks.drop(pid)     # a watcher holds nothing, claims included
            if self.solo == pid:
                self.solo = None

        self._tell_who()

    def move(self, on: bool) -> None:
        """The session is (or is no longer) on its way to a new host."""
        self.moving = bool(on)
        self.solo = None

        self._tell_who()

    def release(self, pid: int, uids=None) -> None:
        self.locks.release(pid, uids)
        self._tell_who()

    def note(self, pid: int, uid: str, text) -> bool:
        """A note on a line, from anybody in the session."""
        text = note_text(text)

        if uid not in self._uids():
            return False

        line = self.notes.setdefault(uid, [])

        if len(line) >= MAX_NOTES_LINE or \
                sum(len(v) for v in self.notes.values()) >= MAX_NOTES:
            raise Bad("too many notes")

        self._note_id += 1
        line.append({"i": self._note_id, "by": pid,
                     "n": self.peers.get(pid, {}).get("n", "someone"),
                     "x": text})
        self.outbox.append((None, {"t": "notes", "u": uid, "n": line}))
        return True

    def say(self, pid: int, text) -> dict | None:
        """A chat message from anybody in the session (watchers too), to
        everyone whose editor has chat. None when it was dropped for coming
        too fast -- a flood is not worth disconnecting anyone over."""
        text = chat_text(text)
        n, within = CHAT_BURST
        now = time.monotonic()
        times = [t for t in self._chat_times.get(pid, []) if now - t < within]

        if pid != 0 and len(times) >= n:
            return None

        self._chat_times[pid] = times + [now]
        p = self.peers.get(pid, {})

        self._chat_id += 1

        m = {"i": self._chat_id, "by": pid, "n": p.get("n", "someone"),
             "c": p.get("c", "#a0a8ff"), "x": text}
        self.chat = (self.chat + [m])[-MAX_CHAT_KEPT:]

        for to in self.peers:
            if to != 0 and "chat" in self.can.get(to, ()):
                self.outbox.append((to, {"t": "said", **m}))

        return m

    def playhead(self, pid: int, msg) -> None:
        """Where somebody's song is, passed to everyone who can follow it.
        Sent when it jumps, starts or stops (and every few seconds), never
        every frame: the others carry it forward themselves."""
        st = play_in(msg)
        now = time.monotonic()
        last = self.play.get(pid)

        if pid != 0 and last is not None and now - last["at"] < PLAY_GAP:
            return

        st["at"] = now
        self.play[pid] = st
        self._busy_at[pid] = now            # listening to a line is work on it
        out = {"t": "play", "by": pid, "p": st["p"], "go": st["go"], "r": st["r"]}

        for to in self.peers:
            if to not in (0, pid) and "play" in self.can.get(to, ()):
                self.outbox.append((to, out))

    def _playheads(self, but: int) -> dict:
        out = {}

        for pid, st in self.play.items():
            got = playing_now(st)

            if pid != but and got is not None:
                out[str(pid)] = {"p": got[0], "go": got[1], "r": got[2]}

        return out

    def where_playing(self, pid: int):
        return playing_now(self.play.get(pid))

    def unnote(self, pid: int, uid: str, i: int) -> bool:
        """Take a note away: its writer may, and so may the host."""
        line = self.notes.get(uid) or []
        keep = [n for n in line if not (n["i"] == i and pid in (n["by"], 0))]

        if len(keep) == len(line):
            return False

        if keep:
            self.notes[uid] = keep
        else:
            self.notes.pop(uid, None)

        self.outbox.append((None, {"t": "notes", "u": uid, "n": keep}))
        return True

    def rename(self, pid: int, name) -> None:
        if pid in self.peers:
            self.peers[pid]["n"] = clean_name(name)

            self._tell_who()

    def kick(self, pid: int) -> None:
        self.outbox.append((pid, {"t": "end", "why": "the host removed you"}))
        self.leave(pid)


def credit(existing, names: list[str]) -> str:
    """SyncedBy with everyone who timed lines in it: who the file already
    named first, then each newcomer once, in the order they joined in."""
    have = [x.strip() for x in str(existing or "").split(",") if x.strip()]

    for n in names:
        if n not in have:
            have.append(n)

    return ", ".join(have)[:MAX_META_STR]


def _gone_by(pid: int) -> int:
    """Who wrote a note, once they are not here under that number: numbers are
    given out again after a hand-over, and nobody else may delete it."""
    return -1 - pid if pid >= 0 else pid


def _solo_said(name) -> str:
    return f"{name or 'someone'} is editing everything for now"


def _after(doc: M.Doc, ops: list[dict]) -> M.Doc:
    out = doc.clone()

    apply(out, ops)
    return out
