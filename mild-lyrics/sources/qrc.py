"""QQ Music's lyric cipher (QRC): triple DES with QQ's own two slips in it."""

from __future__ import annotations

import offload

QRC_KEYS = (b"!@#)(NHL", b"123ZXC!@", b"!@#)(*$%")
QRC_SBOX = (
    bytes((
        14,  4, 13,  1,  2, 15, 11,  8,  3, 10,  6, 12,  5,  9,  0,  7,
         0, 15,  7,  4, 14,  2, 13,  1, 10,  6, 12, 11,  9,  5,  3,  8,
         4,  1, 14,  8, 13,  6,  2, 11, 15, 12,  9,  7,  3, 10,  5,  0,
        15, 12,  8,  2,  4,  9,  1,  7,  5, 11,  3, 14, 10,  0,  6, 13,
    )),
    bytes((
        15,  1,  8, 14,  6, 11,  3,  4,  9,  7,  2, 13, 12,  0,  5, 10,
         3, 13,  4,  7, 15,  2,  8, 15, 12,  0,  1, 10,  6,  9, 11,  5,
         0, 14,  7, 11, 10,  4, 13,  1,  5,  8, 12,  6,  9,  3,  2, 15,
        13,  8, 10,  1,  3, 15,  4,  2, 11,  6,  7, 12,  0,  5, 14,  9,
    )),
    bytes((
        10,  0,  9, 14,  6,  3, 15,  5,  1, 13, 12,  7, 11,  4,  2,  8,
        13,  7,  0,  9,  3,  4,  6, 10,  2,  8,  5, 14, 12, 11, 15,  1,
        13,  6,  4,  9,  8, 15,  3,  0, 11,  1,  2, 12,  5, 10, 14,  7,
         1, 10, 13,  0,  6,  9,  8,  7,  4, 15, 14,  3, 11,  5,  2, 12,
    )),
    bytes((
         7, 13, 14,  3,  0,  6,  9, 10,  1,  2,  8,  5, 11, 12,  4, 15,
        13,  8, 11,  5,  6, 15,  0,  3,  4,  7,  2, 12,  1, 10, 14,  9,
        10,  6,  9,  0, 12, 11,  7, 13, 15,  1,  3, 14,  5,  2,  8,  4,
         3, 15,  0,  6, 10, 10, 13,  8,  9,  4,  5, 11, 12,  7,  2, 14,
    )),
    bytes((
         2, 12,  4,  1,  7, 10, 11,  6,  8,  5,  3, 15, 13,  0, 14,  9,
        14, 11,  2, 12,  4,  7, 13,  1,  5,  0, 15, 10,  3,  9,  8,  6,
         4,  2,  1, 11, 10, 13,  7,  8, 15,  9, 12,  5,  6,  3,  0, 14,
        11,  8, 12,  7,  1, 14,  2, 13,  6, 15,  0,  9, 10,  4,  5,  3,
    )),
    bytes((
        12,  1, 10, 15,  9,  2,  6,  8,  0, 13,  3,  4, 14,  7,  5, 11,
        10, 15,  4,  2,  7, 12,  9,  5,  6,  1, 13, 14,  0, 11,  3,  8,
         9, 14, 15,  5,  2,  8, 12,  3,  7,  0,  4, 10,  1, 13, 11,  6,
         4,  3,  2, 12,  9,  5, 15, 10, 11, 14,  1,  7,  6,  0,  8, 13,
    )),
    bytes((
         4, 11,  2, 14, 15,  0,  8, 13,  3, 12,  9,  7,  5, 10,  6,  1,
        13,  0, 11,  7,  4,  9,  1, 10, 14,  3,  5, 12,  2, 15,  8,  6,
         1,  4, 11, 13, 12,  3,  7, 14, 10, 15,  6,  8,  0,  5,  9,  2,
         6, 11, 13,  8,  1,  4, 10,  7,  9,  5,  0, 15, 14,  2,  3, 12,
    )),
    bytes((
        13,  2,  8,  4,  6, 15, 11,  1, 10,  9,  3, 14,  5,  0, 12,  7,
         1, 15, 13,  8, 10,  3,  7,  4, 12,  5,  6, 11,  0, 14,  9,  2,
         7, 11,  4,  1,  9, 12, 14,  2,  0,  6, 10, 13, 15,  3,  5,  8,
         2,  1, 14,  7,  4, 10,  8, 13, 15, 12,  9,  0,  3,  5,  6, 11,
    )),
)
QRC_IP = (57, 49, 41, 33, 25, 17, 9, 1, 59, 51, 43, 35, 27, 19, 11, 3,
          61, 53, 45, 37, 29, 21, 13, 5, 63, 55, 47, 39, 31, 23, 15, 7)
