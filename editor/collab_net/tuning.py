"""Addresses, patience and limits, and aioquic if it is installed."""

from __future__ import annotations

import sys

try:
    from aioquic.buffer import Buffer
    from aioquic.quic import events as QE
    from aioquic.quic.configuration import QuicConfiguration
    from aioquic.quic.connection import QuicConnection
    from aioquic.quic.packet import pull_quic_header
    from aioquic import tls
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.x509.oid import NameOID

    MISSING = ""
except ImportError as exc:                       # pragma: no cover
    MISSING = getattr(exc, "name", "") or "aioquic"
    Buffer = QE = QuicConfiguration = QuicConnection = pull_quic_header = tls = None
    x509 = hashes = serialization = ed25519 = x25519 = ChaCha20Poly1305 = HKDF = NameOID = None

ALPN = "mild-lyrics-collab/1"

# Mild Lyrics' relay: the Worker in server/worker, whose rooms
# carry a session so that nobody in it learns anybody's IP address. The
# invite names only a room; the address is this editor's own, never the
# invite's, so a posted invite cannot send its joiners somewhere else.
WORKER = "wss://raspy-snowflake-c23c.gcoolltm.workers.dev"
SNI = "mild-lyrics.invalid"
STUN_SERVERS = ["stun.l.google.com:19302", "stun.cloudflare.com:3478"]
JOIN_WAIT = 600.0         # how long a joiner keeps knocking
PUNCH_MS = 100
PUNCH_FOR = 20.0
GATHER_FOR = 2.5

# A relay (collab_turn) is answered through only once a direct path has had
# this long to answer and has not: pairs that can connect directly still do.
RELAY_AFTER = 3.0
RELAY_WAIT = 8.0          # how long gathering waits for a relay to be made
KEEPALIVE_MS = 10000

# Through the room there are no keepalives: the room says when somebody's
# socket closes (see _room_gone), so QUIC's own idle timeout is only a
# backstop there, and a quiet session sends nothing at all.
ROOM_IDLE = 6 * 3600.0
GONE_GRACE = 40.0         # how long a closed socket has to come back on a new one

# QUIC acknowledges every packet about a millisecond after it lands. Through
# the room nothing is ever lost -- it is TCP underneath -- so a lone
# acknowledgement is a counted message spent on nothing: there it waits up
# to ROOM_ACK_DELAY to ride along with whatever this side sends next, or
# covers ROOM_ACK_EVERY packets at once (a whole lyric arriving).
ROOM_ACK_DELAY = 1.0
ROOM_ACK_EVERY = 10
IDLE = 45.0
MAX_FRAME = 4 << 20
MAX_RATE = 200            # messages a second from one joiner
MAX_BACKLOG = 4 * MAX_FRAME   # unsent bytes for one peer; past it, it is dropped
HELLO_WAIT = 60.0         # a connection that has not shown its token by then goes
MAX_CODE = 8192
MAX_CANDS = 12
TOKEN_TRIES = 3

# An invite with a passphrase. Its addresses, its token and the key replies
# are sealed to are encrypted under a key made from the passphrase by scrypt
# -- slow on purpose, 2^17 x 8 (128 MB, about 0.3s), so a posted invite
# cannot have passphrases tried against it at any useful speed. The
# passphrase goes some other way: out loud, or in a different chat.
#
# LOCKED is a locked invite's "v": older editors call it "a different version",
# which is the truth. (2 was locked before the relay rooms, 4 before PROTO took
# that number; each is refused now as any other old code is. Never a number
# PROTO has.)
LOCKED = 5
PW_N, PW_R, PW_P = 17, 8, 1
PW_MAX_N = 18             # what a joiner will spend on an invite's say-so
PW_MIN = 8
HIDDEN = ("a", "r", "ts", "k", "x", "w")
_SYL_C, _SYL_V = "bdfgklmnprstvz", "aeiou"

PUNCH = b"\x00MLP"
VOICE = b"\x00MLV"        # mild-lyrics/online/voice.py's datagrams, sealed by it
CERT = b"\x00MLC"         # the host's certificate, to a joiner with a short invite
STUN_MAGIC = 0x2112A442


def log(text: str) -> None:
    """One line to the terminal, as collab_ui's: what was seen and allowed,
    for the next time a connection does not happen."""
    print(f"[multiplayer] {text}", file=sys.stderr, flush=True)


def available() -> str:
    """'' if multiplayer can run here, else the missing package."""
    return MISSING
