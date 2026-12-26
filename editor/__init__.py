"""The TTML Editor: write the words, then place them in time. A tool, not a
player; it edits the same Spicy Lyrics document the player draws.

The player's modules (lyric_doc, saves, ...) are imported by their own names, so
their folder goes on the path here, before any file in the package is read."""

import pathlib
import sys

_ROOT = pathlib.Path(__file__).resolve().parent.parent

sys.path[:0] = [str(p) for p in (_ROOT / "mild-lyrics", _ROOT) if str(p) not in sys.path]

from viewer import prelude  # noqa: E402, F401  (what has to happen before the rest is imported)
