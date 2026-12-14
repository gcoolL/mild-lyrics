"""The pages of the home view: Home, Search, the library lists, Song, Album,
Artist, Playlist, the local files and Your stats. Mixed into home_page.Home.
"""
from __future__ import annotations

import os
import pathlib
import random
import re
import threading
import time
from datetime import datetime

from PyQt6.QtCore import QPointF, QRectF, Qt, QTimer, QUrl
from PyQt6.QtGui import QColor, QDesktopServices, QFont, QPainter, QPainterPath, QPen, QPixmap

import autoplay as AP
import noconsole
import library as LIB
import play_log as PLG
import library_io as LIO
import plugins as PL
import stream_source as SS
import credits as CR
import releases as RL
import radio as RDO
import lyric_doc as SL
import genius_roman as GR
import local_player as LP
import saves

W_ = QFont.Weight
INK = QColor(234, 234, 234)
DARK = QColor(20, 20, 25)
KIND_LABEL = {"w": "Word-by-word", "l": "Line", "r": "Romanised", "n": "No lyrics"}
MIX_PATIENCE = 8.0        # seconds a mix waits for the rest of its data before showing what it has
GENRE_TOP = 10            # a genre page's songs shown before "Show all"
GENRE_RETRY = 20.0        # seconds before a genre page that failed asks again
LOGOS_KEPT = 4           # artists whose logo stays made (artist_logo)
FILTERS = ["All", "Word-by-word", "Line", "No lyrics"]
SORTS = {"TITLE": "title", "ARTIST": "artist", "ALBUM": "album", "FORMAT": "fmt", "PLAYS": "plays",
         "LYRICS": "lyrics", "TIME": "ms"}        # the list headers a click sorts by (Home.by_sort)
NO_DIRS = "\n"         # home_local_dirs once every folder is removed: not the unset ""
LINE_LIFT = 0.5        # GR.score_song a lyric hit needs, on its line, to lead a search with its song
MEDLEY = re.compile(r"\s/\s|medley", re.I)     # "Holiday / Boulevard of Broken Dreams": no version of either
SEARCH_TABS = ["Top results", "Songs", "On this computer", "Artists", "Albums", "Lyrics", "YouTube"]
HERE = ["All", "On this computer"]
TITLES = {"queue": "Queue", "charts": "Charts", "recent": "Recently played", "songs": "Songs",
          "artists": "Artists", "albums": "Albums", "playlists": "Playlists", "lyrics": "Saved lyrics",
          "local": "On this computer", "stats": "Your stats", "liked": "Liked songs", "words": "Lyrics",
          "artist_top": "Top songs", "credit": "Credits", "stations": "Radio", "sound": "Sound"}


def shade(c: QColor, light: float, sat: float | None = None) -> QColor:
    """home_page.shade (that module imports this one)."""
    from home_page import shade as _shade
    return _shade(c, light, sat)


def _when(t: float) -> str:
    """When epoch time t was, in days ("today", "3 days ago", "05 Dec 2026").
    Not _ago below, which takes seconds elapsed."""
    d = time.time() - t
    if d < 86400 and time.strftime("%d") == time.strftime("%d", time.localtime(t)):
        return "today"
    days = int(d // 86400) + 1
    if days <= 1:
        return "yesterday"
    if days < 7:
        return f"{days} days ago"
    if days < 14:
        return "last week"
    if days < 60:
        return f"{days // 7} weeks ago"
    return time.strftime("%d %b %Y", time.localtime(t))


def initials(name: str) -> str:
    """A person's initials for a picture they lack: first and last name, letters only, a nickname in
    quotes or brackets left out. Daniel "Sahaj" Ticotin was D\", now DT."""
    bare = re.sub(r"[\"“”„«»]\s*[^\"“”„«»]*[\"“”„«»]|[\(\[][^\)\]]*[\)\]]", " ", name or "")
    words = [m.group(0) for m in (re.search(r"[^\W_]", w) for w in bare.split()) if m]
    if not words:
        words = re.findall(r"[^\W_]", name or "")[:1]
    return ((words[0] + words[-1]) if len(words) > 1 else "".join(words[:1]) or "?").upper()


def release_at(iso: str) -> float:
    """Epoch seconds of Spotify's release moment for a pre-release, 0 when there is none."""
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() if iso else 0.0
    except (ValueError, OSError, OverflowError):     # OSError: a day before 1970, on Windows
        return 0.0


def release_day(t: float) -> str:
    """"31 October 2026" in local time (no %-d: Windows has none)."""
    lt = time.localtime(t)
    return f"{lt.tm_mday} {time.strftime('%B %Y', lt)}"


def day_words(iso: str) -> str:
    """A catalogue's release date in words, read as written: "26 September 1969", "March 2003" for
    a month alone, "" for a year alone or none. Not through release_at: Windows has no epoch
    seconds before 1970, and Abbey Road's page raised."""
    m = re.match(r"(\d{4})-(\d{2})(?:-(\d{2}))?", iso or "")
    if not m:
        return ""
    try:
        d = datetime(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))
    except ValueError:                                  # Deezer's "0000-00-00"
        return ""
    return f"{d.day} {d.strftime('%B %Y')}" if m.group(3) else d.strftime("%B %Y")


def dotted(bits: list) -> list:
    """Caption bits with " · " between them, the empty ones left out."""
    out: list = []
    for b in bits:
        if b:
            out += ([" · "] if out else []) + [b]
    return out


def out_on(t: float) -> str:
    """A tile's "Out 31 Oct", with the year only when it is not this one."""
    lt = time.localtime(t)
    return f"Out {lt.tm_mday} {time.strftime('%b', lt)}" + (
        "" if lt.tm_year == time.localtime().tm_year else f" {lt.tm_year}")


def join_names(names: list) -> str:
    """Artists as shown: "A", "A & B", "A, B & C"."""
    names = [n for n in names if n]
    return "" if not names else names[0] if len(names) == 1 else ", ".join(names[:-1]) + " & " + names[-1]


FEAT_IN_TITLE = re.compile(r"[\(\[]\s*(?:feat\.?|ft\.?|featuring|with)\s+([^)\]]+)[\)\]]", re.I)
CREDIT = re.compile(r"\s*(?:,|&|\+|\bfeat\.?(?=\s)|\bft\.?(?=\s)|\bfeaturing\b|\bwith\b|\s[xX]\s)\s*")


def edition_words(title: str) -> set[str]:
    """What a title's brackets say about its edition: "(Deluxe Version)" -> {"deluxe"}."""
    said = " ".join(re.findall(r"[\(\[]([^)\]]*)[\)\]]", title or "")).lower()
    return set(re.findall(r"\w+", said)) - {"version", "edition", "the"}


def credit_names(text: str) -> list[str]:
    """A credit line cut at every joiner, for lookups only (it cuts "Simon & Garfunkel" too)."""
    return [n.strip() for n in CREDIT.split(text or "") if n and n.strip()]


def suggest_fits(sugg: dict | None, names: list[str]) -> bool:
    """Whether Spotify's suggestions are by one of `names`: they follow Spotify's own player,
    which can sit on an old song while another player plays."""
    want = {n.casefold() for n in names if n}
    return bool(want) and any(want & {n.casefold() for n in credit_names(t.get("sub", ""))}
                              for t in (sugg or {}).get("top") or [])


def _quiet(fn, *a) -> None:
    """Run it; a failure is nobody's business (a courtesy call to a service)."""
    try:
        fn(*a)
    except Exception:                                       # noqa: BLE001
        pass


