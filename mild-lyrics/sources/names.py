"""Titles and bylines compared: whether two of them name the same recording by the same
people. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import re
import unicodedata

_NOISE = re.compile(r"\s*[(\[](?:feat|ft|with|remaster|remix|explicit|deluxe)[^)\]]*[)\]]",
                    re.I)


def _norm(s: str) -> str:
    """Loose title/artist key: case, spacing and punctuation all thrown away."""
    s = _NOISE.sub("", s or "")
    s = re.sub(r"\s*-\s*(single|ep|remaster(ed)?.*|feat\..*)$", "", s, flags=re.I)

    return "".join(c for c in s.lower() if c.isalnum())


def _song_key(name: str) -> str:
    """_norm, with any version marker kept apart, so "Galaxies (Remix)" and
    "Galaxies" key differently. See ALT_CUT."""
    cut = _cut_words(name)

    return _norm(name) + ("\x01" + ",".join(sorted(cut)) if cut else "")


BRACKETED = re.compile(r"\s*[(（\[【]([^)）\]】]{1,60})[)）\]】]")


KRC_SLACK = 2.0
NEAR = 6.0


def _near(theirs, want: float, slack: float = NEAR) -> bool:
    """Whether two durations are the same recording's, when both are known."""
    try:
        theirs = float(theirs or 0)
    except (TypeError, ValueError):
        return False

    return not (want > 0 and theirs > 0) or abs(theirs - want) <= slack


def _unaccented(s: str) -> str:
    """Accents taken off letters, for comparing names: Deezer bills the Tattoos-era tracks to
    "Jason Derülo", Apple to "Jason Derulo" (2026-12-11: Trumpets got no Apple card and played as
    Derülo). Only the combining accents go; kana and Hangul come back whole (NFC)."""
    s = re.sub(r"[̀-ͯ]", "", unicodedata.normalize("NFKD", s or ""))

    return unicodedata.normalize("NFC", s)


def _who(text: str) -> list[str]:
    """A credit line as the names in it, lead first, accents off. A leading "The" is dropped: Deezer
    credits TRANSLATION-era tracks to "The Black Eyed Peas", Apple to "Black Eyed Peas"."""
    names = (_norm(_unaccented(re.sub(r"^\s*the\s+(?=\S)", "", x, flags=re.I)))
             for x in NAMES_APART.split(text or ""))

    return [n for n in names if n]


def _comparable(a: str, b: str) -> bool:
    """Whether two names are written in the same kind of script."""
    here, there = _kinds(a), _kinds(b)

    return bool(here and there and here & there)


def _kinds(text: str) -> set:
    """The scripts a name is written in: cjk, hangul, latin."""
    out = set()

    for ch in text or "":
        if "\u3040" <= ch <= "\u30ff" or "\u4e00" <= ch <= "\u9fff":
            out.add("cjk")
        elif "\uac00" <= ch <= "\ud7af":
            out.add("hangul")
        elif ch.isalpha() and ch.isascii():
            out.add("latin")

    return out


def _billed_apart(name: str, title: str, dur: float, want: float,
                  singer: str, artist: str) -> bool:
    """An exact title within KRC_SLACK, where the two bylines are written in
    different scripts ("TK from Ling tosite sigure" / "TK from \u51db\u3068\u3057\u3066\u6642\u96e8")."""
    a, b = _kinds(singer), _kinds(artist)

    return (bool(a and b) and a != b and bool(_norm(title))
            and _norm(name) == _norm(title) and want > 0 and dur > 0
            and _near(dur, want, KRC_SLACK))


def _same_artist(theirs: str, ours: str) -> tuple[bool, bool]:
    """(the lead is the same person, anybody is), by name; both True where
    either side has no credit."""
    a, b = _who(theirs), _who(ours)

    if not a or not b:
        return True, True

    return a[0] == b[0], bool(set(a) & set(b))


FEATURING = re.compile(r"[(\[]\s*(?:feat|ft|featuring|with)\b\.?\s*([^)\]]+)[)\]]"
                       r"|\s(?:feat|ft|featuring)\b\.?\s+(.+)$", re.I)


def _featured(title: str) -> set[str]:
    """The names a title's "(feat. X)" or "ft. X" credits."""
    return {n for m in FEATURING.finditer(title or "") for n in _who(m.group(1) or m.group(2))}


def _guests(title: str, artist: str) -> set[str]:
    """Everyone a credit names past the lead, in the byline or a "(feat. X)"."""
    names = _who(artist)

    return (set(names[1:]) | _featured(title)) - set(names[:1])


def _guests_differ(name: str, singer: str, title: str, artist: str) -> bool:
    """Whether a hit credits a guest we do not, or lacks one our title names."""
    return any(_guest_halves(name, singer, title, artist))


