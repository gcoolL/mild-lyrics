"""The window drawn on the GPU: a QOpenGLWidget child over the whole window
that takes the window's QPainter calls (LyricsView.paint_onto)."""

from __future__ import annotations

import os
import sys
import time

from PyQt6.QtCore import QEvent, QRect, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QPainter, QSurfaceFormat, QVector2D
from PyQt6.QtWidgets import QApplication

from drawing import screen_row as SR

try:
    from PyQt6.QtOpenGLWidgets import QOpenGLWidget
    from PyQt6.QtOpenGL import (QOpenGLFramebufferObject,
                                QOpenGLFramebufferObjectFormat,
                                QOpenGLPaintDevice, QOpenGLShader,
                                QOpenGLShaderProgram)

    from . import gl_calls
except ImportError:                                      # no QtOpenGL built
    QOpenGLWidget = None

# The last step of a `straight` canvas's frame: the painted picture, its
# colours divided back out of their alpha. `highp` is said each time: OpenGL ES has no default.
_VERT = """
attribute highp vec2 pos;
varying highp vec2 uv;
void main() { uv = pos * 0.5 + 0.5; gl_Position = vec4(pos, 0.0, 1.0); }
"""
_FRAG = """
uniform sampler2D tex;
varying highp vec2 uv;
void main() {
    highp vec4 c = texture2D(tex, uv);
    gl_FragColor = c.a > 0.0 ? vec4(c.rgb / c.a, c.a) : vec4(0.0);
}
"""
# A `held` canvas's: the frame drawn ahead, copied as it is.
_FRAG_COPY = """
uniform sampler2D tex;
varying highp vec2 uv;
void main() { gl_FragColor = texture2D(tex, uv); }
"""
GL_BLEND, GL_SCISSOR_TEST, GL_TEXTURE_2D, GL_TEXTURE0 = (
    0x0BE2, 0x0C11, 0x0DE1, 0x84C0)
GL_TRIANGLE_STRIP = 0x0005

MODES = ["auto", "on", "off"]

# The platforms it has been run on -- KWin Wayland, on an NVIDIA card, 2026-10-02:
# there a long swap is legitimate and frame-ahead is on by default.
TESTED: tuple = ("wayland",)

# Where "auto" picks the GPU: the tested platforms, and Windows, where the CPU drawing a 125%
# window was a core and a half on a laptop (2026-11-28). Windows keeps the freeze fallback
# (STALL_S) and frame-ahead stays "on"-only there, since both still read TESTED.
AUTO_ON: tuple = TESTED + ("windows",)

# Multisampling. Qt's GL engine only antialiases the edges of shapes -- the
# rounded art, the progress bar, every circle -- through it; without it they
# come out stair-stepped where the raster engine had them smooth.
SAMPLES = 4

# How long a new canvas has, while the window is on screen, to paint its
# first frame before it is taken for broken and the CPU draws again.
PROBATION_MS = 3000

# Where presenting a frame must not wait for the display. Windows' OpenGL
# swap blocks the GUI thread until vblank (Qt's own multi-window test: about
# 20fps on Intel's driver), and the player paces itself with a timer there.
# Not run on Windows: see docs/notes/mild-lyrics/drawing/gpu_canvas.md.
NO_VSYNC_WAIT = ("win32",)


def swap_unpaced() -> bool:
    """Whether a swap here returns without waiting for the display (NO_VSYNC_WAIT):
    then it cannot say when to draw ahead, and a `held` canvas with the vertical blank
    does instead."""
    return sys.platform.startswith(NO_VSYNC_WAIT)


# A swap blocked this long, with the window up, is a freeze: the CPU takes
# over for the session. Screen recorders on Windows have caused it.
STALL_S = 1.0


def platform_args() -> list[str]:
    """Extra QApplication arguments: on Windows, Qt's FreeType font engine.

    Through Qt's GL paint engine, DirectWrite's glyphs at a fractional scale
    (125%) are laid out with words run together -- "DeliversPizzas",
    "MP3127" -- in every hinting mode; the raster engine has them right.
    FreeType's are spaced right on the GPU too, and look as they do on Linux;
    colour emoji stay colour. Qt 6.12, 2026-12-04. QT_QPA_PLATFORM, when set,
    is left to decide. Then settle_fonts(app): see there."""
    if sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM"):
        return []

    FREETYPE[0] = True

    return ["-platform", "windows:fontengine=freetype"]


