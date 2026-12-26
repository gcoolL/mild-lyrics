"""Cyrillic, Greek, Arabic, Hebrew, Armenian, Georgian, Korean and Chinese in Latin letters."""

from __future__ import annotations

import time

from .scripts import ARABIC, HAN, HEBREW

CYR_LATIN = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "'", "э": "e", "ю": "yu", "я": "ya",
    "є": "ye", "і": "i", "ї": "yi", "ґ": "g", "ў": "w", "ђ": "dj",
    "ј": "j", "љ": "lj", "њ": "nj", "ћ": "c", "џ": "dz", "ѓ": "gj",
    "ќ": "kj", "ѕ": "dz",
}


def cyrillic_reading(text: str) -> str:
    """Cyrillic in Latin letters, one character at a time, case kept."""
    out = []

    for ch in str(text or ""):
        low = ch.lower()
        r = CYR_LATIN.get(low)

        if r is None:
            out.append(ch)
        elif ch != low and r:
            out.append(r[0].upper() + r[1:])
        else:
            out.append(r)

    return "".join(out)


GR_LATIN = {
    "α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i",
    "θ": "th", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y",
    "φ": "f", "χ": "ch", "ψ": "ps", "ω": "o", "ϊ": "i", "ϋ": "y",
    ";": "?", "·": ";",
}
GR_VOICELESS = set("θκξπσςτφχψ")


def _cased(src: str, r: str) -> str:
    return r[:1].upper() + r[1:] if r and src != src.lower() else r


def greek_reading(text: str) -> str:
    """Greek in Latin letters: ELOT 743, accents dropped, case kept."""
    import unicodedata

    chars = []

    for ch in str(text or ""):
        base = unicodedata.normalize("NFD", ch)
        keep = base[0] + ("̈" if "̈" in base else "")

        chars.append(unicodedata.normalize("NFC", keep))

    out, i, n = [], 0, len(chars)

    while i < n:
        ch = chars[i]
        low = ch.lower()
        nxt = chars[i + 1].lower() if i + 1 < n else ""
        after = chars[i + 2].lower() if i + 2 < n else ""
        start = i == 0 or not chars[i - 1].isalpha()
        pair = low + nxt
        r = None

        if pair == "ου":
            r = "ou"
        elif pair in ("αυ", "ευ", "ηυ"):
            head = GR_LATIN[low]
            r = head + ("f" if (not after or after in GR_VOICELESS
                                or not after.isalpha()) else "v")
        elif pair == "μπ":
            r = "b" if start else "mp"
        elif pair == "ντ":
            r = "d" if start else "nt"
        elif pair == "γκ":
            r = "g" if start else "ng"
        elif pair in ("γγ", "γξ", "γχ"):
            r = "n" + GR_LATIN[nxt]

        if r is not None:
            out.append(_cased(ch, r))
            i += 2
            continue

        r = GR_LATIN.get(low)

        out.append(ch if r is None else _cased(ch, r))
        i += 1

    return "".join(out)


AR_LATIN = {
    "ء": "'", "آ": "a", "أ": "a", "إ": "i", "ؤ": "'", "ئ": "'", "ا": "a",
    "ب": "b", "ة": "a", "ت": "t", "ث": "th", "ج": "j", "ح": "h", "خ": "kh",
    "د": "d", "ذ": "dh", "ر": "r", "ز": "z", "س": "s", "ش": "sh", "ص": "s",
    "ض": "d", "ط": "t", "ظ": "z", "ع": "'", "غ": "gh", "ف": "f", "ق": "q",
    "ك": "k", "ل": "l", "م": "m", "ن": "n", "ه": "h", "ى": "a", "ٱ": "a",
    "پ": "p", "چ": "ch", "ژ": "zh", "گ": "g", "ک": "k", "ڤ": "v", "ڨ": "g",
    "ٹ": "t", "ڈ": "d", "ڑ": "r", "ں": "n", "ہ": "h", "ھ": "h", "ۃ": "a",
    "ے": "e", "ۀ": "e",
    "،": ",", "؛": ";", "؟": "?", "٪": "%", "ـ": "",
}
AR_HARAKA = {"َ": "a", "ُ": "u", "ِ": "i", "ً": "an",
             "ٌ": "un", "ٍ": "in", "ْ": "", "ٰ": "a"}
