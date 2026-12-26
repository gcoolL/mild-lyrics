"""Lyrics that came in, and whether they are better than those shown."""

from __future__ import annotations

import lyric_doc as SL
from ..event_log import _flog_caller, follow_log, words_said


class LyricsArriving:
    """Lyrics that came in, and whether they are better than those shown."""

    def on_lyrics(self, tid: str, lines, body, force: bool = False) -> None:
        if tid != self.clock.tid:
            return

        theirs = self.connect.lyrics_for(tid) if getattr(self, "connect", None) is not None else None

        if theirs is not None and body is not theirs[0]:
            body, lines, force = theirs[0], theirs[1], True     # the paired device's lyrics win

        self.wake_frames()
        if not force and self.dropped == tid and body is not self.body:
            if body is not None and self.own_body is None:
                self.own_body = body

            return

        if not lines and self.lines and not (self.reloading == tid
                                             and self.fetcher.done == tid):
            return

        if self.reloading == tid:
            self.reloading = None

        if not lines and not self.lines:
            self.status_text = "No cached lyrics yet — waiting…"

        if self.same_lyric(lines, body):
            self.body = body if body is not None else self.body
            self.source = str(SL.payload(self.body or {}).get("_source") or "")
            self._origin = (tid, self.sync_origin(SL.payload(self.body or {})))
            # Same lines from another source still need that source's credit.
            had = next(([ln["credits"], ln.get("credit_links") or []]
                        for ln in self.lines if ln.get("credits")), [[], []])
            now_rows = list(self.credit_rows())

            if had != now_rows:
                follow_log("player", "lyrics-rebuilt", why="credits", tid=tid,
                           was=had[0], now=now_rows[0], src=self.source)
                self.rebuild_lines(keep_activation=True)

            return

        # The same words, timed by another source (lrc.red's copy of Apple's
        # sync, then Spicy's: 20ms apart on every syllable): new times under
        # the lines already up, and nothing on screen starts over.
        quiet = bool(lines) and bool(self.lines) and self.same_words(lines)

        if (lines and self._laid_first != (tid, id(lines))
                and self.lay_ahead.needs(tid)):
            # Not laid out ahead: measured between frames first, then taken
            # (layout_ahead.LayoutAhead.now), so the first paint is not a
            # 50-110ms frame laying out every line at once.
            def take(lines=lines, body=body, force=force) -> None:
                self._laid_first = (tid, id(lines))

                self.on_lyrics(tid, lines, body, force)

            self.lay_ahead.now(tid, lines, take)
            return

        if self._drawn and self.lines:
            self._log_relaid(tid, lines, body, force, quiet)

        self._drawn = self.lyric_key(lines)
        self._drawn_words = self.words_key(lines)
        self.raw = lines or []
        self.body = body
        self.source = str(SL.payload(body or {}).get("_source") or "")
        self._origin = (tid, self.sync_origin(SL.payload(body or {})))
        was_lines = self.lines
        self.lines = self.build_lines()

        if quiet:
            self.carry_lines(was_lines, self.lines)

        self.japanese = any(SL.KANA.search(ln.get("text") or "")
                            for ln in self.lines)

        self.apply_romaji_fixes()

        self.synced = any(ln["start"] is not None for ln in self.lines)

        self.est_tid = None

        self.measure_offset()
        self.layout_cache.clear()

        if not self.lines:
            self.status_text = "No cached lyrics yet — waiting…"
        elif not self.synced:
            self.status_text = "Unsynced lyrics"
        else:
            self.status_text = ""

        self.maybe_auto_genius()

    def _log_relaid(self, tid: str, lines, body, force: bool, quiet: bool = False) -> None:
        """A follow.log row for lines up on screen replaced by others: which
        fields moved. `lyrics-retimed` where only the times did (same_words)."""
        new, fields = self.lyric_key(lines), ("start", "end", "text", "syls", "opposite", "background", "roman")
        moved = sorted({fields[j] for a, b in zip(self._drawn, new) for j in range(len(fields)) if a[j] != b[j]})
        dt = max([abs((a[0] or 0) - (b[0] or 0)) for a, b in zip(self._drawn, new)] or [0.0])

        follow_log("player", "lyrics-retimed" if quiet else "lyrics-rebuilt", why="lines",
                   tid=tid, force=force,
                   n=[len(self._drawn), len(new)], moved=moved, dt=round(dt, 4),
                   src=[self.source, str(SL.payload(body or {}).get("_source") or "")],
                   caller=_flog_caller())

    @staticmethod
    def lyric_key(lines) -> list:
        """What a document draws, as plain values, taken before prepare() fills
        it in."""
        return [(ln.get("start"), ln.get("end"), ln.get("text"),
                 tuple(ln.get("syls") or ()), bool(ln.get("opposite")),
                 bool(ln.get("background")), ln.get("text_roman"))
                for ln in lines or []]

    def same_lyric(self, lines, body) -> bool:
        """Whether an arriving answer draws exactly what is on screen, compared
        by lines not identity."""
        if body is not None and body is self.body:
            return True

        return bool(self._drawn) and self.lyric_key(lines) == self._drawn

    @staticmethod
    def words_key(lines) -> list:
        """What a document says, line by line, with no times: two sources'
        copies of one sync give the same key. Left out with the times: the
        syllable splits and the duet side, which the sources map their own
        way (6 of 27 cached lrc.red/Spicy pairs) -- a retime carries both."""
        return [(words_said(ln.get("text")), bool(ln.get("background")),
                 words_said(ln.get("text_roman")))
                for ln in lines or [] if not ln.get("credits")]

    def same_words(self, lines) -> bool:
        """Whether an arriving answer says what the lines on screen say."""
        return bool(self._drawn_words) and self.words_key(lines) == self._drawn_words

    @staticmethod
    def line_map(was: list, now: list) -> dict:
        """Old line index -> new, for two builds of the same words: matched
        in order, so a gap marker that came or went with the times (prepare
        folds interludes from them) does not shift every line after it."""
        import difflib

        def key(ln: dict):
            if ln.get("dots"):
                return ("dots",)

            if ln.get("credits"):
                return ("credits",)

            return (words_said(ln.get("text")), bool(ln.get("background")))

        a, b = [key(ln) for ln in was], [key(ln) for ln in now]

        if a == b:
            return {i: i for i in range(len(a))}

        out = {}

        for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
            for k in range(blk.size):
                out[blk.a + k] = blk.b + k

        return out

    def carry_lines(self, was: list, now: list) -> None:
        """A retime's lines take over the state of the ones they replace: how
        lit each is, and the renderer's own (its springs, its words), so the
        line being sung stays lit and nothing on screen comes in again."""
        pairs = self.line_map(was, now)
        self.activation = {pairs[i]: a for i, a in self.activation.items()
                           if i in pairs}

        if getattr(getattr(self, "joins", None), "now", None) is not None:
            return                          # the column's: Joins._keep_up

        remap = getattr(self.render, "remap_lines", None)

        if remap is not None and any(i != j for i, j in pairs.items()):
            remap(pairs, len(now))