FREETYPE = [False]          # platform_args() chose FreeType on Windows


def hinted(font):
    """`font` with vertical hinting where platform_args() chose FreeType: Windows'
    FreeType hints fully by default, every advance a whole pixel, and small text
    comes out loosely, unevenly spaced ("Save  as  preset"). Vertical is Linux's
    "slight": the spacing as designed. Elsewhere `font` unchanged."""
    if FREETYPE[0]:
        from PyQt6.QtGui import QFont

        font.setHintingPreference(QFont.HintingPreference.PreferVerticalHinting)

    return font


def settle_fonts(app) -> None:
    """After the QApplication: hinted() on its font, which every font that sets
    no hinting of its own takes it from."""
    if FREETYPE[0]:
        app.setFont(hinted(app.font()))


# Downloaded fonts (the cache's fonts/) are named *.v<FONT_REV>.ttf; lyrics_gui fetches them.
# A family's single weights, where fetched, are in fonts/weights/ as <name>-<weight>.v<FONT_REV>.ttf.
FONT_REV = 1
WEIGHTS_DIR = "weights"
_REGISTERED: dict = {}      # path -> (its id, its families), registered once
_FAMILIES: dict = {}        # a family's file -> the families its registered files gave


def is_variable(path) -> bool:
    """Whether a TrueType/OpenType file has a variation axis (an fvar table)."""
    try:
        with open(path, "rb") as f:
            n = int.from_bytes(f.read(12)[4:6], "big")
            dirs = f.read(16 * n)
    except OSError:
        return False

    return any(dirs[16 * i:16 * i + 4] == b"fvar" for i in range(n))


def singles_wanted(path) -> bool:
    """Whether a downloaded family is better drawn from its single-weight files.

    A static file is one weight: every other weight Qt draws from it is faked
    (2026-12-08: Poppins, Bebas Neue and the like only ever had their regular).
    On Linux even a variable file: a font the app registers itself becomes just
    its default face there, and FreeType then thickens any weight from 700 up
    over the axis already set, because the file says it is light. Outfit's
    default is Thin (100), so its bold drew bolder than bold."""
    return not sys.platform.startswith(("win", "darwin")) or not is_variable(path)


def weight_files(folder, stem: str) -> list:
    """The single-weight files fetched for the family file `<stem>.v<REV>.ttf`."""
    try:
        return sorted(p for p in (folder / WEIGHTS_DIR).glob(f"*.v{FONT_REV}.ttf")
                      if p.name[:-len(f".v{FONT_REV}.ttf")].rpartition("-")[0] == stem)
    except OSError:
        return []


# What a downloaded family is registered as: its own name and this (12-12). Under the bare name
# a copy installed on the machine competed with it, and Qt drew Outfit from the installed file,
# extra bold, while without it installed the same setting drew regular.
ALIAS = " (Mild Lyrics)"


def _sfnt_sum(data: bytes) -> int:
    import struct

    data += b"\0" * (-len(data) % 4)
    return sum(struct.unpack(f">{len(data) // 4}L", data)) & 0xFFFFFFFF


