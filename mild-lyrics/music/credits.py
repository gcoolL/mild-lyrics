"""Who wrote and produced a song, and what else they wrote: Apple Music's credits, else
MusicBrainz (asked at most once a second); answers kept. Notes: docs/notes/mild-lyrics/music/credits.md."""

from __future__ import annotations

import json
import pathlib
import threading
import time
import urllib.parse

from sources.contributors import no_writer, writers_of

GROUPS = [("Written by", ("writer", "composer", "lyricist")),
          ("Produced by", ("producer",)),
          ("Mixed and engineered by", ("mix", "engineer", "recording", "mastering"))]
KEEP = 30 * 86400.0         # an answer is good for a month
KEEP_NONE = 3 * 86400.0     # "nothing known" is asked again sooner: credits get added
SCORE = 90                  # MusicBrainz's own match score a search hit needs
LENGTH_SLACK = 4.0          # seconds a recording may differ from the song and still be it
TRIES = 2                   # recordings looked up for one song: a video upload often has no credits
WORKS = 100                 # a person's works asked for


def _q(s: str) -> str:
    return s.replace("\\", " ").replace('"', " ").strip()


def from_doc(doc: dict | None) -> dict | None:
    """The writers a lyric file names, as an answer without ids."""
    names = []

    for w in writers_of(doc):
        w = " ".join(w.split())

        if w.lower() not in {n.lower() for n in names}:
            names.append(w)

    if not names:
        return None

    return {"groups": [["Written by", [{"name": n, "id": ""} for n in names]]], "from": "the lyrics"}


def named(got: dict | None) -> dict | None:
    """An answer without the placeholders for nobody ("UNKNOWN WRITER"): answers kept before had them.
    None where nobody else is credited."""
    groups = (got or {}).get("groups") or []

    if not any(no_writer(a.get("name")) for _label, people in groups for a in people):
        return got

    left = [[label, [a for a in people if not no_writer(a.get("name"))]] for label, people in groups]
    left = [g for g in left if g[1]]

    return {**got, "groups": left} if left else None


def parse(rec: dict) -> list:
    """[[label, [{"name", "id"}]]] from a recording looked up with its work and artist relations."""
    found: dict[str, list] = {label: [] for label, _t in GROUPS}

    def add(kind: str, artist: dict) -> None:
        for label, kinds in GROUPS:
            if kind in kinds and artist.get("name") and artist.get("id"):
                if artist["id"] not in {a["id"] for a in found[label]}:
                    found[label].append({"name": artist["name"], "id": artist["id"]})

    for rel in rec.get("relations") or []:
        if rel.get("artist"):
            add(rel.get("type", ""), rel["artist"])

        for wr in (rel.get("work") or {}).get("relations") or []:
            if wr.get("artist"):
                add(wr.get("type", ""), wr["artist"])

    return [[label, found[label]] for label, _t in GROUPS if found[label]]


def order(recs: list, isrc: str = "", length: float = 0.0) -> list[str]:
    """Recording ids worth looking up, the likeliest to carry credits first: the song's own
    ISRC, then its length, never a video or a poor match."""
    isrc = (isrc or "").upper()
    out = []

    for n, r in enumerate(recs or []):
        if int(r.get("score") or 0) < SCORE or r.get("video"):
            continue

        secs = (r.get("length") or 0) / 1000.0

        if length and secs and abs(secs - length) > LENGTH_SLACK and isrc not in (r.get("isrcs") or []):
            continue

        out.append(((0 if isrc and isrc in (r.get("isrcs") or []) else 1,
                     0 if length and secs else 1, n), r["id"]))

    return [rid for _k, rid in sorted(out)]


def lookup(title: str, artist: str, isrc: str = "", length: float = 0.0, mb=None) -> dict | None:
    """A song's credits from MusicBrainz, or None when it knows none. Raises on a failed ask."""
    if mb is None:
        import stream_source as SS

        mb = SS._mb

    recs = []

    if isrc:
        recs = mb(f"recording?query={urllib.parse.quote('isrc:' + _q(isrc))}&limit=5&fmt=json").get("recordings") or []

    if not recs and title:
        q = f'recording:"{_q(title)}"' + (f' AND artist:"{_q(artist)}"' if artist else "")
        recs = mb(f"recording?query={urllib.parse.quote(q)}&limit=8&fmt=json").get("recordings") or []

    best = None

    for rid in order(recs, isrc, length)[:TRIES]:
        groups = parse(mb(f"recording/{rid}?inc=artist-rels+work-rels+work-level-rels&fmt=json"))

        if groups and (best is None or len(groups) > len(best["groups"])):
            best = {"groups": groups, "from": "MusicBrainz", "mbid": rid}

        if best is not None and len(best["groups"]) >= 2:
            break

    return best


# Apple's role categories (credits endpoint) into the card's groups; roleNames sort the
# production-and-engineering one into producers and the rest.
APPLE_KINDS = {"composer-and-lyrics": "Written by", "performer": "Performed by"}
APPLE_ORDER = ["Written by", "Produced by", "Performed by", "Mixed and engineered by"]


