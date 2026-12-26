"""A GL context's plain drawing calls, desktop GL or OpenGL ES. Notes: docs/notes/mild-lyrics/drawing/gpu_canvas.md."""

from __future__ import annotations

import ctypes

from PyQt6.QtOpenGL import QOpenGLVersionFunctionsFactory, QOpenGLVersionProfile


class CtypesGl:
    """The GL calls the canvases and the video use, from the context through ctypes."""

    def __init__(self, ctx) -> None:
        u, i, p = ctypes.c_uint, ctypes.c_int, ctypes.c_void_p
        fn = getattr(ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE)

        def get(name, *args):
            ptr = ctx.getProcAddress(name.encode())

            if not ptr:
                raise RuntimeError(f"no {name}")

            return fn(None, *args)(int(ptr))

        self._gen = get("glGenTextures", i, ctypes.POINTER(u))
        self.glBindTexture = get("glBindTexture", u, u)
        self.glTexParameteri = get("glTexParameteri", u, u, i)
        self.glPixelStorei = get("glPixelStorei", u, i)
        self.glActiveTexture = get("glActiveTexture", u)
        self._img = get("glTexImage2D", u, i, i, i, i, i, u, u, p)
        self._sub = get("glTexSubImage2D", u, i, i, i, i, i, u, u, p)
        self.glEnable = get("glEnable", u)
        self.glDisable = get("glDisable", u)
        self.glViewport = get("glViewport", i, i, i, i)
        self.glFlush = get("glFlush")
        self.glBlendFunc = get("glBlendFunc", u, u)
        self.glDrawArrays = get("glDrawArrays", u, i, i)

    def glGenTextures(self, n: int) -> list:
        ids = (ctypes.c_uint * n)()

        self._gen(n, ids)
        return list(ids)

    @staticmethod
    def _ptr(data):
        """A pointer into `data` (the planes' bytes, or a memoryview of them); GL reads no further than it needs."""
        data = data.obj if isinstance(data, memoryview) else data

        return ctypes.cast(ctypes.c_char_p(data), ctypes.c_void_p)

    def glTexImage2D(self, t, lv, ifmt, w, h, b, fmt, typ, data) -> None:
        self._img(t, lv, ifmt, w, h, b, fmt, typ, self._ptr(data))

    def glTexSubImage2D(self, t, lv, x, y, w, h, fmt, typ, data) -> None:
        self._sub(t, lv, x, y, w, h, fmt, typ, self._ptr(data))


def functions(ctx):
    """`ctx`'s GL 2.0 calls: PyQt's, or by name where it refuses, as it does on OpenGL ES (what NVIDIA
    gives a Wayland window). They are this context's own, and not free to ask for: keep them with it."""
    prof = QOpenGLVersionProfile()

    prof.setVersion(2, 0)

    got = None if ctx.isOpenGLES() else QOpenGLVersionFunctionsFactory.get(prof, ctx)

    return got if got is not None else CtypesGl(ctx)
