"""Turns the live telemetry stream into sessions and laps in the database.

* A session starts with the first packet on track and ends after 2 minutes of
  silence, a car change, or a restart (lap counter going back to 0/1).
* Every lap's full 60 Hz telemetry is stored.
* GT7 doesn't report the circuit, so on the first clean lap the logger matches
  the lap's shape against known tracks or learns a new one.
"""

from __future__ import annotations

import math
import threading
import time

from .packet import Telemetry
from .store import Store
from .track import Projector, match_score, track_from_lap

SESSION_GAP_S = 120.0
CHANNELS = ("t", "x", "y", "z", "v", "thr", "brk", "gear", "rpm", "steer", "yaw", "fuel", "body",
            "tfl", "tfr", "trl", "trr", "wfl", "wfr", "wrl", "wrr")


def _r(x, nd=3):
    return None if x is None else round(x, nd)


class LapBuffer:
    def __init__(self, lap_number: int, t0: float):
        self.lap_number = lap_number
        self.t0 = t0
        self.cols = {c: [] for c in CHANNELS}
        self.rpm_alert_max = 0
        self.car_code = None
        self.fuel_start = None
        self.fuel_went_up = False
        self.stopped_s = 0.0
        self.paused_gap = False

    def add(self, t: Telemetry, ts: float) -> None:
        c = self.cols
        if c["fuel"] and t.fuel_level > c["fuel"][-1] + 0.05:
            self.fuel_went_up = True
        if self.fuel_start is None:
            self.fuel_start = t.fuel_level
        if c["t"] and t.speed_mps < 1.0:
            self.stopped_s += ts - self.t0 - c["t"][-1]
        c["t"].append(round(ts - self.t0, 4))
        c["x"].append(_r(t.position[0], 2))
        c["y"].append(_r(t.position[1], 2))
        c["z"].append(_r(t.position[2], 2))
        c["v"].append(_r(t.speed_mps, 3))
        c["thr"].append(_r(t.throttle, 3))
        c["brk"].append(_r(t.brake, 3))
        c["gear"].append(t.gear)
        c["rpm"].append(round(t.engine_rpm))
        c["steer"].append(_r(t.steering, 4))
        c["yaw"].append(_r(t.angular_velocity[1], 4))
        c["fuel"].append(_r(t.fuel_level, 3))
        c["body"].append(_r(t.body_height, 4))
        for k, temp in zip(("tfl", "tfr", "trl", "trr"), t.tyre_temps):
            c[k].append(_r(temp, 1))
        for k, rps, rad in zip(("wfl", "wfr", "wrl", "wrr"), t.wheel_rps, t.tyre_radius):
            c[k].append(_r(abs(rps) * 2 * math.pi * rad, 3))
        self.rpm_alert_max = max(self.rpm_alert_max, t.rpm_alert_max)
        self.car_code = t.car_code

    def flags(self) -> list[str]:
        out = []
        if self.lap_number == 1 and self.cols["v"] and self.cols["v"][0] < 5:
            out.append("standing-start")
        if self.fuel_went_up or self.stopped_s > 3:
            out.append("pit")
        if self.paused_gap:
            out.append("incomplete")
        return out


