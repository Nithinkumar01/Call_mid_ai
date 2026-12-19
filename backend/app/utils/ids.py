"""Identifier helpers."""

from __future__ import annotations

import os
import time
import uuid

_48_BITS = (1 << 48) - 1
_12_BITS = (1 << 12) - 1
_62_BITS = (1 << 62) - 1


def uuid7() -> uuid.UUID:
    """Return a version-7 UUID (RFC 9562): 48-bit Unix-ms timestamp followed by random bits.

    Time-ordered keys keep B-tree inserts append-mostly (better index locality than uuid4)
    while remaining unguessable. Python's stdlib only gains ``uuid.uuid7`` in 3.14, and the
    runtime image uses 3.12, so it is implemented here.
    """
    unix_ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")  # 80 random bits
    rand_a = (rand >> 62) & _12_BITS
    rand_b = rand & _62_BITS
    value = (
        ((unix_ms & _48_BITS) << 80)
        | (0x7 << 76)  # version
        | (rand_a << 64)
        | (0b10 << 62)  # RFC 4122/9562 variant
        | rand_b
    )
    return uuid.UUID(int=value)
