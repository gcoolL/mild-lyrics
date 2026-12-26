"""What plays with no connection: your own files, downloads, and songs kept once heard.
A mixin for home_page.Home. Notes: docs/notes/mild-lyrics/home_page.md, 2026-12-21."""

from __future__ import annotations

import os
import pathlib
import random
import re
import shutil
import threading
import time
from collections import Counter

from PyQt6.QtCore import QRectF, QTimer
from PyQt6.QtGui import QFont

import lyric_sources as LS
import stream_source as SS
from music import autoplay as AP, downloads as DL, file_care
from sound import sound_quality as SQ
from stream_source.cuts import wants_clean

KINDS = ["All", "Your files", "Downloaded", "Heard before"]     # On this computer's filter
SONGS = ("track", "local", "song", None)
SAME_CUT = 8000             # ms a row's length may differ from a kept copy's; past it, it is another cut
FEW = 5                     # songs: a folder with fewer is not the one meant by "Leave this folder out"
COVER_GAP = 0.3             # s between two covers fetched for kept songs
MEND_EVERY = 30             # s between two old cards asked again (Resolver.mend_next): Apple limits runs of asks
ARTISTS = 40                # tiles on offline Home's artists shelf
SAME_ARTIST = 5             # offline autoplay: at most this many by the song's own artist in a row


def card_from(key: str, saved: dict, t: dict | None = None, secs: float = 0.0) -> dict | None:
    """A kept song's card from what the resolver saved of it (`t`: the track as it played)."""
    m, t = saved.get("meta") or {}, t or {}
    title = m.get("title") or t.get("title") or ""
    artist = m.get("artist") or t.get("artist") or ""

    if not title:
        return None

    ms = m.get("card_ms") or m.get("ms") or t.get("ms") or 0
    out = {"key": key, "title": title, "artist": artist, "album": m.get("album") or t.get("album") or "",
           "art": m.get("art") or t.get("art") or "", "single": m.get("single") or "",
           "src_title": m.get("src_title") or t.get("src_title") or t.get("title") or title,
           "src_artist": m.get("src_artist") or t.get("src_artist") or t.get("artist") or artist,
           "ms": int(ms or secs * 1000), "spotify": saved.get("spotify") or t.get("spotify") or "",
           "uri": t.get("uri") or "", "isrc": t.get("isrc") or saved.get("isrc") or ""}

    return {k: v for k, v in out.items() if v}


def names_of(row: dict) -> set[tuple[str, str]]:
    """(title, artist) pairs a row can be found by: each credited artist, and the names it was asked by."""
    out = set()

    for title, by in ((row.get("title") or row.get("song") or row.get("name") or "",
                       row.get("artist") or row.get("song_by") or row.get("sub") or ""),
                      (row.get("src_title") or "", row.get("src_artist") or "")):
        n = SS.norm(title)

        if n:
            out |= {(n, SS.norm(a)) for a in [by, *re.split(r",|&| x | feat\.? ", by)] if a.strip()}

    return out


def _people(*credits: str) -> set[str]:
    """Everyone in some credits, each on their own: "Demi Lovato and blackbear" is two."""
    names = {SS.norm(n).replace(" ", "") for c in credits for n in re.split(r",|&|\band\b", c or "", flags=re.I)}

    return names - {""}


def same_guests(a: dict, b: dict) -> bool:
    """Whether what each song's title (and `b`'s byline) names is credited on the other too. The Monsters with
    blackbear and the one with Demi Lovato as well are equally long (2026-12-24)."""

    def named(t: dict) -> list[str]:
        return [m.group(1) or m.group(2) for x in {t.get("title") or "", t.get("src_title") or ""}
                for m in LS.FEATURING.finditer(x)]

    def on(these: set[str], t: dict) -> bool:
        there = _people(t.get("artist", ""), t.get("src_artist", ""), *named(t))

        return all(any(n in o or o in n for o in there) for n in these)

    return on(_people(b.get("src_artist") or b.get("artist", ""), *named(b)), a) and on(_people(*named(a)), b)


def lead_of(t: dict) -> str:
    """The first artist a song credits, as compared."""
    return SS.norm((t.get("artist") or "").split(",")[0])


def album_order(t: dict) -> tuple:
    """A song's place in its album: its track number, else when its file was saved (downloads
    carry no number, and are saved in the album's order)."""
    return int(t.get("n") or 0) or 9999, not t.get("path"), t.get("mt") or 0, (t.get("title") or "").casefold()


