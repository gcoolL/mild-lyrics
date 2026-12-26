"""Event filters kept outside the window's class, and pictures made on worker threads."""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QObject, QRectF
from PyQt6.QtGui import QColor, QImage, QPainter


class _WakeFilter(QObject):
    """LyricsView.saw_event, as a filter: an event() override held the GIL through Qt's whole
    repaint and swap, starving every other thread (60Hz videos at 13fps) -- notes 2026-10-22."""

    def __init__(self, view) -> None:
        super().__init__(view)

        self.view = view

    def eventFilter(self, obj, ev) -> bool:                # noqa: N802 (Qt name)
        if obj is self.view:
            self.view.saw_event(ev)

        return False


class _VsyncFilter(QObject):
    """Hands the window's UpdateRequest -- on Wayland, the compositor's frame
    callback -- to LyricsView._vsync_frame while it is waiting for one, and
    keeps it: let through, Qt's widget window answers it by repainting the
    whole top-level widget, which the step's own update() has already asked
    for in the ordinary way. See frame_clock, where the editor measured it."""

    def __init__(self, view) -> None:
        super().__init__(view)

        self.view = view

    def eventFilter(self, obj, ev) -> bool:                # noqa: N802 (Qt name)
        if ev.type() == QEvent.Type.UpdateRequest:
            v = self.view

            if v._vsync_live and obj is v._vsync_handle and not v._vblank_ok():
                v._vsync_frame()
                return True

            if v._turn == "callback" and obj is v._turn_window:
                v._stride_frame()
                return True

        return False


def _ncs_wrap(data: bytes, n: int) -> QImage:
    """The NCS process's finished picture (ncs_viz.paint4: premultiplied ARGB32, n x n) as a
    QImage over those bytes (PyQt keeps them alive with it). Only a copy on this side: the
    QPainter work _ncs_image did here held the GIL ~11% of a skip burst (2026-12-08)."""
    return QImage(data, n, n, 4 * n, QImage.Format.Format_ARGB32_Premultiplied)


def _ncs_image(sharp, glow, job: dict) -> QImage:
    """The NCS sphere's two layers made one picture in its colour: the glow
    spread smoothly up from its quarter size, the sharp dots over it. Run on
    ncs_viz's worker thread; only QImage and QPainter on a QImage, which Qt
    allows off the GUI thread."""
    s2, q = sharp.shape[0], glow.shape[0]
    g_img = QImage(glow.data, q, q, q, QImage.Format.Format_Alpha8)
    d_img = QImage(sharp.data, s2, s2, s2, QImage.Format.Format_Alpha8)
    img = QImage(s2, s2, QImage.Format.Format_ARGB32_Premultiplied)

    img.fill(0)

    g = QPainter(img)

    g.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    g.drawImage(QRectF(0, 0, s2, s2), g_img)
    g.drawImage(0, 0, d_img)
    g.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    g.fillRect(img.rect(), QColor(*job["rgb"]))
    g.end()
    return img
