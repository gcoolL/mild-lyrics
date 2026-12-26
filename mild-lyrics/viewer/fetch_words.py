"""The lyrics themselves: the caches, Spicy, then the walk over every other source."""

from __future__ import annotations

import pathlib

import local_player as LP
import lyric_doc as SL
import lyric_sources as LS
from popups import debug_hud as DH
from words import file_words as FW, lyric_formats as LF, saves
from .art_cache import lyric_file_name
from .song_names import SONG_KEY
from .tuning import SPICY_AGAIN_SLACK


def _above(order: list, a: str, b: str) -> bool:
    """Whether `a` is consulted before `b`. False if either is switched off."""
    return a in order and b in order and order.index(a) < order.index(b)


class FetchWords:
    """The lyrics themselves: the caches, Spicy, then the walk over every other source."""

    def _spicy_failed(self, exc) -> None:
        """Note why Spicy gave this walk no answer, and when its request limit clears."""
        self._here.spicy_why = LS.spicy_why(exc)

        if exc.limited:
            self._here.spicy_again = max(exc.after, 1.0) + SPICY_AGAIN_SLACK

    def _spicy_reask(self, tid: str, no: int) -> None:
        """Walk a song again now that Spicy's limit has cleared, unless another walk has
        begun since (it was skipped, or asked again anyway)."""
        with self._lock:
            if self.stop or no != self._walk_no or self._walk_live or self._want is not None:
                return

            self._want, self._why[tid] = tid, "spicy limit"

        self._wake.set()

    def _spicy_body(self, tid: str, swap: bool = True):
        """Spicy Lyrics' copy of a track and whether the service answered: None
        with reached=True is final; reached=False falls through to the
        chain. `swap=False`: the played id's own answer, unswapped and kept raw."""
        try:
            if not swap:
                return LS.spicy_lyrics(tid), True

            misses: list = []
            body = LS.spicy_best(tid, self._song_meta(), misses)

            if misses and getattr(self._here, "quiet", False):
                self._here.flawed = True        # a pressing went unasked: not kept as the pick (Hate CD)

            return (None if LS.wordless(body) else body), True
        except LS.SpicyError as exc:
            self._spicy_failed(exc)
            if getattr(self._here, "quiet", False):
                self._here.flawed = True
            elif not exc.temporary:
                self.source_trouble.emit(tid, [("spicy", str(exc))])

            return None, False

    def _load(self, tid: str, settled: bool = True):
        """_load_words, timed for the debug overlay; see debug_hud."""
        DH.TRACE.cause(tid, getattr(self._here, "why", ""))
        DH.TRACE.begin(tid)

        lines, body = [], None

        try:
            lines, body = self._words(tid, settled)
        finally:
            said = SL.payload(body or {}) if body else {}
            src = str(said.get("_source") or "")

            if src == "bini" and said.get("_door") == "lrc.red":
                src = "lrc.red"

            DH.TRACE.end(tid, src, LS.quality(body) if body else "none",
                         len(lines or ()))

        return lines, body

    def _own_words(self, tid: str, meta: dict):
        """(the lyrics that come with the song's own file, whether they are used whatever the
        sources have): picked for this song, or Settings ▸ Sources says always."""
        path = str(meta.get("path") or "")
        own = FW.read(path) if path and not path.startswith("http") else None
        pick = LS.song_pick(tid) if own else ""

        if pick not in ("", "file"):
            own = None

        return own, bool(own) and (pick == "file" or self.file_first)

    def _at_hand(self, tid: str, rank: int) -> bool:
        """Whether _load_words puts up something of this rank from this computer at once: the
        file's own lyrics then need not show first and be swapped a moment later."""
        with self._lock:
            got, spicy = self._picks.get(tid), "spicy" in self._sources

        if got is not None and got.key == self._pick_key(tid):
            return True

        sid = LS.spotify_id_known(tid) or tid

        return any(FW.RANK.get(LS.quality(d), 0) >= rank
                   for d in (LS.stored(tid), LS.spicy_held(sid) if spicy else None) if d)

    def _words(self, tid: str, settled: bool = True):
        """_load_words, with the lyrics that come with the song's own file (file_words): shown
        while the sources are asked, and kept only where those have worse timing or nothing,
        or where _own_words says always. Offline, what is kept here."""
        own, always = self._own_words(tid, self._song_meta())

        if not always:
            rank = FW.RANK.get(LS.quality(own), 0) if own else 0

            if own and not self._at_hand(tid, rank):
                self._interim(tid, own, shaped=True)

            if self.asks():
                if not getattr(self._here, "quiet", False):
                    self.look_net()

                # With words in hand the walk is not asked for again: every source now, not on a retry.
                got = self._load_words(tid, settled or bool(own))
            else:
                got = self._held_words(tid)
                self._here.chained = True       # that is the answer: nothing to try again

                if self._mine():
                    self._gave_up = None if got[0] or own else tid

            if not own or (got[0] and FW.RANK.get(LS.quality(got[1]), 0) >= rank):
                return got

        try:
            return SL.timeline(own, split=self.split, threshold=self.threshold), own
        except Exception:                                # noqa: BLE001
            return [], None

    def _held_words(self, tid: str):
        """The best lyrics already on this computer for a song, asking nobody."""
        body = self._held_doc(tid, self._song_meta())

        if body is None:
            return [], None

        try:
            return SL.timeline(body, split=self.split, threshold=self.threshold), body
        except Exception:                                # noqa: BLE001
            return [], None

    def _held_doc(self, tid: str, meta: dict):
        """_held_words' document, shaped, for the song `meta` names; None without one."""
        with self._lock:
            on = set(self._sources)
            rule = getattr(self._here, "rule", None) or self._people

        ids = list(dict.fromkeys(i for i in (LS.spotify_id_known(tid), tid) if i))
        docs = [LS.spicy_held(i) for i in ids] if "spicy" in on else []

        docs += [LS.stored(i) for i in ids] if on else []
        docs += self._saved_files(meta)

        best, rank = None, 0

        for doc in docs:
            try:
                if not doc or LS.wordless(doc) or rule.blocks(doc):
                    continue

                got = FW.RANK.get(LS.quality(doc), 0)
            except Exception:                            # noqa: BLE001
                continue

            if got > rank:
                best, rank = doc, got

        return None if best is None else self._shaped(best)

    def _saved_files(self, meta: dict) -> list[dict]:
        """The TTMLs saved for a song by its names, the player's and the editor's."""
        name = lyric_file_name(str(meta.get("artist") or ""), str(meta.get("title") or ""))
        docs = []

        for room in (*self.rooms(), saves.EDITOR, saves.LYRICS) if name else ():
            path = pathlib.Path(room) / f"{name}.ttml"

            try:
                if path.is_file():
                    docs.append({**LF.read(path), "_source": "file", "_file": path.name})
            except Exception:                            # noqa: BLE001
                continue

        return docs

    rooms = staticmethod(lambda: (saves.PLAYER,))       # where the player's saved TTMLs are (the window's own)

    def _load_words(self, tid: str, settled: bool = True):
        """The song's words: Spicy Lyrics first, then the chain when its answer
        is thin; never asked twice."""
        with self._lock:
            spicy = "spicy" in self._sources
            none_on = not self._sources
            order, graft = list(self._order), self._graft
            rule = getattr(self._here, "rule", None) or self._people

        if none_on:
            if self._mine():
                self._stood_in = tid

            return [], None

        quiet = getattr(self._here, "quiet", False)
        kept = None if quiet else self._kept_pick(tid)

        if kept is not None:
            return kept

        if LS.instrumental_cut(str(self._song_meta().get("title") or "")):
            return [], None

        pick = LS.song_pick(tid)

        if pick and pick != "spicy":
            doc = self._picked(tid, self._song_meta(), pick)

            if doc is not None:
                return self._finished(tid, doc)

        if self._stood_in != tid and self._mine():
            self._stood_in = tid
            was = LS.stored(tid)

            if was and not rule.blocks(was):
                self._interim(tid, was)

        if not spicy:
            return self._only_fallback(tid)

        sid = self._spicy_id(tid, quiet)

        if not sid:
            return self._only_fallback(tid)

        began = DH.now()
        # Live: the played id's own answer goes up first, the twin hunt after (2026-11-05 note)
        raw, reached = self._spicy_body(sid, swap=quiet)

        DH.TRACE.asked(tid, "spicy", DH.now() - began, raw,
                       "" if reached else self._here.spicy_why or "unreachable")
        if not reached:
            return self._only_fallback(tid)

        body, have, ahead, shaped = self._spicy_up(tid, raw, rule, order)

        if not quiet and LS.spicy_swappable(raw, self._song_meta()):
            began = DH.now()

            try:
                swapped = LS.spicy_swap(sid, raw, self._song_meta())
            except Exception:                            # noqa: BLE001
                swapped = raw

            DH.TRACE.phase(tid, "twin", began)
            if swapped is not raw:
                body, have, ahead, shaped = self._spicy_up(tid, swapped, rule, order)

        liked = rule.likes(body)

        if liked:
            ahead = []

        hunt = bool(rule.pick) and not liked
        better = None

        if (have != "syllable" or ahead or hunt) and (body or settled) and not (pick == "spicy" and body):
            better = self._fallback(tid, have, ahead, local=body)

        if better is not None:
            merged = None
            whose = str(better.get("_alone") or better.get("_source") or "")

            if whose == "netease" and graft and _above(order, "spicy", "netease"):
                merged = LS.graft_syllables(body, better)

            body = merged if merged is not None else better
            shaped = None

        if not body:
            return [], None

        return self._finished(tid, body, shaped)

    def _spicy_id(self, tid: str, quiet: bool) -> str | None:
        """The id Spicy Lyrics knows this song by: its own on Spotify, else what a search by
        name finds. `quiet` (a pick made ahead) searches nothing: that is the load's to do."""
        here, began = self._here, DH.now()
        here.spicy_why, here.spicy_again = "", 0.0

        if not SONG_KEY.fullmatch(tid or ""):
            if not quiet:
                self._grab_spotify_token()

            DH.TRACE.phase(tid, "id", began)
            return tid

        if quiet:
            sid = here.sid or LS.spotify_id_known(tid)

            if not sid:
                here.flawed = True                  # the load may yet find one
        else:
            sid = self._spotify_id(tid)

        DH.TRACE.phase(tid, "id", began)

        if not sid and here.spicy_why:              # the search was refused: said as Spicy's own
            DH.TRACE.asked(tid, "spicy", DH.now() - began, None, here.spicy_why)

        return sid

    def _spicy_up(self, tid: str, raw, rule, order):
        """(body, quality, sources ahead, shaped) for a Spicy answer, put up as the interim;
        body None where it is wordless or refused."""
        body = None if LS.wordless(raw) else raw

        if body and (rule.blocks(body) or LS.sync_off("spicy", body)):
            body = None

        have = LS.quality(body) if body else "none"
        ahead = LS.ahead_of("spicy", have, order)
        shaped = None

        if body:
            began = DH.now()
            shaped = self._shaped(body)

            DH.TRACE.phase(tid, "shape", began)
            self._interim(tid, shaped, shaped=True)
        elif self._stood_in != tid and self._mine():
            self._stood_in = tid
            was = LS.stored(tid)

            self._interim(tid, None if rule.blocks(was) else was)

        return body, have, ahead, shaped

    def _shaped(self, body):
        """The document as drawn: unlumped, with the ad-lib repair only where
        LS.needs_adlibs says the ad-libs are still in the lyric."""
        with self._lock:
            fold = self._fold and LS.needs_adlibs(body)

        if fold:
            body = LS.fold_cries(body)

        body = LS.unlump(body)

        if LS.lrc_shaped(body):
            body = LS.close_holes(body)

        body = LS.quiet_marks(body)

        if fold:
            body = LS.split_asides(body)

        return LS.no_overlap(body)

    def _uncensored(self, tid: str, body):
        """The letters a clean edit masked put back, after _shaped; the same
        object when nothing changed. Never on the interim."""
        meta = self._song_meta()

        with self._lock:
            want, on = set(self._sources), self._clean

        if not on:
            return body

        def kept(why: str) -> None:
            with self._lock:
                self._kept[tid] = why

        with self._lock:
            self._kept.pop(tid, None)

        try:
            return LS.uncensor(body, tid, meta, enabled=want, on_skip=kept)
        except Exception:                                # noqa: BLE001
            return body

    def masks_kept(self, tid: str) -> str:
        """Why this track's masks were left as they were, or ""."""
        with self._lock:
            return self._kept.get(tid, "")

    def _interim(self, tid: str, body, shaped: bool = False,
                 no: int | None = None) -> None:
        """Show a document now while a better one is sought (no _duet); never
        backwards from what is shown, and only from the newest walk.
        `shaped` if done already."""
        if not body or self.stop or not self._mine(no):
            return

        rank = LS.RANK.get(LS.quality(body), 0)
        was_tid, was_rank = self._shown

        if tid == was_tid and rank < was_rank:
            return

        if not shaped:
            body = self._shaped(body)

        try:
            lines = SL.timeline(body, split=self.split, threshold=self.threshold)
        except Exception:
            return

        if lines and not self.stop:
            self._shown = (tid, rank)

            DH.TRACE.shown(tid)
            self.ready.emit(tid, lines, body)

    def _duet(self, tid: str, lines: list) -> None:
        """Fill in a duet's second voice when the source forgot to mark it."""
        meta = self._song_meta()

        with self._lock:
            want = set(self._sources)

        try:
            flags = LS.duet_flags(lines, tid, meta, enabled=want)
        except Exception:
            return

        for ln, on in zip(lines, flags or []):
            ln["opposite"] = on

    def _only_fallback(self, tid: str):
        """Spicy Lyrics switched off: whatever the rest of the chain has.

        Shaped like any other answer. With Spicy Lyrics off this is where
        NetEase, QQ Music and Kugou documents actually reach the screen, and
        they are the ones whose ad-libs need putting back.
        """
        body = self._fallback(tid, "none")

        if not body:
            return [], None

        return self._finished(tid, body)

    def words_for_file(self, t: dict) -> str:
        """A downloaded song's lyrics as TTML, or "". A Spicy Lyrics sync is never saved: Apple
        Music's takes its place, as Save does. Any thread but the window's."""
        name = LS.spotify_id_known(self.name_id(t))
        meta = {"title": t.get("title", ""), "artist": t.get("artist", ""), "album": t.get("album", ""),
                "length": float(t.get("ms") or 0) / 1000.0}
        tid = t.get("spotify") or name or self.name_id(t)
        doc = LS.stored(tid) or LS.stored(self.name_id(t))

        if doc is None or LS.spicy_made(doc) or LS.quality(doc) != "syllable":
            with self._lock:
                on, order = set(self._sources) - {"spicy"}, [x for x in self._order if x != "spicy"]

            have = "none" if doc is None or LS.spicy_made(doc) else LS.quality(doc)
            keep = None if have == "none" else doc
            got = None

            if self.asks() and on:
                got = LS.fallback(tid, meta, have, enabled=on, order=order, people=self._people,
                                  alive=lambda: not self.stop)

            doc = {**got[0], "_source": got[1]} if got else keep

            if doc is None and self.asks() and "bini" in on:
                doc = LS.apple_instead(tid, meta)

        if not doc or LS.wordless(doc) or LS.spicy_made(doc) or LS.quality(doc) == "none":
            return ""

        if self.spicy_timed(doc, (tid, t.get("spotify"), name)):
            return ""

        return SL.render(self._shaped(doc), "ttml") + "\n"

    @staticmethod
    def spicy_timed(doc, ids) -> bool:
        """Whether `doc` is timed as a Spicy Lyrics community sync held here: a copy that lost the
        stamp spicy_made reads (2026-12-21 notes). Apple's own syncs are not community ones."""

        def starts(d) -> list:
            try:
                return [round(s[0], 2) for ln in SL.timeline(d) for s in ln.get("syls") or ()]
            except Exception:                            # noqa: BLE001
                return []

        if str(SL.payload(doc or {}).get("_source") or "") == "apple":
            return False

        mine = set(starts(doc))

        for i in dict.fromkeys(x for x in ids if x):
            held = LS.spicy_held(i)

            if held and LS.community_sync(held):
                theirs = starts(held)

                if theirs and len(mine) >= 8 and sum(x in mine for x in theirs) >= 0.6 * len(theirs):
                    return True

        return False

    @staticmethod
    def name_id(t: dict) -> str:
        return LP._key(t.get("title", ""), t.get("artist", ""))

    def preview_body(self, tid: str, meta: dict):
        """(document, source) a song not playing would show if it played -- _words' picks and
        shaping, without touching the screen. None when nothing has it."""
        own, always = self._own_words(tid, meta)
        got = None if always else self._preview_walk(tid, meta)
        rank = lambda d: FW.RANK.get(LS.quality(d), 0)      # noqa: E731

        return (own, "file") if own and (got is None or rank(got[0]) < rank(own)) else got

    def _preview_walk(self, tid: str, meta: dict):
        """preview_body's answer from the sources, the song's own file aside."""
        if not self.asks():
            body = self._held_doc(tid, meta)

            return (body, str((SL.payload(body) or {}).get("_source") or "spicy")) if body else None

        with self._lock:
            want, order, graft = set(self._sources), list(self._order), self._graft
            rule, clean = self._people, self._clean

        if not want or LS.instrumental_cut(str(meta.get("title") or "")):
            return None

        pick = LS.song_pick(tid)
        body = self._picked(tid, meta, pick) if pick and pick != "spicy" else None
        mine = body is not None

        if not mine and "spicy" in want and tid and not SONG_KEY.fullmatch(tid):
            try:
                body = LS.spicy_best(tid, meta)
                body = None if LS.wordless(body) or (body and (rule.blocks(body) or LS.sync_off("spicy", body))) \
                    else body
            except LS.SpicyError:
                body = None

        have = LS.quality(body) if body else "none"
        ahead = LS.ahead_of("spicy", have, order) if "spicy" in want else []
        liked = rule.likes(body)

        if liked:
            ahead = []

        if (have != "syllable" or ahead or (rule.pick and not liked)) and not (mine or (pick == "spicy" and body)):
            better = LS.fallback(tid, meta, have, enabled=want, order=order, ahead=ahead,
                                 local=body, people=rule, alive=lambda: not self.stop)

            if better is not None:
                whose = str(better.get("_alone") or better.get("_source") or "")
                merged = (LS.graft_syllables(body, better)
                          if whose == "netease" and graft and _above(order, "spicy", "netease") else None)
                body = merged if merged is not None else better

        if not body:
            return None

        said = SL.payload(body) or {}
        src = str(said.get("_source") or "spicy")
        body = self._shaped(body)

        if clean:
            try:
                body = LS.uncensor(body, tid, meta, enabled=want)
            except Exception:                            # noqa: BLE001
                pass

        return body, src

    @staticmethod
    def _picked(tid: str, meta: dict, name: str):
        """The source picked for this song on its Song page, asked alone; None when it has nothing
        now, and the usual walk decides."""
        fn = dict(LS.PROVIDERS).get(name)

        if fn is None:
            return None

        try:
            doc = LS._asks(name, lambda: fn(tid, meta), tid)
        except Exception:                                # noqa: BLE001
            return None

        if not isinstance(doc, dict) or LS.quality(doc) == "none":
            return None

        return {**doc, "_source": name}

    def shaped_copy(self, body):
        """Any source's document shaped as the screen would draw it (for comparing sources)."""
        try:
            return self._shaped(body)
        except Exception:                                # noqa: BLE001
            return body

    def _finished(self, tid: str, body, shaped=None):
        """The walk's pick, shaped, uncensored and laid out, each step timed
        for the debug overlay: the last two can go to the network."""
        began = DH.now()
        body = self._shaped(body) if shaped is None else shaped

        DH.TRACE.phase(tid, "shape", began)

        began = DH.now()
        body = self._uncensored(tid, body)

        DH.TRACE.phase(tid, "uncensor", began)
        try:
            lines = SL.timeline(body, split=self.split, threshold=self.threshold)
        except Exception:
            return [], None

        began = DH.now()

        self._duet(tid, lines)
        DH.TRACE.phase(tid, "duet", began)
        return lines, body

    def _fallback(self, tid: str, have: str, ahead=(), local=None):
        """Ask the other sources in order for something better than `have`,
        showing good answers as they land and reporting unreachable sources."""
        meta, no = self._song_meta(), getattr(self._here, "no", None)

        with self._lock:
            want = set(self._sources)
            order = list(self._order)
            rule = getattr(self._here, "rule", None) or self._people

        began = DH.now()

        if getattr(self._here, "quiet", False):     # ahead (_pick_ahead): nothing shown or said
            here = self._here

            report = None

            def alive():
                return not self.stop and not self._busy()

            def note(bad):
                here.flawed = True
        else:
            def alive():
                return self._alive(tid, no)

            def report(doc, _name):
                self._interim(tid, doc, no=no)

            def note(bad):
                self.source_trouble.emit(tid, bad)

        try:
            got = LS.fallback(tid, meta, have, enabled=want, order=order,
                              ahead=ahead, local=local, people=rule,
                              alive=alive, report=report, note=note)
            self._here.chained = True
        except Exception:
            return None
        finally:
            DH.TRACE.phase(tid, "walk", began)

        if not got:
            return None

        doc, name = got
        doc["_source"] = name

        return doc
