"""NetEase Cloud Music: finding the song, its word timing, and its romanisation."""

from __future__ import annotations

import re
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import lyric_doc as SL

from .asking import _parallel
from .furniture import NE_CREDIT, NE_WROTE, _furniture
from .judging import _instrumental
from .lrc import LRC_TAG, YRC_STAMP, _stamped_items, _stamped_rows
from .names import _comparable, _guest_halves, _norm, _same_cut
from .native import _asked_once
from .ttml import _destamp
from .web import _json

NE_BASE = "https://music.163.com"
NE_HEAD = {"User-Agent": "Mozilla/5.0", "Referer": NE_BASE}
NE_TRIES = 3
NE_SPREAD = 20.0


def _ne_get(url: str):
    """One NetEase answer as JSON, or None."""
    return _json(url, headers=NE_HEAD)


def _ne_rank(meta: dict) -> list[tuple]:
    """(NetEase song id, how well it fits) for this track, best first, believed only on
    duration or an exact title; a list because releases differ in timing."""
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title:
        return []

    q = urllib.parse.quote(f"{title} {artist}".strip())
    d = _ne_get(f"{NE_BASE}/api/search/get?s={q}&type=1&limit=8")
    songs = ((d or {}).get("result") or {}).get("songs") or []
    want = float(meta.get("length") or 0)
    key, akey, scored = _norm(title), _norm(artist), []

    for s in songs:
        if not isinstance(s, dict) or not s.get("id"):
            continue

        dur = float(s.get("duration") or 0) / 1000.0

        if not _same_cut(s.get("name") or "", title):
            continue

        theirs = _norm(s.get("name") or "")
        same = bool(key) and (theirs == key
                              or (len(key) >= 4 and key in theirs)
                              or (len(theirs) >= 4 and theirs in key))

        if not same and key and SL.needs_roman(theirs) and not SL.needs_roman(title):
            # Spotify's romanised title against NetEase's own script.
            same = _norm(SL.reading(theirs)) == key

        near = want > 0 and dur > 0 and abs(dur - want) <= 5.0
        far = want > 0 and dur > 0 and abs(dur - want) > NE_SPREAD
        mine = {_norm(a.get("name") or "") for a in (s.get("artists") or [])
                if isinstance(a, dict)}
        byline = bool(akey) and any(
            a and (a == akey or (len(akey) >= 3 and akey in a)
                   or (len(a) >= 3 and a in akey)) for a in mine)

        if int(same) + int(near) + int(byline) < 2:
            continue

        mismatch = bool(akey) and bool(mine) and not byline and any(
            _comparable(akey, a) for a in mine)
        extra, missing = _guest_halves(s.get("name") or "", "/".join(
            str(a.get("name") or "") for a in (s.get("artists") or []) if isinstance(a, dict)),
            title, artist)
        score = (0 if far else 1,
                 0 if mismatch else 1,
                 0 if extra else 1,
                 1 if same else 0,
                 1 if byline else 0,
                 1 if near else 0,
                 -abs(dur - want) if want else 0,
                 0 if missing else 1)

        scored.append((score, s["id"]))

    scored.sort(key=lambda r: r[0], reverse=True)

    return [(sid, sc[:5]) for sc, sid in scored]


def _ne_yrc(text: str) -> list[dict]:
    """NetEase word-level lyrics -> timed items."""
    return _stamped_items(_stamped_rows(text, YRC_STAMP), NE_CREDIT.match)[0]


def _ne_lrc_rows(text: str) -> list[tuple]:
    rows = []

    for raw in (text or "").splitlines():
        stamps = list(LRC_TAG.finditer(raw))

        if not stamps:
            continue

        body = raw[stamps[-1].end():].strip()

        if not body or NE_CREDIT.match(body):
            continue

        for m in stamps:
            rows.append((int(m.group(1)) * 60 + float(m.group(2).replace(":", ".")), body))

    rows.sort(key=lambda r: r[0])

    return rows


def _ne_romanised(doc: dict) -> bool:
    items = doc.get("Lines") if doc.get("Type") == "Static" else doc.get("Content")

    return any("TransliteratedText" in i for i in (items or []))


FAKE_EVEN = 0.006
FAKE_SHOW = 1.2


