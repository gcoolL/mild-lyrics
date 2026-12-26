"""Lyric games over the lyrics: Gaps (type the blanked words as they are sung) and
Type along (type the line in time). Notes: docs/notes/mild-lyrics/words/lyric_game.md."""

from __future__ import annotations

import json
import pathlib
import random
import re
import time
import unicodedata

MODES = ["Gaps: easy", "Gaps: medium", "Gaps: hard", "Type along"]
SHARE = {"Gaps: easy": 0.12, "Gaps: medium": 0.28, "Gaps: hard": 0.5}   # of a line's words that are blanked
MIN_LETTERS = 3         # a word shorter than this is never a gap
BLANK = "_"
WORD_POINTS, IN_TIME, SLIP = 10, 5, 2
LETTER_POINTS, LINE_BONUS = 1, 5
GRACE = 0.6             # seconds after a line's last syllable its words can still be typed
LATIN = re.compile(r"^[\u0000-ɏḀ-ỿ‐-‧]*$")


def fold(s: str) -> str:
    """What typing has to match: letters and digits only, no case, no accents."""
    s = unicodedata.normalize("NFD", s.casefold())

    return "".join(c for c in s if c.isalnum() and not unicodedata.combining(c))


def words_of(ln: dict) -> list[dict]:
    """A line's words as [{"text", "syls": [syllable indexes], "start", "end"}] from its
    syllables; a line without syllables is its text split at spaces, timed as the line."""
    syls = ln.get("syls") or []
    out: list[dict] = []

    if not syls:
        for w in (ln.get("text") or "").split():
            out.append({"text": w, "syls": [], "start": ln.get("start"), "end": ln.get("end")})

        return out

    cur = None

    for i, (s, e, text, part) in enumerate(syls):
        if cur is None:
            cur = {"text": "", "syls": [], "start": s, "end": e}

        cur["text"] += text
        cur["syls"].append(i)

        cur["end"] = e

        if not part:
            out.append(cur)

            cur = None

    if cur is not None:
        out.append(cur)

    return out


def roman_line(ln: dict) -> dict | None:
    """A line in another script as its romanisation, for typing: its romanised syllables (same
    indexes and timings as its own), else the romanised text timed as the line; None if it has none."""
    rom = [tuple(y[:4]) for y in ln.get("syls_roman") or []]

    if rom and all(LATIN.match(str(y[2] or "")) for y in rom) and fold("".join(str(y[2] or "") for y in rom)):
        return {"syls": rom, "text": "", "start": ln.get("start"), "end": ln.get("end")}

    text = " ".join(str(ln.get("text_roman") or "").split())

    if text and LATIN.match(text) and fold(text):
        return {"syls": [], "text": text, "start": ln.get("start"), "end": ln.get("end")}

    return None


def typed_as(ln: dict) -> dict | None:
    """What a line is played as: itself when its script is typed here, else its romanisation;
    None for a line that is not played (an ad-lib, credit or break, or nothing to type)."""
    text = (ln.get("text") or "").strip()

    if not text or ln.get("start") is None or ln.get("background") or ln.get("credits") or ln.get("dots"):
        return None

    if LATIN.match(text):
        return ln if fold(text) else None

    return roman_line(ln)


def playable(ln: dict) -> bool:
    return typed_as(ln) is not None


def line_key(ln: dict) -> tuple:
    return (round(float(ln.get("start") or 0.0), 3), ln.get("text") or "")


