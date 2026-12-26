"""The files of a font installed on this machine, so the app can load them itself.

Qt gets installed fonts wrong in two ways (2026-12-15, Qt 6.12.1):
- Windows, with the FreeType engine the app runs on (gpu_canvas.platform_args): it lists an
  installed family only where the registry's name for it is exactly the name Windows gives the
  face, so some families are not there at all (QTBUG-136804; SF Pro Rounded, reported).
- Everywhere, a variable font: each weight is taken for the file's default one (Outfit: Thin),
  and below 64 px Qt thickens it on top of the real bold. Outfit at 700 drew 1.3x too heavy.
Loaded from memory under a name of its own, as the downloaded fonts are, the same files draw
right in both (gpu_canvas.register_local).

`python local_fonts.py "SF Pro Rounded"` says what is found, for a machine where it is not.
(with the app's own Python: .venv\\Scripts\\python on Windows)
"""

from __future__ import annotations

import os
import pathlib
import re
import struct
import subprocess
import sys

WEIGHTS = {"thin": 100, "extralight": 200, "ultralight": 200, "light": 300,
           "regular": 400, "normal": 400, "medium": 500, "semibold": 600,
           "demibold": 600, "bold": 700, "extrabold": 800, "ultrabold": 800,
           "black": 900, "heavy": 900}
FONTS_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
SUFFIXES = (".ttf", ".otf")      # not .ttc: renamed() cannot name one face of a collection
MOST = 64 * 1024 * 1024          # a family bigger than this is left to Qt: it is kept in memory


def split_font(spec: str) -> tuple[str, int | None]:
    """"Outfit:900" or "Outfit Black" -> ("Outfit", 900).

    A weight is worth naming because a family is not one font. Ask Google for
    "Outfit" and what comes back depends entirely on which file it decides to
    send, which is how a page designed around Black ended up drawn in Thin.
    """
    spec = (spec or "").strip()

    if not spec:
        return "", None

    if ":" in spec:
        fam, _, w = spec.rpartition(":")
        w = w.strip().lower()

        if w.isdigit():
            return fam.strip(), max(100, min(900, int(w)))

        if w in WEIGHTS:
            return fam.strip(), WEIGHTS[w]

        return spec, None

    head, _, tail = spec.rpartition(" ")

    if head and tail.lower() in WEIGHTS:
        return head.strip(), WEIGHTS[tail.lower()]

    return spec, None


def font_key(family: str) -> str:
    """A family name for loose matching: "Satoshi Variable" and "CommitMono"
    as typed, "Satoshi" and "Commit Mono"."""
    k = re.sub(r"[^a-z0-9]", "", family.lower())

    return k[:-8] if k.endswith("variable") and len(k) > 8 else k


def face_of(path) -> dict | None:
    """What one font file says it is: `family` (its typographic family, name ID 16, else ID 1),
    `plain` (ID 1), `weight`, `width` (5 is normal), `italic`, and `span`, how many weights its
    wght axis covers (0: a static file). None for anything but a TrueType/OpenType file."""
    try:
        with open(path, "rb") as f:
            head = f.read(12)

            if head[:4] not in (b"\x00\x01\x00\x00", b"true", b"OTTO"):
                return None

            rows = f.read(16 * struct.unpack(">H", head[4:6])[0])
            where = {rows[i:i + 4]: struct.unpack(">2L", rows[i + 8:i + 16])
                     for i in range(0, len(rows), 16)}

            def table(tag: bytes) -> bytes:
                if tag not in where:
                    return b""

                f.seek(where[tag][0])
                return f.read(where[tag][1])

            name, os2, fvar = table(b"name"), table(b"OS/2"), table(b"fvar")

        _fmt, count, store = struct.unpack(">3H", name[:6])
        names: dict = {}

        for i in range(count):
            pid, _eid, lid, nid, ln, off = struct.unpack(">6H", name[6 + 12 * i:18 + 12 * i])

            if nid in (1, 16):
                raw = name[store + off:store + off + ln]
                text = raw.decode("utf-16-be" if pid in (0, 3) else "latin-1", "replace").strip("\0 ")
                # English (Windows 0x409) before any other language's name for it
                rank = 0 if (pid, lid) == (3, 0x409) else 1 if pid in (0, 1) else 2

                if text and (nid not in names or rank < names[nid][0]):
                    names[nid] = (rank, text)

        if not names:
            return None

        weight, width, picks = 400, 5, 0

        if len(os2) >= 64:
            weight, width = struct.unpack(">2H", os2[4:8])
            picks = struct.unpack(">H", os2[62:64])[0]

        span = 0

        if len(fvar) >= 16:
            at, _two, axes, size = struct.unpack(">4H", fvar[4:12])

            for i in range(axes):
                tag, low, _def, high = struct.unpack(">4s3l", fvar[at + size * i:at + size * i + 16])

                if tag == b"wght":
                    span = max(1, (high - low) >> 16)

        plain = (names.get(1) or names[16])[1]

        return {"family": (names.get(16) or names[1])[1], "plain": plain, "weight": weight or 400,
                "width": width or 5, "italic": bool(picks & (1 | 1 << 9)), "span": span}
    except (OSError, struct.error, KeyError):
        return None


