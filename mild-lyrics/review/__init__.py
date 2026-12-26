"""Reading a timed lyric back for the things that are wrong with it.
Characters, casing, splits, timing, the document and the header; reads only.
Run: python3 mild-lyrics/review *.ttml"""

from .report import ERROR, LEVEL_NAMES, LEVELS, NOTE, SEAM, shape, stamp, TABS, WARN  # noqa: F401
from .store import add_flag, drop_flag, ignore, keep_marks, line_key, marks, unignore  # noqa: F401
from .splits import (  # noqa: F401
    accepted, forget_split, keep_split, languages, parse_ways, splits_version,
)
from .run import review  # noqa: F401
