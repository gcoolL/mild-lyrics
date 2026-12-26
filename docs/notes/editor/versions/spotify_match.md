# `editor/versions/spotify_match.py`

## Why — 2026-12-10

A TTML made against a local file can sit off on Spotify, whose copy of the
song may start earlier or later (another master, a different lead-in, a
fetched copy that is not Spotify's). The Offset dialog could shift the lines
by a typed amount, but nothing said what the amount was. Asked for: an offset
of the TTML against the Spotify version, with Spotify open on that song.

## How

- **Spotify's side, nothing played.** One `Runtime.evaluate` on the debug port
  (`spotify_dom.connect`): the playing track's uri and names from
  `Spicetify.Player.data`, and `Spicetify.getAudioData(uri)`'s segments
  (start, loudness_start, loudness_max_time, loudness_max, loudness_end). The
  same analysis `Beat` reads. Playing or paused, either works; the song only
  has to be the one loaded. No Spicetify, no track (podcast, ad) or no
  analysis are each said in words. Names are given only when the uri asked
  about is the one playing (a uri passed in gets blank names).
- **Rows at 200 a second** (16 kHz, 32 ms frames, 5 ms hop), two of each:
  - onsets: Spotify's segment starts as Gaussians (10 ms), weighted by the
    attack (loudness_max − loudness_start + 1 dB); the file's spectral flux
    (log magnitude, rises only), a row standing for its frame's centre.
  - loudness: the dB envelope the segments describe (start level, peak at
    loudness_max_time, on to the next start); the file's frame level in dB.
    Both less their own 3 s moving average.
- **Overall shift.** FFT cross-correlation of each pair over ±60 s, scaled by
  the overlap, z-scored and added; the onsets alone then place the peak
  within 0.25 s of that, to a fraction of a row (parabola). `ratio` is the
  peak over the best one at least 0.3 s away.
- **Stretches.** 20 s pieces of the file every 10 s, each looked for within
  ±1 s of the overall answer. A stretch agrees when it lands within 30 ms and
  its onsets correlate ≥ 0.25 there (same song 0.37–0.82, another song up to
  0.38 at its best lag).
- **Verdict** (`why`):
  - `sure`: ratio ≥ 1.25, ≥ 60% of the stretches Spotify covers agree, and it
    covers ≥ half of them.
  - `speed`: the stretches near the answer lie on a straight line (median
    residual ≤ 15 ms) sloping ≥ 10 ms a minute: the two run at different
    speeds, one shift fits only part.
  - `edit`: not sure, but ≥ 40% of all the file's stretches agree: the copies
    differ inside (a cut, an extended part). The dialog says from where to
    where the shift fits.
  - `unlike`: anything else. The dialog offers no Use then.
- `delta` is what to add to times on the file to put them on Spotify's copy:
  the Offset dialog's sign (`ops.shift`). `BIAS` stays 0: see Checked.

In the editor: Timing ▸ Offset… ▸ **Match Spotify**, beside Measure. The file
is the player's (`audio_path()`, else the waveform's), so a TTML timed on a
local file is compared with what Spotify has loaded. Use puts the answer in
the box; OK shifts the selection, or every line. When the editor follows
Spotify itself, the file is the aligner's fetched copy and the dialog says
that lines tapped along to Spotify are already on its clock.

## Checked — 2026-12-10

Live Spotify on the debug port (nothing played; the analyses were asked by
track id) against the five copies in `fetched/`:

- Four are Spotify's length to the millisecond: −1, −1, −3, −5 ms. That is
  the whole bias; left at 0. Stretches agree to 1–2 ms (median).
