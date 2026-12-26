"""Up next: a small card naming the next song, shown in the lyrics view when the playing song has
`upnext_at` seconds left, for `upnext_for` seconds. Notes: docs/notes/mild-lyrics/popups/upnext_pop.md."""

from __future__ import annotations

import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainterPath

DEFAULTS = {"upnext": True, "upnext_at": 15.0, "upnext_for": 8.0, "upnext_size": "medium"}
SIZES = {"small": 0.8, "medium": 1.0, "large": 1.25}
AT = (5.0, 120.0, 5.0, "{:.0f}s left")
FOR = (2.0, 30.0, 1.0, "{:.0f}s")
MENU_ROWS = [
    ("Up next pop-up", "upnext", "bool", None),
    ("Up next: shows with", "upnext_at", "num", AT),
    ("Up next: stays for", "upnext_for", "num", FOR),
    ("Up next size", "upnext_size", "choice", list(SIZES)),
]
KEYS = tuple(DEFAULTS)
FADE = 0.35         # seconds in and out
REARM = 5.0         # seconds back past `upnext_at` (a seek) that let it show again for the song


def clean(values: dict) -> dict:
    """The saved values, clamped; defaults for anything missing or broken."""
    out = {"upnext": bool(values.get("upnext", DEFAULTS["upnext"]))}
    size = values.get("upnext_size")
    out["upnext_size"] = size if size in SIZES else DEFAULTS["upnext_size"]

    for k, (lo, hi, _st, _f) in (("upnext_at", AT), ("upnext_for", FOR)):
        try:
            out[k] = max(lo, min(hi, float(values.get(k, DEFAULTS[k]))))
        except (TypeError, ValueError):
            out[k] = DEFAULTS[k]

    return out


def next_song(v) -> dict | None:
    """The next song as a row ({name, sub, art}), or None when it is not known."""
    lp = getattr(v, "local_player", None)
    there = getattr(getattr(v, "connect", None), "WHO", None)       # another device plays: its queue

    if lp is not None and lp.active and lp.current is not None and getattr(v, "queue_of", "") != (there or "-"):
        if lp.repeat == "one" or getattr(lp, "stop_after", False):
            return None

        q = lp.queue
        t = q[lp.idx + 1] if lp.idx + 1 < len(q) else (q[0] if q and lp.repeat == "all" else None)

        return None if t is None else {"name": t.get("title", ""), "sub": t.get("artist", ""),
                                       "art": t.get("art", "")}

    rows = v.queue_items or []

    if not rows:
        return None

    cur, tid = v.queue_cur or {}, str(v.clock.tid or "")
    uri = str(cur.get("uri") or "")

    if uri.startswith("spotify:track:") and uri != f"spotify:track:{tid}":
        return None                     # Spotify's queue as it was for the last song

    first = rows[0]

    if str(first.get("uri") or "") == f"spotify:track:{tid}":
        first = rows[1] if len(rows) > 1 else None

    return first


