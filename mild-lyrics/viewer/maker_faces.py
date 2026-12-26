"""The profile pictures of who timed or uploaded a lyric. Notes: docs/notes/mild-lyrics/lyrics_gui.md."""

from __future__ import annotations

import os
import pathlib
import re

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QImage, QPainter, QPainterPath

import lyric_sources as LS
from sources.spicy import SPICY_DIR
from .artwork import art_bytes, art_path, GONE
from .pictures import image_format

SIDE = 96               # px a picture is kept at
AGAIN = 20.0            # s before one the network failed on is asked for again, doubled each time
OTHERS = 3              # other pictures of the same person tried for one that is gone

DISCORD = re.compile(r"https://cdn\.discordapp\.com/(?:avatars|guilds/\d+/users)/(\d+)/")


def still(url: str) -> str:
    """The address asked for: Discord makes any picture a PNG, an animated one's first frame."""
    return re.sub(r"\.(?:gif|webp)(?=\?|$)", ".png", url) if "cdn.discordapp.com/" in url else url


def other_faces(url: str) -> list[str]:
    """Other pictures the lyrics kept here have for the person of a Discord link, newest first.

    Discord drops a link once its picture is changed, and lyrics fetched today still carry such
    links beside another song's good one. Reads every kept file: off the GUI thread."""
    who = DISCORD.match(url)

    if not who:
        return []

    uid = who.group(1).encode()
    link = re.compile(rb'https://cdn\.discordapp\.com/(?:avatars/%b|guilds/\d+/users/%b/avatars)/[^"\\\s]+'
                      % (uid, uid))
    kept, out = [], {}

    for folder in (SPICY_DIR, LS.CACHE_DIR):
        try:
            kept += [(e.stat().st_mtime, e.path) for e in os.scandir(folder) if e.name.endswith(".json")]
        except OSError:
            continue

    for _at, path in sorted(kept, reverse=True):
        try:
            raw = pathlib.Path(path).read_bytes()
        except OSError:
            continue

        if uid in raw:
            out.update(dict.fromkeys(still(u.decode("utf-8", "replace")) for u in link.findall(raw)))

    out.pop(still(url), None)

    return [u for u in out if u not in GONE]


def maker_face(url: str) -> tuple[QImage | None, bool]:
    """The picture at `url`, round, or None; and whether that is worth another try later (the
    network's fault, not the picture's)."""
    at = still(url)
    raw = art_bytes(at)

    if not raw and at not in GONE:
        return None, True

    if not raw:
        for at in other_faces(url)[:OTHERS]:
            raw = art_bytes(at)

            if raw:
                break

    img = QImage()

    if not raw:
        return None, False

    if not img.loadFromData(raw, image_format(raw)):
        if image_format(raw) is None:           # some page in its place: not kept as the picture for good
            art_path(at).unlink(missing_ok=True)

        return None, False

    return rounded(img), False


def rounded(img: QImage) -> QImage:
    """The middle of a picture as a circle, SIDE across."""
    img = img.scaled(SIDE, SIDE, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                     Qt.TransformationMode.SmoothTransformation)
    out = QImage(SIDE, SIDE, QImage.Format.Format_ARGB32_Premultiplied)

    out.fill(Qt.GlobalColor.transparent)

    p = QPainter(out)
    path = QPainterPath()

    path.addEllipse(0, 0, SIDE, SIDE)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setClipPath(path)
    p.drawImage(QRectF(0, 0, SIDE, SIDE), img,
                QRectF((img.width() - SIDE) / 2, (img.height() - SIDE) / 2, SIDE, SIDE))
    p.end()

    return out
