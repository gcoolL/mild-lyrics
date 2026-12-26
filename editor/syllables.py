"""Cutting a word into sung pieces: `learned` (split_model, English), `sung` (the
project's own rule, with Dutch rules of its own) or `hyphen` (Liang patterns via
pyphen). Pieces always rejoin. Notes: docs/notes/editor/syllables.md."""

from __future__ import annotations

import functools
import re
import unicodedata

import lyric_doc as SL       # noqa: E402

METHODS = [
    ("learned", "Learned — from hand-split songs",
     "English: may-be, what-e-ver. A word can have several right ways. Other "
     "languages use Sung."),
    ("sung", "Sung — this project's own rule",
     "A single consonant opens the next syllable: ne-ver, wai-tin'. Dutch has "
     "its own rules: zee-ën, ou-de."),
    ("hyphen", "Hyphenation — the patterns AMLL uses",
     "Made for print, so nev-er and want-ed. Best for languages Sung doesn't "
     "know."),
]
DEFAULT_LANG = "en_US"

# How a script other than the Latin alphabet is cut -- Japanese, Chinese,
# Korean, Cyrillic, Greek: the scripts a reading is written for. The two
# rules above are about where a LATIN word comes apart and have nothing to
# say about these, so they get a choice of their own.
UNITS = [
    ("syllable", "By syllable",
     "A piece per syllable as it would be sung in English: Japanese kana "
     "keep ん, っ, ー and a long vowel or diphthong on the syllable they "
     "close (きょう, がっ|こう, せん|せい, 会い|たい); a kanji, a hanzi, a "
     "hangul block each; Cyrillic and Greek by their vowels."),
    ("mora", "By mora",
     "As above, but Japanese a kana at a time (with only the small kana and "
     "ー on the one before): きょ|う, が|っ|こ|う. The beat Japanese is sung "
     "on, and how the hand-timed amll-ttml-db files are mostly cut."),
    ("word", "By word",
     "A piece per word. Japanese is found by pykakasi, with a word's endings "
     "and the particles after it kept on it (君の, 聞こえる); Chinese by "
     "jieba where it is installed, and by the phrases pypinyin knows where "
     "it is not; Korean, Cyrillic and Greek at their spaces."),
]


def available() -> bool:
    """Whether hyphenation can be offered at all on this machine."""
    try:
        import pyphen                                   # noqa: F401

        return True
    except Exception:
        return False


@functools.lru_cache(maxsize=8)
def _dic(lang: str):
    import pyphen

    return pyphen.Pyphen(lang=lang)


# Not hyphenation languages: picking one says how the song's own script is
# read (kanji as Japanese or as Chinese). Latin words fall back to English.
SCRIPT_LANGS = ("ja", "zh", "ko")


def languages() -> list[str]:
    try:
        import pyphen

        have = sorted(pyphen.LANGUAGES)
    except Exception:
        have = [DEFAULT_LANG]

    return have + [c for c in SCRIPT_LANGS if c not in have]


@functools.lru_cache(maxsize=256)
def language_name(code: str) -> str:
    """"German (Austria)" for de_AT, from Qt's own locale tables."""
    from PyQt6.QtCore import QLocale

    loc = QLocale(code)
    name = QLocale.languageToString(loc.language())

    if loc.language() == QLocale.Language.C or not name:
        return code

    if "_" in code:
        tail = code.split("_", 1)[1]
        where = (QLocale.scriptToString(loc.script()) if tail.istitle()
                 and len(tail) == 4 else QLocale.territoryToString(loc.territory()))

        if where:
            name += f" ({where})"

    return name


# ----------------------------------------------------- corrections kept
def bare_pieces(word: str, pieces: list[str]) -> list[str] | None:
    """`pieces` re-cut as a split of `word` without its surrounding
    punctuation; cuts inside the punctuation are dropped."""
    head, core, _tail = SL.peel(word)
    joined = "".join(pieces)

    if not core or len(joined) != len(word):
        return None

    lo, hi = len(head), len(head) + len(core)
    cuts, at = [], 0

    for p in pieces[:-1]:
        at += len(p)
        if lo < at < hi:
            cuts.append(at)

    out, prev = [], lo

    for c in sorted(set(cuts)):
        out.append(joined[prev:c])

        prev = c

    out.append(joined[prev:hi])
    return out if all(out) else None


def key(word: str) -> str:
    """What a correction is filed under: the word, without punctuation."""
    return SL.peel(word)[1].lower()


# Session-only corrections, never written down ("Remember corrections" off):
# {bare word: [arrangement, ...]}, as the store has them.
_HELD: dict[str, list[list[str]]] = {}


def hold(word: str, ways: list[list[str]]) -> bool:
    """Answer for `word` with these arrangements until let go -- unsaved.

    False if any of them does not spell the word."""
    keep = []

    for pieces in ways:
        if "".join(pieces) != word or not all(pieces):
            return False

        bits = bare_pieces(word, list(pieces))

        if not bits:
            return False

        if bits not in keep:
            keep.append(bits)

    if not keep:
        return False

    _HELD[key(word)] = keep

    return True


def let_go(word: str) -> bool:
    return _HELD.pop(key(word), None) is not None


def let_go_all() -> None:
    """Forget every unsaved correction -- a new song is a new set of choices."""
    _HELD.clear()
    _CHOSEN.clear()


# Which of a word's several right ways this song uses, as the person answered
# when asked (see ways_known). {bare word: pieces}; forgotten with the song.
_CHOSEN: dict[str, list[str]] = {}


def choose(word: str, pieces: list[str]) -> bool:
    """Use `pieces` for `word` in this song. False if they do not spell it."""
    bits = bare_pieces(word, list(pieces)) if "".join(pieces) == word else None

    if not bits:
        return False

    _CHOSEN[key(word)] = [b.lower() for b in bits]

    return True


def chosen(word: str) -> list[str] | None:
    return _CHOSEN.get(key(word))


def shared_ways(word: str, lang: str = DEFAULT_LANG) -> list[list[str]]:
    """The shared dictionary's ways for this word (see shared_splits)."""
    from .splits import shared_splits as SH

    core = SL.peel(word)[1]

    return SH.ways_for(core.lower(), SH.lang_of(lang)) if core else []


def ways_known(word: str, lang: str = DEFAULT_LANG) -> list[list[str]]:
    """Every right way for this word: your own if you kept any, else the
    shared dictionary's. More than one means the person is asked which."""
    mine = accepted(word)

    return mine if mine else shared_ways(word, lang)


