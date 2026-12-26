"""timeline(): a document as the lines the window draws, and which of them are sung now."""

from __future__ import annotations

import bisect
import itertools
import re
import unicodedata

from . import japanese_readers
from .cutting import split_syllables
from .document import _trim, line_start, line_text, payload, syllables_text, word_ends
from .japanese_readers import SOKUON
from .reading_aloud import can_read, geminate, read_line, readings
from .romanise import LETTERWISE
from .scripts import canon, foreign, HAN, KANA, script_of, SCRIPTED, strays_only
from .writing import reading_gaps

# How far ahead of its line's first word an ad-lib has to come in to be
# drawn above the line rather than under it. 0.4 left One For the Money's
# "(Two)", sung 0.36-0.37s ahead of "It's two", under its line while the
# "(Three)" beside it (0.44s) went above. Under 0.3 is timing noise -- a tap
# a hair early -- and stays under.
BG_LEAD = 0.3

READ_IN_JOB = False     # memory minimal: songs needing a dictionary read in a job


def _fold(word: str) -> str:
    return "".join(c for c in (word or "").casefold() if c.isalnum())


def adlib_words(lead, item) -> set[str]:
    """The words of a line's ad-libs, folded: what its own reading brackets
    when its text has no brackets, and its backing voices' Latin words."""
    got: set[str] = set()
    text = syllables_text((lead or {}).get("Syllables") or [])

    for src in (lead, item):
        said = src.get("TransliteratedText") if isinstance(src, dict) else None

        if isinstance(said, str) and not re.search(r"[(\[（]", text):
            for run in re.findall(r"[(（]([^()（）]*)[)）]", said):
                got |= {_fold(w) for w in run.split()}

    bg = (item or {}).get("Background")

    for g in bg if isinstance(bg, list) else ([bg] if isinstance(bg, dict) else []):
        if isinstance(g, dict) and not SCRIPTED.search(syllables_text(g.get("Syllables") or [])):
            got |= {_fold(y.get("Text")) for y in g.get("Syllables") or []
                    if isinstance(y, dict)}

    return {w for w in got if len(w) > 1 and w.isascii()}


def unglue(rom: str, words: set[str]) -> str:
    """A syllable's reading without the ad-lib words a file glued onto it
    ("toHeyHey"): only where a capital meets the reading, never all of it."""
    if not words:
        return rom

    changed = True

    while changed:
        changed = False

        for w in words:
            n = len(w)

            if (len(rom) > n and rom[-n:].casefold() == w and rom[-n].isupper()
                    and rom[-n - 1].islower()):
                rom, changed = rom[:-n], True
            elif (len(rom) > n and rom[:n].casefold() == w and rom[0].isupper()
                    and rom[n].isupper()):
                rom, changed = rom[n:], True

    return rom


def timeline(body, split: str = "none", threshold: float = 0.7) -> list[dict]:
    """Cache entry -> [{start, end, text, syls:[(start,end,text)]}] sorted by start.

    With READ_IN_JOB, a song in kana or Han is built in one offload job, so
    its readers (pykakasi, pypinyin) load and go with that process
    (docs/notes memory_mode.md)."""
    if READ_IN_JOB and _needs_reader(body):
        import offload                                   # noqa: PLC0415

        return offload.call(_timeline_job, body, split, threshold, japanese_readers.SUDACHI_OFF)

    return _timeline(body, split, threshold)


def _needs_reader(body) -> bool:
    doc = payload(body)
    items = next((doc[k] for k in ("Content", "Lines")
                  if isinstance(doc.get(k), list) and doc[k]), [])

    return any(KANA.search(t) or HAN.search(t)
               for t in (line_text(i) or "" for i in items))


def _timeline_job(body, split: str, threshold: float, sudachi_off: bool):
    japanese_readers.SUDACHI_OFF = sudachi_off

    return _timeline(body, split, threshold)


