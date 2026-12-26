# `mild-lyrics/drawing/font_watch.py`: restart when the process has lost its fonts

## 2026-12-10: text drawn as boxes

At 00:36 the player had been up since 12:43 the day before. Since then it had been through a sleep, a hibernate with Linux booted in between, the resume, and screen changes at 23:47, 00:30 and 00:35:57, the last being an HDMI replug. It then drew every new piece of text as hollow squares: lyrics, title, artist and the bottom pill. The debug HUD and the time labels, whose fonts were loaded before, still drew.

Each square is Qt's last-resort engine, `QFontEngineBox`, which Qt uses only when the font database finds nothing at all for a request. A fresh process on the same machine at the same moment drew the same strings in Outfit. So the break was inside the process. The process also grew about 2 MB a second at 1.5 cores until it was restarted. The song's title carried a hidden tag character (U+E006A), but that is a red herring: a fresh process skips it. What broke inside Qt was not found.

**The check**, every 30s and 3s after a screen comes, goes or changes. It takes about 0.2ms and keeps nothing:
- does `QFontDatabase.families()` list anything;
- does the lyric font, the very QFont the window draws with, still measure as a font;
- does the font stack, asked for at a pixel size this process has not asked for before (1000-9000 px in turn), still find a font.

A box is one em wide and one em tall for every character. An "i" in any real font is far narrower than its line is tall: 0.18 in Outfit and Segoe UI. The threshold is 0.9.

Qt rounds fractional sizes to whole pixels for its font cache. So asking at 97.01pt and then 97.02pt hit the cache (0.02ms) and never tested a lookup. Fresh whole-pixel sizes take 0.22ms each, and 500 of them added no measurable memory.

**Reproduced** with no fonts at all: `QT_QPA_PLATFORM=offscreen` and an empty `QT_QPA_FONTDIR`. Qt then draws exactly the squares of the screenshots, with family '' and i == height. `tests/test_font_watch.py` uses that, and also covers the decisions with `check()` faked.

**What it does.** A failure has to be seen twice, at least 1.5s apart, since a display change can be half done. Then `watch_fonts` in lyrics_gui.py saves and calls `updater.restart()` plus `close()`, as an update does. It leaves a note in `MILD_FONTS_RESTARTED`. The new process takes the note out of its environment, ignores it after a crash restart or once it is over 3 minutes old, shows a toast, re-hides into the tray if it was there, and plays on if its own player was playing. It restarts at most once in 10 minutes, counting the process before: if a fresh process is just as broken, the trouble is the system's fonts, and another restart would only stop the music. Fonts that never worked in a process (a headless run) are logged once and left alone. Snapshot, no-persist, offscreen and minimal runs do not arm it.

Logged to follow.log as `fonts`: `never`, `suspect`, `back`, `lost`, `lost-again` and `restarted`. If it fires, the `suspect` line says which of the three checks failed. That is the first clue to what Qt lost.

Checked end to end in a harness copy (its own home, link port 0, no watchdog) with `check()` forced to fail after 12s. It went suspect, then lost 1.6s later, the first process exited 0, and the relaunched one logged `restarted` 3.1s after the note and passed its next check. A harness entry needs `if __name__ == "__main__"`, or the offload workers run the app again.
