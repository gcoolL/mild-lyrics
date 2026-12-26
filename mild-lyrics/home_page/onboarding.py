"""The first run's questions, and the little marks over the lyrics."""

from __future__ import annotations

import time

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter

from system import our_server as OS
from .common import DARK, INK, W_


# What each source is, beside its switch in the setup.
SOURCE_SAYS = {
    "spicy": ("Spicy Lyrics", "Community syncs, word by word"),
    "apple": ("Apple Music", "Through lrc.red and Binimum"),
    "amll": ("AMLL TTML DB", "Community syncs, on GitHub"),
    "unison": ("Unison", "Community syncs, by Better Lyrics"),
    "netease": ("NetEase", "NetEase Cloud Music, in China"),
    "qq": ("QQ Music", "Tencent Music, in China"),
    "kugou": ("Kugou", "Tencent Music, in China"),
    "kuwo": ("Kuwo", "Tencent Music, in China"),
    "lrcmodel": ("lrc.red (model)", "Word timing made by a model"),
    "lrclib": ("LRCLIB", "Open library, mostly line by line"),
    "genius": ("Genius", "Plain lyrics, with your own token"),
}
IN_CHINA = ("netease", "qq", "kugou", "kuwo")
COUNTED = ("", ", one of them in China", ", two of them in China", ", three of them in China", ", four of them in China")
WARN = QColor(255, 186, 73)
READ_FIRST = 1.0        # seconds the question is up before Return counts as a yes: one meant for the step before