class LapLogger:
    def __init__(self, store: Store, source: str = "live", setup_id: int | None = None,
                 car_name: str | None = None, kind: str = "Practice", clock=time.time):
        self.store = store
        self.source = source
        self.setup_id = setup_id
        self.car_name = car_name
        self.kind = kind
        self.clock = clock
        self.session_id: int | None = None
        self.track = None
        self.projector = None
        self.buffer: LapBuffer | None = None
        self.pending: tuple[LapBuffer, int, int] | None = None  # (buffer, old last_lap_ms, deadline)
        self.prev: Telemetry | None = None
        self.last_seen = 0.0
        self.packets = 0
        self.saved_laps: list[int] = []
        self.lock = threading.Lock()
        self.live: dict = {"connected": False}
        self._best_trace = None
        self.on_lap = None  # optional callback(lap_id)

    # ------------------------------------------------------------------ session handling
    def _start_session(self, t: Telemetry, now: float) -> None:
        self._end_session(now)
        self.session_id = self.store.create_session(
            started_at=now, car_code=t.car_code, car_name=self.car_name, setup_id=self.setup_id,
            kind=self.kind, source=self.source)
        self.track = None
        self.projector = None
        self._best_trace = None
        self.buffer = None
        self.pending = None

    def _end_session(self, now: float) -> None:
        if self.session_id is not None:
            self._flush_pending(force=True)
            self.store.update_session(self.session_id, ended_at=now)

    def close(self) -> None:
        with self.lock:
            self._end_session(self.clock())

    # ------------------------------------------------------------------ main entry
    def feed(self, t: Telemetry, now: float | None = None) -> None:
        now = self.clock() if now is None else now
        with self.lock:
            self.packets += 1
            prev = self.prev
            if t.paused or t.loading or not t.on_track:
                if self.buffer:
                    self.buffer.paused_gap = self.buffer.paused_gap or t.paused
                self.prev = t
                self.live["connected"] = True
                self.live["state"] = "paused" if t.paused else "menu"
                return
            new_session = (
                self.session_id is None
                or now - self.last_seen > SESSION_GAP_S
                or (prev is not None and prev.car_code != t.car_code)
                or (prev is not None and t.current_lap < prev.current_lap and t.current_lap <= 1)
            )
            if new_session:
                self._start_session(t, now)
                prev = None
            self.last_seen = now

            if self.buffer is None or (prev is not None and t.current_lap != prev.current_lap):
                if self.buffer is not None and self.buffer.lap_number >= 1:
                    self._flush_pending(force=True)
                    self.pending = (self.buffer, prev.last_lap_ms if prev else -1, self.packets + 90)
                self.buffer = LapBuffer(t.current_lap, now)
            self.buffer.add(t, now)
            self._flush_pending()
            self._update_live(t, now)
            self.prev = t

    def _flush_pending(self, force: bool = False) -> None:
        if self.pending is None:
            return
        buf, old_last, deadline = self.pending
        last = self.prev.last_lap_ms if self.prev else -1
        updated = last > 0 and last != old_last
        if not updated and self.packets < deadline and not force:
            return
        self.pending = None
        lap_ms = last if updated else int(round((buf.cols["t"][-1] if buf.cols["t"] else 0) * 1000))
        self._save_lap(buf, lap_ms)

    def _save_lap(self, buf: LapBuffer, lap_ms: int) -> None:
        if len(buf.cols["t"]) < 60 * 10:  # less than ~10 s of data: not a real lap
            return
        flags = buf.flags()
        fuel_used = None
        if buf.fuel_start is not None and not buf.fuel_went_up:
            fuel_used = round(buf.fuel_start - buf.cols["fuel"][-1], 3)
        samples = dict(buf.cols)
        samples["meta"] = {"rpm_alert_max": buf.rpm_alert_max, "car_code": buf.car_code,
                           "has_steering": any(s is not None for s in buf.cols["steer"][:50])}
        if self.track is None and not flags:
            self._identify_track(buf)
        if self.track is not None and "incomplete" not in flags and "pit" not in flags:
            covered = Projector(self.track).project(buf.cols["x"][::30], buf.cols["z"][::30])[0]
            if covered and covered[-1] - covered[0] < 0.9 * self.track.length:
                flags.append("incomplete")
        lap_id = self.store.add_lap(self.session_id, buf.lap_number, lap_ms, samples, fuel_used,
                                    ",".join(flags))
        self.saved_laps.append(lap_id)
        self._best_trace = None
        if self.on_lap:
            self.on_lap(lap_id)

    def _identify_track(self, buf: LapBuffer) -> None:
        xs, zs = buf.cols["x"], buf.cols["z"]
        if math.hypot(xs[0] - xs[-1], zs[0] - zs[-1]) > 60:  # didn't finish where it started
            return
        best, best_score = None, 0.0
        for tr in self.store.all_tracks():
            score = match_score(tr, xs, zs)
            if score > best_score:
                best, best_score = tr, score
        if best is None or best_score < 0.9:
            n = len(self.store.list_tracks()) + 1
            best = track_from_lap(f"New track {n}", list(zip(xs, buf.cols["y"], zs)), buf.cols["v"])
            self.store.add_track(best)
        self.track = best
        self.projector = Projector(best)
        self.store.update_session(self.session_id, track_id=best.id)

    # ------------------------------------------------------------------ live view
    def _update_live(self, t: Telemetry, now: float) -> None:
        live = self.live
        lap_t = now - self.buffer.t0
        live.update({
            "connected": True, "state": "driving", "session_id": self.session_id,
            "track_id": self.track.id if self.track else None,
            "x": round(t.position[0], 1), "z": round(t.position[2], 1),
            "speed_kph": round(t.speed_kph, 1), "gear": t.gear, "rpm": round(t.engine_rpm),
            "throttle": round(t.throttle * 100), "brake": round(t.brake * 100),
            "lap": t.current_lap, "total_laps": t.total_laps, "lap_time": round(lap_t, 2),
            "last_lap_ms": t.last_lap_ms, "best_lap_ms": t.best_lap_ms,
            "fuel": round(t.fuel_level, 2), "tyres": [round(x, 1) for x in t.tyre_temps],
            "updated": now,
        })
        if self.track is not None and self.packets % 6 == 0:
            if self._best_trace is None:
                self._best_trace = self._load_best_trace()
            if self._best_trace:
                pj = self.projector
                idx = getattr(self, "_live_idx", None)
                if idx is None:
                    s, err = pj._nearest(t.position[0], t.position[2], 0, pj.n)
                else:
                    s, err = pj._nearest(t.position[0], t.position[2], idx - 30, idx + 60)
                    if err > 30:
                        s, err = pj._nearest(t.position[0], t.position[2], 0, pj.n)
                self._live_idx = int(s / (self.track.length / pj.n))
                if lap_t < 20 and s > self.track.length * 0.7:
                    s -= self.track.length
                ref = _interp_t(self._best_trace, s)
                live["delta"] = None if ref is None else round(lap_t - ref, 2)

    def _load_best_trace(self):
        from .analysis import lap_trace
        laps = [l for l in self.store.list_laps(self.session_id) if not l["flags"] and l["lap_time_ms"]]
        if not laps:
            return False
        best = min(laps, key=lambda l: l["lap_time_ms"])
        tr = lap_trace(self.store, best["id"])
        return (tr["s"], tr["t"]) if tr else False


def _interp_t(trace, s: float):
    ss, ts = trace
    if s < ss[0] or s > ss[-1]:
        return None
    import bisect
    i = min(len(ss) - 2, max(0, bisect.bisect_right(ss, s) - 1))
    f = (s - ss[i]) / (ss[i + 1] - ss[i])
    return ts[i] + (ts[i + 1] - ts[i]) * f
