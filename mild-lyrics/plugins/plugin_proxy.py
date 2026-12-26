"""A plugin's only way to the network: an HTTPS CONNECT proxy on 127.0.0.1 that
lets it through to the sites its plugin.json lists, port 443 only. A plugin
with the home_servers permission, while the person has its Home servers switch
on, may also reach addresses on the home network (any port, and plain http
forwarded as a proxy does): what any other device there could reach, never
this machine's own loopback."""

from __future__ import annotations

import base64
import ipaddress
import secrets
import select
import socket
import socketserver
import sys
import threading
import urllib.parse

HEAD_MAX = 8192
IDLE_S = 120.0
REFUSALS = 50               # different refusals logged for one plugin, at most: it picks the names in them

_lock = threading.Lock()
_who: dict = {}             # token -> (plugin id, (site patterns...), on_refusal, home())
_server = None


def _log(*bits) -> None:
    print("[plugin proxy]", *bits, file=sys.stderr, flush=True)


def allowed(host: str, patterns) -> bool:
    """host against 'example.com' (it alone) or '*.example.com' (its subdomains)."""
    host = host.lower().rstrip(".")

    for p in patterns:
        p = p.lower().rstrip(".")

        if p.startswith("*."):
            if host.endswith(p[1:]) and host != p[2:]:
                return True
        elif host == p:
            return True

    return False


