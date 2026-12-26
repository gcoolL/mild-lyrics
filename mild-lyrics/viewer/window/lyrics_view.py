"""LyricsView: the window, put together from the files beside this one."""

from __future__ import annotations

import os
import threading
from collections import deque, OrderedDict

from PyQt6.QtCore import pyqtSignal, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QWidget

import connect as CN
import lyric_sources as LS
import music_video as MV
import noconsole
import plugins as PL
import renderers as RD
import review as RV
import stream_source as SS
from drawing.frame_clock import Aim
from drawing import (
    gpu_canvas as GC, kawarp as KW, layout_ahead as LA, perf_opts as POPT, reduce_motion as CALM,
    video_gl as VGL,
)
from music import local_identify as LI, recognise as RC
from online import (
    discord_presence as DP, lastfm as FM, listen_along as LN, overlay_page as OP, remote as RM,
)
from plugins import market_tab as MT
from popups import debug_hud as DH, tray as TR, upnext_pop as UN
from sound import live_audio as LV, seek_wave as SW, take as TK
from system import (
    deadkeys as DK, interface as IFACE, keymap as KM, memory_mode as MM, new_features as NF,
    power as PW, sleep_timer as ST,
)
from viewer import home_settings as HOME
from words import (
    line_feed as LFD, line_loop as LL, lyric_game as LGM, lyric_join as LJ, periodic as PT, saves,
)
from renderers import TEXT
from sources import asking
from ..players import session
from ..about import APP_NAME, APP_VERSION
from ..art_cache import ArtCache
from ..beat import Beat
from ..clock import Clock, Pump
from ..config import (
    _duet_mode, _read_config, app_dir, CONFIG, load_est, load_genius, load_offsets, load_romaji,
    load_settings, load_token,
)
from ..defaults import (
    ART_SIDES, ART_VIZ_MODES, BACKDROPS, BLEND_KEY, CLEAR_MODES, DEFAULTS, DISCORD_MS,
    DUET_MODES, FONT_WHERE, GLOW_TINTS, MESH_STYLES, NP_LAYOUTS, PLUGIN_MS, POWER_MODES,
    REVIEW_AUTO, SCROLL_WHEN, SOURCE_LISTS, SRC_ATTR, SRC_DEFAULT, SRC_LABEL, SYNC_DEFAULT,
    TRANSPORT_PLACES, UNPAUSE_MODES, VBLANK_MODES,
)
from ..event_log import follow_log
from ..fetcher import Fetcher
from ..fields import EDIT_MAX, Field, SEARCH_MAX
from ..live_link import LiveLink
from ..lyric_index import LyricIndex
from ..menu_tables import PRESETS
from ..moving_covers import (
    _apple_get, APPLE_UA, MOTION_DIR, MOTION_FPS, MOTION_PX, MOTION_RULES, motion_url, MotionArt,
)
from ..pictures import NEW_PER_FRAME, parse_colour, PIX_PER_FRAME
from ..players.session import PORT_LOOK_MS
from ..qt_filters import _VsyncFilter, _WakeFilter
from ..song_names import SONG_MAX
from ..text_shapes import wrap_rows
from ..tuning import (
    AHEAD_GIVE_UP, GC_CHECK_MS, GENIUS_TYPED_MS, HELD_COSTS, HELD_TRY_S, mono, POLL_MS,
)
from .asking_first import AskingFirst
from .backdrops import Backdrops
from .background_video import BackgroundVideo
from .browse_input import BrowseInput
from .browse_painting import BrowsePainting
from .canvas import Canvas
from .column_layout import ColumnLayout
from .dialogues import Dialogues
from .discord_card import DiscordCard
from .drawer_input import DrawerInput
from .drawer_painting import DrawerPainting
from .drawer_rows import DrawerRows
from .drawer_tabs import DrawerTabs
from .frames import Frames
from .games import Games
from .home_hosting import HomeHosting
from .info_panel import InfoPanel
from .keeping_settings import KeepingSettings
from .line_actions import LineActions
from .line_building import LineBuilding
from .line_pictures import LinePictures
from .live_document import LiveDocument
from .live_sound import LiveSound
from .lyric_fonts import LyricFonts
from .lyrics_arriving import LyricsArriving
from .memory_care import MemoryCare
from .moving_cover import MovingCover
from .notices import Notices
from .now_playing import NowPlaying
from .offsets import Offsets
from .painting import Painting
from .player_control import PlayerControl
from .plugin_hosting import PluginHosting
from .pointer_and_keys import PointerAndKeys
from .polling import Polling
from .presets import Presets
from .quick_edit import QuickEdit
from .recognising import Recognising
from .review_actions import ReviewActions
from .review_page import ReviewPage
from .review_side import ReviewSide
from .romanising import Romanising
from .scene import Scene
from .searching import Searching
from .settings_menu import SettingsMenu
from .sharing import Sharing
from .song_facts import SongFacts
from .source_choice import SourceChoice
from .ticking import Ticking
from .track_change import TrackChange
from .transport_bar import TransportBar
from .updates import Updates
from .video_export_job import VideoExportJob
from .video_lyrics import VideoLyrics
from .visualiser import Visualiser
from .window_frame import WindowFrame


def _names(value) -> list[str]:
    """A comma-separated setting as the names in it."""
    return [n.strip() for n in str(value or "").split(",")]


