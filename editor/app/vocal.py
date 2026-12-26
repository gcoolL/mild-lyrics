"""The separated vocal: shown, played and timed from."""

from __future__ import annotations

import pathlib

from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QScrollArea, QVBoxLayout,
)

from .. import keys as K, ops, vocalmap
from ..start import _reason
from .common import _freed, AUDIO


class Vocal:
    """The separated vocal: shown, played and timed from."""

    # ------------------------------------------------------------ the model
    def _vocal_ready(self) -> str:
        """The song whose separated vocal (map and stem) is on disk, or ""."""
        wave = getattr(self, "wave", None)

        if wave is None or wave.vocal is None or not self.player.can_hear():
            return ""

        path = self.player.audio_path()

        if not path:
            return ""

        try:
            return path if vocalmap.stem_path(path).exists() else ""
        except Exception:                                # noqa: BLE001
            return ""

    def sync_vocal_mix(self) -> None:
        """Offer the control, or explain why it is not on offer."""
        path = self._vocal_ready()
        on = bool(path)

        for w in (self.voc_slider, self.voc_amt, self.voc_lbl):
            w.setEnabled(on)

        tip = "How much of the backing to turn down, leaving the vocal."

        if not on:
            if not self.player.can_hear():
                tip = "Local audio only."
            elif getattr(getattr(self, "wave", None), "vocal", None) is None:
                tip = "Turn on Vocal view first."
            else:
                tip = "Turn Vocal view off and on again to enable this."

            if self.voc_slider.value():
                self.voc_slider.setValue(0)

        for w in (self.voc_slider, self.voc_amt, self.voc_lbl):
            w.setToolTip(tip)

        self._vocal_label()
        # Shown as the vocal arrives or goes, not at the next mode switch.
        self._set_mode_bits()

    def _restore_vocal_mix(self) -> None:
        """Put the vocal slider back where it was left, on a freshly separated
        song when the setting is not 0, and say so."""
        want = int(K.config().get("vocal_mix", 0) or 0)
        want = max(0, min(100, want))

        if not want or not self.voc_slider.isEnabled():
            return

        if self.voc_slider.value() == want:
            self._vocal_apply()
        else:
            self.voc_slider.setValue(want)

    def _vocal_label(self) -> None:
        v = self.voc_slider.value()

        self.voc_amt.setText("mix" if not v else
                             ("stem" if v >= 100 else f"{v}%"))

    def _vocal_mix(self, v: int) -> None:
        """The slider moved. The render waits for the hand to stop."""
        self._vocal_label()
        if not self.voc_slider.isEnabled():
            return

        K.remember_soon(vocal_mix=int(v))
        if v <= 0 or v >= 100:
            self._voc_render.stop()
            self._vocal_apply()
            return

        self._voc_render.start()

    def _vocal_apply(self) -> None:
        """Put the mix the slider is asking for onto the speakers."""
        path = self._vocal_ready()

        if not path or self._voc_busy:
            return

        level = self.voc_slider.value() / 100.0
        want = str(path)

        if level > 0:
            try:
                if level >= 1.0:
                    want = str(vocalmap.stem_path(path))
                else:
                    ready = vocalmap.blend_path(path, level)

                    if not ready.exists():
                        self._vocal_render(path, level)
                        return

                    want = str(ready)
            except Exception as exc:                     # noqa: BLE001
                self.say(f"could not use the separated vocal — {exc}")
                return

        if self.player.heard() != want:
            self.player.hear(want)

        self.say("the song as it is" if level <= 0 else
                 ("the separated vocal alone" if level >= 1.0 else
                  f"the vocal up, the backing at {100 - self.voc_slider.value()}%"))

    def _vocal_render(self, path: str, level: float) -> None:
        """Mix one off the main thread, then come back and play it."""
        self._voc_busy = True

        def job(say):
            return vocalmap.blend(path, level, say)

        def got(res, err):
            self._voc_busy = False

            if path != self._vocal_ready():
                self._vocal_apply()     # another song was opened meanwhile
                return

            if err or not res:
                self.say(f"could not mix the vocal — {_reason(err) or 'nothing came back'}")
                return

            if abs(self.voc_slider.value() / 100.0 - level) > 1e-6:
                self._vocal_apply()
                return

            self.player.hear(str(res))
            self.say(f"the vocal up, the backing at "
                     f"{100 - self.voc_slider.value()}%")

        if not self.run(job, got):
            self._voc_busy = False      # refused: or no mix would ever be made again

    def b_vocal_view(self) -> None:
        """Put the separated vocal's spectrogram behind the words.

        The separation is the slow part and it is done once per song, kept on
        disk by `vocalmap` -- so this is a minute the first time somebody
        opens a song and nothing the second.
        """
        if self.wave.vocal is not None:
            self.wave.show_vocal = not self.wave.show_vocal
            self.wave.show_marks = self.wave.show_vocal

            if self.wave.show_vocal:
                self.wave.show_spec = False

            self.wave.update()
            self._set_mode_bits()
            self.say("vocal view on" if self.wave.show_vocal
                     else "back to the envelope")
            if not self.wave.show_vocal and K.config().get("spec_on", False):
                self._spec_show(True)

            return

        path = self.player.audio_path() or getattr(self.wave, "_from", "")

        if not path:
            self.say("open the audio file first — there is nothing to separate")
            return

        own = "" if vocalmap.has_map(path) else vocalmap.find_own(path)

        self._vocal_build(path, own)

    def b_spectrogram(self) -> None:
        """Menu: the mixture's spectrogram on or off, kept for next time."""
        on = not (self.wave.show_spec and not self.wave.show_vocal)

        K.remember(spec_on=on)
        self._spec_show(on)
        if self.drawer.isVisible():
            self.drawer.refresh()

    def _spec_show(self, on: bool, auto: bool = False) -> None:
        """Show or hide the spectrogram, building it first if need be.
        `auto`: a song opening, which never takes the strip from Vocal view."""
        if not on:
            if self.wave.show_spec:
                self.wave.show_spec = False

                self.wave.update()
                self.say("back to the envelope")

            return

        def show(res) -> None:
            self.wave.spec = res

            if auto and self.wave.show_vocal:
                return

            self.wave.show_spec = True
            self.wave.show_vocal = self.wave.show_marks = False
            self.wave.claimed = None

            self.wave.update()
            self._set_mode_bits()
            self.say("spectrogram — the whole mix, so drums and all")

        if self.wave.spec is not None:
            show(self.wave.spec)
            return

        path = self.player.audio_path() or getattr(self.wave, "_from", "")

        if not path:
            if not auto:
                self.say("open the audio file first — there is nothing to draw")

            return

        def job(say):
            return vocalmap.VocalMap.mixture(path, say=say)

        def got(res, err):
            if err or res is None:
                self.say(f"no spectrogram — {_reason(err) or 'nothing came back'}")
                return

            if path != (self.player.audio_path()
                        or getattr(self.wave, "_from", "")):
                return              # another song was opened meanwhile

            show(res)

        self.say("drawing the spectrogram…")
        # Its own lane: on the main one a song opening refused it, the
        # waveform being read there at the same moment.
        self.run(job, got, lane="spec")

    def b_vocal_own(self) -> None:
        """Use a vocal somebody already has (a stem pack, UVR, the artist's)
        instead of separating one with demucs."""
        path = self.player.audio_path() or getattr(self.wave, "_from", "")

        if not path:
            # A dialogue, not the status line: cut to one row, it read as
            # the button doing nothing (Spotify songs with no kept copy).
            box = _freed(QMessageBox(self))

            box.setWindowTitle("Use own vocal")
            box.setText("The vocal is lined up with the song's audio, and "
                        "this song has none here yet.")

            fetch = box.addButton("Fetch audio", QMessageBox.ButtonRole.AcceptRole)
            pick = box.addButton("Open audio file…", QMessageBox.ButtonRole.ActionRole)

            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is fetch:
                self.fetch_audio(then=lambda p: p and self.b_vocal_own())
            elif box.clickedButton() is pick:
                self.open_audio("")
                if self.player.audio_path() or getattr(self.wave, "_from", ""):
                    self.b_vocal_own()

            return

        # Only a folder that exists: Windows' native dialogue may not open
        # on one it cannot see (a Store Python's private AppData copy).
        start = pathlib.Path(path).parent
        start = str(start) if "://" not in path and start.is_dir() else ""
        own, _f = QFileDialog.getOpenFileName(
            self, "Your separated vocal", start, AUDIO)

        if not own:
            return

        self.wave.vocal = None

        self._vocal_build(path, own)

    def b_vocal_separate(self) -> None:
        """Throw away this song's kept vocal and separate it with demucs."""
        path = self.player.audio_path() or getattr(self.wave, "_from", "")

        if not path:
            self.say("open the audio file first — there is nothing to separate")
            return

        vocalmap.forget(path)

        self.wave.vocal = None

        self.sync_vocal_mix()
        self._vocal_build(path, "", separate=True)

    def _vocal_build(self, path: str, own: str = "", separate: bool = False) -> None:
        """Build (or read back) the vocal view, from `own` when given."""
        from .. import stem

        split = separate or not (own or vocalmap.has_map(path))
        ok, why = stem.available(separate=split)

        if not ok:
            self.say(why + "; Spectrogram draws the song without them")

            # A dialogue too: on the status line alone the button seemed to
            # do nothing, and Snap taps with it (it needs this vocal view).
            fix = ("Run the setup again and say yes to \u201cSeparating the "
                   "vocal\u201d, or give it a vocal you have with Use own "
                   "vocal\u2026" if split else "Run the setup again.")

            QMessageBox.information(
                self, "The vocal view needs more installed",
                why[0].upper() + why[1:] + ".\n\n" + fix + " Snap taps, Marks "
                "and the vocal report need the vocal view too.")
            return

        quick = bool(K.config().get("voc_quick", False))

        def job(say):
            got = vocalmap.VocalMap.build(path, stems=True, say=say, own=own,
                                          quick=quick)

            # Worked out here, off the window's thread: the marks are a
            # second of pitch tracking, and asked for first by the strip's
            # paint they froze the editor for that second the moment the
            # view came on.
            got.marks()
            got.flux()
            return got

        def got(res, err):
            if path != (self.player.audio_path()
                        or getattr(self.wave, "_from", "")):
                return              # another song was opened meanwhile

            if err or res is None:
                why = _reason(err) or "nothing came back"

                self.say(f"no vocal view — {why}")
                QMessageBox.warning(self, "No vocal view", f"No vocal view — {why}")
                return

            spans = self._sung_spans()
            fit = res.agrees(spans)

            if spans and not fit.get("trusted"):
                ask = QMessageBox.question(
                    self, "This may not be the same recording",
                    f"This audio doesn't seem to match the recording this "
                    f"lyric was timed against.\n\n"
                    f"{fit.get('why') or ''}\n\n"
                    f"Show it anyway?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No)

                if ask != QMessageBox.StandardButton.Yes:
                    self.wave.vocal = None

                    self.sync_vocal_mix()
                    self.say(f"vocal view not shown — "
                             f"{fit.get('why') or 'wrong song'}")
                    return

                self.say("vocal view — shown at your say-so; the audio and "
                         "the lyric do not agree")

            self.wave.vocal = res
            self.wave.show_vocal = self.wave.show_marks = True
            self.wave.show_spec = False
            self.wave._pix = None

            self._mark_claims()
            self.wave.update()
            self.sync_vocal_mix()
            self._restore_vocal_mix()

            marks = res.marks()
            agree = fit.get("separation")

            self.say(f"vocal view — {len(marks['starts'])} place(s) the "
                     f"singing starts, {len(marks['entrances'])} of them out "
                     f"of silence"
                     + (f"; the audio agrees with the lyric by {agree} points"
                        if agree is not None else ""))

        self.say(f"reading your vocal — {pathlib.Path(own).name}…" if own
                 else "separating the vocal…")
        self.run(job, got)

    def b_snap_taps(self) -> None:
        """Snap taps to vocal attacks, on or off (V by default)."""
        on = not bool(K.config().get("tap_attack_snap", False))

        K.remember(tap_attack_snap=on)

        said = "taps snap to vocal attacks" if on else "taps land where pressed"

        if on and self.wave.vocal is None:
            from .. import stem

            ok, why = stem.available(separate=False)

            said += (" — once the vocal view is on" if ok
                     else f" — but {why.split(' — ')[0]}")

        self.say(said)

    def b_vocal_marks(self) -> None:
        if self.wave.vocal is None:
            self.say("nothing to mark yet — turn the vocal view on first")
            return

        self.wave.show_marks = not self.wave.show_marks

        self._mark_claims()
        self.wave.update()
        self.say("marks on" if self.wave.show_marks else "marks off")

    def _mark_claims(self) -> None:
        """Work out which marks the document accounts for, for the strip;
        recomputed per edit while marks are shown."""
        if self.wave.vocal is None or not self.wave.show_marks:
            self.wave.claimed = None

            return

        rows = list(range(len(self.doc.lines)))
        got = ops.claims(self.doc, rows, self.wave.vocal.marks()["starts"])
        self.wave.claimed = got["usable"]

    def _sung_spans(self) -> list:
        """Every stretch the document says somebody is singing in."""
        return [(s.start, s.end if s.end is not None else s.start + 0.1)
                for ln in self.doc.lines for g in ln.groups()
                for s in g.syls if s.timed]

    def vocal_report(self) -> None:
        """What the vocal does and does not say about this document: trust on
        this song, ambiguous marks, stranded words. Changes no timing."""
        if self.wave.vocal is None:
            self.say("separate the vocal first — Vocal view")
            return

        vm = self.wave.vocal
        rows = self._timing_scope()
        marks = vm.marks()
        dlg = _freed(QDialog(self))

        dlg.setWindowTitle("Vocal report")
        dlg.resize(720, 560)

        box = QVBoxLayout(dlg)
        head = QLabel("")

        head.setProperty("hint", "1")
        head.setWordWrap(True)
        box.addWidget(head)

        row = QHBoxLayout()

        row.addWidget(QLabel("count a word as near a mark within"))

        reach = QDoubleSpinBox()

        reach.setRange(0.02, 1.0)
        reach.setSingleStep(0.01)
        reach.setDecimals(2)
        reach.setSuffix(" s")
        reach.setValue(float(K.config().get("snap_reach", ops.RADIUS)))
        row.addWidget(reach)
        row.addStretch(1)
        box.addLayout(row)

        report = QLabel("")

        report.setWordWrap(True)
        report.setFont(QFont("monospace", 10))

        scroll = QScrollArea()

        scroll.setWidgetResizable(True)
        scroll.setWidget(report)
        box.addWidget(scroll, 1)

        def measure():
            far = reach.value()
            got = ops.claims(self.doc, rows, marks["starts"])
            fit = ops.consistency(self.doc, rows, marks["starts"])
            bias, voted = ops.vocal_bias(self.doc, rows, marks["starts"], far)

            head.setText(
                f"{len(marks['starts'])} place(s) the vocal starts something, "
                f"{len(marks['entrances'])} of them out of real silence. "
                f"{voted} of your words sit within {far:.2f}s of one, "
                f"{bias * 1000:+.0f} ms from it on average. Nothing here "
                f"changes a timing — to move words, use Time selection, "
                f"which knows what the words are.")

            out = [
                "HOW FAR THE MARKS CAN BE TRUSTED ON THIS SONG",
                f"  {fit['covered'] * 100:.0f}% of your words have a mark of "
                f"their own ({fit['heads']} words)",
                f"  of {len(fit['words'])} words sung three times or more, "
                f"{fit['tight']} agree across their repeats to within "
                f"{ops.TIGHT} ms",
                f"  median spread between repeats: {fit['spread']:.0f} ms",
                "",
            ]

            if fit["words"]:
                out.append("  the least repeatable, worst first —")
                for word, n, offs, sp in fit["words"][:8]:
                    shown = " ".join("  —  " if o is None else f"{o:+4d}"
                                     for o in offs[:8])

                    out.append(f"    {word:<10} sung {n:>2}   {shown}"
                               f"   spread {sp:>3} ms")

                out.append("")

            out += [
                "WHICH MARKS ARE READABLE",
                f"  {len(got['owner'])} belong to one syllable and no other",
                f"  {len(got['contested'])} have two syllables near them — "
                f"drawn dotted, and read as evidence for neither",
                f"  {len(got['orphan'])} have no timed syllable near them at "
                f"all — a breath, a leak, or a word not timed yet",
                "",
            ]

            adrift = ops.stranded(self.doc, rows, marks["starts"], reach=far,
                                  bias=bias)

            if adrift:
                out.append(f"WORDS SITTING MORE THAN {far:.2f}s FROM ANYTHING "
                           f"THE VOCAL DOES  ({len(adrift)})")
                out.append("  worth another listen; nothing has been moved —")
                for i, v, w, d in adrift[:14]:
                    g = self.doc.group(i, v)
                    runs = g.words() if g else []
                    text = g.word_text(runs[w]) if g and w < len(runs) else "?"

                    out.append(f"    line {i + 1:<4} {text:<16} {d:.2f}s away")

                if len(adrift) > 14:
                    out.append(f"    … and {len(adrift) - 14} more")

            report.setText("\n".join(out))

        reach.valueChanged.connect(lambda _v: measure())
        measure()

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)

        btn.rejected.connect(dlg.reject)
        btn.accepted.connect(dlg.reject)
        box.addWidget(btn)
        dlg.exec()
        K.remember(snap_reach=reach.value())

    def _timing_scope(self):
        """The lines a timing command applies to: the selection, or all."""
        return self.selected() or list(range(len(self.doc.lines)))

    def b_from_first(self) -> None:
        """Time the lines whose first word has been placed; others are passed
        over."""
        rows = self._timing_scope()
        vocal = self.wave.vocal
        starts = ends = notes = bias = None
        voted = 0

        if vocal is not None:
            marks = vocal.marks()
            starts, ends = marks["starts"], marks["ends"]
            notes = set(vocal.notes())
            bias, voted = ops.vocal_bias(self.doc, list(range(len(self.doc.lines))),
                                         starts)

        self.push_undo()

        said, done = [], 0

        for i in rows:
            got = (ops.from_first(self.doc, i, 0, starts, bias, ends=ends, weak=notes)
                   if vocal is not None else ops.from_first(self.doc, i, 0))

            if got:
                done += 1
                said.append(got)

        if not done:
            self.do(None)               # nothing changed: no undo step
            self.say("no line here has its first word timed and the rest not")
            return

        self.do(said[0] if done == 1 else
                f"timed {done} line(s) from their first words"
                + (f", aimed {bias:+.3f}s off the attack the way this file "
                   f"does ({voted} words voted)" if voted >= 8 else ""),
                structural=False)

    def b_fill_gaps(self) -> None:
        rows = self._timing_scope()

        self.push_undo()
        self.do(ops.fill_gaps(self.doc, rows,
                              float(K.config().get("snap_gap", ops.MAX_GAP))),
                structural=False)
