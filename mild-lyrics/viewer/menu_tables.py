"""The settings as the menu and the drawer show them: rows, pages, presets, help."""

from __future__ import annotations

import sys

import local_player as LP
import lyric_sources as LS
import music_video as MV
import plugins as PL
import renderers as RD
from drawing import gpu_canvas as GC, kawarp as KW, perf_opts as POPT, reduce_motion as CALM
from online import discord_presence as DP, lastfm as FM, listen_along as LN, overlay_page as OP
from popups import debug_hud as DH, desktop_strip as DS, tray as TR, upnext_pop as UN
from sound import out_delay as OD, pitch_score as PSC
from system import keymap as KM, memory_mode as MM, power as PW, sleep_timer as ST
from viewer import home_settings as HOME
from words import periodic as PT
from .config import app_dir
from .defaults import (
    ALIGNMENTS, ART_SIDES, ART_VIZ_MODES, BACKDROPS, BATTERY_KEYS, BG_MODES, BLENDS,
    CLEAR_MODES, DEFAULTS, DUET_MODES, FONT_WHERE, GLOW_TINTS, INTERFACES, KAWARP_KEYS,
    MESH_STYLES, NP_LAYOUTS, POWER_MODES, RENDER_MODES, REVIEW_AUTO, ROMAN_MODES, SCROLL_WHEN,
    SOURCE_LISTS, SRC_DEFAULT, SUNG_MODES, SYNC_DEFAULT, TRANSPORT_PLACES, UNPAUSE_MODES,
    VBLANK_MODES, VIEW_MODES, VIZ_MODES,
)

