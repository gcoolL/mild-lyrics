"""Two songs' lyrics in one column while Mild Lyrics' own player crossfades them: this song's
lines and credits, then the next one's, each lit by its own audio, and the first ones let go of
once out of sight. See docs/notes/mild-lyrics/words/lyric_join.md."""

from __future__ import annotations

import contextlib
import time

import lyric_doc as SL
import lyric_sources as LS
from renderers import LONG_DOC

AHEAD_S = 30.0      # before the crossfade: the next song's lines are put under this one's credits
COLD_S = 3.0        # ...laid out between frames first, unless the crossfade is this near
LAY_S = 0.0008      # of a frame, for that
CREDITS_S = 4.0     # the credits between the songs stand at least this long, sung over or not
ENTER_S = 0.6       # they come in over this, where they can be seen
GONE = 48.0         # px past the window's top: out of sight, its blur too
NEAR_S = 0.012      # the two clocks this much apart from what is drawn: lines are not moved for less
SETTLE_S = 0.7      # after the hand-over the new song's first readings are eased onto
JUMP_S = 0.15       # ...and one this far off is not followed until then
SEEK_S = 1.5        # a step back this big is a seek
OVERLAP_S = 0.1     # "on overlaps": both songs' words at once for at least this long
BACK_S = 1.5        # let go of after a scroll by hand, the column is back at the sung line within this
LOST_S = 0.7        # no crossfade named for this long: none is coming
GO_S = 15.0         # a click on the other song's line: the column waits there this long for that song
LANDED_S = 0.6      # ...and that song is there once it says it is this near
LINE_MOST = 6.0     # a line timed whole is taken as sung no longer than this: its end may be the song's
TIMES = ("start", "end", "sung")
PIECES = ("syls", "syls_roman", "pieces", "pieces_roman")


def moved(ln: dict, by: float) -> dict:
    """A copy of a prepared line with its times `by` seconds later. Its ad-lib group is renamed:
    both songs number theirs from the same start."""

    def t(x):
        return x + by if isinstance(x, (int, float)) else x

    out = {k: v for k, v in ln.items() if not k.startswith("_")}

    for k in TIMES:
        if k in out:
            out[k] = t(out[k])

    for k in PIECES:
        if out.get(k):
            out[k] = [(t(pc[0]), t(pc[1]), *pc[2:]) for pc in out[k]]

    if out.get("group") is not None:
        out["group"] = ("next", out["group"])

    return out


def sung(ln: dict) -> bool:
    return not ln.get("dots") and not ln.get("credits") and ln.get("start") is not None


def words_end(ln: dict) -> float:
    """When a sung line's words are over."""
    end = SL._sung_to(ln)

    if end is None:
        return ln["start"]

    return end if ln.get("syls") else min(end, ln["start"] + LINE_MOST)


def alike(a: list, b: list) -> bool:
    """Whether two builds of a song's lines are the same, what renderers keep on them aside."""

    def plain(ln: dict) -> dict:
        return {k: v for k, v in ln.items() if not k.startswith("_")}

    return len(a) == len(b) and all(plain(x) == plain(y) for x, y in zip(a, b))


def blocks(lines: list) -> list:
    """[(when it starts, [line numbers])]: each line with its ad-libs, which stay beside it."""
    out: list = []

    for i, ln in enumerate(lines):
        up = lines[i - 1] if i else {}
        g = ln.get("group")

        if out and not up.get("dots") and not ln.get("dots") and (
                g == up.get("group") if g is not None else ln.get("background")):
            out[-1].append(i)
        else:
            out.append([i])

    got, at = [], 0.0

    for rows in out:
        own = [lines[i]["start"] for i in rows if lines[i].get("start") is not None]
        lead = [lines[i]["start"] for i in rows if lines[i].get("start") is not None
                and not lines[i].get("background")]
        at = min(lead or own, default=at)

        got.append((at, rows))

    return got


