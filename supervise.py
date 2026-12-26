"""Soft crashes: a native crash (access violation, segfault, abort) restarts the app
instead of leaving the user with nothing on screen.

Nothing inside a process survives a native crash, so the launcher splits in two.
The parent (`run`) is plain Python with no Qt. It starts the app as a child and
waits for it. The child says what it is doing through a small JSON file named in
MILD_SUPERVISED:

    up()        the window is on screen; written again as its state changes
    down()      a deliberate quit has begun -- whatever happens after is not a crash

When the child dies with a crash code while its file still says "up", the parent
starts it again with MILD_RECOVERED set, and the child picks up where it was
(`recovered()`). A crash before the window is up, or three crashes in two
minutes, show a box with the log's last lines instead of trying again.

up() is called every few seconds from a timer on the window's thread, and
writes a heartbeat at least every BEAT_S. A window that is up and goes HANG_S
without one has a stuck thread: the parent ends it and starts it again, as
after a crash (2026-12-08).

Plain Python and stdlib only: the parent never imports Qt unless it has to show
that box, so a broken Qt cannot take it down with the app.
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import signal
import subprocess
import sys
import tempfile
import time

WIN = os.name == "nt"
ENV, ENV_RECOVERED = "MILD_SUPERVISED", "MILD_RECOVERED"
OFF = "MILD_NO_SUPERVISE"           # set to 1 to run without the parent

CRASH_WINDOW = 120.0                 # seconds; this many crashes inside it ...
CRASH_LIMIT = 3                      # ... and the parent stops restarting
CRASH_LOGS_KEPT = 5

BEAT_S = 10.0                        # the child writes a heartbeat at least this often while up
HANG_S = 60.0                        # seconds without one, up and not quitting: stuck, so restarted
POLL_S = 5.0                         # the parent looks this often
HUNG = "not responding"              # what a hang is called where a crash's code would be

# Runs that are not a session someone would want back: debug renders, status-bar
# pipes, a run that keeps nothing. They go straight to the app as before.
SKIP_FLAGS = ("--snapshot", "--fixture", "--track", "--no-persist", "--pipe", "--once",
              "--help", "-h", "--freeze")

# --------------------------------------------------------------------- the child
_session: pathlib.Path | None = None
_recovered: dict | None = None
_state: dict = {}
_wrote = [0.0]                       # monotonic time of the last write: the heartbeat's pace


def child_init() -> None:
    """In the app, before anything else: take this run's session file and any
    recovery note out of the environment, so programs it starts (the editor, the
    updater's relaunch) do not think they are this run."""
    global _session, _recovered

    path = os.environ.pop(ENV, "")
    note = os.environ.pop(ENV_RECOVERED, "")

    if path:
        _session = pathlib.Path(path)

    if note:
        try:
            got = json.loads(note)
            _recovered = got if isinstance(got, dict) else None
        except ValueError:
            _recovered = None


def supervised() -> bool:
    return _session is not None


def recovered() -> dict | None:
    """What the parent knew about the run that crashed, if this run follows one:
    {"started", "code", "crashes", plus whatever that run last passed to up()}."""
    return _recovered


def _write(state: dict) -> None:
    if _session is None:
        return

    try:
        tmp = _session.with_suffix(".tmp")

        tmp.write_text(json.dumps(state), encoding="utf-8")
        os.replace(tmp, _session)
    except (OSError, TypeError, ValueError):
        pass


def up(**state) -> None:
    """The window is on screen. Keyword values (JSON-able) are remembered and
    come back in recovered() after a crash; later calls add to them. Called from
    the window's thread, it is also the heartbeat: written again at least every
    BEAT_S even when nothing changed."""
    if _session is None or _state.get("quitting"):
        return

    new = {**_state, **state, "up": True, "pid": os.getpid()}
    now = time.monotonic()

    if new != _state or now - _wrote[0] >= BEAT_S:
        new["beat"] = int(_state.get("beat") or 0) + 1

        _state.clear()
        _state.update(new)
        _write(_state)

        _wrote[0] = now


def down() -> None:
    """A deliberate quit has begun. A crash in the teardown that follows (the GL
    driver's unload on Windows) ends the run instead of restarting it."""
    if _session is None or _state.get("quitting"):
        return

    _state["quitting"] = True

    _write(_state)


# --------------------------------------------------------------------- the parent
def wanted(argv: list[str]) -> bool:
    """Whether this launch gets a parent watching it."""
    if os.environ.get(OFF) or os.environ.get(ENV):
        return False

    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return False

    return not any(a == f or a.startswith(f + "=") for a in argv for f in SKIP_FLAGS)


_POSIX_CRASH = {getattr(signal, n) for n in
                ("SIGSEGV", "SIGBUS", "SIGABRT", "SIGFPE", "SIGILL", "SIGTRAP", "SIGSYS")
                if hasattr(signal, n)}
_CTRL_C_EXIT = 0xC000013A            # Windows: Ctrl+C, or the console it ran in closed
_KILLED = 0xFFFFFFFF                 # Windows: -1, PowerShell's Stop-Process and other killers


def is_crash(code: int | None) -> bool:
    """An exit code that only a crash gives. Not 1: Task Manager's End task gives
    1, as does an error Python reported, and neither should come back by itself.
    Not SIGKILL or SIGTERM either -- somebody meant those, as with -1 on Windows
    (Stop-Process), which no crash exits with."""
    if code is None or code == 0:
        return False

    if WIN:
        c = code & 0xFFFFFFFF

        # NTSTATUS errors (0xC0000005 access violation, 0xC0000409 fail-fast,
        # 0xC0000374 heap corruption, ...) and 3, which abort() exits with.
        return c == 3 or (c >= 0xC0000000 and c not in (_CTRL_C_EXIT, _KILLED))

    return code < 0 and -code in _POSIX_CRASH


def _said(code: int) -> str:
    if WIN:
        return f"0x{code & 0xFFFFFFFF:08X}"

    if code < 0:
        try:
            return signal.Signals(-code).name
        except ValueError:
            return f"signal {-code}"

    return str(code)


def _read(path: pathlib.Path) -> dict | None:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))

        return got if isinstance(got, dict) else None
    except (OSError, ValueError):
        return None


