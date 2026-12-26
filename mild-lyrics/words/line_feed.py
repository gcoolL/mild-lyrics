"""The sung line for status bars: the window serves it on a local socket, and
`--pipe` prints it, one line per change. Notes: docs/notes/mild-lyrics/words/line_feed.md."""

from __future__ import annotations

import getpass
import hashlib
import json
import sys
import time

TICK_MS = 100           # how often the line is looked at while somebody listens
RETRY = 2.0             # seconds between tries while no Mild Lyrics is running
CUT = 300               # a line is cut to this
MODES = ("text", "json")


def server_name() -> str:
    try:
        who = getpass.getuser()
    except Exception:                                # noqa: BLE001
        who = "me"

    return "mild-lyrics-line-" + hashlib.sha1(who.encode()).hexdigest()[:10]


def message(st: dict) -> dict:
    """What a listener is told, from the window's plugin_state."""
    on = bool(st.get("tid"))

    return {"line": str(st.get("line") or "")[:CUT] if on else "",
            "next": str(st.get("next") or "")[:CUT] if on else "",
            "title": str(st.get("shown_title") or st.get("title") or "")[:CUT] if on else "",
            "artist": str(st.get("shown_artist") or st.get("artist") or "")[:CUT] if on else "",
            "playing": bool(on and st.get("playing"))}


def shown(msg: dict, mode: str) -> str:
    """One printed line for a message: the bare line, or waybar's JSON."""
    if mode != "json":
        return msg.get("line", "") if msg.get("playing") else ""

    song = " — ".join(x for x in (msg.get("title", ""), msg.get("artist", "")) if x)
    cls = "none" if not song else "playing" if msg.get("playing") else "paused"

    return json.dumps({"text": msg.get("line", "") if msg.get("playing") else "",
                       "alt": cls, "class": cls,
                       "tooltip": "\n".join(x for x in (song, msg.get("next", "")) if x)},
                      ensure_ascii=False)


class Feed:
    """The window's end: every connected listener gets a JSON line when the message changes."""

    def __init__(self, view) -> None:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtNetwork import QLocalServer, QLocalSocket

        self.v = view
        self.socks: list = []
        self.last: dict | None = None
        self.server = QLocalServer(view)

        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.server.newConnection.connect(self._new)

        self.timer = QTimer(view, interval=TICK_MS, timeout=self.tick)
        name = server_name()
        probe = QLocalSocket()

        probe.connectToServer(name)
        if probe.waitForConnected(200):
            probe.abort()               # another window serves it
            return

        if not self.server.listen(name):
            QLocalServer.removeServer(name)         # left behind by a crash
            self.server.listen(name)

    def _new(self) -> None:
        while self.server.hasPendingConnections():
            s = self.server.nextPendingConnection()

            self.socks.append(s)                    # held here: its lambdas alone do not keep it
            s.disconnected.connect(lambda s=s: self._gone(s))
            self._send(s, self.now())

        self.timer.start()

    def _gone(self, s) -> None:
        if s in self.socks:
            self.socks.remove(s)

        s.deleteLater()
        if not self.socks:
            self.timer.stop()

            self.last = None

    def now(self) -> dict:
        try:
            return message(self.v.plugin_state())
        except Exception:                           # noqa: BLE001  a half-built window says nothing
            return message({})

    @staticmethod
    def _send(s, msg: dict) -> None:
        s.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        s.flush()

    def tick(self) -> None:
        msg = self.now()

        if msg == self.last:
            return

        self.last = msg

        for s in list(self.socks):
            self._send(s, msg)

    def close(self) -> None:
        self.timer.stop()
        for s in list(self.socks):
            s.abort()

        self.server.close()


def pipe(mode: str = "text", out=None, once: bool = False, name: str = "") -> int:
    """Print the line of a running Mild Lyrics as it changes; waits for one to start, and for
    it to come back. Ends when nobody reads the output any more."""
    from PyQt6.QtCore import QCoreApplication
    from PyQt6.QtNetwork import QLocalSocket

    out = out or sys.stdout
    app = QCoreApplication.instance() or QCoreApplication(sys.argv[:1])     # noqa: F841
    said = None

    def say(text: str) -> bool:
        nonlocal said
        if text == said:
            return True

        said = text

        try:
            out.write(text + "\n")
            out.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    while True:
        sock = QLocalSocket()

        sock.connectToServer(name or server_name())
        if not sock.waitForConnected(1000):
            if not say(shown({}, mode)) or once:
                return 0

            time.sleep(RETRY)
            continue

        buf = b""

        while sock.state() == QLocalSocket.LocalSocketState.ConnectedState:
            if not sock.waitForReadyRead(1000):
                continue

            buf += bytes(sock.readAll())

            *lines, buf = buf.split(b"\n")

            for raw in lines:
                try:
                    msg = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue

                if not isinstance(msg, dict) or not say(shown(msg, mode)):
                    return 0

                if once:
                    return 0

        if not say(shown({}, mode)):
            return 0


def main(argv: list[str]) -> int:
    i = argv.index("--pipe")
    mode = argv[i + 1] if i + 1 < len(argv) and argv[i + 1] in MODES else "text"

    try:
        return pipe(mode, once="--once" in argv)
    except KeyboardInterrupt:
        return 0
