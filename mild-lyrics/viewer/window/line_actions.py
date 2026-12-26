"""A line clicked, copied or saved; credits opened."""

from __future__ import annotations

import threading

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QPixmap
from PyQt6.QtWidgets import QApplication

import lyric_doc as SL
import lyric_sources as LS
from system import chores as CH
from words import saves
from ..art_cache import lyric_file_name
from ..config import save_dir
from ..maker_faces import AGAIN as FACE_AGAIN, maker_face
from ..song_names import BREAK_GAP
from ..tuning import LINE_EARLY, mono


class LineActions:
    """A line clicked, copied or saved; credits opened."""

    def toast(self, text: str, secs: float = 1.7) -> None:
        self.toast_text, self.toast_until = text, mono() + secs

    def set_cursor(self, shape) -> None:
        if shape != self._cursor:
            self._cursor = shape

            self.setCursor(shape)

    def line_at(self, px: float, py: float) -> int:
        y = py + self.scroll - self.anchor()

        for i, top, h, lo, hi in self.line_rects:
            base = top - self.anchor()

            if base <= y <= base + h and lo <= px <= hi and i < len(self.lines):
                if self.lines[i]["start"] is not None:
                    return i

        return -1

    def hot_at(self, pos):
        """The clickable chrome under the cursor, last drawn first.

        Reversed because these are appended in paint order, so the thing drawn
        last is the thing on top, and that is the one a click landed on.
        """
        for rect, kind, payload in reversed(self.hot):
            if rect.contains(pos):
                return kind, payload

        return None, None

    def credit_face(self, url: str):
        """A sync maker's picture, round, or None while it is on its way or where it is not to be had."""
        if url not in self.faces:
            self.ask_face(url)

        return self.faces[url]

    def ask_face(self, url: str, after: float = 0.0) -> None:
        """Fetch a maker's picture on a thread of its own, started by the chores' so the GUI does not
        wait for it to run."""
        self.faces[url] = None

        CH.soon(threading.Thread(target=self._load_face, args=(url,), daemon=True).start, after)

    def _load_face(self, url: str) -> None:
        self.face_ready.emit(url, *maker_face(url))

    def on_face(self, url: str, img, again: bool) -> None:
        """A maker's picture came, or did not: its name then loses the room kept for it."""
        if img is not None:
            self.faces[url] = QPixmap.fromImage(img)
            self.faces_lost = self.faces_lost - {url}

            self.face_misses.pop(url, None)
        else:
            self.faces_lost = self.faces_lost | {url}

            if again:
                n = self.face_misses[url] = self.face_misses.get(url, 0) + 1

                QTimer.singleShot(int(FACE_AGAIN * 1000 * 2 ** min(n - 1, 5)), lambda: self.face_again(url))

        self.credits_anew()
        self.update()

    def face_again(self, url: str) -> None:
        """Another try at a picture the network failed on, or at the next song credited to them."""
        if any(url == face for _name, face in self.credit_faces):
            self.ask_face(url)
        else:
            self.faces.pop(url, None)

    def credits_anew(self) -> None:
        """The credit block made again if a picture that came or was lost changes it."""
        had = next((ln["credits"] for ln in self.lines if ln.get("credits")), None)

        if had is not None and had != self.credit_rows()[0]:
            self.rebuild_lines(keep_activation=True)

    def credit_at(self, pos) -> str:
        """The page a credit under the cursor points at, or "".

        Only where the credit is actually on screen: the block scrolls with
        the song, so these rects are whatever the last frame drew and nothing
        at all on a frame that did not reach them.
        """
        for rect, url in self.credit_hot:
            if rect.contains(pos):
                return url

        return ""

    def open_url(self, url: str) -> None:
        """A page in the browser, and nothing but a web page: a credit's link comes with the
        lyrics, whoever wrote those, and must not open a file or a program here."""
        if url and QUrl(url).scheme() in ("https", "http"):
            QDesktopServices.openUrl(QUrl(url))

    @staticmethod
    def web_url(uri: str) -> str:
        """spotify:track:ID -> the open.spotify.com page for it."""
        parts = (uri or "").split(":")

        if len(parts) >= 3 and parts[0] == "spotify":
            return f"https://open.spotify.com/{parts[-2]}/{parts[-1]}"

        return ""

    def seek_line(self, step: int) -> None:
        """Up and Down to the previous or next line start, song start or break
        start; Up within two seconds goes back one."""
        sung = [ln for ln in self.lines
                if ln["start"] is not None and not ln.get("dots")]

        if not sung:
            return

        stops = {0.0}

        for ln in sung:
            stops.add(float(ln["start"]))

        for ln in self.lines:
            if ln.get("dots") and ln["start"] is not None:
                stops.add(float(ln["start"]))

        sung.sort(key=lambda ln: ln["start"])
        for a, b in zip(sung, sung[1:]):
            end = SL.last_moment(a)

            if end is not None and b["start"] - end >= BREAK_GAP:
                stops.add(float(end))

        stops = sorted(stops)
        pos = self.position() - self.track_offset()
        here = [t for t in stops if t <= pos + 0.1]
        at, way = len(here) - 1, step

        if step < 0 and here and pos - here[-1] > 2.0:
            step = 0

        j = max(0, min(len(stops) - 1, at + step))

        if (step > 0 and stops[j] <= pos + 0.1) or (
                way < 0 and stops[j] <= 0.0 and pos < sung[0]["start"] + 2.0):
            # past the last line, or before the first: the song beside it in the column, if one is
            if self.joins.step_line(way, pos, LINE_EARLY):
                self.user_scroll_until = 0.0

                return

            if step > 0:
                return                      # nothing further down: never back up to this line's start

        if stops[j] > 0:
            self.jump_to_line(stops[j])
        else:
            self.seek_song(0.0)

        self.user_scroll_until = 0.0

    def copy_lyrics(self, whole: bool) -> None:
        if not self.lines:
            return

        if whole:
            text = "\n".join(ln["text"] for ln in self.lines if not ln.get("dots"))
        else:
            text = "\n".join(self.copied_line(self.lines, self.position() - self.track_offset()))

        if text.strip():
            QApplication.clipboard().setText(text)
            self.toast("copied all lyrics" if whole else "copied line")

    @staticmethod
    def copied_line(lines: list, pos: float) -> list[str]:
        """The live lines for C: each lead, then every ad-lib of its group in
        brackets, whichever of them is the one being sung at pos."""
        out, seen = [], set()

        for i in SL.active_indices(lines, pos):
            g = lines[i].get("group")

            if g is None:
                rows = [lines[i]]
            elif g in seen:
                continue
            else:
                seen.add(g)

                same = [ln for ln in lines if ln.get("group") == g]
                rows = ([ln for ln in same if not ln.get("background")]
                        + [ln for ln in same if ln.get("background")])

            for ln in rows:
                t = (ln.get("text") or "").strip()

                if not t or ln.get("dots"):
                    continue

                if ln.get("background") and not (t.startswith("(") and t.endswith(")")):
                    t = f"({t})"

                out.append(t)

        return out

    def daily_sweep(self) -> None:
        """The caches' daily age-out, for a window that stays open for days:
        Spicy's terms let nothing of theirs be kept 30 days past its fetch."""
        threading.Thread(target=LS.sweep, daemon=True, name="sweep").start()
        if self.index.prune():
            self.refresh_hits()

    def spicy_kept(self, what: str = "copied") -> bool:
        """Whether the lyrics on screen came through the Spicy Lyrics API, which
        lets them be shown and never handed out (its terms, section 5) -- toasted
        so, for the caller to stop."""
        if not LS.spicy_made(self.body):
            return False

        self.toast(f"Spicy Lyrics syncs aren't {what}")
        return True

    def save_lyrics(self) -> None:
        if not self.body:
            self.toast("nothing to save")
            return

        if LS.spicy_made(self.body):
            self._apple_for = self.clock.tid or ""

            self.toast("Spicy Lyrics syncs aren't saved — asking Apple Music…")
            self.fetcher.request_apple(self._apple_for, self.fetch_meta())
            return

        self.write_ttml(self.body)

    def on_apple_save(self, tid, doc) -> None:
        """Apple Music's answer for a save that found a Spicy Lyrics sync."""
        if tid != getattr(self, "_apple_for", None) or tid != self.clock.tid:
            return

        self._apple_for = None

        if not doc:
            self.toast("Spicy Lyrics syncs aren't saved, and Apple Music has "
                       "none for this song")
            return

        self.write_ttml(doc, " (Apple Music)")

    def write_ttml(self, body, note: str = "") -> None:
        m = self.clock.meta
        name = lyric_file_name(self.artist(), m.get("title", "") or self.clock.tid or "lyrics")
        where, asked = save_dir(
            self.args.save_dir or str(saves.from_player(self.save_fetched_dir)))
        path = where / f"{name}.ttml"

        try:
            path.write_text(SL.render(body, "ttml") + "\n", encoding="utf-8")
            self.toast((f"saved {path.name}" if asked else f"saved {path}")
                       + note)
        except Exception as exc:
            self.toast(f"save failed: {exc}")
