"""Every change the editor makes to a document, as functions over it: no Qt, no undo.
One file per kind of change; `from editor import ops` has them all."""

from .syllables import (  # noqa: F401
    _bare_key, _by_group, absorb_marks, break_words, copies_cut_as, cut_hyphens, cut_syllable,
    end_word, hyphens_on, join_as_one, join_run, join_run_as_one, join_words, keep_times,
    merge_syllables, merge_words, set_text, split_at, split_everywhere, split_piece_everywhere,
    syllabify, words_to_cut,
)
from .lines import (  # noqa: F401
    delete_rows, duplicate_rows, insert_adlib, insert_line, set_agent, split_line, swap_agents,
    to_background, to_lead,
)
from .timing import clear_times, set_time, shift, snap_line_ends, sweep, untime, warp  # noqa: F401
from .rows import (  # noqa: F401
    adlib_to_line, adlibs_to_lines, delete_syllables, delete_words, insert_syllable,
    lines_to_backing, merge_runs, move_backing, move_rows, move_word, move_words, reorder_lines,
    split_backing_on, split_backings_on, split_off_backing, split_off_backings, spread_rows,
    to_backing, to_leads,
)
from .snapping import (  # noqa: F401
    claims, consistency, fill_gaps, from_first, LINE_MARK, LINE_SPREAD, MAX_GAP, own_attacks,
    RADIUS, SNAP_CLOSED, SNAP_GAP, snap_line, SNAP_QUICK, SNAP_SHARE, SNAP_SURE_REACH, snap_tap,
    stranded, taken_attack, TIGHT, vocal_bias,
)
from .romanising import (  # noqa: F401
    clear_roman, correct_reading, fill_roman, japanese, line_reading, needs_roman, reading_key,
    roman_count, set_line_roman, set_roman, sung_reading,
)
from .repeats import (  # noqa: F401
    _full, alike_blocked, alike_candidates, alike_why, auto_parts, block_runs, by_syllables,
    drop_parts, fill_from_repeat, fill_part, line_key, make_alike, make_part, part_runs,
    part_source, places, repeat_source, run_at, share_out, sung, TooRepetitive,
)
from .adlibs import gather_adlibs, inline_adlibs, rewrite_line, take_times, time_pool  # noqa: F401
from .finding import fold, replace_all, row_has  # noqa: F401
