"""Readings: shown, filled in and fetched."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QMessageBox, QPushButton, QStyledItemDelegate,
    QVBoxLayout,
)

import lyric_doc as SL
from .. import model as M, ops, settings
from ..widgets import theme as T
from ..start import _reason, GeniusRomanFind
from .common import _freed


class TallRows(QStyledItemDelegate):
    """Rows of several lines, shown whole. Qt takes a next line to be as tall as the last one and
    leaves it out where that does not fit: under Japanese, whose font is taller, it always was."""

    def sizeHint(self, option, index):                    # noqa: N802 (Qt name)
        size = super().sizeHint(option, index)
        plain = option.fontMetrics.lineSpacing() * (str(index.data() or "").count("\n") + 1)

        size.setHeight(size.height() + max(0, size.height() - plain))
        return size


class Romanising:
    """Readings: shown, filled in and fetched."""

    # -------------------------------------------------------- romanisation
    def _doc_japanese(self) -> bool:
        """Whether the song is Japanese; kept until its words or its language
        change, since every tap asks and the answer reads every syllable."""
        meta = self.doc.meta
        now = (M.shape_rev(), meta.get("LanguageISO2"), meta.get("Language"))
        got = getattr(self, "_japanese_of", None)

        if got is None or got[0] is not self.doc or got[1] != now:
            got = self._japanese_of = (
                self.doc, now, bool(self.doc.lines) and ops.japanese(self.doc))

        return got[2]

    def _roman_look(self) -> None:
        """Hand the romanisation settings to the widgets that draw them."""
        self.list.roman_show = bool(settings.roman("roman_show"))
        self.list.roman_detail = str(settings.roman("roman_detail"))
        self.wave.roman_only = bool(settings.roman("roman_wave"))

        self.list.relayout(force=True)
        self.wave.update()

    def _roman_count(self) -> str:
        key = (settings.roman("roman_show"), settings.roman("roman_detail"))
        got = getattr(self, "_roman_said", None)

        if got is not None and got[0] is self.doc and got[1:3] == (
                M.shape_rev(), key):
            return got[3]       # readings are text: times leave this alone

        said = self._roman_count_now()
        self._roman_said = (self.doc, M.shape_rev(), key, said)

        return said

    def _roman_count_now(self) -> str:
        if not settings.roman("roman_show") or not ops.needs_roman(self.doc):
            return ""

        have, want = ops.roman_count(self.doc)

        if settings.roman("roman_detail") == "per line":
            lines = [g for ln in self.doc.lines for g in ln.groups()
                     if SL.needs_roman(g.text())]
            done = sum(1 for g in lines if g.roman_text())

            return f"  ·  {done} of {len(lines)} lines romanised"

        return f"  ·  {have} of {want} syllables romanised" if want else ""

    def _roman_typed(self, line: int, voice: int, syl: int, text: str) -> None:
        """A reading typed into the list: -1 as `syl` is the whole line's."""
        self.push_undo()

        said = (ops.set_line_roman(self.doc, line, voice, text,
                                   settings.roman("roman_detail") == "per line")
                if syl < 0
                else ops.set_roman(self.doc, line, voice, syl, text))

        self.do(said)

    def b_roman_show(self) -> None:
        on = not settings.roman("roman_show")

        self.apply_settings(self._keep(roman_show=on))
        self.say("romanisation shown under the words" if on
                 else "romanisation hidden")

    def b_roman_fill(self) -> None:
        if not ops.needs_roman(self.doc):
            self.say("nothing in this lyric needs a reading")
            return

        self.push_undo()

        said = ops.fill_roman(self.doc, settings.roman("roman_detail"),
                              settings.roman("roman_particles"))

        if said is None:
            self.do(None)               # nothing changed: no undo step

            words = [s.text for ln in self.doc.lines for g in ln.groups()
                     for s in g.syls]

            self.say("every syllable already has a reading" if
                     SL.can_read(words, ops.japanese(self.doc)) else
                     "the romaniser for this script is not installed — "
                     "pykakasi for Japanese, pypinyin for Chinese")
            return

        self.do(said)

    def b_roman_clear(self) -> None:
        if not any(g.roman or any(s.roman for s in g.syls)
                   for ln in self.doc.lines for g in ln.groups()):
            self.say("there is no romanisation to take off")
            return

        if self.classic():
            ok = QMessageBox.question(
                self, "Clear romanisation?",
                "Take every reading off the lyric — the ones you typed "
                "too?") == QMessageBox.StandardButton.Yes

            if not ok:
                return

        self.push_undo()
        self.do(ops.clear_roman(self.doc))

    def b_roman_genius(self) -> None:
        """Genius' romanised lyric lined up with these words (as the player
        does), every change listed first, existing readings offered as
        corrections."""
        from words import genius_roman as GR
        from viewer.config import load_token

        token = load_token()
        title = str(self.doc.meta.get("Title") or self.player.title() or "")
        artist = str(self.doc.meta.get("Artist") or self.player.artist() or "")

        if not token:
            self.say("From Genius needs a Genius access token — set one in Mild "
                     "Lyrics' Settings ▸ Romanisation")
            return

        ja = ops.japanese(self.doc)
        # Every line is aligned, the English ones as themselves: Genius writes
        # "Unhappy? Nayameru…" as one line, and only a line of ours can take
        # its "Unhappy?" back off the Japanese one.
        rows = [(i, v, g) for i, ln in enumerate(self.doc.lines)
                for v, g in enumerate(ln.groups()) if g.text().strip()]

        if not any(SL.needs_roman(g.text()) for _i, _v, g in rows):
            self.say("nothing in this lyric needs a reading")
            return

        ours = [ops.line_reading(g, ja) or g.text() for _i, _v, g in rows]
        song = self._song_gen
        dlg = _freed(GeniusRomanFind(self, f"{title} {artist}".strip(), token))

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        how, what = dlg.choice()

        if how == "auto" and not title:
            self.say("finding it automatically needs the song's title — Song "
                     "info… first, or search for it")
            return

        def fetch(say):
            if how == "link":
                say("reading the Genius page…")

                sid = GR.song_from_link(what, token=token)

                if not sid:
                    raise RuntimeError("that link is not a Genius song page")

                return GR.romanisation_of(token, sid)

            if how == "hit":
                say("reading the Genius page…")
                return GR.romanisation_of(token, what.get("id"))

            say("looking for a romanised lyric on Genius…")
            return GR.find_romanisation(token, title, artist)

        def job(say):
            # Aligned here, off the GUI thread: up to 1.3s on a long song.
            res = fetch(say)

            if not res:
                return res

            lines, hit = res

            return lines, hit, GR.align(
                ours, lines, asides={n for n, r in enumerate(rows) if r[1]})

        def got(res, err):
            if (err or not res) and GR.site_shut():
                # Not "has none": the pages were never read. Only time lets
                # the script past Cloudflare's check, so no browser is opened.
                self.say(f"{GR.CHALLENGE} — Genius' pages are left alone for "
                         f"{GR.SHUT_FOR // 60} minutes; try again after that")
                return

            if err or not res:
                self.say(f"Genius has no romanised lyric for this song"
                         f"{' — ' + _reason(err) if err else ''}")
                return

            if self._song_gen != song:
                return                  # another song was opened meanwhile

            _lines, hit, mapping = res
            change = []

            for n, text in sorted(mapping.items()):
                if not SL.needs_roman(rows[n][2].text()):
                    continue

                text = ops.sung_reading(rows[n][2], text, ours[n])

                if not text:
                    continue

                was = rows[n][2].roman_text()

                if was and ops.reading_key(was) == ops.reading_key(text):
                    continue

                change.append((rows[n], text, was))

            if not change:
                self.say(f"Genius' “{hit.get('full_title', 'romanisation')}” "
                         f"agrees with every reading already here")
                return

            picked = self._pick_readings(hit.get("full_title", "Genius"),
                                         change)

            if not picked:
                return

            self.push_undo()

            new = fixed = 0

            for (i, v, _g), text, was in picked:
                done = bool(ops.correct_reading(self.doc, i, v, text))

                if was:
                    fixed += done
                else:
                    new += done

            self.do(", ".join(x for x in (
                f"{new} reading(s) from Genius" if new else "",
                f"{fixed} put right from Genius" if fixed else "") if x)
                or "nothing changed")

        self.run(job, got, lane="lyrics")

    def _pick_readings(self, title: str, change: list) -> list:
        """Every reading Genius would give or put right, one tick each.

        New readings and corrections both start ticked -- the corrections
        are what was asked for -- and untick whatever was typed by hand and
        should stay. Returns the ticked rows of `change`.
        """
        from PyQt6.QtWidgets import QListWidget, QListWidgetItem

        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Romanisation from Genius")
        dlg.resize(720, 520)

        box = QVBoxLayout(dlg)
        adds = sum(1 for *_x, was in change if not was)
        head = QLabel(f"{title}: {adds} line(s) with no reading yet, "
                      f"{len(change) - adds} where Genius reads it "
                      f"differently. Untick any to leave as it is.")

        head.setWordWrap(True)
        box.addWidget(head)

        lst = QListWidget()

        lst.setFont(T.font(13, 500))
        lst.setItemDelegate(TallRows(lst))
        for (_i, _v, g), text, was in change:
            label = (f"{g.text()}\n    was  {was}\n    now  {text}" if was
                     else f"{g.text()}\n    new  {text}")
            it = QListWidgetItem(label)

            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked)
            lst.addItem(it)

        box.addWidget(lst, 1)

        row = QHBoxLayout()

        for label, on in (("Tick all", True), ("Untick all", False)):
            b = QPushButton(label)

            b.setProperty("ghost", "1")
            b.clicked.connect(lambda _c=False, on=on: [
                lst.item(n).setCheckState(Qt.CheckState.Checked if on
                                          else Qt.CheckState.Unchecked)
                for n in range(lst.count())])
            row.addWidget(b)

        row.addStretch(1)
        box.addLayout(row)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                               | QDialogButtonBox.StandardButton.Cancel)
        take = btn.button(QDialogButtonBox.StandardButton.Ok)

        take.setText("Take them")
        take.setProperty("primary", "1")
        btn.accepted.connect(dlg.accept)
        btn.rejected.connect(dlg.reject)
        box.addWidget(btn)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return []

        return [c for n, c in enumerate(change)
                if lst.item(n).checkState() == Qt.CheckState.Checked]
