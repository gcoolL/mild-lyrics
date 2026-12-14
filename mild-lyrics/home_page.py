"""The 1.2.0 home page: library, search, pages, the local player, stats and
setup, painted by hand (pages in home_pages.py). Notes:
docs/notes/mild-lyrics/home_page.md."""
from __future__ import annotations

import colorsys
import hashlib
import math
import pathlib
import os
import re
import threading
import time

from PyQt6.QtCore import QObject, QPoint, QPointF, QRect, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter,
                         QPainterPath, QPen, QPixmap, QRadialGradient)
from PyQt6.QtWidgets import QApplication, QWidget

import heard_store as HS
import seek_wave as SW
import sing as SG
import desktop_strip as DS
import home_data as HD
import home_icons as IC
import autoplay as AP
import library as LIB
import local_identify as LI
import local_player as LP
import memory_mode as MM
import noconsole
import pasted_links as PLK
import play_log as PLG
import stream_source as SS
import credits as CR
import radio as RDO
import overlay_page as OP
import fx_control as FX
from home_pages import NO_DIRS, Pages, credit_names
import sound_page as SP
from sound_page import SoundPage

W_ = QFont.Weight
NET_POLL = 10.0       # s between connection checks while offline
NET_WATCH = 60.0      # s between them while connected, with Offline on auto
NET_RETRY = 35.0      # s: connected but the sources failed; asked again after their FAIL_WAIT...
NET_RETRIES = 3       # ...this many times, then given up on
INK = QColor(234, 234, 234)
DARK = QColor(20, 20, 25)
PINK = QColor(246, 179, 174)
RED = QColor(180, 50, 45)
BASE = QColor(27, 20, 32)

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
    "home_mini_adlibs": True, "home_main": "Spotify", "home_chart": "Global",
    "home_sorts": "",                   # "local=artist;playlist=-ms": each list's header sort (Home.by_sort)
    "home_offline": "auto",             # Home.offline: auto follows the connection check
    "home_keep": HS.DEFAULT,            # heard_store's cap: streamed songs kept once heard
    "home_level": False,                # LocalPlayer.level: loud songs turned down to one level
    "home_cover": "single",             # LocalPlayer.cover: a streamed song's single cover, or its album's
    "home_seek_wave": True,             # the seek bar as the song's waveform (seek_wave), for songs on disk
    "home_guests": "ask",               # listen along: off, ask or add a listener's suggested song
    "home_fade": "off", "home_gapless": False,     # LocalPlayer.fade_s / .gapless
    "home_space": "off",                # LocalPlayer.space: headphone sound (gapless_player.SPACES)
    "home_sing": False, "home_sing_vocal": 0,      # sing: the vocal turned down to this percent
    "home_overlay": False,              # overlay_page: the sung line as a local web page
    "home_overlay_look": "window", "home_overlay_lines": "line + next", "home_overlay_at": "bottom",
    "home_overlay_size": 1.0, "home_overlay_card": True,
    "home_pitch_ease": "normal",        # pitch_score.EASE: how near the note counts as on it
    "home_strip": False, "home_strip_size": "medium", "home_strip_at": "bottom",    # desktop_strip
    "home_strip_xy": "", "home_strip_lock": False,  # where it was dragged to; clicks pass through it all
    "home_strip_back": "off", "home_strip_glow": "normal",     # desktop_strip.BACKS, .GLOWS
    "home_mini_box": "",                # "x,y,w,h": where the mini player was last moved and sized to
}
KEEP = HS.SIZES
COVERS = ("single", "album")
FADES = ["off", "smart", "2 s", "4 s", "6 s", "8 s", "12 s"]
SPACES = ["off", "crossfeed", "spatial"]     # gapless_player.SPACES, not imported at start
PLAY_IN = ["auto", "Spotify", "Mild Lyrics"]
OFFLINE = ["auto", "on", "off"]
MAIN_PLAYERS = ["Spotify", "Mild Lyrics", "Another player"]   # which banner the home page may show
CHARTS = ["Global", "Viral 50", "Your country"]
NP_MODES = ["toolbar", "card", "bar"]
MODES = [("history", "Your listening"), ("song", "This song"), ("fresh", "Something new")]
TOP_NAV = [("home", "Home", "home"), ("queue", "Queue", "queue"), ("charts", "Charts", "chart"),
           ("stations", "Radio", "radio")]
LIB_NAV = [("recent", "Recently played", "clock"), ("songs", "Songs", "music"),
           ("artists", "Artists", "user"), ("albums", "Albums", "disc"),
           ("playlists", "Playlists", "list"), ("lyrics", "Saved lyrics", "mic"),
           ("local", "On this computer", "folder"), ("stats", "Your stats", "pie"),
           ("sound", "Sound", "eq")]
# The sidebar's buttons that can be hidden (Home stays), and the playlists under them: home_side_<key>.
SIDE_KEYS = [k for k, _l, _i in TOP_NAV + LIB_NAV if k != "home"] + ["playlists_list"]
DEFAULTS.update({f"home_side_{k}": True for k in SIDE_KEYS})
DEFAULTS.update(FX.DEFAULTS)            # the Stereo Enhancer's (fx_control)
KIND_LABEL = {"w": "Word-by-word", "l": "Line", "r": "Romanised", "n": "No lyrics"}


def clean(values: dict) -> dict:
    """Saved settings, each the type its default is."""
    out = {}
    for k, d in DEFAULTS.items():
        v = values.get(k, d)
        try:
            if isinstance(d, bool):
                v = bool(v)
            elif isinstance(d, int):
                v = max(7, min(90, int(v))) if k == "home_look" else int(v)
            elif isinstance(d, (dict, list)):   # the Stereo Enhancer's settings, rules and songs
                v = type(d)(v) if isinstance(v, type(d)) else type(d)(d)
            else:
                v = str(v if v is not None else d)
        except (TypeError, ValueError):
            v = d
        out[k] = v
    if out["home_np"] not in NP_MODES:
        out["home_np"] = "toolbar"
    if out["home_mode"] not in dict(MODES):
        out["home_mode"] = "history"
    if out["home_repeat"] not in ("off", "all", "one"):
        out["home_repeat"] = "off"
    if out["home_play_in"] not in PLAY_IN:
        out["home_play_in"] = "auto"
    if out["home_guests"] not in ("off", "ask", "add"):
        out["home_guests"] = "ask"
    if out["home_fade"] not in FADES:
        out["home_fade"] = "off"
    try:
        out["home_sing_vocal"] = max(0, min(100, int(round(float(out["home_sing_vocal"])))))
    except (TypeError, ValueError):
        out["home_sing_vocal"] = 0
    if out["home_strip_size"] not in DS.SIZES:
        out["home_strip_size"] = "medium"
    if out["home_strip_at"] not in DS.PLACES:
        out["home_strip_at"] = "bottom"
    if out["home_strip_back"] not in DS.BACKS:
        out["home_strip_back"] = "off"
    if out["home_strip_glow"] not in DS.GLOWS:
        out["home_strip_glow"] = "normal"
    if DS.parse_xy(out["home_strip_xy"]) is None:
        out["home_strip_xy"] = ""
    for k, ok in (("home_overlay_look", OP.LOOKS), ("home_overlay_lines", OP.LINES),
                  ("home_overlay_at", OP.PLACES)):
        if out[k] not in ok:
            out[k] = DEFAULTS[k]
    if out["home_pitch_ease"] not in ("easy", "normal", "strict"):
        out["home_pitch_ease"] = "normal"
    try:
        out["home_overlay_size"] = max(0.4, min(3.0, float(out["home_overlay_size"])))
    except (TypeError, ValueError):
        out["home_overlay_size"] = 1.0
    if out["home_offline"] not in OFFLINE:
        out["home_offline"] = "auto"
    if out["home_cover"] not in COVERS:
        out["home_cover"] = "single"
    if out["home_keep"] not in KEEP:
        out["home_keep"] = HS.DEFAULT
    if out["home_main"] not in MAIN_PLAYERS:
        out["home_main"] = "Spotify"
    if out["home_chart"] not in CHARTS:
        out["home_chart"] = "Global"
    return out


def _kept(t: dict) -> bool:
    """A queued song autoplay never drops, replaces or reorders: queued by hand, or played already."""
    return not t.get("_auto") or bool(t.get("_reached"))


def out_now(rows: list) -> list:
    """Rows without a pre-release's songs that are not out yet."""
    return [r for r in rows or [] if not r.get("locked")]


def tid_of(uri: str) -> str:
    return (uri or "").split(":")[-1] if (uri or "").startswith("spotify:track:") else ""


def shade(c: QColor, light: float, sat: float | None = None) -> QColor:
    h, l_, s = colorsys.rgb_to_hls(c.redF(), c.greenF(), c.blueF())
    s = s if sat is None else max(s, sat)
    r, g, b = colorsys.hls_to_rgb(h, light, min(1.0, s))
    return QColor(int(r * 255), int(g * 255), int(b * 255))


def fmt_ms(ms: float) -> str:
    s = int(round((ms or 0) / 1000))
    return f"{s // 60}:{s % 60:02d}" if s else ""


