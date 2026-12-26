"""The UDP socket, its addresses, STUN and the punching packets."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import ipaddress
import os
import struct

from PyQt6.QtCore import pyqtSignal, QObject
from PyQt6.QtNetwork import QAbstractSocket, QHostAddress, QNetworkInterface, QUdpSocket

from .tuning import ed25519, MAX_CANDS, NameOID, PUNCH, SNI, STUN_MAGIC, x509


# ------------------------------------------------------------------- STUN
def stun_request() -> tuple[bytes, bytes]:
    tx = os.urandom(12)

    return tx, struct.pack("!HHI12s", 0x0001, 0, STUN_MAGIC, tx)


def stun_parse(data: bytes, tx: bytes) -> tuple[str, int] | None:
    """The address a STUN server saw us at, from its answer to `tx`. Every
    length is checked before it is used; anything off is None."""
    if not 20 <= len(data) <= 1500:
        return None

    kind, length, magic, got = struct.unpack("!HHI12s", data[:20])

    if kind != 0x0101 or magic != STUN_MAGIC or got != tx \
            or length % 4 or 20 + length > len(data):
        return None

    found = {}
    off, end = 20, 20 + length

    while off + 4 <= end:
        at, alen = struct.unpack("!HH", data[off:off + 4])
        val = data[off + 4:off + 4 + alen]

        if len(val) != alen:
            return None

        if at in (0x0001, 0x0020) and alen >= 4:
            fam, port = val[1], struct.unpack("!H", val[2:4])[0]
            raw = val[4:]

            if at == 0x0020:
                port ^= STUN_MAGIC >> 16

                mask = struct.pack("!I", STUN_MAGIC) + (tx if fam == 2 else b"")
                raw = bytes(a ^ b for a, b in zip(raw, mask))

            if fam == 1 and len(raw) == 4:
                found[at] = (str(ipaddress.IPv4Address(raw)), port)
            elif fam == 2 and len(raw) == 16:
                found[at] = (str(ipaddress.IPv6Address(raw)), port)

        off += 4 + alen + (-alen % 4)

    return found.get(0x0020) or found.get(0x0001)


def _punch(role: bytes, iid: bytes, token: bytes) -> bytes:
    nonce = os.urandom(8)
    mac = hmac.new(token, b"punch" + role + iid + nonce, hashlib.sha256).digest()[:16]

    return PUNCH + role + iid + nonce + mac


def _punch_ok(data: bytes, role: bytes, iid: bytes, token: bytes) -> bool:
    if len(data) != 37 or data[4:5] != role or data[5:13] != iid:
        return False

    want = hmac.new(token, b"punch" + role + iid + data[13:21],
                    hashlib.sha256).digest()[:16]

    return hmac.compare_digest(want, data[21:37])


# ------------------------------------------------------------- certificate
def make_cert():
    """A certificate for this session only: made now, thrown away at the end,
    pinned by the joiner as the one certificate it will accept."""
    key = ed25519.Ed25519PrivateKey.generate()
    now = datetime.datetime.now(datetime.timezone.utc)
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, SNI)])
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(hours=1))
            .not_valid_after(now + datetime.timedelta(days=2))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(SNI)]),
                           critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None),
                           critical=True)
            .sign(key, None))

    return key, cert


# ------------------------------------------------------------------- port
def _addr(qaddr: QHostAddress) -> str:
    text = qaddr.toString().split("%")[0]

    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text

    if ip.version == 6 and ip.ipv4_mapped:
        return str(ip.ipv4_mapped)

    return str(ip)


class UdpPort(QObject):
    """One UDP socket, for STUN, punching and QUIC alike — it has to be the
    same one, because the router's opening is for this port and no other."""

    got = pyqtSignal(bytes, object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        self.sock = QUdpSocket(self)
        self.v6 = self.sock.bind(QHostAddress(QHostAddress.SpecialAddress.Any), 0)

        if not self.v6:
            # No IPv6 on this machine at all: IPv4 alone, measured, not assumed.
            self.sock = QUdpSocket(self)

            if not self.sock.bind(QHostAddress(QHostAddress.SpecialAddress.AnyIPv4), 0):
                raise OSError(self.sock.errorString())

        # Room for a burst: the default is about two hundred datagrams on
        # Linux, however small each one is.
        self.sock.setSocketOption(
            QAbstractSocket.SocketOption.ReceiveBufferSizeSocketOption, 1 << 20)
        self.sock.readyRead.connect(self._read)

    def port(self) -> int:
        return int(self.sock.localPort())

    def _read(self) -> None:
        # Bound, checked every time round: a datagram can end the session,
        # and the session ending closes this socket mid-loop.
        while self.sock.state() == QAbstractSocket.SocketState.BoundState \
                and self.sock.hasPendingDatagrams():
            dg = self.sock.receiveDatagram(65536)

            if not dg.isValid():
                continue

            self.got.emit(bytes(dg.data()), (_addr(dg.senderAddress()),
                                             int(dg.senderPort())))

    def send(self, data: bytes, addr) -> None:
        ip = addr[0]

        if not self.v6 and ":" in ip:
            return

        self.sock.writeDatagram(data, QHostAddress(ip), int(addr[1]))

    def close(self) -> None:
        self.sock.close()


def local_candidates(port: int, v6: bool) -> list[tuple[str, int]]:
    """Every address someone could reach this socket at without STUN: the
    LAN, any VPN (Tailscale's 100.x is one), and global IPv6."""
    out = []
    F = QNetworkInterface.InterfaceFlag

    for nif in QNetworkInterface.allInterfaces():
        flags = nif.flags()

        if not (flags & F.IsUp and flags & F.IsRunning) or flags & F.IsLoopBack:
            continue

        for entry in nif.addressEntries():
            try:
                ip = ipaddress.ip_address(entry.ip().toString().split("%")[0])
            except ValueError:
                continue

            if ip.is_loopback or ip.is_link_local or ip.is_multicast \
                    or ip.is_unspecified:
                continue

            if ip.version == 6 and (not v6 or not (
                    ip.is_global or ip in ipaddress.ip_network("fc00::/7"))):
                continue

            out.append((str(ip), port))

    # IPv4 first: it is what most pairs end up on, and the list is capped.
    out.sort(key=lambda a: ":" in a[0])
    return out[:MAX_CANDS - 1]
