"""Japanese read aloud: romaji by the spoken syllable, particles, numbers, furigana, and
readings fitted to what the file itself says."""

from __future__ import annotations

import functools
import re
import unicodedata

from .japanese_readers import (
    _kakasi, _NANI_BEFORE, _split_a, _sudachi, _SUDACHI_LOCK, LYRIC_KANA, LYRIC_RUNS,
)
from .scripts import canon, KANA, KANJI


def _hira(kana: str) -> str:
    return "".join(chr(ord(c) - 0x60) if "ァ" <= c <= "ヶ" else c
                   for c in kana)


def _joins(pos, prev, prev_surf: str, surf: str) -> bool:
    """Whether a Sudachi morpheme belongs to the word before it, the way a
    romanised lyric spaces words: endings on (aruite iru -> aruiteiru),
    particles apart (machi o aruku), a copula apart from its noun (ai da)."""
    if prev[0] == "接頭辞":
        return True

    if pos[0] == "接尾辞":
        return True

    if pos[0] == "助動詞":
        return not (surf[:1] in "だでじ" and prev[0] in ("名詞", "代名詞", "形状詞"))

    if pos[0] == "助詞" and pos[1] in ("接続助詞", "準体助詞"):
        return prev[0] not in ("名詞", "代名詞")

    return pos[0] == "動詞" and pos[1] == "非自立可能" and prev_surf in ("て", "で")


def _sudachi_segments(text: str, fine: bool = False):
    """`text` as pykakasi-shaped segments, words read by Sudachi; None if it
    cannot be read. Latin, digits and spaces keep their own text. `fine`
    keeps Sudachi's own morphemes rather than romanised-lyric words."""
    tok, k = _sudachi(), _kakasi()

    if tok is None or k is None:
        return None

    try:
        with _SUDACHI_LOCK:
            ms = [(x.surface(), x.reading_form(), x.part_of_speech())
                  for m in tok.tokenize(text)
                  for x in ((list(m.split(_split_a())) or [m]) if fine else [m])]
    except Exception:
        return None

    if "".join(m[0] for m in ms) != text:
        return None

    i = 0

    while i < len(ms):
        for n in (3, 2):
            run = "".join(m[0] for m in ms[i:i + n])

            if len(ms[i:i + n]) == n and run in LYRIC_RUNS:
                ms[i:i + n] = [(run, LYRIC_RUNS[run], ms[i][2])]

                break

        i += 1

    words: list[list] = []

    for i, (surf, read, pos) in enumerate(ms):
        jp = bool(KANA.search(surf) or _HAS_KANJI.search(surf))
        kana = LYRIC_KANA.get(surf, read) if jp else surf

        if surf == "何" and ms[i + 1:] and ms[i + 1][0].startswith(_NANI_BEFORE):
            kana = "ナニ"
        elif i and surf == "方" and ms[i - 1][2][0] == "代名詞":
            kana = "ガタ"                    # あなた方 anata gata
        elif i and surf == "通り" and ms[i - 1][2][0] == "名詞":
            kana = "ドオリ"                  # 文字通り moji doori

        small = surf[:1] in SMALL_VOWELS or surf[:1] in "ゎヮ"

        if (words and jp and words[-1][2] and (small or not fine and _joins(
                pos, ms[i - 1][2], ms[i - 1][0], surf))):
            words[-1][0] += surf
            words[-1][1] += kana
        else:
            words.append([surf, kana, jp])

    out = []

    for orig, kana, jp in words:
        conv = list(k.convert(kana)) if jp else []
        hira = "".join(x.get("hira", "") or "" for x in conv) if jp else orig
        rom = "".join(x.get("hepburn", "") or "" for x in conv) if jp else orig

        out.append({"orig": orig, "hira": hira, "kana": kana, "hepburn": rom,
                    "kunrei": rom, "passport": rom})

    return tuple(out)


_COMBOS = {
    "とぅ": "tu", "どぅ": "du", "てぃ": "ti", "でぃ": "di", "てゅ": "tyu",
    "でゅ": "dyu", "うぃ": "wi", "うぇ": "we", "うぉ": "wo", "しぇ": "she",
    "じぇ": "je", "ちぇ": "che", "つぁ": "tsa", "つぃ": "tsi", "つぇ": "tse",
    "つぉ": "tso", "くぁ": "kwa", "ぐぁ": "gwa", "いぇ": "ye", "ふゅ": "fyu",
    "ゔぁ": "va", "ゔぃ": "vi", "ゔぇ": "ve", "ゔぉ": "vo", "ゔ": "vu",
}
_COMBO = re.compile("|".join(sorted(_COMBOS, key=len, reverse=True)))


