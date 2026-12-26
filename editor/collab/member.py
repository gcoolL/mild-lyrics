"""Member: a copy that follows the host's."""

from __future__ import annotations

import re
import time

from .. import model as M
from .diffing import adopt, apply, blocking, diff, digest, inverse, rebase
from .host import _solo_said
from .limits import (
    Bad, CAN, MAX_CHAT_KEPT, MAX_CONTRIBUTORS, MAX_LINES, MAX_NOTES, MAX_OUTLINE, MAX_PEERS,
    PROTO, UID, WORD_KEY,
)
from .locks import _who, synced_in
from .wire import (
    _list, _pid, _plain, _uid, can_in, chat_in, chat_text, clean_name, colour_in, doc_in,
    line_out, note_text, notes_in, ops_in, play_in, playing_now, song_in, song_url,
)


class Member:
    """A joiner's side. `shared` is the host's document as last heard, plus
    this joiner's own edits on their way there -- each of which the host
    either echoes back as applied or answers with a fix."""

    role = "member"

    def __init__(self, name: str) -> None:
        self.name = clean_name(name)
        self.me: int | None = None
        self.shared: M.Doc | None = None
        self.rev = 0
        self.peers: dict[int, dict] = {}
        self.owner: dict[str, int] = {}
        self.claims: dict[str, int] = {}
        self.frozen = False
        self.solo: int | None = None
        self.moving = False       # the session is on its way to a new host
        self.hold_words = False
        self.offline = False      # dropped, and on the way back in
        # Edits the host has not answered: (number, ops, what undoes them).
        self.flight: list[tuple] = []
        self.kept: M.Doc | None = None    # this lyric as edited while away
        self.landed: M.Doc | None = None  # the host's, on coming back
        self.outbox: list[tuple[int | None, dict]] = []
        self.sent = 0
        self.acked = 0
        self.notes: dict[str, list[dict]] = {}
        self.synced: dict[str, dict] = {}
        self.chat: list[dict] = []
        self.host_can: set = set()    # what the host's editor knows (CAN)
        self.play: dict[int, dict] = {}

    def waits(self) -> bool:
        """No host to send to just now: edits are kept until there is."""
        return self.offline or self.moving

    def may_edit(self) -> str:
        if self.peers.get(self.me, {}).get("ro"):
            return "you can watch this session but not edit it"

        if self.solo is not None and self.solo != self.me:
            return _solo_said(self.names().get(self.solo))

        if self.frozen and self.solo is None and not self.moving:
            return "the host has frozen the lyric for now"

        return ""

    def hello(self, token: str, app: str = "") -> dict:
        return {"t": "hello", "proto": PROTO, "token": token,
                "name": self.name, "app": app, "can": list(CAN)}

    def names(self) -> dict[int, str]:
        return {pid: p["n"] for pid, p in self.peers.items()}

    def held_by_others(self, uids) -> dict[str, int]:
        return {u: self.owner[u] for u in uids
                if u in self.owner and self.owner[u] != self.me}

    def local(self, doc: M.Doc, force: bool = False) -> tuple[list, str]:
        if self.shared is None:
            return [], ""

        M.ensure_unique(doc)

        was = self.kept if self.kept is not None else self.shared

        adopt(was, doc)

        ops = diff(was, doc)

        if not ops:
            return [], ""

        no = self.may_edit()
        held = {} if no else blocking(self.owner, self.me, ops, was)

        if no or held:
            apply(doc, diff(doc, was))
            return [], no or _who(held, was, self.names())

        if self.waits():
            self.kept = doc.clone()

            return [], ""

        before = {ln.uid: ln for ln in self.shared.lines}

        for op in ops:
            if op["o"] == "set" and op["u"] in before:
                op["b"] = line_out(before[op["u"]])   # what this edit started from

        undo = inverse(self.shared, ops)

        apply(self.shared, ops)
        self.sent += 1
        self.flight.append((self.sent, ops, undo))
        self.outbox.append((None, {"t": "ops", "n": self.sent, "ops": ops}))
        return ops, ""

    def _acked(self, n: int) -> None:
        self.acked = max(self.acked, n)
        self.flight = [f for f in self.flight if f[0] > self.acked]

    def base(self) -> M.Doc:
        """The lyric as the host is known to have it: without this joiner's
        edits it never answered."""
        doc = self.shared.clone()

        for _n, _ops, undo in reversed(self.flight):
            apply(doc, undo)

        return doc

    def rejoin(self, doc: M.Doc) -> tuple[list, list]:
        """Back with a host whose lyric is `landed`: what to change on this
        screen, and the lines of ours that lost. What is ours is then sent as
        an ordinary edit, by the next local()."""
        now, base = self.landed, self.base()
        self.landed = None
        got, lost = rebase(base, doc, now)

        if self.may_edit():
            was = {ln.uid: ln for ln in base.lines}
            got, lost = now, [ln for ln in doc.lines if ln != was.get(ln.uid)]
        else:
            held = blocking(self.owner, self.me, diff(now, got), now)

            if held:
                got, lost = rebase(base, doc, now,
                                   {k.split("/")[0] for k in held})

        self.shared, self.kept, self.flight = now, None, []

        return diff(doc, got), lost

    def settle(self) -> None:
        """The session stays where it was: whatever went unanswered or was
        kept meanwhile is a difference again, for the next local() to send."""
        if self.shared is not None:
            self.shared = self.base()

        self.kept, self.flight, self.acked = None, [], self.sent

    def ask(self, uids: list | None) -> str:
        """Ask for lines somebody holds, or with None for the whole lyric."""
        if "solo" not in self.host_can:
            return "the host's editor is older — ask in chat"

        self.outbox.append((None, {"t": "ask", "all": True} if uids is None
                            else {"t": "ask", "u": list(uids)}))
        return ""

    def reply(self, to: int, uids: list, give: bool) -> str:
        if "solo" not in self.host_can:
            return "the host's editor is older — let go of the lines instead"

        self.outbox.append((None, {"t": "give" if give else "keep",
                                   "to": to, "u": list(uids)}))
        return ""

    def solo_done(self) -> None:
        self.outbox.append((None, {"t": "solo", "on": False}))

    def here(self, cursor, selection) -> None:
        self.outbox.append((None, {"t": "here", "c": cursor, "s": selection}))

    def claim(self, uids) -> None:
        self.outbox.append((None, {"t": "claim", "u": list(uids)}))

    def note(self, uid: str, text: str) -> None:
        self.outbox.append((None, {"t": "note", "u": uid,
                                   "x": note_text(text)}))

    def unnote(self, uid: str, i: int) -> None:
        self.outbox.append((None, {"t": "unnote", "u": uid, "i": int(i)}))

    def playhead(self, p: float, go: bool, r: float) -> None:
        if "play" in self.host_can:
            self.outbox.append((None, {"t": "play", "p": round(float(p), 3),
                                       "go": bool(go), "r": float(r)}))

    def where_playing(self, pid: int):
        return playing_now(self.play.get(pid))

    def say(self, text: str) -> str:
        """A chat message, for the host to pass round. A reason when it
        cannot be sent."""
        if "chat" not in self.host_can:
            return "the host's editor is older and has no chat — they need to update"

        self.outbox.append((None, {"t": "chat", "x": chat_text(text)}))
        return ""

    def rename(self, name: str) -> None:
        self.name = clean_name(name)

        self.outbox.append((None, {"t": "name", "n": self.name}))

    def release(self, uids=None) -> None:
        self.outbox.append((None, {"t": "release",
                                   "u": None if uids is None else list(uids)}))

    def on_message(self, msg) -> dict:
        """Handle one message from the host; returns what the window must do:
        {"doc"}, {"ops"}, {"fix", "why"}, {"who"}, {"end"} or {}.
        Raises Bad if the host sent something no host would."""
        if not isinstance(msg, dict):
            raise Bad("message")

        kind = msg.get("t")

        if kind in ("welcome", "state"):
            return self._whole(kind, msg)

        if self.shared is None:
            raise Bad("before welcome")

        if kind == "applied":
            return self._applied(msg)

        if kind == "fix":
            ops = ops_in(msg.get("ops"))

            self._acked(_int(msg.get("ack")))
            apply(self.shared, ops)
            return {"fix": ops, "why": _plain(msg.get("why"))}

        if kind == "who":
            was = self.moving

            self._take_who(msg)
            return {"who": True, "settled": was and not self.waits()}

        if kind in ("asked", "answer"):
            by, us = msg.get("by"), msg.get("u")

            if not isinstance(by, int) or isinstance(by, bool):
                raise Bad(kind)

            if us is not None or kind == "asked":
                us = [_uid(u) for u in _list(us, MAX_LINES, kind)]

            return {"told": {"k": "ask" if kind == "asked" else "answer",
                             "by": by, "u": us, "ok": msg.get("ok") is True,
                             "gift": msg.get("gift") is True}}

        if kind == "end":
            return {"end": _plain(msg.get("why")) or "the session ended"}

        if kind == "song":
            return {"song": song_in(msg)}

        if kind == "env":
            # The host copy's loudness outline (collab_audio): only its
            # shape is checked here -- this module has no numpy -- and the
            # rest where it is unpacked.
            hz, d = msg.get("hz"), msg.get("d")

            if hz != 100 or not isinstance(d, str) or not 0 < len(d) <= MAX_OUTLINE:
                raise Bad("outline")

            return {"env": (hz, d, song_url(msg.get("u")))}

        if kind == "become":
            return {"become": _handover_in(msg.get("state"))}

        if kind in ("move", "reply"):
            code = msg.get("code")

            if not isinstance(code, str) or not 0 < len(code) <= 8192:
                raise Bad("code")

            return {kind: code, "host": clean_name(msg.get("host"))}

        if kind == "handover_off":
            return {"handover_off": _plain(msg.get("why")) or "cancelled"}

        if kind == "resume":
            iid, tok = msg.get("i"), msg.get("k")

            if not (isinstance(iid, str) and re.fullmatch(r"[0-9a-f]{16}", iid)
                    and isinstance(tok, str)
                    and re.fullmatch(r"[0-9a-f]{32}", tok)):
                raise Bad("resume")

            return {"resume": (iid, tok)}

        if kind == "play":
            by = msg.get("by")

            if not isinstance(by, int) or isinstance(by, bool):
                raise Bad("playhead")

            if by not in self.peers:
                return {}

            self.play[by] = {**play_in(msg), "at": time.monotonic()}

            return {"play": by}

        if kind == "said":
            m = chat_in([msg])[0]
            self.chat = (self.chat + [m])[-MAX_CHAT_KEPT:]

            return {"said": m}

        if kind == "notes":
            uid = _uid(msg.get("u"))
            got = notes_in(msg.get("n"))

            if got:
                if uid not in self.notes and len(self.notes) >= MAX_NOTES:
                    raise Bad("notes: too many")

                self.notes[uid] = got
            else:
                self.notes.pop(uid, None)

            return {"notes": uid}

        raise Bad("message kind")

    def _whole(self, kind: str, msg: dict) -> dict:
        """The whole lyric: on the way in or back in ("welcome"), or asked
        for again after drifting ("state")."""
        doc = doc_in(msg.get("doc"))

        if kind == "welcome":
            you = msg.get("you")

            if not isinstance(you, int) or isinstance(you, bool):
                raise Bad("you")

            self.me = you

        self.rev = _int(msg.get("rev"))

        if "synced" in msg:
            self.synced = synced_in(msg.get("synced"))

        if kind == "welcome":
            raw = msg.get("notes") or {}

            if not isinstance(raw, dict) or len(raw) > MAX_NOTES:
                raise Bad("notes")

            self.notes = {_uid(u): notes_in(v) for u, v in raw.items()}
            self.notes = {u: v for u, v in self.notes.items() if v}
            self.host_can = can_in(msg.get("can"))
            self.chat = chat_in(msg.get("chat") or [])
            raw = msg.get("play") or {}

            if not isinstance(raw, dict) or len(raw) > MAX_PEERS + 1:
                raise Bad("playheads")

            now = time.monotonic()
            self.play = {_pid(k): {**play_in(v), "at": now}
                         for k, v in raw.items()}

            if isinstance(msg.get("who"), dict):
                self._take_who(msg["who"])

            self.acked = self.sent

        if self.shared is None:
            self.shared = doc.clone()

            return {"doc": doc}

        if kind == "welcome":
            self.offline = self.moving = False
            self.landed = doc

            return {"back": True}

        # The host's lyric, with what it has not seen of ours put back.
        for _n, ops, _undo in self.flight:
            apply(doc, ops)

        ops = diff(self.shared, doc)
        self.shared = doc

        return {"ops": ops, "resync": True}

    def _applied(self, msg: dict) -> dict:
        """An edit the host has made true: somebody's, or ours coming back."""
        ops = ops_in(msg.get("ops"))
        self.rev = _int(msg.get("rev"))
        by = msg.get("by")
        who = self.peers.get(by) if isinstance(by, int) else None

        for u in [_uid(u) for u in _list(msg.get("sy") or [], MAX_LINES, "synced")]:
            if who is not None and (u in self.synced
                                    or len(self.synced) < MAX_LINES):
                self.synced[u] = {"n": who["n"], "c": who["c"]}

        for u in _list(msg.get("usy") or [], MAX_LINES, "synced"):
            self.synced.pop(_uid(u), None)

        for o in ops:
            if o["o"] == "del":
                self.synced.pop(o["u"], None)

        if by == self.me:
            self._acked(_int(msg.get("ack")))

            # Ours, echoed: already on screen and in `shared`. Only the
            # order is worth taking -- it is the one the host settled on.
            ops = [o for o in ops if o["o"] == "order" or o.get("m")]

        # Somebody else's, while ours may be in flight: our lines are ours
        # (held), so the only overlap is a lock race -- and the host's
        # answer to that comes as a fix for our edit, right after this.
        apply(self.shared, ops)

        if len(self.shared.lines) > 2 * MAX_LINES:
            raise Bad("lyric: too many lines")

        out = {"ops": ops}
        h = msg.get("h")

        if isinstance(h, str) and self.acked >= self.sent \
                and h != digest(self.shared):
            self.outbox.append((None, {"t": "resync"}))

        return out

    def _take_who(self, msg: dict) -> None:
        peers = msg.get("peers")

        if not isinstance(peers, dict) or len(peers) > MAX_PEERS + 1:
            raise Bad("peers")

        got = {}

        for k, p in peers.items():
            if not isinstance(p, dict):
                raise Bad("peer")

            at = p.get("at")

            if at is not None:
                if not (isinstance(at, list) and len(at) == 3
                        and isinstance(at[0], str) and UID.match(at[0])
                        and all(isinstance(x, int) and not isinstance(x, bool)
                                for x in at[1:])):
                    at = None

            got[_pid(k)] = {"n": clean_name(p.get("n")), "c": colour_in(p.get("c")),
                            "at": at, "ro": p.get("ro") is True}

        self.peers = got
        self.play = {k: v for k, v in self.play.items() if k in got}
        solo = msg.get("solo")
        self.solo = solo if isinstance(solo, int) and solo in got \
            and not isinstance(solo, bool) else None
        self.moving = msg.get("moving") is True
        self.frozen = msg.get("frozen") is True
        self.hold_words = msg.get("words") is True
        self.owner = _table(msg.get("locks"))
        self.claims = _table(msg.get("claims"))


