"""Mild Lyrics' own player: files from disk and songs found online, gapless or
crossfaded. Notes: docs/notes/mild-lyrics/local_player.md."""

from .tags import _from_name, _key, APP, KEY_MOST, RATE_MAX, RATE_MIN, read_tags  # noqa: F401
from .library import LocalLibrary  # noqa: F401
from .overlay import LocalOverlay  # noqa: F401
from .player import LocalPlayer  # noqa: F401