def _hep(seg: dict) -> str:
    """A pykakasi segment's Hepburn, with the pairs in _COMBOS read whole and
    っ doubling the consonant after it.

    pykakasi reads っ on its own too, so どっち came out "dotchi" and 眠っちゃう
    "nemutsuchau" where Hepburn -- and Genius -- write "docchi", "nemucchau".
    """
    rom = seg.get("hepburn", "") or ""
    hira = seg.get("hira", "") or ""

    if not (_COMBO.search(hira) or re.search("っ[^っー]", hira)):
        return rom

    out, double = [], False

    for piece in re.split(f"({_COMBO.pattern}|っ+)", hira):
        if not piece:
            continue

        if piece.startswith("っ"):
            double = True

            continue

        if piece in _COMBOS:
            said = _COMBOS[piece]
        else:
            if piece.startswith("ー") and out and out[-1][-1:] in "aeiou":
                run = len(piece) - len(piece.lstrip("ー"))

                out[-1] += out[-1][-1] * run

                piece = piece[run:]

                if not piece:
                    continue

            said = "".join(x.get("hepburn", "") or "" for x in _segments(piece))

        if double and said[:1].isalpha() and said[0] not in "aeiou":
            said = ("c" if said.startswith("ch") else said[0]) + said

        double = False

        out.append(said)

    return "".join(out)


SOLO_KANJI = {
    "君": "kimi", "僕": "boku", "私": "watashi", "俺": "ore", "夢": "yume",
    "空": "sora", "心": "kokoro", "愛": "ai", "涙": "namida", "花": "hana",
    "星": "hoshi", "月": "tsuki", "風": "kaze", "雨": "ame", "光": "hikari",
    "声": "koe", "手": "te", "目": "me", "胸": "mune", "今": "ima",
    "夜": "yoru", "朝": "asa", "恋": "koi", "道": "michi", "海": "umi",
    "街": "machi", "影": "kage", "嘘": "uso", "音": "oto", "色": "iro",
}

"""What a kanji is read as when a lyric uses it as a word on its own.

pykakasi reads a kanji standing alone by whichever reading its dictionary
lists first, and for several of the commonest words in a song that is the
Chinese one: 君 alone came back "kun", which is the honorific suffix and not
"kimi", the you every other love song is addressed to. Only whole segments
are looked up, so 君主 and 夜明け, which pykakasi reads as the words they are,
are left alone."""


@functools.lru_cache(maxsize=512)
def _segments(text: str, fine: bool = False) -> tuple:
    """pykakasi's (or Sudachi's) segments for `text`, kept for the last few
    hundred; the tuples are shared, and failures are not kept."""
    got = _sudachi_segments(text, fine) if _sudachi() else None

    if got is not None:
        return got

    segs = [dict(x) for x in _kakasi().convert(text)]

    for i, seg in enumerate(segs):
        orig = seg.get("orig", "") or ""

        if not i or not orig or orig.strip("々〻"):
            continue

        # 々 the dictionary does not know with its kanji (燦々) comes back
        # alone as "(kurikaesi)", its own name; it says the kanji again.
        prev = segs[i - 1].get("orig", "") or ""

        if not prev or not KANJI.match(prev[-1]):
            continue

        last = (segs[i - 1] if len(prev) == 1
                else (list(_kakasi().convert(prev[-1])) or [{}])[0])
        n = len(orig)

        for key in ("hira", "kana", "hepburn", "kunrei", "passport"):
            if last.get(key):
                seg[key] = last[key] * n

    return tuple(segs)


QUOTING = "「」『』"


def _quotes(orig: str, rom: str) -> str:
    """`rom` with the brackets pykakasi made of 「」『』 written as quotes again."""
    if not any(ch in QUOTING for ch in orig):
        return rom

    marks = iter([ch for ch in orig if ch in QUOTING + "()（）"])
    out = []

    for ch in rom:
        if ch in "()":
            mark = next(marks, None)

            out.append('"' if mark is not None and mark in QUOTING else ch)
        else:
            out.append(ch)

    return "".join(out)


def _convert(k, text: str, fine: bool = False) -> list[dict]:
    """pykakasi's segments for `text`, their "hepburn" read through _hep.

    Also carries a っ across a segment boundary: 眠っちゃう comes back as 眠っ +
    ちゃう, and each half read alone is "nemutsu" + "chau".
    """
    segs = [dict(x, hepburn=_hep(x)) for x in _segments(text, fine)]

    for seg in segs:
        alone = SOLO_KANJI.get(seg.get("orig", ""))

        if alone:
            seg["hepburn"] = alone

        seg["hepburn"] = _quotes(seg.get("orig", "") or "", seg["hepburn"])

    for a, b in zip(segs, segs[1:]):
        h, nxt = a.get("hira", "") or "", b["hepburn"]

        if (h.endswith("っ") and a["hepburn"].endswith("tsu")
                and nxt[:1].isalpha() and nxt[0] not in "aeiou"):
            a["hepburn"] = a["hepburn"][:-3]
            b["hepburn"] = ("c" if nxt.startswith("ch") else nxt[0]) + nxt

    return segs