- The fifth (64Ogq…, 4 s shorter than Spotify's) reads −35 ms on every
  stretch: a real difference between the two copies.
- Known shifts (the copy trimmed or padded): −40, −1.5, −0.6, +0.137, +7.3,
  +25 s found within 1–5 ms of the truth (that copy's −35 ms aside).
- Low-passed at 3 kHz, clipped and with noise: still sure, within 3–8 ms.
- Each file against another song's analysis: never sure, all `unlike`
  (ratios 1.02–1.22, at most 5 of 13 stretches).
- 8 s cut out at 60 s: `edit` twice (with the shift that fits the larger
  part), `unlike` once (a repetitive song placed 59 s off, 4 of 11 fitting).
- Resampled 0.1% fast: `speed`, 59 ms a minute (true 60).
- About 1–2 s a song in all (0.6 s of that is Spotify's answer).
- The dialog itself, offscreen on a stub: Match Spotify → Use → OK shifted
  every line by +0.417 / −2.503 s for copies shifted +0.42 / −2.5 s.

Not tried: the dialog in the running editor by hand; Linux (needs Spotify's
debug port and Spicetify there too).

Test: tests/test_spotify_match.py, offline. A made-up song of tone bursts with
the segments Spotify would give it: shifts of −25 to +7.3 s come back within
3 ms of each other, and another made-up song's analysis is `unlike`. Its zero
reads +9 ms: the flux sees an exact burst start that early, and Spotify's
segment starts lead by about as much (real copies read −1 to −5 ms), so only
that zero is checked loosely.

## Warp — 2026-12-11

Asked for: where the two copies run at different speeds, warp the lines to
Spotify's rather than only saying how far they drift. `match()` now answers
with `warp` = {scale, at, ratio, stretches, agree, spread_ms, alike}, meaning
Spotify's time = scale × the file's + at, when the warped match is sure.

- When it is tried: the plain match is not sure, or it is sure but its
  stretches drift ≥ 10 ms a minute. The first speed is the stretches' clean
  line where there is one; otherwise `_speed_search` tries the loudness
  cross-correlation over speeds 1 ± 2% every 0.05%, and also round the two
  lengths' ratio (± 2%) where that is past 2% and within 50% (sped-up and
  slowed versions).
- Refining: the file's rows are put on the scaled timeline (`_scaled`,
  np.interp) and matched again (`_once`); what slope is left is folded into
  the scale, up to five rounds, until it is under 2e-5 (1.2 ms a minute).
  `at` is that last match's onset-placed shift.
- Offered only when the warped match is `sure` and the speed is ≥ 10 ms a
  minute off; `why` is then "speed" and `drift_ms_min` comes from the scale.
  A plain "sure" with no drift never gets a warp.
- `ops.warp(doc, rows, scale, at)`: every time t → max(0, t·scale + at),
  on the same rows `shift` touches (syllables, backing voices, line spans).
- Dialog: a "Warp to Spotify's speed: times × …, plus the shift in the box"
  box appears ticked with a warp. Use puts the warp's shift in the box while
  it is ticked, the plain (mid-song) shift while not; ticking it swaps the
  box between the two if it still holds the other. OK with it ticked warps
  the selection (or every line) by the factor and the box's shift.

Checked (the saved real analyses of yesterday; Spotify was closed today):
- Four real copies played ×1.001, ×0.997, ×1.01, ×0.98, and ×1.003 from
  1.2 s in: all "speed", warped times within 0–6 ms of the truth at 10, 60
  and 120 s (the copies' own −1…−5 ms included); 0.4–2.6 s each.
- ×1.15 and ×0.9 (found from the lengths): within 0–5 ms; 1.6–4.0 s each.
- Unchanged copies, wrong songs and the 8 s cuts: no warp, verdicts as
  before (sure / unlike / edit).
- Dialog offscreen on a stub: ×1.003 + 0.8 s gave ×1.002996, +0.799 s;
  unticking after Use put the plain +0.900 s in the box and OK shifted;
  ×1.15 gave ×1.14999; a same-speed copy showed no box.
- `ops.warp` on a parsed TTML: every syllable, the backing "(yeah)" and the
  line spans = t × 1.003 + 0.8; the written TTML's body dur follows.
- tests/test_spotify_match.py: warps of ×1.003 (+0.6 s), ×0.99, ×1.15 within
  4 ms at 5/60/120 s; a plain shift is not warped.
