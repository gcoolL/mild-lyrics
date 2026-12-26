"""What this device tells the others about what plays here, and the commands it takes."""

from __future__ import annotations

import json
import time

from PyQt6.QtCore import QTimer

from online import listen_along as LN
from sound import sound_quality as SQ
from .wire import (
    CUT, doc_meta, DRIFT, IDLE_TAKE, JUMP, KEEP_ALIVE, note, pack_text, ROWS, same_credits,
    SEND_GAP, song_key, song_row, STALE, wall,
)


class Playing:
    """What this device tells the others about what plays here, and the commands it takes."""

    # ------------------------------------------------------------ playing here
    def _own(self) -> tuple | None:
        """(track, local player) when Mild Lyrics' own player is the one followed and has a song."""
        lp = getattr(self.v, "local_player", None)
        io = getattr(self.v.clock, "io", None)

        if lp is None or not getattr(io, "mine", lambda: False)():
            return None

        t = lp.current

        if not t:
            return None

        return (lp.seen(t) if not t.get("stream") and hasattr(lp, "seen") else t), lp

    def _rows_here(self, lp, n: int = ROWS) -> list[dict]:
        out = []

        for t in lp.queue[lp.idx + 1:lp.idx + 1 + n]:
            auto = bool(t.get("_auto"))
            t = lp.seen(t) if not t.get("stream") and hasattr(lp, "seen") else t
            row = self._row_of(t)

            if auto:
                row["au"] = 1               # autoplay's, not chosen by hand: it stays so where it goes

            out.append(row)

        return out

    def _row_of(self, t: dict) -> dict:
        row = song_row(t)
        path = t.get("path")

        if t.get("lan") and str(path or "").startswith("http://"):
            row["url"] = path               # the first device's own link, not one more hop through here

            if t.get("q"):
                row["q"] = dict(t["q"])

            return row

        if path and not t.get("stream") and not row.get("isrc") and not row.get("yt"):
            url = self._serve(path)

            if url:
                row["url"] = url

        if row.get("url"):
            q = t.get("q") or SQ.read(str(path))

            if q:                           # the file's sound quality: the other side can't open the file
                row["q"] = {k: v for k, v in q.items() if k in ("codec", "kbps", "rate", "bits")}

        return row

    def _serve(self, path: str) -> str:
        """A local file, for a device on this network that has no copy: cast.py's server."""
        try:
            from online import cast as CA

            if self._files is None:
                peer = next((p.addr for p in (self.lan.peers.values() if self.lan else []) if p.up), "")
                self._files = CA.Lan(CA.lan_ip(peer or "192.168.0.1"))
                self._files.KEEP = 300      # a whole handed queue's files, not casting's newest four

            return self._files.url_for(path)
        except Exception:                                    # noqa: BLE001
            return ""

    def _key_of(self, t: dict) -> str:
        return song_key(str(t.get("title") or ""), str(t.get("artist") or ""))

    def _my_state(self) -> dict | None:
        own = self._own()

        if own is None:
            return None

        t, lp = own
        st = self.v.plugin_state()
        row = song_row(t)
        early = self._before_id(t, lp)

        if early is not None:
            st = {**early, "volume": st.get("volume")}

        tid = str(st.get("tid") or "")

        if not tid:
            return None

        # The song as the window has it -- the version it identified (its card, its Spotify id), which
        # is what its lyrics were found for -- not the queue row's own words, which can name another
        # version. `k` is the window's id for it, the same one the lyrics are sent under.
        card = self._card_is(t, st)
        sp = str((st.get("spotify") or st.get("spotify_match") if card else "") or row.get("sp") or "")
        out = {"t": "st", "k": tid, "title": str((st.get("title") if card else "") or row["t"])[:CUT],
               "artist": str((st.get("artist") if card else "") or row["a"])[:CUT],
               "album": str((st.get("album") if card else "") or row["l"])[:CUT],
               "len": round(float(st.get("length") or row["len"] or 0.0), 2),
               "pos": round(float(st.get("pos") or 0.0), 3), "at": round(wall(), 3),
               "playing": bool(st.get("playing")), "since": round(self.since, 3),
               "n": self.store.name, "k2": "pc"}

        for k in ("yt", "isrc", "art"):
            if row.get(k):
                out[k] = row[k]

        if sp:
            out["sp"] = sp

        art = str(st.get("art") or "")

        if art.startswith("https://") and len(art) <= 300:
            out["art"] = art

        if isinstance(st.get("volume"), (int, float)):
            out["vol"] = round(float(st["volume"]), 3)

        fx = self._fx_here()

        if fx is not None:
            out["fx"] = fx

        lk = self._lyrics_key() if early is None else ""     # (the window may still be on the song before)

        if lk:
            out["lk"] = lk

        if early is not None:
            out["ld"] = 1

        out["qk"] = self._queue_key(lp)

        return out

    def _before_id(self, t: dict, lp) -> dict | None:
        """The song's state under its name while the player gives it no id yet (its link is looked for),
        or None: unsent, the others stayed on the song before until this one sounded."""
        r = lp.reading() if hasattr(lp, "reading") else None

        if r is None or r.get("tid") or not t.get("title"):
            return None

        return {"tid": self._key_of(t), "pos": r.get("pos"), "playing": r.get("status") == "Playing"}

    def _fx_here(self) -> dict | None:
        """This device's Stereo Enhancer for the others: on, and the preset's name."""
        try:
            fx = self.v.homep().fx

            return {"on": bool(self.v.fx_on), "p": fx.preset_name()[:60]}
        except Exception:                                    # noqa: BLE001  (no home page yet)
            return None

    def _fx_set(self, on: bool, preset: str = "") -> None:
        """Another device switched this one's enhancer (and maybe picked a preset of this one's)."""
        try:
            fx = self.v.homep().fx
        except Exception:                                    # noqa: BLE001
            return

        if on and preset:
            fx.use_preset(preset)           # one this device has; another name changes nothing

        if bool(self.v.fx_on) != on:
            fx.toggle(on)

    @staticmethod
    def _card_is(t: dict, st: dict) -> bool:
        """Whether the window's card for the song playing names this very version of the track:
        the same people credited (a guest's single is another version)."""
        title, artist = str(st.get("title") or ""), str(st.get("artist") or "")

        return bool(title) and same_credits(t, title, artist)

    def _lyrics_key(self) -> str:
        body = getattr(self.v, "body", None)
        origin = getattr(self.v, "_origin", None)
        tid = self.v.clock.tid or ""

        if body is None or not origin or origin[0] != tid:
            return ""           # what is on screen is still the last song's

        if body is not self._lk_body:           # held, not its id(): a freed body's address comes back at once
            self._lk_body, self._lk_n = body, self._lk_n + 1

        return f"{tid}:{self._lk_n:x}"

    def _queue_key(self, lp) -> str:
        ids = [self._key_of(t) for t in lp.queue[lp.idx + 1:lp.idx + 1 + ROWS]]

        return f"{len(lp.queue)}:{lp.idx}:{hash(tuple(ids)) & 0xffffffff:x}"

    def tick(self) -> None:
        try:
            self._tick_once()
        except Exception as e:                               # noqa: BLE001
            note("connect-tick-error", why=f"{type(e).__name__}: {e}")

    def _tick_once(self) -> None:
        if self._hand is not None:
            self._hand_wait()

        if self._handing is not None:
            self._hand_check()

        if (self.active not in ("", self.store.me) and self._handing is None
                and time.monotonic() - self._active_heard > STALE):
            note("connect-active-stale", dev=self.active)
            self._active_gone(self.active)
            self.changed.emit()

        own = self._own()
        playing = bool(own and own[1].playing())

        if self.active != self._active_seen:
            self._active_seen, self._idle_at = self.active, 0.0

        if self.active in ("", self.store.me) or (self.state or {}).get("playing"):
            self._idle_at = 0.0
        elif not self._idle_at:
            self._idle_at = time.monotonic()

        if playing and self.active != self.store.me and (not self._was_playing or self._other_idle()):
            self._claim()                # started here, or plays here while the other is idle: ours now

        self._was_playing = playing

        if self.devices and any(i.get("via") for i in self.devices.values()):
            self._send_offsets()        # whoever plays: a song tuned here plays in time there

        if self.active != self.store.me:
            if self.state is not None and self.active and self.v.clock.tid \
                    and self.lyrics and self.lyrics.get("lines") \
                    and self.v.clock.tid == self.remote_tid() and self.v.body is not self.lyrics["body"]:
                self.v.on_lyrics(self.v.clock.tid, self.lyrics["lines"], self.lyrics["body"], force=True)

            return

        if not self.devices or not any(i.get("via") for i in self.devices.values()):
            return

        st = self._my_state()

        if st is None:
            return

        now = time.monotonic()
        last = self._sent
        changed = last is None or any(st.get(k) != last.get(k) for k in
                                      ("k", "playing", "vol", "lk", "qk", "since", "title", "fx", "ld"))

        if not changed and last is not None and st["playing"]:
            expect = last["pos"] + (st["at"] - last["at"])
            changed = abs(expect - st["pos"]) > DRIFT
        elif not changed and last is not None:
            changed = abs(st["pos"] - last["pos"]) > JUMP

        # Again every KEEP_ALIVE on every route: the others let a silent player go after STALE.
        if changed and now - self._sent_at >= SEND_GAP or now - self._sent_at > KEEP_ALIVE:
            self._broadcast(st)

            self._sent, self._sent_at = st, now

        if st.get("lk") and st["lk"] != self._lk_sent:
            self._send_lyrics(st)

        if st.get("qk") != self._qk_sent and own is not None:
            self._qk_sent = st["qk"]

            self._broadcast({"t": "que", "k": st["qk"], "rows": self._rows_here(own[1])})

    def _send_offsets(self) -> None:
        """The track offsets (the window's `offsets`, hand corrections by
        `tid`, `tid@origin`, `tid#upload`), whole, to every device: on joining
        and on each change, so a song tuned here plays in time on a phone."""
        offs = getattr(self.v, "offsets", None)

        if not isinstance(offs, dict):
            return

        try:
            sig = (len(offs), hash(frozenset(offs.items())))
        except TypeError:
            return

        if sig == self._ok_sent:
            return

        self._ok_sent = sig
        body = {str(k): round(float(v), 3) for k, v in offs.items()
                if isinstance(v, (int, float))}

        self._broadcast({"t": "offs", "z": pack_text(json.dumps(body, separators=(",", ":"),
                                                                ensure_ascii=False))})

    def _send_lyrics(self, st: dict) -> None:
        self._lk_sent = st["lk"]
        body = getattr(self.v, "body", None)

        try:
            import lyric_doc as SPY

            ttml = SPY.render_ttml(body, background=True) if body is not None else ""
        except Exception:                                    # noqa: BLE001
            ttml = ""

        src = ""

        try:
            src = self.v.source_name(__import__("lyric_doc").payload(body)) if body is not None else ""
        except Exception:                                    # noqa: BLE001
            pass

        self._broadcast({"t": "lyr", "k": st["k"], "z": pack_text(ttml), "src": src, "meta": doc_meta(body)})

    def _other_idle(self) -> bool:
        """Nobody plays, or the device said to play has been paused a while (a stand-down's pause
        lands within it). Without this a song that played on here through a missed claim was never
        sent: each side waited for the other."""
        if not self.active:
            return True

        st = self.state or {}

        return not st.get("playing") and bool(self._idle_at) and time.monotonic() - self._idle_at > IDLE_TAKE

    def _claim(self) -> None:
        note("connect-claim", was=self.active)
        if self.active and self.active != self.store.me:
            self._leave_remote()

        self.active, self.since = self.store.me, wall()
        self._sent, self._lk_sent, self._qk_sent = None, "", ""

        self.changed.emit()

    def _stand_down(self) -> None:
        """Another device plays now: pause here (Spotify's rule)."""
        own = self._own()

        if own is not None and own[1].playing():
            own[1].pause()

        # As if still playing: the player's reading says so until the pause lands, and a start seen
        # in that moment took the playing straight back. Only a new start here claims.
        self._was_playing = True
        self._sent = None

    # ------------------------------------------------------------ commands
    def _command_unseen(self, c: str, x: float | None) -> None:
        """A press for the own player's paused song while this window follows another player. The other
        device still shows that song, and its skip went to Spotify here (2026-12-25)."""
        lp = getattr(self.v, "local_player", None)

        if lp is None or not lp.current or c in ("pause", "jump"):     # nothing of ours, or nothing to do
            note("connect-command-dropped", c=c)
            return

        if c == "seek" and x is not None:
            lp.tell("seek", max(0.0, x))
        elif c == "vol" and x is not None:
            lp.tell("volume", max(0.0, min(1.0, x)))
        elif c in ("toggle", "play", "next", "prev"):
            lp.active = True                # it plays now, so it is followed again

            lp.tell({"next": "Next", "prev": "Previous"}.get(c, "PlayPause"))

    def _command(self, d: str, m: dict) -> None:
        # Taken unless another device is known to play: after a restart this one may not know yet that
        # it plays, and the other's presses were dropped (skip and previous "did nothing").
        if self.active not in ("", self.store.me):
            return

        n = m.get("n")

        if n in self._seen_cmd:
            return

        self._seen_cmd.append(n)

        c, x = m.get("c"), LN.number(m.get("x"), None)
        num = x is not None

        if c in ("toggle", "play", "pause", "next", "prev", "seek", "vol", "jump") and self._own() is None:
            self._command_unseen(c, x)      # the window follows another player (Spotify): never that one's
        elif c == "toggle":
            self.v.plugin_control("PlayPause")
        elif c in ("play", "pause"):
            own = self._own()

            if own is not None and own[1].playing() != (c == "play"):
                self.v.plugin_control("PlayPause")
        elif c == "next":
            self.v.plugin_control("Next")
        elif c == "prev":
            self.v.plugin_control("Previous")
        elif c == "seek" and num:
            self.v.plugin_control("seek", max(0.0, x))
        elif c == "vol" and num:
            self.v.plugin_control("volume", max(0.0, min(1.0, x)))
        elif c == "jump" and num and m.get("k") == self._qk_sent:
            own = self._own()

            if own is not None:
                own[1].jump(own[1].idx + 1 + int(x))
        elif c == "rows" and isinstance(m.get("rows"), list):
            self._play_rows(m["rows"], 0.0, True)
        elif c == "fx" and num:
            self._fx_set(bool(x), m.get("p") if isinstance(m.get("p"), str) else "")

        self._sent = None

        QTimer.singleShot(300, self.tick)