def held() -> dict:
    return {k: [list(w) for w in v] for k, v in _HELD.items()}


def overrides() -> dict:
    """Every correction in force, filed by the bare word: kept, then held.

    A held one (see `hold`) wins over a kept one for the same word, and is
    never written back -- `remember_split` and `forget_split` read `_kept`.
    """
    out = _kept()

    for k, ways in _HELD.items():
        out[k] = list(ways[0])

    return out


_MEMO: dict = {"kept": (None, {}), "also": (None, {})}


def _kept() -> dict:
    """Every kept correction, filed by the bare word: a copy to change, the
    lists in it shared."""
    return dict(_kept_now())


def _kept_now() -> dict:
    """`_kept` to look a word up in, not to change (old punctuated keys folded
    in). Rebuilt only when the store changed."""
    from . import keys as K

    got = K.config().get("splits") or {}
    src, held = _MEMO["kept"]

    if got is src:
        return held

    out: dict[str, list[str]] = {}

    for word, pieces in got.items():
        if not isinstance(pieces, list) or not all(isinstance(x, str) for x in pieces):
            continue

        bits = bare_pieces(word, list(pieces))

        if bits:
            out[key(word)] = bits

    _MEMO["kept"] = (got, out)

    return out


def also_right() -> dict:
    """Other arrangements kept as right for a word, filed by the bare word; a
    review should not raise them. Kept apart from "splits"."""
    out = _kept_also()

    for k, ways in _HELD.items():
        if len(ways) > 1:
            out[k] = [list(w) for w in ways[1:]]
        else:
            out.pop(k, None)

    return out


def _kept_also() -> dict:
    """The other arrangements in the store itself -- see also_right. A copy to
    change, as `_kept` is."""
    return dict(_also_now())


def _also_now() -> dict:
    """`_kept_also` to look a word up in, not to change."""
    from . import keys as K

    got = K.config().get("also_splits") or {}
    src, held = _MEMO["also"]

    if got is src:
        return held

    out: dict[str, list[list[str]]] = {}

    for word, alts in got.items():
        if not isinstance(alts, list):
            continue

        keep = []

        for pieces in alts:
            if isinstance(pieces, list) and all(isinstance(x, str) for x in pieces):
                bits = bare_pieces(word, list(pieces))

                if bits and bits not in keep:
                    keep.append(bits)

        if keep:
            out[key(word)] = keep

    _MEMO["also"] = (got, out)

    return out


def accepted(word: str) -> list[list[str]]:
    """Every arrangement kept as right for this word, the usual one first: this
    song's where it has some (see `hold`), else those in the store."""
    k = key(word)
    held = _HELD.get(k)

    # Looked up, not `overrides()[k]`: that copies every correction there is,
    # and this is asked for each word of a song that is split.
    if held is not None:
        first, others = list(held[0]), held[1:]
    else:
        first, others = _kept_now().get(k), _also_now().get(k, [])

    out = [first] if first else []

    for bits in others:
        if bits not in out:
            out.append(bits)

    return out


def ways_for(word: str, lang: str | None = None,
             method: str = "") -> list[list[str]]:
    """Every kept way for this word, spelled onto it: its case, and its
    punctuation back on the end pieces. The usual one first. With `lang`,
    the shared dictionary's where none of yours is kept (`ways_known`), then
    the ways `method` passes."""
    core = SL.peel(word)[1]
    out = []
    ways = accepted(word) if lang is None else ways_known(word, lang)

    if not ways and lang is not None:
        ways = rule_ways(core, method, lang)

    for way in ways:
        if sum(map(len, way)) != len(core):
            continue

        out.append(_onto(word, way))

    return out


def _onto(word: str, way: list[str]) -> list[str]:
    """A bare way spelled onto `word`, its punctuation on the end pieces."""
    head, core, tail = SL.peel(word)
    cut = _letters(core, way)
    cut[0], cut[-1] = head + cut[0], cut[-1] + tail

    return cut


def _letters(core: str, way: list[str]) -> list[str]:
    """`core` in pieces as long as `way`'s, in its own case."""
    out, at = [], 0

    for b in way:
        out.append(core[at:at + len(b)])
        at += len(b)

    return out


def _cut_at(word: str, cuts) -> list[str]:
    """`word` cut before each of these letters, given in order; whole where
    that would not put it back together."""
    out, prev = [], 0

    for c in cuts:
        if c > prev:
            out.append(word[prev:c])

            prev = c

    out.append(word[prev:])
    return out if "".join(out) == word and all(out) else [word]


def offers(word: str, lang: str, method: str) -> list[list[str]]:
    """Every way worth offering for one word: yours, the shared ones and the
    rule's, each once."""
    out: list[list[str]] = []
    core = SL.peel(word)[1]

    for ways in (accepted(word), shared_ways(word, lang),
                 rule_ways(core, method, lang)):
        for way in ways:
            low = [b.lower() for b in way]

            if sum(map(len, low)) == len(core) and low not in out:
                out.append(low)

    return [_onto(word, way) for way in out]


SEAMS = "|·"
WAYS = "/"


def parse_ways(word: str, text: str) -> tuple[list[list[str]], str]:
    """Parse a typed cut of `word` (| or · between pieces, / between ways) into
    ([pieces, ...], "") or ([], the bad part). Case and punctuation may
    differ."""
    head, core, tail = SL.peel(word)
    out: list[list[str]] = []
    seams = SEAMS if "-" in word else SEAMS + "-"

    for part in str(text or "").split(WAYS):
        part = part.strip()

        if not part:
            continue

        bits = [b for b in re.split("[" + re.escape(seams) + "]", part)]

        if "".join(bits) == word and all(bits):
            got = bits
        else:
            flat = "".join(bits)

            if flat.lower() == word.lower():
                base, lo = word, 0
            elif core and flat.lower() == core.lower():
                base, lo = word, len(head)
            else:
                return [], part

            if not all(bits):
                return [], part

            got, at = [], lo

            for b in bits:
                got.append(base[at:at + len(b)])
                at += len(b)

            got[0] = base[:lo] + got[0]

            got[-1] += base[at:]

        if got not in out:
            out.append(got)

    return out, ""


