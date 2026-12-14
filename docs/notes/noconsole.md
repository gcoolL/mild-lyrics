# `noconsole.py`

## Lift — 2026-10-25

Docstrings shortened in `noconsole.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> Start a child program without a console window flashing up in front of it.
>
> Only Windows has anything to do here. Both launchers are .pyw files, which
> Windows binds to pythonw.exe -- no console -- and that is exactly what makes
> the problem: a process with no console of its own gets a BRAND NEW one when
> it starts a console program, and Windows draws that console on top of
> whatever the user was looking at. So fetching a song's audio in the editor
> put a black window over the lyrics for every yt-dlp and every ffmpeg it ran,
> which on a fetch-and-separate is several.
>
> CREATE_NO_WINDOW says not to make that console. STARTUPINFO with SW_HIDE goes
> with it because the two flags answer different halves of the question -- the
> flag decides whether a console is created, the startupinfo decides how a
> window the child asks for itself is shown -- and a child that opens one of
> its own is not hypothetical here: ffmpeg does not, yt-dlp's ffmpeg
> post-processor is another process again.
>
> Everywhere else this is the identity function, so callers do not have to ask
> what platform they are on. That is the whole point of it being here rather
> than spelled out at each of the dozen call sites, which is how it was: one of
> them had the flag, eleven did not.

## 2026-12-08: ffmpeg, ffprobe and deno with no console (`noconsole.DETACH`)

A console program started with CREATE_NO_WINDOW still gets a console, just an invisible one,
hosted by its own conhost.exe: a second process per ffmpeg, and ~30 ms more per start (93.7
vs 63.7 ms median over 45 runs from pythonw). `noconsole` now starts the programs in
`DETACH` with DETACHED_PROCESS instead -- no console, no conhost -- deciding by the program's
name, so `run`/`popen`/`hidden(args)` and `guard()`'s patched Popen all do it with no call
site changed. Only programs that start no console programs themselves: a detached parent's
console children each open a visible window, so yt-dlp (which runs ffmpeg) stays hidden.
Checked from pythonw: ffmpeg and deno run and answer detached, with no conhost beside them;
cmd /c ver still gets CREATE_NO_WINDOW; a caller's BELOW_NORMAL is kept.

Same day: no busy cursor. CreateProcess shows the "working in background" cursor until the new
process opens a window, or for seconds if it never does; each deno (yt-dlp's JavaScript) spun
the cursor over the player. `hidden()` and `guard()` set STARTF_FORCEOFFFEEDBACK (0x80) on every
child's STARTUPINFO.
Still spun after that: multiprocessing (offload's workers; the visualiser's process, which ends
after IDLE_STOP unasked and starts again when wanted) calls _winapi.CreateProcess itself with no
STARTUPINFO. guard() now wraps _winapi.CreateProcess too: a start with none gets one carrying
NO_FEEDBACK. Checked by spying under the wrapper: spawn 0x80 (was none, child ran and exited 0),
ffmpeg/deno 0x181, plain subprocess 0x180.

## 2026-12-12: `app_id` on Linux

`app_id(name, display, desktop)`: on Linux `desktop` (the .desktop stem) becomes Qt's desktop
file name -- the Wayland app_id -- before the QApplication is made, so the task manager shows
the app's own entry, name and icon. The editor never set one and showed as a bare window;
editor/app.py also sets it beside its application name. Checked with a KWin script: the
editor's window now reports desktopFileName "ttml-editor", as the player's "mild-lyrics".
