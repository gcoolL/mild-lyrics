"""What was listened to here, from every player the window follows.

One JSON line per play in plays.jsonl beside gui.json. Nothing leaves the
machine. Feeds Your stats, Recently played and the home page's reasons.
Notes: docs/notes/mild-lyrics/home_page.md.
"""

from __future__ import annotations

import functools
import json
import pathlib
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict

COUNTS_AT = 30.0        # seconds before a play counts, as Spotify counts it
SKIP_BEFORE = 30.0      # a song left within this is a skip
QUICK_HEARD = 0.5       # s of audio before a quick skip tells autoplay (a song that never loaded is no skip)
MEMOS = 2000            # answers kept from one minute: a long playlist's page asks for hundreds
PERIODS = {"Week": 7, "Month": 30, "Year": 365}
KINDS = {"syllable": "w", "line": "l", "static": "l"}
# Web browsers, as a row names its player (lyrics_gui's YT_BROWSERS title-cased: "Firefox", "Msedge").
BROWSERS = {"firefox", "chrome", "chromium", "msedge", "edge", "brave", "opera", "vivaldi", "waterfox",
            "librewolf", "floorp", "zen", "arc", "yandex", "thorium", "safari", "browser"}


def watched(r: dict) -> bool:
    """A video watched in a browser, not a song: no catalogue named it (a song a browser plays is
    dressed with its album, LyricsView.on_card). Kept in the file, out of every list: On Repeat
    queued a 41-minute YouTube video watched in Firefox into Mild Lyrics' player (2026-12-09)."""
    player = r.get("player") or ""

    if r.get("album") or r.get("uri") or r.get("path") or player.startswith("Mild Lyrics"):
        return False

    return bool(BROWSERS & set(re.split(r"[^a-z0-9]+", player.lower())))


