"""Covers read and made into colours and backdrops."""

from __future__ import annotations

import pathlib

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap

from words import lyric_formats as LF
from .defaults import BLACK_KNEE

# Every format lyric_formats reads: TTML, LRC and enhanced LRC, ASS, KRC,
# QRC, YRC, LYS, SRT and plain text.
LYRIC_SUFFIXES = LF.READS
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".avif")


def image_format(raw: bytes) -> str | None:
    """The format named by its first bytes, for loadFromData: without one, Qt
    loads every image plugin to ask (+11MB here, 2026-10-17). None: ask."""
    head = bytes(raw[:16])

    if head.startswith(b"\xff\xd8\xff"):
        return "JPG"

    if head.startswith(b"\x89PNG"):
        return "PNG"

    if head.startswith(b"GIF8"):
        return "GIF"

    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP"

    return None


def _droppable(url) -> str:
    """"lyric", "image" or "" for a dropped URL."""
    path = url.toLocalFile()

    if not path:
        return ""

    end = pathlib.Path(path).suffix.lower()

    if end in LYRIC_SUFFIXES:
        return "lyric"

    return "image" if end in IMAGE_SUFFIXES else ""


_CHAN: list = []


def _channel_levels() -> list:
    """What QColor.redF says for each of the 256 values a channel can take.

    Asked of Qt rather than divided by 255: Qt 6 answers in single precision,
    and a sum of a thousand of them comes out in a different eighth decimal
    from one of doubles.
    """
    if not _CHAN:
        _CHAN.extend(QColor(v, v, v).redF() for v in range(256))

    return _CHAN


def luma_of(img: QImage) -> float:
    """How bright the cover is, 0 to 1: the plain average, black pixels
    included."""
    small = img.scaled(32, 32, Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    n = small.width() * small.height()

    if not n:
        return 0.4

    total = 0.0

    if not small.hasAlphaChannel():
        rgba = small.convertToFormat(QImage.Format.Format_RGBA8888)
        bits = rgba.constBits().asarray(rgba.sizeInBytes())
        line = rgba.bytesPerLine()
        lv = _channel_levels()

        for y in range(rgba.height()):
            i = y * line

            for _x in range(rgba.width()):
                total += (0.2126 * lv[bits[i]] + 0.7152 * lv[bits[i + 1]]
                          + 0.0722 * lv[bits[i + 2]])
                i += 4

        return total / n

    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)

            total += 0.2126 * c.redF() + 0.7152 * c.greenF() + 0.0722 * c.blueF()

    return total / n


def palette_of(img: QImage, want: int = 4) -> list[QColor]:
    """Dominant colours by a coarse hue/sat/value histogram, near-black and
    near-grey pixels dropped."""
    small = img.scaled(48, 48, Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation)
    buckets: dict[tuple, list] = {}

    for y in range(small.height()):
        for x in range(small.width()):
            c = small.pixelColor(x, y)
            h, s, v, _ = c.getHsv()

            if v < 45 or s < 35:
                continue

            summed = buckets.setdefault((h // 24, s // 72, v // 72), [0, 0, 0, 0])

            summed[0] += c.red()
            summed[1] += c.green()
            summed[2] += c.blue()
            summed[3] += 1

    out: list[QColor] = []

    for r, g, b, n in sorted(buckets.values(), key=lambda summed: -summed[3]):
        if len(out) >= want:
            break

        h, s, v, _ = QColor(r // n, g // n, b // n).getHsv()

        if any(min(abs(h - o.hue()), 360 - abs(h - o.hue())) < 18 for o in out):
            continue

        out.append(QColor.fromHsv(h, min(255, int(s * 1.35)), max(70, min(205, v))))

    if not out:
        one = img.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
        h, s, v, _ = QColor(one.pixel(0, 0)).getHsv()
        out = [QColor.fromHsv(h, min(255, int(s * 1.25)), max(60, min(135, v)))]

    return out


def blurred_cover(img: QImage) -> QImage:
    """A cover as the wall is drawn from it: shrunk to 40px and grown back up
    through four doublings, which is a soft blur for next to nothing."""
    out = img.scaled(40, 40, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                     Qt.TransformationMode.SmoothTransformation)

    for _ in range(4):
        out = out.scaled(out.width() * 2, out.height() * 2,
                         Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)

    return out


def light_mask(img: QImage) -> QImage:
    """Where the cover is lit, as a 64px alpha: 0 on black, whole from
    BLACK_KNEE up. True black keeps the accent wash off the cover's blacks."""
    g = img.scaled(64, 64, Qt.AspectRatioMode.IgnoreAspectRatio,
                   Qt.TransformationMode.SmoothTransformation
                   ).convertToFormat(QImage.Format.Format_Grayscale8)
    lut = bytes(min(255, round(v / BLACK_KNEE)) for v in range(256))
    raw = bytes(g.constBits().asarray(g.sizeInBytes())).translate(lut)

    return QImage(raw, g.width(), g.height(), g.bytesPerLine(),
                  QImage.Format.Format_Alpha8).copy()


def cover_look(img: QImage) -> tuple:
    """(blurred, palette, brightness): everything the wall takes from a cover.

    QImage only, so it can be worked out on the thread that loaded the
    picture -- see ArtCache for why a QPixmap may not be.
    """
    return blurred_cover(img), palette_of(img), luma_of(img)


def parse_colour(spec: str, fallback: QColor) -> QColor | None:
    """None means 'derive it from the album palette at paint time'."""
    if not spec or spec == "auto":
        return None

    c = QColor(spec)

    return c if c.isValid() else fallback


# Bytes of line pictures and of glows kept; memory_mode's profile sets them.
PIX_BUDGET = 96 << 20
GLOW_BUDGET = 16 << 20

# One new line picture a frame (a nearby blur level stands in meanwhile): a
# blurred one is up to ~2.5ms to make, and two were ~4.6ms of a frame -- more
# than a whole 240Hz refresh, a skipped frame each time the lines moved on.
PIX_PER_FRAME = 1
NEW_PER_FRAME = 2
LAY_SLICE_S = 0.006     # lay_first's work per turn


def _pm_bytes(pm: QPixmap) -> int:
    """Roughly what a pixmap costs to keep. Qt does not promise 32 bits per
    pixel, but every format this draws into is, and being out by a channel
    would move a budget, not break one."""
    return max(1, pm.width() * pm.height() * 4)


def mixed(old: QPixmap, new: QPixmap, k: float, clear: bool = False) -> QPixmap:
    """`new` at `k` (0..1) over `old`, as a fade between them has it on screen, in `new`'s size.
    `clear`: either lets the desktop through."""
    pm = QPixmap(new.size())
    whole = QRectF(0, 0, pm.width(), pm.height())

    pm.fill(Qt.GlobalColor.transparent if clear else Qt.GlobalColor.black)

    p = QPainter(pm)

    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, old.size() != new.size())
    p.setOpacity(1.0 - k if clear else 1.0)
    p.drawPixmap(whole, old, QRectF(old.rect()))
    p.setOpacity(k)
    p.drawPixmap(whole, new, QRectF(new.rect()))
    p.end()

    pm.setDevicePixelRatio(new.devicePixelRatio())

    return pm