def is_accepted(word: str, pieces: list[str], lang: str | None = None,
                method: str = "") -> bool:
    """Whether `pieces` cut `word` one of the ways kept as right for it --
    with `lang`, the shared dictionary's ways count too, and with none of
    either, the ways `method` passes (see `rule_ways`)."""
    bits = bare_pieces(word, list(pieces)) if "".join(pieces) == word else None
    low = lambda way: [b.lower() for b in way]              # noqa: E731
    ways = accepted(word) if lang is None else ways_known(word, lang)

    if not ways and lang is not None:
        ways = rule_ways(SL.peel(word)[1], method, lang)

    return bool(bits) and low(bits) in [low(w) for w in ways]


def add_also(word: str, pieces: list[str]) -> bool:
    """Keep `pieces` as one more right way to cut `word`, leaving the usual
    one the rule hands out as it is. With nothing kept yet, it BECOMES the
    usual one. False if it does not spell the word."""
    k = key(word)
    ways = ([_kept()[k]] if k in _kept() else []) + [
        w for w in _kept_also().get(k, [])]

    if not ways:
        return remember_split(word, pieces)

    bits = bare_pieces(word, list(pieces)) if "".join(pieces) == word else None

    if not bits:
        return False

    low = lambda way: [b.lower() for b in way]              # noqa: E731

    if low(bits) in [low(w) for w in ways]:
        return True

    core = SL.peel(word)[1]

    if any(sum(map(len, w)) != len(core) for w in ways):
        return False

    return remember_split(core, _letters(core, ways[0]),
                          also=[_letters(core, w) for w in ways[1:]] + [bits])


def remember_split(word: str, pieces: list[str], also=None) -> bool:
    """Keep this arrangement for this word. False if it does not spell it.

    `also` is the other arrangements that are right too (see also_right);
    None leaves whatever was kept of those alone, a list replaces them.
    """
    if not word or "".join(pieces) != word or not all(pieces):
        return False

    bits = bare_pieces(word, list(pieces))

    if not bits:
        return False

    from . import keys as K

    got = _kept()
    got[key(word)] = bits

    if also is None:
        K.remember(splits=got)
        return True

    alts = _kept_also()
    mine = []

    for other in also:
        if "".join(other) != word or not all(other):
            return False

        ob = bare_pieces(word, list(other))

        if not ob:
            return False

        if ob != bits and ob not in mine:
            mine.append(ob)

    if mine:
        alts[key(word)] = mine
    else:
        alts.pop(key(word), None)

    K.remember(splits=got, also_splits=alts)
    return True


ONCE = 3000                      # words split in one song only, the newest kept


def made_twice(word: str, pieces: list[str], song: str) -> bool:
    """Whether another song has this split too, which makes it one to keep. The
    first is noted with its song: a word cut once may only have followed that
    song's singer."""
    from . import keys as K

    bits = bare_pieces(word, list(pieces)) if "".join(pieces) == word else None

    if not bits:
        return False

    way, k = [b.lower() for b in bits], key(word)
    got = dict(K.config().get("splits_once") or {})
    was = got.pop(k, None) or {}
    twice = was.get("way") == way and was.get("song") != song

    if not twice:
        got[k] = {"way": way, "song": song}

    K.remember(splits_once=dict(list(got.items())[-ONCE:]))

    return twice


def hold_once(song: str) -> None:
    """The splits made in this song only, in force again as it is opened."""
    from . import keys as K

    for k, was in (K.config().get("splits_once") or {}).items():
        way = was.get("way") if isinstance(was, dict) else None

        if way and was.get("song") == song and "".join(way) == k:
            kept = [[b.lower() for b in w] for w in accepted(k)]

            hold(k, [way] + [w for w in kept if w != way])


def forget_once(word: str, song: str) -> None:
    """Take back a split noted for this song only."""
    from . import keys as K

    got = dict(K.config().get("splits_once") or {})

    if (got.get(key(word)) or {}).get("song") == song:
        del got[key(word)]
        K.remember(splits_once=got)


def forget_split(word: str) -> bool:
    from . import keys as K

    got, alts = _kept(), _kept_also()

    if key(word) not in got and key(word) not in alts:
        return False

    got.pop(key(word), None)
    alts.pop(key(word), None)
    K.remember(splits=got, also_splits=alts)
    return True


def override_for(word: str, lang: str | None = None) -> list[str] | None:
    """The kept arrangement for this word, re-cased onto it, or None: this
    song's, then yours, then (with `lang`) the shared dictionary's."""
    core = SL.peel(word)[1]
    got = None

    if core:
        ways = accepted(word) if lang is None else ways_known(word, lang)
        pick = _CHOSEN.get(core.lower())
        low = [[b.lower() for b in w] for w in ways]
        got = pick if pick is not None and pick in low else (ways[0] if ways else None)

    if not got or sum(len(p) for p in got) != len(core):
        return None

    out = _onto(word, got)

    return out if "".join(out) == word and all(out) else None


def split(word: str, method: str = "sung", lang: str = DEFAULT_LANG,
          unit: str = "syllable", japanese: bool = False) -> list[str]:
    """`word` in pieces; always rejoins, never fewer than one. A kept
    correction wins. `unit` is for non-Latin scripts; `japanese` reads lone
    kanji as Japanese."""
    if not word or not word.strip():
        return [word]

    kept = override_for(word, lang)

    if kept:
        return kept

    kind = script(word, japanese=(japanese or lang.lower().startswith("ja"))
                  and not lang.lower().startswith("zh"))

    if unit == "word" and kind:
        got = _words(word, kind, method, lang)

        return _with_ruby(word, got) if kind in ("ja", "zh", "ko") else got

    if kind in ("ja", "zh", "ko"):
        got = _cjk(word, method, lang)

        return _with_ruby(word, got if unit == "mora"
                          else _ja_syllables(word, got))

    if kind in ALPHABETS:
        return _vowel_split(word, ALPHABETS[kind])

    if not any(c.isalpha() for c in word):
        return [word]

    if any(c.isspace() or c == "\u200b" for c in word):
        from .model import is_head, is_tail

        out: list[str] = []

        for chunk in re.split(r"(\s+|\u200b)", word):
            if not chunk:
                continue

            if chunk.isspace() or chunk == "\u200b":
                if out:
                    out[-1] += chunk
                else:
                    out.append(chunk)

                continue

            if out and is_tail(chunk):
                out[-1] += chunk
                continue

            if (out and out[-1].endswith("\u200b")
                    and not any(c.isalnum() for c in chunk)):
                out[-1] += chunk
                continue

            got = split(chunk, method, lang, unit, japanese)

            if out and (out[-1].isspace() or out[-1] == "\u200b"
                        or is_head(out[-1].rstrip())):
                out[-1] += got[0]
                out.extend(got[1:])
            else:
                out.extend(got)

        return out if "".join(out) == word and all(out) else [word]

    parts = camel_cut(word)

    if len(parts) > 1:
        return [b for part in parts
                for b in split(part, method, lang, unit, japanese)]

    if method == "hyphen":
        got = _hyphenate(word, lang)

        if len(got) > 1:
            return got

        return [word]

    english = SL.syllabify

    if method == "learned":
        english = lambda w: (_learned(w) or [SL.syllabify(w)])[0]  # noqa: E731

    if _base(lang) == "nl":
        return _by_hyphen(
            word, lambda w: english(w) if _nl_english(w) else _dutch(w))

    if method == "learned" and _base(lang) == "en":
        return _by_hyphen(word, english)

    return SL.syllabify(word)


