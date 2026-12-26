# `mild-lyrics/sound/sing.py`

## 2026-12-18 — Sing's own Python (`.sing-python`)

Bug: installing Sing failed with pip's "No matching distribution found for
onnxruntime". onnxruntime publishes wheels for a few Pythons only. Checked on
PyPI that day: 1.32.0 has cp311–cp314 for Linux x86_64/aarch64 (manylinux
2.28), Windows amd64/arm64 and macOS arm64; nothing for Python 3.15 (not even
the ORT nightly feed), and the last Intel-Mac wheels are 1.23.2 (cp310–cp313).
onnxruntime-directml is win_amd64 only, cp311–cp314. numpy 2.5.5 does have
cp315, so the app's own half of Sing works on 3.15.

Fix: only the splitting child needs onnxruntime, and it never needed Qt. When
`pip index versions` says this Python has no onnxruntime build,
`mild-setup.py install()` makes `.sing-python` in the project folder: uv
(PATH, else `pip install --target <tmp> uv`) creates a venv on a Python in
`>=3.11,<3.14` (one already on the machine, else a python-build-standalone
download) and installs numpy plus the onnxruntime package there.
`sing.child_python()` starts the child on it when this Python cannot import
onnxruntime; `usable()` counts it. `probe()` asks `.sing-python` for
onnxruntime rows, so the feature offer stops once it exists, and the offer
labels the item "on a Python of its own". `--uninstall sing` deletes it.
Windows on Arm now asks for plain onnxruntime (`DML` in mild-setup.py), since
the DirectML build has no arm64 wheel.

Measured on Linux with a Python 3.15.0a8 venv and uv hidden from PATH: uv came
from PyPI, `.sing-python` was made on 3.13.13 with onnxruntime 1.32.0, and the
real `--serve` child split a 12 s tone in three chunks (~1.8 s each, CPU).
numpy itself failed on that interpreter ("unknown slot ID 85"): the cp315 wheel
is built for 3.15 final, not the alpha. Not run on Windows or macOS.

## 2026-11-15 — Sing: the vocal turned down in the own player

Home ▸ Playing ▸ Sing, and Sing: vocal level (0–100% in fives; the level is
squared into amplitude, so 50% is −12 dB). It works on songs Mild Lyrics
plays itself from a file: files in the music folders, and streamed songs
once the heard store has kept them. Other players are not touched.