class LyricsView(
        Frames, Canvas, LyricFonts, PlayerControl, Updates, Polling, PluginHosting, DiscordCard,
        Romanising, LineBuilding, LiveDocument, TrackChange, Offsets, LiveSound, VideoLyrics,
        BackgroundVideo, LyricsArriving, SongFacts, SourceChoice, Recognising, ColumnLayout, Ticking,
        MemoryCare, AskingFirst, LinePictures, Scene, Visualiser, Backdrops, Painting, NowPlaying, TransportBar,
        Notices, BrowsePainting, HomeHosting, ReviewPage, ReviewSide, ReviewActions, Searching,
        InfoPanel, QuickEdit, DrawerRows, DrawerPainting, DrawerTabs, DrawerInput, Dialogues,
        SettingsMenu, Sharing, Presets, LineActions, Games, VideoExportJob, MovingCover, BrowseInput,
        PointerAndKeys, WindowFrame, KeepingSettings, QWidget):
    art_ready = pyqtSignal(str, object)

    yt_ready = pyqtSignal(str, object, object)      # tid, the body it came from, that body on the video's clock

    subs_ready = pyqtSignal(str, object, bool)      # tid, its YouTube subtitles as lyrics (or None), whether that is the answer

    mv_found = pyqtSignal(object, object)           # (tid, upload), (video id, stream link, length) or None

    mv_mapped = pyqtSignal(object, object, object)  # (tid, upload), (the body, the song's source) it was read off, stretches or None

    mv_next_found = pyqtSignal(object, str)         # the next song (as _mv_next_song), its video id or ""

    mv_next_mapped = pyqtSignal(object, object)     # the next song, its Store job (vid, pieces)

    face_ready = pyqtSignal(str, object, bool)

    genius_page_ready = pyqtSignal(str, str)

    update_found = pyqtSignal(object)

    update_done = pyqtSignal(bool, str)

    changelog_ready = pyqtSignal(object)

    port_flags_read = pyqtSignal(object)     # (want, path, flags) to offer, or None

    spotify_up = pyqtSignal()

    font_ready = pyqtSignal(str)

    device_ready = pyqtSignal(str, str)

    measured = pyqtSignal(int, str, object)

    own_heard = pyqtSignal(str, str, object)    # est key, audio, (fit, vocal rows, lyric_offset)

    live_read = pyqtSignal(object)      # (gen, body, lines, name, error)

    query = property(lambda s: s.q_field.text,
                     lambda s, v: s.q_field.set_text(v))

    bq = property(lambda s: s.bq_field.text,
                  lambda s, v: s.bq_field.set_text(v))

    edit_text = property(lambda s: s.edit_field.text,
                         lambda s, v: s.edit_field.set_text(v))

    frame_timer = None

    gl_canvas = None

    def __init__(self, args) -> None:
        """Every value first, by subject, then what runs: whatever a thread, a timer or a
        signal below can reach is there before it starts. The steps are in the order they need."""
        super().__init__()

        self.args = args
        config = {} if args.no_persist else _read_config(songs=False)
        kept = {} if args.no_persist else load_settings()        # its settings, carried over from older versions

        self._init_frame_state()
        self._init_offsets(args, kept)
        self._init_readings(args)
        self._init_lines_look(args)
        self._init_effects(args)
        self._init_song()
        self._init_column()
        self._init_chrome(args)
        self._init_wall(args)
        self._init_visualiser(args)
        self._init_cover(args)
        self._init_music_video(args)
        self._init_sources(args, kept)
        self._init_players(args, config)
        self._init_other_players(args)
        self._init_updates(args, config)
        self._init_editor_link()
        self._init_review(args)
        self._init_browse(args)
        self._init_search()
        self._init_drawer()
        self._init_pointer(args)
        self._init_caches()
        self._init_power_and_memory(args)
        self._init_part_settings(args, kept)
        self._init_asking_first(args, config)
        self._init_presets(kept)
        self._init_saving()

        self._connect_own_signals()

        self._start_window()
        self._start_keys(args)
        self._start_hearing()
        self._start_player(args, config)
        self._start_drawer()
        self._start_parts(args)
        self._start_sharing(args)
        self._start_singing_and_games()
        self._start_outside_the_window()
        self.apply_syncs()
        self._start_fonts()
        self._start_pictures()
        self._start_fetcher(args)
        self._start_link_and_pump(args)
        self._start_plugins()
        self._start_power()
        self._start_memory()
        self._start_frames()

        self.poll()

    # ---------------------------------------------------------------- values
    def _init_frame_state(self) -> None:
        """When frames are due: what frames.py and canvas.py keep between them."""
        self._in_tray = False          # hidden in the tray (tray_rest)
        self._busy_at = mono()
        self._idle_paint_at = 0.0
        self._idle_frames = 0
        self.eff_hz = 60.0
        self._refresh_hz = 60.0
        self._rate_from = ""
        self._rate_said: tuple | None = None    # the rate as last logged
        self.frame_dt = 1.0 / 60.0
        self._tick_at = 0.0
        self._ft = None
        self._ft_floor = 0.0

        # paced by the compositor's frame callback, or Windows' vertical blank
        self._vsync_cb = None
        self._vsync_live = False
        self._vsync_handle = None
        self._vblank = None             # win_vblank.VBlank: Windows' refresh, made at first show
        self._aim = Aim()               # when a frame under a cap begins (LyricsView.stride)

        # drawn ahead on the swap
        self._ahead_live = False
        self._ag = self._ag_cb = None
        self._ahead_swaps: deque = deque(maxlen=AHEAD_GIVE_UP)
        self._ahead_broken = False
        self._drawing_ahead = False

        # Windows' Draw ahead, on the blank
        self._held: str | None = None   # "wait" or "swap" (_held_put)
        self._held_due = self._held_at = self._held_from = 0.0
        self._held_shown = 0
        self._held_costs: deque = deque(maxlen=HELD_COSTS)
        self._held_stride = 1           # blanks between frames drawn ahead: see HELD_FITS
        self._held_gaps: list = []      # blanks between turns at a stride of 1, being gathered
        self._held_warm = 0.0           # until when frames at 1 are let pass before measuring
        self._held_try_wait = HELD_TRY_S
        self._held_try_at = 0.0         # when 1 is next gone back to
        self._held_size = None          # the window's size those were for
        self._held_prev = None          # the turn before the frame drawn ahead last
        self._pacer = None              # win_vblank.Pacer, made with the first frame drawn ahead

        # the screen frames are timed for, and the one their callbacks come from
        self._watched_screen = None
        self._screen_hooked = None
        self._heard_screen = None
        self._heard_at = None
        self._heard_gaps: list[float] = []

        self._gpu_broken = False
        self._present_broken: set = set()   # direct presenters that failed this session
        self._gl_loaded = False        # the GPU driver, once loaded, stays

    def _init_offsets(self, args, kept: dict) -> None:
        """How far the lyrics are moved, by hand, by output and as measured (offsets.py)."""
        self.offset = args.offset
        self.offsets: dict[str, float] = {} if args.no_persist else dict(load_offsets())
        self._origin: tuple[str, str] = ("", "")
        self._hand_memo: tuple = ()

        self.auto_time = args.auto_time
        self.est_raw: dict[str, dict] = {} if args.no_persist else load_est()
        self.est: dict = {}
        self.est_tid: str | None = None
        self._est_gen = 0
        self._own_vocals: tuple = ("", None)           # (audio, AA.vocal_rows) of the last song heard
        self._own_asked: tuple = ()                    # (est key, fit) measured or being measured
        self._fit_memo: tuple = (None, "")             # (raw lines, lyric_fit)

        self.player = ""
        self.device = self.device_name = ""
        self._dev_wake = threading.Event()
        self._offset_guessed: tuple[str, float] | None = None   # (key, value) of a starting guess

        try:
            self.dev_offsets = {str(k): float(v) for k, v in
                                (kept.get("offsets_device") or {}).items()}
        except Exception:                                # noqa: BLE001
            self.dev_offsets = {}

    def _init_readings(self, args) -> None:
        """Romanisation and furigana: typed, from Genius and from NetEase (romanising.py)."""
        self.roman = args.roman
        self.furigana = args.furigana
        self.japanese = False
        self.romaji_fix: dict[str, dict] = {} if args.no_persist else load_romaji()
        self.ne_fix: dict[str, dict] = {}
        self._ne_quiet = False

        self.genius_auto = args.genius_auto
        self.genius_token = "" if args.no_persist else load_token()
        self.genius_fix, self.genius_rev = ({}, {}) if args.no_persist else load_genius()
        self.genius_busy = False
        self.genius_quiet = False
        self._genius_asked: tuple | None = None        # (tid, its lines) the request in flight was made from
        self.genius_tried: set[str] = set()
        self.genius_fits: dict[str, bool] = {}
        self.genius_pages: dict = {}
        self.roman_pending: dict = {}           # tid -> the coming song's lines its romanisation is asked for

    def _init_lines_look(self, args) -> None:
        """How the lines are drawn and which of them are."""
        self.renderer = (args.renderer if args.renderer in RD.RENDERERS
                         else DEFAULTS["renderer"])
        self.font_name = args.font or ""
        self.font_where = (args.font_where if getattr(args, "font_where", None) in FONT_WHERE
                           else "everywhere")
        self.font_weight: int | None = None
        self._stock_family = ""
        self.font_scale = args.font_scale
        self.align = args.align
        self.line_spacing = args.line_spacing
        self.blur_scale = args.blur
        self.focus = args.focus
        self._focus_on = args.focus or 2
        self.edge = args.edge

        self._sung = parse_colour(args.sung_colour, TEXT)
        self.duet_colour = _duet_mode(args.duet_colour)
        self._duet_rgb = (None if self.duet_colour in DUET_MODES
                          else parse_colour(self.duet_colour, None))
        self.glow_tint = (args.glow_tint if args.glow_tint in GLOW_TINTS
                          else DEFAULTS["glow_tint"])
        self.glow_scale = args.glow
        self.word_glow = args.word_glow
        self.pop_glow = args.pop_glow

        self.pop = args.pop
        self.pop_min = args.pop_min
        self.pop_linger = args.pop_linger
        self.rise = args.rise
        self.line_drop = args.line_drop

        self.scroll_lead = args.scroll_lead
        self.scroll_when = (args.scroll_when if getattr(args, "scroll_when", None)
                            in SCROLL_WHEN else SCROLL_WHEN[0])
        self.focus_height = args.focus_height
        self.interlude = args.interlude
        self.hide_gaps = bool(args.hide_gaps)
        self.resume_button = bool(getattr(args, "resume_button", False))
        self.resume_rect = None

        self.merge_ms = args.merge_ms
        self.uncensor = args.uncensor
        self.fold_adlibs = args.fold_adlibs
        self.adlibs_with_line = bool(getattr(args, "adlibs_with_line", True))
        self.lone_adlibs = bool(getattr(args, "lone_adlibs", False))
        self.adlibs_reorder = getattr(args, "adlibs_reorder", None) is not False
        self._lines_written = False

        self.credits_top = bool(args.credits_top)
        self.credits_pin = bool(getattr(args, "credits_pin", False))
        self.credit_faces_on = bool(args.credit_faces_on)
        self.credit_faces: list = []
        self.faces: dict = {}
        self.faces_lost: frozenset = frozenset()    # pictures not to be had; made new at every change
        self.face_misses: dict = {}

    def _init_effects(self, args) -> None:
        """The toys under Settings: spin, zero-g, clouds, searching and the rest."""
        self.spin = args.spin
        self.zero_g = args.zero_g
        self.clouds = args.clouds
        self.float_up = args.float_up
        self.off_by_one = args.off_by_one
        self.peppers = args.peppers
        self.jelly = args.jelly
        self.periodic = (args.periodic if args.periodic in PT.MODES
                         else DEFAULTS["periodic"])
        self._pepper_pm: tuple | None = None
        self.drift: dict = {}
        self.cloudy: dict = {}
        self.drift_at = 0.0

        self.searching = args.searching
        self.search_until = 0.0
        self.search_next = 0.0
        self.search_goal = 0.0
        self.search_speed = 0.0
        self.search_at = 0.0
        self.troll_skew = 0
        self.troll_at: tuple | None = None

    def _init_song(self) -> None:
        """The song playing and the lyrics up for it."""
        self.lines: list[dict] = []
        self.raw: list[dict] = []
        self.body = None
        self.own_body = None
        self.synced = False
        self.source = ""
        self.status_text = "Connecting…"
        self.track_at = mono()
        self.reloading: str | None = None
        self._drawn: list = []
        self._drawn_words: list = []          # words_key of what is up: a retime is quiet

        self.dropped: str | None = None
        self.dropped_from = ""
        self.dropped_art: str | None = None
        self._lay_job = None              # lay_first's, while one runs

        self.beat = Beat()
        self._own_beats: OrderedDict = OrderedDict()   # source -> analysis (or {} while asked)
        self.play_key = 0                     # semitones; back to 0 at the next song; never saved
        self.play_speed = 1.0                 # Mild Lyrics' own player's speed; never saved
        self._speed_timer = None              # _speed_soon's

        self._seen_tid: str | None = None
        self._seen_song: tuple | None = None  # song_key of the track the last poll saw
        self._flog_at = 0.0
        # No first read here: the player can take 15s to answer (Windows, 2026-10-22), and
        # this is the GUI thread. The pump's first reading reaches on_reading as a track change.
        self._read_tid = None
        self._ahead_at = 0.0
        self.ahead_meta: dict[str, dict] = {}  # tid -> what is known of a song looked up ahead
        self._ahead_timer: QTimer | None = None

    def _init_column(self) -> None:
        """Where the lines are: scrolled to, sung, and drawn last."""
        self.view = "lyrics"
        self.scroll = 0.0
        self.scroll_target = 0.0
        self.content_h = 0.0
        self.user_scroll_until = 0.0
        self.browse = 0.0
        self.focus_idx = -1
        self.activation: dict[int, float] = {}
        self.line_rects: list[tuple[int, float, float, float, float]] = []
        self.hover_idx = -1

    def _init_chrome(self, args) -> None:
        """What stands round the lines: the panel, the bars, the buttons, the overlays."""
        self.show_panel = args.art
        self.art_side = args.art_side
        self.view_mode = args.view_mode
        self.np_layout = (getattr(args, "np_layout", None)
                          if getattr(args, "np_layout", None) in NP_LAYOUTS
                          else DEFAULTS["np_layout"])
        side = getattr(args, "nav_side", None)
        self.nav_side = side if side in ART_SIDES else "right"
        self.show_gear = bool(getattr(args, "settings_button", True))
        self.gear_rect: QRectF | None = None
        self.status_pills = bool(getattr(args, "status_pills", True))
        self.show_quality = bool(getattr(args, "show_quality", True))
        self.listen_badge = bool(args.listen_badge)
        self.listen_badge_rect: QRectF | None = None
        self.held_rect: QRectF | None = None    # "Choose…" under the lyrics' "until you agree"
        self.on_top = False
        self.debug = (args.debug if getattr(args, "debug", None) in DH.LEVELS
                      else DEFAULTS["debug"])
        self.hud = DH.Hud()

        # The playback controls (see _paint_transport), as drawn last frame.
        self.transport = (getattr(args, "transport", None)
                          if getattr(args, "transport", None) in TRANSPORT_PLACES
                          else DEFAULTS["transport"])
        self.transport_rects: list = []         # (kind, rect) per button
        self.transport_box: QRectF | None = None    # the bottom pill
        self._tr_place: str | None = None       # "np", "pill" or None this frame
        self._pill_top: float | None = None     # where the pill starts: the toast and Resume sit above
        self._np_floor: float | None = None     # top of what the layout draws along the bottom (bar, progress)
        self._ctl_hot: str | None = None        # the control under the pointer
        self._ctl_held: dict = {}               # control -> (shown, until, tid): see held_ctl
        self.sing_drag: int | None = None     # the Sing pill's bar while held, 0..100

        self.show_volume = args.volume_bar
        self.vol_rect: QRectF | None = None
        self.vol_drag: float | None = None
        self.vol_want: float | None = None
        self._vol_sent_at = 0.0
        self._vol_pop_rect: QRectF | None = None    # the volume button's slider, while it shows
        self._vol_pop_at = 0.0                  # last pointed at; it lingers a moment after
        self._unmute_to: float | None = None    # where the volume button unmutes to
        self.bar_rect: QRectF | None = None
        self.drag_frac: float | None = None
        self._wave_at = (0.0, None, "")       # when it was last looked for, the song, its file
        self._marq: dict = {}
        self._marq_live = False

        self.show_help = False
        self.help_tab = 0
        self.help_tab_rects: list = []
        self.show_info = False
        self.info_rects: list = []
        self.toast_text = ""
        self.toast_until = 0.0
        self.dlg: dict | None = None
        self.dlg_field = Field(limit=200)
        self.dlg_hits: list = []
        self.dlg_scroll = 0.0
        self.nudge: dict | None = None       # a corner question that leaves the window usable
        self.nudge_hits: list = []

    def _init_wall(self, args) -> None:
        """What is behind the lyrics (scene.py, backdrops.py)."""
        self.bg_mode = args.bg
        self.music_video = bool(args.music_video)      # the wall when the song has one, over any Background

        if self.bg_mode == "video":                    # 1.2.0 betas had it as a Background mode
            self.bg_mode, self.music_video = "art", True

        self.mesh_style = (args.mesh_style if args.mesh_style in MESH_STYLES
                           else DEFAULTS["mesh_style"])
        self.mesh_tint = args.mesh_tint
        self.mesh_spread = args.mesh_spread
        self.mesh_colours = int(args.mesh_colours)
        (self.kawarp_blur, self.kawarp_warp, self.kawarp_saturation,
         self.kawarp_scale) = KW.look(args.kawarp_blur, args.kawarp_warp,
                                      args.kawarp_saturation, args.kawarp_scale)[:4]
        self.bg_dim = args.bg_dim
        self.bg_motion = args.bg_motion
        self.bg_fade = args.bg_fade
        self.true_black = bool(args.true_black)
        self.vignette = bool(args.vignette)          # off: no dark bands at the top and bottom
        self.beat_scale = args.beat

        self.backdrop = (args.backdrop if args.backdrop in BACKDROPS
                         else DEFAULTS["backdrop"])
        self.backdrop_on = False
        self._material = None          # the KDE material tinting the scene
        self._backdrop_tries = 0
        self._clear_live = self.bg_mode in CLEAR_MODES

        self._scene_key = None
        self._scene_pm: QPixmap | None = None
        self._scene_at = 0.0
        self._scene_t = None
        self._scene_vgen = 0
        self._scene_live = False
        self._scene_clear = self.bg_mode in CLEAR_MODES
        self._scene_viz: bool | None = None
        self._scene_old: QPixmap | None = None         # the wall before this one, faded out
        self._scene_old_clear = self._scene_clear
        self._scene_from = 0.0
        self._section = 0
        self._fade_key = None
        self._fade_pm: QPixmap | None = None

    def _init_visualiser(self, args) -> None:
        """The shapes that move with the song (visualiser.py)."""
        self.viz = args.viz
        self.viz_mode = args.viz_mode
        self.viz_dim = args.viz_dim
        self.viz_on_video = bool(args.viz_on_video)       # off: no visualiser while a video is the wall
        self._viz_pace = POPT.Pace()
        self._viz_mix = 0.0
        self._viz_last: QPixmap | None = None
        self._viz_ch = [0.0] * 12
        self._viz_ch1 = [0.0] * 12          # the first of the two smoothing stages
        self._viz_hue: dict[int, int] = {}
        self._viz_tone = 1.0
        self._viz_lvl = self._viz_lvl1 = 0.0
        self._viz_kick = self._viz_kick1 = 0.0
        self._viz_sec = 0.0                 # _section, eased: colours cross-fade
        self._viz_at = 0.0
        self._viz_phase = 0.0
        self._viz_key = None
        self._viz_pm: QPixmap | None = None
        self._viz_pool: list = []           # viz_layer's two pictures, drawn into by turns
        self._viz_was = 0.0

        self._ncs = None                    # ncs_viz.Worker, made on first use (numpy)
        self._ncs_pace = POPT.Pace()
        self._ncs_tid = None
        self._ncs_curve = (None, None)      # (key, ncs_viz.Curve) of the Beat now
        self._ncs_seed = 0

    def _init_cover(self, args) -> None:
        """The cover, still and animated, and the colours taken from it (track_change.py)."""
        self.motion_art = args.motion_art
        self.art_halo = bool(args.art_halo)
        self.art_viz = args.art_viz if args.art_viz in ART_VIZ_MODES else "halo"
        self._halo_at = 0.0
        self._halo_jag: list[float] = []
        self._halo_jag_at = 0.0

        self.art_url = ""
        self.art_bg: QPixmap | None = None
        self._light_mask: tuple | None = None     # (art_bg, light_mask of it)
        self.art_luma = 0.40
        self.art_full: QPixmap | None = None
        self.art_full_of = (None, "")           # the track or the address art_full is the cover of
        self._cover_was: list | None = None     # [the cover going out, art_full then, when, fading since]: cover_over
        self._art_fails: dict = {}
        self.art_gen = 0
        self.palette = [QColor(120, 60, 80), QColor(70, 60, 120), QColor(120, 90, 60)]
        self._still_look: tuple | None = None
        self._still_of: str | None = ""         # the cover's url _still_look is of; None: a dropped picture
        self._glow_key = None
        self._glow_pm: QPixmap | None = None

        self.motion_key = ""
        self.motion_frames: list = []
        self.motion_at = 0.0
        self.motion_fps = float(MOTION_FPS)
        self._motion_look: tuple | None = None
        self._motion_todo: list = []
        self._motion_cap = MOTION_PX
        self._motion_for = ""
        self._motion_ask: tuple | None = None   # what the cover was asked as
        self._motion_parked = False
        self._motion_read = 0.0

    def _init_music_video(self, args) -> None:
        """The song's music video: its settings, and where finding it has got to
        (background_video.py)."""
        self.mv_players = args.mv_players if args.mv_players in MV.PLAYERS else MV.PLAYERS[0]
        self.mv_speed = float(args.mv_speed or MV.SPEED)   # MB/s the current and next videos download at
        self.mv_cuts = args.mv_cuts if args.mv_cuts in MV.CUT_EFFECTS else MV.CUT_EFFECTS[0]
        self.mv_sharpness = (args.mv_sharpness if args.mv_sharpness in MV.SHARPNESS
                             else MV.SHARPNESS[0])
        self._mv_want = self._mv_got = self._mv_body = self._mv_src = None
        self._mv_next, self._mv_next_vid = None, ""
        self._mv_job = self._mv_next_job = None      # Store jobs (vid, pieces): the song-clock files
        self._mv_len, self._mv_t0 = 0.0, 0.0
        self._mv_heard, self._mv_other = None, False     # another player's song, heard (MV.Heard)

    def _init_sources(self, args, kept: dict) -> None:
        """Which sources are asked, in what order, and whose syncs are taken (source_choice.py)."""
        for attr in SRC_ATTR.values():
            setattr(self, attr, getattr(args, attr))

        for attr in BLEND_KEY.values():
            setattr(self, attr, getattr(args, attr))

        for attr in LS.BASE_KEY.values():
            setattr(self, attr, bool(getattr(args, attr)))

        # NetEase's word sync grafted onto Spicy Lyrics' lines: no setting of its own (gone
        # 2026-12-18), it goes with the extended sources' "NetEase · word-by-word" entry
        # (apply_syncs); on until that has run.
        self.ne_graft = True
        self.spotify_lookup = bool(args.spotify_lookup)
        self.file_first = bool(getattr(args, "file_first", False))
        self.fetch_ahead = args.fetch_ahead
        self.people_skip = LS.person_list(getattr(args, "people_skip", ""))
        self.people_pick = LS.person_list(getattr(args, "people_pick", ""))
        self._trouble_said: dict[str, float] = {}

        order = _names(args.src_order)
        self.src_order = [n for n in order if n in SRC_LABEL]

        self.src_order += [n for n in SRC_DEFAULT if n not in self.src_order]

        self.sync_custom = [n for n in _names(kept.get("sync_order")) if n in SYNC_DEFAULT]

        if self.sync_custom:                # entries added since the order was saved go last
            self.sync_custom += [n for n in LS.sync_entries(self.src_order)
                                 if n not in self.sync_custom]

        self.sync_off = {n for n in _names(kept.get("sync_off")) if n in SYNC_DEFAULT}
        self.source_list = args.source_list if args.source_list in SOURCE_LISTS else (
            "extended" if self.sync_off or self.sync_custom not in ([], LS.sync_entries(self.src_order))
            else "simple")
        # Entries that start switched off (LS.SYNC_START_OFF) are, once: the first time
        # this settings file meets them. After the list is picked above, so they alone
        # never make it the extended one.
        known = _names(kept.get("sync_known"))

        self.sync_off |= {n for n in LS.SYNC_START_OFF if n in SYNC_DEFAULT and n not in known}

    def _init_players(self, args, config: dict) -> None:
        """Which player is followed, how closely, and what is done about Spotify's port."""
        self.any_player = bool(getattr(args, "any_player", False))
        self.song_max = float(getattr(args, "song_max", SONG_MAX))
        self.resync = args.resync
        self.resync_reset = args.no_persist or bool(config.get("resync_reset"))

        if not self.resync_reset:           # switched off for everyone once, when its default changed
            self.resync = False
            self.resync_reset = True

        self.open_spotify = bool(getattr(args, "open_spotify", False))
        self.port_hint = bool(getattr(args, "port_hint", True))
        self.port_said = ""
        self._port_seen = False
        self._port_busy = False
        self._port_help = None
        self.net_seen = True                # the connection as last checked, until the home page checks it

        self.tray = args.tray if getattr(args, "tray", None) in TR.MODES else DEFAULTS["tray"]
        self.tray_told = not args.no_persist and bool(config.get("tray_told", False))
        self.instances = (args.instances if getattr(args, "instances", None) in TR.INSTANCES
                          else DEFAULTS["instances"])
        self.sleep_timer = "off"              # the drawer row's value; never saved

        self.voice_volume = max(0.0, min(2.0, float(getattr(args, "voice_volume", 1.0) or 0.0)))
        self.voice_name = str(getattr(args, "voice_name", "") or "")[:32]
        self.voice_denoise = getattr(args, "voice_denoise", True) is not False
        sense = getattr(args, "voice_sense", None)
        self.voice_sense = sense if sense in ("low", "normal", "high") else "normal"

    def _init_other_players(self, args) -> None:
        """Songs in players other than Spotify: held back until they prove to be songs, named by
        a catalogue or by their sound (polling.py, recognising.py)."""
        self._said_player = ""              # its trouble, said once and not at every poll
        self.vet_at: dict[str, float] = {}
        self.vet_meta: dict[str, dict] = {}
        self.vet_sent: set[str] = set()
        self.vet_body: tuple | None = None
        self.card_asked: set[str] = set()
        self.card_art_only: set[str] = set()     # Spotify's own tracks, asked only for a cover
        self.card_len: dict[str, float] = {}
        self.card_done: set[str] = set()

        self.yt_subs = bool(getattr(args, "yt_subs", True))
        self._subs_asked: dict[str, float] = {}      # tid -> when its subtitles were asked (inf: answered)
        self._subs_meta: dict[str, tuple] = {}       # held tid -> (the player's own card, its app)
        self._subs_docs: dict[str, dict] = {}        # tid -> its video's subtitles, once found
        self._subs_took: dict[str, float] = {}       # tid -> how long finding them took

        self.recognise = bool(getattr(args, "recognise", False))
        self._recog_key: tuple | None = None    # the player's own card the next three are about
        self._recog_tried = False               # asked about once
        self._recog_bad = False                 # its name is no use: none, no artist, or no lyrics found
        self._recog_hand = 0.0                  # asked for by hand: listening until this mono time
        self._recog_listen = False
        self._radio_rough = False               # radio_rough as the lines up were built for it

    def _init_updates(self, args, config: dict) -> None:
        """New versions of the program (updates.py)."""
        self.auto_update = bool(getattr(args, "auto_update", False))
        self.update_check = (bool(getattr(args, "update_check", True))
                             or self.auto_update)
        self.show_changelog = bool(getattr(args, "show_changelog", True))
        self.last_version = str(config.get("last_version") or "")
        self.update_rel: dict | None = None
        self.update_state = ""
        self._updating = self._updates_seen = False
        self.first_run = not args.no_persist and not CONFIG.exists()

    def _init_editor_link(self) -> None:
        """The TTML editor's document and clock, followed over the live link (live_document.py)."""
        self.from_editor = False
        self._editor_clock: tuple | None = None
        self._editor_song = ""          # the song it took over from here; see _editor_times
        # How the renderer and the review stood before the TTML Editor's
        # first push, put back when it closes -- see editor_closed.
        self._before_editor: tuple | None = None
        self._live_lock = threading.Lock()
        self._live_want = None
        self._live_busy = False
        self._live_gen = 0

        self._follow_at = 0.0
        self._follow_cmd_at = 0.0
        self._follow_seek_at = 0.0
        self._follow_want = 0.0
        self._follow_tries = 0
        self._follow_said = False
        self._follow_from: float | None = None
        self._follow_gave_at = 0.0
        self._muted_from: float | None = None

    def _init_review(self, args) -> None:
        """The review of the document on screen, as a page, beside the lyrics and as marks."""
        self.review_marks = bool(getattr(args, "review_marks", False))
        self.word_ink: list | None = None   # where this frame's words are, for the marks (renderers/word_ink.py)
        self.review_side = False
        self.review_renderer = str(getattr(args, "review_renderer", None)
                                   or "keep")
        self.review_adlibs_written = bool(getattr(args, "review_adlibs_written", False))
        self.review_on_editor = bool(getattr(args, "review_on_editor", False))
        self.review_on_ttml = bool(getattr(args, "review_on_ttml", False))
        self.review_auto_as = str(getattr(args, "review_auto_as", None)
                                  or "beside")

        if self.review_auto_as not in REVIEW_AUTO:
            self.review_auto_as = "beside"

        self._rev_auto_editor = False
        self._rev_home_renderer = None
        self._rev_follow = None
        self._rev_hand_until = 0.0
        self._rev_level = False
        self._rev_fresh = True

        self.review = None
        self.review_at: tuple | None = None
        self.review_body = None
        self.review_rule = "auto"
        self.review_lang = ""
        self.review_all = False
        self.review_tab = "all"
        self.review_level = ""
        self.review_open: set = set()
        self.review_kept: list[tuple] = []
        self.review_ignored: list[dict] = []
        self.review_sel = 0
        self.review_scroll = self.review_scroll_target = 0.0
        self.review_rects: list[tuple] = []
        self.review_tab_rects: list[tuple] = []
        self.review_level_rects: list[tuple] = []
        self.review_fold_rects: list[tuple] = []
        self.review_also_rects: list[tuple] = []
        self.review_keep_rects: list[tuple] = []
        self._rev_spans = None
        self._rev_plan = self._rev_key = None
        self._rev_top = 120.0

    def _init_browse(self, args) -> None:
        """The classic browse page, a song's page, and what the fetcher has brought for both."""
        self.show_now_card = args.browse_now
        self.browse_art = args.browse_art
        self.browse_tab = "home"
        self.browse_scroll = 0.0
        self.browse_scroll_target = 0.0
        self.browse_rects: list[tuple] = []
        self.browse_hover: tuple | None = None
        self._browse_tid: str | None = None
        self._home = None
        self.shelves: list[dict] = []
        self.bq_field = Field(limit=SEARCH_MAX)
        self.bq_hits: list[dict] = []
        self.bq_cat: list[dict] = []
        self.bq_local: list[dict] = []
        self.bq_sel = 0
        self.bq_busy = False

        self.artists: dict[str, list] = {}
        self.albums: dict[str, dict] = {}
        self.detail: dict | None = None
        self.detail_stack: list = []
        self.detail_scroll = 0.0
        self.detail_rows: list = []

        self.recents_tracks: list[dict] = []
        self.recents_ctx: list[dict] = []
        self.recents_at = 0.0
        self.queue_items: list[dict] = []
        self.queue_cur: dict | None = None
        self.queue_at = 0.0
        self.queue_of = ""          # "plugin:<id>" while that player's own queue is shown, else Spotify's
        self.suggest: dict = {}
        self.suggest_for = ""
        self.discover: dict = {}
        self.discover_at = 0.0
        self.backfill_n = self.backfill_total = 0

    def _init_search(self) -> None:
        """Searching by a line of lyrics, here and on Genius, and the box a line's words are
        typed into (searching.py, quick_edit.py)."""
        self.show_search = False
        self.q_field = Field(limit=SEARCH_MAX)
        self.hits: list[dict] = []
        self.hit_idx = 0
        self.hit_top = 0
        self.search_rects: list[tuple] = []
        self.local_hits: list[dict] = []
        self.index = LyricIndex()
        self.index_n = 0
        self.indexing = False

        self.gq_hits: list[dict] = []
        self.gq_query = ""
        self.gq_asked = ""
        self.gq_busy = False
        self.gq_matching: dict | None = None

        self.editing = False
        self.edit_mode = "romaji"
        self.edit_field = Field(limit=EDIT_MAX)
        self.edit_pristine = True
        self.edit_ids: list = []
        self.edit_for = ""
        self.paste_rect: QRectF | None = None
        self.judge_rect: QRectF | None = None
        self.field_drag: Field | None = None

    def _init_drawer(self) -> None:
        """The settings drawer and the classic menu."""
        self.show_menu = False
        self.menu_idx = 0
        self.menu_rects: list[tuple] = []
        self.tab_rects: list[tuple] = []

        self.dr_tab = "settings"
        self.dr_scroll = self.dr_kscroll = self.dr_scroll_max = 0.0
        self.dr_nscroll = self.dr_nscroll_max = 0.0     # the nav's own scroll
        self.dr_nfollow = True
        self.dr_nav_rect = QRectF()
        self.dr_follow = False
        self.dr_sel: str | None = None
        self.dr_sel_at = 0
        self._dr_sel_rect = QRectF()
        self._dr_rev = 0
        self._dr_cache = None
        self._dr_area: QRectF | None = None             # the part being redrawn, see _dr_relight
        self.dr_slide = None
        self.dr_srcdrag: dict | None = None
        self.dr_capture: str | None = None
        self.dr_news = ""
        self.dr_notes: dict = {}
        self.dr_query = Field(limit=60)
        self.dr_searching = False
        self.dr_key_secs: list = []
        self.dr_hits: list = []
        self.dr_row_rects: list = []
        self.dr_rows_now: list = []

    def _init_pointer(self, args) -> None:
        """The mouse, and what under it can be clicked."""
        self.last_move = mono()
        self.mouse_pos = QPointF(-1, -1)
        self._cursor = Qt.CursorShape.ArrowCursor
        self.hot: list = []
        self.credit_hot: list = []
        self.skip_at = 0.0
        self.quit_requested = False
        # Middle click as Windows has it: press, then the lyrics scroll at a
        # speed set by how far the cursor is from where it was pressed.
        self.middle_scroll = bool(getattr(args, "middle_scroll", False))
        self.autoscroll_at = None
        self.autoscroll_moved = False

    def _init_caches(self) -> None:
        """Lines laid out and drawn, kept until a song change or their budget."""
        self.layout_cache: dict = {}
        self.join = None                    # the column of two songs a crossfade joined, while it is drawn
        self._font_memo: dict = {}
        self._ink_gen = 0
        self.pix_cache: OrderedDict = OrderedDict()
        self.glow_cache: OrderedDict = OrderedDict()
        self._pix_bytes = self._glow_bytes = 0
        self._lean_lines = False       # blurred line pictures kept at half
        self._pix_now: set = set()     # line pictures drawn this frame
        self._pix_last: set = set()    # ... and the one before
        self._pix_left = PIX_PER_FRAME
        self._new_left = NEW_PER_FRAME

    def _init_power_and_memory(self, args) -> None:
        """How often frames are drawn, on what, and how much is kept in memory."""
        self.fps_cap = args.fps_cap
        self.power_save = (args.power_save if args.power_save in POWER_MODES
                           else DEFAULTS["power_save"])
        self.battery_fps = float(args.battery_fps or DEFAULTS["battery_fps"])
        self.battery_below = float(args.battery_below)
        self.battery_unfocused = float(args.battery_unfocused)
        self.battery_ahead = int(args.battery_ahead)

        for k in ("blur", "motion", "viz", "motion_art"):
            setattr(self, f"battery_{k}", bool(getattr(args, f"battery_{k}")))

        self.gpu = args.gpu if args.gpu in GC.MODES else DEFAULTS["gpu"]
        self.reduce_motion = (args.reduce_motion if args.reduce_motion in CALM.MODES
                              else DEFAULTS["reduce_motion"])
        self.frame_ahead = (args.frame_ahead if args.frame_ahead in GC.MODES
                            else DEFAULTS["frame_ahead"])
        self.vblank = (args.vblank if args.vblank in VBLANK_MODES
                       else DEFAULTS["vblank"])
        self.memory = (args.memory if args.memory in MM.MODES
                       else DEFAULTS["memory"])
        self._memory_boot = MM.pick(self.memory)   # worker pools follow this
        self._own_mem = 0
        self._gc_at = None              # when the heap was last collected and frozen
        self._gc_born = mono()

    def _init_part_settings(self, args, kept: dict) -> None:
        """The settings that parts with a file of their own check themselves: Discord, the home
        page, Last.fm, drawing, the up-next card."""
        self.save_fetched_dir = str(kept.get("save_fetched_dir") or "")

        for settings in (DP.clean({**kept, "discord": args.discord}), HOME.clean(kept), FM.clean(kept),
                         POPT.clean(kept), UN.clean(kept)):
            for key, value in settings.items():
                setattr(self, key, value)

        self._dc_pause: tuple | None = None    # (tid, pos, since) while paused

    def _init_presets(self, kept: dict) -> None:
        """Their own presets, and the one in use."""
        mine = kept.get("presets")
        self.presets = {str(n): {k: v for k, v in vals.items()
                                 if k in PRESETS["default"]}
                        for n, vals in (mine.items() if isinstance(mine, dict)
                                        else ())
                        if isinstance(vals, dict) and str(n) not in PRESETS}
        self.preset = str(kept.get("preset") or "default")

        if self.preset not in self.preset_names():
            self.preset = "default"

    def _init_saving(self) -> None:
        """The settings file's writing (keeping_settings.py)."""
        self._saved: tuple | None = None    # as last asked to be written; None: the first look writes
        self._save_at = 0.0
        self._save_lock = threading.Lock()
        self._save_asked = self._save_done = 0      # the newest settings asked to be written, and written

    # ------------------------------------------------------------ what runs
    def _connect_own_signals(self) -> None:
        """This window's own signals, before any thread that emits one is started: one sent with
        nothing connected is lost."""
        for signal, slot in (
                (self.spotify_up, lambda: self.follow_players(say=False)),
                (self.port_flags_read, self.on_port_flags), (self.device_ready, self.on_device),
                (self.update_found, self.on_update_found), (self.update_done, self.on_update_done),
                (self.changelog_ready, self.on_changelog), (self.font_ready, self.on_font_ready),
                (self.measured, self.on_measured), (self.own_heard, self.on_own_heard),
                (self.live_read, self._live_read), (self.art_ready, self.on_art),
                (self.face_ready, self.on_face), (self.genius_page_ready, self.on_genius_page),
                (self.yt_ready, self.on_yt_ready), (self.subs_ready, self.on_subs_ready),
                (self.mv_found, self.on_mv_found), (self.mv_mapped, self.on_mv_mapped),
                (self.mv_next_found, self.on_mv_next_found),
                (self.mv_next_mapped, self.on_mv_next_mapped)):
            signal.connect(slot)

    def _start_window(self) -> None:
        """The window itself, before it is shown, and what draws the lines in it."""
        self.setMinimumSize(420, 320)
        self.setWindowTitle(f"{APP_NAME} — {os.getpid()}")
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground,
                          self.bg_mode in CLEAR_MODES)
        self.set_frame_flags()

        self.render = RD.RENDERERS[self.renderer](self)

        if self.review_marks:
            QTimer.singleShot(0, self.review_mode_renderer)

    def _start_keys(self, args) -> None:
        """The key map, the switch between interfaces, and the middle click's scrolling."""
        self.keymap = dict(getattr(args, "keymap", None) or {})
        self.key_actions = KM.resolve(self.keymap)
        DK.taker = self.dead_key_taken      # Windows: one press of a dead key (deadkeys.py)

        DK.sync()

        self.interface = IFACE.get()
        self._iface_watch = IFACE.Watch(self, self.on_interface)

        self.autoscroll_timer = QTimer(self)

        self.autoscroll_timer.setInterval(16)
        self.autoscroll_timer.timeout.connect(self.autoscroll_tick)

    def _start_hearing(self) -> None:
        """The song's sound off the mixer: for the visualiser, and for naming it."""
        self.live_audio = LV.Live()

        self.live_audio.heard.connect(self.on_heard)
        self.live_audio.analysed.connect(self.on_analysed)

        self.ear = RC.Ear()
        self.ear.rate = LV.SR

        self.ear.named.connect(self.on_named)

        self._live_steer = QTimer(self, interval=250, timeout=self.steer_live_audio)

        self._live_steer.start()

    def _start_player(self, args, config: dict) -> None:
        """The clock and the player it reads, and what is looked at soon after the start."""
        asking.TRACE = DH.TRACE.asked       # the sources tell the debug overlay how they did

        self.features = NF.Offer(self, config.get("deps_offered"))

        self.apply_bases()

        self.clock = Clock(self.make_player())

        QTimer.singleShot(0, self.launch_spotify)
        QTimer.singleShot(1500, self.check_debug_flag)
        QTimer.singleShot(3000, self.startup_updates)

        self.clock.unpause_delay = float(args.unpause_delay)
        self.clock.unpause_fixed = (args.unpause_mode == UNPAUSE_MODES[1])
        self.out_delay = args.out_delay
        self.instant_pause = args.instant_pause

        self._port_timer = QTimer(self)

        self._port_timer.timeout.connect(self.watch_port)
        self._port_timer.start(PORT_LOOK_MS)

    def _start_drawer(self) -> None:
        """What the drawer has made ahead of its opening, and its Plugins tab."""
        # Its fonts scale with the window, so it is warmed once the window has settled at a
        # size (see warm_drawer).
        self._dr_warm = QTimer(self)

        self._dr_warm.setSingleShot(True)
        self._dr_warm.setInterval(1500)
        self._dr_warm.timeout.connect(self.warm_drawer)
        # numpy is imported by whatever first wants it (live audio, video frames): on this
        # thread, that was ~45ms in the middle of a track's first second. Done off it, early.
        QTimer.singleShot(2000, lambda: threading.Thread(target=MV._np, daemon=True,
                                                         name="numpy-import").start())

        self.market = MT.MarketTab(self, Field, wrap_rows)

    def _start_parts(self, args) -> None:
        """The crossfade's joined column, the up-next card, Last.fm, and the first run's page."""
        if not args.no_persist:
            RV.store.STORE = app_dir("config") / "review.json"

        self.joins = LJ.Joins(self)
        self.upnext_pop = UN.UpNext(self)
        self.lastfm = FM.Scrobbler(app_dir("config"), f"Mild Lyrics/{APP_VERSION}",
                                   live=not args.no_persist and not getattr(args, "fixture", None))

        self.lastfm.looks = self.may_look

        self.lastfm.changed.connect(self._lastfm_changed)
        self.lastfm.say.connect(self.toast)

        if not getattr(args, "fixture", None):
            self._ask_first_soon()

    def _start_sharing(self, args) -> None:
        """Other people and devices: Discord, listening along, the phone remote, paired devices."""
        self.presence = DP.Presence()
        self.covers = DP.Covers(MOTION_DIR / "discord.json", motion_url,
                                _apple_get, noconsole.run, APPLE_UA, MOTION_RULES)
        self.listen = LN.ListenAlong(self)
        self.listen.on_first = self._listen_first

        if not args.no_persist:
            self.listen.left_path = app_dir("config") / "listen-left.json"

            QTimer.singleShot(0, self.listen_resume)

            self.listen_door = LN.Door(self)

            self.listen_door.knocked.connect(self.listen_join)
            threading.Thread(target=LN.register_quietly, daemon=True).start()

        self._remote_show = False             # show the code once the room answers
        self.remote = RM.Remote(self)         # the phone remote; off until asked for

        self.remote.changed.connect(self._remote_changed)

        # Mild Connect: paired phones and computers share one player (connect/)
        CN._log[0] = lambda event, **kw: follow_log("connect", event, **kw)
        self.connect = CN.Connect(self, None if args.no_persist else app_dir("config") / "connect.json")

        self.connect.changed.connect(self._connect_changed)

        PL.VIRTUAL[CN.Connect.WHO] = (self.connect.reading, self.connect.command)

    def _start_singing_and_games(self) -> None:
        """What is played with a song: loops, takes, the pitch score, the game."""
        self.waves = SW.Waves(self.cache_dir() / "waves")

        self.waves.ready.connect(self.update)

        self.sleeper = ST.SleepTimer(self)

        self.sleeper.changed.connect(self._sleep_changed)

        self.looper = LL.Loop(self)           # line loop / A-B repeat; never saved

        self.looper.changed.connect(self.update)

        self.taker = TK.Recorder(self, self.take_folder)    # your singing over Sing's band, recorded

        self.taker.saved.connect(self.take_saved)
        self.taker.changed.connect(self.update)

        self.pitch = None                     # pitch_score.Run while Shift+K scores your singing
        self._pitch_timer = QTimer(self, interval=100, timeout=self.pitch_step)
        self.game = None                      # lyric_game.Run while a game is played
        self.game_best = LGM.Best(None if self.args.no_persist else app_dir("config") / "games.json")

    def _start_outside_the_window(self) -> None:
        """The lyrics outside this window: the desktop strip, the stream overlay, the status-bar
        feed, the tray."""
        self.strip = None                     # desktop_strip.Strip, made when first switched on

        QTimer.singleShot(0, self.apply_strip)

        self.overlay_page = OP.Overlay(self)  # served only while its setting is on

        QTimer.singleShot(0, self.apply_overlay)

        self.line_feed = None                 # the sung line for status bars (--pipe)

        if not self.args.no_persist and not getattr(self.args, "fixture", None):
            self.line_feed = LFD.Feed(self)

        self.tray_icon = TR.Tray(self, self.tray)

        QTimer.singleShot(0, self.tray_icon.apply)
        self.tray_icon.set_single(self.instances == "one")

    def _start_fonts(self) -> None:
        self.load_cached_fonts()
        if not self.resolve_font() or self._font_weights_due():
            threading.Thread(target=self._font_later, daemon=True).start()

    def _start_pictures(self) -> None:
        """Covers, still and animated, and the music video."""
        self.motion = MotionArt()

        self.motion.looked.connect(self.on_motion_look)
        self.motion.ready.connect(self.on_motion)

        self.art_cache = ArtCache()

        self.art_cache.loaded.connect(self.on_thumb)
        self.art_cache.lost.connect(lambda: self.view == "browse" and self.update())

        self.mv = MV.MusicVideo()

        self.mv.changed.connect(self.wake_frames)

        self.mv.now_fn = lambda: (self.clock.position(), self.clock.status == "Playing")
        self.mv.gpu = lambda: self.gl_canvas is not None and VGL.usable()
        MV.LOG[0] = VGL.LOG[0] = lambda ev, **kw: follow_log("video", ev, **kw)
        self.mv_finder = MV.Finder(app_dir("cache") / "home" / "videos.json")
        self.mv_store = MV.Store(app_dir("cache") / "videos")

        self.mv_store.ready.connect(self.on_mv_stored)
        self.mv_store.head.connect(self.on_mv_head)

    def _start_fetcher(self, args) -> None:
        """The fetcher, everything it reports, and the threads beside it."""
        self.net_check = SS.NetCheck()

        self.net_check.done.connect(self.on_net_seen)

        self.fetcher = Fetcher(args.port, args.split, args.split_threshold)
        self.fetcher.spotify_lookup = self.spotify_lookup
        self.fetcher.file_first = self.file_first
        # (the home page's own asks_words takes over once it is made)
        self.fetcher.asks = lambda: not self.held() and (self.home_offline == "off" or (
            self.net_seen and (self.home_offline != "on" or bool(self.home_offline_words))))
        self.fetcher.names = self.may_look
        self.fetcher.look_net = self.look_net
        self.fetcher.rooms = lambda: (saves.chosen(self.save_fetched_dir),)
        self.lay_ahead = LA.LayoutAhead(self)

        for signal, slot in (
                (self.fetcher.ready, self.on_fetched),
                (self.fetcher.ahead_ready, self.lay_ahead.want),
                (self.fetcher.ahead_ready, self.roman_ahead),
                (self.fetcher.roman_ahead_ready, self.on_roman_ahead),
                (self.fetcher.card_ready, self.on_card),
                (self.fetcher.beat_ready, self.on_beat),
                (self.fetcher.index_ready, self.on_index),
                (self.fetcher.caches_sized, self.update),
                (self.fetcher.caches_cleared, self.on_caches_cleared),
                (self.fetcher.index_progress, self.on_index_progress),
                (self.fetcher.genius_ready, self.on_genius),
                (self.fetcher.ne_roman_ready, self.on_ne_roman),
                (self.fetcher.apple_ready, self.on_apple_save),
                (self.fetcher.album_ready, self.on_album),
                (self.fetcher.source_trouble, self.on_source_trouble),
                (self.fetcher.people_met, self.on_people_met),
                (self.fetcher.artists_ready, self.on_artists),
                (self.fetcher.recents_ready, self.on_recents),
                (self.fetcher.catsearch_ready, self.on_catsearch),
                (self.fetcher.id_played, self.on_id_played),
                (self.fetcher.gsearch_ready, self.on_gsearch),
                (self.fetcher.gmatch_ready, self.on_gmatch),
                (self.fetcher.backfill_ready, self.on_backfill),
                (self.fetcher.backfill_progress, self.on_backfill_progress),
                (self.fetcher.queue_ready, self.on_queue),
                (self.fetcher.suggest_ready, self.on_suggest),
                (self.fetcher.discover_ready, self.on_discover)):
            signal.connect(slot)

        self.fetch_thread = threading.Thread(target=self.fetcher.run,
                                             name="lyrics-fetch", daemon=True)

        self.fetch_thread.start()
        threading.Thread(target=self.fetcher.serve, name="fetcher-chores",
                         daemon=True).start()
        threading.Thread(target=self._watch_device, name="lyrics-output",
                         daemon=True).start()
        threading.Thread(target=LS.sweep, daemon=True).start()

        self._sweeper = QTimer(self)        # and daily while open: Spicy's 30-day cap

        self._sweeper.setInterval(int(LS.SWEEP_EVERY * 1000) + 60_000)
        self._sweeper.timeout.connect(self.daily_sweep)
        self._sweeper.start()
        self.warm_spicy()

        self.gq_timer = QTimer(self)        # Genius is asked once the typing has stopped

        self.gq_timer.setSingleShot(True)
        self.gq_timer.setInterval(GENIUS_TYPED_MS)
        self.gq_timer.timeout.connect(self.ask_genius)

    def _start_link_and_pump(self, args) -> None:
        """The live link the editor pushes over, and the player's readings."""
        self.link = LiveLink(self)

        self.link.clear.connect(self.drop_live_lyric)
        self.link.seek.connect(lambda p: self.clock.seek(p))
        self.link.follow.connect(self.follow_editor)
        self.link.let_go.connect(self.unfollow_editor)

        self.pump = Pump(self.clock, pin_pause=lambda: self.resync, parent=self)

        self.pump.read.connect(self.on_reading)
        if not getattr(args, "fixture", None):  # a file shown alone: no player is read, not even before it loads
            self.pump.start()

        self.poll_timer = QTimer(self)

        self.poll_timer.timeout.connect(self.poll)
        self.poll_timer.start(POLL_MS)

    def _start_plugins(self) -> None:
        """Discord and the plugins, on clocks of their own: the frame's stops while the window
        is hidden, and they should not."""
        self.discord_timer = QTimer(self)

        self.discord_timer.timeout.connect(self.discord_tick)
        self.discord_timer.start(DISCORD_MS)

        PL.attach(self.plugin_state, self.toast, self.plugin_control,
                  self.fetcher.page_eval, self.plugin_lyrics)

        session.PLAYER_IDENT = LI.Identifier(self.cache_dir() / "player-ids.json", self.clean_video)
        session.PLAYER_IDENT.on = True                  # each plugin says per song whether to use it
        PL.hooks.PLAYER_ART = self.cache_dir() / "player-art"

        PL.start_all()

        self.plugin_timer = QTimer(self)

        self.plugin_timer.timeout.connect(PL.tick)
        self.plugin_timer.start(PLUGIN_MS)

    def _start_power(self) -> None:
        """What saving power and less motion ask of the rest."""
        self._saving = self.saving()

        self.apply_throttle()

        self.pump.every = self.sample_every()
        self.power_timer = QTimer(self)

        self.power_timer.timeout.connect(self.check_power)
        self.power_timer.start(int(PW.TTL * 1000))

        self.calm = self.calm_now()             # reduce_motion as it is now; read by every painter

    def _start_memory(self) -> None:
        """The chores that keep memory down, then the profile that says how far."""
        self._memory_timer = QTimer(self)

        self._memory_timer.timeout.connect(self.memory_chores)

        self._rest_timer = QTimer(self)         # rest_lyrics, once the lyrics are out of sight

        self._rest_timer.setSingleShot(True)
        self._rest_timer.timeout.connect(self.rest_lyrics)

        self._gc_timer = QTimer(self)

        self._gc_timer.timeout.connect(self.gc_chore)
        self._gc_timer.start(GC_CHECK_MS)
        self.apply_memory(first=True)

    def _start_frames(self) -> None:
        """The frame clock (frames.py), last: a frame may want anything above."""
        GC.SAMPLES = POPT.samples(self.gpu_msaa)      # before the canvas is made
        self._vsync_filter = _VsyncFilter(self)
        self._wake_filter = _WakeFilter(self)

        self.installEventFilter(self._wake_filter)

        self.frame_timer = QTimer(self)

        self.frame_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.frame_timer.setSingleShot(True)
        self.frame_timer.timeout.connect(self._frame)

        self._frame_due = mono()

        self.retune_frames()

    VIZ_DIV = 3

    VIZ_DIVS = {"bloom": 3, "tide": 3, "pulse": 2, "bars": 1,
                "lines": 1, "confetti": 2, "prism": 2,
                "halo": 1, "ncs": 1}

    VIZ_ALPHA = 124

    VIZ_SAT = 0.52

    VIZ_NEEDS = {"bloom": "pitch", "bars": "pitch", "pulse": "beats", "tide": "segs",
                 "lines": "pitch", "confetti": "beats", "prism": "beats",
                 "halo": "pitch", "ncs": "segs"}

    # ------------------------------------------------ playback controls
    # Settings ▸ Playback controls: shuffle · previous · play · next · repeat ·
    # like · up next · volume, in the now-playing panel, card or bar, or as a
    # pill at the bottom (TRANSPORT_PLACES). A button the player has no use for
    # is left out: shuffle and repeat where it does not say them (radio, Mild
    # Connect, macOS, a player without them), skips on a station.
    REPEAT_NEXT = {"off": "all", "all": "one", "one": "off"}

    CTL_HOLD = 2.5          # s a pressed shuffle or repeat shows its new state before the player says it

    LIKE_HOLD = 10.0        # the heart: Spotify's own copy of a like made over the web comes later

    # -------------------------------------------------------- browse painting
    ROW_PAD = 8.0

    # ---------------------------------------------------------------- review
    REV_INK = {"error": QColor(255, 104, 104),
               "warn": QColor(250, 190, 88),
               "note": QColor(132, 194, 255)}

    REV_RULES = ("auto", "learned", "sung", "hyphen", "off")

    REV_SEAM = QColor(112, 222, 192, 205)

    REV_SUNG = QColor(112, 222, 192)

    REV_KEEP = "correct the split"

    REVIEW_KEYS = ("↑↓ line", "→← open a repeat", "Enter play",
                   "Tab these tabs", "1 2 3 one weight (0 all)",
                   "A every line", "S split rule",
                   "K correct the split (Ctrl+K the file is right, ⇧K take it back)",
                   "I ignore this (⇧I every one saying the same, "
                   "Ctrl+⇧I all of its kind, Ctrl+I its whole weight)",
                   "U un-ignore", "F flag the line (⇧F remove a flag)",
                   "L language", "V mark as it plays",
                   "B beside the lyrics", "C copy", "Esc back")

    REVIEW_LOUD = 60

    # ---------------------------------------------------------- painting
    # What drawing the drawer leaves behind for the input handlers, found by
    # diffing the window before and after one; a kept picture puts it back.
    DRAWER_STATE = ("dr_hits", "dr_g", "dr_row_rects", "dr_rows_now",
                    "_dr_sel_rect", "dr_scroll_max", "_dr_index", "_dr_track",
                    "_dr_want", "dr_key_secs", "dr_scroll", "dr_kscroll",
                    "dr_nscroll", "dr_nscroll_max", "dr_nav_rect")

    # ------------------------------------------------------------ lyric video
    VIDEO_SIZES = ["1080p", "720p", "vertical", "square"]
