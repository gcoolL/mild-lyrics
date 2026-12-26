"""Kugou: its search and its KRC files."""

from __future__ import annotations

import re
import urllib.parse

import lyric_doc as SL

from .furniture import NE_CREDIT, _furniture
from .judging import _instrumental
from .lrc import KRC_STAMP, _stamped_items, _stamped_rows
from .names import KRC_SLACK, _hit_marks, _near, _norm, _same_cut
from .native import _asked_once, _secs
from .ttml import _destamp
from .web import _json

KUGOU_SEARCH = "https://mobileservice.kugou.com/api/v3/search/song"
KUGOU_KRCS = "https://krcs.kugou.com/search"
KUGOU_DOWN = "https://lyrics.kugou.com/download"
KRC_KEY = bytes((64, 71, 97, 119, 94, 50, 116, 71,
                 81, 54, 49, 45, 206, 210, 110, 105))
KRC_MACHINE = re.compile(r"^\[by:\s*天琴实验室", re.M)   # Kugou's own AI transcription


def _krc(blob: str) -> str | None:
    """The KRC behind one download response, or None if it is not one."""
    import base64
    import zlib

    try:
        raw = base64.b64decode(blob or "", validate=False)
    except Exception:
        return None

    if raw[:4] != b"krc1":
        return None

    body = bytes(b ^ KRC_KEY[i % 16] for i, b in enumerate(raw[4:]))

    try:
        return zlib.decompress(body).decode("utf-8", "replace")
    except Exception:
        return None


def _krc_items(text: str) -> list[dict]:
    """KRC -> timed items, plus whoever the credit lines named (same credit
    filter as NetEase)."""
    return _stamped_items(_stamped_rows(text, KRC_STAMP, relative=True, unescape=True),
                          NE_CREDIT.match)


def _krc_head(items: list[dict], title: str, artist: str) -> list[dict]:
    """The lyrics with Kugou's own "artist - title" card taken off the front."""
    while items:
        got = _norm(SL.line_text(items[0]))

        if got and got in (_norm(f"{artist}{title}"), _norm(f"{title}{artist}")):
            items = items[1:]

            continue

        break

    return items


def _kugou_hits(title: str, artist: str, want: float) -> list[tuple]:
    """(hash, ms) for Kugou recordings that look like this one: duration, title
    from "artist - title", and a shared artist, lead preferred."""
    q = urllib.parse.quote(f"{title} {artist}".strip())
    got = _json(f"{KUGOU_SEARCH}?format=json&keyword={q}&page=1&pagesize=10"
                "&showtype=1")
    info = ((got or {}).get("data") or {}).get("info") or []
    out = []

    for row in info:
        if not isinstance(row, dict) or not row.get("hash"):
            continue

        dur = _secs(row.get("duration"))
        name = str(row.get("songname") or "")
        singer = str(row.get("singername") or "")

        if not name:
            said = str(row.get("filename") or "").split(" - ", 1)
            name = said[-1]
            singer = singer or (said[0] if len(said) > 1 else "")

        marks = _hit_marks(name, singer, dur, title, artist, want)

        if marks is None:
            continue

        out.append((*marks, str(row["hash"]), int(dur * 1000)))

    out.sort()

    return [(h, ms) for *_rank, h, ms in out]


def from_kugou(tid: str, meta: dict, local=None) -> dict | None:
    """Kugou, asked once per track however many callers want it."""
    return _asked_once("kugou", _kugou, tid, meta)


def _kugou(tid: str, meta: dict) -> dict | None:
    """Kugou via KRC, three requests deep, stopping at the first release that
    answers."""
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title:
        return None

    want = float(meta.get("length") or 0)

    for hashed, ms in _kugou_hits(title, artist, want)[:3]:
        got = _json(f"{KUGOU_KRCS}?ver=1&man=yes&client=mobi&hash={hashed}"
                    f"&duration={ms}&keyword={urllib.parse.quote(title)}")

        for cand in ((got or {}).get("candidates") or [])[:2]:
            if not isinstance(cand, dict) or not cand.get("id"):
                continue

            if not (_near(float(cand.get("duration") or 0) / 1000.0,
                          ms / 1000.0, KRC_SLACK)
                    and _same_cut(cand.get("song") or "", title)):
                continue

            got = _json(f"{KUGOU_DOWN}?ver=1&client=pc"
                        f"&id={urllib.parse.quote(str(cand['id']))}"
                        f"&accesskey={urllib.parse.quote(str(cand.get('accesskey') or ''))}"
                        "&fmt=krc&charset=utf8")
            krc = _krc((got or {}).get("content") or "") if got else None

            if krc and KRC_MACHINE.search(krc):
                continue

            items, wrote = _krc_items(krc) if krc else ([], [])
            items = _furniture(_krc_head(items, title, artist), title, artist)

            if not items or _instrumental(items):
                continue

            doc = {"Type": "Syllable", "Content": _destamp(items),
                   "HasTransliterations": False}

            if wrote:
                doc["SongWriters"] = wrote

            return doc

    return None