def reading(text: str) -> str:
    """A whole string's romaji. The particles are read here too.

    They were not, and that was the single-string path quietly disagreeing
    with line_readings about the same sentence -- see particle_rom, which is
    defined below this because the table it needs is.
    """
    k = _kakasi()

    if not k or not text:
        return ""

    text = canon(text)

    try:
        out, at = [], 0

        for seg in _convert(k, text):
            src = seg.get("orig", "") or ""

            out.append(particle_rom(src, seg["hepburn"],
                                    at_start=(at == 0)))
            at += len(src)

        return re.sub(r"\d+", lambda m: " " + _digits_read(m.group()) + " ",
                      "".join(out)).strip()
    except Exception:
        return ""


PARTICLES = {"は": "wa", "へ": "e", "を": "o"}

_PARTICLE_SAID = {"は": ("ha", "wa"), "へ": ("he", "e"), "を": ("wo", "o")}
_ALL_KANA = re.compile(r"^[぀-ゟ゠-ヿー]+$")


def particle_rom(src: str, rom: str, at_start: bool = False) -> str:
    """A segment's reading with は/へ/を read as particles (wa, e, o) where the
    segment is that particle or an all-kana word ending in it. `at_start`
    guards は."""
    src = (src or "").strip()

    if not src or not rom:
        return rom

    if src in PARTICLES:
        return rom if (at_start and src == "は") else PARTICLES[src]

    if len(src) > 1 and _ALL_KANA.match(src):
        said, want = _PARTICLE_SAID.get(src[-1], (None, None))

        if said and rom.endswith(said):
            return rom[:-len(said)] + want

    return rom


def mora_cut(rom: str, cut: int, low: int) -> int:
    """Nudge a split point onto a mora boundary.

    Dividing a reading by character share alone lands mid-syllable -- "fut|ari",
    "shiz|umu". Japanese mora end on a vowel or on n, so slide the cut to the
    nearest such position and the karaoke fill steps in whole sounds.
    """
    if cut <= low or cut >= len(rom):
        return cut

    for delta in (0, -1, 1, -2, 2):
        i = cut + delta

        if low < i < len(rom) and _seam_ok(rom.lower(), i):
            return i

    return cut


def _seam_ok(rom: str, i: int) -> bool:
    """Whether a syllable may end before rom[i]: after a vowel, after an n
    that is ん (not before a vowel: ni|ai), or inside a doubled consonant,
    which goes hak|ka as がっ|こう does."""
    a, b = rom[i - 1], rom[i]

    if b not in "aeiou" and (rom[i + 1:i + 2] == b or rom[i:i + 3] == "tch"):
        return False

    if a in "aeiou":
        return True

    if a == "n":
        return b not in "aeiouy'"

    return a == b or rom[i - 1:i + 2] == "tch"


_UNVOICED = {"g": "k", "z": "s", "j": "sh", "d": "t", "b": "h", "p": "h",
             "f": "h", "ch": "sh", "ts": "s"}


def _kasane(rom: str, before: int):
    """X々 read as one sound twice (rara, taka|daka -- the second may be
    voiced): (what goes before, X's, 々's), or None. `before` letters at
    least are left for the pieces in front."""

    def onset(r):
        m = re.match(r"[^aeiou]*", r)

        return _UNVOICED.get(m.group(), m.group()), r[m.end():]

    for j in range(len(rom) - 1, 0, -1):
        o2, v2 = onset(rom[j:])

        for i in range(j - 1, before - 1, -1):
            if (i and not _seam_ok(rom, i)) or not _seam_ok(rom, j):
                continue

            o1, v1 = onset(rom[i:j])

            if v1 and v1 == v2 and o1 == o2:
                return rom[:i], rom[i:j], rom[j:]

    return None


TRAILING_KANA = "っゃゅょぁぃぅぇぉゎーッャュョァィゥェォヮ"
SMALL_VOWELS = "ぁぃぅぇぉゃゅょゎァィゥェォャュョヮー"


