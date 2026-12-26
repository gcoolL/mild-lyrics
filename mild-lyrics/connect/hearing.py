"""What the other devices say, and the player on one of them shown here."""

from __future__ import annotations

import re
import secrets
import time

from online import listen_along as LN
from .wire import note, ROWS, song_key, unpack_text, wall


class Hearing:
    """What the other devices say, and the player on one of them shown here."""

    # ------------------------------------------------------------ peers
    def _peers_changed(self) -> None:
        lan = set(self.lan.linked()) if self.lan is not None else set()

        for d, p in (self.lan.peers.items() if self.lan is not None else []):
            if p.up:
                if (self.devices.get(d) or {}).get("via") != "lan" and self.active == self.store.me:
                    self._sent, self._lk_sent, self._qk_sent = None, "", ""   # it hears all of it

                if (self.devices.get(d) or {}).get("via") != "lan":
                    self._ok_sent = None        # it hears our track offsets

                self._saw(d, p.name, p.kind, "lan", p.offset)

        for d, info in self.devices.items():
            if info.get("via") == "lan" and d not in lan:
                cloud_seen = self.cloud is not None and time.monotonic() - self.cloud.heard.get(d, -1e9) < 90
                info["via"] = "cloud" if cloud_seen else ""

                if not info["via"] and d == self.active:
                    self._active_gone(d)

        self.changed.emit()

    def _saw(self, d: str, name: str, kind: str, via: str, off: float | None = None) -> None:
        info = self.devices.setdefault(d, {})

        if via == "lan" or info.get("via") != "lan":
            info["via"] = via

        if name:
            info["name"] = name

        if kind:
            info["kind"] = kind

        if off is not None and (via == "lan" or info.get("via") == via):
            info["off"] = off

        info["seen"] = time.monotonic()
        k = self.store.known.get(d)

        if k is None or (name and k.get("name") != name):
            self.store.known[d] = {"name": name or (k or {}).get("name", ""), "kind": kind or (k or {}).get("kind", "")}

            self.store.save()

    def _hello_cloud(self) -> None:
        if self.cloud is not None:
            self.cloud.send({"t": "hi", "n": self.store.name, "k": "pc", "w": round(wall(), 3)})

    def _via(self, d: str) -> str:
        if self.lan is not None and d in self.lan.linked():
            return "lan"

        # Not on the network this moment (a Wi-Fi link drops now and then): every device of ours is in
        # the Worker's room too, so a message for it goes there rather than nowhere.
        return "cloud" if self.cloud is not None and self.cloud.up else ""

    def _send(self, d: str, obj: dict) -> bool:
        obj = {**obj, "to": d, "w": round(wall(), 3)}
        via = self._via(d)

        if via == "lan":
            return self.lan.send(d, obj)

        if via == "cloud":
            return self.cloud.send(obj)

        return False

    def _broadcast(self, obj: dict) -> None:
        obj = {**obj, "w": round(wall(), 3)}
        far = False

        for d in list(self.devices):
            via = self._via(d)

            if via == "lan":
                self.lan.send(d, obj)
            elif via == "cloud":
                far = True

        if far or (obj.get("t") == "st" and self.cloud is not None and self.cloud.up
                   and not self.devices):
            if self.cloud is not None and self.cloud.up:
                self.cloud.send(obj)

    # ------------------------------------------------------------ hearing
    def _got(self, d: str, m: dict, via: str) -> None:
        if m.get("to") not in (None, self.store.me):
            return

        t = m.get("t")
        off = m.pop("_off", None)

        if via == "lan" and self.lan is not None and d in self.lan.peers:
            off = self.lan.peers[d].offset

        if t == "hi":
            self._saw(d, str(m.get("n") or ""), str(m.get("k") or ""), via, off)
        else:
            self._saw(d, str(m.get("n") or "") if t == "st" else "", "", via, off)

        if t == "hi":
            if via == "cloud":
                if not m.get("re"):     # answer once, so it learns our name
                    self.cloud.send({"t": "hi", "n": self.store.name, "k": "pc", "re": 1,
                                     "w": round(wall(), 3)})

            if self.active == self.store.me:
                self._sent = None       # it hears our state at the next tick
                self._lk_sent = self._qk_sent = ""

            self._ok_sent = None        # and our track offsets

            self.changed.emit()
        elif t == "bye":
            info = self.devices.get(d)

            if info is not None and via == (info.get("via") or via):
                info["via"] = ""

            if d == self.active:
                self._active_gone(d)

            self.changed.emit()
        elif t == "st":
            self._their_state(d, m)
        elif t == "lyr":
            self._their_lyrics(d, m)
        elif t == "que":
            if d == self.active and isinstance(m.get("rows"), list):
                self.queue_rows = [{**r, "len": LN.number(r.get("len"))} for r in m["rows"][:ROWS]
                                   if isinstance(r, dict)]
                self.queue_key = str(m.get("k") or "")

                self.changed.emit()
        elif t == "cmd":
            self._command(d, m)
        elif t == "hand":
            if m.get("n"):
                self._send(d, {"t": "got", "n": m["n"]})     # at once: the sender stops waiting

            self._handed(d, m)
        elif t == "got":
            if self._handing is not None and self._handing[0] == d and self._handing[1] == m.get("n"):
                self._handing = None
                self._active_heard = time.monotonic()    # its first state is on the way
        elif t == "key":
            self._move_to(d, m.get("z"))
        elif t == "take":
            to = str(m.get("x") or d)

            if self.active == self.store.me:
                self.hand_to(to)

    def _their_state(self, d: str, m: dict) -> None:
        since = LN.number(m.get("since"), None)

        if since is None:
            return

        m.update((k, LN.number(m.get(k))) for k in ("pos", "at", "len"))

        off = (self.devices.get(d) or {}).get("off") or 0.0
        since_here = since - off

        if self.active == self.store.me and since_here < self.since:
            self._sent = None           # we took over after it did: it hears so at the next tick

            return

        if self.active != d:
            note("connect-active", dev=d, was=self.active)

        if self.active == self.store.me:
            self._stand_down()

        self.active, self.since = d, since_here
        self._active_heard = time.monotonic()

        if self._handing is not None and self._handing[0] == d:
            self._handing = None                # it plays: the hand-off landed (an older build sends no "got")

        m["_mono"] = time.monotonic()
        m["_off"] = off
        old = self.state
        self.state = m

        if old is None or (old.get("k") != m.get("k")):
            if self.lyrics is not None and self.lyrics.get("k") != m.get("k"):
                self.lyrics = None

        self._cover_wanted(d, m)

        started = bool(m.get("playing")) and (old is None or not old.get("playing") or old.get("k") != m.get("k"))

        self._show_remote(started)
        self.changed.emit()

    def _their_lyrics(self, d: str, m: dict) -> None:
        if d != self.active or not isinstance(m.get("z"), str):
            return

        ttml = unpack_text(m["z"])
        k = str(m.get("k") or "")

        if not ttml:
            self.lyrics = {"k": k, "body": None, "lines": None, "none": True}

            return

        import threading
        import lyric_sources as LS

        def work():
            try:
                body, lines = LS.read_pushed(ttml, self.v.fetcher.split, self.v.fetcher.threshold)
            except Exception:                                # noqa: BLE001
                body, lines = None, None

            meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}

            self._lyrics_done.emit((k, body, lines, meta))

        threading.Thread(target=work, name="connect-lyrics", daemon=True).start()

    def _lyrics_read(self, k: str, body, lines, meta: dict) -> None:
        if self.state is None or self.state.get("k") != k:
            return

        if isinstance(body, dict) and meta:
            # The sender's own document fields (its source, writers, maker): TTML has no room for them.
            import lyric_doc as SPY

            doc = SPY.payload(body)

            for key, val in meta.items():
                if isinstance(key, str) and key not in ("Content", "Lines"):
                    doc[key] = val

        self.lyrics = {"k": k, "body": body, "lines": lines}
        tid = self.v.clock.tid

        if tid and tid == self.remote_tid() and lines:
            self.v.on_lyrics(tid, lines, body, force=True)

    def remote_tid(self) -> str:
        """The window's id for the other device's song: its Spotify id where it sent one (the very
        version, what Spicy Lyrics is asked by), else the name key every player without one gets."""
        st = self.state

        if not st or self.active in ("", self.store.me):
            return ""

        sp = str(st.get("sp") or "")

        if re.fullmatch(r"[A-Za-z0-9]{22}", sp) and not re.fullmatch(r"[0-9a-f]{22}", sp):
            return sp

        return song_key(st.get("title") or "", st.get("artist") or "")

    def transport_reading(self, want_volume: bool) -> dict | None:
        """The playing device as the window's transport reads a player (LocalOverlay, when pinned)."""
        r = self.reading()

        if r is None:
            return None

        # "ld": its link is still looked for there, and its id may change once it is found. No id
        # until then, as the own player's reading: the name and cover show, the lyrics load once.
        tid = None if (self.state or {}).get("ld") else self.remote_tid()

        return {"tid": tid, "status": "Playing" if r["playing"] else "Paused",
                "pos": r["pos"], "at": r["at"], "volume": r["volume"] if want_volume else None,
                "who": self.WHO, "grain": 0.0, "clocked": r["playing"], "kind": "music", "source": "connect",
                "meta": {"title": r["title"], "artist": r["artist"], "album": r["album"],
                         "album_artist": "", "art": r["art"], "length": r["length"], "url": ""}}

    def lyrics_for(self, tid: str):
        """(body, lines) the playing device sent for this song, when the window follows it."""
        lz = self.lyrics

        if lz and lz.get("lines") and tid and tid == self.remote_tid():
            return lz["body"], lz["lines"]

        return None

    def _active_gone(self, d: str) -> None:
        if self.active == d:
            note("connect-active-gone", dev=d)

            self.active = ""

            self._leave_remote()

    # ------------------------------------------------------------ the remote player here
    WHO = "plugin:connect"

    def reading(self) -> dict | None:
        """The playing device, as plugins.players() hears a plugin's player."""
        st = self.state

        if not st or self.active in ("", self.store.me) or not self.on():
            return None

        if not (self.devices.get(self.active) or {}).get("via"):
            return None

        playing = bool(st.get("playing"))
        off = st.get("_off") or 0.0
        at_wall = (st.get("at") or 0.0) - off
        pos = st.get("pos") or 0.0

        if playing:
            pos += max(0.0, wall() - at_wall)

        length = st.get("len") or 0.0

        if length:
            pos = min(pos, length)

        rows = tuple({"title": r.get("t", ""), "artist": r.get("a", ""), "album": r.get("l", ""),
                      "length": r.get("len") or 0.0, "url": "", "art": r.get("art", ""),
                      "auto": bool(r.get("au"))}
                     for r in self.queue_rows)
        fx = st.get("fx") if isinstance(st.get("fx"), dict) else None

        return {"title": str(st.get("title") or ""), "artist": str(st.get("artist") or ""),
                "fx": fx,                                       # the playing device's Stereo Enhancer
                "album": str(st.get("album") or ""), "album_artist": "",
                "art": self._cover_of(st), "url": "", "length": length, "pos": pos,
                "playing": playing, "volume": self._vol_there(st),
                "app": f"Mild Lyrics on {self.name_of(self.active)}", "path": "", "mt": 0.0,
                "identify": False, "queue": rows, "at": time.perf_counter()}

    def command(self, name: str, value=None) -> None:
        """The window's PlayPause/Next/Previous/seek/volume, for the playing device."""
        if self.active in ("", self.store.me):
            raise RuntimeError("nothing plays on another device")

        c = {"PlayPause": "toggle", "Next": "next", "Previous": "prev",
             "seek": "seek", "volume": "vol", "fx": "fx"}.get(name)

        if c is None:
            return

        msg = {"t": "cmd", "c": c, "n": secrets.token_hex(6)}

        if c == "fx":                   # value: True/False (on, off), or a preset's name (on, with it)
            if isinstance(value, str):
                msg["p"] = value[:60]
                value = 1.0

            value = 1.0 if value else 0.0

        if value is not None:
            msg["x"] = float(value)

        if c == "vol" and value is not None:
            self._vol_sent = (self.active, float(value), time.monotonic())

        self._send(self.active, msg)

    VOL_HOLD = 3.0              # s a volume set there from here is shown, whatever its states say

    def _vol_there(self, st: dict) -> float | None:
        """The playing device's volume: the one just set from here while its states may still carry the one
        before (the first answer to the command does; the next comes within a second, on a slow moment later
        than the 1 s Clock.wants_volume waits). Shown as they came, the slider went back until then, and
        a wheel's next notch counted from there."""
        vol = st.get("vol") if isinstance(st.get("vol"), (int, float)) else None
        sent = self._vol_sent

        if vol is None or sent is None or sent[0] != self.active or time.monotonic() - sent[2] >= self.VOL_HOLD:
            return vol

        return sent[1]

    def jump(self, i: int) -> bool:
        """Song `i` of the playing device's queue plays now, there."""
        if self.reading() is None or not 0 <= i < len(self.queue_rows):
            return False

        return bool(self._send(self.active, {"t": "cmd", "c": "jump", "x": float(i), "k": self.queue_key,
                                             "n": secrets.token_hex(6)}))

    HAND_FOLLOW = 15.0          # s after sending a song there that its state still makes the window follow

    def _show_remote(self, started: bool = False) -> None:
        """Have the window follow the playing device (it is listed as a player while it plays), only
        when that is what's wanted: a song sent there from here, or one started there while nothing
        plays here. Never while a player picked or playing here plays, never for a paused device,
        and a device the window was moved off by hand only after it starts a song again."""
        io = getattr(self.v.clock, "io", None)

        if io is not None and hasattr(io, "pin"):
            io.remote = self             # read and steered in front of everything (LocalOverlay._remote)

        pin = getattr(io, "pin", None)

        if not callable(pin):
            return

        pinned = getattr(io, "pinned", None)

        if pinned == self.WHO:
            self._shown = self.active

            return

        if self._shown and self._shown == self.active and not getattr(io, "pin_lost", ""):
            self._left = self.active     # it was followed, and now is not: moved off by hand (not lost)

        self._shown = ""
        sent = time.monotonic() - self._sent_by_hand < self.HAND_FOLLOW
        here = getattr(self.v.clock, "status", "") == "Playing"

        if not sent:
            if not (self.state or {}).get("playing") or here:
                return

            if self._left == self.active and not started:
                return

        self._left = ""

        if pinned != self.WHO:
            try:
                pin(self.WHO, f"Mild Lyrics on {self.name_of(self.active)}")

                self._shown = self.active
            except Exception:                                # noqa: BLE001
                pass

    def _leave_remote(self) -> None:
        self.state, self.lyrics, self.queue_rows = None, None, []
        self._shown = self._left = ""
        io = getattr(self.v.clock, "io", None)

        if getattr(io, "pinned", None) == self.WHO:
            try:
                io.pin(None)
            except Exception:                                # noqa: BLE001
                pass