def _syls_of(group, key: str = "Text") -> list[tuple]:
    """A group's timed syllables as (start, end, text, whether the next one is the same word)."""
    s = []
    timed = [y for y in (group or {}).get("Syllables") or []
             if isinstance(y, dict) and isinstance(y.get("StartTime"), (int, float))]

    for i, y in enumerate(timed):
        raw = y.get(key) or y.get("Text", "")
        nxt = timed[i + 1] if i + 1 < len(timed) else {}

        s.append(
            (
                float(y["StartTime"]),
                float(y.get("EndTime", y["StartTime"])),
                _trim(raw),
                bool(y.get("IsPartOfWord"))
                and not word_ends(raw, nxt.get(key) or nxt.get("Text", "")),
            )
        )

    return s


def _roman_of(group, japanese: bool, transliterated: bool, adlibs=frozenset(),
              item=None) -> list[tuple]:
    """Per-syllable romanisation, when the source carries one. Same timings
    as the original, so it can be filled in sync with it; `adlibs` are unglued from it.
    `transliterated`: the document says it has them. Spaced as the group's or
    `item`'s own reading of the line is, where they say the same."""
    syls = [y for y in (group or {}).get("Syllables") or []
            if isinstance(y, dict) and isinstance(y.get("StartTime"), (int, float))]

    if not any(SCRIPTED.search(y.get("Text", "") or "") for y in syls):
        return []

    if strays_only(syllables_text(syls)):
        return []

    texts = [y.get("Text", "") or ""  for y in syls]

    if not any(y.get("TransliteratedText") for y in syls):
        if not (transliterated or can_read(texts, japanese)):
            return []

    cont = [i > 0 and bool(syls[i - 1].get("IsPartOfWord"))
            and not word_ends(syls[i - 1].get("Text", ""), texts[i])
            for i in range(len(syls))]
    derived, owner = readings(texts, japanese, cont)

    def failed(y):
        """The source gave nothing usable for this syllable."""
        r = (y.get("TransliteratedText") or "").strip()

        return not r or bool(SCRIPTED.search(r))

    broken = {owner[i] for i, y in enumerate(syls) if failed(y) and owner[i] >= 0}
    rows = []

    for i, ((s, e, _t, _p), y) in enumerate(zip(_syls_of(group, "TransliteratedText"), syls)):
        rom = unglue((y.get("TransliteratedText") or "").strip(), adlibs)

        if failed(y) or owner[i] in broken:
            rom = (derived[i] or "").strip() or rom or canon(texts[i])

        rows.append([s, e, rom, False])

    def in_letters(k):
        return (not script_of(texts[k], japanese)
                and rows[k][2] == _trim(texts[k]).strip())

    for i in range(len(rows) - 1):
        # A word already in Latin letters is its own reading, and its
        # syllables stay one word under the line as they are in it:
        # "romance" timed ro / mance was drawn "ro mance". Only where
        # nothing was read -- 3〜 / 6 are "sankara roku", two words.
        same = ((owner[i] >= 0 and owner[i] == owner[i + 1])
                or (script_of(texts[i], japanese) in LETTERWISE
                    and script_of(texts[i + 1], japanese) in LETTERWISE)
                or (in_letters(i) and in_letters(i + 1)))

        if (same
                and syls[i].get("IsPartOfWord")
                and not word_ends(syls[i].get("Text", ""),
                                  syls[i + 1].get("Text", ""))):
            rows[i][3] = True

    for i in range(len(rows) - 1):
        if SOKUON.search(syls[i].get("Text", "") or ""):
            joined = geminate(rows[i][2], rows[i + 1][2])

            if joined:
                rows[i][2], rows[i + 1][2] = joined
                rows[i][3] = True

    if all(SCRIPTED.search(r[2] or "") or not (r[2] or "").strip()
           for r in rows):
        return []

    said = next((src["TransliteratedText"] for src in (group, item) if isinstance(src, dict)
                 and isinstance(src.get("TransliteratedText"), str)), "")
    gaps = reading_gaps(texts, [r[2] for r in rows], said) if said.strip() else None

    for r, gap in zip(rows[:-1], gaps or []):
        r[3] = not gap

    return [tuple(r) for r in rows]


