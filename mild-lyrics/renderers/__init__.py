"""How the lyric column is drawn, one file per look. `Flow` (the stack) is the default.

A renderer must leave view.line_rects and view.content_h, and add each word it draws to
view.word_ink where that is a list (word_ink.py). `registry` has them all by name."""

from .common import (  # noqa: F401
    _blur, _playing, _smooth, adv, blit, blit_faded, FACE_GAP, LONG_DOC, MAX_BLUR, mono,
    soft_scale, TEXT,
)
from .base import Renderer  # noqa: F401
from .flow import Flow, Snap  # noqa: F401
from .easing import (  # noqa: F401
    _bezier, _CJK, _EASE_OUT, _emp_easing, _ja_starts, _spring_policy, Emph, Spring,
)
from .amll import Amll  # noqa: F401
from .pinned import Cards, Karaoke, Pinned, Spotlight, Word  # noqa: F401
from .spicy_curves import _gauss, _rtl  # noqa: F401
from .spicy import Spicy  # noqa: F401
from .plugin_scene import PluginScene  # noqa: F401
from .registry import add_plugin_renderers, RENDER_MODES, RENDERERS  # noqa: F401
