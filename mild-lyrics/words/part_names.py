"""What the parts of a song are called: the names Apple Music files its lyrics
under, and how other places write them. Notes: docs/notes/mild-lyrics/words/part_names.md."""

from __future__ import annotations

import re
import unicodedata

NAMES = ("Intro", "Verse", "Pre-Chorus", "Chorus", "Post-Chorus", "Refrain",
         "Bridge", "Instrumental", "Outro")
NONE = "No part"
MOST = 40                       # characters in a name

# Other words for the same parts, as they are headed in other languages; accents
# do not count. A chorus word with one of _BEFORE or _AFTER on the front is the
# part before or after it.
_ALSO = {
    "Intro": """introduction introducción introdução introduzione introductie
        einleitung giriş интро вступление вступ εισαγωγή イントロ 前奏 인트로
        전주 פתיחה""",
    "Verse": """couplet strophe strofa strofe strofă verso vers verze versszak
        zwrotka sloka säkeistö куплет κουπλέ バース ヴァース aメロ 벌스 主歌
        בית""",
    "Pre-Chorus": "bメロ 導歌 导歌 預副歌 预副歌",
    "Chorus": """hook coro estribillo ritornello refrein refrão refren refrén
        refräng refreng omkvæd kertosäe nakarat reff припев приспів ρεφρέν
        コーラス サビ ラスサビ 大サビ 후렴 후렴구 코러스 훅 副歌 điệpkhúc
        פזמון""",
    "Bridge": """puente pont ponte brug brücke brygga silta punte köprü бридж
        γέφυρα ブリッジ cメロ 브릿지 브리지 橋段 桥段 גשר""",
    "Instrumental": "solo 間奏 间奏 간주",
    "Outro": "çıkış аутро концовка アウトロ 後奏 아웃트로 尾奏",
}
_BEFORE = "pre przed před перед пред プレ 프리 tiền προ".split()
_AFTER = "post pos após пост ポスト 포스트 hậu".split()
# What a word means only in one language's lyrics.
_THERE = {"de": {"part": "Verse", "refrain": "Chorus"},
          "fr": {"refrain": "Chorus"}, "nl": {"refrain": "Chorus"}}
# Nothing a label would take for markup, nor anything unseen.
_CONTROL = re.compile(r"[<>\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2066-\u2069]")
_COUNT = re.compile(r"\s*(?:\(?[x×]?\s*\d+\s*[x×]?\)?|\b[IVX]{1,4}|\b[A-D])\s*$")


def _bare(text: str) -> str:
    """Letters and digits only, without case or accents."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold())
                   if c.isalnum())


_KNOWN = {_bare(n): n for n in NAMES}

_KNOWN.update({_bare(w): name for name, words in _ALSO.items()
               for w in words.split()})

_CHORUS = {w for w, name in _KNOWN.items() if name in ("Chorus", "Refrain")}


def _one(bare: str, lang: str = "") -> str:
    """The name one bare word stands for, or ""."""
    got = _THERE.get(lang, {}).get(bare) or _KNOWN.get(bare)

    if got:
        return got

    for fronts, name in ((_BEFORE, "Pre-Chorus"), (_AFTER, "Post-Chorus")):
        for front in map(_bare, fronts):
            if bare.startswith(front) and bare[len(front):] in _CHORUS:
                return name

    return ""


def clean(text) -> str:
    """A name as it is kept: Apple's PreChorus is written Pre-Chorus, and
    anything not known stays as it came."""
    text = " ".join(_CONTROL.sub("", str(text or "")).split())[:MOST].strip()
    bare = _bare(text)

    return next((n for n in NAMES if _bare(n) == bare), text)


def known(label, lang: str = "", loose: bool = True) -> str:
    """The name for a heading's label ("Verse 2", "Hook", "Couplet 1"), or ""
    when it says none of them. `lang`: what the song is sung in, if known;
    `loose`: a name with other words around it counts too."""
    label = " ".join(_CONTROL.sub("", str(label or "")).split())
    short = _COUNT.sub("", label)
    got = _one(_bare(label), lang) or _one(_bare(short), lang)

    if got or not loose or len(label) > MOST:
        return got

    # "Final Chorus", "Guitar Solo / Outro": the first one it names, "Pre
    # Chorus" read as one.
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", short))

    for i, word in enumerate(words):
        got = _one(_bare("".join(words[i:i + 2])), lang) or _one(_bare(word), lang)

        if got:
            return got

    return ""


def named(label, lang: str = "") -> str:
    """The name for a label that is a heading for certain: its own words when
    they are short, "" for a sentence."""
    got = known(label, lang)

    if got:
        return got

    text = clean(_COUNT.sub("", str(label or "")))

    return text if len(text) <= 24 and not re.search(r"[\"“”„«»?]", text) else ""


def heading(row: str, more=(), lang: str = "") -> str | None:
    """What a row of text heads: "[Verse 1: Artist]" is "Verse", "[No part]"
    is "", and None is a row that is words. `more`: names in use already,
    which may be anything."""
    m = re.fullmatch(r"\[([^\[\]]+)\]", str(row or "").strip())

    if m is None:
        return None

    whole = clean(m.group(1))

    if whole.lower() == NONE.lower():
        return ""

    if whole in more:
        return whole

    label = m.group(1).split(":", 1)[0]

    # Only what is a heading and nothing else: "[Chorus of angels singing]"
    # may be what somebody sings.
    return known(label, lang, len(label.split()) <= 3) or None
