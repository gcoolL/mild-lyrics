"""What Mild Lyrics' own player plays after its queue: `fuse` merges the
sources' radios by rank, `pick` makes a varied run of them; `junk`, `hood` and
`theme_of` keep the run on the song (2026-12-17). Notes:
docs/notes/mild-lyrics/home_page.md."""

from __future__ import annotations

import functools
import math
import random
import re
import unicodedata

from words import language as LANG

AHEAD = 25            # autoplay songs kept queued ahead
TOP_UP_BELOW = 10     # ...topped up when fewer than this are left
PER_ARTIST = 2        # most songs by one artist in a top-up
SEED_SHARE = 5        # the seed's own artist at most once in this many
SEED_HOPS = 1         # a heard autoplay song seeds only if it came from the anchor's own lists (2026-10-25)
RRF_K = 8             # rank fusion's k: small, so a list's 1st and 20th still differ
FUSED = 100.0         # a fused score to pick's points: a list's 1st is 12.5, its 20th 3.6
SKIP_STEP = 3.0       # points off an artist per autoplay skip this session
SKIPS_OUT = 2         # ...and left out after this many
REST_DAYS = 30.0      # a song played stays out this long, while there are others (2026-12-26)
LIKED_DAYS = 7.0      # ...a liked one this long
LIKED_REST = 20       # ...and never within this many plays
REST_PLAYS = 300      # too few others: what was not among the last this many plays comes back
PLAYED_STEP = 1.0     # points off per doubling of a song's plays: a list's 1st is 12.5, its 10th 5.6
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
KIDS_MIN = 2          # rows from children's channels that make a song radio another audience's (2026-12-17)
UGC_MIN = 3           # a fan upload's radio with fewer other uploads is filler (#SpongebobChaseFreestyle: 0 of 19;
                      # Brad Knauber's Minecraft parody: 26 of 50, all game songs; 2026-12-17)
HOOD_N = 3            # the anchor radio's first rows whose own radios are asked too (2026-12-17)
HOOD_MIN = 2          # ...a song in this many of them is the song's community, not a radio's padding
HOOD_W = 0.75         # ...their list's weight
THEME_W = 1.0         # a soundtrack's albums: as strong as the anchor's own radio ("Rocket League", 2026-12-17)
SPOT_W = 0.1          # Spotify's radio leans on the account's taste more than on the song (2026-12-26)
FAN_W = 0.75          # a fan song's or meme's search ("minecraft parody", "spongebob freestyle")
THEME_ALBUMS = 4      # albums named after the game or film, the anchor's own first
THEME_MIN_TRACKS = 4  # ...each at least this long: singles called "Rocket League" are other songs
THEME_NUDGE = 10.0    # pick's points for a song naming the theme: a list's 3rd place
YT_RELATED = 6          # YouTube Music related artists whose top songs join, where Deezer has none (as its 6)

# Children's channels and songs: a radio they fill is another audience's (CoComelon and Baby Bingo
# Rhymes in #SpongebobChaseFreestyle's, 2026-12-17), and their rows (yt_radio's "child") join no run
# made from a song that is not one.
KIDS = re.compile(r"\b(cocomelon|pinkfong|baby shark|looloo kids|kidz bop|the wiggles|bebefinn|little baby bum|"
                  r"super simple songs|mini pop kids|chuchu ?tv|little angel|blippi|baby bingo|kidooy|"
                  r"nursery rhymes?|kids songs?|songs for (kids|children)|for kids|learn (the )?(abc|colou?rs|numbers|shapes)|"
                  r"abc song|johny johny)\b", re.I)

# What a soundtrack's album says (lyric_sources.SOUNDTRACK's words and a few more): "Rocket League:
# Sideswipe (Original Soundtrack), Vol. 1", "Rocket League x Monstercat Vol. 7", "F1® The Album".
THEME_ALBUM = re.compile(r"\b(soundtrack|o\.?s\.?t|original (score|motion picture|game|series|television|cast)"
                         r"|music from|songs from|music inspired by|grand theft auto|gta|the album|x monstercat)\b", re.I)
# "(from GTAVI: The Album)", "[From F1® The Movie]", "(From the series Arcane League of Legends)"
FROM_WORK = re.compile(r"[\(\[]\s*from\s+(?:the\s+(?:series|film|movie|show|game|video game|motion picture|"
                       r"netflix series|animated series)\s+)?[\"“”'‘’]?(.+?)[\"“”'‘’]?\s*[\)\]]", re.I)
WORK_WORDS = re.compile(r"\b(original|motion picture|video game|game|television|series|soundtrack|o\.?s\.?t|score|"
                        r"music from|songs from|music inspired by|and inspired by|deluxe|edition|expanded|complete|"
                        r"the album|the movie|the film|the game|the series|the musical|movie|vol(ume)?\.?\s*\d*)\b", re.I)
