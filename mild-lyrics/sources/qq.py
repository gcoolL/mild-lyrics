"""QQ Music: two searches that rest when they fail, and the download."""

from __future__ import annotations

import json
import re
import time
import urllib.parse

import lyric_doc as SL

from .asking import _WALK, _blamed, _under, _walking
from .furniture import NE_CREDIT, _furniture, _qq_head
from .judging import _instrumental
from .lrc import QRC_STAMP, _stamped_items, _stamped_rows, parse_lrc
from .names import _hit_marks
from .native import _asked_once, _secs
from .qrc import _qrc
from .ttml import _destamp
from .web import _get, _json

QQ_SEARCH = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
QQ_SEARCH_NOW = "https://u.y.qq.com/cgi-bin/musicu.fcg"     # the search QQ's own player uses
QQ_DOWN = "https://c.y.qq.com/qqmusic/fcgi-bin/lyric_download.fcg"
QQ_TRIES = 3
QRC_CDATA = re.compile(r"<(contentroma|content)\b[^>]*>\s*<!\[CDATA\[(.*?)\]\]>", re.S)
QRC_BODY = re.compile(r'LyricContent="(.*)"\s*/>', re.S)
QRC_TAIL = re.compile(r"^~+\s*end\s*~+$", re.I)
QQ_CREDIT = re.compile(
    r"^.{0,40}\bby\s*[:：]"
    r"|^.{0,30}\b(?:title|writer|publisher|lyrics?|composer|arranger|producer"
    r"|vocals?|programming|engineer|mix|master)\s*[:：]", re.I)


def _qrc_parts(raw) -> dict:
    """The lyric and the romanisation out of one download response."""
    text = raw.decode("utf-8", "replace") if raw else ""
    out = {}

    for tag, blob in QRC_CDATA.findall(text):
        got = _qrc(blob)

        if not got:
            continue

        body = QRC_BODY.search(got)
        out[tag] = body.group(1) if body else got

    return out


def _qrc_items(text: str):
    """QRC -> timed items and whoever its credit lines named (word before
    stamp, times from the song)."""
    return _stamped_items(
        _stamped_rows(text, QRC_STAMP, before=True),
        lambda body: bool(QRC_TAIL.match(body) or NE_CREDIT.match(body)
                          or QQ_CREDIT.match(body)))


# Seconds a QQ search that failed is left alone, by URL: the old one took 6s to say
# HTTP 500, on every song (2026-12-21 notes).
QQ_REST = {QQ_SEARCH: 600.0, QQ_SEARCH_NOW: 120.0}
_qq_rests: dict[str, tuple[float, str]] = {}      # URL -> (until, why)


def _qq_ask(url: str, tail: str = "", body: bytes | None = None) -> tuple:
    """(answer, "") from one of QQ's searches, or (None, why) where it failed or still
    rests from failing; why is "" too where the walk was dropped."""
    until, why = _qq_rests.get(url, (0.0, ""))

    if time.monotonic() < until:
        return None, why

    mine: dict = {}
    got = _under(getattr(_WALK, "alive", None), lambda: _json(url + tail, body=body),
                 faults=mine, who="qq")
    said = got.get("req") if body and isinstance(got, dict) else got

    if isinstance(said, dict) and not said.get("code"):
        _qq_rests.pop(url, None)
        return said, ""

    why = mine.get("qq") or (f"search answered code {said['code']}" if isinstance(said, dict) else "")

    if not why and _walking():
        why = "search answered nothing readable"

    if why:
        _qq_rests[url] = (time.monotonic() + QQ_REST[url], why)

    return None, why


