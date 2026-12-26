"""Ad-libs: bracketed pieces, shouts and stray lines made backing vocals."""

from __future__ import annotations

import re

import lyric_doc as SL

from .judging import _items, _key, _line_end
from .matching import _kin
from .names import BRACKETED
from .relaying import _relay, _slide, _unlump

OPENERS, CLOSERS = "([（【", ")]）】"

ASIDE_REACH = 2.0
ASIDE_TRIM = " \t,;:.-—–~(（[【"


def _unclosed(text: str) -> str:
    """The line without a bracket the lifted piece left hanging open.

    QQ writes 'Woo' where Apple writes '(Woo, woo)', so peeling the ad-lib
    off the tail can cut inside the brackets and leave the line reading
    "I ain't playin' nice (Woo".
    """
    depth, at = 0, None

    for i, c in enumerate(text or ""):
        if c in OPENERS:
            if not depth:
                at = i

            depth += 1
        elif c in CLOSERS and depth:
            depth -= 1

    return text[:at].rstrip(ASIDE_TRIM) if depth and at is not None else text


def _peel_aside(new: dict, q: dict, qit: list, start, end):
    """Lift a trailing ad-lib out of a line when the donor's line is a prefix
    of it and another donor line, near in time, says the leftover; else
    None."""
    text = new.get("Text") or ""
    ours, theirs = _key(text), _key(SL.line_text(q))

    if not theirs or not ours.startswith(theirs) or len(ours) <= len(theirs):
        return None

    want = ours[len(theirs):]
    idx = [i for i, c in enumerate(text) if c.isalnum()]

    if len(idx) != len(ours) or len(theirs) >= len(idx):
        return None

    cut = idx[len(theirs)]
    core = _unclosed(text[:cut].rstrip(ASIDE_TRIM))

    if not core:
        return None

    lo = start if isinstance(start, (int, float)) else None
    hi = (end if isinstance(end, (int, float)) else lo)

    for j, other in enumerate(qit):
        if other is q or _key(SL.line_text(other)) != want:
            continue

        syls = (other.get("Lead") or {}).get("Syllables") or []
        s2, e2 = SL.line_start(other), _line_end(other)

        if not syls or not isinstance(s2, (int, float)):
            continue

        if lo is not None and not (lo - ASIDE_REACH <= s2 <= (hi or lo) + ASIDE_REACH):
            continue

        new["Text"] = core

        return {"Syllables": syls, "StartTime": s2,
                "EndTime": e2 if isinstance(e2, (int, float)) else s2}, j

    return None


STRAY_REACH = 0.6


def _asides_in(text: str) -> list:
    """The bracketed pieces of a line, so an ad-lib already written into the
    lyric is not written a second time beside it."""
    return [m for m in re.findall(r"[(\[（【]([^)\]）】]*)[)\]）】]", text or "")
            if _key(m)]


def _spoken_for(text: str, line: dict) -> bool:
    """Whether the line already writes this ad-lib into its own text.

    Two shouts at the same moment are one shout, whichever way each side
    happened to spell it -- Apple's "(Ooh)" against QQ's "Woo". Writing both
    puts the same voice on the screen twice.
    """
    key = _key(text)

    return any(_kin(key, _key(a)) or (_a_cry(a) and _a_cry(text))
               for a in _asides_in(line.get("Text") or ""))


def _echoes(key: str, j: int, line: dict, said: list) -> bool:
    """Whether the donor has these words elsewhere over the same seconds."""
    lo, hi = line.get("StartTime"), line.get("EndTime")

    if not isinstance(lo, (int, float)):
        return False

    hi = hi if isinstance(hi, (int, float)) else lo

    return any(k and key in k and i != j and s <= hi and e >= lo
               for i, s, e, k in said)


DOUBLE_SLACK = 0.15


