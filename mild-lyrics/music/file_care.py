"""Your own music files looked after: a file's title, artist, album and cover edited, songs that are
there twice listed, and library entries whose file has moved put onto it again. No file is ever
deleted. Notes: docs/notes/mild-lyrics/music/file_care.md."""

from __future__ import annotations

import hashlib
import os
import pathlib
import re
import shutil
import unicodedata

NEAR_MS = 2500          # two copies of a song are this alike in length
FIELDS = {"title": "Title", "artist": "Artist", "album": "Album"}
ID3 = {"title": "TIT2", "artist": "TPE1", "album": "TALB"}
MP4 = {"title": "\xa9nam", "artist": "\xa9ART", "album": "\xa9alb"}


def _open(path):
    """(mutagen's file, which kind of tags it holds: id3, mp4 or vorbis)."""
    import mutagen

    f = mutagen.File(str(path))

    if f is None:
        raise ValueError("this kind of file cannot be read")

    from mutagen.flac import FLAC
    from mutagen.mp4 import MP4 as M4
    from mutagen.ogg import OggFileType

    if isinstance(f, M4):
        return f, "mp4"

    if isinstance(f, (FLAC, OggFileType)):
        return f, "vorbis"

    import mutagen.aiff
    import mutagen.mp3
    import mutagen.wave

    if isinstance(f, (mutagen.mp3.MP3, mutagen.wave.WAVE, mutagen.aiff.AIFF)):
        return f, "id3"

    raise ValueError(f"details cannot be written into {pathlib.Path(path).suffix[1:].upper() or 'this kind of'} files")


def read(path) -> dict:
    """What the file itself says: {title, artist, album}."""
    f, kind = _open(path)
    tags, out = f.tags, {}

    for k in FIELDS:
        v = None if tags is None else tags.get({"id3": ID3, "mp4": MP4}.get(kind, {}).get(k, k))
        out[k] = ", ".join(str(x) for x in (getattr(v, "text", v) or []))

    return out


def _mime(raw: bytes) -> str:
    return "image/png" if raw[:4] == b"\x89PNG" else "image/jpeg"


def _picture(raw: bytes):
    from mutagen.flac import Picture

    pic = Picture()
    pic.type, pic.mime, pic.data = 3, _mime(raw), raw

    return pic


def _fronts(pics: list, cover: bytes) -> list:
    """The pictures a new cover stands in for: the front ones, else the one shown as the cover."""
    pics = list(pics)

    return [p for p in pics if p.type == 3] or ([p for p in pics[:1] if p.type == 0] if cover else pics[:1])


def _put(path, new: dict, cover: bytes | None) -> None:
    f, kind = _open(path)

    if f.tags is None:
        f.add_tags()

    t = f.tags

    if kind == "id3":
        from mutagen import id3

        old = getattr(t, "version", (2, 4, 0))[1] == 3 and bool(t)

        for k, v in new.items():
            t.delall(ID3[k])
            if v:
                t.add(getattr(id3, ID3[k])(3, [v]))

        if cover is not None:
            for p in _fronts(t.getall("APIC"), cover):
                t.delall(p.HashKey)

            if cover:
                t.add(id3.APIC(3, _mime(cover), 3, "", cover))

        if old:                 # its tags stay the version they were, for players that read no newer one
            t.update_to_v23()
            f.save(v2_version=3, v23_sep=None)
            return
    elif kind == "mp4":
        from mutagen.mp4 import MP4Cover

        for k, v in new.items():
            if v:
                t[MP4[k]] = [v]
            else:
                t.pop(MP4[k], None)

        if cover:
            t["covr"] = [MP4Cover(cover, MP4Cover.FORMAT_PNG if "png" in _mime(cover) else MP4Cover.FORMAT_JPEG)]
        elif cover is not None:
            t.pop("covr", None)
    else:
        for k, v in new.items():
            if v:
                t[k] = [v]
            elif k in t:
                del t[k]

        if cover is not None and hasattr(f, "pictures"):        # FLAC
            out = _fronts(f.pictures, cover)
            rest = [p for p in f.pictures if p not in out]

            f.clear_pictures()
            for p in ([_picture(cover)] if cover else []) + rest:
                f.add_picture(p)
        elif cover is not None:
            import base64

            if cover:
                t["metadata_block_picture"] = [base64.b64encode(_picture(cover).write()).decode()]
            elif "metadata_block_picture" in t:
                del t["metadata_block_picture"]

    f.save()


