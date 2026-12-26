"""A song's page."""

from __future__ import annotations

import time
from typing import NamedTuple

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor

import stream_source as SS
from music import releases as RL
from .common import credit_names, day_words, dotted, FEAT_IN_TITLE, W_, words_key


class Shown(NamedTuple):
    """What the lyrics box of a song's page shows."""

    lines: list                 # [] while there are none
    source: str                 # as it is named
    tid: str
    kind: str                   # "w", "l", "r" or ""
    people: tuple               # who timed them (Parts.people_bits)
    spicy: bool                 # Spicy Lyrics' terms: shown, never copied out
    other: tuple | None         # (key, name) of the source compared with the song's own
    asking: bool                # that one has not answered yet


class Song:
    """A song's page."""

    def page_song(self, p, x, y, w, L) -> float:
        S, v = self.S, self.v
        arg = self.arg or {}
        y0, y = y, y + self.S(58)           # its back button: after the glow
        cur = self.is_current(arg)
        second, artists = self.song_by(arg)

        rels = self.releases_of(arg)
        arg = self.off_set(arg, rels)
        single = (rels or {}).get("single")
        lead = artists[0]["name"] if artists else ""
        bys = [a.get("name", "") for a in artists[1:]]
        home = self.song_home(rels, arg, lead, bys)
        cap = self.song_caption(rels, single, arg, home, cur)
        art = self.song_cover(single, arg, cur)
        tint = self.art_tint(art)
        self.tint_now = tint

        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)

        by, tx, bottom = self.hero(p, x, y, w, art, "SONG", arg.get("name", ""), [], second=second, caption=cap,
                                   tint=tint, spare=v.cover_now() if cur else None)

        self.song_buttons(p, tx, by, arg)

        y = max(bottom, by + S(40)) + S(36)
        shown = self.song_words(arg, cur)
        self._song_shown, self._song_spicy = shown.lines, shown.spicy
        y = self.song_box(p, x, y, w, arg, cur, shown, tint) + S(30)

        if v.home_credits:
            y = self.song_credits(p, x, y, w, arg, cur)

        y = self.songs_near(p, x, y, w, arg)
        on = self.appears_on(arg, rels, lead, bys)

        if on:
            p.fillRect(QRectF(x, y, w, 1), self.a(0.10))

            y = self.head(p, x, y + S(22), w, "Appears on")
            y = self.tiles(p, x, y, w, on, {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp])

        return y

    def off_set(self, arg: dict, rels: dict | None) -> dict:
        """The page's song, taken off a various-artists set its row still names: onto the album its kept card
        has, else onto its own first release (RL.past_set), which its card, plays and queue rows then get too."""
        got = self.resolver.off_set(arg)

        if got:
            got["album_uri"] = ""
        elif not arg.get("path") and (own := RL.past_set(rels, arg.get("name", ""), arg.get("album") or "")):
            got = {"album": own["name"], "album_uri": own.get("uri", ""), "art": own.get("art") or arg.get("art", "")}

            self.resolver.refuse(arg, own)
            got.update(self.resolver.off_set(arg))          # its card's own album, where that had one: as the player shows

        if not got:
            return arg

        self.arg = dict(arg, **got)

        return self.arg

    def song_by(self, arg: dict) -> tuple[list, list[dict]]:
        """Its artists, and the line under its title: their links with commas between.
        (that line, the artists)."""
        second = []
        artists = arg.get("artists") or [{"name": n.strip(), "uri": ""}
                                           for n in (arg.get("sub") or "").split(",") if n.strip()]
        # Those the title already names ("Feels (feat. Pharrell Williams, Katy Perry & Big Sean)") are
        # not said again under it: Apple Music's line is then the lead artist alone.
        named = {SS.norm(n) for m in FEAT_IN_TITLE.finditer(arg.get("name", "")) for n in credit_names(m.group(1))}
        said = [a for i, a in enumerate(artists) if not i or SS.norm(a.get("name", "")) not in named]

        for i, a in enumerate(said):
            if i:
                second.append(" & " if i == len(said) - 1 else ", ")

            second.append({"kind": "artist", "uri": a.get("uri", ""), "name": a.get("name", "")})

        return second, artists

    def song_home(self, rels: dict | None, arg: dict, lead: str, bys: list) -> dict | None:
        """The album the song links to, None for one only ever out as a single."""
        # The album it is on stays the link; a song whose own release is its single links the
        # album or EP it was later put on (From the Start, on Good Kid 4).
        home = None
        # A title track (Popular Monster on Popular Monster) is named as its single is: it is on an
        # album when the releases found have one by that name (its page, not the single's the
        # catalogue may have named).
        same = next((a for a in (rels or {}).get("albums") or []
                     if arg.get("album") and RL.key(a.get("name", "")) == RL.key(arg["album"])), None)

        if arg.get("album") and not self.is_single(arg):
            home = {"kind": "album", "uri": arg.get("album_uri", ""), "name": arg["album"], "sub": lead,
                    "art": arg.get("art", ""), "bys": bys}
        elif (rels or {}).get("albums"):
            a = same or rels["albums"][0]
            home = {"kind": "album", "uri": a.get("uri", ""), "name": a["name"], "sub": lead, "art": a.get("art", ""),
                    "bys": bys}

        return home

    def song_caption(self, rels: dict | None, single: dict | None, arg: dict, home: dict | None, cur: bool) -> list:
        """The line under the artists: its album or "Single", its genre, its day, its length and plays."""
        # "Single" waits for the releases while it rests only on the names matching (a title track)
        sure = rels is not None or bool(single) or not SS.norm(arg.get("album") or "") == SS.norm(
            arg.get("name") or arg.get("title") or "")
        cap: list = [home] if home else (["Single"] if (arg.get("album") or single) and sure else [])
        # A single has no album page to tell its genre and day, so its own line does: "Single ·
        # Rock · 20 November 2019"; the genre opens its page as an album's does.
        genre = (rels or {}).get("genre", "") if not home else ""

        if genre and cap:
            cap = cap + [{"kind": "genre", "name": genre, "uri": "genre:" + SS.genre_key(genre)}]

        # The year the song came out, its day while the pointer is on it: its own, which can be its
        # single's, before the album's (From the Start, 11 May 2023, on Bewitched in July).
        day = self.song_day(arg, rels)
        said = day_words(day)

        if day[:4] and not home and said:
            cap = dotted(cap + [said])
        elif day[:4]:
            early = bool(home) and bool(single) and single.get("date") == day
            cap = dotted(cap + [{"tip": f"Released {said}" + (" as a single" if early else ""), "name": day[:4]}
                                if said else day[:4]])
        else:
            cap = dotted(cap)

        pl = self.log.plays_of(arg.get("name", ""), (arg.get("sub") or "").split(",")[0],
                               line=arg.get("sub") or "")     # the feat. version is another song
        extra = [b for b in (self.fmt(arg.get("ms", 0)),
                             (f"played {pl} time{'s' if pl != 1 else ''}" if pl else ""),
                             self.quality_said(arg, cur)) if b]

        if extra:
            cap.append((" · " if cap else "") + " · ".join(extra))

        return cap

    def song_cover(self, single: dict | None, arg: dict, cur: bool) -> str:
        """The single's cover over the album's; one that cannot be had gives way to the next."""
        S, v = self.S, self.v

        # The single's cover over the album's; one that cannot be had gives way to the next.
        cover_px = S({"L": 270, "M": 220, "S": 160, "XS": 110}[self.bp]) * v.devicePixelRatioF()
        arts = [a for a in ((single or {}).get("art"), arg.get("art"), (v.clock.meta or {}).get("art") if cur else "")
                if a]
        art = next((a for a in arts if not v.art_cache.missing(a, cover_px)), arts[0] if arts else "")

        return art

    def song_buttons(self, p, x: float, y: float, arg: dict) -> None:
        """Play in words, and the rest behind round buttons."""
        S = self.S

        # Apple Music's row: Play in words, the rest behind round buttons (six labelled ones in a
        # row read as a toolbar, and wrapped on a narrow window). Radio, queue, Download, the editor and
        # playlists are in the ⋯ menu, the one a right-click opens; the lyrics are the top bar's.
        b = self.button(p, x, y, "Play", "play_item", arg, icon="play", style="primary")

        if self.likeable(dict(arg, kind=arg.get("kind") or "track")):
            on = self.is_liked(arg)
            b = self.button(p, b.right() + S(10), y, "", "heart", arg, icon="heartF" if on else "heart")

        self._more_at = self.button(p, b.right() + S(10), y, "", "more", arg, icon="more")

    def song_words(self, arg: dict, cur: bool) -> Shown:
        """What the lyrics box shows."""
        import lyric_sources as LS

        lines, src, tid = self.song_lines(arg, cur)
        kind = self.kind_of(arg)
        skey = words_key(arg)
        doc = (self.words.get(skey) or {}).get("doc")

        if doc and not kind and not cur:    # unknown to the index: the lyrics this page fetched say
            try:
                kind = {"syllable": "w", "line": "l"}.get(LS.quality(doc), "")
            except Exception:                                # noqa: BLE001
                pass

        other = self.src_show.get(skey) if tid else None
        asking = False
        spicy = LS.spicy_made(self.v.body if cur else doc)
        people = self.sync_people(self.v.body if cur else doc)

        if other:
            k = f"src|{tid}|{other[0]}"

            if k not in self.words:
                self.fetch_source(arg, tid, other[0], cur)

            got = self.words.get(k)
            asking = got is None
            spicy = bool((got or {}).get("spicy"))
            people = (got or {}).get("people") or ([], [])
            lines = [ln for ln in (got or {}).get("lines") or [] if (ln.get("text") or "").strip()]
            src = other[1]                    # "Showing" in Sources says it is a comparison
            kind = {"syllable": "w", "line": "l"}.get((got or {}).get("kind", ""), "")

        return Shown(lines, src, tid, kind or "", people, spicy, other or None, asking)

    def song_box(self, p, x, y, w, arg: dict, cur: bool, shown: Shown, tint) -> float:
        """Its lyrics, and the sources they can come from, each scrolling on its own: beside each
        other, as Apple Music has them, or under each other on a narrow window."""
        S, lines, skey = self.S, shown.lines, words_key(arg)
        said = {"w": "word-by-word", "l": "line timing", "r": "romanised"}.get(shown.kind, "")
        note = " · ".join(b for b in (shown.source, said) if b)
        two = self.bp in ("L", "M")

        p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
        y += S(22)

        lw = w * 0.56 if two else w
        rx, rw = (x + lw + S(40), w - lw - S(40)) if two else (x, w)
        heights = [self.on_px(S(26) if ln.get("background") else S(38)) for ln in lines]
        lyr_h = sum(heights)
        srows = self.kept_src_rows(shown.tid if not cur else None)
        src_h = sum(self.src_tall(r) for r in srows) if srows else S(56)
        cap = S(300 if two else 260)
        hw = self.text(p, QRectF(x, y, lw, S(28)), "Lyrics", 19, W_.Black, self.a(0.62))
        made = self.people_bits(shown.people) if lines else []

        if note or made:                    # who timed it after the source, as the lyrics view credits it
            bits = ([note, " · "] if note and made else [note] if note else []) + made

            self.link_line(p, x + hw + S(12), y + S(2), lw - hw - S(150), bits, 13, W_.Medium,
                           self.a(0.45), self.a(0.85), h=26, underline=False)

        if lines:
            self.button(p, x + lw, y - S(2), "Copy lyrics", "act", ("copy_all", lines), icon="list", h=30, px=13.5,
                        right=True)

        tall = (min(cap, max(lyr_h, src_h, S(120))) if two else min(cap, max(lyr_h, S(60)))) if lines else S(60)
        lbox = QRectF(x - S(10), y + S(42), lw + S(10), tall)

        if lines:
            self.lyrics_box(p, lbox, lines, heights, skey, cur, tint[1] if cur else self.accent()[1])
        else:
            if shown.other:
                say = f"Asking {shown.other[1]}…" if shown.asking else self.none_of(shown.other[1])
            else:
                fetching = not cur and skey in self.words and self.words.get(skey) is None
                say = "Looking for its lyrics…" if fetching else self.no_words()

            self.wrap(p, x, lbox.y(), lw, say, 15, W_.Medium, self.a(0.55))

        if two:
            sy = y
            sh = tall if lines else min(cap, max(src_h, S(120)))
        else:
            sy = lbox.bottom() + S(30)
            sh = min(cap, src_h)

        return max(lbox.bottom(), self.sources_box(p, rx, sy, rw, sh, srows, src_h, skey, cur, shown))

    def lyrics_box(self, p, box: QRectF, lines: list, heights: list, skey: str, cur: bool, light: QColor) -> None:
        """The song's lines, faded at the box's ends so that it reads as a window onto the rest."""
        S = self.S

        mid = self.sung_line(lines) if cur else -1
        most, off = self.follow_sung(skey, mid, heights, box)

        p.save()
        p.setClipRect(box, Qt.ClipOperation.IntersectClip)

        was, self._hit_clip = self._hit_clip, box.intersected(self.content)
        yy = self.on_px(box.y() - off)      # on whole pixels, rows and all: each line's text snaps to them on its own

        for i, ln in enumerate(lines):
            rh = heights[i]
            r = QRectF(box.x(), yy, box.width(), rh)

            if r.bottom() > box.top() and r.top() < box.bottom():
                t = ln.get("text", "")
                bg = bool(ln.get("background"))

                if self.hot("lyr_line", (i, t)):
                    self.rr(p, r, S(6), self.a(0.06))

                on = i == mid
                duet = bool(ln.get("opposite"))     # the second voice on the other side, as the lyrics view has it
                ind = S(18) if bg else 0
                ink = QColor(light if on else self.a(0.4 if bg else (0.45 if cur and i < mid else 0.8)))
                ft = (r.center().y() - box.top()) / S(48) + 0.15 if off > 0 else 1.0
                fb = (box.bottom() - r.center().y()) / S(48) + 0.15 if off < most else 1.0

                ink.setAlphaF(ink.alphaF() * max(0.15, min(1.0, ft, fb)))
                self.text(p, QRectF(r.x() + S(10) + (0 if duet else ind), r.y(), r.width() - S(20) - ind, rh), t,
                          14.5 if bg else (22 if on else 20), W_.Bold if bg else (W_.Black if on else W_.Bold),
                          ink, Qt.AlignmentFlag.AlignRight if duet else Qt.AlignmentFlag.AlignLeft)
                self.hit("lyr_line", (i, t), r)

            yy += rh

        self._hit_clip = was

        p.restore()

    def on_px(self, v: float) -> float:
        """`v` on the screen's own pixels."""
        dpr = self.v.devicePixelRatioF()

        return round(v * dpr) / dpr

    def sung_line(self, lines: list) -> int:
        """The playing song's line being sung, -1 for none. By time, not by text: a repeated chorus
        lit its first copy and dimmed all before it."""
        state = self.mini_state()
        mid = -1

        if state:
            for i, ln in enumerate(lines):
                if not ln.get("background") and ln.get("start") is not None and ln["start"] <= state[3]:
                    mid = i

        return mid

    def follow_sung(self, skey: str, mid: int, heights: list, box: QRectF) -> tuple[float, float]:
        """How far the box can be scrolled, and how far it is: along with the song, the line being sung
        a little above the middle, unless it was scrolled by hand just now."""
        S = self.S

        lkey = "lyr|" + skey
        most = max(0.0, sum(heights) - box.height())
        fresh = lkey not in self.scroll_off
        off = self.box_off(lkey, most)

        if mid >= 0 and time.monotonic() - self.scroll_at.get(lkey, 0.0) > 4.0:
            want = max(0.0, min(most, sum(heights[:mid]) + heights[mid] / 2 - box.height() * 0.4))

            if fresh or abs(want - off) > box.height() * 2.5:       # just opened, or a long seek: there at once
                self._boxes.pop(lkey, None)

                off = self.scroll_off[lkey] = want
            elif want != self.box_aim(lkey):
                self.box_to(lkey, want, self.BOX_FOLLOW)

        self.scrollers.append((lkey, box, most, "y"))
        return most, off

    def sources_box(self, p, x, y, w, h, rows: list, rows_h: float, skey: str, cur: bool, shown: Shown) -> float:
        """Where its lyrics can come from, `rows_h` high in all, in a box `h` high; returns its bottom."""
        S = self.S

        self.text(p, QRectF(x, y, w, S(28)), "Sources", 19, W_.Black, self.a(0.62))

        box = QRectF(x - S(16), y + S(42) - S(6), w + S(16), h + S(6))
        key = "src|" + skey
        most = max(0.0, rows_h - h)
        off = self.box_off(key, most)

        self.scrollers.append((key, box, most, "y"))
        self.song_sources(p, x, y + S(42) - S(28), w, shown.tid if not cur else None,
                          shown.other[0] if shown.other else None, shown.tid, bare=True, rows=rows, clip=box,
                          scroll=off)

        hint = self.src_hint(shown.tid, cur)

        if not hint:
            return box.bottom()

        self.text(p, QRectF(x, box.bottom() + S(8), w, S(20)), hint, 12.5, W_.Medium, self.a(0.4))
        return box.bottom() + S(28)

    def songs_near(self, p, x, y, w, arg: dict) -> float:
        """A song each from the artists near this one's, once their pages are read."""
        a0 = (arg.get("artists") or [{}])[0]

        if a0.get("uri"):
            ag = self.src(a0["uri"]).get("artist:" + a0["uri"])

            if ag is None and not (a0["uri"].startswith("spotify:") and not self.online):
                self.src(a0["uri"]).artist(a0["uri"], first=False)     # read before its link is clicked

            sim = []

            for rel in (ag or {}).get("related", [])[:6]:
                rg = self.src(rel["uri"]).get("artist:" + rel["uri"])

                if rg is None:
                    self.src(rel["uri"]).artist(rel["uri"], first=False)    # not ahead of a page clicked to
                    continue

                if rg.get("tracks"):
                    sim.append(dict(rg["tracks"][0], kind="track", why=f"Near {a0.get('name', '')}"))

            if sim:
                y = self.head(p, x, y, w, f"If you like {arg.get('name', '')}", "From artists near this one")
                cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
                y = self.tiles(p, x, y, w, sim, cols, max_rows=1)

        return y

    REL_SAID = {"album": "Album", "ep": "EP", "single": "Single", "compilation": "Compilation",
                "soundtrack": "Soundtrack", "live": "Live album", "remix": "Remixes"}

    def appears_on(self, arg: dict, rels: dict | None, lead: str, bys: list) -> list[dict]:
        """Every release the song is on, as tiles: albums and EPs, its singles, then compilations and
        the like. The album its row names is there before, or without, an answer. None for a song only
        ever out as its single: that cover is up top already."""
        rels = rels or {}
        albums, single, more = list(rels.get("albums") or []), rels.get("single"), list(rels.get("more") or [])
        own = arg.get("album") or ""

        if own and not self.is_single(arg) and not (single and RL.key(single["name"]) == RL.key(own)) \
                and RL.key(own) not in {RL.key(r["name"]) for r in [*albums, *more]}:
            albums.insert(0, {"name": own, "type": "album", "uri": arg.get("album_uri", ""), "art": arg.get("art", "")})

        if not albums and not more:
            return []

        rest = [r for r in more if r["type"] == "single"]
        out = []

        for r in [*albums, *([single] if single else []), *rest, *(r for r in more if r["type"] != "single")]:
            said = r.get("said") or r["type"]
            # a compilation is rarely the song's artist's: its page is found by its name alone
            by = "" if said in ("compilation", "soundtrack") else lead

            out.append({"kind": "album", "uri": r.get("uri", ""), "name": r["name"], "art": r.get("art", ""), "by": by,
                        "bys": bys if by else [],
                        "sub": " · ".join(b for b in (self.REL_SAID.get(said, "Album"), r.get("year", "")) if b)})

        return out

    def src_hint(self, tid, cur: bool) -> str:
        """The Sources label's note: what a click on a source does."""
        return "Click one to compare its lyrics above; Use makes it this song's." if tid or cur else ""
