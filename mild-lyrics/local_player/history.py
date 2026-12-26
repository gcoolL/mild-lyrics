"""Queues played before, and the one kept across a restart."""

from __future__ import annotations

import json
import random
import time

from PyQt6.QtCore import QTimer

from .tags import _mono


class History:
    """Queues played before, and the one kept across a restart."""

    def play(self, tracks: list[dict], i: int = 0) -> bool:
        """A new queue, from its row `i`; the one before goes on `past`."""
        if not tracks or not self._make():
            return False

        self._remember(tracks)

        self.queue, self.only = list(tracks), False
        self._resume_at = None
        self._by_skip = False
        self.last_step = 0
        self._cued = False
        self.ended = False

        self._blend_drop("a new queue")

        self.idx = max(0, min(i, len(tracks) - 1))
        self._unshuffled = list(self.queue) if self.shuffle else None

        if self.shuffle:
            first = self.queue.pop(self.idx)

            random.shuffle(self.queue)
            self.queue.insert(0, first)

            self.idx = 0

        self._starts()
        self._load()
        return True

    only = False         # one folder's queue: autoplay adds nothing (Picks.play_only)

    PAST_KEPT = 8        # earlier queues remembered

    PAST_SONGS = 300     # ...and the songs of each that are

    @staticmethod
    def _song_id(t: dict) -> str:
        """Which song a queued track is. A stream's `stream` is just True, so it is told apart by
        its uri, else its name (fields set when it was queued, not ones filled in later): keyed on
        `stream`, every streamed queue looked the same and playing a song from another list never
        put the old queue under Earlier queues."""
        if t.get("path"):
            return "f:" + str(t["path"])

        s = t.get("stream")

        if isinstance(s, str) and s:
            return "s:" + s

        if t.get("uri"):
            return "u:" + str(t["uri"])

        return "n:" + f"{t.get('title') or ''}|{t.get('artist') or ''}".casefold()

    def _as_past(self) -> dict | None:
        """The queue now as one to come back to: its chosen songs, where in them, where in the song."""
        st = self.state()
        q = st.get("queue") or []

        if not 0 <= st.get("idx", -1) < len(q):
            return None

        chosen = [n for n, t in enumerate(q) if n <= st["idx"] or not t.get("_auto")]

        if len(chosen) < 2:
            return None

        lo = max(0, st["idx"] - self.PAST_SONGS // 2)
        keep = [n for n in chosen if n >= lo][:self.PAST_SONGS]

        return {"queue": [q[n] for n in keep], "idx": keep.index(st["idx"]) if st["idx"] in keep else 0,
                "pos": st["pos"], "len": st["len"], "at": time.time()}

    def _remember(self, coming: list[dict] | None = None) -> None:
        """Called before the queue is replaced: the old one goes on `past`, unless `coming` is the
        same songs (another song of the same list was picked)."""
        if not self.remember or len(self.queue) < 2:
            return

        if coming is not None:
            mine = {self._song_id(t) for t in self.queue if not t.get("_auto")}

            if {self._song_id(t) for t in coming} == mine:
                return

        old = self._as_past()

        if old is None:
            return

        ids = [self._song_id(t) for t in old["queue"]]
        self.past = [o for o in self.past if [self._song_id(t) for t in o["queue"]] != ids]

        self.past.insert(0, old)
        del self.past[self.PAST_KEPT:]

        self._past_dirty = True

    def back_to(self, k: int) -> bool:
        """Earlier queue `k` plays on from where it was left; the queue now takes its place in `past`."""
        if not 0 <= k < len(self.past) or not self._make():
            return False

        old = self.past.pop(k)
        self._past_dirty = True

        self._remember()

        q = [t for t in old.get("queue") or [] if isinstance(t, dict) and (t.get("path") or t.get("stream"))]

        if not q:
            return False

        self.queue, self.only = q, False
        self.idx = max(0, min(int(old.get("idx") or 0), len(q) - 1))
        self._by_skip = False
        self.last_step = 0
        self._cued = False
        self.ended = False

        self._blend_drop("an earlier queue")

        pos = float(old.get("pos") or 0.0)
        length = float(old.get("len") or 0.0)
        at = pos if pos > 3 and not (length and pos > length - 3) else None

        self._starts()
        self._load()

        self._resume_at = at

        self.changed.emit()
        return True

    def forget_past(self, k: int) -> None:
        if 0 <= k < len(self.past):
            del self.past[k]

            self._past_dirty = True

            self.changed.emit()

    @staticmethod
    def _past_path(path):
        return path.with_name(path.stem + "-earlier.json")

    KEEP_OUT = ("_retries", "_retried", "_failed_at", "_ord")

    def state(self) -> dict:
        """What to come back to: the volume, how you skip, the queue, where in it, and where in the song."""
        kept = {"volume": round(self.volume, 3), "volume_scale": "cubic", "bursts": self.bursts[-self.BURSTS_KEPT:]}

        if not self.queue:
            return kept

        with self._lock:
            pos, at, on, length = self._snap

        if self._resume_at is not None:
            pos = self._resume_at           # still loading to there
        elif on:
            pos += (_mono() - at) * self.rate

        return {**kept, "queue": [{k: v for k, v in t.items() if k not in self.KEEP_OUT} for t in self.queue[:500]],
                "idx": self.idx, "pos": round(max(0.0, pos), 2), "len": length,
                "shuffle": self.shuffle, "repeat": self.repeat, "active": self.active, "at": time.time(),
                **({"only": True} if self.only else {})}

    def hush(self) -> None:
        """Silence and pause every player at once on quit, unheard by the rest of the app:
        the shutdown after the window closes took seconds with the song still playing."""
        from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer

        with self._lock:
            pos, at, on, length = self._snap

            if on:
                self._snap = (pos + (_mono() - at) * self.rate, _mono(), False, length)   # saved where it went quiet

        for out in self.findChildren(QAudioOutput):
            out.setMuted(True)

        for pl in self.findChildren(QMediaPlayer):
            pl.blockSignals(True)
            pl.pause()

    def save(self, path) -> None:
        """state() on disk, and the earlier queues beside it when they changed."""
        st = self.state()

        try:
            path.parent.mkdir(parents=True, exist_ok=True)

            tmp = path.with_suffix(".tmp")

            tmp.write_text(json.dumps(st), encoding="utf-8")
            tmp.replace(path)
        except OSError:
            pass

        if self._past_dirty:                # its own file: written when it changes, not every save
            try:
                text = json.dumps({"v": 1, "past": self.past})
                tmp = self._past_path(path).with_suffix(".tmp")

                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self._past_path(path))

                self._past_dirty = False
            except (OSError, TypeError, ValueError):
                pass

    def restore(self, path) -> bool:
        """The queue as it was when the app last closed, paused where it was; its songs are
        resolved after WARM_AFTER, so Play starts at once. Another player already playing
        keeps the window (HAND_BACK)."""
        try:
            got = json.loads(self._past_path(path).read_text(encoding="utf-8")).get("past") or []
            self.past = [o for o in got if isinstance(o, dict) and isinstance(o.get("queue"), list)
                         and len(o["queue"]) >= 2][:self.PAST_KEPT]
        except (OSError, ValueError, AttributeError):
            pass

        try:
            st = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False

        try:
            v = max(0.0, min(1.0, float(st.get("volume", self.volume))))
            # saved before 1.2: an amplitude; the same loudness on the bar's cubic scale
            self.volume = v if st.get("volume_scale") == "cubic" else v ** (1 / 3)
        except (TypeError, ValueError):
            pass

        self.bursts = [int(n) for n in st.get("bursts") or [] if isinstance(n, int) and n > 0][-self.BURSTS_KEPT:]
        q = [t for t in st.get("queue") or [] if isinstance(t, dict) and (t.get("path") or t.get("stream"))]

        if not q:
            return False

        for t in q:
            if self._heard_before_mark(t):
                t["heard"] = True

        self.queue, self.only = q, bool(st.get("only"))
        self.idx = max(0, min(int(st.get("idx") or 0), len(q) - 1))
        self.shuffle = bool(st.get("shuffle"))
        self.repeat = st.get("repeat") if st.get("repeat") in ("off", "all", "one") else "off"
        pos = float(st.get("pos") or 0.0)
        length = float(st.get("len") or 0.0) or (q[self.idx].get("ms") or 0) / 1000.0

        if length and pos > length - 3:
            pos = 0.0

        self._resume_at = pos
        self._cued = True
        self.active = bool(st.get("active"))
        now = _mono()

        with self._lock:
            self._snap = (pos, now, False, length)

        self._paused_at = now - 3600          # long paused: a player that is playing keeps the window

        if any(t.get("stream") for t in q[self.idx:self.idx + 1 + self.AHEAD]):
            QTimer.singleShot(int((self.WARM_ACTIVE if self.active else self.WARM_AFTER) * 1000), self._warm)

        return True

    @staticmethod
    def _heard_before_mark(t: dict) -> bool:
        """A queued play-log row saved before `heard` was set: YouTube art, a length off Apple's.
        Hymn for the Weekend sat at 245.8s (Apple 258.8) and played a live upload (2026-10-31)."""
        import stream_source as SS

        art, ms, card = t.get("art") or "", t.get("ms") or 0, t.get("card_ms") or 0

        return (bool(t.get("stream")) and "heard" not in t and bool(ms and card)
                and abs(ms - card) / 1000.0 > SS.DURATION_SLACK
                and ("googleusercontent.com/" in art or "ytimg.com/" in art))

    WARM_AFTER = 4.0     # after startup settles: resolve the restored song and the next few

    WARM_ACTIVE = 0.5    # the queue last played here: its links at once, so Play does not wait

    def _warm(self) -> None:
        """The restored queue's links, fetched before Play is pressed (no audio, nothing loaded).
        Loading the song itself as well was tried and taken out; see home_page.md, 2026-10-22."""
        if not self._cued:
            return

        if self.resolver is None and self.ensure is not None:
            self.ensure()

        t = self.current

        if self.resolver is None or t is None:
            return

        if t.get("stream"):
            self._want(t)

        self._prefetch_quiet()

    def start_cued(self) -> None:
        """Play pressed on a restored queue: load where it was and carry on from there."""
        if not self._make():
            self.failed.emit("Qt Multimedia is not available")
            return

        self._cued = False

        self._starts()

        at, i = self._resume_at, self._ready_from(self.idx, 1)

        if i != self.idx and i < len(self.queue):
            self.idx, at = i, None              # offline, and that song is not here

        self._load()

        self._resume_at = at

    def replace_after(self, tracks: list[dict]) -> None:
        """Everything after the song playing becomes `tracks`; the song plays on."""
        self.queue[self.idx + 1:] = list(tracks)

        self.changed.emit()
        self._prefetch_quiet()

    def set_shuffle(self, on: bool) -> None:
        """Shuffle on or off now, not from the next queue: on, what is still to
        come is shuffled and the song playing stays where it is; off, the queue
        goes back to the order it was in, where it is still the same songs (one
        added or taken away since: it stays as it is)."""
        on = bool(on)

        if on == self.shuffle:
            return

        self.shuffle = on

        if not self.queue or not 0 <= self.idx < len(self.queue):
            self._unshuffled = None

            return

        cur = self.queue[self.idx]

        if on:
            self._unshuffled = list(self.queue)
            rest = self.queue[self.idx + 1:]

            random.shuffle(rest)

            self.queue[self.idx + 1:] = rest
        else:
            was, self._unshuffled = self._unshuffled, None

            if (not was or len(was) != len(self.queue)
                    or {id(t) for t in was} != {id(t) for t in self.queue}):
                return

            self.queue = was
            self.idx = next(i for i, t in enumerate(was) if t is cur)

        self.changed.emit()
        self._prefetch_quiet()

    def enqueue(self, tracks: list[dict], next_: bool = False) -> None:
        if not self.queue:
            self.play(tracks)
            return

        if next_:
            at = self.idx + 1
        else:
            # added by hand: after the other songs added by hand, before what autoplay found
            at = next((i for i in range(self.idx + 1, len(self.queue)) if self.queue[i].get("_auto")),
                      len(self.queue))

        self.queue[at:at] = list(tracks)

        self.changed.emit()
        self._prefetch_quiet()

    def _ready(self, i: int) -> bool:
        """Whether queue row `i` can play now; offline, the row becomes the copy on this computer."""
        if self.ready is None:
            return True

        t = self.queue[i]
        got = self.ready(t)

        if got is not None and got is not t:
            self.queue[i] = {**got, **{k: v for k, v in t.items() if k in ("_auto", "_hop", "_src", "guest")}}

        return got is not None

    def _ready_from(self, i: int, d: int) -> int:
        """The first row from `i` on, going `d`, that can play now; past the end when none does."""
        while 0 <= i < len(self.queue) and not self._ready(i):
            i += d

        return i
