"""The phone remote: a page on the Worker that shows what plays with its timed lyrics and queue,
and sends play, skip, seek, volume and a queue pick back. Notes: docs/notes/mild-lyrics/online/remote.md."""

from __future__ import annotations

import hashlib
import json
import os
import time
import zlib
from collections import deque

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from online import discord_presence as DP, listen_along as LN

PAGE = f"{DP.ART_HOST.rstrip('/')}/r"
TICK_MS = 250
TRIPS = 4               # round trips timed on connecting (Link.time_room), one a tick
TRIP_GAP = 120.0        # then one this often, for the clocks' drift
SEND_GAP = 1.0          # seconds between two states, at least (the room's flood limit is one a second)
JUMP = 0.2              # a place this far from where the last state put it was a seek (a line tapped a second away too)
SETTLE = 1.0            # after a play, pause or seek the place is checked again this much later...
SETTLED = 0.05          # ...and sent again if it moved this far (a player's clock settles after a toggle)
KEEP_ALIVE = 25.0       # a state this often even when nothing changed: a phone that just woke is current
FRESH = 20.0            # a command stamped further than this from now is not acted on
SEEN = 128              # commands remembered, so one sent twice acts once
CUT = 120               # title, artist and lines are cut to this, to fit a state
COMMANDS = {"toggle": "PlayPause", "next": "Next", "prev": "Previous"}
EXTRA_MAX = 48 * 1024   # the Worker's limit on one sealed lyrics or queue message (worker.js)
QUEUE_ROWS = 30         # songs of the queue the phone lists
BUDGET = 50             # messages a minute, all kinds: the room closes a sharer past 60
HELLO_GAP = 5.0         # seconds between two full resends a phone asked for


def LS_payload(v) -> dict:
    """The lyrics document the window shows, as credit_rows reads it."""
    import lyric_doc as SL

    return SL.payload(getattr(v, "body", None) or {}) or {}


def _key(data: bytes) -> str:
    return hashlib.blake2b(data, digest_size=6).hexdigest()


def _t(x) -> float | None:
    return None if x is None else round(float(x), 2)


def pack(obj: dict) -> bytes:
    """A lyrics or queue message before sealing: 'Z', its deflated length, the deflated JSON, then
    zeros so that sealed it is over STATE_MAX -- the room keeps only a message that small for
    whoever joins next, and that has to stay the state."""
    z = zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode(), 9)
    body = b"Z" + len(z).to_bytes(3, "big") + z

    return body + bytes(max(0, LN.STATE_MAX + 1 - 32 - len(body)))


QUIET = 4                   # modules of white a code needs around it


def qr_image(text: str, px: int = 8):
    """`text` as a QImage, or None without the optional `segno` package."""
    try:
        import segno
        from PyQt6.QtGui import QImage
    except ImportError:
        return None

    rows = [list(r) for r in segno.make(text, error="m").matrix]
    side = len(rows) + 2 * QUIET
    img = QImage(side, side, QImage.Format.Format_RGB32)

    img.fill(0xFFFFFFFF)
    for y, row in enumerate(rows):
        for x, dark in enumerate(row):
            if dark:
                img.setPixel(x + QUIET, y + QUIET, 0xFF000000)

    return img.scaled(side * px, side * px)     # each module a sharp square: scaled() does not smooth


def _cjk_cut(cut: list) -> None:
    """Unspaced CJK in a run of joined syllables cut into words as the column cuts them
    (Amll.cjk_words): a cut is flagged 2, a new word with no space before it."""
    import renderers as R                    # noqa: PLC0415

    i = 0

    while i < len(cut):
        j = i

        while j < len(cut) - 1 and cut[j][3] == 1:
            j += 1

        if j > i and any(R._CJK.search(y[2]) for y in cut[i:j + 1]):
            run = [(k, (None, None, cut[k][2])) for k in range(i, j + 1)]

            for piece in R.Amll.cjk_words(run)[:-1]:
                cut[piece[-1][0]][3] = 2

        i = j + 1


