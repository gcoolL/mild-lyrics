# `mild-lyrics/music/library_io.py`

## 2026-11-15 — playlists in from a file, and a backup

Home ▸ Import and backup has three buttons.

**Import a playlist** reads an M3U/M3U8, or a CSV with a title and an artist
column: Exportify's and TuneMyMusic's headers are known, so album, length,
ISRC and the Spotify track URI come along when the file has them. A CSV with
a playlist column becomes one playlist per name. Each is saved as a playlist
of Mild Lyrics' own (`Library.create`), with Undo on the note.

Nothing is looked up at import. A row is a name and an artist, which is what
a stream is resolved from when it is played; an ISRC or Spotify id on the row
makes that exact. An M3U line that is an audio file on this computer stays a
file; one that is missing is kept by its `#EXTINF` name; web links, radio
streams and non-audio files are skipped. Covers are missing until a song has
been played.

**Back up** writes one zip, where you say: `gui.json`, `library.json`,
`plays.jsonl`, `player.json`, `interface.json`, `editor.json`,
`review.json`. Left out: the Genius token (taken out of the copied
`gui.json`), `lastfm.json` (a signed-in session), `listen-resume.json` (a
room's secret), plugins and their data, and every cache. The zip is built
beside its place and renamed.

**Restore a backup** asks first. Each file is written whole, then replaces
the old one; what was there goes to `before-restore-<date>/` in the config
folder. This computer's Genius token is kept. Mild Lyrics then closes, with
its writing switched off first (`no_persist`, the library, the log, the
player saver), because what it holds in memory is the old state and would be
written over the restored files on the way out.

Tested: the readers on made-up files (UTF-8 with BOM, UTF-16, `;` artists,
bad ISRCs, a file with no usable columns), a round trip in a temp folder
(library and log byte-identical, no token or session in the zip), and all
three driven in the offscreen window against a temp config folder. Not run
against real exports from either site.