def woven(a: list, b: list) -> list:
    """The order of two songs' lines on one clock, [(is b's, line number)]: by when each starts up to
    a's last, then a's credits (or b's, on top), then the rest of b's."""
    head = [0] if a and a[0].get("credits") else []
    foot = [len(a) - 1] if len(a) > len(head) and a[-1].get("credits") else []
    top = 1 if b and b[0].get("credits") else 0
    out, k = [(False, i) for i in head], 0
    coming = blocks(b[top:])

    for at, rows in blocks(a[len(head):len(a) - len(foot)]):
        while k < len(coming) and coming[k][0] < at:
            out += [(True, i + top) for i in coming[k][1]]
            k += 1

        out += [(False, i + len(head)) for i in rows]

    out += [(False, i) for i in foot]
    out += [(True, i) for i in range(top)]

    return out + [(True, i + top) for _at, rows in coming[k:] for i in rows]


def put_credits(lines: list, rows: list, links: list, top: bool) -> list:
    """`lines` with their credit block, one more row with empty `text`, at the foot or on top."""
    if rows:
        lines.insert(0 if top else len(lines), {
            "start": None, "end": None, "text": "", "syls": [], "pieces": [], "opposite": False,
            "background": False, "credits": rows, "credit_links": links, "syls_roman": [], "pieces_roman": []})

    return lines