def _base(lang: str) -> str:
    return str(lang or "").lower().replace("-", "_").split("_")[0]


_LING = re.compile(r"[bdgkp]lin['\u2019]$", re.I)


def _learned(word: str) -> list[list[str]]:
    """The model's ways for one English word, the best first; [] where it has
    nothing to say (no weights, digits, another alphabet)."""
    from .splits import split_model as SM

    base = SM.stem(word)

    if base:
        # radios as the shared list has radio.
        found = [_letters(base, way) for way in shared_ways(base)] or _learned(base)

        return [way[:-1] + [way[-1] + word[len(base):]] for way in found]

    at, sung = 0, []

    for piece in SL.syllabify(word)[:-1]:
        at += len(piece)
        sung.append(at)

    ways = SM.ways(word, tuple(sung))

    if _LING.search(word):              # gamblin' as gambling: two right ways
        ways += [way[:-1] + [way[-1][:-1] + word[-1]]
                 for way in SM.ways(word[:-1] + "g", tuple(sung))]

        ways = [w for i, w in enumerate(ways) if w not in ways[:i]]

    return ways


def rule_ways(word: str, method: str, lang: str) -> list[list[str]]:
    """Every way the rule itself passes for a bare word: several only from
    the learned one, [] for the others (they have one answer, not a list)."""
    if method != "learned" or not word or script(word):
        return []

    if any(h in word for h in HYPHENS):
        return []

    if _base(lang) != "en" and not (_base(lang) == "nl" and _nl_english(word)):
        return []

    parts = camel_cut(word)

    if len(parts) > 1:
        return [[b for part in parts for b in split(part, method, lang)]]

    return _learned(word)


def _by_hyphen(word: str, cut) -> list[str]:
    """`cut` for each side of a written hyphen, which ends its piece, with the
    punctuation around the word put back."""
    head, core, tail = SL.peel(word)
    out: list[str] = []

    for chunk in hyphen_cut(core) if core else []:
        body = chunk.rstrip(HYPHENS)
        got = cut(body) if body else [""]

        out += got[:-1] + [got[-1] + chunk[len(body):]]

    if not out:
        return [word]

    out[0], out[-1] = head + out[0], out[-1] + tail

    return out if "".join(out) == word and all(out) else [word]


HYPHENS = "-\u2011\u2013"
# Words written together with capitals: Red|One, i|Phone; not talkIng.
_CAMEL = re.compile(r"(?:[A-Z][a-z]*|[a-z]{1,2})(?:[A-Z][a-z]+)+(?:['\u2019][a-z]*)?")


def camel_cut(word: str) -> list[str]:
    """`word` cut before each capital inside it, punctuation kept on its end
    pieces: Red|One, Mc|Gra|dy."""
    head, core, tail = SL.peel(word)

    if not _CAMEL.fullmatch(core):
        return [word]

    out = re.split(r"(?<=[a-z])(?=[A-Z])", core)
    out[0], out[-1] = head + out[0], out[-1] + tail

    return out


def hyphen_cut(word: str) -> list[str]:
    """`word` cut after each hyphen inside it, and nowhere else:
    "brand-new," -> ["brand-", "new,"]. A hyphen at either end is no cut."""
    out, start = [], 0

    for i, ch in enumerate(word):
        if (ch in HYPHENS and 0 < i < len(word) - 1 and word[i - 1].isalnum()
                and word[i + 1].isalnum()):
            out.append(word[start:i + 1])

            start = i + 1

    out.append(word[start:])
    return out if len(out) > 1 else [word]


# --------------------------------------------------------------------------
# Scripts not written in Latin words: kana a mora each (small kana and ー join
# the one before), kanji, hangul and hanzi one piece; Cyrillic and Greek by the
# sung rule with their own vowels.
SMALL_KANA = set("ぁぃぅぇぉゃゅょゎゕゖァィゥェォャュョヮヵヶㇰㇱㇲㇳㇴㇵㇶㇷㇸㇹㇺㇻㇼㇽㇾㇿー゛゜ゝゞヽヾ"
                 "ｧｨｩｪｫｬｭｮｰﾞﾟ")
_KANA = re.compile(r"[\u3040-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u2e80-\u2fdf々〆〇]")
_HANGUL = re.compile(r"[\uac00-\ud7af\u1100-\u11ff\u3130-\u318f]")
_CYRILLIC = re.compile(r"[\u0400-\u04ff]")
_GREEK = re.compile(r"[\u0370-\u03ff\u1f00-\u1fff]")
ALPHABETS = {
    "cyr": "аеёиоуыэюяіїєўӣӯ",
    "el": "αεηιουωάέήίόύώϊϋΐΰ",
}


def script(word: str, japanese: bool = False) -> str:
    """"ja", "zh", "ko", "cyr", "el", or "" for anything else."""
    word = str(word or "")

    if _HANGUL.search(word):
        return "ko"

    if _KANA.search(word):
        return "ja"

    if _HAN.search(word):
        return "ja" if japanese else "zh"

    if _CYRILLIC.search(word):
        return "cyr"

    if _GREEK.search(word):
        return "el"

    return ""


def is_cjk(ch: str) -> bool:
    return bool(_KANA.match(ch) or _HAN.match(ch) or _HANGUL.match(ch))


OPENING = SL.OPENERS.strip("\"'")