def _handover_in(st) -> dict:
    """A session on its way to this editor, checked: Host.handover_state."""
    if not isinstance(st, dict):
        raise Bad("handover")

    people = {}
    raw = st.get("people")

    if not isinstance(raw, dict) or len(raw) > MAX_PEERS:
        raise Bad("handover people")

    for k, p in raw.items():
        if not isinstance(p, dict):
            raise Bad("handover person")

        people[_pid(k)] = {
            "n": clean_name(p.get("n")), "c": colour_in(p.get("c")),
            "ro": p.get("ro") is True,
            "claims": [_uid(u) for u in _list(p.get("claims") or [],
                                              MAX_LINES, "claims")]}

    notes = st.get("notes") or {}

    if not isinstance(notes, dict) or len(notes) > MAX_NOTES:
        raise Bad("handover notes")

    return {
        "doc": doc_in(st.get("doc")),
        "notes": {_uid(u): notes_in(v) for u, v in notes.items()},
        "chat": chat_in(st.get("chat") or []),
        "synced": synced_in(st.get("synced")),
        "contributors": [clean_name(x) for x in
                         _list(st.get("contributors") or [], MAX_CONTRIBUTORS,
                               "contributors")],
        "frozen": st.get("frozen") is True,
        "words": st.get("words") is True, "people": people,
        "mine": [_uid(u) for u in _list(st.get("mine") or [],
                                        MAX_LINES, "claims")]}


def _int(x) -> int:
    return x if isinstance(x, int) and not isinstance(x, bool) else 0


def _table(raw) -> dict[str, int]:
    if not isinstance(raw, dict) or len(raw) > MAX_LINES:
        raise Bad("lock table")

    out = {}

    for u, pid in raw.items():
        if isinstance(u, str) and (UID.match(u) or WORD_KEY.match(u)) \
                and isinstance(pid, int) and not isinstance(pid, bool):
            out[u] = pid

    return out
