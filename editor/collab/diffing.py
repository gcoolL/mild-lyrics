"""Two versions of a document compared, merged and laid over each other."""

from __future__ import annotations

import hashlib
import json

from .. import model as M
from .limits import WORD_KEY
from .wire import doc_out, line_in, line_out, merge_part, meta_out, only_part, parts_in, parts_out


def diff(old: M.Doc, new: M.Doc) -> list[dict]:
    """What turns `old` into `new`, as operations."""
    ops = []
    before = {ln.uid: ln for ln in old.lines}
    now = {ln.uid for ln in new.lines}

    for ln in new.lines:
        was = before.get(ln.uid)

        if was is None or was != ln:
            ops.append({"o": "set", "u": ln.uid, "l": line_out(ln)})

    for uid in before:
        if uid not in now:
            ops.append({"o": "del", "u": uid})

    order = [ln.uid for ln in new.lines]

    if order != [ln.uid for ln in old.lines]:
        ops.append({"o": "order", "u": order})

    if meta_out(new.meta) != meta_out(old.meta):
        ops.append({"o": "meta", "m": meta_out(new.meta)})

    if list(new.parts) != list(old.parts):
        ops.append({"o": "parts", "p": parts_out(new.parts)})

    return ops


def adopt(shared: M.Doc, doc: M.Doc) -> None:
    """Give a rebuilt line its old uid back when it is word for word and time
    for time the line it replaced, so it does not read as deleted and
    remade."""
    have = {ln.uid for ln in doc.lines}
    gone: dict[str, list[str]] = {}

    for ln in shared.lines:
        if ln.uid not in have:
            gone.setdefault(_key(ln), []).append(ln.uid)

    if not gone:
        return

    known = {ln.uid for ln in shared.lines}

    for ln in doc.lines:
        if ln.uid not in known:
            got = gone.get(_key(ln))

            if got:
                ln.uid = got.pop(0)


def _key(ln: M.Line) -> str:
    return json.dumps(line_out(ln), sort_keys=True)


def _shape(ln: M.Line):
    """What has to be the same for two versions of a line to be merged word
    by word: its voices, their syllable counts, where the words break."""
    return (ln.agent, len(ln.bg),
            tuple((len(g.syls), tuple(s.part for s in g.syls), g.lead_in)
                  for g in ln.groups()))


def changed_words(old: M.Line, new: M.Line):
    """{(voice, word)} that differ between two versions of a line, or None
    when the line itself was reshaped -- words split, joined, added."""
    if _shape(old) != _shape(new):
        return None

    out = set()

    for v, (a, b) in enumerate(zip(old.groups(), new.groups())):
        if a.roman != b.roman:
            out.update((v, w) for w in range(len(b.words())))
            continue

        for w, run in enumerate(b.words()):
            if any(a.syls[k] != b.syls[k] for k in run):
                out.add((v, w))

    if (old.start, old.end) != (new.start, new.end) and not out:
        # Only the line's own frame moved: it belongs to no one word.
        out.add((0, 0))

    return out


def merge_line(base: M.Line, theirs: M.Line, now: M.Line) -> M.Line | None:
    """`now` with the words `theirs` changed from `base` taken from theirs.
    None when the three are not the same shape, or both sides changed the
    same word -- then it is refused, never guessed at."""
    mine = changed_words(base, theirs)
    other = changed_words(base, now)

    if mine is None or other is None:
        return None

    for v, w in mine & other:           # both changed it: fine if to the same
        a, b = theirs.groups()[v], now.groups()[v]

        if a.roman != b.roman or any(a.syls[k] != b.syls[k]
                                     for k in b.words()[w]):
            return None

    out = M._line(now)

    if theirs.song_part != base.song_part:
        out.song_part = theirs.song_part

    for v, (tg, og) in enumerate(zip(theirs.groups(), out.groups())):
        for w, run in enumerate(tg.words()):
            if (v, w) in mine:
                for k in run:
                    og.syls[k] = M._syl(tg.syls[k])

    if (base.start, base.end) != (theirs.start, theirs.end):
        out.start, out.end = theirs.start, theirs.end

    return out


