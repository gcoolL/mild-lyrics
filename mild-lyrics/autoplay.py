"""What Mild Lyrics' own player plays after its queue: `fuse` merges the
sources' radios by rank, `pick` makes a varied run of them. Notes:
docs/notes/mild-lyrics/home_page.md."""
from __future__ import annotations

import random
import re
import unicodedata

AHEAD = 25            # autoplay songs kept queued ahead
TOP_UP_BELOW = 10     # ...topped up when fewer than this are left
PER_ARTIST = 2        # most songs by one artist in a top-up
SEED_SHARE = 5        # the seed's own artist at most once in this many
SEED_HOPS = 1         # a heard autoplay song seeds only if it came from the anchor's own lists (2026-10-25)
RRF_K = 8             # rank fusion's k: small, so a list's 1st and 20th still differ
FUSED = 100.0         # a fused score to pick's points: a list's 1st is 12.5, its 20th 3.6
SKIP_STEP = 3.0       # points off an artist per autoplay skip this session
SKIPS_OUT = 2         # ...and left out after this many
LIKED_REST = 20       # a liked song may come back once this many plays have passed
DROP_FREE = 2.0       # dB quieter than the song before that costs nothing (skips measured 2026-10-24)
DROP_STEP = 6.0       # places a song moves back per dB quieter beyond that (replayed 2026-10-24)
SMOOTH_SPAN = 6       # ...choosing among this many songs ahead at most
AGREE_MIN = 5         # a song radio with fewer rows by the anchor artist's Deezer radio's artists is another audience's
AGREE_ROWS = 20       # ...judged only when both lists are this long (12-25 of 49 on seven anchors, Trolls' cut 1; 2026-10-27)
STRAY_W = 0.25        # such a radio's weight in fusion
SRC_HALF = 0.5        # a list's weight per skip of its songs beyond those heard through (2026-11-08)
SRC_SOUR = 2          # ...its heard songs no longer seed at this many net skips
SRC_OUT = 3           # ...and the list is left out at this many
SMALL_FANS = 50_000   # an anchor artist with fewer Deezer fans: its YouTube radio pads with others' hits (So Good,
                      # AL3JANDRO 663 fans: Starboy, Heat Waves; Starset 148k and the rock anchors 540k+ were sound; 2026-12-05)
FAR_W = 0.1           # ...its rows by artists outside the artist's circle: a 1st there is a 30th of the Deezer radio's


def circle(seed_artist: str, artist_radio: list[dict], related: list[dict]) -> set[str]:
    """Who sounds like a small artist: the artist, its Deezer radio's artists and Deezer's related artists."""
    return ({norm(seed_artist)} | {artist_of(t) for t in artist_radio}
            | {norm(a.get("name", "")) for a in related}) - {""}


def stray(radio: list[dict], artist_radio: list[dict]) -> bool:
    """Whether a song radio is another audience than the artist's: the Art Track of "CAN'T STOP THE
    FEELING!" is the Trolls cut, and its radio was kids' songs while its music video's was pop."""
    if len(radio) < AGREE_ROWS or len(artist_radio) < AGREE_ROWS:
        return False
    theirs = {artist_of(t) for t in artist_radio}
    return sum(artist_of(t) in theirs for t in radio) < AGREE_MIN


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").lower()
    s = re.sub(r"[\u0300-\u036f]", "", s)              # "vämpp" is "vampp", not "va mpp"
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.sub(r"\s+-\s+.*$", " ", s)                 # " - Remastered", " - Radio Edit"
    s = re.sub(r"\b(feat|ft|with)\b.*$", " ", s)
    s = re.sub(r"['’‘ʼ`]", "", s)
    return re.sub(r"[^\w]+", " ", s).strip()


def artist_of(t: dict) -> str:
    return norm((t.get("sub") or t.get("artist") or "").split(",")[0])


def title_of(t: dict) -> str:
    return norm(_latin_half(t.get("name") or t.get("title") or ""))


def _latin_half(title: str) -> str:
    """YouTube Music's "アクマバライ - Exorcist": the half in Latin letters, which the other
    sources call the song; any other title as it is."""
    a, sep, b = title.partition(" - ")
    if sep and re.search(r"[A-Za-z]", b) and not re.search(r"[A-Za-z]", a):
        return b
    return title


def keys(t: dict) -> set[str]:
    """Every name a song goes by here (as title_of, its source's title too) and its stream ids:
    copies from two sources, or one renamed when it played, are the same song (2026-10-30)."""
    out = {title_of({"name": x}) for x in (t.get("name"), t.get("title"), t.get("src_title")) if x}
    uri = t.get("uri") or ""
    out |= {x for x in (uri, f"youtube:video:{t['yt']}" if t.get("yt") else "",
                        f"spotify:track:{t['spotify']}" if t.get("spotify") else "") if x}
    if t.get("tid") and len(t["tid"]) == 22:
        out.add("spotify:track:" + t["tid"])
    out.discard("")
    return out


def src_net(tally: dict, src: str) -> int:
    """Skips of a list's songs beyond those heard through; `tally` is {src: [skips, heard]}."""
    skips, heard = tally.get(src) or (0, 0)
    return max(0, skips - heard)


