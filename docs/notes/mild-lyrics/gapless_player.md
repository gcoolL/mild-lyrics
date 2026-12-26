# gapless_player

## 2026-12-09: one output, songs written back to back

Gapless on two QMediaPlayers could not be exact: each opens its own output and is heard a
varying time after `play()`. With the 12-08 early start it left ~30 ms of both songs and up to
a 19 ms dip on files, and on streams (which start sooner from a paused 0:00) **both songs for
~0.21 s**: Easier to Run -> Faint -207 and -216 ms, Don't Stay -> Somewhere I Belong -209 ms,
recorded from the speakers and matched against the songs' own files.

`GaplessPlayer` stands where LocalPlayer's QMediaPlayer does (as `sing.SingPlayer` does), at
1x; `GaplessOut` where its QAudioOutput does. ffmpeg decodes each song to float32 stereo
(`_Decode`, its own process and two reader threads, at most AHEAD 2 s ahead of what is
written, topped up REFILL 0.5 s at a time). One QAudioSink is fed by `_Feed`, a TimeCritical
QThread ticking every 20 ms that keeps `ahead` (0.25 s, doubled up to 1 s when it was late)
queued. When a song's decoder is done, the song named by `set_next(url, vol)` is written
straight after its last sample. `advanced(url)` is emitted when that first sample is heard
(written minus queued). Files and streams alike: ffmpeg reads the stream relay's URL.

- **Rate.** The output runs at the first song's own rate (read from ffmpeg's report), and the
  songs after it are decoded to that rate. An album at one rate is joined bit for bit, and the
  system resamples the single stream, as it does Sing's 44.1 kHz. If the output refuses the
  rate, it falls back to 48 kHz with the song decoded again.
- **Position.** `position()` counts on from where the writer last marked it: the song heard,
  its second, and when. Each mark is steered (10% of an error under 50 ms) rather than jumped
  to, because the output reports in steps of its period. Measured residual 1.3-1.4 ms; seeks
  land in ~0.09 s against ~0.2 s with Qt.
- **Volume.** Volume is written into the samples, ramped over 30 ms within a song. At a join it
  steps exactly at the boundary to the next song's own level. User volume goes through the
  desktop mixer as before; the per-song cut lags by the queue (0.25 s).
- **Padding at a join.** YouTube's m4a marks the encoder's priming but not its end padding, so
  a song ends in a few ms of near-silence. 8 of 40 kept songs end in 5-22 ms of it; Easier to
  Run has 10 ms (to -57..-83 dB) and Don't Stay 20 ms. That is a hole in an album's unbroken
  join, there with any player. At a join, a run of whole quiet milliseconds (RMS under
  -45 dB) at the end of a song, and at the start of the next, is left out when it is at most
  TRIM_MOST 30 ms long. A song that really ends in silence has far more than that, and is kept.
  The next song's clock moves by what was cut from its start. The cuts are kept in
  `feed.trims`.
- **Ends.** No next song: EndOfMedia when the queue has drained. A stream that ends more than
  EARLY 5 s short of its length is not joined; the song ends, and LocalPlayer's "stream ended
  early" fetches it again. A next song still not decoded after NEXT_WAIT 3 s of silence is
  given up (`next_failed`).
- **Stop** frees the decoders; nothing is decoded again until play or seek.

**Threading.** `self.t.timeout.connect(self.tick)` would bind a slot of the QThread object,
which belongs to the GUI thread, so Qt queues every tick there. The writer then ran on the
window's thread, and `close()`'s `wait()` (blocking that thread) kept the quit from ever being
processed: the thread outlived the app, exit code 127. Now the tick is connected with
DirectConnection. Signals back to the GUI go to this object's own methods (`_crossed`,
`_ready`, `_gap` -> `gap`, `_next_bad` -> `next_failed`, ...), so LocalPlayer's handlers run on
the GUI thread. With the window's thread frozen in a GIL-holding loop for 0.4 s three times,
the speakers' tone stayed within 0.2 dB, recorded from a separate process.

