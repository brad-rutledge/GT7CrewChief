"""A simple vehicle + driver simulator that produces realistic GT7-style telemetry.

It computes a friction-limited speed profile around a track (grip with aero,
braking, power, drag, gradient, top-speed limiter), then adds a human driver
whose braking points, corner speeds and throttle application vary from lap to
lap, with some consistent weak spots. The car's handling (understeer,
wheelspin, lock-ups, bottoming, gearing) responds to the setup.

Used for the demo database and for ``gt7crewchief simulate --track panorama``.
"""

from __future__ import annotations

import math
import random
from collections.abc import Iterator
from dataclasses import dataclass, field

from . import setup as setup_mod
from .packet import Flags, Telemetry, build_plaintext, parse
from .track import Track, curvature, smooth

G = 9.81
RHO = 1.2
RATE_HZ = 60
REDLINE = 8800
BUMP_STOP_M = 0.037  # body height where the chassis bottoms out


@dataclass
class Car:
    name: str = "GT3 Test Car"
    car_code: int = 3456
    mass: float = 1300.0
    power_w: float = 405_000.0
    mu: float = 1.42  # tyre friction coefficient
    wheelbase: float = 2.7
    steer_ratio: float = 13.0
    gears: int = 6


@dataclass
class Driver:
    """How a (simulated) driver behaves at each corner, as factors of the car's limit.

    ``weak`` maps corner name -> (grip, brake, exit) multipliers, applied on top of
    random lap-to-lap variation with standard deviation ``consistency``.
    """
    skill: float = 0.975
    consistency: float = 0.018
    weak: dict[str, tuple[float, float, float]] = field(default_factory=dict)


@dataclass
class Handling:
    """Car behaviour derived from the setup."""
    k_us_low: float  # understeer gradient (deg/g) at low speed
    k_us_high: float  # at high speed (aero dominated)
    cla: float  # downforce coefficient * area
    cda: float  # drag coefficient * area
    traction: float  # rear traction factor on exits
    lock_front: float  # front lock-up tendency under heavy braking
    lock_rear: float
    v_top: float  # m/s at the limiter in top gear
    ride_f: float  # static ride height (m)
    ride_r: float
    power: float  # watts after restrictor
    nat_freq: float  # average spring natural frequency (Hz)

    @classmethod
    def from_setup(cls, car: Car, s: dict) -> "Handling":
        s = setup_mod.normalise(s)
        df_f, df_r = s["downforce_f"], s["downforce_r"]
        aero_bal = df_f / (df_f + df_r)  # ~0.35 is neutral for this car
        k_low = 1.2 + 0.25 * (s["arb_f"] - s["arb_r"]) + 0.02 * (s["lsd_accel"] - 20) \
            - 0.15 * (s["camber_f"] - 3.0) + 0.3 * (s["nat_freq_f"] - s["nat_freq_r"])
        k_high = k_low + (0.40 - aero_bal) * 22.0
        traction = 1.0 + 0.006 * (s["lsd_accel"] - 20) - 0.03 * (s["arb_r"] - 5) + 0.05 * s["tcs"] / 5
        return cls(
            k_us_low=k_low,
            k_us_high=k_high,
            cla=(df_f + df_r) * 0.0032,
            cda=0.85 + (df_f + df_r) * 0.00030,
            traction=traction,
            lock_front=max(0.0, -s["brake_balance"]) * 0.25 + 0.05,
            lock_rear=max(0.0, s["brake_balance"]) * 0.25,
            v_top=s["top_speed"] / 3.6,
            ride_f=s["ride_height_f"] / 1000,
            ride_r=s["ride_height_r"] / 1000,
            power=car.power_w * s["power_restrictor"] / 100,
            nat_freq=(s["nat_freq_f"] + s["nat_freq_r"]) / 2,
        )

    def k_us(self, v: float) -> float:
        f = min(1.0, max(0.0, (v - 25) / 35))  # blend low -> high between 90 and 216 km/h
        return self.k_us_low + (self.k_us_high - self.k_us_low) * f


@dataclass
class SimLap:
    """One lap on a 1 m distance grid, ready to be sampled in time."""
    s: list[float]
    v: list[float]
    t: list[float]
    throttle: list[float]
    brake: list[float]
    kappa: list[float]
    rear_slip: list[float]
    front_slip: list[float]
    lap_time: float


