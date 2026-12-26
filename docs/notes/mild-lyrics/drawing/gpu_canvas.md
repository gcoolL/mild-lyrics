# `mild-lyrics/drawing/gpu_canvas.py`

## 2026-12-09 — the straight canvas keeps its GL functions per context

The editor's taps were waiting 40-200 ms while timing (follow.log `tap-waited`; NF - FEAR at 0.62×, 240 Hz
screen, Iris Xe). Its GUI thread was ~85-90% busy, and a third of it was one line of `_paint_straight`:
`QOpenGLVersionFunctionsFactory.get`, which the comment called a lookup. It costs 2.2 ms a call here (scratch
bench against a real context; the same Python object comes back each time, so it is a cached object
re-initialised, not a new one). Every editor canvas is straight, every frame paid it, and the player's canvas
(not straight) never did.

Now `_gl` holds `(functions, context)`, cleared by `_drop_gl` with `_ms`/`_flat`/`_prog` (initializeGL and
`aboutToBeDestroyed`) and refetched whenever `self.context()` is another one, so the crash the per-frame call
guarded against (a dead context's functions after gpu.relay) stays closed. Bench (hidden canvas,
grabFramebuffer, 1600×300 strip): a frame 7.0 → 3.5-3.9 ms; an empty paint 0.5 ms; moving the view to a new
top-level window (a new context, initializeGL again) and deleting the old one still paints right.
Backup `gpu_canvas.py.before-1209editorlag`.

## 2026-11-28 — "auto" picks the GPU on Windows

`AUTO_ON` (TESTED + "windows") decides auto; TESTED itself is unchanged, so Windows still gives up on a
swap that freezes (STALL_S) and frame-ahead stays "on"-only there. A laptop (Iris Xe, 125%) drew on the
CPU at 1.65 cores with mesh + amll + blur, most of it Qt's pool filtering full-window pictures
(lyrics_gui.md, same date). GPU "on" had already run there at 50+ fps in October. Memory minimal still
forces the CPU (`gpu_wanted`), and the row shows "auto · GPU" or "auto · CPU" as before.

## 2026-10-16 — Windows: no wait for vsync, and a swap that freezes gives up

**Reported** from somebody else's Windows PC with GPU drawing "on": slow, or
crashing, and while recording the window freezes until they tab out. Nothing
else is known about the machine.