MENU_SECTIONS = [
    ("Text", [
        ("Interface",         "interface",    "choice", INTERFACES),
        ("Preset",            "preset",       "preset", None),
        ("Renderer",          "renderer",     "choice", RENDER_MODES),
        ("Alignment",         "align",        "choice", ALIGNMENTS),
        ("Text size",         "font_scale",   "num",    (0.6, 1.9, 0.05, "{:.2f}")),
        ("Line spacing",      "line_spacing", "num",    (0.6, 2.5, 0.1,  "{:.1f}")),
        ("Nearby lines shown", "focus",        "num",    (0, 8, 1,        "{:.0f}")),
        ("Sung colour",       "sung_mode",    "choice", SUNG_MODES),
        ("Duet colour",       "duet_colour",   "choice", DUET_MODES),
        ("Detect ad-libs",    "fold_adlibs",  "bool",   None),
        ("Ad-libs only with their line", "adlibs_with_line", "bool", None),
        ("Lone ad-libs as lines", "lone_adlibs", "bool", None),
        ("Early ad-libs above their line", "adlibs_reorder", "bool", None),
        ("Credits on top",    "credits_top",  "bool",   None),
        ("Pin credits",       "credits_pin",  "bool",   None),
        ("Sync makers' profile pictures", "credit_faces_on", "bool", None),
        ("Review marks",      "review_marks", "bool",   None),
        ("Review renderer",   "review_renderer", "choice", ["keep"] + RENDER_MODES),
        ("Review when the TTML Editor opens", "review_on_editor", "bool", None),
        ("Review when a TTML is loaded", "review_on_ttml", "bool", None),
        ("Review opens as",   "review_auto_as", "choice", REVIEW_AUTO),
        ("Ad-libs as written while reviewing", "review_adlibs_written", "bool", None),
        ("Font",              "font_name",    "text",   None),
        ("Font applies to",   "font_where",   "choice", FONT_WHERE),
    ]),
    ("Motion", [
        ("Reduce motion",     "reduce_motion", "choice", CALM.MODES),
        ("Word pop",          "pop",          "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Word rise",         "rise",         "num",    (0.0, 4.0, 0.25, "{:.2f}")),
        ("Line drop",         "line_drop",    "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Pop words held over", "pop_min",      "num",    (0.0, 2.0, 0.05, "{:.2f}s")),
        ("Pop length",        "pop_linger",   "num",    (0.0, 1.0, 0.1,  "{:.0%}")),
        ("Fill softness",     "edge",         "num",    (0.0, 4.0, 0.25, "{:.2f}")),
        ("Glow",              "glow_scale",   "num",    (0.0, 2.0, 0.1,  "{:.1f}")),
        ("Glow every word",   "word_glow",    "num",    (0.0, 2.0, 0.1,  "{:.1f}")),
        ("Glow long words",   "pop_glow",     "num",    (0.0, 2.0, 0.1,  "{:.1f}")),
        ("Glow colour",       "glow_tint",    "choice", GLOW_TINTS),
        ("Depth blur",        "blur_scale",   "num",    (0.0, 2.0, 0.1,  "{:.1f}")),
        ("Beat response",     "beat_scale",   "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Scroll ahead",      "scroll_lead",  "num",    (0.0, 1.5, 0.05, "{:.2f}s")),
        ("Overlapping lines scroll at", "scroll_when", "choice", SCROLL_WHEN),
        ("Current line position", "focus_rise",   "num",    (0.25, 0.85, 0.01, "{:.2f}")),
        ("Hide idle gaps",    "hide_gaps",    "bool",   None),
        ("Resume button",     "resume_button", "bool",  None),
        ("Frame rate cap",    "fps_cap",      "num",    (0, 240, 5, "{:.0f} fps")),
        ("Visualiser frame rate", "viz_fps",  "num",    (0, POPT.VIZ_FPS_MAX, 5, "{:.0f} fps")),
        ("GPU drawing",       "gpu",          "choice", GC.MODES),
        ("GPU anti-aliasing", "gpu_msaa",     "choice", POPT.MSAA),
        ("GPU presenting",    "gpu_present",  "choice", POPT.PRESENT),
        ("Draw ahead",        "frame_ahead",  "choice", GC.MODES),
        ("Frame timing",      "vblank",       "choice", VBLANK_MODES),
        ("Power saving",      "power_save",   "choice", POWER_MODES),
        ("Battery frame cap", "battery_fps",  "num",    (15, 240, 5, "{:.0f} fps")),
        ("Save power below",  "battery_below", "num",   (10, 100, 5, "{:.0f}%")),
        ("Unfocused frame cap", "battery_unfocused", "num", (5, 240, 5, "{:.0f} fps")),
        ("Keep depth blur",   "battery_blur", "bool",   None),
        ("Keep background motion", "battery_motion", "bool", None),
        ("Keep visualiser",   "battery_viz",  "bool",   None),
        ("Keep animated cover", "battery_motion_art", "bool", None),
        ("Fetch ahead while saving", "battery_ahead", "num", (0, 7, 1, "{:.0f}")),
    ]),
    ("Background", [
        ("Background",        "bg_mode",      "choice", BG_MODES),
        ("Transparency effect", "backdrop",     "choice", BACKDROPS),
        ("Mesh style",        "mesh_style",   "choice", MESH_STYLES),
        ("Mesh strength",     "mesh_tint",    "num",    (0.0, 2.5, 0.1,  "{:.1f}")),
        ("Mesh spread",       "mesh_spread",  "num",    (0.3, 2.5, 0.1,  "{:.1f}")),
        ("Mesh colours",      "mesh_colours",  "num",    (1, 4, 1,        "{:.0f}")),
        ("Kawarp warp",       "kawarp_warp",   "num",    (*KW.RANGES["warp"], 0.05, "{:.2f}")),
        ("Kawarp blur",       "kawarp_blur",   "num",    (*KW.RANGES["passes"], 1, "{:.0f} passes")),
        ("Kawarp saturation", "kawarp_saturation", "num", (*KW.RANGES["saturation"], 0.1, "{:.1f}")),
        ("Kawarp zoom",       "kawarp_scale",  "num",    (*KW.RANGES["scale"], 0.1, "{:.1f}x")),
        ("Visualiser",        "viz",          "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Visualiser mode",   "viz_mode",     "choice", VIZ_MODES),
        ("Visualiser dim",    "viz_dim",      "num",    (0.0, 1.0, 0.05, "{:.2f}")),
        ("Background dim",    "bg_dim",       "num",    (0.0, 1.0, 0.05, "{:.2f}")),
        ("True black",        "true_black",   "bool",   None),
        ("Vignette",          "vignette",     "bool",   None),
        ("Music video",       "music_video",  "bool",   None),
        ("Video players",     "mv_players",   "choice", MV.PLAYERS),
        ("Visualiser over video", "viz_on_video", "bool", None),
        ("Video download speed", "mv_speed",  "num",    (0.5, 20.0, 0.5, "{:.1f} MB/s")),
        ("Video cuts",        "mv_cuts",      "choice", MV.CUT_EFFECTS),
        ("Video sharpness",   "mv_sharpness", "choice", MV.SHARPNESS),
        ("Background motion", "bg_motion",    "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Background fade",   "bg_fade",      "num",    (0.0, 2.0, 0.1,  "{:.1f}s")),
        ("View mode",         "view_mode",    "choice", VIEW_MODES),
        ("Now playing",       "np_layout",    "choice", NP_LAYOUTS),
        ("Album art panel",   "show_panel",   "bool",   None),
        ("Album art side",    "art_side",     "choice", ART_SIDES),
        ("Playback controls", "transport",    "choice", TRANSPORT_PLACES),
        ("Volume slider",     "show_volume",  "bool",   None),
        ("Settings button",   "show_gear",    "bool",   None),
        ("Status notifications", "status_pills", "bool", None),
        ("Sound quality",     "show_quality", "bool",   None),
        ("Middle click scroll", "middle_scroll", "bool", None),
        ("Settings menu side", "nav_side",     "choice", ART_SIDES),
        ("Animated cover",    "motion_art",   "bool",   None),
        ("Visualiser on cover", "art_halo",     "bool",   None),
        ("Cover visualiser",  "art_viz",      "choice", ART_VIZ_MODES),
    ]),
    ("Romanisation", [
        ("Romanisation",      "roman",        "choice", ROMAN_MODES),
        ("Readings above",    "furigana",     "bool",   None),
        ("Use Genius",        "genius_auto",  "bool",   None),
        ("Genius access token", "genius_token", "secret", None),
    ]),
    ("Timing", [
        ("Interlude gap",     "interlude",    "num",    (0.0, 12.0, 0.5, "{:.1f}s")),
        ("Join evenly timed syllables", "merge_ms",     "num",    (0.0, 120.0, 5.0, "{:.0f} ms")),
        ("Timing offset",     "offset",       "num",    (-2.0, 2.0, 0.05, "{:+.2f}s")),
        ("Auto timing",       "auto_time",    "bool",   None),
        ("Unpause delay",     "unpause_delay", "num",   (-1.0, 1.0, 0.01, "{:+.2f}s")),
        ("Unpause hold",      "unpause_mode", "choice", UNPAUSE_MODES),
        ("Output delay",      "out_delay",    "choice", OD.MODES),
        ("Auto resync",       "resync",       "bool",   None),
        ("Instant pause",     "instant_pause", "bool",  None),
    ]),
    ("Sources", [
        ("Source list",       "source_list",  "choice", SOURCE_LISTS),
    ] + [
        ("", f"src_slot{i}", "bool", None) for i in range(len(SRC_DEFAULT))
    ] + [
        ("", f"sync_slot{i}", "bool", None) for i in range(len(SYNC_DEFAULT))
    ] + [
        ("Always use a file's own lyrics", "file_first", "bool", None),
        ("Spotify lookup",    "spotify_lookup", "bool", None),
        ("Fetch ahead",       "fetch_ahead",  "num",    (0, 7, 1, "{:.0f} tracks")),
        ("Uncensor words",    "uncensor",     "bool",   None),
        ("Recognise by sound", "recognise",   "bool",   None),
        ("Block syncs by",    "people_skip",  "text",   None),
        ("Prefer syncs by",   "people_pick",  "text",   None),
    ]),
    ("Blends", [
        ("", f"blend_slot{i}", "bool", None) for i in range(len(BLENDS))
    ] + [
        ("Lines from Apple",      "blend_base_apple",  "bool", None),
        ("Lines from LRCLIB",     "blend_base_lrclib", "bool", None),
        ("Lines from Genius",     "blend_base_genius", "bool", None),
    ]),
    ("Player", [
        ("Open Spotify",      "open_spotify", "bool",   None),
        ("Hide to tray on",   "tray",         "choice", TR.MODES),
        ("Windows at once",   "instances",    "choice", TR.INSTANCES),
        ("Any media player",  "any_player",   "bool",   None),
        ("Longest song",      "song_max",     "num",    (2.0, 60.0, 1.0, "{:.0f} min")),
        ("YouTube subtitles", "yt_subs",      "bool",   None),
    ]),
    ("Discord", [
        ("Discord status",    "discord",        "bool",    None),
        ("Preview",           "discord_preview", "preview", None),
        ("Shows as",          "discord_kind",   "choice",  DP.KINDS),
        ("Top line",          "discord_top",    "text",    None),
        ("Second line",       "discord_mid",    "text",    None),
        ("Third line",        "discord_low",    "text",    None),
        ("Between lines",     "discord_gap",    "text",    None),
        ("Member list says",  "discord_list",   "choice",  DP.LIST_SAYS),
        ("Album cover",       "discord_cover",  "bool",    None),
        ("Animated cover",    "discord_motion", "bool",    None),
        ("Time bar",          "discord_time",   "bool",    None),
        ("Only Mild Lyrics & Spotify", "discord_only", "bool", None),
        ("When paused",       "discord_paused", "choice",  DP.PAUSED),
        ("Hide after",        "discord_paused_for", "num",
         (0.0, DP.PAUSED_FOR_MAX, 1.0, "{:.0f} min")),
        ("Spotify button",    "discord_button", "bool",    None),
        ("Mild Lyrics button", "discord_ad",    "bool",    None),
        ("Listen along button", "discord_listen", "bool",  None),
        ("Application ID",    "discord_app",    "text",    None),
    ]),
    ("Home", [
        ("Now playing",       "home_np",       "choice", HOME.NP_MODES),
        ("Cover art",         "home_cover",    "choice", HOME.COVERS),
        ("Main player",       "home_main",     "choice", HOME.MAIN_PLAYERS),
        ("Play songs in",     "home_play_in",  "choice", HOME.PLAY_IN),
        ("Autoplay",          "home_autoplay", "bool",   None),
        ("Fetch songs ahead", "home_ahead",    "num",    (0, HOME.AHEAD_MAX, 1, "{:.0f}")),
        ("Offline",           "home_offline",  "choice", HOME.OFFLINE),
        ("Lyrics while offline", "home_offline_words", "bool", None),
        ("Keep heard songs",  "home_keep",     "choice", HOME.KEEP),
        ("Even out volume",   "home_level",    "bool",   None),
        ("Sleep timer",       "sleep_timer",   "choice", ST.CHOICES),
        ("Playback speed",    "play_speed",    "num",    (LP.RATE_MIN, LP.RATE_MAX, 0.05, "{:.2f}x")),
        ("Song key",          "play_key",      "num",    (-LP.KEY_MOST, LP.KEY_MOST, 1, "{:+.0f}")),
        ("Speed and key engine", "home_stretch", "choice", HOME.STRETCHERS),
        ("Crossfade",         "home_fade",     "choice", HOME.FADES),
        ("Crossfade lyrics",  "home_fade_lyrics", "choice", HOME.FADE_LYRICS),
        ("Gapless",           "home_gapless",  "bool",   None),
        ("Exclusive mode",    "home_native_rate", "bool", None),
        ("Headphone sound",   "home_space",    "choice", HOME.SPACES),
        ("Stereo Enhancer",    "fx_open",       "action", None),
        ("Sing",              "home_sing",     "bool",   None),
        ("Sing: vocal level", "home_sing_vocal", "num",  (0, 100, 5, "{:.0f}%")),
        ("Your take: voice level", "home_take_level", "num", (0, 200, 10, "{:.0f}%")),
        ("Your take: voice timing", "home_take_shift", "num", (-300, 300, 10, "{:+.0f} ms")),
        ("Your last take",    "home_take_mix", "action", None),
        ("Pitch scoring tolerance", "home_pitch_ease", "choice", list(PSC.EASE)),
        ("Waveform seek bar", "home_seek_wave", "bool",  None),
        ("Desktop lyrics",    "home_strip",    "bool",   None),
        ("Desktop lyrics size", "home_strip_size", "choice", list(DS.SIZES)),
        ("Desktop lyrics at", "home_strip_at", "choice", DS.PLACES),
        ("Desktop lyrics: click through", "home_strip_lock", "bool", None),
        ("Desktop lyrics background", "home_strip_back", "choice", list(DS.BACKS)),
        ("Desktop lyrics glow", "home_strip_glow", "choice", list(DS.GLOWS)),
        ("Album colours behind the page", "home_wash", "bool", None),
        ("Open the home page", "home_key",     "action", None),
        ("Top picks",         "home_shelf_picks", "bool", None),
        ("Made from your listening", "home_shelf_made", "bool", None),
        ("Coming soon",       "home_shelf_soon", "bool", None),
        ("On this day",       "home_shelf_then", "bool", None),
        ("Rediscover",        "home_shelf_faded", "bool", None),
        ("Recently played",   "home_shelf_recent", "bool", None),
        ("Top songs",         "home_shelf_charts", "bool", None),
        ("Top songs chart",   "home_chart",    "choice", HOME.CHARTS),
        ("Song credits",      "home_credits",  "bool",   None),
        ("Animated album covers", "home_motion", "bool",  None),
        *((f"Sidebar: {label}", f"home_side_{key}", "bool", None) for key, label, _i in HOME.TOP_NAV + HOME.LIB_NAV
          if key != "home"),
        ("Sidebar: list of your playlists", "home_side_playlists_list", "bool", None),
        ("Word-by-word in your library", "home_shelf_wbw", "bool", None),
        ("Prefer word-by-word lyrics", "home_prefer_wbw", "bool", None),
        ("Leave out songs I skip", "home_drop_skips", "bool", None),
        ("Include songs I have never played", "home_unplayed", "bool", None),
        ("Look back",         "home_look",     "num",    (7, 90, 1, "{:.0f} days")),
        ("Start suggestions over", "home_clear_hidden", "action", None),
        ("Music folders",     "home_pick_folder", "action", None),
        ("Remove music folders", "home_drop_folder", "action", None),
        ("Tidy local music",  "home_tidy",     "action", None),
        ("Play on",           "home_cast",     "action", None),
        ("Phone remote",      "home_remote",   "action", None),
        ("Mild Connect",      "home_connect",  "action", None),
        ("Stream overlay",    "home_overlay",  "bool",   None),
        ("Overlay link",      "home_overlay_link", "action", None),
        ("Overlay look",      "home_overlay_look", "choice", OP.LOOKS),
        ("Overlay lines",     "home_overlay_lines", "choice", OP.LINES),
        ("Overlay place",     "home_overlay_at", "choice", OP.PLACES),
        ("Overlay text size", "home_overlay_size", "num", (0.4, 3.0, 0.1, "{:.1f}x")),
        ("Overlay song card", "home_overlay_card", "bool", None),
        ("Import a playlist", "home_import",   "action", None),
        ("Back up",           "home_backup",   "action", None),
        ("Restore a backup",  "home_restore",  "action", None),
        ("Identify songs",    "home_identify", "bool",   None),
        ("Mini player on top", "home_mini_top", "bool",  None),
        ("Ad-libs in the mini player", "home_mini_adlibs", "bool", None),
        ("Mini player animated cover", "home_mini_motion", "choice", HOME.MINI_MOTION),
        ("Forget listening history", "home_forget", "action", None),
        ("Setup again",       "home_setup",    "action", None),
        ("Now playing card",  "show_now_card", "bool",   None),
        ("Album art",         "browse_art",    "bool",   None),
        ("Fill song names",   "start_backfill", "action", None),
    ]),
    ("Updates", [
        ("Check for updates", "update_check", "bool",   None),
        ("Update by itself",  "auto_update",  "bool",   None),
        ("Changes after update", "show_changelog", "bool", None),
        ("Update now",        "update_now",   "action", None),
        ("Missing features",  "features_check", "action", None),
        ("Mild Lyrics' server", "our_server", "bool",   None),
        ("Privacy",           "privacy_open", "action", None),
    ]),
    ("Troll", [
        ("Word spin",         "spin",         "num",    (0.0, 4.0, 0.25, "{:.2f}")),
        ("No gravity",        "zero_g",       "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Clouds",            "clouds",       "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Float away",        "float_up",     "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Off by one",        "off_by_one",   "num",    (0.0, 1.0, 0.05, "{:.0%}")),
        ("Lost scrolling",    "searching",    "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Peppers",           "peppers",      "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Jelly lines",       "jelly",        "num",    (0.0, 3.0, 0.25, "{:.2f}")),
        ("Periodic table",    "periodic",     "choice", PT.MODES),
    ]),
]

