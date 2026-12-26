"""Home: the page itself, put together from the files beside this one."""

from __future__ import annotations

import pathlib

from PyQt6.QtCore import QPointF, QRectF, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QApplication

import local_player as LP
import stream_source as SS
from music import (
    credits as CR, downloads as DL, heard_store as HS, home_data as HD, library as LIB,
    local_identify as LI, play_log as PLG, radio as RDO,
)
from online import pasted_links as PLK
from sound import fx_control as FX, sing as SG
from system import chores as CH, memory_mode as MM
from music.file_care import FileCare
from home_pages import Pages
from music.offline_songs import Offline
from music.smart_playlists import SmartLists
from music.song_picks import Picks
from sound.sound_page import SoundPage
from .autoplay_queue import AutoplayQueue
from .common import _WordsBridge, same_key
from .drawing import Drawing
from .frame import Frame
from .input import Input
from .library import Library
from .mini import Mini
from .onboarding import Onboarding
from .online import Online
from .overlays import Overlays
from .playing import Playing
from .song_actions import SongActions


class Home(
        Library, Playing, AutoplayQueue, Online, SongActions, Drawing, Frame, Overlays, Onboarding,
        Mini, Input, Offline, Picks, SmartLists, FileCare, Pages, SoundPage):
    """State, chrome and input for the home page; pages come from Pages. `v` is the lyrics window."""

    def __init__(self, v) -> None:
        self.v = v

        self._init_sources(v)
        self._init_library(v)
        self._init_player(v)
        self._init_autoplay()
        self._init_downloads(v)
        self.init_offline()
        self.init_smart()
        self.init_picks()
        self._init_page(v)
        self._init_drawing()
        self.load_mirror()                      # Spotify's library as last seen, until it answers

    def made(self, what: str, key: tuple, make):
        """`make()`, worked out again only when `key` changes (common.same_key): a page is painted
        every frame. What comes back is the kept one: not to be changed. One is kept per `what`."""
        got = self._made.get(what)

        if got is None or not same_key(got[0], key):
            got = self._made[what] = (key, make())

        return got[1]

    def _init_sources(self, v) -> None:
        """The catalogues the pages read, each on workers of its own."""
        self.spot = HD.Spot(v.fetcher._ask, v.art_url_of)
        self.spot_q = HD.Spot(v.fetcher._ask, v.art_url_of)     # search only: never waits behind a page
        self.dz = SS.Deezer()
        self.dz_q = SS.Deezer()
        self.ups = SS.Deezer()          # upcoming releases: 2-6s first asks, kept off the pages' readers
        self.yt = SS.YouTube(v.clean_video)
        SS.Deezer.clean = staticmethod(v.clean_video)
        self.links = PLK.Links(v.clean_video, lambda: self.online and self.play_in() == "spotify")
        self.pending_link: str | None = None

        for src in (self.spot, self.spot_q, self.dz, self.dz_q, self.ups, self.yt, self.links):
            src.got.connect(self.on_got)

        self.spot.got.connect(self.on_spot)
        self.spot.did.connect(self.on_did)

    def _init_library(self, v) -> None:
        """What is kept here: likes and playlists, the play log, files, and lookups' answers."""
        self.library = LIB.Library(v.config_dir() / "library.json",
                                   write=not getattr(v.args, "no_persist", False))
        self.resolver = SS.Resolver(v.cache_dir() / "streams.json")
        self.log = PLG.PlayLog(v.config_dir() / "plays.jsonl",
                               write=not getattr(v.args, "no_persist", False))
        self.log.later = CH.soon
        self.log.fix = self.resolver.off_set
        self.tracker = PLG.Tracker(self.log)
        self.tracker.on_row = self.auto_heard
        self._names: dict = {}
        self._names_rev = -1
        self.faces = SS.Faces(v.cache_dir() / "home" / "artist-faces.json")
        SS.coming_soon.UPCOMING_FILE = v.cache_dir() / "home" / "upcoming.json"

        self.faces.done.connect(v.update)

        self.portraits = SS.Portraits(v.cache_dir() / "home" / "artist-portraits.json")

        self.portraits.done.connect(v.update)

        self.ties = SS.Links(v.cache_dir() / "home" / "artist-links.json")     # search's Connected row

        self.ties.done.connect(v.update)

        self.lyr_q = SS.LyricSearch()                   # Apple Music's search by lyrics

        self.lyr_q.done.connect(v.update)

        self.kinds = HD.Kinds(v.sources_dir(), v.cache_dir() / "kinds.json", v.quality_of)
        self.stations = RDO.Favourites(None if v.args.no_persist else v.config_dir() / "stations.json")
        self.credits_kept = CR.Kept(None if v.args.no_persist else v.cache_dir() / "home" / "credits.json")

        from music import cover_motion as CM

        self.motion = CM.CoverMotion(self)          # an album's moving cover (apple_album "motion")

        self.kinds.done.connect(v.update)
        QTimer.singleShot(8000, self.kinds.scan)
        v.fetcher.ahead_ready.connect(lambda *_: self.kinds.scan())    # fetch-ahead wrote a record

        self.lib = LP.LocalLibrary(v.cache_dir())

        self.lib.changed.connect(self.on_local)

        self.ident = LI.Identifier(v.cache_dir() / "local-ids.json", v.clean_video)
        self.ident.on = bool(v.home_identify)
        self.lib.overlay = self.ident.overlay
        self._relist = QTimer(singleShot=True, interval=500)     # answers land in runs during a walk

        self._relist.timeout.connect(self.on_identified)
        self.ident.found.connect(self.identified)

    def _init_player(self, v) -> None:
        """Mild Lyrics' own player: where its songs come from and how they sound."""
        self.player = v.local_player
        self.player.ident = self.ident
        self.player.art_dir = self.lib.art_dir

        self.player.changed.connect(v.update)
        self.player.changed.connect(v.ahead_soon)

        self._mended = None

        self.player.changed.connect(self.mend_saved)

        self.fx = FX.Fx(v, self.player)             # the Stereo Enhancer's settings, to the player
        self.player.resolver = self.resolver
        self.resolver.log = self.player._note       # "resolve" rows: how long each step took
        self.player.store = HS.Store(v.cache_dir() / "heard")
        self.player.store.log = self.player._note
        self.player.keep_cap = lambda: HS.cap_of(self.v.home_keep)
        self.player.ahead_n = lambda: int(round(self.v.home_ahead or 0))
        self.player.store.kept = lambda _vid: self.player.tell("sing-want")

        if SG.QObject is not None:
            self._init_sing(v)

        self.resolver.ready.connect(self.player.on_resolved)
        self.resolver.ready.connect(lambda *_a: v.update())
        self.resolver.ready.connect(lambda *_a: self.auto_want and QTimer.singleShot(0, self.autoplay_fill))
        self.resolver.found_spotify.connect(lambda _k: v.update())
        self.resolver.found_spotify.connect(lambda _k: v.ahead_soon())
        self.player.failed.connect(lambda why: self.say(f"Could not play it: {why}"))
        self.player.near_end.connect(self.autoplay_fill)
        self.player.near_end.connect(self.auto_smooth)

        self.loud = SS.Loudness(v.cache_dir() / "loudness.json")
        self.edges = None                       # smart_fade.Edges, made when smart crossfade is first chosen
        self._smooth_soon = QTimer(singleShot=True, interval=400)

        self._smooth_soon.timeout.connect(self.auto_smooth)
        self.loud.done.connect(self._smooth_soon.start)

        self.player.cover = lambda: self.v.home_cover
        self.player.file_of = self.file_for
        self.player.kept_any = self.kept_any
        self.player.level = lambda t: self.loud.get(t) if self.v.home_level else None
        self.measured = None                    # smart_fade.Edges of files' loudness: made when first needed
        self.player.measure = self.measure_loudness
        self.player.can_blend = lambda: not self.v.listen.binds()   # a room has one clock

        self.set_blend()
        self.player.ran_out.connect(self.autoplay_ran_out)

        self.player.can_grow = lambda: bool(self.v.home_autoplay) and not self.player.only and \
            self.v.listen.role != "hear"

    def _init_sing(self, v) -> None:
        """The voice taken out of a song, on workers of its own."""
        sing = self.player.sing = SG.Separator(v.cache_dir() / "sing")
        sing.log = self.player._note
        sing.allowed = lambda: MM.pick(self.v.memory) != "minimal"

        sing.ready.connect(self.player.sing_ready)
        sing.failed.connect(self.player.sing_failed)
        self.player.sing_said.connect(v.toast)
        QApplication.instance().aboutToQuit.connect(sing.close)
        QApplication.instance().aboutToQuit.connect(self.player.sing_close)
        QTimer.singleShot(0, self.set_sing)

    def _init_autoplay(self) -> None:
        """What autoplay remembers, and the connection check it waits on."""
        self.auto_want = False                  # sources still out: the run is made once they land
        self.auto_resume = False
        self.auto_rebuild = False               # two skips: autoplay's run is replaced once new picks land
        self.auto_redo = False                  # a run made in a hurry, sources still out: made again once they land
        self.auto_anchor = ""                   # the song autoplay follows: skips below count while it leads
        self.skipped_artists: dict[str, int] = {}
        self.auto_skips = 0                     # autoplay's songs skipped in a row
        self.auto_counted: set[str] = set()     # songs whose skip already counted under this anchor
        self.src_tally: dict[str, list[int]] = {}   # list (_src) -> [skips, heard] under this anchor
        self._auto_lists: dict[str, float] = {}     # the last fill's lists and weights, for follow.log
        self._auto_spare: list[str] = []            # ...and the left-out lists it fell back on
        self._auto_junk: list[str] = []             # ...the junk radios it left out (AP.junk)
        self._auto_hood: list[str] = []             # ...the rows whose radios made its neighbourhood (AP.hood)
        self._auto_past: tuple | None = None    # auto_past's answer and the log it was read from
        self._auto_theme: tuple[str, str] | None = None     # ...the anchor's theme (AP.theme_of)
        self._auto_ord = 0                      # autoplay songs numbered as they come, for auto_smooth
        self.net = SS.NetCheck()

        self.net.done.connect(self.on_net)

        self.net_down = False           # nothing online answered and no connection: waiting for one
        self._net_then = None           # what runs again once something can answer
        self._net_say = ("", "")        # (offline, given up) messages for it
        self._net_tries = 0
        self.net_ok = True              # the last connection check's answer (Home.offline)
        self._radio_want = None         # the song a queue is made from once its sources land (song_radio)
        self._net_watch = QTimer(singleShot=True)

        self._net_watch.timeout.connect(self.net_watch)
        self._net_watch.start(5000)

    def _init_downloads(self, v) -> None:
        """Songs saved as files, and the walk over the music folders."""
        self._here: tuple = (None, 0, {}, {})   # file_track's: (lib.tracks, its length, by names, by path)
        self.player.shuffle = bool(v.home_shuffle)
        self.player.repeat = v.home_repeat
        self.downloads = DL.Downloads(self.resolver, self.player.store, lambda: v.home_download_dir,
                                      v.fetcher.words_for_file, lambda: self.offline,
                                      lambda: v.home_cover,
                                      None if v.args.no_persist else v.config_dir() / "downloads-left.json")
        self.ident.made = lambda p: pathlib.Path(p).is_relative_to(self.downloads.folder())

        self.downloads.changed.connect(v.update)
        self.downloads.landed.connect(lambda _p: self._rescan.start())
        self.downloads.ended.connect(self.downloads_over)

        self._rescan = QTimer(singleShot=True, interval=1500)

        self._rescan.timeout.connect(self.lib.scan)
        QApplication.instance().aboutToQuit.connect(self.downloads.quit)
        QTimer.singleShot(4000, self.downloads.resume)      # what a closed app left, once it has settled

        self.lib.skip = self.left_out()

        self.lib.set_dirs(self.scan_dirs())

    def _init_page(self, v) -> None:
        """Which page shows, what it was given, and where the pointer is on it."""
        self.page, self.arg = "home", None
        self.stack: list[tuple] = []        # the pages Back returns to: (page, arg, scroll)
        self.from_lyrics = False            # opened from the lyrics view: Back ends there
        self.hits: list[tuple] = []         # what answers the mouse, made again each paint: (kind, payload, box)
        self.drops: list[tuple] = []        # ...and where a drag can land
        self.row_rects: list[tuple] = []    # ...and the song rows drawn: (row, box)
        self.hover = None
        self.mouse_pos = None
        self.press_at: QPointF | None = None
        self.pressed = None
        self.drag = None                    # an item being dragged to a target
        self.ctx = None                     # the open menu: {"x", "y", "item", "sub"}
        self.popover = False
        self._pop_rows: list[dict] = []     # the players it lists (Overlays.players)
        self._more_at = None                # where the menu of a page's ⋯ opens
        self._banner_off = False            # the "Spotify is not connected" banner closed
        self.note = None                    # (text, undo, until)
        self.filters: dict[str, str] = {}
        self.sorts: dict[str, str] = dict(x.split("=", 1) for x in str(v.home_sorts or "").split(";") if "=" in x)
        self.chart = "Global"
        self.stat_per = "Month"
        self.recap_span = ""                # the recap period's label; "" is the newest
        # Parts of a page that scroll on their own (a shelf sideways, the song page's lyrics and
        # sources down): (key, box, most it scrolls, "x" or "y"), made again each paint.
        self.scrollers: list[tuple] = []
        self.scroll_off: dict[str, float] = {}
        self.scroll_at: dict[str, float] = {}       # when each was last scrolled by hand (monotonic)
        self._under = None                  # the scroller the pointer is over, by key
        self._glides: dict[str, dict] = {}  # shelves sliding now (Parts.rail_glide)
        self._boxes: dict[str, tuple] = {}  # boxes easing now: key -> (where to, how fast) (Parts.box_glide)
        self._page_wheel_at = 0.0           # the page's own last wheel turn (monotonic)
        self.side_scroll = 0.0              # the sidebar's list, scrolled this far ...
        self._side_max = 0.0                # ...of this much ...
        self._side_box: QRectF | None = None    # ...in this box
        self._meter_at = 0.0                # the Sound page's stereo image, last drawn
        self.search_tab = "Top results"
        self._s_songs: list[dict] = []      # the songs a search shows ...
        self._s_top: dict | None = None     # ...and its top result
        self.sel = -1                       # which of them the arrow keys are on
        self.pl_edit = False
        self.pl_order: dict[str, list] = {}
        self.liked: set[str] = set()                # Spotify's liked uris
        self.sp_liked: list[dict] = []
        self.ob_step = 0 if v.sends_told == "setup" or (not v.home_onboarded and v.first_run) else None
        self.ob_at, self.ob_server = 0.0, True      # see ob_seen
        self.ob_pct = 0.0
        self.src_show: dict = {}            # song -> (source, label) its page shows, to compare
        self._song_shown: list = []         # the lines the Song page shows (a click's index is into these)
        self._song_spicy = False            # whether they came through the Spicy Lyrics API
        self._seek_when = None              # (song, seconds, give up at): seek once it plays
        self._recs: dict[str, list] = {}
        self._recs_note: dict[str, str] = {}
        self._recs_at: dict[str, float] = {}
        self._typed_at = 0.0                # monotonic, the last letter typed in the search box
        self._q_timer = QTimer(singleShot=True, interval=150)

        self._q_timer.timeout.connect(self.run_search)

        self._q_asked = ""
        self.lyr_files: list[dict] | None = None
        self.pending: tuple | None = None   # (data key, shuffle) to play here once it lands
        self.words: dict[str, dict | None] = {}     # what was looked up for a page, by its key; None: on its way
        self._mixes: dict[str, dict] = {}       # your own mixes, as put together this session
        self._mix_asked: dict[str, float] = {}  # when each mix was first asked for
        self._soon_asked = -1e9                 # when Out soon last asked for its artists (monotonic)
        self._out_asked: set[str] = set()       # albums whose release moment was looked for
        self._cast_look = None                  # the look for speakers going on (Files.cast_pick)
        self._wb = _WordsBridge()
        self.words_ready = self._wb.done

        self.words_ready.connect(self.on_words)

    def _init_drawing(self) -> None:
        """What is kept from one frame to the next, and the mini player's column."""
        self.u = 1.0                        # real pixels to a design pixel
        self.bp = "L"                       # how wide the window is: L, M, S or XS
        self.content = QRectF()
        self._hit_clip: QRectF | None = None    # the box of the part being drawn, while it scrolls
        self._faces: dict = {}              # fonts and what was measured with them (Drawing.face)
        self._made: dict[str, tuple] = {}   # made()'s
        self.got_rev = 0                    # catalogue answers so far (on_got)
        self._tints: dict = {}              # cover url -> its own colour (art_tint)
        self._logos: dict = {}              # artists' names as pictures (artist_logo)
        self._wash_key = None
        self._wash_pm: QPixmap | None = None
        self.mini = False
        self.mini_win = None
        self._mini_was = None               # the big window was full screen when it opened
        self.mhits: list[tuple] = []
        self.mini_y = 0.0                   # the mini player's lyric column: scrolled this far down
        self.mini_goal = 0.0                # ...gliding to here
        self.mini_hold = 0.0                # until when a hand scroll holds the column
        self.mini_act: dict = {}            # id(line) -> 0..1, how much it is the sung line
        self._mini_t = 0.0                  # last frame, for frame-rate-free easing
        self._mini_doc: tuple = (None, 0, 0)    # (lyric, its length, width) the column was laid out for
        self._mini_h: dict = {}             # measured line heights
        self.mini_art = QRectF()            # where its cover was last drawn
        self._mini_cover: tuple = (None, None)      # (the animated cover's frame and size, it at that size)