def _tail(log: str | None, lines: int = 25) -> str:
    if not log:
        return ""

    try:
        text = pathlib.Path(log).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""

    return "\n".join(text.rstrip().splitlines()[-lines:])


def _keep_log(log: str | None, said: str) -> str | None:
    """A copy of the crashed run's log under crash-logs/ beside it: the next run
    moves the log to .old, and a second crash would write over that."""
    if not log or not os.path.exists(log):
        return None

    src = pathlib.Path(log)
    dest_dir = src.parent / "crash-logs"

    try:
        dest_dir.mkdir(parents=True, exist_ok=True)

        dest = dest_dir / f"{src.stem}-{time.strftime('%Y%m%d-%H%M%S')}-{said.replace(' ', '-')}.log"

        shutil.copyfile(src, dest)

        old = sorted(dest_dir.glob(f"{src.stem}-*.log"), key=lambda p: p.stat().st_mtime)

        for p in old[:-CRASH_LOGS_KEPT]:
            p.unlink(missing_ok=True)

        return str(dest)
    except OSError:
        return None


def _box(title: str, text: str) -> None:
    """A message box with as little as possible behind it: Qt if it loads,
    Windows' own box if not, the terminal last."""
    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance() or QApplication(sys.argv[:1])
        box = QMessageBox(QMessageBox.Icon.Critical, title, text.split("\n\n", 1)[0])

        if "\n\n" in text:
            box.setDetailedText(text.split("\n\n", 1)[1])

        box.exec()
        del app
        return
    except Exception:                                    # noqa: BLE001
        pass

    if WIN:
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, text, title, 0x10)
            return
        except Exception:                                # noqa: BLE001
            pass

    try:
        print(f"{title}: {text}", file=sys.__stderr__ or sys.stderr)
    except Exception:                                    # noqa: BLE001
        pass


