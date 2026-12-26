"""The home page's own settings: their defaults, the values each may have, and saved ones made
sound. Apart from home_page/ so that reading a setting does not load the page."""

from __future__ import annotations

from music import heard_store as HS

# The Stereo Enhancer's (fx_control).
FX_DEFAULTS = {
    "fx_on": False,             # the enhancer heard
    "fx_state": {},             # enhancer.State.to_dict() of the user's own settings ({}: flat)
    "fx_preset": "Flat",        # the preset those settings came from ("": changed since)
    "fx_rules": [],             # [{"by": "genre"|"artist", "is": str, "preset": name}]
    "fx_songs": {},             # song key -> preset name: a song's own
    "fx_video": False,          # lyric videos' sound through the enhancer
    "fx_auto": True,            # the rules and songs' own presets are followed
    "fx_system": False,         # Linux: every app through a PipeWire sink of ours (enhancer_pw)
}

# Settings this page owns: kept in gui.json beside the window's own.
DEFAULTS = {
    "home_np": "toolbar", "home_wash": True, "home_shelf_picks": True,
    "home_shelf_made": True, "home_shelf_soon": True, "home_shelf_recent": True, "home_shelf_charts": True,
    "home_shelf_then": True, "home_shelf_faded": True,
    "home_shelf_wbw": True, "home_credits": True, "home_prefer_wbw": True, "home_drop_skips": True,
    "home_motion": True,
    "home_unplayed": True, "home_look": 30, "home_mode": "history",
    "home_local_dirs": "", "home_identify": False, "home_onboarded": False, "home_key_told": False,
    "home_hidden": "", "home_recent_q": "", "home_mini_top": True,
    "home_shuffle": False, "home_repeat": "off", "home_play_in": "auto", "home_autoplay": True,
    "home_mini_adlibs": True, "home_mini_motion": "auto", "home_main": "Spotify", "home_chart": "Global",
    "home_sorts": "",                   # "local=artist;playlist=-ms": each list's header sort (Home.by_sort)
    "home_offline": "auto",             # Home.offline: auto follows the connection check
    "home_offline_words": True,         # in Offline on, lyrics are still looked up
    "home_download_told": False,        # the first download showed where it goes
    "home_download_dir": "",            # downloads.Downloads.folder; "" is ~/Music/Mild Lyrics
    "home_local_skip": "",              # folders left out of the music folders, one a line
    "home_keep": HS.DEFAULT,            # heard_store's cap: streamed songs kept once heard
    "home_ahead": 2,                    # songs coming up fetched whole ahead, into the same store (0: off)
    "home_level": False,                # LocalPlayer.level: loud songs turned down to one level
    "home_cover": "single",             # LocalPlayer.cover: a streamed song's single cover, or its album's
    "home_seek_wave": True,             # the seek bar as the song's waveform (seek_wave), for songs on disk
    "home_guests": "ask",               # listen along: off, ask or add a listener's suggested song
    "home_fade": "off", "home_gapless": False,     # LocalPlayer.fade_s / .gapless
    "home_fade_lyrics": "on overlaps",  # lyric_join: a crossfade's two songs in one lyric column
    "home_native_rate": False,          # LocalPlayer.native: each song at its own rate (pw_out)
    "home_space": "off",                # LocalPlayer.space: headphone sound (gapless_player.SPACES)
    "home_stretch": "bibby",            # LocalPlayer.set_stretch: what other speeds and keys go through
    "home_sing": False, "home_sing_vocal": 0,      # sing: the vocal turned down to this percent
    "home_overlay": False,              # overlay_page: the sung line as a local web page
    "home_overlay_look": "window", "home_overlay_lines": "line + next", "home_overlay_at": "bottom",
    "home_overlay_size": 1.0, "home_overlay_card": True,
    "home_take_level": 100, "home_take_shift": 0,  # take: the voice in the mix (%), and made later by (ms)
    "home_pitch_ease": "normal",        # pitch_score.EASE: how near the note counts as on it
    "home_strip": False, "home_strip_size": "medium", "home_strip_at": "bottom",    # desktop_strip
    "home_strip_xy": "", "home_strip_lock": False,  # where it was dragged to; clicks pass through it all
    "home_strip_back": "off", "home_strip_glow": "normal",     # desktop_strip.BACKS, .GLOWS
    "home_mini_box": "",                # "x,y,w,h": where the mini player was last moved and sized to
}
KEEP = HS.SIZES
AHEAD_MAX = 5
COVERS = ("single", "album")
FADES = ["off", "smart", "2 s", "4 s", "6 s", "8 s", "12 s"]
FADE_LYRICS = ["always", "on overlaps", "never"]
SPACES = ["off", "crossfeed", "spatial"]     # gapless_player.SPACES, not imported at start
STRETCHERS = ["bibby", "classic"]            # sound.bibby.ENGINES
PLAY_IN = ["auto", "Spotify", "Mild Lyrics"]
OFFLINE = ["auto", "on", "off"]
MINI_MOTION = ["auto", "on", "off"]         # auto: as Animated cover has it in the lyrics
MAIN_PLAYERS = ["Spotify", "Mild Lyrics", "Another player"]   # which banner the home page may show
CHARTS = ["Global", "Viral 50", "Your country"]
NP_MODES = ["toolbar", "card", "bar"]
MODES = [("history", "Your listening"), ("song", "This song"), ("fresh", "Something new")]
TOP_NAV = [("home", "Home", "home"), ("queue", "Queue", "queue"), ("charts", "Charts", "chart"),
           ("stations", "Radio", "radio")]