# A fan song's title: "Don't Mine at Night - Minecraft Parody", "Mine Song (A Minecraft Parody)",
# "Just Monika: a Doki Doki Literature Club Song", "Hello Neighbor Song (Get Out)", "Sonic Rap".
FAN_TITLE = (re.compile(r"[\(\[]\s*(an?\s+)?(.+?)\s+(parody|song|rap)\s*[\)\]]", re.I),
             re.compile(r"(?:\s[-–—]|:)\s*(an?\s+)?(.+?)\s+(parody|song|rap)\s*$", re.I),
             re.compile(r"^()(.+?)\s+(parody|rap)\b", re.I),
             re.compile(r"^()(.+?)\s+(song)\s*(?:[\(\[].*)?$", re.I))
FAN_KINDS = ("parody", "song", "rap", "freestyle")
# Words that make "X Song" a kind of song, not one about a game or show: "Love Song", "Gangsta Rap".
GENERIC = frozenset("""a an the my your our his her their this that these those love sad happy birthday theme
christmas summer winter night day drinking dance party lullaby baby little old new last first same one another
silly school work fight war national folk protest pop rock rap trap emo battle gangsta hood street real freestyle
diss song songs simple stupid funny goodbye hello""".split())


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


def junk(radio: dict | None, anchor: dict | None = None) -> bool:
    """Whether a YouTube Music song radio is no list of songs like the song: children's channels fill it
    (`kids`, counted by yt_radio) for a song that is not children's music, or its seed is an upload with no
    release behind it (UGC) and the radio has almost no other uploads: YouTube had nothing to go on and
    filled it with music videos -- #SpongebobChaseFreestyle got French rap, Albanian pop and CoComelon
    (2026-12-17). A fan upload whose radio is other fan uploads (a Minecraft parody's) is a real one."""
    if not radio:
        return False

    if (radio.get("kids") or 0) >= KIDS_MIN and not is_kids(anchor):
        return True

    return radio.get("seed") == "UGC" and (radio.get("ugc") or 0) < UGC_MIN


def is_kids(t: dict | None) -> bool:
    """Whether a song (title, artist, album) is children's music by KIDS."""
    a = t or {}

    return bool(KIDS.search(" ".join(str(a.get(k) or "") for k in ("name", "title", "sub", "artist", "album"))))


def hood(radios: list[list[dict]], base: list[dict] | None = None) -> list[dict]:
    """The songs `radios` (those of the anchor radio `base`'s first rows) share, the most shared first, then
    by best rank: the song's community. A song of `base` needs HOOD_MIN of them, one `base` lacks all of
    them. The hits a radio pads a niche song with (It's Been So Long: Cake, Heathens, Faded among the FNAF
    songs) are seldom in two; songs only the neighbours share were their own padding (Don't Mine at Night's:
    JENNIE, Lady Gaga, KPop Demon Hunters, 2026-12-17)."""
    mine = {f"{title_of(t)}|{artist_of(t)}" for t in base or []}
    votes, best, first = {}, {}, {}

    for lst in radios:
        seen = set()

        for rank, t in enumerate(lst):
            key = f"{title_of(t)}|{artist_of(t)}"

            if not title_of(t) or key in seen:
                continue

            seen.add(key)

            votes[key] = votes.get(key, 0) + 1
            best[key] = min(best.get(key, rank), rank)

            first.setdefault(key, t)

    need = lambda k: HOOD_MIN if base is None or k in mine else len(radios)
    keep = [k for k in votes if votes[k] >= need(k)]

    return [first[k] for k in sorted(keep, key=lambda k: (-votes[k], best[k]))]


def _work_name(s: str) -> str:
    """A game's, film's or show's name out of its soundtrack's: "Rocket League: Sideswipe (Original
    Soundtrack), Vol. 1" and "Rocket League x Monstercat - Legacy" are "Rocket League", "Grand Theft
    Auto VI: The Album (Deluxe Edition)" is "Grand Theft Auto VI", "F1® The Movie" is "F1"."""
    s = re.sub(r"[®™©]", "", s or "")
    s = re.sub(r"\bGTA\s*(VI{0,3}|IV|\d+)?\b", lambda m: "Grand Theft Auto" + (" " + m.group(1) if m.group(1) else ""),
               s, flags=re.I)                                  # "(from GTAVI: The Album)"
    s = re.sub(r"\s+x\s+monstercat\b.*$", "", s, flags=re.I)
    s = re.sub(r"[\(\[].*?[\)\]]", " ", s)
    s = re.split(r"\s*:\s+|\s+[-–—]\s+|,\s+vol", s, maxsplit=1, flags=re.I)[0]
    s = WORK_WORDS.sub(" ", s)
    s = re.sub(r"^\s*(the|a|an)\s+", "", s.strip(), flags=re.I)
    s = re.sub(r"[\s,.:;\-–—]+$", "", re.sub(r"\s+", " ", s)).strip()

    return s if len(re.sub(r"\W", "", s)) >= 2 else ""


