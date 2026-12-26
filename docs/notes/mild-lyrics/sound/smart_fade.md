# `mild-lyrics/sound/smart_fade.py`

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

## 2026-12-08: where a fade-out begins; failed reads tried again; loudness

Three of the bugs the test pass flagged (performance.md):

* **Gentle fade-outs read short.** `out` was measured from the last frame within NEAR (14 dB)
  of the body, so a fade that is slow at first (squared, a dB-linear one) read as its last
  steep part: a 6 s squared fade-out read 2.3 s, "in between". `_fade_start` walks back from
  that frame in FADE_HOP (0.5 s) steps over the loudness smoothed by FADE_SMOOTH (1 s, a
  trailing mean: a centred one reached past the last sound and made every hard stop look like
  the start of a fall) while each step falls by FADE_STEP (0.25 dB), and keeps the walk only
  if it covers FADE_DROP (3 dB). Only for an ending that falls to nothing over HARD or longer;
  one that stops while still loud stays a hard ending.
  On synthetic tails: squared 6 s 2.30 -> 4.85 s, linear-amplitude 6 s 1.45 -> 5.50,
  10 s 2.85 -> 8.90, dB-linear 2.55 -> 3.60 (all now "fade-out"); a hard stop, a 1.2 s
  ring-out, a quieter outro and a slow decrescendo unchanged. On 85 kept songs: 10 move from
  "in between" to "fade-out", none in any other direction.
* **A failed read was kept forever.** A song whose ends could not be read (ffmpeg missing,
  the file still being written) was stored without ends and never asked again while the file
  stayed the same. It is tried again after RETRY (600 s).
* **Old readings.** Stored readings carry `r`, the rule they were read by (READ_REV, now 2).
  One read by an older rule is given while it is read again on the worker, then replaced; a
  re-read that fails keeps the old reading.

`loudness(path)` (new): a file's integrated loudness in LUFS (ffmpeg's ebur128), `{"lufs": x}`.
`Edges(path, reader=loudness, need="lufs")` keeps those the same way; the home page uses it
for Even out volume (local_player.md). Deezer's gain and the measured LUFS of the same songs
differ by under 1.6 dB; a song takes ~0.3 s to measure.

**Writing.** Every song's read rewrote the whole file (up to 5000 songs: ~4.7 ms a song, 11 ms
when it trimmed, holding the GIL on the worker). Readings are now written SAVE_AFTER (30 s)
after a read, the reads since gathered into one write, and at exit (`save`, through atexit,
which the window's exit runs). A read now costs 0.02 ms here. A crash loses at most 30 s of
readings, which are read again.

## 2026-12-24

- `smart_fade.py` `Edges`: Songs' ends by file, read once on a worker and kept on disk; get() never waits. With `reader=loudness, need="lufs"`, songs' loudness the same way. A read that failed is tried again after RETRY: it was kept as unreadable until the file changed. One read by an older `rev` of the reader is read again, its old reading given until then.

## 2026-12-24: "not on disk" for songs that were

Of 102 fades in follow.log three said "not on disk". None was a song that had not arrived; each was a file nobody found.

- A download, or a file of yours, that is the next song: `_fetch_ahead` rightly left it alone, but the crossfade only
  looked among the kept copies and faded into the stream. `_file_of` now looks for it as `_load` does, and `_src_of`
  plays it. For the song playing, `_file_of` says the file being played: a download can land halfway through it.
- The song before it, when it came with no length: `Resolver.key` ends in the length, so filling it in as the song
  loaded gave it another key ("made 4 this|tisoki|0", then "|40"). Its link was unknown from then on, so it was not kept
  once heard. The length it was asked with stays on the row as `src_ms`, which the key goes by.
- Not in those three, but in the same log: songs saved ahead and asked for again for hours (Awaken, Lush Life). The file
  is stored under the upload its link plays; `pick_of` leaves an upload that came with another row (`hand`, set by
  YouTube Music's autoplay rows too). `_heard_file` now also takes the file of the upload a live link would play.
- A song moved up next after the current one started (autoplay reordered, a song queued) was only fetched if its link
  was still to be looked up. `_prefetch_quiet` sets the fetch off as well.
- `_fetch_ahead` marks what it finds as played, so a full store does not shed the next song to make room for the ones
  after it. Not seen to happen; the store here is at its 2 GB cap.

It is still said, truthfully, with Keep heard songs off, in a song's first seconds, and while the next one is saving.
Test: test_next_on_disk.py (the real resolver and store, a fake player).
