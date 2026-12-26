"""Smart playlists: rules over the play log, the library and the songs on this computer, worked
out again when any of them changes. Notes: docs/notes/mild-lyrics/music/smart_playlists.md."""

from __future__ import annotations

import functools
import json
import random
import time
import uuid

from music import autoplay as AP, downloads as DL, play_log as PLG
from home_pages.common import _row_of, same_key

DAY = 86400.0
RECENT = 30             # days "Plays, last 30 days" looks back
AT_LEAST, AT_MOST = "at least", "at most"
IS, IS_NOT = "is", "is not"
HAS, HAS_NOT = "contains", "does not contain"
WITHIN, NOT_WITHIN = "in the last", "not in the last"
# field: (label, the comparisons it has, what its value is)
FIELDS = {
    "plays": ("Plays", (AT_LEAST, AT_MOST), "number"),
    "recent": (f"Plays, last {RECENT} days", (AT_LEAST, AT_MOST), "number"),
    "skips": ("Skips", (AT_MOST, AT_LEAST), "number"),
    "last": ("Last played", (WITHIN, NOT_WITHIN), "days"),
    "liked": ("Liked", (IS, IS_NOT), ""),
    "here": ("On this computer", (IS, IS_NOT), ""),
    "artist": ("Artist", (HAS, HAS_NOT), "text"),
    "title": ("Title", (HAS, HAS_NOT), "text"),
    "album": ("Album", (HAS, HAS_NOT), "text"),
    "lyrics": ("Lyrics", (IS, IS_NOT), "lyrics"),
    "length": ("Length", (AT_LEAST, AT_MOST), "minutes"),
}
LYRICS = {"word-by-word": "w", "line by line": "lr", "none": "n"}       # shown: Home.kind_of's letters
ORDERS = {"plays": "Most played", "last": "Last played first", "oldest": "Longest unplayed first",
          "artist": "Artist", "title": "Title", "random": "Shuffled daily"}
LIMITS = [25, 50, 100, 200, 500, 0]     # 0: every song that fits
PLAYED = {"plays", "recent", "skips", "last"}       # rules about a history: a song never played has none
NEAR = 8                # artists new songs come from when no rule names one, and how many of each
NEAR_EACH = 10
NEW = {"any": False, "fresh": False, "order": "plays", "limit": 100, "rules": [{"f": "plays", "op": AT_LEAST, "v": 5}]}


@functools.lru_cache(maxsize=32768)
def _key(title: str, by: str) -> tuple:
    return AP.title_of({"name": title}), AP.artist_of({"sub": by}), \
        tuple(sorted({w.lower() for w in DL.CUT.findall(title)}))


def key_of(row: dict) -> tuple:
    """One song wherever its row came from; a live cut or a remix is its own. Memoised: a
    history of 6,500 plays was 200 ms of names each time a song ended."""
    return _key(row.get("name") or row.get("title") or "", row.get("sub") or row.get("artist") or "")


def clean(rules: dict) -> dict:
    """Rules as kept: known fields and comparisons only, values of the right kind."""
    out = {"any": bool(rules.get("any")), "fresh": bool(rules.get("fresh")), "order": rules.get("order") if rules.get("order") in ORDERS else "plays",
           "limit": rules.get("limit") if rules.get("limit") in LIMITS else 100, "rules": []}

    for r in rules.get("rules") or []:
        f = FIELDS.get(r.get("f")) if isinstance(r, dict) else None

        if f is None:
            continue

        v = r.get("v")

        if f[2] in ("number", "days", "minutes"):
            try:
                v = max(0.0, float(v))
            except (TypeError, ValueError):
                continue

            v = int(v) if v == int(v) else v
        elif f[2] == "text":
            v = str(v or "").strip()

            if not v:
                continue
        elif f[2] == "lyrics":
            v = v if v in LYRICS else next(iter(LYRICS))
        else:
            v = ""

        out["rules"].append({"f": r["f"], "op": r.get("op") if r.get("op") in f[1] else f[1][0], "v": v})

    return out


def said(rules: dict) -> str:
    """The rules in a line, for the page's head."""
    bits = []

    for r in rules["rules"]:
        label, _ops, kind = FIELDS[r["f"]]

        if not kind:
            bits.append(("" if r["op"] == IS else "not ") + label.lower())
        elif kind == "days":
            bits.append(f"played {r['op']} {r['v']} day{'s' if r['v'] != 1 else ''}")
        elif kind == "text":
            bits.append(f"{label.lower()} {r['op']} “{r['v']}”")
        else:
            bits.append(f"{label.lower()} {r['op']} {r['v']}" + (" min" if kind == "minutes" else ""))

    text = (" or " if rules["any"] else ", ").join(bits) or "every song"

    return text[:1].upper() + text[1:] + ("; and songs not played yet" if rules.get("fresh") else "")