def _spans_of(line: dict) -> list:
    """Every voice one finished line draws, as (words, start, end)."""
    out = []
    lead, at, done = line.get("Lead"), SL.line_start(line), _line_end(line)

    if isinstance(lead, dict) and (lead.get("Syllables") or []) \
            and isinstance(at, (int, float)):
        out.append((_key(SL.line_text(line)), at,
                    done if isinstance(done, (int, float)) else at))

    for g in (line.get("Background") or []):
        syls = (g or {}).get("Syllables") or []
        s, e = _group_span(g, syls)

        if syls and isinstance(s, (int, float)):
            out.append((_key(SL.syllables_text(syls)), s,
                        e if isinstance(e, (int, float)) else s))

    return out


def _doubled(out: list, key: str, at: float, until: float) -> bool:
    """Whether the document already sings these words across these seconds."""
    for line in out:
        for k, s, e in _spans_of(line):
            if not k or not (_kin(key, k) or key in k):
                continue

            if min(until, e) - max(at, s) > -DOUBLE_SLACK:
                return True

    return False


def _place_dark(out: list, qit: list, spoken: set) -> None:
    """A line with no time and no letter match, given the stamp of the one
    donor line left free between its lit neighbours; words stay the base's."""
    lit = [i for i, ln in enumerate(out)
           if isinstance(ln.get("StartTime"), (int, float))]

    if len(lit) < 2:
        return

    free = []

    for q in qit:
        at, done = SL.line_start(q), _line_end(q)
        text = SL.line_text(q) or ""

        if isinstance(at, (int, float)) and _key(text) and not _a_cry(text):
            free.append((q, at, done if isinstance(done, (int, float)) else at))

    if not free:
        return

    for a, b in zip(lit, lit[1:]):
        if b - a != 2:
            continue

        lo, hi = _line_end(out[a]), out[b]["StartTime"]

        if not isinstance(lo, (int, float)) or lo >= hi:
            continue

        said = [(q, at, done) for q, at, done in free
                if id(q) not in spoken and lo - STRAY_REACH <= at < hi]

        if len(said) != 1:
            continue

        q, at, done = said[0]
        ln = out[a + 1]

        if _spoken_for(SL.line_text(q), ln):
            continue

        start = max(at, lo)
        ln["StartTime"] = start
        ln["EndTime"] = max(min(done, hi), start + 0.05)

        spoken.add(id(q))


def _lift_strays(out: list, qit: list, spoken: set, slid: dict) -> None:
    """The donor's ad-libs our lines have no place for, lifted onto them:
    shouts (CRIES) and echoes of the donor's own lines; bracketed ones left
    alone."""
    starts = [(i, ln.get("StartTime")) for i, ln in enumerate(out)
              if isinstance(ln.get("StartTime"), (int, float))]

    if not starts:
        return

    said = []

    for j, q in enumerate(qit):
        s, e = SL.line_start(q), _line_end(q)

        if isinstance(s, (int, float)):
            said.append((j, s, e if isinstance(e, (int, float)) else s,
                         _key(SL.line_text(q))))

    for j, q in enumerate(qit):
        if id(q) in spoken:
            continue

        text = SL.line_text(q) or ""
        key = _key(text)
        syls = (q.get("Lead") or {}).get("Syllables") or []
        begin = SL.line_start(q)

        if not key or not syls or not isinstance(begin, (int, float)):
            continue

        if len([w for w in re.split(r"[^\w'’-]+", text) if w]) > CRY_WORDS:
            continue

        host = None

        for i, at in starts:
            if at <= begin:
                host = i
            else:
                break

        if host is None:
            continue

        ln = out[host]
        stop = ln.get("EndTime")

        if isinstance(stop, (int, float)) and begin > stop + STRAY_REACH:
            continue

        if _kin(key, _key(ln.get("Text") or "")):
            continue

        if not (_a_cry(text) or _echoes(key, j, ln, said)):
            continue

        if _spoken_for(text, ln) or (host + 1 < len(out)
                                     and _spoken_for(text, out[host + 1])):
            continue

        groups = ln.setdefault("Background", [])

        if any(_kin(key, _key(SL.line_text({"Lead": g}))) for g in groups
               if isinstance(g, dict)):
            continue

        end = _line_end(q)
        group = _slide({"Syllables": syls, "StartTime": begin,
                        "EndTime": end if isinstance(end, (int, float)) else begin},
                       slid.get(host, 0.0))

        if _doubled(out, key, group["StartTime"], group["EndTime"]):
            continue

        groups.append(group)
        groups.sort(key=lambda g: (g.get("StartTime")
                                   if isinstance(g.get("StartTime"), (int, float))
                                   else 0.0))

        if isinstance(ln.get("EndTime"), (int, float)):
            # an ad-lib may run on as a background, not stretch its host over
            # the next line
            nxt = SL.line_start(out[host + 1]) if host + 1 < len(out) else None
            reach = group["EndTime"]

            if isinstance(nxt, (int, float)):
                reach = min(reach, max(ln["EndTime"], nxt))

            ln["EndTime"] = max(ln["EndTime"], reach)


