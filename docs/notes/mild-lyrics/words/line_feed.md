# `mild-lyrics/words/line_feed.py`

## 2026-11-16 — the sung line for status bars

After sptlrx's pipe mode and waybar-lyric. The running window serves the
line being sung on a local socket, and

    python mild-lyrics.pyw --pipe          # the line, one per change
    python mild-lyrics.pyw --pipe json     # waybar's {"text","alt","class","tooltip"}

prints it for a bar to show (add `--once` to print the line now and end).
`--pipe` is answered at the top of `mild-lyrics.pyw`, before the window's imports:
the reader starts in about 0.3 s and opens no window. Use the Python of the
install's own environment, as the app menu entry does.

  * `Feed` (made with the window, not under `--no-persist` or a fixture)
    listens on `mild-lyrics-line-<hash of the user name>`, readable by the
    same user only. A second window finds the name taken and leaves it.
  * It looks at `plugin_state()` every 100 ms only while a reader is
    connected, and sends a JSON line when the message changes: `line`,
    `next`, `title`, `artist`, `playing`. The line is the one the Discord
    status shows (`discord_lines`), romanised when the window shows romaji.
  * The reader prints an empty line (or class `none`) while no Mild Lyrics
    runs, looks again every `RETRY` (2 s), and ends when its output closes.
    Text mode prints an empty line while paused, so a bar hides the block.

waybar:

    "custom/lyrics": {
        "exec": "/path/to/python /path/to/mild-lyrics/mild-lyrics.pyw --pipe json",
        "return-type": "json", "max-length": 80
    }

polybar (`type = custom/script`): `exec = ... --pipe`, `tail = true`.
tmux: `--pipe --once` inside `status-right`'s `#( )`.

Tests: `tests/test_line_feed.py` (18, a real local socket under a scratch
name). Not tried in a real bar, nor on Windows (a named pipe there) or macOS.

2026-12-24: the command is `mild-lyrics.pyw --pipe`. It moves to the install's own environment by itself, so any
Python will do. `lyrics_gui.py --pipe` works for as long as that file is there.
