"""The queue, charts, and the library's songs, artists, albums and files."""

from __future__ import annotations

import pathlib
import re
import time

from PyQt6.QtCore import QRectF, QTimer

import plugins as PL
from music import library as LIB, play_log as PLG
from sound import sound_quality as SQ
from words import saves
from music.offline_songs import KINDS
from .common import _ago, _row_of, _when, FILTERS, W_


class Lists:
    """The queue, charts, and the library's songs, artists, albums and files."""

    def queue_there(self) -> bool:
        """Whether the queue shown is another device's (Mild Connect), whatever is queued here."""
        cn = getattr(self.v, "connect", None)

        return cn is not None and self.v.queue_of == cn.WHO

    def page_queue(self, p, x, y, w, L) -> float:
        v = self.v

        if self.player.active and not self.queue_there():
            pl = self.player
            q = pl.queue
            note = "Playing in Mild Lyrics" + (" · autoplay on" if self.v.home_autoplay and not pl.only else "")

            if self.v.sleeper.choice != "off":
                note += " · sleep timer: " + self.v.sleeper.said()

            y = self.list_head(p, x, y, w, "queue", note, action="Clear queue", action_kind="clear_queue")
            rows = [{"head": "NOW PLAYING"}]
            cur = pl.current

            if cur:
                rows.append(dict(self.local_item(cur), _on=True, _n="", _qi=pl.idx))

            # (the clock: what is learnt about a queued song, its cover or length, is put on it in place)
            rows += self.made("queue", (q, tuple(q), pl.idx, self.kinds.rev, int(time.monotonic() // 5)),
                              lambda: self._coming_rows(q, pl.idx + 1))

            auto = any(t.get("_auto") for t in q[pl.idx + 1:])

            if self.v.home_autoplay and not auto and self.net_down:
                rows.append({"head": "AUTOPLAY · OFFLINE, WAITING FOR A CONNECTION…"})
            elif self.v.home_autoplay and not auto and self.auto_want:
                rows.append({"head": "AUTOPLAY · FINDING SONGS LIKE THESE…"})

            return self.past_queues(p, x, self.table(p, x, y, w, rows), w)

        mine = v.queue_of and PL.players().get(v.queue_of)      # a plugin's player tells its own

        if mine:
            tells = mine.get("queue") is not None
            y = self.list_head(p, x, y, w, "queue", f"Playing from {mine['app']} · "
                               + ("its own queue" if tells else "its plugin does not say what plays next"))
        else:
            y = self.list_head(p, x, y, w, "queue", "Playing from Spotify · drag any song onto Queue to add it",
                               action="Clear queue", action_kind="clear_queue")

        rows = []

        if v.queue_cur:
            rows += [{"head": "NOW PLAYING"}, dict(v.queue_cur, kind="track", _on=True, _n="")]

        queued = [r for r in v.queue_items or [] if r.get("src") == "queued"]
        nextup = [r for r in v.queue_items or [] if r.get("src") != "queued"]
        n = 1

        if queued:
            rows.append({"head": "NEXT IN QUEUE"})
            for r in queued:
                rows.append(dict(r, kind="track", _n=n, _q=True))
                n += 1

        was = None

        for r in nextup[:40]:
            auto = r.get("src") == "autoplay"       # a paired device's (Mild Connect)

            if auto != was:
                rows.append({"head": "AUTOPLAY · SONGS LIKE THESE" if auto else "UP NEXT"})

                was = auto

            rows.append(dict(r, kind="track", _n=n, _q=True))
            n += 1

        recs = [] if v.queue_of else (self._recs.get(v.home_mode) or [])[:4]

        if recs:
            rows.append({"head": "THEN, FROM YOUR SUGGESTIONS"})
            for r in recs:
                rows.append(dict(r, _n=n, _shown=r.get("why") or ""))    # the reason shows; `sub` stays the artist
                n += 1

        if len(rows) <= 2 and not v.queue_at:
            return self.past_queues(p, x, self.empty(p, x, y, w, "Reading the queue…"), w)

        return self.past_queues(p, x, self.table(p, x, y, w, rows), w)

    def _coming_rows(self, q: list[dict], at: int) -> list[dict]:
        """The queue's rows from `at` on: the listener's songs, then autoplay's."""
        mine = [i for i in range(at, len(q)) if not q[i].get("_auto")]
        auto = [i for i in range(at, len(q)) if q[i].get("_auto")]
        rows, n = [], 1

        for head, idxs in (("UP NEXT", mine), ("AUTOPLAY · SONGS LIKE THESE", auto)):
            was = None

            for i in idxs:
                guest = bool(q[i].get("guest"))         # suggested by someone listening along

                if guest != was:
                    rows.append({"head": "ADDED BY A LISTENER" if guest else head})

                    was = guest

                rows.append(dict(self.local_item(q[i]), _n=n, _qi=i))
                n += 1

        return rows

    def past_queues(self, p, x, y, w) -> float:
        """Earlier queues of Mild Lyrics' own player under the queue: a click plays one on from
        where it was left, and the queue now is kept in its place."""
        S, past = self.S, self.player.past

        if not past or getattr(self.v.listen, "role", "") == "hear":
            return y

        y += S(26)
        self.text(p, QRectF(x, y, w, S(18)), "EARLIER QUEUES", 11.5, W_.Bold, self.a(0.45), elide=False)
        y += S(26)
        for k, old in enumerate(past):
            q, i = old["queue"], max(0, min(int(old.get("idx") or 0), len(old["queue"]) - 1))
            it = self.local_item(q[i])
            r = QRectF(x, y, w, S(56))
            hot = self.hot("past_queue", k) or self.hot("past_forget", k)

            if hot:
                self.rr(p, r, S(10), self.a(0.07))

            self.cover(p, QRectF(x + S(10), y + S(8), S(40), S(40)), it.get("art", ""), S(6), it.get("name", ""),
                       label=False)

            pos = int(old.get("pos") or 0)
            ago = _ago(time.time() - float(old.get("at") or 0))
            tw = w - S(74) - S(44)

            self.text(p, QRectF(x + S(62), y + S(8), tw, S(22)),
                      f"{it.get('name', '')} · {it.get('sub', '')}" if it.get("sub") else it.get("name", ""),
                      14.5, W_.DemiBold, self.a(0.95))
            self.text(p, QRectF(x + S(62), y + S(30), tw, S(18)),
                      f"{len(q)} songs · left at song {i + 1}, {pos // 60}:{pos % 60:02d} · {ago}",
                      12.5, W_.Medium, self.a(0.55))
            self.hit("past_queue", k, r)
            if hot:
                xr = QRectF(r.right() - S(40), y + S(14), S(28), S(28))

                self.icon(p, "x", xr.adjusted(S(7), S(7), -S(7), -S(7)),
                          self.a(0.95 if self.hot("past_forget", k) else 0.5))
                self.hit("past_forget", k, xr)

            y += S(60)

        return y

    def queue_back(self, k: int) -> None:
        self.release_pin_for("mild")
        if not self.player.back_to(k):
            self.say("That queue could not be played")
            return

        QTimer.singleShot(0, self.autoplay_fill)

        cur = self.player.current or {}

        self.say(f"Back to {cur.get('title', 'that queue')}")

    def page_charts(self, p, x, y, w, L) -> float:
        which = self.filters.get("charts", self.shelf_chart())
        uri = self.cat.chart_uri(which)
        sub = "Spotify charts, with the lyric timing each song has here" if self.online else \
            (self.cat.get("pl:" + uri) or {}).get("sub") or "Playing here in Mild Lyrics"
        y = self.list_head(p, x, y, w, "charts", sub, ["Global", "Viral 50", "Your country"])
        rows = self.chart_rows(which)

        if rows is None:
            return self.empty(p, x, y, w, self.off_say("Charts load") if self.offline else
                              "This chart could not be loaded; it is asked again shortly."
                              if self.cat.failed("pl:" + uri) else "Loading the chart…")

        return self.table(p, x, y, w, rows, extra=["ALBUM"] if self.bp == "L" else [], context=None)

    def page_recent(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "recent", "From every player Mild Lyrics follows, on this computer")
        rows = self.made("recent", (*self.heard_key(), time.strftime("%Y-%m-%d")), self._recent_rows)

        if not rows:
            return self.empty(p, x, y, w, "Nothing logged yet. Every song you play while Mild Lyrics is open, "
                                          "from any player it follows, lands here.")

        return self.table(p, x, y, w, rows, extra=["PLAYER"], end="AT", context=[])

    def _recent_rows(self) -> list[dict]:
        rows = []

        for day, plays in PLG.by_day(self.log.recent(200)).items():
            rows.append({"head": day})

            for r in plays:
                r = self.local_history(r)

                rows.append(dict(_row_of(r), _x=[r.get("player", "")], _n="",
                                 _end=time.strftime("%H:%M", time.localtime(r.get("t", 0)))))

        return rows

    def page_songs(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "songs", "Liked songs and everything you have played", FILTERS)
        f = self.filters.get("songs", "All")
        key = (self.liked_rows, f, self.sorts.get("songs", ""), *self.heard_key(), *self.kinds_key())
        rows = self.made("songs", key, lambda: self._song_rows(f))

        if not rows:
            return self.empty(p, x, y, w, "No songs match." if f != "All" else "Nothing here yet.")

        return self.table(p, x, y, w, rows, extra=["ALBUM"], sort="songs")

    def _song_rows(self, f: str) -> list[dict]:
        """The Songs page's rows: the likes, then what was played, each song once."""
        seen, rows = set(), []

        for r in self.liked_rows:
            k = (r.get("name", "") + "|" + r.get("sub", "")).lower()

            if k not in seen:
                seen.add(k)
                rows.append(dict(r, _x=[r.get("album", "")]))

        for r in self.log.recent(400):
            k = (r.get("title", "") + "|" + r.get("artist", "")).lower()

            if k not in seen:
                seen.add(k)
                rows.append(dict(_row_of(r), _x=[r.get("album", "")]))

        return self._numbered(self.by_sort("songs", [r for r in rows if self.matches(r, f)])[:500])

    @staticmethod
    def _numbered(rows: list[dict]) -> list[dict]:
        for i, r in enumerate(rows):
            r["_n"] = i + 1

        return rows

    def page_liked(self, p, x, y, w, L) -> float:
        liked = self.liked_rows
        y = self.list_head(p, x, y, w, "liked", f"{len(liked)} songs · newest first · drop songs on Liked songs in the "
                                                "sidebar to add them", FILTERS,
                           action=self.dl_label(liked), action_kind="dl_liked")
        f = self.filters.get("liked", "All")
        rows = self.made("liked page", (liked, f, self.sorts.get("liked", ""), *self.kinds_key()),
                         lambda: self._numbered(self.by_sort("liked", [dict(r, _x=[r.get("album", "")])
                                                                       for r in liked if self.matches(r, f)])[:2000]))

        if not rows:
            return self.empty(p, x, y, w, "Nothing liked yet. Use the heart on any song, or right-click it."
                              if not liked else "No liked songs match.")

        return self.table(p, x, y, w, rows, extra=["ALBUM"], sort="liked")

    def page_artists(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "artists", "Followed, then your most played")
        items = [dict(a, kind="artist") for a in self.library.artists()]
        have = {a["name"].lower() for a in items}

        for a in self.spot.get("artists") or []:
            if a.get("name", "").lower() not in have:
                items.append(dict(a, kind="artist"))
                have.add(a.get("name", "").lower())

        known = self.artist_uris()

        for name, n in self.log.top_artists(365, 24):
            if name.lower() not in have:
                uri, art = self.artist_face(name, known)

                items.append({"kind": "artist", "name": name, "sub": f"{n} play{'s' if n != 1 else ''}", "uri": uri, "art": art})

        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

        if not items:
            return self.empty(p, x, y, w, "Follow artists from their page, or play some, and they show here.")

        return self.tiles(p, x, y, w, items, cols, round_=True)

    def page_albums(self, p, x, y, w, L) -> float:
        if self.offline:
            items = self.albums_here()
            n = len(items)
            y = self.list_head(p, x, y, w, "albums", f"{n:,} album{'s' if n != 1 else ''} with songs on this computer")

            if not items:
                return self.empty(p, x, y, w, "Albums you download, or play songs from, show here while you're offline.")

            return self.tiles(p, x, y, w, items, {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp])

        y = self.list_head(p, x, y, w, "albums", "Saved in your library")
        theirs = self.spot.get("albums")
        items = self.made("albums", (self.library.rev, theirs, len(theirs or ())), lambda: self._album_tiles(theirs))
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

        if not items:
            return self.empty(p, x, y, w, "Albums you save from their page show here.")

        return self.tiles(p, x, y, w, items, cols)

    def _album_tiles(self, theirs: list | None) -> list[dict]:
        """Albums saved here, then Spotify's (`theirs`) that are not among them."""
        items = [dict(a, kind="album") for a in self.library.albums()]
        have = {LIB.entity_key(a) for a in items}

        return items + [a for a in (dict(a, kind="album") for a in theirs or []) if LIB.entity_key(a) not in have]

    def page_playlists(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "playlists", "Yours and ones you follow", action="New playlist",
                           action_kind="new_pl", more=("New smart playlist", "new_smart"))
        items = [{"kind": "playlist", "uri": "liked", "name": "Liked songs", "sub": f"{len(self.liked_rows)} songs",
                  "art": ""}]

        items += [dict(a, kind="playlist") for a in self.all_playlists()]

        have = {i["uri"] for i in items}

        for it in (self.top_picks(self.spot.get("feed") or []) if self.online else self.my_mixes()):
            if it["uri"] not in have:
                have.add(it["uri"])
                items.append(dict(it, sub="Made for you"))

        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

        return self.tiles(p, x, y, w, items, cols)

    def lyric_files(self) -> list[dict]:
        if self.lyr_files is not None:
            return self.lyr_files

        out = []
        rooms = [(saves.chosen(self.v.save_fetched_dir), "Fetched"), (saves.EDITOR, "Made by you")]

        for room, what in rooms:
            try:
                files = list(pathlib.Path(room).glob("*.ttml"))
            except OSError:
                files = []

            for f in files:
                stem = f.stem
                artist, _, title = stem.partition(" - ")

                if not title:
                    artist, title = "", stem

                try:
                    st = f.stat().st_mtime

                    with f.open("rb") as ttml:
                        head = ttml.read(1500).decode("utf-8", "replace")
                except OSError:
                    continue

                timing = re.search(r'itunes:timing="(\w+)"', head)
                k = "w" if timing and timing.group(1).lower() == "word" else "l"

                out.append({"kind": "file", "name": title, "sub": artist, "path": str(f), "_k": k,
                            "_x": [what, _when(st)], "t": st, "art": ""})

        out.sort(key=lambda r: -r["t"])

        self.lyr_files = out

        return out

    def page_lyrics(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "lyrics", "The TTMLs kept here · lyrics/fetched and lyrics/made",
                           ["All", "Fetched", "Made by you"], action="Open folder", action_kind="open_folder")
        f = self.filters.get("lyrics", "All")
        files = self.lyric_files()
        rows = self.made("lyric files", (files, f), lambda: self._numbered(
            [dict(r, _end="") for r in files if f == "All" or r["_x"][0] == f]))

        if not rows:
            return self.empty(p, x, y, w, "No TTMLs saved yet. Save one from the lyrics (S), or time one in "
                                          "the TTML Editor.")

        return self.table(p, x, y, w, rows, extra=["SOURCE", "SAVED"], end="", art=False)

    def local_item(self, t: dict) -> dict:
        """A track of the local player (a file or a stream) as a row."""
        out = {"kind": "local" if t.get("path") else "track", "name": t.get("title", ""),
               "sub": t.get("artist", ""), "art": t.get("art", ""),
               "ms": t.get("ms", 0), "path": t.get("path", ""), "title": t.get("title", ""),
               "artist": t.get("artist", ""), "album": t.get("album", ""), "tid": t.get("tid", ""),
               "uri": t.get("uri", ""), "spotify": t.get("spotify", ""), "_track": t}

        if t.get("path"):
            out["_k"] = self.local_kind(t)

        return out

    def local_kind(self, t: dict) -> str | None:
        return self.kinds.get(t.get("tid", "")) or None

    def _local_rows(self, f: str) -> list:
        """The Local page's rows, built again only when what they show changed:
        every track rebuilt and sorted per frame was 25ms a paint at 12k songs."""
        tracks, cur = self.all_here(), self.player.current
        key = (tracks, len(tracks), self.kinds.rev, cur, f, str(self.downloads.folder()), self.sorts.get("local", ""),
               self.bp)

        return self.made("local", key, lambda: self._make_local_rows(tracks, cur, f))

    def _make_local_rows(self, tracks: list[dict], cur: dict | None, f: str) -> list[dict]:
        rows = []

        for t in tracks:
            if f != KINDS[0] and self.kind_here(t) != f:
                continue

            it = self.local_item(t)
            q = SQ.said(t.get("q")) or t.get("fmt", "")
            it["_x"] = [t.get("album", ""), q] if self.bp == "L" else [q]
            it["_on"] = cur is t

            rows.append(it)

        return self._numbered(self.by_sort("local", rows))

    def page_local(self, p, x, y, w, L) -> float:
        S = self.S
        n = len(self.all_here())
        sub = f"{n:,} song{'s' if n != 1 else ''} that play without a connection"

        if self.lib.scanning:
            sub += " · scanning…"

        y = self.list_head(p, x, y, w, "local", sub, KINDS, action="Add folder", action_kind="add_folder")
        f = self.filters.get("local", KINDS[0])
        rows = self._local_rows(f)

        if rows:
            b = self.button(p, x, y, "Play", "act", ("here_play", False), icon="play", style="primary")
            b = self.button(p, b.right() + S(8), y, "Shuffle", "act", ("here_play", True), icon="shuffle")

            if self.lib.tracks:
                self.button(p, b.right() + S(8), y, "Play a folder…", "act", "play_folder", icon="folder")

            y += S(58)

        y = self.dl_panel(p, x, y, w)

        if not rows:
            return self.empty(p, x, y, w, "Scanning your folders…" if self.lib.scanning else
                              f"Nothing downloaded yet. Right-click a song, an album or a playlist ▸ Download; it is "
                              f"saved in {self.downloads.folder_text()}." if f == "Downloaded" else
                              "Songs you play through Mild Lyrics are kept and show here." if f == "Heard before" else
                              "No music files found. Add a folder with your own songs: MP3, FLAC, Ogg, M4A, WAV.")

        return self.table(p, x, y, w, rows, extra=["ALBUM", "QUALITY"] if self.bp == "L" else ["QUALITY"],
                          context=rows, sort="local")