_PRESET_KEYS = {
    "align": "align", "font_scale": "font_scale",
    "line_spacing": "line_spacing", "focus": "focus",
    "duet_colour": "duet_colour", "fold_adlibs": "fold_adlibs",
    "adlibs_with_line": "adlibs_with_line", "lone_adlibs": "lone_adlibs",
    "credits_top": "credits_top", "credits_pin": "credits_pin", "font_name": "font",
    "pop": "pop", "rise": "rise", "line_drop": "line_drop",
    "pop_min": "pop_min", "pop_linger": "pop_linger", "edge": "edge",
    "glow_scale": "glow",
    "word_glow": "word_glow", "pop_glow": "pop_glow", "glow_tint": "glow_tint",
    "blur_scale": "blur", "beat_scale": "beat",
    "scroll_lead": "scroll_lead", "focus_height": "focus_height",
    "hide_gaps": "hide_gaps",
    "bg_mode": "bg", "mesh_style": "mesh_style", "mesh_tint": "mesh_tint",
    "mesh_spread": "mesh_spread", "mesh_colours": "mesh_colours",
    "kawarp_warp": "kawarp_warp", "kawarp_blur": "kawarp_blur",
    "kawarp_saturation": "kawarp_saturation", "kawarp_scale": "kawarp_scale",
    "viz": "viz", "viz_mode": "viz_mode", "viz_dim": "viz_dim", "bg_dim": "bg_dim",
    "bg_motion": "bg_motion", "bg_fade": "bg_fade",
    "motion_art": "motion_art", "interlude": "interlude",
    "spin": "spin", "zero_g": "zero_g", "clouds": "clouds",
    "float_up": "float_up", "off_by_one": "off_by_one",
    "searching": "searching", "peppers": "peppers", "jelly": "jelly",
    "periodic": "periodic",
}
_MILD_PRESET = {k: DEFAULTS[d] for k, d in _PRESET_KEYS.items()}
_MILD_PRESET["sung_mode"] = SUNG_MODES[0]
PRESETS = {
    "default": _MILD_PRESET,
    "amll": {
        **_MILD_PRESET,
        "align": "left", "focus": 0, "sung_mode": SUNG_MODES[0],
        "duet_colour": "white",
        "pop": 1.0, "rise": 1.0, "line_drop": 0.0, "pop_min": 0.0,
        "pop_linger": 1.0,
        "edge": 1.0, "glow_scale": 1.0, "word_glow": 0.0, "blur_scale": 1.0,
        "beat_scale": 0.0, "scroll_lead": 0.0,
        "bg_mode": "mesh", "mesh_style": "blobs", "viz": 0.0,
    },
    "Spicy Lyrics": {
        **_MILD_PRESET,
        "align": "left",
        "font_scale": 1.0, "line_spacing": 1.0, "focus": 0,
        "sung_mode": SUNG_MODES[0], "duet_colour": "white", "font_name": "",
        "pop": 1.0, "rise": 1.0, "line_drop": 0.0, "pop_min": 0.0,
        "edge": 1.0, "glow_scale": 1.0, "word_glow": 0.0, "pop_glow": 0.0,
        "glow_tint": "white", "blur_scale": 1.0, "pop_linger": 0.0,
        "beat_scale": 0.0, "scroll_lead": 0.0, "focus_height": 0.46,
        "bg_mode": "mesh", "mesh_style": "blobs", "viz": 0.0,
        "interlude": 3.0, "hide_gaps": True,
    },
    "Braccato": {
        **_MILD_PRESET,
        "align": "left",
        "font_scale": 1.0, "line_spacing": 1.0, "focus": 0,
        "sung_mode": SUNG_MODES[0], "duet_colour": "white", "font_name": "",
        "pop": 1.0, "rise": 1.0, "edge": 1.0, "glow_scale": 1.0,
        "glow_tint": "white", "focus_height": 0.37,
        # Better Lyrics' own scroll lead, and no depth blur: these reach it now.
        "scroll_lead": 0.5, "blur_scale": 0.0,
        "bg_mode": "kawarp",
    },
}