AR_VOWELS = "aeiou"


def _digit(ch: str) -> str | None:
    import unicodedata

    if ch.isdigit() and not ch.isascii():
        try:
            return str(unicodedata.digit(ch))
        except ValueError:
            return None

    return None


def arabic_reading(text: str) -> str:
    """Arabic in Latin letters, a letter at a time (و/ي by position, "al-",
    shadda doubles)."""
    s = str(text or "")
    out: list[str] = []
    i, n = 0, len(s)

    while i < n:
        ch = s[i]
        prev_letter = i > 0 and ARABIC.match(s[i - 1]) is not None
        start = not prev_letter and not (out and out[-1][-1:].isalpha())

        if start and s.startswith("ال", i) and i + 2 < n and ARABIC.match(s[i + 2]):
            out.append("al-")
            i += 2
            continue

        if ch in AR_HARAKA:
            out.append(AR_HARAKA[ch])
        elif ch == "ّ":
            last = out[-1] if out else ""

            if last and last[-1] not in AR_VOWELS:
                out.append(last[-1])
        elif ch in ("و", "ي", "ی"):
            nxt = s[i + 1] if i + 1 < n else ""
            before = "".join(out)[-1:]
            consonant = start or (before != "" and before in AR_VOWELS) or (
                nxt != "" and (nxt in AR_HARAKA or nxt in "\u0627\u0648\u064a\u06cc\u0651"))

            if ch == "و":
                out.append("w" if consonant else "u")
            else:
                out.append("y" if consonant else "i")
        elif ch in AR_LATIN:
            out.append(AR_LATIN[ch])
        elif _digit(ch) is not None:
            out.append(_digit(ch))
        elif ARABIC.match(ch):
            out.append("")
        else:
            out.append(ch)

        i += 1

    return "".join(out)


HE_LATIN = {
    "א": "", "ב": "v", "ג": "g", "ד": "d", "ה": "h", "ז": "z", "ח": "ch",
    "ט": "t", "כ": "kh", "ך": "kh", "ל": "l", "מ": "m", "ם": "m", "נ": "n",
    "ן": "n", "ס": "s", "ע": "", "פ": "f", "ף": "f", "צ": "ts", "ץ": "ts",
    "ק": "k", "ר": "r", "ש": "sh", "ת": "t", "־": "-", "׳": "", "״": "",
}
HE_HARD = {"ב": "b", "כ": "k", "ך": "k", "פ": "p", "ף": "p"}
HE_GERESH = {"ג": "j", "ז": "zh", "צ": "ch", "ץ": "ch", "ת": "th"}
HE_NIQQUD = {"ְ": "", "ֱ": "e", "ֲ": "a", "ֳ": "o",
             "ִ": "i", "ֵ": "e", "ֶ": "e", "ַ": "a",
             "ָ": "a", "ֹ": "o", "ֺ": "o", "ֻ": "u",
             "ׇ": "o"}