def kana_cut(read: str, cut: int, low: int) -> int:
    """Nudge a split point in a kana reading onto a mora boundary (small kana
    and ー stay with the character before)."""
    while low < cut < len(read) and read[cut] in TRAILING_KANA:
        cut += 1

    return cut


_DIGITS = ["", "ichi", "ni", "san", "yon", "go", "roku", "nana", "hachi", "kyuu"]
_TENS = {1: "juu"}
_HUNDREDS = {1: "hyaku", 3: "sanbyaku", 6: "roppyaku", 8: "happyaku"}
_THOUSANDS = {1: "sen", 3: "sanzen", 8: "hassen"}


def _digits_read(digits: str) -> str:
    """A number as said; one with a leading 0 is said a digit at a time:
    00 is "zero zero" (Ado's 0), 007 "zero zero nana"."""
    if len(digits) > 1 and digits[0] == "0":
        return " ".join(number_reading(int(d)) for d in digits)

    return number_reading(int(digits))


def number_reading(n: int) -> str:
    """A number as said in Japanese, in Hepburn, up to 9999, with its own sound
    changes but no counter's."""
    if n == 0:
        return "zero"

    if n > 9999:
        return str(n)

    out = []
    th, n = divmod(n, 1000)

    if th:
        out.append(_THOUSANDS.get(th, _DIGITS[th] + "sen"))

    hu, n = divmod(n, 100)

    if hu:
        out.append(_HUNDREDS.get(hu, _DIGITS[hu] + "hyaku"))

    te, n = divmod(n, 10)

    if te:
        out.append(_TENS.get(te, _DIGITS[te] + "juu"))

    if n:
        out.append(_DIGITS[n])

    return "".join(out)


_INLINE_RUBY = re.compile(r"[(（]([぀-ヿー]+)[)）]")


def ruby_blocks(text: str) -> list[tuple[int, int, int]]:
    """A reading written in brackets after kanji, 傾(かぶ): (where the kanji
    it reads start, where the bracket opens, where it closes + 1). The kanji
    are the last word pykakasi finds before the bracket (異端|傾)."""
    out = []

    for m in _INLINE_RUBY.finditer(text):
        p0 = m.start()

        if not p0 or not KANJI.match(text[p0 - 1]):
            continue

        k0 = p0 - 1

        try:
            at = 0

            for seg in _segments(canon(text[:p0])):
                orig = seg.get("orig", "") or ""

                if at + len(orig) >= p0:
                    k0 = at

                    break

                at += len(orig)
        except Exception:
            pass

        while k0 < p0 - 1 and not KANJI.match(text[k0]):
            k0 += 1

        while k0 < p0 - 1 and not all(KANJI.match(c) for c in text[k0:p0]):
            k0 += 1

        out.append((k0, p0, m.end()))

    return out


_VOICED = str.maketrans("かきくけこさしすせそたちつてとはひふへほ",
                        "がぎぐげござじずぜぞだぢづでどばびぶべぼ")
_ALT = {"は": ("は", "わ"), "へ": ("へ", "え"), "を": ("を", "お")}


def _sound(rom: str) -> str:
    """A romaji spelling folded so Hepburn variants compare equal: case,
    accents, long vowels (ou/oo/ō), wo/o, dz/z, tch/cch, mp/np."""
    s = unicodedata.normalize("NFKD", rom or "").lower()
    s = "".join(c for c in s if "a" <= c <= "z")

    for a, b in (("tch", "cch"), ("dz", "z"), ("wo", "o"), ("mp", "np"),
                 ("mb", "nb"), ("ou", "o"), ("oo", "o"), ("uu", "u"),
                 ("aa", "a"), ("ii", "i"), ("ee", "e"), ("ei", "e")):
        s = s.replace(a, b)

    return s


def _kana_rom(kana: str) -> str:
    k = _kakasi()

    return "".join(_hep(dict(x)) for x in k.convert(kana)) if k and kana else ""


