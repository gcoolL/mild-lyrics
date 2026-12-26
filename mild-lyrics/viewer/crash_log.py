"""What is written down when something goes wrong: the log, crashes and stalls."""

from __future__ import annotations

import functools
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

import supervise as SV
from system import updater as UP
from .about import APP_SLUG, APP_VERSION
from .config import app_dir
from .event_log import follow_log
from .text_shapes import FONT_STACK


def log_path(prev: bool = False) -> pathlib.Path:
    """Where this program's messages go when it has no console to print to.

    Named after whatever was started, so the player and the editor -- which
    share this module and share a cache directory -- do not write over each
    other when both are open. `prev` is the run before this one.
    """
    stem = pathlib.Path(sys.argv[0] or "mild-lyrics").stem or "mild-lyrics"

    return app_dir("cache") / f"{stem}.log{'.prev' if prev else ''}.txt"


LOG_FILE: list[pathlib.Path] = []      # the file log_to_file pointed output at, once it has


def log_to_file() -> pathlib.Path | None:
    """Point this process's output (Python objects and fds 1 and 2) at that
    file, keeping one previous run; the path, or None."""
    path = log_path()

    if LOG_FILE and LOG_FILE[0] == path:
        return path                     # already: a second call would move this run's log to .prev

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            path.replace(log_path(prev=True))

        stream = open(path, "w", buffering=1, encoding="utf-8", errors="replace")
    except OSError:
        return None

    try:
        os.dup2(stream.fileno(), 1)
        os.dup2(stream.fileno(), 2)
    except (OSError, ValueError):
        pass

    sys.stdout = sys.stderr = stream
    LOG_FILE[:] = [path]

    print(f"[{APP_SLUG} {time.strftime('%Y-%m-%d %H:%M:%S')} "
          f"pid {os.getpid()} python {sys.version.split()[0]} {sys.platform}]")

    note = SV.recovered()

    if note:
        print(f"[restarted after a crash ({note.get('said')}); "
              f"that run's log: {note.get('log')}]", flush=True)

    return path


def hide_own_console() -> None:
    """Hide the console Windows opened just for us (one attached process),
    sending output to the log."""
    if os.name != "nt":
        return

    try:
        import ctypes

        k32 = ctypes.windll.kernel32
        buf = (ctypes.c_uint * 8)()

        if k32.GetConsoleProcessList(buf, 8) > 1:
            return

        wnd = k32.GetConsoleWindow()

        if wnd:
            ctypes.windll.user32.ShowWindow(wnd, 0)
            log_to_file()
    except Exception:
        pass


def arm_crash_stacks() -> None:
    """The Python stacks into the log on a native crash (access violation, segfault),
    which otherwise ends the process without a line. Only the faulting thread's on
    Windows: there it also runs on errors COM goes on to handle, and walking the other,
    running threads' frames crashed the app itself (2026-12-21 notes)."""
    import faulthandler

    try:
        faulthandler.enable(file=sys.stderr, all_threads=os.name != "nt")
    except Exception:                                       # noqa: BLE001
        pass


EXC_REPEATS, EXC_SUMMARY = 3, 500


def install_excepthook() -> None:
    """Keep one bad frame from killing the window: an excepthook that folds
    repeats and prints to log_to_file where there is no console."""
    if sys.stderr is None or sys.stdout is None:
        log_to_file()

    arm_crash_stacks()

    seen: dict[tuple, int] = {}

    def hook(exc_type, exc, tb, thread: str | None = None):
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            sys.__excepthook__(exc_type, exc, tb)
            return

        last = tb

        while last is not None and last.tb_next is not None:
            last = last.tb_next

        where = ((last.tb_frame.f_code.co_filename, last.tb_lineno)
                 if last is not None else ("?", 0))
        key = (exc_type, *where)
        n = seen[key] = seen.get(key, 0) + 1

        if n <= EXC_REPEATS:
            if thread is not None:
                print(f"[in thread {thread}]", file=sys.stderr)

            traceback.print_exception(exc_type, exc, tb)
            if n == EXC_REPEATS:
                print(f"[{exc_type.__name__} at {where[0]}:{where[1]} is "
                      f"repeating; further copies will be counted, not printed]",
                      file=sys.stderr, flush=True)
        elif n % EXC_SUMMARY == 0:
            print(f"[{exc_type.__name__} at {where[0]}:{where[1]}: {n} times]",
                  file=sys.stderr, flush=True)

    def thread_hook(args) -> None:
        """A worker thread's error, folded the same way. Python's own hook printed
        it unfolded, and to a stderr that pythonw does not have."""
        if args.exc_type is SystemExit:
            return

        hook(args.exc_type, args.exc_value, args.exc_traceback,
             thread=getattr(args.thread, "name", "?"))

    sys.excepthook = hook
    threading.excepthook = thread_hook


