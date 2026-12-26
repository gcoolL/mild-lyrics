"""A new song: its cover, its colours, and everything of the old one let go."""

from __future__ import annotations

import threading

from PyQt6.QtGui import QImage, QPixmap

from popups import debug_hud as DH
from ..artwork import art_bytes, ART_GIVE_UP
from ..event_log import _flog_caller, follow_log
from ..pictures import blurred_cover, image_format, luma_of, palette_of
from ..song_names import _plain_name
from ..tuning import mono


class TrackChange:
    """A new song: its cover, its colours, and everything of the old one let go."""

    def song_key(self):
        """The playing song by what it is rather than by which player's id,
        or None where the player has not said enough to tell."""
        m = self.clock.meta or {}
        title, artist = _plain_name(m.get("title", "")), _plain_name(m.get("artist", ""))

        if not title:
            return None

        return (title, artist, float(m.get("length") or 0.0))

    @staticmethod
    def same_song(a, b) -> bool:
        """Two song_keys naming one song: the names, and the length within
        two seconds where both players said one."""
        if a is None or b is None or a[:2] != b[:2]:
            return False

        return not (a[2] and b[2]) or abs(a[2] - b[2]) <= 2.0

    def reset_track(self, status: str, keep: bool = False, onto: bool = False) -> None:
        """Start this track's lyrics again and say what is awaited; `keep` (R)
        leaves the words up until a better answer replaces them. `onto`: they are in the
        column already (lyric_join), which stays where it is."""
        follow_log("player", "reset_track", status=status, keep=keep,
                   was_live=getattr(self, "live_shown", lambda: None)(),
                   tid=self.clock.tid,
                   caller=_flog_caller())
        self.unfollow_editor(pause=False)

        self.dropped = self.dropped_art = None
        self.dropped_from = ""
        self.from_editor = False
        self.own_body = None
        self.reloading = self.clock.tid if keep else None

        if not keep:
            self.lines, self.raw, self.body, self.synced = [], [], None, False
            self._drawn = []
            self._drawn_words = []

            self.beat.clear()

            self.est, self.est_tid = {}, None

            self._est_gen += 1

        if not keep and not onto:
            if self.autoscroll_at is not None and self.view == "lyrics":
                self.stop_autoscroll()      # it was the last song's: this one's words start where they are sung

            self.layout_cache.clear()
            self.drop_pixmaps()
            self.activation.clear()

            self.line_rects = []

            self._marq.clear()

            self.scroll = self.scroll_target = self.content_h = 0.0
            self.user_scroll_until = 0.0
            self.hover_idx = -1

        self.track_at = mono()
        self._section = 0
        self._viz_ch = [0.0] * 12
        self._viz_ch1 = [0.0] * 12
        self._viz_hue: dict[int, int] = {}
        self._viz_tone = 1.0
        self._viz_lvl = self._viz_kick = self._viz_lvl1 = self._viz_kick1 = 0.0
        self._viz_sec = 0.0
        self.status_text = status

        if self.clock.tid:
            self.restore_dropped()
            self.fetcher.request(self.clock.tid, self.fetch_meta(), self.sources(),
                                 self.source_order(), self.ne_graft, self.fold_adlibs,
                                 self.uncensor, self.roster())

    def _load_art(self, url: str) -> None:
        """Load a cover off the GUI thread (QImage only), returning its url
        with the picture or None."""
        began = DH.now()
        raw = art_bytes(url)
        img = QImage()

        if not raw or not img.loadFromData(raw, image_format(raw)):
            DH.TRACE.art_loaded(began, False)
            self.art_ready.emit(url, None)
            return

        try:
            triple = (img, blurred_cover(img), palette_of(img), luma_of(img))
        except Exception:                                # noqa: BLE001
            self.art_ready.emit(url, None)
            return

        DH.TRACE.art_loaded(began, True)
        self.art_ready.emit(url, triple)

    def colours_ahead(self, url: str, put) -> None:
        """A cover's colours before its song plays: `put(palette)`, on a worker thread."""

        def load() -> None:
            try:
                raw, img = art_bytes(url), QImage()

                if raw and img.loadFromData(raw, image_format(raw)):
                    put(palette_of(img))
            except Exception:                            # noqa: BLE001
                pass

        threading.Thread(target=load, daemon=True, name="colours-ahead").start()

    def look_own(self) -> bool:
        """Whether the colours in use are the playing song's cover's: for a moment after a song
        change they are still the last one's."""
        if self.dropped_art is not None and self.dropped_art == self.clock.tid:
            return True

        got = self._motion_look

        if (got is not None and self.motion_art and got[0] == self.motion_key
                and self.palette is got[1][1]):
            return True

        return self._still_of == self.art_url

    def on_art(self, url: str, triple, dropped: bool = False) -> None:
        """A cover to draw, only if it is still the one asked for (`art_url`);
        a dropped picture (`dropped`) holds until the song changes."""
        if not dropped and url != self.art_url:
            return

        if triple is None:
            self._art_fails[url] = self._art_fails.get(url, 0) + 1

            if self._art_fails[url] < ART_GIVE_UP:
                self.art_url = ""

            return

        self._art_fails.pop(url, None)
        if (not dropped and self.dropped_art is not None
                and self.dropped_art == self.clock.tid):
            return

        img, blurred, palette, *luma = triple
        w, h = img.width(), img.height()

        if w != h and w > 0 and h > 0:             # covers are drawn square: crop, never stretch
            s = min(w, h)
            img = img.copy((w - s) // 2, (h - s) // 2, s, s)

        self.art_full = QPixmap.fromImage(img)
        self.art_full_of = (self.clock.tid, "") if dropped else (None, url)
        self._still_look = (QPixmap.fromImage(blurred), palette,
                            luma[0] if luma else luma_of(img))
        self._still_of = None if dropped else url

        self.art_gen += 1
        self.apply_look()

    def on_motion_look(self, key: str, look) -> None:
        """Take the wall, palette and wash from a middle frame of the animated
        cover."""
        if key != self.motion_key or not look:
            return

        blurred, palette, luma = look
        self._motion_look = (key, (QPixmap.fromImage(blurred), palette, luma))

        self.apply_look()

    def apply_look(self) -> None:
        """Put the wall, the palette and the brightness the window is drawn in
        on screen: the animated cover's where one is showing, the still's
        otherwise -- and a picture dropped on the song beats both, as it
        does in the cover's own square (see motion_frame)."""
        want = getattr(self, "_still_look", None)
        got = getattr(self, "_motion_look", None)
        dropped = (self.dropped_art is not None
                   and self.dropped_art == self.clock.tid)

        if (got is not None and got[0] == self.motion_key and self.motion_art
                and self.motion_key and not dropped):
            want = got[1]

        if want is None:
            return

        bg, palette, luma = want

        if bg is self.art_bg and palette is self.palette:
            return

        self.art_bg, self.palette, self.art_luma = bg, palette, luma

        self.art_gen += 1
