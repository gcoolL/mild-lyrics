"""Fetcher: the threads that get lyrics, covers and searches."""

from __future__ import annotations

import json
import threading

from PyQt6.QtCore import pyqtSignal, QObject

import lyric_sources as LS
from words import genius_roman as GR
from .artwork import art_url, JS_ALBUM, JS_ARTIST
from .fetch_requests import FetchRequests
from .fetch_spotify import FetchSpotify
from .fetch_words import FetchWords
from .tuning import mono, POLL_IDLE, RETRY_FIRST, RETRY_MAX


class Fetcher(FetchRequests, FetchSpotify, FetchWords, QObject):
    """Two loops of its own, `run` for the lyrics and `serve` for everything else asked of
    it. What they find goes to the window through these signals, a track's id first."""

    ready = pyqtSignal(str, object, object)

    ahead_ready = pyqtSignal(str, object)      # a fetched-ahead song's lines

    artists_ready = pyqtSignal(str, object)

    beat_ready = pyqtSignal(str, object)

    index_ready = pyqtSignal(object)

    index_progress = pyqtSignal(int)

    genius_ready = pyqtSignal(str, object, object)

    recents_ready = pyqtSignal(object, object)

    catsearch_ready = pyqtSignal(str, object)

    id_played = pyqtSignal(str, object)

    gsearch_ready = pyqtSignal(str, object)

    gmatch_ready = pyqtSignal(object, object)

    backfill_progress = pyqtSignal(int, int)

    backfill_ready = pyqtSignal(object)

    queue_ready = pyqtSignal(object)

    suggest_ready = pyqtSignal(object)

    discover_ready = pyqtSignal(object)

    ne_roman_ready = pyqtSignal(str, object)

    roman_ahead_ready = pyqtSignal(str, object, object)    # tid, Genius's mapping or None, NetEase's

    apple_ready = pyqtSignal(str, object)

    card_ready = pyqtSignal(str, object)

    album_ready = pyqtSignal(str, object)

    source_trouble = pyqtSignal(str, object)

    people_met = pyqtSignal(str, object)

    caches_sized = pyqtSignal()                # caches.sizes_later's walk landed

    caches_cleared = pyqtSignal(str)           # caches.clear_later is done: what to say

    def __init__(self, port: int, split: str, threshold: float) -> None:
        super().__init__()

        self.port, self.split, self.threshold = port, split, threshold
        self.cdp = None
        self._want: str | None = None
        self._stop = False
        self._index = False
        self._index_at: int | None = None
        self._index_songs: list[dict] = []
        self._doing: tuple | None = None
        self._doing_busy = False
        self._genius: tuple | None = None
        self._ne_roman: tuple | None = None
        self._roman_ahead: list = []
        self._roman_thread = None
        self._apple: tuple | None = None
        self._card: tuple | None = None
        self._album: str | None = None
        self._meta: dict = {}
        self.spotify_lookup = False
        self.file_first = False             # a file's own lyrics, whatever the sources have (_own_words)
        self._sid_cache: dict = {}
        self._sources: set = set()
        self._order: list = []
        self._people = LS.Roster()
        self._graft = True
        self._fold = True
        self._clean = True
        self.done: str = ""
        self._recents = False
        self._queue = False
        self._stood_in: str | None = None
        self._shown: tuple = ("", 0)
        self._suggest: str | None = None
        self._discover = False
        self._search: str | None = None
        self._search_busy = False
        self._gsearch: str | None = None
        self._gsearch_busy = False
        self._gmatch: dict | None = None
        self._backfill_ids: list = []
        self._backfill_at: int | None = None
        self._ahead: list = []
        self._ahead_told: dict = {}
        self._picks: dict = {}          # tid -> a coming song's finished pick (_pick_ahead)
        self._ahead_gen = 0
        self._ahead_thread: threading.Thread | None = None
        self._loaded: str | None = None
        self._loading: str | None = None
        self._beat_tid = ""
        self._kept: dict = {}
        self._wake = threading.Event()
        self._chores = threading.Event()
        self._lock = threading.Lock()
        # The lyric walks -- see run(). One number per walk started; only the
        # walk holding the latest one is the one anybody is waiting on.
        self._walk_no = 0
        self._walk_tid: str | None = None
        self._walk_live = False
        self._walk_again = False
        self._why: dict[str, str] = {}     # why the next walk runs, for the HUD
        self._pending: dict[str, float] = {}
        self._backoff: dict[str, float] = {}
        self._here = threading.local()

    @property
    def stop(self) -> bool:
        return self._stop

    @stop.setter
    def stop(self, on: bool) -> None:
        """Both loops sleep until they are asked for something: closing has to wake them."""
        self._stop = on

        if on:
            self._wake.set()
            self._chores.set()

    asks = staticmethod(lambda: True)       # () -> bool: lyrics may be asked for (offline_songs sets it)

    names = staticmethod(lambda: True)      # () -> bool: song names may be asked for (the window's may_look)

    look_net = staticmethod(lambda: None)   # a walk asks the network: see whether there is one (the window's)

    _gave_up = None                         # the song that had no lyrics here while nothing could be asked

    def run(self) -> None:
        """Lyric requests only, each walk on its own thread; a repeat ask
        during a walk is remembered and run once it ends. Asleep until something is
        asked, or until the retry in `_want` is due."""
        while not self.stop:
            with self._lock:
                tid, self._want = self._want, None

                self._wake.clear()

                left = self._pending.get(tid, 0) - mono() if tid else 0
                retry_in = None

                if left > 0:
                    self._want, retry_in = tid, left
                    tid = None
                elif tid and self._walk_live and self._walk_tid == tid:
                    self._walk_again = True
                    tid = None

                if tid:
                    self._walk_no += 1

                    no, asked = self._walk_no, tid in self._pending
                    meta = dict(self._meta)

                    if tid != self._walk_tid:
                        # A new visit stands in its stored copy again, even
                        # when the walk between was overtaken too soon to
                        # set _stood_in -- A, B, straight back to A.
                        self._stood_in = None

                    self._walk_tid, self._walk_live = tid, True
                    self._walk_again = False
                    self._loading = tid
                    why = self._why.pop(tid, "")

            if tid:
                threading.Thread(target=self._walk, args=(tid, no, asked, meta, why),
                                 name="lyrics-walk", daemon=True).start()

            if not self.stop:           # set before the clear above, it would be slept through
                self._wake.wait(retry_in)

    def _walk(self, tid: str, no: int, asked: bool, meta: dict,
              why: str = "") -> None:
        """One track's lyric walk, start to finish; an overtaken walk still
        reports but does not set the screen's state."""
        self._here.no, self._here.meta, self._here.why = no, meta, why
        self._here.spicy_again, self._here.chained = 0.0, False

        with self._lock:
            self._here.rule = rule = self._people.fork()

        lines, body = [], None

        try:
            lines, body = self._load(tid, settled=asked)
        finally:
            with self._lock:
                current = no == self._walk_no

                if current:
                    self._loading, self._loaded = None, tid
                    self._walk_live = False

                # A settled walk that found nothing is the answer (instrumental,
                # or nobody has it): no retry, and no re-ask queued behind it. So is
                # a first one that already asked every source (2026-12-21 notes).
                asked = asked or self._here.chained
                final = bool(lines) or (current and asked)

                if final:
                    self._pending.pop(tid, None)
                    self._backoff.pop(tid, None)
                elif current:
                    step = self._backoff.get(tid)
                    step = RETRY_FIRST if not step else min(RETRY_MAX, step * 2)
                    self._backoff[tid] = step
                    self._pending[tid] = mono() + step

                again = current and (self._walk_again or not final)

                if again and not final:
                    self._why[tid] = "retry"
                elif again:
                    self._why.setdefault(tid, "again")

                if again and self._want is None:
                    self._want = tid

            if current and (asked or lines):
                self.done = tid

            if again:
                self._wake.set()
            elif current and self._here.spicy_again:
                # Refused for the limit: whatever else was found stays up until Spicy can be asked.
                t = threading.Timer(self._here.spicy_again, self._spicy_reask, (tid, no))
                t.daemon = True

                t.start()

        if self.stop:
            return

        if body and current:
            self._shown = (tid, LS.RANK.get(LS.quality(body), 0))

        self.ready.emit(tid, lines, body)

        met = rule.met()

        if current and met and not self.stop:
            self.people_met.emit(tid, met)

        if current and not self.stop:
            self.artists_ready.emit(tid, self._artists(tid))

    def serve(self) -> None:
        """Everything the fetcher does that is not a lyric walk, asked for by the request_*
        methods. The last ask of each kind wins."""
        while not self.stop:
            with self._lock:
                index, self._index = self._index, False
                genius, self._genius = self._genius, None
                ne_roman, self._ne_roman = self._ne_roman, None
                apple, self._apple = self._apple, None
                card, self._card = self._card, None
                album, self._album = self._album, None
                recents, self._recents = self._recents, False
                queue, self._queue = self._queue, False
                suggest, self._suggest = self._suggest, None
                discover, self._discover = self._discover, False
                gmatch, self._gmatch = self._gmatch, None

                self._chores.clear()

            if genius and not self.stop:
                self._genius_lookup(*genius)

            if album and not self.stop:
                self._album_lookup(*album)

            if card and not self.stop:
                self._card_lookup(*card)

            if ne_roman and not self.stop:
                self._ne_roman_lookup(*ne_roman)

            if apple and not self.stop:
                self.apple_ready.emit(apple[0], LS.apple_instead(*apple))

            if recents and not self.stop:
                self.recents_ready.emit(*self._recents_fetch())

            if queue and not self.stop:
                self.queue_ready.emit(self._queue_fetch())

            if suggest is not None and not self.stop:
                self.suggest_ready.emit(self._suggest_fetch(suggest))

            if discover and not self.stop:
                self.discover_ready.emit(self._discover_fetch())

            if gmatch is not None and not self.stop:
                self.gmatch_ready.emit(gmatch, self._genius_match(gmatch))

            if self._backfill_at is not None and not self.stop:
                self._backfill_batch()

            if index and self._index_at is None:
                self._index_at, self._index_songs = 0, []

            if self._index_at is not None:
                self._index_batch()

            if self.stop:
                return

            # Between two batches of the index or of song names, a breath for the other threads.
            paced = self._index_at is not None or self._backfill_at is not None

            self._chores.wait(POLL_IDLE if paced else None)

    def _album_lookup(self, uri: str, kind: str) -> None:
        got = self._eval((JS_ARTIST if kind == "artist" else JS_ALBUM) % json.dumps(uri))

        if isinstance(got, dict):
            got["art"] = art_url(got.get("art") or "")

        self.album_ready.emit(uri, got)

    def _card_lookup(self, tid: str, meta: dict) -> None:
        try:
            got = LS.track_card(meta)
        except Exception:                                    # noqa: BLE001
            got = {}

        if not self.stop:
            self.card_ready.emit(tid, got)

    def _ne_roman_lookup(self, tid: str, meta: dict, texts: list, readings: list) -> None:
        try:
            got = GR.fit_pairs(LS.netease_roman(meta), texts, readings)
        except Exception:                                    # noqa: BLE001
            got = {}

        if not self.stop:
            self.ne_roman_ready.emit(tid, got)

    def _alive(self, tid: str, no: int | None = None) -> bool:
        """Whether anybody still waits on this track's walk: a different id in
        the slot means skipped (an empty slot is told by `_mine`)."""
        if self.stop or not self._mine(no):
            return False

        with self._lock:
            return self._want is None or self._want == tid

    def _mine(self, no: int | None = None) -> bool:
        """Whether walk `no` (the caller's by default) is the newest; True off
        a walk."""
        if getattr(self._here, "quiet", False):
            return False                            # a pick made ahead (_pick_ahead) shows nothing

        if no is None:
            no = getattr(self._here, "no", None)

        return no is None or no == self._walk_no