def _faked(syls: list[dict]) -> bool:
    """Whether these syllables are a line's span divided by its word count."""
    spans = []

    for y in syls:
        a, b = y.get("StartTime"), y.get("EndTime")

        if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
            return False

        spans.append(b - a)

    return (len(spans) >= 2 and max(spans) - min(spans) < FAKE_EVEN
            and min(spans) > FAKE_SHOW)


def _unfake(items: list[dict]) -> list[dict]:
    """Divided lines put back to line level, except where the line has a
    backing vocal."""
    out = []

    for it in items:
        lead = it.get("Lead")

        if (isinstance(lead, dict) and not it.get("Background")
                and _faked(lead.get("Syllables") or [])):
            it = {k: v for k, v in it.items() if k != "Lead"}

        out.append(it)

    return out


def _ne_doc(d: dict, title: str = "", artist: str = "") -> dict | None:
    """One NetEase lyric payload -> a lyrics document, or None if it is empty."""
    get = lambda k: ((d.get(k) or {}).get("lyric") or "")  # noqa: E731
    items = _ne_yrc(get("yrc"))

    if not items:
        rows = _ne_lrc_rows(get("lrc"))

        for i, (t, body) in enumerate(rows):
            nxt = rows[i + 1][0] if i + 1 < len(rows) else None
            end = min(nxt, t + 10.0) if nxt is not None else t + 6.0

            items.append({"Text": body, "StartTime": t, "EndTime": end})

    items = _furniture(items, title, artist)

    if not items or _instrumental(items):
        return None

    items = _unfake(_destamp(items))

    _ne_romanise(items, _ne_roman_pairs(d))

    typed = "Syllable" if any("Lead" in i for i in items) else (
        "Line" if any("StartTime" in i for i in items) else "Static")
    doc = {
        "Type": typed,
        ("Lines" if typed == "Static" else "Content"): items,
        "HasTransliterations": False,
    }
    writers = _ne_writers(get("lrc"))

    if writers:
        doc["SongWriters"] = writers

    return doc


def _rkey(text: str) -> str:
    """Text compared for romanisation: width, case, spaces and marks gone."""
    return "".join(c for c in unicodedata.normalize("NFKC", text or "").lower()
                   if c.isalnum())


def _ne_roman_pairs(d: dict) -> list[tuple]:
    """(time, lrc text, romanisation) rows. romalrc is stamped to lrc, not to
    yrc, so it is paired with lrc by its own timestamps."""
    get = lambda k: ((d.get(k) or {}).get("lyric") or "")  # noqa: E731
    roma = _ne_lrc_rows(get("romalrc"))

    if not roma:
        return []

    lrc = _ne_lrc_rows(get("lrc"))

    if len(lrc) == len(roma) and all(abs(a[0] - b[0]) <= 1.0 for a, b in zip(lrc, roma)):
        # Row for row, where romalrc was stamped on its own (up to 0.5s off).
        return [(t, body, r) for (t, body), (_u, r) in zip(lrc, roma)
                if _rkey(r) != _rkey(body)]

    out = []

    for t, body in lrc:
        near = min(roma, key=lambda r: abs(r[0] - t))

        if abs(near[0] - t) <= 0.05 and _rkey(near[1]) != _rkey(body):
            out.append((t, body, near[1]))

    return out


def _ne_romanise(items: list[dict], pairs: list[tuple],
                 by_time: bool = True) -> None:
    """Put romanisations on the items that lack one: by text first (nearest
    in time among equal lines), else by time within 0.35s where `by_time`."""
    if not pairs:
        return

    keyed: dict = {}

    for t, body, rom in pairs:
        keyed.setdefault(_rkey(body), []).append((t, rom))

    for it in items:
        if it.get("TransliteratedText"):
            continue

        s = it.get("StartTime")
        same = keyed.get(_rkey(it.get("Text") or ""))

        if same:
            it["TransliteratedText"] = (min(same, key=lambda r: abs(r[0] - s))
                                        if s is not None else same[0])[1]
        elif by_time and s is not None:
            near = min(pairs, key=lambda r: abs(r[0] - s))

            if abs(near[0] - s) <= 0.35:
                it["TransliteratedText"] = near[2]


