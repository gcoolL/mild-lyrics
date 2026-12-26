"""QUIC: connections, frames, acknowledgements and closing."""

from __future__ import annotations

import hmac
import json
import ssl
import struct
import time
import traceback

from PyQt6.QtCore import QTimer

from .. import collab as C
from .tuning import (
    ALPN, Buffer, HELLO_WAIT, log, MAX_BACKLOG, MAX_FRAME, MAX_RATE, pull_quic_header, QE,
    QuicConfiguration, QuicConnection, ROOM_ACK_DELAY, ROOM_ACK_EVERY, serialization, SNI, tls,
    TOKEN_TRIES,
)


def _framed(msg: dict) -> bytes | None:
    """A message as it goes on the stream, or None if it is too long to send."""
    raw = json.dumps(msg, separators=(",", ":"), ensure_ascii=False).encode()

    if len(raw) > MAX_FRAME:
        log(f"a \"{msg.get('t')}\" message was too long to send")
        return None

    return struct.pack("!I", len(raw)) + raw


class Streams:
    """QUIC: connections, frames, acknowledgements and closing."""

    # --------------------------------------------------------------- QUIC
    def _dial(self, addr) -> None:
        p = self.peer_invite
        cfg = QuicConfiguration(is_client=True, alpn_protocols=[ALPN],
                                server_name=SNI, verify_mode=ssl.CERT_REQUIRED,
                                idle_timeout=self._idle())
        cfg.cadata = p["cert"].public_bytes(serialization.Encoding.PEM)
        quic = QuicConnection(configuration=cfg)

        quic.connect(addr, now=time.monotonic())

        conn = self._adopt(quic, addr)
        conn.stream = quic.get_next_available_stream_id()

        self.status.emit(f"found {p['name'] or 'the host'} — checking it is "
                         "really them…")
        self._pump(conn)

    def _adopt(self, quic, addr, invite=None) -> endpoint._Conn:
        cid = self._next

        self._next += 1

        conn = endpoint._Conn(cid, quic, addr, invite)

        conn.timer.timeout.connect(lambda c=conn: self._timer(c))

        self.conns[cid] = conn

        return conn

    def _quic(self, data: bytes, addr) -> None:
        if self.role == "member":
            for conn in list(self.conns.values()):
                if conn.cid not in self.conns:
                    continue

                conn.heard, conn.via = time.monotonic(), addr

                conn.quic.receive_datagram(data, addr, now=time.monotonic())
                self._counted(conn)
                self._pump(conn)

            return

        try:
            head = pull_quic_header(Buffer(data=data), host_cid_length=8)
        except Exception:                        # noqa: BLE001
            return

        cid = self.by_cid.get(head.destination_cid)

        if cid is None:
            # A new connection: only an Initial, only full size, and only from
            # an address that has already proved it holds an invite's token.
            if head.packet_type is None or len(data) < 1200 \
                    or getattr(head.packet_type, "name", "") != "INITIAL":
                return

            inv = next((i for i in self.invites.values()
                        if addr in i.heard and not i.why_shut()), None)

            if inv is None or len(self.conns) >= C.MAX_PEERS:
                return

            cfg = QuicConfiguration(is_client=False, alpn_protocols=[ALPN],
                                    idle_timeout=self._idle())
            cfg.certificate, cfg.private_key = self.cert, self.key
            quic = QuicConnection(
                configuration=cfg,
                original_destination_connection_id=head.destination_cid)
            conn = self._adopt(quic, addr, inv)
            self.by_cid[head.destination_cid] = conn.cid
            self.by_cid[quic.host_cid] = conn.cid
            cid = conn.cid

            QTimer.singleShot(int(HELLO_WAIT * 1000), lambda: self._no_hello(conn))

        conn = self.conns.get(cid)

        if conn is None:
            return

        conn.heard, conn.via = time.monotonic(), addr

        conn.quic.receive_datagram(data, addr, now=time.monotonic())
        self._counted(conn)
        self._pump(conn)

    def _no_hello(self, conn: endpoint._Conn) -> None:
        """There are only so many connections: one that proved nothing in all
        this time gives its place back."""
        if not conn.ready:
            self.drop(conn.cid, "did not say who it is")

    def _timer(self, conn: endpoint._Conn) -> None:
        if conn.cid not in self.conns:
            return

        try:
            conn.quic.handle_timer(now=time.monotonic())
            self._pump(conn)
        except Exception:                        # noqa: BLE001
            # A slot that raises takes the editor down; this costs one connection.
            traceback.print_exc()
            self._gone(conn, "the connection failed")

    def _pump(self, conn: endpoint._Conn) -> None:
        """Send what QUIC wants sent, handle what it has to say, and set the
        clock for when it next needs a word."""
        now = time.monotonic()

        for data, addr in conn.quic.datagrams_to_send(now=now):
            self._tx(data, addr)

        while True:
            ev = conn.quic.next_event()

            if ev is None:
                break

            if not self._event(conn, ev):
                return

        for data, addr in conn.quic.datagrams_to_send(now=now):
            self._tx(data, addr)

        if conn.slow_acks and conn.quic._spaces[tls.Epoch.ONE_RTT].ack_at is None:
            conn.unacked = 0

        when = conn.quic.get_timer()

        if when is None:
            conn.timer.stop()
        else:
            conn.timer.start(max(0, int((when - now) * 1000) + 1))

    def _event(self, conn: endpoint._Conn, ev) -> bool:
        if isinstance(ev, QE.ConnectionIdIssued):
            self.by_cid[ev.connection_id] = conn.cid
        elif isinstance(ev, QE.ConnectionIdRetired):
            self.by_cid.pop(ev.connection_id, None)
        elif isinstance(ev, QE.HandshakeCompleted):
            if self.role == "member":
                conn.ready = True

                self._slow_acks(conn)
                self._write(conn, self._hello_msg())
                self.punch_timer.stop()
                self.connected.emit()
        elif isinstance(ev, QE.StreamDataReceived):
            if ev.stream_id != conn.stream:
                return True             # one stream is all this protocol has

            conn.buf += ev.data
            return self._frames(conn)
        elif isinstance(ev, QE.ConnectionTerminated):
            # Their words: they end up in a toast, which reads markup.
            self._gone(conn, C._plain(ev.reason_phrase) or "the connection closed")
            return False

        return True

    def _hello_msg(self) -> dict:
        return {"t": "hello", "proto": C.PROTO,
                "token": self.peer_invite["token"].hex(), "name": self.name,
                "can": list(C.CAN)}

    def _frames(self, conn: endpoint._Conn) -> bool:
        # The host speaks for everybody in the session, and after a gap in the
        # line all it said meanwhile arrives at once.
        most = MAX_RATE if self.role == "host" else MAX_RATE * C.MAX_PEERS

        while len(conn.buf) >= 4:
            n = struct.unpack_from("!I", conn.buf)[0]

            if n > MAX_FRAME:
                self.drop(conn.cid, "sent a message far too large")
                return False

            if len(conn.buf) < 4 + n:
                break

            raw = conn.buf[4:4 + n]
            now = time.monotonic()

            del conn.buf[:4 + n]

            if now - conn.window_at > 1.0:
                conn.window_at, conn.window_n = now, 0

            conn.window_n += 1

            if conn.window_n > most:
                self.drop(conn.cid, "sent too many messages")
                return False

            try:
                msg = json.loads(raw.decode("utf-8"))
            except (ValueError, RecursionError, UnicodeDecodeError):
                self.drop(conn.cid, "sent something that is not a message")
                return False

            if not conn.ready:
                if not self._hello(conn, msg):
                    return False

                continue

            self.message.emit(conn.cid, msg)
            if conn.cid not in self.conns:
                return False

        return True

    def _hello(self, conn: endpoint._Conn, msg) -> bool:
        """The host's door: which invite is settled by the token, not by which
        one first heard the address."""
        token = msg.get("token") if isinstance(msg, dict) else None
        inv = None

        if isinstance(token, str) and token.isascii():     # or compare_digest raises
            for cand in self.invites.values():
                if conn.addr in cand.heard and hmac.compare_digest(
                        token, cand.token.hex()):
                    inv = cand

                    break

        if inv is None:
            inv = conn.invite              # charge the failure to this one
            good = False
        else:
            conn.invite = inv
            good = msg.get("t") == "hello" and msg.get("proto") == C.PROTO

        if not good:
            if inv is not None:
                inv.fails += 1
                if inv.fails >= TOKEN_TRIES:
                    inv.burnt = True         # make another

            proto = msg.get("proto") if isinstance(msg, dict) else None

            self.drop(conn.cid, "is a different version of the editor"
                      if isinstance(proto, int) and proto != C.PROTO
                      else "did not have the invite's token")
            return False

        # Counted here, at the door, and nowhere earlier: two joiners racing
        # for the last place both get this far, and only one goes through.
        shut = inv.why_shut()

        if shut:
            self.drop(conn.cid, "the invite lets nobody else in — ask "
                      "the host for another")
            return False

        inv.joined += 1

        conn.ready = True

        self._slow_acks(conn)

        # What the invite allows, said by the host's own record of it --
        # written over anything the joiner's hello claimed.
        msg = dict(msg)
        msg["_watch"] = inv.watch
        msg["_resume"] = inv.resume_of
        # They are in: stop knocking at every address they could be at. Left
        # running, twenty seconds of punches at ten a second per address
        # piled up unread behind the session and filled their socket's
        # buffer, until the operating system dropped what came after --
        # the host's "session ended" among it.
        ip = conn.addr[0][2:] if self.relayed(conn.addr) else conn.addr[0]

        for reply in inv.replies:
            if conn.addr in reply["targets"] or any(
                    a in inv.heard and a[0] == conn.addr[0]
                    for a in reply["targets"]) or (
                    self.relayed(conn.addr)
                    and ip in {t[0] for t in reply["targets"]}):
                reply["in"] = True

        self.joined.emit(conn.cid, msg)
        return True

    # ------------------------------------------------------------ sending
    def _write(self, conn: endpoint._Conn, msg: dict, frame: bytes | None = None) -> None:
        frame = frame or _framed(msg)

        if frame is None:
            return

        if self._backlog(conn) > MAX_BACKLOG:
            self.drop(conn.cid, "could not keep up")
            return

        conn.quic.send_stream_data(conn.stream, frame)
        self._ack_now(conn)         # the acknowledgement rides along with this
        self._pump(conn)

    @staticmethod
    def _backlog(conn: endpoint._Conn) -> int:
        """Bytes waiting for a peer to take them. aioquic keeps them all, for
        as long as somebody on a dead line stays connected."""
        try:
            return len(conn.quic._streams[conn.stream].sender._buffer)
        except (AttributeError, KeyError):
            return 0

    # --------------------------------------------- acknowledgements, slowly
    def _slow_acks(self, conn: endpoint._Conn) -> None:
        """Through the room only, once the connection is in. Both ends do
        it (PROTO 4 and later), so each is told the other may take this
        long -- or it would send again what had only not been acknowledged
        yet. aioquic keeps these as its own; without them, nothing changes."""
        if not self.via_worker or conn.slow_acks:
            return

        try:
            conn.quic._ack_delay = ROOM_ACK_DELAY
            conn.quic._loss.max_ack_delay = ROOM_ACK_DELAY * 1.5

            conn.quic._spaces[tls.Epoch.ONE_RTT].ack_at  # noqa: B018 (is it there)
        except (AttributeError, KeyError):
            return

        conn.slow_acks = True

    def _ack_now(self, conn: endpoint._Conn) -> None:
        if conn.slow_acks:
            space = conn.quic._spaces[tls.Epoch.ONE_RTT]

            if space.ack_at is not None:
                space.ack_at = time.monotonic()

    def _counted(self, conn: endpoint._Conn) -> None:
        """One more packet waiting to be acknowledged: enough of them, and
        it is a lot arriving, which must not wait a second a round."""
        if conn.slow_acks:
            conn.unacked += 1
            if conn.unacked >= ROOM_ACK_EVERY:
                self._ack_now(conn)

    def send(self, cid: int | None, msg: dict) -> None:
        """To one peer, or with cid None to every peer that is in."""
        to = [conn for conn in self.conns.values()
              if (cid is None or conn.cid == cid) and conn.ready]
        frame = _framed(msg) if to else None

        if frame is None:
            return

        for conn in to:
            self._write(conn, msg, frame)

    def send_voice(self, cid: int | None, data: bytes) -> None:
        """A voice datagram, beside QUIC rather than in it: no acks, no resends."""
        if self.via_worker and (self.link is None or self.link.mid is None):
            return                  # between two connections: late voice is noise

        for conn in list(self.conns.values()):
            if (cid is None or conn.cid == cid) and conn.ready:
                self._tx(data, conn.via)

    def _ping(self) -> None:
        if self.via_worker:
            return          # the room says when a socket closes: see _room_gone

        now = time.monotonic()

        for conn in list(self.conns.values()):
            conn.quic.send_ping(int(now))
            self._pump(conn)

    def drop(self, cid: int, why: str) -> None:
        conn = self.conns.get(cid)

        if conn is None:
            return

        conn.quic.close(error_code=0, reason_phrase=why[:100])
        self._send_all(conn)
        self._gone(conn, why)
        # QUIC paces what it sends: the goodbye -- and whatever message went
        # just before it -- can still be waiting a few milliseconds on. Keep
        # sending for this connection a little longer, or the other side
        # only finds out at the idle timeout, 45 seconds later.
        self._closing.append((conn, time.monotonic() + 1.0))
        if not self._closing_timer.isActive():
            self._closing_timer.start(15)

    def _send_all(self, conn: endpoint._Conn) -> None:
        for data, addr in conn.quic.datagrams_to_send(now=time.monotonic()):
            self._tx(data, addr)

    def _flush_closing(self) -> None:
        now = time.monotonic()
        keep = []

        for conn, until in self._closing:
            if self.closed:
                break

            self._send_all(conn)
            if now < until:
                keep.append((conn, until))

        self._closing = keep

        if not keep:
            self._closing_timer.stop()

    def _gone(self, conn: endpoint._Conn, why: str) -> None:
        if self.conns.pop(conn.cid, None) is None:
            return

        if self.role == "host" and conn.resume is not None:
            self.gone_resume[conn.cid] = (conn.addr, conn.resume)

        conn.timer.stop()
        for k in [k for k, v in self.by_cid.items() if v == conn.cid]:
            del self.by_cid[k]

        self.left.emit(conn.cid, why)

    def close(self) -> None:
        """End everything and let the port go; safe to call twice. Blocks up to
        0.25s so the paced "session ended" message gets out."""
        if self.closed:
            return

        live = list(self.conns.values())
        end = time.monotonic() + 0.15

        while live and time.monotonic() < end:         # what was already said
            for conn in live:
                self._send_all(conn)

            time.sleep(0.01)

        for cid in list(self.conns):
            self.drop(cid, "left")

        closing = [c for c, _u in self._closing]
        end = time.monotonic() + 0.1

        while closing and time.monotonic() < end:      # and the goodbye
            for conn in closing:
                self._send_all(conn)

            time.sleep(0.01)

        self.closed = True
        self._closing = []

        self._closing_timer.stop()
        self.punch_timer.stop()
        self.keepalive.stop()
        if self.turn is not None:
            self.turn.close()

        if self.link is not None:
            self.link.close()

        if self.port is not None:
            self.port.close()


# Imported last: what is in there builds on this file.
from . import endpoint  # noqa: E402
