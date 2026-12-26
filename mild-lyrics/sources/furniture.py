"""Lines nobody sings, taken out of what a service sends: title cards, credits, section
headers, translations."""

from __future__ import annotations

import collections
import re

import lyric_doc as SL

from .judging import _items, _line_end
from .names import (
    BRACKETED, NAMES_APART, _norm, _same_artist, _same_song, _unaccented, _who,
)

NE_CREDIT = re.compile(
    r"^\s*(?:"
    r"[一-鿿]{0,6}?(?:作词|作曲|编曲|制作|出品|监制|录音|混音|母带|吉他|贝斯"
    r"|鼓|键盘|和声|弦乐|人声|策划|统筹|发行|工程师|演奏|词|曲)[一-鿿]{0,2}?"
    r"|lyric(?:s|ist)?|compos(?:ed|er|ition)|writ(?:ten|er)|music"
    r"|arrang(?:ed|er|ement)|produc(?:ed|er|tion)|mix(?:ed|ing)?|talkbox|rap"
    r"|master(?:ed|ing)?|record(?:ed|ing)?|vocals?|performed|engineer(?:ed)?"
    r"|backing vocals?|guitars?|bass|drums|keyboards?|strings?|piano"
    r")\s*(?:by)?\s*[:：]"
    # NetEase writes credits as "Role : Name"; matched by that shape (credits
    # only, over 79653 cached lines).
    r"|^\s*[^\W\d_][\w&/'’.\- ]{0,38}?\s[:：]\s*\S"
    # And the studio line that closes such a run, which has no colon.
    r"|^\s*(?:recorded|mixed|mastered|engineered|published|administered)"
    r"\s+(?:at|by|in)\b|^\s*[℗©]", re.I)
NE_WROTE = re.compile(
    r"^\s*(作词|作曲|词|曲|lyric(?:s|ist)?|compos(?:ed|er|ition)|writ(?:ten|er)|music)"
    r"\s*(?:by)?\s*[:：]\s*(.+)$", re.I)
SECTION_HEAD = re.compile(
    r"^\s*[\[［【(（<]\s*(?:verse|chorus|pre-?chorus|post-?chorus|bridge|intro"
    r"|outro|hook|drop|refrain|interlude|break(?:down)?|build-?up|instrumental"
    r"|solo|rap|skit|副歌|主歌|间奏|前奏|尾奏|桥段|说唱|念白)\b[^\]］】)）>]{0,40}"
    r"[\]］】)）>]\s*$"
    r"|^\s*(?:verse|chorus|pre-?chorus|post-?chorus|bridge|intro|outro|hook"
    r"|refrain|interlude|副歌|主歌|间奏|前奏|尾奏)(?:\s*\d+)?\s*[:：]?\s*$", re.I)
EDGE_CREDIT = re.compile(
    r"^\s*[一-鿿]{1,6}\s*[:：]\s*\S|^\s*(?:OP|SP|ISRC)\s*[:：]"
    # Kuwo's English credits: "Co-Producer：Name", "Vocals Produced by：Name".
    r"|^\s*[^\W\d_][\w&/'’.\- ]{0,38}?\s*：\s*\S|^.{0,40}\bby\s*[:：]"
    r"|^.{0,30}\b(?:title|writer|publisher|lyrics?|composer|arranger|producer"
    r"|vocals?|programming|engineer|mix|master)\s*[:：]"
    r"|未经.{0,24}许可|著作权|版权所有|版权声明|不得.{0,12}(?:翻唱|翻录|使用)"
    r"|TME享有|本歌曲|本作品", re.I)
MACHINE_MADE = re.compile(r"TME\s*AI|AI\s*技术生成", re.I)   # "本字幕由TME AI技术生成": heard, not written
EDGE_REACH = 8
SCRIPT_OF = (("ko", re.compile(r"[가-힣ᄀ-ᇿ㄰-㆏]")),
             ("ja", re.compile(r"[぀-ヿㇰ-ㇿｦ-ﾟ]")),
             ("zh", re.compile(r"[㐀-䶿一-鿿\uf900-\ufaff]")),
             ("latin", re.compile(r"[^\W\d_]")))
SUNG_UNIT = re.compile(r"[가-힣ᄀ-ᇿ㄰-㆏぀-ヿㇰ-ㇿｦ-ﾟ㐀-䶿一-鿿\uf900-\ufaff]|[A-Za-zÀ-ɏ']+")
SQUEEZED = 0.06


def _script(text: str) -> str:
    """The writing a line is in: ko, ja, zh, latin, or "" for none."""
    for name, pat in SCRIPT_OF:
        if pat.search(text):
            return name

    return ""


def _squeezed(items: list[dict], i: int) -> bool:
    """Whether line i goes by faster than anybody sings, under SQUEEZED a
    syllable -- or, line-timed, shares its stamp with the line before it."""
    it = items[i]
    syls = [y for y in ((it.get("Lead") or {}).get("Syllables") or [])
            if isinstance(y.get("StartTime"), (int, float))
            and isinstance(y.get("EndTime"), (int, float))]
    at = it.get("StartTime")

    if syls:
        span = max(y["EndTime"] for y in syls) - min(y["StartTime"] for y in syls)
    elif isinstance(at, (int, float)):
        was = items[i - 1].get("StartTime") if i else None

        if isinstance(was, (int, float)) and abs(was - at) < 0.01:
            return True

        later = [n["StartTime"] for n in items[i + 1:]
                 if isinstance(n.get("StartTime"), (int, float)) and n["StartTime"] > at]
        end = later[0] if later else it.get("EndTime")

        if not isinstance(end, (int, float)):
            return False

        span = end - at
    else:
        return False

    n = max(len(syls), len(SUNG_UNIT.findall(SL.line_text(it) or "")))

    return n >= 2 and span / n < SQUEEZED


