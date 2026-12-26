"""The song's facts, and a card made of its lyrics."""

from __future__ import annotations

import re

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPixmap, QRadialGradient,
)
from PyQt6.QtWidgets import QApplication

import lyric_doc as SL
import lyric_sources as LS
import music_video as MV
from sound import audio_analysis as AA, sound_quality as SQ
from renderers import TEXT
from ..config import save_dir
from ..offset_fit import EST_AGREE, EST_CONF_MIN, EST_MAX, EST_RANGE
from ..song_names import off_s
from ..text_shapes import wrap_rows


def safe_name(text: str, most: int) -> str:
    """Text as the name of a file on any system, `most` letters of it."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text)[:most]


def _measured_said(win, held: str) -> str:
    """What became of the offset measured from where the words are sung (the "Measured" row)."""
    est, own = win.est, win.own_est() or {}
    spread = float(est.get("spread", EST_RANGE * 2.0))

    if not win.auto_time:
        return "auto timing off"

    if est.get("cleared"):
        return "cleared"

    if held in win.offsets:
        return ("heard right, applied" if win.offsets[held] == round(est["delta"], 3)
                else "hand correction wins")

    if own.get("sure") and not own.get("cleared"):
        return "the song's own audio wins"

    if est["conf"] < EST_CONF_MIN:
        return f"conf {est['conf']:.2f}, too close to call"

    if spread > EST_AGREE:
        return f"halves disagree by {spread:.2f}s, not trusted"

    return f"past {EST_MAX:.2f}s, too big to trust" if abs(est["delta"]) > EST_MAX else ""


def _heard_said(win, own: dict, held: str) -> str:
    """The same for the one heard in the song's own audio (the "Heard" row)."""
    if not win.auto_time:
        return "auto timing off"

    if own.get("cleared"):
        return "cleared"

    if held in win.offsets:
        return "hand correction wins"

    if own.get("sure"):
        return "applied"

    if abs(own["delta"]) <= AA.OFFSET_NEAR:
        return f"within {AA.OFFSET_NEAR:.1f}s: right, as far as this can tell"

    return "not sure, not used"