def _qq_rows(title: str, artist: str) -> list[dict]:
    """QQ's search answer as the older anonymous search's rows (songid, songname, singer,
    interval). Where that search fails, the one QQ's own player uses now is asked instead;
    each rests after a failure (_qq_ask), and the source is only blamed when both fail."""
    q = f"{title} {artist}".strip()
    got, why = _qq_ask(QQ_SEARCH, f"?format=json&p=1&n=10&w={urllib.parse.quote(q)}"
                                  "&cr=1&t=0&aggr=1&lossless=0&flag_qc=0")

    if got is not None:
        return ((got.get("data") or {}).get("song") or {}).get("list") or []

    ask = {"comm": {"ct": 19, "cv": 1859, "uin": "0"},
           "req": {"module": "music.search.SearchCgiService", "method": "DoSearchForQQMusicDesktop",
                   "param": {"query": q, "search_type": 0, "num_per_page": 10, "page_num": 1,
                             "grp": 1}}}
    req, also = _qq_ask(QQ_SEARCH_NOW, body=json.dumps(ask).encode("utf-8"))

    if req is None:
        if why or also:
            _blamed(why or also)

        return []

    rows = (((req.get("data") or {}).get("body") or {}).get("song") or {}).get("list") or []

    return [{"songid": r.get("id"), "songname": r.get("name"), "singer": r.get("singer"),
             "interval": r.get("interval")} for r in rows if isinstance(r, dict)]


def _qq_hits(title: str, artist: str, want: float) -> list[tuple]:
    """(id, QQ's own name and byline) for its likeliest copies (_qq_rows), checked on
    title, byline and length."""
    rows = _qq_rows(title, artist)
    out = []

    for row in rows:
        if not isinstance(row, dict) or not row.get("songid"):
            continue

        dur = _secs(row.get("interval"))
        name = str(row.get("songname") or "")
        singer = "/".join(str(s.get("name") or "") for s in (row.get("singer") or [])
                          if isinstance(s, dict))
        marks = _hit_marks(name, singer, dur, title, artist, want)

        if marks is None:
            continue

        out.append((*marks, int(row["songid"]), name, singer))

    out.sort()

    return [(sid, name, singer) for *_rank, sid, name, singer in out]


def _qq_plain(text: str, name: str, artist: str) -> dict | None:
    """QQ's untimed copy (the words with no QRC stamps) as a Static document;
    a line-timed one is not taken."""
    doc = parse_lrc(text, text) if (text or "").strip() else None

    if not doc or doc.get("Type") != "Static":
        return None

    doc["Lines"] = _furniture(_qq_head(doc["Lines"], name, artist), name, artist)

    if not doc["Lines"] or _instrumental(doc["Lines"]):
        return None

    return doc


def _qq_doc(parts: dict, name: str, artist: str) -> dict | None:
    """One download response's payloads as a lyrics document."""
    items, wrote = _qrc_items(parts.get("content") or "")

    if not items:
        return _qq_plain(parts.get("content") or "", name, artist)

    items = _furniture(_qq_head(items, name, artist, wrote), name, artist)

    if not items or _instrumental(items):
        return None

    roma, _ = _qrc_items(parts.get("contentroma") or "")
    said = {round(float(it.get("StartTime") or 0), 3): SL.line_text(it) or ""
            for it in roma}

    for it in items:
        got = said.get(round(float(it.get("StartTime") or 0), 3), "").strip()

        if got:
            it["TransliteratedText"] = got

    doc = {"Type": "Syllable", "Content": _destamp(items),
           "HasTransliterations": False}

    if wrote:
        doc["SongWriters"] = wrote

    return doc


def from_qq(tid: str, meta: dict, local=None) -> dict | None:
    """QQ Music's own document, lines and timings, asked of QQ alone (see _qq)."""
    return _asked_once("qq", _qq, tid, meta)


def _qq(tid: str, meta: dict) -> dict | None:
    """QQ Music, by way of QRC.

    Two requests deep -- find the recording, download the lyric filed against
    it; the first word-timed copy wins, else the first untimed one.
    """
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title:
        return None

    want = float(meta.get("length") or 0)
    fallback = None

    for sid, name, singer in _qq_hits(title, artist, want)[:QQ_TRIES]:
        raw = _get(f"{QQ_DOWN}?version=15&miniversion=82&lrctype=4&musicid={sid}",
                   "text/xml")
        doc = _qq_doc(_qrc_parts(raw), name or title, singer or artist)

        if doc and doc["Type"] == "Syllable":
            return doc

        fallback = fallback or doc

    return fallback