def _guest_halves(name: str, singer: str, title: str, artist: str) -> tuple[bool, bool]:
    """(the hit credits a guest we do not, it lacks one our title names). Rankings put the
    first above length and the second just below it, as a tie-break; lyric_sources.md,
    2026-11-01 "a featured cut is another recording" and 2026-11-02 "a missing guest"."""
    if not _who(artist) and not _featured(title):
        return False, False

    theirs, ours = _guests(name, singer), _guests(title, artist)
    asked = _featured(title) - set(_who(artist)[:1])

    def unmatched(these, those):
        if not those:
            return bool(these)

        return any(_comparable(a, " ".join(those)) and not any(a in b or b in a for b in those)
                   for a in these)

    return unmatched(theirs, ours), unmatched(asked, theirs)


def _hit_marks(name: str, singer: str, dur: float,
               title: str, artist: str, want: float) -> tuple | None:
    """How far a search hit is from the song asked for, or None where it is some other one:
    another lead artist, a guest too many, seconds apart, a guest short. The least is best."""
    lead, any_of = _same_artist(singer, artist)
    any_of = any_of or _billed_apart(name, title, dur, want, singer, artist)

    if not (_same_song(name, title) and _near(dur, want) and any_of):
        return None

    extra, missing = _guest_halves(name, singer, title, artist)

    return 0 if lead else 1, extra, abs(dur - want) if want > 0 else 0.0, missing


ALT_CUT = re.compile(
    r"\b(live|acoustic|cover|remix|instrumental|karaoke|nightcore|demo"
    r"|tribute|rehearsal|session|mashup|parody|sped[\s-]?up|slowed|a[\s-]?capp?ella"
    r"|bootleg|re-?work|flip|vip|mixed)\b", re.I)


def _cut_words(text: str) -> set[str]:
    r"""The version markers a title carries, camel case split apart first."""
    text = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", text or "")

    return {re.sub(r"[^a-z]", "", m.group(1).lower())
            for m in ALT_CUT.finditer(text)}


def _same_cut(theirs: str, ours: str) -> bool:
    """Whether a hit's title is about the recording we asked for.

    False only when the hit claims a version we did not ask for. A title
    that says less than ours says nothing against itself -- half the
    catalogues here drop the parenthetical -- so the test runs one way.
    """
    return not (_cut_words(theirs) - _cut_words(ours))


_TAG_TAIL = re.compile(r"\s+[-–—~～/|]\s.*$|\s+(?:feat|ft|featuring)\.?\s.*$", re.I)


def _tagged(longer: str, shorter: str) -> bool:
    """Whether `longer` is `shorter` plus a tag: "Stronger (Radio Edit)", "Song - From X".

    Bare extra words are another song ("LOST IN THE ECHO" is not "Lost", 2026-10-24).
    Where the extra holds no Latin letters or digits (感電 and its kana), containment is enough."""
    s, whole = _norm(shorter), _norm(longer)

    if len(s) < 4 or s not in whole:
        return False

    core = lambda t: _norm(_TAG_TAIL.sub("", BRACKETED.sub("", t)))

    if core(longer) == core(shorter):
        return True

    return not re.search(r"[a-z0-9]", whole.replace(s, "", 1))


def _same_song(theirs: str, ours: str) -> bool:
    """Whether two titles name the same song, allowing a longer one unless its
    extra words mark another recording (ALT_CUT)."""
    a, b = _norm(theirs), _norm(ours)

    if not a or not b:
        return False

    if not _same_cut(theirs, ours):
        return False

    if a == b or _tagged(theirs, ours) or _tagged(ours, theirs):
        return True

    # A short title with a tag, equal once the tag is gone: 新時代 (ウタ from …).
    return b == _norm(BRACKETED.sub("", theirs)) or a == _norm(BRACKETED.sub("", ours))


FEAT_BRACKET = re.compile(r"\s*[(\[](?:with|feat|ft|featuring|from)\b[^)\]]*[)\]]",
                          re.I)
SOURCE_TAIL = re.compile(
    r"\s*[-\u2013\u2014]\s*(?:from\b.*|single|ep|bonus track\b.*)$", re.I)


def _plain_title(title: str) -> str:
    """The song's name with the packaging off, for a search box.

    Returns the title unchanged where there is nothing to take off, which is
    most of them -- the caller uses that to know there is no second question
    worth asking.
    """
    was = (title or "").strip()
    got = SOURCE_TAIL.sub("", FEAT_BRACKET.sub("", was)).strip(" -\u2013\u2014")

    if _cut_words(was) - _cut_words(got):
        return was

    return got or was


INST_CUT = re.compile(
    r"[(\[](?:[^)\]]*\W)?(?:instrumental|inst\.?|off[\s-]?vocal)(?:\W[^)\]]*)?[)\]]"
    r"|\s[-–—]\s+(?:.*\W)?(?:instrumental|inst\.?|off[\s-]?vocal)\b",
    re.I)


def instrumental_cut(title: str) -> bool:
    """Whether a track's own title marks it as an instrumental (a bracketed or
    dashed version marker); karaoke cuts are left alone."""
    return bool(INST_CUT.search(FEAT_BRACKET.sub("", title or "")))


NAMES_APART = re.compile(r"\s*[/、，,&;·・]\s*|\s+feat\.?\s+|\s+x\s+", re.I)
