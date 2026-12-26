"""One document's lines with another's word timing."""

from __future__ import annotations

import lyric_doc as SL

from . import ranking
from .apple import from_apple, from_lrcred_model
from .asides import (_group_span, _lift_strays, _peel_aside, _peel_bracket,
                     _place_dark, _syls_of)
from .asking import _parallel
from .clocks import (BLEND_STEADY, _agree, _astray, _drift, _guessed, _in_step,
                     _last_end, _stamped, _steadier, _wander, in_order)
from .contributors import writers_of
from .genius import from_genius
from .judging import (RANK, WORDED_SHARE, _are_times, _items, _key, _lead_syls, _line_end,
                      _shorter, _thinner, other_song, quality)
from .kugou import from_kugou
from .kuwo import from_kuwo
from .lrclib import from_lrclib
from .matching import (BLEND_JUMP, _between, _coherent, _filed_apart, _near_pairs,
                       _pair, _regroup, _retime, _same_lines, _shared, _timely, _unaside)
from .names import BRACKETED
from .netease import from_netease
from .origin import spicy_stamp, unblended
from .qq import from_qq
from .ranking import BASE_FROM, BASE_WORDS
from .recutting import _alike, _fits, _on_clock, _one_owner, _restream
from .relaying import RECUT_LIKE, _relay, _slide, unlump

BLEND_TAIL = 0.35
BLEND_HOLD = 0.15
# A donor that moved a line's start by less than this lent the line nothing (_Weave.credit):
# a blend credited to NetEase for trimming seven line ends was the base's own line sync (2026-12-08).
BLEND_LENT = 0.1


def _words_from(doc) -> str:
    """What to call the document the lines were taken from."""
    if (doc or {}).get("_source_unknown"):
        return "Spicy Lyrics · source unknown"

    return {"aml": "Apple Music", "spl": "Spicy Lyrics community",
            "spt": "Spotify"}.get(str((doc or {}).get("source") or ""),
                                  "Spicy Lyrics")


def _blended(tid: str, meta: dict, local, timing, whose: str, alone: str,
             above=None, spare=None, spare_name: str = "",
             spare_alone: str = "") -> dict | None:
    """Apple Music's (or another base's) lines with somebody else's word timing
    under them; bases from _bases, `local` offered too. No request of its
    own."""
    got = _parallel({
        "timed": lambda: timing(tid, meta),
        **({"spare": lambda: spare(tid, meta)} if spare is not None else {}),
    })
    picks = _bases(tid, meta, local, above)

    if not picks:
        return None

    base, words, origin = picks[0]
    lead, fill = in_order(base, (got["timed"], whose, alone),
                          (got.get("spare"), spare_name, spare_alone))
    out = _blend(base, words, lead[0], None, origin, lead[1], fill[0], fill[1])

    if unblended(out) or (spare is not None and not _both_used(out, whose, spare_name)):
        out = None

    return stand_down(out, lead[0], base, lead[2])


def _both_used(doc, *names) -> bool:
    """Whether a three-way blend's words came from both donors; with one it is
    the two-way blend under the wrong name."""
    via = str(SL.payload(doc or {}).get("_via") or (doc or {}).get("_via") or "")

    return all(n in via.split(" + ") for n in names)


def _bases(tid: str, meta: dict, local, above) -> list:
    """The documents a blend may take its lines from, best first (Apple,
    LRCLIB, Genius), from `above` or asked, stopping at a
    line-timed one."""
    above = above or {}
    on, shut = set(ranking.BASE_ON), set(ranking.BASE_SHUT)
    local = SL.payload(local) if local else None
    picks = []

    if local and "bini" in on and _words_from(local) == "Apple Music":
        picks.append((local, "Apple Music", "spicy"))

    fetchers = {"bini": from_apple, "lrclib": from_lrclib,
                "genius": from_genius}

    for name in BASE_FROM:
        if name not in on:
            continue

        fetch = fetchers[name]

        if any(RANK.get(quality(d), 0) >= RANK["line"] for d, _w, _o in picks):
            if name not in above:
                continue

        doc = above.get(name)

        if doc is None and name not in above and name not in shut:
            doc = (fetch(tid, meta) if name != "genius"
                   else fetch(tid, meta, above=above))

        doc = SL.payload(doc) if doc else None

        if not doc and name == "bini":
            model = above.get("lrcmodel")

            if model is None and not shut & {name, "lrcmodel"}:
                model = from_lrcred_model(tid, meta)

            doc = _starts_only(SL.payload(model)) if model else None

        if doc:
            picks.append((doc, BASE_WORDS.get(name, name), name))

    picks = [(d, w, o) for d, w, o in picks if d and quality(d) != "none"]

    picks.sort(key=lambda p: RANK.get(quality(p[0]), 0), reverse=True)

    return picks