def renamed(blob: bytes, family: str) -> bytes:
    """A TrueType/OpenType file with its family names (name IDs 1 and 16) set to `family`, its
    full and PostScript names (4, 6) to match, styles kept, the checksums made again (an
    untouched table's is the file's own: adding one up costs ~30 ms a megabyte); `blob`
    unchanged where its tables are not the usual kind."""
    import re
    import struct

    try:
        num = struct.unpack(">H", blob[4:6])[0]
        tables, sums = {}, {}

        for i in range(num):
            tag, sums[tag], off, length = struct.unpack(">4sLLL", blob[12 + 16 * i:28 + 16 * i])
            tables[tag] = blob[off:off + length]

        name = tables[b"name"]
        fmt, count, soff = struct.unpack(">HHH", name[:6])

        if fmt != 0 or b"head" not in tables:
            return blob

        recs, styles = [], {}

        for i in range(count):
            pid, eid, lid, nid, ln, off = struct.unpack(">6H", name[6 + 12 * i:18 + 12 * i])
            s = name[soff + off:soff + off + ln]

            recs.append([pid, eid, lid, nid, s])
            if nid in (2, 17):
                enc = "utf-16-be" if pid in (0, 3) else "latin-1"

                styles.setdefault((pid, eid, lid, nid), s.decode(enc, "replace"))

        ps = re.sub(r"[^A-Za-z0-9-]", "", family)[:40]

        for r in recs:
            pid, eid, lid, nid = r[:4]
            style = styles.get((pid, eid, lid, 17)) or styles.get((pid, eid, lid, 2)) or "Regular"
            text = {1: family, 16: family, 4: f"{family} {style}",
                    6: f"{ps}-{re.sub(r'[^A-Za-z0-9]', '', style)}"}.get(nid)

            if text is not None:
                r[4] = text.encode("utf-16-be") if pid in (0, 3) else text.encode("latin-1", "replace")

        recs.sort(key=lambda r: tuple(r[:4]))

        heads, store = [], b""

        for pid, eid, lid, nid, s in recs:
            heads.append(struct.pack(">6H", pid, eid, lid, nid, len(s), len(store)))
            store += s

        tables[b"name"] = struct.pack(">3H", 0, len(recs), 6 + 12 * len(recs)) + b"".join(heads) + store

        tables.pop(b"DSIG", None)

        sums[b"name"] = _sfnt_sum(tables[b"name"])
        tags = sorted(tables)
        n = len(tags)
        es = n.bit_length() - 1
        out_dir, body, head_at = b"", [], 0
        at = 12 + 16 * n

        for tag in tags:
            data = tables[tag]

            if tag == b"head":
                data = data[:8] + b"\0\0\0\0" + data[12:]
                sums[tag] = _sfnt_sum(data)
                head_at = at

            out_dir += struct.pack(">4sLLL", tag, sums[tag], at, len(data))
            body.append(data + b"\0" * (-len(data) % 4))
            at += len(body[-1])

        top = blob[:4] + struct.pack(">4H", n, 16 << es, es, 16 * n - (16 << es)) + out_dir
        font = bytearray(b"".join([top, *body]))
        whole = _sfnt_sum(top) + sum(sums[tag] for tag in tags)
        font[head_at + 8:head_at + 12] = struct.pack(">L", (0xB1B0AFBA - whole) & 0xFFFFFFFF)

        return bytes(font)
    except Exception:                                    # noqa: BLE001
        return blob


# Fonts every Windows has: Qt finds and draws them right, so first_family leaves them to it.
WINDOWS_OWN = ("Segoe UI Variable Display", "Segoe UI", "Arial")


def first_family(names, have) -> str | None:
    """The first of `names` here: of each, our downloaded copy (its ALIAS), then an installed one
    loaded by us (register_local), then whatever Qt has under the plain name."""
    for n in names:
        if n + ALIAS in have:
            return n + ALIAS

        if n not in WINDOWS_OWN and (got := register_local(n)):
            return got

        if n in have:
            return n

    return None


_LOCAL: dict = {}           # font_key of a family -> what its installed files were registered as


def register_local(family: str, deep: bool = False) -> str | None:
    """An installed family, loaded from its own files under its ALIAS as a downloaded one is;
    returns that name, None where it is not found or Qt has it right (local_fonts: what Qt gets
    wrong, and `deep`)."""
    from drawing import local_fonts as LFN

    key = LFN.font_key(family)

    if key in _LOCAL:
        return _LOCAL[key]

    try:
        from PyQt6.QtCore import QByteArray
        from PyQt6.QtGui import QFontDatabase

        name, files = LFN.files_of(family, deep)
        ids = []

        for path in files:
            try:
                blob = renamed(path.read_bytes(), name + ALIAS)
            except OSError:
                continue

            idx = QFontDatabase.addApplicationFontFromData(QByteArray(blob))

            if idx < 0:
                continue

            if name + ALIAS in QFontDatabase.applicationFontFamilies(idx):
                ids.append(idx)
            else:                                        # its names would not change
                QFontDatabase.removeApplicationFont(idx)

        if ids:
            _LOCAL[key] = name + ALIAS

            return name + ALIAS
    except Exception:                                    # noqa: BLE001
        pass

    return None