def _fan_name(x: str, kind: str, article: bool) -> str:
    """X of "X Song", "X Parody", "X Rap" when X names something ("Minecraft", "Doki Doki Literature
    Club"), "" for a kind of song ("Love Song", "Gangsta Rap"): one word not in GENERIC, and for
    "Song" two words or "a X Song"."""
    x = re.sub(r"[\(\[].*?[\)\]]", " ", x)
    x = re.sub(r"\s+\d+$", "", re.sub(r"\s+", " ", x).strip(" -–—:,"))
    words = [w for w in re.findall(r"[^\W_]+(?:'[^\W_]+)?", x.lower())]
    named = [w for w in words if w not in GENERIC]

    if not named or len(words) > 6:
        return ""

    if kind == "song" and not article and len([w for w in words if w not in ("the", "a", "an")]) < 2:
        return ""

    return re.sub(r"^(the|a|an)\s+", "", x, flags=re.I)


def theme_of(title: str, album: str = "") -> tuple[str, str] | None:
    """(name, kind) of what a song belongs to, or None. kind "soundtrack": its album is a game's, film's or
    show's soundtrack, or its title says "(from X)" -- name is the game ("Rocket League"). Otherwise a fan
    song's or meme's kind ("parody", "song", "rap", "freestyle") with what it is about: "Don't Mine at
    Night - Minecraft Parody" is ("Minecraft", "parody"), "#SpongebobChaseFreestyle" ("Spongebob", "freestyle")."""
    title, album = title or "", album or ""

    for s in (album, title):
        m = FROM_WORK.search(s)             # a single's album is its title: "Cookin (from GTAVI: The Album)"

        if m and _work_name(m.group(1)):
            return _work_name(m.group(1)), "soundtrack"

        if s is album and THEME_ALBUM.search(album) and _work_name(album):
            return _work_name(album), "soundtrack"

    for rx in FAN_TITLE:
        m = rx.search(title)

        if m:
            name = _fan_name(m.group(2), m.group(3).lower(), bool(m.group(1)))

            if name:
                return name, m.group(3).lower()

    for tag in re.findall(r"#(\w{6,})", title):
        parts = re.findall(r"[A-Z][a-z0-9]*|[a-z0-9]+", tag)

        if len(parts) >= 2 and parts[-1].lower() in FAN_KINDS and len(parts[0]) >= 4 \
                and parts[0].lower() not in GENERIC:
            return parts[0], parts[-1].lower()

    return None


def theme_query(theme: tuple[str, str] | None) -> str:
    """What a fan song's or meme's theme is searched by: "Minecraft parody"; "" for a soundtrack."""
    if not theme or theme[1] == "soundtrack":
        return ""

    return f"{theme[0]} {theme[1]}"


def _words(s: str) -> set[str]:
    s = unicodedata.normalize("NFKD", s or "").lower()
    s = re.sub(r"[\u0300-\u036f]", "", s)
    s = re.sub(r"['’‘ʼ`®™]", "", s)

    return set(re.findall(r"[^\W_]+", s))


def names_theme(t: dict, theme: str) -> bool:
    """Whether a song's title or album has every word of the theme's name: "Rocket League x Monstercat
    Vol. 7" names "Rocket League"."""
    want = _words(theme)

    return bool(want) and want <= _words(f"{t.get('name') or t.get('title') or ''} {t.get('album') or ''}")


def off_theme(t: dict, theme: tuple[str, str]) -> bool:
    """Whether a row of a fan-song search names the kind of song but not the theme: YouTube Music's
    "Spongebob freestyle" gave "FREESTYLE BEAT ('BOUNCE TO THIS FLOW')", an instrumental (2026-12-17).
    A row naming neither stays: YouTube matched the theme elsewhere (YourBoySponge, "Revenge")."""
    name, kind = theme
    said = _words(f"{t.get('name') or t.get('title') or ''} {t.get('album') or ''}")

    return bool(_words(kind) & said) and not names_theme(t, name)


def script(t: dict) -> str:
    """The writing system a song's title is in, else its artist's (language.script_of; kana with CJK):
    "봄날" by BTS is Hangul, though the name it is credited to is Latin."""
    s = LANG.script_of(t.get("name") or t.get("title") or "") \
        or LANG.script_of(t.get("sub") or t.get("artist") or "")

    return "cjk" if s == "kana" else s


def alphabets(anchor: dict | None) -> set[str] | None:
    """The writing systems a run from `anchor` keeps: Latin and the anchor's own. Josman's "Comme Toi"
    is Latin and came in through a junk radio (see junk); this keeps out another alphabet altogether."""
    if not anchor:
        return None

    return {"latin", "", script(anchor)}


