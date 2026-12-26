# `mild-lyrics/music/library.py`

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/library.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Mild Lyrics' own library: liked songs, playlists, followed artists, saved albums.
>
> Kept in library.json beside gui.json, for any song from anywhere -- Spotify,
> Deezer, YouTube, a file. A song is the same song across catalogues when its
> name and first artist agree (`song_key`). Also keeps the last copy of the
> Spotify library it was shown, so that stays browsable while Spotify is away.
> Notes: docs/notes/mild-lyrics/home_page.md.

## 2026-12-08: `_norm` memoised

The home page builds `liked_rows` several times per frame (taste, mixes, the Liked
card), and each build ran `song_key` (five regexes per name and per artist) for every
liked song. In a profile of the home page at 53 fps this was 30% of the GUI thread.
`_norm` is now `functools.lru_cache(16384)`: the same answers, at most a few MB for
16k strings. Home page frame: 15.8 ms -> 11.6 ms, 53 -> 62 fps (same machine, same
songs; `performance.md`). Backup: `library.py.before-1208perf`.