def _ago(secs: float) -> str:
    """How long ago, in the one unit that fits."""
    for n, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if secs >= n:
            k = int(secs // n)
            return f"{k} {unit}{'s' if k != 1 else ''} ago"
    return "just now"


def _row_of(r: dict) -> dict:
    """A play-log row as an item. Its length is the upload heard, not the catalogue's."""
    uri = r.get("uri") or ""
    return {"kind": "local" if r.get("path") else "track" if uri else "song",
            "uri": uri, "path": r.get("path", ""), "name": r.get("title", ""),
            "sub": r.get("artist", ""), "art": r.get("art", ""), "ms": (r.get("len") or 0) * 1000, "heard": True,
            "t": r.get("t", 0), "player": r.get("player", ""), "album": r.get("album", ""),
            "artists": [{"name": a, "uri": ""} for a in PLG.artists_of(r.get("artist", ""))],
            **({"_track": r["_track"]} if r.get("_track") else {})}


class Pages:
    """Mixed into Home: every page, and the clicks that belong to them."""

    cd_at = 0.0         # the countdown on screen: its release moment, and the second drawn
    cd_sec = 0
    blurb_open: frozenset = frozenset()     # the album notes opened with MORE
    tint_now: tuple = (QColor(232, 72, 85), QColor(255, 160, 170))   # the item page's cover colour

    _local_idx: tuple = (None, -1, {}, {})

    def _local_index(self) -> tuple[dict, dict]:
        """The library by path and by (title, artist), tags' and file name's; kept per scan."""
        tracks = getattr(self.lib, "tracks", None) or []
        if self._local_idx[0] is not tracks or self._local_idx[1] != len(tracks):
            by_path, by_name = {}, {}
            for t in tracks:
                path = str(t.get("path") or "")
                if not path:
                    continue
                by_path[os.path.normcase(os.path.normpath(path))] = t
                ft, fa = LP._from_name(pathlib.Path(path))
                artist = str(t.get("artist") or "")
                for ti, ar in ((t.get("title") or "", artist),
                               (t.get("title") or "", artist.split(", ")[0]), (ft, fa)):
                    by_name.setdefault((SS.norm(str(ti)), SS.norm(str(ar))), t)
            self._local_idx = (tracks, len(tracks), by_path, by_name)
        return self._local_idx[2], self._local_idx[3]

    def local_history(self, row: dict) -> dict:
        """A play-log row with the library file it was: by path, else by title and artist."""
        if row.get("uri"):
            return row
        by_path, by_name = self._local_index()
        if not by_path:
            return row
        found = None
        if row.get("path"):
            found = by_path.get(os.path.normcase(os.path.normpath(str(row["path"]))))
        if found is None:
            title, artist = SS.norm(row.get("title") or ""), SS.norm(row.get("artist") or "")
            if title and (artist or row.get("player") == LP.APP):   # no artist: only our own plays
                found = by_name.get((title, artist))
        if found is None:
            return row
        out = dict(row)
        for key in ("path", "title", "artist", "album", "art"):
            if found.get(key):
                out[key] = found[key]
        if found.get("ms") and not out.get("len"):
            out["len"] = found["ms"] / 1000.0
        out["_track"] = found
        return out

    # ============================================================ dispatch
    def paint_page(self, p: QPainter, x: float, y: float, w: float, L: dict) -> float:
        fn = getattr(self, "page_" + self.page, None)
        if fn is None:
            fn = self.page_home
        return fn(p, x, y, w, L) - y

    def vis(self, r: QRectF) -> bool:
        return r.bottom() >= self.content.top() and r.top() <= self.content.bottom()

    # ========================================================== components
    def title(self, p, x, y, w, s: str, sub: str = "") -> float:
        S = self.S
        px = {"L": 34, "M": 30, "S": 26, "XS": 22}[self.bp]
        self.text(p, QRectF(x, y, w, S(px * 1.3)), s, px, W_.Black)
        y += S(px * 1.3)
        if sub:
            self.text(p, QRectF(x, y + S(4), w, S(22)), sub, 14.5, W_.Medium, self.a(0.55))
            y += S(28)
        return y

    def head(self, p, x, y, w, s: str, sub: str = "", link: str = "", link_kind: str = "",
             link_arg=None, px: float = 22, go: tuple | None = None) -> float:
        """A shelf's heading; `go` (kind, payload): the title itself opens it, a › after it,
        as Apple Music's "More By The Beatles ›"."""
        S = self.S
        lw = 0.0
        if go is not None:
            hot = self.hot(*go)
            tw = self.text(p, QRectF(x, y, w - S(40), S(px * 1.35)), s, px, W_.Black, INK)
            ic = S(px * 0.7)
            self.icon(p, "right", QRectF(x + tw + S(6), y + (S(px * 1.35) - ic) / 2, ic, ic),
                      INK if hot else self.a(0.55))
            self.hit(go[0], go[1], QRectF(x, y, tw + S(8) + ic, S(px * 1.35)))
            y += S(px * 1.35)
            if sub:
                self.text(p, QRectF(x, y, w, S(20)), sub, 13.5, W_.Medium, self.a(0.55))
                y += S(22)
            return y + S(10)
        if link:
            fm = self.fm(14.5, W_.DemiBold)
            lw = fm.horizontalAdvance(link)
            lr = QRectF(x + w - lw, y + S(4), lw, S(24))
            self.text(p, lr, link, 14.5, W_.DemiBold, self.a(0.95 if self.hot(link_kind, link_arg) else 0.62),
                      elide=False)
            self.hit(link_kind, link_arg, lr)
        self.text(p, QRectF(x, y, w - lw - S(12), S(px * 1.35)), s, px, W_.Black)
        y += S(px * 1.35)
        if sub:
            self.text(p, QRectF(x, y, w - lw - S(12), S(20)), sub, 13.5, W_.Medium, self.a(0.55))
            y += S(22)
        return y + S(10)

    def tiles(self, p, x, y, w, items: list, cols: int, round_: bool = False, dismiss: bool = False,
              why: bool = False, lines: int = 2, px: float = 15.5, max_rows: int = 1000) -> float:
        S = self.S
        if not items:
            return y
        gap = S(16)
        cw = (w - gap * (cols - 1)) / cols
        th = cw + S(8) + S(22) + (S(20) if lines > 1 else 0) + (S(36) if why else 0)
        for i, it in enumerate(items[:cols * max_rows]):
            r, c = divmod(i, cols)
            tx, ty = x + c * (cw + gap), y + r * (th + S(14))
            card = QRectF(tx, ty, cw, th)
            if not self.vis(card):
                continue
            art = QRectF(tx, ty, cw, cw)
            hot = self.hot("item", it)
            if hot:
                self.rr(p, card.adjusted(-S(8), -S(8), S(8), S(4)), S(10), self.a(0.06))
            if it.get("uri") == "liked":
                self.liked_art(p, art, S(8))
            else:
                self.cover(p, art, it.get("art", ""), S(8), it.get("name", ""), round_=round_)
            self.hit("item", it, card)
            if hot and it.get("kind") in ("track", "local", "song"):
                pb = QRectF(art.right() - S(50), art.bottom() - S(50), S(40), S(40))
                self.rr(p, pb, S(20), INK)
                self.icon(p, "play", pb.adjusted(S(12), S(11), -S(10), -S(11)), DARK)
            if dismiss and (hot or self.hot("dismiss", it)):
                xb = QRectF(art.right() - S(34), art.y() + S(8), S(26), S(26))
                self.rr(p, xb, S(13), QColor(16, 16, 21, 190))
                self.icon(p, "x", xb.adjusted(S(7), S(7), -S(7), -S(7)))
                self.hit("dismiss", it, xb)
            cov = it.get("_cov")
            if cov is not None:
                self.cov_badge(p, art, cov, round_)
            ty2 = art.bottom() + S(8)
            self.text(p, QRectF(tx, ty2, cw, S(22)), it.get("name", ""), px, W_.Bold,
                      align=Qt.AlignmentFlag.AlignHCenter if round_ else Qt.AlignmentFlag.AlignLeft)
            if lines > 1:
                self.text(p, QRectF(tx, ty2 + S(22), cw, S(20)), self.who(it), 13.5, W_.Medium,
                          self.a(0.55),
                          align=Qt.AlignmentFlag.AlignHCenter if round_ else Qt.AlignmentFlag.AlignLeft)
            if why and it.get("why"):
                self.wrap(p, tx, ty2 + S(44), cw, it["why"], 12, W_.Medium, self.a(0.5), rows=2, lh=1.3)
        rows = (min(len(items), cols * max_rows) + cols - 1) // cols
        return y + rows * (th + S(14))

    def rail(self, p, x, y, w, items: list, cols: int, key: str, round_: bool = False, lines: int = 2) -> float:
        """Tiles in one row that scrolls sideways, Apple Music's shelf: `cols` show at a time, the
        same size as tiles() makes them; a sideways swipe or Shift and the wheel moves it, and
        arrows at its ends while the pointer is on it. Returns the y below it."""
        S = self.S
        if not items:
            return y
        if len(items) <= cols:
            return self.tiles(p, x, y, w, items, cols, round_=round_, lines=lines, max_rows=1)
        gap = S(16)
        cw = (w - gap * (cols - 1)) / cols
        step = cw + gap
        th = cw + S(8) + S(22) + (S(20) if lines > 1 else 0)
        most = max(0.0, len(items) * step - gap - w)
        off = max(0.0, min(most, self.scroll_off.get(key, 0.0)))
        self.scroll_off[key] = off
        box = QRectF(x - S(8), y - S(10), w + S(16), th + S(20))
        self.scrollers.append((key, box, most, "x"))
        first = max(0, int(off // step))
        last = min(len(items), int((off + w) // step) + 1)
        shown = items[first:last]
        p.save()
        p.setClipRect(box, Qt.ClipOperation.IntersectClip)
        was, self._hit_clip = getattr(self, "_hit_clip", None), box.intersected(self.content)
        try:
            self.tiles(p, x - off + first * step, y, len(shown) * step - gap, shown, len(shown), round_=round_,
                       lines=lines, max_rows=1)
        finally:
            self._hit_clip = was
            p.restore()
        if self._under == key:
            ay = y + cw / 2 - S(18)
            for d, ic, ax in ((-1, "back", x - S(4)), (1, "right", x + w - S(32))):
                if (off <= 0 and d < 0) or (off >= most and d > 0):
                    continue
                ar = QRectF(ax, ay, S(36), S(36))
                hot = self.hot("rail", (key, d))
                self.rr(p, ar, S(18), QColor(16, 16, 21, 235 if hot else 200), self.a(0.18))
                self.icon(p, ic, ar.adjusted(S(9), S(9), -S(9), -S(9)), INK if hot else self.a(0.85))
                self.hit("rail", (key, d), ar)
        return y + th + S(14)

    RAIL_GLIDE = 0.38        # s an arrow's step takes to slide, easing out

    RAIL_NOTCH = 0.18        # s a wheel notch's step takes

    def rail_glide_to(self, key: str, to: float, most: float, dur: float) -> None:
        """Slide shelf `key` to `to` over `dur` seconds, on from where a slide under way was going."""
        glides = self.__dict__.setdefault("_glides", {})
        now = self.scroll_off.get(key, 0.0)
        glides[key] = {"from": now, "to": max(0.0, min(most, to)), "t0": self.v.frame_now(), "at": now,
                       "dur": dur}
        self.v.update()

    def rail_aim(self, key: str) -> float:
        """Where shelf `key` is headed: a slide's end, else where it is."""
        g = self.__dict__.get("_glides", {}).get(key)
        now = self.scroll_off.get(key, 0.0)
        return g["to"] if g and abs(g["at"] - now) <= 0.5 else now

    def rail_step(self, key: str, d: int) -> None:
        """An arrow at a shelf's end: on by most of what shows, sliding there (rail_glide)."""
        for k, box, most, _axis in self.scrollers:
            if k == key:                    # a second click: on from where the first was going
                self.rail_glide_to(key, self.rail_aim(key) + d * (box.width() - self.S(16)) * 0.8, most,
                                   self.RAIL_GLIDE)
                return

    def rail_glide(self) -> bool:
        """Move each shelf an arrow sent sliding a frame on; True while any still moves. A wheel or
        swipe on it meanwhile (its offset no longer the one set here) takes over. Timed on the frame's
        own time (frame_now), not time.monotonic, which moves in 15.6ms steps on Windows: the slide
        stuttered at 60Hz and up."""
        glides = self.__dict__.get("_glides")
        if not glides:
            return False
        t = self.v.frame_now()
        for key, g in list(glides.items()):
            if abs(self.scroll_off.get(key, 0.0) - g["at"]) > 0.5:
                del glides[key]
                continue
            k = max(0.0, min(1.0, (t - g["t0"]) / g.get("dur", self.RAIL_GLIDE)))
            e = 1 - (1 - k) ** 3
            g["at"] = self.scroll_off[key] = g["from"] + (g["to"] - g["from"]) * e
            if k >= 1.0:
                del glides[key]
        return True

    ABOUT_ROWS = 6          # lines an About shows before "Read more"

    def about(self, p, x, y, w, title: str, text: str, source: str, key: str) -> float:
        """An "About" part of a page, Apple Music's: a hairline, the heading, the text in its
        paragraphs, ABOUT_ROWS lines of it until "Read more" ("Show less" folds it again), and
        where it is from. Set for reading: 16px, a line about 75 characters long, room between
        lines and paragraphs; folded, the last line fades out instead of stopping at "…".
        Returns the y below it; nothing without text."""
        if not text:
            return y
        S = self.S
        p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
        y += S(22)
        self.text(p, QRectF(x, y, w, S(28)), title, 19, W_.Black, self.a(0.62))
        y += S(42)
        px = 16
        fm = self.fm(px, W_.Medium)
        bw = min(w, fm.horizontalAdvance("x") * 75 * 1.05)
        row = fm.height() * 1.45
        opened = key in self.blurb_open
        # Apple writes some bios as one block (Linkin Park's, sixteen lines): a long paragraph is
        # broken at sentence ends into ones of about four lines. Its words are left as they are.
        paras = []
        for q in (q.strip() for q in text.split("\n")):
            if not q:
                continue
            lines = self.lines_of(q, bw, px, W_.Medium)
            if len(lines) <= 6:
                paras.append(lines)
                continue
            per = len(q) / len(lines) * 3.5         # characters in about three and a half lines
            chunk = ""
            for sent in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“‘(])", q):
                if chunk and len(chunk) + len(sent) > per:
                    paras.append(self.lines_of(chunk, bw, px, W_.Medium))
                    chunk = sent
                else:
                    chunk = (chunk + " " + sent).strip()
            if chunk:
                paras.append(self.lines_of(chunk, bw, px, W_.Medium))
        total = sum(len(q) for q in paras)
        long_ = total > self.ABOUT_ROWS
        left = total if opened or not long_ else self.ABOUT_ROWS
        top = y
        for i, lines in enumerate(paras):
            if left <= 0:
                break
            for j, ln in enumerate(lines[:left]):
                last = not opened and long_ and left - j == 1
                self.text(p, QRectF(x, y, bw + S(20), row), ln, px, W_.Medium,
                          self.a(0.32 if last else 0.86), elide=False)
                y += row
            left -= len(lines)
            if left > 0 and i < len(paras) - 1:
                y += S(12)                          # between paragraphs
        if long_:
            hot = self.hot("act", ("blurb", key))
            say = "Show less" if opened else "Read more"
            tw = self.fm(14, W_.Bold).horizontalAdvance(say)
            mr = QRectF(x, y + S(8), tw + S(22), S(24))
            light = self.tint_now[1] if getattr(self, "tint_now", None) else INK
            self.text(p, QRectF(mr.x(), mr.y(), tw + S(2), mr.height()), say, 14, W_.Bold,
                      light if not hot else INK, elide=False)
            self.icon(p, "up" if opened else "down", QRectF(mr.x() + tw + S(6), mr.center().y() - S(7), S(14), S(14)),
                      light if not hot else INK)
            self.hit("act", ("blurb", key), QRectF(x, top, bw, mr.bottom() - top))
            y = mr.bottom()
        if source:
            self.text(p, QRectF(x, y + S(12), bw, S(20)), f"From {source}", 12.5, W_.Medium, self.a(0.4))
            y += S(32)
        return y + S(30)

    def lines_of(self, s: str, w: float, px: float, weight) -> list[str]:
        """`s` broken into lines no wider than `w`, as wrap() breaks it."""
        fm = self.fm(px, weight)
        out, cur = [], ""
        for wd in (s or "").split():
            t = (cur + " " + wd).strip()
            if fm.horizontalAdvance(t) <= w or not cur:
                cur = t
            else:
                out.append(cur)
                cur = wd
        return out + ([cur] if cur else [])

    def liked_art(self, p, r: QRectF, rad: float) -> None:
        from PyQt6.QtGui import QLinearGradient
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, QColor(106, 74, 176))
        g.setColorAt(1, QColor(150, 170, 220))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(r, rad, rad)
        p.setBrush(Qt.BrushStyle.NoBrush)
        side = r.width() * 0.3
        self.icon(p, "heartF", QRectF(r.center().x() - side / 2, r.center().y() - side / 2, side, side), INK)

    def cov_badge(self, p, art: QRectF, cov: float, round_: bool) -> None:
        S = self.S
        s = f"{int(round(cov * 100))}%"
        fm = self.fm(11.5, W_.Bold)
        w = fm.horizontalAdvance(s) + S(26)
        r = (QRectF(art.center().x() - w / 2, art.bottom() - S(28), w, S(20)) if round_
             else QRectF(art.x() + S(8), art.y() + S(8), w, S(20)))
        self.rr(p, r, S(6), QColor(16, 16, 21, 190))
        self.icon(p, "mic", QRectF(r.x() + S(6), r.center().y() - S(6), S(12), S(12)))
        self.text(p, QRectF(r.x() + S(20), r.y(), w - S(22), r.height()), s, 11.5, W_.Bold, elide=False)

    def table(self, p, x, y, w, rows: list, extra: list[str] = (), end: str = "TIME",
              ctx_uri: str = "", numbers: bool = True, art: bool = True, panel: bool = True,
              context: list | None = None, sort: str = "", bare: bool = False) -> float:
        """The design's list: #, cover, title and artist, extra columns, lyrics, time, heart.
        `sort`: the by_sort list its headers sort, "" for fixed headers. `bare`: Apple Music's
        album list, no box and no header row, a hairline between songs, ▶ for the number on hover."""
        S = self.S
        if bare:
            panel = False
        rail = self.bp in ("S", "XS")
        num_w = S(32) if numbers else 0.0
        art_w = S(52) if art else 0.0
        ex = [] if rail else list(extra)
        lyr_w, end_w, heart_w = (0.0 if self.bp == "XS" else S(110)), S(64), S(36)
        rest = w - S(24) - num_w - art_w - lyr_w - end_w - heart_w
        title_w = rest * (1.6 / (1.6 + len(ex))) if ex else rest
        ex_w = (rest - title_w) / max(1, len(ex))
        top = y
        self.row_rects = []
        y += S(12)
        if context is None:
            context = [r for r in rows if "head" not in r]
        from home_page import Ctx
        context = Ctx(context)
        if panel:
            hx = x + S(12)
            cols_ = [("#" if numbers else "", num_w), ("", art_w), ("TITLE", title_w)]
            cols_ += [(e, ex_w) for e in ex] + [("LYRICS" if lyr_w else "", lyr_w), (end, end_w)]
            for label, cw in cols_:
                al = Qt.AlignmentFlag.AlignRight if label == end else Qt.AlignmentFlag.AlignLeft
                if sort and label in SORTS:
                    self.sort_head(p, QRectF(hx, y, cw, S(24)), sort, label, al)
                    if label == "TITLE" and art:
                        self.sort_head(p, QRectF(hx + self.fm(13, W_.Bold).horizontalAdvance("TITLE ▲") + S(16),
                                                 y, cw, S(24)), sort, "ARTIST", al)
                else:
                    self.text(p, QRectF(hx, y, cw, S(24)), label, 13, W_.Bold, self.a(0.55), al)
                hx += cw
            y += S(32)
            p.fillRect(QRectF(x + S(12), y, w - S(24), 1), self.a(0.08))
            y += S(8)
        rh = S(60) if art else S(46 if bare else 44)
        span, end_y = range(len(rows)), None
        first_row = True
        if len(rows) > 200 and not any("head" in r for r in rows):
            # one row height all the way down: only the rows on screen are walked
            step, c = rh + S(2), self.content
            first = max(0, int((c.top() - y) // step) - 1)
            span = range(first, min(len(rows), int((c.bottom() - y) // step) + 2))
            end_y, y = y + len(rows) * step, y + first * step
        for i in span:
            r = rows[i]
            if "head" in r:
                self.text(p, QRectF(x + S(12), y + S(8), w, S(24)), r["head"], 13, W_.Bold, self.a(0.62))
                y += S(36)
                continue
            rr = QRectF(x + S(8), y, w - S(16), rh)
            self.row_rects.append((r, rr))
            if bare and not first_row:
                p.fillRect(QRectF(rr.x() + num_w, y - S(1), rr.width() - num_w, 1), self.a(0.08))
            first_row = False
            if self.vis(rr):
                hot = self.hot("item", r) or self.hot("heart", r)
                sel = r.get("_on") or (self.page == "search" and self.sel == r.get("_i", -9))
                if hot or sel:
                    self.rr(p, rr, S(8), self.a(0.08 if sel else 0.06))
                cx = rr.x() + S(4)
                if numbers:
                    n = r.get("_n", i + 1)
                    if bare and not r.get("locked") and (hot or r.get("_on")):
                        ic = S(13)
                        self.icon(p, "play", QRectF(cx + S(2), rr.center().y() - ic / 2, ic, ic),
                                  self.tint_now[1] if r.get("_on") else INK)
                    else:
                        self.text(p, QRectF(cx, rr.y(), num_w, rh), str(n) if n != "" else "", 14.5, W_.DemiBold,
                                  self.a(0.3 if r.get("locked") else 0.55))
                    cx += num_w
                if art:
                    self.cover(p, QRectF(cx, rr.y() + (rh - S(44)) / 2, S(44), S(44)), r.get("art", ""), S(6),
                               r.get("name", ""), label=False)
                    cx += art_w
                name = r.get("name", "")
                sub = self.who(r)
                if art and sub:
                    self.text(p, QRectF(cx, rr.y() + S(8), title_w - S(12), S(24)), name, 15.5, W_.Bold,
                              INK if not r.get("_on") else self.accent()[1])
                    self.text(p, QRectF(cx, rr.y() + S(31), title_w - S(12), S(20)), sub, 13.5, W_.Medium,
                              self.a(0.55))
                elif art:
                    self.text(p, QRectF(cx, rr.y(), title_w - S(12), rh), name, 15.5, W_.Bold,
                              INK if not r.get("_on") else self.accent()[1])
                else:
                    tw = self.text(p, QRectF(cx, rr.y(), title_w - S(12), rh), name, 15.5,
                                   W_.DemiBold if bare else W_.Bold,
                                   self.a(0.4) if r.get("locked") else self.tint_now[1] if bare and r.get("_on")
                                   else INK)
                    if r.get("feat"):
                        self.text(p, QRectF(cx + tw + S(6), rr.y(), title_w - tw - S(18), rh), r["feat"], 14.5,
                                  W_.Medium, self.a(0.3 if r.get("locked") else 0.55))
                cx += title_w
                for k, e in enumerate(ex):
                    val = (r.get("_x") or [""] * len(ex))[k] if k < len(r.get("_x") or []) else ""
                    self.text(p, QRectF(cx, rr.y(), ex_w - S(12), rh), val, 14.5, W_.Medium, self.a(0.62))
                    cx += ex_w
                if lyr_w and r.get("locked"):
                    self.text(p, QRectF(cx, rr.y(), lyr_w, rh), r.get("_out") or "Not out yet", 13.5, W_.DemiBold,
                              self.a(0.4))
                    cx += lyr_w
                elif lyr_w:
                    kl = KIND_LABEL.get(self.kind_of(r) or "", "")
                    if kl:
                        self.badge(p, cx, rr.center().y(), kl)
                    cx += lyr_w
                endv = r.get("_end")
                if endv is None:
                    endv = self.fmt(r.get("ms", 0))
                self.text(p, QRectF(cx, rr.y(), end_w, rh), endv, 14, W_.DemiBold,
                          self.a(0.3 if r.get("locked") else 0.55), Qt.AlignmentFlag.AlignRight)
                cx += end_w
                if r.get("locked"):             # a pre-release's song not out yet: nothing to play
                    y += rh + S(2)
                    continue
                self.heart(p, QRectF(cx + S(12), rr.center().y() - S(8), S(16), S(16)), r)
                if ctx_uri and "_ctx" not in r:
                    r["_ctx"] = ctx_uri
                if context is not None:
                    r["_list"] = context
                self.hit("item", r, QRectF(rr.x(), rr.y(), rr.width() - heart_w, rr.height()))
            y += rh + S(2)
        if end_y is not None:
            y = end_y
        y += S(12)
        if panel:
            self.rr(p, QRectF(x, top, w, y - top), S(12), self.a(0.04), self.a(0.10))
        return y

    def sort_head(self, p, r: QRectF, sort: str, label: str, al) -> None:
        """One clickable header: its arrow while the list is sorted by it."""
        col = SORTS[label]
        now = self.sorts.get(sort, "")
        said = label + (" ▲" if now == col else " ▼" if now == "-" + col else "")
        w = self.fm(13, W_.Bold).horizontalAdvance(said) + self.S(4)
        tight = QRectF(r.right() - w if al == Qt.AlignmentFlag.AlignRight else r.x(), r.y(), w, r.height())
        lit = now.lstrip("-") == col or self.hot("sort", (sort, col))
        self.text(p, tight, said, 13, W_.Bold, self.a(0.9 if lit else 0.55), al)
        self.hit("sort", (sort, col), tight)

    def sort_click(self, sort: str, col: str) -> None:
        """Up, then down, then the list's own order again."""
        now = self.sorts.get(sort, "")
        nxt = "-" + col if now == col else "" if now == "-" + col else col
        if nxt:
            self.sorts[sort] = nxt
        else:
            self.sorts.pop(sort, None)
        self.v.home_sorts = ";".join(f"{k}={c}" for k, c in self.sorts.items())
        self.v.autosave()

    def by_sort(self, sort: str, rows: list) -> list:
        """`rows` in the order its list's header was clicked to, empty values last; else as given."""
        how = self.sorts.get(sort, "")
        col, down = how.lstrip("-"), how.startswith("-")
        if not col:
            return rows
        fold = lambda s: str(s or "").casefold()                    # noqa: E731

        def n(r):
            return int((r.get("_track") or r).get("n") or 0)
        key = {"title": lambda r: fold(r.get("name")),
               "artist": lambda r: (fold(self.who(r)), fold(r.get("album")), n(r), fold(r.get("name"))),
               "album": lambda r: (fold(r.get("album")), n(r), fold(r.get("name"))),
               "fmt": lambda r: fold((r.get("_track") or {}).get("fmt")),
               "plays": lambda r: SS.plays_of(r.get("plays_text", "")),
               "lyrics": lambda r: "wlrn".find(self.kind_of(r) or "-") + 1,
               "ms": lambda r: r.get("ms") or 0}.get(col)
        if key is None:
            return rows
        lead = (lambda k: k[0] if isinstance(k, tuple) else k)       # noqa: E731
        have = [r for r in rows if "head" not in r and lead(key(r))]
        gone = [r for r in rows if "head" not in r and not lead(key(r))]
        return sorted(have, key=key, reverse=down) + gone

    def fmt(self, ms: float) -> str:
        s = int(round((ms or 0) / 1000))
        return f"{s // 60}:{s % 60:02d}" if s else ""

    def empty(self, p, x, y, w, s: str) -> float:
        S = self.S
        r = QRectF(x, y, w, S(90))
        self.rr(p, r, S(12), self.a(0.04), self.a(0.10))
        self.wrap(p, x + S(24), y + S(24), w - S(48), s, 15, W_.Medium, self.a(0.62), rows=2)
        return y + S(110)

    def filters_bar(self, p, x, y, w, page: str, opts: list[str], action: str = "",
                    action_kind: str = "", default: str = "") -> None:
        S = self.S
        right = x + w
        if action:
            b = self.button(p, right, y, action, "act", action_kind, right=True)
            right = b.x() - S(10)
        if opts and self.bp not in ("XS",):
            cur = self.filters.get(page, default or opts[0])
            self.seg(p, right, y, [(o, o) for o in opts], cur, "filter:" + page, right=True, h=40)   # the button's

    def matches(self, r: dict, f: str) -> bool:
        if f in ("All", "", None):
            return True
        k = self.kind_of(r)
        if f == "Word-by-word":
            return k == "w"
        if f == "Line":
            return k in ("l", "r")
        if f == "No lyrics":
            return k == "n" or (k is None and r.get("kind") == "local")
        return True

    # ============================================================== Home
    def page_home(self, p, x, y, w, L) -> float:
        S, v = self.S, self.v
        y = self.title(p, x, y, w, "Home") + S(20)
        y = self.banner(p, x, y, w)
        if v.home_np == "card":
            y = self.np_card(p, x, y, w) + S(34)
        feed = self.spot.get("feed") or [] if self.online else []
        if v.home_shelf_picks:
            picks = self.top_picks(feed) if self.online else self.my_mixes()
            if picks:
                y = self.head(p, x, y, w, "Top picks for you")
                y = self.pick_cards(p, x, y, w, picks) + S(34)
        if v.home_shelf_made:
            mode = v.home_mode
            recs = self._recs.get(mode) or []
            title = {"history": "Made from your listening", "song": "Like this song",
                     "fresh": "Something new"}[mode]
            fm = self.fm(15, W_.DemiBold)
            segw = sum(fm.horizontalAdvance(lbl) + S(28) for _k, lbl in self.MODES()) + S(8)
            wide = w > segw + S(360)
            yh = y
            y = self.head(p, x, y, w - (segw if wide else 0), title, self._recs_note.get(mode, ""))
            self.seg(p, x + w, yh + S(4) if wide else y, self.MODES(), mode, "mode", right=True)
            if not wide:
                y += S(48)
            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
            if recs:
                y = self.tiles(p, x, y, w, recs, cols, dismiss=True, why=True, max_rows=1) + S(20)
            else:
                y = self.empty(p, x, y, w, self.recs_empty(mode)) + S(10)
        soon = self.soon_rows() if v.home_shelf_soon else []
        if soon:
            y = self.head(p, x, y, w, "Coming soon", "From artists you follow and play")
            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
            y = self.tiles(p, x, y, w, soon, cols, max_rows=1) + S(20)
        for title, sub, rows in self.rediscover():
            y = self.head(p, x, y, w, title, sub)
            cols = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]
            y = self.tiles(p, x, y, w, rows, cols, px=14.5, max_rows=1) + S(20)
        if v.home_shelf_recent:
            rec = self.recents(8)
            if rec:
                y = self.head(p, x, y, w, "Recently played", link="See all", link_kind="nav",
                              link_arg="recent")
                cols = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]
                y = self.tiles(p, x, y, w, rec, cols, px=14.5, max_rows=1) + S(20)
        both = [k for k in ("charts", "wbw") if getattr(v, "home_shelf_" + k)]
        if both:
            two = len(both) == 2 and self.bp in ("L", "M")
            cw = (w - S(24)) / 2 if two else w
            ys = []
            cx = x
            for k in both:
                if k == "charts":
                    which = self.shelf_chart()
                    rows = (self.chart_rows(which) or [])[:6]
                    ys.append(self.mini_list(p, cx, y, cw, "Top songs",
                                             f"{'Spotify' if self.online else 'Shazam' if which == 'Viral 50' else 'Deezer'} · {which}",
                                             rows,
                                             numbers=True, see="charts"))
                else:
                    rows = self.wbw_rows()[:6]
                    ys.append(self.mini_list(p, cx, y, cw, "Word-by-word in your library", "Saved TTMLs",
                                             rows, numbers=False, see="lyrics"))
                if two:
                    cx += cw + S(24)
                else:
                    y = ys[-1] + S(24)
            if two:
                y = max(ys) + S(24)
        return y

    SOON_ARTISTS = 30

    def soon_rows(self) -> list[dict]:
        """Announced releases by followed, then most played, artists; soonest first."""
        who: dict[str, dict] = {}
        for a in [*self.library.artists(), *(self.spot.get("artists") or [])]:
            who.setdefault(SS.norm(a.get("name", "")), a)
        for name, _n in self.log.top_artists(90, self.SOON_ARTISTS):
            who.setdefault(SS.norm(name), {"name": name})
        who.pop("", None)
        ask = time.monotonic() - self.__dict__.get("_soon_asked", -1e9) > 60    # not every frame
        if ask:
            self._soon_asked = time.monotonic()
        out, seen, now = [], set(), time.time()
        for a in list(who.values())[:self.SOON_ARTISTS]:
            name, uri = a.get("name", ""), a.get("uri", "")
            if ask:
                self.ups.upcoming(name, uri.rsplit(":", 1)[-1] if uri.startswith("spotify:artist:") else "")
            for r in self.ups.get("upcoming:" + SS.norm(name)) or []:
                at, k = release_at(r.get("release", "")), r.get("uri") or SS.norm(r.get("name", ""))
                if at > now and k not in seen:
                    seen.add(k)
                    out.append(dict(r, sub=f"{r.get('by') or name} · {out_on(at)}", _at=at))
        return sorted(out, key=lambda r: r["_at"])

    def MODES(self):
        return [("history", "Your listening"), ("song", "This song"), ("fresh", "Something new")]

    def banner(self, p, x, y, w) -> float:
        """Says why the page is thin when the player or Spotify is not there -- as far as the
        main player (Settings ▸ Home) makes it worth saying: no Spotify banner without Spotify."""
        S, v = self.S, self.v
        main = v.home_main
        if getattr(self, "_banner_off", False):
            return y
        if main == "Spotify" and not self.online:
            t, n, ic = ("Playing in Mild Lyrics", "Spotify isn’t connected, so songs stream here and the "
                        "catalogue is Deezer’s. Your Spotify library and mixes come back when it is.", "plug")
            btns = [("How to connect", "port_help", False), ("I don’t use Spotify", "main_mild", False),
                    ("Got it", "banner_off", True)]
        elif main == "Another player" and not v.clock.tid and not self.player.active:
            t, n, ic = ("No player found", "Mild Lyrics follows browsers and other players through the "
                        "system’s media controls. Start one, or play your own files here.", "music")
            btns = [("Play your own files", "go_local", False), ("Choose players", "players", False),
                    ("Got it", "banner_off", True)]
        else:
            return y
        if w < S(900):                                      # narrow: the first and the last only
            btns = [btns[0], btns[-1]]
        r = QRectF(x, y, w, S(84))
        self.rr(p, r, S(12), self.a(0.08), self.a(0.16))
        c = QRectF(r.x() + S(18), r.center().y() - S(21), S(42), S(42))
        self.rr(p, c, S(21), self.a(0.10))
        self.icon(p, ic, c.adjusted(S(11), S(11), -S(11), -S(11)))
        bx = r.right() - S(18)
        for label, k, prim in reversed(btns):
            b = self.button(p, bx, r.center().y() - S(18), label, "act", k, style="primary" if prim else "soft",
                            h=36, px=15, right=True)
            bx = b.x() - S(8)
        tw = bx - c.right() - S(28)
        self.text(p, QRectF(c.right() + S(16), r.y() + S(14), tw, S(24)), t, 17, W_.Bold)
        self.wrap(p, c.right() + S(16), r.y() + S(40), tw, n, 13.5, W_.Medium, self.a(0.62), rows=2, lh=1.25)
        return r.bottom() + S(30)

    def top_picks(self, feed: list) -> list[dict]:
        out = []
        for sec in feed:
            t = (sec.get("title") or "")
            if not sec.get("picks") and not re.search(r"made for|top mixes|mix", t, re.I):
                continue
            for it in sec.get("items") or []:
                if it.get("kind") == "playlist":
                    lab = "Made for you" if "made for" in t.lower() else t
                    out.append(dict(it, label=lab))
                if len(out) >= 4:
                    return out
        return out

    # ------------------------------------------------------- your own mixes
    def taste(self) -> list[str]:
        """Your artists, most played first: the play log, then liked songs where it is thin."""
        look = int(self.v.home_look or 30)
        out = [a for a, _n in self.log.top_artists(max(look, 90), 8)]
        if len(out) < 4:
            from collections import Counter
            c = Counter((r.get("sub") or "").split(",")[0].strip() for r in self.liked_rows[:300])
            out += [a for a, _n in c.most_common(8) if a and a not in out]
        return out[:8]

    def artist_found(self, name: str) -> dict | None:
        got = self.dz.found(name)
        if got is None:
            self.dz.lookup(name)
            return None
        return SS.best_artist(got.get("artists") or [], name) or {}

    def my_mixes(self) -> list[dict]:
        """Top picks made here, from what you listen to: On Repeat, a mix per artist you
        play most, and Something New. Nothing from a catalogue that does not know you."""
        out = []
        reps = self.log.top_songs(30, 40)
        if len(reps) >= 5:
            first = reps[0][0]
            out.append({"uri": "mild:mix:repeat", "kind": "playlist", "name": "On Repeat",
                        "sub": "The songs you have played most this month", "art": first.get("art", ""),
                        "label": "From your plays", "colour": self.placeholder("On Repeat").darker(160).name()})
        tops = self.taste()
        for name in tops[:2 if out else 3]:
            a = self.artist_found(name) or {}
            rel = (self.related_of(a["uri"]) or []) if a.get("uri") else []
            with_ = [name] + [r["name"] for r in rel[:2]]
            out.append({"uri": "mild:mix:artist:" + name, "kind": "playlist", "name": f"{name} Mix",
                        "sub": ", ".join(with_) + " and more", "art": a.get("art", ""),
                        "label": "Because you play " + name, "colour": self.placeholder(name).darker(170).name()})
        if tops:
            out.append({"uri": "mild:mix:new", "kind": "playlist", "name": "Something New",
                        "sub": "Artists near " + ", ".join(tops[:2]) + " you have not played", "art": "",
                        "label": "New to you", "colour": self.placeholder("new").darker(170).name()})
        return out[:4]

    def _dz_part(self, key: str, field: str, ask) -> list | None:
        """One Deezer read for a mix: the list held under `key`, [] once it failed, None while asked."""
        got = self.dz.get(key)
        if got is not None:
            return got.get(field) or []
        if self.dz.failed(key):
            return []
        ask()
        return None

    def related_of(self, uri: str) -> list | None:
        """An artist's related artists: from its page when held (four asks), else one ask of their own."""
        page = self.dz.get("artist:" + uri)
        if page is not None:
            return page.get("related") or []
        return self._dz_part("related:" + uri, "related", lambda: self.dz.related(uri))

    def top_of(self, uri: str) -> list | None:
        page = self.dz.get("artist:" + uri)
        if page is not None:
            return page.get("tracks") or []
        return self._dz_part("top:" + uri, "tracks", lambda: self.dz.top(uri))

    def radio_of(self, uri: str) -> list | None:
        return self._dz_part("radio:" + uri, "tracks", lambda: self.dz.radio(uri))

    def mix_waits(self, key: str, waiting: bool) -> bool:
        """Whether a mix still waits for its reads: shown once all are in, or after MIX_PATIENCE with
        what there is, never half-built (a list that grew while you looked at it moved under the mouse)."""
        if key not in self._mix_asked:
            QTimer.singleShot(int(MIX_PATIENCE * 1000) + 100, self.v.update)
        first = self._mix_asked.setdefault(key, time.monotonic())
        return waiting and time.monotonic() - first < MIX_PATIENCE

    def mix_data(self, uri: str) -> dict | None:
        """A mix's songs, put together from the play log and the catalogue; None while it is."""
        key = uri.split("mild:mix:", 1)[-1]
        held = self._mixes.get(key)
        if held is not None:
            return held
        # The same order every time the page is drawn (and all day): an unseeded pick
        # reshuffled the list on every frame while it was being put together.
        rnd = lambda: random.Random(f"{key}|{time.strftime('%Y-%m-%d')}")
        liked = {AP.title_of(x) + "|" + AP.artist_of(x) for x in self.liked_rows}
        tops = self.log.top_artists(int(self.v.home_look or 30), 20)
        most = max([n for _a, n in tops] or [1])
        fav = {AP.norm(a): n / most for a, n in tops}
        banned = self.banned_keys()
        mine = lambda r: dict(_row_of(r), kind="track")
        if key == "repeat":
            tracks = [mine(r) for r, _n in self.log.top_songs(30, 50)]
            got = {"name": "On Repeat", "sub": "The songs you have played most this month", "tracks": tracks}
        elif key.startswith("artist:"):
            name = key[7:]
            a = self.artist_found(name)
            if a is None:
                return None
            au = a.get("uri") or ""
            radio = self.radio_of(au) if au else []
            if radio is None:                       # the mix's own radio: always waited for
                return None
            # Its radio fused with three related artists' radios: the songs several of them carry
            # lead, and there are enough to fill it (one radio of ~25-40 at two per artist was ~15).
            rel = self.related_of(au) if au else []
            near = [self.radio_of(ra["uri"]) for ra in (rel or [])[:3] if ra.get("uri")]
            if self.mix_waits(key, rel is None or any(r is None for r in near)):
                return None
            near = [r for r in near if r]
            pool = AP.fuse([radio] + near, [1.0] + [0.45] * len(near)) if near else radio
            # Yours by them: the most played and the liked, a day's twelve of them in a day's order,
            # so the mix does not open on the same song every time.
            who = AP.norm(name)
            own, have = [], set()
            for t in [mine(r) for r, _n in self.log.top_songs(365, 200)] + \
                     [dict(x, kind=x.get("kind") or "track") for x in self.liked_rows]:
                ks = AP.keys(t)
                if AP.artist_of(t) == who and not ks & have:
                    own.append(t); have |= ks
            r_ = rnd()
            own = own[:24]
            own = r_.sample(own, min(12, len(own)))
            fresh = AP.pick([dict(t, kind="track") for t in pool], 30, name,
                            have, set(), banned, liked, fav, wbw=self.kind_of,
                            prefer_wbw=bool(self.v.home_prefer_wbw), rnd=r_)
            tracks, i, j = [], 0, 0
            while i < len(own) or j < len(fresh):          # one of yours, then two like them
                if i < len(own):
                    tracks.append(own[i]); i += 1
                tracks += fresh[j:j + 2]; j += 2
            got = {"name": f"{name} Mix", "sub": f"Your songs by {name}, and ones like them", "tracks": tracks}
        elif key == "new":
            # The log keeps names as played ("Beyoncé"), the catalogue's are norm'd ("beyonce"):
            # compared raw, artists you play came back as new.
            heard_a = {AP.norm(x) for x in self.log.heard_artists()} | {AP.artist_of(x) for x in self.liked_rows}
            score, near_of, waiting = {}, {}, False
            for name in self.taste()[:5]:
                a = self.artist_found(name)
                if a is None:
                    waiting = True
                    continue
                if not a.get("uri"):
                    continue
                rel = self.related_of(a["uri"])
                if rel is None:
                    waiting = True
                    continue
                rank = 0
                for ra in rel:
                    n_ = AP.norm(ra.get("name", ""))
                    if not ra.get("uri") or not n_ or n_ in heard_a or f"*|{n_}" in banned:
                        continue
                    # Ranked by fusion: an artist near several of yours is nearer your taste than one
                    # near only the first (the list was your top artist's neighbours and little else).
                    score[ra["uri"]] = score.get(ra["uri"], 0.0) + 1.0 / (AP.RRF_K + rank)
                    near_of.setdefault(ra["uri"], name)
                    rank += 1
            per = []
            for u in sorted(score, key=lambda u: -score[u])[:24]:
                songs = self.top_of(u)              # one ask each, where the artist page was four
                if songs is None:
                    waiting = True
                    continue
                per.append([dict(t, kind="track", why=f"Near {near_of[u]}") for t in songs[:3]])
            if self.mix_waits(key, waiting):
                return None
            # Each artist's best song first, then their second: one artist's three did not sit together.
            cands = [s[i] for i in range(3) for s in per if i < len(s)]
            heard = {k for r in self.log.recent(200) for k in AP.keys(r)}
            tracks = AP.pick(cands, 30, "", heard, set(), banned, liked, fav, wbw=self.kind_of,
                             prefer_wbw=bool(self.v.home_prefer_wbw), rnd=rnd())
            got = {"name": "Something New", "sub": "Artists near yours that you have not played yet", "tracks": tracks}
        else:
            return None
        got = dict(got, uri=uri, mine=False, owner="Mild Lyrics", total=len(got["tracks"]),
                   art=(got["tracks"][0].get("art", "") if got["tracks"] else ""), mix=True)
        self._mixes[key] = got
        return got

    def pick_cards(self, p, x, y, w, picks: list) -> float:
        S = self.S
        cols = {"L": 4, "M": 3, "S": 2, "XS": 1}[self.bp]
        gap = S(20)
        cw = (w - gap * (cols - 1)) / cols
        bot = S(72)
        for i, it in enumerate(picks[:cols]):
            cx = x + i * (cw + gap)
            self.text(p, QRectF(cx, y, cw, S(20)), it.get("label", ""), 13.5, W_.Medium, self.a(0.62))
            r = QRectF(cx, y + S(26), cw, cw + bot)
            col = QColor(it.get("colour") or "#3a2a3a")
            path = QPainterPath()
            path.addRoundedRect(r, S(10), S(10))
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            self.cover(p, QRectF(r.x(), r.y(), cw, cw), it.get("art", ""), 0, it.get("name", ""))
            band = QRectF(r.x(), r.y() + cw, r.width(), bot)
            p.fillRect(band, QColor(col.red(), col.green(), col.blue(), 240))
            self.wrap(p, band.x() + S(16), band.y() + S(12), band.width() - S(32), it.get("sub", ""), 13.5,
                      W_.Medium, self.a(0.92), rows=2, lh=1.3)
            p.restore()
            p.setPen(QPen(self.a(0.16 if self.hot("item", it) else 0.08), 1))
            p.drawRoundedRect(r, S(10), S(10))
            self.hit("item", it, r)
        return y + S(26) + cw + bot

    def np_card(self, p, x, y, w) -> float:
        """The now-playing card with three lines of the lyric and what is up next."""
        S, v = self.S, self.v
        it = self.np_item()
        two = self.bp in ("L", "M")
        h = S(316 if self.bp == "L" else 290)
        r = QRectF(x, y, w, h)
        self.rr(p, r, S(14), self.a(0.06), self.a(0.10))
        lw = w * 0.56 if two else w
        side = h - S(56)
        art = QRectF(r.x() + S(28), r.y() + S(28), side, side)
        if v.art_full is not None and not self.player.active:
            path = QPainterPath()
            path.addRoundedRect(art, S(10), S(10))
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            p.drawPixmap(art, v.art_full, QRectF(v.art_full.rect()))
            p.restore()
        else:
            self.cover(p, art, it["art"], S(10), it["name"])
        tx = art.right() + S(28)
        tw = r.x() + lw - tx - S(24)
        ty = art.y()
        who = self.follow_label().replace("Following ", "").replace("Pinned to ", "").upper()
        self.text(p, QRectF(tx, ty, tw, S(20)), f"NOW PLAYING · {who}", 13, W_.Bold, self.a(0.62))
        ty += S(22)
        big = 40 if self.bp == "L" else 32
        name = it["name"] or "Nothing playing"
        while big > 22 and self.fm(big, W_.Black).horizontalAdvance(name) > tw:
            big -= 2
        self.text(p, QRectF(tx, ty, tw, S(big * 1.25)), name, big, W_.Black)
        ty += S(big * 1.25)
        self.text(p, QRectF(tx, ty, tw, S(22)), self.who(it), 15, W_.Medium, self.a(0.62))
        ty += S(34)
        cur, nxt, _f = self.mini_lines()
        prev = ""
        lines = v.lines or []
        if lines and cur:
            for i, ln in enumerate(lines):
                if ln.get("text") == cur and i:
                    prev = lines[i - 1].get("text", "")
                    break
        _acc, light = self.accent()
        self.text(p, QRectF(tx, ty, tw, S(24)), prev, 15, W_.Bold, self.a(0.3))
        self.text(p, QRectF(tx, ty + S(24), tw, S(32)), cur, 22, W_.Black, light)
        self.text(p, QRectF(tx, ty + S(58), tw, S(24)), nxt, 15, W_.Bold, self.a(0.3))
        by = art.bottom() - S(40)
        b = self.button(p, tx, by, "Open lyrics", "lyrics", icon="mic", style="accent")
        if it.get("uri"):
            self.button(p, b.right() + S(8), by, "This song", "act", "this_song")
        if two:
            ux = r.x() + lw
            p.fillRect(QRectF(ux, r.y() + S(16), 1, h - S(32)), self.a(0.08))
            lx, rx = ux + S(24), r.right() - S(24)
            uw = rx - lx
            self.text(p, QRectF(lx, r.y() + S(24), uw, S(28)), "Up next", 19, W_.Black)
            fq = self.fm(14, W_.DemiBold)
            qr = QRectF(rx - fq.horizontalAdvance("Queue"), r.y() + S(24), fq.horizontalAdvance("Queue"), S(28))
            self.text(p, qr, "Queue", 14, W_.DemiBold, self.a(0.95 if self.hot("nav", "queue") else 0.62), elide=False)
            self.hit("nav", "queue", qr)
            rows = self.upnext()
            fit = max(1, int((r.bottom() - S(16) - (r.y() + S(62))) // S(54)))
            yy = r.y() + S(62)
            for q in rows[:fit]:
                rr = QRectF(lx - S(8), yy, uw + S(16), S(52))
                if self.hot("item", q):
                    self.rr(p, rr, S(8), self.a(0.06))
                self.cover(p, QRectF(lx, rr.y() + S(6), S(40), S(40)), q.get("art", ""), S(6),
                           q.get("name", ""), label=False)
                kl = KIND_LABEL.get(self.kind_of(q) or "", "")
                bw = (self.fm(12.5, W_.DemiBold).horizontalAdvance(kl) + S(26)) if kl else 0
                tw_ = uw - S(52) - bw
                self.text(p, QRectF(lx + S(52), rr.y() + S(5), tw_, S(22)), q.get("name", ""), 15, W_.Bold)
                self.text(p, QRectF(lx + S(52), rr.y() + S(27), tw_, S(20)), self.who(q), 13, W_.Medium,
                          self.a(0.55))
                if kl:
                    self.badge(p, rx, rr.center().y(), kl, right=True)
                self.hit("item", q, rr)
                yy += S(54)
            if len(rows) > fit:
                more = f"+{len(rows) - fit} more"
                mr = QRectF(lx, yy, uw, S(22))
                self.text(p, mr, more, 13.5, W_.DemiBold, self.a(0.55))
                self.hit("nav", "queue", mr)
            if not rows:
                self.text(p, QRectF(lx, yy, uw, S(24)), "Nothing queued", 14, W_.Medium, self.a(0.55))
        return r.bottom()

    def upnext(self) -> list[dict]:
        if self.player.active:
            q = self.player.queue[self.player.idx + 1:]
            return [self.local_item(t) for t in q]
        if time.monotonic() - getattr(self.v, "queue_at", 0) > 20:
            self.v.fetcher.request_queue()
            self.v.queue_at = time.monotonic()
        return [dict(r, kind="track", name=r.get("name", "")) for r in (self.v.queue_items or [])]

    def mini_list(self, p, x, y, w, title: str, note: str, rows: list, numbers: bool, see: str) -> float:
        S = self.S
        top = y
        y += S(18)
        self.text(p, QRectF(x + S(20), y, w - S(40), S(28)), title, 19, W_.Black)
        self.text(p, QRectF(x + S(20), y, w - S(40), S(28)), note, 13.5, W_.Medium, self.a(0.55),
                  Qt.AlignmentFlag.AlignRight)
        y += S(40)
        if not rows:
            y += self.wrap(p, x + S(20), y, w - S(40), "Nothing here yet." if see != "lyrics" else
                           "Word-by-word TTMLs you save or make land here.", 14, W_.Medium, self.a(0.55))
        for i, r in enumerate(rows):
            rr = QRectF(x + S(10), y, w - S(20), S(52))
            if not self.vis(rr):
                y += S(54)
                continue
            if self.hot("item", r):
                self.rr(p, rr, S(8), self.a(0.06))
            cx = rr.x() + S(8)
            if numbers:
                self.text(p, QRectF(cx, rr.y(), S(24), rr.height()), str(i + 1), 14.5, W_.DemiBold, self.a(0.55))
                cx += S(28)
            self.cover(p, QRectF(cx, rr.y() + S(6), S(40), S(40)), r.get("art", ""), S(6), r.get("name", ""),
                       label=False)
            cx += S(52)
            chip = r.get("_chip") or KIND_LABEL.get(self.kind_of(r) or "", "")
            cw_ = self.fm(12.5, W_.DemiBold).horizontalAdvance(chip) + S(30) if chip else 0
            self.text(p, QRectF(cx, rr.y() + S(5), rr.right() - cx - cw_, S(22)), r.get("name", ""), 15, W_.Bold)
            self.text(p, QRectF(cx, rr.y() + S(27), rr.right() - cx - cw_, S(20)), self.who(r), 13,
                      W_.Medium, self.a(0.55))
            if chip:
                self.badge(p, rr.right() - S(8), rr.center().y(), chip, right=True)
            self.hit("item", r, rr)
            y += S(54)
        y += S(14)
        self.rr(p, QRectF(x, top, w, y - top), S(14), self.a(0.04), self.a(0.10))
        return y

    # ------------------------------------------------------- suggestions
    def recs_empty(self, mode: str) -> str:
        if mode == "history" and not self.log.load():
            if self.online and not (self.v.discover or {}).get("songs") and not self.v.discover_at:
                return "Looking for songs…"
            return "Nothing logged yet. Play a few songs and this fills in from what you listen to."
        return "Looking for songs…"

    def build_recs(self) -> None:
        """Suggestions for the current mode, from the play log and the catalogue's artist pages
        (Spotify's, else Deezer's)."""
        mode = self.v.home_mode
        now = time.monotonic()
        if now - self._recs_at.get(mode, -1e9) < 30 and self._recs.get(mode):
            return
        self._recs_at[mode] = now
        v, spot = self.v, self.spot
        look = int(v.home_look or 30)
        hidden = self.hidden()
        hidden_a = self.hidden_artists()
        skips = self.log.skipped() if v.home_drop_skips else set()
        heard = self.log.heard()
        heard_a = self.log.heard_artists()
        recent = {(r.get("title", "").lower() + "|" + r.get("artist", "").lower())
                  for r in self.log.since(3)}
        meta = v.clock.meta or {}
        playing = (AP.norm(meta.get("title", "")), AP.norm((meta.get("artist") or "").split(",")[0]))
        out: list[dict] = []
        seen = set()

        def add(t: dict, why: str) -> None:
            key = (t.get("name", "").lower() + "|" + t.get("sub", "").lower())
            if (key in seen or key in hidden or key in skips or not t.get("uri") or AP.artist_of(t) in hidden_a
                    or t.get("uri") == f"spotify:track:{v.clock.tid}"
                    or (AP.norm(t.get("name", "")), AP.artist_of(t)) == playing):
                return
            if not v.home_unplayed and key not in heard:
                return
            seen.add(key)
            out.append(dict(t, kind="track", why=why))

        def artist_rows(uri: str) -> dict | None:
            src = self.src(uri)
            got = src.get("artist:" + uri)
            if got is None:
                src.artist(uri, first=False)            # suggestions: never ahead of a page
            return got

        note = ""
        if mode == "history":
            tops = self.log.top_artists(look, 5)
            if tops:
                note = (f"From {look} days of plays and skips. Most played: "
                        + ", ".join(a for a, _n in tops[:3]))
                uris = self.artist_uris()
                for name, n in tops:
                    uri = self.artist_uri(name, uris)
                    got = artist_rows(uri) if uri else None
                    days = self.log.days_played(name, 14)
                    for t in (got or {}).get("tracks", [])[:6]:
                        k = t["name"].lower() + "|" + t["sub"].lower()
                        if k in recent:
                            continue
                        pl = self.log.plays_of(t["name"], name, look, line=t.get("sub") or name)
                        why = (f"{name} · {n} plays in {look} days" if not pl else
                               f"{name} · played on {days} of the last 14 days" if days > 2 else
                               f"{name} · {pl} plays, no skips")
                        if k not in heard:
                            why = f"{name} · not played yet"
                        add(t, why)
                        if sum(1 for o in out if o["sub"].startswith(name)) >= 2:
                            break
                for name, _n in tops[:3]:
                    uri = self.artist_uri(name, uris)
                    got = self.src(uri).get("artist:" + uri) if uri else None
                    for rel in (got or {}).get("related", [])[:2]:
                        rg = artist_rows(rel["uri"])
                        for t in (rg or {}).get("tracks", [])[:1]:
                            add(t, f"Spotify’s pick near {name}" if self.online else f"Near {name}")
            else:
                d = v.discover or {}
                seed = d.get("seed") or ""
                note = (f"From Spotify’s play history, while this computer’s own log fills up"
                        + (f" · because you played {seed}" if seed else ""))
                for t in d.get("songs") or []:
                    add(dict(t, artists=[]), f"Because you played {seed}" if seed else "From your history")
        elif mode == "song":
            title = meta.get("title", "this song")
            note = f"Like {title} — from the playing song only"
            names = [a for a in meta.get("artists") or [] if a] or credit_names(meta.get("artist") or "")
            sugg = v.suggest if self.online and suggest_fits(v.suggest, names) else None
            if not sugg:
                # without Spotify, or Spotify's own player on another song: the credited artists' pages
                uris = self.artist_uris()
                pages = [artist_rows(u) for u in (self.artist_uri(n, uris) for n in names[:3]) if u]
                sugg = {"top": [t for g in pages for t in (g or {}).get("tracks", [])[:5]],
                        "related": [r for g in pages for r in (g or {}).get("related", [])[:4]][:4]}
            for t in sugg.get("top") or []:
                add(dict(t, artists=[]) if sugg is v.suggest else t, "Same artist")
            for rel in (sugg.get("related") or [])[:4]:
                rg = artist_rows(rel["uri"])
                for t in (rg or {}).get("tracks", [])[:2]:
                    add(t, f"Similar to {title}")
        else:
            note = "Artists you have not played, near your taste"
            tops = self.log.top_artists(look, 4) or []
            uris = self.artist_uris()
            for name, _n in tops:
                uri = self.artist_uri(name, uris)
                got = artist_rows(uri) if uri else None
                for rel in (got or {}).get("related", [])[:4]:
                    if rel["name"].lower() in heard_a:
                        continue
                    rg = artist_rows(rel["uri"])
                    for t in (rg or {}).get("tracks", [])[:1]:
                        add(t, f"New to you · near {name}")
            if not tops:
                for t in (v.discover or {}).get("songs") or []:
                    if t.get("sub", "").lower() not in heard_a:
                        add(dict(t, artists=[]), "New to you")
        if v.home_prefer_wbw:
            out.sort(key=lambda t: 0 if self.kind_of(t) in ("w", None) else 1)
        self._recs[mode] = out[:12]
        self._recs_note[mode] = note
        if not out:
            self._recs_at[mode] = now - 25

    def artist_uris(self) -> dict[str, str]:
        """Artist name -> Spotify uri, from what is known: liked songs, the feed, Spotify's history."""
        out = {}
        for r in self.liked_rows:
            for a in r.get("artists") or []:
                if a.get("uri"):
                    out.setdefault(a["name"].lower(), a["uri"])
        for a in self.spot.get("artists") or []:
            out.setdefault(a.get("name", "").lower(), a.get("uri", ""))
        return out

    def artist_face(self, name: str, known: dict) -> tuple[str, str]:
        """(uri, picture) for an artist known only by name: Deezer's picture (see SS.Faces);
        with Spotify up, its page where the uri is `known`, else found by name on a click."""
        f = self.faces.get(name) or {}
        uri = (known.get(name.lower(), "") if self.online else f.get("uri", ""))
        return uri, f.get("art", "")

    def artist_uri(self, name: str, known: dict) -> str:
        """An artist's uri by name: from what is known, else the catalogue's search (asked once)."""
        uri = known.get(name.lower())
        if uri and (self.online or not uri.startswith("spotify:")):     # Spotify's pages need Spotify
            return uri
        got = self.cat.found(name)
        if got is None:
            self.cat.lookup(name)
            return ""
        a = SS.best_artist(got.get("artists") or [], name)
        return a["uri"] if a else ""

    def recents(self, n: int) -> list[dict]:
        rows, seen = [], set()
        for r in self.log.recent(80):
            r = self.local_history(r)
            k = (r.get("title", "") + "|" + r.get("artist", "")).lower()
            if k in seen:
                continue
            seen.add(k)
            rows.append(_row_of(r))
            if len(rows) >= n:
                return rows
        for t in self.v.recents_tracks or []:
            k = (t.get("name", "") + "|" + t.get("sub", "")).lower()
            if k in seen:
                continue
            seen.add(k)
            rows.append(dict(t, kind="track", artists=[]))
            if len(rows) >= n:
                break
        return rows

    def rediscover(self) -> list[tuple[str, str, list[dict]]]:
        """The play log's own shelves as (title, note, rows): around this date before, and
        songs played a lot and then not at all. Worked out again when the log grows."""
        v = self.v
        if not (v.home_shelf_then or v.home_shelf_faded):
            return []
        key = (self.log.rev, time.strftime("%Y-%m-%d"), v.home_shelf_then, v.home_shelf_faded)
        if self.__dict__.get("_redisc_key") != key:
            rows, out = self.log.load(), []
            ago, then = PLG.on_this_day(rows) if v.home_shelf_then else ("", [])
            if then:
                out.append(("On this day", f"What you played around this date {ago}",
                            [_row_of(self.local_history(r)) for r in then]))
            gone = PLG.faded(rows) if v.home_shelf_faded else []
            if len(gone) >= 3:
                out.append(("Rediscover", "Played a lot, then not for two months",
                            [_row_of(self.local_history(r)) for r in gone]))
            self._redisc_key, self._redisc = key, out
        return self._redisc

    def chart_rows(self, which: str) -> list[dict] | None:
        cat = self.cat
        got = cat.get("pl:" + cat.chart_uri(which))
        if got is None:
            cat.chart(which)
            return None
        uri = got.get("uri", "")
        return [dict(t, kind="track", _ctx=uri) for t in got.get("tracks") or []]

    def wbw_rows(self) -> list[dict]:
        return [dict(r, _chip=r["_x"][0]) for r in self.lyric_files() if r.get("_k") == "w"]

    # =============================================================== Search
    def search_changed(self) -> None:
        self.sel = -1
        if self.offline:                    # offline: this computer's songs, nothing asked
            return
        self._q_timer.start()
        self.v.wind_genius(self.v.bq_field.text)

    def run_search(self) -> None:
        q = self.v.bq_field.text.strip()
        if len(q) >= 2 and not self.offline:
            self.search_src(q).search(q)
            if len(q.split()) >= 3 and self.search_src(q) is not self.links:
                self.lyr_q.search(q)        # a line, maybe: Apple's search reads lyrics loosely

    def search_key(self, ev) -> bool:
        v = self.v
        k = ev.key()
        songs = self._s_songs if hasattr(self, "_s_songs") else []
        if k == Qt.Key.Key_Down:
            self.sel = min(len(songs) - 1, self.sel + 1)
            return True
        if k == Qt.Key.Key_Up:
            self.sel = max(-1, self.sel - 1)
            return True
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            q = v.bq_field.text.strip()
            if q:
                self.remember_q(q)
            if 0 <= self.sel < len(songs):
                self.play(songs[self.sel])
            elif getattr(self, "_s_top", None):
                self.open_item(self._s_top)
            return True
        used, changed = v.field_key(v.bq_field, ev)
        if used:
            if changed:
                self.search_changed()
            return True
        return False

    def remember_q(self, q: str) -> None:
        was = [x for x in str(self.v.home_recent_q or "").split("\n") if x and x.lower() != q.lower()]
        self.v.home_recent_q = "\n".join([q] + was[:7])

    def page_search(self, p, x, y, w, L) -> float:
        S, v = self.S, self.v
        fld = v.bq_field
        box = QRectF(x, y, w, S(52))
        self.rr(p, box, S(12), self.a(0.08), self.a(0.14))
        self.icon(p, "search", QRectF(box.x() + S(16), box.center().y() - S(10), S(20), S(20)), self.a(0.62))
        f = self.font(19, W_.DemiBold)
        p.setFont(f)
        p.setPen(INK)
        from PyQt6.QtGui import QFontMetricsF
        v._paint_field(p, fld, QRectF(box.x() + S(48), box.y() + S(8), box.width() - S(100), box.height() - S(16)),
                       QFontMetricsF(f), "Songs, artists, albums or a line you remember")
        q = fld.text.strip()
        if q:
            xb = QRectF(box.right() - S(42), box.center().y() - S(14), S(28), S(28))
            self.rr(p, xb, S(14), self.a(0.18 if self.hot("act", "clear_q") else 0.10))
            self.icon(p, "x", xb.adjusted(S(8), S(8), -S(8), -S(8)))
            self.hit("act", "clear_q", xb)
        y = box.bottom() + S(16)
        if not q:
            return self.search_empty(p, x, y, w)
        offline = self.offline
        src = self.search_src(q)
        got = {} if offline else src.found(q) or {}
        if not got and not offline and len(q) >= 2 and src.age("search:" + q) > 600 \
                and not self._q_timer.isActive():
            self._q_timer.start()
        songs = [dict(t, kind="track") for t in got.get("tracks") or []]
        if offline:
            songs = self.here_matches(q)
        elif not songs and src is not self.links:
            songs = self.own_matches(q)
        artists = got.get("artists") or []
        albums = got.get("albums") or []
        lyr = self.lyric_hits(q)
        lifted = self.line_song(q, songs, lyr, src)
        if lifted is not None:
            songs = [lifted] + [s_ for s_ in songs if s_ is not lifted and s_.get("uri") != lifted.get("uri")]
        self._s_songs = songs
        tab = self.search_tab
        short = self.bp in ("XS", "S")
        self.seg(p, x, y, [(t, "Local" if short and t == "On this computer" else t) for t in SEARCH_TABS], tab,
                 "stab", px=14.5)
        y += S(56)
        if tab == "On this computer":
            mine = self.by_sort("search_here", songs if offline else self.here_matches(q))
            if not mine:
                return self.empty(p, x, y, w, f"Nothing on this computer for “{q}”.")
            return self.table(p, x, y, w, mine, extra=["ALBUM"], numbers=True, context=mine, sort="search_here")
        if tab == "YouTube" and offline:
            return self.empty(p, x, y, w, "You're offline: YouTube is searched once you're back online.")
        if not (songs or artists or albums or lyr):
            busy = len(q) >= 2 and ("search:" + q) not in src.data and not offline
            say = ("Reading the link…" if busy and src is self.links else "Searching…" if busy else
                   f"Nothing on this computer for “{q}” (you're offline)" if offline else
                   f"Couldn’t read that link: {got['error']}" if got.get("error") else f"Nothing found for “{q}”")
            self.text(p, QRectF(x, y, w, S(30)), say, 17, W_.Bold, self.a(0.62))
            return y + S(40)
        top = lifted or got.get("top_item")
        if top is None and got.get("top"):
            top = next((a for a in artists + albums + songs if a.get("uri") == got["top"]), None)
        top = top or (artists[0] if artists and artists[0]["name"].lower().startswith(q.lower()) else
                      songs[0] if songs else None)
        if top and top.get("kind") == "artist" and songs and not self.sings(top, songs[:10]):
            top = songs[0]                  # an artist merely named like the song, singing none of these
        self._s_top = top
        for i, s_ in enumerate(songs):
            s_["_i"] = i
        if tab == "Top results":
            two = self.bp in ("L", "M")
            if top is not None:
                lw = w * 0.56 if two else w
                yh = self.head(p, x, y, lw, "Top result")
                card = QRectF(x, yh, lw, S(276))             # 16 between the kind line and Play
                self.rr(p, card, S(14), self.a(0.10 if self.hot("item", top) else 0.06), self.a(0.10))
                rnd = top.get("kind") == "artist"
                self.cover(p, QRectF(card.x() + S(22), card.y() + S(22), S(112), S(112)), top.get("art", ""),
                           S(8), top.get("name", ""), round_=rnd)
                self.text(p, QRectF(card.x() + S(22), card.y() + S(146), lw - S(44), S(40)), top.get("name", ""),
                          30, W_.Black)
                kind = {"artist": "Artist", "album": "Album", "track": "Song", "playlist": "Playlist",
                        "genre": "Genre"}.get(
                    top.get("kind"), "")
                self.text(p, QRectF(card.x() + S(22), card.y() + S(186), lw - S(44), S(22)),
                          kind + (f" · {top['sub']}" if top.get("sub") and kind != "Artist" else ""), 14.5,
                          W_.Medium, self.a(0.62))
                self.hit("item", top, card)
                self.button(p, card.x() + S(22), card.bottom() - S(52), "Play", "play_item", top, icon="play",
                            style="primary")
                if two:
                    sx = x + lw + S(24)
                    sw = w - lw - S(24)
                    yy = self.head(p, sx, y, sw, "Songs", link="See all", link_kind="stab", link_arg="Songs")
                    self.table(p, sx, yy - S(12), sw, songs[:4], numbers=False, panel=False, context=[])
                    y = max(card.bottom(), yy + S(4 * 62)) + S(30)
                else:
                    y = card.bottom() + S(30)
                    y = self.head(p, x, y, w, "Songs", link="See all", link_kind="stab", link_arg="Songs")
                    y = self.table(p, x, y, w, songs[:4], numbers=False, panel=False, context=[]) + S(20)
            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
            ties = self.ties_of(top)
            if ties:
                y = self.head(p, x, y, w, f"Connected to {self.tie_name(top)}")
                y = self.tiles(p, x, y, w, ties, cols, round_=True, lines=2, max_rows=1) + S(20)
            if artists:
                y = self.head(p, x, y, w, "Artists", link="See all", link_kind="stab", link_arg="Artists")
                y = self.tiles(p, x, y, w, artists, cols, round_=True, lines=1, max_rows=1) + S(20)
            if albums:
                y = self.head(p, x, y, w, "Albums", link="See all", link_kind="stab", link_arg="Albums")
                y = self.tiles(p, x, y, w, albums, cols, max_rows=1) + S(20)
            if lyr:
                y = self.head(p, x, y, w, "In lyrics", link="See all", link_kind="stab", link_arg="Lyrics")
                y = self.lyric_list(p, x, y, w, lyr[:3])
            return y
        if tab == "Songs":
            songs = self.by_sort("search", [s_ if s_.get("_x") else dict(s_, _x=[s_.get("album", "")])
                                            for s_ in songs])
            return self.table(p, x, y, w, songs, extra=["ALBUM"] if songs else [], numbers=True, context=[],
                              sort="search") if songs else self.empty(p, x, y, w, "No songs.")
        if tab == "YouTube":
            yt = self.yt.found(q)
            if yt is None:
                if not self.yt.age("search:" + q) < 1e8:
                    self.yt.search(q)
                return self.empty(p, x, y, w, "Asking YouTube…")
            rows = [dict(t, _x=[f"{t['plays']:,} views" if t.get("plays") else ""]) for t in yt.get("tracks") or []]
            if not rows:
                return self.empty(p, x, y, w, "Nothing on YouTube for that.")
            return self.table(p, x, y, w, rows, extra=["VIEWS"], numbers=True, context=[])
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        if tab == "Artists":
            have = {a_.get("uri") for a_ in artists}
            more = [t_ for t_ in self.ties_of(top) if t_.get("uri") not in have]
            return self.tiles(p, x, y, w, artists + more, cols, round_=True, lines=1)
        if tab == "Albums":
            return self.tiles(p, x, y, w, albums, cols)
        return self.lyric_list(p, x, y, w, lyr) if lyr else self.empty(
            p, x, y, w, "No lyric found with that line yet. Apple Music and Genius are asked once you stop typing.")

    @staticmethod
    def tie_name(top: dict | None) -> str:
        """Whose ties the Connected row shows: the top artist, or the top album's artist."""
        if not top:
            return ""
        if top.get("kind") == "artist":
            return top.get("name", "")
        if top.get("kind") == "album":
            return ((top.get("artists") or [{}])[0] or {}).get("name", "")
        return ""

    def ties_of(self, top: dict | None) -> list[dict]:
        """Artists tied to the top result's by band membership (stream_source.artist_links): Fort
        Minor's Mike Shinoda, and Linkin Park through him. [] while MusicBrainz is asked."""
        name = self.tie_name(top)
        if not name or self.offline:
            return []
        return [dict(t_, kind="artist") for t_ in self.ties.get(name) or []]

    @staticmethod
    def sings(artist: dict, songs: list[dict]) -> bool:
        """Whether any of `songs` credits `artist`, by uri or by name."""
        uri, name = artist.get("uri", ""), SS.norm(artist.get("name", ""))
        for s in songs:
            cred = s.get("artists") or [{"name": n} for n in str(s.get("sub", "")).split(", ")]
            if any((uri and a.get("uri") == uri) or SS.norm(a.get("name", "")) == name for a in cred):
                return True
        return False

    def here_matches(self, q: str) -> list[dict]:
        """This computer's files whose title, artist or album hold every word of `q`."""
        words = SS.norm(q).split()
        out = []
        for t in self.lib.tracks:
            if not t.get("path"):
                continue
            hay = SS.norm(" ".join((t.get("title", ""), t.get("artist", ""), t.get("album", ""))))
            if all(w_ in hay for w_ in words):
                it = self.local_item(t)
                it["_x"] = [t.get("album", "")]
                it["_on"] = self.player.current is t
                out.append(it)
        return out

    def own_matches(self, q: str) -> list[dict]:
        """Songs already here that answer `q`, shown while the catalogue is asked."""
        n = q.lower()
        out, seen = [], set()
        pool = list(self.liked_rows) + [_row_of(r) for r in self.log.recent(300)] + \
            [self.local_item(t) for t in self.lib.tracks]
        for r in pool:
            name, sub = r.get("name", ""), r.get("sub", "")
            k = (name + "|" + sub).lower()
            if k in seen or (n not in name.lower() and n not in sub.lower()):
                continue
            seen.add(k)
            out.append(r)
            if len(out) >= 8:
                break
        return out

    def search_empty(self, p, x, y, w) -> float:
        S = self.S
        qs = [x_ for x_ in str(self.v.home_recent_q or "").split("\n") if x_]
        if qs:
            y = self.head(p, x, y, w, "Recent searches")
            cx = x
            for q in qs[:8]:
                fm = self.fm(15, W_.DemiBold)
                bw = fm.horizontalAdvance(q) + S(32)
                if cx + bw > x + w:
                    break
                r = QRectF(cx, y, bw, S(36))
                self.rr(p, r, S(18), self.a(0.14 if self.hot("recent_q", q) else 0.08))
                self.text(p, r, q, 15, W_.DemiBold, INK, Qt.AlignmentFlag.AlignHCenter, elide=False)
                self.hit("recent_q", q, r)
                cx += bw + S(8)
            y += S(60)
        y = self.head(p, x, y, w, "Ways to search")
        tips = [("Search a line", "Words you half remember, in order; saved lyrics and Genius are searched too",
                 "lovely"),
                ("Only word-by-word", "The Songs tab marks which have line timing only", ""),
                ("Artists and albums", "Mixed into Top results, or a tab each", "")]
        cols = 3 if self.bp in ("L", "M") else 1
        cw = (w - S(16) * (cols - 1)) / cols
        fm = self.fm(13.5, W_.Medium)
        lines = max(1, max(int(fm.horizontalAdvance(s_) // max(1.0, cw - S(40))) + 1 for _t, s_, _q in tips))
        ch = S(62) + lines * fm.height() * 1.35
        for i, (t, s_, q) in enumerate(tips):
            r, c = divmod(i, cols)
            card = QRectF(x + c * (cw + S(16)), y + r * (ch + S(14)), cw, ch)
            self.rr(p, card, S(12), self.a(0.10 if self.hot("recent_q", q or t) else 0.06), self.a(0.10))
            self.text(p, QRectF(card.x() + S(18), card.y() + S(16), cw - S(36), S(24)), t, 16, W_.Bold)
            self.wrap(p, card.x() + S(18), card.y() + S(44), cw - S(36), s_, 13.5, W_.Medium, self.a(0.62), rows=4)
            if q:
                self.hit("recent_q", q, card)
        return y + ((len(tips) + cols - 1) // cols) * (ch + S(14))

    def lyric_hits(self, q: str) -> list[dict]:
        if len(q) < 3:
            return []
        out = []
        for h in self.v.index.search(q, self.v.clock.tid, limit=12):
            if h.get("why") == "name":
                continue
            out.append({"kind": "track", "uri": f"spotify:track:{h.get('id', '')}", "name": h.get("title") or "",
                        "sub": h.get("artist", ""), "line": h.get("line", ""), "art": "", "held": True})

        def pair(name: str, by: str) -> tuple:
            return GR.key(re.sub(r"\s*[\(\[].*?[\)\]]", "", name or "")), GR.key(re.split(r",|&", by or "")[0])
        known = {pair(o["name"], o["sub"]) for o in out}
        for t in (self.lyr_q.found(q) or []) if not self.offline else []:
            if pair(t.get("name", ""), t.get("sub", "")) not in known:
                known.add(pair(t.get("name", ""), t.get("sub", "")))
                out.append(dict(t, kind="track"))
        known |= {(GR.key(o["name"]), GR.key(o["sub"])) for o in out}     # genius_rows' own form too
        for g in self.v.genius_rows(q, known) or []:
            if pair(g.get("title", ""), g.get("artist", "")) in known:
                continue
            out.append({"kind": "genius", "name": g.get("title", ""), "sub": g.get("artist", ""),
                        "line": g.get("line", ""), "art": g.get("art", ""), "genius": g})
        return out

    def line_song(self, q: str, songs: list[dict], lyr: list[dict], src) -> dict | None:
        """A search that is a line from a song: that song, found by its name, to lead the results.
        The catalogue matches the words alone ("…a sign of the times..." got Everything Suxxx)."""
        line, first = SS.asks_first(q)                      # "…died in your arms original": its first recording
        if src is self.links or len(line.split()) < 4:
            return None
        if any(SS.norm(s_.get("name", "")) == SS.norm(line) for s_ in songs[:5]):
            return None                                     # it is a song's name too
        for hit in lyr[:4]:
            if hit.get("line") and hit.get("name"):
                score, why = GR.score_song(line, hit["name"], hit.get("sub", ""), hit["line"])
                if why == "line" and score >= LINE_LIFT:
                    break
        else:
            return None
        got = self.best_version(q, hit, songs, lyr, src, first)
        if got is None:
            return None                                     # the song is being asked for by its name
        hit, playable = got
        if playable:
            return hit
        title, by = SS.norm(hit["name"]), SS.norm(str(hit.get("sub", "")).split(",")[0])
        odd = SS.odd_take(hit["name"])

        def same(t: dict) -> bool:                          # norm() drops "(Instrumental)": not its take
            return SS.norm(t.get("name", "")) == title and by in SS.norm(t.get("sub", "")) \
                and (odd or not SS.odd_take(t.get("name", "")))

        def pick(ts: list) -> dict | None:
            """The song's own name untagged first, most played first: Deezer's first "Tainted Love"
            by Soft Cell was a Brooklyn Fire Retouch, its first Bohemian Rhapsody a 27k-play reissue."""
            hits = [t for t in ts if same(t)]
            return max(hits, key=lambda t: (SS.plain_take(t.get("name", "")), t.get("plays", 0))) if hits else None
        lead = pick(songs)
        if lead is not None:
            return lead
        ask = f"{hit['name']} {hit.get('sub', '')}".strip()
        got = src.found(ask)
        if got is None:
            src.lookup(ask)
            return None
        lead = pick(got.get("tracks") or [])
        return dict(lead, kind="track") if lead else None

    def best_version(self, q: str, hit: dict, songs: list[dict], lyr: list[dict], src,
                     first: bool = False) -> tuple[dict, bool] | None:
        """The most played version of the song `hit` is, or with `first` its earliest, among those
        Apple found the typed words in, and whether it is a track of the catalogue searched; None
        while the catalogue is asked for the song by its name. Apple orders by the words alone:
        "woah, i just died in your arms tonight" led with Smokie's cover (39k plays), Cutting Crew's
        own (894k) not in its first five. And the line finds covers in Deezer, not Queen's own
        Bohemian Rhapsody: asked by its name, it has each version's best-known release. A song from
        your own lyrics stays, unless the first recording is asked for; a song that only shares the
        name ("Hello", Lionel Richie's) is no version, Apple not having found the words in it."""
        if hit.get("held") and not first:
            return hit, False
        sung = self.lyr_q.sung_in(q)
        own = SS.title_words(hit.get("name", ""))
        if not sung or not own:
            return hit, False
        ask = " ".join(own)
        got = src.found(ask)
        if got is None:
            src.lookup(ask)
            return None
        named = [dict(t, kind="track") for t in got.get("tracks") or []]
        medley, odd = bool(MEDLEY.search(hit.get("name", ""))), SS.odd_take(hit.get("name", ""))
        kin = [t for t in [hit] + lyr + songs + named
               if t.get("plays") and t.get("uri")
               and SS.lyric_key(t.get("name", ""), str(t.get("sub", ""))) in sung
               and SS.one_song_title(own, SS.title_words(t.get("name", "")))
               and (medley or not MEDLEY.search(t.get("name", "")))
               and (odd or not SS.odd_take(t.get("name", "")))]
        # Spotify's plays are play counts, Deezer's its rank: weighed against their own kind only
        spot = [t for t in kin if str(t["uri"]).startswith("spotify:")]
        kin = spot or kin

        def by(t) -> str:
            return SS.lyric_key("", str(t.get("sub", "")))[1]
        if first:
            # Apple's release dates are the recording's, remasters and best-ofs included (Dolly
            # Parton's 1974 on Ultimate Dolly Parton); a tie goes to the one Apple ranked higher
            fam = sorted(v for v in sung.values() if v[0] != "9999"
                         and SS.one_song_title(own, SS.title_words(v[2]))
                         and (medley or not MEDLEY.search(v[2])))
            if fam:
                _, _, name, artist = fam[0]
                theirs = [t for t in kin if by(t) == by({"sub": artist})]
                if not theirs:          # not among the songs: asked for by its name and artist
                    same = by({"sub": artist}) == by(hit)
                    return (hit if same else {"kind": "track", "name": name, "sub": artist}), False
                kin = theirs
        if not kin:
            return hit, False
        who = by(max(kin, key=lambda t: t["plays"]))       # the most played artist's, then their own recording:
        best = max((t for t in kin if by(t) == who),        # not a rework of it with more plays
                   key=lambda t: (SS.plain_take(t.get("name", "")), t["plays"]))
        if who == by(hit):
            return hit, False               # its own artist's: found by its name and artist, as ever
        here = {str(t.get("uri", "")).split(":")[0] for t in songs + named if t.get("uri")}
        return dict(best, kind="track"), str(best["uri"]).split(":")[0] in here

    def lyric_list(self, p, x, y, w, rows: list) -> float:
        S = self.S
        for r in rows:
            rr = QRectF(x, y, w, S(74))
            self.rr(p, rr, S(10), self.a(0.09 if self.hot("item", r) else 0.05))
            self.cover(p, QRectF(rr.x() + S(14), rr.y() + S(13), S(48), S(48)), r.get("art", ""), S(6),
                       r.get("name", ""), label=False)
            line = (r.get("line") or "").strip()
            self.text(p, QRectF(rr.x() + S(76), rr.y() + S(10), w - S(100), S(24)),
                      f"“{line}”" if line else r.get("name", ""), 16, W_.Bold)
            bits = [r.get("name")] if line else []
            bits.append(r.get("sub"))
            self.text(p, QRectF(rr.x() + S(76), rr.y() + S(38), w - S(100), S(22)),
                      " · ".join(x_ for x_ in bits if x_)
                      + ((" · on Genius" if line else " · on Genius, by its name") if r.get("kind") == "genius" else ""),
                      13.5, W_.Medium, self.a(0.55))
            self.hit("item", r, rr)
            y += S(82)
        return y

    # ========================================================== list pages
    def list_head(self, p, x, y, w, page: str, sub: str, opts: list[str] = (), action: str = "",
                  action_kind: str = "") -> float:
        S = self.S
        title = TITLES.get(page, page)
        right_w = 0.0
        if opts or action:
            fm = self.fm(15, W_.DemiBold)
            right_w = sum(fm.horizontalAdvance(o) + S(28) for o in opts) + S(8)
            right_w += (self.fm(16, W_.Bold).horizontalAdvance(action) + S(42)) if action else 0
        wide = w - right_w > S(360)
        y1 = self.title(p, x, y, w - (right_w if wide else 0), title, sub)
        self.filters_bar(p, x, (y + S(20)) if wide else y1 + S(6), w, page, list(opts), action, action_kind)
        return (y1 if wide else y1 + S(52)) + S(20)

    def page_queue(self, p, x, y, w, L) -> float:
        v, S = self.v, self.S
        if self.player.active:
            pl = self.player
            q = pl.queue
            mine = [i for i in range(pl.idx + 1, len(q)) if not q[i].get("_auto")]
            auto = [i for i in range(pl.idx + 1, len(q)) if q[i].get("_auto")]
            note = "Playing in Mild Lyrics" + (" · autoplay on" if self.v.home_autoplay else "")
            if self.v.sleeper.choice != "off":
                note += " · sleep timer: " + self.v.sleeper.said()
            y = self.list_head(p, x, y, w, "queue", note, action="Clear queue", action_kind="clear_queue")
            rows = [{"head": "NOW PLAYING"}]
            cur = pl.current
            if cur:
                rows.append(dict(self.local_item(cur), _on=True, _n="", _qi=pl.idx))
            n = 1
            for head, idxs in (("UP NEXT", mine), ("AUTOPLAY · SONGS LIKE THESE", auto)):
                was = None
                for i in idxs:
                    guest = bool(q[i].get("guest"))         # suggested by someone listening along
                    if guest != was:
                        rows.append({"head": "ADDED BY A LISTENER" if guest else head})
                        was = guest
                    rows.append(dict(self.local_item(q[i]), _n=n, _qi=i))
                    n += 1
            if self.v.home_autoplay and not auto and self.net_down:
                rows.append({"head": "AUTOPLAY · OFFLINE, WAITING FOR A CONNECTION…"})
            elif self.v.home_autoplay and not auto and self.auto_want:
                rows.append({"head": "AUTOPLAY · FINDING SONGS LIKE THESE…"})
            return self.past_queues(p, x, self.table(p, x, y, w, rows), w)
        mine = v.queue_of and PL.players().get(v.queue_of)      # a plugin's player tells its own
        if mine:
            y = self.list_head(p, x, y, w, "queue", f"Playing from {mine['app']} · its own queue")
        else:
            y = self.list_head(p, x, y, w, "queue", "Playing from Spotify · drag any song onto Queue to add it",
                               action="Clear queue", action_kind="clear_queue")
        rows = []
        if v.queue_cur:
            rows += [{"head": "NOW PLAYING"}, dict(v.queue_cur, kind="track", _on=True, _n="")]
        queued = [r for r in v.queue_items or [] if r.get("src") == "queued"]
        nextup = [r for r in v.queue_items or [] if r.get("src") != "queued"]
        n = 1
        if queued:
            rows.append({"head": "NEXT IN QUEUE"})
            for r in queued:
                rows.append(dict(r, kind="track", _n=n, _q=True))
                n += 1
        if nextup:
            rows.append({"head": "UP NEXT"})
            for r in nextup[:40]:
                rows.append(dict(r, kind="track", _n=n, _q=True))
                n += 1
        recs = [] if v.queue_of else (self._recs.get(v.home_mode) or [])[:4]
        if recs:
            rows.append({"head": "THEN, FROM YOUR SUGGESTIONS"})
            for r in recs:
                rows.append(dict(r, _n=n, _shown=r.get("why") or ""))    # the reason shows; `sub` stays the artist
                n += 1
        if len(rows) <= 2 and not v.queue_at:
            return self.past_queues(p, x, self.empty(p, x, y, w, "Reading the queue…"), w)
        return self.past_queues(p, x, self.table(p, x, y, w, rows), w)

    def past_queues(self, p, x, y, w) -> float:
        """Earlier queues of Mild Lyrics' own player under the queue: a click plays one on from
        where it was left, and the queue now is kept in its place."""
        S, past = self.S, self.player.past
        if not past or getattr(self.v.listen, "role", "") == "hear":
            return y
        y += S(26)
        self.text(p, QRectF(x, y, w, S(18)), "EARLIER QUEUES", 11.5, W_.Bold, self.a(0.45), elide=False)
        y += S(26)
        for k, old in enumerate(past):
            q, i = old["queue"], max(0, min(int(old.get("idx") or 0), len(old["queue"]) - 1))
            it = self.local_item(q[i])
            r = QRectF(x, y, w, S(56))
            hot = self.hot("past_queue", k) or self.hot("past_forget", k)
            if hot:
                self.rr(p, r, S(10), self.a(0.07))
            self.cover(p, QRectF(x + S(10), y + S(8), S(40), S(40)), it.get("art", ""), S(6), it.get("name", ""),
                       label=False)
            pos = int(old.get("pos") or 0)
            ago = _ago(time.time() - float(old.get("at") or 0))
            tw = w - S(74) - S(44)
            self.text(p, QRectF(x + S(62), y + S(8), tw, S(22)),
                      f"{it.get('name', '')} · {it.get('sub', '')}" if it.get("sub") else it.get("name", ""),
                      14.5, W_.DemiBold, self.a(0.95))
            self.text(p, QRectF(x + S(62), y + S(30), tw, S(18)),
                      f"{len(q)} songs · left at song {i + 1}, {pos // 60}:{pos % 60:02d} · {ago}",
                      12.5, W_.Medium, self.a(0.55))
            self.hit("past_queue", k, r)
            if hot:
                xr = QRectF(r.right() - S(40), y + S(14), S(28), S(28))
                self.icon(p, "x", xr.adjusted(S(7), S(7), -S(7), -S(7)),
                          self.a(0.95 if self.hot("past_forget", k) else 0.5))
                self.hit("past_forget", k, xr)
            y += S(60)
        return y

    def queue_back(self, k: int) -> None:
        self.release_pin_for("mild")
        if not self.player.back_to(k):
            self.say("That queue could not be played")
            return
        QTimer.singleShot(0, self.autoplay_fill)
        if self.online:
            self.pause_spotify()
        cur = self.player.current or {}
        self.say(f"Back to {cur.get('title', 'that queue')}")

    def page_charts(self, p, x, y, w, L) -> float:
        S = self.S
        which = self.filters.get("charts", self.shelf_chart())
        uri = self.cat.chart_uri(which)
        sub = "Spotify charts, with the lyric timing each song has here" if self.online else \
            (self.cat.get("pl:" + uri) or {}).get("sub") or "Playing here in Mild Lyrics"
        y = self.list_head(p, x, y, w, "charts", sub, ["Global", "Viral 50", "Your country"])
        rows = self.chart_rows(which)
        if rows is None:
            return self.empty(p, x, y, w, "This chart could not be loaded; it is asked again shortly."
                              if self.cat.failed("pl:" + uri) else "Loading the chart…")
        f = rows
        for i, r in enumerate(f):
            r["_n"] = i + 1
            r["_x"] = [r.get("album", "")]
        return self.table(p, x, y, w, f, extra=["ALBUM"] if self.bp == "L" else [], context=None)

    def page_recent(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "recent", "From every player Mild Lyrics follows, on this computer")
        rows = []
        for day, rs in PLG.by_day(self.log.recent(200)).items():
            rows.append({"head": day})
            for r in rs:
                r = self.local_history(r)
                it = _row_of(r)
                it["_x"] = [r.get("player", "")]
                it["_end"] = time.strftime("%H:%M", time.localtime(r.get("t", 0)))
                it["_n"] = ""
                rows.append(it)
        if not rows:
            return self.empty(p, x, y, w, "Nothing logged yet. Every song you play while Mild Lyrics is open, "
                                          "from any player it follows, lands here.")
        return self.table(p, x, y, w, rows, extra=["PLAYER"], end="AT", context=[])

    def page_songs(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "songs", "Liked songs and everything you have played", FILTERS)
        f = self.filters.get("songs", "All")
        seen, rows = set(), []
        for r in self.liked_rows:
            k = (r.get("name", "") + "|" + r.get("sub", "")).lower()
            if k not in seen:
                seen.add(k)
                rows.append(dict(r, _x=[r.get("album", "")]))
        for r in self.log.recent(400):
            k = (r.get("title", "") + "|" + r.get("artist", "")).lower()
            if k not in seen:
                seen.add(k)
                it = _row_of(r)
                it["_x"] = [r.get("album", "")]
                rows.append(it)
        rows = self.by_sort("songs", [r for r in rows if self.matches(r, f)])
        for i, r in enumerate(rows):
            r["_n"] = i + 1
        if not rows:
            return self.empty(p, x, y, w, "No songs match." if f != "All" else "Nothing here yet.")
        return self.table(p, x, y, w, rows[:500], extra=["ALBUM"], sort="songs")

    def page_liked(self, p, x, y, w, L) -> float:
        n = len(self.liked_rows)
        y = self.list_head(p, x, y, w, "liked", f"{n} songs · newest first · drop songs on Liked songs in the "
                                                "sidebar to add them", FILTERS)
        f = self.filters.get("liked", "All")
        rows = self.by_sort("liked", [dict(r, _x=[r.get("album", "")]) for r in self.liked_rows
                                      if self.matches(r, f)])
        for i, r in enumerate(rows):
            r["_n"] = i + 1
        if not rows:
            return self.empty(p, x, y, w, "Nothing liked yet. Use the heart on any song, or right-click it."
                              if not self.liked_rows else "No liked songs match.")
        return self.table(p, x, y, w, rows[:2000], extra=["ALBUM"], ctx_uri="", context=None, sort="liked")

    def page_artists(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "artists", "Followed, then your most played")
        items = [dict(a, kind="artist") for a in self.library.artists()]
        have = {a["name"].lower() for a in items}
        for a in self.spot.get("artists") or []:
            if a.get("name", "").lower() not in have:
                items.append(dict(a, kind="artist"))
                have.add(a.get("name", "").lower())
        known = self.artist_uris()
        for name, n in self.log.top_artists(365, 24):
            if name.lower() not in have:
                uri, art = self.artist_face(name, known)
                items.append({"kind": "artist", "name": name, "sub": f"{n} play{'s' if n != 1 else ''}", "uri": uri, "art": art})
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        if not items:
            return self.empty(p, x, y, w, "Follow artists from their page, or play some, and they show here.")
        return self.tiles(p, x, y, w, items, cols, round_=True)

    def page_albums(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "albums", "Saved in your library")
        items = [dict(a, kind="album") for a in self.library.albums()]
        have = {LIB.entity_key(a) for a in items}
        items += [dict(a, kind="album") for a in self.spot.get("albums") or []
                  if LIB.entity_key(dict(a, kind="album")) not in have]
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        if not items:
            return self.empty(p, x, y, w, "Albums you save from their page show here.")
        return self.tiles(p, x, y, w, items, cols)

    def page_playlists(self, p, x, y, w, L) -> float:
        S = self.S
        y = self.list_head(p, x, y, w, "playlists", "Yours and ones you follow", action="New playlist",
                           action_kind="new_pl")
        items = [{"kind": "playlist", "uri": "liked", "name": "Liked songs", "sub": f"{len(self.liked_rows)} songs",
                  "art": ""}]
        items += [dict(a, kind="playlist") for a in self.all_playlists()]
        for it in (self.top_picks(self.spot.get("feed") or []) if self.online else self.my_mixes()):
            if it["uri"] not in {i["uri"] for i in items}:
                items.append(dict(it, sub="Made for you"))
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        return self.tiles(p, x, y, w, items, cols)

    def lyric_files(self) -> list[dict]:
        if self.lyr_files is not None:
            return self.lyr_files
        out = []
        rooms = [(saves.chosen(self.v.save_fetched_dir), "Fetched"), (saves.EDITOR, "Made by you")]
        for room, what in rooms:
            try:
                files = list(pathlib.Path(room).glob("*.ttml"))
            except OSError:
                files = []
            for f in files:
                stem = f.stem
                artist, _, title = stem.partition(" - ")
                if not title:
                    artist, title = "", stem
                try:
                    st = f.stat().st_mtime
                    head = f.open("rb").read(1500).decode("utf-8", "replace")
                except OSError:
                    continue
                timing = re.search(r'itunes:timing="(\w+)"', head)
                k = "w" if timing and timing.group(1).lower() == "word" else "l"
                out.append({"kind": "file", "name": title, "sub": artist, "path": str(f), "_k": k,
                            "_x": [what, _when(st)], "t": st, "art": ""})
        out.sort(key=lambda r: -r["t"])
        self.lyr_files = out
        return out

    def page_lyrics(self, p, x, y, w, L) -> float:
        y = self.list_head(p, x, y, w, "lyrics", "The TTMLs kept here · lyrics/fetched and lyrics/made",
                           ["All", "Fetched", "Made by you"], action="Open folder", action_kind="open_folder")
        f = self.filters.get("lyrics", "All")
        rows = [r for r in self.lyric_files() if f == "All" or r["_x"][0] == f]
        for i, r in enumerate(rows):
            r["_n"] = i + 1
            r["_end"] = ""
        if not rows:
            return self.empty(p, x, y, w, "No TTMLs saved yet. Save one from the lyrics (S), or time one in "
                                          "the TTML Editor.")
        return self.table(p, x, y, w, rows, extra=["SOURCE", "SAVED"], end="", art=False)

    def local_item(self, t: dict) -> dict:
        """A track of the local player (a file or a stream) as a row."""
        out = {"kind": "local" if t.get("path") else "track", "name": t.get("title", ""),
               "sub": t.get("artist", ""), "art": t.get("art", ""),
               "ms": t.get("ms", 0), "path": t.get("path", ""), "title": t.get("title", ""),
               "artist": t.get("artist", ""), "album": t.get("album", ""), "tid": t.get("tid", ""),
               "uri": t.get("uri", ""), "spotify": t.get("spotify", ""), "_track": t}
        if t.get("path"):
            out["_k"] = self.local_kind(t)
        return out

    def local_kind(self, t: dict) -> str | None:
        return self.kinds.get(t.get("tid", "")) or None

    def _local_rows(self, f: str) -> list:
        """The Local page's rows, built again only when what they show changed:
        every track rebuilt and sorted per frame was 25ms a paint at 12k songs."""
        tracks, kinds, cur = self.lib.tracks, self.kinds.map, self.player.current
        key = (f, self.sorts.get("local", ""), self.bp, len(tracks), len(kinds))
        c = getattr(self, "_local_memo", None)
        if c and c[0] is tracks and c[1] is kinds and c[2] is cur and c[3] == key:
            return c[4]
        rows = []
        for t in tracks:
            it = self.local_item(t)
            if not self.matches(it, f):
                continue
            it["_x"] = [t.get("album", ""), t.get("fmt", "")] if self.bp == "L" else [t.get("fmt", "")]
            it["_on"] = cur is t
            rows.append(it)
        rows = self.by_sort("local", rows)
        for i, r in enumerate(rows):
            r["_n"] = i + 1
        self._local_memo = (tracks, kinds, cur, key, rows)
        return rows

    def page_local(self, p, x, y, w, L) -> float:
        S = self.S
        dirs = self.local_dirs()
        n = len(self.lib.tracks)
        sub = ("Played by Mild Lyrics itself, no other player needed · "
               + ", ".join(d.replace(str(pathlib.Path.home()), "~") for d in dirs) + f" · {n} songs")
        if self.lib.scanning:
            sub += " · scanning…"
        y = self.list_head(p, x, y, w, "local", sub, FILTERS, action="Add folder", action_kind="add_folder")
        f = self.filters.get("local", "All")
        rows = self._local_rows(f)
        if not rows:
            return self.empty(p, x, y, w, "Scanning your folders…" if self.lib.scanning else
                              "No music files found. Add a folder with your own songs: MP3, FLAC, Ogg, M4A, WAV.")
        return self.table(p, x, y, w, rows, extra=["ALBUM", "FORMAT"] if self.bp == "L" else ["FORMAT"],
                          context=rows, sort="local")

    # ============================================================ Stats
    def page_stats(self, p, x, y, w, L) -> float:
        S = self.S
        yh = y
        y = self.title(p, x, y, w, "Your stats", "From every player Mild Lyrics follows, on this computer")
        self.seg(p, x + w, yh + S(14), [(k, k) for k in ("Week", "Month", "Year", "Recap")], self.stat_per,
                 "stat_per", right=True)
        if self.stat_per == "Recap":
            return self.page_recap(p, x, y, w)
        st = self.log.stats(self.stat_per)
        y += S(20)
        hrs = st["secs"] / 3600
        nums = [(f"{int(hrs)} h {int((hrs % 1) * 60)} m" if hrs < 10 else f"{int(hrs)} h", "listened"),
                (f"{st['plays']:,}", "songs"), (f"{st['artists']:,}", "artists"),
                (f"{st['lines']:,}", "lyric lines followed")]
        cols = 4 if self.bp in ("L", "M") else 2
        cw = (w - S(18) * (cols - 1)) / cols
        for i, (val, lab) in enumerate(nums):
            r, c = divmod(i, cols)
            card = QRectF(x + c * (cw + S(18)), y + r * S(112), cw, S(96))
            self.rr(p, card, S(12), self.a(0.06), self.a(0.10))
            self.text(p, QRectF(card.x() + S(20), card.y() + S(14), cw - S(40), S(44)), val, 32, W_.Black)
            self.text(p, QRectF(card.x() + S(20), card.y() + S(58), cw - S(40), S(22)), lab, 14, W_.Medium,
                      self.a(0.62))
        y += ((len(nums) + cols - 1) // cols) * S(112) + S(12)
        if not st["plays"] and not st["secs"]:
            return self.empty(p, x, y, w, "Nothing logged for this period yet. Mild Lyrics keeps this on this "
                                          "computer only, from the songs you play while it is open.")
        two = self.bp in ("L", "M")
        lw = w * 0.56 if two else w
        rw = w - lw - S(24) if two else w
        top_a = st["top_artists"]
        y1 = y
        card_h = S(70) + max(1, len(top_a)) * S(53)
        self.rr(p, QRectF(x, y, lw, card_h), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(24), y + S(20), lw, S(28)), "Top artists", 19, W_.Black)
        yy = y + S(64)
        mx = max([n for _a, n in top_a] or [1])
        for a, n in top_a:
            self.text(p, QRectF(x + S(24), yy, lw - S(140), S(22)), a, 15.5, W_.DemiBold)
            self.text(p, QRectF(x, yy, lw - S(24), S(22)), f"{n} play{'s' if n != 1 else ''}", 13.5, W_.Medium, self.a(0.55),
                      Qt.AlignmentFlag.AlignRight)
            bar = QRectF(x + S(24), yy + S(28), lw - S(140), S(5))
            self.rr(p, bar, S(2.5), self.a(0.10))
            self.rr(p, QRectF(bar.x(), bar.y(), bar.width() * n / mx, bar.height()), S(2.5), INK)
            yy += S(53)
        ry = y if two else y + card_h + S(24)
        rx = x + lw + S(24) if two else x
        songs = st["top_songs"]
        ch = S(70) + max(1, len(songs)) * S(58)
        self.rr(p, QRectF(rx, ry, rw, ch), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(rx + S(24), ry + S(20), rw, S(28)), "Top songs", 19, W_.Black)
        yy = ry + S(62)
        for i, (r, n) in enumerate(songs):
            it = _row_of(r)
            rr = QRectF(rx + S(12), yy, rw - S(24), S(54))
            if self.hot("item", it):
                self.rr(p, rr, S(8), self.a(0.06))
            self.text(p, QRectF(rr.x() + S(8), rr.y(), S(20), rr.height()), str(i + 1), 14.5, W_.DemiBold,
                      self.a(0.55))
            self.cover(p, QRectF(rr.x() + S(34), rr.y() + S(5), S(44), S(44)), it["art"], S(6), it["name"],
                       label=False)
            self.text(p, QRectF(rr.x() + S(90), rr.y() + S(6), rr.width() - S(180), S(22)), it["name"], 15, W_.Bold)
            self.text(p, QRectF(rr.x() + S(90), rr.y() + S(28), rr.width() - S(180), S(20)), it["sub"], 13,
                      W_.Medium, self.a(0.55))
            self.text(p, QRectF(rr.x(), rr.y(), rr.width() - S(8), rr.height()), f"{n} play{'s' if n != 1 else ''}", 13.5, W_.Medium,
                      self.a(0.55), Qt.AlignmentFlag.AlignRight)
            self.hit("item", it, rr)
            yy += S(58)
        y = max(y1 + card_h, ry + ch) + S(24)
        # when you listen; both cards grow to fit the share legends when they wrap
        hrs_ = st["hours"]
        _acc, light = self.accent()
        kinds = st["kinds"]
        tot = sum(kinds.values()) or 1
        lyr = [("Word-by-word", kinds.get("w", 0) / tot, light), ("Line", kinds.get("l", 0) / tot, self.a(0.6)),
               ("No lyrics", kinds.get("n", 0) / tot, self.a(0.2))]
        pl = st["players"]
        tot = sum(pl.values()) or 1
        cols_ = [INK, light, self.a(0.45), self.accent()[0]]
        plays = [(k, n / tot, cols_[i % 4]) for i, (k, n) in enumerate(pl.most_common(4))]
        bw_ = rw - S(48)
        need = self.share_bar(None, 0, self.share_bar(None, 0, S(58), bw_, lyr) + S(46), bw_, plays) + S(16)
        ph = max(S(220), need)
        hh = ph if two else S(220)
        self.rr(p, QRectF(x, y, lw, hh), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(x + S(24), y + S(20), lw, S(28)), "When you listen", 19, W_.Black)
        peak = max(range(24), key=lambda i: hrs_[i]) if any(hrs_) else 0
        self.text(p, QRectF(x + S(24), y + S(48), lw - S(48), S(20)),
                  f"Most of it around {peak:02d}:00" if any(hrs_) else "", 13.5, W_.Medium, self.a(0.55))
        mx = max(hrs_) or 1
        bw = (lw - S(48)) / 24
        for i, s in enumerate(hrs_):
            bh = max(S(3), (hh - S(110)) * s / mx)
            r = QRectF(x + S(24) + i * bw + S(2), y + hh - S(30) - bh, bw - S(4), bh)
            self.rr(p, r, S(3), light if abs(i - peak) <= 1 else self.a(0.35))
        for i in (0, 6, 12, 18):
            self.text(p, QRectF(x + S(24) + i * bw, y + hh - S(26), S(40), S(18)), f"{i}:00", 11.5, W_.Medium,
                      self.a(0.45))
        ry = y if two else y + hh + S(24)
        self.rr(p, QRectF(rx, ry, rw, ph), S(14), self.a(0.05), self.a(0.10))
        self.text(p, QRectF(rx + S(24), ry + S(20), rw, S(28)), "Lyrics you followed", 19, W_.Black)
        yy = self.share_bar(p, rx + S(24), ry + S(58), bw_, lyr)
        self.text(p, QRectF(rx + S(24), yy + S(10), rw, S(28)), "Players", 19, W_.Black)
        self.share_bar(p, rx + S(24), yy + S(46), bw_, plays)
        return max(y + hh, ry + ph) + S(10)

    # ------------------------------------------------------------ recap
    RECAP_W = 520.0          # the card's width at scale 1; the saved image is this at RECAP_SCALE
    RECAP_SCALE = 2.0

    def recap_data(self):
        """(label, figures) for the chosen period, the newest by default; (None, None) with an empty log."""
        rows = self.log.load()
        spans = PLG.spans(rows)
        if not spans:
            return None, None
        pick = next((sp for sp in spans if sp[0] == self.recap_span), spans[0])
        return pick[0], PLG.recap(rows, pick[1], pick[2])

    def page_recap(self, p, x, y, w) -> float:
        S = self.S
        spans = PLG.spans(self.log.load())
        if not spans:
            return self.empty(p, x, y + S(20), w, "Nothing logged yet. A recap is made from the songs you play "
                                                  "while Mild Lyrics is open, on this computer only.")
        label, d = self.recap_data()
        y += S(16)
        box = self.seg(p, x, y, [(sp[0], sp[0]) for sp in spans], label, "recap_span")
        self.button(p, x + w, y - S(2), "Save image", "recap_save", icon="", style="soft", h=40, right=True)
        y = box.bottom() + S(20)
        cw = min(w, S(self.RECAP_W))
        return self.paint_recap(p, QRectF(x + (w - cw) / 2 if self.bp in ("L", "M") else x, y, cw, 0), label, d) + S(10)

    def paint_recap(self, p, r: QRectF, label: str, d: dict, measure: bool = False) -> float:
        """The recap card, `r` wide from r.top(); returns its bottom. `measure`: nothing is drawn."""
        S = self.S
        x, w = r.x() + S(28), r.width() - S(56)
        _acc, light = self.accent()
        hrs = d["secs"] / 3600
        took = f"{hrs:.0f} hours" if hrs >= 10 else f"{int(hrs)} h {int(hrs % 1 * 60)} m"
        facts = []
        if d["top_day"]:
            day = time.strftime("%-d %B" if os.name != "nt" else "%#d %B",
                                time.strptime(d["top_day"][0], "%Y-%m-%d"))
            facts.append(("Biggest day", f"{day} · {d['top_day'][1] / 3600:.1f} h"))
        if d["streak"] > 1:
            facts.append(("Longest streak", f"{d['streak']} days in a row"))
        if d["peak_hour"] is not None:
            facts.append(("Mostly around", f"{d['peak_hour']:02d}:00"))
        if d["new_count"]:
            names = join_names(d["new_artists"])
            more = d["new_count"] - len(d["new_artists"])
            facts.append((f"{d['new_count']} new artist{'s' if d['new_count'] != 1 else ''}",
                          names + (f" and {more} more" if more > 0 else "")))
        if d["first"]:
            facts.append(("Started with", f"{d['first'].get('title', '')} · {d['first'].get('artist', '')}"))
        if d["skipped"]:
            facts.append(("Most skipped", f"{d['skipped'][0].get('title', '')} · {d['skipped'][1]} times"))
        if d["lines"]:
            facts.append(("Lyric lines followed", f"{d['lines']:,}"))
        h = (S(150) + (S(44) + len(d["top_artists"]) * S(30) if d["top_artists"] else 0)
             + (S(44) + len(d["top_songs"]) * S(46) if d["top_songs"] else 0)
             + (S(20) + len(facts) * S(44) if facts else 0) + S(56))
        if measure:
            return r.y() + h
        card = QRectF(r.x(), r.y(), r.width(), h)
        self.rr(p, card, S(20), self.a(0.06), self.a(0.12))
        y = card.y() + S(24)
        self.text(p, QRectF(x, y, w, S(20)), "YOUR " + label.upper(), 12.5, W_.Bold, light)
        self.text(p, QRectF(x, y + S(22), w, S(52)), took, 40, W_.Black)
        self.text(p, QRectF(x, y + S(76), w, S(22)),
                  " · ".join(f"{n:,} {word}{'s' if n != 1 else ''}" for n, word in (
                      (d["plays"], "play"), (d["songs"], "song"), (d["artists"], "artist"), (d["days"], "day"))),
                  14, W_.Medium, self.a(0.62))
        y += S(126)
        if not d["plays"]:
            self.text(p, QRectF(x, y - S(14), w, S(22)), "No song played through in this period.", 14, W_.Medium,
                      self.a(0.55))
        if d["top_artists"]:
            self.text(p, QRectF(x, y, w, S(24)), "Top artists", 17, W_.Black)
            y += S(36)
            for i, (a, n, _s) in enumerate(d["top_artists"]):
                self.text(p, QRectF(x, y, S(22), S(24)), str(i + 1), 14, W_.DemiBold, self.a(0.5))
                self.text(p, QRectF(x + S(26), y, w - S(120), S(24)), a, 15.5, W_.Bold if i == 0 else W_.DemiBold)
                self.text(p, QRectF(x, y, w, S(24)), f"{n} play{'s' if n != 1 else ''}", 13, W_.Medium, self.a(0.55),
                          Qt.AlignmentFlag.AlignRight)
                y += S(30)
            y += S(8)
        if d["top_songs"]:
            self.text(p, QRectF(x, y, w, S(24)), "Top songs", 17, W_.Black)
            y += S(36)
            for i, (row, n) in enumerate(d["top_songs"]):
                self.text(p, QRectF(x, y, S(22), S(40)), str(i + 1), 14, W_.DemiBold, self.a(0.5))
                self.text(p, QRectF(x + S(26), y, w - S(120), S(22)), row.get("title", ""), 15, W_.Bold)
                self.text(p, QRectF(x + S(26), y + S(20), w - S(120), S(20)), row.get("artist", ""), 12.5,
                          W_.Medium, self.a(0.55))
                self.text(p, QRectF(x, y, w, S(40)), f"{n} play{'s' if n != 1 else ''}", 13, W_.Medium, self.a(0.55),
                          Qt.AlignmentFlag.AlignRight)
                y += S(46)
            y += S(8)
        if facts:
            p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
            y += S(20)
            for k, v in facts:
                self.text(p, QRectF(x, y, w, S(18)), k.upper(), 11, W_.Bold, self.a(0.5))
                self.text(p, QRectF(x, y + S(17), w, S(22)), v, 14.5, W_.DemiBold)
                y += S(44)
        self.text(p, QRectF(x, card.bottom() - S(40), w, S(20)), "Mild Lyrics", 12.5, W_.Bold, self.a(0.45))
        return card.bottom()

    def recap_image(self):
        """The recap card as a picture of its own, or None with an empty log."""
        label, d = self.recap_data()
        if d is None:
            return None, ""
        was = self.u
        self.u = self.RECAP_SCALE
        try:
            m = self.S(24)
            wide = self.S(self.RECAP_W)
            tall = self.paint_recap(None, QRectF(m, m, wide, 0), label, d, measure=True)
            pm = QPixmap(int(wide + 2 * m), int(tall + m))
            pm.fill(QColor(27, 20, 32))            # home_page.BASE
            p = QPainter(pm)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
            try:
                self.paint_recap(p, QRectF(m, m, wide, 0), label, d)
            finally:
                p.end()
        finally:
            self.u = was
        return pm, label

    def share_bar(self, p, x, y, w, share: list) -> float:
        """A split bar with its legend under it; returns the y below. With p None it only measures."""
        S = self.S
        bar = QRectF(x, y, w, S(10))
        if p is not None:
            path = QPainterPath()
            path.addRoundedRect(bar, S(5), S(5))
            p.save()
            p.setClipPath(path, Qt.ClipOperation.IntersectClip)
            p.fillRect(bar, self.a(0.08))
            cx = x
            for _n, f, c in share:
                p.fillRect(QRectF(cx, y, w * f, bar.height()), c)
                cx += w * f
            p.restore()
        cx = x
        yy = y + S(20)
        for n, f, c in share:
            if round(f * 100) < 1:
                continue
            label = f"{n}  {int(round(f * 100))}%"
            fm = self.fm(13.5, W_.DemiBold)
            lw = fm.horizontalAdvance(label) + S(28)
            if cx + lw > x + w and cx > x:
                cx, yy = x, yy + S(24)
            if p is not None:
                self.rr(p, QRectF(cx, yy + S(6), S(9), S(9)), S(2), c)
                self.text(p, QRectF(cx + S(15), yy, lw, S(22)), label, 13.5, W_.DemiBold, self.a(0.8), elide=False)
            cx += lw
        return yy + S(30)

    # ======================================================= item pages
    def link_line(self, p, x, y, w, bits: list, px: float, weight, colour: QColor, hot_colour: QColor,
              h: float = 24, underline: bool = True, upper: bool = False) -> float:
        """A line of text and links ({"kind": ..., "name": ...} bits, each a "link" hit); returns its
        right end. A {"tip": ..., "name": ...} bit is text whose tip shows while the pointer is on it
        (Home.paint_tip: a release year's day). `upper`: in capitals, as the album page's caption."""
        S = self.S
        cx, right = x, x + w
        for bit in bits:
            s = str(bit.get("name", "") if isinstance(bit, dict) else bit)
            if upper:
                s = s.upper()
            fmb = self.fm(px, weight)
            bw = min(fmb.horizontalAdvance(s), max(0.0, right - cx))
            if bw <= 0:
                break
            r = QRectF(cx, y, bw, S(h))
            if isinstance(bit, dict) and bit.get("tip"):
                self.text(p, r, s, px, weight, hot_colour if self.hot("tip", bit["tip"]) else colour)
                self.hit("tip", bit["tip"], r)
            elif isinstance(bit, dict):
                hot = self.hot("link", bit)
                self.text(p, r, s, px, weight, hot_colour if hot else colour)
                if underline or hot:
                    p.fillRect(QRectF(cx, r.bottom() - S(3), bw, 1), self.a(0.6 if hot else 0.3, colour))
                self.hit("link", bit, r)
            else:
                self.text(p, r, s, px, weight, colour)
            cx += bw
        return cx

    def page_glow(self, p, y: float, tint: QColor, bg: str = "") -> None:
        """The top of an item page in its cover's colour, fading into the page: Apple's own colour
        for the artwork when it gave one (From Zero's dark teal), else a soft wash of the cover's."""
        from PyQt6.QtGui import QLinearGradient
        S, c = self.S, self.content
        band = QRectF(c.x(), min(c.y(), y - S(60)), c.width(), (y - S(60) - min(c.y(), y - S(60))) + S(560))
        if not band.intersects(c):
            return
        base = QColor(bg) if bg else QColor()
        if base.isValid() and base.lightnessF() > 0.34:
            # A white or pale cover's own colour put white under white text: its hue, kept dark.
            base = shade(base, 0.24 if base.hslSaturationF() > 0.12 else 0.16)
        p.save()
        p.setClipRect(c, Qt.ClipOperation.IntersectClip)
        if base.isValid():
            g = QLinearGradient(band.topLeft(), band.bottomLeft())
            for at, a in ((0.0, 235), (0.55, 170), (1.0, 0)):
                k = QColor(base)
                k.setAlpha(a)
                g.setColorAt(at, k)
            p.fillRect(band, g)
        else:
            k = shade(tint, 0.26, 0.40)
            g = QLinearGradient(band.topLeft(), band.bottomLeft())
            for at, a in ((0.0, 190), (0.45, 120), (1.0, 0)):
                kk = QColor(k)
                kk.setAlpha(a)
                g.setColorAt(at, kk)
            p.fillRect(band, g)
        p.restore()

    def hero(self, p, x, y, w, art: str, label: str, name: str, meta_bits: list, round_: bool = False,
             mosaic: list | None = None, second: list | None = None, caption: str | list = "", blurb: str = "",
             blurb_key: str = "", tint: QColor | None = None, motion: str = "",
             caps: bool = False) -> tuple[float, float, float]:
        """Apple Music's head of an album, song or playlist: a large shadowed cover (or its moving
        one), the title, the artist as a second line in the cover's colour, a small caption
        ("ROCK · 2024") and the editorial note; returns (y for buttons, x of text, bottom of cover).
        Without `second` the old line of `meta_bits` goes under the title (the playlist page's).
        `caps`: a caption given as bits (links, tips) still in the small capitals of a plain one."""
        S = self.S
        side = S({"L": 270, "M": 220, "S": 160, "XS": 110}[self.bp])
        art_r = QRectF(x, y, side, side)
        rad = S(10)
        # A soft shadow, a little low, as Apple's: many faint layers a pixel or two apart (four
        # strong ones 4px apart read as rings round the cover).
        n = 12
        for k in range(n, 0, -1):
            g = S(k * 1.5)
            self.rr(p, art_r.adjusted(-g, -g + S(8), g, g + S(8)), rad + g, QColor(0, 0, 0, 9))
        if mosaic:
            q = side / 2
            for i, m in enumerate(mosaic[:4]):
                self.cover(p, QRectF(x + (i % 2) * q, y + (i // 2) * q, q, q), m.get("art", ""), 0,
                           m.get("name", ""), label=False)
        else:
            frame = self.motion.image(motion, side * self.v.devicePixelRatioF(), art_r) if motion else None
            if frame is not None:
                path = QPainterPath()
                path.addRoundedRect(art_r, rad, rad)
                p.save()
                p.setClipPath(path, Qt.ClipOperation.IntersectClip)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(art_r, frame, QRectF(frame.rect()))
                p.restore()
            else:
                self.cover(p, art_r, art, rad, name, round_=round_)
        tx = art_r.right() + S({"L": 36, "M": 28, "S": 20, "XS": 14}[self.bp])
        tw = x + w - tx
        _acc, light = tint if tint is not None else self.accent()
        if second is None:                          # the playlist page's: kicker, big title, a line
            ty = y + max(0.0, side - S(170))
            self.text(p, QRectF(tx, ty, tw, S(20)), label, 13.5, W_.Bold, self.a(0.62))
            big = {"L": 60, "M": 48, "S": 38, "XS": 28}[self.bp]
            fm = self.fm(big, W_.Black)
            while big > 26 and fm.horizontalAdvance(name) > tw:
                big -= 4
                fm = self.fm(big, W_.Black)
            self.text(p, QRectF(tx, ty + S(20), tw, S(big * 1.25)), name, big, W_.Black)
            my = ty + S(20 + big * 1.25)
            self.link_line(p, tx, my, tw, meta_bits, 15, W_.Medium, self.a(0.62), INK)
            return max(my + S(36), y), tx, art_r.bottom()
        big, sec = {"L": (38, 28), "M": (32, 24), "S": (26, 20), "XS": (21, 17)}[self.bp]
        fm = self.fm(big, W_.Black)
        while big > 18 and fm.horizontalAdvance(name) > tw:
            big -= 2
            fm = self.fm(big, W_.Black)
        nh, sh, ch = S(big * 1.3), S(sec * 1.3), S(20) if caption else 0.0
        brows = 0 if not blurb or self.bp == "XS" else (12 if blurb_key in self.blurb_open else
                                                        3 if self.bp in ("L", "M") else 2)
        bh = self.fm(14, W_.Medium).height() * 1.35 * min(brows, max(1, len(blurb) // 60 + 1)) if brows else 0.0
        block = nh + sh + ch + (S(14) + bh if bh else 0.0) + S(22) + S(40)
        ty = y + max(0.0, (side - block) / 2)
        self.text(p, QRectF(tx, ty, tw, nh), name, big, W_.Black)
        ty += nh
        self.link_line(p, tx, ty, tw, second, sec, W_.Medium, light, shade(light, 0.92), h=sec * 1.3, underline=False)
        ty += sh
        if isinstance(caption, list) and caption and caps:     # the album's genre link and year
            self.link_line(p, tx, ty, tw, caption, 12.5, W_.Bold, self.a(0.55), INK, h=20, underline=False,
                           upper=True)
            ty += ch
        elif isinstance(caption, list) and caption:     # with links: the song's album
            self.link_line(p, tx, ty, tw, caption, 13.5, W_.DemiBold, self.a(0.62), INK, h=20, underline=False)
            ty += ch
        elif caption:
            self.text(p, QRectF(tx, ty, tw, S(20)), caption.upper(), 12.5, W_.Bold, self.a(0.55))
            ty += ch
        if bh:
            ty += S(14)
            bw_ = min(tw, S(560))
            used = self.wrap(p, tx, ty, bw_, blurb, 14, W_.Medium, self.a(0.72), rows=brows)
            hot = self.hot("act", ("blurb", blurb_key))
            if len(blurb) > 60 * brows * 0.9 or blurb_key in self.blurb_open:
                more = "LESS" if blurb_key in self.blurb_open else "MORE"
                mr = QRectF(tx, ty + used, self.fm(12, W_.Bold).horizontalAdvance(more) + S(4), S(20))
                self.text(p, mr, more, 12, W_.Bold, INK if hot else self.a(0.8), elide=False)
                used += S(20)
            self.hit("act", ("blurb", blurb_key), QRectF(tx, ty, bw_, used))
            ty += used
        return max(ty + S(22), y), tx, art_r.bottom()

    def section(self, p, x, y, w, label: str, note: str = "", copy: str = "") -> tuple[float, float, float, float]:
        """Apple's labelled part of a song page: a hairline, the label in a left column, the content
        to its right; under each other on a narrow window. Returns (content x, content width,
        content y, bottom of the label column). `copy`: a click on the label copies it."""
        S = self.S
        p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
        y += S(22)
        hot = bool(copy) and self.hot("act", ("copy_names", copy))
        lw_ = self.text(p, QRectF(x, y, w * 0.28, S(28)), label, 19, W_.Black, INK if hot else self.a(0.62))
        if copy:
            if hot:
                self.icon(p, "list", QRectF(x + lw_ + S(8), y + S(6), S(16), S(16)), self.a(0.7))
            self.hit("act", ("copy_names", copy), QRectF(x, y, lw_ + S(28), S(28)))
        ly = y + S(30)
        if note:
            ly += self.wrap(p, x, ly, (w * 0.28 - S(24)) if self.bp in ("L", "M") else w, note, 13, W_.Medium,
                            self.a(0.45), rows=3) + S(6)
        if self.bp in ("L", "M"):
            cx = x + w * 0.30
            return cx, x + w - cx, y, ly
        return x, w, ly + S(8), ly

    def page_album(self, p, x, y, w, L) -> float:
        S = self.S
        arg = self.arg or {}
        y0, y = y, y + self.S(58)           # its back button: after the glow
        uri = arg.get("uri", "")
        missing = False
        by_ = arg.get("by") or arg.get("sub", "").split(" · ")[0]     # "by": a tile whose sub says when
        away = uri.startswith("spotify:") and not self.online and self.spot.get("album:" + uri) is None
        if not uri or away:
            # A song from the play log has no album uri, and Spotify's cannot be read while it is
            # away: found by name and artist in the catalogue in use, as page_artist does.
            name, by = arg.get("name", ""), by_                                 # "Linkin Park · 2012"
            # Asked without its edition: Deezer matches every word, and calls Spotify's
            # "Oxymoron (Deluxe Version)" "Oxymoron (Deluxe)".
            plain = re.sub(r"\s*[\(\[][^)\]]*[\)\]]", "", name).strip() or name
            # A song's first credit need not be the album's ("Bebe" is Bebe Rexha's, the song David
            # Guetta's first): each credited artist in turn, then the name alone, until one lists it.
            whos = list(dict.fromkeys([by] + list(arg.get("bys") or []))) + [""]
            sr, same = None, []
            for who in whos:
                q = f"{plain} {who}".strip()
                sr = self.cat.found(q) if q else None
                if sr is None:
                    if q:
                        self.cat.lookup(q, first=True)  # the page is waiting: before the home page's asks
                    break
                same = [a for a in sr.get("albums") or [] if SS.norm(a.get("name", "")) == SS.norm(name)
                        and (who or not by or any(SS.norm(w) in SS.norm(a.get("sub", "")) for w in whos if w))]
                if same:
                    by = who or by
                    break
            q = plain
            a0 = max(same, key=lambda a: (bool(by) and SS.norm(by) in SS.norm(a.get("sub", "")),
                                          edition_words(a.get("name", "")) == edition_words(name),
                                          len(edition_words(a.get("name", "")) & edition_words(name))), default=None)
            if a0:
                self.arg = arg = dict(arg, uri=a0["uri"], art=arg.get("art") or a0.get("art", ""))
                self.src(a0["uri"]).album(a0["uri"])
            missing = sr is not None and a0 is None or not q
            if missing and away:            # Deezer lists no pre-releases: Spotify's public page for it
                self.dz.album(uri)
                missing = self.dz.failed("album:" + uri)
        got = (self.dz if away and arg.get("uri") == uri else self.src(arg.get("uri", ""))).get(
            "album:" + arg.get("uri", ""))
        tracks = [dict(t, kind="track", _ctx=arg.get("uri", "")) for t in (got or {}).get("tracks") or []]
        known = [self.kind_of(t) for t in tracks]
        wbw = sum(1 for k in known if k == "w")
        mins = sum(t.get("ms", 0) for t in tracks) / 60000
        bits = []
        arts = (got or {}).get("artists") or ([{"name": by_, "uri": ""}] if by_ else [])
        for i, a in enumerate(arts):
            if i:
                bits.append(" & " if i == len(arts) - 1 else ", ")
            bits.append(dict(a, kind="artist"))
        out_at = release_at((got or {}).get("release") or arg.get("release", ""))
        self.cd_at = out_at if out_at > time.time() else 0.0
        if out_at and not self.cd_at:
            self.released(arg.get("uri", ""))
        name = (got or arg).get("name", "")
        lead_ = ((got or {}).get("artists") or [{}])[0].get("name", "") or by_
        am = self.apple_album_of(name, lead_, (got or {}).get("upc", "")) if got is not None else None
        am = am or {}
        exact = bool(am.get("exact", True))
        kind_ = ((got or {}).get("type") or "album")
        kind_word = {"album": "Album", "single": "Single", "ep": "EP", "compilation": "Compilation"}.get(kind_, "Album")
        year = str((am.get("date", "")[:4] if exact else "") or (got or {}).get("year", "") or "")
        genre = am.get("genre") or (got or {}).get("genre", "")
        # The day it came out (the footer's too) shows while the pointer is on the year; the genre
        # opens its page, the songs, albums and artists in it (page_genre).
        day = str((am.get("date", "") if exact and am.get("date") else (got or {}).get("date", "")) or "")
        said = day_words(day) if day[:4] == year else ""
        cap = dotted([{"kind": "genre", "name": genre, "uri": "genre:" + SS.genre_key(genre)} if genre else kind_word,
                      {"tip": f"Released {said}", "name": year} if said else year]
                     + ([f"{wbw} word-by-word here"] if wbw else []))
        if self.cd_at:
            cap = dotted([kind_word, f"Releases on {release_day(out_at)}"])
        art = (got or arg).get("art", "")
        tint = self.art_tint(art, am.get("bg", ""))
        t1 = QColor(am.get("text1") or "")
        if t1.isValid() and t1.lightnessF() > 0.55:     # Apple's own colour for text on it, when it is light
            tint = (tint[0], t1)                        # (a pale cover's is dark: unreadable on the darkened glow)
        self.tint_now = tint
        self.page_glow(p, y, tint[0], am.get("bg", ""))
        self.backlink(p, x, y0)
        motion = am.get("motion", "") if self.v.home_motion else ""
        by, tx, bottom = self.hero(p, x, y, w, art, kind_word.upper(), name, [], second=bits,
                                   caption=cap, caps=True, blurb=am.get("notes", ""),
                                   blurb_key=(got or arg).get("uri", "") or name, tint=tint, motion=motion)
        item = dict(got or arg, kind="album", tracks=tracks)
        if self.cd_at:
            b = self.countdown(p, tx, by, x + w - tx, self.cd_at)
            by = b.center().y() - S(20)
        else:
            b = self.button(p, tx, by, "Play", "play_item", item, icon="play", style="primary")
            b = self.button(p, b.right() + S(8), by, "Shuffle", "shuffle_item", item, icon="shuffle")
            b = self.button(p, b.right() + S(8), by, "Add to queue", "queue_item", item, icon="queue")
        alb = {"kind": "album", "uri": (got or arg).get("uri", ""), "name": name,
               "sub": lead_, "art": art, "year": (got or {}).get("year", "")}
        on = self.follows(alb)
        self.button(p, b.right() + S(8), by, "Saved" if on else "Save", "act", ("follow", alb),
                    icon="check" if on else "plus")
        y = max(bottom, b.bottom()) + S(34)
        if got is None:
            return self.empty(p, x, y, w, "Its songs show here once it is out." if missing and self.cd_at else
                              f"No album called {arg.get('name', '')} in the catalogue." if missing else "Loading…")
        # An album of more than one disc says "Disc 2" above that disc's first song, its numbers
        # starting again, as Apple Music shows a set.
        discs = {int(t.get("disc") or 0) for t in tracks} - {0}
        rows, seen = [], set()
        for i, t in enumerate(tracks):
            d = int(t.get("disc") or 0)
            if len(discs) > 1 and d and d not in seen:
                seen.add(d)
                rows.append({"head": f"Disc {d}"})
            t["_n"] = int(t.get("no") or 0) or i + 1
            t["_on"] = t.get("uri") == f"spotify:track:{self.v.clock.tid}"
            names = [a["name"] for a in t.get("artists") or []]
            leads = [a["name"] for a in (got or {}).get("artists") or []]
            feat = [n for n in names if n not in leads]
            t["feat"] = ("feat. " + ", ".join(feat)) if feat else ""
            if t.get("locked") and self.cd_at:
                t["_out"] = out_on(self.cd_at)
            rows.append(t)
        y = self.table(p, x, y, w, rows, art=False, bare=True,
                       context=[t for t in tracks if not t.get("locked")]) + S(8)
        # Apple's footer: the day it came out, how long it is, whose it is.
        when = day_words(day) if len(day) == 10 else ""
        n_min = int(round(mins))
        songs = f"{len(tracks)} song{'s' if len(tracks) != 1 else ''}, {n_min} minute{'s' if n_min != 1 else ''}"
        rights = am.get("copyright", "") if exact else ""
        if not rights and (got or {}).get("label"):
            rights = f"℗ {(got or {}).get('year', '')} {got['label']}".replace("℗  ", "℗ ")
        fy = y
        for ln in (when if not self.cd_at else "", songs if tracks else "", rights):
            if ln:
                fy += self.wrap(p, x + S(12), fy, min(w - S(24), S(620)), ln, 13.5, W_.Medium, self.a(0.5), rows=2,
                                lh=1.4)
        y = fy + S(34)
        # The short note stays under the title; Apple's whole one here, when it wrote more.
        long_ = am.get("notes_long", "") if exact else ""
        if long_ and SS.norm(long_) != SS.norm(am.get("notes", "")):
            y = self.about(p, x, y, w, "About", long_, "Apple Music", "about|" + ((got or arg).get("uri", "") or name))
        lead = ((got or {}).get("artists") or [{}])[0]
        if lead.get("uri"):
            ag = self.src(lead["uri"]).get("artist:" + lead["uri"])
            if ag is None:
                self.src(lead["uri"]).artist(lead["uri"])
            cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
            more = [dict(a, sub=self.album_when(a)) for a in (ag or {}).get("albums", [])
                    if a.get("uri") != arg.get("uri") and a.get("type") != "single"][:cols]
            if more:
                y = self.head(p, x, y, w, f"More by {lead.get('name', '')}", go=("link", dict(lead, kind="artist")))
                y = self.tiles(p, x, y, w, more, cols, max_rows=1)
            like = self.also_like((ag or {}).get("related") or [], cols)
            if like:
                y = self.head(p, x, y, w, "You might also like")
                y = self.tiles(p, x, y, w, like, cols, max_rows=1)
        return y

    def apple_album_of(self, name: str, artist: str, upc: str = "") -> dict | None:
        """Apple Music's record of this album (apple_album.find): its colour, note, genre, day,
        copyright and moving cover; kept like a song's credits. None while asked or when it has none."""
        if not name:
            return None
        import apple_album as AA
        key = "applealb2|" + (upc or (AA._key(name) + "|" + SS.norm(artist)))
        wk = "apple|" + key
        if wk not in self.words:
            self._ask(wk, key, lambda: AA.find(name, artist, upc))
        return (self.words.get(wk) or {}).get("got")

    def also_like(self, related: list, n: int) -> list[dict]:
        """An album each from the artists near this one, those whose pages have been read
        (asked here, so they come in as the page is looked at)."""
        out = []
        for rel in related[:n + 2]:
            uri = rel.get("uri", "")
            if not uri:
                continue
            rg = self.src(uri).get("artist:" + uri)
            if rg is None:
                self.src(uri).artist(uri, first=False)
                continue
            albs = [a for a in rg.get("albums") or [] if a.get("type") not in ("single", "compilation")]
            if albs:
                a = albs[0]
                out.append(dict(a, kind="album", sub=rel.get("name", ""), by=rel.get("name", "")))
            if len(out) >= n:
                break
        return out

    def genre_data(self, name: str) -> tuple[dict | None, str]:
        """(a genre page's songs, albums and artists (SS.genre_page), or None while asked; what went
        wrong). Kept for the session; a failure is asked again after GENRE_RETRY."""
        wk = "genre|" + SS.genre_key(name)
        w = self.words.get(wk)
        if w is not None and w.get("error") and time.monotonic() - w.get("at", 0.0) > GENRE_RETRY:
            del self.words[wk]
        if wk not in self.words and name:
            if self.offline:
                return None, "You're offline: a genre's songs are found online."
            self.words[wk] = None

            def run():
                try:
                    self.words_ready.emit(wk, {"got": SS.genre_page(name)})
                except Exception as e:                      # noqa: BLE001
                    self.words_ready.emit(wk, {"got": None, "error": str(e)[:120], "at": time.monotonic()})
            threading.Thread(target=run, daemon=True, name="genre").start()
        w = self.words.get(wk)
        if w is None:
            return None, ""
        return w.get("got"), f"Deezer could not be reached for {name}." if w.get("error") else ""

    def page_genre(self, p, x, y, w, L) -> float:
        """A genre's page, opened from an album's genre ("Hard Rock"): the songs Deezer's playlists
        for it agree on, the albums they come from and the artists with the most songs in it."""
        S = self.S
        arg = self.arg or {}
        y0, y = y, y + S(58)                # its back button: after the glow
        name = arg.get("name", "")
        key = SS.genre_key(name)
        got, err = self.genre_data(name)
        tracks = (got or {}).get("tracks") or []
        albums = (got or {}).get("albums") or []
        artists = (got or {}).get("artists") or []
        covers = albums or tracks
        art = covers[0].get("art", "") if covers else ""
        tint = self.art_tint(art) if art else self.accent()
        self.tint_now = tint
        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)
        lead = artists[:3]
        second: list = ["Featuring "] if lead else []
        for i, a in enumerate(lead):
            if i:
                second.append(" & " if i == len(lead) - 1 else ", ")
            second.append(dict(a, kind="artist"))
        counts = [f"{len(xs)} {word}{'s' if len(xs) != 1 else ''}" if xs else ""
                  for xs, word in ((tracks, "song"), (albums, "album"), (artists, "artist"))]
        by, tx, bottom = self.hero(p, x, y, w, art, "GENRE", name, [], second=second,
                                   mosaic=covers[:4] if len(covers) >= 4 else None,
                                   caption=" · ".join(["Genre"] + [c for c in counts if c]), tint=tint)
        b = QRectF(tx, by, 0, 0)
        if tracks:
            item = {"kind": "genre", "uri": "genre:" + key, "name": name, "art": art, "tracks": tracks}
            b = self.button(p, tx, by, "Play", "play_item", item, icon="play", style="primary")
            b = self.button(p, b.right() + S(8), by, "Shuffle", "shuffle_item", item, icon="shuffle")
            b = self.button(p, b.right() + S(8), by, "Add to queue", "queue_item", item, icon="queue")
        y = max(bottom, b.bottom()) + S(34)
        if got is None:
            return self.empty(p, x, y, w, err or f"Finding {name} songs…")
        if not tracks:
            return self.empty(p, x, y, w, f"Deezer has no {name} playlists to take songs from.")
        # Its songs: the first few, all with Show all (the same toggle as an album note's MORE).
        every = ("genre_all|" + key) in self.blurb_open
        y = self.head(p, x, y, w, "Top songs")
        rows = [dict(t, _n=i + 1, _x=[t.get("album", "")]) for i, t in enumerate(tracks[:None if every else GENRE_TOP])]
        y = self.table(p, x, y, w, rows, extra=["ALBUM"], context=tracks) + S(12)
        if len(tracks) > GENRE_TOP:
            b = self.button(p, x, y, "Show fewer" if every else f"Show all {len(tracks)}", "act",
                            ("blurb", "genre_all|" + key), h=34, px=14)
            y = b.bottom() + S(12)
        y += S(18)
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        if albums:
            y = self.head(p, x, y, w, "Albums")
            y = self.rail(p, x, y, w, albums, cols, f"genre|{key}|albums") + S(10)
        if artists:
            # Ones already played are marked, as on an artist page's Similar artists (the play log
            # read once per change, not every frame).
            if getattr(self, "_heard_rev", None) != self.log.rev:
                self._heard, self._heard_rev = self.log.heard_artists(), self.log.rev
            shown = [dict(a, sub="In your rotation" if a.get("name", "").lower() in self._heard else "Artist")
                     for a in artists]
            y = self.head(p, x, y, w, "Artists", "Ones you already play are marked")
            y = self.rail(p, x, y, w, shown, cols, f"genre|{key}|artists", round_=True)
        return y

    def countdown(self, p, x, y, w, at: float) -> QRectF:
        """Days, hours, minutes and seconds left until `at`, in one dark box."""
        S = self.S
        left = max(0, int(at - time.time()))
        self.cd_sec = int(time.time())
        parts = [(left // 86400, "Days"), (left // 3600 % 24, "Hours"), (left // 60 % 60, "Minutes"),
                 (left % 60, "Seconds")]
        cw = min(S(84), (w - S(16)) / 4)
        box = QRectF(x, y, cw * 4 + S(16), S(72))
        self.rr(p, box, S(8), QColor(0, 0, 0, 105))
        for i, (n, label) in enumerate(parts):
            c = QRectF(box.left() + S(8) + i * cw, box.top(), cw, box.height())
            if i:
                p.fillRect(QRectF(c.left(), c.top() + S(17), 1, S(16)), self.a(0.25))
            self.text(p, QRectF(c.left(), c.top() + S(10), cw, S(30)), str(n), 22, W_.Black,
                      align=Qt.AlignmentFlag.AlignHCenter, elide=False)
            self.text(p, QRectF(c.left(), c.top() + S(42), cw, S(20)), label, 12.5, W_.Medium, self.a(0.62),
                      align=Qt.AlignmentFlag.AlignHCenter)
        return box

    def released(self, uri: str) -> None:
        """Past its release moment: ask the album again, once, for its playable tracks."""
        asked = self.__dict__.setdefault("_out_asked", set())
        if uri and uri not in asked:
            asked.add(uri)
            src = self.src(uri) if self.online or not uri.startswith("spotify:") else self.dz
            src.drop("album:" + uri)
            src.album(uri)

    def page_playlist(self, p, x, y, w, L) -> float:
        S = self.S
        arg = self.arg or {}
        y0, y = y, y + self.S(58)           # its back button: after the glow
        uri = arg.get("uri", "")
        held = self.pl_data(uri)
        got = held if held is not None else (arg if arg.get("tracks") else None)   # a pasted link's
        local = uri.startswith("mild:playlist:")
        tracks = [dict(t, kind=t.get("kind") or "track", _ctx=("" if local else uri))
                  for t in (got or {}).get("tracks") or []]
        mine = bool((got or {}).get("mine"))
        editable = local or (mine and self.online)
        here = self.filters.get("playlist", HERE[1] if self.offline else HERE[0]) == HERE[1] and not self.pl_edit
        if here:                                # its songs that are files here, played as those files
            tracks = [dict(t, _track=h) for t in tracks if (h := self.here_track(t)) is not None]
        wbw = sum(1 for t in tracks if self.kind_of(t) == "w")
        owner = (got or {}).get("owner", "")
        n = len(tracks) if here else (got or {}).get("total") or len(tracks)
        sub = [f"{n} song{'s' if n != 1 else ''}" + (" on this computer" if here else ""),
               (got or {}).get("sub", "") if (got or {}).get("mix") else
               "in Mild Lyrics" if local else "made by you" if mine else (f"by {owner}" if owner else "")]
        if wbw:
            sub.append(f"{wbw} with word-by-word lyrics here")
        if not local and not self.online and held is not None and not uri.startswith("mild:"):
            sub.append("as Spotify last showed it")
        mosaic = tracks[:4] if local and len(tracks) >= 4 else None
        art = arg.get("art") if uri.startswith("mild:mix:") and arg.get("art") else (got or arg).get("art", "")
        kicker = "MADE FROM YOUR LISTENING" if uri.startswith("mild:mix:") else "PLAYLIST"
        who_ = sub[1] or ("Made from your listening" if uri.startswith("mild:mix:") else "Playlist")
        tint = self.art_tint(art) if not mosaic else self.accent()
        self.tint_now = tint
        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)
        by, tx, bottom = self.hero(p, x, y, w, art, kicker, (got or arg).get("name", ""), [], mosaic=mosaic,
                                   second=[who_[:1].upper() + who_[1:]],
                                   caption=" · ".join(s_ for s_ in [kicker.title() if kicker == "PLAYLIST" else ""]
                                                      + [sub[0]] + sub[2:] if s_), tint=tint)
        item = dict(got or arg, kind="playlist", tracks=tracks)
        b = self.button(p, tx, by, "Play", "play_item", item, icon="play", style="primary")
        b = self.button(p, b.right() + S(8), by, "Shuffle", "shuffle_item", item, icon="shuffle")
        if editable:
            b = self.button(p, b.right() + S(8), by, "Done" if self.pl_edit else "Edit", "act", "pl_edit", icon="pen",
                            style="primary" if self.pl_edit else "soft")
        if local and self.pl_edit:
            b = self.button(p, b.right() + S(8), by, "Rename", "act", "pl_rename")
            b = self.button(p, b.right() + S(8), by, "Delete", "act", "pl_delete", icon="trash")
        if got is not None and not self.pl_edit and b.right() + S(300) < x + w:
            self.filters_bar(p, x, by, w, "playlist", HERE, default=HERE[1] if self.offline else "")
        y = max(bottom, by + S(40)) + S(30)
        if got is None:
            return self.empty(p, x, y, w, "Putting it together from what you play…" if uri.startswith("mild:mix:")
                              else "Loading…" if self.online or uri.startswith("deezer:") else
                              "This playlist opens when Spotify is connected.")
        if not tracks:
            return self.empty(p, x, y, w, "None of its songs is on this computer." if here else
                              "Nothing in it yet. Right-click any song ▸ Add to playlist, or drag "
                              "songs onto it in the sidebar.")
        if self.pl_edit:
            self.text(p, QRectF(x, y - S(18), w, S(18)), "Drag a song to move it, or remove it with ×."
                      + ("" if local else " Changes go straight to Spotify."), 13, W_.Medium, self.a(0.55))
            y += S(10)
        for i, t in enumerate(tracks):
            t["_n"] = i + 1
            t["_on"] = self.is_playing(t)
        if not self.pl_edit:                    # dragging rows moves them in the playlist's own order
            tracks = self.by_sort("playlist", tracks)
        y = self.table(p, x, y, w, tracks, extra=["ALBUM"] if self.bp == "L" else [],
                       sort="" if self.pl_edit else "playlist")
        if self.pl_edit:
            for t, rr in self.row_rects:
                xr = QRectF(rr.right() - S(36), rr.center().y() - S(14), S(28), S(28))
                self.rr(p, xr, S(14), QColor(16, 16, 21, 220))
                self.icon(p, "x", xr.adjusted(S(8), S(8), -S(8), -S(8)))
                self.hit("pl_rm", t, xr)
                if local and t.get("_pi") is not None:
                    self.drops.append(({"to": "row", "i": t["_pi"]}, QRectF(rr)))
        return y

    def by_name(self, kind: str) -> None:
        """A Spotify artist while Spotify is away: page_artist finds the catalogue's own by name.
        (Albums are found in page_album, which also asks for the one it finds.)"""
        arg = self.arg or {}
        uri = arg.get("uri", "")
        if uri and (self.online or not uri.startswith("spotify:") or self.spot.get(f"{kind}:{uri}") is not None):
            return
        self.arg = dict(arg, uri="")

    def page_artist(self, p, x, y, w, L) -> float:
        S = self.S
        self.by_name("artist")
        arg = self.arg or {}
        uri = arg.get("uri", "")
        missing = False
        if not uri:
            got = None
            q = arg.get("name", "")
            sr = self.cat.found(q) if q else None
            if sr is None and q:
                self.cat.lookup(q, first=True)
            a0 = SS.best_artist((sr or {}).get("artists") or [], q)     # not Deezer's guest-only "JAŸ-Z"
            if a0:
                self.arg = dict(arg, uri=a0["uri"], art=a0.get("art", ""))
                self.src(a0["uri"]).artist(a0["uri"])
            missing = sr is not None and a0 is None or not q
        else:
            got = self.src(uri).get("artist:" + uri)
        cat_name, said = (got or arg).get("name", ""), arg.get("name", "")
        # The name as clicked where the catalogue's differs only in punctuation or accents: the
        # credit's "JAŸ-Z" over Deezer's "JAY Z", and Apple's wordmark and bio are found by it.
        name = self.spelt(said if said and SS.norm(said) == SS.norm(cat_name) else cat_name)
        if name:                    # asked with the page, not once the catalogue has answered (4s of its own)
            self.ups.upcoming(name, uri.rsplit(":", 1)[-1] if uri.startswith("spotify:artist:") else "", first=True)
        # Apple Music's head: the picture the width of the page, fading into it, the name centred
        # at its foot and round buttons under the name.
        band_h = S({"L": 420, "M": 340, "S": 260, "XS": 200}[self.bp])
        band = QRectF(self.content.x(), y - S(28), self.content.width(), band_h)
        hdr = (got or {}).get("header") or (got or arg).get("art", "")
        if hdr:
            # On whole device pixels: at a fractional edge the clip let one more row of the
            # picture through than the fade covered, a bright seam under the header.
            dt = p.deviceTransform()
            d = dt.mapRect(band)
            band = dt.inverted()[0].mapRect(QRectF(QPointF(round(d.left()), round(d.top())),
                                                   QPointF(round(d.right()), round(d.bottom()))))
            p.save()
            p.setClipRect(band, Qt.ClipOperation.IntersectClip)
            p.setOpacity(0.8)
            self.cover(p, QRectF(band.x(), band.y() - band.width() * 0.2, band.width(), band.width()), hdr, 0, name,
                       label=False)
            p.setOpacity(1.0)
            from PyQt6.QtGui import QLinearGradient
            g = QLinearGradient(band.topLeft(), band.bottomLeft())
            g.setColorAt(0, QColor(16, 16, 21, 40))
            g.setColorAt(0.55, QColor(16, 16, 21, 120))
            g.setColorAt(1, QColor(16, 16, 21, 255))
            p.fillRect(band, g)
            p.restore()
        self.backlink(p, x, y)
        big = {"L": 72, "M": 56, "S": 42, "XS": 30}[self.bp]
        fm = self.fm(big, W_.Black)
        while big > 24 and fm.horizontalAdvance(name) > w:
            big -= 4
            fm = self.fm(big, W_.Black)
        bh = S(56 if self.bp in ("L", "M") else 48)
        ny = band.bottom() - bh - S(22) - S(big * 1.2)
        logo = self.artist_logo(name)
        if logo is not None:        # the artist's own wordmark, as Apple Music shows it
            lh = S(big * 1.6)
            lw = min(w * 0.7, S(620), lh * logo.width() / max(1, logo.height()))
            lh = lw * logo.height() / max(1, logo.width())
            lr = QRectF(x + (w - lw) / 2, ny + S(big * 1.2) - lh, lw, lh)
            p.save()
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(lr, logo, QRectF(logo.rect()))
            p.restore()
        else:
            self.text(p, QRectF(x, ny, w, S(big * 1.2)), name, big, W_.Black, align=Qt.AlignmentFlag.AlignHCenter)
        tracks = self.artist_tops((got or arg).get("name", ""),
                                  [dict(t, kind="track", _ctx=uri) for t in (got or {}).get("tracks") or []], uri)
        item = dict(got or arg, kind="artist", tracks=tracks)
        fol = dict(got or arg, kind="artist")
        saved = self.follows(fol)
        small = S(42 if self.bp in ("L", "M") else 36)
        gap = S(14)
        # Play under the middle of the name; the others around it (the row as a whole centred put
        # Play, third of four, off the middle).
        px_ = x + (w - bh) / 2
        by_ = band.bottom() - bh - S(10)
        sy = by_ + (bh - small) / 2
        # Round buttons have no words: what each does shows under it while the pointer is on it.
        mix = ("mix", dict(got or arg, kind="artist", name=name))
        rounds = [
            (self.button(p, px_ - (small + gap) * 2, sy, "", "act", mix, icon="radio", h=small / self.u), ("act", mix),
             f"{name} mix: your songs by them, with similar artists between"),
            (self.button(p, px_ - (small + gap), sy, "", "shuffle_item", item, icon="shuffle", h=small / self.u),
             ("shuffle_item", item), "Shuffle their top songs"),
            (self.button(p, px_, by_, "", "play_item", item, icon="play", style="primary",
                         h=bh / self.u), ("play_item", item), "Play their top songs"),
            (self.button(p, px_ + bh + gap, sy, "", "act", ("follow", fol),
                         icon="check" if saved else "plus", h=small / self.u), ("act", ("follow", fol)),
             "Following · click to stop" if saved else "Follow")]
        for r_, (k_, pl_), say in rounds:
            if self.hot(k_, pl_):
                self.text(p, QRectF(x, band.bottom() + S(4), w, S(22)), say, 13.5, W_.Medium, self.a(0.7),
                          align=Qt.AlignmentFlag.AlignHCenter)
        y = band.bottom() + S(36)
        if got is None:
            return self.empty(p, x, y, w, f"No artist called {name} in the catalogue." if missing else "Loading…")
        for i, t in enumerate(tracks):
            pl = self.log.plays_of(t["name"], name, line=t.get("sub") or name)    # its own cut's plays
            t["_n"] = i + 1
            t["_end"] = f"{pl} play{'s' if pl != 1 else ''}" if pl else self.fmt(t.get("ms", 0))
            said = ", ".join(self.spelt(a) for a in PLG.artists_of(t.get("sub", "")))
            if said != t.get("sub", ""):
                t["_shown"] = said                   # shown only; `sub` stays the catalogue's
        every = sorted((got or {}).get("albums") or [],      # newest first: Deezer lists by kind, then date,
                       key=lambda a: a.get("date") or str(a.get("year") or ""), reverse=True)   # an EP from 2004 led
        soon =[a for a in self.ups.get("upcoming:" + SS.norm(name)) or [] if release_at(a["release"]) > time.time()]
        # Upcoming release: one still to come. Latest release: the newest already out, the catalogue's
        # own latest else the newest it lists. Breaking Benjamin's pre-release stood as its latest.
        now = time.time()
        named_soon = {SS.norm(a.get("name", "")) for a in soon}

        def out_now(a) -> bool:
            return bool(a) and release_at(a.get("release", "")) <= now and SS.norm(a.get("name", "")) not in named_soon
        cat_latest = (got or {}).get("latest")
        released = [a for a in every if out_now(a)]
        latest = cat_latest if out_now(cat_latest) else max(
            released, key=lambda a: (a.get("date") or str(a.get("year") or ""), -released.index(a)), default=None)
        cards = [c_ for c_ in (("Upcoming release", soon[0] if soon else None), ("Latest release", latest)) if c_[1]]
        two = self.bp in ("L", "M")
        lw = w * 0.28 if two and cards else 0.0
        top_y = y
        left_bottom = y
        for head_, rel_ in cards:
            ly = self.head(p, x, left_bottom, lw if two else w, head_)
            cs = min(lw if two else S(150), S(220))
            lat = dict(rel_, kind="album", by=name,       # a latest single of one song: its song's page
                       **({"_single": True} if head_ == "Latest release" and self.maybe_single(rel_) else {}))
            lr = QRectF(x, ly, cs, cs) if two else QRectF(x, ly, S(110), S(110))
            hot = self.hot("item", lat)
            self.cover(p, lr, rel_.get("art", ""), S(8), rel_.get("name", ""))
            if hot:
                self.rr(p, lr, S(8), self.a(0.08))
            tx_, ty_ = (x, lr.bottom() + S(10)) if two else (lr.right() + S(16), ly + S(18))
            tw_ = cs if two else w - S(126)
            at = release_at(rel_.get("release", ""))
            when = (out_on(at) if at > now else
                    day_words(rel_["date"]) if len(rel_.get("date") or "") == 10
                    else str(rel_.get("year", "")))
            self.text(p, QRectF(tx_, ty_, tw_, S(18)), when.upper(), 11.5, W_.Bold, self.a(0.55))
            self.text(p, QRectF(tx_, ty_ + S(18), tw_, S(24)), rel_.get("name", ""), 15.5, W_.Bold)
            n = int(rel_.get("count") or 0)
            kind_ = {"single": "Single", "ep": "EP", "compilation": "Compilation", "compile": "Compilation"}.get(
                rel_.get("type", ""), "Album")
            self.text(p, QRectF(tx_, ty_ + S(42), tw_, S(20)),
                      " · ".join(b for b in (kind_, f"{n} song{'s' if n != 1 else ''}" if n else "") if b),
                      13.5, W_.Medium, self.a(0.55))
            self.hit("item", lat, QRectF(lr.x(), lr.y(), max(lr.width(), tw_), ty_ + S(64) - lr.y()))
            left_bottom = (ty_ if two else max(ty_, lr.bottom() - S(64))) + S(70) + S(14)
        if cards:
            left_bottom -= S(14)
        rx = x + lw + S(36) if two and cards else x
        ry = top_y if two else left_bottom + S(12)
        rw = x + w - rx
        ty = self.top_grid(p, rx, ry, rw, tracks, item)
        y = max(left_bottom, ty) + S(30)
        cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
        named = {SS.norm(s_["name"]) for s_ in soon}
        rest = [a for a in every if SS.norm(a.get("name", "")) not in named]
        shelves = [("Albums", soon + [a for a in rest if a.get("type") in ("album", "")]),
                   ("Singles & EPs", [a for a in rest if a.get("type") in ("single", "ep")]),
                   ("Compilations", [a for a in rest if a.get("type") in ("compilation", "compile")])]
        for title, albs in shelves:
            if albs:
                y = self.head(p, x, y, w, title)
                # A single of one song opens that song's page, not a page holding one song (open_single).
                y = self.rail(p, x, y, w, [dict(a, sub=self.album_when(a),
                                                **({"_single": True} if title == "Singles & EPs"
                                                   and self.maybe_single(a) else {})) for a in albs],
                              cols, f"artist|{uri or name}|{title}") + S(10)
        rel = (got or {}).get("related") or []
        if rel:
            heard = self.log.heard_artists()
            rel = [dict(a, sub="In your rotation" if a["name"].lower() in heard else "New to you") for a in rel]
            y = self.head(p, x, y, w, "Similar artists", "Ones you already play are marked")
            y = self.rail(p, x, y, w, rel, cols, f"artist|{uri or name}|related", round_=True)
        bio = self.artist_look(name).get("bio", "")
        if bio:
            y = self.about(p, x, y + S(10), w, f"About {name}", bio, "Apple Music", "about|" + (uri or name))
        return y

    def artist_look(self, name: str) -> dict:
        """Apple Music's wordmark and bio for the artist (SS.apple_artist_look), kept like a
        song's credits; {} while asked or when Apple has neither."""
        if not name:
            return {}
        key = "applelook1|" + SS.norm(name)
        wk = "apple|" + key
        if wk not in self.words:
            self._ask(wk, key, lambda: SS.apple_artist_look(name))
        return (self.words.get(wk) or {}).get("got") or {}

    def artist_logo(self, name: str):
        """The artist's wordmark from Apple Music as a pixmap, light enough to read on the dark
        page (a dark one is drawn in white, as Apple does); None while asked or when it has none."""
        url = self.artist_look(name).get("logo", "")
        pm = self.v.thumb(url) if url else None
        if pm is None or pm.isNull():
            return None
        done = self.__dict__.setdefault("_logos", {})
        hit = done.pop(url, None)
        if hit is not None and hit[0] is pm:
            done[url] = hit                 # the most recent last
            return hit[1]
        img = pm.toImage()
        lum, n = 0.0, 0
        for i in range(48):
            for j in range(16):
                c = img.pixelColor(int((i + 0.5) * img.width() / 48), int((j + 0.5) * img.height() / 16))
                if c.alpha() > 128:
                    lum += c.lightnessF()
                    n += 1
        out = pm
        if n and lum / n < 0.4:
            out = QPixmap(pm.size())
            out.setDevicePixelRatio(pm.devicePixelRatio())
            out.fill(Qt.GlobalColor.transparent)
            q = QPainter(out)
            q.drawPixmap(0, 0, pm)
            q.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
            q.fillRect(out.rect(), INK)
            q.end()
        done[url] = (pm, out)
        # Kept for the last few artists only. Every logo used to stay for the whole
        # session, the cache's copy and the tinted one (~1.5MB an artist, and again
        # as a GL texture): browsing artists grew without end (2026-12-05).
        while len(done) > LOGOS_KEPT:
            done.pop(next(iter(done)))
        return out

    def top_grid(self, p, x, y, w, tracks: list, item: dict) -> float:
        """Apple Music's Top Songs on an artist page: two columns of three rows (one column on a
        narrow window), each a small cover, the title and its album; the heading opens them all."""
        S = self.S
        from home_page import Ctx
        y = self.head(p, x, y, w, "Top songs", go=("top_songs", item))
        cols = 2 if w > S(560) else 1
        per = 3 if cols == 2 else 4
        shown = tracks[:cols * per]
        ctx = Ctx(tracks)
        gap = S(24)
        cw = (w - gap * (cols - 1)) / cols
        rh = S(60)
        for i, t in enumerate(shown):
            c, r = divmod(i, per)
            rr = QRectF(x + c * (cw + gap), y + r * rh, cw, rh)
            if r:
                p.fillRect(QRectF(rr.x() + S(56), rr.y(), cw - S(56), 1), self.a(0.08))
            if not self.vis(rr):
                continue
            hot = self.hot("item", t) or self.hot("heart", t)
            if hot or self.is_playing(t):
                self.rr(p, rr.adjusted(-S(6), S(2), S(6), -S(2)), S(8), self.a(0.06))
            cov = QRectF(rr.x(), rr.y() + (rh - S(44)) / 2, S(44), S(44))
            self.cover(p, cov, t.get("art", ""), S(6), t.get("name", ""), label=False)
            if hot:
                p.fillRect(cov, QColor(0, 0, 0, 90))
                self.icon(p, "play", cov.adjusted(S(14), S(14), -S(13), -S(14)))
            tx = cov.right() + S(12)
            end = t.get("plays_text", "") or t.get("_end", "")
            ew = self.fm(13, W_.Medium).horizontalAdvance(end) + S(10) if end else 0.0
            self.text(p, QRectF(tx, rr.y() + S(10), rr.right() - tx - ew - S(26), S(22)), t.get("name", ""), 15,
                      W_.DemiBold, self.accent()[1] if self.is_playing(t) else INK)
            sub = " · ".join(b for b in (t.get("album", ""), KIND_LABEL.get(self.kind_of(t) or "", "")
                                         if self.kind_of(t) == "w" else "") if b) or self.who(t)
            self.text(p, QRectF(tx, rr.y() + S(32), rr.right() - tx - ew - S(26), S(20)), sub, 13, W_.Medium,
                      self.a(0.55))
            if end:
                self.text(p, QRectF(rr.right() - ew - S(26), rr.y(), ew, rh), end, 13, W_.Medium, self.a(0.5),
                          Qt.AlignmentFlag.AlignRight)
            self.heart(p, QRectF(rr.right() - S(16), rr.center().y() - S(8), S(16), S(16)), t)
            t["_list"] = ctx
            self.hit("item", t, QRectF(rr.x(), rr.y(), rr.width() - S(24), rr.height()))
        rows = min(per, len(shown))
        return y + rows * rh

    def artist_tops(self, name: str, cat: list, uri: str = "") -> list:
        """An artist's top songs: YouTube Music's order and plays (SS.yt_artist_top), each as the
        catalogue's copy when it has one, then the catalogue's own top songs. Deezer's put a new
        single first and left out Second & Sebring (2026-10-25)."""
        if not name:
            return cat
        self.yt.artist_top(name)
        yt = (self.yt.get("top:youtube:" + name) or {}).get("tracks") or []
        if not yt:
            return cat
        mine = {SS.norm(t.get("name", "")): t for t in cat}
        if mine and not any(SS.norm(t["name"]) in mine for t in yt):
            return cat              # none of the catalogue's songs: a namesake's channel ("Yves" for "Yves!")
        out, used = [], set()
        for t in yt:
            key = SS.norm(t["name"])
            if key in used:
                continue
            used.add(key)
            c = mine.get(key)
            out.append(dict(c, plays_text=t["plays_text"]) if c else dict(t, _ctx=uri) if uri else dict(t))
        return out + [t for t in cat if SS.norm(t.get("name", "")) not in used]

    @staticmethod
    def album_when(a: dict) -> str:
        """An album tile's line: its year, or its release day while it is still to come."""
        at = release_at(a.get("release", ""))
        return out_on(at) if at > time.time() else str(a.get("year", ""))

    def page_artist_top(self, p, x, y, w, L) -> float:
        """An artist's top songs in full, from the artist page's Top songs heading."""
        S = self.S
        arg = self.arg or {}
        uri = arg.get("uri", "")
        got = self.src(uri).get("artist:" + uri) if uri else None
        cat_name = (got or arg).get("name", "")
        y = self.backlink(p, x, y) + S(24)
        y = self.title(p, x, y, w, "Top songs", self.spelt(cat_name)) + S(16)
        tracks = self.artist_tops(cat_name, [dict(t, kind="track", _ctx=uri) for t in (got or {}).get("tracks") or []],
                                  uri)
        # most played first (2026-10-25); YouTube's order breaks ties ("29M" and "29M"), songs without a count last
        tracks.sort(key=lambda t: -SS.plays_of(t.get("plays_text", "")))
        item = dict(got or arg, kind="artist", tracks=tracks)
        b = self.button(p, x, y, "Play", "play_item", item, icon="play", style="primary")
        self.button(p, b.right() + S(8), y, "Shuffle", "shuffle_item", item, icon="shuffle")
        y += S(64)
        if not tracks:
            return self.empty(p, x, y, w, "Loading…" if got is None else f"No top songs for {cat_name}.")
        plays = any(t.get("plays_text") for t in tracks)
        rows = [dict(t, _n=i + 1, _x=([t.get("plays_text", "")] if plays else []) + [t.get("album", "")])
                for i, t in enumerate(tracks)]
        return self.table(p, x, y, w, rows, extra=(["PLAYS"] if plays else []) + ["ALBUM"], ctx_uri=uri)

    def spelt(self, name: str) -> str:
        """An artist's name as the player writes it ("shambles") where the catalogue
        capitalises it ("Shambles"): the playing song's credits, else the play log's."""
        low = name.lower()
        for a in self.v.credits() or []:
            if a.get("name", "").lower() == low:
                return a["name"]
        if getattr(self, "_spell_rev", None) != self.log.rev:
            self._spell = {a.lower(): a for r in self.log.load() for a in PLG.artists_of(r.get("artist", ""))}
            self._spell_rev = self.log.rev
        return self._spell.get(low, name)

    def who(self, it: dict) -> str:
        """Its artists as shown, "A, B & C"; the data keeps "A, B" (song_key reads it)."""
        if it.get("_shown"):
            return it["_shown"]
        sub = it.get("sub") or it.get("artist") or ""
        names = [a.get("name", "") if isinstance(a, dict) else str(a) for a in it.get("artists") or []]
        names = [n for n in names if n]
        if len(names) > 1 and it.get("kind") in (None, "track", "local", "song") and sub == ", ".join(names):
            return join_names(names)
        return sub

    def is_current(self, arg: dict) -> bool:
        """This song is the one playing, by its uri or its track id (a Deezer row's, by name)."""
        tid = tid_of_uri(arg.get("uri", "")) or self.tid_by_name(arg)
        return self.is_playing(arg) or bool(tid) and tid == (self.v.clock.tid or "")

    def fetch_source(self, arg: dict, tid: str, name: str, cur: bool) -> None:
        """One source's lyrics for this song, to compare with the ones in use."""
        import threading
        key = f"src|{tid}|{name}"
        self.words[key] = None
        v = self.v
        meta = dict(v.clock.meta or {}) if cur else {
            "title": arg.get("name", ""), "artist": arg.get("sub", ""), "album": arg.get("album", ""),
            "length": (arg.get("ms") or 0) / 1000.0}
        split, threshold = v.lyric_split()

        def work():
            got = {"lines": [], "source": name, "tid": tid, "kind": ""}
            try:
                import lyric_sources as LS
                import lyric_doc as SL
                fn = dict(LS.PROVIDERS).get(name)
                doc = LS._asks(name, lambda: fn(tid, meta), tid) if fn else None
                if isinstance(doc, dict):
                    shaped = v.fetcher.shaped_copy(doc)       # as the lyrics view would draw it
                    got.update(lines=SL.timeline(shaped, split=split, threshold=threshold), kind=LS.quality(doc),
                               spicy=LS.spicy_made(doc), people=self.sync_people(doc))
            except Exception as e:                          # noqa: BLE001
                got["error"] = str(e)[:120]
            self.words_ready.emit(key, got)
        threading.Thread(target=work, daemon=True, name="lyrics-compare").start()

    @staticmethod
    def sync_people(body) -> tuple:
        """(makers, uploaders) of a sync, as lyrics_gui.credited gives them for the lyrics
        view's credit block: Spicy Lyrics' TTMLUploadMetadata, else Unison's submitter."""
        import lyric_sources as LS
        try:
            doc = SL.payload(body) if isinstance(body, dict) else None
            doc = doc if isinstance(doc, dict) else (body if isinstance(body, dict) else {})
            meta = doc.get("TTMLUploadMetadata")
            meta = meta if isinstance(meta, dict) else {}
            makers = LS.people_of(meta.get("Maker")) or LS.people_of(LS.maker_slot(doc))
            return makers, LS.people_of(meta.get("Uploader"))
        except Exception:                                    # noqa: BLE001
            return [], []

    @staticmethod
    def people_bits(people) -> list:
        """The song page's made-by credit as link_line bits: "Made by A · Uploaded by B", each
        name with a page linked as Spicy Lyrics' terms ask; the uploader is the maker when
        Maker is empty, as in the lyrics view."""
        makers, uploaders = people or ([], [])
        bits: list = []

        def add(lead: str, who: list) -> None:
            bits.append((" · " if bits else "") + lead)
            for i, one in enumerate(who):
                if i:
                    bits.append(", ")
                url = str(one.get("url") or "")
                bits.append({"kind": "web", "name": one["name"], "url": url}
                            if url.startswith("https://") else one["name"])
        if makers:
            add("Made by ", makers)
        if uploaders:
            add("Uploaded by " if makers else "Made by ", uploaders)
        return bits

    def song_lines(self, arg: dict, cur: bool) -> tuple[list[dict], str, str]:
        """(lines, source label, track id) for a song's page: the playing song's own,
        else its lyrics fetched as the page opened (the same walk as playing would)."""
        v = self.v
        if cur and v.lines:
            return [ln for ln in v.lines if (ln.get("text") or "").strip()], v.lyric_source_label(), v.clock.tid or ""
        key = arg.get("uri") or (arg.get("name", "") + "|" + arg.get("sub", ""))
        got = self.words.get(key)
        if key not in self.words:
            self.fetch_words(arg)
            return [], "", ""
        if got is None:
            return [], "", ""
        src = got.get("source", "")
        try:                                # as the playing song's is named: "Spicy Lyrics · Spotify"
            label = v.source_name_of(src, SL.payload(got["doc"]) or {}) if got.get("doc") else ""
        except Exception:                                    # noqa: BLE001
            label = ""
        label = label if label and label != "—" else {"spicy": "Spicy Lyrics", "apple": "Apple Music"}.get(src, src)
        return [ln for ln in got.get("lines") or [] if (ln.get("text") or "").strip()], label, got.get("tid", "")

    @staticmethod
    def is_single(arg: dict) -> bool:
        """A release that is the song on its own: "LV Sandals - Single" for "LV Sandals"."""
        album, title = arg.get("album") or "", arg.get("name") or arg.get("title") or ""
        if re.search(r"\s-\s(single|ep)$", album, re.I):
            return bool(re.search(r"\s-\ssingle$", album, re.I)) or SS.norm(album[:album.rfind(" - ")]) == SS.norm(title)
        return bool(album) and SS.norm(album) == SS.norm(title)

    def page_song(self, p, x, y, w, L) -> float:
        S, v = self.S, self.v
        arg = self.arg or {}
        y0, y = y, y + self.S(58)           # its back button: after the glow
        cur = self.is_current(arg)
        second = []
        artists = arg.get("artists") or [{"name": n.strip(), "uri": ""}
                                           for n in (arg.get("sub") or "").split(",") if n.strip()]
        # Those the title already names ("Feels (feat. Pharrell Williams, Katy Perry & Big Sean)") are
        # not said again under it: Apple Music's line is then the lead artist alone.
        named = {SS.norm(n) for m in FEAT_IN_TITLE.finditer(arg.get("name", "")) for n in credit_names(m.group(1))}
        said = [a for i, a in enumerate(artists) if not i or SS.norm(a.get("name", "")) not in named]
        for i, a in enumerate(said):
            if i:
                second.append(" & " if i == len(said) - 1 else ", ")
            second.append({"kind": "artist", "uri": a.get("uri", ""), "name": a.get("name", "")})
        rels = self.releases_of(arg)
        single = (rels or {}).get("single")
        lead_ = artists[0]["name"] if artists else ""
        bys = [a.get("name", "") for a in artists[1:]]
        # The album it is on stays the link; a song whose own release is its single links the
        # album or EP it was later put on (From the Start, on Good Kid 4).
        home = None
        # A title track (Popular Monster on Popular Monster) is named as its single is: it is on an
        # album when the releases found have one by that name (its page, not the single's the
        # catalogue may have named).
        same = next((a for a in (rels or {}).get("albums") or []
                     if arg.get("album") and RL.key(a.get("name", "")) == RL.key(arg["album"])), None)
        if arg.get("album") and not self.is_single(arg):
            home = {"kind": "album", "uri": arg.get("album_uri", ""), "name": arg["album"], "sub": lead_,
                    "art": arg.get("art", ""), "bys": bys}
        elif (rels or {}).get("albums"):
            a = same or rels["albums"][0]
            home = {"kind": "album", "uri": a.get("uri", ""), "name": a["name"], "sub": lead_, "art": a.get("art", ""),
                    "bys": bys}
        # "Single" waits for the releases while it rests only on the names matching (a title track)
        sure = rels is not None or bool(single) or not SS.norm(arg.get("album") or "") == SS.norm(
            arg.get("name") or arg.get("title") or "")
        cap: list = [home] if home else (["Single"] if (arg.get("album") or single) and sure else [])
        # A single has no album page to tell its genre and day, so its own line does: "Single ·
        # Rock · 20 November 2019"; the genre opens its page as an album's does.
        genre = (rels or {}).get("genre", "") if not home else ""
        if genre and cap:
            cap = cap + [{"kind": "genre", "name": genre, "uri": "genre:" + SS.genre_key(genre)}]
        # The year the song came out, its day while the pointer is on it: its own, which can be its
        # single's, before the album's (From the Start, 11 May 2023, on Bewitched in July).
        day = self.song_day(arg, rels)
        said = day_words(day)
        if day[:4] and not home and said:
            cap = dotted(cap + [said])
        elif day[:4]:
            early = bool(home) and bool(single) and single.get("date") == day
            cap = dotted(cap + [{"tip": f"Released {said}" + (" as a single" if early else ""), "name": day[:4]}
                                if said else day[:4]])
        else:
            cap = dotted(cap)
        pl = self.log.plays_of(arg.get("name", ""), (arg.get("sub") or "").split(",")[0],
                               line=arg.get("sub") or "")     # the feat. version is another song
        extra = [b for b in (self.fmt(arg.get("ms", 0)),
                             (f"played {pl} time{'s' if pl != 1 else ''}" if pl else "")) if b]
        if extra:
            cap.append((" · " if cap else "") + " · ".join(extra))
        art = (single or {}).get("art") or arg.get("art", "")        # the single's cover over the album's
        tint = self.art_tint(art)
        self.tint_now = tint
        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)
        by, tx, bottom = self.hero(p, x, y, w, art, "SONG", arg.get("name", ""), [], second=second, caption=cap,
                                   tint=tint)
        # Apple Music's row: Play in words, the rest behind round buttons (six labelled ones in a
        # row read as a toolbar, and wrapped on a narrow window). Radio, queue, the editor and
        # playlists are in the ⋯ menu, the one a right-click opens; the lyrics are the top bar's.
        b = self.button(p, tx, by, "Play", "play_item", arg, icon="play", style="primary")
        if self.likeable(dict(arg, kind=arg.get("kind") or "track")):
            on = self.is_liked(arg)
            b = self.button(p, b.right() + S(10), by, "", "heart", arg, icon="heartF" if on else "heart")
        self._more_at = self.button(p, b.right() + S(10), by, "", "more", arg, icon="more")
        y = max(bottom, by + S(40)) + S(36)
        lines, src, tid = self.song_lines(arg, cur)
        kind = self.kind_of(arg)
        skey = arg.get("uri") or (arg.get("name", "") + "|" + arg.get("sub", ""))
        doc = None if kind or cur else (self.words.get(skey) or {}).get("doc")
        if doc:                             # unknown to the index: the lyrics this page fetched say
            import lyric_sources as LS
            try:
                kind = {"syllable": "w", "line": "l"}.get(LS.quality(doc), "")
            except Exception:                                # noqa: BLE001
                pass
        shown = self.src_show.get(skey)
        asking = False
        import lyric_sources as LS
        spicy = LS.spicy_made(v.body if cur else (self.words.get(skey) or {}).get("doc"))
        people = self.sync_people(v.body if cur else (self.words.get(skey) or {}).get("doc"))
        if shown and tid:
            k = f"src|{tid}|{shown[0]}"
            if k not in self.words:
                self.fetch_source(arg, tid, shown[0], cur)
            got = self.words.get(k)
            asking = got is None
            spicy = bool((got or {}).get("spicy"))
            people = (got or {}).get("people") or ([], [])
            lines =[ln for ln in (got or {}).get("lines") or [] if (ln.get("text") or "").strip()]
            src = shown[1]                    # "Showing" in Sources says it is a comparison
            kind = {"syllable": "w", "line": "l"}.get((got or {}).get("kind", ""), "")
        self._song_shown = lines
        self._song_spicy = spicy            # Spicy Lyrics' terms: shown, never copied out
        # Apple Music's song page: a few of its lines, the ones being sung, with the sources
        # beside them; each scrolls on its own. Under each other on a narrow window.
        note = " · ".join(b_ for b_ in (src, {"w": "word-by-word", "l": "line timing", "r": "romanised"}.get(
            kind or "", "")) if b_)
        two = self.bp in ("L", "M")
        p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
        y += S(22)
        lw = w * 0.56 if two else w
        rx, rw = (x + lw + S(40), w - lw - S(40)) if two else (x, w)
        heights = [S(26) if ln.get("background") else S(38) for ln in lines]
        lyr_h = sum(heights)
        srows = self.src_rows(tid if not cur else None)
        src_h = sum(self.src_tall(r) for r in srows) if srows else S(56)
        cap = S(300 if two else 260)
        hw = self.text(p, QRectF(x, y, lw, S(28)), "Lyrics", 19, W_.Black, self.a(0.62))
        made = self.people_bits(people) if lines else []
        if note or made:                    # who timed it after the source, as the lyrics view credits it
            bits = ([note, " · "] if note and made else [note] if note else []) + made
            self.link_line(p, x + hw + S(12), y + S(2), lw - hw - S(150), bits, 13, W_.Medium,
                           self.a(0.45), self.a(0.85), h=26, underline=False)
        if lines:
            self.button(p, x + lw, y - S(2), "Copy lyrics", "act", ("copy_all", lines), icon="list", h=30, px=13.5,
                        right=True)
        top = y + S(42)
        lh_ = (min(cap, max(lyr_h, src_h, S(120))) if two else min(cap, max(lyr_h, S(60)))) if lines else S(60)
        lbox = QRectF(x - S(10), top, lw + S(10), lh_)
        if lines:
            mid = -1
            st = self.mini_state() if cur else None
            if st:
                # By time, not by text: a repeated chorus lit its first copy and dimmed all before it.
                pos = st[3]
                for i, ln in enumerate(lines):
                    if not ln.get("background") and ln.get("start") is not None and ln["start"] <= pos:
                        mid = i
            lkey = "lyr|" + skey
            most = max(0.0, lyr_h - lh_)
            off = self.scroll_off.get(lkey, 0.0)
            if mid >= 0 and time.monotonic() - self.scroll_at.get(lkey, 0.0) > 4.0:
                # follows the song, the line being sung a little above the middle, unless scrolled by hand
                want = max(0.0, min(most, sum(heights[:mid]) + heights[mid] / 2 - lh_ * 0.4))
                off = want if abs(want - off) < S(1) else off + (want - off) * 0.25
                if off != want:
                    self.v.update()
            off = max(0.0, min(most, off))
            self.scroll_off[lkey] = off
            self.scrollers.append((lkey, lbox, most, "y"))
            light = tint[1] if cur else self.accent()[1]
            p.save()
            p.setClipRect(lbox, Qt.ClipOperation.IntersectClip)
            was, self._hit_clip = getattr(self, "_hit_clip", None), lbox.intersected(self.content)
            yy = top - off
            for i, ln in enumerate(lines):
                rh = heights[i]
                r = QRectF(x - S(10), yy, lw + S(10), rh)
                if r.bottom() > lbox.top() and r.top() < lbox.bottom():
                    t = ln.get("text", "")
                    bg = bool(ln.get("background"))
                    if self.hot("lyr_line", (i, t)):
                        self.rr(p, r, S(6), self.a(0.06))
                    on = i == mid
                    duet = bool(ln.get("opposite"))     # the second voice on the other side, as the lyrics view has it
                    ind = S(18) if bg else 0
                    ink = QColor(light if on else self.a(0.4 if bg else (0.45 if cur and i < mid else 0.8)))
                    # lines fade out at the box's ends, so it reads as a window onto the rest
                    ft = (r.center().y() - lbox.top()) / S(48) + 0.15 if off > 0 else 1.0
                    fb = (lbox.bottom() - r.center().y()) / S(48) + 0.15 if off < most else 1.0
                    ink.setAlphaF(ink.alphaF() * max(0.15, min(1.0, ft, fb)))
                    self.text(p, QRectF(r.x() + S(10) + (0 if duet else ind), r.y(), r.width() - S(20) - ind, rh), t,
                              14.5 if bg else (22 if on else 20), W_.Bold if bg else (W_.Black if on else W_.Bold),
                              ink, Qt.AlignmentFlag.AlignRight if duet else Qt.AlignmentFlag.AlignLeft)
                    self.hit("lyr_line", (i, t), r)
                yy += rh
            self._hit_clip = was
            p.restore()
        else:
            fetching = not cur and skey in self.words and self.words.get(skey) is None
            if shown and tid:
                say = f"Asking {shown[1]}…" if asking else f"{shown[1]} has no lyrics for this song."
            else:
                say = "Looking for its lyrics…" if fetching else "No lyrics were found for this song."
            self.wrap(p, x, top, lw, say, 15, W_.Medium, self.a(0.55))
        if two:
            sy = y
            sh = lh_ if lines else min(cap, max(src_h, S(120)))
        else:
            sy = lbox.bottom() + S(30)
            sh = min(cap, src_h)
        self.text(p, QRectF(rx, sy, rw, S(28)), "Sources", 19, W_.Black, self.a(0.62))
        sbox = QRectF(rx - S(16), sy + S(42) - S(6), rw + S(16), sh + S(6))
        skey2 = "src|" + skey
        smost = max(0.0, src_h - sh)
        soff = max(0.0, min(smost, self.scroll_off.get(skey2, 0.0)))
        self.scroll_off[skey2] = soff
        self.scrollers.append((skey2, sbox, smost, "y"))
        self.song_sources(p, rx, sy + S(42) - S(28), rw, tid if not cur else None, shown[0] if shown and tid else None,
                          tid, bare=True, rows=srows, clip=sbox, scroll=soff)
        hint = self.src_hint(tid, cur)
        bottom_ = max(lbox.bottom(), sbox.bottom())
        if hint:
            self.text(p, QRectF(rx, sbox.bottom() + S(8), rw, S(20)), hint, 12.5, W_.Medium, self.a(0.4))
            bottom_ = max(lbox.bottom(), sbox.bottom() + S(28))
        y = bottom_ + S(30)
        if v.home_credits:
            y = self.song_credits(p, x, y, w, arg, cur)
        # Every album and EP it is on, then its single: shown once it is on any (a song only ever
        # out as its single has its cover up top already).
        albums_ = list((rels or {}).get("albums") or [])
        on = albums_ + ([single] if single else [])
        if albums_:
            tiles = [{"kind": "album", "uri": r.get("uri", ""), "name": r["name"], "art": r.get("art", ""),
                      "by": lead_, "bys": bys, "sub": " · ".join(b for b in ({"album": "Album", "ep": "EP"}.get(r["type"], "Single"),
                                                    r.get("year", "")) if b)} for r in on]
            p.fillRect(QRectF(x, y, w, 1), self.a(0.10))
            y = self.head(p, x, y + S(22), w, "Appears on")
            y = self.tiles(p, x, y, w, tiles, {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp], max_rows=1)
        a0 = (arg.get("artists") or [{}])[0]
        if a0.get("uri"):
            ag = self.src(a0["uri"]).get("artist:" + a0["uri"])
            if ag is None and not (a0["uri"].startswith("spotify:") and not self.online):
                self.src(a0["uri"]).artist(a0["uri"], first=False)     # read before its link is clicked
            sim = []
            for rel in (ag or {}).get("related", [])[:6]:
                rg = self.src(rel["uri"]).get("artist:" + rel["uri"])
                if rg is None:
                    self.src(rel["uri"]).artist(rel["uri"], first=False)    # not ahead of a page clicked to
                    continue
                if rg.get("tracks"):
                    sim.append(dict(rg["tracks"][0], kind="track", why=f"Near {a0.get('name', '')}"))
            if sim:
                y = self.head(p, x, y, w, f"If you like {arg.get('name', '')}", "From artists near this one")
                cols = {"L": 6, "M": 4, "S": 3, "XS": 2}[self.bp]
                y = self.tiles(p, x, y, w, sim, cols, max_rows=1)
        return y

    def src_hint(self, tid, cur: bool) -> str:
        """The Sources label's note: what a click on a source does."""
        return "Click one to compare its lyrics above; Use makes it this song's." if tid or cur else ""

    # ------------------------------------------------------------ radio
    STATION_VIEWS = ["Favourites", "Popular", "Your country"]

    def stations_for(self, view: str) -> tuple[list[dict] | None, str]:
        """(rows or None while they are asked for, what went wrong) for a view of the Radio page."""
        if view == "Favourites":
            return self.stations.rows, ""
        q = self.filters.get("station_q", "") if view == "Search" else ""
        wk = f"stations|{view}|{q}"
        if wk not in self.words:
            if self.offline:
                return [], "You're offline."
            self.words[wk] = None
            work = ((lambda: RDO.search(q)) if view == "Search" else
                    (lambda: RDO.popular(RDO.country())) if view == "Your country" else (lambda: RDO.popular("")))

            def run():
                try:
                    self.words_ready.emit(wk, {"rows": work()})
                except Exception as e:                      # noqa: BLE001
                    self.words_ready.emit(wk, {"rows": [], "error": str(e)[:120]})
            threading.Thread(target=run, daemon=True, name="stations").start()
        got = self.words.get(wk)
        if got is None:
            return None, ""
        return got.get("rows") or [], "The station list could not be reached." if got.get("error") else ""

    def page_stations(self, p, x, y, w, L) -> float:
        """Radio: the station on air, your kept stations, and the Radio Browser list."""
        S, radio = self.S, self.v.radio
        views = self.STATION_VIEWS + (["Search"] if self.filters.get("station_q") else [])
        view = self.filters.get("stations") or ("Favourites" if self.stations.rows else "Popular")
        if view not in views:
            view = "Popular"
        self.filters["stations"] = view             # the chips light the one shown
        y = self.list_head(p, x, y, w, "stations", "Stations from the community Radio Browser list", views,
                           action="Search stations…", action_kind="station_search")
        st = radio.station if radio is not None and radio.active else None
        if st:
            card = QRectF(x, y, w, S(92))
            self.rr(p, card, S(14), self.a(0.06), self.a(0.10))
            self.cover(p, QRectF(x + S(14), y + S(14), S(64), S(64)), st.get("art", ""), S(8), st.get("name", ""),
                       label=False)
            said = radio.title if radio.playing else "Paused"
            self.text(p, QRectF(x + S(94), y + S(10), w - S(460), S(22)), "ON AIR" if radio.playing else "TUNED TO",
                      11.5, W_.Bold, self.a(0.5), elide=False)
            self.text(p, QRectF(x + S(94), y + S(30), w - S(460), S(28)), st.get("name", ""), 19, W_.Black)
            self.text(p, QRectF(x + S(94), y + S(58), w - S(460), S(22)), said or st.get("sub", ""), 14, W_.Medium,
                      self.a(0.6))
            kept = self.stations.has(st)
            b = self.button(p, x + w - S(16), y + S(26), "Stop", "act", "station_stop", icon="x", right=True)
            b = self.button(p, b.x() - S(8), y + S(26), "Kept" if kept else "Keep", "act", "station_keep",
                            icon="heartF" if kept else "heart", right=True)
            self.button(p, b.x() - S(8), y + S(26), "Pause" if radio.playing else "Play", "act", "station_toggle",
                        icon="pause" if radio.playing else "play", style="primary", right=True)
            y = card.bottom() + S(24)
        rows, why = self.stations_for(view)
        if rows is None:
            return self.empty(p, x, y, w, "Asking Radio Browser…")
        if not rows:
            return self.empty(p, x, y, w, why or (
                "No stations kept yet. Play one and press Keep." if view == "Favourites" else
                f"No station is called “{self.filters.get('station_q', '')}”." if view == "Search" else
                "Radio Browser lists none for this country." if view == "Your country" else "No stations were listed."))
        cols = {"L": 8, "M": 6, "S": 4, "XS": 3}[self.bp]
        return self.tiles(p, x, y, w, rows, cols, px=14.5)

    def station_search(self) -> None:
        q, ok = self.v.ask_text("Radio", "Station name:", self.filters.get("station_q", ""))
        q = " ".join(str(q or "").split())
        if ok and q:
            self.filters["station_q"], self.filters["stations"] = q, "Search"
            self.v.update()

    def play_station(self, st: dict) -> None:
        """Tune in: the own player stands down, Spotify is paused, Radio Browser is told."""
        radio = self.v.radio
        if radio is None or self.offline:
            self.say("You're offline" if self.offline else "Radio is not available here")
            return
        if self.v.listen.binds():
            self.say("Stations cannot be shared: end the listen-along first" if self.v.listen.role == "host"
                     else "Leave the listen-along first: a station cannot be shared")
            return
        self.release_pin_for("mild")
        if self.player.active:
            self.player.stand_down()
        if not radio.play(st):
            self.say("Qt Multimedia is not available, so stations cannot play here")
            return
        if self.online:
            self.pause_spotify()
        threading.Thread(target=lambda: _quiet(RDO.clicked, st.get("uuid", "")), daemon=True,
                         name="station-click").start()
        self.say(f"Tuned to {st.get('name', '')}")

    # ------------------------------------------------------------ credits
    def _ask(self, wk: str, key: str, work) -> None:
        """An answer for self.words[wk]: the kept one, else `work()` on a thread (kept when it answers)."""
        known, got = self.credits_kept.get(key)
        if known:
            self.words[wk] = {"got": got}
            return
        if self.offline:
            self.words[wk] = {"got": None, "offline": True}
            return
        self.words[wk] = None

        def run():
            try:
                got = work()
                self.credits_kept.put(key, got)
                self.words_ready.emit(wk, {"got": got})
            except Exception as e:                          # noqa: BLE001  asked again next session
                self.words_ready.emit(wk, {"got": None, "error": str(e)[:120]})
        threading.Thread(target=run, daemon=True, name="credits").start()

    def releases_of(self, arg: dict) -> dict | None:
        """The single, albums and EPs a song is on (releases.of), kept like its credits; None while asked."""
        title = arg.get("name") or arg.get("title") or ""
        names = credit_names(arg.get("sub") or arg.get("artist") or "") or [""]
        lead, others = names[0], [n for n in names[1:] if n]
        isrc = arg.get("isrc") or ""
        # rel4: a single apart from its album of the same name, and the song's genre
        # rel3: a song's guests are part of it (Barely Breathing alone showed its feat. single's cover)
        key = "rel4|" + CR.song_key(title, ", ".join([lead] + others), isrc)
        wk = "releases|" + key
        if wk not in self.words and title:
            secs = (arg.get("ms") or 0) / 1000.0
            self._ask(wk, key, lambda: RL.of(title, lead, isrc, secs, others=others))
        return (self.words.get(wk) or {}).get("got")

    def song_day(self, arg: dict, rels: dict | None) -> str:
        """The day a song first came out ("2023-05-11", or "2003" where only the year is known):
        releases_of's, else its album's as the catalogue already holds it; "" until one says."""
        if (rels or {}).get("date"):
            return str(rels["date"])
        u = arg.get("album_uri") or ""
        alb = (self.src(u).get("album:" + u) if u else None) or {}
        return str(alb.get("date") or alb.get("year") or "")

    def credits_of(self, arg: dict, cur: bool) -> tuple[dict | None, bool]:
        """(a song's credits or None, still asking): Apple Music's or MusicBrainz's, and until or unless it
        answers, the writers the playing song's own lyric file names."""
        title = arg.get("name") or arg.get("title") or ""
        lead = (credit_names(arg.get("sub") or arg.get("artist") or "") or [""])[0]
        isrc = arg.get("isrc") or ""
        key = CR.song_key(title, lead, isrc)
        wk = "credits|" + key
        if wk not in self.words and title:
            secs = (arg.get("ms") or 0) / 1000.0
            self._ask(wk, key, lambda: CR.best(title, lead, isrc, secs))
        w = self.words.get(wk)
        got = (w or {}).get("got")
        if got is None and cur:
            got = CR.from_doc(SL.payload(self.v.body or {}))
        return got, wk in self.words and w is None

    CREDIT_PARTS = {"Performed by": "Performing Artists", "Written by": "Composition & Lyrics",
                    "Produced by": "Production & Engineering", "Mixed and engineered by": "Production & Engineering"}
    CREDIT_ROLE = {"Written by": "Songwriter", "Produced by": "Producer", "Mixed and engineered by": "Engineer"}

    def song_credits(self, p, x, y, w, arg: dict, cur: bool) -> float:
        """Who wrote, played and produced it, Apple Music's way: a part each (Performing Artists,
        Composition & Lyrics, Production & Engineering), the people in a grid of round faces,
        each a link to what else they wrote. Returns the y below."""
        S = self.S
        got, asking = self.credits_of(arg, cur)
        if got is None and not asking:
            return y
        parts: dict[str, list] = {}
        for label, people in (got or {}).get("groups") or []:
            part = self.CREDIT_PARTS.get(label, label)
            for person in people:
                role = person.get("role") or self.CREDIT_ROLE.get(label, "")
                parts.setdefault(part, []).append((person, role))
        order = ["Performing Artists", "Composition & Lyrics", "Production & Engineering"]
        names = sorted(parts, key=lambda k: order.index(k) if k in order else len(order))
        if not names:
            cx, cw, cy, ly = self.section(p, x, y, w, "Credits")
            self.text(p, QRectF(cx, cy, cw, S(28)), "Asking for credits…", 15, W_.Medium, self.a(0.55))
            return max(cy + S(28), ly) + S(24)
        for part in names:
            people = parts[part]
            # a click on the part's name copies everyone in it, "A, B & C"
            every = join_names(list(dict.fromkeys(pe.get("name", "") for pe, _r in people)))
            cx, cw, cy, ly = self.section(p, x, y, w, part, copy=every)
            cols = 3 if cw > S(720) else 2 if cw > S(380) else 1
            gap = S(16)
            cell = (cw - gap * (cols - 1)) / cols
            ch = S(68)
            for i, (person, role) in enumerate(people):
                r, c = divmod(i, cols)
                # one box per person and part: the same name in two parts lit both, and the hover
                # was flush right but padded left and up
                box = QRectF(cx + c * (cell + gap) - S(8), cy + r * ch - S(6), cell + S(16), ch - S(4))
                pay = dict(person, _i=f"{part}|{i}", role=role)
                if not self.vis(box):
                    continue
                hot = self.hot("credit", pay)
                if hot:
                    self.rr(p, box, S(10), self.a(0.07))
                av = QRectF(box.x() + S(8), box.center().y() - S(22), S(44), S(44))
                self.cover(p, av, person.get("art", ""), 0, person.get("name", ""), round_=True, label=False)
                ini = initials(person.get("name") or "")
                if not person.get("art"):
                    self.text(p, av, ini, 15, W_.Black, QColor(30, 18, 24), Qt.AlignmentFlag.AlignHCenter)
                tx = av.right() + S(12)
                tw_ = box.right() - tx - S(8)
                ty_ = box.center().y() - (S(21) if role else S(11))
                self.text(p, QRectF(tx, ty_, tw_, S(22)), person.get("name", ""), 15,
                          W_.DemiBold, self.tint_now[1] if hot else INK)
                if role:
                    self.text(p, QRectF(tx, ty_ + S(22), tw_, S(20)), role, 13, W_.Medium, self.a(0.55))
                self.hit("credit", pay, box)
            rows = (len(people) + cols - 1) // cols
            y = max(cy + rows * ch, ly) + S(18)
        if got and got.get("from"):                 # where they all came from: once, under them all
            self.text(p, QRectF(x, y, w, S(20)), f"Credits from {got['from']}", 12.5, W_.Medium, self.a(0.4))
            y += S(26)
        return y + S(6)

    def page_credit(self, p, x, y, w, L) -> float:
        """One writer or producer, opened from a song's credits: their face and name as an artist
        page has them, then the songs MusicBrainz says they wrote, each played by name."""
        S = self.S
        arg = self.arg or {}
        name, mbid = arg.get("name", ""), arg.get("id", "")
        key = "p|" + (mbid or name.lower())
        wk = "person|" + key
        if wk not in self.words:
            self._ask(wk, key, lambda: CR.person(name, mbid))
        w_ = self.words.get(wk)
        got = (w_ or {}).get("got")
        songs = (got or {}).get("songs") or []
        art = arg.get("art", "")
        tint = self.art_tint(art) if art else self.accent()
        self.tint_now = tint
        y0, y = y, y + S(58)
        self.page_glow(p, y, tint[0])
        self.backlink(p, x, y0)
        side = S({"L": 150, "M": 130, "S": 104, "XS": 84}[self.bp])
        av = QRectF(x, y, side, side)
        self.cover(p, av, art, 0, name, round_=True, label=False)
        if not art:
            ini = initials(name or "")
            self.text(p, av, ini, side / self.u * 0.3, W_.Black, QColor(30, 18, 24), Qt.AlignmentFlag.AlignHCenter)
        tx = av.right() + S(28 if self.bp in ("L", "M") else 18)
        tw = x + w - tx
        role = arg.get("role", "")
        big = {"L": 44, "M": 38, "S": 30, "XS": 24}[self.bp]
        fm = self.fm(big, W_.Black)
        shown = (got or {}).get("name") or name
        while big > 20 and fm.horizontalAdvance(shown) > tw:
            big -= 2
            fm = self.fm(big, W_.Black)
        block = (S(20) if role else 0) + S(big * 1.25) + S(22)
        ty = y + (side - block) / 2
        if role:
            self.text(p, QRectF(tx, ty, tw, S(20)), role.upper(), 12.5, W_.Bold, self.a(0.55))
            ty += S(20)
        self.text(p, QRectF(tx, ty, tw, S(big * 1.25)), shown, big, W_.Black)
        ty += S(big * 1.25)
        said = (f"{len(songs)} song{'s' if len(songs) != 1 else ''} written · from MusicBrainz" if songs else
                "Asking MusicBrainz…" if w_ is None else "")
        self.text(p, QRectF(tx, ty, tw, S(22)), said, 14, W_.Medium, tint[1])
        y = av.bottom() + S(36)
        if w_ is None:
            return y
        if not songs:
            return self.empty(p, x, y, w, "You're offline." if w_.get("offline") else
                              "MusicBrainz could not be asked just now." if w_.get("error") else
                              f"MusicBrainz lists no songs written by {name}.")
        y = self.head(p, x, y, w, "Songs they wrote")
        rh = S(56)
        for n, s_ in enumerate(songs):
            row = {"kind": "song", "name": s_["name"], "sub": s_["sub"], "_n": n + 1}
            rr = QRectF(x, y, w, rh)
            if n:
                p.fillRect(QRectF(x + S(44), y, w - S(44), 1), self.a(0.08))
            if self.vis(rr):
                hot = self.hot("item", row)
                if hot:
                    self.rr(p, rr.adjusted(0, S(2), 0, -S(2)), S(8), self.a(0.06))
                    self.icon(p, "play", QRectF(x + S(14), rr.center().y() - S(7), S(13), S(14)), INK)
                else:
                    self.text(p, QRectF(x + S(6), y, S(32), rh), str(n + 1), 14.5, W_.DemiBold, self.a(0.5),
                              Qt.AlignmentFlag.AlignHCenter)
                cx = x + S(52)
                self.text(p, QRectF(cx, y + S(8), w - cx + x - S(12), S(22)), s_["name"], 15.5, W_.Bold)
                others = s_.get("with") or []
                sub = " · ".join(b for b in (s_.get("sub", ""), ("with " + join_names(others[:4]) +
                                                                  (" and others" if len(others) > 4 else ""))
                                             if others else "written alone") if b)
                self.text(p, QRectF(cx, y + S(30), w - cx + x - S(12), S(20)), sub, 13.5, W_.Medium, self.a(0.55))
                self.hit("item", row, rr)
            y += rh
        return y + S(12)

    def src_rows(self, tid) -> list:
        """The song's sources as song_sources lists them ([] before its lyrics were looked for)."""
        try:
            return self.v.source_rows_for_home(tid) if tid != "" else []
        except Exception:                                   # noqa: BLE001
            return []

    def src_tall(self, r: dict) -> float:
        """One source's row: two lines once it was asked, one before."""
        return self.S(56) if r.get("on") or r.get("kind") else self.S(40)

    def song_sources(self, p, x, y, w, tid, shown=None, real: str = "", bare: bool = False, rows=None,
                     clip: QRectF | None = None, scroll: float = 0.0) -> float:
        """Where the lyrics came from, what every other source asked had (its sync), and the
        sources not asked yet. A click on one fetches and shows its lyrics in the Lyrics card,
        to compare (`shown`); Use makes the one shown this song's source (`real`: its track id).
        `clip`: the rows show only in it, moved up by `scroll` (the song page's box)."""
        S = self.S
        real = real or tid or ""
        if rows is None:
            rows = self.src_rows(tid)
        tall = self.src_tall
        h = S(72) + (sum(tall(r) for r in rows) if rows else S(56)) + S(10)
        if bare:            # a part of the song page (section): no box, no title of its own
            x, w, y = x - S(24), w + S(24), y - S(34)
            h -= S(34)
        else:
            self.rr(p, QRectF(x, y, w, h), S(14), self.a(0.05), self.a(0.10))
            self.text(p, QRectF(x + S(24), y + S(20), S(120), S(28)), "Sources", 19, W_.Black)
        if rows and real and any(r.get("picked") for r in rows):
            fm = self.fm(13, W_.Bold)
            say = "your pick · back to auto"
            ar = QRectF(x + w - S(24) - fm.horizontalAdvance(say), y + (S(30) if bare else S(24)),
                        fm.horizontalAdvance(say), S(22))
            self.text(p, ar, say, 13, W_.Bold, self.a(0.8 if self.hot("src_auto", real) else 0.5),
                      Qt.AlignmentFlag.AlignRight, elide=False)
            self.hit("src_auto", real, ar.adjusted(-S(6), -S(4), S(6), S(4)))
        elif rows and not bare:
            self.text(p, QRectF(x + S(120), y + S(24), w - S(144), S(22)), "click one to compare", 13,
                      W_.Medium, self.a(0.45), Qt.AlignmentFlag.AlignRight)
        yy = y + S(62) - scroll
        if clip is not None:
            p.save()
            p.setClipRect(clip, Qt.ClipOperation.IntersectClip)
            was, self._hit_clip = getattr(self, "_hit_clip", None), clip.intersected(self.content)
        if not rows:
            self.wrap(p, x + S(24), yy, w - S(48), "Shows once this song's lyrics have been looked for.",
                      14, W_.Medium, self.a(0.55))
        good = {"syllable": INK, "line": self.a(0.8)}
        for r in rows:
            rh = tall(r)
            row = QRectF(x + S(10), yy - S(6), w - S(20), rh - S(2))
            if not self.vis(row) or (clip is not None and not row.intersects(clip)):
                yy += rh
                continue
            on_show = r["key"] == shown if shown else bool(r.get("on"))
            if on_show or self.hot("src_pick", (r["key"], r["name"], bool(r.get("on")))):
                self.rr(p, row, S(9), self.a(0.08 if on_show else 0.05))
            self.hit("src_pick", (r["key"], r["name"], bool(r.get("on"))), row)
            badge = ("Showing" if shown and r["key"] == shown and not r.get("on") else
                     "In use" if r.get("on") else "")
            got = self.words.get(f"src|{real}|{r['key']}") if real and badge == "Showing" else None
            # it had a sync when asked, or what it has is on screen: it can be the one
            usable = bool(real) and not r.get("on") and (bool(got and got.get("lines"))
                                                        or r.get("kind") in ("syllable", "line"))
            room = S(72) if usable and badge else 0
            if rh < S(56):                                  # not asked yet: one line
                self.text(p, QRectF(x + S(24), yy, w - S(160) - room, S(28)), r["name"], 14.5, W_.Bold,
                          self.a(0.6))
                if not badge:
                    self.text(p, QRectF(x + S(24), yy, w - S(48), S(28)), "Fetch", 13, W_.Bold,
                              self.a(0.75 if self.hot("src_pick", (r["key"], r["name"], False)) else 0.4),
                              Qt.AlignmentFlag.AlignRight)
            else:
                self.text(p, QRectF(x + S(24), yy, w - S(140) - room, S(24)), r["name"], 15.5, W_.Bold,
                          INK if r.get("on") or r.get("kind") in ("syllable", "line") else self.a(0.6))
                self.text(p, QRectF(x + S(24), yy + S(23), w - S(140) - room, S(20)), r["note"], 13, W_.Medium,
                          good.get(r.get("kind"), self.a(0.45)) if not r.get("on") else self.a(0.62))
            if badge == "In use":
                b_ = QRectF(x + w - S(20) - S(76), yy + S(6), S(76), S(30))
                self.rr(p, b_, S(8), INK)
                self.text(p, b_, "In use", 14, W_.Bold, DARK, Qt.AlignmentFlag.AlignHCenter)
            elif badge:
                b_ = QRectF(x + w - S(20) - S(92), yy + (S(6) if rh >= S(56) else S(-1)), S(92), S(30))
                self.rr(p, b_, S(8), None, self.a(0.5))
                self.text(p, b_, "Showing", 14, W_.Bold, INK, Qt.AlignmentFlag.AlignHCenter)
            if usable:
                use = (real, r["key"], r["name"])
                u_ = QRectF((b_.x() - S(8) if badge else x + w - S(20)) - S(64), b_.y() if badge else yy + S(6), S(64), S(30))
                self.rr(p, u_, S(8), QColor(255, 255, 255) if self.hot("src_use", use) else INK)
                self.text(p, u_, "Use", 14, W_.Bold, DARK, Qt.AlignmentFlag.AlignHCenter)
                self.hit("src_use", use, u_)
            yy += rh
        if clip is not None:
            self._hit_clip = was
            p.restore()
        return h

    def page_words(self, p, x, y, w, L) -> float:
        """A song's lyrics read through, for a song that is not playing."""
        S = self.S
        arg = self.arg or {}
        y = self.backlink(p, x, y)
        key = arg.get("uri") or (arg.get("name", "") + "|" + arg.get("sub", ""))
        got = self.words.get(key)
        side = S(96)
        self.cover(p, QRectF(x, y, side, side), arg.get("art", ""), S(8), arg.get("name", ""))
        tx = x + side + S(20)
        self.text(p, QRectF(tx, y + S(4), w - side, S(20)), "LYRICS", 13, W_.Bold, self.a(0.62))
        self.text(p, QRectF(tx, y + S(22), w - side - S(20), S(40)), arg.get("name", ""), 30, W_.Black)
        src = (got or {}).get("source", "")
        label = {"spicy": "Spicy Lyrics", "apple": "Apple Music"}.get(src, src)
        self.text(p, QRectF(tx, y + S(62), w - side - S(20), S(22)),
                  " · ".join(b for b in (arg.get("sub", ""), label) if b), 15, W_.Medium, self.a(0.62))
        by = y + side + S(18)
        b = self.button(p, x, by, "Play", "play_item", arg, icon="play", style="primary")
        if self.other_player(arg):
            lbl, ic, act = self.other_player(arg)
            self.button(p, b.right() + S(8), by, lbl, "ctxdo", (act, arg), icon=ic)
        y = by + S(64)
        if got is None:
            return self.empty(p, x, y, w, "Looking for its lyrics…")
        tid = got.get("tid", "")
        two = self.bp in ("L", "M")
        rw = min(S(380), w * 0.38) if two else w
        lw = w - rw - S(32) if two else w
        side = y
        if tid:                                       # every source, to compare with the one picked
            if two:
                side = y + self.song_sources(p, x + lw + S(32), y, rw, tid, (self.src_show.get(key) or (None,))[0])
            else:
                y += self.song_sources(p, x, y, w, tid, (self.src_show.get(key) or (None,))[0]) + S(24)
        lines = got.get("lines") or []
        shown = self.src_show.get(key)
        if shown and tid:
            k = f"src|{tid}|{shown[0]}"
            if k not in self.words:
                self.fetch_source(arg, tid, shown[0], False)
            alt = self.words.get(k)
            if alt is None:
                return max(side, self.empty(p, x, y, lw, f"Asking {shown[1]}…"))
            lines = alt.get("lines") or []
            if not lines:
                return max(side, self.empty(p, x, y, lw, f"{shown[1]} has no lyrics for this song."))
        if not lines:
            return max(side, self.empty(p, x, y, lw, "No lyrics were found for this song." if not got.get("error")
                                        else f"Could not look: {got['error']}"))
        _acc, light = self.accent()
        for ln in lines:
            t = (ln.get("text") or "").strip()
            if not t or ln.get("credits"):
                continue
            bg = bool(ln.get("background"))
            px = 17 if bg else 26
            duet = bool(ln.get("opposite"))         # the second voice on the other side, as the lyrics view has it
            h = self.wrap(p, x + (S(18) if bg != duet else 0), y, lw - S(18), t, px, W_.Bold if bg else W_.Black,
                          self.a(0.55) if bg else self.a(0.88), rows=4, lh=1.25,
                          align=Qt.AlignmentFlag.AlignRight if duet else Qt.AlignmentFlag.AlignLeft)
            y += h + (S(4) if bg else S(14))
        return max(side, y + S(20))

    def backlink(self, p, x, y) -> float:
        S = self.S
        prev = self.stack[-1][0] if self.stack else "home"
        label = TITLES.get(prev, prev.title()) if prev != "home" else "Home"
        if not self.stack and getattr(self, "from_lyrics", False):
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
        if kind == "past_queue":
            self.queue_back(payload)
            return
        if kind == "credit":
            self.go("credit", payload)
            return
        if kind == "rail":
            self.rail_step(*payload)
            return
        if kind == "more":                  # the song page's ⋯: its right-click menu, under the button
            at = getattr(self, "_more_at", None)
            self.ctx = {"x": at.x() if at is not None else pos.x(),
                        "y": at.bottom() + self.S(6) if at is not None else pos.y(),
                        "item": dict(payload, kind=payload.get("kind") or "track"), "sub": False,
                        "here": True}       # opened on the song's own page: no "About this song", no Like
            v.update()
            return
        if kind == "item" and payload.get("kind") == "station":
            self.play_station(payload)
            return
        if kind == "past_forget":
            self.player.forget_past(payload)
            return
        if kind == "item" and payload.get("_qi") is not None and self.player.active:
            self.player.jump(payload["_qi"])
            return
        if kind == "item":
            it = payload
            k = it.get("kind")
            if k == "file":
                self.play_by_name(it.get("name", ""), it.get("sub", ""))
            elif k == "song":
                self.play_by_name(it.get("name", ""), it.get("sub", ""))
            elif k == "genius":
                v.gq_matching = it["genius"]
                v.fetcher.request_gmatch(it["genius"])
                self.say("Finding it on Spotify…")
            elif k == "local" and any(r.get("kind") != "local" for r in it.get("_list") or []):
                self.play_here(it, it.get("_list"))
            elif k == "local":
                ctx = it.get("_list") or [it]
                self.play_local(it, ctx)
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
        elif kind == "lyr_line":
            i, _t = payload
            arg = self.arg or {}
            lines = getattr(self, "_song_shown", [])
            if 0 <= i < len(lines) and lines[i].get("start") is not None:
                at = float(lines[i]["start"])
                if self.is_current(arg):
                    v.seek_song(at + v.track_offset())
                else:
                    self.play_from(arg, at)
        elif kind == "src_pick":
            name, label, on = payload
            arg = self.arg or {}
            skey = arg.get("uri") or (arg.get("name", "") + "|" + arg.get("sub", ""))
            if on or (self.src_show.get(skey) or ("",))[0] == name:
                self.src_show.pop(skey, None)          # back to the lyrics in use
            else:
                self.src_show[skey] = (name, label)
            v.update()
        elif kind in ("src_use", "src_auto"):
            import lyric_sources as LS
            tid, name, label = payload if kind == "src_use" else (payload, "", "")
            LS.pick_for_song(tid, name)
            arg = self.arg or {}
            skey = arg.get("uri") or (arg.get("name", "") + "|" + arg.get("sub", ""))
            self.src_show.pop(skey, None)
            if tid == (v.clock.tid or ""):
                v.reset_track("Switching lyrics…", keep=True)
            else:
                self.words.pop(skey, None)              # the page's copy, asked again with the pick
            v.toast(f"{label} for this song from now on" if name else "this song's lyrics picked as usual again")
            v.update()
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
        elif kind == "play_item":
            it = payload
            if it.get("kind") == "local":
                self.play_local(it, [it])
            elif it.get("uri") == "liked":
                self.play_here(it, shuffle=False)
            elif it.get("kind") in ("artist",) and not it.get("uri"):
                rows = it.get("tracks") or []
                if rows:
                    self.play(rows[0], context=rows)
            else:
                self.play(it)
        elif kind == "shuffle_item":
            if self.play_in() == "mild" or (payload.get("uri") or "").startswith(("deezer:", "genre:")):
                self.play_here(payload, shuffle=True)
            else:
                self.spot.shuffle(True)
                self.play(payload)
        elif kind == "queue_item":
            self.queue(payload)
        elif kind == "pl_rm":
            self.pl_remove(payload)
        elif kind == "act":
            self.page_act(payload)
        elif kind == "ctxdo":
            act, it = payload
            self.ctx = {"item": it, "x": 0, "y": 0}
            self.ctx_do(act)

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
            elif k == "blurb":
                self.blurb_open = self.blurb_open ^ {arg}
                v.update()
            return
        if what == "station_search":
            self.station_search()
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
            pid = (self.arg or {}).get("uri", "").rsplit(":", 1)[-1]
            at = next((i for i, x in enumerate(self.library.playlists()) if x["id"] == pid), 0)
            gone = self.library.delete(pid)
            if gone:
                self.pl_edit = False
                self.go("playlists", push=False)
                self.say(f"Deleted “{gone['name']}”", lambda: self.library.restore(gone, at))
        elif what == "go_local":
            self.go("local")
        elif what == "go_follow":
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
        elif what == "go_local":
            self.go("local")
        elif what == "players":
            self.popover = True
        elif what == "this_song":
            self.go("song", self.np_item_full())

    def np_item_full(self) -> dict:
        it = self.np_item()
        album = (self.v.albums or {}).get(self.v.clock.tid or "") or {}
        if album.get("uri"):
            it["album_uri"] = album["uri"]
        return it

    # ------------------------------------------------------------ casting
    def cast_said(self) -> str:
        c = self.player.cast
        if c is None:
            return "looking…" if getattr(self, "_cast_look", None) is not None else "this computer"
        return c[0].name + ("" if c[0].exact else " · lyrics by the line")

    def cast_pick(self, find=None) -> None:
        """Look for speakers and TVs (off the GUI thread), then ask which one plays."""
        import cast as CA
        if getattr(self, "_cast_look", None) is not None:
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
            self.say("No speaker or TV answered on this network"
                     + ("" if __import__("cast").have_chromecast() else " (Chromecasts need the optional pychromecast)"))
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
        dirs = self.local_dirs()
        if not dirs:
            self.say("No music folders to remove")
            return
        home = str(pathlib.Path.home())
        rows = {"Music folders": [(d, f"{pathlib.Path(d).name or d}: {str(pathlib.Path(d).parent).replace(home, '~', 1)}")
                                  for d in dirs]}
        self.v.pick_settings("Which music folders should Mild Lyrics keep?",
                             "Untick a folder to stop playing songs from it. The files on disk are not touched.",
                             rows, "Keep these", lambda kept: self.drop_dirs(dirs, kept))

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
        self.lib.set_dirs(dirs)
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


def tid_of_uri(uri: str) -> str:
    return (uri or "").split(":")[-1] if (uri or "").startswith("spotify:track:") else ""
