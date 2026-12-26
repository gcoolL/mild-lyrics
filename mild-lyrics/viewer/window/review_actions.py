"""What can be done about a finding."""

from __future__ import annotations

import re

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF
from PyQt6.QtWidgets import QApplication, QInputDialog, QMessageBox

import lyric_doc as SL
import review as RV
from ..tuning import mono
from .review_page import report_counts


class ReviewActions:
    """What can be done about a finding."""

    def review_fixes(self, at: int) -> list:
        """Which findings shown against a row can be ruled on (read off what is
        shown)."""
        if self.view == "lyrics" and not self.review_side:
            row = self.review_playing_row()
        else:
            plan, *_rest = self.review_plan(self._rev_W())
            row = plan[at]["row"] if 0 <= at < len(plan) else None

        if self.review is None or row is None:
            return []

        return [k for _lv, _kind, _says, _more, k in
                self.review.told(row, self.review_tab, self.review_level)
                if self.review.findings[k].get("fix")
                or self.review.findings[k].get("suggest")]

    def review_lang_used(self) -> str:
        """The language the report in hand was read in (its shared list)."""
        return str(getattr(self.review, "lang", "") or self.review_lang or "")

    def review_keep(self, at: int) -> None:
        """Rule that the document has this word right, in the editor's split
        store; the document is untouched."""
        rep = self.review

        if rep is None or not 0 <= at < len(rep.findings):
            return

        fix = rep.findings[at].get("fix")

        if not fix:
            return

        word, pieces = fix
        was = RV.accepted(SL.peel(word)[1])
        shown_was = RV.accepted(SL.peel(word)[1], self.review_lang_used())
        why = RV.keep_split(word, list(pieces))

        if why:
            self.toast(f"could not keep that split — {why}")
            return

        self.review_kept.append((word, was or None))

        was = shown_was[0] if shown_was else None
        self.review = self.review_at = None

        self.build_review()
        self.review_show_sel()

        shown = "·".join(pieces)

        self.toast(f"kept: {word} is cut {shown}"
                   + (f", not {'·'.join(was)}" if was else "")
                   + " — the rule follows you now, here and in the editor "
                     " (Shift+K takes it back)")

    def review_unkeep(self) -> None:
        """Take back the last split kept from this page, restoring any earlier
        one."""
        if not self.review_kept:
            self.toast("nothing kept here yet — K says a seam is right, "
                       "Shift+K takes it back")
            return

        word, was = self.review_kept.pop()

        if was:
            why = RV.keep_split("".join(was[0]), list(was[0]), also=was[1:])
            said = f"{word} is back to " + " / ".join("·".join(w) for w in was)
        else:
            why = "" if RV.forget_split(word) else "nothing was kept for it"
            said = f"{word} is back under the rule"

        if why:
            self.toast(f"could not take it back — {why}")
            return

        self.review = self.review_at = None

        self.build_review()
        self.review_show_sel()
        self.toast(said)

    def ask_text(self, title: str, label: str, text: str = "") -> tuple:
        """(answer, ok) from a one-line question. Its own method so the
        review's keys can be driven without a dialogue on screen."""
        return QInputDialog.getText(self, title, label, text=text)

    def ask_item(self, title: str, label: str, items: list, at: int = 0) -> tuple:
        return QInputDialog.getItem(self, title, label, items, at, False)

    def ask_yes(self, title: str, text: str) -> bool:
        return QMessageBox.question(
            self, title, text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes) == QMessageBox.StandardButton.Yes

    def review_correct(self, at: int) -> None:
        """Type how a word is split (starting from the sung rule), kept as an
        editor correction."""
        rep = self.review

        if rep is None or not 0 <= at < len(rep.findings):
            return

        f = rep.findings[at]
        fix, suggest = f.get("fix"), f.get("suggest")
        word = (fix[0] if fix else "".join(suggest or [])).strip()

        if not word:
            return

        was = RV.accepted(SL.peel(word)[1])
        head, core, _tail = SL.peel(word)
        kept = []

        # Starts from your ways, else the shared list's; Shift+K restores
        # only yours (`was`), so a shared way is never written down by undo.
        for bits in RV.accepted(core, self.review_lang_used()):
            if sum(map(len, bits)) != len(core):
                continue

            out, at = [], len(head)

            for b in bits:
                out.append(word[at:at + len(b)])
                at += len(b)

            out[0] = word[:len(head)] + out[0]

            out[-1] += word[at:]
            kept.append(RV.SEAM.join(out))

        start = (" / ".join(kept) if kept else
                 RV.SEAM.join(suggest or (fix[1] if fix else [word])))
        has = (f" The file has {RV.SEAM.join(fix[1])}." if fix else "")
        text, ok = self.ask_text(
            "Correct the split",
            f"How is \"{word}\" sung? Put | between the syllables; "
            f"no | means not split. More than one way is right? Put / "
            f"between them, the usual one first.{has}", start)
        self._rev_hand_until = mono() + 4.0
        self._rev_fresh = False

        if not ok:
            return

        ways, bad = RV.parse_ways(word, text)

        if bad:
            self.toast(f"“{bad}” does not spell \"{word}\" — "
                       f"nothing was kept")
            return

        if not ways:
            return

        why = RV.keep_split(word, ways[0], also=ways[1:])

        if why:
            self.toast(f"could not keep that split — {why}")
            return

        self.review_kept.append((word, was or None))

        self.review = self.review_at = None

        self.build_review()
        self.review_show_sel()
        self.toast(f"kept: {' / '.join(RV.SEAM.join(w) for w in ways)} — here, "
                   f"in the editor and from now on (Shift+K takes it back)")

    def _review_row(self):
        """The row the review keys act on: the selected one on the page or
        in the sidebar, and the line being sung under the marks alone."""
        if self.view == "lyrics" and not self.review_side:
            return self.review_playing_row()

        plan, *_rest = self.review_plan(self._rev_W())

        if self.review is None or not 0 <= self.review_sel < len(plan):
            return None

        return plan[self.review_sel]["row"]

    def review_playing_row(self):
        """The lead row being sung now, or the last one to have started."""
        rep = self.review

        if rep is None:
            return None

        pos = self.position() - self.track_offset()
        got = None

        for row in rep.rows:
            first = row.first()

            if row.kind == "lead" and first is not None and first <= pos + 0.05:
                if got is None or first >= got.first():
                    got = row

        return got

    def _review_target(self):
        """(row, finding) the target row's first listed finding, or None."""
        rep = self.review
        row = self._review_row()

        if rep is None or row is None:
            return None

        told = rep.told(row, self.review_tab, self.review_level)

        return (row, rep.findings[told[0][4]]) if told else (row, None)

    def review_ignore(self, how: str) -> None:
        """Hide a finding: `one`, every finding of its `kind`, or a whole
        `level`; U undoes the latest."""
        got = self._review_target()

        if not got or got[1] is None:
            self.toast("nothing on this line to ignore")
            return

        row, f = got

        if how == "one":
            rule = {"song": self.clock.tid or "", "kind": f["kind"],
                    "text": RV.line_key(row), "says": f["says"]}
            said = "ignored here"
        elif how == "same":
            rule = {"kind": f["kind"], "shape": RV.shape(f["says"])}
            said = "ignoring every one that says the same"
        elif how == "kind":
            rule = {"kind": f["kind"]}
            said = f"ignoring every one like it ({f['kind']})"
        else:
            rule = {"level": f["level"]}
            said = f"ignoring everything {RV.LEVEL_NAMES.get(f['level'], f['level'])}"

        RV.ignore(rule)
        self.review_ignored.append(rule)

        self.review = self.review_at = None

        self.build_review()
        self.review_show_sel()
        self.toast(said + " — U takes it back")

    def review_unignore(self) -> None:
        if not self.review_ignored:
            self.toast("nothing ignored here yet — I ignores a finding")
            return

        RV.unignore(self.review_ignored.pop())

        self.review = self.review_at = None

        self.build_review()
        self.toast("back on the page")

    def review_flag(self) -> None:
        """Put your own flag (kept text, a weight, {word}) on the selected
        line, offering it once for lines that read the same."""
        got = self._review_target()

        if not got:
            return

        if self.song_playing():
            self.player_do("PlayPause")

        row = got[0]
        held = RV.marks()
        names = {RV.ERROR: "wrong", RV.WARN: "doubtful", RV.NOTE: "worth a look"}
        shown = [f"{t['says']}  ({names.get(t.get('level'), 'doubtful')})"
                 for t in held["templates"]] + ["New flag…",
                                                 "Remove a saved flag…"]
        pick, ok = self.ask_item("Flag this line",
                                 f"Line {row.n}: {row.text()[:60]}", shown, 0)

        if not ok:
            return

        if pick == "Remove a saved flag…":
            gone, ok = self.ask_item("Remove a saved flag",
                                     "Which one should go from the list?",
                                     shown[:-2], 0)

            if ok and gone in shown[:-2]:
                held["templates"].pop(shown.index(gone))
                RV.keep_marks(held)
                self.toast("removed from the list — flags already on lines stay")

            return

        if pick == "New flag…":
            says, ok = self.ask_text(
                "New flag", "What should it say? Anything in {braces} is "
                "asked for each time: \"{word 1} until {word 2} is off-sync\".")

            if not ok or not says.strip():
                return

            weight, ok = self.ask_item(
                "New flag", "How much does it matter?",
                ["wrong", "doubtful", "worth a look"], 1)

            if not ok:
                return

            level = {v: k for k, v in names.items()}[weight]

            held["templates"].append({"says": says.strip(), "level": level})
            RV.keep_marks(held)

            template = {"says": says.strip(), "level": level}
        else:
            template = held["templates"][shown.index(pick)]

        says = template["says"]

        for name in dict.fromkeys(re.findall(r"\{([^{}]+)\}", says)):
            word, ok = self.ask_text(says, f"{name}:")

            if not ok or not word.strip():
                return

            says = says.replace("{" + name + "}", word.strip())

        key = RV.line_key(row)
        same = [r for r in self.review.rows if r is not row
                and r.kind == "lead" and RV.line_key(r) == key]
        every = False
        asked = next((a for a in held["asked"]
                      if a.get("song") == (self.clock.tid or "")
                      and a.get("text") == key and a.get("says") == says), None)

        if same and asked is None:
            every = self.ask_yes(
                "Flag the lines that read the same?",
                f"{len(same)} other line{'s' if len(same) != 1 else ''} "
                f"read{'' if len(same) != 1 else 's'} the same. Flag "
                f"{'them' if len(same) != 1 else 'it'} too?")
            held = RV.marks()

            held["asked"].append({"song": self.clock.tid or "", "text": key,
                                  "says": says, "all": every})
            RV.keep_marks(held)
        elif asked is not None and asked.get("all"):
            self.toast("every line that reads the same already has that flag")
            return

        RV.add_flag(self.clock.tid or "", row, says, template.get("level", RV.WARN),
                    every)

        self.review = self.review_at = None

        self.build_review()
        self.review_show_sel()
        self.toast(f"flagged: {says}" + (f" — and {len(same)} more" if every else ""))

    def review_unflag(self) -> None:
        got = self._review_target()

        if not got:
            return

        row = got[0]
        key, song = RV.line_key(row), self.clock.tid or ""
        mine = [fl for fl in RV.marks()["flags"]
                if fl.get("song") == song and fl.get("text") == key
                and (fl.get("all") or fl.get("line") == row.n)]

        if not mine:
            self.toast("no flag of yours on this line")
            return

        if len(mine) > 1:
            shown = [str(fl.get("says") or "") for fl in mine]
            pick, ok = self.ask_item("Remove a flag", f"Line {row.n}",
                                     ["All of them"] + shown, 0)

            if not ok:
                return

            if pick != "All of them":
                mine = [mine[shown.index(pick)]]

        gone = sum(RV.drop_flag(fl) for fl in mine)
        self.review = self.review_at = None

        self.build_review()
        self.toast(f"took {gone} flag{'s' if gone != 1 else ''} off")

    def _paint_review_tabs(self, p, W: int, rep, gut: float, y: float) -> float:
        """The review's tab strip with each tab's count."""
        ft = self.ui_font(max(10, W * 0.0098), QFont.Weight.Bold)
        fmt = QFontMetricsF(ft)
        counts = report_counts(self)["tabs"]
        names = {"all": "Everything", "words": "Words", "splits": "Splits",
                 "sync": "Sync", "seams": "Every split"}
        self.review_tab_rects = []

        p.setFont(ft)

        x = gut

        for tab in RV.TABS:
            said = f"{names[tab]}  {counts.get(tab, 0)}"
            wide = fmt.horizontalAdvance(said) + 26
            r = QRectF(x, y, wide, fmt.height() + 12)
            on = tab == self.review_tab
            hot = r.contains(self.mouse_pos)

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 30 if on else 14 if hot else 0))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            p.setPen(QColor(234, 234, 234, 235 if on else 130))
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), said)
            self.review_tab_rects.append((tab, r))
            x += wide + 8

        return y + fmt.height() + 22

    def review_set_tab(self, tab: str) -> None:
        if tab == self.review_tab:
            return

        self.review_tab = tab
        self.review_sel, self.review_scroll_target = 0, 0.0
        self._rev_key = None

    def review_fold(self, at: int, open_=None) -> None:
        """Open or close the repeats under one entry."""
        plan, *_rest = self.review_plan(self._rev_W())

        if not plan or not 0 <= at < len(plan):
            return

        item = plan[at]

        if not item["also"]:
            return

        key = (item["row"].n, item["row"].kind)
        want = (not item["open"]) if open_ is None else bool(open_)

        if want == item["open"]:
            return

        self.review_open.add(key) if want else self.review_open.discard(key)

        self._rev_key = None

    def review_set_level(self, level: str) -> None:
        """Read one weight at a time, or all three again."""
        want = "" if level == self.review_level else level

        if want == self.review_level:
            return

        self.review_level = want
        self.review_sel, self.review_scroll_target = 0, 0.0
        self._rev_key = None

        self.toast({"error": "the things that are wrong",
                    "warn": "the doubtful things",
                    "note": "the things worth a look",
                    "": "all three weights"}[want])

    def review_move_sel(self, step: int) -> None:
        plan, *_rest = self.review_plan(self._rev_W())

        if not plan:
            return

        self.review_sel = max(0, min(len(plan) - 1, self.review_sel + step))

        self.review_show_sel()

    def review_show_sel(self) -> None:
        """Scroll far enough that the selected row is on screen, and no further."""
        plan, total, _g, _n, _t = self.review_plan(self._rev_W())

        if not plan or self.review_sel >= len(plan):
            return

        item = plan[self.review_sel]
        view_h = max(40.0, self.height() - self._rev_top - 12)

        if item["y"] < self.review_scroll_target:
            self.review_scroll_target = item["y"]
        elif item["y"] + item["h"] > self.review_scroll_target + view_h:
            self.review_scroll_target = item["y"] + item["h"] - view_h

        self.review_scroll_target = max(0.0, min(self.review_scroll_target,
                                                 max(0.0, total - view_h)))

    def review_seek(self) -> None:
        """Play the song from the line being looked at.

        The FIRST of a folded set: the others are the same words and the same
        fault later in the song, and the one somebody wants to hear is the one
        the page is showing them.
        """
        plan, *_rest = self.review_plan(self._rev_W())

        if not plan or self.review_sel >= len(plan):
            return

        at = plan[self.review_sel]["row"].first()

        if at is None:
            self.toast("that line has no time to play from")
            return

        self.jump_to_line(at)
        if not self.song_playing():
            self.player_do("PlayPause")

    def review_cycle_rule(self) -> None:
        """Hold the splits to a different rule, or to none at all."""
        i = self.REV_RULES.index(self.review_rule) if self.review_rule \
            in self.REV_RULES else 0
        self.review_rule = self.REV_RULES[(i + 1) % len(self.REV_RULES)]

        self.build_review()

        said = {"auto": "whichever rule fits the language",
                "learned": "the learned rule",
                "sung": "the sung rule", "hyphen": "hyphenation",
                "off": "splits not checked"}[self.review_rule]

        self.toast(f"splits: {said}")

    def review_cycle_lang(self) -> None:
        """Read the document as another language, for documents mis-tagged."""
        langs = RV.languages(self.body)

        if not langs:
            return

        here = self.review_lang or langs[0]
        i = langs.index(here) if here in langs else 0
        self.review_lang = langs[(i + 1) % len(langs)]

        self.build_review()
        self.toast(f"reading it as {self.review_lang}"
                   + ("  (the file's own tag)" if self.review_lang == langs[0]
                      else ""))

    def copy_review(self) -> None:
        if self.review is None or self.spicy_kept():
            return

        QApplication.clipboard().setText(self.review.as_text())
        self.toast(f"copied the review — {self.review.summary()}")

    def review_key(self, ev) -> None:
        k = ev.key()
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)

        if k in (Qt.Key.Key_Escape, Qt.Key.Key_Y):
            self.close_review()
        elif k == Qt.Key.Key_Down:
            self._rev_hand_until = mono() + 4.0
            self._rev_fresh = True

            self.review_move_sel(1)
        elif k == Qt.Key.Key_Up:
            self._rev_hand_until = mono() + 4.0
            self._rev_fresh = True

            self.review_move_sel(-1)
        elif k in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            self._rev_hand_until = mono() + 4.0
            self._rev_fresh = True

            self.review_move_sel(8 if k == Qt.Key.Key_PageDown else -8)
        elif k == Qt.Key.Key_Home:
            self._rev_hand_until = mono() + 4.0
            self._rev_fresh = True
            self.review_sel = 0

            self.review_show_sel()
        elif k == Qt.Key.Key_End:
            self._rev_hand_until = mono() + 4.0
            self._rev_fresh = True
            self.review_sel = max(0, len(self.review_plan(self._rev_W())[0]) - 1)

            self.review_show_sel()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.review_seek()
        elif k == Qt.Key.Key_Right:
            self.review_fold(self.review_sel, True)
        elif k == Qt.Key.Key_Left:
            self.review_fold(self.review_sel, False)
        elif k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            at = RV.TABS.index(self.review_tab) if self.review_tab in RV.TABS else 0
            step = -1 if k == Qt.Key.Key_Backtab or shift else 1

            self.review_set_tab(RV.TABS[(at + step) % len(RV.TABS)])
        elif k in (Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3):
            self.review_set_level(RV.LEVELS[(Qt.Key.Key_1, Qt.Key.Key_2,
                                             Qt.Key.Key_3).index(k)])
        elif k == Qt.Key.Key_0:
            self.review_set_level("")
        elif k == Qt.Key.Key_A and not shift:
            self.review_all = not self.review_all
            self.review_sel, self.review_scroll_target = 0, 0.0
            self._rev_key = None

            self.toast("every line" if self.review_all
                       else "only the lines with something to say")
        elif k == Qt.Key.Key_K and not shift:
            got = self.review_fixes(self.review_sel)

            if got and ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.review_keep(got[0])
            elif got:
                self.review_correct(got[0])
            else:
                self.toast("K corrects a split — this line has none listed; "
                           "the Every split tab lists them all")
        elif k == Qt.Key.Key_I:
            ctrl = bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier)

            self.review_ignore("kind" if ctrl and shift else "level" if ctrl
                               else "same" if shift else "one")
        elif k == Qt.Key.Key_U and not shift:
            self.review_unignore()
        elif k == Qt.Key.Key_F:
            self.review_unflag() if shift else self.review_flag()
        elif k == Qt.Key.Key_K and shift:
            self.review_unkeep()
        elif k == Qt.Key.Key_S and not shift:
            self.review_cycle_rule()
        elif k == Qt.Key.Key_L and not shift:
            self.review_cycle_lang()
        elif k == Qt.Key.Key_V and not shift:
            self.toggle_review_marks()
        elif k == Qt.Key.Key_C and not shift:
            self.copy_review()
        elif k == Qt.Key.Key_B and not shift:
            self.close_review()
            if not self.review_side:
                self.toggle_review_side()
        elif k == Qt.Key.Key_R and not shift:
            self.review = self.review_at = None

            self.build_review()
            self.toast("read again")
        else:
            self.transport_key(k, shift)

        self.update()

    def review_wheel(self, ev) -> None:
        self._rev_hand_until = mono() + 4.0
        self._rev_fresh = True

        self.review_scroll_target -= ev.angleDelta().y() * 0.8

    def review_press(self, ev) -> None:
        pos = self._rev_local(ev.position())

        for k, rect in getattr(self, "review_keep_rects", []):
            if rect.contains(pos):
                self.review_correct(k)
                self.update()
                return

        for other, rect in getattr(self, "review_also_rects", []):
            if rect.contains(pos) and other.first() is not None:
                self.jump_to_line(other.first())
                if not self.song_playing():
                    self.player_do("PlayPause")

                self.update()
                return

        for at, rect in getattr(self, "review_fold_rects", []):
            if rect.contains(pos):
                self.review_fold(at)
                self.update()
                return

        for tab, rect in getattr(self, "review_tab_rects", []):
            if rect.contains(pos):
                self.review_set_tab(tab)
                self.update()
                return

        for level, rect in getattr(self, "review_level_rects", []):
            if rect.contains(pos):
                self.review_set_level(level)
                self.update()
                return

        for i, rect in getattr(self, "review_rects", []):
            if not rect.contains(pos):
                continue

            if i == self.review_sel:
                self.review_seek()
            else:
                self.review_sel = i

            self.update()
            return

    def review_move(self, ev) -> None:
        self.last_move = mono()
        pos = self._rev_local(ev.position())
        over = any(r.contains(pos)
                   for _i, r in list(getattr(self, "review_rects", []))
                   + list(getattr(self, "review_tab_rects", []))
                   + list(getattr(self, "review_level_rects", []))
                   + list(getattr(self, "review_fold_rects", []))
                   + list(getattr(self, "review_also_rects", []))
                   + list(getattr(self, "review_keep_rects", [])))

        self.set_cursor(Qt.CursorShape.PointingHandCursor if over
                        else Qt.CursorShape.ArrowCursor)
