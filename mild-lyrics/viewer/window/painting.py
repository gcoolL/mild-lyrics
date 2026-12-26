"""One frame, in order."""

from __future__ import annotations

import math

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QFont, QFontMetricsF, QImage, QPaintEngine, QPainter, QPen, QPixmap,
    QPolygonF,
)

import lyric_doc as SL
import lyric_sources as LS
import music_video as MV
import plugins as PL
from drawing import frame_trace as FTR, kawarp as KW
from plugins import plugin_overlay as PO
from popups import debug_hud as DH
from system import memory_mode as MM
from renderers import TEXT
from ..artwork import split_artists
from ..pictures import NEW_PER_FRAME, PIX_PER_FRAME
from ..text_shapes import face_metrics, wrap_rows
from ..tuning import mono
from .asking_first import HELD_SAYS
from .scene import WALL_SPEED


class Painting:
    """One frame, in order."""

    def paintEvent(self, _ev) -> None:
        """Draw the window and always release the painter, printing any
        traceback; with the GPU canvas up the canvas paints instead."""
        if self.gl_canvas is not None:
            below = self.gl_canvas.geometry().bottom() + 1

            if below < self.height():       # the row it leaves in fullscreen (DirectCanvas.cover)
                QPainter(self).fillRect(0, below, self.width(), self.height() - below,
                                        Qt.GlobalColor.black)

            return

        began = DH.now()

        self.paint_onto(QPainter(self), began)

    def _video_rate(self) -> None:
        """Every 10s of a playing music video, a follow.log row: frames decoded, taken and
        painted a second, so a slideshow in the real window can be told apart by stage."""
        mv = self.mv

        if not self.music_video or mv.key is None:
            self._vr = None

            return

        now, vr = mono(), getattr(self, "_vr", None)

        if vr is None:
            self._vr = [now, mv.decoded, mv.gen, 0, 0, mv.gen]

            return

        vr[3] += 1
        if mv.gen != vr[5]:
            vr[4], vr[5] = vr[4] + 1, mv.gen

        d = now - vr[0]

        if d >= 10.0:
            MV.log("video-rate", decoded=round((mv.decoded - vr[1]) / d, 1), taken=round((mv.gen - vr[2]) / d, 1),
                   painted=round(vr[4] / d, 1), paints=round(vr[3] / d), fps=round(1.0 / max(1e-3, mv.frame_dt), 2),
                   gpu=bool(mv.gpu and mv.gpu()), hz=round(self.eff_hz))

            self._vr = [now, mv.decoded, mv.gen, 0, 0, mv.gen]

    def paint_onto(self, p: QPainter, began: float | None = None) -> None:
        """One frame of the window into `p`, which is ended here -- the
        window's own painter, or the GPU canvas's. See paintEvent."""
        if began is None:
            began = DH.now()

        if FTR.ON:
            FTR.state(self.isFullScreen(), self.width(), self.height(),
                      self.gl_canvas is not None, self._refresh_hz,
                      self.ahead_ok() or bool(self._held) or self._drawing_ahead)
            FTR.sect("p0")

        layer = self._browse_layer(p)
        self._drawer_apart = layer is not None and self._drawer_on_top()

        if layer is not None and not self._drawer_apart:
            outer, p = p, QPainter(layer)

            if outer.hasClipping():
                p.setClipRegion(outer.clipRegion())

            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(outer.clipBoundingRect() if outer.hasClipping() else QRectF(self.rect()),
                       Qt.GlobalColor.transparent)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        else:
            outer = None

        try:
            if self._drawer_apart:
                self._paint_drawer_over(p, layer)
            else:
                self._paint_window(p, None)

            self._video_rate()
            if self.game is not None and self.view == "lyrics" and not self.overlay():
                self.game.paint(p, self.width(), self.height())
            elif self.pitch is not None and self.view == "lyrics" and not self.overlay():
                self.pitch.paint(p, self.width(), self.height())

            self.draw_autoscroll(p)
            self.hud.paint(p, self, began)
        finally:
            p.end()
            if outer is not None:
                if outer.hasClipping():
                    r = outer.clipBoundingRect()

                    outer.drawImage(r, layer, r)
                else:
                    outer.drawImage(0, 0, layer)

                outer.end()

            # A running mean of what a paint costs; see _listen.
            cost = DH.now() - began

            self._paint_cost += (cost - self._paint_cost) * 0.1
            if FTR.ON:
                FTR.sect("p1")

    _drawer_apart = False       # this frame draws the drawer over the page's picture, not into it

    _page_due = True            # the page under the drawer has to be drawn again; see tick

    _page_kept = 0              # the cacheKey of the picture that holds the page and no drawer

    def _drawer_on_top(self) -> bool:
        """Whether the settings drawer is open with nothing over it."""
        return (self.dr_open() and self.overlay() == "menu"
                and self.nudge is None and self.dlg is None)

    def _paint_drawer_over(self, p: QPainter, layer: QImage) -> None:
        """Home with the settings open: the page from `layer`, drawn again only when it is due,
        and the drawer over it. Home is ~6ms and its upload ~2, too much for every hover."""
        if self._page_due or layer.cacheKey() != self._page_kept:
            self._page_due = False

            layer.fill(Qt.GlobalColor.transparent)

            page = QPainter(layer)

            try:
                self._paint_window(page, None)
            finally:
                page.end()

            self._page_kept = layer.cacheKey()

        p.drawImage(0, 0, layer)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._paint_drawer(p, self.width(), self.height())

    def _browse_layer(self, p: QPainter) -> QImage | None:
        """The picture browse pages are painted into on the GPU canvas, or None
        (painted straight). Every cover, logo and glyph cache drawn on the GL
        canvas was a texture of its own size, and Intel's driver kept a pool
        that grew and fragmented with them: +25MB of write-combined memory over
        40 pages, own 438MB at page 60. Painted by the CPU into one window-sized
        picture, the driver sees one texture of one size: +2MB, 344MB at page
        60 (docs/notes/mild-lyrics/system/memory_mode.md, 2026-12-05). Let go of
        outside browse."""
        eng = p.paintEngine()

        if (self.view != "browse" or self.gl_canvas is None or eng is None
                or eng.type() != QPaintEngine.Type.OpenGL2):
            self._browse_img = None

            return None

        dpr = self.devicePixelRatioF()
        w, h = max(1, round(self.width() * dpr)), max(1, round(self.height() * dpr))
        img = getattr(self, "_browse_img", None)

        if img is None or img.width() != w or img.height() != h:
            img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)

            img.setDevicePixelRatio(dpr)
            img.fill(0)

            self._browse_img = img

        return img

    def debug_facts(self) -> dict:
        """What the debug overlay needs to know about the window; see
        debug_hud. Asked four times a second while it is up, never otherwise."""
        payload = SL.payload(self.body or {}) if self.body else {}
        order = [part for n in self.source_order()
                 for part in LS.PROVIDER_PARTS.get(n, (n,))]

        return {
            "ncs": self._ncs.stats() if self._ncs is not None else None,
            "tid": self.clock.tid,
            "source": self.source_name(payload) if payload else "",
            "order": order, "enabled": set(order),
            "player": ("local" if getattr(self.clock.io, "mine", lambda: False)() else
                       type(getattr(self.clock.io, "inner", self.clock.io)).__name__
                       .replace("Transport", "").lower() or "?"),
            "status": self.clock.status,
            "offset": self.track_offset(),
            "lines": len(self.lines or ()),
            "rate": self.frame_rate(), "screen_hz": self.eff_hz,
            "refresh_hz": self._refresh_hz,
            "rate_from": getattr(self, "_rate_from", ""),
            "paced": ((f"ahead/{self.held_every()}" if self.held_every() > 1 else "ahead")
                      if self._held else
                      "ahead" if self._ahead_live else
                      f"callback/{self.stride()}" if self._turn else
                      "vblank" if self._vblank_ok() and self.paced_ok() else
                      "callback" if self._vsync_live else "timer"),
            "idle": self._idle_frames > 0,
            "cap": self.fps_cap,
            "drawn_on": "GPU" if self.gl_canvas is not None else "CPU",
            "renderer": self.renderer, "view": self.view,
            "pix_n": len(self.pix_cache),
            "pix_mb": self._pix_bytes / 2**20,
            "glow_mb": self._glow_bytes / 2**20,
            "memory_mode": MM.pick(self.memory),
            "layouts": len(self.layout_cache),
            "spicy_relay": LS.spicy_relay_refusal(),
        }

    def draw_autoscroll(self, p: QPainter) -> None:
        """The mark Windows leaves where the middle press was: a round badge
        with an arrow up and an arrow down, the one pointing the way it is
        scrolling drawn solid."""
        at = self.autoscroll_at

        if at is None:
            return

        p.save()
        p.resetTransform()
        p.setClipping(False)
        p.setOpacity(1.0)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = 15.0

        p.setPen(QPen(QColor(0, 0, 0, 150), 1.2))
        p.setBrush(QColor(255, 255, 255, 225))
        p.drawEllipse(at, r, r)
        p.setBrush(QColor(0, 0, 0, 170))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(at, 2.2, 2.2)

        dy = self.mouse_pos.y() - at.y()
        going = 0 if abs(dy) <= self.AUTOSCROLL_DEAD else (1 if dy > 0 else -1)

        for sign in (-1, 1):
            tip = at.y() + sign * (r - 4)
            base = at.y() + sign * (r - 10)
            tri = QPolygonF([QPointF(at.x(), tip),
                             QPointF(at.x() - 5, base),
                             QPointF(at.x() + 5, base)])

            p.setBrush(QColor(0, 0, 0, 230 if going == sign else 110))
            p.drawPolygon(tri)

        p.restore()

    def _paint_window(self, p: QPainter, _ev) -> None:
        """One frame of whichever page is up. `_ev`: tests replace this and take two arguments."""
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        W, H = self.width(), self.height()
        self._marq_live = False
        self._pill_top = self._np_floor = None

        if self.view in ("browse", "detail", "review"):
            if self.view == "detail":
                self._paint_detail(p, W, H)
            elif self.view == "review":
                self._paint_review(p, W, H)
            elif self.classic():
                self._paint_browse(p, W, H)
            else:
                self.homep().paint(p, W, H)

            self._paint_over_page(p, W, H)
            return

        self._paint_wall(p, W, H)
        if FTR.ON:
            FTR.sect("scene")

        self._paint_words(p, W, H)
        if FTR.ON:
            self._trace_words(p)

        self._paint_fade(p)
        self.render.paint_held_credits(p)       # pinned credits stay out of it
        if FTR.ON:
            FTR.sect("fade")

        self._paint_song(p, W, H)
        if FTR.ON:
            FTR.sect("panel")

        self._paint_over_lyrics(p, W, H)

    def _paint_over_page(self, p, W: int, H: int) -> None:
        """What goes over Home, a song's page or the review page."""
        if self.toast_until > mono():
            self._paint_toast(p, W, H)

        ov = self.overlay()

        if ov == "help":
            self._paint_help(p, W, H)
        elif ov == "menu" and not self._drawer_apart:
            self._paint_menu_any(p, W, H)

        if self.nudge is not None:
            self._paint_nudge(p, W, H)

        if self.dlg is not None:
            self._paint_dialogue(p, W, H)

    def _paint_wall(self, p, W: int, H: int) -> None:
        """The backdrop, swelling with the beat, and the visualiser on it."""
        e = self.beat_energy()

        if e > 0.004:
            g = 1.0 + 0.035 * e
            dst = QRectF(W * (1 - g) / 2, H * (1 - g) / 2, W * g, H * g)

            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            self._paint_scene(p, dst, W, H)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        else:
            dst = QRectF(0, 0, W, H)

            self._paint_scene(p, dst, W, H)

        vis = self._viz_mix * (1.0 - max(0.0, min(1.0, self.viz_dim)))

        if self.viz_mode == "ncs":
            vp = None

            if vis > 0.004:
                self._paint_wall_ncs(p, W, H, vis)
        else:
            vp = self.viz_face(W, H)

        if vp is not None and vis > 0.004:
            # Not into dst: the visualiser answers the beat itself, and riding
            # Beat response's zoom as well made the whole layer jump on every beat.
            p.setOpacity(vis)
            p.drawPixmap(QRectF(0, 0, W, H), vp, QRectF(vp.rect()))
            p.setOpacity(1.0)

    def _paint_words(self, p, W: int, H: int) -> None:
        """The lyrics, or why there are none."""
        x0, width = self._lyr_x(), self._lyr_width()
        self._pix_left = PIX_PER_FRAME
        self._new_left = NEW_PER_FRAME
        self._pix_last, self._pix_now = self._pix_now, set()
        self.credit_hot = []
        self.held_rect = None
        self.render._pin_held, self.render._held_credits = False, None
        marking = self.marking()
        self.word_ink = [] if marking else None

        if self.lines:
            with self.joins.column():
                self.render.paint(p, x0, width, H)
                if self.peppers > 0:
                    self._paint_peppers(p, H)

            if marking:
                self._paint_review_marks(p, x0, H)
        elif not self.instrumental():
            self._paint_status(p, x0, width, W, H)

    def _paint_held(self, p, under: QRectF) -> None:
        """The way to the question from the lyrics, for whoever said no to it before."""
        u = self.dr_u(self.width(), self.height())
        font = self.dr_font(16 * u, 700)
        fm = QFontMetricsF(font)
        w, h = fm.horizontalAdvance("Choose…") + 44 * u, fm.height() + 22 * u
        r = QRectF(under.center().x() - w / 2, under.y() + QFontMetricsF(self.lyric_font(True)).height(), w, h)
        hot = r.contains(self.mouse_pos)

        self._dr_pill(p, r, self.W(0.24 if hot else 0.14), self.W(0.3), radius=11 * u)
        self._dr_text(p, r, "Choose…", font, TEXT, Qt.AlignmentFlag.AlignCenter, elide=False)

        self.held_rect = r

    def _paint_status(self, p, x0: float, width: float, W: int, H: int) -> None:
        """What stands where the lyrics would: the status, and the player's error under it."""
        p.setFont(self.lyric_font(True))
        p.setPen(QColor(234, 234, 234, 150))
        p.drawText(
            QRectF(x0, 0, width, H),
            Qt.AlignmentFlag.AlignCenter,
            HELD_SAYS if self.held() else self.status_text or "…",
        )

        if self.held():
            self._paint_held(p, QRectF(x0, H / 2, width, H / 2))

        why = getattr(self.clock, "last_error", "")

        if self.clock.status != "Error" or not why:
            return

        fs = self.ui_font(max(10, W * 0.0092))
        fms = face_metrics(fs)

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 110))

        ty = H / 2 + self.lyric_px() * 0.9

        for row in wrap_rows(fms, why, width * 0.8, 4, elide=False):
            p.drawText(QRectF(x0, ty, width, fms.height() * 1.35),
                       Qt.AlignmentFlag.AlignCenter, row)
            ty += fms.height() * 1.35

    def _trace_words(self, p) -> None:
        """The frame trace's lyrics section, and the line the renderer just focused."""
        FTR.sect("lyrics")

        focus = getattr(self, "focus_idx", None)

        if focus != getattr(self, "_ftr_focus", None):
            self._ftr_focus = focus

            FTR.mark("line", focus)

        if FTR.FINISH:       # waits for the GPU here, so later sections stop absorbing its queue
            p.beginNativePainting()
            FTR.finish()
            p.endNativePainting()
            FTR.sect("gpu")

    def _paint_song(self, p, W: int, H: int) -> None:
        """The song playing, where the layout puts it, and the review's side panel."""
        if self.review_side_w():
            self._paint_review_side(p, W, H)

        panel = self.panel_width()
        self.bar_rect = self.vol_rect = None
        self.listen_badge_rect = None          # only where it was drawn this frame
        self.hot = []
        self._tr_place = self.transport_place(panel)   # before the pill's last box goes
        self.transport_rects = []
        self.transport_box = None

        if self.np_layout == "bar":
            self._paint_dock(p, W, H)
        elif self.np_layout == "backdrop":
            self._paint_backdrop_head(p, W, H)
        elif panel and self.np_layout == "card":
            self._paint_np_card(p, panel, H)
        elif panel:
            self._paint_panel(p, panel, H)
        else:
            self._paint_header(p, W, H)

    def _paint_over_lyrics(self, p, W: int, H: int) -> None:
        """What goes over the lyrics page: plugins' pictures, the buttons, cards and dialogues."""
        shown = PL.overlays()

        if shown:
            PO.paint(p, W, H, shown, self.position(), self.beat.starts, self.beat.tempo)

        self.gear_rect = None

        if self.show_gear and not self.dr_open():
            self._paint_gear(p, W)

        self.entry_rects = []

        if ((self.show_gear or self.status_pills) and not self.classic() and not self.dr_open()
                and not self.overlay()
                and (mono() - self.last_move < 3.0 or self.sing_drag is not None)):
            self.entry_rects = self.homep().paint_entry(p, W, H, self.show_gear,
                                                        self.status_pills)
        elif (self.status_pills and not self.classic() and not self.dr_open() and not self.overlay()
              and self.local_player.active and self.local_player.fading()):
            self.homep().paint_fade_only(p, W, H)

        if self._tr_place == "pill":
            self._paint_transport_pill(p, W, H)

        self._paint_vol_pop(p)
        self.upnext_pop.step()
        self.upnext_pop.paint(p, W, H)
        if self.focus_guide_until > mono() and self.view == "lyrics":
            self._paint_focus_guide(p, H)

        ov = self.overlay()

        if ov:
            {"help": self._paint_help, "menu": self._paint_menu_any,
             "search": self._paint_search, "info": self._paint_info,
             "editor": self._paint_editor}[ov](p, W, H)

        self.resume_rect = None

        if self.scroll_held() and not ov:
            self._paint_resume(p, W, H)

        if self.toast_until > mono():
            self._paint_toast(p, W, H)

        if self.nudge is not None:
            self._paint_nudge(p, W, H)

        if self.dlg is not None:
            self._paint_dialogue(p, W, H)

    def _paint_menu_any(self, p, W: int, H: int) -> None:
        """The settings, drawn the way the interface switch says."""
        if self.classic():
            self._paint_menu(p, W, H)
        else:
            self._paint_drawer(p, W, H)

    def kawarp_look(self) -> tuple:
        """The Kawarp rows as kawarp.look takes them, clamped, and Vignette."""
        return KW.look(self.kawarp_blur, self.kawarp_warp,
                       self.kawarp_saturation, self.kawarp_scale, self.vignette)

    _kw: KW.Warper | None = None            # Kawarp's thread, made on first use
    _kw_cover: tuple | None = None          # (art_bg, the same as a QImage)

    def _paint_kawarp(self, p, W: int, H: int, t: float) -> bool:
        """Background ▸ kawarp: the cover warped like a fluid, built a period
        ahead on kawarp.py's thread; False (draw it as art) if that failed.
        `t` runs at WALL_SPEED, Kawarp's own time at 1 a second."""
        held = self._kw_cover

        if held is None or held[0] is not self.art_bg:
            held = self._kw_cover = (self.art_bg, self.art_bg.toImage())   # QPixmap stays here

        if self._kw is None:
            self._kw = KW.Warper()

        size = (p.device().width(), p.device().height())
        img = self._kw.frame(held[1], size, t / WALL_SPEED, self.scene_period() * self.motion_now(),
                             self.kawarp_look())

        if img is None:
            return False

        p.drawImage(QRectF(0, 0, W, H), img, QRectF(img.rect()))
        return True

    def _art_src(self, pm: QPixmap, t: float) -> QRectF:
        """Cover-crop the blurred art, drifting slowly so the wall is not static."""
        W, H = max(1, self.width()), max(1, self.height())
        aw, ah = pm.width(), pm.height()
        s = min(aw / W, ah / H)
        z = 0.86 + 0.06 * math.sin(t * 0.7)
        sw, sh = W * s * z, H * s * z
        cx = aw / 2 + (aw - sw) * 0.28 * math.sin(t * 0.53)
        cy = ah / 2 + (ah - sh) * 0.28 * math.cos(t * 0.41)

        return QRectF(cx - sw / 2, cy - sh / 2, sw, sh)

    def _paint_panel(self, p, panel: float, H: int) -> None:
        px0 = self.panel_x()
        unit = min(panel, self.width() * 0.42)
        pad = unit * 0.13
        side = min(unit - pad * 2, H * 0.42)
        boxw = min(panel - pad, side + 120)
        ft = self.ui_font(max(13, unit * 0.047), QFont.Weight.ExtraBold)
        fa = self.ui_font(max(10, unit * 0.031), QFont.Weight.Medium)
        fs = self.ui_font(max(9, unit * 0.024), QFont.Weight.Medium)
        fm_t, fm_a, fm_s = face_metrics(ft), face_metrics(fa), face_metrics(fs)

        m = self.clock.meta
        title = self.song_title()
        rows = wrap_rows(fm_t, title, boxw - 8, elide=False) if title else []
        sub, guests = self.artist_split()
        dur = m.get("length", 0.0)
        ctl = self.transport_here()
        ch = max(30.0, min(54.0, unit * 0.1))

        block = side

        if rows:
            block += 30 + len(rows) * fm_t.height() * 1.12 + 6 + fm_a.height() * 1.3

        quality = self.quality_line(fa) if rows else None

        if quality:
            block += quality[2]

        if dur > 0:
            block += 30 + 6 + fm_s.height()

        if ctl:
            block += 20 + ch

        y = max(H * 0.10, (H - block) / 2)
        x = px0 + (panel - side) / 2

        if self.halo_live() or self.art_full or self.motion_frame():
            self._cover_into(p, QRectF(x, y, side, side), side * 0.035)

        y += side

        bx = px0 + (panel - boxw) / 2

        if rows:
            y += 30
            p.setFont(ft)
            p.setPen(TEXT)

            centred = int(Qt.AlignmentFlag.AlignHCenter
                          | Qt.AlignmentFlag.AlignVCenter)

            self.hot.append((QRectF(bx, y, boxw, fm_t.height() * 1.12 * len(rows)),
                             "song", self.clock.tid or ""))
            for r_i, row in enumerate(rows):
                self._scroll_text(p, row, QRectF(bx, y, boxw, fm_t.height() * 1.12),
                                  fm_t, f"panel.title{r_i}", centred)
                y += fm_t.height() * 1.12

            y += 6
            p.setFont(fa)
            p.setPen(QColor(234, 234, 234, 165))

            arect = QRectF(bx, y, boxw - 8, fm_a.height() * 1.3)
            leads, feats = split_artists(m.get("title", ""), self.credits())

            self._hot_names(leads, arect, fm_a, centred=True)
            self._scroll_text(p, sub, arect, fm_a, "panel.artist", centred)
            y += fm_a.height() * 1.3
            if guests:
                fg = self.ui_font(unit * 0.028, QFont.Weight.Normal)
                fm_g = face_metrics(fg)

                p.setFont(fg)
                p.setPen(QColor(234, 234, 234, 110))

                grect = QRectF(bx, y, boxw - 8, fm_g.height() * 1.25)

                self._hot_names(feats, grect, fm_g, guests, centred=True)
                self._scroll_text(p, guests, grect, fm_g, "panel.feat", centred)
                y += fm_g.height() * 1.25

            if quality:
                self._paint_quality(p, quality, bx, y, boxw - 8, centred=True)
                y += quality[2]

        if dur > 0:
            self._paint_progress(p, QRectF(bx, y + 30, boxw, 5), dur, fs, fm_s)
            y += 30 + 6 + fm_s.height()

        if ctl:
            self._paint_transport(p, QRectF(bx, y + 20, boxw, ch), ctl)
            y += 20 + ch

        if self.show_volume:
            self._paint_volume_marked(p, QRectF(bx + boxw * 0.18, y + 24, boxw * 0.64, 4),
                                      max(14.0, fm_s.height() * 0.95))
            y += 24 + 4

        self._paint_listen_badge(p, QRectF(bx, y + 12, boxw, fm_s.height() * 1.4), fs)
