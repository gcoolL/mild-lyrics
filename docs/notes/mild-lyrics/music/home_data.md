# `mild-lyrics/music/home_data.py`

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/home_data.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Spotify's library, feed, charts and pages for the home page, through Spicetify.
>
> Reads go through one worker thread of their own (keyed, deduplicated and
> kept for a while); writes -- like, queue, playlist edits -- through another,
> in order. Nothing here waits on the lyric fetcher's loop.
> Notes: docs/notes/mild-lyrics/home_page.md.

## 2026-12-24

Answers were kept for the whole session. Past 800, the oldest 200 of those over an hour old are let go; never the library, feed or playlists, which are shown while Spotify is away. The hour is what stops a page that needs more than 800 at once from asking for the same ones in a circle.

The readers woke once a second to look at `stop`. They now wait for a request, and `close()` wakes both.
