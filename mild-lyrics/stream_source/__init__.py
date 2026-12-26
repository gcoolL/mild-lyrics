"""Where a song's sound comes from when no player has it: found on Deezer or
YouTube Music by its names, checked to be the same recording, streamed through yt-dlp."""

from .web import (  # noqa: F401
    _get, DURATION_SLACK, DZ, in_lane, net_up, NetCheck, norm, UA, youtube_art,
)
from .deezer import (  # noqa: F401
    _dz_artist, _dz_cover, _dz_track, _id, _song_title_key, best_artist, deezer_row, dz_query,
    dz_search,
)
from .deezer_lists import (  # noqa: F401
    Deezer, dz_album, dz_artist, dz_country, dz_playlist, genre_key, genre_page, Loudness,
)
from .musicbrainz import _mb  # noqa: F401
from .artist_looks import apple_artist_look, apple_text, Faces, Links, Portraits  # noqa: F401
from .lyric_search import (  # noqa: F401
    asks_first, lyric_key, LYRIC_ROWS, LyricSearch, odd_take, one_song_title, plain_take, title_words,
)
from .namesakes import theirs_only  # noqa: F401
from .spotify_ids import _embed, spotify_id  # noqa: F401
from .cuts import versions  # noqa: F401
from .single_covers import single_art, SINGLE_V  # noqa: F401
from .youtube import CHANNEL, LABEL_CHANNELS, song_of_video, YouTube  # noqa: F401
from .ytdlp import (  # noqa: F401
    _audio, _ytdl, AUDIO_FMT, BEST_FMT, drop_credited_feat, save_stream, YouTubeBlocked,
    yt_blocked,
)
from .youtube_music import (  # noqa: F401
    _credited, _credits, _feat_credits, PICK_V, plays_of, yt_album, yt_songs,
)
from .resolver import _Passed, Resolver  # noqa: F401
