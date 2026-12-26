"""Going to a page, and playing a song from it."""

from __future__ import annotations

import random
import time

from PyQt6.QtCore import QTimer

from music import library as LIB
from viewer.home_settings import LIB_NAV, TOP_NAV
from .common import out_now


class Playing:
    """Going to a page, and playing a song from it."""

    # ============================================================ actions
    def go(self, page: str, arg=None, push: bool = True) -> None:
        if push and page in ("home", "search") or page in [k for k, _l, _i in TOP_NAV + LIB_NAV]:
            self.from_lyrics = False

        if push and (page, arg) != (self.page, self.arg):
            self.stack.append((self.page, self.arg, self.v.browse_scroll_target))
            del self.stack[:-40]

        self.page, self.arg = page, arg

        self.unpick()

        self.ctx, self.popover, self.sel, self.pl_edit = None, False, -1, False
        self.v.browse_tab = "search" if page == "search" else "home"
        self.v.browse_scroll = self.v.browse_scroll_target = 0.0

        self.want_page()
        self.v.update()

    def back(self) -> bool:
        if not self.stack:
            if self.from_lyrics:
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

        if k == "local" or (item.get("_track") or {}).get("kept"):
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
                self.say(f"You're offline, and “{item.get('name', 'that')}” isn't on this computer")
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
            there = rows

            if shuffle:
                others = [r for r in rows if r is not item]

                random.shuffle(others)

                there = [item, *others]

            if cn.play_there(item, there):
                return                      # Mild Connect: another device plays, the song changes there

        if self.offline:                    # what is on this computer, as its files
            pairs = [(r, t) for r in rows if (t := self.here_track(r)) is not None]

            if not pairs:
                self.say("You're offline, and that isn't on this computer")
                return

            at = next((n for n, (r, _t) in enumerate(pairs) if r is item), 0)
            rows = [dict(r, _track=t) for r, t in pairs]
            item = rows[at]

        self.release_pin_for("mild")

        # (_auto_there: queued by autoplay on the device that handed the queue over)
        tracks = [dict(self.stream_of(r), _auto=True) if r.get("_auto_there") else self.stream_of(r) for r in rows]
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
        self.say(f"Playing {item.get('name', '')} in Mild Lyrics")
