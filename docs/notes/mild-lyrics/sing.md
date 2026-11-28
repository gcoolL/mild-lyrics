# `mild-lyrics/sing.py`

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
