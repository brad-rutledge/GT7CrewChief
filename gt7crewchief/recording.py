"""Record raw (still encrypted) packets to a file and play them back later.

File format: repeated records of ``<float64 timestamp><uint16 length><payload>``.
"""

from __future__ import annotations

import struct
import time
from collections.abc import Iterator

from .packet import PacketError, Telemetry, decode

_HEADER = struct.Struct("<dH")


class Recorder:
    def __init__(self, path: str):
        self.f = open(path, "ab")
        self.t0 = time.monotonic()

    def write(self, data: bytes) -> None:
        self.f.write(_HEADER.pack(time.monotonic() - self.t0, len(data)))
        self.f.write(data)

    def close(self) -> None:
        self.f.close()


def read_raw(path: str) -> Iterator[tuple[float, bytes]]:
    with open(path, "rb") as f:
        while True:
            header = f.read(_HEADER.size)
            if len(header) < _HEADER.size:
                return
            ts, length = _HEADER.unpack(header)
            data = f.read(length)
            if len(data) < length:
                return
            yield ts, data


def replay(path: str, speed: float = 1.0) -> Iterator[Telemetry]:
    """Yield decoded telemetry from a recording. ``speed=0`` means as fast as possible."""
    start = time.monotonic()
    for ts, data in read_raw(path):
        if speed > 0:
            delay = ts / speed - (time.monotonic() - start)
            if delay > 0:
                time.sleep(delay)
        try:
            yield decode(data)
        except PacketError:
            continue
