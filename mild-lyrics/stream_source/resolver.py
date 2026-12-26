"""Resolver: from a song's names to the audio that is it."""

from __future__ import annotations

import concurrent.futures as CF
import json
import pathlib
import re
import sys
import threading
import time
import unicodedata
import urllib.parse

from PyQt6.QtCore import pyqtSignal, QObject, QTimer

import lyric_sources as LS
from system import chores as CH
from . import spotify_ids
from .cuts import not_recording, twin_cut, versions, wants_clean
from .deezer import _dz_cover, deezer_row
from .single_covers import single_art, SINGLE_V
from .spotify_ids import song_key, spotify_id_of
from .web import _get, close_pools, DURATION_SLACK, DZ, in_lane, keep_text, norm, Pool, youtube_art
from .youtube_music import (
    _credited, _credits, _feat_credits, _ytm_rows, NOT_THEIRS, OTHER_CUT, PICK_V, TAG_TAIL,
    TWIN_V,
)
from .ytdlp import _audio, _ytdl, drop_credited_feat, recase, YouTubeBlocked, yt_blocked


def release_of(title: str, artist: str, length: float = 0, album: str = "", clean: bool = False,
               also: float = 0) -> list[str]:
    """The release itself on YouTube Music, best first: same name, same artist, same length to 2s. A cut not
    asked for (live, remix...) is refused; the explicit copy comes before a clean one unless the clean edit
    is asked for; then the album breaks a tie."""
    who = norm(artist.split(",")[0])
    want = norm(title)
    # A music video's "Tacones Rojos With John Legend" is the release "Tacones Rojos" crediting him.
    m = re.match(r"(.+?)\s+with\s+(.+)$", title, re.I)
    plain, guest = (norm(m.group(1)), norm(re.split(r",|&", m.group(2))[0])) if m else ("", "")
    asks_cut = bool(OTHER_CUT.search(title))
    asked = (_credits(artist) | _feat_credits(title)) - {who}
    queries, keep, seen = [f"{artist.split(',')[0]} {title}"], [], set()

    for q in queries:                        # one more, naming the guests, if no row credits them
        try:
            rows = _ytm_rows(q)
        except Exception:                                      # noqa: BLE001
            break

        for r in rows:
            if r["id"] in seen:
                continue

            seen.add(r["id"])
            if not r["atv"]:
                continue

            name = norm(TAG_TAIL.sub("", r["title"]))
            guested = bool(plain) and name == plain and _credited(guest, r["artist"])

            if (name != want and not guested) or (norm(r["title"]) != want and OTHER_CUT.search(r["title"])):
                continue

            if who and not _credited(who, r["artist"]):
                continue

            if NOT_THEIRS.search(r["artist"] + " " + r["album"]) and not NOT_THEIRS.search(title + " " + album):
                continue

            if not asks_cut and OTHER_CUT.search(r["title"] + " " + r["album"]) and not OTHER_CUT.search(album):
                continue

            gap = abs(r["secs"] - length) if length and r["secs"] else 0.0

            if length and gap > 2.0:
                if not (also and r["secs"] and abs(r["secs"] - also) <= 2.0):
                    continue

                gap = 1.5 + abs(r["secs"] - also)        # at Apple's length: after any copy at the asked one

            # a copy crediting someone not asked for is the guest version: "Tacones Rojos" with John Legend;
            # YouTube Music names guests in the title ("Take Me to the Beach (feat. Ado)"), one single per guest
            theirs, ours = _credits(r["artist"]) | _feat_credits(r["title"]), _credits(artist) | _feat_credits(title)
            extra = bool(theirs - ours - {guest})

            keep.append((extra, bool(ours - theirs - {who}), r["explicit"] == clean,
                         gap - (0.5 if album and norm(album) == norm(r["album"]) else 0.0), r["id"]))

        if len(queries) == 1 and asked and not any(not k[1] for k in keep):
            queries.append(f"{queries[0]} {' '.join(sorted(asked))}")   # the Jungeli single was past the first page
        elif len(queries) == 1 and not clean and keep and all(k[2] for k in keep) \
                and any(r["explicit"] and _credited(who, r["artist"]) for r in rows):
            queries.append(f"{queries[0]} explicit")   # a page shows one of a clean/explicit pair (Popular)

    keep.sort()
    return [vid for *_rank, vid in keep]


def isrc_release(isrc: str) -> str:
    """The release with this ISRC on YouTube Music, or "". Its search finds an ISRC as the first
    row, then unrelated songs, so a row counts only with Deezer's name, artist and length for it."""
    try:
        dz = _get(f"{DZ}/track/isrc:{isrc}")
        rows = _ytm_rows(isrc)
    except Exception:                                          # noqa: BLE001
        return ""

    if not isinstance(dz, dict) or not dz.get("title"):
        return ""

    want = {norm(dz.get("title_short") or ""), norm(dz["title"])} - {""}
    who = norm((dz.get("artist") or {}).get("name", ""))
    secs = float(dz.get("duration") or 0)

    for r in rows[:3]:
        if r["atv"] and norm(TAG_TAIL.sub("", r["title"])) in want and (not who or _credited(who, r["artist"])) \
                and (not secs or not r["secs"] or abs(r["secs"] - secs) <= 2.0):
            return r["id"]

    return ""


def _letters(s: str) -> str:
    """An upload's title as letters and digits only, brackets kept: "STARSET - [aether]" is "starsetaether"."""
    s = unicodedata.normalize("NFKD", s or "").casefold()

    return "".join(ch for ch in s if ch.isalnum() and not unicodedata.combining(ch))


def _candidates(title: str, artist: str, length: float = 0, album: str = "", clean: bool = False,
                also: float = 0, isrc: str = "", wide: bool = False, stop=None, urgent: bool = True) -> list[str]:
    """Uploads of this recording, best first: with an ISRC that very pressing, YouTube Music's own release
    (release_of), else the editor's search (local_align.find) and yt-dlp's own. `wide`: only the search past
    the release, for when it will not play."""
    exact = isrc_release(isrc) if isrc and not wide else ""
    got = [] if wide else release_of(title, artist, length, album, clean, also)

    if not exact and len(got) > 1:           # same-named twins: the guests decide (see twin_cut)
        best = twin_cut(title, artist, length, got[0])
        got = [best] + [v for v in got if v != best]

    if exact or got:
        return [exact] * bool(exact) + [v for v in got if v != exact]

    try:
        from music import local_align as LA

        a = artist.split(",")[0].strip()
        found = [u for u, _d in LA.find(f"{a} {title}", length, artist=a, title=title, refuse=not_recording(title),
                                        named=True, stop=stop, urgent=urgent)]

        if found:
            return found[:5]
    except Exception:                                        # noqa: BLE001
        pass

    q = f"{artist.split(',')[0]} {title}"
    out, refuse = [], not_recording(title)
    want, who = "".join(norm(title).split()), "".join(norm(artist.split(",")[0]).split())
    # an upload that names the song, by the artist (in its title or as its channel)
    names = lambda e: (not want or want in _letters(e.get("title", ""))) and (not who or who in _letters(
        f"{e.get('title', '')} {e.get('channel') or ''} {e.get('uploader') or ''}"))

    try:
        with _ytdl({"extract_flat": "in_playlist", "playlistend": 4}) as y:
            got = y.extract_info("https://music.youtube.com/search?q=" + urllib.parse.quote_plus(q) + "#songs",
                                 download=False)

        out += [e["id"] for e in (got.get("entries") or [])[:4]
                if e.get("id") and names(e) and not refuse.search(e.get("title") or "")]
    except Exception:                                        # noqa: BLE001
        pass

    try:
        with _ytdl({"extract_flat": "in_playlist"}) as y:
            got = y.extract_info(f"ytsearch5:{q} audio", download=False)

        out += [e["id"] for e in (got.get("entries") or []) if e.get("id") and e["id"] not in out
                and names(e) and not refuse.search(e.get("title") or "")]
    except Exception:                                        # noqa: BLE001
        pass

    return out


