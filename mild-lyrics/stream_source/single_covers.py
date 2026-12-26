"""The single's own cover rather than its album's."""

from __future__ import annotations

import concurrent.futures as CF
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import lyric_sources as LS
from .musicbrainz import _mb, MB_UA
from .web import norm

CAA = "https://coverartarchive.org"
SINGLE_V = 10        # single_art's rules: bump to ask every song again
NOT_OUT = {"bootleg", "cancelled"}   # MusicBrainz statuses no cover is taken from (withdrawn ones did come out: We Are's)


def _may_pass(e: Exception) -> bool:
    """A failed request that may well work next time: busy (429, 5xx), timed out, offline."""
    return not isinstance(e, urllib.error.HTTPError) or e.code == 429 or e.code >= 500


def _release_rank(rel: dict) -> tuple:
    """Which of a single's MusicBrainz releases to take the cover from, best first: one sold in stores before
    an upload, a CD or download before a record or tape, an official one before a promo, then the earliest
    (a bare year counts as that year's end)."""
    labels = [((li.get("label") or {}).get("name") or "") for li in rel.get("label-info") or []]
    sold = bool(rel.get("barcode")) or any(n and n != "[no label]" for n in labels)
    fmts = [m.get("format") or "" for m in rel.get("media") or []]
    record = bool(fmts) and all(re.search(r"vinyl|cassette|shellac|flexi", f, re.I) for f in fmts)
    day = str(rel.get("date") or "9999")

    day += "-99-99"[len(day) - 4:] if len(day) in (4, 7) else ""     # "1991" after "1991-09-10"
    return not sold, record, (rel.get("status") or "").lower() != "official", day


def _same_name(release: str, title: str) -> bool:
    """A single named as the song and nothing more: "Goosebumps (Remix)" and "Counting Stars (2023
    Version)" are other cuts. Guest credits and " - Single" do not count."""

    def bare(s: str) -> str:
        s = re.sub(r"\s-\s(single|ep)$", "", s or "", flags=re.I)
        s = re.sub(r"\s*[\(\[](feat\.?|ft\.?|featuring|with)\s[^\)\]]*[\)\]]", "", s, flags=re.I)

        return re.sub(r"[^\w]+", " ", unicodedata.normalize("NFKC", s).lower()).strip()

    return bool(bare(title)) and bare(release) == bare(title)


def _title_guests(name: str) -> list:
    """The guests a release names in its title: Apple's "Take Me to the Beach (feat. Ado) - Single"."""
    out = []

    for g in re.findall(r"[\(\[](?:feat\.?|ft\.?|featuring|with)\s([^\)\]]*)[\)\]]", name or "", flags=re.I):
        out += re.split(r"\s*(?:,|&|\band\b|\bx\b)\s*", g)

    return out


def _no_one_else(credited: list, artist: str) -> bool:
    """Every artist a release credits is one the song credits: the goosebumps single with Kendrick
    Lamar, or "Travis Scott & HVME", is another cut."""
    ours = norm(artist)

    return all(norm(n) in ours for n in credited if norm(n))


LOOK_NEAR = 12       # bits two scans' looks may differ by and be one picture (a banner, a sticker, a scan's edge)


