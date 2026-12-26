"""The moving wall behind the lyrics."""

from __future__ import annotations

import math
import random

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPixmap

import music_video as MV
from drawing import kawarp as KW, video_gl as VGL
from system import memory_mode as MM
from ..defaults import CLEAR_MODES, SONG_IN_KEY, VIZ_IN_KEY
from ..pictures import light_mask, mixed
from ..text_shapes import device_blit
from ..tuning import mono
from ..window_styles import KDE_MATERIAL

WALL_SPEED = 0.06       # the wall's drift time a second, at Motion 1


class Scene:
    """The moving wall behind the lyrics."""

    def scene_moves(self) -> bool:
        """Whether the wall changes from moment to moment (mesh, drifting
        cover)."""
        if not self.motion_now():
            return False

        if self.bg_mode == "mesh":
            return not (self.mesh_style == "veil"
                        or (self.mesh_style == "blobs" and self.viz_live()
                            and self.viz_mode == "bloom"))

        return self.bg_mode in ("art", "kawarp") and bool(self.art_bg)

    def scene_period(self) -> float:
        """The least time between rebuilds of a moving wall: Kawarp moves up to
        13/255 in 1/15s, so it takes 1/30 (notes/kawarp.md)."""
        return 1 / 30 if self.bg_mode == "kawarp" and not KW.usable() else 1 / 15

    def scene_layer(self, live: bool = False) -> QPixmap:
        """The whole background composited at 15fps and blitted per frame; in
        clear mode only the dim over transparency. `live`: a GL painter draws the
        music video's whole frame under it (_paint_scene), so it holds only what
        goes over the frame, on transparency, and a new frame does not remake it."""
        W, H = self.width(), self.height()
        div = self.scene_div()
        # Full size is built in device pixels, so each frame's blit is a plain copy rather than a
        # rescale (125%: 2 MB a frame through Qt's filter; notes lyrics_gui.md 2026-11-28).
        k = self.devicePixelRatioF() if div == 1 else 1.0
        sw, sh = max(1, -(-W // div)), max(1, -(-H // div))

        if k != 1.0:
            sw, sh = math.ceil(W * k), math.ceil(H * k)

        now = mono()
        t = self.scene_t(now * WALL_SPEED * self.motion_now())
        viz = self.viz_live()
        key = (W, H, tuple(c.rgb() for c in self.palette), self.art_gen,
               self.bg_mode, round(self.bg_dim, 2), round(self.motion_now(), 2),
               self._section, viz, self.viz_mode,
               self.mesh_style, round(self.mesh_tint, 2),
               round(self.mesh_spread, 2), int(self.mesh_colours),
               self.clear_bg(), div, self._material, self.true_black,
               self.kawarp_look() if self.bg_mode == "kawarp" else None, k)

        assert key[VIZ_IN_KEY] is viz, "VIZ_IN_KEY is out of step"

        moved = self.scene_moves() and t != self._scene_t
        vgen = self.mv.gen if self.music_video else 0
        new_frame = vgen != self._scene_vgen and not live
        frame = ((new_frame or (self.music_video and self.mv.fading(now)))
                 and now - self._scene_at >= self.video_period(new_frame))

        if live != self._scene_live:                    # frames moved in or out of it: no fade
            self._scene_old = self._scene_viz = None
            self._scene_pm = None

        if (self._scene_pm is not None and key == self._scene_key and not frame
                and (not moved or now - self._scene_at < self.scene_period())):
            return self._scene_pm

        self._scene_vgen = vgen
        self._scene_live = live

        if (self.bg_fade > 0 and self._scene_pm is not None
                and self._scene_key is not None and key != self._scene_key
                and self._scene_key[:2] == key[:2]):    # same window; a video's wall is sharper
            old_key = self._scene_key

            if any(key[i] != old_key[i] for i in SONG_IN_KEY):
                self._scene_shown()             # (a setting being dragged shows its last value instead)
            else:
                self._scene_old, self._scene_old_clear = self._scene_pm, self._scene_clear

            self._scene_from = now
            self._scene_viz = (
                key[VIZ_IN_KEY] if len(key) == len(old_key)
                and all(a == b for i, (a, b) in enumerate(zip(key, old_key))
                        if i != VIZ_IN_KEY) else None)

        pm = QPixmap(sw, sh)

        if k != 1.0:
            pm.setDevicePixelRatio(k)

        if self.clear_bg() or live:
            pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)

        if div > 1:
            p.scale(sw / W, sh / H)

        ink = (0, 0, 0) if self.true_black else (9, 9, 12)

        if not self.clear_bg() and not live:
            p.fillRect(0, 0, W, H, QColor(*ink))

        layers = (self.mv.layers(now) if self.music_video and not self.clear_bg() else [])

        if live:
            pass                                        # the frame is drawn under this, by the GPU
        elif layers and layers[0][1] >= 1.0:
            pass                                        # a whole frame covers the wall: not drawn
        elif self.bg_mode == "mesh" and not (
                viz and self.viz_mode == "bloom" and self.mesh_style == "blobs"):
            self._paint_mesh(p, W, H, t)
        elif (self.bg_mode == "kawarp" and self.art_bg and not KW.usable()
              and self._paint_kawarp(p, W, H, t)):
            pass
        elif self.bg_mode in ("art", "kawarp") and self.art_bg:
            p.setOpacity(0.55)
            p.drawPixmap(QRectF(0, 0, W, H), self.art_bg, self._art_src(self.art_bg, t))
            p.setOpacity(1.0)

        fx = self.mv.fx(now) if self.music_video and not self.clear_bg() else 0.0
        how = self.mv.effect

        if layers and not live:                         # the video over it
            self._paint_video(p, layers, W, H, fx)

        if fx > 0.0 and how == "flash":                 # flash: a frame of white, falling off
            p.setOpacity(0.85 * fx)
            p.fillRect(0, 0, W, H, QColor(255, 255, 255))
            p.setOpacity(1.0)
        elif fx > 0.0 and how == "dip":                 # dip: down to black and up again
            p.setOpacity(fx)
            p.fillRect(0, 0, W, H, QColor(*ink))
            p.setOpacity(1.0)

        if layers:
            # the frames at full strength, then a quarter of ink over them: 75% picture, as ever,
            # and a cut's two pictures mixed exactly rather than stacked
            p.setOpacity(0.25 * (1.0 if layers[0][1] >= 1.0 else layers[0][1]))
            p.fillRect(0, 0, W, H, QColor(*ink))
            p.setOpacity(1.0)

        veil = int(max(0.0, min(1.0, self.bg_dim)) * 255)

        p.fillRect(0, 0, W, H, QColor(*((0, 0, 0) if self.true_black
                                         else (6, 6, 9)), veil))

        tint = KDE_MATERIAL.get(self._material, (None, None))[0]

        if tint and self.clear_bg():
            r, g, b, a = tint

            p.fillRect(0, 0, W, H, QColor(r, g, b, int(a * 255)))

        if self.bg_mode == "art":
            glow = self.glow_layer()

            if self.true_black and self.art_bg:
                glow = self._glow_on_light(glow, W, H, t)

            if glow.width() < W:                        # minimal's quarter size
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawPixmap(QRectF(0, 0, W, H), glow, QRectF(glow.rect()))
            else:
                p.drawPixmap(0, 0, glow)

        p.end()

        self._scene_key, self._scene_pm, self._scene_at = key, pm, now
        self._scene_t = t
        self._scene_clear = self.clear_bg()

        return pm

    def _paint_video(self, p, layers: list, W: int, H: int, fx: float) -> None:
        """The music video's frames filling W x H, centred, with the cut's zoom or glitch."""
        how = self.mv.effect

        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        for img, a in layers:
            scale = max(W / img.width(), H / img.height())
            src = QRectF((img.width() - W / scale) / 2, (img.height() - H / scale) / 2,
                         W / scale, H / scale)
            dst = QRectF(0, 0, W, H)

            if how == "zoom" and fx > 0.0:              # zoom: punched in at the switch, settling back
                g = 1.0 + 0.14 * fx
                dst = QRectF(W * (1 - g) / 2, H * (1 - g) / 2, W * g, H * g)

            self._video_frame(p, img, dst, src, a)
            if how == "glitch" and fx > 0.0 and img is layers[-1][0]:
                self._paint_glitch(p, img, src, W, H, fx)

        p.setOpacity(1.0)
        p.restore()

    @staticmethod
    def _video_frame(p, img, dst: QRectF, src: QRectF, a: float, plus: bool = False) -> None:
        """One frame's `src` into `dst` at opacity `a`: on the GPU from its planes when the
        painter is GL (video_gl), else as a picture."""
        if isinstance(img, MV.Planes):
            if VGL.draw(p, img, dst, src, a, plus):
                return

            q = img.image()
            k = q.width() / max(1, img.width())
            src = QRectF(src.x() * k, src.y() * k, src.width() * k, src.height() * k)
            img = q

        p.setOpacity(a)
        if plus:
            p.save()
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            p.drawImage(dst, img, src)
            p.restore()
        else:
            p.drawImage(dst, img, src)

    def _paint_glitch(self, p, img, src: QRectF, W: int, H: int, z: float) -> None:
        """Video cuts ▸ glitch: the picture torn sideways in a few bands, with colour fringes."""
        p.save()
        for _ in range(int(2 + 4 * z)):
            y, h = random.uniform(0, H), random.uniform(H * 0.02, H * 0.10)
            dx = random.uniform(-1, 1) * W * 0.05 * z
            sy = src.y() + y / H * src.height()

            self._video_frame(p, img, QRectF(dx, y, W, h),
                              QRectF(src.x(), sy, src.width(), h / H * src.height()), 0.9)

        for dx, c in ((W * 0.012 * z, QColor(255, 40, 80)), (-W * 0.012 * z, QColor(40, 200, 255))):
            self._video_frame(p, img, QRectF(dx, 0, W, H), src, 0.28 * z, plus=True)
            p.setOpacity(0.28 * z)
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            p.fillRect(QRectF(dx, 0, W, H), QColor(c.red(), c.green(), c.blue(), int(40 * z)))
            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        p.restore()

    def _glow_on_light(self, glow: QPixmap, W: int, H: int, t: float) -> QPixmap:
        """The wash, kept to where the cover under it is lit (true black)."""
        if self._light_mask is None or self._light_mask[0] is not self.art_bg:
            self._light_mask = (self.art_bg, light_mask(self.art_bg.toImage()))

        mask = self._light_mask[1]
        src = self._art_src(self.art_bg, t)
        fx = mask.width() / self.art_bg.width()
        fy = mask.height() / self.art_bg.height()
        out = QPixmap(glow.size())

        out.fill(Qt.GlobalColor.transparent)

        p = QPainter(out)

        p.drawPixmap(0, 0, glow)
        p.scale(glow.width() / W, glow.height() / H)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.drawImage(QRectF(0, 0, W, H), mask,
                    QRectF(src.x() * fx, src.y() * fy,
                           src.width() * fx, src.height() * fy))
        p.end()
        return out

    # Drift time per rebuild, per style: the most it can move before a
    # rebuild changes some pixel by more than 3/255 (blobs per unit spread).
    # Measured 2026-10-16; see docs/notes/mild-lyrics/lyrics_gui.md.
    SCENE_STEP = {"art": 0.024, "blobs": 0.024, "wash": 0.192}

    def scene_t(self, t: float) -> float:
        """The drift time, held until the wall would visibly differ."""
        if self.bg_mode == "kawarp":
            return t                            # moves too fast to hold (scene_period)

        style = "art" if self.bg_mode == "art" else self.mesh_style
        q = self.SCENE_STEP.get(style)

        if not q:
            return t

        if style == "blobs":
            q *= max(0.25, min(1.5, self.mesh_spread))

        return math.floor(t / q) * q

    def _paint_scene(self, p, dst: QRectF, W: int, H: int) -> None:
        """The wall, crossfaded over the outgoing one mid-change (both at a
        share when either has alpha). Under a GL painter a whole music video frame
        is drawn here first, on the GPU, and the wall holds what goes over it."""
        layers = (self.mv.layers(mono()) if self.music_video and not self.clear_bg() else [])
        live = bool(layers) and layers[0][1] >= 1.0 and VGL.usable() and VGL.gl_painter(p)

        if live:
            p.save()
            p.translate(dst.x(), dst.y())
            p.scale(dst.width() / W, dst.height() / H)
            self._paint_video(p, layers, W, H, self.mv.fx(mono()))
            p.restore()

            live = VGL.usable()                         # (a first draw that failed: baked after all)

        pm = self.scene_layer(live)
        mix = self.scene_mix()
        old = self.scene_prev()
        small = pm.width() < W or (old is not None and old.width() < W)   # scene_div: filter it up

        if small:
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        def lay(pix: QPixmap) -> None:
            if pix.width() == 1 and pix.height() == 1:      # a flat wall
                p.fillRect(dst, pix.toImage().pixelColor(0, 0))
            elif dst.x() == 0 and dst.y() == 0 and device_blit(p, pix):
                pass
            else:
                p.drawPixmap(dst, pix, QRectF(pix.rect()))

        if old is not None and mix < 1.0:
            if self._scene_clear or self._scene_old_clear or live:
                p.setOpacity(1.0 - mix)

            lay(old)
            p.setOpacity(mix)
            lay(pm)
            p.setOpacity(1.0)
        else:
            lay(pm)

        if small:
            p.restore()

    def scene_div(self) -> int:
        """How much smaller than the window the wall is built: half on the
        GPU, which filters it back up for nothing. It is all soft gradients;
        see docs/notes/mild-lyrics/system/memory_mode.md (2026-10-17)."""
        lean = MM.profile(self.memory)["lean"]

        if MV.common.WIDE > 640 and self.video_wall():
            return 1                                    # a video is not a soft gradient

        if lean and self.scene_flat():
            return max(1, self.width(), self.height())   # one pixel: a fill

        # Minimal pays ~0.65ms a frame to filter it up on the CPU (2026-10-17).
        return 2 if self.gl_canvas is not None or lean else 1

    def scene_flat(self) -> bool:
        """Whether the wall is one colour all over (veil, solid, clear)."""
        if self.video_wall():
            return False

        return (self.bg_mode in ("solid", *CLEAR_MODES)
                or (self.bg_mode == "mesh" and self.mesh_style == "veil"))

    def video_period(self, new_frame: bool) -> float:
        """How soon the wall may be rebuilt again: half the video's frame time for a new frame (a fade
        at 60/s), less half a refresh. A whole frame time left no catch-up after a late step: at 60Hz
        it rounded up to whole refreshes and dropped frames (24fps showed 20) -- notes 2026-10-22."""
        dt = 0.5 * max(1 / 60, self.mv.frame_dt) if new_frame else 1 / 60

        return dt - 0.5 / max(1.0, float(self.eff_hz))

    def video_wall(self) -> bool:
        """Whether the wall is a music video frame right now (Music video on, and one to show)."""
        return (self.music_video and self.bg_mode not in CLEAR_MODES
                and getattr(self, "mv", None) is not None and bool(self.mv.layers(mono())))

    def step_viz_mix(self) -> bool:
        """Step the visualiser's bg_fade by the frame just gone; True while it
        moves."""
        goal = 1.0 if self.viz_live() else 0.0

        if self.bg_fade <= 0:
            self._viz_mix = goal

            return False

        if self._viz_mix == goal:
            return False

        step = self.frame_dt / self.bg_fade

        if abs(goal - self._viz_mix) <= step:
            self._viz_mix = goal
        else:
            self._viz_mix += step if goal > self._viz_mix else -step

        return True

    def viz_face(self, W: int, H: int):
        """The visualiser as it should be drawn, or None; the last picture is
        kept while the mix runs down."""
        if self.viz_live():
            self._viz_last = self.viz_layer(W, H)
        elif self._viz_last is not None and self._viz_mix <= 0.004:
            self._viz_last = None

            self._viz_drop()

        got = self._viz_last

        if got is None:
            return None

        d = self.VIZ_DIVS.get(self.viz_mode, self.VIZ_DIV)

        if (got.width(), got.height()) != (max(1, W // d), max(1, H // d)):
            return None

        return got

    def scene_mix(self) -> float:
        """How far the wall has changed into the new one, 0 to 1, dropping the
        outgoing picture at 1."""
        if self._scene_old is None:
            return 1.0

        if self.bg_fade <= 0:
            self._scene_old = None
            self._scene_viz = None

            return 1.0

        if self._scene_viz is not None:
            k = self._viz_mix if self._scene_viz else 1.0 - self._viz_mix

            if k >= 1.0:
                self._scene_old = None
                self._scene_viz = None

                return 1.0

            return max(0.0, k)

        k = (mono() - self._scene_from) / self.bg_fade

        if k >= 1.0:
            self._scene_old = None

            return 1.0

        k = max(0.0, k)

        return k * k * (3.0 - 2.0 * k)

    def _scene_shown(self) -> None:
        """The wall on screen is the outgoing one: mid-fade that is the mix of two. Taken as the
        newer of them alone, a song clicked back to within a fade made the wall jump."""
        mix, old, new = self.scene_mix(), self._scene_old, self._scene_pm

        if old is None or mix >= 1.0:
            self._scene_old, self._scene_old_clear = new, self._scene_clear

            return

        clear = self._scene_clear or self._scene_old_clear
        self._scene_old, self._scene_old_clear = mixed(old, new, mix, clear), clear

    def scene_prev(self) -> QPixmap | None:
        """The wall being faded out of, while there is one."""
        return self._scene_old
