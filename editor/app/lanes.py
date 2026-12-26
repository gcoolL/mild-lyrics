"""A lane for each singer."""

from __future__ import annotations

from .. import keys as K
from ..audio import waveform
from ..widgets import theme as T


class Lanes:
    """A lane for each singer."""

    # --------------------------------------------------------------- lanes
    def toggle_lanes(self) -> None:
        self.wave.lanes_all = not self.wave.lanes_all

        K.remember(lanes_all=self.wave.lanes_all)
        self._lane_note()
        self.wave.update()

    def _lane_note(self) -> None:
        """"+1 hidden · Show all 4 voices", or nothing when all of them fit."""
        total, shown = self.wave.lane_counts()
        cap = self.wave.MAX_LANES
        many = total > cap

        self.lanes_btn.setVisible(many)
        self.lanes_note.setVisible(many and not self.wave.lanes_all
                                   and not self.classic())
        self.lanes_note.setText(f"+{total - cap} hidden")
        self.lanes_btn.setText(f"Show {cap} voices" if self.wave.lanes_all
                               else f"Show all {total} voices")

        self.wave.set_tall(T.px(float(K.config().get("wave_height",
                                                     waveform.TALL))))

    def _who(self) -> None:
        """The song's name at the right of the new toolbar."""
        title = str(self.doc.meta.get("Title") or self.player.title() or "")
        artist = str(self.doc.meta.get("Artist") or self.player.artist() or "")
        album = str(self.doc.meta.get("Album") or "")

        self.title_lbl.setText(title or "untitled")
        self.artist_lbl.setText(" · ".join(x for x in (artist, album) if x))