MENU_SECTIONS.append(("Share", [
    ("Save as preset",      "preset_save", "action", None),
    ("Remove preset",       "preset_remove", "action", None),
    ("Copy settings",       "share_copy",  "action", None),
    ("Paste settings",      "share_paste", "action", None),
]))
MENU_SECTIONS.append(("Listen along", LN.MENU_ROWS))
MENU_SECTIONS.append(("Last.fm", FM.MENU_ROWS))
MENU_SECTIONS.append(("Up next", UN.MENU_ROWS))

SHARE_SECTIONS = ("Text", "Motion", "Background", "Romanisation", "Timing",
                  "Troll")
SHARE_SKIP = {"genius_token", "offset", "unpause_delay", "interface", "our_server",
              "fps_cap", "reduce_motion", "gpu", "frame_ahead", "vblank", "memory", "out_delay",
              "viz_fps", "gpu_msaa", "gpu_present",
              *BATTERY_KEYS}

# The drawer's order, with headings, for the sections a page takes whole
# (("rest", section) in DRAWER_PAGES); a row the menu has and this list does
# not is added at the end.
DRAWER_ORDER = {
    "Discord": ["discord", "discord_preview",
                ("h", "Lines"), "discord_top", "discord_mid", "discord_low",
                "discord_gap",
                ("h", "Card"), "discord_only", "discord_kind", "discord_list",
                "discord_cover",
                "discord_motion",
                "discord_time", "discord_paused", "discord_paused_for",
                ("h", "Buttons"), "discord_listen", "discord_button",
                "discord_ad",
                ("h", "Application"), "discord_app"],
    "Sources": ["source_list",
                ("h", "Sources, in order"), *(f"src_slot{i}" for i in range(len(SRC_DEFAULT))),
                ("h", "Syncs, in order"), *(f"sync_slot{i}" for i in range(len(SYNC_DEFAULT))),
                ("h", "Lookups"), "file_first", "spotify_lookup", "fetch_ahead", "uncensor",
                "recognise",
                ("h", "People"), "people_skip", "people_pick"],
}