QRC_PBOX = (15, 6, 19, 20, 28, 11, 27, 16, 0, 14, 22, 25, 4, 17, 30, 9,
            1, 7, 23, 13, 31, 26, 2, 8, 18, 12, 29, 5, 21, 10, 3, 24)
QRC_EXPAND = (31, 0, 1, 2, 3, 4, 3, 4, 5, 6, 7, 8, 7, 8, 9, 10,
              11, 12, 11, 12, 13, 14, 15, 16, 15, 16, 17, 18, 19, 20, 19, 20,
              21, 22, 23, 24, 23, 24, 25, 26, 27, 28, 27, 28, 29, 30, 31, 0)
QRC_SHIFT = (1, 1, 2, 2, 2, 2, 2, 2, 1, 2, 2, 2, 2, 2, 2, 1)
QRC_PERM_C = (56, 48, 40, 32, 24, 16, 8, 0, 57, 49, 41, 33, 25, 17,
              9, 1, 58, 50, 42, 34, 26, 18, 10, 2, 59, 51, 43, 35)
QRC_PERM_D = (62, 54, 46, 38, 30, 22, 14, 6, 61, 53, 45, 37, 29, 21,
              13, 5, 60, 52, 44, 36, 28, 20, 12, 4, 27, 19, 11, 3)
QRC_SQUEEZE = (13, 16, 10, 23, 0, 4, 2, 27, 14, 5, 20, 9,
               22, 18, 11, 3, 25, 7, 15, 6, 26, 19, 12, 1,
               40, 51, 30, 36, 46, 54, 29, 39, 50, 44, 32, 47,
               43, 48, 38, 55, 33, 52, 45, 41, 49, 35, 28, 31)
QRC_ORDER = (3, 2, 1, 0, 7, 6, 5, 4)
QRC_UNORDER = (4, 5, 6, 7, 0, 1, 2, 3)
QRC_M32 = 0xFFFFFFFF


