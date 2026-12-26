"""The Sound page: the Stereo Enhancer in full (MusicBee's "Equaliser and DSP effects" window, as a
page of the home screen). The EQ's bands and preamp as sliders with the curve they make, each
effect's settings, Headphone sound, the user's presets and the rules that pick one. Mixed into
home_page.Home; its settings and their way to the player are fx_control.Fx's."""

from __future__ import annotations

import math
import sys

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QCursor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QFileDialog, QInputDialog, QMenu

from sound import enhancer as E

W_ = QFont.Weight
INK = QColor(236, 234, 238)
SPACES = [("off", "Off"), ("crossfeed", "Crossfeed"), ("spatial", "Spatial")]

# (field, label, lo, hi, format, step) of each effect's sliders, by card
CARDS = [
    ("Bass", "speaker", [("bass", "Boost", 0.0, E.GAIN_MOST, "+{:.1f} dB", 0.5),
                         ("bass_harm", "Harmonics", 0.0, 1.0, "{:.0%}", 0.05)],
     "A low shelf at 100 Hz; harmonics make the low end heard on small speakers."),
    ("Clarity", "sparkle", [("clarity", "Treble", -6.0, E.GAIN_MOST, "{:+.1f} dB", 0.5),
                            ("excite", "Exciter", 0.0, 1.0, "{:.0%}", 0.05)],
     "A high shelf at 6 kHz, and a little saturation of the top."),
    ("Loudness", "gauge", [("comp", "Amount", 0.0, 1.0, "{:.0%}", 0.05)],
     "Brings loud and quiet parts closer: for late at night, or a noisy room."),
    ("Stereo", "width", [("width", "Width", 0.0, 2.0, "{:.0%}", 0.05),
                         ("width_top", "Highs", 0.0, 2.0, "{:.0%}", 0.05),
                         ("centre", "Centre", E.CENTRE_LO, E.CENTRE_HI, "{:+.1f} dB", 0.5),
                         ("balance", "Balance", -1.0, 1.0, "", 0.05)],
     "Highs: the width over 2.5 kHz. Centre: the voice, not the bass."),
    ("Widening", "headphones", [("mono_widen", "Mono songs", 0.0, 1.0, "{:.0%}", 0.05),
                                ("speakers", "Speakers", 0.0, 1.0, "{:.0%}", 0.05)],
     "Speakers: laptop or desk speakers, not headphones."),
]
METER_HZ = 20                   # the stereo image's frames a second, while the Sound page shows it
CHANNELS = [("stereo", "Stereo"), ("mono", "Mono"), ("swap", "Swapped")]


def channels(s: E.State) -> str:
    return "mono" if s.mono else ("swap" if s.swap else "stereo")


def show_value(field: str, fmt: str, val: float) -> str:
    if field == "balance":
        return "Even" if abs(val) < 0.005 else f"{'L' if val < 0 else 'R'} {abs(val):.0%}"

    return fmt.format(val)


