"""Fonts fetched when they are not installed, and their weights."""

from __future__ import annotations

import json
import os
import pathlib
import re
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from array import array

from drawing import gpu_canvas as GC
from .artwork import UA
from .config import INDEX

FONT_DIR = INDEX.parent / "fonts"
FONT_UA = "Mozilla/4.0"         # so old a browser that Google's CSS names whole TrueType files
FONT_REV = GC.FONT_REV
FONT_CSS = "https://fonts.googleapis.com/css"

GH_FONTS = "https://api.github.com/repos/google/fonts/contents"
FONT_LEAST = 4096               # bytes; anything smaller is an error page or a cut download
_FONTS_LOADED = [False]


def _get(url: str, ua: str = UA, timeout: float = 12, **headers) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": ua, **headers})

    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _is_font(blob: bytes) -> bool:
    return len(blob) >= FONT_LEAST and blob[:4] in (b"\x00\x01\x00\x00", b"true", b"OTTO")


def _put(path: pathlib.Path, blob: bytes) -> None:
    """Onto the disk whole or not at all: half a font would be taken for the font."""
    part = path.with_suffix(f".{os.getpid()}.part")

    path.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(blob)
    os.replace(part, path)


def _slug(family: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", family.lower()).strip("-")


def load_cached_fonts() -> None:
    """Register anything previously downloaded, before the first lookup. Once."""
    if _FONTS_LOADED[0]:
        return

    _FONTS_LOADED[0] = True

    try:
        GC.register_fonts(FONT_DIR)
        for stale in FONT_DIR.glob("*.ttf"):
            if f".v{FONT_REV}." not in stale.name:
                stale.unlink(missing_ok=True)
    except Exception:
        pass


def _font_file(family: str, weight: int | None) -> str:
    """The best file's URL for a family out of the fonts repo, "" where it has none.

    A variable file wins outright: it carries the whole weight axis, so Qt can
    be asked for Black later rather than being stuck with whatever single weight
    was downloaded. Static families are chosen by name instead.
    """
    slug = re.sub(r"[^a-z0-9]", "", family.lower())
    want = {900: "black", 800: "extrabold", 700: "bold", 600: "semibold",
            500: "medium", 400: "regular", 300: "light", 200: "extralight",
            100: "thin"}.get(weight or 0, "")

    for lic in ("ofl", "apache", "ufl"):
        try:
            items = json.loads(_get(f"{GH_FONTS}/{lic}/{slug}", Accept="application/vnd.github+json"))
        except Exception:
            continue

        files = [(i.get("name") or "", i.get("download_url") or "")
                 for i in items if isinstance(i, dict)
                 and (i.get("name") or "").lower().endswith(".ttf")]

        if not files:
            continue

        def rank(f):
            n = f[0].lower()
            ital = 1 if "italic" in n else 0

            return (ital,
                    0 if "wght" in n else
                    1 if want and want in n.replace("-", "") else
                    2 if "regular" in n else 3)

        return min(files, key=rank)[1]

    return ""


def _google_css_url(family: str) -> str:
    """The TrueType URL Google's CSS endpoint gives an old browser, "" where none."""
    q = urllib.parse.urlencode({"family": family})
    css = _get(f"{FONT_CSS}?{q}", FONT_UA).decode("utf-8", "replace")
    urls = re.findall(r"url\((https://[^)]+)\)", css)

    return urls[-1] if urls else ""


FONTSOURCE = "https://api.fontsource.org/v1/fonts"
FONTSHARE_CSS = "https://api.fontshare.com/v2/css"


def _fontsource_url(family: str, weight: int | None):
    """A TrueType URL from Fontsource's own (non-Google) fonts, or None.

    Its Google copies are split per script, so those stay with Google's files.
    """
    try:
        d = json.loads(_get(f"{FONTSOURCE}/{_slug(family)}", timeout=10))

        if d.get("type") == "google":
            return None

        var = d.get("variants") or {}
        w = min(var, key=lambda k: abs(int(k) - (weight or 400)))
        faces = var[w].get("normal") or next(iter(var[w].values()))
        sub = faces.get(d.get("defSubset")) or next(iter(faces.values()))

        return (sub.get("url") or {}).get("ttf")
    except Exception:
        return None


def _fontshare_url(family: str, weight: int | None):
    """A TrueType URL from Fontshare (Satoshi, General Sans…): the variable
    file when there is one, else the asked weight."""
    for w in (1, weight or 400):
        try:
            q = urllib.parse.urlencode({"f[]": f"{_slug(family)}@{w}"})
            css = _get(f"{FONTSHARE_CSS}?{q}", timeout=10).decode("utf-8", "replace")
        except Exception:
            continue

        m = re.search(r"url\('?((?:https:)?//[^)']+\.ttf)'?\)", css)

        if m:
            u = m.group(1)

            return u if u.startswith("https:") else "https:" + u

    return None


def fetch_font(name: str, weight: int | None = None) -> pathlib.Path | None:
    """Download a font family once, or None: Google's repo TrueType, Google's
    CSS endpoint, then Fontsource and Fontshare for fonts Google lacks."""
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", name or "").strip()

    if not safe:
        return None

    out = FONT_DIR / f"{safe.replace(' ', '_')}.v{FONT_REV}.ttf"

    if out.exists() and out.stat().st_size > FONT_LEAST:
        return out

    places = ((lambda: _font_file(safe, weight), UA), (lambda: _google_css_url(safe), FONT_UA),
              (lambda: _fontsource_url(safe, weight), UA), (lambda: _fontshare_url(safe, weight), UA))

    for find, ua in places:
        try:
            url = find()
            blob = _get(url, ua, 25) if url else b""
        except Exception:                                # noqa: BLE001
            continue

        if _is_font(blob):
            try:
                _put(out, blob)
            except OSError:
                return None

            return out

    return None


FONT_WEIGHTS = ",".join(str(w) for w in range(100, 1000, 100))

# Every script a family's single weights should keep: unasked, Google sends basic Latin
# alone (Outfit 223 of its 360 characters, Poppins 217 of 471); it skips what a family lacks.
FONT_SUBSETS = ("latin,latin-ext,vietnamese,cyrillic,cyrillic-ext,greek,greek-ext,devanagari,bengali,"
                "tamil,telugu,gujarati,gurmukhi,kannada,malayalam,oriya,sinhala,thai,khmer,lao,hebrew,"
                "arabic,armenian,georgian,ethiopic,math,symbols,japanese,korean,chinese-simplified,"
                "chinese-traditional,chinese-hongkong")
FONT_KEEPS = 0.8          # the single weights' share of the family file's glyphs, at least
WEIGHT_NAMES = {100: "Thin", 200: "ExtraLight", 300: "Light", 400: "Regular", 500: "Medium",
                600: "SemiBold", 700: "Bold", 800: "ExtraBold", 900: "Black"}


def _sfnt_sum(data: bytes) -> int:
    """A table's checksum: its big-endian 32-bit words added up."""
    words = array("I", data + b"\0" * (-len(data) % 4))

    if sys.byteorder == "little":
        words.byteswap()

    return sum(words) & 0xFFFFFFFF


def _glyph_count(blob: bytes) -> int:
    """A TrueType/OpenType file's number of glyphs (its maxp table), 0 if unreadable."""
    try:
        for i in range(struct.unpack(">H", blob[4:6])[0]):
            tag, _sum, off, _len = struct.unpack(">4sLLL", blob[12 + 16 * i:28 + 16 * i])

            if tag == b"maxp":
                return struct.unpack(">H", blob[off + 4:off + 6])[0]
    except struct.error:
        pass

    return 0


def _named(blob: bytes, family: str, weight: int) -> bytes:
    """A static TrueType/OpenType file renamed into one family: its family and style
    names (name IDs 1, 2, 4, 6, 16, 17) set to `family` and the weight's name, the checksums
    made again. Google's single weights each name a family of their own ("Poppins
    SemiBold", even "Outfit Thin" for Outfit's regular), which Windows keeps apart and
    Linux too where the file lacks a typographic family; one family lets Qt pick the
    weight. `blob` unchanged where its name table is not the usual kind."""
    try:
        style = WEIGHT_NAMES.get(weight, str(weight))
        num = struct.unpack(">H", blob[4:6])[0]
        tables = {}

        for i in range(num):
            tag, _sum, off, length = struct.unpack(">4sLLL", blob[12 + 16 * i:28 + 16 * i])
            tables[tag] = blob[off:off + length]

        name = tables[b"name"]
        fmt, count, soff = struct.unpack(">HHH", name[:6])

        if fmt != 0 or b"head" not in tables:
            return blob

        want = {1: family, 2: style, 4: f"{family} {style}", 16: family, 17: style,
                6: re.sub(r"[^A-Za-z0-9-]", "", family) + "-" + style}
        recs, where = [], set()

        for i in range(count):
            pid, eid, lid, nid, ln, off = struct.unpack(">6H", name[6 + 12 * i:18 + 12 * i])

            if nid in want:
                where.add((pid, eid, lid))
            else:
                recs.append((pid, eid, lid, nid, name[soff + off:soff + off + ln]))

        for pid, eid, lid in where:
            for nid, s in want.items():
                recs.append((pid, eid, lid, nid, s.encode("utf-16-be") if pid in (0, 3)
                             else s.encode("latin-1", "replace")))

        recs.sort(key=lambda r: r[:4])

        heads, store = [], b""

        for pid, eid, lid, nid, s in recs:
            heads.append(struct.pack(">6H", pid, eid, lid, nid, len(s), len(store)))
            store += s

        tables[b"name"] = struct.pack(">3H", 0, len(recs), 6 + 12 * len(recs)) + b"".join(heads) + store

        tables.pop(b"DSIG", None)             # a signature of the file as it was

        tags = sorted(tables)
        n = len(tags)
        es = n.bit_length() - 1
        out_dir, body, head_at = b"", b"", 0
        at = 12 + 16 * n

        for tag in tags:
            data = tables[tag]

            if tag == b"head":
                data = data[:8] + b"\0\0\0\0" + data[12:]
                head_at = at + len(body)

            out_dir += struct.pack(">4sLLL", tag, _sfnt_sum(data), at + len(body), len(data))
            body += data + b"\0" * (-len(data) % 4)

        font = bytearray(blob[:4] + struct.pack(">4H", n, 16 << es, es, 16 * n - (16 << es))
                         + out_dir + body)
        font[head_at + 8:head_at + 12] = struct.pack(">L", (0xB1B0AFBA - _sfnt_sum(bytes(font))) & 0xFFFFFFFF)

        return bytes(font)
    except Exception:                                    # noqa: BLE001
        return blob


def weights_missing(path) -> bool:
    """Whether a downloaded family file should have its single weights (GC.singles_wanted)
    and they were never fetched, nor found missing from Google."""
    path = pathlib.Path(path)
    stem = path.name[:-len(f".v{FONT_REV}.ttf")]

    return (path.exists() and GC.singles_wanted(path) and not GC.weight_files(FONT_DIR, stem)
            and not (FONT_DIR / GC.WEIGHTS_DIR / f"{stem}.none").exists())


def fetch_weights(path) -> list[pathlib.Path]:
    """A downloaded family's single weights, one static TrueType file per weight it has,
    from Google's CSS API, into FONT_DIR/weights (gpu_canvas.register_fonts uses them
    in place of the family's one file). Off the GUI thread. Families Google lacks are
    marked so, and not asked again; so are families with one weight, and those whose
    single files would lose more than a fifth of the family file's glyphs (FONT_KEEPS)."""
    path = pathlib.Path(path)
    stem = path.name[:-len(f".v{FONT_REV}.ttf")]

    if not weights_missing(path):
        return GC.weight_files(FONT_DIR, stem)

    family = stem.replace("_", " ")
    sub = FONT_DIR / GC.WEIGHTS_DIR
    q = urllib.parse.urlencode({"family": f"{family}:{FONT_WEIGHTS}", "subset": FONT_SUBSETS},
                               safe=":,")

    try:
        css = _get(f"{FONT_CSS}?{q}", FONT_UA).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):              # not one of Google's
            try:
                sub.mkdir(parents=True, exist_ok=True)
                (sub / f"{stem}.none").touch()
            except OSError:
                pass

        return []
    except Exception:
        return []

    faces = {}

    for block in css.split("@font-face")[1:]:
        w = re.search(r"font-weight:\s*(\d+)", block)
        u = re.search(r"url\((https://[^)]+)\)", block)
        f = re.search(r"font-family:\s*'([^']+)'", block)

        if f:
            family = f.group(1)               # Google's own spelling of it

        if w and u and "italic" not in block:
            faces[int(w.group(1))] = u.group(1)

    got = {}

    for w, url in sorted(faces.items()):
        try:
            blob = _get(url, FONT_UA, 25)
        except Exception:
            return []                         # all or none: half a family would look odd

        if not _is_font(blob):
            return []

        got[w] = _named(blob, family, w)

    try:
        own = _glyph_count(path.read_bytes())
        near = got[min(got, key=lambda w: abs(w - 400))] if got else b""

        sub.mkdir(parents=True, exist_ok=True)
        if len(got) < 2 or _glyph_count(near) < FONT_KEEPS * own:
            (sub / f"{stem}.none").touch()    # its one file is as good, or better
            return []

        for w, blob in got.items():
            _put(sub / f"{stem}-{w}.v{FONT_REV}.ttf", blob)
    except OSError:
        return []

    return GC.weight_files(FONT_DIR, stem)
