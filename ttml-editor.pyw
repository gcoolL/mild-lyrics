"""Double-click launcher for the TTML Editor.

Same trick as mild-lyrics.pyw: .pyw is bound to pythonw on Windows, which
runs without a console, and is an ordinary script everywhere else. Nothing is
configured here -- flags on the command line reach the editor unchanged.
"""

import pathlib
import sys

_HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(p) for p in (_HERE / "mild-lyrics", _HERE)
                if str(p) not in sys.path]

if __name__ == "__main__":
    import noconsole

    noconsole.guard()

    import supervise
    import usevenv

    usevenv.hop(__file__, "editor-watchdog" if supervise.wanted(sys.argv[1:]) else "editor")
    if supervise.wanted(sys.argv[1:]):
        # The parent: runs this script again as the editor, and again after a crash.
        raise SystemExit(supervise.run(__file__, "TTML Editor"))

    supervise.child_init()
    noconsole.app_id("MildLyrics.TTMLEditor", "TTML Editor", "ttml-editor")
    noconsole.no_dialogs()
    try:
        from editor.app import main
    except SystemExit:
        raise
    except Exception as exc:                      # pragma: no cover
        try:
            from PyQt6.QtWidgets import QApplication, QMessageBox

            app = QApplication(sys.argv)

            QMessageBox.critical(None, "TTML Editor",
                                 f"Could not start:\n\n{exc}")
        except Exception:
            pass

        raise SystemExit(1)

    raise SystemExit(main(sys.argv[1:]))