class LapSimulator:
    def __init__(self, track: Track, car: Car | None = None, setup: dict | None = None,
                 driver: Driver | None = None, seed: int = 1):
        self.track = track
        self.car = car or Car()
        self.setup = setup_mod.normalise(setup or {})
        self.h = Handling.from_setup(self.car, self.setup)
        self.driver = driver or Driver()
        self.rng = random.Random(seed)
        self._prepare()

    # ------------------------------------------------------------------ track prep
    def _prepare(self) -> None:
        tr = self.track
        n = int(tr.length)
        self.n = n
        pts = [tr.point_at(i) for i in range(n)]
        self.pts = pts
        # Racing line curvature: the line uses the track width, opening corners up.
        k_centre = curvature(pts, 1.0, span=4)
        self.kappa = smooth(smooth(k_centre, 31), 15)
        elev = [p[1] for p in pts]
        self.grade = [(elev[(i + 3) % n] - elev[(i - 3) % n]) / 6 for i in range(n)]
        e2 = smooth([(elev[(i + 8) % n] - 2 * elev[i] + elev[(i - 8) % n]) / 64 for i in range(n)], 9)
        self.vert_curv = e2  # 1/m; positive = compression (dip), negative = crest
        self.heading = [math.atan2(pts[(i + 1) % n][2] - pts[i][2], pts[(i + 1) % n][0] - pts[i][0])
                        for i in range(n)]

    # ------------------------------------------------------------------ physics
    def _limits(self, v: float, i: int, grip: float):
        car, h = self.car, self.h
        aero = 0.5 * RHO * h.cla * v * v
        load = car.mass * G + aero
        k = h.k_us(v)
        # Grip penalty when the car is out of balance (too much under- or oversteer).
        balance = 1.0 - 0.018 * max(0.0, k - 1.0) - 0.045 * max(0.0, -k)
        a_lat = car.mu * load / car.mass * grip * balance
        drag = 0.5 * RHO * h.cda * v * v / car.mass
        a_brake = car.mu * 1.08 * load / car.mass
        traction = car.mu * 0.56 * (car.mass * G + 0.6 * aero) / car.mass * min(1.15, h.traction)
        a_power = min(h.power / (car.mass * max(v, 5.0)), traction)
        return a_lat, a_brake, a_power, drag, G * self.grade[i] + 0.012 * G

    def _zones(self, lap_index: int):
        """Per-metre driver factors for this lap."""
        n, d = self.n, self.driver
        grip = [d.skill] * n
        brake = [0.97] * n
        exit_ = [1.0] * n
        corners = self.track.corners
        for ci, c in enumerate(corners):
            g, b, e = d.weak.get(c.name, (1.0, 1.0, 1.0))
            jitter = lambda: self.rng.gauss(0, d.consistency)  # noqa: E731
            g = min(1.0, g * (1 + jitter()) * d.skill)
            b = min(1.0, b * (1 + 2.5 * jitter()) * 0.97)
            e = min(1.0, e * (1 + 2.5 * jitter()))
            prev_end = corners[ci - 1].end if ci > 0 else corners[-1].end - self.track.length
            for s in range(int(max(prev_end, c.apex - 400)), int(c.apex)):
                brake[s % n] = b
            for s in range(int(c.start - 20), int(c.end + 20)):
                grip[s % n] = g
            for s in range(int(c.apex), int(c.end + 120)):
                exit_[s % n] = min(exit_[s % n], e)
        return grip, brake, exit_

    def lap(self, lap_index: int = 0, v_start: float | None = None) -> SimLap:
        n = self.n
        grip, brake_f, exit_f = self._zones(lap_index)
        h = self.h
        v_corner = []
        for i in range(n):
            k = abs(self.kappa[i])
            v = h.v_top
            for _ in range(4):  # fixed point: lateral limit depends on aero (speed)
                a_lat = self._limits(v, i, grip[i])[0]
                v = min(h.v_top, math.sqrt(a_lat / k) if k > 1e-6 else h.v_top)
            v_corner.append(v)
        # Periodic profile: run forward/backward passes twice round the loop.
        v = list(v_corner)
        if v_start is not None:
            v[0] = min(v[0], v_start)
        for _ in range(2):
            for i in range(1, 2 * n):
                a, b = (i - 1) % n, i % n
                a_lat_max, _, a_pow, drag, resist = self._limits(v[a], a, grip[a])
                use = min(1.0, (v[a] ** 2 * abs(self.kappa[a])) / max(a_lat_max, 1e-6))
                acc = (a_pow * exit_f[a]) * math.sqrt(max(0.0, 1 - use * use)) - drag - resist
                v[b] = min(v_corner[b], math.sqrt(max(1.0, v[a] ** 2 + 2 * acc)))
            for i in range(2 * n - 2, -1, -1):
                a, b = i % n, (i + 1) % n
                a_lat_max, a_brk, _, drag, resist = self._limits(v[b], b, grip[b])
                use = min(1.0, (v[b] ** 2 * abs(self.kappa[b])) / max(a_lat_max, 1e-6))
                dec = a_brk * brake_f[b] * math.sqrt(max(0.0, 1 - use * use)) + drag + resist
                v[a] = min(v[a], math.sqrt(v[b] ** 2 + 2 * dec))
        if v_start is not None:  # standing/rolling start: forward pass from the given speed only
            v[0] = v_start
            for i in range(1, n):
                a_lat_max, _, a_pow, drag, resist = self._limits(v[i - 1], i - 1, grip[i - 1])
                acc = a_pow * exit_f[i - 1] - drag - resist
                v[i] = min(v[i], math.sqrt(max(1.0, v[i - 1] ** 2 + 2 * acc)))
        # Driver inputs from the required acceleration.
        t = [0.0]
        throttle, brake, rslip, fslip = [], [], [], []
        for i in range(n):
            j = (i + 1) % n
            a_req = (v[j] ** 2 - v[i] ** 2) / 2
            a_lat_max, a_brk, a_pow, drag, resist = self._limits(v[i], i, grip[i])
            coast = drag + resist
            if a_req >= -coast:
                thr = min(1.0, max(0.0, (a_req + coast) / max(a_pow, 1e-6)))
                brk = 0.0
            else:
                thr = 0.0
                brk = min(1.0, max(0.0, (-a_req - coast) / max(a_brk - coast, 1e-6)))
            if v[i] >= self.h.v_top * 0.99:
                thr = 1.0  # flat out against the limiter
            throttle.append(thr)
            brake.append(brk)
            # Wheelspin when the driver asks for more power than the rear can take.
            demand = self.h.power / (self.car.mass * max(v[i], 5.0)) * thr * exit_f[i]
            avail = a_pow / max(0.5, min(1.15, self.h.traction))
            excess = max(0.0, demand - avail * self.h.traction * 1.05)
            rslip.append(min(0.35, excess / max(avail, 1e-6) * 0.6 + 0.01 * thr))
            lock = 0.0
            if brk > 0.9 and self.rng.random() < self.h.lock_front * 0.0035:
                lock = -0.2
            fslip.append(lock)
            if i < n - 1:
                t.append(t[-1] + 2.0 / (v[i] + v[j]))
        lap_time = t[-1] + 2.0 / (v[-1] + v[0])
        # spread single-metre lock events into short lock-ups
        for i in range(n):
            if fslip[i] < 0:
                for k in range(1, 25):
                    if brake[(i + k) % n] > 0.5:
                        fslip[(i + k) % n] = min(fslip[(i + k) % n], -0.18)
        throttle = _lowpass(throttle, 8)
        return SimLap(list(range(n)), v, t, throttle, brake, self.kappa, rslip, fslip, lap_time)

    # ------------------------------------------------------------------ telemetry
    def gear_for(self, v: float) -> tuple[int, float]:
        g_max = self.car.gears
        top = self.h.v_top
        first = 26.0  # m/s at redline in 1st
        ratio = (top / first) ** (1 / (g_max - 1))
        for g in range(1, g_max + 1):
            vg = first * ratio ** (g - 1)
            if v < vg * 0.965 or g == g_max:
                return g, min(REDLINE, max(2200.0, REDLINE * v / vg))
        return g_max, REDLINE

    def telemetry(self, laps: int, start_lap: int = 1, total_laps: int = 0,
                  fuel_start: float = 60.0, packet_id: int = 0) -> Iterator[Telemetry]:
        """Telemetry at 60 Hz for ``laps`` flying laps, preceded by a short run-up to the line."""
        car, h, n = self.car, self.h, self.n
        fuel = fuel_start
        tyre = [62.0, 62.0, 60.0, 60.0]
        best_ms, last_ms = -1, -1
        lap_number = start_lap - 1
        sims = [self.lap(i) for i in range(laps)]
        # run-up: last 250 m of the first lap's profile, but slower (out of the pits)
        runup = [(s, min(sims[0].v[s], 45.0)) for s in range(n - 250, n)]
        timeline = []  # (s_index, lap_sim or None, lap_number)
        for s, _ in runup:
            timeline.append((s, None, lap_number))
        for k, sim in enumerate(sims):
            for s in range(n):
                timeline.append((s, sim, lap_number + 1 + k))
        # slow-down after the final line, so the last lap is completed and published
        rundown = {s: max(20.0, sims[-1].v[s] * (1 - s / 300)) for s in range(200)}
        for s in range(200):
            timeline.append((s, None, lap_number + 1 + laps))
        # Convert the distance grid into 60 Hz samples.
        times = []
        tt = 0.0
        prev_v = None
        for s, sim, ln in timeline:
            v = sim.v[s] if sim else (dict(runup)[s] if ln == lap_number else rundown[s])
            if prev_v is not None:
                tt += 2.0 / (v + prev_v)
            times.append(tt)
            prev_v = v
        total_t = times[-1]
        k = 0
        sample = 0
        current_lap = lap_number
        lap_t0 = None
        while sample / RATE_HZ <= total_t:
            ts = sample / RATE_HZ
            while k < len(times) - 2 and times[k + 1] < ts:
                k += 1
            s, sim, ln = timeline[k]
            if ln != current_lap:
                if lap_t0 is not None and current_lap - start_lap < len(sims):
                    last_ms = int(round(sims[current_lap - start_lap].lap_time * 1000))
                    best_ms = last_ms if best_ms < 0 else min(best_ms, last_ms)
                current_lap = ln
                lap_t0 = ts
            if sim is None:
                v = dict(runup)[s] if ln == lap_number else rundown[s]
                thr, brk, rs, fs = (0.6 if ln == lap_number else 0.0), 0.0, 0.0, 0.0
            else:
                v, thr, brk = sim.v[s], sim.throttle[s], sim.brake[s]
                rs, fs = sim.rear_slip[s], sim.front_slip[s]
            kap = self.kappa[s]
            a_lat = v * v * kap
            k_us = h.k_us(v)
            noise = self.rng.gauss(0, 0.002)
            delta = car.wheelbase * kap + math.radians(k_us) * (a_lat / G)
            if rs > 0.08:  # power oversteer: counter-steer
                delta -= math.copysign(rs * 0.12, kap)
            steer = (delta + noise) * car.steer_ratio
            yaw = v * kap * (1 + (rs * 0.8 if rs > 0.08 else 0))
            gear, rpm = self.gear_for(v)
            if v >= h.v_top * 0.995:
                rpm = REDLINE
            # tyres heat with work and cool towards ~70C
            work = abs(a_lat) / G + 0.6 * brk + 0.4 * thr * (1 + 5 * rs)
            us = max(0.0, k_us) * abs(a_lat) / G
            for w in range(4):
                front = w < 2
                gain = (1.0 + 0.35 * us) if front else (1.0 + 1.5 * rs)
                tyre[w] += (work * gain * 0.30 - (tyre[w] - 68) * 0.015) / RATE_HZ
            fuel -= (0.00065 * thr * rpm / REDLINE + 0.00004) * (60 / RATE_HZ) * 0.95
            aero_sq = 0.5 * RHO * h.cla * v * v / (car.mass * G)
            vert = v * v * self.vert_curv[s]  # m/s^2, positive = compression
            soft = (3.3 / h.nat_freq) ** 2  # softer springs compress more
            body = (h.ride_f + h.ride_r) / 2 - 0.022 * aero_sq * soft - 0.010 * soft * vert / G
            body += self.rng.gauss(0, 0.0007)
            body = max(BUMP_STOP_M + self.rng.gauss(0, 0.0002), body)  # bottomed out
            r_f, r_r = 0.34, 0.35
            wheel = (v / r_f * (1 + fs), v / r_f * (1 + fs), v / r_r * (1 + rs), v / r_r * (1 + rs))
            hd = self.heading[s]
            p = self.pts[s]
            yield parse(build_plaintext(
                format=b"B",
                position=p, velocity=(v * math.cos(hd), v * self.grade[s], v * math.sin(hd)),
                rotation=(0.0, hd / math.pi, 0.0), angular_velocity=(0.0, yaw, 0.0),
                body_height=body, engine_rpm=rpm, fuel_level=max(0.0, fuel), fuel_capacity=100.0,
                speed_mps=v, tyre_temps=tuple(tyre), packet_id=packet_id + sample,
                current_lap=current_lap, total_laps=total_laps, best_lap_ms=best_ms,
                last_lap_ms=last_ms, rpm_alert_min=REDLINE - 1200, rpm_alert_max=REDLINE,
                max_speed=int(h.v_top * 3.6), flags=Flags.CAR_ON_TRACK | Flags.IN_GEAR,
                gear=gear, suggested_gear=15, throttle=thr, brake=brk,
                wheel_rps=tuple(w / (2 * math.pi) for w in wheel), tyre_radius=(r_f, r_f, r_r, r_r),
                suspension_height=(body,) * 4, car_code=car.car_code, steering=steer,
                time_of_day_ms=int(ts * 1000),
            ))
            sample += 1


def _lowpass(x: list[float], window: int) -> list[float]:
    return smooth(x, window)
