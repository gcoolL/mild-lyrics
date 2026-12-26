"""A document written out: text, LRC, Enhanced LRC and TTML."""

from __future__ import annotations

import json
import re
from xml.sax.saxutils import escape, quoteattr

from .document import _trim, line_start, line_text, payload, word_ends
from .japanese import _convert, QUOTING
from .japanese_readers import _kakasi
from .scripts import canon, KANA, script_of, SCRIPTED


def ts(sec: float, brackets: str = "[]") -> str:
    """Seconds -> [mm:ss.xx] (line tag) or <mm:ss.xx> (word tag)."""
    ms = int(round(sec * 1000))

    return f"{brackets[0]}{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000 // 10:02d}{brackets[1]}"


def syllable_group(group) -> str:
    """Render one Lead/Background group as inline <ts>-tagged syllables (A2)."""
    syls = [s for s in (group or {}).get("Syllables") or [] if isinstance(s, dict)]
    out = []

    for i, s in enumerate(syls):
        start = s.get("StartTime")
        tag = ts(float(start), "<>") if isinstance(start, (int, float)) else ""
        raw = s.get("Text", "")
        nxt = syls[i + 1].get("Text", "") if i + 1 < len(syls) else ""
        ends = not s.get("IsPartOfWord") or word_ends(raw, nxt)

        out.append(tag + _trim(raw) + (" " if ends else ""))

    body = "".join(out).rstrip()
    end = (group or {}).get("EndTime")

    return body + (ts(float(end), "<>") if isinstance(end, (int, float)) else "")


def elrc_line(item, background: bool = False) -> str:
    """Enhanced LRC (A2): [line]<syl>text<syl>text... Falls back to line-level."""
    start = line_start(item)
    head = ts(start) if start is not None else ""
    lead = item.get("Lead") if isinstance(item, dict) else None

    if isinstance(lead, dict) and lead.get("Syllables"):
        body = syllable_group(lead)
    else:
        body = line_text(item)

    if background:
        groups = _groups(item.get("Background") if isinstance(item, dict) else None)
        extra = [syllable_group(g) if g.get("Syllables") else g.get("Text", "") for g in groups]
        extra = [e for e in extra if e]

        if extra:
            body = body + " " + " ".join(f"({e})" for e in extra)

    return head + body


"""
TTML output, matching the Apple Music / AMLL convention found in ~/Downloads:

  <tt xmlns=... xmlns:ttm=... xmlns:itunes=... itunes:timing="Word|Line|None">
    <head><metadata>
      <ttm:agent type="person" xml:id="v1"/>
      <iTunesMetadata xmlns="..."><songwriters>...</songwriters></iTunesMetadata>
    </metadata></head>
    <body dur="MM:SS.mmm"><div begin=".." end=".." itunes:songPart="Verse">
      <p begin=".." end=".." ttm:agent="v1" itunes:key="L1">...</p>
    </div></body>
  </tt>

  Word : <p> holds one <span begin end> per syllable.
  Line : <p> holds the line text directly.
  None : <p> per line, no timing at all.

One <div> per part of the song, named in itunes:songPart; a song whose parts
nobody named is one <div> without it.

Word boundaries are a literal space BETWEEN spans (</span> <span); syllables
inside one word are butted together (</span><span). That is exactly what
IsPartOfWord encodes. Span text itself is never padded.
"""

TTML_NS = {
    "xmlns": "http://www.w3.org/ns/ttml",
    "xmlns:ttm": "http://www.w3.org/ns/ttml#metadata",
    "xmlns:itunes": "http://music.apple.com/lyric-ttml-internal",
}
ITUNES_NS = "http://music.apple.com/lyric-ttml-internal"
AMLL_NS = "http://www.example.com/ns/amll"

LABELS = (("Title", "musicName"), ("Artist", "artists"), ("Album", "album"),
          ("SyncedBy", "ttmlAuthor"))
AMLL_LABELS = {at: key for key, at in LABELS if at != "ttmlAuthor"}


