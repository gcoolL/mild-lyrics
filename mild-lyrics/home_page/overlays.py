"""Menus, popovers, tips and notes over the page."""

from __future__ import annotations

import os
import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter

from .common import DARK, hit_key, INK, W_

PLAYERS_EVERY = 0.5     # s between looks at the other players while the Follow box is open


class Overlays:
    """Menus, popovers, tips and notes over the page."""

    # ------------------------------------------------------------ overlays
    def follow_label(self) -> str:
        cn = getattr(self.v, "connect", None)

        if cn is not None and cn.reading() is not None:
            return f"Playing on {cn.name_of(cn.active)}"

        if self.player.active:
            return "Pinned to Mild Lyrics" if self.pinned() == "mild" else "Playing here"

        if not self.online and not self.v.clock.tid:
            return "Mild Lyrics player"

        name = getattr(self.v.clock.io, "name", "") or "Spotify"
        app = name.split(":")[-1].strip() or "Spotify"
        app = app[:1].upper() + app[1:]
        ov = self.overlay()

        if ov is not None and ov.pinned and ov.pinned != "mild":
            return f"Pinned to {ov.pin_name or app}"

        return f"Following {app}"

    def overlay(self):
        io = self.v.clock.io

        return io if hasattr(io, "pin") else None

    def players(self) -> list[dict]:
        """Spotify, every other player the bus or media service names, and Mild Lyrics."""
        ov = self.overlay()
        io = getattr(self.v.clock.io, "inner", self.v.clock.io)
        sess = ov._session() if ov is not None else None
        home = getattr(sess, "HOME", "") if sess is not None else ""
        port = hasattr(io, "pin_side") or type(io).__name__ == "CdpTransport"
        cur_app = (getattr(self.v.clock.io, "app", "") or "").lower()
        out = []

        if port or home:
            sp_on = not self.player.active and cur_app in ("", "spotify")
            meta = self.v.clock.meta or {} if sp_on else {}

            out.append({"who": "spotify", "name": "Spotify", "sess": None,
                        "what": " — ".join(x for x in (meta.get("title"), meta.get("artist")) if x) or
                        ("the desktop app" if not sp_on else "nothing"),
                        "playing": sp_on and self.v.clock.status == "Playing", "on": sp_on})

        bus_pin = ov is not None and ov.pinned not in (None, "mild", "spotify") \
            and not str(ov.pinned).startswith("plugin:")   # a plugin's or Connect's device: not a bus player

        if sess is not None and (self.v.any_player or bus_pin):
            try:
                names = sess._sessions()
            except Exception:                               # noqa: BLE001
                names = []

            for who in names[:8]:
                if who == home:
                    continue

                try:
                    got = sess._read_one(False, who)
                except Exception:                           # noqa: BLE001
                    continue

                app = sess._app_of(who) or str(who)
                meta = got.get("meta") or {}
                what = " — ".join(x for x in (meta.get("title"), meta.get("artist")) if x)

                out.append({"who": who, "name": app[:1].upper() + app[1:], "what": what or "nothing",
                            "playing": got.get("status") == "Playing", "sess": sess,
                            "on": app.lower() == cur_app and not self.player.active})

        cur = self.player.current

        out.append({"who": "mild", "name": "Mild Lyrics", "sess": None,
                    "what": (f"{cur.get('title')} — {cur.get('artist')}" if cur else
                             f"Your own files · {len(self.lib.tracks)} songs"),
                    "playing": self.player.playing(), "on": self.player.active})
        return out

    def paint_popover(self, p: QPainter, L: dict) -> None:
        S = self.S
        # Every other player is asked over the bus: twice a second, not at every frame.
        rows = self._pop_rows = self.made("players", (
            self.v.any_player, self.pinned(), self.player.active, self.player.current, self.player.playing(),
            self.v.clock.tid, self.v.clock.status, int(time.monotonic() / PLAYERS_EVERY)), self.players)
        w = min(S(380), L["W"] - S(24))
        h = S(64) + len(rows) * S(56) + S(60)
        r = QRectF(S(10), L["H"] - S(58) - h, w, h)

        self.shadow(p, r)
        self.rr(p, r, S(12), QColor(24, 24, 29, 247), self.a(0.14))
        self.hit("pop_bg", None, r)
        self.text(p, QRectF(r.x() + S(16), r.y() + S(12), w, S(24)), "Follow", 16, W_.Black)

        auto = not self.pinned() and not self.player.active
        a = QRectF(r.right() - S(140), r.y() + S(10), S(126), S(28))

        self.rr(p, a, S(8), INK if auto else self.a(0.08))
        self.text(p, a, "Whoever plays", 13, W_.DemiBold, DARK if auto else self.a(0.8),
                  Qt.AlignmentFlag.AlignHCenter)
        self.hit("pop_auto", None, a)

        y = r.y() + S(48)

        for row in rows:
            rr = QRectF(r.x() + S(6), y, w - S(12), S(52))

            if row["on"] or self.hot("pop_pick", row["who"]):
                self.rr(p, rr, S(8), self.a(0.06 if row["on"] else 0.05))

            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(126, 211, 154) if row["playing"] else self.a(0.35))
            p.drawEllipse(QRectF(rr.x() + S(12), rr.y() + S(14), S(8), S(8)))
            self.text(p, QRectF(rr.x() + S(30), rr.y() + S(6), rr.width() - S(80), S(22)), row["name"],
                      15, W_.Bold)
            self.text(p, QRectF(rr.x() + S(30), rr.y() + S(27), rr.width() - S(80), S(20)),
                      row["what"] + (" · following" if row["on"] else ""), 12.5, W_.Medium, self.a(0.55))
            self.hit("pop_pick", row["who"], rr)
            if row["who"]:
                pin = QRectF(rr.right() - S(40), rr.center().y() - S(15), S(30), S(30))
                on = self.pinned() == str(row["who"])

                self.rr(p, pin, S(15), INK if on else self.a(0.08))
                self.icon(p, "pin", pin.adjusted(S(8), S(8), -S(8), -S(8)), DARK if on else self.a(0.6))
                self.hit("pop_pin", row["who"], pin)

            y += S(56)

        p.fillRect(QRectF(r.x() + S(12), y + S(4), w - S(24), 1), self.a(0.08))

        sw = QRectF(r.right() - S(56), y + S(18), S(42), S(24))

        self.text(p, QRectF(r.x() + S(16), y + S(10), w - S(90), S(22)), "Any media player", 14.5, W_.Bold)
        self.text(p, QRectF(r.x() + S(16), y + S(30), w - S(90), S(20)),
                  "Spotify, browsers and other players" if self.v.any_player else "Off: only Spotify is looked at",
                  12.5, W_.Medium, self.a(0.55))
        self.switch(p, sw, bool(self.v.any_player))
        self.hit("pop_any", None, QRectF(r.x(), y + S(6), w, S(50)))

    def shadow(self, p: QPainter, r: QRectF) -> None:
        for i, al in ((14, 0.10), (8, 0.14), (3, 0.18)):
            self.rr(p, r.adjusted(-self.S(i) / 2, -self.S(i) / 4, self.S(i) / 2, self.S(i)),
                    self.S(14 + i), QColor(0, 0, 0, int(al * 255)))

    def ctx_items(self) -> list[tuple]:
        """(label, icon, action) rows for the open menu; label "" is a rule."""
        it = self.ctx["item"]
        k = it.get("kind")
        out = []

        if k == "songs":
            return self.picks_menu(it)

        other = self.other_player(it)

        if k in ("track", "local"):
            out += [("Play next", "play", "next"), ("Add to queue", "queue", "queue")]
            if self.v.listen.can_suggest():
                out.append(("Suggest to the sharer", "plus", "suggest"))

            if other:
                out.append(other)

            # on the song's own page (its ⋯, or a right-click there): the page already has its heart,
            # the top bar its lyrics, and "About this song" would open the page it is on
            here = bool(self.ctx.get("here")) or (self.page == "song" and isinstance(self.arg, dict)
                                                  and hit_key(("i", it)) == hit_key(("i", self.arg)))

            if self.likeable(it):
                on = self.is_liked(it)

                out += [("", "", "")] + ([] if here else [("Remove from Liked songs" if on else "Like",
                                                          "heartF" if on else "heart", "like")]) + [
                        ("Add to playlist", "plus", "sub")]
                if self.ctx.get("sub"):
                    for pl in self.my_playlists(it):
                        out.append(("    " + pl.get("name", ""), "list", ("pl", pl)))

                    out.append(("    New playlist…", "plus", "newpl"))

            pi = it.get("_pi")

            out += self.dl_row(it)
            if it.get("path") and k == "local":
                out.append(("Edit details…", "settings", "details"))
                out.append(("Leave this folder out…", "folder", "skip_dir"))

            if pi is not None and (self.arg or {}).get("uri", "").startswith("mild:playlist:"):
                out.append(("Remove from this playlist", "x", "pl_rm"))

            out.append(("", "", ""))
            if it.get("artists") and it["artists"][0].get("uri"):
                out.append(("Go to artist", "user", "artist"))

            if it.get("album_uri"):
                out.append(("Go to album", "disc", "album"))

            out += ([] if here else [("About this song", "music", "song"), ("Open lyrics", "mic", "lyrics")]) + [
                    ("Make a queue from this song", "shuffle", "radio"),
                    ("Time in the editor", "pen", "editor")]
            if k == "track":
                out += [("", "", ""), ("Not interested" if it.get("why") else "Never suggest this song",
                                       "x", "hide")]
        elif k == "artist":
            out = [("Play", "play", "play")] + ([other] if other else []) + [
                   ("Mix from this artist", "shuffle", "mix"), ("Go to artist", "user", "open"),
                   ("Unfollow" if self.follows(it) else "Follow", "check" if self.follows(it) else "plus", "follow"),
                   ("", "", ""), ("Don’t suggest this artist", "x", "hide_artist")]
        else:
            out = [("Play", "play", "play")] + ([other] if other else []) + [("Open", "list", "open"),
                                                                            ("Add to queue", "queue", "queue")]

            if self.can_download(it):
                out.append(("Download", "download", "download"))

            if it.get("smart"):
                out += [("", "", ""), ("Edit its rules…", "pen", "smart_edit"),
                        ("Delete this smart playlist", "trash", "smart_delete")]
            elif (it.get("uri") or "").startswith("mild:playlist:"):
                out += [("", "", ""), ("Delete this playlist", "trash", "pl_delete")]

            if k == "album":
                if it.get("artist_uri") or (it.get("artists") or [{}])[0].get("uri") or it.get("sub"):
                    out.append(("Go to artist", "user", "album_artist"))

                out.append(("Remove from your albums" if self.follows(it) else "Save to your albums",
                            "check" if self.follows(it) else "plus", "follow"))

        return out

    def other_player(self, it: dict):
        """The menu row that plays this in the player it would not go to by default."""
        uri = it.get("uri") or ""

        if it.get("kind") == "local" or not uri:
            return None

        if self.play_in() == "spotify":
            return ("Play in Mild Lyrics", "music", "here")

        if self.online and uri.startswith("spotify:"):
            return ("Play in Spotify", "play", "spotify")

        return None

    def my_playlists(self, item: dict | None = None) -> list[dict]:
        """Playlists a song can be added to: Mild Lyrics' always, Spotify's own for its songs while it is there."""
        rows = [] if item is None else item["tracks"] if item.get("kind") == "songs" else [item]
        sp = self.online and (item is None or any((r.get("uri") or "").startswith("spotify:track:") for r in rows))

        return [x for x in self.all_playlists() if x["uri"].startswith("mild:playlist:")
                or (sp and (x.get("mine") or x.get("can_add")))]

    def paint_ctx(self, p: QPainter, L: dict) -> None:
        S = self.S
        rows = self.ctx_items()
        it = self.ctx["item"]
        fm = self.fm(14.5, W_.DemiBold)
        hint = {"sub": S(26), "queue": S(70)}       # room for "▸" / "or drag" on the right
        w = min(S(360), max([S(250)] + [S(4 + 34 + 14 + 4) + (S(20) if lbl.startswith("    ") else 0)
                                        + fm.horizontalAdvance(lbl.strip()) + hint.get(a, 0)
                                        for lbl, _i, a in rows if lbl and isinstance(a, str)]))
        h = S(62) + sum(S(9) if not lbl else S(35) for lbl, _i, _a in rows)
        x = max(S(8), min(self.ctx["x"], L["W"] - w - S(8)))
        y = max(S(8), min(self.ctx["y"], L["H"] - h - S(8)))
        r = QRectF(x, y, w, h)

        self.shadow(p, r)
        self.rr(p, r, S(10), QColor(24, 24, 29, 247), self.a(0.14))
        self.hit("ctx_bg", None, r)
        self.text(p, QRectF(x + S(14), y + S(10), w - S(28), S(22)), it.get("name", ""), 15, W_.Bold)

        sub = {"track": "Song", "local": "On this computer", "artist": "Artist", "album": "Album",
               "playlist": "Playlist", "songs": "Selected"}.get(it.get("kind"), "")

        if it.get("sub") and it.get("kind") != "artist":
            sub += " · " + it["sub"]

        self.text(p, QRectF(x + S(14), y + S(30), w - S(28), S(20)), sub, 12.5, W_.Medium, self.a(0.55))

        yy = y + S(56)

        for lbl, ic, act in rows:
            if not lbl:
                p.fillRect(QRectF(x + S(10), yy + S(4), w - S(20), 1), self.a(0.10))
                yy += S(9)
                continue

            rr = QRectF(x + S(4), yy, w - S(8), S(33))

            if self.hot("ctx", act):
                self.rr(p, rr, S(7), self.a(0.09))

            ind = S(20) if lbl.startswith("    ") else 0

            self.icon(p, ic, QRectF(rr.x() + S(10) + ind, rr.center().y() - S(7.5), S(15), S(15)),
                      self.a(0.75 if act == "hide" else 0.92))

            right = hint.get(act, S(14)) if isinstance(act, str) else S(14)

            self.text(p, QRectF(rr.x() + S(34) + ind, rr.y(), rr.width() - S(34) - ind - right, rr.height()),
                      lbl.strip(),
                      14.5, W_.DemiBold, self.a(0.75 if act == "hide" else 0.95))
            if act == "sub":
                self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(10), rr.height()),
                          "▾" if self.ctx.get("sub") else "▸", 13, W_.DemiBold, self.a(0.55),
                          Qt.AlignmentFlag.AlignRight)
            elif act == "queue":
                self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(10), rr.height()), "or drag", 12,
                          W_.Medium, self.a(0.45), Qt.AlignmentFlag.AlignRight)

            self.hit("ctx", act, rr)
            yy += S(35)

    def ctx_do(self, act) -> None:
        it = self.ctx["item"]

        if act == "sub":
            self.ctx["sub"] = not self.ctx.get("sub")

            return

        self.ctx = None

        if isinstance(act, tuple) and act[0] == "pl":
            self.add_to_playlist(act[1], it)
        elif act == "newpl":
            self.new_playlist(it)
        elif act == "pl_rm":
            self.pl_remove(it)
        elif act == "follow":
            self.follow(it)
        elif act == "next":
            self.queue(it, True)
        elif act == "queue":
            self.queue(it)
        elif act == "download":
            self.download(it)
        elif act == "go_local":
            self.go("local")
        elif act == "details":
            self.edit_details(it)
        elif act == "skip_dir":
            self.ask_leave_out(os.path.dirname(it["path"]))
        elif act == "suggest":
            self.v.listen.suggest(it)
        elif act == "like":
            self.like(it)
        elif act == "like_all":
            self.like_all(it)
        elif act == "artist":
            a = it["artists"][0]

            self.go("artist", {"kind": "artist", "uri": a["uri"], "name": a.get("name", "")})
        elif act == "album":
            self.go("album", {"kind": "album", "uri": it["album_uri"], "name": it.get("album", "")})
        elif act == "song":
            self.go("song", dict(it))
        elif act == "lyrics":
            self.open_words(it)
        elif act == "here":
            self.play_here(it, it.get("_list"))
        elif act == "radio":
            self.song_radio(it)
        elif act == "editor":
            self.time_in_editor(it)
        elif act == "mix":
            self.artist_mix(it)
        elif act == "hide_artist":
            self.hide_artist(it)
        elif act == "album_artist":
            a = (it.get("artists") or [{}])[0]
            uri = it.get("artist_uri") or a.get("uri", "")
            name = a.get("name") or it.get("sub", "").split("·")[0].split(",")[0].strip()

            self.go("artist", {"kind": "artist", "uri": uri, "name": name})
        elif act == "spotify":
            if self.player.active:
                self.player.stand_down()

            if it.get("_ctx") and it.get("kind") == "track":
                self.v.fetcher.request_play_in(it["_ctx"], it["uri"])
            else:
                self.v.fetcher.request_play(it["uri"])
        elif act == "hide":
            self.hide(it)
        elif act == "smart_edit":
            self.open_item(it)
            self.smart_edit(it["uri"])
        elif act == "smart_delete":
            self.smart_delete(it["uri"])
        elif act == "pl_delete":
            self.delete_playlist(it["uri"])
        elif act == "play":
            self.play(it)
        elif act == "open":
            self.open_item(it)

    def paint_drag(self, p: QPainter) -> None:
        S = self.S
        pos = self.v.mouse_pos
        name = self.drag["item"].get("name", "")
        fm = self.fm(14, W_.Bold)
        r = QRectF(pos.x() + S(12), pos.y() + S(8), min(S(260), fm.horizontalAdvance(name) + S(54)), S(36))

        self.rr(p, r, S(8), QColor(40, 40, 46, 230), self.a(0.18))
        self.icon(p, "music", QRectF(r.x() + S(10), r.center().y() - S(8), S(16), S(16)), self.accent()[1])
        self.text(p, QRectF(r.x() + S(34), r.y(), r.width() - S(42), r.height()), name, 14, W_.Bold)

    def paint_tip(self, p: QPainter) -> None:
        """A "tip" hit's words in a small box under it while the pointer is on it (Pages.link_line:
        a release year's day). Only where it is drawn this frame: a scroll takes it away."""
        h = self.hover

        if not h or h[0] != "tip" or self.ctx or self.popover or self.mouse_pos is None:
            return

        r = next((r for k, pl, r in reversed(self.hits) if k == "tip" and pl == h[1]), None)

        if r is None or not r.contains(self.mouse_pos):
            return

        S, c = self.S, self.content
        box = QRectF(0, 0, self.fm(13, W_.DemiBold).horizontalAdvance(h[1]) + S(24), S(30))
        top = r.bottom() + S(6) if r.bottom() + S(36) < c.bottom() else r.top() - S(36)

        box.moveTo(max(c.left() + S(8), min(r.center().x() - box.width() / 2, c.right() - box.width() - S(8))), top)
        self.shadow(p, box)
        self.rr(p, box, S(7), QColor(40, 40, 46, 240), self.a(0.14))
        self.text(p, box, h[1], 13, W_.DemiBold, align=Qt.AlignmentFlag.AlignHCenter, elide=False)

    def paint_note(self, p: QPainter, L: dict) -> None:
        """The toast with Undo, or the one-time note about the B key."""
        S = self.S
        now = time.monotonic()

        if self.note and self.note[2] > now:
            text, undo, _ = self.note
            fm = self.fm(15, W_.DemiBold)
            w = min(L["W"] - S(40), fm.horizontalAdvance(text) + S(56) + (S(80) if undo else 0))
            r = QRectF(self.content.center().x() - w / 2, L["H"] - L["bar"] - S(80), w, S(50))

            self.shadow(p, r)
            self.rr(p, r, S(10), QColor(40, 40, 46, 235), self.a(0.14))
            self.hit("note_bg", None, r)
            self.text(p, QRectF(r.x() + S(20), r.y(), r.width() - S(110 if undo else 40), r.height()), text,
                      15, W_.DemiBold)
            if undo:
                self.button(p, r.right() - S(10), r.y() + S(9), "Undo", "undo", style="primary", h=32,
                            px=14, right=True)

            return

        self.note = None

        if self.ob_step is not None or self.v.first_run:
            return

        if not self.v.home_key_told:
            self.paint_told(p, L, 530, f"Home now opens with {self.v.key_name('browse')}",
                            "The Home key still works until you pick one in Keys", "key_ok",
                            ("Keep Home", "key_keep"))

    def paint_told(self, p: QPainter, L: dict, wide: float, title: str, sub: str, ok: str, other: tuple) -> None:
        """A one-time card at the bottom, with "Got it" and one button more (its words, its kind)."""
        S = self.S
        w = min(L["W"] - S(40), S(wide))
        r = QRectF(self.content.center().x() - w / 2, L["H"] - L["bar"] - S(102), w, S(74))

        self.shadow(p, r)
        self.rr(p, r, S(12), QColor(24, 24, 29, 245), self.a(0.16))
        self.hit("note_bg", None, r)

        b = self.button(p, r.right() - S(16), r.y() + S(19), "Got it", ok, style="primary", h=36,
                        px=14.5, right=True)
        b = self.button(p, b.x() - S(8), r.y() + S(19), other[0], other[1], h=36, px=14.5, right=True)
        room = b.x() - r.x() - S(32)

        self.text(p, QRectF(r.x() + S(20), r.y() + S(12), room, S(24)), title, 15.5, W_.Bold)
        self.text(p, QRectF(r.x() + S(20), r.y() + S(38), room, S(22)), sub, 13, W_.Medium, self.a(0.62))