def _own_playing(w) -> bool:
    lp = getattr(w, "local_player", None)

    return bool(lp is not None and lp.active and lp.playing())


def _come_back(w, note: dict) -> None:
    """After a restart: into the tray if it was there, its own player playing on if it was."""
    if note.get("hidden"):
        QTimer.singleShot(300, w.tray_icon.hide_window)

    def play_on() -> None:
        # The queue comes back paused where the last save had it (15s at most).
        lp = getattr(w, "local_player", None)

        if lp is not None and lp._cued:
            lp.toggle()

    if note.get("playing"):
        QTimer.singleShot(1500, play_on)


def watch_for_crashes(w) -> None:
    """Started by supervise.py's parent: tell it the window is up and what to come
    back to (tray, own player playing), and pick that up again after a crash."""
    if not SV.supervised():
        return

    def tell() -> None:
        SV.up(log=str(LOG_FILE[0]) if LOG_FILE else None,
              hidden=bool(w.tray_icon.hidden), playing=_own_playing(w))

    tell()

    w._crash_watch = QTimer(w, interval=2000, timeout=tell)

    w._crash_watch.start()

    note = SV.recovered()

    if not note:
        return

    n = int(note.get("crashes") or 1)
    what = "stopped responding" if note.get("hung") else "closed unexpectedly"

    w.toast(f"Mild Lyrics {what}{' again' if n > 1 else ''} and was "
            f"restarted — the log is in crash-logs", secs=6.0)
    _come_back(w, note)


def watch_fonts(w) -> None:
    """Restart, coming back as it was, when this process has lost its fonts and
    draws every new text as boxes (font_watch.py, 2026-12-10); and after such a
    restart, pick up where it was: in the tray, its own player playing on."""
    from drawing import font_watch as FW

    note = FW.taken_note()

    if (w.args.snapshot or w.args.no_persist
            or (QApplication.platformName() or "") in ("offscreen", "minimal")):
        return

    if note and not SV.recovered():
        follow_log("fonts", "restarted", why=note.get("why"),
                   after_s=round(time.time() - float(note.get("at") or 0), 1))
        w.toast("Text had stopped drawing (fonts lost) — Mild Lyrics restarted",
                secs=6.0)
        _come_back(w, note)

    def restart(why: str) -> None:
        print(f"[fonts lost ({why}): restarting]", flush=True)
        FW.leave_note(why=why, hidden=bool(w.tray_icon.hidden), playing=_own_playing(w))
        w.autosave()
        UP.restart()
        QTimer.singleShot(400, w.tray_icon.quit)        # not close(): hidden in the tray, that ends nothing

    w._font_watch = FW.Watch(
        w, w.lyric_font, lambda: [w.family, *FONT_STACK], restart,
        lambda ev, **kw: follow_log("fonts", ev, **kw),
        last_restart=float(note["at"]) if note else None)
    app = QApplication.instance()

    app.screenAdded.connect(w._font_watch.soon)
    app.screenRemoved.connect(w._font_watch.soon)


STALL_AFTER = 2.0      # at 5s the hitches people notice (2-5s) never left a stack
STALL_LOG = app_dir("cache") / "stalls.log"
STALL_LOG_MAX = 1_000_000
SCRUB_ROWS = 200


