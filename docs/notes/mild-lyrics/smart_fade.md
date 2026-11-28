# `mild-lyrics/smart_fade.py`

## 2026-11-16 — smart fades

After Plexamp's Sweet Fades. Crossfade gains the choice **smart**: how long
two songs overlap is picked per pair, from how the first ends and how the
next begins, instead of one length for all.

What is read (`read`, ffmpeg at 8 kHz mono, about 0.1 s a song): the last
40 s and the first 25 s, as loudness in 50 ms frames.

  * `out`: seconds from where the ending last was within `NEAR` (14 dB) of
    the song's body to its last sound. A hard stop is about 0, a ring-out
    1-2 s, a recorded fade-out several.
  * `trim`: the silence after the last sound (frames 40 dB under the body or
    under -55 dBFS), 12 s at most. The fade is timed to end at the last
    sound, not at the file's end.
  * `in`, `skip`: the same for the start. `skip` is measured and not used
    yet: starting the next song past its leading silence needs a seek on
    the spare player before it plays.

The overlap (`pick`):

| the first ends | the next begins | overlap |
| --- | --- | --- |
| fade-out, `out` ≥ 3 s | anything | `out`, 10 s at most |
| firmer | quiet intro, `in` ≥ 3 s | 0.75 × `in`, 2.5 to 5 s |
| hard, < 0.8 s | hard, < 0.8 s | 0.8 s |
| anything else | | 2.5 s |

`NEAR` was 6 dB at first. On 60 kept songs that called 39 endings a
fade-out (median `out` 5.1 s): a quieter outro is not a fade. At 14 dB it is
23 of 60 fade-outs, median overlap 5.7 s, 11 pairs nearly cut and 21 at
2.5 s. A quiet intro is capped at 5 s because a firm ending over it buries
it. These lengths are judged by the numbers only; nothing was heard.

Both songs must be files on disk (own files, or streams the heard store
kept); otherwise the pair fades 4 s. `Edges` reads each file once on a
worker, never while the caller waits, and keeps answers in
`home/fades.json`. `LocalPlayer._fade_for` asks on every watch of the
song's remaining time, so a pair is usually known long before its end.
Needs ffmpeg and numpy; without them smart is a plain 4 s. Sing, casting
and other speeds have no crossfade at all, as before. `follow.log`'s
`local-fade` row carries `smart` and the length.

Tests: `tests/test_smart_fade.py` (44: made-up sound, a real file through
ffmpeg, the store, the player's watcher with stand-in players).

## 2026-11-17 — seeing that it fades

A crossfade had no sign of its own. Three are added:

  * a pill top left of the lyrics while a fade runs ("Crossfade 6.4 s ·
    fade-out"), filling as the fade goes. It shows even while the other
    pills are hidden (`Home.paint_fade_only`).
  * the Crossfade setting's value names the last change: "smart · last:
    6.4 s, fade-out" or "6 s · last: none, next song not found in time".
    `LocalPlayer.last_fade` is set when a fade starts, and when a song
    ends with crossfade on but no blend (`no_fade_why`: casting, Sing,
    nothing next, repeat one, stop after, listen along, or a stream not
    found yet).
  * follow.log's `local-fade` rows carry the reason (`smart_fade.kind`)
    instead of `smart: true`.

Tests: test_smart_fade 52. The pill was checked in an offscreen snapshot
of the real window.

## 2026-11-21 — the next song's leading silence

`skip` is used now. When a smart fade starts, the spare player is moved
past the next song's leading silence before it plays (`lead_in`): the
measured `skip` less `SKIP_KEEP` (0.15 s, so the first attack is never
clipped), only from `SKIP_LEAST` (0.4 s) up, at most `TRIM_MOST`. A plain
crossfade and gapless play the start as it is: an album's own gap between
tracks belongs to it. `in` is measured from the first sound, so skipping
does not change the overlap.

follow.log's `local-fade` row carries `skip`, and the Crossfade row says
"… s of silence skipped". The spare is sought while paused, then played.
Tests: `test_smart_fade.py` (59). Not heard.