def hebrew_reading(text: str) -> str:
    """Hebrew in Latin letters, a letter at a time: consonants, matres
    lectionis, niqqud, dagesh, sin dot, geresh."""
    s = str(text or "")
    out: list[str] = []
    i, n = 0, len(s)

    while i < n:
        ch = s[i]
        marks = ""
        j = i + 1

        while j < n and "֑" <= s[j] <= "ׇ" and s[j] not in "־׀׃׆":
            marks += s[j]
            j += 1

        if j < n and s[j] in "׳'":
            marks += "׳"
            j += 1

        start = i == 0 or not HEBREW.match(s[i - 1])
        final = j >= n or not HEBREW.match(s[j])

        if ch == "ו":
            if "ּ" in marks and not start:
                r = "u"
            elif "ֹ" in marks:
                r = "o"
            elif start or any(m in HE_NIQQUD and HE_NIQQUD[m] for m in marks):
                r = "v"
            else:
                r = "o"
        elif ch == "י":
            r = "y" if start or any(m in HE_NIQQUD and HE_NIQQUD[m] for m in marks) else "i"
        elif ch == "ש":
            r = "s" if "ׂ" in marks else "sh"
        elif ch == "א" and start and s[j:j + 1] not in ("ו", "י"):
            r = "a" if not any(HE_NIQQUD.get(m) for m in marks) else ""
        elif ch == "ה" and final and not start:
            r = "a"
        elif "׳" in marks and ch in HE_GERESH:
            r = HE_GERESH[ch]
        elif ch in HE_HARD and ("ּ" in marks or start):
            r = HE_HARD[ch]
        elif ch in HE_LATIN:
            r = HE_LATIN[ch]
        elif HEBREW.match(ch):
            r = ""
        else:
            r = ch

        vowel = "".join(HE_NIQQUD.get(m, "") for m in marks
                        if not (ch == "ו" and m in "ֹּ"))

        out.append(r + vowel)

        i = j

    return "".join(out)


HY_LATIN = {
    "ա": "a", "բ": "b", "գ": "g", "դ": "d", "ե": "e", "զ": "z", "է": "e",
    "ը": "y", "թ": "t", "ժ": "zh", "ի": "i", "լ": "l", "խ": "kh", "ծ": "ts",
    "կ": "k", "հ": "h", "ձ": "dz", "ղ": "gh", "ճ": "ch", "մ": "m", "յ": "y",
    "ն": "n", "շ": "sh", "ո": "o", "չ": "ch", "պ": "p", "ջ": "j", "ռ": "r",
    "ս": "s", "վ": "v", "տ": "t", "ր": "r", "ց": "ts", "ւ": "v", "փ": "p",
    "ք": "k", "օ": "o", "ֆ": "f", "և": "ev", "։": ".", "՝": ",", "՞": "",
    "՜": "", "՛": "",
}


def armenian_reading(text: str) -> str:
    """Armenian in Latin letters (Eastern), with ու as u and case kept."""
    s = str(text or "")
    out, i = [], 0

    while i < len(s):
        ch = s[i]

        if ch.lower() == "ո" and s[i + 1:i + 2] == "ւ":
            out.append(_cased(ch, "u"))
            i += 2
            continue

        r = HY_LATIN.get(ch.lower())

        out.append(ch if r is None else _cased(ch, r))
        i += 1

    return "".join(out)


KA_LATIN = dict(zip(
    "აბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰ",
    ["a", "b", "g", "d", "e", "v", "z", "t", "i", "k'", "l", "m", "n", "o",
     "p'", "zh", "r", "s", "t'", "u", "p", "k", "gh", "q'", "sh", "ch", "ts",
     "dz", "ts'", "ch'", "kh", "j", "h"]))


def georgian_reading(text: str) -> str:
    """Georgian in Latin letters: the national system, ejectives marked '."""
    out = []

    for ch in str(text or ""):
        low = chr(ord(ch) - 0x0BC0) if "Ა" <= ch <= "Ჿ" else ch
        r = KA_LATIN.get(low)

        out.append(ch if r is None else _cased(ch if low == ch else ch.lower(), r))

    return "".join(out)


LETTERWISE = {"ru": cyrillic_reading, "el": greek_reading,
              "ar": arabic_reading, "he": hebrew_reading,
              "hy": armenian_reading, "ka": georgian_reading}

KO_LEAD = ("g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s", "ss", "",
           "j", "jj", "ch", "k", "t", "p", "h")
KO_VOWEL = ("a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae",
            "oe", "yo", "u", "wo", "we", "wi", "yu", "eu", "ui", "i")
KO_TAIL = ("", "k", "k", "k", "n", "n", "n", "t", "l", "k", "m", "l", "l", "l",
           "p", "l", "m", "p", "p", "t", "t", "ng", "t", "t", "k", "t", "p",
           "t")
KO_MOVE = ("", "g", "kk", "ks", "n", "nj", "n", "d", "r", "lg", "lm", "lb",
           "ls", "lt", "lp", "r", "m", "b", "ps", "s", "ss", "ng", "j", "ch",
           "k", "t", "p", "")
