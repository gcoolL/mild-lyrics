# `mild-lyrics/pitch_score.py`

## 2026-11-16 — pitch scoring in Sing

After UltraStar Deluxe and Performous. With Sing on in the own player and
the song's vocal split, Shift+K scores your singing: a lane at the bottom
shows the current line's notes as bars on time, your pitch as a trail, and
the last line's rating (Perfect, Great, Good, Missed) with the score.
Shift+K again stops and says the total. Not saved.

**The notes.** `yin` (numpy, all frames through one FFT each: 10 ms hop,
40 ms window, 70-1000 Hz, threshold 0.15, an RMS gate) reads Sing's
`<key>_vocal.flac` at 16 kHz on a worker thread: 0.7 s for a 147 s song
here. Kept as `<key>_pitch.f0` beside the vocal and used while it is newer
than the vocal. A syllable's note is the median over its span, none when
the vocal is sung for less than a third of it. Ad-libs, untimed lines and
credits have no notes. On tones the tracker is within 0.03 semitones; on a
real split vocal it calls 45% of frames sung, 1.6% of frame-to-frame steps
are octave jumps.

The plan had the track made inside the splitting process; it is made in
the app instead, from the finished file, which kept `sing.py` unchanged.
Not removed by `Store.shed` (its glob is `*.npy`/`*_vocal.flac`); about
50 KB a song.

**Your pitch.** The default microphone through `QAudioSource`, in the
voice chat's format choice (`voice.Devices._format`, `_samples`,
`_Resample`), pitched every 10 ms. Each batch is stamped at its first
frame's middle on the wall clock, and placed on the song's time by the
window's clock. Nothing heard is kept or sent anywhere.

**Judging.** Octave-folded: a note sung an octave off is the note
(`fold`), within `NEAR` 1 semitone. A syllable counts when 4+ frames were
sung in it and half of them on its note; a line's rating is the share of
its syllables. The score is 10000 × notes hit / notes judged. Going back
in the song forgets what was sung and judged after the new place.

**Lag.** Microphone and output delays put your singing late by an amount
nobody knows ahead. Every 4 s, once 150 frames were sung, the lag in
-0.3..0.3 s that puts the most frames on their notes is taken
(`Scorer.measure_lag`); a test with 240 ms finds it within one 20 ms step.

Only where Sing works: the own player, 1x, not casting. Headphones are
needed: speakers playing the song into the microphone score the song.
Sing switched off, another song, or another player ends it.

Tests: `tests/test_pitch_score.py` (25: tones, targets, judging, lag, the
mic's framing, one real vocal), `tests/test_pitch_score_ui.py` (11, the
real window offscreen with a stand-in microphone). **Never run with a real
microphone or a person singing.**

## 2026-11-17 — catching a weaker voice

The mic went through the reference's own gate: RMS above 0.01, and YIN's
dip under 0.15. A laptop or headset mic often sits under that level, and a
hoarse or breathy voice rarely makes so clean a dip. Then nothing was heard
at all. The mic now has its own:

  * `MIC_THRESH` 0.3. The octave check and the per-note share still keep
    stray readings from scoring.
  * The gate follows the room: 2.5 times a noise floor taken from the 10th
    percentile of each chunk's frame RMS, never under 0.0015. It falls
    quickly toward a quieter room and rises slowly, so singing does not
    raise it.
  * A level meter and a word on the lane: "hearing you", "hearing you · no
    clear note" (loud enough, no pitch) or "not hearing you". This tells a
    quiet mic from an unclear note.
  * Settings ▸ Player ▸ Sing ▸ Pitch scoring tolerance: easy (2
    semitones), normal (1, as before) or strict (0.6).

In the test, a 220 Hz tone at 0.006 amplitude, with breath noise at 40% of
it, gave no pitch through the reference's gate. Through the mic's gate,
more than 60% of frames read the right note.
Tests: test_pitch_score 30. Still never run with a real microphone.
