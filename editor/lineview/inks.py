"""The list's colours, taken from the theme. Read as inks.NAME: a new theme sets them again."""

from __future__ import annotations

from PyQt6.QtGui import QColor

from ..widgets import theme as T


def _inks() -> None:
    """The palette, re-read: at import, and by the window when the accent changes.
    Kept as names because a paint asks for them once per chip."""
    global BG, ROW_SEL, RULE, TEXT, DIM, NUM, CHIP, CHIP_HOVER
    global CHIP_CURSOR, CHIP_LIVE, CHIP_PLAYING, CHIP_SUNG, CHIP_SWEEP
    global CHIP_SWEPT, LEAD_INK, BACK_INK, DUET, BADGE_BG, ON_ACCENT

    BG = T.q(T.INK_1)
    ROW_SEL = T.q(T.INK_2)
    RULE = T.q(T.LINE)
    TEXT = T.q(T.TEXT)
    DIM = T.q(T.MUTE)
    NUM = T.q(T.FAINT)
    CHIP = T.q(T.CHIP)
    CHIP_HOVER = T.q(T.CHIP_HOVER)
    CHIP_CURSOR = T.q(T.LEAD)
    CHIP_LIVE = T.q(T.LEAD)
    CHIP_PLAYING = T.q(T.LEAD_DIM)
    CHIP_SUNG = T.q(T.SUNG)
    CHIP_SWEEP = T.q(T.LEAD)
    CHIP_SWEPT = T.q(T.LEAD_DIM)
    LEAD_INK = T.q(T.TEXT)
    BACK_INK = T.q(T.BACK)
    DUET = T.q(T.DUET)
    BADGE_BG = T.q(T.BACK)
    ON_ACCENT = QColor("#0b1020")


_inks()
