"""Who is on which lines."""

from __future__ import annotations

from .. import model as M
from .limits import Bad, MAX_LINES
from .wire import _uid, clean_name, colour_in


def timing(ln: M.Line) -> tuple:
    """Every time a line holds: what timing it changes."""
    return (ln.start, ln.end,
            tuple((x.start, x.end) for g in ln.groups() for x in g.syls))


def _any_time(t: tuple) -> bool:
    return t[0] is not None or t[1] is not None or any(
        a is not None or b is not None for a, b in t[2])


def synced_in(raw) -> dict[str, dict]:
    """Who last timed each line, as the host says: uid -> {n, c}."""
    if raw is None:
        return {}

    if not isinstance(raw, dict) or len(raw) > MAX_LINES:
        raise Bad("synced")

    out = {}

    for u, v in raw.items():
        if not isinstance(v, dict):
            raise Bad("synced")

        out[_uid(u)] = {"n": clean_name(v.get("n")), "c": colour_in(v.get("c"))}

    return out


class Locks:
    """Who holds which line, first come first served: `presence` (cursor,
    selection) and `claims` (kept until let go)."""

    def __init__(self) -> None:
        self.owner: dict[str, int] = {}
        self.presence: dict[int, set[str]] = {}
        self.claims: dict[int, set[str]] = {}

    def holder(self, uid: str) -> int | None:
        return self.owner.get(uid)

    def held_by_others(self, pid: int, uids) -> dict[str, int]:
        return {u: self.owner[u] for u in uids
                if u in self.owner and self.owner[u] != pid}

    def _settle(self, pid: int) -> None:
        want = self.presence.get(pid, set()) | self.claims.get(pid, set())

        for u, who in list(self.owner.items()):
            if who == pid and u not in want:
                del self.owner[u]

        for u in want:
            self.owner.setdefault(u, pid)

    def set_presence(self, pid: int, uids) -> None:
        self.presence[pid] = set(uids)

        self._settle(pid)
        self._regrant()

    def claim(self, pid: int, uids) -> list[str]:
        """Claim what is free; return what somebody else already holds."""
        uids = set(uids)
        taken = [u for u in uids if self.owner.get(u, pid) != pid]

        self.claims.setdefault(pid, set()).update(u for u in uids
                                                 if u not in taken)
        self._settle(pid)
        return taken

    def release(self, pid: int, uids=None) -> None:
        mine = self.claims.setdefault(pid, set())

        if uids is None:
            mine.clear()
        else:
            mine.difference_update(uids)

        self._settle(pid)
        self._regrant()

    def drop(self, pid: int) -> None:
        self.presence.pop(pid, None)
        self.claims.pop(pid, None)
        self._settle(pid)
        self._regrant()

    def forget(self, uids) -> None:
        """Lines that no longer exist are nobody's."""
        uids = set(uids)
        dead = {k for k in self.owner if k.split("/")[0] in uids} | uids

        for k in dead:
            self.owner.pop(k, None)

        for s in (*self.presence.values(), *self.claims.values()):
            s.difference_update({k for k in s if k.split("/")[0] in uids})

    def _regrant(self) -> None:
        """Somebody let go: whoever else is on those lines gets them."""
        for pid in list(self.presence):
            self._settle(pid)

        for pid in list(self.claims):
            self._settle(pid)

    def give(self, pid: int, uids, giver: int = 0) -> list[str]:
        """`giver` (the host) hands lines to `pid`: theirs, as a claim of
        theirs. What the giver holds goes with them -- the selection it gave
        from is a hold of its own -- and, as in share, so does a line where
        somebody's cursor merely is. Somebody else's claim stays theirs;
        returns those lines."""
        uids = set(uids)
        taken = [u for u in uids if self.owner.get(u, pid) not in (pid, giver)
                 and u in self.claims.get(self.owner[u], ())]
        given = uids.difference(taken)

        self.claims.get(giver, set()).difference_update(given)

        words = {k for k in self.owner if "/" in k and k.split("/")[0] in given}

        for k in words:
            del self.owner[k]

        for s in self.presence.values():
            s.difference_update(words)

        self.claims.setdefault(pid, set()).update(given)
        for u in given:
            self.owner[u] = pid

        self._regrant()
        return taken

    def share(self, plan: dict[int, set]) -> None:
        """Every claim replaced by `plan` (pid -> line uids): the host
        sharing the song out. A line given this way is theirs even where
        somebody else's cursor merely is; that cursor holds what it is on
        again once the line is let go."""
        self.claims = {pid: set(us) for pid, us in plan.items()}
        self.owner = {u: pid for pid, us in self.claims.items() for u in us}

        self._regrant()

    def table(self) -> dict[str, int]:
        return dict(self.owner)

    def claimed(self) -> dict[str, int]:
        return {u: pid for pid, us in self.claims.items() for u in us
                if self.owner.get(u) == pid}


def _who(held: dict[str, int], doc: M.Doc, names: dict[int, str]) -> str:
    """'line 12 is Sam's' -- the first of them, for the status bar."""
    at = {ln.uid: i for i, ln in enumerate(doc.lines)}
    key, pid = min(held.items(),
                   key=lambda kv: at.get(kv[0].split("/")[0], 1 << 30))
    row = at.get(key.split("/")[0])
    name = names.get(pid, "someone")
    more = f" (and {len(held) - 1} more)" if len(held) > 1 else ""

    if row is None:
        return f"a line {name} holds{more}"

    if "/" in key:
        return f"a word on line {row + 1} is {name}'s{more}"

    return f"line {row + 1} is {name}'s{more}"