def pipewire_props(name: str, binary: str) -> str:
    """PIPEWIRE_PROPS naming this process's audio streams as an application (see main)."""
    q = lambda v: '"' + str(v).replace('"', "'") + '"'

    return (f"{{ application.name = {q(name)} application.icon_name = {q('multimedia-player')} "
            f"application.process.binary = {q(binary)} application.process.id = {q(os.getpid())} }}")


GIL_STUCK = 5.0        # no Python thread ran for this long: faulthandler's dump, the only one left
STALL_RAW = STALL_LOG.with_suffix(".raw")   # faulthandler writes from C; scrubbed into STALL_LOG


@functools.lru_cache(maxsize=1)
def _private_parts() -> tuple[list[str], re.Pattern]:
    """This machine's home paths, and a pattern for any user folder's name."""
    homes = set()

    for h in (os.path.expanduser("~"), os.environ.get("USERPROFILE") or "",
              os.environ.get("HOME") or ""):
        for v in (h, os.path.realpath(h) if h else ""):
            if len(v) > 3:
                homes |= {v, v.replace("\\", "/"), v.replace("/", "\\")}

    users = {os.environ.get(k) or "" for k in ("USERNAME", "USER", "LOGNAME")}

    try:
        import getpass

        users.add(getpass.getuser())
    except Exception:                                       # noqa: BLE001
        pass

    alts = "|".join(re.escape(u) for u in sorted(users, key=len, reverse=True) if u)
    pat = (r"(?i)((?:[a-z]:[\\/](?:users|documents and settings)|/(?:var/)?home|/Users)[\\/])"
           r"[^\\/\r\n\"'<>]+")

    if alts:
        pat += rf"|(?<=[\\/])(?:{alts})(?=[\\/])"

    return sorted(homes, key=len, reverse=True), re.compile(pat)


def scrub_private(text: str) -> str:
    """Home folders become ~ and user folder names <user>, on every OS's layout."""
    homes, pat = _private_parts()

    for h in homes:
        text = re.sub(re.escape(h) + r"(?=[\\/\s\"']|$)", "~", text, flags=re.I)

    return pat.sub(lambda m: (m.group(1) or "") + "<user>", text)


def _python_stacks() -> str:
    """Every thread's stack, taken holding the GIL (nothing moves while it is read)."""
    names = {t.ident: t.name for t in threading.enumerate()}
    parts = []

    for ident, frame in sys._current_frames().items():
        if ident == threading.get_ident():
            continue

        parts.append(f"Thread {ident:#x} ({names.get(ident, '?')}), most recent call first:\n"
                     + "".join(f'  File "{f.filename}", line {f.lineno} in {f.name}\n'
                               for f in reversed(traceback.extract_stack(frame))))

    return "\n".join(parts)


