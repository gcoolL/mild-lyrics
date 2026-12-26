"""Which released song a file on this computer is (Settings ▸ Home ▸ Identify songs):
its tags or file name matched on Deezer, the length checked. Notes:
docs/notes/mild-lyrics/local_player.md."""

from __future__ import annotations

import collections
import json
import pathlib
import re
import threading
import time
import unicodedata
import urllib.parse

from PyQt6.QtCore import QObject, pyqtSignal

import stream_source as SS
from system import chores as CH

MISS_KEPT = 7 * 86400       # s a file Deezer had no match for waits before it is asked again
PICK_V = 3                  # misses kept by an older pick() are asked again; hits too when guests are named
GUEST_ASKS = 5              # same-name candidates whose credits are asked when the file names a guest
FILLER = {"feat", "ft", "featuring", "with", "x", "and", "the", "a", "vs"}
NAMED_SLACK = 15.0          # s a file may be off when its title and artist match exactly
NAMED_SLACK_SHARE = 0.08    # ...or this share of its length, if more (downloads carry intros)
WALK_GAP = 1.0              # s between background asks while the whole library is walked
SAVE_EVERY = 25             # answers between writes of the kept file during a walk
NAME_NOISE = re.compile(r"\s*(?:\[[\w-]{11}\]|[\[(](?:official[^\])]*|lyrics?[^\])]*|audio|hq|hd|4k|mv|m/v|"
                        r"visuali[sz]er|music video|video)[\])])", re.I)


def _file_name(path: str) -> str:
    """A file's stem without what downloaders add: "[dQw4w9WgXcQ]", "(Official Video)", "01 "."""
    stem = pathlib.Path(path).stem
    stem = NAME_NOISE.sub(" ", stem)
    stem = re.sub(r"^\d{1,3}[\s.\-_]+", "", stem).replace("_", " ")

    return " ".join(stem.split())


def asked_as(t: dict, clean=None) -> tuple[str, str, str]:
    """(title, artist, query): the file's own tags, else its cleaned name."""
    import local_player as LP

    path = pathlib.Path(t.get("path", ""))
    title, artist = t.get("title", ""), t.get("_id_artist") or t.get("artist", "")

    if (title, artist) != LP._from_name(path) and title and artist:
        return title, artist, f"{artist.split(',')[0].strip()} {title}"

    name = _file_name(str(path))

    if clean is not None and " - " in name:
        try:
            title, artist = clean(name, "")
        except Exception:                                    # noqa: BLE001
            pass
    elif " - " in name:
        artist, title = (x.strip() for x in name.split(" - ", 1))
    else:
        title, artist = name, ""

    return title, artist, (f"{artist} {title}" if artist else name)


def _words(s: str) -> set:
    return set(re.findall(r"\w+", unicodedata.normalize("NFKD", s or "").lower().replace("'", "")))


def guests(named: str, title: str, artist: str) -> set:
    """Words the file's name or tags carry beyond the song's own title and artist: a guest
    ("…-feat-ado") that tells same-titled singles apart."""
    left = _words(named) - _words(title) - _words(artist) - FILLER

    return {w for w in left if len(w) > 1 and not w.isdigit() and not w.startswith("remaster")}


def credited(card: dict, extra: set) -> dict:
    """The card with Deezer's other credited artists the file names put in its title as "(feat. …)"."""
    named = [c for c in card.get("credits", []) if _words(c) & extra and _words(c) - _words(card["artist"])]
    out = {k: v for k, v in card.items() if k != "credits"}

    if named and not re.search(r"\b(feat|ft|with)\b", out["title"], re.I):
        out["key_title"] = out["title"]      # the song's id stays the one it had before
        out["title"] = f"{out['title']} (feat. {' & '.join(named)})"

    return out


def pick(rows: list, title: str, artist: str, ms: float, query: str) -> dict | None:
    """The Deezer row that is this file: same title and artist (or both inside the file
    name when it has no artist), same version words, the length within slack."""
    got = ranked(rows, title, artist, ms, query)

    return credited(_card(got[0]), set()) if got else None


def ranked(rows: list, title: str, artist: str, ms: float, query: str) -> list:
    """pick()'s candidates, best first."""
    want_t, want_a, q = SS.norm(title), SS.norm(artist.split(",")[0]), f" {SS.norm(query)} "
    wanted_cut = SS.versions(title)
    found = []

    for r in rows or []:
        if not isinstance(r, dict) or not r.get("id"):
            continue

        rt = SS.norm(r.get("title_short") or r.get("title") or "")
        ra = SS.norm((r.get("artist") or {}).get("name", ""))

        if not rt or not ra:
            continue

        if want_a:
            if rt != want_t or not (want_a in ra or ra in want_a):
                continue
        elif f" {rt} " not in q or f" {ra} " not in q:
            continue

        if SS.versions(r.get("title", "")) != wanted_cut:
            continue

        gap = abs(float(r.get("duration") or 0) * 1000 - ms) if ms else 0.0
        slack = SS.DURATION_SLACK * 1000

        if want_a:                           # title and artist both matched: allow extra seconds
            slack = max(NAMED_SLACK * 1000, NAMED_SLACK_SHARE * ms, slack)

        if ms and gap > slack:
            continue

        if not ms and not want_a:            # a bare name and no length: too little to be sure of
            continue

        found.append(((gap, bool(r.get("title_version")), -int(r.get("rank") or 0)), r))

    return [r for _, r in sorted(found, key=lambda x: x[0])]


