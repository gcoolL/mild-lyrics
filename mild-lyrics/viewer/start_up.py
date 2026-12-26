"""Starting the program: from the command line to the event loop, and out again."""

from __future__ import annotations

import os
import pathlib
import signal
import sys
import threading
import time

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

import lyric_sources as LS
import supervise as SV
from drawing import gpu_canvas as GC
from media_controls import mpris_hush as HU
from online import listen_along as LN
from popups import debug_hud as DH, tray as TR
from system import memory_mode as MM
from . import arguments, prelude
from .about import APP_NAME
from .crash_log import (
    hide_own_console, install_excepthook, pipewire_props, watch_fonts, watch_for_crashes,
    watch_stalls,
)
from .event_log import boot_mark, follow_log
from .tuning import mono
from .window.lyrics_view import LyricsView

# How long one thread runs before another may: at Python's 5ms a busy one held up every paint
# that called back into Python (docs/notes/mild-lyrics/music_video.md).
SWITCH_INTERVAL = 0.001

WORKERS_WAIT = 1.0              # s a quit waits for what the pools' threads are at

WINDOW_SIZE = (1280, 820)
WINDOW_ROOM = (40, 80)          # left of a smaller screen, for the borders and the title bar


def main() -> None:
    """The window, from the command line to its closing.

    `app` and `w` stay in this frame: PyQt destroys the QApplication with its last reference."""
    early = sys.modules.get("system.early_start")

    boot_mark("main", imports=round(mono() - prelude.IMPORTED_AT, 3),
              early=getattr(early, "SPENT", None))
    install_excepthook()
    hide_own_console()
    sys.setswitchinterval(SWITCH_INTERVAL)

    args = arguments.parser().parse_args()

    if args.pipe:           # said some other way than mild-lyrics.pyw looks for before its imports
        _print_lines(args)

    if args.listen and LN.hand_over(args.listen):
        sys.exit(0)

    arguments.fill_in(args)

    if _open_already(args):
        sys.exit(0)

    _share_memory(args.memory)

    app = _application()
    w = _window(app, args)

    _apply_flags(w, args)
    _end_on_signals(w)
    _open_what_was_given(w, args)
    _show(w, args)

    if args.snapshot:
        _snapshot_later(app, w, args)

    sys.exit(app.exec())


def _print_lines(args) -> None:
    """The sung line for a status bar, and no window."""
    from words import line_feed

    sys.exit(line_feed.main(["", "--pipe", args.pipe, *(["--once"] if args.once else [])]))


def _open_already(args) -> bool:
    """Whether a window hidden in the tray, or with Windows at once "one" any window, was
    brought forward in place of a new one."""
    if args.tray == "off" and args.instances != "one":
        return False

    if args.no_persist or args.snapshot or args.fixture or args.track:
        return False

    return os.environ.get("QT_QPA_PLATFORM") != "offscreen" and TR.knock()


def _share_memory(mode: str) -> None:
    """The Memory use setting's limits. The first two before any thread makes an arena."""
    limits = MM.profile(mode)

    MM.arena_max(limits["arena_max"])
    MM.mmap_threshold(limits["mmap_threshold"])

    LS.offload.WORKERS = limits["workers"]
    LS.offload.ZYGOTE = limits["zygote"]

    LS.offload.warm()


def _application() -> QApplication:
    """The QApplication: early_start's, made before the imports on Windows, or a new one."""
    app = QApplication.instance()

    if app is None:
        GC.no_vsync_wait()

    # The name of the program's own sound in the system mixer: libpulse's, and PipeWire's, which
    # Qt 6.10+ plays through and Vesktop's screen-share audio lists by application.name. Set
    # after offload.warm(), whose workers would carry it too.
    os.environ.setdefault("PULSE_PROP_application.name", APP_NAME)
    os.environ.setdefault("PULSE_PROP_application.icon_name", "multimedia-player")

    os.environ["PIPEWIRE_PROPS"] = pipewire_props(APP_NAME, "mild-lyrics")

    boot_mark("settings")

    if app is None:
        app = QApplication(sys.argv + GC.platform_args())

    GC.settle_fonts(app)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("mild-lyrics")
    watch_stalls(app)
    boot_mark("qapp")

    return app


def _window(app: QApplication, args) -> LyricsView:
    """The window, sized to the screen and not shown yet."""
    DH.ON_FIRST[0] = lambda: boot_mark("painted")
    GC.ON_INIT[0] = lambda: boot_mark("gl-init")
    w = LyricsView(args)

    boot_mark("built")

    width, height = WINDOW_SIZE
    screen = app.primaryScreen()
    room = screen.availableGeometry() if screen is not None else None

    if room:                    # false for an empty one too
        width = min(width, room.width() - WINDOW_ROOM[0])
        height = min(height, room.height() - WINDOW_ROOM[1])

    w.resize(width, height)
    w.apply_gpu()
    boot_mark("gpu", gpu=w.gpu)

    return w


def _apply_flags(w: LyricsView, args) -> None:
    """--top and --opacity."""
    if args.top:
        QTimer.singleShot(600, lambda: w.set_on_top(True))

    if args.opacity < 1.0:
        w.setWindowOpacity(max(0.2, args.opacity))


