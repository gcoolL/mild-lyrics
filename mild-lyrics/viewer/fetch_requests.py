"""What the window asks the fetcher for: each hands over to a thread and returns."""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from typing import NamedTuple

import lyric_doc as SL
import lyric_sources as LS
import offload
import stream_source as SS
from popups import debug_hud as DH
from words import genius_roman as GR
from .artwork import JS_PLAY_ID
from .players.spotify_page import BEAT_WAIT_MS
from .tuning import mono, PICK_KEPT, WARM_LOOK, WARM_PATIENCE


class Pick(NamedTuple):
    """A coming song's lyrics, chosen before it plays."""
    key: tuple          # the settings it was chosen under (_pick_key)
    lines: list
    body: dict
    at: float
    ids: tuple          # the track ids it is kept under
    met: dict           # the people whose syncs were come across, for the roster
    names: tuple        # _pick_names of the song it was asked for as


def _pick_names(meta: dict) -> tuple:
    """A song's title and first artist as a kept pick is checked against, loosely."""
    title, artist = str(meta.get("title") or ""), str(meta.get("artist") or "")
    title = SS.drop_credited_feat(title, artist)
    squash = lambda t: re.sub(r"[\W_]+", "", t.casefold())      # noqa: E731

    return squash(title), squash(re.split(r",|&", artist)[0])


