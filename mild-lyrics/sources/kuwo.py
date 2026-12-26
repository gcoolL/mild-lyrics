"""Kuwo: its search and its LRCX files, turned into KRC."""

from __future__ import annotations

import html
import re
import urllib.parse

from .furniture import _furniture, _qq_head
from .judging import _instrumental
from .kugou import _krc_items
from .lrc import parse_lrc
from .names import _hit_marks, _norm
from .native import _asked_once, _secs
from .ttml import _destamp
from .web import _get, _json

KUWO_SEARCH = "https://search.kuwo.cn/r.s"
KUWO_LYRIC = "https://newlyric.kuwo.cn/newlyric.lrc"
KUWO_KEY = b"yeelion"
KUWO_TRIES = 3
KUWO_RID = re.compile(r"MUSIC_\d+")
KUWO_LINE = re.compile(r"^\[(\d+):(\d+)(?:\.(\d+))?\]")
KUWO_TOK = re.compile(r"<(-?\d+),(-?\d+)>([^<]*)")
KUWO_CUT = re.compile(r"伴奏|片段|现场|翻唱|铃声|DJ版|试听")
KUWO_NOTE = re.compile(r"歌词翻译由.{0,24}提供")


def from_kuwo(tid: str, meta: dict, local=None) -> dict | None:
    """Kuwo, asked once per track however many callers want it."""
    return _asked_once("kuwo", _kuwo, tid, meta)


def _kuwo(tid: str, meta: dict) -> dict | None:
    """Kuwo, by way of its LRCX; a word-timed copy beats a line or plain one.

    Mostly QQ's own numbers, through a door that fails apart from QQ's; see
    the 2026-10-13 Kuwo section of docs/notes/mild-lyrics/lyric_sources.md.
    """
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title:
        return None

    want = float(meta.get("length") or 0)
    fallback = None

    for rid, name, singer in _kuwo_hits(title, artist, want)[:KUWO_TRIES]:
        text = _kuwo_text(rid)
        doc = _kuwo_doc(text, name or title, singer or artist) if text else None

        if doc and doc["Type"] == "Syllable":
            return doc

        fallback = fallback or doc

    return fallback


def _kuwo_hits(title: str, artist: str, want: float) -> list[tuple]:
    """(rid, Kuwo's title, byline) for its likeliest copies, checked as _qq_hits does.

    Kuwo also marks other cuts in Chinese (伴奏, 片段, 现场), which ALT_CUT does not read.
    """
    q = urllib.parse.quote(f"{title} {artist}".strip())
    # The client's whole set: without it the studio cut can drop out of the top ten.
    got = _json(f"{KUWO_SEARCH}?all={q}&ft=music&rformat=json&encoding=utf8&rn=10&pn=0"
                "&client=kt&ver=kwplayer_ar_9.2.2.1&vipver=1&show_copyright_off=1"
                "&newver=1&cluster=0&strategy=2012&vermerge=1&mobi=1&issubtitle=1")
    out = []

    for row in (got or {}).get("abslist") or []:
        if not isinstance(row, dict) or not KUWO_RID.fullmatch(str(row.get("MUSICRID") or "")):
            continue

        name = html.unescape(str(row.get("SONGNAME") or ""))
        singer = html.unescape(str(row.get("ARTIST") or ""))

        dur = _secs(row.get("DURATION"))

        if KUWO_CUT.search(name) and not KUWO_CUT.search(title):
            continue

        marks = _hit_marks(name, singer, dur, title, artist, want)

        if marks is None:
            continue

        # An exact title and no extra names before a nearer length: Kuwo files
        # the 194s Justin Bieber remix as plain "bad guy" too; the album cut is 192s.
        lead, *rest = marks
        other_title = 0 if _norm(name) == _norm(title) else 1

        out.append((lead, other_title, *rest, str(row["MUSICRID"]), name, singer))

    out.sort()

    return [(rid, name, singer) for *_rank, rid, name, singer in out]


def _kuwo_xor(raw: bytes) -> bytes:
    return bytes(b ^ KUWO_KEY[i % len(KUWO_KEY)] for i, b in enumerate(raw))


def _kuwo_text(rid: str) -> str:
    """The lyric filed against one recording, decoded; "" where there is none.

    Asked for as LRCX. The body is zlib, then base64 and XOR, whether the
    answer is word-timed or not.
    """
    import base64
    import zlib

    ask = f"user=12345,web,web,web&requester=localhost&req=1&rid={rid}&lrcx=1"
    raw = _get(f"{KUWO_LYRIC}?{base64.b64encode(_kuwo_xor(ask.encode())).decode()}")
    head, _, body = (raw or b"").partition(b"\r\n\r\n")

    if not body or not head.startswith(b"tp=content"):
        return ""

    try:
        text = zlib.decompress(body)

        if not text.lstrip().startswith(b"["):
            text = _kuwo_xor(base64.b64decode(text))

        return text.decode("gb18030", "replace")
    except Exception:                                    # noqa: BLE001
        return ""


def _kuwo_krc(text: str) -> str:
    """LRCX as KRC: `<a,b>` decoded with the [kuwo:] key, translation lines dropped.

    k = the key read as octal; offset = |a+b| / 2(k // 10), length = |a-b| / 2(k % 10).
    A translation line is all `<0,0>`, stamped where the next line starts.
    """
    m = re.search(r"\[kuwo:(\d+)\]", text)

    try:
        k1, k2 = divmod(int(m.group(1), 8), 10) if m else (0, 0)
    except ValueError:
        return ""

    if not (k1 and k2):
        return ""

    out = []

    for raw in text.splitlines():
        m = KUWO_LINE.match(raw)
        toks = KUWO_TOK.findall(raw[m.end():]) if m else []

        if not toks or all(a == "0" and b == "0" for a, b, _w in toks):
            continue

        at = ((int(m.group(1)) * 60 + int(m.group(2))) * 1000
              + int((m.group(3) or "0").ljust(3, "0")[:3]))
        syls = [(abs(int(a) + int(b)) // (2 * k1), abs(int(a) - int(b)) // (2 * k2), w)
                for a, b, w in toks]

        out.append(f"[{at},{max(o + d for o, d, _w in syls)}]"
                   + "".join(f"<{o},{d},0>{w}" for o, d, w in syls))

    return "\n".join(out)


def _kuwo_doc(text: str, name: str, artist: str) -> dict | None:
    """One Kuwo lyric as a document: word-timed from LRCX, else line or plain LRC."""
    krc = _kuwo_krc(text) if KUWO_TOK.search(text) else ""

    if krc:
        items, wrote = _krc_items(krc)
        items = _furniture(_qq_head(items, name, artist, wrote), name, artist)

        if not items or _instrumental(items):
            return None

        doc = {"Type": "Syllable", "Content": _destamp(items),
               "HasTransliterations": False}

        if wrote:
            doc["SongWriters"] = wrote

        return doc

    doc = parse_lrc("\n".join(l for l in text.splitlines() if not KUWO_NOTE.search(l)))

    if not doc:
        return None

    key = "Lines" if doc["Type"] == "Static" else "Content"
    doc[key] = _furniture(_qq_head(doc[key], name, artist), name, artist)

    if not doc[key] or _instrumental(doc[key]):
        return None

    return doc
