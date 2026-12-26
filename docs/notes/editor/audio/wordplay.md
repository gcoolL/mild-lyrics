# `editor/audio/wordplay.py`

## 2026-12-23, later: room around the word, and a light on it

Cut at its exact edges a word sounded clipped at both ends: a consonant starts a little before the time a word is given, and a vowel rings past it. The word itself is still whole and at full level, and 40 ms before it (`BEFORE`) and 60 ms after (`AFTER`) are now heard as well, faded in and out over all of that. They are lengths as heard, so half as much of the song at 0.5x. `_hear_word_there` (Spotify, no file) starts and stops that much wider too, without the fades.

The block on the strip fills from the left as the word plays, ringed (`Wave.light`, `_box_alone`). While it does, `_box` draws that block unlit even when it is the word being timed or under the playhead: those are filled whole, and the progress did not show on them. The place comes from what the output has taken of the word, steered as gapless_player's `_mark` is, less the output's delay (`out_delay`, and the one set by hand). Against the recorded sound on the private PipeWire it ran 8 ms ahead, spread 1 ms. Frames run at the full rate while a word is playing (`Editor._moving`). A word edited away while it plays loses the light.

## 2026-12-23: a right-clicked word plays by itself

Goal: a right click on a timed word in the strip plays that word, nothing before or after it, and the song stays where it is.

Before, `Editor.hear_word` sought the player to the word, played, and paused it from `_frame` once the clock passed the end. The song's place was lost, and the stop was only as exact as a frame plus what the output had queued.

Now the word is cut from the heard file (`player.heard()`, so the separated vocal when that is what plays) and played through an output of its own, on its own thread. The song is paused first if it was playing, and stays paused where it was: resuming by itself would put more sound right after the word. Play, a seek, a scrub, another word or a change of source cuts the word off.

- **The cut.** 0.25 s more is decoded either side and cut off by frame count, so a lossy codec's first frame after a seek is never in the word. Against a full decode it lands within 1 frame at 48 kHz (wav, flac, m4a, mp3 VBR and CBR, opus, ogg). A 2 ms fade at each end, inside the word, keeps the cuts from clicking.
- **Off 1x** the word is cut first and stretched afterwards, alone in silence. Cut out of a stretched song, the stretcher's smear let the word before it through for 35 ms at 0.25x. A little silence is kept around it (`SMEAR`) so its own smear is not cut.
- **Silence** goes before (`LEAD`, for an output that swallows its start) and after (`TAIL`, so stopping the output never cuts the word).
- **Spotify.** With a copy of the song on disk, the word comes from that, once Spotify's own queue has drained (`DRAIN`). With none there is nothing to cut from: `_hear_word_there` seeks the player, stops at the word's end and goes back to where it was, only as exact as Spotify's clock.

Checked on a private PipeWire with a null sink, recording what the real editor put out for real right clicks: words of 420, 180, 1300 and 350 ms came out as 420.00, 180.00, 1300.00 and 350.00 ms of exactly those stretches of the song, the playhead unmoved. Decoding takes about 50 ms, and about 90 ms more off 1x. Not heard by ear.