def write(path, new: dict, cover: bytes | None = None) -> None:
    """`new` fields ("" takes one out) and the cover (b"" takes it out, None leaves it) into the file;
    every other tag stays. Written into a copy that takes the file's place once it reads back."""
    path = pathlib.Path(os.path.realpath(path))         # a link stays a link
    new = {k: str(v).strip() for k, v in new.items() if k in FIELDS}
    part = path.with_name(f".{path.stem[:80]}.mild-edit{path.suffix}")

    try:
        long = getattr(_open(path)[0].info, "length", 0)

        shutil.copy2(path, part)
        _put(part, new, cover)

        got = read(part)

        if any(got[k] != v for k, v in new.items()) or abs(getattr(_open(part)[0].info, "length", 0) - long) > 0.5:
            raise ValueError("the file did not read back as written, so it was left as it was")

        os.replace(part, path)
    except PermissionError:
        raise ValueError("the file is in use or may not be changed: stop it if it is playing, then try again") from None
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


def words(s: str) -> str:
    """A name to compare by: case, accents and punctuation gone; "(live)" stays, that is another song."""
    s = "".join(c for c in unicodedata.normalize("NFKD", (s or "").casefold()) if not unicodedata.combining(c))

    return " ".join(re.findall(r"\w+", re.sub(r"['’‘ʼ`]", "", s)))


def _who(r: dict) -> str:
    return words((r.get("artist") or r.get("sub") or "").split(",")[0])


_looks: dict[tuple, bytes] = {}         # (path, size, mtime) -> _look()


