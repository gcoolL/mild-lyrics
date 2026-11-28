# `mild-lyrics/braccato.py`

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

Checked offscreen on a fake clock (`memory/bench/bench_column.py`, raster, sockets blocked): That's What I Like 28.5–32s, 新時代 1–3s (ruby, romanisation pills, credits), and a gap fixture for the note. During a move the line above settled first and the lines below lagged (232/494 vs 264/520 at the same frame). Raster wall p50 ~7.2ms at 1920×1020 on That's What I Like, 4.9ms on 新時代.
