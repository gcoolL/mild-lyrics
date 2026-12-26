"""LiveLink: the socket the TTML Editor speaks to the player on."""

from __future__ import annotations

import json
import os

from PyQt6.QtCore import pyqtSignal, QObject, QTimer
from PyQt6.QtWidgets import QApplication

import lyric_doc as SL
import lyric_sources as LS
from .event_log import follow_log
from .tuning import mono, SAY_DRIFT, SAY_EVERY

LINK_PORT = int(os.environ.get("MILD_LYRICS_LINK_PORT", "8778") or 0)
PULSE_MS = 50
LISTEN_AGAIN_MS = 2000      # a port another window holds is asked for again this often


def _player_row(v, now: float, pos: float) -> dict:
    """The player as the editor is told it, asked for (cmd:state) or not. Always with
    own_player_state's "mine": without it the editor goes by Spotify's clock."""
    track, base = float(v.track_offset()), float(v.offset)

    return {"ok": True, "tid": v.clock.tid or "", "status": v.clock.status,
            "title": str(v.clock.meta.get("title") or ""),
            "artist": str(v.clock.meta.get("artist") or ""),
            "length": float(v.clock.meta.get("length") or 0.0),
            "pos": pos, "at": now, "held": bool(getattr(v.clock, "held", False)),
            "offset": track, "base": base, "track": round(track - base, 4),
            "hush": v.hushes(), "live": v.live_shown(), "volume": v.spotify_volume(),
            "who": str(getattr(getattr(v.clock, "io", None), "app", "") or ""),
            **v.own_player_state()}


