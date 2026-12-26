"""LRCLIB: its records, its LRC, and its word syncs (Lyricsfile 1.0).
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import json
import re

import lyric_doc as SL
from . import ranking
from .judging import _instrumental, _items, quality
from .lrc import _stamped_items, parse_lrc
from .names import _same_cut
from .web import _get, _qs

LRCLIB_BASE = "https://lrclib.net"
LYRICSFILE_MAX = 1 << 20          # bytes; LRCLIB's run to a few tens of KB
LYRICSFILE_LAST_WORD = 2.0        # s: a line's last word with no end anywhere to borrow


def _yaml_loader():
    """PyYAML's safe loader, refusing duplicate keys and aliases (Lyricsfile 1.0
    §1, §10); None when PyYAML is not installed (mild-setup's "yaml" row)."""
    try:
        import yaml
    except Exception:
        return None

    if getattr(_yaml_loader, "cls", None):
        return _yaml_loader.cls

    class Strict(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if self.check_event(yaml.events.AliasEvent):
                raise yaml.YAMLError("aliases are not read")

            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            seen = set()

            for k, _v in node.value:
                key = self.construct_object(k, deep=True)

                if key in seen:
                    raise yaml.YAMLError(f"duplicate key {key!r}")

                seen.add(key)

            return super().construct_mapping(node, deep)

    # YAML 1.2's plain words, as LRCLIB writes them: `text: no`, `on` and `yes` are words of a song,
    # and PyYAML's own 1.1 read them as true and false, so they were left out of the line.
    Strict.yaml_implicit_resolvers = {}

    for tag, rx, first in (("null", r"~|null|Null|NULL|", ["~", "n", "N", ""]),
                           ("bool", r"true|True|TRUE|false|False|FALSE", list("tTfF")),
                           ("int", r"[-+]?(?:0|[1-9][0-9]*)", list("-+0123456789")),
                           ("float", r"[-+]?(?:\.[0-9]+|[0-9]+(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?", list("-+.0123456789"))):
        Strict.add_implicit_resolver("tag:yaml.org,2002:" + tag, re.compile(rf"^(?:{rx})$"), first)

    _yaml_loader.cls = Strict

    return Strict


def parse_lyricsfile(text: str) -> dict | None:
    """A Lyricsfile 1.0 (LRCLIB's `lyricsfile`) -> a Syllable document from its
    words, None when it is not 1.0, holds no timed words, or cannot be read.
    Words carry only starts as a rule: each ends where the next begins, the last
    at the line's end. Lines without words come in line-timed."""
    loader = _yaml_loader()

    if loader is None or not isinstance(text, str) or not text.strip() \
            or len(text.encode("utf-8", "replace")) > LYRICSFILE_MAX:
        return None

    import yaml

    try:
        y = yaml.load(text, Loader=loader)              # noqa: S506 (a safe loader)
    except Exception:
        return None

    if not isinstance(y, dict) or y.get("version") != "1.0":
        return None

    if ((y.get("metadata") or {}) if isinstance(y.get("metadata"), dict) else {}).get(
            "instrumental") is True:
        return None

    ms = lambda v: v / 1000.0 if isinstance(v, int) and not isinstance(v, bool) and v >= 0 \
        else None                                                       # noqa: E731
    lines = []

    for ln in y.get("lines") or []:
        if not isinstance(ln, dict) or not isinstance(ln.get("text"), str):
            continue

        start = ms(ln.get("start_ms"))

        if start is None:
            continue

        end = ms(ln.get("end_ms"))
        words = []

        for w in ln.get("words") or []:
            if isinstance(w, dict) and isinstance(w.get("text"), str) and w["text"]:
                s = ms(w.get("start_ms"))

                if s is not None:
                    words.append((w["text"], s, ms(w.get("end_ms"))))

        lines.append((start, end if end is not None and end >= start else None,
                      ln["text"], words))

    lines.sort(key=lambda r: r[0])

    rows, plain = [], []

    for i, (start, end, body, words) in enumerate(lines):
        nxt = next((lines[j][0] for j in range(i + 1, len(lines)) if lines[j][0] > start), None)

        if not words:
            if body.strip():
                plain.append({"Text": body.strip(), "StartTime": start,
                              "EndTime": end if end is not None else
                              (min(nxt, start + 10.0) if nxt is not None else start + 6.0)})

            continue

        timed = []

        for k, (word, s, e) in enumerate(words):
            if e is None or e < s:
                later = [t for _w, t, _e in words[k + 1:] if t > s]

                if later:
                    e = min(later)
                elif end is not None and end > s:
                    e = end
                else:
                    e = min(nxt, s + LYRICSFILE_LAST_WORD) if nxt is not None and nxt > s \
                        else s + LYRICSFILE_LAST_WORD

            timed.append((word, s, e))

        rows.append((start, end if end is not None else max(e for _w, _s, e in timed), timed))

    items, _wrote = _stamped_items(rows, lambda _b: False)

    if not items:
        return None

    items = sorted(items + plain, key=lambda it: it["StartTime"])

    if _instrumental(items):
        return None

    return {"Type": "Syllable", "Content": items,
            "HasTransliterations": any(SL.SCRIPTED.search(i.get("Text") or "") for i in items)}


def _lrclib_words_wanted() -> bool:
    """Whether LRCLIB's word syncs are wanted: Settings ▸ Sources ▸ Syncs has
    "LRCLIB · word-by-word" on (always so on the simple list) and PyYAML is here."""
    return "lrclib@w" not in ranking.SYNC_OFF and _yaml_loader() is not None


def from_lrclib(tid: str, meta: dict, local=None) -> dict | None:
    """LRCLIB by exact record (/api/get) where it has one, by search otherwise,
    search hits checked against ALT_CUT. Its word sync (the record's Lyricsfile)
    when that is wanted (_lrclib_words_wanted), its LRC otherwise.

    Where LRCLIB holds several records for a song, /api/get answers with the one
    LRCLIB itself matches; a search prefers synced, then (when wanted) worded
    records, then the nearest length. Nothing ranks one worded record above
    another: LRCLIB gives nothing to tell them apart by."""
    words = _lrclib_words_wanted()
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title or not artist:
        return None

    dur = float(meta.get("length") or 0)
    got = None

    if dur > 0:
        q = _qs(track_name=title, artist_name=artist,
                album_name=meta.get("album"), duration=int(round(dur)))
        got = _get(f"{LRCLIB_BASE}/api/get?{q}", "application/json")

    if not got:
        q = _qs(track_name=title, artist_name=artist)
        blob = _get(f"{LRCLIB_BASE}/api/search?{q}", "application/json")

        try:
            hits = json.loads(blob) if blob else []
        except Exception:
            hits = []

        hits = [h for h in hits if isinstance(h, dict) and not h.get("instrumental")
                and _same_cut(h.get("trackName") or "", title)]

        if dur > 0:
            hits = [h for h in hits if abs(float(h.get("duration") or 0) - dur) <= 4.0]

        hits.sort(key=lambda h: (not h.get("syncedLyrics"),
                                 words and not (h.get("hasWordSync") and h.get("lyricsfile")),
                                 abs(float(h.get("duration") or 0) - dur)))
        if not hits:
            return None

        rec = hits[0]
    else:
        try:
            rec = json.loads(got)
        except Exception:
            return None

    if not isinstance(rec, dict) or rec.get("instrumental"):
        return None

    if words and rec.get("lyricsfile"):
        doc = parse_lyricsfile(rec["lyricsfile"])

        if doc and quality(doc) == "syllable":
            return doc

    doc = parse_lrc(rec.get("syncedLyrics") or "", rec.get("plainLyrics") or "")

    if not doc or _instrumental(_items(doc)):
        return None

    return doc