class SoundPage:
    """Mixed into Home."""

    def page_sound(self, p: QPainter, x: float, y: float, w: float, L: dict) -> float:
        S, fx = self.S, self.fx
        s = fx.state()
        on = bool(self.v.fx_on)
        acc, light = self.accent()
        yh = y
        y = self.title(p, x, y, w, "Sound", fx.status())
        # on / off, top right
        sw = QRectF(x + w - S(56), yh + S(12), S(56), S(30))

        self.switch(p, sw, on)
        self.hit("fx_on", None, sw)
        y += S(16)

        # preset bar
        bx = x
        b = self.button(p, bx, y, fx.preset_name(), "fx_preset", icon="list", style="soft", h=38, px=15)
        bx = b.right() + S(8)
        b = self.button(p, bx, y, "Save as…", "fx_save", icon="plus", style="ghost", h=38, px=15)
        bx = b.right() + S(4)

        self.button(p, bx, y, "Reset", "fx_reset", icon="x", style="ghost", h=38, px=15)
        self.seg(p, x + w, y + S(1), [("10", "10 bands"), ("15", "15 bands")], str(len(s.bands)),
                 "fx_bands", right=True, h=36)
        y += S(56)

        y = self._eq_card(p, x, y, w, s, on, light)

        y += S(20)

        # effects, two to a row where there is room
        cols = 2 if self.bp in ("L", "M") else 1
        gap = S(18)
        cw = (w - gap * (cols - 1)) / cols
        cards = list(CARDS) + [("Room", "home", None, ""), ("Headphone sound", "headphones", None, "")]
        row_y, row_h = y, 0.0

        for i, card in enumerate(cards):
            c = i % cols

            if c == 0 and i:
                row_y += row_h + gap

                row_h = 0.0

            h = self._fx_card(p, x + c * (cw + gap), row_y, cw, card, s, on, light)
            row_h = max(row_h, h)

        y = row_y + row_h + S(20)

        y += self._meter_card(p, x, y, w, on, light)
        y += S(28)

        y = self._presets_card(p, x, y, w)

        y += S(20)

        y = self._rules_card(p, x, y, w)
        y = self._plugins_card(p, x, y, w, s)

        y += S(20)

        y = self._more_card(p, x, y, w)

        return y + S(40)

    # ---- the EQ
    def _eq_card(self, p, x, y, w, s: E.State, on: bool, light: QColor) -> float:
        S = self.S
        h = S(260)
        card = QRectF(x, y, w, h)

        self.rr(p, card, S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(22), y + S(14), w, S(26)), "Equaliser", 18, W_.Black)
        self.text(p, QRectF(x + S(22), y + S(14), w - S(44), S(26)), "drag a band; ±12 dB", 13, W_.Medium,
                  self.a(0.5), Qt.AlignmentFlag.AlignRight)

        top, bot = y + S(56), y + h - S(44)
        mid = (top + bot) / 2
        n = len(s.bands)
        pre_w = S(70)
        gx, gw = x + S(22) + pre_w, w - S(44) - pre_w

        # 0 dB and ±6 dB lines
        for d in (-6, 0, 6):
            yy = mid - d / E.GAIN_MOST * (bot - top) / 2

            p.setPen(QPen(self.a(0.14 if d == 0 else 0.06), 1))
            p.drawLine(QPointF(gx, yy), QPointF(gx + gw, yy))

        col = light if on else self.a(0.5)

        # preamp
        self._vslider(p, QRectF(x + S(22) + S(18), top, S(24), bot - top), s.preamp, "preamp", -1,
                      "Pre", col, on)

        bw = gw / n

        for k, g in enumerate(s.bands):
            cx = gx + bw * (k + 0.5)
            f = s.freqs()[k]

            self._vslider(p, QRectF(cx - S(12), top, S(24), bot - top), g, "bands", k,
                          E.hz_label(f), col, on)

        # the curve the bands, bass, clarity and preamp make
        try:
            freqs, db = E.response(s, 48000, 160)
        except Exception:                   # noqa: BLE001  scipy missing: the sliders alone
            return y + h

        lo, hi = math.log(s.freqs()[0] / 1.4), math.log(s.freqs()[-1] * 1.4)
        path = QPainterPath()

        for f, d in zip(freqs, db):
            xx = gx + (math.log(f) - lo) / (hi - lo) * gw

            if gx <= xx <= gx + gw:
                yy = mid - max(-1.15, min(1.15, d / E.GAIN_MOST)) * (bot - top) / 2

                path.lineTo(xx, yy) if path.elementCount() else path.moveTo(xx, yy)

        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 200 if on else 90), self.S(2)))
        p.drawPath(path)
        return y + h

    def _vslider(self, p, r: QRectF, val: float, field: str, idx: int, label: str, col: QColor, on: bool) -> None:
        S = self.S
        mid = r.center().y()
        t = QRectF(r.center().x() - S(2), r.y(), S(4), r.height())

        self.rr(p, t, S(2), self.a(0.10))

        yy = mid - val / E.GAIN_MOST * r.height() / 2
        a, b = sorted((yy, mid))

        self.rr(p, QRectF(t.x(), a, t.width(), max(1.0, b - a)), S(2), QColor(col.red(), col.green(), col.blue(), 140))

        hot = self.hot("fxd_" + field, (field, idx, QRectF(r), -E.GAIN_MOST, E.GAIN_MOST, True))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255) if on else self.a(0.7))
        p.drawEllipse(QPointF(r.center().x(), yy), S(8 if hot else 7), S(8 if hot else 7))
        self.text(p, QRectF(r.center().x() - S(24), r.bottom() + S(8), S(48), S(16)), label, 11.5, W_.DemiBold,
                  self.a(0.5), Qt.AlignmentFlag.AlignHCenter)
        if hot or (self.pressed and self.pressed[0] == "fxd_" + field and self.pressed[1][1] == idx):
            self.text(p, QRectF(r.center().x() - S(30), r.y() - S(20), S(60), S(16)), f"{val:+.1f}", 11.5,
                      W_.Bold, INK, Qt.AlignmentFlag.AlignHCenter)

        self.hit("fxd_" + field, (field, idx, QRectF(r), -E.GAIN_MOST, E.GAIN_MOST, True),
                 r.adjusted(-S(6), -S(10), S(6), S(10)))

    # ---- effects
    def _fx_card(self, p, x, y, w, card, s: E.State, on: bool, light: QColor) -> float:
        S = self.S
        name, icon, sliders, note = card
        rows = len(sliders) if sliders else 1
        extra = 1 if name == "Room" and s.room != "off" else (2 if name == "Stereo" else 0)
        h = S(64) + (rows + extra) * S(44) + (S(24) if note or name == "Headphone sound" else S(6))
        r = QRectF(x, y, w, h)

        self.rr(p, r, S(14), self.a(0.05), self.a(0.10))
        self.icon(p, icon, QRectF(x + S(20), y + S(18), S(20), S(20)), self.a(0.8))
        self.text(p, QRectF(x + S(50), y + S(14), w - S(70), S(28)), name, 17, W_.Black)

        yy = y + S(56)

        if name == "Room":
            self.seg(p, x + S(20), yy, [(k, k.capitalize() if k != "off" else "Off") for k in E.ROOMS], s.room,
                     "fx_room", h=34, px=14)
            yy += S(44)
            if s.room != "off":
                self._hslider(p, x + S(20), yy, w - S(40), "room_mix", "Level", s.room_mix, 0.0, 1.0,
                              "{:.0%}", on, light)
                yy += S(44)

            return h

        if name == "Headphone sound":
            self.seg(p, x + S(20), yy, SPACES, self.v.home_space if self.v.home_space in dict(SPACES) else "off",
                     "fx_space", h=34, px=14)

            note = self.space_note() or "Crossfeed blends the sides as speakers do; spatial places them around you."

            self.text(p, QRectF(x + S(20), yy + S(42), w - S(40), S(18)), note, 12.5, W_.Medium, self.a(0.5))
            return h

        for field, label, lo, hi, fmt, _step in sliders:
            self._hslider(p, x + S(20), yy, w - S(40), field, label, getattr(s, field), lo, hi, fmt, on, light)
            yy += S(44)

        if name == "Stereo":
            self.seg(p, x + S(20), yy, CHANNELS, channels(s), "fx_chan", h=34, px=14)
            yy += S(44)
            self.text(p, QRectF(x + S(20), yy, w - S(110), S(30)), "Mono bass when wider", 14, W_.DemiBold,
                      self.a(0.9 if on else 0.55))

            sw = QRectF(x + w - S(20) - S(50), yy + S(2), S(50), S(26))

            self.switch(p, sw, s.bass_mono)
            self.hit("fx_bassmono", None, sw)
            yy += S(44)

        if name == "Widening":
            st = self.player.fx_stats() if on else {}
            out = self.fx.out

            if s.speakers and out["kind"] == "headphones":
                note = f"Headphones ({out['name']}): Speakers is paused."
            elif s.speakers and out["kind"]:
                note = f"Widening {out['name']}."
            elif s.mono_widen and st.get("mono_src"):
                note = "This song is mono: it is being widened."

        if note:
            self.text(p, QRectF(x + S(20), yy, w - S(40), S(18)), note, 12.5, W_.Medium, self.a(0.5))

        return h

    # ---- the stereo image
    def meter_live(self) -> bool:
        """The meter has something to show: the Sound page with the enhancer on the player."""
        return (self.page == "sound" and bool(self.v.fx_on) and self.player.fx_heard() == ""
                and len(self.player.fx_stats().get("scope", ())) > 0)

    def _meter_card(self, p, x, y, w, on: bool, light: QColor) -> float:
        """A goniometer (each moment of sound as a dot: up is the middle, sideways the sides,
        the left and right diagonals the channels) and how alike the two sides are."""
        S = self.S
        st = self.player.fx_stats() if on else {}
        pts = st.get("scope")
        live = pts is not None and len(pts) > 0
        h = S(212) if live else S(96)
        r = QRectF(x, y, w, h)

        self.rr(p, r, S(14), self.a(0.05), self.a(0.10))
        self.icon(p, "width", QRectF(x + S(20), y + S(18), S(20), S(20)), self.a(0.8))
        self.text(p, QRectF(x + S(50), y + S(14), w - S(70), S(28)), "Stereo image", 17, W_.Black)
        if not live:
            self.text(p, QRectF(x + S(20), y + S(54), w - S(40), S(22)),
                      "Shows the sound while the enhancer plays it in Mild Lyrics' own player.", 13.5,
                      W_.Medium, self.a(0.5))
            return h

        side = S(140)
        box = QRectF(x + S(20), y + S(56), side, side)

        self.rr(p, box, S(8), self.a(0.04))

        c = box.center()

        p.setPen(QPen(self.a(0.10), 1))
        p.drawLine(QPointF(c.x(), box.top()), QPointF(c.x(), box.bottom()))
        p.drawLine(QPointF(box.left(), box.top()), QPointF(box.right(), box.bottom()))
        p.drawLine(QPointF(box.right(), box.top()), QPointF(box.left(), box.bottom()))
        for t, at in (("L", QPointF(box.left() + S(4), box.top() + S(2))),
                      ("R", QPointF(box.right() - S(14), box.top() + S(2)))):
            self.text(p, QRectF(at.x(), at.y(), S(12), S(14)), t, 11, W_.Bold, self.a(0.4))

        import numpy as np

        a = np.asarray(pts, dtype=np.float64)
        sx, sy = (a[:, 0] - a[:, 1]) * 0.7071, (a[:, 0] + a[:, 1]) * 0.7071
        peak = float(np.max(np.abs(np.concatenate([sx, sy])))) if len(a) else 0.0
        g = getattr(self, "_scope_gain", 1.0)
        want = 1.0 / max(peak, 0.02)                # filled, eased so it does not jump
        g = want if want < g else g + (want - g) * 0.08
        self._scope_gain = g
        half = side / 2 - S(4)
        poly = QPolygonF([QPointF(c.x() + float(u) * g * half, c.y() - float(v) * g * half)
                          for u, v in zip(sx, sy)])
        col = QColor(light)

        col.setAlpha(150)
        p.setPen(QPen(col, max(1.0, S(1.5))))
        p.drawPoints(poly)

        # correlation
        corr = max(-1.0, min(1.0, float(st.get("corr", 1.0))))
        bx = box.right() + S(28)
        bw = r.right() - S(20) - bx

        self.text(p, QRectF(bx, box.top(), bw, S(22)), "How alike left and right are", 14, W_.DemiBold,
                  self.a(0.9))

        t = QRectF(bx, box.top() + S(40), bw, S(6))

        self.rr(p, t, S(3), self.a(0.12))

        mid = t.x() + t.width() / 2
        at = mid + corr * t.width() / 2
        warn = corr < 0
        fill = QColor(230, 120, 90) if warn else light

        self.rr(p, QRectF(min(mid, at), t.y(), abs(at - mid), t.height()), S(3), fill)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QPointF(at, t.center().y()), S(6), S(6))
        for lbl, fx_ in (("-1", t.x()), ("0", mid - S(6)), ("+1", t.right() - S(16))):
            self.text(p, QRectF(fx_, t.bottom() + S(8), S(24), S(16)), lbl, 11.5, W_.DemiBold, self.a(0.45))

        if corr > 0.9:
            word = "Nearly mono"
        elif corr > 0.3:
            word = "Stereo"
        elif corr >= 0:
            word = "Very wide"
        else:
            word = "Out of phase: it may sound thin, and lose sound in mono"

        if st.get("mono_src"):
            word += " · a mono song"

        self.text(p, QRectF(bx, t.bottom() + S(34), bw, S(22)), f"{corr:+.2f}  {word}", 14, W_.DemiBold,
                  QColor(230, 120, 90) if warn else self.a(0.75))
        self.text(p, QRectF(bx, t.bottom() + S(62), bw, S(36)),
                  "Up is the middle, sideways the sides. A tall shape is narrow; a round one wide.",
                  12.5, W_.Medium, self.a(0.45))
        return h

    def _hslider(self, p, x, y, w, field, label, val, lo, hi, fmt, on, light) -> None:
        S = self.S

        self.text(p, QRectF(x, y, S(100), S(30)), label, 14, W_.DemiBold, self.a(0.9 if on else 0.55))

        t = QRectF(x + S(104), y + S(13), w - S(104) - S(76), S(4))

        self.rr(p, t, S(2), self.a(0.12))

        f = (val - lo) / (hi - lo)
        zero = (0 - lo) / (hi - lo) if lo < 0 < hi else ((1 - lo) / (hi - lo) if field in ("width", "width_top")
                                                         else 0.0)
        a, b = sorted((zero, f))

        self.rr(p, QRectF(t.x() + t.width() * a, t.y(), t.width() * (b - a), t.height()), S(2),
                light if on else self.a(0.5))

        payload = (field, -1, QRectF(t), lo, hi, False)
        hot = self.hot("fxd_" + field, payload)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255) if on else self.a(0.7))
        p.drawEllipse(QPointF(t.x() + t.width() * f, t.center().y()), S(8 if hot else 7), S(8 if hot else 7))
        self.text(p, QRectF(t.right() + S(8), y, S(68), S(30)), show_value(field, fmt, val), 13, W_.DemiBold, self.a(0.65),
                  Qt.AlignmentFlag.AlignRight)
        self.hit("fxd_" + field, payload, t.adjusted(-S(8), -S(12), S(8), S(12)))

    # ---- presets and rules
    def _presets_card(self, p, x, y, w) -> float:
        S, fx = self.S, self.fx
        mine = [n for n, own in fx.presets() if own]
        h = S(110) + max(1, len(mine)) * S(40)

        self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(22), y + S(14), w, S(28)), "Your presets", 18, W_.Black)

        b = self.button(p, x + w - S(22), y + S(12), "Export…", "fx_export", style="ghost", h=34, px=14, right=True)

        self.button(p, b.x() - S(6), y + S(12), "Import…", "fx_import", style="ghost", h=34, px=14, right=True)

        yy = y + S(58)

        if not mine:
            self.text(p, QRectF(x + S(22), yy, w - S(44), S(30)),
                      "None yet: set the sound, then Save as… to keep it here.", 14, W_.Medium, self.a(0.55))

        for n in mine:
            row = QRectF(x + S(12), yy, w - S(24), S(36))

            if self.hot("fx_use", n):
                self.rr(p, row, S(8), self.a(0.06))

            self.text(p, row.adjusted(S(10), 0, -S(140), 0), n, 15, W_.DemiBold,
                      INK if n != fx.preset_name() else self.accent()[1])
            self.hit("fx_use", n, row.adjusted(0, 0, -S(130), 0))

            bb = self.button(p, row.right(), row.y() + S(2), "", "fx_del", n, icon="trash", style="ghost", h=32,
                             right=True)

            self.button(p, bb.x() - S(2), row.y() + S(2), "", "fx_ren", n, icon="pen", style="ghost", h=32, right=True)
            yy += S(40)

        return y + h

    def _rules_card(self, p, x, y, w) -> float:
        S, v = self.S, self.v
        rules = list(v.fx_rules or [])
        h = S(150) + max(1, len(rules)) * S(38)

        self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(22), y + S(14), w, S(28)), "Presets picked for you", 18, W_.Black)

        sw = QRectF(x + w - S(22) - S(48), y + S(16), S(48), S(26))

        self.switch(p, sw, bool(v.fx_auto))
        self.hit("fx_auto", None, sw)

        yy = y + S(56)

        if not rules:
            self.text(p, QRectF(x + S(22), yy, w - S(44), S(30)),
                      "A genre (from your own files' tags) or an artist can have a preset of its own.",
                      14, W_.Medium, self.a(0.55))
            yy += S(38)

        for i, r in enumerate(rules):
            word = "Genre" if r.get("by") == "genre" else "Artist"

            self.text(p, QRectF(x + S(22), yy, w - S(100), S(34)),
                      f"{word} is {r.get('is', '')}  →  {r.get('preset', '')}", 14.5, W_.DemiBold)
            self.button(p, x + w - S(16), yy + S(1), "", "fx_rule_del", i, icon="x", style="ghost", h=32, right=True)
            yy += S(38)

        yy += S(10)

        b = self.button(p, x + S(22), yy, "Genre rule…", "fx_rule_add", "genre", icon="plus", style="soft",
                        h=36, px=14)
        b = self.button(p, b.right() + S(8), yy, "Artist rule…", "fx_rule_add", "artist", icon="plus",
                        style="soft", h=36, px=14)

        from sound import fx_control

        own = (v.fx_songs or {}).get(fx_control.song_key(self.player.current), "")

        if self.player.current:
            self.button(p, b.right() + S(8), yy, f"This song: {own or 'none'}", "fx_song", icon="music",
                        style="ghost", h=36, px=14)

        return y + h

    def _plugins_card(self, p, x, y, w, s: E.State) -> float:
        """Plugins that may be a stage of the chain (API 8): each one's switch, and how it keeps up."""
        import plugins as PL

        rows = PL.effects()

        if not rows:
            return y

        S = self.S
        h = S(70) + len(rows) * S(44)

        self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(22), y + S(14), w, S(28)), "Plugin effects", 18, W_.Black)
        self.text(p, QRectF(x + S(22), y + S(40), w - S(44), S(20)),
                  "After the room, before the limiter; on Mild Lyrics' own player only.", 13, W_.Medium,
                  self.a(0.5))

        yy = y + S(66)

        for pid, name, live in rows:
            done, missed = PL.effect_stats(pid)
            note = ("not running" if not live else
                    f"{missed} of {done + missed} blocks too late" if missed else "keeping up")

            self.text(p, QRectF(x + S(22), yy, w * 0.5, S(32)), name, 15, W_.DemiBold)
            self.text(p, QRectF(x + w * 0.45, yy, w * 0.4, S(32)), note if pid in s.plugins else "",
                      13, W_.Medium, self.a(0.5))

            sw = QRectF(x + w - S(22) - S(44), yy + S(4), S(44), S(24))

            self.switch(p, sw, pid in s.plugins)
            self.hit("fx_plugin", pid, sw)
            yy += S(44)

        return y + h

    def _more_card(self, p, x, y, w) -> float:
        """What is heard, the limiter and the delay; plugin stages and system-wide (to come)."""
        S = self.S
        st = self.player.fx_stats()
        lines = []

        if st:
            lines.append(f"Delay {st['latency_ms']:.0f} ms, taken off the lyrics' clock · limiter "
                         + (f"took up to {st['reduced_db']:.1f} dB lately" if st["reduced_db"] >= 0.1 else "at rest"))

        heard = self.player.fx_heard()

        if heard and heard != "off":
            lines.append({"not playing": "Heard on Mild Lyrics' own player; Spotify and other players are not reached"
                          + (" unless System-wide is on" if sys.platform.startswith("linux") else " (on Windows)")
                          + "."}.get(heard, f"Not heard now: {heard}."))

        linux = sys.platform.startswith("linux")
        h = S(24) + len(lines) * S(24) + S(44) * (2 if linux else 1)

        self.rr(p, QRectF(x, y, w, h), S(12), self.a(0.03))

        yy = y + S(12)

        if linux:                       # every app through a PipeWire sink of ours
            why = self.fx.system_why()
            sw = QRectF(x + w - S(20) - S(44), yy + S(4), S(44), S(24))

            self.text(p, QRectF(x + S(20), yy, w - S(100), S(32)),
                      "System-wide: Spotify, browsers and every other app too" + (f" ({why})" if why else ""),
                      14, W_.Medium, self.a(0.8 if not why else 0.45))
            self.switch(p, sw, bool(self.v.fx_system) and not why)
            if not why:
                self.hit("fx_system", None, sw)

            yy += S(44)

        sw = QRectF(x + w - S(20) - S(44), yy + S(4), S(44), S(24))      # export: off unless asked

        self.text(p, QRectF(x + S(20), yy, w - S(100), S(32)),
                  "Lyric videos (Ctrl+E) carry these settings in their sound", 14, W_.Medium, self.a(0.8))
        self.switch(p, sw, bool(self.v.fx_video))
        self.hit("fx_video", None, sw)
        yy += S(44)
        for ln in lines:
            self.text(p, QRectF(x + S(20), yy, w - S(40), S(24)), ln, 13, W_.Medium, self.a(0.6))
            yy += S(24)

        return y + h

    # ---- input
    def fx_drag(self, h, pos) -> None:
        kind, (field, idx, r, lo, hi, vertical) = h
        f = 1.0 - (pos.y() - r.y()) / max(1.0, r.height()) if vertical else (pos.x() - r.x()) / max(1.0, r.width())
        f = max(0.0, min(1.0, f))
        val = lo + f * (hi - lo)
        step = 0.5 if field in ("bands", "preamp", "bass", "clarity", "centre") else 0.05
        val = round(round(val / step) * step, 2)
        s = self.fx.state()

        if field == "bands":
            if s.bands[idx] == val:
                return

            bands = list(s.bands)
            bands[idx] = val

            self.fx.change(bands=bands)
        elif getattr(s, field) != val:
            self.fx.change(**{field: val})

        self.v.update()

    def fx_click(self, kind: str, payload) -> None:
        fx, v = self.fx, self.v

        if kind == "fx_on":
            fx.toggle()
        elif kind == "fx_preset":
            self._fx_menu([(n + ("  (yours)" if own else ""), n) for n, own in fx.presets()], fx.preset_name(),
                          fx.use_preset)
        elif kind == "fx_save":
            name, ok = QInputDialog.getText(v, "Save the sound as a preset", "Name:",
                                            text="" if fx.preset_name() in E.PRESETS else fx.preset_name())

            if ok and name.strip():
                if fx.save_as(name):
                    self.say(f"Saved as {name.strip()}")
                else:
                    self.say("That name is taken by a built-in preset")
        elif kind == "fx_reset":
            fx.reset()
        elif kind == "fx_bands":
            fx.band_count(int(payload))
        elif kind == "fx_room":
            fx.change(room=payload)
        elif kind == "fx_chan":
            fx.change(mono=payload == "mono", swap=payload == "swap")
        elif kind == "fx_bassmono":
            fx.change(bass_mono=not fx.state().bass_mono)
        elif kind == "fx_space":
            v.menu_set("home_space", payload)
        elif kind == "fx_use":
            fx.use_preset(payload)
        elif kind == "fx_del":
            fx.delete(payload)
            self.say(f"Deleted {payload}")
        elif kind == "fx_ren":
            name, ok = QInputDialog.getText(v, "Rename the preset", "New name:", text=payload)

            if ok and not fx.rename(payload, name):
                self.say("That name is taken")
        elif kind == "fx_import":
            path, _f = QFileDialog.getOpenFileName(v, "Import presets", "", "Presets (*.json)")

            if path:
                n = fx.import_file(path)

                self.say(f"{n} preset{'s' if n != 1 else ''} imported" if n else "No presets in that file")
        elif kind == "fx_export":
            path, _f = QFileDialog.getSaveFileName(v, "Export your presets", "mild-lyrics-presets.json",
                                                   "Presets (*.json)")

            if path:
                try:
                    fx.export_file(path)
                    self.say("Presets exported")
                except OSError as e:            # a folder that may not be written in
                    self.say(f"Not exported: {e}")
        elif kind == "fx_plugin":
            ids = list(fx.state().plugins)
            ids = [i for i in ids if i != payload] if payload in ids else ids + [payload]

            fx.change(plugins=ids)
        elif kind == "fx_system":
            v.fx_system = not v.fx_system

            fx.push()
            self.say("System-wide " + ("on: every app plays through the enhancer" if v.fx_system else "off"))
        elif kind == "fx_video":
            v.fx_video = not v.fx_video
        elif kind == "fx_auto":
            v.fx_auto = not v.fx_auto

            fx._song_maybe(force=True)
        elif kind == "fx_rule_add":
            t = self.player.current or {}
            guess = str(t.get("genre") or "") if payload == "genre" else str(t.get("artist") or "").split(",")[0]
            value, ok = QInputDialog.getText(v, f"A preset for a{'' if payload == 'genre' else 'n'} {payload}",
                                             "Genre:" if payload == "genre" else "Artist:", text=guess.strip())

            if ok and value.strip():
                self._fx_menu([(n, n) for n, _own in fx.presets()], "",
                              lambda n, by=payload, val=value: fx.add_rule(by, val, n))
        elif kind == "fx_rule_del":
            fx.drop_rule(int(payload))
        elif kind == "fx_song":
            from sound.fx_control import song_key

            own = (v.fx_songs or {}).get(song_key(self.player.current), "")

            self._fx_menu([("None", "")] + [(n, n) for n, _own in fx.presets()], own,
                          lambda n: fx.song_preset(n or None))

        v.update()

    def _fx_menu(self, items: list[tuple[str, str]], cur: str, do) -> None:
        m = QMenu(self.v)

        for label, key in items:
            a = m.addAction(label)

            a.setCheckable(True)
            a.setChecked(key == cur)
            a.triggered.connect(lambda _c=False, k=key: (do(k), self.v.update()))

        m.exec(QCursor.pos())