def _roman_text(group, item, japanese: bool, syls_roman: list[tuple]) -> str:
    """The line's romanisation where the line is in a script that has one;
    a TransliteratedText on a Latin line is refused, and one's ad-libs
    the line does not sing are left out. `syls_roman`: the group's _roman_of."""
    raw = syllables_text((group or {}).get("Syllables") or []) or str(
        (item or {}).get("Text") or "" if isinstance(item, dict) else "")

    if not foreign(raw) or strays_only(raw):
        return ""

    own = "".join(y[2] + ("" if y[3] else " ")
                  for y in syls_roman if y[2]).strip()

    for src in (group, item):
        if isinstance(src, dict) and isinstance(src.get("TransliteratedText"), str):
            got = src["TransliteratedText"]

            if got.strip() and not SCRIPTED.search(got):
                from words import genius_roman as GR

                return GR.unsung(got, raw, own)

    return own or read_line(raw, japanese)


def _first_sung(g):
    """When a group's own words start, which the line is believed to start
    at."""
    starts = [y.get("StartTime") for y in (g or {}).get("Syllables") or []
              if isinstance(y, dict) and isinstance(y.get("StartTime"), (int, float))]

    return min(starts) if starts else None


def _last_sung(g):
    """When a group's own words stop, which is not when it ends."""
    ends = [y.get("EndTime") for y in (g or {}).get("Syllables") or []
            if isinstance(y, dict) and isinstance(y.get("EndTime"), (int, float))]

    return max(ends) if ends else None


def _bounds(group, said_start, said_end):
    """A line runs from its first word to its last; the stated times only
    where it has no syllables."""
    begin, stop = _first_sung(group), _last_sung(group)

    if begin is None and isinstance(said_start, (int, float)):
        begin = float(said_start)

    if stop is None and isinstance(said_end, (int, float)):
        stop = float(said_end)

    return begin, stop


def _timeline(body, split: str = "none", threshold: float = 0.7) -> list[dict]:
    doc = payload(body)
    items = next(
        (doc[k] for k in ("Content", "Lines") if isinstance(doc.get(k), list) and doc[k]), []
    )
    japanese = any(KANA.search(line_text(i) or "") for i in items)

    transliterated = bool(doc.get("HasTransliterations"))

    def syls_of(group):
        syls = _syls_of(group)

        return split_syllables(syls, split, threshold) if syls and split != "none" else syls

    out = []

    for group, item in enumerate(items):
        if not isinstance(item, dict):
            continue

        lead = item.get("Lead") if isinstance(item.get("Lead"), dict) else None
        begin, stop = _bounds(lead, line_start(item), (lead or item).get("EndTime"))
        adlibs_here = adlib_words(lead, item)
        roman = _roman_of(lead, japanese, transliterated, adlibs_here, item)
        here = len(out)

        out.append(
            {
                "start": begin,
                "end": stop,
                "text": line_text(item),
                "syls": syls_of(lead),
                "syls_roman": roman,
                "text_roman": _roman_text(lead, item, japanese, roman),
                "opposite": bool(item.get("OppositeAligned")),
                "background": False,
                "group": group,
                "sung": _last_sung(lead),
            }
        )

        bg = item.get("Background")
        lead_start = out[here]["start"]

        for nth, g in enumerate(bg if isinstance(bg, list) else ([bg] if isinstance(bg, dict) else [])):
            if not isinstance(g, dict):
                continue

            gs, ge = _bounds(g, g.get("StartTime"), g.get("EndTime"))
            text = g["Text"] if isinstance(g.get("Text"), str) else syllables_text(
                g.get("Syllables")
            )

            if not text.strip():
                continue

            roman = _roman_of(g, japanese, transliterated)
            at = len(out)

            if (isinstance(gs, (int, float)) and lead_start is not None
                    and float(gs) < lead_start - BG_LEAD):
                at = here

                here += 1

            out.insert(
                at,
                {
                    "start": gs,
                    "end": ge,
                    "text": text,
                    "syls": syls_of(g),
                    "syls_roman": roman,
                    "text_roman": _roman_text(g, g, japanese, roman),
                    "opposite": bool(item.get("OppositeAligned")),
                    "background": True,
                    "group": group,
                    "sung": _last_sung(g),
                    "bg_nth": nth,
                    "written_ahead": bool(g.get("WrittenAhead")),
                }
            )

    for ln in out:
        rom = ln.get("text_roman") or "".join(
            t + ("" if p else " ") for _, _, t, p in ln.get("syls_roman") or [])

        if rom and same_words(ln.get("text", ""), rom):
            ln["text_roman"], ln["syls_roman"] = "", []

    synced = [ln for ln in out if ln["start"] is not None]

    if not synced:
        return out

    return synced