def _windows_fonts() -> list[tuple[str, pathlib.Path]]:
    """(the registry's name, file) of every font installed, for this user and for all."""
    import winreg

    fonts = pathlib.Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts"
    got = []

    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, FONTS_KEY) as key:
                for i in range(winreg.QueryInfoKey(key)[1]):
                    name, value, _kind = winreg.EnumValue(key, i)

                    if isinstance(value, str) and value:
                        got.append((name, fonts / value))      # a full path stays as it is
        except OSError:
            continue

    own = pathlib.Path(os.environ.get("LOCALAPPDATA") or "") / "Microsoft" / "Windows" / "Fonts"
    known = {str(p).lower() for _n, p in got}

    try:
        got += [(p.stem, p) for p in sorted(own.iterdir()) if str(p).lower() not in known]
    except OSError:
        pass

    return got


def _linux_fonts() -> list[tuple[str, pathlib.Path]]:
    """(family, file) of the variable fonts installed: the static ones Qt draws right here."""
    try:
        out = subprocess.run(["fc-list", "--format", "%{family}\t%{file}\n", ":variable=true"],
                             capture_output=True, timeout=5).stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return []

    rows = dict.fromkeys(tuple(line.split("\t", 1)) for line in out.splitlines() if "\t" in line)

    return [(name, pathlib.Path(path)) for fams, path in rows for name in fams.split(",")]


_LISTED: list = [None]       # the installed fonts, listed once (refresh() asks again)
_FOUND: dict = {}            # font_key -> what files_of found: a deep look's answer, kept for a plain one


def refresh() -> None:
    """Forget what was listed and found: a font may have been installed since."""
    _LISTED[0] = None

    _FOUND.clear()


def installed() -> list[tuple[str, pathlib.Path]]:
    rows = _LISTED[0]           # held: refresh() can empty it from another thread

    if rows is None:
        try:
            rows = (_windows_fonts() if sys.platform == "win32" else
                    _linux_fonts() if sys.platform.startswith("linux") else [])
        except Exception:                                # noqa: BLE001
            rows = []

        rows = [(n, p) for n, p in rows if p.suffix.lower() in SUFFIXES]
        _LISTED[0] = rows

    return rows


def chosen(faces: list[tuple[pathlib.Path, dict]]) -> list[tuple[pathlib.Path, dict]]:
    """Of one family's faces, those to load: upright, of the width nearest normal; its variable
    file alone where there is one, else one file a weight."""
    faces = [f for f in faces if not f[1]["italic"]] or faces

    if not faces:
        return []

    width = min((f[1]["width"] for f in faces), key=lambda w: abs(w - 5))
    faces = sorted((f for f in faces if f[1]["width"] == width), key=lambda f: (len(f[0].name), str(f[0])))
    variable = [f for f in faces if f[1]["span"]]

    if variable:
        return [max(variable, key=lambda f: f[1]["span"])]

    each: dict = {}

    for f in faces:
        each.setdefault(f[1]["weight"], f)

    return [each[w] for w in sorted(each)]


def files_of(family: str, deep: bool = False) -> tuple[str, list[pathlib.Path]]:
    """(the family's own spelling of its name, its files to load); ("", []) where it is not
    installed or is better left to Qt. Only files listed under the family's name are opened;
    `deep` opens every one where none of those is it (Windows: can take a second cold)."""
    key = font_key(family)

    if not key:
        return "", []

    if key in _FOUND:
        return _FOUND[key]

    rows = installed()
    near = [p for n, p in rows if font_key(n).startswith(key) or font_key(p.stem).startswith(key)]

    for paths in (near, [p for _n, p in rows]) if deep else (near,):
        faces = [(p, f) for p in dict.fromkeys(paths) if (f := face_of(p))]
        mine = ([x for x in faces if font_key(x[1]["family"]) == key]
                or [x for x in faces if font_key(x[1]["plain"]) == key])

        if sys.platform != "win32":
            mine = [x for x in mine if x[1]["span"]]

        got = chosen(mine)

        try:
            if got and sum(p.stat().st_size for p, _f in got) <= MOST:
                _FOUND[key] = got[0][1]["family"], [p for p, _f in got]

                return _FOUND[key]
        except OSError:
            continue

    return "", []


def main(argv: list[str]) -> int:
    """What this machine has for a family, and what the app would make of it."""
    family = split_font(" ".join(argv[1:]))[0]

    if not family:
        print('usage: python local_fonts.py "SF Pro Rounded"')
        return 2

    key = font_key(family)
    rows = installed()

    print(f"{sys.platform}: {len(rows)} installed font files listed"
          + ("" if sys.platform == "win32" else " (variable ones only)"))
    for n, p in rows:
        if key in font_key(n) or key in font_key(p.stem):
            print(f"  listed   {n!r}  {p.name}  {face_of(p)}")

    name, files = files_of(family, deep=True)

    print(f"to load: {name!r} " + (", ".join(p.name for p in files) or "nothing"))
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
    try:
        from drawing import gpu_canvas as GC
        from PyQt6.QtGui import QFontDatabase
        from PyQt6.QtWidgets import QApplication
    except ImportError as e:
        print(f"Qt not asked ({e}): run this with the Python that runs Mild Lyrics, its .venv's")
        return 1

    app = QApplication(argv[:1] + GC.platform_args())

    print("Qt lists:", sorted(f for f in QFontDatabase.families() if key in font_key(f)) or "nothing")

    got = GC.register_local(family, deep=True)

    print("loaded as:", got, QFontDatabase.styles(got) if got else "")
    del app
    return 0 if got else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