def _starts_only(doc):
    """lrc.red's model sync as Apple's lines and their starts, ended as LRC is.

    The model's ends run well off; its line starts and Apple's words are good.
    """
    rows = [(SL.line_start(it), SL.line_text(it)) for it in _items(doc)]
    rows = sorted((t, x) for t, x in rows if x and isinstance(t, (int, float)))

    if not rows:
        return None

    out = []

    for i, (t, text) in enumerate(rows):
        nxt = rows[i + 1][0] if i + 1 < len(rows) else None

        out.append({"Text": text, "StartTime": t,
                    "EndTime": min(nxt, t + 10.0) if nxt is not None else t + 6.0})

    rest = {k: v for k, v in doc.items()
            if k not in ("Type", "Content", "Lines", "_by_model")}

    return {**rest, "Type": "Line", "Content": out}


def stand_down(out, donor, base, alone: str):
    """The blend, or the donor's own document where the blend was not worth it;
    shared with eval_blends.py so the rule cannot drift."""
    rank = lambda d: RANK.get(quality(d), 0) if d else 0        # noqa: E731

    if donor and other_song(donor, base):
        return out

    if donor and rank(donor) > rank(out):
        out = dict(_reworded(donor, base))
        out["_alone"] = alone
    elif donor and (_thinner(out, donor) or _shorter(out, donor)):
        out = dict(_reworded(donor, base))
        out["_alone"] = alone

    return out


def _reworded(donor, base):
    """The donor's document re-lettered from the base wherever the base has the
    line, cut along the donor's syllables."""
    dit, bit = _items(SL.payload(donor)), _items(SL.payload(base or {}))

    if not dit or not bit:
        return donor

    a = [_key(SL.line_text(i)) for i in dit]
    b = [_key(SL.line_text(i)) for i in bit]

    mate = _same_lines(a, b)

    mate.update(_near_pairs(a, b, mate))

    out, said = [], 0

    for i, it in enumerate(dit):
        lead = it.get("Lead") if isinstance(it.get("Lead"), dict) else None
        syls = (lead or {}).get("Syllables") or []
        text = SL.line_text(bit[mate[i]]) if i in mate else ""
        got = _relay(text, syls) if (text and syls) else None

        if not got:
            out.append(it)
            continue

        said += 1
        out.append({**it, "Text": text, "Lead": {**lead, "Syllables": got}})

    if not said:
        return donor

    doc = SL.payload(donor)
    key = "Content" if isinstance(doc.get("Content"), list) else "Lines"

    return {**doc, key: out, **spicy_stamp(base)}


def from_blend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """Apple Music's lines with QQ Music's word timing."""
    return _blended(tid, meta, local, from_qq, "QQ Music", "qq", above)


def from_kublend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """The blend with Kugou underneath instead (the same data as QQ, a second
    door)."""
    return _blended(tid, meta, local, from_kugou, "Kugou", "kugou", above)


def from_neblend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """The blend with NetEase's word timings under Apple's lines."""
    return _blended(tid, meta, local, from_netease, "NetEase", "netease", above)


def from_triblend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """Apple's lines, one donor's words (NetEase, or QQ per in_order), and the
    other only for lines the first misses or misplaces (_astray)."""
    return _blended(tid, meta, local, from_netease, "NetEase", "netease",
                    above, from_qq, "QQ Music", "qq")