def fuse(lists: list[list[dict]], weights: list[float] | None = None, k: float = RRF_K,
         drop=None, names: list[str] | None = None) -> list[dict]:
    """Reciprocal rank fusion: a song scores w / (k + rank) in each list it is in, so songs
    several sources agree on lead. Matched by title|artist; the first copy is kept, with `_fused`,
    the smallest `_hop` of its copies and, given `names`, `_src`: the list it scored most in.
    Songs `drop(t)` leaves out are not ranked, so what a list still has to give keeps its top ranks."""
    first, score, hop, src = {}, {}, {}, {}
    for n, lst in enumerate(lists):
        w = weights[n] if weights else 1.0
        seen, rank = set(), 0
        for t in lst:
            key = f"{title_of(t)}|{artist_of(t)}"
            if not title_of(t) or key in seen or (drop and drop(t)):
                continue
            seen.add(key)
            first.setdefault(key, t)
            score[key] = score.get(key, 0.0) + w / (k + rank)
            if names and (key not in src or w / (k + rank) > src[key][1]):
                src[key] = (names[n], w / (k + rank))
            rank += 1
            if "_hop" in t:
                hop[key] = min(hop.get(key, t["_hop"]), t["_hop"])
    return [dict(first[x], _fused=score[x], **({"_hop": hop[x]} if x in hop else {}),
                 **({"_src": src[x][0]} if x in src else {}))
            for x in sorted(score, key=lambda x: -score[x])]


def pick(cands: list[dict], n: int, seed_artist: str, heard_titles: set[str], heard_songs: set[str],
         banned: set[str], liked: set[str], favourite_artists: dict[str, float], wbw=lambda t: None,
         prefer_wbw: bool = True, rnd: random.Random | None = None,
         skipped_artists: dict[str, int] | None = None) -> list[dict]:
    """Up to `n` songs out of `cands` (best source first), varied and new: no
    other version of a heard title (`heard_titles` holds `keys`), banned keys left out,
    favourite artists nudged."""
    rnd = rnd or random.Random()
    seed = norm(seed_artist)
    skipped = skipped_artists or {}
    scored, seen_titles = [], set()
    for rank, t in enumerate(cands):
        title, who = title_of(t), artist_of(t)
        key = f"{title}|{who}"
        its = keys(t)
        if not title or its & heard_titles or its & seen_titles or key in heard_songs or key in banned \
                or f"*|{who}" in banned or skipped.get(who, 0) >= SKIPS_OUT:
            continue
        seen_titles |= its
        fused = t.get("_fused")
        nudge = 1.0 if fused is None else 0.35      # fused: likes and habits tip, they do not lead
        score = -rank * 1.0 if fused is None else fused * FUSED
        score += nudge * 6.0 * favourite_artists.get(who, 0.0)
        if key in liked:
            score += nudge * 8.0
        k = wbw(t)
        if prefer_wbw and k in ("l", "n"):
            score -= nudge * 6.0
        score -= SKIP_STEP * skipped.get(who, 0)
        score += rnd.uniform(0, 4.0 * nudge * nudge)
        scored.append((score, t, who))
    scored.sort(key=lambda x: -x[0])

    out, per = [], {}
    pool = list(scored)
    last = seed
    since_seed = SEED_SHARE        # the seed's artist may come once early on
    while pool and len(out) < n:
        for i, (_s, t, who) in enumerate(pool):
            if per.get(who, 0) >= PER_ARTIST or who == last:
                continue
            if who == seed and since_seed < SEED_SHARE:
                continue
            break
        else:
            # Only the order rules can be eased; the cap per artist is kept, and the
            # next top-up (seeded by later songs) brings other artists.
            i = next((j for j, (_s, _t, w) in enumerate(pool) if per.get(w, 0) < PER_ARTIST), None)
            if i is None:
                break
        _s, t, who = pool.pop(i)
        out.append(t)
        per[who] = per.get(who, 0) + 1
        since_seed = 0 if who == seed else since_seed + 1
        last = who
    return out


def smooth(prev: dict | None, songs: list[dict], loud) -> list[dict]:
    """`songs` (in pick's order) reordered so none comes in much quieter than the song before it: each place
    takes, of the next SMOOTH_SPAN, the earliest-due once a drop past DROP_FREE costs DROP_STEP a dB, capped so
    a song waits at most SMOOTH_SPAN places. `loud(t)` is dB or None; unknown costs nothing."""
    out, rest = [], list(enumerate(songs))
    while rest:
        before = loud(prev) if prev is not None else None
        last = artist_of(prev) if prev is not None else ""
        best, at = None, 0
        for i, (due, t) in enumerate(rest[:SMOOTH_SPAN]):
            cost = float(due - len(out)) + (100.0 if last and artist_of(t) == last else 0.0)
            now = loud(t)
            if before is not None and now is not None:
                cost += min(float(SMOOTH_SPAN), DROP_STEP * max(0.0, before - now - DROP_FREE))
            if best is None or cost < best:
                best, at = cost, i
        prev = rest.pop(at)[1]
        out.append(prev)
    return out
