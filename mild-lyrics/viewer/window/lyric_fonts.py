"""The fonts in use, and how large."""

from __future__ import annotations

import pathlib
import re
import threading

from PyQt6.QtGui import QFont, QFontDatabase, QFontMetricsF

from drawing import gpu_canvas as GC, local_fonts as LFN
from drawing.local_fonts import font_key as _font_key, split_font
from ..fonts import (
    fetch_font, fetch_weights, FONT_DIR, FONT_REV, load_cached_fonts, weights_missing,
)
from ..text_shapes import FONT_STACK, WGHT_AXIS


class LyricFonts:
    """The fonts in use, and how large."""

    def lyric_px(self) -> float:
        return max(19.0, min(46.0, self.width() * 0.0255)) * self.font_scale

    def _font_later(self, tell: bool = False) -> None:
        """Off-thread half of finding a font: only downloads here; the registering and
        the repaint have to happen where Qt lives. `tell`: a name nobody has is said."""
        fam, weight = split_font(self.font_name)
        here = LFN.files_of(fam, deep=True)[1] if fam and not self._font_weights_due() else []

        if here:                      # installed, listed under another name (Windows)
            self.font_ready.emit(str(here[0]))
            return

        path = fetch_font(fam, weight) if fam else None     # at once when already downloaded

        if path is not None:
            fetch_weights(path)       # its single weights, where wanted (Linux; static families)
            self.font_ready.emit(str(path))
        elif tell and split_font(self.font_name)[0] == fam:
            self.font_ready.emit("")

    def _font_weights_due(self) -> bool:
        """Whether the chosen font is a downloaded family whose single weights are due
        (fetch_weights): fetched once, after startup, for fonts downloaded before."""
        path = self._fetched_font()

        return path is not None and weights_missing(path)

    def _fetched_font(self) -> pathlib.Path | None:
        """Where the chosen font's file is, or would be, once this program has fetched it."""
        family = split_font(self.font_name)[0]
        safe = re.sub(r"[^A-Za-z0-9 _-]", "", family or "").strip()

        return FONT_DIR / f"{safe.replace(' ', '_')}.v{FONT_REV}.ttf" if safe else None

    def font_file(self) -> str:
        """The lyric font's file when the app fetched it itself (so other programs cannot see it), else ""."""
        path = self._fetched_font()

        return str(path) if path is not None and path.is_file() else ""

    def on_font_ready(self, path: str) -> None:
        """What _font_later found, put to use; "" where it found nothing."""
        before = self.family

        if not path:
            self.toast(f"no font called {self.font_name!r} — using {before.replace(GC.ALIAS, '')}")
            return

        GC.register_fonts(FONT_DIR)
        if not self.resolve_font():
            return

        self.layout_cache.clear()
        self.drop_pixmaps()
        self._marq.clear()
        if self.family != before:
            self.toast(f"font: {self.family.replace(GC.ALIAS, '')}")

        self.update()

    def load_cached_fonts(self) -> None:
        load_cached_fonts()

    def resolve_font(self, online: bool = False) -> bool:
        """Settle on a family: the one asked for, else the first stocked one;
        returns whether found. `online`: one not here is looked for on a thread, every installed
        file and then Google Fonts, and on_font_ready says how it went. An installed font is
        loaded from its files where Qt misses it or draws it wrong (GC.register_local)."""
        want, self.font_weight = split_font(self.font_name)

        if online:
            LFN.refresh()                       # it may have been installed just now

        def pick():
            have = set(QFontDatabase.families())

            if not want:
                return None

            fold = {f.lower(): f for f in have}
            own = (want + GC.ALIAS).lower()     # our downloaded copy before one installed here

            if own in fold:
                return fold[own]

            here = GC.register_local(want)

            if here is not None:
                return here

            if want in have:
                return want

            if want.lower() in fold:
                return fold[want.lower()]

            loose = {_font_key(f.replace(GC.ALIAS, "")): f for f in
                     sorted(have, key=lambda f: (not f.endswith(GC.ALIAS), len(f)), reverse=True)}

            return loose.get(_font_key(want))

        got = pick()

        if got is None and want:        # downloaded, under a name of its own?
            got = min(GC.families_of(self._fetched_font()), key=len, default=None)

        if got is not None:
            self.family = got

            if online and self._font_weights_due():   # a font downloaded before, chosen again
                threading.Thread(target=self._font_later, daemon=True).start()

            return True

        if want and online:
            threading.Thread(target=self._font_later, args=(True,), daemon=True).start()

        have = set(QFontDatabase.families())
        self.family = GC.first_family(FONT_STACK, have) or FONT_STACK[-1]

        return not want

    def _weight(self, fallback):
        """The pinned weight, or the one this call asked for.

        Pinning replaces the heaviest step rather than flattening everything:
        the design leans on the difference between the lyrics and the chrome
        around them, and a single weight everywhere loses that.
        """
        if self.font_weight is None:
            return fallback

        return QFont.Weight(max(1, min(900, self.font_weight)))

    @staticmethod
    def _weigh(f: QFont, w) -> QFont:
        """Set a weight both by setWeight and on the wght axis (multi-axis
        variable fonts need the axis). Hinted as the app font is (GC.hinted): a font
        built here is measured unresolved, and with Windows' FreeType default hinting
        its whole-pixel advances put a popping word's letters up to 2px off where the
        painter, resolving the font against the app's, drew the word."""
        GC.hinted(f)
        f.setWeight(w)
        if WGHT_AXIS is not None:
            try:
                f.setVariableAxis(WGHT_AXIS, float(int(w)))
            except Exception:
                pass

        return f

    def lyric_font(self, background: bool = False) -> QFont:
        return self._lyric_face(background)[0]

    def lyric_fm(self, background: bool = False) -> QFontMetricsF:
        """Metrics for the lyric font, built once per face rather than per ask.

        `word_lifts` wants the line height on every active line on every frame,
        and building a QFontMetricsF means building a QFont to ask it about.
        """
        return self._lyric_face(background)[2]

    def lyric_font_key(self) -> str:
        """The lyric font as a string for the drawn-line cache key, kept with
        the face."""
        return self._lyric_face(False)[1]

    def _lyric_face(self, background: bool):
        """(font, name, metrics) for the lyric type, memoised by family, size
        and weight; shared, never mutated."""
        key = (self.family, int(self.lyric_px() * (0.66 if background else 1.0)),
               self.font_weight)
        got = self._font_memo.get(key)

        if got is None:
            f = self._weigh(QFont(self.family, key[1]),
                            self._weight(QFont.Weight.Black))

            if len(self._font_memo) > 32:
                self._font_memo.clear()

            got = self._font_memo[key] = (f, f.toString(), QFontMetricsF(f))

        return got

    def _small_face(self, share: float) -> QFont:
        """The bold lyric font at `share` of its size, for what stands by a line (readings,
        romanisation); asked several times a line each frame, so kept, and never changed by who asks."""
        key = ("small", self.family, int(self.lyric_px() * share))
        got = self._font_memo.get(key)

        if got is None:
            if len(self._font_memo) > 32:
                self._font_memo.clear()

            got = self._font_memo[key] = self._weigh(QFont(self.family, key[2]), QFont.Weight.Bold)

        return got

    @property
    def ui_family(self) -> str:
        """The family everything but the lyrics is drawn in: the Font
        setting's, or with "Font applies to: lyrics" the built-in stack's."""
        if self.font_where != "lyrics" or not self.font_name:
            return self.family

        if not self._stock_family:
            have = set(QFontDatabase.families())
            self._stock_family = GC.first_family(FONT_STACK, have) or FONT_STACK[-1]

        return self._stock_family

    @property
    def ui_weight(self) -> int | None:
        """The pinned weight where ui_family is the Font setting's, else None."""
        return self.font_weight if self.ui_family == self.family else None

    def ui_font(self, px: float, weight=QFont.Weight.DemiBold) -> QFont:
        f = GC.hinted(QFont(self.ui_family, max(8, int(px))))
        pinned = self.ui_weight is not None and weight >= QFont.Weight.Black

        return self._weigh(f, self._weight(weight) if pinned else weight)

    def face_font(self, px: float, weight=QFont.Weight.Black) -> QFont:
        """The lyric family at a size of the caller's choosing."""
        f = QFont(self.family, max(8, int(px)))

        return self._weigh(f, self._weight(weight)
                           if weight >= QFont.Weight.Black else weight)