def from_kutriblend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """The three-way blend with Kugou as the second donor instead of QQ: the
    same numbers through a door that fails separately."""
    return _blended(tid, meta, local, from_netease, "NetEase", "netease",
                    above, from_kugou, "Kugou", "kugou")


def from_kwblend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """Apple Music's lines with Kuwo's word timing: mostly QQ's numbers, another door."""
    return _blended(tid, meta, local, from_kuwo, "Kuwo", "kuwo", above)


def from_kwtriblend(tid: str, meta: dict, local=None, above=None) -> dict | None:
    """Apple's lines, NetEase's words, and Kuwo for the lines NetEase misses."""
    return _blended(tid, meta, local, from_netease, "NetEase", "netease",
                    above, from_kuwo, "Kuwo", "kuwo")


from_blend.wants_above = True
from_kublend.wants_above = True
from_neblend.wants_above = True
from_triblend.wants_above = True
from_kutriblend.wants_above = True
from_kwblend.wants_above = True
from_kwtriblend.wants_above = True


class _Weave:
    """One blend being made: the base's lines, the donors', and which of them go together.

    `mate` pairs a base line with one of `lines`: the lead donor's own, then those cut anew
    from its words, then those the spare donor lent."""

    def __init__(self, base: list, lead, spare) -> None:
        self.base = base
        self.own = _items(SL.payload(lead)) if lead else []
        self.spare = _items(SL.payload(spare)) if spare else []
        self.apart = _filed_apart(lead) | _filed_apart(spare)

        self.lines = self.own
        self.mate: dict[int, int] = {}
        self.late: dict[int, int] = {}        # pairs refused for their time, base line -> own line

        self.borrowed: set = set()            # base lines the spare donor has the words of
        self.rhythm: set = set()              # those of them that keep the base's start
        self.spoken: set = set()              # id() of the donor lines and groups already used
        self.used: set[str] = set()           # who gave something: "lead", "spare"

        self.slid: dict[int, float] = {}      # how far a line's donor words were moved
        self.over: dict[int, float] = {}      # how far the base runs a line into the next

    # -- who goes with whom ------------------------------------------------

    def lent(self, mate: dict, lines: list, i: int) -> list | None:
        """The words base line `i` would come out with, from the line it is paired with."""
        got = lines[mate[i]] if i in mate and mate[i] < len(lines) else None
        syls = _lead_syls(got)

        return _relay(_unaside(SL.line_text(self.base[i]), self.apart), syls,
                      _alike(got)) if syls else None

    def timed(self, mate: dict, lines: list, i: int) -> tuple[int, float]:
        """How many of line i's words its pairing times, and how far from the base line's
        own span those words sit (smaller is closer)."""
        lent = self.lent(mate, lines, i)

        if not lent:
            return 0, float("inf")

        b_s, b_e = SL.line_start(self.base[i]), _line_end(self.base[i])

        if not _are_times(b_s):
            return len(lent), 0.0

        far = abs(lent[0]["StartTime"] - b_s)

        if _are_times(b_e):
            far += abs(max(y["EndTime"] for y in lent) - b_e)

        return len(lent), far

    def pair(self) -> None:
        """Each base line with the lead donor's line of the same words, near in time."""
        if not self.own:
            return

        found = _pair(self.base, self.own) or {}
        self.mate = _timely(dict(found), self.base, self.own)
        self.late = {i: j for i, j in found.items() if i not in self.mate}

        if len(self.mate) < len(self.base):
            self.cut_anew()

    def cut_anew(self) -> None:
        """Lines still without words, given the lead donor's cut where the base breaks."""
        recut = _on_clock(self.base, self.own, self.mate, _restream(self.base, self.own))

        if recut is None:
            return

        mate, extra = dict(self.mate), []

        for i, got in enumerate(recut):
            if got and not self.lent(mate, self.own, i):
                mate[i] = len(self.own) + len(extra)

                extra.append(got)

        if extra:
            self.mate, self.lines = _one_owner(mate, self.own + extra, recut, self.timed)

    def borrow(self) -> None:
        """Lines the lead donor misses or misplaces, from the spare donor where it is steady."""
        if not self.spare:
            return

        holes = [i for i in range(len(self.base)) if not self.lent(self.mate, self.lines, i)]
        astray = _astray(self.base, self.lines, self.mate, self.apart)

        if not holes and not astray:
            return

        theirs, their_mate = self.pair_spare()
        drift = _drift(self.base, theirs, their_mate)
        mate, extra = dict(self.mate), []

        for i in holes + sorted(astray):
            if not self.lent(their_mate, theirs, i):
                continue

            got = theirs[their_mate[i]]

            if i in astray:
                guessed = _guessed(_unaside(SL.line_text(self.base[i]), self.apart),
                                   got.get("Lead"))

                if not _steadier(astray[i], (drift.get(i), guessed)):
                    continue

                self.spoken.add(id(self.lines[mate[i]]))
            elif abs(drift.get(i) or 0.0) > BLEND_STEADY:
                self.rhythm.add(i)

            mate[i] = len(self.lines) + len(extra)

            extra.append(got)
            self.borrowed.add(i)

        self.lines, self.mate = self.lines + extra, mate

    def pair_spare(self) -> tuple[list, dict]:
        """The spare donor's lines, those cut anew behind them, and which base line has which."""
        lines = list(self.spare)
        mate = dict(_timely(_pair(self.base, lines), self.base, lines) or {})

        if len(mate) < len(self.base):
            recut = _on_clock(self.base, lines, mate, _restream(self.base, lines))

            for i, got in enumerate(recut or []):
                if got and i not in mate:
                    mate[i] = len(lines)

                    lines.append(got)

        return lines, mate

    # -- one line ----------------------------------------------------------

    def donor(self, i: int) -> dict | None:
        """The donor line base line `i` is paired with."""
        return self.lines[self.mate[i]] if i in self.mate else None

    def credit(self, i: int) -> None:
        """Whoever lent base line `i` something, noted for the blend's name."""
        self.used.add("spare" if i in self.borrowed else "lead")

    def line(self, i: int, pool: list) -> dict:
        """Base line `i` with what the donors have for it; `pool` is _aside_pool's."""
        it, q = self.base[i], self.donor(i)
        new = {k: v for k, v in it.items()
               if k not in ("StartTime", "EndTime", "Lead", "Background")}
        new["Text"] = SL.line_text(it)

        b_s, b_e = SL.line_start(it), _line_end(it)
        q_s = SL.line_start(q) if q else None

        if not _are_times(b_s) and not _are_times(q_s):
            return new

        start = self.start_of(i, b_s, q_s)
        moved = start - q_s if _are_times(q_s) else 0.0
        asides = self.asides(new, q, start, b_e, pool)
        syls, theirs = self.words(i, new["Text"], start, moved)
        end, syls = self.end_of(i, start, syls)
        b_nxt = _next_start(self.base, i)

        new["StartTime"], new["EndTime"] = start, end
        self.over[i] = max(0.0, b_e - b_nxt) if _are_times(b_e, b_nxt) else 0.0
        # Only a measured offset where the donor's words placed this line; otherwise it
        # slid strays 5.4s on LUV U NEED U's intro.
        self.slid[i] = moved if theirs else 0.0

        if syls:
            new["Lead"] = {"StartTime": start, "EndTime": end, "Syllables": syls}

        bg = [g for g in (it.get("Background") or []) if isinstance(g, dict)]

        if bg and _are_times(b_s):
            bg = [_slide(g, start - b_s) for g in bg]

        # The asides are the donor's, on the donor's clock, and move with its words, not
        # with the base's line. Slid by the base's they landed a quarter second late on
        # "All We Needed"'s "(cold light)".
        bg += [_slide(g, moved) for g in asides]

        if bg:
            new["Background"] = bg

        return new

    def start_of(self, i: int, b_s, q_s) -> float:
        """Where base line `i` starts: with the donor's words where it has them, else where
        the two agree."""
        start = _agree({who: at for who, at in (("base", b_s), ("lead", q_s)) if _are_times(at)})

        if i in self.rhythm:
            start = b_s if _are_times(b_s) else start
        elif _are_times(q_s) and _relay(SL.line_text(self.base[i]), _lead_syls(self.donor(i))):
            start = q_s

        if _are_times(q_s) and (not _are_times(b_s) or abs(b_s - start) >= BLEND_LENT):
            self.credit(i)

        return start

    def asides(self, new: dict, q: dict | None, start: float, end, pool: list) -> list:
        """The ad-libs written inside the line, taken out of its Text with a donor's timing."""
        out = _peel_bracket(new, pool, start, end, self.spoken)
        got = _peel_aside(new, q, self.lines, start, end) if q is not None else None

        if got is not None:
            aside, lifted = got

            out.append(aside)
            self.spoken.add(id(self.lines[lifted]))

        return out

    def words(self, i: int, text: str, start: float, moved: float) -> tuple[list, bool]:
        """Line `i`'s syllables from `start`, and whether they are its paired donor line's
        (`moved` from there); else the base's own, else a refused pair's."""
        it, q = self.base[i], self.donor(i)
        syls = _relay(text, _lead_syls(q), _alike(q))

        if syls:
            syls = [_slide(y, moved) for y in syls]

            if i in self.rhythm and not _fits(syls, start, _next_start(self.base, i)):
                return [], False

            self.credit(i)
            return syls, True

        b_s, own = SL.line_start(it), _lead_syls(it)

        if own and _are_times(b_s):
            return [_slide(y, start - b_s) for y in own], False

        return self.late_words(i, text, start), False

    def late_words(self, i: int, text: str, start: float) -> list:
        """The words of the pair refused for its time, moved to `start` if they fit there."""
        if i not in self.late:
            return []

        late = self.own[self.late[i]]
        syls, at = _relay(text, _lead_syls(late)), SL.line_start(late)

        if not syls or not _are_times(at):
            return []

        syls = [_slide(y, start - at) for y in syls]

        if not _fits(syls, start, _next_start(self.base, i)):
            return []

        self.spoken.add(id(late))
        self.used.add("lead")
        return syls

    def end_of(self, i: int, start: float, syls: list) -> tuple[float, list]:
        """Where line `i` ends, and its syllables, the last ended to match."""
        it, q = self.base[i], self.donor(i)
        b_s, b_e, b_nxt = SL.line_start(it), _line_end(it), _next_start(self.base, i)
        q_s, q_e = (SL.line_start(q), _line_end(q)) if q else (None, None)
        own = b_e + (start - b_s) if _are_times(b_e, b_s) else None
        theirs = q_e + (start - q_s) if _are_times(q_e, q_s) else None

        # A donor that only ended the line sooner (the soonest end wins) is not credited
        # for it; one whose end is the only end there is, is.
        if theirs is not None and own is None:
            self.credit(i)

        end = _last_end([own, theirs])

        if syls:
            end = max(end, syls[-1]["EndTime"]) if end is not None else syls[-1]["EndTime"]

        if end is None or end <= start:
            end = syls[-1]["EndTime"] if syls else start + 4.0

        end = max(end, start + 0.05)

        if own is None or not _are_times(b_nxt):
            return end, syls

        if (b_nxt - b_e >= BLEND_TAIL and end - own > BLEND_HOLD
                and (not syls or own >= _soonest_end(syls, start))):
            # The base leaves a gap here that the donor's last word is held through.
            end = max(own, start + 0.05)

            if syls and syls[-1]["EndTime"] > end:
                syls = _ended(syls, end)
        elif b_e > b_nxt + BLEND_HOLD and own > end + BLEND_HOLD:
            # The base sings this line on over the next one.
            end = own

            if syls:
                syls = _ended(syls, max(syls[-1]["EndTime"], end))

        return end, syls

    # -- all of them -------------------------------------------------------

    def all_lines(self) -> list[dict]:
        """Every base line blended, in step, with the donors' leftovers laid on them."""
        self.spoken |= {id(self.lines[j]) for j in self.mate.values() if 0 <= j < len(self.lines)}

        pool = _aside_pool(self.own + self.spare)
        out = [self.line(i, pool) for i in range(len(self.base))]

        _in_step(out, [(SL.line_start(it), _line_end(it)) for it in self.base])
        self.end_before_next(out)

        donors = [lines for lines in (self.own, self.spare) if lines]

        for lines in donors:
            _place_dark(out, lines, self.spoken)

        for lines in donors:
            _lift_strays(out, lines, self.spoken, self.slid)

        return out

    def end_before_next(self, out: list) -> None:
        """Lines that run into the next cut short of it, but for what the base itself overlaps."""
        for i in range(len(out) - 1):
            line = out[i]
            at, nxt, done = SL.line_start(line), SL.line_start(out[i + 1]), _line_end(line)

            if not _are_times(at, nxt, done):
                continue

            room = nxt + self.over.get(i, 0.0)

            if nxt <= at or done <= room:
                continue

            keep = max(room, at + 0.05)
            syls = _lead_syls(line)

            if syls:
                keep = max(keep, syls[-1]["StartTime"] + 0.05)

                if syls[-1]["EndTime"] > keep:
                    line["Lead"] = {**line["Lead"], "EndTime": keep, "Syllables": _ended(syls, keep)}

            line["EndTime"] = keep