def _end_on_signals(w: LyricsView) -> None:
    """Ctrl+C and a polite kill close the window at its next tick, settings saved."""

    def ask_to_quit(*_) -> None:
        w.quit_requested = True

    signal.signal(signal.SIGINT, ask_to_quit)

    if os.name != "nt":
        signal.signal(signal.SIGTERM, ask_to_quit)


def _open_what_was_given(w: LyricsView, args) -> None:
    """--listen's invite joined, and --fixture's document put up, once the window runs."""
    if args.listen and LN.read_invite(args.listen):     # discord-<app>:// carries none
        QTimer.singleShot(1500, lambda: w.listen_join(args.listen))

    if args.fixture:
        QTimer.singleShot(700, lambda: _show_fixture(w, pathlib.Path(args.fixture)))


def _show_fixture(w: LyricsView, path: pathlib.Path) -> None:
    """One document as the song playing, with no player read."""
    w.pump.stop()
    w.pump.wait(2000)

    body = LS.parse_ttml(path.read_text(encoding="utf-8"))
    w.clock.tid = w._seen_tid = "fixture"
    w.clock.meta = {"title": path.stem, "artist": "", "length": 300.0}
    w.clock.status = "Playing"

    w.on_lyrics("fixture", w.timeline_of(body), body, force=True)

    if w.review_on_ttml:
        w.auto_review(path.name)


def _show(w: LyricsView, args) -> None:
    """The window on screen, and what watches it from then on."""
    boot_mark("show")

    if args.fullscreen:
        w.enter_fullscreen()
    else:
        w.show()

    boot_mark("shown")
    w.apply_clear(say=True)
    watch_for_crashes(w)
    watch_fonts(w)
    QTimer.singleShot(0, lambda: boot_mark("loop"))


def _snapshot_later(app: QApplication, w: LyricsView, args) -> None:
    """--snapshot: the window as a picture after --snapshot-delay, then out."""

    def grab() -> None:
        canvas = w.gl_canvas            # the window's own grab does not reach into it
        picture = w.grab() if canvas is None else canvas.grabFramebuffer()

        print(f"saved {args.snapshot}" if picture.save(args.snapshot)
              else f"could not save {args.snapshot}")
        app.quit()

    QTimer.singleShot(int(args.snapshot_delay * 1000), grab)


def leave(code=0) -> None:
    """Exit the way Python does, minus the Qt teardown: closeEvent has already saved and stopped
    everything, and a worker emitting into a QApplication being destroyed crashed the exit
    (docs/notes/mild-lyrics/lyrics_gui.md, 2026-10-30)."""
    SV.down()

    try:
        _wait_for_threads()
    except Exception:                                    # noqa: BLE001
        pass

    _run_exit_hooks()
    HU.finish()

    if isinstance(code, str):
        print(code, file=sys.stderr)

        code = 1

    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:                                # noqa: BLE001
            pass

    code = code if isinstance(code, int) else 0

    if os.name == "nt":
        _end_process(code)

    os._exit(code)


def _wait_for_threads() -> None:
    """What Python waits for at exit: threads that are to finish first (a take being written, a cast device told
    to stop), and pools' workers, those WORKERS_WAIT s at most. A look-up or download nobody was waiting for any
    more kept the process for up to 24 s, on into the next start's."""
    from concurrent.futures import thread as pools

    with pools._global_shutdown_lock:
        pools._shutdown = True
        workers = dict(pools._threads_queues)

    for q in workers.values():
        q.put(None)                         # wakes the idle ones, which end

    began = time.monotonic()

    for t in workers:
        t.join(max(0.0, began + WORKERS_WAIT - time.monotonic()))

    busy = sorted(t.name for t in workers if t.is_alive())
    waited = time.monotonic() - began

    for t in threading.enumerate():
        if not t.daemon and t not in workers and t is not threading.current_thread():
            t.join()

    follow_log("boot", "quit", workers=round(waited, 2), all=round(time.monotonic() - began, 2), busy=busy[:12])


def _run_exit_hooks() -> None:
    """What atexit would run, without PyQt's own hook, which is the teardown."""
    try:
        from PyQt6 import sip

        sip.setdestroyonexit(False)
    except Exception:                                    # noqa: BLE001
        pass        # apart from the hooks below: a sip without it must not skip them

    try:
        import atexit

        atexit._run_exitfuncs()
    except Exception:                                    # noqa: BLE001
        pass


def _end_process(code: int) -> None:
    """Windows: ended without unloading its DLLs, which os._exit does, and opengl32.dll faults
    in that with the GPU canvas: each exit was a crash in the event log."""
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE      # -1: 64 bits, not an int
        k32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)

        k32.TerminateProcess(k32.GetCurrentProcess(), code & 0xFFFFFFFF)
    except Exception:                                    # noqa: BLE001
        pass


def run() -> None:
    """main(), left through `leave` while its frame (and the QApplication) is
    still held by the SystemExit, so nothing is torn down first."""
    try:
        main()
    except SystemExit as done:
        leave(done.code)

    leave(0)
