"""The readings: filled in, typed and cleared."""

from __future__ import annotations

import difflib
import unicodedata

import lyric_doc as SL
from ..model import _clean, Doc, Group, SHAPE
from .syllables import _at, _bare_word

# ------------------------------------------------------------- romanisation
# Readings per syllable (Syl.roman) or per voice (Group.roman); typed ones are
# never replaced, and the romaniser is the player's own
# (lyric_doc.readings).
_KANA_IN: dict = {"last": None}        # japanese's last (document, SHAPE, answer)
PARTICLES_WRITTEN = {"は": "ha", "へ": "he", "を": "wo"}


def japanese(doc: Doc) -> bool:
    """Whether the lyric is Japanese, which is what decides how kanji read."""
    lang = str(doc.meta.get("LanguageISO2") or doc.meta.get("Language") or "")

    if lang.split("-")[0].lower() == "ja":
        return True

    got = _KANA_IN["last"]

    # Kept until a text changes: asked for each line of a whole song's edit.
    if got is None or got[0] is not doc or got[1] != SHAPE[0]:
        got = _KANA_IN["last"] = (doc, SHAPE[0], any(
            SL.KANA.search(s.text) for ln in doc.lines
            for g in ln.groups() for s in g.syls))

    return got[2]


def needs_roman(doc: Doc) -> bool:
    """Whether anything in the lyric is in a script a reading is for."""
    return any(SL.needs_roman(ln.text()) or any(SL.needs_roman(g.text())
                                                for g in ln.bg)
               for ln in doc.lines)


def group_readings(g: Group, ja: bool, particles: str = "as said") -> list[str]:
    """What the romaniser says each syllable of `g` is read as."""
    texts = [s.text for s in g.syls]

    if not texts or not any(SL.needs_roman(t) for t in texts):
        return [""] * len(texts)

    cont = [i > 0 and g.syls[i - 1].part for i in range(len(texts))]

    try:
        got, _owner = SL.readings(texts, ja, cont)
    except Exception:                                    # noqa: BLE001
        return [""] * len(texts)

    out = []

    for t, r in zip(texts, got):
        r = (r or "").strip()

        if SL.SCRIPTED.search(r):
            r = ""

        if particles == "as written" and t.strip() in PARTICLES_WRITTEN:
            r = PARTICLES_WRITTEN[t.strip()]

        out.append(r if SL.needs_roman(t) else "")

    return out


def derived_reading(doc: Doc, idx: int, voice: int, syl: int,
                    particles: str = "as said") -> str:
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls):
        return ""

    got = group_readings(g, japanese(doc), particles)

    return got[syl] if syl < len(got) else ""


def line_reading(g: Group, ja: bool) -> str:
    """A whole voice's reading spaced into words; Japanese a pykakasi segment
    at a time."""
    text = g.text()

    try:
        k = SL._kakasi() if ja or SL.KANA.search(text) else None

        if k and SL.KANA.search(text) or (k and ja and SL.HAN.search(text)):
            out, at, lead = [], 0, ""

            for seg in SL._convert(k, SL.canon(text)):
                src = seg.get("orig", "") or ""
                rom = SL.particle_rom(src, seg["hepburn"].strip(), at == 0)

                at += len(src)
                if not rom:
                    continue

                # An opening quote or bracket goes onto the word it opens,
                # not the one before: `wa "suki"`, never `wa" suki"`.
                if src.strip() and src.strip()[-1] in SL.OPENERS.strip("\"'"):
                    lead += rom
                    continue

                if lead:
                    out.append(lead + rom)

                    lead = ""
                elif out and src[:1] in "っッ" or (out and not src.strip()):
                    out[-1] += rom
                elif out and not rom[:1].isalnum():
                    out[-1] += rom
                else:
                    out.append(rom)

            if lead:
                out.append(lead)

            got = " ".join(" ".join(out).split())

            if got and not SL.SCRIPTED.search(got):
                return got

        return SL.read_line(text, ja)
    except Exception:                                    # noqa: BLE001
        return ""


