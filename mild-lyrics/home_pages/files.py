"""Casting, backups, folders and playlists brought in."""

from __future__ import annotations

import os
import pathlib
import threading
import time

from PyQt6.QtCore import QTimer

from music import library_io as LIO
from .common import credit_names, NO_DIRS


class Files:
    """Casting, backups, folders and playlists brought in."""

    # ------------------------------------------------------------ casting
    def cast_said(self) -> str:
        c = self.player.cast

        if c is None:
            return "looking…" if self._cast_look is not None else "this computer"

        return c[0].name + ("" if c[0].exact else " · lyrics by the line")

    def cast_pick(self, find=None) -> None:
        """Look for speakers and TVs (off the GUI thread), then ask which one plays."""
        from online import cast as CA

        if self._cast_look is not None:
            return

        if not self.player.active or self.player.current is None:
            self.say("Play a song in Mild Lyrics first: casting is for its own player")
            return

        box: list = []
        self._cast_look = box

        threading.Thread(target=lambda: box.append((find or CA.find)()), name="cast-find", daemon=True).start()
        self.say("Looking for speakers and TVs…")

        def check():
            if not box:
                QTimer.singleShot(200, check)
                return

            self._cast_look = None

            self.cast_choose(box[0])

        QTimer.singleShot(200, check)

    def cast_choose(self, found: list) -> None:
        v, here = self.v, "This computer"

        if not found and self.player.cast is None:
            from online import cast as CA

            self.say("No speaker or TV answered on this network"
                     + ("" if CA.have_chromecast() else " (Chromecasts need the optional pychromecast)"))
            return

        names = [here] + [f"{d.name} ({'Chromecast' if d.kind == 'chromecast' else 'DLNA'})" for d in found]
        pick, ok = v.ask_item("Play on", "Where the song plays", names, 0)

        for d in found:
            if not ok or names[found.index(d) + 1] != pick:
                threading.Thread(target=d.close, daemon=True).start()

        if not ok:
            return

        if pick == here:
            self.player.cast_stop()
            self.say("Playing on this computer")
            return

        dev = found[names.index(pick) - 1]

        if self.player.cast_to(dev):
            self.say(f"Playing on {dev.name}" + ("" if dev.exact else
                     " · it reports whole seconds, so the lyrics follow by the line"))

    def import_playlists(self, path: str = "") -> None:
        """Playlists from an M3U or CSV file, each saved as a playlist of Mild Lyrics' own."""
        if not path:
            from PyQt6.QtWidgets import QFileDialog

            path, _f = QFileDialog.getOpenFileName(self.v, "A playlist file", str(pathlib.Path.home()),
                                                   "Playlists (*.m3u *.m3u8 *.csv);;All files (*)")

        if not path:
            return

        got = LIO.read_playlists(path)

        if not got:
            self.say("No songs found in that file: it takes M3U, or a CSV with title and artist columns")
            return

        made = [self.library.create(name, rows) for name, rows in got]
        n = sum(len(pl["items"]) for pl in made)
        files = sum(1 for pl in made for it in pl["items"] if it.get("path"))
        what = made[0]["name"] if len(made) == 1 else f"{len(made)} playlists"

        def undo():
            for pl in made:
                self.library.delete(pl["id"])

        self.say(f"Imported {what} · {n} song{'s' if n != 1 else ''}"
                 + (f", {files} of them files here" if files else ""), undo)
        if len(made) == 1:
            self.go("playlist", self.pl_item(made[0]))

    def backup_to(self, path: str = "") -> None:
        """One zip of the library, the listening history and the settings, where you say."""
        v = self.v

        if not path:
            from PyQt6.QtWidgets import QFileDialog

            name = time.strftime("Mild Lyrics backup %Y-%m-%d.zip")
            path, _f = QFileDialog.getSaveFileName(v, "Save a backup", str(pathlib.Path.home() / name),
                                                   "Zip (*.zip)")

        if not path:
            return

        v.autosave()                        # the settings as they are now
        if not v.args.no_persist:
            self.player.save(v.player_state_path())

        try:
            held = LIO.backup(v.config_dir(), pathlib.Path(path), v.app_version())
        except OSError as e:
            self.say(f"Could not write the backup: {e}")
            return

        self.say(f"Backed up {len(held)} files to {pathlib.Path(path).name}")

    def restore_from(self, path: str = "") -> None:
        """A backup put back. Mild Lyrics closes after it: what it holds in memory is the old state."""
        v = self.v

        if not path:
            from PyQt6.QtWidgets import QFileDialog

            path, _f = QFileDialog.getOpenFileName(v, "A Mild Lyrics backup", str(pathlib.Path.home()), "Zip (*.zip)")

        if not path:
            return

        info = LIO.peek(pathlib.Path(path))

        if info is None or not info["files"]:
            self.say("That is not a Mild Lyrics backup")
            return

        day = time.strftime("%-d %B %Y" if os.name != "nt" else "%#d %B %Y", time.localtime(info.get("made", 0)))

        def go(_d=None):
            # Nothing may write over the restored files on the way out.
            v.args.no_persist = True
            self.library.write = self.log.write = False
            saver = getattr(v, "_player_saver", None)

            if saver is not None:
                saver.stop()

            try:
                done, was = LIO.restore(pathlib.Path(path), v.config_dir())
            except (OSError, ValueError) as e:
                self.say(f"Could not restore it: {e}")
                return

            v.restored(len(done), was)

        v.ask({"title": f"Restore the backup from {day}?",
               "body": [f"It replaces your library, listening history and settings ({len(info['files'])} files). "
                        "What is there now is kept in a folder beside them. Mild Lyrics then closes; "
                        "start it again to see the restored state."],
               "yes": "Restore and close", "no": "Cancel", "default_no": True, "ok": go})

    def add_folder(self) -> None:
        from PyQt6.QtWidgets import QFileDialog

        d = QFileDialog.getExistingDirectory(self.v, "A folder with your music", str(pathlib.Path.home() / "Music"))

        if not d:
            return

        dirs = self.local_dirs()

        if d not in dirs:
            dirs.append(d)

        self.keep_dirs(dirs)
        self.lib.scan()
        self.say(f"Looking for songs in {os.path.basename(d) or d}…")

    def remove_folders(self) -> None:
        """Untick folders to stop playing from them; the files stay where they are."""
        dirs, out = self.local_dirs(), self.left_out()

        if not dirs and not out:
            self.say("No music folders to remove")
            return

        home = str(pathlib.Path.home())
        rows = {"Music folders": [(d, f"{pathlib.Path(d).name or d}: {str(pathlib.Path(d).parent).replace(home, '~', 1)}")
                                  for d in dirs]}
        note = "Untick a folder to stop playing songs from it. The files on disk are not touched."

        if out:
            rows["Left out"] = [("-" + d, d.replace(home, "~", 1)) for d in out]

            note += " Untick a left-out folder to bring its songs back."

        def then(kept: set) -> None:
            if any("-" + d not in kept for d in out):
                self.keep_out([d for d in out if "-" + d in kept])

            self.drop_dirs(dirs, kept)

        self.v.pick_settings("Which music folders should Mild Lyrics keep?",
                             note, rows, "Keep these", then)

    def drop_dirs(self, was: list[str], kept: set[str]) -> None:
        gone = [d for d in was if d not in kept]

        if not gone:
            return

        self.keep_dirs([d for d in was if d in kept])

        name = os.path.basename(gone[0].rstrip("/\\")) or gone[0]

        self.say(f"Removed {name}" if len(gone) == 1 else f"Removed {len(gone)} folders",
                 lambda: self.keep_dirs(was))

    def keep_dirs(self, dirs: list[str]) -> None:
        self.v.home_local_dirs = "\n".join(dirs) or NO_DIRS

        self.lib.set_dirs(self.scan_dirs())
        self.v.autosave()
        self.v.update()

    def play_local(self, it: dict, ctx: list) -> None:
        rows = [r for r in ctx if r.get("kind") == "local"] or [it]

        self.play_stream(it, rows)

    def play_by_name(self, title: str, artist: str) -> None:
        """A song known only by name: one of the local files, else where songs play (Spotify's
        first match, or streamed here when Spotify is away or finds nothing)."""
        key = (title.lower(), artist.lower())

        for t in self.lib.tracks:
            if (t.get("title", "").lower(), t.get("artist", "").lower()) == key:
                self.play_local({"kind": "local", "_track": t}, [{"kind": "local", "_track": t}])
                return

        if not self.can_play():
            return

        item = {"kind": "track", "name": title, "sub": artist}

        if self.play_in() == "mild" or not self.online:
            self.play_here(item)
            return

        q = f"{title} {(credit_names(artist) or [''])[0]}".strip()
        self.v.home_q = (q, item)

        self.v.fetcher.request_catsearch(q)
        self.say(f"Looking for “{title}” on Spotify…")

    def found_by_name(self, item: dict, results) -> None:
        """Spotify's answer to play_by_name: its first song, else the song streamed here."""
        song = next((r for r in results or [] if r.get("kind") == "Track" and r.get("uri")), None)

        if song is None:
            self.say(f"“{item.get('name', '')}” is not on Spotify: playing it in Mild Lyrics")
            self.play_here(item)
            return

        if self.player.active:
            self.player.stand_down()

        self.v.fetcher.request_play(song["uri"])
        self.say(f"Playing {song.get('name') or 'it'}")

    def play_from(self, item: dict, at: float) -> None:
        """Play a song that is not playing, from `at` (a line clicked on its page)."""
        self.play(dict(item, kind=item.get("kind") or "track"))

        self._seek_when = (item, at, time.monotonic() + 30.0)
