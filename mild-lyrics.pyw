"""Double-click launcher: .pyw runs under pythonw on Windows, so no console
opens. Configures nothing; flags still reach the app."""
import os
import pathlib
import sys

_HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (_HERE / "mild-lyrics", _HERE, _HERE.parent)
                if str(p) not in sys.path]

_OWN_RUN = ("--no-persist", "--snapshot", "--fixture", "--track", "--tray", "--listen")


def _knock() -> bool:
    """A Mild Lyrics hidden in the tray opened instead, before the ~0.2s import
    of lyrics_gui; main() knocks again for other entries. In the supervised
    child, so the parent watching it never loads Qt (supervise.py)."""
    if (any(a.startswith(_OWN_RUN) for a in sys.argv[1:])
            or os.environ.get("QT_QPA_PLATFORM") == "offscreen"):
        return False
    try:
        import tray
        return tray.knock()
    except Exception:                             # noqa: BLE001 -- no Qt outside the venv
        return False


if __name__ == "__main__":
    import noconsole
    noconsole.guard()
    import supervise
    import usevenv
    usevenv.hop(__file__, "lyrics-watchdog" if supervise.wanted(sys.argv[1:]) else "lyrics")
    if supervise.wanted(sys.argv[1:]):
        # The parent: runs this script again as the app, and again after a crash.
        raise SystemExit(supervise.run(__file__, "Mild Lyrics"))
    supervise.child_init()
    if _knock():
        sys.exit(0)
    # Opt-in, for a memory hunt (12-12): tracemalloc.on in the cache folder traces every
    # Python allocation from here on, before Qt and the app are imported, so mem_report
    # can say which lines hold what. Costs memory and some speed; never on unasked.
    _cache = (pathlib.Path(os.environ.get("LOCALAPPDATA") or pathlib.Path.home() / "AppData" / "Local")
              if os.name == "nt" else pathlib.Path(os.environ.get("XDG_CACHE_HOME")
                                                   or pathlib.Path.home() / ".cache"))
    if (_cache / "mild-lyrics" / "tracemalloc.on").exists():
        import tracemalloc
        tracemalloc.start(1)
    noconsole.app_id("MildLyrics.MildLyrics", "Mild Lyrics", "mild-lyrics")
    noconsole.no_dialogs()
    try:
        import early_start              # Windows: Qt, its font fallbacks and Spotify's port, beside the import
        early_start.begin(sys.argv)
    except Exception:                             # noqa: BLE001
        pass
    try:
        from lyrics_gui import run
    except SystemExit:
        raise
    except Exception as exc:                      # pragma: no cover
        # With no console there is nowhere for a traceback to go, and a launcher
        # that fails silently is indistinguishable from one that did nothing.
        # Qt may not even be importable at this point, so this asks for as
        # little as possible.
        try:
            from PyQt6.QtWidgets import QApplication, QMessageBox

            app = QApplication(sys.argv)
            QMessageBox.critical(None, "Mild Lyrics",
                                 f"Could not start:\n\n{exc}")
        except Exception:
            pass
        raise SystemExit(1)
    run()
