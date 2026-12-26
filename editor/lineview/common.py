"""Sizes, and the row and heading a line list is made of."""

from __future__ import annotations

from dataclasses import dataclass, field

from PyQt6.QtCore import QRectF

from . import inks

PLACEHOLDER = "…"

GUTTER = 92.0
TIMES = 168.0
PAD_X, PAD_Y = 8.0, 6.0
WORD_GAP = 22.0
BG_INDENT = 26.0
ROW_GAP = 10.0
LYRIC_PX = 18
TIME_PX = 13
NUM_PX = 13

# One per group, in the order they were made. Their own hues rather than the
# theme's: the accent, the duet green and the backing orange each already
# mean something in this list, and a group drawn in one would read as that.
PART_HUES = ("#8fb8ff", "#f2a7e1", "#f5d06f", "#8fe0c0", "#f59f8f")


@dataclass
class Row:
    """One drawn row: a line's lead, or one of its backing voices."""
    line: int
    voice: int
    top: float = 0.0
    height: float = 0.0
    chips: list = field(default_factory=list)
    lines_used: int = 1
    roman: str = ""
    rline: QRectF | None = None
    plus: QRectF | None = None
    shape: tuple | None = None          # what it was laid out from, see _layout


@dataclass
class Head:
    """The name over a part of the song, above the first of its lines."""
    first: int
    last: int
    name: str
    top: float
    height: float
    pill: QRectF


def _fmt(t) -> str:
    if t is None:
        return "—"

    ms = int(round(t * 1000))           # rounded first: 1.9996 is 0:02.000

    return f"{ms // 60000}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def _box_style(font) -> str:
    """An inline box that hides what it is drawn over: solid list ink at the
    list's size, no padding."""
    size = font.pixelSize()
    size = f"{size}px" if size > 0 else f"{max(1.0, font.pointSizeF()):.1f}pt"

    return (f"QLineEdit {{ background: {inks.BG.name()}; color: {inks.TEXT.name()}; "
            f"border: 1px solid {inks.CHIP_CURSOR.name()}; border-radius: 3px; "
            f"padding: 0 3px; margin: 0; font-size: {size}; }}")