def _cjk(word: str, method: str, lang: str) -> list[str]:
    """A run of Japanese, Chinese or Korean in the pieces it is sung in."""
    out: list[str] = []
    latin = ""
    held = ""                       # an opening bracket, waiting for its word

    def flush() -> None:
        nonlocal latin, held
        if latin:
            got = split(latin, method, lang) if latin.strip() else [latin]

            if out and not held and not any(c.isalnum() for c in got[0]):
                out[-1] += got[0]

                got = got[1:]

            if got:
                got[0], held = held + got[0], ""

            out.extend(got)

            latin = ""

    for ch in word:
        if is_cjk(ch):
            flush()
            if ch in SMALL_KANA and out and is_cjk(out[-1][-1:]) and not held:
                out[-1] += ch
            else:
                out.append(held + ch)

                held = ""
        elif ch.isalnum() or (latin and ch in "'’-"):
            if held and not latin:
                latin, held = held, ""

            latin += ch
        else:
            if latin and ch not in OPENING:
                latin += ch
            elif ch in OPENING or held:
                # 「 belongs to the word it opens: は|「好, never は「|好
                flush()
                held += ch
            elif out:
                out[-1] += ch
            else:
                out.append(ch)

    flush()
    if held:
        out.append(held)

    while len(out) > 1 and not any(c.isalnum() for c in out[0]):
        out[1] = out[0] + out[1]

        out.pop(0)

    return out if "".join(out) == word and all(out) else [word]


# --------------------------------------------------------------------------
# Japanese by syllable rather than mora: ん, っ, ー close the syllable before;
# long vowels and diphthongs join, never across a pykakasi segment.
_VOWEL_ROWS = {
    "a": "あかがさざただなはばぱまやらわぁゃゎゕ",
    "i": "いきぎしじちぢにひびぴみりゐぃ",
    "u": "うくぐすずつづぬふぶぷむゆるゔぅゅっ",
    "e": "えけげせぜてでねへべぺめれゑぇゖ",
    "o": "おこごそぞとどのほぼぽもよろをぉょ",
}
_VOWEL_OF = {ch: v for v, row in _VOWEL_ROWS.items() for ch in row}
_BARE = {"あ": "a", "い": "i", "う": "u", "え": "e", "お": "o"}
_JOINS = {"aa", "ii", "uu", "ee", "oo", "ou", "ei", "ai", "oi", "ui"}
_CLOSE = set("んっー")
_LONE = set("はがをにへのもとでや")


def _hira(text: str) -> str:
    """Katakana as hiragana, a character at a time (half-width is left as it
    is). Takes a whole piece as well as a single character."""
    return "".join(chr(ord(ch) - 0x60) if "\u30a1" <= ch <= "\u30f6" else ch
                   for ch in text)


def _with_ruby(word: str, pieces: list[str]) -> list[str]:
    """傾(かぶ) kept one piece: a reading written in brackets is sung once,
    as the kanji it reads."""
    blocks = SL.ruby_blocks(word)

    if not blocks or "".join(pieces) != word:
        return pieces

    starts, at = [], 0

    for piece in pieces:
        starts.append(at)
        at += len(piece)

    out, i = [], 0

    while i < len(pieces):
        end = starts[i] + len(pieces[i])
        hit = next(((k0, p1) for k0, _p0, p1 in blocks
                    if starts[i] < p1 and end > k0), None)

        if hit is None:
            out.append(pieces[i])
            i += 1
            continue

        j = i

        while j + 1 < len(pieces) and starts[j + 1] < hit[1]:
            j += 1

        out.append("".join(pieces[i:j + 1]))

        i = j + 1

    return out


def _ja_syllables(word: str, morae: list[str]) -> list[str]:
    """`morae` (from _cjk) put together into syllables; see above."""
    if len(morae) < 2 or not _KANA.search(word):
        return morae

    cuts, reads = _segment_marks(word)
    out: list[str] = []
    is_open: list[bool] = []
    vowel: list[str] = []
    at = 0

    for i, piece in enumerate(morae):
        start, at = at, at + len(piece)
        after = _hira(morae[i + 1]) if i + 1 < len(morae) else ""
        marks = "".join(c for c in piece if not c.isalnum())
        lead = len(piece) - len(piece.lstrip(marks))
        core = piece[lead:].rstrip(marks)
        first = _hira(piece[lead:lead + 1])
        prev = out[-1] if out else ""

        if (prev and not lead and first in _CLOSE and is_cjk(piece[:1])
                and is_cjk(prev[-1:])):
            out[-1] += piece

            is_open[-1] = False

            continue

        if (prev and not lead and is_open[-1] and is_cjk(prev[-1:]) and core
                and len(core) == 1 and _hira(core) in _BARE
                and vowel[-1] + _BARE[_hira(core)] in _JOINS
                and not (vowel[-1] != _BARE[_hira(core)]
                         and after == _hira(core) and at not in cuts)
                and start not in cuts
                # いっそ, お似合い: a vowel opening a っ syllable, or お
                # in front of a kanji, starts a word rather than lengthening.
                and after != "っ"
                and not (_hira(core) == "お" and i + 1 < len(morae)
                         and _HAN.match(morae[i + 1][:1]))
                and not (len(prev) == 1 and prev in _LONE and len(out) > 1
                         and _KANJI_KATA.search(out[-2][-1:]))):
            out[-1] += piece

            is_open[-1] = False

            continue

        out.append(piece)

        last = _hira(core[-1:]) if core else ""

        if _HAN.match(last):
            last = reads.get(start + lead + len(core) - 1, "")

        v = _VOWEL_OF.get(last, "")

        vowel.append(v)
        is_open.append(bool(v) and last != "っ"
                       and not any(_hira(c) in _CLOSE for c in core[1:]))

    return out if "".join(out) == word and all(out) else morae


def _segment_marks(word: str) -> tuple[set, dict]:
    """Where pykakasi's segments of `word` begin, and for the last kanji of
    each segment the last kana of its reading (思い -> 思 is read ...も), so a
    vowel after it can be told apart: 想い joins, 歌う does not."""
    try:
        segs = list(SL._convert(SL._kakasi(), word))
        fine = list(SL._convert(SL._kakasi(), word, fine=True))
    except Exception:                                    # noqa: BLE001
        return set(), {}

    if ("".join(str(x.get("orig") or "") for x in segs) != word
            or "".join(str(x.get("orig") or "") for x in fine) != word):
        return set(), {}

    cuts: set = set()
    reads: dict = {}
    at = 0

    for seg in segs:
        orig = str(seg.get("orig") or "")

        # a lone vowel after a word (どうだい, ざまあ) draws it out
        if not (len(orig) == 1 and _hira(orig) in _BARE):
            cuts.add(at)

        at += len(orig)

    at = 0

    for seg in fine:
        orig, hira = str(seg.get("orig") or ""), str(seg.get("hira") or "")
        tail = len(orig)

        while tail and not _HAN.match(orig[tail - 1]):
            tail -= 1

        kana = "".join(_hira(c) for c in orig[tail:])

        if tail and hira.endswith(kana) and len(hira) > len(kana):
            reads[at + tail - 1] = hira[len(hira) - len(kana) - 1]

        at += len(orig)

    cuts.discard(0)
    return cuts, reads


