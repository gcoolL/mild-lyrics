"""The walk: every source asked in order of rank, and the best answer picked.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

from __future__ import annotations

import threading

import lyric_doc as SL
from . import ranking
from .amll import from_amll
from .apple import from_apple, from_lrcred_model
from .apple_catalogue import apple_writers
from .asking import _asks, _fan, _latched, _parallel, _under, _WALK, _walking
from .blends import (
    from_blend, from_kublend, from_kutriblend, from_kwblend, from_kwtriblend, from_neblend,
    from_triblend,
)
from .contributors import Roster, writers_of
from .furniture import _no_credit_head
from .genius import from_genius
from .judging import _gapped, _items, _said, _shorter, other_song, quality, RANK
from .kugou import from_kugou
from .kuwo import from_kuwo
from .lrclib import from_lrclib
from .names import instrumental_cut
from .netease import from_netease
from .origin import _cjk_made, made_as
from .qq import from_qq
from .ranking import (
    ALL_BASES, BASE_FROM, bases_key, BLEND_OF, BLENDS, sync_off, sync_place, syncs_key,
)
from .spicy import from_spicy
from .store import _cached, _settled, _store
from .unison import from_unison

BLEND_PICK = 0.015
# The margin grows with the clocks being compared: 0.02 apart at 0.14 is noise.
BLEND_PICK_SHARE = 0.2


def _reference(docs: dict, local):
    """The lines a CJK maker's answer is checked against: Spicy's, else a base's."""
    if _items(SL.payload(local or {})):
        return local

    return next((docs[n] for n in BASE_FROM
                 if isinstance(docs.get(n), dict) and _items(SL.payload(docs[n]))), None)


PROVIDERS = [("spicy", from_spicy), ("amll", from_amll), ("blend", from_blend),
             ("kublend", from_kublend), ("neblend", from_neblend),
             ("triblend", from_triblend), ("kutriblend", from_kutriblend),
             ("kwblend", from_kwblend), ("kwtriblend", from_kwtriblend),
             ("bini", from_apple), ("unison", from_unison),
             ("lrcmodel", from_lrcred_model),
             ("qq", from_qq), ("kugou", from_kugou), ("kuwo", from_kuwo),
             ("netease", from_netease),
             ("lrclib", from_lrclib),
             ("genius", from_genius)]


ROUND_HOLD = 2.0


def _outdone(name: str, names: list, ahead, got: dict, local) -> bool:
    """Whether a source ranked in front of a blend's donors (Spicy by `local`)
    has the song word-timed already, so the blend is not built."""
    uses = [u for u in BLENDS.get(name, ()) if u != BLEND_OF]

    if not uses:
        return False

    at = min([names.index(u) for u in uses if u in names] or [len(names)])
    front = [got.get(n) for n in names[:at]]

    if not any(u in (ahead or ()) for u in uses) and name not in (ahead or ()):
        front.append(local)

    return any(RANK.get(quality(d), 0) >= RANK["syllable"] for d in front if d)


def _beaten_to_it(name: str, above: dict, ahead, bar: int) -> bool:
    """Whether something ranked above this costly door has come back word-timed
    (Spicy read off `bar`, unless `ahead` ranks this above it)."""
    best = max([RANK.get(quality(d), 0) for d in above.values() if d] or [0])

    if name not in (ahead or ()):
        best = max(best, bar)

    return best >= RANK["syllable"]


def _answered_already(above: dict, bar: int) -> bool:
    """Whether an untimed source (Genius) still has anything to answer for: any
    answer from the round before, or a `bar` above static, settles it."""
    if any(RANK.get(quality(d), 0) >= RANK["static"] for d in above.values() if d):
        return True

    return bar >= RANK["line"]


