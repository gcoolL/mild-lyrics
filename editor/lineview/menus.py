"""What a right click offers."""

from __future__ import annotations

import copy

from PyQt6.QtCore import QPointF
from PyQt6.QtWidgets import QDialog, QInputDialog, QMenu, QMessageBox

import lyric_doc as SL
from .. import keys as K, model as M, ops, song_parts as SP, syllables as SY
from ..splits.wordsplit import SplitDialogue
from .common import Head, PLACEHOLDER


class Menus:
    """What a right click offers."""

    # ---------------------------------------------------------------- menus
    @staticmethod
    def _pop(menu, at) -> None:
        """Show a menu, and free it after: the list is its parent, so each one
        would otherwise be kept, with the words its items hold."""
        menu.exec(at)
        menu.deleteLater()

    def _adder(self, menu):
        """act(label, fn, tip="", word=False): a menu item that runs an op as one
        edit; `word` for one that changes how a word is cut, which is remembered."""

        def act(label, fn, tip="", word=False) -> None:
            item = menu.addAction(label)

            if tip:
                item.setToolTip(tip)

            item.triggered.connect(lambda _c=False: self._edit(fn, word=word))

        return act

    def chip_menu(self, at) -> None:
        """The word commands that can act here, over every picked word when
        several are."""
        line, voice, k = self.cursor
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls):
            return

        runs = g.words()
        word = next((w for w, run in enumerate(runs) if k in run), 0)
        menu = QMenu(self)

        menu.setSeparatorsCollapsible(True)

        act = self._adder(menu)
        picks = self.selected_words()

        if len(picks) > 1 and (line, voice, word) in picks:
            self._picks_menu(menu, act, picks)
            self._pop(menu, at)
            return

        menu.addAction("Edit text…").triggered.connect(
            lambda _c=False: self._edit_current())
        menu.addSeparator()
        self._cut_items(act, g, line, voice, k, word)
        menu.addSeparator()
        self._join_items(act, g, line, voice, k, word)
        menu.addSeparator()
        self._word_items(menu, act, g, line, voice, k, word)
        menu.addSeparator()

        if voice:
            self._adlib_items(act, g, line, voice)
        else:
            self._to_adlib_items(act, line, voice)

        menu.addSeparator()
        if voice == 0 and word > 0:
            act("Split the line here",
                lambda: ops.split_line(self.doc, line, word))

        if voice == 0:
            act("From here on is a backing vocal",
                lambda: ops.to_background(self.doc, line, k, len(g.syls) - 1))
        else:
            act("Fold this backing vocal into the lead",
                lambda: ops.to_lead(self.doc, line, voice - 1))

        self._part_menu(menu, [line])
        self._repeat_item(menu, [line])
        self._pop(menu, at)

    def _cut_items(self, act, g, line: int, voice: int, k: int, word: int) -> None:
        """Cutting the word, or the piece of a CJK line, and merging it on."""
        run = g.words()[word]
        ask = self._cut_args()
        more = len(SY.split(g.syls[k].text, japanese=ops.japanese(self.doc),
                            **ask)) > 1

        if len(run) == 1 and more:
            act("Cut this word into syllables",
                lambda: ops.syllabify(self.doc, line, voice, [word],
                                      **self._cut_args())
                if self._asked([g.word_text(run)]) else None, word=True)

        if self._cjk_piece(g, run, k):
            if more:
                act("Cut this piece into syllables",
                    lambda: ops.cut_syllable(self.doc, line, voice, k, **ask),
                    "Only this piece -- the rest of the line keeps its "
                    "splits and times.")

            if len(g.syls[k].text) > 1:
                act("Split this piece…",
                    lambda: self._split_prompt(line, voice, k), word=True)
        elif len(g.word_text(run)) > 1:
            act("Split this word…",
                lambda: self._split_prompt(line, voice, k), word=True)

        if k + 1 < len(g.syls):
            act("Merge with the next syllable",
                lambda: self.merge_syllable(line, voice, k), word=True)

    def _join_items(self, act, g, line: int, voice: int, k: int, word: int) -> None:
        """The space after this word or syllable, taken out or put back."""
        if word + 1 < len(g.words()):
            act("Join with the next word",
                lambda: ops.join_words(self.doc, line, voice, word), word=True)

        if g.syls[k].part and k + 1 < len(g.syls):
            act("Break the word after this syllable",
                lambda: ops.end_word(self.doc, line, voice, k), word=True)

    def _word_items(self, menu, act, g, line: int, voice: int, k: int,
                    word: int) -> None:
        """Words put in, taken out, and sent to the line above or below."""
        run = g.words()[word]

        act("Insert a word before",
            lambda: ops.insert_syllable(self.doc, line, voice, k))
        act("Insert a word after",
            lambda: ops.insert_syllable(self.doc, line, voice, k + 1))
        if len(run) > 1:
            act("Delete this syllable", lambda: ops.delete_syllables(
                self.doc, line, voice, k, k))

        act("Delete this word", lambda: ops.delete_syllables(
            self.doc, line, voice, run[0], run[-1]))
        menu.addSeparator()
        if line > 0:
            act("Move the word up a line",
                lambda: ops.move_word(self.doc, line, voice, word, -1))

        if line + 1 < len(self.doc.lines):
            act("Move the word down a line",
                lambda: ops.move_word(self.doc, line, voice, word, 1))

    def _adlib_items(self, act, g, line: int, voice: int) -> None:
        """An ad-lib moved to another place, or made a line."""
        if line > 0:
            act("Move this ad-lib to the line above",
                lambda: ops.move_backing(self.doc, line, voice, line - 1))

        if line + 1 < len(self.doc.lines):
            act("Move this ad-lib to the line below",
                lambda: ops.move_backing(self.doc, line, voice, line + 1))

        if voice > 1:
            act("Move it up among this line's ad-libs",
                lambda: ops.move_backing(self.doc, line, voice, line, voice - 2))

        if voice < len(self.doc.lines[line].bg):
            act("Move it down among them",
                lambda: ops.move_backing(self.doc, line, voice, line, voice))

        act("Give it a line of its own",
            lambda: ops.split_off_backing(self.doc, line, voice))
        act("Make it an ordinary line",
            lambda: ops.adlib_to_line(self.doc, line, voice))
        if ";" in "".join(s.text for s in g.syls):
            act("Split it at the ; into separate ad-libs",
                lambda: ops.split_backing_on(self.doc, line, voice))

    def _to_adlib_items(self, act, line: int, voice: int) -> None:
        """A line made an ad-lib of its neighbour."""
        if line > 0:
            act("Make this line an ad-lib of the line above",
                lambda: ops.to_backing(self.doc, line, voice, line - 1))

        if line + 1 < len(self.doc.lines):
            act("Make it an ad-lib of the line below",
                lambda: ops.to_backing(self.doc, line, voice, line + 1))

    def _cut_args(self) -> dict:
        """The editor's split settings, so a cut here uses the song's language."""
        return self.split_args() if self.split_args else {}

    def _asked(self, words: list[str]) -> bool:
        """Ask which way for words with several; True to go ahead."""
        return self.ask_ways(words) if self.ask_ways else True

    def _picks_menu(self, menu, act, picks) -> None:
        """The commands that act on every picked word at once."""
        n = len(picks)
        picked = set(picks)
        groups = ops._by_group(self.doc, picks)

        def cut():
            asked = [w for (i, v), words in groups.items()
                     for w in ops.words_to_cut(self.doc, i, v, words)]

            if not self._asked(asked):
                return None

            done = 0

            for (i, v), words in groups.items():
                if ops.syllabify(self.doc, i, v, words, **self._cut_args()):
                    done += 1

            return f"cut the picked words in {done} voice(s)" if done else None

        def untime():
            hit = 0

            for (i, v), words in groups.items():
                g = self.doc.group(i, v)
                runs = g.words()
                syls = [k for w in words if w < len(runs) for k in runs[w]]

                if ops.untime(self.doc, i, v, syls):
                    hit += 1

            return f"forgot the times of {n} words" if hit else None

        whole, split, timed = [], False, False

        for (i, v), words in groups.items():
            g = self.doc.group(i, v)
            runs = g.words()

            for run in [runs[w] for w in words]:
                if len(run) == 1:
                    whole.append(g.word_text(run))
                else:
                    split = True

                timed = timed or any(g.syls[k].timed for k in run)

        ask = dict(self._cut_args(), japanese=ops.japanese(self.doc))

        if any(len(SY.split(text, **ask)) > 1 for text in whole):
            act(f"Cut these {n} words into syllables", cut)

        if any((i, v, w + 1) in picked for i, v, w in picks):
            act(f"Join these {n} words", lambda: ops.join_run(self.doc, picks))

        if split:
            act("Break the picked words apart",
                lambda: ops.break_words(self.doc, picks))

        menu.addSeparator()
        if timed:
            act(f"Clear the times of these {n} words", untime)

        act(f"Delete these {n} words",
            lambda: ops.delete_words(self.doc, picks))

    # ------------------------------------------------------ parts of the song
    def _part_menu(self, menu, lines) -> None:
        """The names, under one item of a line's menu."""
        menu.addSeparator()

        sub = menu.addMenu("Song part from this line" if len(lines) == 1
                           else f"Song part ({len(lines)} lines)")

        self._part_names(sub, lines)

    def _part_names(self, menu, lines) -> None:
        now = {self.doc.lines[i].song_part for i in lines}
        now = now.pop() if len(now) == 1 else None

        def item(label, fn, on=False):
            a = menu.addAction(label)

            a.setCheckable(on)
            a.setChecked(on)
            a.triggered.connect(lambda _c=False: fn())

        def put(name):
            return lambda: self._edit(lambda: SP.put_name(self.doc, lines, name))

        for name in [*SP.NAMES, *SP.used(self.doc)]:
            item(name, put(name), now is not None and now[1] == name)

        item("Other…", lambda: self._other_part(lines, now[1] if now else ""))
        if any(self.doc.lines[i].song_part for i in lines):
            menu.addSeparator()
            item(SP.NONE, lambda: self._edit(lambda: SP.clear(self.doc, lines)))

    def _other_part(self, lines, was: str) -> None:
        name, ok = QInputDialog.getText(self, "Song part", "Name:", text=was)

        if ok and name.strip():
            self._edit(lambda: SP.put_name(self.doc, lines, name))

    def head_menu(self, h: Head) -> QMenu:
        """A part's own menu: another name, or into the part above."""
        lines = list(range(h.first, h.last + 1))
        menu = QMenu(self)

        self._part_names(menu, lines)
        menu.addSeparator()
        if h.first:
            menu.addAction("Join with the part above").triggered.connect(
                lambda _c=False: self._edit(
                    lambda: SP.join_above(self.doc, h.first)))

        menu.addAction("Select its lines").triggered.connect(
            lambda _c=False: self.select([(i, 0) for i in lines]))
        return menu

    def ask_part(self) -> None:
        """The names for the selected lines, at the first of them."""
        lines = self.selected() or [self.cursor[0]]
        row = self.row_for(lines[0], 0)

        if row is None:
            return

        self.reveal_row(row)

        menu = QMenu(self)

        self._part_names(menu, lines)
        self._pop(menu, self.viewport().mapToGlobal(QPointF(
            self.m["gutter"], row.top - self.verticalScrollBar().value()
            + row.height).toPoint()))

    def _repeat_item(self, menu, lines) -> None:
        """"Time from line N" where a line repeats one already timed -- and
        "time lines A–B as one" where it is in a run of a group that has a
        syllable timed and somewhere timed to copy from."""
        runs = self._runs_to_time(lines)

        if runs:
            at, size, src = runs[0]
            label = (f"Time lines {at + 1}–{at + size} as one, from lines "
                     f"{src + 1}–{src + size}" if len(runs) == 1 else
                     f"Time {len(runs)} grouped runs, each as one")

            menu.addSeparator()
            self._each_item(menu, label, [at for at, _size, _src in runs],
                            ops.fill_part, "grouped runs timed")

            grouped = {at + o for at, size, _src in runs for o in range(size)}
            lines = [i for i in lines if i not in grouped]

        # Asked last: finding what a line repeats goes back through the song.
        fill = [(i, j) for i in lines
                if any(s.timed for s in self.doc.lines[i].lead.syls)
                and (j := ops.repeat_source(self.doc, i)) is not None]

        if not fill:
            return

        label = (f"Time it from line {fill[0][1] + 1}, as sung there"
                 if len(fill) == 1 else
                 f"Time {len(fill)} lines from the lines they repeat")

        menu.addSeparator()
        self._each_item(menu, label, [i for i, _j in fill],
                        ops.fill_from_repeat, "lines timed from earlier repeats")

    def _runs_to_time(self, lines) -> list:
        """(first line, how many, line to copy from) of each grouped run any of
        `lines` is in, with a syllable timed and a run like it to copy."""
        out, seen = [], set()
        all_runs = ops.part_runs(self.doc)

        for i in lines:
            run = next((r for r in all_runs if r[1] <= i < r[1] + r[2]), None)

            if run is None or run in seen:
                continue

            seen.add(run)

            n, at, size = run
            src = ops.part_source(self.doc, n, at, size)

            if src is not None and any(
                    s.timed for o in range(size)
                    for s in self.doc.lines[at + o].lead.syls):
                out.append((at, size, src))

        return out

    def _each_item(self, menu, label: str, at: list, op, many: str) -> None:
        """An item running `op` on each of these lines as one edit, saying what
        it said, or how many `many` there were."""

        def go():
            said = [x for x in [op(self.doc, i) for i in at] if x]

            return (said[0] if len(said) == 1 else
                    f"{len(said)} {many}" if said else None)

        menu.addAction(label).triggered.connect(lambda _c=False: self._edit(go))

    def _alike_menu(self, menu, span: list) -> None:
        """"Sung like…": then click, in the lyric, the lines these are sung
        like (pick_alike)."""
        a = menu.addAction("Same melody as… (then click the lines)")

        a.triggered.connect(lambda _c=False: self.pick_alike(span))

    def line_menu(self, at) -> None:
        self._pop(self.lines_menu(), at)

    def merge_selected(self, sel=None) -> str | None:
        """Run the picked lines together, and leave only the merged ones picked.

        The one way into a merge, from the menu and from Merge / Ctrl+M. Each
        unbroken run collapses to its first line, moved up by the lines the
        runs before it gave up.
        """
        sel = sorted({int(i) for i in (sel if sel is not None
                                       else self.selected())})
        runs: list[list[int]] = []

        for i in sel:
            if runs and runs[-1][-1] == i - 1:
                runs[-1].append(i)
            else:
                runs.append([i])

        runs = [r for r in runs if len(r) > 1]
        said = ops.merge_runs(self.doc, sel)

        if said:
            keep, gone = [], 0

            for r in runs:
                if r[0] - gone < len(self.doc.lines):
                    keep.append((r[0] - gone, 0))

                gone += len(r) - 1

            if keep:
                self.select(keep)
                self.set_cursor(keep[0][0], 0, 0)

        return said

    def lines_menu(self) -> QMenu:
        """The line commands, over the selection (the row under the pointer
        when none), with counts in the labels; one-line items left out for
        several."""
        rows = self.selected_rows() or [self.cursor[:2]]
        sel = sorted({i for i, _v in rows})
        bgs = [p for p in rows if p[1]]
        leads = [p for p in rows if not p[1]]
        many = f" ({len(rows)} rows)" if len(rows) > 1 else ""
        lines_many = f" ({len(sel)} lines)" if len(sel) > 1 else ""
        menu = QMenu(self)

        menu.setSeparatorsCollapsible(True)

        def act(label, fn):
            menu.addAction(label).triggered.connect(
                lambda _c=False: self._edit(fn))

        n_lines = len(self.doc.lines)
        multi = len(sel) > 1
        groups = [self.doc.group(i, v) for i, v in rows]
        groups = [g for g in groups if g is not None]
        timed = any(s.timed for g in groups for s in g.syls)
        only_bg = bool(rows) and all(v for _i, v in rows)

        if only_bg:
            line, voice = rows[0]
            n_bg = len(self.doc.lines[line].bg)
            can_up, can_down = voice > 1, voice < n_bg
        else:
            can_up, can_down = sel[0] > 0, sel[-1] + 1 < n_lines

        act("Duplicate" + many, lambda: ops.duplicate_rows(self.doc, rows))
        act("Delete" + many, lambda: ops.delete_rows(self.doc, rows))
        if not multi:
            menu.addAction("Insert a line below…").triggered.connect(
                lambda _c=False: self.insert_below(sel[-1] + 1))
            menu.addAction("Insert an ad-lib below…").triggered.connect(
                lambda _c=False: self.insert_adlib_below(sel[-1]))

        menu.addSeparator()
        if multi:
            act(f"Merge these {len(sel)} lines",
                lambda: self.merge_selected(sel))

        if can_up and not multi:
            act("Move up" + many, lambda: ops.move_rows(self.doc, rows, -1))

        if can_down and not multi:
            act("Move down" + many, lambda: ops.move_rows(self.doc, rows, 1))

        menu.addSeparator()
        act("Swap main / duet" + lines_many,
            lambda: ops.swap_agents(self.doc, sel))
        menu.addSeparator()
        if timed:
            if not multi:
                act("Spread the times evenly" + many,
                    lambda: ops.spread_rows(self.doc, rows))

            act("Clear the times" + many,
                lambda: ops.clear_times(self.doc, rows))

        self._part_menu(menu, sel)
        self._repeat_item(menu, sel)
        menu.addSeparator()

        span = list(range(sel[0], sel[-1] + 1))
        keys = tuple(ops.line_key(self.doc.lines[i]) for i in span)

        if (len(sel) > 1 and all(any(k) for k in keys)
                and keys not in self.doc.parts):
            act(f"Group lines {sel[0] + 1}–{sel[-1] + 1}, to time as one"
                + ("" if sel == span else " (and the lines between)"),
                lambda: ops.make_part(self.doc, sel))

        if ops.alike_blocked(self.doc, span) is None:
            self._alike_menu(menu, span)

        if any(i in self.runs for i in sel):
            act("Ungroup", lambda: ops.drop_parts(self.doc, sel))

        menu.addSeparator()
        if bgs:
            n = f" ({len(bgs)})" if len(bgs) > 1 else ""

            act(("Make these ad-libs ordinary lines" if len(bgs) > 1
                 else "Make this ad-lib an ordinary line") + n,
                lambda: ops.adlibs_to_lines(self.doc, bgs))
            if not multi:
                act(("Give them rows of their own" if len(bgs) > 1
                     else "Give it a row of its own") + n,
                    lambda: ops.split_off_backings(self.doc, bgs))

            if any(";" in "".join(y.text for y in (self.doc.group(i, v) or
                                                   M.Group()).syls)
                   for i, v in bgs):
                act("Split at the ; into separate ad-libs" + n,
                    lambda: ops.split_backings_on(self.doc, bgs))

        if leads:
            n = f" ({len(leads)})" if len(leads) > 1 else ""

            if any(i > 0 for i, _v in leads) and not multi:
                act(("Make these lines ad-libs of the line above"
                     if len(leads) > 1
                     else "Make this line an ad-lib of the line above") + n,
                    lambda: ops.lines_to_backing(self.doc, leads, -1))

            if any(i + 1 < n_lines for i, _v in leads) and not multi:
                act(("Make them ad-libs of the line below" if len(leads) > 1
                     else "Make it an ad-lib of the line below") + n,
                    lambda: ops.lines_to_backing(self.doc, leads, 1))

        if self.menu_extra is not None:
            self.menu_extra(menu, sel)

        return menu

    def insert_below(self, at: int) -> None:
        """A new line with the line-wide box open, as the ribbon's Insert; an
        abandoned line goes away again."""
        self.will_edit.emit()

        said = ops.insert_line(self.doc, at, PLACEHOLDER)

        self.edited.emit(said or "")
        if not said:
            return

        self.set_cursor(at, 0, 0)
        self.edit_line(at)

    def insert_adlib_below(self, line: int) -> None:
        """A new ad-lib on this line, with the box open across it, as Insert."""
        self.will_edit.emit()

        said = ops.insert_adlib(self.doc, line, PLACEHOLDER)

        self.edited.emit(said or "")
        if not said:
            return

        voice = len(self.doc.lines[line].bg)

        self.set_cursor(line, voice, 0)
        self.edit_line(line, voice)

    def _edit(self, fn, word: bool = False) -> None:
        self.will_edit.emit()

        said = fn()

        if said:
            self.edited.emit(said)
            if word:
                self.word_changed.emit(*self.cursor)
        else:
            self.edited.emit("")

    def merge_syllable(self, line: int, voice: int, k: int) -> str | None:
        """Merge syllable k with the next; inside a word, offer the same merge
        on every copy of the word cut the same way."""
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls) - 1:
            return None

        inside = g.syls[k].part
        w, run = next((n, r) for n, r in enumerate(g.words()) if k in r)
        old = [g.syls[i].text for i in run]
        said = ops.merge_syllables(self.doc, line, voice, k, k + 1)

        if said and inside:
            said += self._merge_copies([(line, voice, w, old)])

        return said

    def merge_words(self, picks) -> str | None:
        """ops.merge_words, then the same offer for the other copies."""
        done = []

        for line, voice, w in picks:
            g = self.doc.group(line, voice)
            runs = g.words() if g is not None else []

            if 0 <= w < len(runs) and len(runs[w]) > 1:
                done.append((line, voice, w, [g.syls[i].text for i in runs[w]]))

        said = ops.merge_words(self.doc, picks)

        if said:
            said += self._merge_copies(done)

        return said

    def _merge_copies(self, done) -> str:
        """Ask once whether the other copies of these merged words, cut as they
        were before, are merged too; does it on yes. (line, voice, word, old
        pieces) each. Returns the note to add to the status line."""

        def at(line, voice, w):
            g = self.doc.group(line, voice)
            runs = g.words() if g is not None else []

            return runs[w] if 0 <= w < len(runs) else None

        here = {(ln, v, at(ln, v, w)[0]) for ln, v, w, _o in done
                if at(ln, v, w)}
        jobs, seen = [], set()

        for line, voice, w, old in done:
            key = ops._bare_key(old)
            run = at(line, voice, w)

            if key is None or key in seen or not run:
                continue

            seen.add(key)

            n = len(ops.copies_cut_as(self.doc, old, here))

            if n:
                g = self.doc.group(line, voice)

                jobs.append((old, g.word_text(run),
                             [g.syls[i].text for i in run], n))

        if not jobs:
            return ""

        total = sum(j[3] for j in jobs)

        if len(jobs) == 1:
            old, _word, new, n = jobs[0]
            ask = (f"“{''.join(old)}” is cut as {'|'.join(old)} "
                   f"{n} more time{'s' if n > 1 else ''} in this song.\n\n"
                   f"Merge {'them all' if n > 1 else 'it'} into "
                   f"{'|'.join(new)} too?")
        else:
            ask = (f"These words are cut the same way {total} more times "
                   "in this song.\n\nMerge all of them too?")

        box = QMessageBox(self)

        box.finished.connect(box.deleteLater)
        box.setWindowTitle("Merge every copy?")
        box.setText(ask)

        every = box.addButton("Merge all", QMessageBox.ButtonRole.YesRole)
        one = box.addButton("Only this one", QMessageBox.ButtonRole.NoRole)

        box.setDefaultButton(every)
        box.setEscapeButton(one)
        box.exec()
        if box.clickedButton() is not every:
            return ""

        n = 0

        for old, word, new, _n in jobs:
            only = set(ops.copies_cut_as(self.doc, old, here))

            n += ops.split_everywhere(self.doc, word, new, only=only)

        return f", and {n} more like it" if n else ""

    def _edit_current(self) -> None:
        line, voice, k = self.cursor
        row = self.row_of(line, voice)

        if row is not None:
            self.edit_chip(row, k)

    @staticmethod
    def _cjk_piece(g, run, k) -> bool:
        """Whether syllable k is one piece of an unspaced CJK run -- where
        "the word" is the whole line, so a split works on the piece."""
        return len(run) > 1 and bool(SL.CJK.search(g.syls[k].text))

    def _split_prompt(self, line: int, voice: int, k: int):
        """Ask where the word comes apart by pointing at it: any number of
        cuts, applied to every copy in the song by default and kept."""
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls):
            return None

        run = next((r for r in g.words() if k in r), None)

        if not run:
            return None

        piece = self._cjk_piece(g, run, k)
        was = [] if piece else [copy.copy(g.syls[i]) for i in run]

        if len(run) > 1 and not piece:
            ops.merge_syllables(self.doc, line, voice, run[0], run[-1])

            run = [run[0]]

        if not piece:
            k = run[0]

        word = g.syls[k].text

        if len(word) < 2:
            return None

        ways = ["|".join(w) for w in SY.ways_for(word)]
        guess, at = [], 0
        ask = self.split_args() if self.split_args else {}

        for bit in SY.split(word, japanese=ops.japanese(self.doc),
                            **ask)[:-1]:
            at += len(bit)
            guess.append(at)

        dlg = SplitDialogue(word, cuts=guess, everywhere=bool(
            K.config().get("split_everywhere", True)), parent=self,
            ways=ways, offers=SY.offers(word, ask.get("lang", SY.DEFAULT_LANG),
                                        ask.get("method", "")))

        dlg.finished.connect(dlg.deleteLater)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            if len(was) > 1:
                g.syls[k:k + 1] = was       # cancelled: as it was, times too

            return None

        K.remember(split_everywhere=dlg.everywhere.isChecked())

        self.split_also = bool(ways) and dlg.also.isChecked()
        pieces = dlg.pieces()

        if len(was) > 1 and [y.text for y in was] == pieces:
            g.syls[k:k + 1] = was           # the same cut: nothing moves
            said = f"{'|'.join(pieces)} already split that way"
        elif not dlg.cuts():
            # Every cut taken away: the word stays whole (merged above), and
            # its copies are made whole too below -- not put back as it was.
            if len(was) < 2:
                return None

            said = f"{word.strip()} is one piece again"
        else:
            said = ops.split_at(self.doc, line, voice, k, dlg.cuts())

            if said is None and len(was) > 1:
                g.syls[k:k + 1] = was
            elif said is not None and len(was) > 1:
                ops.keep_times(g, k, was)

        if said is None:
            return None

        if dlg.everywhere.isChecked():
            if piece:
                n = ops.split_piece_everywhere(self.doc, word, pieces,
                                               skip=(line, voice, k))
            else:
                n = ops.split_everywhere(self.doc, word, pieces,
                                         skip=(line, voice, k))

            if n:
                said += f", and {n} more like it"

        return said
