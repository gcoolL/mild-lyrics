"""How good a document is: how finely it is timed, what is missing from it, and whether it
is this song's. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import functools
import re

import lyric_doc as SL
import offload

RANK = {"none": 0, "static": 1, "line": 2, "syllable": 3}


def _items(doc: dict) -> list[dict]:
    """A document's lines, whichever key this one filed them under."""
    for k in ("Content", "Lines"):
        v = (doc or {}).get(k)

        if isinstance(v, list) and v:
            return [i for i in v if isinstance(i, dict)]

    return []


def _line_end(item: dict) -> float | None:
    """End time in seconds, the group's if the line itself carries none."""
    for src in (item, item.get("Lead") if isinstance(item, dict) else None):
        if isinstance(src, dict) and isinstance(src.get("EndTime"), (int, float)):
            return float(src["EndTime"])

    return None


def _lead_syls(item) -> list:
    """The syllables of a line's lead voice, or []."""
    lead = (item or {}).get("Lead")

    return (lead.get("Syllables") or []) if isinstance(lead, dict) else []


def _are_times(*values) -> bool:
    """Whether every one of these is a time, none of them missing."""
    return all(isinstance(v, (int, float)) for v in values)


WORDED_SHARE = 0.5


def quality(body) -> str:
    """What we actually have, judged by the data rather than the Type field:
    word timing only when most lines carry timed syllables."""
    doc = SL.payload(body or {})
    items = next(
        (doc[k] for k in ("Content", "Lines") if isinstance(doc.get(k), list) and doc[k]), []
    )
    items = [i for i in items if isinstance(i, dict)]

    if not items:
        return "none"

    worded = sum(
        1 for item in items
        if isinstance(item.get("Lead"), dict)
        and any(isinstance(y, dict) and isinstance(y.get("StartTime"), (int, float))
                for y in item["Lead"].get("Syllables") or [])
    )

    if worded >= WORDED_SHARE * len(items):
        return "syllable"

    if any(SL.line_start(i) is not None for i in items):
        return "line"

    return "static" if any((SL.line_text(i) or "").strip() for i in items) else "none"


BLEND_SHORT = 0.85
BLEND_SAME_WORDS = 0.85
STRAY_SHARE = 0.2
STRAY_MIN = 8
STRAY_ENGLISH = 0.25     # common-word share past which a Latin base is English, not romaji
STRAY_ENGLISH_WORDS = frozenset(
    "the you i and my me your it is that in of we be im dont its on all this what with just love "
    "know cant so but for when like can now oh baby wanna want never got gonna yeah".split())
_STRAY_TOK = re.compile(r"[぀-ヿ㐀-鿿가-힯]|[^\W_]+")


def _word_pairs(doc) -> tuple[set, bool]:
    """A document's consecutive word pairs (a CJK character is a word), and
    whether it is mostly CJK."""
    words = [w.lower() for i in _items(SL.payload(doc or {}))
             for w in _STRAY_TOK.findall(SL.line_text(i) or "")]
    cjk = sum(1 for w in words if len(w) == 1 and ord(w) >= 0x3040)

    return {tuple(words[k:k + 2]) for k in range(len(words) - 1)}, 2 * cjk > len(words)


def other_song(doc, ref, native: bool = False) -> bool:
    """Whether doc carries some other song's words than ref: under STRAY_SHARE
    of word pairs shared. Never on a few words; across scripts only where ref is
    `native` (Spicy's: never romaji). See the 2026-10-22 wrong-song section of
    docs/notes/mild-lyrics/lyric_sources.md."""
    if not isinstance(doc, dict) or not isinstance(ref, dict):
        return False

    (a, a_cjk), (b, b_cjk) = _word_pairs(doc), _word_pairs(ref)
    least = min(len(a), len(b))

    if least < STRAY_MIN or len(a & b) >= STRAY_SHARE * least:
        return False

    if native or a_cjk == b_cjk:
        return True

    return a_cjk and _english_against(a, b, ref)


def _english_against(a: set, b: set, ref) -> bool:
    """Whether a mostly-CJK answer's pairs `a` cannot be romaji's of base `ref`:
    the base reads as English and the answer's Latin lines are not in it (2026-11-02 note)."""
    words = [w for i in _items(SL.payload(ref)) for w in _STRAY_TOK.findall((SL.line_text(i) or "").lower())]

    if sum(w in STRAY_ENGLISH_WORDS for w in words) < STRAY_ENGLISH * len(words):
        return False

    latin = {p for p in a if not any(len(w) == 1 and ord(w) >= 0x3040 for w in p)}

    return len(latin) < STRAY_MIN or len(latin & b) < STRAY_SHARE * len(latin)