# --------------------------------------------------------------------------
# By word, for scripts a reading is written for: Japanese by bunsetsu (hiragana
# put back on the kanji or katakana segment before, particles on what they
# follow).
PARTICLES = {
    "は", "が", "を", "に", "で", "と", "も", "の", "へ", "や", "か", "ね", "よ",
    "な", "さ", "わ", "ぞ", "ぜ", "って", "から", "まで", "より", "けど", "けれど",
    "ても", "でも", "だけ", "しか", "ばかり", "など", "なら", "たら", "ば", "て",
    "た", "だ", "です", "ます", "ない", "たい", "には", "では", "とは", "へは",
    "のに", "ので", "のは", "のが", "かな", "よね", "かも",
}
CLOSERS = "」』）)]】〉》\"'”’"
_KANJI_KATA = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff々〆"
                         r"\u30a0-\u30ff\u31f0-\u31ff\uff66-\uff9f]")
_HIRA = re.compile(r"^[\u3040-\u309fー]+$")


def _words(word: str, kind: str, method: str, lang: str) -> list[str]:
    """`word` cut at its words, spaces riding on the piece before them."""
    out: list[str] = []

    for chunk in re.split(r"(\s+)", word):
        if not chunk:
            continue

        if chunk.isspace():
            if out:
                out[-1] += chunk
            else:
                out.append(chunk)

            continue

        if kind == "ja" or (kind == "zh" and _KANA.search(chunk)):
            got = _ja_words(chunk)
        elif kind == "zh":
            got = _zh_words(chunk)
        else:
            got = [chunk]

        out.extend(got)

    out = _marks_back(out)

    return out if "".join(out) == word and all(out) else [word]


def _marks_back(out: list[str]) -> list[str]:
    """A piece that is only punctuation goes onto the piece before it (or,
    at the start, the one after): a comma is never a word of its own. An
    opening bracket goes onto the piece after it, the word it opens."""
    done: list[str] = []
    held = ""

    for piece in out:
        bare = not any(ch.isalnum() for ch in piece)

        if bare and piece.rstrip()[-1:] in OPENING:
            held += piece
        elif held:
            done.append(held + piece)

            held = ""
        elif done and bare:
            done[-1] += piece
        else:
            done.append(piece)

    if held:
        done.append(held)

    while len(done) > 1 and not any(ch.isalnum() for ch in done[0]):
        done[1] = done[0] + done[1]

        done.pop(0)

    return done


def _ja_words(text: str) -> list[str]:
    try:
        k = SL._kakasi()
        segs = [str(x.get("orig") or "") for x in SL._convert(k, text)]
    except Exception:                                    # noqa: BLE001
        return [text]

    if "".join(segs) != text:
        return [text]

    out: list[str] = []

    for seg in segs:
        # A closing mark pykakasi hands to the NEXT segment ("」って") goes
        # back onto the word it closes.
        while out and seg and not seg[0].isalnum() and seg[0] in CLOSERS + "、。，．！？!?,.":
            out[-1] += seg[0]

            seg = seg[1:]

        if not seg:
            continue

        prev = out[-1] if out else ""
        ends_open = prev and (any(ch.isalnum() for ch in prev[-1:])
                              or (prev[-1:] in CLOSERS and seg in PARTICLES))

        if prev and ends_open and _HIRA.match(seg) and (
                seg in PARTICLES or _KANJI_KATA.search(prev)
                or prev in PARTICLES or prev[-1:] in "っッ"):
            out[-1] += seg
        else:
            out.append(seg)

    return out


def _zh_words(text: str) -> list[str]:
    """Chinese in words: jieba where it is installed, else the longest
    phrases pypinyin knows, one hanzi at a time where it knows none."""
    try:
        import jieba                                     # noqa: PLC0415

        got = list(jieba.cut(text, HMM=True))

        if "".join(got) == text:
            return got
    except Exception:                                    # noqa: BLE001
        pass

    known = _zh_phrases()
    out, i = [], 0

    while i < len(text):
        step = 1

        for n in range(min(6, len(text) - i), 1, -1):
            if text[i:i + n] in known:
                step = n

                break

        out.append(text[i:i + step])
        i += step

    return out


@functools.lru_cache(maxsize=1)
def _zh_phrases() -> frozenset:
    try:
        from pypinyin.phrases_dict import phrases_dict  # noqa: PLC0415

        return frozenset(phrases_dict)
    except Exception:                                    # noqa: BLE001
        return frozenset()


def chinese_words_complete() -> bool:
    """Whether Chinese can be cut into words properly (jieba is here)."""
    try:
        import jieba                                     # noqa: F401,PLC0415

        return True
    except Exception:                                    # noqa: BLE001
        return False


def _vowel_split(word: str, vowels: str) -> list[str]:
    """The sung rule's shape for an alphabet it was not written for."""
    head, core, tail = SL.peel(word)

    if (head or tail) and core:
        got = _vowel_split(core, vowels)
        got[0] = head + got[0]
        got[-1] = got[-1] + tail

        return got

    low = word.lower()
    groups, i = [], 0

    while i < len(low):
        if low[i] in vowels:
            j = i

            while j + 1 < len(low) and low[j + 1] in vowels:
                j += 1

            groups.append((i, j))

            i = j + 1
        else:
            i += 1

    if len(groups) < 2 or len(word) <= 3:
        return [word]

    cuts = []

    for (a0, a1), (b0, _b1) in zip(groups, groups[1:]):
        gap = b0 - a1 - 1

        cuts.append(a1 + 1 if gap <= 1 else b0 - 1)

    return _cut_at(word, cuts)


# --------------------------------------------------------------------------
# Dutch: a syllable per vowel sound, a trema opening a new one, every last e
# sung. docs/notes/editor/syllables.md, 2026-12-23.
_NL_SOUNDS = ("aai", "ooi", "oei", "eeu", "eau", "aa", "ee", "oo", "uu", "ie",
              "oe", "eu", "ui", "ou", "au", "ei", "ij", "ai", "ay", "ey", "oy")
