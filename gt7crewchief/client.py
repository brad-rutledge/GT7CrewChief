"""UDP client that talks to the PS5.

GT7 only streams telemetry to a client that sends it a heartbeat. We send the
single byte ``A`` to the PS5 on port 33739 and the game answers with packets
on port 33740 (about 60 per second). The heartbeat must be repeated, otherwise
the PS5 stops sending after ~100 packets.
"""

from __future__ import annotations

import socket
import time
from collections.abc import Iterator

from .packet import PacketError, Telemetry, decode

SEND_PORT = 33739  # PS5 listens here for the heartbeat
RECEIVE_PORT = 33740  # we listen here for telemetry
HEARTBEAT = b"A"
HEARTBEAT_INTERVAL_S = 1.0


class TelemetryClient:
    def __init__(self, ps_ip: str, receive_port: int = RECEIVE_PORT,
                 send_port: int = SEND_PORT, timeout: float = 2.0, recorder=None):
        self.ps_ip = ps_ip
        self.send_port = send_port
        self.recorder = recorder
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if ps_ip.endswith(".255"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self.sock.bind(("0.0.0.0", receive_port))
        self.sock.settimeout(timeout)
        self._last_heartbeat = 0.0
        self.bad_packets = 0
        self.source: str | None = None

    def heartbeat(self, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last_heartbeat >= HEARTBEAT_INTERVAL_S:
            self.sock.sendto(HEARTBEAT, (self.ps_ip, self.send_port))
            self._last_heartbeat = now

    def packets(self) -> Iterator[Telemetry | None]:
        """Yield telemetry forever. Yields ``None`` when nothing arrives for ``timeout``."""
        self.heartbeat(force=True)
        while True:
            self.heartbeat()
            try:
                data, addr = self.sock.recvfrom(4096)
            except socket.timeout:
                self.heartbeat(force=True)
                yield None
                continue
            self.source = addr[0]
            if self.recorder is not None:
                self.recorder.write(data)
            try:
                yield decode(data)
            except PacketError:
                self.bad_packets += 1

    def close(self) -> None:
        self.sock.close()
