"""Beat: Spotify's audio analysis, and what the visualiser takes from it."""

from __future__ import annotations

import bisect
from array import array


class Beat:
    """Spotify's audio analysis of the playing track (beats, bars, sections,
    segments) via Spicetify."""

    JS = "Promise.race([Spicetify.getAudioData(%s).then(d => ({" \
         "dur: d.track.duration, tempo: d.track.tempo," \
         "beats: d.beats.map(b => [b.start, b.confidence])," \
         "sections: d.sections.map(s => s.start)," \
         "tatums: (d.tatums || []).map(t => t.start)," \
         "segs: d.segments.map(s => [s.start, s.loudness_max])," \
         "env: d.segments.map(s => [s.loudness_start, s.loudness_max_time," \
         " s.loudness_end || 0])," \
         "pitch: d.segments.map(s => (s.pitches || [])" \
         ".map(v => +(+v || 0).toFixed(3)))," \
         "timbre: d.segments.map(s => (s.timbre || [])" \
         ".map(v => +(+v || 0).toFixed(1)))}))," \
         "new Promise(r => setTimeout(() => r(null), %d))])"

    def __init__(self) -> None:
        self.clear()

    def clear(self) -> None:
        self.tempo = 0.0
        self.beats: list[tuple[float, float]] = []
        self.starts: list[float] = []
        self.sections: list[float] = []
        self.tatums: list[float] = []
        self.segs: list[tuple[float, float]] = []
        self.seg_starts: list[float] = []
        # (loudness_start, loudness_max_time, loudness_end) beside each of
        # segs, from Spotify only: the NCS visualiser's rise to each peak.
        self.env: list[tuple[float, float, float]] = []
        self.pitch: list[list[float]] = []
        self.timbre: list[list[float]] = []
        self.lo = self.hi = 0.0         # the quietest and loudest of segs, dB
        self.plo = self.phi = 0.0       # the same without the outer tenths: what level() spans
        self.live = False           # heard as it plays (live_audio), not Spotify's
        self.own = False            # our own player's song, analysed whole (audio_analysis)

    def extend(self, rows: list, tempo: float) -> None:
        """Add rows heard live, (t, loudness dB, chroma, beat 0..1); a row
        from before the last one is a seek back, and drops what followed."""
        if not rows:
            return

        if not self.live:
            self.clear()

            self.live = True

        t0 = rows[0][0]

        if self.seg_starts and t0 < self.seg_starts[-1] - 0.3:
            cut = bisect.bisect_left(self.seg_starts, t0)

            del self.segs[cut:], self.seg_starts[cut:], self.pitch[cut:]

            cut = bisect.bisect_left(self.starts, t0)

            del self.beats[cut:], self.starts[cut:]

        for t, loud, chroma, beat in rows:
            if self.seg_starts and t <= self.seg_starts[-1]:
                continue

            self.segs.append((t, loud))
            self.seg_starts.append(t)
            self.pitch.append(chroma)
            if beat:
                self.beats.append((t, beat))
                self.starts.append(t)

        self.tempo = tempo or self.tempo
        louds = sorted(l for _, l in self.segs[-1300:] if l > -90.0)   # the last minute

        if len(louds) < 40:
            self.lo, self.hi, self.plo, self.phi = -60.0, -6.0, -40.0, -10.0
        else:
            self.lo, self.hi = louds[0], louds[-1]
            self.plo = louds[int(len(louds) * 0.10)]
            self.phi = louds[min(len(louds) - 1, int(len(louds) * 0.90))]

    def load(self, data: dict, length: float) -> bool:
        """A bogus uri makes getAudioData quietly return the CURRENT track's
        analysis, so refuse anything whose duration does not match the track we
        are actually playing -- otherwise the whole song pulses to the wrong beat."""
        if not data or not data.get("beats"):
            return False

        if length and abs(float(data.get("dur", 0)) - length) > 2.0:
            return False

        self.clear()

        self.tempo = float(data.get("tempo") or 0)
        self.beats = [(float(s), float(c)) for s, c in data["beats"]]
        self.starts = [b[0] for b in self.beats]
        self.sections = [float(s) for s in data.get("sections") or []]
        self.tatums = [float(t) for t in data.get("tatums") or []]
        self.segs = [(float(s), float(l)) for s, l in data.get("segs") or []]
        self.seg_starts = [s[0] for s in self.segs]
        env = data.get("env") or []
        self.env = ([(float(a or -60), float(b or 0), float(c or -60)) for a, b, c in env]
                    if len(env) == len(self.segs) else [])

        for name in ("pitch", "timbre"):
            rows = data.get(name) or []

            if len(rows) != len(self.segs):
                rows = []
            elif name == "pitch":
                # float32 rows (audio_analysis.pitch_rows): our own analysis's are
                # shared, not copied; Spotify's lists made compact the same way.
                rows = [r if isinstance(r, array) else array("f", r) for r in rows]
            else:
                rows = [[float(v) for v in row] for row in rows]

            setattr(self, name, rows)

        louds = [l for _, l in self.segs]
        self.lo, self.hi = (min(louds), max(louds)) if louds else (0.0, 0.0)

        if louds:
            ranked = sorted(louds)
            self.plo = ranked[int(len(ranked) * 0.10)]
            self.phi = ranked[min(len(ranked) - 1, int(len(ranked) * 0.90))]

        self.beats = [
            (s, (0.45 + 0.55 * c) * (0.35 + 0.65 * self.loudness(s)))
            for s, c in self.beats
        ]

        return True

    def seg_at(self, pos: float) -> int:
        """Which segment is sounding at `pos`, or -1 with nothing to say.

        The index into `segs`, `pitch` and `timbre` alike -- all three are cut
        the same way, which is the only reason the spectral rows are worth
        keeping in this shape.
        """
        if not self.seg_starts:
            return -1

        return max(0, bisect.bisect_right(self.seg_starts, pos) - 1)

    def loudness(self, pos: float) -> float:
        """Segment loudness at `pos`, normalised over this track's own range, so
        a quiet song still reacts instead of flatlining."""
        if not self.segs or self.hi <= self.lo:
            return 0.6

        i = self.seg_at(pos)

        return max(0.0, min(1.0, (self.segs[i][1] - self.lo) / (self.hi - self.lo)))

    def chroma(self, pos: float) -> list[float]:
        """The twelve pitch-class strengths at `pos` (peak-normalised, so scale
        by `loudness`), or nothing."""
        if not self.pitch:
            return []

        i = self.seg_at(pos)

        return self.pitch[i] if 0 <= i < len(self.pitch) else []

    def voiced(self, pos: float) -> float:
        """How much pitch there is to answer to at `pos` (0..1), from how peaky
        the chroma vector is."""
        row = self.chroma(pos)

        if not row:
            return 0.0

        flat = sum(row) / len(row)

        return max(0.0, min(1.0, (0.72 - flat) / 0.34))

    def recent(self, pos: float, span: float) -> list[tuple[int, float, float]]:
        """(index, start, strength) for every beat in the `span` seconds up to
        `pos`, oldest first."""
        if not self.starts:
            return []

        lo = bisect.bisect_left(self.starts, pos - span)
        hi = bisect.bisect_right(self.starts, pos)

        return [(i, self.beats[i][0], self.beats[i][1]) for i in range(lo, hi)]

    def level(self, pos: float) -> float:
        """Loudness normalised over the 10th to 90th percentile, so it actually
        varies; `loudness` stays full-range for the beat weights."""
        if not self.segs or self.phi <= self.plo:
            return 0.6

        i = self.seg_at(pos)

        return max(0.0, min(1.0, (self.segs[i][1] - self.plo) / (self.phi - self.plo)))

    def energy(self, pos: float) -> float:
        """0..1, spiking on each beat and decaying, scaled by how loud it is."""
        if not self.beats:
            return 0.0

        i = bisect.bisect_right(self.starts, pos) - 1

        if i < 0:
            return 0.0

        start, strength = self.beats[i]
        span = (self.beats[i + 1][0] - start) if i + 1 < len(self.beats) else 0.5
        t = (pos - start) / max(0.08, span)

        if t >= 1.0:
            return 0.0

        return max(0.0, min(1.0, (1.0 - t) ** 2.2 * strength))

    def section(self, pos: float) -> int:
        if not self.sections:
            return 0

        return max(0, bisect.bisect_right(self.sections, pos) - 1)

    def grain(self) -> float:
        """How long the median segment runs -- the finest moment this analysis
        can place, and so the floor on anything ever timed from it. Median and
        not mean because a long held note is one enormous segment and would
        otherwise report a resolution the rest of the track does not have."""
        if len(self.seg_starts) < 2:
            return 0.0

        gaps = sorted(b - a for a, b in zip(self.seg_starts, self.seg_starts[1:]))

        return gaps[len(gaps) // 2]