How a song is sung over:

  * `Separator` splits the song's file once, in a child process
    (`python sing.py --split …`), into `<key>_band.m4a` and
    `<key>_vocal.m4a` under `home/sing/`. The model is UVR's MDX-Net 9482
    (30 MB), fetched on first use into `home/sing/model/` and checked by
    SHA-256; the spectrogram around it is numpy, the audio in and out is
    ffmpeg.
  * 0% plays the band file. Any other level is the two mixed by ffmpeg into
    `<key>_mix<percent>.m4a` (about a second). 100% is the song's own file.
  * `LocalPlayer._sung` swaps that file in wherever the player takes a local
    source (`_load`, the crossfade's `_next_src`), so crossfade, gapless,
    speed and casting all play it as they would the song. `heard_path` and
    the track's `path` still name the song's own file, for the waveform,
    the visualiser and the editor.
  * When the file for the song playing lands, or the setting changes,
    `_sing_apply` reloads the song where it is (`_swap_player` onto the same
    pair). A level still being made does not go back to the full vocal
    first; the old level plays until the new one lands.
  * The next song in the queue is split ahead. The store sheds least
    recently sung past 1 GB.

Why one file per level and not a live slider: two QMediaPlayers (band and
vocal) started in the same turn were sample-exact in the first five runs,
through pause, seek and speed changes, and then 43 ms or 117 ms apart in
about a third of starts once the start followed a seek (recorded from a
private null sink, click tracks on left and right). Their positions read
equal while the sound is apart, so it cannot be seen and corrected. A level
mixed into one file is exact by construction; the price is a second's wait
and a short reload when the level moves.

What was measured before choosing the model, ten MUSDB18 test songs, 60 s
each, true stems (SDR of the band; vocal left by least squares):

    method                      SDR med/min   vocal left   CPU speed
    L-R, bass kept               3.3 /  0.2   -31 dB        500x
    per-bin centre cut           8.1 /  5.9   -11 dB        165x
    pitch mask, true f0          8.9 /  5.9   -10 dB        (upper bound)
    UVR_MDXNET_9482   30 MB     16.6 / 13.3   -25 dB        6.2x (2.4x on 1 thread)
    UVR_MDXNET_KARA_2 53 MB     11.0 /  9.6   -13 dB        3.2x
    MDX Inst_HQ_3     67 MB     17.6 / 13.7   -26 dB        2.1x
    Kim_Vocal_2       67 MB     17.5 / 14.1   -28 dB        2.0x
    htdemucs (torch)            15.7 / 11.9   -23 dB        2.9x

9482 was also the one chosen by ear on four heard-store songs; KARA_2
(lead only) left pieces of the lead behind. A whole song splits in 22–34 s
here on 4 threads. The child peaks at 0.8 GB with onnxruntime's arena off
(1.3 GB with it on), which is why it is a child and why the minimal memory
mode does not split.

Failures: a song that will not split is not tried again that run and the
toast says why; a Sing file that will not play is dropped and the song
carries on from its own file (`local-sing-failed`). `follow.log` rows:
`local-sing`, `sing-made` (split or mix, seconds taken).

Tested: `test_sing.py` (store, levels, when the player reloads), and the
real `LocalPlayer` into a private null sink: levels land at their amplitude,
sample-aligned, through seek, pause and on/off. Not heard in the live
player.

## 2026-11-15 — first live run: three faults, and the GPU

The first run in the real player changed nothing audible. From `follow.log`:

  * An app restarted mid-split left its child running; the new app split the
    same song and the two renamed each other's `.part` files away. Part
    files now carry the child's pid, and the child stops between chunks
    once its parent has gone (`alive`), and is killed on quit.
  * A song whose split had failed stayed refused for the run even after its
    files appeared. `playable` now goes by the files alone; the refusal only
    stops new attempts.
  * A dragged level row is a change per step (121 logged, a mix queued for
    several). `Home.set_sing` now waits 350 ms for the last one.

A stream is kept 2 s in while Sing is on (`SING_KEEP_AFTER`), not 20 s.

The split runs on an NVIDIA card when onnxruntime has its CUDA provider:
a 150 s song in 7.6 s for the whole job against about 30 s on the CPU
under ordinary load. `preload_dlls` finds the CUDA libraries torch
installed; a card that will not run it (no cuDNN, no memory) shows at the
first chunk and the CPU does the song instead. Output matches the CPU's to
20 dB after encoding.

## 2026-11-15 — rebuilt: the vocal mixed live, the split streamed

The file-per-level design above was slow where it is used: a level change
took a 2.5 s mix and a reload, and a song sang only once its whole split
had finished. Both are gone. What stands now:

  * `SingPlayer` stands where the player's QMediaPlayer does (as
    `cast.CastPlayer` does) for a song on disk at 1x. It decodes the song to
    samples and its own thread writes `song - (1 - level) * vocal` into a
    QAudioSink, 120 ms ahead. One stream, so nothing to keep in step; the
    level and the volume ramp over 30 ms. `SingOut` stands for the output.
  * The vocal comes from one child process (`sing.py --serve`), told songs
    on stdin. It splits in chunks of 5.8 s (`STEP`; the model's chunks do
    not depend on each other), nearest the playing position first, straight
    into a `.npy` file the app has mapped, and says each chunk on stdout. A
    seek moves where it works (`hint`). A chunk not there yet plays with its
    vocal. Whole, the vocal is kept as `<key>_vocal.flac` (FLAC, because it
    is subtracted: a lossy vocal would leave its coding noise behind).
  * The child splits the song playing, then the next in the queue, and goes
    after 20 s with nothing to do.
  * `LocalPlayer._sing_pick` chooses the player as a song loads; turning
    Sing on or off, leaving 1x, and a stream being kept reload the song
    where it is (`_sing_apply`). No crossfade or gapless while Sing is on,
    and other speeds play on the plain player with the vocal in.