@functools.lru_cache(maxsize=16384)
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


def song(t: dict) -> str:
    """"title|artist", as pick's banned, liked and heard songs are named."""
    return f"{title_of(t)}|{artist_of(t)}"


def history(rows: list[dict]) -> dict[str, tuple[float, int]]:
    """{song: (when last played, times played)} of the play log's rows; one left within 5 s is no play."""
    out: dict[str, tuple[float, int]] = {}

    for r in rows:
        if r.get("s", 0) >= 5:
            k = song(r)
            at, n = out.get(k, (0.0, 0))
            out[k] = (max(at, r.get("t", 0)), n + 1)

    return out


def resting(past: dict[str, tuple[float, int]], liked: set[str], now: float) -> set[str]:
    """The songs of `past` (history) played too lately to come back: REST_DAYS, a liked one LIKED_DAYS."""
    return {k for k, (at, _n) in past.items() if now - at < 86400 * (LIKED_DAYS if k in liked else REST_DAYS)}


def src_net(tally: dict, src: str) -> int:
    """Skips of a list's songs beyond those heard through; `tally` is {src: [skips, heard]}."""
    skips, heard = tally.get(src) or (0, 0)

    return max(0, skips - heard)


def fuse(lists: list[list[dict]], weights: list[float] | None = None, k: float = RRF_K,
         drop=None, names: list[str] | None = None) -> list[dict]:
    """Reciprocal rank fusion: a song scores w / (k + rank) in each list it is in, so songs
    several sources agree on lead. Matched by title|artist; the first copy is kept, with `_fused`,
    the smallest `_hop` of its copies, `_n`: how many lists have it, and given `names`, `_src`: the list it
    scored most in. Songs `drop(t)` leaves out are not ranked, so what a list still has to give keeps its top ranks."""
    first, score, hop, src, many = {}, {}, {}, {}, {}

    for n, lst in enumerate(lists):
        w = weights[n] if weights else 1.0
        seen, rank = set(), 0

        for t in lst:
            key = f"{title_of(t)}|{artist_of(t)}"

            if not title_of(t) or key in seen or (drop and drop(t)):
                continue

            seen.add(key)
            first.setdefault(key, t)

            many[key] = many.get(key, 0) + 1
            score[key] = score.get(key, 0.0) + w / (k + rank)

            if names and (key not in src or w / (k + rank) > src[key][1]):
                src[key] = (names[n], w / (k + rank))

            rank += 1
            if "_hop" in t:
                hop[key] = min(hop.get(key, t["_hop"]), t["_hop"])

    return [dict(first[x], _fused=score[x], _n=many[x], **({"_hop": hop[x]} if x in hop else {}),
                 **({"_src": src[x][0]} if x in src else {}))
            for x in sorted(score, key=lambda x: -score[x])]


def pick(cands: list[dict], n: int, seed_artist: str, heard_titles: set[str], heard_songs: set[str],
         banned: set[str], liked: set[str], favourite_artists: dict[str, float], wbw=lambda t: None,
         prefer_wbw: bool = True, rnd: random.Random | None = None,
         skipped_artists: dict[str, int] | None = None, theme: str = "",
         scripts: set[str] | None = None, backed: bool = False,
         past: dict[str, tuple[float, int]] | None = None) -> list[dict]:
    """Up to `n` songs out of `cands` (best source first), varied and new: songs played
    often (`past`, from history) lower, no other version of a heard title (`heard_titles` holds `keys`), banned keys left out,
    favourite artists nudged (with `backed`, only songs two lists have), songs naming the `theme`
    lifted, other alphabets than `scripts` left out."""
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

        if scripts is not None and script(t) not in scripts:
            continue

        seen_titles |= its

        fused = t.get("_fused")
        nudge = 1.0 if fused is None else 0.35      # fused: likes and habits tip, they do not lead
        score = -rank * 1.0 if fused is None else fused * FUSED
        themed = bool(theme) and names_theme(t, theme)

        if themed and not str(t.get("_src") or "").startswith("theme:"):
            score += THEME_NUDGE        # another list's Rocket League song; the theme's own list ranks its own

        # likes and habits only tip a song two lists have (or the theme names): a liked song far down
        # one list is not lifted into the run (likely how Don Toliver followed Rocket League, 2026-12-16)
        if not backed or fused is None or t.get("_n", 1) >= 2 or themed:
            score += nudge * 6.0 * favourite_artists.get(who, 0.0)
            if key in liked:
                score += nudge * 8.0

        k = wbw(t)

        if prefer_wbw and k in ("l", "n"):
            score -= nudge * 6.0

        score -= SKIP_STEP * skipped.get(who, 0)
        if past and key in past:
            score -= PLAYED_STEP * math.log2(1 + past[key][1])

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
