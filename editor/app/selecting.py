"""What is selected, in the list and on the waveform."""

from __future__ import annotations

from PyQt6.QtCore import Qt

from .. import ops


class Selecting:
    """What is selected, in the list and on the waveform."""

    # ------------------------------------------------------------ selection
    def selected(self) -> list[int]:
        return self.list.selected()

    def _selection_changed(self) -> None:
        self.wave.shown = self.list.selected_rows()

        self._mark_words()
        self.wave.update()
        self.collab.moved()

    def _mark_words(self) -> None:
        """Tell the strip which syllables belong to the picked words, so a
        run picked in the lyric is picked on the strip as well -- and can be
        dragged there as one."""
        got = set()
        picks = self.list.selected_words()

        if len(picks) > 1:
            for line, voice, w in picks:
                g = self.doc.group(line, voice)
                runs = g.words() if g is not None else []

                if 0 <= w < len(runs):
                    got.update((line, voice, k) for k in runs[w])

        self.wave.chosen = got

    def _wave_picked(self, i: int, v: int, k: int) -> None:
        """A block pressed on the strip: the same choosing as in the lyric.

        Ctrl adds the word to the words picked or takes it away; a press on
        a word already among several keeps them all, since that is how a run
        is picked up to drag; anything else picks the one word.
        """
        w = self.list.word_at(i, v, k)
        sel = self.list.word_sel

        if w is not None:
            if self.wave.press_mods & Qt.KeyboardModifier.ControlModifier:
                self.list.word_sel = sel ^ {w}
                self.list._word_anchor = w
            elif not (w in sel and len(sel) > 1):
                self.list.word_sel = {w}
                self.list._word_anchor = w

        # Not centred on the word: the strip moving under a press is what
        # threw a drag off.
        self._wave_pick = True

        try:
            self.list.set_cursor(i, v, k)
        finally:
            self._wave_pick = False

        self._mark_words()
        self.list.viewport().update()
        self.wave.update()

    def _cursor_moved(self, i: int, v: int, k: int) -> None:
        self.collab.moved()
        self._mark_words()
        self._tap_hint()

        self.wave.cursor = (i, v, k)
        s = self.doc.group(i, v).syls[k] if self.doc.group(i, v) else None

        if (s is not None and s.timed and not self.player.playing()
                and not getattr(self, "_wave_pick", False)):
            self.wave.centre(s.start)

        self.wave.update()

    def _dragged(self, changes: list) -> None:
        """A drag on the strip: one undo step per drag, however many moves."""
        if not changes:
            return

        if self.wave._grab and not getattr(self, "_dragging", False):
            self._dragging = True

            self.push_undo()

        i, v, k, a, _b = changes[-1]
        grab = self.wave._grab

        if grab is not None and grab[3] == "body" and (i, v, k) in self.wave.chosen:
            # One of several picked words, taken by its middle: they all go,
            # by the same amount, so what was sung against what stays put.
            s = self.doc.group(i, v).syls[k]

            if s.start is not None:
                delta = float(a) - s.start
                syls = [self.doc.group(li, vo).syls[kk]
                        for li, vo, kk in self.wave.chosen
                        if self.doc.group(li, vo) is not None
                        and kk < len(self.doc.group(li, vo).syls)]
                timed = [x for x in syls if x.timed]

                if timed:
                    delta = max(delta, -min(x.start for x in timed))

                    for x in timed:
                        x.start += delta
                        if x.end is not None:
                            x.end += delta

                self.do("", structural=False)
                return

        for li, vo, kk, a, b in changes:
            ops.set_time(self.doc, li, vo, kk, a, b)

        self.do("", structural=False)

    def play_from_line(self) -> None:
        sel = self.selected()

        if not sel:
            return

        a, _b = self.doc.lines[sel[0]].span()

        if a is not None:
            self.seek(max(0.0, a - 0.3))
            if not self.player.playing():
                self.toggle()
