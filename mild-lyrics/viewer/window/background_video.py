"""The music video behind the lyrics."""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QUrl

import music_video as MV
from sound import live_audio as LV
from system import memory_mode as MM
from ..config import app_dir
from ..defaults import CLEAR_MODES
from ..tuning import mono

LOOK_AGAIN = 600.0      # s before a video not found is looked for again: every ask feeds the bot check


class BackgroundVideo:
    """The music video behind the lyrics."""

    def mv_step(self) -> None:
        """The music video behind the lyrics: found, mapped onto the song's clock, kept in step.
        Mild Lyrics' own player, or (Video players: all players) any other, matched by its
        sound as heard off the mixer, else as the stream resolver finds it."""
        io = self.clock.io
        mine = bool(getattr(io, "mine", lambda: False)())
        meta = self.clock.meta or {}
        other = not mine and self.mv_players != MV.PLAYERS[0]
        upload = str(meta.get("upload") or "") if mine else str(meta.get("yt") or "")
        want = ((self.clock.tid, upload)
                if self.music_video and self.bg_mode not in CLEAR_MODES and (mine or other) and self.clock.tid
                else None)
        again = (want is not None and want == self._mv_want and self._mv_got is None
                 and getattr(self, "_mv_retry_at", 0.0) and mono() > self._mv_retry_at)
        cur = (getattr(getattr(self, "local_player", None), "current", None) or {}) if mine else {}
        res = getattr(getattr(self, "local_player", None), "resolver", None)
        got = res.known(cur) if cur.get("stream") and res is not None else None
        length = (float(cur.get("ms") or 0) / 1000.0 or float((got or {}).get("len") or 0.0)
                  or float(meta.get("length") or 0.0))

        # (the queue's length, as the next song's pick had: the player's is the last song's for a moment;
        #  a radio row's video carries none, and its upload's length is the song's)
        if want != self._mv_want or again:       # (again: a lookup that failed, LOOK_AGAIN on; a kept
            self._mv_retry_at = 0.0              #  "none" is answered from the Finder, not YouTube)
            title, artist = str(meta.get("title") or ""), str(meta.get("artist") or "")
            nxt = self._mv_next                  # the song pre-fetched as next: its job carries on
            self._mv_job = (self._mv_next_job if want and nxt and nxt[0] == MV.song_key(title, artist)
                            and abs(nxt[3] - length) < 1.0 else None)

            if want != self._mv_want:
                self._mv_heard_done()

                self._mv_heard = (MV.Heard(want[0], length, mono()) if want and other and length > 0
                                  and MM.pick(self.memory) != "minimal" and not LV.can_hear() else None)

            self._mv_other = other
            self._mv_want, self._mv_got, self._mv_body, self._mv_len = want, None, None, length
            self._mv_t0 = mono()

            self.mv.stop()
            if want:
                threading.Thread(target=self._mv_find, args=(want, title, artist, length), daemon=True).start()

        wait = False                              # another player's song sound still being looked up

        if not want:
            src = ""
        elif mine:
            src = self.own_source()               # (a new source too: the lyrics may come before the song)
        else:
            src, wait = self._mv_other_src(meta, length)

        if want and self._mv_got and not wait and (src or self.body is not None) and (
                self.body is not self._mv_body or src != self._mv_src):
            self._mv_body, self._mv_src = self.body, src     # (the sound needs no lyrics: only captions do)

            threading.Thread(target=self._mv_map, daemon=True,
                             args=(want, self.body, self._mv_got, length, src, self._mv_heard)).start()

        nxt = self._mv_next_song() if want and mine else None   # (the queue is ours alone)

        if nxt != self._mv_next:
            self._mv_next, self._mv_next_vid, self._mv_next_job = nxt, "", None

            if nxt:
                threading.Thread(target=self._mv_find_next, args=(nxt,), daemon=True).start()

        self.mv_store.speed = max(0.1, float(self.mv_speed))
        self.mv_store.at = (self.clock.position(), mono(), self.clock.status == "Playing") if want else None
        h, now = self._mv_heard, mono()

        if h is not None and self.clock.status == "Playing":
            h.played += min(1.0, now - getattr(self, "_mv_tick", now))

        self._mv_tick = now
        self.mv.effect = "fade" if self.calm else self.mv_cuts     # no flash or zoom

        MV.set_width(self.video_width())         # Video sharpness, or the screen moved
        if not want:
            self.mv_store.wish([])
        elif MV.can_build():                     # only the parts each song uses, on its own clock
            self.mv_store.wish([self._mv_job, self._mv_next_job])
        else:                                    # (no ffmpeg: whole videos, sought at their cuts)
            self.mv_store.wish([self._mv_got[0] if self._mv_got else "", self._mv_next_vid])

        if self._in_tray:                # nothing drawn: paused, sought back on the way out
            self.mv.hold()
        elif self.mv.key is not None:
            self.mv.sync(self.clock.position(), self.clock.status == "Playing")

    def _mv_other_src(self, meta: dict, length: float) -> tuple[str, bool]:
        """Another player's song, as _mv_map takes it: "kept" (mapped before), "heard:<n>" (the
        n-th match of what is heard), "" (captions, while too little is heard), else its sound
        looked up (no tap, muted, or heard and not found)."""
        vid = self._mv_got[0] if self._mv_got else ""
        kept = getattr(self, "_mv_kept_for", None)

        if vid and (kept is None or kept[0] != (self._mv_want, vid)):
            self._mv_kept_for = kept = ((self._mv_want, vid), MV.kept_map(
                vid, length, app_dir("cache") / "youtube-captions", heard=True) is not None)

        if kept is not None and kept[0] == (self._mv_want, vid) and kept[1]:
            return "kept", False

        h = self._mv_heard

        if h is None or h.failed or h.deaf():
            return self._mv_other_sound(meta, length)

        n = h.due()

        return (f"heard:{n}" if n else ""), False

    def _mv_hearing(self) -> bool:
        """Whether the mixer tap is wanted for the music video."""
        h = getattr(self, "_mv_heard", None)

        if h is None or h.failed or self._mv_want is None or self._mv_want[0] != h.tid:
            return False

        kept = getattr(self, "_mv_kept_for", None)

        return not (kept is not None and kept[0][0] == self._mv_want and kept[1])

    def _mv_feed(self, x, t: float) -> None:
        """The mixer tap's thread: a block of another player's sound, laid where its clock was."""
        h = self._mv_heard

        if (h is None or t < h.t0 + MV.HEARD_SKIP or self.clock.status != "Playing"
                or self.clock.tid != h.tid):
            return

        h.feed(x, self.clock.position(t), LV.SR)

    def _mv_heard_done(self) -> None:
        """The song changed: its heard map kept when most of it was heard."""
        h = getattr(self, "_mv_heard", None)
        vid = self._mv_got[0] if getattr(self, "_mv_got", None) else ""

        if h is not None and h.runs and vid and h.heard() >= MV.HEARD_KEEP * h.length:
            MV.keep_heard(vid, h.length, h.runs, app_dir("cache") / "youtube-captions")
            MV.log("heard-kept", vid=vid, heard=round(h.heard(), 1))

    MV_SOUND_WAIT = 20.0    # s another player's song sound is waited for before captions map it

    MV_LINK_REST = 3.0      # s a fresh link rests first: yt-dlp links 403 for ~1.6s after extraction

    def _mv_other_sound(self, meta: dict, length: float) -> tuple[str, bool]:
        """(the sound of another player's song, still waiting for it): a heard file, else the
        stream resolver's link, asked once per song in the prefetch lane."""
        lp = getattr(self, "local_player", None)
        res = getattr(lp, "resolver", None)

        if res is None or length <= 0:
            return "", False

        t = {"title": str(meta.get("title") or ""), "artist": str(meta.get("artist") or ""),
             "ms": int(length * 1000), "stream": True}

        for k in ("isrc", "spotify"):
            if meta.get(k):
                t[k] = str(meta[k])

        if not t["title"]:
            return "", False

        kept = lp._heard_file(t, touch=False)[0]

        if kept:
            return kept, False

        key = res.key(t)
        got = res.known(t)

        if got and got.get("url"):
            seen = getattr(self, "_mv_sound_seen", None)

            if seen is None or seen[0] != got["url"]:
                self._mv_sound_seen = seen = (got["url"], mono())

            return ("", True) if mono() - seen[1] < self.MV_LINK_REST else (got["url"], False)

        if getattr(self, "_mv_sound_asked", None) != (self._mv_want, key):
            self._mv_sound_asked = (self._mv_want, key)

            res.want(t)
            return "", True

        return "", key in res.busy and mono() - self._mv_t0 < self.MV_SOUND_WAIT

    def _mv_next_track(self) -> dict | None:
        """The queue's next song, as the local player has it."""
        lp = getattr(self, "local_player", None)

        if lp is None or not lp.queue:
            return None

        i = lp.idx + (0 if lp.repeat == "one" else 1)

        if i >= len(lp.queue):
            if lp.repeat != "all":
                return None

            i = 0

        return lp.queue[i]

    def _mv_next_song(self):
        """The song after this one in Mild Lyrics' queue: (key, title, artist, length, upload), or None."""
        t = self._mv_next_track()

        if t is None:
            return None

        title, artist = str(t.get("title") or ""), str(t.get("artist") or "")

        if not title:
            return None

        return (MV.song_key(title, artist), title, artist, float(t.get("ms") or 0) / 1000.0,
                str(t.get("yt") or "") if t.get("stream") else "")

    def _mv_find_next(self, nxt) -> None:
        """One video ahead: the next song's pick and its map, made now; the store then fetches the
        parts it uses and builds its song-clock file."""
        key, title, artist, length, upload = nxt

        try:
            vid = MV.picture_of(upload) or self.mv_finder.video_of(key, title, artist, length) or ""
        except Exception:                                # noqa: BLE001
            vid = ""

        self.mv_next_found.emit(nxt, vid or "")
        MV.log("next-pick", key=key, vid=vid)
        if vid:
            self._mv_map_next(nxt, vid)

    def _mv_map_next(self, nxt, vid: str) -> None:
        """The next song's sound found in its video now (audio_map keeps it on disk), so the
        change of song waits for no download, decode or build. Its link may come later: the
        resolver fetches songs coming up, so this waits for as long as it is the next song."""
        lp = getattr(self, "local_player", None)
        cache = app_dir("cache") / "youtube-captions"
        length = nxt[3]

        while nxt == self._mv_next and length > 0:
            runs = [(0.0, float("inf"), 0.0)] if vid == nxt[4] else MV.kept_map(vid, length, cache)

            if runs is None:
                t = self._mv_next_track() or {}
                got = (lp.resolver.known(t) if lp is not None and t.get("stream") and lp.resolver is not None
                       else None)
                src = (got or {}).get("url") or t.get("path") or ""

                if not src:
                    time.sleep(5.0)
                    continue

                try:
                    runs = MV.audio_map(vid, src, length, cache) or None
                except Exception:                        # noqa: BLE001
                    runs = None

            vlen = self.mv_store.length(vid) or MV.video_len(vid)

            if runs and not vlen:
                try:
                    vlen = MV.stream(vid)[1]
                except Exception:                        # noqa: BLE001
                    vlen = 0.0

            ps = MV.pieces(runs, length, vlen) if runs and vlen else []

            MV.log("next-map", vid=vid, stretches=len(runs or []), covered=round(sum(b - a for a, b in MV.covered(ps)), 1))
            if MV.covered(ps):
                self.mv_next_mapped.emit(nxt, (vid, ps))

            return

    def on_mv_next_found(self, nxt, vid: str) -> None:
        if nxt == self._mv_next:
            self._mv_next_vid = vid

    def on_mv_next_mapped(self, nxt, job) -> None:
        if nxt == self._mv_next:
            self._mv_next_job = job

    def _mv_find(self, want, title: str, artist: str, length: float) -> None:
        """The video, and how it plays: its song-clock file when one is built for a map kept on
        disk (no lookup at all), else its whole file, else its stream."""
        got = None

        try:
            vid = MV.picture_of(want[1]) or self.mv_finder.video_of(MV.song_key(title, artist), title, artist, length)

            MV.log("pick", vid=vid, title=title, length=length)
            if vid:
                runs = ([(0.0, float("inf"), 0.0)] if vid == want[1]
                        else MV.kept_map(vid, length, app_dir("cache") / "youtube-captions",
                                         heard=getattr(self, "_mv_other", False)))
                vlen = self.mv_store.length(vid) or MV.video_len(vid)
                ps = MV.pieces(runs, length, vlen) if runs and vlen and length else []
                info = self.mv_store.song_info(MV.plan_key(vid, ps)) if MV.covered(ps) else None
                kept = self.mv_store.path(vid)

                if info is not None:
                    got = (vid, QUrl.fromLocalFile(str(self.mv_store.song_path(MV.plan_key(vid, ps)))), vlen,
                           (vid, ps), info)
                elif kept is not None and self.mv_store.length(vid):
                    got = (vid, QUrl.fromLocalFile(str(kept)), self.mv_store.length(vid), None, None)
                else:
                    url, vlen = MV.stream(vid)
                    got = (vid, url, vlen, None, None) if url else None
        except Exception:                                # noqa: BLE001
            got = None

        self.mv_found.emit(want, got)

    def _mv_show_song(self, job, info, kind: str = "song") -> None:
        """The song-clock file up: shown, or swapped in under the stream playing now."""
        path = self.mv_store.song_path(MV.plan_key(*job), kind)

        if path is None or not self._mv_want:
            return

        url = QUrl.fromLocalFile(str(path))

        if self.mv.key == self._mv_want:
            if self.mv.song is not None and self.mv.song == info:
                return

            self.mv.swap(url, info)
        else:
            self.mv.show(self._mv_want, url, info.get("length") or self._mv_len, [(0.0, float("inf"), 0.0)], song=info)

        MV.log("shown", src=kind, key=MV.plan_key(*job), after=round(mono() - self._mv_t0, 2))

    def on_mv_head(self, key: str) -> None:
        """The current song's head file (its next stretch, built while the rest is fetched): shown
        over the stream when the song is inside it; the whole file swaps in once built."""
        if self._mv_job is None or key != MV.plan_key(*self._mv_job) or self.mv.song is not None:
            return

        info = self.mv_store.song_info(key, "head")
        pos = self.clock.position()

        if info and info.get("covered") and info["covered"][0][0] - 1.0 <= pos < info["length"] - 5.0:
            self._mv_show_song(self._mv_job, info, "head")

    def on_mv_stored(self, key: str) -> None:
        """Something now on disk: the current song's song-clock file (shown at once, or swapped
        in under the stream), or (no ffmpeg) its whole video, played from there."""
        if self._mv_job is not None and key == MV.plan_key(*self._mv_job):
            info = self.mv_store.song_info(key)

            if info is not None:
                self._mv_show_song(self._mv_job, info)

            return

        kept = self.mv_store.path(key)

        if kept is None or not self._mv_got or self._mv_got[0] != key or MV.can_build():
            return

        url = QUrl.fromLocalFile(str(kept))
        self._mv_got = (key, url, self._mv_got[2], None, None)

        if self.mv.key is not None:
            self.mv.swap(url)

    def on_mv_found(self, want, got) -> None:
        if want == self._mv_want:
            self._mv_got = got
            self._mv_retry_at = mono() + LOOK_AGAIN if got is None else 0.0

            if got is not None and got[4] is not None:
                self._mv_job = got[3]

                self._mv_show_song(got[3], got[4])

    def _mv_map(self, want, body, got, length: float, song_src: str = "", heard=None) -> None:
        vid, _url, vlen = got[:3]
        cache = app_dir("cache") / "youtube-captions"

        try:
            if vid == want[1]:                           # the audio is this video
                runs = [(0.0, float("inf"), 0.0)]
            elif song_src == "kept":                     # another player's song, mapped before
                runs = MV.kept_map(vid, length, cache, heard=True)
            elif song_src.startswith("heard:") and heard is not None:
                runs = MV.heard_map(vid, heard) or None

                if runs:
                    heard.runs = runs
                elif heard.heard() >= MV.HEARD_GIVE_UP:
                    heard.failed = True                  # (the next step looks its sound up instead)

                runs = runs or MV.clock_map(body, vid, vlen, length, cache)     # captions meanwhile
            else:
                runs = MV.clock_map(body, vid, vlen, length, cache, song_src)
        except Exception:                                # noqa: BLE001
            runs = None

        self.mv_mapped.emit(want, (body, song_src), runs)

    def on_mv_mapped(self, want, read, runs) -> None:
        if want != self._mv_want or read[0] is not self._mv_body or read[1] != self._mv_src or not self._mv_got:
            return

        MV.log("map", stretches=len(runs or []), lyrics=read[0] is not None, after=round(mono() - self._mv_t0, 2))
        if not runs:
            if read[0] is not None and self.mv.song is None:
                self._mv_unmapped = want     # (a held lyric video export stops waiting)

                self.mv.stop()               # no way to keep it in step: the cover, not a drifting picture

            return                           # (no lyrics yet: their captions may still say)

        vid, vlen = self._mv_got[0], self._mv_got[2]
        ps = MV.pieces(runs, self._mv_len, vlen) if vlen and self._mv_len else []

        if MV.covered(ps):
            self._mv_job = (vid, ps)
            info = self.mv_store.song_info(MV.plan_key(vid, ps))

            if info is not None:
                self._mv_show_song(self._mv_job, info)
                return

            self.on_mv_head(MV.plan_key(vid, ps))

        if self.mv.song is not None:
            return                           # a song-clock file plays: the new one swaps in when built

        if self.mv.key != want:
            self.mv.show(want, self._mv_got[1], self._mv_got[2], runs)
            MV.log("shown", src="file" if self._mv_got[1] and not isinstance(self._mv_got[1], str) else "stream",
                   after=round(mono() - self._mv_t0, 2))
        else:
            self.mv.runs = runs