**Measured** (tracks and harness in `what to remind myself of/perf/`):
- **Split 330 Hz tone (gap_a -> gap_b).** Written samples equal the uncut tone (max difference
  0.0). From the speakers: the level stays within -9.6..-9.4 dB across the join, with no gap.
  In the app (`gapless_on`, `gapless_on_ncs`): no gaps and no dips, the visualiser fed from the
  tap at 62-73 fps on both sides.
- **Their Meteora queue, streams (`meteora_*` cases, `analyse_ref.py`).** B's first sample
  lands exactly where A's sound ends. Easier to Run -> Faint -10.0 ms (the 10 ms of padding
  left out); Don't Stay -> Somewhere I Belong -22.0 ms (before the trim: 0.0 ms with the files'
  own 20 ms hole, a dip to -70 dB).
- **Cost against QMediaPlayer, same song.** 3.1% of a core against 1.8-2.2% (earlier runs
  4.7-5.9 against 3.3-5.3), plus ~8.5 MB for the ffmpeg process. Startup from a cold output:
  sound at 0.23 s against Qt's 0.30 s.

Tests: `tests/test_gapless_player.py` (13): trims, decoder exact across a split and from a
seek, a missing file, LocalPlayer's fit and join bookkeeping, and an end-to-end join at -60 dB
(skipped without ffmpeg or an output).

## 2026-12-09: the tap before the volume

The live tap sent what was written, after the volume and the per-song cut. Qt's
QAudioBufferOutput gets decoded audio before the output's volume, and the analyser reports
loudness, so the visualiser read quieter with the volume down on this player only. It now sends
the decoded samples before the gain, as SingPlayer's new tap does. The end-to-end test now
compares the tap with the file exactly from the first sample (it divided by the -60 dB volume
and skipped the ramp). Backup: `gapless_player.py.before-1209tap`.

## 2026-12-09: the volume is the output's