def same_words(text: str, rom: str) -> bool:
    """Whether a romanisation only repeats the line it is under (letters and
    digits, width and case folded)."""

    def fold(s):
        s = unicodedata.normalize("NFKC", s or "").casefold()

        return "".join(c for c in s if c.isalnum())

    a, b = fold(text), fold(rom)

    return bool(a) and a == b


def last_moment(ln: dict):
    """The last moment anything in this line is still sung: the last syllable
    to end, whatever the group says."""
    end, sung = ln.get("end"), ln.get("sung")

    if sung is None:
        ends = [y[1] for y in (ln.get("syls") or [])
                if isinstance(y, (tuple, list)) and len(y) > 1
                and isinstance(y[1], (int, float))]
        sung = max(ends) if ends else None

    if end is None:
        return sung

    return end if sung is None else max(end, sung)


def active_indices(lines: list[dict], pos: float) -> list[int]:
    """Every line covering pos. Lines overlap (duets, backing vocals), so more
    than one can be live at once -- returning only the newest dropped the other."""
    live = []

    for i, ln in enumerate(lines):
        if ln["start"] is None or ln["start"] > pos:
            continue

        until = last_moment(ln)

        if until is None or pos <= until:
            live.append(i)

    return live


def sung_at(lines: list, pos: float) -> list[int]:
    """LyricsView.sounding's answer for `lines` at `pos`."""
    live = active_indices(lines, pos)

    if live:
        return live

    held, held_end = -1, None

    for i, ln in enumerate(lines):
        if ln["start"] is None or ln["start"] > pos:
            continue

        end = ln["end"] if ln["end"] is not None else ln["start"]

        if held_end is None or end >= held_end:
            held, held_end = i, end

    if held >= 0:
        return [held]

    return [0] if lines else []


def _sung_to(ln: dict):
    """When this line stops being sung, which is now its end; kept for line
    dicts made elsewhere."""
    got = ln.get("sung")

    return ln.get("end") if got is None else got


def _finished(ln: dict, pos: float, nxt: dict | None = None) -> bool:
    """Whether the singing of `ln` is over at `pos`.

    A line with no end of its own -- some line-timed sources give none -- is
    over when the next line has begun, which is the only statement the
    document makes about it.
    """
    if ln.get("dots") or not str(ln.get("text") or "").strip():
        return True

    e = _sung_to(ln)

    if e is not None:
        return pos >= e

    s = (nxt or {}).get("start")

    return s is not None and pos >= s


# An ad-lib run sung this long with no lead line under it is an interlude of
# its own (Centuries' "Da-da-da" after "I never meant…": 2.8s).
LONE_ADLIB = 2.0

# ...and that is most of the line, with two words or more started there: a
# held echo ("Haunt", one word begun under its line) or a chant over the end
# of its line ("Bust it, woo", 56%) stays an ad-lib.
LONE_SHARE = 0.75

