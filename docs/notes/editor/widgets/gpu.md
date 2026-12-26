# `editor/widgets/gpu.py`

## Lift — 2026-10-25

Docstrings shortened in `editor/gpu.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> The editor's moving parts drawn on the GPU -- see mild-lyrics/gpu_canvas.
>
> Three widgets repaint while the song plays: the waveform under its playhead,
> the sync bar in drag sync, and the line list in preview. In the new look
> all three are glass over the painted backdrop, so every raster repaint of
> any of them also repainted the backdrop beneath -- four full-window washes,
> clipped to the widget. Measured at 1741x880 in preview, each refresh cost
> the list 5.4ms, the waveform 3.3 and the backdrop 2.0: about 90 frames a
> second at most, where the editor asked for thirty.
>
> Each gets a GL canvas laid over it instead. A canvas is composited over the
> window rather than painted into it, so the backdrop under a widget is
> painted once and blended through, and the widget's own drawing runs on the
> GPU. The widgets' paint code is unchanged: `paint_onto(p)` is what their
> paintEvent always did, handed the canvas's painter.
>
> The setting is the editor's "gpu" (auto/on/off), as for the player.

### `relay`

**line 58** — from the docstring, `def relay(win: QWidget) -> None:`

> The setting changed with `win` up: its canvases come off, or go on.
>
> Off is give_up for each, which is what a canvas that never painted
> already does. On cannot just lay them: a canvas added to a window on
> screen never reaches it on KWin Wayland (see lay_over), so the native
> window is thrown away and made again with them already in it -- what
> the player's _remake_window does for its own canvas. The editor's frame
> clock follows the new handle by itself (FrameClock._hook).

### `_Overlay`

**line 105** — from the docstring, `class _Overlay(QObject):`

> Watches a panel laid over the page -- the settings drawer, the toast.
>
> A canvas is composited over the whole window (WA_AlwaysStackOnTop, so
> the glass under it shows through), which puts it over every sibling as
> well: the drawer slid in under the waveform and the list, and the toast
> under the list, with their own drawing showing through the gaps. So
> while a panel is up, each canvas it touches steps aside.

### `GlViewport`

**line 162** — from the docstring, `class GlViewport(QWidget):`

> A scroll area's viewport whose repaints go to the canvas over it.
>
> And which steps aside while it has a line edit in it -- the list's
> word and reading boxes open right on the rows -- because a canvas is
> composited over everything in the window, children included, and would
> hide the box being typed in. The CPU draws the list until it closes.

## 2026-12-26: lag while the screen is being cast

Reported: the editor lags while its window or screen is streamed (Discord), also with nothing going on in it.
Measured in a private headless KWin at 240 Hz, its output cast through PipeWire at 60 fps into an H.264
encoder, a word-dense song. "Late" is the compositor stopped for 25 ms of every 40. Input wait is an event
posted from another thread to its handling, p50 / p95 ms.

| Preview, playing | frames/s | list repaint | input wait | GUI thread |
|---|---|---|---|---|
| cast, before | 99 | 5.7 ms | 2.1 / 14.7 | 90% |
| cast, after | 174 | 0.7 ms | 1.0 / 3.7 | 82% |
| cast and late, before | 50 | 6.0 ms | 8.0 / 22.8 | 52% |
| cast and late, after | 68 | 0.7 ms | 0.1 / 4.5 | 37% |

Paused in Preview: 240 swaps a second and 64% of a core before, 4 and 5% after.

- **Preview standing still.** `_chips_between(t, t)` still named the row of a word the playhead stood in, and
  `_moving` counted Preview as moving, so the list was repainted every refresh. Every swap of a canvas is the
  whole window to the compositor, and to whatever is capturing it.
- **The swap held the GUI thread.** Qt waits for the last frame's callback inside the swap, so a compositor
  that answers late stops clicks and typing for as long. FrameClock waits for that callback itself, so the
  editor asks for swap interval 0 on Wayland as it did on Windows (`no_vsync_wait(paced=True)`). The player
  does not: its Draw ahead is paced by the waiting swap.
- **Two steps a refresh.** The next callback was asked for before the paint had been handed over, and Qt
  answers at once when no frame is on its way. Asked for after the paint now, by a zero timer. A callback
  answered at once all the same is no step, and the timer waits the refresh out.
- **The clock repainted the window.** A plain widget dirty in the same pass as a canvas has Qt add the
  canvases' whole area to what it repaints: backdrop, strip and list, and the list's canvas in full, 28 times a
  second for a 108 x 44 label. `Clock` has a canvas of its own. Its digits sit 1 px higher than the CPU's.
  `repaint()` does not help: Qt puts it off when the last frame is less than a refresh old.
- **Preview repaints the chips being sung**, not their rows; words outside the clip are skipped (`_crosses`).
  Pixel for pixel what a whole repaint gives, at 100% and 125%: 507 and 252 frames compared a song, two songs.

A new widget that changes while the song plays needs a canvas too, or the fourth point is back.

The timer-paced path, which is Windows' too (X11 in the same private KWin, swaps not waiting, 240 Hz, cast, no
audio), 1.2.5.1 against that night's tree:

| | 1.2.5.1 | after |
|---|---|---|
| paused in Preview | 238 swaps/s, 63% of a core | 4, 5% |
| Preview, playing | 127 frames/s, input p95 14.3 ms | 234, 5.6 ms |
| editing, playing | 77% of a core | 49% |

Not run on Windows or macOS; there everything but the swap interval applies. What was left was mostly the
strip's own repaint: audio/waveform.md, same date. The "Frame rate cap while playing" setting lowers the rest.
