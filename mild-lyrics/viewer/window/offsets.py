"""How far the lyrics are moved: by hand, by device, and as measured."""

from __future__ import annotations

import statistics
import threading
import time

import offload
from sound import audio_analysis as AA, out_delay as OD
from system import memory_mode as MM
from ..defaults import DEFAULTS, DEVICE_APP, DEVICE_POLL, DEVICE_POLL_IDLE, UNPAUSE_MODES
from ..offset_fit import (
    anchors_of, EST_AGREE, EST_CONF_MIN, EST_EAR, EST_MAX, EST_RANGE, estimate_from, lyric_fit,
    MIN_ANCHORS, sung_spans,
)
from ..song_names import off_s
from ..sound_devices import audio_sink
from ..tuning import mono


class Offsets:
    """How far the lyrics are moved: by hand, by device, and as measured."""
    OWN_EST_AFTER = 5.0      # seconds into a song before its audio is fetched again to be heard

    def nudge_offset(self, delta: float) -> None:
        """[ and ] tune this track for the sync on screen, retiring the
        measured offset; a hand 0 is kept; a press arriving at the
        measurement takes it."""
        tid = self.clock.tid

        if not tid:
            self.offset = round(self.offset + delta, 3)

            self.toast(f"global offset {off_s(self.offset)}")
            return

        held = self.hand_key(tid)
        had = held in self.offsets
        base = self.offsets.get(held, self.auto_offset(tid, held))

        if held == tid and self._origin[0] == tid and self._origin[1]:
            self.offsets.pop(tid, None)

            held = self.hand_key(tid)

        want = round(base + delta, 3)
        meas = self.heard_as_measured(tid, want)

        if meas is not None and base != meas and (
                not had or self.heard_as_measured(tid, base) is None):
            self.offsets[held] = meas

            self.toast(f"this sync {off_s(meas)}, as measured "
                       f"(total {off_s(self.track_offset())})")
            return

        self.offsets[held] = want

        self.toast(f"this sync {off_s(self.offsets[held])} "
                   f"(total {off_s(self.track_offset())})")

    def heard_as_measured(self, tid: str, hand: float) -> float | None:
        """The measured offset where hand correction `hand` agrees with it
        (within EST_EAR, same sign, not zero, not railed), else None."""
        if not tid or not self.auto_time or self.upload():
            return None

        got = self.est_raw.get(tid)

        if not got or got.get("cleared"):
            return None

        meas = round(got["delta"], 3)

        if abs(meas) >= EST_RANGE or hand * meas <= 0.0:
            return None

        return meas if abs(hand - meas) <= EST_EAR + 1e-9 else None

    def _watch_device(self) -> None:
        """Which output the sound comes out of, polled off the GUI thread."""
        while not self.fetcher.stop:
            began = mono()

            try:
                dev, name = audio_sink(getattr(self.clock.io, "app", DEVICE_APP))
            except Exception:                            # noqa: BLE001
                dev, name = "", ""

            if dev != self.device:
                self.device_ready.emit(dev, name)

            watching = self.showing() or (self.clock.status == "Playing" and not self._in_tray)

            self._dev_wake.wait(DEVICE_POLL if watching else DEVICE_POLL_IDLE)
            # A wake brings an idle poll forward, never nearer than DEVICE_POLL: every mouse
            # move wakes it, and on Windows each poll is a WinRT call.
            time.sleep(max(0.0, began + DEVICE_POLL - mono()))
            self._dev_wake.clear()

    def offset_key(self) -> str:
        """Which standing offset applies: `player@output`; a bare output key
        (older files) is the starting point for a new player on it."""
        if not self.device:
            return ""

        return f"{self.player}@{self.device}" if self.player else self.device

    def _offset_guess(self, player: str, dev: str) -> float | None:
        """A starting offset for a player not yet heard on this output, worked
        out from the outputs rather than copied from the last one (a dongle and
        Bluetooth on the same headset differ by the Bluetooth delay): the
        player's offset on another output plus how far this output sits from
        that one for players known on both; else what other players use here.
        None when this output is new to everyone."""
        table: dict[str, dict[str, float]] = {}

        for k, v in self.dev_offsets.items():
            p, at, d = str(k).rpartition("@")

            if at and p and d:
                try:
                    table.setdefault(d, {})[p] = float(v)
                except (TypeError, ValueError):
                    continue

        here = {p: v for p, v in table.get(dev, {}).items() if p != player}

        if not here:
            return None

        guesses = []

        for d, row in table.items():
            if d == dev or player not in row:
                continue

            gaps = [here[q] - row[q] for q in here if q in row]

            if gaps:
                guesses.append(row[player] + statistics.median(gaps))

        return round(statistics.median(guesses or list(here.values())), 3)

    def _put_offset_away(self, key: str) -> None:
        """Keep the live offset under `key`, unless it is still the untouched
        guess it started from: a guess left alone is worked out again next
        time, so it never stands in for a real setting in later guesses."""
        if not key:
            return

        g = self._offset_guessed

        if g and g[0] == key and key not in self.dev_offsets and round(self.offset, 3) == g[1]:
            return

        self.dev_offsets[key] = round(self.offset, 3)

    def _swap_offset(self, was: str) -> bool:
        """Put the live offset away under `was` and take out the one for now;
        returns whether the number moved."""
        self._put_offset_away(was)

        self._offset_guessed = None
        key = self.offset_key()

        if not key:
            return False

        before = self.offset

        if key in self.dev_offsets:
            self.offset = round(float(self.dev_offsets[key]), 3)
        elif self.device in self.dev_offsets:
            self.offset = round(float(self.dev_offsets[self.device]), 3)
            self.dev_offsets[key] = self.offset
        else:
            guess = self._offset_guess(self.player, self.device) if self.player else None

            if guess is not None:
                self.offset = guess

            self._offset_guessed = (key, round(self.offset, 3))

        return self.offset != before

    def on_player(self, app: str) -> None:
        """Another player is playing: swap in its standing offset, saying so
        only if the number moved."""
        app = str(app or "")

        if app == self.player:
            return

        was = self.offset_key()
        self.player = app

        if self._swap_offset(was) and was:
            self.toast(f"{app or 'the player'} — offset {off_s(self.offset)}")

    def on_device(self, dev: str, name: str) -> None:
        """The sound moved to another output: swap the global offset per
        output; a new output inherits the current value."""
        if dev == self.device:
            return

        was = self.offset_key()
        self.device = dev
        self.device_name = name or dev

        if not dev:
            self._put_offset_away(was)

            self._offset_guessed = None

            return

        self._swap_offset(was)
        if was:
            self.toast(f"{self.device_name} — offset {off_s(self.offset)}")

    def device_offsets(self) -> dict:
        """Every output's offset with the live one folded in; other keys
        written back as read."""
        got = {k: round(float(v), 3) for k, v in self.dev_offsets.items()}
        key = self.offset_key()
        g = self._offset_guessed

        if key and not (g and g[0] == key and key not in got and round(self.offset, 3) == g[1]):
            got[key] = round(self.offset, 3)

        return got

    def sync_origin(self, doc: dict) -> str:
        """Which sync this is: where it came from and who made and uploaded it."""
        try:
            return " | ".join(x for x in (self.source_name(doc),
                                          self.made_by(doc)) if x)
        except Exception:                                # noqa: BLE001
            return ""

    def hand_key(self, tid: str | None = None) -> str:
        """Where this track's hand correction is kept: `tid@origin`; a bare-tid
        one applies until the track is tuned again."""
        tid = (self.clock.tid or "") if tid is None else tid
        whose, origin = self._origin
        upload = self.upload()

        if upload and isinstance(self.body, dict) and self.body.get("_yt_shift"):
            upload += "~moved"       # lyrics already on the upload's clock: an offset typed before is not theirs

        if not tid or not origin or whose != tid:
            return f"{tid}#{upload}" if tid and upload else tid

        memo = (tid, origin, len(self.offsets), upload)

        if self._hand_memo[:4] == memo:
            return self._hand_memo[4]

        own = f"{tid}@{origin}" + (f"#{upload}" if upload else "")
        key = own

        if not upload and own not in self.offsets and tid in self.offsets and not any(
                k.startswith(tid + "@") for k in self.offsets):
            key = tid

        self._hand_memo = (*memo, key)

        return key

    def upload(self) -> str:
        """The YouTube upload picked by hand that is playing in Mild Lyrics, or "".

        Another recording of the song (a music video's cut): its own hand offset, and
        Spotify's analysis of the album says nothing about it, so nothing is measured.
        """
        return str((self.clock.meta or {}).get("upload") or "")

    def auto_offset(self, tid: str, key: str | None = None) -> float:
        """The measured correction for a track, or 0.0, gated on conf, spread
        and EST_MAX; a hand correction wins."""
        if not tid or not self.auto_time or (key or tid) in self.offsets:
            return 0.0

        own = self.own_est() if tid == self.clock.tid else None

        if own and own.get("sure") and not own.get("cleared"):
            return float(own["delta"])          # heard from the song itself: past EST_MAX too

        if self.upload():
            return 0.0

        got = self.est_raw.get(tid)

        if not got or got.get("cleared") or got["conf"] < EST_CONF_MIN:
            return 0.0

        if got.get("spread", EST_RANGE * 2.0) > EST_AGREE:
            return 0.0

        delta = round(got["delta"], 3)

        return 0.0 if abs(delta) > EST_MAX else delta

    def measure_offset(self) -> None:
        """Read this track's timing against Spotify's analysis once both have
        arrived; cached by track id."""
        tid = self.clock.tid

        if (not tid or self.est_tid == tid or not self.raw or not self.beat.segs
                or self.beat.live or self.beat.own or self.upload()):
            return

        self.est_tid = tid

        self._est_gen += 1

        self.est = self.est_raw.get(tid, {})
        anchors = anchors_of(self.raw)

        if len(anchors) < MIN_ANCHORS:
            return

        # Up to 25ms of arithmetic on a cold track: done off this thread,
        # and out of this process where there is a pool (see offload.py).
        job = (self._est_gen, tid, anchors, list(self.beat.segs),
               list(self.beat.timbre))

        threading.Thread(target=self._measure_off, args=job, name="measure",
                         daemon=True).start()

    def _measure_off(self, gen: int, tid: str, anchors, segs, timbre) -> None:
        try:
            got = offload.call(estimate_from, anchors, segs, timbre)
        except Exception:                                   # noqa: BLE001
            got = {}

        self.measured.emit(gen, tid, got)

    def on_measured(self, gen: int, tid: str, got) -> None:
        """The answer measure_offset asked for, if nothing has moved since."""
        if gen != self._est_gen or tid != self.clock.tid:
            return

        if got:
            if (self.est_raw.get(tid) or {}).get("cleared"):
                got = dict(got, cleared=True)

            self.est_raw[tid] = got

        self.est = self.est_raw.get(tid, {})

    def clear_measured(self, tid: str) -> None:
        """Retire `tid`'s measured offset (the 0 key); kept through re-measures
        so the next play does not bring it back."""
        if tid in self.est_raw:
            self.est_raw[tid] = dict(self.est_raw[tid], cleared=True)

            if tid == self.clock.tid:
                self.est = self.est_raw[tid]

        own = self.own_est_key(tid) if tid == self.clock.tid else ""

        if own in self.est_raw:
            self.est_raw[own] = dict(self.est_raw[own], cleared=True)

    def on_index_progress(self, n: int) -> None:
        self.index_n = n

    @property
    def unpause_delay(self) -> float:
        return self.clock.unpause_delay

    @unpause_delay.setter
    def unpause_delay(self, v: float) -> None:
        self.clock.unpause_delay = max(-1.0, min(1.0, float(v)))

    @property
    def unpause_mode(self) -> str:
        return UNPAUSE_MODES[1] if self.clock.unpause_fixed else UNPAUSE_MODES[0]

    @unpause_mode.setter
    def unpause_mode(self, v: str) -> None:
        self.clock.unpause_fixed = (v == UNPAUSE_MODES[1])

    @property
    def instant_pause(self) -> bool:
        return self.clock.instant

    @instant_pause.setter
    def instant_pause(self, v: bool) -> None:
        self.clock.instant = bool(v)

    @property
    def out_delay(self) -> str:
        return OD.mode

    @out_delay.setter
    def out_delay(self, v: str) -> None:
        OD.mode = v if v in OD.MODES else DEFAULTS["out_delay"]

    def track_offset(self) -> float:
        """Global offset plus this track's correction (hand or measured);
        documents that are not the song's own get the global only."""
        base = self.editor_offset() if self._editor_drives() else self.offset

        if self.live_shown():
            return base

        tid = self.clock.tid or ""
        held = self.hand_key(tid)

        return base + self.offsets.get(held, self.auto_offset(tid, held))

    def lyric_fit(self) -> str:
        if self._fit_memo[0] is not self.raw:
            self._fit_memo = (self.raw, lyric_fit(self.raw) if self.raw else "")

        return self._fit_memo[1]

    def own_est_key(self, tid: str | None = None) -> str:
        """Where an offset heard from our own player's audio is kept: the hand
        offset's key (sync, upload) and the recording; "" when it is not ours."""
        tid = (self.clock.tid or "") if tid is None else tid
        m = self.clock.meta or {}
        audio = str(m.get("yt") or m.get("url") or "")

        if not tid or not audio or not getattr(self.clock.io, "mine", lambda: False)():
            return ""

        return f"own:{self.hand_key(tid)}|{audio}"

    def own_est(self) -> dict | None:
        """This song's heard offset, if it was heard against the lyrics on screen."""
        got = self.est_raw.get(self.own_est_key())

        return got if got and got.get("fit") == self.lyric_fit() else None

    def steer_own_offset(self) -> None:
        """Hear the lyrics' offset from the song itself (AA.lyric_offset), once
        it has played a few seconds; the voice rows are kept for the next lyrics."""
        tid = self.clock.tid

        if (not self.auto_time or not tid or not self.raw or self.live_shown()
                or self.clock.status != "Playing" or mono() - self.track_at < self.OWN_EST_AFTER
                or MM.pick(getattr(self, "memory", "auto")) == "minimal"):
            return

        key = self.own_est_key(tid)
        fit = self.lyric_fit()

        if not key or (key, fit) == self._own_asked:
            return

        audio = key.rsplit("|", 1)[1]
        rows = self._own_vocals[1] if self._own_vocals[0] == audio else None
        src = self.own_source()

        if rows is None and not src:
            return

        self._own_asked = (key, fit)

        if (self.est_raw.get(key) or {}).get("fit") == fit:
            return

        threading.Thread(target=self._own_est_job, name="own-offset", daemon=True,
                         args=(key, fit, audio, src, rows, sung_spans(self.raw),
                               anchors_of(self.raw))).start()

    def _own_est_job(self, key, fit, audio, src, rows, spans, anchors) -> None:
        try:
            if rows is None:
                rows = AA.song_vocals(src)

            got = AA.lyric_offset(rows, spans, anchors) if rows else {}
        except Exception:                                   # noqa: BLE001
            got = {}

        self.own_heard.emit(key, audio, (fit, rows, got))

    def on_own_heard(self, key: str, audio: str, payload) -> None:
        fit, rows, got = payload

        if rows:
            self._own_vocals = (audio, rows)

        if got:
            if (self.est_raw.get(key) or {}).get("cleared"):
                got = dict(got, cleared=True)

            self.est_raw[key] = dict(got, fit=fit, own=True, rev=AA.OFFSET_REV)

    def on_heard(self, domain: str, rows: list, tempo: float) -> None:
        if self.clock.status != "Playing" or (self.beat.segs and not self.beat.live):
            return

        if domain == "mono":
            rows = [(self.clock.position(t), *rest) for t, *rest in rows]

        self.beat.extend(rows, tempo)
