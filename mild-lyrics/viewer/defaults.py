"""Every setting's default, and the values each may have."""

from __future__ import annotations

import lyric_sources as LS
import renderers as RD
from drawing import perf_opts as POPT
from online import discord_presence as DP, lastfm as FM
from popups import tray as TR, upnext_pop as UN
from viewer import home_settings as HOME
from .tuning import FPS_CAP_DEFAULT, UNPAUSE_DELAY

PEOPLE_KEYS = {"people_skip": "whose syncs to refuse",
               "people_pick": "whose syncs to prefer"}

SRC_LABEL = {"spicy": "Spicy Lyrics Community", "apple": "Apple Music",
             "amll": "amll-ttml-db", "unison": "Unison", "qq": "QQ Music",
             "netease": "NetEase", "kugou": "Kugou", "kuwo": "Kuwo",
             "lrcmodel": "lrc.red (model)", "lrclib": "LRCLIB", "genius": "Genius"}

# (source, reason) never toasted: too frequent to be news. The debug overlay still shows it.
TROUBLE_USUAL = {("qq", "HTTP 500")}


def unreached(bad) -> str:
    """The sources a walk could not reach, out of its (provider, reason) pairs: each
    catalogue once, in the user's order, the first two by name, with one reason."""
    labels, why = [], ""

    for provider, reason in bad or ():
        label = SRC_LABEL.get(LS.PROVIDER_SRC.get(provider, provider), provider)

        if label not in labels:
            labels.append(label)

            why = why or reason

    if not labels:
        return ""

    more = f" +{len(labels) - 2} more" if len(labels) > 2 else ""

    return f"{', '.join(labels[:2])}{more} — {why}"


# Which setting switches each source.
SRC_ATTR = {"spicy": "src_spicy", "apple": "src_apple", "amll": "src_amll",
            "unison": "src_unison", "qq": "src_qq", "netease": "src_netease",
            "kugou": "src_kugou", "kuwo": "src_kuwo", "lrcmodel": "src_lrcmodel",
            "lrclib": "src_lrclib", "genius": "src_genius"}
SRC_DEFAULT = list(LS.SOURCES)
SYNC_DEFAULT = LS.sync_entries(SRC_DEFAULT)
SYNC_SAYS = {"w": "word-by-word", "l": "line-by-line", "u": "unsynced"}

BLENDS, BLEND_OF, BLEND_KEY = LS.BLENDS, LS.BLEND_OF, LS.BLEND_KEY
WAS_SRC = LS.WAS_SRC
BLEND_LABEL = {"blend": "Apple+QQ", "kublend": "Apple+Kugou",
               "neblend": "Apple+NetEase", "triblend": "Apple+NetEase+QQ",
               "kutriblend": "Apple+NetEase+Kugou", "kwblend": "Apple+Kuwo",
               "kwtriblend": "Apple+NetEase+Kuwo"}