A volume change was written into the samples, so it was heard only once the queue ahead of it
(0.25 s, more after a late write) had played. Qt's QAudioSink applies `setVolume` to the sample
playing when it is called, not to what is queued. Measured on the laptop speakers with a
19.5 kHz tone at -40 dBFS, recorded by loopback. A 4 ms gap every 0.25 s placed each level step
in the stream: QAudioSink.setVolume landed at frame 96000 with 96000 heard and 108000 written.
(Qt's own player: QAudioOutput.setVolume landed ~100 ms after its position().)

So the writer keeps `R`, the output's level, and writes each song at `vol / R`. A change for
the song being heard or written scales R, and the levels of the songs queued after it, by the
same factor. It is heard at once on all of them, and a join still steps exactly to the next
song's own level at its first sample. A song not yet written only keeps its level. Mute is
the output's too. Levels are floored at VOL_FLOOR (-100 dB) where they come in, not where
they are scaled, so going to 0 and back keeps each queued song's own level. Changes reach the
writer through `set_volume`, which starts a 0 ms single-shot (`poke`) on its thread, not
through `send`. send() restarts the tick's timer, and a drag's stream of volumes would have
held the writing off.

Measured the same way through the player, old and new (`vol_players.py`, set at about 1.4 s
and 2.6 s): old +229 and +232 ms after position(); new +3 and -6 ms. The join still steps at B's
first sample (3997 ms, B's 4 ms quiet start trimmed). In the app (perf `gap_volume`, muted),
LocalPlayer.set_volume moved the writer's R from 0.512 to 0.125, the level asked for, before
the check 67 ms on. Tests: `VolumeTests` (4). The perf cases now mute by forcing
QAudioSink/QAudioOutput.setVolume to 0 and prove it by the highest volume an output was set to.
A 0 on the players' own volume no longer reaches the output, and the samples are written at
full level. Backup: `gapless_player.py.before-1209vol`.

## 2026-12-10: a sink stopped while suspended stayed alive

The user's player showed 1049 MB "own" after 5 hours. Of its 510 threads, 411 were Qt's
`QWASAPIAudioSinkStream`, with 11,469 handles. Every one was made within 1 s of a
`local-seek` in follow.log: about 45% of seeks, all at 1x on streams (this player). The
others were seeks while it played. Qt 6.12 on Windows: `stop()` on a *suspended*
QAudioSink leaves its stream thread running for good. Each costs ~0.5 MB private and ~28
handles (`sink_leak4.py`: 30 of 30 left, 1.0 s buffer at 44.1 kHz). A seek or song change
made while paused does exactly this (`_restart` -> `_open` -> `_close`). `reset()` (or
`resume()`) before `stop()` stops the leak. `_close` now resets a suspended sink first, so
nothing queued is heard. sing.SingPlayer's `_Feed._close` got the same change. voice.py
never suspends. On the real GaplessPlayer, 20 seeks while paused (zeros WAV, muted):
before, 16 threads left behind, still there after close(); after, none. The QMediaPlayer
path (rate != 1) and a sink stopped while active or idle do not leak. Tests: gapless and
sing, 20 pass (EndToEnd skipped: it plays at -60 dB). Backups:
`gapless_player.py.before-1210sinkleak`, `sing.py.before-1210sinkleak`.

The rest of that 1 GB, read from outside (VirtualQueryEx, read-only): CRT heap 521 MB,
pymalloc arenas ~124 MB, GPU write-combined 221 MB, other direct blocks ~200 MB (thread
stacks among them). Working set was ~560 MB. A warmed-up fresh player is ~470 MB, and 56
songs had played, so the rest fits the known ~5 MB a song (memory_mode.md). It was not
traced further.

## 2026-12-10: other speeds (the editor) and a finer clock

The editor's local playback now runs on this player (editor `LocalPlayer`, `ENGINE`;
editor setting "Audio engine", ffmpeg by default, Qt as before). Mild Lyrics still plays
it at 1x only and moves off it to change speed.

- **Speed.** `set_tempo(r, at_s=None)` (and `setPlaybackRate`) decodes again from
  there through ffmpeg's `rubberband` (pitch kept), or `atempo` chains where it is
  missing (`stretcher()`, asked of ffmpeg once; `prewarm()` asks on a thread). It is
  held like a seek. Song seconds per frame of sound are `tempo / rate`
  (`_Song.at_out`), in `_where`, the tap, `_at_end` and the trims.
- **Where a stretched onset lands**, measured offline with ffmpeg 9.0.1 (half level
  of 300 ms tones, from 0 or after -ss, 44.1 or 48 kHz): rubberband 28 ms x
  (tempo - 1) of song (-8 at 0.69x, -14 at 0.5x), atempo 16-20 ms early.
  `_Song.shift` moves the clock there. Through the tap the onsets then sit within
  +0.5 ms of the song time at 1, 0.69 and 0.5x.
- **Clock.** `position()` counts on with `perf_counter`; `time.monotonic` steps
  15.6 ms on Windows with this Python (3.11). `position_s()` is the unrounded one;
  `sounding()` is False while held. `durationChanged` is told as Qt's player tells it.
- **Start times** (muted, Realtek): resume 21 ms, play 44, seek while playing
  101, open+seek+play 183, a rendering swap ~120 (it seeks straight after the
  load). The first output a process opens takes ~650 ms to wake the device, once.
- Rubberband runs 9-15x real time here: ~7-11% of a core while slowed down.

## 2026-12-13: headphone sound (crossfeed, spatial)

Setting **Playback > Player > Headphone sound** (`home_space`: off, crossfeed,
spatial), asked for as "Dolby Atmos or something alike". Real Atmos is out: no
Atmos source reaches the app (YouTube's 140 is stereo AAC; the services that carry
Atmos are DRM'd), and ffmpeg decodes E-AC-3/TrueHD to the channel bed only, the
object renderer being Dolby's licensed code. This is the headphone-virtualizer
kind instead, from ffmpeg's built-in filters, so every build has it (the Linux one
here lacks `sofalizer`/libmysofa; `headphone` and `surround` need nothing):

- **crossfeed**: `crossfeed=strength=0.25`, added to the `-af` chain.
- **spatial**: `aresample=48000, aformat=stereo, apad=2048, surround=chl_out=5.1`,
  then `headphone=map=FL|FR|FC|LFE|BL|BR:hrir=multich:gain=18` with
  `hrtf/kemar-5.1-48k.wav` as a second input (12 channels: left/right ear per
  speaker; MIT KEMAR normal pinna, from /usr/share/libmysofa, see
  THIRD_PARTY_NOTICES), then `atrim=start_sample=2048`. A `-filter_complex` graph.
- **Measured** (clicks, pink noise; 44.1/48 kHz, from 0 and after -ss):
  `surround` holds back exactly 2048 samples (half its 4096 window), so the pad and
  trim put the click back within 0.3 ms (the HRIRs' own onset) at the same length.
  The HRIR set left it 19 dB down; gain 18 matches plain decoding's RMS (peaks
  ~+2 dB over it). ~36x real time. Output is 48 kHz whatever the song.
- 5.1 files are mixed to stereo first (the graph can't branch on layout).
- `_Feed.space`, passed to every `_Song.start`; `GaplessPlayer.set_space(mode)`
  decodes again from where it is (the "space" command, held like a seek), the
  song named next too. The editor never sets it.
- **LocalPlayer**: `space` makes `_gap_fits` true with Gapless off too, so a song
  goes onto this player for it; crossfade on, speed off 1x, Sing and casting keep
  the plain players and so no headphone sound (`Home.space_note()` toasts why when
  the setting is changed). `set_blend()` applies it.
- Test: `tests/test_gapless_player.py` SpaceTests (onset and length per mode).

## 2026-12-13 later: spatial redone (it "sounded really horrible")

On the user's headset. Measured on two loud fetched masters: the old chain hard
clipped (peaks +7 dBFS, 13k samples over full scale in 30 s), the raw KEMAR set
coloured it heavily (+11 dB at 2 kHz, -15 at 60 Hz, -17 at 16 kHz: the dummy's ear
canal, heard again through the listener's), and the `surround` upmix smeared it.
Now: no upmix (and so no 2048-sample hold to cut), two virtual speakers at +-30
degrees (`headphone=map=FL|FR`), HRIRs diffuse-field equalized (mean power of all
710 directions, both ears, 1/3-octave smoothed, clamped -12..+15 dB, minimum
phase, 1024 taps), gain -2 dB: peaks at plain decoding's, far fewer samples over
full scale than plain, ~4 dB lower RMS. Sound ~1 ms after the clock. File now
`hrtf/kemar-stereo-df-48k.wav` (the 5.1 one removed); backup `.before-1213spatial2`.

## 2026-12-13 later still: spatial as head-modelled crossfeed

The diffuse-field version "just sounds like lower-quality sound" (user). Plan 1,
picked by the user: keep the original, add some of the effect. Mixing the plain
sound with the virtual-speaker one combed (0.2 ms apart: -8 dB at 60 Hz, -12 dB
notches). Instead each side goes unfiltered to its own ear and, through KEMAR's
interaural transfer at 30 degrees (far/near ear, 1/3-octave magnitude, minimum
phase, ITD 0.25 ms; 10-25 dB down), at half strength to the other; both EQ'd by
1/|centre response| so centred sound is flat (+1.3/-1.9 dB). `headphone` takes
~5.8 dB off: gain 5.7 matches plain RMS within 0.1 dB on three fetched loud
masters; `alimiter` (limit -0.5 dBFS, latency compensated) stops the overs
(plain: 3-12k samples over full scale per minute; this: 0), costing 0.4-1 dB RMS
on dense metal. Onset exact, length same. File `hrtf/kemar-crossfeed-48k.wav`
(previous removed); backup `.before-1213spatial3`.

## 2026-12-15: the clock waits for the sound

The user: the editor's timeline "may jump sometimes, or it may sound off to the ear". Their follow.log, 186 starts: about 1 in 20 was 30+ ms ahead and took up to a second to settle. `_where()` said "sounding" as soon as samples were queued, not when the output took them, and the thread looks only every 20 ms.

- `_await_sound()` at every open and resume, and when the queue ran dry: nothing is "on" until the output has taken something since (`taken0`). Until then the thread looks every `START_MS` 3 ms, for at most `START_FOR` 1 s.
- The output takes whole blocks (1024 frames) and `_mark` steers to their mean, so the first mark takes half of the first block off (`_mark_heard`), never below the place the song was started at.

Recorded on a virtual PipeWire output, clock against sound (song and click track, old | new): worst in the first second after a start 12.9 | 4.9 ms. With every CPU core busy, 0.1-0.4 s after 45 seeks: 18 of 33 clicks over 5 ms, worst 21 | none of 36, worst 2.6 ms. At 0.5x and 0.69x about the same as before: medians within 6 ms, single clicks 10-21 ms, which is the stretcher's own scatter. Shared with Windows, not measured there.

## 2026-12-15: an output that dies is opened again

The user's video of the editor (local file, 0.72x): after a click on the strip the button said playing and the clock stood still for 8.6 s. Pause and play did nothing; the next click brought it back. It was encoded with AMD's AMF, so not filmed on the Linux laptop (Intel); Windows is assumed, not confirmed, and the cause on that machine was not seen.

How it can happen, from Qt 6.12.1's source (`qwindowsaudiosink.cpp`, `qaudio_platform_implementation_support_p.h`): an error on the sink's own thread drops its stream (`handleIOError`). The sink is then Stopped and its `bytesFree()` 0, so `_queued()` reads full and nothing is written again; `suspend()` and `resume()` do nothing without a stream. The writer only looked at `error()` in `_open`. Made to happen here (`sink.reset()` under the writer; the PipeWire node destroyed): the same freeze, the same cure.

- `_stuck()` at every tick while playing: the sink stopped by itself, or took nothing of what is queued for `STALLED` 1.5 s, or a local file's decoder gave nothing for `UNDECODED` 5 s. `_revive()` then starts again from `place`, the last second marked. Tries in a row wait longer each time (a Bluetooth output slow to start is not closed over and over); counted afresh after `STUCK_OVER` 5 s of sound.
- `_where()` gives `place` for a stopped sink: its queue reads full, which put the song back at the last seek.
- A seek while paused no longer opens an output and suspends it at once: it is let go of, and opened on play. The strip's click is pause, seek and play within a few ms, so every click did start, suspend, resume. That this is what set it off is a guess.
- Logged: `engine-stuck` (editor), `local-gap-stuck` (Mild Lyrics), with why, from where and the try. **Look for these in follow.log on Windows.**

Measured on a virtual PipeWire output: click to sound, medians of 80, old 111 and 99 ms, new 121 and 91. Play after a seek made while paused: 24 ms before, 42-62 now. Never reproduced by clicking on Linux (about 300 rounds of quick clicks, null sink and laptop speakers). sing.py's own writer has no such check. Tests: `StuckTests`. Backup `.before-1215stuck`.

## 2026-12-15: no output opens for a moment when a headset goes

The user's follow.log, 18:09:22: a Bluetooth headset dropped out while a stream played. The journal has the node going to `error`, then `pw_stream_connect failed` from us. `_stuck` saw the stopped sink within a tick and `_revive` opened another at once, on the device that had just gone (`dev` names it until LocalPlayer's `_outputs_changed`, 60 ms later). One failed open was `_bad`, an error of the song; LocalPlayer then threw its link away (local_player.md, same date).

- `_no_output()` instead of `_bad` wherever an open fails: the song keeps its place and its Playing state, tick tries again after 0.1 s, doubling to 1 s (`LOST_STEP`), and at once on `setDevice`. After `LOST_FOR` 10 s it is paused where it is; an output turning up later starts nothing. `_bad` is only for a song that does not decode.
- While lost, a named device no longer in `audioOutputs()` gives way to the default one.
- The drop to 48 kHz for an output that refuses the rate waits for the third failed try when that rate has opened before.
- `no_output` says "lost", "back", "gave up": `local-no-output` (Mild Lyrics) and `engine-no-output` (editor) in follow.log.

The enhancer's system-wide mode hit the same: its sink is restarted when the output changes or it is switched off. sing.py's writer had no check at all and got the same (`_reopen`); its clock stood still for good.

Measured on a private PipeWire (own XDG_RUNTIME_DIR and D-Bus, null sinks "headset" and "speaker", WirePlumber with its hardware monitors off), the headset's node destroyed under a playing song: sound on the other output again after 0.06-0.14 s, from where it was heard. Gapless, enhancer, headphone sound, Sing, system-wide on/off/switch, no output for 4 s and for 16 s. Qt's own player always came through it. Not tried: a real Bluetooth dropout, Windows, macOS. Tests: tests/test_device_switch.py. Backups `.before-1215device`.

## 2026-12-17: a headset in a call takes mono only

The user's G435, with Vesktop in a call: the Bluetooth headset goes into its call mode (HFP, one channel at 16 kHz). Qt gives it at most 1 channel and refuses a stereo QAudioSink ("QAudioFormat not supported by QAudioDevice" in the journal), so every open failed and the song was paused after `LOST_FOR`. The rate is not the trouble: 44.1 and 48 kHz are taken, PipeWire resamples.

- `sound_out.float_format`: stereo, or mono where stereo is refused and mono is not. The two channels are averaged as they are written, after the enhancer (`packed`); `_Feed.ch` is what the output has, for the byte counts. Used here, in sing.py and in the editor's scrub.py.
- Qt calls the headset in its two modes the same device (`==` is true, the channels differ), and a QAudioDevice keeps the channels it was asked for with. So `sound_out.fresh` looks it up again by id at each open, and LocalPlayer opens again when the channels change (local_player.md).

Measured on a private PipeWire, a null sink "hs" remade as mono 16 kHz under a playing song and back: old, nothing until the call was over; new, sound again after ~0.4 s, clock at 1.00x, stereo again after. Gapless, enhancer, Sing; the scrubber opened in mono. Not tried: the real headset, Windows, macOS. The editor's engine has no watch on the outputs: after a call it is stereo again from its next open. Tests: test_device_switch.py. Backups `.before-1217mono`.

## 2026-12-22: Exclusive mode on Linux: the song's rate, shared (pw_out)

PipeWire only lets a stream's own rate reach the card if that rate is in `default.clock.allowed-rates`, and on most systems that's 48 kHz alone. A stream with `node.force-rate = 0` forces its own rate on its output while it plays, whatever that list says. Measured on the card's own hw_params: 48 kHz without it, 44.1 kHz with it, and back to 48 kHz for the next stream. A second card in another driver group was left alone. Qt 6.12's native PipeWire backend sets a fixed list of properties and reads neither `PIPEWIRE_PROPS` nor `PULSE_PROP` (checked in libQt6Multimedia). Only its PulseAudio backend passes the property on, and that would mean the whole app on a different backend. So with this setting on, the gapless player writes to `pw_out.Sink`, which mimics the part of QAudioSink it uses, over `pw-cat --raw -P '{ node.force-rate = 0, application.process.id = <ours> }'`. The process id lets `out_delay` find the stream (measured live at 42.7 ms).

The sink feeds a pipe from a thread of its own, and pw-cat is never left waiting on input: while nothing is given (paused or dry), it gets up to two steps of silence. Writes are whole frames of at most PIPE_BUF, made only when the pipe has room, so each one is all in the pipe or none of it. That keeps the count exact: `segs` tells the song apart from silence in what's in the pipe, and the queue is the ring plus the song's part of the pipe. The pipe is sized just under 0.1 s, rounded down to a power of two because the kernel rounds up, and that part can't be taken back on a pause or seek. Volume under 1 goes into the samples; at 1, they're passed on untouched.

Songs are decoded at their own rate (`_rate_for_new` returns None). A next song of another rate isn't joined on: `_at_end` sets `switch_set`, the output plays out, waits `SWITCH_AFTER` (0.15 s) for pw-cat's own block, then `_switch_rate` opens it at the new rate. The end of playback waits the same way, or the last ~70 ms was cut. Same-rate songs still join with no gap. A crossfade needs matching rates, so between rates there's a short gap instead. On Linux without PipeWire or pw-cat, the setting says so and nothing changes.

## 2026-12-22: Exclusive mode on Windows (win_out)

Windows' shared mode mixes everything at the rate set for the device under Sound settings, and an app can't change that rate. The only way a song's own rate reaches the device is WASAPI exclusive mode. `win_out.Sink` opens a sounddevice (PortAudio) `RawOutputStream` with `WasapiSettings(exclusive=True)` at the song's rate. It tries float32, then int32, int24 and int16, and takes the first the device accepts; conversion is exact for 16- and 24-bit sound. The device is found by Qt's description among WASAPI's outputs, else WASAPI's default. Like `pw_out`, a thread writes only while the device's buffer has room, so a write never waits. The queue is the ring plus the song's part of that buffer, told apart from silence in `segs`.

Exclusive mode silences other apps, so the sink holds the device only while a song plays. `suspend()` gives back what the device still had of the song: the newest song bytes handed over, kept in `hist`, go to the front of the ring. Then the stream is aborted and closed. `resume()` opens it again; if another app took the device in between, the sink reads as stopped, the feed's `_stuck` reopens the output, and that falls back as below. Every frame plays once, in order, across a pause (test_win_out). Volume goes into the samples, because the Windows mixer doesn't touch exclusive streams.

Either system's sink that won't open (rate or format refused, device held, no WASAPI) leaves the feed on Qt's output, at the same rate, as without the setting. `native_failed` is logged as local-native-failed, and the setting reads "shared output, the device refused". Turning the setting off mid-song closes the device and Qt's output plays on from about the same place; both tests check this. Setup has an optional Windows group "native-rate-win" for sounddevice. Not yet run on a real Windows machine.

The setting is named **Exclusive mode** on both systems, as TIDAL names it. On Linux its value says "shared", because other apps are still heard. Each output module is imported only on its own system: pw_out needs fcntl and termios, which Windows doesn't have. The first sync to a Windows laptop showed that importing both left the gapless player unable to load at all. test_win_out now loads it with those modules hidden. On that laptop's Realtek speakers (WASAPI), a silent probe opened exclusive float32 at 44.1, 48, 88.2, 96 and 192 kHz. A shared stream was refused while the device was held and opened after a pause; reopening on play took ~60 ms (the first open of a run, ~430 ms).

### 2026-12-22: the device asks for its sound (win_out)

Clicking a lyric line sometimes stopped the song: the log showed "the output took nothing" after a seek. A silent probe on the laptop reproduced it without the app. With the sink writing whenever there was room (blocking mode), 1 in 36 opens stalled for good: `write_available` sat at 0 half a second in. The sink now uses PortAudio's callback: `_fill` hands over what the device asks for, silence where there's nothing. A watchdog opens the stream again if it ever stops asking for `STALL` (0.35 s), giving back what wasn't heard. Over 93 open/close cycles, the probe saw no stalls and the watchdog never fired. The queue now counts what was handed over and not heard yet, by each block's `outputBufferDacTime` against the stream's clock. On a pause the give-back is read at the abort itself, so at most a frame plays twice. Two locks: the callback takes only `_rl`, and abort and close, which wait for the callback's thread, are never called holding it.

While Exclusive mode holds the device on Windows, other apps play on unheard. So every media session that plays is paused: when a song starts by hand (`quiet_others`, through `SessionTransport.quiet_all`), and every 3 s while held (`exclusive_look`). Mild Lyrics' own session and its virtual devices are left alone. A session playing to a different device than the one held is paused too; Windows' media sessions don't say which device they use.

## 2026-12-22: the song key

`pitched`, `_sound`, `set_key`: key_shift.md.

## 2026-12-26: other speeds and keys through Bibby

`effects.stretcher`, `_Decode._pump`, `restretch`: [sound/bibby.md](sound/bibby.md). Rubber Band and atempo stay as the other choice, and where Bibby does not run. In Bibby, headphone sound comes before the stretch rather than after it.
