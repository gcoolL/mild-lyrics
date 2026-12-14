# `procname.py`

## 2026-12-07: every process under its own name in Task Manager

Task Manager listed every process as "Python" (pythonw.exe), often twice: the venv's pythonw.exe
is a stub that starts the base interpreter, so each launch was a stub and a real process. It names
a process by its exe's FileDescription, so each role now runs a copy of the base pythonw.exe in
`.venv/Scripts`, its version resource rewritten (`version_info`, UpdateResource):

| role | exe | Task Manager |
|---|---|---|
| lyrics / lyrics-watchdog | Mild Lyrics(.exe / Watchdog.exe) | Mild Lyrics / Mild Lyrics: watchdog |
| sing | Mild Lyrics Sing.exe | Mild Lyrics: Sing |
| plugins / plugin-images | Mild Lyrics Plugins / Plugin Images | Mild Lyrics: plugins / plugin images |
| worker | Mild Lyrics Worker.exe (offload's spawn pool) | Mild Lyrics: background worker |
| video | Mild Lyrics Video Export.exe | Mild Lyrics: video export |
| editor / editor-watchdog | TTML Editor(.exe / Watchdog.exe) | TTML Editor / TTML Editor: watchdog |
| editor-separation | TTML Editor Vocal Separation.exe | TTML Editor: vocal separation |

A copy in Scripts finds `.venv/pyvenv.cfg` one folder up, so it is the venv's Python as ONE
process; Python's DLLs (python3, python311, vcruntime140, _1) are copied beside it. Each copy is
made on first use, rebuilt when the base pythonw.exe changes (`mild-names.json`), and run once
before use (`_tried`): a copy Windows refuses (Smart App Control: editing the resource drops
Python's signature) is marked "bad" and that role stays on sys.executable. `MILD_NO_NAMES=1`
turns it all off.

Wired in: `usevenv.hop(script, role)` goes to the named copy (the .pyw files pass the watchdog
or the program by `supervise.wanted`), and from a windowless launcher starts it and exits rather
than waiting as a "Python" row; `supervise` runs the program under its own name
(`MILD_NAMED_ROLE` stops a second hop); sing, plugins, plugin_overlay, offload
(`ctx.set_executable`) and the video export ask `procname.exe(role)`. Code that swaps pythonw.exe
for python.exe beside it (new_features, updater, local_align) starts from `procname.plain()`.

Checked here: all nine built and described as above (Get-Item VersionInfo); a base-pythonw
launch ends in "Mild Lyrics Watchdog.exe" with sys.prefix the venv and the launcher gone; the
watchdog's child is "Mild Lyrics.exe"; a pool worker is "Mild Lyrics Worker.exe"; Sing split a
song end to end under "Mild Lyrics Sing.exe". Not yet: a full app start from the shortcut.

## 2026-12-08: shorter names, and the editor's separation in its own process

Names shortened (above; `_VERSION` 2 rebuilds each copy the next time its role starts -- a copy
in use cannot be replaced, so that role runs as plain Python until then). The live app had
already started under the names (23:58: Watchdog -> Mild Lyrics -> Worker).

The editor's demucs ran inside the editor, so it could not show apart. `separate.vocal_apart`
(Windows) now runs `vocal()` in "TTML Editor Vocal Separation.exe" (`-m editor.stem.separate`):
the mix and the vocal pass as .npy files in a temp folder, progress as `say` lines on stdout
(UTF-8: pythonw's stdout is cp1252 and garbled the dash), stderr to a file (an unread pipe can
fill and hang it). torch's memory goes back to the system when it ends. The child stops when
the editor does by waiting on the editor's process handle: the first try, a thread reading
stdin until it closed, hung the child at start -- a thread blocked reading a pipe hangs
CreateProcess, which the imports call (`cmd /c ver`). 30 s of audio: 33.9 s, bit-identical to
in-process. A process that cannot start falls back to in-process; one that fails says why.

## 2026-12-08: the visualiser under its own name

ncs_viz's drawing process ran as "worker", so it showed as a third background worker beside
offload's two (the pool holds at most two). It is now its own role: "Mild Lyrics
Visualiser.exe", "Mild Lyrics: visualiser".

Also "search" -> "Mild Lyrics Search.exe", "Mild Lyrics: song search": local_align's yt-dlp runs
(see stream_source.md, 2026-12-08), one process where the console python.exe was a stub, the real
one and a conhost.

## 2026-12-12: the same names on Linux

Linux names a process by its exe's file name (`comm`: ps, top, KDE/GNOME System Monitor), 15
characters at most, so every process was "python3". Each role now runs through a symlink in
`.venv/bin` to the venv's python3 under a short name (`LINUX_NAMES`): mild-lyrics,
mild-watchdog, mild-sing, mild-plugins, mild-plugimg, mild-worker, mild-visualiser,
mild-search, mild-video, ttml-editor, ttml-watchdog, ttml-separation. A link there finds
pyvenv.cfg one folder up as python3 itself does, so it is the venv's Python. Made atomically
on first use (`_make_posix`), tried once (`_tried`), stamped in `.venv/bin/mild-names.json` by
what python3 points at. `MILD_NO_NAMES=1` still turns it off; a Mac stays on sys.executable.

Forked children never exec a named interpreter: `title(role)` sets comm with prctl
(PR_SET_NAME). offload's fork pool calls it in its initializer; the zygote itself starts from
"mild-worker", so its jobs inherit the name. Gates opened for Linux: `usevenv._named` (Linux
always execs into the link, keeping its pid; the start-and-exit branch stays Windows'),
`supervise._child_exe`, ncs_viz's spawn context, `local_align._yt_python`,
`editor/stem/separate.vocal_apart`. The Windows paths are unchanged.

Checked here: the editor started from its menu line (/usr/bin/python3 ttml-editor.pyw) runs as
ttml-watchdog -> ttml-editor; a link lands in the venv with comm its own name
(tests/test_procname_linux.py). The player's own tree waits for its next start.
