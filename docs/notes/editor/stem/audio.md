# `editor/stem/audio.py`

## Lift — 2026-10-25

Docstrings shortened in `editor/stem/audio.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Sound into what the vocal view reads, and back into seconds.
>
> Everything here works at 16 kHz mono on 80 log-mel bands taken every 10 ms,
> read in pairs, so one frame of the vocal map is 20 ms: fine enough that the
> marks sit where the ear puts them, coarse enough that a four-minute song is
> twelve thousand frames rather than four million samples.
>
> Carried over from the aligner's `sync` package when the vocal view came back
> without it. The numbers below are the ones the kept maps on disk were measured
> at; change one and every map in the cache is read at the wrong scale.

### `mel`

**line 25** — from the docstring, `def mel(wave, device: str = "cpu"):`

> (frames, 80) log-mel for a mono 16 kHz waveform.
>
> Normalised per clip, not per corpus. A song's loudness, its mastering and
> the codec it came through all move the whole spectrogram up or down
> together, and none of that is information about where the words are; taking
> each clip's own mean and spread out is what lets a bedroom recording and a
> loudness-war master look the same to the model.

## 2026-12-16: m4a files separated from a 16 kHz mono copy

`read()` falls back to ffmpeg for what soundfile cannot open, m4a above all. It asked for
16 kHz mono, right for the mel but handed to demucs too, so every vocal separated from an m4a
was mono, empty above ~8 kHz and leaked more synth (reported: Feint - Fading Wind). Now the
file's own rate, stereo, float. Vocals kept from before are not redone by themselves:
"separate again" does it. `tests/test_stem_read.py`.

Speed, same day, i7-1255U, 30 s of audio: 2 threads 69 s, 4 57 s, 6 49 s, 8-12 ~47 s;
overlap 0.1 instead of 0.25 40 s but the result differs at -17 dB, so left alone.
