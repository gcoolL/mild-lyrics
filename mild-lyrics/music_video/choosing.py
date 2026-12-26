"""Which of YouTube's uploads is the song's video."""

from __future__ import annotations

import re
import time

from PyQt6.QtCore import Qt

from .blocked import BLOCKED
from .common import (
    _squash, _titled, _words, FAN, FILM, FILM_MAX, log, NOT_IT, OFFICIAL, SLIDES, STILL_DIM,
    STILL_FADE, STILL_GAIN, STILL_OFF, STILL_PART, STILL_SHARE, TRACK_NO,
)


def pick(rows: list, title: str, artist: str, length: float) -> str:
    """The best of ranked()."""
    got = ranked(rows, title, artist, length)

    return got[0] if got else ""


def ranked(rows: list, title: str, artist: str, length: float, why: list | None = None,
           long_ok: bool = False) -> list[str]:
    """The official video among YouTube's results, best first: this song by this artist, from the artist's own
    channel or a verified one calling it the official video, and a length the song fits in (`long_ok`: a short
    film too, last). `why` gets (id, reason) for each result turned down."""
    no = (lambda r, reason: why.append((r.get("id"), reason))) if why is not None else (lambda r, reason: None)
    name = re.sub(r"\s*[\(\[].*$", "", title or "").strip() or title
    need = _words(name)
    people = _people(artist)
    named = set(_words(artist))
    scored = []

    for r in rows:
        raw, channel, dur = r.get("title") or "", r.get("channel") or "", float(r.get("duration") or 0)
        film = bool(length and long_ok and length + 240 < dur <= FILM_MAX and FILM.search(raw))

        if not r.get("id") or dur < 60 or (length and not (length - 10 <= dur <= length + 240) and not film):
            no(r, f"length {dur:.0f}s")
            continue

        if re.search(r"-\s*Topic$", channel):
            no(r, "topic")
            continue

        if not need or not _titled(raw, need, named):
            no(r, "title")
            continue

        if NOT_IT.search(raw) and not NOT_IT.search(title or ""):
            no(r, "not-it:" + NOT_IT.search(raw).group(0).lower())
            continue

        if TRACK_NO.search(raw) and not TRACK_NO.search(title or ""):
            no(r, "track-number")
            continue

        where = _squash(raw + " " + channel)

        if people and not any(p in where for p in people):
            no(r, "artist")
            continue

        own = _by_artist(r, people)

        if not own and not (any(o.get("verified") for o in _owners(r)) and OFFICIAL.search(raw)):
            no(r, f"channel:{channel[:30]}")
            continue

        if not own and FAN.search(raw) and not FAN.search(title or ""):
            no(r, "fan:" + FAN.search(raw).group(0).lower())
            continue

        scored.append(((not film, own, bool(OFFICIAL.search(raw)), int(r.get("view_count") or 0)), r["id"]))

    return [vid for _s, vid in sorted(scored, key=lambda x: x[0], reverse=True)]


def _people(artist: str) -> list[str]:
    return [_squash(a) for a in re.split(r",|&|\bfeat\.?|\bft\.?|\bwith\b|\bx\b", artist or "") if _squash(a)]


def _owners(r: dict) -> list:
    """Who put a search result up: each co-owner of a collab upload (label and artist), else its channel."""
    return r.get("collab") or [{"channel": r.get("channel") or "", "artist": r.get("artist"),
                                "verified": r.get("verified")}]


def _by_artist(r: dict, people: list) -> bool:
    return any(_own(o, people) for o in _owners(r))


def _other_kind(r: dict, people: list) -> str:
    """The YouTube category of someone else's "music video" where it is not Music (a fan's film set
    to the song: Film & Animation, Gaming), else "". Asked after stream(), which fills KIND. One
    calling itself official is let be: Enemy's, on League of Legends' channel, is under Gaming."""
    kind = streams.KIND.get(r.get("id")) or ""

    if kind in ("", "Music") or _by_artist(r, people) or re.search(r"\bofficial\b", r.get("title") or "", re.I):
        return ""

    return kind


def _own(o: dict, people: list) -> bool:
    """A channel named for the artist with the ♪ badge, its verified VEVO, or a verified one
    named exactly for them (smaller artists have the ✓ without the ♪: femtanyl)."""
    name = _squash(o.get("channel"))
    named = bool(people) and any(name.startswith(p) for p in people)   # FettyWapVEVO too
    badge = o.get("artist")              # None: yt-dlp gave no badges to read, so the ✓ has to do
    ok = o.get("verified") and (badge is None or name.endswith("vevo") or name in people)

    return named and bool(badge or ok)


