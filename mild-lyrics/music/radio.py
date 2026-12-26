"""Internet radio: stations from the community Radio Browser list, played by a small
player of their own, the song told by the stream's own titles.
Notes: docs/notes/mild-lyrics/music/radio.md."""

from __future__ import annotations

import http.client
import http.server
import json
import pathlib
import re
import secrets
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from PyQt6.QtCore import QObject, QUrl, pyqtSignal

HOSTS = ("all.api.radio-browser.info", "de1.api.radio-browser.info", "nl1.api.radio-browser.info")
UA = "MildLyrics/1.2"
TIMEOUT = 8.0
LIMIT = 48
APP = "Mild Lyrics"
HAND_BACK = 2.0             # seconds a paused station waits before another player that plays is followed
TITLE_MOST = 200
NOT_A_SONG = re.compile(r"^(https?://|www\.)|\b(advert|commercial|werbung|jingle|news|nieuws|station id)\b", re.I)


# ---------------------------------------------------------------- Radio Browser
def _get(path: str, hosts=HOSTS, opener=urllib.request.urlopen):
    """One Radio Browser request, the next mirror when one is down."""
    last: Exception | None = None

    for host in hosts:
        req = urllib.request.Request(f"https://{host}/json/{path}", headers={"User-Agent": UA})

        try:
            with opener(req, timeout=TIMEOUT) as r:
                return json.loads(r.read())
        except Exception as e:                      # noqa: BLE001
            last = e

    raise last or OSError("no Radio Browser server")


def station(s: dict) -> dict | None:
    """A Radio Browser row as a Home tile, or None for one that cannot play here."""
    url = str(s.get("url_resolved") or s.get("url") or "")
    name = " ".join(str(s.get("name") or "").split())

    if not name or not url.startswith(("http://", "https://")) or not s.get("stationuuid"):
        return None

    tags = [t.strip() for t in str(s.get("tags") or "").split(",") if t.strip()][:2]
    bits = [str(s.get("country") or "").strip(), ", ".join(tags),
            f"{s.get('codec') or ''} {s.get('bitrate') or ''}".strip() if s.get("bitrate") else ""]
    art = str(s.get("favicon") or "")

    return {"kind": "station", "name": name[:120], "sub": " · ".join(b for b in bits if b)[:160],
            "art": art if art.startswith("https://") else "", "url": url, "uuid": str(s["stationuuid"]),
            "hls": bool(s.get("hls"))}


def _rows(got) -> list[dict]:
    out, seen = [], set()

    for s in got if isinstance(got, list) else []:
        row = station(s) if isinstance(s, dict) else None

        # one row per station: the list has the same station several times over, by link and by name
        if row is not None and row["url"] not in seen and row["name"].lower() not in seen:
            seen.update((row["url"], row["name"].lower()))
            out.append(row)

    return out


def search(q: str, get=_get) -> list[dict]:
    """Stations by name, the most listened to first."""
    q = urllib.parse.quote(" ".join(q.split())[:80])

    return _rows(get(f"stations/search?name={q}&hidebroken=true&order=clickcount&reverse=true&limit={LIMIT}"))


def popular(country: str = "", get=_get) -> list[dict]:
    """The most listened-to stations, of a country (its two-letter code) or of all."""
    cc = f"countrycode={urllib.parse.quote(country[:2].upper())}&" if country else ""

    return _rows(get(f"stations/search?{cc}hidebroken=true&order=clickcount&reverse=true&limit={LIMIT}"))


def _tz_country() -> str:
    """The country of this computer's time zone (zone.tab), "" where there is no table."""
    try:
        name = str(pathlib.Path("/etc/localtime").resolve()).split("zoneinfo/", 1)[1]

        for line in pathlib.Path("/usr/share/zoneinfo/zone.tab").read_text(encoding="utf-8").splitlines():
            bits = line.split("\t")

            if len(bits) > 2 and not line.startswith("#") and bits[2] == name:
                return bits[0].upper()
    except (OSError, IndexError):
        pass

    return ""


def _locale_country() -> str:
    import locale

    try:
        loc = locale.getlocale()[0] or ""
    except Exception:                                   # noqa: BLE001
        loc = ""

    m = re.search(r"_([A-Za-z]{2})\b", loc)

    return m.group(1).upper() if m else ""


_COUNTRY: list[str] = []


def country(where=None) -> str:
    """Two-letter country for "Your country": where Deezer places the connection (as Charts does),
    then the time zone, then the locale last (a language setting, often not where one lives)."""
    if _COUNTRY:
        return _COUNTRY[0]

    cc = ""

    try:
        if where is None:
            import stream_source

            where = stream_source.dz_country

        cc = str(where().get("iso") or "").upper()[:2]
    except Exception:                                   # noqa: BLE001
        cc = ""

    cc = cc or _tz_country() or _locale_country()

    if cc:
        _COUNTRY.append(cc)

    return cc


