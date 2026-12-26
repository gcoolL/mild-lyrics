"""The lyrics document every provider is turned into: what one looks like, what it
says, and what this program makes of it. The shape is the Spicy Lyrics API's.
Fetching is lyric_sources' job. Command line: `python3 mild-lyrics/lyric_doc --help`."""

from .cutting import OPENERS, peel, syllabify  # noqa: F401
from .scripts import canon, CJK, HAN, KANA, needs_roman, script_of, SCRIPTED  # noqa: F401
from .japanese_readers import _kakasi, release_readers  # noqa: F401
from .japanese import (  # noqa: F401
    _convert, _segments, fit_readings, line_readings, particle_rom, reading, ruby_blocks,
)
from .romanise import _pypinyin, hangul_pieces, hangul_reading  # noqa: F401
from .reading_aloud import can_read, read_line, readings, ruby  # noqa: F401
from .document import (  # noqa: F401
    _trim, line_start, line_text, payload, syllables_text, unzwsp, unzwsp_body, word_ends, ZWSP,
)
from .lines import (  # noqa: F401
    _sung_to, active_indices, as_written, BG_LEAD, focus_index, last_moment, lone_adlibs,
    same_words, sung_at, timeline,
)
from .writing import (  # noqa: F401
    AMLL_LABELS, join_readings, part_runs, reading_gaps, reading_spots, render,
    render_ttml, roman_gaps,
)