def _next_start(lines: list, i: int) -> float | None:
    """Where the line after `i` starts, or None."""
    return SL.line_start(lines[i + 1]) if i + 1 < len(lines) else None


def _ended(syls: list, end: float) -> list:
    """The syllables with the last one ending at `end`."""
    return syls[:-1] + [{**syls[-1], "EndTime": end}]


def _soonest_end(syls: list, start: float) -> float:
    """The soonest a line may end without cutting off any word but the last, or all of that."""
    sung = max([y["EndTime"] for y in syls[:-1]] or [start])

    return max(sung, syls[-1]["StartTime"] + 0.05)


def _aside_pool(lines: list) -> list[tuple]:
    """(line or backing group, start, end, letters, syllables) of everything the donors time:
    where _peel_bracket looks for an ad-lib."""
    pool = []

    for item in lines:
        for part in [item] + [g for g in (item.get("Background") or []) if isinstance(g, dict)]:
            syls = _syls_of(part)
            at, done = _group_span(part, syls)

            if syls and _are_times(at):
                pool.append((part, at, done, _key(SL.line_text({"Lead": part})), syls))

    return pool


def _blend(base: dict, words: str, qq: dict | None, ne: None,
           origin: str = "spicy", whose: str = "QQ Music",
           spare: dict | None = None, spare_name: str = "") -> dict | None:
    """The base's lines with the word timing of `qq` (whoever `whose` names), and of `spare`
    where that has none (testable on fixed inputs). `ne` is not read: callers pass None."""
    base, qq, spare = (_stamped(d) for d in (base, qq, spare))
    bit = _items(SL.payload(base))

    if not bit:
        return None

    weave = _Weave(bit, qq, spare)

    weave.pair()

    steady = _wander(bit, weave.lines, weave.mate)

    weave.borrow()

    doc = _typed(SL.payload(base), weave.all_lines())

    if not writers_of(doc):
        writers = writers_of(SL.payload(qq or {}))

        if writers:
            doc["SongWriters"] = writers

    doc = unlump(doc)

    if steady is not None and weave.used:
        doc["_steady"] = round(steady, 4)

    donors = [name for name, who in ((whose, "lead"), (spare_name, "spare"))
              if who in weave.used and name]

    if donors:
        doc["_via"] = " + ".join([words] + donors)

        if quality(SL.payload(base)) != "syllable":
            doc["_lifted"] = True
    else:
        doc["_alone"] = origin

        if origin == "apple":
            doc["_via"] = "apple"
        else:
            doc.pop("_via", None)

    return doc