_NL_VOWELS = frozenset("aeiouy")
_NL_TREMA = frozenset("äëïöü")
_NL_ONSETS = frozenset("""bl br cl cr dr dw fl fr gl gn gr kl kn kr kw pl pr ps
    sc sch schr sf sk sl sm sn sp spl spr st str sj tj tr tw vl vr wr zw
    chr chl schl qu""".split())
_NL_UNITS = ("ch", "th", "ph", "qu")
# A word in front of a word: op|hou|den, weg|lo|pen, not o|phou|den.
_NL_FRONT = re.compile(r"(?:op|af|uit|weg)(?=[hlr][aeiou])(?!rik)")
# Read as a prefix and a word by the rule below, and neither.
_NL_PLAIN = frozenset(("beste", "besten", "gespen", "vereren"))
_NL_BEFORE = re.compile(r"(?:aan|af|door|in|mee|na|om|op|over|toe|uit|voor|weg)"
                        r"(?=(?:ge|be)[^aeiouy])")
_NL_THERE = re.compile(r"(?:waar|daar|hier)(?=(?:aa|a|i|o|ui)[a-z])")
_NL_WHOLE = {w.replace("|", ""): w.split("|") for w in
             "als|of op|eens zo|als van|af week|end week|ends".split()}
# Words English shares with Dutch: in a Dutch song these are the Dutch ones.
_NL_TOO = frozenset(
    "amateur ambulance bode brave broccoli casino centrale code complete "
    "concrete dove elite episode etiquette extreme finale garage gave "
    "gelatine hare horizon immense intense kale lame late machine mate mode "
    "moderne note parade passage platinum pose pure rage rare rode rose "
    "roulette route routine september serene sinister stage studio tale "
    "ticket tickets tube type volume ware weekend weekends zone".split())
# Spelled as Dutch never is; not a bare sh or igh (huis|houden, hei|lig|heid).
_NL_ALIEN = re.compile(r"^(?:sh|wh)|ck|ight|th$|ay|'(?:ll|re|ve|d|m)$|n't$|in'$")
_NL_LAST = re.compile(r"(?<=[a-z]{3})(?:avond|land)$"      # Duits|land
                      r"|(?<=[a-z]{3}[gknt])rijke?$")      # be|lang|rijk
_NL_LIQUID = re.compile(r"[bcdfgkpt][lr]")


def _nl_plain(word: str) -> tuple[str, set]:
    """Lower case without accents, letter for letter, and where a trema was."""
    out, trema = [], set()

    for i, ch in enumerate(word.lower()):
        if ch in _NL_TREMA:
            trema.add(i)

        base = unicodedata.normalize("NFD", ch)[:1]

        out.append(base if base.isascii() else ch)

    return "".join(out), trema


def _nl_english(word: str) -> bool:
    """Whether a word in a Dutch song is an English one: yeah, guys, life."""
    from .splits import split_model as SM

    low = word.lower().replace("\u2019", "'")

    if low in _NL_TOO:
        return False

    return (SM.english(low) or SM.english(low.removesuffix("'s"))
            or (low.endswith("ing") and SM.english(low[:-1] + "'"))
            or bool(_NL_ALIEN.search(low)))


def _nl_nuclei(low: str, trema: set) -> list[tuple[int, int]]:
    """(from, to) of each vowel sound."""
    out, i, n = [], 0, len(low)

    while i < n:
        if low[i] not in _NL_VOWELS or (low[i] == "u" and low[i - 1:i] == "q"):
            i += 1
            continue

        if low[i] == "y" and low[i + 1:i + 2] in tuple("aeiou"):
            if i == 0 or low[i - 1] in _NL_VOWELS:
                i += 1                  # yoghurt: a consonant
                continue

            out.append((i, i + 1))      # hy|e|na: a vowel
            i += 1
            continue

        size = 1

        for snd in _NL_SOUNDS + (("ieu",) if low[i + 3:i + 4] == "w" else ()):
            if (low.startswith(snd, i) and len(snd) > size
                    and not any(k in trema for k in range(i + 1, i + len(snd)))):
                size = len(snd)

        if size == 2 and low[i:i + 3] == "ieu" and low[i + 3:i + 4] != "w":
            size = 1                    # mi|li|eu, se|ri|eus

        out.append((i, i + size))
        i += size

    return out


def _dutch(word: str) -> list[str]:
    """A Dutch word in its lettergrepen: zee|ën, ou|de, beet|je, be|treft."""
    low, trema = _nl_plain(word)
    whole = _NL_WHOLE.get(low)

    if whole:
        return _letters(word, whole)

    for rx in (_NL_BEFORE, _NL_THERE, _NL_FRONT):
        m = rx.match(low)

        if m and len(_nl_nuclei(low[m.end():], set())):
            return [word[:m.end()]] + _dutch(word[m.end():])

    m = _NL_LAST.search(low)

    if m:
        return _dutch(word[:m.start()]) + _dutch(word[m.start():])

    spots = _nl_nuclei(low, trema)

    if len(spots) < 2:
        return [word]

    cuts = []

    for k, ((_a, end), (start, _b)) in enumerate(zip(spots, spots[1:])):
        cuts.append(_nl_seam(low, end, start, k == 0, len(spots) - k))

    return _cut_at(word, cuts)


def _nl_seam(low: str, end: int, start: int, first: bool, left: int) -> int:
    """Where the consonants low[end:start] come apart between two vowel
    sounds; `left`: vowel sounds from the first of the two on."""
    between = low[end:start]

    if first and low not in _NL_PLAIN:
        # be-, ge-, ver-, ont- keep whole what follows: be|staat, ont|waken.
        if (low[:end] in ("be", "ge") and between in _NL_ONSETS):
            return end

        if low.startswith("ver") and end == 2 and between == "r" and left > 2:
            return 3

        if low.startswith("ont") and end == 1 and len(between) > 2:
            return 3

    if low[start:] in ("e", "es") and between.endswith("j") and len(between) > 1:
        # -je is a piece; after a schwa its t comes along: ef|fe|tjes.
        long = end < 2 or low[end - 2] in _NL_VOWELS or low[end - 1] != "e"

        if between == "tj" and not long and left < 3 and low[:end - 1]:
            return end

        # taal|tje, but munt|je: after a short vowel the t is the word's own.
        tie = between[-2:] == "tj" and len(between) > 2 and (
            low[end - 2:end - 1] in tuple(_NL_VOWELS)
            or (not first and low[end - 1] == "e" and between[0] in "lr"))

        return start - (2 if tie else 1)

    units, at = [], end

    while at < start:
        units.append(at)
        at += 2 if low[at:at + 2] in _NL_UNITS and at + 2 <= start else 1

    if len(units) < 2:
        return end

    if (len(units) == 2 and _NL_LIQUID.fullmatch(between)
            and low[end - 2:end - 1] not in tuple(_NL_VOWELS)
            and low[:end + 1] not in ("af", "op")):
        return end                      # e|mi|gre|ren, pro|bleem

    for u in units[1:]:
        if low[u:start] in _NL_ONSETS or u == units[-1]:
            return u if len(units) > 2 else units[1]

    return units[1]


