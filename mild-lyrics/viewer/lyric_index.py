"""LyricIndex: the songs whose lyrics are on this machine, searched by their words."""

from __future__ import annotations

import json
import re
import time

import lyric_sources as LS
from system import chores as CH
from words import genius_roman as GR
from .config import INDEX

HAVE_IT = 0.25          # what a song held here is worth over one that has to be fetched


def score_local(query: str, hit: dict) -> float:
    """A cached hit on the same scale as a Genius one, so the two can be put
    in one order. Without this the cached hits simply came first, and a search
    for "in the end" answered with three songs that mention the words before
    the song called In the End."""
    score, _ = GR.score_song(query, hit.get("title") or "", hit.get("artist") or "",
                             hit.get("line") if hit.get("why") == "line" else "")

    return score + HAVE_IT


class LyricIndex:
    """Every held song's lines, searchable by any phrase: the songs fetched
    from Spicy Lyrics here."""

    V = 2               # 2: each song carries "at", when Spicy's copy was fetched
    SEP = "\x1e"

    def __init__(self) -> None:
        self.songs: list[dict] = []
        self.stale = False
        self.by_id: dict[str, dict] = {}
        self.built = 0.0
        self.dirty = False
        self._blobs: dict[str, tuple] = {}      # id -> _blob
        self._keyed: dict[str, tuple] = {}      # id -> _words
        self._answers: dict[tuple, list] = {}   # the last few searches, for _answers_for
        self._answers_for: tuple = (None, 0, 0.0)

    def _blob(self, s: dict) -> tuple:
        """One song's text as `search` reads it: (lines, title, artist, "title
        artist" lowered, lines lowered and joined by SEP), or None; rebuilt
        only on change."""
        lines = s["lines"]
        title, artist = s.get("title", ""), s.get("artist", "")
        got = self._blobs.get(s["id"])

        if got is None or got[0] is not lines or got[1] != title or got[2] != artist:
            joined = self.SEP.join(lines)
            whole = (joined.lower()
                     if joined.count(self.SEP) == max(0, len(lines) - 1) else None)
            got = (lines, title, artist, (title + " " + artist).lower(), whole)
            self._blobs[s["id"]] = got

        return got

    def load(self) -> bool:
        try:
            kept = json.loads(INDEX.read_bytes())
            self.songs = kept["songs"]
            self.built = kept.get("built", 0.0)
            self.stale = int(kept.get("v", 1)) < self.V

            self.prune()

            self.by_id = {s["id"]: s for s in self.songs}

            return bool(self.songs)
        except Exception:
            return False

    def prune(self) -> bool:
        """Drop the songs whose Spicy copy is older than the terms let anything
        from it be kept (LS.SPICY_MAX_AGE); written at once. Whether any went."""
        now = time.time()
        kept = [s for s in self.songs
                if now - float(s.get("at") or 0) <= LS.SPICY_MAX_AGE]

        if len(kept) == len(self.songs):
            return False

        self.songs = kept
        self.by_id = {s["id"]: s for s in self.songs}

        self.save()
        return True

    def save(self) -> None:
        """Written on the chores' thread, as it is when its turn comes: the window's stood still
        while megabytes were encoded."""
        self.dirty = False

        CH.soon(self._write)

    def _write(self) -> None:
        new = INDEX.with_suffix(".json.new")

        try:
            text = (f'{{"built": {json.dumps(self.built)}, "v": {self.V}, '
                    f'"songs": {CH.json_text(self.songs)}}}')

            INDEX.parent.mkdir(parents=True, exist_ok=True)
            new.write_text(text, encoding="utf-8")
            new.replace(INDEX)
        except Exception:                                   # noqa: BLE001
            self.dirty = True                               # tried again as the window closes

    def note_title(self, tid: str, title: str, artist: str) -> None:
        """Whatever plays teaches the index its own name, for free. Flagged
        dirty rather than written: save() is 5MB, for one name a song."""
        if not tid or not title:
            return

        s = self.by_id.get(tid)

        if s is not None and (s.get("title") != title or s.get("artist") != artist):
            s["title"], s["artist"] = title, artist
            self.dirty = True

            self._answers.clear()

    WORD_GAP = 3        # words a remembered line may skip between two it has
    WORD_MISS = 4       # one typed word may be wrong or missing per this many

    def _words(self, s: dict, keys: dict) -> tuple:
        """One song's (lines, its words as GR.key: a space round each, a newline between lines);
        rebuilt only on change. Kept as text: a list of them was ten times the memory. `keys`
        remembers GR.key from song to song."""
        got = self._keyed.get(s["id"])

        if got is None or got[0] is not s["lines"]:
            lines = []

            for text in s["lines"]:
                found = re.findall(r"[\w']+", text)

                for word in found:
                    if word not in keys:
                        keys[word] = GR.key(word)

                lines.append(" " + " ".join(filter(None, map(keys.__getitem__, found))) + " ")

            got = self._keyed[s["id"]] = (s["lines"], "\n".join(lines))

        return got

    def _word_hits(self, query: str, current: str | None, have: set, want: int) -> list[dict]:
        """Lines holding the words typed in order, a few skipped or wrong: "i tried so hard got
        so far" finds "I tried so hard and got so far", which the exact pass misses."""
        typed = [k for k in (GR.key(w) for w in re.findall(r"[\w']+", query)) if k]

        if len(typed) < 3:
            return []

        miss = len(typed) // self.WORD_MISS
        spaced = [f" {w} " for w in sorted(set(typed), key=len, reverse=True)]     # rare ones first
        keys: dict = {}
        out = []

        for s in self.songs:
            if s["id"] in have:
                continue

            lines, text = self._words(s, keys)

            absent = 0

            for w in spaced:
                if w not in text:
                    absent += 1

                    if absent > miss:
                        break

            if absent > miss:
                continue                                     # too few of the words anywhere in it

            best = self._best_run(typed, miss, text)

            if best is None:
                continue

            missed, first, last = best

            out.append((missed, {
                "id": s["id"], "line": " / ".join(lines[first:last + 1][:2]), "idx": first,
                "title": s.get("title", ""), "artist": s.get("artist", ""),
                "next": lines[last + 1] if last + 1 < len(lines) else "",
                "here": s["id"] == current, "why": "line"}))

        out.sort(key=lambda hit: hit[0])                     # fewest words missed first

        return [hit for _missed, hit in out[:want]]

    def _best_run(self, typed: list, miss: int, text: str) -> tuple | None:
        """(words missed, first line, last line) of the run in a song's _words `text` that misses
        the fewest of the words typed, `miss` at most; the first of equals. None: no such run."""
        words, line_of = [], []

        for i, line in enumerate(text.split("\n")):
            found = line.split()

            words += found
            line_of += [i] * len(found)

        # A run may begin at any of the first few words typed: those before it are missed.
        begins = {typed[j]: j for j in range(miss, -1, -1)}
        best = None

        for start, word in enumerate(words):
            missed = begins.get(word)

            if missed is None:
                continue

            at, last = start + 1, start

            for want in typed[missed + 1:]:
                near = words[at:at + self.WORD_GAP + 1]

                if want in near:
                    last = at + near.index(want)
                    at = last + 1

                    continue

                missed += 1

                if missed > miss:
                    break

            if missed <= miss and (best is None or missed < best[0]):
                best = (missed, line_of[start], line_of[last])

                if not missed:
                    break

        return best

    def search(self, query: str, current: str | None, limit: int = 40) -> list[dict]:
        """The held songs answering `query`; the last few answers remembered, as the search page
        asks on every paint."""
        songs, *rest = self._answers_for

        if songs is not self.songs or rest != [len(self.songs), self.built]:
            self._answers_for = (self.songs, len(self.songs), self.built)
            held = {s["id"] for s in self.songs}

            self._answers.clear()

            for kept in (self._blobs, self._keyed):
                for gone in kept.keys() - held:
                    del kept[gone]

        asked = (query, current, limit)

        if asked not in self._answers:
            if len(self._answers) > 16:
                self._answers.clear()

            self._answers[asked] = self._search(query, current, limit)

        return [dict(hit) for hit in self._answers[asked]]

    def _search(self, query: str, current: str | None, limit: int = 40) -> list[dict]:
        q = query.strip().lower()

        if len(q) < 2:
            return []

        hits = []
        whole = self.SEP not in q

        for s in self.songs:
            _lines, _t, _a, name, blob = self._blob(s)

            if q in name:
                hits.append({"id": s["id"], "line": (s["lines"] or [""])[0], "idx": 0,
                             "title": s.get("title", ""), "artist": s.get("artist", ""),
                             "next": "", "here": s["id"] == current, "why": "name"})
                continue

            if whole and blob is not None:
                at = blob.find(q)
                found = blob.count(self.SEP, 0, at) if at >= 0 else -1
            else:
                found = next((i for i, text in enumerate(s["lines"])
                              if q in text.lower()), -1)

            if found >= 0:
                text = s["lines"][found]

                hits.append({"id": s["id"], "line": text, "idx": found,
                             "title": s.get("title", ""), "artist": s.get("artist", ""),
                             "next": s["lines"][found + 1] if found + 1 < len(s["lines"]) else "",
                             "here": s["id"] == current, "why": "line"})

            if len(hits) >= limit * 3:
                break

        if len(hits) < limit:
            hits += self._word_hits(query, current, {h["id"] for h in hits}, limit - len(hits))

        for h in hits:
            h["score"] = score_local(query, h)

        hits.sort(key=lambda h: (not h["here"], -h["score"]))
        return hits[:limit]
