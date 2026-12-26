# `mild-lyrics/music/autoplay.py`

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/autoplay.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> What Mild Lyrics' own player plays after its queue: songs like the one playing.
>
> `fuse` merges the sources' lists (YouTube Music's song radio, Spotify's when it
> answers, Deezer's artist radio) by rank; `pick` makes a varied run of them: no
> other version of a title already heard or queued, a cap per artist, never the
> same artist twice in a row. Notes: docs/notes/mild-lyrics/home_page.md.

### `pick`

**line 70** — from the docstring, `def pick(cands: list[dict], n: int, seed_artist: str, heard_titles: set[str], heard_songs: set[str],`

> Up to `n` songs out of `cands` (best source first), varied and new.
>
> heard_titles: normalised titles playing, queued or played lately -- another
> version of one of those is never picked. heard_songs / banned / liked are
> "title|artist" keys; "*|artist" in banned leaves out the artist. favourite_artists maps a normalised artist to a weight
> (from the play log). Fused candidates (`_fused`) are ranked by it, the nudges kept below one
> source's agreement; skipped_artists counts this session's autoplay skips per artist.

## 2026-12-17 — junk radios, the neighbourhood, themes, one alphabet

New in `autoplay.py`: `junk`, `is_kids`, `hood`, `theme_of` (with `_work_name`, `_fan_name`), `theme_query`,
`names_theme`, `script`, `alphabets`; constants `KIDS_MIN`, `UGC_MIN`, `HOOD_N`, `HOOD_MIN`, `HOOD_W`,
`THEME_W`, `FAN_W`, `THEME_ALBUMS`, `THEME_MIN_TRACKS`, `THEME_NUDGE`, and the regexes `KIDS`, `THEME_ALBUM`,
`FROM_WORK`, `WORK_WORDS`, `FAN_TITLE`, `GENERIC`. `fuse` adds `_n` (how many lists have the song);
`pick` takes `theme`, `scripts` and `backed`. Later the same day: `off_theme` (a fan-search row naming
the kind but not the theme) and `YT_RELATED` (6, YouTube Music related artists used where Deezer has none). Why and what was measured: home_page.md, "2026-12-17: autoplay
stays on the song". Backup: `autoplay.py.before-1217queue`.
