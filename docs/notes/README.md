# Notes

Why the code is the way it is: what was measured, what was tried and refused, what a
platform does that its documentation does not say. The code keeps short docstrings and
the comments that explain an odd line; everything longer is here.

## Finding one

A note has its module's path: `mild-lyrics/sound/sing.py` is in
[mild-lyrics/sound/sing.md](mild-lyrics/sound/sing.md). A folder that was one file when most of its
note was written has one note for all its files:

| code | note |
| --- | --- |
| `mild-lyrics/viewer/` (was `lyrics_gui.py`) | [lyrics_gui.md](mild-lyrics/lyrics_gui.md) |
| `mild-lyrics/sources/`, `lyric_sources.py` | [lyric_sources.md](mild-lyrics/lyric_sources.md) |
| `mild-lyrics/lyric_doc/` (was `spicy_lyrics.py`) | [lyric_doc.md](mild-lyrics/lyric_doc.md) |
| `mild-lyrics/renderers/` | [renderers.md](mild-lyrics/renderers.md), [braccato.md](mild-lyrics/braccato.md) |
| `mild-lyrics/home_page/`, `home_pages/` | [home_page.md](mild-lyrics/home_page.md), [recap.md](mild-lyrics/recap.md) |
| `mild-lyrics/drawing/direct_canvas.py` | [direct_present_linux.md](mild-lyrics/drawing/direct_present_linux.md) |
| `mild-lyrics/drawing/screen_row.py` | [gpu_canvas.md](mild-lyrics/drawing/gpu_canvas.md) (2026-12-26) |
| any other folder, `editor/app/` and so on | the folder's name, `.md` |

[performance.md](mild-lyrics/performance.md) is across modules: what costs what, and what
was done about it.

## Reading one

Search it for the function's name. Entries come in two kinds:

- **Dated sections** (`## 2026-12-24 — ...`), the newest first or last: one piece of work,
  with its numbers.
- **Lifts**: comments and long docstrings moved here word for word, under the function they
  came from. The line numbers in them are that day's; the function's name and the quoted
  line of code are what still leads back to the code. Entries older than 2026-12-24 speak
  of `lyrics_gui.py`, `renderers.py` and other files that are folders now: the function
  has the same name, in one of the folder's files. The same day the loose files went into folders under the names
  they had: `voice.py` is `mild-lyrics/online/voice.py`.

## Writing one

What it does goes in the code. Why, with the numbers, goes here, under a dated heading.
A note is a record of a design, so it says what was found and decided, not who wanted it.
Nothing personal: no names, addresses or account ids.

## Not about one module

- [TODO.md](TODO.md): what is reported and not fixed, what is known about each, and what
  would settle it.
- [closed.md](closed.md): what came off that list, word for word: fixes kept for what they
  measured, and suspects measured and refused.
- [android-remaining.md](android-remaining.md): what the Android port has not reached.
- [install.md](install.md), [mild-setup.md](mild-setup.md): the installers.

Notes for scripts that are not in this repository (the aligner and its evaluations) are in
`~/mild-lyrics-archive/notes/`, beside them.