def pool(log_rows: list[dict], liked: list[dict], lists: list[dict], here: list[dict], now: float | None = None,
         keys=key_of) -> list[dict]:
    """Every song known, once: {"row", "plays", "recent", "skips", "last", "liked", "here"}. A
    library row leads its play-log one: it has the catalogue's cover and links."""
    now = time.time() if now is None else now
    out: dict[tuple, dict] = {}

    def at(row: dict) -> dict:
        k = keys(row)
        e = out.get(k)

        if e is None:
            e = out[k] = {"row": row, "plays": 0, "recent": 0, "skips": 0, "last": 0.0, "liked": False, "here": False}

        return e

    for r in liked:
        at(r)["liked"] = True

    for r in lists:
        at(r)

    for r in here:
        e = at(r)
        e["here"] = True
        e["row"] = dict(e["row"], _track=r["_track"]) if r.get("_track") and "_track" not in e["row"] else e["row"]

    for r in log_rows:
        e = at(r)

        if PLG.PlayLog.counted(r):
            e["plays"] += 1
            e["recent"] += now - r.get("t", 0) <= RECENT * DAY

            e["last"] = max(e["last"], r.get("t", 0))
        elif r.get("skip"):
            e["skips"] += 1

    return [e for k, e in out.items() if k[0]]


def fits(e: dict, r: dict, now: float, kind_of) -> bool:
    """Whether one song passes one rule."""
    f, op, v, row = r["f"], r["op"], r["v"], e["row"]

    if f in ("plays", "recent", "skips"):
        return e[f] >= v if op == AT_LEAST else e[f] <= v

    if f == "last":                                 # never played: not in the last anything
        return (e["last"] > 0 and now - e["last"] <= v * DAY) == (op == WITHIN)

    if f in ("liked", "here"):
        return e[f] == (op == IS)

    if f == "lyrics":
        return ((kind_of(row) or "-") in LYRICS[v]) == (op == IS)

    if f == "length":
        ms = row.get("ms") or 0

        return bool(ms) and (ms >= v * 60000 if op == AT_LEAST else ms <= v * 60000)

    text = {"artist": row.get("sub") or row.get("artist"), "title": row.get("name") or row.get("title"),
            "album": row.get("album")}[f]

    return (v.casefold() in str(text or "").casefold()) == (op == HAS)


def named(rules: dict) -> list[str]:
    """The artists the rules ask for by name."""
    return list(dict.fromkeys(r["v"] for r in rules["rules"] if r["f"] == "artist" and r["op"] == HAS))


def artists_in(songs: list[dict], text: str = "", n: int = NEAR) -> list[str]:
    """The first artists of `songs` most played, those with `text` in their name."""
    got: dict[str, list] = {}

    for e in songs:
        name = str(e["row"].get("sub") or e["row"].get("artist") or "").split(",")[0].strip()

        if name and text.casefold() in name.casefold():
            at = got.setdefault(name.casefold(), [0, 0, name])

            at[0] += e["plays"]
            at[1] += 1

    return [name for _p, _c, name in sorted(got.values(), key=lambda a: (-a[0], -a[1]))[:n]]


def fresh(songs: list[dict], rules: dict, catalogue: list[list[dict]], known: list[dict], now: float | None = None,
          kind_of=lambda _r: None, banned=lambda _r: False) -> list[dict]:
    """Songs never played that the rest of the rules let in: from `songs` (the pool) and each
    artist's `catalogue`. With no artist named, only ones by the artists of `known`, a few each."""
    now = time.time() if now is None else now
    rs = [r for r in rules["rules"] if r["f"] not in PLAYED]
    join = any if rules["any"] else all
    near = None if named(rules) else {a.casefold() for a in artists_in(known)}
    seen = {key_of(e["row"]) for e in songs}
    cands = [dict(e, rank=0) for e in songs if not e["plays"] and not e["skips"]]

    for rows in catalogue:
        for i, r in enumerate(rows):
            k = key_of(r)

            if k[0] and k not in seen and not banned(r):
                seen.add(k)
                cands.append({"row": dict(r, kind="track"), "plays": 0, "recent": 0, "skips": 0, "last": 0.0,
                              "liked": False, "here": False, "rank": i})

    out, each = [], {}

    for e in cands:
        if near is not None:
            who = str(e["row"].get("sub") or e["row"].get("artist") or "").split(",")[0].strip().casefold()

            if who not in near or each.get(who, 0) >= NEAR_EACH:
                continue

        if rs and not join(fits(e, r, now, kind_of) for r in rs):
            continue

        if near is not None:
            each[who] = each.get(who, 0) + 1

        out.append(e)

    return out