def _card(r: dict) -> dict:
    """A Deezer track row as a file's answer."""
    al = r.get("album") or {}

    return {"title": r.get("title") or "", "artist": (r.get("artist") or {}).get("name", ""),
            "album": al.get("title", ""), "art": al.get("cover_xl") or al.get("cover_big") or "",
            "ms": int(r.get("duration") or 0) * 1000, "isrc": r.get("isrc") or "",
            "deezer": str(r["id"]), "credits": [c.get("name", "") for c in r.get("contributors") or []]}


def by_isrc(t: dict) -> dict | None:
    """The file's ISRC tag asked of Deezer: that recording, if its length agrees with the
    file's to the slack an exact name gets (a wrong tag is no worse than no tag)."""
    try:
        r = SS._get(f"{SS.DZ}/track/isrc:{t['isrc']}")
    except OSError as e:
        if "no data" in str(e).lower():
            return None

        raise

    if not isinstance(r, dict) or not r.get("id") or not r.get("title"):
        return None

    ms = float(t.get("ms") or 0)
    gap = abs(float(r.get("duration") or 0) * 1000 - ms)

    if ms and gap > max(NAMED_SLACK * 1000, NAMED_SLACK_SHARE * ms):
        return None

    return _card(r)


def look(t: dict, clean=None) -> dict | None:
    """One file asked of Deezer: its card, or None. Raises when Deezer could not be asked.
    By its ISRC tag first, then by its name."""
    title, artist, q = asked_as(t, clean)
    named = f"{_file_name(t.get('path', ''))} {t.get('title', '')} {t.get('artist', '')}"

    if t.get("isrc"):
        got = by_isrc(t)

        if got:
            return credited(got, guests(named, got["title"], got["artist"]))

    if not q.strip():
        return None

    rows = SS._get(f"{SS.DZ}/search?q={urllib.parse.quote(SS.dz_query(q))}&limit=15").get("data") or []
    got = ranked(rows, title, artist, float(t.get("ms") or 0), q)

    if not got:
        return None

    extra = guests(named, got[0].get("title", ""), (got[0].get("artist") or {}).get("name", ""))
    ms = float(t.get("ms") or 0)
    gap = lambda r: abs(float(r.get("duration") or 0) * 1000 - ms) if ms else 0.0   # noqa: E731

    if not extra:                            # no guest named: of same-titled ties, the solo cut
        ties = [r for r in got[:GUEST_ASKS] if r.get("title") == got[0].get("title")
                and gap(r) - gap(got[0]) < 2000]

        if len(ties) < 2:
            return credited(_card(got[0]), set())

        cards = []

        for r in ties:
            full = SS._get(f"{SS.DZ}/track/{r['id']}")

            cards.append(_card(full if isinstance(full, dict) and full.get("id") else r))

        return credited(min(cards, key=lambda c: len(c["credits"]) or 99), set())

    # Search rows carry no guests: same-titled singles (one per featured artist) are told
    # apart by their credits, asked of Deezer for the closest few.
    best = None

    for i, r in enumerate(got[:GUEST_ASKS]):
        full = SS._get(f"{SS.DZ}/track/{r['id']}")
        card = _card(full if isinstance(full, dict) and full.get("id") else r)
        hits = len(extra & set().union(*map(_words, card["credits"] or [""])))

        if best is None or hits > best[0]:
            best = (hits, card)

        if hits == len(extra):
            break

    return credited(best[1], extra)


