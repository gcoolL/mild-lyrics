"""Casting Mild Lyrics' own player to a speaker or TV: DLNA/UPnP renderers (Sonos too) with nothing
but sockets, Chromecast through the optional pychromecast. Notes: docs/notes/mild-lyrics/online/cast.md."""

from __future__ import annotations

import html
import http.client
import http.server
import mimetypes
import os
import re
import secrets
import socket
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtMultimedia import QMediaPlayer

SSDP = ("239.255.255.250", 1900)
RENDERER = "urn:schemas-upnp-org:device:MediaRenderer:1"
AVT = "urn:schemas-upnp-org:service:AVTransport:1"
RC = "urn:schemas-upnp-org:service:RenderingControl:1"
SEARCH_FOR = 2.5        # s a search listens for answers
POLL_MS = 250           # how often the device is asked where it is
TIMEOUT = 4.0           # s a device gets to answer one request
CHUNK = 1 << 16
MIME = {".m4a": "audio/mp4", ".mp4": "audio/mp4", ".opus": "audio/ogg", ".ogg": "audio/ogg",
        ".flac": "audio/flac", ".mp3": "audio/mpeg", ".wav": "audio/wav", ".aac": "audio/aac",
        ".webm": "audio/webm"}

_log = [None]           # log(event, **fields): the player's follow.log, once it casts


def note(event: str, **kw) -> None:
    if _log[0] is not None:
        try:
            _log[0](event, **kw)
        except Exception:                                   # noqa: BLE001
            pass


def clock(secs: float) -> str:
    s = max(0, int(secs))

    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"


def seconds(text: str) -> float | None:
    """"0:03:25" or "0:03:25.500" as seconds; None for NOT_IMPLEMENTED and the like."""
    m = re.fullmatch(r"(\d+):(\d\d):(\d\d)(\.\d+)?", (text or "").strip())

    return None if not m else int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + float(m[4] or 0)