def blocking(owner: dict, me, ops: list[dict], shared: M.Doc) -> dict:
    """The holds of other people these ops would break: a held line touched
    at all, or a held word whose syllables change -- or any held word on a
    line that is reshaped or deleted."""
    lines = {ln.uid: ln for ln in shared.lines}
    words: dict[str, dict] = {}

    for k, pid in owner.items():
        m = WORD_KEY.match(k)

        if m and pid != me:
            words.setdefault(m.group(1), {})[k] = pid

    out = {}

    for op in ops:
        if op["o"] not in ("set", "del"):
            continue

        u = op["u"]

        if op["o"] == "set" and u in lines and only_part(
                line_in(op["b"], u) if op.get("b") is not None else lines[u],
                line_in(op["l"], u)):
            continue            # which part of the song it is in: no word of it

        if u in owner and owner[u] != me:
            out[u] = owner[u]

            continue

        held = words.get(u)

        if not held:
            continue

        old = lines.get(u)

        if op["o"] == "del" or old is None:
            out.update(held)
            continue

        base = line_in(op["b"], u) if op.get("b") is not None else old
        changed = changed_words(base, line_in(op["l"], u))

        if changed is None:
            out.update(held)
            continue

        for k, pid in held.items():
            m = WORD_KEY.match(k)

            if (int(m.group(2)), int(m.group(3))) in changed:
                out[k] = pid

    return out


def word_key(doc: M.Doc, uid: str, voice: int, syl: int) -> str | None:
    """The hold key for the word a cursor is on."""
    for ln in doc.lines:
        if ln.uid == uid:
            gs = ln.groups()

            if not 0 <= voice < len(gs):
                return None

            for w, run in enumerate(gs[voice].words()):
                if syl in run:
                    return f"{uid}/{voice}/{w}"

            return None

    return None


def touched(ops: list[dict]) -> set[str]:
    """The lines an edit changes or removes. Moving a line is not changing
    it: somebody inserting a verse above your chorus does not touch it."""
    return {op["u"] for op in ops if op["o"] in ("set", "del")}


def structural(ops: list[dict]) -> bool:
    """Whether lines came, went or moved -- which is when anything that
    remembers a line by its NUMBER has to be told where it went."""
    return any(op["o"] in ("del", "order") for op in ops)


def reorder(lines: list, order: list[str]) -> list:
    """`lines` in `order`, keeping any line the order does not name just
    after the line it followed before -- an undo snapshot can hold a line of
    yours that the rest of the session has not heard of yet."""
    by = {ln.uid: ln for ln in lines}
    named = set(order)
    follow: dict[str | None, list] = {None: []}   # uid -> the unnamed lines after it
    last = None

    for ln in lines:
        if ln.uid in named:
            last = ln.uid
        else:
            follow.setdefault(last, []).append(ln)

    out = follow[None]

    for uid in order:
        if uid in by:
            out.append(by[uid])
            out.extend(follow.get(uid, ()))

    return out


def apply(doc: M.Doc, ops: list[dict]) -> None:
    """Make `ops` true of `doc`, in place. Safe on any document: the shared
    one, the one on screen, and every undo snapshot."""
    rows: dict[str, int] | None = None      # uid -> row, until rows move

    for op in ops:
        kind = op["o"]

        if kind in ("set", "del") and rows is None:
            rows = {ln.uid: i for i, ln in enumerate(doc.lines)}

        if kind == "set":
            ln = line_in(op["l"], op["u"])
            row = rows.setdefault(ln.uid, len(doc.lines))

            doc.lines[row:row + 1] = [ln]
        elif kind == "del":
            if op["u"] in rows:
                del doc.lines[rows[op["u"]]]

                rows = None
        elif kind == "order":
            rows = None
            doc.lines[:] = reorder(doc.lines, op["u"])
        elif kind == "meta":
            keep = {k: v for k, v in doc.meta.items()
                    if k not in meta_out({k: v})}

            doc.meta.clear()
            doc.meta.update(keep)
            doc.meta.update(op["m"])
        elif kind == "parts":
            doc.parts[:] = parts_in(op["p"])


