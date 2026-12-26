"""The search screen."""

from __future__ import annotations

import random
import re
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF

from words import genius_roman as GR
from renderers import TEXT
from ..song_names import SONG_KEY
from ..text_shapes import SL_norm
from ..tuning import mono


class Searching:
    """The search screen."""

    def on_album(self, uri, got) -> None:
        if self.detail and self.detail.get("uri") == uri:
            self.detail["data"] = got if isinstance(got, dict) else {}

            self.update()

    def build_home(self) -> None:
        """Assemble the home shelves.

        Called on state changes only -- opening browse, new recents, a finished
        index, a track change. NEVER from paintEvent: the sampled shelf below
        would pick different songs on every frame.
        """
        songs = self.index.songs or []
        shelves: list[dict] = []

        if self.show_now_card and self.clock.tid:
            shelves.append({"title": "Now playing", "kind": "now",
                            "items": [{"id": self.clock.tid}]})

        if self.recents_tracks:
            shelves.append({"title": "Recently played", "kind": "track",
                            "items": self.recents_tracks})

        if self.recents_ctx:
            shelves.append({"title": "Jump back in", "kind": "ctx",
                            "items": self.recents_ctx})

        seed = (self.discover.get("seed") or "").strip()

        for key, title, kind in (
                ("songs", "Songs you might like", "track"),
                ("because", f"Because you played {seed}" if seed
                 else "Artists you might like", "ctx")):
            rows = self.discover.get(key) or []

            if rows:
                shelves.append({"title": title, "kind": kind, "items": rows})

        who = (self.artist() or "").split(",")[0].strip()

        for key, title, kind in (
                ("top", f"Popular by {who}" if who else "Popular", "track"),
                ("playlists", f"{who} playlists" if who else "Playlists", "ctx"),
                ("related", f"More like {who}" if who else "Related artists", "ctx"),
                ("mine", "Your playlists", "ctx")):
            rows = self.suggest.get(key) or []

            if rows:
                shelves.append({"title": title, "kind": kind, "items": rows})

        synced = [s for s in songs if s.get("synced")]
        roman = [s for s in songs if s.get("roman")]

        if synced:
            shelves.append({"title": "Word-by-word in your library",
                            "kind": "local", "items": self._sample(synced, 12)})

        if roman:
            shelves.append({"title": "Romanisable", "kind": "local",
                            "items": self._sample(roman, 12)})

        if songs:
            shelves.append({"title": "From your cache", "kind": "local",
                            "items": self._sample(songs, 12)})

        self.shelves = shelves

        if self._home is not None:
            self._home._recs_at.clear()
            self._home.build_recs()

    def _sample(self, pool: list, n: int) -> list:
        """A stable pick -- seeded on the index build time, so it only reshuffles
        when the index itself changes rather than on every repaint."""
        if len(pool) <= n:
            return list(pool)

        rnd = random.Random(int(self.index.built or 0))

        return rnd.sample(pool, n)

    def open_search(self) -> None:
        self.show_search, self.show_menu, self.show_help = True, False, False
        self.query, self.hits, self.hit_idx, self.hit_top = "", [], 0, 0
        self.local_hits, self.gq_hits = [], []
        self.gq_query = self.gq_asked = ""
        self.gq_busy, self.gq_matching = False, None

        self.gq_timer.stop()
        if not self.index.songs and not self.index.load() and not self.indexing:
            self.indexing = True

            self.toast("indexing your cached lyrics…")
            self.fetcher.request_index()

    def on_index(self, songs) -> None:
        self.indexing = False
        old = self.index.by_id

        for s in songs or []:
            was = old.get(s["id"])

            if not was:
                continue

            if not s.get("title") and was.get("title"):
                s["title"] = was["title"]

            if not s.get("artist") and was.get("artist"):
                s["artist"] = was["artist"]

        self.index.songs = songs or []
        self.index.by_id = {s["id"]: s for s in self.index.songs}
        self.index.built = time.time()
        self.index.stale = False

        self.index.save()
        self.refresh_hits()
        if self.view == "browse":
            self.build_home()

        self.toast(f"indexed {len(self.index.songs)} songs")

    def refresh_hits(self) -> None:
        self.local_hits = self.index.search(self.query, self.clock.tid)

        self.wind_genius(self.query)
        self.merge_hits()

        self.hit_top = 0

    def wind_genius(self, typed: str) -> None:
        """Restart the Genius countdown on each keystroke, or forget the answer
        when the box drops below a searchable query."""
        if len(typed.strip()) < 3:
            self.gq_timer.stop()

            self.gq_hits, self.gq_query, self.gq_asked = [], "", ""
            self.gq_busy = False
        else:
            self.gq_timer.start()

    def search_text(self) -> str:
        """Whatever search box is on screen -- the overlay's, or the browse
        tab's. Both search the lyrics, so both ask Genius."""
        if self.show_search:
            return self.query.strip()

        if self.view == "browse" and self.browse_tab == "search":
            return self.bq.strip()

        return ""

    def ask_genius(self) -> None:
        """Search Genius for the words in the box, GENIUS_TYPED_MS after the
        last one was typed. The index only holds songs whose lyrics are already
        cached here, so a line from a song never played on this machine found
        nothing at all; Genius searches the lyrics themselves."""
        q = self.search_text()

        if len(q) < 3 or q == self.gq_asked or not self.may_look():
            return

        self.gq_asked, self.gq_busy = q, True

        self.fetcher.request_gsearch(q)
        self.update()

    def on_gsearch(self, query: str, results) -> None:
        if query != self.search_text():
            return

        self.gq_busy = False
        self.gq_query, self.gq_hits = query, list(results or [])

        self.merge_hits()
        self.merge_browse_hits()
        self.update()

    def genius_rows(self, typed: str, known) -> list[dict]:
        """The Genius hits worth showing for `typed`, minus anything `known`
        (GR.key pairs) covers."""
        if not self.gq_query or not typed.startswith(self.gq_query):
            return []

        out = []

        for g in self.gq_hits:
            pair = (GR.key(g.get("title") or ""), GR.key(g.get("artist") or ""))

            if pair in known:
                continue

            out.append(g)

        return out

    def merge_hits(self) -> None:
        """Cached and Genius hits merged in one score order, the playing song
        pinned on top, duplicates shown once as cached."""
        hits = list(self.local_hits)
        here = {(GR.key(h.get("title") or ""), GR.key(h.get("artist") or ""))
                for h in hits if h.get("title")}

        for g in self.genius_rows(self.query.strip(), here):
            line = g.get("line") or ""

            hits.append({"id": "", "line": line or (g.get("title") or ""),
                         "idx": 0, "title": g.get("title") if line else "",
                         "artist": g.get("artist") or "", "next": "",
                         "here": False, "why": "genius", "genius": g,
                         "score": g.get("score") or 0.0})

        hits.sort(key=lambda h: (not h["here"], -(h.get("score") or 0.0)))

        self.hits = hits
        self.hit_idx = min(self.hit_idx, max(0, len(self.hits) - 1))

    def activate_hit(self) -> None:
        if not self.hits:
            return

        hit = self.hits[self.hit_idx]
        home = self.homep()

        if not hit["here"] and home.play_in() == "mild":
            # songs play in Mild Lyrics' player: by name (and Spotify id) there, not in Spotify
            g = hit.get("genius") or hit
            tid = str(hit.get("id") or "")

            if re.fullmatch(r"[A-Za-z0-9]{22}", tid) and not SONG_KEY.fullmatch(tid):
                home.play({"kind": "track", "name": g.get("title") or "", "sub": g.get("artist") or "",
                           "uri": f"spotify:track:{tid}"})
            else:
                home.play_by_name(g.get("title") or "", g.get("artist") or "")

            self.show_search = False

            return

        if hit.get("why") == "genius":
            self.gq_matching = hit["genius"]

            self.fetcher.request_gmatch(hit["genius"])
            self.toast("finding it on Spotify…")
            return

        if hit["here"]:
            for ln in self.lines:
                if ln["start"] is not None and SL_norm(ln["text"]) == SL_norm(hit["line"]):
                    self.jump_to_line(ln["start"])

                    self.user_scroll_until = 0.0

                    break

            self.toast("jumped to line")
        else:
            if self.listen.holds("play"):
                return

            self.fetcher.request_play(f"spotify:track:{hit['id']}")

            self.skip_at = mono()

            self.toast("playing…")

        self.show_search = False

    def on_gmatch(self, hit, track) -> None:
        """What Spotify had for the Genius song that was clicked."""
        want = self.gq_matching or {}

        if not hit or hit.get("id") != want.get("id"):
            return

        self.gq_matching = None
        name = " — ".join(x for x in (hit.get("title") or "",
                                      hit.get("artist") or "") if x)

        if not track or not track.get("uri"):
            self.toast(f"not on Spotify: {name} — playing it in Mild Lyrics" if name
                       else "not on Spotify — playing it in Mild Lyrics")
            self.homep().play_here({"kind": "track", "name": hit.get("title") or "",
                                    "sub": hit.get("artist") or ""})

            self.show_search = False

            return

        if self.listen.holds("play"):
            return

        self.fetcher.request_play(track["uri"])

        self.skip_at = mono()

        self.toast("playing " + (track.get("name") or name))

        self.show_search = False

        if self.view == "browse":
            self.close_browse()

    def _paint_search(self, p, W: int, H: int) -> None:
        f = self.ui_font(max(11, W * 0.0098))
        fb = self.ui_font(max(12, W * 0.0118), QFont.Weight.Black)
        fs = self.ui_font(max(9, W * 0.0080))
        fm, fmb, fms = QFontMetricsF(f), QFontMetricsF(fb), QFontMetricsF(fs)
        rowh = max(30.0, fm.height() * 2.15)
        rows_shown = 10
        self.hit_top = max(0, min(self.hit_top, len(self.hits) - rows_shown))
        self.hit_top = min(self.hit_top, self.hit_idx)
        self.hit_top = max(self.hit_top, self.hit_idx - rows_shown + 1, 0)
        shown = self.hits[self.hit_top:self.hit_top + rows_shown]
        box = QRectF(0, 0, min(W * 0.82, 900.0),
                     96 + max(1, len(shown)) * rowh + 16)

        box.moveCenter(QPointF(W / 2, H / 2))

        p.fillRect(self.rect(), QColor(6, 6, 9, 190))
        p.setPen(QColor(234, 234, 234, 40))
        p.setBrush(QColor(20, 20, 25, 244))
        p.drawRoundedRect(box, 18, 18)
        p.setBrush(Qt.BrushStyle.NoBrush)

        p.setFont(fb)
        p.setPen(TEXT)
        self._paint_field(p, self.q_field,
                          QRectF(box.x() + 26, box.y() + 18,
                                 box.width() - 52, fmb.height() * 1.4),
                          fmb, "search every cached lyric…")
        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 115))

        n = len(self.index.songs)
        pos = f"{self.hit_idx + 1}/{len(self.hits)}  " if len(self.hits) > 10 else ""
        note = (f"{pos}{len(self.hits)} of {n} songs" if self.query else
                (f"{n} songs indexed" if n else f"indexing… {self.index_n}"))
        gn = sum(1 for h in self.hits if h.get("why") == "genius")

        if self.gq_busy:
            note += " · asking Genius…"
        elif gn:
            note += f" · {gn} from Genius"

        p.drawText(QRectF(box.x() + 26, box.y() + 18 + fmb.height() * 1.4,
                          box.width() - 52, fms.height() * 1.4),
                   int(Qt.AlignmentFlag.AlignLeft),
                   f"{note}   ↑↓ pick   Enter play   Esc close")

        self.search_rects = []

        for k, hit in enumerate(shown):
            i = self.hit_top + k
            ry = box.y() + 92 + k * rowh
            row = QRectF(box.x() + 14, ry, box.width() - 28, rowh)

            if i == self.hit_idx:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(234, 234, 234, 26))
                p.drawRoundedRect(row, 8, 8)
                p.setBrush(Qt.BrushStyle.NoBrush)

            p.setFont(f)
            p.setPen(QColor(234, 234, 234, 235 if i == self.hit_idx else 175))
            p.drawText(QRectF(row.x() + 14, ry, row.width() - 200, rowh * 0.62),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                       fm.elidedText(hit["line"], Qt.TextElideMode.ElideRight,
                                     row.width() - 210))
            p.setFont(fs)
            p.setPen(QColor(234, 234, 234, 130))

            who = " — ".join(x for x in (hit["title"], hit["artist"]) if x)

            if hit["here"]:
                who = "playing now" + (f" · {who}" if who else "")
            elif hit.get("why") == "genius":
                who = "Genius" + (f" · {who}" if who else "")
            elif not who:
                who = hit.get("next") or hit["id"]

            p.drawText(QRectF(row.x() + 14, ry + rowh * 0.55, row.width() - 28, rowh * 0.4),
                       int(Qt.AlignmentFlag.AlignLeft),
                       fms.elidedText(who, Qt.TextElideMode.ElideRight, row.width() - 28))
            self.search_rects.append((i, row))