def lan_ip(toward: str) -> str:
    """This computer's address on the network `toward` is on (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    try:
        s.connect((toward, 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


FX_KEEP = 6             # rendered songs kept (a song cast again, a preset back and forth)


def fx_dir() -> str:
    from online.stream_relay import big_room

    d = os.path.join(big_room(), f"mild-lyrics-cast-{os.getuid() if hasattr(os, 'getuid') else 'me'}")

    os.makedirs(d, exist_ok=True)
    return d


def render_fx(src: str, state, rate: int = 48000) -> str:
    """`src` (a file or the loopback relay's link) through the enhancer's ffmpeg graph, as a FLAC
    a device can fetch and seek in like any file: 3-5 s for a 4-minute song (12-13, i7-1255U),
    on the cast worker. Cached by song and settings; the oldest dropped past FX_KEEP."""
    import hashlib
    import json
    import shutil
    import noconsole
    from sound import enhancer

    d = fx_dir()
    key = hashlib.sha1(json.dumps([src, state.to_dict(), rate], sort_keys=True).encode()).hexdigest()[:20]
    out = os.path.join(d, f"fx-{key}.flac")

    if os.path.exists(out):
        os.utime(out)
        return out

    extra, fc = enhancer.ffmpeg_graph(state, rate, d)
    tmp = f"{out}.{os.getpid()}-{threading.get_ident()}.part"     # two at once never share one

    try:
        r = noconsole.run([shutil.which("ffmpeg") or "ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, *extra,
                           "-filter_complex", fc, "-map", "[fx]", "-map_metadata", "-1", "-ar", str(rate),
                           "-c:a", "flac", "-compression_level", "1", "-f", "flac", tmp],
                          capture_output=True, timeout=600)

        if r.returncode != 0 or not os.path.exists(tmp):
            raise OSError("the enhancer's render failed: " + r.stderr.decode("utf-8", "replace")[-200:])

        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)

    old = sorted((f for f in os.listdir(d) if f.startswith("fx-") and f.endswith(".flac")),
                 key=lambda f: os.path.getmtime(os.path.join(d, f)))

    for f in old[:-FX_KEEP]:
        try:
            os.remove(os.path.join(d, f))
        except OSError:
            pass

    return out


class _Serve(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_a) -> None:
        pass

    def end_headers(self) -> None:
        """Said, as every answer ends its connection: a device that kept it for its next range
        asked on a dead one."""
        if not self.close_connection:
            self.send_header("Connection", "close")

        super().end_headers()

    def do_HEAD(self) -> None:
        self._serve(False)

    def do_GET(self) -> None:
        self._serve(True)

    def _serve(self, body: bool) -> None:
        src = self.server.sources.get(self.path.split("?")[0].rsplit("/", 1)[-1].split(".")[0])

        if src is None:
            self.send_error(404)
            return

        try:
            if src.startswith("http"):
                self._relay(src, body)
            else:
                self._file(src, body)
        except OSError:
            pass                                        # the device let go: a seek, a stop, another song

        self.close_connection = True

    def _file(self, path: str, body: bool) -> None:
        size = os.path.getsize(path)
        a, b = 0, size - 1
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")

        if m and (m[1] or m[2]):
            a = int(m[1]) if m[1] else max(0, size - int(m[2]))
            b = min(size - 1, int(m[2])) if m[1] and m[2] else b

            if a > b:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            self.send_response(206)
            self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
        else:
            self.send_response(200)

        self.send_header("Content-Type", MIME.get(os.path.splitext(path)[1].lower())
                         or mimetypes.guess_type(path)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(b - a + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.end_headers()
        if not body:
            return

        with open(path, "rb") as f:
            f.seek(a)

            left = b - a + 1

            while left > 0:
                chunk = f.read(min(CHUNK, left))

                if not chunk:
                    break

                self.wfile.write(chunk)
                left -= len(chunk)

    def _relay(self, url: str, body: bool) -> None:
        """From the loopback stream relay (which holds the real link) to the device, ranges and all."""
        u = urllib.parse.urlparse(url)
        c = http.client.HTTPConnection(u.hostname, u.port, timeout=30)

        try:
            c.request("GET" if body else "HEAD", u.path,
                      headers={"Range": self.headers["Range"]} if self.headers.get("Range") else {})

            r = c.getresponse()

            self.send_response(r.status)
            for h in ("Content-Type", "Content-Length", "Content-Range", "Last-Modified"):
                if r.getheader(h):
                    self.send_header(h, r.getheader(h))

            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            while body:
                chunk = r.read(CHUNK)

                if not chunk:
                    break

                self.wfile.write(chunk)
        finally:
            c.close()


class Lan:
    """An HTTP server on this computer's LAN address, up only while casting. A song is reachable
    only under an unguessable name made for it, and only the newest few are kept."""
    KEEP = 4

    def __init__(self, ip: str) -> None:
        self.ip = ip
        self.httpd = http.server.ThreadingHTTPServer((ip, 0), _Serve)
        self.httpd.daemon_threads = True
        self.httpd.sources = {}

        threading.Thread(target=self.httpd.serve_forever, name="cast-serve", daemon=True).start()

    def url_for(self, src: str) -> str:
        """The address the device fetches `src` from: a file path, or the loopback relay's link."""
        tok = secrets.token_urlsafe(18)
        self.httpd.sources[tok] = src

        while len(self.httpd.sources) > self.KEEP:
            self.httpd.sources.pop(next(iter(self.httpd.sources)))

        ext = os.path.splitext(src)[1].lower() if not src.startswith("http") else ""

        return f"http://{self.ip}:{self.httpd.server_address[1]}/c/{tok}{ext if ext in MIME else ''}"

    def close(self) -> None:
        self.httpd.sources.clear()
        threading.Thread(target=self.httpd.shutdown, daemon=True).start()
        self.httpd.server_close()


def ssdp_search(wait: float = SEARCH_FOR, target: tuple = SSDP) -> list[str]:
    """Description addresses of the media renderers that answer a search on the local network."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
           f"ST: {RENDERER}\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    found: list[str] = []

    try:
        s.settimeout(0.3)
        s.sendto(msg, target)

        until = time.monotonic() + wait

        while time.monotonic() < until:
            try:
                data, _addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break

            m = re.search(rb"(?im)^location:\s*(\S+)", data)

            if m and m[1].decode("ascii", "replace") not in found:
                found.append(m[1].decode("ascii", "replace"))
    except OSError:
        pass
    finally:
        s.close()

    return found


def _strip(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class Dlna:
    """One UPnP media renderer: its AVTransport and RenderingControl, asked over SOAP."""
    kind = "dlna"
    exact = False           # positions come in whole seconds

    def __init__(self, location: str) -> None:
        self.location = location

        with urllib.request.urlopen(location, timeout=TIMEOUT) as r:
            root = ET.fromstring(r.read())

        self.name, self.avt, self.rc = "", "", ""
        base = next((e.text for e in root.iter() if _strip(e.tag) == "URLBase" and e.text), location)

        for dev in root.iter():
            if _strip(dev.tag) != "device":
                continue

            kids = {_strip(c.tag): c for c in dev}

            if not self.name and "friendlyName" in kids:
                self.name = (kids["friendlyName"].text or "").strip()

            for svc in dev.iter():
                if _strip(svc.tag) != "service":
                    continue

                f = {_strip(c.tag): (c.text or "").strip() for c in svc}
                ctl = urllib.parse.urljoin(base, f.get("controlURL", ""))

                if f.get("serviceType", "").startswith(AVT[:-1]):
                    self.avt = self.avt or ctl
                elif f.get("serviceType", "").startswith(RC[:-1]):
                    self.rc = self.rc or ctl

        if not self.avt:
            raise ValueError("no AVTransport: not a renderer")

        self.host = urllib.parse.urlparse(location).hostname or ""
        self.name = self.name or self.host

    def _soap(self, url: str, service: str, action: str, args: dict) -> dict:
        body = "".join(f"<{k}>{html.escape(str(v))}</{k}>" for k, v in args.items())
        env = ('<?xml version="1.0" encoding="utf-8"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
               's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
               f'<u:{action} xmlns:u="{service}">{body}</u:{action}></s:Body></s:Envelope>').encode()
        req = urllib.request.Request(url, data=env, headers={
            "Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{service}#{action}"'})

        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            root = ET.fromstring(r.read())

        return {_strip(e.tag): (e.text or "") for e in root.iter() if len(e) == 0}

    def load(self, url: str, mime: str, title: str, artist: str, art: str) -> None:
        didl = ('<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
                'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/">'
                f'<item id="0" parentID="-1" restricted="1"><dc:title>{html.escape(title)}</dc:title>'
                f'<upnp:artist>{html.escape(artist)}</upnp:artist><dc:creator>{html.escape(artist)}</dc:creator>'
                + (f'<upnp:albumArtURI>{html.escape(art)}</upnp:albumArtURI>' if art.startswith("http") else "")
                + '<upnp:class>object.item.audioItem.musicTrack</upnp:class>'
                f'<res protocolInfo="http-get:*:{mime}:*">{html.escape(url)}</res></item></DIDL-Lite>')

        self._soap(self.avt, AVT, "SetAVTransportURI", {"InstanceID": 0, "CurrentURI": url, "CurrentURIMetaData": didl})
        self.play()

    def play(self) -> None:
        self._soap(self.avt, AVT, "Play", {"InstanceID": 0, "Speed": 1})

    def pause(self) -> None:
        self._soap(self.avt, AVT, "Pause", {"InstanceID": 0})

    def stop(self) -> None:
        self._soap(self.avt, AVT, "Stop", {"InstanceID": 0})

    def seek(self, secs: float) -> None:
        self._soap(self.avt, AVT, "Seek", {"InstanceID": 0, "Unit": "REL_TIME", "Target": clock(secs)})

    def volume(self, v: float) -> None:
        if self.rc:
            self._soap(self.rc, RC, "SetVolume", {"InstanceID": 0, "Channel": "Master",
                                                  "DesiredVolume": int(round(max(0.0, min(1.0, v)) * 100))})

    def poll(self) -> tuple[str, float | None, float]:
        """(state, position, length): state is playing, paused, loading, stopped; 0 length is unknown."""
        st = self._soap(self.avt, AVT, "GetTransportInfo", {"InstanceID": 0}).get("CurrentTransportState", "")
        got = self._soap(self.avt, AVT, "GetPositionInfo", {"InstanceID": 0})
        state = {"PLAYING": "playing", "PAUSED_PLAYBACK": "paused", "TRANSITIONING": "loading",
                 "STOPPED": "stopped", "NO_MEDIA_PRESENT": "stopped"}.get(st, "loading")

        return state, seconds(got.get("RelTime", "")), seconds(got.get("TrackDuration", "")) or 0.0

    def close(self) -> None:
        pass


def have_chromecast() -> bool:
    try:
        import pychromecast  # noqa: F401

        return True
    except Exception:                                       # noqa: BLE001
        return False


class Chromecast:
    """One Google Cast device, through pychromecast's own connection and media controller."""
    kind = "chromecast"
    exact = True

    def __init__(self, cc, browser=None) -> None:
        self.cc, self.browser = cc, browser
        self.name = getattr(cc, "name", None) or getattr(getattr(cc, "cast_info", None), "friendly_name", "Chromecast")
        self.host = str(getattr(getattr(cc, "cast_info", None), "host", "") or getattr(cc, "host", "") or "")

        cc.wait(timeout=TIMEOUT * 2)

        self.mc = cc.media_controller

    def load(self, url: str, mime: str, title: str, artist: str, art: str) -> None:
        meta = {"metadataType": 3, "title": title, "artist": artist}

        if art.startswith("http"):
            meta["images"] = [{"url": art}]

        self.mc.play_media(url, mime, title=title, thumb=art if art.startswith("http") else None, metadata=meta)
        self.mc.block_until_active(timeout=TIMEOUT * 2)

    def play(self) -> None:
        self.mc.play()

    def pause(self) -> None:
        self.mc.pause()

    def stop(self) -> None:
        self.mc.stop()

    def seek(self, secs: float) -> None:
        self.mc.seek(secs)

    def volume(self, v: float) -> None:
        self.cc.set_volume(max(0.0, min(1.0, v)))

    def poll(self) -> tuple[str, float | None, float]:
        s = self.mc.status
        state = {"PLAYING": "playing", "PAUSED": "paused", "BUFFERING": "loading"}.get(
            getattr(s, "player_state", ""), "stopped")

        if state == "stopped" and getattr(s, "idle_reason", None) not in ("FINISHED", "CANCELLED", "ERROR", "INTERRUPTED"):
            state = "loading" if getattr(s, "content_id", None) else "stopped"

        return state, getattr(s, "adjusted_current_time", None), float(getattr(s, "duration", 0) or 0)

    def close(self) -> None:
        try:
            self.cc.disconnect(timeout=2)
        except Exception:                                   # noqa: BLE001
            pass

        if self.browser is not None:
            try:
                self.browser.stop_discovery()
            except Exception:                               # noqa: BLE001
                pass


def find(wait: float = SEARCH_FOR) -> list:
    """Every cast target that answers: DLNA renderers, then Chromecasts when pychromecast is there.
    Blocking; call it off the GUI thread."""
    out: list = []

    for loc in ssdp_search(wait):
        try:
            out.append(Dlna(loc))
        except Exception as e:                              # noqa: BLE001
            note("cast-skip", why=repr(e)[:120])

    if have_chromecast():
        try:
            import pychromecast

            casts, browser = pychromecast.get_chromecasts(timeout=wait)

            for i, cc in enumerate(casts):
                try:
                    out.append(Chromecast(cc, browser if i == 0 else None))
                except Exception as e:                      # noqa: BLE001
                    note("cast-skip", why=repr(e)[:120])

            if not any(getattr(d, "browser", None) is browser for d in out):
                browser.stop_discovery()        # no device to end it with: it searched on for good
        except Exception as e:                              # noqa: BLE001
            note("cast-skip", why=repr(e)[:120])

    return out


class CastOut(QObject):
    """Stands where LocalPlayer's QAudioOutput does: volume goes to the device."""

    def __init__(self, session) -> None:
        super().__init__(session)

        self.s = session
        self._v = None

    def setVolume(self, v: float) -> None:                  # noqa: N802
        v = round(float(v), 2)

        if v != self._v:
            self._v = v

            self.s.ask("volume", v)

    def setDevice(self, _d) -> None:                        # noqa: N802
        pass

    def device(self):
        return None


class CastPlayer(QObject):
    """Stands where LocalPlayer's QMediaPlayer does: the calls and signals it uses, answered from
    the device. Every device call runs on one worker thread; a poll keeps the position."""

    mediaStatusChanged = pyqtSignal(object)
    playbackStateChanged = pyqtSignal(object)
    positionChanged = pyqtSignal(int)
    errorOccurred = pyqtSignal(object, str)
    _polled = pyqtSignal(object)

    def __init__(self, device, lan: Lan, meta=None, parent=None) -> None:
        super().__init__(parent)

        self.dev, self.lan = device, lan
        self.meta = meta or (lambda: ("", "", ""))          # () -> title, artist, cover of the current song
        self._src = QUrl()
        self._state = QMediaPlayer.PlaybackState.StoppedState
        self._status = QMediaPlayer.MediaStatus.NoMedia
        self._pos, self._at, self._len = 0.0, time.monotonic(), 0.0
        self._lead: float | None = None     # whole-second devices: the most (reported - elapsed) seen
        self._want_play = False
        self._loaded_at = 0.0
        self._seek_at = 0.0
        self._fails = 0
        self._jobs: list = []
        self._wake = threading.Event()
        self._closed = False
        self.fx = None                      # the Stereo Enhancer (enhancer.State, on) or None: rendered for the device

        self._polled.connect(self._took)
        threading.Thread(target=self._work, name="cast-device", daemon=True).start()

        self._timer = QTimer(self, interval=POLL_MS, timeout=lambda: self.ask("poll"))

        self._timer.start()

    def ask(self, what: str, *args) -> None:
        if what == "poll" and any(j[0] == "poll" for j in self._jobs):
            return

        self._jobs.append((what, args))
        self._wake.set()

    def _work(self) -> None:
        while not self._closed:
            self._wake.wait(1.0)
            self._wake.clear()
            while self._jobs and not self._closed:
                what, args = self._jobs.pop(0)

                try:
                    if what == "poll":
                        t = time.monotonic()
                        got = self.dev.poll()

                        self._polled.emit((got, (t + time.monotonic()) / 2))
                    elif what == "load_src":
                        self._load_src(*args)
                    else:
                        getattr(self.dev, what)(*args)

                        self._fails = 0
                except Exception as e:                      # noqa: BLE001
                    self._fails += 1
                    note("cast-error", what=what, err=repr(e)[:160], n=self._fails)
                    if what != "poll" or self._fails >= 12:
                        self._polled.emit((("error", None, 0.0), time.monotonic(), f"{what}: {e}"))

    def setAudioOutput(self, _o) -> None:                   # noqa: N802
        pass

    def setPlaybackRate(self, _r) -> None:                  # noqa: N802
        pass

    def hasAudio(self) -> bool:                             # noqa: N802
        return True

    def source(self) -> QUrl:
        return self._src

    def setSource(self, url: QUrl) -> None:                 # noqa: N802
        self._src = url
        self._pos, self._at, self._len, self._lead = 0.0, time.monotonic(), 0.0, None

        if url.isEmpty():
            self._set(QMediaPlayer.MediaStatus.NoMedia, QMediaPlayer.PlaybackState.StoppedState)
            return

        self._want_play = False

        self._set(QMediaPlayer.MediaStatus.LoadingMedia, None)

    def play(self) -> None:
        if self._src.isEmpty():
            return

        if self._status == QMediaPlayer.MediaStatus.LoadingMedia and not self._want_play:
            self._want_play = True
            src = self._src.toLocalFile() if self._src.isLocalFile() else self._src.toString()
            ext = os.path.splitext(src)[1].lower() if self._src.isLocalFile() else ""
            title, artist, art = self.meta()
            self._loaded_at = time.monotonic()

            if self.fx is not None:
                self.ask("load_src", src, title, artist, art, 0.0)
            else:
                self.ask("load", self.lan.url_for(src), MIME.get(ext, "audio/mp4"), title, artist, art)
        else:
            self.ask("play")

        self._at = time.monotonic()

        self._set(None, QMediaPlayer.PlaybackState.PlayingState)

    def set_fx(self, state) -> None:
        """The enhancer on (a State) or off (None). Mid-song the song is rendered again and loaded
        where it is; a drag's run of changes makes one render, of the last."""
        import copy

        self.fx = copy.deepcopy(state) if state is not None and state.on else None

        if not self._want_play or self._src.isEmpty():
            return

        if any(j[0] == "load_src" for j in self._jobs):
            return                          # the waiting one reads self.fx when it runs

        src = self._src.toLocalFile() if self._src.isLocalFile() else self._src.toString()
        title, artist, art = self.meta()

        self.ask("load_src", src, title, artist, art, None)

    def _load_src(self, src: str, title: str, artist: str, art: str, at) -> None:
        """On the worker: the song as it is to be heard (rendered when the enhancer is on), loaded;
        `at` None: where it has got to now (a change mid-song), the render's time included."""
        fx = self.fx

        if fx is not None:
            made = render_fx(src, fx)

            if self._closed or any(j[0] in ("load", "load_src") and j[1][:1] != (src,) for j in self._jobs):
                return                      # casting ended, or another song was started, meanwhile

            url, mime = self.lan.url_for(made), "audio/flac"
        else:
            ext = os.path.splitext(src)[1].lower() if not src.startswith("http") else ""
            url, mime = self.lan.url_for(src), MIME.get(ext, "audio/mp4")

        if at is None:
            at = self.position() / 1000.0

        self._loaded_at = time.monotonic()

        self.dev.load(url, mime, title, artist, art)
        if at > 1.0:
            until = time.monotonic() + 6.0  # a device seeks once it plays the new link

            while time.monotonic() < until and not self._closed:
                if self.dev.poll()[0] == "playing":
                    break

                time.sleep(0.2)

            self.dev.seek(at)

            self._seek_at = time.monotonic()

        if self._state == QMediaPlayer.PlaybackState.PausedState:
            self.dev.pause()

    def pause(self) -> None:
        self._pos, self._at = self.position() / 1000.0, time.monotonic()

        self.ask("pause")
        self._set(None, QMediaPlayer.PlaybackState.PausedState)

    def stop(self) -> None:
        self.ask("stop")

        self._pos = 0.0

        self._set(None, QMediaPlayer.PlaybackState.StoppedState)

    def setPosition(self, ms: int) -> None:                 # noqa: N802
        self._pos, self._at, self._lead = ms / 1000.0, time.monotonic(), None
        self._seek_at = self._at

        self.ask("seek", ms / 1000.0)
        self.positionChanged.emit(int(ms))

    def position(self) -> int:
        going = (self._state == QMediaPlayer.PlaybackState.PlayingState
                 and self._status in (QMediaPlayer.MediaStatus.BufferedMedia, QMediaPlayer.MediaStatus.LoadedMedia))
        pos = self._pos + (time.monotonic() - self._at if going else 0.0)

        return int(max(0.0, min(pos, self._len) if self._len else pos) * 1000)

    def duration(self) -> int:
        return int(self._len * 1000)

    def playbackState(self):                                # noqa: N802
        return self._state

    def mediaStatus(self):                                  # noqa: N802
        return self._status

    def close(self) -> None:
        """The device is told to stop on a thread: one that is gone takes TIMEOUT s to say nothing.
        Not a daemon: a quit waits for it, or the device would play on."""
        self._timer.stop()

        self._closed = True

        self._wake.set()
        threading.Thread(target=self._end, name="cast-end").start()

    def _end(self) -> None:
        for last in (self.dev.stop, self.lan.close, self.dev.close):
            try:
                last()
            except Exception:                               # noqa: BLE001
                pass

    def _set(self, status, state) -> None:
        if status is not None and status != self._status:
            self._status = status

            self.mediaStatusChanged.emit(status)

        if state is not None and state != self._state:
            self._state = state

            # Not playing, only the device's own remote can change anything: a look a second.
            self._timer.setInterval(POLL_MS if state == QMediaPlayer.PlaybackState.PlayingState else 4 * POLL_MS)
            self.playbackStateChanged.emit(state)

    def _took(self, got) -> None:
        (state, pos, length), at = got[0], got[1]
        S, P = QMediaPlayer.MediaStatus, QMediaPlayer.PlaybackState

        if state == "error":
            self.errorOccurred.emit(QMediaPlayer.Error.ResourceError,
                                    got[2] if len(got) > 2 else "the device did not answer")
            return

        if self._src.isEmpty() or not self._want_play:
            return

        if length:
            self._len = length

        fresh = at - self._loaded_at < 6.0                  # the last song's "stopped" is not this one's end

        if state in ("playing", "paused") and pos is not None and at - self._seek_at > 1.0:
            if self.dev.exact or state == "paused":
                self._pos, self._at = pos, at
            else:
                # Whole seconds: the true place is within a second above what is reported, so the
                # largest (reported - elapsed) seen since the last seek is the closest floor.
                lead = pos - at

                if self._lead is None or lead > self._lead or self._lead - lead > 1.5:
                    self._lead = lead

                self._pos, self._at = self._lead + at + 0.5 * POLL_MS / 1000.0, at

            self.positionChanged.emit(self.position())

        if state == "playing":
            self._set(S.BufferedMedia, P.PlayingState)
        elif state == "paused":
            self._set(S.BufferedMedia, P.PausedState if self._state != P.StoppedState else None)
        elif state == "loading":
            if self._status != S.LoadingMedia and self._status != S.BufferedMedia:
                self._set(S.LoadingMedia, None)
        elif state == "stopped" and not fresh and self._status == S.BufferedMedia \
                and self._state == P.PlayingState:
            here = self.position() / 1000.0

            if self._len and here < self._len - 4.0:
                # stopped part-way, from the device's own remote: a pause here, not the song's end
                self._pos, self._at = here, at

                self._set(None, P.PausedState)
                return

            if self._len:
                self._pos, self._at = self._len, at

            self._set(S.EndOfMedia, P.StoppedState)
