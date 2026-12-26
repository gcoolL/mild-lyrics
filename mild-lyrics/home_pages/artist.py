"""An artist's page."""

from __future__ import annotations

import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QLinearGradient, QPainter, QPen, QPixmap

import stream_source as SS
from music import play_log as PLG
from .common import (
    Ctx, day_words, INK, join_names, KIND_LABEL, LOGOS_KEPT, out_on, release_at, tid_of, W_,
)


class Artist:
    """An artist's page."""

    def on_channel(self, name: str) -> dict:
        """Turn the open artist page into the YouTube channel `name`'s (SS.yt_channel), and ask for it."""
        uri = SS.CHANNEL + name

        if (self.arg or {}).get("uri") != uri:
            self.arg = {"kind": "artist", "name": name, "uri": uri}

        self.yt.artist(uri)
        return self.arg

    def page_artist(self, p, x, y, w, L) -> float:
        S = self.S

        self.by_name("artist")

        arg = self.arg or {}
        label = SS.LABEL_CHANNELS.get(SS.norm(arg.get("name", "")))

        if label and not self.offline:
            arg = self.on_channel(label)

        arg, uri, got, missing = self.artist_got(arg)
        cat_name, said = (got or arg).get("name", ""), arg.get("name", "")
        # The name as clicked where the catalogue's differs only in punctuation or accents: the
        # credit's "JAŸ-Z" over Deezer's "JAY Z", and Apple's wordmark and bio are found by it.
        name = self.spelt(said if said and SS.norm(said) == SS.norm(cat_name) else cat_name)

        if name:                    # asked with the page, not once the catalogue has answered (4s of its own)
            self.ups.upcoming(name, uri.rsplit(":", 1)[-1] if uri.startswith("spotify:artist:") else "", first=True)

        band = self.artist_picture(p, y, got, arg, name)

        self.backlink(p, x, y)

        play_h = S(56 if self.bp in ("L", "M") else 48)

        self.artist_name(p, x, w, name, band, play_h, got)

        tracks = self.artist_songs(got, cat_name, name, uri)
        item = dict(got or arg, kind="artist", tracks=tracks)

        self.artist_buttons(p, x, w, band, play_h, got or arg, name, item)

        y = band.bottom() + S(36)

        if got is None:
            return self.empty(p, x, y, w, f"You're offline, and nothing by {name} is on this computer." if self.offline else
                              f"No artist called {name} in the catalogue." if missing else "Loading…")

        now = time.time()
        announced = self.ups.get("upcoming:" + SS.norm(name))
        # (the clock: a release may come out while its page is open)
        cards, shelves = self.made("artist albums", (got, announced, int(now // 10)),
                                   lambda: self._artist_albums(got, announced or [], now))
        two = self.bp in ("L", "M") and bool(tracks)
        waits = bool(got.get("_waits"))         # own_page: the releases' place is kept, so the songs do not jump
        lw = w * 0.28 if two and (cards or waits) else 0.0
        top_y = y
        left_bottom = y

        for head_, rel_ in cards:
            left_bottom = self.artist_card(p, x, left_bottom, w, lw if two else 0.0, head_, rel_, name, now)

        if cards:
            left_bottom -= S(14)

        rx = x + lw + S(36) if two and (cards or waits) else x
        ry = top_y if two else left_bottom + S(12)
        rw = x + w - rx
        ty = self.top_grid(p, rx, ry, rw, tracks, item) if tracks else ry
        y = max(left_bottom, ty) + S(30)
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

        if waits:
            return y

        return self.artist_shelves(p, x, y, w, cols, shelves, got, uri or name, name)

    def artist_got(self, arg: dict) -> tuple[dict, str, dict | None, bool]:
        """The page's artist, their uri, what the catalogue has of them (None while asked, or for nobody)
        and whether there is no such artist."""
        uri = arg.get("uri", "")
        missing = False

        if not uri:
            got = None
            q = arg.get("name", "")
            sr = self.cat.found(q) if q else None

            if sr is None and q:
                self.cat.lookup(q, first=True)

            a0 = SS.best_artist((sr or {}).get("artists") or [], q)     # not Deezer's guest-only "JAŸ-Z"

            if a0:
                self.arg = dict(arg, uri=a0["uri"], art=a0.get("art", ""))

                self.src(a0["uri"]).artist(a0["uri"])

            missing = sr is not None and a0 is None or not q
        else:
            got = self.src(uri).get("artist:" + uri)

            if got is not None and uri.startswith("deezer:") and arg.get("name") and not self.offline \
                    and not got.get("tracks") and not got.get("albums"):
                # A name with nothing under it (NoCopyrightSounds, a label): its YouTube channel, if it has one.
                there = SS.CHANNEL + arg["name"]

                self.yt.artist(there)

                chan = self.yt.get("artist:" + there)

                if chan:
                    arg = self.on_channel(arg["name"])
                    uri, got = there, chan
                elif chan is None and not self.yt.failed("artist:" + there):
                    got = None                          # asked now: "Loading…", not an empty page first

            if got is not None and not got:             # no such channel
                got, missing = None, True

        if got is None and self.offline:
            who = arg.get("name", "")
            got = self.made("artist here", (self.all_here(), who, self.kinds.rev), lambda: self.artist_here(who))
            missing = got is None

        return arg, uri, self.own_page(uri, got), missing

    def own_page(self, uri: str, got: dict | None) -> dict | None:
        """Deezer's page of an artist without what a namesake made (SS.theirs_only); its releases are left out
        while Apple is asked whose they are, and stay as they are where it cannot be."""
        if not got or not uri.startswith("deezer:") or self.offline or not got.get("albums"):
            return got

        key, name = "own:" + uri, got.get("name", "").casefold()

        def heard() -> list[str]:
            return [r.get("album") or r.get("title", "") for r in self.log.load()
                    if name in (a.casefold() for a in PLG.artists_of(r.get("artist", "")))]

        self.dz.own(uri, got, heard)

        said = self.dz.get(key)

        if said and said.get("art"):
            self.portraits.put(uri, said["art"])

        if said is None and key not in self.dz.fails:
            return self.made("own page", (got, None), lambda: dict(got, albums=[], _waits=True))

        return self.made("own page", (got, said), lambda: SS.theirs_only(got, said)) if said else got

    def artist_picture(self, p, y, got: dict | None, arg: dict, name: str) -> QRectF:
        """Their picture the width of the page, fading into it, as Apple Music has it. Where it is."""
        S = self.S

        # Apple Music's head: the picture the width of the page, fading into it, the name centred
        # at its foot and round buttons under the name.
        band_h = S({"L": 420, "M": 340, "S": 260, "XS": 200}[self.bp])
        band = QRectF(self.content.x(), y - S(28), self.content.width(), band_h)
        hdr = self.portraits.art(arg.get("uri", "")) or (got or {}).get("header") or (got or arg).get("art", "")

        if hdr:
            # On whole device pixels: at a fractional edge the clip let one more row of the
            # picture through than the fade covered, a bright seam under the header.
            dt = p.deviceTransform()
            d = dt.mapRect(band)
            band = dt.inverted()[0].mapRect(QRectF(QPointF(round(d.left()), round(d.top())),
                                                   QPointF(round(d.right()), round(d.bottom()))))

            p.save()
            p.setClipRect(band, Qt.ClipOperation.IntersectClip)
            p.setOpacity(0.8)

            # A channel's banner is 2.4 times as wide as tall: as a square, a sliver of it was blown up. Its top
            # 58% across the page instead; under that is mostly the banner's own wordmark, behind the name.
            wide = bool((got or {}).get("banner"))
            pic = QRectF(band.x(), band.y(), band.width(), min(band.height(), band.width() * 0.58 / 2.4)) if wide else band

            if wide:
                p.fillRect(band, QColor(16, 16, 21))

                pm = self.v.thumb(hdr, band.width() * self.v.devicePixelRatioF())

                if pm is not None and not pm.isNull():
                    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                    p.drawPixmap(pic, pm, QRectF(0, 0, pm.width(), pm.width() * pic.height() / pic.width()))
            else:
                self.cover(p, QRectF(band.x(), band.y() - band.width() * 0.2, band.width(), band.width()), hdr, 0, name,
                           label=False)

            p.setOpacity(1.0)

            g = QLinearGradient(pic.topLeft(), pic.bottomLeft())

            g.setColorAt(0, QColor(16, 16, 21, 40))
            g.setColorAt(0.55, QColor(16, 16, 21, 120))
            g.setColorAt(1, QColor(16, 16, 21, 255))
            p.fillRect(band, g)
            p.restore()

        return band

    def artist_name(self, p, x, w, name: str, band: QRectF, play_h: float, got: dict | None) -> None:
        """Their name or wordmark at the picture's foot, a channel's own picture over it.
        `play_h`: how tall Play is, under it."""
        S = self.S

        big = {"L": 72, "M": 56, "S": 42, "XS": 30}[self.bp]
        fm = self.fm(big, W_.Black)

        while big > 24 and fm.horizontalAdvance(name) > w:
            big -= 4

            fm = self.fm(big, W_.Black)

        ny = band.bottom() - play_h - S(22) - S(big * 1.2)

        if (got or {}).get("banner"):       # a channel's own picture, over the name
            d_ = min(S(132), (ny - band.y()) * 0.55)
            face = QRectF(x + (w - d_) / 2, ny - d_ - S(8), d_, d_)

            self.cover(p, face, got["art"], 0, name, round_=True, label=False)
            p.save()
            p.setPen(QPen(self.a(0.25), S(2)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(face)
            p.restore()

        logo = self.artist_logo(name, (got or {}).get("apple", ""))

        if logo is not None:        # the artist's own wordmark, as Apple Music shows it
            lh = S(big * 1.6)
            lw = min(w * 0.7, S(620), lh * logo.width() / max(1, logo.height()))
            lh = lw * logo.height() / max(1, logo.width())
            lr = QRectF(x + (w - lw) / 2, ny + S(big * 1.2) - lh, lw, lh)

            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(lr, logo, QRectF(logo.rect()))
            p.restore()
        else:
            self.text(p, QRectF(x, ny, w, S(big * 1.2)), name, big, W_.Black, align=Qt.AlignmentFlag.AlignHCenter)

    def artist_buttons(self, p, x, w, band: QRectF, play_h: float, who: dict, name: str, item: dict) -> None:
        """The round buttons under the name, and what the one under the pointer does."""
        S = self.S

        fol = dict(who, kind="artist")
        saved = self.follows(fol)
        small = S(42 if self.bp in ("L", "M") else 36)
        gap = S(14)
        # Play under the middle of the name; the others around it (the row as a whole centred put
        # Play, third of four, off the middle).
        play_x = x + (w - play_h) / 2
        play_y = band.bottom() - play_h - S(10)
        sy = play_y + (play_h - small) / 2
        # Round buttons have no words: what each does shows under it while the pointer is on it.
        mix = ("mix", dict(who, kind="artist", name=name))
        rounds = [
            (self.button(p, play_x - (small + gap) * 2, sy, "", "act", mix, icon="radio", h=small / self.u),
             ("act", mix),
             f"{name} mix: your songs by them, with similar artists between"),
            (self.button(p, play_x - (small + gap), sy, "", "shuffle_item", item, icon="shuffle", h=small / self.u),
             ("shuffle_item", item), "Shuffle their top songs"),
            (self.button(p, play_x, play_y, "", "play_item", item, icon="play", style="primary",
                         h=play_h / self.u), ("play_item", item), "Play their top songs"),
            (self.button(p, play_x + play_h + gap, sy, "", "act", ("follow", fol),
                         icon="check" if saved else "plus", h=small / self.u), ("act", ("follow", fol)),
             "Following · click to stop" if saved else "Follow")]

        for r_, (k_, pl_), say in rounds:
            if self.hot(k_, pl_):
                self.text(p, QRectF(x, band.bottom() + S(4), w, S(22)), say, 13.5, W_.Medium, self.a(0.7),
                          align=Qt.AlignmentFlag.AlignHCenter)

    def artist_card(self, p, x, y, w, column: float, head: str, rel: dict, name: str, now: float) -> float:
        """Their latest or coming release, on its own under `head`: in a column
        this wide, else a row. Returns the y under it."""
        S = self.S

        top = self.head(p, x, y, column or w, head)
        side = min(column, S(220)) if column else S(110)
        cover = QRectF(x, top, side, side)
        item = dict(rel, kind="album", by=name)

        if head == "Latest release" and self.maybe_single(rel):
            item["_single"] = True                      # one song: its song's page

        hot = self.hot("item", item)

        self.cover(p, cover, rel.get("art", ""), S(8), rel.get("name", ""))
        if hot:
            self.rr(p, cover, S(8), self.a(0.08))

        tx, ty = (x, cover.bottom() + S(10)) if column else (cover.right() + S(16), top + S(18))
        tw = side if column else w - S(126)
        at = release_at(rel.get("release", ""))
        when = (out_on(at) if at > now else
                day_words(rel["date"]) if len(rel.get("date") or "") == 10
                else str(rel.get("year", "")))
        n = int(rel.get("count") or 0)
        kind = {"single": "Single", "ep": "EP", "compilation": "Compilation", "compile": "Compilation"}.get(
            rel.get("type", ""), "Album")

        self.text(p, QRectF(tx, ty, tw, S(18)), when.upper(), 11.5, W_.Bold, self.a(0.55))
        self.text(p, QRectF(tx, ty + S(18), tw, S(24)), rel.get("name", ""), 15.5, W_.Bold)
        self.text(p, QRectF(tx, ty + S(42), tw, S(20)),
                  " · ".join(b for b in (kind, f"{n} song{'s' if n != 1 else ''}" if n else "") if b),
                  13.5, W_.Medium, self.a(0.55))
        self.hit("item", item, QRectF(cover.x(), cover.y(), max(cover.width(), tw), ty + S(64) - cover.y()))

        return (ty if column else max(ty, cover.bottom() - S(64))) + S(70) + S(14)

    def artist_shelves(self, p, x, y, w, cols: int, shelves: list, got: dict | None, key: str, name: str) -> float:
        """The shelves under the songs: their releases, a channel's uploads and playlists, artists like
        them and what is written about them."""
        S = self.S

        for title, albs in shelves:
            if albs:
                y = self.head(p, x, y, w, title)
                y = self.rail(p, x, y, w, albs, cols, f"artist|{key}|{title}") + S(10)

        for title, its in (("Latest uploads", (got or {}).get("uploads")), ("Playlists", (got or {}).get("playlists"))):
            if its:                                     # a YouTube channel's (SS.yt_channel)
                y = self.head(p, x, y, w, title)
                y = self.rail(p, x, y, w, its, cols, f"artist|{key}|{title}") + S(10)

        rel = (got or {}).get("related") or []

        if rel:
            rel = self.made("artist related", (rel, *self.heard_key()), lambda: self._marked(rel, "New to you"))
            y = self.head(p, x, y, w, "Similar artists", "Ones you already play are marked")
            y = self.rail(p, x, y, w, rel, cols, f"artist|{key}|related", round_=True)

        bio = self.artist_look(name, (got or {}).get("apple", "")).get("bio", "")

        if bio:
            y = self.about(p, x, y + S(10), w, f"About {name}", bio, "Apple Music", "about|" + key)

        return y

    def _marked(self, artists: list[dict], new: str) -> list[dict]:
        """Artist tiles that say which are played already, the others `new`."""
        heard = self.log.heard_artists()

        return [dict(a, sub="In your rotation" if a.get("name", "").lower() in heard else new) for a in artists]

    def artist_songs(self, got: dict | None, cat_name: str, name: str, uri: str) -> list[dict]:
        """The artist page's top songs (artist_tops), each with your plays of it or its length."""
        if cat_name and not uri.startswith(SS.CHANNEL):
            self.yt.artist_top(cat_name)            # (asked again here where it failed)

        def make() -> list[dict]:
            cat = [dict(t, kind="track", _ctx=uri) for t in (got or {}).get("tracks") or []]
            tracks = self.artist_tops(cat_name, cat, uri)

            for i, t in enumerate(tracks):
                plays = self.log.plays_of(t["name"], name, line=t.get("sub") or name)    # its own cut's plays
                t["_n"] = i + 1
                t["_end"] = f"{plays} play{'s' if plays != 1 else ''}" if plays else self.fmt(t.get("ms", 0))
                said = ", ".join(self.spelt(a) for a in PLG.artists_of(t.get("sub", "")))

                if said != t.get("sub", ""):
                    t["_shown"] = said              # shown only; `sub` stays the catalogue's

            return tracks

        rows = self.log.load()
        playing = tuple(a.get("name", "") for a in self.v.credits() or [])      # spelt's

        return self.made("artist songs", (got, cat_name, name, uri, self.yt.get("top:youtube:" + cat_name),
                                          self.log.rev, rows, len(rows), playing), make)

    def _artist_albums(self, got: dict | None, announced: list[dict], now: float) -> tuple[list, list]:
        """(the cards by the top songs, [(shelf title, its albums as tiles)])."""

        def day(a: dict) -> str:
            return a.get("date") or str(a.get("year") or "")

        every = sorted((got or {}).get("albums") or [], key=day, reverse=True)      # Deezer lists by kind, then date:
        soon = [a for a in announced if release_at(a["release"]) > now]             # an EP from 2004 led
        named_soon = {SS.norm(a.get("name", "")) for a in soon}
        rest = [a for a in every if SS.norm(a.get("name", "")) not in named_soon]

        # Upcoming release: one still to come. Latest release: the newest already out, the catalogue's
        # own latest else the newest it lists. Breaking Benjamin's pre-release stood as its latest.
        def is_out(a: dict) -> bool:
            return release_at(a.get("release", "")) <= now

        latest = (got or {}).get("latest")

        if not latest or not is_out(latest) or SS.norm(latest.get("name", "")) in named_soon:
            latest = next((a for a in rest if is_out(a)), None)

        cards = [(title, a) for title, a in (("Upcoming release", soon[0] if soon else None),
                                             ("Latest release", latest)) if a]

        # A single of one song opens that song's page, not a page holding one song (open_single).
        def tiles(albums: list[dict]) -> list[dict]:
            return [dict(a, sub=self.album_when(a)) for a in albums]

        singles = [dict(a, _single=True) if self.maybe_single(a) else a for a in rest if a.get("type") in ("single", "ep")]

        return cards, [("Albums", tiles(soon + [a for a in rest if a.get("type") in ("album", "")])),
                       ("Singles & EPs", tiles(singles)),
                       ("Compilations", tiles([a for a in rest if a.get("type") in ("compilation", "compile")]))]

    def artist_look(self, name: str, aid: str = "") -> dict:
        """Apple Music's wordmark and bio for the artist (SS.apple_artist_look), kept like a
        song's credits; {} while asked or when Apple has neither. `aid`: Apple's id, of several so called."""
        if not name:
            return {}

        key = "applelook1|" + SS.norm(name) + (f"|{aid}" if aid else "")
        wk = "apple|" + key

        if wk not in self.words:
            self._ask(wk, key, lambda: SS.apple_artist_look(name, aid) if aid else SS.apple_artist_look(name))

        return (self.words.get(wk) or {}).get("got") or {}

    def artist_logo(self, name: str, aid: str = ""):
        """The artist's wordmark from Apple Music as a pixmap, light enough to read on the dark
        page (a dark one is drawn in white, as Apple does); None while asked or when it has none."""
        url = self.artist_look(name, aid).get("logo", "")
        pm = self.v.thumb(url) if url else None

        if pm is None or pm.isNull():
            return None

        done = self._logos
        hit = done.pop(url, None)

        if hit is not None and hit[0] is pm:
            done[url] = hit                 # the most recent last

            return hit[1]

        img = pm.toImage()
        lum, n = 0.0, 0

        for i in range(48):
            for j in range(16):
                c = img.pixelColor(int((i + 0.5) * img.width() / 48), int((j + 0.5) * img.height() / 16))

                if c.alpha() > 128:
                    lum += c.lightnessF()
                    n += 1

        out = pm

        if n and lum / n < 0.4:
            out = QPixmap(pm.size())

            out.setDevicePixelRatio(pm.devicePixelRatio())
            out.fill(Qt.GlobalColor.transparent)

            q = QPainter(out)

            q.drawPixmap(0, 0, pm)
            q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            q.fillRect(out.rect(), INK)
            q.end()

        done[url] = (pm, out)

        # Kept for the last few artists only. Every logo used to stay for the whole
        # session, the cache's copy and the tinted one (~1.5MB an artist, and again
        # as a GL texture): browsing artists grew without end (2026-12-05).
        while len(done) > LOGOS_KEPT:
            done.pop(next(iter(done)))

        return out

    def top_grid(self, p, x, y, w, tracks: list, item: dict) -> float:
        """Apple Music's Top Songs on an artist page: two columns of three rows (one column on a
        narrow window), each a small cover, the title and its album; the heading opens them all."""
        S = self.S

        y = self.head(p, x, y, w, "Top songs", go=("top_songs", item))
        cols = 2 if w > S(560) else 1
        per = 3 if cols == 2 else 4
        shown = tracks[:cols * per]
        ctx = Ctx(tracks)
        gap = S(24)
        cw = (w - gap * (cols - 1)) / cols
        rh = S(60)

        for i, t in enumerate(shown):
            c, r = divmod(i, per)
            rr = QRectF(x + c * (cw + gap), y + r * rh, cw, rh)

            if r:
                p.fillRect(QRectF(rr.x() + S(56), rr.y(), cw - S(56), 1), self.a(0.08))

            if not self.vis(rr):
                continue

            hot = self.hot("item", t) or self.hot("heart", t)

            if hot or self.is_playing(t):
                self.rr(p, rr.adjusted(-S(6), S(2), S(6), -S(2)), S(8), self.a(0.06))

            cov = QRectF(rr.x(), rr.y() + (rh - S(44)) / 2, S(44), S(44))

            self.cover(p, cov, t.get("art", ""), S(6), t.get("name", ""), label=False)
            if hot:
                p.fillRect(cov, QColor(0, 0, 0, 90))
                self.icon(p, "play", cov.adjusted(S(14), S(14), -S(13), -S(14)))

            tx = cov.right() + S(12)
            end = t.get("plays_text", "") or t.get("_end", "")
            ew = self.fm(13, W_.Medium).horizontalAdvance(end) + S(10) if end else 0.0

            self.text(p, QRectF(tx, rr.y() + S(10), rr.right() - tx - ew - S(26), S(22)), t.get("name", ""), 15,
                      W_.DemiBold, self.accent()[1] if self.is_playing(t) else INK)

            sub = " · ".join(b for b in (t.get("album", "") or self.who(t), KIND_LABEL.get(self.kind_of(t) or "", "")
                                         if self.kind_of(t) == "w" else "") if b)

            self.text(p, QRectF(tx, rr.y() + S(32), rr.right() - tx - ew - S(26), S(20)), sub, 13, W_.Medium,
                      self.a(0.55))
            if end:
                self.text(p, QRectF(rr.right() - ew - S(26), rr.y(), ew, rh), end, 13, W_.Medium, self.a(0.5),
                          Qt.AlignmentFlag.AlignRight)

            self.heart(p, QRectF(rr.right() - S(16), rr.center().y() - S(8), S(16), S(16)), t)

            t["_list"] = ctx

            self.hit("item", t, QRectF(rr.x(), rr.y(), rr.width() - S(24), rr.height()))

        rows = min(per, len(shown))

        return y + rows * rh

    def artist_tops(self, name: str, cat: list, uri: str = "") -> list:
        """An artist's top songs: YouTube Music's order and plays (SS.yt_artist_top), each as the
        catalogue's copy when it has one, then the catalogue's own top songs. Deezer's put a new
        single first and left out Second & Sebring (2026-10-25)."""
        if not name or uri.startswith(SS.CHANNEL):      # a channel's are its own most played
            return cat

        self.yt.artist_top(name)

        yt = (self.yt.get("top:youtube:" + name) or {}).get("tracks") or []

        if not yt:
            return cat

        mine = {SS.norm(t.get("name", "")): t for t in cat}

        if mine and not any(SS.norm(t["name"]) in mine for t in yt):
            return cat              # none of the catalogue's songs: a namesake's channel ("Yves" for "Yves!")

        out, used = [], set()

        for t in yt:
            key = SS.norm(t["name"])

            if key in used:
                continue

            used.add(key)

            c = mine.get(key)

            out.append(dict(c, plays_text=t["plays_text"]) if c else dict(t, _ctx=uri) if uri else dict(t))

        return out + [t for t in cat if SS.norm(t.get("name", "")) not in used]

    @staticmethod
    def album_when(a: dict) -> str:
        """An album tile's line: its year, or its release day while it is still to come."""
        at = release_at(a.get("release", ""))

        return out_on(at) if at > time.time() else str(a.get("year", ""))

    def page_artist_top(self, p, x, y, w, L) -> float:
        """An artist's top songs in full, from the artist page's Top songs heading."""
        S = self.S
        arg = self.arg or {}
        uri = arg.get("uri", "")
        got = self.src(uri).get("artist:" + uri) if uri else None
        cat_name = (got or arg).get("name", "")
        y = self.backlink(p, x, y) + S(24)
        y = self.title(p, x, y, w, "Top songs", self.spelt(cat_name)) + S(16)

        if cat_name and not uri.startswith(SS.CHANNEL):
            self.yt.artist_top(cat_name)            # (asked again here where it failed)

        def make() -> tuple[list, list, bool]:
            cat = [dict(t, kind="track", _ctx=uri) for t in (got or {}).get("tracks") or []]
            # most played first (2026-10-25); YouTube's order breaks ties ("29M" and "29M"), songs without a count last
            songs = sorted(self.artist_tops(cat_name, cat, uri), key=lambda t: -SS.plays_of(t.get("plays_text", "")))
            said = any(t.get("plays_text") for t in songs)

            return songs, [dict(t, _n=i + 1, _x=([t.get("plays_text", "")] if said else []) + [t.get("album", "")])
                           for i, t in enumerate(songs)], said

        tracks, rows, plays = self.made(
            "artist top", (got, cat_name, uri, self.yt.get("top:youtube:" + cat_name)), make)
        item = dict(got or arg, kind="artist", tracks=tracks)
        b = self.button(p, x, y, "Play", "play_item", item, icon="play", style="primary")

        self.button(p, b.right() + S(8), y, "Shuffle", "shuffle_item", item, icon="shuffle")
        y += S(64)
        if not tracks:
            return self.empty(p, x, y, w, f"No top songs for {cat_name}." if got is not None else
                              self.off_say("Top songs load") if self.offline else "Loading…")

        return self.table(p, x, y, w, rows, extra=(["PLAYS"] if plays else []) + ["ALBUM"], ctx_uri=uri)

    def spelt(self, name: str) -> str:
        """An artist's name as Spotify or another player writes it ("shambles") where the catalogue
        capitalises it ("Shambles"): the playing song's credits, else the play log's. Not what was played
        here: that is a catalogue's spelling again ("zombae" for zombAe)."""
        low = name.lower()

        for a in (self.v.credits() or []) if not self.player.active else []:
            if a.get("name", "").lower() == low:
                return a["name"]

        rows = self.log.load()
        known = self.made("spelt", (self.log.rev, rows, len(rows)), lambda: {
            a.lower(): a for r in rows if not (r.get("player") or "").startswith("Mild Lyrics")
            for a in PLG.artists_of(r.get("artist", ""))})

        return known.get(low, name)

    def spelt_rows(self, rows: list[dict]) -> list[dict]:
        """The rows with their artists as spelt() writes them, artists with their own picture (Portraits), the
        same row where nothing changes; a song's or album's is only shown so (`_shown`), its `sub` stays the
        catalogue's."""
        out = []

        for r in rows:
            sub = r.get("sub", "")

            if r.get("kind") == "artist":
                name, art = self.spelt(r.get("name", "")), self.portraits.art(r.get("uri", ""))
                art = r.get("art", "") if art == "" else art or ""      # (none while it is asked: no stranger first)

                out.append(r if (name, art) == (r.get("name", ""), r.get("art", "")) else dict(r, name=name, art=art))
                continue

            by, sep, year = sub.partition(" · ")
            said = ", ".join(self.spelt(a) for a in by.split(", ")) + sep + year

            out.append(r if said == sub else dict(r, _shown=said))

        return out

    def who(self, it: dict) -> str:
        """Its artists as shown, "A, B & C"; the data keeps "A, B" (song_key reads it)."""
        if it.get("_shown"):
            return it["_shown"]

        sub = it.get("sub") or it.get("artist") or ""
        names = [a.get("name", "") if isinstance(a, dict) else str(a) for a in it.get("artists") or []]
        names = [n for n in names if n]

        if len(names) > 1 and it.get("kind") in (None, "track", "local", "song") and sub == ", ".join(names):
            return join_names(names)

        return sub

    def is_current(self, arg: dict) -> bool:
        """This song is the one playing, by its uri or its track id (a Deezer row's, by name)."""
        tid = tid_of(arg.get("uri", "")) or self.tid_by_name(arg)

        return self.is_playing(arg) or bool(tid) and tid == (self.v.clock.tid or "")
