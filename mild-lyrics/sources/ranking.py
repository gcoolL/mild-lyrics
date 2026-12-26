"""Which sources and blends there are, what is switched on, and in what order they come.
Read BASE_ON, BASE_SHUT, SYNC_OFF and SYNC_ORDER through the module: they are given new
values. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

from .judging import quality, RANK

BASE_WORDS = {"apple": "Apple Music", "bini": "Apple Music",
              "amll": "amll-ttml-db", "unison": "Unison",
              "kugou": "Kugou",
              "netease": "NetEase", "lrclib": "LRCLIB",
              "genius": "Genius"}


BASE_FROM = ("bini", "lrclib", "genius")
BASE_KEY = {"bini": "blend_base_apple", "lrclib": "blend_base_lrclib",
            "genius": "blend_base_genius"}
BASE_ON = set(BASE_FROM)
BASE_SHUT: set = set()


ALL_BASES = ",".join(BASE_FROM)


def set_bases(on, shut=()) -> None:
    """Which of BASE_FROM a blend may take its lines from; `shut` ones, and lrc.red's model
    ("lrcmodel") where Apple has nothing, count only when already in hand."""
    global BASE_ON, BASE_SHUT

    BASE_ON = {n for n in on if n in BASE_FROM}
    BASE_SHUT = {n for n in shut if n in (*BASE_FROM, "lrcmodel")}


def bases_key() -> str:
    """BASE_ON as a stored answer remembers it. See fallback."""
    return ",".join(n for n in BASE_FROM if n in BASE_ON)


SRC_PARTS = {"spicy": ["spicy"], "apple": ["bini"], "amll": ["amll"],
             "unison": ["unison"], "qq": ["qq"],
             "netease": ["netease"], "kugou": ["kugou"], "kuwo": ["kuwo"],
             "lrcmodel": ["lrcmodel"],
             "lrclib": ["lrclib"],
             "genius": ["genius"]}
BLENDS = {"blend": ("apple", "qq"), "kublend": ("apple", "kugou"),
          "neblend": ("apple", "netease"),
          "triblend": ("apple", "netease", "qq"),
          "kutriblend": ("apple", "netease", "kugou"),
          "kwblend": ("apple", "kuwo"),
          "kwtriblend": ("apple", "netease", "kuwo")}
BLEND_OF = "apple"
BLEND_KEY = {"blend": "blend_qq", "kublend": "blend_kugou",
             "neblend": "blend_netease", "triblend": "blend_ne_qq",
             "kutriblend": "blend_ne_kugou",
             "kwblend": "blend_kuwo", "kwtriblend": "blend_ne_kuwo"}
PROVIDER_SRC = {p: n for n, parts in SRC_PARTS.items() for p in parts}

PROVIDER_SRC.update({b: BLEND_OF for b in BLENDS})

WAS_SRC = {"bini": "apple", "blend": "apple",
           "kublend": "apple", "neblend": "apple", "triblend": "apple"}


SOURCES = ["spicy", "apple", "amll", "unison", "netease",
           "kugou", "qq", "kuwo", "lrcmodel", "lrclib", "genius"]

# Settings ▸ Sources ▸ Syncs: each source's word-by-word ("@w"), line-by-line ("@l") and
# unsynced ("@u") answers, switched on or off and ordered within their sync. Quality still
# outranks the order (any word sync beats any line sync); the order decides between answers
# timed alike. Blends are not in it (the Blends tab governs blends).
SYNC_OF = {"syllable": "w", "line": "l", "static": "u"}
SRC_SYNCS = {"spicy": "wlu", "apple": "wlu", "amll": "wl", "unison": "wlu", "netease": "wlu",
             "kugou": "w", "qq": "wu", "kuwo": "wu", "lrcmodel": "w", "lrclib": "wlu",
             "genius": "u"}
SYNC_OFF: set = set()
# Entries the extended list starts with switched off (the simple list applies no Syncs,
# so there they are on): LRCLIB's word syncs are machine-aligned, ~200 ms off a word
# (2026-12-17 notes), and any word sync outranks every line sync.
SYNC_START_OFF = {"lrclib@w"}
SYNC_ORDER: list = []                 # [] = word entries, then line entries, in the sources' order


def sync_entries(order) -> list:
    """Every "source@w/l/u" entry, word entries first, each in the sources' `order`."""
    return [f"{n}@{k}" for k in "wlu" for n in order if k in SRC_SYNCS.get(n, "")]


