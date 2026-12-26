"""The cover, the titles and the bars."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen

from drawing import home_icons as HI
from sound import seek_wave as SW
from renderers import TEXT
from ..artwork import split_artists
from ..pictures import mixed
from ..text_shapes import advance, face_metrics, fmt_time
from ..tuning import mono


class NowPlaying:
    """The cover, the titles and the bars."""

    # Now playing ▸ card, bar and backdrop: three other ways of laying out
    # the song itself, beside today's panel. The lyric column is the same in
    # all four; only where the cover, the title and the two bars go changes.
    @staticmethod
    def _rounded_cover(p, box: QRectF, radius: float, cover) -> None:
        """`cover` filling `box` with its corners rounded; a grey square without one."""
        path = QPainterPath()

        path.addRoundedRect(box, radius, radius)
        p.save()
        p.setClipPath(path)
        if cover:
            p.drawPixmap(box, cover, QRectF(cover.rect()))
        else:
            p.fillRect(box, QColor(234, 234, 234, 18))

        p.restore()

    def _cover_into(self, p, box: QRectF, radius: float) -> None:
        if self.halo_live():
            self._paint_art_halo(p, box)
            return

        new, old, k = self.cover_mix()

        self._rounded_cover(p, box, radius, new if old is None else old)
        if old is not None:
            was = p.opacity()

            p.setOpacity(was * k)
            self._rounded_cover(p, box, radius, new)
            p.setOpacity(was)

    COVER_WAIT = 3.0        # s the last song's cover stands at most while the next one's loads

    def cover_over(self) -> None:
        """A click goes to the other of two crossfading songs: the cover drawn now is to turn into
        that song's over the Background fade, as the wall behind it does."""
        new, old, k = self.cover_mix()

        if new is None or self.bg_fade <= 0:
            self._cover_was = None

            return

        self._cover_was = [new if old is None else mixed(old, new, k), self.art_full, mono(), None]

    def cover_turns(self) -> bool:
        """Whether a cover goes over into another's; one no layout draws is let go of in time."""
        was = self._cover_was

        if was is not None and mono() - was[2] > self.COVER_WAIT + self.bg_fade:
            self._cover_was = None

        return self._cover_was is not None

    def cover_mix(self) -> tuple:
        """(the song's cover, the one it takes over from or None, how far 0..1)."""
        new, was = self.motion_frame() or self.art_full, self._cover_was

        if was is None or new is None:
            return new, None, 1.0

        old, full, asked, since = was
        now = mono()

        if since is None and now - asked < self.COVER_WAIT:
            if self.art_full is full:       # its own cover is not here yet
                return old, None, 1.0

            since = was[3] = now

        k = (now - since) / self.bg_fade if since is not None and self.bg_fade > 0 else 1.0

        if k >= 1.0:
            self._cover_was = None

            return new, None, 1.0

        return new, old, k * k * (3.0 - 2.0 * k)

    def vol_known(self) -> bool:
        """Whether there is a volume to draw a slider for at all."""
        return bool(self.show_volume) and (
            self.vol_want is not None or self.clock.volume is not None)

    def _glass(self, p, box: QRectF, radius: float, a: float = 0.45) -> None:
        """A pane of dark glass: the look the card and the bar share."""
        p.save()
        p.setPen(QPen(QColor(234, 234, 234, 26), 1))
        p.setBrush(QColor(20, 20, 26, int(255 * a)))
        p.drawRoundedRect(box, radius, radius)
        p.restore()

    def _paint_inline_progress(self, p, row: QRectF, dur: float, f,
                               thick: float) -> None:
        """Time gone, the bar, time left -- on one line."""
        fm = face_metrics(f)
        pos = self.position()
        left, right = fmt_time(pos), f"-{fmt_time(max(0.0, dur - pos))}"
        lw = fm.horizontalAdvance("00:00") + 4
        rw = fm.horizontalAdvance("-00:00") + 4

        p.setFont(f)
        p.setPen(QColor(234, 234, 234, 153))
        p.drawText(QRectF(row.x(), row.y(), lw, row.height()),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   left)
        p.drawText(QRectF(row.right() - rw, row.y(), rw, row.height()),
                   int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                   right)

        gap = fm.height() * 0.7
        bar = QRectF(row.x() + lw + gap, row.center().y() - thick / 2,
                     row.width() - lw - rw - 2 * gap, thick)
        frac = max(0.0, min(1.0, pos / dur)) if dur else 0.0
        hot = self.drag_frac is not None or bar.adjusted(0, -9, 0, 9).contains(
            self.mouse_pos)
        self.bar_rect = bar

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(234, 234, 234, 55))
        p.drawRoundedRect(bar, thick / 2, thick / 2)

        done = QRectF(bar.x(), bar.y(), bar.width() * frac, thick)

        p.setBrush(QColor(234, 234, 234, 220))
        p.drawRoundedRect(done, thick / 2, thick / 2)
        if hot:
            p.setBrush(TEXT)
            p.drawEllipse(QPointF(done.right(), bar.center().y()), 6.0, 6.0)

        p.setBrush(Qt.BrushStyle.NoBrush)

    def _song_lines(self, p, x: float, y: float, w: float, ft, fa, key: str,
                    centred: bool = False) -> float:
        """Title and artist, scrolling where they do not fit. Returns y after."""
        fm_t, fm_a = face_metrics(ft), face_metrics(fa)
        flags = int((Qt.AlignmentFlag.AlignHCenter if centred else
                     Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignVCenter)
        title = self.song_title()

        p.setFont(ft)
        p.setPen(TEXT)
        self.hot.append((QRectF(x, y, min(w, fm_t.horizontalAdvance(title)),
                                fm_t.height()), "song", self.clock.tid or ""))
        self._scroll_text(p, title, QRectF(x, y, w, fm_t.height() * 1.12), fm_t,
                          f"{key}.title", flags)
        y += fm_t.height() * 1.12 + fm_a.height() * 0.15

        sub, _guests = self.artist_split()

        p.setFont(fa)
        p.setPen(QColor(234, 234, 234, 165))

        arect = QRectF(x, y, w, fm_a.height() * 1.3)
        leads, _feats = split_artists(self.clock.meta.get("title", ""),
                                      self.credits())

        self._hot_names(leads, arect, fm_a)
        self._scroll_text(p, sub, arect, fm_a, f"{key}.artist", flags)

        line = self.quality_line(fa)

        if line and key == "back":      # a wide, low head: after the artist, where there is room
            p.setFont(fa)

            used, said = fm_a.horizontalAdvance(sub), ("  ·  " if sub else "") + line[0].replace("  ", " ")

            if used + fm_a.horizontalAdvance(said) <= w:
                p.setPen(QColor(234, 234, 234, 105))
                p.drawText(QRectF(x + used, y, w - used, arect.height()),
                           int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), said)
        elif line:
            self._paint_quality(p, line, x, y + fm_a.height() * 1.3, w)
            return y + fm_a.height() * 1.3 + line[2]

        return y + fm_a.height() * 1.3

    def _paint_np_card(self, p, panel: float, H: int) -> None:
        """Now playing ▸ card: the cover, the song and both bars on one pane."""
        px0 = self.panel_x()
        cardw = min(panel * 0.66, H * 0.5)
        pad = cardw * 0.067
        side = cardw - pad * 2
        ft = self.ui_font(max(13, side * 0.073), QFont.Weight.ExtraBold)
        fa = self.ui_font(max(10, side * 0.048), QFont.Weight.Medium)
        fs = self.ui_font(max(9, side * 0.0365), QFont.Weight.Medium)
        fv = self.ui_font(max(9, side * 0.031), QFont.Weight.DemiBold)
        gap = pad * 0.65
        fm_t, fm_a, fm_s = face_metrics(ft), face_metrics(fa), face_metrics(fs)
        dur = self.clock.meta.get("length", 0.0)
        ctl = self.transport_here()
        ch = max(30.0, side * 0.135)
        rise = 18.0 if ctl and self.wave_room() else 0.0     # the waveform stands above the bar
        under = rise + 5 + 6 + fm_s.height()           # the bar with the times under it
        quality = self.quality_line(fa) if self.clock.meta.get("title") else None
        rest = (fm_t.height() * 1.12 + fm_a.height() * 1.45 + (quality[2] if quality else 0)
                + (gap + (under if ctl else fm_s.height() * 1.4) if dur > 0 else 0)
                + (gap + ch if ctl else 0)
                + (gap + fm_s.height() * 1.2 if self.vol_known() else 0))

        if pad * 2 + side + gap + rest > H * 0.9:
            side = max(80.0, H * 0.9 - pad * 2 - gap - rest)
            cardw = side + pad * 2

        cardh = pad * 2 + side + gap + rest
        box = QRectF(px0 + (panel - cardw) / 2, (H - cardh) / 2, cardw, cardh)

        self._glass(p, box, cardw * 0.047)

        x, y, w = box.x() + pad, box.y() + pad, side

        self._cover_into(p, QRectF(x, y, side, side), side * 0.03)
        y += side + gap
        if self.clock.meta.get("title"):
            y = self._song_lines(p, x, y, w, ft, fa, "card")

        if dur > 0 and ctl:
            y += gap
            self._paint_progress(p, QRectF(x, y + rise, w, 5), dur, fs, fm_s)
            y += under
        elif dur > 0:
            y += gap
            self._paint_inline_progress(p, QRectF(x, y, w, fm_s.height() * 1.4),
                                        dur, fs, 5.0)
            y += fm_s.height() * 1.4

        if ctl:
            y += gap
            self._paint_transport(p, QRectF(x, y, w, ch), ctl)
            y += ch

        if self.vol_known():
            y += gap

            fmv = face_metrics(fv)

            p.setFont(fv)
            p.setPen(QColor(234, 234, 234, 140))

            lw = fmv.horizontalAdvance("Vol") + fmv.height()

            p.drawText(QRectF(x, y, lw, fm_s.height() * 1.2),
                       int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       "Vol")
            self._paint_volume(p, QRectF(x + lw, y + fm_s.height() * 0.6 - 2,
                                         w - lw, 4))

    def dock_top(self, H: float) -> float | None:
        """Top of the bar layout's dock in a window `H` tall, or None; known
        before the dock paints, so the lyrics can stay above it."""
        if self.np_layout != "bar":
            return None

        return H - max(84.0, H * 0.122) - max(14.0, H * 0.033)

    def _paint_dock(self, p, W: int, H: int) -> None:
        """Now playing ▸ bar: the song along the bottom, the lyrics above it
        across the whole width."""
        dh = max(84.0, H * 0.122)
        side = max(20.0, W * 0.021)
        box = QRectF(side, self.dock_top(H), W - side * 2, dh)

        self._glass(p, box, dh * 0.167, 0.55)

        self._np_floor = box.top()
        pad = max(16.0, W * 0.0146)
        thumb = dh * 0.667
        x = box.x() + pad

        self._cover_into(p, QRectF(x, box.center().y() - thumb / 2, thumb, thumb),
                         thumb * 0.11)
        x += thumb + pad

        ft = self.ui_font(max(12, dh * 0.21), QFont.Weight.ExtraBold)
        fa = self.ui_font(max(10, dh * 0.15), QFont.Weight.Medium)
        fs = self.ui_font(max(9, dh * 0.135), QFont.Weight.Medium)
        sv = max(14.0, dh * 0.17)                      # the speaker in front of the volume line
        vw = min(200.0, W * 0.104) + sv * 1.55 if self.vol_known() else 0.0
        dur = self.clock.meta.get("length", 0.0)
        ctl = self.transport_here()

        def song(tw: float) -> None:
            if self.clock.meta.get("title"):
                fm_t, fm_a = face_metrics(ft), face_metrics(fa)
                quality = self.quality_line(fa)
                block = fm_t.height() * 1.12 + fm_a.height() * (1.3 if quality else 1.45) + (quality[2] if quality else 0)
                t, a = ft, fa

                if quality and block > dh * 0.84:       # three lines, clear of the bar's edges
                    k = dh * 0.84 / block
                    t, a = QFont(ft), QFont(fa)

                    for f in (t, a):
                        if f.pixelSize() > 0:
                            f.setPixelSize(max(9, round(f.pixelSize() * k)))
                        else:
                            f.setPointSizeF(max(7.0, f.pointSizeF() * k))

                    block = face_metrics(t).height() * 1.12 + face_metrics(a).height() * 1.3 + self.quality_line(a)[2]

                self._song_lines(p, x, box.center().y() - block / 2, tw, t, a, "dock")

        if ctl:
            # As a player's own bar: the buttons, with the progress and its
            # times under them, in a column centred on the window; the song to
            # its left; the heart, up next and the volume to its right, on the
            # bar's middle line. (Here only the heart joins up next: the user
            # found it out of place beside the song, 2026-12-10; the other
            # layouts keep it at the row's left end.)
            left, mid, right_b = self.transport_parts(ctl)
            wave = self.wave_room()
            rh = dh * (0.38 if wave else 0.44)
            cw = max(240.0, min(620.0, box.width() * 0.38))
            cx0 = box.center().x() - cw / 2

            song(max(40.0, cx0 - pad - x))

            mid_y = box.center().y() - rh / 2

            self._paint_transport(p, QRectF(cx0, box.y() + dh * (0.05 if wave else 0.07), cw, rh), mid)
            if dur > 0:
                ft2 = self.ui_font(max(9, dh * 0.12), QFont.Weight.Medium)

                self._paint_progress(p, QRectF(cx0, box.y() + dh * (0.62 if wave else 0.58), cw, 4),
                                     dur, ft2, face_metrics(ft2), rise=dh * 0.15)

            # A side group is drawn against its row's end, at full size: up
            # next and volume against the volume line, the heart against them.
            end = box.right() - pad - (vw + pad * 0.6 if vw else 0.0)

            if right_b:
                rw = self.transport_width(right_b, rh)

                self._paint_transport(p, QRectF(end - rw, mid_y, rw, rh), right_b)
                end -= self._t_span(right_b, rh) + rh * 0.04

            if left:
                self._paint_transport(p, QRectF(end - self._t_span(left, rh), mid_y,
                                                self.transport_width(left, rh), rh), left)
        else:
            tw = min(W * 0.19, box.width() * 0.3)

            song(tw)
            x += tw + pad

            right = box.right() - pad - (vw + pad if vw else 0)

            if dur > 0:
                self._paint_inline_progress(
                    p, QRectF(x, box.y(), right - x, dh), dur, fs, 5.0)

        if vw:
            self._paint_volume_marked(p, QRectF(box.right() - pad - vw,
                                                box.center().y() - 2, vw, 4), sv)

    def _paint_backdrop_head(self, p, W: int, H: int) -> None:
        """Now playing ▸ backdrop: a small title at the top, a thin progress
        line at the bottom, volume top right; within the review sidebar's
        strip."""
        x, end = self._lyr_x(), self._lyr_x() + self._lyr_width()
        ft = self.ui_font(max(12, H * 0.0265), QFont.Weight.ExtraBold)
        fa = self.ui_font(max(10, H * 0.0185), QFont.Weight.Medium)
        fs = self.ui_font(max(9, H * 0.0165), QFont.Weight.Medium)
        fm_s = face_metrics(fs)

        if self.clock.meta.get("title"):
            right = (min(self.gear_box(W).left() - 16, end) if self.show_gear
                     else end)

            self._song_lines(p, x, H * 0.075, min(W * 0.5, right - x), ft, fa, "back")

        dur = self.clock.meta.get("length", 0.0)
        vw = min(150.0, W * 0.13) if self.vol_known() else 0.0
        y = H - H * 0.052 - fm_s.height()

        if dur > 0:
            self._paint_inline_progress(p, QRectF(x, y, end - x,
                                                  fm_s.height() * 1.4),
                                        dur, fs, 3.0)

            self._np_floor = y

        if vw:
            right, vy = end, H * 0.075 + face_metrics(ft).height() * 0.5

            if self.show_gear:
                gear = self.gear_box(W)
                right, vy = min(gear.left() - 16, right), gear.center().y() - 2

            self._paint_volume_marked(p, QRectF(right - vw, vy, vw, 4),
                                      max(13.0, fm_s.height() * 0.95))

    def halo_live(self) -> bool:
        """Whether the cover's square shows the cover visualiser (the halo or
        the NCS sphere) in place of the cover: whenever asked for, analysis
        or not."""
        return bool(self.art_halo and self.palette and self.kept("viz"))

    def _paint_art_ncs(self, p, box: QRectF) -> None:
        """The NCS sphere drawn where the cover would be."""
        dev = p.device()
        k = dev.devicePixelRatioF() if dev is not None else 1.0
        img = self.ncs_picture(int(box.width() * k),
                               self._viz_col(self.viz_tints(), 0))

        if img is None:
            return

        p.save()
        p.setClipRect(box)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.drawImage(box, img)
        p.restore()

    def _paint_art_halo(self, p, box: QRectF) -> None:
        """The halo mode drawn where the cover would be, stepping the eased
        bands only if the wall has not. Cover visualiser ncs draws the NCS
        sphere there instead."""
        if self.art_viz == "ncs":
            self._paint_art_ncs(p, box)
            return

        now = mono()

        if self.viz_live():
            bands = self._viz_ch
        else:
            dt = min(0.25, now - self._halo_at) if self._halo_at else 1 / 60.0
            bands = self.viz_bands(dt)

        self._halo_at = now
        was, self.viz = self.viz, 1.6

        p.save()

        m = box.width() * 0.08

        p.setClipRect(box)
        p.translate(box.x() + m, box.y() + m)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        try:
            self._viz_halo(p, box.width() - 2 * m, box.height() - 2 * m,
                           bands, now)
        finally:
            self.viz = was

            p.restore()

    def _paint_progress(self, p, bar: QRectF, dur: float, fs, fm_s, rise: float = 18.0) -> None:
        """The bar with its times under it; the waveform (when there is one)
        stands up to `rise` above the bar."""
        pos = self.position()
        frac = max(0.0, min(1.0, pos / dur)) if dur else 0.0
        hot = self.drag_frac is not None or bar.adjusted(0, -9, 0, 9).contains(self.mouse_pos)
        self.bar_rect = bar

        p.setPen(Qt.PenStyle.NoPen)

        done = QRectF(bar.x(), bar.y(), bar.width() * frac, bar.height())
        wave = self.seek_wave()

        if wave:
            SW.paint(p, bar, frac, wave, QColor(234, 234, 234, 220), QColor(234, 234, 234, 60), rise)
        else:
            p.setBrush(QColor(234, 234, 234, 55))
            p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)
            p.setBrush(QColor(234, 234, 234, 220))
            p.drawRoundedRect(done, bar.height() / 2, bar.height() / 2)

        if hot:
            p.setBrush(TEXT)
            p.drawEllipse(QPointF(done.right(), bar.center().y()), 6.0, 6.0)

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 150))

        ty = bar.bottom() + 6

        p.drawText(QRectF(bar.x(), ty, bar.width(), fm_s.height()),
                   int(Qt.AlignmentFlag.AlignLeft), fmt_time(pos))
        p.drawText(QRectF(bar.x(), ty, bar.width(), fm_s.height()),
                   int(Qt.AlignmentFlag.AlignRight), f"-{fmt_time(dur - pos)}")

    def quality_line(self, fa: QFont) -> tuple | None:
        """(its words, font, height) for the sound quality on a line of its own under the artist's
        name, set in `fa`; None with nothing to say."""
        said = self.quality_said(sep="  ") if self.show_quality else ""

        if not said:
            return None

        f = QFont(fa)

        if fa.pixelSize() > 0:
            f.setPixelSize(max(9, round(fa.pixelSize() * 0.76)))
        else:
            f.setPointSizeF(max(7.0, fa.pointSizeF() * 0.76))

        return said, f, face_metrics(f).height() * 1.35

    def _paint_quality(self, p, line: tuple, x: float, y: float, w: float, centred: bool = False) -> None:
        said, f, h = line

        p.setFont(f)
        p.setPen(QColor(234, 234, 234, 115))
        p.drawText(QRectF(x, y, w, h), int(Qt.AlignmentFlag.AlignVCenter | (
            Qt.AlignmentFlag.AlignHCenter if centred else Qt.AlignmentFlag.AlignLeft)),
            face_metrics(f).elidedText(said, Qt.TextElideMode.ElideRight, w))

    def _paint_listen_badge(self, p, row: QRectF, f: QFont,
                            centred: bool = True) -> None:
        """A green dot and "N listening along" (or "Listening along" while
        following someone), when listen along has something to say."""
        said = self.listen.badge() if self.listen_badge else None

        if not said:
            return

        text, live = said
        fm = face_metrics(f)
        d = fm.height() * 0.42
        gap = d * 0.9
        tw = fm.horizontalAdvance(text)
        pad_l, pad_r = d * 0.9, d * 1.2          # the pill's ends; text wants more room than the dot
        span = pad_l + d + gap + tw + pad_r
        x = (row.center().x() - span / 2 + pad_l if centred
             else row.right() - span + pad_l)
        c = QPointF(x + d / 2, row.center().y())
        hit = QRectF(x - pad_l, row.y(), span, row.height())
        hot = bool(self.listen.role) and hit.contains(self.mouse_pos)    # a button only when it opens a menu

        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        if hot:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(QColor(234, 234, 234, 36))
            p.drawRoundedRect(hit, hit.height() / 2, hit.height() / 2)

        if live:
            p.setBrush(QColor(30, 215, 96, 60))
            p.drawEllipse(c, d * 0.95, d * 0.95)

        p.setBrush(QColor(30, 215, 96) if live else QColor(234, 234, 234, 90))
        p.drawEllipse(c, d / 2, d / 2)
        p.setFont(f)
        p.setPen(QColor(234, 234, 234, 235 if hot else 160))
        p.drawText(QRectF(x + d + gap, row.y(), tw + 4, row.height()),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   text)
        p.restore()

        self.listen_badge_rect = hit

    def _paint_volume(self, p, bar: QRectF) -> None:
        """Volume, on the same 0..1 the player keeps it in.

        Drawn thinner and dimmer than the progress bar on purpose: it is the
        same shape doing a different job, and the one you reach for mid-song is
        almost always the other one.
        """
        vol = (self.vol_drag if self.vol_drag is not None else
               self.vol_want if self.vol_want is not None else
               self.clock.volume)

        if vol is None:
            return

        self.vol_rect = bar
        hot = (self.vol_drag is not None
               or bar.adjusted(-8, -9, 8, 9).contains(self.mouse_pos))

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(234, 234, 234, 40))
        p.drawRoundedRect(bar, bar.height() / 2, bar.height() / 2)

        done = QRectF(bar.x(), bar.y(), bar.width() * max(0.0, min(1.0, vol)),
                      bar.height())

        p.setBrush(QColor(234, 234, 234, 150 if not hot else 210))
        p.drawRoundedRect(done, bar.height() / 2, bar.height() / 2)
        if hot:
            p.setBrush(TEXT)
            p.drawEllipse(QPointF(done.right(), bar.center().y()), 5.0, 5.0)

    def _scroll_text(self, p, text: str, rect: QRectF, fm: QFontMetricsF,
                     key: str, flags: int | None = None) -> None:
        """Draw text in rect, sliding it back and forth (held at both ends)
        when it does not fit."""
        if flags is None:
            flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        span = advance(fm, text) - rect.width()

        if span <= 0.5:
            self._marq.pop(key, None)
            p.drawText(rect, flags, text)
            return

        hold, speed = 1.7, max(30.0, fm.height() * 1.4)
        travel = span / speed
        cycle = 2.0 * (hold + travel)
        at = (mono() - self._marq.setdefault(key, mono())) % cycle

        if at < hold:
            u = 0.0
        elif at < hold + travel:
            u = (at - hold) / travel
        elif at < 2.0 * hold + travel:
            u = 1.0
        else:
            u = 1.0 - (at - 2.0 * hold - travel) / travel

        u = u * u * (3.0 - 2.0 * u)
        self._marq_live = True

        p.save()
        p.setClipRect(rect)
        p.drawText(rect.adjusted(-span * u, 0, 0, 0),
                   int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)
        p.restore()

    def _paint_header(self, p, W: int, H: int) -> None:
        """Compact stand-in when the art panel is collapsed or switched off."""
        m = self.clock.meta
        dur = m.get("length", 0.0)
        # The review sidebar takes a strip of the window; nothing in the
        # header is drawn under it.
        side = self.review_side_w()
        lo = self.review_side_x() + side if side and self.art_side == "right" else 0.0
        hi = self.review_side_x() if side and self.art_side != "right" else W

        if dur > 0:
            frac = max(0.0, min(1.0, self.position() / dur))

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(234, 234, 234, 45))
            p.drawRect(QRectF(lo, H - 3, hi - lo, 3))
            p.setBrush(QColor(234, 234, 234, 210))
            p.drawRect(QRectF(lo, H - 3, (hi - lo) * frac, 3))

            self.bar_rect = QRectF(lo, H - 14, hi - lo, 14)
            self._np_floor = H - 14.0

        if not m.get("title"):
            return

        scrim = QLinearGradient(0, 0, 0, 96)
        ink = (0, 0, 0) if self.true_black else (7, 7, 10)

        scrim.setColorAt(0.0, QColor(*ink, 210))
        scrim.setColorAt(1.0, QColor(*ink, 0))
        p.fillRect(QRectF(0, 0, W, 96), scrim)

        ft = self.ui_font(W * 0.0135, QFont.Weight.ExtraBold)
        fa = self.ui_font(W * 0.0105, QFont.Weight.Medium)
        fm_t, fm_a = face_metrics(ft), face_metrics(fa)
        x, w = self.margin(), W * 0.5
        mirrored = self.art_side == "right"
        edge = (self.gear_box(W).left() - 16 if self.show_gear
                else W - self.margin())

        if mirrored:
            sub0, _g = self.artist_split()
            need = max(fm_t.horizontalAdvance(self.song_title()),
                       fm_a.horizontalAdvance(sub0)) + 4
            w = min(W * 0.5, need)
            x = edge - w

        thumb_pm = self.motion_frame() or self.art_full

        if self.show_panel and (thumb_pm or self.halo_live()):
            side = fm_t.height() + fm_a.height()
            gap = side * 0.28
            tx = edge - side if mirrored else x

            if self.halo_live():
                self._paint_art_halo(p, QRectF(tx, 16, side, side))
            else:
                self._rounded_cover(p, QRectF(tx, 16, side, side), side * 0.12, thumb_pm)

            if mirrored:
                w = min(w, W * 0.5 - side - gap)
                x = tx - gap - w
            else:
                x += side + gap

                w = max(120.0, W * 0.5 - side - gap)

        p.setFont(ft)
        p.setPen(QColor(234, 234, 234, 205))

        title = self.song_title()
        title_box = QRectF(x, 16, min(w, fm_t.horizontalAdvance(title)),
                           fm_t.height())

        self.hot.append((title_box, "song", self.clock.tid or ""))
        self._scroll_text(p, title, QRectF(x, 16, w, fm_t.height()), fm_t,
                          "head.title")

        sub, guests = self.artist_split()

        p.setFont(fa)
        p.setPen(QColor(234, 234, 234, 130))

        arect = QRectF(x, 16 + fm_t.height(), w, fm_a.height())
        leads, feats = split_artists(m.get("title", ""), self.credits())

        self._hot_names(leads, arect, fm_a)
        self._scroll_text(p, sub, arect, fm_a, "head.artist")
        if guests:
            fg = self.ui_font(W * 0.0088, QFont.Weight.Normal)
            fm_g = face_metrics(fg)

            p.setFont(fg)
            p.setPen(QColor(234, 234, 234, 95))

            grect = QRectF(x, 16 + fm_t.height() + fm_a.height(),
                           w, fm_g.height())

            self._hot_names(feats, grect, fm_g, guests)
            self._scroll_text(p, guests, grect, fm_g, "head.feat")

        if self.show_volume:
            vw = min(150.0, W * 0.13)
            right, y = hi - self.margin(), 16 + fm_t.height() * 0.5

            if self.show_gear:
                gear = self.gear_box(W)
                right, y = min(gear.left() - 16, right), gear.center().y() - 2

            if mirrored:
                right = lo + self.margin() + vw

            self._paint_volume_marked(p, QRectF(right - vw, y, vw, 4),
                                      max(13.0, fm_a.height() * 0.9))

            fb = self.ui_font(max(9.0, W * 0.0078), QFont.Weight.Medium)

            self._paint_listen_badge(p, QRectF(right - vw - 40, y + 10, vw + 80,
                                               face_metrics(fb).height() * 1.3), fb)

    @staticmethod
    def pill_scale(W: int, H: int) -> float:
        """How big the pills over the lyrics are in this window (Home's, home_page/drawing.py)."""
        return max(0.82, min(1.45, min(W / 1440.0, H / 900.0) * 1.05))

    def gear_box(self, W: int) -> QRectF:
        """Where the settings button sits: the top right, the size and row of the Home/Search pills."""
        side = self.review_side_w() if self.art_side != "right" else 0.0
        u = self.pill_scale(W, max(1, self.height()))

        return QRectF(W - side - 60.0 * u, 20.0 * u, 40.0 * u, 40.0 * u)

    def _paint_gear(self, p, W: int) -> None:
        """The sliders at the top right that open the settings (the M key).

        Always there, faint, so somebody who has never pressed M knows there
        are settings; on the pills' glass while they show or it is hovered.
        """
        box = self.gear_box(W)
        self.gear_rect = box
        hot = box.contains(self.mouse_pos)
        live = (not self.classic() and not self.overlay()
                and mono() - self.last_move < 3.0)
        c, r = box.center(), box.width() * 0.2

        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if live or hot or self.show_menu:
            p.setPen(QPen(QColor(234, 234, 234, 76 if hot else 41), 1))
            p.setBrush(QColor(16, 16, 21, 215 if hot else 160))
            p.drawEllipse(box)

        p.setPen(Qt.PenStyle.NoPen)
        HI.draw(p, "settings", QRectF(c.x() - r, c.y() - r, r * 2, r * 2),
                QColor(234, 234, 234, 255 if hot or self.show_menu
                       else 217 if live else 150))
        p.restore()
