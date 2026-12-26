# `editor/stem/separate.py`

## Lift — 2026-10-25

Docstrings shortened in `editor/stem/separate.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> The vocal out of a mixture, with demucs.
>
> What is left of the aligner's separation stage: the model loaded, used and let
> go of inside one call, on the card where there is one and room on it, and on
> the CPU otherwise -- which is several times slower and finishes, and beats
> taking a card out from under a game.

### `_vocals_only`

**line 21** — from the docstring, `def _vocals_only(model, mix, dev: str, seg: float, overlap: float = 0.25):`

> The vocal row of `apply_model(model, mix[None], split=True, shifts=0)[0]`,
> or None if demucs does not offer what this needs.
>
> `apply_model` overlaps its segments into an output for EVERY source over
> the whole song -- four sources, two channels, 340MB for four minutes -- and
> this program keeps one of them. The sum is per source, so a row of it is
> the same numbers whether or not the other three are added up beside it:
> each segment is still run through the model by demucs' own non-split
> path, and only the vocal row of what comes back is weighted into the
> output. The arithmetic is apply_model's, operation for operation, so the
> result is the same to the bit; see there for the weights. A bag of models
> is combined the way apply_model combines it, again for the one row.

## 2026-12-16: "Faster separation" (Spectrogram settings, `voc_quick`, off)

Overlap 0.1 instead of 0.25: 43 windows instead of 51 for a 295 s song. 60 s of audio took
55-59 s against 74-79 s (i7-1255U, CPU); the result differs by -18.5 dB, not judged by ear.
The overlap goes to the child process before the editor's pid. A vocal already kept is used
as it is, whichever setting made it.

Tried for speed and no use: thread counts, need_weights=False attention (already off);
onnxruntime ran the 16 GB machine out of memory. OpenVINO not tried.

## 2026-12-24

The mix was held four times during a separation: by the editor, as a file in the temp
folder (memory on many a Linux), and twice in the separating process. Now once, normalised,
in the process that needs it: about 20 MB a minute of song less in each of the others.