def fill_roman(doc: Doc, detail: str = "per syllable",
               particles: str = "as said", indices=None) -> str | None:
    """Give every syllable (or line) with no reading one from the romaniser.

    Readings already there -- typed, or brought in with the file -- are kept.
    Returns what it did, or None when there was nothing it could fill.
    """
    ja = japanese(doc)
    rows = range(len(doc.lines)) if indices is None else indices
    done = 0

    for i in rows:
        if not 0 <= i < len(doc.lines):
            continue

        for g in doc.lines[i].groups():
            if detail == "per line":
                if not g.roman.strip() and not g.roman_text_of_syls() \
                        and SL.needs_roman(g.text()):
                    got = line_reading(g, ja)

                    if got:
                        g.roman = got

                        done += 1

                continue

            got = group_readings(g, ja, particles)

            for s, r in zip(g.syls, got):
                if r and not s.roman.strip():
                    s.roman = r

                    done += 1

    if not done:
        return None

    what = "line" if detail == "per line" else "syllable"

    return f"filled in {done} {what} reading{'s' if done != 1 else ''}"


def clear_roman(doc: Doc, indices=None) -> str | None:
    """Take every reading off the lyric (or off these lines)."""
    rows = range(len(doc.lines)) if indices is None else indices
    done = 0

    for i in rows:
        if not 0 <= i < len(doc.lines):
            continue

        for g in doc.lines[i].groups():
            if g.roman:
                g.roman, done = "", done + 1

            for s in g.syls:
                if s.roman:
                    s.roman, done = "", done + 1

    return "took the romanisation off" if done else None


def set_roman(doc: Doc, idx: int, voice: int, syl: int, text: str) -> str | None:
    """Type one syllable's reading. Empty takes it off."""
    g = _at(doc, idx, voice)

    if not g or not 0 <= syl < len(g.syls):
        return None

    text = " ".join(_clean(text or "").split())

    if g.syls[syl].roman == text:
        return None

    spots = SL.reading_spots([s.text for s in g.syls], [s.roman for s in g.syls],
                             g.roman) if text and g.roman else None
    g.syls[syl].roman = text

    if spots and spots[syl]:            # the line's own reading says it too
        a, b = spots[syl]
        g.roman = g.roman[:a] + text + g.roman[b:]

    return "reading set" if text else "reading taken off"


def set_line_roman(doc: Doc, idx: int, voice: int, text: str,
                   whole: bool = False) -> str | None:
    """Type a whole voice's reading, the way amll-ttml-db keeps them. `whole`:
    empty takes the syllables' readings off too (the per-line view shows them)."""
    g = _at(doc, idx, voice)

    if not g:
        return None

    text = " ".join((text or "").split())
    read = [s for s in g.syls if s.roman] if whole and not text else []

    if g.roman == text and not read:
        return None

    g.roman = text

    for s in read:
        s.roman = ""

    return "reading set" if text else "reading taken off"


def roman_count(doc: Doc) -> tuple[int, int]:
    """(syllables with a reading, syllables that want one)."""
    have = want = 0

    for ln in doc.lines:
        for g in ln.groups():
            for s in g.syls:
                if SL.needs_roman(s.text):
                    want += 1
                    have += bool(s.roman.strip())

    return have, want


# ------------------------------------------------- a reading put right
_NOT_READ = set(",.!?;:\"“”«»()[]{}…—–¡¿、。，．！？「」『』")


def reading_key(text: str) -> str:
    """A reading as two are compared: no case, no spacing, no punctuation,
    no accents -- "Tōkyō," and "tokyo" say the same thing; "toukyou" does
    not, and is worth showing to somebody."""
    flat = unicodedata.normalize("NFKD", str(text or "").casefold())

    return "".join(ch for ch in flat if ch.isalnum())