def still_share(data: bytes, cols: int, rows: int, n: int) -> float:
    """The share of a storyboard sheet's frames that look like its most usual frame."""
    from PyQt6.QtGui import QImage

    img = QImage.fromData(data)

    if img.isNull() or n < 2:
        return 0.0

    small = img.scaled(cols * 8, rows * 8, Qt.AspectRatioMode.IgnoreAspectRatio,
                       Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB888)
    raw, bpl = small.constBits().asstring(small.sizeInBytes()), small.bytesPerLine()
    tiles = []

    for k in range(min(n, rows * cols)):
        r, c = divmod(k, cols)

        tiles.append([raw[(r * 8 + y) * bpl + c * 24 + x] for y in range(8) for x in range(24)])

    usual = [sorted(t[i] for t in tiles)[len(tiles) // 2] for i in range(192)]
    off = [sum(abs(a - b) for a, b in zip(t, usual)) / 192 for t in tiles]

    return sum(o < STILL_OFF for o in off) / len(off)


def moving(info: dict) -> bool | None:
    """Whether a video's picture moves, read off its storyboard (YouTube's frame previews across
    the whole video, one small image); None where there is none to read, which is not a no."""
    import urllib.request

    boards = [f for f in info.get("formats") or [] if str(f.get("format_id", "")).startswith("sb")
              and f.get("fragments") and f.get("rows") and f.get("columns")]

    if not boards:
        return None

    f = next((b for b in boards if b["format_id"] == "sb2"), boards[0])
    n = int(round(float(info.get("duration") or 0) * float(f.get("fps") or 0)))

    try:
        req = urllib.request.Request(f["fragments"][0]["url"], headers={"User-Agent": "Mozilla/5.0"})

        with urllib.request.urlopen(req, timeout=15) as r:
            data = r.read()
    except Exception:                                    # noqa: BLE001
        return None

    return still_share(data, int(f["columns"]), int(f["rows"]), n or int(f["rows"]) * int(f["columns"])) < STILL_SHARE


def still_thumbs(vid: str) -> bool | None:
    """Whether a video is one still picture, or one with a little motion over it (a visualiser), by
    YouTube's three preview frames (1/2/3.jpg, from about a quarter, half and three quarters in):
    plain images, no page lookup, no bot check. None where they cannot be read."""
    import urllib.request
    from PyQt6.QtGui import QImage

    frames = []

    for n in (1, 2, 3):
        try:
            req = urllib.request.Request(f"https://i.ytimg.com/vi/{vid}/mq{n}.jpg", headers={"User-Agent": "Mozilla/5.0"})

            with urllib.request.urlopen(req, timeout=10) as r:
                img = QImage.fromData(r.read())
        except Exception:                                # noqa: BLE001
            return None

        if img.isNull():
            return None

        frames.append(img)

    return still_part(frames) >= STILL_PART


def still_part(frames: list, w: int = 32, h: int = 18) -> float:
    """The share of the picture alike in every frame, letterbox and pillarbox bars trimmed first.
    Measured 2026-10-23: real music videos 0.00-0.37, a still cover 1.0, visualisers 0.46-1.00."""
    import itertools
    from PyQt6.QtGui import QImage

    px = []

    for img in frames:
        img = img.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation).convertToFormat(QImage.Format.Format_RGB888)
        raw, bpl = img.constBits().asstring(img.sizeInBytes()), img.bytesPerLine()

        px.append([[raw[y * bpl + x * 3:y * bpl + x * 3 + 3] for x in range(w)] for y in range(h)])

    px = _even(px)
    same = [[max(abs(a[c] - b[c]) for a, b in itertools.combinations([f[y][x] for f in px], 2) for c in range(3)) < 12
             for x in range(w)] for y in range(h)]

    def bar(pts) -> bool:                    # a plain line that never changes, whatever its colour
        cols = [px[0][y][x] for y, x in pts]

        return all(same[y][x] for y, x in pts) and all(max(p[c] for p in cols) - min(p[c] for p in cols) < 30
                                                       for c in range(3))

    top, bot, lef, rig = 0, h, 0, w

    while bot - top > 1 and bar([(top, x) for x in range(lef, rig)]):
        top += 1

    while bot - top > 1 and bar([(bot - 1, x) for x in range(lef, rig)]):
        bot -= 1

    while rig - lef > 1 and bar([(y, lef) for y in range(top, bot)]):
        lef += 1

    while rig - lef > 1 and bar([(y, rig - 1) for y in range(top, bot)]):
        rig -= 1

    inner = [same[y][x] for y in range(top, bot) for x in range(lef, rig)]

    return sum(inner) / len(inner)


def _even(px: list) -> list:
    """A preview caught mid-fade brought back to the brightest one's brightness, where that makes it
    the same picture (STILL_FADE of its lit cells); a dim scene that moves is left as it is."""
    means = [sum(sum(p) for row in f for p in row) / (3 * len(f) * len(f[0])) for f in px]
    top = max(means)
    ref = px[means.index(top)]
    out = []

    for f, m in zip(px, means):
        if m >= top or m < STILL_DIM or top / m > STILL_GAIN:
            out.append(f)
            continue

        g = [[bytes(min(255, round(c * top / m)) for c in p) for p in row] for row in f]
        lit = [(a, b) for ra, rb in zip(g, ref) for a, b in zip(ra, rb) if max(*a, *b) >= 16]
        alike = sum(max(abs(a[c] - b[c]) for c in range(3)) < 12 for a, b in lit)

        out.append(g if len(lit) >= 20 and alike / len(lit) >= STILL_FADE else f)

    return out


_STILL: dict = {}           # vid -> still_thumbs(vid), once an answer is had


def picture_of(upload: str) -> str:
    """The song's own upload as its video, or "" where that is one still picture (YouTube Music's
    art tracks, which autoplay's radio queues): its music video is then searched for."""
    if upload and _STILL.get(upload) is None:
        _STILL[upload] = still_thumbs(upload)

    return upload if upload and _STILL[upload] is not True else ""


def _read_artist_badge() -> None:
    """Have yt-dlp's search results say whether the channel is an Official Artist Channel
    (`channel_is_artist`): it files that badge and the plain ✓ both as "verified"."""
    try:
        from yt_dlp.extractor.youtube import _tab

        cls = _tab.YoutubeTabBaseInfoExtractor
        orig = cls._extract_video
    except Exception:                                    # noqa: BLE001
        return

    if getattr(orig, "_mild", False):
        return

    def read(self, renderer):
        e = orig(self, renderer)

        if isinstance(e, dict) and isinstance(renderer, dict):
            marks = [b.get("metadataBadgeRenderer") or {} for b in renderer.get("ownerBadges") or [] if isinstance(b, dict)]
            e["channel_is_artist"] = any(m.get("style") == "BADGE_STYLE_TYPE_VERIFIED_ARTIST"
                                         or (m.get("icon") or {}).get("iconType") == "OFFICIAL_ARTIST_BADGE" for m in marks)
            e["collab"] = _collab(renderer)

        return e

    read._mild = True
    cls._extract_video = read


def _collab(renderer: dict) -> list:
    """A collab upload's co-owners ("Fueled By Ramen and twenty one pilots"), each with its own
    badge: the upload has none of its own, so they sit in the byline's Collaborators dialog."""
    out = []

    def walk(x):
        if isinstance(x, dict):
            item = x.get("listItemViewModel")

            if isinstance(item, dict) and isinstance(item.get("title"), dict):
                icons = {((s.get("clientResource") or {}).get("imageName") or "")
                         for a in item["title"].get("attachmentRuns") or [] if isinstance(a, dict)
                         for s in ((((a.get("element") or {}).get("type") or {}).get("imageType") or {})
                                   .get("image") or {}).get("sources") or [] if isinstance(s, dict)}
                artist = bool(icons & {"AUDIO_BADGE", "OFFICIAL_ARTIST_BADGE"})

                out.append({"channel": item["title"].get("content") or "", "artist": artist,
                            "verified": artist or "CHECK_CIRCLE_FILLED" in icons})
                return

            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk((renderer.get("longBylineText") or {}).get("runs") or [])
    return out


OFF = [lambda: False]       # () -> bool: offline, YouTube not asked for a video


def find(title: str, artist: str, length: float) -> str:
    """Ask YouTube for the song's music video; its id, or "". The best three are looked at in
    turn, and one whose picture barely moves (a still cover under the audio) is passed over, as is
    someone else's that YouTube does not file under Music."""
    if OFF[0]():
        raise OSError("offline")

    import stream_source as SS

    if time.time() < BLOCKED[0]:
        raise RuntimeError("YouTube asked to confirm we are not a bot: not asked for a while")

    _read_artist_badge()
    with SS._ytdl({"extract_flat": "in_playlist"}) as y:
        lead = re.split(r",|&|\bfeat\.?|\bft\.?|\bwith\b|\bx\b", artist or "")[0].strip()
        name = re.sub(r"\s*[\(\[].*$", "", title or "").strip() or title     # not "(feat. …)" or a cut's name
        got = y.extract_info(f"ytsearch8:{lead} {name} official music video", download=False) or {}

    rows = [{"id": e.get("id"), "title": e.get("title"), "duration": e.get("duration"),
             "view_count": e.get("view_count"), "verified": bool(e.get("channel_is_verified")),
             "artist": e.get("channel_is_artist"),
             "collab": e.get("collab") or [],
             "channel": e.get("channel") or e.get("uploader") or ""}
            for e in got.get("entries") or []]

    if not rows:
        raise RuntimeError("YouTube's search came back empty")     # not "no video": asked again

    why: list = []

    from sound import audio_analysis as AA

    best = ranked(rows, title, artist, length, why, long_ok=store.can_build() and not AA.usable())
    by_id, people = {r["id"]: r for r in rows}, _people(artist)

    for vid in best[:3]:
        if still_thumbs(vid) is True:      # (2026-10-22: a page lookup each got the IP bot-checked)
            why.append((vid, "still picture"))
            continue

        streams.stream(vid)                        # the lookup playing it makes anyway (kept), so no extra ask
        if (streams.RATE.get(vid) or SLIDES) < SLIDES:
            why.append((vid, f"slideshow:{streams.RATE[vid]:.2f}"))
            continue

        kind = _other_kind(by_id[vid], people)

        if kind:
            why.append((vid, f"category:{kind}"))
            continue

        return vid

    log("no-video", title=title, artist=artist, length=round(length, 1), results=len(rows),
        why=[f"{v}:{r}" for v, r in why][:8])
    return ""


# Imported last: what is in there builds on this file.
from . import store, streams  # noqa: E402
