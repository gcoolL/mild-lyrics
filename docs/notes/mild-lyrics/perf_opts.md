# perf_opts.py

Opt-in savings that change the look a little. Every default keeps the look as it
was; the measurements behind them are in `performance.md` (2026-12-08).

**Visualiser frame rate** (`viz_fps`, Settings ▸ App ▸ Performance, 0 = "window",
up to 120). How often the visualiser is redrawn. Below the window's rate the last
picture is shown again in between:

  * `viz_layer` returns the kept picture until `Pace.ready` says the next is due.
    `Pace` keeps its own grid of due times, so 60 averages 60 whether the window
    draws at 144, 165 or 240;
  * `ncs_picture` asks the NCS process (ncs_viz.Worker) for a new sphere at most
    that often. The process draws one sphere per ask, so this is what sets its
    CPU. The art visualiser's NCS asks through the same call.

The music and the lyrics still move at the window's rate; only the visualiser
steps.

**GPU anti-aliasing** (`gpu_msaa`: 4x, 2x, off). The GPU canvas's multisampling
(`gpu_canvas.SAMPLES`, set before the canvas is made; a change remakes the
window as Settings ▸ GPU drawing does). On the Iris Xe at 1600x900 only GPU
memory moved: 170 MB at 4x, 145 MB at 2x, 125 MB off, with the same frame rate,
GPU load and CPU. On an iGPU that memory is RAM. Off, the edges of shapes
(rounded art, the progress bar, circles, the NCS sphere's rim) are stair-stepped.

## 2026-12-08: made

Both settings added by the performance pass (`performance.md`). Not shared with
Share settings (`SHARE_SKIP`): they belong to the machine. Unit tests:
`tests/test_perf_opts.py`.