class Join:
    """The column: `lines` are song a's as the window has them and b's moved `by` seconds onto a's
    clock, which the whole column runs on until a's lines are gone. In time order while both are
    sung (`woven`), else b's after a's; `at_a`, `at_b`: where each song's lines are in it."""

    def __init__(self, tid: str, a: list, a_ja: bool, t: dict, b_tid: str, raw: list, body, a_t=None) -> None:
        self.tid, self.a, self.a_ja, self.a_t = tid, a, a_ja, a_t
        self.a_raw, self.a_body = None, None    # its lyrics, kept while b plays: a click goes back to them
        self.going: tuple | None = None         # (place in the column, when) a click on the other song's line asked for
        self.key = ("tid", tid)                # what the renderers know this column by
        self.t, self.b_tid, self.raw, self.body = t, b_tid, raw, body
        self.b: list = []
        self.b_ja = False
        self.dropped = ""                       # the name of the file dropped on b, if its lyrics are that
        self.raw_by = 0.0                       # a's clock less b's, as the players say it
        self.off_a = self.off_b = 0.0           # each song's lyric offset
        self.by = self.base = 0.0               # the same less those, as `lines` has it; less a's only
        self.over = False                       # b is the song playing: its lines are the window's own
        self.turned: float | None = None        # when the clock was first seen past a
        self.last: tuple | None = None          # (where the column was drawn, for when)
        self.back = False                       # b was sought back in, a's last lines would light again
        self.born = 0.0                         # when it went up
        self.handled = -BACK_S                  # when it was last held where a scroll by hand left it
        self.lost = 0.0                         # since when the player has named no crossfade
        self.at = 0                             # b's lines laid out, before it does
        self.n = len(a)
        self.at_a, self.at_b = list(range(self.n)), []
        self.who: list = []                     # (is b's, its number there) of each line
        self._own: tuple = (None, None, [])     # own() of every line, for `who` and `over` as they were
        self._shown: tuple = (None, None, [])   # rects_own's answer, for the boxes it was made from
        self._sounding: tuple = (None, None, [])    # sounding's answer, for `lines` at a time
        self._faces: tuple = (None, [])         # both songs' credit pictures, for the window's as they were
        self.moved: list = []                   # b's lines on a's clock
        self.apart = False                      # a is out of sight: one song after the other again
        self.layout: dict = {}
        self.activation: dict = {}
        self.rects: list = []
        self.focus = -1
        self.hover = -1                         # the other song's line under the pointer
        self.faces: list = []                   # of both songs' credits
        self.pal_a: list | None = None          # each song's cover colours, while the window's are the other's
        self.pal_b: list | None = None
        self.fixes: tuple = ()
        self.held: list = []                    # b's lines of before: renderers key pictures by id()
        # for renderers, each frame
        self.part = "a"                         # the song whose credits are due
        self.enter: float | None = None         # how far b's lines have come in, None once they have

    @property
    def mixed(self) -> bool:
        """Whether some of b's lines stand among a's."""
        return self.at_a != list(range(self.n))

    @property
    def between(self) -> int:
        """The first line past a's and past the credits between the songs."""
        k = self.at_a[-1] + 1

        return k + bool(k < len(self.lines) and self.lines[k].get("credits"))

    def is_b(self, i: int) -> bool:
        return self.who[i][0]

    def own(self, i: int) -> int:
        """Column line `i` as one of the playing song's, or -1."""
        b, k = self.who[i] if 0 <= i < len(self.who) else (None, -1)

        return k if b is self.over else -1

    def owns(self) -> list:
        """own() of every line, kept: asked for all of them each frame."""
        if self._own[0] is not self.who or self._own[1] is not self.over:
            self._own = self.who, self.over, [k if b is self.over else -1 for b, k in self.who]

        return self._own[2]

    def rects_own(self) -> list:
        """The boxes of the playing song's lines, by its own numbers; made again once drawn again."""
        own = self.owns()

        if self._shown[0] is not self.rects or self._shown[1] is not own:
            n = len(own)
            self._shown = self.rects, own, [(own[r[0]], *r[1:]) for r in self.rects
                                            if r[0] < n and own[r[0]] >= 0]

        return self._shown[2]

    def sounding(self, pos: float) -> list:
        """The lines sung at `pos`, kept: several ask in one frame."""
        if self._sounding[0] is not self.lines or self._sounding[1] != pos:
            self._sounding = self.lines, pos, SL.sung_at(self.lines, pos)

        return self._sounding[2]

    def faces_with(self, faces: list) -> list:
        """The window's credit pictures and the column's own, each once."""
        if self._faces[0] != faces:
            self._faces = list(faces), list(dict.fromkeys([*faces, *self.faces]))

        return self._faces[1]

    def place(self, k: int) -> int:
        """The playing song's line `k` in the column, or -1."""
        at = self.at_b if self.over else self.at_a

        return at[k] if 0 <= k < len(at) else -1

    def move(self) -> bool:
        """b's place taken from the clocks and offsets; True if it is not where `lines` has it."""
        by = self.raw_by - self.off_a + self.off_b

        if abs(by - self.by) <= NEAR_S:
            return False

        was, self.by, self.base = self.base, by, by - self.off_b

        if self.over and self.last is not None:
            self.last = (self.last[0] + self.base - was, self.last[1])

        return True

    def stack(self, ink: int, keep: bool) -> dict:
        """`lines` made from both songs; `keep`: a's lines are the same ones, their layouts stay.
        What `arrange` says."""
        self.n = len(self.a)
        b = [moved(ln, self.by) for ln in self.b]
        ends = [e for ln in self.a if sung(ln) for e in (ln.get("end"), ln.get("start")) if e is not None]
        self.end = max(ends, default=0.0)
        self.starts = min((ln["start"] for ln in b if sung(ln)), default=self.end)
        self.until = max(self.starts, self.end + CREDITS_S)
        self.done = max((words_end(ln) for ln in b if sung(ln)), default=self.end)

        for ln in b:
            if ln.get("dots"):                  # the intro's dots wait for a's last line
                ln["start"] = min(max(ln["start"], self.end), max(ln["start"], ln["end"] - 0.01))

                break

            if sung(ln):
                break

        for ln in self.a:
            ln["_ja"], ln["_song"] = self.a_ja, "a"

        for ln in b:
            ln["_ja"], ln["_song"] = self.b_ja, "b"

        self.held.append(b)

        self.moved, self.ink, self.at = b, ink, 0      # b's are to be laid out (again)

        return self.arrange(keep, False)

    def arrange(self, keep_a: bool, keep_b: bool) -> dict:
        """Both songs' lines put in order, the layouts of those that are the same ones (`keep_…`)
        with them. {a line's place before: its place now}, by its number in its song."""
        was_a, was_b = self.at_a, self.at_b
        self.who = ([(False, i) for i in range(self.n)] + [(True, i) for i in range(len(self.moved))]
                    if self.apart else woven(self.a, self.moved))
        self.at_a, self.at_b = [0] * self.n, [0] * len(self.moved)

        for i, (b, k) in enumerate(self.who):
            (self.at_b if b else self.at_a)[k] = i

        self.lines = [(self.moved if b else self.a)[k] for b, k in self.who]
        a, b = dict(zip(was_a, self.at_a)), dict(zip(was_b, self.at_b))
        kept = {**(a if keep_a else {}), **(b if keep_b else {})}
        self.layout = {(kept[k[0]], *k[1:]): x for k, x in self.layout.items()
                       if isinstance(k[0], int) and k[0] in kept}

        return {**a, **b}

    def shared(self) -> float:
        """How long both songs' words are heard at once, by the players' last say; less than 0: apart."""
        by = self.raw_by - self.off_a + self.off_b

        return (max((words_end(ln) for ln in self.a if sung(ln)), default=0.0)
                - min((ln["start"] for ln in self.b if sung(ln)), default=0.0) - by)

    def quiet(self, pos: float) -> bool:
        """Whether the credits have the column to themselves: between the two songs' words, or after all."""
        return self.end <= pos < self.starts or pos >= self.done

    def due(self, pos: float, top: bool) -> str:
        """The song whose credits are due at `pos`: a until b's first words; with the credits on
        top, until a's last."""
        return "a" if pos < (self.end if top else self.until) else "b"