def public(addr: str) -> bool:
    ip = ipaddress.ip_address(addr.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip

    # is_global leaves out 100.64/10 as well: an overlay network's machines are not the internet
    return ip.is_global and not (ip.is_loopback or ip.is_link_local or ip.is_multicast
                                 or ip.is_reserved or ip.is_unspecified)


def _named(host: str) -> str:
    """A host as a refusal says it: a bare address is not written anywhere."""
    try:
        ipaddress.ip_address(host.split("%")[0])
    except ValueError:
        return host

    return "a bare address"


_CGNAT = ipaddress.ip_network("100.64.0.0/10")      # Tailscale and other overlay networks


def home_addr(addr: str) -> bool:
    """An address on the home network: private (or 100.64/10), but not this machine's
    loopback, link-local (cloud metadata lives there) or multicast."""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False

    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped

    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return False

    return ip.is_private or (ip.version == 4 and ip in _CGNAT)


def home_only(host: str, port: int) -> list:
    """getaddrinfo's answers for host when every one is on the home network, else []."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError, ValueError):
        return []

    return infos if infos and all(home_addr(i[4][0]) for i in infos) else []


HOP = {"proxy-authorization", "proxy-connection", "connection", "keep-alive"}


class _Handler(socketserver.BaseRequestHandler):
    def _say(self, code: int, text: str) -> None:
        body = text.encode()

        self.request.sendall(f"HTTP/1.1 {code} {text}\r\nContent-Length: {len(body)}\r\n"
                             f"Connection: close\r\n\r\n".encode() + body)

    def handle(self) -> None:
        conn = self.request

        conn.settimeout(10)

        head = b""

        while b"\r\n\r\n" not in head:
            chunk = conn.recv(4096)

            if not chunk or len(head) > HEAD_MAX:
                return

            head += chunk

        head, _, rest = head.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        parts = lines[0].split()

        with _lock:
            who = _who.get(self._token(lines[1:]))

        if who is None:
            self._say(407, "Proxy Authentication Required")
            return

        pid, patterns, refused, home = who

        if len(parts) >= 2 and parts[0].upper() != "CONNECT" and parts[1].lower().startswith("http://") \
                and home():
            self._plain(parts, lines[1:], rest, refused)
            return

        if len(parts) < 2 or parts[0].upper() != "CONNECT":
            self._say(405, "Only HTTPS")
            return

        host, _, port = parts[1].rpartition(":")
        host = host.strip("[]")

        if not (port == "443" and allowed(host, patterns)) and home() and port.isdigit() \
                and 0 < int(port) < 65536:
            addrs = home_only(host, int(port))

            if not addrs:
                refused(f"{_named(host)}:{port} is not a listed site, nor on the home network")
                self._say(403, "Forbidden")
                return

            self._tunnel(addrs, rest)
            return

        if port != "443" or not allowed(host, patterns):
            refused(f"{_named(host)}:{port} is not one of the sites it lists")
            self._say(403, "Forbidden")
            return

        try:
            infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            self._say(502, "Bad Gateway")
            return

        addrs = [i for i in infos if public(i[4][0])]

        if not addrs or len(addrs) < len(infos):
            refused(f"{_named(host)} resolves to this machine or the local network")
            self._say(403, "Forbidden")
            return

        self._tunnel(addrs, rest)

    @staticmethod
    def _token(headers: list) -> str:
        token = ""

        for line in headers:
            name, _, value = line.partition(":")

            if name.strip().lower() == "proxy-authorization":
                kind, _, cred = value.strip().partition(" ")

                if kind.lower() == "basic":
                    try:
                        token = base64.b64decode(cred).decode().partition(":")[2]
                    except ValueError:
                        token = ""

        return token

    def _reach(self, addrs: list) -> socket.socket | None:
        """A connection to the first of `addrs` (never a name again: no second lookup to rebind)."""
        try:
            return socket.create_connection(addrs[0][4][:2], timeout=10)
        except OSError:
            self._say(502, "Bad Gateway")
            return None

    def _tunnel(self, addrs: list, rest: bytes) -> None:
        """CONNECT granted: bytes both ways, starting with `rest`, sent before it was answered."""
        up = self._reach(addrs)

        if up is None:
            return

        with up:
            self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")

            if rest:
                up.sendall(rest)

            self._pipe(self.request, up)

    def _plain(self, parts: list, headers: list, rest: bytes, refused) -> None:
        """A plain-http request to a home server, forwarded: the request line made origin-form,
        the proxy's own headers left out, one request per connection."""
        try:
            u = urllib.parse.urlsplit(parts[1])
            host, port = u.hostname or "", u.port or 80
        except ValueError:
            self._say(400, "Bad Request")
            return

        if not host or "@" in u.netloc or "\\" in parts[1]:
            self._say(400, "Bad Request")
            return

        addrs = home_only(host, port)

        if not addrs:
            refused(f"http://{_named(host)}:{port} is not on the home network")
            self._say(403, "Forbidden")
            return

        path = (u.path or "/") + (f"?{u.query}" if u.query else "")
        version = parts[2] if len(parts) > 2 else "HTTP/1.1"
        keep = [h for h in headers if h.partition(":")[0].strip().lower() not in HOP]
        req = f"{parts[0]} {path} {version}\r\n" + "".join(h + "\r\n" for h in keep) + "Connection: close\r\n\r\n"
        up = self._reach(addrs)

        if up is None:
            return

        with up:
            try:
                up.sendall(req.encode("latin-1") + rest)
            except UnicodeError:
                return

            self._pipe(self.request, up)

    @staticmethod
    def _pipe(a: socket.socket, b: socket.socket) -> None:
        a.settimeout(None)
        b.settimeout(None)
        try:
            while True:
                ready, _, _ = select.select([a, b], [], [], IDLE_S)

                if not ready:
                    return

                for s in ready:
                    data = s.recv(65536)

                    if not data:
                        return

                    (b if s is a else a).sendall(data)
        except OSError:
            return


class _Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def handle_error(self, request, client_address) -> None:
        """A connection that ended early says nothing; anything else is a fault of ours."""
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


def port() -> int:
    """Start the proxy if it is not running; its port."""
    global _server
    with _lock:
        if _server is None:
            _server = _Server(("127.0.0.1", 0), _Handler)

            threading.Thread(target=_server.serve_forever, daemon=True,
                             name="plugin-proxy").start()

        return _server.server_address[1]


def admit(pid: str, patterns, on_refusal=None, home=None) -> str:
    """A fresh token for a plugin starting; its HTTPS_PROXY URL. home(): whether it may
    reach the home network right now (asked at each connection: the switch is live)."""
    token = secrets.token_urlsafe(24)
    said: set = set()

    def refused(why: str) -> None:
        if why not in said and len(said) < REFUSALS:
            said.add(why)
            _log(pid, "refused:", why)
            if on_refusal:
                on_refusal(why)

    with _lock:
        _who[token] = (pid, tuple(patterns), refused, home or (lambda: False))

    return f"http://{pid}:{token}@127.0.0.1:{port()}"


def forget(url: str) -> None:
    token = url.split("@", 1)[0].rsplit(":", 1)[-1]

    with _lock:
        _who.pop(token, None)