class UpNext:
    """When the card shows (step, once a frame) and how it looks (paint)."""

    def __init__(self, view) -> None:
        self.v = view
        self.item: dict | None = None
        self.since: float | None = None     # when the card went up
        self.done_for = None                # the song it showed for
        self.asked = None                   # the song a fresh Spotify queue was asked for
        self.rect: QRectF | None = None

    def showing(self) -> bool:
        return self.since is not None

    def hide(self) -> None:
        self.since, self.rect = None, None

    def step(self, now: float | None = None) -> None:
        v = self.v
        now = time.monotonic() if now is None else now
        clock = v.clock
        tid = clock.tid
        length = float((clock.meta or {}).get("length") or 0.0)

        if not v.upnext or not tid or length <= 0 or clock.status != "Playing" \
                or v.editor_position() is not None:
            self.hide()
            return

        left = length - clock.position()
        at, stay = float(v.upnext_at), float(v.upnext_for)

        if self.since is not None:
            if tid != self.done_for or now - self.since >= stay or left > at + REARM:
                self.hide()

            return

        if self.done_for == tid and left > at + REARM:
            self.done_for = None            # sought back: it may show again

        if self.done_for == tid:
            return

        if left <= at + 3.0 and self.asked != tid and not getattr(v, "queue_of", ""):
            self.asked = tid                # Spotify's queue fresh for the pick

            try:
                v.fetcher.request_queue()
            except Exception:                               # noqa: BLE001
                pass

        if 1.0 < left <= at and length > at + REARM:
            item = next_song(v)

            if item and (item.get("name") or item.get("title")):
                self.item, self.since, self.done_for = item, now, tid

    def paint(self, p, W: int, H: int) -> None:
        if self.since is None or self.item is None:
            return

        v = self.v
        t = time.monotonic() - self.since
        a = max(0.0, min(1.0, t / FADE, (float(v.upnext_for) - t) / FADE))

        if a <= 0.0:
            return

        lo, hi = v.dr_free(W)
        u = max(0.8, min(1.4, H / 1080.0)) * SIZES.get(v.upnext_size, 1.0)  # pixels at 1080 high
        h = round(74.0 * u)
        w = min(hi - lo - 24.0, round(360.0 * u))

        if w < 160:
            return

        lift = (H * 0.122 + max(14.0, H * 0.033) + 12
                if v.np_layout == "bar" and not v.overlay() else 0.0)
        y = H - h - max(24.0, H * 0.05) - lift

        for top in (v._pill_top, v._np_floor):
            if top is not None:
                y = min(y, top - h - 10)

        if v.toast_until > time.monotonic():         # the toast's row stays clear
            y -= QFontMetricsF(v.ui_font(max(11, W * 0.011))).height() + 26

        y = round(y + (1.0 - a) * 10.0)              # whole pixels: text at a fraction shivers on GL
        box = QRectF(round(hi - w - 18.0), y, round(w), round(h))
        self.rect = box
        rad = h * 0.22

        p.save()
        p.setPen(QColor(234, 234, 234, int(30 * a)))
        p.setBrush(QColor(24, 24, 29, int(140 * a)))
        p.drawRoundedRect(box, rad, rad)

        pad = round(10.0 * u)
        side = h - 2 * pad
        art = QRectF(box.x() + pad, box.y() + pad, side, side)

        self._cover(p, art, a)

        tx = art.right() + round(12.0 * u)
        tw = box.right() - pad - tx
        rows = (("UP NEXT", self._font(12.0 * u, QFont.Weight.Bold), 150),
                (self.item.get("name") or self.item.get("title") or "",
                 self._font(19.5 * u, QFont.Weight.Bold), 235),
                (v.homep().who(self.item) if self.item.get("artists") else
                 str(self.item.get("sub") or self.item.get("artist") or ""),
                 self._font(15.5 * u, QFont.Weight.Medium), 160))
        fms = [QFontMetricsF(f) for _s, f, _a in rows]
        total = sum(fm.height() for fm in fms)
        ty = box.y() + (h - total) / 2

        for (text, f, alpha), fm in zip(rows, fms):
            p.setFont(f)
            p.setPen(QColor(234, 234, 234, int(alpha * a)))

            r = QRectF(tx, round(ty), tw, fm.height())

            p.drawText(r, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       fm.elidedText(text, Qt.TextElideMode.ElideRight, tw))
            ty += fm.height()

        p.restore()

    def _font(self, px: float, weight) -> QFont:
        """The UI font at `px` pixels (ui_font takes points), so text keeps to the card's size."""
        f = self.v.ui_font(px, weight)

        f.setPixelSize(max(8, round(px)))
        return f

    def _cover(self, p, r: QRectF, a: float) -> None:
        url = str(self.item.get("art") or "")
        pm = self.v.thumb(url, r.width() * self.v.devicePixelRatioF()) if url else None
        path = QPainterPath()

        path.addRoundedRect(r, r.width() * 0.12, r.width() * 0.12)
        p.save()
        p.setClipPath(path)
        p.setOpacity(a)
        if pm is not None and not pm.isNull():
            sw, sh = pm.width(), pm.height()
            k = min(sw, sh)

            p.drawPixmap(r, pm, QRectF((sw - k) / 2, (sh - k) / 2, k, k))
        else:
            p.fillRect(r, QColor(255, 255, 255, 30))

        p.restore()