class Home(Pages, SoundPage):
    """State, chrome and input for the home page; pages come from Pages."""

    def __init__(self, v) -> None:
        self.v = v
        self.spot = HD.Spot(v.fetcher._ask, v.art_url_of)
        self.spot_q = HD.Spot(v.fetcher._ask, v.art_url_of)     # search only: never waits behind a page
        self.dz = SS.Deezer()
        self.dz_q = SS.Deezer()
        self.ups = SS.Deezer()          # upcoming releases: 2-6s first asks, kept off the pages' readers
        self.yt = SS.YouTube(v.clean_video)
        # Parts of a page that scroll on their own (a shelf sideways, the song page's lyrics and
        # sources down): (key, box, most it scrolls, "x" or "y"), made again each paint.
        self.scrollers: list[tuple] = []
        self.scroll_off: dict[str, float] = {}
        self.scroll_at: dict[str, float] = {}       # when each was last scrolled by hand (monotonic)
        self.mouse_pos = None
        self._under = None                          # the scroller the pointer is over, by key
        self.links = PLK.Links(v.clean_video, lambda: self.online and self.play_in() == "spotify")
        self.pending_link: str | None = None
        for src in (self.spot, self.spot_q, self.dz, self.dz_q, self.ups, self.yt, self.links):
            src.got.connect(self.on_got)
        self.spot.got.connect(self.on_spot)
        self.spot.did.connect(self.on_did)
        self.library = LIB.Library(v.config_dir() / "library.json",
                                   write=not getattr(v.args, "no_persist", False))
        self.resolver = SS.Resolver(v.cache_dir() / "streams.json")
        self.log = PLG.PlayLog(v.config_dir() / "plays.jsonl",
                               write=not getattr(v.args, "no_persist", False))
        self.tracker = PLG.Tracker(self.log)
        self.tracker.on_row = self.auto_heard
        self._names: dict = {}
        self._names_rev = -1
        self.faces = SS.Faces(v.cache_dir() / "home" / "artist-faces.json")
        SS.UPCOMING_FILE = v.cache_dir() / "home" / "upcoming.json"
        self.faces.done.connect(v.update)
        self.ties = SS.Links(v.cache_dir() / "home" / "artist-links.json")     # search's Connected row
        self.ties.done.connect(v.update)
        self.lyr_q = SS.LyricSearch()                   # Apple Music's search by lyrics
        self.lyr_q.done.connect(v.update)
        self.kinds = HD.Kinds(v.sources_dir(), v.cache_dir() / "kinds.json", v.quality_of)
        self.stations = RDO.Favourites(None if v.args.no_persist else v.config_dir() / "stations.json")
        self.credits_kept = CR.Kept(None if v.args.no_persist else v.cache_dir() / "home" / "credits.json")
        import cover_motion as CM
        self.motion = CM.CoverMotion(self)          # an album's moving cover (apple_album "motion")
        self._tints: dict = {}                      # cover url -> its own colour (art_tint)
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
        self.player = v.local_player
        self.player.ident = self.ident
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
        self.player.store.kept = lambda _vid: self.player.tell("sing-want")
        if SG.QObject is not None:
            self.player.sing = SG.Separator(v.cache_dir() / "sing")
            self.player.sing.log = self.player._note
            self.player.sing.allowed = lambda: MM.pick(self.v.memory) != "minimal"
            self.player.sing.ready.connect(self.player.sing_ready)
            self.player.sing.failed.connect(self.player.sing_failed)
            self.player.sing_said.connect(v.toast)
            QApplication.instance().aboutToQuit.connect(self.player.sing.close)
            QApplication.instance().aboutToQuit.connect(self.player.sing_close)
            QTimer.singleShot(0, self.set_sing)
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
        self.player.level = lambda t: self.loud.get(t) if self.v.home_level else None
        self.measured = None                    # smart_fade.Edges of files' loudness: made when first needed
        self.player.measure = self.measure_loudness
        self.player.can_blend = lambda: not self.v.listen.binds()   # a room has one clock
        self.set_blend()
        self.player.ran_out.connect(self.autoplay_ran_out)
        self.player.can_grow = lambda: bool(self.v.home_autoplay) and self.v.listen.role != "hear"
        self.auto_want = False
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
        self._auto_ord = 0                      # autoplay songs numbered as they come, for auto_smooth
        self.net = SS.NetCheck()
        self.net.done.connect(self.on_net)
        self.net_down = False           # nothing online answered and no connection: waiting for one
        self._net_then = None           # what runs again once something can answer
        self._net_say = ("", "")        # (offline, given up) messages for it
        self._net_tries = 0
        self.net_ok = True              # the last connection check's answer (Home.offline)
        self._net_watch = QTimer()
        self._net_watch.setSingleShot(True)
        self._net_watch.timeout.connect(self.net_watch)
        self._net_watch.start(5000)
        self._here: tuple = (None, 0, {})   # (lib.tracks, its length, (title, artist) -> track)
        self.src_show: dict = {}        # song -> (source, label) its page shows, to compare
        self._song_shown: list = []     # the lines the Song page shows (a click's index is into these)
        self._song_spicy = False        # whether they came through the Spicy Lyrics API
        self._seek_when = None          # (song, seconds, give up at): seek once it plays
        self.player.shuffle = bool(v.home_shuffle)
        self.player.repeat = v.home_repeat
        self.lib.set_dirs(self.local_dirs())
        self.page, self.arg = "home", None
        self.stack: list[tuple] = []
        self.hits: list[tuple] = []
        self.hover = None
        self.press_at: QPointF | None = None
        self.pressed = None
        self.drag = None                    # an item being dragged to a target
        self.ctx = None                     # {"x", "y", "item", "sub"}
        self.popover = False
        self.note = None                    # (text, undo, until)
        self.filters: dict[str, str] = {}
        self.sorts: dict[str, str] = dict(x.split("=", 1) for x in str(v.home_sorts or "").split(";") if "=" in x)
        self.chart = "Global"
        self.stat_per = "Month"
        self.recap_span = ""                # the recap period's label; "" is the newest
        self.search_tab = "Top results"
        self.sel = -1
        self.pl_edit = False
        self.pl_order: dict[str, list] = {}
        self.liked: set[str] = set()                # Spotify's liked uris
        self.sp_liked: list[dict] = []
        self.ob_step = 0 if (not v.home_onboarded and v.first_run) else None
        self.ob_pct = 0.0
        self.mini = False
        self.mini_win = None
        self.mhits: list[tuple] = []
        self.mini_y = 0.0                           # the mini player's lyric column: scrolled this far down
        self.mini_goal = 0.0                        # ...gliding to here
        self.mini_hold = 0.0                        # until when a hand scroll holds the column
        self.mini_act: dict = {}                    # id(line) -> 0..1, how much it is the sung line
        self._mini_t = 0.0                          # last frame, for frame-rate-free easing
        self._mini_doc = None                       # (lyric, width) the column was laid out for
        self._mini_h: dict = {}                     # measured line heights
        self._mini_was = None
        self.drops: list[tuple] = []
        self.u = 1.0
        self.bp = "L"
        self.content = QRectF()
        self._wash_key = None
        self._wash_pm: QPixmap | None = None
        self._fonts: dict = {}
        self._fms: dict = {}
        self._recs: dict[str, list] = {}
        self._recs_note: dict[str, str] = {}
        self._recs_at: dict[str, float] = {}
        self._q_timer = QTimer()
        self._q_timer.setSingleShot(True)
        self._q_timer.setInterval(150)
        self._q_timer.timeout.connect(self.run_search)
        self._q_asked = ""
        self.lyr_files: list[dict] | None = None
        self.pending: tuple | None = None       # (data key, shuffle) to play here once it lands
        self.words: dict[str, dict | None] = {}
        self._mixes: dict[str, dict] = {}       # your own mixes, as put together this session
        self._mix_asked: dict[str, float] = {}  # when each mix was first asked for
        self._wb = _WordsBridge()
        self.words_ready = self._wb.done
        self.words_ready.connect(self.on_words)

    # ================================================================ data
        self.load_mirror()                      # Spotify's library as last seen, until it answers
    def local_dirs(self) -> list[str]:
        """The chosen folders; ~/Music until any are chosen, none once all are removed."""
        got = [d for d in str(self.v.home_local_dirs or "").split("\n") if d.strip()]
        if not got and self.v.home_local_dirs != NO_DIRS:
            music = pathlib.Path.home() / "Music"
            got = [str(music)] if music.is_dir() else []
        return got

    @property
    def online(self) -> bool:
        """Spotify's page answers: its catalogue and the library are there."""
        return self.v.fetcher.cdp is not None

    @property
    def cat(self):
        """The catalogue pages and charts come from: Spotify's, else Deezer's."""
        return self.spot if self.online else self.dz

    @property
    def cat_q(self):
        """Search: Deezer's (Apple-ordered), Spotify or not, unless songs are set to play in Spotify.
        Deliberately independent of Spotify (2026-10-22)."""
        return self.spot_q if self.online and self.v.home_play_in == "Spotify" else self.dz_q

    def src(self, uri: str):
        return self.dz if (uri or "").startswith("deezer:") else self.spot

    def search_src(self, q: str):
        """What the search box asks: a pasted link is read as that link, anything else searched."""
        return self.links if PLK.find(q) else self.cat_q

    def play_link(self, text: str) -> None:
        """Play what a pasted link is (see pasted_links); the answer lands in on_got."""
        self.pending_link = text
        got = self.links.found(text)
        if got is not None:
            self.on_got("search:" + text, got)
        else:
            self.links.lookup(text)

    def played_link(self, got) -> None:
        text = self.pending_link or ""
        link = PLK.find(text)
        self.pending_link = None
        name = PLK.NAMES.get((got or {}).get("service") or (link.service if link else ""), "")
        what = f"{name} link" if link and link.kind != "id" else "id"
        if got and got.get("choices"):          # a bare number more than one service has: let them pick
            self.v.open_browse("home")
            self.go("search")
            self.v.bq_field.set_text(text)
            self.search_changed()
            self.v.toast("that id is a song on more than one service — pick which")
            return
        top = (got or {}).get("top_item")
        if not got or got.get("error") or not top:
            self.v.toast(f"couldn’t read that {what}" + (f": {got['error']}" if got and got.get("error") else ""))
            return
        if top.get("kind") != "track" and not top.get("tracks") and not top.get("uri"):
            self.v.toast(f"nothing playable behind that {what}")
            return
        self.play(top, got.get("tracks") if top.get("kind") == "track" else None)
        self.v.toast(f"playing {top.get('name') or 'it'}" + (f" — {top['sub']}" if top.get("sub") else "")
                     + (f" (from {name})" if name else ""))

    def play_in(self) -> str:
        """Which player a song picked here goes to: "spotify" or "mild"."""
        want = self.v.home_play_in
        if want == "Mild Lyrics":
            return "mild"
        if want == "Spotify":
            return "spotify"
        if self.v.home_main == "Mild Lyrics" or self.player.active:
            return "mild"                   # (or something is playing here now)
        return "spotify" if self.online else "mild"

    def shelf_chart(self) -> str:
        """The chart the Top songs shelf shows (Settings ▸ Home); without Spotify, Deezer's and Shazam's."""
        return self.v.home_chart if self.v.home_chart in CHARTS else "Global"

    def spotify_search(self, q: str) -> list[dict]:
        """Spotify's in-app search, from a resolver thread; [] while Spotify is away."""
        if not self.online:
            return []
        import json as _json
        got = self.v.fetcher._ask(HD.JS_SEARCH_FAST % _json.dumps(q)) or {}
        return got.get("tracks") or []

    def opened(self) -> None:
        """The page came up: ask for what it shows, if it has gone stale."""
        s = self.spot
        self._mixes.clear()
        self._mix_asked.clear()
        if self.online:
            s.liked()
            s.shelf("playlists")
        self.cat.feed()
        self.log.load()
        if self.v.home_shelf_charts:
            self.cat.chart(self.shelf_chart())
        self.want_page()
        self.build_recs()

    def want_page(self) -> None:
        pg, arg = self.page, self.arg
        s = self.src((arg or {}).get("uri", "")) if pg in ("playlist", "album", "artist", "artist_top") else self.cat
        if pg == "queue":
            self.v.fetcher.request_queue()
        elif pg == "charts":
            s.chart(self.filters.get("charts", self.shelf_chart()))
        elif pg in ("artists", "albums"):
            self.spot.shelf(pg)
        elif pg == "playlists":
            self.spot.shelf("playlists")
        elif pg == "playlist" and arg:
            s.playlist(arg.get("uri", ""))
        elif pg == "album" and arg:
            s.album(arg.get("uri", ""))
        elif pg in ("artist", "artist_top") and arg:
            s.artist(arg.get("uri", ""))
        elif pg == "song" and arg:
            for a in (arg.get("artists") or [])[:1]:
                if a.get("uri"):
                    self.src(a["uri"]).artist(a["uri"])
        elif pg in ("local", "recent", "songs") and not self.lib.scanned_at and not self.lib.scanning:
            self.lib.scan()
        elif pg == "lyrics":
            self.lyr_files = None

    MIRRORED = ("liked", "playlists", "albums", "artists")

    def on_spot(self, key: str, val) -> None:
        """Spotify's library answers are kept, so it stays browsable while Spotify is away."""
        if val is None:
            return
        if key in self.MIRRORED:
            self.library.mirror(key, val)
        elif key.startswith("pl:") and any(x.get("uri") == key[3:] for x in self.spot.get("playlists") or []):
            self.library.mirror(key, val)
        if key == "liked" and isinstance(val, list):
            self.sp_liked = [dict(r, kind="track") for r in val]
            self.liked = {r["uri"] for r in val if r.get("uri")}
            self.flush_pending()

    def load_mirror(self) -> None:
        """Spotify's library as it was last seen, shown until Spotify answers again."""
        for key, val in (self.library.d.get("mirror") or {}).items():
            if key not in self.spot.data:
                self.spot.data[key] = (-1e9, val)
        if self.spot.get("liked"):
            self.on_spot("liked", self.spot.get("liked"))

    @property
    def liked_rows(self) -> list[dict]:
        """Liked songs: Mild Lyrics' own, then Spotify's that are not among them."""
        mine = self.library.liked()
        have = {LIB.song_key(x) for x in mine}
        gone = {u for u, on in self.library.pending().items() if not on}
        return list(mine) + [r for r in self.sp_liked if LIB.song_key(r) not in have
                             and r.get("uri") not in gone]

    def is_liked(self, item: dict) -> bool:
        uri = item.get("uri") or ""
        if self.library.is_liked(item):
            return True
        return uri in self.liked and self.library.pending().get(uri) is not False

    def flush_pending(self) -> None:
        """Likes and unlikes made while Spotify was away, told to it now it answers."""
        if not self.online:
            return
        for uri, on in list(self.library.pending().items()):
            self.spot.like(uri, on)
            (self.liked.add if on else self.liked.discard)(uri)
            if not on:
                self.sp_liked = [r for r in self.sp_liked if r.get("uri") != uri]
            self.library.told(uri)

    def on_got(self, key: str, val) -> None:
        if self.pending_link is not None and key == "search:" + self.pending_link:
            self.played_link(val)
        if self._single_wait and key.startswith("album:"):
            self.single_landed(key, val)
        if key.startswith(("radio:", "search:", "artist:", "top:", "related:")) and self.auto_want:
            QTimer.singleShot(0, self.autoplay_fill)
        if key.startswith(("radio:", "search:", "artist:", "top:", "related:")) \
                and getattr(self, "_radio_want", None):
            want, self._radio_want = self._radio_want, None
            QTimer.singleShot(0, lambda: self.song_radio(want))
        if key.startswith(("artist:", "search:")) or key in ("feed", "liked"):
            self._recs_at.clear()
        if key == "country" and self.page == "charts":
            self.spot.chart(self.filters.get("charts", "Global"))
        if self.pending and self.pending[0].startswith("mix:"):
            data = self.pl_data(self.pending[0][4:])
            if data and data.get("tracks"):
                shuffle = self.pending[1]
                self.pending = None
                self.play_stream(data["tracks"][0], data["tracks"], shuffle)
        if self.pending and key == self.pending[0] and isinstance(val, dict):
            _key, shuffle = self.pending
            self.pending = None
            rows = [dict(t, kind="track") for t in val.get("tracks") or []]
            if rows:
                self.play_stream(rows[0], rows, shuffle)
        if self.v.view == "browse":
            self.build_recs()
            self.v.update()

    def on_did(self, tag: str, val) -> None:
        if val is True or (tag == "pl_create" and val):
            if tag.startswith(("pl_add:", "pl_remove:", "pl_move:")):
                self.spot.drop("pl:" + tag.split(":", 1)[1])
                self.want_page()
            if tag == "pl_create":
                self.spot.drop("playlists")
                self.spot.shelf("playlists")
            if tag in ("queue_add", "queue_next", "queue_clear"):
                self.v.fetcher.request_queue()
            return
        self.say("Spotify would not do that" + (f": {str(val)[:80]}" if val else ""))
        if tag.startswith(("like:", "unlike:")):
            self.say("Saved in Mild Lyrics; Spotify would not take it" + (f": {str(val)[:60]}" if val else ""))
            self.spot.drop("liked")
            self.spot.liked(keep=0)

    def on_words(self, key: str, got) -> None:
        if key.startswith("editor|"):
            self.launch_editor(got)
            return
        self.words[key] = got
        self.v.update()

    def mend_saved(self) -> None:
        """The playing song's catalogue cover, onto liked and playlist copies saved with YouTube's."""
        t = self.player.current
        if not t:
            return
        was = (LIB.song_key(t), t.get("art", ""))
        if was == self._mended:
            return
        self._mended = was
        if self.library.mend(t, SS.youtube_art):
            self.v.update()

    def on_local(self) -> None:
        if self.ident.on:
            self.ident.walk(self.lib.tracks)
        self.v.update()

    def set_identify(self, on: bool) -> None:
        """Settings ▸ Home ▸ Identify songs: files shown, played and fetched for as the song they are."""
        self.ident.on = bool(on)
        if on:
            self.ident.walk(self.lib.tracks)
        else:
            self.ident.stop_walk()
        self.on_identified()

    def identified(self, path: str) -> None:
        cur = self.player.current or {}
        if cur.get("path") == path and self.player.active:
            self.on_identified()                  # the song playing: at once, its Spotify id looked for
            t = self.player.seen(cur)
            if t is not cur and self.resolver is not None and not t.get("spotify"):
                self.resolver.look_spotify(t, now=True)
        elif not self._relist.isActive():
            self._relist.start()

    def on_identified(self) -> None:
        self.lib.relist()
        self.v.update()

    def kind_of(self, item: dict) -> str | None:
        """'w' word-by-word, 'l' line, 'r' romanised, 'n' none -- or None if not known here."""
        if "_k" in item:
            return item["_k"]
        if item.get("_track") is not None:
            got = self.track_kind(item["_track"])
            if got:
                return got
        tid = tid_of(item.get("uri", "")) or item.get("tid") or self.tid_by_name(item)
        if not tid:
            return None
        got = self.kinds.get(tid)
        if got:
            return got
        s = self.v.index.by_id.get(tid)
        if s is None:
            return None
        return "r" if s.get("roman") else "w" if s.get("synced") else "l"

    def track_kind(self, t: dict) -> str | None:
        """A local-player song's kind, under either id fetch-ahead and the load keep it by (local_ahead)."""
        import lyric_sources as LS
        key = LP._key(t.get("title", ""), t.get("artist", ""))
        sid = self.resolver.spotify_of(t) or LS.spotify_id_known(key) or ""
        return self.kinds.get(sid) or self.kinds.get(t.get("tid") or key)

    def tid_by_name(self, item: dict) -> str:
        """A catalogue row's track id (a Deezer row has none) by its name: the playing
        song's, else the one the play log heard it as."""
        key = (AP.title_of(item), AP.artist_of(item))
        if not key[0]:
            return ""
        meta = self.v.clock.meta or {}
        if self.v.clock.tid and key == (AP.title_of(meta), AP.artist_of(meta)):
            return self.v.clock.tid
        if self._names_rev != self.log.rev:
            self._names = {(AP.title_of(r), AP.artist_of(r)): r["tid"] for r in self.log.load() if r.get("tid")}
            self._names_rev = self.log.rev
        return self._names.get(key, "")

    # ============================================================ actions
    def go(self, page: str, arg=None, push: bool = True) -> None:
        if push and page in ("home", "search") or page in [k for k, _l, _i in TOP_NAV + LIB_NAV]:
            self.from_lyrics = False
        if push and (page, arg) != (self.page, self.arg):
            self.stack.append((self.page, self.arg, self.v.browse_scroll_target))
            del self.stack[:-40]
        self.page, self.arg = page, arg
        self.ctx, self.popover, self.sel, self.pl_edit = None, False, -1, False
        self.v.browse_tab = "search" if page == "search" else "home"
        self.v.browse_scroll = self.v.browse_scroll_target = 0.0
        self.want_page()
        self.v.update()

    def back(self) -> bool:
        if not self.stack:
            if getattr(self, "from_lyrics", False):
                self.from_lyrics = False
                self.v.close_browse()
                return True
            return False
        page, arg, scroll = self.stack.pop()
        self.go(page, arg, push=False)
        self.v.browse_scroll = self.v.browse_scroll_target = scroll
        return True

    def toggle_queue(self) -> None:
        """The queue button: the queue, or from the queue back to where it was opened from."""
        if self.page != "queue" or not self.back():
            self.go("queue")

    def say(self, text: str, undo=None) -> None:
        self.note = (text, undo, time.monotonic() + 5.0)
        self.v.update()

    def can_play(self) -> bool:
        return not self.v.listen.holds("play")

    def play(self, item: dict, context: list | None = None, ctx_uri: str = "") -> None:
        """Play a card or a row, in whichever player it belongs to."""
        if not self.can_play():
            self.say("Listening along: the host picks the songs")
            return
        if item.get("locked"):
            self.say(f"“{item.get('name', '')}” is not out yet")
            return
        k = item.get("kind")
        if k == "local":
            self.play_here(item, context or [item])
            return
        uri = item.get("uri") or ""
        if not uri:
            if self.likeable(item) or item.get("tracks"):    # known only by name, or a pasted link's: stream it
                self.play_here(item, context)
            return
        if self.play_in() == "mild" or uri.startswith(("deezer:", "mild:", "youtube:", "genre:")) or uri == "liked" \
                or (self.offline and (self.here_track(item) is not None or not self.online)):
            self.play_here(item, context)       # (offline: the file, where Spotify has no say)
            return
        self.release_pin_for("spotify")
        if self.player.active:
            self.player.stand_down()
        if ctx_uri and k == "track":
            self.v.fetcher.request_play_in(ctx_uri, uri)
        else:
            self.v.fetcher.request_play(uri)
        self.v.skip_at = time.monotonic()

    @staticmethod
    def stream_of(item: dict) -> dict:
        """A song as the local player's track: a file stays a file, anything else streams."""
        if item.get("_track"):
            return item["_track"]
        if item.get("path"):
            return {"path": item["path"], "title": item.get("title") or item.get("name", ""),
                    "artist": item.get("artist") or item.get("sub", ""), "album": item.get("album", ""),
                    "art": item.get("art", ""), "ms": item.get("ms") or 0, "tid": item.get("tid", "")}
        uri = item.get("uri") or ""
        return {"stream": True, "title": item.get("song") or item.get("name", ""),
                "artist": item.get("song_by") or item.get("sub", ""),
                "album": item.get("album", ""), "art": item.get("art", ""), "ms": item.get("ms") or 0,
                "spotify": uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else "", "uri": uri,
                "yt": item.get("yt", ""), "isrc": item.get("isrc", ""), **({"heard": True} if item.get("heard") else {}),
                **({"pressing": True} if item.get("pressing") and item.get("isrc") else {})}

    def play_here(self, item: dict, context: list | None = None, shuffle: bool = False) -> None:
        """Play a song, an album, a playlist or an artist in Mild Lyrics' own player."""
        k = item.get("kind")
        if k in ("track", "local", "song"):
            if self.offline and self.here_track(item) is None:
                self.say("You're offline, and that isn't on this computer")
                return
            rows = [r for r in (context or []) if r.get("kind") in ("track", "local", "song")] or [item]
            self.play_stream(item, rows, shuffle)
            return
        if item.get("tracks"):
            rows = out_now(item["tracks"])
            if not rows:
                self.say(f"Nothing on {item.get('name', 'it')} is out yet")
                return
            self.play_stream(rows[0], rows, shuffle)
            return
        uri = item.get("uri") or ""
        if uri.startswith("mild:") or uri == "liked":
            data = self.pl_data(uri) if uri != "liked" else {"tracks": self.liked_rows}
            rows = (data or {}).get("tracks")
            if rows:
                self.play_stream(rows[0], rows, shuffle)
            elif data is None and uri.startswith("mild:mix:"):
                self.pending = ("mix:" + uri, shuffle)
                self.say(f"Putting {item.get('name', 'it')} together…")
            else:
                self.say("Nothing in it to play yet")
            return
        src = self.src(uri)
        key = {"album": "album:", "artist": "artist:", "playlist": "pl:"}.get(k, "") + uri
        got = src.get(key)
        if got and got.get("tracks"):
            rows = [dict(t, kind="track") for t in out_now(got["tracks"])]
            if not rows:
                self.say(f"Nothing on {item.get('name', 'it')} is out yet")
                return
            self.play_stream(rows[0], rows, shuffle)
            return
        if self.offline:
            self.say(f"You're offline: {item.get('name', 'that')} opens once you're back online")
            return
        self.pending = (key, shuffle)
        getattr(src, {"album": "album", "artist": "artist", "playlist": "playlist"}.get(k, "album"))(uri)
        self.say(f"Getting {item.get('name', 'it')} ready…")

    def play_stream(self, item: dict, rows: list, shuffle: bool = False) -> None:
        rows = [r for r in rows if r is item or not r.get("locked")]    # a pre-release's songs not out yet
        cn = getattr(self.v, "connect", None)
        if cn is not None and cn.reading() is not None:
            others = [r for r in rows if r is not item]
            if shuffle:
                __import__("random").shuffle(others)
        if cn is not None and cn.reading() is not None and cn.play_there(
                item, [item] + others if shuffle else rows):
            return                          # Mild Connect: another device plays, the song changes there
        if self.offline:                    # what is on this computer, as its files
            pairs = [(r, t) for r in rows if (t := self.here_track(r)) is not None]
            if not pairs:
                self.say("You're offline, and that isn't on this computer")
                return
            at = next((n for n, (r, _t) in enumerate(pairs) if r is item), 0)
            rows = [dict(r, _track=t) for r, t in pairs]
            item = rows[at]
        self.release_pin_for("mild")
        tracks = [self.stream_of(r) for r in rows]
        i = next((n for n, r in enumerate(rows) if r is item), None)
        if i is None:
            i = next((n for n, r in enumerate(rows) if LIB.song_key(r) == LIB.song_key(item)), 0)
        was = self.player.shuffle
        if shuffle:
            self.player.shuffle = True
        self.player.remember = getattr(self.v.listen, "role", "") != "hear"
        ok = self.player.play(tracks, i)
        self.player.shuffle = was
        if not ok:
            self.say("Qt Multimedia is not available, so songs cannot play here")
            return
        QTimer.singleShot(0, self.autoplay_fill)          # autoplay's songs queued now, not near the end
        if self.online:
            self.pause_spotify()
        self.say(f"Playing {item.get('name', '')} in Mild Lyrics")

    # ------------------------------------------------------------ autoplay
    def autoplay_fill(self) -> None:
        """Keep about AP.AHEAD songs like the one you chose queued after Mild Lyrics' own queue.

        Follows the anchor (the last song chosen by hand) and autoplay's songs heard since it,
        never skipped ones; candidates from auto_candidates, ranked by autoplay.pick. Waits while
        an ask is on its way so the sources fuse; when_online waits for a connection. On a rebuild
        (auto_rebuild) the old run stays until new picks replace it, and stays if none come. A run made
        at once (the queue ran out) while a source was still out is made again when it lands (auto_redo)."""
        pl = self.player
        if not self.v.home_autoplay or not pl.queue or self.v.listen.role == "hear" or self.offline:
            self.auto_want = False              # (listening along: the sharer picks every song)
            return
        urgent = pl.ended or pl.wants_next
        if self.auto_redo and not urgent:
            # the hurried run went without the lists still out (Deezer's, which tells a small artist:
            # "We Own the Night" then played YouTube's padding, Dua Lipa; 2026-12-05): made again with them
            self.auto_rebuild = True
        queued = len(pl.queue) - pl.idx - 1
        hand = [t for t in pl.queue[pl.idx + 1:] if _kept(t)]
        ahead = len(hand) if self.auto_rebuild else queued
        if ahead >= AP.TOP_UP_BELOW and not urgent:
            self.auto_want = False
            return
        if hand and len(hand) >= AP.TOP_UP_BELOW:
            self.auto_want = False
            return
        anchor, _ok = self.auto_seeds()
        akey = LIB.song_key(anchor) if anchor else ""
        if akey != self.auto_anchor:                # a new song chosen: its skips start over
            self.auto_anchor, self.skipped_artists, self.auto_skips = akey, {}, 0
            self.auto_counted, self.src_tally = set(), {}
        liked = {AP.title_of(x) + "|" + AP.artist_of(x) for x in self.liked_rows}
        song = lambda r: AP.title_of(r) + "|" + AP.artist_of(r)
        # Liked songs are what you want to hear again: only this queue and the last few plays keep them out
        heard_titles = {k for t in pl.queue for k in AP.keys(t)}      # the whole run: nothing twice
        heard_titles |= {k for i, r in enumerate(self.log.recent(80))
                         if i < AP.LIKED_REST or song(r) not in liked for k in AP.keys(r)}
        heard_songs = {song(r) for r in self.log.recent(300)} - liked
        used = lambda t: bool(AP.keys(t) & heard_titles) or f"{AP.title_of(t)}|{AP.artist_of(t)}" in heard_songs
        cands, waiting, failed = self.auto_candidates(drop=used)
        if waiting and not urgent:
            self.auto_want = True                   # the rest lands within seconds: fuse them all
            return
        redo = self.auto_redo
        self.auto_redo = bool(waiting and urgent)   # going now, without what is still out
        if not cands:
            self.auto_want = waiting
            if self.auto_rebuild and queued > ahead:
                self.auto_rebuild = waiting         # nothing new: the old run plays on
            elif failed and not waiting:
                self.when_online(self.autoplay_fill, "You're offline: autoplay carries on once you're back online",
                                 "Autoplay found no songs: the song sources are not answering")
            elif not waiting and queued == 0:
                self.say("Autoplay found no songs like this one")
            return
        self.auto_want = self.auto_redo             # a hurried run: the lists still out call again when they land
        self._net_tries = 0
        banned = self.banned_keys()
        tops = self.log.top_artists(int(self.v.home_look or 30), 20)
        most = max([n for _a, n in tops] or [1])
        fav = {AP.norm(a): n / most for a, n in tops}
        want = max(0, AP.AHEAD - ahead)
        got = AP.pick(cands, want, (anchor or {}).get("artist", ""), heard_titles, heard_songs, banned, liked, fav,
                      wbw=self.kind_of, prefer_wbw=bool(self.v.home_prefer_wbw),
                      skipped_artists=self.skipped_artists)
        if not got:
            self.auto_rebuild = False
            return
        new = [dict(self.stream_of(t), _auto=True, _hop=t.get("_hop", 1),
                    **({"_src": t["_src"]} if t.get("_src") else {})) for t in got]
        by = {}
        for t in got:
            by[t.get("_src", "")] = by.get(t.get("_src", ""), 0) + 1
        self._auto_note("autoplay-fill", anchor=akey, rebuild=bool(self.auto_rebuild), ahead=ahead,
                        hurried=self.auto_redo, redo=redo,
                        got=len(got), by=by, lists=self._auto_lists, spare=self._auto_spare,
                        tally={k: v for k, v in self.src_tally.items() if any(v)})
        if self.auto_rebuild:
            self.auto_rebuild = False
            pl.replace_after(hand + new)
        else:
            pl.enqueue(new)
        self.auto_smooth()
        if self.auto_resume or pl.ended:
            self.auto_resume = False
            pl.resume_after_end()

    def auto_smooth(self) -> None:
        """Autoplay's songs still to come, reordered so none comes in much quieter than the song
        before it (AP.smooth, loudness from self.loud); songs queued by hand never move."""
        pl = self.player
        if not pl.queue or self.v.listen.role == "hear":
            return
        q, out, prev, i = pl.queue, [], pl.current, pl.idx + 1
        for t in q[i:]:
            if t.get("_auto") and "_ord" not in t:      # pick's order, so each pass starts from it
                self._auto_ord += 1
                t["_ord"] = self._auto_ord
        while i < len(q):
            j = i
            while j < len(q) and not _kept(q[j]):
                j += 1
            if j == i:
                prev = q[i]
                out.append(prev)
                i += 1
                continue
            out += AP.smooth(prev, sorted(q[i:j], key=lambda t: t["_ord"]), self.loud.get)
            prev, i = out[-1], j
        if any(a is not b for a, b in zip(out, q[pl.idx + 1:])):
            pl.replace_after(out)

    def auto_seeds(self) -> tuple[dict | None, list[dict]]:
        """(anchor, heard): the last song chosen by hand at or before the one playing, and up to two
        of autoplay's songs after it that were listened to and came from the anchor's own lists
        (AP.SEED_HOPS), so the run never wanders off it. A skipped song never seeds."""
        pl = self.player
        q = pl.queue[:pl.idx + 1] or pl.queue[-1:]
        at = next((i for i in range(len(q) - 1, -1, -1) if not q[i].get("_auto")), 0)
        if not q:
            return None, []
        near = [t for t in q[at + 1:] if t.get("_heard") and t.get("_hop", AP.SEED_HOPS + 1) <= AP.SEED_HOPS
                and AP.src_net(self.src_tally, t.get("_src", "")) < AP.SRC_SOUR]
        return q[at], near[::-1][:2]

    def auto_heard(self, row: dict) -> None:
        """An autoplay song ended (the tracker's row). A skip counts against its artist and drops
        the artist's other queued picks; two skips in a row make the rest again from the anchor."""
        pl = self.player
        if not row.get("auto") or not pl.active or not self.v.home_autoplay:
            return
        if pl.last_step < 0:
            return                              # left by Previous: not a skip, and the queue stays
        once = AP.title_of(row) + "|" + AP.artist_of(row)
        src = self._src_of(row)
        if not row.get("skip"):
            self.auto_skips = 0
            if src and "heard|" + once not in self.auto_counted:
                self.auto_counted.add("heard|" + once)
                self.src_tally.setdefault(src, [0, 0])[1] += 1
            return
        if once in self.auto_counted:
            return                              # skipped again after going back: counted already
        self.auto_counted.add(once)
        if src:
            self.src_tally.setdefault(src, [0, 0])[0] += 1
            self._auto_note("autoplay-skip", song=once[:60], src=src, net=AP.src_net(self.src_tally, src))
        who = AP.artist_of(row)
        self.skipped_artists[who] = self.skipped_artists.get(who, 0) + 1
        self.auto_skips += 1
        after = pl.queue[pl.idx + 1:]
        if self.auto_skips >= 2:
            self.auto_skips = 0
            keep = [t for t in after if _kept(t)]          # songs queued by hand or played already never move
            if len(keep) < AP.TOP_UP_BELOW:
                # the run is made again, but held until its replacement lands: emptied first, a
                # refill that found nothing left the queue empty (2026-10-28)
                self.auto_rebuild = True
                QTimer.singleShot(0, self.autoplay_fill)
                return
        else:
            keep = [t for t in after if _kept(t) or AP.artist_of(t) != who]
        if len(keep) != len(after):
            pl.replace_after(keep)
            QTimer.singleShot(0, self.autoplay_fill)

    def _src_of(self, row: dict) -> str:
        """The list an autoplay song the tracker wrote a row for came from (its queue item's _src)."""
        pl, want = self.player, AP.norm(row.get("title", ""))
        for i in range(pl.idx, max(-1, pl.idx - 20), -1):        # Next presses run ahead of the rows
            t = pl.queue[i] if 0 <= i < len(pl.queue) else None
            if t is not None and t.get("_auto") and AP.title_of(t) == want:
                return t.get("_src", "")
        return ""

    def _auto_note(self, ev: str, **kw) -> None:
        log = getattr(self.player, "log", None)
        if log is not None:
            try:
                log(ev, **kw)
            except Exception:                    # noqa: BLE001
                pass

    def auto_candidates(self, seeds: list | None = None, drop=None) -> tuple[list, bool, bool]:
        """(candidate songs, best first; whether more are on their way; whether an ask failed).
        Seeded by `seeds` (player tracks), else auto_seeds. YouTube Music's song radio for each seed,
        Spotify's when it answers, Deezer's artist radio for the first, fused by rank (AP.fuse, which
        leaves out what `drop` says); related artists' top songs only when those are too few.
        Each song carries `_hop`: 1 from the first seed's lists, 2 from a later seed's, and `_src`:
        the list it came from. Skips of a list's songs past those heard through halve its weight
        (AP.SRC_HALF) and leave it out at AP.SRC_OUT: the skips say which radio was off. Left-out
        lists come back as spares only when the rest cannot fill a run, so skipping never ends it.
        For a small artist (AP.SMALL_FANS) YouTube's rows outside its circle (AP.circle) sink to AP.FAR_W
        and its related artists' top songs always join: its radio was others' hits (So Good, 2026-12-05)."""
        if seeds is None:
            anchor, heard = self.auto_seeds()
            seeds = [anchor] + heard if anchor else []
        lists, weights, names, state = [], [], [], {"waiting": False, "failed": False}
        spare: list[tuple[list, float, str]] = []      # lists left out at AP.SRC_OUT
        self._auto_lists, self._auto_spare = {}, []

        def need(src, key: str, ask):
            got = src.get(key)
            if got is None:
                if src.failed(key):
                    state["failed"] = True
                else:
                    ask()
                    state["waiting"] = True
            return got

        # A small anchor artist's circle (AP.SMALL_FANS): its YouTube radios' rows by anyone else go
        # in a list of their own at AP.FAR_W, so songs like it lead and the padding comes last.
        near, a0 = None, None
        if seeds:
            a0, wait, fail = self.dz_artist_of(seeds[0])
            state["waiting"] |= wait
            state["failed"] |= fail
            if a0 is not None and 0 < (a0.get("fans") or 0) < AP.SMALL_FANS:     # 0: not counted (a credit)
                u0 = a0["uri"]
                r0 = need(self.dz, "radio:" + u0, lambda: self.dz.radio(u0))
                g0 = self.dz.get("artist:" + u0) or need(self.dz, "related:" + u0, lambda: self.dz.related(u0))
                if r0 is not None and g0 is not None:
                    near = AP.circle(a0.get("name", ""), r0.get("tracks") or [], g0.get("related") or [])

        def add(tracks: list, w: float, name: str, leave: str = "", hop: int = 1) -> int | None:
            if near is not None and name.startswith("yt:") and not name.endswith("~far"):
                far = [x for x in tracks if AP.artist_of(x) not in near]
                tracks = [x for x in tracks if AP.artist_of(x) in near]
                add(far, w * AP.FAR_W, name + "~far", leave, hop)
            net = AP.src_net(self.src_tally, name)
            w *= AP.SRC_HALF ** net
            self._auto_lists[name] = 0.0 if net >= AP.SRC_OUT else round(w, 3)
            tracks = [dict(x, kind="track", _hop=hop) for x in tracks if not leave or x.get("uri") != leave]
            if tracks and net < AP.SRC_OUT:
                lists.append(tracks)
                weights.append(w)
                names.append(name)
                return len(lists) - 1
            if tracks:
                spare.append((tracks, w, name))
            return None

        own = None                                      # where the anchor's YouTube Music radio is in lists
        for n, t in enumerate(seeds[:3]):
            w = 1.0 if n == 0 else 0.5                  # the anchor leads; songs heard since widen it
            vid = self.resolver.yt_of(t)
            if vid:
                got = need(self.yt, "radio:youtube:" + vid, lambda: self.yt.radio(vid))
                if got is not None:
                    at = add(got.get("tracks") or [], w, "yt:" + vid, hop=1 + (n > 0))
                    own = at if n == 0 else own
            elif n == 0 and t.get("stream") and self.resolver.key(t) in self.resolver.busy:
                state["waiting"] = True                 # its upload is still being found: the radio follows
            sid = self.resolver.spotify_of(t) if t.get("stream") else t.get("spotify", "")
            if self.online and sid and n < 2:
                got = need(self.spot, "radio:spotify:track:" + sid,
                           lambda: self.spot.radio("spotify:track:" + sid))
                if got is not None:
                    add(got.get("tracks") or [], w, "sp:" + sid, "spotify:track:" + sid, 1 + (n > 0))
        if seeds:
            a = a0
            if a is not None:
                uri = a["uri"]
                r = need(self.dz, "radio:" + uri, lambda: self.dz.radio(uri))
                if r is not None:
                    add(r.get("tracks") or [], 0.5, "dz:" + uri)
                    if near is None and own is not None and AP.stray(lists[own], r.get("tracks") or []):
                        weights[own] = min(weights[own], AP.STRAY_W)    # its music video's radio stands in
                        self._auto_lists[names[own]] = round(weights[own], 3)
                        a0 = seeds[0]
                        title, who = a0.get("title") or a0.get("name") or "", a0.get("artist") or a0.get("sub") or ""
                        mv = need(self.yt, f"mv:{title}|{who}", lambda: self.yt.video_of(title, who))
                        mvid = (mv or {}).get("vid") or ""
                        if mvid and mvid != self.resolver.yt_of(a0):
                            got = need(self.yt, "radio:youtube:" + mvid, lambda: self.yt.radio(mvid))
                            if got is not None:
                                add(got.get("tracks") or [], 1.0, "yt:" + mvid)
                if (near is not None or len(AP.fuse(lists)) < AP.AHEAD) and not state["waiting"]:
                    # one ask each for the related list and their top songs, not a whole artist page;
                    # a small artist's always: its circle is what its radios lack (2026-12-05)
                    ag = self.dz.get("artist:" + uri) or need(self.dz, "related:" + uri, lambda: self.dz.related(uri))
                    for ra in ((ag or {}).get("related") or [])[:6]:
                        ru = ra["uri"]
                        rg = self.dz.get("artist:" + ru) or need(self.dz, "top:" + ru, lambda: self.dz.top(ru))
                        if rg is not None:
                            add((rg.get("tracks") or [])[:4], 0.5 if near is not None else 0.25, "dz-top:" + ru)
        out = AP.fuse(lists, weights, drop=drop, names=names)
        if spare and len(out) < AP.AHEAD and not state["waiting"]:
            # every list soured: their songs not yet played carry on after the live ones (2026-11-29)
            self._auto_spare = [n for _t, _w, n in spare]
            out = AP.fuse(lists + [t for t, _w, _n in spare], weights + [w for _t, w, _n in spare],
                          drop=drop, names=names + self._auto_spare)
        return out, state["waiting"], state["failed"]

    def dz_artist_of(self, t: dict) -> tuple[dict | None, bool, bool]:
        """(Deezer artist, still asking, an ask failed) for a song: the first of its credited
        artists Deezer knows by that name (of namesakes, the one its copy of the song credits),
        else that copy's artist. Names in order, waiting on each: "Men" once took Of Mice & Men."""
        names = [a.get("name", "") for a in t.get("artists") or [] if isinstance(a, dict)]
        names = [n for n in names + credit_names(t.get("artist") or t.get("sub") or "") if n]
        title = t.get("title") or t.get("name") or ""
        failed = False
        for who in dict.fromkeys(names):
            found = self.dz.found(who)
            if found is None:
                if self.dz.failed("search:" + who):
                    failed = True
                    continue
                self.dz.lookup(who)
                return None, True, failed
            a = SS.best_artist(found.get("artists") or [], who)     # not "NF!" for NF
            if a is not None:
                same = {x.get("uri") for x in found.get("artists") or []
                        if SS.norm(x.get("name", "")) == SS.norm(who)}
                if len(same) > 1 and title:         # namesakes: the song's own copy says which one
                    q = f"{title} {who}"
                    song = self.dz.found(q)
                    if song is None and not self.dz.failed("search:" + q):
                        self.dz.lookup(q)
                        return None, True, failed
                    for x in (song or {}).get("tracks") or []:
                        by = (x.get("artists") or [{}])[0]
                        if SS.norm(x.get("name", "")) == SS.norm(title) and by.get("uri") in same:
                            return {"name": by.get("name", ""), "uri": by["uri"]}, False, False
                return a, False, False
        if title and names:
            q = f"{title} {names[0]}"
            found = self.dz.found(q)
            if found is None:
                if self.dz.failed("search:" + q):
                    return None, False, True
                self.dz.lookup(q)
                return None, True, failed
            for x in found.get("tracks") or []:
                if SS.norm(x.get("name", "")) == SS.norm(title) and (x.get("artists") or [{}])[0].get("uri"):
                    a = x["artists"][0]
                    return {"name": a.get("name", ""), "uri": a["uri"]}, False, False
        return None, False, failed

    def autoplay_ran_out(self) -> None:
        if self.v.home_autoplay:
            self.auto_resume = True
            self.autoplay_fill()

    # ------------------------------------------------------------ nothing online answered
    def when_online(self, then, offline: str, gave_up: str) -> None:
        """Nothing online answered: see whether there is a connection at all. Offline, say
        so and run `then` once it is back; connected, the sources failed, so try again a
        few times. Never a queue made out of nothing."""
        self._net_then, self._net_say = then, (offline, gave_up)
        self.net.ask()

    @property
    def offline(self) -> bool:
        """Offline mode: songs on this computer only, and nothing asked of the network for
        them. Auto while the connection check finds no connection."""
        mode = self.v.home_offline
        return mode == "on" or (mode == "auto" and not self.net_ok)

    def net_watch(self) -> None:
        """The connection check behind Offline's auto: every NET_POLL while down, NET_WATCH up."""
        if self.v.home_offline == "auto":
            self.net.ask()
        self._net_watch.start(int((NET_POLL if not self.net_ok else NET_WATCH) * 1000))

    def here_track(self, row: dict) -> dict | None:
        """The file on this computer a song row is, or has the same title and artist as."""
        t = row.get("_track")
        if t is not None and t.get("path"):
            return t
        tracks = self.lib.tracks
        if self._here[0] is not tracks or self._here[1] != len(tracks):
            idx = {}
            for t in tracks:
                if t.get("path"):
                    idx.setdefault((SS.norm(t.get("title", "")), SS.norm(t.get("artist", ""))), t)
            self._here = (tracks, len(tracks), idx)
        path = row.get("path")
        if path:
            got = next((t for t in self._here[2].values() if t.get("path") == path), None)
            return got or {"path": path, "title": row.get("title") or row.get("name", ""),
                           "artist": row.get("artist") or row.get("sub", ""), "album": row.get("album", ""),
                           "art": row.get("art", ""), "ms": row.get("ms") or 0}
        title = SS.norm(row.get("title") or row.get("song") or row.get("name", ""))
        by = row.get("artist") or row.get("song_by") or row.get("sub", "")
        idx = self._here[2]
        for a in [by] + [x for x in re.split(r",|&| x | feat\.? ", by) if x.strip()]:
            got = idx.get((title, SS.norm(a)))
            if got is not None and os.path.isfile(got["path"]):     # a file since moved or converted: not here
                return got
        return None

    def here_isrc(self, isrc: str, length: float = 0.0) -> dict | None:
        """The file on this computer that is this recording by its ISRC (its tag, or the song
        Identify songs found), and as long as `length` to DURATION_SLACK when one is given."""
        isrc = (isrc or "").upper()
        if not isrc:
            return None
        for t in self.lib.tracks:
            if t.get("path") and (t.get("isrc") or "").upper() == isrc and (
                    not length or not t.get("ms") or abs(t["ms"] / 1000.0 - length) <= SS.DURATION_SLACK) \
                    and os.path.isfile(t["path"]):
                return t
        return None

    def on_net(self, up: bool) -> None:
        if up != self.net_ok:
            self.net_ok = up
            if self.v.home_offline == "auto":
                self._net_watch.start(int((NET_POLL if not up else NET_WATCH) * 1000))
                self.v.update()
        then = self._net_then
        if then is None:
            self.net_down = False
            return
        if not up:
            if not self.net_down:
                self.net_down = True
                self.say(self._net_say[0])
                self.v.update()
            QTimer.singleShot(int(NET_POLL * 1000), self.net.ask)
            return
        self._net_then = None
        if self.net_down:                                    # back online: ask everything again
            self.net_down = False
            self._net_tries = 0
            self.spot.fails.clear()
            self.dz.fails.clear()
            self.yt.fails.clear()
            self.v.update()
            then()
            return
        self._net_tries += 1
        if self._net_tries > NET_RETRIES:
            self._net_tries = 0
            self.say(self._net_say[1])
            return
        if self._net_tries == 1:
            self.say("The song sources are not answering: trying again shortly")
        QTimer.singleShot(int(NET_RETRY * 1000), then)

    # ------------------------------------------------------------ lyrics, copied
    def copy_menu(self, line: str, gpos) -> None:
        from PyQt6.QtWidgets import QApplication, QMenu
        menu = QMenu(self.v)
        one = menu.addAction("Copy line")
        every = menu.addAction("Copy all lyrics")
        chosen = menu.exec(gpos)
        if chosen is one:
            QApplication.clipboard().setText(line)
            self.say("Line copied")
        elif chosen is every:
            self.copy_lyrics(self._song_shown)

    def copy_lyrics(self, lines: list) -> None:
        from PyQt6.QtWidgets import QApplication
        text = "\n".join((("  " if ln.get("background") else "") + (ln.get("text") or "").strip())
                          for ln in lines if (ln.get("text") or "").strip())
        QApplication.clipboard().setText(text)
        self.say("Lyrics copied")

    # ------------------------------------------------------------ song radio
    def song_radio(self, item: dict) -> None:
        """Make a queue from this song: it, then songs like it, in place of the queue there was.

        In Spotify, Spotify's own song radio (the mix its "Go to song radio" plays), from
        the song. In Mild Lyrics' player, the song and autoplay's picks seeded by it."""
        if not self.can_play():
            self.say("Listening along: the host picks the songs")
            return
        seed = self.stream_of(item)
        sid = seed.get("spotify") or ""
        here = self.player.active and self.is_playing(item)     # playing in Mild Lyrics: it stays here
        name = item.get("name", "it")
        again = (lambda: self.song_radio(item), f"You're offline: the queue from {name} is made once you're back online",
                 f"No queue from {name}: the song sources are not answering")
        if self.play_in() == "spotify" and self.online and sid and not here:
            got = self.spot.get("radio:spotify:track:" + sid)
            if got is None and self.spot.failed("radio:spotify:track:" + sid):
                self._radio_want = None
                self.when_online(*again)
                return
            if got is None:
                self.spot.radio("spotify:track:" + sid)
                self._radio_want = item
                self.say(f"Making a queue from {item.get('name', 'it')}…")
                return
            self._radio_want = None
            self.release_pin_for("spotify")
            was_here = self.player.active
            if was_here:
                self.player.stand_down()
            if self.is_playing(item) and not was_here:
                # already playing in Spotify: the radio carries on from where it is, not from 0:00
                self.v.fetcher.request_play_in(got["uri"], "spotify:track:" + sid,
                                               int((self.v.song_position() + 0.25) * 1000))
            else:
                self.v.fetcher.request_play_in(got["uri"], "spotify:track:" + sid)
            self.say(f"Playing a queue made from {item.get('name', 'it')}")
            return
        cands, waiting, failed = self.auto_candidates([seed])
        if waiting:                                      # every source in before the queue is made
            self._radio_want = item
            self.say(f"Making a queue from {item.get('name', 'it')}…")
            return
        self._radio_want = None
        if not cands:
            if failed:
                self.when_online(*again)
            else:
                self.say("No songs like this one were found")
            return
        self._net_tries = 0
        banned = self.banned_keys()
        picks = AP.pick(cands, AP.AHEAD, seed.get("artist", ""), {AP.norm(seed.get("title", ""))}, set(),
                        banned, {AP.title_of(x) + "|" + AP.artist_of(x) for x in self.liked_rows}, {},
                        wbw=self.kind_of, prefer_wbw=bool(self.v.home_prefer_wbw))
        pl = self.player
        if here:
            # the song is playing here: it plays on, and what follows it is the new queue
            (pl.current or {}).pop("_auto", None)       # chosen now: autoplay follows it
            pl.replace_after([dict(self.stream_of(t), _auto=True, _hop=t.get("_hop", 1)) for t in picks])
            self.auto_smooth()
            self.say(f"Queue made from {item.get('name', 'it')}")
            return
        rows = [dict(item, kind=item.get("kind") or "track")] + [dict(t, kind="track") for t in picks]
        self.play_stream(rows[0], rows)
        for t in pl.queue[1:]:
            t["_auto"] = True
        self.auto_smooth()
        self.say(f"Playing a queue made from {item.get('name', 'it')}")

    def pause_spotify(self) -> None:
        self.spot.act("pause", "(() => { try { if (Spicetify.Player.isPlaying())"
                               " Spicetify.Player.pause(); return true; } catch (e) { return true; } })()")

    def queue_guest(self, item: dict) -> bool:
        """A listener's suggested song onto whichever queue is playing; False when it cannot go there."""
        if self.player.active or self.play_in() == "mild":
            self.player.enqueue([dict(self.stream_of(item), guest=True)])
            return True
        if (item.get("uri") or "").startswith("spotify:track:"):
            self.spot.queue_add([item["uri"]], False)
            return True
        return False                        # Spotify's queue takes Spotify songs only

    def queue(self, item: dict, next_: bool = False) -> None:
        if item.get("kind") == "local":
            self.player.enqueue([item.get("_track") or item], next_)
            self.say(f"“{item.get('name', '')}” " + ("plays next" if next_ else "added to the queue"))
            return
        if item.get("locked"):
            self.say(f"“{item.get('name', '')}” is not out yet")
            return
        if item.get("tracks"):
            item = dict(item, tracks=out_now(item["tracks"]))
            if not item["tracks"]:
                self.say(f"Nothing on {item.get('name', 'it')} is out yet")
                return
        if self.player.active or self.play_in() == "mild" or (item.get("uri") or "").startswith(("deezer:", "genre:")):
            rows = item.get("tracks") or [item]
            if self.likeable(item) or item.get("tracks"):
                self.player.enqueue([self.stream_of(r) for r in rows], next_)
            self.say(f"“{item.get('name', '')}” " + ("plays next" if next_ else "added to the queue"))
            return
        uris = [item["uri"]] if item.get("uri") else []
        if item.get("kind") in ("album", "playlist") and item.get("tracks"):
            uris = [t["uri"] for t in item["tracks"] if t.get("uri")]
        if not uris:
            return
        self.spot.queue_add(uris, next_)
        self.say(f"“{item.get('name', '')}” " + ("plays next" if next_ else "added to the queue"))

    def likeable(self, item: dict) -> bool:
        return item.get("kind") in ("track", "local", "song", None) and bool(item.get("name") or item.get("title"))

    def like(self, item: dict) -> None:
        """Liked in Mild Lyrics, and in Spotify too when it is a Spotify song and Spotify is there."""
        if not self.likeable(item):
            return
        uri = item.get("uri") or ""
        on = not self.is_liked(item)
        was_lib = self.library.is_liked(item)
        self.library.like(item, on)
        sp = uri.startswith("spotify:track:") and self.online and (on or uri in self.liked)
        pend = uri.startswith("spotify:track:") and not self.online and (on or uri in self.liked)
        was_pending = self.library.pending().get(uri)
        if sp:
            (self.liked.add if on else self.liked.discard)(uri)
            if not on:
                self.sp_liked = [r for r in self.sp_liked if r.get("uri") != uri]
            self.spot.like(uri, on)
        elif pend:
            self.library.pend(uri, on)          # told to Spotify when it answers again

        def undo():
            self.library.like(item, was_lib)
            if pend:
                if was_pending is None:
                    self.library.told(uri)
                else:
                    self.library.pend(uri, was_pending)
            if sp:
                (self.liked.discard if on else self.liked.add)(uri)
                if not on:
                    self.sp_liked.insert(0, dict(item, kind="track"))
                self.spot.like(uri, not on)
        self.say("Added to Liked songs" if on else "Removed from Liked songs", undo)

    def hide(self, item: dict) -> None:
        key = (item.get("name", "") + "|" + item.get("sub", "")).lower()
        was = self.v.home_hidden
        self.v.home_hidden = (was + "\n" + key).strip()
        self._recs_at.clear()
        self.build_recs()

        def undo():
            self.v.home_hidden = was
            self._recs_at.clear()
            self.build_recs()
        self.say(f"Won’t suggest “{item.get('name', '')}” again", undo)

    def hidden(self) -> set[str]:
        return {x for x in str(self.v.home_hidden or "").split("\n") if x}

    def hide_artist(self, item: dict) -> None:
        """Never suggest this artist: kept with the hidden songs as "*|artist"."""
        name = item.get("name", "")
        was = self.v.home_hidden
        self.v.home_hidden = (was + "\n*|" + AP.norm(name)).strip()
        self._recs_at.clear()
        self._mixes.clear()
        self.build_recs()

        def undo():
            self.v.home_hidden = was
            self._recs_at.clear()
            self.build_recs()
        self.say(f"Won’t suggest {name} again", undo)

    def artist_mix(self, item: dict) -> None:
        """A mix from this artist -- your songs by them, two like them after each -- played here."""
        name = item.get("name", "")
        if name:
            self.play({"uri": "mild:mix:artist:" + name, "kind": "playlist", "name": f"{name} Mix"})

    def hidden_artists(self) -> set[str]:
        return {x[2:] for x in self.hidden() if x.startswith("*|")}

    def banned_keys(self) -> set[str]:
        """Hidden and twice-skipped songs as autoplay.pick keys, and hidden artists as "*|artist"."""
        out = set()
        for x in self.hidden() | (self.log.skipped() if self.v.home_drop_skips else set()):
            out.add(x if x.startswith("*|") else
                    AP.norm(x.split("|")[0]) + "|" + AP.norm(x.split("|")[-1].split(",")[0]))
        return out

    def clear_hidden(self) -> None:
        """Forget every song and artist dismissed from suggestions (Settings ▸ Home)."""
        was = self.v.home_hidden
        n = len(self.hidden())
        if not n:
            self.say("Nothing dismissed")
            return
        self.v.home_hidden = ""
        self._recs_at.clear()
        self._mixes.clear()
        self.build_recs()

        def undo():
            self.v.home_hidden = was
            self._recs_at.clear()
            self.build_recs()
        self.say(f"Suggestions start over · {n} dismissed {'one is' if n == 1 else 'ones are'} back", undo)

    def add_to_playlist(self, pl: dict, item: dict) -> None:
        rows = item.get("tracks") if item.get("kind") in ("album", "playlist") else [item]
        rows = [r for r in rows or [] if self.likeable(dict(r, kind=r.get("kind") or "track"))]
        if (pl.get("uri") or "").startswith("mild:playlist:"):
            pid = pl["uri"].rsplit(":", 1)[-1]
            n = self.library.add(pid, rows)
            self.say(f"Added to {pl.get('name', 'the playlist')}" if n else f"Already in {pl.get('name', 'it')}")
            return
        uris = [r["uri"] for r in rows if (r.get("uri") or "").startswith("spotify:track:")]
        if not uris:
            self.say("Spotify playlists only take Spotify songs")
            return
        self.spot.pl_add(pl["uri"], uris)
        self.say(f"Added to {pl.get('name', 'the playlist')}")

    def new_playlist(self, with_item: dict | None = None) -> None:
        name, ok = self.v.ask_text("New playlist", "Name")
        name = name.strip() if ok else ""
        if not name:
            return
        pl = self.library.create(name, [with_item] if with_item and self.likeable(with_item) else None)
        self.say(f"Made “{pl['name']}”")
        self.go("playlist", self.pl_item(pl))

    def pl_item(self, pl: dict) -> dict:
        """A Mild Lyrics playlist as a tile, sidebar row or page subject."""
        items = pl.get("items") or []
        n = len(items)
        return {"uri": f"mild:playlist:{pl['id']}", "kind": "playlist", "name": pl.get("name", ""),
                "sub": f"{n} song{'s' if n != 1 else ''} · Mild Lyrics", "art": (items[0].get("art", "") if items else ""),
                "mine": True, "can_add": True, "local_pl": pl["id"]}

    def all_playlists(self) -> list[dict]:
        """Mild Lyrics' playlists, then Spotify's (as last seen, while it is away)."""
        return [self.pl_item(p) for p in self.library.playlists()] + \
            [x for x in (self.spot.get("playlists") or []) if x.get("kind") == "playlist"]

    def pl_data(self, uri: str) -> dict | None:
        """A playlist's page data, wherever the playlist lives."""
        if uri.startswith("mild:mix:"):
            return self.mix_data(uri)
        if uri.startswith("mild:playlist:"):
            pl = self.library.playlist(uri.rsplit(":", 1)[-1])
            if pl is None:
                return None
            items = [dict(x, kind=x.get("kind") or "track", _pi=i) for i, x in enumerate(pl["items"])]
            return {"uri": uri, "name": pl["name"], "mine": True, "owner": "you", "local": True,
                    "total": len(items), "art": items[0].get("art", "") if items else "", "tracks": items}
        return self.src(uri).get("pl:" + uri)

    def follow(self, item: dict) -> None:
        """Follow an artist or save an album, in Mild Lyrics (and Spotify, for its own, when it is there)."""
        on = not self.follows(item)
        self.library.follow(item, on)
        uri = item.get("uri") or ""
        if uri.startswith("spotify:") and self.online:
            self.spot.follow(uri, on)
            got = self.spot.get(("artist:" if item.get("kind") == "artist" else "album:") + uri)
            if got is not None:
                got["saved"] = on
        verb = ("Following" if on else "Stopped following") if item.get("kind") == "artist" else \
            ("Saved" if on else "Removed")
        self.say(f"{verb} {item.get('name', '')}", lambda: (self.library.follow(item, not on),
                                                             self.online and uri.startswith("spotify:")
                                                             and self.spot.follow(uri, not on)))

    def pl_remove(self, item: dict) -> None:
        uri = (self.arg or {}).get("uri", "")
        if uri.startswith("mild:playlist:"):
            pid = uri.rsplit(":", 1)[-1]
            i = item.get("_pi")
            gone = self.library.remove(pid, i) if i is not None else None
            if gone is not None:
                self.say(f"Removed “{gone.get('name', '')}”", lambda: self.library.insert(pid, i, gone))
            return
        self.spot.pl_remove(uri, [item])
        self.say(f"Removed “{item.get('name', '')}”")

    def pl_drop(self, item: dict, to: int) -> None:
        """A song dragged onto a row of the Mild Lyrics playlist being edited: moved there."""
        uri = (self.arg or {}).get("uri", "")
        if not uri.startswith("mild:playlist:"):
            return
        pid = uri.rsplit(":", 1)[-1]
        src = item.get("_pi")
        if src is None:
            self.library.add(pid, [item])
            n = len(self.library.playlist(pid)["items"]) - 1
            self.library.move(pid, n, to)
        elif src != to:
            self.library.move(pid, src, to)

    def follows(self, item: dict) -> bool:
        if self.library.follows(item):
            return True
        uri = item.get("uri") or ""
        mine = self.spot.get("artists" if item.get("kind") == "artist" else "albums") or []
        return any(x.get("uri") == uri for x in mine)

    def open_item(self, item: dict) -> None:
        k = item.get("kind")
        if k in ("album", "artist", "playlist"):
            if item.get("uri") == "liked":
                self.go("liked")
            else:
                self.go(k, item)
        elif k == "song":
            self.go("song", item)
        elif k == "web":                    # a sync maker's page (the song page's credit)
            if str(item.get("url") or "").startswith("https://"):
                from PyQt6.QtCore import QUrl
                from PyQt6.QtGui import QDesktopServices
                QDesktopServices.openUrl(QUrl(item["url"]))
        elif k == "genre":                  # an album's genre, or a search's genre card: its page
            self.go("genre", {"kind": "genre", "uri": item.get("uri", ""), "name": item.get("name", "")})
        else:
            self.play(item)

    def open_lyrics(self) -> None:
        self.v.close_browse()

    def open_from_lyrics(self, kind: str, payload=None) -> None:
        """A click on the song, an artist or the album in the lyrics view: its page here,
        with the way back going to the lyrics."""
        v = self.v
        song = self.np_item_full()
        if kind == "song":
            arg = song
        elif kind == "album":
            uri = payload or song.get("album_uri") or \
                ((v.albums or {}).get(v.clock.tid or "") or {}).get("uri", "")
            arg = {"kind": "album", "uri": uri or "", "name": song.get("album", ""),
                   "sub": (song.get("sub") or "").split(",")[0].strip(), "art": song.get("art", ""),
                   "bys": [n.strip() for n in (song.get("sub") or "").split(",")[1:] if n.strip()]}
        elif str(payload or "").startswith("name:"):     # a credit with no uri: the page finds it by name
            arg = {"kind": "artist", "uri": "", "name": payload[5:]}
        else:
            name = next((a.get("name", "") for a in song.get("artists") or [] if a.get("uri") == payload), "")
            arg = {"kind": "artist", "uri": payload or "", "name": name or (song.get("sub") or "").split(",")[0]}
        v.open_browse("home")
        self.stack.clear()
        self.go(kind, arg, push=False)
        self.from_lyrics = True

    def is_playing(self, it: dict) -> bool:
        tid = self.v.clock.tid or ""
        if not tid:
            return False
        uri = it.get("uri") or ""
        if uri.endswith(":" + tid):
            return True
        cur = self.player.current if self.player.active else None
        return bool(cur and cur.get("uri") and cur.get("uri") == uri)

    def open_words(self, it: dict) -> None:
        """Open lyrics: the lyrics view for the song playing, a read-through page for any other."""
        if self.is_playing(it):
            self.open_lyrics()
            return
        self.go("words", dict(it))
        self.fetch_words(it)

    def fetch_words(self, it: dict) -> None:
        """Its lyrics, through the same sources and cache as a playing song's, on a thread."""
        key = it.get("uri") or (it.get("name", "") + "|" + it.get("sub", ""))
        if key in self.words and self.words[key] is not None:
            return
        self.words[key] = None
        meta = {"title": it.get("name", ""), "artist": it.get("sub", ""), "album": it.get("album", ""),
                "length": (it.get("ms") or 0) / 1000.0}
        tid = tid_of(it.get("uri", ""))
        v = self.v
        split, threshold = v.lyric_split()

        def work():
            got = {"lines": [], "source": ""}
            try:
                t = tid or SS.spotify_id(meta["title"], meta["artist"], meta["album"], it.get("ms") or 0) \
                    or LP._key(meta["title"], meta["artist"])
                got["tid"] = t
                # Playback's own pick and shaping: the bare walk skipped Spicy, your own
                # files and the unlumping, so lines read differently from the song playing.
                ans = v.fetcher.preview_body(t, meta)
                if ans:
                    doc, name = ans
                    got.update(lines=TL(doc, split, threshold), source=name, doc=doc)
            except Exception as e:                          # noqa: BLE001
                got["error"] = str(e)[:120]
            self.words_ready.emit(key, got)
        threading.Thread(target=work, daemon=True, name="lyrics-preview").start()

    def time_in_editor(self, it: dict) -> None:
        """The TTML Editor on this song: its lyrics as a file (never a Spicy Lyrics sync: Apple's
        instead, or none), and its audio as a file the editor plays itself: the one on this
        computer, the very stream Mild Lyrics is playing (saved beside the lyrics), a kept copy,
        or fetched by the editor. Never the editor following Mild Lyrics' clock."""
        v = self.v
        cur = self.is_current(it)
        key = it.get("uri") or (it.get("name", "") + "|" + it.get("sub", ""))
        got = self.words.get(key) or {}
        body = v.body if cur else got.get("doc")
        tid = (v.clock.tid or "") if cur else got.get("tid", "") or tid_of(it.get("uri", ""))
        # The playing song by the player's own item, not the row's catalogue names; every artist.
        now = dict(getattr(v.clock, "meta", None) or {}) if cur else {}
        title = str(now.get("title") or it.get("name", "")).strip()
        artist = str(now.get("artist") or it.get("sub") or "").strip()
        meta = {"title": title, "artist": it.get("sub", ""), "album": it.get("album", ""),
                "length": (it.get("ms") or 0) / 1000.0}
        audio = it.get("path", "") if it.get("kind") == "local" else ""
        pc = self.player.current if self.player.active else None
        if cur and not audio and pc and (pc.get("path") or self.player.heard_path()):
            audio = pc.get("path") or self.player.heard_path()
        stream = self.player.loaded_url() if cur and not audio and pc else ""
        if not audio and not stream and tid:
            try:
                import local_align as LA
                audio = str(LA._kept(tid) or "")        # a copy kept for this track (Spotify's)
            except Exception:                           # noqa: BLE001
                audio = ""
        self.say(f"Opening “{title}” in the TTML Editor…")

        def work():
            out = {"editor": True, "title": title, "artist": artist, "audio": audio,
                   "spotify": False, "path": "", "note": ""}
            doc = body
            try:
                if doc is not None and LS_spicy_made(doc):
                    doc = LS_apple_instead(tid, meta)
                    out["note"] = ("Apple Music's sync, in place of Spicy Lyrics'" if doc
                                   else "no lyrics: Spicy Lyrics syncs are not handed to the editor")
                if doc:
                    where = v.cache_dir() / "editor"
                    where.mkdir(parents=True, exist_ok=True)
                    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"{artist} - {title}".strip(" -"))[:120]
                    path = where / f"{name or 'lyrics'}.ttml"
                    path.write_text(TTML_of(doc) + "\n", encoding="utf-8")
                    out["path"] = str(path)
            except Exception as e:                          # noqa: BLE001
                out["note"] = f"could not write its lyrics: {str(e)[:80]}"
            if stream:
                try:
                    out["audio"] = SS.save_stream(stream, v.cache_dir() / "editor", f"{artist} - {title}")
                except Exception as e:                      # noqa: BLE001
                    out["note"] = (out["note"] + " · " if out["note"] else "") + \
                        f"the editor finds its own copy (Mild Lyrics' could not be saved: {str(e)[:60]})"
            self.words_ready.emit("editor|" + key, out)
        threading.Thread(target=work, daemon=True, name="to-editor").start()

    def launch_editor(self, out: dict) -> None:
        import subprocess
        import sys
        exe = pathlib.Path(__file__).resolve().parent.parent / "ttml-editor.pyw"
        cmd = [sys.executable, str(exe)]
        if out.get("path"):
            cmd.append(noconsole.real_path(out["path"]))
        cmd += ["--title", out["title"], "--artist", out["artist"]]
        if out.get("audio"):
            cmd += ["--source", "local", "--audio", noconsole.real_path(out["audio"])]
        else:
            cmd += ["--source", "local", "--fetch"]
        try:
            noconsole.popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:                              # noqa: BLE001
            self.say(f"Could not start the TTML Editor: {str(e)[:80]}")
            return
        self.say("TTML Editor opening" + (f" · {out['note']}" if out.get("note") else ""))

    # ============================================================== layout
    def S(self, x: float) -> float:
        return x * self.u

    def font(self, px: float, weight=W_.DemiBold) -> QFont:
        key = (round(px * self.u, 1), int(weight.value if hasattr(weight, "value") else weight),
               self.v.ui_family, self.v.ui_weight)    # the Font setting, changed while the app runs
        f = self._fonts.get(key)
        if f is None:
            f = self.v.ui_font(px * self.u, weight)
            f.setPixelSize(max(8, int(round(px * self.u))))
            if len(self._fonts) > 200:
                self._fonts.clear()
                self._fms.clear()
            self._fonts[key] = f
        return f

    def fm(self, px: float, weight=W_.DemiBold) -> QFontMetricsF:
        f = self.font(px, weight)
        key = id(f)
        got = self._fms.get(key)
        if got is None or got[0] is not f:
            got = (f, QFontMetricsF(f))
            self._fms[key] = got
        return got[1]

    def lay(self, W: int, H: int) -> dict:
        self.u = max(0.82, min(1.45, min(W / 1440.0, H / 900.0) * 1.05))
        dw = W / self.u
        self.bp = "L" if dw >= 1200 else "M" if dw >= 900 else "S" if dw >= 600 else "XS"
        rail = self.bp in ("S", "XS")
        side = self.S({"L": 260, "M": 220, "S": 64, "XS": 56}[self.bp])
        np = self.v.home_np
        top = self.S(72 if H / self.u >= 520 else 56) if np == "toolbar" else 0.0
        bar = self.S(84 if H / self.u >= 520 else 64) if np in ("card", "bar") else 0.0
        pad = {"L": (28, 36), "M": (24, 28), "S": (20, 20), "XS": (14, 14)}[self.bp]
        self.content = QRectF(side, top, W - side, H - top - bar)
        return {"W": W, "H": H, "side": side, "top": top, "bar": bar, "rail": rail,
                "px": self.S(pad[1]), "py": self.S(pad[0])}

    def cols(self, w: float, want: dict) -> int:
        return want[self.bp]

    # =========================================================== painting
    def hit(self, kind: str, payload, r: QRectF) -> QRectF:
        c = getattr(self, "_hit_clip", None)       # the sidebar's scrolled part: only what shows answers
        if c is not None:
            if not r.intersects(c):
                return r
            self.hits.append((kind, payload, r.intersected(c)))
            return r
        self.hits.append((kind, payload, QRectF(r)))
        return r

    def hot(self, kind: str, payload=None) -> bool:
        h = self.hover
        if not h or h[0] != kind:
            return False
        return payload is None or h[1] is payload or hit_key(h) == hit_key((kind, payload))

    def text(self, p: QPainter, r: QRectF, s: str, px: float, weight=W_.DemiBold,
             colour: QColor = INK, align=Qt.AlignmentFlag.AlignLeft, elide: bool = True,
             valign=Qt.AlignmentFlag.AlignVCenter) -> float:
        f = self.font(px, weight)
        p.setFont(f)
        p.setPen(colour)
        fm = self.fm(px, weight)
        s = s or ""
        if elide:
            s = fm.elidedText(s, Qt.TextElideMode.ElideRight, max(0.0, r.width()))
        p.drawText(r, int(align | valign), s)
        return fm.horizontalAdvance(s)

    def wrap(self, p: QPainter, x: float, y: float, w: float, s: str, px: float,
             weight=W_.Medium, colour: QColor = INK, rows: int = 3, lh: float = 1.35,
             align=Qt.AlignmentFlag.AlignLeft, draw: bool = True) -> float:
        """Word-wrapped text from (x, y); returns the height used (`draw` False: only measured)."""
        fm = self.fm(px, weight)
        words, lines, cur = (s or "").split(), [], ""
        for wd in words:
            t = (cur + " " + wd).strip()
            if fm.horizontalAdvance(t) <= w or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
        if len(lines) > rows:
            lines = lines[:rows]
            lines[-1] = fm.elidedText(lines[-1] + " …", Qt.TextElideMode.ElideRight, w)
        h = fm.height() * lh
        for i, ln in enumerate(lines if draw else ()):
            self.text(p, QRectF(x, y + i * h, w, h), ln, px, weight, colour, align)
        return h * len(lines)

    @staticmethod
    def a(alpha: float, c: QColor = INK) -> QColor:
        out = QColor(c)
        out.setAlphaF(max(0.0, min(1.0, alpha)))
        return out

    def rr(self, p: QPainter, r: QRectF, rad: float, fill: QColor | None,
           line: QColor | None = None) -> None:
        p.setPen(QPen(line, 1) if line is not None else Qt.PenStyle.NoPen)
        p.setBrush(fill if fill is not None else Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r, rad, rad)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def icon(self, p: QPainter, name: str, r: QRectF, colour: QColor = INK) -> None:
        IC.draw(p, name, r, colour)

    def accent(self) -> tuple[QColor, QColor]:
        """(button fill, light tint) from the cover, or the design's red."""
        pal = getattr(self.v, "palette", None)
        if pal:
            c = pal[0]
            return shade(c, 0.42, 0.45), shade(c, 0.83, 0.55)
        return QColor(RED), QColor(PINK)

    def art_tint(self, url: str, bg: str = "") -> tuple[QColor, QColor]:
        """(button fill, light tint) from this cover's own colours, as accent() makes them from the
        playing song's: Apple's `bg` when it gave one, else the cover's main colour, read once it
        has come; accent() until then."""
        key = (url, bg)
        got = self._tints.get(key)
        if got is not None:
            return got
        c = None
        pm = self.v.thumb(url, 64) if url else None
        if pm is not None and not pm.isNull():
            from lyrics_gui import palette_of
            pal = palette_of(pm.toImage(), 1)
            c = pal[0] if pal else None
        if c is None and bg:
            c = QColor(bg)
            if c.isValid() and c.lightnessF() < 0.12:      # a black or near-black cover: no colour to lend
                c = None
        if c is None:
            return self.accent()
        got = (shade(c, 0.42, 0.45), shade(c, 0.83, 0.55))
        self._tints[key] = got
        return got

    def placeholder(self, name: str) -> QColor:
        h = int(hashlib.sha1((name or "?").encode()).hexdigest()[:6], 16)
        return QColor.fromHsl(h % 360, 70, 70)

    def cover(self, p: QPainter, r: QRectF, url: str, rad: float, name: str = "",
              round_: bool = False, label: bool = True) -> None:
        pm = self.v.thumb(url, max(r.width(), r.height()) * self.v.devicePixelRatioF()) if url else None
        path = QPainterPath()
        if round_:
            path.addEllipse(r)
        else:
            path.addRoundedRect(r, rad, rad)
        p.save()
        p.setClipPath(path, Qt.ClipOperation.IntersectClip)
        if pm is not None and not pm.isNull():
            sw, sh = pm.width(), pm.height()
            k = min(sw / max(1.0, r.width()), sh / max(1.0, r.height()))
            src = QRectF((sw - r.width() * k) / 2, (sh - r.height() * k) / 2,
                         r.width() * k, r.height() * k)
            p.drawPixmap(r, pm, src)
        else:
            c = self.placeholder(name)
            p.fillRect(r, c)
            if label and name and r.width() > self.S(40):
                ink = QColor(42, 18, 20) if c.lightnessF() > 0.55 else INK
                px = max(10.0, min(30.0, r.width() / self.u * 0.13))
                pad = r.width() * 0.07
                self.wrap(p, r.x() + pad, r.bottom() - pad - self.fm(px, W_.Black).height() * 2.1,
                          r.width() - 2 * pad, name, px, W_.Black, ink, rows=2, lh=1.05)
        p.restore()

    def badge(self, p: QPainter, x: float, cy: float, s: str, right: bool = False) -> float:
        fm = self.fm(12.5, W_.DemiBold)
        w = fm.horizontalAdvance(s) + self.S(16)
        h = self.S(22)
        r = QRectF(x - w if right else x, cy - h / 2, w, h)
        self.rr(p, r, self.S(6), self.a(0.10))
        self.text(p, r, s, 12.5, W_.DemiBold, self.a(0.75), Qt.AlignmentFlag.AlignHCenter)
        return w

    def button(self, p: QPainter, x: float, y: float, label: str, kind: str, payload=None,
               icon: str = "", style: str = "soft", h: float = 40, px: float = 16,
               right: bool = False) -> QRectF:
        """A button the design's way: flush-left label, icon first."""
        fm = self.fm(px, W_.Bold)
        ih = self.S(18) if icon else 0.0
        gap = self.S(8) if icon and label else 0.0
        w = self.S(32 if label else 16) + ih + gap + (fm.horizontalAdvance(label) if label else 0.0)
        if not label:
            w = self.S(h)
        r = QRectF(x - w if right else x, y, w, self.S(h))
        hot = self.hot(kind, payload)
        acc, _light = self.accent()
        if style == "primary":
            fill, ink = (QColor(255, 255, 255) if hot else INK), DARK
        elif style == "accent":
            fill, ink = (shade(acc, 0.5) if hot else acc), QColor(255, 255, 255)
        elif style == "ghost":
            fill, ink = (self.a(0.09) if hot else None), INK
        else:
            fill, ink = self.a(0.16 if hot else 0.10), INK
        self.rr(p, r, self.S(9) if label else r.height() / 2, fill)
        cx = r.x() + (self.S(16) if label else (r.width() - ih) / 2)
        if icon:
            self.icon(p, icon, QRectF(cx, r.center().y() - ih / 2, ih, ih), ink)
            cx += ih + gap
        if label:
            self.text(p, QRectF(cx, r.y(), r.right() - cx, r.height()), label, px, W_.Bold, ink,
                      elide=False)
        return self.hit(kind, payload, r)

    def seg(self, p: QPainter, x: float, y: float, opts: list[tuple[str, str]], cur: str,
            kind: str, right: bool = False, px: float = 15, h: float = 36) -> QRectF:
        fm = self.fm(px, W_.DemiBold)
        ws = [fm.horizontalAdvance(lbl) + self.S(28) for _k, lbl in opts]
        total = sum(ws) + self.S(8)
        x0 = x - total if right else x
        box = QRectF(x0, y, total, self.S(h))
        self.rr(p, box, self.S(10), self.a(0.08))
        cx = x0 + self.S(4)
        for (k, lbl), w in zip(opts, ws):
            r = QRectF(cx, y + self.S(4), w, self.S(h - 8))
            on = k == cur
            if on:
                self.rr(p, r, self.S(7), INK)
            elif self.hot(kind, k):
                self.rr(p, r, self.S(7), self.a(0.08))
            self.text(p, r, lbl, px, W_.DemiBold, DARK if on else self.a(0.75),
                      Qt.AlignmentFlag.AlignHCenter, elide=False)
            self.hit(kind, k, r)
            cx += w
        return box

    def switch(self, p: QPainter, r: QRectF, on: bool) -> None:
        self.rr(p, r, r.height() / 2, INK if on else self.a(0.18))
        d = r.height() - self.S(4)
        x = r.right() - d - self.S(2) if on else r.x() + self.S(2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(22, 22, 27) if on else self.a(0.75))
        p.drawEllipse(QRectF(x, r.y() + self.S(2), d, d))
        p.setBrush(Qt.BrushStyle.NoBrush)

    def heart(self, p: QPainter, r: QRectF, item: dict) -> None:
        if not self.likeable(item):
            return
        on = self.is_liked(item)
        hot = self.hot("heart", item)
        self.icon(p, "heartF" if on else "heart", r,
                  self.accent()[1] if on else self.a(0.85 if hot else 0.45))
        self.hit("heart", item, r.adjusted(-4, -4, 4, 4))

    # -------------------------------------------------------------- frame
    def paint(self, p: QPainter, W: int, H: int) -> None:
        L = self.lay(W, H)
        self.hits = []
        self.drops = []
        self.scrollers = []
        self.paint_ground(p, W, H)
        c = self.content
        p.save()
        p.setClipRect(c)
        y0 = c.y() + L["py"] - self.v.browse_scroll
        h = self.paint_page(p, c.x() + L["px"], y0, c.width() - 2 * L["px"], L)
        p.restore()
        # clicked where it shows: a tile scrolled under the toolbar's empty space is not hit through it
        self.hits = [(k, pl, r.intersected(c)) for k, pl, r in self.hits if r.intersects(c)]
        self.drops = [(d, r.intersected(c)) for d, r in self.drops if r.intersects(c)]
        self.v.content_h_browse = max(0.0, h + L["py"] * 2 - c.height())
        self.paint_side(p, L)
        if L["top"]:
            self.paint_toolbar(p, L)
        if L["bar"]:
            self.paint_bar(p, L)
        if self.popover:
            self.paint_popover(p, L)
        if self.ctx:
            self.paint_ctx(p, L)
        if self.drag and self.drag.get("live"):
            self.paint_drag(p)
        self.paint_tip(p)
        self.paint_note(p, L)
        if self.ob_step is not None:
            self.paint_onboarding(p, L)

    def paint_ground(self, p: QPainter, W: int, H: int) -> None:
        """The base colour and, when on, a wash of the cover's colours."""
        pal = list(getattr(self.v, "palette", None) or [])
        key = (W, H, bool(self.v.home_wash), tuple(c.rgb() for c in pal[:4]))
        if key != self._wash_key or self._wash_pm is None:
            pm = QPixmap(max(1, W), max(1, H))
            pm.fill(BASE)
            if self.v.home_wash and pal:
                q = QPainter(pm)
                spots = ((0.18, 0.28, 0.55), (0.78, 0.72, 0.60), (0.62, 0.14, 0.45), (0.30, 0.88, 0.55))
                for i, (fx, fy, fr) in enumerate(spots):
                    c = shade(pal[i % len(pal)], 0.36 if i % 2 == 0 else 0.26, 0.4)
                    g = QRadialGradient(QPointF(W * fx, H * fy), max(W, H) * fr)
                    g.setColorAt(0.0, c)
                    g.setColorAt(1.0, QColor(c.red(), c.green(), c.blue(), 0))
                    q.fillRect(pm.rect(), g)
                q.fillRect(pm.rect(), QColor(8, 8, 11, 158))
                q.end()
            self._wash_pm, self._wash_key = pm, key
        p.drawPixmap(0, 0, self._wash_pm)

    def paint_side(self, p: QPainter, L: dict) -> None:
        S, rail = self.S, L["rail"]
        H = L["H"] - L["bar"]
        r = QRectF(0, 0, L["side"], H)
        p.fillRect(r, QColor(16, 16, 21, 204))
        p.fillRect(QRectF(r.right() - 1, 0, 1, r.height()), self.a(0.10))
        x0, w = S(8 if rail else 10), r.width() - S(16 if rail else 20)
        y = S(16)
        if rail:
            self.text(p, QRectF(0, y, r.width(), S(30)), "ML", 19, W_.Black, INK,
                      Qt.AlignmentFlag.AlignHCenter)
        else:
            self.text(p, QRectF(x0 + S(14), y, w, S(30)), "Mild Lyrics", 19, W_.Black)
        y += S(44)
        sb = QRectF(x0, y, w, S(36))
        on = self.page == "search"
        self.rr(p, sb, S(9), self.a(0.16 if on or self.hot("nav", "search") else 0.08))
        self.icon(p, "search", QRectF(sb.x() + (sb.width() - S(18)) / 2 if rail else sb.x() + S(10),
                                      sb.center().y() - S(9), S(18), S(18)), self.a(0.55))
        if not rail:
            self.text(p, QRectF(sb.x() + S(36), sb.y(), sb.width(), sb.height()), "Search", 15,
                      W_.Medium, self.a(0.55))
            k = QRectF(sb.right() - S(28), sb.center().y() - S(10), S(20), S(20))
            self.rr(p, k, S(6), self.a(0.10))
            self.text(p, k, "/", 12.5, W_.DemiBold, self.a(0.55), Qt.AlignmentFlag.AlignHCenter)
        self.hit("nav", "search", sb)
        y += S(44)
        dragging = bool(self.drag and self.drag.get("live"))

        def nav(key, label, ic, yy, drop=None):
            rr = QRectF(x0, yy, w, S(40))
            cur = self.page == key or (key == "playlists" and self.page == "playlist"
                                       and False)
            if cur or self.hot("nav", key):
                self.rr(p, rr, S(9), self.a(0.13 if cur else 0.07))
            if dragging and drop:
                p.setPen(QPen(self.accent()[1], 2, Qt.PenStyle.DashLine))
                p.drawRoundedRect(rr.adjusted(1, 1, -1, -1), S(9), S(9))
            col = QColor(255, 255, 255) if cur else self.a(0.62)
            ix = rr.x() + (rr.width() - S(18)) / 2 if rail else rr.x() + S(14)
            self.icon(p, ic, QRectF(ix, rr.center().y() - S(9), S(18), S(18)), col)
            if not rail:
                self.text(p, QRectF(rr.x() + S(44), rr.y(), rr.width() - S(50), rr.height()),
                          label, 16, W_.DemiBold, col)
            self.hit("nav", key, rr)
            if drop:
                self.drops.append((drop, QRectF(rr)))
            return yy + S(42)

        shown = lambda key: getattr(self.v, f"home_side_{key}", True)
        for key, label, ic in TOP_NAV:
            if not shown(key):
                continue
            y = nav(key, label, ic, y, drop={"to": "queue"} if key == "queue" else None)
        # Below the top buttons the sidebar scrolls (the wheel over it): the library, then the playlists.
        foot = S(96) + (S(44) if self.v.listen.role and self.v.listen_badge else 0)
        top, bottom = y, max(y, H - foot)
        box = QRectF(0, top, r.width(), bottom - top)
        self._side_box = QRectF(box)
        p.save()
        p.setClipRect(box)
        self._hit_clip, drops0 = box, len(self.drops)
        y -= self.side_scroll
        if rail:
            p.fillRect(QRectF(x0 + S(6), y + S(6), w - S(12), 1), self.a(0.10))
            y += S(14)
        else:
            self.text(p, QRectF(x0 + S(14), y + S(10), w, S(24)), "LIBRARY", 13, W_.Bold, self.a(0.55))
            y += S(38)
        for key, label, ic in LIB_NAV:
            if not shown(key):
                continue
            y = nav(key, label, ic, y)
        if not rail and shown("playlists_list"):
            self.text(p, QRectF(x0 + S(14), y + S(10), w, S(24)), "PLAYLISTS", 13, W_.Bold, self.a(0.55))
            y += S(38)
            lists = [{"uri": "liked", "name": "Liked songs", "kind": "playlist", "can_add": True}]
            lists += self.all_playlists()
            for pl in lists:
                rr = QRectF(x0, y, w, S(42))
                if rr.bottom() < top or rr.top() > bottom:
                    y += S(44)
                    continue
                cur = (self.page == "liked" and pl["uri"] == "liked") or (
                    self.page == "playlist" and (self.arg or {}).get("uri") == pl["uri"])
                if cur or self.hot("side_pl", pl):
                    self.rr(p, rr, S(9), self.a(0.13 if cur else 0.07))
                if dragging and (pl.get("can_add") or pl.get("mine")) and (
                        pl["uri"].startswith(("mild:", "liked")) or self.online):
                    p.setPen(QPen(self.accent()[1], 2, Qt.PenStyle.DashLine))
                    p.drawRoundedRect(rr.adjusted(1, 1, -1, -1), S(9), S(9))
                art = QRectF(rr.x() + S(14), rr.y() + S(6), S(30), S(30))
                if pl["uri"] == "liked":
                    g = QLinearGradient(art.topLeft(), art.bottomRight())
                    g.setColorAt(0, QColor(106, 74, 176))
                    g.setColorAt(1, QColor(150, 170, 220))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(g)
                    p.drawRoundedRect(art, S(5), S(5))
                    self.icon(p, "heartF", art.adjusted(S(8), S(8), -S(8), -S(8)), INK)
                else:
                    self.cover(p, art, pl.get("art", ""), S(5), pl.get("name", ""), label=False)
                self.text(p, QRectF(art.right() + S(10), rr.y(), rr.right() - art.right() - S(14),
                                    rr.height()), pl.get("name", ""), 15, W_.DemiBold, self.a(0.80))
                self.hit("side_pl", pl, rr)
                if pl.get("can_add") or pl.get("mine"):
                    self.drops.append(({"to": "playlist", "pl": pl}, QRectF(rr)))
                y += S(44)
        p.restore()
        self._hit_clip = None
        self.drops[drops0:] = [(d, rr.intersected(box)) for d, rr in self.drops[drops0:] if rr.intersects(box)]
        self._side_max = max(0.0, y + self.side_scroll - bottom + S(8))
        if self.side_scroll > self._side_max:
            self.side_scroll = self._side_max
        if self._side_max > 0:                      # where the list is, while there is more of it
            frac = box.height() / (box.height() + self._side_max)
            th = max(S(24), box.height() * frac)
            ty = top + (box.height() - th) * (self.side_scroll / self._side_max)
            self.rr(p, QRectF(r.right() - S(5), ty, S(3), th), S(1.5), self.a(0.18))
        ln = self.v.listen
        if ln.role and self.v.listen_badge:
            # Listen along, sharing or listening: its line, and its menu on click (Show on screen).
            up = ln.link is not None and ln.link.up
            text = (("Locked · " if ln.locked else "") + (f"{ln.heard} listening along" if ln.heard
                    else "Sharing · nobody yet")) if ln.role == "host" else (
                "Listening along" if up and not ln._host_gone_at else "Listening along · waiting")
            lr = QRectF(x0, H - S(96) - S(40), w, S(36))
            if self.hot("listen"):
                self.rr(p, lr, S(9), self.a(0.07))
            live = up and (ln.role == "hear" or ln.heard)
            dx = lr.x() + (lr.width() - S(8)) / 2 if rail else lr.x() + S(19)    # on Settings' icon
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(30, 215, 96) if live else self.a(0.35))
            p.drawEllipse(QRectF(dx, lr.center().y() - S(4), S(8), S(8)))
            if not rail:
                self.text(p, QRectF(lr.x() + S(44), lr.y(), lr.width() - S(54), lr.height()), text, 13.5,
                          W_.DemiBold, self.a(0.75))
            self.hit("listen", None, lr)
        fy = H - S(96) + S(6)
        p.fillRect(QRectF(x0, fy, w, 1), self.a(0.08))
        rr = QRectF(x0, fy + S(10), w, S(40))
        if self.hot("settings"):
            self.rr(p, rr, S(9), self.a(0.07))
        ix = rr.x() + (rr.width() - S(18)) / 2 if rail else rr.x() + S(14)
        self.icon(p, "settings", QRectF(ix, rr.center().y() - S(9), S(18), S(18)), self.a(0.62))
        if not rail:
            self.text(p, QRectF(rr.x() + S(44), rr.y(), rr.width(), rr.height()), "Settings", 16,
                      W_.DemiBold, self.a(0.62))
            self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(12), rr.height()),
                      self.v.key_name("menu"), 12.5, W_.DemiBold, self.a(0.45), Qt.AlignmentFlag.AlignRight)
        self.hit("settings", None, rr)
        fr = QRectF(x0, rr.bottom() + S(2), w, S(36))
        if self.popover or self.hot("follow"):
            self.rr(p, fr, S(9), self.a(0.13 if self.popover else 0.07))
        dot_on = self.v.clock.status == "Playing"
        dx = fr.x() + (fr.width() - S(8)) / 2 if rail else fr.x() + S(19)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(126, 211, 154) if dot_on else self.a(0.35))
        p.drawEllipse(QRectF(dx, fr.center().y() - S(4), S(8), S(8)))
        if not rail:
            self.text(p, QRectF(fr.x() + S(44), fr.y(), fr.width() - S(74), fr.height()),
                      self.follow_label(), 13.5, W_.DemiBold, self.a(0.75))
            self.icon(p, "pin" if self.pinned() else "up",
                      QRectF(fr.right() - S(28), fr.center().y() - S(7.5), S(15), S(15)), self.a(0.75))
        self.hit("follow", None, fr)

    def np_item(self) -> dict:
        v = self.v
        meta = v.clock.meta or {}
        tid = v.clock.tid or ""
        uri = f"spotify:track:{tid}" if tid and len(tid) == 22 and not LP_hex(tid) else ""
        names = [n for n in meta.get("artists") or [] if n]
        try:
            cr = list(v.credits() or [])
        except Exception:                                   # noqa: BLE001
            cr = []
        if not names:
            cn = [a.get("name", "") for a in cr]
            names = cn if cn and ", ".join(cn) == meta.get("artist", "") else PLG.artists_of(meta.get("artist", ""))
        uris = {SS.norm(a.get("name", "")): a.get("uri", "") for a in cr}
        return {"kind": "track", "uri": uri, "name": meta.get("title", ""),
                "sub": meta.get("artist", ""), "album": meta.get("album", ""),
                "art": meta.get("art", ""), "ms": float(meta.get("length", 0) or 0) * 1000, "tid": tid,
                "heard": True,              # the length of what is playing, not the catalogue's
                "artists": [{"name": n, "uri": uris.get(SS.norm(n), "")} for n in names]}

    def artist_links(self, p: QPainter, r: QRectF, it: dict, px: float, center: bool) -> None:
        """A song's artists, "A, B & C", each a link to its page."""
        arts = [a for a in it.get("artists") or [] if a.get("name")]
        fm = self.fm(px, W_.Medium)
        parts = []
        for i, a in enumerate(arts):
            if i:
                parts.append((" & " if i == len(arts) - 1 else ", ", None))
            parts.append((a["name"], a))
        if not parts:
            self.text(p, r, it.get("sub", ""), px, W_.Medium, self.a(0.62),
                      Qt.AlignmentFlag.AlignHCenter if center else Qt.AlignmentFlag.AlignLeft)
            return
        total = sum(fm.horizontalAdvance(t) for t, _a in parts)
        x = r.x() + max(0.0, (r.width() - total) / 2) if center else r.x()
        for t, a in parts:
            w = min(fm.horizontalAdvance(t), r.right() - x)
            if w <= 0:
                break
            rr = QRectF(x, r.y(), w, r.height())
            hot = a is not None and self.hot("np_artist", dict(a, kind="artist"))
            self.text(p, rr, t, px, W_.Medium, INK if hot else self.a(0.62))
            if a is not None:
                ink = QRectF(x, rr.center().y() - fm.height() / 2, w, fm.height())   # the name, not the title above
                if hot:
                    p.fillRect(QRectF(x, ink.bottom() - self.S(1), w, 1), self.a(0.6))
                self.hit("np_artist", dict(a, kind="artist"), ink)
            x += w

    def set_sing(self) -> None:
        """Sing and its vocal level, as the settings say."""
        p = self.player
        if self.v.home_sing and not p.sing_on:
            why = SG.usable()
            if why:
                self.v.toast(why)
        moved = self.v.home_sing and (not p.sing_on or int(self.v.home_sing_vocal) != p.sing_pct)
        away = getattr(self.v, "sing_away", lambda: "")()
        if moved and away and self.v.toast_until <= time.perf_counter():    # frame_clock.mono
            self.v.toast(f"Playing on {away}: no Sing")
        p.set_sing(bool(self.v.home_sing), int(self.v.home_sing_vocal))

    def measure_loudness(self, f: str):
        """A file's loudness in dB measured from the file (smart_fade.loudness), for Even out
        volume where Deezer has none for the song; None while it is read, when it cannot be
        (no ffmpeg), or with the setting off. Read once per file on a worker, kept on disk."""
        if not self.v.home_level or not f or self.measured is False:
            return None
        if self.measured is None:
            import shutil
            import smart_fade as SF
            if not shutil.which("ffmpeg"):
                self.measured = False
                return None
            self.measured = SF.Edges(None if self.v.args.no_persist
                                     else self.v.cache_dir() / "home" / "measured-loudness.json",
                                     reader=SF.loudness, need="lufs")
        got = self.measured.get(f)
        return got["lufs"] if got else None

    def set_blend(self) -> None:
        """Crossfade, gapless and headphone sound, as the settings say."""
        fade = self.v.home_fade
        smart = fade == "smart"
        if smart and self.edges is None:
            import smart_fade as SF
            if SF.usable():
                self.say(f"Smart crossfade needs {SF.usable()}: fading {SF.DEFAULT:g} s for now")
            else:
                self.edges = SF.Edges(None if self.v.args.no_persist else self.v.cache_dir() / "home" / "fades.json")
                self.player.edges = self.edges.get
        self.player.fade_smart = smart and self.edges is not None
        self.player.fade_s = 0.0 if fade == "off" else 4.0 if smart else float(fade.split()[0])
        self.player.gapless = bool(self.v.home_gapless)
        self.player.set_space(self.v.home_space if self.v.home_space in SPACES else "off")
        # (set_space rechecks: the song playing onto the gapless player or off it)

    def space_note(self) -> str:
        """Why headphone sound, on, is not heard on the song now ("" when it is, or off)."""
        p = self.player
        if p.space == "off" or p.space_heard():
            return ""
        if p.rate != 1.0:
            import gapless_player as GP
            if not GP.stretcher():
                return "Headphone sound plays at 1x only (this ffmpeg cannot stretch)"
        if p.sing_on:
            return "Headphone sound is off while Sing is on"
        if p.cast is not None:
            return "Headphone sound is off while casting"
        return ""

    def seek_bar(self, p: QPainter, bar: QRectF, rise: float) -> None:
        """The progress bar: the song's waveform where there is one, else the plain bar."""
        wave = self.v.seek_wave()
        if wave:
            SW.paint(p, bar, self.progress(), wave, INK, self.a(0.22), rise, self.S(1), mirror=True)
            return
        self.rr(p, bar, self.S(2), self.a(0.16))
        self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * self.progress(), bar.height()), self.S(2), INK)

    def progress(self) -> float:
        ln = float((self.v.clock.meta or {}).get("length", 0) or 0)
        return max(0.0, min(1.0, self.v.song_position() / ln)) if ln > 0 else 0.0

    def paint_toolbar(self, p: QPainter, L: dict) -> None:
        S = self.S
        r = QRectF(L["side"], 0, L["W"] - L["side"], L["top"])
        p.fillRect(r, QColor(16, 16, 21, 140))
        p.fillRect(QRectF(r.x(), r.bottom() - 1, r.width(), 1), self.a(0.08))
        pad = S(24) if self.bp in ("L", "M") else S(12)
        cy = r.center().y()
        x = r.x() + pad
        playing = self.v.song_playing()
        if not L["rail"]:
            self.button(p, x, cy - S(20), "", "t_prev", icon="prev", style="ghost", h=40)
            x += S(44)
        self.button(p, x, cy - S(22), "", "t_play", icon="pause" if playing else "play",
                    style="ghost", h=44)
        x += S(48)
        if not L["rail"]:
            self.button(p, x, cy - S(20), "", "t_next", icon="next", style="ghost", h=40)
            x += S(44)
        right = r.right() - pad
        acc, _ = self.accent()
        lb = self.button(p, right, cy - S(20), "Lyrics" if self.bp != "XS" else "", "lyrics",
                         icon="mic", style="accent", right=True)
        right = lb.x() - S(8)
        if not L["rail"]:
            for k, ic in (("t_queue", "queue"), ("t_fx", "eq"), ("t_devices", "devices"), ("t_mini", "mini")):
                b = self.button(p, right, cy - S(20), "", k, icon=ic, style="ghost", right=True)
                if k == "t_fx":
                    self.fx_lit(p, b)
                right = b.x() - S(4)
            if self.player.active and self.bp == "L":
                right = self.paint_local_ctl(p, right, cy) - S(8)
        lcd_w = min(S(560), right - x - S(24))
        lh = S(52 if L["top"] > S(60) else 42)
        lcd = QRectF(x + (right - x - lcd_w) / 2, cy - lh / 2, lcd_w, lh)
        self.paint_lcd(p, lcd)

    def paint_lcd(self, p: QPainter, r: QRectF) -> None:
        S = self.S
        it = self.np_item()
        hot = self.hot("lcd")
        path = QPainterPath()
        path.addRoundedRect(r, S(10), S(10))
        p.save()
        p.setClipPath(path)
        p.fillRect(r, self.a(0.12 if hot else 0.08))
        art = QRectF(r.x(), r.y(), r.height(), r.height())
        if self.v.art_full is not None and not self.player.active:
            p.drawPixmap(art, self.v.art_full, QRectF(self.v.art_full.rect()))
        else:
            self.cover(p, art, it["art"], 0, it["name"], label=False)
        tx = art.right() + S(12)
        heart = bool(it["uri"])
        tw = r.right() - tx - S(12) - (S(40) if heart else 0)
        name = it["name"] or ("Nothing playing" if not self.v.clock.tid else "…")
        self.text(p, QRectF(tx, r.y() + r.height() * 0.12, tw, r.height() * 0.42), name, 14.5,
                  W_.Bold, INK, Qt.AlignmentFlag.AlignHCenter)
        sub_r = QRectF(tx, r.y() + r.height() * 0.48, tw, r.height() * 0.36)
        bar = QRectF(art.right(), r.bottom() - S(3), r.right() - art.right() - (S(40) if heart else 0), S(3))
        p.fillRect(bar, self.a(0.10))
        p.fillRect(QRectF(bar.x(), bar.y(), bar.width() * self.progress(), bar.height()), INK)
        p.restore()
        p.setPen(QPen(self.a(0.10), 1))
        p.drawRoundedRect(r, S(10), S(10))
        self.hit("lcd", None, r)
        self.hit("seek", bar, bar.adjusted(0, -S(2), 0, 0))     # the bar and 2px: the card above opens the song
        self.artist_links(p, sub_r, it, 12.5, True)
        if heart:
            self.heart(p, QRectF(r.right() - S(30), r.center().y() - S(8), S(16), S(16)), it)

    def fx_lit(self, p: QPainter, b: QRectF) -> QRectF:
        """The EQ button in the accent's light while the enhancer is on, as shuffle is."""
        if self.v.fx_on:
            _acc, light = self.accent()
            pad = (b.height() - self.S(18)) / 2
            IC.draw(p, "eq", b.adjusted(pad, pad, -pad, -pad), light)
        return b

    def open_sound(self) -> None:
        """The Sound page (from the popover, the settings or a key), on the home page."""
        self.fx.check_output()                  # where the sound goes, looked at anew
        if self.v.view != "browse":
            self.v.open_browse("sound")
        else:
            self.go("sound")

    def paint_local_ctl(self, p: QPainter, right: float, cy: float) -> float:
        S = self.S
        _acc, light = self.accent()
        vol = QRectF(right - S(64), cy - S(2), S(64), S(4))
        self.rr(p, vol, S(2), self.a(0.18))
        self.rr(p, QRectF(vol.x(), vol.y(), vol.width() * self.player.volume, vol.height()), S(2), INK)
        self.hit("vol", None, vol.adjusted(0, -S(8), 0, S(8)))
        self.icon(p, "vol", QRectF(vol.x() - S(26), cy - S(9), S(18), S(18)), self.a(0.7))
        x = vol.x() - S(32)
        rep = self.player.repeat
        b = self.button(p, x, cy - S(18), "", "t_repeat", icon="repeat1" if rep == "one" else "repeat",
                        style="ghost", h=36, right=True)
        IC.draw(p, "repeat1" if rep == "one" else "repeat", b.adjusted(S(9), S(9), -S(9), -S(9)),
                light if rep != "off" else self.a(0.7))
        b2 = self.button(p, b.x() - S(2), cy - S(18), "", "t_shuffle", icon="shuffle", style="ghost",
                         h=36, right=True)
        if self.player.shuffle:
            IC.draw(p, "shuffle", b2.adjusted(S(9), S(9), -S(9), -S(9)), light)
        return b2.x()

    def paint_bar(self, p: QPainter, L: dict) -> None:
        """The bottom bar, for the card and bar layouts."""
        S = self.S
        r = QRectF(0, L["H"] - L["bar"], L["W"], L["bar"])
        p.fillRect(r, QColor(16, 16, 21, 235))
        p.fillRect(QRectF(0, r.y(), r.width(), 1), self.a(0.08))
        it = self.np_item()
        pad = S(20)
        art = QRectF(pad, r.y() + (r.height() - S(52)) / 2, S(52), S(52))
        if self.v.art_full is not None and not self.player.active:
            path = QPainterPath()
            path.addRoundedRect(art, S(6), S(6))
            p.save()
            p.setClipPath(path)
            p.drawPixmap(art, self.v.art_full, QRectF(self.v.art_full.rect()))
            p.restore()
        else:
            self.cover(p, art, it["art"], S(6), it["name"], label=False)
        self.hit("lcd", None, art)
        tw = S(240) if self.bp in ("L", "M") else r.width() - S(260)
        self.text(p, QRectF(art.right() + S(12), art.y() + S(4), tw, S(24)), it["name"] or "Nothing playing",
                  16, W_.Bold)
        self.artist_links(p, QRectF(art.right() + S(12), art.y() + S(28), tw, S(20)), it, 13.5, False)
        cx = r.center().x()
        cy = r.y() + S(30)
        playing = self.v.song_playing()
        self.button(p, cx - S(64), cy - S(18), "", "t_prev", icon="prev", style="ghost", h=36)
        self.button(p, cx - S(20), cy - S(20), "", "t_play", icon="pause" if playing else "play",
                    style="primary", h=40)
        self.button(p, cx + S(28), cy - S(18), "", "t_next", icon="next", style="ghost", h=36)
        if self.bp in ("L", "M"):
            ln = float((self.v.clock.meta or {}).get("length", 0) or 0)
            pos = self.v.song_position()
            bw = S(480) if self.bp == "L" else S(300)
            bar = QRectF(cx - bw / 2, r.bottom() - S(18), bw, S(4))
            self.seek_bar(p, bar, S(12))
            self.text(p, QRectF(bar.x() - S(52), bar.y() - S(8), S(44), S(20)), fmt_ms(pos * 1000), 12.5,
                      W_.DemiBold, self.a(0.55), Qt.AlignmentFlag.AlignRight)
            self.text(p, QRectF(bar.right() + S(8), bar.y() - S(8), S(52), S(20)),
                      "-" + fmt_ms(max(0.0, ln - pos) * 1000) if ln else "", 12.5, W_.DemiBold, self.a(0.55))
            self.hit("seek", bar, bar.adjusted(0, -S(6), 0, S(6)))
        right = r.right() - pad
        b = self.button(p, right, cy - S(20), "Lyrics" if self.bp != "XS" else "", "lyrics", icon="mic",
                        style="accent", right=True)
        b = self.button(p, b.x() - S(8), cy - S(20), "", "t_queue", icon="queue", style="ghost", right=True)
        b = self.fx_lit(p, self.button(p, b.x() - S(4), cy - S(20), "", "t_fx", icon="eq", style="ghost", right=True))
        b = self.button(p, b.x() - S(4), cy - S(20), "", "t_devices", icon="devices", style="ghost", right=True)
        if self.bp == "L":
            self.button(p, b.x() - S(4), cy - S(20), "", "t_mini", icon="mini", style="ghost", right=True)

    # ------------------------------------------------------------ overlays
    def follow_label(self) -> str:
        cn = getattr(self.v, "connect", None)
        if cn is not None and cn.reading() is not None:
            return f"Playing on {cn.name_of(cn.active)}"
        if self.player.active:
            return "Pinned to Mild Lyrics" if self.pinned() == "mild" else "Playing here"
        if not self.online and not self.v.clock.tid:
            return "Mild Lyrics player"
        name = getattr(self.v.clock.io, "name", "") or "Spotify"
        app = name.split(":")[-1].strip() or "Spotify"
        app = app[:1].upper() + app[1:]
        ov = self.overlay()
        if ov is not None and ov.pinned and ov.pinned != "mild":
            return f"Pinned to {ov.pin_name or app}"
        return f"Following {app}"

    def overlay(self):
        io = self.v.clock.io
        return io if hasattr(io, "pin") else None

    def players(self) -> list[dict]:
        """Spotify, every other player the bus or media service names, and Mild Lyrics."""
        ov = self.overlay()
        io = getattr(self.v.clock.io, "inner", self.v.clock.io)
        sess = ov._session() if ov is not None else None
        home = getattr(sess, "HOME", "") if sess is not None else ""
        port = hasattr(io, "pin_side") or type(io).__name__ == "CdpTransport"
        cur_app = (getattr(self.v.clock.io, "app", "") or "").lower()
        out = []
        if port or home:
            sp_on = not self.player.active and cur_app in ("", "spotify")
            meta = self.v.clock.meta or {} if sp_on else {}
            out.append({"who": "spotify", "name": "Spotify", "sess": None,
                        "what": " — ".join(x for x in (meta.get("title"), meta.get("artist")) if x) or
                        ("the desktop app" if not sp_on else "nothing"),
                        "playing": sp_on and self.v.clock.status == "Playing", "on": sp_on})
        bus_pin = ov is not None and ov.pinned not in (None, "mild", "spotify") \
            and not str(ov.pinned).startswith("plugin:")   # a plugin's or Connect's device: not a bus player
        if sess is not None and (self.v.any_player or bus_pin):
            try:
                names = sess._sessions()
            except Exception:                               # noqa: BLE001
                names = []
            for who in names[:8]:
                if who == home:
                    continue
                try:
                    got = sess._read_one(False, who)
                except Exception:                           # noqa: BLE001
                    continue
                app = sess._app_of(who) or str(who)
                meta = got.get("meta") or {}
                what = " — ".join(x for x in (meta.get("title"), meta.get("artist")) if x)
                out.append({"who": who, "name": app[:1].upper() + app[1:], "what": what or "nothing",
                            "playing": got.get("status") == "Playing", "sess": sess,
                            "on": app.lower() == cur_app and not self.player.active})
        cur = self.player.current
        out.append({"who": "mild", "name": "Mild Lyrics", "sess": None,
                    "what": (f"{cur.get('title')} — {cur.get('artist')}" if cur else
                             f"Your own files · {len(self.lib.tracks)} songs"),
                    "playing": self.player.playing(), "on": self.player.active})
        return out

    def paint_popover(self, p: QPainter, L: dict) -> None:
        S = self.S
        rows = self._pop_rows = self.players()
        w = min(S(380), L["W"] - S(24))
        h = S(64) + len(rows) * S(56) + S(60)
        r = QRectF(S(10), L["H"] - S(58) - h, w, h)
        self.shadow(p, r)
        self.rr(p, r, S(12), QColor(24, 24, 29, 247), self.a(0.14))
        self.hit("pop_bg", None, r)
        self.text(p, QRectF(r.x() + S(16), r.y() + S(12), w, S(24)), "Follow", 16, W_.Black)
        auto = not self.pinned() and not self.player.active
        a = QRectF(r.right() - S(140), r.y() + S(10), S(126), S(28))
        self.rr(p, a, S(8), INK if auto else self.a(0.08))
        self.text(p, a, "Whoever plays", 13, W_.DemiBold, DARK if auto else self.a(0.8),
                  Qt.AlignmentFlag.AlignHCenter)
        self.hit("pop_auto", None, a)
        y = r.y() + S(48)
        for row in rows:
            rr = QRectF(r.x() + S(6), y, w - S(12), S(52))
            if row["on"] or self.hot("pop_pick", row["who"]):
                self.rr(p, rr, S(8), self.a(0.06 if row["on"] else 0.05))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(126, 211, 154) if row["playing"] else self.a(0.35))
            p.drawEllipse(QRectF(rr.x() + S(12), rr.y() + S(14), S(8), S(8)))
            self.text(p, QRectF(rr.x() + S(30), rr.y() + S(6), rr.width() - S(80), S(22)), row["name"],
                      15, W_.Bold)
            self.text(p, QRectF(rr.x() + S(30), rr.y() + S(27), rr.width() - S(80), S(20)),
                      row["what"] + (" · following" if row["on"] else ""), 12.5, W_.Medium, self.a(0.55))
            self.hit("pop_pick", row["who"], rr)
            if row["who"]:
                pin = QRectF(rr.right() - S(40), rr.center().y() - S(15), S(30), S(30))
                on = self.pinned() == str(row["who"])
                self.rr(p, pin, S(15), INK if on else self.a(0.08))
                self.icon(p, "pin", pin.adjusted(S(8), S(8), -S(8), -S(8)), DARK if on else self.a(0.6))
                self.hit("pop_pin", row["who"], pin)
            y += S(56)
        p.fillRect(QRectF(r.x() + S(12), y + S(4), w - S(24), 1), self.a(0.08))
        sw = QRectF(r.right() - S(56), y + S(18), S(42), S(24))
        self.text(p, QRectF(r.x() + S(16), y + S(10), w - S(90), S(22)), "Any media player", 14.5, W_.Bold)
        self.text(p, QRectF(r.x() + S(16), y + S(30), w - S(90), S(20)),
                  "Spotify, browsers and other players" if self.v.any_player else "Off: only Spotify is looked at",
                  12.5, W_.Medium, self.a(0.55))
        self.switch(p, sw, bool(self.v.any_player))
        self.hit("pop_any", None, QRectF(r.x(), y + S(6), w, S(50)))

    def shadow(self, p: QPainter, r: QRectF) -> None:
        for i, al in ((14, 0.10), (8, 0.14), (3, 0.18)):
            self.rr(p, r.adjusted(-self.S(i) / 2, -self.S(i) / 4, self.S(i) / 2, self.S(i)),
                    self.S(14 + i), QColor(0, 0, 0, int(al * 255)))

    def ctx_items(self) -> list[tuple]:
        """(label, icon, action) rows for the open menu; label "" is a rule."""
        it = self.ctx["item"]
        k = it.get("kind")
        out = []
        other = self.other_player(it)
        if k in ("track", "local"):
            out += [("Play next", "play", "next"), ("Add to queue", "queue", "queue")]
            if self.v.listen.can_suggest():
                out.append(("Suggest to the sharer", "plus", "suggest"))
            if other:
                out.append(other)
            # on the song's own page (its ⋯, or a right-click there): the page already has its heart,
            # the top bar its lyrics, and "About this song" would open the page it is on
            here = bool(self.ctx.get("here")) or (self.page == "song" and isinstance(self.arg, dict)
                                                  and hit_key(("i", it)) == hit_key(("i", self.arg)))
            if self.likeable(it):
                on = self.is_liked(it)
                out += [("", "", "")] + ([] if here else [("Remove from Liked songs" if on else "Like",
                                                          "heartF" if on else "heart", "like")]) + [
                        ("Add to playlist", "plus", "sub")]
                if self.ctx.get("sub"):
                    for pl in self.my_playlists(it):
                        out.append(("    " + pl.get("name", ""), "list", ("pl", pl)))
                    out.append(("    New playlist…", "plus", "newpl"))
            pi = it.get("_pi")
            if pi is not None and (self.arg or {}).get("uri", "").startswith("mild:playlist:"):
                out.append(("Remove from this playlist", "x", "pl_rm"))
            out.append(("", "", ""))
            if it.get("artists") and it["artists"][0].get("uri"):
                out.append(("Go to artist", "user", "artist"))
            if it.get("album_uri"):
                out.append(("Go to album", "disc", "album"))
            out += ([] if here else [("About this song", "music", "song"), ("Open lyrics", "mic", "lyrics")]) + [
                    ("Make a queue from this song", "shuffle", "radio"),
                    ("Time in the editor", "pen", "editor")]
            if k == "track":
                out += [("", "", ""), ("Not interested" if it.get("why") else "Never suggest this song",
                                       "x", "hide")]
        elif k == "artist":
            out = [("Play", "play", "play")] + ([other] if other else []) + [
                   ("Mix from this artist", "shuffle", "mix"), ("Go to artist", "user", "open"),
                   ("Unfollow" if self.follows(it) else "Follow", "check" if self.follows(it) else "plus", "follow"),
                   ("", "", ""), ("Don’t suggest this artist", "x", "hide_artist")]
        else:
            out = [("Play", "play", "play")] + ([other] if other else []) + [("Open", "list", "open"),
                                                                            ("Add to queue", "queue", "queue")]
            if k == "album":
                if it.get("artist_uri") or (it.get("artists") or [{}])[0].get("uri") or it.get("sub"):
                    out.append(("Go to artist", "user", "album_artist"))
                out.append(("Remove from your albums" if self.follows(it) else "Save to your albums",
                            "check" if self.follows(it) else "plus", "follow"))
        return out

    def other_player(self, it: dict):
        """The menu row that plays this in the player it would not go to by default."""
        uri = it.get("uri") or ""
        if it.get("kind") == "local" or not uri:
            return None
        if self.play_in() == "spotify":
            return ("Play in Mild Lyrics", "music", "here")
        if self.online and uri.startswith("spotify:"):
            return ("Play in Spotify", "play", "spotify")
        return None

    def my_playlists(self, item: dict | None = None) -> list[dict]:
        """Playlists a song can be added to: Mild Lyrics' always, Spotify's own for its songs while it is there."""
        sp = self.online and (item is None or (item.get("uri") or "").startswith("spotify:track:"))
        return [x for x in self.all_playlists() if x["uri"].startswith("mild:")
                or (sp and (x.get("mine") or x.get("can_add")))]

    def paint_ctx(self, p: QPainter, L: dict) -> None:
        S = self.S
        rows = self.ctx_items()
        it = self.ctx["item"]
        fm = self.fm(14.5, W_.DemiBold)
        hint = {"sub": S(26), "queue": S(70)}       # room for "▸" / "or drag" on the right
        w = min(S(360), max([S(250)] + [S(4 + 34 + 14 + 4) + (S(20) if lbl.startswith("    ") else 0)
                                        + fm.horizontalAdvance(lbl.strip()) + hint.get(a, 0)
                                        for lbl, _i, a in rows if lbl and isinstance(a, str)]))
        h = S(62) + sum(S(9) if not lbl else S(35) for lbl, _i, _a in rows)
        x = max(S(8), min(self.ctx["x"], L["W"] - w - S(8)))
        y = max(S(8), min(self.ctx["y"], L["H"] - h - S(8)))
        r = QRectF(x, y, w, h)
        self.shadow(p, r)
        self.rr(p, r, S(10), QColor(24, 24, 29, 247), self.a(0.14))
        self.hit("ctx_bg", None, r)
        self.text(p, QRectF(x + S(14), y + S(10), w - S(28), S(22)), it.get("name", ""), 15, W_.Bold)
        sub = {"track": "Song", "local": "On this computer", "artist": "Artist", "album": "Album",
               "playlist": "Playlist"}.get(it.get("kind"), "")
        if it.get("sub") and it.get("kind") != "artist":
            sub += " · " + it["sub"]
        self.text(p, QRectF(x + S(14), y + S(30), w - S(28), S(20)), sub, 12.5, W_.Medium, self.a(0.55))
        yy = y + S(56)
        for lbl, ic, act in rows:
            if not lbl:
                p.fillRect(QRectF(x + S(10), yy + S(4), w - S(20), 1), self.a(0.10))
                yy += S(9)
                continue
            rr = QRectF(x + S(4), yy, w - S(8), S(33))
            if self.hot("ctx", act):
                self.rr(p, rr, S(7), self.a(0.09))
            ind = S(20) if lbl.startswith("    ") else 0
            self.icon(p, ic, QRectF(rr.x() + S(10) + ind, rr.center().y() - S(7.5), S(15), S(15)),
                      self.a(0.75 if act == "hide" else 0.92))
            right = hint.get(act, S(14)) if isinstance(act, str) else S(14)
            self.text(p, QRectF(rr.x() + S(34) + ind, rr.y(), rr.width() - S(34) - ind - right, rr.height()),
                      lbl.strip(),
                      14.5, W_.DemiBold, self.a(0.75 if act == "hide" else 0.95))
            if act == "sub":
                self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(10), rr.height()),
                          "▾" if self.ctx.get("sub") else "▸", 13, W_.DemiBold, self.a(0.55),
                          Qt.AlignmentFlag.AlignRight)
            elif act == "queue":
                self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(10), rr.height()), "or drag", 12,
                          W_.Medium, self.a(0.45), Qt.AlignmentFlag.AlignRight)
            self.hit("ctx", act, rr)
            yy += S(35)

    def ctx_do(self, act) -> None:
        it = self.ctx["item"]
        if act == "sub":
            self.ctx["sub"] = not self.ctx.get("sub")
            return
        self.ctx = None
        if isinstance(act, tuple) and act[0] == "pl":
            self.add_to_playlist(act[1], it)
        elif act == "newpl":
            self.new_playlist(it)
        elif act == "pl_rm":
            self.pl_remove(it)
        elif act == "follow":
            self.follow(it)
        elif act == "next":
            self.queue(it, True)
        elif act == "queue":
            self.queue(it)
        elif act == "suggest":
            self.v.listen.suggest(it)
        elif act == "like":
            self.like(it)
        elif act == "artist":
            a = it["artists"][0]
            self.go("artist", {"kind": "artist", "uri": a["uri"], "name": a.get("name", "")})
        elif act == "album":
            self.go("album", {"kind": "album", "uri": it["album_uri"], "name": it.get("album", "")})
        elif act == "song":
            self.go("song", dict(it))
        elif act == "lyrics":
            self.open_words(it)
        elif act == "here":
            self.play_here(it, it.get("_list"))
        elif act == "radio":
            self.song_radio(it)
        elif act == "editor":
            self.time_in_editor(it)
        elif act == "mix":
            self.artist_mix(it)
        elif act == "hide_artist":
            self.hide_artist(it)
        elif act == "album_artist":
            a = (it.get("artists") or [{}])[0]
            uri = it.get("artist_uri") or a.get("uri", "")
            name = a.get("name") or it.get("sub", "").split("·")[0].split(",")[0].strip()
            self.go("artist", {"kind": "artist", "uri": uri, "name": name})
        elif act == "spotify":
            if self.player.active:
                self.player.stand_down()
            if it.get("_ctx") and it.get("kind") == "track":
                self.v.fetcher.request_play_in(it["_ctx"], it["uri"])
            else:
                self.v.fetcher.request_play(it["uri"])
        elif act == "hide":
            self.hide(it)
        elif act == "play":
            self.play(it)
        elif act == "open":
            self.open_item(it)

    def paint_drag(self, p: QPainter) -> None:
        S = self.S
        pos = self.v.mouse_pos
        name = self.drag["item"].get("name", "")
        fm = self.fm(14, W_.Bold)
        r = QRectF(pos.x() + S(12), pos.y() + S(8), min(S(260), fm.horizontalAdvance(name) + S(54)), S(36))
        self.rr(p, r, S(8), QColor(40, 40, 46, 230), self.a(0.18))
        self.icon(p, "music", QRectF(r.x() + S(10), r.center().y() - S(8), S(16), S(16)), self.accent()[1])
        self.text(p, QRectF(r.x() + S(34), r.y(), r.width() - S(42), r.height()), name, 14, W_.Bold)

    def paint_tip(self, p: QPainter) -> None:
        """A "tip" hit's words in a small box under it while the pointer is on it (Pages.link_line:
        a release year's day). Only where it is drawn this frame: a scroll takes it away."""
        h = self.hover
        if not h or h[0] != "tip" or self.ctx or self.popover or self.mouse_pos is None:
            return
        r = next((r for k, pl, r in reversed(self.hits) if k == "tip" and pl == h[1]), None)
        if r is None or not r.contains(self.mouse_pos):
            return
        S, c = self.S, self.content
        box = QRectF(0, 0, self.fm(13, W_.DemiBold).horizontalAdvance(h[1]) + S(24), S(30))
        top = r.bottom() + S(6) if r.bottom() + S(36) < c.bottom() else r.top() - S(36)
        box.moveTo(max(c.left() + S(8), min(r.center().x() - box.width() / 2, c.right() - box.width() - S(8))), top)
        self.shadow(p, box)
        self.rr(p, box, S(7), QColor(40, 40, 46, 240), self.a(0.14))
        self.text(p, box, h[1], 13, W_.DemiBold, align=Qt.AlignmentFlag.AlignHCenter, elide=False)

    def paint_note(self, p: QPainter, L: dict) -> None:
        """The toast with Undo, or the one-time note about the B key."""
        S = self.S
        now = time.monotonic()
        if self.note and self.note[2] > now:
            text, undo, _ = self.note
            fm = self.fm(15, W_.DemiBold)
            w = min(L["W"] - S(40), fm.horizontalAdvance(text) + S(56) + (S(80) if undo else 0))
            r = QRectF(self.content.center().x() - w / 2, L["H"] - L["bar"] - S(80), w, S(50))
            self.shadow(p, r)
            self.rr(p, r, S(10), QColor(40, 40, 46, 235), self.a(0.14))
            self.hit("note_bg", None, r)
            self.text(p, QRectF(r.x() + S(20), r.y(), r.width() - S(110 if undo else 40), r.height()), text,
                      15, W_.DemiBold)
            if undo:
                self.button(p, r.right() - S(10), r.y() + S(9), "Undo", "undo", style="primary", h=32,
                            px=14, right=True)
            return
        self.note = None
        if self.v.home_key_told or self.ob_step is not None or self.v.first_run:
            return
        key = self.v.key_name("browse")
        w = min(L["W"] - S(40), S(530))
        r = QRectF(self.content.center().x() - w / 2, L["H"] - L["bar"] - S(102), w, S(74))
        self.shadow(p, r)
        self.rr(p, r, S(12), QColor(24, 24, 29, 245), self.a(0.16))
        self.hit("note_bg", None, r)
        self.text(p, QRectF(r.x() + S(20), r.y() + S(12), w - S(220), S(24)),
                  f"Home now opens with {key}", 15.5, W_.Bold)
        self.text(p, QRectF(r.x() + S(20), r.y() + S(38), w - S(220), S(22)),
                  "The Home key still works until you pick one in Keys", 13, W_.Medium, self.a(0.62))
        b = self.button(p, r.right() - S(16), r.y() + S(19), "Got it", "key_ok", style="primary", h=36,
                        px=14.5, right=True)
        self.button(p, b.x() - S(8), r.y() + S(19), "Keep Home", "key_keep", h=36, px=14.5, right=True)

    # ---------------------------------------------------------- onboarding
    def ob_rows(self) -> tuple[str, str, list]:
        v = self.v
        ok = v.fetcher.cdp is not None
        steps = [
            ("Welcome to Mild Lyrics",
             "Word-by-word lyrics for whatever you play. With Spotify's debug port open, your library, "
             "charts and suggestions come in too. Everything else works without it.",
             [("Spotify", "Connected" if ok else "Library, charts and suggestions", None,
               "Connected" if ok else "How to connect", "ob_spotify", not ok)]),
            ("Where do you listen?", "Mild Lyrics follows these. You can change it any time from the bottom "
             "of the sidebar.",
             [("Spotify", "The desktop app", None, "", "", False),
              ("Mild Lyrics player", "Plays files from your own folders, no other player needed", None,
               "Choose folder", "ob_folder", False),
              ("Browsers and other players", "YouTube Music, SoundCloud, VLC and the rest, through the "
               "system's media controls", "any_player", "", "", False)]),
            ("How lyrics should look", "All of these are in Settings later too.",
             [("Your sources", "Which sources and syncs to use, in order: Spicy Lyrics · word-by-word, "
               "Unison · word-by-word, Spicy Lyrics · line-by-line…", None, "Choose…", "ob_sources", False),
              ("Romanise non-Latin lyrics", "Japanese, Korean, Chinese and Cyrillic get a Latin line under them",
               "roman", "", "", False),
              ("Key for the home page", f"{v.key_name('browse')}, easier to reach than Home"
               if v.key_name("browse") != "Home" else "Home, as in older versions", None,
               v.key_name("browse"), "ob_key", False)]),
            ("Building your lyric index", "Matching your history to saved and fetched lyrics. You can start "
             "listening while this runs.", []),
        ]
        return steps[self.ob_step]

    def paint_onboarding(self, p: QPainter, L: dict) -> None:
        S = self.S
        p.fillRect(QRectF(0, 0, L["W"], L["H"]), QColor(8, 8, 11, 184))
        self.hits = [h for h in self.hits if h[0] == "never"]
        title, note, rows = self.ob_rows()
        w = min(S(620), L["W"] - S(32))
        fmn = self.fm(15, W_.Medium)
        n_rows = max(1, int(fmn.horizontalAdvance(note) // max(1.0, w - S(56) - S(30))) + 1)
        h = (S(92) + min(3, n_rows) * fmn.height() * 1.35 + S(12) + len(rows) * S(68)
             + (S(70) if self.ob_step == 3 else 0) + S(84))
        r = QRectF((L["W"] - w) / 2, (L["H"] - h) / 2, w, h)
        self.shadow(p, r)
        self.rr(p, r, S(14), QColor(22, 22, 27, 252), self.a(0.14))
        self.hit("ob_bg", None, r)
        x, y = r.x() + S(28), r.y() + S(26)
        self.text(p, QRectF(x, y, w, S(20)), f"STEP {self.ob_step + 1} OF 4", 13, W_.Bold, self.a(0.62))
        self.text(p, QRectF(x, y + S(20), w - S(56), S(40)), title, 28, W_.Black)
        y += S(66)
        y += self.wrap(p, x, y, w - S(56), note, 15, W_.Medium, self.a(0.75), rows=3) + S(12)
        for label, sub, key, act, actk, primary in rows:
            rr = QRectF(r.x() + S(16), y, w - S(32), S(60))
            self.text(p, QRectF(rr.x() + S(12), rr.y() + S(8), rr.width() - S(180), S(24)), label, 16, W_.Bold)
            self.text(p, QRectF(rr.x() + S(12), rr.y() + S(32), rr.width() - S(180), S(20)), sub, 13.5,
                      W_.Medium, self.a(0.62))
            right = rr.right() - S(12)
            if key:
                on = bool(getattr(self.v, key)) if key != "roman" else self.v.roman != "off"
                sw = QRectF(right - S(42), rr.center().y() - S(12), S(42), S(24))
                self.switch(p, sw, on)
                self.hit("ob_toggle", key, rr)
                right = sw.x() - S(10)
            if act:
                self.button(p, right, rr.center().y() - S(17), act, actk, style="primary" if primary else "soft",
                            h=34, px=14, right=True)
            y += S(68)
        if self.ob_step == 3:
            bar = QRectF(x, y + S(8), w - S(56), S(6))
            self.rr(p, bar, S(3), self.a(0.12))
            done = self.ob_pct
            self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * done, bar.height()), S(3), self.accent()[1])
            n = len(self.v.index.songs or [])
            self.text(p, QRectF(x, bar.bottom() + S(8), w, S(22)),
                      f"Done · {n} songs indexed" if done >= 1.0 else
                      f"{int(done * 100)}% · reading the lyrics already on this computer", 13.5, W_.Medium,
                      self.a(0.62))
        fy = r.bottom() - S(64)
        p.fillRect(QRectF(r.x(), fy, w, 1), self.a(0.08))
        dx = r.x() + S(22)
        for i in range(4):
            dw = S(20) if i == self.ob_step else S(8)
            self.rr(p, QRectF(dx, fy + S(29), dw, S(8)), S(4), INK if i == self.ob_step else self.a(0.25))
            dx += dw + S(6)
        b = self.button(p, r.right() - S(20), fy + S(13), "Start listening" if self.ob_step == 3 else "Continue",
                        "ob_next", style="primary", right=True)
        if self.ob_step < 3:
            b = self.button(p, b.x() - S(8), fy + S(13), "Skip setup", "ob_skip", style="ghost", right=True)
        if self.ob_step > 0:
            self.button(p, b.x() - S(8), fy + S(13), "Back", "ob_back", style="ghost", right=True)

    def ob_do(self, kind: str, payload) -> None:
        v = self.v
        if kind == "ob_next":
            if self.ob_step >= 3:
                self.ob_finish()
                return
            self.ob_step += 1
            if self.ob_step == 3:
                self.ob_pct = 0.0 if not v.index.songs else 1.0
                if not v.index.songs and not v.indexing:
                    v.indexing = True
                    v.fetcher.request_index()
        elif kind == "ob_back":
            self.ob_step = max(0, self.ob_step - 1)
        elif kind == "ob_skip":
            self.ob_finish()
        elif kind == "ob_spotify":
            v.show_port_help()
        elif kind == "ob_folder":
            self.add_folder()
        elif kind == "ob_toggle":
            if payload == "roman":
                v.menu_set("roman", "off" if v.roman != "off" else "under")
            elif payload == "any_player":
                v.menu_set("any_player", not v.any_player)
                v.follow_players(say=False)
        elif kind == "ob_key":
            self.set_home_key(keep_home=v.key_name("browse") != "Home")
        elif kind == "ob_sources":                    # setup goes on after; the drawer is over it
            v.show_menu, v.show_help = True, False
            v.dr_tab = "settings"
            v.dr_section_to("Sources")
            v.menu_idx = v.dr_menu_index().get("sync_slot0", v.menu_idx)      # the Syncs, in view

    def ob_finish(self) -> None:
        self.ob_step = None
        self.v.home_onboarded = True
        self.v.home_key_told = True
        self.v.autosave()

    def set_home_key(self, keep_home: bool) -> None:
        km = dict(self.v.keymap or {})
        if keep_home:
            km["browse"], km["blur"] = "Home", "B"
        else:
            km.pop("browse", None)
            km.pop("blur", None)
        self.v.set_keymap(km)

    def chip(self, p: QPainter, r: QRectF, hot: bool = False) -> None:
        """The glass every button over the lyrics sits on: Home, Search, Sing, settings."""
        self.rr(p, r, r.height() / 2, QColor(16, 16, 21, 215 if hot else 160),
                self.a(0.3 if hot else 0.16))

    def paint_entry(self, p: QPainter, W: int, H: int, buttons: bool = True,
                    status: bool = True) -> list:
        """The pills over the lyrics while the mouse moves: Home and Search
        (the buttons), then Sing, the loop and the crossfade (the status)."""
        self.u = max(0.82, min(1.45, min(W / 1440.0, H / 900.0) * 1.05))
        S = self.S
        out = []
        if not buttons:
            return self.paint_status(p, S(20), S(20)) if status else out
        pos = self.v.mouse_pos
        key = self.v.key_name("browse")
        fm = self.fm(14.5, W_.Bold)
        fk = self.fm(12, W_.DemiBold)
        w = S(46) + fm.horizontalAdvance("Home") + (fk.horizontalAdvance(key) + S(18) if key else 0)
        r = QRectF(S(20), S(20), w, S(40))
        hot = r.contains(pos)
        self.chip(p, r, hot)
        self.icon(p, "home", QRectF(r.x() + S(14), r.center().y() - S(8), S(16), S(16)),
                  self.a(1.0 if hot else 0.85))
        self.text(p, QRectF(r.x() + S(38), r.y(), fm.horizontalAdvance("Home") + S(4), r.height()), "Home",
                  14.5, W_.Bold, self.a(1.0 if hot else 0.9), elide=False)
        if key:
            k = QRectF(r.right() - S(12) - fk.horizontalAdvance(key) - S(10), r.center().y() - S(10),
                       fk.horizontalAdvance(key) + S(10), S(20))
            self.rr(p, k, S(6), self.a(0.1))
            self.text(p, k, key, 12, W_.DemiBold, self.a(0.6), Qt.AlignmentFlag.AlignHCenter, elide=False)
        out.append(("home", r))
        s_ = QRectF(r.right() + S(8), r.y(), S(40), S(40))
        hot = s_.contains(pos)
        self.chip(p, s_, hot)
        self.icon(p, "search", s_.adjusted(S(12), S(12), -S(12), -S(12)), self.a(1.0 if hot else 0.85))
        out.append(("search", s_))
        if status:
            out += self.paint_status(p, s_.right() + S(8), s_.y())
        return out

    def paint_status(self, p: QPainter, x: float, y: float) -> list:
        """The status pills from x: Sing, the loop, the crossfade."""
        S = self.S
        out = []
        if getattr(self.v.clock.io, "mine", lambda: False)():
            out += self.paint_sing(p, x, y)
            x = out[-1][1].right() + S(8)
            if out[-1][0] == "sing_level":      # the pill ends past its bar: the level's text
                x += self.fm(12.5, W_.DemiBold).horizontalAdvance("100%") + S(14)
        loop = getattr(self.v, "looper", None)
        if loop is not None and (loop.on or loop.mark is not None):
            out += self.paint_loop(p, x, y, loop)
            x = out[-1][1].right() + S(8)
        fade = self.player.fading() if self.player.active else None
        if fade is not None:
            self.paint_fade(p, x, y, fade)
        return out

    def paint_fade_only(self, p: QPainter, W: int, H: int) -> None:
        """The crossfade pill alone, where the pills start, while the others are hidden."""
        self.u = max(0.82, min(1.45, min(W / 1440.0, H / 900.0) * 1.05))
        fade = self.player.fading()
        if fade is not None:
            self.paint_fade(p, self.S(20), self.S(20), fade)

    def paint_fade(self, p: QPainter, x: float, y: float, fade) -> None:
        """While songs crossfade: a pill saying so, filling as the fade goes."""
        S = self.S
        n, k, why = fade
        said = f"Crossfade {n:.1f} s" + (f" · {why}" if why else "")
        fm = self.fm(12.5, W_.DemiBold)
        r = QRectF(x, y, S(40) + fm.horizontalAdvance(said) + S(14), S(40))
        self.chip(p, r, False)
        tint = QColor(self.accent()[1])
        tint.setAlphaF(0.35)
        self.rr(p, QRectF(r.x() + S(3), r.y() + S(3), (r.width() - S(6)) * k, r.height() - S(6)), S(17), tint)
        self.icon(p, "shuffle", QRectF(x, y, S(40), S(40)).adjusted(S(12), S(12), -S(12), -S(12)), self.a(0.85))
        self.text(p, QRectF(x + S(42), y, fm.horizontalAdvance(said) + S(6), S(40)), said, 12.5,
                  W_.DemiBold, self.a(0.8), elide=False)
        self.v.update()                 # it fills while it lasts

    def paint_loop(self, p: QPainter, x: float, y: float, loop) -> list:
        """The loop's pill, while one is set: its span, and a click ends it."""
        S, pos = self.S, self.v.mouse_pos

        def t(sec: float) -> str:
            return f"{int(sec) // 60}:{int(sec) % 60:02d}"
        off = self.v.track_offset()
        said = (f"{t(loop.span[0] + off)} – {t(loop.span[1] + off)}" if loop.on
                else f"from {t(loop.mark + off)}")
        fm = self.fm(12.5, W_.DemiBold)
        r = QRectF(x, y, S(40) + fm.horizontalAdvance(said) + S(14), S(40))
        hot = r.contains(pos)
        self.chip(p, r, hot)
        tint = self.accent()[1]
        mark = QRectF(x, y, S(40), S(40))
        if loop.on:
            self.rr(p, mark.adjusted(S(4), S(4), -S(4), -S(4)), S(16), tint if not hot else tint.lighter(112))
        self.icon(p, "repeat", mark.adjusted(S(12), S(12), -S(12), -S(12)),
                  DARK if loop.on else self.a(1.0 if hot else 0.85))
        self.text(p, QRectF(mark.right() + S(2), y, fm.horizontalAdvance(said) + S(6), S(40)), said, 12.5,
                  W_.DemiBold, self.a(0.95 if hot else 0.75), elide=False)
        return [("loop", r)]

    def paint_sing(self, p: QPainter, x: float, y: float) -> list:
        """The Sing pill beside Search: the mic switches it (lit while on),
        and while it is on a bar sets how much of the vocal stays."""
        S, v = self.S, self.v
        on, pos = bool(v.home_sing), v.mouse_pos
        pct = v.sing_drag if v.sing_drag is not None else int(v.home_sing_vocal)
        fm = self.fm(12.5, W_.DemiBold)
        lw = fm.horizontalAdvance("100%") + S(2)
        r = QRectF(x, y, S(40) + (S(116) + lw if on else 0), S(40))
        mic = QRectF(x, y, S(40), S(40))
        over = mic.contains(pos)
        self.chip(p, r, over and not on)
        tint = self.accent()[1]
        if on:                              # the same glass as its neighbours; only the mic is lit
            self.rr(p, mic.adjusted(S(4), S(4), -S(4), -S(4)), S(16),
                    tint if not over else tint.lighter(112))
        self.icon(p, "mic", mic.adjusted(S(12), S(12), -S(12), -S(12)),
                  DARK if on else self.a(1.0 if over else 0.85))
        out = [("sing", mic)]
        if on:
            bar = QRectF(mic.right() + S(6), r.center().y() - S(2), S(92), S(4))
            hot = v.sing_drag is not None or bar.adjusted(-S(6), -S(12), S(6), S(12)).contains(pos)
            self.rr(p, bar, S(2), self.a(0.18))
            done = QRectF(bar.x(), bar.y(), bar.width() * pct / 100.0, bar.height())
            self.rr(p, done, S(2), tint)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(INK)
            p.drawEllipse(QPointF(done.right(), bar.center().y()), S(6 if hot else 4.5), S(6 if hot else 4.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            self.text(p, QRectF(bar.right() + S(8), r.y(), lw, r.height()), f"{pct}%", 12.5, W_.DemiBold,
                      self.a(0.95 if hot else 0.7), Qt.AlignmentFlag.AlignRight, elide=False)
            out.append(("sing_level", bar.adjusted(-S(6), -S(14), S(6), S(14))))
        return out

    # ------------------------------------------------------------ mini
    def enter_mini(self) -> None:
        """The mini player: a window of its own, the big one hidden until it closes."""
        v = self.v
        if self.mini:
            return
        self.mini = True
        self._mini_was = v.isFullScreen()
        self.mini_win = MiniWindow(self)
        self.mini_win.show()
        if v.home_mini_top:
            QTimer.singleShot(400, lambda: self.mini_win is not None
                              and v.keep_window_above(self.mini_win, True))
        # Hidden, not minimised: KWin left a minimise request on screen.
        v.hide()
        v.rest_lyrics_soon()

    def exit_mini(self) -> None:
        v = self.v
        if not self.mini:
            return
        self.mini = False
        win, self.mini_win = self.mini_win, None
        if win is not None:
            if win._settle.isActive():      # a move or resize still settling: kept before it goes
                win._settle.stop()
                win._landed()
            DS.kwin_unload(win._script)
            win.hide()
            win.deleteLater()
        if self._mini_was:
            v.enter_fullscreen()
        else:
            v.showNormal()
        # KWin's keepAbove went with the surface the hide threw away.
        if getattr(v, "on_top", False) and QApplication.platformName().startswith("wayland"):
            v.keep_window_above(v, True)
        v.raise_()
        v.activateWindow()

    def mini_pos(self) -> float:
        """The lyric's own time, off the clock: the big window's frames stop while it is hidden."""
        v = self.v
        ed = v.editor_position()
        clock = ed - v.track_offset() if ed is not None else v.clock.position()   # as LyricsView.position
        return clock - v.track_offset()

    def mini_lines(self) -> tuple[str, str, float]:
        """The sung line, the next one, and how far through the first it is."""
        st = self.mini_state()
        if st is None:
            return (self.v.status_text or "…", "", 0.0)
        lead, _bg, nxt, pos = st
        start = lead.get("start")
        span = max(0.01, float(lead.get("end") or (start or 0) + 1) - float(start or 0))
        f = max(0.0, min(1.0, (pos - float(start)) / span)) if start is not None else 0.0
        return lead.get("text", ""), (nxt or {}).get("text", ""), f

    def mini_follow(self, lines: list, leads: list, pos: float) -> int:
        """Which of `leads` (indices into `lines`) the song is on. Unsynced lyrics have no
        times: there it moves through them with the song's progress."""
        if not any(lines[i].get("start") is not None for i in leads):
            f = self.v.static_progress() if hasattr(self.v, "static_progress") else None
            return 0 if f is None else max(0, min(len(leads) - 1, round(f * (len(leads) - 1))))
        k = 0
        for n, i in enumerate(leads):
            if (lines[i].get("start") or 0) <= pos:
                k = n
            else:
                break
        return k

    def mini_browsing(self) -> bool:
        """Whether a hand scroll still holds the mini player's column."""
        return time.monotonic() < self.mini_hold

    def mini_wheel(self, dy: float) -> None:
        """The wheel over the mini player: the column moves by pixels (it glides there), held a
        few seconds, then glides back to the song."""
        if not self.v.lines:
            return
        self.mini_goal -= dy * 0.5 * self.u                # a notch (120) is ~60px
        self.mini_hold = time.monotonic() + float(getattr(self.v, "HAND_HOLD", 4.0))

    def mini_jump(self, start) -> None:
        """A line clicked in the mini player: the song goes there, and the lines follow it again."""
        self.mini_hold = 0.0
        if isinstance(start, (int, float)):
            self.v.jump_to_line(float(start))
            self.v.user_scroll_until = 0.0

    def mini_state(self):
        """(lead line, its ad-libs, next lead line, lyric time) -- or None with no lyric."""
        lines = self.v.lines or []
        leads = [i for i, ln in enumerate(lines) if not ln.get("background") and not ln.get("credits")
                 and (ln.get("text") or "").strip()]
        if not leads:
            return None
        pos = self.mini_pos()
        k = self.mini_follow(lines, leads, pos)
        cur = leads[k]
        stop = leads[k + 1] if k + 1 < len(leads) else len(lines)
        bg = [ln for ln in lines[cur + 1:stop] if ln.get("background") and (ln.get("text") or "").strip()]
        nxt = lines[leads[k + 1]] if k + 1 < len(leads) else None
        return lines[cur], bg, nxt, pos

    def mini_leads(self) -> list:
        """The lyric's lead lines, in order: what mini_state steps through."""
        return [ln for ln in self.v.lines or [] if not ln.get("background") and not ln.get("credits")
                and (ln.get("text") or "").strip()]

    def mini_credit_due(self, pos: float, leads: list):
        """"start" before the first line with Credits on top, "end" once the singing is over, else None."""
        if not any(ln.get("credits") for ln in self.v.lines or []):
            return None
        starts = [ln["start"] for ln in leads if isinstance(ln.get("start"), (int, float))]
        if getattr(self.v, "credits_top", False):
            return "start" if starts and pos < min(starts) else None
        ends = [t for ln in leads for t in [ln.get("end", ln.get("start"))] if isinstance(t, (int, float))]
        return "end" if ends and pos >= max(ends) else None

    def mini_credit(self, p: QPainter, x: float, y: float, w: float, bottom: float, alpha: float,
                    draw: bool = True, clip: QRectF | None = None) -> float:
        """The credit block's rows, wrapped, as far as `bottom`; returns the y under them
        (`draw` False: only measured, for the column's layout). The block's credit_links are
        links here as in the lyrics view: Spicy Lyrics' makers and uploaders to their pages, as
        its terms ask, and "Lyrics from Unison" to the song on Unison with its submitter, as
        Unison's do; hits only where the column shows them (`clip`)."""
        block = next((ln for ln in self.v.lines or [] if ln.get("credits")), None)
        px, wt = 12.5, W_.Medium
        fm = self.fm(px, wt)
        lh = fm.height() * 1.3
        rows = list((block or {}).get("credits") or ())
        links = list((block or {}).get("credit_links") or ())
        for n, row in enumerate(rows):
            fit = int((bottom - y) // lh)
            if fit < 1:
                break
            text = " ".join(str(row).split())
            hot = [(" ".join(str(t).split()), str(u)) for t, u in (links[n] if n < len(links) else ())
                   if str(t).strip() and str(u).startswith("https://")]
            if not hot or not draw:
                y += self.wrap(p, x, y, w, text, px, wt, self.a(alpha), min(3, fit), 1.3,
                               draw=draw) + self.S(2)
                continue
            y += self.mini_link_rows(p, x, y, w, text, hot, fm, lh, alpha, min(3, fit), clip) + self.S(2)
        return y

    def mini_link_rows(self, p: QPainter, x: float, y: float, w: float, text: str, hot: list,
                       fm, lh: float, alpha: float, rows: int, clip: QRectF | None) -> float:
        """One credit row wrapped as Home.wrap does it, its linked names lit and underlined on
        hover and opened on a click ("web" links, Home.open_item); returns the height used."""
        lines, cur = [], ""
        for wd in text.split():
            t = (cur + " " + wd).strip()
            if fm.horizontalAdvance(t) <= w or not cur:
                cur = t
            else:
                lines.append(cur)
                cur = wd
        if cur:
            lines.append(cur)
        whole = list(lines[:rows])           # unelided, for where each name falls
        if len(lines) > rows:
            lines = lines[:rows]
            lines[-1] = fm.elidedText(lines[-1] + " \u2026", Qt.TextElideMode.ElideRight, w)
        # Each name's place in the whole row, so one wrapped onto the next line is a link on both
        # (the rows are its words joined by single spaces, as text is).
        spans, at = [], 0
        for name, url in hot:
            k = text.find(name, at)
            if k >= 0:
                at = k + len(name)
                spans.append((k, at, {"kind": "web", "name": name, "url": url}))
        px, wt = 12.5, W_.Medium
        off = 0
        for i, ln in enumerate(lines):
            ry = y + i * lh
            self.text(p, QRectF(x, ry, w, lh), ln, px, wt, self.a(alpha))
            full = whole[i]
            shown = fm.horizontalAdvance(ln) if ln != full else None   # elided: cut at the "…"
            for k0, k1, bit in spans:
                s0, s1 = max(k0, off) - off, min(k1, off + len(full)) - off
                if s1 <= s0:
                    continue
                piece = full[s0:s1].strip()
                if not piece:
                    continue
                s0 += len(full[s0:s1]) - len(full[s0:s1].lstrip())
                lx = x + fm.horizontalAdvance(full[:s0])
                pw = fm.horizontalAdvance(piece)
                if shown is not None:
                    pw = min(pw, x + shown - fm.horizontalAdvance(" \u2026") - lx)
                    if pw <= 0:
                        continue
                r = QRectF(lx, ry, pw, lh)
                on = self.hot("link", bit)
                if on:
                    p.save()
                    p.setClipRect(r, Qt.ClipOperation.IntersectClip)
                    self.text(p, QRectF(lx, ry, w, lh), piece, px, wt, self.a(min(1.0, alpha + 0.4)),
                              elide=False)
                    p.restore()
                p.fillRect(QRectF(lx, ry + (lh + fm.height()) / 2 - self.S(2), pw, 1),
                           self.a(0.6 if on else 0.25))
                if clip is None or clip.contains(r):
                    self.hit("link", bit, r)
            off += len(full) + 1
        return lh * len(lines)

    def sweep(self, p: QPainter, x: float, y: float, w: float, ln: dict, pos: float, px: float,
              weight, lit: QColor, dim: QColor, rows: int = 2, draw: bool = True) -> float:
        """A line laid out word by word and filled syllable by syllable; returns its height.
        A duet's second voice (`opposite`) hangs off the right, as in the lyrics view."""
        try:
            pieces = [pc for pc in self.v.pieces_of(ln) if pc[2]]
        except Exception:                                   # noqa: BLE001
            pieces = [(ln.get("start"), ln.get("end"), ln.get("text", ""), False)]
        # Wrapped a word at a time: syllables joined to the next one ("toge|ther") stay on one row.
        words, cur = [], []
        for pc in pieces:
            cur.append(pc)
            if not pc[3]:
                words.append(cur)
                cur = []
        if cur:
            words.append(cur)
        for _ in range(4):
            fm = self.fm(px, weight)
            space = fm.horizontalAdvance(" ")
            lay, cx, row = [], 0.0, 0
            for word in words:
                tws = [fm.horizontalAdvance(pc[2]) for pc in word]
                if cx > 0 and cx + sum(tws) > w:
                    row, cx = row + 1, 0.0
                for (s_, e_, t, joined), tw in zip(word, tws):
                    if cx > 0 and cx + tw > w:          # a word wider than the row
                        row, cx = row + 1, 0.0
                    lay.append((row, cx, tw, s_, e_, t))
                    cx += tw + (0.0 if joined else space)
            if row < rows or px <= 11:
                break
            px *= 0.86
        f = self.font(px, weight)
        fm = self.fm(px, weight)
        lh = fm.height() * 1.12
        if not draw:
            return min(rows, (lay[-1][0] + 1) if lay else 1) * lh
        p.setFont(f)
        ends: dict = {}
        for row, cx, tw, *_ in lay:
            ends[row] = max(ends.get(row, 0.0), cx + tw)
        right = bool(ln.get("opposite"))
        for row, cx, tw, s_, e_, t in lay:
            if row >= rows:
                break
            r = QRectF(x + (w - ends[row] if right else 0.0) + cx, y + row * lh, tw + 2, lh)
            if s_ is None or e_ is None:
                frac = 1.0 if (ln.get("start") or 0) <= pos else 0.0
            else:
                frac = max(0.0, min(1.0, (pos - s_) / max(0.01, e_ - s_)))
            al = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            if frac <= 0.0 or frac >= 1.0:
                p.setPen(lit if frac >= 1.0 else dim)
            else:
                # One pass with a soft edge: drawing the word twice (dim, then lit clipped)
                # left a grey fringe round every lit glyph and cut letters in half.
                soft = min(0.35, max(0.08, fm.horizontalAdvance("n") / max(1.0, tw)))
                g = QLinearGradient(QPointF(r.x(), 0), QPointF(r.x() + tw, 0))
                g.setColorAt(max(0.0, frac - soft / 2), lit)
                g.setColorAt(min(1.0, frac + soft / 2), dim)
                p.setPen(QPen(QBrush(g), 1))
            p.drawText(r, al, t)
        used = min(rows, (lay[-1][0] + 1) if lay else 1)
        return used * lh

    @staticmethod
    def mix(a: QColor, b: QColor, t: float) -> QColor:
        t = max(0.0, min(1.0, t))
        return QColor(*(int(round(x + (y - x) * t)) for x, y in zip(a.getRgb(), b.getRgb())))

    def mini_column(self, p: QPainter, x: float, top: float, bottom: float, lw: float, rows: int,
                    light: QColor, pos: float, due=None) -> None:
        """Every line in one column that glides: the sung line grows to full size at the top as
        the one before it shrinks and slides up out of view, and the wheel moves it by pixels.
        Lines are laid out at the sung line's size and scaled down, so a size change is smooth.
        Unsynced lyrics: all one size, the column moving down with the song's progress.
        The credit block is in the column where the lyrics view has it, under the last line
        (above the first with Credits on top), dim until it is due (mini_credit_due): "start"
        holds the column at the top, "end" glides the credits up to it."""
        at_top = due == "start"
        S, v = self.S, self.v
        lines = v.lines or []
        now = time.monotonic()
        dt = max(0.0, min(0.1, now - self._mini_t)) if self._mini_t else 0.0
        self._mini_t = now
        doc = (id(lines), len(lines), int(lw))
        fresh = doc[:2] != (self._mini_doc or (None, None, 0))[:2]
        if doc != self._mini_doc or len(self._mini_h) > 4000:
            self._mini_doc, self._mini_h = doc, {}
        if fresh:
            self.mini_act, self.mini_hold = {}, 0.0
        leads = [i for i, ln in enumerate(lines) if not ln.get("background") and not ln.get("credits")
                 and (ln.get("text") or "").strip()]
        if not leads:
            return
        timed = any(lines[i].get("start") is not None for i in leads)
        focus = leads[self.mini_follow(lines, leads, pos)] if timed and not due else -1
        adlibs = bool(v.home_mini_adlibs)
        BIG = 19.0
        ease_a = 1.0 - math.exp(-dt * 10.0) if dt else 1.0
        # Lay out: (line, top in the column, scaled height, scale, act, lead it hangs off)
        items, cy, owner, gap = [], 0.0, -1, S(4)
        for i, ln in enumerate(lines):
            if ln.get("credits"):
                want = 1.0 if due else 0.0
                a = self.mini_act.get(id(ln), want if fresh else 0.0)
                a = want if abs(want - a) < 0.004 else a + (want - a) * ease_a
                self.mini_act[id(ln)] = a
                key = ("credits", tuple(map(str, ln["credits"])), int(lw))
                h = self._mini_h.get(key)
                if h is None:
                    h = self._mini_h[key] = self.mini_credit(p, 0, 0, lw, 1e6, 0.0, draw=False)
                if items:
                    cy += S(6)                              # set off from the last line
                items.append((ln, cy, h, 1.0, a, -1))
                cy += h + S(6)
                continue
            if not (ln.get("text") or "").strip():
                continue
            if ln.get("background"):
                if not adlibs or owner < 0:
                    continue
                a = self.mini_act.get(id(lines[owner]), 0.0)
                sc, r_, wt = 13.5 / BIG, 1, W_.Bold
            else:
                owner = i
                want = 1.0 if i == focus else 0.0
                a = self.mini_act.get(id(ln), want if fresh else 0.0)
                a = want if abs(want - a) < 0.004 else a + (want - a) * ease_a
                self.mini_act[id(ln)] = a
                sc = (16.0 if not timed else 14.0 + 5.0 * a) / BIG
                r_, wt = rows, W_.Black
            w_ = lw / sc
            key = (id(ln), int(w_), r_, wt)
            h = self._mini_h.get(key)
            if h is None:
                h = self._mini_h[key] = self.sweep(p, 0, 0, w_, ln, pos, BIG, wt, INK, INK, r_, draw=False)
            items.append((ln, cy, h * sc, sc, a, owner))
            cy += h * sc + (S(2) if lines[i + 1:i + 2] and lines[i + 1].get("background") else gap)
        total = cy
        area = bottom - top
        # Where the column wants to be.
        if self.mini_browsing():
            self.mini_goal = max(-S(20), min(self.mini_goal, max(0.0, total - S(30))))
        elif due == "end":
            self.mini_goal = next((t for ln, t, *_ in items if ln.get("credits")), 0.0)
        elif at_top:
            self.mini_goal = 0.0
        elif timed:
            self.mini_goal = next((t for ln, t, *_ in items if ln is lines[focus]), 0.0) if focus >= 0 else 0.0
        else:
            f = v.static_progress() if hasattr(v, "static_progress") else None
            self.mini_goal = (f or 0.0) * max(0.0, total - area * 0.6)
        gap_ = self.mini_goal - self.mini_y
        if fresh or not dt or (abs(gap_) > area * 2.5 and not self.mini_browsing()):
            self.mini_y = self.mini_goal                    # a new song or a long seek: there at once
        else:
            self.mini_y += gap_ * (1.0 - math.exp(-dt * 9.0))
        # Draw what shows, fading at the edges of the area.
        p.save()
        p.setClipRect(QRectF(0, top, x * 2 + lw, area))
        edge = S(16)
        for ln, t, h, sc, a, own in items:
            sy = top + t - self.mini_y
            if sy + h < top or sy > bottom:
                continue
            fade = min(1.0, (sy + h - top) / edge, (bottom - sy) / edge) if h > 0 else 1.0
            if ln.get("credits"):
                p.save()
                p.setOpacity(max(0.0, fade))
                self.mini_credit(p, x, sy, lw, 1e6, 0.3 + 0.2 * a,
                                 clip=QRectF(0, top, x * 2 + lw, area))
                p.restore()
                continue
            timed_ln = isinstance(ln.get("start"), (int, float))
            hot = timed_ln and self.hot("mini_line", float(ln["start"]))
            if not timed:
                lit = dim = self.a(0.78)
            elif ln.get("background"):
                lit = self.mix(self.a(0.28), self.a(0.85, light), a)
                dim = self.a(0.25)
            else:
                base = self.a(0.55 if hot else 0.32)
                lit, dim = self.mix(base, light, a), self.mix(base, self.a(0.38), a)
            p.save()
            p.setOpacity(max(0.0, fade))
            p.translate(x, sy)
            p.scale(sc, sc)
            self.sweep(p, 0, 0, lw / sc, ln, pos, BIG, W_.Bold if ln.get("background") else W_.Black,
                       lit, dim, 1 if ln.get("background") else rows)
            p.restore()
            if timed_ln and h > 0:                          # an unsynced line has nowhere in the song to go
                self.hit("mini_line", float(ln["start"]),
                         QRectF(x, sy, lw, h).intersected(QRectF(x, top, lw, area)))
        p.restore()

    def paint_mini(self, p: QPainter, W: int, H: int) -> None:
        keep, self.hits = self.hits, []
        self.u = max(0.75, min(2.0, W / 400.0))
        S = self.S
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.paint_ground(p, W, H)
        p.fillRect(QRectF(0, 0, W, H), QColor(16, 16, 21, 110))
        pad = S(14)
        it = self.np_item()
        art = QRectF(pad, pad, S(64), S(64))
        if self.v.art_full is not None and not self.player.active:
            path = QPainterPath()
            path.addRoundedRect(art, S(8), S(8))
            p.save()
            p.setClipPath(path)
            p.drawPixmap(art, self.v.art_full, QRectF(self.v.art_full.rect()))
            p.restore()
        else:
            self.cover(p, art, it["art"], S(8), it["name"])
        self.hit("mini_exit", None, art)
        tx = art.right() + S(12)
        tw = W - tx - S(84)
        self.text(p, QRectF(tx, art.y() + S(8), tw, S(24)), it["name"] or "Nothing playing", 16, W_.Bold)
        self.text(p, QRectF(tx, art.y() + S(34), tw, S(20)), self.who(it), 13, W_.Medium, self.a(0.6))
        top = bool(self.v.home_mini_top)
        b = QRectF(W - pad - S(30), pad, S(30), S(30))
        self.rr(p, b, S(15), self.a(0.18 if self.hot("mini_exit2") else 0.10))
        self.icon(p, "expand", b.adjusted(S(8), S(8), -S(8), -S(8)))
        self.hit("mini_exit2", None, b)
        b2 = QRectF(b.x() - S(34), pad, S(30), S(30))
        self.rr(p, b2, S(15), INK if top else self.a(0.10))
        self.icon(p, "pin", b2.adjusted(S(8), S(8), -S(8), -S(8)), DARK if top else INK)
        self.hit("mini_pin", None, b2)
        ctl_y = H - pad - S(38)
        y = art.bottom() + S(12)
        room = ctl_y - S(6) - y
        _acc, light = self.accent()
        st = self.mini_state()
        lw = W - 2 * pad
        if st is None:
            self.text(p, QRectF(pad, y, lw, S(26)), self.v.status_text or "…", 16, W_.Bold, self.a(0.5))
        else:
            pos = st[3]
            bottom = ctl_y - S(4)
            due = None if self.mini_browsing() else self.mini_credit_due(pos, self.mini_leads())
            rows = 1 if room <= S(84) else 2 if room <= S(150) else 3
            if getattr(self.v, "_sung", None) is not None:
                light = QColor(255, 255, 255)        # Text ▸ Sung colour: white, as in the lyrics view
            self.mini_column(p, pad, y, bottom, lw, rows, light, pos, due)
        cy = ctl_y + S(19)
        playing = self.v.song_playing()
        self.button(p, pad - S(2), cy - S(17), "", "t_prev", icon="prev", style="ghost", h=34)
        bp_ = QRectF(pad + S(38), cy - S(19), S(38), S(38))
        self.rr(p, bp_, S(19), INK)
        self.icon(p, "pause" if playing else "play", bp_.adjusted(S(10), S(10), -S(10), -S(10)), DARK)
        self.hit("t_play", None, bp_)
        self.button(p, pad + S(80), cy - S(17), "", "t_next", icon="next", style="ghost", h=34)
        bar = QRectF(pad + S(124), cy - S(2), W - pad * 2 - S(124) - S(52), S(4))
        self.seek_bar(p, bar, S(18))
        self.hit("seek", bar, bar.adjusted(0, -S(8), 0, S(8)))
        ln_ = float((self.v.clock.meta or {}).get("length", 0) or 0)
        left = max(0.0, ln_ - self.v.song_position())
        self.text(p, QRectF(bar.right() + S(6), cy - S(10), S(48), S(20)), "-" + fmt_ms(left * 1000) if ln_ else "",
                  12.5, W_.DemiBold, self.a(0.55), Qt.AlignmentFlag.AlignRight)
        grip = QRectF(W - S(14), H - S(14), S(14), S(14))
        p.setPen(QPen(self.a(0.3), 1))
        for k in (4, 8, 12):
            p.drawLine(QPointF(W - S(k), H - 1), QPointF(W - 1, H - S(k)))
        self.hit("mini_grip", None, grip)
        self.mhits, self.hits = self.hits, keep

    # =============================================================== input
    def at(self, pos):
        for kind, payload, r in reversed(self.hits):
            if r.contains(pos):
                return (kind, payload)
        return None

    def move(self, pos) -> None:
        h = self.at(pos)
        if self.press_at is not None and self.pressed and self.pressed[0] == "vol":
            r = next((r for k, _p, r in reversed(self.hits) if k == "vol"), None)     # dragged along the bar
            if r is not None:
                self.player.set_volume(max(0.0, min(1.0, (pos.x() - r.x()) / max(1.0, r.width()))))
                self.v.update()
        if self.press_at is not None and self.pressed and self.pressed[0].startswith("fxd_"):
            self.fx_drag(self.pressed, pos)
            return
        if self.press_at is not None and self.pressed and not (self.drag and self.drag.get("live")):
            item = self.pressed[1] if isinstance(self.pressed[1], dict) else None
            if (item and item.get("kind") in ("track", "local", "album", "playlist")
                    and (pos - self.press_at).manhattanLength() > 8):
                self.drag = {"item": item, "live": True}
        self.mouse_pos = pos
        under = next((k for k, r, most, _a in reversed(self.scrollers) if most > 0 and r.contains(pos)), None)
        if under != self._under:                    # a shelf's arrows show while the pointer is on it
            self._under = under
            self.v.update()
        if hit_key(h) != hit_key(self.hover):
            self.hover = h
            self.v.update()
            self.warm(h)
        if self.drag and self.drag.get("live"):
            self.v.update()
        field = self.page == "search" and self.v.bq_field.under(pos)
        self.v.set_cursor(Qt.CursorShape.IBeamCursor if field else
                          Qt.CursorShape.PointingHandCursor if h and not h[0].endswith("_bg") and h[0] != "tip"
                          else Qt.CursorShape.ArrowCursor)

    def press(self, ev) -> None:
        pos = ev.position()
        right = ev.button() == Qt.MouseButton.RightButton
        if self.ob_step is not None:
            h = self.at(pos)
            if h and h[0].startswith("ob_") and h[0] != "ob_bg":
                self.ob_do(*h)
            self.v.update()
            return
        h = self.at(pos)
        if self.ctx and (not h or not h[0].startswith("ctx")):
            self.ctx = None
            self.v.update()
            if not right:
                return
        if self.popover and (not h or not h[0].startswith("pop")) and (not h or h[0] != "follow"):
            self.popover = False
            self.v.update()
            return
        if self.page == "search" and self.v.bq_field.press(
                pos, bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)):
            self.v.field_drag = self.v.bq_field
            return
        if right:
            if h and h[0] in ("vol", "t_fx"):          # the enhancer, by the volume (MusicBee's way)
                self.v.fx_menu()
                return
            if h and h[0] == "lyr_line":
                self.copy_menu(h[1][1], ev.globalPosition().toPoint())
                return
            if h and isinstance(h[1], dict) and h[1].get("kind") in ("track", "local", "album", "artist",
                                                                       "playlist"):
                self.ctx = {"x": pos.x(), "y": pos.y(), "item": h[1], "sub": False}
                self.v.update()
            return
        self.press_at, self.pressed = pos, h
        if h and h[0].startswith("fxd_"):
            self.fx_drag(h, pos)

    def release(self, ev) -> None:
        pos = ev.position()
        h, self.pressed, self.press_at = self.pressed, None, None
        if self.drag and self.drag.get("live"):
            item = self.drag["item"]
            self.drag = None
            target = next((pl for pl, r in reversed(self.drops) if r.contains(pos)), None)
            if target:
                if target["to"] == "queue":
                    self.queue(item)
                elif target.get("to") == "row":
                    self.pl_drop(item, target["i"])
                elif target["pl"]["uri"] == "liked":
                    if self.is_liked(item):
                        self.say("Already in Liked songs")
                    else:
                        self.like(item)
                else:
                    self.add_to_playlist(target["pl"], item)
            self.v.update()
            return
        if h is None or hit_key(self.at(pos)) != hit_key(h):
            return
        self.click(*h, pos=pos)
        self.v.update()

    def double(self, ev) -> None:
        h = self.at(ev.position())
        if h and h[0] == "row" and isinstance(h[1], dict):
            pass

    def click(self, kind: str, payload, pos=None) -> None:
        v = self.v
        if kind.startswith("ctx"):
            if kind == "ctx":
                self.ctx_do(payload)
            return
        if kind.startswith("pop"):
            self.pop_do(kind, payload)
            return
        if kind.startswith("fxd_"):         # the Sound page's sliders: set as they were dragged
            return
        if kind.startswith("fx_"):
            self.fx_click(kind, payload)
            return
        if kind == "nav":
            self.go(payload)
            if payload == "search":
                self.v.bq_field.select_all()
        elif kind == "side_pl":
            self.go("liked" if payload["uri"] == "liked" else "playlist",
                    None if payload["uri"] == "liked" else payload)
        elif kind == "settings":
            v.show_menu, v.show_help = True, False
            v.dr_tab = "settings"
            v.dr_section_to("Home")
        elif kind == "follow":
            self.popover = not self.popover
        elif kind == "listen":
            from PyQt6.QtGui import QCursor
            v.listen_menu(QCursor.pos())
        elif kind == "lyrics":
            self.open_lyrics()
        elif kind == "lcd":
            if v.clock.tid or self.player.active:
                self.go("song", self.np_item_full())      # the song's page, not the lyrics
        elif kind == "np_artist":
            self.open_item(payload)
        elif kind == "t_play":
            v.player_do("PlayPause")
        elif kind == "t_prev":
            v.skip_at = time.monotonic()
            v.player_do("Previous")
        elif kind == "t_next":
            v.skip_at = time.monotonic()
            v.player_do("Next")
        elif kind == "t_queue":
            self.toggle_queue()
        elif kind == "t_mini":
            self.enter_mini()
        elif kind == "t_devices":
            v.connect_menu()                # Mild Connect: where it plays, and moving it
        elif kind == "t_fx":
            v.fx_menu()                     # the Stereo Enhancer's popover
        elif kind == "t_shuffle":
            self.player.set_shuffle(not self.player.shuffle)
            v.home_shuffle = self.player.shuffle
        elif kind == "t_repeat":
            self.player.repeat = v.home_repeat = {"off": "all", "all": "one", "one": "off"}[self.player.repeat]
        elif kind == "vol" and pos is not None:
            r = next(r for k, _p, r in reversed(self.hits) if k == "vol")
            self.player.set_volume((pos.x() - r.x()) / max(1.0, r.width()))
        elif kind == "seek" and pos is not None:
            f = max(0.0, min(1.0, (pos.x() - payload.x()) / max(1.0, payload.width())))
            ln = float((v.clock.meta or {}).get("length", 0) or 0)
            if ln:
                v.seek_song(f * ln)
        elif kind == "heart":
            self.like(payload)
        elif kind == "undo":
            if self.note and self.note[1]:
                self.note[1]()
            self.note = None
        elif kind == "key_ok":
            v.home_key_told = True
            v.autosave()
        elif kind == "key_keep":
            self.set_home_key(keep_home=True)
            v.home_key_told = True
            v.autosave()
            self.say("Home stays on the Home key; B is the depth blur again")
        else:
            self.click_page(kind, payload, pos)

    def pop_do(self, kind: str, payload) -> None:
        v = self.v
        rows = getattr(self, "_pop_rows", [])
        if kind == "pop_any":
            v.menu_set("any_player", not v.any_player)
            v.follow_players(say=False)
        elif kind == "pop_auto":
            self.set_pin(None)
            self.say("Following whoever plays")
        elif kind == "pop_pick":
            row = next((r for r in rows if r["who"] == payload), None)
            if self.pinned() and self.pinned() != payload:
                self.set_pin(None)
            if payload == "mild":
                if self.player.current is not None:
                    self.player.active = True
                else:
                    self.go("local")
            elif row is not None:
                if self.player.active:
                    self.player.stand_down()
                if row.get("sess") is not None:
                    row["sess"].who = row["who"]
        elif kind == "pop_pin":
            row = next((r for r in rows if r["who"] == payload), None)
            if row is None:
                return
            if self.pinned() == payload:
                self.set_pin(None)
                self.say(f"Unpinned {row['name']}: following whoever plays")
            else:
                self.set_pin(row)
                self.say(f"Pinned to {row['name']}: other players are not followed")

    def pinned(self) -> str:
        ov = self.overlay()
        return (ov.pinned or "") if ov is not None else ""

    def set_pin(self, row) -> None:
        ov = self.overlay()
        if ov is None:
            return
        if row is None:
            ov.pin(None)
        else:
            ov.pin(row["who"], row["name"])

    def warm(self, h) -> None:
        """The pointer is on an artist: ask for their page now, behind anything a page waits
        on, so a click finds it read (it took the page's whole first second, and YouTube's
        top songs another two)."""
        if not h or h[0] not in ("item", "link") or not isinstance(h[1], dict):
            return
        it = h[1]
        uri = it.get("uri") or ""
        if it.get("_single") and uri and not self.offline and not (uri.startswith("spotify:") and not self.online):
            self.src(uri).album(uri, first=False)       # a single: its song, for open_single
            return
        if it.get("kind") != "artist" or self.offline:
            return
        if uri and not (uri.startswith("spotify:") and not self.online):
            self.src(uri).artist(uri, first=False)
        if it.get("name"):
            self.yt.artist_top(it["name"])

    def release_pin_for(self, target: str) -> None:
        """Playing something picked here is choosing a player: a pin on another one gives way."""
        pin = self.pinned()
        if pin and pin != target:
            self.set_pin(None)

    side_scroll = 0.0
    _side_max = 0.0
    _side_box = None

    def wheel(self, ev) -> None:
        if self.ob_step is not None or self.ctx:
            return
        b = self._side_box
        if b is not None and b.contains(ev.position()):
            self.side_scroll = max(0.0, min(self._side_max, self.side_scroll - ev.angleDelta().y() * 0.5))
            self.v.update()
            return
        dx, dy = ev.angleDelta().x(), ev.angleDelta().y()
        shift = bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        now_ = time.monotonic()
        paging = now_ - getattr(self, "_page_wheel_at", 0.0) < 0.6
        for key, r, most, axis in reversed(self.scrollers):
            if most <= 0 or not r.contains(ev.position()):
                continue
            if axis == "y" and paging:
                # The page is being scrolled and a box (the song page's lyrics) came under the
                # pointer: the page goes on. A box takes the wheel only when it starts there.
                continue
            # A shelf takes a sideways swipe, or Shift and the wheel; the wheel alone still
            # scrolls the page. A box down takes the wheel until its end, then the page does.
            d = (dx or (dy if shift else 0)) if axis == "x" else (0 if shift else dy)
            if not d:
                continue
            was = self.scroll_off.get(key, 0.0)
            if axis == "x" and abs(d) >= 120 and d % 120 == 0:
                # a mouse wheel's notch (Shift and the wheel): slid there, not jumped; a trackpad's
                # small steps already come smooth and stay direct
                aim = self.rail_aim(key)
                to = max(0.0, min(most, aim - d * 0.7))
                if to != aim:
                    self.rail_glide_to(key, to, most, self.RAIL_NOTCH)
                    self.scroll_at[key] = now_
                    self._page_wheel_at = 0.0
                    return
                continue
            now = max(0.0, min(most, was - d * (0.7 if axis == "x" else 0.5)))
            if now != was:
                self.scroll_off[key] = now
                self.scroll_at[key] = now_
                self._page_wheel_at = 0.0
                self.v.update()
                return
        if dy:
            self._page_wheel_at = now_
        self.v.browse_scroll_target -= dy * 0.7

    def key(self, ev) -> None:
        v = self.v
        k = ev.key()
        text = ev.text()
        mods = ev.modifiers()
        if self.ob_step is not None:
            if k == Qt.Key.Key_Escape:
                self.ob_finish()
            elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.ob_do("ob_next", None)
            v.update()
            return
        if k == Qt.Key.Key_Escape:
            if self.ctx or self.popover:
                self.ctx, self.popover = None, False
            elif self.page == "search" and v.bq_field.text:
                v.bq_field.set_text("")
                self.search_changed()
            elif not self.back():
                v.close_browse()
            v.update()
            return
        if self.page == "search":
            if self.search_key(ev):
                v.update()
                return
        if text == "/" or k == Qt.Key.Key_F3:
            self.go("search")
            v.bq_field.select_all()
            return
        if v.key_matches(ev, "paste"):        # a link pasted anywhere here: what it is, on the search page
            self.go("search")
            v.bq_field.set_text("")
            if v.bq_field.paste():
                self.search_changed()
            return
        if v.key_matches(ev, "browse") and self.page != "search":
            self.go("home")
            return
        if v.key_matches(ev, "queue") and self.page != "search":
            self.toggle_queue()
            return
        if v.key_matches(ev, "quit"):
            v.close()
            return
        if k in (Qt.Key.Key_Down, Qt.Key.Key_Up):
            v.browse_scroll_target += 150 * (1 if k == Qt.Key.Key_Down else -1)
            return
        if k in (Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            v.browse_scroll_target += self.content.height() * 0.85 * (1 if k == Qt.Key.Key_PageDown else -1)
            return
        if text and text.isprintable() and text != " " and not (mods & Qt.KeyboardModifier.ControlModifier):
            self.go("search")
            v.bq_field.set_text(text)
            self.search_changed()
            return
        v.transport_key(k, bool(mods & Qt.KeyboardModifier.ShiftModifier))

    def tick(self) -> bool:
        """Per-frame upkeep; True while something on the page is moving."""
        now = time.monotonic()
        if self.rail_glide():
            return True
        if self.ob_step == 3 and self.ob_pct < 1.0:
            got = len(self.v.index.songs or [])
            self.ob_pct = 1.0 if (got and not self.v.indexing) else min(0.95, self.ob_pct + 0.004)
            return True
        if self.page == "album" and self.cd_at and int(time.time()) != self.cd_sec:
            return True                     # the release countdown's next second: one frame
        if self.page == "sound" and now - getattr(self, "_meter_at", 0.0) >= 1.0 / SP.METER_HZ \
                and self.meter_live():
            self._meter_at = now            # the stereo image's next frame
            return True
        return bool(self.note and self.note[2] > now) or bool(self.drag)

    def observe(self) -> None:
        """Feed the play log; called from the window's poll."""
        v = self.v
        ov = self.overlay()
        if ov is not None and ov.pin_lost:
            self.say(f"{ov.pin_lost} closed: following whoever plays again")
            ov.pin_lost = ""
        if self._seek_when is not None:
            song, at, until = self._seek_when
            if time.monotonic() > until:
                self._seek_when = None
            elif v.clock.status == "Playing" and v.clock.tid and self.is_current(song):
                self._seek_when = None
                v.seek_song(at + v.track_offset())
        meta = v.clock.meta or {}
        kind = ""
        if v.body is not None:
            try:
                kind = v.lyric_quality()
            except Exception:                               # noqa: BLE001
                kind = ""
        line = None
        if v.lines:
            pos = v.position() - v.track_offset()
            line = sum(1 for ln in v.lines if (ln.get("start") or 0) <= pos) - 1
        player = "Mild Lyrics" if self.player.active else (
            (getattr(v.clock.io, "app", "") or "spotify").replace("-", " ").title())
        uri = f"spotify:track:{v.clock.tid}" if v.clock.tid and not LP_hex(v.clock.tid) else ""
        if v.body is not None and v.clock.tid and v.clock.tid not in self.kinds.map:
            self.kinds.note(v.clock.tid, v.body)
        cur = self.player.current if self.player.active else None
        auto = bool(cur and cur.get("_auto"))
        self.tracker.observe(v.clock.tid, meta, v.clock.status == "Playing", v.clock.position(),
                             player, kind, line, uri, auto)
        v.lastfm.observe(self.tracker.cur, meta, v.clock.status == "Playing",
                         v.lastfm_scrobble, v.lastfm_spotify)
        now = self.tracker.cur or {}
        if auto and not cur.get("_heard") and now.get("s", 0) >= PLG.SKIP_BEFORE \
                and AP.norm(now.get("title", "")) == AP.title_of(cur):
            cur["_heard"] = True                # listened to, not skipped: it seeds autoplay too

    def close(self) -> None:
        self.tracker.flush()
        for src in (self.spot, self.spot_q, self.dz, self.dz_q, self.ups, self.yt, self.links):
            src.close()
        self.resolver.close()


def LP_hex(tid: str) -> bool:
    """A song_key (hex) rather than a Spotify id."""
    return bool(tid) and all(c in "0123456789abcdef" for c in tid)


class MiniWindow(QWidget):
    """The mini player's own window: drag anywhere to move it, the corner to size it."""

    TITLE = "Mild Lyrics mini player"

    def __init__(self, home: Home) -> None:
        super().__init__(None, Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint)
        self.home = home
        self.setWindowTitle(self.TITLE)
        self.setMouseTracking(True)
        self.setMinimumSize(300, 150)
        self.resize(int(400 * home.u), int(250 * home.u))
        self.pressed = None
        self._press_at = QPointF()
        self._script = None                 # KWin's placing script (Wayland), unloaded on the next one
        self._settle = QTimer(self, singleShot=True, interval=400, timeout=self._landed)
        self._placed = False                # the saved spot put back once the window is on its screen
        box = self.saved_box()
        if box is not None:
            x, y, w, h = box
            self.resize(w, h)
            if x is not None:
                self.move(x, y)
        self.timer = QTimer(self)
        hz = self.screen().refreshRate() if self.screen() is not None else 60.0
        self.timer.setInterval(max(4, int(1000 / max(30.0, hz))))
        self.timer.timeout.connect(self.update)
        self.timer.start()

    # ------------------------------------------------------------ where
    def stored_box(self):
        """(x, y, w, h) as written, x and y None when only a size is known; or None."""
        try:
            x, y, w, h = (str(n).strip() for n in str(self.home.v.home_mini_box or "").split(","))
            w, h = max(300, int(float(w))), max(150, int(float(h)))
            if not x or not y:
                return None, None, w, h
            return int(float(x)), int(float(y)), w, h
        except (TypeError, ValueError):
            return None

    def saved_box(self):
        """stored_box, x and y None when that spot is on no screen now."""
        box = self.stored_box()
        if box is None or box[0] is None:
            return box
        x, y, w, h = box
        if QGuiApplication.screenAt(QPoint(x + w // 2, y + h // 2)) is None:
            return None, None, w, h
        return box

    def remember(self, x, y, w: float, h: float) -> None:
        """x and y None: a size alone (",,w,h"), for Wayland without KWin's reports."""
        at = "," if x is None or y is None else f"{int(x)},{int(y)}"
        self.home.v.home_mini_box = f"{at},{int(w)},{int(h)}"      # autosave writes it

    def moved(self, x: float, y: float, w: float, h: float) -> None:
        """KWin's word that a hand move or resize ended (Wayland)."""
        self.remember(x, y, w, h)

    def _landed(self) -> None:
        if self.isMinimized():
            return
        if DS.wayland():                    # no position of its own here: keep the stored one, new size
            box = self.stored_box()
            x, y = (box[0], box[1]) if box is not None else (None, None)
            self.remember(x, y, self.width(), self.height())
            return
        g = self.geometry()
        self.remember(g.x(), g.y(), g.width(), g.height())

    def _put_back(self) -> None:
        """Once shown: the saved box again, where the system placed it elsewhere (another
        screen's scale applied to it on Windows, a window manager's own placement)."""
        self._placed = True
        box = self.saved_box()
        if box is None or box[0] is None or not self.isVisible():
            return
        if self.geometry() != QRect(*box):
            self.setGeometry(*box)
        self._settle.stop()                 # the system's spot is not a hand move

    def _kwin(self) -> None:
        """KWin puts it back where it was as the surface appears (a 0 size: listen for hand moves only)."""
        box = self.saved_box()
        box = box if box is not None and box[0] is not None else (0, 0, 0, 0)
        self._script = DS.kwin_place(self.TITLE, *box, told=DS.ear(self.moved, "/mini"),
                                     old=self._script, path="/mini", strip=False, early=True)

    def moveEvent(self, ev) -> None:                         # noqa: N802
        if self.isVisible() and self._placed:
            self._settle.start()
        super().moveEvent(ev)

    def resizeEvent(self, ev) -> None:                       # noqa: N802
        if self.isVisible() and self._placed:
            self._settle.start()
        super().resizeEvent(ev)

    def showEvent(self, ev) -> None:                         # noqa: N802
        # Sent before the surface maps: KWin's script is in place for the window it adds, no jump.
        if DS.wayland() and not ev.spontaneous():
            self._kwin()
            self._placed = True
        elif not self._placed:
            QTimer.singleShot(250, self._put_back)
        self.timer.start()
        super().showEvent(ev)

    def hideEvent(self, ev) -> None:                         # noqa: N802
        self.timer.stop()                   # hidden in the tray: no refresh-rate wakeups
        if self._settle.isActive():         # a move just before the hide is kept
            self._settle.stop()
            self._landed()
        super().hideEvent(ev)

    def paintEvent(self, _ev) -> None:                       # noqa: N802
        p = QPainter(self)
        try:
            self.home.paint_mini(p, self.width(), self.height())
        finally:
            p.end()

    def at(self, pos):
        for kind, payload, r in reversed(getattr(self.home, "mhits", [])):
            if r.contains(pos):
                return (kind, payload)
        return None

    def mousePressEvent(self, ev) -> None:                   # noqa: N802
        h = self.at(ev.position())
        if h is None or h[0] == "mini_grip":
            handle = self.windowHandle()
            if handle is not None:
                if h is None:
                    handle.startSystemMove()
                else:
                    handle.startSystemResize(Qt.Edge.RightEdge | Qt.Edge.BottomEdge)
            return
        self.pressed = h
        self._press_at = ev.position()

    def mouseReleaseEvent(self, ev) -> None:                 # noqa: N802
        h, self.pressed = self.pressed, None
        if h is None or hit_key(self.at(ev.position())) != hit_key(h):
            return
        home, v = self.home, self.home.v
        kind, payload = h
        if kind == "mini_line":
            home.mini_jump(payload)
        elif kind in ("mini_exit", "mini_exit2"):
            home.exit_mini()
        elif kind == "mini_pin":
            v.home_mini_top = not v.home_mini_top
            v.keep_window_above(self, v.home_mini_top)
        elif kind == "seek":
            f = max(0.0, min(1.0, (ev.position().x() - payload.x()) / max(1.0, payload.width())))
            ln = float((v.clock.meta or {}).get("length", 0) or 0)
            if ln:
                v.seek_song(f * ln)
        else:
            home.click(kind, payload, ev.position())
        self.update()

    def mouseMoveEvent(self, ev) -> None:                    # noqa: N802
        # The lines fill most of the window: a drag that starts on one still moves it.
        if (self.pressed is not None and self.pressed[0] == "mini_line"
                and (ev.buttons() & Qt.MouseButton.LeftButton)
                and (ev.position() - self._press_at).manhattanLength() > 6):
            self.pressed = None
            handle = self.windowHandle()
            if handle is not None:
                handle.startSystemMove()
            return
        h = self.at(ev.position())
        self.home.hover = h
        self.setCursor(Qt.CursorShape.SizeFDiagCursor if h and h[0] == "mini_grip" else
                       Qt.CursorShape.PointingHandCursor if h else Qt.CursorShape.ArrowCursor)

    def wheelEvent(self, ev) -> None:                        # noqa: N802
        self.home.mini_wheel(ev.angleDelta().y())
        self.update()

    def keyPressEvent(self, ev) -> None:                     # noqa: N802
        if ev.key() == Qt.Key.Key_Escape:
            self.home.exit_mini()
            return
        import keymap as KM
        v = self.home.v
        name = KM.key_name(ev)
        if name and v.key_actions.get(name) == "reload":       # R (or its rebinding): lyrics again
            v.do_action("reload")
            self.update()
            return
        self.home.v.transport_key(ev.key(), bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def closeEvent(self, ev) -> None:                        # noqa: N802
        ev.accept()
        # At once, not later: with the big window hidden, this is the last window and Qt would quit.
        if self.home.mini:
            self.home.exit_mini()


class _WordsBridge(QObject):
    """Carries a fetched preview back to the GUI thread."""
    done = pyqtSignal(str, object)


def LS_spicy_made(doc) -> bool:
    import lyric_sources as LS
    return LS.spicy_made(doc)


def LS_apple_instead(tid: str, meta: dict):
    import lyric_sources as LS
    return LS.apple_instead(tid, meta)


def TTML_of(doc) -> str:
    import lyric_doc as SL
    return SL.render(doc, "ttml")


def TL(doc, split: str, threshold: float) -> list[dict]:
    import lyric_doc as SL
    return SL.timeline(doc, split=split, threshold=threshold)


ITEM_KEYS = ("uri", "name", "sub", "path", "_qi", "_pi", "_n", "_i", "head")


def hit_key(h):
    """What a hit is, for "is it the same one": kind and the item's identity, never the
    item by value. A row holds the list it is in (`_list`), the list holds the row, and
    comparing two paints' copies of that by value never ends (RecursionError: the click
    was dropped)."""
    if h is None:
        return None
    kind, payload = h
    if isinstance(payload, dict):
        return (kind,) + tuple(str(payload.get(k, "")) for k in ITEM_KEYS)
    if isinstance(payload, (str, int, float, bool, type(None))):
        return (kind, payload)
    if isinstance(payload, tuple):
        return (kind,) + tuple(hit_key(("", x)) if isinstance(x, dict) else x for x in payload)
    return (kind, type(payload).__name__)


class Ctx(list):
    """The list a row belongs to: compared and hashed by identity, so a row that holds it
    can be compared, and printed, without walking back into itself."""
    __eq__ = object.__eq__
    __ne__ = object.__ne__
    __hash__ = object.__hash__

    def __repr__(self) -> str:
        return f"<{len(self)} rows>"