# Rows that only mean something for what else is picked, and are left out
# of the drawer otherwise. The classic menu shows every row, always.
DRAWER_WHEN = {
    "home_chart": lambda w: w.home_shelf_charts,
    "backdrop": lambda w: w.bg_mode in CLEAR_MODES,
    "true_black": lambda w: w.bg_mode not in CLEAR_MODES,
    "vignette": lambda w: w.bg_mode not in CLEAR_MODES,
    "music_video": lambda w: w.bg_mode not in CLEAR_MODES,
    "viz_on_video": lambda w: w.music_video and w.bg_mode not in CLEAR_MODES,
    "art_viz": lambda w: w.art_halo,
    "mv_players": lambda w: w.music_video and w.bg_mode not in CLEAR_MODES,
    "mv_speed": lambda w: w.music_video and w.bg_mode not in CLEAR_MODES,
    "mv_cuts": lambda w: w.music_video and w.bg_mode not in CLEAR_MODES,
    "mv_sharpness": lambda w: w.music_video and w.bg_mode not in CLEAR_MODES,
    "mesh_style": lambda w: w.bg_mode == "mesh",
    "mesh_tint": lambda w: w.bg_mode == "mesh",
    "mesh_spread": lambda w: w.bg_mode == "mesh",
    "mesh_colours": lambda w: w.bg_mode == "mesh",
    **{k: (lambda w: w.bg_mode == "kawarp") for k in KAWARP_KEYS},
    "bg_motion": lambda w: w.bg_mode != "solid",
    "viz": lambda w: bool(w.viz),
    "viz_dim": lambda w: bool(w.viz),
    "art_side": lambda w: w.np_layout in ("panel", "card"),
    "view_mode": lambda w: w.np_layout == "panel",
    "show_panel": lambda w: w.np_layout == "panel",
    # Spotify over the session bus: nowhere else does it play on after a pause and say when it stops.
    "instant_pause": lambda w: sys.platform.startswith("linux"),
    # Laptops only: a machine with no battery has nothing to save.
    "power_save": lambda w: PW.has_battery(),
    **{k: (lambda w: PW.has_battery() and w.power_save != "off")
       for k in BATTERY_KEYS if k != "power_save"},
    "battery_below": lambda w: PW.has_battery() and w.power_save == "auto",
    "discord_paused_for": lambda w: w.discord_paused == "show",
    # the classic browse's card; the new home has its own Now playing choice
    "show_now_card": lambda w: False,
    **{f"sync_slot{i}": (lambda w, i=i: w.source_list == "extended"
                         and w.sync_slot(f"sync_slot{i}") is not None)
       for i in range(len(SYNC_DEFAULT))},
    # extended replaces Sources with Syncs; a source with no Syncs entry keeps its row
    **{f"src_slot{i}": (lambda w, i=i: w.source_list == "simple"
                        or not LS.SRC_SYNCS.get(w.src_slot(f"src_slot{i}") or ""))
       for i in range(len(SRC_DEFAULT))},
}

# What a DRAWER_WHEN row waits for. A search still finds these rows, marked
# hidden with this note; rows with no note here stay out of it.
_NOT_CLEAR = "shows with an Art, Kawarp, Mesh or Solid background"
_MV_ON = "shows with Music video on and an Art, Kawarp, Mesh or Solid background"
_SAVING = "shows when Power saving is not Off"
DRAWER_WHY = {
    "home_chart": "shows with the Top songs shelf on",
    "backdrop": "shows with a Clear or Framed background",
    "true_black": _NOT_CLEAR, "vignette": _NOT_CLEAR, "music_video": _NOT_CLEAR,
    **{k: _MV_ON for k in ("viz_on_video", "mv_players", "mv_speed", "mv_cuts", "mv_sharpness")},
    **{k: "shows with a Mesh background"
       for k in ("mesh_style", "mesh_tint", "mesh_spread", "mesh_colours")},
    **{k: "shows with a Kawarp background" for k in KAWARP_KEYS},
    "bg_motion": "shows with any background but Solid",
    "viz": "shows with the visualiser on", "viz_dim": "shows with the visualiser on",
    "art_viz": "shows with Visualiser on cover on",
    "art_side": "shows with the Panel or Card Now playing",
    "view_mode": "shows with the Panel Now playing",
    "show_panel": "shows with the Panel Now playing",
    "discord_paused_for": "shows when When paused is Show",
    **{k: _SAVING for k in BATTERY_KEYS if k not in ("power_save", "battery_below")},
    "battery_below": "shows when Power saving is Auto",
}