def _add_font(path: str):
    """(id, families) of a downloaded file registered under its family's ALIAS; as the file
    stands where that cannot be done."""
    from PyQt6.QtCore import QByteArray
    from PyQt6.QtGui import QFontDatabase

    idx = QFontDatabase.addApplicationFont(path)
    fams = list(QFontDatabase.applicationFontFamilies(idx)) if idx >= 0 else []

    if not fams or fams[0].endswith(ALIAS):
        return idx, fams

    try:
        with open(path, "rb") as f:
            blob = renamed(f.read(), fams[0] + ALIAS)
    except OSError:
        return idx, fams

    idx2 = QFontDatabase.addApplicationFontFromData(QByteArray(blob))
    fams2 = list(QFontDatabase.applicationFontFamilies(idx2)) if idx2 >= 0 else []

    if not fams2 or not fams2[0].endswith(ALIAS):
        if idx2 >= 0:
            QFontDatabase.removeApplicationFont(idx2)

        return idx, fams

    QFontDatabase.removeApplicationFont(idx)
    return idx2, fams2


def register_fonts(folder) -> list[str]:
    """Register the downloaded fonts in `folder` with Qt, each file once; returns
    their families. A family with its single weights fetched (and wanted:
    singles_wanted) is registered from those instead, and its one file taken
    back out if it went in before they came."""
    from PyQt6.QtGui import QFontDatabase

    fams: list[str] = []

    try:
        paths = sorted(folder.glob(f"*.v{FONT_REV}.ttf"))
    except OSError:
        return fams

    for path in paths:
        singles = weight_files(folder, path.name[:-len(f".v{FONT_REV}.ttf")])
        use = singles if singles and singles_wanted(path) else [path]

        if use is singles and str(path) in _REGISTERED:
            idx, _old = _REGISTERED.pop(str(path))

            if idx >= 0:
                QFontDatabase.removeApplicationFont(idx)

        got: list[str] = []

        for p in use:
            key = str(p)

            if key not in _REGISTERED:
                _REGISTERED[key] = _add_font(key)

            got += [f for f in _REGISTERED[key][1] if f not in got]

        _FAMILIES[str(path)] = got

        fams += got

    return fams


def families_of(path) -> list[str]:
    """The families a downloaded family file was registered as (register_fonts)."""
    return list(_FAMILIES.get(str(path), ()))


def _wayland_ahead() -> bool:
    """Whether the QApplication about to be made will be a Wayland one."""
    plat = os.environ.get("QT_QPA_PLATFORM", "")

    return bool(os.environ.get("WAYLAND_DISPLAY")) and (not plat or plat.startswith("wayland"))


def no_vsync_wait(paced: bool = False) -> None:
    """Before the QApplication: ask for swap interval 0 where it blocks. `paced`:
    the program times its own frames by the compositor's callbacks (FrameClock),
    so on Wayland too the swap need not hold the GUI thread for the last one."""
    if not (sys.platform.startswith(NO_VSYNC_WAIT) or (paced and _wayland_ahead())):
        return

    fmt = QSurfaceFormat.defaultFormat()

    fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)


def wanted(mode: str) -> bool:
    """Whether this setting asks for the GPU on the platform we are on."""
    if QOpenGLWidget is None or mode == "off":
        return False

    plat = QApplication.platformName() or ""

    if plat in ("offscreen", "minimal", "vnc", "linuxfb"):
        return False

    if mode == "on":
        return True

    return plat.startswith(AUTO_ON)


ON_INIT: list = [None]      # called on every new GL context (startup marks)

