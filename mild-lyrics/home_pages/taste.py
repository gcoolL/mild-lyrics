"""Search results with the artists listened to here in front, of those that answer equally well.

Worked out on this computer from the play log: nothing of it is sent along with a search.
Notes: docs/notes/mild-lyrics/home_page.md, 2026-12-24.
"""

from __future__ import annotations

import functools
import math
import unicodedata

import stream_source as SS
from music import play_log as PLG
from stream_source.apple_search import _artists, answers, line_answers

PLAYS = 5           # plays from which an artist is one of theirs ...
STEP = 4            # ... and every so many times more is a level up: from 5, 20 and 80 plays
AUTO_PLAY = 0.25    # what a play autoplay picked says of a taste, beside one of a song chosen
HEARD = 2           # levels more for a song chosen before, whoever it is by; one less where only autoplay did
OTHER_KIND = 2      # levels an artist needs over a song (or the reverse) to take the top from it

norm = functools.lru_cache(maxsize=16384)(SS.norm)


@functools.lru_cache(maxsize=16384)
def _key(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")

    return SS._song_title_key("".join(c for c in s if not unicodedata.combining(c)))


class Taste:
    """What the play log says of who is listened to: a level per artist, and each song's plays."""

    def __init__(self, log: PLG.PlayLog) -> None:
        plays: dict[str, float] = {}
        self.songs: dict[tuple[str, str], float] = {}

        for r in log.load():
            if not log.counted(r):
                continue

            n, title = AUTO_PLAY if r.get("auto") else 1, _key(r["title"])

            for a in {norm(a) for a in PLG.artists_of(r.get("artist", ""))}:
                plays[a] = plays.get(a, 0) + n
                self.songs[title, a] = self.songs.get((title, a), 0) + n

        self.levels = {a: 1 + int(math.log(n / PLAYS, STEP) + 1e-9) for a, n in plays.items() if n >= PLAYS}

    def by(self, row: dict) -> int:
        """The level of who a row is by: a guest's counts for one less."""

        def of(name: str) -> int:       # ("Tyler, The Creator": the log splits a line at its commas)
            return min(self.levels.get(norm(part), 0) for part in name.split(","))

        if row.get("kind") == "artist":
            return of(row.get("name", ""))

        lead, *guests = map(of, _names(row))

        return max([lead, *(n - 1 for n in guests)])

    def heard(self, row: dict) -> float:
        """How often a song row was played here, by its title and the first of its artists."""
        return self.songs.get((_key(row.get("name", "")), norm(_names(row)[0].split(",")[0])), 0)

    def level(self, row: dict) -> int:
        """A row's level: its artist's, and more for a song played. A live take, a remix or an instrumental
        has none: it would come before other artists' songs of that name."""
        if row.get("kind") != "artist" and SS.odd_take(row.get("name", "")):
            return 0

        n = self.heard(row) if row.get("kind", "track") == "track" else 0

        return self.by(row) + (HEARD if n >= 1 else HEARD - 1 if n else 0)


def _names(row: dict) -> list[str]:
    """A song or album's artists, the first one first: a song's line names guests its `artists` leave out."""
    names = [a.get("name", "") for a in row.get("artists") or []]

    if row.get("kind", "track") == "track":
        names += [n for n in str(row.get("sub", "")).split(", ") if n not in ", ".join(names)]

    return names or [""]


def _lead(row: dict) -> str:
    return (row.get("artists") or [{}])[0].get("uri") or ""


def _fit(q: str, row: dict) -> int:
    """0: called just what was typed (its artist typed too, maybe) or has it as a line, 1: begins with it,
    2: holds every word of it, 3: any other answer."""
    typed, name = _key(q), _key(row.get("name", ""))
    by = [] if row.get("kind") == "artist" else _names(row)
    said = [name]

    for a in map(_key, by):
        said += [name + a] + [a + name] * (len(typed) > len(a))

    if typed in said or line_answers(q, row):
        return 0

    return 1 if any(s.startswith(typed) for s in said) else 2 if answers(q, row.get("name", ""), *by) else 3


def favour(q: str, got: dict, taste: Taste) -> dict:
    """The answer to `q` with rows moved up past others that fit it no better, by artists listened to less.
    An artist on top gives way to one listened to more, if not called just what was typed, and to a song
    that is, if it was played here. Left on top, the answer stays as it is."""
    kinds = ("tracks", "albums", "artists")
    rows = {k: got.get(k) or [] for k in kinds}
    kind, top = next(((k, r) for k in kinds for r in rows[k] if r.get("uri") == got.get("top")), ("", None))

    if top is None or got.get("top_item") or not _key(q):
        return got

    ranks = {id(r): (_fit(q, r), taste.level(r)) for k in kinds for r in rows[k]}
    fit, level = ranks[id(top)]

    if kind == "artists" and not str(top["uri"]).startswith(SS.CHANNEL) \
            and not any(top["uri"] in [a.get("uri") for a in t.get("artists") or []] for t in rows["tracks"][:10]):
        fit = 2         # a namesake who sings none of the songs ("LIN"): not who was meant

    def takes_top(k: str, r: dict) -> bool:
        f, n = ranks[id(r)]

        if kind == "artists":
            return fit > 0 and f <= fit and n > level if k == kind else \
                k == "tracks" and f == 0 and taste.heard(r) > 0 and taste.by(r) > 0

        return f <= fit and n >= level + (1 if k == kind else OTHER_KIND)

    better = [(k, r) for k in kinds for r in rows[k] if takes_top(k, r)]

    if better:
        kind, top = min(better, key=lambda b: (ranks[id(b[1])][0], -ranks[id(b[1])][1], b[0] != kind))
    elif kind == "artists":
        return got

    out = {k: _lifted(rows[k], ranks) for k in kinds}

    if better:          # the new top first, and beside it who made it, or what they made
        lead = top["uri"] if kind == "artists" else _lead(top)

        if kind != "artists" and lead not in [a.get("uri") for a in out["artists"]]:
            out["artists"] += _artists([{"id": 0, "name": _names(top)[0]}], [], [top]).values()

        out[kind].sort(key=lambda r: r is not top)
        out["artists"].sort(key=lambda r: r.get("uri") != lead)

        if kind == "artists":
            for k in ("tracks", "albums"):
                out[k].sort(key=lambda r: lead not in [a.get("uri") for a in r.get("artists") or []])

    return dict(got, **out, top=top["uri"])


def _lifted(rows: list[dict], ranks: dict[int, tuple[int, int]]) -> list[dict]:
    """`rows`, each moved up past those that fit no better and are by someone listened to less; another
    release of a song that is there already stays where it was."""
    out: list[dict] = []
    seen = set()

    for r in rows:
        fit, level = ranks[id(r)]
        i, k = len(out), (_key(r.get("name", "")), _lead(r))

        while k not in seen and i and ranks[id(out[i - 1])][0] >= fit and ranks[id(out[i - 1])][1] < level:
            i -= 1

        seen.add(k)
        out.insert(i, r)

    return out
