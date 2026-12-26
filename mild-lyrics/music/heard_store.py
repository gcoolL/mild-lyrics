"""Songs heard from YouTube, kept on disk so playing one again needs no lookup.
Notes: docs/notes/mild-lyrics/stream_source.md 2026-11-03."""

from __future__ import annotations

import hashlib
import json
import pathlib
import re
import threading
import time

from system import chores as CH

HEARD_AFTER = 20.0           # seconds played before a song is kept
SIZES = ["off", "1 GB", "2 GB", "5 GB", "10 GB"]
DEFAULT = "2 GB"
BYTES_S = 16_000             # an upload's audio, about (128 kbps)
_VID = re.compile(r"[\w-]{11}")
_PLUG = re.compile(r"p_[0-9a-f]{12}")   # a plugin's copy of a song (plug_key)
KINDS = ((0, b"ID3", ".mp3"), (4, b"ftyp", ".m4a"), (0, b"\x1aE\xdf\xa3", ".webm"), (0, b"OggS", ".opus"),
         (0, b"fLaC", ".flac"))         # what a file says at some byte of its start, and its ending


def plug_key(source: str, song: str) -> str:
    """The id a plugin's audio for a song is kept under: its source ("plugin:<id>") and the
    song's resolver key, so another plugin's copy is another file."""
    return "p_" + hashlib.sha1(f"{source}|{song}".encode()).hexdigest()[:12]


def ok_id(vid: str) -> bool:
    return bool(_VID.fullmatch(vid or "") or _PLUG.fullmatch(vid or ""))


def _ending(p: pathlib.Path) -> str:
    """A sound file's ending by its first bytes (a plugin's link does not say its kind)."""
    with open(p, "rb") as f:
        head = f.read(12)

    if len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:       # an MPEG frame, no ID3 before it
        return ".mp3"

    return next((end for at, mark, end in KINDS if head.startswith(mark, at)), p.suffix)


def cap_of(choice: str) -> int:
    """Bytes the store may hold for a SIZES choice (0: keep nothing)."""
    m = re.match(r"(\d+)\s*GB", str(choice or ""))

    return int(m.group(1)) * 2 ** 30 if m else 0


