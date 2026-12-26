# Direct presentation on Linux (`direct_canvas`, kind `glwindow`)

`perf_opts.AUTO_DIRECT["linux"]` stays False until every item below passes on a real
session. Run with `MILD_PRESENT=glwindow`; `follow.log` (who "gpu") says which presenter ran
and why one fell back.

## 2026-12-12: first check, KDE Plasma (Wayland), Iris Xe (Mesa 26.3.1), Qt 6.12.1

Machine: laptop eDP-1 1920x1080@60 + HDMI-A-1 1920x1080@240. Runs were separate
`--no-persist --fixture clouds.ttml --freeze 40 --debug full` instances at 1280x784 (fps cap 60),
with MILD_FRAME_TRACE. The first 3 s were skipped.

| check | result |
|---|---|
| starts: `gpu present kind=glwindow`, then `direct` with the GL renderer | pass (Mesa Intel Iris Xe, GL 4.6) |
| no `direct-failed` while running | pass |
| picture right (snapshot, HUD, lyrics, controls) | pass |
| `MILD_PRESENT_FAIL=glwindow` falls back to classic | pass (`present-fell-back` glwindow -> classic) |
| window closing: `direct-lost` only as the window goes | seen, harmless |
| frame pacing against classic, same size and cap | glwindow 60.0 fps, gap p50 16.70 / p95 18.81 / max 24.6 ms, hand-over p50 0.24 ms; classic 60.0 fps, 16.70 / 18.13 / 25.1 ms, hand-over 0.31 ms |
| clicks, scroll and hover over the lyrics reach the window | **to do by hand** |
| resize, maximise, fullscreen: no stretched or black frames | **to do by hand** |
| mini player, Home and back; clear mode falls back to classic | **to do by hand** |
| hide to tray and back; "Always on top" (window remade: `direct-restart`) | **to do by hand** |
| move between eDP and the 240 Hz HDMI screen; replug | **to do by hand** |
| MSAA 4x / 2x / off | **to do by hand** |
| uncapped at 240 Hz against classic | **to do** |

At a 60 fps cap the two presenters pace the same. The GL window's hand-over is about a
quarter cheaper (0.24 against 0.31 ms), far from Windows' 0.72 against 3.9, because on Wayland
classic already hands over without DWM's copy. The gain should show more at 240 Hz and at full
screen.

## 2026-12-12: auto now means direct on Linux
The user ran the player with gpu_present "direct" for the rest of the day, on both the laptop
screen and the 240 Hz HDMI screen, and saw no problems with input, windows, the tray or moving between
screens. The "lyrics stuck at 0:17" report turned out to be a local_player bug (see
local_player.md), not this presenter. On the 240 Hz screen the user saw little difference: Wayland
already takes classic's frames without the copy DWM makes on Windows, so the saving is a fraction
of a millisecond. With the user's OK, `perf_opts.AUTO_DIRECT["linux"] = True`, kept for the cleaner
path. Any failure still falls back to classic (MILD_PRESENT_FAIL=glwindow checked), clear mode
stays classic, and the setting or MILD_PRESENT=classic turns it off.

## 2026-12-19: the swap let go of the GIL

PyQt's `QOpenGLContext.swapBuffers` keeps the GIL while the swap waits for the refresh. The
classic canvas swaps inside Qt's own compose, so it never ran into this (see lyrics_gui's
`_WakeFilter`, 2026-10-22). In `glwindow` that wait was ~14 ms of every 16.7 ms frame at 60 Hz,
and the music video's frame converter got about one GIL turn per refresh. In the real window in
a headless 60 Hz KWin (rockstar's 23.976 fps song file), 0.9 distinct video frames/s were painted,
the converter took 422 ms wall for 38 ms of CPU, and 93% of a 0.5 ms probe thread's waits fell
inside the present. `_native_swap` calls the same Qt function through ctypes, which releases the
GIL: 23.7 frames/s, the converter at 23 ms wall, waits inside the present at 6%. A bare
swap loop: PyQt 61 swaps/s with the GIL held 101% of the time, ctypes 60 swaps/s at 0%.
`sip.cast(window, QSurface)` gives the `QSurface*` (QWindow's second base, +16 bytes here).
Windows keeps PyQt's call: its swap does not wait (swap_unpaced).

## 2026-12-20 — Slow swaps: findings, and three before falling back

"GL window presenting froze for 1.1s" came up on several days, and none of those reached follow.log (it rotates at 20 MB, keeping one old file). The one stall.log caught (12-19 20:17) had the GUI thread already in `_fail`, waiting for the GIL while it shut the GL window down. That added 2s more to the freeze.

The ctypes swap lets go of the GIL and takes it back before it returns, so a swap's time includes the wait for whichever thread holds the GIL. A 1.1s "swap" can be a worker in a long C call, not the driver.

Now:
- `_SwapWatch` (thread `swap-watch`) tells the two apart. If it runs `SWAP_PEEK_S` (0.5s) into a swap, the GIL is free and the swap itself is waiting, so it takes every stack then, holding the GIL (not faulthandler: see lyrics_gui.md, 11-02). If it never runs, or wakes late, a thread held the GIL, and each thread's CPU from `/proc/self/task` since the last 1s sample names it. A thread newer than that sample is charged all its CPU.
- The findings go to stalls.log (`note_swap_stall`, scrubbed), with a `swap-stall` row in follow.log.
- Falling back takes `STALLS_TO_FAIL` (3) slow swaps within `STALL_WINDOW_S` (120s). One hiccup no longer leaves the session on the next presenter.

Checked offscreen: a sleep in the swap gives "the GIL free" with the main stack. A 1.2s `sum(range())` on a worker names that worker with 1.25s of CPU. On a stand-in canvas with a fake clock, the third stall within 2 minutes falls back, and stalls older than that age out.
