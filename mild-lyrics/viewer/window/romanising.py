"""Readings from Genius and NetEase, and the reader's own fixes."""

from __future__ import annotations

import re

import lyric_doc as SL
from words import genius_roman as GR
from ..artwork import split_artists
from ..romaji_fit import _pieces_text, put_roman, retime_roman


class Romanising:
    """Readings from Genius and NetEase, and the reader's own fixes."""

    def record_artist(self) -> str:
        """Who the record is by, for the animated cover: the player's album
        artist, else the track's lead artist."""
        by = str(self.clock.meta.get("album_artist") or "").strip()

        if by:
            return by.split(",")[0].strip() or by

        title = self.clock.meta.get("title", "")

        return (split_artists(title, self.credits())[0]
                or [{}])[0].get("name", "")

    def lyric_texts(self) -> list[str]:
        """The lines as text, to tell whether they changed under a request.
        A credits row counts by its place and not its names, which fill in
        later without moving any line."""
        return ["\0credits" if ln.get("credits") else ln.get("text") or ""
                for ln in self.lines]

    def own_readings(self, lines=None) -> list[str]:
        """line_readings, but the derived reading even where a fix covers it,
        so a romanisation is never judged against itself."""
        lines = self.lines if lines is None else lines
        got = self.line_readings(lines)

        return [ln.get("roman_own") or r for ln, r in zip(lines, got)]

    def genius_fit(self, tid: str, auto: dict) -> bool:
        """Whether a cached Genius map belongs on these lines, asked once a
        session per track. One that does not is dropped, so the next play
        asks Genius again rather than drawing another song's words."""
        if tid in self.genius_fits:
            return self.genius_fits[tid]

        seen: dict = {}
        pairs = []

        for ln in self.lines:
            text = ln["text"].strip()
            nth = seen[text] = seen.get(text, 0) + 1
            fix = auto.get(f"{text}#{nth}") or auto.get(text)

            if fix and text and SL.needs_roman(text):
                pairs.append((_pieces_text(ln.get("pieces_roman") or []), fix))

        if not pairs:
            return True

        ok = self.genius_fits[tid] = GR.believable(pairs)

        if not ok:
            self.genius_fix.pop(tid, None)
            self.genius_rev.pop(tid, None)

        return ok

    def apply_romaji_fixes(self, tid: str | None = None) -> None:
        """Your corrections win over anything derived. (`tid`: another song's, whose lines
        stand in for this one's.)

        No romaniser can infer a reading the lyricist invented -- 運命 sung as
        "sadame" exists only in that song. Fix a line once and it stays fixed.
        """
        tid = self.clock.tid or "" if tid is None else tid
        auto = self.genius_fix.get(tid, {})

        if auto and not self.genius_fit(tid, auto):
            auto = {}

        hand = self.romaji_fix.get(tid, {})
        ne = self.ne_fix.get(tid, {})

        if not auto and not hand and not ne:
            return

        seen: dict = {}

        for ln in self.lines:
            text = ln["text"].strip()
            nth = seen[text] = seen.get(text, 0) + 1
            fix = hand.get(text)

            if fix is None and SL.needs_roman(text):
                fix = auto.get(f"{text}#{nth}") or auto.get(text)

                if fix and GR.misses_script(text, _pieces_text(
                        ln.get("pieces_roman") or []) or text, fix):
                    fix = None

                fix = fix or ne.get(f"{text}#{nth}") or ne.get(text)

                if fix and ln.get("background"):
                    fix = GR.unbracketed(fix)
                elif fix:
                    fix = GR.unsung(fix, text, ln.get("roman_own") or _pieces_text(
                        ln.get("pieces_roman") or []))

            if fix and SL.same_words(text, fix):
                fix = None

            if fix:
                ln.setdefault("roman_own", _pieces_text(
                    ln.get("pieces_roman") or []))
                put_roman(ln, fix, retime_roman(ln, fix))
                self._ink_gen += 1

        self._untimed_to_the_end()

    def _untimed_to_the_end(self) -> None:
        """Move untimed words a romanisation opens with onto the end of the
        line before (not on the first line)."""
        prev = None

        for ln in self.lines:
            if ln.get("dots") or ln.get("background") or not ln["text"].strip():
                continue

            pieces = list(ln.get("pieces_roman") or [])
            lead = 0

            while lead < len(pieces) and pieces[lead][0] is None:
                lead += 1

            if prev is not None and 0 < lead < len(pieces):
                moved = [(None, None, t, p) for _s, _e, t, p in pieces[:lead]]
                was = list(prev.get("pieces_roman") or [])

                if was:
                    s0, e0, t0, _p0 = was[-1]
                    was[-1] = (s0, e0, t0, False)

                put_roman(prev, _pieces_text(was + moved), was + moved)
                put_roman(ln, _pieces_text(pieces[lead:]), pieces[lead:])

            prev = ln

    def line_readings(self, lines=None) -> list[str]:
        """Current romaji per line (or for `lines`); a Latin-script line is its
        own reading."""
        out = []

        for ln in self.lines if lines is None else lines:
            if ln.get("dots") or not ln["text"].strip():
                out.append("")
            else:
                out.append("".join(t + ("" if p else " ")
                                   for _, _, t, p in (ln["pieces_roman"] or [])).strip()
                           or ln["text"].strip())

        return out

    def fetch_genius(self, quiet: bool = False) -> None:
        """Pull a human-written romanisation and line it up with ours.

        `quiet` is the automatic path: it should not narrate a track it had no
        business looking up in the first place.
        """
        if not self.genius_token:
            if not quiet:
                self.toast("add your Genius access token in the settings menu (M)")

            self.ask_netease_roman(quiet)
            return

        if not self.clock.tid or not self.lines:
            if not quiet:
                self.toast("no track loaded")

            return

        if not any(SL.needs_roman(l["text"]) for l in self.lines):
            if not quiet:
                self.toast("nothing to romanise on this track")

            return

        if self.genius_busy:
            return

        self.genius_busy = True
        self.genius_quiet = quiet
        m = self.clock.meta

        if not quiet:
            self.toast("asking Genius…")

        self._genius_asked = (self.clock.tid, self.lyric_texts())

        self.fetcher.request_genius(self.genius_token, self.clock.tid,
                                    m.get("title", ""), self.artist(),
                                    self.line_readings(),
                                    {i for i, ln in enumerate(self.lines)
                                     if ln.get("background")},
                                    [ln["text"] for ln in self.lines
                                     if not ln.get("background")
                                     and SL.needs_roman(ln["text"])])
        self.ask_netease_roman(quiet)

    def ask_netease_roman(self, quiet: bool = False) -> None:
        """NetEase's human romanisation; needs no token, so it is asked
        whether or not Genius can be."""
        tid = self.clock.tid or ""

        if not tid or self.ne_fix.get(tid) or not self.lines:
            return

        self._ne_quiet = quiet

        self.fetcher.request_ne_roman(
            tid, self.fetch_meta(),
            [ln.get("text") or "" for ln in self.lines], self.own_readings())

    def on_genius(self, tid, mapping, name) -> None:
        self.genius_busy = False
        quiet, self.genius_quiet = getattr(self, "genius_quiet", False), False

        if tid != self.clock.tid:
            # A skip mid-request: the track on now was waiting on this one.
            self.maybe_auto_genius()
            return

        if self._genius_asked != (tid, self.lyric_texts()):
            # The mapping is by line NUMBER, against the lines the request
            # was made from. Put on any others it lands a line or a whole
            # song off: Kanaria's BRAIN came out on 酔いどれ知らず's lines,
            # its id stamped on a request still holding the last song's lines.
            self.fetch_genius(quiet=quiet)
            return

        if not mapping:
            if not quiet:
                self.toast("no Genius romanisation found")

            return

        mapping = self.drop_echoed_adlibs(mapping)
        fixes = self.genius_fixes(mapping)

        if fixes is None:
            if not quiet:
                self.toast("the Genius romanisation found is not this song's")

            return

        if fixes:
            self.genius_fix[tid] = fixes
            self.genius_rev[tid] = GR.REVISION
            self.genius_fits[tid] = True
        else:
            self.genius_fix.pop(tid, None)
            self.genius_rev.pop(tid, None)

        self.rebuild_lines()
        if not quiet:
            total = sum(1 for l in self.lines if not l.get("dots") and l["text"].strip())

            self.toast(f"Genius: {len(mapping)} of {total} lines matched")

    def genius_fixes(self, mapping: dict, lines=None) -> dict | None:
        """Genius's lines by line number, as fixes keyed by line text (and text#nth);
        None where they are not believably this song's. `mapping` has had its echoed
        ad-libs taken out (drop_echoed_adlibs) against the same lines."""
        lines = self.lines if lines is None else lines
        own = self.own_readings(lines)

        if not GR.believable((own[i], text) for i, text in mapping.items()
                             if 0 <= i < len(own)):
            return None

        fixes, nth, count = {}, {}, {}

        for i, ln in enumerate(lines):
            t = ln["text"].strip()
            count[t] = count.get(t, 0) + 1
            nth[i] = count[t]

        for i, text in mapping.items():
            if 0 <= i < len(lines):
                line = lines[i]["text"].strip()
                fixes[line] = text
                fixes[f"{line}#{nth[i]}"] = text

        return fixes

    def drop_echoed_adlibs(self, mapping: dict, lines=None) -> dict:
        """Remove a bracketed ad-lib Genius wrote into a line whose ad-lib
        already has its own background line."""
        lines = self.lines if lines is None else lines
        readings = self.line_readings(lines)
        out = {}

        for i, text in mapping.items():
            if not (0 <= i < len(lines)):
                out[i] = text

                continue

            # The line's own reading, not one Genius already put on it: that
            # holds the ad-lib, so a refetch would keep it.
            mine = GR.key(lines[i].get("roman_own") or readings[i])

            def echoed(m):
                said = GR.key(m.group(1))

                if not said or said in mine:
                    return m.group(0)

                for j in range(max(0, i - 2), min(len(lines), i + 3)):
                    if (j != i and lines[j].get("background")
                            and GR.similar(readings[j], m.group(1)) >= 0.6):
                        return " "

                return m.group(0)

            out[i] = re.sub(r"\s+", " ", re.sub(r"\s*\(([^()]*)\)\s*", echoed, text)).strip() or text

        return out

    def on_ne_roman(self, tid, got) -> None:
        quiet = self._ne_quiet

        if tid != self.clock.tid or not isinstance(got, dict) or not got:
            if tid == self.clock.tid and not quiet:
                self.toast("no romanisation found")

            return

        self.ne_fix[tid] = got

        self.rebuild_lines()
        if not quiet:
            hit = sum(1 for ln in self.lines if ln.get("text_roman")
                      and ln.get("text_roman") in got.values())

            self.toast(f"NetEase: {hit} lines romanised")

    def roman_ahead(self, tid: str, raw) -> None:
        """With Use Genius on, a coming song's romanisation (Genius's and NetEase's) asked
        while this one plays, from the lines fetch-ahead brought (Fetcher.ahead_ready), and
        kept by its id as the live ask keeps it: the song starts romanised, not asked."""
        if not (self.genius_auto and tid and raw) or tid == self.clock.tid:
            return

        if tid in self.genius_tried or self.genius_fix.get(tid) or tid in self.roman_pending:
            return

        meta = self.ahead_meta.get(tid)

        if not meta or not meta.get("title"):
            return

        try:
            lines = self.build_lines(raw)
        except Exception:                                    # noqa: BLE001
            return

        if not any(SL.needs_roman(ln["text"]) for ln in lines):
            return

        self.roman_pending[tid] = lines

        self.fetcher.request_roman_ahead(
            tid, {k: v for k, v in meta.items() if not k.startswith("_")}, self.genius_token,
            self.line_readings(lines), {i for i, ln in enumerate(lines) if ln.get("background")},
            [ln["text"] for ln in lines if not ln.get("background") and SL.needs_roman(ln["text"])],
            [ln.get("text") or "" for ln in lines], self.own_readings(lines))

    def on_roman_ahead(self, tid: str, mapping, ne) -> None:
        """roman_ahead's answer, kept as on_genius / on_ne_roman keep theirs. Nothing found is
        remembered too (genius_tried), so the song is not asked again when it starts."""
        lines = self.roman_pending.pop(tid, None)

        if lines is None:
            return

        if isinstance(ne, dict) and ne and not self.ne_fix.get(tid):
            self.ne_fix[tid] = ne

        fixes = None

        if mapping:
            try:
                fixes = self.genius_fixes(self.drop_echoed_adlibs(mapping, lines), lines)
            except Exception:                                # noqa: BLE001
                fixes = None

        if fixes:
            self.genius_fix[tid] = fixes
            self.genius_rev[tid] = GR.REVISION

            self.genius_fits.pop(tid, None)     # judged again on the lines it is drawn on (genius_fit)
        else:
            self.genius_tried.add(tid)

        if tid == self.clock.tid:
            self.rebuild_lines()

    def maybe_auto_genius(self) -> None:
        """With 'Use Genius' on, fetch the romanisation as the track loads.

        Only once per track per session, and only where there is something to
        romanise -- a miss is remembered too, or every poll would fire another
        search at Genius for a track that has no romanised version.
        """
        tid = self.clock.tid

        if not (self.genius_auto and tid and self.lines):
            return

        if tid in self.genius_tried or self.genius_fix.get(tid) or tid in self.roman_pending:
            return                      # pending: asked ahead, on_roman_ahead puts it on

        if not any(SL.needs_roman(l["text"]) for l in self.lines):
            return

        if self.genius_token and self.genius_busy:
            return  # not tried yet: on_genius asks again when the last one lands

        self.genius_tried.add(tid)
        if self.genius_token:
            self.fetch_genius(quiet=True)
        else:
            self.ask_netease_roman(quiet=True)