def _translations(items: list[dict]) -> set:
    """Indexes of translation lines filed between the sung ones, if this
    document has them. See the 2026-10-17 section of lyric_sources.md."""
    said = [_script(SL.line_text(it) or "") for it in items]
    turns = [i for i in range(1, len(items))
             if said[i] and said[i - 1] and said[i] != said[i - 1]]
    fast = [i for i in turns if _squeezed(items, i)]

    if len(fast) < 3:
        return set()

    into = collections.Counter(said[i] for i in fast).most_common(1)[0][0]
    sung = collections.Counter(said[i - 1] for i in fast).most_common(1)[0][0]
    pairs = {i for i in turns if said[i] == into and said[i - 1] == sung}

    if len(pairs & set(fast)) < 3 or len(pairs & set(fast)) * 4 < len(pairs):
        return set()

    return pairs


def _furniture(items: list[dict], title: str, artist: str) -> list[dict]:
    """Kugou/NetEase/QQ lines nobody sings, taken out: the "title - artist"
    card at the top, credit runs at either edge, section headers, and
    translations filed as lines of their own. A TME AI transcription is all
    taken out: on instrumentals it hears "啦啦啦" and "The yeah"."""

    def text(it):
        return (SL.line_text(it) or "").strip()

    if any(MACHINE_MADE.search(text(it)) for it in items[:EDGE_REACH]):
        return []

    def card(t):
        for name in {title, BRACKETED.sub("", title)}:
            if _norm(t) in (_norm(f"{artist}{name}"), _norm(f"{name}{artist}")):
                return True

        head, sep, tail = t.rpartition(" - ")

        # An exact title stands without the byline: Kugou bills TK from
        # 凛として時雨 as "TK from 凛冽时雨", which no name rule ties to ours.
        return bool(sep) and any(
            _who(b) and _same_song(a, title) and (
                _same_artist(b, artist)[1] or _norm(a) == _norm(title))
            for a, b in ((head, tail), (tail, head)))

    def credit(t):
        return bool(NE_CREDIT.match(t) or EDGE_CREDIT.search(t))

    items = [it for it in items if not SECTION_HEAD.match(text(it))]
    dropped = _translations(items)
    items = [it for i, it in enumerate(items) if i not in dropped]
    lo = 0

    while lo < min(len(items), EDGE_REACH) and (
            credit(text(items[lo])) or (title and card(text(items[lo])))):
        lo += 1

    hi = len(items)

    while hi > max(lo, len(items) - EDGE_REACH) and credit(text(items[hi - 1])):
        hi -= 1

    return items[lo:hi]


QQ_SAYS = re.compile(r"^\s*(.+?)\s*[:：]\s*$")


def _qq_head(items: list[dict], name: str, artist: str,
             wrote: list[str] | None = None) -> list[dict]:
    """QQ's furniture taken out: the title card recognised by shape, and
    speaker labels naming someone credited (byline or `wrote`)."""
    while items:
        text = (SL.line_text(items[0]) or "").strip()
        head, sep, tail = text.rpartition(" - ")

        if not (sep and _who(tail) and _same_song(head, name)
                and _same_artist(tail, artist)[1]):
            break

        items = items[1:]

    who = set(_who(artist)) | {_norm(_unaccented(n)) for n in (wrote or []) if _norm(n)}
    out = []

    for it in items:
        said = QQ_SAYS.match(SL.line_text(it) or "")
        names = _who(said.group(1)) if said else []

        if names and all(n in who for n in names):
            continue

        out.append(it)

    return out


UNSINGABLE = 25.0
PARTICLES = {"de", "van", "der", "den", "von", "la", "le", "du", "di", "da",
             "dos", "el", "bin", "al", "and", "of"}


def _names_shaped(text: str) -> bool:
    """Whether this reads as a list of people rather than a line of a song.

    Names are capitalised and lyrics are not, which is the whole test. Two
    words at least, so a one-word shout does not qualify, and the particles
    that live inside real names -- de, van, der -- are allowed to stay small.
    """
    words = [w for w in re.split(r"[^\w'’-]+", text or "") if w]

    if len(words) < 2:
        return False

    return all(w.lower() in PARTICLES or (w[:1].isupper() and not w.isupper())
               or w.isdigit() for w in words)


def _no_credit_head(doc: dict, wrote: list) -> dict:
    """Drop a leading line that is a credit, not a lyric: it equals the known
    writers, or is unsingably fast and capitalised like names."""
    items = _items(SL.payload(doc))

    if len(items) < 2:
        return doc

    names = {_norm(w) for w in wrote if _norm(w)}
    cut = 0

    for it in items[:2]:
        text = (SL.line_text(it) or "").strip()

        if not text:
            break

        parts = [_norm(x) for x in NAMES_APART.split(text) if x.strip()]
        theirs = bool(names) and bool(parts) and all(p in names for p in parts)
        timed = bool(((it.get("Lead") or {}).get("Syllables")))
        s, e = SL.line_start(it), _line_end(it)
        fast = (timed and isinstance(s, (int, float)) and isinstance(e, (int, float))
                and e > s and len(text) / (e - s) > UNSINGABLE
                and _names_shaped(text))

        if not (theirs or fast):
            break

        cut += 1

    if not cut or cut >= len(items):
        return doc

    doc = dict(doc)
    doc["Lines" if "Lines" in doc else "Content"] = items[cut:]

    return doc
