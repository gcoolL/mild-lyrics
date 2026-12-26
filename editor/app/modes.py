"""Edit, time and preview, and the bars that fit each."""

from __future__ import annotations

from PyQt6.QtCore import QTimer

from .. import keys as K
from ..widgets import glass as G, theme as T
from .widgets import TAP_LABELS


class Modes:
    """Edit, time and preview, and the bars that fit each."""

    # ---------------------------------------------------------------- modes
    def fit_bars(self) -> None:
        if not self.classic():
            return

        holder = self.transport_scroll.widget()

        if holder is not None:
            holder.setMinimumWidth(holder.sizeHint().width())
            self.transport_scroll.setFixedHeight(
                holder.sizeHint().height() + 4)

        self.fit_ribbon()

    def fit_ribbon(self) -> None:
        """Give the scroller exactly the ribbon's height, and no more.

        Recomputed rather than fixed: the height follows the zoom, and a
        scroller left at last size clips the captions after Ctrl+=.
        """
        want = self.ribbon.sizeHint().height()
        bar = self.ribbon_scroll.horizontalScrollBar()

        if bar is not None and bar.isVisible():
            want += bar.sizeHint().height()

        self.ribbon.setMinimumWidth(self.ribbon.sizeHint().width())
        self.ribbon_scroll.setFixedHeight(want + 2)

    def set_mode(self, mode: str) -> None:
        if mode != "drag":
            self.bar.cancel()

        self.list.set_mode(mode)
        self.sync_pad.setVisible(mode == "timing")
        self.bar_box.setVisible(mode == "drag")
        self.mode_seg.set_value(mode)
        self._set_mode_bits()
        self._tap_hint()
        if not self.classic():
            self._show_tools()

        self.fit_bars()
        if mode == "preview":
            self.list.follow = self.follow_box.isChecked()

        if mode == "drag":
            row = self.list.next_row or self.list.next_to_time()

            if row is not None:
                self.list.arm(*row)

            self.fill_bar()
            self.say("drag sync — drag across the bar as the row is sung")

        self.list.viewport().update()

    def _tap_mode(self) -> str:
        """Which voices tapping walks, from the settings.

        The old boolean is read where the new key is missing, so a session
        that had ad-libs switched off keeps them off.
        """
        got = K.config()
        want = str(got.get("tap_mode") or "")

        if want in TAP_LABELS:
            return want

        return "all" if got.get("tap_adlibs", True) else "lead"

    def _tapping(self, label: str) -> None:
        mode = next((k for k, v in TAP_LABELS.items() if v == label), "all")
        self.list.tap_mode = mode

        K.remember(tap_mode=mode, tap_adlibs=(mode != "lead"))
        self.say(f"tapping: {label.lower()}")
        self._tap_hint()

    def _tap_hint(self) -> None:
        """Amber, while the cursor is on a word the tapping choice leaves out:
        the timing keys (which will not time it), and the tapping choices
        that would. Put back the moment it is on a word that is tapped, or
        the choice is switched."""
        if not hasattr(self, "sync_pad"):
            return

        voice = self.list.cursor[1]
        off = (self.list.mode in ("timing", "drag") and self.doc.lines
               and not self.list.taps(voice))
        want = {"all"} | ({"bg"} if voice else {"lead"})
        marks = [(b, off) for name, (b, _l) in self.sync_pad.buttons.items()
                 if name.startswith("sync_")]

        marks += [(b, off and mode in want)
                  for mode, b in self.tap_seg.buttons.items()]
        marks.append((self.tap_box, off))
        for w, on in marks:
            if (w.property("warn") == "1") != bool(on):
                w.setProperty("warn", "1" if on else "")
                G.restyle(w)

    def _tap_refused(self, voice: int, text: str) -> None:
        """A timing key on a word the tapping choice leaves out: nothing
        stamped, a line saying why, and the tapping choice flashed amber --
        the thing to change, where the eye will find it."""
        kind = "an ad-lib" if voice else "a line word"
        now = TAP_LABELS.get(self.list.tap_mode, "")

        self.say(f"not timed — “{text}” is {kind}, and tapping is set to "
                 f"{now}. Switch Tapping (amber) to time it.")
        self._tap_hint()
        for w in (self.tap_seg, self.tap_box):
            w.setProperty("flash", "1")
            G.restyle(w)

        def done():
            for w in (self.tap_seg, self.tap_box):
                w.setProperty("flash", "")
                G.restyle(w)

        QTimer.singleShot(1200, done)

    def _follow(self, on: bool) -> None:
        self.wave.follow = on
        self.list.follow = on

    def toggle_fold(self) -> None:
        folded = not self.wave.isHidden()

        self.wave.setVisible(not folded)
        self._fold_look()

        K.remember(wave_folded=folded)

    def _fold_look(self) -> None:
        """The fold button's word, and the timing pad measured both ways."""
        folded = self.wave.isHidden()
        new = not self.classic()
        pad = self.sync_pad

        self.fold_btn.setText(("Show ▼" if folded else "Hide ▲") if new
                              else ("unfold ▼" if folded else "fold ▲"))
        pad.set_slim(True)

        self._pad_slim = pad.sizeHint().width()

        pad.set_slim(False)

        self._pad_two = max(T.px(360 if new else 300), pad.sizeHint().width())

        self._fit_pad()

    def _fit_pad(self) -> None:
        """The timing pad in one row beside a folded waveform, where the
        window has the width; in two rows otherwise."""
        edge = self.strip_lay.contentsMargins()
        room = (self.strip_w.width() - edge.left() - edge.right()
                - self.strip_lay.spacing()
                - self.wave_box.minimumSizeHint().width())
        slim = self.wave.isHidden() and room >= self._pad_slim

        self.sync_pad.set_slim(slim)
        # The floor stays the two rows', so the window can still be narrowed.
        self.sync_pad.setMinimumWidth(min(self._pad_two, self._pad_slim)
                                      if slim else self._pad_two)
        self.sync_pad.setMaximumWidth(self._pad_slim if slim else self._pad_two)
