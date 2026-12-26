# How the code is written

`python tools/blank_lines.py <files>` puts the blank lines in; `--check` only says
what is missing. It never changes what a file does.

## Where things are

| folder | what is in it |
| --- | --- |
| `mild-lyrics/` | the player: a folder per subject |
| `editor/` | the TTML editor, the same way |
| `server/` | what runs on the web: the Cloudflare Worker |
| `tools/` | run on the code by whoever works on it, never by the program |
| `docs/` | documents only: this, how to write a plugin, and `notes/` |

In `mild-lyrics/`:

| folder | what is in it |
| --- | --- |
| `viewer/` | the window: `viewer/window/` is the window itself, `viewer/players/` the players it reads |
| `renderers/` | how the lyric column is drawn, one file per look |
| `sources/` | where lyrics come from, one file per provider (`lyric_sources.py` is its front door) |
| `lyric_doc/`, `review/` | a lyric as a document, and reading one back for mistakes |
| `words/` | what is done with lyrics as text: formats, language, romanisation, the sung line |
| `home_page/`, `home_pages/` | the home page, and each of its pages |
| `music/` | songs, albums, people: the library, downloads, play log, autoplay, credits |
| `local_player/`, `gapless_player/`, `stream_source/` | playing songs here, and where their sound comes from |
| `sound/` | the Stereo Enhancer, Sing, fades, outputs, what the visualiser reads |
| `music_video/` | the video behind the lyrics |
| `online/`, `connect/` | other services and devices: Last.fm, Discord, listening along, casting, phones |
| `media_controls/` | other programs' players and the system's media controls |
| `drawing/` | the GPU canvas, the frame clock, fonts, icons, moving backgrounds |
| `popups/` | what is drawn over or beside the window: tray, desktop strip, debug overlay |
| `plugins/` | plugins, the marketplace, their overlays |
| `system/` | start, updates, keys, memory, power |

The files left beside them are started by their path (`doctor.py`, `caches.py`, `video_export.py`,
`plugin_runner.py` with its `plugin_sandbox.py`), or stand for more than one folder (`lyric_sources.py`,
`offload.py`). `lyrics_gui.py` is there for old updaters (docs/notes/TODO.md).

In `editor/`: `app/` is the window, `lineview/` the list of lines, `ops/` every edit, `audio/` the strip and what is
heard, `stem/` the separated vocal, `splits/` where words are cut, `widgets/` colours and controls, `saving/` undo and
copies, `versions/` Spotify's copies of a song, `links/` other programs, `collab*/` working together. The files beside
them are what the rest stands on: the document (`model.py`), the player, keys, settings, syllables.

Two rules for a new file: it goes in the folder of its subject, imported as `from sound import enhancer`, and a folder
whose `__init__.py` is only a line of text stays that way, so taking one file from it loads that file alone.

A folder that took a file's place kept its name: `import local_player as LP` still
works, and its `__init__.py` lists what the rest of the program may use. The line at
the top of each file says what is in it, so `head -1 folder/*.py` is the table of
contents.

A class too long for one file is put together from parts (`class Home(Library,
Playing, ...)`), one per subject, each in its own file. A part may use what the others
set; whatever the object holds is set in the main class's `__init__`.

About 1,000 lines is where a file is worth splitting, if it has two subjects. One
subject in 1,200 lines is better than half a subject in two files.

## Spacing

- A blank line after every block (`if`, `for`, `with`, `try`, `def`), before what
  follows it.
- Variables set together stand together, with a blank line before and after.
- Two blank lines between top-level functions, one between methods.

```python
def cover_file(track: dict) -> pathlib.Path | None:
    """The kept cover for a song, or None."""
    root = covers_folder()
    name = f"{track['id']}.jpg"

    if not root.is_dir():
        return None

    path = root / name

    return path if path.exists() else None
```

## Names and comments

- Say what a thing is: `sung_until`, not `t2`. One letter is fine for a painter (`p`),
  a loop of three lines, or maths.
- A docstring is one to three lines: what it does, and the one thing that is not
  obvious. The long version, with what was measured, goes in `docs/notes/`, under the
  module's name.
- A comment says why, never what. If it says what, the names need work.

## State shared between files

A name that is ever given a new value is read and set through its module
(`tuning.PIX_BUDGET`), never by `from .tuning import PIX_BUDGET`: that takes a copy
which does not follow.

## What runs every frame

Drawing happens up to 240 times a second, so in `paintEvent`, `tick` and anything they
call:

- nothing from the disk, the network or another process;
- no fonts, metrics, gradients or pictures made anew when the last ones would do;
- a cache has a limit, counted in bytes for pictures, and is keyed by what the result
  depends on. Never by `id()`: a freed object's address is used again at once.

Slow work goes on a thread, and Python threads still share one lock: a loop that
holds it for 5 ms is a dropped frame.