def _gather(known: dict, names: list, tid: str, meta: dict, local=None,
            each=None, ahead=(), bar: int = 0, rule=None) -> dict:
    """Every named provider at once, the blends and Genius in a second round
    fed the first's answers; the second round reads after ROUND_HOLD (Genius
    waits all)."""
    later = [n for n in names if getattr(known[n], "wants_above", False)]
    first = [n for n in names if n not in later]
    jobs = {n: (lambda fn=known[n], n=n:
                _asks(n, lambda: fn(tid, meta, local=local), tid))
            for n in first}

    if not later:
        return _parallel(jobs, each)

    fan = _fan(jobs, each)

    def second(who: list, got: dict) -> dict:
        """The ones of `who` still worth asking given `got`, with refused
        documents counted as absent."""
        if rule:
            got = {k: v for k, v in got.items() if not rule.blocks(v)}

        out = {}

        for n in who:
            if _outdone(n, names, ahead, got, local):
                continue

            above = {k: got[k] for k in names[:names.index(n)] if got.get(k)}

            if getattr(known[n], "untimed", False) and _answered_already(above, bar):
                continue

            if getattr(known[n], "costly", False) and _beaten_to_it(
                    n, above, ahead, bar):
                continue

            out[n] = (lambda fn=known[n], above=above, n=n:
                      _asks(n, lambda: fn(tid, meta, local=local, above=above),
                            tid))

        return out

    timed = [n for n in later if not getattr(known[n], "untimed", False)]
    untimed = [n for n in later if n not in timed]
    early = fan.so_far(ROUND_HOLD) if _walking() else {}
    now = second(timed, early) if timed and _walking() else {}
    blends = _fan(now, each) if now else None
    got = fan.all()

    if untimed and _walking():
        got.update(_parallel(second(untimed, got), each))

    if blends is not None:
        got.update(blends.all())

    return got


def fallback(tid: str, meta: dict, have: str, enabled=None, force: bool = False,
             order=None, ahead=(), local=None, report=None, alive=None,
             note=None, people=None):
    """Best document the chain can offer, or None to keep what we have: beats
    `have` on quality (rank breaks ties, `ahead` first). `alive`, `order`,
    `people`, `note`."""
    faults: dict = {}

    try:
        return _under(_latched(alive if alive is not None
                               else getattr(_WALK, "alive", None)),
                      lambda: _walk(tid, meta, have, enabled, force, order,
                                    ahead, local, report, people),
                      faults, "", people)
    finally:
        if note is not None and faults:
            try:
                note(sorted(faults.items()))
            except Exception:                            # noqa: BLE001
                pass


_ASK = object()        # a stored walk that does not settle this one


