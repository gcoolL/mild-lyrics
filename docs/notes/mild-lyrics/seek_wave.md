# `mild-lyrics/seek_wave.py`

## 2026-11-15 — the seek bar as a waveform

Home ▸ Layout ▸ Waveform seek bar (`home_seek_wave`, on by default). When
Mild Lyrics plays a song from a file on disk, the progress bar in the lyrics
view, the home page's bottom bar and its toolbar is the song's loudness as
bars, the played part bright. The thin 3 px line under the toolbar's song
card stays a line.

Only files: your own music, and a stream once the heard store holds it
(`LocalPlayer._heard_file`), so the first listen of a stream shows the plain
bar. Spotify and other players always do, as does Memory use minimal (the
bars need numpy) and the editor's own file.

`Waves.get(path)` answers from memory, else reads `home/waves/<hash>.wave`
(240 bytes, named by path, size and mtime), else decodes on one worker thread
with `audio_analysis.decode` at 8 kHz and takes RMS per slice against the
98th percentile, so one loud hit does not flatten the rest. The cache is
listed in `caches.py` as "Seek bar waveforms". `LyricsView.seek_wave` looks
for the file at most once a second per song.

`paint` draws one bar every 3 px, each the loudest reading under it: up from
the bar in the lyrics view, mirrored about it on the home page.

Checked on a generated tone (quiet, loud, silent, ramp) and in offscreen
snapshots of all three places. Not seen at 240 Hz; about 130 `fillRect`s a
frame in the lyrics view, to be measured if the panel column shows it.