class Game:
    """One game over one song's lines. The song's place comes in through at(); typing
    through type(). Nothing here knows about the window."""

    def __init__(self, lines: list, mode: str, seed: int = 0) -> None:
        self.mode = mode if mode in MODES else MODES[0]
        self.typing = self.mode == "Type along"
        rng = random.Random(seed)
        self.rows: list[dict] = []

        for ln in sorted((x for x in lines or [] if playable(x)), key=lambda x: x["start"]):
            as_ = typed_as(ln)
            words = words_of(as_)

            if self.typing:
                gaps = list(range(len(words)))
            else:
                can = [i for i, w in enumerate(words) if len(fold(w["text"])) >= MIN_LETTERS]
                want = min(len(can), max(1, round(len(words) * SHARE[self.mode]))) if can and len(words) >= 2 else 0
                gaps = sorted(rng.sample(can, want)) if want else []

            if not gaps:
                continue

            end = max([w["end"] for w in words if w["end"] is not None] or [ln.get("end") or ln["start"]])

            self.rows.append({"key": line_key(ln), "start": float(ln["start"]), "end": float(end), "words": words,
                              "gaps": gaps, "done": {}, "closed": False,
                              "own": "" if as_ is ln else (ln.get("text") or "").strip(),     # romanised: the line as written
                              "mapped": as_ is not ln and bool(as_.get("syls")),
                              "own_syls": [(y[2], y[3]) for y in ln.get("syls") or []] if as_ is not ln else []})

        self.i = 0                  # the row being played
        self.buf = ""               # typed into the current gap, folded
        self.score = self.slips = self.right = self.missed = 0
        self.waiting = False        # the song should be paused: the line ended with a gap open
        self.over = False

    # ---- where the game is
    @property
    def row(self) -> dict | None:
        return self.rows[self.i] if 0 <= self.i < len(self.rows) else None

    def gap(self) -> int | None:
        """The word of the current row being typed, or None when it has none left."""
        r = self.row

        if r is None:
            return None

        return next((g for g in r["gaps"] if g not in r["done"]), None)

    def total(self) -> int:
        return sum(len(r["gaps"]) for r in self.rows)

    def at(self, pos: float, can_wait: bool) -> None:
        """The song is at `pos`: rows that ended are closed (their open gaps missed), unless
        the song can wait for this one."""
        while not self.over:
            r = self.row

            if r is None:
                self.over = True

                return

            if pos < r["end"] + GRACE:
                return

            if self.gap() is not None and can_wait and not self.typing:
                self.waiting = True

                return

            self._close(r)

    def _close(self, r: dict) -> None:
        for g in r["gaps"]:
            if g not in r["done"]:
                r["done"][g] = "missed"

                self.missed += 1

        r["closed"] = True
        self.buf, self.waiting = "", False

        self._next()

    def _next(self) -> None:
        self.i += 1
        if self.i >= len(self.rows):
            self.over = True

    def seek(self, pos: float) -> None:
        """The song jumped: play on from the first row not yet ended there; rows skipped are
        not held against anyone, rows gone back to are not played twice."""
        self.buf, self.waiting = "", False
        j = next((k for k, r in enumerate(self.rows) if r["end"] > pos and not r["closed"]), len(self.rows))
        self.i = j
        self.over = j >= len(self.rows)

    # ---- typing
    def type(self, ch: str, pos: float) -> str:
        """A typed character: "" (not ours: no gap open), "ok", "word" (it finished a word),
        or "slip" (not the next letter; nothing changes but the count)."""
        g = self.gap()
        c = fold(ch)

        if g is None or self.over:
            return ""

        if not c:
            return "ok"                 # a space, an apostrophe: never needed, never wrong

        r = self.row
        target = fold(r["words"][g]["text"])

        if not target.startswith(self.buf + c):
            self.slips += 1

            self.score = max(0, self.score - (SLIP if not self.typing else 1))

            return "slip"

        self.buf += c
        if self.typing:
            self.score += LETTER_POINTS * len(c)

        if self.buf != target:
            return "ok"

        in_time = pos <= r["end"] + GRACE
        r["done"][g] = "right"

        self.right += 1

        self.buf = ""

        if not self.typing:
            self.score += WORD_POINTS + (IN_TIME if in_time else 0)
        elif self.gap() is None and in_time:
            self.score += LINE_BONUS

        if self.gap() is None and self.waiting:
            r["closed"] = True
            self.waiting = False

            self._next()

        return "word"

    def skip(self) -> None:
        """Give the current word up (shown, no points); a waiting song goes on after the last."""
        g, r = self.gap(), self.row

        if g is None or r is None:
            return

        r["done"][g] = "missed"

        self.missed += 1

        self.buf = ""

        if self.gap() is None and self.waiting:
            r["closed"] = True
            self.waiting = False

            self._next()

    # ---- what to show
    def shown(self) -> list[tuple[str, str]]:
        """The current row as [(text, state)]: "plain", "right", "missed", "open" (the gap
        being typed: letters so far, then blanks) or "gap" (one still to come)."""
        r = self.row

        if r is None:
            return []

        cur, out = self.gap(), []

        for i, w in enumerate(r["words"]):
            if i not in r["gaps"]:
                out.append((w["text"], "plain"))
            elif i in r["done"]:
                out.append((w["text"], r["done"][i]))
            elif i == cur:
                out.append((self._partial(w["text"]), "open"))
            else:
                out.append((mask(w["text"]), "gap"))

        return out

    def own_shown(self) -> str:
        """A romanised row's line as written ("" for a line typed as it is); in Gaps, the
        syllables of words not yet typed are blanked where they map onto it."""
        r = self.row

        if r is None or not r["own"]:
            return ""

        if self.typing or not r["mapped"] or len(r["own_syls"]) != sum(len(w["syls"]) for w in r["words"]):
            return r["own"]

        hide = {k for i in r["gaps"] if i not in r["done"] for k in r["words"][i]["syls"]}

        return "".join((mask_any(t) if k in hide else t) + ("" if part else " ")
                       for k, (t, part) in enumerate(r["own_syls"])).strip()

    def _partial(self, text: str) -> str:
        """`text` with the letters typed so far shown and the rest blanked; punctuation stays."""
        n, out = len(self.buf), []

        for ch in text:
            k = len(fold(ch))

            if k == 0:
                out.append(ch)
            elif n >= k:
                out.append(ch)
                n -= k
            else:
                out.append(BLANK)

                n = 0

        return "".join(out)

    def masked(self, lines: list) -> list:
        """`lines` with every gap of a Gaps game blanked, for the lyric column: copies."""
        if self.typing:
            return lines

        by = {r["key"]: r for r in self.rows}
        out = []

        for ln in lines:
            r = by.get(line_key(ln)) if playable(ln) else None

            if r is None:
                out.append(ln)
                continue

            words = [mask(w["text"]) if i in r["gaps"] else w["text"] for i, w in enumerate(r["words"])]
            hide = {k for i in r["gaps"] for k in r["words"][i]["syls"]}

            if r["own"]:
                # romanised: the romanisation's gaps are blanked, and the line's own syllables
                # under them (the same indexes), so neither script gives the word away
                new = dict(ln, text_roman=" ".join(words))

                if r["mapped"]:
                    new["syls_roman"] = [(y[0], y[1], mask(str(y[2])) if k in hide else y[2], *y[3:])
                                         for k, y in enumerate(ln.get("syls_roman") or [])]
                    syls = list(ln.get("syls") or [])

                    for k in hide:
                        if k < len(syls):
                            syls[k] = (syls[k][0], syls[k][1], mask_any(syls[k][2]), *syls[k][3:])

                    new["syls"] = syls
                    new["text"] = "".join(y[2] + ("" if y[3] else " ") for y in syls).strip() if syls else ln["text"]
                else:
                    new["syls_roman"] = []

                for k in ("pieces", "pieces_roman"):
                    new.pop(k, None)

                out.append(new)
                continue

            new = dict(ln, text=" ".join(words))
            syls = ln.get("syls") or []

            if syls:
                syls = list(syls)

                for k in hide:
                    s, e, text, part = syls[k][:4]
                    syls[k] = (s, e, mask(text), part, *syls[k][4:])

                new["syls"] = syls

            for k in ("pieces", "text_roman", "pieces_roman"):
                new.pop(k, None)

            out.append(new)

        return out

    def summary(self) -> str:
        n = self.total()

        if not n:
            return f"{self.mode}: no line here to play"

        return (f"{self.mode}: {self.right}/{n} words, {self.slips} slip{'s' if self.slips != 1 else ''}"
                f" · {self.score} points")