def ttml_ts(sec: float) -> str:
    """Seconds -> MM:SS.mmm, or H:MM:SS.mmm past the hour."""
    ms = int(round(float(sec) * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, msec = divmod(rem, 1000)

    return f"{h}:{m:02d}:{s:02d}.{msec:03d}" if h else f"{m:02d}:{s:02d}.{msec:03d}"


def _covering(item, lead, background: bool, until=None) -> dict:
    """A line's times widened to hold every voice drawn inside it."""
    b, e = (lead or {}).get("StartTime"), (lead or {}).get("EndTime")

    if not isinstance(b, (int, float)):
        b = (item or {}).get("StartTime")

    if not isinstance(e, (int, float)):
        e = (item or {}).get("EndTime")

    if not background:
        return {"StartTime": b, "EndTime": e}

    own = e

    for g in _groups(item.get("Background")):
        if not g.get("Syllables"):
            continue

        gs, ge = g.get("StartTime"), g.get("EndTime")

        if isinstance(gs, (int, float)) and (not isinstance(b, (int, float))
                                             or gs < b):
            b = gs

        if isinstance(ge, (int, float)) and (not isinstance(e, (int, float))
                                             or ge > e):
            e = ge

    floor = own if isinstance(own, (int, float)) else None

    if (isinstance(until, (int, float)) and isinstance(e, (int, float))
            and isinstance(b, (int, float)) and until > b and e > until):
        e = until if floor is None else max(until, floor)

    return {"StartTime": b, "EndTime": e}


def _tattrs(obj) -> str:
    b, e = (obj or {}).get("StartTime"), (obj or {}).get("EndTime")
    out = ""

    if isinstance(b, (int, float)):
        out += f' begin="{ttml_ts(b)}"'

    if isinstance(e, (int, float)):
        out += f' end="{ttml_ts(e)}"'

    return out


def _spans(group) -> str:
    """Syllables -> <span> run, trimmed text spaced per IsPartOfWord (and
    `word_ends`)."""
    syls = [s for s in (group or {}).get("Syllables") or [] if isinstance(s, dict)]
    parts = []

    for i, s in enumerate(syls):
        raw = s.get("Text", "")
        nxt = syls[i + 1].get("Text", "") if i + 1 < len(syls) else ""

        parts.append(f"<span{_tattrs(s)}>{escape(_trim(raw))}</span>")
        if i < len(syls) - 1 and (not s.get("IsPartOfWord") or word_ends(raw, nxt)):
            parts.append(" ")

    return "".join(parts)


def _roman_spans(group, said: str = "") -> str:
    """The `_spans` run carrying each syllable's reading, one span per
    syllable, empty where there is no reading. Spaced as `said`, the line's
    reading, is; as the words are where the two do not match."""
    syls = [s for s in (group or {}).get("Syllables") or [] if isinstance(s, dict)]
    roms = [_trim(str(s.get("TransliteratedText") or "")) for s in syls]
    texts = [s.get("Text", "") or "" for s in syls]
    parts = [bool(s.get("IsPartOfWord")) and not word_ends(t, n)
             for s, t, n in zip(syls, texts, [*texts[1:], ""])]

    return "".join(f"<span{_tattrs(s)}>{escape(rom)}</span>" + (" " if gap else "")
                   for s, rom, gap in zip(syls, roms, roman_gaps(texts, roms, parts, said)))


def roman_gaps(texts: list[str], readings: list[str], parts: list[bool],
               said: str = "") -> list[bool]:
    """Whether a space follows each syllable's reading: as `said`, the line's
    own, has it, else by the romaniser's words, else as the words are spaced."""
    got = reading_gaps(texts, readings, said) if said else None

    if got is None and any((r or "").strip() for r in readings):
        got = reading_gaps(texts, readings, join_readings(texts, readings, parts))

    return got or [not p for p in parts[:-1]] + [False]


def reading_spots(texts: list[str], readings: list[str], said: str) -> list | None:
    """Where in `said`, a line's reading, each syllable's own is: (start, end),
    None for one with nothing to find. None where the two do not read the same."""
    pieces = [(r or "").strip() or _trim(t or "") for t, r in zip(texts, readings)]

    # With the punctuation if both have it, else by the letters alone: Genius'
    # commas stay in the line and are on no syllable.
    for keep in (lambda c: not c.isspace(), str.isalnum):
        at = [i for i, c in enumerate(said or "") if keep(c)]
        mine = [sum(map(keep, p)) for p in pieces]

        if at and "".join(said[i] for i in at).casefold() == "".join(
                c for p in pieces for c in p if keep(c)).casefold() and sum(mine) == len(at):
            out, n = [], 0

            for size in mine:
                out.append((at[n], at[n + size - 1] + 1) if size else None)

                n += size

            return out

    return None


def reading_gaps(texts: list[str], readings: list[str], said: str) -> list[bool] | None:
    """Whether a space follows each syllable's reading in `said`, or None where
    `said` does not read as they do: 愚かさ|とは is "orokasa to wa"."""
    spots = reading_spots(texts, readings, said)

    if spots is None:
        return None

    out, end = [False] * len(spots), None

    for i, spot in enumerate(spots):
        if spot is None:
            continue

        if end is not None and any(c.isspace() for c in said[end:spot[0]]):
            out[i - 1] = True

        end = spot[1]

    return out


def _has_roman(group) -> bool:
    return any(isinstance(y, dict) and _trim(str(y.get("TransliteratedText") or ""))
               for y in (group or {}).get("Syllables") or [])


def join_readings(texts: list[str], readings: list[str], parts: list[bool],
                  japanese: bool = False) -> str:
    """Per-syllable readings as one line, spaced where the words part (Japanese
    by the romaniser's segments)."""
    n = len(texts)
    cut = set()
    k = _kakasi() if japanese or any(KANA.search(t or "") for t in texts) else None

    if k is not None:
        try:
            at = 0

            for seg in _convert(k, canon("".join(texts))):
                at += len(seg.get("orig", "") or "")
                cut.add(at)
        except Exception:                                # noqa: BLE001
            cut = set()

    out, pos = "", 0

    for i in range(n):
        r = (readings[i] or "").strip() or _trim(texts[i] or "")

        out += r
        pos += len(canon(texts[i] or ""))
        if i == n - 1:
            break

        here, nxt = (texts[i] or "").rstrip(), (texts[i + 1] or "").lstrip()

        if not parts[i] or (pos in cut and (
                SCRIPTED.search(here) and SCRIPTED.search(nxt)
                # a quote stands apart from the words around it: 「好き」と
                # reads `"suki" to`, not `"suki"to`
                or SCRIPTED.search(here) and nxt[:1] in QUOTING[::2]
                or here[-1:] in QUOTING[1::2] and SCRIPTED.search(nxt))):
            out += " "

    return re.sub(r"\s+", " ", out).strip()


def _line_roman(group, item=None) -> str:
    """A group's reading as one line of text: its own, or its syllables'."""
    for src in (group, item):
        got = (src or {}).get("TransliteratedText") if isinstance(src, dict) else None

        if isinstance(got, str) and got.strip():
            return _trim(got.strip())

    if not _has_roman(group):
        return ""

    syls = [y for y in (group or {}).get("Syllables") or [] if isinstance(y, dict)]

    if any(SCRIPTED.search(y.get("Text", "") or "")
           and not _trim(str(y.get("TransliteratedText") or "")) for y in syls):
        return ""

    return join_readings([y.get("Text", "") for y in syls],
                         [str(y.get("TransliteratedText") or "") for y in syls],
                         [bool(y.get("IsPartOfWord")) for y in syls])


ROMAN_LANG = {"ja": "ja-Latn", "zh": "zh-Latn-pinyin", "ko": "ko-Latn"}


def roman_lang(lang, items) -> str:
    """The xml:lang a transliteration is filed under: the lyric's own
    language written in Latin letters. Asked of the words when the document
    does not say which language it is."""
    lang = str(lang or "").split("-")[0].lower()

    if not lang:
        said = " ".join(line_text(i) for i in items[:40] if isinstance(i, dict))
        lang = script_of(said, bool(KANA.search(said)))

    return ROMAN_LANG.get(lang, f"{lang}-Latn" if lang else "und-Latn")


def _groups(bg) -> list:
    """A line's Background, however many ways it was written."""
    if isinstance(bg, list):
        return [g for g in bg if isinstance(g, dict)]

    return [bg] if isinstance(bg, dict) else []


def _worth_spans(group) -> bool:
    """Whether this group has a timing or a word cut into pieces, which only
    spans can say."""
    syls = [y for y in (group or {}).get("Syllables") or [] if isinstance(y, dict)]

    return any(isinstance(y.get("StartTime"), (int, float)) or y.get("IsPartOfWord")
               for y in syls)


def render_ttml(body, background: bool = True) -> str:
    doc = payload(body)
    items = next(
        (doc[k] for k in ("Content", "Lines") if isinstance(doc.get(k), list) and doc[k]), None
    )

    if items is None:
        raise ValueError(
            f"no lines in the document (Type={doc.get('Type')!r}, keys={sorted(doc)})"
        )

    typ = doc.get("Type")
    timing = {"Syllable": "Word", "Line": "Line", "Static": "None"}.get(typ, "Line")
    dual = any(i.get("OppositeAligned") for i in items if isinstance(i, dict))

    rows, translit, covers, parts = [], [], [], []

    for n, item in enumerate(items, 1):
        if not isinstance(item, dict):
            continue

        agent = "v2" if item.get("OppositeAligned") else "v1"
        attrs = f' ttm:agent="{agent}" itunes:key="L{n}"'
        lead = item.get("Lead") if isinstance(item.get("Lead"), dict) else None
        bg = [g for g in (_groups(item.get("Background")) if background else [])
              if g.get("Syllables") or str(g.get("Text") or "").strip()]
        nxt = items[n] if n < len(items) else None
        nlead = (nxt or {}).get("Lead") if isinstance(nxt, dict) else None
        until = (nlead or nxt or {}).get("StartTime") if isinstance(nxt, dict) else None
        cover = _covering(item, lead, bool(background) and timing == "Word", until)

        covers.append(cover)

        times = "" if timing == "None" else _tattrs(cover)
        inner = _spans(lead) if _worth_spans(lead) else escape(line_text(item))
        said = _line_roman(lead, item)

        if said:
            inner += f'<span ttm:role="x-roman">{escape(said)}</span>'

        per = [_roman_spans(lead, said)] if lead else []
        worth = _has_roman(lead)

        for g in bg:
            inside = (_spans(g) if g.get("Syllables")
                      else escape(_trim(str(g.get("Text") or ""))))
            said = _line_roman(g)

            if said:
                inside += f'<span ttm:role="x-roman">{escape(said)}</span>'

            worth = worth or _has_roman(g)

            per.append(f'<span ttm:role="x-bg"{_tattrs(g)}>'
                       f'{_roman_spans(g, said)}</span>')

            piece = f'<span ttm:role="x-bg"{_tattrs(g)}>{inside}</span>'

            if g.get("LeadIn") and not isinstance(g.get("StartTime"), (int, float)):
                inner = piece + inner
            else:
                inner += piece

        rows.append(f"<p{times}{attrs}>{inner}</p>")
        parts.append(item.get("SongPart") or None)
        if worth:
            translit.append(f'<text for="L{n}">{"".join(per)}</text>')

    lang = doc.get("LanguageISO2") or doc.get("Language")

    if lang and not doc.get("_lang_settled"):       # the editor's Song info
        try:
            from words import language as _LANG

            said = " ".join(line_text(i) for i in items[:80]
                            if isinstance(i, dict))
            lang = _LANG.check(str(lang), said)[0] or lang
        except Exception:
            pass

    labels = "".join(
        f'<amll:meta key="{at}" value={quoteattr(_trim(str(doc.get(key))))}/>'
        for key, at in LABELS if _trim(str(doc.get(key) or "")))
    root = " ".join(f'{k}="{v}"' for k, v in TTML_NS.items())

    if labels:
        root += f' xmlns:amll="{AMLL_NS}"'

    root += f' itunes:timing="{timing}"'
    if lang:
        root += f" xml:lang={quoteattr(str(lang))}"

    agents = '<ttm:agent type="person" xml:id="v1"/>'

    if dual:
        agents += '<ttm:agent type="person" xml:id="v2"/>'

    writers = "".join(
        f"<songwriter>{escape(_trim(w))}</songwriter>"
        for w in doc.get("SongWriters") or [] if _trim(w)
    )
    meta = f'<iTunesMetadata xmlns="{ITUNES_NS}">'

    meta += f"<songwriters>{writers}</songwriters>" if writers else ""
    if translit:
        meta += (f"<transliterations><transliteration xml:lang="
                 f"{quoteattr(roman_lang(lang, items))}>"
                 + "".join(translit) + "</transliteration></transliterations>")

    meta += "</iTunesMetadata>" + labels

    ends = [c["EndTime"] for c in covers if isinstance(c.get("EndTime"), (int, float))]
    dur = doc.get("EndTime") if isinstance(doc.get("EndTime"), (int, float)) else (
        max(ends) if ends else None
    )
    body_attr = f' dur="{ttml_ts(dur)}"' if dur is not None else ""
    divs = "\n".join(_div(rows[a:b], covers[a:b], parts[a])
                     for a, b in part_runs(parts))

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f"<tt {root}>"
        f"<head><metadata>{agents}{meta}</metadata></head>\n"
        f"<body{body_attr}>{divs}</body></tt>"
    )


def part_runs(parts: list) -> list[tuple[int, int]]:
    """Where each run of equal neighbours in `parts` starts and ends."""
    cuts = [i for i in range(len(parts)) if not i or parts[i] != parts[i - 1]]

    return list(zip(cuts, cuts[1:] + [len(parts)]))


def _div(rows: list, covers: list, part) -> str:
    """One part of the song as a <div>, spanning what its <p>s span,
    background vocals included."""
    starts = [c["StartTime"] for c in covers if isinstance(c.get("StartTime"), (int, float))]
    ends = [c["EndTime"] for c in covers if isinstance(c.get("EndTime"), (int, float))]
    attr = ""

    if starts and ends:
        attr = f' begin="{ttml_ts(min(starts))}" end="{ttml_ts(max(ends))}"'

    name = _trim(str(part.get("Name") or "")) if isinstance(part, dict) else ""

    if name:
        attr += f" itunes:songPart={quoteattr(name)}"

    return f"<div{attr}>\n" + "\n".join(rows) + "\n</div>"


def render(body, fmt: str, background: bool = False) -> str:
    if fmt == "json":
        return json.dumps(body, indent=2, ensure_ascii=False)

    if fmt == "ttml":
        return render_ttml(body, True)

    doc = payload(body)
    items = next(
        (doc[k] for k in ("Content", "Lines") if isinstance(doc.get(k), list) and doc[k]), None
    )

    if items is None:
        raise ValueError(
            f"no lines in the document (Type={doc.get('Type')!r}, "
            f"keys={sorted(doc)}); use --format json to inspect"
        )

    if fmt == "text":
        return "\n".join(line_text(i, background) for i in items)

    if fmt in ("lrc", "elrc"):
        rows = []

        for meta_key, tag in (("id", "id"), ("Language", "la"), ("source", "re")):
            v = doc.get(meta_key)

            if v:
                rows.append(f"[{tag}:{v}]")

        for i in items:
            if fmt == "elrc":
                rows.append(elrc_line(i, background))
            else:
                sec, txt = line_start(i), line_text(i, background)

                rows.append(txt if sec is None else ts(sec) + txt)

        return "\n".join(rows)

    raise ValueError(fmt)