# The drawer's tabs, as the buttons across its top say them.
DRAWER_TABS = {"Settings": "settings", "Keys": "keys", "This song": "song",
               "Plugins": "plugins"}

# Rows the drawer names shorter than the menu does, under their heading.
DRAWER_LABEL = {"viz_mode": "Style", "viz": "Strength", "viz_dim": "Dim"}

# Words a row is also found by in the drawer's search, beyond its label, key,
# section and choices: what someone looking for it might type instead. GPU
# drawing is the switch between the GPU and the CPU, so "cpu" finds it.
SEARCH_ALSO = {"gpu": "cpu graphics opengl hardware acceleration",
               "upnext": "up next coming next queue pop up popup card notify song after",
               "out_delay": "latency audio output pipewire late early",
               "instant_pause": "spotify slow delay stop volume mute",
               "source_list": "syncs simple extended advanced",
               "file_first": "local files ttml lrc tags embedded beside downloaded prefer source songs on this computer",
               "reduce_motion": "calm less animation still accessibility bounce springs dizzy sickness",
               "frame_ahead": "gpu cpu",
               "gpu_present": "flip dxgi direct3d present wayland swap compose classic",
               "vblank": "vsync vertical blank stutter pacing timer windows",
               "memory": "ram low more cache animated cover",
               "mv_sharpness": "music video resolution quality 1080p 720p hd sharp blurry soft",
               "vignette": "dark darken edges corners top bottom shadow gradient fade",
               "discord": "rich presence status activity profile",
               "show_quality": "audio format bitrate kbps lossless flac codec now playing progress bar",
               "listen_share": "listen along together party friends invite",
               "listen_join": "listen along together party friends invite",
               "listen_badge": "listen along listening badge dot green count",
               "lastfm_account": "lastfm last fm scrobble scrobbling sign in account",
               "lastfm_scrobble": "lastfm last fm scrobbling now playing",
               "lastfm_spotify": "lastfm last fm scrobble double twice",
               "lastfm_names": "lastfm last fm scrobble artist title name page feat translated correct",
               "home_cover": "cover art artwork album single picture image",
               "home_offline": "offline online mode no internet connection airplane local files saved downloaded",
               "home_offline_words": "offline online mode no internet connection airplane lyric requests",
               "home_ahead": "prefetch preload pre-fetch buffer next song download cache plugin",
               "pick_download_dir": "download folder location path save songs music offline",
               "pick_fetched_dir": "folder location path lyrics",
               "home_level": "normalise normalize volume loudness loud quiet level replaygain",
               "home_strip": "desktop lyrics strip bar overlay floating over other windows drag move",
               "home_strip_lock": "desktop lyrics click through lock pass clicks",
               "home_strip_back": "desktop lyrics background backdrop plate dark behind light readable contrast",
               "home_strip_glow": "desktop lyrics glow halo shine bloom soft",
               "home_cast": "cast chromecast dlna sonos speaker tv airplay play on device",
               "recognise": "recognise recognize by sound shazam identify name what song is this radio stream browser tab",
               "home_overlay": "stream overlay obs browser source streaming twitch lyrics web page local",
               "home_overlay_link": "stream overlay obs browser source link url copy",
               "home_tidy": "tidy clean duplicates twice same song moved missing files relink playlist local",
               "home_take_level": "record recording take sing karaoke microphone voice level volume mix",
               "home_take_shift": "record recording take sing karaoke microphone voice late early timing delay",
               "home_take_mix": "record recording take sing karaoke mix again save",
               "home_pitch_ease": "pitch scoring sing karaoke tolerance easy strict notes mic microphone",
               "home_overlay_look": "stream overlay obs look window font colour style match",
               "home_overlay_lines": "stream overlay obs lines next previous column",
               "home_overlay_at": "stream overlay obs place position top bottom middle",
               "home_overlay_size": "stream overlay obs text size font scale",
               "home_overlay_card": "stream overlay obs song title artist card now playing",
               "home_remote": "phone remote control qr code mobile play pause skip from the sofa",
               "home_connect": "connect devices pair phone computer qr code key play on another device switch move playback spotify connect",
               "home_import": "import playlist m3u csv exportify tunemymusic spotify transfer move",
               "home_backup": "backup back up export save library history settings",
               "home_restore": "restore backup import library history settings",
               "home_seek_wave": "waveform seek bar progress scrub soundcloud",
               "home_fade": "crossfade cross fade blend songs automix transition",
               "home_fade_lyrics": "crossfade lyrics next song join carry on scroll continue transition overlap",
               "home_gapless": "gapless gap albums live transition",
               "home_native_rate": "exclusive mode sample rate bit perfect bitperfect lossless hi-res hires flac "
                                   "44.1 96 khz resample pipewire wasapi quality",
               "fx_open": "stereo enhancer audio equaliser equalizer eq bass boost treble clarity reverb room "
                          "compressor loudness stereo width preset dsp sound musicbee",
               "home_space": "headphone sound spatial audio surround 3d dolby atmos binaural hrtf "
                             "virtual surround crossfeed headphones immersive",
               "home_sing": "sing karaoke vocals voice instrumental remove singer",
               "home_sing_vocal": "sing karaoke vocals voice level volume quieter",
               "play_key": "song key pitch transpose semitones higher lower tune voice range",
               "play_speed": "playback speed rate tempo slower faster slow fast",
               "home_stretch": "bibby rubber band rubberband time stretch pitch shift engine quality slow fast tempo",
               "nav_side": "settings menu drawer panel sidebar side left right flip mirror move",
               "transport": "buttons shuffle repeat loop previous next skip back pause play resume like heart "
                            "favourite liked songs queue up next volume mute speaker media transport",
               "home_credits": "song credits writers songwriters producers written by produced by musicbrainz",
               "home_motion": "animated album covers motion artwork moving video cover loop apple",
               "home_mini_motion": "miniplayer mini player animated cover motion artwork moving album art loop",
               **{f"home_side_{k}": "sidebar side bar buttons menu hide show home page" for k in HOME.SIDE_KEYS},
               "home_shelf_then": "on this day anniversary a year ago month ago history time travel shelf",
               "home_shelf_faded": "rediscover forgotten songs played a lot not lately old favourites shelf",
               "sleep_timer": "sleep timer stop pause after minutes end of song bed night",
               "tray": "system tray minimize minimise close background hide icon",
               "instances": "windows at once single instance one window multiple many open twice second copy",
               "lone_adlibs": "ad-libs backing vocals background interlude intro main lines",
               "credits_pin": "credits pin sticky always visible keep on screen hold bottom top edge footer",
               "adlibs_reorder": "ad-libs backing vocals order reorder move above below ttml as written file",
               "review_adlibs_written": "ad-libs backing vocals order reorder ttml as written file review",
               "periodic": "elements chemistry atomic numbers capitals case"}

