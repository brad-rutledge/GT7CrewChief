"""A fake PS5 that runs a simple race, so you can try the crew chief without a console.

Run ``gt7crewchief simulate`` in one terminal and
``gt7crewchief run --ps-ip 127.0.0.1`` in another.
"""

from __future__ import annotations

import math
import random
import socket
import time
from collections.abc import Iterator

from .packet import Flags, build_plaintext, encrypt

RATE_HZ = 60


def simulate_race(total_laps: int = 5, lap_time_s: float = 30.0, tank_l: float = 40.0,
                  fuel_per_lap: float = 11.0, grid: tuple[int, int] = (4, 12),
                  seed: int | None = 1) -> Iterator[bytes]:
    """Yield plaintext packets (60 per simulated second) for a short race with a pit stop."""
    rng = random.Random(seed)
    packet_id = 0
    fuel = tank_l
    best = -1
    last = -1
    tyre = [45.0, 45.0, 45.0, 45.0]

    def frame(lap: int, speed: float, flags=Flags.CAR_ON_TRACK, gear=3, throttle=0.0):
        nonlocal packet_id
        packet_id += 1
        return build_plaintext(
            packet_id=packet_id, current_lap=lap, total_laps=total_laps,
            best_lap_ms=best, last_lap_ms=last, fuel_level=fuel, fuel_capacity=100.0,
            speed_mps=speed, engine_rpm=2000 + speed * 60, gear=gear, throttle=throttle,
            tyre_temps=tuple(tyre), flags=flags | Flags.IN_GEAR,
            start_position=grid[0] if lap == 0 else -1,
            cars_in_race=grid[1] if lap == 0 else -1,
        )

    # 3 seconds on the grid
    for _ in range(3 * RATE_HZ):
        yield frame(0, 0.0, gear=1)

    lap = 1
    while lap <= total_laps:
        this_lap_s = lap_time_s * rng.uniform(0.98, 1.03) * (1.06 if lap == 1 else 1.0)
        frames = int(this_lap_s * RATE_HZ)
        laps_left = total_laps - lap + 1
        # Pit if we can't finish the race and won't make it through next lap either.
        pit_this_lap = lap < total_laps and fuel < fuel_per_lap * min(laps_left, 2.2)
        for i in range(frames):
            phase = i / frames
            speed = 45 + 20 * math.sin(phase * 2 * math.pi * 4)
            fuel = max(0.0, fuel - fuel_per_lap / frames)
            target = 85 + (20 if lap == 3 and 0.3 < phase < 0.5 else 0)  # overheat burst on lap 3
            tyre = [tt + (target + k - tt) * 0.01 for k, tt in enumerate(tyre)]
            yield frame(lap, speed, gear=4, throttle=0.8)
            if pit_this_lap and i == frames - 2 * RATE_HZ:
                # Pull in, stop, and refuel over ~4 seconds.
                for _ in range(RATE_HZ):
                    yield frame(lap, 0.0, gear=1)
                while fuel < tank_l:
                    fuel = min(tank_l, fuel + 0.15)
                    yield frame(lap, 0.0, gear=1)
                for _ in range(RATE_HZ):
                    yield frame(lap, 0.0, gear=1)
        last = int(this_lap_s * 1000)
        best = last if best < 0 else min(best, last)
        lap += 1
    # Cool-down after the flag
    for _ in range(5 * RATE_HZ):
        yield frame(total_laps + 1, 20.0, gear=2)


def panorama_session(total_laps: int = 5, seed: int | None = 1, **_ignored) -> Iterator[bytes]:
    """Plaintext packets for a realistic GT3 car lapping the test Mount Panorama."""
    from . import panorama
    from .demo import DRIVERS, SETUPS
    from .lapsim import Car, LapSimulator
    sim = LapSimulator(panorama.build(), Car(), SETUPS[0][2], DRIVERS[1], seed=seed or 1)
    for t in sim.telemetry(total_laps, fuel_start=100.0):
        yield build_plaintext(**{**t.__dict__, "format": b"B"})


def serve(host: str = "0.0.0.0", heartbeat_port: int = 33739, telemetry_port: int = 33740,
          speed: float = 1.0, loop: bool = True, track: str = "oval", **race_kwargs) -> None:
    """Wait for a heartbeat, then stream encrypted packets to whoever sent it."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, heartbeat_port))
    print(f"Simulator: waiting for a heartbeat on UDP {heartbeat_port}...")
    _, addr = sock.recvfrom(64)
    target = (addr[0], telemetry_port)
    print(f"Simulator: streaming to {target[0]}:{target[1]}")
    sock.setblocking(False)
    interval = 1.0 / (RATE_HZ * speed)
    while True:
        next_t = time.monotonic()
        source = panorama_session(**race_kwargs) if track == "panorama" else simulate_race(**race_kwargs)
        for plain in source:
            iv = random.getrandbits(32)
            sock.sendto(encrypt(plain, iv), target)
            try:
                while True:
                    sock.recvfrom(64)  # drain heartbeats
            except BlockingIOError:
                pass
            next_t += interval
            delay = next_t - time.monotonic()
            if delay > 0:
                time.sleep(delay)
        if not loop:
            return
        print("Simulator: race over, starting another one")