class FetchRequests:
    """What the window asks the fetcher for: each hands over to a thread and returns."""

    def give_up(self) -> None:
        """No connection after all: the song being asked for gets what is kept here, now, instead of
        every source's timeout. The walk still out is overtaken."""
        with self._lock:
            tid = self._walk_tid

            if not tid or not (self._walk_live or tid in self._pending):
                return

            self._pending.pop(tid, None)
            self._backoff.pop(tid, None)

            self._walk_live = self._walk_again = False

            if self._want is None:
                self._want = tid

        self._wake.set()

    def wake_words(self) -> None:
        """Lyrics may be asked for again: a song waiting on its retry, or given up on, is asked for now."""
        with self._lock:
            tid = self._walk_tid

            if not tid or (tid not in self._pending and tid != self._gave_up):
                return

            self._gave_up = None
            self._pending[tid] = 0

            self._backoff.pop(tid, None)
            if self._want is None:
                self._want = tid

        self._wake.set()

    def use_sources(self, sources, order) -> None:
        """The sources as they are switched now, for what is already waiting or retried: a new
        song brings its own (request)."""
        with self._lock:
            self._sources, self._order = set(sources), list(order)

    def request(self, tid: str, meta: dict | None = None, sources=None,
                order=None, graft=None, fold=None, clean=None,
                people=None, why: str = "") -> None:
        """`why`: blank for a new visit, else the re-ask's reason (HUD)."""
        with self._lock:
            self._want = tid

            if len(self._why) > 256:
                self._why.clear()

            self._why[tid] = why

            if meta:
                self._meta = dict(meta)

            if sources is not None:
                self._sources = set(sources)

            if order is not None:
                self._order = list(order)

            if graft is not None:
                self._graft = bool(graft)

            if fold is not None:
                self._fold = bool(fold)

            if clean is not None:
                self._clean = bool(clean)

            if people is not None:
                self._people = people

        self._beat_for(tid)
        self._wake.set()

    def walking(self, tid: str) -> bool:
        """Whether a walk for `tid` is out or queued: asking again would only
        queue one more behind it."""
        with self._lock:
            return (self._walk_live and self._walk_tid == tid) \
                or self._want == tid or tid in self._pending

    def _beat_for(self, tid: str) -> None:
        """Ask for the track's audio analysis on a thread of its own, once per
        track id seen in a row."""
        with self._lock:
            if not tid or tid == self._beat_tid:
                return

            self._beat_tid = tid

        threading.Thread(target=self._beat_ask, args=(tid,), name="beat",
                         daemon=True).start()

    def _beat_ask(self, tid: str) -> None:
        """One analysis ask, and a second on a fresh socket where the first
        failed before the page could answer."""
        t0 = mono()
        got = self._audio(tid, BEAT_WAIT_MS)

        if got is None and not self.stop and mono() - t0 < 1.0:
            with self._lock:
                still = self._beat_tid == tid

            if still:
                got = self._audio(tid, BEAT_WAIT_MS)

        if not self.stop:
            self.beat_ready.emit(tid, got)

    def request_card(self, tid: str, meta: dict) -> None:
        """Ask Apple Music what this track looks like, for players that cannot
        say (see LS.apple_song)."""
        self._chore(_card=(tid, dict(meta or {})))

    def _chore(self, **asked) -> None:
        """Leave something for serve(), by the slot it reads, and wake it."""
        with self._lock:
            for slot, what in asked.items():
                setattr(self, slot, what)

        self._chores.set()

    def request_index(self) -> None:
        self._chore(_index=True)

    def request_play(self, uri: str) -> None:
        """Play this, now. See `_act` for why it does not go in the queue."""
        self._act(("play", uri))

    def request_play_in(self, context: str, uri: str, seek_ms: int | None = None) -> None:
        """Play an album or playlist from one of its tracks, as picking a
        row in Spotify's own list does: the rest of it plays on after.
        `seek_ms`: from there in that track (it was already playing)."""
        self._act(("play_in", (context, uri, seek_ms)))

    def request_play_id(self, sid: str) -> None:
        """Play a bare Spotify id as a track or album; the answer comes back on
        id_played ({kind, name} or None)."""
        self._act(("play_id", sid))

    def request_recents(self) -> None:
        self._chore(_recents=True)

    def request_queue(self) -> None:
        self._chore(_queue=True)

    def request_skip(self, uri: str, uid: str) -> None:
        """Jump down the queue. Heard the moment it lands, like a play."""
        self._act(("skip", (uri, uid)))

    def _last_wins(self, slot: str, what, work) -> None:
        """Run `work(what)` on a thread of its own, one at a time: an ask made while one is out
        waits in `slot`, in place of any still waiting there."""
        busy = slot + "_busy"

        with self._lock:
            setattr(self, slot, what)

            if getattr(self, busy):
                return

            setattr(self, busy, True)

        def loop() -> None:
            while True:
                with self._lock:
                    asked = getattr(self, slot)

                    setattr(self, slot, None)

                    if asked is None or self.stop:
                        setattr(self, busy, False)

                        return

                try:
                    work(asked)
                except Exception:                        # noqa: BLE001
                    pass

        threading.Thread(target=loop, daemon=True).start()

    def _act(self, what: tuple) -> None:
        """Make the player do something, never waiting behind the lyric walk."""
        self._last_wins("_doing", what, self._act_now)

    def _act_now(self, what: tuple) -> None:
        kind, arg = what

        if kind == "play":
            self._eval(f"Spicetify.Player.playUri({json.dumps(arg)})")
        elif kind == "play_in":
            ctx, uri, seek = arg
            at = f", seekTo: {int(seek)}" if seek else ""

            self._eval(f"Spicetify.Player.playUri({json.dumps(ctx)}, {{}}, "
                       f"{{skipTo: {{uri: {json.dumps(uri)}}}{at}}})")
        elif kind == "play_id":
            got = self._eval(JS_PLAY_ID % json.dumps(arg))

            if not self.stop:
                self.id_played.emit(arg, got if isinstance(got, dict) else None)
        else:
            self._skip_to(*arg)

    def request_suggest(self, artist_uri: str) -> None:
        self._chore(_suggest=artist_uri or "")

    def request_discover(self) -> None:
        self._chore(_discover=True)

    def request_catsearch(self, q: str) -> None:
        """Spotify catalogue search on a thread of its own; a newer query
        replaces one in flight."""
        self._last_wins("_search", q, self._catsearch_now)

    def _catsearch_now(self, q: str) -> None:
        got = self._catsearch(q)

        if not self.stop:
            self.catsearch_ready.emit(q, got)

    def request_gsearch(self, q: str) -> None:
        """Genius' lyric search on a thread of its own: seconds of timeout may be behind it,
        and serve() has the playing track to answer."""
        self._last_wins("_gsearch", q, self._gsearch_now)

    def _gsearch_now(self, q: str) -> None:
        got = self._genius_search(q)

        if not self.stop:
            self.gsearch_ready.emit(q, got)

    def request_gmatch(self, hit: dict) -> None:
        self._chore(_gmatch=dict(hit or {}))

    def request_ahead(self, rows, sources, order, people=None) -> None:
        """Warm the cache for tracks that are coming up. See _warm.

        Cheap where there is nothing to do: a track whose answer is already on
        disk costs the walk one stat and no round trip, so this can be handed
        the same three tracks every minute without spending anything on them.
        """
        with self._lock:
            if people is not None:
                self._people = people

            self._ahead = [(str(tid), dict(meta), set(sources), list(order))
                           for tid, meta in (rows or []) if tid]

            self._ahead_gen += 1

            if self._ahead and not self._running(self._ahead_thread):
                self._ahead_thread = threading.Thread(target=self._warm, name="lyrics-ahead",
                                                      daemon=True)

                self._ahead_thread.start()

    @staticmethod
    def _running(thread: threading.Thread | None) -> bool:
        """Whether a worker is still there to take what was just left for it. One that finds
        nothing left takes its own name down first, under the lock."""
        return thread is not None and thread.is_alive()

    def _warm(self) -> None:
        """The coming tracks' picks, made ahead by the load's own code on a
        thread of its own, asking the widest question. See lyrics_gui.md
        (2026-10-24)."""
        waited = 0.0

        while not self.stop:
            with self._lock:
                if not self._ahead:
                    self._ahead_thread = None

                    return

                gen, rule = self._ahead_gen, self._people
                job = None if self._busy() else self._ahead.pop(0)

            if job is None:
                if waited >= WARM_PATIENCE:
                    with self._lock:
                        if self._ahead_gen == gen:
                            self._ahead, self._ahead_thread = [], None

                            return

                    waited = 0.0        # a newer list came meanwhile

                    continue

                waited += WARM_LOOK
                time.sleep(WARM_LOOK)
                continue

            waited = 0.0
            tid, meta, want, order = job

            if not want or not str(meta.get("title") or "").strip():
                continue

            sid = str(meta.get("_spotify", "") or "")
            meta = {k: v for k, v in meta.items() if k != "_spotify"}
            lines, whole = self._pick_ahead(tid, meta, want, order, rule, sid)

            if lines and tid not in self._ahead_told:
                # For LayoutAhead and roman_ahead, once a track: the lines the load will show.
                self._ahead_told[tid] = True

                if len(self._ahead_told) > 64:
                    self._ahead_told.pop(next(iter(self._ahead_told)))

                self.ahead_ready.emit(tid, copy.deepcopy(lines))

            with self._lock:
                if (not whole and self._busy()
                        and self._ahead_gen == gen):
                    self._ahead.insert(0, job)

    def _pick_ahead(self, tid: str, meta: dict, want, order, rule, sid: str = ""):
        """_pick_ahead_now, its Spicy requests leaving the relay's reserve for the song
        on screen (LS.spicy_background)."""
        with LS.spicy_background():
            return self._pick_ahead_now(tid, meta, want, order, rule, sid)

    def _pick_ahead_now(self, tid: str, meta: dict, want, order, rule, sid: str = ""):
        """A coming song's pick, made by _load_words itself off the screen and kept for its
        load (_kept_pick). (lines, whole): whole is False when the walk was cut short or a
        source failed, and then nothing is kept -- the load decides as it always did."""
        alive = lambda: not self.stop and not self._busy()      # noqa: E731

        with self._lock:
            same = set(want) == self._sources and list(order) == self._order

        if not same:            # the fetcher has not been handed these settings yet: warm only
            if sid and "spicy" in want and sid != tid:
                try:
                    LS.spicy_lyrics(sid)
                except Exception:                            # noqa: BLE001
                    pass

            try:
                got = LS.fallback(tid, meta, "none", enabled=want, order=order,
                                  people=rule, alive=alive)

                return (SL.timeline(got[0], split=self.split, threshold=self.threshold)
                        if got else []), False
            except Exception:                            # noqa: BLE001
                return [], False

        here = self._here
        here.no, here.meta, here.rule = None, dict(meta), rule.fork()
        here.quiet, here.sid, here.flawed = True, sid, False
        key = self._pick_key(tid)

        try:
            lines, body = self._words(tid)
        except Exception:                                # noqa: BLE001
            lines, body, here.flawed = [], None, True
        finally:
            here.quiet = False

        whole = not here.flawed and alive() and key == self._pick_key(tid)

        if whole and lines:
            ids = tuple(dict.fromkeys(i for i in (tid, sid) if i))
            kept = Pick(key, lines, body, mono(), ids, here.rule.met(), _pick_names(meta))

            with self._lock:
                for i in ids:
                    self._picks[i] = kept

                while len(self._picks) > 16:
                    self._picks.pop(next(iter(self._picks)))

        return lines, whole

    def _pick_key(self, tid: str) -> tuple:
        """Everything _load_words decides a song's pick under, to tell a pick made ahead
        from one the settings have moved on from since."""
        with self._lock:
            mine = (tuple(sorted(self._sources)), tuple(self._order), self._graft,
                    self._fold, self._clean, self._people.key())

        return mine + (LS.bases_key(), LS.syncs_key(), LS.song_pick(tid),
                       self.split, self.threshold, bool(self.spotify_lookup), bool(self.file_first))

    def _kept_pick(self, tid: str):
        """The pick _pick_ahead made for this song, once, while the settings it was made
        under still hold; None otherwise."""
        with self._lock:
            got = self._picks.get(tid)

            for i in got.ids if got else ():
                self._picks.pop(i, None)

        if not self._stands(got, tid, self._song_meta()):
            return None

        rule = getattr(self._here, "rule", None)

        if rule is not None and got.met:
            with rule._lock:
                rule._met.update(got.met)

        DH.TRACE.phase(tid, "ahead", DH.now())
        return got.lines, got.body

    def _stands(self, pick: Pick | None, tid: str, meta: dict) -> bool:
        """Whether a pick is still this song's: recent, under the settings of now, and asked for
        by the same names (listen along asks ahead by Deezer's)."""
        return (pick is not None and mono() - pick.at <= PICK_KEPT
                and pick.key == self._pick_key(tid) and pick.names == _pick_names(meta))

    def coming_pick(self, tid: str, meta: dict):
        """_kept_pick without taking it: (its lines, copied, body), or None."""
        with self._lock:
            got = self._picks.get(tid)

        return (copy.deepcopy(got.lines), got.body) if self._stands(got, tid, meta) else None

    def _busy(self) -> bool:
        """Whether a new track the user is waiting on needs the network now
        (not the one already on screen)."""
        return ((self._loading is not None and self._loading != self._loaded)
                or (self._want is not None and self._want != self._loaded))

    def request_backfill(self, ids) -> None:
        self._chore(_backfill_ids=list(ids), _backfill_at=0)

    def request_genius(self, token, tid, title, artist, ours,
                       asides=(), texts=()) -> None:
        if not self.asks():
            self.genius_ready.emit(tid, None, None)
            return

        self._chore(_genius=(token, tid, title, artist, ours, set(asides), list(texts)))

    def request_roman_ahead(self, tid: str, meta: dict, token: str, ours: list, asides,
                            texts: list, all_texts: list, readings: list) -> None:
        """A coming song's romanisation, Genius's and NetEase's, asked while this one plays
        (see the window's roman_ahead); answered on roman_ahead_ready, once each."""
        if not self.asks():
            return

        with self._lock:
            self._roman_ahead.append((tid, dict(meta), token, list(ours), set(asides), list(texts),
                                      list(all_texts), list(readings)))

            if not self._running(self._roman_thread):
                self._roman_thread = threading.Thread(target=self._romans, name="roman-ahead",
                                                      daemon=True)

                self._roman_thread.start()

    def _romans(self) -> None:
        """request_roman_ahead's asks, one at a time, never while a song is being loaded:
        the song the reader is waiting on comes first, as for _warm."""
        while not self.stop:
            with self._lock:
                if not self._roman_ahead:
                    self._roman_thread = None

                    return

                job = None if self._busy() else self._roman_ahead.pop(0)

            if job is None:
                time.sleep(WARM_LOOK)
                continue

            tid, meta, token, ours, asides, texts, all_texts, readings = job
            mapping = None

            if token:
                try:
                    got = GR.find_romanisation(token, meta.get("title", ""), meta.get("artist", ""),
                                               texts=texts)

                    if got:
                        mapping = offload.call(GR.align, ours, got[0], 0.55, GR.MAX_JOIN, tuple(asides))
                except Exception:                            # noqa: BLE001
                    mapping = None

            try:
                ne = GR.fit_pairs(LS.netease_roman(meta), all_texts, readings) if self._netease_on() else {}
            except Exception:                                # noqa: BLE001
                ne = {}

            if not self.stop:
                self.roman_ahead_ready.emit(tid, mapping, ne)

    def _netease_on(self) -> bool:
        """Whether NetEase is switched on in Sources: off, its romanisation is not asked either."""
        with self._lock:
            return "netease" in self._sources

    def request_ne_roman(self, tid: str, meta: dict, texts: list,
                         readings: list) -> None:
        if not self.asks() or not self._netease_on():
            return

        self._chore(_ne_roman=(tid, dict(meta or {}), list(texts), list(readings)))

    def request_apple(self, tid: str, meta: dict) -> None:
        """Apple Music's sync, to save in place of a Spicy Lyrics one."""
        self._chore(_apple=(tid, dict(meta or {})))

    def request_album(self, uri: str, kind: str = "album") -> None:
        self._chore(_album=(uri, kind) if uri else None)