DEFAULTS = {
    "offset": 0.0, "font_scale": 1.0, "blur": 1.0, "glow": 1.0,
    "word_glow": 0.0, "pop_glow": 0.0, "panel": True,
    "bg": "art", "bg_dim": 0.65, "bg_motion": 1.0, "bg_fade": 0.6,
    "backdrop": "auto",
    "mesh_style": "blobs", "mesh_tint": 1.0, "mesh_spread": 1.0,
    "mesh_colours": 4,
    "kawarp_warp": 1.0, "kawarp_blur": 8, "kawarp_saturation": 1.5, "kawarp_scale": 1.0,
    "align": "left", "pop": 1.0, "line_drop": 1.0,
    "viz": 0.0, "viz_mode": "bloom", "viz_dim": 0.0,
    "edge": 1.0, "focus": 0, "line_spacing": 1.0, "sung_colour": "white",
    "renderer": "flow", "rise": 0.0, "art_side": "left",
    "interlude": 4.0, "resync": False, "pop_min": 0.45, "pop_linger": 0.0,
    "beat": 1.0,
    "merge_ms": 0.0,
    "scroll_lead": 0.35, "scroll_when": "line end",
    "focus_height": 0.40, "hide_gaps": False,
    "resume_button": False, "status_pills": True, "show_quality": True,
    "auto_time": True, "unpause_delay": UNPAUSE_DELAY,
    "any_player": False, "song_max": 15.0, "open_spotify": False, "port_hint": True,
    "yt_subs": True,
    "tray": TR.DEFAULT, "tray_told": False, "sends_told": "", "sends_agreed": "", "instances": TR.INSTANCES_DEFAULT,
    "update_check": True, "auto_update": False, "show_changelog": True,
    "last_version": "",
    "unpause_mode": "measured", "out_delay": "auto", "instant_pause": True,
    "fps_cap": FPS_CAP_DEFAULT, "fps_cap_set": False, "gpu": "auto",
    "reduce_motion": "auto", "frame_ahead": "auto", "vblank": "auto", "memory": "auto",
    "roman": "off", "genius_auto": False, "furigana": False,
    "src_spicy": True, "src_apple": True, "src_amll": True,
    "src_unison": True,
    "src_qq": True, "src_netease": True,
    "src_kugou": True, "src_kuwo": True, "src_lrcmodel": True,
    "src_lrclib": True,
    "src_genius": True,
    "spotify_lookup": False,
    "file_first": False,
    **{key: True for key in BLEND_KEY.values()},
    **{key: True for key in LS.BASE_KEY.values()},
    "fold_adlibs": True,
    "adlibs_with_line": True,
    "lone_adlibs": False, "lone_adlibs_set": False,
    "adlibs_reorder": True,
    "credits_top": False,
    "credits_pin": False,
    "credit_faces_on": True,
    "review_marks": False, "review_renderer": "keep",
    "review_on_editor": False, "review_on_ttml": False,
    "review_auto_as": "beside",
    "review_adlibs_written": False,
    "people_skip": "",
    "people_pick": "",
    "uncensor": True,
    "recognise": False,
    "fetch_ahead": 3,
    "spin": 0.0,
    "zero_g": 0.0, "clouds": 0.0, "float_up": 0.0,
    "off_by_one": 0.0, "searching": 0.0, "peppers": 0.0, "jelly": 0.0,
    "periodic": "off",
    "browse_now": True, "browse_art": True,
    "view_mode": "regular", "volume_bar": True, "settings_button": True,
    "listen_badge": True,
    "voice_volume": 1.0, "voice_name": "", "voice_denoise": True, "voice_sense": "normal",
    "middle_scroll": False, "nav_side": "right",
    "duet_colour": "white", "motion_art": False, "art_halo": False, "art_viz": "halo", "font": "",
    "font_where": "everywhere",
    "true_black": False, "vignette": True,
    "music_video": False, "mv_players": "Mild Lyrics", "viz_on_video": False, "mv_speed": 2.0,
    "mv_cuts": "flash", "mv_sharpness": "640",
    "glow_tint": "word", "power_save": "auto", "battery_fps": 60,
    "battery_below": 100, "battery_unfocused": 20, "battery_ahead": 1,
    "battery_blur": True, "battery_motion": False, "battery_viz": False,
    "battery_motion_art": False,
    "src_order": ",".join(SRC_DEFAULT),
    "sync_order": "", "sync_off": "", "sync_known": "",
    "source_list": "",          # "" until picked: extended for whoever already shaped Syncs
    "offsets_device": {},
    "preset": "default", "presets": {},
    "np_layout": "panel", "transport": "now playing", "keymap": {},
    "save_fetched_dir": "",
    "debug": "off",
    **DP.DEFAULTS,
    **HOME.DEFAULTS,
    **FM.DEFAULTS,
    **POPT.DEFAULTS,
    **UN.DEFAULTS,
}

# What a number row says at 0 instead of "0"; OFF_AT_ZERO rows say "off".
ZERO_WORD = {"fps_cap": "screen", "discord_paused_for": "never", "viz_fps": "window"}
OFF_AT_ZERO: set = {"home_ahead"}

# Seconds between looks at which output is heard: while something plays, and while nothing does.
DEVICE_POLL = 2.0
DEVICE_POLL_IDLE = 10.0
DEVICE_APP = "spotify"
OWN_PLAYER_APP = "mild lyrics"      # local_player's app name: its offsets_device keys

