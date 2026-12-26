"""Windows: what the player's start can begin before lyrics_gui is imported, so it runs
alongside that import (~0.5-0.7s) instead of on the GUI thread after it. Called by
mild-lyrics.pyw; anything that fails here is left for main to do as before.

- The Spotify debug-port probe, on a thread: with Spotify closed it waits out its
  0.25s timeout, which make_transport paid on the GUI thread (spotify_dom.look_early).
- The QApplication, made here; lyrics_gui.main takes it (QApplication.instance()).
- The font fallback search, on a thread. The first character a weight of Outfit lacks
  ("✕", kana, Cyrillic) loads system fonts through FreeType: ~0.4s a weight on the
  laptop, which froze the window when the drawer's warm-up or a song's first lyrics
  met it. Drawing that character from Python cannot run beside anything: PyQt holds
  the GIL through drawText, so a thread doing it stopped the GUI thread too. Loading
  an SVG file that holds it does it inside Qt with the GIL released (QImage.load: the
  GUI thread stalled 1ms, not 952ms as with loadFromData), and the GUI thread's own
  fallbacks then took 0.1-4.5ms (2026-12-05).

Nothing lyrics_gui sets up before the QApplication is needed there on Windows (the
malloc arenas and PipeWire names are Linux's).
"""

from __future__ import annotations

import json
import os
import threading
import time
from xml.sax.saxutils import quoteattr

# Runs that open no window, or end straight away.
SKIP = ("--pipe", "--once", "--help", "-h")
SPENT: float | None = None     # seconds begin() took, for main's "boot" row
WARM_S: list = [None]          # how long the font fallback search took on its thread
_APP: list = []                # the QApplication: PyQt destroys it with its last reference

# Missing from Outfit; ✕ alone sends Qt down the fallback list as far as MS UI Gothic.
_WARM_TEXT = "✕"
_WARM_WEIGHTS = (400, 700)
_FONT_ROW = b'\n  "font": '      # as viewer.config.settings_text writes it, two spaces in


def _port(argv: list[str]) -> int:
    for i, a in enumerate(argv):
        try:
            if a == "--port":
                return int(argv[i + 1])

            if a.startswith("--port="):
                return int(a.split("=", 1)[1])
        except (IndexError, ValueError):
            break

    return 9222


def _font_setting(LS) -> str:
    """The Font setting's family, without its weight ("Outfit:900" -> Outfit)."""
    try:
        from drawing.local_fonts import split_font

        raw = (LS.config_root() / "gui.json").read_bytes()
        at = raw.find(_FONT_ROW)

        if at >= 0:             # its own line alone: the songs' caches make the file megabytes
            row = raw[at + len(_FONT_ROW):raw.find(b"\n", at + 1)]
            font = json.loads(row.strip().rstrip(b","))
        else:
            font = json.loads(raw).get("font")

        return split_font(str(font or ""))[0]
    except Exception:                                    # noqa: BLE001
        return ""


def _warm_fonts(folder, families: list[str]) -> None:
    """The fallback search for each family and weight, by loading an SVG that uses them."""
    rows = []
    y = 20

    for fam in families:
        for w in _WARM_WEIGHTS:
            rows.append(f'<text x="2" y="{y}" font-family={quoteattr(fam)} font-size="20" '
                        f'font-weight="{w}">{_WARM_TEXT}</text>')
            y += 24

    body = (f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="{y}">'
            + "".join(rows) + "</svg>")
    path = folder / "fallback-warm.svg"

    try:
        folder.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != body:
            path.write_text(body, encoding="utf-8")
    except OSError:
        return

    def run() -> None:
        t = time.perf_counter()

        try:
            from PyQt6.QtGui import QImage

            QImage().load(str(path))
        except Exception:                                # noqa: BLE001
            pass

        WARM_S[0] = round(time.perf_counter() - t, 3)

    threading.Thread(target=run, name="font-fallbacks", daemon=True).start()


def begin(argv: list[str]) -> None:
    global SPENT
    if os.name != "nt" or os.environ.get("QT_QPA_PLATFORM"):
        return

    if any(a.split("=", 1)[0] in SKIP for a in argv[1:]):
        return

    t = time.perf_counter()

    try:
        from media_controls import spotify_dom

        spotify_dom.look_early(_port(argv))
    except Exception:                                    # noqa: BLE001
        pass

    try:
        from PyQt6.QtWidgets import QApplication

        if QApplication.instance() is None:
            import lyric_sources as LS
            from drawing import gpu_canvas as GC

            GC.no_vsync_wait()

            app = QApplication(list(argv) + GC.platform_args())

            _APP.append(app)
            GC.settle_fonts(app)

            fonts = LS.cache_root() / "fonts"
            fams = GC.register_fonts(fonts)
            own = _font_setting(LS)

            if own and own + GC.ALIAS not in fams:       # not downloaded: installed here?
                fams.append(GC.register_local(own) or own)

            fams.append("Segoe UI")
            _warm_fonts(fonts, [f for f in dict.fromkeys(fams) if f])
    except Exception:                                    # noqa: BLE001
        pass

    SPENT = round(time.perf_counter() - t, 3)