def _native_main_stack() -> str:
    """The GUI thread's state and C stack (Linux, eu-stack): a stall inside Qt shows
    only `main` in the Python stacks."""
    if not sys.platform.startswith("linux"):
        return ""

    pid = os.getpid()
    out = []

    try:
        st = pathlib.Path(f"/proc/{pid}/task/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        wchan = pathlib.Path(f"/proc/{pid}/task/{pid}/wchan").read_text().strip()

        out.append(f"GUI thread: state {st[0]}, wchan {wchan or '-'}, "
                   f"cpu user {int(st[11])} sys {int(st[12])} ticks")
    except (OSError, IndexError, ValueError):
        pass

    tool = shutil.which("eu-stack")

    if tool:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        PR_SET_PTRACER = 0x59616D61     # Yama: let this one child attach
        env = dict(os.environ, DEBUGINFOD_URLS="")

        try:
            child = subprocess.Popen(["sh", "-c", f'read _; exec "$0" -1 -n 60 -p {pid}', tool],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, env=env, text=True)

            try:
                libc.prctl(PR_SET_PTRACER, child.pid, 0, 0, 0)

                got, _ = child.communicate("\n", timeout=6)

                out.append(got.strip())
            except subprocess.TimeoutExpired:
                child.kill()
                out.append("[eu-stack timed out]")
            finally:
                libc.prctl(PR_SET_PTRACER, 0, 0, 0, 0)
        except OSError as e:
            out.append(f"[eu-stack: {e}]")

    return "\n".join(out)


def note_swap_stall(text: str) -> None:
    """A slow swap's findings (direct_canvas._SwapWatch), appended to STALL_LOG scrubbed."""
    try:
        with open(STALL_LOG, "a", encoding="utf-8") as f:
            f.write(scrub_private(text) + f"\n-- {time.strftime('%Y-%m-%d %H:%M:%S')} "
                    f"{APP_VERSION}: a slow swap, the findings above\n\n")
    except OSError:
        pass


def _tidy_stall_logs() -> None:
    """Logs written before scrubbing are scrubbed, and a big one is put aside. In slices:
    one pattern over a whole log holds the interpreter lock ~50ms a MB."""
    old = STALL_LOG.with_suffix(".log.old")

    STALL_LOG.parent.mkdir(parents=True, exist_ok=True)

    for f in (STALL_LOG, old):
        if f.exists():
            was = f.read_text(encoding="utf-8", errors="replace")
            rows = was.split("\n")
            now = "\n".join(scrub_private("\n".join(rows[i:i + SCRUB_ROWS]))
                            for i in range(0, len(rows), SCRUB_ROWS))

            if now != was:
                f.write_text(now, encoding="utf-8")

    if STALL_LOG.exists() and STALL_LOG.stat().st_size > STALL_LOG_MAX:
        STALL_LOG.replace(old)


def watch_stalls(app) -> None:
    """Write every thread's stack to STALL_LOG when the event loop stops answering for
    STALL_AFTER seconds. Notes: lyrics_gui.md, 2026-11-02 "The stall watcher crashed"."""
    import faulthandler

    out = raw = None                # opened by the thread, before anything is dumped

    def fold_raw():
        """faulthandler's dump (C, unscrubbable as written) into STALL_LOG, scrubbed."""
        try:
            raw.seek(0)

            got = raw.read()

            if got:
                out.write(scrub_private(got.decode("utf-8", "replace")) + "\n")
                raw.truncate(0)
        except (OSError, ValueError):
            pass

    last = [time.monotonic()]
    dumped = [False]
    done = threading.Event()
    held = threading.Lock()         # a dump and its footer, in that order

    def beat():
        now = time.monotonic()
        gap = now - last[0]
        last[0] = now

        with held:
            if gap > STALL_AFTER and dumped[0]:
                out.write(f"-- {time.strftime('%Y-%m-%d %H:%M:%S')} "
                          f"{APP_VERSION}: the window did not answer for "
                          f"{gap:.1f}s; the stacks above are from "
                          f"{STALL_AFTER:.0f}s into it\n\n")

            dumped[0] = False

    def watch():
        nonlocal out, raw

        try:
            _tidy_stall_logs()

            out = open(STALL_LOG, "a", encoding="utf-8", buffering=1)
            raw = open(STALL_RAW, "a+b")
        except OSError:
            return

        fold_raw()                  # one left by a hang that never ended

        while not done.wait(0.5):
            # Re-armed while this thread can run: it fires only when the GIL is stuck,
            # when no other thread's frames can change under faulthandler's walk.
            # Re-arming waits out a dump in progress, so the side file is whole here.
            faulthandler.dump_traceback_later(GIL_STUCK, file=raw)
            with held:
                fold_raw()
                if dumped[0] or time.monotonic() - last[0] <= STALL_AFTER:
                    continue

                dumped[0] = True

                try:
                    out.write(scrub_private(_python_stacks()) + "\n")
                    if native := _native_main_stack():
                        out.write(scrub_private(native) + "\n")
                except Exception as e:                      # noqa: BLE001
                    out.write(scrub_private(f"[stall stacks: {e!r}]") + "\n")

        faulthandler.cancel_dump_traceback_later()
        with held:
            fold_raw()

    timer = QTimer(app)

    timer.timeout.connect(beat)
    timer.start(1000)
    app.aboutToQuit.connect(done.set)
    threading.Thread(target=watch, name="stall-watch", daemon=True).start()
