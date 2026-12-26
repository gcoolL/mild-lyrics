"""The front door to every lyric provider: the names the rest of the program uses, from
sources/ (one file per provider, and what they share). `head -1 sources/*.py` lists them.
Notes: docs/notes/mild-lyrics/lyric_sources.md."""

import lyric_doc as SL  # noqa: F401  (read off here by others, as offload is)
import offload  # noqa: F401
from sources import web
from sources.amll import duet_flags  # noqa: F401
from sources.apple import apple_instead, BINI_HOSTS, from_bini, from_lrcred  # noqa: F401
from sources.apple_catalogue import (  # noqa: F401
    _album_of, _amp, APPLE_AMP, apple_art, apple_card, apple_isrcs, apple_names, _apple_search,
    apple_song, _apple_token, from_album, SOUNDTRACK, soundtrack,
)
from sources.asides import fold_cries, split_asides  # noqa: F401
from sources.asking import _asks, PROVIDER_PARTS, _under  # noqa: F401
from sources.blends import graft_syllables  # noqa: F401
from sources.contributors import (  # noqa: F401
    answers_to, credited, credits_of, maker_slot, makers_of, match_key, name_list, no_writer, people_of,
    person_list, Roster, same_person, with_ids, writers_of,
)
from sources.folders import (  # noqa: F401
    CACHE_DIR, _cache_root, cache_root, config_root, SPICY_MAX_AGE, SWEEP_EVERY,
)
from sources.genius import GENIUS_CONFIG, GENIUS_KEY, genius_token  # noqa: F401
from sources.judging import _items, _key, quality, RANK, wordless  # noqa: F401
from sources.kugou import _krc  # noqa: F401
from sources.lrc import (  # noqa: F401
    KRC_STAMP, LRC_TAG, _ne_bg, parse_lrc, QRC_STAMP, _stamped_rows, _words_between, YRC_STAMP,
)
from sources.names import (  # noqa: F401
    _featured, FEATURING, _guest_halves, _guests, instrumental_cut, _kinds, NAMES_APART, _near,
    _norm, _same_artist, _same_cut, _same_song, _who,
)
from sources.netease import netease_roman, _rkey  # noqa: F401
from sources.origin import community_sync, lrc_shaped, needs_adlibs, spicy_made  # noqa: F401
from sources.qq import _qq_doc, QQ_DOWN, _qq_hits, QQ_TRIES, _qrc_items, _qrc_parts  # noqa: F401
from sources.qrc import _qrc_here  # noqa: F401
from sources.ranking import (  # noqa: F401
    ahead_of, BASE_KEY, BASE_WORDS, bases_key, BLEND_KEY, BLEND_OF, blend_order, BLENDS,
    carried, provider_order, PROVIDER_SRC, set_bases, set_syncs, SOURCES, SRC_SYNCS,
    sync_entries, sync_off, SYNC_START_OFF, syncs_key, WAS_SRC,
)
from sources.relaying import unlump  # noqa: F401
from sources.soundcloud import SC_API, _sc_client_id, track_card  # noqa: F401
from sources.spicy import (  # noqa: F401
    from_spicy, spicy_best, _spicy_docked, spicy_held, spicy_ids, SPICY_KEY_FILE, spicy_lyrics,
    spicy_page, spicy_swap, spicy_swappable,
)
from sources.spicy_api import (  # noqa: F401
    spicy_background, spicy_fault, SPICY_ID, SPICY_LIMIT, spicy_relay_drop, SPICY_RELAY_PASS,
    spicy_relay_refusal, _spicy_relayed, spicy_warm, spicy_why, SpicyError,
)
from sources.spicy_lookup import explicit_twin, spicy_track_id  # noqa: F401
from sources.spotify import (  # noqa: F401
    forget_spotify_session, keep_spotify_session, spotify_id_keep, spotify_id_known,
    spotify_id_searched, SPOTIFY_SESSION, spotify_session_left, spotify_web_search,
)
from sources.store import (  # noqa: F401
    dropped_for, forget, forget_dropped, pick_for_song, pin_source, pinned_source, refresh,
    save_dropped, song_pick, stored, sweep,
)
from sources.tidying import close_holes, no_overlap, quiet_marks  # noqa: F401
from sources.ttml import parse_ttml, read_pushed, _unbracket, _unwrap  # noqa: F401
from sources.uncensoring import CLEAN_MARK, COMMUNITY_SYNC, uncensor  # noqa: F401
from sources.unison import UNISON_BY, UNISON_CREDIT, UNISON_SITE  # noqa: F401
from sources.walk import fallback, PROVIDERS  # noqa: F401
from sources.web import APPLE_UA, _get, _json, _plain_page, _qs  # noqa: F401

# lrc.red's API terms want a link and a contact address (BiniLyrics is it).
LRCRED_UA = "mild-lyrics/1.0 (+https://github.com/gcoolL/mild-lyrics; gcoolltm@gmail.com)"

# Set as this is imported, so before anything can be asked; web.py names no address itself.
web.HOST_UA.update({host: LRCRED_UA for host in BINI_HOSTS})