class InfoPanel:
    """The song's facts, and a card made of its lyrics."""

    def info_rows(self) -> list[tuple[str, str]]:
        m, doc = self.clock.meta, SL.payload(self.body or {})
        syl = sum(len(l.get("syls") or []) for l in self.lines)
        tid = self.clock.tid or ""
        rows = [(name, value) for name, value in
                (("Title", m.get("title", "")), ("Artist", self.artist()),
                 ("Album", m.get("album", ""))) if str(value).strip()]

        if doc:
            rows += [
                ("Lyrics", {"syllable": "word-synced", "line": "line-synced",
                            "static": "unsynced"}.get(LS.quality(doc), "—")),
                ("Language", self._said_language(doc)),
                ("Lines", f"{len([l for l in self.lines if not l.get('dots')])}"
                          + (f", {syl} syllables" if syl else "")),
            ]
            if any(l.get("pieces_roman") for l in self.lines):
                rows.append(("Romanised", "yes"))

            writers = LS.writers_of(doc)

            if writers:
                shown = ", ".join(writers[:6])

                if len(writers) > 6:
                    shown += f" +{len(writers) - 6} more"

                rows.append(("Songwriters", shown))

            rows.append(("Source", self.source_name(doc)))

            made = self.made_by(doc)

            if made:
                rows.append(("Credited", made))

        if self.beat.beats:
            grid = [f"{len(self.beat.beats)} beats", f"{self.beat.tempo:.0f} BPM",
                    f"{len(self.beat.sections)} sections"]

            if self.beat.tatums:
                grid.append(f"{len(self.beat.tatums)} tatums")

            rows.append(("Analysis", ", ".join(grid)
                         + (", heard live" if self.beat.live
                            else ", from the file" if self.beat.own else "")))

        if self.beat.segs:
            have = [n for n, v in (("pitch", self.beat.pitch),
                                   ("timbre", self.beat.timbre)) if v]

            rows.append(("Spectral",
                         f"{len(self.beat.segs)} segments @ "
                         f"{self.beat.grain() * 1000:.0f}ms, "
                         + (" + ".join(have) if have else "loudness only")))

        held = self.hand_key(tid)

        if held in self.offsets:
            rows.append(("Track offset", f"{off_s(self.offsets[held])} by hand"
                         + ("" if "@" in held else ", from before syncs had their own")))

        hold = self.clock.resume_hold

        if hold:
            rows.append((
                "Resume hold",
                f"{hold:+.3f}s carried"
                + (f"  (measured, up to {self.clock.unpause_delay:.2f}s)"
                   if self.clock.unpause_delay > 0 else
                   f"  (measured, plus {self.clock.unpause_delay:+.2f}s stated)")
                + (f", {hold - self.track_offset():+.3f}s"
                   f" behind the player with the offset"
                   if self.track_offset() else "")))

        if self.est:
            why = _measured_said(self, held)

            rows.append(("Measured",
                         f"{off_s(self.est['delta'])} from "
                         f"{self.est['n']} entries" + (f"  ({why})" if why else "")))
        elif self.beat.segs and self.raw:
            rows.append(("Measured", "not enough clean vocal entries"))

        own = self.own_est()

        if own:
            rows.append(("Heard", f"{off_s(own['delta'])} from the song's audio, "
                                  f"{own['n']} entries  ({_heard_said(self, own, held)})"))

        remote = getattr(type(self.clock.io), "remote_name", None)

        if self.device and not (remote is not None and self.clock.io.remote_name()):
            # (another device's sound does not come out of this one's output)
            rows.append(("Output", f"{self.device_name}  "
                                   f"({off_s(self.offset)} global"
                                   + (f", {self.player}" if self.player else "")
                                   + ")"))

        rows.append(("Player", self.player_said()))
        rows.append(("Sound quality", self.quality_said(full=True)))
        rows += [(k, v) for k, v in (("Audio", self.web_audio()), ("Music video", self.web_video())) if v]
        if tid and not re.fullmatch(r"[0-9a-f]{22}", tid):
            rows.append(("Track id", f"https://open.spotify.com/track/{tid}"))   # a link; right-click copies the id

        return [(k, v) for k, v in rows
                if str(v).strip() and str(v).strip() not in ("—", "none")]

    def quality_said(self, full: bool = False, sep: str = " · ") -> str:
        """The playing song's sound quality; "" from another player, which does not say it."""
        lp = getattr(self, "local_player", None)

        if lp is None or not self._io_says("mine") or self._io_says("on_air") or self._io_says("remote_name"):
            return ""

        return SQ.said(lp.quality(), sep, full)

    def web_audio(self) -> str:
        """The page of the upload Mild Lyrics' player is streaming this song from, or ""."""
        if not getattr(self.clock.io, "mine", lambda: False)():
            return ""

        m = self.clock.meta or {}
        yt = str(m.get("yt") or "")

        if yt.startswith("http"):
            return yt                                   # a Bandcamp or SoundCloud page, as picked

        if not yt:
            return ""

        return (f"https://www.youtube.com/watch?v={yt}" if m.get("upload")      # an upload picked by hand
                else f"https://music.youtube.com/watch?v={yt}")                 # the release YouTube Music carries

    def web_video(self) -> str:
        """The song's music video on YouTube: the one playing behind it, else the one picked for it."""
        vid = self._mv_got[0] if getattr(self, "_mv_got", None) else ""

        if not vid:
            m = self.clock.meta or {}
            got = self.mv_finder.known.get(MV.song_key(m.get("title", ""), m.get("artist", ""))) or {}
            vid = got.get("vid", "") if got.get("v") == MV.PICK_V else ""

        return f"https://www.youtube.com/watch?v={vid}" if vid else ""

    def player_said(self) -> str:
        """Who the clock is read from -- and, when that is not Spotify's
        debug port, what the port said, which is the only way to tell a port
        that is shut from one that answers and cannot be read."""
        io = self.clock.io
        who = str(getattr(io, "name", "") or "")
        remote = getattr(type(io), "remote_name", None)

        if remote is not None and io.remote_name():
            return io.remote_name()     # another device plays (Mild Connect): nothing here is read

        if who == "Spotify":
            return "Spotify (debug port)"

        mine = getattr(io, "mine", None)

        if callable(mine) and mine():
            return who                  # Mild Lyrics' own player: Spotify's port has no part in it

        if getattr(io, "on_backup", False):
            why = getattr(io, "primary_err", "")
        else:
            why = "" if self.has_port() else self.port_said

        return f"{who} — Spotify's debug port: {why}" if why else who

    def _paint_info(self, p, W: int, H: int) -> None:
        rows = self.info_rows()
        self.info_rects = []
        f = self.ui_font(max(11, W * 0.0098))
        fb = self.ui_font(max(11, W * 0.0098), QFont.Weight.Black)
        fm, fmb = QFontMetricsF(f), QFontMetricsF(fb)
        rowh = fm.height() * 1.75
        keyw = max(fmb.horizontalAdvance(k) for k, _ in rows) + 26
        valw = min(W * 0.5, max(fm.horizontalAdvance(v) for _, v in rows) + 26)
        box = QRectF(0, 0, keyw + valw + 52, len(rows) * rowh + 84)

        box.moveCenter(QPointF(W / 2, H / 2))
        p.fillRect(self.rect(), QColor(6, 6, 9, 180))
        p.setPen(QColor(234, 234, 234, 40))
        p.setBrush(QColor(20, 20, 25, 243))
        p.drawRoundedRect(box, 18, 18)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setFont(self.ui_font(max(12, W * 0.0122), QFont.Weight.Black))
        p.setPen(TEXT)
        p.drawText(QRectF(box.x(), box.y() + 18, box.width(), 28),
                   int(Qt.AlignmentFlag.AlignCenter), "This song")
        for i, (k, v) in enumerate(rows):
            ry = box.y() + 62 + i * rowh

            self.info_rects.append(
                (QRectF(box.x() + 12, ry, box.width() - 24, rowh), k, v))
            p.setFont(fb)
            p.setPen(QColor(234, 234, 234, 200))
            p.drawText(QRectF(box.x() + 26, ry, keyw, rowh),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), k)
            p.setFont(f)
            p.setPen(QColor(234, 234, 234, 150))
            p.drawText(QRectF(box.x() + 26 + keyw, ry, valw, rowh),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                       fm.elidedText(v, Qt.TextElideMode.ElideRight, valw - 8))

    def copy_info_row(self, pos) -> bool:
        """Copy the value of the clicked info row; False if none. The panel
        stays open."""
        for rect, key, value in getattr(self, "info_rects", []):
            if not rect.contains(pos):
                continue

            text = str(value).strip()

            if not text:
                return False

            QApplication.clipboard().setText(text)
            self.toast(f"copied {key.lower()}")
            self.update()
            return True

        return False

    def save_picture(self, pm, name: str) -> None:
        """A picture to the save folder and the clipboard, as share_card's is."""
        where, asked = save_dir(self.args.save_dir)
        path = where / f"{safe_name(name, 110)}.png"

        try:
            wrote = pm.save(str(path))

            QApplication.clipboard().setPixmap(pm)
            self.toast(f"copied · {path.name if asked else path}" if wrote else f"copied · could not write {path}")
        except Exception as exc:                            # noqa: BLE001
            self.toast(f"could not save it: {exc}")

    def share_card(self) -> None:
        """The line you are on, the cover, and who made it -- as one image."""
        if self.spicy_kept("shared as pictures"):
            return

        live = SL.active_indices(self.lines, self.position() - self.track_offset())
        lead, backing = [], []

        for i in live:
            ln = self.lines[i]

            if ln.get("dots") or not ln["text"].strip():
                continue

            (backing if ln["background"] else lead).append(ln["text"].strip())

        if not lead and not backing:
            self.toast("no line to share right now")
            return

        Wc, Hc = 1200, 630
        pm = QPixmap(Wc, Hc)
        p = QPainter(pm)

        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.fillRect(0, 0, Wc, Hc, QColor(11, 11, 14))
        for i, c in enumerate(self.palette[:3]):
            g = QRadialGradient(Wc * (0.2 + 0.35 * i), Hc * (0.8 - 0.3 * i), Wc * 0.7)

            g.setColorAt(0.0, QColor(c.red(), c.green(), c.blue(), 130))
            g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
            p.fillRect(0, 0, Wc, Hc, QBrush(g))

        art = 250

        if self.art_full:
            path = QPainterPath()

            path.addRoundedRect(QRectF(70, (Hc - art) / 2, art, art), 12, 12)
            p.save()
            p.setClipPath(path)
            p.drawPixmap(QRectF(70, (Hc - art) / 2, art, art), self.art_full,
                         QRectF(self.art_full.rect()))
            p.restore()

        tx, tw = 70 + art + 60, Wc - (70 + art + 60) - 70
        fl = self._weigh(QFont(self.family, 34), QFont.Weight.Black)
        fb = self._weigh(QFont(self.family, 21), QFont.Weight.DemiBold)
        fml, fmb = QFontMetricsF(fl), QFontMetricsF(fb)
        blocks = [(fl, fml, wrap_rows(fml, t, tw, 4), TEXT, 0.0) for t in lead]

        blocks += [(fb, fmb, wrap_rows(fmb, f"({t})", tw - 24, 3),
                    QColor(234, 234, 234, 175), 24.0) for t in backing]

        gap = fml.height() * 0.22 if lead and backing else 0.0
        total = sum(len(r) * m.height() * 1.16 for _, m, r, _, _ in blocks) + gap
        y = (Hc - total) / 2

        for font, m, rows, col, dx in blocks:
            if dx and gap:
                y += gap

                gap = 0.0

            p.setFont(font)
            p.setPen(col)
            for r in rows:
                p.drawText(QRectF(tx + dx, y, tw - dx, m.height() * 1.16),
                           int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), r)
                y += m.height() * 1.16

        fs = self._weigh(QFont(self.ui_family, 15), QFont.Weight.Medium)

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 165))

        m = self.clock.meta

        p.drawText(QRectF(tx, y + 14, tw, 30), int(Qt.AlignmentFlag.AlignLeft),
                   " — ".join(x for x in (m.get("title", ""), self.artist()) if x))
        p.end()

        name = safe_name(f"{self.artist()} - {m.get('title', '')}".strip(" -"), 110)
        where, asked = save_dir(self.args.save_dir)
        path = where / f"{name or 'lyric'} card.png"

        try:
            wrote = pm.save(str(path))

            QApplication.clipboard().setPixmap(pm)
            if not wrote:
                self.toast(f"card copied · could not write {path}")
            else:
                self.toast(f"card copied · {path.name if asked else path}")
        except Exception as exc:
            self.toast(f"card failed: {exc}")
