"""The playback buttons."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen

import home_page as HP
from drawing import home_icons as HI
from ..defaults import TRANSPORT_PLACES
from ..tuning import mono


class TransportBar:
    """The playback buttons."""

    def _io_says(self, what: str) -> bool:
        """LocalOverlay's mine / on_air / remote_name, False on any other transport."""
        return bool(getattr(self.clock.io, what, lambda: False)())

    def held_ctl(self, key: str, actual, tid: str | None = None):
        """What a control shows: what was just pressed, until the player says
        the same, the hold runs out or the song changes; else what it says."""
        got = self._ctl_held.get(key)

        if got is None:
            return actual

        want, until, for_tid = got

        if mono() > until or want == actual or (for_tid is not None and for_tid != tid):
            self._ctl_held.pop(key, None)
            return actual

        return want

    def loops_now(self) -> tuple:
        """(shuffle, repeat) for the buttons; None for one the player has not got."""
        if (self._io_says("remote_name") or self._io_says("on_air")
                or self.editor_position() is not None):
            return None, None

        if self._io_says("mine"):
            lp = self.local_player

            return bool(lp.shuffle), lp.repeat

        return (self.held_ctl("shuffle", self.clock.shuffle),
                self.held_ctl("repeat", self.clock.repeat))

    def np_liked(self) -> bool | None:
        """The heart: just pressed, else Spotify's own where its port says it,
        else the library's. None: no heart (a station, the editor, no song)."""
        if (self.editor_position() is not None or self._io_says("on_air")
                or not (self.clock.meta or {}).get("title")):
            return None

        actual = self.clock.liked

        if actual is None:
            home = self._home                   # not made here: only read if it is there
            actual = bool(home is not None and home.is_liked(home.np_item()))

        return bool(self.held_ctl("like", actual, self.clock.tid or ""))

    def vol_level(self) -> float | None:
        return (self.vol_drag if self.vol_drag is not None else
                self.vol_want if self.vol_want is not None else self.clock.volume)

    def transport_buttons(self, volume: bool = True) -> list:
        """The controls as they apply now, left to right: (kind, icon, lit),
        lit None where the button is not on or off."""
        playing = self.shown_playing()

        if self.editor_position() is not None:
            return [("play", "pause" if playing else "play", None)]

        radio = self._io_says("on_air")
        shuffle, repeat = self.loops_now()
        out = []

        if shuffle is not None:
            out.append(("shuffle", "shuffle", bool(shuffle)))

        if not radio:
            out.append(("prev", "prev", None))

        out.append(("play", "pause" if playing else "play", None))
        if not radio:
            out.append(("next", "next", None))

        if repeat is not None:
            out.append(("repeat", "repeat1" if repeat == "one" else "repeat", repeat != "off"))

        liked = self.np_liked()

        if liked is not None:
            out.append(("like", "heartF" if liked else "heart", liked))

        if not radio:
            out.append(("queue", "queue", None))

        lp = getattr(self, "local_player", None)

        if lp is not None and lp.active and not self.classic():
            out.append(("fx", "eq", bool(self.fx_on)))      # the Stereo Enhancer's popover

        vol = self.vol_level() if volume else None

        if vol is not None:
            out.append(("volume", "volx" if vol <= 0.001 else "vol", None))

        return out

    def transport_place(self, panel: float) -> str | None:
        """Where the controls go this frame: "np" (in the panel, card or bar),
        "pill" (the bottom), or None."""
        t = self.transport

        if (t not in TRANSPORT_PLACES[:3] or not (self.clock.meta or {}).get("title")
                or (self.overlay() and not self.dr_open())):
            return None

        if t == "now playing":
            if self.np_layout == "bar" or (panel and self.np_layout in ("panel", "card")):
                return "np"

            t = "bottom on hover"

        if t == "bottom on hover" and not self.ctl_awake():
            return None

        return "pill"

    def ctl_awake(self) -> bool:
        """Whether the hover pill shows: the pointer moved in the last 3 s,
        rests on the pill, or drags its volume."""
        if mono() - self.last_move < 3.0 or self.vol_drag is not None:
            return True

        box = self.transport_box

        return bool(box is not None and self.underMouse() and box.contains(self.mouse_pos))

    def transport_here(self) -> list | None:
        """The buttons for the now-playing layout drawing them, or None. No
        volume button where its slider is drawn beside them already."""
        if self._tr_place != "np":
            return None

        return self.transport_buttons(volume=not self.vol_known()) or None

    # The row: previous, play and next at full size in the middle, shuffle and
    # repeat smaller beside them; the heart at the left end, up next and
    # volume at the right, as small as shuffle.
    T_MAIN = ("prev", "play", "next")

    T_LEFT = ("like",)

    T_RIGHT = ("queue", "fx", "volume")

    @classmethod
    def _t_box(cls, kind: str, h: float) -> float:
        """A button's square at row height h."""
        return h if kind == "play" else h * 0.84 if kind in cls.T_MAIN else h * 0.62

    @classmethod
    def transport_parts(cls, btns: list) -> tuple[list, list, list]:
        """(left end, middle, right end) of the row."""
        return ([b for b in btns if b[0] in cls.T_LEFT],
                [b for b in btns if b[0] not in cls.T_LEFT + cls.T_RIGHT],
                [b for b in btns if b[0] in cls.T_RIGHT])

    @classmethod
    def _t_gap(cls, was: str, kind: str, h: float) -> float:
        """The room between two buttons: the big three close together, a small
        one a little apart from them, small ones closest."""
        big, big_was = kind in cls.T_MAIN, was in cls.T_MAIN

        if big != big_was:
            return h * 0.18

        return h * (0.08 if big else 0.04)

    @classmethod
    def _t_span(cls, group: list, h: float) -> float:
        """How wide a group of buttons is side by side."""
        w, was = 0.0, None

        for kind, _i, _l in group:
            if was is not None:
                w += cls._t_gap(was, kind, h)

            w += cls._t_box(kind, h)

            was = kind

        return w

    @classmethod
    def transport_width(cls, btns: list, h: float) -> float:
        """The narrowest row _paint_transport lays `btns` out in at height h:
        the middle centred, both ends as wide as the wider one."""
        left, mid, right = cls.transport_parts(btns)
        side = max(cls._t_span(left, h), cls._t_span(right, h))

        return cls._t_span(mid, h) + (2 * (side + h * 0.35) if side else 0.0)

    def _paint_transport(self, p, row: QRectF, btns: list) -> None:
        """The controls in `row`, sized to its height and shrunk to fit its
        width: the middle centred, the ends against the row's ends. Lit ones
        in the cover's tint, with a dot under shuffle and repeat."""
        h = row.height()
        k = min(1.0, row.width() / max(1.0, self.transport_width(btns, h)))

        h *= k

        left, mid, right = self.transport_parts(btns)
        cy = row.center().y()
        pal = self.palette
        light = HP.shade(pal[0], 0.83, 0.55) if pal else QColor(HP.PINK)
        mp = self.mouse_pos

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for group, x in ((mid, row.center().x() - self._t_span(mid, h) / 2),
                         (left, row.left()),
                         (right, row.right() - self._t_span(right, h))):
            was = None

            for kind, icon, lit in group:
                if was is not None:
                    x += self._t_gap(was, kind, h)

                s = self._t_box(kind, h)
                box = QRectF(x, cy - s / 2, s, s)

                self.transport_rects.append((kind, box))

                hot = mp is not None and box.contains(mp)
                c = box.center()

                p.setPen(Qt.PenStyle.NoPen)
                if hot:
                    p.setBrush(QColor(234, 234, 234, 26))
                    p.drawEllipse(box)

                if kind == "play":
                    g = s * 0.36
                    ink = QColor(234, 234, 234, 255 if hot else 240)
                elif kind in self.T_MAIN:
                    g = s * 0.31
                    ink = QColor(234, 234, 234, 255 if hot else 225)
                else:
                    g = s * 0.26
                    ink = light if lit else QColor(234, 234, 234, 255 if hot else 160)

                nudge = s * 0.03 if icon == "play" else 0.0     # the triangle's own middle

                HI.draw(p, icon, QRectF(c.x() - g + nudge, c.y() - g, g * 2, g * 2), ink)
                if lit and kind in ("shuffle", "repeat"):
                    r = max(1.3, s * 0.035)

                    p.setBrush(light)
                    p.drawEllipse(QPointF(c.x(), c.y() + g + s * 0.13), r, r)

                x += s

                was = kind

        p.restore()

    def _paint_transport_pill(self, p, W: int, H: int) -> None:
        """The controls on a pill of glass at the bottom of the lyrics, above
        the bar layout's bar; in what the settings drawer leaves uncovered."""
        btns = self.transport_buttons()

        if not btns:
            return

        u = self.pill_scale(W, H)
        h, pad = 42.0 * u, 7.0 * u
        lo, hi = self.dr_free(W)
        x0, x1 = max(lo, self._lyr_x()), min(hi, self._lyr_x() + self._lyr_width())

        if x1 - x0 < 240:
            x0, x1 = lo, hi

        w = min(self.transport_width(btns, h) + pad * 2.6, x1 - x0 - 16)
        bottom = H - max(18.0, H * 0.028)

        if self._np_floor is not None:           # the bar's dock, the backdrop's progress line
            bottom = min(bottom, self._np_floor - max(12.0, H * 0.015))

        box = QRectF(x0 + (x1 - x0 - w) / 2, bottom - h - pad * 2, w, h + pad * 2)
        hot = self.mouse_pos is not None and box.contains(self.mouse_pos)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(234, 234, 234, 70 if hot else 41), 1))
        p.setBrush(QColor(16, 16, 21, 225 if hot else 200))
        p.drawRoundedRect(box, box.height() / 2, box.height() / 2)
        p.restore()
        self._paint_transport(p, box.adjusted(pad * 1.3, pad, -pad * 1.3, -pad), btns)

        self.transport_box = box
        self._pill_top = box.top()

    def _paint_vol_pop(self, p) -> None:
        """The volume button's slider: on a little glass bar above the button
        while it or the bar is pointed at, a moment after, or while dragged."""
        btn = next((r for k, r in self.transport_rects if k == "volume"), None)
        was, self._vol_pop_rect = self._vol_pop_rect, None

        if btn is None or self.view != "lyrics":
            return

        mp = self.mouse_pos

        if ((mp is not None and (btn.contains(mp) or (was is not None and was.adjusted(-8, -10, 8, 10).contains(mp))))
                or (self.vol_drag is not None and was is not None)):
            self._vol_pop_at = mono()

        if mono() - self._vol_pop_at > 0.45:
            return

        s = btn.width()
        w, h = max(120.0, s * 4.4), s * 0.84
        x = max(8.0, min(self.width() - w - 8.0, btn.center().x() - w / 2))
        box = QRectF(x, btn.top() - h - s * 0.2, w, h)

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor(234, 234, 234, 60), 1))
        p.setBrush(QColor(16, 16, 21, 232))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.restore()
        self._paint_volume(p, QRectF(box.x() + h * 0.55, box.center().y() - 2, w - h * 1.1, 4))

        self._vol_pop_rect = box

    def _paint_volume_marked(self, p, span: QRectF, s: float) -> None:
        """The volume line with a speaker in front of it, so a bare line reads
        as the volume; the speaker mutes and unmutes ("mute" in
        transport_rects). `span` holds both."""
        vol = self.vol_level()

        if vol is None:
            return

        icon = QRectF(span.x(), span.center().y() - s / 2, s, s)
        hit = icon.adjusted(-5, -5, 5, 5)
        hot = self.mouse_pos is not None and hit.contains(self.mouse_pos)

        HI.draw(p, "volx" if vol <= 0.001 else "vol", icon,
                QColor(234, 234, 234, 240 if hot else 150))
        self.transport_rects.append(("mute", hit))

        gap = s * 0.55

        self._paint_volume(p, QRectF(span.x() + s + gap, span.y(),
                                     max(20.0, span.width() - s - gap), span.height()))

    def transport_at(self, pos) -> str | None:
        """The control under `pos` as last drawn: a button's kind, "pop" (the
        volume button's slider), "box" (the pill between buttons), or None."""
        if self.view != "lyrics" or pos is None:
            return None

        pop = self._vol_pop_rect

        if pop is not None and pop.adjusted(-6, -6, 6, 6).contains(pos):
            return "pop"

        for kind, r in self.transport_rects:
            if r.contains(pos):
                return kind

        box = self.transport_box

        return "box" if box is not None and box.contains(pos) else None

    def transport_press(self, kind: str) -> None:
        self.last_move = mono()

        if kind == "play":
            self.player_do("PlayPause")
        elif kind in ("prev", "next"):
            self.skip_at = mono()

            self.player_do("Previous" if kind == "prev" else "Next")
        elif kind in ("shuffle", "repeat"):
            self.toggle_loop(kind.capitalize())
        elif kind == "like":
            self.np_like()
        elif kind == "queue":
            self.open_browse("queue")
        elif kind == "fx":
            self.fx_menu()
        elif kind in ("volume", "mute"):
            self.toggle_mute()

        self.update()

    def toggle_loop(self, name: str) -> None:
        """Shuffle or Repeat from the lyrics page: the local player's own, or
        the player's through its transport, shown at once (held_ctl)."""
        shuffle, repeat = self.loops_now()
        now = shuffle if name == "Shuffle" else repeat

        if now is None:
            return

        if self._io_says("mine"):
            lp = self.local_player

            if name == "Shuffle":
                lp.set_shuffle(not lp.shuffle)

                self.home_shuffle = lp.shuffle
            else:
                lp.repeat = self.home_repeat = self.REPEAT_NEXT.get(lp.repeat, "off")
        else:
            want = (not now) if name == "Shuffle" else self.REPEAT_NEXT.get(now, "off")

            if not self.clock.command(name):
                self.toast("this player cannot change that from here")
                return

            self._ctl_held[name.lower()] = (want, mono() + self.CTL_HOLD, None)

        shuffle, repeat = self.loops_now()

        self.toast(("shuffle on" if shuffle else "shuffle off") if name == "Shuffle"
                   else {"all": "repeat on", "one": "repeat this song"}.get(repeat, "repeat off"))

    def np_like(self) -> None:
        """The heart: liked or not in the library, and in Spotify too for a
        Spotify song (Home.like), starting from what the heart showed."""
        shown = bool(self.np_liked())
        home = self.homep()
        item = home.np_item()

        if not home.likeable(item):
            self.toast("nothing to like here")
            return

        uri = item.get("uri") or ""

        if home.is_liked(item) != shown:
            # Spotify's heart and Home's copy disagree: Home is behind it.
            if uri.startswith("spotify:track:"):
                (home.liked.add if shown else home.liked.discard)(uri)

            if home.is_liked(item) != shown:
                home.library.like(item, shown)

        home.like(item)

        on = home.is_liked(item)
        self._ctl_held["like"] = (on, mono() + self.LIKE_HOLD, self.clock.tid or "")

        self.toast("added to Liked songs" if on else "removed from Liked songs")

    def toggle_mute(self) -> None:
        """The volume button: to silence, and back to where it was."""
        at = self.vol_level()

        if at is None:
            return

        if at > 0.001:
            self._unmute_to = at
            self.vol_want = 0.0
        else:
            self.vol_want = self._unmute_to or 0.5

        self.flush_volume()
        self.toast("muted" if self.vol_want == 0.0 else f"volume {self.vol_want * 100:.0f}%")
