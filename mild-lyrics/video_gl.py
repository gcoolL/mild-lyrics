"""Music video frames drawn on the GPU: the decoder's YUV planes as textures, BT.709 in a shader.

At 1080p the numpy conversion took 38ms a frame idle and 100-230ms while the GUI thread held
the GIL (2026-12-14, i7-1255U), and the wall's CPU rescale of the frame another 10-16ms: 10fps.
Uploading the planes costs ~1ms; the GL painter scales for nothing. Used only under a GL
painter (the GPU canvases); raster painters still get music_video's QImage.
Notes: docs/notes/mild-lyrics/music_video.md (2026-12-14).
"""
from __future__ import annotations

import ctypes
import sys

from PyQt6.QtCore import QRectF
from PyQt6.QtGui import QPainter, QPaintEngine, QVector2D

try:
    from PyQt6.QtGui import QOpenGLContext
    from PyQt6.QtOpenGL import QOpenGLShader, QOpenGLShaderProgram
except ImportError:                                      # no QtOpenGL built
    QOpenGLContext = None

GL_TEXTURE_2D, GL_TEXTURE0, GL_BLEND, GL_TRIANGLE_STRIP = 0x0DE1, 0x84C0, 0x0BE2, 0x0005
GL_LUMINANCE, GL_LUMINANCE_ALPHA, GL_UNSIGNED_BYTE = 0x1909, 0x190A, 0x1401
GL_TEXTURE_MIN_FILTER, GL_TEXTURE_MAG_FILTER, GL_LINEAR = 0x2801, 0x2800, 0x2601
GL_TEXTURE_WRAP_S, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE = 0x2802, 0x2803, 0x812F
GL_UNPACK_ALIGNMENT = 0x0CF5
GL_ONE, GL_ONE_MINUS_SRC_ALPHA, GL_SRC_ALPHA = 1, 0x0303, 0x0302

_VERT = """
attribute highp vec2 pos;
attribute highp vec2 tc;
varying highp vec2 uv;
void main() { uv = tc; gl_Position = vec4(pos, 0.0, 1.0); }
"""
# BT.709, limited range, as music_video._rgb. `nv12`: chroma in one texture, u in .r, v in .a.
_FRAG = """
uniform sampler2D ty;
uniform sampler2D tu;
uniform sampler2D tv;
uniform bool nv12;
uniform highp float alpha;
varying highp vec2 uv;
void main() {
    highp float y = 1.164 * (texture2D(ty, uv).r - 0.0627);
    highp float u, v;
    if (nv12) { highp vec4 c = texture2D(tu, uv); u = c.r - 0.502; v = c.a - 0.502; }
    else { u = texture2D(tu, uv).r - 0.502; v = texture2D(tv, uv).r - 0.502; }
    highp vec3 rgb = clamp(vec3(y + 1.793 * v, y - 0.213 * u - 0.533 * v, y + 2.112 * u), 0.0, 1.0);
    gl_FragColor = vec4(rgb * alpha, alpha);
}
"""


def gl_painter(p: QPainter) -> bool:
    """Whether `p` paints through OpenGL (a GPU canvas), so frames can be drawn here."""
    if QOpenGLContext is None or QOpenGLContext.currentContext() is None:
        return False
    eng = p.paintEngine()
    return eng is not None and eng.type() == QPaintEngine.Type.OpenGL2


_FN = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)    # APIENTRY: stdcall on 32-bit Windows
_u, _i, _p = ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
_CALLS = {"glActiveTexture": (_u,), "glBindTexture": (_u, _u), "glBlendFunc": (_u, _u),
          "glDrawArrays": (_u, _i, _i), "glEnable": (_u,), "glGenTextures": (_i, ctypes.POINTER(_u)),
          "glPixelStorei": (_u, _i), "glTexParameteri": (_u, _u, _i),
          "glTexImage2D": (_u, _i, _i, _i, _i, _i, _u, _u, _p),
          "glTexSubImage2D": (_u, _i, _i, _i, _i, _i, _u, _u, _p)}