def _syls_of(part: dict) -> list:
    """The syllables of a line or of one of its backing groups."""
    lead = part.get("Lead")

    return ((lead.get("Syllables") if isinstance(lead, dict) else None)
            or part.get("Syllables") or [])


def _group_span(part: dict, syls: list):
    """(start, end) of a line or a backing group, from whatever it carries."""
    at = part.get("StartTime")

    if not isinstance(at, (int, float)):
        at = syls[0].get("StartTime") if syls else None

    done = part.get("EndTime")

    if not isinstance(done, (int, float)):
        done = syls[-1].get("EndTime") if syls else None

    return at, done if isinstance(done, (int, float)) else at


def _our_words(inner: str, syls: list) -> list:
    """The base's own words for an ad-lib on the donor's clock: relayed whole,
    over part of the donor line, or one stamp for unlump to cut."""
    if not syls:
        return []

    said = _relay(inner, syls)

    if said:
        return said

    key = _key(inner)
    keys = [_key(y.get("Text") or "") for y in syls]

    for i in range(len(syls)):
        run = ""

        for j in range(i, len(syls)):
            run += keys[j]

            if run == key:
                said = _relay(inner, syls[i:j + 1])

                if said:
                    return said

            if len(run) >= len(key):
                break

    return [{"Text": inner.strip(), "StartTime": syls[0].get("StartTime"),
             "EndTime": syls[-1].get("EndTime")}]


def _peel_bracket(new: dict, pool: list, start, end, spoken: set) -> list:
    """Ad-libs the base writes in brackets inside a line, peeled into a backing
    group with a donor's timing (loose match); untimed ones stay."""
    text = new.get("Text") or ""

    if not text or "(" not in text and "（" not in text and "[" not in text \
            and "【" not in text:
        return []

    lo = start if isinstance(start, (int, float)) else None

    if lo is None:
        return []

    hi = end if isinstance(end, (int, float)) else lo
    got = []

    def take(m):
        inner = m.group(1)
        key = _key(inner)

        if not key:
            return m.group(0)

        best = None
        cry = _a_cry(inner)

        for item, s, e, k, syls in pool:
            if id(item) in spoken:
                continue

            said = SL.line_text({"Lead": item}) or ""

            if not (_kin(key, k) or (cry and _a_cry(said))):
                continue

            if not (lo - ASIDE_REACH <= s <= hi + ASIDE_REACH):
                continue

            near = (0 if _kin(key, k) else 1,
                    abs(len(k) - len(key)), abs(s - lo))

            if best is None or near < best[0]:
                best = (near, item, syls)

        if best is None:
            return m.group(0)

        item, syls = best[1], best[2]
        said = _our_words(inner, syls)

        got.append({"Syllables": said, "StartTime": said[0]["StartTime"],
                    "EndTime": said[-1]["EndTime"]})
        spoken.add(id(item))

        return ""

    left = re.sub(r"\s{2,}", " ", BRACKETED.sub(take, text)).strip()

    if not got:
        return []

    if not _key(left):
        del got[:]
        return []

    new["Text"] = left

    return got