class Remote(QObject):
    """`view` is the lyrics window: plugin_state() says what plays, plugin_control() acts."""
    changed = pyqtSignal()

    def __init__(self, view, base: str = "") -> None:
        super().__init__(view)

        self.v, self.base = view, base
        self.secret = b""
        self.link = None
        self.offset = 0.0
        self._trips, self._trip_at = 0, 0.0  # round trips timed this connection (TRIPS)
        self.phones = 0
        self.why = ""                   # why it is off, when it stopped by itself
        self.ready = False              # the room answered, and passes a remote's commands on
        self._sent: dict | None = None
        self._sent_at = 0.0
        self._check_at = 0.0            # when to look again at a place just changed (SETTLE)
        self._seen: deque = deque(maxlen=SEEN)
        self._out: deque = deque()          # when each message went, for BUDGET
        self._lyr = None                    # (sealed blob, key, timed)
        self._lyr_src = None
        self._que = None                    # (sealed blob, key)
        self._que_how: list = []
        self._que_at = 0.0
        self._told = ("", "")               # the lyrics and queue keys the phones were last sent
        self._hello = 0.0
        self._tick = QTimer(self, interval=TICK_MS, timeout=self.tick)

    # ------------------------------------------------------------ on and off
    def on(self) -> bool:
        return self.link is not None

    def url(self) -> str:
        return f"{PAGE}#{LN.code_of(self.secret)}" if self.secret else ""

    def said(self) -> str:
        if not self.on():
            return f"off · {self.why}" if self.why else "off"

        if not self.ready:
            return "connecting…"

        return f"on · {self.phones} phone{'s' if self.phones != 1 else ''}" if self.phones else "on · no phone yet"

    def start(self) -> bool:
        if self.on():
            return True

        if LN.MISSING:
            self.why = f"needs {LN.MISSING}"

            return False

        self.secret, self.why, self.ready, self.phones = os.urandom(32), "", False, 0
        self._sent, self._seen = None, deque(maxlen=SEEN)
        self._lyr = self._lyr_src = self._que = None
        self._que_how, self._told = [], ("", "")
        link = LN.Link(LN.room_of(self.secret), os.urandom(16).hex(), self.base, self)

        link.ready.connect(self._ready)
        link.said.connect(self._said)
        link.got.connect(self._got)
        link.failed.connect(self._failed)
        link.clocked.connect(self._clocked)

        self.link = link

        self.changed.emit()
        return True

    def stop(self, why: str = "") -> None:
        link, self.link = self.link, None

        self._tick.stop()
        if link is not None:
            if link.up and self.secret:
                link.send(LN.seal(self.secret, LN._compact({"v": 1, "r": 1, "bye": 1})))

            link.close()
            link.deleteLater()

        self.secret, self.ready, self.phones, self.why = b"", False, 0, why

        self.changed.emit()

    def _ready(self, offset: float) -> None:
        self.offset, self._trips, self._trip_at = offset, 0, 0.0

        if not getattr(self.link, "ctl", False):
            self.stop("Mild Lyrics' server does not have the remote yet")
            return

        self.ready, self._sent = True, None

        self._tick.start()
        self.changed.emit()
        self.tick()

    def _clocked(self, offset: float) -> None:
        """The phone sets its clock by the room's the same way: the state's "at" then
        means the same instant on both, and the lyrics are not late by the trip."""
        self.offset = offset

    def _said(self, msg: dict) -> None:
        n = msg.get("n")

        if isinstance(n, int) and not isinstance(n, bool) and n != self.phones:
            if n > self.phones:
                self._told = ("", "")               # ...and the lyrics and queue

            self.phones, self._sent = n, None       # a phone that just joined gets the state now

            self.changed.emit()

    def _failed(self, why: str) -> None:
        self.stop(LN.plain(why))

    # ------------------------------------------------------------ out
    def state(self) -> dict:
        st = self.v.plugin_state()
        on = bool(st.get("playing") and st.get("tid"))
        out = {"v": 1, "r": 1, "title": str(st.get("shown_title") or st.get("title") or "")[:CUT],
               "artist": str(st.get("shown_artist") or st.get("artist") or "")[:CUT],
               "len": round(float(st.get("length") or 0), 1), "pos": round(float(st.get("pos") or 0), 2), "on": on,
               "line": str(st.get("line") or "")[:CUT], "next": str(st.get("next") or "")[:CUT]}
        art = str(st.get("art") or "")

        if art.startswith("https://") and len(art) <= 300:
            out["art"] = art

        if isinstance(st.get("volume"), (int, float)):
            out["vol"] = round(float(st["volume"]), 2)

        rate = float(getattr(self.v.clock, "rate", 1.0) or 1.0)

        if abs(rate - 1.0) > 1e-3:
            out["rate"] = rate

        try:                                        # the Stereo Enhancer ("fx" is the lyrics' effects)
            out["eq"] = {"on": bool(self.v.fx_on), "p": self.v.homep().fx.preset_name()[:60]}
        except Exception:                           # noqa: BLE001  (no home page yet)
            pass

        out["k"] = _key(str(st.get("tid") or "").encode())
        off = round(float(self.v.track_offset() or 0.0), 3) if st.get("tid") else 0.0

        if off:
            out["off"] = off

        if self._lyr is not None:
            out["lk"] = self._lyr[1]

            if self._lyr[2]:
                out.pop("line"), out.pop("next")     # the phone sings from the lyrics themselves

        if self._que is not None:
            out["qk"] = self._que[1]

        out.update(self._look())
        return out

    def _look(self) -> dict:
        """The window's lyric face and the amll knobs the phone draws with: the family
        (the phone asks Google Fonts for it) and weight, then pop, rise, Pop linger,
        Pop only past, glow and Glow long words."""
        v = self.v
        n = lambda name, d: round(float(getattr(v, name, d) or 0.0), 2)
        fam = str(getattr(v, "family", "") or "")[:60]
        weight = getattr(v, "font_weight", None)

        return {"font": [fam, int(weight) if isinstance(weight, (int, float)) else 900],
                "fx": [n("pop", 1.0), n("rise", 1.0), n("pop_linger", 0.0), n("pop_min", 0.0),
                       n("glow_scale", 1.0), n("pop_glow", 0.0)]}

    # ------------------------------------------------------------ lyrics and queue
    def lyrics_doc(self) -> tuple[dict, bool]:
        """The song's lines as the column has them, for the phone to lay out and fill: each
        [start, end, flags (1 duet side, 2 background, 4 interlude), text or [[s, e, text, joined]]],
        or plain text when untimed. And whether it is timed."""
        got = self.v.plugin_lyrics()

        if not got:
            return {"s": "none"}, False

        # "kept" is a Spicy Lyrics sync, held back from plugins (other people's code). This page is
        # Mild Lyrics' own, sealed to the user's phone, so it shows them as Mild Connect does.
        if got.get("state") not in ("ready", "kept"):
            return {"s": got.get("state") or "none"}, False

        roman = getattr(self.v, "roman", "") == "instead"
        synced = bool(getattr(self.v, "synced", False))
        rows, credits, links = [], [], []

        for ln in self.v.lines or []:
            if ln.get("credits"):            # the block under the words: writers, source, who timed it
                credits, links = list(ln["credits"]), list(ln.get("credit_links") or [])

                continue

            text = " ".join(str((roman and ln.get("text_roman")) or ln.get("text") or "").split())

            if not synced or ln.get("start") is None:
                if text:
                    rows.append(text)

                continue

            flags = (1 if ln.get("opposite") else 0) | (2 if ln.get("background") else 0)

            if ln.get("dots"):
                rows.append([_t(ln["start"]), _t(ln.get("end")), flags | 4, ""])
                continue

            syls = (roman and ln.get("syls_roman")) or ln.get("syls") or []
            cut = [[_t(y[0]), _t(y[1]), str(y[2]).strip(), 1 if len(y) > 3 and y[3] else 0]
                   for y in syls if str(y[2]).strip()]

            _cjk_cut(cut)
            if text or cut:
                rows.append([_t(ln["start"]), _t(ln.get("end")), flags, cut or text])

        timed = synced and any(isinstance(r, list) for r in rows)
        credits, links = self._credits(credits, links)
        out = {"s": "ready", "lines": rows, "src": str(got.get("source") or "")[:60],
               "cj": 1}                                # unspaced CJK already cut (_cjk_cut)

        if credits:
            out["cr"] = credits

            if any(links):
                out["crl"] = links

        return out, timed

    def _credits(self, rows: list, links: list) -> tuple[list, list]:
        """The window's credit rows (credit_rows: writers, source, made and uploaded by) as text,
        the writers' row said as such, and each row's links [[text, url], ...] (a source's terms
        may require them: Spicy's contributors, Unison, Genius); asked of the window when its
        lines hold none."""
        v = self.v

        if not rows and hasattr(v, "credit_rows"):
            try:
                rows, links = (list(x) for x in v.credit_rows())
            except Exception:
                rows, links = [], []

        flat = [" ".join(str(r).replace("\u2002", " ").replace("\u2003", " ").split())[:200] for r in rows]

        try:
            from sources.contributors import writers_of

            writers = ", ".join(writers_of(LS_payload(v)))
        except Exception:
            writers = ""

        if writers and flat and flat[0] == " ".join(writers.split())[:200]:
            flat[0] = "Written by " + flat[0]

        hot = []

        for i in range(len(flat)):
            got = links[i] if i < len(links) and isinstance(links[i], (list, tuple)) else []

            hot.append([[" ".join(str(t).split())[:120], str(u)[:300]] for t, u in got
                        if str(t).strip() and str(u).startswith("https://")][:6])

        keep = [(r, h) for r, h in zip(flat, hot) if r][:6]

        return [r for r, _h in keep], [h for _r, h in keep]

    def queue_doc(self) -> tuple[dict, list]:
        """What plays next, and how each row is played when the phone picks it: Mild Lyrics'
        own queue, the followed plugin player's (shown only), or Spotify's."""
        v, rows, how = self.v, [], []
        lp = getattr(v, "local_player", None)
        mine = lp is not None and getattr(v.clock.io, "mine", lambda: False)() and lp.active

        if mine:
            for i in range(lp.idx + 1, min(len(lp.queue), lp.idx + 1 + QUEUE_ROWS)):
                t = lp.queue[i]
                seen = lp.seen(t) if hasattr(lp, "seen") else t

                rows.append(self._row(seen.get("title"), seen.get("artist"), seen.get("art"),
                                      (seen.get("ms") or 0) / 1000.0, True))
                how.append(("own", i, t))
        else:
            for it in (getattr(v, "queue_items", None) or [])[:QUEUE_ROWS]:
                uri = str(it.get("uri") or "")
                ok = uri.startswith("spotify:track:")

                rows.append(self._row(it.get("name"), it.get("sub"), it.get("art"),
                                      (it.get("ms") or 0) / 1000.0, ok))
                how.append(("sp", uri, str(it.get("uid") or "")) if ok else None)

        return {"s": "ready", "q": rows, "own": bool(mine)}, how

    @staticmethod
    def _row(title, artist, art, length, can: bool) -> dict:
        r = {"t": str(title or "")[:CUT], "a": str(artist or "")[:CUT], "l": round(float(length or 0))}
        art = str(art or "")

        if art.startswith("https://") and len(art) <= 300:
            r["art"] = art

        if not can:
            r["x"] = 1                              # listed only: nothing to play it with

        return r

    def _sealed(self, kind: str, doc: dict) -> bytes | None:
        blob = LN.seal(self.secret, pack({"v": 1, "r": 1, kind: doc}))

        return blob if len(blob) <= EXTRA_MAX else None

    def _lyrics_blob(self) -> None:
        """Rebuilt only when the column's lines (held, compared with `is`) or the song changed."""
        lines = getattr(self.v, "lines", None)
        got = self.v.plugin_lyrics() or {}
        src = (self.v.clock.tid or "", got.get("state"), getattr(self.v, "roman", ""),
               bool(getattr(self.v, "synced", False)))

        if self._lyr is not None and self._lyr_src[0] == src and self._lyr_src[1] is lines:
            return

        doc, timed = self.lyrics_doc()
        key = _key(json.dumps(doc, sort_keys=True).encode())
        doc["k"] = key
        blob = self._sealed("lyr", doc)

        if blob is None and timed:                  # too long with every syllable: lines only
            doc["lines"] = [[r[0], r[1], r[2], " ".join(y[2] + ("" if y[3] else " ") for y in r[3]).strip()]
                            if isinstance(r, list) and isinstance(r[3], list) else r for r in doc["lines"]]
            blob = self._sealed("lyr", doc)

        if blob is None:
            doc, timed = {"s": "none", "k": key}, False
            blob = self._sealed("lyr", doc)

        self._lyr, self._lyr_src = (blob, key, timed), (src, lines)

    def _queue_blob(self, now: float) -> None:
        if self._que is not None and now - self._que_at < 1.0:
            return

        self._que_at = now
        doc, how = self.queue_doc()
        key = _key(json.dumps(doc, sort_keys=True).encode())

        if self._que is not None and self._que[1] == key:
            self._que_how = how                     # the same rows; the songs they stand for may be new dicts

            return

        doc["k"] = key
        blob = self._sealed("que", doc)

        while blob is None and doc["q"]:
            doc["q"] = doc["q"][:len(doc["q"]) // 2]
            blob = self._sealed("que", doc)

        self._que, self._que_how = (blob, key), how

    def _room(self, most: int) -> bool:
        """Under `most` messages in the last minute: the room closes a sharer that sends more than 60."""
        now = time.monotonic()

        while self._out and now - self._out[0] > 60.0:
            self._out.popleft()

        return len(self._out) < most

    def _send(self, blob: bytes) -> bool:
        if self.link is None or not self.link.send(blob):
            return False

        self._out.append(time.monotonic())
        return True

    def tick(self) -> None:
        if not self.ready or self.link is None or not self.link.up:
            return

        now = time.monotonic()

        if (self._trips < TRIPS or now - self._trip_at > TRIP_GAP) and self._room(BUDGET - 10) \
                and self.link.time_room():
            self._trips, self._trip_at = self._trips + 1, now

            self._out.append(now)                   # the room counts it as a message

        if self.phones:
            self._lyrics_blob()
            self._queue_blob(now)

        self._tell_state(now)
        if not self.phones or not self._room(BUDGET - 10):
            return                                  # the state is kept for room in the minute

        if self._lyr is not None and self._told[0] != self._lyr[1] and self._send(self._lyr[0]):
            self._told = (self._lyr[1], self._told[1])

        if self._que is not None and self._told[1] != self._que[1] and self._room(BUDGET - 10) \
                and self._send(self._que[0]):
            self._told = (self._told[0], self._que[1])

    def _tell_state(self, now: float) -> None:
        if now - self._sent_at < SEND_GAP or not self._room(BUDGET):
            return

        st, was = self.state(), self._sent
        same = was is not None and all(st.get(k) == was.get(k) for k in
                                       ("title", "artist", "len", "on", "line", "next", "art", "vol", "rate",
                                        "k", "off", "lk", "qk", "font", "fx", "eq"))
        moved = False

        if same:
            at = was["pos"] + ((now - was["mono"]) * st.get("rate", 1.0) if st["on"] else 0.0)
            check = self._check_at and now >= self._check_at

            if check:
                self._check_at = 0.0

            moved = abs(st["pos"] - at) >= JUMP

            if not moved and not (check and abs(st["pos"] - at) >= SETTLED) and now - was["mono"] < KEEP_ALIVE:
                return

        if same and not self.phones:
            return                                  # nobody to tell

        st["at"] = round(LN._now(self.offset), 3)
        blob = LN.seal(self.secret, LN._compact(st))

        if len(blob) <= LN.STATE_MAX and self._send(blob):
            if was is None or st["on"] != was.get("on") or moved:
                self._check_at = now + SETTLE

            self._sent, self._sent_at = {**st, "mono": now}, now

    # ------------------------------------------------------------ in
    def _got(self, blob: bytes) -> None:
        """A command from a phone: sealed with the code, fresh, and not seen before."""
        if not self.ready or len(blob) > LN.ASK_MAX or blob[:16] in self._seen:
            return

        raw = LN.unseal(self.secret, blob)

        try:
            m = json.loads(raw) if raw else None
        except ValueError:
            m = None

        if not isinstance(m, dict) or m.get("v") != 1 \
                or abs(LN._now(self.offset) - LN.number(m.get("at"))) > FRESH:
            return

        self._seen.append(blob[:16])

        c, x = m.get("c"), LN.number(m.get("x"), None)
        num = x is not None

        if isinstance(c, str) and c in COMMANDS:
            self.v.plugin_control(COMMANDS[c])
        elif c == "seek" and num:
            length = float(self.v.plugin_state().get("length") or 0)

            self.v.plugin_control("seek", max(0.0, min(x, max(0.0, length - 1.0)) if length else x))
        elif c == "vol" and num:
            try:
                self.v.plugin_control("volume", max(0.0, min(1.0, x)))
            except Exception:                               # noqa: BLE001
                pass                                # a player with no volume to set
        elif c == "jump" and num and self._que is not None and m.get("k") == self._que[1]:
            if not self._jump(int(x)):
                return
        elif c == "eq" and num:                     # the Stereo Enhancer on (1) or off (0)
            try:
                self.v.homep().fx.toggle(bool(x))
            except Exception:                       # noqa: BLE001
                return
        elif c == "st":                             # the phone checks its guess, or woke: the state only
            self._sent = None
        elif c == "hi":
            if time.monotonic() - self._hello < HELLO_GAP:
                return

            self._hello, self._told, self._sent = time.monotonic(), ("", ""), None
        else:
            return

        self._sent_at = 0.0                         # what it did is told at the next tick

        QTimer.singleShot(300, self.tick)

    def _jump(self, i: int) -> bool:
        """Row `i` of the queue the phones were sent plays now, if it is still the song it was."""
        how = self._que_how[i] if 0 <= i < len(self._que_how) else None

        if how is None:
            return False

        if how[0] == "own":
            lp = getattr(self.v, "local_player", None)
            qi, t = how[1], how[2]

            if lp is None or not (0 <= qi < len(lp.queue)) or lp.queue[qi] is not t:
                return False

            return lp.jump(qi)

        listen = getattr(self.v, "listen", None)

        if listen is not None and listen.holds("play"):
            return False                            # following somebody: their queue is not ours to skip

        self.v.fetcher.request_skip(how[1], how[2])
        return True