class Joins:
    """The window's: `now` is the column up, None almost always."""

    def __init__(self, view) -> None:
        self.v = view
        self.now: Join | None = None
        self.next: Join | None = None           # being laid out
        self._asked = None
        self._apart: tuple | None = None        # the next song found not to overlap: (key, looked at)

    # ------------------------------------------------------------ the next song
    def fits(self) -> bool:
        """Whether two songs can share the column: Mild Lyrics' own player's, timed, drawn by a
        renderer that can, with nothing up that counts the song's own lines."""
        v = self.v
        lp = getattr(v, "local_player", None)

        return bool(v.home_fade_lyrics != "never" and lp is not None and lp.active
                    and getattr(v.clock.io, "mine", lambda: False)()
                    and v.synced and v.lines and v.render.joins
                    and v.dropped in (None, v.clock.tid) and not v.from_editor and v.game is None
                    and v.editor_position() is None
                    and v.view != "review" and not v.review_side_w() and not v.marking()
                    and not v.review_mode_on())

    def look(self) -> None:
        """Each poll: the next song's lines put up AHEAD_S before the crossfade, and taken down
        again if it is not coming after all."""
        j = self.now or self.next

        if not self.fits():
            self.end("not here")
            return

        v = self.v

        if j is not None and (j.over or j.going is not None):
            return

        if v.clock.tid != (j.tid if j is not None else v._origin[0]) or (
                j is not None and v.local_player.current is j.t):
            return                                  # the song is changing, here or in the player: reset_track's

        c = v.local_player.crossing()

        if j is not None and c is None and v.clock.status == "Playing":
            j.lost = j.lost or v.frame_now()

            if v.frame_now() - j.lost < LOST_S:     # the player says nothing while a song loads
                return
        elif j is not None:
            j.lost = 0.0

        if c is None or c["left"] > AHEAD_S + (2.0 if j is not None else 0.0):
            if j is not None and v.clock.status == "Playing":
                self.end("no crossfade coming" if c is None else "far from it again")

            return

        if j is not None and j.t is not c["t"]:
            self.end("another song is next")

            j = None

        if j is None:
            if v.clock.status == "Playing":
                self._begin(c)

            return

        j.raw_by = c["by"]

        if not c["sure"] and self._only_overlaps() and j.shared() < 0.0:
            self.end("no words at once")
            return

        if any(x is not y for x, y in zip(self._fixes(j.b_tid), j.fixes)):  # its romanisation came, or a face
            was = j.b

            self._build(j)
            self._restack(j, v._ink_gen, True, b=v.line_map(was, j.b))

    def _only_overlaps(self) -> bool:
        return self.v.home_fade_lyrics == "on overlaps"

    def _begin(self, c: dict) -> None:
        v = self.v
        rows = v.local_ahead(1)

        if not rows or rows[0][0] == v.clock.tid or v.local_player.reading()["tid"] != v.clock.tid:
            return

        tid, meta = rows[0]
        key = (v.clock.tid, tid, round(c["by"], 1), v._ink_gen)

        if self._only_overlaps() and self._apart is not None and self._apart[0] == key and (
                v.frame_now() - self._apart[1] < COLD_S):
            return

        own = LS.dropped_for(tid)               # a file dropped on it before, which it will play with

        if own:
            try:
                got = v.timeline_of(own[0]), own[0]
            except Exception:                   # noqa: BLE001
                return
        else:
            got = v.fetcher.coming_pick(tid, meta)

        if got is None:
            if self._asked != (v.clock.tid, tid):   # not fetched ahead, or let go of since: asked now
                self._asked = (v.clock.tid, tid)

                v.fetcher.request_ahead(v.local_ahead() or rows, v.sources(), v.source_order(), v.roster())

            return

        raw, body = got

        if not any(ln.get("start") is not None for ln in raw or ()) or len(raw) > LONG_DOC:
            return                                  # untimed, or no song's length: a page of its own

        j = Join(v.clock.tid, v.lines, v.japanese, c["t"], tid, raw, body, v.local_player.current)
        j.dropped = own[1] or "a dropped file" if own else ""
        doc = SL.payload(body or {})
        j.raw_by, j.off_a, j.off_b = c["by"], v.track_offset(), v.offset if own else v.offset_of(tid, doc)

        if self._only_overlaps():
            j.b = raw

            if j.shared() < OVERLAP_S:
                self._apart = (key, v.frame_now())

                return

        self._build(j)

        j.faces = [*v.credit_faces, *v.faces_for(doc)]

        self._colours(j)

        j.by = j.raw_by - j.off_a + j.off_b
        j.base = j.by - j.off_b
        j.layout = dict(v.layout_cache)

        j.stack(v._ink_gen, keep=True)

        self.next = j

        if c["left"] < COLD_S:
            self._up(j)

    def _colours(self, j: Join) -> None:
        """Both songs' cover colours. The next one's come from its still cover: an animated one has
        its own once it plays, a moment after it does, as with any song."""
        v, lp, t = self.v, self.v.local_player, j.t
        j.pal_a = v.palette
        url = ((t if t.get("stream") else lp.seen(t)) or t).get("art") or ""

        if url and url == v.art_url and v.look_own():
            j.pal_b = v.palette
        elif url:
            v.colours_ahead(url, lambda pal: setattr(j, "pal_b", pal))

    def palette(self, ln: dict) -> list | None:
        """The cover colours of the song `ln` is from, or None: the window's are."""
        j = self.now

        if j is None:
            return None

        b = ln.get("_song") == "b"

        if b is j.over and self.v.look_own():
            return None

        return j.pal_b if b else j.pal_a

    def _fixes(self, tid: str) -> tuple:
        return self.v.genius_fix.get(tid), self.v.ne_fix.get(tid), self.v.faces_lost

    def _build(self, j: Join) -> None:
        """The next song's lines as they will be once it plays: interludes, romanisation, credits."""
        v = self.v
        lines = v.build_lines(j.raw)
        held, v.lines = v.lines, lines

        try:
            v.apply_romaji_fixes(j.b_tid)
        finally:
            v.lines = held

        j.b = put_credits(lines, *v.credit_rows((j.body, j.b_tid, j.dropped)), v.credits_top)
        j.b_ja = any(SL.KANA.search(ln.get("text") or "") for ln in j.b)
        j.fixes = self._fixes(j.b_tid)

    def _restack(self, j: Join, ink: int, keep: bool, a: dict | None = None, b: dict | None = None) -> None:
        """The column made again, what is on screen onto its new places. `a`, `b`: a song's line
        numbers before to now, where its lines are others."""
        size, was_a, was_b = len(j.lines), j.at_a, j.at_b
        same = j.stack(ink, keep)

        if a is not None or b is not None:
            a = {i: i for i in range(j.n)} if a is None else a
            b = {i: i for i in range(len(j.b))} if b is None else b
            same = {**{was_a[i]: j.at_a[k] for i, k in a.items()}, **{was_b[i]: j.at_b[k] for i, k in b.items()}}

        self._renumber(j, same, size)

    def _renumber(self, j: Join, pairs: dict, size: int) -> None:
        """What is kept by line number, here and in the renderer, onto the lines' new places."""
        if j is not self.now or (size == len(j.lines) and all(i == k for i, k in pairs.items())):
            return

        j.activation = {pairs[i]: x for i, x in j.activation.items() if i in pairs}
        j.rects = [(pairs[i], *box) for i, *box in j.rects if i in pairs]
        j.focus, j.hover = pairs.get(j.focus, -1), -1

        self.v.render.take_lines(pairs, len(j.lines), j.lines)

    def _lay(self, j: Join) -> bool:
        """The next song's lines laid out, a slice a frame; True once they all are."""
        v, until = self.v, time.perf_counter() + LAY_S
        held = v.lines, v.layout_cache
        v.lines, v.layout_cache = j.lines, j.layout

        try:
            width = v._lyr_width()

            while j.at < len(j.at_b) and time.perf_counter() < until:
                v.layout_line(j.at_b[j.at], width)
                j.at += 1
        finally:
            v.lines, v.layout_cache = held

        return j.at >= len(j.at_b)

    def _up(self, j: Join) -> None:
        v = self.v
        self.next, self.now = None, j
        j.rects, j.focus, j.born = v.line_rects, v.focus_idx, v.frame_now()
        j.activation = dict(v.activation)
        v.layout_cache[("join",)] = j

        if j.mixed:
            self._renumber(j, dict(enumerate(j.at_a)), j.n)

        v.log_join("lyrics-joined", next=j.b_tid, by=round(j.by, 3), lines=[j.n, len(j.b)],
                   among=sum(i < j.at_a[-1] for i in j.at_b))

    # ------------------------------------------------------------ while it is up
    def step(self) -> None:
        """Each frame: the two songs kept in step, and the first let go of once out of sight."""
        v, j = self.v, self.next

        if j is not None:
            if v.clock.tid != j.tid or j.a is not v.lines or j.ink != v._ink_gen:
                self.next = None                    # looked at again on the next poll
            elif self._lay(j):
                self._up(j)

            return

        j = self.now

        if j is None:
            return

        if v.clock.tid == j.tid:
            j.off_a = v.track_offset()
        elif j.over:
            j.off_b = v.track_offset()

        c = v.local_player.crossed()

        if c is not None and c["t"] is j.t:
            j.raw_by = c["by"]

        if j.move():
            self._restack(j, j.ink, True)

        if j.over and j.back:
            self.end("sought back")
        elif j.over and self._gone(j):
            if j.mixed:             # b's lines above, out of sight as well, go under a's; a's next frame
                j.apart = True

                self._renumber(j, j.arrange(True, True), len(j.lines))
            else:
                self.end("out of sight")

    def _gone(self, j: Join) -> bool:
        v = self.v

        if v.view != "lyrics":
            return True

        now = v.frame_now()

        if now < v.user_scroll_until:
            j.handled = now                         # scrolled by hand: nothing goes until it is back in place

        if j.last is None or j.last[0] < j.until or now - j.handled < BACK_S:
            return False

        n = j.between               # and the credits between, or they would light up

        return v.render.settled() and all(
            top - v.scroll + h < -GONE for i, top, h, *_x in j.rects if i < n)

    def turn(self, same: bool) -> bool:
        """The clock is on another id (`same`: of the same song). True when it is the next song,
        come to by itself, its lines up already: take_over then. A skip starts it afresh."""
        j, v = self.now, self.v
        lp = getattr(v, "local_player", None)

        if j is not None and same and not (lp.active and lp.current is (j.a_t if j.over else j.t)):
            if j.over:
                j.b_tid = v.clock.tid
            else:
                j.tid = v.clock.tid

            return False

        if j is not None and not j.over and lp.active and lp.current is j.t and (
                not lp._by_skip or j.going is not None):
            j.a_raw, j.a_body = v.raw, v.body
            j.pal_a = v.palette                     # the window's goes over to the next cover from here

            return True

        if j is not None and j.over and j.going is not None and lp.active and lp.current is j.a_t:
            j.raw, j.body = v.raw, v.body           # back to the song before, by a click on its line
            j.pal_b = v.palette if v.look_own() else j.pal_b

            return True

        self.drop()
        return False

    def take_over(self) -> None:
        """The next song is the one playing: its lines become the window's own, taken as an
        answer for it is, and the column stands where it is."""
        v, j = self.v, self.now

        if j.over:                                  # clicked back
            j.over, j.back, j.turned, j.tid = False, False, None, v.clock.tid

            self._take(j.a_raw, j.a_body)
            v.log_join("lyrics-went-back", to=round(j.going[0], 2))
            return

        c = v.local_player.crossed()

        if j.going is None and (c is None or c["t"] is not j.t) and j.last is not None:
            here, when = j.last                     # no crossfade after all: from where it is
            j.raw_by = here + j.off_a - v.clock.position(when)

            if j.move():
                self._restack(j, j.ink, True)

        j.over = True

        self._take(j.raw, j.body)
        v.log_join("lyrics-carried-on", by=round(j.by, 3), measured=bool(c and c["sure"]))

    def _take(self, raw: list, body) -> None:
        """A song's lyrics as the window's own, at once: they are laid out. A file dropped on it is
        being put up already (restore_dropped), a moment later than this."""
        v = self.v
        v._laid_first = (v.clock.tid, id(raw))

        v.on_lyrics(v.clock.tid, raw, body, force=v.dropped == v.clock.tid)

    def _keep_up(self) -> None:
        """The playing song's lines were made again (another source, its romanisation, a setting):
        into the column, with what is on screen put onto their new places."""
        v, j = self.v, self.now
        was = j.b if j.over else j.a

        if v.lines is was and v._ink_gen == j.ink:
            return

        if not v.lines or not v.synced:
            if v.clock.tid in (j.tid, j.b_tid) and v.lines:
                self.end("no timed lines")

            return

        if (j.over or j.a_raw is not None) and alike(v.lines, was):     # as they were expected
            if j.over:
                j.b = v.lines
            else:
                j.a = v.lines

            j.ink = v._ink_gen
            v.layout_cache[("join",)] = j

            return

        own = v.line_map(was, v.lines)

        if j.over:
            j.b, j.b_ja = v.lines, v.japanese

            self._restack(j, v._ink_gen, True, b=own)
        else:
            j.a, j.a_ja = v.lines, v.japanese

            self._restack(j, v._ink_gen, False, a=own)

        v.layout_cache[("join",)] = j

    @contextlib.contextmanager
    def column(self):
        """Inside, the window's lines, their places and its clock are the column's; everything else
        only ever sees the song playing."""
        v = self.v

        if self.now is not None and v.join is None:
            self._keep_up()

        j = self.now

        if j is None or v.join is not None:
            yield
            return

        if v.layout_cache.get(("join",)) is not j:  # emptied: a setting changed
            v.layout_cache[("join",)] = j

            j.layout.clear()

        held = v.lines, v.layout_cache, v.credit_faces, v.hover_idx
        v.lines, v.layout_cache, v.activation, v.line_rects = j.lines, j.layout, j.activation, j.rects
        v.credit_faces = j.faces_with(v.credit_faces)
        v.focus_idx, v.hover_idx = j.focus, j.place(v.hover_idx) if v.hover_idx >= 0 else j.hover
        v.join = j

        try:
            j.part = j.due(v.position() - v.track_offset(), bool(v.credits_top))
            k = (v.frame_now() - j.born) / ENTER_S
            j.enter = max(0.0, k) if k < 1.0 else None

            yield
        finally:
            j.rects, j.focus, j.activation = v.line_rects, v.focus_idx, v.activation
            v.join = None
            v.lines, v.layout_cache, v.credit_faces, v.hover_idx = held
            v.line_rects = j.rects_own()
            v.activation = {k: x for i, x in j.activation.items() if (k := j.own(i)) >= 0}
            v.focus_idx = j.own(j.focus)

    def at(self, raw: float, at: float | None) -> float:
        """The column's place at `at` for the player's `raw`: a's clock throughout. Over the
        hand-over it runs on by itself and is eased onto b's first readings. None: `raw` is
        where the seek bar is held."""
        v, j = self.v, self.now
        off, now = v.track_offset(), v.frame_now() if at is None else at

        if j.going is not None and at is not None:
            to, since, b = j.going
            here = raw + j.base if b else raw - off

            if j.over is not b or v.clock.tid != (j.b_tid if b else j.tid) or not -LANDED_S < here - to < 2.0:
                if now - since < GO_S:
                    j.last = (to, now)              # stands on the clicked line until its song is there

                    return to + off

            j.going = None
            j.turned = now - SETTLE_S if b else None    # it is where it says: nothing to ease from
            j.last = (here, now)

            return here + off

        if v.clock.tid == j.tid:
            here = raw - off
        else:
            here = raw + j.base

            if j.turned is None:
                j.turned = now

            if j.last is not None and at is not None:
                was, when = j.last
                gone = max(0.0, at - when)
                run = was + (gone * v.clock.rate if v.clock.status == "Playing" else 0.0)
                left = j.turned + SETTLE_S - at

                if not j.over:                      # reset_track has not been yet
                    here = run
                elif left > 0.0:
                    d = here - run
                    here = run if abs(d) > JUMP_S else run + d * min(1.0, gone / left)
                elif here < run - SEEK_S and here < j.end:
                    j.back = True

        j.last = (here, now)

        return here + off

    def other_at(self, x: float, y: float) -> int:
        """The column's line at a point if it is the other song's, the one not playing; or -1."""
        v, j = self.v, self.now

        if j is None:
            return -1

        return next((i for i, top, h, lo, hi in j.rects
                     if i < len(j.lines) and j.own(i) < 0 and j.lines[i].get("start") is not None
                     and top <= y + v.scroll <= top + h and lo <= x <= hi), -1)

    def go(self, i: int, early: float) -> bool:
        """A click on the other song's line `i`: that song plays from there, the sound over in a
        moment and the picture over the Background fade; the column goes there as within a song."""
        v, j, lp = self.v, self.now, self.v.local_player
        to = j.lines[i]["start"] - early
        j.going = (to, v.frame_now(), not j.over)

        v.cover_over()

        ok = lp.song_at(j.a_t, max(0.0, to + j.off_a)) if j.over else lp.song_at(j.t, max(0.0, to - j.base))

        if not ok:
            j.going = v._cover_was = None

        return ok

    def step_line(self, step: int, pos: float, early: float) -> bool:
        """Down past the playing song's last line, or Up before its first: the other song's
        nearest line, if the column holds it. `pos`: where the playing song's words are."""
        j = self.now

        if j is None or j.over is (step > 0) or not j.lines:
            return False

        at = pos + (j.by if j.over else 0.0)
        own = [i for i, ln in enumerate(j.lines) if j.own(i) < 0 and sung(ln)
               and (ln["start"] > at + 0.1 if step > 0 else ln["start"] < at)]

        return bool(own) and self.go(own[0] if step > 0 else own[-1], early)

    def sought(self) -> None:
        """The playing song was sought: nothing of the hand-over is left to ease."""
        j = self.now

        if j is not None:
            j.going = None

            if j.turned is not None:
                j.turned = min(j.turned, self.v.frame_now() - SETTLE_S)

    # ------------------------------------------------------------ back to one song
    def end(self, why: str) -> None:
        """The column is the playing song's alone again, its lines standing where they stood."""
        j, self.now, self.next = self.now, None, None

        if j is None:
            return

        v, by = self.v, j.by if j.over else 0.0
        at = j.at_b if j.over else j.at_a
        n, first, pairs = len(at), at[0], {k: i for i, k in enumerate(at)}

        v.layout_cache.pop(("join",), None)
        v._ink_gen += 1                             # the copies' addresses are free again
        v.render.split_off(pairs, n, first, by, ("tid", v.clock.tid), j)

        v.line_rects = []
        v._tick_pos = getattr(v, "_tick_pos", 0.0) - by

        v.log_join("lyrics-parted", why=why, over=j.over, by=round(j.by, 3))

    def drop(self) -> None:
        """Another song: nothing of the column is kept."""
        j, self.now, self.next = self.now, None, None

        if j is not None:
            self.v._ink_gen += 1
            self.v.log_join("lyrics-parted", why="another song", over=j.over, by=round(j.by, 3))