def _typed(base: dict, lines: list) -> dict:
    """The base document with these lines for its own, named by how they are timed."""
    worded = sum(1 for it in lines if _lead_syls(it))
    typed = ("Syllable" if worded >= WORDED_SHARE * len(lines) else
             "Line" if any("StartTime" in it for it in lines) else "Static")
    doc = {k: v for k, v in base.items() if k not in ("Type", "Content", "Lines", "_via")}
    doc["Type"] = typed
    doc["Lines" if typed == "Static" else "Content"] = lines

    return doc


class _Graft:
    """A line-timed document's lines (`base`) being given a donor's words and their timing.

    `take` is what each has so far, base line -> (start, end, syllables)."""

    def __init__(self, base: list, donor: list, mate: dict) -> None:
        self.base, self.donor, self.mate = base, donor, mate
        self.take: dict[int, tuple] = {}
        self.held: list[tuple] = []        # the stretches of the donor already given to a line

    def give(self, i: int, start, end, syls: list) -> None:
        """Base line `i` gets these syllables."""
        self.take[i] = (start, end, syls)

        self.held.append((syls[0]["StartTime"], syls[-1]["EndTime"]))

    def from_pairs(self) -> None:
        """The words of the donor line each base line is paired with."""
        for i, it in enumerate(self.base):
            d = self.donor[self.mate[i]] if i in self.mate else None
            syls = _relay(SL.line_text(it), _lead_syls(d))

            if syls:
                start, end = d.get("StartTime"), d.get("EndTime")

                self.give(i, start if _are_times(start) else syls[0]["StartTime"],
                          end if _are_times(end) else syls[-1]["EndTime"], syls)

    def from_runs(self, a: list, b: list) -> None:
        """Lines the two cut differently (_regroup); `a` and `b` are their letters."""
        for i, got in _regroup(a, b, self.base, self.donor, self.mate).items():
            if i not in self.take:
                self.give(i, *got)

    def from_stream(self) -> None:
        """Lines still bare: the donor's stream cut at our breaks, as the blends do
        (Hurricane's "And when you shoot", and two lines split at another word)."""
        if len(self.take) >= len(self.base):
            return

        recut = _on_clock(self.base, self.donor, self.mate,
                          _restream(self.base, self.donor) or [None] * len(self.base))

        for i, got in enumerate(recut or []):
            if i in self.take or not got:
                continue

            free = [y for y in got["Lead"]["Syllables"]
                    if not any(s <= y["StartTime"] < e - 0.05 for s, e in self.held)]
            syls = _relay(SL.line_text(self.base[i]), free, RECUT_LIKE) if free else None

            if syls and self.sits(i, syls, free):
                self.give(i, got["StartTime"], got["EndTime"], syls)

    def from_echoes(self) -> None:
        """An echo written as a line of its own, where the donor files it as a backing
        group: "(All I want)" on Conro's All I Want."""
        clock = self.clock()
        groups = [g["Syllables"] for it in self.donor for g in (it.get("Background") or [])
                  if isinstance(g, dict) and g.get("Syllables")]

        if not clock:
            return

        for i, it in enumerate(self.base):
            b_s, text = SL.line_start(it), SL.line_text(it) or ""

            if i in self.take or not _are_times(b_s) or not BRACKETED.fullmatch(text):
                continue

            want = _between(clock, b_s)

            for group in groups:
                if not group[0]["StartTime"] - BLEND_JUMP <= want <= group[-1]["EndTime"]:
                    continue

                syls = _relay(text, group)

                if syls and self.sits(i, syls, group):
                    self.give(i, syls[0]["StartTime"], syls[-1]["EndTime"], syls)
                    break

    def sits(self, i: int, syls: list, lent: list) -> bool:
        """Whether these syllables, cut from the donor's `lent`, may be base line `i`'s: on
        the donor's own onsets, the right length, and over nothing already given."""
        first, last = syls[0]["StartTime"], syls[-1]["EndTime"]

        return (_on_onsets(syls, lent)
                and _fits(syls, SL.line_start(self.base[i]), _next_start(self.base, i))
                and not any(min(e, last) - max(s, first) > 0.05 for s, e in self.held))

    def clock(self) -> list[tuple]:
        """(where the base starts a line, where the donor does) for the lines given words."""
        rows = [(SL.line_start(self.base[i]), start) for i, (start, _e, _y) in self.take.items()]

        return sorted((s, d) for s, d in rows if _are_times(s, d))

    def lines(self) -> list[dict]:
        """Every base line on the donor's clock, with the words it was given."""
        clock = self.clock()
        out = []

        for i, it in enumerate(self.base):
            new, by = self.worded(i) if i in self.take else self.moved(i, clock)

            if isinstance(new.get("Background"), list):
                new["Background"] = [_slide(g, by) for g in new["Background"]
                                     if isinstance(g, dict)]

            out.append(new)

        return out

    def worded(self, i: int) -> tuple[dict, float]:
        """Base line `i` with the words it was given, and how far that moved it."""
        new, (start, end, syls) = dict(self.base[i]), self.take[i]
        b_s, b_e, b_nxt = SL.line_start(new), _line_end(new), _next_start(self.base, i)
        shift = start - b_s if _are_times(b_s, start) else 0.0

        # The base leaves a gap here that the donor's last word is held through.
        if (_are_times(new.get("EndTime"), b_e, b_nxt, end) and b_nxt - b_e >= BLEND_TAIL
                and end - (b_e + shift) > BLEND_HOLD
                and b_e + shift >= _soonest_end(syls, syls[0]["StartTime"])):
            end = b_e + shift

            if syls[-1]["EndTime"] > end:
                syls = _ended(syls, end)

        by = None

        for attr, val in (("StartTime", start), ("EndTime", end)):
            if not _are_times(val):
                continue

            if by is None and _are_times(new.get(attr)):
                by = val - new[attr]

            new[attr] = val

        new["Lead"] = {"Syllables": syls,
                       "StartTime": syls[0]["StartTime"],
                       "EndTime": syls[-1]["EndTime"]}

        return new, by or 0.0

    def moved(self, i: int, clock: list) -> tuple[dict, float]:
        """Base line `i` without words, moved to where the donor has it, and how far."""
        here = SL.line_start(self.base[i])
        there = SL.line_start(self.donor[self.mate[i]]) if i in self.mate else None

        if not _are_times(here):
            by = 0.0
        else:
            by = (there if _are_times(there) else _between(clock, here)) - here

        return _slide({k: v for k, v in self.base[i].items() if k != "Lead"}, by), by


