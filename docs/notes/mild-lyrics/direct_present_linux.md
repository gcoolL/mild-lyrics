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