# Choices shown as tiles with a small picture: their names and the line under them.
DRAWER_TILES = {"bg_mode", "np_layout"}
DRAWER_TILE_NAME = {"clear-framed": "framed"}
DRAWER_TILE_NOTE = {
    "art": "the cover, blurred", "mesh": "colours from the cover",
    "kawarp": "the cover, warped like a fluid",
    "solid": "plain dark", "clear": "the desktop through the window",
    "clear-framed": "clear, keeping the title bar",
    "panel": "cover in its own panel", "card": "song on one card",
    "bar": "bar along the bottom", "backdrop": "cover as the wall only",
}

# The text boxes the drawer types into where they are.
DRAWER_FIELDS = {"font", "token", "people_skip", "people_pick",
                 *DP.TEXT_KEYS}

SPOTIFY_ASK = {
    "title": "Use your Spotify account?",
    "body": ["Spotify lookup uses your Spotify app's login to find Spicy "
             "Lyrics for songs playing in other players. Nothing else is done "
             "with your account."],
    "yes": "Turn on", "no": "Not now",
}
SHARE_ACTIONS = ("share_copy", "share_paste", "preset_save", "preset_remove")


def _storage_rows() -> list:
    """Storage rows: where saved TTMLs go, one row per caches.entries() cache
    (not the training ones), and the two that act on all."""
    rows = [("Memory use", "memory", "choice", MM.MODES),
            ("Save TTMLs to", "pick_fetched_dir", "action", None),
            ("Download songs to", "pick_download_dir", "action", None)]

    try:
        import caches
    except Exception:                                    # noqa: BLE001
        return rows

    rows += [(f"Clear {r['label'].lower()}", "clear_cache", "action", r["key"])
             for r in caches.entries() if not r.get("training")]
    rows.append(("Clear all caches", "clear_cache", "action", "*"))
    rows.append(("Forget credentials", "forget_creds", "action", None))
    return rows


MENU_SECTIONS.append(("Storage", _storage_rows()))
MENU_SECTIONS.append(("Debug", [
    ("Debug overlay",       "debug",       "choice", DH.LEVELS),
]))

# Installed plugins: a Plugins tab, then a tab for each with its switch and
# the settings its plugin.json declares. Found here, before MENU is built, and
# nothing of theirs is run until the window starts them. See plugins/.
PL.load(app_dir("config"))

# Their renderers join RENDER_MODES in place; the review row holds its own copy.
_REVIEW_RENDERERS = next(row[3] for _, rows in MENU_SECTIONS for row in rows
                         if row[1] == "review_renderer")

_REVIEW_RENDERERS.extend(RD.add_plugin_renderers(PL.renderers(), PL.scene))

_plug_sections, _plug_order = PL.menu_sections({n for n, _ in MENU_SECTIONS})

MENU_SECTIONS.extend(_plug_sections)
DRAWER_ORDER.update(_plug_order)

PLUGIN_TEXT = PL.text_keys()

DRAWER_FIELDS.update(PLUGIN_TEXT)

MENU = [row for _, rows in MENU_SECTIONS for row in rows]
MENU_SPANS = []
_at = 0

for _name, _rows in MENU_SECTIONS:
    MENU_SPANS.append((_at, len(_rows)))
    _at += len(_rows)

