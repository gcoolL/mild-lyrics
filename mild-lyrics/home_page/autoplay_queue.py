"""What plays once the queue runs out."""

from __future__ import annotations

import itertools
import time

from PyQt6.QtCore import QTimer

import stream_source as SS
from music import autoplay as AP, library as LIB
from home_pages import band_names, credit_names
from .common import _kept


class AutoplayQueue:
    """What plays once the queue runs out."""

    # ------------------------------------------------------------ autoplay
    def autoplay_fill(self) -> None:
        """Keep about AP.AHEAD songs like the one you chose queued after Mild Lyrics' own queue.

        Follows the anchor (the last song chosen by hand) and autoplay's songs heard since it,
        never skipped ones; candidates from auto_candidates, ranked by autoplay.pick. Waits while
        an ask is on its way so the sources fuse; when_online waits for a connection. On a rebuild
        (auto_rebuild) the old run stays until new picks replace it, and stays if none come. A run made
        at once (the queue ran out) while a source was still out is made again when it lands (auto_redo)."""
        pl = self.player

        if not self.v.home_autoplay or not pl.queue or self.v.listen.role == "hear" or pl.only:
            self.auto_want = False              # (listening along: the sharer picks every song)

            return

        if self.offline:
            self.autoplay_offline()
            return

        urgent = pl.ended or pl.wants_next

        if self.auto_redo and not urgent:
            # the hurried run went without the lists still out (Deezer's, which tells a small artist:
            # "We Own the Night" then played YouTube's padding, Dua Lipa; 2026-12-05): made again with them
            self.auto_rebuild = True

        queued = len(pl.queue) - pl.idx - 1
        hand = [t for t in pl.queue[pl.idx + 1:] if _kept(t)]
        ahead = len(hand) if self.auto_rebuild else queued

        if ahead >= AP.TOP_UP_BELOW and not urgent:
            self.auto_want = False

            return

        if hand and len(hand) >= AP.TOP_UP_BELOW:
            self.auto_want = False

            return

        anchor, _ok = self.auto_seeds()
        akey = LIB.song_key(anchor) if anchor else ""

        if akey != self.auto_anchor:                # a new song chosen: its skips start over
            self.auto_anchor, self.skipped_artists, self.auto_skips = akey, {}, 0
            self.auto_counted, self.src_tally = set(), {}

        liked = {AP.song(x) for x in self.liked_rows}
        heard_titles = {k for t in pl.queue for k in AP.keys(t)}      # the whole run: nothing twice

        heard_titles |= {k for i, r in enumerate(self.log.recent(80))
                         if i < AP.LIKED_REST or AP.song(r) not in liked for k in AP.keys(r)}

        past = self.auto_past()
        heard_songs = AP.resting(past, liked, time.time())
        used = lambda t: bool(AP.keys(t) & heard_titles) or AP.song(t) in heard_songs
        cands, waiting, failed = self.auto_candidates(drop=used)

        if waiting and not urgent:
            self.auto_want = True                   # the rest lands within seconds: fuse them all

            return

        late = {AP.song(r) for r in self.log.recent(AP.REST_PLAYS)} - liked
        rested = lambda titles: self.auto_candidates(
            drop=lambda t: bool(AP.keys(t) & titles) or AP.song(t) in late)[0]
        back = 0

        if not cands and (cands := rested(heard_titles)):
            heard_songs, back = late, 1             # all of them played lately: those not in the last plays come back

        redo = self.auto_redo
        self.auto_redo = bool(waiting and urgent)   # going now, without what is still out

        if not cands:
            self.auto_want = waiting

            if self.auto_rebuild and queued > ahead:
                self.auto_rebuild = waiting         # nothing new: the old run plays on
            elif failed and not waiting:
                self.when_online(self.autoplay_fill, "You're offline: autoplay carries on once you're back online",
                                 "Autoplay found no songs: the song sources are not answering")
            elif not waiting and queued == 0:
                self.say("Autoplay found no songs like this one")

            return

        self.auto_want = self.auto_redo             # a hurried run: the lists still out call again when they land
        self._net_tries = 0
        banned = self.banned_keys()
        tops = self.log.top_artists(int(self.v.home_look or 30), 20)
        most = max([n for _a, n in tops] or [1])
        fav = {AP.norm(a): n / most for a, n in tops}
        want = max(0, AP.AHEAD - ahead)
        pick = lambda songs, n, titles, out: AP.pick(
            songs, n, (anchor or {}).get("artist", ""), titles, out, banned, liked, fav, wbw=self.kind_of,
            prefer_wbw=bool(self.v.home_prefer_wbw), skipped_artists=self.skipped_artists,
            theme=(self._auto_theme or ("",))[0], scripts=AP.alphabets(anchor), backed=True, past=past)
        got = pick(cands, want, heard_titles, heard_songs)

        if back:
            back = len(got)
        elif len(got) < want and not waiting:
            titles = heard_titles | {k for t in got for k in AP.keys(t)}
            again = pick(rested(titles), want - len(got), titles, late)     # too few: some come back, last
            got, back = got + again, len(again)

        if not got:
            self.auto_rebuild = False

            return

        new = [dict(self.stream_of(t), _auto=True, _hop=t.get("_hop", 1),
                    **({"_src": t["_src"]} if t.get("_src") else {})) for t in got]
        by = {}

        for t in got:
            by[t.get("_src", "")] = by.get(t.get("_src", ""), 0) + 1

        self._auto_note("autoplay-fill", anchor=akey, rebuild=bool(self.auto_rebuild), ahead=ahead,
                        hurried=self.auto_redo, redo=redo,
                        got=len(got), back=back, by=by, lists=self._auto_lists, spare=self._auto_spare,
                        tally={k: v for k, v in self.src_tally.items() if any(v)},
                        theme=" / ".join(self._auto_theme or ()), junk=self._auto_junk, hood=self._auto_hood,
                        first=[f"{AP.title_of(t)}|{AP.artist_of(t)} @{t.get('_src', '')}"[:80] for t in got[:12]])
        if self.auto_rebuild:
            self.auto_rebuild = False

            pl.replace_after(hand + new)
        else:
            pl.enqueue(new)

        self.auto_smooth()
        if self.auto_resume or pl.ended:
            self.auto_resume = False

            pl.resume_after_end()

    def auto_past(self) -> dict:
        """AP.history of the play log, read again when a row is added."""
        rows = self.log.load()

        if self._auto_past is None or self._auto_past[0] != (self.log.rev, len(rows)):
            self._auto_past = (self.log.rev, len(rows)), AP.history(rows)

        return self._auto_past[1]

    def auto_smooth(self) -> None:
        """Autoplay's songs still to come, reordered so none comes in much quieter than the song
        before it (AP.smooth, loudness from self.loud); songs queued by hand never move."""
        pl = self.player

        if not pl.queue or self.v.listen.role == "hear":
            return

        q, out, prev, i = pl.queue, [], pl.current, pl.idx + 1

        for t in q[i:]:
            if t.get("_auto") and "_ord" not in t:      # pick's order, so each pass starts from it
                self._auto_ord += 1

                t["_ord"] = self._auto_ord

        while i < len(q):
            j = i

            while j < len(q) and not _kept(q[j]):
                j += 1

            if j == i:
                prev = q[i]

                out.append(prev)
                i += 1
                continue

            out += AP.smooth(prev, sorted(q[i:j], key=lambda t: t["_ord"]), self.loud.get)

            prev, i = out[-1], j

        if any(a is not b for a, b in zip(out, q[pl.idx + 1:])):
            pl.replace_after(out)

    def auto_seeds(self) -> tuple[dict | None, list[dict]]:
        """(anchor, heard): the last song chosen by hand at or before the one playing, and up to two
        of autoplay's songs after it that were listened to and came from the anchor's own lists
        (AP.SEED_HOPS), so the run never wanders off it. A skipped song never seeds."""
        pl = self.player
        q = pl.queue[:pl.idx + 1] or pl.queue[-1:]
        at = next((i for i in range(len(q) - 1, -1, -1) if not q[i].get("_auto")), 0)

        if not q:
            return None, []

        near = [t for t in q[at + 1:] if t.get("_heard") and t.get("_hop", AP.SEED_HOPS + 1) <= AP.SEED_HOPS
                and AP.src_net(self.src_tally, t.get("_src", "")) < AP.SRC_SOUR]

        return q[at], near[::-1][:2]

    def auto_heard(self, row: dict) -> None:
        """An autoplay song ended (the tracker's row). A skip counts against its artist and drops
        the artist's other queued picks; two skips in a row make the rest again from the anchor."""
        pl = self.player

        if not row.get("auto") or not pl.active or not self.v.home_autoplay:
            return

        if pl.last_step < 0:
            return                              # left by Previous: not a skip, and the queue stays

        once = AP.title_of(row) + "|" + AP.artist_of(row)
        src = self._src_of(row)

        if not row.get("skip"):
            self.auto_skips = 0

            if src and "heard|" + once not in self.auto_counted:
                self.auto_counted.add("heard|" + once)
                self.src_tally.setdefault(src, [0, 0])[1] += 1

            return

        if once in self.auto_counted:
            return                              # skipped again after going back: counted already

        self.auto_counted.add(once)
        if src:
            self.src_tally.setdefault(src, [0, 0])[0] += 1
            self._auto_note("autoplay-skip", song=once[:60], src=src, net=AP.src_net(self.src_tally, src))

        who = AP.artist_of(row)
        self.skipped_artists[who] = self.skipped_artists.get(who, 0) + 1

        self.auto_skips += 1

        after = pl.queue[pl.idx + 1:]

        if self.auto_skips >= 2:
            self.auto_skips = 0
            keep = [t for t in after if _kept(t)]          # songs queued by hand or played already never move

            if len(keep) < AP.TOP_UP_BELOW:
                # the run is made again, but held until its replacement lands: emptied first, a
                # refill that found nothing left the queue empty (2026-10-28)
                self.auto_rebuild = True

                QTimer.singleShot(0, self.autoplay_fill)
                return
        else:
            keep = [t for t in after if _kept(t) or AP.artist_of(t) != who]

        if len(keep) != len(after):
            pl.replace_after(keep)
            QTimer.singleShot(0, self.autoplay_fill)

    def _src_of(self, row: dict) -> str:
        """The list an autoplay song the tracker wrote a row for came from (its queue item's _src)."""
        pl, want = self.player, AP.norm(row.get("title", ""))

        for i in range(pl.idx, max(-1, pl.idx - 20), -1):        # Next presses run ahead of the rows
            t = pl.queue[i] if 0 <= i < len(pl.queue) else None

            if t is not None and t.get("_auto") and AP.title_of(t) == want:
                return t.get("_src", "")

        return ""

    def _auto_note(self, ev: str, **kw) -> None:
        log = getattr(self.player, "log", None)

        if log is not None:
            try:
                log(ev, **kw)
            except Exception:                    # noqa: BLE001
                pass

    def auto_candidates(self, seeds: list | None = None, drop=None) -> tuple[list, bool, bool]:
        """(candidate songs, best first; whether more are on their way; whether an ask failed).
        Seeded by `seeds` (player tracks), else auto_seeds. YouTube Music's song radio for each seed,
        Spotify's when it answers (at AP.SPOT_W), Deezer's artist radio for the first, fused by rank (AP.fuse, which
        leaves out what `drop` says); related artists' top songs only when those are too few.
        Each song carries `_hop`: 1 from the first seed's lists, 2 from a later seed's, and `_src`:
        the list it came from. Skips of a list's songs past those heard through halve its weight
        (AP.SRC_HALF) and leave it out at AP.SRC_OUT: the skips say which radio was off. Left-out
        lists come back as spares only when the rest cannot fill a run, so skipping never ends it.
        For a small artist (AP.SMALL_FANS) YouTube's rows outside its circle (AP.circle) sink to AP.FAR_W
        and its related artists' top songs always join: its radio was others' hits (So Good, 2026-12-05).
        Where Deezer has no related artists, YouTube Music's "Fans might also like" stands in for both.
        A junk YouTube radio (AP.junk: a fan upload's, or children's channels') is left out; the anchor's
        healthy one brings the radios of its first AP.HOOD_N rows, whose shared songs (AP.hood) are a list;
        a soundtrack or fan-song theme (AP.theme_of) brings its albums or its search (2026-12-17)."""
        if seeds is None:
            anchor, heard = self.auto_seeds()
            seeds = [anchor] + heard if anchor else []

        lists, weights, names, state = [], [], [], {"waiting": False, "failed": False}
        spare: list[tuple[list, float, str]] = []      # lists left out at AP.SRC_OUT
        self._auto_lists, self._auto_spare = {}, []
        self._auto_junk, self._auto_hood = [], []
        self._auto_theme = self.auto_theme(seeds[0]) if seeds else None
        kids_ok = bool(seeds) and AP.is_kids(seeds[0])     # children's rows only after a children's song

        def need(src, key: str, ask):
            got = src.get(key)

            if got is None:
                if src.failed(key):
                    state["failed"] = True
                else:
                    ask()

                    state["waiting"] = True

            return got

        # A small anchor artist's circle (AP.SMALL_FANS): its YouTube radios' rows by anyone else go
        # in a list of their own at AP.FAR_W, so songs like it lead and the padding comes last.
        near, a0 = None, None

        if seeds:
            a0, wait, fail = self.dz_artist_of(seeds[0])

            state["waiting"] |= wait
            state["failed"] |= fail
            if a0 is not None and 0 < (a0.get("fans") or 0) < AP.SMALL_FANS:     # 0: not counted (a credit)
                u0 = a0["uri"]
                r0 = need(self.dz, "radio:" + u0, lambda: self.dz.radio(u0))
                g0 = self.dz.get("artist:" + u0) or need(self.dz, "related:" + u0, lambda: self.dz.related(u0))

                if g0 is not None and (r0 is not None or (self.dz.failed("radio:" + u0) and g0.get("related"))):
                    # an artist radio that failed (Reggie Couz's, 2026-12-17): the related artists alone;
                    # with neither, the circle would be the artist only and every row far
                    near = AP.circle(a0.get("name", ""), (r0 or {}).get("tracks") or [], g0.get("related") or [])
                elif g0 is not None and r0 is None and self.dz.failed("radio:" + u0):
                    # Deezer has neither (ShadyVox, 2026-12-17): YouTube Music's "Fans might also like"
                    yr = self._auto_yt_related(a0.get("name", ""), need)

                    if yr:
                        near = AP.circle(a0.get("name", ""), [], yr)

        def add(tracks: list, w: float, name: str, leave: str = "", hop: int = 1) -> int | None:
            if near is not None and name.startswith(("yt:", "hood:")) and not name.endswith("~far"):
                far = [x for x in tracks if AP.artist_of(x) not in near]
                tracks = [x for x in tracks if AP.artist_of(x) in near]

                add(far, w * AP.FAR_W, name + "~far", leave, hop)

            net = AP.src_net(self.src_tally, name)

            w *= AP.SRC_HALF ** net

            self._auto_lists[name] = 0.0 if net >= AP.SRC_OUT else round(w, 3)
            tracks = [dict(x, kind="track", _hop=hop) for x in tracks if (not leave or x.get("uri") != leave)
                      and (kids_ok or not x.get("child"))]

            if tracks and net < AP.SRC_OUT:
                lists.append(tracks)
                weights.append(w)
                names.append(name)
                return len(lists) - 1

            if tracks:
                spare.append((tracks, w, name))

            return None

        own = None                                      # where the anchor's YouTube Music radio is in lists
        stood_in = False                                # the anchor's radio was junk: its video's stands in

        for n, t in enumerate(seeds[:3]):
            w = 1.0 if n == 0 else 0.5                  # the anchor leads; songs heard since widen it
            vid = self.resolver.yt_of(t)

            if vid:
                got = need(self.yt, "radio:youtube:" + vid, lambda: self.yt.radio(vid))

                if got is not None and AP.junk(got, t):
                    self._auto_junk.append("yt:" + vid)

                    got = None

                    if n == 0:
                        got, vid = self._auto_video_radio(t, vid, need)
                        stood_in = got is not None

                if got is not None:
                    at = add(got.get("tracks") or [], w, "yt:" + vid, hop=1 + (n > 0))
                    own = at if n == 0 else own

                    if n == 0:
                        self._auto_neighbours(got, vid, need, add)
            elif n == 0 and t.get("stream") and self.resolver.key(t) in self.resolver.busy:
                state["waiting"] = True                 # its upload is still being found: the radio follows

            sid = self.resolver.spotify_of(t) if t.get("stream") else t.get("spotify", "")

            if self.online and sid and n < 2:
                got = need(self.spot, "radio:spotify:track:" + sid,
                           lambda: self.spot.radio("spotify:track:" + sid))

                if got is not None:
                    add(got.get("tracks") or [], w * AP.SPOT_W, "sp:" + sid, "spotify:track:" + sid, 1 + (n > 0))

        if self._auto_theme:
            self._auto_theme_list(self._auto_theme, seeds[0], need, add)

        if seeds:
            a = a0

            if a is not None:
                uri = a["uri"]
                r = need(self.dz, "radio:" + uri, lambda: self.dz.radio(uri))

                if r is not None:
                    add(r.get("tracks") or [], 0.5, "dz:" + uri)
                    if near is None and own is not None and not stood_in \
                            and AP.stray(lists[own], r.get("tracks") or []):
                        weights[own] = min(weights[own], AP.STRAY_W)    # its music video's radio stands in
                        self._auto_lists[names[own]] = round(weights[own], 3)
                        a0 = seeds[0]
                        title, who = a0.get("title") or a0.get("name") or "", a0.get("artist") or a0.get("sub") or ""
                        mv = need(self.yt, f"mv:{title}|{who}", lambda: self.yt.video_of(title, who))
                        mvid = (mv or {}).get("vid") or ""

                        if mvid and mvid != self.resolver.yt_of(a0):
                            got = need(self.yt, "radio:youtube:" + mvid, lambda: self.yt.radio(mvid))

                            if got is not None:
                                add(got.get("tracks") or [], 1.0, "yt:" + mvid)

                if (near is not None or len(AP.fuse(lists)) < AP.AHEAD) and not state["waiting"]:
                    # one ask each for the related list and their top songs, not a whole artist page;
                    # a small artist's always: its circle is what its radios lack (2026-12-05)
                    # and with the anchor's radio junk and no video standing in, they are what the run is
                    # made of (the user's choice for such a song, 2026-12-17)
                    rel_w = 0.5 if near is not None or (self._auto_junk and own is None) else 0.25
                    ag = self.dz.get("artist:" + uri) or need(self.dz, "related:" + uri, lambda: self.dz.related(uri))

                    for ra in ((ag or {}).get("related") or [])[:6]:
                        ru = ra["uri"]
                        rg = self.dz.get("artist:" + ru) or need(self.dz, "top:" + ru, lambda: self.dz.top(ru))

                        if rg is not None:
                            add((rg.get("tracks") or [])[:4], rel_w, "dz-top:" + ru)

                    if ag is not None and not ag.get("related"):
                        self._auto_yt_top(a.get("name", ""), rel_w, need, add)
            elif not state["waiting"] and len(AP.fuse(lists)) < AP.AHEAD:
                # an artist Deezer does not know at all: YouTube Music's related artists instead
                line = seeds[0].get("artist") or seeds[0].get("sub") or ""

                for who in band_names(line) + credit_names(line)[:1]:
                    self._auto_yt_top(who, 0.5 if self._auto_junk and own is None else 0.25, need, add)

                    if state["waiting"] or self._auto_yt_related(who, need):
                        break

        out = AP.fuse(lists, weights, drop=drop, names=names)

        if spare and len(out) < AP.AHEAD and not state["waiting"]:
            # every list soured: their songs not yet played carry on after the live ones (2026-11-29)
            self._auto_spare = [n for _t, _w, n in spare]
            out = AP.fuse(lists + [t for t, _w, _n in spare], weights + [w for _t, w, _n in spare],
                          drop=drop, names=names + self._auto_spare)

        return out, state["waiting"], state["failed"]

    def _auto_yt_related(self, name: str, need) -> list[dict]:
        """YouTube Music's "Fans might also like" for an artist (SS.yt_related), [] until it lands."""
        if not name:
            return []

        got = need(self.yt, "related:youtube:" + name, lambda: self.yt.related(name))

        return (got or {}).get("related") or []

    def _auto_yt_top(self, name: str, w: float, need, add) -> None:
        """The top songs of the first AP.YT_RELATED artists YouTube Music relates to `name`, four each,
        at `w`: the related artists' list for an artist Deezer has none for."""
        for ra in self._auto_yt_related(name, need)[:AP.YT_RELATED]:
            who, bid = ra["name"], ra.get("bid", "")
            got = need(self.yt, "top:youtube:" + who, lambda: self.yt.artist_top(who, bid))

            if got is not None:
                add((got.get("tracks") or [])[:4], w, "yt-top:" + who)

    def auto_album(self, t: dict) -> str:
        """A song's album: its own, else the one its stream was saved with."""
        album = t.get("album") or ""

        if not album and t.get("stream"):
            album = ((self.resolver.ids.get(self.resolver.key(t)) or {}).get("meta") or {}).get("album") or ""

        return album

    def auto_theme(self, t: dict | None) -> tuple[str, str] | None:
        """AP.theme_of for a song: its title and its album."""
        if not t:
            return None

        return AP.theme_of(t.get("title") or t.get("name") or "", self.auto_album(t))

    def _auto_video_radio(self, t: dict, vid: str, need) -> tuple[dict | None, str]:
        """(radio, its video id) of the song's official music video, standing in for a junk radio of its
        upload; (None, vid) when it has none, so related artists fill the run (the user's choice, 2026-12-17)."""
        title, who = t.get("title") or t.get("name") or "", t.get("artist") or t.get("sub") or ""
        mv = need(self.yt, f"mv:{title}|{who}", lambda: self.yt.video_of(title, who))
        mvid = (mv or {}).get("vid") or ""

        if not mvid or mvid == vid:
            return None, vid

        got = need(self.yt, "radio:youtube:" + mvid, lambda: self.yt.radio(mvid))

        if got is None or AP.junk(got, t):
            if got is not None:
                self._auto_junk.append("yt:" + mvid)

            return None, vid

        return got, mvid

    def _auto_neighbours(self, radio: dict, vid: str, need, add) -> None:
        """The radios of the anchor radio's first AP.HOOD_N rows: the songs they share (AP.hood) as one
        list. It's Been So Long's FNAF songs lead then, and the hits its radio pads with fall behind."""
        rows = [x["yt"] for x in radio.get("tracks") or [] if x.get("yt")][:AP.HOOD_N]
        got = []

        for v in rows:
            r = need(self.yt, "radio:youtube:" + v, lambda: self.yt.radio(v))

            if r is not None and not AP.junk(r):
                got.append(r.get("tracks") or [])

        self._auto_hood = rows

        if len(got) >= AP.HOOD_MIN:
            add(AP.hood(got, radio.get("tracks") or []), AP.HOOD_W, "hood:" + vid)

    def _auto_theme_list(self, theme: tuple[str, str], anchor: dict, need, add) -> None:
        """The theme's own list. A soundtrack: its albums on Deezer (named after it, AP.THEME_MIN_TRACKS
        long, the anchor's own first), their songs taken in turn. A fan song or meme: YouTube Music's Songs
        search ("Minecraft parody")."""
        name, kind = theme

        if kind != "soundtrack":
            q = AP.theme_query(theme)
            got = need(self.yt, "songs:" + q, lambda: self.yt.songs(q))

            if got is not None:
                add([t for t in got.get("tracks") or [] if not AP.off_theme(t, theme)], AP.FAN_W, "theme:" + q)

            return

        found = need(self.dz, "albums:" + name, lambda: self.dz.albums(name))

        if found is None:
            return

        own = AP.norm(self.auto_album(anchor))
        score = "score" in own.split()
        albums = [a for a in found.get("albums") or []
                  if AP.names_theme({"name": a.get("name", "")}, name) and (a.get("count") or 0) >= AP.THEME_MIN_TRACKS
                  and (score or "score" not in a.get("name", "").lower())]       # a film's score is no songs

        albums.sort(key=lambda a: AP.norm(a.get("name", "")) != own)

        reads = []

        for a in albums[:AP.THEME_ALBUMS]:
            u = a["uri"]
            got = self.dz.get("album:" + u) or need(self.dz, "album:" + u, lambda: self.dz.album(u, first=False))

            if got is not None:
                reads.append(got.get("tracks") or [])

        rows = [x for row in itertools.zip_longest(*reads) for x in row if x is not None]

        if rows:
            add(rows, AP.THEME_W, "theme:" + name)

    def dz_artist_of(self, t: dict) -> tuple[dict | None, bool, bool]:
        """(Deezer artist, still asking, an ask failed) for a song: the first of its credited
        artists Deezer knows by that name (of namesakes, the one its copy of the song credits),
        else that copy's artist. Names in order, waiting on each: "Men" once took Of Mice & Men.
        A name cut at an "&" is asked whole first (band_names)."""
        line = t.get("artist") or t.get("sub") or ""
        said = [a.get("name", "") for a in t.get("artists") or [] if isinstance(a, dict)]
        bands = [n for n in band_names(line) if n not in said]
        names = [n for n in said + bands + credit_names(line) if n]
        title = t.get("title") or t.get("name") or ""
        failed = False

        for who in dict.fromkeys(names):
            found = self.dz.found(who)

            if found is None:
                if self.dz.failed("search:" + who):
                    failed = True

                    continue

                self.dz.lookup(who)
                return None, True, failed

            a = SS.best_artist(found.get("artists") or [], who)     # not "NF!" for NF

            if a is not None and who in bands and a.get("n_albums") == 0:
                a = None                    # "Baby Keem & Kendrick Lamar": a collaboration's name, nothing under it

            if a is not None:
                same = {x.get("uri") for x in found.get("artists") or []
                        if SS.norm(x.get("name", "")) == SS.norm(who)}

                if len(same) > 1 and title:         # namesakes: the song's own copy says which one
                    q = f"{title} {who}"
                    song = self.dz.found(q)

                    if song is None and not self.dz.failed("search:" + q):
                        self.dz.lookup(q)
                        return None, True, failed

                    for x in (song or {}).get("tracks") or []:
                        by = (x.get("artists") or [{}])[0]

                        if SS.norm(x.get("name", "")) == SS.norm(title) and by.get("uri") in same:
                            return {"name": by.get("name", ""), "uri": by["uri"]}, False, False

                return a, False, False

        if title and names:
            q = f"{title} {names[0]}"
            found = self.dz.found(q)

            if found is None:
                if self.dz.failed("search:" + q):
                    return None, False, True

                self.dz.lookup(q)
                return None, True, failed

            for x in found.get("tracks") or []:
                if SS.norm(x.get("name", "")) == SS.norm(title) and (x.get("artists") or [{}])[0].get("uri"):
                    a = x["artists"][0]

                    return {"name": a.get("name", ""), "uri": a["uri"]}, False, False

        return None, False, failed

    def autoplay_ran_out(self) -> None:
        if self.v.home_autoplay and not self.player.only:
            self.auto_resume = True

            self.autoplay_fill()