def inverse(doc: M.Doc, ops: list[dict]) -> list[dict]:
    """What undoes `ops` on `doc`; asked before they are applied."""
    before = {ln.uid: ln for ln in doc.lines}
    out, moved = [], structural(ops)

    for op in ops:
        kind = op["o"]

        if kind in ("set", "del"):
            was = before.get(op["u"])

            if was is not None:
                out.append({"o": "set", "u": op["u"], "l": line_out(was)})
            elif kind == "set":
                out.append({"o": "del", "u": op["u"]})

                moved = True
        elif kind == "meta":
            out.append({"o": "meta", "m": meta_out(doc.meta)})
        elif kind == "parts":
            out.append({"o": "parts", "p": parts_out(doc.parts)})

    if moved:
        out.append({"o": "order", "u": [ln.uid for ln in doc.lines]})

    return out


def rebase(base: M.Doc, mine: M.Doc, now: M.Doc, held=()) -> tuple[M.Doc, list]:
    """My edits (`base` -> `mine`) carried onto `now`, the lyric as it is by
    now. Returns that and the lines of mine that lost: the same words changed
    on both sides, a line deleted there, or one in `held` (somebody else's)."""
    was = {ln.uid: ln for ln in base.lines}
    my = {ln.uid: ln for ln in mine.lines}
    there = {ln.uid for ln in now.lines}
    keep, lost = [], []

    for ln in now.lines:
        b, m = was.get(ln.uid), my.get(ln.uid)

        if m is None and b is not None and b == ln and ln.uid not in held:
            continue                                # deleted here

        if m is None or m == ln or m == b:
            keep.append(M._line(ln))
        elif ln.uid in held:
            lost.append(m)
            keep.append(M._line(ln))
        elif b is None or b == ln:
            keep.append(M._line(m))
        else:
            b, m = M._line(b), M._line(m)

            merge_part(b, m, ln)

            got = m if b == ln else merge_line(b, m, ln)

            if got is None:
                lost.append(m)

            keep.append(M._line(ln) if got is None else got)

    for ln in mine.lines:
        if ln.uid not in there:
            if ln.uid not in was:
                keep.append(M._line(ln))            # added here
            elif ln != was[ln.uid]:
                lost.append(ln)

    have = {ln.uid for ln in keep}
    mine_order = [ln.uid for ln in mine.lines if ln.uid in have]
    order = [ln.uid for ln in now.lines if ln.uid in have]

    def moved(uids: list) -> bool:
        kept = [u for u in uids if u in was]

        return kept != [ln.uid for ln in base.lines if ln.uid in set(kept)]

    if moved(mine_order) and not moved(order):
        order = mine_order                          # moved about here alone
    else:
        keep = reorder(keep, mine_order)            # new lines, where they were put

    keep = reorder(keep, order)
    meta, old, new = {}, meta_out(base.meta), meta_out(mine.meta)
    theirs = meta_out(now.meta)

    for k in {**theirs, **new}:
        src = new if theirs.get(k) == old.get(k) and new.get(k) != old.get(k) \
            else theirs

        if k in src:
            meta[k] = src[k]

    parts = mine.parts if list(now.parts) == list(base.parts) else now.parts

    return M.Doc(keep, meta, [tuple(p) for p in parts]), lost


def digest(doc: M.Doc) -> str:
    """One short string that two documents share only if they are the same,
    song parts aside: an editor from before them could never agree.
    Sent with the host's changes now and then, so a joiner that has drifted
    -- however it did -- finds out and asks for the whole thing again."""
    got = doc_out(doc)

    for _u, line in got["lines"]:
        line.pop("p", None)

    raw = json.dumps(got, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False)

    return hashlib.blake2b(raw.encode("utf-8"), digest_size=8).hexdigest()


def same_lines(a: M.Doc, b: M.Doc) -> bool:
    return ([ln.uid for ln in a.lines] == [ln.uid for ln in b.lines]
            and a.lines == b.lines)
