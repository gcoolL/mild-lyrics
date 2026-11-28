# `mild-lyrics/video_export.py`

## 2026-11-16 — lyric video export

After karaoke-video tools such as Kbp2video. Ctrl+E (Lyrics ▸ export a
lyric video) asks a size (1080p, 720p, vertical, square) and writes
`<artist> - <title>.mp4` where S saves .ttml files: the song's lyrics drawn
as the window draws them, in the current style and settings.

The video is drawn by a process of its own, so the live window is not
touched and a fault in a render cannot take the player down:

    python video_export.py --ttml SONG.ttml --out SONG.mp4 [--audio FILE]
        [--cover IMG] [--title T --artist A] [--size 1080p] [--fps 60]
        [--from S --to S] [--settings gui.json]

  * It starts the real `LyricsView` off screen on the fixture path
    (`--fixture`, `--no-persist`, CPU drawing), with the look read from the
    settings file given and everything that reaches outside forced off
    (`OFF`: Discord, updates, Spotify, tray, music video, plugins).
  * `time.monotonic` and `perf_counter` are replaced by a clock that moves
    1/fps a frame, so springs, fades and the scroll are paced by the video,
    not by how fast frames can be drawn. Each frame sets the song's place,
    calls `tick()` and `paint_onto` into a QImage, and writes the raw
    pixels to ffmpeg (h264, yuv420p, faststart; AAC when there is sound).
    Thirty frames are drawn and dropped first so nothing is mid-entrance.
  * The helper processes are switched off (`offload._off`): their start-up
    wait is timed on the faked clock and never ended (a fixed 90 s before
    frame one, measured).
  * The settings button is not drawn. The now-playing side is: it is the
    window's look.
  * Rows of JSON on stdout say `start`, `frame` k of n, then `done` or
    `error` with why; the window shows progress by tens. Ctrl+E again
    cancels and removes the half file.

Sound is only ever the song's own file on this computer: the own player's
file, or the copy the heard store kept. A song followed from another
player exports silent, and says so. A community sync is refused, as S
refuses to save one.

Measured here: 10 s of 1080p at 60 fps in 9.6 s all told (about 3 s of it
start-up), with the Spicy style and depth blur.

Not in this version: the music video or visualiser behind the lyrics
(they follow live sound), plugin renderers (plugins are not started), and
the GPU drawing path.

Tests: `tests/test_video_export.py` (21, with a real 3 s render read back
through ffprobe), `tests/test_video_export_ui.py` (11, a stand-in
exporter). No exported video has been watched by a person.

## 2026-11-21 — the music video behind

When Music video is on and the song's song-clock file is built (the file
whose seconds are the song's, `music_video.Store`), the export passes it
(`--video`, with its `.json` as `--video-info`). The exporter decodes it
with a second ffmpeg from the video's start, one frame per video frame at
`WIDE` across, and hands each frame to `MusicVideo.feed` at that frame's
song second. `feed` follows the window's own rules: no picture outside the
covered stretches, the picture before a cut held until the cut, the Video
cuts effect timed on the song's seconds. Frame one is held through the
lead-in frames. Nothing is looked up or fetched (`mv_step` is switched off).

Not exported with it: a video still being fetched, the head file alone, or a
whole video sought at its cuts (no ffmpeg) or a stream. The toast says the
export goes without it. The visualiser over the video still follows live
sound and is not drawn.

Found on the way: the `OFF` loop set every attribute of the same name, and
`w.lastfm` is the Last.fm client, not a flag. Replacing it with False made the
drawer's value text raise on every paint. Only bool attributes are set now.

Tests: `test_video_export.py` (25: a real render over a red-then-blue
song-clock file with a cut, read back at three moments).

## 2026-11-27 — speed, and the source credit

Frames were drawn and written one after the other: each 8 MB frame went into
a 64 KB pipe, so drawing waited while ffmpeg took it. A thread now feeds
ffmpeg (a queue of 3) while the next frame is drawn. With the amll style at
1080p60: drawing 14 ms a frame, x264 medium alone about 90 fps; 20 s of song
went from 20.6–24.4 s to 18.7–21.4 s (three A/B pairs, another player busy).
Drawing is now the limit, about 70 fps at best.

The TTML handed to the exporter loses the payload's `_` fields, so the
credit row fell back to "Spicy Lyrics" for an lrc.red sync (seen in
follow.log as a `credits` rebuild on the fixture). The window now writes
them (`export_credit`) to a JSON passed as `--credit`, merged into the
fixture's payload.

Still open: the exporter polls the live player and fetches its song before
the fixture lands, and writes to the same follow.log.

## 2026-11-27 — waiting for the music video

An export only takes a built song-clock file, and that file comes 7–50 s
into a song (follow.log: an export 23 s before the file was up went
without). Now, when a video was found for the song and its file is not
built yet (`_mv_coming`), the export is held (`_video_held`, checked each
second) and starts with the video once the file is there. It starts without
it when the song changes (never the next song's video), when the sound map
fails (`_mv_unmapped`), or after `VIDEO_WAIT` (180 s). Ctrl+E while held
cancels. Checked on a stand-in window (7 cases); not tried in the real app.

## 2026-11-27 — the music video made it slower than the song

Three costs, measured on 60 s of song with a 25 fps song-clock file (amll,
1080p60, another emulator and the player running):

  * The video was decoded at the export's 60 fps, so every frame came two or
    three times and each copy was a new picture: the wall was rebuilt 630 of
    630 frames (6.6 ms each). It is now decoded at the file's own fps and a
    frame is fed only when the song reaches it (`feed(None, pos)` between):
    268 of 630 rebuilds.
  * x264 `medium` alone did ~100 fps of these frames on all 16 threads; the
    preset is `veryfast` now (~190 fps; 50.9 dB against the raw frames,
    against medium's 53.5, and a smaller file).
  * Drawing is one thread. `run_parts` draws the song as parts in children of
    this script (`--part`), joins them with the concat demuxer (no
    re-encode) and puts the sound on once. A later part plays the 4 s before
    its start unseen (`--warm`) on the whole render's clock (`--skew`), and
    its video starts on the file's own frames (a half-frame offset showed as
    every other frame differing). Against a single render, the joins
    matched to encoding noise; the only differing frames were the glitch cut
    effect, which is random in any render. Two parts at most: four did no
    better, since drawing slows to about half when four run at once (8
    cores, 16 threads, shared memory, Qt's own scaling threads). One part
    under 30 s, under 8 cores, or at the minimal/low memory setting. A part
    reads its stdin and exits when the parent is gone (cancel kills the
    parent); the parts go in the window's temp folder (`--tmp`).

60 s: 58.6–62.5 s before (already with the writer thread), 35.3–35.5 s now.

## 2026-11-28: a player's lyrics and cover in the export

The export window is the player window with `--fixture`, which loads the file 0.7 s in and stops
the player reading then. In that 0.7 s the pump read the playing Spotify track and fetched its
cover, and nothing took it down: every export with no `--cover` was drawn over that song's cover.
And when the file did not parse (or did not exist), `on_lyrics` kept the lines it had, so the
playing song's lyrics were exported. Seen as three reds in `test_video_export.py`.

- A `--fixture` window never starts the pump (`LyricsView.__init__`).
- `main` reads and parses the file before the window opens, with an `error` row and exit 2 when it
  cannot; `render` also refuses lines that are not the fixture's.