NET_NAV = ("charts", "stations")            # the pages that are nothing without a connection: dimmed offline
LIB_NAV = [("recent", "Recently played", "clock"), ("songs", "Songs", "music"),
           ("artists", "Artists", "user"), ("albums", "Albums", "disc"),
           ("playlists", "Playlists", "list"), ("lyrics", "Saved lyrics", "mic"),
           ("local", "On this computer", "folder"), ("stats", "Your stats", "pie"),
           ("sound", "Sound", "eq")]

# The sidebar's buttons that can be hidden (Home stays), and the playlists under them: home_side_<key>.
SIDE_KEYS = [k for k, _l, _i in TOP_NAV + LIB_NAV if k != "home"] + ["playlists_list"]

DEFAULTS.update({f"home_side_{k}": True for k in SIDE_KEYS})
DEFAULTS.update(FX_DEFAULTS)


# Settings whose value is one of a few words, and those that are a number within a range:
# anything else saved for one is its default again.
CHOICES = {
    "home_np": NP_MODES, "home_mode": tuple(k for k, _label in MODES), "home_repeat": ("off", "all", "one"),
    "home_play_in": PLAY_IN, "home_guests": ("off", "ask", "add"), "home_fade": FADES,
    "home_pitch_ease": ("easy", "normal", "strict"), "home_offline": OFFLINE, "home_cover": COVERS,
    "home_mini_motion": MINI_MOTION, "home_stretch": STRETCHERS,
    "home_keep": KEEP, "home_main": MAIN_PLAYERS, "home_chart": CHARTS,
}
RANGES = {
    "home_look": (7, 90), "home_sing_vocal": (0, 100), "home_take_level": (0, 200),
    "home_take_shift": (-300, 300), "home_overlay_size": (0.4, 3.0),
}


def _typed(v, default):
    """`v` as the type its default is; the default for what cannot be."""
    if isinstance(default, (dict, list)):       # the Stereo Enhancer's settings, rules and songs
        return type(default)(v if isinstance(v, type(default)) else default)

    if v is None:
        return default

    try:
        return type(default)(v)
    except (TypeError, ValueError):
        return default


def _within(v, low: float, high: float, default):
    """A number kept inside its range, whole when its default is; the default for what is no number."""
    try:
        n = max(low, min(high, float(v)))
    except (TypeError, ValueError):
        return default

    return int(round(n)) if isinstance(default, int) else n


def clean(values: dict) -> dict:
    """Saved settings, each the type its default is and one it may have."""
    from online import overlay_page as OP
    from popups import desktop_strip as DS

    out = {k: _within(values.get(k, d), *RANGES[k], d) if k in RANGES else _typed(values.get(k, d), d)
           for k, d in DEFAULTS.items()}

    if values.get("home_fade_lyrics") is False:     # it was a switch for a day: off stays off
        out["home_fade_lyrics"] = "never"

    choices = {**CHOICES, "home_fade_lyrics": FADE_LYRICS, "home_strip_size": DS.SIZES, "home_strip_at": DS.PLACES,
               "home_strip_back": DS.BACKS, "home_strip_glow": DS.GLOWS, "home_overlay_look": OP.LOOKS,
               "home_overlay_lines": OP.LINES, "home_overlay_at": OP.PLACES}

    for k, allowed in choices.items():
        if out[k] not in allowed:
            out[k] = DEFAULTS[k]

    if DS.parse_xy(out["home_strip_xy"]) is None:
        out["home_strip_xy"] = ""

    if not 0 <= out["home_ahead"] <= AHEAD_MAX:
        out["home_ahead"] = DEFAULTS["home_ahead"]

    return out
