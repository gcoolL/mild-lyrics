# `mild-lyrics/popups/debug_hud.py`

## Lift — 2026-10-25

Docstrings shortened in `mild-lyrics/debug_hud.py` on 2026-10-25. The full text of each is kept here under its function's name; the line numbers are that day's, after the shortening.

### module docstring

**line 1** — the module docstring

> The debug overlay: what the window is doing, drawn in a corner of it.
>
> Three levels past off, each the one before it with more added:
>
>     minimal    the frame rate, what a frame costs, and how long this song's
>                lyrics took and whose they are
>     standard   every source the walk asked, what each one said and how long
>                it took; the phases of the load; the player and the offset
>     full       the frame timer's own target, the caches, memory and threads,
>                the cover's load time, startup, recent loads, and what the
>                look-ahead had already fetched before the song came on
>
> Two halves, on two sides of a thread line. TRACE is filled in by the fetcher
> and by the walk's own threads as a load happens -- it is a lock and a few
> dicts, and costs nothing anyone could measure next to the network request
> each entry stands for, so it records whether the overlay is up or not and a
> song that is already playing has its story when the overlay is turned on.
> Hud is the GUI-thread half: it times the paints and draws the box, and does
> nothing at all while the level is off.
>
> The box is drawn into a pixmap four times a second and blitted every frame,
> so the overlay's own cost stays out of the paint cost it reports.

### `Trace`

**line 85** — from the docstring, `class Trace:`

> What each song's load did, written from any thread.
>
> A load is begun and ended by the fetcher. Between the two, every provider
> the walk asks reports in through `asked` -- on the walk's own threads,
> which is why everything here is under one lock. Asks that land for a song
> with no load begun are the look-ahead warming it; they are kept apart, in
> `ahead`, so the load that follows can say its answer was already on disk
> rather than look as if it asked nobody.

## 2026-12-08: each process, as Task Manager lists them

The full level now has a table under the memory row: one line per process of the player --
the tree under the topmost of its own ancestors (the watchdog), plus any process running one
of procname's named copies (the editor, its vocal separation) -- named as Task Manager names
it, with CPU (share of all cores, as Task Manager), private memory, the busiest GPU engine and
dedicated + shared GPU memory; this process marked `›`, a total under it. `proc_stats.py`
reads it with ctypes (Toolhelp, GetProcessTimes, GetProcessMemoryInfo, and PDH's "GPU Engine"
/ "GPU Process Memory" counters), once a second on its own thread, only while the overlay
asked in the last 4 s. Windows only; elsewhere the table is left out. A sample takes ~20 ms;
PDH's first open ~1.3 s, on that thread.

Same day: the table showed four background workers where the player has two. The other two
were a pool built by `skip_entry.py`, a script run from a shell, which imports the player's
modules and so gets named workers of its own; the table had taken in any process with one of
the names. Now only trees: the player's own, and those of any other player or editor
(`proc_stats.TOP`). Labels drop the "Mild Lyrics: " prefix, which had cut them off.

Same day, later: the table once listed all 59 of the session's processes (claude, svchost,
WindowsTerminal...). A parent pid is only a number: the launcher had exited and its pid was
free for any program to take, and the walk took a stranger's tree for ours. `_family` now
steps up or down only to a process that started before its child, climbs only through our
programs and Python, and past `CAP` (40) believes only the named processes. A simulated
reused-launcher pid with 30 children now gives watchdog, player, worker.

Grouped like Task Manager: one row per name with a count (`background worker ×2`), each
conhost.exe counted in with the program it hosts, `.exe` dropped, sorted by memory; CPU left
blank until a process has been sampled twice. deno.exe (~250 MB, short-lived) is yt-dlp's
JavaScript runtime solving YouTube's player challenge on a lookup (`ytdlp_fresh`).

## 2026-12-24

- The overlay's own memory is read on a thread: smaps_rollup took 10.6 ms on a ~500 MB process.
  proc_stats reads a process's start time from /proc/<pid>/stat alone (`_created`), so a sample no longer
  reads smaps_rollup twice for each process.
