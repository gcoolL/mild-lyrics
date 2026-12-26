"""Songs played end to end on one output, decoded by ffmpeg and written by a thread
of its own. Notes: docs/notes/mild-lyrics/gapless_player.md."""

from .tuning import _exe, _NO_WINDOW, NATIVE, usable  # noqa: F401
from .effects import _sound, pitched, prewarm, stretcher  # noqa: F401
from .player import GaplessOut, GaplessPlayer  # noqa: F401
