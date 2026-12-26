"""The edit buttons."""

from __future__ import annotations

from PyQt6.QtWidgets import QDialog

from .. import keys as K, model as M, ops
from ..splits import splits_ui as SU
from viewer.event_log import _flog_caller
from .common import _flog, _freed
from .offset_window import OffsetWindow
from .split_window import SplitWindow


class Editing:
    """The edit buttons."""

    # -------------------------------------------------------------- editing
    def _cursor_word(self):
        """(line, voice, syllable, word) for wherever the cursor is."""
        i, v, k = self.list.cursor
        g = self.doc.group(i, v)

        if g is None or not 0 <= k < len(g.syls):
            return None

        for w, run in enumerate(g.words()):
            if k in run:
                return i, v, k, w

        return None

    def b_split_line(self) -> None:
        got = self._cursor_word()

        if not got:
            self.say("click a word first")
            return

        i, _v, _k, w = got

        self.push_undo()
        self.do(ops.split_line(self.doc, i, w))

    def b_merge_lines(self) -> None:
        """Run the selected lines together, each unbroken run of them: not
        from the first to the last, which would take in lines nobody picked."""
        sel = self.selected()

        if len(sel) < 2:
            self.say("select two or more lines (ctrl or shift-click)")
            return

        self.push_undo()
        self.do(self.list.merge_selected(sel))

    def b_duplicate(self) -> None:
        self.push_undo()
        self.do(ops.duplicate_rows(self.doc, self.list.selected_rows()
                                   or [self.list.cursor[:2]]))

    def b_delete(self) -> None:
        """Delete what is selected: a syllable, the words, else the rows."""
        self.push_undo()

        one = self.list.picked_syllable()

        if one:
            self.list.word_sel = set()

            self.do(ops.delete_syllables(self.doc, *one, one[2]))
            return

        words = self.list.selected_words()

        if words:
            self.list.word_sel = set()

            self.do(ops.delete_words(self.doc, words))
            return

        self.do(ops.delete_rows(self.doc, self.list.selected_rows()
                                or [self.list.cursor[:2]]))

    def b_insert(self) -> None:
        """A new line, with the cursor already in it waiting for the words. The
        list does it, so that this and the right-click menu stay the same."""
        sel = self.selected()

        self.list.insert_below((sel[-1] + 1) if sel else len(self.doc.lines))

    def b_move(self, delta: int) -> None:
        """Up and down (among neighbours for a backing voice); the moved lines
        stay selected and the cursor goes with them."""
        rows = self.list.selected_rows() or [self.list.cursor[:2]]

        self.push_undo()
        if rows and all(v for _i, v in rows):
            self.do(ops.move_rows(self.doc, rows, delta))
            return

        lines = sorted({i for i, _v in rows})
        said = ops.move_rows(self.doc, rows, delta)

        if said:
            moved = {i + delta for i in lines}

            self.list.select(sorted(moved))

            i, v, k = self.list.cursor

            if i in lines:
                self.list.set_cursor(i + delta, v, k, reveal=True)

        self.do(said)

    @staticmethod
    def split_learn() -> bool:
        """Whether a split corrected or made by hand is written down for the
        word -- the automatic split's "Remember corrections"."""
        return bool(K.config().get("split_learn", True))

    def split_settings(self) -> tuple[str, str, bool]:
        """The rule, the language and whether to re-split: the song's own
        language, else the one last picked."""
        from .. import syllables as SY

        got = K.config()

        return (str(got.get("split_method") or "learned"),
                str(self._song_lang() or got.get("split_lang") or SY.DEFAULT_LANG),
                bool(got.get("split_resplit", False)))

    def split_args(self) -> dict:
        """The split settings, as kwargs for ops.cut_syllable."""
        method, lang, _again = self.split_settings()

        return {"method": method, "lang": lang, "unit": self.split_unit()}

    def auto_split_args(self, line: int | None = None):
        """What to cut a typed word with, or None when the setting is off --
        or, with "only after Auto split", when that has not cut this line."""
        got = K.config()

        # "…only after Auto split" narrows "Split words as I type them"; on
        # its own it splits nothing.
        if not got.get("split_auto", True):
            return None

        if got.get("split_auto_after", True) and not self._auto_split_used(line):
            return None

        return self.split_args()

    def _auto_split_used(self, line: int | None) -> bool:
        """Whether Auto split has cut this line (any line, with None) in the
        song open now: the whole song counts for lines added later too."""
        gen, whole, uids = self._auto_split_mark

        if gen != self._song_gen:
            return False

        if whole:
            return True

        if line is None:
            return bool(uids)

        return (0 <= line < len(self.doc.lines)
                and self.doc.lines[line].uid in uids)

    def _mark_syllabify(self, lines: set) -> None:
        """Syllabify counts as Auto split of the whole song only when it cut
        most of the lines."""
        n = len(self.doc.lines)

        if n and sum(1 for i in lines if 0 <= i < n) * 2 > n:
            self._mark_auto_split(None)

    def _mark_auto_split(self, lines) -> None:
        gen, whole, uids = self._auto_split_mark

        if gen != self._song_gen:
            whole, uids = False, set()

        if lines is None:
            whole = True
        else:
            uids = uids | {self.doc.lines[i].uid for i in lines
                           if 0 <= i < len(self.doc.lines)}

        self._auto_split_mark = (self._song_gen, whole, uids)

    @staticmethod
    def split_unit() -> str:
        """How a script that is not the Latin alphabet is cut: "syllable",
        "mora" or "word" -- see syllables.UNITS."""
        got = str(K.config().get("split_unit") or "syllable")

        return got if got in ("syllable", "mora", "word") else "syllable"

    def _song_lang(self) -> str:
        """The song's own language as one of syllables.languages(), "" where
        neither the song nor its words say, or none of those is it."""
        from .. import syllables as SY

        want = M.language(self.doc).replace("-", "_").lower()

        if want == "en":
            return SY.DEFAULT_LANG      # pyphen's bare "en" is British

        have = SY.languages()
        short = want.split("_")[0]

        for name in filter(None, (want, short, "nb" if short == "no" else "")):
            for cand in have:
                if cand.lower() == name or cand.lower().startswith(name + "_"):
                    return cand

        return ""

    def _lang(self) -> str:
        """The language to cut this song's words by; English when unknown."""
        from .. import syllables as SY

        return self._song_lang() or SY.DEFAULT_LANG

    def b_syllabify(self, lines=None, method=None, lang=None,
                    resplit=None, unit=None, dialogue=False) -> None:
        want_m, want_l, want_r = self.split_settings()
        method = method or want_m
        lang = lang or want_l
        resplit = want_r if resplit is None else resplit
        unit = unit or self.split_unit()
        picked = self._picked_words() if lines is None else []

        if picked:
            groups = ops._by_group(self.doc, picked)
            asked = [w for (i, v), words in groups.items()
                     for w in ops.words_to_cut(self.doc, i, v, words, resplit, lang)]

            if not SU.ask_ways(self, asked, lang):
                return

            self.push_undo()

            done = 0

            for (i, v), words in groups.items():
                if ops.syllabify(self.doc, i, v, words, method=method,
                                 lang=lang, resplit=resplit, unit=unit):
                    done += 1

            self._mark_syllabify({i for i, _v in groups})
            self.do(f"cut the selected words in {done} voice(s)"
                    if done else None)
            return

        sel = lines if lines is not None else (
            self.selected() or [self.list.cursor[0]])
        asked = [w for i in sel if 0 <= i < len(self.doc.lines)
                 for v in range(len(self.doc.lines[i].groups()))
                 for w in ops.words_to_cut(self.doc, i, v, None, resplit, lang)]

        if not SU.ask_ways(self, asked, lang):
            return

        self.push_undo()

        done = 0

        for i in sel:
            if not 0 <= i < len(self.doc.lines):
                continue

            for v in range(len(self.doc.lines[i].groups())):
                if ops.syllabify(self.doc, i, v, method=method, lang=lang,
                                 resplit=resplit, unit=unit):
                    done += 1

        if dialogue:
            self._mark_auto_split(None if len(sel) == len(self.doc.lines)
                                  else sel)
        else:
            self._mark_syllabify(set(sel))

        self.do(f"split {done} voice(s) across {len(sel)} line(s)"
                if done else None)

    def split_dialogue(self) -> None:
        """Choose the rule, see what it would do, then do it."""
        dlg = SplitWindow(self)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        rule, lang, again, unit = (dlg.rule(), dlg.langs.code(),
                                   dlg.again.isChecked(), dlg.unit())

        K.remember(split_method=rule, split_lang=lang, split_resplit=again,
                   split_unit=unit)
        self.b_syllabify(dlg.scope(), rule, lang, again, unit, dialogue=True)

    def remember_word(self, line: int, voice: int, syl: int) -> None:
        """Keep how this word was split: for this song, and for later ones once
        a second song has the same split. A word taken back apart or undone is
        forgotten again."""
        from .. import syllables as SY

        g = self.doc.group(line, voice)

        if g is None or not 0 <= syl < len(g.syls):
            return

        run = next((r for r in g.words() if syl in r), None)

        if not run:
            return

        word = g.word_text(run)
        pieces = [g.syls[i].text for i in run]
        self._last_word = (line, voice, run[0])
        also, self.list.split_also = getattr(self.list, "split_also",
                                             False), False

        def this_song() -> None:
            # Held rather than dropped, so Syllabify and the automatic split
            # answer the same way for the rest of the song.
            low = [x.lower() for x in pieces]
            ways = [w for w in SY.ways_for(word)
                    if [x.lower() for x in w] != low]

            SY.hold(word, ways + [pieces] if also else [pieces] + ways)

        if not self.split_learn():
            # Remember corrections is off: the split is this song's alone, and
            # nothing in the store is added to or taken away.
            if len(pieces) > 1:
                this_song()
            else:
                SY.let_go(word)

            return

        song = self._song_name()

        if len(pieces) > 1:
            if SY.is_accepted(word, pieces):
                return

            if not SY.made_twice(word, pieces, song):
                this_song()
                self.say(f"for this song: {word} → {'|'.join(pieces)} "
                         f"(kept once another song has it too)")
                return

            SY.let_go(word)

            if also:
                if SY.add_also(word, pieces):
                    self.say(f"remembered: {word} → {'|'.join(pieces)}, "
                             f"as well as the usual way")
            elif SY.remember_split(word, pieces):
                self.say(f"remembered: {word} → {'|'.join(pieces)}")
        elif SY.let_go(word):
            SY.forget_once(word, song)
        elif SY.forget_split(word):
            self.say(f"forgotten: {word} is one piece again")

    def b_split_word(self) -> None:
        i, v, k = self.list.cursor

        self.push_undo()
        self.do(self.list._split_prompt(i, v, k))
        self.remember_word(i, v, k)

    def b_absorb_marks(self) -> None:
        """Whole song, not the selection: it is a repair, not an edit."""
        self.push_undo()
        self.do(ops.absorb_marks(self.doc)
                or "no marks standing on their own")

    def _picked_words(self) -> list:
        """The selected words when more than one, else nothing (one word is the
        cursor's job)."""
        got = self.list.selected_words()

        return got if len(got) > 1 else []

    def b_join(self) -> None:
        picked = self._picked_words()

        if picked:
            self.push_undo()
            self.do(ops.join_run(self.doc, picked))
            return

        got = self._cursor_word()

        if not got:
            return

        i, v, k, w = got

        self.push_undo()
        self.do(ops.join_words(self.doc, i, v, w))
        self.remember_word(i, v, k)

    def b_join_one(self) -> None:
        glued: list[str] = []
        picked = self._picked_words()

        if picked:
            self.push_undo()
            self.do(ops.join_run_as_one(self.doc, picked, note=glued.extend))
            self.keep_whole(glued)
            return

        got = self._cursor_word()

        if not got:
            return

        i, v, _k, w = got

        self.push_undo()
        self.do(ops.join_as_one(self.doc, i, v, w, note=glued.extend))
        self.keep_whole(glued)

    def keep_whole(self, phrases: list[str]) -> None:
        """Keep these phrases from being cut up by the automatic split (a kept
        one-piece split), carried to the next song."""
        from .. import syllables as SY

        if not self.split_learn():
            for p in phrases:
                SY.hold(p, [[p]])

            return

        kept = [p for p in phrases if SY.remember_split(p, [p])]

        if kept:
            self.say(f"sung as one: {kept[0]}"
                     + (f" (+{len(kept) - 1} more)" if len(kept) > 1 else "")
                     + " — remembered, so the automatic split leaves it")

    def b_end_word(self) -> None:
        picked = self._picked_words()

        if picked:
            self.push_undo()
            self.do(ops.break_words(self.doc, picked))
            return

        i, v, k = self.list.cursor

        self.push_undo()
        self.do(ops.end_word(self.doc, i, v, k))
        self.remember_word(i, v, k)

    def b_merge_syls(self) -> None:
        picked = self._picked_words()

        if picked:
            self.push_undo()
            self.do(self.list.merge_words(picked))
            return

        i, v, k = self.list.cursor

        self.push_undo()
        self.do(self.list.merge_syllable(i, v, k))
        self.remember_word(i, v, k)

    def b_flip_agent(self) -> None:
        sel = self.selected()

        if not sel:
            return

        now = self.doc.lines[sel[0]].agent

        self.push_undo()
        self.do(ops.set_agent(self.doc, sel, "v2" if now == "v1" else "v1"))

    def b_to_bg(self) -> None:
        i, v, k = self.list.cursor

        if v != 0:
            self.say("that is already a backing vocal")
            return

        g = self.doc.group(i, 0)

        if g is None:
            return

        self.push_undo()
        self.do(ops.to_background(self.doc, i, k, len(g.syls) - 1))

    def b_to_lead(self) -> None:
        rows = self.list.selected_rows() or [self.list.cursor[:2]]

        self.push_undo()
        self.do(ops.to_leads(self.doc, rows))

    def b_spread(self) -> None:
        """Every selected row, not the one the cursor is in."""
        rows = self.list.selected_rows() or [self.list.cursor[:2]]

        self.push_undo()
        self.do(ops.spread_rows(self.doc, rows))

    def b_shift(self, delta: float) -> None:
        sel = self.list.selected_rows() or [self.list.cursor[:2]]

        self.push_undo()
        self.do(ops.shift(self.doc, sel, delta), structural=False)

    def b_offset(self) -> None:
        """Shift the selection (or every line) by a typed or a measured amount."""
        dlg = _freed(OffsetWindow(self))

        if not dlg.ask():
            return

        rows, delta, warp = dlg.rows or range(len(self.doc.lines)), dlg.shift(), dlg.warp()

        if warp:
            self.push_undo()
            self.do(ops.warp(self.doc, rows, float(warp["scale"]), delta), structural=False)
        elif delta:
            self.push_undo()
            self.do(ops.shift(self.doc, rows, delta), structural=False)

    def b_nudge_syl(self, delta: float) -> None:
        i, v, k = self.list.cursor
        g = self.doc.group(i, v)

        if g is None or not 0 <= k < len(g.syls) or not g.syls[k].timed:
            return

        s = g.syls[k]

        self.push_undo()
        self.do(ops.set_time(self.doc, i, v, k, s.start + delta,
                             (s.end or s.start) + delta), structural=False)

    def b_clear(self) -> None:
        self.push_undo()
        self.do(ops.clear_times(self.doc, self.list.selected_rows()
                                or [self.list.cursor[:2]]))

    def b_snap(self) -> None:
        self.push_undo()
        self.do(ops.snap_line_ends(self.doc))

    def seek(self, t: float) -> None:
        _flog("seek", to=round(t, 3), was=round(self.player.position(), 3),
              caller=_flog_caller())

        self._word_stop = None

        self.word_player.stop()
        self.player.seek(t)

        self.wave.pos = t

        self.wave.update()

    def toggle(self) -> None:
        if self.wave.scrub_at is not None:
            # Not under a scrub: the playhead is the pointer's until let go.
            self.say("let go of the playhead to play")
            return

        self._word_stop = None

        self.word_player.stop()
        self.player.toggle()