def _wait(proc: subprocess.Popen, session: pathlib.Path | None = None) -> tuple[int, bool]:
    """(the child's exit code, whether it was ended here for hanging). Ctrl+C in a
    terminal reaches the child too, which quits cleanly; the parent keeps waiting
    for it rather than leaving first.

    With `session`, the heartbeat is watched: up, not quitting, and the same beat
    for HANG_S of this process's own waking time, and the child is killed. A look
    that comes late counts as two polls at most, so a laptop asleep is not a hang."""
    last, still, at = None, 0.0, time.monotonic()

    while True:
        try:
            return proc.wait(timeout=POLL_S if session is not None else None), False
        except KeyboardInterrupt:
            continue
        except subprocess.TimeoutExpired:
            pass

        now = time.monotonic()
        step, at = now - at, now
        state = _read(session) or {}
        beat = state.get("beat")

        if not state.get("up") or state.get("quitting") or beat is None or beat != last:
            last, still = beat, 0.0

            continue

        still += min(step, 2 * POLL_S)
        if still < HANG_S:
            continue

        try:
            proc.kill()
        except OSError:
            pass

        while True:
            try:
                return proc.wait(), True
            except KeyboardInterrupt:
                continue


def _child_exe(name: str, env: dict) -> str:
    """The interpreter the watched program runs under: the one named for it (procname.py:
    Task Manager on Windows, comm on Linux), so the watchdog and the program are told apart."""
    role = {"Mild Lyrics": "lyrics", "TTML Editor": "editor"}.get(name)

    if role and (os.name == "nt" or sys.platform.startswith("linux")):
        try:
            import procname

            exe = procname.exe(role)

            if procname.ours(exe):
                env["MILD_NAMED_ROLE"] = role

                return exe
        except Exception:                                   # noqa: BLE001
            pass

    return sys.executable


def run(script: str, name: str, argv: list[str] | None = None) -> int:
    """Start `script` under this interpreter and keep it running through native
    crashes. Returns the exit code to leave with."""
    argv = list(sys.argv[1:] if argv is None else argv)
    folder = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()     # ours alone, where there is one
    session = pathlib.Path(folder) / f"mild-session-{os.getpid()}.json"
    crashes: list[float] = []
    note: dict | None = None
    live: list[subprocess.Popen] = []

    if not WIN:
        # Ctrl+C reaches the child as well, which quits cleanly; the parent waits
        # for that. A handler rather than SIG_IGN, which the child would inherit.
        signal.signal(signal.SIGINT, lambda *_: None)

        def _pass_on(signum, _frame):                    # logout, `kill`: the child is told
            for p in live:
                if p.poll() is None:
                    p.send_signal(signum)

        signal.signal(signal.SIGTERM, _pass_on)
        signal.signal(signal.SIGHUP, _pass_on)

    try:
        while True:
            session.unlink(missing_ok=True)

            env = dict(os.environ, **{ENV: str(session)})

            env.pop(ENV_RECOVERED, None)
            if note is not None:
                env[ENV_RECOVERED] = json.dumps(note)

            started = time.time()

            try:
                proc = subprocess.Popen([_child_exe(name, env), os.path.abspath(script), *argv], env=env)
            except OSError as e:
                _box(name, f"{name} could not start:\n\n{e}")
                return 1

            live[:] = [proc]
            code, hung = _wait(proc, session)
            state = _read(session)

            if not hung and (not is_crash(code) or (state and state.get("quitting"))):
                return code

            said = HUNG if hung else _said(code)
            kept = _keep_log((state or {}).get("log"), said)
            where = f"\n\nThe log is kept at {kept}" if kept else ""
            tail = _tail(kept or (state or {}).get("log"))

            if not state or not state.get("up"):
                _box(name, f"{name} crashed while starting ({said})."
                           f"{where}\n\n{tail}".rstrip())
                return code

            now = time.time()
            crashes = [t for t in crashes if now - t < CRASH_WINDOW] + [now]

            if len(crashes) >= CRASH_LIMIT:
                _box(name, f"{name} keeps crashing ({len(crashes)} times in "
                           f"{int(CRASH_WINDOW / 60)} minutes, last {said}), so it "
                           f"was not started again.{where}\n\n{tail}".rstrip())
                return code

            note = {k: v for k, v in state.items() if k not in ("up", "pid", "quitting", "beat")}

            note.update(started=started, code=code, said=said, hung=hung,
                        crashes=len(crashes), log=kept or state.get("log"))
    finally:
        session.unlink(missing_ok=True)
        session.with_suffix(".tmp").unlink(missing_ok=True)