if QOpenGLWidget is not None:
    class GpuCanvas(QOpenGLWidget):
        """A widget's paint, on a GL surface laid over all of it; `paint(p)`
        defaults to `view.paint_onto`. See editor/widgets/gpu.py for the editor's
        use."""

        failed = pyqtSignal()

        def __init__(self, view, paint=None, owner=None,
                     partial: bool = False, straight: bool = False,
                     held: bool = False) -> None:
            super().__init__(view)

            # With `straight`, the frame is handed over in straight alpha,
            # since Qt composites a QOpenGLWidget as straight (see
            # _paint_straight).
            self.straight = straight
            # With `held`, a frame can be painted ahead (draw_ahead) into the
            # canvas's own framebuffer and shown later by present(), a copy:
            # Windows' Draw ahead, timed by the vertical blank since the swap
            # there does not wait (swap_unpaced). Like `straight`, the
            # multisampling is in that framebuffer, not the widget's.
            self.held = held
            self._ahead = False             # a frame drawn ahead, not yet shown
            self.held_failed = False
            self.shown = 0                  # paints of a held canvas: one per swap it takes part in
            self.swapped_at = 0.0           # when the last swap came back (perf_counter)
            self._ms = self._flat = self._prog = self._gl = None
            self.view = view
            self.paint = paint or view.paint_onto
            # Who decides whether this canvas is still wanted: whatever holds
            # it as `gl_canvas`.
            self.owner = owner or view

            self._row = SR.Row(view)        # fullscreen on Windows (screen_row.py)

            view.installEventFilter(self)

            # With `partial`, update(rect) repaints only that rect and keeps
            # the rest of the last frame -- see paintGL.
            self.partial = partial
            self._full = True
            self._dirty = None

            if partial:
                self.setUpdateBehavior(
                    QOpenGLWidget.UpdateBehavior.PartialUpdate)

            fmt = QSurfaceFormat()

            # A straight canvas multisamples its own framebuffer instead.
            fmt.setSamples(0 if straight or held else SAMPLES)
            fmt.setAlphaBufferSize(8)
            if sys.platform.startswith(NO_VSYNC_WAIT):
                fmt.setSwapInterval(0)

            self.setFormat(fmt)
            # Drawn over the window's own surface rather than under it, so
            # the alpha in it reaches the desktop in clear mode.
            self.setAttribute(Qt.WidgetAttribute.WA_AlwaysStackOnTop)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

            self.painted = 0
            self.why = ""
            self._painted_at = None

            self.frameSwapped.connect(self._swapped)
            self.fit()
            self.show()
            QTimer.singleShot(PROBATION_MS, self._probation)

        def fit(self) -> None:
            """Onto the view, as it is now (as DirectCanvas's)."""
            self.setGeometry(self.view.rect())
            self._row.fit()

        def update(self, *a) -> None:
            """A repaint; of only the rect given, on a partial canvas. Any
            update without one, anywhere in the frame, makes it a full one.
            A frame now: one drawn ahead is painted over, not shown."""
            self._ahead = False

            if self.partial and a and not self._full:
                rect = QRect(a[0]) if len(a) == 1 else QRect(*a)
                self._dirty = rect if self._dirty is None else self._dirty.united(rect)
            else:
                self._full = True

            super().update()

        def repaint(self, *a) -> None:
            self._ahead = False

            super().repaint(*a)

        def draw_ahead(self) -> bool:
            """Paint the next frame now, into the canvas's own framebuffer,
            for present() to show (`held` only). The GPU is set going on it
            at once, so it is done by the time it is shown. False where it
            could not be: the caller paints the usual way."""
            if not self.held or not self.isValid():
                return False

            self.makeCurrent()
            try:
                self._draw_own()
                self._funcs().glFlush()
            except Exception:                            # noqa: BLE001
                import traceback

                traceback.print_exc()
                self._give_up_held()
                return False
            finally:
                self.doneCurrent()

            self._ahead = True

            return True

        def present(self) -> bool:
            """Show the frame drawn ahead, now: a copy, far quicker than the
            paint, and the window composed and swapped before this returns --
            through Qt's posted update it was another 1.2ms (2.7 at p95) before
            the copy even began. False when there is none to show."""
            if not (self.held and self._ahead and self._own_fits()):
                return False

            QOpenGLWidget.repaint(self)         # not self.repaint: that drops it
            return True

        def has_ahead(self) -> bool:
            return self.held and self._ahead

        def _give_up_held(self) -> None:
            """Drawing ahead failed: paint straight into the widget from now on
            (without the multisampling, which was the own framebuffer's)."""
            self.held = self._ahead = False
            self.held_failed = True

        def resizeGL(self, w: int, h: int) -> None:        # noqa: N802 (Qt name)
            self._full = True

        def showEvent(self, ev) -> None:                   # noqa: N802 (Qt name)
            super().showEvent(ev)

            self._full = True

        def paintGL(self) -> None:
            if self.straight:
                try:
                    self._paint_straight()
                except Exception:                        # noqa: BLE001
                    # No shaders, or no framebuffers: drawn wrong is worse
                    # than drawn by the CPU, so give the widget back.
                    import traceback

                    traceback.print_exc()

                    self.straight = False

                    QTimer.singleShot(0, self.failed.emit)

                return

            if self.held:
                try:
                    self._paint_held()
                    return
                except Exception:                        # noqa: BLE001
                    import traceback

                    traceback.print_exc()
                    self._give_up_held()

            self._paint_into(QPainter(self))

        def _paint_held(self) -> None:
            """The frame drawn ahead, copied in; or, with none (or none at
            this size), one painted now the same way."""
            if self._ahead and self._own_fits():
                self._painted_at = time.monotonic()     # the swap's wait, for _swapped
            else:
                self._draw_own()

            self._ahead = False

            self._show_own()
            self.shown += 1

        def _paint_into(self, p: QPainter) -> None:
            clip = None if self._full else self._dirty
            self._full, self._dirty = False, None

            if clip is not None:
                # Everything outside is last frame's, kept by PartialUpdate;
                # the painter is clipped, so the paint can skip the rest.
                p.setClipRect(clip)

            p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            p.fillRect(clip if clip is not None else self.rect(),
                       Qt.GlobalColor.transparent)
            p.setCompositionMode(
                QPainter.CompositionMode.CompositionMode_SourceOver)
            self.paint(p)
            self.painted += 1

            self._painted_at = time.monotonic()

        def _swapped(self) -> None:
            """Time the swap that just returned; a frozen one gives up."""
            self.swapped_at = time.perf_counter()
            at, self._painted_at = self._painted_at, None

            if at is None or getattr(self.owner, "gl_canvas", self) is not self:
                return

            took = time.monotonic() - at

            # Only where nobody has watched it work: the verified platforms
            # (TESTED) keep their GPU through a long wait that was legitimate.
            if (QApplication.platformName() or "").startswith(TESTED):
                return

            if took > STALL_S and self._showing():
                self.why = f"GPU drawing froze for {took:.1f}s"

                QTimer.singleShot(0, self.failed.emit)

        def initializeGL(self) -> None:                    # noqa: N802 (Qt name)
            """A new context -- on first show, and every time the window is
            made again (gpu.relay). What _paint_straight made lived in the
            old one, so it goes, and is made again in this one; the old
            context takes its own down with it when it goes."""
            self._drop_gl()
            self.context().aboutToBeDestroyed.connect(self._drop_gl)
            if ON_INIT[0] is not None:
                ON_INIT[0]()

        def _drop_gl(self) -> None:
            self._ms = self._flat = self._prog = self._gl = None
            self._full = True
            self._ahead = False             # it was in the old context's framebuffer

        def _paint_straight(self) -> None:
            """Paint into a multisampled framebuffer of our own, kept between
            frames for partial repaints, then resolve and copy it into the
            widget's through _FRAG."""
            self._draw_own()
            self._show_own()

        def _own_size(self) -> QSize:
            dpr = self.devicePixelRatioF()

            return QSize(max(1, round(self.width() * dpr)),
                         max(1, round(self.height() * dpr)))

        def _own_fits(self) -> bool:
            return self._flat is not None and self._flat.size() == self._own_size()

        def _draw_own(self) -> None:
            """Paint the frame into the canvas's own framebuffer, kept between
            frames for partial repaints: `_flat`, which _show_own copies from,
            by way of the multisampled `_ms` where there is multisampling.
            Without, `_flat` is painted itself -- one window-sized buffer and
            its depth less."""
            dpr = self.devicePixelRatioF()
            size = self._own_size()

            if self._flat is None or self._flat.size() != size:
                fmt = QOpenGLFramebufferObjectFormat()

                fmt.setAttachment(
                    QOpenGLFramebufferObject.Attachment.CombinedDepthStencil)
                if SAMPLES:
                    fmt.setSamples(SAMPLES)

                    self._ms = QOpenGLFramebufferObject(size, fmt)
                    self._flat = QOpenGLFramebufferObject(size)
                else:
                    self._ms = None
                    self._flat = QOpenGLFramebufferObject(size, fmt)

                self._full = True

            (self._ms or self._flat).bind()

            dev = QOpenGLPaintDevice(size)

            dev.setDevicePixelRatio(dpr)
            try:
                self._paint_into(QPainter(dev))
            except Exception:                            # noqa: BLE001
                # The frame's own error, reported as from paintGL: not the
                # GL's, so no reason to give the canvas up. (Taken for one,
                # a renderer mid-edit turned drawing ahead off for good.)
                sys.excepthook(*sys.exc_info())

            if self._ms is not None:
                QOpenGLFramebufferObject.blitFramebuffer(self._flat, self._ms)

        def _funcs(self):
            """The context's GL 2.0 functions."""
            # They are the CONTEXT's, and a QOpenGLWidget's context is
            # replaced whenever its window is made again -- on first show,
            # and by gpu.relay; kept past that, the next call went through a
            # dead one and crashed the editor. So kept per context, like
            # _prog: _drop_gl lets go of them as the old context goes, and
            # the context is checked too. Not asked for every frame: the
            # factory's get is no lookup -- 2.2ms a call on Iris Xe
            # (2026-12-09), a third of the editor's GUI thread while playing.
            ctx = self.context()
            gl, of = self._gl or (None, None)

            if of is not ctx:
                gl = gl_calls.functions(ctx)
                self._gl = (gl, ctx)

            return gl

        def _show_own(self) -> None:
            """Copy `_flat` into the widget's framebuffer: through _FRAG on a
            straight canvas, as it is on a held one."""
            size = self._flat.size()

            if self._prog is None:
                prog = QOpenGLShaderProgram(self)

                if not (prog.addShaderFromSourceCode(
                            QOpenGLShader.ShaderTypeBit.Vertex, _VERT)
                        and prog.addShaderFromSourceCode(
                            QOpenGLShader.ShaderTypeBit.Fragment,
                            _FRAG if self.straight else _FRAG_COPY)
                        and prog.link()):
                    raise RuntimeError("canvas copy shader: " + prog.log())

                self._prog = prog

            gl = self._funcs()

            # The widget's own: inside a QOpenGLWidget Qt points the
            # context's default framebuffer at it.
            QOpenGLFramebufferObject.bindDefault()
            gl.glViewport(0, 0, size.width(), size.height())
            gl.glDisable(GL_BLEND)
            gl.glDisable(GL_SCISSOR_TEST)
            gl.glActiveTexture(GL_TEXTURE0)
            gl.glBindTexture(GL_TEXTURE_2D, self._flat.texture())
            self._prog.bind()
            self._prog.setUniformValue("tex", 0)

            at = self._prog.attributeLocation("pos")

            self._prog.enableAttributeArray(at)
            self._prog.setAttributeArray(at, [QVector2D(-1, -1), QVector2D(1, -1),
                                              QVector2D(-1, 1), QVector2D(1, 1)])
            gl.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
            self._prog.disableAttributeArray(at)
            self._prog.release()
            gl.glBindTexture(GL_TEXTURE_2D, 0)

        def eventFilter(self, obj, ev) -> bool:           # noqa: N802 (Qt name)
            if obj is self.view and ev.type() in SR.REFIT:
                self.fit()

            if ev.type() in (QEvent.Type.Hide, QEvent.Type.WindowStateChange):
                self._painted_at = None     # a wait while away is no freeze

            return False

        def _showing(self) -> bool:
            showing = getattr(self.owner, "showing", None)

            if callable(showing):
                return showing()

            wh = self.view.window().windowHandle()

            return (self.view.isVisible() and self.isVisible()
                    and wh is not None and wh.isExposed())

        def _probation(self) -> None:
            """No frame yet: wait while there is nothing to show, give up
            once there was and none came."""
            if self.painted or getattr(self.owner, "gl_canvas", None) is not self:
                return

            if not self._showing():
                QTimer.singleShot(PROBATION_MS, self._probation)
                return

            self.why = "GPU drawing did not start here"

            self.failed.emit()
else:
    GpuCanvas = None
