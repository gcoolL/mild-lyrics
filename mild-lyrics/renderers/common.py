"""What every renderer draws with: exact-position pictures, kept widths, the page's ink,
the sung gradient, and Qt's GL text traps."""

from __future__ import annotations

import math
import os
import sys

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QGradient, QImage, QLinearGradient, QPaintEngine,
    QPainter, QPen, QPixmap, QTransform,
)

from drawing import frame_clock as FCK
from words import language as LANG

mono = FCK.mono         # the window's clock, taken from frame_clock: importing the window loads a second copy of it

NUDGE = 1.0 + 1e-7      # blit's scale: too little to see, enough for Qt not to snap the picture to a pixel

_WIN = sys.platform == "win32"
_SMOOTH = QPainter.RenderHint.SmoothPixmapTransform
_SHIFTS = frozenset((QTransform.TransformationType.TxNone,
                     QTransform.TransformationType.TxTranslate))
_NUDGE_T = QTransform(1.0, 0.0, 0.0, NUDGE, 0.0, 0.0)
_TX_SCALE = QTransform.TransformationType.TxScale


def blit(p: QPainter, target, pm, src=None) -> None:
    """drawPixmap at the exact fractional position asked for, not snapped to a
    whole pixel (every renderer picture goes through here)."""
    # Set and put back by hand rather than save/restore: ~200 calls a frame,
    # and the whole-state copy was most of their Python cost.
    smooth = p.testRenderHint(_SMOOTH)

    if not smooth:
        p.setRenderHint(_SMOOTH)

    t = p.transform()
    # Not t.type() in _SHIFTS: the same test (isScaling is type >= TxScale)
    # without building an enum, ~3us a call on a few hundred calls a frame.
    shift = not t.isScaling()

    if shift:
        p.setTransform(_NUDGE_T * t)

    if src is None:
        p.drawPixmap(target, pm)
    else:
        p.drawPixmap(target, pm, src)

    if shift:
        p.setTransform(t)

    if not smooth:
        p.setRenderHint(_SMOOTH, False)


FADE_STEPS = 24         # strips blit_faded cuts a fade into, at most


def blit_faded(p: QPainter, target: QPointF, pm, xa: float, xb: float) -> None:
    """blit(p, target, pm) faded out from xa to xb (painter x), in clipped strips of
    the kept picture: what a copy under a gradient mask would draw, without a new
    picture (a texture upload) every frame. See renderers.md, 2026-12-24."""
    if abs(xb - xa) < 0.5:
        xb = xa + (0.5 if xb >= xa else -0.5)

    dpr = pm.devicePixelRatio() or 1.0
    x0 = target.x()
    w, h = pm.width() / dpr, pm.height() / dpr
    x1 = x0 + w
    rising = xb < xa                    # opaque on the right

    def mask(x):
        t = (x - xa) / (xb - xa)

        return 1.0 - min(1.0, max(0.0, t))

    # The band as the copy's pixels saw it: centres from the last one wholly
    # opaque to the first wholly clear.
    lo_x, hi_x = min(xa, xb), max(xa, xb)
    ua = math.floor((lo_x - x0) * dpr - 0.5)
    ub = math.ceil((hi_x - x0) * dpr - 0.5)
    ca, cb = x0 + (ua + 0.5) / dpr, x0 + (ub + 0.5) / dpr

    def seen(x):
        u = (x - x0) * dpr - 0.5
        k = math.floor(u)
        f = u - k

        return (mask(x0 + (k + 0.5) / dpr) * (1.0 - f)
                + mask(x0 + (k + 1.5) / dpr) * f)

    segs = []

    if not rising and ca > x0:
        segs.append((x0, min(ca, x1), 1.0))

    if rising and cb < x1:
        segs.append((max(cb, x0), x1, 1.0))

    n = max(1, min(FADE_STEPS, math.ceil((cb - ca) * dpr * 4.0)))

    for k in range(n):
        a, b = ca + (cb - ca) * k / n, ca + (cb - ca) * (k + 1) / n
        lo, hi = max(a, x0), min(b, x1)
        alpha = seen((a + b) / 2)

        if hi > lo and alpha > 0.002:
            segs.append((lo, hi, alpha))

    if not segs:
        return

    y0 = target.y()
    was = p.opacity()
    aa = p.testRenderHint(QPainter.RenderHint.Antialiasing)

    if aa:
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

    for lo, hi, alpha in segs:
        p.save()
        p.setClipRect(QRectF(lo, y0 - 1.0, hi - lo, h + 2.0),
                      Qt.ClipOperation.IntersectClip)
        p.setOpacity(was * alpha)
        blit(p, target, pm)
        p.restore()

    p.setOpacity(was)
    if aa:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)


