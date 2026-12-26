"""The audio: opened, fetched, scrubbed, and its delay."""

from __future__ import annotations

import os
import pathlib

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox

from .. import keys as K, player as PLAYER, settings, sources, vocalmap
from ..audio import waveform
from ..player import LocalPlayer, Player, SpotifyPlayer
from ..start import _reason, AudioPick
from .common import _flog, _freed, AUDIO


class Sound:
    """The audio: opened, fetched, scrubbed, and its delay."""

    DRAG_PX = 3.0       # a press moved less than this is a click

    # -------------------------------------------------------------- sources
    def _scrub_pace(self) -> None:
        """How often scrubbing the strip seeks: a local file every frame or
        so; Spotify goes through its client, so far less often."""
        wave, player = getattr(self, "wave", None), getattr(self, "player", None)

        if wave is not None and player is not None:
            local = getattr(player, "kind", None) == "local"
            wave.scrub_every = 0.05 if local else 0.25

    def _scrub_began(self, t: float) -> None:
        """A local file is heard from under the pointer through the scrubber
        (see scrub), the player paused meanwhile and only seeked on letting
        go. Spotify and Mild Lyrics' player seek as it goes, paused once it
        is a drag (_scrubbed): a click there only jumps."""
        self._scrub_resume = None
        self._scrub_from = t
        self._scrub_voiced = False

        self.word_player.stop()

        p = self.player

        if getattr(p, "kind", None) != "local":
            return

        # A local song never plays on under a scrub, heard or not.
        self._scrub_resume = p.playing()

        if self._scrub_resume:
            p.toggle()

        cfg = K.config()

        if not cfg.get("scrub_audio", True):
            return

        path = p.heard()

        if not self.scrubber.ready(path):
            self.scrubber.load(path)        # heard once it is (_scrubbed)
            return

        self._scrub_voice(t)

    def _scrub_voice(self, t: float) -> None:
        """The scrub heard from here on, the player left where it is until it is let go."""
        p, cfg = self.player, K.config()
        self.wave.scrub_seeks = False
        self._scrub_voiced = True
        out = getattr(p, "out", None)

        self.scrubber.begin(t, out.device() if out is not None else None,
                            out.volume() if out is not None else 1.0,
                            pitch=bool(cfg.get("scrub_pitch", True)), when=self.wave.scrub_when)

    def _scrubbed(self, t: float) -> None:
        """The pointer moved under a scrub."""
        if self._scrub_voiced:
            self.scrubber.to(t, self.wave.scrub_step, self.wave.scrub_when)
        elif getattr(self.player, "kind", None) != "local":
            x_of = self.wave.x_of

            if self._scrub_resume is None and abs(x_of(t) - x_of(self._scrub_from)) >= self.DRAG_PX:
                self._scrub_resume = self.player.playing()

                if self._scrub_resume:
                    self.player.toggle()
        elif self._scrub_resume is not None and self.scrubber.ready(self.player.heard()) \
                and K.config().get("scrub_audio", True):
            self._scrub_voice(t)            # decoded since the press

    def _scrub_ended(self, t: float) -> None:
        if self._scrub_resume is None:
            return

        if self._scrub_voiced:
            self.scrubber.end()
            self.seek(t)                    # the strip seeked as it went otherwise

        self._scrub_voiced = False

        # Not where it was started from elsewhere meanwhile: this would pause it.
        if self._scrub_resume and not self.player.playing():
            self.player.toggle()

        self._scrub_resume = None

    def set_source(self, kind: str) -> None:
        """Swap what the words are timed against; a no-op when nothing changes,
        so the player is not rebuilt."""
        old = getattr(self, "player", None)

        if old is not None and getattr(old, "kind", None) == kind:
            self._rate_enabled(kind == "local")
            return

        self._took = ""

        self.word_player.stop()
        if isinstance(old, (LocalPlayer, SpotifyPlayer)):
            try:
                if hasattr(old, "close"):
                    old.close()

                old.deleteLater()
            except Exception:
                pass

        if kind == "local":
            self.player = LocalPlayer(self)
        else:
            try:
                self.player = SpotifyPlayer(self.args.port, self.link, self)
            except Exception as exc:                    # noqa: BLE001
                self.say(f"cannot reach Spotify — {exc}")

                self.player = Player(self)

        self._rate_enabled(kind == "local")
        self._scrub_pace()
        if kind == "local":
            self.player.set_volume(float(K.config().get("volume", 0.9)))

        self.sync_volume()
        self.sync_vocal_mix()
        self._hand_sync()
        self.player.changed.connect(self._track_changed)

        self._wave_tid = ""             # the strip as it is, whatever song that is, until another comes

        self._track_changed()

    # ------------------------------------------- output delay set by hand
    # editor.json keeps out_delay_by {output name: ms}; out_delay_ms is the
    # entry of the output in use, the key both settings windows show and set.
    @staticmethod
    def _hand_table() -> dict:
        got = K.config().get("out_delay_by")
        out = {}

        for name, ms in (got.items() if isinstance(got, dict) else ()):
            try:
                out[str(name)] = float(ms)
            except (TypeError, ValueError):
                pass

        return out

    def _hand_sync(self) -> None:
        """Load the table into the player and show this output's entry."""
        by = self._hand_table()

        PLAYER.BY_HAND.clear()
        PLAYER.BY_HAND.update({k: v / 1000.0 for k, v in by.items()})

        name = self.player.out_name()
        settings.OUT_NAME = name
        want = by.get(name, 0.0)

        try:
            shown = float(K.config().get("out_delay_ms", 0.0) or 0.0)
        except (TypeError, ValueError):
            shown = None

        if shown != want:
            K.remember(out_delay_ms=want)

    def _hand_keep(self, ms) -> None:
        """A new value for the output in use, from either settings window."""
        try:
            ms = float(ms or 0.0)
        except (TypeError, ValueError):
            return

        name = self.player.out_name()
        by = self._hand_table()

        if abs(by.get(name, 0.0) - ms) < 1e-6:
            return

        by[name] = ms

        # Soon: the drawer's slider sends one per step while it is dragged.
        K.remember_soon(out_delay_by=by)

        PLAYER.BY_HAND[name] = ms / 1000.0
        said = f"extra output delay for {name or 'this output'}: {ms:.0f} ms"

        if self.player.kind == "local" and self.doc.timed_lines():
            said += " — times already placed were tapped against the old one"

        self.say(said)

    def _track_changed(self) -> None:
        name = " — ".join(x for x in (self.player.artist(), self.player.title()) if x)

        self.track.setText(name or "nothing playing")
        self._who()
        self.start.refresh_track()

        page = getattr(self, "_import_page", None)      # the import window's own, while open

        if page is not None:
            page.refresh_track()

        self.wave.length = self.player.duration()

        if self.player.kind == "spotify":
            got, tid = self.player.audio_path(), self.player.track_id()
            was, self._wave_tid = self._wave_tid, tid or self._wave_tid

            if got and got != getattr(self.wave, "_from", ""):
                self.load_envelope(got)
            elif not got and was and tid and tid != was:
                self.drop_envelope()

        self.collab.song_changed()

    def open_audio(self, path: str, named: dict | None = None) -> None:
        """Open a song file; `named` (title, artist) for a fetched copy, whose
        filename is only a storage key."""
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, "Open audio", "", AUDIO)

        if not path:
            return

        self._took = ""

        # Where it was downloaded from, if it is a copy this app kept: those
        # are named by the key their upload is pinned under. Anything else is
        # a file of one's own, and fetch_audio says otherwise when it opens one.
        self.audio_url = sources.kept_source(path)

        if self.player.kind != "local":
            self.set_source("local")

        if not self.player.open(path):
            self.say(f"could not open {path}")
            return

        if named and named.get("title"):
            self.player.name_as(named["title"], named.get("artist") or "")

        self.load_envelope(path)
        self._track_changed()
        if bool(K.config().get("vocal_on", False)) and self.wave.vocal is None:
            self.b_vocal_view()

    # ------------------------------- the song Mild Lyrics' own player is on
    def _take_sound(self, got: dict) -> None:
        """Play Mild Lyrics' own song here, from the file it plays or the stream it plays, saved:
        heard under a scrub, at any speed, whatever becomes of that window. Asked at each of its
        state rows; another song put on there is followed, and taken in its turn."""
        p = self.player

        if self._took:
            tid = str(got.get("tid") or "")

            if got.get("mine") and tid and tid != self._took:
                self.set_source("spotify")

            return

        if (p.kind != "spotify" or self.stack.currentIndex() != 1 or "audio" in self._lanes
                or self.wave.scrub_at is not None or not K.config().get("take_sound", True)):
            return

        mild = p._mild()
        own, tid = str(mild.get("audio") or ""), str(mild.get("tid") or "")

        # No length: a station, which has no end to save it to.
        if not mild.get("mine") or not own or not tid or not p.duration() or (tid, own) == self._not_taken:
            return

        if "://" not in own:
            self._took_file(tid, own, own, "" if os.path.exists(own) else "its file is not there")
            return

        name = f"{p.artist()} - {p.title()}"

        self.run(lambda _say: sources.take_stream(own, name),
                 lambda path, err: self._took_file(tid, own, path, err), lane="audio")

    def _took_file(self, tid: str, own: str, path: str, err: str) -> None:
        """The sound of Mild Lyrics' song `tid` is in `path`: play on from it here."""
        p = self.player

        if err or not path:
            self._not_taken = (tid, own)

            _flog("take-sound-failed", tid=tid, why=err)
            self.say(f"Mild Lyrics keeps playing this one — {_reason(err) or 'its sound did not come'}")
            return

        mild = p._mild() if p.kind == "spotify" else {}

        if str(mild.get("tid") or "") != tid:
            return                      # another song by now, asked again

        going, level = p.playing(), mild.get("volume")
        # The place in the sound: the position without the global offset in it.
        place, named = p.position() + p.offset(), {"title": p.title(), "artist": p.artist()}

        if going:
            # Told, not left to its following: it only follows a document it shows.
            self.link.control("PlayPause")

        self.open_audio(path, named=named)

        self._took = tid

        if level is not None:
            self._as_loud(float(level))

        self.player.seek(place)
        if going:
            self.player.toggle()

        _flog("take-sound", tid=tid, place=round(place, 3), going=going, level=level)
        self.say("the song plays here now, not in Mild Lyrics")

    def _as_loud(self, level: float) -> None:
        """This player as loud as Mild Lyrics' was at `level`, whose slider is a cube. Not kept:
        the volume remembered for local files is the one set by hand."""
        from PyQt6.QtMultimedia import QAudio

        self.player.set_volume(QAudio.convertVolume(
            max(0.0, min(1.0, level)) ** 3, QAudio.VolumeScale.LinearVolumeScale,
            QAudio.VolumeScale.LogarithmicVolumeScale))
        self.sync_volume()

    def _song_tid(self) -> str:
        """The track the words are for, "" where the player does not say."""
        return self.player.track_id() if self.player.kind == "spotify" else self._took

    def fetch_audio(self, then=None, ask=None) -> None:
        """Find a copy of this song to time against and open it. `then` gets
        the path or "" either way; `ask` (typed title and artist) wins over
        the lyric's own."""
        meta = self._audio_meta()

        meta.update({k: v.strip() for k, v in (ask or {}).items()
                     if k in ("title", "artist") and v and v.strip()})
        if not meta["title"]:
            self.say("name the song first — Song info…, or type a title")
            return

        # The player's length, Spotify id and stream are this song's only while
        # it is on this very song: fetched under another, it was searched for
        # at the other's length, and kept as it.
        here = self.plays(meta["title"], meta["artist"])
        spotify = self.player.kind == "spotify"
        tid = self.player.track_id() if spotify and here else ""
        mild = getattr(self.player, "_mild", dict)()
        lasts = self.player.duration() if here else 0.0
        about = self.doc.meta.get("Title")
        ends = (self._doc_length() if not about or sources.same_cut(
            meta["title"], meta["artist"], str(about), str(self.doc.meta.get("Artist") or ""))
            else 0.0)
        kept = sources.LA._kept(tid or sources.audio_key(meta["artist"], meta["title"]))

        def done(path, err=None):
            if err or not path:
                why = _reason(err) or "nothing came back"

                self.say(f"no copy could be fetched — {why}")
                # A dialogue and not only the status line: the line is cut
                # to one row on the editor page, and a fetch started from the
                # start page used to end with the button coming back and not
                # a word about why.
                QMessageBox.warning(
                    self, "Could not fetch the song",
                    f"No copy of “{meta['title']}” could be fetched.\n\n"
                    f"{why[:1].upper() + why[1:]}.")
                if then is not None:
                    then("")

                return

            self.open_audio(path, named=meta)

            # Which upload it is, for multiplayer to hand the others.
            self.audio_url = sources.source_of(meta["title"], meta["artist"],
                                               tid)

            self.collab.song_changed()
            self.say(f"opened {pathlib.Path(path).name}")
            if then is not None:
                then(path)

        def job(say):
            say(f"searching SoundCloud and YouTube for “{meta['title']}”…")

            length, against = sources.song_length(
                meta["title"], meta["artist"], lasts if spotify else 0.0,
                "Mild Lyrics" if mild else "Spotify",
                0.0 if spotify else lasts, ends)

            return (sources.audio_hits(meta["title"], meta["artist"], length),
                    length, against)

        def got(res, err):
            hits, length, against = res or ([], 0.0, "")

            if err or not (hits or kept):
                done("", err or "nothing found for that search")
                return

            gated = [u for u, why in sources.audio_hits.gated
                     if why == sources.LA.GO_PLUS]
            dlg = _freed(AudioPick(hits or [], length, against, kept, self,
                                   gated=len(gated), ends=ends))

            if dlg.exec() != QDialog.DialogCode.Accepted or not dlg.chosen():
                if then is not None:
                    then("")

                return

            pick = dlg.chosen()

            if pick.get("kept"):
                done(pick["kept"])
                return

            def job2(say):
                say(f"downloading {pick.get('title') or pick['url']}…")
                return sources.fetch_audio_url(pick["url"], meta["title"],
                                               meta["artist"], tid)

            if (not self.run(job2, lambda p, e: done(p, e), lane="audio")
                    and then is not None):
                then("")

        def search() -> None:
            if kept and not self._fetch_again(meta, kept, tid):
                if self._fetch_answer == "use":
                    done(str(kept))
                elif then is not None:
                    then("")

                return

            self.say(f"looking for “{meta['title']}”…")
            if not self.run(job, got, lane="audio") and then is not None:
                then("")

        # Mild Lyrics' own player streaming this song: that very stream, not a search.
        own = str(mild.get("audio") or "")

        if own.startswith(("http://", "https://")) and here and not ask:
            def job0(say):
                say(f"taking “{meta['title']}” from Mild Lyrics…")

                import stream_source

                return stream_source.save_stream(own, sources.LA.AUDIO_DIR.parent / "from-mild-lyrics",
                                                 f"{meta['artist']} - {meta['title']}")

            if self.run(job0, lambda p, e: done(p) if p and not e else search(), lane="audio"):
                return

        search()

    def _fetch_again(self, meta: dict, kept, tid: str) -> bool:
        """A copy of this song was fetched before: use it, or search again?
        True to search; otherwise `_fetch_answer` says "use" or "cancel"."""
        name = pathlib.Path(str(kept)).name
        url = sources.source_of(meta["title"], meta["artist"], tid)
        box = _freed(QMessageBox(self))

        box.setWindowTitle("Already fetched")
        box.setText(f"“{meta['title']}” was fetched before. Use that copy "
                    f"again?")
        box.setInformativeText(f"{name}" + (f"\nfrom {url}" if url else ""))

        use = box.addButton("Use it", QMessageBox.ButtonRole.AcceptRole)
        again = box.addButton("Fetch again", QMessageBox.ButtonRole.ActionRole)

        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(use)
        box.exec()

        hit = box.clickedButton()
        self._fetch_answer = ("use" if hit is use else
                              "again" if hit is again else "cancel")

        return hit is again

    def _audio_meta(self) -> dict:
        """Which song to look for: the file's header, then the player, then an
        `Artist - Title` filename."""
        title = str(self.doc.meta.get("Title") or self.player.title() or "")
        artist = str(self.doc.meta.get("Artist") or self.player.artist() or "")

        if (not self.doc.meta.get("Title") and not artist.strip()
                and self.player.kind == "local" and " - " in title):
            # The title came from an audio file's NAME, which is
            # "Artist - Title" as often as a lyric's is: a multiplayer host
            # sent "Lil Nas X, Jack Harlow - INDUSTRY BABY (feat. Jack
            # Harlow)" as the title, no artist, and every joiner searched
            # for that whole string.
            artist, _, title = title.partition(" - ")

        if not title.strip() and self.path:
            stem = self.path.stem
            artist, _, rest = stem.partition(" - ") if " - " in stem \
                else ("", "", stem)
            title = rest or stem

        return {"title": title.strip(), "artist": artist.strip()}

    def plays(self, title: str, artist: str) -> bool:
        """Whether the player is on this very song, in this version of it."""
        name, by = self.player.title(), self.player.artist()

        if self.player.kind == "local" and not by.strip() and " - " in name:
            by, _, name = name.partition(" - ")         # a file's own name

        return sources.same_cut(title, artist, name, by)

    def _doc_length(self) -> float:
        """Where the document's last timed word ends, 0 with none: the song is
        at least that long."""
        ends = [s.end for ln in self.doc.lines for g in ln.groups()
                for s in g.syls if s.timed and s.end is not None]

        return max(ends) if ends else 0.0

    _wave_tid = ""

    def drop_envelope(self) -> None:
        """An empty strip: the song on now has no file here, and the last one's sound is not its."""
        wave = self.wave

        wave._from = ""
        wave.env = wave.vocal = wave.spec = wave.claimed = None
        wave.show_vocal = wave.show_marks = wave.show_spec = False

        wave.set_beats(None)
        self.sync_vocal_mix()

    def load_envelope(self, path: str) -> None:
        if path != getattr(self.wave, "_from", ""):
            self.wave.vocal = self.wave.spec = None
            self.wave.show_vocal = self.wave.show_marks = False
            self.wave.show_spec = False
            self.wave.claimed = None
            self.wave._pix = None

            if bool(K.config().get("spec_on", False)):
                QTimer.singleShot(0, lambda: self._spec_show(True, auto=True))

        if path != getattr(self.wave, "_from", ""):
            self.wave.set_beats(None)
            QTimer.singleShot(0, lambda: self._load_beats(path))

        self.wave._from = path

        self.sync_vocal_mix()
        self.say("reading the audio…")

        def job(_say):
            return waveform.envelope(path)

        def got(res, err):
            now = getattr(self.wave, "_from", "")

            if now != path:
                if now:
                    self.load_envelope(now)     # opened meanwhile, and refused while this ran

                return

            if err or not res or res[0] is None:
                self.wave.env = None                # not the last song's under this one

                self.wave.update()
                self.say(f"no waveform for that file{' — ' + err if err else ''}")
                return

            self.wave.env, length = res
            self.wave.length = length or self.player.duration()

            if getattr(self.player, "kind", None) == "local" and self.wave.scrubs:
                self.scrubber.load(self.player.heard())

            self.wave.update()
            self.say(f"waveform ready — {self.wave.length:.0f}s")
            self.collab.envelope_ready()

        # Its own lane: on the main one a vocal being separated refused it, and
        # it kept Vocal view from starting with the song.
        if "waveform" not in self._lanes:
            self.run(job, got, lane="waveform")

    SNAPS = {"Off": 0, "Beats": 1, "Half beats": 2}

    def _beat_setup(self, cfg: dict) -> None:
        """Beat lines and beat snapping, as the settings say."""
        self.wave.show_beats = bool(cfg.get("beat_on", True))
        self.wave.beat_snap = self.SNAPS.get(cfg.get("beat_snap"), 2)
        self.wave._pix = None

        self.wave.update()

    def _load_beats(self, path: str) -> None:
        """Find the song's beats on their own lane, kept beside the vocal
        view's files; a song changed meanwhile is started again."""
        from ..audio import beats as B

        if "beats" in self._lanes:
            return                  # the one running starts this song when done

        try:
            keep = vocalmap.cache_dir() / f"{vocalmap._key(path)}-beats{B.KEPT}.npz"
        except OSError:
            return

        def got(res, err):
            now = getattr(self.wave, "_from", "")

            if now != path:
                if now:
                    self._load_beats(now)

                return

            if err or res is None or not len(res[0]):
                return

            self.wave.set_beats(res[0])
            self.say(f"beats ready — {res[1]:.0f} bpm")

        self.run(lambda _say: B.for_song(path, keep), got, lane="beats")
