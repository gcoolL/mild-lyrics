# mpris_watch.py

## Why: 2026-12-15

Polling MPRIS says when Spotify paused or played only to the quarter second between two polls, and the resume correction was worked out from that. Spotify's signals say it 10-12 ms after the command, every time (measured).

`of(bus name)` starts one listener thread per player (QtDBus, its own event loop, so a busy window does not date a signal late) and returns `Heard`: `said` (status, when), `turned(status, at)`. Returns None without PyQt6.QtDBus or a Qt application; the clock then works as before. Only asked for Spotify (`MprisTransport._dated`). Stopped by atexit: a QThread destroyed while running aborts the process.

"Seeked" is no longer listened to: where the position stands still says the same and more (lyrics_gui.md, `_stands`).
