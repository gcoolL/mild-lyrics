"""The song's music video behind its lyrics: found on YouTube, laid on the song's
clock by ear, and kept on disk cut to it. Notes: docs/notes/mild-lyrics/music_video.md."""

from .common import CUT_EFFECTS, LOG, log, PICK_V, PLAYERS, SHARPNESS, width_for  # noqa: F401
from .blocked import _blocked, BLOCKED, V4_ONLY  # noqa: F401
from .choosing import _read_artist_badge, OFF, picture_of  # noqa: F401
from .streams import AUDIO, Finder, set_width, stream  # noqa: F401
from .clock import (  # noqa: F401
    audio_map, clock_map, Heard, HEARD_GIVE_UP, HEARD_KEEP, heard_map, HEARD_SKIP, keep_heard,
    kept_map, video_len,
)
from .planes import _np, Planes  # noqa: F401
from .show import MusicVideo  # noqa: F401
from .segments import covered, pieces, plan_key, song_key, SPEED  # noqa: F401
from .store import can_build, probe, Store  # noqa: F401