class Store:
    """{vid: {"file", "len", "size", "at", "card"}} in `index.json` beside the files; the least
    recently played go first past the cap. `card`: the song's names and cover (offline_songs)."""

    def __init__(self, folder: pathlib.Path) -> None:
        self.folder = folder
        self.index_p = folder / "index.json"
        self._lock = threading.Lock()
        self.busy: set[str] = set()
        self.log = None                 # log(event, **fields): the local player's follow.log
        self.rev = 0                    # grows with each change to which songs are kept, or their cards
        self.kept = None                # kept(vid): a song has just been saved (called on the saving thread)
        self._filed: tuple = (None, {})     # (rev, a key without its length -> the ids kept under it)

        try:
            self.index = json.loads(self.index_p.read_text(encoding="utf-8"))
        except Exception:                                # noqa: BLE001
            self.index = {}

    def path(self, vid: str, lens: tuple = (), touch: bool = True) -> str | None:
        """The kept file of `vid`, or None; with `lens`, only while it is within the slack of one.
        `touch` marks it played (the shedding order)."""
        import stream_source as SS

        with self._lock:
            got = self.index.get(vid)

        if not got:
            return None

        p = self.folder / got["file"]

        if not p.exists():
            self.drop(vid)
            return None

        want = [x for x in lens if x]

        if want and not any(abs(float(got.get("len") or 0) - x) <= SS.DURATION_SLACK for x in want):
            return None                 # the song's length moved off this upload: the resolver decides

        if touch:
            with self._lock:
                got["at"] = time.time()

            CH.soon(self._write)        # asked as a song starts, on the window's thread

        return str(p)

    def filed(self, key: str) -> list[tuple[str, dict]]:
        """(id, its row) of every song kept under a resolver key's names, whatever its length, last played first."""
        with self._lock:
            if self._filed[0] != self.rev:
                by: dict = {}

                for v, e in self.index.items():
                    if k := (e.get("card") or {}).get("key"):
                        by.setdefault(k.rpartition("|")[0], []).append(v)

                self._filed = (self.rev, by)

            got = [(v, self.index[v]) for v in self._filed[1].get(key.rpartition("|")[0], ()) if v in self.index]

        return sorted(got, key=lambda x: -float(x[1].get("at") or 0))

    def set_cards(self, cards: dict[str, dict]) -> None:
        """Names for kept songs, {vid: card}, written once."""
        with self._lock:
            new = [v for v, c in cards.items() if v in self.index and self.index[v].get("card") != c]

            for v in new:
                self.index[v]["card"] = cards[v]

            self.rev += bool(new)

        if new:
            self._write()

    def keep(self, vid: str, url: str, length: float, cap: int, card: dict | None = None) -> None:
        """Saves the link's whole body on a thread, then sheds the oldest past `cap`."""
        if cap <= 0 or not ok_id(vid) or not url.startswith("https://"):
            return

        if float(length or 0) * BYTES_S > cap / 4:       # a day-long mix would push every kept song out
            return

        with self._lock:
            if vid in self.index or vid in self.busy:
                return

            self.busy.add(vid)

        threading.Thread(target=self._keep, args=(vid, url, length, cap, card), daemon=True,
                         name="heard-store").start()

    def _keep(self, vid: str, url: str, length: float, cap: int, card: dict | None = None) -> None:
        import stream_source as SS

        t0 = time.monotonic()

        try:
            p = pathlib.Path(SS.save_stream(url, self.folder, f"{vid}_a" if _PLUG.fullmatch(vid)
                                            else f"yt_{vid}_a"))   # (it strips "-" off the ends)

            if (end := _ending(p)) != p.suffix:
                p = p.replace(p.with_suffix(end))
        except Exception as e:                           # noqa: BLE001
            self._note("heard-keep-failed", vid=vid, err=repr(e)[:160])
            return
        finally:
            with self._lock:
                self.busy.discard(vid)

        size = p.stat().st_size

        with self._lock:
            self.index[vid] = {"file": p.name, "len": round(float(length or 0), 2), "size": size,
                               "at": time.time(), **({"card": card} if card else {})}

            self.rev += 1

        self._note("heard-kept", vid=vid, size=size, took=round(time.monotonic() - t0, 2))
        if self.kept is not None:
            self.kept(vid)

        self.shed(cap, spare=vid)

    def shed(self, cap: int, spare: str = "") -> None:
        """Oldest first until the files fit in `cap` (all of them at 0); `spare`: one just kept, not that."""
        with self._lock:
            order = sorted(self.index, key=lambda v: float(self.index[v].get("at") or 0))
            total = sum(int(e.get("size") or 0) for e in self.index.values())
            gone = []

            for v in order:
                if total <= cap:
                    break

                if v != spare:
                    total -= int(self.index[v].get("size") or 0)
                    gone.append(v)

        for v in gone:
            self.drop(v, write=False)

        if gone or spare:
            self._write()

    def drop(self, vid: str, write: bool = True) -> None:
        with self._lock:
            got = self.index.pop(vid, None)

            self.rev += got is not None

        if got:
            (self.folder / got["file"]).unlink(missing_ok=True)

        if write:
            self._write()

    def vid_of_path(self, path: str) -> str:
        name = pathlib.Path(path).name

        with self._lock:
            return next((v for v, e in self.index.items() if e.get("file") == name), "")

    def _write(self) -> None:
        with self._lock:
            body = CH.json_text(self.index)

        try:
            self.folder.mkdir(parents=True, exist_ok=True)

            tmp = self.index_p.with_suffix(f".{threading.get_ident()}.tmp")

            tmp.write_text(body, encoding="utf-8")
            tmp.replace(self.index_p)
        except OSError:
            pass

    def _note(self, event: str, **kw) -> None:
        try:
            if self.log is not None:
                self.log(event, **kw)
        except Exception:                                # noqa: BLE001
            pass