def _memo(fn):
    """Kept until the log grows or the minute turns: the home page asks on every frame. Each such
    turn starts a new dict, so a worker thread still filling the old one is not in the way."""
    name = fn.__name__

    @functools.wraps(fn)
    def wrap(self, *a, **k):
        rows = self.load()
        now = (self.rev, len(rows), int(time.time() // 60))
        memo = self._memo

        if memo.get("rows") is not rows or memo.get("now") != now or len(memo) > MEMOS:
            memo = self._memo = {"rows": rows, "now": now}      # (rows can also be replaced outright)

        key = (name, a, tuple(sorted(k.items())))
        got = memo.get(key, memo)           # the dict itself: not there yet

        if got is memo:
            got = memo[key] = fn(self, *a, **k)

        return list(got) if isinstance(got, list) else set(got) if isinstance(got, set) else got

    return wrap


def artists_of(text: str) -> list[str]:
    return [a.strip() for a in (text or "").split(",") if a.strip()]


FEAT = re.compile(r"\s*[\(\[]\s*(?:feat|ft|featuring|with)\.?\s+([^\)\]]*)[\)\]]|\s+(?:feat|ft)\.?\s+(.*)$", re.I)


@functools.lru_cache(maxsize=8192)
def one_song(title: str, line: str) -> tuple[str, frozenset]:
    """(its title without a feat clause, its guests): the guests from that clause and every artist
    after the first. Barely Breathing alone and Barely Breathing with Against The Current, as
    "(feat. Against The Current)" or as a second artist, are two songs; one spelling or the other
    of the same version is one."""

    def bare(x: str) -> str:
        return re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", x)).strip().casefold()

    t = title or ""
    names = {bare(n) for m in FEAT.finditer(t)
             for n in re.split(r",|&|\band\b", m.group(1) or m.group(2) or "") if n.strip()}

    names |= {bare(n) for n in artists_of(line)[1:]}
    return bare(FEAT.sub("", t)), frozenset(names)


def weak_art(url: str) -> bool:
    """YouTube's art (stream_source.youtube_art): often another copy's cover, a compilation's."""
    return "ytimg.com/" in (url or "") or "googleusercontent.com/" in (url or "")


def covers(rows: list[dict]) -> dict:
    """Each song's newest catalogue cover in the log, with its album: (title, artist) lower -> (art, album)."""
    out = {}

    for x in rows:
        a = x.get("art") or ""

        if a and not weak_art(a):
            out[(x.get("title", "").lower(), x.get("artist", "").lower())] = (a, x.get("album") or "")

    return out


def with_art(r: dict, known: dict) -> dict:
    """`r`, its YouTube art swapped for the song's catalogue cover from `covers`; rows logged
    before 2026-12-02 kept the queue item's YouTube art, often another copy's cover."""
    if not weak_art(r.get("art", "")):
        return r

    got = known.get((r.get("title", "").lower(), r.get("artist", "").lower()))

    return dict(r, art=got[0], album=got[1] or r.get("album", "")) if got else r


def _now(job) -> None:
    try:
        job()
    except OSError:
        pass


class PlayLog:
    """The log on disk and in memory; appends are cheap, reads are in memory."""

    def __init__(self, path: pathlib.Path, write: bool = True) -> None:
        self.path = pathlib.Path(path)
        self.write = write
        self.rows: list[dict] | None = None
        self._lock = threading.Lock()
        self.rev = 0
        self._memo: dict = {}
        self.later = None               # a runner of small jobs (chores.soon): written off the GUI thread
        self.fix = None                 # (row) -> what to change in it: a compilation's name and cover (Resolver.off_set)
        self._watched: set = set()      # (title, artist) lower of videos watched: their replays here too

    def load(self) -> list[dict]:
        if self.rows is not None:
            return self.rows

        rows = []

        try:
            with self.path.open(encoding="utf-8") as f:
                for line in f:
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue

                    if isinstance(r, dict) and r.get("title"):
                        rows.append(r)
        except OSError:
            pass

        self._watched = {_song(r) for r in rows if watched(r)}
        self.rows = [r for r in rows if _song(r) not in self._watched]

        self.put_right()
        return self.rows

    def put_right(self, albums: list | None = None) -> None:
        """The rows `fix` has something for, those on `albums` or all, changed in memory; the file keeps
        what was played as it was."""
        if self.fix is None or self.rows is None:
            return

        hit, some = False, None if albums is None else set(albums)

        for r in self.rows if some is None else [r for r in self.rows if r.get("album") in some]:
            if got := self.fix(r):
                r.update(got)

                hit = True

        if hit:
            self.rev += 1

    def add(self, row: dict) -> None:
        rows = self.load()

        if self.fix is not None:
            row.update(self.fix(row))       # a song put right while it played

        if watched(row):
            self._watched.add(_song(row))

        if _song(row) not in self._watched:
            rows.append(row)
            self.rev += 1

        if self.write:
            line = json.dumps(row, ensure_ascii=False) + "\n"

            (self.later or _now)(lambda: self._append(line))

    def _append(self, line: str) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock, self.path.open("a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    def forget(self) -> None:
        self.rows = []
        self._watched = set()

        self.rev += 1
        if self.write:
            (self.later or _now)(lambda: self.path.unlink(missing_ok=True))

    # ------------------------------------------------------------ queries
    @_memo
    def covers(self) -> dict:
        return covers(self.load())

    @_memo
    def since(self, days: float) -> list[dict]:
        cut = time.time() - days * 86400

        return [r for r in self.load() if r.get("t", 0) >= cut]

    @staticmethod
    def counted(r: dict) -> bool:
        return not r.get("skip") and r.get("s", 0) >= min(COUNTS_AT, 0.5 * (r.get("len") or 60))

    @_memo
    def recent(self, n: int = 50) -> list[dict]:
        """Newest first, one row per play, repeats of the same song in a row kept."""
        out, known = [], self.covers()

        for r in reversed(self.load()):
            if r.get("s", 0) < 5:
                continue

            out.append(with_art(r, known))
            if len(out) >= n:
                break

        return out

    @_memo
    def top_artists(self, days: float, n: int = 6) -> list[tuple[str, int]]:
        c: Counter = Counter()

        for r in self.since(days):
            if self.counted(r):
                for a in artists_of(r.get("artist", ""))[:1]:
                    c[a] += 1

        return c.most_common(n)

    @_memo
    def top_songs(self, days: float, n: int = 5) -> list[tuple[dict, int]]:
        c: Counter = Counter()
        last: dict = {}

        for r in self.since(days):
            if self.counted(r):
                k = (r.get("title", "").lower(), r.get("artist", "").lower())

                c[k] += 1

                last[k] = r

        return [(with_art(last[k], self.covers()), m) for k, m in c.most_common(n)]

    @_memo
    def plays_of(self, title: str = "", artist: str = "", days: float = 3650, line: str | None = None) -> int:
        """Plays of a song by `artist` (one of its artists). `line`, the song's whole artist line
        ("A, B"), tells its feat. version from its solo one (one_song): a song page's count."""
        t, a = title.lower(), artist.lower()
        want = one_song(title, line) if line is not None else None
        n = 0

        for r in self.since(days):
            if not self.counted(r):
                continue

            if want is not None:
                if one_song(r.get("title", ""), r.get("artist", "")) != want:
                    continue
            elif t and r.get("title", "").lower() != t:
                continue

            if a and a not in [x.lower() for x in artists_of(r.get("artist", ""))]:
                continue

            n += 1

        return n

    @_memo
    def days_played(self, artist: str, days: int = 14) -> int:
        a = artist.lower()
        got = set()

        for r in self.since(days):
            if self.counted(r) and a in [x.lower() for x in artists_of(r.get("artist", ""))]:
                got.add(time.strftime("%Y-%m-%d", time.localtime(r["t"])))

        return len(got)

    @_memo
    def skipped(self, times: int = 2) -> set[str]:
        """Song keys (title|artist lower) left early at least `times` times."""
        c: Counter = Counter()

        for r in self.load():
            if r.get("skip"):
                c[(r.get("title", "").lower() + "|" + r.get("artist", "").lower())] += 1

        return {k for k, m in c.items() if m >= times}

    @_memo
    def heard(self) -> set[str]:
        return {r.get("title", "").lower() + "|" + r.get("artist", "").lower()
                for r in self.load()}

    @_memo
    def heard_artists(self) -> set[str]:
        return {a.lower() for r in self.load() for a in artists_of(r.get("artist", ""))}

    @_memo
    def stats(self, period: str) -> dict:
        days = PERIODS.get(period, 30)
        rows = self.since(days)
        secs = sum(r.get("s", 0) for r in rows)
        played = [r for r in rows if self.counted(r)]
        artists = {a for r in played for a in artists_of(r.get("artist", ""))[:1]}
        hours = [0.0] * 24
        players: Counter = Counter()
        kinds: Counter = Counter()

        for r in rows:
            s = r.get("s", 0)

            hours[time.localtime(r.get("t", 0)).tm_hour] += s
            players[r.get("player") or "Spotify"] += s
            kinds[r.get("kind") or "n"] += s

        return {"secs": secs, "plays": len(played), "artists": len(artists),
                "lines": sum(r.get("lines", 0) for r in rows),
                "top_artists": self.top_artists(days), "top_songs": self.top_songs(days),
                "hours": hours, "players": players, "kinds": kinds}


LOOP_START = 5.0      # a loop's new start lands this close to 0:00 ...
LOOP_END = 10.0       # ... straight after a reading this close to the song's end


class Tracker:
    """Turns the window's readings into rows: one row per song, written when it ends."""

    def __init__(self, log: PlayLog) -> None:
        self.log = log
        self.cur: dict | None = None
        self.on_row = None              # called with each row written: autoplay hears its skips
        self._last_at = 0.0
        self._lines: set = set()

    def observe(self, tid: str | None, meta: dict, playing: bool, pos: float,
                player: str, kind: str, line: int | None, uri: str = "", auto: bool = False) -> None:
        now = time.monotonic()
        title = (meta or {}).get("title") or ""

        if not tid or not title:
            self.flush()
            return

        cur = self.cur

        if cur is not None and cur["tid"] != tid and cur["title"] == title and \
                cur["artist"] == (meta.get("artist") or "") and -1.0 <= pos - cur["pos"] < 5.0:
            cur["tid"] = tid            # the same play, its Spotify id found mid-song: not a skip and a new play

        if self.cur is None or self.cur["tid"] != tid or self._looped(pos):
            self.flush()

            self.cur = {"tid": tid, "t": round(time.time(), 1), "title": title,
                        "artist": meta.get("artist") or "", "album": meta.get("album") or "",
                        "art": meta.get("art") or "", "len": round(float(meta.get("length") or 0), 1),
                        "path": meta.get("path") or "",
                        "player": player or "Spotify", "uri": uri, "s": 0.0, "pos": pos,
                        "kind": KINDS.get(kind, "n")}

            if auto:
                self.cur["auto"] = True         # autoplay's pick, not the listener's

            self._lines = set()
            self._last_at = now

            return

        cur = self.cur

        if playing:
            step = now - self._last_at

            # only while the audio moves: a song stuck loading counted as heard, then as a skip (2026-10-28)
            if 0 < step < 5 and pos > cur["pos"]:
                cur["s"] += step

            if line is not None and line >= 0:
                self._lines.add(line)

        cur["pos"] = pos

        # the cover the song ended up with: a stream's catalogue cover (or its single's) lands
        # after the row opens, over the queue item's YouTube art (2026-12-02)
        if meta.get("art") and meta["art"] != cur["art"]:
            cur["art"] = meta["art"]

            if meta.get("album"):
                cur["album"] = meta["album"]

        if kind:
            cur["kind"] = KINDS.get(kind, cur["kind"])

        self._last_at = now

    def _looped(self, pos: float) -> bool:
        """The same song started over from its end (repeat one, a loop): a new play, so it
        gets its own row and Last.fm scrobble. A jump back to the start mid-song stays one play (2026-12-12)."""
        cur = self.cur
        length = cur.get("len") or 0

        if length <= 30 or cur["s"] < 5:
            return False

        return pos < LOOP_START and cur["pos"] >= length - LOOP_END and pos < cur["pos"]

    def flush(self) -> None:
        cur, self.cur = self.cur, None

        if not cur:
            return

        if cur["s"] < 5:
            # not a play, but autoplay hears it: Next pressed within seconds was no row at all (2026-10-30)
            if cur.get("auto") and cur["s"] >= QUICK_HEARD and self.on_row is not None:
                self.on_row(dict(cur, skip=True, quick=True))

            return

        length = cur.get("len") or 0
        cur["skip"] = bool(cur["s"] < SKIP_BEFORE and length > 60
                           and cur.get("pos", 0) < length - 10)
        cur["lines"] = len(self._lines)
        cur["s"] = round(cur["s"], 1)

        cur.pop("pos", None)
        self.log.add(cur)
        if self.on_row is not None:
            self.on_row(cur)


def spans(rows: list[dict], now: float | None = None, months: int = 4) -> list[tuple[str, float, float]]:
    """Recap periods the log reaches, as (label, start, end): this month and the ones before it, then each year."""
    if not rows:
        return []

    now = time.time() if now is None else now
    first = min(r.get("t", now) for r in rows)
    lt = time.localtime(now)
    out, y, m = [], lt.tm_year, lt.tm_mon

    for _ in range(months):
        a = time.mktime((y, m, 1, 0, 0, 0, 0, 0, -1))
        b = time.mktime((y + (m == 12), m % 12 + 1, 1, 0, 0, 0, 0, 0, -1))

        if b <= first:
            break

        out.append((time.strftime("%B %Y", time.localtime(a)), a, b))

        y, m = (y - 1, 12) if m == 1 else (y, m - 1)

    for year in range(lt.tm_year, time.localtime(first).tm_year - 1, -1):
        out.append((str(year), time.mktime((year, 1, 1, 0, 0, 0, 0, 0, -1)),
                    time.mktime((year + 1, 1, 1, 0, 0, 0, 0, 0, -1))))

    return out


def recap(rows: list[dict], start: float, end: float) -> dict:
    """One period of the log (`rows` is all of it, oldest first) as a recap's figures."""
    day = lambda t: time.strftime("%Y-%m-%d", time.localtime(t))        # noqa: E731
    key = lambda r: (r.get("title", "").lower(), r.get("artist", "").lower())   # noqa: E731
    lead = lambda r: (artists_of(r.get("artist", "")) or [""])[0]       # noqa: E731
    mine = [r for r in rows if start <= r.get("t", 0) < end]
    played = [r for r in mine if PlayLog.counted(r)]
    songs, artists, last = Counter(), Counter(), {}
    secs_by_artist: Counter = Counter()
    days: Counter = Counter()
    hours = [0.0] * 24

    for r in mine:
        days[day(r["t"])] += r.get("s", 0)
        hours[time.localtime(r["t"]).tm_hour] += r.get("s", 0)

    known = covers(rows)

    for r in played:
        songs[key(r)] += 1

        last[key(r)] = r

        if lead(r):
            artists[lead(r)] += 1
            secs_by_artist[lead(r)] += r.get("s", 0)

    before = {lead(r).lower() for r in rows if r.get("t", 0) < start and PlayLog.counted(r)}
    found = [a for a in artists if a.lower() not in before]
    skips: Counter = Counter()

    for r in mine:
        if r.get("skip"):
            skips[key(r)] += 1
            last.setdefault(key(r), r)

    streak = best = 0
    prev = None

    for d in sorted({day(r["t"]) for r in played}):
        t = time.mktime(time.strptime(d, "%Y-%m-%d"))
        streak = streak + 1 if prev is not None and 0 < t - prev < 86400 * 1.5 else 1
        best, prev = max(best, streak), t

    top_day = max(days.items(), key=lambda kv: kv[1]) if days else None
    worst = skips.most_common(1)

    return {"secs": sum(r.get("s", 0) for r in mine), "plays": len(played), "songs": len(songs),
            "artists": len(artists), "lines": sum(r.get("lines", 0) for r in mine),
            "top_songs": [(with_art(last[k], known), n) for k, n in songs.most_common(5)],
            "top_artists": [(a, n, secs_by_artist[a]) for a, n in artists.most_common(5)],
            "first": played[0] if played else None,
            "new_artists": sorted(found, key=lambda a: -artists[a])[:3], "new_count": len(found),
            "top_day": top_day, "streak": best, "days": len(days),
            "peak_hour": max(range(24), key=lambda i: hours[i]) if any(hours) else None,
            "skipped": (last[worst[0][0]], worst[0][1]) if worst and worst[0][1] >= 3 else None,
            "since": min((r["t"] for r in mine), default=None)}


def by_day(rows: list[dict]) -> dict[str, list[dict]]:
    """Rows grouped as Today / Yesterday / a date, newest first."""
    out: dict[str, list[dict]] = defaultdict(list)
    today = time.strftime("%Y-%m-%d")
    yday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))

    for r in rows:
        d = time.strftime("%Y-%m-%d", time.localtime(r.get("t", 0)))
        label = "TODAY" if d == today else "YESTERDAY" if d == yday else \
            time.strftime("%A %d %B", time.localtime(r.get("t", 0))).upper()

        out[label].append(r)

    return out


AGO = [(60, "five years ago"), (48, "four years ago"), (36, "three years ago"), (24, "two years ago"),
       (12, "a year ago"), (6, "six months ago"), (3, "three months ago"), (1, "a month ago")]
THEN_SLACK = 3          # days either side of the date that still count as "this day"
THEN_MIN = 3            # songs a date needs before it is worth a shelf
FADED_WINDOW = 30       # days a song was played a lot within
FADED_PLAYS = 4         # ...this many times at least
FADED_QUIET = 60        # days without it since


def _song(r: dict) -> tuple[str, str]:
    return (r.get("title", "").lower(), r.get("artist", "").lower())


def _months_back(now: float, months: int) -> float:
    """The same day of the month `months` earlier, the month's last day if it has no such day."""
    lt = time.localtime(now)
    m = lt.tm_year * 12 + lt.tm_mon - 1 - months
    y, mo = divmod(m, 12)
    last = time.localtime(time.mktime((y + (mo == 11), (mo + 1) % 12 + 1, 1, 12, 0, 0, 0, 0, -1)) - 86400).tm_mday

    return time.mktime((y, mo + 1, min(lt.tm_mday, last), 12, 0, 0, 0, 0, -1))


def on_this_day(rows: list[dict], now: float | None = None, n: int = 12) -> tuple[str, list[dict]]:
    """(how long ago, songs played around this date then, most played first), the furthest back
    the log has THEN_MIN songs for; ("", []) with none."""
    now = time.time() if now is None else now

    for months, label in AGO:
        mid = _months_back(now, months)
        a, b = mid - (THEN_SLACK + 0.5) * 86400, mid + (THEN_SLACK + 0.5) * 86400
        count, last = Counter(), {}

        for r in rows:
            if a <= r.get("t", 0) < b and PlayLog.counted(r):
                count[_song(r)] += 1

                last[_song(r)] = r

        if len(count) >= THEN_MIN:
            return label, [last[k] for k, _c in count.most_common(n)]

    return "", []


def faded(rows: list[dict], now: float | None = None, n: int = 12) -> list[dict]:
    """Songs played FADED_PLAYS times within FADED_WINDOW days and not at all for FADED_QUIET,
    the most played first; one whose last row was a skip was left on purpose."""
    now = time.time() if now is None else now
    times: dict[tuple, list[float]] = defaultdict(list)
    last: dict[tuple, dict] = {}

    for r in rows:
        k = _song(r)

        if PlayLog.counted(r):
            times[k].append(r.get("t", 0))

        last[k] = r

    out = []

    for k, ts in times.items():
        if last[k].get("skip") or now - last[k].get("t", 0) < FADED_QUIET * 86400:
            continue

        ts.sort()

        peak = j = 0

        for i, t in enumerate(ts):
            while t - ts[j] > FADED_WINDOW * 86400:
                j += 1

            peak = max(peak, i - j + 1)

        if peak >= FADED_PLAYS:
            out.append((peak, ts[-1], last[k]))

    out.sort(key=lambda x: (-x[0], -x[1]))
    return [r for _p, _t, r in out[:n]]
