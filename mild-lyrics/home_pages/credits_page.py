"""Who made a song, and what else they made."""

from __future__ import annotations

import threading

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor

import lyric_doc as SL
from music import credits as CR, releases as RL
from .common import credit_names, initials, INK, join_names, W_


class CreditsPage:
    """Who made a song, and what else they made."""

    # ------------------------------------------------------------ credits
    def _ask(self, wk: str, key: str, work) -> None:
        """An answer for self.words[wk]: the kept one, else `work()` on a thread (kept when it answers)."""
        known, got = self.credits_kept.get(key)
        part = known and bool((got or {}).get("partial"))   # a source was down: asked again, once a session

        if known and (not part or self.offline):
            self.words[wk] = {"got": got}

            return

        if self.offline:
            self.words[wk] = {"got": None, "offline": True}

            return

        self.words[wk] = None

        def run():
            try:
                new = work()

                self.credits_kept.put(key, new)
                self.words_ready.emit(wk, {"got": new})
            except Exception as e:                          # noqa: BLE001  asked again next session
                self.words_ready.emit(wk, {"got": got if part else None, "error": str(e)[:120]})

        threading.Thread(target=run, daemon=True, name="credits").start()

    def releases_of(self, arg: dict) -> dict | None:
        """The single, albums and EPs a song is on (releases.of), kept like its credits; None while asked."""
        title = arg.get("name") or arg.get("title") or ""
        names = credit_names(arg.get("sub") or arg.get("artist") or "") or [""]
        lead, others = names[0], [n for n in names[1:] if n]
        isrc = arg.get("isrc") or ""
        # rel4: a single apart from its album of the same name, and the song's genre
        # rel3: a song's guests are part of it (Barely Breathing alone showed its feat. single's cover)
        # rel5: everything it is on, compilations and the rest under "more"
        song = CR.song_key(title, ", ".join([lead] + others), isrc)
        # rel6: editions Deezer's field search misses, and songs whose upload is another length
        # rel7: which of them are others' compilations (RL.past_set)
        key = "rel7|" + song

        if self.offline and not self.credits_kept.get(key)[0]:      # asked before: better than nothing
            key = next((k + song for k in ("rel6|", "rel5|", "rel4|") if self.credits_kept.get(k + song)[0]), key)

        wk = "releases|" + key

        if wk not in self.words and title:
            secs = (arg.get("ms") or 0) / 1000.0

            self._ask(wk, key, lambda: RL.of(title, lead, isrc, secs, others=others))

        return RL.own_single((self.words.get(wk) or {}).get("got"), title)

    def song_day(self, arg: dict, rels: dict | None) -> str:
        """The day a song first came out ("2023-05-11", or "2003" where only the year is known):
        releases_of's, else its album's as the catalogue already holds it; "" until one says."""
        if (rels or {}).get("date"):
            return str(rels["date"])

        u = arg.get("album_uri") or ""
        alb = (self.src(u).get("album:" + u) if u else None) or {}

        return str(alb.get("date") or alb.get("year") or "")

    def credits_of(self, arg: dict, cur: bool) -> tuple[dict | None, bool]:
        """(a song's credits or None, still asking): Apple Music's or MusicBrainz's, and until or unless it
        answers, the writers the playing song's own lyric file names."""
        title = arg.get("name") or arg.get("title") or ""
        lead = (credit_names(arg.get("sub") or arg.get("artist") or "") or [""])[0]
        isrc = arg.get("isrc") or ""
        key = CR.song_key(title, lead, isrc)
        wk = "credits|" + key

        if wk not in self.words and title:
            secs = (arg.get("ms") or 0) / 1000.0

            self._ask(wk, key, lambda: CR.best(title, lead, isrc, secs))

        w = self.words.get(wk)
        got = CR.named((w or {}).get("got"))

        if got is None and cur:
            body = self.v.body
            got = self.made("doc credits", (body,), lambda: CR.from_doc(SL.payload(body or {})))

        return got, wk in self.words and w is None

    CREDIT_PARTS = {"Performed by": "Performing Artists", "Written by": "Composition & Lyrics",
                    "Produced by": "Production & Engineering", "Mixed and engineered by": "Production & Engineering"}

    CREDIT_ROLE = {"Written by": "Songwriter", "Produced by": "Producer", "Mixed and engineered by": "Engineer"}

    def song_credits(self, p, x, y, w, arg: dict, cur: bool) -> float:
        """Who wrote, played and produced it, Apple Music's way: a part each (Performing Artists,
        Composition & Lyrics, Production & Engineering), the people in a grid of round faces,
        each a link to what else they wrote. Returns the y below."""
        S = self.S
        got, asking = self.credits_of(arg, cur)

        if got is None and not asking:
            return y

        parts: dict[str, list] = {}

        for label, people in (got or {}).get("groups") or []:
            part = self.CREDIT_PARTS.get(label, label)

            for person in people:
                role = person.get("role") or self.CREDIT_ROLE.get(label, "")

                parts.setdefault(part, []).append((person, role))

        order = ["Performing Artists", "Composition & Lyrics", "Production & Engineering"]
        names = sorted(parts, key=lambda k: order.index(k) if k in order else len(order))

        if not names:
            cx, cw, cy, ly = self.section(p, x, y, w, "Credits")

            self.text(p, QRectF(cx, cy, cw, S(28)), "Asking for credits…", 15, W_.Medium, self.a(0.55))
            return max(cy + S(28), ly) + S(24)

        for part in names:
            people = parts[part]
            # a click on the part's name copies everyone in it, "A, B & C"
            every = join_names(list(dict.fromkeys(pe.get("name", "") for pe, _r in people)))
            cx, cw, cy, ly = self.section(p, x, y, w, part, copy=every)
            cols = 3 if cw > S(720) else 2 if cw > S(380) else 1
            gap = S(16)
            cell = (cw - gap * (cols - 1)) / cols
            ch = S(68)

            for i, (person, role) in enumerate(people):
                r, c = divmod(i, cols)
                # one box per person and part: the same name in two parts lit both, and the hover
                # was flush right but padded left and up
                box = QRectF(cx + c * (cell + gap) - S(8), cy + r * ch - S(6), cell + S(16), ch - S(4))
                pay = dict(person, _i=f"{part}|{i}", role=role)

                if not self.vis(box):
                    continue

                hot = self.hot("credit", pay)

                if hot:
                    self.rr(p, box, S(10), self.a(0.07))

                av = QRectF(box.x() + S(8), box.center().y() - S(22), S(44), S(44))

                self.cover(p, av, person.get("art", ""), 0, person.get("name", ""), round_=True, label=False)

                ini = initials(person.get("name") or "")

                if not person.get("art"):
                    self.text(p, av, ini, 15, W_.Black, QColor(30, 18, 24), Qt.AlignmentFlag.AlignHCenter)

                tx = av.right() + S(12)
                tw_ = box.right() - tx - S(8)
                ty_ = box.center().y() - (S(21) if role else S(11))

                self.text(p, QRectF(tx, ty_, tw_, S(22)), person.get("name", ""), 15,
                          W_.DemiBold, self.tint_now[1] if hot else INK)
                if role:
                    self.text(p, QRectF(tx, ty_ + S(22), tw_, S(20)), role, 13, W_.Medium, self.a(0.55))

                self.hit("credit", pay, box)

            rows = (len(people) + cols - 1) // cols
            y = max(cy + rows * ch, ly) + S(18)

        if got and got.get("from"):                 # where they all came from: once, under them all
            self.text(p, QRectF(x, y, w, S(20)), f"Credits from {got['from']}", 12.5, W_.Medium, self.a(0.4))
            y += S(26)

        return y + S(6)

    def page_credit(self, p, x, y, w, L) -> float:
        """One writer or producer, opened from a song's credits: their face and name as an artist
        page has them, then the songs MusicBrainz says they wrote, each played by name."""
        S = self.S
        arg = self.arg or {}
        name, mbid = arg.get("name", ""), arg.get("id", "")
        key = "p|" + (mbid or name.lower())
        wk = "person|" + key

        if wk not in self.words:
            self._ask(wk, key, lambda: CR.person(name, mbid))

        w_ = self.words.get(wk)
        got = (w_ or {}).get("got")
        songs = (got or {}).get("songs") or []
        art = arg.get("art", "")
        tint = self.art_tint(art) if art else self.accent()
        self.tint_now = tint
        y0, y = y, y + S(58)

        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)

        side = S({"L": 150, "M": 130, "S": 104, "XS": 84}[self.bp])
        av = QRectF(x, y, side, side)

        self.cover(p, av, art, 0, name, round_=True, label=False)
        if not art:
            ini = initials(name or "")

            self.text(p, av, ini, side / self.u * 0.3, W_.Black, QColor(30, 18, 24), Qt.AlignmentFlag.AlignHCenter)

        tx = av.right() + S(28 if self.bp in ("L", "M") else 18)
        tw = x + w - tx
        role = arg.get("role", "")
        big = {"L": 44, "M": 38, "S": 30, "XS": 24}[self.bp]
        fm = self.fm(big, W_.Black)
        shown = (got or {}).get("name") or name

        while big > 20 and fm.horizontalAdvance(shown) > tw:
            big -= 2

            fm = self.fm(big, W_.Black)

        block = (S(20) if role else 0) + S(big * 1.25) + S(22)
        ty = y + (side - block) / 2

        if role:
            self.text(p, QRectF(tx, ty, tw, S(20)), role.upper(), 12.5, W_.Bold, self.a(0.55))
            ty += S(20)

        self.text(p, QRectF(tx, ty, tw, S(big * 1.25)), shown, big, W_.Black)
        ty += S(big * 1.25)

        said = (f"{len(songs)} song{'s' if len(songs) != 1 else ''} written · from MusicBrainz" if songs else
                "Asking MusicBrainz…" if w_ is None else "")

        self.text(p, QRectF(tx, ty, tw, S(22)), said, 14, W_.Medium, tint[1])

        y = av.bottom() + S(36)

        if w_ is None:
            return y

        if not songs:
            return self.empty(p, x, y, w, "You're offline." if w_.get("offline") else
                              "MusicBrainz could not be asked just now." if w_.get("error") else
                              f"MusicBrainz lists no songs written by {name}.")

        y = self.head(p, x, y, w, "Songs they wrote")
        rh = S(56)

        for n, s_ in enumerate(songs):
            row = {"kind": "song", "name": s_["name"], "sub": s_["sub"], "_n": n + 1}
            rr = QRectF(x, y, w, rh)

            if n:
                p.fillRect(QRectF(x + S(44), y, w - S(44), 1), self.a(0.08))

            if self.vis(rr):
                hot = self.hot("item", row)

                if hot:
                    self.rr(p, rr.adjusted(0, S(2), 0, -S(2)), S(8), self.a(0.06))
                    self.icon(p, "play", QRectF(x + S(14), rr.center().y() - S(7), S(13), S(14)), INK)
                else:
                    self.text(p, QRectF(x + S(6), y, S(32), rh), str(n + 1), 14.5, W_.DemiBold, self.a(0.5),
                              Qt.AlignmentFlag.AlignHCenter)

                cx = x + S(52)

                self.text(p, QRectF(cx, y + S(8), w - cx + x - S(12), S(22)), s_["name"], 15.5, W_.Bold)

                others = s_.get("with") or []
                sub = " · ".join(b for b in (s_.get("sub", ""), ("with " + join_names(others[:4]) +
                                                                  (" and others" if len(others) > 4 else ""))
                                             if others else "written alone") if b)

                self.text(p, QRectF(cx, y + S(30), w - cx + x - S(12), S(20)), sub, 13.5, W_.Medium, self.a(0.55))
                self.hit("item", row, rr)

            y += rh

        return y + S(12)