CRIES = {"yeah", "yea", "yah", "yuh", "ye", "oh", "ooh", "ohh", "oo", "ah",
         "ahh", "aah", "uh", "uhh", "huh", "hey", "ay", "ayy", "aye", "woo",
         "whoo", "hoo", "wow", "damn", "god", "lord", "what", "nah", "na",
         "la", "mm", "mmm", "hmm", "hm", "ha", "haha", "hahaha", "go", "come",
         "on", "let's", "lets", "yo", "ey", "eh", "okay", "ok", "mhm", "brr",
         "skrrt", "uh-huh", "woah", "whoa", "baby", "now", "yes", "no", "one",
         "two", "three", "four"}
CRY_WORDS = 4
ASIDE_WORDS = 6


def _a_cry(text: str) -> bool:
    """Whether a line is nothing but shouting: yeah, ooh, come on, oh God."""
    words = [w.strip("'’-") for w in re.split(r"[^\w'’-]+", (text or "").lower()) if w]

    return bool(words) and all(w in CRIES for w in words)


def _cry_lines(items: list[dict]) -> set:
    """Lines that are an ad-lib filed as a line of its own: all CRIES, short,
    repeated, between full lines, not first or last."""
    from collections import Counter

    texts = [SL.line_text(i) or "" for i in items]
    keys = [_key(t) for t in texts]
    sizes = [len(t.split()) for t in texts]
    seen = Counter(k for k, n in zip(keys, sizes) if k and n <= CRY_WORDS)
    out = set()

    for i, (k, n) in enumerate(zip(keys, sizes)):
        if not k or n > CRY_WORDS or seen[k] < 2:
            continue

        if i == 0 or i + 1 >= len(items):
            continue

        if keys[i - 1] == k or keys[i + 1] == k:
            continue

        if sizes[i - 1] <= CRY_WORDS or sizes[i + 1] <= CRY_WORDS:
            continue

        if _a_cry(texts[i]):
            out.add(i)

    return out


def split_asides(doc):
    """Bracketed ad-libs inside a line made backing groups on the line's own
    timing; a lone bracket line joins the line before; runs of them stay
    unless all shouts."""
    body = SL.payload(doc or {})
    items = _items(body)

    if not items:
        return doc

    aside = [_all_aside(SL.line_text(it)) for it in items]
    out, touched = [], False

    for i, it in enumerate(items):
        if out and aside[i] and _fold_onto(out[-1], it, _alone(aside, i)):
            touched = True

            continue

        got = _split_aside(it)
        touched = touched or got is not None

        out.append(got if got is not None else _own(it))

    if not touched:
        return doc

    fresh = {k: v for k, v in body.items() if k not in ("Content", "Lines")}
    fresh["Content"] = out

    return fresh


UNBRACKET = "()[]（）【】"
WHOLLY = re.compile(r"^\s*[(（\[【]([^)）\]】]+)[)）\]】]\s*$")


def _all_aside(text: str) -> bool:
    """Whether the line is one bracket and nothing else."""
    return bool(WHOLLY.match(text or ""))


def _alone(aside: list, i: int) -> bool:
    """Whether the bracketed line at `i` is the only one in its run."""
    return not ((i and aside[i - 1]) or (i + 1 < len(aside) and aside[i + 1]))


