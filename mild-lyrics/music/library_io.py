"""Playlists in from a file (M3U, or a CSV from Exportify or TuneMyMusic), and one backup file of
what Mild Lyrics keeps about you. Notes: docs/notes/mild-lyrics/music/library_io.md."""

from __future__ import annotations

import csv
import io
import json
import pathlib
import re
import time
import urllib.parse
import urllib.request
import zipfile

from system import chores as CH

AUDIO = {".mp3", ".flac", ".ogg", ".opus", ".m4a", ".mp4", ".aac", ".wav", ".wma", ".aiff", ".aif"}
ISRC = re.compile(r"^[A-Z]{2}[A-Z0-9]{3}\d{7}$")

# What a backup holds, by file name in the config folder. Not lastfm.json (a signed-in session),
# not listen-resume.json (a room's secret), not the plugins (theirs to keep, and may hold tokens).
BACKED_UP = ("gui.json", "library.json", "plays.jsonl", "player.json", "interface.json", "editor.json",
             "review.json")
SECRETS = ("genius_token",)         # settings left out of a backup's gui.json
MARK = "mild-lyrics-backup.json"    # says what the zip is, and from when


def _text(path: pathlib.Path) -> str:
    raw = path.read_bytes()

    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            return raw.decode(enc)
        except UnicodeError:
            continue

    return raw.decode("utf-8", "replace")


def _split_name(text: str) -> tuple[str, str]:
    """"Artist - Title" as (title, artist); a bare name is a title."""
    a, sep, t = text.partition(" - ")

    return (t.strip(), a.strip()) if sep and t.strip() else (text.strip(), "")


def read_m3u(path: pathlib.Path) -> list[tuple[str, list[dict]]]:
    """An M3U/M3U8 as one playlist: a file that exists stays a file, anything else is a song by name."""
    rows, info, name = [], None, path.stem

    for line in _text(path).splitlines():
        line = line.strip()

        if not line:
            continue

        if line.startswith("#PLAYLIST:"):
            name = line[10:].strip() or name
        elif line.startswith("#EXTINF:"):
            secs, _sep, label = line[8:].partition(",")

            try:
                ms = max(0, int(float(secs.split()[0]) * 1000))
            except (ValueError, IndexError):
                ms = 0

            info = (ms, label.strip())
        elif not line.startswith("#"):
            ms, label = info or (0, "")
            info = None
            loc = line

            if loc.startswith("file://"):
                loc = urllib.request.url2pathname(urllib.parse.urlparse(loc).path)    # (Windows: /C:/Music)

            if "://" in loc:
                continue                        # a radio stream or a web link: not a song to look for

            f = pathlib.Path(loc.replace("\\", "/")).expanduser()

            if f.suffix.lower() not in AUDIO:
                continue

            if not f.is_absolute():
                f = path.parent / f

            title, artist = _split_name(label or f.stem)

            if f.is_file():
                rows.append({"kind": "local", "path": str(f), "name": title, "sub": artist, "ms": ms})
            elif title:
                rows.append({"kind": "track", "name": title, "sub": artist, "ms": ms})

    return [(name, rows)] if rows else []


def _col(head: list[str], *names: str) -> int | None:
    low = [h.strip().lower() for h in head]

    for n in names:
        if n in low:
            return low.index(n)

    return None


def read_csv(path: pathlib.Path) -> list[tuple[str, list[dict]]]:
    """A CSV with a title and an artist column, as Exportify and TuneMyMusic write them; a
    playlist column splits it into several. No such columns, no playlists."""
    text = _text(path)

    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel

    rows = list(csv.reader(io.StringIO(text), dialect))

    if len(rows) < 2:
        return []

    head = rows[0]
    c_t = _col(head, "track name", "track", "title", "name", "song")
    c_a = _col(head, "artist name(s)", "artist name", "artist", "artists")

    if c_t is None or c_a is None:
        return []

    c_al = _col(head, "album name", "album")
    c_ms = _col(head, "track duration (ms)", "duration (ms)", "duration_ms")
    c_i = _col(head, "isrc")
    c_u = _col(head, "track uri", "spotify uri", "uri", "spotify - id")
    c_p = _col(head, "playlist name", "playlist")
    c_k = _col(head, "type")
    get = lambda r, c: r[c].strip() if c is not None and c < len(r) else ""     # noqa: E731
    out: dict[str, list[dict]] = {}

    for r in rows[1:]:
        title = get(r, c_t)

        if not title or (c_k is not None and get(r, c_k).lower() not in ("", "playlist", "favorite", "track")):
            continue

        row = {"kind": "track", "name": title, "sub": re.sub(r"\s*[;,]\s*", ", ", get(r, c_a))}

        if get(r, c_al):
            row["album"] = get(r, c_al)

        if get(r, c_ms).isdigit():
            row["ms"] = int(get(r, c_ms))

        isrc = get(r, c_i).upper().replace("-", "")

        if ISRC.match(isrc):
            row["isrc"] = isrc

        uri = get(r, c_u)

        if re.fullmatch(r"[A-Za-z0-9]{22}", uri):
            uri = "spotify:track:" + uri

        if uri.startswith("spotify:track:"):
            row["uri"] = uri

        out.setdefault(get(r, c_p) or path.stem, []).append(row)

    return [(n, rs) for n, rs in out.items() if rs]