def _said(doc) -> str:
    """Every letter a document actually sings, punctuation and spacing gone."""
    return "".join(_key(SL.line_text(i)) for i in _items(SL.payload(doc or {})))


def _short_of(a: str, b: str) -> bool:
    """_shorter on the two documents' letters only, so it can run in another
    process (see offload). Same opcodes as before."""
    from difflib import SequenceMatcher

    if not a or not b or len(a) >= len(b):
        return False

    ops = SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
    shared = sum(i2 - i1 for tag, i1, i2, _j1, _j2 in ops if tag == "equal")

    if shared < BLEND_SAME_WORDS * len(a):
        return False

    absent = max((j2 - j1 for tag, _i1, _i2, j1, j2 in ops if tag != "equal"),
                 default=0)

    return absent > (1 - BLEND_SHORT) * len(b)


def _shorter(blend, donor) -> bool:
    """Whether the blend's words miss a real part of the song: the same lyric,
    with one unbroken donor stretch over BLEND_SHORT missing."""
    return offload.call(_short_of, _said(blend), _said(donor))


BLEND_THIN = 0.35


def _thinner(blend, donor) -> bool:
    """Whether the blend leaves a materially larger share of lines untimed:
    without words, or without even a start (an unsynced base the donor
    merges two lines at a time, as on Encore Dance)."""

    def share(doc, timed):
        items = _items(SL.payload(doc or {}))

        if not items:
            return 0.0

        return sum(1 for i in items if timed(i)) / len(items)

    worded = lambda i: bool((i.get("Lead") or {}).get("Syllables"))   # noqa: E731
    started = lambda i: isinstance(SL.line_start(i), (int, float))    # noqa: E731

    return any(share(donor, t) - share(blend, t) >= BLEND_THIN
               for t in (worded, started))


NO_WORDS = re.compile(
    r"纯音乐|純音樂|请您?欣赏|請您?欣賞|此歌曲为没有填词|沒有填詞|无歌词|暫無歌詞|暂无歌词|"
    r"为DJ歌曲|為DJ歌曲|"
    r"^\W*instrumental(?:\s+only)?\W*$|^\W*no lyrics\W*$|"
    r"^\W+$", re.I)


def _instrumental(items: list[dict]) -> bool:
    """Whether this document is only a "no words" note (纯音乐，请欣赏, a lone ♪):
    three lines at most, one saying it."""
    if not items or len(items) > 3:
        return False

    text = " ".join(SL.line_text(i) or "" for i in items).strip()

    return bool(text) and bool(NO_WORDS.search(text))


def wordless(doc) -> bool:
    """Whether any provider's answer is only the note that there are no words."""
    return isinstance(doc, dict) and _instrumental(_items(doc))


# How far either side of its own lines a document counts as singing, for
# _gapped: lines meet with a breath between them, and two transcriptions of
# one chorus do not split it at the same instants. 1s held Beat It's Apple
# copy whole against Musixmatch, QQ Music and Kugou; 2s also hid a section of
# one-second lines (test_fetcher's) that really was missing.
GAP_PAD = 1.0


def _spans(doc) -> list | None:
    """(start, end, letters) for each line, or None where a line has no time
    -- a static lyric says nothing about where it is silent."""
    out = []

    for i in _items(SL.payload(doc or {})):
        lead = i.get("Lead") or {}
        s, e = lead.get("StartTime", i.get("StartTime")), lead.get("EndTime", i.get("EndTime"))

        if s is None or e is None:
            return None

        out.append((float(s), float(e), len(_key(SL.line_text(i)))))

    return out


def _gapped(doc, full) -> bool:
    """Whether `doc` is silent where `full` sings a section's worth of letters,
    by letters and, where both have clocks, by time."""
    mine, theirs = _spans(doc), _spans(full)

    if not mine or not theirs:
        return True

    lost = sum(n for s, e, n in theirs
               if not any(a - GAP_PAD <= (s + e) / 2 <= b + GAP_PAD
                          for a, b, _n in mine))

    return lost > (1 - BLEND_SHORT) * sum(n for _s, _e, n in theirs)


@functools.lru_cache(maxsize=8192)
def _key(s: str) -> str:
    """A line reduced to its letters and digits, for comparing by text; cached
    (8192), since the matching loops ask the same strings repeatedly."""
    return "".join(c for c in (s or "").lower() if c.isalnum())