def clicked(uuid: str, get=_get) -> None:
    """Tell Radio Browser the station was played: its popularity order is made of these."""
    if re.fullmatch(r"[0-9a-fA-F-]{8,64}", uuid or ""):
        get(f"url/{uuid}")


def song_of(title: str, station_name: str = "") -> tuple[str, str]:
    """(title, artist) from a stream's "Artist - Title", or ("", "") for anything that is
    not a song: an advert, the station's own name, a line with no artist."""
    t = " ".join((title or "").split())[:TITLE_MOST]

    if not t or NOT_A_SONG.search(t) or t.lower() == station_name.lower():
        return "", ""

    if " - " not in t:
        return "", ""

    artist, song = (x.strip() for x in t.split(" - ", 1))

    if not artist or not song or station_name and station_name.lower() in (artist.lower(), song.lower()):
        return "", ""

    return song, artist


class Favourites:
    """Kept stations, in a file of their own; written whole after it is built."""

    def __init__(self, path: pathlib.Path | None) -> None:
        self.path = path

        try:
            got = json.loads(path.read_text(encoding="utf-8")) if path else []
        except (OSError, ValueError):
            got = []

        self.rows: list[dict] = [r for r in got if isinstance(r, dict) and r.get("url") and r.get("name")]

    def has(self, st: dict | None) -> bool:
        return bool(st) and any(r["url"] == st.get("url") for r in self.rows)

    def toggle(self, st: dict) -> bool:
        """Keep or drop it; True when it is kept now."""
        if self.has(st):
            self.rows = [r for r in self.rows if r["url"] != st.get("url")]
            kept = False
        else:
            self.rows.insert(0, {k: st.get(k) for k in ("kind", "name", "sub", "art", "url", "uuid", "hls")})

            kept = True

        if self.path is not None:
            try:
                text = json.dumps(self.rows, ensure_ascii=False)

                self.path.parent.mkdir(parents=True, exist_ok=True)

                tmp = self.path.with_suffix(".tmp")

                tmp.write_text(text, encoding="utf-8")
                tmp.replace(self.path)
            except OSError:
                pass

        return kept


# ---------------------------------------------------------------- the stream's titles
def split_icy(buf: bytearray, state: dict, metaint: int) -> tuple[bytes, list[str]]:
    """Take what `buf` holds of an ICY stream (sound, then every `metaint` bytes a length
    byte and that many ×16 bytes of text): returns (sound, titles), leaving the rest in `buf`.
    `state` carries {"left": sound bytes until the next block}."""
    sound, titles = bytearray(), []
    left = state.setdefault("left", metaint)

    while buf:
        if left > 0:
            take = min(left, len(buf))

            sound += buf[:take]
            del buf[:take]
            left -= take
            continue

        n = buf[0] * 16

        if len(buf) < 1 + n:
            break                                   # the block is not all here yet

        if n:
            text = bytes(buf[1:1 + n]).rstrip(b"\0").decode("utf-8", "replace")
            # up to the next field or the end: a title may hold "';" itself
            m = re.search(r"StreamTitle='(.*?)';(?=Stream\w+=|\s*$)", text, re.S)

            if m is not None:
                titles.append(m.group(1).strip())

        del buf[:1 + n]

        left = metaint

    state["left"] = left

    return bytes(sound), titles


def ffmpeg() -> str:
    """Where ffmpeg is, or ""."""
    return shutil.which("ffmpeg") or ""