# Ad-libs this close end to start are one run, lifted together.
ADLIB_CHAIN = 0.35


def as_written(lines: list[dict]) -> list[dict]:
    """The timeline with each line's ad-libs where its file wrote them: those
    written before the lead above it, the rest under it, in file order. Undoes
    the BG_LEAD lift; a source that gives no place keeps them all under."""
    out, i, n = [], 0, len(lines)

    while i < n:
        g = lines[i].get("group")
        j = i + 1

        while g is not None and j < n and lines[j].get("group") == g:
            j += 1

        run = lines[i:j]
        lead = [ln for ln in run if not ln.get("background")]

        if g is None or len(lead) != 1 or len(run) == 1:
            out.extend(run)
        else:
            bgs = sorted((ln for ln in run if ln.get("background")),
                         key=lambda ln: ln.get("bg_nth", 0))

            out.extend([ln for ln in bgs if ln.get("written_ahead")] + lead
                       + [ln for ln in bgs if not ln.get("written_ahead")])

        i = j

    return out


def lone_adlibs(lines: list[dict]) -> list[dict]:
    """The timeline with ad-libs no lead is sung with drawn as lead lines:
    a group whose lead is empty, and a run of one lead's ad-libs where one
    line is sung mostly with no lead (LONE_ADLIB, LONE_SHARE); a run under
    two leads or more is a backing bed and stays. They take the side of the lead above (the
    first lead, at the top) and a group of their own. Changed lines are
    copies; the list is new. See docs/notes/mild-lyrics/lyrics_gui.md."""

    def said(ln):
        return bool((ln.get("text") or "").strip() or ln.get("syls"))

    leads = [ln for ln in lines if not ln.get("background") and said(ln)
             and ln.get("start") is not None]

    if not leads:
        return list(lines)

    spans = sorted((ln["start"], last_moment(ln) or ln["start"]) for ln in leads)
    reach = list(itertools.accumulate((b for _a, b in spans), max))      # the latest end so far

    def bare(s, e):
        """How long [s, e] has no lead sung over it."""
        free, at = 0.0, s

        # from the first span that can end after s: a long file asks this for every syllable
        for a, b in itertools.islice(spans, bisect.bisect_right(reach, s), None):
            if b <= at:
                continue

            if a >= e:
                break

            free += max(0.0, a - at)

            at = max(at, b)

            if at >= e:
                break

        return free + max(0.0, e - at)

    lead_of = {ln.get("group") for ln in leads}
    by_group: dict = {}

    for i, ln in enumerate(lines):
        if ln.get("background") and ln.get("start") is not None:
            by_group.setdefault(ln.get("group"), []).append(i)

    lift: set = set()
    owned = []

    for g, idx in by_group.items():
        if g in lead_of:
            owned += idx
        else:
            lift.update(idx)

    # Runs chain across groups: a run under two leads or more is a backing bed
    # (Music Baby's "I just wanna" under each "Touch me"), never lifted.
    owned.sort(key=lambda i: lines[i]["start"])

    runs, run, end = [], [], None

    for i in owned:
        if run and lines[i]["start"] - end > ADLIB_CHAIN:
            runs.append(run)

            run = []

        run.append(i)

        e = last_moment(lines[i]) or lines[i]["start"]
        end = e if len(run) == 1 else max(end, e)

    if run:
        runs.append(run)

    for run in runs:
        if len({lines[i].get("group") for i in run}) > 1:
            continue

        for i in run:
            s = lines[i]["start"]
            e = last_moment(lines[i]) or s
            free = bare(s, e)
            said_alone = [y for y in lines[i].get("syls") or []
                          if bare(y[0], y[0] + 0.01) > 0]

            if (free >= LONE_ADLIB and free >= LONE_SHARE * (e - s)
                    and (len(said_alone) >= 2 or not lines[i].get("syls"))):
                lift.update(run)
                break

    if not lift:
        return list(lines)

    first = next(ln for ln in lines if not ln.get("background") and said(ln))
    numbers = [g for g in (ln.get("group") for ln in lines) if isinstance(g, int)]
    fresh = max(numbers, default=-1) + 1
    lifted_groups = {lines[i].get("group") for i in lift}
    out, side = [], bool(first.get("opposite"))

    for i, ln in enumerate(lines):
        if not ln.get("background"):
            if said(ln):
                side = bool(ln.get("opposite"))

                out.append(ln)
            elif not (ln.get("group") in lifted_groups
                      and ln.get("group") not in lead_of):
                out.append(ln)                # an empty lead whose ad-libs stayed

            continue

        if i not in lift:
            out.append(ln)
            continue

        own = ln.get("group") in lead_of

        out.append({**ln, "background": False, "group": fresh, "lone_adlib": True,
                    "opposite": bool(ln.get("opposite")) if own else side})
        fresh += 1

    return out


