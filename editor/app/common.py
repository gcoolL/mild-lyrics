"""Paces, icons, the background worker, and the scroll areas pages sit in."""

from __future__ import annotations

import traceback

from PyQt6.QtCore import pyqtSignal, QObject, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QApplication, QFrame, QMessageBox, QScrollArea

from ..widgets import theme as T

PUSH_MS = 180
CHROME_HZ = 30.0

AUDIO = "Audio (*.wav *.flac *.mp3 *.m4a *.ogg *.opus *.aac *.webm);;All files (*)"


def _transport_icon(playing: bool, color: QColor, h: int, dpr: float) -> QIcon:
    """Pause bars or play triangle drawn h px tall: the glyphs came from a
    fallback font with bars of unequal width."""
    pm = QPixmap(round(h * dpr), round(h * dpr))

    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)

    p = QPainter(pm)

    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    if playing:
        w, r = h * 0.3, h * 0.08

        p.drawRoundedRect(QRectF(h * 0.12, 0, w, h), r, r)
        p.drawRoundedRect(QRectF(h * 0.88 - w, 0, w, h), r, r)
    else:
        path = QPainterPath()

        path.moveTo(h * 0.14, 0)
        path.lineTo(h * 0.96, h / 2)
        path.lineTo(h * 0.14, h)
        path.closeSubpath()
        p.drawPath(path)

    p.end()
    return QIcon(pm)


def _fmt(t: float | None) -> str:
    if t is None:
        return "—"

    # Whole milliseconds first: 59.9996 is 1:00.000, not 0:59.000.
    ms = int(round(t * 1000))

    return f"{ms // 60000}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


class Work(QObject):
    """One background errand, on a thread of its own.

    Everything slow here is either the network or the timing model, and both
    would freeze a window whose whole job is following audio in real time.
    """

    done = pyqtSignal(object, str)
    said = pyqtSignal(str)

    def __init__(self, fn) -> None:
        super().__init__()

        self.fn = fn

    def run(self) -> None:
        try:
            got = self.fn(self.said.emit)
        except Exception as exc:                        # noqa: BLE001
            traceback.print_exc()
            self.done.emit(None, f"{type(exc).__name__}: {exc}")
            return

        self.done.emit(got, "")


def _settle_heap() -> None:
    """gc.freeze what is held now, after a collection: the frozen are left
    out of every later pass, and freed by their counts as before; a cycle
    among them waits for the next settle, which unfreezes first."""
    import gc

    gc.unfreeze()
    gc.collect()
    gc.freeze()


def _send_push(ed, lines: int, text: str, tid: str, name: str) -> None:
    """Editor._push's last step, for a render made here or on its thread."""
    if not lines:
        if not ed._said_untimed:
            ed._said_untimed = True

            ed.say("nothing timed yet — the player keeps its own lyrics "
                   "until something is")

        return

    ed._said_untimed = False
    sent = ed.link.push(text, tid, name)

    _flog("push", sent=sent, lines=lines, tid=tid)


def _confirm(parent, row: dict) -> bool:
    """Ask before clearing one of the caches that is not merely derived.

    Only these get a question. Everything else on that dialogue comes back by
    itself and asking about it would train people to click through the one
    that matters.
    """
    return QMessageBox.question(
        parent, "Clear " + row["label"].lower() + "?",
        f"{row['label']} — {row['human']}\n\n{row['note']}\n\n"
        "This one is not just re-fetched. Clear it?") == \
        QMessageBox.StandardButton.Yes


def _scroller(widget) -> QScrollArea:
    """A widget that keeps its natural width and scrolls when there is less.

    A layout's minimum width is a hard floor under the window in Qt; putting
    a bar inside one of these takes the floor away without squashing the bar.
    """
    area = QScrollArea()

    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    area.setStyleSheet(f"QScrollArea {{ background: {T.INK_0}; }}")
    return area


def _rows_scroller(widget) -> QScrollArea:
    """Rows that scroll up and down when there are more than the screen holds.

    The other way round from `_scroller`: a window whose rows come from the
    song or the disk has no height of its own, and a layout's minimum height
    is a floor Qt will put below the bottom of the screen, buttons and all.
    """
    area = QScrollArea()

    area.setWidget(widget)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return area


