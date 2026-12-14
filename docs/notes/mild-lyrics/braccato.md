# `mild-lyrics/braccato.py`

## 2026-12-10 — line changes at 25 fps

The user saw Braccato fall to ~25 fps, mostly on line changes. Benchmarked offscreen on a fake clock, the real window, a copy of their settings, a cached Spicy doc (2fWSwWmKRuyioqIzOzuQGo, 7–25s), 1920×1020, through Qt's GL engine into an FBO on their Iris Xe (their GPU drawing is on) and through raster. Lyrics paint while the column glided: p50 21.4ms, p90 64.8ms, worst 161ms, with ~50 new pictures a frame; still frames p50 6.9ms.

- **Letters rebuilt every frame of a glide.** Lines sit at fractional y, so nearly every letter goes through `lifted_word`'s picture, and those were kept by the sub-pixel offset, which changes every frame of a glide. Now kept by the device row (renderers.md, `_word_picture`, 2026-12-10). Single frames of 60–90 new pictures also came from an early version that kept the exact offset near a pixel's middle; drawing on the chosen row removed them.
- **The glow's tint never kept.** `_glow_tinted` cut the halo to the lit part (a new picture each frame) and then tinted it, keyed by the picture: every tint missed and pushed kept ones out. Now tinted first, against the halo, then cut. `_tinted` keeps the picture's device pixel ratio, which cutting a tinted halo needs; at 1.25× the old 1x copy was right-sized but resampled twice, so the glow there is a touch crisper now (≤19/255 on a test halo). At 1× unchanged.
- **Whole words.** A word whose letters all have one lift and no scale (before it is sung, and once its wave settles: every word but the few mid-wave) is drawn as one picture, dim and lit, instead of one per letter. A word's letters sit at its own shaped offsets, so the glyphs land where they were. Halved `lifted_word` calls (112k → 56k over the run).
- **`boxes` kept.** Built afresh every frame over every line (~0.6ms). The divs and their times are kept per lines list (built afresh on any change, never retimed in place); their places by heights, size, spacing, focus height and the gaps' room.
- Smaller: `blit` and `lifted_word` test `not t.isScaling()` instead of `t.type() in _SHIFTS` (the same test without building an enum, ~3µs a call); `_halo` keys by `font_key`.

After, GL, gliding: p50 5.1ms, p90 9.6ms, worst 31ms, ~3 new pictures a frame; still frames p50 4.5ms. Raster (GPU drawing off): p50 ~13ms, from ~21. 131 frames of 9.8–13.6s against the old files, raster, solid background: identical but for the glow, at most 2/255 (tint-then-cut rounds differently in 8-bit premultiplied).

2026-12-11, the bursts left over (single frames of 12–29 new pictures around line changes, 10–25ms on GL):
- **One picture per word, wherever it moves.** A word picture's top was the pixel at or above the glyph's top, so the baseline sat on either of two rows inside it, and a line in a new state made each word's second picture the first time a glide carried it over a pixel. `_top_of` puts the top a fixed way above the row the glyphs land on: same screen row, same pixel grid, nothing drawn changes. Sideways the key is the offset in 64ths of a device pixel (drawn at exactly that): the float came back as 13.399999999999977 and 13.400000000000091 for the same word.
- **`_warm`.** The 1.5s before a line starts, its resting words are drawn into the word cache, 3 a frame (`Renderer.warm_word`, only where the font sets on rows: there the picture does not depend on where the line is). The frame a line started made every word of it a picture at once.

Worst frame 27 → 16 new pictures, frames with 12 or more 14 → 10; GL p50 3.7ms, p90 7.2ms, worst 23ms over 7–25s. Still identical to the old files but for the glow's ≤2/255. What is left is by design per frame while words are swept: the glow cut to the lit part (`_lit_part`, two a glowing word), the fill edge crossing a letter (`_put`), new halo sizes being tinted; overlapping lines and a held word (18–22s, "beast") stack them. Masking on the GPU instead would drop those, at the risk of seams.