def _hyphenate(word: str, lang: str) -> list[str]:
    """Liang hyphenation on the letters only (punctuation off), mapped back
    onto the word as written."""
    head, core, tail = SL.peel(word)

    if (head or tail) and core:
        got = _hyphenate(core, lang)
        got[0] = head + got[0]
        got[-1] = got[-1] + tail

        return got if "".join(got) == word and all(got) else [word]

    if len(word) > 1 and any(h in word[:-1] for h in HYPHENS):
        chunks, buf = [], ""

        for ch in word:
            buf += ch
            if ch in HYPHENS:
                chunks.append(buf)

                buf = ""

        if buf:
            chunks.append(buf)

        out: list[str] = []

        for chunk in chunks:
            mark = chunk[-1] if chunk[-1] in HYPHENS else ""
            body = chunk[:-1] if mark else chunk
            got = _hyphenate(body, lang) if len(body) > 1 else ([body] if body else [])

            if not got:
                if out:
                    out[-1] += mark
                else:
                    out.append(mark)

                continue

            got[-1] += mark
            out.extend(got)

        while len(out) > 1 and all(c in HYPHENS for c in out[0]):
            out[1] = out[0] + out[1]

            out.pop(0)

        return out if "".join(out) == word and all(out) else [word]

    try:
        dic = _dic(lang)
    except Exception:
        try:
            dic = _dic(DEFAULT_LANG)
        except Exception:
            return [word]

    core, where = [], []

    for i, ch in enumerate(word):
        if ch.isalpha():
            core.append(ch)
            where.append(i)

    if len(core) < 4:
        return [word]

    try:
        marked = dic.inserted("".join(core), hyphen="\x00")
    except Exception:
        return [word]

    cuts, at = [], 0

    for piece in marked.split("\x00")[:-1]:
        at += len(piece)
        if 0 < at < len(where):
            cuts.append(where[at])

    return _cut_at(word, sorted(set(cuts)))


def preview(words: list[str], method: str, lang: str, limit: int = 40) -> list[tuple]:
    """(word, pieces) for the ones this method would actually cut."""
    out = []

    for w in words:
        got = split(w, method, lang)

        if len(got) > 1:
            out.append((w, got))

        if len(out) >= limit:
            break

    return out


# --------------------------------------------------------------------------
# Syllables that open on hiss (s, sh, ch, f...): the vocal's flux attack
# sits on the vowel after it, so a tap snap looks back for the hiss. A gate:
# the audio still has to show one. Measured 2026-11-26, docs/notes/editor/app.md.
_HISS_KANA = set("さしすせそざじずぜぞひふつち")    # h is too faint to find
_FRICATIVE_J = ("es", "fr", "pt")
_FRICATIVE_V = ("nl", "de", "af")


def hiss_tail(text: str, roman: str = "", lang: str = DEFAULT_LANG) -> bool:
    """Whether a syllable closes on a hissed consonant, by its spelling
    (French drops most final s, x and z). Kana close on vowels."""
    raw = str(text or "").strip()

    if raw[-1:] and _KANA.match(raw[-1:]):
        return False

    if script(raw):
        raw = str(roman or "")

    t = "".join(c for c in raw.lower() if c.isalpha())

    if not t:
        return False

    lg = _base(lang)

    if lg == "fr":
        return t.endswith(("ce", "se", "ze", "che", "f", "fe", "phe", "ç"))

    if t.endswith(("ce", "se", "ze", "ph")):
        return True

    return t[-1] in "szxfßçšž" or t.endswith(("sh", "ch"))


# Syllables whose attack comes after they start: a voiced consonant is sung
# into the vowel, a k, p or t bursts first. docs/notes/editor/app.md, 12-23.
_VOICED_KANA = set("なにぬねのまみむめもやゆよらりるれろわをん")
_BURST_KANA = set("かきくけこたてとぱぴぷぺぽ")
_GLIDE_J = ("nl", "de", "af", "sv", "da", "no", "nb", "fi", "pl", "cs", "it")


def consonant_led(text: str, roman: str = "",
                  lang: str = DEFAULT_LANG) -> str:
    """"voiced" for a syllable opening on l, m, n, r, w, y, v or th, "burst"
    for k, p, t, q or a hard c, else "" (vowels, hisses, b, d, g, h); by its
    spelling, or its reading for kana and other scripts."""
    raw = str(text or "").strip()
    head = raw[:1]

    if head and _KANA.match(head):
        k = _hira(head)

        return ("voiced" if k in _VOICED_KANA
                else "burst" if k in _BURST_KANA else "")

    if hiss_led(text, roman, lang):
        return ""

    if script(raw):
        raw = str(roman or "")

    t = "".join(c for c in raw.lower() if c.isalpha())
    lg = _base(lang)

    if lg == "en" and t.startswith(("kn", "gn", "wr", "th")):
        return "voiced"

    if t[:1] in tuple("lmnrwyv") or (t[:1] == "j" and lg in _GLIDE_J):
        return "voiced"

    return "burst" if t[:1] in tuple("kptqc") else ""


def hiss_led(text: str, roman: str = "", lang: str = DEFAULT_LANG) -> bool:
    """Whether a syllable opens on a hissed consonant, by its spelling (or
    its reading, for kana and other scripts)."""
    raw = str(text or "").strip()
    head = raw[:1]

    if head and _KANA.match(head):
        k = _hira(head)

        return k in _HISS_KANA

    if script(raw):
        raw = str(roman or "")

    t = "".join(c for c in raw.lower() if c.isalpha())

    if not t:
        return False

    lg = _base(lang)
    c, nxt = t[0], t[1:2]

    if c in "sßzçšž" or t.startswith(("ps", "ph", "ch", "tch", "ts")):
        return True

    if c == "c":
        return nxt in ("e", "i", "y")

    if c in "fx":
        return True

    if c == "j":
        return lg in _FRICATIVE_J

    if c == "v":
        return lg in _FRICATIVE_V

    if c == "g":
        return lg == "nl"

    return False
