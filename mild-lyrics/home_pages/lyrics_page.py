"""Every source's lyrics for a song, side by side."""

from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor

from .common import DARK, INK, W_, words_key


class LyricsPage:
    """Every source's lyrics for a song, side by side."""

    def pick_ids(self, tid: str, arg: dict) -> list[str]:
        """The ids a source picked for this song is kept under. A song on this computer plays
        under its own id, and its page may have looked it up under its Spotify one."""
        ids = [tid]

        if arg.get("path"):
            import local_player as LP
            import lyric_sources as LS

            t = self.player.seen(self.stream_of(arg))

            ids += [t.get("tid") or LP._key(t.get("title", ""), t.get("artist", "")), LS.spotify_id_known(tid)]

        return list(dict.fromkeys(i for i in ids if i))

    def src_rows(self, tid) -> list:
        """The song's sources as song_sources lists them ([] before its lyrics were looked for)."""
        arg = self.arg or {}
        got = self.words.get(words_key(arg)) or {}

        try:
            return self.v.source_rows_for_home(tid, arg.get("path") or "", got.get("source") or "") if tid != "" else []
        except Exception:                                   # noqa: BLE001
            return []

    def kept_src_rows(self, tid) -> list:
        """src_rows for a page being drawn: they read the song's record off the disk, so they are
        looked at once a second, and at once when its lyrics or its pick change (click_page)."""
        arg, v = self.arg or {}, self.v
        got = self.words.get(words_key(arg))

        return self.made("sources", (tid, arg.get("uri", ""), arg.get("path", ""), got, v.clock.tid, v.body, v.source,
                                     int(time.monotonic())), lambda: self.src_rows(tid))

    def src_tall(self, r: dict) -> float:
        """One source's row: two lines once it was asked, one before."""
        return self.S(56) if r.get("on") or r.get("kind") else self.S(40)

    def song_sources(self, p, x, y, w, tid, shown=None, real: str = "", bare: bool = False, rows=None,
                     clip: QRectF | None = None, scroll: float = 0.0) -> float:
        """Where the lyrics came from, what every other source asked had (its sync), and the
        sources not asked yet. A click on one fetches and shows its lyrics in the Lyrics card,
        to compare (`shown`); Use makes the one shown this song's source (`real`: its track id).
        `clip`: the rows show only in it, moved up by `scroll` (the song page's box)."""
        S = self.S
        real = real or tid or ""

        if rows is None:
            rows = self.kept_src_rows(tid)

        tall = self.src_tall
        h = S(72) + (sum(tall(r) for r in rows) if rows else S(56)) + S(10)

        if bare:            # a part of the song page (section): no box, no title of its own
            x, w, y = x - S(24), w + S(24), y - S(34)

            h -= S(34)
        else:
            self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
            self.text(p, QRectF(x + S(24), y + S(20), S(120), S(28)), "Sources", 19, W_.Black)

        if rows and real and any(r.get("picked") for r in rows):
            fm = self.fm(13, W_.Bold)
            say = "your pick · back to auto"
            ar = QRectF(x + w - S(24) - fm.horizontalAdvance(say), y + (S(30) if bare else S(24)),
                        fm.horizontalAdvance(say), S(22))

            self.text(p, ar, say, 13, W_.Bold, self.a(0.8 if self.hot("src_auto", real) else 0.5),
                      Qt.AlignmentFlag.AlignRight, elide=False)
            self.hit("src_auto", real, ar.adjusted(-S(6), -S(4), S(6), S(4)))
        elif rows and not bare:
            self.text(p, QRectF(x + S(120), y + S(24), w - S(144), S(22)), "click one to compare", 13,
                      W_.Medium, self.a(0.45), Qt.AlignmentFlag.AlignRight)

        yy = y + S(62) - scroll

        if clip is not None:
            p.save()
            p.setClipRect(clip, Qt.ClipOperation.IntersectClip)

            was, self._hit_clip = self._hit_clip, clip.intersected(self.content)

        if not rows:
            self.wrap(p, x + S(24), yy, w - S(48), "Shows once this song's lyrics have been looked for.",
                      14, W_.Medium, self.a(0.55))

        good = {"syllable": INK, "line": self.a(0.8)}

        for r in rows:
            rh = tall(r)
            row = QRectF(x + S(10), yy - S(6), w - S(20), rh - S(2))

            if not self.vis(row) or (clip is not None and not row.intersects(clip)):
                yy += rh
                continue

            on_show = r["key"] == shown if shown else bool(r.get("on"))

            if on_show or self.hot("src_pick", (r["key"], r["name"], bool(r.get("on")))):
                self.rr(p, row, S(9), self.a(0.08 if on_show else 0.05))

            self.hit("src_pick", (r["key"], r["name"], bool(r.get("on"))), row)

            badge = ("Showing" if shown and r["key"] == shown and not r.get("on") else
                     "In use" if r.get("on") else "")
            got = self.words.get(f"src|{real}|{r['key']}") if real and badge == "Showing" else None
            # it had a sync when asked, or what it has is on screen: it can be the one
            usable = bool(real) and not r.get("on") and (bool(got and got.get("lines"))
                                                        or r.get("kind") in ("syllable", "line"))
            room = S(72) if usable and badge else 0

            if rh < S(56):                                  # not asked yet: one line
                self.text(p, QRectF(x + S(24), yy, w - S(160) - room, S(28)), r["name"], 14.5, W_.Bold,
                          self.a(0.6))
                if not badge:
                    self.text(p, QRectF(x + S(24), yy, w - S(48), S(28)), "Fetch", 13, W_.Bold,
                              self.a(0.75 if self.hot("src_pick", (r["key"], r["name"], False)) else 0.4),
                              Qt.AlignmentFlag.AlignRight)
            else:
                self.text(p, QRectF(x + S(24), yy, w - S(140) - room, S(24)), r["name"], 15.5, W_.Bold,
                          INK if r.get("on") or r.get("kind") in ("syllable", "line") else self.a(0.6))
                self.text(p, QRectF(x + S(24), yy + S(23), w - S(140) - room, S(20)), r["note"], 13, W_.Medium,
                          good.get(r.get("kind"), self.a(0.45)) if not r.get("on") else self.a(0.62))

            if badge == "In use":
                b_ = QRectF(x + w - S(20) - S(76), yy + S(6), S(76), S(30))

                self.rr(p, b_, S(8), INK)
                self.text(p, b_, "In use", 14, W_.Bold, DARK, Qt.AlignmentFlag.AlignHCenter)
            elif badge:
                b_ = QRectF(x + w - S(20) - S(92), yy + (S(6) if rh >= S(56) else S(-1)), S(92), S(30))

                self.rr(p, b_, S(8), None, self.a(0.5))
                self.text(p, b_, "Showing", 14, W_.Bold, INK, Qt.AlignmentFlag.AlignHCenter)

            if usable:
                use = (real, r["key"], r["name"])
                u_ = QRectF((b_.x() - S(8) if badge else x + w - S(20)) - S(64), b_.y() if badge else yy + S(6), S(64), S(30))

                self.rr(p, u_, S(8), QColor(255, 255, 255) if self.hot("src_use", use) else INK)
                self.text(p, u_, "Use", 14, W_.Bold, DARK, Qt.AlignmentFlag.AlignHCenter)
                self.hit("src_use", use, u_)

            yy += rh

        if clip is not None:
            self._hit_clip = was

            p.restore()

        return h

    def page_words(self, p, x, y, w, L) -> float:
        """A song's lyrics read through, for a song that is not playing."""
        S = self.S
        arg = self.arg or {}
        y = self.backlink(p, x, y)
        key = words_key(arg)
        got = self.words.get(key)
        side = S(96)

        self.cover(p, QRectF(x, y, side, side), arg.get("art", ""), S(8), arg.get("name", ""))

        tx = x + side + S(20)

        self.text(p, QRectF(tx, y + S(4), w - side, S(20)), "LYRICS", 13, W_.Bold, self.a(0.62))
        self.text(p, QRectF(tx, y + S(22), w - side - S(20), S(40)), arg.get("name", ""), 30, W_.Black)

        src = (got or {}).get("source", "")
        label = {"spicy": "Spicy Lyrics", "apple": "Apple Music"}.get(src, src)

        self.text(p, QRectF(tx, y + S(62), w - side - S(20), S(22)),
                  " · ".join(b for b in (arg.get("sub", ""), label) if b), 15, W_.Medium, self.a(0.62))

        by = y + side + S(18)
        b = self.button(p, x, by, "Play", "play_item", arg, icon="play", style="primary")

        if self.other_player(arg):
            lbl, ic, act = self.other_player(arg)

            self.button(p, b.right() + S(8), by, lbl, "ctxdo", (act, arg), icon=ic)

        y = by + S(64)

        if got is None:
            return self.empty(p, x, y, w, "Looking for its lyrics…")

        tid = got.get("tid", "")
        two = self.bp in ("L", "M")
        rw = min(S(380), w * 0.38) if two else w
        lw = w - rw - S(32) if two else w
        side = y

        if tid:                                       # every source, to compare with the one picked
            if two:
                side = y + self.song_sources(p, x + lw + S(32), y, rw, tid, (self.src_show.get(key) or (None,))[0])
            else:
                y += self.song_sources(p, x, y, w, tid, (self.src_show.get(key) or (None,))[0]) + S(24)

        lines = got.get("lines") or []
        shown = self.src_show.get(key)

        if shown and tid:
            k = f"src|{tid}|{shown[0]}"

            if k not in self.words:
                self.fetch_source(arg, tid, shown[0], False)

            alt = self.words.get(k)

            if alt is None:
                return max(side, self.empty(p, x, y, lw, f"Asking {shown[1]}…"))

            lines = alt.get("lines") or []

            if not lines:
                return max(side, self.empty(p, x, y, lw, self.none_of(shown[1])))

        if not lines:
            return max(side, self.empty(p, x, y, lw, self.no_words() if not got.get("error")
                                        else f"Could not look: {got['error']}"))

        _acc, light = self.accent()

        for ln in lines:
            t = (ln.get("text") or "").strip()

            if not t or ln.get("credits"):
                continue

            bg = bool(ln.get("background"))
            px = 17 if bg else 26
            duet = bool(ln.get("opposite"))         # the second voice on the other side, as the lyrics view has it
            h = self.wrap(p, x + (S(18) if bg != duet else 0), y, lw - S(18), t, px, W_.Bold if bg else W_.Black,
                          self.a(0.55) if bg else self.a(0.88), rows=4, lh=1.25,
                          align=Qt.AlignmentFlag.AlignRight if duet else Qt.AlignmentFlag.AlignLeft)

            y += h + (S(4) if bg else S(14))

        return max(side, y + S(20))
