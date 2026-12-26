"""LocalLibrary: the folders' songs, read once and watched."""

from __future__ import annotations

import json
import os
import pathlib
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PyQt6.QtCore import pyqtSignal, QObject

from system import chores as CH
from words import file_words as FW
from .tags import (
    _key, _norm, _side_art_of, _side_words_of, AUDIO, read_tags, SCAN_WORKERS, side_art,
    TAGS_VERSION,
)


class LocalLibrary(QObject):
    """What is in the chosen folders. `changed` fires when a scan lands."""

    changed = pyqtSignal()

    def __init__(self, cache: pathlib.Path) -> None:
        super().__init__()

        self.cache = cache / "local.json"
        self.art_dir = cache / "local-art"
        self.dirs: list[str] = []
        self.skip: list[str] = []           # folders left out ("Leave this folder out")
        self.home = _norm(cache)            # the app's own cache: never a music folder's songs
        self.tracks: list[dict] = []
        self.scanning = False
        self.scanned_at = 0.0
        self._known: dict[str, dict] = {}
        self._rows: list[dict] = []         # the files as scanned; tracks are these through `overlay`
        self.overlay = None                 # row -> the row as shown (local_identify.Identifier.overlay)

        try:
            d = json.loads(self.cache.read_text(encoding="utf-8"))
            self._known = {r["path"]: r for r in d.get("rows", []) if isinstance(r, dict)}
        except Exception:                                # noqa: BLE001
            self._known = {}

    def set_dirs(self, dirs: list[str]) -> None:
        self.dirs = [d for d in dirs if d]
        rows, inside = {}, self._insider()

        for p, r in self._known.items():           # the cache may hold one file under two spellings
            if inside(p):
                rows.setdefault(_norm(p), r)

        self._rows = list(rows.values())

        self.relist()

    def relist(self) -> None:
        """tracks again from the scanned rows, through `overlay` (identified songs)."""
        rows = [self.overlay(r) for r in self._rows] if self.overlay is not None else list(self._rows)
        self.tracks = sorted(rows, key=self._order)

    @staticmethod
    def _under(p: str, d: str) -> bool:
        return p == d or p.startswith(d.rstrip(os.sep) + os.sep)

    def _insider(self):
        """The test for a path: in a chosen folder, and not in a hidden or left-out one within it.
        The folders are spelled out once, not for every song."""
        out = [self.home, *self._skips()]
        dirs = [_norm(pathlib.Path(d).expanduser()) for d in self.dirs]

        def inside(path: str) -> bool:
            p = _norm(path)

            if any(self._under(p, d) for d in out):
                return False

            return any(self._under(p, d) and not any(x.startswith(".") for x in p[len(d):].split(os.sep)[:-1])
                       for d in dirs)

        return inside

    def _skips(self) -> list[str]:
        return [_norm(pathlib.Path(s).expanduser()) for s in self.skip if s]

    @staticmethod
    def _order(r: dict):
        return (r.get("artist", "").lower(), r.get("album", "").lower(), r.get("n", 0),
                r.get("title", "").lower())

    def reread(self, path: str, hand: bool = False) -> dict | None:
        """One file's row again after its tags were changed; `hand`: by hand, so what the song
        was identified as no longer stands over them. None: not one of the library's."""
        was = self._known.get(path)

        if was is None or not any(r is was or r.get("path") == path for r in self._rows):
            return None

        p = pathlib.Path(path)
        row = read_tags(p, self.art_dir)
        row["mt"], row["tid"] = p.stat().st_mtime, _key(row["title"], row.pop("_id_artist", row["artist"]))

        if hand:
            row["hand"] = True

        files = os.listdir(p.parent)
        row = _side_words_of(_side_art_of(row, p, side_art(str(p.parent), files)), p, FW.beside(str(p.parent), files))
        self._known = {**self._known, path: row}
        self._rows = [row if r.get("path") == path else r for r in self._rows]

        self.relist()
        self._save_rows()
        self.changed.emit()
        return row

    def _save_rows(self) -> None:
        try:
            self.cache.parent.mkdir(parents=True, exist_ok=True)

            tmp = self.cache.with_suffix(f".{threading.get_ident()}.tmp")     # a scan and a reread may both write

            tmp.write_text('{"rows": ' + CH.json_text(list(self._known.values())) + "}", encoding="utf-8")
            tmp.replace(self.cache)
        except OSError:
            pass

    def scan(self) -> None:
        if self.scanning:
            return

        self.scanning = True

        threading.Thread(target=self._scan_all, args=(list(self.dirs),), daemon=True).start()

    def _scan_all(self, dirs: list[str]) -> None:
        try:
            self._scan(dirs)
        finally:                        # whatever went wrong: a later scan can still start
            self.scanned_at = time.time()
            self.scanning = False

        self.changed.emit()

    def _scan(self, dirs: list[str]) -> None:
        before = self._known
        rows, known, walked, pending = [], dict(before), set(), []
        out = [*self._skips(), self.home]

        for d in dirs:
            root = pathlib.Path(d).expanduser()

            for base, subs, files in os.walk(root):
                real = _norm(os.path.realpath(base))

                if real in walked:                  # overlapping folders, other spellings, junctions
                    subs[:] = []

                    continue

                walked.add(real)

                subs[:] = [s for s in subs if not s.startswith(".") and _norm(os.path.join(base, s)) not in out]
                pics, sides = side_art(base, files), FW.beside(base, files)

                for name in files:
                    p = pathlib.Path(base) / name

                    if p.suffix.lower() not in AUDIO:
                        continue

                    try:
                        mt = p.stat().st_mtime
                    except OSError:
                        continue

                    was = known.get(str(p))

                    if was is None or was.get("mt") != mt or was.get("_tags_v") != TAGS_VERSION:
                        pending.append((p, mt, pics, sides))
                    else:
                        rows.append(_side_words_of(_side_art_of(was, p, pics), p, sides))

        if pending:
            with ThreadPoolExecutor(max_workers=SCAN_WORKERS, thread_name_prefix="local-tags") as pool:
                got = pool.map(lambda job: read_tags(job[0], self.art_dir), pending)

                for (p, mt, pics, sides), was in zip(pending, got):   # read_tags never raises
                    if (known.get(str(p)) or {}).get("hand"):
                        was["hand"] = True

                    was["mt"] = mt
                    was["tid"] = _key(was["title"], was.pop("_id_artist", was["artist"]))
                    known[str(p)] = was

                    rows.append(_side_words_of(_side_art_of(was, p, pics), p, sides))

        if self._known is not before:           # reread meanwhile (tags just changed by hand): those rows stand
            newer = {p: r for p, r in self._known.items() if r is not before.get(p)}
            rows = [newer.get(r["path"], r) for r in rows]

            known.update(newer)

        self._known = known

        from music import file_care

        file_care.once(rows, read=True)                 # exact copies found here, for all_here

        inside = self._insider()
        self._rows = [r for r in rows if inside(r["path"])]     # minus folders removed meanwhile

        self.relist()
        self._save_rows()
