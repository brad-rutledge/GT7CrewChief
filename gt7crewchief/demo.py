"""Build a demo database: three practice sessions at (test-layout) Mount Panorama.

The sessions use three different setups and a driver who improves through the
day, so every part of the portal has something to show: lap comparisons,
sector and corner analysis, coaching, handling balance and tuning advice.
"""

from __future__ import annotations

import time

from . import panorama
from .lapsim import Car, Driver, LapSimulator
from .logger import LapLogger
from .store import Store

SETUPS = [
    ("Baseline", "Out-of-the-box GT3 setup.", {
        "ride_height_f": 68, "ride_height_r": 72, "downforce_f": 350, "downforce_r": 650,
        "arb_f": 7, "arb_r": 4, "lsd_accel": 20, "top_speed": 285, "brake_balance": -2,
        "nat_freq_f": 3.10, "nat_freq_r": 3.20, "tcs": 0,
    }),
    ("More front aero + longer gearing", "Crew chief suggestions applied: +front downforce, "
     "+top speed, raised ride height.", {
        "ride_height_f": 76, "ride_height_r": 80, "downforce_f": 400, "downforce_r": 650,
        "arb_f": 7, "arb_r": 4, "lsd_accel": 20, "top_speed": 300, "brake_balance": -2,
        "nat_freq_f": 3.10, "nat_freq_r": 3.20, "tcs": 0,
    }),
    ("Race trim", "Softer bars, more LSD and TCS 1 for traction; gearing for 310 km/h.", {
        "ride_height_f": 76, "ride_height_r": 80, "downforce_f": 410, "downforce_r": 640,
        "arb_f": 5, "arb_r": 5, "lsd_accel": 25, "top_speed": 310, "brake_balance": -1,
        "nat_freq_f": 3.10, "nat_freq_r": 3.20, "tcs": 1,
    }),
]

# Each session: (setup index, laps, driver)
DRIVERS = [
    Driver(skill=0.965, consistency=0.020, weak={
        "The Chase": (0.95, 0.78, 0.95), "Forrest's Elbow": (0.97, 0.95, 0.80),
        "McPhillamy Park": (0.92, 1.0, 1.0), "Murray's Corner": (1.0, 0.84, 0.9)}),
    Driver(skill=0.972, consistency=0.016, weak={
        "The Chase": (0.97, 0.84, 1.0), "Forrest's Elbow": (0.98, 0.97, 0.86),
        "McPhillamy Park": (0.95, 1.0, 1.0), "Murray's Corner": (1.0, 0.90, 0.95)}),
    Driver(skill=0.978, consistency=0.013, weak={
        "The Chase": (0.98, 0.90, 1.0), "Forrest's Elbow": (0.99, 1.0, 0.92),
        "McPhillamy Park": (0.97, 1.0, 1.0)}),
]
LAPS = [8, 8, 6]


def build_demo(path: str, progress=print) -> Store:
    store = Store(path)
    track = panorama.build()
    store.add_track(track)
    car = Car()
    setup_ids = [store.add_setup(name, params, car.name, notes) for name, notes, params in SETUPS]
    day = time.time() - 3 * 86400
    for k, (driver, laps) in enumerate(zip(DRIVERS, LAPS)):
        name, _, params = SETUPS[k]
        progress(f"Session {k + 1}: {laps} laps with setup '{name}'...")
        start = day + k * 5400
        logger = LapLogger(store, source="demo", setup_id=setup_ids[k], car_name=car.name,
                           clock=lambda: start)
        sim = LapSimulator(track, car, params, driver, seed=100 + k)
        for tel in sim.telemetry(laps, fuel_start=100.0):
            logger.feed(tel, now=start + tel.time_of_day_ms / 1000)
        logger.close()
        store.update_session(logger.session_id, notes=SETUPS[k][1])
    return store