def _caa_get(url: str, head: int = 0) -> tuple[bytes, int]:
    """A Cover Art Archive file, or its first `head` bytes, and its whole size. Asked twice: the
    archive's servers drop a connection now and then."""
    for attempt in (0, 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
                return (r.read(head) if head else r.read()), int(r.headers.get("Content-Length") or 0)
        except Exception as e:                           # noqa: BLE001
            if attempt or not _may_pass(e):
                raise

            time.sleep(1)

    return b"", 0


def _caa_scan(rel: dict) -> dict | None:
    """A release's front on the Cover Art Archive, looked at: its look (_look of the 250 px copy),
    its shape, the shorter side of the copy shown and that copy's link. None for no front."""
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
    from PyQt6.QtGui import QImage, QImageReader

    imgs = json.loads(_caa_get(f"{CAA}/release/{rel['id']}")[0]).get("images") or []
    # a photo of the disc filed as the front ("Medium" too: Gold Cobra's, The Kids Aren't
    # Alright's, Reborn's) is not the cover
    front = next((i for i in imgs if i.get("front") and "Medium" not in (i.get("types") or [])), None)

    if not front:
        return None

    th = front.get("thumbnails") or {}
    https = lambda u: re.sub(r"^http:", "https:", u or "")     # noqa: E731
    small = QImage.fromData(_caa_get(https(th.get("250") or th.get("small")))[0])

    if small.isNull():
        return None

    # the copy shown: the 1200 px one, or for a scan from before the archive made those (Smells
    # Like Teen Spirit's 1628 px maxi-single) the scan itself when it is not huge, else its 500 px
    url = https(th.get("1200"))
    head, whole = _caa_get(url or https(front.get("image")), 1 << 16)
    buf = QBuffer()

    buf.setData(QByteArray(head))
    buf.open(QIODevice.OpenModeFlag.ReadOnly)

    size = QImageReader(buf).size()
    w, h = small.width(), small.height()
    side = min(size.width(), size.height()) if size.isValid() else min(w, h) if max(w, h) < 250 else 500

    if not url:
        if 0 < whole <= 3 << 20:
            url = https(front.get("image"))
        else:
            url, side = https(th.get("large") or th.get("500") or front.get("image")), min(side, 500)

    return {"rel": rel, "url": url, "look": _look(small), "shape": max(w, h) / max(1, min(w, h)), "side": side,
            "sheet": bool({"Back", "Spine"} & set(front.get("types") or []))}   # the whole sleeve, folded open


ADB = "https://www.theaudiodb.com/api/v1/json/123"   # TheAudioDB's free key, 30 asks a minute


def _adb_cover(group: str) -> dict | None:
    """TheAudioDB's cover for a MusicBrainz release group, looked at as _caa_scan looks, or None. At times
    another edition's or a photo of the case, so _best_scan takes it only as a copy of the picture the
    releases settled on."""
    from PyQt6.QtGui import QImage

    try:
        with urllib.request.urlopen(urllib.request.Request(
                f"{ADB}/album-mb.php?i={group}", headers={"User-Agent": MB_UA}), timeout=10) as r:
            rows = json.loads(r.read()).get("album") or []

        url = next((a.get("strAlbumThumbHQ") or a.get("strAlbumThumb") for a in rows
                    if a.get("strAlbumThumbHQ") or a.get("strAlbumThumb")), "")

        if not url:
            return None

        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
            img = QImage.fromData(r.read())
    except Exception:                                    # noqa: BLE001
        return None

    if img.isNull():
        return None

    w, h = img.width(), img.height()

    return {"url": url, "look": _look(img), "shape": max(w, h) / max(1, min(w, h)), "side": min(w, h)}


def _genius_cover(title: str, artist: str) -> dict | None:
    """Genius' song art, looked at as _caa_scan looks, or None; asked only with the user's Genius access
    token. At times the album's, so like _adb_cover's it only counts as a copy of the picture settled on."""
    from words import genius_roman as GR
    from PyQt6.QtGui import QImage

    token, lead = LS.genius_token(), artist.split(",")[0]

    if not token:
        return None

    try:
        js = json.loads(GR._get(f"{GR.API}/search?" + urllib.parse.urlencode({"q": f"{lead} {title}"}),
                                {"Authorization": f"Bearer {token}"}, 10))
        hits = [h.get("result") or {} for h in (js.get("response") or {}).get("hits") or []]
        song = next((r for r in hits if _same_name(r.get("title") or "", title)
                     and norm((r.get("primary_artist") or {}).get("name") or "") == norm(lead)), {})
        url = song.get("song_art_image_url") or ""

        if not url or "default_cover" in url:
            return None

        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
            img = QImage.fromData(r.read())
    except Exception:                                    # noqa: BLE001
        return None

    if img.isNull():
        return None

    w, h = img.width(), img.height()

    return {"url": url, "look": _look(img), "shape": max(w, h) / max(1, min(w, h)), "side": min(w, h)}


def _best_scan(scans: list, clean: list | None = None) -> dict:
    """The cover a single's releases show, in its best scan: the picture most official CDs and downloads
    share, then a scan not tiny, square, and sharpest. The largest `clean` copy of that picture
    (_adb_cover's, _genius_cover's), square and 500 px or more, goes over every scan."""
    sold = [s for s in scans if not _release_rank(s["rel"])[0]] or scans
    scans = [s for s in sold if not s["sheet"]] or sold           # the whole sleeve: the cover is a part of it

    def near(s: dict) -> list:
        return [o for o in scans if bin(s["look"] ^ o["look"]).count("1") <= LOOK_NEAR]

    def picture(s: dict) -> tuple:
        ranks = [_release_rank(o["rel"]) for o in near(s)]

        return -sum(not r[1] and not r[2] for r in ranks), -len(ranks), min(ranks)

    def scan(s: dict) -> tuple:
        sharp = 3 if s["side"] >= 1000 else 2 if s["side"] >= 700 else 1 if s["side"] >= 500 else 0

        return s["side"] < 400, s["shape"] > 1.05, -sharp, _release_rank(s["rel"])

    pic = near(min(scans, key=picture))
    best = min(pic, key=scan)
    copies = [c for c in clean or [] if c["shape"] <= 1.05 and c["side"] >= 500
              and any(bin(c["look"] ^ o["look"]).count("1") <= LOOK_NEAR for o in pic)]

    if copies:
        return dict(best, url=max(copies, key=lambda c: c["side"])["url"])

    return best


def single_art(title: str, artist: str) -> str | None:
    """The cover of the single this song first came out on: Apple's earliest single of that name, or
    MusicBrainz's where no store still has it. "" for a song with no single; None when one of them did
    not answer, so that it is asked again next time."""
    want, who = norm(title), norm(artist.split(",")[0])

    if not want or not who:
        return ""

    try:
        got = LS._amp(LS._apple_token(), "search?" + LS._qs(term=f"{artist} {title}", types="albums", limit=25), "")
    except Exception:                                    # noqa: BLE001
        got = None

    if got is None:
        return None

    rows = [r.get("attributes") or {} for r in ((got.get("results") or {}).get("albums") or {}).get("data") or []]
    ours = [a for a in rows if a.get("isSingle") and who in norm(a.get("artistName") or "")
            and _no_one_else(re.split(r"\s*(?:,|&|\bx\b)\s*", a.get("artistName") or "")
                             + _title_guests(a.get("name") or ""), artist)
            and _same_name(a.get("name") or "", title)]

    if ours:
        first = min(ours, key=lambda a: str(a.get("releaseDate") or "9999"))

        return LS.apple_art(first.get("artwork") or {})

    # the other cuts' covers, which a MusicBrainz single may carry by mistake (Believer's plain 2017
    # single holds a remix single's cover on CAA)
    cuts = [LS.apple_art(a.get("artwork") or {}, 64) for a in rows
            if a.get("isSingle") and who in norm(a.get("artistName") or "")
            and want in norm(a.get("name") or "")]    # all refused: other names, or other guests (Levitating feat. DaBaby)
    cut_looks: list | None = None

    try:
        q = f'releasegroup:"{title}" AND artist:"{artist.split(",")[0]}" AND primarytype:single'
        groups = _mb("release-group?fmt=json&limit=10&query=" + urllib.parse.quote(q)).get("release-groups") or []
    except Exception as e:                               # noqa: BLE001
        return None if _may_pass(e) else ""

    upload = ""          # the best so far is an upload's: a later group may hold the release sold in stores
    missed = False       # a request went unanswered: "" would be kept as "no single" for good

    for g in sorted(groups, key=lambda g: str(g.get("first-release-date") or "9999")):
        names = [norm(c.get("name") or "") for c in g.get("artist-credit") or [] if isinstance(c, dict)]

        if not _same_name(g.get("title") or "", title) or not names or names[0] != who \
                or not _no_one_else([c.get("name") or "" for c in g.get("artist-credit") or [] if isinstance(c, dict)],
                                    artist) or g.get("secondary-types"):
            continue

        # each release on its own: the group's cover can be a music video's frame, released in it
        # as "OneRepublic - Counting Stars (Official Music Video)". Labels and formats rank them.
        try:
            rels = _mb(f"release?release-group={g['id']}&inc=labels+media&fmt=json&limit=100").get("releases") or []
        except Exception as e:                           # noqa: BLE001
            missed = missed or _may_pass(e)

            continue

        rels = [rel for rel in sorted(rels, key=_release_rank)
                if _same_name(rel.get("title") or "", title)
                and (rel.get("status") or "").lower() not in NOT_OUT
                and (rel.get("cover-art-archive") or {}).get("front", True)][:16]
        scans = []

        with CF.ThreadPoolExecutor(6) as pool:
            clean_fs = [pool.submit(_adb_cover, g["id"]), pool.submit(_genius_cover, title, artist)] if rels else []

            for f in [pool.submit(_caa_scan, rel) for rel in rels]:
                try:
                    s = f.result()
                except Exception as e:                   # noqa: BLE001
                    missed = missed or _may_pass(e)      # 404: no cover kept for it

                    continue

                if s:
                    scans.append(s)

            clean = [c for c in (f.result() for f in clean_fs) if c]

        if cuts and scans:
            if cut_looks is None:
                cut_looks = [h for h in map(_art_look, cuts) if h is not None]

            def cut(s: dict) -> bool:                    # another cut's cover filed under this one
                return any(bin(s["look"] ^ h).count("1") <= 10 for h in cut_looks)

            scans = [s for s in scans if not cut(s)]
            clean = [c for c in clean if not cut(c)]

        if not scans:
            continue

        best = _best_scan(scans, clean)

        if not _release_rank(best["rel"])[0]:
            return best["url"]

        upload = upload or best["url"]                   # none of the group's others was sold either

    return upload or (None if missed else "")


def _look(img) -> int:
    """A 64-bit difference hash of a QImage: two scans of one picture differ in a few bits.
    Colour space dropped first: Qt's colour transform segfaulted on a worker (2026-12-20)."""
    from PyQt6.QtGui import QImage, QColorSpace
    from PyQt6.QtCore import Qt

    img = QImage(img)

    img.setColorSpace(QColorSpace())

    img = img.convertToFormat(QImage.Format.Format_RGB32).scaled(
        9, 8, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    lum = [[(lambda c: 299 * c.red() + 587 * c.green() + 114 * c.blue())(img.pixelColor(x, y))
            for x in range(9)] for y in range(8)]
    bits = 0

    for y in range(8):
        for x in range(8):
            bits = bits << 1 | (lum[y][x] > lum[y][x + 1])

    return bits


def _art_look(url: str) -> int | None:
    """_look of the picture at `url`, None when it cannot be had."""
    from PyQt6.QtGui import QImage

    if not url:
        return None

    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": MB_UA}), timeout=10) as r:
            data = r.read()
    except Exception:                                    # noqa: BLE001
        return None

    img = QImage.fromData(data)

    return None if img.isNull() else _look(img)


def _compilation(release: dict) -> bool:
    return "Compilation" in ((release.get("release-group") or {}).get("secondary-types") or [])
