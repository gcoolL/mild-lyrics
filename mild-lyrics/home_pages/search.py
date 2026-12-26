"""Search, over the library, the lyrics and the services."""

from __future__ import annotations

import itertools
import re
import time

from PyQt6.QtCore import QRectF, Qt

import stream_source as SS
from words import genius_roman as GR
from stream_source.apple_search import line_answers
from . import taste
from .common import _row_of, INK, LINE_LIFT, MEDLEY, SEARCH_TABS, W_

NONE: list = []         # no lyric hits: always the same list, for made()'s keys


class Search:
    """Search, over the library, the lyrics and the services."""

    # =============================================================== Search
    def search_changed(self) -> None:
        self.sel = -1

        if self.offline:                    # offline: this computer's songs, nothing asked
            return

        self._typed_at = time.monotonic()

        self._q_timer.start()

        q = self.v.bq_field.text

        self.v.wind_genius("" if self.search_src(q) is self.links else q)

    def run_search(self) -> None:
        q = self.v.bq_field.text.strip()

        if len(q) >= 2 and not self.offline:
            self.search_src(q).search(q)
            if self.search_src(q) is self.links:
                return

            if self.search_tab == "YouTube" and self.yt.found(q) is None and not self.yt.failed("search:" + q):
                self.yt.search(q)

            if len(q.split()) >= 3 and SS.asks_first(q)[1]:
                self.lyr_q.search(q)        # a line's first recording: deeper than the catalogue's answer goes

    def search_key(self, ev) -> bool:
        v = self.v
        k = ev.key()
        songs = self._s_songs

        if k == Qt.Key.Key_Down:
            self.sel = min(len(songs) - 1, self.sel + 1)

            return True

        if k == Qt.Key.Key_Up:
            self.sel = max(-1, self.sel - 1)

            return True

        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            q = v.bq_field.text.strip()

            if q:
                self.remember_q(q)

            if 0 <= self.sel < len(songs):
                self.play(songs[self.sel])
            elif self._s_top:
                self.open_item(self._s_top)

            return True

        used, changed = v.field_key(v.bq_field, ev)

        if used:
            if changed:
                self.search_changed()

            return True

        return False

    def remember_q(self, q: str) -> None:
        was = [x for x in str(self.v.home_recent_q or "").split("\n") if x and x.lower() != q.lower()]
        self.v.home_recent_q = "\n".join([q] + was[:7])

    def page_search(self, p, x, y, w, L) -> float:
        S = self.S
        q, y = self.search_field(p, x, y, w)

        if not q:
            return self.search_empty(p, x, y, w)

        offline = self.offline
        src = self.search_src(q)
        found = None if offline else src.found(q)
        got = self.by_taste(q, found) if found and src is not self.links else found or {}

        if not got and not offline and len(q) >= 2 and src.age("search:" + q) > 600 \
                and not self._q_timer.isActive():
            self._q_timer.start()

        link = src is self.links
        lyr = NONE if link else self.lyric_hits(q, got)
        # (the clock: what line_song asked and could not get is asked for again)
        key = (q, got if found else None, offline, link, lyr, self.got_rev, self.liked_rows, self.all_here(),
               self.player.current, int(time.monotonic() // 5), *self.heard_key(), *self.kinds_key())
        songs, lifted = self.made("search songs", key, lambda: self._search_songs(q, got, lyr, src))
        artists = got.get("artists") or []
        albums = got.get("albums") or []
        self._s_songs = songs
        tab = self.search_tab

        if link and not {"Songs": songs, "Artists": artists, "Albums": albums}.get(tab):
            tab = "Top results"             # what a link is, whichever tab was left open

        short = self.bp in ("XS", "S")

        self.seg(p, x, y, [(t, "Local" if short and t == "On this computer" else t) for t in SEARCH_TABS], tab,
                 "stab", px=14.5)
        y += S(56)
        if tab == "On this computer":
            mine = self.by_sort("search_here", songs if offline else self.here_matches(q))

            if not mine:
                return self.empty(p, x, y, w, f"Nothing on this computer for “{q}”.")

            return self.table(p, x, y, w, mine, extra=["ALBUM"], numbers=True, context=mine, sort="search_here")

        if tab == "YouTube" and offline:
            return self.empty(p, x, y, w, "You're offline: YouTube is searched once you're back online.")

        if tab == "YouTube":                # its own search: the catalogue may know nothing by that name
            return self.search_youtube(p, x, y, w, q)

        if not (songs or artists or albums or lyr):
            return self.search_nothing(p, x, y, w, q, src, got)

        top = self._s_top = self.search_best(q, got, lifted, songs)

        if tab == "Top results":
            few = self._s_songs = self.made("search few", (songs,), lambda: self.unlike(songs, 4))

            return self.search_summary(p, x, y, w, top, few, artists, albums, lyr)

        if tab == "Songs":
            songs = self.by_sort("search", [s_ if s_.get("_x") else dict(s_, _x=[s_.get("album", "")])
                                            for s_ in songs])

            return self.table(p, x, y, w, songs, extra=["ALBUM"] if songs else [], numbers=True, context=[],
                              sort="search") if songs else self.empty(p, x, y, w, "No songs.")

        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

        if tab == "Artists":
            have = {a_.get("uri") for a_ in artists}
            more = [t_ for t_ in self.ties_of(top) if t_.get("uri") not in have]

            return self.tiles(p, x, y, w, artists + more, cols, round_=True, lines=1)

        if tab == "Albums":
            return self.tiles(p, x, y, w, albums, cols)

        return self.lyric_list(p, x, y, w, lyr) if lyr else self.empty(
            p, x, y, w, "No lyric found with that line yet. Apple Music and Genius are asked once you stop typing.")

    def listener(self) -> taste.Taste:
        """What the play log says of who is listened to, read again once it grew."""
        rows = self.log.load()

        return self.made("taste", (self.log.rev, rows, len(rows)), lambda: taste.Taste(self.log))

    def by_taste(self, q: str, found: dict) -> dict:
        """The catalogue's answer, the artists listened to here in front (taste.favour), and spelt as on
        their page."""
        mine = self.listener()
        playing = tuple(a.get("name", "") for a in self.v.credits() or [])      # spelt's

        def make() -> dict:
            got = taste.favour(q, found, mine)

            return dict(got, **{k: self.spelt_rows(got.get(k) or []) for k in ("tracks", "artists", "albums")})

        self.portraits.ask(found.get("sung_by") or {})

        return self.made("search taste", (q, found, mine, playing, self.player.active, self.portraits.rev), make)

    def search_field(self, p, x, y, w) -> tuple[str, float]:
        """The field at the top, with what is typed in it and an x to clear it; returns that and the y under it."""
        S, v = self.S, self.v
        fld = v.bq_field
        box = QRectF(x, y, w, S(52))

        self.rr(p, box, S(12), self.a(0.08), self.a(0.14))
        self.icon(p, "search", QRectF(box.x() + S(16), box.center().y() - S(10), S(20), S(20)), self.a(0.62))

        p.setFont(self.font(19, W_.DemiBold))
        p.setPen(INK)

        v._paint_field(p, fld, QRectF(box.x() + S(48), box.y() + S(8), box.width() - S(100), box.height() - S(16)),
                       self.fm(19, W_.DemiBold), "Songs, artists, albums or a line you remember")

        q = fld.text.strip()

        if q:
            xb = QRectF(box.right() - S(42), box.center().y() - S(14), S(28), S(28))

            self.rr(p, xb, S(14), self.a(0.18 if self.hot("act", "clear_q") else 0.10))
            self.icon(p, "x", xb.adjusted(S(8), S(8), -S(8), -S(8)))
            self.hit("act", "clear_q", xb)

        y = box.bottom() + S(16)

        return q, y

    def search_youtube(self, p, x, y, w, q: str) -> float:
        """The YouTube tab: its own search, for what the catalogue may know nothing of by that name."""
        yt = self.yt.found(q)
        self._s_songs, self._s_top = [], None       # what the arrows and Enter play: this tab's rows

        if yt is None:
            if self.yt.failed("search:" + q):
                return self.empty(p, x, y, w, "YouTube didn’t answer. Trying again shortly.")

            if time.monotonic() - self._typed_at > 0.3:     # typing: run_search asks once it stops
                self.yt.search(q)

            return self.empty(p, x, y, w, "Asking YouTube…")

        rows = [dict(t, _i=i, _x=[f"{t['plays']:,} views" if t.get("plays") else ""])
                for i, t in enumerate(yt.get("tracks") or [])]
        self._s_songs, self._s_top = rows, rows[0] if rows else None

        if not rows:
            return self.empty(p, x, y, w, "Nothing on YouTube for that.")

        return self.table(p, x, y, w, rows, extra=["VIEWS"], numbers=True, context=[])

    def search_nothing(self, p, x, y, w, q: str, src, got: dict) -> float:
        """What it says with nothing to show."""
        S, offline, link = self.S, self.offline, src is self.links
        self._s_top = None                          # Enter: not the last search's
        busy = len(q) >= 2 and ("search:" + q) not in src.data and not offline
        say = ("You're offline: that link is read once you're back online" if offline and link else
               "Reading the link…" if busy and link else "Searching…" if busy else
               f"Nothing on this computer for “{q}” (you're offline)" if offline else
               f"Couldn’t read that link: {got['error']}" if got.get("error") else f"Nothing found for “{q}”")

        self.text(p, QRectF(x, y, w, S(30)), say, 17, W_.Bold, self.a(0.62))
        return y + S(40)

    def search_best(self, q: str, got: dict, lifted: dict | None, songs: list) -> dict | None:
        """The top result: a line or link's own song, the catalogue's, an artist of that name, a song."""
        artists, albums = got.get("artists") or [], got.get("albums") or []
        top = lifted or got.get("top_item")

        if top is None and got.get("top"):
            top = next((a for a in artists + albums + songs if a.get("uri") == got["top"]), None)

        top = top or (artists[0] if artists and artists[0]["name"].lower().startswith(q.lower()) else
                      songs[0] if songs else None)

        if top and top.get("kind") == "artist" and songs and not self.sings(top, songs[:10]) \
                and not top["uri"].startswith(SS.CHANNEL):          # (a label sings none of its own)
            top = songs[0]                  # an artist merely named like the song, singing none of these

        return top

    def search_summary(self, p, x, y, w, top: dict | None, songs: list, artists: list, albums: list,
                       lyr: list) -> float:
        """The Top results tab: the best one, and the first few of each kind."""
        S = self.S

        if top is not None:
            y = self.top_result(p, x, y, w, top, songs)

        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        ties = self.ties_of(top)

        if ties:
            y = self.head(p, x, y, w, f"Connected to {self.tie_name(top)}")
            y = self.tiles(p, x, y, w, ties, cols, round_=True, lines=2, max_rows=1) + S(20)

        if artists:
            y = self.head(p, x, y, w, "Artists", link="See all", link_kind="stab", link_arg="Artists")
            y = self.tiles(p, x, y, w, artists, cols, round_=True, lines=1, max_rows=1) + S(20)

        if albums:
            y = self.head(p, x, y, w, "Albums", link="See all", link_kind="stab", link_arg="Albums")
            y = self.tiles(p, x, y, w, albums, cols, max_rows=1) + S(20)

        if lyr:
            y = self.head(p, x, y, w, "In lyrics", link="See all", link_kind="stab", link_arg="Lyrics")
            y = self.lyric_list(p, x, y, w, lyr[:3])

        return y

    def top_result(self, p, x, y, w, top: dict, songs: list) -> float:
        """The best result on a card, and the first songs beside it or under it."""
        S, two = self.S, self.bp in ("L", "M")
        lw = w * 0.56 if two else w
        yh = self.head(p, x, y, lw, "Top result")
        card = QRectF(x, yh, lw, S(276))             # 16 between the kind line and Play

        self.rr(p, card, S(14), self.a(0.10 if self.hot("item", top) else 0.06), self.a(0.10))

        rnd = top.get("kind") == "artist"

        self.cover(p, QRectF(card.x() + S(22), card.y() + S(22), S(112), S(112)), top.get("art", ""),
                   S(8), top.get("name", ""), round_=rnd)
        self.text(p, QRectF(card.x() + S(22), card.y() + S(146), lw - S(44), S(40)), top.get("name", ""),
                  30, W_.Black)

        kind = {"artist": "Artist", "album": "Album", "track": "Song", "playlist": "Playlist",
                "genre": "Genre"}.get(top.get("kind"), "")

        self.text(p, QRectF(card.x() + S(22), card.y() + S(186), lw - S(44), S(22)),
                  kind + (f" · {top.get('_shown') or top['sub']}" if top.get("sub") and kind != "Artist" else ""), 14.5,
                  W_.Medium, self.a(0.62))
        self.hit("item", top, card)
        self.button(p, card.x() + S(22), card.bottom() - S(52), "Play", "play_item", top, icon="play",
                    style="primary")
        if two:
            sx = x + lw + S(24)
            sw = w - lw - S(24)
            yy = self.head(p, sx, y, sw, "Songs", link="See all", link_kind="stab", link_arg="Songs")

            self.table(p, sx, yy - S(12), sw, songs, numbers=False, panel=False, context=[])

            y = max(card.bottom(), yy + S(4 * 62)) + S(30)
        else:
            y = card.bottom() + S(30)
            y = self.head(p, x, y, w, "Songs", link="See all", link_kind="stab", link_arg="Songs")
            y = self.table(p, x, y, w, songs, numbers=False, panel=False, context=[]) + S(20)

        return y

    def _search_songs(self, q: str, got: dict, lyr: list[dict], src) -> tuple[list[dict], dict | None]:
        """(the songs that answer `q`, best first; the one its words are a line of, if any)."""
        songs = [dict(t, kind="track") for t in got.get("tracks") or []]

        if self.offline:
            songs = self.here_matches(q)
        elif not songs and src is not self.links:
            songs = self.own_matches(q)

        lifted = self.line_song(q, songs, lyr, src)

        if lifted is not None:
            songs = [s_ for s_ in songs if s_ is not lifted and s_.get("uri") != lifted.get("uri")]
            lifted = self.spelt_rows([lifted])[0]
            songs = [lifted] + songs

        for i, s_ in enumerate(songs):
            s_["_i"] = i

        return songs, lifted

    @staticmethod
    def unlike(songs: list[dict], n: int) -> list[dict]:
        """The first `n` songs that look different here: a single and its album's copy read the same."""
        seen, out = set(), []

        for s_ in songs:
            k = (s_.get("name", "").casefold(), str(s_.get("sub", "")).casefold())

            if k not in seen:
                seen.add(k)
                out.append(dict(s_, _i=len(out)))
                if len(out) == n:
                    break

        return out

    @staticmethod
    def tie_name(top: dict | None) -> str:
        """Whose ties the Connected row shows: the top artist, or the top album's artist."""
        if not top:
            return ""

        if top.get("kind") == "artist":
            return top.get("name", "")

        if top.get("kind") == "album":
            return ((top.get("artists") or [{}])[0] or {}).get("name", "")

        return ""

    def ties_of(self, top: dict | None) -> list[dict]:
        """Artists tied to the top result's by band membership (stream_source.artist_links): Fort
        Minor's Mike Shinoda, and Linkin Park through him. [] while MusicBrainz is asked."""
        name = self.tie_name(top)

        if not name or self.offline:
            return []

        return self.spelt_rows([dict(t_, kind="artist") for t_ in self.ties.get(name) or []])

    @staticmethod
    def sings(artist: dict, songs: list[dict]) -> bool:
        """Whether any of `songs` credits `artist`, by uri or by name."""
        uri, name = artist.get("uri", ""), SS.norm(artist.get("name", ""))

        for s in songs:
            cred = s.get("artists") or [{"name": n} for n in str(s.get("sub", "")).split(", ")]

            if any((uri and a.get("uri") == uri) or SS.norm(a.get("name", "")) == name for a in cred):
                return True

        return False

    def here_matches(self, q: str) -> list[dict]:
        """This computer's files whose title, artist or album hold every word of `q`."""
        here, cur = self.all_here(), self.player.current
        words = SS.norm(q).split()
        said = self.made("here said", (here, len(here)), lambda: [
            SS.norm(" ".join((t.get("title", ""), t.get("artist", ""), t.get("album", "")))) for t in here])

        return self.made("here matches", (q, here, len(here), cur, self.kinds.rev), lambda: [
            dict(self.local_item(t), _x=[t.get("album", "")], _on=cur is t)
            for t, hay in zip(here, said) if all(w_ in hay for w_ in words)])

    def own_matches(self, q: str) -> list[dict]:
        """Songs already here that answer `q`, shown while the catalogue is asked."""
        n = q.lower()
        out, seen = [], set()
        pool = itertools.chain(self.liked_rows, (_row_of(r) for r in self.log.recent(300)),
                               (self.local_item(t) for t in self.all_here()))

        for r in pool:
            name, sub = r.get("name", ""), r.get("sub", "")
            k = (name + "|" + sub).lower()

            if k in seen or (n not in name.lower() and n not in sub.lower()):
                continue

            seen.add(k)
            out.append(dict(r))
            if len(out) >= 8:
                break

        return out

    def search_empty(self, p, x, y, w) -> float:
        S = self.S
        qs = [x_ for x_ in str(self.v.home_recent_q or "").split("\n") if x_]

        if qs:
            y = self.head(p, x, y, w, "Recent searches")
            cx = x

            for q in qs[:8]:
                fm = self.fm(15, W_.DemiBold)
                bw = fm.horizontalAdvance(q) + S(32)

                if cx + bw > x + w:
                    break

                r = QRectF(cx, y, bw, S(36))

                self.rr(p, r, S(18), self.a(0.14 if self.hot("recent_q", q) else 0.08))
                self.text(p, r, q, 15, W_.DemiBold, INK, Qt.AlignmentFlag.AlignHCenter, elide=False)
                self.hit("recent_q", q, r)
                cx += bw + S(8)

            y += S(60)

        y = self.head(p, x, y, w, "Ways to search")
        tips = [("Search a line", "Words you half remember, in order; saved lyrics and Genius are searched too",
                 "lovely"),
                ("Only word-by-word", "The Songs tab marks which have line timing only", ""),
                ("Artists and albums", "Mixed into Top results, or a tab each", "")]
        cols = 3 if self.bp in ("L", "M") else 1
        cw = (w - S(16) * (cols - 1)) / cols
        fm = self.fm(13.5, W_.Medium)
        lines = max(1, max(int(fm.horizontalAdvance(s_) // max(1.0, cw - S(40))) + 1 for _t, s_, _q in tips))
        ch = S(62) + lines * fm.height() * 1.35

        for i, (t, s_, q) in enumerate(tips):
            r, c = divmod(i, cols)
            card = QRectF(x + c * (cw + S(16)), y + r * (ch + S(14)), cw, ch)

            self.rr(p, card, S(12), self.a(0.10 if self.hot("recent_q", q or t) else 0.06), self.a(0.10))
            self.text(p, QRectF(card.x() + S(18), card.y() + S(16), cw - S(36), S(24)), t, 16, W_.Bold)
            self.wrap(p, card.x() + S(18), card.y() + S(44), cw - S(36), s_, 13.5, W_.Medium, self.a(0.62), rows=4)
            if q:
                self.hit("recent_q", q, card)

        return y + ((len(tips) + cols - 1) // cols) * (ch + S(14))

    def lyric_hits(self, q: str, got: dict) -> list[dict]:
        """Songs with `q` in their lyrics: those held here, those the catalogue's answer `got` brought with
        their line, then Genius's."""
        v = self.v
        key = (q, v.clock.tid, v.index.songs, len(v.index.songs), v.index.built, self.offline, self.lyr_q.found(q),
               v.gq_query, v.gq_hits, len(v.gq_hits), got or None)

        return self.made("lyric hits", key, lambda: self._lyric_hits(q, got)) if len(q) >= 3 else NONE

    def _lyric_hits(self, q: str, got: dict) -> list[dict]:
        out = []

        for h in self.v.index.search(q, self.v.clock.tid, limit=12):
            if h.get("why") == "name":
                continue

            out.append({"kind": "track", "uri": f"spotify:track:{h.get('id', '')}", "name": h.get("title") or "",
                        "sub": h.get("artist", ""), "line": h.get("line", ""), "art": "", "held": True})

        def pair(name: str, by: str) -> tuple:
            return GR.key(re.sub(r"\s*[\(\[].*?[\)\]]", "", name or "")), GR.key(re.split(r",|&", by or "")[0])

        known = {pair(o["name"], o["sub"]) for o in out}

        brought = [t for t in got.get("tracks") or [] if t.get("line") and len(q.split()) >= 3]

        brought.sort(key=lambda t: not line_answers(q, t))
        for t in brought[:SS.LYRIC_ROWS] + (self.lyr_q.found(q) or []) if not self.offline else []:
            if pair(t.get("name", ""), t.get("sub", "")) not in known:
                known.add(pair(t.get("name", ""), t.get("sub", "")))
                out.append(dict(t, kind="track"))

        known |= {(GR.key(o["name"]), GR.key(o["sub"])) for o in out}     # genius_rows' own form too
        for g in self.v.genius_rows(q, known) or []:
            if pair(g.get("title", ""), g.get("artist", "")) in known:
                continue

            out.append({"kind": "genius", "name": g.get("title", ""), "sub": g.get("artist", ""),
                        "line": g.get("line", ""), "art": g.get("art", ""), "genius": g})

        return out

    def said_in(self, line: str, songs: list[dict]) -> dict | None:
        """Of the catalogue's songs that came with `line` in their lyrics, one by an artist listened to, else
        the best known. One of the same name before it, told with another line or none, is as good:
        Cutting Crew's Died In Your Arms, ahead of its covers."""
        level = self.listener().by
        sung = [t for t in songs if line_answers(line, t)]

        if not sung:
            return None

        best = max(sung, key=lambda t: (level(t), t.get("plays", 0)))
        own = SS.title_words(best.get("name", ""))

        for t in songs[:songs.index(best)]:
            if t not in sung and level(t) >= level(best) \
                    and SS.one_song_title(own, SS.title_words(t.get("name", ""))):
                return dict(t, line=best["line"])

        return best

    def line_song(self, q: str, songs: list[dict], lyr: list[dict], src) -> dict | None:
        """A search that is a line from a song: that song, found by its name, to lead the results.
        The catalogue matches the words alone ("…a sign of the times..." got Everything Suxxx)."""
        line, first = SS.asks_first(q)                      # "…died in your arms original": its first recording

        if src is self.links or len(line.split()) < 4:
            return None

        # it is a song's name too: the first one's, where the songs came with their lines, in Apple's order
        # ("we're no strangers to love" is also a stranger's song, further down)
        if any(SS.norm(s_.get("name", "")) == SS.norm(line)
               for s_ in songs[:1 if any(t.get("line") for t in songs) else 5]):
            return None

        said = self.said_in(line, songs)

        if said is not None and not (lyr and lyr[0].get("held")):
            lyr = [said] + lyr

        for hit in lyr[:4]:
            if hit.get("line") and hit.get("name"):
                score, why = GR.score_song(line, hit["name"], hit.get("sub", ""), hit["line"])

                if why == "line" and score >= LINE_LIFT:
                    break
        else:
            return None

        # None: the song is being asked for by its name, the one already here leads until then
        got = self.best_version(q, hit, songs, lyr, src, first)

        if got is not None:
            hit, playable = got

            if playable:
                return hit

        title, by = SS.norm(hit["name"]), SS.norm(str(hit.get("sub", "")).split(",")[0])
        odd = SS.odd_take(hit["name"])

        def same(t: dict) -> bool:                          # norm() drops "(Instrumental)": not its take
            return SS.norm(t.get("name", "")) == title and by in SS.norm(t.get("sub", "")) \
                and (odd or not SS.odd_take(t.get("name", "")))

        def pick(ts: list) -> dict | None:
            """The song's own name untagged first, most played first: Deezer's first "Tainted Love"
            by Soft Cell was a Brooklyn Fire Retouch, its first Bohemian Rhapsody a 27k-play reissue."""
            hits = [t for t in ts if same(t)]

            return max(hits, key=lambda t: (SS.plain_take(t.get("name", "")), t.get("plays", 0))) if hits else None

        lead = pick(songs)

        if lead is not None or got is None:
            return lead

        ask = f"{hit['name']} {hit.get('sub', '')}".strip()
        got = src.found(ask)

        if got is None:
            src.lookup(ask)
            return None

        lead = pick(got.get("tracks") or [])

        return dict(lead, kind="track") if lead else None

    def best_version(self, q: str, hit: dict, songs: list[dict], lyr: list[dict], src,
                     first: bool = False) -> tuple[dict, bool] | None:
        """The most played version of the song `hit` is, or with `first` its earliest, among those
        Apple found the typed words in, and whether it is a track of the catalogue searched; None
        while the catalogue is asked for the song by its name. Apple orders by the words alone:
        "woah, i just died in your arms tonight" led with Smokie's cover (39k plays), Cutting Crew's
        own (894k) not in its first five. And the line finds covers in Deezer, not Queen's own
        Bohemian Rhapsody: asked by its name, it has each version's best-known release. A song from
        your own lyrics stays, unless the first recording is asked for; a song that only shares the
        name ("Hello", Lionel Richie's) is no version, Apple not having found the words in it."""
        if hit.get("held") and not first:
            return hit, False

        sung = self.lyr_q.sung_in(q) or (src.found(q) or {}).get("sung")
        own = SS.title_words(hit.get("name", ""))

        if not sung or not own:
            return hit, False

        ask = " ".join(own)
        got = src.found(ask)

        if got is None:
            src.lookup(ask)
            return None

        named = [dict(t, kind="track") for t in got.get("tracks") or []]
        medley, odd = bool(MEDLEY.search(hit.get("name", ""))), SS.odd_take(hit.get("name", ""))
        kin = [t for t in [hit] + lyr + songs + named
               if t.get("plays") and t.get("uri")
               and SS.lyric_key(t.get("name", ""), str(t.get("sub", ""))) in sung
               and SS.one_song_title(own, SS.title_words(t.get("name", "")))
               and (medley or not MEDLEY.search(t.get("name", "")))
               and (odd or not SS.odd_take(t.get("name", "")))]
        # Spotify's plays are play counts, Deezer's its rank: weighed against their own kind only
        spot = [t for t in kin if str(t["uri"]).startswith("spotify:")]
        kin = spot or kin

        def by(t) -> str:
            return SS.lyric_key("", str(t.get("sub", "")))[1]

        if first:
            # Apple's release dates are the recording's, remasters and best-ofs included (Dolly
            # Parton's 1974 on Ultimate Dolly Parton); a tie goes to the one Apple ranked higher
            fam = sorted(v for v in sung.values() if v[0] != "9999"
                         and SS.one_song_title(own, SS.title_words(v[2]))
                         and (medley or not MEDLEY.search(v[2])))

            if fam:
                _, _, name, artist = fam[0]
                theirs = [t for t in kin if by(t) == by({"sub": artist})]

                if not theirs:          # not among the songs: asked for by its name and artist
                    same = by({"sub": artist}) == by(hit)

                    return (hit if same else {"kind": "track", "name": name, "sub": artist}), False

                kin = theirs

        if not kin:
            return hit, False

        who = by(max(kin, key=lambda t: t["plays"]))       # the most played artist's, then their own recording:
        best = max((t for t in kin if by(t) == who),        # not a rework of it with more plays
                   key=lambda t: (SS.plain_take(t.get("name", "")), t["plays"]))

        if who == by(hit):
            return hit, False               # its own artist's: found by its name and artist, as ever

        here = {str(t.get("uri", "")).split(":")[0] for t in songs + named if t.get("uri")}

        return dict(best, kind="track"), str(best["uri"]).split(":")[0] in here

    def lyric_list(self, p, x, y, w, rows: list) -> float:
        S = self.S

        for r in rows:
            rr = QRectF(x, y, w, S(74))

            self.rr(p, rr, S(10), self.a(0.09 if self.hot("item", r) else 0.05))
            self.cover(p, QRectF(rr.x() + S(14), rr.y() + S(13), S(48), S(48)), r.get("art", ""), S(6),
                       r.get("name", ""), label=False)

            line = (r.get("line") or "").strip()

            self.text(p, QRectF(rr.x() + S(76), rr.y() + S(10), w - S(100), S(24)),
                      f"“{line}”" if line else r.get("name", ""), 16, W_.Bold)

            bits = [r.get("name")] if line else []

            bits.append(r.get("sub"))
            self.text(p, QRectF(rr.x() + S(76), rr.y() + S(38), w - S(100), S(22)),
                      " · ".join(x_ for x_ in bits if x_)
                      + ((" · on Genius" if line else " · on Genius, by its name") if r.get("kind") == "genius" else ""),
                      13.5, W_.Medium, self.a(0.55))
            self.hit("item", r, rr)
            y += S(82)

        return y
