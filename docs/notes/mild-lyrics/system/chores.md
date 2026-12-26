# `mild-lyrics/system/chores.py`

## 2026-12-24 — The frame drop at a song change

At every song change the window stood still for 100–230 ms in all, crossfade or not. The main thread was
waiting, not working: some other thread held the interpreter in one long call. Where it went:

- **The Genius token.** `genius_token` read and parsed the whole `gui.json` (4.6 MB, mostly per-song caches)
  for one word, 50 ms a time, from several look-ups at once; the objects it made set off garbage collections
  on top. `_token_in` finds it in the bytes and keeps it until the file is written again.
- **Saving the settings.** Every save encoded those caches whole, on the GUI thread (14–30 ms), and a song
  change is a save. `settings_text` keeps each song's text and writes the same file letter for letter; the
  regular autosave is written on the chores' thread, and the file is swapped in whole.
- **Big cache files** written in one `json.dumps`: `json_text` does it 100 rows at a time.
- **Starting threads.** `Thread.start` waits until the thread runs, several ms while others are busy.
  Memory trims and the play log's lines go through `soon` instead.
- **Asking the disk** for both songs' files at every reading: kept 0.5 s (`_file_of`) and 2 s (`Edges.get`).

`finish` runs at exit (`leave` runs the exit hooks), so what is waiting is written. Killed outright, the
last autosave may be lost.

Measured on the GPU path in a headless 60 Hz KWin, old and new at the same moment, with a copy of real settings,
library and kept songs: no Python thread could run for 140–195 ms per change, now 3–7 ms; worst gap 208–226 ms,
now 30–60 ms. The rest is mostly drawing the new song for the first time. Test: `test_song_change_cost.py`.

Left: `gc_chore`'s collection stops the window for 50–105 ms every 5 to 10 minutes of unbroken playing.

## 2026-12-24 — `keep`

`keep(path, text)` writes a kept file beside itself and renames it into place. It was `keep_text` in
stream_source/web.py, which still offers it under that name; it is here so that modules without Qt can use it.
