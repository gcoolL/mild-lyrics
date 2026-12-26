# scrub.py, scrub_voice.py

## 2026-12-26: a player that is only followed is paused under the scrub too

A local file always was. Spotify, and Mild Lyrics' player where it is followed, played on between the seeks. `_scrubbed` pauses it
once the press has moved DRAG_PX (3 px), so a click still only jumps, and `_scrub_ended` starts it again unless something
else has by then. Test: test_scrub.py, the last six.

## 2026-12-26, later: static

The first version crackled. Two causes, neither in reach of a test signal that is one quiet tone under a tidy pointer:

- **Over full scale.** Any vocoder moves the phases of a mix against each other. On six kept songs the scrub's sound peaked 0.4 to 4.7 dB over, up to 0.5% of the samples of a loud one cut off by the output. The grains before it could not do that. `Limiter`: the gain each 32 frames need, joined by lines, looked at one part ahead (0.7 ms, aimed for as the rest), back over 80 ms. 0.1 to 0.5 dB quieter on those songs, 1x untouched. Bibby had the same in slowed playback, words and other keys: [bibby.md](../../mild-lyrics/sound/bibby.md).
- **The place jumped from block to block.** A mouse says up to 1000 places a second, but they are read between the window's paints, several at once. Timed as they were read, their line had the wrong slope, and run on it threw the place 10 to 23 ms off and back every 8 ms on a perfectly steady drag. So `Clock` takes the event's own time (whole ms on a clock of its own: the quickest event gives the difference), and `Aim` fits the longest stretch, of 200 ms down to 20, over which no point is further off than 1 ms of the speed. At 1x and 0.3x the jumps are 0.1 to 0.3 ms (99%), on a hand's path 11 to 17 where they were 16 to 39: the hand's own changes of speed. Windows' event clock ticks every 15.6 ms, worse than the time of reading, so that is kept there with 4 ms allowed: 1.3 ms at 1x, 10 on slow drags behind slow paints.

Whether it has stopped is told by when events are *read*, one and a half of the longest gap between the last reads: told by their own times, a slow paint counts as a stop and the level flutters.

Checked in the real window with its GPU canvases in a private KWin at 240 Hz, with such a mouse: the output never ran dry, places as in the table below. Where it does run dry, follow.log has a `scrub-dry` row (times, seconds queued).

## 2026-12-26: the sound keeps up with the pointer

Scrubbing sounded behind, and in part it was not heard at all. Measured in the real editor on a private PipeWire: a pointer dragged along a set path at 240 Hz over a song that is one rising tone, so the pitch recorded is the place in the song. The recorder's own delay is taken off.

| the drag | old grains, behind by | Bibby, behind by | now, behind by | now, from the pointer (median / 90%) |
|---|---|---|---|---|
| steady, 1x | 90 ms | 104 ms | 0 ms | 1 / 2 ms of song |
| to and fro, 1 Hz | 96 | 76, silent 53% of it | -4 | 6 / 13 |
| slow, 0.3x | 82 | 254 | 8 | 3 / 3 |
| quick, 3x | 94 | 130 | -4 | 10 / 12 |
| to and fro, 2 Hz | 92 | 148, silent 65% of it | -2 | 7 / 15 |
| backwards, 1x | 98 | 102 | -8 | 9 / 9 |

First sound after the press, moving at once: about 15 ms (27 before). The song stops 20 ms after the press, as before. After letting go it is back within 0.1 s, about 40 ms of that silent (about 70 before). With the spectrogram on and 10 ms of work in the window every frame: no more than 5 ms worse, the output never dry.

On an output that holds the sound back 30 ms and says so (pw-loopback with a ProcessLatency): steady 1x 2 ms from the pointer, slow 2, quick 14, backwards 10, to and fro 17 at 1 Hz and 26 at 2 Hz. Turns cost more the later the output is, a steady drag does not. First sound 43 ms after the pointer moves, 30 of them the output's.

**Why it was behind.** The old motion chased the pointer: its speed eased over 50 ms, its place over 150, on top of what was queued and the output's delay. Nothing that starts from where the pointer *is* can be on time, as it is heard later than it is made.

**Aim.** A line through the pointer's last points, run on to the moment the block is heard: what is queued, the output's delay, half a slice of the vocoder. A steady drag has no lag at all; a turn is overshot for as long as that takes. Tried on paths of a hand's kind (moves that start and end at rest), for the mean distance from the pointer: a fit over 20 ms with at least 3 points, 7 to 12 ms of song; with no aim, 44 to 60.

- *Whole pixels.* X11 and Windows tell the pointer in whole pixels (Wayland in 256ths), 5.7 ms of song each on a wide strip. Over 20 ms that is all steps: 1182 cents of wobble with the pitch let go. So the fit is as long as the path is a line within 0.6 pixel, from 200 ms down to 20, and tape closes on its place over 40 ms, not 20: 18 to 43 cents (the old one 58). How far off it may be is `Wave.scrub_step`; a pointer that says finer places has only the time's part of it.
- *Far outputs.* It aims 150 ms ahead at most. Up to 100 ms of output delay aiming all the way is best; at 200 ms the cap is 110 ms of song from the pointer instead of 129 on a hand's path, if 418 at the very worst and not 362.
- *Stopped*: no point for one and a half of its gaps and 10 ms. The sound is held where it was while it fades over 50 ms, never run back.
- 5 to 11% of the time a hand's move takes is silent, at its slow first and last pixels.

**Vocoder**, for the pitch kept: slices of 32 ms taken from the song in memory at the places asked for, the phases turned on by what the song itself turns in one hop (Puckette). It has no speed and nothing read ahead, so turning round costs nothing. At 1x it is the song, sample for sample. Distance from the song's spectrum on six songs, against the grains before it: 4.1 / 3.8 / 3.4 / 4.4 / 4.5 dB at 0.15 / 0.4 / 0.8 / 1.6 / -0.6x, the grains 4.4 / 4.1 / 3.6 / 4.6 / 5.0. A held vowel's level moves 0.8% at most. 1.3% of a core.

**Not Bibby.** It is made for a song played at a steady speed: it reads ahead, fills up before it sounds, and does both again on every turn. It was in here for part of the day.

**The output.** PipeWire gives Qt's sink blocks of 21.3 ms, and a queue shorter than one runs dry. libpipewire reads `PIPEWIRE_LATENCY` as a stream starts, so it is set around `sink.start()` and taken away again: blocks of 5.3 ms, and 14 ms queued is enough. Elsewhere 25 ms. Where it runs dry the queue grows by a quarter, to 50 ms at most, and that is kept for the next scrub on that output. The output is opened at the press and closed when the sound has faded: keeping it open gained nothing (15 to 22 ms to the first sound, 10 to 24 opened each time).

The smaller blocks change what `out_delay` reads for the whole graph. `hold` keeps the song's clock on its own reading while a scrub is open, `at_block` turns that reading into the scrub's: cards count one block in it, effects chains and other virtual outputs none, one and a half or more. On Windows and macOS there is no reading: the scrub trails there by what the system mixes ahead.

**A song not decoded yet** at the press is heard as soon as it is, under the same drag (`_scrubbed`); until then the player seeks, as before.

Tests: test_scrub.py (drags on a made-up clock with all three kinds of pointer, pitch, level, the output, the editor's side), test_bibby.py for the rest. Not judged by ear, not run on a real headset, Windows or a Mac.