def sung_reading(g: Group, text: str, own: str) -> str:
    """A reading without the bracketed ad-libs it carries that `g` does not
    sing (Genius writes them into the line they answer), as the player does."""
    from words import genius_roman as GR

    return GR.unsung(" ".join((text or "").split()), g.text(), own)


def correct_reading(doc: Doc, idx: int, voice: int, text: str) -> str | None:
    """Put a voice's reading right from a better one, in place, keeping its
    syllables: word by word, then letter alignment inside words."""
    g = _at(doc, idx, voice)

    if not g:
        return None

    # Syllables not read yet take the romaniser's reading as their guide, so a
    # line with one syllable read (じゃん "jan") does not pour all of Genius' into it.
    derived = group_readings(g, japanese(doc))
    guide = [s.roman.strip() or (derived[k] if k < len(derived) else "")
             for k, s in enumerate(g.syls)]
    text = sung_reading(g, text, " ".join(derived))

    if SL.CJK.search(g.text()):
        # Where Genius says the dictionary guessed wrong (相 ai, not sou),
        # read those pieces again so the seams are found against a right one.
        guide = SL.fit_readings([s.text for s in g.syls], guide, text)

    have = [k for k, r in enumerate(guide) if r]

    if not have:
        return set_line_roman(doc, idx, voice, text)

    runs = g.words()
    words = [w for w in (_flat(x) for x in text.split()) if w]
    plan = {}

    if len(words) == len(runs) and _lined_up(
            ["".join(_flat(guide[k]) or _flat(g.syls[k].text) for k in run) for run in runs], words):
        for run, word in zip(runs, words):
            mine = [k for k in run if guide[k]]

            if not mine:
                if _bare_word(g.word_text(run)) != _bare_word(word):
                    plan = {}                # the words are not lined up after all

                    break

                continue

            got = _share([_flat(guide[k]) or guide[k] for k in mine], word)

            if got is None:
                plan = {}

                break

            plan.update(zip(mine, got))

    if not plan:
        # The whole line against the whole reading, the Latin syllables standing for
        # themselves: "Lokomoko" for Loco Moco, "two" for 2 fall to them, not to a kana.
        # Digits are no anchor: 14 is sung "juushi", and keeps going to the kana before it.
        own = [(k, _flat(guide[k]) if guide[k] else "" if SL.needs_roman(s.text)
                or any(ch.isdigit() for ch in s.text) else _flat(s.text).casefold())
               for k, s in enumerate(g.syls)]
        own = [(k, piece) for k, piece in own if piece]
        flat_words = [w for w in (_flat(x) for x in text.split()) if w]
        got = _share([piece for _k, piece in own], "".join(flat_words))

        if got is None:
            return set_line_roman(doc, idx, voice, text)

        got = _respaced(_snap_to_words(got, flat_words, [piece for _k, piece in own]),
                        flat_words)
        plan = {k: piece for (k, _p), piece in zip(own, got) if guide[k]}

    was = [(s.roman, g.roman) for s in g.syls]

    for k, piece in plan.items():
        g.syls[k].roman = piece

    # The line's own reading too, in Genius' spacing -- that is what the
    # per-line view and the file's line transliteration show.
    g.roman = text

    return "reading put right" if [(s.roman, g.roman) for s in g.syls] != was \
        else None


def _flat(text: str) -> str:
    return "".join(ch for ch in text if not ch.isspace() and ch not in _NOT_READ)


def _lined_up(mine: list[str], words: list[str]) -> bool:
    """Whether as many words are the same words: 君が 好き だ is three and so is
    "kimi ga sukida", but not one for one."""

    def alike(a: str, b: str) -> int:
        return sum(m.size for m in difflib.SequenceMatcher(
            None, a.casefold(), b.casefold(), autojunk=False).get_matching_blocks())

    return sum(map(alike, mine, words)) >= .8 * alike("".join(mine), "".join(words))


