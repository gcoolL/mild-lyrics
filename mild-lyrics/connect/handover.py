"""Playback moved from one device to another."""

from __future__ import annotations

import secrets
import time

from online import listen_along as LN
from sound import sound_quality as SQ
from .wire import CUT, HAND_SURE, HAND_WAIT, note, ROWS, same_credits, song_row, wall


class HandOver:
    """Playback moved from one device to another."""

    # ------------------------------------------------------------ handing over
    def hand_to(self, d: str) -> bool:
        """The song playing here, with what comes after it, plays on device `d` from here."""
        if d == self.store.me:
            return False

        self._sent_by_hand = time.monotonic()

        if self.active not in ("", self.store.me):
            # Another device plays: ask it to hand over to `d` (or to us).
            return self._send(self.active, {"t": "take", "x": d})

        own = self._own()

        if own is None:
            return False

        t, lp = own
        st = self.v.plugin_state()
        first = self._row_of(t)

        # The window's card fills in what the row lacks -- but only when it is this very version: a
        # card matched by name can be another cut (the Ado single for the solo), and the recording
        # playing (its YouTube id) is the truth.
        if self._card_is(t, st):
            for key, val in (("t", st.get("title")), ("a", st.get("artist")), ("l", st.get("album")),
                             ("sp", st.get("spotify") or st.get("spotify_match"))):
                if val:
                    first[key] = str(val)[:CUT]

        # On this network, the song itself from here -- the kept file, or the link it plays from,
        # relayed -- so the other device starts at once and asks YouTube nothing for it.
        if self._via(d) == "lan" and t.get("stream"):
            from online import stream_relay

            link = lp.loaded_url()
            relayed = stream_relay.wrap(link) if link else ""
            src = lp.heard_path() or (relayed if relayed.startswith("http://127.0.0.1:") else "")
            url = self._serve(src) if src else ""

            if url:
                first["url"] = url

        rows = [first] + self._rows_here(lp)
        n = secrets.token_hex(6)
        msg = {"t": "hand", "rows": rows, "pos": round(float(st.get("pos") or 0.0), 2),
               "playing": True, "n": n}

        if not self._send(d, msg):
            return False

        note("connect-hand", to=d, song=rows[0].get("t"))

        self._handing = (d, n, time.monotonic(), lp)
        self._active_heard = time.monotonic()

        lp.pause()

        self._was_playing = True          # (see _stand_down)
        self.active, self.since = d, wall()

        self.changed.emit()
        return True

    def _hand_check(self) -> None:
        """A hand-off nobody answered (a link that died unnoticed): the song plays on here."""
        d, _n, at, lp = self._handing

        if self.active != d:
            self._handing = None

            return

        if time.monotonic() - at < HAND_SURE:
            return

        self._handing = None

        note("connect-hand-lost", to=d)
        self._claim()
        try:
            if not lp.playing():
                lp.toggle()
        except Exception:                                    # noqa: BLE001
            pass

        self.toast(f"Could not reach {self.name_of(d)}: playing here")

    def play_there(self, item: dict, rows: list) -> bool:
        """A song picked in this window while another device plays: it changes the song there (as
        Spotify Connect does), with what follows it. False when nothing plays elsewhere."""
        if self._here or self.reading() is None:
            return False

        at = next((n for n, r in enumerate(rows) if r is item), 0)
        out = []

        for r in rows[at:at + ROWS + 1]:
            t = r.get("_track") or {}
            uri = str(r.get("uri") or "")
            row = song_row({"title": r.get("title") or r.get("name") or t.get("title"),
                            "artist": r.get("artist") or r.get("sub") or t.get("artist"),
                            "album": r.get("album") or t.get("album"), "ms": r.get("ms") or t.get("ms"),
                            "yt": r.get("yt"), "isrc": r.get("isrc"), "art": r.get("art"),
                            "spotify": uri.rsplit(":", 1)[-1] if uri.startswith("spotify:track:") else ""})
            path = r.get("path") or t.get("path")

            if path and not row.get("isrc") and not row.get("yt"):
                url = self._serve(path)

                if url:
                    row["url"] = url
                    q = t.get("q") or r.get("q") or SQ.read(str(path))

                    if q:
                        row["q"] = {k: v for k, v in q.items() if k in ("codec", "kbps", "rate", "bits")}

            if row["t"]:
                out.append(row)

        if not out:
            return False

        self._sent_by_hand = time.monotonic()

        self._send(self.active, {"t": "cmd", "c": "rows", "rows": out, "n": secrets.token_hex(6)})
        self.toast(f"Playing on {self.name_of(self.active)}")
        return True

    def take_here(self) -> bool:
        """Play here what the other device plays."""
        if self.active in ("", self.store.me):
            return False

        return self._send(self.active, {"t": "take", "x": self.store.me})

    def _handed(self, d: str, m: dict) -> None:
        rows = [r for r in (m.get("rows") or []) if isinstance(r, dict)][:ROWS + 1]

        if not rows:
            return

        self._play_rows(rows, LN.number(m.get("pos")), bool(m.get("playing", True)))
        self.toast(f"Playing here, from {self.name_of(d)}")

    def _play_rows(self, rows: list[dict], pos: float, playing: bool) -> None:
        hp = self.v.homep()
        items = []

        for r in rows:
            item = {"kind": "track", "name": str(r.get("t") or ""), "sub": str(r.get("a") or ""),
                    "album": str(r.get("l") or ""), "ms": int(LN.number(r.get("len")) * 1000),
                    # A Spotify id only without a YouTube id: the recording sent is the truth, and
                    # an id matched by name on the other side can be another cut.
                    "uri": f"spotify:track:{r['sp']}" if r.get("sp") and not r.get("yt") else "",
                    "yt": str(r.get("yt") or ""), "isrc": str(r.get("isrc") or ""),
                    "pressing": bool(r.get("isrc")),
                    "art": str(r.get("art") or "") if str(r.get("art") or "").startswith("https://") else ""}
            # As the sender plays it: its link first, a file here only for a song it plays from a
            # file. A handed-back stream swapped for a same-ISRC file here played a deleted WAV.
            stream = r.get("src") == "s" or (not r.get("src") and bool(r.get("yt")))
            url = str(r.get("url") or "")
            own = None

            if not stream and not url.startswith("http://"):
                own = hp.here_isrc(item["isrc"], item["ms"] / 1000.0) if item["isrc"] else None
                # A file here by the same name only when it credits the same people: here_track's names
                # drop "(feat. X)", and "Take Me to the Beach" by name alone was the Ado single for every cut.
                named = hp.here_track(dict(item)) if own is None else None

                if named is not None and same_credits(named, item["name"], item["sub"]):
                    own = named

            if own is not None:
                item["_track"] = own
            elif url.startswith("http://"):
                q = r.get("q") if isinstance(r.get("q"), dict) else {}
                item["_track"] = {"path": url, "title": item["name"], "artist": item["sub"],
                                  "album": item["album"], "art": item["art"], "ms": item["ms"], "lan": True,
                                  "q": {k: v for k, v in q.items() if k in ("codec", "kbps", "rate", "bits")
                                        and isinstance(v, (str, int, float))},
                                  "src": "s" if stream else "f", "yt": item["yt"], "isrc": item["isrc"],
                                  "then": hp.stream_of(dict(item))}   # streamed if the link is lost

            if r.get("au") and items:
                item["_auto_there"] = True      # the first is the song playing: autoplay here follows it

            if item["name"] or item["uri"] or item["yt"] or item.get("_track"):
                items.append(item)

        if not items:
            return

        pl = getattr(hp, "player", None)
        was = getattr(pl, "shuffle", False)

        if pl is not None:
            pl.shuffle = False

        self._here = True                # handed here: plays here, not passed on (play_there)

        try:
            hp.play_stream(items[0], items)
        finally:
            self._here = False

            if pl is not None:
                pl.shuffle = was

        self._claim()

        self._hand = (items[0], pos, playing, time.monotonic())

    def _hand_wait(self) -> None:
        """Once the handed song plays here, put it where the other device was."""
        item, pos, playing, at = self._hand
        own = self._own()

        if time.monotonic() - at > HAND_WAIT:
            self._hand = None

            return

        if own is None or not own[1].playing():
            return

        self._hand = None

        if pos > 1.0:
            self.v.plugin_control("seek", pos)

        if not playing:
            own[1].pause()

    def toast(self, text: str) -> None:
        say = getattr(self.v, "toast", None)

        if callable(say):
            say(text)