class LiveLink(QObject):
    """A loopback socket the TTML editor talks to, so a file being timed shows
    on the real player without saving; `state` carries the player's
    offset-applied clock."""

    clear = pyqtSignal()
    seek = pyqtSignal(float)
    follow = pyqtSignal(float, bool, float, float, bool, str)
    let_go = pyqtSignal()

    def __init__(self, view) -> None:
        super().__init__(view)

        self.view = view
        self.server = None
        self.error = ""
        self._again = None
        self._pulse = None
        self._was = None

        if not LINK_PORT:
            return

        app = QApplication.instance()

        if app is not None:
            app.aboutToQuit.connect(self.close)

        self._again = QTimer(self, interval=LISTEN_AGAIN_MS)

        self._again.timeout.connect(self._listen)
        self._listen()

    def _listen(self) -> None:
        """Take the port, or ask again until it is free: a Mild Lyrics still closing as this one
        started, or a second window, has it, and tried once the editor never reached this one."""
        from PyQt6.QtNetwork import QHostAddress, QTcpServer

        server = QTcpServer(self)

        if not server.listen(QHostAddress("127.0.0.1"), LINK_PORT):
            if not self.error:
                follow_log("player", "link-port-held", port=LINK_PORT, err=server.errorString())

            self.error = server.errorString()

            server.deleteLater()
            self._again.start()
            return

        if self.error:
            follow_log("player", "link-port-free", port=LINK_PORT)

        self.error = ""
        self.server = server

        self._again.stop()
        server.newConnection.connect(self._accept)

    def close(self) -> None:
        """Stop listening. Safe to call twice."""
        if self._again is not None:
            self._again.stop()

        if self.server is not None:
            self.server.close()

            self.server = None

    def _accept(self) -> None:
        """Take the editor's connection and hold it in `_conns` (a Qt-made
        socket held only by its own lambdas is lost to the next gc)."""
        conns = self._connections()

        while self.server and self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            conns[sock] = b""

            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: self._closed(s))
            sock.disconnected.connect(self._maybe_let_go)
            sock.disconnected.connect(sock.deleteLater)

        self._watch()

    def _connections(self) -> dict:
        got = getattr(self, "_conns", None)

        if got is None:
            got = self._conns = {}

        return got

    def _closed(self, sock) -> None:
        self._connections().pop(sock, None)
        self._discord_held().discard(sock)

    def _discord_held(self) -> set:
        got = getattr(self, "_discord", None)

        if got is None:
            got = self._discord = set()

        return got

    def editor_discord(self) -> bool:
        """Whether an open TTML Editor is showing its own Discord card, which
        this window's then gives way to (cmd:discord)."""
        return any(s.state() == s.SocketState.ConnectedState
                   for s in self._discord_held())

    def tell_editor(self, msg: dict) -> bool:
        """Send the editor something it did not ask for: a seek or a pause
        made in this window, for the file it is timing against. Rows with an
        "ev" and no "ok", so an editor that does not know them passes them
        by. Whether any editor was there to be told."""
        if self.server is None:
            return False

        line = (json.dumps(msg) + "\n").encode("utf-8")
        told = False

        for sock in list(self._connections()):
            try:
                if sock.state() == sock.SocketState.ConnectedState:
                    sock.write(line)

                    told = True
            except Exception:                           # noqa: BLE001
                pass

        return told

    def _live_socks(self) -> list:
        """The editor connections still up, from `_conns` (every one passes _accept).
        findChildren wrapped every child in Python to find them: ~3.5ms, and
        _maybe_announce asked every 50ms for the whole session (2026-12-05)."""
        conns = self._connections()
        live = []

        for sock in list(conns):
            try:
                if sock.state() == sock.SocketState.ConnectedState:
                    live.append(sock)
            except RuntimeError:                         # its C++ side is already gone
                conns.pop(sock, None)

        return live

    def _maybe_let_go(self) -> None:
        if not self._live_socks():
            follow_log("player", "socket-gone-let-go")

            self.view._rev_auto_editor = False

            self.let_go.emit()
            self.view.editor_closed()

    # ---------------------------------------------------------------- jumps
    def _watch(self) -> None:
        """Tell the editor when the song moves, at once, and say something every
        SAY_EVERY anyway, for as long as one is connected."""
        if self._pulse is None:
            self._pulse = QTimer(self, interval=PULSE_MS)

            self._pulse.timeout.connect(self._maybe_announce)

        if not self._pulse.isActive():
            self._was = None

            self._pulse.start()

    timed = False       # an editor is connected: our clock is what it times against

    def _maybe_announce(self) -> None:
        if self.server is None:
            return

        socks, v = self._live_socks(), self.view

        if bool(socks) != self.timed:
            self.timed = bool(socks)
            v.pump.every = v.sample_every()

        if not socks:
            self._was = None

            self._pulse.stop()      # the next to connect starts it again
            return

        now = mono()
        pos = float(v.position(now))        # "at" below: the one moment both are for
        # (held: the editor stands still with it, so the moment it ends is said at once)
        held = bool(getattr(v.clock, "held", False))
        state = (v.clock.tid, v.clock.status, held)

        if self._was is not None:
            was_pos, was_at, was_state = self._was
            drift = pos - (was_pos + (now - was_at
                                      if was_state[1] == "Playing" else 0.0))
            moved = (abs(drift) > SAY_DRIFT or state != was_state
                     or now - was_at >= SAY_EVERY)
        else:
            moved = True

        if not moved:
            return

        self._was = (pos, now, state)
        msg = _player_row(v, now, pos)
        line = (json.dumps(msg) + "\n").encode("utf-8")

        for sock in socks:
            try:
                sock.write(line)
            except Exception:
                pass

    def _read(self, sock) -> None:
        """Whole lines only, decoded once whole (bytes buffered)."""
        held = self._connections()
        new = bytes(sock.readAll())
        buf = held.get(sock, b"") + new

        follow_log("player", "sock-read", bytes=len(new), held=len(buf),
                   lines=buf.count(b"\n"), sock=id(sock))
        while b"\n" in buf:
            row, buf = buf.split(b"\n", 1)
            text = row.decode("utf-8", "replace").strip()

            if text and not self._handle(sock, text):
                sock.abort()        # no editor: a web page's request reaches this port too
                return

        if sock in held:
            held[sock] = buf

    def _handle(self, sock, row: str) -> bool:
        """Do what one line asks and answer it. False where it is no JSON object, which
        everything the editor sends is."""
        try:
            msg = json.loads(row)
        except ValueError:
            return False

        if not isinstance(msg, dict):
            return False

        cmd = str(msg.get("cmd") or "")

        if cmd not in ("state", "doc", "source_doc"):
            follow_log("player", "recv", cmd=cmd,
                       **{k: v for k, v in msg.items()
                          if k not in ("cmd", "ttml")},
                       ttml_len=len(str(msg.get("ttml") or "")) or None)

        if cmd in self.COMMANDS:
            out = getattr(self, f"_do_{cmd}")(msg, sock) or {"ok": True}
        else:
            out = {"ok": False, "why": f"unknown command {cmd!r}"}

        try:
            sock.write((json.dumps(out) + "\n").encode("utf-8"))
        except Exception:                               # noqa: BLE001
            pass

        return True

    # Each answers with what to say back, None for a plain "ok".
    COMMANDS = ("state", "ttml", "doc", "source_doc", "follow", "volume", "clear", "discord",
                "seek", "control")

    def _do_state(self, msg: dict, _sock) -> dict:
        v, now = self.view, mono()

        if msg.get("sought") is not None:           # the editor just sent Spotify there itself
            try:
                v.clock.sought(float(msg["sought"]), float(msg.get("at") or 0.0),
                               str(msg.get("tid") or ""))
            except (TypeError, ValueError):
                pass

        return _player_row(v, now, float(v.position(now)))

    def _do_ttml(self, msg: dict, _sock) -> dict | None:
        want, playing = str(msg.get("tid") or ""), self.view.clock.tid

        if want and playing and want != playing:
            return {"ok": False, "why": "a different song is playing"}

        # Read off the window's thread; a document that cannot be read comes back to the
        # editor as "push-failed".
        self.view.show_live_lyric_soon(str(msg.get("ttml") or ""),
                                       str(msg.get("name") or "the editor"))

        return None

    def _do_doc(self, _msg: dict, _sock) -> dict:
        """The lyrics on screen, as a TTML."""
        return self._hand_over(self.view.body, self.view.live_shown())

    def _do_source_doc(self, _msg: dict, _sock) -> dict:
        """The song's own lyrics, also while the editor's are the ones on screen."""
        if not self.view.live_shown():
            return self._hand_over(self.view.body, False)

        own = getattr(self.view, "own_body", None)

        if not own:
            return {"ok": False, "why": "this song's own lyrics are not loaded — the editor's are"}

        return self._hand_over(own, False)

    def _hand_over(self, body, live: bool) -> dict:
        v = self.view

        if not body:
            return {"ok": False, "why": "the player has no lyrics loaded"}

        if LS.spicy_made(body):
            return {"ok": False, "spicy": True,
                    "why": "it came from Spicy Lyrics, which is not handed to the editor"}

        try:
            return {"ok": True, "ttml": SL.render(body, "ttml"),
                    "source": str(getattr(v, "source", "") or ""),
                    "live": live,
                    "from": str(getattr(v, "dropped_from", "") or ""),
                    "tid": v.clock.tid or "",
                    "title": str(v.clock.meta.get("title") or ""),
                    "artist": str(v.clock.meta.get("artist") or "")}
        except Exception as exc:                        # noqa: BLE001
            return {"ok": False, "why": f"could not render it — {type(exc).__name__}"}

    def _do_follow(self, msg: dict, _sock) -> dict | None:
        if msg.get("stop"):
            self.let_go.emit()
            return None

        try:
            self.follow.emit(float(msg.get("pos") or 0.0), bool(msg.get("playing")),
                             float(msg.get("rate") or 1.0), float(msg.get("at") or 0.0),
                             bool(msg.get("held")), str(msg.get("tid") or ""))
        except (TypeError, ValueError):
            return {"ok": False, "why": "not a position"}

        return None

    def _do_volume(self, msg: dict, _sock) -> dict | None:
        try:
            self.view.volume_from_editor(float(msg.get("volume")))
        except (TypeError, ValueError):
            return {"ok": False, "why": "not a volume"}

        return None

    def _do_clear(self, _msg: dict, _sock) -> None:
        self.clear.emit()

    def _do_discord(self, msg: dict, sock) -> None:
        held = self._discord_held()

        (held.add if msg.get("on") else held.discard)(sock)

    def _do_seek(self, msg: dict, _sock) -> dict | None:
        try:
            self.seek.emit(float(msg.get("pos")) + self.view.track_offset())
        except (TypeError, ValueError):
            return {"ok": False, "why": "no position"}

        return None

    def _do_control(self, msg: dict, _sock) -> dict | None:
        """The editor following Mild Lyrics' own player."""
        name = str(msg.get("name") or "")

        if name not in ("PlayPause", "Next", "Previous"):
            return {"ok": False, "why": f"unknown control {name!r}"}

        self.view.player_do(name)
        return None
