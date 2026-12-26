#!/usr/bin/env python3
"""The old way in, kept for one reason: every updater up to 1.2.5.1 refuses a release without
this file. Start `mild-lyrics.pyw`, import from viewer/; nothing in the program needs this.

When it can go: docs/notes/TODO.md.
"""

from __future__ import annotations

import sys

if "--pipe" in sys.argv[1:] and __name__ == "__main__":      # a status bar's reader: no window, no imports
    from words import line_feed

    sys.exit(line_feed.main(sys.argv))

from viewer import prelude  # noqa: E402, F401  (first: it readies the process for the rest)

import lyric_doc as SL  # noqa: E402, F401
from viewer.clock import Clock  # noqa: E402, F401
from viewer.config import CONFIG, app_dir, load_settings, load_token  # noqa: E402, F401
from viewer.crash_log import LOG_FILE, install_excepthook  # noqa: E402, F401
from viewer.defaults import DEFAULTS, unreached  # noqa: E402, F401
from viewer.event_log import follow_log  # noqa: E402, F401
from viewer.moving_covers import _akey  # noqa: E402, F401
from viewer.offset_fit import anchors_of, sung_spans  # noqa: E402, F401
from viewer.pictures import blurred_cover, palette_of  # noqa: E402, F401
from viewer.players.choosing_player import make_transport  # noqa: E402, F401
from viewer.start_up import main, run  # noqa: E402, F401
from viewer.window.lyrics_view import LyricsView  # noqa: E402, F401

if __name__ == "__main__":
    run()