class _Choice:
    """What one walk chooses by: the answer in hand (`local`), and which others beat it."""

    def __init__(self, tid: str, meta: dict, have: str, enabled, order, ahead,
                 local, report, people) -> None:
        self.tid, self.meta = tid, meta
        self.enabled, self.order, self.ahead = enabled, order, ahead
        self.report = report
        self.rule = people if people is not None else Roster()
        self.known = dict(PROVIDERS)

        self.local = None if local is not None and self.rule.blocks(local) else local
        self.lead = ""                       # who `local` is from, where this walk asked for it
        self.bar = RANK.get(have, 0)         # how well `local` is timed
        self.names: list = []                # the providers to ask, best first

        self.lock = threading.Lock()
        self.told: tuple | None = None       # how good the best answer handed over so far is

    def tell(self, doc, name: str) -> None:
        """One answer, handed over the moment it is in hand. Never breaks the walk: the
        callback draws, and drawing is not this one's business to be right about."""
        if self.report is None or not isinstance(doc, dict) or not _walking():
            return

        try:
            self.report({**doc, "_source": name}, name)
        except Exception:                                # noqa: BLE001
            pass

    def ask_lead(self) -> None:
        """The leading provider (Spicy) asked first, where the caller had nothing: its answer
        is then the one in hand, and ranks where `order` has it."""
        for name in [n for n, fn in PROVIDERS if getattr(fn, "leads", False)]:
            if self.enabled is not None and name not in self.enabled:
                continue

            got = _asks(name, lambda: self.known[name](self.tid, self.meta), self.tid)

            if not isinstance(got, dict) or self.rule.blocks(got) or sync_off(name, got):
                continue

            self.local, self.lead = got, name
            self.bar = max(self.bar, RANK.get(quality(got), 0))

            self.tell(got, name)

            if not self.ahead and self.order and name in self.order:
                self.ahead = [n for n in self.order[:self.order.index(name)] if n in self.known]

            return

    def nothing(self):
        """Nothing beat what is in hand. Where the lead round is what put it there, that
        document IS the answer rather than None -- None means "keep what you already had",
        and a caller that handed nothing in has nothing to keep."""
        return (self.local, self.lead) if self.lead and self.local else None

    def who_to_ask(self) -> list:
        """The providers that could still beat what is in hand, in the walk's order."""
        hunt = []

        if self.rule.pick and not self.rule.likes(self.local):
            hunt = [n for n, fn in PROVIDERS if getattr(fn, "credits_people", False)]

        walk = [n for n in (self.order or self.known) if n in self.known]

        walk += [n for n in self.known if n not in walk]

        names = [n for n in walk if (self.enabled is None or n in self.enabled)
                 and not getattr(self.known[n], "leads", False)]

        if self.bar >= RANK["syllable"]:
            names = [n for n in names if n in self.ahead or n in hunt]

        return names

    def beats(self, name: str, doc, rank: int) -> bool:
        """Whether this answer beats what the caller holds: on rank, or on a
        tie by a source ranked above it or a preferred maker."""
        if rank <= 0 or rank < self.bar:
            return False

        return rank > self.bar or name in self.ahead or self.rule.likes(doc)

    def takes(self, name: str, doc, rank: int) -> bool:
        """Whether this answer may be the walk's: it beats what is in hand, and neither its
        maker, its sync nor the blend it turned out to be is switched off."""
        return (self.beats(name, doc, rank) and not self.rule.blocks(doc)
                and not sync_off(name, doc)
                and (self.enabled is None or made_as(name, doc) in self.enabled))

    def settled(self):
        """The answer of a stored walk over the same providers, or _ASK."""
        rec = _cached(self.tid)

        if rec is None or not self.same_terms(rec):
            return _ASK

        doc, was = rec.get("doc"), rec.get("source") or ""
        asked = list(rec.get("names") or [])
        fits = self.bar >= int(rec.get("bar") or 0)

        if doc and asked == self.names:
            if self.beats(was, doc, RANK.get(quality(doc), 0)):
                self.tell(doc, was)
                return doc, was or "?"

            return self.nothing() if fits else _ASK

        if not doc and set(self.names) <= set(asked) and fits:
            return self.nothing()

        return _ASK

    def same_terms(self, rec: dict) -> bool:
        """Whether a stored walk was made under the settings of now, and still stands."""
        return (str(rec.get("people") or "") == self.rule.key()
                and str(rec.get("bases", ALL_BASES)) == bases_key()
                and str(rec.get("syncs") or "") == syncs_key()
                and _settled(rec, self.names)
                and not _wrong_song(str(rec.get("source") or ""), rec.get("doc"),
                                    self.local, native=True))

    def landed(self, name: str, doc) -> None:
        """The best answer so far, handed over as it lands and overtaken only
        on the final pick's own rules (timing first, then order)."""
        if not isinstance(doc, dict) or not _walking():
            return

        rank = RANK.get(quality(doc), 0)

        if not self.takes(name, doc, rank) or _wrong_song(name, doc, self.local, native=True):
            return

        at = sync_place(name, rank, self.names.index(name))
        good = (rank, self.rule.likes(doc), -at)

        with self.lock:
            if self.told is not None and good <= self.told:
                return

            self.told = good

        self.tell(doc, name)

    def best(self, docs: dict) -> tuple | None:
        """(document, provider, rank) of the answer to take from these, or None."""
        tied = []

        for name in self.names:
            doc = docs.get(name)
            rank = RANK.get(quality(doc), 0) if doc else 0

            if not doc or not self.takes(name, doc, rank):
                continue

            if not tied or rank > tied[0][2]:
                tied = [(doc, name, rank)]
            elif rank == tied[0][2]:
                tied.append((doc, name, rank))

        if ranking.SYNC_ORDER:
            tied.sort(key=lambda row: sync_place(row[1], row[2], self.names.index(row[1])))

        liked = [row for row in tied if self.rule.likes(row[0])]

        return _fullest(_steadiest(liked or tied))


