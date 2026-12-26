"""TTML read into the document shape lyric_doc.timeline() takes: Apple's, lrc.red's,
amll-ttml-db's. Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import functools
import re
import xml.etree.ElementTree as ET

import lyric_doc as SL
from words import part_names as PN


def _tag(el) -> str:
    """Local name. Sources disagree about namespaces -- amll-ttml-db writes its
    <div> with xmlns="" so the lines are in no namespace at all, while Apple's
    own files keep everything in the TTML one."""
    t = el.tag

    return t.rsplit("}", 1)[-1] if isinstance(t, str) and "}" in t else str(t)


def _attr(el, name: str) -> str | None:
    """Attribute by local name, whatever prefix the file bound it to."""
    for k, v in el.attrib.items():
        if k.rsplit("}", 1)[-1] == name:
            return v

    return None


def read_pushed(xml: str, split: str, threshold: float):
    """A document the editor pushed, read: (body, drawable lines). Here, at
    module level, so the player can have it done in another process -- see
    LyricsView.show_live_lyric_soon."""
    body = parse_ttml(xml)

    return body, (SL.timeline(body, split=split, threshold=threshold)
                  if body else None)


def _secs(v) -> float | None:
    """TTML clock value -> seconds. Handles h:mm:ss.mmm, mm:ss.mmm, 12.5s, 300ms."""
    if not isinstance(v, str):
        return None

    return _secs_of(v)


@functools.lru_cache(maxsize=16384)
def _secs_of(v: str) -> float | None:
    """_secs on a string, remembered: the editor pushes the same document
    every few hundred ms, and this was ~8ms of each push on the window."""
    v = v.strip()

    if not v:
        return None

    m = re.fullmatch(r"(\d+(?:\.\d+)?)(ms|s|m|h)?", v)

    if m:
        n = float(m.group(1))

        return n * {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0, None: 1.0}[m.group(2)]

    parts = v.split(":")

    if not 2 <= len(parts) <= 3:
        return None

    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None

    while len(nums) < 3:
        nums.insert(0, 0.0)

    return nums[0] * 3600 + nums[1] * 60 + nums[2]


_ASCII_LETTER = re.compile(r"[A-Za-z]")


def _latin(s: str) -> bool:
    return _ASCII_LETTER.search(s) is not None


_OPENS = "\u00ab\u201c\u00bf\u00a1([{"
_CLOSES = "\u00bb\u201d)]}"
OPENS = _OPENS + "\"'\u2018"


def _apart(a: str, b: str) -> bool:
    """Whether a space belongs between these two spans whatever the file says:
    only around unambiguous quotation marks (not ’, not CJK brackets)."""
    if not (a and b and (b[0] in _OPENS or a[-1] in _CLOSES)):
        return False

    # 傾(かぶ)けば: a kana reading in brackets against Japanese is inside
    # the word it reads.
    if (b[0] in "(（" and _KANA_RE.match(b[1:2]) and _CJK_RE.match(a[-1])) \
            or (a[-1] in ")）" and _KANA_RE.match(a[-2:-1])
                and _CJK_RE.match(b[0])):
        return False

    return True


_KANA_RE = re.compile(r"[぀-ヿ]")
_CJK_RE = re.compile(r"[぀-ヿ㐀-䶿一-鿿々]")


def _syllables(parent, spaced: bool = True) -> list[dict]:
    """Timed <span> children -> Syllables, word breaks from spacing (each span
    a word when the file never spaces, except CJK); untimed spans kept when
    nothing is timed."""
    out = []
    spans = [sp for sp in parent if _tag(sp) == "span" and not _attr(sp, "role")]

    if not any(_secs(_attr(sp, "begin")) is not None for sp in spans) \
            and (parent.text or "").strip():
        spans = []

    for i, sp in enumerate(spans):
        s, e = _secs(_attr(sp, "begin")), _secs(_attr(sp, "end"))
        text = "".join(sp.itertext())
        tail = sp.tail or ""

        if tail.strip():
            text += tail.rstrip()

        nxt = "".join(spans[i + 1].itertext()) if i + 1 < len(spans) else ""

        if spaced:
            part = not (tail and tail != tail.strip())
        elif not (_latin(text) or _latin(nxt)):
            part = True
        else:
            part = (not any(c.isalnum() for c in text)
                    or bool(nxt) and not nxt[0].isalnum())

        if part and _apart(text, nxt):
            part = False

        y = {"Text": text, "IsPartOfWord": part}

        if s is not None:
            y["StartTime"] = s
            y["EndTime"] = e if e is not None else s

        out.append(y)

    if out:
        out[-1]["IsPartOfWord"] = False

    return _repair(out, _secs(_attr(parent, "begin")), _secs(_attr(parent, "end")))


SLACK = 0.25


def _repair(syls: list[dict], begin: float | None = None,
            end: float | None = None) -> list[dict]:
    """Re-time syllables stamped outside their line (e.g. 00:00.000),
    interpolated from sane neighbours; overlaps inside the line are left
    alone."""
    timed = [y for y in syls if isinstance(y.get("StartTime"), (int, float))]

    if len(timed) != len(syls):
        if timed:
            _repair(timed, begin, end)

        return syls

    first = None if begin is None else begin - SLACK
    last = None if end is None else end + SLACK
    good, after = [], None

    for i, y in enumerate(syls):
        if y["EndTime"] < y["StartTime"]:
            continue

        if first is not None:
            fits = y["StartTime"] >= first and (last is None
                                                or y["StartTime"] <= last)
        else:
            fits = after is None or y["StartTime"] >= after

        if fits:
            good.append(i)

            after = y["StartTime"]

    if len(good) == len(syls):
        return syls

    ok = set(good)

    for i, y in enumerate(syls):
        if i in ok:
            continue

        lo = next((syls[j]["EndTime"] for j in range(i - 1, -1, -1) if j in ok), None)
        up = next((syls[j]["StartTime"] for j in range(i + 1, len(syls)) if j in ok), None)

        if lo is None and up is None:
            continue

        lo = up if lo is None else lo
        up = lo if up is None else up
        up = max(lo, up)
        run = [j for j in range(len(syls)) if j not in ok
               and (j == i or lo <= syls[j].get("StartTime", -1) <= up)]
        run = [j for j in run if all(k not in ok for k in range(min(j, i), max(j, i)))]
        k, n = run.index(i), max(len(run), 1)
        y["StartTime"] = lo + (up - lo) * k / n
        y["EndTime"] = lo + (up - lo) * (k + 1) / n

    return syls


PAIRS = {"(": ")", "[": "]", "（": "）", "「": "」", "【": "】"}
# 「」 quote a word the lead sings, so inline it is never a backing vocal.
BG_PAIRS = {k: v for k, v in PAIRS.items() if k != "「"}


def _unbracket(text: str) -> str:
    """The same peel as `_unwrap`, for an ad-lib written as one piece of text."""
    close = PAIRS.get(text[:1])

    if close and len(text) > 2 and text.endswith(close):
        return text[1:-1].strip() or text

    return text


def _unwrap(syls: list[dict]) -> list[dict]:
    """Peel brackets baked into a backing vocal's text, only when they pair up
    across the group."""
    if not syls:
        return syls

    head, tail = syls[0].get("Text", ""), syls[-1].get("Text", "")
    close = PAIRS.get(head[:1])

    if not close or not tail.endswith(close):
        return syls

    if len(syls) == 1 and len(head) < 3:
        return syls

    syls[0]["Text"] = head[1:]
    syls[-1]["Text"] = syls[-1]["Text"][:-1]

    return [y for y in syls if y.get("Text", "").strip()] or syls


def _group(el, spaced: bool = True, bg: bool = False) -> dict:
    syls = _syllables(el, spaced)

    if bg:
        syls = _unwrap(syls)

    g = {"Syllables": syls}
    s, e = _secs(_attr(el, "begin")), _secs(_attr(el, "end"))
    stamps = [y for y in syls if isinstance(y.get("StartTime"), (int, float))]

    if s is None and stamps:
        s = stamps[0]["StartTime"]

    ends = [y["EndTime"] for y in stamps if isinstance(y.get("EndTime"), (int, float))]

    if e is None and ends:
        e = max(ends)

    if s is not None:
        g["StartTime"] = s

    if e is not None:
        g["EndTime"] = e

    return g


def _destamp(items: list[dict]) -> list[dict]:
    """Treat a document whose stamps never advance as static, and say so."""
    starts = [i["StartTime"] for i in items if isinstance(i.get("StartTime"), (int, float))]

    if not starts:
        return items

    if len(set(starts)) > 1 or len(starts) < 2:
        return items

    out = []

    for i in items:
        i = {k: v for k, v in i.items() if k not in ("StartTime", "EndTime", "Lead")}

        i.pop("Background", None)
        if (i.get("Text") or "").strip():
            out.append(i)

    return out or items


def _credits(root) -> tuple[list[str], str, str, dict]:
    """Who wrote the song, who timed this copy, their id (GitHub, prefixed) and
    what song it is, from Apple, lyricsplus and amll tags by local name."""
    head = next((el for el in root if _tag(el) == "head"), root)
    writers, maker, uid, seen, said = [], "", "", set(), {}

    for el in head.iter():
        tag, text = _tag(el), (el.text or "").strip()

        if tag == "songwriter" and text and text.lower() not in seen:
            seen.add(text.lower())
            writers.append(text)
        elif tag == "curator" and text:
            maker = maker or text
        elif tag == "meta":
            key, value = _attr(el, "key"), (_attr(el, "value") or "").strip()

            if key in ("ttmlAuthorGithubLogin", "ttmlAuthor"):
                maker = maker or value
            elif key == "ttmlAuthorGithub" and value.isdigit():
                uid = uid or "github:" + value
            elif key in SL.AMLL_LABELS and value:
                said.setdefault(SL.AMLL_LABELS[key], value)

    return writers, maker, (uid if maker else ""), said


def _agents(root) -> list[str]:
    """The voices the header declares, in declaration order (the first is the
    near side), not the order lines use them."""
    head = next((el for el in root if _tag(el) == "head"), root)
    out: list[str] = []

    for el in head.iter():
        if _tag(el) != "agent":
            continue

        got = _attr(el, "id")

        if got and got not in out:
            out.append(got)

    return out


def _translits(root) -> dict:
    """Apple's per-syllable readings by line key: {key: (lead readings, [bg
    readings, ...])}."""
    out: dict = {}

    for el in root.iter():
        if _tag(el) != "text" or not _attr(el, "for"):
            continue

        lead, bgs = [], []

        for sp in el:
            if _tag(sp) != "span":
                continue

            if _attr(sp, "role") == "x-bg":
                bgs.append([("".join(x.itertext()).strip(),
                             _secs(_attr(x, "begin")))
                            for x in sp if _tag(x) == "span"
                            and not _attr(x, "role")])
            elif not _attr(sp, "role"):
                lead.append(("".join(sp.itertext()).strip(),
                             _secs(_attr(sp, "begin"))))

        out.setdefault(_attr(el, "for"), (lead, bgs))

    return out


def _x_roman(el) -> str:
    """The reading an amll-ttml-db file gives a whole line or backing run."""
    for sp in el:
        if _tag(sp) == "span" and _attr(sp, "role") == "x-roman":
            got = " ".join("".join(sp.itertext()).split())

            if got:
                return got

    return ""


def _pair_roman(syls: list[dict], said: list) -> None:
    """Hang readings on syllables: by position when the counts agree, and
    by start time when they do not."""
    if not said or not syls:
        return

    if len(said) == len(syls):
        for y, (r, _t) in zip(syls, said):
            if r:
                y["TransliteratedText"] = r

        return

    at = {}

    for r, t in said:
        if r and t is not None:
            at.setdefault(round(t, 3), r)

    for y in syls:
        t = y.get("StartTime")

        if isinstance(t, (int, float)) and round(t, 3) in at:
            y["TransliteratedText"] = at[round(t, 3)]


GLUED_LETTERS = 20


def _runs_on(paras) -> bool:
    """Whether some line's Latin spans, read unspaced, run into a word too long
    to be one: the sign of a file that never spaces, not of a few split words."""
    for p in paras:
        for parent in [p] + [sp for sp in p if _attr(sp, "role") == "x-bg"]:
            run = 0

            for sp in parent:
                if _tag(sp) != "span" or _attr(sp, "role"):
                    continue

                text = "".join(sp.itertext())
                run = run + sum(c.isalpha() for c in text) if _latin(text) else 0

                if run > GLUED_LETTERS:
                    return True

    return False


def _song_parts(root) -> dict:
    """{<p>: {"Id", "Name"}} from the <div> each line is in, where the file
    names any of them (Apple's itunes:songPart, or song-part in its guide)."""
    divs = [el for el in root.iter() if _tag(el) == "div"]
    names = [PN.clean(_attr(d, "songPart") or _attr(d, "song-part")) for d in divs]

    if not any(names):
        return {}

    return {p: {"Id": str(n), "Name": name}
            for n, (d, name) in enumerate(zip(divs, names), 1)
            for p in d.iter() if _tag(p) == "p"}


def _primary(root, paras) -> str | None:
    """The agent who sings the song: the first one listed that has a line, else the first
    line's."""
    agents = [_attr(p, "agent") for p in paras]
    used = {a for a in agents if a}

    return (next((a for a in _agents(root) if a in used), None)
            or next((a for a in agents if a), None))


def _is_spaced(paras) -> bool:
    """Whether the file writes the spaces between its spans, so that two without one are the
    same word."""
    return any((sp.tail or "") != (sp.tail or "").strip()
               for p in paras for sp in p if _tag(sp) == "span") or not _runs_on(paras)


def _backing(sp, spaced: bool, ahead: bool, said: list) -> dict | None:
    """One x-bg span as a backing group, or None if it is empty; `ahead` of the lead's words
    in its <p> or not, `said` its romanisation."""
    g = _group(sp, spaced, bg=True)

    if ahead:
        if not isinstance(g.get("StartTime"), (int, float)):
            g["LeadIn"] = True

        g["WrittenAhead"] = True        # see SL.as_written

    if not g["Syllables"]:
        g["Text"] = _unbracket("".join(
            [sp.text or ""] + ["".join(x.itertext()) + (x.tail or "")
                               for x in sp if not _attr(x, "role")]
        ).strip())

    _pair_roman(g["Syllables"], said)

    rom = _x_roman(sp)

    if rom:
        g["TransliteratedText"] = rom

    return g if g["Syllables"] or g.get("Text") else None


def _backings(p, spaced: bool, said: list) -> list[dict]:
    """The backing groups of one <p>; `said` is the romanisation of each, in order."""
    out = []
    ahead = not (p.text or "").strip()

    for sp in p:
        role = _attr(sp, "role") if _tag(sp) == "span" else None

        if role == "x-bg":
            g = _backing(sp, spaced, ahead, said[len(out)] if len(out) < len(said) else [])

            if g:
                out.append(g)
        elif _tag(sp) == "span" and not role:
            ahead = False

        if (sp.tail or "").strip():
            ahead = False

    return out


def _unspanned(p) -> str:
    """The words of a <p> whose spans carry no times, without its backing and notes."""
    return "".join([p.text or ""] + [
        ("" if _attr(sp, "role") else "".join(sp.itertext())) + (sp.tail or "") for sp in p
    ]).strip()


def _read_line(p, spaced: bool, said: tuple) -> dict | None:
    """One <p> as a line, or None if it is empty; `said` is its romanisation, the lead's and
    each backing group's (_translits)."""
    said_lead, said_bg = said
    lead = _group(p, spaced)

    _pair_roman(lead["Syllables"], said_lead)

    bg = _backings(p, spaced, said_bg)
    text = SL.syllables_text(lead["Syllables"]) if lead["Syllables"] else _unspanned(p)

    if not text.strip():
        if not bg:
            return None

        for g in bg:
            g.pop("LeadIn", None)
            g.pop("WrittenAhead", None)

    item: dict = {"Text": text}
    rom = _x_roman(p)
    span = {k: v for k, v in (("StartTime", _secs(_attr(p, "begin"))),
                              ("EndTime", _secs(_attr(p, "end")))) if v is not None}

    if rom:
        item["TransliteratedText"] = rom

    if lead["Syllables"]:
        for k, v in span.items():
            lead.setdefault(k, v)

        item["Lead"] = lead

    item.update(span)

    if bg:
        item["Background"] = bg

    return item


def _read_lines(root, paras) -> list[dict]:
    """Every <p> that holds anything, as a line, with its side and its part of the song."""
    primary, spaced = _primary(root, paras), _is_spaced(paras)
    translits, parts = _translits(root), _song_parts(root)
    items = []

    for p in paras:
        item = _read_line(p, spaced, translits.get(_attr(p, "key") or "", ([], [])))

        if item is None:
            continue

        agent = _attr(p, "agent")

        if primary and agent and agent != primary:
            item["OppositeAligned"] = True

        if p in parts:
            item["SongPart"] = parts[p]

        items.append(item)

    return items


def parse_ttml(xml: str | bytes) -> dict | None:
    """Apple-style TTML -> the document shape timeline() reads."""
    try:
        root = ET.fromstring(xml)
    except Exception:
        return None

    paras = [el for el in root.iter() if _tag(el) == "p"]
    items = _read_lines(root, paras) if paras else []

    if not items:
        return None

    cjk = any(SL.CJK.search(i["Text"]) for i in items)
    items = _destamp(items)
    worded = any(isinstance(y.get("StartTime"), (int, float))
                 for i in items
                 for y in ((i.get("Lead") or {}).get("Syllables") or []))
    typed = "Syllable" if worded else (
        "Line" if any("StartTime" in i for i in items) else "Static")
    doc = {
        "Type": typed,
        ("Lines" if typed == "Static" else "Content"): items,
        "HasTransliterations": cjk,
    }
    writers, maker, uid, said = _credits(root)

    for key, value in (("Language", _attr(root, "lang")), ("SongWriters", writers),
                       ("_maker", maker), ("_maker_id", uid)):
        if value:
            doc[key] = value

    doc.update(said)

    return doc
