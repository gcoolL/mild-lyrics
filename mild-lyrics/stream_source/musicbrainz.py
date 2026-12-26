"""MusicBrainz, asked at most once a second."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .deezer import _dz_artist, best_artist
from .web import _get, DZ, norm


def _mb_artist_id(name: str) -> str:
    """The MusicBrainz id of the artist called exactly `name`, or ""."""
    got = _mb("artist?fmt=json&limit=5&query=" + urllib.parse.quote(f'artist:"{name}"'))
    same = [a for a in got.get("artists") or [] if norm(a.get("name", "")) == norm(name)]

    return max(same, key=lambda a: int(a.get("score") or 0))["id"] if same else ""


def _mb_rels(mbid: str) -> list[tuple[str, str, str, bool]]:
    """(relation, other artist's id, their name, ended), founders first, for the band and person ties MusicBrainz
    records: "member" (they are in it), "band" (it is theirs), "sub", "part", "alias"."""
    got = _mb(f"artist/{mbid}?fmt=json&inc=artist-rels")
    out = []

    for r in got.get("relations") or []:
        a = r.get("artist") or {}
        fwd = r.get("direction") == "forward"
        kind = {"member of band": "band" if fwd else "member", "subgroup": "part" if fwd else "sub",
                "is person": "alias"}.get(r.get("type", ""))

        if kind and a.get("id"):
            out.append((kind, a["id"], a.get("name", ""), bool(r.get("ended")),
                        "original" not in (r.get("attributes") or [])))

    seen, uniq = set(), []

    for *x, late in sorted(out, key=lambda x: (x[3], x[4])):   # current before former, once each
        if x[1] not in seen:
            seen.add(x[1])
            uniq.append(tuple(x))

    return uniq


def artist_links(name: str) -> list[dict]:
    """Artists tied to `name` by band membership, MusicBrainz's, one step further through a member:
    Fort Minor -> Mike Shinoda (member) -> Linkin Park ("With Mike Shinoda"). Each as its Deezer
    artist with a "why"; [] when MusicBrainz has no one called that. Raises when it cannot be asked."""
    mbid = _mb_artist_id(name)

    if not mbid:
        return []

    why = {"member": "Member", "band": "Band", "sub": "Part of it", "part": "Part of", "alias": "Also as"}
    rels = _mb_rels(mbid)
    found: dict[str, tuple[str, str]] = {}                  # mbid -> (name, why)

    for kind, oid, oname, ended in rels:
        w = why[kind]
        found[oid] = (oname, ("Former " + w.lower()) if ended and kind in ("member", "band") else w)

    people = [(oid, oname) for kind, oid, oname, ended in rels if kind == "member" and not ended][:artist_looks.LINK_HOPS]

    for oid, oname in people:
        try:
            theirs = _mb_rels(oid)
        except Exception:                                    # noqa: BLE001
            continue

        for kind, bid, bname, ended in theirs:
            if kind == "band" and not ended and bid != mbid and bid not in found:
                found[bid] = (bname, f"With {oname}")

    out, have = [], set()

    for oname, w in found.values():
        try:
            got = _get(f"{DZ}/search/artist?q={urllib.parse.quote(oname)}&limit=5")
        except (OSError, ValueError):
            continue

        a = best_artist([_dz_artist(x) for x in got.get("data") or [] if x.get("id")], oname)

        if a and a["uri"] not in have and norm(a["name"]) != norm(name) and a.get("fans", 0) >= artist_looks.LINK_FANS:
            have.add(a["uri"])
            out.append(dict(a, sub=w, why=w))

    out.sort(key=lambda a: (a["why"].startswith("Former"), -a.get("fans", 0)))
    return out[:artist_looks.LINK_MOST]


MB = "https://musicbrainz.org/ws/2"
MB_UA = "MildLyrics/1.2 (https://github.com/gcoolL/mild-lyrics)"
_mb_lock = threading.Lock()
_mb_last = [0.0]


def _mb(path: str) -> dict:
    """One MusicBrainz request, never more than one a second (its rate limit)."""
    with _mb_lock:
        wait = 1.05 - (time.monotonic() - _mb_last[0])

        if wait > 0:
            time.sleep(wait)

        req = urllib.request.Request(f"{MB}/{path}", headers={"User-Agent": MB_UA, "Accept": "application/json"})

        try:
            for attempt in (0, 1, 2):
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return json.loads(r.read())
                except urllib.error.HTTPError as e:
                    if e.code not in (429, 503) or attempt == 2:
                        raise

                    time.sleep(2.5 * (attempt + 1))    # busy (counted per address, not per app): pause, again
        finally:
            _mb_last[0] = time.monotonic()


# Imported last: what is in there builds on this file.
from . import artist_looks  # noqa: E402
