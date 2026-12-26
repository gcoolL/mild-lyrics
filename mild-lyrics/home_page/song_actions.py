"""What a song's menu does: radio, queue, like, hide, playlists, its lyrics in the editor."""

from __future__ import annotations

import pathlib
import re
import threading

import local_player as LP
import noconsole
import stream_source as SS
from music import autoplay as AP
from .common import LS_apple_instead, LS_spicy_made, tid_of, TL, TTML_of, words_key


class SongActions:
    """What a song's menu does: radio, queue, like, hide, playlists, its lyrics in the editor."""

    # ------------------------------------------------------------ lyrics, copied
    def copy_menu(self, line: str, gpos) -> None:
        from PyQt6.QtWidgets import QApplication, QMenu

        menu = QMenu(self.v)
        one = menu.addAction("Copy line")
        every = menu.addAction("Copy all lyrics")
        chosen = menu.exec(gpos)

        if chosen is one:
            QApplication.clipboard().setText(line)
            self.say("Line copied")
        elif chosen is every:
            self.copy_lyrics(self._song_shown)

    def copy_lyrics(self, lines: list) -> None:
        from PyQt6.QtWidgets import QApplication

        text = "\n".join((("  " if ln.get("background") else "") + (ln.get("text") or "").strip())
                          for ln in lines if (ln.get("text") or "").strip())

        QApplication.clipboard().setText(text)
        self.say("Lyrics copied")

    # ------------------------------------------------------------ song radio
    def song_radio(self, item: dict) -> None:
        """Make a queue from this song: it, then songs like it, in place of the queue there was.

        In Spotify, Spotify's own song radio (the mix its "Go to song radio" plays), from
        the song. In Mild Lyrics' player, the song and autoplay's picks seeded by it."""
        if not self.can_play():
            self.say("Listening along: the host picks the songs")
            return

        seed = self.stream_of(item)
        sid = seed.get("spotify") or ""
        here = self.player.active and self.is_playing(item)     # playing in Mild Lyrics: it stays here
        name = item.get("name", "it")
        again = (lambda: self.song_radio(item), f"You're offline: the queue from {name} is made once you're back online",
                 f"No queue from {name}: the song sources are not answering")

        if self.play_in() == "spotify" and self.online and sid and not here:
            got = self.spot.get("radio:spotify:track:" + sid)

            if got is None and self.spot.failed("radio:spotify:track:" + sid):
                self._radio_want = None

                self.when_online(*again)
                return

            if got is None:
                self.spot.radio("spotify:track:" + sid)

                self._radio_want = item

                self.say(f"Making a queue from {item.get('name', 'it')}…")
                return

            self._radio_want = None

            self.release_pin_for("spotify")

            was_here = self.player.active

            if was_here:
                self.player.stand_down()

            if self.is_playing(item) and not was_here:
                # already playing in Spotify: the radio carries on from where it is, not from 0:00
                self.v.fetcher.request_play_in(got["uri"], "spotify:track:" + sid,
                                               int((self.v.song_position() + 0.25) * 1000))
            else:
                self.v.fetcher.request_play_in(got["uri"], "spotify:track:" + sid)

            self.say(f"Playing a queue made from {item.get('name', 'it')}")
            return

        cands, waiting, failed = self.auto_candidates([seed])

        if waiting:                                      # every source in before the queue is made
            self._radio_want = item

            self.say(f"Making a queue from {item.get('name', 'it')}…")
            return

        self._radio_want = None

        if not cands:
            if failed:
                self.when_online(*again)
            else:
                self.say("No songs like this one were found")

            return

        self._net_tries = 0
        banned = self.banned_keys()
        picks = AP.pick(cands, AP.AHEAD, seed.get("artist", ""), {AP.norm(seed.get("title", ""))}, set(),
                        banned, {AP.title_of(x) + "|" + AP.artist_of(x) for x in self.liked_rows}, {},
                        wbw=self.kind_of, prefer_wbw=bool(self.v.home_prefer_wbw),
                        theme=(self._auto_theme or ("",))[0], scripts=AP.alphabets(seed), backed=True)

        self._auto_note("song-radio", seed=f"{AP.title_of(seed)}|{AP.artist_of(seed)}", lists=self._auto_lists,
                        theme=" / ".join(self._auto_theme or ()), junk=self._auto_junk, hood=self._auto_hood,
                        first=[f"{AP.title_of(t)}|{AP.artist_of(t)} @{t.get('_src', '')}"[:80] for t in picks[:12]])

        pl = self.player

        if here:
            # the song is playing here: it plays on, and what follows it is the new queue
            (pl.current or {}).pop("_auto", None)       # chosen now: autoplay follows it
            pl.replace_after([dict(self.stream_of(t), _auto=True, _hop=t.get("_hop", 1)) for t in picks])
            self.auto_smooth()
            self.say(f"Queue made from {item.get('name', 'it')}")
            return

        rows = [dict(item, kind=item.get("kind") or "track")] + [dict(t, kind="track") for t in picks]

        self.play_stream(rows[0], rows)
        for t in pl.queue[1:]:
            t["_auto"] = True

        self.auto_smooth()
        self.say(f"Playing a queue made from {item.get('name', 'it')}")

    def queue_guest(self, item: dict) -> bool:
        """A listener's suggested song onto whichever queue is playing; False when it cannot go there."""
        if self.player.active or self.play_in() == "mild":
            self.player.enqueue([dict(self.stream_of(item), guest=True)])
            return True

        if (item.get("uri") or "").startswith("spotify:track:"):
            self.spot.queue_add([item["uri"]], False)
            return True

        return False                        # Spotify's queue takes Spotify songs only

    def queue(self, item: dict, next_: bool = False) -> None:
        """A song, several, an album or a playlist onto the queue that is playing."""
        if item.get("locked"):
            self.say(f"“{item.get('name', '')}” is not out yet")
            return

        name = item.get("name", "")

        self.with_songs(item, lambda rows: self.queue_rows(rows, name if item.get("kind") == "songs" else f"“{name}”", next_))

    def likeable(self, item: dict) -> bool:
        return item.get("kind") in ("track", "local", "song", None) and bool(item.get("name") or item.get("title"))

    def like(self, item: dict) -> None:
        """Liked in Mild Lyrics, and in Spotify too when it is a Spotify song and Spotify is there."""
        if not self.likeable(item):
            return

        uri = item.get("uri") or ""
        on = not self.is_liked(item)
        was_lib = self.library.is_liked(item)

        self.library.like(item, on)

        sp = uri.startswith("spotify:track:") and self.online and (on or uri in self.liked)
        pend = uri.startswith("spotify:track:") and not self.online and (on or uri in self.liked)
        was_pending = self.library.pending().get(uri)

        if sp:
            (self.liked.add if on else self.liked.discard)(uri)
            if not on:
                self.sp_liked = [r for r in self.sp_liked if r.get("uri") != uri]

            self.spot.like(uri, on)
        elif pend:
            self.library.pend(uri, on)          # told to Spotify when it answers again

        def undo():
            self.library.like(item, was_lib)
            if pend:
                if was_pending is None:
                    self.library.told(uri)
                else:
                    self.library.pend(uri, was_pending)

            if sp:
                (self.liked.discard if on else self.liked.add)(uri)
                if not on:
                    self.sp_liked.insert(0, dict(item, kind="track"))

                self.spot.like(uri, not on)

        self.say("Added to Liked songs" if on else "Removed from Liked songs", undo)

    def hide(self, item: dict) -> None:
        key = (item.get("name", "") + "|" + item.get("sub", "")).lower()
        was = self.v.home_hidden

        self.set_hidden((was + "\n" + key).strip())
        self.say(f"Won’t suggest “{item.get('name', '')}” again", lambda: self.set_hidden(was))

    def set_hidden(self, hidden: str) -> None:
        """What is never suggested, as the setting keeps it; suggestions and mixes are made anew from it."""
        self.v.home_hidden = hidden

        self._recs_at.clear()
        self._mixes.clear()
        self.build_recs()

    def hidden(self) -> set[str]:
        return {x for x in str(self.v.home_hidden or "").split("\n") if x}

    def hide_artist(self, item: dict) -> None:
        """Never suggest this artist: kept with the hidden songs as "*|artist"."""
        name = item.get("name", "")
        was = self.v.home_hidden

        self.set_hidden((was + "\n*|" + AP.norm(name)).strip())
        self.say(f"Won’t suggest {name} again", lambda: self.set_hidden(was))

    def artist_mix(self, item: dict) -> None:
        """A mix from this artist -- your songs by them, two like them after each -- played here."""
        name = item.get("name", "")

        if name:
            self.play({"uri": "mild:mix:artist:" + name, "kind": "playlist", "name": f"{name} Mix"})

    def hidden_artists(self) -> set[str]:
        return {x[2:] for x in self.hidden() if x.startswith("*|")}

    def banned_keys(self) -> set[str]:
        """Hidden and twice-skipped songs as autoplay.pick keys, and hidden artists as "*|artist"."""
        out = set()

        for x in self.hidden() | (self.log.skipped() if self.v.home_drop_skips else set()):
            out.add(x if x.startswith("*|") else
                    AP.norm(x.split("|")[0]) + "|" + AP.norm(x.split("|")[-1].split(",")[0]))

        return out

    def clear_hidden(self) -> None:
        """Forget every song and artist dismissed from suggestions (Settings ▸ Home)."""
        was = self.v.home_hidden
        n = len(self.hidden())

        if not n:
            self.say("Nothing dismissed")
            return

        self.set_hidden("")
        self.say(f"Suggestions start over · {n} dismissed {'one is' if n == 1 else 'ones are'} back",
                 lambda: self.set_hidden(was))

    def add_to_playlist(self, pl: dict, item: dict) -> None:
        self.with_songs(item, lambda rows: self.add_rows(pl, rows))

    def new_playlist(self, with_item: dict | None = None) -> None:
        name, ok = self.v.ask_text("New playlist", "Name")
        name = name.strip() if ok else ""

        if not name:
            return

        pl = self.library.create(name, with_item["tracks"] if with_item and with_item.get("kind") == "songs"
                                 else [with_item] if with_item and self.likeable(with_item) else None)

        self.say(f"Made “{pl['name']}”")
        self.go("playlist", self.pl_item(pl))

    def delete_playlist(self, uri: str) -> None:
        """Deletes one of Mild Lyrics' own playlists, with an Undo."""
        pid = uri.rsplit(":", 1)[-1]
        at = next((i for i, x in enumerate(self.library.playlists()) if x["id"] == pid), 0)
        gone = self.library.delete(pid)

        if gone:
            self.leave_playlist(uri)
            self.say(f"Deleted “{gone['name']}”", lambda: self.library.restore(gone, at))

    def leave_playlist(self, uri: str) -> None:
        """Off a deleted playlist's page, and out of what Back returns to."""
        self.stack = [s for s in self.stack if not (s[0] == "playlist" and (s[1] or {}).get("uri") == uri)]

        if self.page == "playlist" and (self.arg or {}).get("uri") == uri:
            self.go("playlists", push=False)

    def pl_item(self, pl: dict) -> dict:
        """A Mild Lyrics playlist as a tile, sidebar row or page subject."""
        items = pl.get("items") or []
        n = len(items)

        return {"uri": f"mild:playlist:{pl['id']}", "kind": "playlist", "name": pl.get("name", ""),
                "sub": f"{n} song{'s' if n != 1 else ''} · Mild Lyrics", "art": (items[0].get("art", "") if items else ""),
                "mine": True, "can_add": True, "local_pl": pl["id"]}

    def all_playlists(self) -> list[dict]:
        """Mild Lyrics' playlists, then Spotify's (as last seen, while it is away)."""
        own, theirs = self.library.playlists(), self.spot.get("playlists")
        smart = tuple(self._smart_got.get(s["id"]) for s in self.library.d["smart"])

        return self.made("playlists", (self.library.rev, own, len(own), theirs, len(theirs or ()), smart), lambda: [
            *(self.pl_item(p) for p in own), *self.smart_items(),
            *(x for x in theirs or [] if x.get("kind") == "playlist")])

    @staticmethod
    def _own_playlist(uri: str, pl: dict) -> dict:
        items = [dict(x, kind=x.get("kind") or "track", _pi=i) for i, x in enumerate(pl["items"])]

        return {"uri": uri, "name": pl["name"], "mine": True, "owner": "you", "local": True,
                "total": len(items), "art": items[0].get("art", "") if items else "", "tracks": items}

    def pl_data(self, uri: str) -> dict | None:
        """A playlist's page data, wherever the playlist lives."""
        if uri.startswith("mild:mix:"):
            return self.mix_data(uri)

        if uri.startswith("mild:smart:"):
            return self.smart_data(uri)

        if uri.startswith("mild:playlist:"):
            pl = self.library.playlist(uri.rsplit(":", 1)[-1])

            if pl is None:
                return None

            return self.made("own playlist", (uri, self.library.rev, pl["items"], len(pl["items"])),
                             lambda: self._own_playlist(uri, pl))

        return self.src(uri).get("pl:" + uri)

    def follow(self, item: dict) -> None:
        """Follow an artist or save an album, in Mild Lyrics (and Spotify, for its own, when it is there)."""
        on = not self.follows(item)

        self.library.follow(item, on)

        uri = item.get("uri") or ""

        if uri.startswith("spotify:") and self.online:
            self.spot.follow(uri, on)

            got = self.spot.get(("artist:" if item.get("kind") == "artist" else "album:") + uri)

            if got is not None:
                got["saved"] = on

        verb = ("Following" if on else "Stopped following") if item.get("kind") == "artist" else \
            ("Saved" if on else "Removed")

        self.say(f"{verb} {item.get('name', '')}", lambda: (self.library.follow(item, not on),
                                                             self.online and uri.startswith("spotify:")
                                                             and self.spot.follow(uri, not on)))

    def pl_remove(self, item: dict) -> None:
        uri = (self.arg or {}).get("uri", "")

        if item.get("kind") == "songs" and uri.startswith("mild:playlist:"):
            pid = uri.rsplit(":", 1)[-1]
            was = self.library.take(pid, [r["_pi"] for r in item["tracks"]])

            self.unpick()
            self.say(f"Removed {item['name']}", lambda: self.library.put(pid, was))
            return

        if uri.startswith("mild:playlist:"):
            pid = uri.rsplit(":", 1)[-1]
            i = item.get("_pi")
            gone = self.library.remove(pid, i) if i is not None else None

            if gone is not None:
                self.say(f"Removed “{gone.get('name', '')}”", lambda: self.library.insert(pid, i, gone))

            return

        self.spot.pl_remove(uri, [item])
        self.say(f"Removed “{item.get('name', '')}”")

    def pl_drop(self, item: dict, to: int) -> None:
        """A song dragged onto a row of the Mild Lyrics playlist being edited: moved there."""
        uri = (self.arg or {}).get("uri", "")

        if not uri.startswith("mild:playlist:"):
            return

        pid = uri.rsplit(":", 1)[-1]

        if item.get("kind") == "songs":
            self.library.move_all(pid, [r["_pi"] for r in item["tracks"] if r.get("_pi") is not None], to)
            return

        src = item.get("_pi")

        if src is None:
            self.library.add(pid, [item])

            n = len(self.library.playlist(pid)["items"]) - 1

            self.library.move(pid, n, to)
        elif src != to:
            self.library.move(pid, src, to)

    def follows(self, item: dict) -> bool:
        if self.library.follows(item):
            return True

        uri = item.get("uri") or ""
        mine = self.spot.get("artists" if item.get("kind") == "artist" else "albums") or []

        return any(x.get("uri") == uri for x in mine)

    def open_item(self, item: dict) -> None:
        k = item.get("kind")

        if k in ("album", "artist", "playlist"):
            if item.get("uri") == "liked":
                self.go("liked")
            else:
                self.go(k, item)
        elif k == "song":
            self.go("song", item)
        elif k == "web":                    # a sync maker's page (the song page's credit)
            if str(item.get("url") or "").startswith("https://"):
                from PyQt6.QtCore import QUrl
                from PyQt6.QtGui import QDesktopServices

                QDesktopServices.openUrl(QUrl(item["url"]))
        elif k == "genre":                  # an album's genre, or a search's genre card: its page
            self.go("genre", {"kind": "genre", "uri": item.get("uri", ""), "name": item.get("name", "")})
        else:
            self.play(item)

    def open_lyrics(self) -> None:
        self.v.close_browse()

    def open_from_lyrics(self, kind: str, payload=None) -> None:
        """A click on the song, an artist or the album in the lyrics view: its page here,
        with the way back going to the lyrics."""
        v = self.v
        song = self.np_item_full()

        if kind == "song":
            arg = song
        elif kind == "album":
            uri = payload or song.get("album_uri") or \
                ((v.albums or {}).get(v.clock.tid or "") or {}).get("uri", "")
            arg = {"kind": "album", "uri": uri or "", "name": song.get("album", ""),
                   "sub": (song.get("sub") or "").split(",")[0].strip(), "art": song.get("art", ""),
                   "bys": [n.strip() for n in (song.get("sub") or "").split(",")[1:] if n.strip()]}
        elif str(payload or "").startswith("name:"):     # a credit with no uri: the page finds it by name
            arg = {"kind": "artist", "uri": "", "name": payload[5:]}
        else:
            name = next((a.get("name", "") for a in song.get("artists") or [] if a.get("uri") == payload), "")
            arg = {"kind": "artist", "uri": payload or "", "name": name or (song.get("sub") or "").split(",")[0]}

        v.open_browse("home")
        self.stack.clear()
        self.go(kind, arg, push=False)

        self.from_lyrics = True

    def is_playing(self, it: dict) -> bool:
        tid = self.v.clock.tid or ""

        if not tid:
            return False

        uri = it.get("uri") or ""

        if uri.endswith(":" + tid):
            return True

        cur = self.player.current if self.player.active else None

        return bool(cur and cur.get("uri") and cur.get("uri") == uri)

    def open_words(self, it: dict) -> None:
        """Open lyrics: the lyrics view for the song playing, a read-through page for any other."""
        if self.is_playing(it):
            self.open_lyrics()
            return

        self.go("words", dict(it))
        self.fetch_words(it)

    def fetch_words(self, it: dict) -> None:
        """Its lyrics, through the same sources and cache as a playing song's, on a thread."""
        key = words_key(it)

        if key in self.words and self.words[key] is not None:
            return

        self.words[key] = None
        meta = {"title": it.get("name", ""), "artist": it.get("sub", ""), "album": it.get("album", ""),
                "length": (it.get("ms") or 0) / 1000.0, **({"path": it["path"]} if it.get("path") else {})}
        tid = tid_of(it.get("uri", ""))
        v = self.v
        split, threshold = v.lyric_split()

        def work():
            got = {"lines": [], "source": ""}

            try:
                t = tid or (v.fetcher.asks() and SS.spotify_id(meta["title"], meta["artist"], meta["album"],
                                                               it.get("ms") or 0)) \
                    or LP._key(meta["title"], meta["artist"])
                got["tid"] = t
                # Playback's own pick and shaping: the bare walk skipped Spicy, your own
                # files and the unlumping, so lines read differently from the song playing.
                ans = v.fetcher.preview_body(t, meta)

                if ans:
                    doc, name = ans

                    got.update(lines=TL(doc, split, threshold), source=name, doc=doc)
            except Exception as e:                          # noqa: BLE001
                got["error"] = str(e)[:120]

            self.words_ready.emit(key, got)

        threading.Thread(target=work, daemon=True, name="lyrics-preview").start()

    def time_in_editor(self, it: dict) -> None:
        """The TTML Editor on this song: its lyrics as a file (never a Spicy Lyrics sync: Apple's
        instead, or none), and its audio as a file the editor plays itself: the one on this
        computer, the very stream Mild Lyrics is playing (saved beside the lyrics), a kept copy,
        or fetched by the editor. Never the editor following Mild Lyrics' clock."""
        v = self.v
        cur = self.is_current(it)
        key = words_key(it)
        got = self.words.get(key) or {}
        body = v.body if cur else got.get("doc")
        tid = (v.clock.tid or "") if cur else got.get("tid", "") or tid_of(it.get("uri", ""))
        # The playing song by the player's own item, not the row's catalogue names; every artist.
        now = dict(getattr(v.clock, "meta", None) or {}) if cur else {}
        title = str(now.get("title") or it.get("name", "")).strip()
        artist = str(now.get("artist") or it.get("sub") or "").strip()
        meta = {"title": title, "artist": it.get("sub", ""), "album": it.get("album", ""),
                "length": (it.get("ms") or 0) / 1000.0}
        audio = it.get("path", "") if it.get("kind") == "local" else ""
        pc = self.player.current if self.player.active else None

        if cur and not audio and pc and (pc.get("path") or self.player.heard_path()):
            audio = pc.get("path") or self.player.heard_path()

        stream = self.player.loaded_url() if cur and not audio and pc else ""

        if not audio and not stream and tid:
            try:
                from music import local_align as LA

                audio = str(LA._kept(tid) or "")        # a copy kept for this track (Spotify's)
            except Exception:                           # noqa: BLE001
                audio = ""

        self.say(f"Opening “{title}” in the TTML Editor…")

        def work():
            out = {"editor": True, "title": title, "artist": artist, "audio": audio,
                   "spotify": False, "path": "", "note": ""}
            doc = body

            try:
                if doc is not None and LS_spicy_made(doc):
                    doc = LS_apple_instead(tid, meta)
                    out["note"] = ("Apple Music's sync, in place of Spicy Lyrics'" if doc
                                   else "no lyrics: Spicy Lyrics syncs are not handed to the editor")

                if doc:
                    where = v.cache_dir() / "editor"

                    where.mkdir(parents=True, exist_ok=True)

                    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"{artist} - {title}".strip(" -"))[:120]
                    path = where / f"{name or 'lyrics'}.ttml"

                    path.write_text(TTML_of(doc) + "\n", encoding="utf-8")

                    out["path"] = str(path)
            except Exception as e:                          # noqa: BLE001
                out["note"] = f"could not write its lyrics: {str(e)[:80]}"

            if stream:
                try:
                    out["audio"] = SS.save_stream(stream, v.cache_dir() / "editor", f"{artist} - {title}")
                except Exception as e:                      # noqa: BLE001
                    out["note"] = (out["note"] + " · " if out["note"] else "") + \
                        f"the editor finds its own copy (Mild Lyrics' could not be saved: {str(e)[:60]})"

            self.words_ready.emit("editor|" + key, out)

        threading.Thread(target=work, daemon=True, name="to-editor").start()

    def launch_editor(self, out: dict) -> None:
        import subprocess
        import sys

        exe = pathlib.Path(__file__).resolve().parent.parent.parent / "ttml-editor.pyw"
        cmd = [sys.executable, str(exe)]

        if out.get("path"):
            cmd.append(noconsole.real_path(out["path"]))

        cmd += ["--title", out["title"], "--artist", out["artist"]]
        if out.get("audio"):
            cmd += ["--source", "local", "--audio", noconsole.real_path(out["audio"])]
        else:
            cmd += ["--source", "local", "--fetch"]

        try:
            noconsole.popen(cmd, start_new_session=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception as e:                              # noqa: BLE001
            self.say(f"Could not start the TTML Editor: {str(e)[:80]}")
            return

        self.say("TTML Editor opening" + (f" · {out['note']}" if out.get("note") else ""))
