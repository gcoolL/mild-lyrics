"""Several songs at once on Home: Ctrl and Shift clicks, the menu and the dragging of what they
picked, and where a drag can land. Notes: docs/notes/mild-lyrics/home_page.md, 2026-12-21."""

from __future__ import annotations

import os
import pathlib

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QPen

from music import library as LIB
from home_pages.common import out_now

SAME = ("uri", "name", "sub", "path", "_qi", "_pi", "t")     # which row of a list it is, over repaints and sorts
DRAGGED = ("track", "local", "song", "album", "playlist", "songs")
FROM_AUTO = ("_auto", "_hop", "_src", "guest")               # autoplay's marks on a track
SEEN = 4                     # playlists in view that are enough to drop on
OPEN_TRIES = 40              # looks, half a second apart, for an album or playlist being read
EDGE = 46                    # px of the sidebar's ends that scroll it under a drag


def row_key(r: dict) -> tuple:
    return tuple(str(r.get(k, "")) for k in SAME)


def n_songs(n: int) -> str:
    return f"{n:,} song{'s' if n != 1 else ''}"


class Picks:
    """Mixed into Home."""

    def init_picks(self) -> None:
        self.picked: dict[tuple, dict] = {}     # row_key -> row, the songs picked on this page
        self.pick_from: tuple | None = None     # where a Shift click counts from
        self._tables: list[list] = []           # the song lists painted this frame, whole
        self._shut_menu = False                 # this press closed a menu: a drag, never a click
        self._make_room = False                 # the sidebar shows only what a drag can land on
        self._side_was = None                   # the sidebar's scroll before a drag

    # ------------------------------------------------------------ picking
    def pickable(self, r) -> bool:
        return isinstance(r, dict) and "head" not in r and not r.get("locked") and self.likeable(r)

    def list_of(self, r: dict) -> list | None:
        k = row_key(r)

        return next((rows for rows in self._tables if any(row_key(x) == k for x in rows if "head" not in x)), None)

    def is_picked(self, r: dict) -> bool:
        return bool(self.picked) and row_key(r) in self.picked

    def unpick(self) -> None:
        self.picked, self.pick_from = {}, None

    def pick(self, r: dict, ctrl: bool, shift: bool) -> bool:
        """A Ctrl or Shift click on a song in a list; False when it is not one. Shift: everything from
        the last one clicked, in place of what was picked, or with Ctrl on top of it."""
        rows = self.list_of(r) if self.pickable(r) else None

        if rows is None:
            return False

        rows = [x for x in rows if self.pickable(x)]
        keys, k = [row_key(x) for x in rows], row_key(r)

        if shift:
            a = keys.index(self.pick_from) if self.pick_from in keys else keys.index(k)
            b = keys.index(k)

            if not ctrl:
                self.picked = {}

            self.picked.update({keys[i]: rows[i] for i in range(min(a, b), max(a, b) + 1)})

            self.pick_from = keys[a]
        else:
            if self.picked.pop(k, None) is None:
                self.picked[k] = r

            self.pick_from = k

        return True

    def bundle(self, r: dict) -> dict:
        """The songs picked as one item when `r` is one of several, in their list's order; else `r`."""
        if len(self.picked) < 2 or not self.is_picked(r):
            return r

        order = {row_key(x): i for i, x in enumerate(self.list_of(r) or []) if "head" not in x}
        rows = sorted(self.picked.items(), key=lambda kv: order.get(kv[0], len(order)))

        return {"kind": "songs", "name": n_songs(len(rows)), "tracks": [x for _k, x in rows]}

    # ------------------------------------------------------------ what a drag carries, and where to
    def drag_item(self, pos) -> dict | None:
        """What a drag from a press at `pos` carries. An artist's name on a card carries the card."""
        h = self.pressed

        if h and h[0] == "ctx" and h[1] == "queue" and self.ctx:
            return self.ctx["item"]             # the menu's "or drag"

        if not h or h[0] not in ("item", "link", "heart", "play_item", "side_pl"):
            return None

        for _kind, it, r in reversed(self.hits):
            if r.contains(pos) and isinstance(it, dict) and it.get("kind", "") in DRAGGED and not it.get("locked"):
                return self.bundle(it)

        return None

    def drag_start(self, item: dict) -> None:
        self.drag = {"item": item, "live": True}
        self.ctx = None
        # Playlists already in view stay where they are aimed at; else the library's rows make room for them.
        seen = sum(d["to"] == "playlist" for d, _r in self.drops)
        self._make_room = seen < min(SEEN, 1 + sum(self.takes(x) for x in self.all_playlists()))
        self._side_was = self.side_scroll

        if self._make_room:
            self.side_scroll = 0.0

    def drag_over(self) -> None:
        """The drag ended, or was lost (a dialog, another view): the sidebar goes back."""
        if self.drag is not None:
            self.drag = None

            if self._side_was is not None:
                self.side_scroll, self._side_was = self._side_was, None

            self.v.update()

    def let_go(self) -> None:
        """The button is up and nothing was dropped."""
        self.pressed = self.press_at = None

        self.drag_over()

    def takes(self, pl: dict) -> bool:
        """Whether a playlist in the sidebar can be added to now."""
        return bool(pl.get("can_add") or pl.get("mine")) and (
            pl["uri"].startswith(("mild:playlist:", "liked")) or self.online)

    def drop_at(self, pos) -> dict | None:
        got = next((d for d, r in reversed(self.drops) if r.contains(pos)), None)

        if got is None and (h := self.at(pos)) and h[0] == "t_queue":
            got = {"to": "queue"}               # the player's Up next button

        return got

    def drop_on(self, target: dict, item: dict) -> None:
        if target["to"] == "queue":
            self.queue(item)
        elif target["to"] == "row":
            self.pl_drop(item, target["i"])
        elif target["pl"]["uri"] == "liked":
            self.like_all(item)
        else:
            self.add_to_playlist(target["pl"], item)

    def drag_scroll(self) -> None:
        """The sidebar scrolls while a drag is held near its top or bottom."""
        b, pos = self._side_box, self.v.mouse_pos

        if b is None or pos is None or self._side_max <= 0 or not b.contains(pos):
            return

        e = self.S(EDGE)
        by = max(0.0, e - (b.bottom() - pos.y())) - max(0.0, e - (pos.y() - b.top()))
        self.side_scroll = max(0.0, min(self._side_max, self.side_scroll + by * 0.12))

    # ------------------------------------------------------------ doing something with several
    def with_songs(self, it: dict, then, tries: int = OPEN_TRIES) -> None:
        """`then(songs)` for a song, several, or an album or playlist, read first if it was never opened."""
        if it.get("kind") not in ("album", "playlist", "songs"):
            then([it])
            return

        rows = it.get("tracks") or self.songs_of(it)

        if rows is None:
            if self.offline:
                self.say(f"You're offline: {it.get('name', 'that')} opens once you're back online")
            elif tries:
                if tries == OPEN_TRIES:
                    self.say(f"Getting {it.get('name', 'it')} ready…")

                QTimer.singleShot(500, lambda: self.with_songs(it, then, tries - 1))
            else:
                self.say(f"{it.get('name', 'That')} didn't open, so nothing was added")

            return

        rows = [dict(r, kind=r.get("kind") or "track") for r in out_now(rows)]

        if rows:
            then(rows)
        else:
            self.say(f"Nothing in {it.get('name', 'it')} to add yet")

    def queue_rows(self, rows: list[dict], name: str, next_: bool = False) -> None:
        """Songs onto whichever queue is playing. Offline, those on this computer."""
        end = "next" if next_ else "to the queue"

        if self.offline:
            here = [r for r in rows if not self.away(r)]

            if not here:
                self.say("You're offline, and that isn't on this computer")
                return

            name = name if len(here) == len(rows) else f"{len(here)} of {n_songs(len(rows))}"
            rows = here

        uris = [r.get("uri") or "" for r in rows]
        own = self.player.active or self.play_in() == "mild"

        if not own and len(rows) > 1:           # Spotify's queue takes Spotify's songs: some of them are enough
            left = [u for u in uris if u.startswith("spotify:track:")]
            own = not left

            if left and len(left) < len(rows):
                name, uris = f"{len(left)} of {n_songs(len(rows))}", left

                end += " (Spotify's takes only its own)"
        elif not own:
            own = not uris[0].startswith("spotify:track:")

        if own:
            tracks = [self.stream_of(r) for r in rows]

            if auto := {id(t) for t in tracks if t.get("_auto")}:       # autoplay's songs, now chosen: moved
                q, i = self.player.queue, self.player.idx
                q[:] = q[:i + 1] + [t for t in q[i + 1:] if id(t) not in auto]
                tracks = [{k: v for k, v in t.items() if k not in FROM_AUTO} if id(t) in auto else t for t in tracks]

            self.player.enqueue(tracks, next_)
        else:
            self.spot.queue_add(uris, next_)

        self.say(f"{name} plays next" if next_ and len(rows) == 1 else f"{name} play next" if next_ else
                 f"{name} added {end}")

    def add_rows(self, pl: dict, rows: list[dict]) -> None:
        """Songs into a playlist, saying how many went in."""
        rows = [r for r in rows if self.likeable(r)]
        name = pl.get("name", "the playlist")

        if (pl.get("uri") or "").startswith("mild:playlist:"):
            n = self.library.add(pl["uri"].rsplit(":", 1)[-1], rows)

            self.say(f"Already in {name}" if not n else f"Added to {name}" if len(rows) == 1 else
                     f"Added {n_songs(n)} to {name}" + (f"; {len(rows) - n} already there" if n < len(rows) else ""))
            return

        if not self.takes(pl):
            self.say(f"{name} is on Spotify, which isn't connected" if pl.get("can_add") or pl.get("mine")
                     else f"{name} isn't yours to add to")
            return

        uris = [r["uri"] for r in rows if (r.get("uri") or "").startswith("spotify:track:")]

        if not uris:
            self.say("Spotify playlists only take Spotify songs")
            return

        self.spot.pl_add(pl["uri"], uris)
        self.say(f"Added to {name}" if len(rows) == 1 else f"Added {n_songs(len(uris))} to {name}"
                 + (f"; {len(rows) - len(uris)} not on Spotify" if len(uris) < len(rows) else ""))

    def like_all(self, item: dict) -> None:
        """Likes what is not liked yet; never unlikes."""

        def go(rows: list[dict]) -> None:
            new = list({LIB.song_key(r): r for r in rows if self.likeable(r) and not self.is_liked(r)}.values())

            for r in reversed(new):             # the newest is on top: they end up in their own order
                self.like(r)

            if not new:
                self.say("Already in Liked songs")
            elif len(rows) > 1:
                self.say(f"Added {n_songs(len(new))} to Liked songs",
                         lambda: [self.like(r) for r in new if self.is_liked(r)])

        self.with_songs(item, go)

    def picks_menu(self, it: dict) -> list[tuple]:
        """The right-click menu of several songs."""
        rows = it["tracks"]
        out = [("Play", "play", "play"), ("Play next", "play", "next"), ("Add to queue", "queue", "queue"), ("", "", "")]

        if not all(self.is_liked(r) for r in rows):
            out.append(("Like", "heart", "like_all"))

        out.append(("Add to playlist", "plus", "sub"))
        if self.ctx.get("sub"):
            out += [("    " + pl.get("name", ""), "list", ("pl", pl)) for pl in self.my_playlists(it)]
            out.append(("    New playlist…", "plus", "newpl"))

        if not self.offline and self.missing_of(rows):
            out.append(("Download", "download", "download"))

        if (self.arg or {}).get("uri", "").startswith("mild:playlist:") and all(r.get("_pi") is not None for r in rows):
            out.append(("Remove from this playlist", "x", "pl_rm"))

        return out

    # ------------------------------------------------------------ one folder
    def play_folder(self) -> None:
        """Every song in one folder and those inside it, and nothing after them."""
        from PyQt6.QtWidgets import QFileDialog

        dirs = self.local_dirs()
        d = QFileDialog.getExistingDirectory(self.v, "Play one folder", dirs[0] if dirs else
                                             str(pathlib.Path.home() / "Music"))

        if d:
            self.play_only(d)

    def play_only(self, folder: str) -> None:
        at = os.path.normpath(folder).rstrip(os.sep) + os.sep
        got = sorted((t for t in self.lib.tracks if (t.get("path") or "").startswith(at)),
                     key=lambda t: (os.path.dirname(t["path"]).casefold(), t.get("n") or 0, t["path"].casefold()))
        name = os.path.basename(at.rstrip(os.sep)) or folder

        if not got:
            self.say(f"No songs of yours in {name}. Add folder puts it with your music")
            return

        rows = [self.local_item(t) for t in got]

        self.play_stream(rows[0], rows)

        self.player.only = True                 # autoplay adds nothing to it

        self.say(f"Playing {name}: {n_songs(len(rows))}")

    def press_mods(self, ev) -> tuple[bool, bool]:
        m = ev.modifiers()

        return bool(m & Qt.KeyboardModifier.ControlModifier), bool(m & Qt.KeyboardModifier.ShiftModifier)

    def side_open(self, L: dict) -> dict:
        """The sidebar's layout under a drag: a narrow window's icons open into names to drop on."""
        return dict(L, rail=False, side=self.S(230)) if L["rail"] else L

    def drop_box(self, p, r: QRectF) -> None:
        """A place the drag can land: dashed, and filled under the pointer."""
        S, pos = self.S, self.v.mouse_pos

        if pos is not None and r.adjusted(0, -S(1), 0, S(1)).contains(pos):
            self.rr(p, r, S(9), self.a(0.22))

        p.setBrush(Qt.BrushStyle.NoBrush)       # (the last icon's fill was left on)
        p.setPen(QPen(self.accent()[1], 2, Qt.PenStyle.DashLine))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), S(9), S(9))