def _vid(c: str) -> str:
    """An upload's id, from a bare id or a watch link."""
    return c.split("v=", 1)[1].split("&", 1)[0] if "v=" in c else c


class _Passed(Exception):
    """A song asked to play now was skipped past while it was being looked for."""


def shared_text(o, seen: dict | None = None):
    """`o` (as json.loads gave it) with each repeated string kept once: an album's cover
    link, its name and its artists repeat on every song of it. json.loads shares keys
    only. streams.json at 2254 songs: 4.88 MB -> 4.24 MB (12-12)."""
    seen = {} if seen is None else seen

    if isinstance(o, dict):
        return {k: shared_text(v, seen) for k, v in o.items()}

    if isinstance(o, list):
        return [shared_text(v, seen) for v in o]

    if isinstance(o, str):
        return seen.setdefault(o, o)

    return o


def _whole_title(t: dict) -> str:
    """The catalogue's title with its brackets, which key() drops: "(Live)" is another cut. Not the guests: key() has them."""
    title = LS.FEATURING.sub(" ", t.get("src_title") or t.get("title", "")).casefold().strip()

    return re.sub(r"[\W_]+", " ", title).strip() or title


class Resolver(QObject):
    """Track -> {"url", "expires", "spotify", "yt", "len"} on a thread; `ready(key, info|None)`.
    A plugin's audio (plugins.find_audio) is asked for first; its answer carries "source"."""

    ready = pyqtSignal(str, object)
    found_spotify = pyqtSignal(str)         # a song's Spotify id, found after it was already playable
    mended = pyqtSignal(object)             # the names of sets a kept card was moved off: rows on them follow (off_set)
    SP_V = 7                                # 5: Spicy's search (misses asked again); 6: kept ids with no community sync too
    #                                         7: misses again, now asked without a "ft. X" in the title
    SP_AGAIN, SP_RETRY = 86400.0, 600.0     # not on Spotify: ask tomorrow; could not ask: in ten minutes
    SP_GRACE = 1.5                          # once the audio is ready, how much longer the id is waited for
    PLUGIN_WAIT = (8.0, 15.0)               # seconds each plugin has to answer: the song asked to play, one coming up

    def __init__(self, keep: pathlib.Path) -> None:
        super().__init__()

        self.keep = keep
        self.ids: dict[str, dict] = {}
        self._writing = threading.Lock()
        self.busy: set[str] = set()
        self._lock = threading.Lock()
        self._pool = Pool(4)       # songs coming up
        self._now = Pool(2)        # the song asked to play: never behind the prefetches
        self._sp = Pool(4)         # Spotify ids, which can take 20s: never held up for
        self.warm = None     # (url) -> fetch a found single cover into the covers' disk cache (the window sets it)
        self._sp_now = Pool(1)     # the playing song's id: never behind the prefetches' lookups
        self._jobs: dict[str, tuple[CF.Future, bool]] = {}     # key -> (job, asked to play now)
        self._current = ""                          # the last song asked to play now; older asks give way
        self.log = None                             # log(event, **fields): the local player's follow.log
        self.off = self.quiet = None                # () -> bool: offline, no song / no id looked for (offline_songs)
        self._sp_jobs: dict[str, CF.Future] = {}
        self._single_asked: set[str] = set()       # single_due: once per run
        self._card_asked: set[str] = set()         # ...and mend_card from it
        self._mends: list[str] | None = None       # cards still to ask again (mend_next), None until looked through
        self._mend_rest = 0.0                      # ...and until when Apple is left alone
        self._refused: tuple | None = None         # off_set's lists, made again when a card is mended
        self._plug_no: dict[str, tuple] = {}       # key -> the plugin sources that had nothing for it, this run
        self._ahead: set[str] = set()              # songs coming up, as the player last said (set_ahead)
        self._ahead_asked: set[str] = set()        # look-aheads asked for (want(ahead=True)), not yet done
        self._missed: dict[str, float] = {}        # key -> when a search found no copy (MISS_AGAIN)
        self.urls = keep.with_name("stream-urls.json")

        spotify_ids.ARTISTS_FILE = keep.with_name("spotify-artists.json")

        try:
            self.ids = shared_text(json.loads(keep.read_text(encoding="utf-8")))
        except Exception:                                    # noqa: BLE001
            self.ids = {}

        try:
            now = time.time()
            self.live = {k: v for k, v in json.loads(self.urls.read_text(encoding="utf-8")).items()
                         if v.get("expires", 0) - now > 600
                         and (v.get("whole") or "googlevideo.com/" not in v.get("url", ""))   # else maybe a capped link
                         and (self.ids.get(k) or {}).get("v", 0) >= PICK_V}   # an older pick's link: pick again
        except Exception:                                    # noqa: BLE001
            self.live = {}

    @staticmethod
    def key(t: dict) -> str:
        """The song by its catalogue name and the length it came with (`src_ms`): the same key before and
        after Apple's name and length are merged in. A song that came with no length changed keys as it
        loaded: its link and kept copy were not found again, nor was it kept (2026-12-24)."""
        title, artist = t.get("src_title") or t.get("title", ""), t.get("src_artist") or t.get("artist", "")
        # norm() drops "(feat. X)": the Ernia cut of Take Me to the Beach was kept as the solo's
        feat = sorted(LS._featured(title) - set(LS._who(artist)))

        return f"{norm(title)}{' ft ' + ' '.join(feat) if feat else ''}|{norm(artist)}|" \
               f"{int((t.get('src_ms', t.get('ms')) or 0) // 4000)}"

    @staticmethod
    def plugin_sources() -> tuple:
        """The running plugins that offer audio ("plugin:<id>"), in the order they are asked."""
        PL = sys.modules.get("plugins")

        try:
            return tuple(PL.audio_sources()) if PL is not None else ()
        except Exception:                                    # noqa: BLE001
            return ()

    def _plugins_may(self, k: str, t: dict) -> bool:
        """Whether a plugin may still offer this song's audio: one is on, the song is not an
        upload picked by hand (a YouTube result, a pasted link), and they have not all had
        nothing for it this run."""
        if t.get("yt") or t.get("video"):
            return False

        src = self.plugin_sources()

        return bool(src) and self._plug_no.get(k) != src

    def known(self, t: dict) -> dict | None:
        """A resolution still good to play, or None."""
        k = self.key(t)
        got = self.live.get(k)

        if got and got.get("source") and got["source"] not in self.plugin_sources():
            return None                      # its plugin was switched off: resolved again

        if got and not got.get("source") and self._plugins_may(k, t):
            return None                      # a plugin is asked before the upload found earlier

        if got and self._stray_guest((self.ids.get(k) or {}).get("meta") or {}):
            return None                      # another guest's cut: _resolve checks it (the kept link skipped that)

        if self._other_pressing(t, self.ids.get(k) or {}):
            return None

        # a Policy link (SoundCloud) need only open: its segments last hours, the playlist ~5 min
        need = 30 if got and "Policy=" in got["url"] else 300

        return got if got and got["expires"] - time.time() > need else None

    @staticmethod
    def _other_pressing(t: dict, saved: dict) -> bool:
        """Whether the kept upload was picked by name, or for another ISRC, while this song asks for
        its ISRC's own pressing (`pressing`: a listener given a sharer's file; Deezer's rows may be clean edits)."""
        isrc = str(t.get("isrc") or "") if t.get("pressing") else ""

        return bool(isrc) and not t.get("yt") and saved.get("isrc") != isrc

    def spotify_of(self, t: dict) -> str:
        """The song's Spotify id: the item's own, unless it is a copy of one this lookup replaced."""
        saved = self.ids.get(self.key(t)) or {}
        own = t.get("spotify", "")

        if own and (saved.get("x") or {}).get(own):
            return saved["x"][own]               # a clean pressing's explicit one (see explicit_of)

        return saved.get("spotify", "") if not own or own == saved.get("sp_was") else own

    def yt_of(self, t: dict) -> str:
        saved = self.ids.get(self.key(t)) or {}
        tw = saved.get("twin") or {}

        if t.get("yt") and not t.get("video") and tw.get("v") == TWIN_V and tw.get("of") == t["yt"]:
            return tw.get("to") or t["yt"]

        return t.get("yt") or saved.get("yt", "")

    def pick_of(self, t: dict) -> dict | None:
        """The upload a song would play with no search, live link or not: {"yt", "spotify",
        "meta", "lens"}; None where _resolve would pick it again."""
        if self._plugins_may(self.key(t), t):
            return None                      # a plugin is asked first: no saved upload stands in

        saved = self.ids.get(self.key(t)) or {}
        vid = t.get("yt") or saved.get("yt", "")

        if not vid or (not t.get("yt") and (saved.get("v", 0) < PICK_V or saved.get("hand"))):
            return None

        tw = saved.get("twin") or {}

        if t.get("yt") and not t.get("video") and tw.get("v") == TWIN_V and tw.get("of") == vid:
            vid = tw.get("to") or vid        # the guest's cut of a same-named twin (see twin_cut)

        meta = saved.get("meta") or {}

        if self._stray_guest(meta):
            return None

        lens = () if t.get("yt") else ((t.get("ms") or 0) / 1000.0, (meta.get("card_ms") or 0) / 1000.0)

        return {"yt": vid, "spotify": self.spotify_of(t), "meta": meta, "lens": lens}

    def pick_like(self, t: dict, kept: list[tuple[str, dict]]) -> dict | None:
        """pick_of for a song filed under another length, out of the store's rows of its name (Store.filed): one
        that came with no length has a key of its own, and Bones, on disk, was asked of YouTube (2026-12-24)."""
        if any(t.get(x) for x in ("yt", "video", "pressing")) or wants_clean(t) or self._plugins_may(self.key(t), t):
            return None

        for vid, row in kept:
            card = row["card"]
            saved = self.ids.get(card["key"]) or {}
            meta = saved.get("meta") or {}
            want = (t.get("ms") or card.get("ms") or 0) / 1000.0

            if (saved.get("yt") == vid and saved.get("v", 0) >= PICK_V and not saved.get("hand")
                    and not self._stray_guest(meta) and _whole_title(t) == _whole_title(card)
                    and abs(float(row.get("len") or 0) - want) <= DURATION_SLACK):
                return {"yt": vid, "spotify": self.spotify_of(t) or saved.get("spotify", ""), "meta": meta,
                        "lens": (want,)}

        return None

    def sp_due(self, saved: dict) -> bool:
        """Whether to look for a song's Spotify id (again); a found one is only checked, once."""
        if saved.get("spotify"):
            return saved.get("sp_v") != self.SP_V

        if saved.get("sp_v") != self.SP_V:
            return True

        n = int(saved.get("sp_n") or 1)
        wait = min(self.SP_AGAIN, self.SP_RETRY * 2 ** (n - 1)) if saved.get("sp_unsure") else self.SP_AGAIN

        return time.time() - float(saved.get("sp_tried") or 0) > wait

    def sp_note(self, saved: dict, sid: str, trouble: list) -> None:
        saved["spotify"] = sid
        saved["sp_v"] = self.SP_V

        if not sid:
            saved["sp_tried"] = time.time()
            saved["sp_unsure"] = bool(trouble)

            saved.pop("sp_nosession", None)

            saved["sp_n"] = int(saved.get("sp_n") or 0) + 1 if trouble else 0   # unsure again: wait twice as long

    def look_spotify(self, t: dict, k: str = "", now: bool = False) -> CF.Future | None:
        """Look for a song's Spotify id on the side; the lookup already running if there is one.
        `now` for the song playing: queued behind 8 prefetch lookups, Loca's id took 36s (2026-11-02)."""
        if self.quiet is not None and self.quiet():
            return None

        k = k or self.key(t)
        kept = (self.ids.get(k) or {}).get("spotify", "")

        if t.get("spotify") and t["spotify"] != kept:
            return self.explicit_of(t, k, now)

        if not self.sp_due(self.ids.get(k) or {}):
            return None                      # (the same id as kept: a queue item's copy of this lookup's)

        with self._lock:
            if ("sp|" + k) in self.busy:
                f = self._sp_jobs.get(k)

                if not (now and f is not None and f.cancel()):
                    return f                 # running already: that one

            self.busy.add("sp|" + k)

        def run() -> str:
            trouble: list = []
            old = int((self.ids.get(k) or {}).get("sp_v") or 0)

            try:
                # A kept id from the old chain is searched once unless its held Spicy doc is a
                # community sync (beamer boy: a duplicate EP copy, Apple's sync only, 2026-11-05).
                # A search's id is explicit-aware already (spicy_track_id).
                if kept and old < 6 and not LS.community_sync(LS.spicy_held(kept)):
                    sid = spotify_id_of(t, trouble, wants_clean(t), look_ahead=not now) or kept
                else:
                    sid = kept or spotify_id_of(t, trouble, wants_clean(t), look_ahead=not now)

                if sid == kept and kept and old < 4 and not wants_clean(t):
                    sid = LS.explicit_twin(kept) or kept
            except Exception:                                # noqa: BLE001
                sid, trouble = kept, ["?"]

            with self._lock:
                self.busy.discard("sp|" + k)
                self._sp_jobs.pop(k, None)

                saved = self.ids.setdefault(k, {})

                if kept and sid != kept:
                    saved["sp_was"] = kept                   # queue items holding it take the new one

                self.sp_note(saved, sid, trouble)            # not found: tomorrow; not asked: soon
                if sid and k in self.live:
                    self.live[k]["spotify"] = sid

            self._save()
            if sid and sid != kept:
                self.keep_for_lyrics(t, sid, kept)
                self.found_spotify.emit(k)

            return sid

        with self._lock:
            f = self._sp_jobs[k] = (self._sp_now if now else self._sp).submit(run)

        return f

    def explicit_of(self, t: dict, k: str, now: bool = False) -> CF.Future | None:
        """A catalogue's own id on the item (a library's clean pressing) checked once for its
        explicit one, kept per id in saved["x"]; the audio pick is explicit too."""
        own = t["spotify"]

        if own in ((self.ids.get(k) or {}).get("x") or {}) or wants_clean(t):
            return None

        with self._lock:
            if ("x|" + k) in self.busy:
                return None

            self.busy.add("x|" + k)

        def run() -> str:
            ex = LS.explicit_twin(own)           # where it cannot be asked "x|" stays busy: once a run

            with self._lock:
                self.busy.discard("x|" + k)

                self.ids.setdefault(k, {}).setdefault("x", {})[own] = ex

            self._save()
            if ex:
                self.keep_for_lyrics(t, ex, own)
                self.found_spotify.emit(k)

            return ex or own

        return (self._sp_now if now else self._sp).submit(run)

    @staticmethod
    def keep_for_lyrics(t: dict, sid: str, was: str = "") -> None:
        """A Spotify id found for a song is kept under its name key too, where the lyric fetch for a player
        with no Spotify id looks (LS.spotify_id_known). One the window found itself stays."""
        for title, artist in {(t.get("title", ""), t.get("artist", "")),
                              (t.get("src_title") or "", t.get("src_artist") or "")}:
            if title:
                try:
                    key = song_key(title, artist)

                    if LS.spotify_id_known(key) in (None, "", was):
                        LS.spotify_id_keep(key, sid)
                except Exception:                            # noqa: BLE001
                    pass

    MISS_AGAIN = 1800.0     # s before a song no copy was found for is looked up ahead again

    def want(self, t: dict, now: bool = False, ahead: bool = False) -> None:
        """Resolve a song; `now` for the one asked to play, which goes before any coming up. `ahead`: one of the
        player's next few, given up once it is no longer coming up (set_ahead), and not asked again soon where
        no copy was found."""
        k = self.key(t)

        if self.off is not None and self.off():
            if now:
                self._current = k

                QTimer.singleShot(0, lambda: self.ready.emit(k, {"error": "you're offline"}))

            return

        with self._lock:
            if now:
                self._current = k

                self._drop_passed(k)

            if self.known(t):
                return

            if not now:
                missed = self._missed.get(k)

                if missed is not None and time.monotonic() - missed < self.MISS_AGAIN:
                    return               # searched in full not long ago and nothing found: not again yet

            if now:
                self._ahead_asked.discard(k)     # wanted to play: it no longer gives way

            if k in self.busy:
                f, urgent = self._jobs.get(k) or (None, True)

                if not now or urgent or not f.cancel():
                    return                   # running already, or already first in line

            self.busy.add(k)

            self._jobs[k] = ((self._now if now else self._pool).submit(in_lane, not now, self._run, k, dict(t), now),
                             now)

            if ahead and not now:
                self._ahead_asked.add(k)

    def set_ahead(self, ts: list) -> None:
        """The songs coming up now. Look-aheads for any other song give way: one not started yet is dropped, one
        running stops at its next step and its searches end (_passed)."""
        keys = {self.key(t) for t in ts}

        with self._lock:
            self._ahead = keys

            for k2 in list(self._ahead_asked - keys):
                f, urgent = self._jobs.get(k2) or (None, True)

                if f is not None and not urgent and f.cancel():
                    self._jobs.pop(k2, None)
                    self.busy.discard(k2)
                    self._ahead_asked.discard(k2)

    def _drop_passed(self, k: str) -> None:
        """Songs asked to play now and skipped past before their turn: dropped, so the song
        landed on is not queued behind them (13 quick skips once kept it 45s). Under _lock."""
        for k2, (f, urgent) in list(self._jobs.items()):
            if urgent and k2 != k and f.cancel():
                self._jobs.pop(k2, None)
                self.busy.discard(k2)

    def _passed(self, k: str, urgent: bool) -> bool:
        """An ask to play now whose song has since been skipped past, or a look-ahead whose song is
        no longer coming up (set_ahead): it stops at its next step."""
        if urgent:
            return self._current != k

        return k in self._ahead_asked and k not in self._ahead and k != self._current

    def _run(self, k: str, t: dict, urgent: bool = False) -> None:
        info = None
        t0 = time.monotonic()
        steps: dict = {}

        try:
            info = self._resolve(k, t, urgent, steps)
        except _Passed:
            info = None
        except Exception as e:                               # noqa: BLE001
            info = {"error": str(e)[:200]}

        with self._lock:
            self.busy.discard(k)
            self._jobs.pop(k, None)
            self._ahead_asked.discard(k)
            if info and info.get("missing"):
                self._missed[k] = time.monotonic()
            elif info and info.get("url"):
                self._missed.pop(k, None)

        if self.log is not None:
            try:
                self.log("resolve", key=k[:60], now=urgent, took=round(time.monotonic() - t0, 2),
                         ok=bool(info and info.get("url")), **steps)
            except Exception:                                # noqa: BLE001
                pass

        if info is None:
            return                           # skipped past: nobody is waiting for it

        if info.get("url"):
            info["whole"] = True             # _audio_info checked it past 1 MB (links kept before 2026-12-16 were not)

            with self._writing:              # written outside _lock, which the GUI thread takes
                with self._lock:
                    self.live[k] = info
                    now = time.time()
                    # a plugin's links stay in memory: they may carry its account's token
                    keep = {k2: v for k2, v in list(self.live.items())
                            if v.get("expires", 0) - now > 600 and not v.get("source")}

                keep_text(self.urls, json.dumps(keep))

        self.ready.emit(k, info)

    @staticmethod
    def _apple_meta(t: dict) -> dict:
        # the catalogue's own name: a queue item carries the last card merged in, and a wrong
        # card ("(feat. Ernia)" on the LOOM solo) was asked for again by its own title
        return {"title": t.get("src_title") or t.get("title", ""), "artist": t.get("src_artist") or t.get("artist", ""),
                "album": t.get("src_album") or ("" if t.get("src_title") else t.get("album", "")),
                "length": (t.get("ms") or 0) / 1000.0}

    @staticmethod
    def _apple(t: dict) -> dict:
        """Apple Music's own name, credits and album for every song Mild Lyrics streams:
        Spotify, Deezer and YouTube often credit only the main artist. Its length too,
        where the song came with none."""
        try:
            card = LS.apple_card(Resolver._apple_meta(t))
        except Exception:                                    # noqa: BLE001
            return {}

        if not card.get("sure") or not card.get("title"):
            return {}

        album = card.get("album") or t.get("album", "")

        if re.search(r"\s-\s(single|ep)$", album, re.I):
            album = album[:album.rfind(" - ")]           # "LV Sandals - Single": the single's own name

        out = {"title": recase(card["title"], t.get("title", "")),
               "artist": card.get("artist") or t.get("artist", ""),
               "album": recase(album, t.get("album", "")), "art": card.get("art") or "",
               "ms": t.get("ms") or int((card.get("length") or 0) * 1000),
               "card_ms": int((card.get("length") or 0) * 1000)}
        out["src_title"] = t.get("src_title") or t.get("title", "")      # what lookups ask by first
        out["src_artist"] = t.get("src_artist") or t.get("artist", "")
        out["src_album"] = t.get("src_album") or t.get("album", "")
        own = Resolver._own_album(t, card) if card.get("compilation") else {}

        if own:
            out.update(own, set_art=card.get("art") or "",
                       sets=list(dict.fromkeys([card.get("album") or "", *(card.get("sets") or [])])))

        if own is not None:
            out["cv"] = Resolver.CARD_V          # not left on a various-artists set: see _named

        out["gv"] = 2              # asked under the guest rules, by the catalogue's name: see _stray_guest
        out["fv"] = 1              # picked with the home album a "(From ...)" title names: see _named
        names = card.get("artists") or []

        if names:
            bare = lambda n: re.sub(r"^the ", "", norm(n))        # Deezer's "The Black Eyed Peas"
            had = {bare(a.get("name", "")): a.get("uri", "") for a in t.get("artists") or [] if isinstance(a, dict)}
            out["artist"] = ", ".join(names)
            out["artists"] = [{"name": n, "uri": had.get(bare(n), "")} for n in names]

        return out

    @staticmethod
    def _own_album(t: dict, card: dict) -> dict | None:
        """{"album", "art"} for a song Apple names on a various-artists set (High Voltage, on "Sextape: Hot
        Rock Songs"): the album it came from, with the cover it came with, else Apple's of the artist's
        own, else Deezer's for the recording. An album that is such a set itself does not count. {} where
        sets are all there is; None when Deezer did not answer."""
        same = lambda a, b: LS._album_of(a) == LS._album_of(b)       # noqa: E731
        own = t.get("src_album") or ("" if t.get("src_title") else t.get("album", ""))
        art = t.get("art") or ""
        mine = card.get("own") or {}

        if mine:
            mine = {"album": re.sub(r"\s-\s(single|ep)$", "", mine["album"], flags=re.I), "art": mine["art"]}

        if any(same(own, x) for x in card.get("sets") or []):
            own = ""                         # where it came from, but not its album
        elif own and same(own, card["album"]):
            return {}                        # that set is where it came from

        if own and art.startswith("http") and not youtube_art(art) and not t.get("art_single") and art != card.get("art"):
            return {"album": own, "art": art}

        if mine and (not own or same(own, mine["album"])):
            return {"album": own or mine["album"], "art": mine["art"]}

        try:
            dz = (deezer_row({"title": card["title"], "artist": (card.get("artists") or [card.get("artist") or ""])[0],
                              "ms": (card.get("length") or 0) * 1000 or t.get("ms")}).get("album") or {})

            if own and same(dz.get("title", ""), own):
                return {"album": own, "art": _dz_cover(dz)}

            # not a remix's release that has the song along (I Will Survive, on its Phil Kelsey Remix)
            if dz.get("id") and versions(dz.get("title", "")) <= versions(card["title"]) \
                    and _get(f"{DZ}/album/{dz['id']}").get("record_type") != "compile":
                return {"album": re.sub(r"\s-\s(single|ep)$", "", dz.get("title", ""), flags=re.I), "art": _dz_cover(dz)}
        except Exception:                                    # noqa: BLE001
            return mine or None

        return mine or ({"album": own, "art": ""} if own else {})

    @staticmethod
    def _keep_single(meta: dict, was: dict) -> dict:
        """`meta`, asked again, with the single's cover already found for the same song."""
        if meta and "single_v" in was and "single_v" not in meta \
                and (meta.get("title"), meta.get("artist")) == (was.get("title"), was.get("artist")):
            return dict(meta, single=was.get("single", ""), single_v=was["single_v"])

        return meta

    def mend_card(self, t: dict, k: str = "") -> dict:
        """The song's kept card, asked again where it may be a various-artists set's (_named) and
        no resolve will run to do it: a song kept on disk, a download. `k`: its key, where `t` is a card."""
        k = k or self.key(t)
        was = (self.ids.get(k) or {}).get("meta") or {}

        if self._named(was) or not self._named(dict(was, cv=self.CARD_V)) or (self.off is not None and self.off()):
            return was

        fresh = self._apple(dict(t, **{x: was.get(x, "") for x in ("src_title", "src_artist", "src_album")}))

        if not fresh:
            return was

        with self._lock:
            mine = self.ids.setdefault(k, {})
            fresh = mine["meta"] = self._keep_single(fresh, mine.get("meta") or {})
            mine["meta_v"] = self.META_V

        self._save()

        self._moved(fresh)
        return fresh

    MEND_REST = 600.0       # s Apple is left alone after a card it did not answer for

    def mend_next(self) -> None:
        """One kept card that may be a various-artists set's asked again, the newest first, so a song need
        not be played for its rows to be put right. Called now and then while the program runs."""
        if (self.off is not None and self.off()) or time.monotonic() < self._mend_rest:
            return

        def run() -> None:
            if self._mends is None:          # a loose look: _named, asked of all of them, holds the window up
                maybe = lambda m: m and m.get("cv", 0) < self.CARD_V and (                              # noqa: E731
                    m.get("set_art") or m.get("album") != m.get("src_album"))
                self._mends = [k for k, v in list(self.ids.items()) if isinstance(v, dict) and maybe(v.get("meta"))]

            while self._mends:
                k = self._mends.pop()
                m = dict((self.ids.get(k) or {}).get("meta") or {})

                if not m or self._named(m) or not self._named(dict(m, cv=self.CARD_V)):
                    continue

                now = self.mend_card({"title": m.get("src_title", ""), "artist": m.get("src_artist", ""),
                                      "ms": m.get("ms") or m.get("card_ms") or 0}, k)

                if not self._named(now):
                    self._mends.insert(0, k)

                    self._mend_rest = time.monotonic() + self.MEND_REST

                return

        self._sp.submit(run)

    def _moved(self, *cards) -> None:
        """Cards just taken off the sets they name: known to off_set, all of them, then said."""
        sets = {x for m in cards for x in m.get("sets") or []}

        if self._refused is not None:
            for m in cards:
                self._refuse(self._refused, m)

        if sets:
            self.mended.emit(list(sets))

    @staticmethod
    def _refuse(lists: tuple[set, dict], m: dict | None) -> None:
        """One card into off_set's lists, where it was taken off a set."""
        if not m or not m.get("sets") or m.get("album") in m["sets"]:
            return

        names, art = {x.casefold() for x in m["sets"]} - {""}, m.get("set_art") or ""

        lists[1][LS._norm(m["title"]), LS._norm(m["artist"])] = names, art, m

        lists[0].update((names | {art}) - {""})

    def _sets(self) -> tuple[set, dict]:
        """(the names and covers of every set refused, {(title, artist): (its sets' names, its set's cover, card)})."""
        if self._refused is None:
            lists: tuple[set, dict] = (set(), {})

            for v in list(self.ids.values()):
                self._refuse(lists, v.get("meta") if isinstance(v, dict) else None)

            self._refused = lists

        return self._refused

    def off_set(self, row: dict) -> dict:
        """{"album", "art"} for a row still wearing a various-artists set its song was once named on (a
        queue row, a play, a like, a kept file's card); {} for any other, and for a file, which keeps the
        album its tags name. Cheap: asked of every row."""
        seen, cards = self._sets()
        album, art = (row.get("album") or "").casefold(), row.get("art") or ""

        if album not in seen and art not in seen or row.get("path"):
            return {}

        names, set_art, m = cards.get((LS._norm(row.get("title") or row.get("name") or ""),
                                       LS._norm(row.get("artist") or row.get("sub") or ""))) or (set(), "", {})

        if album not in names and not (art and art == set_art) or m["album"].casefold() in seen:
            return {}

        # its cover is one of those sets', or this album's in another size: all but the single's go
        own = m.get("art") if not row.get("art_single") and (not art or art != m.get("single")) else ""

        return {x: v for x, v in (("album", m["album"]), ("art", own)) if v and v != row.get(x)}

    def refuse(self, row: dict, own: dict) -> None:
        """The song's kept cards taken off the set `row` shows, onto its own release `own` ({"name", "art"}):
        its releases say the set is not its artist's (home_pages.Song.off_set). A card already on the
        song's album stays there, and learns the set's name for the rows still on it; one that may be on
        another set is left to mend_next."""
        album, who = row.get("album") or "", (LS._norm(row.get("name") or row.get("title") or ""),
                                              LS._norm(row.get("sub") or row.get("artist") or ""))
        moved = []

        with self._lock:
            for v in self.ids.values():
                m = v.get("meta") if isinstance(v, dict) else None

                if not m or (LS._norm(m.get("title") or ""), LS._norm(m.get("artist") or "")) != who:
                    continue

                m = dict(m, sets=[album, *(x for x in m.get("sets") or [] if x != album)])

                if (m.get("album") or "").casefold() == album.casefold():
                    was = m.get("art") or ""

                    m.update(album=own["name"], art=own.get("art") or was, set_art=was if own.get("art") else "",
                             cv=self.CARD_V)
                elif m.get("cv", 0) < self.CARD_V and not m.get("set_art") \
                        and LS._album_of(m.get("album") or "") != LS._album_of(m.get("src_album") or ""):
                    continue

                v["meta"] = m

                moved.append(m)

        if moved:
            self._save()
            self._moved(*moved)

    @staticmethod
    def _named(meta: dict) -> bool:
        """Whether a kept Apple name is still the song asked for (2026-10-24: "Lost" was kept as LOST IN THE ECHO)."""
        if not meta.get("src_title"):
            return True

        # kept before a "(From "Black Panther: The Album")" title's album was looked for: a 2025
        # compilation's name and cover were kept for All The Stars (2026-12-17); asked once more
        home = LS.from_album(meta["src_title"])

        if home and not meta.get("fv") and LS._album_of(meta.get("album", "")) != home:
            return False

        # kept before a various-artists set gave way to the song's own album; asked once more
        if meta.get("cv", 0) < Resolver.CARD_V and (
                meta.get("set_art") or LS._album_of(meta.get("album", "")) != LS._album_of(meta.get("src_album") or "")):
            return False

        # and still names the guest asked for: "Levitating (feat. DaBaby)" was kept as the solo's card
        return LS._same_song(meta.get("title", ""), meta["src_title"]) \
            and not (LS._featured(meta["src_title"]) and not LS._guests(meta.get("title", ""), meta.get("artist", "")))

    META_V = 2                              # Apple's name kept in streams.json: bump to ask again
    CARD_V = 2                              # ...those on another album than they came from: see _named

    @staticmethod
    def _stray_guest(meta: dict) -> bool:
        """Whether a card kept from before the guest rules credits a guest the song asked lacks:
        its upload and Spotify id are that cut's too (the solo Take Me to the Beach played Ernia's)."""
        return bool(meta.get("src_title")) and meta.get("gv", 0) < 2 and LS._guest_halves(
            meta.get("title", ""), meta.get("artist", ""), meta["src_title"], meta.get("src_artist", ""))[0]

    def _card_of(self, k: str, t: dict, by_name: bool) -> dict:
        """Apple's card for the song: the kept one where it still holds, else asked again; {} for none."""
        kept = self.ids.get(k) or {}

        if self._stray_guest(kept.get("meta") or {}):
            fresh = self._apple(t)           # asked once more: most such cards are Apple naming a real guest

            with self._lock:
                was = kept["meta"]

                if fresh and not kept.get("hand") and LS._guests(fresh.get("title", ""), fresh.get("artist", "")) \
                        != LS._guests(was.get("title", ""), was.get("artist", "")):
                    self.ids.pop(k, None)    # picked for another cut: upload and ids resolved again

                    kept = {}
                elif fresh:
                    kept = self.ids[k] = dict(kept, meta=fresh, meta_v=self.META_V)

        meta = kept["meta"] if kept.get("meta_v") == self.META_V and self._named(kept["meta"]) \
            and not (by_name and "card_ms" not in kept["meta"]) else self._apple(t)

        if not meta and kept.get("meta_v") == self.META_V and (LS.from_album(kept["meta"].get("src_title", ""))
                                                               or self._named(dict(kept["meta"], cv=self.CARD_V))):
            meta = kept["meta"]              # asked again for its home album (_named): Apple unreachable

        return self._keep_single(meta, kept.get("meta") or {})

    def _ask_single(self, t: dict, meta: dict) -> tuple[dict, CF.Future | None]:
        """(the card, the look for the single's cover), asked once per song beside the upload search
        (MusicBrainz is 1/s); None where the card has it or there is no card."""
        if not meta or meta.get("single_v") == SINGLE_V:
            if meta.get("single"):
                self._warm(meta["single"])   # kept from before: on disk already, or fetched now

            return meta, None

        f = self._sp.submit(single_art, meta.get("title") or t.get("title", ""),
                            meta.get("artist") or t.get("artist", ""))

        # picked under older rules (Believer's v3 answer was the feat. Lil Wayne cover): not shown meanwhile
        return {x: v for x, v in meta.items() if x not in ("single", "single_v")}, f

    def _take_single(self, k: str, meta: dict, f: CF.Future, urgent: bool) -> dict:
        """The card with the single's cover, if the look for it is done; else it is kept when it comes."""
        try:                                 # a song played now does not wait: it shows on the next play
            got = f.result(timeout=0 if urgent else self.SP_GRACE)
        except Exception:                                    # noqa: BLE001
            got = None

        if got is None:
            f.add_done_callback(lambda f, k=k: self._single_late(k, f))

            return meta

        self._warm(got)
        return dict(meta, single=got, single_v=SINGLE_V)

    def _picked_before(self, t: dict, saved: dict, lens: tuple, urgent: bool) -> tuple[list, str]:
        """([the upload to play with no search] or [], a stand-in kept for a release that would not play)."""
        vid = saved.get("yt")

        if not vid:
            return [], ""

        if not t.get("yt"):
            if saved.get("spare"):
                return [], vid               # the release goes first again

            if saved.get("v", 0) < PICK_V or saved.get("hand"):
                return [], ""                # picked before the release search existed, or by hand: pick again

            if lens[1] or self._other_pressing(t, saved):
                return [], ""                # its length and Apple's disagree, or it was picked by name: the release decides

        # A same-named twin with another guest (YouTube Music credits JID on both Enemy cuts): a row's
        # upload moves only toward a guest it names; a kept pick is checked once, ahead of its turn.
        tw = saved.get("twin") or {}

        if t.get("video"):
            return [vid], ""                 # a pasted link plays as pasted

        if tw.get("of") == vid and tw.get("v") == TWIN_V:
            return [tw.get("to") or vid], ""

        if t.get("yt") or not urgent:
            to = twin_cut(t.get("title", ""), t.get("artist", ""), lens[0], vid, toward_only=bool(t.get("yt")))
            saved["twin"] = {"of": vid, "to": to, "v": TWIN_V}

            return [to], ""

        return [vid], ""

    def _uploads(self, k: str, t: dict, tried: list, spare: str, lens: tuple, urgent: bool, step):
        """(upload, whether it only stands in for the release) to try, best first: the one picked
        before, what a search finds, then any other copy. Searched only as far as asked for."""
        for vid in tried:
            yield vid, False

        gone = lambda: self._passed(k, urgent)     # skipped past: its searches end (local_align.find)
        title, artist = t.get("title", ""), t.get("artist", "")
        found = _candidates(title, artist, lens[0], t.get("album", ""), bool(t.get("clean")), also=lens[1],
                            isrc=str(t.get("isrc") or "") if t.get("pressing") else "", stop=gone, urgent=urgent)

        step("search")

        seen = {_vid(c) for c in tried}

        for c in [_vid(c) for c in found if _vid(c) not in seen][:5]:
            seen.add(c)
            yield c, False

        # The release would not play (an old yt-dlp failed YouTube's player check: Just Like
        # Fire, 2026-11-28): any other copy, kept as a spare
        if spare and spare not in seen:
            seen.add(spare)
            yield spare, True

        for c in [_vid(c) for c in _candidates(title, artist, lens[0], also=lens[1], wide=True, stop=gone, urgent=urgent)
                  if _vid(c) not in seen][:5]:
            yield c, True

    def _open_upload(self, t: dict, saved: dict, uploads, lens: tuple, step) -> tuple:
        """(link, length, expiry, whether YouTube wants a bot check) of the first of `uploads` that opens
        and is as long as the song, noted in `saved` as the pick; no link when none is."""
        want, also = lens

        for n, (vid, stands_in) in enumerate(uploads):
            if n:
                step(f"try{n}")

            try:
                url, length, exp = _audio(vid)
            except YouTubeBlocked:
                return None, 0.0, 0.0, True  # the rest would only be asked the same, and keep the flag up
            except Exception:                                # noqa: BLE001
                continue

            if want and abs(length - want) > DURATION_SLACK and vid != t.get("yt") \
                    and not (also and abs(length - also) <= DURATION_SLACK):
                continue

            saved.update(yt=vid, v=PICK_V, hand=vid == t.get("yt"), spare=stands_in)

            if (saved.get("twin") or {}).get("to") != vid:
                saved["twin"] = {"of": vid, "to": vid, "v": TWIN_V}   # found by search: twin_cut ran there

            return url, length, exp, False

        return None, 0.0, 0.0, False

    def _keep_pick(self, k: str, t: dict, saved: dict, meta: dict, url: str | None, plug: dict | None) -> tuple[str, dict]:
        """The upload picked and its card kept for the next play; (the song's Spotify id, the card)."""
        with self._lock:
            mine = self.ids.setdefault(k, {})

            if saved.get("yt"):
                mine["yt"], mine["v"] = saved["yt"], saved.get("v", 0)
                mine["hand"] = bool(saved.get("hand"))
                mine["spare"] = bool(saved.get("spare"))

                if saved.get("twin"):
                    mine["twin"] = saved["twin"]

                if url and not plug and t.get("isrc") and t.get("pressing"):
                    mine["isrc"] = str(t["isrc"])      # picked with it in hand: not picked again for it

            if url and meta:                 # {} may be Apple unreachable: asked again next time
                late = mine.get("meta") or {}

                if late.get("single_v") == SINGLE_V and meta.get("single_v") != SINGLE_V:
                    meta = dict(meta, single=late.get("single", ""), single_v=SINGLE_V)   # _single_late came first

                off = meta.get("sets") and meta["sets"] != late.get("sets")      # taken off a set by this very ask
                mine["meta"], mine["meta_v"] = meta, self.META_V
            else:
                off = False

            spot = self.spotify_of(t)        # (key keeps the catalogue's name: the same k)

        self._save()

        if off:
            self._moved(meta)

        return spot, meta

    def _resolve(self, k: str, t: dict, urgent: bool = False, steps: dict | None = None) -> dict:
        """The song's link, or why there is none. `steps` gets when each step ended, in s from the start."""
        steps = {} if steps is None else steps
        t0 = time.monotonic()

        def step(name: str, check: bool = True) -> None:
            steps[name] = round(time.monotonic() - t0, 2)

            if check and self._passed(k, urgent):
                steps["passed"] = True

                raise _Passed

        # Known by name only, or by a play-log row: its length is whatever upload played last time,
        # and searching by it drifts (High Hopes 190.9s -> 210.7 -> 243: a slowed copy, 2026-10-31).
        by_name = bool(t.get("heard")) or not (t.get("spotify") or t.get("isrc") or t.get("yt") or t.get("uri"))
        meta = self._card_of(k, t, by_name)

        step("apple")

        meta, single_f = self._ask_single(t, meta)

        if meta.get("title"):
            meta = dict(meta, title=drop_credited_feat(meta["title"], meta.get("artist") or t.get("artist", "")))

        if meta:
            t = dict(t, src_ms=t.get("src_ms", t.get("ms") or 0),
                     **{x: v for x, v in meta.items()
                        if v and (x != "art" or not t.get("art") or youtube_art(t.get("art", "")))})

        want_len = ((meta.get("card_ms") if by_name else 0) or t.get("ms") or 0) / 1000.0
        # Apple's length too, where it differs: a length heard from an earlier upload reaches the
        # queue by more ways than `heard` marks (ZEZE at 219.9s found nothing, 2026-11-01)
        alt_len = (meta.get("card_ms") or 0) / 1000.0
        alt_len = alt_len if want_len and alt_len and abs(alt_len - want_len) > DURATION_SLACK else 0.0
        lens = want_len, alt_len
        sp = self.look_spotify(t, k, now=urgent)   # the whole chain can take 20s: it goes on after the song starts
        plug, slow = self._from_plugins(k, t, want_len, urgent)

        if slow:
            steps["plugins_slow"] = ",".join(slow)     # no answer in time: asked again next time

        if plug is not None or slow:
            step("plugins")

        saved = dict(self.ids.get(k) or {})
        blocked = False

        if t.get("yt"):
            saved["yt"] = t["yt"]            # a YouTube result: that upload, as picked

        if plug:
            url, length, exp = plug["url"], plug["len"], plug["expires"]
        else:
            tried, spare = self._picked_before(t, saved, lens, urgent)

            if tried and t.get("yt"):
                t = dict(t, yt=tried[0])

            url, length, exp, blocked = self._open_upload(
                t, saved, self._uploads(k, t, tried, spare, lens, urgent, step), lens, step)

        step("audio", check=False)           # a link already found is kept, skipped past or not
        if sp is not None and url and not self._passed(k, urgent):
            try:
                sp.result(timeout=self.SP_GRACE)             # a quick find starts the song with its id
            except Exception:                                # noqa: BLE001
                pass

            steps["spotify"] = round(time.monotonic() - t0, 2)

        if single_f is not None:
            meta = self._take_single(k, meta, single_f, urgent)

        spot, meta = self._keep_pick(k, t, saved, meta, url, plug)

        if blocked:
            mins = max(1, round(yt_blocked() / 60))

            return {"error": f"YouTube is asking to confirm this is not a bot; trying again in {mins} min",
                    "blocked": True, "spotify": spot, "meta": meta}

        if not url:
            return {"error": "no copy of this song with the right length was found", "spotify": spot,
                    "meta": meta, "missing": True}

        info = {"url": url, "expires": exp, "len": length, "yt": "" if plug else saved.get("yt", ""),
                "spotify": spot, "meta": meta}

        return dict(info, source=plug["source"]) if plug else info

    def _from_plugins(self, k: str, t: dict, want_len: float, urgent: bool) -> tuple[dict | None, tuple]:
        """(a running plugin's audio for the song, or None; the sources that timed out). A song every plugin had
        no audio for is not asked about again this run, until the plugins that are on change; one a plugin
        timed out on is asked again next time."""
        if not self._plugins_may(k, t):
            return None, ()

        PL = sys.modules.get("plugins")
        asked = self.plugin_sources()
        track = {"title": t.get("title", ""), "artist": t.get("artist", ""), "album": t.get("album", ""),
                 "length": want_len, "isrc": str(t.get("isrc") or ""), "spotify": t.get("spotify", ""),
                 "uri": t.get("uri", ""), "now": urgent}

        try:
            got, slow = PL.find_audio(track, self.PLUGIN_WAIT[0 if urgent else 1], lambda: self._passed(k, urgent))
        except Exception:                                    # noqa: BLE001
            got, slow = None, ()

        if self._passed(k, urgent):
            raise _Passed

        with self._lock:
            if got:
                self._plug_no.pop(k, None)
            else:
                # only the ones that said no: a slow one leaves the set short, so it is asked again
                self._plug_no[k] = tuple(s for s in asked if s not in slow)

        return got, tuple(slow)

    def single_due(self, t: dict) -> None:
        """A kept song's single cover asked again when older rules picked it (no resolve runs for it),
        and its card where that may be a compilation's."""
        k = self.key(t)
        m = (self.ids.get(k) or {}).get("meta") or {}

        if self.off is not None and self.off():
            return

        if m and k not in self._card_asked and not self._named(m):
            self._card_asked.add(k)
            self._sp.submit(self.mend_card, dict(t))

        if not m or m.get("single_v") == SINGLE_V or k in self._single_asked:
            return

        self._single_asked.add(k)

        f = self._sp.submit(single_art, m.get("title") or t.get("title", ""), m.get("artist") or t.get("artist", ""))

        f.add_done_callback(lambda f, k=k: self._single_late(k, f))

    def _single_late(self, k: str, f) -> None:
        """A single's cover that came after the song started: kept for its next play."""
        try:
            got = f.result()
        except Exception:                                    # noqa: BLE001
            return

        if got is None:
            return

        with self._lock:
            m = (self.ids.get(k) or {}).get("meta")

            if m is None or m.get("single_v") == SINGLE_V:
                return

            m["single"], m["single_v"] = got, SINGLE_V

        self._save()
        self._warm(got)

    def _warm(self, url: str) -> None:
        """A single cover downloaded before it is shown: the Cover Art Archive answers in ~2s."""
        if url and self.warm is not None:
            self._sp.submit(self.warm, url)

    SAVE_AFTER = 3.0        # seconds a change waits for others: a song made three, 4 MB written for each
    _unsaved = False

    def _save(self) -> None:
        """The ids written soon, on the chores' thread; close() writes what still waits."""
        if not self._unsaved:
            self._unsaved = True

            CH.soon(self._write, self.SAVE_AFTER)

    def _write(self) -> None:
        with self._writing:                 # one at a time: the last to write has the newest
            if not self._unsaved:
                return

            self._unsaved = False           # before it is made: a change from here on asks again

            keep_text(self.keep, CH.json_text(self.ids))

    def close(self) -> None:
        """At the app's end: what every catalogue look here still has queued is dropped, and what
        was found is written."""
        close_pools()
        self._write()
