# enhancer.py: the Stereo Enhancer's sound

2026-12-13 (Linux). Build step 1 of the Stereo Enhancer plan (MusicBee's "Equaliser and DSP effects" is the model). This note covers the DSP chain and its tests only: there is no UI, and nothing is wired into a player yet.

## What it is
`Chain(rate).process(float32[n,2])` runs this chain:
1. preamp
2. 10- or 15-band graphic EQ (RBJ peaking, Q 1.41 / 2.15, ±12 dB)
3. Bass (low shelf at 100 Hz) and its harmonics ("virtual bass")
4. Clarity (high shelf at 6 kHz) and its exciter
5. Loudness compressor (RMS 50 ms, gain eased 120 ms)
6. Stereo width (mid/side)
7. Room (made-up IR: room / plate / hall)
8. Plugin stages (callables; a stage that raises, or returns the wrong shape or NaN, is passed over)
9. A limiter that is always on (128-frame look-ahead, ceiling 0.98)

Crossfeed and spatial are **not** here. Headphone sound (`home_space`, gapless_player `_space`) already does them in ffmpeg, before this chain.

- **Latency** is constant: `LATENCY = BLOCK (512) + LOOK (128)` = 13.3 ms at 48 kHz. The chain works in 512-frame blocks inside; the room is why. The player's clock must take `latency()` off.
- **Flat is exact:** bands at 0 dB are left out, and the limiter at rest copies the frames as they are, so the output is the input LATENCY frames later (tested to 1e-6).
- **Changes are faded in:** filters cross-fade from old to new over 30 ms (`_Fade`), and plain numbers glide (`_Glide`). A new room fades in from silence over 120 ms.
- **Room:** uniform overlap-save in two parts. The first 4096 frames use 512-frame partitions; the rest use 4096-frame ones. The tail of a big block is computed once that whole block is in, and it is due one block later, so it adds no latency. It matches a direct convolution to about 2e-7.
- **`ffmpeg_af(state)`:** the same chain as an ffmpeg graph, for cast and export. It has no plugin stages, and it has the room only when given an IR wav. The levels agree with the numpy chain within 1 dB at 60/250/1k/4k Hz (tested).
- **Presets:** built-in `PRESETS`. The user's own are kept in `fx_presets.json` at a path the caller gives (the GUI's config folder). `State.clean()` clamps everything, so a hand-edited file cannot blow up the chain.

## Measured (i7-1255U, 10 s of noise, 2048-frame writes)
| settings | % of one core |
|---|---|
| flat | 0.8 |
| EQ + bass + clarity | 1.9 |
| room / plate / hall | 1.7 / 2.1 / 3.2 |
| everything on, hall | 8.2 |

The hall cost 24.5% with 512-frame partitions all the way through; the two-part split brought it down to 3.2%. A bug from that change was caught by the test: `_Ols` kept a view of the caller's reused buffer as `prev`, and the output came out as noise. It now copies.

