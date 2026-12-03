import os
import struct

import pytest

from gt7crewchief import packet, salsa20
from gt7crewchief.packet import Flags


def test_pure_salsa20_matches_reference():
    Crypto = pytest.importorskip("Crypto.Cipher.Salsa20")
    key, nonce = os.urandom(32), os.urandom(8)
    data = os.urandom(296)
    expected = Crypto.new(key=key, nonce=nonce).encrypt(data)
    assert salsa20.salsa20_xor_pure(key, nonce, data) == expected


def test_salsa20_known_vector():
    # Salsa20/20 with all-zero key and nonce: first keystream bytes (eSTREAM set 1-style check)
    out = salsa20.salsa20_xor_pure(bytes(32), bytes(8), bytes(8))
    assert out.hex() == "9a97f65b9b4c721b"


def test_roundtrip_encrypt_decode():
    plain = packet.build_plaintext(
        current_lap=3, total_laps=10, fuel_level=42.5, speed_mps=50.0, gear=4,
        suggested_gear=5, throttle=1.0, tyre_temps=(80.0, 81.0, 82.0, 83.0),
        last_lap_ms=92456, best_lap_ms=91000,
        flags=Flags.CAR_ON_TRACK | Flags.TCS_ACTIVE, car_code=1234,
    )
    raw = packet.encrypt(plain, iv1=0x12345678)
    assert raw[:4] != plain[:4]  # actually encrypted
    t = packet.decode(raw)
    assert t.current_lap == 3 and t.total_laps == 10
    assert t.fuel_level == pytest.approx(42.5)
    assert t.speed_kph == pytest.approx(180.0)
    assert t.gear == 4 and t.suggested_gear == 5
    assert t.throttle == pytest.approx(1.0)
    assert t.tyre_temps == pytest.approx((80.0, 81.0, 82.0, 83.0))
    assert t.last_lap_ms == 92456 and t.best_lap_ms == 91000
    assert t.on_track and not t.paused and t.active
    assert t.flags & Flags.TCS_ACTIVE
    assert t.car_code == 1234


def test_rejects_garbage():
    with pytest.raises(packet.PacketError):
        packet.decode(os.urandom(packet.PACKET_SIZE))
    with pytest.raises(packet.PacketError):
        packet.decode(b"short")


def test_nonce_layout():
    nonce = packet.make_nonce(1)
    assert struct.unpack("<II", nonce) == (1 ^ 0xDEADBEAF, 1)
