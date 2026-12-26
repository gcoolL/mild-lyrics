"""The mouse and keys on the old browse pages."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from online import pasted_links as PLK
from words import genius_roman as GR
from ..artwork import art_url
from ..tuning import mono
from .asking_first import HELD_SAYS


class BrowseInput:
    """The mouse and keys on the old browse pages."""

    # ----------------------------------------------------------- browse input
    def browse_hit(self, pos) -> tuple | None:
        """Topmost thing under the cursor. Walked backwards so the top bar,
        which is registered last, beats any card drawn underneath it."""
        for kind, payload, r in reversed(self.browse_rects):
            if r.contains(pos):
                return (kind, payload)

        return None

    def browse_key(self, ev) -> None:
        k, mods = ev.key(), ev.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if k == Qt.Key.Key_Escape:
            if self.browse_tab == "search" and self.bq:
                self.bq, self.bq_hits, self.bq_sel = "", [], 0
            else:
                self.close_browse()

            return

        if k in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            tabs = ["home", "search", "queue"]
            i = tabs.index(self.browse_tab) if self.browse_tab in tabs else 0
            self.browse_tab = tabs[(i + (-1 if k == Qt.Key.Key_Backtab else 1)) % 3]

            self.set_browse_tab(self.browse_tab)
            return

        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.browse_activate()
            return

        if self.browse_tab == "search":
            if k == Qt.Key.Key_Up:
                self.bq_sel = max(0, self.bq_sel - 1)

                return

            if k == Qt.Key.Key_Down:
                self.bq_sel = min(max(0, len(self.bq_hits) - 1), self.bq_sel + 1)

                return

            used, changed = self.field_key(self.bq_field, ev)

            if used:
                if changed:
                    self.refresh_browse_hits()

                return
        else:
            if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                self.browse_scroll_target += 150 * (1 if k == Qt.Key.Key_Down else -1)
                return

            if ev.text() and ev.text().isprintable() and ev.text() != " ":
                self.browse_tab = "search"

                self.bq_field.replace(ev.text())
                self.refresh_browse_hits()
                return

        self.transport_key(k, shift)

    def transport_key(self, k, shift: bool) -> bool:
        """The playback keys that keep working outside the lyrics view.

        Deliberately a small named subset rather than the whole key handler:
        music carries on while you browse, so skip/seek/pause should still
        respond, but nothing that edits or reveals lyrics belongs here.
        """
        if k == Qt.Key.Key_Space:
            self.player_do("PlayPause")
        elif k in (Qt.Key.Key_Left, Qt.Key.Key_Comma):
            self.seek_song(self.song_position() - 5)
        elif k in (Qt.Key.Key_Right, Qt.Key.Key_Period):
            self.seek_song(self.song_position() + 5)
        elif k == Qt.Key.Key_N:
            self.skip_at = mono()

            self.player_do("Next")
        elif k == Qt.Key.Key_P:
            self.skip_at = mono()

            self.player_do("Previous")
        elif k == Qt.Key.Key_M:
            self.show_menu = not self.show_menu
        else:
            return False

        return True

    def set_browse_tab(self, tab: str) -> None:
        """Switch tab and fetch whatever that tab needs, if it has gone stale."""
        self.browse_tab = tab
        self.browse_scroll = self.browse_scroll_target = 0.0

        if tab == "queue" and mono() - self.queue_at > 5:
            self.fetcher.request_queue()

    def browse_press(self, ev) -> None:
        if self.browse_tab == "search" and self.bq_field.press(
                ev.position(),
                bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            self.field_drag = self.bq_field

            return

        hit = self.browse_hit(ev.position())

        if not hit:
            return

        kind, payload = hit

        if kind in ("lyrics_btn", "now"):
            self.close_browse()
        elif kind == "tab":
            self.set_browse_tab(payload)
        else:
            self.browse_activate(payload, kind)

    def browse_move(self, ev) -> None:
        self.last_move = mono()
        hit = self.browse_hit(ev.position())

        if hit != self.browse_hover:
            self.browse_hover = hit

            self.update()

        if self.browse_tab == "search" and self.bq_field.under(ev.position()):
            self.set_cursor(Qt.CursorShape.IBeamCursor)
            return

        self.set_cursor(Qt.CursorShape.PointingHandCursor if hit
                        else Qt.CursorShape.ArrowCursor)

    def browse_wheel(self, ev) -> None:
        self.browse_scroll_target -= ev.angleDelta().y() * 0.7

    def browse_activate(self, payload=None, kind: str = "") -> None:
        """Play whatever was picked, then go back to the lyrics for it."""
        if payload is None:
            if self.browse_tab != "search" or not self.bq_hits:
                return

            payload, kind = self.bq_hits[min(self.bq_sel, len(self.bq_hits) - 1)], "hit"

        uri = payload.get("uri") or ""

        if kind == "queue" and payload.get("_at") is not None and self.queue_of == self.connect.WHO:
            if self.connect.jump(payload["_at"]):       # Mild Connect: there, on the device that plays
                self.close_browse()

            return

        if not uri and payload.get("genius"):
            self.gq_matching = payload["genius"]

            self.fetcher.request_gmatch(payload["genius"])
            self.toast("finding it on Spotify…")
            return

        if not uri and payload.get("id"):
            uri = f"spotify:track:{payload['id']}"

        if not uri or self.listen.holds("play"):
            return

        if kind == "queue":
            self.fetcher.request_skip(uri, payload.get("uid") or "")
        else:
            self.fetcher.request_play(uri)

        self.skip_at = mono()

        self.toast("playing…")
        self.close_browse()

    def refresh_browse_hits(self) -> None:
        """Local matches immediately; the catalogue arrives later, if reachable."""
        self.bq_sel = 0
        self.browse_scroll = self.browse_scroll_target = 0.0
        local = []

        if len(self.bq) >= 2:
            for h in self.index.search(self.bq, self.clock.tid, limit=12):
                named = h.get("why") == "name"

                local.append({"section": "In your lyrics", "uri": "",
                              "id": h.get("id", ""),
                              "name": (h.get("title") or h.get("line", ""))[:80],
                              "sub": (h.get("artist", "") if named
                                      else "\u201c" + h.get("line", "")[:70] + "\u201d"),
                              "art": "", "ms": 0})

        self.bq_local = local

        self.wind_genius(self.bq)
        self.merge_browse_hits()
        if len(self.bq) >= 2:
            self.bq_busy = True

            self.fetcher.request_catsearch(self.bq)
        else:
            self.bq_busy = False

    def merge_browse_hits(self) -> None:
        """The catalogue, then this machine's own lyrics, then the songs only
        Genius could name -- those last are the ones a typed LINE finds, since
        Spotify's search reads names and not words."""
        hits = list(self.bq_cat) + list(self.bq_local)
        known = {(GR.key(h.get("name") or ""), GR.key(h.get("sub") or ""))
                 for h in hits}

        for g in self.genius_rows(self.bq.strip(), known):
            hits.append({"section": "On Genius", "uri": "", "id": "",
                         "name": g.get("title") or "",
                         "sub": (g.get("artist") or "")
                                + (f" · \u201c{g['line'][:60]}\u201d"
                                   if g.get("line") else ""),
                         "art": art_url(g.get("art") or ""), "ms": 0,
                         "genius": g})

        self.bq_hits = hits
        self.bq_sel = min(self.bq_sel, max(0, len(self.bq_hits) - 1))

    def paste_to_play(self) -> None:
        """Ctrl+V on the lyrics plays what was pasted: Spotify links and URIs,
        other links via the home page, bare ids, or the first song a search
        finds."""
        text = (QApplication.clipboard().text() or "").strip()

        if not text:
            self.toast("nothing to paste")
            return

        if self.listen.holds("play"):
            return

        link = PLK.find(text)

        if link is not None and (link.service != "spotify" or not self.homep().online
                                 or link.kind not in ("track", "album", "id")):
            self.toast("reading the pasted id…" if link.kind == "id" else
                       f"reading the pasted {PLK.NAMES[link.service]} link…")
            self.homep().play_link(text)
            return

        if link is not None and link.kind == "id":      # a song's or an album's: only the player can say
            self.toast("looking up the pasted id…")
            self.fetcher.request_play_id(link.id)
            return

        if link is not None:
            self.fetcher.request_play(f"spotify:{link.kind}:{link.id}")
            self.toast(f"playing the pasted {link.kind}")
            return

        if PLK.is_url(text):
            self.toast("that link is no song, album, artist or playlist this knows")
            return

        query = " ".join(text.split())[:200]
        self.paste_q = query

        self.toast(f"looking for “{query[:60]}” on Spotify…")
        self.fetcher.request_catsearch(query)

    def on_id_played(self, sid: str, got) -> None:
        if not got:
            self.toast("that id is no Spotify track or album — kept what was playing")
            return

        name = got.get("name") or ""

        self.toast(f"playing the pasted {got.get('kind') or 'id'}"
                   + (f" — {name}" if name else ""))

    def on_catsearch(self, query: str, results) -> None:
        hq = getattr(self, "home_q", None)

        if hq and query == hq[0]:
            self.home_q = None                  # the home page's song by name: its answer, its toast

            self.homep().found_by_name(hq[1], results)
            if query != self.bq:
                return

        if query == getattr(self, "paste_q", None):
            self.paste_q = None
            song = next((r for r in results or []
                         if r.get("kind") == "Track" and r.get("uri")), None)

            if song is None:
                self.toast("nothing on Spotify for that — kept what was playing")
            else:
                self.fetcher.request_play(song["uri"])
                self.toast(f"playing {song.get('name') or 'it'}"
                           + (f" — {song['sub']}" if song.get("sub") else ""))

            if query != self.bq:
                return

        if query != self.bq:
            return

        self.bq_busy = False
        self.bq_cat = list(results or [])

        self.merge_browse_hits()
        self.update()

    def start_backfill(self, auto: bool = False) -> None:
        """Fill in the song names the index never learned.

        note_title only fires for tracks played while the app is open, so a
        2000-song cache arrives with a handful of names and every browse shelf
        would show raw 22-character ids. `auto` (the home screen's own run):
        only songs not yet looked for this run, and quiet unless it named some.
        """
        if not self.may_look():
            if not auto:
                self.toast(HELD_SAYS if self.held() else "you're offline: song names can be filled in once you're online")

            return

        tried = self.__dict__.setdefault("_backfill_tried", set())
        ids = [s["id"] for s in (self.index.songs or []) if not s.get("title")
               and not (auto and s["id"] in tried)]

        if not ids:
            if not auto:
                self.toast("all songs already named")

            return

        tried.update(ids)

        self._backfill_auto = auto
        self._backfill_left = len(ids)
        self.backfill_n, self.backfill_total = 0, len(ids)

        if not auto:
            self.toast(f"filling in song names… ({len(ids)})")

        self.fetcher.request_backfill(ids)

    def on_backfill_progress(self, done: int, total: int) -> None:
        self.backfill_n, self.backfill_total = done, total

        if done and done % 500 < 25:
            self.index.save()

    def on_backfill(self, rows) -> None:
        if rows is None:
            self.backfill_total = 0

            self.index.save()
            self.build_home()

            left = sum(1 for x in (self.index.songs or []) if not x.get("title"))
            named = getattr(self, "_backfill_left", 0) - left

            if not getattr(self, "_backfill_auto", False) or named > 0:
                self.toast(f"song names filled in; {left} could not be found" if left else "song names filled in")

            self.update()
            return

        if rows is False:                       # stopped for Offline: those still unnamed are looked for again
            self.backfill_total = 0

            self._backfill_tried -= {s["id"] for s in (self.index.songs or []) if not s.get("title")}

            self.index.save()
            self.update()
            return

        for r in rows:
            if r.get("name"):
                self.index.note_title(r["id"], r["name"], r.get("artist", ""))

        self.build_home()

    def on_queue(self, got) -> None:
        if not isinstance(got, dict) or self.queue_of:
            return

        # listening along in Spotify: the sharer's queue stands in for ours (fetch ahead reads it)
        self.queue_items = self.listen.spotify_queue(got.get("items") or [])
        self.queue_cur = got.get("current")
        self.queue_at = mono()

        self.fetch_ahead_scan()
        self.update()

    def on_suggest(self, got) -> None:
        if isinstance(got, dict):
            self.suggest = got
            self.suggest_for = got.get("artist") or ""

            if self._home is not None:
                self._home._recs_at.pop("song", None)    # the shelf built before it came is stale

            self.build_home()
            self.update()

    def on_discover(self, got) -> None:
        if isinstance(got, dict):
            self.discover = got
            self.discover_at = mono()

            self.build_home()
            self.update()

    def on_recents(self, tracks, contexts) -> None:
        self.recents_tracks = list(tracks or [])
        self.recents_ctx = list(contexts or [])
        self.recents_at = mono()

        self.build_home()
        self.update()