@functools.lru_cache(maxsize=4096)
def _kanji_kana(run: str, okuri: str = "") -> tuple:
    """Every reading pykakasi's dictionary lists for the kanji `run`: as a
    word, as the word with its okurigana (解っ わかっ), else a kanji at a
    time with rendaku and a final っ (一歩 いっぽ). Capped."""
    try:
        from pykakasi.kanji import Kanwa

        kw = Kanwa()
    except Exception:
        return ()

    def look(key):
        return [y for y, _t in (kw.load(key) or {}).get(key, [])]

    out = look(run)

    for n in range(1, len(okuri) + 1):
        out += [y[:-n] for y in look(run + okuri[:n])
                if y.endswith(okuri[:n]) and len(y) > n]

    if okuri:
        # a verb's stem from any of its listed forms: 疼く うず|く, for 疼いて
        table = kw.load(run) or {}

        out += [y[:-1] for key, ys in table.items()
                if len(key) == len(run) + 1 and key.startswith(run)
                and KANA.match(key[-1])
                for y, _t in ys if y.endswith(key[-1]) and len(y) > 1]

    if not out:
        combos = [""]

        for i, ch in enumerate(run):
            alone = look(ch) or [ch]
            each = set(alone)

            if i:
                each |= {y[:1].translate(_VOICED) + y[1:] for y in alone}

            if i < len(run) - 1:
                each |= {y[:-1] + "っ" for y in alone if y[-1:] in "つくちき"}

            combos = [c + y for c in combos for y in each][:96]

        out = combos

    # an okurigana the reading already ends in comes off: 好し is よ+し
    out += [y[:-m] for y in list(out) for m in (1, 2)
            if okuri and len(y) > m and okuri.startswith(y[-m:])]
    return tuple(dict.fromkeys(out))


def _piece_kana(text: str, after: str = "") -> list[str]:
    """Kana spellings a piece could be read as: its kana as written, its
    kanji by `_kanji_kana` (okurigana from `after`, the next piece, when it
    ends on one), Latin and marks as themselves. Capped."""
    units = re.findall(r"[㐀-䶿一-鿿々〻]+|[぀-ヿー]+|[^㐀-䶿一-鿿々〻぀-ヿー]+",
                       canon(text))
    combos = [""]

    for i, u in enumerate(units):
        if _HAS_KANJI.match(u):
            nxt = units[i + 1] if i + 1 < len(units) else canon(after)
            okuri = re.match(r"[぀-ヿー]*", nxt).group()
            each = list(_kanji_kana(u, _hira(okuri)))
        elif KANA.match(u):
            each = list(_ALT.get(u, (_hira(u),)))
        else:
            each = [u]

        if not each:
            return []

        combos = [c + y for c in combos for y in each][:160]

    return combos


def fit_readings(texts: list[str], readings: list[str], said: str) -> list[str]:
    """`readings` with the pieces Genius (`said`) disagrees with read again
    from the dictionary's other readings, where one spells exactly what it
    has there: 相も変わらず ai, not sou. The rest are left as they were."""
    n = len(texts)

    if n != len(readings) or not said or _kakasi() is None:
        return list(readings)

    want = _sound(said)
    mine = [_sound(r) for r in readings]

    from difflib import SequenceMatcher

    starts, at = [], 0

    for m in mine:
        starts.append(at)
        at += len(m)

    joined = "".join(mine)
    good = [False] * n
    where = [None] * n

    for a, b, size in SequenceMatcher(None, joined, want,
                                      autojunk=False).get_matching_blocks():
        for i in range(n):
            lo, hi = starts[i], starts[i] + len(mine[i])

            if mine[i] and a <= lo and hi <= a + size:
                good[i], where[i] = True, (b + lo - a, b + hi - a)

    out = list(readings)
    i = 0

    while i < n:
        if good[i] or not (KANA.search(texts[i]) or _HAS_KANJI.search(texts[i])):
            i += 1
            continue

        j = i

        while j < n and not good[j]:
            j += 1

        # Then with a neighbour: 宴 read "en" was found in "hagan-en-o", and hid itself.
        for a, b in ((i, j), (i - 1, j), (i, j + 1), (i - 1, j + 1)):
            if a < 0 or b > n or b - a > 6:
                continue

            lo = where[a - 1][1] if a and where[a - 1] else (0 if a == 0 else None)
            hi = where[b][0] if b < n and where[b] else (len(want) if b == n else None)
            got = _fit_span(texts[a:b], want[lo:hi], texts[b] if b < n else "") \
                if lo is not None and hi is not None and lo <= hi else None

            if got and (a, b) != (i, j):    # what was read right stays as it was written
                got = out[a:b] if _sound("".join(got)) == _sound("".join(out[a:b])) else [
                    g if _sound(g) != m else o for g, m, o in zip(got, mine[a:b], out[a:b])]

            if got:
                out[a:b] = got

                break

        i = j

    return out


def _fit_span(texts: list[str], target: str, after: str = ""):
    """Per-piece romaji for `texts` that sound exactly like `target`;
    `after` is the piece that follows, for okurigana."""
    options = [_piece_kana(t, texts[k + 1] if k + 1 < len(texts) else after)
               for k, t in enumerate(texts)]

    if not all(options):
        return None

    found = []

    def walk(k, acc):
        if found:
            return

        if k == len(texts):
            if _sound(_said("".join(acc))) == target:
                found.append(list(acc))

            return

        for y in options[k]:
            head = _sound(_said("".join(acc) + y))

            if y.endswith("っ") or target.startswith(head):
                walk(k + 1, acc + [y])

            if found:
                return

    walk(0, [])

    # A kanji no dictionary reads (啊) comes back as itself: there is no kana to split.
    if not found or any(_HAS_KANJI.search(y) for y in found[0]):
        return None

    return _split_kana(found[0])