Measured, real `LocalPlayer` into a private null sink:

  * first chunk heard without its vocal 0.8 s after play on the GPU, 1.1 s
    on the CPU; the whole of a 205 s song in 4.5 s on the GPU; the CPU
    stays ahead of the playing position and is back on it 1 s after a seek;
  * level changes land inside one 250 ms click spacing at the set
    amplitude, sample-aligned, through seek, pause, Sing off and on, a
    speed change and back, and the song's end;
  * its clock against QMediaPlayer's, judged by the sound of both at once:
    -8, -1, +3 ms over three runs, inside QMediaPlayer's own reading
    spread, so no correction.

Costs: a song's samples and vocal in memory while it plays (37 MB each for
3.5 minutes, the vocal mapped from disk while it is being split), and the
sound depends on a Python thread being run every few ms; a stall longer
than the 120 ms queued would be heard as a gap.

## 2026-11-15: a pill over the lyrics, and a key

Sing was two Settings rows only. It is now also on the lyrics screen: a
mic button after the Home and Search pills (`home_page.paint_sing`, shown
with them while the mouse moves, and only while the own player leads). A
click switches Sing; while it is on the pill grows a level bar, dragged or
wheeled in the settings row's own 5% steps, and stays up while the bar is
held. K does the switch from the keyboard (`sing` in the keymap). Both go
through `menu_set`, so the Settings rows and the saved file follow.
Checked offscreen in the real window (`test_sing_ui.py`).

## 2026-11-15: the volume bar did not reach the Sing stream

Sing's QAudioSink asked for two channels without naming them, so its
stream came up as `aux0,aux1`. `mixer_volume.voice_stream` reads exactly
that as voice chat's speakers and keeps them out of the bar's volume, and
the player's own gain is 1 once the mixer holds the volume. So with Sing
on the song played at whatever the desktop remembered for that stream
(25% in the run that showed it), not at the bar's level. The format now
names stereo (`ChannelConfigStereo`): seen as `front-left,front-right` in
a private sink, beside an unnamed one still at `aux0,aux1`. The sound
harness had the mixer switched off, which is why it was missed.

## 2026-11-28: the next stream saved ahead, and no silence on the switch

A streamed song only had a file once it had played 2 s, so Sing split it
while it played and autoplay's next song always started with its vocal in.
With Sing on, the next song's stream is now saved into the heard store as
soon as its link resolves (`LocalPlayer._sing_ahead`, 3 s after the link,
since fresh links 403 at first; see `fresh-links-403`). The store's `kept`
then asks Sing for it, so the child splits it whole while this song plays
and it loads straight onto the Sing player. A failed save is not retried.
`follow.log`: `local-sing-ahead`.

Moving a playing song onto the Sing player used to stop the plain player
first and then decode the whole file, which was silence for that long:
260 ms and 570 ms on a 4-minute file, 170 ms on a 1-minute one (private
null sink). `_sing_apply` now has the Sing player decode it first
(`SingPlayer.warm`) while the plain player plays on, and only then swaps;
`setSource` takes the warmed samples without decoding again. What is left
is the hand-over itself: 50 ms in every run in 10 ms windows; measured
again later in 1 ms windows, 14, 15 and 16 ms.

Overlapping the two players for the hand-over was tried and taken out: the
Sing player started under the plain one, which faded out once the Sing
player had written its first sound. No silence, but the two copies are not
in step. From the snapshot the Sing player started −75 to +47 ms off (click
track); from the plain player's live position, at the moment the Sing
output opened, ±22–30 ms, which is the step of QMediaPlayer's own position
reading and cannot be got under. So for 60–90 ms two copies up to 30 ms
apart play together: a doubled hit on drums, and on a held note a swell to
1.9× or a dip to 0.2× (phase), with any fade delay or length tried. The
short silence was kept as the smaller fault.

## 2026-11-28: the split at background priority, on two threads

On a 12-thread laptop (i7-1255U) the split server ran four onnxruntime threads at normal priority:
`os.nice` does not exist on Windows, so nothing lowered it. That was about a third of the machine for
the 73-134 s each song took (follow.log `sing-split took`), and most of the player's CPU on Task Manager.

- The child now starts with BELOW_NORMAL_PRIORITY_CLASS on Windows (`nice` stays on POSIX).
- `split_threads()`: 2, or 1 at four cores or fewer. Measured here on the CPU provider with a heard song:
  4 threads 1.19 s wall / 4.06 CPU-s per 5.8 s chunk, 2 threads 1.47 s / 2.83, 1 thread 2.30 s / 2.27.
  Two stay well ahead of playback for 30% less work.