def read_playlists(path) -> list[tuple[str, list[dict]]]:
    """[(playlist name, rows)] from a playlist file, [] when it holds none we can read."""
    path = pathlib.Path(path)

    try:
        if path.suffix.lower() in (".m3u", ".m3u8"):
            return read_m3u(path)

        return read_csv(path)
    except OSError:
        return []


def backup(config: pathlib.Path, dest: pathlib.Path, version: str = "") -> list[str]:
    """`dest` written as a zip of BACKED_UP from `config`; the names it holds. Built beside it first."""
    CH.finish()                         # changes of the last moments are still being written

    tmp = dest.with_name(dest.name + ".part")

    try:
        held = _pack(config, tmp, version)

        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)

    return held


def _pack(config: pathlib.Path, tmp: pathlib.Path, version: str) -> list[str]:
    held = []

    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name in BACKED_UP:
            f = config / name

            try:
                data = f.read_bytes()
            except OSError:
                continue

            if name == "gui.json":
                try:
                    got = json.loads(data.decode("utf-8"))
                    data = json.dumps({k: v for k, v in got.items() if k not in SECRETS},
                                      ensure_ascii=False).encode("utf-8")
                except (ValueError, UnicodeError, AttributeError):
                    continue                    # not readable as settings: not worth restoring either

            z.writestr(name, data)
            held.append(name)

        z.writestr(MARK, json.dumps({"app": "Mild Lyrics", "version": version, "made": round(time.time()),
                                     "files": held}))

    return held


def peek(src: pathlib.Path) -> dict | None:
    """A backup's own description (made, version, files), or None when `src` is not one."""
    try:
        with zipfile.ZipFile(src) as z:
            got = json.loads(z.read(MARK).decode("utf-8"))
            names = set(z.namelist())
    except (OSError, KeyError, ValueError, zipfile.BadZipFile):
        return None

    if not isinstance(got, dict) or got.get("app") != "Mild Lyrics":
        return None

    got["files"] = [n for n in BACKED_UP if n in names]

    return got


def restore(src: pathlib.Path, config: pathlib.Path, keep_secrets: bool = True) -> tuple[list[str], pathlib.Path]:
    """The backup's files put into `config`; what was there first is kept in a dated folder beside
    them. (names restored, that folder). Each file is whole before it replaces the old one."""
    info = peek(src)

    if info is None:
        raise ValueError("not a Mild Lyrics backup")

    CH.finish()                         # a write under way would land on top of the backup's file

    was = config / time.strftime("before-restore-%Y%m%d-%H%M%S")
    done = []

    with zipfile.ZipFile(src) as z:
        for name in info["files"]:
            data = z.read(name)
            old = config / name

            if name == "gui.json" and keep_secrets:
                try:                            # this computer's tokens stay: the backup never held any
                    now = json.loads(old.read_text(encoding="utf-8"))
                    new = json.loads(data.decode("utf-8"))

                    new.update({k: now[k] for k in SECRETS if k in now})

                    data = json.dumps(new, ensure_ascii=False).encode("utf-8")
                except (OSError, ValueError, UnicodeError, AttributeError):
                    pass

            if old.exists():
                was.mkdir(parents=True, exist_ok=True)
                (was / name).write_bytes(old.read_bytes())

            config.mkdir(parents=True, exist_ok=True)

            tmp = config / (name + ".restoring")

            tmp.write_bytes(data)
            tmp.replace(old)
            done.append(name)

    return done, was