def _said(kana: str) -> str:
    """Romaji for a kana run; a っ it ends on is a stop, not "tsu"."""
    rom = _kana_rom(kana)

    return rom[:-3] if kana[-1:] in "っッ" and rom.endswith("tsu") else rom


def _split_kana(kanas: list[str]) -> list[str]:
    """Romaji for each of these kana pieces, read as one run (っ carried)."""
    whole = _said("".join(kanas))
    out, at = [], 0

    for idx, y in enumerate(kanas):
        rom = _kana_rom("".join(kanas[:idx + 1]))
        cut = len(rom)

        if y.endswith("っ") and idx + 1 < len(kanas):
            nxt = _kana_rom(kanas[idx + 1])[:1]
            cut = len(_kana_rom("".join(kanas[:idx + 1])[:-1])) + (
                1 if nxt and nxt not in "aeiou" else 0)

        out.append(whole[at:cut] if cut >= at else "")

        at = max(at, cut)

    out[-1] += whole[at:] if at < len(whole) else ""
    return out


def line_readings(texts: list[str]) -> tuple[list[str], list[int]]:
    """Readings for a whole line, romanised in context and handed back per
    syllable, with the romaniser word index each came from."""
    out = [""] * len(texts)
    owner = [-1] * len(texts)
    k = _kakasi()
    texts = [canon(t) for t in texts]
    joined = "".join(texts)

    if not k or not joined.strip():
        return out, owner

    spans, n = [], 0

    for t in texts:
        spans.append((n, n + len(t)))
        n += len(t)

    try:
        # Sudachi's morphemes, not its words: a long word's reading shared
        # by character over many syllables lands its seams badly.
        segments = _convert(k, joined, fine=True)
    except Exception:
        return out, owner

    pos = 0

    for number, seg in enumerate(segments):
        src = seg.get("orig", "") or ""
        rom = seg["hepburn"].strip()
        a, b = pos, pos + len(src)
        pos = b

        if not src:
            continue

        rom = particle_rom(src, rom, at_start=(a == 0))
        touched = [i for i, (x, y) in enumerate(spans) if x < b and y > a and y > x]

        if not touched:
            continue

        for i in touched:
            if owner[i] < 0:
                owner[i] = number

        if len(touched) == 1:
            out[touched[0]] += rom
            continue

        pieces = [src[max(a, spans[i][0]) - a:min(b, spans[i][1]) - a] for i in touched]

        if rom == src:
            shares = pieces
        else:
            shares = (_kana_shares(pieces, rom) if _ALL_KANA.match(src) else None) or _word_shares(pieces, rom)

        for i, share in zip(touched, shares):
            out[i] += share

    _say_brackets_once(joined, spans, out)

    for i, t in enumerate(texts):
        stripped = t.strip()

        if stripped in PARTICLES and (i or stripped != "は"):
            out[i] = PARTICLES[stripped]

    _read_numbers(texts, out)
    _place_small_tsu(texts, out)

    return out, owner


def _kana_shares(pieces: list[str], rom: str) -> list[str] | None:
    """What each piece of an all-kana word reads as, for the word's own reading `rom`; None where a
    piece reads as nothing by itself."""
    read = [reading(p) for p in pieces]

    for j in range(len(pieces) - 1):
        nxt = read[j + 1]

        if pieces[j][-1:] in ("っ", "ッ") and nxt[:1].isalpha() \
                and nxt[0] not in "aeiou":
            dub = "c" if nxt.startswith("ch") else nxt[0]
            stem = pieces[j].rstrip("っッ")
            read[j] = (reading(stem) if stem else "") + dub

    for j in range(1, len(pieces)):
        lead = len(pieces[j]) - len(pieces[j].lstrip(SMALL_VOWELS))

        if not lead:
            continue

        both = reading(pieces[j - 1] + pieces[j][:lead])

        if len(both) >= 2:
            read[j - 1] = both[:-1]
            read[j] = both[-1] + reading(pieces[j][lead:])

    # _convert moved a っ's consonant onto this segment ("tteiro"
    # after 黙っ); the pieces read alone lose it.
    if (len(rom) > 1 and rom[0] == rom[1] and rom[0] not in "aeiou"
            and "".join(read) == rom[1:]):
        read[0] = rom[0] + read[0]

    head = "".join(read[:-1])

    if not all(read):
        return None

    if rom != "".join(read) and rom.startswith(head) and len(rom) > len(head):
        read[-1] = rom[len(head):]

    return read


