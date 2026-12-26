"""Explicit against clean cuts, and other versions of one song."""

from __future__ import annotations

import concurrent.futures as CF
import re
import urllib.parse

import lyric_sources as LS
from .deezer import dz_query, TWIN_READS
from .spotify_ids import _embed, _sp_state, _track_page
from .web import _get, DZ, norm
from .youtube_music import _credited, _credits, _feat_credits, LYRIC_MARKS, NOT_RECORDING

TWIN_SLACK = 1.0     # seconds: a sync carried to another pressing must still line up


def wants_clean(t: dict) -> bool:
    """Whether a song is asked as its clean cut: Deezer's mark, or the title saying so."""
    return bool(t.get("clean")) or bool(LS.CLEAN_MARK.search(t.get("title", "")))


def explicit_twin(sid: str) -> str:
    """The explicit Spotify pressing of `sid` (same name, same length) where `sid` is not one;
    "" where it is, or none is found. Its own album's name first, then the artist page's order."""
    tr = _track_page(sid)

    if ((tr.get("contentRating") or {}).get("label") or "") == "EXPLICIT":
        return ""

    name, ms = (tr.get("name") or "").strip().lower(), (tr.get("duration") or {}).get("totalMilliseconds") or 0
    aid = ((((tr.get("firstArtist") or {}).get("items") or [{}])[0]).get("uri") or "").rsplit(":", 1)[-1]

    if not (name and ms and aid):
        return ""

    same = lambda n, dur: (n or "").strip().lower() == name and abs(float(dur or 0) - ms) <= TWIN_SLACK * 1000
    d = (((_sp_state("artist/" + aid).get("entities") or {}).get("items") or {})
         .get("spotify:artist:" + aid) or {}).get("discography") or {}

    for it in (d.get("topTracks") or {}).get("items") or []:
        t = it.get("track") or {}

        if same(t.get("name"), (t.get("duration") or {}).get("totalMilliseconds")) \
                and (t.get("contentRating") or {}).get("label") == "EXPLICIT":
            return (t.get("uri") or "").rsplit(":", 1)[-1]

    own = ((tr.get("albumOfTrack") or {}).get("uri") or "")
    stem = re.sub(r"\W+", " ", ((tr.get("albumOfTrack") or {}).get("name") or "").lower()).split()[:1]
    rels: list = []

    for sec in ("popularReleasesAlbums", "albums", "singles"):
        for r in (d.get(sec) or {}).get("items") or []:
            for x in ((r.get("releases") or {}).get("items") if "releases" in r else [r]) or []:
                if x.get("uri") and x["uri"] != own and x.get("type") != "COMPILATION" \
                        and all(y["uri"] != x["uri"] for y in rels):
                    rels.append(x)

    rels.sort(key=lambda x: re.sub(r"\W+", " ", (x.get("name") or "").lower()).split()[:1] != stem)
    for x in rels[:8]:
        for t in _embed("album", x["uri"].rsplit(":", 1)[-1]).get("trackList") or []:
            if t.get("isExplicit") and same(t.get("title"), t.get("duration")):
                return (t.get("uri") or "").rsplit(":", 1)[-1]

    return ""


VERSION_WORDS = re.compile(r"\b(remix|mix|edit|live|acoustic|instrumental|sped|slowed|extended|"
                           r"demo|cover|karaoke|unplugged|reprise|nightcore|8d|a[\s-]?capp?ella)\b")


def versions(title: str) -> set:
    """The words that make a cut another version of the song: "(LUCA LUSH Remix)" is not "Alone"."""
    return set(VERSION_WORDS.findall((title or "").lower()))


def twin_cut(title: str, artist: str, length: float, vid: str, toward_only: bool = False) -> str:
    """The upload of the cut whose guests match the ask, where same-named twins differ only in a guest.

    YouTube Music credits JID on both Enemy releases; Deezer's credits and ISRCs tell them apart.
    toward_only: switch only to a guest the ask names (a row's own pick, never away from its guest)."""
    who = norm(artist.split(",")[0])
    asked = (_credits(artist) | _feat_credits(title)) - {who}

    if toward_only and not asked:
        return vid

    try:
        q = urllib.parse.quote(dz_query(artist.split(",")[0] + " " + title))
        rows = _get(f"{DZ}/search?q={q}&limit=25").get("data") or []
        rows = [r for r in rows if norm(r.get("title", "")) == norm(title)
                and _credited(who, (r.get("artist") or {}).get("name", ""))
                and (not length or abs(float(r.get("duration") or 0) - length) <= 2.0)][:TWIN_READS]

        if len(rows) < 2:
            return vid

        with CF.ThreadPoolExecutor(4) as ex:
            full = [f for f in ex.map(lambda r: _get(f"{DZ}/track/{r['id']}"), rows) if isinstance(f, dict)]
    except Exception:                                          # noqa: BLE001
        return vid

    sets = [({norm(c.get("name", "")) for c in f.get("contributors") or []} - {who}, f.get("isrc", "")) for f in full]

    if not sets:
        return vid

    # the names that alone set two twins apart: Riot's copy credits JID without Arcane or League of Legends
    gaps = [a ^ b for i, (a, _x) in enumerate(sets) for b, _y in sets[i + 1:] if a ^ b]

    if not gaps:
        return vid

    least = min(map(len, gaps))
    differ = set().union(*(g for g in gaps if len(g) == least))
    want = asked & differ

    if toward_only and not want:
        return vid

    for s, isrc in sets:
        if isrc and s & differ == want:
            got = resolver.isrc_release(isrc)

            if got:
                return got

    return vid


def not_recording(title: str):
    """A pattern for uploads that are not the recording `title` names (see NOT_RECORDING)."""
    asked = title.casefold()
    words = [w for w in NOT_RECORDING if not re.search(rf"\b{w}\b", asked)]
    marks = "".join("|" + m for m in LYRIC_MARKS if m not in title)

    return re.compile(rf"\b({'|'.join(words)})\b{marks}", re.I)


# Imported last: what is in there builds on this file.
from . import resolver  # noqa: E402
