"""A song asked for again under the name its home country writes, and look-alike letters put
back to Latin."""

from __future__ import annotations

import urllib.parse

import lyric_doc as SL

from .apple_catalogue import _amp, _apple_token, _native_stores, apple_song
from .asking import _once
from .judging import _items
from .names import _near, _norm

ISRC_HOME = {"JP": "jp", "KR": "kr", "TW": "tw", "HK": "hk"}


def native_names(meta: dict) -> tuple[str, str] | None:
    """(title, artist) as the recording's home storefront writes them, where
    Spotify gave them translated or romanised ("New Genesis" for 新時代)."""
    title, artist = (meta.get("title") or "").strip(), (meta.get("artist") or "").strip()

    if not title or _native_stores(title, artist):
        return None

    return _once(("native", _norm(title), _norm(artist),
                  round(float(meta.get("length") or 0))),
                 lambda: _native_names(meta, title, artist))


def _native_names(meta: dict, title: str, artist: str) -> tuple[str, str] | None:
    want = float(meta.get("length") or 0)

    for code in apple_song(meta).get("isrcs", [])[:2]:
        store = ISRC_HOME.get(code[:2])

        if not store:
            continue

        got = _amp(_apple_token(), f"songs?filter[isrc]={urllib.parse.quote(code)}", store)
        rows = [r.get("attributes") or {} for r in (got or {}).get("data") or []
                if isinstance(r, dict)]
        rows = [at for at in rows if at.get("name") and _near(
            float(at.get("durationInMillis") or 0) / 1000.0, want)]

        if not rows:
            continue

        at = min(rows, key=lambda at: abs(float(at.get("durationInMillis") or 0) / 1000.0 - want))
        named = (str(at["name"]), str(at.get("artistName") or artist))

        if (_norm(named[0]), _norm(named[1])) != (_norm(title), _norm(artist)):
            return named

    return None


def _secs(said) -> float:
    """A length a service sent, as seconds; 0 where it is no number."""
    try:
        return float(said or 0)
    except (TypeError, ValueError):
        return 0.0


def _or_native(fn, tid: str, meta: dict):
    """fn's answer, else its answer under native_names; look-alike letters
    folded (_unlookalike)."""
    got = fn(tid, meta)

    if not got:
        named = native_names(meta)
        got = fn(tid, {**meta, "title": named[0], "artist": named[1]}) if named else None

    return _unlookalike(got) if got else got


def _asked_once(who: str, fn, tid: str, meta: dict):
    """fn's answer by way of _or_native, asked once per track however many callers want it."""
    return _once((who, _norm(meta.get("title") or ""), _norm(meta.get("artist") or ""),
                  round(float(meta.get("length") or 0))),
                 lambda: _or_native(fn, tid, meta))


LOOKALIKE = str.maketrans(
    "ΑΒΕΖΗΙΚΜΝΟΡΤΥΧοαιАВЕКМНОРСТХаеорсухіјѕІЈЅ",
    "ABEZHIKMNOPTYXoaiABEKMHOPCTXaeopcyxijsIJS")
LOOKALIKE_LATIN = 0.8


def _lookalike_line(text: str) -> bool:
    """Whether a line is Latin with Greek/Cyrillic look-alikes salted in (the
    Kugou/QQ/Kuwo copies of LEDGER's "Foreigner"), not Greek or Russian."""
    letters = [c for c in text or "" if c.isalpha()]
    odd = [c for c in letters if not c.isascii()]

    if not odd or not letters:
        return False

    return (all(c.translate(LOOKALIKE) != c for c in odd)
            and 1 - len(odd) / len(letters) >= LOOKALIKE_LATIN)


def _unlookalike(doc):
    """doc with look-alike letters put back to Latin, line by line, so its words
    match other sources' and show as typed."""
    for it in _items(SL.payload(doc) if isinstance(doc, dict) else {}) or []:
        if not isinstance(it, dict) or not _lookalike_line(SL.line_text(it)):
            continue

        if isinstance(it.get("Text"), str):
            it["Text"] = it["Text"].translate(LOOKALIKE)

        groups = [it.get("Lead")] + list(it.get("Background") or [])

        for g in groups:
            for y in (g or {}).get("Syllables") or [] if isinstance(g, dict) else []:
                if isinstance(y.get("Text"), str):
                    y["Text"] = y["Text"].translate(LOOKALIKE)

    return doc
