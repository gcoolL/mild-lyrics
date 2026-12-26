# out_delay.py

## Why — 2026-11-05

Qt 6.12's FFmpeg renderer (`qffmpegaudiorenderer.cpp`) takes only its own
QAudioSink buffer (`bufferSize - bytesFree`) off the position it reports. The
PipeWire backend calls `pw_stream_get_time_n` for xrun detection only (and has
that switched off), so the graph quantum and the device's ALSA buffer are
never counted: `QMediaPlayer.position()` is ahead of the sound by them.

Words timed in the editor against a local file were stamped late by that much,
and played back on the same clock they looked right, so the error only showed
elsewhere: the AMLL beta editor (HTMLMediaElement time, which subtracts the
output latency) showed them behind. The AMLL TTML Tool has the same fault as
we had (it counts samples its AudioWorklet has pulled).

## How

- `pw-dump`: this process's `Stream/Output/Audio` nodes (by
  `application.process.id`), their `Latency` param, direction Input: the
  downstream latency as quantum multiples + samples + ns. It includes any
  filter between the stream and the device.
- The quantum is the driver's live one from `pw-top -b -n 2` (the first sample
  is empty); the `settings` metadata (`clock.force-quantum`, `clock.quantum`,
  `clock.rate`) when the driver is idle.
- Read on a thread at most every 10 s, only while asked; `delay()` never waits.
  Not Linux, no PipeWire, no stream yet, or past 0.5 s: 0.
- Applied while playing only, scaled by the playback rate in the editor; never
  back before the point the clock last held at (a seek, a resume, a stall), so
  a seek holds for the delay instead of stepping back. Paused positions are
  Qt's.
- Editor `LocalPlayer.position()` (its own state keeps file time:
  `_file_pos()`), Mild Lyrics `LocalPlayer.reading()`. The editor linked to
  Mild Lyrics gets it through the reading.
- Setting `out_delay` auto/off in both; auto's note shows the reading.

## Checked

Their G435 output at quantum 1024 / 48 kHz: Latency = 1 quantum + 512 samples
(the ALSA headroom) = 32 ms, read from the running player's stream. Offscreen
on a fake 32 ms: holds at a seek for 32 ms then runs 32 ms behind the file,
16 ms at 0.5x, unshifted when paused or off. Not yet checked: by ear against
the beta editor; a Bluetooth or filter-chain output; Windows (WASAPI has the
same question, left at 0 until measured). The headset's own radio latency is
invisible to every program and not counted.

## The stretcher — 2026-11-05

At any rate but 1, Qt (pitch compensation, on by default) runs the audio
through Signalsmith Stretch `presetDefault` (0.12 s window) in
`qffmpegaudioframeconverter.cpp` and labels its output with the input frames'
times: the position is ahead by half a window of input plus half a window of
output, 0.06 * (1 + rate) song seconds. At 1 the stretcher is bypassed. Taps at
0.5x landed late against the spectrogram (which is not stretched) while 1x
was right.

Measured offline (scratch `lat.cpp`, the vendored header called as Qt calls
it, 1152-frame chunks, 44.1 kHz): the half-level point of a sine or noise
onset comes out at +88.9/+90.9 ms at 0.5x, +104/+105.5 at 0.75x, +113 at 0.9x,
+132 at 1.25x, against 90/105/114/135 from the formula. `stretch()` adds it in
the editor's `position()` while Qt reports pitch compensation; the setting's
off turns it off too. Mild Lyrics' own player always plays at 1.

Confirmed by ear the same day: taps at 1x and below land on the spectrogram.

## 2026-11-26: lossless files read later

Words in the editor showed after the voice on a fetched WAV. The same
null-sink bench (Qt position minus the sound reaching the sink, median):

| source | from play | after a seek |
|---|---|---|
| WAV 44.1k | −6 ms | −7 ms |
| WAV 48k | +3 ms | +2 ms |
| FLAC | −6 ms | −9 ms |
| m4a (AAC) | +28 ms | +40 ms |
| MP3 | +22 ms | +34 ms |
| Opus | +17 ms | +39 ms |

The output delay was tuned on lossy sources, where Qt leads. Lossless ones
have no such lead, so taking the full delay off put the words ~30 ms late,
and every editor fetch is a WAV. `for_source()` takes `LOSSLESS_GAP` (30 ms)
less off for lossless extensions, in both players. Unconfirmed by ear.

## 2026-11-27: the editor's share takes the own-player offset