- Peak memory is the same at 4 and 2 threads (1034 MB here, mostly the decoded song), so `IDLE` went from 20 s
  to 8 s: the process holding it leaves sooner once a song is whole.

## 2026-11-28: crossfade and gapless with Sing on

The blend refused while Sing was on (`_next_src`), because its spare was a
plain QMediaPlayer and the Sing player was one. A song now fades in on the
pair that can play it (`LocalPlayer._blend_pair`): a Sing player when Sing
fits the next song's file, the second one (`_sing_spare`) when the first is
the one fading out, else the plain spare. Two Sing players at once are two
different songs, which need not be in step; only two copies of one song do
(the hand-over above). The blend keeps its own `come` and `gone` pairs, and
`_blend_hand` renames the pairs after the swap so `_sing_pair` is the one
playing and `_whole_pair` the plain way back.

A fresh Sing output now starts at its set volume (`_Feed._open`). Before,
its gain carried over from the last song and ramped from there, so a fade-in
from 0 would have opened with 30 ms at the old level.

A paired device's song (`lan`) went to the spare as a local path
(`QUrl.fromLocalFile` of its address), so it could not be faded into with
Sing off either; it now goes as its address.

Checked with the fake players in `test_sing.py` (Sing to Sing, to a paired
device's song and back, a fade dropped half way); not yet heard.

## 2026-11-28: DirectML, two threads behind, and Sing on another device

**Sing on a Connect follower did nothing.** With Mild Connect the sound often comes from another device
("Mild Lyrics on <name>"), and Sing only changes this machine's own player; the other device's Sing
setting is its own. Turning Sing on or moving its level while following another device now says
"Playing on <name>: no Sing" (`home_page.set_sing`, `LyricsView.sing_away`). Sing is not sent over Connect.

**Level changes are logged.** `local-sing-level` (pct, was, active, heard) on every change while on;
`local-sing` carries `active`. Before, only on/off was logged, so a level left at 100% (the vocal kept
whole) could not be told from a fault.

**Two threads fall behind on a busy laptop.** On the i7-1255U on battery with the app running, two CPU
threads took 6.4-7.2 s per 5.8 s chunk, so the split chased the play position and nothing was ever
heard. The serve loop now times each CPU chunk; past `SLOW` (60% of the chunk's length) it rebuilds the
session on `more_threads()` (4, or half the cores) and says `sing-threads`.

**DirectML.** Windows installs take `onnxruntime-directml` (mild-setup); `_runner` tries CUDA, then
DirectML (mem pattern off, sequential: DirectML needs both). Measured on the laptop's Iris Xe: 0.69 s a
chunk (first 1.1 s, session 1.7 s), against 6.4 s on two CPU threads; the vocal matched the CPU's to
126 dB. Works in session 0 over SSH too. A driver could answer wrongly or hang, so DirectML's first answer
is compared with the CPU's once (`GPU_AGREE` 25 dB) and the verdict kept beside the model in
`gpu-Dml-<ort version>.txt` ("ok", "bad …", "trying N"). Two starts that never finished the check, an
error, or no answer in `GPU_WAIT` (60 s; the app kills the child, marks it bad and splits again on the
CPU) leave that machine on the CPU until onnxruntime changes version. CUDA stays unchecked, as before.

## 2026-12-06: switching Sing on opened a terminal (Windows)

The splitting process runs under pythonw with no console and never called
`noconsole.guard()`. Importing onnxruntime calls `platform.system()`, which on
Python 3.11 runs `cmd /c ver`; started from a windowless process, cmd got a
console window of its own. The `--serve` entry now calls `noconsole.guard()`
before anything else, so `ver` starts with CREATE_NO_WINDOW.

## 2026-12-07: Windows was four times slower than Linux on the same laptop

Measured on the i7-1255U (Iris Xe), on AC, with "The Other Side" (226 s):

**No GPU.** The venv held the plain `onnxruntime` 1.32, left from before mild-setup asked for
`onnxruntime-directml`. Both import as `onnxruntime`, so setup's check passed and DirectML was
never installed: every split said `gpu: false` (95-102 s a song). The Windows check now asks for
`DmlExecutionProvider`, and `install` uninstalls both builds before installing the DirectML one
(installed over each other they share files). Swapped here: 0.50 s a chunk, the whole song in
22.4 s, the GPU check agreeing with the CPU to 114 dB.

**EcoQoS.** A windowless below-normal child is what Windows 11 throttles as background work.
CPU provider, per 5.8 s chunk: 2 threads 3.8 s throttled / 2.5 s not; 4 threads 2.4 / 1.7.
The `--serve` child now calls `power.throttle(False)` unless `power.low_power()`. The editor's
demucs does the same for the length of `separate.vocal` (30 s of audio, 8 threads: 48 s -> 27 s).
Demucs is no faster on 10 threads than on 4 here: the E-cores hold the P-cores back.

**Parts left behind.** On "done" the app unlinked the `.npy` it still had mapped, which POSIX
allows and Windows refuses, and `shed` gave up at the first file it could not delete -- skipping
the 1 GB cap too. The vocal is now copied off the map before the unlink, and `shed` goes on past
a file it cannot remove.

"The Other Side" was said to be only half separated. The kept vocal covers the whole song, and
htdemucs agrees with it to about 2 dB in every 6 s stretch (MDX takes slightly more in the loud
sections), so neither model drops a section. Not heard; the level then was 40-65%, which keeps
the vocal at -16 to -7.5 dB (squared), and the first chunks played whole while the slow CPU split
caught up.

## 2026-12-07: a song kept its vocal until it was loaded again

Reported: sometimes the vocal stayed in; switching to another song and back fixed it, every time.
The SingPlayer takes its song's Voice once, at load. The Separator could make a second Voice for
the same song while the first was still held: a split ahead that gave way to the song playing was
popped (`want(first=True)`), and the last-three list moved past it. The split, started again, filled
the new Voice; the player kept reading the old, part-filled one -- the chunks done before the restart
sung over, the rest with the vocal in, until a reload read the kept FLAC. "The Other Side" shows it:
split ahead from 22:06:37, started again at 22:07:00 once it was playing ("only half").

- `Separator._held` (weak, by source) gives back the Voice anything still holds, so a song has one.
  A held Voice whose song is kept whole by then is read from the FLAC into that same Voice.
- `Store.part` is new for every split. Split again, the child reopened the last part file, which on
  Windows fails while the app has it mapped (`OSError: [Errno 22] Invalid argument`), and an unguarded
  open took the child down; the open now says `failed` instead.

Checked with the real Separator (`voice` after a give-way and six other songs is the same object;
a FLAC appearing fills it; an unheld Voice is let go) and the child end to end; not heard yet.

## 2026-12-07: DirectML froze the window -- integrated GPUs stay on the CPU

Within the hour of DirectML going live here (0.5 s a chunk on the Iris Xe), the report was that
separating froze the Mild Lyrics window and the PC. An integrated GPU also draws the desktop, and a
DirectML chunk is about half a second of work it cannot be taken off; the split ran them back to back.
The window's paint time went from about 9 ms to 13-21 ms while it ran (follow.log `frames`).

- `_gpu_mark` drops DirectML when DXGI adapter 0 (DirectML's device 0) has under 1 GB of its own
  memory (`SHARED_GPU`; the Iris Xe has 128 MB), or cannot be asked. Such a machine splits on the
  CPU, unthrottled (above): 110 s for the 226 s song with the app running, moving to 4 threads.
- A GPU with memory of its own may still be the one drawing the screen, so the serve loop paces it:
  `BURST` (3) chunks from the play position, then each chunk followed by `REST` (2x) its length,
  waiting on the command queue so a stop or seek still lands at once; a seek starts a new burst.
  On the Iris Xe this made the song 66 s (from 22 s), which was still a half-second hitch every
  1.5 s -- why integrated GPUs are out rather than only paced.

`onnxruntime-directml` stays the Windows build: its CPU path is the same, and it is what a machine
with a graphics card wants.

## 2026-12-08: gaps in the sound

Report: small cutouts in the sound, with Sing on. The feed queued 120 ms, and
any hold on the feed thread longer than that (the GIL held by a long Qt call
on the GUI thread, a busy CPU while the split runs on 4 threads) is heard as
a gap. Now:

  * the queue starts at 0.2 s (`BUFFER`), so a level change lands up to 0.2 s
    later than before;
  * each tick notes when it ended and how much was still queued. When the
    next tick is later than that, the queue ran dry: `sing-gap` in
    follow.log (`late`, `silent`, `queue`, `queue_now`), and the output is
    reopened with twice the queue, up to `BUFFER_MOST` (0.8 s). The queue
    is empty at that point, so the reopen loses nothing;
  * the feed thread runs at `TimeCriticalPriority`.

Compiles; not yet heard on the Windows laptop. Backups: `sing.py.before-1208gap`,
`local_player.py.before-1208gap`.

## 2026-12-08: Sing on but not heard, until a restart

Report: Sing was on, but the vocal was not turned down on a song; after
restarting the app it was. That session (01:10-01:23) started with Firefox
playing; ENIGMA (Starset, kept as `yt_z4se2Pg4FdU_a.m4a` since 12-05) was
then played here, and its split started (`sing-first` 4 s in). Nothing in
follow.log says which player the song was on, so the cause is not known.
`_sing_pick` now writes `local-sing-pick` (sing, file, ready, cast, rate)
for every song loaded while Sing is on.

## 2026-12-08: Sing silent on Windows until the song was loaded again

The Separator keyed Voices by the path string. The app asks for `C:\...\yt_x_a.m4a`, but
the Sing player gets its path from `QUrl.toLocalFile()`, which is `C:/.../yt_x_a.m4a`: two
Voices for one song. The split filled the app's Voice, and the player held the empty one, so
nothing was taken out until a reload read the finished FLAC. Seek hints (`hint`) never matched
`_now` for the same reason. Linux spells both the same, so it never showed there. `same_path()`
(normpath) now runs in `voice`, `want`, `hint` and `Store.key`.

## 2026-12-08: the feed sleeps while paused or stopped

`_Feed` ticked every 5 ms at TimeCritical priority for as long as a Sing player
existed, including paused, stopped and after Sing was turned off (the players are
kept until quit, and a fade between two sung songs makes a second one). Each
idle tick did nothing, but 200 wake-ups a second at that priority keep Windows'
timer at 1 ms; a stand-alone 5 ms Qt timer thread measured 5% of a core on the
laptop against 0% at 50 ms. Now the tick stops its own timer when the feed is not
playing and no command waits, and `send()` (which every command now goes through)
queues a `start` on the timer behind the command, so a tick that stopped just as a
command arrived is started again. `_on` only becomes true through the `play`
command, so nothing else needs to wake it.

Checked with a real `SingPlayer` on a test tone: 200 feed ticks/s playing, 0 paused
and stopped (was 200), and play, pause, resume and seek behave as before. Backup:
`sing.py.before-1208perf`.

## 2026-12-09: flagged, not fixed: the writer runs on the GUI thread

`_Feed.run` connects `self.t.timeout.connect(self.tick)`. `self` is the QThread object, which
belongs to the GUI thread, so PyQt queues every tick to the GUI thread. The writer
("the sound, on its own thread", TimeCritical) has always run on the window's thread, so a
busy window can run its queue dry (`sing-gap`). `close()`'s `wait(1000)` blocks that thread, so
the quit command is never processed: each Sing player adds 1 s to quitting, and its thread is
still running when the app ends. Found while building gapless_player, which had copied the
pattern: there `connect(self.tick, Qt.ConnectionType.DirectConnection)` fixed both (writer on
its own thread, clean quit, a 0.4 s GIL-holding freeze of the window inaudible). Not changed
here: Sing's tick would then run off the GUI thread, and its thread safety and a Sing playback
need checking first.

## 2026-12-09: the writer on its own thread (the bug above, fixed)

`_Feed.run` connects the tick with DirectConnection, so it runs on the feed's thread at
TimeCritical. It used to run on the window's thread. `SingPlayer._lock` (an RLock) is held by
the whole tick. It is also held by the GUI-side steps that change what the tick reads:
`setSource` (otherwise a tick mid-write would put the old song's place back), `_took`, `play`'s
reset to 0:00, and `setPosition`. Signals from the writer were already safe: PyQt runs a slot
of the player's signals, lambdas included, on the player's (GUI) thread. Quitting now goes
through, and the timer's park and wake from 12-08 now stop and start it on its own thread.

Checked with a real SingPlayer on the split tone at the laptop speakers, the window's thread
frozen for 0.4 s three times, recorded from a separate process. Before: the tick ran on
MainThread, the queue ran dry twice, and there was 179 ms of silence; close() timed out after
1.01 s with the thread left running. After: the tick ran on the feed's own thread, no gap, the
level within -15.6..-15.4 dB, and close() took 0.02 s. Pause, resume, seek, end and the next
song behave as before. A setPosition waited 0.03-0.05 ms on the lock. In the app (perf
`sing_on`, vocal at 0): exit code 0. On 12-08 the same case ended in 0xC0000409, a crash at
quit. No `sing-gap` either time. That one run had 99 fps against 119.5 on 12-08, but the split
process took 489% CPU against 304%, so that difference is not yet put down to this change;
needs an interleaved before/after, muted.
Backup: `sing.py.before-1209thread`.

**Measured after, in the app** (perf `sing_ab_old` / `sing_ab_new`: `sing_on` with every
output's volume patched to 0, and the old variant's `_Feed.run` put back so its tick ran on
the GUI thread again; old/new interleaved, 3 each, the vocal already split. Their own app was
playing on the same machine throughout). Every run's writes peaked at exactly 0.0.

| | window fps | paint ms | main CPU % | children CPU % | writes in 95 s | exit |
|---|---|---|---|---|---|---|
| old (GUI thread) | 99 [88-109.5] | 4.5 [4.3-4.8] | 151 [147-167] | 410 [403-468] | 7713-8671 | one of 3 0xC0000409 |
| new (own thread) | 114 [105-118] | 4.3 [4.1-4.8] | 170 [169-172] | 461 [441-464] | 9344-9399 | 0 |

New was ahead in each pair (118/99, 114/109.5, 105/88). Main-process CPU rose with the frames
drawn: 1.53 against 1.49 % a frame. The old writer missed ticks while frames painted. The quit
crash came back with the old code in one of three runs and not at all with the new (4 runs).

## 2026-12-09: the live tap (the visualiser's)

`live_audio.Live._tap_player` asks the player for `setAudioBufferOutput`, which SingPlayer
lacked. Every ask raised AttributeError, after a QAudioBufferOutput had been made as the
player's child. `steer_live_audio` asks every 250 ms while the tap is wanted, which is until
the song's whole-song analysis is in. So each new Sing song left a few dozen of them, and the
visualiser had no live sound from Sing. (Fewer than 500 a 105 s run: the app prints a count at
every 500 and none appeared. Not the 14,000 an hour first estimated: the tap is dropped once
the analysis lands.) Now SingPlayer has the tap, as gapless_player has: the writer sends the
mono mix it writes, vocal taken out, *before* the volume (as Qt's QAudioBufferOutput gets
decoded audio before the output's volume; the analyser reports loudness), stamped with the
song position. It goes to the GUI thread (`_tapped` -> `_on_tapped`, which emits
`audioBufferReceived`). `_gen` moves on at each setSource and setPosition, so sound from before a
seek still in flight is dropped. Test: tests/test_sing_player.py drives `Live.want("mine")`
against a muted SingPlayer. The tap equals the song at its stamped place, back to back, nothing
from before a seek, and the writer off the GUI thread. It fails on the old sing.py. In the app
(perf `sing_tap`, muted): no errors (the old runs logged them repeatedly), the tap fed the
analyser until the song's own analysis took over, and no buffer outputs were left on the player.
Backup: `sing.py.before-1209tap`.

## 2026-12-09: the volume is the output's

As in gapless_player (its notes, same day): the volume was a ramped gain in the samples and was
heard only after the queue (0.2 s and more). Now the samples are written at full level, with
the vocal level still ramped in them, and the volume is QAudioSink.setVolume. `SingOut.setVolume`
pokes the writer (`volume_moved`, a 0 ms single-shot on its thread), and `_open` sets it on a
fresh output. Measured with the inaudible tone, the change landed old +203 / +187 ms after
position(), new -13 / -20 ms. A crossfade through a Sing player now steps at the rate LocalPlayer
sets it, as Qt's own player does. Backup: `sing.py.before-1209vol`.

## 2026-12-10: turning Sing off stops the split

Reported with the debug overlay's process list: a "Sing" process at 7% CPU and 742 MB while
Sing was off. follow.log showed Sing on from 17:39:50 to 17:44:01. After it went off, the child
split on through that song (done 17:47:50, 312 s) and then the one queued next (17:47:51 to
~17:53, ~2 cores), and only then idled out (IDLE). Nothing told the Separator that Sing was off.
`_sing_want` stopped asking, but what was already queued ran on. Turning it off also only
*stopped* the Sing player (`_swap_player` -> `_stop`), so it kept the song's decoded samples
and its vocal (~45 MB each for a 4.5 min song) until the quit. The next load did not free them
either: `_sing_pick` returns at once while the plain player plays.

Now `LocalPlayer.set_sing` starts a `SING_OFF_WAIT` (10 s) timer when Sing goes off, and stops
it when Sing comes back on, so a quick off-and-on keeps the split. When the timer fires,
`_sing_let_go` does three things:
- calls `Separator.let_go()`: the queue is cleared, the child killed mid-song (as `close()` at
  quit) and `_voices` (the last three vocals) cleared. A Voice still held stays in `_held`.
- unloads (`setSource(QUrl())`) each Sing player that is not the one playing and is not in a
  blend. That frees its song, its vocal and any song decoded ahead (`_warm`).
- logs `local-sing-let-go` (`split_stopped`, `players_freed`).
When Sing comes back on, a song's vocal is read from its kept flac, or split anew by a new child
from where it plays, in a new part file. `_listen` now acts only on lines from the current
child, because a child that was let go names the same key as the next split of that song.
Shift+K is unaffected: it refuses with Sing off and stops when Sing goes off.

Tests: tests/test_sing_let_go.py. The wait and the unloading use fakes. The child test runs the
real model on a 15 s tone: stopped after the first chunk, the child exits within 5 s, and a new
split of the same song finishes. Backups: `sing.py.before-1210singoff`,
`local_player.py.before-1210singoff`.

## 2026-12-15: an output that dies is opened again

`_reopen`, as gapless_player's `_no_output` (see there, same date): a Sing player whose headset went stood still for good, and one that could not open its output told it as an error of the song. Constants doubled here (`LOST_STEP`, `LOST_FOR`), so numpy is still not imported with the module.

## 2026-12-17: mono for a headset in a call

The output is opened through `sound_out.float_format` and may have one channel (`_Feed.ch`). See gapless_player.md, same date.

## 2026-12-22: in another key, and recorded

`SingPlayer.set_key` / `keyed` / `key_next`, `_Feed._part`: key_shift.md. Takes: take.md.

## 2026-12-24: smaller, and three ways a split was lost

- The splitting process kept the song as float32 (85 MB for four minutes, about 300 MB while it was made)
  beside the decoded int16 (42 MB). It keeps the int16 alone now and turns a chunk into floats when its turn
  comes; dividing by 32768 is exact either way. Old against new with a stand-in model: the same vocal, bit for bit.
- The child leaves after `IDLE` without a song. A song sent just then was never read, and was told as "the
  splitting process stopped" and not split again. A child that ends by itself (exit code 0) with a song in hand now
  has it sent to the next child, as after a GPU that hung; both go on from the place asked for, not from the start.
- The model's first download: skipping a song while it ran began a second one into the same `.part`; the first to
  finish renamed a file the second had just emptied. One at a time now (`_FETCH`), the name with the process's id.
- `_listen` waits for the child it read from: after each `IDLE` exit it stayed a zombie until the next one started.
- The player's writer looks every 10 ms (`FEED_MS`), not 5: the queue is 200 ms, and the output takes from it every
  ~20 ms. The 100 ms position timer stops while paused.

**The level bar's ends.** The bar is drawn 92 wide and a press was read as if it were 100: 22% along gave 25%, and the
left end 5%. The slack beside it is one number now, `Onboarding.SING_SLACK`, for drawing and pressing. Test:
test_sing_ui.py.

## 2026-12-26: the song decoded ahead was not found on Windows

Turned on mid-song, Sing decodes the song while the plain player plays on (`warm`), and `setSource` takes those samples.
It compared the two paths as text: "C:\\a" from the library, "C:/a" out of the QUrl. On Windows they were never the same, so
the song was decoded a second time after the plain player had stopped, and there was no sound until that was done. Both
sides go through `same_path` now, as the split's already did. Found by running test_sing.py on Windows.
