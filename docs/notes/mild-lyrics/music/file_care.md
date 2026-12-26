# file_care.py

## 2026-12-22: details edited, copies and moved files found

**Edit details…** (right-click a song on this computer): title, artist, album, cover. The window lists old and new for each field before anything is saved. Fields start as the names on screen, which may be what the song was identified as; the file's own are the "old".

`write` works on a copy beside the file, reads it back (fields and length), then puts it in the file's place. Any failure leaves the file as it was. Every other tag stays, ID3v2.3 stays 2.3, a back cover stays. MP3, WAV, AIFF, M4A, FLAC, Ogg and Opus; others are refused. An artist is written as one string: splitting at commas breaks "Tyler, The Creator".

A row edited by hand is marked `hand`, so what `local_identify` found no longer stands over it. `read_tags` gives a changed cover another file name, since pictures are cached by address. Playlist and liked entries of that file follow (`recard`). A Sing split and a seek-bar waveform are kept by the file's size and time, so they are made again after an edit.

**Tidy local music** (Settings ▸ Playback ▸ Library): two lists, no deleting.
- More than once: the same title and first artist, within 2.5 s in length. "(Live)" is another song.
- File moved: playlist and liked entries whose file is gone. Matched by file name, else title and artist, near in length; of several, the one with most of the old path in common. A folder that cannot be reached at all (an unplugged disk) is said, and not ticked.

Tests: test_file_care.py.

### Exact copies

One file under two names (a WAV copied to a name ending in .mp3) shows once in On this computer (`once`), as the name that says what it really is. Compared by size, then the start, middle and end, on the scan's thread; both stay in Tidy. Copies in another format or encode still show apart. Tidy had also left out songs with no artist: they are compared by title and a length within 0.1 s.