class _Gl:
    """The GL calls used here, asked of the context by name. Qt's versioned function objects are
    desktop GL only, and a Wayland window can be given OpenGL ES (NVIDIA was), where the factory
    returns None and every frame went to the CPU (2026-12-21)."""

    def __init__(self, ctx) -> None:
        for name, args in _CALLS.items():
            ptr = ctx.getProcAddress(name.encode())
            if not ptr:
                raise RuntimeError(f"no {name}")
            setattr(self, name, _FN(None, *args)(int(ptr)))


class _Ctx:
    """One GL context's program, textures and functions (a context's own: never shared on)."""

    def __init__(self, ctx) -> None:
        self.gl = _Gl(ctx)
        prog = QOpenGLShaderProgram()
        if not (prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Vertex, _VERT)
                and prog.addShaderFromSourceCode(QOpenGLShader.ShaderTypeBit.Fragment, _FRAG)
                and prog.link()):
            raise RuntimeError("video shader: " + prog.log())
        self.prog = prog
        names = (_u * 3)()
        self.gl.glGenTextures(3, names)
        self.tex = list(names)
        for tid in self.tex:
            self.gl.glBindTexture(GL_TEXTURE_2D, tid)
            for k, v in ((GL_TEXTURE_MIN_FILTER, GL_LINEAR), (GL_TEXTURE_MAG_FILTER, GL_LINEAR),
                         (GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE), (GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)):
                self.gl.glTexParameteri(GL_TEXTURE_2D, k, v)
        self.gl.glBindTexture(GL_TEXTURE_2D, 0)
        self.sizes = [None, None, None]     # (w, h, format) each texture was made with
        self.frame = None                   # the frame the textures hold

    def upload(self, f) -> None:
        if self.frame is f:
            return
        gl = self.gl
        hc = (f.h + 1) // 2
        if f.kind == "nv12":
            parts = [(f.planes[0], f.planes[0][1], f.h, GL_LUMINANCE),
                     (f.planes[1], f.planes[1][1] // 2, hc, GL_LUMINANCE_ALPHA)]
        else:
            parts = [(f.planes[0], f.planes[0][1], f.h, GL_LUMINANCE),
                     (f.planes[1], f.planes[1][1], hc, GL_LUMINANCE),
                     (f.planes[2], f.planes[2][1], hc, GL_LUMINANCE)]
        gl.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        try:
            for i, ((buf, _stride), w, h, fmt) in enumerate(parts):
                gl.glActiveTexture(GL_TEXTURE0 + i)
                gl.glBindTexture(GL_TEXTURE_2D, self.tex[i])
                need = w * h * (2 if fmt == GL_LUMINANCE_ALPHA else 1)
                if len(buf) < need:                  # GL reads off the pointer: a short plane segfaults
                    raise RuntimeError(f"plane {i} short: {len(buf)} < {need}")
                if self.sizes[i] != (w, h, fmt):
                    gl.glTexImage2D(GL_TEXTURE_2D, 0, fmt, w, h, 0, fmt, GL_UNSIGNED_BYTE, buf)
                    self.sizes[i] = (w, h, fmt)
                else:
                    gl.glTexSubImage2D(GL_TEXTURE_2D, 0, 0, 0, w, h, fmt, GL_UNSIGNED_BYTE, buf)
        finally:
            gl.glActiveTexture(GL_TEXTURE0)
            # Back to GL's default: Qt's glyph cache uploads its rows assuming 4, and left at 1
            # new glyphs came out sheared into stripes (2026-12-14).
            gl.glPixelStorei(GL_UNPACK_ALIGNMENT, 4)
        self.frame = f


_CTX: dict = {}        # id(context) -> (context, _Ctx); a context gone is dropped on its own signal
_BROKEN: list = []     # why drawing here failed once: not tried again this run
LOG = [None]           # (ev, **fields): set by the window, so that failure is in follow.log


def usable() -> bool:
    return QOpenGLContext is not None and not _BROKEN


def _for(ctx) -> _Ctx:
    got = _CTX.get(id(ctx))
    if got is not None and got[0] is ctx:
        return got[1]
    c = _Ctx(ctx)
    _CTX[id(ctx)] = (ctx, c)
    ctx.aboutToBeDestroyed.connect(lambda k=id(ctx): _CTX.pop(k, None))
    return c


def draw(p: QPainter, f, dst: QRectF, src: QRectF, opacity: float = 1.0, plus: bool = False) -> bool:
    """Draw frame `f` (a music_video.Planes), its `src` pixels into `dst` (the painter's own
    coordinates), at `opacity` (the painter's own is not used); `plus` adds it (glitch fringes). False, drawing nothing, if GL
    could not: the caller draws f.image() instead."""
    if _BROKEN or not gl_painter(p):
        return False
    try:
        c = _for(QOpenGLContext.currentContext())
        dev = p.device()
        dw, dh = dev.width() * dev.devicePixelRatioF(), dev.height() * dev.devicePixelRatioF()
        r = p.deviceTransform().mapRect(dst)
        a = opacity
        p.beginNativePainting()
        try:
            c.upload(f)
            gl = c.gl
            x0, x1 = r.left() / dw * 2 - 1, r.right() / dw * 2 - 1
            y0, y1 = 1 - r.top() / dh * 2, 1 - r.bottom() / dh * 2
            if getattr(dev, "paintFlipped", lambda: False)():
                y0, y1 = -y0, -y1
            sw = f.planes[0][1]                      # textures are the planes' strides wide
            u0, u1 = src.left() / sw, src.right() / sw
            v0, v1 = src.top() / f.h, src.bottom() / f.h
            gl.glEnable(GL_BLEND)
            gl.glBlendFunc(GL_ONE, GL_ONE if plus else GL_ONE_MINUS_SRC_ALPHA)
            for i in range(3 if f.kind != "nv12" else 2):
                gl.glActiveTexture(GL_TEXTURE0 + i)
                gl.glBindTexture(GL_TEXTURE_2D, c.tex[i])
            c.prog.bind()
            c.prog.setUniformValue("ty", 0)
            c.prog.setUniformValue("tu", 1)
            c.prog.setUniformValue("tv", 2 if f.kind != "nv12" else 1)
            c.prog.setUniformValue("nv12", f.kind == "nv12")
            c.prog.setUniformValue("alpha", float(max(0.0, min(1.0, a))))
            pos, tc = c.prog.attributeLocation("pos"), c.prog.attributeLocation("tc")
            c.prog.enableAttributeArray(pos)
            c.prog.enableAttributeArray(tc)
            c.prog.setAttributeArray(pos, [QVector2D(x0, y0), QVector2D(x1, y0),
                                           QVector2D(x0, y1), QVector2D(x1, y1)])
            c.prog.setAttributeArray(tc, [QVector2D(u0, v0), QVector2D(u1, v0),
                                          QVector2D(u0, v1), QVector2D(u1, v1)])
            gl.glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
            c.prog.disableAttributeArray(pos)
            c.prog.disableAttributeArray(tc)
            c.prog.release()
            for i in (2, 1, 0):
                gl.glActiveTexture(GL_TEXTURE0 + i)
                gl.glBindTexture(GL_TEXTURE_2D, 0)
        finally:
            p.endNativePainting()
        return True
    except Exception as e:                               # noqa: BLE001
        _BROKEN.append(repr(e))
        if LOG[0] is not None:
            LOG[0]("gl-broken", why=repr(e))
        else:
            print(f"video_gl: {e!r}", file=sys.stderr)
        return False