KO_BLEND = {("k", "n"): ("ng", "n"), ("k", "m"): ("ng", "m"),
            ("k", "r"): ("ng", "n"), ("n", "r"): ("l", "l"),
            ("l", "n"): ("l", "l"), ("l", "r"): ("l", "l"),
            ("p", "n"): ("m", "n"), ("p", "m"): ("m", "m"),
            ("p", "r"): ("m", "n"), ("t", "n"): ("n", "n"),
            ("t", "m"): ("n", "m"), ("t", "r"): ("n", "n"),
            ("ng", "r"): ("ng", "n"), ("m", "r"): ("m", "n")}
KO_ASPIRATE = {"g": "k", "d": "t", "j": "ch", "b": "p"}


def _ko_blocks(text: str) -> list[tuple]:
    """Each character with its (lead, vowel, tail), or None if it is not one."""
    out = []

    for ch in text:
        i = ord(ch) - 0xAC00

        out.append((ch, (i // 588, (i % 588) // 28, i % 28)
                    if 0 <= i < 11172 else None))

    return out


def hangul_pieces(text: str) -> list[str]:
    """Revised Romanisation, one string per character of `text`, with liaison,
    assimilation and ㅎ aspiration; no palatalisation."""
    parts = _ko_blocks(text)
    out = [""] * len(parts)
    carried = ""

    for n, (ch, jamo) in enumerate(parts):
        if jamo is None:
            out[n] = ch
            carried = ""

            continue

        lead, vowel, tail = jamo
        nxt = parts[n + 1][1] if n + 1 < len(parts) else None
        head = carried or KO_LEAD[lead]
        carried = ""
        prev = parts[n - 1][1] if n else None

        if prev is not None and prev[2] == 27 and head in KO_ASPIRATE:
            head = KO_ASPIRATE[head]

        out[n] = head + KO_VOWEL[vowel]

        if not tail:
            continue

        if nxt is None:
            out[n] += KO_TAIL[tail]
            continue

        nlead = nxt[0]

        if nlead == 11:
            move = KO_MOVE[tail]

            if len(move) > 1 and KO_TAIL[tail] == move[:1]:
                out[n] += move[:1]

                carried = move[1:]
            else:
                carried = move

            continue

        if nlead == 18:
            out[n] += KO_TAIL[tail]
            continue

        if tail == 27:
            if KO_LEAD[nlead] not in KO_ASPIRATE:
                out[n] += "t"

            continue

        blend = KO_BLEND.get((KO_TAIL[tail], KO_LEAD[nlead]))

        if blend is None:
            out[n] += KO_TAIL[tail]
        else:
            out[n] += blend[0]

            carried = blend[1]

    return out


def hangul_reading(text: str) -> str:
    """`hangul_pieces` as one string -- the whole line in Latin letters."""
    return "".join(hangul_pieces(text)) if text else ""


_PINYIN = None


def _pypinyin():
    """pypinyin if installed, else None."""
    global _PINYIN

    japanese_readers._READERS_USED = time.monotonic()

    if _PINYIN is None:
        try:
            from pypinyin import Style, pinyin

            _PINYIN = (pinyin, Style)
        except Exception:
            _PINYIN = False

    return _PINYIN or None


def pinyin_reading(text: str, tones: bool = True) -> list[str]:
    """Pinyin per character, read with the whole line for context; non-Han
    characters come back as themselves."""
    got = _pypinyin()

    if not got or not text:
        return [""] * len(text)

    pinyin, Style = got

    try:
        rows = pinyin(text, style=Style.TONE if tones else Style.NORMAL,
                      errors=lambda run: [run])
    except Exception:
        return [""] * len(text)

    out: list[str] = []

    for row in rows:
        piece = (row[0] if row else "") or ""

        if len(out) < len(text) and HAN.match(text[len(out)]):
            out.append(piece)
        else:
            out.extend([""] * max(1, len(piece)))

    return (out + [""] * len(text))[:len(text)]


# Imported last: what is in there builds on this file.
from . import japanese_readers  # noqa: E402