Then done (`blit_faded`, renderers.py): the glow's cut to the lit part and the fill edge on the letter being swept are the kept picture drawn several times, each clipped to a strip at its own opacity (a quarter device pixel, at most 24), instead of a masked copy each frame; the edge letter is `lifted_word(..., fade=)` on the kept sung picture. Strips cut as source rects were up to 180/255 off on a letter's 1–2px edge (they cannot blend across their edges); clipped whole pictures blend as one, and the opacities follow the copy's mask as it was taken at its pixel centres and blended between them. Left over: where the edge and a glyph's own edge fall in the same pixel, masking before or after the blend differs (≤55/255 on one column in a synthetic worst case). 131 real frames against the old files, art panel off, run side by side: worst pixel 15/255, 94 px over 8, none over 16. GL, 7–25s, art panel off, old then new: gliding p50 8.2 → 2.2ms, p90 18.3 → 5.3ms, worst 86 → 17ms; new pictures 17.6 → 0.3 a frame. Spicy's own `_glow` still cuts with `_lit_part`.

The bench's background, sung colour and art panel follow whatever the real player had when the window opened: compare old and new from runs side by side, with the panel pinned (`"panel": false`). Timings vary a lot run to run (the GPU is shared with the desktop); the picture counts do not. Benchmark: the session's scratchpad `bench2.py` (`BENCH_GL=1`, `BENCH_OLD=1` for the `.before-1210braccato` files, `BENCH_SHOTS`).

## 2026-11-09 — hand scrolling

The wheel moved the column 96px a notch in one jump (choppy), and the hold was Braccato's own 25s, which stands in for its web page's resume-autoscroll button; with no button it looked like it never came back. Now the wheel sets a target the top eases to, and the hold is the window's `user_scroll_until`: 4s after the last notch, or with **Resume button** on (Motion ▸ Scrolling) held until the button under the lyrics is pressed, a seek, a new song or a renderer change. The button works for every renderer: classic and amll read the same hold, Spicy skips its cooldown while held and comes back on `release()` even when far from the sung line. Checked offscreen on a fake clock (That's What I Like at 28.5s): eased steps of ~10% a frame at 240Hz, back after 4s with the setting off, held until release with it on (Braccato, Spicy, amll).

## 2026-11-09 — the port

A port of `@braccato/core` (better-lyrics/braccato at 0079206), the renderer Better Lyrics draws with. The numbers are the stylesheet defaults in `styles/variables.css`, `styles/lyrics.css` and `engine/animationConfig.ts`. Its sizes are in rem against a 3rem lyric size, so they are kept here in ems. Braccato is a set of Web Animations seeked to the song, so every word, letter and line state is a function of the song position alone. Only the scroll keeps state, because it runs on wall time.

**Built on Spicy.** `Braccato(Spicy)` takes Spicy's layout (`lay`, the window's own font, ruby and romanisation rows, credits) and overrides `_pitch` (line-height 1.333) and `em`. The em is 48px, narrowed down to 24px in a small window, times Text size. `_lay_width` hands `lay` the content box less 0.25em a side. The registration is one line at the end of `renderers.py`, after Spicy is defined. Import `renderers` first, never `braccato` on its own: `braccato` imports from `renderers`, which then imports `braccato` at its end.