A document shared from the editor while the editor's own audio played was
drawn under the followed player's standing offset (`spotify@<output>`, 0),
not the one set for our own player on that output (`mild lyrics@<output>`,
−0.15 on the G435). The same file pushed under Spotify's clock looked right
because Spotify reads ~140 ms ahead of its sound, about that same lead.
`track_offset()` now returns `editor_offset()` while `_editor_drives()`.
Display only: the editor's saved times and its own preview are unchanged.

## 2026-12-09: set by hand, per output (editor only)

Auto reads PipeWire and nothing else: on Windows it is 0, and no system
reports a Bluetooth headset's radio and codec (often 150–250 ms). So the
editor's local playback ran ahead of the sound by all of that: taps stamped
late, the preview lit words before they were heard.

- Settings ▸ Timing ▸ Extra output delay (`out_delay_ms`, −100..800 ms) is
  added to auto, scaled by the rate like it, in `LocalPlayer.position()`. It
  still applies with Output delay off.
- Kept per output, by Qt's device description, in `out_delay_by` {name: ms}.
  `out_delay_ms` is only the entry of the output in use: `Editor._hand_sync`
  (on every `set_source`) writes it, so both settings windows show the right
  one; `_hand_keep` files a change under that output. A new output starts at
  0. Qt keeps the device a player opened (see local_player's
  `_outputs_changed`), so the name is read once per `LocalPlayer`.
- Not in Mild Lyrics: its own per-output offsets cover its player. The
  editor's shared position now has this taken off too, as auto's already was.
- Calibrate…: under the slider in the drawer (beside it the row outgrew the
  drawer and the page scrolled sideways), beside the box in the classic
  dialogue. `editor/calibrate.py`, docs/notes/editor/audio/calibrate.md.

Checked offscreen, muted (QAudioOutput forced muted at volume 0): the
arithmetic at 1x and 0.5x, the per-output table, both settings windows, the
click track playing. Not yet checked by ear.

## 2026-12-10: Windows, lossy files and slow rates (editor)

The waveform felt early while timing No Pole (a YouTube m4a, mostly at
0.69x), with the output calibrated (65 ms on the G435 Wireless). Measured
on the laptop's Realtek speakers by WASAPI loopback from another process,
against the editor's own `LocalPlayer` (hand delay off). QPC put both on one
clock. The harness is in `what to remind myself of/latency/` (lat_rec.py
records, lat_play2.py plays, lat_an.py reads).

- Qt's decoded buffers are labelled right for m4a and WAV alike
  (QAudioBufferOutput against an ffmpeg decode: 0.0 ms median). The lead
  comes later, in the renderer.
- At 1x, an m4a reads 34-38 ms further ahead than the same clicks as WAV,
  and No Pole's m4a +118 ms against +85-88 for Mild Lyrics' GaplessPlayer
  (ffmpeg) on the same file. On WAV clicks the two engines agree (+83/+86).
  The Linux table above found the same size of lead.
- The lead grows as the rate drops: ~41-46 ms at 0.69x, 58 at 0.5x, about
  LOSSLESS_GAP / rate. `lossy_lead()` adds that in the editor however small
  auto is. Before, it only came out of auto's PipeWire reading, which is 0
  on Windows, and Calibrate's click track is a WAV, so the hand delay
  never held it either. Linux at 1x is unchanged
  (`for_source(".wav", auto)` + lossy_lead = auto when auto >= 30 ms).
- The stretcher correction was too big on Windows by 84 ms x (1 - rate):
  17 ms at 0.8x, 26 at 0.69x, 42 at 0.5x. Clicks and sustained 300 ms tones
  gave the same numbers, so it is not click smearing. `STRETCH_SLACK`
  applies on Windows only; Linux keeps the by-ear-confirmed formula.
  Above 1x it is extrapolated, not measured.
- Residual on every recorded case after both, taking each run's 1x WAV as the
  calibration: -3..+8 ms (before: m4a +34..+38 early at 1x, slow WAVs up to
  42 ms late, slow m4a +16..+21 early).
- Mild Lyrics' own player is unchanged. Its files play through
  GaplessPlayer, which has no such lead.

Dropouts ("grain"/"cuts out", at 1x too): one 40 ms hole of digital
silence in the loopback during ~45 s of Qt-played music (render side: the
stream gave the engine nothing in time). None in a further 90 s of Qt and
90 s of GaplessPlayer. That is too few to blame either engine.

## 2026-12-10 (later): the editor on ffmpeg

