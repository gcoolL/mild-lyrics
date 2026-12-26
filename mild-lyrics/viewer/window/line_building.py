"""The document turned into the lines on screen."""

from __future__ import annotations

import lyric_doc as SL
from words import lyric_join as LJ
from ..event_log import _flog_caller, follow_log
from ..romaji_fit import prepare


class LineBuilding:
    """The document turned into the lines on screen."""

    def build_lines(self, raw=None) -> list[dict]:
        """The timeline as drawn: interludes folded in, credits as one more row
        with empty `text`."""
        # A copy: prepare hands its own list back when there is nothing to
        # fold (untimed, or interludes off), and the credits must not land in raw.
        base = [ln for ln in (self.raw if raw is None else raw)
                if not ln.get("credits")]

        for ln in base:
            if "roman_file" in ln:          # its own reading back from under a fix (put_roman)
                ln["text_roman"] = ln.pop("roman_file")

        written = getattr(self, "adlibs_written", lambda: False)()

        if written:
            base = SL.as_written(base)

        if raw is None:
            self._lines_written = written

        if getattr(self, "lone_adlibs", False):
            base = SL.lone_adlibs(base)

        if raw is None and getattr(self, "game", None) is not None:
            base = self.game.g.masked(base)         # a Gaps game: the words to type are not shown

        if raw is None and getattr(self, "radio_rough", lambda: False)():
            base = [{**ln, "start": None, "end": None, "syls": [], "sung": None} for ln in base]

        lines = prepare(base, self.interlude, self.merge_ms / 1000.0)

        if raw is not None:
            return lines            # an upcoming song's, for LayoutAhead

        return LJ.put_credits(lines, *self.credit_rows(), self.credits_top)

    def adlibs_written(self) -> bool:
        """Whether ad-libs keep their file's order (no BG_LEAD lift): always,
        or only while reviewing."""
        return not getattr(self, "adlibs_reorder", True) or bool(
            getattr(self, "review_adlibs_written", False) and self.review_mode_on())

    def adlibs_order_step(self) -> None:
        """Rebuild the lines when the ad-lib order they were built with is
        no longer the one asked for (review opened or closed)."""
        if self.raw and getattr(self, "_lines_written", False) != self.adlibs_written():
            self.rebuild_lines()

            self._rev_plan = self._rev_key = self._rev_spans = None

            self.update()

    def rebuild_lines(self, keep_activation: bool = False) -> None:
        """Re-fold interludes at the current gap setting. `keep_activation`:
        the same lines under a new credit (another source, same words), so
        the line being sung stays lit rather than fading in again."""
        if not self.raw:
            return

        follow_log("player", "lines-refolded", tid=self.clock.tid, caller=_flog_caller())

        was = self.lines
        self.lines = self.build_lines()

        self.apply_romaji_fixes()
        self.layout_cache.clear()

        # new dicts: a renderer's layouts keyed by id() would match one freed at the same address
        self._ink_gen = getattr(self, "_ink_gen", 0) + 1

        if keep_activation and was:
            self.carry_lines(was, self.lines)
        else:
            self.activation.clear()

        self.line_rects = []

    def sounding(self, pos: float) -> list[int]:
        """Lines to treat as current, holding the line just finished through a
        gap."""
        j = getattr(self, "join", None)

        return SL.sung_at(self.lines, pos) if j is None else j.sounding(pos)