# How often the Discord activity is worked out; see discord_presence.GAP for
# how often it is sent.
DISCORD_MS = 500
DISCORD_NOTE_ROWS = 4               # under the preview: room for its hints

# The plugins' clock: the finest interval api.every() can ask for.
PLUGIN_MS = 100

# The accent wash over the cover goes by the cover's brightness: whole from FULL up, never
# under FLOOR of it (true black has no floor).
GLOW_FULL = 0.40
GLOW_FLOOR = 0.20
BLACK_KNEE = 0.15         # cover luma from which true black leaves the wash whole

BG_MODES = ["art", "kawarp", "mesh", "solid", "clear", "clear-framed"]
KAWARP_KEYS = ("kawarp_warp", "kawarp_blur", "kawarp_saturation", "kawarp_scale")

# The see-through walls. clear-framed is clear keeping its title bar.
CLEAR_MODES = ("clear", "clear-framed")
CLEAR_PAGE = 216          # alpha of what browse, the song page and the review lie on over it
FRAME_GRIP = 6            # px along a frameless window's edge that resize it
BACKDROPS = ["auto", "none", "mica", "acrylic", "tabbed"]
MESH_STYLES = ["blobs", "wash", "veil"]

VIZ_IN_KEY = 8            # where "a visualiser moves" sits in the scene's cache key (scene.py)
SONG_IN_KEY = (2, 3, 7)   # ...and the song's own: its colours, its cover, the part of it playing
VIZ_MODES = ["bloom", "pulse", "bars", "tide", "lines", "confetti", "prism", "halo", "ncs"]

# What the cover's square shows in place of the cover when Visualiser on
# cover is on: the halo or the NCS sphere.
ART_VIZ_MODES = ["halo", "ncs"]

# Modes that are hushed behind the lyrics being sung.
VIZ_HUSH = {"lines", "prism", "confetti", "halo"}
VIEW_MODES = ["regular", "compact"]
RENDER_MODES = RD.RENDER_MODES
UNPAUSE_MODES = ["measured", "fixed"]
ALIGNMENTS = ["left", "centre", "right"]
ART_SIDES = ["left", "right"]
ROMAN_MODES = ["off", "instead", "under"]
SUNG_MODES = ["white", "album tint"]
DUET_MODES = ["white", "album tint"]

# When the view leaves a line that is still sung as the next one begins.
SCROLL_WHEN = ["line end", "next start"]
GLOW_TINTS = ["word", "white"]
POWER_MODES = ["auto", "on", "off"]

# Windows frames on the vertical blank (win_vblank), or on the timer. A safety
# switch while the 240Hz case is unconfirmed.
VBLANK_MODES = ["auto", "off"]

# The Battery rows; machine-specific, so not shared.
BATTERY_KEYS = ("power_save", "battery_fps", "battery_below",
                "battery_unfocused", "battery_blur", "battery_motion",
                "battery_viz", "battery_motion_art", "battery_ahead")

# How often the player is read while saving power; the clock carries the
# song between readings, so this only delays noticing a seek or a skip.
POWER_SAMPLE_MS = 50
TRAY_SAMPLE_MS = 250         # hidden in the tray: track changes and seeks, no frames
NP_LAYOUTS = ["panel", "card", "bar", "backdrop"]

# Settings ▸ Playback controls: where the lyrics page's shuffle, previous,
# play, next, repeat, like, up next and volume buttons go. "now playing" puts
# them in the panel, the card or the bar (the header and the backdrop have no
# room, and get the bottom pill on hover instead); the others are a pill at
# the bottom, shown while the pointer moves or all the time.
TRANSPORT_PLACES = ["now playing", "bottom on hover", "bottom", "off"]

# Settings ▸ Sources: one list of sources, or the Syncs list under it as well,
# each source's word and line sync placed and switched on its own.
SOURCE_LISTS = ["simple", "extended"]
INTERFACES = ["new", "classic"]

# How the review opens by itself, where it is set to: beside the lyrics, as
# marks in the column, or the whole page.
REVIEW_AUTO = ["beside", "marks", "page"]
FONT_WHERE = ["lyrics", "everywhere"]
