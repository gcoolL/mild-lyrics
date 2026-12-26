"""Pages: every page's content, put together from the files beside this one."""

from __future__ import annotations

from PyQt6.QtGui import QColor

from .album import Album
from .artist import Artist
from .clicks import Clicks
from .credits_page import CreditsPage
from .files import Files
from .front import Front
from .lists import Lists
from .lyrics_page import LyricsPage
from .parts import Parts
from .search import Search
from .song import Song
from .stations import Stations
from .stats import Stats


class Pages(
        Parts, Front, Search, Lists, Stats, Album, Artist, Song, Stations, CreditsPage, LyricsPage,
        Clicks, Files):
    """Mixed into Home: every page, and the clicks that belong to them."""
    cd_at = 0.0         # the countdown on screen: its release moment, and the second drawn

    cd_sec = 0

    blurb_open: frozenset = frozenset()     # the album notes opened with MORE

    tint_now: tuple = (QColor(232, 72, 85), QColor(255, 160, 170))   # the item page's cover colour

    _local_idx: tuple = (None, -1, {}, {})

    # ------------------------------------------------------------ radio
    STATION_VIEWS = ["Favourites", "Popular", "Your country"]
