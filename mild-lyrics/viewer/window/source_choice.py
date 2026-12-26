"""Which sources are asked and which answer is kept."""

from __future__ import annotations

import threading

from PyQt6.QtCore import QTimer

import local_player as LP
import lyric_sources as LS
from online import discord_presence as DP
from ..defaults import (
    BLEND_KEY, PEOPLE_KEYS, SRC_ATTR, SRC_LABEL, SYNC_SAYS, TROUBLE_USUAL, unreached,
)
from ..song_names import song_key
from ..tuning import mono, TROUBLE_QUIET


class SourceChoice:
    """Which sources are asked and which answer is kept."""

    def src_on(self, name: str) -> bool:
        """Whether a source is switched on."""
        return bool(getattr(self, SRC_ATTR[name], False))

    def sync_entries(self) -> list:
        """Settings ▸ Sources ▸ Syncs, in order: the user's, or the sources' own."""
        return list(self.sync_custom) if self.sync_custom else LS.sync_entries(self.src_order)

    def apply_syncs(self) -> None:
        """Tell the chain which syncs are refused and their order (LS.set_syncs). NetEase's
        word sync, grafted onto Spicy Lyrics' lines, goes with its Syncs entry. The simple
        list keeps the Syncs as they are but does not apply them: the sources' order rules."""
        simple = self.source_list == "simple"

        LS.set_syncs(() if simple else self.sync_off, () if simple else self.sync_custom)

        self.ne_graft = simple or "netease@w" not in self.sync_off

    @staticmethod
    def sync_label(entry: str) -> str:
        name, _, k = entry.partition("@")

        return f"{SRC_LABEL.get(name, name)} · {SYNC_SAYS.get(k, k)}"

    def sync_slot(self, key: str):
        """Which "source@sync" a Syncs row stands for, or None for other rows."""
        if not str(key).startswith("sync_slot"):
            return None

        try:
            return self.sync_entries()[int(key[9:])]
        except (ValueError, IndexError):
            return None

    def apply_bases(self) -> None:
        """Tell the chain which sources a blend may take its lines from.

        One switched off in Sources is not asked on a blend's behalf either; Spicy Lyrics' copy
        of Apple's document still counts where the player already holds it. See LS.set_bases.
        """
        LS.set_bases((n for n, attr in LS.BASE_KEY.items()
                      if getattr(self, attr, True)),
                     (part for part, name in LS.PROVIDER_SRC.items() if not self.src_on(name)))

        fetcher = getattr(self, "fetcher", None)        # (not made yet at the start)

        if fetcher is not None:
            fetcher.use_sources(self.sources(), self.source_order())

    def warm_spicy(self) -> None:
        """Spicy Lyrics' pass fetched ahead of the first song."""
        if self.src_on("spicy") and not self.held():
            threading.Thread(target=LS.spicy_warm, name="spicy-pass", daemon=True).start()

    def source_syncs(self, name: str) -> set:
        """A source's entries in the Syncs that are on unless switched off by hand."""
        return {e for e in LS.sync_entries(self.src_order)
                if e.partition("@")[0] == name and e not in LS.SYNC_START_OFF}

    def switch_source(self, name: str, on: bool) -> None:
        """A whole source on or off. With the extended list its Syncs are the switches, so they
        go with it, and one that already has some on keeps them."""
        if self.source_list == "extended":
            own = self.source_syncs(name)

            if not on:
                self.sync_off |= {e for e in self.sync_entries() if e.partition("@")[0] == name}
            elif own <= self.sync_off:
                self.sync_off -= own

        setattr(self, SRC_ATTR[name], on)
        self.apply_bases()
        self.apply_syncs()

    def blend_on(self, name: str) -> bool:
        """Whether a blend is switched on. Its donors still have to be too,
        though Apple Music, whose lines it may take, does not."""
        return bool(getattr(self, BLEND_KEY[name], False))

    def roster(self) -> LS.Roster:
        """Whose syncs to refuse and prefer, built fresh as an LS.Roster."""
        return LS.Roster(self.people_skip, self.people_pick)

    def this_sync_by(self) -> dict | None:
        """Whoever timed the document on screen, as a roster entry, or None.

        The MAKER, where the document names one, and the uploader only where
        it does not -- the same person LS.makers_of judges a refusal by, so
        refusing from under a lyric refuses exactly whom the walk will check.
        """
        return next(iter(LS.person_list(LS.makers_of(self.body))), None)

    def on_people(self, key: str, who) -> bool:
        """Whether that person is already on one of the two lists."""
        return any(LS.answers_to(p, who) for p in getattr(self, key))

    def judge_sync(self, prefer: bool) -> None:
        """Refuse or prefer whoever timed the document on screen, carrying
        their id; pressing again takes them off."""
        who = self.this_sync_by()

        if not who or not (who.get("name") or who.get("id")):
            self.toast("this document does not say who timed it")
            return

        key = "people_pick" if prefer else "people_skip"
        got = [p for p in getattr(self, key) if not LS.answers_to(p, who)]

        if len(got) == len(getattr(self, key)):
            got.append(who)

        self.set_people(key, got)

    def judge_label(self) -> str:
        """What the button inside the two list boxes says right now.

        A button in a box that is being TYPED IN answers to what is in the
        box, not to what is saved -- press it, see the name arrive in the
        line, press it again and see it go. So it reads off the field.
        """
        who = self.this_sync_by()
        name = str((who or {}).get("name") or "").strip()

        if not who or not name:
            return ""

        listed = any(LS.same_person(p, who)
                     for p in LS.person_list(self.edit_text))

        if listed:
            return f"Remove {name}"

        return ("Prefer this sync" if self.edit_mode == "people_pick"
                else "Refuse this sync")

    def judge_into_edit(self) -> None:
        """This sync's maker into the line being typed, or out again; ids ride
        in `edit_ids`."""
        who = self.this_sync_by()
        name = str((who or {}).get("name") or "").strip()

        if not who or not name:
            self.toast("this document does not say who timed it")
            return

        was = LS.person_list(self.edit_text)
        got = [p for p in was if not LS.same_person(p, who)]

        if len(got) == len(was):
            got.append(who)

            self.edit_ids = [p for p in self.edit_ids
                             if not LS.same_person(p, who)] + [who]

        self.edit_text = ", ".join(LS.name_list(got))
        self.edit_pristine = False

        self.said_clipped(self.edit_field)

    def set_people(self, key: str, names, knew=()) -> None:
        """Write one of the two person lists and re-walk now, carrying known
        ids onto the typed list (LS.with_ids)."""
        setattr(self, key, LS.with_ids(names, list(knew) + list(getattr(self, key))))

        other = "people_pick" if key == "people_skip" else "people_skip"
        keep = [p for p in getattr(self, other)
                if not any(LS.same_person(p, q) for q in getattr(self, key))]

        setattr(self, other, keep)

        held = getattr(self, key)
        got = LS.name_list(held)
        word = "refusing" if key == "people_skip" else "preferring"

        self.toast(f"{word} {', '.join(got)}" if got
                   else f"{word} {len(held)} unnamed" if held
                   else f"{word} nobody" if key == "people_skip"
                   else "no preferred names left")
        if self.clock.tid:
            self.reset_track("Reloading…", keep=True)

    def on_people_met(self, tid: str, met: dict) -> None:
        """Give typed entries the id of whoever a playing song's walk met under
        that name; ids already held get the current display name."""
        if tid != self.clock.tid:
            return

        shown = LS.credits_of(self.body) if self.body else []
        bound = []

        for key in PEOPLE_KEYS:
            was, out = getattr(self, key), []

            for p in was:
                seen = list((met.get((key, LS.match_key(p))) or {}).values())

                if not seen:
                    out.append(p)
                elif p["id"]:
                    name = seen[0]["name"]

                    if not name or (self.editing and self.edit_mode == key):
                        name = p["name"]

                    out.append({"name": name, "id": p["id"]})
                else:
                    if len(seen) > 1:
                        seen = [s for s in seen
                                if any(LS.same_person(s, c) for c in shown)]

                    if len(seen) == 1:
                        out.append({"name": p["name"], "id": seen[0]["id"]})
                        bound.append(p["name"])
                    else:
                        out.append(p)

            if out != was:
                setattr(self, key, LS.person_list(out))

        if bound:
            self.toast(f"{', '.join(bound)}: now matched by account, not name")

    def sources(self) -> set:
        """Fallback providers that are switched on."""
        return set(self.source_order())

    def source_order(self) -> list:
        """The providers in source-ranking order, each blend just above the
        highest-ranked source it borrows from."""
        return LS.provider_order(self.src_order, self.src_on, self.blend_on)

    def fetch_ahead_scan(self) -> None:
        """Look the next few queued tracks up before they are reached; the list
        is replaced each scan."""
        want = self.local_ahead()

        for item in [] if want else (self.queue_items or [])[:self.ahead_now()]:
            uri = str(item.get("uri") or "")

            if item.get("_plugin") and item.get("name"):    # read under song_key, as _plugin_reading has it
                want.append((song_key(item["name"], item.get("sub") or ""), {
                    "title": item["name"], "artist": item.get("sub") or "",
                    "album": item.get("album") or "", "length": float(item.get("ms") or 0) / 1000.0}))
                continue

            if not uri.startswith("spotify:track:"):
                continue

            want.append((uri.rsplit(":", 1)[-1], {
                "title": item.get("name") or "", "artist": item.get("sub") or "",
                "album": item.get("album") or "",
                "length": float(item.get("ms") or 0) / 1000.0}))

        kept = self.ahead_meta

        if len(kept) > 64:
            kept = {}

        kept.update({tid: dict(meta) for tid, meta in want})   # merged: an answer may land after a rescan

        self.ahead_meta = kept

        self.fetcher.request_ahead(want, self.sources(), self.source_order(),
                                   self.roster())
        self.covers_ahead()
        self.motion_ahead()

    def local_ahead(self, n: int | None = None) -> list:
        """Mild Lyrics' own player's next songs (`n`, or as many as are fetched ahead), as fetch_ahead_scan's rows: under the id each
        will be read by when it plays (LocalPlayer.reading), its Spotify id beside a name key.
        [] while the local player is not the one playing."""
        lp, home = getattr(self, "local_player", None), self._home

        if lp is None or home is None or not (lp.active and lp.current is not None):    # LocalOverlay.mine
            return []

        rows = []

        for t in lp.queue[lp.idx + 1:lp.idx + 1 + (self.ahead_now() if n is None else n)]:
            t = lp.seen(t)                                # as an identified file will be read
            title, artist = t.get("title", ""), t.get("artist", "")

            if not title:
                continue

            key = LP._key(title, artist)
            read = home.resolver.spotify_of(t) or ""      # as reading() has it
            sid = read or LS.spotify_id_known(key) or ""
            tid = (read or key) if t.get("stream") else (t.get("tid") or key)
            meta = {"title": title, "artist": artist, "album": t.get("album", ""),
                    "length": float(t.get("ms") or 0) / 1000.0, **({"path": t["path"]} if t.get("path") else {})}

            if sid and sid != tid:
                meta["_spotify"] = sid

            rows.append((tid, meta))

        return rows

    def ahead_soon(self) -> None:
        """fetch_ahead_scan, once, a moment after the local queue or a found id changes."""
        if self._ahead_timer is None:
            self._ahead_timer = QTimer(self, singleShot=True, interval=600, timeout=self.fetch_ahead_scan)

        self._ahead_timer.start()

    @staticmethod
    def _record_by(item: dict) -> str:
        """The first artist of a queue row's album, else of the song, as record_artist has it for
        the song playing."""
        return (str(item.get("album_artist") or "").split(",")[0].strip()
                or str(item.get("sub") or "").split(",")[0].strip())

    def motion_ahead(self) -> None:
        """Memory use "more": decode the next queued album's animation while
        this track plays, so it starts with the track rather than after it.
        Keyed as the poll keys the playing album (record artist first)."""
        n = min(self.ahead_now(), self.motion.ahead_max)

        if not (self.motion_wanted() and n > 0):
            return

        cap = self.motion_cap()
        albums = []

        for item in self.queue_items or []:
            if not str(item.get("uri") or "").startswith("spotify:track:"):
                continue

            title, album = item.get("name") or "", item.get("album") or ""
            by = self._record_by(item)
            key = f"{by}|{album or title}"

            if by and (album or title) and key != self.motion_key:
                if key not in [a[0] for a in albums]:
                    albums.append((key, by, album, title))

            if len(albums) >= n:
                break

        for key, by, album, title in albums:
            self.motion.want_ahead(key, by, album, title, cap)

    def covers_ahead(self) -> None:
        """Make the Discord card's animated cover for the next queued tracks
        (DP.AHEAD_TRACKS), so GIF_SETTLE has passed when they play."""
        if not (self.discord and self.discord_cover and self.discord_motion and self.our_server):
            return

        n = min(self.ahead_now(), DP.AHEAD_TRACKS)
        tracks = [it for it in (self.queue_items or [])
                  if str(it.get("uri") or "").startswith("spotify:track:")]

        for item in tracks[:n]:
            title, album = item.get("name") or "", item.get("album") or ""
            by = self._record_by(item)

            if by and (album or title):
                self.covers.want(f"{by}|{album or title}", by, album, title,
                                 ahead=True)

    def on_source_trouble(self, tid: str, bad) -> None:
        """A source that could not be reached, toasted once per source per
        hour, only for the track on screen."""
        if tid != self.clock.tid:
            return

        fault = LS.spicy_fault()

        if fault is not None and any(n == "spicy" for n, _w in bad or ()):
            # Refused, not unreachable: say so.
            bad = [(n, w) for n, w in bad if n != "spicy"]
            lead = "Spicy Lyrics refused" if fault.status else "Spicy Lyrics"

            self.say_trouble(f"{lead}: {fault}", plain=True)

        said = unreached([(n, w) for n, w in bad or ()
                          if (LS.PROVIDER_SRC.get(n, n), w) not in TROUBLE_USUAL])

        if said:
            self.say_trouble(said)

    def say_trouble(self, said: str, plain: bool = False) -> None:
        """One source-trouble toast, said at most once an hour."""
        now = mono()
        self._trouble_said = {k: v for k, v in self._trouble_said.items()
                              if now - v < TROUBLE_QUIET}

        if said in self._trouble_said:
            return

        self._trouble_said[said] = now

        self.toast(said if plain else f"could not reach {said}")

    def searched(self) -> bool:
        """Whether the chain has finished looking for this song and found none
        (`done`), so the screen stops re-asking."""
        return bool(self.clock.tid) and self.fetcher.done == self.clock.tid

    def fetch_meta(self) -> dict:
        """What the name-based providers need: the recording's length from a
        catalogue where known, else the player's."""
        m = self.clock.meta
        heard = {"isrc": m["isrc"], "isrcs": [m["isrc"]]} if m.get("heard") and m.get("isrc") else {}

        return {"title": m.get("title", ""), "artist": self.artist(),
                "album": m.get("album", ""),
                "length": self.card_len.get(self.clock.tid or "",
                                            m.get("length", 0.0)),
                "explicit": m.get("explicit"), **heard, **({"path": m["path"]} if m.get("path") else {})}