def _fold_onto(host: dict, it: dict, alone: bool = True) -> bool:
    """Put a wholly-bracketed line onto the line before it. True if it went.

    The host is edited in place, so it has to be a copy this pass made rather
    than the caller's own line -- everything reaching here has been through
    _split_aside or this, and both copy.
    """
    syls = _syls_of(it)
    begin, end = _group_span(it, syls)
    was = _line_end(host)

    if not syls or not isinstance(begin, (int, float)):
        return False

    said = SL.line_text({"Lead": {"Syllables": syls}}) or ""
    cap = ASIDE_WORDS if alone else CRY_WORDS

    if len([w for w in said.strip(UNBRACKET + " ").split() if _key(w)]) > cap:
        return False

    if _key(said) == _key(SL.line_text(host)):
        return False

    if isinstance(was, (int, float)) and not (was - ASIDE_REACH <= begin
                                              <= was + ASIDE_REACH):
        return False

    said = [{**y, "Text": (y.get("Text") or "").strip(UNBRACKET + " ")}
            for y in _unlump(syls)]
    said = [y for y in said if y["Text"]]

    if not any(_key(y["Text"]) for y in said):
        return False

    group = {"Syllables": said, "StartTime": said[0].get("StartTime"),
             "EndTime": said[-1].get("EndTime")}
    bg = [g for g in (host.get("Background") or []) if isinstance(g, dict)]

    bg.append(group)

    for g in (it.get("Background") or []):
        if isinstance(g, dict):
            bg.append(g)

    bg.sort(key=lambda g: (g.get("StartTime") if isinstance(g.get("StartTime"),
                                                            (int, float)) else 0.0))

    host["Background"] = bg

    if isinstance(host.get("EndTime"), (int, float)) and isinstance(end, (int, float)):
        host["EndTime"] = max(host["EndTime"], end)

    return True


def _own(it: dict) -> dict:
    """A copy deep enough to take a Background of its own. The document this
    is walking belongs to the cache, and a line folded onto it in place would
    be found there by the next reader."""
    got = dict(it)

    if isinstance(got.get("Background"), list):
        got["Background"] = list(got["Background"])

    return got


def _unbracket_edges(syls: list, run: list, drop: set, edits: dict) -> None:
    """Take the brackets off what an ad-lib leaves behind, one neighbour each
    side; empty marks are dropped."""
    for i, chars, at_end in ((run[0] - 1, OPENERS, True),
                             (run[-1] + 1, CLOSERS, False)):
        if not (0 <= i < len(syls)) or i in drop:
            continue

        was = edits.get(i, syls[i].get("Text") or "")
        cut = chars + " \t" + SL.ZWSP
        got = was.rstrip(cut) if at_end else was.lstrip(cut)

        if got != was:
            edits[i] = got.strip()


def _reglue(syls: list, kept: list, live: list) -> None:
    """Let a word end where the ad-lib that was finishing it went (restore the
    IsPartOfWord flag)."""
    for pos, i in enumerate(live):
        nxt = live[pos + 1] if pos + 1 < len(live) else len(syls)

        if nxt == i + 1:
            continue

        glue = bool(syls[nxt - 1].get("IsPartOfWord"))

        if bool(kept[pos].get("IsPartOfWord")) != glue:
            kept[pos] = {**kept[pos], "IsPartOfWord": glue}