def _qrc_bit(src, b: int, to: int) -> int:
    """Bit b of a byte string, counted from the left, moved to position `to`."""
    return ((src[QRC_ORDER[b // 8]] >> (7 - b % 8)) & 1) << to


def _qrc_tables():
    """Every fixed DES permutation, precomputed per byte:
    sp (S-boxes with P applied), exp (expansion), ipl/ipr (initial permutation
    halves)."""
    sp = []

    for i in range(8):
        box = [0] * 64

        for six in range(64):
            row = (six & 0x20) | ((six & 0x1F) >> 1) | ((six & 1) << 4)
            state = QRC_SBOX[i][row] << (28 - 4 * i)
            out = 0

            for k, b in enumerate(QRC_PBOX):
                out |= ((state >> (31 - b)) & 1) << (31 - k)

            box[six] = out

        sp.append(box)

    exp = [[0] * 256 for _ in range(4)]

    for k, b in enumerate(QRC_EXPAND):
        col = exp[b // 8]

        for v in range(256):
            col[v] |= ((v >> (7 - b % 8)) & 1) << (47 - k)

    ipl = [[0] * 256 for _ in range(8)]
    ipr = [[0] * 256 for _ in range(8)]

    for i, b in enumerate(QRC_IP):
        lcol, rcol = ipl[QRC_ORDER[b // 8]], ipr[QRC_ORDER[b // 8]]

        for v in range(256):
            lcol[v] |= ((v >> (7 - b % 8)) & 1) << (31 - i)
            rcol[v] |= ((v >> (7 - (b - 1) % 8)) & 1) << (31 - i)

    return sp, exp, ipl, ipr


QRC_SP, QRC_EXP, QRC_IPL, QRC_IPR = _qrc_tables()


def _qrc_f(state: int, key: bytes) -> int:
    """DES's round function, read out of _qrc_tables (only QRC_SBOX's two typos
    are QQ's)."""
    bits = (QRC_EXP[0][(state >> 24) & 0xFF] | QRC_EXP[1][(state >> 16) & 0xFF]
            | QRC_EXP[2][(state >> 8) & 0xFF] | QRC_EXP[3][state & 0xFF])

    bits ^= int.from_bytes(key, "big")

    return (QRC_SP[0][(bits >> 42) & 0x3F] | QRC_SP[1][(bits >> 36) & 0x3F]
            | QRC_SP[2][(bits >> 30) & 0x3F] | QRC_SP[3][(bits >> 24) & 0x3F]
            | QRC_SP[4][(bits >> 18) & 0x3F] | QRC_SP[5][(bits >> 12) & 0x3F]
            | QRC_SP[6][(bits >> 6) & 0x3F] | QRC_SP[7][bits & 0x3F])


def _qrc_join(left: int, right: int) -> bytes:
    """The halves put back, undoing the permutation and the byte swap at once."""
    out = bytearray(8)

    for k in range(8):
        v = 0

        for j in range(4):
            v |= (((right >> (31 - k - 8 * j)) & 1) << (7 - 2 * j)
                  | ((left >> (31 - k - 8 * j)) & 1) << (6 - 2 * j))

        out[QRC_UNORDER[k]] = v

    return bytes(out)


def _qrc_schedule(key: bytes, decrypt: bool) -> list:
    """The sixteen round keys, in the order this direction wants them.

    The `- 27` is QQ's off-by-one. A correct DES takes the second half of the
    compression permutation off the right register with `- 28`, which is where
    that register's bits actually start.
    """
    c = d = 0

    for i in range(28):
        c |= _qrc_bit(key, QRC_PERM_C[i], 31 - i)
        d |= _qrc_bit(key, QRC_PERM_D[i], 31 - i)

    rounds = [bytearray(6) for _ in range(16)]

    for i, shift in enumerate(QRC_SHIFT):
        c = (((c << shift) & QRC_M32) | (c >> (28 - shift))) & 0xFFFFFFF0
        d = (((d << shift) & QRC_M32) | (d >> (28 - shift))) & 0xFFFFFFF0
        into = rounds[15 - i if decrypt else i]

        for j in range(24):
            into[j // 8] |= ((c >> (31 - QRC_SQUEEZE[j])) & 1) << (7 - j % 8)

        for j in range(24, 48):
            into[j // 8] |= ((d >> (31 - QRC_SQUEEZE[j] + 27)) & 1) << (7 - j % 8)

    return rounds


def _qrc_des(data: bytes, key: bytes, decrypt: bool) -> bytes:
    """DES-ECB over whole blocks, QQ's way. A trailing part-block is dropped.

    The round function is written out rather than called; it is the same
    expression as _qrc_f, and tests/test_qrc.py holds the two together.
    """
    rounds = [int.from_bytes(bytes(r), "big")
              for r in _qrc_schedule(key, decrypt)]
    sp, ex, ipl, ipr = QRC_SP, QRC_EXP, QRC_IPL, QRC_IPR
    last, rounds = rounds[15], rounds[:15]
    out = bytearray()

    for at in range(0, len(data) - len(data) % 8, 8):
        block = data[at:at + 8]
        left = right = 0

        for i in range(8):
            b = block[i]

            left |= ipl[i][b]
            right |= ipr[i][b]

        for rk in rounds:
            bits = (ex[0][(right >> 24) & 0xFF] | ex[1][(right >> 16) & 0xFF]
                    | ex[2][(right >> 8) & 0xFF] | ex[3][right & 0xFF]) ^ rk
            left, right = right, (
                sp[0][(bits >> 42) & 0x3F] | sp[1][(bits >> 36) & 0x3F]
                | sp[2][(bits >> 30) & 0x3F] | sp[3][(bits >> 24) & 0x3F]
                | sp[4][(bits >> 18) & 0x3F] | sp[5][(bits >> 12) & 0x3F]
                | sp[6][(bits >> 6) & 0x3F] | sp[7][bits & 0x3F]) ^ left

        bits = (ex[0][(right >> 24) & 0xFF] | ex[1][(right >> 16) & 0xFF]
                | ex[2][(right >> 8) & 0xFF] | ex[3][right & 0xFF]) ^ last
        left = (sp[0][(bits >> 42) & 0x3F] | sp[1][(bits >> 36) & 0x3F]
                | sp[2][(bits >> 30) & 0x3F] | sp[3][(bits >> 24) & 0x3F]
                | sp[4][(bits >> 18) & 0x3F] | sp[5][(bits >> 12) & 0x3F]
                | sp[6][(bits >> 6) & 0x3F] | sp[7][bits & 0x3F]) ^ left

        out += _qrc_join(left, right)

    return bytes(out)


def _qrc(blob: str) -> str | None:
    """One hex QRC payload as its plain text, or None if it will not decrypt.

    QQ files the translation in the same envelope as the lyric but leaves it
    in the clear, so a payload that is not hex at all is handed back as it
    stands rather than treated as a failure.
    """
    return offload.call(_qrc_here, blob)


def _qrc_here(blob: str) -> str | None:
    """The decrypt itself. Triple DES over a few thousand blocks is the second
    thing on a cold walk that never lets the interpreter go -- ~930ms even
    with the tables. See offload."""
    import zlib

    blob = (blob or "").strip()

    if not blob:
        return None

    try:
        raw = bytes.fromhex(blob)
    except ValueError:
        return blob

    for key, decrypt in zip(QRC_KEYS, (True, False, True)):
        raw = _qrc_des(raw, key, decrypt)

    try:
        text = zlib.decompress(raw)
    except Exception:
        return None

    return text.decode("utf-8-sig", "replace")
