"""The visualisers."""

from __future__ import annotations

import hashlib
import math
import random
from functools import lru_cache

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QRadialGradient,
)

from ..defaults import VIZ_HUSH, VIZ_MODES
from ..qt_filters import _ncs_image, _ncs_wrap
from ..tuning import mono


@lru_cache(maxsize=2)
def _halo_ornament(beat: int, teeth: int) -> tuple[float, ...]:
    """How far each of the halo's teeth stands out on this beat; asked for every frame."""
    rng = random.Random(beat * 104729)

    return tuple(0.35 + 0.65 * rng.random() for _ in range(teeth))


class Visualiser:
    """The visualisers."""

    def viz_live(self) -> bool:
        """Whether there is anything to draw. Turning the visualiser on for a
        track Spotify never analysed has to leave the background it was laid
        over exactly as it was, not blank it."""
        need = self.VIZ_NEEDS.get(self.viz_mode, "pitch")

        if not (self.viz and self.palette and getattr(self.beat, need) and self.kept("viz")):
            return False

        return bool(self.viz_on_video) or not self.video_wall()     # off: the video alone

    @staticmethod
    def _ease(cur: float, goal: float, dt: float, up: float, down: float) -> float:
        """One pole towards `goal`, faster up than down.

        Every reading the visualiser takes is a step function -- a segment
        holds one loudness for a quarter-second and then jumps -- so nothing
        off the analysis reaches the window without passing through here.
        """
        tau = up if goal > cur else down

        return cur + (goal - cur) * (1.0 - math.exp(-dt / tau))

    def viz_level(self) -> float:
        """Loudness, eased. What every mode sizes its light by."""
        return self._viz_lvl

    def viz_kick(self) -> float:
        """The beat, eased. Still an attack, but one with a frame or two of
        rise in it rather than a vertical edge."""
        return self._viz_kick

    def viz_bands(self, dt: float) -> list[float]:
        """Everything the modes read, eased (fast attack, ~1/3s release);
        unvoiced chroma replaced by loudness."""
        pos = self.position()
        want = self.beat.chroma(pos)
        ease = self._ease
        # Two poles in a row, not one: a single pole still answers a segment's
        # step with a corner, and at a 45ms attack every quarter-second step
        # read as the picture jumping. Two give each move an S of a start.
        self._viz_lvl1 = ease(self._viz_lvl1, self.beat.level(pos), dt, 0.06, 0.22)
        self._viz_lvl = ease(self._viz_lvl, self._viz_lvl1, dt, 0.06, 0.22)
        self._viz_kick1 = ease(self._viz_kick1, self.beat.energy(pos), dt, 0.03, 0.10)
        self._viz_kick = ease(self._viz_kick, self._viz_kick1, dt, 0.03, 0.10)
        goal_tone = self.beat.voiced(pos) if want else self._viz_tone
        self._viz_tone = ease(self._viz_tone, goal_tone, dt, 0.60, 0.60)

        if want:
            tone = self._viz_tone
            want = [tone * v + (1.0 - tone) * self._viz_lvl1 for v in want]

        one, two = self._viz_ch1, self._viz_ch

        for i in range(12):
            goal = want[i] if i < len(want) else 0.0
            one[i] = ease(one[i], goal, dt, 0.05, 0.20)
            two[i] = ease(two[i], one[i], dt, 0.05, 0.20)

        self.viz_sec_step(dt)
        return two

    def viz_sec_step(self, dt: float) -> None:
        """Ease the colour offset towards the section, so a new section
        cross-fades the palette round instead of swapping it in one frame. A
        jump of several (a new song, a seek) is taken at once."""
        goal = float(self._section)

        if abs(goal - self._viz_sec) > 2.5:
            self._viz_sec = goal
        else:
            self._viz_sec = self._ease(self._viz_sec, goal, dt, 0.5, 0.5)

    def _viz_col(self, tint: list[QColor], k: int) -> QColor:
        """tint[(k + section) % n], with the section taken eased: between two
        sections, the mix of their colours."""
        n = len(tint)
        s = self._viz_sec
        i = math.floor(s)
        f = s - i
        a = tint[(k + i) % n]

        if f < 0.002 or n < 2:
            return a

        b = tint[(k + i + 1) % n]

        if f > 0.998:
            return b

        g = 1.0 - f

        return QColor(int(a.red() * g + b.red() * f), int(a.green() * g + b.green() * f),
                      int(a.blue() * g + b.blue() * f), int(a.alpha() * g + b.alpha() * f))

    def _viz_tint(self, c: QColor, i: int, n: int) -> QColor:
        """The palette colour saturated up to a floor for the wall; true greys
        stay grey."""
        if not self.VIZ_SAT:
            return c

        h, sat, v, a = c.getHsvF()

        if sat >= self.VIZ_SAT and v >= 0.45:
            return c

        if h < 0:
            return QColor.fromHsvF(0.0, 0.0, max(v, 0.58), a)

        return QColor.fromHsvF(h, max(sat, self.VIZ_SAT), max(v, 0.58), a)

    def viz_tints(self) -> list[QColor]:
        """The palette every mode paints in, each colour brought up to the
        floor -- and a grey one left where it is."""
        n = len(self.palette)

        return [self._viz_tint(c, i, n) for i, c in enumerate(self.palette)]

    def _viz_a(self, f: float) -> int:
        """An alpha from a 0..1 weight, scaled by strength and kept in range.

        Strength runs past 1.0, so every alpha here has to be clamped rather
        than trusted -- Qt reads a QColor alpha of 300 as 44 and the brightest
        blob in the frame turns into the faintest one.
        """
        return max(0, min(255, int(self.VIZ_ALPHA * f * self.viz)))

    def viz_clock(self, now: float) -> float:
        """Drift time for the modes that drift.

        A fast song should move faster, but only somewhat -- taking tempo
        straight would have a 170bpm track tearing across the window.
        """
        return self._viz_phase

    def viz_advance(self, dt: float) -> None:
        """Move the drift on by one frame at today's speed.

        The drift is summed frame by frame, not taken as ``now * speed``: the
        monotonic clock is the time since boot, so any change in the speed (a
        new tempo guess, Motion, power saving) times that would throw every
        shape to a new place at once.
        """
        tempo = self.beat.tempo or 120.0

        self._viz_phase += dt * 0.06 * self.motion_now() * (0.55 + 0.45 * tempo / 120.0)

    def _viz_drop(self) -> None:
        """The visualiser's pictures let go once it has faded out (2026-12-08): they
        were kept for the rest of the session, a window-sized one each (5.8 MB at
        1600x900, and its texture on the GPU)."""
        self._viz_pm, self._viz_key = None, None

        self._viz_pool.clear()

    def viz_layer(self, W: int, H: int) -> QPixmap:
        """The driven visualiser layer in the chosen mode, painted at a reduced
        size and added (Plus) over the finished wall."""
        now = mono()
        # The palette too: a cover arriving while paused recolours the picture kept.
        key = (W, H, self.viz, self.viz_mode, self._section, tuple(c.rgb() for c in self.palette))

        if (self.clock.status != "Playing" and self._viz_pm is not None
                and self._viz_key == key):
            return self._viz_pm

        # Visualiser frame rate (perf_opts): the last picture again until due.
        if (self.viz_fps > 0 and self._viz_pm is not None and self._viz_key == key
                and not self._viz_pace.ready(now, self.viz_fps)):
            return self._viz_pm

        dt = min(0.25, now - self._viz_at) if self._viz_at else 1 / 60.0
        self._viz_at = now
        bands = self.viz_bands(dt)

        self.viz_advance(dt)

        d = self.VIZ_DIVS.get(self.viz_mode, self.VIZ_DIV)
        w, h = max(1, W // d), max(1, H // d)
        # Two pictures drawn into by turns, not a new one a frame (2026-12-08: a
        # window-sized one was ~1ms a frame to allocate and fault in). The one
        # drawn last frame is left alone: _viz_last may still show it.
        pool = self._viz_pool

        if len(pool) != 2 or pool[0].width() != w or pool[0].height() != h:
            pool[:] = [QPixmap(w, h), QPixmap(w, h)]

        pm = pool[1] if self._viz_pm is pool[0] else pool[0]

        pm.fill(Qt.GlobalColor.transparent)

        p = QPainter(pm)

        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)

        mode = self.viz_mode if self.viz_mode in VIZ_MODES else "bloom"

        getattr(self, "_viz_" + mode)(p, w, h, bands, now)
        if self.viz_mode in VIZ_HUSH:
            self._viz_hush(p, w, h)

        p.end()

        self._viz_key, self._viz_pm = key, pm

        return pm

    def _viz_bloom(self, p, w, h, bands: list[float], now: float) -> None:
        """The mesh driven by sound: each drifting blob owns a slice of the
        twelve pitch classes."""
        span = max(w, h)
        n = len(self.palette)
        t = self.viz_clock(now)
        loud = self.viz_level()
        tint = self.viz_tints()
        share = 2.5 / max(2.5, n)
        lifts = []

        for i in range(n):
            lo, hi = i * 12 // n, (i + 1) * 12 // n

            lifts.append(sum(bands[lo:hi]) / max(1, hi - lo))

        reach = max(lifts) - min(lifts)
        # The spread-out reading is faded in by how much pitch and spread
        # there is: switched at a threshold, every blob jumped as it crossed.
        u = max(0.0, min(1.0, (self._viz_tone - 0.25) / 0.20))
        mix = 0.5 * u * u * (3 - 2 * u) * min(1.0, reach / 0.04)

        if mix > 0.0:
            base = min(lifts)
            lifts = [(1.0 - mix) * v + mix * (0.10 + 0.90 * (v - base) / reach)
                     for v in lifts]

        for i in range(n):
            c = self._viz_col(tint, i)
            ph = i * 2.399
            lift = lifts[i]
            kick = self.viz_kick() * (1.0 - 0.18 * i)
            cx = w * (0.5 + 0.40 * math.sin(t * 1.9 + ph))
            cy = h * (0.5 + 0.40 * math.cos(t * 1.4 + ph * 1.7))
            rad = span * (0.46 + 0.15 * math.sin(t * 1.1 + ph)) * (
                0.80 + 0.26 * lift + 0.10 * kick)
            a = self._viz_a(share * (0.55 + 0.30 * loud) * (0.70 + 0.30 * lift))
            g = QRadialGradient(cx, cy, max(1.0, rad))

            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), a))
            g.setColorAt(0.55, QColor(c.red(), c.green(), c.blue(), a // 3))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            p.fillRect(0, 0, w, h, QBrush(g))

    VIZ_RING = 1.35

    def _viz_pulse(self, p, w, h, bands: list[float], now: float) -> None:
        """One ring per beat, expanding from the middle, from the metrical grid
        only."""
        pos = self.position()
        span = max(w, h) * 0.62
        tint = self.viz_tints()
        cx, cy = w * 0.5, h * 0.5
        loud = self.viz_level()

        for i, start, strength in self.beat.recent(pos, self.VIZ_RING):
            age = max(0.0, min(1.0, (pos - start) / self.VIZ_RING))
            a = self._viz_a(1.9 * (1.0 - age) ** 1.7 * strength
                            * (0.45 + 0.55 * loud))

            if a <= 0:
                continue

            c = self._viz_col(tint, i)
            r = span * (0.05 + 1.15 * age)
            thick = span * (0.04 + 0.13 * age)
            out = r + thick
            body = QColor(c.red(), c.green(), c.blue(), a)
            clear = QColor(c.red(), c.green(), c.blue(), 0)
            g = QRadialGradient(cx, cy, out)

            g.setColorAt(0.0, clear)

            inner = (r - thick) / out

            if inner > 0.02:
                g.setColorAt(inner, clear)

            g.setColorAt(r / out, body)
            g.setColorAt(1.0, clear)
            p.fillRect(0, 0, w, h, QBrush(g))

        core = self._viz_col(tint, 0)
        a = self._viz_a(0.35 + 0.60 * self.viz_kick())
        g = QRadialGradient(cx, cy, max(1.0, span * 0.42))

        g.setColorAt(0.0, QColor(core.red(), core.green(), core.blue(), a))
        g.setColorAt(1.0, QColor(core.red(), core.green(), core.blue(), 0))
        p.fillRect(0, 0, w, h, QBrush(g))

    def _viz_bars(self, p, w, h, bands: list[float], now: float) -> None:
        """The twelve pitch classes as columns in circle-of-fifths order, full
        size and hard-edged."""
        n = len(self.palette)
        tint = self.viz_tints()
        loud = self.viz_level()
        kick = self.viz_kick()
        gap = w / 12.0
        bw = gap * 0.58
        floor = h * 0.97

        for j in range(12):
            cls = (j * 7) % 12
            v = (bands[cls] if cls < len(bands) else 0.0) ** 2
            tall = floor * (0.05 + 0.80 * v * (0.40 + 0.60 * loud) + 0.09 * kick)
            c = self._viz_col(tint, j * n // 12)
            a = self._viz_a(0.45 + 0.55 * v)
            g = QLinearGradient(0.0, floor, 0.0, floor - tall)

            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), a))
            g.setColorAt(0.6, QColor(c.red(), c.green(), c.blue(), a // 2))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            p.fillRect(QRectF(gap * j + (gap - bw) / 2, floor - tall, bw, tall),
                       QBrush(g))

    def _viz_tide(self, p, w, h, bands: list[float], now: float) -> None:
        """A horizon that rises with loudness and moves with tempo: the calm
        mode."""
        loud = self.viz_level()
        kick = self.viz_kick()
        n = len(self.palette)
        tint = self.viz_tints()
        t = self.viz_clock(now) * 2.6

        for i in range(min(3, n)):
            c = self._viz_col(tint, i)
            base = h * (0.68 + 0.10 * i)
            amp = h * (0.035 + 0.085 * loud + 0.035 * kick) * (1.0 - 0.22 * i)
            path = QPainterPath()

            path.moveTo(0.0, h)

            steps = 40

            for k in range(steps + 1):
                u = k / steps
                y = base - amp * (math.sin(t * 0.9 + u * 6.1 + i * 1.7)
                                  + 0.5 * math.sin(t * 1.5 - u * 9.7 + i))

                path.lineTo(w * u, y)

            path.lineTo(w, h)
            path.closeSubpath()

            a = self._viz_a(0.20 + 0.30 * loud)
            g = QLinearGradient(0.0, base - amp * 2.0, 0.0, h)

            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), a))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), max(0, a // 4)))
            p.fillPath(path, QBrush(g))

    @staticmethod
    def _viz_tri(x: float, y: float, r: float, rot: float) -> QPainterPath:
        """An upright equilateral triangle about (x, y), turned by `rot`."""
        path = QPainterPath()

        for k in range(3):
            ang = rot + k * 2.0 * math.pi / 3.0 - math.pi / 2.0
            pt = QPointF(x + r * math.cos(ang), y + r * math.sin(ang))

            if k == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)

        path.closeSubpath()
        return path

    @staticmethod
    def _viz_fifths(bands: list[float]) -> list[float]:
        """The twelve in circle-of-fifths order, as the bars stand them."""
        return [bands[(j * 7) % 12] if (j * 7) % 12 < len(bands) else 0.0
                for j in range(12)]

    @staticmethod
    def _viz_round(vals: list[float], u: float) -> float:
        """The twelve read as a smooth closed curve at 0..1 round it -- no
        seam where the last class meets the first."""
        x = (u % 1.0) * 12.0
        j = int(x) % 12
        f = x - int(x)
        f = f * f * (3 - 2 * f)

        return vals[j] * (1 - f) + vals[(j + 1) % 12] * f

    def _viz_slots(self, p, cx, cy, reach, vals, t, kick, fill: bool,
                   weight: float) -> None:
        """Twelve triangles on a ring about the middle, one per pitch class in
        fifths order, so a chord lights an arc of them and a key change walks
        the lit part round. Shared by prism (outlined) and halo (filled)."""
        n = len(self.palette)
        tint = self.viz_tints()
        span = reach / 0.40

        for j in range(12):
            v = vals[j]
            c = self._viz_col(tint, j * n // 12)
            ang = j * math.pi / 6.0 + t * 0.15
            rr = reach * (1.0 + 0.06 * kick) * (1.0 + 0.10 * math.sin(t + j))
            x, y = cx + rr * math.cos(ang), cy + rr * math.sin(ang)
            r = span * (0.035 + 0.07 * v)
            a = self._viz_a(weight * (0.20 + 0.70 * v * v))
            path = self._viz_tri(x, y, r, t * (0.5 if j % 2 else -0.5) + j)
            col = QColor(c.red(), c.green(), c.blue(), a)

            if fill:
                p.setPen(Qt.PenStyle.NoPen)
                p.fillPath(path, QBrush(col))
            else:
                pen = QPen(col)

                pen.setWidthF(max(1.0, span * 0.004))
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPath(path)

    def _viz_hush(self, p, w, h) -> None:
        """Dim the middle of the layer, where the lyrics are, for the crisp
        modes."""
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)

        g = QLinearGradient(0.0, 0.0, 0.0, float(h))
        keep, quiet = QColor(0, 0, 0, 255), QColor(0, 0, 0, 90)

        g.setColorAt(0.0, keep)
        g.setColorAt(0.26, keep)
        g.setColorAt(0.40, quiet)
        g.setColorAt(0.60, quiet)
        g.setColorAt(0.74, keep)
        g.setColorAt(1.0, keep)

        # Only the band that dims: above 0.26 and below 0.74 the gradient keeps
        # all of it, and DestinationIn at full alpha changes nothing (2026-12-08:
        # the whole-layer fill was a tenth of a halo or lines frame).
        top = max(0, int(math.floor(h * 0.26)) - 1)
        bot = min(h, int(math.ceil(h * 0.74)) + 1)

        p.fillRect(0, top, w, bot - top, QBrush(g))

    def _viz_lines(self, p, w, h, bands: list[float], now: float) -> None:
        """Thin waves across the window from the twelve in fifths order,
        flicked by the beat (after Kauna's frequency lines)."""
        tint = self.viz_tints()
        loud = self.viz_level()
        kick = self.viz_kick()
        t = self.viz_clock(now) * 6.0 + 0.6 * kick
        vals = self._viz_fifths(bands)
        lines, steps = 5, 96
        mid = h * 0.5

        for k in range(lines):
            c = self._viz_col(tint, k)
            a = self._viz_a(1.8 * (1.0 - 0.7 * k / lines) * (0.5 + 0.5 * loud))

            if a <= 0:
                continue

            pen = QPen(QColor(c.red(), c.green(), c.blue(), a))

            pen.setWidthF(max(1.2, h * 0.003))
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)

            path = QPainterPath()

            for s in range(steps + 1):
                u = s / steps
                x = u * 11.0
                j = min(10, int(x))
                f = x - j
                f = f * f * (3 - 2 * f)
                v = vals[j] * (1 - f) + vals[j + 1] * f
                y = mid - h * math.sin(math.pi * u) * (
                    0.08 + 0.30 * v * (0.4 + 0.6 * loud) + 0.10 * kick) * math.sin(
                    t + u * (9.0 + 2.0 * k) + k * 0.8)

                if s == 0:
                    path.moveTo(0.0, y)
                else:
                    path.lineTo(w * u, y)

            p.drawPath(path)

    def _viz_confetti(self, p, w, h, bands: list[float], now: float) -> None:
        """Coloured discs thrown on each beat in the loudest pitch class's
        colour, seeded by beat index (after Kauna's confetti)."""
        pos = self.position()
        n = len(self.palette)
        tint = self.viz_tints()
        loud = self.viz_level()
        span = min(w, h)
        life = 2.2
        peak = max(range(12), key=lambda k: bands[k] if k < len(bands) else 0.0)
        home = peak * n // 12

        p.setPen(Qt.PenStyle.NoPen)
        for i, start, strength in self.beat.recent(pos, life):
            secs = max(0.0, pos - start)
            age = min(1.0, secs / life)
            grow = 1.0 - (1.0 - min(1.0, secs / 0.12)) ** 3
            rng = random.Random(i * 7919)
            hue = self._viz_hue.setdefault(i, home)

            for k in range(6):
                c = self._viz_col(tint, hue + (k % 2))
                x = w * rng.random() + span * 0.10 * (rng.random() - 0.5) * age
                y = h * rng.random() + h * 0.12 * age * age
                r = span * (0.012 + 0.035 * rng.random()) * (
                    0.6 + 0.8 * strength) * (0.7 + 0.5 * age) * grow
                a = self._viz_a(1.6 * (1.0 - age) ** 1.4 * (0.5 + 0.5 * loud))

                if a <= 0 or r < 0.5:
                    continue

                g = QRadialGradient(x, y, r)

                g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), a))
                g.setColorAt(0.7, QColor(c.red(), c.green(), c.blue(), a * 2 // 3))
                g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
                p.setBrush(QBrush(g))
                p.drawEllipse(QPointF(x, y), r, r)

        if len(self._viz_hue) > 64:
            for old in sorted(self._viz_hue)[:-16]:
                del self._viz_hue[old]

    def _viz_prism(self, p, w, h, bands: list[float], now: float) -> None:
        """A luminous triangle (beat glow, loudness size, tempo turn) ringed by
        twelve small ones (after Kauna)."""
        tint = self.viz_tints()
        loud = self.viz_level()
        kick = self.viz_kick()
        t = self.viz_clock(now) * 3.0
        cx, cy = w * 0.5, h * 0.5
        span = min(w, h)

        self._viz_slots(p, cx, cy, span * 0.40, self._viz_fifths(bands), t,
                        kick, fill=False, weight=1.0)
        p.setBrush(Qt.BrushStyle.NoBrush)

        c = self._viz_col(tint, 0)
        r = span * (0.26 + 0.06 * loud + 0.04 * kick)

        for wd, al in ((0.10, 0.35), (0.045, 0.7), (0.015, 1.6)):
            pen = QPen(QColor(c.red(), c.green(), c.blue(),
                              self._viz_a(al * (0.45 + 0.55 * kick + 0.2 * loud))))

            pen.setWidthF(max(1.0, span * wd))
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.drawPath(self._viz_tri(cx, cy, r, t))

        c2 = self._viz_col(tint, 1)
        pen = QPen(QColor(c2.red(), c2.green(), c2.blue(),
                          self._viz_a(0.8 * (0.4 + 0.6 * loud))))

        pen.setWidthF(max(1.0, span * 0.008))
        p.setPen(pen)
        p.drawPath(self._viz_tri(cx, cy, r * 0.62, -t * 1.3 + math.pi))

    VIZ_TEETH = 180

    def _viz_halo(self, p, w, h, bands: list[float], now: float) -> None:
        """A glowing jagged ring swelling by the twelve in fifths order, with a
        seeded ornament reseeded per beat (after Kauna's spectrum circle)."""
        pos = self.position()
        tint = self.viz_tints()
        loud = self.viz_level()
        kick = self.viz_kick()
        t = self.viz_clock(now) * 2.0
        cx, cy = w * 0.5, h * 0.5
        span = min(w, h)
        vals = self._viz_fifths(bands)

        self._viz_slots(p, cx, cy, span * 0.46, vals, t * 0.5, kick,
                        fill=True, weight=0.35)

        last = self.beat.recent(pos, 4.0)
        teeth = self.VIZ_TEETH
        goal = _halo_ornament(last[-1][0] if last else 0, teeth)
        # Each beat reseeds the ornament; the teeth grow into the new one over
        # a fifth of a second instead of all changing in one frame.
        jag = self._halo_jag

        if len(jag) != teeth:
            jag[:] = goal
        else:
            dt = min(0.25, max(0.0, now - self._halo_jag_at))
            k = 1.0 - math.exp(-dt / 0.09)

            for j in range(teeth):
                jag[j] += (goal[j] - jag[j]) * k

        self._halo_jag_at = now
        base = span * (0.25 + 0.02 * loud)
        reach = span * (0.03 + 0.12 * (0.4 + 0.6 * loud)) * (1.0 + 0.35 * kick)
        outer, inner, spokes = [], [], []
        o_pts, i_pts = [], []
        turn = t * 0.25
        prev = None
        x0 = y0 = math.inf
        x1 = y1 = -math.inf

        for s in range(teeth + 1):
            k = s % teeth
            u = k / teeth
            v = self._viz_round(vals, u)
            ang = turn + u * 2.0 * math.pi
            ca, sa = math.cos(ang), math.sin(ang)
            ro = base + reach * v * jag[k]
            ri = base - 0.55 * reach * v * jag[(k * 7 + 3) % teeth]
            po, pi = QPointF(cx + ro * ca, cy + ro * sa), QPointF(cx + ri * ca, cy + ri * sa)
            x0, x1 = min(x0, po.x(), pi.x()), max(x1, po.x(), pi.x())
            y0, y1 = min(y0, po.y(), pi.y()), max(y1, po.y(), pi.y())

            if prev is not None:
                outer.append(QLineF(prev[0], po))
                inner.append(QLineF(prev[1], pi))

            prev = po, pi

            o_pts.append(po)
            i_pts.append(pi)
            if s < teeth and s % 2 == 0:
                spokes.append(QLineF(pi, po))

        c = self._viz_col(tint, 0)
        f = 0.55 + 0.30 * loud + 0.25 * kick
        wide = max(1.0, span * 0.028)
        box = QRectF(x0 - wide, y0 - wide, x1 - x0 + 2 * wide, y1 - y0 + 2 * wide)
        a_wide = self._viz_a(0.30 * f)
        a_mid = min(255, a_wide + self._viz_a(0.75 * f))
        core = QColor(min(255, c.red() + 150), min(255, c.green() + 150),
                      min(255, c.blue() + 150), self._viz_a(1.6 * f))

        for ring in ((outer, o_pts), (inner, i_pts)):
            self._halo_band(p, box, 0.5, [
                (ring, wide, QColor(c.red(), c.green(), c.blue(), a_wide)),
                (ring, max(1.0, span * 0.010),
                 QColor(c.red(), c.green(), c.blue(), a_mid))])
            self._halo_band(p, box, 1.0, [(ring, max(1.0, span * 0.0035), core)])

        comb = QColor(c)

        comb.setAlpha(self._viz_a(0.9 * (0.5 + 0.5 * loud)))

        pen = QPen(comb)

        pen.setWidthF(max(1.0, span * 0.0025))
        p.setPen(pen)
        p.drawLines(spokes)

    def ncs_picture(self, side: int, colour: QColor):
        """The NCS sphere, side x side at most (ncs_viz.SIDE_MAX), lit in
        `colour`, as a premultiplied QImage; None without numpy, or before
        the first is drawn. Placed by the song's position, as the original
        is: the noise drifts by half the time plus the loudness heard so far,
        and the sphere swells with the loudness averaged over 0.15s about the
        playhead. Drawn on a worker thread for the frame after this one, so
        what comes back now was asked for a frame ago for now."""
        if self._ncs is None:
            try:
                from drawing import ncs_viz
            except Exception:                           # noqa: BLE001
                return None

            if not ncs_viz.usable():
                return None

            self._ncs_mod = ncs_viz
            self._ncs = ncs_viz.Worker(_ncs_image, wrap=_ncs_wrap)

        NV, work = self._ncs_mod, self._ncs
        tid = self.clock.tid or ""

        if tid != self._ncs_tid:
            self._ncs_tid = tid
            self._ncs_seed = int(hashlib.md5(tid.encode()).hexdigest()[:8], 16)

            work.forget()

        segs, env = self.beat.segs, self.beat.env
        seen, curve = self._ncs_curve
        # The list itself is held, not its id(); a live one is cut and grown in place.
        size = (len(segs), len(env), segs[-1] if segs else None)

        if curve is None or seen[0] is not segs or seen[1] != size:
            curve = NV.Curve(segs, env)
            self._ncs_curve = ((segs, size), curve)

        pos = self.position()

        if self.clock.status == "Playing":
            pos += max(1 / 240, min(0.05, float(self.frame_dt)))  # where it will be shown

        side = max(8, min(int(side), NV.SIDE_MAX))
        job = {"seed": self._ncs_seed, "offset": curve.offset(pos),
               "amp": curve.average(pos), "side": side,
               "rgb": (colour.red(), colour.green(), colour.blue())}
        got = work.latest(side)

        if (got is None or any(got[0][k] != job[k] for k in job)) and (
                got is None or self.viz_fps <= 0
                or self._ncs_pace.ready(mono(), self.viz_fps)):
            # Visualiser frame rate (perf_opts): asked at most that often.
            work.ask(job)

        return got[1] if got is not None else None

    def _paint_wall_ncs(self, p, W: int, H: int, vis: float) -> None:
        """The NCS sphere drawn straight onto the wall, not through the
        window-sized visualiser layer the other modes paint into: that layer
        is a new window-sized picture every frame (a full-screen texture on
        the GPU canvas) around a square that is all NCS needs."""
        now = mono()

        if self.viz_live():
            dt = min(0.25, now - self._viz_at) if self._viz_at else 1 / 60.0
            self._viz_at = now

            self.viz_bands(dt)                  # the eased section colour, as the layer steps it

        side = min(W, H)
        dev = p.device()
        k = dev.devicePixelRatioF() if dev is not None else 1.0
        img = self.ncs_picture(int(side * k), self._viz_col(self.viz_tints(), 0))

        if img is None:
            return

        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        p.setOpacity(max(0.0, min(1.0, vis * self.viz)))
        p.drawImage(QRectF((W - side) / 2, (H - side) / 2, side, side), img)
        p.restore()

    def _viz_ncs(self, p, w, h, bands: list[float], now: float) -> None:
        """The NCS visualiser (after Konsl's spicetify-visualizer): a sheet of
        dots in drifting noise, held in a sphere sized by the loudness."""
        side = min(w, h)
        img = self.ncs_picture(side, self._viz_col(self.viz_tints(), 0))

        if img is None:
            return

        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setOpacity(max(0.0, min(1.0, self.viz)))
        p.drawImage(QRectF((w - side) / 2, (h - side) / 2, side, side), img)
        p.restore()

    @staticmethod
    def _halo_band(p, box: QRectF, scale: float, strokes) -> None:
        """Stroke the halo's ring into its own layer as segments in SOURCE mode
        (no stroker, no double-up), glow at half resolution, then add it."""
        dev = p.device()
        k = scale * (dev.devicePixelRatioF() if dev is not None else 1.0)
        tf = p.worldTransform()
        x, y = box.x(), box.y()

        if tf.type() in (tf.TransformationType.TxNone,
                         tf.TransformationType.TxTranslate):
            # Start the layer on a device pixel, so the core is copied across
            # one to one and not resampled into a blur.
            x = math.floor((x + tf.dx()) * k) / k - tf.dx()
            y = math.floor((y + tf.dy()) * k) / k - tf.dy()

        gw = max(1, math.ceil((box.right() - x) * k))
        gh = max(1, math.ceil((box.bottom() - y) * k))
        img = QImage(gw, gh, QImage.Format.Format_ARGB32_Premultiplied)

        img.fill(0)

        g = QPainter(img)

        g.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        g.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        g.scale(k, k)
        g.translate(-x, -y)
        for (lines, points), width, col in strokes:
            pen = QPen(col)

            pen.setWidthF(width)
            if width * k < 3.0:
                pen.setCapStyle(Qt.PenCapStyle.SquareCap)
                g.setPen(pen)
                g.drawLines(lines)
                continue

            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            g.setPen(pen)
            g.drawLines(lines)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            g.setPen(pen)
            g.drawPoints(points)

        g.end()
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(QRectF(x, y, gw / k, gh / k), img)
        p.restore()