def _spotify_said(res: dict, name: str) -> tuple[str, bool]:
    """spotify_match's answer in a sentence, and whether its shift is worth
    offering (not when the two do not look like one recording)."""

    def mmss(s: float) -> str:
        return f"{int(s // 60)}:{s % 60:04.1f}"

    tr = res.get("track") or {}
    song = f"“{tr['name']}”" if tr.get("name") else "copy"

    if tr.get("name") and tr.get("artist"):
        song += f" by {tr['artist']}"

    d, why = float(res["delta"]), res.get("why")
    n, ok = int(res.get("stretches") or 0), int(res.get("agree") or 0)

    if why == "sure":
        text = (f"Spotify's {song} sits {d:+.3f}s from {name}: {ok} of {n} "
                f"stretches agree, within {res.get('spread_ms') or 0:.0f} ms. Sure.")
    elif why == "edit":
        a, b = res.get("fits") or (0.0, 0.0)
        text = (f"Spotify's {song} fits {d:+.3f}s from {name} only from "
                f"{mmss(a)} to {mmss(b)} ({ok} of {n} stretches): the two look "
                f"like different edits, so no one shift fits it all.")
    elif why == "speed":
        ms = float(res.get("drift_ms_min") or 0.0)
        w = res.get("warp")
        rate = (f"{abs(ms):.0f} ms a minute" if abs(ms) < 600
                else f"{abs(ms) / 600:.1f}%")
        text = (f"Spotify's {song} runs {'slower' if ms > 0 else 'faster'} than "
                f"{name}, by about {rate}")

        if w:
            text += (f" (×{float(w['scale']):.5f}). Warped to that and shifted "
                     f"{float(w['at']):+.3f}s, {w['agree']} of {w['stretches']} "
                     f"stretches agree, within {w.get('spread_ms') or 0:.0f} ms. Sure.")
        else:
            text += f": {d:+.3f}s fits only part of the song."
    else:
        text = (f"Spotify's {song} doesn't line up with {name}. Is Spotify "
                f"on this same song?")

    a, b = res.get("local_len"), res.get("spotify_len")

    if a and b and abs(a - b) >= 0.5:
        text += f" (Lengths: {mmss(a)} here, {mmss(b)} on Spotify.)"

    return text, why != "unlike"


def _offset_lines(doc, rows) -> list[dict]:
    """The player's line dicts (start, end, text, syls) for anchors_of / sung_spans."""
    pick = {r if isinstance(r, int) else r[0] for r in rows} if rows else None
    out = []

    for i, ln in enumerate(doc.lines):
        if pick is not None and i not in pick:
            continue

        for g in ln.groups():
            a, b = g.span()

            if a is not None:
                out.append({"start": a, "end": b, "text": g.text(),
                            "syls": [(x.start, x.end) for x in g.syls if x.timed]})

    return sorted(out, key=lambda d: d["start"])


def _fit_screen(dlg, width: int, height: int) -> None:
    """Size a window as asked, but no bigger than the screen it opens on."""
    # not shown yet, the dialog only knows its parent's screen
    scr = (dlg.parentWidget() or dlg).screen() or QApplication.primaryScreen()

    if scr is None:
        dlg.resize(width, height)
        return

    room = scr.availableGeometry()

    # leave the window manager its title bar and a little air
    dlg.resize(min(width, room.width() - 40), min(height, room.height() - 80))


def _freed(dlg):
    """`dlg`, let go of once it has closed: a child of the window is otherwise
    kept, rows and all, until the editor quits. Its boxes can still be read
    right after exec(); an answer that comes later must look before it writes."""
    dlg.finished.connect(dlg.deleteLater)
    return dlg


def _flog(event: str, **kw) -> None:
    """A row in follow.log, which the player writes to as well."""
    try:
        from viewer.event_log import follow_log

        follow_log("editor", event, **kw)
    except Exception:                                   # noqa: BLE001
        pass
