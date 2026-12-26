"""A line's words put right in the window."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPen
from PyQt6.QtWidgets import QApplication

import lyric_sources as LS
import plugins as PL
from drawing import gpu_canvas as GC
from online import discord_presence as DP
from renderers import TEXT
from ..defaults import PEOPLE_KEYS
from ..menu_tables import PLUGIN_TEXT
from ..tuning import mono


class QuickEdit:
    """A line's words put right in the window."""

    def open_editor(self, mode: str = "romaji", idx: int | None = None) -> None:
        """Correct a line's romanisation. Defaults to whichever line is sounding,
        since that is the one you noticed was wrong; `idx` names another, for a
        caller that already knows which line was pointed at."""
        self.edit_mode = mode

        if (mode in ("token", "font") or mode in PEOPLE_KEYS
                or mode in DP.TEXT_KEYS or mode in PLUGIN_TEXT):
            if mode in PLUGIN_TEXT:
                self.edit_text = str(PL.value(mode) or "")
                self.edit_for = PLUGIN_TEXT[mode]
            elif mode in DP.TEXT_KEYS:
                self.edit_text = str(getattr(self, mode) or "")
                self.edit_for = DP.HINTS[mode]
            elif mode == "font":
                self.edit_text = self.font_name
                self.edit_for = f"currently drawing with {self.family.replace(GC.ALIAS, '')}"
            elif mode in PEOPLE_KEYS:
                self.edit_text = ", ".join(LS.name_list(getattr(self, mode)))
                self.edit_ids = []
                who = str((self.this_sync_by() or {}).get("name") or "").strip()
                self.edit_for = (f"{PEOPLE_KEYS[mode]} — this one is timed "
                                 f"by {who}" if who else PEOPLE_KEYS[mode])
            else:
                self.edit_text = self.genius_token
                self.edit_for = "Genius API token"

            self.edit_pristine, self.editing = True, True

            self.said_clipped(self.edit_field)
            return

        if idx is not None:
            ln = self.lines[idx] if 0 <= idx < len(self.lines) else None

            if ln is not None and (ln.get("dots") or not ln["text"].strip()):
                ln = None
        else:
            live = self.sounding(self.position() - self.track_offset())
            ln = next((self.lines[i] for i in live
                       if not self.lines[i].get("dots")
                       and self.lines[i]["text"].strip()), None)

        if ln is None:
            self.toast("no line to correct")
            return

        if not self.clock.tid:
            self.toast("no track")
            return

        self.edit_for = ln["text"].strip()
        self.edit_text = "".join(
            t + ("" if p else " ") for _, _, t, p in (ln["pieces_roman"] or [])
        ).strip() or ln.get("text_roman", "")
        self.edit_pristine, self.editing = True, True

        self.said_clipped(self.edit_field)

        self.show_menu = self.show_help = self.show_info = self.show_search = False

    def paste_into_edit(self) -> None:
        """Clipboard into the field. A token is ~60 characters, so typing one is
        not realistic and backspacing the prefilled one to replace it is worse:
        an untouched field is replaced, an edited one is appended to."""
        text = (QApplication.clipboard().text() or "").strip().replace("\n", " ")

        if not text:
            self.toast("clipboard is empty")
            return

        if self.edit_pristine:
            self.edit_text = text
        else:
            self.edit_field.replace(text)

        self.said_clipped(self.edit_field)

        self.edit_pristine = False

    @staticmethod
    def _editor_for(key: str, kind: str) -> str:
        """Which text editor a menu row opens."""
        if key in PEOPLE_KEYS or key in DP.TEXT_KEYS or key in PLUGIN_TEXT:
            return key

        return "token" if kind == "secret" else "font"

    def commit_edit(self) -> None:
        if self.edit_mode in PLUGIN_TEXT:
            self.menu_set(self.edit_mode, self.edit_text.strip())

            self.editing = False

            return

        if self.edit_mode in DP.TEXT_KEYS:
            self.menu_set(self.edit_mode, self.edit_text.strip())

            self.editing = False

            self.discord_tick()
            return

        if self.edit_mode == "font":
            self.font_name = self.edit_text.strip()

            found = self.resolve_font(online=True)
            self.editing = False

            self.layout_cache.clear()
            self.drop_pixmaps()
            self._marq.clear()
            if self.font_name and not found:        # on_font_ready says how it went
                self.toast(f"looking for {self.font_name}…")
            else:
                self.toast(f"font: {self.family.replace(GC.ALIAS, '')}")

            return

        if self.edit_mode in PEOPLE_KEYS:
            self.set_people(self.edit_mode, self.edit_text, knew=self.edit_ids)

            self.edit_ids = []
            self.editing = False

            return

        if self.edit_mode == "token":
            self.genius_token = self.edit_text.strip()
            self.editing = False

            self.genius_tried.clear()
            self.toast("token saved" if self.genius_token else "token cleared")
            self.maybe_auto_genius()
            return

        tid = self.clock.tid or ""
        text = self.edit_text.strip()
        fixes = self.romaji_fix.setdefault(tid, {})

        if text:
            fixes[self.edit_for] = text

            self.toast("romaji saved for this line")
        else:
            fixes.pop(self.edit_for, None)
            self.toast("correction removed")

        if not fixes:
            self.romaji_fix.pop(tid, None)

        self.editing = False

        self.rebuild_lines()

    def _paint_field(self, p, fld, rect: QRectF, fm, hint: str = "") -> None:
        """Draw a hand-made text box (text, selection, caret, scrolled to the
        caret) and record where it landed for clicks."""
        pad = 2.0
        wide = max(20.0, rect.width() - pad * 2)
        before = fm.horizontalAdvance(fld.text[:fld.caret])
        shift = max(0.0, before - (wide - 12))
        x0 = rect.x() + pad - shift

        fld.laid_out(x0, fm, rect)

        align = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        p.save()
        p.setClipRect(rect)
        if fld.text:
            lo, hi = fld.span()

            if hi > lo:
                p.save()
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(120, 170, 255, 70))
                p.drawRect(QRectF(x0 + fm.horizontalAdvance(fld.text[:lo]),
                                  rect.y() + 2,
                                  fm.horizontalAdvance(fld.text[lo:hi]),
                                  rect.height() - 4))
                p.restore()

            p.drawText(QRectF(x0, rect.y(), fm.horizontalAdvance(fld.text) + 8,
                              rect.height()), align, fld.text)
        elif hint:
            p.save()
            p.setPen(QColor(234, 234, 234, 110))
            p.drawText(QRectF(x0, rect.y(), wide, rect.height()), align, hint)
            p.restore()

        if int(mono() * 2) % 2:
            p.setPen(QPen(p.pen().color(), 1.6))
            p.drawLine(QPointF(x0 + before, rect.y() + 3),
                       QPointF(x0 + before, rect.bottom() - 3))

        p.restore()

    def _paint_editor(self, p, W: int, H: int) -> None:
        fb = self.ui_font(max(12, W * 0.0118), QFont.Weight.Black)
        f = self.ui_font(max(11, W * 0.0104))
        fs = self.ui_font(max(9, W * 0.0080))
        fmb, fm, fms = QFontMetricsF(fb), QFontMetricsF(f), QFontMetricsF(fs)
        rowh = max(20.0, fms.height() * 1.35)
        boxh = (16 + rowh + 6 + fm.height() * 1.3 + 18
                + fmb.height() * 1.5 + 22 + rowh + 18)
        box = QRectF(0, 0, min(W * 0.8, 860.0), boxh)

        box.moveCenter(QPointF(W / 2, H / 2))
        p.fillRect(self.rect(), QColor(6, 6, 9, 190))
        p.setPen(QColor(234, 234, 234, 40))
        p.setBrush(QColor(20, 20, 25, 244))
        p.drawRoundedRect(box, 18, 18)
        p.setBrush(Qt.BrushStyle.NoBrush)

        x, w = box.x() + 26, box.width() - 52
        y = box.y() + 16

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 120))

        hint = {"token": "paste your Genius API token",
                "font": "type a font name, or leave empty for the default",
                "people_skip": "names, separated by commas — their syncs are "
                               "never used. A name TYPED here means whoever "
                               "is called that today",
                "people_pick": "names, separated by commas — their syncs win "
                               "a tie. A name TYPED here means whoever is "
                               "called that today",
                **PLUGIN_TEXT}.get(
                    self.edit_mode, "Discord status" if self.edit_mode
                    in DP.TEXT_KEYS else "correct the reading for this line")

        p.drawText(QRectF(x, y, w, rowh), int(Qt.AlignmentFlag.AlignLeft),
                   fms.elidedText(hint, Qt.TextElideMode.ElideRight, w))
        y += rowh + 6
        p.setFont(f)
        p.setPen(QColor(234, 234, 234, 190))
        p.drawText(QRectF(x, y, w, fm.height() * 1.3),
                   int(Qt.AlignmentFlag.AlignLeft),
                   fm.elidedText(self.edit_for, Qt.TextElideMode.ElideRight, w))
        y += fm.height() * 1.3 + 18

        p.setFont(fb)

        btnh = fmb.height() * 1.35
        said = self.judge_label() if self.edit_mode in PEOPLE_KEYS else ""
        judgew = min(w * 0.42, fms.horizontalAdvance(said) + 26) if said else 0.0
        pastew = 92.0
        fieldw = w - 108 - (judgew + 10 if judgew else 0)
        fieldh = fmb.height() * 1.4

        p.setPen(TEXT)
        self._paint_field(p, self.edit_field, QRectF(x, y, fieldw, fieldh), fmb)
        p.setPen(QColor(234, 234, 234, 55))
        p.drawLine(QPointF(x, y + fieldh + 4), QPointF(x + fieldw, y + fieldh + 4))

        def button(left: float, width: float, label: str) -> QRectF:
            r = QRectF(left, y - 4, width, btnh)
            warm = r.contains(self.mouse_pos)

            p.setPen(QColor(234, 234, 234, 90 if warm else 55))
            p.setBrush(QColor(234, 234, 234, 34 if warm else 18))
            p.drawRoundedRect(r, 8, 8)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setFont(fs)
            p.setPen(QColor(234, 234, 234, 235 if warm else 175))
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter),
                       fms.elidedText(label, Qt.TextElideMode.ElideRight,
                                      width - 12))
            return r

        right = box.right() - 26
        self.paste_rect = button(right - pastew, pastew, "Paste")
        self.judge_rect = (button(right - pastew - 10 - judgew, judgew, said)
                           if judgew else None)

        p.setFont(fs)
        p.setPen(QColor(234, 234, 234, 115))

        tail = {"token": "blanked afterwards",
                "font": "empty uses the built-in stack",
                "people_skip": "empty refuses nobody",
                "people_pick": "empty prefers nobody", **DP.TAILS}.get(
                    self.edit_mode, "empty reverts to automatic")
        keys = ("Ctrl+A select all   Ctrl+V paste"
                + ("   Ctrl+K this sync's maker" if said else "")
                + f"   Enter save   {tail}   Esc cancel")

        p.drawText(QRectF(x, box.bottom() - rowh - 16, w, rowh),
                   int(Qt.AlignmentFlag.AlignLeft), keys)