def _on_onsets(syls: list, lent: list) -> bool:
    """Whether a relay kept to the donor's own onsets: the first two words on them, and
    under a quarter of the words cut out of another's."""
    at = {round(y["StartTime"], 3) for y in lent}
    new = [round(y["StartTime"], 3) not in at for y in syls]

    return not any(new[:2]) and sum(new) < len(new) / 4


def graft_syllables(base, donor) -> dict | None:
    """Lend a word-timed document's timings to a line-timed one's lines; the
    whole result goes on the donor's clock."""
    bdoc, ddoc = SL.payload(base or {}), SL.payload(donor or {})

    if quality(bdoc) != "line" or quality(ddoc) != "syllable":
        return None

    bit, dit = _items(bdoc), _items(ddoc)

    if not bit or not dit:
        return None

    a = [_key(SL.line_text(i)) for i in bit]
    b = [_key(SL.line_text(i)) for i in dit]
    mate = _same_lines(a, b)

    if not (_shared(a, b, mate, floor=0.6) or _coherent(mate, bit, dit)):
        return None

    mate.update(_near_pairs(a, b, mate))

    mate = _timely(mate, bit, dit)

    mate.update(_retime(a, b, bit, dit, mate))

    graft = _Graft(bit, dit, mate)

    graft.from_pairs()
    graft.from_runs(a, b)
    graft.from_stream()
    graft.from_echoes()

    if not graft.take:
        return None

    doc = {k: v for k, v in bdoc.items() if k not in ("Type", "Content", "Lines")}
    doc["Type"] = "Syllable"
    doc["Content"] = graft.lines()
    doc["_timing"] = "netease"
    doc["_lifted"] = True

    return doc