def _word_shares(pieces: list[str], rom: str) -> list[str]:
    """The reading of a word with kanji in it, shared out over the pieces it was cut into."""
    kana = [reading(p) if _ALL_KANA.match(p) else "" for p in pieces]
    lo, hi, rest = 0, len(pieces), rom

    while (hi - lo > 1 and kana[hi - 1] and rest.endswith(kana[hi - 1])
           and len(rest) > len(kana[hi - 1])):
        rest, hi = rest[:-len(kana[hi - 1])], hi - 1

    while (hi - lo > 1 and kana[lo] and rest.startswith(kana[lo])
           and len(rest) > len(kana[lo])):
        rest, lo = rest[len(kana[lo]):], lo + 1

    # Kana at either end read as themselves (寝転ぶ is ne|koro|bu, not
    # ne|ko|robu): only the kanji between share what is left.
    before, mid, after = kana[:lo], pieces[lo:hi], kana[hi:]
    rom = rest

    if (len(mid) in (2, 3) and mid[-1] == "々" and KANJI.match(mid[-2])):
        got = _kasane(rom, len(mid) - 2)

        if got and bool(got[0]) == (len(mid) == 3):
            return before + [x for x in got if x] + after

    # Seams where each piece's own dictionary reading puts them (生き|様
    # iki|zama, 始|ま|っ haji|ma|t), before sharing out by characters.
    got = _fit_span(mid, _sound(rom)) if 1 < len(mid) <= 6 else None

    if got and len(got) == len(mid) and all(got):
        return before + list(got) + after

    total = sum(map(len, mid)) or 1
    acc = cut_prev = 0
    shares = []

    for j, piece in enumerate(mid):
        acc += len(piece)

        left = len(mid) - 1 - j
        cut = len(rom) if not left else round(len(rom) * acc / total)
        cut = mora_cut(rom, cut, cut_prev)
        cut = max(cut, min(cut_prev + 1, len(rom) - left))
        cut = min(cut, len(rom) - left) if left else cut

        shares.append(rom[cut_prev:cut])

        cut_prev = cut

    return before + shares + after


def _say_brackets_once(joined: str, spans: list[tuple], out: list[str]) -> None:
    """A reading written in brackets after its kanji is said once, in place in `out`."""
    # 傾(かぶ): the bracket is the kanji's reading, said once. A piece
    # holding both reads as the kana; split apart, the kana carry it.
    for k0, p0, p1 in ruby_blocks(joined):
        for i, (x, y) in enumerate(spans):
            if not (x < p1 and y > k0):
                continue

            said = "".join(c for j, c in enumerate(joined[x:y], x)
                           if not (k0 <= j < p0 or j in (p0, p1 - 1)))
            out[i] = reading(said) if said.strip() else ""


def _read_numbers(texts: list[str], out: list[str]) -> None:
    """Digits read out in place in `out`, and the mark of a range between two of them."""
    for i, t in enumerate(texts):
        if not re.search(r"\d", t):
            continue

        nxt = texts[i + 1] if i + 1 < len(texts) else ""
        r = re.sub(r"\d+", lambda m: _digits_read(m.group()), out[i])

        if re.search(r"\d", t) and (re.search(r"\d\s*[~〜～]", t) or
                                     (re.search(r"[~〜～]\s*$", t) and re.match(r"\s*\d", nxt))):
            r = re.sub(r"[~〜～]", "kara", r)

        out[i] = r


def _place_small_tsu(texts: list[str], out: list[str]) -> None:
    """A っ at the end of a piece, in place in `out`: the consonant it doubles, or nothing."""
    for i in range(1, len(texts) - 1):
        nxt = out[i + 1]

        if (texts[i].strip() in ("っ", "ッ") and len(nxt) > 1
                and (nxt[0] == nxt[1] or nxt.startswith("cch"))
                and nxt[0] not in "aeiou"):
            out[i - 1] += out[i]

            out[i], out[i + 1] = nxt[0], nxt[1:]

    # The same for a syllable that ENDS in っ (待っ|て, the editor's split by
    # syllable): _convert carried the doubled consonant onto the next segment,
    # "ma" + "tte", where the syllable is mat-te, as がっ|こう is gak-kou.
    for i in range(len(texts) - 1):
        nxt, mine = out[i + 1], texts[i].strip()

        if (len(mine) > 1 and mine[-1] in "っッ" and len(nxt) > 1
                and (nxt[0] == nxt[1] or nxt.startswith("cch"))
                and nxt[0] not in "aeiou" and out[i]
                and out[i][-1:] in "aeiou"):
            out[i], out[i + 1] = out[i] + nxt[0], nxt[1:]

    # っ before a vowel or a pause is a stop, unwritten: まっ|いっか is
    # ma|ikka, あっ is a -- not "matsu", "atsu".
    for i, t in enumerate(texts):
        mine = t.strip()

        if len(mine) < 2 or mine[-1] not in "っッ" or not out[i].endswith("tsu"):
            continue

        nxt = next((r.strip() for r in out[i + 1:] if r.strip()), "")

        if not nxt[:1].isalpha() or nxt[0].lower() in "aeiou":
            out[i] = out[i][:-3]


