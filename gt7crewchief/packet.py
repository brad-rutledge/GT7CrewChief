"""Decoding of Gran Turismo 7 "Simulator Interface" telemetry packets.

The PS5 sends a 296-byte (0x128) Salsa20-encrypted packet ~60 times a second
once it has received a heartbeat. Field offsets come from the community
reverse-engineering of the format.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntFlag

from .salsa20 import salsa20_xor

KEY = b"Simulator Interface Packet GT7 ver 0.0"[:32]
MAGIC = 0x47375330  # "G7S0"
IV_OFFSET = 0x40

# Each heartbeat byte selects a packet format. They differ in size and in the
# constant XOR-ed into the nonce. "B" adds steering and motion data (GT7 1.42+).
PACKET_SIZE_A = 0x128  # 296 bytes
PACKET_SIZE_B = 0x13C  # 316 bytes
PACKET_SIZE_TILDE = 0x158  # 344 bytes
PACKET_SIZE = PACKET_SIZE_A
FORMATS = {  # heartbeat -> (size, nonce xor)
    b"A": (PACKET_SIZE_A, 0xDEADBEAF),
    b"B": (PACKET_SIZE_B, 0xDEADBEEF),
    b"~": (PACKET_SIZE_TILDE, 0x55FABB4F),
}
_BY_SIZE = {size: xor for size, xor in FORMATS.values()}
IV_XOR = FORMATS[b"A"][1]


class Flags(IntFlag):
    CAR_ON_TRACK = 1 << 0
    PAUSED = 1 << 1
    LOADING = 1 << 2
    IN_GEAR = 1 << 3
    HAS_TURBO = 1 << 4
    REV_LIMIT_ALERT = 1 << 5
    HAND_BRAKE = 1 << 6
    LIGHTS = 1 << 7
    HIGH_BEAM = 1 << 8
    LOW_BEAM = 1 << 9
    ASM_ACTIVE = 1 << 10
    TCS_ACTIVE = 1 << 11


@dataclass
class Telemetry:
    position: tuple[float, float, float]  # x, y (up), z in metres
    velocity: tuple[float, float, float]
    rotation: tuple[float, float, float]
    angular_velocity: tuple[float, float, float]  # rad/s, y is yaw
    body_height: float
    engine_rpm: float
    fuel_level: float
    fuel_capacity: float
    speed_mps: float
    boost: float
    oil_pressure: float
    water_temp: float
    oil_temp: float
    tyre_temps: tuple[float, float, float, float]  # FL, FR, RL, RR (deg C)
    packet_id: int
    current_lap: int
    total_laps: int
    best_lap_ms: int
    last_lap_ms: int
    time_of_day_ms: int
    start_position: int
    cars_in_race: int
    rpm_alert_min: int
    rpm_alert_max: int
    max_speed: int
    flags: Flags
    gear: int
    suggested_gear: int
    throttle: float  # 0..1
    brake: float  # 0..1
    wheel_rps: tuple[float, float, float, float]
    tyre_radius: tuple[float, float, float, float]
    suspension_height: tuple[float, float, float, float]
    clutch: float
    clutch_engagement: float
    car_code: int
    # Only in "B"/"~" packets (None for "A"):
    steering: float | None = None  # steering wheel angle, radians
    sway: float | None = None
    heave: float | None = None
    surge: float | None = None

    @property
    def speed_kph(self) -> float:
        return self.speed_mps * 3.6

    @property
    def on_track(self) -> bool:
        return bool(self.flags & Flags.CAR_ON_TRACK)

    @property
    def paused(self) -> bool:
        return bool(self.flags & Flags.PAUSED)

    @property
    def loading(self) -> bool:
        return bool(self.flags & Flags.LOADING)

    @property
    def active(self) -> bool:
        """True when the car is on track and the game is running normally."""
        return self.on_track and not self.paused and not self.loading


class PacketError(ValueError):
    pass


def make_nonce(iv1: int, xor: int = IV_XOR) -> bytes:
    iv2 = (iv1 ^ xor) & 0xFFFFFFFF
    return struct.pack("<II", iv2, iv1)


def decrypt(data: bytes) -> bytes:
    """Decrypt a raw UDP payload (any format, picked by size). Raises PacketError if invalid."""
    if len(data) < PACKET_SIZE_A:
        raise PacketError(f"packet too short ({len(data)} bytes)")
    size = max((s for s in _BY_SIZE if s <= len(data)), default=PACKET_SIZE_A)
    data = data[:size]
    (iv1,) = struct.unpack_from("<I", data, IV_OFFSET)
    plain = salsa20_xor(KEY, make_nonce(iv1, _BY_SIZE[size]), data)
    (magic,) = struct.unpack_from("<I", plain, 0)
    if magic != MAGIC:
        raise PacketError("bad magic (wrong key/heartbeat or not a GT7 packet)")
    return plain


def encrypt(plain: bytes, iv1: int) -> bytes:
    """Encrypt a plaintext packet the way the PS5 does (used by the simulator/tests)."""
    if len(plain) not in _BY_SIZE:
        raise PacketError("plaintext must be an A, B or ~ packet size")
    cipher = bytearray(salsa20_xor(KEY, make_nonce(iv1, _BY_SIZE[len(plain)]), plain))
    struct.pack_into("<I", cipher, IV_OFFSET, iv1)
    return bytes(cipher)


def _f(buf: bytes, off: int, n: int = 1):
    vals = struct.unpack_from(f"<{n}f", buf, off)
    return vals if n > 1 else vals[0]


def parse(plain: bytes) -> Telemetry:
    """Parse a decrypted packet."""
    u8 = lambda off: plain[off]  # noqa: E731
    i16 = lambda off: struct.unpack_from("<h", plain, off)[0]  # noqa: E731
    i32 = lambda off: struct.unpack_from("<i", plain, off)[0]  # noqa: E731
    gears = u8(0x90)
    extra = {}
    if len(plain) >= PACKET_SIZE_B:
        extra = dict(steering=_f(plain, 0x128), sway=_f(plain, 0x130),
                     heave=_f(plain, 0x134), surge=_f(plain, 0x138))
    return Telemetry(
        angular_velocity=_f(plain, 0x2C, 3),
        position=_f(plain, 0x04, 3),
        velocity=_f(plain, 0x10, 3),
        rotation=_f(plain, 0x1C, 3),
        body_height=_f(plain, 0x38),
        engine_rpm=_f(plain, 0x3C),
        fuel_level=_f(plain, 0x44),
        fuel_capacity=_f(plain, 0x48),
        speed_mps=_f(plain, 0x4C),
        boost=_f(plain, 0x50) - 1.0,
        oil_pressure=_f(plain, 0x54),
        water_temp=_f(plain, 0x58),
        oil_temp=_f(plain, 0x5C),
        tyre_temps=_f(plain, 0x60, 4),
        packet_id=i32(0x70),
        current_lap=i16(0x74),
        total_laps=i16(0x76),
        best_lap_ms=i32(0x78),
        last_lap_ms=i32(0x7C),
        time_of_day_ms=i32(0x80),
        start_position=i16(0x84),
        cars_in_race=i16(0x86),
        rpm_alert_min=i16(0x88),
        rpm_alert_max=i16(0x8A),
        max_speed=i16(0x8C),
        flags=Flags(struct.unpack_from("<H", plain, 0x8E)[0] & 0xFFF),
        gear=gears & 0x0F,
        suggested_gear=gears >> 4,
        throttle=u8(0x91) / 255.0,
        brake=u8(0x92) / 255.0,
        wheel_rps=_f(plain, 0xA4, 4),
        tyre_radius=_f(plain, 0xB4, 4),
        suspension_height=_f(plain, 0xC4, 4),
        clutch=_f(plain, 0xF4),
        clutch_engagement=_f(plain, 0xF8),
        car_code=i32(0x124),
        **extra,
    )


def decode(data: bytes) -> Telemetry:
    """Decrypt and parse a raw UDP payload."""
    return parse(decrypt(data))


def build_plaintext(**fields) -> bytes:
    """Build a plaintext packet from keyword fields (simulator/tests helper)."""
    fmt = fields.get("format", b"A")
    buf = bytearray(FORMATS[fmt][0])
    struct.pack_into("<I", buf, 0, MAGIC)
    g = fields.get

    def pf(off, *vals):
        struct.pack_into(f"<{len(vals)}f", buf, off, *vals)

    pf(0x04, *g("position", (0.0, 0.0, 0.0)))
    pf(0x10, *g("velocity", (0.0, 0.0, 0.0)))
    pf(0x1C, *g("rotation", (0.0, 0.0, 0.0)))
    pf(0x2C, *g("angular_velocity", (0.0, 0.0, 0.0)))
    pf(0x38, g("body_height", 0.0))
    pf(0x3C, g("engine_rpm", 0.0))
    pf(0x44, g("fuel_level", 100.0))
    pf(0x48, g("fuel_capacity", 100.0))
    pf(0x4C, g("speed_mps", 0.0))
    pf(0x50, g("boost", 0.0) + 1.0)
    pf(0x54, g("oil_pressure", 0.0))
    pf(0x58, g("water_temp", 85.0))
    pf(0x5C, g("oil_temp", 100.0))
    pf(0x60, *g("tyre_temps", (60.0, 60.0, 60.0, 60.0)))
    struct.pack_into("<i", buf, 0x70, g("packet_id", 0))
    struct.pack_into("<h", buf, 0x74, g("current_lap", 0))
    struct.pack_into("<h", buf, 0x76, g("total_laps", 0))
    struct.pack_into("<i", buf, 0x78, g("best_lap_ms", -1))
    struct.pack_into("<i", buf, 0x7C, g("last_lap_ms", -1))
    struct.pack_into("<i", buf, 0x80, g("time_of_day_ms", 0))
    struct.pack_into("<h", buf, 0x84, g("start_position", -1))
    struct.pack_into("<h", buf, 0x86, g("cars_in_race", -1))
    struct.pack_into("<h", buf, 0x88, g("rpm_alert_min", 7000))
    struct.pack_into("<h", buf, 0x8A, g("rpm_alert_max", 8000))
    struct.pack_into("<h", buf, 0x8C, g("max_speed", 300))
    struct.pack_into("<H", buf, 0x8E, int(g("flags", Flags.CAR_ON_TRACK)))
    buf[0x90] = (g("gear", 0) & 0x0F) | ((g("suggested_gear", 15) & 0x0F) << 4)
    buf[0x91] = int(round(g("throttle", 0.0) * 255))
    buf[0x92] = int(round(g("brake", 0.0) * 255))
    pf(0xA4, *g("wheel_rps", (0.0, 0.0, 0.0, 0.0)))
    pf(0xB4, *g("tyre_radius", (0.33, 0.33, 0.33, 0.33)))
    pf(0xC4, *g("suspension_height", (0.0, 0.0, 0.0, 0.0)))
    pf(0xF4, g("clutch", 0.0))
    pf(0xF8, g("clutch_engagement", 1.0))
    struct.pack_into("<i", buf, 0x124, g("car_code", 0))
    if len(buf) >= PACKET_SIZE_B:
        pf(0x128, g("steering", 0.0) or 0.0)
        pf(0x130, g("sway", 0.0) or 0.0, g("heave", 0.0) or 0.0, g("surge", 0.0) or 0.0)
    return bytes(buf)
