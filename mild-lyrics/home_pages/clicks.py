"""What a click on a page does."""

from __future__ import annotations

import random

from PyQt6.QtCore import QRectF, QUrl
from PyQt6.QtGui import QDesktopServices

import noconsole
import plugins as PL
from words import saves
from music.offline_songs import KINDS
from .common import TITLES, W_, words_key


class Clicks:
    """What a click on a page does."""

    def backlink(self, p, x, y) -> float:
        S = self.S
        prev = self.stack[-1][0] if self.stack else "home"
        label = TITLES.get(prev, prev.title()) if prev != "home" else "Home"

        if not self.stack and self.from_lyrics:
            label = "Lyrics"

        fm = self.fm(14.5, W_.DemiBold)
        r = QRectF(x, y, fm.horizontalAdvance(label) + S(44), S(32))

        self.rr(p, r, S(8), self.a(0.16 if self.hot("back") else 0.10))
        self.icon(p, "back", QRectF(r.x() + S(10), r.center().y() - S(8), S(16), S(16)))
        self.text(p, QRectF(r.x() + S(30), r.y(), r.width() - S(34), r.height()), label, 14.5, W_.DemiBold,
                  elide=False)
        self.hit("back", None, r)
        return r.bottom() + S(26)

    # =========================================================== clicks
    _single_wait = None     # (album uri, tile, page, arg): a one-song single clicked before its song was read

    @staticmethod
    def maybe_single(a: dict) -> bool:
        """A release from an artist's list that holds, or may hold, one song: one said to hold one,
        or a single whose count is not said (Deezer's list never says)."""
        n = int(a.get("count") or 0)

        return n == 1 or not n and a.get("type") == "single"

    @staticmethod
    def single_song(got) -> dict | None:
        """The song a release read from the catalogue is, when it holds just the one."""
        tracks = (got or {}).get("tracks") or []

        return dict(tracks[0], kind="track") if len(tracks) == 1 else None

    def open_single(self, it: dict) -> None:
        """A single on an artist's page (Singles & EPs, the Latest release card) that holds, or may
        hold, one song (maybe_single): that song's page.
        The song is read with the release (warm asks as the pointer reaches the tile); a click before
        it is read waits for it (single_landed). The release's own page opens when it holds more
        songs (Deezer's list says no count: a single of two finds out here) or cannot be read."""
        uri = it.get("uri") or ""
        src = self.src(uri)
        got = src.get("album:" + uri) if uri else None
        song = self.single_song(got)

        if song:
            self.go("song", song)
            return

        if (not uri or got is not None or src.failed("album:" + uri) or self.offline
                or (uri.startswith("spotify:") and not self.online)):
            self.open_item(it)
            return

        self._single_wait = (uri, it, self.page, self.arg)

        src.album(uri)

    def single_landed(self, key: str, val) -> None:
        """on_got: the release a one-song single's click waits on came: its song's page, if the
        page clicked on is still the one showing."""
        w = self._single_wait

        if not w or key != "album:" + w[0]:
            return

        self._single_wait = None

        if self.page != w[2] or self.arg is not w[3] or self.v.view != "browse":
            return

        song = self.single_song(val if isinstance(val, dict) else None)

        if song:
            self.go("song", song)
        else:
            self.open_item(w[1])

    def click_page(self, kind: str, payload, pos=None) -> None:
        v = self.v

        if kind == "item":
            self.click_item(payload)
        elif kind == "play_item":
            self.click_play(payload)
        elif kind == "shuffle_item":
            if self.play_in() == "mild" or (payload.get("uri") or "").startswith(("deezer:", "genre:", "youtube:")):
                self.play_here(payload, shuffle=True)
            else:
                self.spot.shuffle(True)
                self.play(payload)
        elif kind == "queue_item":
            self.queue(payload)
        elif kind == "past_queue":
            self.queue_back(payload)
        elif kind == "past_forget":
            self.player.forget_past(payload)
        elif kind == "credit":
            self.go("credit", payload)
        elif kind == "rail":
            self.rail_step(*payload)
        elif kind == "more":
            self.open_more(payload, pos)
        elif kind == "lyr_line":
            self.click_line(payload[0])
        elif kind == "src_pick":
            self.compare_source(*payload)
        elif kind == "src_use":
            self.use_source(*payload)
        elif kind == "src_auto":
            self.use_source(payload)
        elif kind == "dismiss":
            self.hide(payload)
        elif kind == "link":
            self.open_item(payload)
        elif kind == "top_songs":
            self.go("artist_top", payload)
        elif kind == "back":
            if not self.back():
                self.go("home", push=False)
        elif kind == "mode":
            v.home_mode = payload

            self.build_recs()
        elif kind == "stab":
            self.search_tab = payload
            self.sel = -1
        elif kind == "stat_per":
            self.stat_per = payload
        elif kind == "recap_span":
            self.recap_span = payload
        elif kind == "recap_save":
            pm, label = self.recap_image()

            if pm is not None:
                v.save_picture(pm, f"Mild Lyrics recap {label}")
        elif kind == "recent_q":
            v.bq_field.set_text(payload)
            self.search_changed()
            self.run_search()
        elif kind == "sort":
            self.sort_click(*payload)
        elif kind.startswith("filter:"):
            self.filters[kind[7:]] = payload

            if kind == "filter:charts":
                self.cat.chart(payload)
        elif kind == "pl_rm":
            self.pl_remove(payload)
        elif kind == "act":
            self.page_act(payload)
        elif kind == "ctxdo":
            act, it = payload
            self.ctx = {"item": it, "x": 0, "y": 0}

            self.ctx_do(act)

    def click_item(self, it: dict) -> None:
        """A song, an album or an artist: played with the list it stands in, or opened."""
        v, k = self.v, it.get("kind")

        if k == "station":
            self.play_station(it)
        elif it.get("_qi") is not None and self.player.active:
            self.player.jump(it["_qi"])
        elif k in ("file", "song"):
            self.play_by_name(it.get("name", ""), it.get("sub", ""))
        elif k == "genius":
            v.gq_matching = it["genius"]

            v.fetcher.request_gmatch(it["genius"])
            self.say("Finding it on Spotify…")
        elif k == "local" and any(r.get("kind") != "local" for r in it.get("_list") or []):
            self.play_here(it, it.get("_list"))
        elif k == "local":
            self.play_local(it, it.get("_list") or [it])
        elif k == "track" and it.get("_at") is not None and self.queue_there():
            v.connect.jump(it["_at"])
        elif k == "track" and it.get("_plugin"):
            got = PL.players().get(it["_plugin"])

            self.say(f"Skip to it in {got['app'] if got else 'that player'}")
        elif k == "track" and it.get("_q"):
            v.fetcher.request_skip(it.get("uri", ""), it.get("uid", ""))
        elif k == "track":
            self.play(it, context=it.get("_list"), ctx_uri=it.get("_ctx", ""))
        elif k == "album" and it.get("_single"):
            self.open_single(it)
        else:
            self.open_item(it)

    def click_play(self, it: dict) -> None:
        """A page's or a card's Play."""
        if it.get("kind") == "local":
            self.play_local(it, [it])
        elif it.get("uri") == "liked":
            self.play_here(it, shuffle=False)
        elif it.get("kind") == "artist" and not it.get("uri"):
            rows = it.get("tracks") or []

            if rows:
                self.play(rows[0], context=rows)
        else:
            self.play(it)

    def open_more(self, item: dict, pos) -> None:
        """The song page's ⋯: its right-click menu, under the button."""
        at = self._more_at
        self.ctx = {"x": at.x() if at is not None else pos.x(),
                    "y": at.bottom() + self.S(6) if at is not None else pos.y(),
                    "item": dict(item, kind=item.get("kind") or "track"), "sub": False,
                    "here": True}       # opened on the song's own page: no "About this song", no Like

        self.v.update()

    def click_line(self, i: int) -> None:
        """A line on a song's page: the song goes to it, played from there when it is not the one on."""
        arg = self.arg or {}
        lines = self._song_shown

        if 0 <= i < len(lines) and lines[i].get("start") is not None:
            at = float(lines[i]["start"])

            if self.is_current(arg):
                self.v.seek_song(at + self.v.track_offset())
            else:
                self.play_from(arg, at)

    def compare_source(self, name: str, label: str, on: bool) -> None:
        """A source on a song's page: its lyrics shown there, or those in use again."""
        skey = words_key(self.arg or {})

        if on or (self.src_show.get(skey) or ("",))[0] == name:
            self.src_show.pop(skey, None)          # back to the lyrics in use
        else:
            self.src_show[skey] = (name, label)

        self.v.update()

    def use_source(self, tid: str, name: str = "", label: str = "") -> None:
        """This source for the song from now on; without one, picked as usual again."""
        import lyric_sources as LS

        v, arg = self.v, self.arg or {}

        for one in self.pick_ids(tid, arg):
            LS.pick_for_song(one, name)

        self._made.pop("sources", None)

        skey = words_key(arg)

        self.src_show.pop(skey, None)
        if tid == (v.clock.tid or ""):
            v.reset_track("Switching lyrics…", keep=True)
        else:
            self.words.pop(skey, None)              # the page's copy, asked again with the pick

        v.toast(f"{label} for this song from now on" if name else "this song's lyrics picked as usual again")
        v.update()

    def page_act(self, what) -> None:
        v = self.v

        if isinstance(what, tuple):
            k, arg = what

            if k == "follow":
                self.follow({k2: arg.get(k2) for k2 in ("uri", "name", "art", "kind", "sub", "year")})
            elif k == "lyrics":
                self.open_words(arg)
            elif k == "copy_all":
                self.copy_lyrics(arg)
            elif k == "copy_names":
                from PyQt6.QtWidgets import QApplication

                QApplication.clipboard().setText(arg)
                self.say(f"Copied “{arg}”")
            elif k == "radio":
                self.song_radio(arg)
            elif k == "editor":
                self.time_in_editor(arg)
            elif k == "mix":
                self.artist_mix(arg)
            elif k == "download":
                self.download(arg)
            elif k == "here_play":
                rows = self._local_rows(self.filters.get("local", KINDS[0]))

                if rows:
                    self.play_stream(random.choice(rows) if arg else rows[0], rows, arg)
            elif k == "blurb":
                self.blurb_open = self.blurb_open ^ {arg}

                v.update()

            return

        if what == "here_shuffle":
            self.play_all_here()
        elif what == "play_folder":
            self.play_folder()
        elif what == "station_search":
            self.station_search()
        elif what == "dl_liked":
            self.download({"kind": "playlist", "uri": "liked", "name": "Liked songs"})
        elif what == "dl_cancel":
            self.downloads.cancel()
        elif what == "dl_retry":
            self.downloads.retry()
        elif what == "dl_forget":
            self.downloads.forget_failed()
        elif what == "dl_open":
            self.downloads.folder().mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(noconsole.real_path(self.downloads.folder())))
        elif what == "go_online":
            self.flip_offline()
        elif what == "station_stop":
            v.radio.stop()
        elif what == "station_toggle":
            v.radio.toggle()
        elif what == "station_keep" and v.radio.station:
            self.say("Station kept" if self.stations.toggle(v.radio.station) else "Station removed")
        elif what == "clear_q":
            v.bq_field.set_text("")
            self.search_changed()
        elif what == "clear_queue":
            if self.player.active:
                self.player.queue = self.player.queue[:self.player.idx + 1]
            else:
                self.spot.queue_clear()

            self.say("Queue cleared")
        elif what == "open_folder":
            QDesktopServices.openUrl(QUrl.fromLocalFile(noconsole.real_path(saves.chosen(v.save_fetched_dir).parent)))
        elif what == "add_folder":
            self.add_folder()
        elif what == "new_pl":
            self.new_playlist()
        elif what == "new_smart":
            self.smart_edit()
        elif what == "smart_edit":
            self.smart_edit((self.arg or {}).get("uri", ""))
        elif what == "smart_delete":
            self.smart_delete((self.arg or {}).get("uri", ""))
        elif what == "pl_edit":
            self.pl_edit = not self.pl_edit
        elif what == "pl_rename":
            pid = (self.arg or {}).get("uri", "").rsplit(":", 1)[-1]
            name, ok = v.ask_text("Rename playlist", "Name")
            name = name.strip() if ok else ""

            if name:
                self.library.rename(pid, name)

                self.arg = self.pl_item(self.library.playlist(pid))
        elif what == "pl_delete":
            self.delete_playlist((self.arg or {}).get("uri", ""))
        elif what == "go_local":
            self.go("local")
        elif what in ("go_follow", "players"):
            self.popover = True
        elif what == "port_help":
            v.show_port_help()
        elif what == "banner_off":
            self._banner_off = True
        elif what == "main_mild":
            was = v.home_main
            v.home_main = "Mild Lyrics"

            v.autosave()

            def undo():
                v.home_main = was

                v.autosave()

            self.say("Main player: Mild Lyrics · Settings ▸ Home changes it", undo)
        elif what == "this_song":
            self.go("song", self.np_item_full())

    def np_item_full(self) -> dict:
        it = self.np_item()
        album = (self.v.albums or {}).get(self.v.clock.tid or "") or {}

        if album.get("uri"):
            it["album_uri"] = album["uri"]

        return it