The editor now plays local files through gapless_player by default (setting
"Audio engine"). That player's clock is where its sound leaves Qt's output, so
`lossy_lead` and `stretch` apply only on the Qt engine. On ffmpeg only
`(auto + hand) * rate` is taken off, with auto in full: the 30 ms lossless
adjustment is a Qt-player thing. Recorded both engines on the Realtek speakers
against each one's own 1x WAV clicks (the calibration's stand-in):
- Qt, with the corrections above: m4a +5 (song and clicks), 0.69x +0..+2, 0.5x +1.
- ffmpeg: No Pole m4a +5, 0.69x -0..+3, 0.5x +4; m4a clicks +12 (44.1 kHz into a
  48 kHz device, and AAC's softened click edge; the song shows +5).
A hand delay calibrated on one engine carries to the other within ~5 ms
(WAV clicks: +82 Qt, +86 ffmpeg, at the loopback point).
Dropouts: none on ffmpeg in ~2 min. One 52 ms hole on Qt coincided with a 55 ms
stall and discontinuities in the recorder, so it may be the recorder's own.

## 2026-12-11: where the editor's playhead stops on a pause

User: paused, the playhead sat behind the last sound heard. The pause froze it a
full output delay (file - (auto + hand) x rate) behind the clock, as though the
sound stopped there; but most of what is past the clock still plays out.
Recorded on the Realtek (hand off), matching the sound to the song at 1x:
- ffmpeg: its clock stops 34-38 ms past the last sound out (that much waits in
  Qt's output and plays first on resume, which picks up within ~7 ms). Sound
  runs 75-79 ms past the pause call (at loopback). With a 65 ms delay the old
  playhead was ~30 ms behind.
- Qt: sound runs 130-180 ms past the call; paused playhead 70-110 ms behind the
  last sound with hand off, so ~140-180 ms with 65 ms. Not changed (fallback).
Fix (editor player, ffmpeg engine, Windows): paused lag = min(delay, PAUSE_HELD
x rate), PAUSE_HELD 0.036. The playhead steps ~55 ms forward at the press (1x)
to where the sound will end; the resume floor holds it there ~60 ms until the
sound is back, never stepping back (checked muted). Only the Realtek measured.

## 2026-12-11 (later): two skips ahead

User: the playhead sometimes skipped slightly ahead. The live editor's follow log
(follow-sent) showed both:
- Every seek while playing: held at target - 65 ms, then +65 ms to the target
  when the sound started. The seek reaches gapless_player as int(ms), so its
  clock sat up to 1 ms below the floor and `floor <= p` failed: p - d was shown.
  Fixed: floor applies within 2 ms (ffmpeg branch of position()).
- Every pause: the PAUSE_HELD step came in two parts (+21 ms at the press, ~+25
  when the engine's own stop arrived). Now it glides: for GLIDE 0.3 s after a
  pause, position() runs on from the press at the song's rate, up to where the
  sound stops (`gliding()`); the frame loop runs at full rate meanwhile
  (app._moving, frame_pos with the draw-ahead lag).
Checked muted (playhead sampled every ~1 ms, 65 ms delay, 1x and 0.69x): seeks
hold exactly at the target, nothing skips over 1 ms; a pause runs on 57 ms (1x)
/ 31 ms (0.69x), steps at most 2 ms; no step back anywhere.

## 2026-12-15: read sooner, eased in, and half a block more

Measured with a silent file on the laptop's speakers against the driver's own figure (`/proc/asound/.../status`, `delay`):

- **Half a block.** PipeWire's Latency is from the start of a block; gapless_player's clock runs through its middle. At quantum 1024 the editor was 10-11 ms ahead of the driver. `delay(blocks=True)` adds half the quantum; only the editor's ffmpeg branch asks for it. Now within 0.5 ms (p5-p95 -1.7..+3.5). Mild Lyrics' own player still asks without: the user has an offset set by hand for it.
- **The first play.** The first reading came before the stream existed and said 0, kept for 10 s: 33-46 ms ahead, then one step. Now `playing_to(device)` reads the output itself when it is chosen (its Latency at the set quantum), a stream counts only once it runs and is linked, and until one was read ("exact") it is read again every second.
- **Which stream.** The one linked to the song's output first; a voice call's is no longer counted.
- **Eased.** A changed reading is taken up over `EASE` 0.5 s, or at once if nobody asked for `UNSEEN` 0.5 s. Each kind of clock (`blocks` or not) has its own easing.

Not measured: Bluetooth and the G435 (the radio is invisible to software: Calibrate), and any quantum but 1024.

## 2026-12-26: a scrub's smaller blocks

The editor's scrub has PipeWire take 256 frames at once, and the whole graph follows while it is open. A reading then is not what the song has: `hold` puts readings off, and one that came in all the same is taken again as the scrub closes. `at_block` is the delay of a stream with blocks of another size, from the song's own reading. See [scrub.md](../../editor/audio/scrub.md).