_FONT_KEYS: dict = {}


def font_key(font: QFont) -> str:
    """font.key(), kept: equal fonts have equal keys, and hashing one costs
    a fifth of building the string."""
    k = _FONT_KEYS.get(font)

    if k is None:
        if len(_FONT_KEYS) > 256:
            _FONT_KEYS.clear()

        k = _FONT_KEYS[font] = font.key()

    return k


_SNAPS: dict = {}


def _rows_snap(font: QFont, dpr: float) -> bool:
    """Whether Qt sets this font's glyphs on whole pixel rows at this scale,
    so the same word drawn 0.1 or 0.4 px lower is the same picture. It does at
    1x and 1.25x (Qt 6.12, Windows); at 1.5x it places them in fractions.
    Asked once per font and scale, by drawing it both ways."""
    key = (font_key(font), dpr)
    hit = _SNAPS.get(key)

    if hit is None:
        if len(_SNAPS) > 256:
            _SNAPS.clear()

        fm = QFontMetricsF(font)
        w = int(math.ceil((fm.horizontalAdvance("Hg") + 8) * dpr))
        h = int(math.ceil((fm.height() + 8) * dpr))
        base = math.ceil((fm.ascent() + 4) * dpr)
        pics = []

        for frac in (0.1, 0.4):
            img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)

            img.setDevicePixelRatio(dpr)
            img.fill(0)

            q = QPainter(img)

            q.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            q.setFont(font)
            q.setPen(QColor(255, 255, 255))
            q.drawText(QPointF(4.0, (base + frac) / dpr), "Hg")
            q.end()
            pics.append(img)

        hit = _SNAPS[key] = pics[0] == pics[1]

    return hit


def _top_of(y: float, above: float, font: QFont, dpr: float) -> float:
    """The top of a word picture whose baseline is at `y`, `above` px of it over the
    baseline. Where the font sets on rows, a whole number of rows above the one the
    glyphs land on, so one picture serves the word wherever it moves."""
    if _rows_snap(font, dpr):
        return (math.floor(y * dpr + 0.5) - math.ceil(above * dpr + 0.5)) / dpr

    return math.floor((y - above) * dpr) / dpr


WORD_MARGIN = 0.22      # room round a word's picture for ink past its box, of the line's height


def word_box(x: float, y: float, txt: str, font: QFont, fm: QFontMetricsF, dpr: float,
             exact: bool = False) -> tuple[float, float, int, int]:
    """(left, top, device width, device height) of the picture of `txt` drawn at the
    baseline point (x, y), on the pixel grid; `exact`: its left keeps x's fraction."""
    margin = max(3.0, fm.height() * WORD_MARGIN)
    side = margin

    if exact:
        side = math.ceil(margin * dpr) / dpr
        left = x - side
    else:
        left = math.floor((x - margin) * dpr) / dpr

    return (left, _top_of(y, fm.ascent() + margin, font, dpr),
            int(math.ceil((adv(fm, txt) + side * 2) * dpr)) + 2,
            int(math.ceil((fm.height() + margin * 2) * dpr)) + 2)


class _Hand:
    """What _word_picture reads off a painter (its pen and font), for drawing
    a word picture ahead with no painter at hand (Renderer.warm_word)."""

    __slots__ = ("_font", "_pen")

    def __init__(self, font: QFont, pen: QPen) -> None:
        self._font, self._pen = font, pen

    def font(self) -> QFont:
        return self._font

    def pen(self) -> QPen:
        return self._pen