def set_syncs(off=(), order=()) -> None:
    """Which syncs are refused, and the order within a sync ([] = the sources' order)."""
    global SYNC_OFF, SYNC_ORDER

    SYNC_OFF = {str(x) for x in off}
    SYNC_ORDER = [str(x) for x in order]


def syncs_key() -> str:
    """The sync rules as a stored answer remembers them; "" while left as they come."""
    if not SYNC_OFF and not SYNC_ORDER:
        return ""

    return ",".join(sorted(SYNC_OFF)) + "|" + ",".join(SYNC_ORDER)


def sync_entry(name: str, doc) -> str:
    """The Syncs entry a provider's answer falls under, or "" (a blend, or empty)."""
    k = SYNC_OF.get(quality(doc) if doc else "none")

    if not k or name in BLENDS:
        return ""

    return f"{PROVIDER_SRC.get(name, name)}@{k}"


def sync_off(name: str, doc) -> bool:
    """Whether this answer's source and sync are switched off in Syncs."""
    e = sync_entry(name, doc)

    return bool(e) and e in SYNC_OFF


def sync_place(name: str, rank: int, fallback: float) -> float:
    """Where an answer of this rank from this provider sits in the Syncs order (lower
    wins a tie); `fallback` (its place in the walk) while the order is left alone.
    A blend sits just above the first of its donors' word entries, as in provider_order."""
    if not SYNC_ORDER:
        return fallback

    k = {RANK["syllable"]: "w", RANK["line"]: "l", RANK["static"]: "u"}.get(rank, "")

    if name in BLENDS:
        at = [SYNC_ORDER.index(f"{p}@w") for p in BLENDS[name]
              if p != BLEND_OF and f"{p}@w" in SYNC_ORDER]

        return min(at) - 0.5 if at and k == "w" else len(SYNC_ORDER) + fallback

    e = f"{PROVIDER_SRC.get(name, name)}@{k}"

    return SYNC_ORDER.index(e) if e in SYNC_ORDER else len(SYNC_ORDER) + fallback


def ahead_of(src: str, have: str, order: list) -> list:
    """The providers ranked above `src` for a document of quality `have` (see fallback's
    `ahead`): the walk order before it, or the Syncs order when one is set."""
    plain = order[:order.index(src)] if src in order else []
    k = SYNC_OF.get(have)

    if not SYNC_ORDER or not k or f"{src}@{k}" not in SYNC_ORDER:
        return plain

    above = {e.split("@")[0] for e in SYNC_ORDER[:SYNC_ORDER.index(f"{src}@{k}")] if e.endswith("@" + k)}

    return [n for n in order if (n in BLENDS and n in plain) or
            (n not in BLENDS and PROVIDER_SRC.get(n, n) in above)]


def blend_rank(order: list, name: str) -> tuple:
    """Where a blend sits, from the ranking of its timing donor; a filler wins
    a tie and breaks what is left of it."""
    uses = [u for u in BLENDS[name] if u != BLEND_OF]
    at = [order.index(u) if u in order else len(order) for u in uses]

    return (at[0], -len(at), at[1:])


def blend_order(order: list) -> list:
    """Every blend, in the order that ranking puts them in."""
    return sorted(BLENDS, key=lambda b: blend_rank(order, b))


def provider_order(order: list, on, blend_on=None) -> list:
    """The providers in source-ranking order, each source expanded; a blend
    goes just above the highest-ranked source it borrows from. Only donors
    must be on."""
    blend_on = blend_on or (lambda _b: True)
    live = [b for b in blend_order(order)
            if blend_on(b) and all(on(u) for u in BLENDS[b] if u != BLEND_OF)]
    homes: dict[str, list] = {}

    for b in live:
        donors = [u for u in BLENDS[b] if u != BLEND_OF and u in order]
        home = min(donors, key=order.index) if donors else BLEND_OF

        homes.setdefault(home, []).append(b)

    out = []

    for name in order:
        if not on(name):
            continue

        out += homes.get(name, [])
        out += SRC_PARTS.get(name, [])

    return out


def carried(order: list) -> list:
    """A saved running order with sources it predates placed behind their
    SOURCES neighbours (a typed --src-order is not touched)."""
    out = [n for n in order if n in SOURCES]

    for name in SOURCES:
        if name in out:
            continue

        at = len(out)

        for prev in reversed(SOURCES[:SOURCES.index(name)]):
            if prev in out:
                at = out.index(prev) + 1

                break

        out.insert(at, name)

    return out