class ListStream:
    """An HLS station as one endless stream: ffmpeg follows its playlist and hands the sound on as WAV.
    Qt 6.12 opens a live playlist and never plays it (docs/notes, 2026-12-25). Read as a response is."""
    headers = {"Content-Type": "audio/wav"}
    WEB_ONLY = "http,https,tcp,tls,crypto"      # a station's list names no files of this computer

    def __init__(self, url: str) -> None:
        import noconsole

        self.proc = noconsole.popen([ffmpeg(), "-nostdin", "-v", "error", "-protocol_whitelist", self.WEB_ONLY,
                                     "-user_agent", UA, "-rw_timeout", "15000000", "-i", url, "-vn", "-sn", "-dn",
                                     "-ac", "2", "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.first = self.proc.stdout.read1(8192)

        if not self.first:
            self.close()

            raise OSError("no sound in the station's list")

    def read1(self, n: int) -> bytes:
        got, self.first = self.first, b""

        return got or self.proc.stdout.read1(n)

    def kill(self) -> None:
        """From any thread: whoever waits in read1 gets the end."""
        if self.proc.poll() is None:
            self.proc.kill()

    def close(self) -> None:
        self.kill()
        self.proc.stdout.close()
        self.proc.wait()


class _Relay(http.server.BaseHTTPRequestHandler):
    """One station passed on to the player with its titles taken out and told."""
    protocol_version = "HTTP/1.0"
    hub = None

    def log_message(self, *_a) -> None:
        pass

    def do_GET(self) -> None:
        hub = self.hub
        tok = self.path.rsplit("/", 1)[-1]
        url = hub.urls.get(tok)

        if url is None or self.client_address[0] != "127.0.0.1":
            self.send_error(404)
            return

        try:
            up = hub.open_list(tok, url) if tok in hub.lists else hub.open(url)
        except Exception as e:                      # noqa: BLE001
            hub.told(tok, None, str(e)[:120])
            self.send_error(502)
            return

        try:
            metaint = int(up.headers.get("icy-metaint") or 0)

            self.send_response(200)
            self.send_header("Content-Type", up.headers.get("Content-Type") or "audio/mpeg")
            self.send_header("Connection", "close")
            self.end_headers()

            buf, state = bytearray(), {}

            while hub.urls.get(tok) == url:
                chunk = up.read1(8192) if hasattr(up, "read1") else up.read(8192)

                if not chunk:
                    break

                if not metaint:
                    self.wfile.write(chunk)
                    continue

                buf += chunk

                sound, titles = split_icy(buf, state, metaint)

                for t in titles:
                    hub.told(tok, t, "")

                if sound:
                    self.wfile.write(sound)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            try:
                up.close()
            except Exception:                       # noqa: BLE001
                pass


class Hub:
    """The loopback server stations are played through, made on first use."""

    def __init__(self, on_title) -> None:
        self.urls: dict[str, str] = {}
        self.lists: dict[str, ListStream | None] = {}   # the HLS ones: token -> the ffmpeg reading it
        self.on_title = on_title                    # (token, title or None, error) from a server thread
        self.server = None

    @staticmethod
    def open(url: str):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Icy-MetaData": "1"})

        return urllib.request.urlopen(req, timeout=12)

    def open_list(self, tok: str, url: str) -> ListStream:
        was, up = self.lists.get(tok), ListStream(url)

        if was is not None:
            was.kill()                              # Qt asked again: one reader a station

        if tok not in self.lists:                   # stopped while ffmpeg was joining
            up.close()

            raise OSError("stopped")

        self.lists[tok] = up

        return up

    def told(self, tok: str, title, why: str) -> None:
        if self.urls.get(tok):
            self.on_title(tok, title, why)

    def wrap(self, url: str, hls: bool = False) -> str:
        """A loopback link for `url`, and the only one that plays: the last station's stops."""
        if self.server is None:
            handler = type("Relay", (_Relay,), {"hub": self})
            self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
            self.server.daemon_threads = True

            threading.Thread(target=self.server.serve_forever, name="mild-radio", daemon=True).start()

        self.stop()

        tok = secrets.token_urlsafe(12)

        if hls:
            self.lists[tok] = None

        self.urls[tok] = url

        return f"http://127.0.0.1:{self.server.server_address[1]}/r/{tok}"

    def stop(self) -> None:
        self.urls.clear()

        while self.lists:
            up = self.lists.popitem()[1]

            if up is not None:
                up.kill()


# ---------------------------------------------------------------- the player
class RadioPlayer(QObject):
    """A station playing: `station`, `playing`, the song its stream last named. reading()
    is what the window's clock follows while it is on air."""
    changed = pyqtSignal()
    failed = pyqtSignal(str)
    _titled = pyqtSignal(str, object, str)
    starting = None                 # () -> None: about to play; the window pauses whoever else plays

    def __init__(self, parent=None, volume: float = 1.0, gain=None, key=None, log=None) -> None:
        super().__init__(parent)

        self.station: dict | None = None
        self.active = False             # a station is the thing being followed (playing or just paused)
        self.playing = False
        self.own = None                 # the own player, once it shares its volume (share)
        self._volume = volume
        self.gain = gain or (lambda v: v)           # the bar's value as an amplitude (mixer_volume.gain)
        self.key = key or (lambda title, artist: f"{title}|{artist}".lower())
        self.log = log
        self.title = ""                 # the stream's own line, as sent
        self.song = ("", "")            # (title, artist) when that line is a song
        self.song_at = 0.0              # when it changed
        self.started = 0.0
        self.paused_at: float | None = None
        self.hub = Hub(lambda tok, title, why: self._titled.emit(tok, title, why))

        self._titled.connect(self._on_title)

        self.pair = None                # (QMediaPlayer, QAudioOutput), made on first play
        self._tok = ""

    def share(self, own) -> None:
        """One volume with the own player (a LocalPlayer): the system mixer holds every stream of this
        process at its bar, so a station with a gain of its own on top was turned down twice."""
        self.own = own

        own.levelled.connect(self._apply_level)
        own.mixer.heard.connect(self._apply_level)

    @property
    def volume(self) -> float:
        return self._volume if self.own is None else self.own.volume

    def _apply_level(self, *_a) -> None:
        if self.pair is not None:
            self.pair[1].setVolume(self.gain(self._volume) if self.own is None else self.own._level())

    def _make(self) -> bool:
        if self.pair is not None:
            return True

        try:
            from PyQt6.QtMultimedia import QAudioOutput, QMediaPlayer
        except Exception:                           # noqa: BLE001
            return False

        pl, out = QMediaPlayer(self), QAudioOutput(self)

        pl.setAudioOutput(out)
        pl.errorOccurred.connect(lambda _e, why: self._error(why))

        self.pair = (pl, out)

        return True

    def _note(self, ev: str, **kw) -> None:
        if self.log is not None:
            self.log(ev, **kw)

    def play(self, st: dict) -> bool:
        """Tune in. A live stream is always joined at now: a pause is a stop, play joins again."""
        if not st or not st.get("url") or not self._make():
            return False

        if self.starting is not None:
            self.starting()

        pl = self.pair[0]
        self.station, self.active, self.playing = dict(st), True, True
        self.title, self.song, self.paused_at = "", ("", ""), None
        self.started = self.song_at = time.monotonic()
        hls = bool(st.get("hls"))
        link = st["url"] if hls and not ffmpeg() else self.hub.wrap(st["url"], hls)     # without ffmpeg: Qt's own try
        self._tok = link.rsplit("/", 1)[-1]

        if self.own is not None:
            # a station may be the first sound here: the mixer has to hold its stream too
            self.own.mixer.set(self.own.volume)
            self.own.mixer.start()

        self._apply_level()
        pl.setSource(QUrl(link))
        pl.play()
        self._note("radio-play", station=st.get("name", "")[:60], hls=hls)
        self.changed.emit()
        return True

    def pause(self) -> None:
        if not self.playing:
            return

        self.playing, self.paused_at = False, time.monotonic()

        self.hub.stop()
        if self.pair is not None:
            self.pair[0].stop()
            self.pair[0].setSource(QUrl())

        self.changed.emit()

    def stop(self) -> None:
        """Off air: the window follows other players again."""
        if not self.active and not self.playing:
            return

        self.pause()

        self.active, self.station = False, None

        self._note("radio-stop")
        self.changed.emit()

    def toggle(self) -> None:
        if self.playing:
            self.pause()
        elif self.station is not None:
            self.play(self.station)

    def paused_for(self) -> float:
        return 0.0 if self.paused_at is None else time.monotonic() - self.paused_at

    def set_volume(self, v: float) -> None:
        if self.own is not None:
            self.own.tell("volume", v)          # its `levelled` comes back to _apply_level
            return

        self._volume = max(0.0, min(1.0, float(v)))

        self._apply_level()

    def command(self, name: str) -> bool:
        """PlayPause is taken; a station has no next or previous."""
        if name == "PlayPause":
            self.toggle()
            return True

        return False

    def _error(self, why: str) -> None:
        if not self.playing:
            return

        self._note("radio-error", why=str(why)[:120])

        name = (self.station or {}).get("name", "the station")

        self.pause()
        self.failed.emit(f"{name} could not be played")

    def _on_title(self, tok: str, title, why: str) -> None:
        if tok != self._tok or not self.playing:
            return

        if title is None:
            self._error(why)
            return

        if title == self.title:
            return

        self.title = title
        song = song_of(title, (self.station or {}).get("name", ""))

        if song != self.song:
            self.song, self.song_at = song, time.monotonic()

            self._note("radio-title", song=bool(song[0]))
            self.changed.emit()

    def reading(self) -> dict:
        st = self.station or {}
        now = time.monotonic()
        title, artist = self.song
        since = (self.paused_at or now) - (self.song_at if title else self.started)

        return {"tid": self.key(title, artist) if title else None,
                "status": "Playing" if self.playing else "Paused", "pos": max(0.0, since), "at": now,
                "held": False, "rate": 1.0, "volume": self.volume, "source": "radio", "who": APP,
                "meta": {"title": title or st.get("name", ""), "artist": artist, "artists": [],
                         "album": st.get("name", "") if title else "", "album_artist": "",
                         "art": st.get("art", ""), "length": 0.0, "path": "", "yt": "", "upload": "",
                         "url": st.get("url", ""), "radio": True, "station": st.get("name", "")}}
