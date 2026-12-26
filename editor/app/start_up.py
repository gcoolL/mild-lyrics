"""The program: arguments, the crash log, and the window shown."""

from __future__ import annotations

import atexit
import os
import sys

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from ..saving import backups
from ..start import read_lyric
from ..widgets.server_first import at_start
from .window import Editor


def _watch_for_crashes(win: "Editor") -> None:
    """Started by supervise.py's parent: tell it what is open, and after a crash
    open it again -- the last autosave (30s at most) when it had unsaved work."""
    import supervise as SV
    from viewer.crash_log import LOG_FILE

    if not SV.supervised():
        return

    def tell() -> None:
        SV.up(log=str(LOG_FILE[0]) if LOG_FILE else None,
              lyric=str(win.path) if win.path else "",
              audio=str(getattr(win.player, "path", "") or "") if win.player.kind == "local" else "",
              dirty=bool(win.dirty and win.doc.lines))

    tell()

    win._crash_watch = QTimer(win, interval=2000, timeout=tell)

    win._crash_watch.start()

    note = SV.recovered()

    if not note:
        return

    def back() -> None:
        audio, lyric = note.get("audio") or "", note.get("lyric") or ""

        if audio and os.path.exists(audio):
            win.open_audio(audio)

        if note.get("dirty"):
            started = float(note.get("started") or 0)
            kept = next((e for e in backups.entries()
                         if e["why"] == "working" and e["when"] >= started), None)
            doc = read_lyric(str(kept["path"]))[0] if kept else None

            if doc is not None:
                win.take_doc(doc, "the editor closed unexpectedly — your last autosave is back",
                             False, path=lyric if lyric and os.path.exists(lyric) else "", cut=False)

                win.dirty = True                 # not saved to the file yet

                return

        if lyric and os.path.exists(lyric):
            win.open_lyric(lyric)

        win.say("the editor closed unexpectedly and was restarted")

    QTimer.singleShot(500, back)


def _leave(win: "Editor", code: int) -> int:
    """`code`, to end with. With an errand still out (a vocal being separated)
    the process ends here, after what atexit holds: Qt aborts it, with a crash
    report, when a thread is taken apart as it runs."""
    from PyQt6 import sip

    threads = [thread for thread, _worker in win._jobs]

    if win._chore is not None:
        threads.append(win._chore)

    if not threads:
        return code

    for thread in threads:
        # Nobody's now: neither the window nor Python takes it apart.
        thread.setParent(None)
        sip.transferto(thread, None)

    atexit._run_exitfuncs()
    if sys.platform == "win32":
        import ctypes

        # os._exit unloads the DLLs first, and opengl32.dll faults in that.
        ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), code)

    os._exit(code)


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])

    ap.add_argument("open", nargs="?", default="", help="a lyric file to open")
    ap.add_argument("--audio", default="", help="the song to time against")
    ap.add_argument("--source", default="spotify", choices=["spotify", "local"])
    ap.add_argument("--port", type=int, default=9222,
                    help="Spotify's debug port, as the player uses it")
    ap.add_argument("--title", default="", help="the song's title, where the lyric does not say")
    ap.add_argument("--artist", default="", help="the song's artist, where the lyric does not say")
    ap.add_argument("--fetch", action="store_true", help="find the song's audio and open it")

    args = ap.parse_args(argv)

    from viewer.crash_log import install_excepthook

    install_excepthook()

    from drawing import gpu_canvas as GC

    GC.no_vsync_wait(paced=True)     # a late compositor froze the editor with it: widgets/gpu.md

    # its own name on its sound (PipeWire), not the player's it may inherit
    os.environ["PIPEWIRE_PROPS"] = ('{ application.name = "Mild Lyrics TTML Editor" application.icon_name = '
                                    f'"multimedia-player" application.process.binary = "ttml-editor" '
                                    f'application.process.id = "{os.getpid()}" }}')
    app = QApplication(sys.argv[:1] + GC.platform_args())

    GC.settle_fonts(app)
    app.setApplicationName("Mild Lyrics TTML Editor")
    app.setDesktopFileName("ttml-editor")   # Wayland app_id: ttml-editor.desktop's name and icon in the task manager

    win = Editor(args)

    win.show()
    QTimer.singleShot(400, lambda: at_start(win))
    _watch_for_crashes(win)
    return _leave(win, app.exec())
