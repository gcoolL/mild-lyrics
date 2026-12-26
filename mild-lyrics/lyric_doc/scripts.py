"""Which script a text is in, and whether it is one a reader may need romanised."""

from __future__ import annotations

import re
import unicodedata

CJK = re.compile(r"[぀-ヿ⺀-⿟㐀-䶿一-鿿]")
SCRIPTED = re.compile("[\u3040-\u30ff\u2e80-\u2fdf\u3400-\u4dbf\u4e00-\u9fff"
                      "\u1100-\u11ff\u3131-\u318e\uac00-\ud7a3\ud7b0-\ud7fb"
                      "\u0400-\u04ff\u0370-\u03ff\u1f00-\u1ffe\u0600-\u06ff"
                      "\u0750-\u077f\u08a0-\u08ff\ufb50-\ufdff\ufe70-\ufeff"
                      "\u0591-\u05c7\u05d0-\u05f4\ufb1d-\ufb4f\u0531-\u058f"
                      "\u10a0-\u10ff\u1c90-\u1cbf\u3005\u3006]")

# Word characters past Latin-1 that are not digits: where any letter
# foreign() asks about is, found at C speed (braille art has none).
_HIGH_WORD = re.compile(r"[^\W\d_\x00-\xff]")


def foreign(text) -> bool:
    """Whether anything here is in a script a romanisation is for, judged by
    script (so Vietnamese, in Latin letters, is not)."""
    import unicodedata

    for m in _HIGH_WORD.finditer(str(text or "")):
        c = m.group()

        if not c.isalpha():
            continue

        try:
            if not unicodedata.name(c).startswith("LATIN"):
                return True
        except ValueError:
            continue

    return False


def strays_only(text) -> bool:
    """Whether the only non-Latin letters are Cyrillic or Greek look-alikes
    inside Latin words."""
    import unicodedata

    stray = False

    for word in str(text or "").split():
        kinds = set()

        for c in word:
            if c.isalpha():
                try:
                    kinds.add(unicodedata.name(c).split()[0])
                except ValueError:
                    pass

        odd = kinds - {"LATIN"}

        if not odd:
            continue

        if "LATIN" in kinds and odd <= {"CYRILLIC", "GREEK"}:
            stray = True

            continue

        return False

    return stray


def needs_roman(text) -> bool:
    """Whether a line is written in a script a romanisation is for, and not
    merely an English one with a look-alike letter in it (strays_only)."""
    return bool(SCRIPTED.search(str(text or ""))) and not strays_only(text)


def canon(text: str) -> str:
    """Fold look-alike codepoints (e.g. KANGXI RADICAL TWO) onto the real
    kanji, one for one, by NFKC per character."""
    out = []

    for ch in text:
        fixed = unicodedata.normalize("NFKC", ch)

        out.append(fixed if len(fixed) == 1 else ch)

    return "".join(out)


KANJI = re.compile(r"[㐀-䶿一-鿿]")
KANA = re.compile(r"[぀-ゟ゠-ヿ]")

HANGUL = re.compile(r"[가-힣]")
HAN = re.compile(r"[㐀-䶿一-鿿⺀-⿟]")
CYRILLIC = re.compile(r"[Ѐ-ӿ]")

GREEK = re.compile("[Ͱ-Ͽἀ-῾]")
ARABIC = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")
HEBREW = re.compile("[\u0591-\u05c7\u05d0-\u05f4\ufb1d-\ufb4f]")
ARMENIAN = re.compile("[Ա-֏]")
GEORGIAN = re.compile("[Ⴀ-ჿᲐ-Ჿ]")


def script_of(text, japanese: bool = False) -> str:
    """Which romanisation this text wants: "ja", "zh", "ko", a LETTERWISE
    alphabet, or "". `japanese` says lone Han is Japanese."""
    text = str(text or "")

    if HANGUL.search(text):
        return "ko"

    if KANA.search(text):
        return "ja"

    if HAN.search(text):
        return "ja" if japanese else "zh"

    for kind, pat in (("ru", CYRILLIC), ("el", GREEK), ("ar", ARABIC),
                      ("he", HEBREW), ("hy", ARMENIAN), ("ka", GEORGIAN)):
        if pat.search(text):
            return kind

    return ""