**What the code did there.** The canvas never set a swap interval, so Windows
presented with the default of 1, and its OpenGL `SwapBuffers` blocks the GUI
thread until vblank. `frameSwapped`, which the player paints its next frame
from (`_ahead_frame`), only fires after that call returns (Qt's QOpenGLWidget
docs). Qt's own multi-window manual test (`tests/manual/qopenglwindow/
multiwindow`) records about 20fps on Intel's opengl32 driver with blocking
swaps, and 60 with interval 0. Screen recorders hook OpenGL presentation, and
reports of OpenGL apps freezing under capture until focus moves exist. None
gives a confirmed fix.

**Two changes, kept apart on purpose:**

- `no_vsync_wait()` asks for swap interval 0 on Windows (`NO_VSYNC_WAIT`)
  through the default format, before the QApplication in both the player and
  the editor, and on the canvas's own format. The window paces itself with
  its timer there. This is the guess at the mechanism.
- Independent of that guess, every canvas times its swap: paint end to
  `frameSwapped`. Over `STALL_S` (1s) with the window showing, it sets `why`
  and emits `failed`, and the CPU draws until restart, with the reason in a
  toast and in the follow log ("gpu fell-back"). A hide or a minimise in
  between voids the measurement. Off on the verified platforms (`TESTED`,
  Wayland), where a long legitimate wait must not cost a working GPU.

Neither has run on Windows. Offscreen Qt does not composite, so no swap ever
completes here (one paint, no `frameSwapped`). `tests/test_gpu_stall.py`
drives the bookkeeping with a fake clock. To confirm on that PC: the debug
overlay's fps row with GPU on, then a recording. A freeze should now last
about a second and end with "GPU drawing froze for Ns — drawing on the CPU
until restart". If it freezes for good instead, the GUI thread is not coming
back from the swap at all, and only "off" helps there.

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/gpu_canvas.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> The window drawn on the GPU.
>
> Every frame of the player is QPainter calls, and on the raster engine every
> one of them is the CPU filling pixels: at 1920x1080 a frame cost about 11ms,
> which is 90 frames a second on a 240Hz panel however the timer is set. The
> same calls made on a QOpenGLWidget go to Qt's OpenGL paint engine instead --
> a cached picture becomes a texture drawn as a quad, text comes from a glyph
> atlas, a scaled or sub-pixel blit is the texture unit's filtering -- so the
> drawing code does not change and the pixels move to the GPU.
>
> The canvas is a child laid over the whole window, not the window itself.
> The window keeps everything it is: its translucency, the native surface
> apply_clear throws away and makes again, the backdrop, every event -- the
> canvas is see-through to the mouse and never takes focus, so input lands on
> the window exactly as before. The window just stops painting and hands its
> painter to the canvas instead; see LyricsView.paint_onto.
>
> What it does not move is the drawing INTO pictures -- the scene, the
> visualiser's layer, the cached lines -- which is still raster, onto
> QPixmaps, and then uploaded. Those are cached, or small, or both.

### `GpuCanvas`

**line 94** — from the docstring, `class GpuCanvas(QOpenGLWidget):`

> A widget's paint, on a GL surface laid over all of it.
>
> `view` is the widget covered; `paint(p)` draws into the canvas's
> painter and ends it, and defaults to `view.paint_onto`. The canvas
> keeps the view's size by itself. The TTML Editor lays one over a
> widget that only hosts the drawing -- a scroll area's viewport -- and
> hands the paint in from the scroll area; see editor/gpu.py.

### `GpuCanvas._paint_straight`

**line 223** — from the docstring, `def _paint_straight(self) -> None:`

> Paint into a multisampled framebuffer of our own, resolve it,
> and copy it into the widget's through _FRAG.
>
> Our own because the widget's is multisampled and cannot be read
> from, and kept between frames because a partial canvas repaints
> only its dirty rect into it -- the rest is the last frame's, as
> PartialUpdate keeps it on the direct path. The whole of it is
> copied over every frame: a quad is nothing to the GPU.

### `GpuCanvas.__init__` (comment)

**line 103** — before `self.straight = straight`

> With `straight`, the frame is handed over with straight alpha.
> QPainter paints premultiplied, but Qt composites a
> QOpenGLWidget into the window as straight alpha, so whatever
> is see-through is multiplied by its alpha twice: the TTML
> Editor's glass -- chips at alpha 20, row rules, the waveform's
> grid -- all but vanished on screen while every FBO grab here
> looked right. The player's canvas is opaque where it matters
> and keeps the direct path. See _paint_straight.

## 2026-12-08: a family's single weights

`register_fonts` registers a family from its single-weight files (fonts/weights/<name>-<weight>
.v<FONT_REV>.ttf, fetched by lyrics_gui.fetch_weights) instead of its one file where
`singles_wanted`: the file is static (one weight), or on Linux, where a variable file the app
registers itself is only its default face and FreeType over-bolds it (lyrics_gui.md). A family
file registered before its weights came is taken back out (`removeApplicationFont`).
`_REGISTERED` keeps each file's id; `families_of(path)` gives what a family file was registered
as. Used by the window, early_start and the editor (editor/theme.md).

## 2026-12-15: installed fonts loaded from their own files (`register_local`)

Reported: on Windows, Font set to "SF Pro Rounded bold" with the font installed, and everything drawn in Segoe UI. And on Linux, Outfit installed from Google Fonts' zip drew smeared. Both are Qt 6.12.1:

- **Windows, FreeType engine** (`platform_args`). `QWindowsFontDatabaseFT` lists a family only if a value under the registry's `Fonts` key, less "(TrueType)", is the face's name as GDI gives it. Any other name and the family is not there (QTBUG-136804, open). The reporter's "Downloaded fonts 432 B" was `fallback-warm.svg` alone, written for "SF Pro Rounded bold" and Segoe UI.
- **A variable font installed on the system.** Its face is taken for the file's default weight (`calculateActualWeight` reads OS/2: 100 for Outfit), so any bold under 64 px is thickened on top of the bold its axis has. Ink of one line at 40 px, weight 700: 8369 installed, 6336 as it should be; from 64 px up both 6340. Text either side of 64 px looked like two fonts.

Loaded with `addApplicationFontFromData` Qt registers the file's named instances and knows each one's weight, which is how the downloaded fonts are loaded since 12-12. So `register_local(family)` does that with an installed family's files (`local_fonts.files_of`), under its `ALIAS`. Order in `first_family` and `resolve_font`: downloaded, installed and loaded by us, then Qt's own list. Linux does it for variable fonts only, as Qt draws installed static ones right. `WINDOWS_OWN` are left to Qt.

`renamed` takes the untouched tables' checksums from the file instead of adding them up: byte for byte the same on 71 fonts, 316 -> 15 ms for 17 MB.

On the reporter's machine: `python local_fonts.py "SF Pro Rounded"` says what is listed, what would be loaded and what Qt lists.

Run with Windows Python 3.13 and PyQt6 6.12.1 under Wine 11.23 (the `windows` platform, FreeType), fonts put in the registry by hand. Not yet seen on a real Windows, nor with SF Pro Rounded itself:

| installed | Qt's own | loaded by us |
|---|---|---|
| static family, named "… (OpenType)" in the registry | not listed, drawn in Tahoma | right, every weight |
| the same, "… (TrueType)" | listed; 400 drawn in bold | right |
| Outfit variable, 40 px bold | 8371 with the axis, 3709 by setWeight alone | 6336 both |
| Outfit variable, 72 px bold | 6342 with the axis, 1533 (Thin) by setWeight alone | 6342 both |

## 2026-12-24

- The swap watcher (direct_canvas._SwapWatch) sleeps on an event once nothing has been swapped for 2 s:
  it looked ten times a second and read every thread's CPU time once a second, in the tray too. The swap
  sets the event only where it is not set, so a frame pays one check.

## 2026-12-25: the classic canvas on OpenGL ES

On Wayland with NVIDIA 620.85 a context asked for without a type is OpenGL ES 3.2, where before it was desktop GL.
Two things in `gpu_canvas` were desktop only: `_FRAG`'s `vec4 c` had no precision (ES has no default for floats in a
fragment shader: "C7573"), and `_funcs` asked PyQt's GL 2.0 factory, which returns None on ES. A plain canvas needs
neither and went on. A `held` one gave drawing ahead up, and a `straight` one, which is all of the editor's, gave the
GPU up: with "gpu" on, the editor drew on the CPU, said only on stderr. Seen in the editor in a headless KWin: 2 of 3
canvases failed before, none after.

`gl_calls.functions(ctx)` is the one place that asks for GL calls now, for this canvas and `video_gl`: PyQt's on desktop
GL, by name through `getProcAddress` on ES. Desktop GL, and so Windows and macOS, goes the way it went before.

## 2026-12-26: fullscreen on Windows stood still on a shared screen (`screen_row`)

A screen shared through Discord showed the fullscreen window frozen, while it moved for the person sharing. A GL
window that fills a screen is taken by the driver for exclusive fullscreen: its frames go past DWM, and a capture reads
what DWM last had. OBS measured the same with other GL programs on Windows 11 24H2 and later (obs-studio #14021), and
SDL has the driver side of it (#12791): which styles set it off differs by driver, and a window one row short of the
screen does not.

Measured on a Windows 11 26H2 laptop (Iris Xe, driver 31.0.101.4032, 1920x1080, 60 Hz), the canvas in a fullscreen
window with a block that changes every frame, read by two other processes. This driver takes the window only when it is
topmost ("Always on top"); other drivers may not need that.

| topmost, fullscreen | GDI reads that changed, a second | Desktop Duplication, a second |
| --- | --- | --- |
| glwindow, with the border of 11-14 | 0 of 14 | 67 (as fast as it drew: past DWM) |
| glwindow, a row short | 30 of 31 | 60 |
| classic, with the border of 11-14 | 0 of 14 | 67 |
| classic, made layered (WS_EX_LAYERED) | 0 of 14 | 67 |
| classic, a native strip over the bottom row | 30 of 31 | 60 |
| dxgi, filling the screen | 31 of 33 | 60 |

Duplication still saw the frames on this driver; by OBS's counters it does not on others. Not measured: Discord itself,
NVIDIA and AMD.

So the GL never has the last row of the screen. `DirectCanvas.cover` is a row short where the window fills a screen, and
the window paints that row black. The classic canvas is the window itself, so `screen_row.Row` puts a black STATIC child
over the row. Either way the window's own size is the screen's: the taskbar stays under it and Qt keeps it fullscreen.
`direct-short` and `screen-row` in follow.log say when it is on.

The `WS_BORDER` of 11-03 and 11-14 is gone. With the border off the screen it stopped nothing (Krita found the same:
one side has to stay visible), and on a frameless clear window it made the client 1922x1082, so Qt dropped out of
fullscreen and Esc closed the app.

Test: test_screen_row.py, with Windows stood in for.