def _row_of(y: float, font: QFont, dpr: float) -> int | None:
    """The device row a word picture's baseline goes on, `y` below the picture's top;
    None where Qt sets this font in fractions. Pictures are drawn on that row and kept
    by it: kept by `y`, a gliding line made new ones every frame."""
    if not _rows_snap(font, dpr):
        return None

    return math.floor(y * dpr + 0.5)


def adv(fm: QFontMetricsF, txt: str) -> float:
    """fm.horizontalAdvance(txt), kept on the metrics object -- the same memo
    as lyrics_gui.advance. The column asks ~130 widths a frame, up to 6us each."""
    try:
        memo = fm._adv
    except AttributeError:
        memo = fm._adv = {}

    w = memo.get(txt)

    if w is None:
        if len(memo) > 8192:
            memo.clear()

        w = memo[txt] = fm.horizontalAdvance(txt)

    return w


TEXT = QColor(234, 234, 234)      # every page's ink, before a light cover turns it


def _smooth(t: float) -> float:
    """Ease in and out, so a cloud leaves and arrives without a visible
    start or stop -- a linear ramp reads as a slide, a cubic as a snap."""
    t = max(0.0, min(1.0, t))

    return t * t * (3.0 - 2.0 * t)


def soft_scale(pm: QPixmap, factor: float, keep_half: bool = False) -> QPixmap:
    """Blur a pixmap by halving and doubling it through a mip chain."""
    w, h = pm.width(), pm.height()
    tw, th = max(1, int(w / factor)), max(1, int(h / factor))
    ig, sm = Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
    small = pm

    while small.width() // 2 > tw and small.height() // 2 > th:
        small = small.scaled(small.width() // 2, small.height() // 2, ig, sm)

    small = small.scaled(tw, th, ig, sm)

    while small.width() * 2 < w and small.height() * 2 < h:
        small = small.scaled(small.width() * 2, small.height() * 2, ig, sm)

    if keep_half and abs(small.width() * 2 - w) <= 1 and abs(small.height() * 2 - h) <= 1:
        # the last step is an exact 2x, which drawing it does just the same
        # (memory minimal; docs/notes memory_mode.md)
        small.setDevicePixelRatio(small.width() / w)
        return small

    return small.scaled(w, h, ig, sm)


RISE_LEAD = 0.06            # s before its first sound that a word starts to lift
RISE_TIME = 0.30            # s it takes

STAYING = (0.0, None, 1.0)  # Renderer.float_of's answer for a word that is not flying off

MAX_BLUR = 9                # the depth blur's strongest level

WARM_EDGE = 40              # px off either edge within which a line's pictures are made ahead

# Lines past which a document is not a song; amll stops swinging what is
# out of sight (Amll.paint).
LONG_DOC = 400

# MILD_WIPE_SPLIT=on draws a word under a fill gradient (sung_grad) as two kept pictures, the clear
# colour whole and the sung one faded across the edge, not a new picture each frame. Off: fewer new
# pictures but twice the draws, in the same time (renderers.md, 2026-12-24).
WIPE_SPLIT = os.environ.get("MILD_WIPE_SPLIT", "off").lower() in ("on", "1", "yes")

# all_glow's strips as one drawPixmapFragments on the GL engine; see _glow_flush.
GLOW_FRAGMENTS = True


def row_ink(row) -> tuple[float, float]:
    """A row's left and right ink edges; an RTL row lists its fragments
    right to left, so the first and last are not the edges."""
    return (min(f[0] for f in row), max(f[0] + f[1] for f in row))


def row_rtl(row) -> bool:
    """Whether a wrapped row reads right to left, so the fill comes in from the
    right."""
    return LANG.is_rtl("".join(f[2] for f in row))


def sung_grad(edge: float, soft: float, sung: QColor, clear: QColor,
              rtl: bool = False) -> QPen:
    """The pen for a fragment the voice is part way across: sung behind the
    edge, clear ahead of it -- and for a right-to-left row, behind is right."""
    g = QLinearGradient(edge - soft, 0.0, edge + soft, 0.0)

    g.setColorAt(1.0 if rtl else 0.0, sung)
    g.setColorAt(0.0 if rtl else 1.0, clear)
    return QPen(QBrush(g), 0)


FACE_GAP = "\u2002\u2003"       # the room kept after a name in the credits for its face


def whole_find(row: str, text: str, start: int = 0) -> int:
    """row.find(text), skipping hits inside a longer word, so a maker
    called "b" is not found in "Made by"."""
    cut = row.find(text, start)

    while cut >= 0:
        end = cut + len(text)
        before = row[cut - 1] if cut else ""
        past = row[end] if end < len(row) else ""

        if not ((before.isalnum() and text[0].isalnum())
                or (past.isalnum() and text[-1].isalnum())):
            return cut

        cut = row.find(text, cut + 1)

    return -1


def face_spot(row: str, name: str) -> int:
    """Where the room for `name`'s picture starts in a row of the credits, or -1. A name of
    several words may have been wrapped: the room is on the next row then, after its last ones."""
    cut = whole_find(row, name + FACE_GAP)

    if cut >= 0:
        return cut + len(name)

    words = name.split()
    ends = (" ".join(words[k:]) for k in range(1, len(words)))

    return next((len(end) for end in ends if row.startswith(end + FACE_GAP)), -1)


def _gl_scaled(p) -> bool:
    """Whether `p` is Qt's GL engine on a scaled screen. There its glyphs
    differ from raster ones (and a gradient pen lands at its coordinates
    divided by the scale), so all text goes through a CPU picture to match
    the cached line pictures (see docs/notes/mild-lyrics/renderers.md)."""
    eng = p.paintEngine()

    if eng is None or eng.type() != QPaintEngine.Type.OpenGL2:
        return False

    dev = p.device()

    return dev is not None and abs(dev.devicePixelRatioF() - 1.0) > 1e-3


# Test switch (2026-12-12): MILD_GL_GRAD_TEXT=on lets gradient-pen words go straight to the GL
# engine again, to find out whether the solid frames below still happen.
_GL_GRAD_OK = os.environ.get("MILD_GL_GRAD_TEXT", "").lower() in ("on", "1", "yes")


def _gl_grad(p) -> bool:
    """Whether `p` is Qt's GL engine holding a gradient pen: its drawText then
    paints the word solid on some frames, so the word goes through a picture."""
    if _GL_GRAD_OK or p.pen().brush().style() == Qt.BrushStyle.SolidPattern:
        return False

    eng = p.paintEngine()

    return eng is not None and eng.type() == QPaintEngine.Type.OpenGL2


def _wipe_of(pen: QPen):
    """A pen sung_grad made -- a horizontal linear gradient with two stops, padded -- as
    (x where the first colour is whole, that colour, x where the second is, that colour);
    None for any other pen."""
    br = pen.brush()

    if br.style() != Qt.BrushStyle.LinearGradientPattern:
        return None

    g = br.gradient()

    if (g is None or g.spread() != QGradient.Spread.PadSpread
            or g.coordinateMode() != QGradient.CoordinateMode.LogicalMode
            or not br.transform().isIdentity()):
        return None

    stops = g.stops()

    if len(stops) != 2 or stops[0][0] != 0.0 or stops[1][0] != 1.0:
        return None

    a, b = g.start(), g.finalStop()

    if a.y() != b.y() or a.x() == b.x():
        return None

    return a.x(), QColor(stops[0][1]), b.x(), QColor(stops[1][1])


def _pad_of(pm: QPixmap, width: float) -> int:
    """The margin a line picture was built with, read off the picture: a
    stand-in at another blur level (see _nearest_blur) has another margin,
    and placing it by the asked-for one drew it off to the side."""
    return max(0, (round(pm.deviceIndependentSize().width()) - int(width)) // 2)


def _blur(v) -> float:
    """Depth blur as drawn now -- 0 while saving power without Keep depth blur."""
    now = getattr(v, "blur_now", None)

    return now() if now is not None else getattr(v, "blur_scale", 1.0)


def _playing(v) -> bool:
    """Whether the song is going: the editor's file while it draws, else the player.

    Not the player's status alone -- slowed, the editor parks Spotify paused
    while its own file plays on, which read as a seek every frame.
    """
    ask = getattr(v, "song_playing", None)

    if ask is not None:
        return bool(ask())

    return getattr(getattr(v, "clock", None), "status", "") == "Playing"