class Offline:
    """Home's offline side. `here_track` is the one answer to "can this play without a connection"."""

    def init_offline(self) -> None:
        self._kept: tuple = (None, [], {})      # (store.rev, tracks, (title, artist) -> track)
        self._covers_at = None                  # the covers worker, while one runs
        self._offline_was = "auto"              # what the Offline button goes back to
        self._ready_memo: tuple = (None, 0)
        p, v = self.player, self.v
        p.ready = lambda t: self.ready_track(t) if self.offline else t
        p.card_of = lambda t: card_from(self.resolver.key(t), self.resolver.ids.get(self.resolver.key(t)) or {}, t)

        p.failed.connect(lambda _why: v.home_offline == "auto" and self.net.ask())

        self.resolver.off = lambda: self.offline
        self.resolver.quiet = lambda: not self.asks_words()
        self.loud.off = lambda: self.offline

        for reader in (self.dz, self.dz_q, self.ups, self.yt, self.lyr_q):
            reader.off = lambda: self.offline

        v.fetcher.asks = self.asks_words

        self.name_kept()
        self.resolver.mended.connect(self.off_sets)
        QTimer.singleShot(0, self.off_sets)     # what was put right in an earlier run, on what is loaded since

        if not getattr(v.args, "no_persist", False):
            self._mending = QTimer(interval=MEND_EVERY * 1000)

            self._mending.timeout.connect(self.resolver.mend_next)
            self._mending.start()

    @property
    def offline(self) -> bool:
        """Offline mode: songs on this computer only, and nothing asked of the network for
        them. Auto while the connection check finds no connection; and until they agree to what is sent."""
        mode = self.v.home_offline

        return self.v.held() or mode == "on" or (mode == "auto" and not self.net_ok)

    def asks_words(self) -> bool:
        """Whether lyrics may be asked for: always online, by the Lyrics while offline setting in
        Offline on, never with no connection. (Any thread.)"""
        return not self.offline or (not self.v.held() and self.net_ok and bool(self.v.home_offline_words))

    @staticmethod
    def off_say(what: str) -> str:
        """What a page with nothing kept says offline, in place of "Loading…"."""
        return f"You're offline. {what} once you're back online."

    def no_words(self) -> str:
        """What a song's page says where its lyrics would be."""
        return "No lyrics were found for this song." if self.asks_words() \
            else "You're offline, and this song has no lyrics on this computer."

    def none_of(self, source: str) -> str:
        """What a source compared on a song's page says without lyrics to show."""
        return f"{source} has no lyrics for this song." if self.asks_words() else f"You're offline: {source} is not asked."

    def flip_offline(self) -> None:
        """The sidebar's Offline button: the setting's on, and back to what it was."""
        v = self.v

        if v.held():
            v.ask_sources()
        elif v.home_offline == "on":
            v.menu_set("home_offline", self._offline_was if self._offline_was != "on" else "auto")
            self.say("Back online" if not self.offline else "No connection yet: online again once there is one")
        elif self.offline:
            self.say("No connection. This turns off by itself once there is one")
        else:
            self._offline_was = v.home_offline

            v.menu_set("home_offline", "on")
            self.say(f"Offline: {self.ready_text()}")

    def offline_changed(self) -> None:
        """The setting or the connection changed: what was waiting on either looks again."""
        self.__dict__.pop("_off_memo", None)        # (covers fetched since)
        if not self.offline:                # credits and releases not asked for offline: asked now
            for k in [k for k, g in self.words.items() if isinstance(g, dict) and g.get("offline")]:
                del self.words[k]

        if self.asks_words():               # a page's "no lyrics" may only have been offline's
            for k in [k for k, g in self.words.items() if isinstance(g, dict) and g.get("lines") == []]:
                del self.words[k]

        if self.offline:
            self.player.went_offline()
        else:
            self.v.art_cache.again()
            self.fetch_covers()
            self.on_local()

        if self.asks_words():
            self.v.fetcher.wake_words()
        else:
            self.v.fetcher.give_up()

        self.v.update()

    def name_kept(self) -> None:
        """Songs kept before their names were saved with them, named from the resolver's picks."""
        st, ids = self.player.store, self.resolver.ids
        bare = {v for v, e in list(st.index.items()) if not e.get("card")}

        if not bare:
            return

        cards = {}

        for k, saved in list(ids.items()):
            vids = {saved.get("yt"), (saved.get("twin") or {}).get("to")} & bare if isinstance(saved, dict) else ()

            for vid in vids:
                if vid not in cards and (c := card_from(k, saved, None, float(st.index[vid].get("len") or 0))):
                    cards[vid] = c

        st.set_cards(cards)

    def off_sets(self, albums: list | None = None) -> None:
        """Everything kept or queued with a song on a various-artists set it was once named on, put on the
        song's own album (Resolver.off_set): plays, likes, playlists, kept files and the queue. `albums`:
        the sets just found out; None at the start, for all."""
        fix, st = self.resolver.off_set, self.player.store

        self.log.put_right(albums)
        self.library.put_right(fix)
        st.set_cards({vid: dict(c, **got) for vid, e in list(st.index.items())
                      if (c := e.get("card")) and (got := fix(c))})
        self.player.off_sets()
        self.v.update()

    def kept_tracks(self) -> list[dict]:
        """The kept songs that have a name, as player tracks. The nameless stay out of sight."""
        st = self.player.store

        if self._kept[0] != st.rev:
            tracks, names = [], {}
            single = self.v.home_cover == "single"

            for vid, e in sorted(list(st.index.items()), key=lambda x: -float(x[1].get("at") or 0)):
                c = e.get("card")

                if not c or not os.path.isfile(st.folder / e["file"]):
                    continue

                t = {k: v for k, v in c.items() if k not in ("key", "single")}

                t.update(stream=True, kept=vid, fmt=pathlib.Path(e["file"]).suffix[1:].upper(),
                         q=SQ.of_size(pathlib.Path(e["file"]).suffix, e.get("size") or 0, e.get("len") or 0),
                         ms=c.get("ms") or int(float(e.get("len") or 0) * 1000),
                         heard_ms=int(float(e.get("len") or 0) * 1000))
                if single and c.get("single"):
                    t["art"], t["art_single"] = c["single"], True

                tracks.append(t)
                for n in names_of(t):
                    names.setdefault(n, t)

            self._kept = (st.rev, tracks, names)

        return self._kept[1]

    def kept_track(self, row: dict) -> dict | None:
        """The kept copy a song row plays from, or None."""
        st = self.player.store
        t = row.get("_track") or row

        if t.get("kept") and t["kept"] in st.index:
            return t

        if row.get("yt"):                       # an upload picked by hand is that one or none
            return dict(self.stream_of(row), kept=row["yt"]) if row["yt"] in st.index else None

        self.kept_tracks()

        ms = row.get("ms") or 0

        for n in names_of(row):
            got = self._kept[2].get(n)

            if got is not None and (not ms or min(abs(ms - got["ms"]), abs(ms - got["heard_ms"])) <= SAME_CUT):
                return got

        return None

    def kept_any(self, t: dict) -> str:
        """The kept copy (its id) of a streamed song no link was found for, or "": the same names, guests and
        cut, and as long as the song (its heard length: a video's intro makes it another)."""
        if t.get("video") or t.get("pressing") or wants_clean(t) or (t.get("yt") and not t.get("_auto")):
            return ""                           # that upload, or that pressing, or none

        names = names_of(t)
        said = lambda x: (x.get("src_title") or x.get("title", ""), x.get("src_artist") or x.get("artist", ""))
        cut = lambda x: {w.lower() for w in DL.CUT.findall(said(x)[0])} | SS.versions(said(x)[0])

        for got in self.kept_tracks():
            if names & names_of(got) and abs((t.get("ms") or got["ms"]) - got["heard_ms"]) <= SS.DURATION_SLACK * 1000 \
                    and cut(got) == cut(t) and not any(LS._guest_halves(*said(got), *said(t))) \
                    and same_guests(got, t):
                return got["kept"]

        return ""

    def fetch_covers(self) -> None:
        """Kept songs' covers onto the disk while there is a connection, one at a time."""
        if self.offline or self._covers_at is not None or getattr(self.v.args, "no_persist", False):
            return

        want = list(dict.fromkeys(t["art"] for t in [*self.kept_tracks(), *self.albums_here()]
                                  if t.get("art", "").startswith("https://")))
        get = getattr(self.v, "cover_kept", None)

        if not want or get is None:
            return

        def run() -> None:
            misses = 0

            for url in want:
                if self.offline or misses > 4:
                    break

                got = get(url)                  # True: fetched, False: there already, None: not to be had
                misses = misses + 1 if got is None else 0

                if got is not False:
                    time.sleep(COVER_GAP)

            self._covers_at = None

        self._covers_at = threading.Thread(target=run, daemon=True, name="kept-covers")

        self._covers_at.start()

    def file_track(self, row: dict) -> dict | None:
        """The file (your own, or a download) a song row is, or has the title and artist of."""
        t = row.get("_track")

        if t is not None and t.get("path"):
            return t

        tracks = self.lib.tracks

        if self._here[0] is not tracks or self._here[1] != len(tracks):
            idx, paths = {}, {}

            for t in tracks:
                if t.get("path"):
                    idx.setdefault((SS.norm(t.get("title", "")), SS.norm(t.get("artist", ""))), t)

                    paths[t["path"]] = t

            self._here = (tracks, len(tracks), idx, paths)

        path = row.get("path")

        if path:
            return self._here[3].get(path) or {
                "path": path, "title": row.get("title") or row.get("name", ""),
                "artist": row.get("artist") or row.get("sub", ""), "album": row.get("album", ""),
                "art": row.get("art", ""), "ms": row.get("ms") or 0}

        for n in names_of(row):
            got = self._here[2].get(n)

            if got is not None and os.path.isfile(got["path"]):     # a file since moved or converted: not here
                return got

        return None

    def file_for(self, t: dict) -> dict | None:
        """The file a streamed song plays from instead, online too: same names, the same cut
        (a live or remix title on one side only is another), and a length within 3 s."""
        f = self.file_track(t)

        if f is None or not f.get("path") or f.get("lan") or not os.path.isfile(f["path"]):
            return None

        a, b = t.get("ms") or 0, f.get("ms") or 0

        if a and b and abs(a - b) > 3000:
            return None

        cut = lambda s: bool(DL.CUT.search(s or ""))      # noqa: E731

        if cut(t.get("title") or t.get("name")) != cut(f.get("title")):
            return None

        return f

    def here_track(self, row: dict) -> dict | None:
        """The copy on this computer a song row plays from: its file, else the one kept once heard."""
        return self.file_track(row) or self.kept_track(row)

    def is_there(self, path: str) -> bool:
        """Whether a file is there, believed for THERE_FOR: every row on screen asks each paint, and
        a disk that sleeps or is over the network answers late."""
        kept, now = self.__dict__.setdefault("_there", {}), time.monotonic()
        got = kept.get(path)

        if got is None or now >= got[0]:
            if len(kept) > 4096:
                kept.clear()

            got = kept[path] = (now + self.THERE_FOR, os.path.isfile(path))

        return got[1]

    THERE_FOR = 3.0

    def ready_track(self, t: dict) -> dict | None:
        """A queued track as it can play offline; None when it cannot."""
        if t.get("path"):
            return t if t.get("lan") or self.is_there(t["path"]) else None

        got = self.here_track(t)

        if got is not None and got.get("kept") and t.get("stream"):
            t["kept"] = got["kept"]             # the same row, told which copy

            return t

        return got

    def away(self, row: dict) -> bool:
        """Offline, a song row that will not play: drawn grey."""
        if not self.offline or row.get("kind") not in SONGS or not (row.get("name") or row.get("title")):
            return False

        if self.online and self.play_in() == "spotify" and (row.get("uri") or "").startswith("spotify:"):
            return False                        # Spotify is open and has its own downloads

        return self.here_track(row) is None

    def all_here(self) -> list[dict]:
        """Files (one that is there twice, byte for byte, once), then kept songs that are not also a file."""
        rev = (id(self.lib.tracks), len(self.lib.tracks), self.player.store.rev, self.v.home_cover)

        if self.__dict__.get("_all_key") != rev or self._all_of is not self.lib.tracks:
            if self.__dict__.get("_cover_was") != self.v.home_cover:
                self._cover_was, self._kept = self.v.home_cover, (None, [], {})

            self._all_of = self.lib.tracks
            self._all = file_care.once(self._all_of) + [t for t in self.kept_tracks() if self.file_track(t) is None]
            self._all_key = rev

        return self._all

    def is_download(self, t: dict) -> bool:
        return bool(t.get("path")) and t["path"].startswith(str(self.downloads.folder()) + os.sep)

    def kind_here(self, t: dict) -> str:
        return "Heard before" if t.get("kept") else "Downloaded" if self.is_download(t) else "Your files"

    def ready_text(self) -> str:
        n = len(self.all_here())

        return f"{n:,} song{'s' if n != 1 else ''} ready"

    def autoplay_offline(self) -> None:
        """Autoplay with no connection: songs here, by the same artist, then the same genre, then
        the ones played most."""
        pl = self.player
        self.auto_want = self.auto_rebuild = self.auto_redo = False
        need = AP.AHEAD - (len(pl.queue) - pl.idx - 1)

        if need <= 0 or not pl.queue:
            return

        anchor = self.auto_seeds()[0] or pl.current or {}
        seen = {k for t in pl.queue for k in AP.keys(t)}
        banned = self.banned_keys()
        plays = {(SS.norm(r.get("title", "")), SS.norm((r.get("artist") or "").split(",")[0])): n
                 for r, n in self.log.top_songs(3650, 100000)}
        by, genre = AP.artist_of(anchor), SS.norm(self.genre_here(anchor))
        first, near, rest = [], [], []

        for it in self._kept_for("autoplay", (), self._auto_rows):
            _t, keys, title, who, kind, _name = it

            if keys & seen or f"{title}|{who}" in banned or "*|" + who in banned:
                continue

            (first if who == by else near if genre and kind == genre else rest).append(it)

        random.shuffle(first)
        random.shuffle(near)
        random.shuffle(rest)
        rest.sort(key=lambda it: -plays.get(it[5], 0))

        out: list[dict] = []

        for t, keys, *_rest in [*first[:SAME_ARTIST], *near, *rest, *first[SAME_ARTIST:]]:
            if len(out) >= need:
                break

            if not keys & seen:
                seen |= keys
                out.append(dict(t, _auto=True))

        if out:
            pl.enqueue(out)
            if self.auto_resume or pl.ended:
                self.auto_resume = False

                pl.resume_after_end()

    def _auto_rows(self) -> list[tuple]:
        """(song, its keys, title, artist, genre, name in the play log), each as compared, for the
        songs here with an artist: 0.2 s at 14,000 songs, and a song's end asks again."""
        return [(t, AP.keys(t), AP.title_of(t), AP.artist_of(t), SS.norm(t.get("genre", "")),
                 (SS.norm(t.get("title", "")), lead_of(t))) for t in self.all_here() if t.get("artist")]

    def genre_here(self, t: dict) -> str:
        got = t if t.get("genre") else self.file_track(t) or {}

        return got.get("genre", "")

    def home_offline_shelves(self, p, x, y, w) -> float:
        """Home with no connection: the albums and artists on this computer, what was played, and
        the playlists with songs that play now."""
        S = self.S
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        albums = self.albums_here()

        if albums:
            y = self.head(p, x, y, w, "Albums on this computer",
                          link=f"See all {len(albums)}" if len(albums) > cols * 2 else "", link_kind="nav",
                          link_arg="albums")
            y = self.tiles(p, x, y, w, albums, cols, max_rows=2) + S(20)

        small = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]
        rec = self.recents_here(small)

        if rec:
            y = self.head(p, x, y, w, "Recently played", link="See all", link_kind="nav", link_arg="recent")
            y = self.tiles(p, x, y, w, rec, small, px=14.5, max_rows=1) + S(20)

        who = self.artists_here()

        if len(who) > 1:
            y = self.head(p, x, y, w, "Artists on this computer")
            y = self.rail(p, x, y, w, who, small, "offline-artists", round_=True) + S(20)

        pls = self.playlists_here()

        if pls:
            y = self.head(p, x, y, w, "Playlists")
            y = self.tiles(p, x, y, w, pls, cols, max_rows=2) + S(20)

        if not albums and not rec and not pls:
            y = self.empty(p, x, y, w, "Songs you play or download show here, and play without a connection.")

        return y

    def _kept_for(self, name: str, key: tuple, make):
        """`make()`, worked out again only when the songs here or `key` change (a paint asks each frame)."""
        memo, here = self.__dict__.setdefault("_off_memo", {}), self.all_here()
        got = memo.get(name)

        if got is None or got[0] is not here or got[1] != key:
            got = memo[name] = (here, key, make())

        return got[2]

    def albums_here(self) -> list[dict]:
        """The albums with songs on this computer, as tiles: the most songs first."""
        return self._kept_for("albums", (), self._albums_here)

    def _albums_here(self) -> list[dict]:
        by_name: dict[str, list[dict]] = {}     # (editions are one album: norm leaves brackets out)

        for t in self.all_here():
            k = SS.norm(t.get("album", ""))

            if k:
                by_name.setdefault(k, []).append(t)

        arts: dict[tuple, Counter] = {}         # the album's own cover, as the catalogue gave it

        for saved in list(self.resolver.ids.values()):
            m = saved.get("meta") if isinstance(saved, dict) else None

            if m and m.get("art") and (k := SS.norm(m.get("album") or "")) in by_name:
                arts.setdefault((k, lead_of(m)), Counter())[m["art"]] += 1

        out = []

        for k, songs in by_name.items():
            for group in self._one_album(songs):
                if len(group) == 1 and SS.norm(group[0].get("title", "")) == k:
                    continue                    # a single: its song, not an album

                leads = Counter(lead_of(t) for t in group)
                names = Counter((t.get("artist") or "").split(",")[0].strip() for t in group)
                by = names.most_common(1)[0][0] if len(leads) == 1 else "Various artists"
                covers = [u for a in leads for u, _n in arts.get((k, a), Counter()).most_common()]

                covers += [u for u, _n in Counter(t["art"] for t in group if t.get("art")).most_common()]

                n = len(group)

                out.append({"kind": "album", "uri": "", "name": Counter(t["album"] for t in group).most_common(1)[0][0],
                            "by": by, "sub": " · ".join(filter(None, (by, f"{n} song{'s' if n != 1 else ''}"))),
                            "art": next((u for u in covers if self.v.cover_here(u)), covers[0] if covers else ""),
                            "tracks": [self.local_item(t) for t in group]})

        return sorted(out, key=lambda a: (-len(a["tracks"]), a["name"].casefold()))

    @staticmethod
    def _one_album(songs: list[dict]) -> list[list[dict]]:
        """Songs under one album name, split into the albums they are (two artists can each have a
        "Human"), each in its order and each song once. The same folder or cover makes one album of
        several artists' songs."""
        groups: list[tuple[set, list]] = []

        for t in songs:
            marks = {("by", lead_of(t))}

            if t.get("path"):
                marks.add(("in", os.path.dirname(t["path"])))
            elif t.get("art") and not t.get("art_single"):
                marks.add(("art", t["art"]))

            same = [g for g in groups if g[0] & marks]
            rest = [g for g in groups if not g[0] & marks]
            groups = [*rest, (marks.union(*(g[0] for g in same)), [x for g in same for x in g[1]] + [t])]

        out = []

        for _marks, got in groups:
            once: dict[str, dict] = {}

            for t in sorted(got, key=album_order):
                once.setdefault((t.get("title") or "").strip().casefold(), t)

            out.append(list(once.values()))

        return out

    def artists_here(self) -> list[dict]:
        """The artists of the songs on this computer, as tiles: the most songs first."""
        return self._kept_for("artists", (), self._artists_here)

    def _artists_here(self) -> list[dict]:
        songs: dict[str, list[dict]] = {}

        for t in self.all_here():
            if k := lead_of(t):
                songs.setdefault(k, []).append(t)

        out = []

        for got in sorted(songs.values(), key=lambda s: -len(s))[:ARTISTS]:
            name, n = got[0]["artist"].split(",")[0].strip(), len(got)
            face = (self.faces.known.get(name.lower()) or {}).get("art", "")
            art = next((u for u in [face, *(t.get("art", "") for t in got)] if u and self.v.cover_here(u)), "")

            out.append({"kind": "artist", "uri": "", "name": name, "sub": f"{n} song{'s' if n != 1 else ''}", "art": art})

        return out

    def playlists_here(self) -> list[dict]:
        """Playlists with songs that play offline, saying how many of theirs do."""

        def make() -> list[dict]:
            out = []

            for it in [{"kind": "playlist", "uri": "liked", "name": "Liked songs", "art": ""},
                       *[dict(a, kind="playlist") for a in self.all_playlists()]]:
                rows = self.liked_rows if it["uri"] == "liked" else (self.pl_data(it.get("uri", "")) or {}).get("tracks")
                n = sum(self.here_track(r) is not None for r in rows or [])

                if n:
                    out.append(dict(it, sub=f"{n:,} of {len(rows):,} songs here" if n < len(rows) else
                                    f"{n:,} song{'s' if n != 1 else ''}"))

            return out

        return self._kept_for("playlists", (self.library.rev, len(self.liked_rows), int(time.monotonic() // 30)), make)

    def play_all_here(self) -> None:
        """Everything on this computer, shuffled."""
        rows = [self.local_item(t) for t in self.all_here()]

        if rows:
            self.play_stream(random.choice(rows), rows, True)

    def recents_here(self, n: int) -> list[dict]:
        return self._kept_for("recent", (self.log.rev, n), lambda: self._recents_here(n))

    def _recents_here(self, n: int) -> list[dict]:
        from home_pages import _row_of

        rows, seen = [], set()

        for r in self.log.recent(300):
            row = _row_of(self.local_history(r))
            k = (row.get("name", "") + "|" + row.get("sub", "")).lower()

            if k in seen or (t := self.here_track(row)) is None:
                continue

            seen.add(k)
            rows.append(dict(row, _track=t, art=t.get("art") or row.get("art", "")))
            if len(rows) >= n:
                break

        return rows

    def album_here(self, name: str, by: str) -> dict | None:
        """An album as far as it is on this computer."""
        k, who = SS.norm(name), SS.norm(by.split(",")[0])
        got = [t for t in self.all_here() if k and SS.norm(t.get("album", "")) == k]
        groups = self._one_album(got)
        got = next((g for g in groups if who and any(who in SS.norm(t.get("artist", "")) for t in g)), None) \
            or max(groups, key=len, default=None)

        if not got:
            return None

        tile = next((a for a in self.albums_here() if a["tracks"][0]["_track"] is got[0]), {})

        return {"name": name, "art": tile.get("art") or next((t["art"] for t in got if t.get("art")), ""),
                "artists": [{"name": by, "uri": ""}] if by else [],
                "tracks": [self.local_item(t) for t in got]}

    def artist_here(self, name: str) -> dict | None:
        k = SS.norm(name)
        got = [t for t in self.all_here() if k and any(a == k for _n, a in names_of(t))]

        return {"name": name, "art": next((t["art"] for t in got if t.get("art")), ""),
                "tracks": [self.local_item(t) for t in got]} if got else None

    def songs_under(self, folder: str) -> int:
        at = folder.rstrip(os.sep) + os.sep

        return sum(1 for t in self.lib.tracks if (t.get("path") or "").startswith(at))

    def ask_leave_out(self, folder: str) -> None:
        """Which folder to leave out, from the song's own up: datasets keep a song or two in each of
        thousands, so a folder of few songs starts at the first one above it with more."""
        roots = {os.path.normpath(os.path.expanduser(d)) for d in self.scan_dirs()}
        folder, up = os.path.normpath(folder), os.path.dirname

        if folder in roots:
            self.say("That is one of your music folders: Settings ▸ Library ▸ Remove music folders")
            return

        while self.songs_under(folder) < FEW and up(folder) not in roots and up(folder) != folder:
            folder = up(folder)

        self._ask_out(folder, roots)

    def _ask_out(self, folder: str, roots: set) -> None:
        n, above = self.songs_under(folder), os.path.dirname(folder)
        said = folder.replace(str(pathlib.Path.home()), "~", 1)
        dlg = {"title": f"Leave out “{os.path.basename(folder)}”?", "yes": "Leave out", "no": "Cancel",
               "body": [f"{n:,} song{'s' if n != 1 else ''} in {said} won't be listed or played. The files stay "
                        "where they are, and Remove music folders brings them back."],
               "ok": lambda _d: self.leave_out(folder)}

        if above not in roots and above != folder:
            dlg["alt"] = ("Folder above", lambda: self._ask_out(above, roots))

        self.v.ask(dlg)

    def leave_out(self, folder: str) -> None:
        was = self.left_out()

        if not folder or folder in was:
            return

        self.keep_out([*was, folder])
        self.say(f"{os.path.basename(folder) or folder} left out; its files stay where they are",
                 lambda: self.keep_out(was))

    def keep_out(self, dirs: list[str]) -> None:
        """The folders left out of the music folders, saved and applied."""
        self.v.home_local_skip = "\n".join(dirs)
        self.lib.skip = dirs

        self.lib.set_dirs(self.scan_dirs())
        self.lib.scan()
        self.v.autosave()

    def missing_of(self, tracks: list[dict]) -> list[dict]:
        """The songs of a list with no file here yet."""
        key = (id(self.lib.tracks), len(self.lib.tracks))
        memo = self.__dict__.setdefault("_dl_memo", {})
        uris = tuple(t.get("uri") or t.get("name") for t in tracks)
        got = memo.get(uris)

        if got is None or got[0] != key:
            if len(memo) > 32:
                memo.clear()

            got = memo[uris] = (key, [t for t in tracks if not t.get("locked") and self.file_track(t) is None])

        return got[1]

    def can_download(self, it: dict) -> bool:
        k = it.get("kind")

        if self.offline or it.get("radio") or it.get("locked"):
            return False

        if k in SONGS:
            t = it.get("_track") or it

            return bool(it.get("name") or it.get("title")) and not t.get("lan") and self.file_track(it) is None

        return k in ("album", "playlist", "songs") and bool(it.get("uri") or it.get("tracks"))

    def dl_label(self, tracks: list[dict]) -> str:
        return "" if self.offline or not tracks else "Download" if self.missing_of(tracks) else "Downloaded"

    def quality_said(self, row: dict, cur: bool) -> str:
        """A song's sound quality on its page: what is playing, else the file it would play from here."""
        q = self.player.quality() if cur and self.player.active else (self.here_track(row) or {}).get("q")

        return SQ.said(q)

    def dl_said(self, rows: list[dict]) -> str:
        """Download, how far it is, or Downloaded; "" where there is nothing to say."""
        said = self.dl_label(rows)
        first = self.missing_of(rows) if said else []

        if first and self.downloads.running and any(self.downloads.waiting(self.stream_of(t)) for t in first[:30]):
            d = self.downloads
            said = f"Downloading {min(d.done + len(d.hand), d.total)} of {d.total}" if d.total > 1 \
                else f"Downloading {min(1.0, d.part):.0%}"

        return said

    def dl_row(self, it: dict) -> list[tuple]:
        """A song's Download row in its menu (its page's ⋯, a right-click)."""
        if self.can_download(it):
            said = self.dl_said([it])

            return [(said, "download", "download" if said == "Download" else "go_local")] if said else []

        if it.get("kind") == "track" and not self.offline and self.file_track(it) is not None:
            return [("Downloaded", "check", "go_local")]

        return []

    def dl_button(self, p, x: float, y: float, item: dict, right: float) -> QRectF:
        """Download on a page's head: what it does now, or how far it is. Its icon alone where the words do not fit."""
        rows = item.get("tracks") if "tracks" in item else [item]
        said = label = self.dl_said(rows)
        none = QRectF(x - self.S(8), y, 0, self.S(40))

        if not said:
            return none

        if x + self.fm(16, QFont.Weight.Bold).horizontalAdvance(said) + self.S(60) > right:
            label = ""                          # narrow: the icon alone

            if x + self.S(48) > right:
                return none

        go = ("download", {k: item.get(k) for k in ("kind", "uri", "name", "sub", "tracks", "_track", "ms", "album",
                                                    "art", "isrc", "yt", "song", "song_by") if k in item}) \
            if said == "Download" else "go_local"

        return self.button(p, x, y, label, "act", go, icon="check" if said == "Downloaded" else "download")

    def dl_panel(self, p, x, y, w) -> float:
        """The run of downloads on the On this computer page: how far, cancel, and what failed."""
        S, d = self.S, self.downloads

        if not d.running and not d.failed:
            return y

        bad = d.failed[:4]
        h = S(20) + (S(56) if d.running else 0) + (S(44) + S(24) * len(bad) if d.failed else 0)
        r = QRectF(x, y, w, h)

        self.rr(p, r, S(12), self.a(0.06), self.a(0.12))

        yy = y + S(12)

        if d.running:
            now = d.now or {}
            b = self.button(p, r.right() - S(14), yy, "Cancel", "act", "dl_cancel", h=36, px=15, right=True)
            said = "Waiting for a connection" if d.held else f"Downloading {min(d.done + len(d.hand), d.total)} of {d.total}"

            self.text(p, QRectF(x + S(20), yy, b.x() - x - S(40), S(22)),
                      f"{said} · {now.get('title', '')}" + (f" · {now['artist']}" if now.get("artist") else "")
                      + (f" and {len(d.hand) - 1} more" if len(d.hand) > 1 else ""),
                      15, QFont.Weight.Bold)

            bar = QRectF(x + S(20), yy + S(30), b.x() - x - S(40), S(5))

            self.rr(p, bar, S(2.5), self.a(0.12))

            f = (d.done + d.part) / max(1, d.total)

            self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * min(1.0, f), bar.height()), S(2.5), self.accent()[1])
            yy += S(56)

        if d.failed:
            n = len(d.failed)
            b = self.button(p, r.right() - S(14), yy, "Dismiss", "act", "dl_forget", h=32, px=14, right=True)
            b = self.button(p, b.x() - S(8), yy, "Try again", "act", "dl_retry", h=32, px=14, right=True)

            self.text(p, QRectF(x + S(20), yy, b.x() - x - S(40), S(32)),
                      f"{n} song{'s' if n != 1 else ''} not downloaded", 15, QFont.Weight.Bold)
            yy += S(38)
            for t, why in bad:
                self.text(p, QRectF(x + S(20), yy, w - S(40), S(22)), f"{t.get('title', '')}: {why}", 13.5,
                          QFont.Weight.Medium, self.a(0.62))
                yy += S(24)

        return r.bottom() + S(22)

    def download(self, it: dict, tries: int = 40) -> None:
        """A song, or all of an album or playlist, saved to the downloads folder: asked first when it
        is the first one or a long list."""
        if self.offline:
            self.say("You're offline: downloads need a connection")
            return

        if it.get("kind") in SONGS:
            rows = [it]
        else:
            rows = it.get("tracks") or self.songs_of(it)

            if rows is None:                    # its page is being read
                if tries == 40:
                    self.say(f"Getting {it.get('name', 'it')} ready…")

                if tries:
                    QTimer.singleShot(500, lambda: self.download(it, tries - 1))
                else:
                    self.say(f"{it.get('name', 'That')} didn't open, so nothing was downloaded")

                return

        want = [r for r in rows if not r.get("locked") and self.file_track(r) is None]

        if not want:
            self.say("Already on this computer" if rows else "Nothing in it to download yet")
            return

        tracks = [{k: v for k, v in self.stream_of(r).items() if not k.startswith("_")} for r in want]

        if self.v.home_download_told and len(tracks) < DL.BIG:
            self.download_now(tracks)
        else:
            self.ask_download(tracks, len(rows) - len(tracks), it.get("name", ""))

    def songs_of(self, it: dict) -> list[dict] | None:
        """An album's or playlist's songs; None while its page is asked for."""
        uri = it.get("uri") or ""

        if uri == "liked":
            return list(self.liked_rows)

        got = self.pl_data(uri) if it.get("kind") == "playlist" else self.src(uri).get("album:" + uri)

        if got is not None:
            return list(got.get("tracks") or [])

        if not uri.startswith("mild:"):
            getattr(self.src(uri), "playlist" if it.get("kind") == "playlist" else "album")(uri)

        return None

    def ask_download(self, tracks: list[dict], had: int, name: str) -> None:
        n, d = len(tracks), self.downloads
        mins = sum((t.get("ms") or 210000) for t in tracks) / 60000
        size = mins * DL.RATE["opus"] * 60 / 8 / 1000                       # MB
        at = d.folder()

        while not at.exists() and at != at.parent:
            at = at.parent

        try:
            free = shutil.disk_usage(at).free / 1e6
        except OSError:
            free = 0

        big = lambda mb: f"{mb / 1000:.1f} GB" if mb >= 1000 else f"{max(1, round(mb))} MB"      # noqa: E731
        body = [f"About {big(size)}" + (f", {big(free)} free" if free else "") + f". Saved in {d.folder_text()}, "
                "with their names, covers and lyrics."]

        if had:
            body.append(f"{had} already on this computer {'is' if had == 1 else 'are'} skipped.")

        if free and size > free:
            body.append("That is more than the space left there.")

        def go(_dlg) -> None:
            self.v.home_download_told = True

            self.v.autosave()
            self.download_now(tracks)

        one = tracks[0].get("title", "this song")

        self.v.ask({"title": f"Download {f'“{one}”' if n == 1 else f'{n} songs'}?", "body": body, "yes": "Download",
                    "no": "Cancel", "ok": go, "alt": ("Change folder…", lambda: (
                        self.pick_download_dir(), self.ask_download(tracks, had, name)))})

    def download_now(self, tracks: list[dict]) -> None:
        n = self.downloads.add(tracks)
        what = f"“{tracks[0].get('title', '')}”" if n == 1 else f"{n} songs"

        self.say(f"Downloading {what}" if n else "Already being downloaded")

    def downloads_over(self, saved: int, failed: int) -> None:
        if saved or failed:
            self.say((f"Downloaded {saved} song{'s' if saved != 1 else ''}" if saved else "Nothing was downloaded")
                     + (f"; {failed} didn't work, see On this computer" if failed else ""))

    def pick_download_dir(self) -> None:
        """Where downloads go; the ones already made stay where they are, and stay in the library."""
        from PyQt6.QtWidgets import QFileDialog

        v, was = self.v, self.downloads.folder()
        got = QFileDialog.getExistingDirectory(v, "Download songs to", str(was if was.is_dir() else pathlib.Path.home()))

        if not got or pathlib.Path(got) == was:
            return

        if not os.access(got, os.W_OK):
            self.say(f"Mild Lyrics can't write to {got}")
            return

        if was.is_dir() and any(was.iterdir()) and str(was) not in self.local_dirs():
            self.keep_dirs([*self.local_dirs(), str(was)])

        v.home_download_dir = "" if pathlib.Path(got) == self.downloads.default() else got

        self.lib.set_dirs(self.scan_dirs())
        self.lib.scan()
        v.autosave()
        self.say(f"Songs download to {self.downloads.folder_text()}")