def mask(text: str) -> str:
    """A word as blanks, its punctuation kept: "don't," -> "___'_,"."""
    return "".join(BLANK if fold(ch) else ch for ch in text)


def mask_any(text: str) -> str:
    """A syllable in any script as blanks, its spaces and punctuation kept: "東京" -> "__"."""
    return "".join(BLANK if ch.isalnum() else ch for ch in text)


class Best:
    """Best scores per song and mode, in a small file; written whole after it is built."""

    def __init__(self, path: pathlib.Path | None) -> None:
        self.path = path

        try:
            d = json.loads(path.read_text(encoding="utf-8")) if path else {}
            self.rows: dict = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            self.rows = {}

    @staticmethod
    def key(title: str, artist: str) -> str:
        return f"{fold(title)}|{fold(artist.split(',')[0])}"

    def get(self, title: str, artist: str) -> dict:
        got = self.rows.get(self.key(title, artist))

        return got if isinstance(got, dict) else {}

    def put(self, title: str, artist: str, mode: str, score: int) -> bool:
        """Keep `score` if it beats the song's best in this mode; True when it does."""
        k = self.key(title, artist)
        row = self.rows.setdefault(k, {}) if k != "|" else {}

        if score <= int((row.get(mode) or {}).get("score") or 0):
            return False

        row[mode] = {"score": int(score), "at": round(time.time())}

        if self.path is not None and k != "|":
            try:
                text = json.dumps(self.rows, ensure_ascii=False)

                self.path.parent.mkdir(parents=True, exist_ok=True)

                tmp = self.path.with_suffix(".tmp")

                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass

        return True


