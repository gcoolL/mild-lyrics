"""An album's, a playlist's and a genre's page."""

from __future__ import annotations

import re
import threading
import time

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QColor

import stream_source as SS
from .common import (
    CREDIT, day_words, dotted, edition_words, FEAT_IN_TITLE, GENRE_RETRY, GENRE_TOP, HERE,
    join_names, out_on, release_at, release_day, W_,
)


class Album:
    """An album's, a playlist's and a genre's page."""

    def page_album(self, p, x, y, w, L) -> float:
        S = self.S
        arg = self.arg or {}
        y0, y = y, y + self.S(58)           # its back button: after the glow
        uri = arg.get("uri", "")
        missing = False
        by_ = arg["by"] if "by" in arg else arg.get("sub", "").split(" · ")[0]     # "by": a tile whose sub says when
        away = uri.startswith("spotify:") and not self.online and self.spot.get("album:" + uri) is None

        if not uri or away:
            arg, missing = self.album_found(arg, by_, away)

        got = (self.dz if away and arg.get("uri") == uri else self.src(arg.get("uri", ""))).get(
            "album:" + arg.get("uri", ""))

        if got is None and self.offline:
            title = arg.get("name", "")
            got = self.made("album here", (self.all_here(), title, by_, self.kinds.rev),
                            lambda: self.album_here(title, by_))
            missing = got is None

        if got is None and missing and not self.offline:
            got, missing = self.apple_whole(arg.get("name", ""), by_)

        out_at = release_at((got or {}).get("release") or arg.get("release", ""))
        self.cd_at = out_at if out_at > time.time() else 0.0

        if out_at and not self.cd_at:
            self.released(arg.get("uri", ""))

        name = (got or arg).get("name", "")
        lead = ((got or {}).get("artists") or [{}])[0].get("name", "") or by_
        apple = self.apple_album_of(name, lead, got.get("upc", "")) if got is not None else None
        yt = self.yt_album_of(name, lead) if got is not None else None
        am = apple or {}
        exact = bool(am.get("exact", True))
        tracks, rows, wbw = self.made("album songs", (got, arg.get("uri", ""), apple, yt, self.cd_at, *self.kinds_key()),
                                      lambda: self._album_rows(got or {}, arg.get("uri", ""), am, yt or {}))
        kind, day, cap = self.album_caption(got or {}, am if exact else {}, am.get("genre", ""), wbw, out_at)
        art = (got or arg).get("art", "")
        tint = self.art_tint(art, am.get("bg", ""))
        t1 = QColor(am.get("text1") or "")

        if t1.isValid() and t1.lightnessF() > 0.55:     # Apple's own colour for text on it, when it is light
            tint = (tint[0], t1)                        # (a pale cover's is dark: unreadable on the darkened glow)

        self.tint_now = tint

        self.page_glow(p, y, tint[0], am.get("bg", ""))
        self.backlink(p, x, y0)

        motion = am.get("motion", "") if self.v.home_motion and not getattr(self.v, "calm", False) else ""
        by, tx, bottom = self.hero(p, x, y, w, art, kind.upper(), name, [], second=self.album_by(got, by_),
                                   caption=cap, caps=True, blurb=am.get("notes", ""),
                                   blurb_key=(got or arg).get("uri", "") or name, tint=tint, motion=motion)
        saved = {"kind": "album", "uri": (got or arg).get("uri", ""), "name": name, "sub": lead, "art": art,
                 "year": (got or {}).get("year", "")}
        item = dict(got or arg, kind="album", tracks=tracks)
        y = max(bottom, self.album_buttons(p, tx, by, x + w, item, saved)) + S(34)

        if got is None:
            return self.empty(p, x, y, w, "Its songs show here once it is out." if missing and self.cd_at else
                              "You're offline, and none of its songs is on this computer." if self.offline else
                              f"No album called {arg.get('name', '')} in the catalogue." if missing else "Loading…")

        y = self.table(p, x, y, w, rows, art=False, bare=True,
                       context=[t for t in tracks if not t.get("locked")]) + S(8)
        y = self.album_foot(p, x, y, w, got, am if exact else {}, day, tracks)
        # The short note stays under the title; Apple's whole one here, when it wrote more.
        whole = am.get("notes_long", "") if exact else ""

        if whole and SS.norm(whole) != SS.norm(am.get("notes", "")):
            y = self.about(p, x, y, w, "About", whole, "Apple Music", "about|" + (saved["uri"] or name))

        return self.album_near(p, x, y, w, got, arg.get("uri"))

    def album_found(self, arg: dict, by: str, away: bool) -> tuple[dict, bool]:
        """The album by its name and artist in the catalogue in use, asked for once found, and whether there
        is none: a song from the play log has no album uri, and Spotify's is not read while it is away."""
        name, uri = arg.get("name", ""), arg.get("uri", "")
        # Asked without its edition: Deezer matches every word, and calls Spotify's
        # "Oxymoron (Deluxe Version)" "Oxymoron (Deluxe)".
        plain = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", name).strip() or name
        # A song's first credit need not be the album's ("Bebe" is Bebe Rexha's, the song David
        # Guetta's first): each credited artist in turn, then the name alone, until one lists it.
        whos = list(dict.fromkeys([by] + list(arg.get("bys") or []))) + [""]
        sr, same = None, []

        for who in whos:
            q = f"{plain} {who}".strip()
            sr = self.cat.found(q) if q else None

            if sr is None:
                if q:
                    self.cat.lookup(q, first=True)  # the page is waiting: before the home page's asks

                break

            same = [a for a in sr.get("albums") or [] if SS.norm(a.get("name", "")) == SS.norm(name)
                    and (who or not by or any(SS.norm(w) in SS.norm(a.get("sub", "")) for w in whos if w))]

            if same:
                by = who or by

                break

        q = plain
        a0 = max(same, key=lambda a: (bool(by) and SS.norm(by) in SS.norm(a.get("sub", "")),
                                      edition_words(a.get("name", "")) == edition_words(name),
                                      len(edition_words(a.get("name", "")) & edition_words(name))), default=None)

        if a0:
            self.arg = arg = dict(arg, uri=a0["uri"], art=arg.get("art") or a0.get("art", ""))

            self.src(a0["uri"]).album(a0["uri"])

        missing = sr is not None and a0 is None or not q

        if missing and away and not self.offline:            # Deezer lists no pre-releases: Spotify's public page for it
            self.dz.album(uri)

            missing = self.dz.failed("album:" + uri)

        return arg, missing

    def album_by(self, got: dict | None, by: str) -> list:
        """Its artists as links, with commas between."""
        bits = []
        arts = (got or {}).get("artists") or ([{"name": by, "uri": ""}] if by else [])

        for i, a in enumerate(arts):
            if i:
                bits.append(" & " if i == len(arts) - 1 else ", ")

            bits.append(dict(a, kind="artist"))

        return bits

    def album_caption(self, got: dict, am: dict, genre: str, wbw: int, out_at: float) -> tuple[str, str, list]:
        """What it is, the day it came out, and the line under its artists: genre, year, how many songs
        are word-by-word here. `am`: what Apple says of this very edition."""
        kind = {"single": "Single", "ep": "EP", "compilation": "Compilation"}.get(got.get("type") or "", "Album")
        year = str(am.get("date", "")[:4] or got.get("year", "") or "")
        genre = genre or got.get("genre", "")
        # The day it came out (the footer's too) shows while the pointer is on the year; the genre
        # opens its page, the songs, albums and artists in it (page_genre).
        day = str(am.get("date") or got.get("date") or "")
        said = day_words(day) if day[:4] == year else ""
        cap = dotted([{"kind": "genre", "name": genre, "uri": "genre:" + SS.genre_key(genre)} if genre else kind,
                      {"tip": f"Released {said}", "name": year} if said else year]
                     + ([f"{wbw} word-by-word here"] if wbw else []))

        if self.cd_at:
            cap = dotted([kind, f"Releases on {release_day(out_at)}"])

        return kind, day, cap

    def album_buttons(self, p, x, y, right: float, item: dict, saved: dict) -> float:
        """Its buttons, or the countdown to one not out yet; returns the y under them."""
        S = self.S

        if self.cd_at:
            b = self.countdown(p, x, y, right - x, self.cd_at)
            y = b.center().y() - S(20)
        else:
            b = self.button(p, x, y, "Play", "play_item", item, icon="play", style="primary")
            b = self.button(p, b.right() + S(8), y, "Shuffle", "shuffle_item", item, icon="shuffle")
            b = self.button(p, b.right() + S(8), y, "Add to queue", "queue_item", item, icon="queue")

        on = self.follows(saved)
        b = self.button(p, b.right() + S(8), y, "Saved" if on else "Save", "act", ("follow", saved),
                        icon="check" if on else "plus")

        if item["tracks"] and not self.cd_at:
            b = self.dl_button(p, b.right() + S(8), y, dict(saved, tracks=item["tracks"]), right)

        return b.bottom()

    def album_foot(self, p, x, y, w, got: dict, am: dict, day: str, tracks: list) -> float:
        """Apple's footer: the day it came out, how long it is, whose it is."""
        S = self.S
        when = day_words(day) if len(day) == 10 else ""
        n_min = int(round(sum(t.get("ms", 0) for t in tracks) / 60000))
        songs = f"{len(tracks)} song{'s' if len(tracks) != 1 else ''}, {n_min} minute{'s' if n_min != 1 else ''}"
        rights = am.get("copyright", "")

        if not rights and got.get("label"):
            rights = f"℗ {got.get('year', '')} {got['label']}".replace("℗  ", "℗ ")

        fy = y

        for ln in (when if not self.cd_at else "", songs if tracks else "", rights):
            if ln:
                fy += self.wrap(p, x + S(12), fy, min(w - S(24), S(620)), ln, 13.5, W_.Medium, self.a(0.5), rows=2,
                                lh=1.4)

        return fy + S(34)

    def album_near(self, p, x, y, w, got: dict, uri: str) -> float:
        """More by its artist, and albums of artists like them."""
        lead = (got.get("artists") or [{}])[0]

        if lead.get("uri"):
            ag = self.src(lead["uri"]).get("artist:" + lead["uri"])

            if ag is None:
                self.src(lead["uri"]).artist(lead["uri"])

            ag = self.own_page(lead["uri"], ag)
            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
            more = [dict(a, sub=self.album_when(a)) for a in (ag or {}).get("albums", [])
                    if a.get("uri") != uri and a.get("type") != "single"][:cols]

            if more:
                y = self.head(p, x, y, w, f"More by {lead.get('name', '')}", go=("link", dict(lead, kind="artist")))
                y = self.tiles(p, x, y, w, more, cols, max_rows=1)

            like = self.also_like((ag or {}).get("related") or [], cols)

            if like:
                y = self.head(p, x, y, w, "You might also like")
                y = self.tiles(p, x, y, w, like, cols, max_rows=1)

        return y

    def _album_rows(self, got: dict, uri: str, am: dict, yt: dict) -> tuple[list, list, int]:
        """(an album's songs, its table's rows, how many are word-by-word here). `am`, `yt`: Apple
        Music's and YouTube Music's records of it, {} without."""
        tracks = [dict(t, kind="track", _ctx=uri) for t in got.get("tracks") or []]
        wbw = sum(1 for t in tracks if self.kind_of(t) == "w")
        # An album of more than one disc says "Disc 2" above that disc's first song, its numbers
        # starting again, as Apple Music shows a set.
        discs = {int(t.get("disc") or 0) for t in tracks} - {0}
        songs = am.get("songs") or []
        by_name = {SS.norm(a["name"]): a for a in songs}
        by_pos = {(a["disc"] or 1, a["no"]): a for a in songs} if am.get("exact", True) else {}
        leads = [a["name"] for a in got.get("artists") or []]
        heard_as = {}

        for a in yt.get("songs") or []:
            heard_as.setdefault(SS.norm(a["name"]), a)      # a long edition's live cuts come after the album's

        rows, seen = [], set()

        for i, t in enumerate(tracks):
            d = int(t.get("disc") or 0)

            if len(discs) > 1 and d and d not in seen:
                seen.add(d)
                rows.append({"head": f"Disc {d}"})

            t["_n"] = int(t.get("no") or 0) or i + 1
            t["_on"] = t.get("uri") == f"spotify:track:{self.v.clock.tid}"
            apple = by_name.get(SS.norm(t.get("name", ""))) or by_pos.get((d or 1, int(t.get("no") or 0)))
            heard = heard_as.get(SS.norm(t.get("name", "")))
            t["_title"], made, feat = self.track_credits(t, leads, [apple, heard])
            t["feat"] = " · ".join(([f"with {join_names(made)}"] if made else [])
                                   + ([f"feat. {join_names(feat)}"] if feat else []))
            t["_plays"] = f"{heard['plays_text']} plays" if heard and heard.get("plays_text") else ""

            if t.get("locked") and self.cd_at:
                t["_out"] = out_on(self.cd_at)

            rows.append(t)

        return tracks, rows, wbw

    @staticmethod
    def track_credits(t: dict, leads: list, others: list) -> tuple[str, list, list]:
        """(its title without a feat. clause, those it was made with, those featured). A title's
        "(feat. X)" makes X featured; another artist on the credit line ("Post Malone & Swae Lee",
        the catalogue's artists or `others`' lines: Apple's, YouTube Music's) made it with them.
        Deezer's album list names only the album's artist, so the others fill in."""

        def split(text: str) -> list[str]:        # a lead keeps its own "&" ("Simon & Garfunkel")
            for n in sorted(leads, key=len, reverse=True):
                text = re.sub(re.escape(n), ",", text, flags=re.I) if n else text

            return [n.strip() for n in CREDIT.split(text) if n.strip()]

        name = t.get("name", "")
        feat, made = [], []
        others = [o for o in others if o]

        for title in [name] + [o.get("name", "") for o in others]:
            for m in FEAT_IN_TITLE.finditer(title):
                into = made if m.group(0)[1:].lstrip().lower().startswith("with") else feat

                into += split(m.group(1))

        name = FEAT_IN_TITLE.sub("", name).strip() or name
        line = [a.get("name", "") for a in t.get("artists") or []] + [n for o in others
                                                                      for n in split(o.get("artist", ""))]
        seen = {SS.norm(n) for n in leads}
        out_made, out_feat = [], []

        for n in feat:
            if n and SS.norm(n) not in seen:
                seen.add(SS.norm(n))
                out_feat.append(n)

        for n in made + line:
            if n and SS.norm(n) not in seen:
                seen.add(SS.norm(n))
                out_made.append(n)

        return name, out_made, out_feat

    def yt_album_of(self, name: str, artist: str) -> dict | None:
        """YouTube Music's list of this album (SS.yt_album): each song's worldwide plays and
        credit line; kept like a song's credits. None while asked or when it has none."""
        if not name:
            return None

        key = "ytalb1|" + SS.norm(name) + "|" + SS.norm(artist)
        wk = "yt|" + key

        if wk not in self.words:
            self._ask(wk, key, lambda: SS.yt_album(name, artist))

        return (self.words.get(wk) or {}).get("got")

    def apple_album_of(self, name: str, artist: str, upc: str = "") -> dict | None:
        """Apple Music's record of this album (apple_album.find): its colour, note, genre, day,
        copyright and moving cover; kept like a song's credits. None while asked or when it has none."""
        if not name:
            return None

        from music import apple_album as AA

        key = "applealb3|" + (upc or (AA._key(name) + "|" + SS.norm(artist)))
        wk = "apple|" + key

        if wk not in self.words:
            self._ask(wk, key, lambda: AA.find(name, artist, upc))

        return (self.words.get(wk) or {}).get("got")

    def apple_whole(self, name: str, artist: str) -> tuple[dict | None, bool]:
        """(the album as Apple Music lists it, whether that has none either) for one the catalogue in use
        has not got: many compilations (apple_album.whole)."""
        from music import apple_album as AA

        key = "applewhole1|" + AA._key(name) + "|" + SS.norm(artist)
        wk = "apple|" + key

        if name and wk not in self.words:
            self._ask(wk, key, lambda: AA.whole(name, artist))

        ans = self.words.get(wk)

        return (ans or {}).get("got"), ans is not None or not name

    def also_like(self, related: list, n: int) -> list[dict]:
        """An album each from the artists near this one, those whose pages have been read
        (asked here, so they come in as the page is looked at)."""
        out = []

        for rel in related[:n + 2]:
            uri = rel.get("uri", "")

            if not uri:
                continue

            rg = self.src(uri).get("artist:" + uri)

            if rg is None:
                self.src(uri).artist(uri, first=False)
                continue

            albs = [a for a in rg.get("albums") or [] if a.get("type") not in ("single", "compilation")]

            if albs:
                a = albs[0]

                out.append(dict(a, kind="album", sub=rel.get("name", ""), by=rel.get("name", "")))

            if len(out) >= n:
                break

        return out

    def genre_data(self, name: str) -> tuple[dict | None, str]:
        """(a genre page's songs, albums and artists (SS.genre_page), or None while asked; what went
        wrong). Kept for the session; a failure is asked again after GENRE_RETRY."""
        wk = "genre|" + SS.genre_key(name)
        w = self.words.get(wk)

        if w is not None and w.get("error") and time.monotonic() - w.get("at", 0.0) > GENRE_RETRY:
            del self.words[wk]

        if wk not in self.words and name:
            if self.offline:
                return None, "You're offline: a genre's songs are found online."

            self.words[wk] = None

            def run():
                try:
                    self.words_ready.emit(wk, {"got": SS.genre_page(name)})
                except Exception as e:                      # noqa: BLE001
                    self.words_ready.emit(wk, {"got": None, "error": str(e)[:120], "at": time.monotonic()})

            threading.Thread(target=run, daemon=True, name="genre").start()

        w = self.words.get(wk)

        if w is None:
            return None, ""

        return w.get("got"), f"Deezer could not be reached for {name}." if w.get("error") else ""

    def page_genre(self, p, x, y, w, L) -> float:
        """A genre's page, opened from an album's genre ("Hard Rock"): the songs Deezer's playlists
        for it agree on, the albums they come from and the artists with the most songs in it."""
        S = self.S
        arg = self.arg or {}
        y0, y = y, y + S(58)                # its back button: after the glow
        name = arg.get("name", "")
        key = SS.genre_key(name)
        got, err = self.genre_data(name)
        tracks = (got or {}).get("tracks") or []
        albums = (got or {}).get("albums") or []
        artists = (got or {}).get("artists") or []
        covers = albums or tracks
        art = covers[0].get("art", "") if covers else ""
        tint = self.art_tint(art) if art else self.accent()
        self.tint_now = tint

        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)

        lead = artists[:3]
        second: list = ["Featuring "] if lead else []

        for i, a in enumerate(lead):
            if i:
                second.append(" & " if i == len(lead) - 1 else ", ")

            second.append(dict(a, kind="artist"))

        counts = [f"{len(xs)} {word}{'s' if len(xs) != 1 else ''}" if xs else ""
                  for xs, word in ((tracks, "song"), (albums, "album"), (artists, "artist"))]
        by, tx, bottom = self.hero(p, x, y, w, art, "GENRE", name, [], second=second,
                                   mosaic=covers[:4] if len(covers) >= 4 else None,
                                   caption=" · ".join(["Genre"] + [c for c in counts if c]), tint=tint)
        b = QRectF(tx, by, 0, 0)

        if tracks:
            item = {"kind": "genre", "uri": "genre:" + key, "name": name, "art": art, "tracks": tracks}
            b = self.button(p, tx, by, "Play", "play_item", item, icon="play", style="primary")
            b = self.button(p, b.right() + S(8), by, "Shuffle", "shuffle_item", item, icon="shuffle")
            b = self.button(p, b.right() + S(8), by, "Add to queue", "queue_item", item, icon="queue")

        y = max(bottom, b.bottom()) + S(34)

        if got is None:
            return self.empty(p, x, y, w, err or self.offline and self.off_say(f"{name} songs load") or f"Finding {name} songs…")

        if not tracks:
            return self.empty(p, x, y, w, f"Deezer has no {name} playlists to take songs from.")

        # Its songs: the first few, all with Show all (the same toggle as an album note's MORE).
        every = ("genre_all|" + key) in self.blurb_open
        y = self.head(p, x, y, w, "Top songs")
        rows = self.made("genre songs", (tracks, every), lambda: self._numbered(
            [dict(t, _x=[t.get("album", "")]) for t in tracks[:None if every else GENRE_TOP]]))
        y = self.table(p, x, y, w, rows, extra=["ALBUM"], context=tracks) + S(12)

        if len(tracks) > GENRE_TOP:
            b = self.button(p, x, y, "Show fewer" if every else f"Show all {len(tracks)}", "act",
                            ("blurb", "genre_all|" + key), h=34, px=14)
            y = b.bottom() + S(12)

        y += S(18)

        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

        if albums:
            y = self.head(p, x, y, w, "Albums")
            y = self.rail(p, x, y, w, albums, cols, f"genre|{key}|albums") + S(10)

        if artists:
            shown = self.made("genre artists", (artists, *self.heard_key()), lambda: self._marked(artists, "Artist"))
            y = self.head(p, x, y, w, "Artists", "Ones you already play are marked")
            y = self.rail(p, x, y, w, shown, cols, f"genre|{key}|artists", round_=True)

        return y

    def released(self, uri: str) -> None:
        """Past its release moment: ask the album again, once, for its playable tracks."""
        if uri and uri not in self._out_asked:
            self._out_asked.add(uri)

            src = self.src(uri) if self.online or not uri.startswith("spotify:") else self.dz

            src.drop("album:" + uri)
            src.album(uri)

    def page_playlist(self, p, x, y, w, L) -> float:
        S = self.S
        arg = self.arg or {}
        y0, y = y, y + self.S(58)           # its back button: after the glow
        uri = arg.get("uri", "")
        held = self.pl_data(uri)
        got = held if held is not None else (arg if arg.get("tracks") else None)   # a pasted link's
        local, smart = uri.startswith("mild:playlist:"), uri.startswith("mild:smart:")
        mine = bool((got or {}).get("mine"))
        editable = local or (mine and self.online)
        here = self.filters.get("playlist", HERE[0]) == HERE[1] and not self.pl_edit

        songs = (got or {}).get("tracks")
        # (dragging rows moves them in the playlist's own order)
        order = "" if self.pl_edit else self.sorts.get("playlist", "")
        tracks, rows, wbw = self.made(
            "playlist songs", (songs, len(songs or ()), uri, order, self.all_here() if here else None,
                               self.player.current if self.player.active else None, *self.kinds_key()),
            lambda: self._playlist_rows(songs or [], "" if local else uri, here, bool(order)))
        owner = (got or {}).get("owner", "")
        n = len(tracks) if here else (got or {}).get("total") or len(tracks)
        sub = [f"{n} song{'s' if n != 1 else ''}" + (" on this computer" if here else ""),
               (got or {}).get("sub", "") if (got or {}).get("mix") or smart else
               "in Mild Lyrics" if local else "made by you" if mine else (f"by {owner}" if owner else "")]

        if wbw:
            sub.append(f"{wbw} with word-by-word lyrics here")

        if not local and not self.online and held is not None and self.src(uri) is self.spot and not uri.startswith("mild:"):
            sub.append("as Spotify last showed it")

        mosaic = tracks[:4] if (local or smart) and len(tracks) >= 4 else None
        art = arg.get("art") if uri.startswith("mild:mix:") and arg.get("art") else (got or arg).get("art", "")
        kicker = "MADE FROM YOUR LISTENING" if uri.startswith("mild:mix:") else \
            "SMART PLAYLIST" if smart else "PLAYLIST"
        who_ = sub[1] or ("Made from your listening" if uri.startswith("mild:mix:") else "Playlist")
        tint = self.art_tint(art) if not mosaic else self.accent()
        self.tint_now = tint

        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)

        by, tx, bottom = self.hero(p, x, y, w, art, kicker, (got or arg).get("name", ""), [], mosaic=mosaic,
                                   second=[who_[:1].upper() + who_[1:]],
                                   caption=" · ".join(s_ for s_ in [kicker.capitalize() if not uri.startswith("mild:mix:") else ""]
                                                      + [sub[0]] + sub[2:] if s_), tint=tint)
        item = dict(got or arg, kind="playlist", tracks=tracks)
        b = self.button(p, tx, by, "Play", "play_item", item, icon="play", style="primary")
        b = self.button(p, b.right() + S(8), by, "Shuffle", "shuffle_item", item, icon="shuffle")

        if (got or {}).get("tracks") and not self.pl_edit:
            b = self.dl_button(p, b.right() + S(8), by, dict(item, tracks=(got or {})["tracks"]), x + w)

        if editable:
            b = self.button(p, b.right() + S(8), by, "Done" if self.pl_edit else "Edit", "act", "pl_edit", icon="pen",
                            style="primary" if self.pl_edit else "soft")

        if smart and got is not None:
            b = self.button(p, b.right() + S(8), by, "Edit rules", "act", "smart_edit", icon="pen")
            b = self.button(p, b.right() + S(8), by, "Delete", "act", "smart_delete", icon="trash")

        if local and self.pl_edit:
            b = self.button(p, b.right() + S(8), by, "Rename", "act", "pl_rename")

        chips = S(20) + sum(self.fm(15, W_.DemiBold).horizontalAdvance(o) + S(28) for o in HERE)

        if local and got is not None:           # its icon alone where the word does not fit; never in the filter's place
            bx = b.right() + S(8)
            end = x + w - (chips if not self.pl_edit and b.right() + chips < x + w else 0)
            word = "Delete" if bx + self.fm(16, W_.Bold).horizontalAdvance("Delete") + S(58) <= end else ""

            if word or self.pl_edit or bx + S(40) <= end:
                b = self.button(p, bx, by, word, "act", "pl_delete", icon="trash")

        if got is not None and not self.pl_edit and b.right() + chips < x + w:
            self.filters_bar(p, x, by, w, "playlist", HERE)

        y = max(bottom, by + S(40)) + S(30)

        if got is None:
            return self.empty(p, x, y, w, "Putting it together from what you play…" if uri.startswith("mild:mix:")
                              else "You're offline: this playlist opens once you're back online." if self.offline
                              else "Loading…" if self.online or uri.startswith(("deezer:", "youtube:")) else
                              "This playlist opens when Spotify is connected.")

        if not tracks:
            return self.empty(p, x, y, w, "None of its songs is on this computer." if here else
                              "No song fits its rules now. It fills itself as you play and like songs." if smart else
                              "Nothing in it yet. Right-click any song ▸ Add to playlist, or drag "
                              "songs onto it in the sidebar.")

        if self.pl_edit:
            self.text(p, QRectF(x, y - S(18), w, S(18)), "Drag a song to move it, or remove it with ×."
                      + ("" if local else " Changes go straight to Spotify."), 13, W_.Medium, self.a(0.55))
            y += S(10)

        y = self.table(p, x, y, w, rows, extra=["ALBUM"] if self.bp == "L" else [],
                       sort="" if self.pl_edit else "playlist")

        if self.pl_edit:
            for t, rr in self.row_rects:
                xr = QRectF(rr.right() - S(36), rr.center().y() - S(14), S(28), S(28))

                self.rr(p, xr, S(14), QColor(16, 16, 21, 220))
                self.icon(p, "x", xr.adjusted(S(8), S(8), -S(8), -S(8)))
                self.hit("pl_rm", t, xr)
                if local and t.get("_pi") is not None:
                    self.drops.append(({"to": "row", "i": t["_pi"]}, QRectF(rr)))

        return y

    def _playlist_rows(self, songs: list[dict], ctx: str, here: bool, by_header: bool) -> tuple[list, list, int]:
        """(a playlist's songs, the same as its headers sort them, how many are word-by-word here)."""
        tracks = [dict(t, kind=t.get("kind") or "track", _ctx=ctx) for t in songs]

        if here:                                # its songs that are files here, played as those files
            tracks = [dict(t, _track=h) for t in tracks if (h := self.here_track(t)) is not None]

        for i, t in enumerate(tracks):
            t["_n"] = i + 1
            t["_on"] = self.is_playing(t)

        return (tracks, self.by_sort("playlist", tracks) if by_header else tracks,
                sum(1 for t in tracks if self.kind_of(t) == "w"))

    def by_name(self, kind: str) -> None:
        """A Spotify artist while Spotify is away: page_artist finds the catalogue's own by name.
        (Albums are found in page_album, which also asks for the one it finds.)"""
        arg = self.arg or {}
        uri = arg.get("uri", "")

        if uri and (self.online or not uri.startswith("spotify:") or self.spot.get(f"{kind}:{uri}") is not None):
            return

        self.arg = dict(arg, uri="")
