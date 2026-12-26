"""A tap: which syllable it times and what it snaps to, and lines repeated from it."""

from __future__ import annotations

import itertools

from PyQt6.QtCore import QTimer

from .. import keys as K, model as M, ops, vocalmap
from .common import _flog, _fmt


class Tapping:
    """A tap: which syllable it times and what it snaps to, and lines repeated from it."""

    def fire(self, action: str) -> None:
        """One of the three timing actions, wherever it was asked for."""
        if action in ("prev_word", "next_word"):
            self.list.step(-1 if action == "prev_word" else 1)
            return

        line, voice, k = self.list.settle_cursor()
        g = self.doc.group(line, voice)

        if g is None or not 0 <= k < len(g.syls):
            self.say("nothing to time — click a word first")
            return

        if not self.list.taps(voice):
            # Not even a start: the tapping choice says this voice is not
            # being timed, and a word half-timed by a stray key is worse
            # than one not timed at all. The colours say what to switch.
            self._tap_refused(voice, g.syls[k].text)
            return

        self.stamp_offset()

        # A key that waited for a busy window is stamped when it was pressed.
        waited = self.key_clock.waited() if hasattr(self, "key_clock") else 0.0

        if waited and self.player.playing():
            waited *= float(getattr(self.player, "_rate", 1.0) or 1.0)
        else:
            waited = 0.0

        pos = max(0.0, self.player.position() - self.tap_lag() - waited)

        if self.wave.scrub_at is not None:
            # Scrubbing: the word goes where the playhead is (and the sound
            # with it), no reaction time to take off.
            pos, waited = self.wave.scrub_at, 0.0

        if waited:
            _flog("tap-waited", ms=round(waited * 1000.0, 1))

        self.push_undo()

        s = g.syls[k]

        # Committing a word that never started has nothing to end: it is
        # the first tap of a run -- after a line filled from a repeat, the
        # cursor waits on the next line's first word -- so it starts it.
        if action == "sync_next" and not s.timed:
            action = "sync_start"

        # With the setting, a line's first word that only has a start (no
        # end past it yet) is started by Commit too, unless the last tap
        # was the one that started it. A fully timed word commits as usual.
        here = (self.doc.lines[line].uid, voice, k)

        if (action == "sync_next" and k == 0
                and (s.end is None or s.end <= s.start)
                and getattr(self, "_tap_started", None) != here
                and bool(K.config().get("commit_starts_line", False))):
            action = "sync_start"

        started = None
        raw = pos
        snapped = ""

        if action == "sync_start":
            waits = self._line_waits((line, voice, k))

            if not waits:
                pos, snapped = self._tap_snap(pos, "start", (line, voice, k))

            ops.set_time(self.doc, line, voice, k, pos, max(pos, s.end or pos))
            self._line_note((line, voice, k), waits)

            said = f"{s.text} starts at {_fmt(pos)}"
            started = (line, voice, k)
        else:
            # Commit ends this syllable where the next one starts: snapped as
            # that one's start, so its own letters decide the hiss look-back.
            moved = self.list.step(1)
            theirs = (self.collab.holder(*self.list.cursor)
                      if moved else None)

            if theirs is not None:
                # Somebody else's word next: this one still ends here, and
                # the cursor goes on to what is not theirs.
                moved = False
                past = self.collab.next_free(tuple(self.list.cursor))

                self.list.set_cursor(*(past or (line, voice, k)))

            nxt_at = (tuple(self.list.cursor)
                      if action == "sync_next" and moved else None)
            waits = nxt_at is not None and self._line_waits(nxt_at)
            self._hiss_mid = None

            if not waits:
                pos, snapped = self._tap_snap(
                    pos, "end" if action == "sync_end" else "start",
                    nxt_at, after=s.start, voice=voice, ending=(line, voice, k))

            ops.set_time(self.doc, line, voice, k, None, pos)
            if self._hiss_mid is not None:
                self._hiss_watch(s, *self._hiss_mid)

            said = f"{s.text} ends at {_fmt(pos)}"

            if nxt_at is not None:
                i2, v2, k2 = nxt_at
                nxt = self.doc.group(i2, v2).syls[k2]

                ops.set_time(self.doc, i2, v2, k2, pos,
                             max(pos, nxt.end or pos))
                self._line_note(nxt_at, waits)
                said += f", {nxt.text} starts"

                started = (i2, v2, k2)
            elif theirs is not None:
                said += (f" — {self.collab.session.names().get(theirs, 'someone')}"
                         " has the next one"
                         + (f", so on to line {past[0] + 1}" if past else ""))

        if snapped == "kept clear":
            said += (f" (kept {ops.SNAP_GAP * 1000:.0f} ms after the one "
                     f"before, {(pos - raw) * 1000:+.0f} ms)")
        elif pos != raw:
            said += (f" (on the {'hiss' if snapped == 'hiss' else 'vocal'}, "
                     f"{(pos - raw) * 1000:+.0f} ms)")
        elif snapped == "contested":
            said += " (left: two attacks in reach)"

        self._tap_started = None

        if started is not None:
            i3, v3, k3 = started
            self._tap_started = (self.doc.lines[i3].uid, v3, k3)
            said = self._repeat_after_tap(*started) or said

        self.do(said, structural=False)
        self._line_done(started)

    def _line_waits(self, at: tuple) -> bool:
        """Whether the start of syllable `at` is left as tapped, to be snapped
        with its whole line (tap_snap_when). Not one placed by hand on the
        strip, nor a line's first word that times the rest from a repeat."""
        cfg = K.config()
        line, voice, k = at

        if (not bool(cfg.get("tap_attack_snap", False))
                or cfg.get("tap_snap_when", "Each tap") != "Whole line"
                or getattr(self.wave, "vocal", None) is None
                or self.wave.scrub_at is not None
                or (voice and not bool(cfg.get("tap_attack_adlibs", False)))):
            return False

        if voice == 0 and k == 0 and bool(cfg.get("repeat_fill", True)):
            rest = self.doc.lines[line].lead.syls[1:]

            if not any(s.timed for s in rest) and (
                    ops.run_at(self.doc, line) is not None
                    or ops.repeat_source(self.doc, line) is not None):
                return False

        return True

    def _line_note(self, at: tuple, waits: bool) -> None:
        """Keep a start just tapped until its line is done, with how far such
        a tap scatters at this speed; or forget it, when it is not to move."""
        line, voice, k = at
        key = (self.doc.lines[line].uid, voice)
        syl = self.doc.group(line, voice).syls[k]
        notes = self.__dict__.setdefault("_line_taps", {})
        kept = [n for n in notes.pop(key, []) if n[0] is not syl]

        if waits:
            try:
                rate = float(self.player.rate() or 1.0)
            except Exception:                                # noqa: BLE001
                rate = 1.0

            kept.append((syl, syl.start,
                         ops.LINE_SPREAD * max(0.4, min(1.3, rate))))

        if kept:
            notes[key] = kept

            while len(notes) > 8:
                del notes[next(iter(notes))]

    def _line_done(self, started: tuple | None) -> None:
        """Snap each line the taps have gone all the way through: every start
        timed, and the last tap ended it or began another."""
        notes = getattr(self, "_line_taps", None)

        if not notes:
            return

        here = (None if started is None
                else (self.doc.lines[started[0]].uid, started[1]))
        left = [k for k in notes if k != here]

        if not left:
            return                  # still in the line: most taps end here

        rows = {ln.uid: i for i, ln in enumerate(self.doc.lines)}

        for key in left:
            line = rows.get(key[0])
            g = None if line is None else self.doc.group(line, key[1])

            if g is None:
                del notes[key]
            elif all(s.timed for s in g.syls):
                self._line_snap(line, key[1], notes.pop(key))

    def _line_snap(self, line: int, voice: int, noted: list) -> None:
        """Match one finished line's taps to the vocal (ops.snap_line) as an
        undo step of its own. Starts changed since they were tapped stay."""
        vocal = getattr(self.wave, "vocal", None)
        g = self.doc.group(line, voice)
        cfg = K.config()

        if vocal is None or not bool(cfg.get("tap_attack_snap", False)):
            return

        taps = []

        for k, s in enumerate(g.syls):
            n = next((n for n in noted if n[0] is s), None)
            free = (n is not None and abs(n[1] - s.start) < 0.0005
                    and self.collab.holder(line, voice, k) is None)

            taps.append((s.start, n[2] if free else None))

        try:
            picks = self._line_picks(vocal, g, taps, line, voice)
        except Exception as e:                               # noqa: BLE001
            _flog("line-snap-failed", why=repr(e)[:200])
            return

        # An end tapped together with the next start goes along with it.
        before = [self._neighbour((line, voice, 0), -1), *g.syls[:-1]]
        moves = []

        for k, (s, (t, hiss_end)) in enumerate(zip(g.syls, picks)):
            joined = (before[k] is not None and before[k].end is not None
                      and abs(before[k].end - s.start) < 0.0015)
            nxt = picks[k + 1][0] if k + 1 < len(picks) else None
            ends = (nxt if nxt is not None and s.end is not None
                    and abs(s.end - g.syls[k + 1].start) < 0.0015 else s.end)

            if t != s.start and (ends is None or ends - t >= 0.03):
                moves.append((k, s, t, hiss_end, joined))

        if not moves:
            return

        self.push_undo()

        far = 0.0

        for k, s, t, hiss_end, joined in moves:
            p = before[k]
            far = max(far, abs(t - s.start))
            s.start = t

            if p is not None and p.end is not None and (joined or (
                    k and p.end > t)):
                p.end = max(t, p.start)

                if hiss_end is not None:
                    self._hiss_watch(p, t, hiss_end)

        for s in g.syls:
            if s.end is not None and s.end < s.start:
                s.end = s.start

        self.do(f"line {line + 1}: {len(moves)} of {len(g.syls)} put on the "
                f"vocal, up to {far * 1000:.0f} ms — Undo for your taps",
                structural=False)

    def _line_picks(self, vocal, g, taps, line: int, voice: int) -> list:
        """[(time, hiss end or None)] for a line's taps, by ops.snap_line."""
        from .. import syllables as SY

        cfg, lang = K.config(), self._snap_lang()
        reach = (float(cfg.get("tap_attack_reach", 40.0)) / 1000.0
                 * ops.SNAP_SURE_REACH)
        how = cfg.get("tap_hiss_snap", "Snap to the hiss")
        known = vocal.onset is not None and len(vocal.onset)
        sure = vocal.confidence() if known else vocal.strengths()
        src, lo, hi = self._refine_src(vocal), taps[0][0], taps[-1][0]
        into = getattr(vocal, "voiced_into", lambda t: False)
        marks = sorted(
            (vocalmap.refine(src, m) if src else m,
             min(0.8, sure[m] * vocalmap.VocalMap.CONF_TOP), into(m), m)
            for m in vocal.marks()["starts"]
            if lo - 0.5 < m < hi + 0.5 and sure.get(m, 0.0) >= ops.LINE_MARK)
        led = ["hiss" if SY.hiss_led(s.text, s.roman, lang)
               else SY.consonant_led(s.text, s.roman, lang) for s in g.syls]
        prev = self._neighbour((line, voice, 0), -1)
        last = prev.start if prev is not None else None
        since = [p - q if q is not None and p > q else None for (p, _s), q
                 in zip(taps, [last] + [t for t, _s in taps])]
        mids: dict = {}
        shut: dict = {}

        def land(i, j):
            t, p = goal(i, j), taps[i][0]

            if t is None or since[i] is None:
                return t

            if abs(t - p) > ops.SNAP_SHARE * since[i]:
                return None

            if (src and p < t == marks[j][0] and since[i] < ops.SNAP_QUICK
                    and not (led[i] == "hiss" and how == "Snap to the vowel")):
                if j not in shut:
                    shut[j] = vocalmap.closing(src, t)

                if shut[j] is not None and p >= shut[j] - ops.SNAP_CLOSED:
                    return p            # on the word's consonant already

            return t

        def goal(i, j):
            if led[i] != "hiss" or how == "Snap to the vowel":
                return marks[j][0]

            if how == "Don't snap":
                return None

            run = vocal.hiss_run(marks[j][3])

            if run is None:
                return marks[j][0]

            a, b = run
            p = g.syls[i - 1] if i else prev

            if (how == "Snap to the middle" and p is not None
                    and SY.hiss_tail(p.text, p.roman, lang)):
                mids[i, j] = b

                return round((a + b) / 2.0, 3)

            return vocalmap.refine(src, a, hiss=True) if src else a

        after = prev.start if prev is not None and prev.timed else None

        if after is not None and taps[0][0] < after:
            after = None                # a line meant to start under the last

        got = ops.snap_line(taps, [m[:3] for m in marks], led, reach,
                            float(cfg.get("tap_attack_sure", 60.0)) / 100.0,
                            after, land)

        return [(t, mids.get((i, j))) for i, (t, j) in enumerate(got)]

    def _tap_snap(self, pos: float, kind: str, at: tuple | None = None,
                  after: float | None = None, voice: int | None = None,
                  ending: tuple | None = None) -> tuple[float, str]:
        """A tapped time for the syllable `at` (line, voice, k), moved onto a
        vocal attack by ops.snap_tap with the setting and vocal view on, and
        how; otherwise (pos, ""). Only attacks over the confidence floor.
        `ending` is the syllable whose end this is; a pick halfway through a
        hiss is left in _hiss_mid as (time, hiss end)."""
        self._hiss_mid = None
        cfg = K.config()
        vocal = getattr(self.wave, "vocal", None)

        if voice is None:
            voice = at[1] if at is not None else 0

        if vocal is None or not bool(cfg.get("tap_attack_snap", False)):
            return pos, ""

        if self.wave.scrub_at is not None:
            return pos, ""          # placed by hand at the playhead: left there

        if voice and not bool(cfg.get("tap_attack_adlibs", False)):
            return pos, ""

        reach = float(cfg.get("tap_attack_reach", 40.0)) / 1000.0

        try:
            marks = vocal.marks()

            if vocal.onset is not None and len(vocal.onset):
                strength = vocal.confidence()
                least = float(cfg.get("tap_attack_sure", 60.0)) / 100.0
                notes = marks.get("notes") or ()
            else:
                strength, least, notes = vocal.strengths(), 0.0, None
        except Exception:                                    # noqa: BLE001
            return pos, ""

        lo, hi = self._snap_bounds(at) if kind == "start" else (None, None)

        if after is not None:
            lo = max(lo or 0.0, after + ops.SNAP_GAP)

        from .. import syllables as SY

        hiss = taken = None
        hissed = False
        starts = marks.get("starts") or ()
        how = cfg.get("tap_hiss_snap", "Snap to the hiss")
        mids: dict = {}                       # halfway time -> hiss end

        if kind == "start" and at is not None:
            g = self.doc.group(at[0], at[1])
            s = g.syls[at[2]] if g is not None and at[2] < len(g.syls) else None

            if s is not None and SY.hiss_led(s.text, s.roman, self._snap_lang()):
                hissed = True

                if how == "Don't snap":
                    return pos, ""

                if how == "Snap to the middle":
                    # Commit ends the word before at this very tap, so its
                    # timing cannot say whether it runs into the hiss; its
                    # spelling can ("this sun" shares one, "the sun" not).
                    joined = None

                    if after is not None and ending is not None:
                        ge = self.doc.group(ending[0], ending[1])
                        pe = (ge.syls[ending[2]] if ge is not None
                              and ending[2] < len(ge.syls) else None)
                        joined = pe is not None and SY.hiss_tail(
                            pe.text, pe.roman, self._snap_lang())

                    def middle(m, lo, at=at, joined=joined):
                        run = vocal.hiss_run(m, lo)

                        if run is None:
                            return None

                        a, b = run

                        if (joined if joined is not None
                                else self._syl_beside(at, -1, a)):
                            mids[round((a + b) / 2.0, 3)] = b

                            return round((a + b) / 2.0, 3)

                        return a

                    hiss = middle
                elif how != "Snap to the vowel":
                    hiss = vocal.hiss_start
            elif s is not None:
                led = SY.consonant_led(s.text, s.roman, self._snap_lang())

                if led:
                    starts = ops.own_attacks(
                        starts, strength, pos, led, least, lo,
                        getattr(vocal, "voiced_into", None))

            nb = self._neighbour(at, -1)

            if (nb is not None and nb.start is not None and SY.hiss_led(
                    nb.text, nb.roman, self._snap_lang())):
                taken = ops.taken_attack(starts, strength, pos, nb.start, least,
                                         getattr(vocal, "hiss_start", None))
        elif (kind == "end" and how == "Snap to the middle"
              and ending is not None):
            got = self._hiss_end_snap(vocal, pos, ending, lo,
                                      reach * ops.SNAP_SURE_REACH)

            if got is not None:
                return got

        src = self._refine_src(vocal)
        stops = (set(marks.get("ends") or ()) - set(starts)
                 if kind == "end" else ())
        place = ((lambda t, via: t if via and round(t, 3) in mids
                  else vocalmap.refine(src, t, hiss=via, side=pos,
                                       fall=t in stops))
                 if src else None)
        # A hissed word put on its vowel by the setting is not held back.
        gap = ((lambda t: vocalmap.closing(src, t)) if src and not (
            hissed and how == "Snap to the vowel") else None)

        try:
            got = ops.snap_tap(pos, kind, starts,
                               strength, marks.get("ends") or (), lo, hi,
                               reach, hiss, least, notes,
                               reach * ops.SNAP_SURE_REACH, place,
                               kind == "start" and self._next_open(at), taken,
                               gap)
        except Exception:                                    # noqa: BLE001
            return pos, ""

        if got[1] == "hiss" and round(got[0], 3) in mids:
            self._hiss_mid = (got[0], mids[round(got[0], 3)])

        return got

    HISS_TOUCH = 0.05     # a word this close to a hiss runs into it

    def _syl_beside(self, at: tuple, side: int, t: float) -> bool:
        """Whether the syllable before (side -1) or after (+1) `at` is timed
        and sung up to (from) within HISS_TOUCH of `t`."""
        nb = self._neighbour(at, side)

        if nb is None or not nb.timed:
            return False

        if side < 0:
            return nb.end is not None and nb.end >= t - self.HISS_TOUCH

        return nb.start is not None and nb.start <= t + self.HISS_TOUCH

    def _neighbour(self, at: tuple, side: int):
        """The syllable just before or after `at` in its voice, across a
        lead line's edge; None at the ends."""
        line, voice, k = at
        g = self.doc.group(line, voice)

        if g is None:
            return None

        j = k + side

        if 0 <= j < len(g.syls):
            return g.syls[j]

        if voice != 0:
            return None

        o = line + side

        if not 0 <= o < len(self.doc.lines):
            return None

        syls = self.doc.lines[o].lead.syls

        return (syls[-1] if side < 0 else syls[0]) if syls else None

    def _hiss_end_snap(self, vocal, pos: float, ending: tuple,
                       lo: float | None, far: float):
        """An end of a syllable closing on a hiss: halfway through the hiss
        when a word follows into it, at its end when none does; None when
        the spelling or the audio shows no hiss within `far`."""
        from .. import syllables as SY

        g = self.doc.group(ending[0], ending[1])
        s = g.syls[ending[2]] if g is not None and ending[2] < len(g.syls) \
            else None

        if s is None or not SY.hiss_tail(s.text, s.roman, self._snap_lang()):
            return None

        best = None

        try:
            runs = vocal.hiss_runs(pos - far - 0.3, pos + far + 0.3)
        except Exception:                                    # noqa: BLE001
            return None

        for a, b in runs:
            mid = self._syl_beside(ending, 1, b)
            target = round((a + b) / 2.0, 3) if mid else round(b, 3)
            d = abs(target - pos)

            if d > far or (lo is not None and target < lo):
                continue

            if best is None or d < best[0]:
                best = (d, target, mid, b)

        if best is None:
            return None

        if best[2]:
            self._hiss_mid = (best[1], best[3])

        return best[1], "hiss"

    def _hiss_watch(self, syl, mid: float, end: float) -> None:
        """Keep an eye on a syllable ended halfway through a hiss: once no
        word follows into the hiss, its end goes to the hiss's end."""
        if K.config().get("tap_hiss_snap") != "Snap to the middle":
            return

        w = [x for x in getattr(self, "_hiss_mids", []) if x[0] is not syl]

        w.append((syl, mid, end))

        self._hiss_mids = w[-64:]

    def _find_syl(self, syl) -> tuple | None:
        """(line, voice, k) of this very syllable object, or None."""
        held, line = M.owners(self.doc).get(id(syl), (None, 0))

        if held is not syl:
            return None

        for v, g in enumerate(self.doc.lines[line].groups()):
            for k, s in enumerate(g.syls):
                if s is syl:
                    return line, v, k

        return None

    def _hiss_recheck(self) -> str:
        """Ends left halfway through a hiss whose word after has gone (or
        moved off) go to the hiss's end, flashed; what was moved, said."""
        watch = getattr(self, "_hiss_mids", None)

        if not watch:
            return ""

        keep, moved = [], []

        for syl, mid, end in watch:
            if syl.end is None or abs(syl.end - mid) > 0.0005:
                continue                       # moved since: not ours now

            at = self._find_syl(syl)

            if at is None:
                continue

            if self._syl_beside(at, 1, end):
                keep.append((syl, mid, end))
                continue

            ops.set_time(self.doc, *at, None, end)
            moved.append((at, syl.text))

        self._hiss_mids = keep

        for at, _t in moved:
            self._flash_syl(at)

        if not moved:
            return ""

        names = ", ".join(f"“{t}”" for _a, t in moved)

        return (f" ({names} now {'ends' if len(moved) == 1 else 'end'} "
                f"where the hiss does: nothing runs into it)")

    def _flash_syl(self, at: tuple) -> None:
        """Ring one syllable amber for a second."""
        line, voice, k = at
        self.list.flashed[(line, voice)] = k

        self.list.viewport().update()

        def done(key=(line, voice), k=k):
            if self.list.flashed.get(key) == k:
                del self.list.flashed[key]
                self.list.viewport().update()

        QTimer.singleShot(1000, done)

    def _next_open(self, at: tuple | None) -> bool:
        """Whether the syllable after `at` (in its voice, or the next line's
        first for a lead's last) is still untimed."""
        if at is None:
            return False

        line, voice, k = at
        g = self.doc.group(line, voice)

        if g is not None and k + 1 < len(g.syls):
            return not g.syls[k + 1].timed

        if voice == 0 and line + 1 < len(self.doc.lines):
            nxt = self.doc.lines[line + 1].lead.syls

            return bool(nxt) and not nxt[0].timed

        return False

    def _refine_src(self, vocal) -> str:
        """The audio a snapped time is refined on: the kept stem for a vocal
        view, the song itself for a mixture one; "" when neither is here."""
        try:
            path = self.player.audio_path()

            if not path:
                return ""

            if getattr(vocal, "stems", True):
                stem = vocalmap.stem_path(path)

                return str(stem) if stem.exists() else ""

            return str(path)
        except Exception:                                    # noqa: BLE001
            return ""

    def _snap_bounds(self, at: tuple | None):
        """(lo, hi) for a start of syllable `at`: SNAP_GAP after the timed
        syllable before it in its voice, and before the timed one after."""
        if at is None:
            return None, None

        line, voice, k = at
        g = self.doc.group(line, voice)

        if g is None:
            return None, None

        prev = next((s.start for s in reversed(g.syls[:k]) if s.timed), None)

        if prev is None and k == 0 and voice == 0 and line > 0:
            prev = next((s.start for s in reversed(
                self.doc.lines[line - 1].lead.syls) if s.timed), None)

        nxt = next((s.start for s in g.syls[k + 1:] if s.timed), None)

        return (None if prev is None else prev + ops.SNAP_GAP,
                None if nxt is None else nxt - ops.SNAP_GAP)

    def _snap_lang(self) -> str:
        """The document's language for hiss_led, worked out again only when
        the words or the song info changed: this is asked on every tap."""
        meta = self.doc.meta
        now = (M.shape_rev(), meta.get("LanguageISO2"), meta.get("Language"))
        got = getattr(self, "_snap_lang_of", None)

        if got is None or got[0] is not self.doc or got[1] != now:
            got = self._snap_lang_of = (self.doc, now, self._lang())

        return got[2]

    def _repeat_after_tap(self, line: int, voice: int, k: int) -> str | None:
        """A tap that opened a line sung earlier: time the rest from there,
        only while nothing else in that lead is timed; then move to the next
        untimed thing."""
        if voice != 0 or k != 0 or not bool(K.config().get("repeat_fill",
                                                            True)):
            return None

        said = self._run_after_tap(line)

        if said:
            return said

        lead = self.doc.lines[line].lead

        if any(s.timed for s in lead.syls[1:]):
            return None

        said = ops.fill_from_repeat(self.doc, line)

        if not said:
            return None

        self.list.relayout()

        # The walk from here on, a line at a time, as far as it needs to go.
        own = self.list.walk(range(line, line + 1))

        if own:
            first = None

            for c in itertools.chain(self.list.chips_from(line + 1), own):
                first = first or c
                i, v, kk = c
                g = self.doc.group(i, v)

                if g is not None and kk < len(g.syls) and not g.syls[kk].timed:
                    self.list.set_cursor(i, v, kk)
                    break
            else:
                if first is not None and first[0] != line:
                    self.list.set_cursor(*first)

        return said + " — the next tap starts what comes after it"

    def _run_after_tap(self, line: int) -> str | None:
        """A tap that opened a line of a grouped run: time the whole run (same
        guard), then move to its first untimed thing or past it."""
        run = ops.run_at(self.doc, line)

        if run is None:
            return None

        _n, at, size = run

        for o in range(size):
            for v, g in enumerate(self.doc.lines[at + o].groups()):
                for kk, s in enumerate(g.syls):
                    if s.timed and (at + o, v, kk) != (line, 0, 0):
                        return None

        said = ops.fill_part(self.doc, line)

        if not said:
            return None

        self.list.relayout()

        last = at + size - 1
        inside = [c for c in self.list.walk(range(at, last + 1))
                  if not self.doc.group(c[0], c[1]).syls[c[2]].timed]
        after = next(iter(self.list.chips_from(last + 1)), None)
        after = [after] if after is not None else []

        if inside:
            self.list.set_cursor(*inside[0])

            g = self.doc.group(inside[0][0], inside[0][1])

            return (said + f" — the next tap times “{g.text()}” on line "
                    f"{inside[0][0] + 1}, which the copy did not have")

        if after:
            self.list.set_cursor(*after[0])

        return said + " — the next tap starts what comes after it"

    def b_repeat(self) -> None:
        """Timing ▸ From a repeat: the same, by hand, over the selection."""
        sel = self.selected() or [self.list.cursor[0]]

        self.push_undo()

        done, why, runs = [], "", set()

        for i in sel:
            run = ops.run_at(self.doc, i)

            if run is not None:
                if run[1] in runs:
                    continue

                got = ops.fill_part(self.doc, i)

                if got:
                    runs.add(run[1])
                    done.append(got)
                    continue

            if ops.repeat_source(self.doc, i) is None:
                why = why or (f"line {i + 1} repeats no line timed before it")

                continue

            got = ops.fill_from_repeat(self.doc, i)

            if got:
                done.append(got)
            else:
                why = why or (f"line {i + 1} needs one syllable timed first "
                              f"— tap its first word, then this")

        if not done:
            self.do(None)               # nothing changed: no undo step
            self.say(why or "nothing to do")
            return

        self.do(done[0] if len(done) == 1
                else f"{len(done)} lines and runs timed from earlier repeats",
                structural=True)

    def b_group(self) -> None:
        """Lines ▸ Group: the selected lines, to be timed as one wherever
        they are sung again. Again on a line of a group: ungroup it."""
        sel = self.selected() or [self.list.cursor[0]]

        self.push_undo()
        if len(sel) == 1 and ops.run_at(self.doc, sel[0]) is not None:
            self.do(ops.drop_parts(self.doc, sel))
            return

        if len(sel) < 2:
            self.do(None)
            self.say("select the lines to group — the chorus, timed once — "
                     "then Group")
            return

        said = ops.make_part(self.doc, sel)

        if said is None:
            self.do(None)
            self.say("those lines are grouped already" if tuple(
                ops.line_key(self.doc.lines[i])
                for i in range(min(sel), max(sel) + 1)) in self.doc.parts
                else "a line with no words in it cannot be grouped")
            return

        self.do(said)

    def b_alike(self) -> None:
        """Lines ▸ Sung like: the selection, sung like whichever lines are
        clicked next in the lyric (LineList.pick_alike)."""
        sel = self.selected() or [self.list.cursor[0]]

        self.list.pick_alike(sel)

    def b_auto_group(self) -> str | None:
        """Lines ▸ Group repeats: ops.auto_parts on the whole song."""
        self.push_undo()
        try:
            said = ops.auto_parts(self.doc)
        except ops.TooRepetitive as why:
            self.do(None)               # nothing changed: no undo step
            self.say(str(why))
            return None

        self.do(said)
        if said is None:
            self.say("nothing to group — no block of two or more lines is "
                     "sung again, or it is grouped already")

        return said
