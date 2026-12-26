"""What plugins may ask of the window."""

from __future__ import annotations

import re

import lyric_doc as SL
import lyric_sources as LS
import plugins as PL
from ..artwork import credited
from ..players.session import PLUGIN_WHO
from ..song_names import SONG_KEY
from ..tuning import mono


class PluginHosting:
    """What plugins may ask of the window."""

    def plugin_state(self) -> dict:
        """What is playing, as a plugin's api.every() hears it; the keys are
        a promise to plugins -- see plugins.Api.every before changing one."""
        m = self.clock.meta
        tid = self.clock.tid or ""
        pos = self.clock.position()
        line, after = self.discord_lines(pos - self.track_offset())

        # The player's own words, as it reported them: a plugin passing them
        # on to somebody else's service has to say what that service would
        # have heard from the player. What this window shows -- the guest
        # credit taken out of the title, everyone credited -- rides beside.
        return {"tid": tid, "title": m.get("title", "") if tid else "",
                "artist": m.get("artist", "") if tid else "",
                "shown_title": self.song_title() if tid else "",
                "shown_artist": self.artist() if tid else "",
                "album": m.get("album", ""), "art": m.get("art", ""),
                "spotify": tid if (re.fullmatch(r"[A-Za-z0-9]{22}", tid)
                                   and not SONG_KEY.fullmatch(tid)) else "",
                # Only what Spotify lookup already found: asking would search.
                "spotify_match": (self.fetcher._sid_cache.get(tid) or "") if tid else "",
                "player": self.player, "status": self.clock.status,
                "playing": self.clock.status == "Playing",
                "any_player": bool(self.any_player),
                "pos": float(pos), "length": float(m.get("length") or 0.0),
                "volume": (None if self.clock.volume is None
                           else float(self.clock.volume)),
                "line": line, "next": after,
                "bpm": float(self.beat.tempo or 0.0) if tid else 0.0,
                "beats": len(self.beat.starts) >= 2 if tid else False}

    def own_player_state(self) -> dict:
        """For the editor's link state: whether Mild Lyrics' own player is the one followed, and
        where its song's sound is (a file, or the stream link it plays)."""
        lp = getattr(self, "local_player", None)

        if lp is None or not getattr(self.clock.io, "mine", lambda: False)():
            return {"mine": False}

        cur = lp.current or {}

        return {"mine": True, "audio": cur.get("path") or lp.heard_path() or lp.loaded_url()}

    PLUGIN_URI = re.compile(r"spotify:[A-Za-z0-9:_.-]{1,200}")

    def plugin_lyrics(self) -> dict | None:
        """The playing song's lyrics, as a plugin's api.lyrics() hears them.
        The body is only this song's once on_lyrics has stamped it with this
        tid (_origin): it is not cleared on a track change."""
        tid = self.clock.tid or ""

        if not tid:
            return None

        origin = getattr(self, "_origin", None)

        if not (self.raw and self.body is not None and origin and origin[0] == tid):
            return {"tid": tid, "doc": None,
                    "state": "none" if self.fetcher.done == tid else "pending"}

        doc = SL.payload(self.body)
        makers, uploaders = credited(doc)

        if LS.spicy_made(self.body):
            # Spicy Lyrics' terms: its syncs are shown in this program and not
            # handed to anybody else's code (a plugin can write files and talk
            # to its sites). The credit still says whose they are.
            return {"tid": tid, "state": "kept", "doc": None, "spicy": True,
                    "source": self.source_name(doc),
                    "makers": makers, "uploaders": uploaders,
                    "offset": float(self.track_offset())}

        return {"tid": tid, "state": "ready", "doc": doc,
                "source": self.source_name(doc),
                "makers": makers, "uploaders": uploaders,
                "offset": float(self.track_offset())}

    def plugin_control(self, name: str, value=None) -> None:
        """A plugin's api.control(), on the GUI thread: the same ways in
        as the window's own keys, bar and search, so a plugin's pause is
        this window's pause and says so where the player will not."""
        if name in ("PlayPause", "Next", "Previous"):
            self.player_do(name)
        elif name == "seek":
            self.seek_song(max(0.0, float(value)))
        elif name == "volume":
            self.clock.set_volume(float(value))
        elif name == "open":
            ctx, uri = value if isinstance(value, (tuple, list)) else (None, value)

            if not all(self.PLUGIN_URI.fullmatch(str(u))
                       for u in (ctx, uri) if u is not None):
                return

            if ctx:
                self.fetcher.request_play_in(str(ctx), str(uri))
            else:
                self.fetcher.request_play(str(uri))

    def plugin_queue(self) -> tuple[str, dict] | None:
        """The followed plugin player and its reading (its "queue" None when it does not tell it)."""
        io = self.clock.io
        there = getattr(io, "_remote", None)
        there = there() if callable(there) else None        # Mild Connect's device, in front of everything

        if there is not None:
            got = there.reading()

            return (there.WHO, got) if got is not None else None

        for _ in range(4):          # LocalOverlay.inner -> BackupTransport.primary/backup -> the platform's
            if hasattr(io, "inner"):
                io = io.inner
            elif hasattr(io, "on_backup"):
                io = io.backup if io.on_backup else io.primary
            else:
                break

        who = str(getattr(io, "who", "") or "")

        if not who.startswith(PLUGIN_WHO):
            return None

        got = PL.players().get(who)

        return (who, got) if got is not None else None

    def plugin_queue_step(self) -> None:
        """Show a plugin player's queue (api.player "queue") in place of Spotify's
        while it is followed, empty when it does not tell one; Spotify's comes back when it is not."""
        mine = self.plugin_queue()

        if mine is None:
            if self.queue_of:
                self.queue_of, self.queue_items, self.queue_cur, self.queue_at = "", [], None, 0.0

                self.fetcher.request_queue()
                self.update()

            return

        who, got = mine
        rows = [{"name": q["title"], "sub": q["artist"], "album": q["album"],
                 "ms": q["length"] * 1000.0, "art": q["art"], "url": q["url"],
                 "uri": "", "_plugin": who, "_at": i, **({"src": "autoplay"} if q.get("auto") else {})}
                for i, q in enumerate(got.get("queue") or ())]
        meta = self.clock.meta or {}
        cur = {"name": meta.get("title") or got["title"], "sub": meta.get("artist") or got["artist"],
               "album": got["album"], "art": meta.get("art") or got["art"], "uri": "", "_plugin": who}

        if who == self.queue_of and rows == self.queue_items and cur == self.queue_cur:
            return

        self.queue_of, self.queue_items, self.queue_cur, self.queue_at = who, rows, cur, mono()

        self.fetch_ahead_scan()
        self.update()
