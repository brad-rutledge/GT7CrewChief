"""Salsa20 stream cipher (pure Python), used to decrypt GT7 telemetry packets.

If pycryptodome is installed it is used instead because it is much faster,
but the pure-Python version is plenty for 60 packets per second.
"""

from __future__ import annotations

import struct

try:  # pragma: no cover - depends on environment
    from Crypto.Cipher import Salsa20 as _CryptoSalsa20
except ImportError:  # pragma: no cover
    _CryptoSalsa20 = None

_MASK = 0xFFFFFFFF
_SIGMA = (0x61707865, 0x3320646E, 0x79622D32, 0x6B206574)  # "expand 32-byte k"


def _rotl(v: int, c: int) -> int:
    return ((v << c) & _MASK) | (v >> (32 - c))


def _block(key_words: tuple, nonce_words: tuple, counter: int) -> bytes:
    k = key_words
    state = [
        _SIGMA[0], k[0], k[1], k[2],
        k[3], _SIGMA[1], nonce_words[0], nonce_words[1],
        counter & _MASK, (counter >> 32) & _MASK, _SIGMA[2], k[4],
        k[5], k[6], k[7], _SIGMA[3],
    ]
    x = list(state)
    for _ in range(10):
        # Column round
        for a, b, c, d in ((0, 4, 8, 12), (5, 9, 13, 1), (10, 14, 2, 6), (15, 3, 7, 11)):
            x[b] ^= _rotl((x[a] + x[d]) & _MASK, 7)
            x[c] ^= _rotl((x[b] + x[a]) & _MASK, 9)
            x[d] ^= _rotl((x[c] + x[b]) & _MASK, 13)
            x[a] ^= _rotl((x[d] + x[c]) & _MASK, 18)
        # Row round
        for a, b, c, d in ((0, 1, 2, 3), (5, 6, 7, 4), (10, 11, 8, 9), (15, 12, 13, 14)):
            x[b] ^= _rotl((x[a] + x[d]) & _MASK, 7)
            x[c] ^= _rotl((x[b] + x[a]) & _MASK, 9)
            x[d] ^= _rotl((x[c] + x[b]) & _MASK, 13)
            x[a] ^= _rotl((x[d] + x[c]) & _MASK, 18)
    return struct.pack("<16I", *(((x[i] + state[i]) & _MASK) for i in range(16)))


def salsa20_xor_pure(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Encrypt/decrypt ``data`` with Salsa20/20 (pure Python)."""
    if len(key) != 32 or len(nonce) != 8:
        raise ValueError("Salsa20 needs a 32-byte key and an 8-byte nonce")
    key_words = struct.unpack("<8I", key)
    nonce_words = struct.unpack("<2I", nonce)
    out = bytearray(len(data))
    for block_index, offset in enumerate(range(0, len(data), 64)):
        stream = _block(key_words, nonce_words, block_index)
        chunk = data[offset:offset + 64]
        for i, byte in enumerate(chunk):
            out[offset + i] = byte ^ stream[i]
    return bytes(out)


def salsa20_xor(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Encrypt/decrypt ``data`` with Salsa20/20, using pycryptodome when available."""
    if _CryptoSalsa20 is not None:
        return _CryptoSalsa20.new(key=key, nonce=nonce).decrypt(data)
    return salsa20_xor_pure(key, nonce, data)
