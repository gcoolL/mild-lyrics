# bibby.py

## 2026-12-26: Bibby stretches and pitches

[Bibby](https://github.com/runner-66/bibby) (MIT, C++17 behind a C API) is the engine for every speed but 1x and every key but the song's own. *Classic* in the settings brings back what was there: ffmpeg's Rubber Band (else `atempo`), and Qt's own stretcher for the plain player. Scrubbing in the editor uses neither: [scrub.md](../../editor/audio/scrub.md).

**Where it is used**

| what | before | now |
|---|---|---|
| Mild Lyrics' player at another speed | Qt's stretcher; ffmpeg's with one engine on | the gapless player, `_Decode._pump` |
| another key | Rubber Band in ffmpeg | the same place, one pass with the speed |
| another key while Sing is on, and takes | 4-channel ffmpeg | `key_shift.Keyed._in_bibby`, `take.keyed` |
| the editor slowed down, a word by itself | Rubber Band in ffmpeg | `_Decode`, `wordplay.stretched` |

The settings are `home_stretch` (Playback ▸ Player ▸ Speed and key engine) and the editor's `stretch` (Audio ▸ Speed engine). Both are applied to a song that is playing.

**The libraries** in `mild-lyrics/bibby/` are the release's own files, v0.2.1, unchanged but for their names. The archives matched the SHA-256 GitHub publishes for them; there is no build attestation. A build of the tag here gave the same samples, bit for bit, as the Linux x86-64 one. To update: take the five files out of the new release, put their digests in test_bibby.py, run it. They import libc and libm only (glibc 2.34 or newer), on Windows the VC runtime Python ships with; macOS 11 or newer. No file, network or process calls in the source.

The Windows x64 DLL was run under Wine from a small C program: the same samples as on Linux. Run on a real Windows laptop since (see "2026-12-26: speed on a Windows laptop"); not yet on a Mac.

**A loaded DLL cannot be written over**, and an update writes every file of the program while it runs. So Windows loads a copy in the cache folder, named by its hash (`_unlocked`).

**Where the sound lands** (tone bursts, the envelope's best fit): within about 1 ms from 0.69x to 1.5x and from -6 to +6 semitones, 1.7 ms at 2x, 2.5 to 3 ms early at 0.25x to 0.5x on a low tone. Rubber Band is 7 to 29 ms off at other speeds before its correction. The length comes out exact. So `_sound` gives no shift for it, and no run-in is decoded before a seek: 0.2 s of one changed the level by under 0.6 dB either way.

**Its limiter is on** (`TOP`, 0.97 of full scale). It was off at first, and loud songs crackled: on nine loud masters its peaks were 4.8 to 8.5 dB over full scale, Rubber Band's 1.9 to 6.9 dB, with mostly 2 to 7 times as many samples over, and nothing between it and the output holds them back. Upstream means the limiter for just that. On four songs at 0.75x, 1.25x and three semitones: 0.21 to 0.81% of the samples over without it, none with it, 0.7 to 1.5 dB quieter and so as loud as Rubber Band within 0.4 dB. A key can still pass it by 0.5 dB (the resampler), so `Keyed` stores its int16 at half scale (`ROOM`). It goes by full scale being 1: `Keyed` and `take.keyed` divide their int16 by 32768 first. With Sing on, band and vocal are each held under it, their sum is not.

**The interpreter's lock.** Bibby reads the song through a callback, about 50 times a second of sound at 0.5x and up to 180 at others. With the lock released around `process` (ctypes' usual way), each callback took it back before a waiting thread woke: that thread was 5 ms late every time, the whole switch interval. Held through blocks of 2048 frames (0.3 ms here, 0.55 at worst) and given away between them, it is 0.06 ms late, 0.33 at the 99th percentile, and beside two spinning threads the first sound comes in 60 ms, not 225. So `process`, `set_deck` and `seek_cut` go through `PyDLL`, `create` and `destroy` through `CDLL`.

**Four channels** share one phase decision, so Sing's band and vocal stay together.

**The real player, recorded** on a private PipeWire with a sweep whose pitch is the place in the song: words and sound were 7 to 9 ms apart at 0.5x, 0.75x, 0.8x, 1x and 1.5x alike, which is the recorder's own delay. A change of speed on the gapless player leaves no silence. The first one from 1x moves the song off Qt's player, unless gapless or another of that player's settings is on: 80 to 100 ms of silence.

**Found on the way**

- The song named to follow kept the speed it was decoded at when the speed changed after (`_do_tempo`).
- Qt's player, given a song back, still had the speed it was left at (`_gap_leave`): turning headphone sound off at another speed did it too.
- `_out_lag` added Qt's stretcher's delay (135 ms at 1.25x) to the gapless player, whose clock is already where its sound is.
- A float WAV's own rate was read from the input's line of ffmpeg's report, not the output's.

Tests: test_bibby.py (libraries, pitch, place, length, shutdowns, fallbacks), test_bibby_live.py (the real player into a stand-in pw-cat), test_bibby_ui.py, test_bibby_editor.py; test_song_key.py runs in all three engines. None of it has been judged by ear.

## 2026-12-26: speed on a Windows laptop

i7-1255U on mains, Python 3.11, 0.5x, the player open and idle beside it. test_bibby.py there: 68 ok, 2 failed, both of them
speed limits set on a faster desktop. Medians of 3, times real time:

| beside it | desktop, switch 5 ms | desktop, 1 ms | laptop, 5 ms, clock 1 ms | laptop, 1 ms, clock 1 ms |
|---|---|---|---|---|
| nothing | 86 | 86 | 21.8 | 21.3 |
| one thread half busy | 45 | 50 | 16.0 | 17.1 |
| two threads flat out | 1.9 | 9.1 | 1.0 (0.8 to 2.5) | 5.4 (4.7 to 6.0) |

"Switch" is `sys.setswitchinterval`: the player sets 1 ms, the editor leaves Python's 5. "Clock" is Windows' timer: 15.6 ms
unless the process asks for 1 (`timeBeginPeriod`). Qt asked for it in the running player (`powercfg /energy`, called from
Qt6Core); an editor window opened offscreen behaved as if it had it too, by the lateness below, not by a report.

A thread that wants a turn every 4 ms, laptop, clock 1 ms: beside Bibby 1.8 ms late (95% within 4.5, worst 9.9) at switch 1 ms,
and 1.7 (95% 25, worst 65) at 5 ms; beside a plain Python loop 1.8 and 5.3. The desktop: 0.2. The first is the held block of
2048 frames, which takes about four times as long there.

- The player keeps up in all of these. The test's process asks for no finer clock and stays at 5 ms, so its numbers there
  (1.5x, a turn 11 ms late) are neither program's.
- The editor has no margin beside two flat-out threads, and long waits at the tail. Its switch interval was left alone: 1 ms
  would mend both, but closed.md has a measurement where it made the median frame worse.
- A run on battery beside other suites gave 0.5x; one begun in standby gives nothing usable.
