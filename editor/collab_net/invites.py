"""Invites and replies: made, locked with a passphrase, and read back."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import zlib

from .. import collab as C
from .tuning import (
    _SYL_C, _SYL_V, ChaCha20Poly1305, ed25519, hashes, HIDDEN, HKDF, LOCKED, MAX_CANDS,
    MAX_CODE, PW_MAX_N, PW_N, PW_P, PW_R, serialization, x25519, x509,
)


# ------------------------------------------------------------------ codes
class BadCode(ValueError):
    pass


class NeedsPass(BadCode):
    """The invite is locked, and no passphrase was given."""


def norm_pass(text: str) -> str:
    """A passphrase as it is keyed: said out loud, its case and its spacing
    are not part of it."""
    import unicodedata

    return " ".join(unicodedata.normalize("NFC", str(text or "")).casefold().split())


def make_passphrase(words: int = 4) -> str:
    """Four made-up words of two syllables, "talo-mesu-rika-nove": easy to
    say and to type, about 49 bits -- with scrypt in front, out of reach."""
    pick = secrets.choice

    return "-".join("".join(pick(_SYL_C) + pick(_SYL_V) for _ in range(2))
                    for _ in range(words))


def _pass_key(passphrase: str, salt: bytes, n: int = PW_N, r: int = PW_R,
              p: int = PW_P) -> bytes:
    return hashlib.scrypt(norm_pass(passphrase).encode("utf-8"), salt=salt,
                          n=1 << n, r=r, p=p, dklen=32,
                          maxmem=(128 << n) * r * p + (16 << 20))


def lock_invite(obj: dict, salt: bytes, key: bytes) -> dict:
    """The invite as posted: the name, the certificate and the id show; the
    way in does not."""
    obj = dict(obj)
    hidden = {k: obj.pop(k) for k in HIDDEN if k in obj}
    nonce = secrets.token_bytes(12)
    sealed = ChaCha20Poly1305(key).encrypt(
        nonce, json.dumps(hidden, separators=(",", ":")).encode(),
        b"mild-invite:" + str(obj["i"]).encode())

    obj.update(v=LOCKED, e=base64.b64encode(nonce + sealed).decode(),
               pw={"kdf": "scrypt", "n": PW_N, "r": PW_R, "p": PW_P,
                   "s": base64.b64encode(salt).decode()})
    return obj


def unlock_invite(obj: dict, passphrase: str) -> dict:
    """A locked invite opened, as an unlocked one would have read. Raises
    BadCode for a wrong passphrase or a damaged invite. The cost is checked
    before anything is spent on it: an invite cannot ask for gigabytes."""
    pw = obj.get("pw")

    try:
        n, r, p = pw["n"], pw["r"], pw["p"]

        if pw.get("kdf") != "scrypt" or not all(
                isinstance(x, int) and not isinstance(x, bool) for x in (n, r, p)) \
                or not (14 <= n <= PW_MAX_N and 1 <= r <= 16 and 1 <= p <= 4) \
                or (128 << n) * r * p > (256 << 20):
            raise ValueError

        salt = base64.b64decode(pw["s"], validate=True)
        raw = base64.b64decode(obj.get("e") or "", validate=True)

        if not 8 <= len(salt) <= 64 or not 28 < len(raw) <= 4096:
            raise ValueError
    except Exception:                            # noqa: BLE001
        raise BadCode("that invite is damaged") from None

    key = _pass_key(passphrase, salt, n, r, p)

    try:
        opened = ChaCha20Poly1305(key).decrypt(
            raw[:12], raw[12:], b"mild-invite:" + str(obj.get("i")).encode())
    except Exception:                            # noqa: BLE001
        raise BadCode("that passphrase does not open this invite — check "
                      "it with the host") from None

    try:
        hidden = json.loads(opened)

        if not isinstance(hidden, dict):
            raise ValueError
    except Exception:                            # noqa: BLE001
        raise BadCode("that invite is damaged") from None

    out = {k: v for k, v in obj.items() if k not in ("pw", "e")}

    out.update({k: hidden[k] for k in HIDDEN if k in hidden})

    out["v"] = C.PROTO

    return out


def _pack(kind: str, obj: dict) -> str:
    raw = json.dumps(obj, separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(zlib.compress(raw, 9)).decode().rstrip("=")

    return f"mild1{kind}.{body}"


def _unpack(kind: str, code: str) -> dict:
    code = "".join(str(code or "").split()).strip("`'\"<>")

    if len(code) > MAX_CODE:
        raise BadCode("that is far too long to be a code")

    other = {"i": "r", "r": "i"}[kind]

    if code.startswith(f"mild1{other}."):
        raise BadCode("that is a reply code — it goes in the host's window"
                      if other == "r" else
                      "that is an invite — it goes in the joiner's window")

    head = f"mild1{kind}."

    if not code.startswith(head):
        raise BadCode("that is not a Mild Lyrics code")

    try:
        body = code[len(head):]
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        z = zlib.decompressobj()
        text = z.decompress(raw, 65536)

        if z.unconsumed_tail or not z.eof:
            raise ValueError("does not unpack")

        obj = json.loads(text)
    except Exception:                            # noqa: BLE001
        raise BadCode("that code is cut short or mistyped") from None

    ok = (C.PROTO, LOCKED) if kind == "i" else (C.PROTO,)

    if not isinstance(obj, dict) or obj.get("v") not in ok \
            or (obj.get("v") == LOCKED and "pw" not in obj):
        raise BadCode("that code is from a different version of the editor")

    return obj


# A short invite, for Mild Lyrics' relay alone: the token, and a hash that
# pins the host's certificate. The certificate itself comes through the room
# (CERT), which is found from the pin; the rest follows from the token.
SHORT = "mild2."


def is_invite(text: str) -> bool:
    text = "".join(str(text or "").split()).strip("`'\"<>")

    return text.startswith((SHORT, "mild1i.")) and len(text) <= MAX_CODE


def is_short(text: str) -> bool:
    """An invite that goes through Mild Lyrics' relay."""
    return "".join(str(text or "").split()).strip("`'\"<>").startswith(SHORT)


