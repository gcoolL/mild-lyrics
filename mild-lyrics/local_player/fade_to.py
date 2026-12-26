"""From one of two crossfading songs to the other, or back, by a click on its lyrics: the sound
goes over in a quick overlap. Notes: docs/notes/mild-lyrics/words/lyric_join.md, "Going to the other song"."""

from __future__ import annotations

from .tags import _mono, TURN_S, TURN_STEP

WAIT_MOST = 3.0     # s the song left plays on at its level while the other finds its place


class FadeTo:
    """From one of two crossfading songs to the other, or back, quickly and with no gap."""

    def song_at(self, t: dict, at: float) -> bool:
        """Queue row `t` plays from `at`, the song playing now sounding on until it is heard and
        gone TURN_S later; at once where the two cannot sound together (paused, casting, no link yet)."""
        i = self._row_of(t)

        if i is None:
            return False

        if self._turn_to(i, at):
            return True

        self._blend_drop("a line of the other song")
        if not self.jump(i):
            return False

        self._do("seek", at)
        return True

    def _row_of(self, t: dict) -> int | None:
        """The queue's row that is `t` itself, the nearest one to the song playing."""
        rows = [i for i, x in enumerate(self.queue) if x is t and i != self.idx]

        return min(rows, key=lambda i: abs(i - self.idx), default=None)

    def _turn_to(self, i: int, at: float) -> bool:
        """song_at under a fade; False: nothing was done."""
        t = self.queue[i]

        if (self.player is None or self.cast is not None or self._cued or not self._snap[2]
                or self.loading is not None or self._refetch is not None or self._resume_at is not None
                or not self._ready(i) or (self.can_blend is not None and not self.can_blend())):
            return False

        src = self._src_of(t)

        if src is None:
            return False

        fits, one = self._gap_fits(src), self._on_one()

        if fits != one:
            return False                        # it plays on the other kind of player

        self._note("local-turn", at=self.idx, to=i, pos=round(at, 3), one_output=one, song=t.get("title", "")[:40])

        if one:
            self._gap_next = None

            self.player.turn_to(src, at, self._base(self._cut_of(t)), TURN_S)
            self._turned(i)
            self._load(already=src)

            self._cross = None
            self._seek = [at, _mono(), None]        # held there until it is heard

            with self._lock:
                self._snap = (at, _mono(), True, self._snap[3])

            return True

        pair, k = self._turn_pair(t)
        fresh = pair is None

        if fresh:
            self._blend_drop("a line of the other song")

            pair, k = self._blend_pair(src), 0.0

            pair[1].setVolume(0.0)
            pair[0].setPlaybackRate(self.rate)

        old, was = (self.player, self.out), self.current
        self._blend = self._turn_blend(t, pair, was, old, self._cut, k)
        self.player, self.out = pair

        self._turn_names(old)
        self._turned(i)

        if fresh:
            self._load()
        else:
            self.player.play()                  # (it waited at 0:00 if the crossfade had not begun)
            self._load(already=self.player.source())

        self._cross = None

        self._do("seek", at)
        self._turn_tick()
        return True

    def _turned(self, i: int) -> None:
        """The queue is at row `i`, asked for by hand but not a skip."""
        self.last_step = 1 if i > self.idx else -1
        self.idx, self.ended, self._by_skip = i, False, False
        self._fade_kind = ""

    def _turn_tick(self) -> None:
        self._blend_tick.setInterval(TURN_STEP)
        self._blend_tick.start()

    def _on_one(self) -> bool:
        return self._gap_pair is not None and self.player is self._gap_pair[0]

    def _turn_pair(self, t: dict) -> tuple:
        """(the pair `t` is on already, how far in it is 0..1), or (None, 0.0)."""
        from PyQt6.QtMultimedia import QMediaPlayer

        b = self._blend

        if b is None:
            return None, 0.0

        k = self._turn_k(b)

        if not b["swapped"] and b["t"] is t:
            pair = b["come"]
        elif b["swapped"] and b.get("was") is t:
            pair, k = b["gone"], 1.0 - k
        else:
            return None, 0.0

        S = QMediaPlayer.MediaStatus

        # Played out, it starts at 0:00 again whatever place it is given: loaded anew.
        return (pair, k) if pair[0].mediaStatus() in (S.LoadedMedia, S.BufferedMedia, S.BufferingMedia) else (None, 0.0)

    @staticmethod
    def _turn_k(b: dict) -> float:
        return max(0.0, min(1.0, (_mono() - b["t0"]) / b["n"])) if b["t0"] is not None else 0.0

    @staticmethod
    def _turn_blend(t: dict, come: tuple, was: dict | None, gone: tuple, cut_was: float, k: float) -> dict:
        """A crossfade handed over already, `k` of it done: `gone` still sounds, `come` is the player."""
        now = _mono()

        return {"t": t, "src": come[0].source(), "t0": now - k * TURN_S, "n": TURN_S, "swapped": True, "skip": 0.0,
                "come": come, "gone": gone, "was": was, "cut_was": cut_was, "bys": [], "read": now,
                "k": k, "since": now}

    def _turn_names(self, old: tuple) -> None:
        """_blend_hand, but for a plain pair that was kept as the one to go back to after Sing."""
        if self._is_sing(old[0]) and self._whole_pair is not None and self._whole_pair[0] is self.player:
            self._whole_pair = None
        else:
            self._blend_hand(old)

    def _turn_waits(self, b: dict) -> bool:
        """Whether the fade stands still: its new song (or place) is not heard yet. Counted on, a
        slow one came in at half its level, over a hole where the old one had gone."""
        since = b.get("since")

        if since is None:
            return False

        now = _mono()

        if (self._seek is None and self._resume_at is None and self.loading is None) or now - since > WAIT_MOST:
            b["since"] = None

            return False

        b["t0"] = now - b["k"] * b["n"]

        return True

    def _turn_stays(self, to: float) -> bool:
        """The song playing is sought while two sound together: the other fades out from where it
        is, it is not cut off. False: no two do, or the one output's writer sees to it."""
        b = self._blend

        if self._on_one():
            self.player.seek_fade = TURN_S      # its writer knows whether two sound

            return False

        if b is None or b["t0"] is None:
            return False

        k = self._turn_k(b)

        if b["swapped"]:
            b["n"], b["k"], b["since"] = TURN_S, k, _mono()     # (_turn_waits sets its clock)

            self._turn_tick()

            return True

        self._cross = None
        self._blend = self._turn_blend(self.current, (self.player, self.out), b["t"], b["come"],
                                       self._cut_of(b["t"]), 1.0 - k)

        self._turn_tick()
        return True
