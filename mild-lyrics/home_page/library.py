"""The songs, playlists and likes it lists, and what comes back from Spotify."""

from __future__ import annotations

import pathlib

from PyQt6.QtCore import QTimer

import local_player as LP
import stream_source as SS
from music import autoplay as AP, library as LIB
from online import pasted_links as PLK
from home_pages import NO_DIRS
from viewer.home_settings import CHARTS
from .common import AUTO_KEYS, tid_of

WORDS_KEPT = 60         # songs' lyrics kept for their pages, a source compared counting as one


class Library:
    """The songs, playlists and likes it lists, and what comes back from Spotify."""

    def local_dirs(self) -> list[str]:
        """The chosen folders; ~/Music until any are chosen, none once all are removed."""
        got = [d for d in str(self.v.home_local_dirs or "").split("\n") if d.strip()]

        if not got and self.v.home_local_dirs != NO_DIRS:
            music = pathlib.Path.home() / "Music"
            got = [str(music)] if music.is_dir() else []

        return got

    def scan_dirs(self) -> list[str]:
        """What is scanned: the chosen folders, and the downloads' own."""
        return list(dict.fromkeys([*self.local_dirs(), str(self.downloads.folder())]))

    def left_out(self) -> list[str]:
        return [d for d in str(self.v.home_local_skip or "").split("\n") if d.strip()]

    @property
    def online(self) -> bool:
        """Spotify's page answers: its catalogue and the library are there."""
        return self.v.fetcher.cdp is not None

    @property
    def cat(self):
        """The catalogue pages and charts come from: Spotify's, else Deezer's."""
        return self.spot if self.online else self.dz

    @property
    def cat_q(self):
        """Search: Deezer's (Apple-ordered), Spotify or not, unless songs are set to play in Spotify.
        Deliberately independent of Spotify (2026-10-22)."""
        return self.spot_q if self.online and self.v.home_play_in == "Spotify" else self.dz_q

    def src(self, uri: str):
        uri = uri or ""

        return self.dz if uri.startswith("deezer:") else self.yt if uri.startswith("youtube:") else self.spot

    def search_src(self, q: str):
        """What the search box asks: a pasted link is read as that link, anything else searched."""
        return self.links if PLK.find(q) or PLK.is_url(q) else self.cat_q

    def play_link(self, text: str) -> None:
        """Play what a pasted link is (see pasted_links); the answer lands in on_got."""
        self.pending_link = text
        got = self.links.found(text)

        if got is not None:
            self.on_got("search:" + text, got)
        else:
            self.links.lookup(text)

    def played_link(self, got) -> None:
        text = self.pending_link or ""
        link = PLK.find(text)
        self.pending_link = None
        name = PLK.NAMES.get((got or {}).get("service") or (link.service if link else ""), "")
        what = f"{name} link" if link and link.kind != "id" else "id"

        if got and got.get("choices"):          # a bare number more than one service has: let them pick
            self.v.open_browse("home")
            self.go("search")
            self.v.bq_field.set_text(text)
            self.search_changed()
            self.v.toast("that id is a song on more than one service — pick which")
            return

        top = (got or {}).get("top_item")

        if not got or got.get("error") or not top:
            self.v.toast(f"couldn’t read that {what}" + (f": {got['error']}" if got and got.get("error") else ""))
            return

        if top.get("kind") != "track" and not top.get("tracks") and not top.get("uri"):
            self.v.toast(f"nothing playable behind that {what}")
            return

        self.play(top, got.get("tracks") if top.get("kind") == "track" else None)
        self.v.toast(f"playing {top.get('name') or 'it'}" + (f" — {top['sub']}" if top.get("sub") else "")
                     + (f" (from {name})" if name else ""))

    def play_in(self) -> str:
        """Which player a song picked here goes to: "spotify" or "mild"."""
        want = self.v.home_play_in

        if want == "Mild Lyrics":
            return "mild"

        if want == "Spotify":
            return "spotify"

        if self.v.home_main == "Mild Lyrics" or self.player.active:
            return "mild"                   # (or something is playing here now)

        return "spotify" if self.online else "mild"

    def shelf_chart(self) -> str:
        """The chart the Top songs shelf shows (Settings ▸ Home); without Spotify, Deezer's and Shazam's."""
        return self.v.home_chart if self.v.home_chart in CHARTS else "Global"

    def opened(self) -> None:
        """The page came up: ask for what it shows, if it has gone stale."""
        s = self.spot

        self._mixes.clear()
        self._mix_asked.clear()
        if self.online:
            s.liked()
            s.shelf("playlists")

        self.cat.feed()
        self.log.load()
        self.fetch_covers()
        if self.v.home_shelf_charts and not self.offline:
            self.cat.chart(self.shelf_chart())

        self.want_page()
        self.build_recs()

    def want_page(self) -> None:
        pg, arg = self.page, self.arg
        s = self.src((arg or {}).get("uri", "")) if pg in ("playlist", "album", "artist", "artist_top") else self.cat

        if pg == "queue":
            self.v.fetcher.request_queue()
        elif pg == "charts":
            s.chart(self.filters.get("charts", self.shelf_chart()))
        elif pg in ("artists", "albums"):
            self.spot.shelf(pg)
        elif pg == "playlists":
            self.spot.shelf("playlists")
        elif pg == "playlist" and arg:
            s.playlist(arg.get("uri", ""))
        elif pg == "album" and arg:
            s.album(arg.get("uri", ""))
        elif pg in ("artist", "artist_top") and arg:
            s.artist(arg.get("uri", ""))
        elif pg == "song" and arg:
            for a in (arg.get("artists") or [])[:1]:
                if a.get("uri"):
                    self.src(a["uri"]).artist(a["uri"])
        elif (pg in ("local", "recent", "songs") or self.offline) and not self.lib.scanned_at and not self.lib.scanning:
            self.lib.scan()
        elif pg == "lyrics":
            self.lyr_files = None

    MIRRORED = ("liked", "playlists", "albums", "artists")

    def on_spot(self, key: str, val) -> None:
        """Spotify's library answers are kept, so it stays browsable while Spotify is away."""
        if val is None:
            return

        if key in self.MIRRORED:
            self.library.mirror(key, val)
        elif key.startswith("pl:") and any(x.get("uri") == key[3:] for x in self.spot.get("playlists") or []):
            self.library.mirror(key, val)

        if key == "liked" and isinstance(val, list):
            self.sp_liked = [dict(r, kind="track") for r in val]
            self.liked = {r["uri"] for r in val if r.get("uri")}

            self.flush_pending()

    def load_mirror(self) -> None:
        """Spotify's library as it was last seen, shown until Spotify answers again."""
        for key, val in (self.library.d.get("mirror") or {}).items():
            if key not in self.spot.data:
                self.spot.data[key] = (-1e9, val)

        if self.spot.get("liked"):
            self.on_spot("liked", self.spot.get("liked"))

    @property
    def liked_rows(self) -> list[dict]:
        """Liked songs: Mild Lyrics' own, then Spotify's that are not among them."""
        mine = self.library.liked()

        return self.made("liked", (self.library.rev, mine, len(mine), self.sp_liked, len(self.sp_liked)),
                         lambda: self._join_liked(mine))

    def _join_liked(self, mine: list[dict]) -> list[dict]:
        have = {LIB.song_key(x) for x in mine}
        gone = {u for u, on in self.library.pending().items() if not on}

        return list(mine) + [r for r in self.sp_liked if LIB.song_key(r) not in have
                             and r.get("uri") not in gone]

    def is_liked(self, item: dict) -> bool:
        uri = item.get("uri") or ""

        if self.library.is_liked(item):
            return True

        return uri in self.liked and self.library.pending().get(uri) is not False

    def flush_pending(self) -> None:
        """Likes and unlikes made while Spotify was away, told to it now it answers."""
        if not self.online:
            return

        for uri, on in list(self.library.pending().items()):
            self.spot.like(uri, on)
            (self.liked.add if on else self.liked.discard)(uri)
            if not on:
                self.sp_liked = [r for r in self.sp_liked if r.get("uri") != uri]

            self.library.told(uri)

    def on_got(self, key: str, val) -> None:
        self.got_rev += 1
        self.dz_rev += key.startswith(("search:", "songs:"))        # smart playlists waiting for new songs
        if self.pending_link is not None and key == "search:" + self.pending_link:
            self.played_link(val)

        if self._single_wait and key.startswith("album:"):
            self.single_landed(key, val)

        if key.startswith(AUTO_KEYS) and self.auto_want:
            QTimer.singleShot(0, self.autoplay_fill)

        if key.startswith(AUTO_KEYS) and self._radio_want:
            want, self._radio_want = self._radio_want, None

            QTimer.singleShot(0, lambda: self.song_radio(want))

        if key.startswith(("artist:", "search:")) or key in ("feed", "liked"):
            self._recs_at.clear()

        if key == "country" and self.page == "charts":
            self.spot.chart(self.filters.get("charts", "Global"))

        if self.pending and self.pending[0].startswith("mix:"):
            data = self.pl_data(self.pending[0][4:])

            if data and data.get("tracks"):
                shuffle = self.pending[1]
                self.pending = None

                self.play_stream(data["tracks"][0], data["tracks"], shuffle)

        if self.pending and key == self.pending[0] and isinstance(val, dict):
            _key, shuffle = self.pending
            self.pending = None
            rows = [dict(t, kind="track") for t in val.get("tracks") or []]

            if rows:
                self.play_stream(rows[0], rows, shuffle)

        if self.v.view == "browse":
            self.build_recs()
            self.v.update()

    def on_did(self, tag: str, val) -> None:
        if val is True or (tag == "pl_create" and val):
            if tag.startswith(("pl_add:", "pl_remove:", "pl_move:")):
                self.spot.drop("pl:" + tag.split(":", 1)[1])
                self.want_page()

            if tag == "pl_create":
                self.spot.drop("playlists")
                self.spot.shelf("playlists")

            if tag in ("queue_add", "queue_next", "queue_clear"):
                self.v.fetcher.request_queue()

            return

        if tag.startswith(("like:", "unlike:")):
            self.say("Saved in Mild Lyrics; Spotify would not take it" + (f": {str(val)[:60]}" if val else ""))
            self.spot.drop("liked")
            self.spot.liked(keep=0)
        else:
            self.say("Spotify would not do that" + (f": {str(val)[:80]}" if val else ""))

    def on_words(self, key: str, got) -> None:
        if key.startswith("editor|"):
            self.launch_editor(got)
            return

        self.words.pop(key, None)               # the newest last

        self.words[key] = got

        # Lyrics looked at are read again from the disk's copy: the last few are enough here.
        lyrics = [k for k, w in self.words.items() if w and "lines" in w]

        for old in lyrics[:-WORDS_KEPT]:
            del self.words[old]

        self.v.update()

    def mend_saved(self) -> None:
        """The playing song's catalogue cover, onto liked and playlist copies saved with YouTube's."""
        t = self.player.current

        if not t:
            return

        was = (LIB.song_key(t), t.get("art", ""))

        if was == self._mended:
            return

        self._mended = was

        if self.library.mend(t, SS.youtube_art):
            self.v.update()

    def on_local(self) -> None:
        if self.ident.on and not self.offline:
            self.ident.walk(self.lib.tracks)

        self.v.update()

    def set_identify(self, on: bool) -> None:
        """Settings ▸ Home ▸ Identify songs: files shown, played and fetched for as the song they are."""
        self.ident.on = bool(on)

        if on and not self.offline:
            self.ident.walk(self.lib.tracks)
        else:
            self.ident.stop_walk()

        self.on_identified()

    def identified(self, path: str) -> None:
        cur = self.player.current or {}

        if cur.get("path") == path and self.player.active:
            self.on_identified()                  # the song playing: at once, its Spotify id looked for

            t = self.player.seen(cur)

            if t is not cur and self.resolver is not None and not t.get("spotify"):
                self.resolver.look_spotify(t, now=True)
        elif not self._relist.isActive():
            self._relist.start()

    def on_identified(self) -> None:
        self.lib.relist()
        self.v.update()

    def kind_of(self, item: dict) -> str | None:
        """'w' word-by-word, 'l' line, 'r' romanised, 'n' none -- or None if not known here."""
        if "_k" in item:
            return item["_k"]

        if item.get("_track") is not None:
            got = self.track_kind(item["_track"])

            if got:
                return got

        tid = tid_of(item.get("uri", "")) or item.get("tid") or self.tid_by_name(item)

        if not tid:
            return None

        got = self.kinds.get(tid)

        if got:
            return got

        s = self.v.index.by_id.get(tid)

        if s is None:
            return None

        return "r" if s.get("roman") else "w" if s.get("synced") else "l"

    def kinds_key(self) -> tuple:
        """What kind_of's answers rest on besides the song: for lists filtered or sorted by it (see made)."""
        by_id = self.v.index.by_id

        return self.kinds.rev, by_id, len(by_id), self.log.rev, self.v.clock.tid

    def track_kind(self, t: dict) -> str | None:
        """A local-player song's kind, under either id fetch-ahead and the load keep it by (local_ahead)."""
        import lyric_sources as LS

        key = LP._key(t.get("title", ""), t.get("artist", ""))
        sid = self.resolver.spotify_of(t) or LS.spotify_id_known(key) or ""

        return self.kinds.get(sid) or self.kinds.get(t.get("tid") or key)

    def tid_by_name(self, item: dict) -> str:
        """A catalogue row's track id (a Deezer row has none) by its name: the playing
        song's, else the one the play log heard it as."""
        key = (AP.title_of(item), AP.artist_of(item))

        if not key[0]:
            return ""

        meta = self.v.clock.meta or {}

        if self.v.clock.tid and key == (AP.title_of(meta), AP.artist_of(meta)):
            return self.v.clock.tid

        if self._names_rev != self.log.rev:
            self._names = {(AP.title_of(r), AP.artist_of(r)): r["tid"] for r in self.log.load() if r.get("tid")}
            self._names_rev = self.log.rev

        return self._names.get(key, "")