def _respaced(pieces: list[str], words: list[str]) -> list[str]:
    """`pieces` of a reading written together, with the spaces between `words`
    that fall inside one: それが is "sore ga", not "sorega"."""
    breaks, at, out = set(), 0, []

    for w in words[:-1]:
        at += len(w)
        breaks.add(at)

    at = 0

    for p in pieces:
        out.append("".join((" " if n and at + n in breaks else "") + c for n, c in enumerate(p)))

        at += len(p)

    return out


def _snap_to_words(pieces: list[str], words: list[str], guide: list[str]) -> list[str]:
    """A seam one letter off a word break of the reading moves onto it ("A|hNan" -> "Ah|Nan"),
    unless both its sides read as the guide does (なってい|た stays "nattei|ta")."""
    breaks, at = set(), 0

    for w in words[:-1]:
        at += len(w)
        breaks.add(at)

    whole, seams, at = "".join(pieces), [], 0

    for p in pieces[:-1]:
        at += len(p)
        seams.append(at)

    for n, sm in enumerate(seams):
        if sm in breaks or all(pieces[j].casefold() == guide[j].casefold() for j in (n, n + 1)):
            continue

        lo = seams[n - 1] if n else 0
        hi = seams[n + 1] if n + 1 < len(seams) else len(whole)
        near = [b for b in (sm - 1, sm + 1) if b in breaks and lo < b < hi]

        if len(near) == 1:
            seams[n] = near[0]

    cuts = [0] + seams + [len(whole)]

    return [whole[a:b] for a, b in zip(cuts, cuts[1:])]


def _share(old_pieces: list[str], new: str) -> list[str] | None:
    """`new` cut into as many pieces as `old_pieces`, where they were cut."""
    if len(new) < len(old_pieces):
        return None

    if len(old_pieces) == 1:
        return [new]

    old = "".join(old_pieces)
    ops_ = difflib.SequenceMatcher(None, old.casefold(), new.casefold(),
                                   autojunk=False).get_opcodes()

    def where(p: int) -> int:
        # A seam where the new reading ADDS letters takes them with the
        # syllable before it: "to|kyo" -> "tou|kyou", a long vowel, and the
        # first of a doubled consonant or an ん. Any other consonant starts
        # the next one: "ki|zui" -> "ki|dzui", not "kid|zui".
        for tag, i1, i2, j1, j2 in ops_:
            if tag == "insert" and i1 == p:
                add, nxt = new[j1:j2].casefold(), new[j2:j2 + 1].casefold()

                if (any(c in "aeiou" for c in add) or add[-1:] == nxt
                        or (add == "n" and nxt not in "aeiouy")):
                    return j2

                return j1

        for tag, i1, i2, j1, j2 in ops_:
            if i1 <= p < i2 or (p == i2 and tag != "insert"):
                if tag == "equal":
                    return j1 + (p - i1)

                if i2 == i1:
                    return j1

                return j1 + round((p - i1) * (j2 - j1) / (i2 - i1))

        return len(new)

    def doubled(sm: int) -> int:
        # Never inside a doubled consonant: hak|ka, as がっ|こう.
        low = new.casefold()

        if (0 < sm < len(low) - 1 and low[sm] not in "aeiou"
                and (low[sm + 1] == low[sm] or low[sm:sm + 3] == "tch")):
            return sm + 1

        return sm

    seams, at = [], 0

    for piece in old_pieces[:-1]:
        at += len(piece)
        seams.append(doubled(where(at)))

    fixed, lo = [], 1

    for n, sm in enumerate(seams):
        hi = len(new) - (len(seams) - n)
        sm = max(lo, min(sm, hi))

        fixed.append(sm)

        lo = sm + 1

    cuts = [0] + fixed + [len(new)]
    pieces = [new[a:b] for a, b in zip(cuts, cuts[1:])]

    return pieces if all(pieces) else None