def _pin(der: bytes) -> bytes:
    return hashlib.sha256(der).digest()[:16]


def _room_of(pin: bytes) -> str:
    return hashlib.sha256(b"mild-lyrics room" + pin).digest()[:16].hex()


def _iid_of(token: bytes) -> bytes:
    return hashlib.sha256(b"mild-lyrics invite" + token).digest()[:8]


def _short(token: bytes, pin: bytes) -> str:
    raw = token + pin

    return SHORT + base64.urlsafe_b64encode(
        raw + hashlib.sha256(raw).digest()[:1]).decode()


def _unshort(code: str) -> tuple[bytes, bytes] | None:
    """(token, pin) of a short invite; None if it is not one at all."""
    code = "".join(str(code or "").split()).strip("`'\"<>")

    if not code.startswith(SHORT):
        return None

    try:
        raw = base64.b64decode(code[len(SHORT):], altchars=b"-_", validate=True)

        if len(raw) != 33 or hashlib.sha256(raw[:32]).digest()[:1] != raw[32:]:
            raise ValueError
    except ValueError:
        raise BadCode("that code is cut short or mistyped") from None

    return raw[:16], raw[16:32]


def _cert_in(der: bytes):
    """A certificate as make_cert makes them, or ValueError."""
    if not 0 < len(der) <= 2048:
        raise ValueError("size")

    cert = x509.load_der_x509_certificate(der)

    if not isinstance(cert.public_key(), ed25519.Ed25519PublicKey):
        raise ValueError("key")

    return cert


def _hex(x, n: int) -> bytes:
    if not isinstance(x, str) or len(x) != 2 * n:
        raise BadCode("that code is damaged")

    try:
        return bytes.fromhex(x)
    except ValueError:
        raise BadCode("that code is damaged") from None


def _cands(raw, loopback: bool) -> list[tuple[str, int]]:
    if not isinstance(raw, list) or len(raw) > MAX_CANDS:
        raise BadCode("that code is damaged")

    out = []

    for c in raw:
        if not (isinstance(c, list) and len(c) == 2 and isinstance(c[0], str)
                and len(c[0]) <= 45 and isinstance(c[1], int)
                and not isinstance(c[1], bool) and 0 < c[1] < 65536):
            raise BadCode("that code is damaged")

        try:
            ip = ipaddress.ip_address(c[0])
        except ValueError:
            raise BadCode("that code is damaged") from None

        if ip.is_multicast or ip.is_unspecified or ip.is_link_local \
                or (ip.is_loopback and not loopback):
            continue

        out.append((str(ip), c[1]))

    return out


def _reply_mac(token: bytes, iid: str, cands, name: str, sym) -> str:
    body = json.dumps([iid, cands, name, sym], separators=(",", ":"))

    return hmac.new(token, b"reply" + body.encode(), hashlib.sha256).hexdigest()[:32]


# A reply is sealed to the host's per-session X25519 key, so it can be posted
# where the invite was; only the host's editor can open it.
def _seal_key(secret: bytes, iid: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=b"mild-lyrics reply " + iid).derive(secret)


def seal(host_pub: bytes, iid: bytes, inner: dict) -> dict:
    eph = x25519.X25519PrivateKey.generate()
    key = _seal_key(eph.exchange(x25519.X25519PublicKey.from_public_bytes(host_pub)), iid)
    raw = zlib.compress(json.dumps(inner, separators=(",", ":")).encode(), 9)
    # One fresh key per reply, so a fixed nonce is never used twice.
    box = ChaCha20Poly1305(key).encrypt(b"\0" * 12, raw, iid)

    return {"e": base64.b64encode(eph.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode(),
            "x": base64.b64encode(box).decode()}


def unseal(host_key, iid: bytes, obj: dict) -> dict:
    """The reply's sealed contents, or BadCode. Lengths are bounded by
    MAX_CODE before this, and the unpacking is capped as _unpack's is."""
    try:
        eph = base64.b64decode(obj.get("e") or "", validate=True)
        box = base64.b64decode(obj.get("x") or "", validate=True)
        key = _seal_key(host_key.exchange(
            x25519.X25519PublicKey.from_public_bytes(eph)), iid)
        raw = ChaCha20Poly1305(key).decrypt(b"\0" * 12, box, iid)
        z = zlib.decompressobj()
        text = z.decompress(raw, 65536)

        if z.unconsumed_tail or not z.eof:
            raise ValueError

        inner = json.loads(text)

        if not isinstance(inner, dict):
            raise ValueError

        return inner
    except Exception:                            # noqa: BLE001
        raise BadCode("that reply was not sealed for this invite — "
                      "it is from another session, or damaged") from None
