"""The page's frame: sidebar, toolbar and the bar at the foot."""

from __future__ import annotations

import os
import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient,
)

import stream_source as SS
from drawing import home_icons as IC
from music import play_log as PLG
from sound import seek_wave as SW, sing as SG
from viewer.home_settings import LIB_NAV, NET_NAV, SPACES, TOP_NAV
from .common import BASE, fmt_ms, INK, LP_hex, shade, W_


class Frame:
    """The page's frame: sidebar, toolbar and the bar at the foot."""

    # -------------------------------------------------------------- frame
    def paint(self, p: QPainter, W: int, H: int) -> None:
        L = self.lay(W, H)
        self.hits = []
        self.drops = []
        self._tables = []
        self.scrollers = []

        self.paint_ground(p, W, H)

        c = self.content

        p.save()
        p.setClipRect(c)

        y0 = c.y() + L["py"] - self.v.browse_scroll
        h = self.paint_page(p, c.x() + L["px"], y0, c.width() - 2 * L["px"], L)

        p.restore()

        # clicked where it shows: a tile scrolled under the toolbar's empty space is not hit through it
        self.hits = [(k, pl, r.intersected(c)) for k, pl, r in self.hits if r.intersects(c)]
        self.drops = [(d, r.intersected(c)) for d, r in self.drops if r.intersects(c)]
        self.v.content_h_browse = max(0.0, h + L["py"] * 2 - c.height())

        self.paint_side(p, L)
        if L["top"]:
            self.paint_toolbar(p, L)

        if L["bar"]:
            self.paint_bar(p, L)

        if self.popover:
            self.paint_popover(p, L)

        if self.ctx:
            self.paint_ctx(p, L)

        if self.drag and self.drag.get("live"):
            self.paint_drag(p)

        self.paint_tip(p)
        self.paint_note(p, L)
        if self.ob_step is not None and not self.ob_alone:
            self.paint_onboarding(p, L)

    def paint_ground(self, p: QPainter, W: int, H: int) -> None:
        """The base colour and, when on, a wash of the cover's colours."""
        pal = list(getattr(self.v, "palette", None) or [])
        key = (W, H, bool(self.v.home_wash), tuple(c.rgb() for c in pal[:4]))

        if key != self._wash_key or self._wash_pm is None:
            pm = QPixmap(max(1, W), max(1, H))

            pm.fill(BASE)
            if self.v.home_wash and pal:
                q = QPainter(pm)
                spots = ((0.18, 0.28, 0.55), (0.78, 0.72, 0.60), (0.62, 0.14, 0.45), (0.30, 0.88, 0.55))

                for i, (fx, fy, fr) in enumerate(spots):
                    c = shade(pal[i % len(pal)], 0.36 if i % 2 == 0 else 0.26, 0.4)
                    g = QRadialGradient(QPointF(W * fx, H * fy), max(W, H) * fr)

                    g.setColorAt(0.0, c)
                    g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
                    q.fillRect(pm.rect(), g)

                q.fillRect(pm.rect(), QColor(8, 8, 11, 158))
                q.end()

            self._wash_pm, self._wash_key = pm, key

        p.drawPixmap(0, 0, self._wash_pm)

    def paint_side(self, p: QPainter, L: dict) -> None:
        dragging = bool(self.drag and self.drag.get("live"))

        if dragging:                            # a narrow window's icons open into names to drop on
            if L["rail"]:
                p.fillRect(QRectF(0, 0, self.side_open(L)["side"], L["H"] - L["bar"]), QColor(16, 16, 21, 235))

            L = self.side_open(L)

        S, rail = self.S, L["rail"]
        r = QRectF(0, 0, L["side"], L["H"] - L["bar"])

        p.fillRect(r, QColor(16, 16, 21, 204))
        p.fillRect(QRectF(r.right() - 1, 0, 1, r.height()), self.a(0.10))

        x, w = S(8 if rail else 10), r.width() - S(16 if rail else 20)
        y = self.side_head(p, r, x, w, rail)

        for key, label, icon in TOP_NAV:
            if self.side_shows(key) or (dragging and key == "queue"):
                y = self.side_nav(p, x, y, w, rail, key, label, icon, {"to": "queue"} if key == "queue" else None)

        # Below the top buttons the sidebar scrolls (the wheel over it): the library, then the playlists.
        foot = S(134) + (S(44) if self.v.listen.role and self.v.listen_badge else 0)

        self.side_library(p, x, w, rail, QRectF(0, y, r.width(), max(y, r.height() - foot) - y))

        if self.v.listen.role and self.v.listen_badge:
            self.side_listen(p, QRectF(x, r.height() - S(134) - S(40), w, S(36)), rail)

        self.side_foot(p, x, r.height() - S(134) + S(6), w, rail)

    def side_shows(self, key: str) -> bool:
        return getattr(self.v, f"home_side_{key}", True)

    def side_head(self, p: QPainter, r: QRectF, x: float, w: float, rail: bool) -> float:
        """The name and the search button; returns the y under them."""
        S, y = self.S, self.S(16)

        if rail:
            self.text(p, QRectF(0, y, r.width(), S(30)), "ML", 19, W_.Black, INK,
                      Qt.AlignmentFlag.AlignHCenter)
        else:
            self.text(p, QRectF(x + S(14), y, w, S(30)), "Mild Lyrics", 19, W_.Black)

        y += S(44)

        sb = QRectF(x, y, w, S(36))
        on = self.page == "search"

        self.rr(p, sb, S(9), self.a(0.16 if on or self.hot("nav", "search") else 0.08))
        self.icon(p, "search", QRectF(sb.x() + (sb.width() - S(18)) / 2 if rail else sb.x() + S(10),
                                      sb.center().y() - S(9), S(18), S(18)), self.a(0.55))
        if not rail:
            self.text(p, QRectF(sb.x() + S(36), sb.y(), sb.width(), sb.height()), "Search", 15,
                      W_.Medium, self.a(0.55))

            k = QRectF(sb.right() - S(28), sb.center().y() - S(10), S(20), S(20))

            self.rr(p, k, S(6), self.a(0.10))
            self.text(p, k, "/", 12.5, W_.DemiBold, self.a(0.55), Qt.AlignmentFlag.AlignHCenter)

        self.hit("nav", "search", sb)
        return y + S(44)

    def side_nav(self, p: QPainter, x: float, y: float, w: float, rail: bool, key: str, label: str, icon: str,
                 drop: dict | None = None) -> float:
        """One page's button, `drop` what a song dropped on it does; returns the y under it."""
        S = self.S
        rr = QRectF(x, y, w, S(40))
        cur = self.page == key

        if cur or self.hot("nav", key):
            self.rr(p, rr, S(9), self.a(0.13 if cur else 0.07))

        if drop and self.drag and self.drag.get("live"):
            self.drop_box(p, rr)

        col = QColor(255, 255, 255) if cur else self.a(0.25 if self.offline and key in NET_NAV else 0.62)
        ix = rr.x() + (rr.width() - S(18)) / 2 if rail else rr.x() + S(14)

        self.icon(p, icon, QRectF(ix, rr.center().y() - S(9), S(18), S(18)), col)
        if not rail:
            self.text(p, QRectF(rr.x() + S(44), rr.y(), rr.width() - S(50), rr.height()),
                      label, 16, W_.DemiBold, col)
            if key == "local" and self.downloads.running:
                d = self.downloads
                said = f"{min(d.done + 1, d.total)}/{d.total}"
                end = ix + S(32) + self.fm(17, W_.DemiBold).horizontalAdvance(label)

                if end + S(20) + self.fm(12.5, W_.DemiBold).horizontalAdvance(said) < rr.right():
                    self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(12), rr.height()), said, 12.5, W_.DemiBold,
                              self.accent()[1], Qt.AlignmentFlag.AlignRight)
                else:                       # no room for the count: a dot
                    self.rr(p, QRectF(rr.right() - S(13), rr.center().y() - S(3), S(6), S(6)), S(3), self.accent()[1])

        self.hit("nav", key, rr)
        if drop:
            self.drops.append((drop, QRectF(rr)))

        return y + S(42)

    def side_library(self, p: QPainter, x0: float, w: float, rail: bool, box: QRectF) -> None:
        """The library's pages and the playlists, scrolled in `box`; under a drag that needs the
        room, the playlists alone."""
        S = self.S
        dragging = bool(self.drag and self.drag.get("live"))
        room = dragging and self._make_room
        y, top, bottom = box.top(), box.top(), box.bottom()
        self._side_box = QRectF(box)

        p.save()
        p.setClipRect(box)

        self._hit_clip, drops0 = box, len(self.drops)

        y -= self.side_scroll
        if rail:
            p.fillRect(QRectF(x0 + S(6), y + S(6), w - S(12), 1), self.a(0.10))
            y += S(14)
        else:
            if not room:
                self.text(p, QRectF(x0 + S(14), y + S(10), w, S(24)), "LIBRARY", 13, W_.Bold, self.a(0.55))
                y += S(38)

        for key, label, icon in LIB_NAV if not room else ():
            if self.side_shows(key):
                y = self.side_nav(p, x0, y, w, rail, key, label, icon)

        if not rail and (dragging or self.side_shows("playlists_list")):
            self.text(p, QRectF(x0 + S(14), y + S(10), w, S(24)), "DROP ON A PLAYLIST" if dragging else "PLAYLISTS", 13, W_.Bold, self.a(0.55))
            y += S(38)

            lists = [{"uri": "liked", "name": "Liked songs", "kind": "playlist", "can_add": True}]

            lists += [x for x in self.all_playlists() if not dragging or self.takes(x)]
            for pl in lists:
                rr = QRectF(x0, y, w, S(42))

                if rr.bottom() < top or rr.top() > bottom:
                    y += S(44)
                    continue

                cur = (self.page == "liked" and pl["uri"] == "liked") or (
                    self.page == "playlist" and (self.arg or {}).get("uri") == pl["uri"])

                if cur or self.hot("side_pl", pl):
                    self.rr(p, rr, S(9), self.a(0.13 if cur else 0.07))

                if dragging:
                    self.drop_box(p, rr)

                art = QRectF(rr.x() + S(14), rr.y() + S(6), S(30), S(30))

                if pl["uri"] == "liked":
                    self.liked_art(p, art, S(5), heart=S(14))
                else:
                    self.cover(p, art, pl.get("art", ""), S(5), pl.get("name", ""), label=False)

                self.text(p, QRectF(art.right() + S(10), rr.y(), rr.right() - art.right() - S(14),
                                    rr.height()), pl.get("name", ""), 15, W_.DemiBold, self.a(0.80))
                self.hit("side_pl", pl, rr)
                if self.takes(pl):              # (the gap to the next one is part of it)
                    self.drops.append(({"to": "playlist", "pl": pl}, rr.adjusted(0, -S(1), 0, S(1))))

                y += S(44)

        p.restore()

        self._hit_clip = None
        self.drops[drops0:] = [(d, rr.intersected(box)) for d, rr in self.drops[drops0:] if rr.intersects(box)]
        self._side_max = max(0.0, y + self.side_scroll - bottom + S(8))

        if self.side_scroll > self._side_max:
            self.side_scroll = self._side_max

        if self._side_max > 0:                      # where the list is, while there is more of it
            frac = box.height() / (box.height() + self._side_max)
            th = max(S(24), box.height() * frac)
            ty = top + (box.height() - th) * (self.side_scroll / self._side_max)

            self.rr(p, QRectF(box.right() - S(5), ty, S(3), th), S(1.5), self.a(0.18))

    def side_listen(self, p: QPainter, lr: QRectF, rail: bool) -> None:
        """Listen along, sharing or listening: its line, and its menu on click (Show on screen)."""
        S, ln = self.S, self.v.listen
        up = ln.link is not None and ln.link.up

        if ln.role == "host":
            text = ("Locked · " if ln.locked else "") + (f"{ln.heard} listening along" if ln.heard
                                                         else "Sharing · nobody yet")
        else:
            text = "Listening along" if up and not ln._host_gone_at else "Listening along · waiting"

        if self.hot("listen"):
            self.rr(p, lr, S(9), self.a(0.07))

        live = up and (ln.role == "hear" or ln.heard)
        dx = lr.x() + (lr.width() - S(8)) / 2 if rail else lr.x() + S(19)    # on Settings' icon

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(30, 215, 96) if live else self.a(0.35))
        p.drawEllipse(QRectF(dx, lr.center().y() - S(4), S(8), S(8)))
        if not rail:
            self.text(p, QRectF(lr.x() + S(44), lr.y(), lr.width() - S(54), lr.height()), text, 13.5,
                      W_.DemiBold, self.a(0.75))

        self.hit("listen", None, lr)

    def side_foot(self, p: QPainter, x0: float, fy: float, w: float, rail: bool) -> None:
        """Offline, Settings and whose player is followed."""
        S = self.S

        p.fillRect(QRectF(x0, fy, w, 1), self.a(0.08))

        off = self.offline
        rr = QRectF(x0, fy + S(8), w, S(38))

        if self.hot("offline"):
            self.rr(p, rr, S(9), self.a(0.07))

        ix = rr.x() + (rr.width() - S(18)) / 2 if rail else rr.x() + S(14)

        self.icon(p, "wifi", QRectF(ix, rr.center().y() - S(9), S(18), S(18)),
                  self.accent()[1] if off else self.a(0.62))
        if not rail:
            self.text(p, QRectF(rr.x() + S(44), rr.y(), rr.width() - S(104), rr.height()), "Offline", 16,
                      W_.DemiBold, INK if off else self.a(0.62))
            self.switch(p, QRectF(rr.right() - S(54), rr.center().y() - S(12), S(42), S(24)), off)

        self.hit("offline", None, rr)

        rr = QRectF(x0, fy + S(48), w, S(40))

        if self.hot("settings"):
            self.rr(p, rr, S(9), self.a(0.07))

        ix = rr.x() + (rr.width() - S(18)) / 2 if rail else rr.x() + S(14)

        self.icon(p, "settings", QRectF(ix, rr.center().y() - S(9), S(18), S(18)), self.a(0.62))
        if not rail:
            self.text(p, QRectF(rr.x() + S(44), rr.y(), rr.width(), rr.height()), "Settings", 16,
                      W_.DemiBold, self.a(0.62))
            self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(12), rr.height()),
                      self.v.key_name("menu"), 12.5, W_.DemiBold, self.a(0.45), Qt.AlignmentFlag.AlignRight)

        self.hit("settings", None, rr)

        fr = QRectF(x0, rr.bottom() + S(2), w, S(36))

        if self.popover or self.hot("follow"):
            self.rr(p, fr, S(9), self.a(0.13 if self.popover else 0.07))

        dot_on = self.v.clock.status == "Playing"
        dx = fr.x() + (fr.width() - S(8)) / 2 if rail else fr.x() + S(19)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(126, 211, 154) if dot_on else self.a(0.35))
        p.drawEllipse(QRectF(dx, fr.center().y() - S(4), S(8), S(8)))
        if not rail:
            self.text(p, QRectF(fr.x() + S(44), fr.y(), fr.width() - S(74), fr.height()),
                      self.follow_label(), 13.5, W_.DemiBold, self.a(0.75))
            self.icon(p, "pin" if self.pinned() else "up",
                      QRectF(fr.right() - S(28), fr.center().y() - S(7.5), S(15), S(15)), self.a(0.75))

        self.hit("follow", None, fr)

    def np_item(self) -> dict:
        v = self.v
        meta = v.clock.meta or {}
        tid = v.clock.tid or ""
        uri = f"spotify:track:{tid}" if tid and len(tid) == 22 and not LP_hex(tid) else ""
        names = [n for n in meta.get("artists") or [] if n]

        try:
            cr = list(v.credits() or [])
        except Exception:                                   # noqa: BLE001
            cr = []

        if not names:
            cn = [a.get("name", "") for a in cr]
            names = cn if cn and ", ".join(cn) == meta.get("artist", "") else PLG.artists_of(meta.get("artist", ""))

        uris = {SS.norm(a.get("name", "")): a.get("uri", "") for a in cr}

        return {"kind": "track", "uri": uri, "name": meta.get("title", ""),
                "sub": meta.get("artist", ""), "album": meta.get("album", ""),
                "art": meta.get("art", ""), "ms": float(meta.get("length", 0) or 0) * 1000, "tid": tid,
                "heard": True,              # the length of what is playing, not the catalogue's
                "artists": [{"name": n, "uri": uris.get(SS.norm(n), "")} for n in names]}

    def artist_links(self, p: QPainter, r: QRectF, it: dict, px: float, center: bool) -> None:
        """A song's artists, "A, B & C", each a link to its page."""
        arts = [a for a in it.get("artists") or [] if a.get("name")]
        fm = self.fm(px, W_.Medium)
        parts = []

        for i, a in enumerate(arts):
            if i:
                parts.append((" & " if i == len(arts) - 1 else ", ", None))

            parts.append((a["name"], a))

        if not parts:
            self.text(p, r, it.get("sub", ""), px, W_.Medium, self.a(0.62),
                      Qt.AlignmentFlag.AlignHCenter if center else Qt.AlignmentFlag.AlignLeft)
            return

        total = sum(fm.horizontalAdvance(t) for t, _a in parts)
        x = r.x() + max(0.0, (r.width() - total) / 2) if center else r.x()

        for t, a in parts:
            w = min(fm.horizontalAdvance(t), r.right() - x)

            if w <= 0:
                break

            rr = QRectF(x, r.y(), w, r.height())
            hot = a is not None and self.hot("np_artist", dict(a, kind="artist"))

            self.text(p, rr, t, px, W_.Medium, INK if hot else self.a(0.62))
            if a is not None:
                ink = QRectF(x, rr.center().y() - fm.height() / 2, w, fm.height())   # the name, not the title above

                if hot:
                    p.fillRect(QRectF(x, ink.bottom() - self.S(1), w, 1), self.a(0.6))

                self.hit("np_artist", dict(a, kind="artist"), ink)

            x += w

    def set_sing(self) -> None:
        """Sing and its vocal level, as the settings say."""
        p = self.player

        if self.v.home_sing and not p.sing_on:
            why = SG.usable()

            if why:
                self.v.toast(why)

        moved = self.v.home_sing and (not p.sing_on or int(self.v.home_sing_vocal) != p.sing_pct)
        away = getattr(self.v, "sing_away", lambda: "")()

        if moved and away and self.v.toast_until <= time.perf_counter():    # frame_clock.mono
            self.v.toast(f"Playing on {away}: no Sing")

        p.set_sing(bool(self.v.home_sing), int(self.v.home_sing_vocal))

    def measure_loudness(self, f: str):
        """A file's loudness in dB measured from the file (smart_fade.loudness), for Even out
        volume where Deezer has none for the song; None while it is read, when it cannot be
        (no ffmpeg), or with the setting off. Read once per file on a worker, kept on disk."""
        if not self.v.home_level or not f or self.measured is False:
            return None

        if self.measured is None:
            import shutil
            from sound import smart_fade as SF

            if not shutil.which("ffmpeg"):
                self.measured = False

                return None

            self.measured = SF.Edges(None if self.v.args.no_persist
                                     else self.v.cache_dir() / "home" / "measured-loudness.json",
                                     reader=SF.loudness, need="lufs")

        got = self.measured.get(f)

        return got["lufs"] if got else None

    def set_blend(self) -> None:
        """Crossfade, gapless and headphone sound, as the settings say."""
        fade = self.v.home_fade
        smart = fade == "smart"

        if smart and self.edges is None:
            from sound import smart_fade as SF

            if SF.usable():
                self.say(f"Smart crossfade needs {SF.usable()}: fading {SF.DEFAULT:g} s for now")
            else:
                self.edges = SF.Edges(None if self.v.args.no_persist else self.v.cache_dir() / "home" / "fades.json")
                self.player.edges = self.edges.get

        self.player.fade_smart = smart and self.edges is not None
        self.player.fade_s = 0.0 if fade == "off" else 4.0 if smart else float(fade.split()[0])
        self.player.gapless = bool(self.v.home_gapless)

        self.player.set_stretch(self.v.home_stretch)
        self.player.set_native(bool(self.v.home_native_rate))
        self.player.set_space(self.v.home_space if self.v.home_space in SPACES else "off")

        # (set_space rechecks: the song playing onto the gapless player or off it)

    def native_said(self) -> str:
        """Exclusive mode, on: the rate the song plays at now, or why not."""
        p = self.player
        gp = p._gap_pair[0] if p._gap_pair is not None else None

        if gp is None or p.player is not gp or gp.feed.sink is None:
            return "on"

        if not getattr(gp.feed, "native", False):
            return "on · not this song"

        if gp.feed.native_why:
            return "on · shared output, the device refused"

        kind = "" if os.name == "nt" else ", shared"      # Linux: the song's rate, other apps still heard

        return f"on · {gp.feed.rate / 1000:g} kHz{kind}"

    def space_note(self) -> str:
        """Why headphone sound, on, is not heard on the song now ("" when it is, or off)."""
        p = self.player

        if p.space == "off" or p.space_heard():
            return ""

        if p.rate != 1.0:
            import gapless_player as GP

            if not GP.stretcher():
                return "Headphone sound plays at 1x only (this ffmpeg cannot stretch)"

        if p.sing_on:
            return "Headphone sound is off while Sing is on"

        if p.cast is not None:
            return "Headphone sound is off while casting"

        return ""

    def seek_bar(self, p: QPainter, bar: QRectF, rise: float) -> None:
        """The progress bar: the song's waveform where there is one, else the plain bar."""
        wave = self.v.seek_wave()

        if wave:
            SW.paint(p, bar, self.progress(), wave, INK, self.a(0.22), rise, self.S(1), mirror=True)
            return

        self.rr(p, bar, self.S(2), self.a(0.16))
        self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * self.progress(), bar.height()), self.S(2), INK)

    def progress(self) -> float:
        ln = float((self.v.clock.meta or {}).get("length", 0) or 0)

        return max(0.0, min(1.0, self.v.song_position() / ln)) if ln > 0 else 0.0

    def paint_toolbar(self, p: QPainter, L: dict) -> None:
        S = self.S
        r = QRectF(L["side"], 0, L["W"] - L["side"], L["top"])

        p.fillRect(r, QColor(16, 16, 21, 140))
        p.fillRect(QRectF(r.x(), r.bottom() - 1, r.width(), 1), self.a(0.08))

        pad = S(24) if self.bp in ("L", "M") else S(12)
        cy = r.center().y()
        x = r.x() + pad
        playing = self.v.shown_playing()

        if not L["rail"]:
            self.button(p, x, cy - S(20), "", "t_prev", icon="prev", style="ghost", h=40)
            x += S(44)

        self.button(p, x, cy - S(22), "", "t_play", icon="pause" if playing else "play",
                    style="ghost", h=44)
        x += S(48)
        if not L["rail"]:
            self.button(p, x, cy - S(20), "", "t_next", icon="next", style="ghost", h=40)
            x += S(44)

        right = r.right() - pad
        acc, _ = self.accent()
        lb = self.button(p, right, cy - S(20), "Lyrics" if self.bp != "XS" else "", "lyrics",
                         icon="mic", style="accent", right=True)
        right = lb.x() - S(8)

        if not L["rail"]:
            for k, ic in (("t_queue", "queue"), ("t_fx", "eq"), ("t_devices", "devices"), ("t_mini", "mini")):
                b = self.button(p, right, cy - S(20), "", k, icon=ic, style="ghost", right=True)

                if k == "t_fx":
                    self.fx_lit(p, b)

                right = b.x() - S(4)

            if self.player.active and self.bp == "L":
                right = self.paint_local_ctl(p, right, cy) - S(8)

        lcd_w = min(S(560), right - x - S(24))
        lh = S(52 if L["top"] > S(60) else 42)
        lcd = QRectF(x + (right - x - lcd_w) / 2, cy - lh / 2, lcd_w, lh)

        self.paint_lcd(p, lcd)

    def paint_lcd(self, p: QPainter, r: QRectF) -> None:
        S = self.S
        it = self.np_item()
        hot = self.hot("lcd")
        path = QPainterPath()

        path.addRoundedRect(r, S(10), S(10))
        p.save()
        p.setClipPath(path)
        p.fillRect(r, self.a(0.12 if hot else 0.08))

        art = QRectF(r.x(), r.y(), r.height(), r.height())

        self.playing_cover(p, art, it, 0, label=False)

        tx = art.right() + S(12)
        heart = bool(it["uri"])
        tw = r.right() - tx - S(12) - (S(40) if heart else 0)
        name = it["name"] or ("Nothing playing" if not self.v.clock.tid else "…")

        self.text(p, QRectF(tx, r.y() + r.height() * 0.12, tw, r.height() * 0.42), name, 14.5,
                  W_.Bold, INK, Qt.AlignmentFlag.AlignHCenter)

        sub_r = QRectF(tx, r.y() + r.height() * 0.48, tw, r.height() * 0.36)
        bar = QRectF(art.right(), r.bottom() - S(3), r.right() - art.right() - (S(40) if heart else 0), S(3))

        p.fillRect(bar, self.a(0.10))
        p.fillRect(QRectF(bar.x(), bar.y(), bar.width() * self.progress(), bar.height()), INK)
        p.restore()
        p.setPen(QPen(self.a(0.10), 1))
        p.drawRoundedRect(r, S(10), S(10))
        self.hit("lcd", None, r)
        self.hit("seek", bar, bar.adjusted(0, -S(2), 0, 0))     # the bar and 2px: the card above opens the song
        self.artist_links(p, sub_r, it, 12.5, True)
        if heart:
            self.heart(p, QRectF(r.right() - S(30), r.center().y() - S(8), S(16), S(16)), it)

    def fx_lit(self, p: QPainter, b: QRectF) -> QRectF:
        """The EQ button in the accent's light while the enhancer is on, as shuffle is."""
        if self.v.fx_on:
            _acc, light = self.accent()
            pad = (b.height() - self.S(18)) / 2

            IC.draw(p, "eq", b.adjusted(pad, pad, -pad, -pad), light)

        return b

    def open_sound(self) -> None:
        """The Sound page (from the popover, the settings or a key), on the home page."""
        self.fx.check_output()                  # where the sound goes, looked at anew
        if self.v.view != "browse":
            self.v.open_browse("sound")
        else:
            self.go("sound")

    def paint_local_ctl(self, p: QPainter, right: float, cy: float) -> float:
        S = self.S
        _acc, light = self.accent()
        vol = QRectF(right - S(64), cy - S(2), S(64), S(4))

        self.rr(p, vol, S(2), self.a(0.18))
        self.rr(p, QRectF(vol.x(), vol.y(), vol.width() * self.player.volume, vol.height()), S(2), INK)
        self.hit("vol", None, vol.adjusted(0, -S(8), 0, S(8)))
        self.icon(p, "vol", QRectF(vol.x() - S(26), cy - S(9), S(18), S(18)), self.a(0.7))

        x = vol.x() - S(32)
        rep = self.player.repeat
        b = self.button(p, x, cy - S(18), "", "t_repeat", icon="repeat1" if rep == "one" else "repeat",
                        style="ghost", h=36, right=True)

        IC.draw(p, "repeat1" if rep == "one" else "repeat", b.adjusted(S(9), S(9), -S(9), -S(9)),
                light if rep != "off" else self.a(0.7))

        b2 = self.button(p, b.x() - S(2), cy - S(18), "", "t_shuffle", icon="shuffle", style="ghost",
                         h=36, right=True)

        if self.player.shuffle:
            IC.draw(p, "shuffle", b2.adjusted(S(9), S(9), -S(9), -S(9)), light)

        return b2.x()

    def paint_bar(self, p: QPainter, L: dict) -> None:
        """The bottom bar, for the card and bar layouts."""
        S = self.S
        r = QRectF(0, L["H"] - L["bar"], L["W"], L["bar"])

        p.fillRect(r, QColor(16, 16, 21, 235))
        p.fillRect(QRectF(0, r.y(), r.width(), 1), self.a(0.08))

        it = self.np_item()
        pad = S(20)
        art = QRectF(pad, r.y() + (r.height() - S(52)) / 2, S(52), S(52))

        self.playing_cover(p, art, it, S(6), label=False)
        self.hit("lcd", None, art)

        tw = S(240) if self.bp in ("L", "M") else r.width() - S(260)

        self.text(p, QRectF(art.right() + S(12), art.y() + S(4), tw, S(24)), it["name"] or "Nothing playing",
                  16, W_.Bold)
        self.artist_links(p, QRectF(art.right() + S(12), art.y() + S(28), tw, S(20)), it, 13.5, False)

        cx = r.center().x()
        cy = r.y() + S(30)
        playing = self.v.shown_playing()

        self.button(p, cx - S(64), cy - S(18), "", "t_prev", icon="prev", style="ghost", h=36)
        self.button(p, cx - S(20), cy - S(20), "", "t_play", icon="pause" if playing else "play",
                    style="primary", h=40)
        self.button(p, cx + S(28), cy - S(18), "", "t_next", icon="next", style="ghost", h=36)
        if self.bp in ("L", "M"):
            ln = float((self.v.clock.meta or {}).get("length", 0) or 0)
            pos = self.v.song_position()
            bw = S(480) if self.bp == "L" else S(300)
            bar = QRectF(cx - bw / 2, r.bottom() - S(18), bw, S(4))

            self.seek_bar(p, bar, S(12))
            self.text(p, QRectF(bar.x() - S(52), bar.y() - S(8), S(44), S(20)), fmt_ms(pos * 1000), 12.5,
                      W_.DemiBold, self.a(0.55), Qt.AlignmentFlag.AlignRight)
            self.text(p, QRectF(bar.right() + S(8), bar.y() - S(8), S(52), S(20)),
                      "-" + fmt_ms(max(0.0, ln - pos) * 1000) if ln else "", 12.5, W_.DemiBold, self.a(0.55))
            self.hit("seek", bar, bar.adjusted(0, -S(6), 0, S(6)))

        right = r.right() - pad
        b = self.button(p, right, cy - S(20), "Lyrics" if self.bp != "XS" else "", "lyrics", icon="mic",
                        style="accent", right=True)
        b = self.button(p, b.x() - S(8), cy - S(20), "", "t_queue", icon="queue", style="ghost", right=True)
        b = self.fx_lit(p, self.button(p, b.x() - S(4), cy - S(20), "", "t_fx", icon="eq", style="ghost", right=True))
        b = self.button(p, b.x() - S(4), cy - S(20), "", "t_devices", icon="devices", style="ghost", right=True)

        if self.bp == "L":
            self.button(p, b.x() - S(4), cy - S(20), "", "t_mini", icon="mini", style="ghost", right=True)