class Run:
    """A game being played in the window: follows the song, takes the keys, draws its card.
    `view` is the lyrics window."""

    def __init__(self, view, game: Game, best: Best) -> None:
        from PyQt6.QtCore import QTimer

        self.v, self.g, self.best = view, game, best
        self.paused_by_us = False
        self.flash = 0.0                    # when the last slip was, for the card's shake of colour
        self._pos = view.position() - view.track_offset()
        self._song = str(view.clock.tid or "")
        self.timer = QTimer(view, interval=50, timeout=self.tick)

        self.timer.start()

    def pos(self) -> float:
        return self.v.position() - self.v.track_offset()

    def can_wait(self) -> bool:
        """The song may be paused for a word: not as a listener, not on a station."""
        v = self.v

        return not getattr(v.listen, "binds", lambda: False)() and not getattr(v.clock.io, "on_air", lambda: False)()

    def tick(self) -> None:
        v, g = self.v, self.g

        if str(v.clock.tid or "") != self._song:
            v.end_game(say=True)
            return

        pos = self.pos()

        if abs(pos - self._pos) > 1.5 and not g.waiting:
            g.seek(pos)                     # a seek: the game goes where the song went

        self._pos = pos
        playing = v.song_playing()

        if playing or g.waiting:
            g.at(pos, self.can_wait())

        if g.waiting and playing and not self.paused_by_us:
            self.paused_by_us = True

            v.player_do("PlayPause")
        elif not g.waiting and self.paused_by_us:
            self.paused_by_us = False

            if not v.song_playing():
                v.player_do("PlayPause")

        if g.over:
            v.end_game(say=True)
        else:
            v.update()

    def key(self, text: str, tab: bool) -> bool:
        """A key press while the game runs; True when it was the game's."""
        if tab:
            self.g.skip()
        else:
            if not text or not text.isprintable():
                return False

            for ch in text:
                if self.g.type(ch, self.pos()) == "slip":
                    self.flash = time.monotonic()

        self.tick()
        return True

    def stop(self) -> None:
        self.timer.stop()
        if self.paused_by_us:
            self.paused_by_us = False

            if not self.v.song_playing():
                self.v.player_do("PlayPause")

    def paint(self, p, W: int, H: int) -> None:
        """The game's card over the bottom of the lyrics: the line with its gaps, then the score."""
        from PyQt6.QtCore import QRectF, Qt
        from PyQt6.QtGui import QColor, QFont, QFontMetricsF

        g = self.g
        words = g.shown()
        u = max(0.8, min(1.6, min(W / 1440.0, H / 900.0)))
        big = QFont(self.v.family)

        big.setPixelSize(int(30 * u))
        self.v._weigh(big, QFont.Weight.Bold)

        small = QFont(self.v.family)

        small.setPixelSize(int(14 * u))
        self.v._weigh(small, QFont.Weight.DemiBold)

        fm = QFontMetricsF(big)
        space = fm.horizontalAdvance(" ")
        widths = [fm.horizontalAdvance(t) for t, _s in words]
        most = min(W - 80 * u, 1100 * u)
        rows, cur, at = [], [], 0.0

        for (t, s), w in zip(words, widths):
            if cur and at + w > most - 56 * u:
                rows.append((cur, at - space))

                cur, at = [], 0.0

            cur.append((t, s, w))
            at += w + space

        if cur:
            rows.append((cur, at - space))

        line_h = fm.height() * 1.15
        own = g.own_shown()                 # a romanised line: as written, small, over what is typed
        ownf = QFont(self.v.family)

        ownf.setPixelSize(int(20 * u))
        self.v._weigh(ownf, QFont.Weight.DemiBold)

        own_h = QFontMetricsF(ownf).height() * 1.2 if own else 0.0
        own_w = min(most, QFontMetricsF(ownf).horizontalAdvance(own)) if own else 0.0
        cw = max([w for _r, w in rows] + [420 * u, own_w]) + 56 * u
        ch = 28 * u + own_h + line_h * max(1, len(rows)) + 34 * u
        card = QRectF((W - cw) / 2, H - ch - 46 * u, cw, ch)
        slip = time.monotonic() - self.flash < 0.25

        p.save()
        p.setRenderHint(p.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(60, 16, 20, 235) if slip else QColor(12, 12, 16, 228))
        p.drawRoundedRect(card, 16 * u, 16 * u)

        colour = {"plain": QColor(255, 255, 255, 215), "right": QColor(120, 230, 150), "missed": QColor(255, 120, 120),
                  "open": QColor(255, 214, 90), "gap": QColor(255, 255, 255, 110)}
        y = card.y() + 14 * u

        if own:
            p.setFont(ownf)
            p.setPen(QColor(255, 255, 255, 140))
            p.drawText(QRectF(card.x() + 28 * u, y, cw - 56 * u, own_h), int(Qt.AlignmentFlag.AlignCenter), own)
            y += own_h

        p.setFont(big)
        for row, rw in rows:
            x = card.x() + (cw - rw) / 2

            for t, s, w in row:
                p.setPen(colour[s])
                p.drawText(QRectF(x, y, w + 2, line_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), t)
                x += w + space

            y += line_h

        if not rows:
            p.setPen(QColor(255, 255, 255, 150))
            p.drawText(QRectF(card.x(), y, cw, line_h), int(Qt.AlignmentFlag.AlignCenter), "…")

        p.setFont(small)
        p.setPen(QColor(255, 255, 255, 150))

        done = sum(1 for r in g.rows for s in r["done"].values() if s == "right")
        said = f"{g.mode} · {g.score} points · {done}/{g.total()} words"

        said += " · paused: type the word, or Tab to give it up" if g.waiting else " · Tab gives a word up · Esc ends"
        p.drawText(QRectF(card.x(), card.bottom() - 30 * u, cw, 22 * u), int(Qt.AlignmentFlag.AlignCenter), said)
        p.restore()