# The last document focus_index walked (held, compared with `is`): its lead
# lines and ad-lib openings, and where the walk stopped at which position.
_FOCUS: dict = {}


def focus_index(lines: list[dict], pos: float, lead: float = 0.0,
                at_start: bool = False) -> int:
    """The line the view should sit on at `pos`: it moves down only when the
    line is done or outlasted (or, `at_start`, once the next one begins);
    ad-libs carry it; `lead` steps early."""
    held = _FOCUS.get("lines")

    if held is lines and _FOCUS["n"] == len(lines):
        real, opened = _FOCUS["real"], _FOCUS["opened"]
    else:
        real = [i for i, ln in enumerate(lines)
                if not ln.get("background") and ln.get("start") is not None]
        opened = {}

        for ln in lines:
            g, s = ln.get("group"), ln.get("start")

            if ln.get("background") and g is not None and s is not None:
                opened[g] = min(s, opened.get(g, s))

        _FOCUS.clear()
        _FOCUS.update(lines=lines, n=len(lines), real=real, opened=opened)

    if not real:
        started = [i for i, ln in enumerate(lines)
                   if ln.get("start") is not None and ln["start"] <= pos]

        return started[-1] if started else (0 if lines else -1)

    # Every step the walk took at an earlier position it takes again at a
    # later one (each test only turns true as pos grows), so it picks up
    # where it stopped: a 3000-line file was walked from the top each frame.
    at = 0
    key = (lead, at_start)
    hint = _FOCUS.get(key)

    if hint is not None and hint[0] <= pos:
        at = hint[1]

    while at + 1 < len(real):
        here, then = lines[real[at]], lines[real[at + 1]]
        done = _finished(here, pos, then)

        if then["start"] > pos:
            early = lead > 0.0 and then["start"] - pos <= lead
            adlib = opened.get(then.get("group"))

            if not ((early and (done or at_start))
                    or (done and adlib is not None and adlib <= pos)):
                break
        elif not (at_start or done or _outlasts(here, then)):
            break

        at += 1

    _FOCUS[key] = (pos, at)

    return real[at]


def _outlasts(here: dict, then: dict) -> bool:
    """Whether `here` is still being sung after `then` has finished.

    Both measured by their words, for the same reason: an ad-lib hanging off
    the end of a line is not the line still going.
    """
    a, b = _sung_to(here), _sung_to(then)

    return a is not None and b is not None and a > b


def karaoke(line: dict, pos: float, colour: bool) -> str:
    """Render a line with syllables sung-so-far highlighted."""
    if not line["syls"] or not colour:
        return line["text"]

    sung, unsung, reset = "\033[1;36m", "\033[2m", "\033[0m"
    out = []

    for i, (s, e, txt, part) in enumerate(line["syls"]):
        out.append((sung if pos >= s else unsung) + txt + reset)
        if i < len(line["syls"]) - 1 and not part:
            out.append(" ")

    return "".join(out)