def _wrong_song(name: str, doc, ref, native: bool) -> bool:
    """Whether a CJK maker answered with some other song's words than `ref`'s."""
    return _cjk_made(name, doc) and other_song(doc, ref, native=native)


def _walk(tid: str, meta: dict, have: str, enabled, force: bool,
          order, ahead, local, report, people=None):
    """The walk itself, with the caller's cancel token already installed."""
    meta = meta or {}

    if instrumental_cut(str(meta.get("title") or "")):
        return None

    choice = _Choice(tid, meta, have, enabled, order, ahead, local, report, people)

    if choice.local is None:
        choice.ask_lead()

    names = choice.names = choice.who_to_ask()

    if not names:
        return choice.nothing()

    kept = _ASK if force else choice.settled()

    if kept is not _ASK:
        return kept

    docs = _gather(choice.known, names, tid, meta, choice.local,
                   choice.landed if report is not None else None,
                   choice.ahead, choice.bar, choice.rule)
    ref = _reference(docs, choice.local)
    docs = {n: d for n, d in docs.items()
            if not _wrong_song(n, d, ref, native=ref is choice.local)}
    best = choice.best(docs)

    if not _walking():
        return None

    doc, source = best[:2] if best else (None, "")

    if best:
        doc = _credited(doc, docs, names, choice.ahead, choice.local, meta)

    faults = getattr(_WALK, "faults", None) or {}
    # What each source had (for the Song page's Sources): its sync, or why nothing.
    kinds = {n: (quality(docs[n]) if docs.get(n) else ("failed" if n in faults else "none"))
             for n in names}

    _store(tid, doc, source, names, choice.bar,
           choice.rule.key(), [n for n in names if n in faults], kinds)

    return (doc, source) if best else choice.nothing()


def _steadiest(tied: list):
    """The tied answers with a meaningfully steadier blend moved forward within
    its run of blends (see BLEND_PICK)."""
    out, k = list(tied), 0

    while k < len(out):
        end = k

        while end < len(out) and out[end][1] in BLENDS:
            end += 1

        if end == k:
            k += 1
            continue

        out[k:end] = _steadier_first(out[k:end])
        k = end

    return out


def _steadier_first(run: list) -> list:
    """One run of blends with the steadiest moved to its front, where it
    beats the first measured one by BLEND_PICK or BLEND_PICK_SHARE of it."""
    marks = [(k, SL.payload(c[0]).get("_steady")) for k, c in enumerate(run)]
    marks = [(k, v) for k, v in marks if isinstance(v, (int, float))]

    if len(marks) < 2:
        return run

    at, best = min(marks, key=lambda kv: kv[1])
    first = marks[0][1]

    if first - best <= max(BLEND_PICK, BLEND_PICK_SHARE * first):
        return run

    out = list(run)

    out.insert(0, out.pop(at))
    return out


def _fullest(tied: list):
    """Of the answers ranked equal, the first that is not missing a section
    against the fullest one (order then decides, not length)."""
    if len(tied) < 2:
        return tied[0] if tied else None

    full = max(tied, key=lambda c: len(_said(c[0])))

    return next((c for c in tied if c is full or not (
        _shorter(c[0], full[0]) and _gapped(c[0], full[0]))), full)


def _credited(doc: dict, docs: dict, names: list, ahead, local, meta=None) -> dict:
    """The winning document credited to the songwriters the top-ranked source
    names, Apple's catalogue credit as the last resort. Nothing written is
    replaced."""
    ranked = ([(n, docs.get(n)) for n in names if n in (ahead or ())]
              + [("spicy", local)]
              + [(n, docs.get(n)) for n in names if n not in (ahead or ())])
    wrote = []

    for _name, d in ranked:
        wrote = writers_of(SL.payload(d or {}))

        if wrote:
            break

    if not wrote and meta and not writers_of(doc):
        wrote = apple_writers(meta)

    doc = _no_credit_head(doc, wrote)

    if wrote and wrote != writers_of(doc):
        doc = {**doc, "SongWriters": wrote}

    return doc
