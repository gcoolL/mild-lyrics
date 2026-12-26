# key_shift.py, and the song key

## 2026-12-22: a song up or down by semitones

Settings ▸ Playback ▸ Player ▸ Song key, Ctrl+Shift+Up / Down: -6 to +6 semitones at the song's own speed, in Mild Lyrics' own player. Every new song starts at 0; the value is never saved. Repeat-one keeps it.

**Plain songs** (`gapless_player.pitched`, `_sound`): ffmpeg's rubberband with `pitch=`, one pass together with the tempo when both are set. Without rubberband: resampled, then atempo. A key other than 0 takes the engine that decodes through ffmpeg (`LocalPlayer._engine`), as a speed does. The change restarts the decode at the place heard, as a seek does.

**Sing** (`Keyed`): the band and the vocal go through *one* 4-channel ffmpeg, so they stay in phase, and are kept apart after it, so the vocal level still moves at once. It works up to `AHEAD` (20 s) in front of the writer. The old key plays until a quarter second of the new one is made, then a 10 ms fade. A jump inside what is made goes on in it; any other starts a new run there. Where the vocal is not split yet, it waits while the playhead is over `PATIENCE` (1.5 s) away, then passes the song whole.

**Where the sound lands.** Measured as the envelope's best fit, noise and tone bursts at 330 and 880 Hz:

| key | -6 | -3 | -1 | 1 | 3 | 6 |
|---|---|---|---|---|---|---|
| rubberband, ms late | 9.0 | 4.9 | 1.8 | -1.9 | -5.1 | -9.6 |
| resampled + atempo | -12 | -16 | -18 | -20 | -17 | -21 |

`pitched` returns 1.6 ms a semitone, and 18 + 0.7 a semitone. What is left is under 1 ms with rubberband. atempo moves single onsets by up to 20 ms, as its windows fall, so the fallback is not better than that.

**Scoring** (`pitch_score.Run._heard`): the notes sung are moved back by the key before they are judged, so the reference stays the song's.

Tests: test_song_key.py (pitch, timing, Sing's writer into a list), test_song_key_live.py (the real player into a stand-in pw-cat), test_song_key_ui.py.

## 2026-12-26: through Bibby

`_in_bibby` is the way it goes unless Classic is chosen: [bibby.md](bibby.md). What is above about ffmpeg is `_in_ffmpeg`.
