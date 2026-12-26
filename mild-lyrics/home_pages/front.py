"""The Home tab: mixes, suggestions, what is coming."""

from __future__ import annotations

import random
import re
import time

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPainterPath, QPen

import stream_source as SS
from music import autoplay as AP, play_log as PLG
from viewer.home_settings import MODES
from .common import (
    _row_of, credit_names, KIND_LABEL, MIX_PATIENCE, out_on, release_at, suggest_fits, W_,
)


class Front:
    """The Home tab: mixes, suggestions, what is coming."""

    # ============================================================== Home
    def page_home(self, p, x, y, w, L) -> float:
        S, v = self.S, self.v
        y = self.title(p, x, y, w, "Home") + S(20)
        y = self.banner(p, x, y, w)

        if v.home_np == "card":
            y = self.np_card(p, x, y, w) + S(34)

        if self.offline:
            return self.home_offline_shelves(p, x, y, w)

        feed = self.spot.get("feed") or [] if self.online else []

        if v.home_shelf_picks:
            picks = self.top_picks(feed) if self.online else self.my_mixes()

            if picks:
                y = self.head(p, x, y, w, "Top picks for you")
                y = self.pick_cards(p, x, y, w, picks) + S(34)

        if v.home_shelf_made:
            mode = v.home_mode
            recs = self._recs.get(mode) or []
            title = {"history": "Made from your listening", "song": "Like this song",
                     "fresh": "Something new"}[mode]
            fm = self.fm(15, W_.DemiBold)
            segw = sum(fm.horizontalAdvance(lbl) + S(28) for _k, lbl in MODES) + S(8)
            wide = w > segw + S(360)
            yh = y
            y = self.head(p, x, y, w - (segw if wide else 0), title, self._recs_note.get(mode, ""))

            self.seg(p, x + w, yh + S(4) if wide else y, MODES, mode, "mode", right=True)
            if not wide:
                y += S(48)

            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]

            if recs:
                y = self.tiles(p, x, y, w, recs, cols, dismiss=True, why=True, max_rows=1) + S(20)
            else:
                y = self.empty(p, x, y, w, self.recs_empty(mode)) + S(10)

        soon = self.soon_rows() if v.home_shelf_soon else []

        if soon:
            y = self.head(p, x, y, w, "Coming soon", "From artists you follow and play")
            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
            y = self.tiles(p, x, y, w, soon, cols, max_rows=1) + S(20)

        for title, sub, rows in self.rediscover():
            y = self.head(p, x, y, w, title, sub)
            cols = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]
            y = self.tiles(p, x, y, w, rows, cols, px=14.5, max_rows=1) + S(20)

        if v.home_shelf_recent:
            rec = self.recents(8)

            if rec:
                y = self.head(p, x, y, w, "Recently played", link="See all", link_kind="nav",
                              link_arg="recent")
                cols = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]
                y = self.tiles(p, x, y, w, rec, cols, px=14.5, max_rows=1) + S(20)

        both = [k for k in ("charts", "wbw") if getattr(v, "home_shelf_" + k)]

        if both:
            two = len(both) == 2 and self.bp in ("L", "M")
            cw = (w - S(24)) / 2 if two else w
            ys = []
            cx = x

            for k in both:
                if k == "charts":
                    which = self.shelf_chart()
                    rows = (self.chart_rows(which) or [])[:6]

                    ys.append(self.mini_list(p, cx, y, cw, "Top songs",
                                             f"{'Spotify' if self.online else 'Shazam' if which == 'Viral 50' else 'Deezer'} · {which}",
                                             rows,
                                             numbers=True, see="charts"))
                else:
                    rows = self.wbw_rows()[:6]

                    ys.append(self.mini_list(p, cx, y, cw, "Word-by-word in your library", "Saved TTMLs",
                                             rows, numbers=False, see="lyrics"))

                if two:
                    cx += cw + S(24)
                else:
                    y = ys[-1] + S(24)

            if two:
                y = max(ys) + S(24)

        return y

    SOON_ARTISTS = 30

    def soon_rows(self) -> list[dict]:
        """Announced releases by followed, then most played, artists; soonest first. Looked at (and
        asked for) once a minute, and as answers and plays come in."""
        followed = self.spot.get("artists")

        return self.made("soon", (self.library.rev, followed, self.log.rev, self.got_rev, int(time.time() // 60)),
                         lambda: self._soon_rows(followed or []))

    def _soon_rows(self, followed: list[dict]) -> list[dict]:
        who: dict[str, dict] = {}

        for a in [*self.library.artists(), *followed]:
            who.setdefault(SS.norm(a.get("name", "")), a)

        for name, _n in self.log.top_artists(90, self.SOON_ARTISTS):
            who.setdefault(SS.norm(name), {"name": name})

        who.pop("", None)

        ask = time.monotonic() - self._soon_asked > 60      # not at every answer

        if ask:
            self._soon_asked = time.monotonic()

        out, seen, now = [], set(), time.time()

        for a in list(who.values())[:self.SOON_ARTISTS]:
            name, uri = a.get("name", ""), a.get("uri", "")

            if ask:
                self.ups.upcoming(name, uri.rsplit(":", 1)[-1] if uri.startswith("spotify:artist:") else "")

            for r in self.ups.get("upcoming:" + SS.norm(name)) or []:
                at, k = release_at(r.get("release", "")), r.get("uri") or SS.norm(r.get("name", ""))

                if at > now and k not in seen:
                    seen.add(k)
                    out.append(dict(r, sub=f"{r.get('by') or name} · {out_on(at)}", _at=at))

        return sorted(out, key=lambda r: r["_at"])

    def banner(self, p, x, y, w) -> float:
        """Says why the page is thin when the player or Spotify is not there -- as far as the
        main player (Settings ▸ Home) makes it worth saying: no Spotify banner without Spotify."""
        S, v = self.S, self.v
        main = v.home_main

        if self.offline:
            by_hand = v.home_offline == "on"
            t, ic = f"Offline · {self.ready_text()}", "wifi"
            n = ("Songs play from this computer only" + (", and lyrics are still looked up." if by_hand and self.asks_words()
                 else "." if by_hand else ". This ends by itself once there is a connection."))

            if v.held():
                n = "Songs play from this computer only. Nothing is looked up until you agree to where it goes."

            btns = [("Shuffle all", "here_shuffle", True), ("Show songs", "go_local", False)] + ([("Go online", "go_online", False)] if by_hand or v.held() else [])
        elif self._banner_off:
            return y
        elif main == "Spotify" and not self.online:
            t, n, ic = ("Playing in Mild Lyrics", "Spotify isn’t connected, so songs stream here and the "
                        "catalogue is Deezer’s. Your Spotify library and mixes come back when it is.", "plug")
            btns = [("How to connect", "port_help", False), ("I don’t use Spotify", "main_mild", False),
                    ("Got it", "banner_off", True)]
        elif main == "Another player" and not v.clock.tid and not self.player.active:
            t, n, ic = ("No player found", "Mild Lyrics follows browsers and other players through the "
                        "system’s media controls. Start one, or play your own files here.", "music")
            btns = [("Play your own files", "go_local", False), ("Choose players", "players", False),
                    ("Got it", "banner_off", True)]
        else:
            return y

        if w < S(900) and len(btns) > 2:                                      # narrow: the first and the last only
            btns = [btns[0], btns[-1]]

        r = QRectF(x, y, w, S(84))

        self.rr(p, r, S(12), self.a(0.08), self.a(0.16))

        c = QRectF(r.x() + S(18), r.center().y() - S(21), S(42), S(42))

        self.rr(p, c, S(21), self.a(0.10))
        self.icon(p, ic, c.adjusted(S(11), S(11), -S(11), -S(11)))

        bx = r.right() - S(18)

        for label, k, prim in reversed(btns):
            b = self.button(p, bx, r.center().y() - S(18), label, "act", k, style="primary" if prim else "soft",
                            h=36, px=15, right=True)
            bx = b.x() - S(8)

        tw = bx - c.right() - S(28)

        self.text(p, QRectF(c.right() + S(16), r.y() + S(14), tw, S(24)), t, 17, W_.Bold)
        self.wrap(p, c.right() + S(16), r.y() + S(40), tw, n, 13.5, W_.Medium, self.a(0.62), rows=2, lh=1.25)
        return r.bottom() + S(30)

    def top_picks(self, feed: list) -> list[dict]:
        out = []

        for sec in feed:
            t = (sec.get("title") or "")

            if not sec.get("picks") and not re.search(r"made for|top mixes|mix", t, re.I):
                continue

            for it in sec.get("items") or []:
                if it.get("kind") == "playlist":
                    lab = "Made for you" if "made for" in t.lower() else t

                    out.append(dict(it, label=lab))

                if len(out) >= 4:
                    return out

        return out

    # ------------------------------------------------------- your own mixes
    def taste(self) -> list[str]:
        """Your artists, most played first: the play log, then liked songs where it is thin."""
        look = int(self.v.home_look or 30)
        out = [a for a, _n in self.log.top_artists(max(look, 90), 8)]

        if len(out) < 4:
            from collections import Counter

            c = Counter((r.get("sub") or "").split(",")[0].strip() for r in self.liked_rows[:300])

            out += [a for a, _n in c.most_common(8) if a and a not in out]

        return out[:8]

    def artist_found(self, name: str) -> dict | None:
        got = self.dz.found(name)

        if got is None:
            self.dz.lookup(name)
            return None

        return SS.best_artist(got.get("artists") or [], name) or {}

    def my_mixes(self) -> list[dict]:
        """Top picks made here, from what you listen to: On Repeat, a mix per artist you
        play most, and Something New. Nothing from a catalogue that does not know you."""
        out = []
        reps = self.log.top_songs(30, 40)

        if len(reps) >= 5:
            first = reps[0][0]

            out.append({"uri": "mild:mix:repeat", "kind": "playlist", "name": "On Repeat",
                        "sub": "The songs you have played most this month", "art": first.get("art", ""),
                        "label": "From your plays", "colour": self.placeholder("On Repeat").darker(160).name()})

        tops = self.taste()

        for name in tops[:2 if out else 3]:
            a = self.artist_found(name) or {}
            rel = (self.related_of(a["uri"]) or []) if a.get("uri") else []
            with_ = [name] + [r["name"] for r in rel[:2]]

            out.append({"uri": "mild:mix:artist:" + name, "kind": "playlist", "name": f"{name} Mix",
                        "sub": ", ".join(with_) + " and more", "art": a.get("art", ""),
                        "label": "Because you play " + name, "colour": self.placeholder(name).darker(170).name()})

        if tops:
            out.append({"uri": "mild:mix:new", "kind": "playlist", "name": "Something New",
                        "sub": "Artists near " + ", ".join(tops[:2]) + " you have not played", "art": "",
                        "label": "New to you", "colour": self.placeholder("new").darker(170).name()})

        return out[:4]

    def _dz_part(self, key: str, field: str, ask) -> list | None:
        """One Deezer read for a mix: the list held under `key`, [] once it failed, None while asked."""
        got = self.dz.get(key)

        if got is not None:
            return got.get(field) or []

        if self.dz.failed(key):
            return []

        ask()
        return None

    def related_of(self, uri: str) -> list | None:
        """An artist's related artists: from its page when held (four asks), else one ask of their own."""
        page = self.dz.get("artist:" + uri)

        if page is not None:
            return page.get("related") or []

        return self._dz_part("related:" + uri, "related", lambda: self.dz.related(uri))

    def top_of(self, uri: str) -> list | None:
        page = self.dz.get("artist:" + uri)

        if page is not None:
            return page.get("tracks") or []

        return self._dz_part("top:" + uri, "tracks", lambda: self.dz.top(uri))

    def radio_of(self, uri: str) -> list | None:
        return self._dz_part("radio:" + uri, "tracks", lambda: self.dz.radio(uri))

    def mix_waits(self, key: str, waiting: bool) -> bool:
        """Whether a mix still waits for its reads: shown once all are in, or after MIX_PATIENCE with
        what there is, never half-built (a list that grew while you looked at it moved under the mouse)."""
        if key not in self._mix_asked:
            QTimer.singleShot(int(MIX_PATIENCE * 1000) + 100, self.v.update)

        first = self._mix_asked.setdefault(key, time.monotonic())

        return waiting and time.monotonic() - first < MIX_PATIENCE

    def mix_data(self, uri: str) -> dict | None:
        """A mix's songs, put together from the play log and the catalogue; None while it is."""
        key = uri.split("mild:mix:", 1)[-1]
        held = self._mixes.get(key)

        if held is not None:
            return held

        # The same order every time the page is drawn (and all day): an unseeded pick
        # reshuffled the list on every frame while it was being put together.
        rnd = random.Random(f"{key}|{time.strftime('%Y-%m-%d')}")

        if key == "repeat":
            name, sub = "On Repeat", "The songs you have played most this month"
            tracks = [dict(_row_of(r), kind="track") for r, _n in self.log.top_songs(30, 50)]
        elif key.startswith("artist:"):
            name, sub = f"{key[7:]} Mix", f"Your songs by {key[7:]}, and ones like them"
            tracks = self.mix_of_artist(key[7:], rnd)
        elif key == "new":
            name, sub = "Something New", "Artists near yours that you have not played yet"
            tracks = self.mix_of_new(rnd)
        else:
            return None

        if tracks is None:
            return None

        got = self._mixes[key] = {"name": name, "sub": sub, "tracks": tracks, "uri": uri, "mine": False,
                                  "owner": "Mild Lyrics", "total": len(tracks),
                                  "art": tracks[0].get("art", "") if tracks else "", "mix": True}

        return got

    def mix_pick(self, songs: list[dict], name: str, have: set, rnd: random.Random) -> list[dict]:
        """Thirty of `songs` nearest your taste for a mix (`name`: the artist it is of), none of `have`."""
        liked = {AP.title_of(x) + "|" + AP.artist_of(x) for x in self.liked_rows}
        tops = self.log.top_artists(int(self.v.home_look or 30), 20)
        most = max([n for _a, n in tops] or [1])

        return AP.pick(songs, 30, name, have, set(), self.banned_keys(), liked, {AP.norm(a): n / most for a, n in tops},
                       wbw=self.kind_of, prefer_wbw=bool(self.v.home_prefer_wbw), rnd=rnd)

    def mix_of_artist(self, name: str, rnd: random.Random) -> list[dict] | None:
        """Your songs by an artist and ones like them; None while the catalogue is asked."""
        a = self.artist_found(name)

        if a is None:
            return None

        au = a.get("uri") or ""
        radio = self.radio_of(au) if au else []

        if radio is None:                       # the mix's own radio: always waited for
            return None

        # Its radio fused with three related artists' radios: the songs several of them carry
        # lead, and there are enough to fill it (one radio of ~25-40 at two per artist was ~15).
        rel = self.related_of(au) if au else []
        near = [self.radio_of(ra["uri"]) for ra in (rel or [])[:3] if ra.get("uri")]

        if self.mix_waits("artist:" + name, rel is None or any(r is None for r in near)):
            return None

        near = [r for r in near if r]
        pool = AP.fuse([radio] + near, [1.0] + [0.45] * len(near)) if near else radio
        # Yours by them: the most played and the liked, a day's twelve of them in a day's order,
        # so the mix does not open on the same song every time.
        who = AP.norm(name)
        own, have = [], set()

        for t in [dict(_row_of(r), kind="track") for r, _n in self.log.top_songs(365, 200)] + \
                 [dict(x, kind=x.get("kind") or "track") for x in self.liked_rows]:
            ks = AP.keys(t)

            if AP.artist_of(t) == who and not ks & have:
                own.append(t)
                have |= ks

        own = rnd.sample(own[:24], min(12, len(own)))
        fresh = self.mix_pick([dict(t, kind="track") for t in pool], name, have, rnd)
        tracks, i, j = [], 0, 0

        while i < len(own) or j < len(fresh):          # one of yours, then two like them
            if i < len(own):
                tracks.append(own[i])
                i += 1

            tracks += fresh[j:j + 2]
            j += 2

        return tracks

    def mix_of_new(self, rnd: random.Random) -> list[dict] | None:
        """Songs of artists near yours that you have not played; None while the catalogue is asked."""
        # The log keeps names as played ("Beyoncé"), the catalogue's are norm'd ("beyonce"):
        # compared raw, artists you play came back as new.
        heard_a = {AP.norm(x) for x in self.log.heard_artists()} | {AP.artist_of(x) for x in self.liked_rows}
        banned = self.banned_keys()
        score, near_of, waiting = {}, {}, False

        for name in self.taste()[:5]:
            a = self.artist_found(name)

            if a is None:
                waiting = True

                continue

            if not a.get("uri"):
                continue

            rel = self.related_of(a["uri"])

            if rel is None:
                waiting = True

                continue

            rank = 0

            for ra in rel:
                n_ = AP.norm(ra.get("name", ""))

                if not ra.get("uri") or not n_ or n_ in heard_a or f"*|{n_}" in banned:
                    continue

                # Ranked by fusion: an artist near several of yours is nearer your taste than one
                # near only the first (the list was your top artist's neighbours and little else).
                score[ra["uri"]] = score.get(ra["uri"], 0.0) + 1.0 / (AP.RRF_K + rank)

                near_of.setdefault(ra["uri"], name)
                rank += 1

        per = []

        for u in sorted(score, key=lambda u: -score[u])[:24]:
            songs = self.top_of(u)              # one ask each, where the artist page was four

            if songs is None:
                waiting = True

                continue

            per.append([dict(t, kind="track", why=f"Near {near_of[u]}") for t in songs[:3]])

        if self.mix_waits("new", waiting):
            return None

        # Each artist's best song first, then their second: one artist's three did not sit together.
        cands = [s[i] for i in range(3) for s in per if i < len(s)]
        heard = {k for r in self.log.recent(200) for k in AP.keys(r)}

        return self.mix_pick(cands, "", heard, rnd)

    def pick_cards(self, p, x, y, w, picks: list) -> float:
        S = self.S
        cols = {"L": 4, "M": 3, "S": 2, "XS": 1}[self.bp]
        gap = S(20)
        cw = (w - gap * (cols - 1)) / cols
        bot = S(72)

        for i, it in enumerate(picks[:cols]):
            cx = x + i * (cw + gap)

            self.text(p, QRectF(cx, y, cw, S(20)), it.get("label", ""), 13.5, W_.Medium, self.a(0.62))

            r = QRectF(cx, y + S(26), cw, cw + bot)
            col = QColor(it.get("colour") or "#3a2a3a")
            path = QPainterPath()

            path.addRoundedRect(r, S(10), S(10))
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            self.cover(p, QRectF(r.x(), r.y(), cw, cw), it.get("art", ""), 0, it.get("name", ""))

            band = QRectF(r.x(), r.y() + cw, r.width(), bot)

            p.fillRect(band, QColor(col.red(), col.green(), col.blue(), 240))
            self.wrap(p, band.x() + S(16), band.y() + S(12), band.width() - S(32), it.get("sub", ""), 13.5,
                      W_.Medium, self.a(0.92), rows=2, lh=1.3)
            p.restore()
            p.setPen(QPen(self.a(0.16 if self.hot("item", it) else 0.08), 1))
            p.drawRoundedRect(r, S(10), S(10))
            self.hit("item", it, r)

        return y + S(26) + cw + bot

    def np_card(self, p, x, y, w) -> float:
        """The now-playing card with three lines of the lyric and what is up next."""
        S = self.S
        it = self.np_item()
        two = self.bp in ("L", "M")
        h = S(316 if self.bp == "L" else 290)
        r = QRectF(x, y, w, h)

        self.rr(p, r, S(14), self.a(0.06), self.a(0.10))

        lw = w * 0.56 if two else w
        side = h - S(56)
        art = QRectF(r.x() + S(28), r.y() + S(28), side, side)

        self.playing_cover(p, art, it, S(10))

        tx = art.right() + S(28)
        tw = r.x() + lw - tx - S(24)
        ty = art.y()
        who = self.follow_label().replace("Following ", "").replace("Pinned to ", "").upper()

        self.text(p, QRectF(tx, ty, tw, S(20)), f"NOW PLAYING · {who}", 13, W_.Bold, self.a(0.62))
        ty += S(22)

        big = 40 if self.bp == "L" else 32
        name = it["name"] or "Nothing playing"

        while big > 22 and self.fm(big, W_.Black).horizontalAdvance(name) > tw:
            big -= 2

        self.text(p, QRectF(tx, ty, tw, S(big * 1.25)), name, big, W_.Black)
        ty += S(big * 1.25)
        self.text(p, QRectF(tx, ty, tw, S(22)), self.who(it), 15, W_.Medium, self.a(0.62))
        ty += S(34)

        cur, nxt, _f = self.mini_lines()
        prev = self.line_before()
        _acc, light = self.accent()

        self.text(p, QRectF(tx, ty, tw, S(24)), prev, 15, W_.Bold, self.a(0.3))
        self.text(p, QRectF(tx, ty + S(24), tw, S(32)), cur, 22, W_.Black, light)
        self.text(p, QRectF(tx, ty + S(58), tw, S(24)), nxt, 15, W_.Bold, self.a(0.3))

        by = art.bottom() - S(40)
        b = self.button(p, tx, by, "Open lyrics", "lyrics", icon="mic", style="accent")

        if it.get("uri"):
            self.button(p, b.right() + S(8), by, "This song", "act", "this_song")

        if two:
            ux = r.x() + lw

            p.fillRect(QRectF(ux, r.y() + S(16), 1, h - S(32)), self.a(0.08))

            lx, rx = ux + S(24), r.right() - S(24)
            uw = rx - lx

            self.text(p, QRectF(lx, r.y() + S(24), uw, S(28)), "Up next", 19, W_.Black)

            fq = self.fm(14, W_.DemiBold)
            qr = QRectF(rx - fq.horizontalAdvance("Queue"), r.y() + S(24), fq.horizontalAdvance("Queue"), S(28))

            self.text(p, qr, "Queue", 14, W_.DemiBold, self.a(0.95 if self.hot("nav", "queue") else 0.62), elide=False)
            self.hit("nav", "queue", qr)

            fit = max(1, int((r.bottom() - S(16) - (r.y() + S(62))) // S(54)))
            rows, queued = self.upnext(fit)
            yy = r.y() + S(62)

            for q in rows:
                rr = QRectF(lx - S(8), yy, uw + S(16), S(52))

                if self.hot("item", q):
                    self.rr(p, rr, S(8), self.a(0.06))

                self.cover(p, QRectF(lx, rr.y() + S(6), S(40), S(40)), q.get("art", ""), S(6),
                           q.get("name", ""), label=False)

                kl = KIND_LABEL.get(self.kind_of(q) or "", "")
                bw = (self.fm(12.5, W_.DemiBold).horizontalAdvance(kl) + S(26)) if kl else 0
                tw_ = uw - S(52) - bw

                self.text(p, QRectF(lx + S(52), rr.y() + S(5), tw_, S(22)), q.get("name", ""), 15, W_.Bold)
                self.text(p, QRectF(lx + S(52), rr.y() + S(27), tw_, S(20)), self.who(q), 13, W_.Medium,
                          self.a(0.55))
                if kl:
                    self.badge(p, rx, rr.center().y(), kl, right=True)

                self.hit("item", q, rr)
                yy += S(54)

            if queued > fit:
                more = f"+{queued - fit} more"
                mr = QRectF(lx, yy, uw, S(22))

                self.text(p, mr, more, 13.5, W_.DemiBold, self.a(0.55))
                self.hit("nav", "queue", mr)

            if not rows:
                self.text(p, QRectF(lx, yy, uw, S(24)), "Nothing queued", 14, W_.Medium, self.a(0.55))

        return r.bottom()

    def line_before(self) -> str:
        """The lead line sung before the current one."""
        now, before = (self.mini_state() or (None,))[0], ""

        for ln in self.mini_leads():
            if ln is now:
                return before

            before = ln.get("text", "")

        return ""

    def upnext(self, n: int) -> tuple[list[dict], int]:
        """The next songs queued, `n` at most, and how many there are."""
        if self.player.active and not self.queue_there():
            at = self.player.idx + 1

            return [self.local_item(t) for t in self.player.queue[at:at + n]], max(0, len(self.player.queue) - at)

        if time.monotonic() - getattr(self.v, "queue_at", 0) > 20:
            self.v.fetcher.request_queue()

            self.v.queue_at = time.monotonic()

        items = self.v.queue_items or []

        return [dict(r, kind="track", name=r.get("name", "")) for r in items[:n]], len(items)

    def mini_list(self, p, x, y, w, title: str, note: str, rows: list, numbers: bool, see: str) -> float:
        S = self.S
        top = y

        y += S(18)
        self.text(p, QRectF(x + S(20), y, w - S(40), S(28)), title, 19, W_.Black)
        self.text(p, QRectF(x + S(20), y, w - S(40), S(28)), note, 13.5, W_.Medium, self.a(0.55),
                  Qt.AlignmentFlag.AlignRight)
        y += S(40)
        if not rows:
            y += self.wrap(p, x + S(20), y, w - S(40), "Nothing here yet." if see != "lyrics" else
                           "Word-by-word TTMLs you save or make land here.", 14, W_.Medium, self.a(0.55))

        for i, r in enumerate(rows):
            rr = QRectF(x + S(10), y, w - S(20), S(52))

            if not self.vis(rr):
                y += S(54)
                continue

            if self.hot("item", r):
                self.rr(p, rr, S(8), self.a(0.06))

            cx = rr.x() + S(8)

            if numbers:
                self.text(p, QRectF(cx, rr.y(), S(24), rr.height()), str(i + 1), 14.5, W_.DemiBold, self.a(0.55))
                cx += S(28)

            self.cover(p, QRectF(cx, rr.y() + S(6), S(40), S(40)), r.get("art", ""), S(6), r.get("name", ""),
                       label=False)
            cx += S(52)

            chip = r.get("_chip") or KIND_LABEL.get(self.kind_of(r) or "", "")
            cw_ = self.fm(12.5, W_.DemiBold).horizontalAdvance(chip) + S(30) if chip else 0

            self.text(p, QRectF(cx, rr.y() + S(5), rr.right() - cx - cw_, S(22)), r.get("name", ""), 15, W_.Bold)
            self.text(p, QRectF(cx, rr.y() + S(27), rr.right() - cx - cw_, S(20)), self.who(r), 13,
                      W_.Medium, self.a(0.55))
            if chip:
                self.badge(p, rr.right() - S(8), rr.center().y(), chip, right=True)

            self.hit("item", r, rr)
            y += S(54)

        y += S(14)
        self.rr(p, QRectF(x, top, w, y - top), S(14), self.a(0.04), self.a(0.10))
        return y

    # ------------------------------------------------------- suggestions
    def recs_empty(self, mode: str) -> str:
        if mode == "history" and not self.log.load():
            if self.online and not (self.v.discover or {}).get("songs") and not self.v.discover_at:
                return "Looking for songs…"

            return "Nothing logged yet. Play a few songs and this fills in from what you listen to."

        return "Looking for songs…"

    def build_recs(self) -> None:
        """Suggestions for the current mode, from the play log and the catalogue's artist pages
        (Spotify's, else Deezer's)."""
        v, mode = self.v, self.v.home_mode
        now = time.monotonic()

        if now - self._recs_at.get(mode, -1e9) < 30 and self._recs.get(mode):
            return

        self._recs_at[mode] = now
        hidden = self.hidden()
        hidden_a = self.hidden_artists()
        skips = self.log.skipped() if v.home_drop_skips else set()
        heard = self.log.heard()
        meta = v.clock.meta or {}
        playing = (AP.norm(meta.get("title", "")), AP.norm((meta.get("artist") or "").split(",")[0]))
        out: list[dict] = []
        seen = set()

        def add(t: dict, why: str) -> None:
            key = (t.get("name", "").lower() + "|" + t.get("sub", "").lower())

            if (key in seen or key in hidden or key in skips or not t.get("uri") or AP.artist_of(t) in hidden_a
                    or t.get("uri") == f"spotify:track:{v.clock.tid}"
                    or (AP.norm(t.get("name", "")), AP.artist_of(t)) == playing):
                return

            if not v.home_unplayed and key not in heard:
                return

            seen.add(key)
            out.append(dict(t, kind="track", why=why))

        if mode == "history":
            note = self.recs_history(add, out)
        elif mode == "song":
            note = self.recs_song(add)
        else:
            note = self.recs_new(add)

        if v.home_prefer_wbw:
            out.sort(key=lambda t: 0 if self.kind_of(t) in ("w", None) else 1)

        self._recs[mode] = out[:12]
        self._recs_note[mode] = note

        if not out:
            self._recs_at[mode] = now - 25

    def artist_read(self, uri: str) -> dict | None:
        """An artist's page as read, asked for behind any page being waited on when it was not yet."""
        src = self.src(uri)
        got = src.get("artist:" + uri)

        if got is None:
            src.artist(uri, first=False)

        return got

    def recs_history(self, add, out: list[dict]) -> str:
        """From the artists played most: add(song, why) for each, two of an artist at most in `out`.
        Returns the shelf's note."""
        v, look = self.v, int(self.v.home_look or 30)
        heard = self.log.heard()
        tops = self.log.top_artists(look, 5)

        if not tops:
            d = v.discover or {}
            seed = d.get("seed") or ""
            note = ("From Spotify’s play history, while this computer’s own log fills up"
                    + (f" · because you played {seed}" if seed else ""))

            for t in d.get("songs") or []:
                add(dict(t, artists=[]), f"Because you played {seed}" if seed else "From your history")

            return note

        recent = {(r.get("title", "").lower() + "|" + r.get("artist", "").lower()) for r in self.log.since(3)}
        note = (f"From {look} days of plays and skips. Most played: "
                + ", ".join(a for a, _n in tops[:3]))
        uris = self.artist_uris()

        for name, n in tops:
            uri = self.artist_uri(name, uris)
            got = self.artist_read(uri) if uri else None
            days = self.log.days_played(name, 14)

            for t in (got or {}).get("tracks", [])[:6]:
                k = t["name"].lower() + "|" + t["sub"].lower()

                if k in recent:
                    continue

                pl = self.log.plays_of(t["name"], name, look, line=t.get("sub") or name)
                why = (f"{name} · {n} plays in {look} days" if not pl else
                       f"{name} · played on {days} of the last 14 days" if days > 2 else
                       f"{name} · {pl} plays, no skips")

                if k not in heard:
                    why = f"{name} · not played yet"

                add(t, why)
                if sum(1 for o in out if o["sub"].startswith(name)) >= 2:
                    break

        for name, _n in tops[:3]:
            uri = self.artist_uri(name, uris)
            got = self.src(uri).get("artist:" + uri) if uri else None

            for rel in (got or {}).get("related", [])[:2]:
                rg = self.artist_read(rel["uri"])

                for t in (rg or {}).get("tracks", [])[:1]:
                    add(t, f"Spotify’s pick near {name}" if self.online else f"Near {name}")

        return note

    def recs_song(self, add) -> str:
        """From the playing song's artists and the ones near them."""
        v = self.v
        meta = v.clock.meta or {}
        title = meta.get("title", "this song")
        note = f"Like {title} — from the playing song only"
        names = [a for a in meta.get("artists") or [] if a] or credit_names(meta.get("artist") or "")
        sugg = v.suggest if self.online and suggest_fits(v.suggest, names) else None

        if not sugg:
            # without Spotify, or Spotify's own player on another song: the credited artists' pages
            uris = self.artist_uris()
            pages = [self.artist_read(u) for u in (self.artist_uri(n, uris) for n in names[:3]) if u]
            sugg = {"top": [t for g in pages for t in (g or {}).get("tracks", [])[:5]],
                    "related": [r for g in pages for r in (g or {}).get("related", [])[:4]][:4]}

        for t in sugg.get("top") or []:
            add(dict(t, artists=[]) if sugg is v.suggest else t, "Same artist")

        for rel in (sugg.get("related") or [])[:4]:
            rg = self.artist_read(rel["uri"])

            for t in (rg or {}).get("tracks", [])[:2]:
                add(t, f"Similar to {title}")

        return note

    def recs_new(self, add) -> str:
        """From artists near the ones played most, never played themselves."""
        heard_a = self.log.heard_artists()
        tops = self.log.top_artists(int(self.v.home_look or 30), 4) or []
        uris = self.artist_uris()

        for name, _n in tops:
            uri = self.artist_uri(name, uris)
            got = self.artist_read(uri) if uri else None

            for rel in (got or {}).get("related", [])[:4]:
                if rel["name"].lower() in heard_a:
                    continue

                rg = self.artist_read(rel["uri"])

                for t in (rg or {}).get("tracks", [])[:1]:
                    add(t, f"New to you · near {name}")

        if not tops:
            for t in (self.v.discover or {}).get("songs") or []:
                if t.get("sub", "").lower() not in heard_a:
                    add(dict(t, artists=[]), "New to you")

        return "Artists you have not played, near your taste"

    def artist_uris(self) -> dict[str, str]:
        """Artist name -> Spotify uri, from what is known: liked songs, the feed, Spotify's history."""
        liked, followed = self.liked_rows, self.spot.get("artists")

        def make() -> dict[str, str]:
            out = {}

            for r in liked:
                for a in r.get("artists") or []:
                    if a.get("uri"):
                        out.setdefault(a["name"].lower(), a["uri"])

            for a in followed or []:
                out.setdefault(a.get("name", "").lower(), a.get("uri", ""))

            return out

        return self.made("artist uris", (liked, followed, len(followed or ())), make)

    def artist_face(self, name: str, known: dict) -> tuple[str, str]:
        """(uri, picture) for an artist known only by name: Deezer's picture (see SS.Faces);
        with Spotify up, its page where the uri is `known`, else found by name on a click."""
        f = self.faces.get(name) or {}
        uri = (known.get(name.lower(), "") if self.online else f.get("uri", ""))

        return uri, f.get("art", "")

    def artist_uri(self, name: str, known: dict) -> str:
        """An artist's uri by name: from what is known, else the catalogue's search (asked once)."""
        uri = known.get(name.lower())

        if uri and (self.online or not uri.startswith("spotify:")):     # Spotify's pages need Spotify
            return uri

        got = self.cat.found(name)

        if got is None:
            self.cat.lookup(name)
            return ""

        a = SS.best_artist(got.get("artists") or [], name)

        return a["uri"] if a else ""

    def recents(self, n: int) -> list[dict]:
        """The last `n` songs played, each once: this log's, then Spotify's own history."""
        theirs = self.v.recents_tracks

        return self.made("recents", (n, theirs, len(theirs or ()), *self.heard_key()),
                         lambda: self._recents(n, theirs or []))

    def _recents(self, n: int, theirs: list) -> list[dict]:
        rows, seen = [], set()

        for r in self.log.recent(80):
            r = self.local_history(r)
            k = (r.get("title", "") + "|" + r.get("artist", "")).lower()

            if k in seen:
                continue

            seen.add(k)
            rows.append(_row_of(r))
            if len(rows) >= n:
                return rows

        for t in theirs:
            k = (t.get("name", "") + "|" + t.get("sub", "")).lower()

            if k in seen:
                continue

            seen.add(k)
            rows.append(dict(t, kind="track", artists=[]))
            if len(rows) >= n:
                break

        return rows

    def rediscover(self) -> list[tuple[str, str, list[dict]]]:
        """The play log's own shelves as (title, note, rows): around this date before, and
        songs played a lot and then not at all."""
        v = self.v

        if not (v.home_shelf_then or v.home_shelf_faded):
            return []

        key = (*self.heard_key(), time.strftime("%Y-%m-%d"), v.home_shelf_then, v.home_shelf_faded)

        return self.made("rediscover", key, self._rediscover)

    def _rediscover(self) -> list[tuple[str, str, list[dict]]]:
        v, rows, out = self.v, self.log.load(), []
        ago, then = PLG.on_this_day(rows) if v.home_shelf_then else ("", [])

        if then:
            out.append(("On this day", f"What you played around this date {ago}",
                        [_row_of(self.local_history(r)) for r in then]))

        gone = PLG.faded(rows) if v.home_shelf_faded else []

        if len(gone) >= 3:
            out.append(("Rediscover", "Played a lot, then not for two months",
                        [_row_of(self.local_history(r)) for r in gone]))

        return out

    def chart_rows(self, which: str) -> list[dict] | None:
        cat = self.cat
        got = cat.get("pl:" + cat.chart_uri(which))

        if got is None:
            cat.chart(which)
            return None

        uri = got.get("uri", "")

        return self.made("chart", (which, got), lambda: self._numbered(
            [dict(t, kind="track", _ctx=uri, _x=[t.get("album", "")]) for t in got.get("tracks") or []]))

    def wbw_rows(self) -> list[dict]:
        files = self.lyric_files()

        return self.made("wbw", (files,), lambda: [dict(r, _chip=r["_x"][0]) for r in files if r.get("_k") == "w"])