## Depends on
scipy (`signal`, `ndimage`, `io.wavfile`) and ffmpeg. mild-setup.py now has an optional **"enhancer"** group (numpy, scipy), so after an update the app offers it under Settings ▸ Updates ▸ Missing features. `usable()` points there. doctor.py has `check_enhancer` (scipy, ffmpeg, and whether this ffmpeg's `afir` has `irnorm`, 6.1+).

## Steps 2-8 (2026-12-13, same day; all built)
**One engine (gapless_player / local_player).** While `fx_on` is set (or Headphone sound is on: `_engine()`), every song goes onto the gapless player: crossfade, speed and gapless all on one output.
- `_Feed` runs the chain at write time, after the song's level and before the sink volume. The clock takes `chain.latency()` off. At the end, LATENCY frames of silence flush the tail out before "done".
- Crossfade in one output: `set_next(url, vol, fade, cut, skip)`. The writer starts the fade so it ends where the old song is cut, mixes with equal-power cos/sin curves, and hands over halfway. `fade` is wall-clock seconds of sound; `cut` and `skip` are song seconds.
- A change while on goes in at the next write (`fx_next`), faded. Turning it on or off reopens the output where it was (`"fx"` command).
- scipy takes 1.26-3 s to import, so it is prewarmed on its own thread. The writer opens an output with a chain only once `enhancer.ready()` is true.
- Tests: `EnhancerTests`, `CrossfadeTests` in tests/test_gapless_player.py.

**UI.**
- `fx_control.Fx` holds the settings (`fx_on fx_state fx_preset fx_rules fx_songs fx_auto fx_video fx_system`, in HP.DEFAULTS; `HP.clean` now keeps dict/list defaults as they are). It also does presets (`<config>/fx_presets.json`), rules (a song's own preset, then genre, then artist) and `push()`.
- Where it is reached:
  - `fx_popup.py`: the popover, from the toolbar's `eq` button, the compact bar, the lyrics view's controls row (`fx` between Queue and Volume), a right-click on the volume, and Ctrl+Shift+E.
  - `sound_page.py`: the Sound sidebar page.
  - Shift+E toggles it. While another device plays through Connect, Shift+E toggles that device's enhancer.
  - Settings ▸ Playback ▸ Player ▸ "Stereo Enhancer" opens the page; it is found by searching eq, equaliser, bass, reverb and the like.
- `local_player.read_tags` now reads the genre (TAGS_VERSION 4: a one-off re-read of tags) for the genre rules.

**Sing.** `sing._Feed` runs its own Chain after the vocal is turned down. The clock takes the delay off. If scipy comes in after the output opened, it reopens where it is, with the chain. Test: `test_enhancer_runs_after_the_vocal_and_its_delay_is_off_the_clock`.

**Cast.**
- `cast.render_fx` renders the song through `enhancer.ffmpeg_graph` to a FLAC in a temp folder: 3-5 s for a 4-minute song, on the cast worker. It is cached by song and settings, and the last 6 are kept. The device is served that FLAC, so it can seek as in any file.
- A change mid-song renders again and loads at the current place. A drag makes at most two renders.
- Test: tests/test_cast_fx.py, with a fake device and the real LAN server.

**ffmpeg graph.**
- `ffmpeg_graph(state, rate, workdir, audio_in, ir_index)` returns (extra inputs, filter_complex). It writes the room IR as a wav and reads it as its own input. ffmpeg's `afir` needs `irnorm=-1`: it normalises by default, and its `dry`/`wet` are input and output *gains*, not a mix (`dry=0` was silence).
- The room is matched against the chain within 0.5 dB (test).
- An ffmpeg without `irnorm` (older than 6.1) leaves the room out (`afir_ok`).

**Lyric videos.** `video_export.py --fx <json>` runs the sound through the graph. The Sound page's "Lyric videos carry these settings" switch (`fx_video`, off by default) makes the GUI pass it.

**Connect and phone remote.**
- Connect: the state carries `fx` ({on, p}), and there is a `cmd` `fx` (x 1/0, p a preset name).
- Phone remote: the key is `eq`, because `fx` there is the lyrics' effects. The state carries `eq` and the command is `eq`. server/worker/worker.js has a new `teq` tab button, shown only when the state has `eq`. **The worker is not deployed**; publish it with its usual wrangler/publish.py step when ready.

**Plugins (API 8).**
- Permission `audio_effect` and `api.audio_effect(fn, latency)`. The host and the plugin talk over a socketpair: on POSIX it is handed with `pass_fds`, and on Windows with `socket.share()` after Popen. The runner adopts it before the guards go up.
- `fn(block, rate)` gets an interleaved `array('f')`. There is no numpy, because the sandbox refuses native code.
- `plugins._Stage` is the chain's stage (through `enhancer.STAGE_SOURCE`). Each block must come back within half its own time, or it passes by untouched and is counted.
- A bug found under load: after a miss, `_answer` with a deadline of "now" never read the socket, so every later block was passed by too. It now always makes at least one non-blocking read.
- The Sound page has a "Plugin effects" card (one switch per plugin, showing how many blocks it missed). docs/plugins/README.md has an "An audio effect (API 8)" section.
- Test: tests/test_plugin_effect_e2e.py (real sandboxed processes: flip, too slow, raises, no permission).

**System-wide (Linux): `enhancer_pw.py`.**
- A child `pipewire -c <conf>` with a filter-chain sink, "Mild Lyrics Stereo Enhancer" (`node.name mild_lyrics_enhancer`), made the default output. Its output targets the old default.
- The graph is explicitly two-channel: preamp (`linear`), bq_peaking bands, low and high shelves, width through two `mixer`s, the room as a `convolver` a side with a dry/wet `mixer`, and `clamp` at 0.98.
- No compressor, harmonics or exciter: there is no builtin for them, and no LADSPA here.
- Knob changes go through `pw-cli set-param <id> Props`. A change of band count or room restarts the child.
- The child dies with the app (PDEATHSIG). On close, `Fx.quit()` stops it and sets the old default back.
- While it is on, the in-app chain is off, so nothing is processed twice.
- Switch: the Sound page, Linux only (`fx_system`).
- Tests: tests/test_enhancer_pw.py; the live part runs only with `MILD_PW_TEST=1`. It was run here without making the sink the default. **Not yet tried:** making it the default and putting the old one back (it would move this machine's sound), and hearing it.

## The freeze (12-13, reported: "settings that made it lag really badly")
The settings were not the cause. Measured on an i7-1255U:
- the chain with everything maxed, at 11-15% of one core
- a drag step at 1.2 ms
- UI timer lateness while playing maxed: the same as with the enhancer off

stalls.log showed it. In each of the user's three launches, the first draw of the Sound page or popover called `enhancer.response()` for the EQ curve, and that ran `from scipy import signal` **on the window's thread**. The window then did not answer for 2.5-4.4 s; the prewarm thread only waited on the import lock.

Fixes:
- `response()` is now plain numpy: within 1e-10 dB of `sosfreqz`, and 0.15 ms instead of 1.2.
- Test: `WindowThreadTest`, run with scipy made unimportable.
- First Sound page 28 ms, first popover 7 ms.
- `gapless_player.prewarm()` now starts its thread once; it had started one on every slider step.

**Still open: stream seeks.**
- Streams now go through ffmpeg too. Each start or seek of a streamed song is a new ffmpeg on the relay, and stream_relay keeps nothing, so that is two upstream round trips: 0.45-0.71 s in the user's session (local-stall and local-seek-heard), against a 0.05 s median before. ffmpeg's own share is about 70 ms.
- **Fixed the same day:** stream_relay keeps each song's bytes on disk.
  - How it works: one download a song, steered to where the player reads (a read more than `NEAR`, 1 MB, past the download moves it), then on to the end and back for any gap. The last `CACHE_KEEP` (6) songs are kept in a `mild-relay-*` temp folder, removed at exit; a crashed run's are removed a day on. A song nobody reads for `IDLE` (15 s) stops downloading and goes on if asked again.
  - What stays as it was:
    - A stale link's 403 still reaches the player as a status, because a read waits for its first byte before answering.
    - An upstream that ignores ranges, first asked mid-file, is piped as before.
    - `CACHE = False` gives the old path.
  - A bug the test found: a buffered reader read ahead into the sparse file's holes and later served those zeros as the song. Reads are unbuffered now.
  - Measured with a fake upstream answering in 0.3 s (players.py in the scratchpad; numbers in tests/test_stream_relay.py):

    | | start | a seek | upstream asks |
    |---|---|---|---|
    | Qt player, before | ~985 ms | ~350 ms | 7 |
    | Qt player, now | ~670 ms | ~50 ms | 3 |
    | gapless (enhancer on), before | ~1060 ms | ~1360 ms | 19 |
    | gapless (enhancer on), now | ~790 ms | 130-220 ms | 3 |

  - Test: tests/test_stream_relay.py (8 tests).
  - Backup: stream_relay.py.before-1213fx. Shared code, so it goes to Windows too.
  - Not about the relay: destroying a QMediaPlayer mid-stream from Python hangs inside Qt whatever server it reads (the app never does it; it clears the source).

## "Audio cutting out a bit" (12-13, after the relay cache)
Measured, not guessed:
- System-wide: clean. pw-top showed ERR 0 over a minute, the filter's data thread is RR 20, and a minute of the headset's own output had no zero runs (its 12 quiet spots fade in and out: the music).
- The cuts were the enhancer's engine (gapless_player), from the whole of follow.log:

  | | seek silence, median | 1 in 10 over | song starts quiet > 0.65 s |
  |---|---|---|---|
  | enhancer off (Qt) | 0.02 s | 0.06 s | 6 ever |
  | enhancer on | 0.18 s | 0.35 s | every song (32), median 0.77 s |

  - `local-seek-heard` overstates: it is polled. Take off `pos - to`.
  - Cause: a seek emptied the output at once, then waited for a new ffmpeg's first sound.
  - Not the cause, timed on the real headset:
    - reopening the stream: 2-4 ms
    - 22.05 kHz, Spatial headphone mode, a real YouTube m4a: 110-155 ms seeks in every case
- Fixes in gapless_player (backup .before-1213hold):
  - **Held seeks.** `_restart(hold=True)` for seek, speed, headphone mode and enhancer on/off while playing. What is queued plays on until the new place has sound (`_held`, at most `HOLD_MOST` 0.6 s), then the output is emptied and written from there. Position holds at the target meanwhile (`s.at = None`). Mute still empties at once, and a seek while paused is not held.
  - **The enhancer before scipy is in.** The song plays plain, and the chain comes in at the heard place, held, once scipy is in (`fx_late`). The output used to be closed until then: 2.3 s of silence at 23:09:50 when the app opened with the enhancer on.
- Tests: `HeldSeekTests` (3). Against the old engine they fail with a 79 ms hole and "it waited for scipy". `test_equal_power_over_the_fade` now waits for scipy first.
- Left as is:
  - Song starts on streams are still ~0.15-0.3 s slower than Qt's (ffmpeg's start, after YouTube's own 0.25-0.5 s).
  - A system-wide restart (band count or room changed) is a moment of quiet for every app.

## Tests (all new or extended)
test_enhancer (15), test_enhancer_pw (3), test_cast_fx, test_plugin_effect_e2e (4), test_gapless_player (Enhancer/Crossfade), test_sing_player. The full suite run on 12-13 also had failures that are older than this work and not from it: test_stem_dsp (libcudart), test_clock_continuity (Clock is unchanged from the backup), test_font_watch, test_perf_opts (gpu_present from another session).

## Not yet done by hand
In the real app: Shift+E while gapless, crossfade, 1.25x, Sing and Even out volume are on; lyrics sync; CPU in the HUD; cast to a real DLNA device; system-wide with Spotify, then quit and check the default output came back; Windows.

## Backups and Windows
`.before-1213fx`: gapless_player, local_player, home_page, lyrics_gui, sing, home_pages, home_icons, keymap, cast, connect, remote, plugins, plugin_runner, video_export, doctor, mild-setup.py, docs/plugins/README.md, server/worker/worker.js, tests/test_gapless_player.
New files: enhancer.py, enhancer_pw.py (Linux only), fx_control.py, fx_popup.py, sound_page.py, and the tests above.
Everything except enhancer_pw.py is shared code to send to Windows.

## 2026-12-14: renamed Stereo Enhancer; popover closes on an outside click
- All visible text and comments now say "Stereo Enhancer" (it was "Audio Enhancer"). The PipeWire sink is "Mild Lyrics Stereo Enhancer". Code names (`fx`, `enhancer.py`, `mild_lyrics_enhancer`) are unchanged. Backups are `.before-1214stereo`.
- fx_popup: a press outside the card, including its shadow, closes the popover. FxPopup.mousePressEvent had swallowed Qt's popup close. A 0.3 s guard in `show()` stops that same click from reopening it from the toolbar button. Backup is `.before-1214click`.

## 2026-12-14: mono bass, centre, balance / mono / swap
- State has new fields: `bass_mono` (default on), `centre` (dB, -12..+6), `balance` (-1..1), `mono` and `swap`. Older settings and presets load with the defaults, so they sound the same.
- **Mono bass** only acts past 100% width. Under 120 Hz (`SPLIT_F`), the side goes from as it is at 1 to none at 2. Below 100% nothing changes.
- **Centre** is the mid above 120 Hz, so the kick and bass don't follow it.
- Both use a Linkwitz-Riley 4 crossover on mid and side; its bands add up flat. A plain side level is used when neither acts, so the default stays bit-exact. Moving between the two paths is crossfaded over RAMP.
- **Balance, mono and swap** are one 2×2 matrix (`out_matrix`) after the room and plugin stages, before the limiter. They are the listener's own (`E.LISTENER`), kept through a preset, Reset and the genre rules, and left out of saved presets.
- Mirrors:
  - ffmpeg (cast and export): pan to quad, then lowpass/highpass twice each on FL+FR and BL+BR, then pan back to stereo, plus a final pan for the matrix. In ffmpeg's biquad `c=` option the channels are written `FL+FR`; `FL|FR` silently filters nothing.
  - PipeWire: `mid` and `side` mixers, `{mid,side}{lo,hi}{1,2}` biquads, a 4-input `wid{L,R}`, then `out{L,R}` after the room mix. Negative mixer gains are fine (PipeWire's own shipped confs use them).
- UI:
  - The Sound page's "Stereo" card: Width, Centre and Balance sliders, a Stereo / Mono / Swapped selector, and a "Mono bass when wider" switch.
  - The popover: a Centre slider and a Channels menu.
- Tests: test_enhancer StereoTest (6) plus an ffmpeg-matches-chain test, and test_enhancer_pw. The live PipeWire test passed, with the default sink untouched.
- CPU: 13 ms per second of audio with all of it on (3.9 ms at default).
- Backups are `.before-1214stereo2`.

## 2026-12-14 (later): Highs, fake stereo, speakers, stereo image meter
- **Highs** (`width_top`, 0..2, times Width): the side over 2.5 kHz (`TOP_F`). A second LR4 crossover splits the high band of both mid and side, so they stay in phase.
  - ffmpeg: pans to 5.1's six channels (low on FL/FR, middle on FC/LFE, top on BL/BR).
  - PipeWire: `{mid,side}{mh,th}{1,2}` biquads; `wid{L,R}` now has 6 inputs.
- **Fake stereo** (`mono_widen`, 0..1; a listener setting):
  - Detection: the chain eases the input's mid and side energy over 1.5 s. Side 40 dB under mid means a mono song; any block with stereo in it counts as stereo at once.
  - The effect: it adds only a side, made from 13 ms and 23 ms copies of the mid above 250 Hz. The mono sum is untouched (tested to 1e-5), and it fades in or out over 0.5 s.
  - Bug fixed during the work: the glide must be set only when its target changes; re-setting it every block made the fade creep and never land.
  - In-app only.
- **Speakers** (`speakers`, 0..1; a listener setting): crosstalk cancellation in mid/side.
  - Filters: mid / (1 + a·D·H) and side / (1 − a·D·H). D is 0.15 ms, H a 250 Hz–5 kHz band, and a = 0.6 × amount. Each is one IIR, from `xtc_sos`; the largest pole is under 0.99 at 44.1, 48 and 96 kHz.
  - Placed after balance/mono/swap, before the limiter.
  - In-app only: PipeWire's graph can't have the feedback, and cast and export go to other speakers.
- **Meter**:
  - The chain keeps `scope` (every 4th output frame, the last 2048), `corr` (eased over 0.3 s) and `mono_src`. They reach the page through `gapless_player.fx_stats()`.
  - The Sound page's "Stereo image" card draws a goniometer and a correlation bar.
  - `Home.tick()` asks for a frame at 20 Hz (`SP.METER_HZ`), only while the Sound page is open with the chain playing.
- **UI**: "Highs" joins the Stereo card, and a new "Widening" card has "Mono songs" and "Speakers".
- **CPU** per second of audio: 4 ms at default (the stereo stage returns at once), about 37 ms with everything on.
- Backups are `.before-1214stereo3`.

## 2026-12-14: Speakers follows the real output (output_kind.py)
- The Widening card's old note looked only at the Headphone sound setting, so it said "not for headphones" on the laptop and the monitor too.
- New: `output_kind.current()` classifies the default output: headphones, speakers, display or not known.
  - Linux: from `wpctl inspect` of the default sink and its device (form-factor, profile, icon).
  - Elsewhere, or as a fallback: from the name Qt gives.
  - On this laptop it reads G435 → headphones, the HDMI outputs → display (R27fc-30), and Speaker → "the laptop speakers".
- `Fx.watch_output` runs it on a thread on startup, whenever Qt's audioOutputsChanged fires, and when the Sound page opens. The answer comes back through a signal.
- On headphones, `push()` hands the player speakers = 0; the setting itself is kept.
- The note now names the device: "Headphones (G435…): Speakers is paused." or "Widening the laptop speakers."
- Backups are `.before-1214out`.

## 2026-12-14: system-wide follows the output; in-app-only parts kept in system-wide
- Found live: system-wide was on, but Mild Lyrics and Firefox played straight into the G435. The enhancer's sink was running with nothing going in, so nothing was enhanced at all.
- Cause: the sink was made the default once, at start; switching outputs moved the default away, and the mode never noticed.
- `SystemWide._follow()` (on the worker, every 2 s while running) handles three cases:
  - A new default the person picked: the enhancer sends to it (a restart, a moment of quiet) and is made the default again.
  - The same device picked again: the enhancer is just made the default again.
  - The enhancer is the default but sends nowhere (its device is gone): it moves to `best_sink()`, the highest priority.session.
- `fx_control.push()` in system-wide mode now gives the app's own player a chain with only `mono_widen` and `speakers`, which the sink can't do.
- `output_kind` looks through the enhancer's sink to the device behind it (pw-dump links), so the headphones hold-off still works in system-wide mode.
- Tests: test_enhancer_pw `Follow` (4, PipeWire stubbed). Not run live: that would take over the default output while the app runs its own sink.
- Backups are `.before-1214follow`.

## 2026-12-14: switching the enhancer on/off restarts nothing
- In-app (gapless_player):
  - Before: every on/off was sent as "fx", which wrote the song again from where it was, like a seek (the output reopened twice per off-on).
  - Now: after the first switch-on, `_fx_kept` keeps the chain. Off sends "fxs" with a flat State; on again sends "fxs" with the settings. These are in order with "fx", so a quick off-on can't get lost.
  - `fx_heard()` is True only while on. A kept flat chain still adds its 13 ms delay, which the clock already takes off.
  - Only the first switch-on of a session still restarts.
  - Test: test_enhancer_off_and_on_restarts_nothing. The old code fails it (4 opens against 2).
- System-wide:
  - Before: off stopped the PipeWire child and put the old default back, and on started it again. Every app's stream moved both ways, which took seconds.
  - Now: off with System-wide still on sends a flat State to the running sink: 0 dB bands, the same room kind with its mix at 0. That's a live set-param on the same graph. The sink stays the default.
  - It stops for real when System-wide is switched off, or at quit.
  - `shape()` now keys on the room kind only, ignoring its level, and the IR is written whenever a room is set.
- Backups are `.before-1214toggle`.

## 2026-12-14: system-wide off takes the sink away again

The user would rather the sound not pass through the enhancer's sink at all while the enhancer is
off. So off with System-wide on stops the PipeWire child again and hands the default output back
(fx_control.push: the "flat sink" branch removed; backup fx_control.py.before-1214sinkoff). The
switch is slower there (every app's stream moves), as before. Kept: the in-app chain staying put
(gapless "fxs"), and enhancer_pw.shape ignoring room_mix (room level to 0 no longer restarts the
child). 92 tests OK.

## 2026-12-16: half the sound missing while the lyrics are on screen

Reported with bass +12, clarity -6, compressor and hall at 100%. Seen live: pw-top counted ~23.5
errors a second on the app's stream, of 47 cycles (half), and follow.log had nothing.

- Cause: every numpy/scipy call in the chain lets go of Python's lock and waits up to ~1 ms to get
  it back while the window thread draws. The chain ran all its calls for each 512 frames (10.7 ms).
  Those settings: 15x real time with the window idle, 0.36x with it fully busy. Room off: 0.7x. The
  settings were not at fault.
- `Chain.process` now takes all whole BLOCKs in one pass (`_Ols` does k partitions at once; plugin
  stages still get 512 at a time). Same output within 4e-7; 58x idle, 1.46x busy at 8192 frames.
- gapless_player: pieces of `FX_CHUNK` 8192 (half the kept queue once that has grown), none under
  `FX_LEAST` 4096 while half the queue is there. sing.py the same way.
- The gap detector timed only the wait between writes. A write slower than the queue now counts too:
  logged as local-gap-late, and the queue is doubled (up to 1 s).
- The level ramp is over RAMP, not over the whole piece (170 ms with long ones; caught by tests).
- The visualiser's tap still gets 2048 frames at a time.
- Real player, muted, window thread fully busy: before, 5.2 s of song in 15 s and 544 errors;
  after, in step, 0-7 errors.
- Backups `.before-1216batch` (enhancer, gapless_player, sing). Shared code: goes to Windows.

## 2026-12-24: the system-wide sink

- Its config was written in `/tmp/mild-lyrics-pw-<uid>`, a name anyone on the computer can know and make first. The
  child loads and runs what that file says. It is in `$XDG_RUNTIME_DIR` now, or a fresh private folder.
- Every 2 s the whole graph was asked for (pw-dump, half a megabyte or more) to see that the output it sends to was
  still there. That output is asked for by its id first (`_still_there`); pw-dump only when it is not there.
- The child's stderr went into a pipe read only when it failed to start; one that fills stops the child, and all sound
  with it. It is a file.
- `stop_now` at quit waits for the worker: a sink being started at that moment made itself the default again after
  the old default had been put back. `wpctl set-default` has a limit of 5 s.
- libc's prctl is looked up before the fork, not between fork and exec.
- `room_ir` is kept for the last two rooms (8-15 ms for a hall): Sing makes a Chain at each seek, holding the lock
  the window's thread takes to seek.
