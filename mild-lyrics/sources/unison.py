"""Unison, the Better Lyrics community's database.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import re
import urllib.parse

from .asking import _WALK
from .contributors import Roster
from .lrc import parse_lrc
from .names import _guest_halves, _near, _plain_title, _same_artist, _same_song
from .ttml import parse_ttml
from .web import _json, _qs

UNISON_BASE = "https://unison.betterlyrics.org"
UNISON_SITE = UNISON_BASE
UNISON_CREDIT = "Lyrics from Unison"
UNISON_BY = " \u2022 submitted by "


def _written(text, kind: str = "") -> dict | None:
    """A provider's lyric text in whichever of the three shapes it came in.

    Unison stores TTML, LRC and plain text side by side and says which in a
    field; the field is believed, but the text is checked anyway, because a
    document filed under the wrong one is a rendering of nothing.
    """
    text = (text.decode("utf-8", "replace") if isinstance(text, bytes) else
            str(text or "")).strip()

    if not text:
        return None

    kind = (kind or "").lower()

    if kind == "ttml" or text[:1] == "<":
        return parse_ttml(text)

    if kind in ("lrc", "elrc") or re.match(r"\s*\[\d+:\d\d", text):
        return parse_lrc(text)

    return parse_lrc("", text)


def _unison_doc(rec: dict) -> dict | None:
    """One Unison record as a document, with its submitter named on it."""
    doc = _written(rec.get("lyrics"), str(rec.get("format") or ""))

    if doc is None:
        return None

    doc.update(_people_of(rec))

    vid = str(rec.get("videoId") or "").strip()

    if vid:
        doc["_unison_song"] = f"{UNISON_SITE}/song/{urllib.parse.quote(vid, safe='')}"

    return doc


def _people_of(row: dict):
    """A Unison record's submitter in a document's fields; `keyId` as a
    prefixed `_maker_id`."""
    who = (row or {}).get("submitter")
    name = (str(who.get("displayName") or who.get("name") or "").strip()
            if isinstance(who, dict) else str(who or "").strip())

    if not name:
        return {}

    out = {"_maker": name,
           "_maker_url": f"{UNISON_SITE}/u/{urllib.parse.quote(name, safe='')}"}

    if isinstance(who, dict):
        uid = str(who.get("keyId") or "").strip()

        if uid:
            out["_maker_id"] = "unison:" + uid

        face = who.get("avatarUrl")

        if isinstance(face, str) and face.strip():
            out["_maker_avatar"] = face.strip()

    return out


def from_unison(tid: str, meta: dict, local=None) -> dict | None:
    """Unison, the Better Lyrics community's database: search hits must clear a
    duration check and its vote hint; direct hits get the duration check."""
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title:
        return None

    want = float(meta.get("length") or 0)
    rule = getattr(_WALK, "people", None) or Roster()
    q = _qs(song=title, artist=artist)
    got = _json(f"{UNISON_BASE}/lyrics?{q}")
    rec = (got or {}).get("data") if isinstance(got, dict) else None

    if isinstance(rec, list):
        rec = rec[0] if rec else None

    if (isinstance(rec, dict) and rec.get("lyrics")
            and _near(rec.get("duration"), want)
            and not rule.blocks(_people_of(rec))
            and _same_artist(str(rec.get("artist") or ""), artist)[1]):
        return _unison_doc(rec)

    if not artist:
        return None

    rows = []
    seen = set()

    for ask in (title, _plain_title(title)):
        if ask in seen:
            continue

        seen.add(ask)

        got = _json(f"{UNISON_BASE}/lyrics/search?q="
                    f"{urllib.parse.quote(f'{ask} {artist}')}")
        found = (got or {}).get("data") if isinstance(got, dict) else None

        rows += found if isinstance(found, list) else []

    rank = {"high": 2, "medium": 1, "low": 0}
    best = None
    done = set()

    for row in rows:
        if not isinstance(row, dict) or not row.get("id"):
            continue

        if row["id"] in done:
            continue

        done.add(row["id"])

        lead, any_of = _same_artist(str(row.get("artist") or ""), artist)

        if not (_same_song(row.get("song") or "", title)
                and _near(row.get("duration"), want) and any_of):
            continue

        who = _people_of(row)

        if rule.blocks(who):
            continue

        try:
            said = float(row.get("duration") or 0)
        except (TypeError, ValueError):
            said = 0.0

        extra, missing = _guest_halves(row.get("song") or "", str(row.get("artist") or ""),
                                       title, artist)
        score = (1 if rule.likes(who) else 0,
                 1 if lead else 0,
                 0 if extra else 1,
                 1 if (said and want) else 0,
                 -abs(said - want) if (said and want) else 0.0,
                 0 if missing else 1,
                 rank.get(str(row.get("confidence") or "").lower(), 0),
                 float(row.get("matchScore") or 0), int(row.get("voteCount") or 0))

        if best is None or score > best[0]:
            best = (score, row["id"])

    if best is None:
        return None

    got = _json(f"{UNISON_BASE}/lyrics/{urllib.parse.quote(str(best[1]))}")
    rec = (got or {}).get("data") if isinstance(got, dict) else None

    return _unison_doc(rec) if isinstance(rec, dict) else None


from_unison.credits_people = True