def _look(path: str, size: int, mt: float, read: bool = True) -> bytes | None:
    """A file's fingerprint: its start, middle and end. Not `read`: only if it was made before."""
    k = (path, size, mt)

    if k in _looks or not read:
        return _looks.get(k)

    h = hashlib.sha1(str(size).encode())

    with open(path, "rb") as f:
        for at in (0, max(0, size // 2), max(0, size - 65536)):
            f.seek(at)
            h.update(f.read(65536))

    _looks[k] = h.digest()

    return _looks[k]


def same_file(rows: list[dict], read: bool = True) -> bool:
    """Whether they are all copies of one file, whatever they are called (not `read`: known to be)."""
    try:
        st = [os.stat(r["path"]) for r in rows]

        if len({s.st_size for s in st}) != 1:
            return False

        got = {_look(r["path"], s.st_size, s.st_mtime, read) for r, s in zip(rows, st)}

        return len(got) == 1 and None not in got
    except OSError:
        return False


def once(rows: list[dict], read: bool = False) -> list[dict]:
    """`rows` with exact copies of a song shown once: the one whose name ends in what it really is.
    Files are only `read` by the scan, on its thread (0.5 s at 14,000 songs)."""
    by: dict[tuple, list] = {}

    for r in rows:
        by.setdefault((r.get("title"), r.get("artist"), r.get("ms")), []).append(r)

    gone = set()

    for got in by.values():
        if len(got) < 2 or not got[0].get("ms"):
            continue

        got = sorted(got, key=lambda r: (r.get("q") or {}).get("codec", "").lower() != (r.get("fmt") or "").lower())
        kept: list[dict] = []

        for r in got:
            if any(same_file([k, r], read) for k in kept):
                gone.add(id(r))
            else:
                kept.append(r)

    return [r for r in rows if id(r) not in gone]


def twice(rows: list[dict]) -> list[list[dict]]:
    """Groups of files that are one song: the same title and first artist, as long as each other
    (to a tenth of a second where no artist is known: "Track 1" is many songs)."""
    by: dict[tuple, list] = {}

    for r in rows:
        name = words(r.get("title") or "")

        if name and r.get("path"):
            by.setdefault((name, _who(r)), []).append(r)

    out = []

    for got in by.values():
        if len(got) < 2:
            continue

        got.sort(key=lambda r: r.get("ms") or 0)

        run = [got[0]]

        for r in got[1:]:
            if (r.get("ms") or 0) - (run[-1].get("ms") or 0) <= (NEAR_MS if _who(r) else 100):
                run.append(r)
            else:
                out.append(run)

                run = [r]

        out.append(run)

    return sorted((g for g in out if len(g) > 1), key=lambda g: (_who(g[0]), words(g[0].get("title") or "")))


def entries(lib) -> list[tuple[str, dict]]:
    """Every saved entry that is a file: (where it is saved, the entry)."""
    return [("Liked songs", x) for x in lib.liked() if x.get("path")] + \
           [(p.get("name") or "Playlist", x) for p in lib.playlists() for x in p.get("items") or [] if x.get("path")]


def moved(lib, rows: list[dict], dirs=(), exists=os.path.exists) -> list[dict]:
    """Saved entries whose file is not there: {path, name, sub, where: [names], to: row or None,
    away: its music folder cannot be reached}. One per file."""
    out: dict[str, dict] = {}

    for where, x in entries(lib):
        p = x["path"]

        if p in out:
            if where not in out[p]["where"]:
                out[p]["where"].append(where)
        elif not exists(p):
            out[p] = {"path": p, "name": x.get("title") or x.get("name") or os.path.basename(p),
                      "sub": x.get("artist") or x.get("sub") or "", "ms": x.get("ms") or 0, "where": [where]}

    if not out:
        return []

    gone_dirs = [str(pathlib.Path(d).expanduser()) for d in dirs if not exists(str(pathlib.Path(d).expanduser()))]
    files: dict[str, list] = {}
    names: dict[tuple, list] = {}

    for r in rows:
        files.setdefault(os.path.basename(r["path"]).casefold(), []).append(r)
        names.setdefault((words(r.get("title") or ""), _who(r)), []).append(r)

    for g in out.values():
        g["away"] = any(g["path"].startswith(d.rstrip(os.sep) + os.sep) for d in gone_dirs)
        near = lambda r: not g["ms"] or not r.get("ms") or abs(r["ms"] - g["ms"]) <= NEAR_MS  # noqa: E731
        base = re.split(r"[\\/]", g["path"])[-1].casefold()
        hits = [r for r in files.get(base, []) if near(r)] or \
               [r for r in names.get((words(g["name"]), _who({"artist": g["sub"]})), []) if near(r)]
        hits = [r for r in hits if exists(r["path"])]
        # Several: the one in a folder named as before, else the longest path in common from the end.
        tail = re.split(r"[\\/]", g["path"].casefold())[::-1]

        def shared(r) -> int:
            n = 0

            for a, b in zip(tail, re.split(r"[\\/]", r["path"].casefold())[::-1]):
                if a != b:
                    break

                n += 1

            return n

        g["to"] = max(hits, key=shared) if hits else None

    return sorted(out.values(), key=lambda g: (g["to"] is None, words(g["sub"]), words(g["name"])))


def recard(lib, path: str, row: dict) -> int:
    """Saved entries of the file `path` as `row` has it now (its place, names and cover)."""
    n = 0

    for _where, x in entries(lib):
        if x["path"] != path:
            continue

        for k, v in (("path", row["path"]), ("title", row.get("title")), ("name", row.get("title")),
                     ("artist", row.get("artist")), ("sub", row.get("artist")), ("album", row.get("album")),
                     ("art", row.get("art")), ("tid", row.get("tid"))):
            if v is not None:
                x[k] = v

        n += 1

    if n:
        lib.save()

    return n


def edit_dialog(parent, path: str, shown: dict, art: str):
    """A file's details. `shown`: the names on screen, which may be better than the file's own."""
    from PyQt6.QtCore import QBuffer, Qt, QUrl
    from PyQt6.QtGui import QImage, QPixmap
    from PyQt6.QtWidgets import (QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                                 QPushButton, QVBoxLayout)

    own = read(path)

    class Details(QDialog):
        def __init__(self) -> None:
            super().__init__(parent)
            self.setWindowTitle("Edit details")

            self.cover: bytes | None = None
            box = QVBoxLayout(self)

            box.setSpacing(12)

            top = QHBoxLayout()

            top.setSpacing(16)

            side = QVBoxLayout()
            self.pic = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)

            self.pic.setFixedSize(150, 150)
            side.addWidget(self.pic)

            choose, none = QPushButton("Choose a cover…"), QPushButton("No cover")

            for b in (choose, none):
                b.setAutoDefault(False)
                side.addWidget(b)

            choose.clicked.connect(self.pick)
            none.clicked.connect(lambda: self.take(b""))
            side.addStretch(1)
            top.addLayout(side)

            form = QFormLayout()
            self.edits = {}

            for k, label in FIELDS.items():
                e = self.edits[k] = QLineEdit(shown.get(k) or own[k])

                e.textChanged.connect(lambda _t: self.told())
                form.addRow(label, e)

            top.addLayout(form, 1)
            box.addLayout(top)

            self.note = QLabel(wordWrap=True, textFormat=Qt.TextFormat.PlainText)

            self.note.setMinimumHeight(90)
            self.note.setAlignment(Qt.AlignmentFlag.AlignTop)
            box.addWidget(self.note, 1)

            where = QLabel(path, wordWrap=True, textFormat=Qt.TextFormat.PlainText)

            where.setEnabled(False)
            box.addWidget(where)

            end = QHBoxLayout()

            end.addStretch(1)

            no, self.yes = QPushButton("Cancel"), QPushButton("Change the file")

            no.setAutoDefault(False)
            no.clicked.connect(self.reject)
            self.yes.setDefault(True)
            self.yes.clicked.connect(self.accept)
            end.addWidget(no)
            end.addWidget(self.yes)
            box.addLayout(end)
            self.show_pic(QImage(QUrl(art).toLocalFile()) if art.startswith("file:") else QImage())
            self.resize(620, 400)
            self.told()

        def show_pic(self, img) -> None:
            if img.isNull():
                self.pic.setPixmap(QPixmap())
                self.pic.setText("No cover")
            else:
                self.pic.setPixmap(QPixmap.fromImage(img).scaled(
                    self.pic.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

        def pick(self) -> None:
            got, _f = QFileDialog.getOpenFileName(self, "Choose a cover", os.path.dirname(path),
                                                  "Pictures (*.jpg *.jpeg *.png *.webp)")

            if got:
                self.take(pathlib.Path(got).read_bytes())

        def take(self, raw: bytes) -> None:
            """A new cover, as a JPEG or PNG no wider than players expect."""
            img = QImage.fromData(raw) if raw else QImage()

            if raw and img.isNull():
                self.note.setText("That picture could not be read.")
                return

            if raw and (max(img.width(), img.height()) > 1600 or raw[:2] != b"\xff\xd8" and raw[:4] != b"\x89PNG"):
                if max(img.width(), img.height()) > 1600:
                    img = img.scaled(1600, 1600, Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation)

                buf = QBuffer()

                buf.open(QBuffer.OpenModeFlag.WriteOnly)
                img.convertToFormat(QImage.Format.Format_RGB888).save(buf, "JPEG", 92)

                raw = bytes(buf.data())

            self.cover = raw

            self.show_pic(img)
            self.told()

        def new(self) -> dict:
            return {k: e.text().strip() for k, e in self.edits.items() if e.text().strip() != own[k]}

        def told(self) -> None:
            """What saving changes in the file, old and new."""
            new = self.new()
            says = [f"{FIELDS[k]}: {own[k] or '(none)'}  →  {v or '(none)'}" for k, v in new.items()]

            if self.cover is not None:
                says.append("Cover: a new picture" if self.cover else "Cover: taken out")

            self.note.setText("Changes in the file:\n" + "\n".join(says) if says else "Nothing changed yet.")
            self.yes.setEnabled(bool(says))

        def answer(self) -> tuple[dict, bytes | None]:
            return self.new(), self.cover

    return Details()


def tidy_dialog(parent, groups: list, gone: list, reveal, said=None):
    """Songs that are there twice, and entries whose file has moved. Its answer: {old path: row}."""
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QPushButton, QTabWidget,
                                 QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

    data = Qt.ItemDataRole.UserRole

    class Tidy(QDialog):
        def __init__(self) -> None:
            super().__init__(parent)
            self.setWindowTitle("Tidy local music")

            box = QVBoxLayout(self)
            tabs = self.tabs = QTabWidget()

            box.addWidget(tabs, 1)

            page = QWidget()
            lay = QVBoxLayout(page)

            lay.addWidget(QLabel(f"{len(groups):,} song{'s are' if len(groups) != 1 else ' is'} on this computer more "
                                 "than once. Nothing is deleted here: Show opens a file's folder." if groups else
                                 "No song is on this computer more than once.", wordWrap=True))

            self.dup = QTreeWidget()

            self.dup.setHeaderLabels(["Song", "Length", "Sound", "Size", "Folder"])
            for g in groups:
                head = QTreeWidgetItem([" — ".join(x for x in (g[0].get("title"), g[0].get("artist")) if x), "", "", "",
                                        f"{len(g)} files" + (", exactly the same" if same_file(g) else "")])

                for r in g:
                    try:
                        size = f"{os.path.getsize(r['path']) / 1e6:.1f} MB"
                    except OSError:
                        size = ""

                    s = int((r.get("ms") or 0) / 1000)
                    it = QTreeWidgetItem([os.path.basename(r["path"]), f"{s // 60}:{s % 60:02d}",
                                          said(r) if said else r.get("fmt", ""), size, os.path.dirname(r["path"])])

                    it.setData(0, data, r["path"])
                    it.setToolTip(4, r["path"])
                    head.addChild(it)

                self.dup.addTopLevelItem(head)

            if len(groups) <= 200:
                self.dup.expandAll()

            for i, w in enumerate((330, 60, 130, 80)):
                self.dup.setColumnWidth(i, w)

            lay.addWidget(self.dup, 1)

            show = QPushButton("Show")

            show.setAutoDefault(False)
            show.clicked.connect(lambda: self.reveal(self.dup))
            self.dup.itemDoubleClicked.connect(lambda *_a: self.reveal(self.dup))
            lay.addWidget(show, 0, Qt.AlignmentFlag.AlignLeft)
            tabs.addTab(page, f"More than once ({len(groups)})")

            page = QWidget()
            lay = QVBoxLayout(page)

            lay.addWidget(QLabel("Songs in your playlists and Liked songs whose file is not where it was. Ticked "
                                 "ones are put onto the file found." if gone else
                                 "Every song in your playlists and Liked songs has its file.", wordWrap=True))

            self.lost = QTreeWidget()

            self.lost.setRootIsDecorated(False)
            self.lost.setHeaderLabels(["Song", "In", "Was", "Now"])
            for g in gone:
                it = QTreeWidgetItem([f"{g['name']} — {g['sub']}", ", ".join(g["where"]), g["path"],
                                      g["to"]["path"] if g["to"] else
                                      "its folder cannot be reached now" if g["away"] else "not found"])

                it.setData(0, data, g["path"])
                it.setData(1, data, g["to"])
                it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                it.setCheckState(0, Qt.CheckState.Checked if g["to"] and not g["away"] else Qt.CheckState.Unchecked)
                it.setToolTip(2, g["path"])
                self.lost.addTopLevelItem(it)

            for i, w in enumerate((260, 130, 260)):
                self.lost.setColumnWidth(i, w)

            lay.addWidget(self.lost, 1)

            pick = QPushButton("Choose its file…")

            pick.setAutoDefault(False)
            pick.clicked.connect(self.pick)
            lay.addWidget(pick, 0, Qt.AlignmentFlag.AlignLeft)
            tabs.addTab(page, f"File moved ({len(gone)})")
            if gone and not groups:
                tabs.setCurrentIndex(1)

            end = QHBoxLayout()

            end.addStretch(1)

            no, self.yes = QPushButton("Close"), QPushButton()

            no.setAutoDefault(False)
            no.clicked.connect(self.reject)
            self.yes.clicked.connect(self.accept)
            end.addWidget(no)
            end.addWidget(self.yes)
            box.addLayout(end)
            self.lost.itemChanged.connect(lambda *_a: self.told())
            self.resize(900, 560)
            self.told()

        def reveal(self, tree) -> None:
            it = tree.currentItem()

            if it is not None and it.data(0, data):
                reveal(it.data(0, data))

        def pick(self) -> None:
            it = self.lost.currentItem()

            if it is None:
                return

            got, _f = QFileDialog.getOpenFileName(self, f"The file of {it.text(0)}", "",
                                                  "Music (*.mp3 *.flac *.ogg *.opus *.m4a *.wav *.aac *.wma *.aif *.aiff)")

            if got:
                self.put(it, got)

        def put(self, it, path: str) -> None:
            it.setData(1, data, {"path": path})
            it.setText(3, path)
            it.setCheckState(0, Qt.CheckState.Checked)

        def answer(self) -> dict:
            out = {}

            for i in range(self.lost.topLevelItemCount()):
                it = self.lost.topLevelItem(i)

                if it.checkState(0) == Qt.CheckState.Checked and it.data(1, data):
                    out[it.data(0, data)] = it.data(1, data)

            return out

        def told(self) -> None:
            n = len(self.answer())

            self.yes.setVisible(bool(gone))
            self.yes.setEnabled(bool(n))
            self.yes.setText(f"Put {n:,} back" if n else "Put back")

    return Tidy()


class FileCare:
    """Mixed into Home: the two windows and what their answers do."""

    def edit_details(self, item: dict) -> None:
        path = item.get("path") or ""

        try:
            dlg = edit_dialog(self.v, path, {k: item.get(k) or "" for k in FIELDS}, item.get("art") or "")
        except Exception as e:                          # noqa: BLE001
            self.v.toast(f"cannot edit it: {e}" if os.path.exists(path) else "the file is not there any more")
            return

        if dlg.exec() == dlg.DialogCode.Accepted:
            self.save_details(path, *dlg.answer())

    def save_details(self, path: str, new: dict, cover: bytes | None = None) -> bool:
        try:
            write(path, new, cover)
        except Exception as e:                          # noqa: BLE001
            self.v.toast(f"not changed: {e}")
            return False

        row = self.lib.reread(path, hand=True)

        if row is not None:
            recard(self.library, path, row)

        self.v.toast("the file's details are changed")
        self.v.update()
        return True

    def tidy(self) -> None:
        from sound import sound_quality as SQ

        rows = self.lib.tracks
        dlg = tidy_dialog(self.v, twice(rows), moved(self.library, rows, self.local_dirs()), self.reveal,
                          lambda r: SQ.said(r.get("q")) or r.get("fmt", ""))

        if dlg.exec() == dlg.DialogCode.Accepted:
            self.relink(dlg.answer())

    def relink(self, to: dict) -> int:
        """Saved entries put onto the files they are now."""
        import local_player as LP

        n = 0

        for old, row in to.items():
            if "title" not in row:              # chosen by hand, maybe outside the music folders
                row = LP.read_tags(pathlib.Path(row["path"]), self.lib.art_dir)
                row["tid"] = LP._key(row["title"], row.get("_id_artist") or row["artist"])

            n += recard(self.library, old, row)

        self.v.toast(f"{n} {'entry' if n == 1 else 'entries'} put back onto {'its file' if n == 1 else 'their files'}")
        self.v.update()
        return n

    def reveal(self, path: str) -> None:
        """The file's folder in the file manager."""
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        import noconsole

        QDesktopServices.openUrl(QUrl.fromLocalFile(noconsole.real_path(os.path.dirname(path))))