def _ne_writers(lrc: str) -> list[str]:
    """Songwriters from NetEase's credit lines ("作词 : ..."), which the parse
    drops."""
    out, seen = [], set()

    for raw in (lrc or "").splitlines():
        stamps = list(LRC_TAG.finditer(raw))
        body = raw[stamps[-1].end():].strip() if stamps else raw.strip()
        m = NE_WROTE.match(body)

        if not m:
            continue

        for name in re.split(r"\s*[/、,，&]\s*", m.group(2)):
            name = name.strip()

            if name and name.lower() not in seen:
                seen.add(name.lower())
                out.append(name)

    return out


def from_netease(tid: str, meta: dict, local=None) -> dict | None:
    """NetEase Cloud Music, asked once per track however many callers want it."""
    return _asked_once("netease", _netease, tid, meta)


def _netease(tid: str, meta: dict) -> dict | None:
    """NetEase Cloud Music: the first word-level candidate that ties the best
    on title, length and byline, else the best line-level one (with
    romalrc)."""
    ranked = _ne_rank(meta or {})[:NE_TRIES]

    if not ranked:
        return None

    top = ranked[0][1]
    sids = [sid for sid, _ in ranked]
    got = _parallel({sid: (lambda s=sid: _ne_get(
        f"{NE_BASE}/api/song/lyric?id={s}&lv=1&kv=1&tv=1&yv=1&rv=1")) for sid in sids})
    fallback = None

    for sid, score in ranked:
        d = got.get(sid)

        if not d or score != top:
            continue

        doc = _ne_doc(d, (meta or {}).get("title") or "",
                      (meta or {}).get("artist") or "")

        if not doc:
            continue

        if doc["Type"] == "Syllable" and score == top:
            _ne_borrow_roman(doc, [got.get(sid) for sid, sc in ranked
                                   if sc == top])
            return doc

        if fallback is None or (_ne_romanised(doc) and not _ne_romanised(fallback)):
            fallback = doc

    if fallback is not None:
        _ne_borrow_roman(fallback, [got.get(sid) for sid, sc in ranked
                                    if sc == top])

    return fallback


def _ne_borrow_roman(doc: dict, payloads: list) -> None:
    """Fill romanisation from sibling pressings of the same song: the
    word-timed copy often ships no romalrc while another release does."""
    items = doc.get("Lines") if doc.get("Type") == "Static" else doc.get("Content")

    for d in payloads:
        if not items or all(i.get("TransliteratedText") for i in items):
            return

        if isinstance(d, dict):
            _ne_romanise(items, _ne_roman_pairs(d), by_time=False)


def _rejoin(mora: str, worded: str) -> str:
    """NetEase's mora-spaced readings re-cut into the segmenter's words where
    the two agree letter for letter."""
    from difflib import SequenceMatcher

    flat = mora.replace(" ", "")

    if not flat or not worded:
        return mora

    stops, at = set(), 0

    for w in worded.split():
        at += len(w)
        stops.add(at)

    sm = SequenceMatcher(None, flat.lower(), worded.replace(" ", "").lower(),
                         autojunk=False)

    if sm.ratio() < 0.82:
        return mora

    same = {}

    for i, j, n in sm.get_matching_blocks():
        for k in range(n):
            same[i + k] = j + k

    out, cut = [], 0

    for i in range(len(flat)):
        j = same.get(i)

        if j is None or (j + 1) not in stops:
            continue

        nxt = flat[i + 1] if i + 1 < len(flat) else "a"

        if not flat[i].isalnum() or not nxt.isalnum():
            continue

        out.append(flat[cut:i + 1])

        cut = i + 1

    out.append(flat[cut:])

    joined = " ".join(x for x in out if x)

    return joined or mora


def netease_roman(meta: dict) -> list[tuple[str, str]]:
    """(lyric line, romanisation) from NetEase in song order, for a track it
    did not supply. The caller matches them to its own lines by text, then
    aligns the rest (see the window's on_ne_roman)."""
    doc = from_netease("", meta or {})

    if not doc:
        return []

    items = doc.get("Content") or doc.get("Lines") or []
    kks = SL._kakasi()
    out = []

    for it in items:
        text = (it.get("Text") or "").strip()
        roman = (it.get("TransliteratedText") or "").strip()

        if not text or not roman or text == roman:
            continue

        if kks is not None:
            try:
                worded = " ".join(x.get("hepburn", "") for x in kks.convert(text))
                roman = _rejoin(roman, worded)
            except Exception:
                pass

        for i, c in enumerate(roman):
            if c.isalpha():
                roman = roman[:i] + c.upper() + roman[i + 1:]

                break

        out.append((text, roman))

    return out