def apple_parse(got: dict) -> list:
    """[[label, [{"name", "id": "", "role"}]]] from Apple's songs/{id}/credits answer."""
    found: dict[str, list] = {label: [] for label in APPLE_ORDER}

    for cat in (got or {}).get("data") or []:
        kind = str((cat.get("attributes") or {}).get("kind") or "")
        people = ((cat.get("relationships") or {}).get("credit-artists") or {}).get("data") or []

        for a in people:
            at = a.get("attributes") or {}
            name = " ".join(str(at.get("name") or "").split())
            roles = [str(r) for r in at.get("roleNames") or [] if r]

            if no_writer(name):
                continue

            if kind in APPLE_KINDS:
                label = APPLE_KINDS[kind]
            elif kind == "production-and-engineering":
                label = "Produced by" if any("producer" in r.lower() for r in roles) else "Mixed and engineered by"
            else:
                continue

            if name.lower() not in {x["name"].lower() for x in found[label]}:
                found[label].append({"name": name, "id": "", "role": ", ".join(roles[:3])})

    return [[label, found[label]] for label in APPLE_ORDER if found[label]]


def apple(title: str, artist: str, isrc: str = "", length: float = 0.0, amp=None, search=None) -> dict | None:
    """A song's credits from Apple Music's catalogue, or None: the song by its ISRC, else by a
    search; either way by this artist and near this length (Apple files covers under ISRCs)."""
    import lyric_sources as LS

    if amp is None:
        amp = lambda path: LS._amp(LS._apple_token(), path)     # noqa: E731

    if search is None:
        search = lambda term: LS._apple_search(LS._apple_token(), term, "")    # noqa: E731

    def ours(at: dict) -> bool:
        return (LS._same_artist(at.get("artistName") or "", artist)[1]
                and LS._near(float(at.get("durationInMillis") or 0) / 1000.0, length))

    ids = []

    if isrc:
        got = amp(f"songs?filter[isrc]={urllib.parse.quote(isrc.upper())}") or {}
        ids = [r["id"] for r in got.get("data") or [] if isinstance(r, dict) and r.get("id")
               and ours(r.get("attributes") or {})]

    if not ids and title:
        ids = [str((at.get("playParams") or {}).get("id") or "") for at in search(f"{artist} {title}".strip())
               if LS._same_song(at.get("name") or "", title) and ours(at)]
        ids = [i for i in ids if i.isdigit()]

    for sid in ids[:1]:
        groups = apple_parse(amp(f"songs/{sid}/credits?l=en-US") or {})

        if groups:
            return {"groups": groups, "from": "Apple Music"}

    return None


def best(title: str, artist: str, isrc: str = "", length: float = 0.0, apple_=None, mb_=None) -> dict | None:
    """Apple Music's credits (roles named, producers there far more often), else MusicBrainz's."""
    try:
        got = (apple_ or apple)(title, artist, isrc, length)
    except Exception:                                   # noqa: BLE001  MusicBrainz still answers
        got = None

    return got or (mb_ or lookup)(title, artist, isrc, length)


def person(name: str, mbid: str = "", mb=None) -> dict | None:
    """{"name", "id", "songs": [{"name", "with", "sub"}]}: the works a person wrote, each with
    its other writers; `sub` is the likeliest performer among them, for playing it by name."""
    if mb is None:
        import stream_source as SS

        mb = SS._mb

    if not mbid:
        got = mb(f"artist?query={urllib.parse.quote(chr(34) + _q(name) + chr(34))}&limit=3&fmt=json").get("artists") or []
        hit = next((a for a in got if int(a.get("score") or 0) >= 95
                    and a.get("name", "").lower() == name.lower()), None)

        if hit is None:
            return None

        mbid, name = hit["id"], hit.get("name") or name

    works = mb(f"work?query=arid:{mbid}&limit={WORKS}&fmt=json").get("works") or []
    songs, seen = [], set()

    for w in works:
        title = " ".join(str(w.get("title") or "").split())

        if not title or title.lower() in seen:
            continue

        seen.add(title.lower())

        others = []

        for rel in w.get("relations") or []:
            a = rel.get("artist") or {}

            if a.get("name") and a.get("id") != mbid and a["name"] not in others:
                others.append(a["name"])

        songs.append({"name": title, "with": others, "sub": others[0] if others else name,
                      "n": sum(1 for rel in w.get("relations") or [] if "recording" in rel)})

    songs.sort(key=lambda s: -s["n"])          # the most recorded first: the ones people know
    return {"name": name, "id": mbid, "songs": songs}


class Kept:
    """Answers on disk: {key: {"at", "got"}}; written whole, after it is built."""

    def __init__(self, path: pathlib.Path | None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._data: dict | None = None

    def _load(self) -> dict:
        if self._data is None:
            try:
                d = json.loads(self.path.read_text(encoding="utf-8")) if self.path else {}
                self._data = d if isinstance(d, dict) else {}
            except (OSError, ValueError):
                self._data = {}

        return self._data

    def get(self, key: str, now: float | None = None):
        """(known, answer): known is False when it was never asked or the answer has aged out."""
        now = time.time() if now is None else now

        with self._lock:
            row = self._load().get(key)

        if not isinstance(row, dict):
            return False, None

        age = now - float(row.get("at") or 0)

        if age > (KEEP if row.get("got") else KEEP_NONE):
            return False, None

        return True, row.get("got")

    def put(self, key: str, got, now: float | None = None) -> None:
        with self._lock:
            d = self._load()
            d[key] = {"at": time.time() if now is None else now, "got": got}

            if len(d) > 4000:                   # the oldest half goes
                for k in sorted(d, key=lambda k: d[k].get("at") or 0)[:2000]:
                    d.pop(k, None)

            if self.path is None:
                return

            try:
                text = json.dumps(d, ensure_ascii=False)

                self.path.parent.mkdir(parents=True, exist_ok=True)

                tmp = self.path.with_suffix(".tmp")

                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass


def song_key(title: str, artist: str, isrc: str = "") -> str:
    return "s2|" + (isrc.upper() if isrc else f"{title.lower()}|{artist.lower()}")