def _ruby(src: str, hira: str) -> tuple[int, int, str]:
    """Strip the okurigana off a segment: which slice of it needs a reading.

    A reading is set over the kanji only -- 動き is furigana'd as うご above 動,
    not うごき above both characters, because the き is already there to read.
    So peel matching kana off each end and keep what is left.
    """
    i = 0

    while (i < len(src) and i < len(hira) and src[i] == hira[i]
           and not KANJI.match(src[i])):
        i += 1

    j = 0

    while (j < len(src) - i and j < len(hira) - i
           and src[len(src) - 1 - j] == hira[len(hira) - 1 - j]
           and not KANJI.match(src[len(src) - 1 - j])):
        j += 1

    return i, len(src) - j, hira[i:len(hira) - j]


_HAS_KANJI = re.compile(r"[㐀-䶿一-鿿々〻]")


def _kana_twice(read: str, before: int):
    """X々 in kana, one sound twice (ら|ら, たか|だか): (what goes before,
    X's, 々's), or None; `before` pieces in front each need a kana."""

    def bare(k):
        return "".join(c for c in unicodedata.normalize("NFD", k)
                       if c not in "\u3099\u309a")

    for m in range(len(read) // 2, 0, -1):
        front = read[:-2 * m]

        if len(front) < before or (before == 0 and front):
            continue

        a, b = read[-2 * m:-m], read[-m:]

        if bare(a) == bare(b):
            return front, a, b

    return None


def furigana(texts: list[str]) -> list[list[tuple[int, int, str]]]:
    """Kana readings for the kanji in each piece of a line, as (first, last +
    1, reading) per piece, segmented over the whole line."""
    out: list[list[tuple[int, int, str]]] = [[] for _ in texts]
    k = _kakasi()
    joined = "".join(texts)

    if not k or not KANJI.search(joined):
        return out

    spans, n = [], 0

    for t in texts:
        spans.append((n, n + len(t)))
        n += len(t)

    try:
        segments = _segments(joined)
    except Exception:
        return out

    written = ruby_blocks(joined)
    pos = 0

    for seg in segments:
        src = seg.get("orig", "") or ""
        hira = (seg.get("hira", "") or "").strip()
        a, b = pos, pos + len(src)
        pos = b

        if not src or not hira or not _HAS_KANJI.search(src):
            continue

        lo, hi, read = _ruby(src, hira)

        if not read or hi <= lo:
            continue

        lo, hi = a + lo, a + hi

        if any(k0 <= lo and hi <= p0 for k0, p0, _p1 in written):
            continue   # its reading is written beside it: 傾(かぶ)

        touched = [i for i, (x, y) in enumerate(spans) if x < hi and y > lo]

        if not touched:
            continue

        if len(touched) == 1:
            i = touched[0]

            out[i].append((lo - spans[i][0], hi - spans[i][0], read))
            continue

        parts = [joined[max(lo, spans[i][0]):min(hi, spans[i][1])]
                 for i in touched]
        twice = _kana_twice(read, len(touched) - 2) if (
            len(touched) in (2, 3) and parts[-1] == "々") else None

        if twice:
            for i, part in zip(touched, [x for x in twice if x]):
                x, y = spans[i]

                out[i].append((max(lo, x) - x, min(hi, y) - x, part))

            continue

        total = sum(min(hi, spans[i][1]) - max(lo, spans[i][0]) for i in touched) or 1
        acc = cut_prev = 0

        for m, i in enumerate(touched):
            acc += min(hi, spans[i][1]) - max(lo, spans[i][0])

            cut = len(read) if m == len(touched) - 1 else round(len(read) * acc / total)
            cut = kana_cut(read, cut, cut_prev)
            part = read[cut_prev:cut]
            cut_prev = cut

            if part:
                x, y = spans[i]

                out[i].append((max(lo, x) - x, min(hi, y) - x, part))

    return out
