# `mild-lyrics/drawing/kawarp.py`

## 2026-11-09 — Background ▸ Kawarp

A port of Better Lyrics' Kawarp (<https://github.com/better-lyrics/kawarp>,
MIT) as a Background mode, `bg: "kawarp"`, next to Art. It uses the same
cover the Art wall uses (`art_bg`: the still, an animated cover's frame,
or a dropped picture, as `apply_look` picks).

The pipeline, pass for pass:
- `prepare`: the cover goes to 128x128 and its dark parts are tinted toward
  (0.157, 0.157, 0.235) at 0.15 (smoothstep of luma over 0..0.5). Then eight
  Kawase passes run, each four bilinear taps at ±(i+0.5) texels with clamped
  edges. A tap halfway between texels is the mean of a 2x2 block, so each pass
  is four slices of a 2x2 box mean. This matches a literal bilinear-tap
  reference to 1e-7 (test_kawarp). It runs once per cover, ~1.8 ms.
- `render`: Ashima simplex noise, two octaves (0.35 and 0.9 across the
  window) and four fields, at t = time·0.05. It is weighted by
  1 − smoothstep(0, 0.7, distance from centre) and added to the UV, which is
  clamped. Then a bilinear lookup, the vignette (1 − r²·0.3) and saturation
  1.5. The 128px texture is stretched to the window's shape, as Kawarp does.
- Left out: Kawarp's per-frame dithering (it needs per-pixel noise at window
  size every frame) and its own 1 s crossfade between covers. The crossfade
  is the window's Background fade, the same as for the other walls.
- Speed: Kawarp's time runs at 1/s at speed 1. Here it is `scene_t`'s t / 0.06,
  so Background motion 1.0 is Kawarp's default speed.

Cost and fidelity. The reference is the exact port evaluated at every pixel
of a 1920x1080 window. The error is measured after Qt's smooth upscale, over
3 covers × 2 times:
- 128px grid, noise at every point: max 4/255, 6 ms.
- 128px grid, noise on 32 points across, grown bilinearly: max 4, p99.9 3,
  1.7 ms. This is the one shipped.
- 192px grid: max 3, but twice the cost. Below 24 noise points the error
  climbs (16 → 11/255).
- The first coarse-grid version put its points at their own pixel centres
  while `_grow` stretched them to the window's first and last: max 7 even at
  48 points. `_span` puts both on the same span.

It moves faster than the other walls. At speed 1 the worst pixel moves
13/255 in 1/15 s (12 covers, 20 times each; median of maxima 4). So
`SCENE_STEP` holding is useless here (`scene_t` returns t unchanged for
kawarp). `scene_period` lets it rebuild every 1/30 s instead of 1/15. Under
the default 0.65 dim, rebuilds 1/30 s apart then differ by at most 2-4/255 on
screen.

Thread. Built on the GUI thread, a rebuild took 4.3 ms at 1600x900 (CPU path,
div 1): 1.7 warp, the rest Qt's upscale and the veil. At 30/s that is ~13 %
of a core and a 4 ms hitch every 8th frame at 240 Hz. `Warper` builds the
frame one period ahead on its own thread, upscale included; numpy and PyQt
let the GIL go inside their calls. The GUI thread's rebuild is now 0.48 ms
median, 0.76 p90. Only the worker builds frames (it owns the blurred
texture). A new cover or window size waits for one frame. A failed build
answers None, and the wall is drawn as Art, so the GUI thread cannot hang on
it. The `QPixmap` → `QImage` conversion happens on the GUI thread, once per
cover.

Without numpy (`usable()`), `kawarp` draws as Art. The drawer tile shows a
real frame of the current cover (64 px grid), or Art's blobs without numpy.

## 2026-11-09 — Kawarp's options as settings rows

Background ▸ Wall gets four rows, shown only with a Kawarp background
(`KAWARP_KEYS`): Kawarp warp (`kawarp_warp`, 0–1, default 1.0), Kawarp blur
(`kawarp_blur`, 0–40 passes, 8), Kawarp saturation (`kawarp_saturation`,
0–3, 1.5) and Kawarp zoom (`kawarp_scale`, 0.5–4, 1.0). They are Kawarp's
warpIntensity, blurPasses, saturation and scale. Kawarp's own scale goes down
to 0.01, but below ~0.5 the window is mostly the clamped edge colour.
`kawarp.look` clamps all four, so a hand-edited gui.json can't go out of range.
There are CLI flags too, and the presets carry them like the mesh rows.

- Zoom: as in Kawarp's output pass, the warped picture is read at
  (uv − 0.5)/scale + 0.5, clamped. The vignette stays on the window.
- The look is part of the scene key, so a change shows (through Background
  fade) even with motion 0. The worker rebuilds the blurred texture only
  when the blur passes change; any other change waits for one frame.
- Less blur leaves sharper edges, which move further per rebuild: at 2 passes,
  rebuilds 1/30 s apart differ by ~5/255 on screen under the 0.65 dim (vs
  1–4 at 8 passes). It stays at 30/s.
- The drawer tile keeps the default look: it is a preview of the mode, and
  its cache is keyed by the palette.

## 2026-12-13: vignette switch

`look()` takes `vignette` (a 5th item) and `render(..., vignette=)` leaves the corner darkening out when it is False (from PR #13). Backup: `kawarp.py.before-1213prs`.

## 2026-12-24: the last frame let go

`Warper.let_go()` drops the last frame, as big as the window (8 MB at 1920x1080), when the lyrics page's
pictures are let go (`let_go_pictures`). The next frame waits for the thread, as with a new cover.

The parts of `render` that are the same every frame (the meshes, the warp's weight, the vignette) are
0.10 ms of ~3.4 ms with the scaling up, so they are not kept.