def _split_aside(it: dict):
    """One line, with its bracketed ad-libs moved into Background, or None
    where there was nothing to move."""
    lead = it.get("Lead") if isinstance(it.get("Lead"), dict) else None
    syls = (lead or {}).get("Syllables") or []
    text = SL.line_text(it)

    if not syls or not BRACKETED.search(text or ""):
        return None

    syls = _unlump(syls)
    spans, at = [], 0

    for y in syls:
        n = len(_key(y.get("Text") or ""))

        spans.append((at, at + n))
        at += n

    drop, groups, cuts, edits = set(), [], [], {}

    for m in BRACKETED.finditer(text):
        key = _key(m.group(1))

        if not key:
            continue

        lo = len(_key(text[:m.start()]))
        hi = lo + len(key)
        run = [i for i, (a, b) in enumerate(spans) if a >= lo and b <= hi and b > a]

        if not run or run[-1] - run[0] + 1 != len(run) or drop & set(run):
            continue

        if "".join(_key(syls[i].get("Text") or "") for i in run) != key:
            continue

        if len(run) == sum(1 for a, b in spans if b > a):
            continue

        said, spill = [], ""

        for pos, i in enumerate(run):
            y = dict(syls[i])
            txt = y.get("Text") or ""

            if pos == 0:
                at = min((txt.find(c) for c in OPENERS if c in txt), default=-1)

                if at >= 0:
                    spill, txt = spill + txt[:at], txt[at + 1:]

            if pos == len(run) - 1:
                at = max((txt.rfind(c) for c in CLOSERS if c in txt), default=-1)

                if at >= 0:
                    txt, spill = txt[:at], spill + txt[at + 1:]

            y["Text"] = txt.strip(UNBRACKET + " ")

            said.append(y)

        if not said or not any(_key(y["Text"]) for y in said):
            continue

        drop.update(run)
        _unbracket_edges(syls, run, drop, edits)

        if spill.strip():
            side = [i for i in (run[0] - 1, run[-1] + 1)
                    if 0 <= i < len(syls) and i not in drop]

            if side:
                i = side[0]
                was = edits.get(i, syls[i].get("Text") or "")
                edits[i] = ((was + spill.strip()) if i < run[0]
                            else (spill.strip() + was)).strip()

        cuts.append(m.span())
        groups.append({"Syllables": said,
                       "StartTime": said[0].get("StartTime"),
                       "EndTime": said[-1].get("EndTime")})

    kept, live = [], []

    for i, y in enumerate(syls):
        if i in drop:
            continue

        if i in edits:
            if not edits[i]:
                continue

            y = {**y, "Text": edits[i]}

        live.append(i)
        kept.append(y)

    _reglue(syls, kept, live)

    if not groups or not kept:
        return None

    left = text

    for a, b in reversed(cuts):
        left = left[:a] + left[b:]

    left = re.sub(r"\s{2,}", " ", left).strip()
    got = dict(it)

    if isinstance(got.get("Text"), str):
        got["Text"] = left

    got["Lead"] = {**(lead or {}), "Syllables": kept}

    if isinstance(got["Lead"].get("EndTime"), (int, float)):
        got["Lead"]["EndTime"] = max(
            [y.get("EndTime") for y in kept
             if isinstance(y.get("EndTime"), (int, float))] or [got["Lead"]["EndTime"]])

    bg = [g for g in (it.get("Background") or []) if isinstance(g, dict)] + groups

    bg.sort(key=lambda g: (g.get("StartTime") if isinstance(g.get("StartTime"),
                                                            (int, float)) else 0.0))

    got["Background"] = bg

    return got


def fold_cries(doc):
    """Ad-libs filed as their own lines, folded onto the line before them.

    Their timing comes with them untouched -- the point is not to re-time
    anything, only to stop a shout taking a line's worth of the screen and a
    turn in the scroll.
    """
    body = SL.payload(doc or {})
    items = _items(body)
    picks = _cry_lines(items) if len(items) > 2 else set()

    if not picks:
        return doc

    out: list[dict] = []

    for i, it in enumerate(items):
        lead = (it.get("Lead") or {}) if isinstance(it.get("Lead"), dict) else {}
        syls = lead.get("Syllables") or []

        if i in picks and out and syls:
            host = out[-1]
            end = _line_end(it)
            groups = host.setdefault("Background", [])

            groups.append({"Syllables": syls, "StartTime": SL.line_start(it),
                           "EndTime": end})

            for g in (it.get("Background") or []):
                if isinstance(g, dict):
                    groups.append(g)

                    e = g.get("EndTime")

                    if isinstance(e, (int, float)):
                        end = e if not isinstance(end, (int, float)) else max(end, e)

            if isinstance(end, (int, float)) and isinstance(host.get("EndTime"), (int, float)):
                host["EndTime"] = max(host["EndTime"], end)

            continue

        fresh = dict(it)

        if isinstance(fresh.get("Background"), list):
            fresh["Background"] = list(fresh["Background"])

        out.append(fresh)

    got = {k: v for k, v in body.items() if k not in ("Content", "Lines")}
    got["Content"] = out

    return got