class Onboarding:
    """The first run's questions, and the little marks over the lyrics."""

    SING_SLACK = 6      # beside the Sing pill's level bar, where a press still counts as on it

    OB_STEPS, OB_SOURCES, OB_INDEX = 5, 2, 4        # nothing is looked up before OB_SOURCES is answered

    # ---------------------------------------------------------- onboarding
    def ob_rows(self) -> tuple[str, str, list]:
        v = self.v
        ok = v.fetcher.cdp is not None
        steps = [
            ("Welcome to Mild Lyrics",
             "Word-by-word lyrics for whatever you play. With Spotify's debug port open, your library, "
             "charts and suggestions come in too. Everything else works without it.",
             [("Spotify", "Connected" if ok else "Library, charts and suggestions", None,
               "Connected" if ok else "How to connect", "ob_spotify", not ok)]),
            ("Where do you listen?", "Mild Lyrics follows these. You can change it any time from the bottom "
             "of the sidebar.",
             [("Spotify", "The desktop app", None, "", "", False),
              ("Mild Lyrics player", "Plays files from your own folders, no other player needed", None,
               "Choose folder", "ob_folder", False),
              ("Browsers and other players", "YouTube Music, SoundCloud, VLC and the rest, through the "
               "system's media controls", "any_player", "", "", False)]),
            (*self.ob_sent_to(),
             [("Mild Lyrics' own server", "On Cloudflare. For sharing, the phone remote, plugins and "
               "word splits", "ob_server", "", "", False),
              ("Covers, charts and song matching", "Deezer, Apple, YouTube and others get song names too", None, "Privacy…", "ob_privacy", False),
              ("Check for updates", "Mild Lyrics from GitHub, its YouTube downloader from PyPI",
               "update_check", "", "", False)]),
            ("How lyrics should look", "All of these are in Settings later too.",
             [("Order of the sources", "Which source and sync wins: Spicy Lyrics · word-by-word, "
               "Unison · word-by-word, Spicy Lyrics · line-by-line…", None, "Choose…", "ob_sources", False),
              ("Romanise non-Latin lyrics", "Japanese, Korean, Chinese and Cyrillic get a Latin line under them",
               "roman", "", "", False),
              ("Key for the home page", f"{v.key_name('browse')}, easier to reach than Home"
               if v.key_name("browse") != "Home" else "Home, as in older versions", None,
               v.key_name("browse"), "ob_key", False)]),
            ("Building your lyric index", "Matching your history to saved and fetched lyrics. You can start "
             "listening while this runs.", []),
        ]

        return steps[self.ob_step]

    def ob_sent_to(self) -> tuple[str, str]:
        """The question's title and what it warns of, for the sources that are on now."""
        v = self.v
        on = [s for s in SOURCE_SAYS if v.src_on(s) and (s != "genius" or v.genius_token)]
        n, wait = len(on), " Nothing is sent until you agree." if v.held() else ""

        if not n:
            return "No lyric service is on", ("Lyrics come from your own files and from what is already on this "
                                              "computer." + wait)

        china = COUNTED[sum(s in IN_CHINA for s in on)]

        return (f"What you play is sent to {n} service{'s' * (n > 1)}",
                "To find lyrics, every service left on gets the title, artist, album and length of each song you "
                "play, and of the next few in your queue. They see your IP address with it, so each can tell what "
                f"you listen to and when. They are run by others{china}, and Mild Lyrics cannot see or delete "
                f"what they keep.{wait}")

    # The question on its own, over the lyrics or Home, for whoever is past the setup: one of the
    # window's dialogues ("own"), which hands its painting and input here.
    ob_alone = False

    _ob_was = None              # the setup's step from under it

    def ob_ask(self) -> None:
        self._ob_was, self.ob_step, self.ob_alone = self.ob_step, self.OB_SOURCES, True

        self.ob_seen()

    def ob_seen(self) -> None:
        """The question comes up: its server switch as last answered, on when never."""
        self.ob_at, self.ob_server = time.monotonic(), self.v.our_server or OS.answer() != "no"

    def ob_read(self) -> bool:
        """Whether a Return may answer: not one meant for the step before the question."""
        return (not self.v.held() or self.ob_step != self.OB_SOURCES
                or time.monotonic() - self.ob_at >= READ_FIRST)

    def ob_shut(self) -> None:
        self.ob_step, self.ob_alone = self._ob_was, False
        dlg, self.v.dlg = self.v.dlg, None

        if dlg and dlg.get("then"):
            self.v.ask(dlg["then"])

    def paint_ask(self, p: QPainter, W: int, H: int) -> None:
        self.u = self.page_scale(W, H)

        self.paint_onboarding(p, {"W": W, "H": H})

    def paint_onboarding(self, p: QPainter, L: dict) -> None:
        p.fillRect(QRectF(0, 0, L["W"], L["H"]), QColor(8, 8, 11, 184))

        self.hits = []                          # nothing under it answers
        said = self.ob_rows()
        was, room = self.u, L["H"] - 16.0
        self._ob_wide = self.S(620)             # as wide in a low window: fewer lines, so larger ones
        h = self.ob_height(L, said)

        for _ in range(4):                      # a small window: all of it smaller, never cut off
            if h <= room:                       # (the text wraps anew at each size, so not in one go)
                break

            self.u *= room / h * 0.99

            h = self.ob_height(L, said)

        self.ob_box(p, L, said, h)

        self.u = was

    def ob_width(self, L: dict) -> float:
        return min(self._ob_wide, L["W"] - self.S(32))

    def ob_legible(self) -> bool:
        """Whether two lines fit a row: the letters stop shrinking before the box does."""
        return self.S(46) >= 32.0

    def ob_cells(self, L: dict) -> tuple[int, float, float, bool]:
        """The sources' switches: (rows, a cell's width, its height, whether what it is fits under it)."""
        wide = (self.ob_width(L) - self.S(48)) / 2
        says = wide >= max(180.0, self.S(230)) and self.ob_legible()

        return (len(SOURCE_SAYS) + 1) // 2, wide, self.S(46 if says else 34), says

    def ob_height(self, L: dict, said: tuple) -> float:
        S = self.S
        _title, note, rows = said
        n, _w, cell, _says = self.ob_cells(L)

        return (S(92) + self.ob_paint_note(None, 0, 0, self.ob_width(L) - S(56), note) + S(12)
                + (n * cell + S(10) if self.ob_step == self.OB_SOURCES else 0) + len(rows) * S(68)
                + (S(70) if self.ob_step == self.OB_INDEX else 0) + S(72))

    def ob_paint_note(self, p: QPainter | None, x: float, y: float, w: float, note: str) -> float:
        """A step's text, and how high it is; the question's in a box of a warning's colour."""
        S, asks = self.S, self.ob_step == self.OB_SOURCES
        pad = S(14) if asks else 0.0

        def text(on, draw: bool) -> float:
            return self.wrap(on, x + pad, y + pad, w - 2 * pad, note, 15, W_.DemiBold if asks else W_.Medium,
                             self.a(0.95 if asks else 0.75), rows=12, draw=draw)

        h = text(None, False) + 2 * pad

        if p is not None:
            if asks:
                self.rr(p, QRectF(x, y, w, h), S(10), QColor(WARN.red(), WARN.green(), WARN.blue(), 30),
                        QColor(WARN.red(), WARN.green(), WARN.blue(), 150))

            text(p, True)

        return h

    def ob_box(self, p: QPainter, L: dict, said: tuple, h: float) -> None:
        S = self.S
        title, note, rows = said
        w = self.ob_width(L)
        r = QRectF((L["W"] - w) / 2, (L["H"] - h) / 2, w, h)

        self.shadow(p, r)
        self.rr(p, r, S(14), QColor(22, 22, 27, 252), self.a(0.14))
        self.hit("ob_bg", None, r)

        x, y = r.x() + S(28), r.y() + S(26)

        self.text(p, QRectF(x, y, w, S(20)), "BEFORE LYRICS ARE LOOKED UP" if self.ob_alone else
                  f"STEP {self.ob_step + 1} OF {self.OB_STEPS}", 13, W_.Bold, self.a(0.62))
        self.text(p, QRectF(x, y + S(20), w - S(56), S(40)), title, 28, W_.Black)
        y += S(66)
        y += self.ob_paint_note(p, x, y, w - S(56), note) + S(12)

        if self.ob_step == self.OB_SOURCES:
            y = self.ob_paint_sources(p, L, r, y)

        for row in rows:
            self.ob_paint_row(p, QRectF(r.x() + S(16), y, w - S(32), S(60)), row)

            y += S(68)

        if self.ob_step == self.OB_INDEX:
            self.ob_paint_index(p, QRectF(x, y + S(8), w - S(56), S(6)))

        self.ob_paint_foot(p, r)

    def ob_paint_row(self, p: QPainter, rr: QRectF, row: tuple) -> None:
        S = self.S
        label, sub, key, act, actk, primary = row
        right = rr.right() - S(12)

        if key:
            on = (self.v.roman != "off" if key == "roman" else self.ob_server if key == "ob_server"
                  else bool(getattr(self.v, key)))
            sw = QRectF(right - S(42), rr.center().y() - S(12), S(42), S(24))

            self.switch(p, sw, on)
            self.hit("ob_toggle", key, rr)

            right = sw.x() - S(10)

        if act:
            right = self.button(p, right, rr.center().y() - S(17), act, actk, h=34, px=14, right=True,
                                style="primary" if primary else "soft").x() - S(10)

        wide = right - rr.x() - S(12)

        if not self.ob_legible():
            self.text(p, QRectF(rr.x() + S(12), rr.y(), wide, rr.height()), label, 16, W_.Bold)
            return

        self.text(p, QRectF(rr.x() + S(12), rr.y() + S(8), wide, S(24)), label, 16, W_.Bold)
        self.text(p, QRectF(rr.x() + S(12), rr.y() + S(32), wide, S(20)), sub, 13.5, W_.Medium, self.a(0.62))

    def ob_paint_sources(self, p: QPainter, L: dict, r: QRectF, y: float) -> float:
        """A switch per source in two columns, in the order they are asked; returns where they end."""
        S, v = self.S, self.v
        n, wide, tall, says = self.ob_cells(L)
        names = [s for s in v.src_order if s in SOURCE_SAYS]

        any_on = any(v.src_on(s) for s in names)

        self.button(p, r.right() - S(20), r.y() + S(10), "All off" if any_on else "All on", "ob_all",
                    not any_on, style="ghost", h=34, px=14, right=True)

        for i, name in enumerate(names):
            label, what = SOURCE_SAYS[name]
            c = QRectF(r.x() + S(16) + (i // n) * (wide + S(16)), y + (i % n) * tall, wide, tall)

            if self.hot("ob_source", name):
                self.rr(p, c, S(8), self.a(0.06))

            self.hit("ob_source", name, c)

            sw = QRectF(c.right() - S(12) - S(36), c.center().y() - S(10), S(36), S(20))
            on = v.src_on(name)

            self.switch(p, sw, on)

            box = QRectF(c.x() + S(12), c.y() + (S(4) if says else 0), sw.x() - c.x() - S(20),
                         S(20) if says else tall)

            self.text(p, box, label, 15, W_.Bold, self.a(1.0 if on else 0.6))
            if says:
                self.text(p, box.translated(0, S(19)), what, 12.5, W_.Medium, self.a(0.6 if on else 0.4))

        return y + n * tall + S(10)

    def ob_paint_index(self, p: QPainter, bar: QRectF) -> None:
        S, done = self.S, self.ob_pct

        self.rr(p, bar, S(3), self.a(0.12))
        self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * done, bar.height()), S(3), self.accent()[1])

        n = len(self.v.index.songs or [])

        self.text(p, QRectF(bar.x(), bar.bottom() + S(8), bar.width(), S(22)),
                  f"Done · {n} songs indexed" if done >= 1.0 else
                  f"{int(done * 100)}% · reading the lyrics already on this computer", 13.5, W_.Medium,
                  self.a(0.62))

    def ob_paint_foot(self, p: QPainter, r: QRectF) -> None:
        S, last = self.S, self.ob_step == self.OB_INDEX
        asks = self.v.held() and self.ob_step == self.OB_SOURCES
        fy = r.bottom() - S(64)

        p.fillRect(QRectF(r.x(), fy, r.width(), 1), self.a(0.08))

        dx = r.x() + S(22)

        for i in range(0 if self.ob_alone else self.OB_STEPS):
            dw = S(20) if i == self.ob_step else S(8)

            self.rr(p, QRectF(dx, fy + S(29), dw, S(8)), S(4), INK if i == self.ob_step else self.a(0.25))
            dx += dw + S(6)

        b = self.button(p, r.right() - S(20), fy + S(13), "Start listening" if last else
                        "Agree and continue" if asks else "Continue", "ob_next", style="primary", right=True)

        if asks:
            b = self.button(p, b.x() - S(8), fy + S(13), "Stay offline", "ob_offline", right=True)
        elif not last:
            b = self.button(p, b.x() - S(8), fy + S(13), "Skip setup", "ob_skip", style="ghost", right=True)

        if self.ob_step > 0 and not self.ob_alone:
            self.button(p, b.x() - S(8), fy + S(13), "Back", "ob_back", style="ghost", right=True)

    def ob_do(self, kind: str, payload) -> None:
        v = self.v

        if kind == "ob_next":
            if self.ob_step >= self.OB_INDEX:
                self.ob_finish()
                return

            if self.ob_step == self.OB_SOURCES:
                v.told(self.ob_server)

                if self.ob_alone:
                    self.ob_shut()
                    return

            self.ob_go(self.ob_step + 1)
            if self.ob_step == self.OB_INDEX:
                self.ob_pct = 0.0 if not v.index.songs else 1.0

                if not v.index.songs and not v.indexing:
                    v.indexing = True

                    v.fetcher.request_index()
        elif kind == "ob_back":
            self.ob_go(max(0, self.ob_step - 1))
        elif kind == "ob_offline":
            v.stay_offline()

            if self.ob_alone:
                self.ob_shut()
            else:
                self.ob_go(self.ob_step + 1)
        elif kind in ("ob_skip", "ob_esc"):
            if v.sends_told in ("setup", "ask"):        # the one question that is not skipped
                if self.ob_step != self.OB_SOURCES:
                    self.ob_go(self.OB_SOURCES)
            elif not self.ob_alone:
                self.ob_finish()
        elif kind == "ob_source":
            v.switch_source(payload, not v.src_on(payload))
        elif kind == "ob_all":
            for name in SOURCE_SAYS:
                v.switch_source(name, bool(payload))
        elif kind == "ob_privacy":
            v.privacy_open()
        elif kind == "ob_spotify":
            v.show_port_help()
        elif kind == "ob_folder":
            self.add_folder()
        elif kind == "ob_toggle":
            if payload == "roman":
                v.menu_set("roman", "off" if v.roman != "off" else "under")
            elif payload == "ob_server":
                self.ob_server = not self.ob_server         # kept with the answer
            elif payload == "any_player":
                v.menu_set("any_player", not v.any_player)
                v.follow_players(say=False)
            else:
                v.menu_set(payload, not getattr(v, payload))
        elif kind == "ob_key":
            self.set_home_key(keep_home=v.key_name("browse") != "Home")
        elif kind == "ob_sources":                    # setup goes on after; the drawer is over it
            v.show_menu, v.show_help = True, False
            v.dr_tab = "settings"

            v.dr_section_to("Sources")

            v.menu_idx = v.dr_menu_index().get("sync_slot0", v.menu_idx)      # the Syncs, in view

    def ob_go(self, step: int) -> None:
        self.ob_step = step

        if step == self.OB_SOURCES:
            self.ob_seen()

    def ob_finish(self) -> None:
        self.ob_step = None
        self.v.home_onboarded = True
        self.v.home_key_told = True

        self.v.autosave()

    def set_home_key(self, keep_home: bool) -> None:
        km = dict(self.v.keymap or {})

        if keep_home:
            km["browse"], km["blur"] = "Home", "B"
        else:
            km.pop("browse", None)
            km.pop("blur", None)

        self.v.set_keymap(km)

    def chip(self, p: QPainter, r: QRectF, hot: bool = False) -> None:
        """The glass every button over the lyrics sits on: Home, Search, Sing, settings."""
        self.rr(p, r, r.height() / 2, QColor(16, 16, 21, 215 if hot else 160),
                self.a(0.3 if hot else 0.16))

    def paint_entry(self, p: QPainter, W: int, H: int, buttons: bool = True,
                    status: bool = True) -> list:
        """The pills over the lyrics while the mouse moves: Home and Search
        (the buttons), then Sing, the loop and the crossfade (the status)."""
        self.u = self.page_scale(W, H)
        S = self.S
        out = []

        if not buttons:
            return self.paint_status(p, S(20), S(20)) if status else out

        pos = self.v.mouse_pos
        key = self.v.key_name("browse")
        fm = self.fm(14.5, W_.Bold)
        fk = self.fm(12, W_.DemiBold)
        w = S(46) + fm.horizontalAdvance("Home") + (fk.horizontalAdvance(key) + S(18) if key else 0)
        r = QRectF(S(20), S(20), w, S(40))
        hot = r.contains(pos)

        self.chip(p, r, hot)
        self.icon(p, "home", QRectF(r.x() + S(14), r.center().y() - S(8), S(16), S(16)),
                  self.a(1.0 if hot else 0.85))
        self.text(p, QRectF(r.x() + S(38), r.y(), fm.horizontalAdvance("Home") + S(4), r.height()), "Home",
                  14.5, W_.Bold, self.a(1.0 if hot else 0.9), elide=False)
        if key:
            k = QRectF(r.right() - S(12) - fk.horizontalAdvance(key) - S(10), r.center().y() - S(10),
                       fk.horizontalAdvance(key) + S(10), S(20))

            self.rr(p, k, S(6), self.a(0.1))
            self.text(p, k, key, 12, W_.DemiBold, self.a(0.6), Qt.AlignmentFlag.AlignHCenter, elide=False)

        out.append(("home", r))

        s_ = QRectF(r.right() + S(8), r.y(), S(40), S(40))
        hot = s_.contains(pos)

        self.chip(p, s_, hot)
        self.icon(p, "search", s_.adjusted(S(12), S(12), -S(12), -S(12)), self.a(1.0 if hot else 0.85))
        out.append(("search", s_))
        if status:
            out += self.paint_status(p, s_.right() + S(8), s_.y())

        return out

    def paint_status(self, p: QPainter, x: float, y: float) -> list:
        """The status pills from x: Sing, the loop, the crossfade."""
        S = self.S
        out = []

        if getattr(self.v.clock.io, "mine", lambda: False)():
            out += self.paint_sing(p, x, y)

            x = out[-1][1].right() + S(8)

            if out[-1][0] == "sing_level":      # the pill ends past its bar: the level's text
                x += self.fm(12.5, W_.DemiBold).horizontalAdvance("100%") + S(14)

            if self.v.home_sing:
                out += self.paint_take(p, x, y)

                x = out[-1][1].right() + S(8)

        loop = getattr(self.v, "looper", None)

        if loop is not None and (loop.on or loop.mark is not None):
            out += self.paint_loop(p, x, y, loop)

            x = out[-1][1].right() + S(8)

        fade = self.player.fading() if self.player.active else None

        if fade is not None:
            self.paint_fade(p, x, y, fade)

        return out

    def paint_fade_only(self, p: QPainter, W: int, H: int) -> None:
        """The crossfade pill alone, where the pills start, while the others are hidden."""
        self.u = self.page_scale(W, H)
        fade = self.player.fading()

        if fade is not None:
            self.paint_fade(p, self.S(20), self.S(20), fade)

    def paint_fade(self, p: QPainter, x: float, y: float, fade) -> None:
        """While songs crossfade: a pill saying so, filling as the fade goes."""
        S = self.S
        n, k, why = fade
        said = f"Crossfade {n:.1f} s" + (f" · {why}" if why else "")
        fm = self.fm(12.5, W_.DemiBold)
        r = QRectF(x, y, S(40) + fm.horizontalAdvance(said) + S(14), S(40))

        self.chip(p, r, False)

        tint = QColor(self.accent()[1])

        tint.setAlphaF(0.35)
        self.rr(p, QRectF(r.x() + S(3), r.y() + S(3), (r.width() - S(6)) * k, r.height() - S(6)), S(17), tint)
        self.icon(p, "shuffle", QRectF(x, y, S(40), S(40)).adjusted(S(12), S(12), -S(12), -S(12)), self.a(0.85))
        self.text(p, QRectF(x + S(42), y, fm.horizontalAdvance(said) + S(6), S(40)), said, 12.5,
                  W_.DemiBold, self.a(0.8), elide=False)
        self.v.update()                 # it fills while it lasts

    def paint_loop(self, p: QPainter, x: float, y: float, loop) -> list:
        """The loop's pill, while one is set: its span, and a click ends it."""
        S, pos = self.S, self.v.mouse_pos

        def t(sec: float) -> str:
            return f"{int(sec) // 60}:{int(sec) % 60:02d}"

        off = self.v.track_offset()
        said = (f"{t(loop.span[0] + off)} – {t(loop.span[1] + off)}" if loop.on
                else f"from {t(loop.mark + off)}")
        fm = self.fm(12.5, W_.DemiBold)
        r = QRectF(x, y, S(40) + fm.horizontalAdvance(said) + S(14), S(40))
        hot = r.contains(pos)

        self.chip(p, r, hot)

        tint = self.accent()[1]
        mark = QRectF(x, y, S(40), S(40))

        if loop.on:
            self.rr(p, mark.adjusted(S(4), S(4), -S(4), -S(4)), S(16), tint if not hot else tint.lighter(112))

        self.icon(p, "repeat", mark.adjusted(S(12), S(12), -S(12), -S(12)),
                  DARK if loop.on else self.a(1.0 if hot else 0.85))
        self.text(p, QRectF(mark.right() + S(2), y, fm.horizontalAdvance(said) + S(6), S(40)), said, 12.5,
                  W_.DemiBold, self.a(0.95 if hot else 0.75), elide=False)
        return [("loop", r)]

    def paint_sing(self, p: QPainter, x: float, y: float) -> list:
        """The Sing pill beside Search: the mic switches it (lit while on),
        and while it is on a bar sets how much of the vocal stays."""
        S, v = self.S, self.v
        on, pos = bool(v.home_sing), v.mouse_pos
        pct = v.sing_drag if v.sing_drag is not None else int(v.home_sing_vocal)
        fm = self.fm(12.5, W_.DemiBold)
        lw = fm.horizontalAdvance("100%") + S(2)
        r = QRectF(x, y, S(40) + (S(116) + lw if on else 0), S(40))
        mic = QRectF(x, y, S(40), S(40))
        over = mic.contains(pos)

        self.chip(p, r, over and not on)

        tint = self.accent()[1]

        if on:                              # the same glass as its neighbours; only the mic is lit
            self.rr(p, mic.adjusted(S(4), S(4), -S(4), -S(4)), S(16),
                    tint if not over else tint.lighter(112))

        self.icon(p, "mic", mic.adjusted(S(12), S(12), -S(12), -S(12)),
                  DARK if on else self.a(1.0 if over else 0.85))

        out = [("sing", mic)]

        if on:
            bar = QRectF(mic.right() + S(6), r.center().y() - S(2), S(92), S(4))
            hot = v.sing_drag is not None or bar.adjusted(-S(6), -S(12), S(6), S(12)).contains(pos)

            self.rr(p, bar, S(2), self.a(0.18))

            done = QRectF(bar.x(), bar.y(), bar.width() * pct / 100.0, bar.height())

            self.rr(p, done, S(2), tint)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(INK)
            p.drawEllipse(QPointF(done.right(), bar.center().y()), S(6 if hot else 4.5), S(6 if hot else 4.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            self.text(p, QRectF(bar.right() + S(8), r.y(), lw, r.height()), f"{pct}%", 12.5, W_.DemiBold,
                      self.a(0.95 if hot else 0.7), Qt.AlignmentFlag.AlignRight, elide=False)
            out.append(("sing_level", bar.adjusted(-S(self.SING_SLACK), -S(14), S(self.SING_SLACK), S(14))))

        return out

    def paint_take(self, p: QPainter, x: float, y: float) -> list:
        """The record button beside the Sing pill: while it records, how long it has."""
        S, take = self.S, self.v.taker.take
        said = ""

        if take is not None:
            said = f"{int(take.secs()) // 60}:{int(take.secs()) % 60:02d}"

        w = S(40) + (self.fm(12.5, W_.DemiBold).horizontalAdvance("00:00") + S(6) if said else 0)
        r = QRectF(x, y, w, S(40))
        hot = r.contains(self.v.mouse_pos)

        self.chip(p, r, hot)

        mid = QPointF(x + S(20), r.center().y())
        red = QColor(255, 69, 58)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(red if said or hot else self.a(0.85))
        if said:                            # recording: what a press does is stop
            p.drawRoundedRect(QRectF(mid.x() - S(6), mid.y() - S(6), S(12), S(12)), S(3), S(3))
        else:
            p.drawEllipse(mid, S(6.5), S(6.5))

        p.setBrush(Qt.BrushStyle.NoBrush)
        if said:
            self.text(p, QRectF(x + S(36), y, r.right() - x - S(36), S(40)), said, 12.5, W_.DemiBold,
                      self.a(0.95), elide=False)

        return [("take", r)]