# The drawer's pages, under the nav's group names: (group, page, items). An
# item is a row's key, ("h", heading), or ("rest", section) for the rows of
# that menu section no page names, in DRAWER_ORDER's order. A new setting
# goes in the page it belongs to; one left out lands with its section's rest.
DRAWER_PAGES = [
    ("Look", "Presets", ["preset", "preset_save", "preset_remove",
                         ("h", "Share"), "share_copy", "share_paste", ("rest", "Share")]),
    ("Look", "Text", [("h", "Lines"), "renderer", "align", "font_scale", "line_spacing", "focus",
                      ("h", "Font"), "font_name", "font_where",
                      ("h", "Colour"), "sung_mode", "duet_colour",
                      ("h", "Ad-libs and credits"), "fold_adlibs", "adlibs_with_line",
                      "lone_adlibs", "adlibs_reorder", "credits_top", "credits_pin", "credit_faces_on",
                      ("rest", "Text")]),
    ("Look", "Motion", ["reduce_motion", ("h", "Words"), "pop", "pop_min", "pop_linger", "rise", "edge",
                        ("h", "Light"), "glow_scale", "word_glow", "pop_glow", "glow_tint",
                        "blur_scale", "beat_scale",
                        ("h", "Scrolling"), "line_drop", "scroll_lead", "scroll_when",
                        "focus_rise",
                        "hide_gaps", ("rest", "Motion")]),
    ("Look", "Background", [("h", "Wall"), "bg_mode", "backdrop", "mesh_style", "mesh_tint",
                            "mesh_spread", "mesh_colours", *KAWARP_KEYS, "bg_dim",
                            "true_black", "vignette", "bg_motion", "bg_fade",
                            ("h", "Music video"), "music_video", "mv_players", "mv_speed",
                            "mv_cuts", "mv_sharpness", "viz_on_video",
                            ("h", "Visualiser"), "viz_mode", "viz", "viz_dim", "art_halo", "art_viz",
                            ("rest", "Background")]),
    ("Look", "Layout", [("h", "Now playing"), "np_layout", "view_mode", "show_panel", "show_quality",
                        "art_side", "motion_art",
                        ("h", "Controls"), "transport", "show_volume", "show_gear", "status_pills", "resume_button",
                        "middle_scroll", "nav_side"]),
    ("Look", "Troll", [("rest", "Troll")]),
    ("Lyrics", "Sources", [("rest", "Sources")]),
    ("Lyrics", "Blends", [("rest", "Blends")]),
    ("Lyrics", "Timing", [("h", "Clock"), "offset", "auto_time", "out_delay", "resync", "instant_pause",
                          "unpause_delay", "unpause_mode",
                          ("h", "Lines"), "interlude", "merge_ms", ("rest", "Timing")]),
    ("Lyrics", "Romanisation", [("rest", "Romanisation")]),
    ("Lyrics", "Review", ["review_marks", "review_renderer", "review_adlibs_written",
                          ("h", "Opening by itself"), "review_on_editor", "review_on_ttml",
                          "review_auto_as"]),
    ("Playback", "Player", ["home_main", "home_play_in", "open_spotify", "any_player",
                            "song_max", "yt_subs", "tray", "instances",
                            ("h", "Queue"), "home_autoplay", "home_ahead", "home_fade", "home_fade_lyrics", "home_gapless", "home_native_rate",
                            "home_space", "fx_open", "home_level", "play_speed", "play_key", "home_stretch", "sleep_timer",
                            ("h", "Sing"), "home_sing", "home_sing_vocal", "home_take_level", "home_take_shift",
                            "home_take_mix", "home_pitch_ease",
                            ("h", "Offline"), "home_offline", "home_offline_words", "home_keep",
                            ("h", "Other devices"), "home_connect", "home_cast", "home_remote",
                            ("h", "Streaming"), "home_overlay", "home_overlay_link", "home_overlay_look",
                            "home_overlay_lines", "home_overlay_at", "home_overlay_size", "home_overlay_card",
                            ("rest", "Player")]),
    ("Playback", "Home page", ["home_np", "home_cover", "home_wash", "home_seek_wave", "home_key",
                               ("h", "Shelves"), "home_shelf_picks", "home_shelf_made",
                               "home_shelf_soon", "home_shelf_then", "home_shelf_faded",
                               "home_shelf_recent", "home_shelf_charts",
                               "home_chart", "home_shelf_wbw",
                               ("h", "Sidebar"), *(f"home_side_{k}" for k in HOME.SIDE_KEYS),
                               ("h", "Song page"), "home_credits",
                               ("h", "Suggestions"), "home_prefer_wbw", "home_drop_skips",
                               "home_unplayed", "home_look", "home_clear_hidden",
                               ("h", "Covers"), "browse_art", "home_motion", "start_backfill",
                               ("h", "Setup"), "home_setup", ("rest", "Home")]),
    ("Playback", "Library", [("h", "Your files"), "home_pick_folder", "home_drop_folder",
                             "home_tidy", "home_identify",
                             ("h", "Import and backup"), "home_import", "home_backup",
                             "home_restore",
                             ("h", "Listening history"), "home_forget"]),
    ("Playback", "Overlays", [("h", "Mini player"), "home_mini_top", "home_mini_adlibs", "home_mini_motion",
                              ("h", "Desktop lyrics"), "home_strip", "home_strip_size",
                              "home_strip_at", "home_strip_lock", "home_strip_back", "home_strip_glow",
                              ("h", "Up next"), *UN.KEYS]),
    ("Connect", "Discord", [("rest", "Discord")]),
    ("Connect", "Listen along", ["listen_share", "listen_join", "listen_stop", "home_guests",
                                 "listen_badge",
                                 ("h", "Voice chat"), "listen_voice", "listen_mic",
                                 "voice_volume", "voice_sense", "voice_denoise",
                                 ("rest", "Listen along")]),
    ("Connect", "Last.fm", [("rest", "Last.fm")]),
    ("App", "Performance", [("h", "Frame rate"), "fps_cap", "viz_fps", "gpu", "gpu_msaa",
                            "gpu_present", "frame_ahead", "vblank",
                            ("h", "Memory"), "memory",
                            ("h", "Battery"), "power_save", "battery_below", "battery_fps",
                            "battery_unfocused",
                            ("h", "While saving"), "battery_blur", "battery_motion",
                            "battery_viz", "battery_motion_art", "battery_ahead",
                            ("h", "Debug"), ("rest", "Debug")]),
    ("App", "Storage", ["pick_fetched_dir", "pick_download_dir", ("h", "Caches"), ("rest", "Storage"),
                        ("h", "Credentials"), "forget_creds"]),
    ("App", "Updates", [("rest", "Updates")]),
    ("App", "Plugins", [("rest", "Plugins")]),
]


def _drawer_nav() -> list:
    """[(group, page, [("h", heading) | MENU index])] from DRAWER_PAGES; a
    section no page takes (a plugin's) gets its own page under Plugins."""
    idx: dict = {}

    for i, row in enumerate(MENU):
        idx.setdefault(row[1], i)

    taken = {idx[it] for _g, _n, items in DRAWER_PAGES for it in items
             if isinstance(it, str) and it in idx}

    if "interface" in idx:                  # the drawer's footer has it
        taken.add(idx["interface"])

    def rest(section: str) -> list:
        s = next((k for k, (n, _r) in enumerate(MENU_SECTIONS) if n == section), None)

        if s is None:
            return []

        first, count = MENU_SPANS[s]
        out: list = []

        for item in DRAWER_ORDER.get(section) or ():
            if isinstance(item, tuple):
                out.append(item)
            elif first <= idx.get(item, -1) < first + count and idx[item] not in taken:
                out.append(idx[item])
                taken.add(idx[item])

        for i in range(first, first + count):
            if i not in taken:
                out.append(i)
                taken.add(i)

        return out

    pages = []

    for group, name, items in DRAWER_PAGES:
        got: list = []

        for it in items:
            if isinstance(it, tuple) and it[0] == "rest":
                got += rest(it[1])
            elif isinstance(it, tuple):
                got.append(it)
            elif it in idx:
                got.append(idx[it])

        pages.append((group, name, got))

    for name, _rows in MENU_SECTIONS:
        left = rest(name)

        if any(isinstance(i, int) for i in left):
            pages.append(("Plugins", name, left))

    return pages


DRAWER_NAV = _drawer_nav()
DRAWER_PAGE_OF = {i: k for k, (_g, _n, items) in enumerate(DRAWER_NAV)
                  for i in items if isinstance(i, int)}

HELP_SECTIONS = KM.help_rows({})
HELP_MARGIN = 26.0

# Labels shared settings were written with before a row was renamed, so text
# copied out of an older build still reads.
SHARE_OLD_LABELS = {
    "sync makers' faces": "Sync makers' profile pictures",
    "visualizer": "Visualiser",
    "visualizer mode": "Visualiser mode",
}
