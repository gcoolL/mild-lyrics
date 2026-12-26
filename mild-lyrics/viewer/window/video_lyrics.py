"""Lyrics moved onto a video's or an upload's clock."""

from __future__ import annotations

import math
import threading
import time

from PyQt6.QtCore import QTimer

import lyric_doc as SL
import lyric_sources as LS
import music_video as MV
from online import yt_captions as YC
from popups import debug_hud as DH
from ..config import app_dir
from ..event_log import follow_log
from ..song_names import watchable
from ..tuning import mono


class VideoLyrics:
    """Lyrics moved onto a video's or an upload's clock."""

    def on_fetched(self, tid: str, lines, body) -> None:
        """A lyric answer off the fetcher: answers for a held-out track go to
        vet_answer, the rest to the screen."""
        if not self.vet_answer(tid, lines, body):
            self.on_lyrics(tid, lines, body)
            self.yt_retime(tid, body)
            if not lines and tid == self.clock.tid and not self.lines:
                self.want_subs(tid, self.clock.meta or {},
                               str(getattr(self.clock.io, "app", "") or ""))

    def yt_retime(self, tid: str, body) -> None:
        """A YouTube video playing here: its lyrics moved onto the video's clock by its captions."""
        vid = str((self.clock.meta or {}).get("yt") or "")

        if not vid or not body or tid != self.clock.tid or SL.payload(body).get("_source") == "youtube" \
                or not self.fetcher.asks():
            return

        release = self._upload_release(vid)

        def work():
            out = None

            if release is not None:
                try:
                    out = YC.shifted(body, self._release_map(tid, vid, *release))
                except Exception:                        # noqa: BLE001
                    out = None

            if out is None:
                try:
                    out = YC.retime(body, YC.captions(vid, app_dir("cache") / "youtube-captions"))
                except Exception:                        # noqa: BLE001
                    out = None

            if out is not None:
                self.yt_ready.emit(tid, body, out)

        threading.Thread(target=work, daemon=True).start()

    RELEASE_WAIT = 60.0     # s the album cut's link is waited for before captions are tried instead

    def _upload_release(self, vid: str):
        """(the album cut by name, the playing upload's sound) when Mild Lyrics plays a chosen
        upload of another length than Apple's (This Is America's video: intro, a silence), else None."""
        import stream_source as SS

        lp = getattr(self, "local_player", None)
        io = self.clock.io
        cur = (getattr(lp, "current", None) or {}) if getattr(io, "mine", lambda: False)() else {}
        res = getattr(lp, "resolver", None)
        ms, card = float(cur.get("ms") or 0), float(cur.get("card_ms") or 0)

        if (res is None or not cur.get("stream") or cur.get("yt") != vid or not ms or not card
                or abs(ms - card) / 1000.0 <= SS.DURATION_SLACK or not cur.get("title")):
            return None

        rel = {"title": str(cur["title"]), "artist": str(cur.get("artist") or ""),
               "album": str(cur.get("album") or ""), "ms": int(card), "stream": True}
        heard = lp._heard_file(cur, touch=False)[0]
        got = res.known(cur)

        return rel, heard or (got or {}).get("url") or ""

    def _release_map(self, tid: str, vid: str, rel: dict, sound: str) -> list:
        """The upload's sound found in the album cut's (worker thread): [(first, last, shift)]
        on the album's clock, which the lyrics follow; [] when either sound is missing."""
        cache, song_len = app_dir("cache") / "youtube-captions", rel["ms"] / 1000.0
        runs = MV.kept_map(vid, song_len, cache)

        if runs is not None:
            return runs

        lp = self.local_player
        src, t0, asked = "", mono(), False

        while not src and mono() - t0 < self.RELEASE_WAIT and tid == self.clock.tid:
            src = lp._heard_file(rel, touch=False)[0] or (lp.resolver.known(rel) or {}).get("url") or ""

            if not src and not asked:
                lp.resolver.want(rel)                    # one lookup, in the prefetch lane

                asked = True

            if not src:
                time.sleep(0.5)

        if not src or tid != self.clock.tid:
            return []

        if sound and vid not in MV.AUDIO:
            MV.AUDIO[vid] = sound                        # the upload as it plays: no lookup of its own

        return MV.audio_map(vid, src, song_len, cache)

    SUBS_AGAIN = 60.0       # s before a video whose subtitles could not be asked for is asked again

    def want_subs(self, tid: str, meta: dict, app: str = "") -> None:
        """A YouTube video with no lyrics: its subtitles, word by word, in
        their place (on a thread; on_subs_ready shows them). Mild Lyrics'
        own player names its upload; a browser's video is found by its
        address, or by its title, channel and length."""
        if not self.yt_subs or not tid or not self.fetcher.asks():
            return

        kept = self._subs_docs.get(tid)

        if kept is not None:                             # found before (while held, say): shown now
            QTimer.singleShot(0, lambda: self.on_subs_ready(tid, kept, True))
            return

        if mono() - self._subs_asked.get(tid, -math.inf) < self.SUBS_AGAIN:
            return

        meta = dict(meta or {})
        io = self.clock.io
        mine = tid == self.clock.tid and bool(getattr(io, "mine", lambda: False)())

        if mine:
            vid = str(meta.get("upload") or meta.get("yt") or "")

            if not vid:
                return
        else:
            if not watchable(app, meta):
                return

            vid = YC.video_id(meta.get("url") or "")

        self._subs_asked[tid] = mono()

        if len(self._subs_asked) > 256:
            self._subs_asked.pop(next(iter(self._subs_asked)))

        cache = app_dir("cache") / "youtube-captions"

        def work():
            doc, final, v = None, True, vid
            began = DH.now()

            try:
                v = v or YC.find_video(str(meta.get("title") or ""),
                                       str(meta.get("artist") or ""),
                                       float(meta.get("length") or 0.0))

                if v:
                    doc = YC.subtitles(v, cache)
            except Exception as exc:                     # noqa: BLE001
                final = False

                follow_log("player", "yt-subs-failed", tid=tid, vid=v,
                           why=f"{type(exc).__name__}: {exc}"[:200])

            follow_log("player", "yt-subs", tid=tid, vid=v, found=doc is not None,
                       kind=(doc or {}).get("_yt_kind", ""))

            self._subs_took[tid] = DH.now() - began

            self.subs_ready.emit(tid, doc, final)

        threading.Thread(target=work, name="yt-subs", daemon=True).start()

    def on_subs_ready(self, tid: str, doc, final: bool) -> None:
        """A video's subtitles came: a held video is let through with them,
        the one on screen shows them while it has no lyrics."""
        if final:
            self._subs_asked[tid] = math.inf

        if not doc:
            return

        self._subs_docs[tid] = doc

        if len(self._subs_docs) > 16:
            self._subs_docs.pop(next(iter(self._subs_docs)))

        lines = self.timeline_of(doc)

        if not lines:
            return

        if tid != self.clock.tid:
            if tid in self.vet_at:
                self.vet_at.pop(tid, None)

                self.vet_body = (tid, lines, doc)

                self.clock.io.allow(tid)

            return

        if self.lines and self.source != "youtube":
            return                                       # lyrics came first: they stay

        self._subs_traced(tid, doc, lines)
        self.on_lyrics(tid, lines, doc, force=True)
        self.toast("no lyrics — showing the video's subtitles")

    def _subs_traced(self, tid: str, doc, lines) -> None:
        """The debug overlay's sources gain "youtube" only once its subtitles are the lyrics shown."""
        secs = self._subs_took.pop(tid, None)     # None: found earlier, shown "…"

        DH.TRACE.asked(tid, "youtube", secs, doc)
        DH.TRACE.end(tid, "youtube", LS.quality(doc), len(lines))

    def on_yt_ready(self, tid: str, was, out) -> None:
        if tid == self.clock.tid and self.body is was:   # still the song, and still those lyrics
            self.on_lyrics(tid, self.timeline_of(out), out, force=True)
