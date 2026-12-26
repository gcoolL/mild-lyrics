"""A line timed by dragging along its words."""

from __future__ import annotations

from .. import keys as K, ops


class DragSync:
    """A line timed by dragging along its words."""

    # ------------------------------------------------------------ drag sync
    def _sweep_ok(self) -> bool:
        """Whether a drag has a clock to be stamped against at all."""
        if self.player.duration() <= 0:
            self.say("nothing to drag against — open or fetch the audio first")
            return False

        return True

    def now(self) -> float:
        """The moment a gesture just happened, in lyric time."""
        if self.wave.scrub_at is not None:
            return self.wave.scrub_at

        return max(0.0, self.player.position() - self.tap_lag())

    def preroll(self) -> float:
        try:
            return float(self.preroll_box.value())
        except Exception:                                    # noqa: BLE001
            return float(K.config().get("drag_preroll", 1.5))

    def fill_bar(self) -> None:
        """Put the armed row on the bar with the line's span behind it; only in
        drag sync."""
        if not hasattr(self, "bar") or self.list.mode != "drag":
            return

        row = self.list.next_row
        g = self.doc.group(*row) if row else None

        if g is None:
            self.bar.show_row([], "")
            return

        line, voice = row
        left = sum(1 for s in g.syls if not s.timed)

        self.bar.show_row(
            g.syls,
            f"{'ad-lib of ' if voice else ''}line {line + 1}"
            + (f"  ·  {left} of {len(g.syls)} without times" if left
               else "  ·  all timed"),
            self.doc.lines[line].span())

    def _sweep_begin(self, k: int) -> None:
        row = self.list.next_row

        if row is None:
            return

        line, voice = row

        if not self.player.playing():
            self.toggle()

        self.stamp_offset()

        now = self.now()

        self.push_undo()

        self._sweeping = {"row": row, "at": k, "t": now, "stamped": {k}}

        ops.set_time(self.doc, line, voice, k, now, now)
        self.list.show_pass(row, k, {k})
        self.do("", structural=False)

    def _sweep_to(self, k: int) -> None:
        s = self._sweeping

        if not s:
            return

        line, voice = s["row"]
        now, at = self.now(), s["at"]

        if k > at:
            ops.sweep(self.doc, line, voice, at, k, s["t"], now)
            s["stamped"].update(range(at, k + 1))
        else:
            gone = [j for j in range(k + 1, at + 1) if j in s["stamped"]]

            ops.untime(self.doc, line, voice, gone)
            s["stamped"].difference_update(gone)
            ops.set_time(self.doc, line, voice, k, None, now)

        s["at"], s["t"] = k, now

        self.list.show_pass(s["row"], k, s["stamped"])
        self.do("", structural=False)

    def _sweep_done(self, k: int) -> None:
        s, self._sweeping = self._sweeping, None

        self.list.show_pass(None)
        if not s:
            return

        line, voice = s["row"]

        ops.set_time(self.doc, line, voice, k, None, self.now())

        n = len(s["stamped"])
        said = f"dragged {n} syllable{'' if n == 1 else 's'}"

        self.do(said, structural=False)
        self.advance_drag(line, voice, said)

    def _sweep_cancelled(self) -> None:
        """Escape mid-drag: the row goes back to what it was before the press."""
        self.list.show_pass(None)
        if self._sweeping is None:
            return

        self._sweeping = None

        self.undo()
        self.say("drag dropped — the row is as it was")

    def advance_drag(self, line: int, voice: int, said: str = "") -> None:
        """Arm what wants timing next, replaying the line if that is inside the
        line just finished (its ad-lib); wrap to the top; an unfinished row
        keeps the bar."""

        def tail(text: str) -> None:
            self.say(f"{said} — {text}" if said else text)

        g = self.doc.group(line, voice)
        left = sum(1 for s in g.syls if not s.timed) if g else 0

        if left:
            self.list.arm(line, voice)
            tail(f"{left} still without times in this row — drag on from the "
                 f"mark, or play the row again{self._hint('drag_replay')}")
            return

        nxt = self.list.next_to_time((line, voice)) or self.list.next_to_time()

        if nxt is None:
            self.list.arm(line, voice)
            tail(self._none_left("every row has times now"))
            return

        self.list.arm(*nxt)
        if nxt[0] == line:
            self.replay_row()
            tail(f"the {'ad-lib' if nxt[1] else 'line'} next — playing the "
                 f"line again, drag it when it comes")
        else:
            tail(f"next: {'ad-lib of ' if nxt[1] else ''}line {nxt[0] + 1}")

    def replay_row(self) -> None:
        """Play the armed row's line from a little before it starts."""
        row = self.list.next_row or self.list.cursor[:2]
        line, voice = row

        if not 0 <= line < len(self.doc.lines):
            return

        a, _b = self.doc.lines[line].span()

        if a is None:
            self.say("nothing in this line is timed yet — play on and drag "
                     "the bar where the words fall")
            return

        g = self.doc.group(line, voice)
        lead_in = bool(voice and getattr(g, "lead_in", False))

        self.seek(max(0.0, a - self.preroll() * (3.0 if lead_in else 1.0)))
        if not self.player.playing():
            self.toggle()

    def armed_row(self) -> tuple:
        return self.list.next_row or self.list.cursor[:2]

    def d_clear(self) -> None:
        row = self.armed_row()

        self.push_undo()
        self.do(ops.clear_times(self.doc, [row]))
        self.list.arm(*row)

    def d_skip(self) -> None:
        """Leave this row and take up the next that wants times.

        Round the end of the song as well, the same way finishing a row does:
        past the last row the work left over is at the top, and stopping dead
        there would be a button that does nothing on a song with holes in it.
        """
        row = self.armed_row()
        nxt = self.list.next_to_time(row) or self.list.step_row(1, row)
        wrapped = False

        if nxt is None:
            nxt, wrapped = self.list.next_to_time(), True

        if nxt is None or nxt == row:
            self.say("that is the last row, and nothing before it wants times")
            return

        self.list.arm(*nxt)
        self.say(("back round to " if wrapped else "")
                 + f"{'the ad-lib of ' if nxt[1] else ''}line {nxt[0] + 1}")

    def d_step(self, delta: int) -> None:
        nxt = self.list.step_row(delta, self.armed_row())

        if nxt is None:
            self.say("no row that way")
            return

        self.list.arm(*nxt)

    def _none_left(self, said: str) -> str:
        """`said`, unless what is left is only held by somebody else."""
        L = self.list

        if L.theirs is not None and any(not L.row_full(*row)
                                        for row in L.row_order()):
            return "every line without times is held by someone else"

        return said

    def d_resume(self) -> None:
        nxt = self.list.next_to_time()

        if nxt is None:
            self.say(self._none_left("every row has times"))
            return

        self.list.arm(*nxt)
        self.say(f"line {nxt[0] + 1}" + (" (ad-lib)" if nxt[1] else "")
                 + " is the first without times")

    def stamp_offset(self) -> float:
        """The offset the clock runs on, reporting at once if it changes
        mid-session (the two halves would be stamped against different
        clocks)."""
        got = round(float(getattr(self.player, "offset", lambda: 0.0)()), 3)
        seen = getattr(self, "_offsets_seen", None)

        if seen is None:
            seen = self._offsets_seen = set()

        if got not in seen:
            if seen and self.doc.timed_lines():
                was = ", ".join(f"{x:+.3f}s" for x in sorted(seen))

                self.say(f"⚠ the player's offset moved to {got:+.3f}s (was "
                         f"{was}) — times placed before and after this are "
                         f"stamped against different clocks")

            seen.add(got)

        return got

    def tap_lag(self) -> float:
        """Seconds to take off a tapped time, from the transport's box."""
        try:
            return float(self.lag_box.value()) / 1000.0
        except Exception:
            return float(K.config().get("tap_lag_ms", 0.0)) / 1000.0

    def step_play(self, delta: int) -> None:
        if self.list.step(delta):
            line, voice, k = self.list.cursor
            s = self.doc.group(line, voice).syls[k]

            if s.timed:
                self.seek(s.start)

    def bump_rate(self, delta: int) -> None:
        """The speed keys, a step of the slider at a time."""
        self.rate_slider.setValue(
            self.rate_slider.value() + delta * self.rate_slider.singleStep())