class Identifier(QObject):
    """Files' answers, kept on disk by path and mtime; one worker asks, played songs first."""

    found = pyqtSignal(str)          # a path whose answer landed

    def __init__(self, path: pathlib.Path, clean=None) -> None:
        super().__init__()

        self.path, self.clean = path, clean
        self.on = False
        self.made = lambda path: False   # whether Mild Lyrics saved this file itself (the home page says)
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._urgent: collections.deque = collections.deque()
        self._walk: collections.deque = collections.deque()
        self._asking: set[str] = set()
        self._thread: threading.Thread | None = None
        self._unsaved = 0

        try:
            self._kept: dict = json.loads(path.read_text(encoding="utf-8"))
        except Exception:                                    # noqa: BLE001
            self._kept = {}

    def _entry(self, t: dict) -> dict | None:
        """The kept answer for this file as it now is, or None (not asked, changed, or a stale miss)."""
        e = self._kept.get(t.get("path", ""))

        if not e or e.get("mt") != t.get("mt"):
            return None

        if t.get("isrc") and not e.get("isrc_asked"):
            return None                      # answered by name before its ISRC tag was read

        if e.get("hit") is None and (time.time() - e.get("at", 0) > MISS_KEPT
                                     or e.get("v", 1) < PICK_V):
            return None

        if e.get("hit") and e.get("v", 1) < 3 and guests(
                f"{_file_name(t.get('path', ''))} {t.get('title', '')} {t.get('artist', '')}",
                e["hit"]["title"], e["hit"]["artist"]):
            return None                      # picked before guests were asked: may be another feature

        return e

    def hit(self, t: dict) -> dict | None:
        if not self.on or t.get("stream") or not t.get("path"):
            return None

        with self._lock:
            e = self._entry(t.get("_file") or t)

        return (e or {}).get("hit")

    def pending(self, t: dict) -> bool:
        """Being asked for, with no answer yet: the player waits on it rather than switch ids."""
        if not self.on or t.get("stream") or not t.get("path"):
            return False

        with self._lock:
            return t["path"] in self._asking and self._entry(t.get("_file") or t) is None

    def overlay(self, t: dict) -> dict:
        """The row as the song it was found to be: a copy, the file's own fields under `_file`."""
        import local_player as LP

        base = t.get("_file") or t
        got = None if base.get("hand") else self.hit(base)      # its details were set by hand

        if got is None:
            return base

        out = dict(base)
        out["_file"] = base

        out.update(title=got["title"], artist=got["artist"], album=got["album"] or base.get("album", ""),
                   isrc=base.get("isrc") or got.get("isrc", ""),      # the file's own tag says which pressing
                   tid=LP._key(got.get("key_title") or got["title"], got["artist"]))
        if got.get("art") and (not base.get("tag_art") or self._wrong_set(base, got)):     # the file's own picture stays
            out["art"] = got["art"]

        out.pop("_id_artist", None)
        return out

    def _wrong_set(self, base: dict, got: dict) -> bool:
        """A download tagged with another album than the song's, so its picture is that album's too:
        High Voltage was saved with "Sextape: Hot Rock Songs" and its cover. An edition, or a single
        named after the song on either side, is no such thing."""
        import lyric_sources as LS

        a, b = LS._album_of(base.get("album", "")), LS._album_of(got.get("album", ""))

        return bool(a and b) and a != b and LS._album_of(got["title"]) not in (a, b) and self.made(base["path"])

    def want(self, t: dict, now: bool = False) -> None:
        if not self.on or t.get("stream") or not t.get("path"):
            return

        base = t.get("_file") or t

        with self._lock:
            if self._entry(base) is not None or (not now and base["path"] in self._asking):
                return

            if now:
                self._urgent.append(base)
            else:
                self._walk.append(base)

            self._asking.add(base["path"])
            self._start()
            self._wake.notify()

    def walk(self, tracks: list[dict]) -> None:
        """Every file not answered yet, in the background, one at a time."""
        for t in tracks:
            self.want(t)

    def stop_walk(self) -> None:
        with self._lock:
            for t in self._walk:
                self._asking.discard(t["path"])

            self._walk.clear()

    def _start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="local-identify", daemon=True)

            self._thread.start()

    def _next(self) -> tuple[dict, bool] | None:
        """(the file to ask, whether it is a played one), waited for; None after a minute of none."""
        while True:
            with self._lock:
                while self._urgent or self._walk:
                    urgent = bool(self._urgent)
                    t = (self._urgent or self._walk).popleft()

                    if self._entry(t) is None:              # else asked for twice: answered already
                        return t, urgent

                if not self._unsaved:
                    if not self._wake.wait(60) and not self._urgent and not self._walk:
                        self._thread = None

                        return None

                    continue

            self._save()

    def _run(self) -> None:
        while (got := self._next()) is not None:
            t, urgent = got

            try:
                hit = SS.in_lane(not urgent, look, t, self.clean)
            except Exception:                                # noqa: BLE001
                with self._lock:                             # not asked (offline, quota): asked again later
                    self._asking.discard(t["path"])

                self.found.emit(t["path"])
                time.sleep(WALK_GAP)
                continue

            with self._lock:
                self._kept[t["path"]] = {"mt": t.get("mt"), "at": time.time(), "hit": hit, "v": PICK_V,
                                         **({"isrc_asked": True} if t.get("isrc") else {})}

                self._asking.discard(t["path"])
                self._unsaved += 1

                due = self._unsaved >= SAVE_EVERY or urgent

            if due:
                self._save()

            self.found.emit(t["path"])
            if not urgent:
                time.sleep(WALK_GAP)

    def _save(self) -> None:
        """Not under _lock: every row drawn asks for its answer there. Only the worker writes."""
        self._unsaved = 0
        tmp = self.path.with_suffix(".tmp")

        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(CH.json_text(self._kept), encoding="utf-8")
            tmp.replace(self.path)
        except OSError:
            pass