def pick(songs: list[dict], rules: dict, seed: str = "", now: float | None = None,
         kind_of=lambda _r: None, new: list[dict] = ()) -> list[dict]:
    """The songs of `pool` the rules let in, in their order, up to their limit. `new`: fresh()'s,
    sorted in with them, and never crowded out: a quarter of the limit is theirs."""
    now = time.time() if now is None else now
    # The lyrics rule last: it alone looks beyond the song's own numbers.
    rs = sorted(rules["rules"], key=lambda r: r["f"] == "lyrics")
    join = any if rules["any"] else all
    got = [e for e in songs if not rs or join(fits(e, r, now, kind_of) for r in rs)]

    if new:
        have = {id(e["row"]) for e in got}
        new = [e for e in new if id(e["row"]) not in have]

        got += new

    fold = lambda e, *ks: next((str(e["row"].get(k)).casefold() for k in ks if e["row"].get(k)), "")     # noqa: E731
    title = lambda e: fold(e, "name", "title")                                                           # noqa: E731
    by = {"plays": lambda e: (-e["plays"], -e["last"], e.get("rank", 0), title(e)),
          "last": lambda e: (-e["last"], e.get("rank", 0), title(e)),
          "oldest": lambda e: (e["last"], title(e)), "title": title,
          "artist": lambda e: (fold(e, "sub", "artist"), fold(e, "album"), title(e))}.get(rules["order"])

    got.sort(key=by or title)
    if by is None:
        random.Random(f"{seed}|{time.strftime('%Y-%m-%d', time.localtime(now))}").shuffle(got)

    most = rules["limit"]

    if most and new and len(got) > most:
        ids = {id(e) for e in new}
        old = [e for e in got if id(e) not in ids]
        room = max(most - len(old), min(len(new), most // 4))
        keep = {id(e) for e in old[:most - room]} | {id(e) for e in [e for e in got if id(e) in ids][:room]}

        return [e for e in got if id(e) in keep]

    return got[:most] if most else got


class SmartLists:
    """Home's side of them: kept in library.json under "smart", shown among the playlists."""

    def init_smart(self) -> None:
        self.dz_rev = 0                                 # catalogue answers so far
        # id -> (what they were made from, its songs, whether more are asked for, dz_rev then)
        self._smart_got: dict[str, tuple] = {}

    def smart_of(self, uri: str) -> dict | None:
        pid = uri.rsplit(":", 1)[-1] if uri.startswith("mild:smart:") else ""

        return next((s for s in self.library.d["smart"] if s["id"] == pid), None) if pid else None

    def smart_item(self, s: dict) -> dict:
        """One as a tile, a sidebar row or a page's subject. Its songs are not worked out for it."""
        held = self._smart_got.get(s["id"])
        n = len(held[1]) if held else None

        return {"uri": f"mild:smart:{s['id']}", "kind": "playlist", "name": s["name"], "smart": True,
                "sub": ("Smart playlist" if n is None else f"{n} song{'s' if n != 1 else ''} · smart playlist"),
                "art": next((r["art"] for r in held[1] if r.get("art")), "") if held else ""}

    def smart_items(self) -> list[dict]:
        return [self.smart_item(s) for s in self.library.d["smart"]]

    def smart_songs(self) -> list[dict]:
        """pool() of everything known here, made again when the log, the library or the files change."""
        here, liked = self.all_here(), self.liked_rows

        def make() -> list[dict]:
            known = self.log.covers()
            rows = [dict(_row_of(self.local_history(PLG.with_art(r, known))),
                         **{k: r[k] for k in ("s", "skip", "len") if k in r}) for r in self.log.load()]
            lists = [dict(x, kind=x.get("kind") or "track") for p in self.library.playlists() for x in p.get("items") or []]

            return pool(rows, [dict(x, kind=x.get("kind") or "track") for x in liked], lists,
                        [self.local_item(t) for t in here])

        return self.made("smart songs", (self.log.rev, self.library.rev, here, len(here), liked,
                                         time.strftime("%Y-%m-%d")), make)

    def songs_by(self, name: str) -> list[dict] | None:
        """The catalogue's songs by an artist of this name; [] when it has none, None while asked."""
        if self.offline:
            return []

        a = self.artist_found(name)

        if a is None:
            return [] if self.dz.failed("search:" + name) else None

        uri = a.get("uri") or ""

        return self._dz_part("songs:" + uri, "tracks", lambda: self.dz.songs(uri)) if uri else []

    def smart_new(self, rules: dict) -> tuple[list[dict], bool]:
        """fresh() for these rules, and whether an artist's songs are still being asked for."""
        songs = self.smart_songs()
        known = pick(songs, dict(rules, limit=0), kind_of=self.kind_of)
        names = named(rules)

        if names:                   # "linkin" is no artist: the ones known with it in their name
            names = [n for t in names for n in ([t] if self.offline or self.artist_found(t) != {} else
                                                artists_in(songs, t, 3))]
        else:
            names = artists_in(known)

        got = [self.songs_by(n) for n in names]
        banned = self.banned_keys()
        rows = fresh(songs, rules, [g for g in got if g], known, kind_of=self.kind_of,
                     banned=lambda r: bool(AP.keys(r) & banned) or f"*|{AP.artist_of(r)}" in banned)

        return rows, any(g is None for g in got)

    def smart_waits(self, s: dict) -> bool:
        got = self._smart_got.get(s["id"])

        return bool(got and got[2])

    def smart_rows(self, s: dict) -> list[dict]:
        songs = self.smart_songs()
        words = self.kinds.rev if any(r["f"] == "lyrics" for r in s["rules"]["rules"]) else 0
        # New songs come in as the catalogue answers: made again at each answer while any is awaited.
        new = s["rules"].get("fresh")
        key = (songs, json.dumps(s["rules"], sort_keys=True), words) + (
            (self.offline, len(self.hidden()), int(time.time() // 21600)) if new else ())
        got = self._smart_got.get(s["id"])

        if got is None or not same_key(got[0], key) or (got[2] and got[3] != self.dz_rev):
            rev = self.dz_rev
            more, waits = self.smart_new(s["rules"]) if new else ((), False)
            rows = [e["row"] for e in pick(songs, s["rules"], s["id"], kind_of=self.kind_of, new=more)]
            got = self._smart_got[s["id"]] = (key, rows, waits, rev)

        return got[1]

    def smart_data(self, uri: str) -> dict | None:
        """Its page's data, as pl_data gives a playlist's."""
        s = self.smart_of(uri)

        if s is None:
            return None

        rows = self.smart_rows(s)
        more = " · looking for more…" if self.smart_waits(s) else ""

        return {"uri": uri, "name": s["name"], "mine": False, "owner": "", "sub": said(s["rules"]) + more,
                "smart": True, "total": len(rows), "art": next((r["art"] for r in rows if r.get("art")), ""),
                "tracks": rows}

    # ------------------------------------------------------------ making and changing
    def smart_edit(self, uri: str = "") -> None:
        """The rules' window, for a new one or the one at `uri`."""
        s = self.smart_of(uri)
        got = self.ask_rules(s["name"] if s else "", s["rules"] if s else NEW)

        if got is None:
            return

        name, rules = got

        if s is None:
            s = {"id": uuid.uuid4().hex[:12], "name": name, "created": time.time(), "rules": rules}

            self.library.d["smart"].insert(0, s)
        else:
            s["name"], s["rules"] = name, rules

        self.library.save()

        rows = self.smart_rows(s)

        if uri:
            self.arg = self.smart_item(s)
        else:
            self.go("playlist", self.smart_item(s))

        self.say(f"“{name}”: {len(rows)} song{'s' if len(rows) != 1 else ''} now")

    def smart_delete(self, uri: str) -> None:
        s = self.smart_of(uri)

        if s is None:
            return

        at = self.library.d["smart"].index(s)

        self.library.d["smart"].remove(s)
        self._smart_got.pop(s["id"], None)
        self.library.save()
        self.leave_playlist(uri)

        def undo():
            self.library.d["smart"].insert(at, s)
            self.library.save()

        self.say(f"Deleted “{s['name']}”; its songs stay where they are", undo)

    def ask_rules(self, name: str, rules: dict) -> tuple[str, dict] | None:
        """(name, rules) from the window, None when cancelled. On its own, for tests."""
        dlg = dialog(self.v, name, rules, self.smart_songs(), self.kind_of, self.smart_new)

        return dlg.answer() if dlg.exec() == dlg.DialogCode.Accepted else None


def dialog(parent, name: str, rules: dict, songs: list[dict], kind_of, more=None):
    """The rules' window (home_pages/smart_rules.py). `more`: smart_new, for the songs not played yet."""
    from home_pages.smart_rules import Rules

    return Rules(parent, name, rules, songs, kind_of, more)