**Lines.** Braccato's line div is a main line with its background vocals under it (0.1em apart), with 2rem of padding above and below. `boxes` groups Mild's lines the same way, times each group from its earliest start to its latest end, and gives it `end` = max(next group's start, own end + 0.05s) (`lineLifecycle`). A line is scale 0.95 about its aligned edge and goes to 1 over 0.166s `ease` at its start, then back at `end`. Lines at rest are pictures (`_still_line`): white at 30%, background vocals at 30% × 0.78, romanisation at 60% in its faint pill. A line is drawn live from its start until 0.5s past `end`.

**Words.** Each timed piece keeps a highlight copy in the sung colour above the dim one.
- Sweep: lit up to `start` and clear at `end`. Both run linearly over 1.6× the piece's length, from 0.1× its length before its stamp, so the clear edge crosses the word exactly over the piece. The soft edge is 0.1 of the word (times Fill softness).
- Letters: a word not in a joining or right-to-left script is swept a letter at a time. `_highlight` is the mask arithmetic of `planLetterMaskSweep` in letter units.
- Wave: each letter rises 0.05em, eased in and out, and settles at 0.02em, eased out, cresting as the sweep finishes lighting it (`wave_plan` = `planLetterWave`). It stays settled until the line's exit. A piece held over 1.5s also grows to 1.11 at the crest.
- Wobble: the first piece of each word moves the whole word +0.05em with scaleX 1.025 at 12.5% of 1s, back by 75%.
- Glow: drop-shadow r = 0.8rem → 0 over max(1.2× the piece, 1.2s), `ease`, at 50% of the glow colour, on the lit part only. It follows Mild's Glow colour setting.
- Exit: at `end` the started pieces jump to fully lit and fade out over 0.5s `ease`. Letters and wobble snap back, as `resetPartAnimations` cancels them.
- Line-synced lines (no pieces) fade in over 0.33s, fully lit, with a 1.2s glow.

**Scroll** (`autoScroll`, `scrollViewport`, `lineScroll`). The scroll clock runs 0.5s ahead of the song. A line is followed from 0.54s before its start until the next starts (or it ends). The column commits a move when a followed line starts on that clock, on a seek, or when hand scrolling ends. The target puts the average middle of the lines still sung (more than 0.5s from their end) at Line height (`focus_height`; the preset sets Braccato's 0.37), then keeps the anchor line in view. The scroll top jumps, and every line in sight at either end glides back with cubic-bezier(0.86, 0, 0.2, 1). That takes 750 + min(n,6)·20 ms above the lead line and 750 + ln(n+2)·80 + (n+1)·20 ms at and below it, scaled toward the lead's time on a seek. The wheel eases the column (24/s toward where the notches sent it) and holds it as the window does for every renderer: 4s, or until the Resume button with Motion ▸ Resume button on. A seek ends the hold.

**Instrumentals.** The note icon from `instrumental.ts`, parsed from its SVG path. It is drawn in the dim colour, then filled in the sung colour through a wave clip that climbs from 78% to -4% of the viewBox over the break. The wave flattens (scaleY 1.2 → 0, ease-in) and swaps between its high and low paths every 1.25s. A cached blur (stdDeviation 5 of 24, 60%) gives the fill its glow. Hide idle gaps collapses it as it does Spicy's dots.

**Background.** Braccato draws only the lyrics. Better Lyrics paints Kawarp behind them, so the Braccato preset sets Background to kawarp (`kawarp.py`).

**Left out.**
- Braccato's own clock lead (`--blyrics-richsync-timing-offset` 0.15s, line-synced 0.115s). It makes up for YouTube Music's delay, and Mild's Output delay already corrects for its own.
- Image highlights, the stage layout, Gecko workarounds and pinned overflowing lines.
- The `.blyrics--translated` row: Mild has no separate translation row.

Mild's knobs that reach it: Text size, Line spacing, Line height, Word pop (wobble and long-word growth), Rise (wave), Fill softness, Glow and Glow colour.

2026-12-13: also Scroll ahead (the preset sets Braccato's 0.5s), Overlapping lines scroll at, Off by one, Nearby lines shown, Depth blur (the preset sets 0), Lost scrolling and Float away. See renderers.md, 2026-12-13.

Checked offscreen on a fake clock (`memory/bench/bench_column.py`, raster, sockets blocked): That's What I Like 28.5–32s, 新時代 1–3s (ruby, romanisation pills, credits), and a gap fixture for the note. During a move the line above settled first and the lines below lagged (232/494 vs 264/520 at the same frame). Raster wall p50 ~7.2ms at 1920×1020 on That's What I Like, 4.9ms on 新時代.
