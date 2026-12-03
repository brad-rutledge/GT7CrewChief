"""Lap analysis: traces, sectors, corners, coaching and car-behaviour / tuning advice.

Everything is computed on a fixed lap-distance grid (every ``GRID_M`` metres)
so laps can be compared point for point.
"""

from __future__ import annotations

import bisect
import math
import statistics

from . import setup as setup_mod
from .store import Store
from .track import Projector, Track

GRID_M = 3.0
TRACE_VERSION = 3
G = 9.81


# --------------------------------------------------------------------------- utilities
def _interp(xs: list[float], ys: list, x: float):
    """Linear interpolation on sorted xs (None values are skipped by the caller)."""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    i = bisect.bisect_right(xs, x) - 1
    x0, x1 = xs[i], xs[i + 1]
    if x1 == x0:
        return ys[i]
    f = (x - x0) / (x1 - x0)
    return ys[i] + (ys[i + 1] - ys[i]) * f


def _resample(s: list[float], ys: list, grid: list[float], nd: int = 3):
    if not ys or ys[0] is None:
        return None
    # collapse duplicate distances (car stopped) keeping the last sample
    xs, vs = [], []
    for a, b in zip(s, ys):
        if xs and a <= xs[-1]:
            vs[-1] = b
            continue
        xs.append(a)
        vs.append(b)
    if len(xs) < 2:
        return None
    return [round(_interp(xs, vs, g), nd) for g in grid]


def _median(xs):
    return statistics.median(xs) if xs else None


def fmt_time(ms: float | None) -> str:
    if ms is None:
        return "-"
    m, rem = divmod(ms / 1000, 60)
    return f"{int(m)}:{rem:06.3f}"


def _corner_name_at(track: Track, s: float) -> str:
    """Name of the corner at (or just after) distance s, for describing locations."""
    for c in track.corners:
        if c.start - 30 <= s <= c.end + 60:
            return c.name
    nxt = next((c for c in track.corners if c.start > s), track.corners[0] if track.corners else None)
    return f"the straight before {nxt.name}" if nxt else f"{s:.0f} m"


# --------------------------------------------------------------------------- traces
def compute_trace(samples: dict, track: Track) -> dict:
    """Project a lap's samples onto the track and resample every GRID_M metres."""
    proj = Projector(track)
    s, err = proj.project(samples["x"], samples["z"])
    n = int(track.length / GRID_M)
    grid = [i * GRID_M for i in range(n + 1)]
    v = samples["v"]
    yaw = samples.get("yaw") or [0.0] * len(v)
    lat = [(vv or 0) * (yw or 0) / G for vv, yw in zip(v, yaw)]

    def wheel_slip(a, b):
        out = []
        for wa, wb, vv in zip(samples[a], samples[b], v):
            if wa is None or vv is None or vv < 3:
                out.append(0.0)
            else:
                out.append(((wa + wb) / 2 - vv) / vv)
        return out

    steer = samples.get("steer") or []
    has_steer = bool(steer) and steer[0] is not None
    tr = {
        "s": [round(g, 1) for g in grid],
        "t": _resample(s, samples["t"], grid, 3),
        "speed": [round(x * 3.6, 1) for x in _resample(s, v, grid, 3)],
        "throttle": [round(x * 100) for x in _resample(s, samples["thr"], grid, 3)],
        "brake": [round(x * 100) for x in _resample(s, samples["brk"], grid, 3)],
        "gear": [round(x) for x in _resample(s, samples["gear"], grid, 2)],
        "rpm": [round(x) for x in _resample(s, samples["rpm"], grid, 0)],
        "lat_g": _resample(s, lat, grid, 3),
        "x": _resample(s, samples["x"], grid, 1),
        "y": _resample(s, samples["y"], grid, 1),
        "z": _resample(s, samples["z"], grid, 1),
        "fuel": _resample(s, samples["fuel"], grid, 2),
        "body": [round(x * 1000, 1) for x in _resample(s, samples["body"], grid, 5)],
        "slip_f": _resample(s, wheel_slip("wfl", "wfr"), grid, 3),
        "slip_r": _resample(s, wheel_slip("wrl", "wrr"), grid, 3),
        "steer": ([round(math.degrees(x), 1) for x in _resample(s, steer, grid, 4)] if has_steer else None),
    }
    for k in ("tfl", "tfr", "trl", "trr"):
        tr[k] = _resample(s, samples[k], grid, 1)
    # longitudinal g from speed and time
    sp, t = tr["speed"], tr["t"]
    lg = []
    for i in range(len(sp)):
        a, b = max(0, i - 1), min(len(sp) - 1, i + 1)
        dt = t[b] - t[a]
        lg.append(round(((sp[b] - sp[a]) / 3.6) / dt / G, 3) if dt > 0 else 0.0)
    tr["long_g"] = lg
    tr["rpm_limit"] = samples.get("meta", {}).get("rpm_alert_max") or max(tr["rpm"])
    tr["offline_m"] = round(_median(err) or 0, 1)
    return tr


def _cache_key(track: Track) -> str:
    return f"{track.id}:{getattr(track, 'version', 1)}:{TRACE_VERSION}"


def lap_analysis(store: Store, lap_id: int, track: Track | None = None) -> dict | None:
    """Trace + sectors + corner metrics for one lap (cached in the database)."""
    lap = store.get_lap(lap_id)
    if lap is None or lap["track_id"] is None:
        return None
    track = track or store.get_track(lap["track_id"])
    key = _cache_key(track)
    cached = store.get_analysis(lap_id, key)
    if cached:
        return cached
    trace = compute_trace(lap["samples"], track)
    data = {
        "trace": trace,
        "sectors": sector_times(trace, track, lap["lap_time_ms"]),
        "corners": corner_metrics(trace, track, lap["lap_time_ms"]),
        "max_speed": max(trace["speed"]),
    }
    store.set_analysis(lap_id, key, data)
    return data


def lap_trace(store: Store, lap_id: int):
    a = lap_analysis(store, lap_id)
    return a["trace"] if a else None


def _scale_to_lap_time(trace: dict, lap_ms: int | None):
    """The trace's time at the line may differ slightly from the official lap time; scale to match."""
    t_end = trace["t"][-1]
    if lap_ms and t_end > 0:
        return (lap_ms / 1000) / t_end
    return 1.0


def _t_at(trace: dict, s: float) -> float:
    return _interp(trace["s"], trace["t"], s)


def sector_times(trace: dict, track: Track, lap_ms: int | None) -> list[float]:
    k = _scale_to_lap_time(trace, lap_ms)
    bounds = [0.0] + list(track.sectors) + [trace["s"][-1]]
    return [round((_t_at(trace, b) - _t_at(trace, a)) * k * 1000) for a, b in zip(bounds, bounds[1:])]


def segments(track: Track) -> list[tuple[str, float, float]]:
    """Split the lap into one segment per corner (boundaries halfway between apexes)."""
    cs = track.corners
    if not cs:
        return [("Lap", 0.0, track.length)]
    out = []
    for i, c in enumerate(cs):
        a = 0.0 if i == 0 else (cs[i - 1].apex + c.apex) / 2
        b = track.length if i == len(cs) - 1 else (c.apex + cs[i + 1].apex) / 2
        out.append((c.name, a, b))
    return out


def corner_metrics(trace: dict, track: Track, lap_ms: int | None) -> list[dict]:
    k = _scale_to_lap_time(trace, lap_ms)
    s, sp, thr, brk = trace["s"], trace["speed"], trace["throttle"], trace["brake"]
    n = len(s)
    idx = lambda d: max(0, min(n - 1, int(round(d / GRID_M))))  # noqa: E731
    out = []
    for c, (name, a, b) in zip(track.corners or [None], segments(track)):
        if c is None:
            break
        ia, ib, iapex = idx(a), idx(b), idx(c.apex)
        # braking point: first sustained braking between segment start and apex
        bp = None
        for i in range(ia, iapex):
            if brk[i] > 10 and brk[min(i + 1, n - 1)] > 10:
                bp = s[i]
                break
        lo, hi = idx(c.start - 20), idx(c.end + 20)
        imin = min(range(lo, hi + 1), key=lambda i: sp[i])
        tp = None
        for i in range(imin, ib):
            if thr[i] >= 90:
                tp = s[i]
                break
        coast = sum(GRID_M for i in range(ia, ib) if thr[i] < 5 and brk[i] < 5 and sp[i] > 50)
        out.append({
            "name": name,
            "seg_start": round(a, 1), "seg_end": round(b, 1),
            "time_ms": round((_t_at(trace, b) - _t_at(trace, a)) * k * 1000),
            "brake_point": bp,
            "entry_speed": sp[idx(bp)] if bp is not None else sp[idx(c.start)],
            "min_speed": sp[imin], "min_speed_at": s[imin],
            "throttle_point": tp,
            "exit_speed": sp[idx(min(c.end + 50, b))],
            "max_brake": max(brk[ia:iapex + 1]) if iapex >= ia else 0,
            "coast_m": coast,
        })
    return out


# --------------------------------------------------------------------------- sessions
def _valid(lap: dict) -> bool:
    return not lap["flags"] and bool(lap["lap_time_ms"])


def session_overview(store: Store, session_id: int) -> dict:
    sess = store.get_session(session_id)
    laps = store.list_laps(session_id)
    track = store.get_track(sess["track_id"]) if sess and sess["track_id"] else None
    rows = []
    for lap in laps:
        row = dict(lap)
        if track:
            a = lap_analysis(store, lap["id"], track)
            row["sectors"] = a["sectors"]
            row["max_speed"] = a["max_speed"]
            row["corners"] = [c["time_ms"] for c in a["corners"]]
        rows.append(row)
    valid = [r for r in rows if _valid(r)]
    out = {"session": sess, "track": track_summary(track) if track else None, "laps": rows,
           "setup": store.get_setup(sess["setup_id"]) if sess else None}
    if valid:
        times = [r["lap_time_ms"] for r in valid]
        best = min(valid, key=lambda r: r["lap_time_ms"])
        out["best_lap_id"] = best["id"]
        out["best_lap_ms"] = best["lap_time_ms"]
        out["average_ms"] = round(statistics.mean(times))
        out["stdev_ms"] = round(statistics.pstdev(times)) if len(times) > 1 else 0
        if track and valid[0].get("sectors"):
            nsec = len(valid[0]["sectors"])
            out["best_sectors"] = [min(r["sectors"][i] for r in valid) for i in range(nsec)]
            out["theoretical_best_ms"] = sum(out["best_sectors"])
            ncor = len(valid[0]["corners"])
            out["best_corners"] = [min(r["corners"][i] for r in valid) for i in range(ncor)]
            out["ideal_lap_ms"] = sum(out["best_corners"])
    return out


def track_summary(track: Track) -> dict:
    step = max(1, len(track.path) // 700)
    return {
        "id": track.id, "name": track.name, "length": round(track.length, 1),
        "sectors": track.sectors, "corners": [c.to_dict() for c in track.corners],
        "path": [[round(p[0], 1), round(p[2], 1), round(p[1], 1)] for p in track.path[::step]],
        "version": getattr(track, "version", 1),
    }


# --------------------------------------------------------------------------- coaching
def compare_laps(store: Store, lap_id: int, ref_id: int) -> dict:
    """Corner-by-corner comparison of a lap against a reference lap, with driving tips."""
    a, r = lap_analysis(store, lap_id), lap_analysis(store, ref_id)
    lap, ref = store.get_lap_meta(lap_id), store.get_lap_meta(ref_id)
    rows, tips = [], []
    for ca, cr in zip(a["corners"], r["corners"]):
        d = ca["time_ms"] - cr["time_ms"]
        notes = corner_tips(ca, cr)
        rows.append({"name": ca["name"], "delta_ms": d, "lap": ca, "ref": cr, "notes": notes})
        if d > 40 and notes:
            tips.append({"corner": ca["name"], "delta_ms": d, "notes": notes})
    tips.sort(key=lambda x: -x["delta_ms"])
    sec = [x - y for x, y in zip(a["sectors"], r["sectors"])]
    return {"lap_id": lap_id, "ref_id": ref_id, "lap_time_ms": lap["lap_time_ms"],
            "ref_time_ms": ref["lap_time_ms"], "corners": rows, "sector_deltas": sec,
            "tips": tips[:5], "summary": _compare_summary(lap, ref, rows)}


def corner_tips(c: dict, ref: dict) -> list[str]:
    return [text for _, text in tagged_corner_tips(c, ref)]


def tagged_corner_tips(c: dict, ref: dict) -> list[tuple[str, str]]:
    """(kind, advice) pairs explaining where a corner lost time against a reference."""
    tips = _TipList()
    if c["brake_point"] is not None and ref["brake_point"] is not None:
        early = ref["brake_point"] - c["brake_point"]
        if early > 8:
            tips.add("brake-early", f"Braking {early:.0f} m earlier than the reference.")
        elif early < -8 and c["min_speed"] < ref["min_speed"] - 2:
            tips.add("overdriving", f"Braking {-early:.0f} m later but carrying {ref['min_speed'] - c['min_speed']:.0f} km/h "
                        "less through the apex: you're over-driving the entry. Brake a touch earlier and "
                        "focus on rotating the car.")
    elif c["brake_point"] is not None and ref["brake_point"] is None:
        tips.add("no-brake", "The reference lap doesn't brake here at all: try a lift or just a dab.")
    dmin = ref["min_speed"] - c["min_speed"]
    if dmin > 2 and "overdriving" not in tips.kinds:
        tips.add("min-speed", f"Minimum speed {dmin:.0f} km/h lower ({c['min_speed']:.0f} vs {ref['min_speed']:.0f}). "
                    "Release the brake earlier and carry more speed to the apex.")
    if c["throttle_point"] is not None and ref["throttle_point"] is not None:
        late = c["throttle_point"] - ref["throttle_point"]
        if late > 10:
            tips.add("throttle-late", f"Back to full throttle {late:.0f} m later than the reference.")
    dex = ref["exit_speed"] - c["exit_speed"]
    if dex > 3:
        tips.add("exit-speed", f"Exit speed {dex:.0f} km/h down, which costs time all the way down the next straight.")
    if c["coast_m"] - ref["coast_m"] > 15:
        tips.add("coasting", f"{c['coast_m'] - ref['coast_m']:.0f} m more coasting (off both pedals).")
    return tips.items


class _TipList:
    def __init__(self):
        self.items: list[tuple[str, str]] = []
        self.kinds: set[str] = set()

    def add(self, kind: str, text: str) -> None:
        self.items.append((kind, text))
        self.kinds.add(kind)


def _compare_summary(lap, ref, rows) -> str:
    d = (lap["lap_time_ms"] or 0) - (ref["lap_time_ms"] or 0)
    if not rows:
        return ""
    worst = max(rows, key=lambda r: r["delta_ms"])
    best = min(rows, key=lambda r: r["delta_ms"])
    out = f"{abs(d) / 1000:.3f}s {'slower' if d > 0 else 'quicker'} than the reference."
    if worst["delta_ms"] > 30:
        out += f" Biggest loss: {worst['name']} ({worst['delta_ms'] / 1000:+.3f}s)."
    if best["delta_ms"] < -30:
        out += f" Biggest gain: {best['name']} ({best['delta_ms'] / 1000:+.3f}s)."
    return out


HABITS = {
    "brake-early": "You tend to brake earlier than on your best lap here. Use your best lap's braking point as a marker.",
    "overdriving": "You often brake too late and then miss the apex speed. Brake slightly earlier and focus on rotation.",
    "no-brake": "Your best lap took this with just a lift. Trust the car more.",
    "min-speed": "Your minimum speed is usually lower than your best. Release the brake earlier and roll more speed in.",
    "throttle-late": "You're usually later back to full throttle than on your best lap. Open the steering and commit earlier.",
    "exit-speed": "Exit speed is usually down on your best. Prioritise a straight, early exit over a late apex.",
    "coasting": "You coast here more than on your best lap. Go straight from brake to throttle.",
}


def session_coaching(store: Store, session_id: int) -> dict:
    """Where is the time? Uses every clean lap against your best for each corner."""
    ov = session_overview(store, session_id)
    valid = [r for r in ov["laps"] if _valid(r) and r.get("corners")]
    if len(valid) < 2:
        return {"available": False, "reason": "Need at least two clean laps."}
    names = [c["name"] for c in ov["track"]["corners"]]
    best = ov["best_corners"]
    potential = []
    for i, name in enumerate(names):
        losses = [r["corners"][i] - best[i] for r in valid]
        potential.append({"name": name, "avg_loss_ms": round(statistics.mean(losses)),
                          "best_ms": best[i], "spread_ms": max(losses)})
    potential.sort(key=lambda x: -x["avg_loss_ms"])
    best_lap = store.get_lap_meta(ov["best_lap_id"])
    gap = best_lap["lap_time_ms"] - ov["ideal_lap_ms"]
    messages = [
        f"Your ideal lap (best of each corner) is {fmt_time(ov['ideal_lap_ms'])}, "
        f"{gap / 1000:.3f}s quicker than your best lap of {fmt_time(best_lap['lap_time_ms'])}.",
        f"Lap-to-lap consistency: ±{ov['stdev_ms'] / 1000:.2f}s across {len(valid)} clean laps.",
    ]
    top = potential[:3]
    messages.append("Most time to find: " + ", ".join(
        f"{p['name']} ({p['avg_loss_ms'] / 1000:.2f}s per lap on average)" for p in top) + ".")
    # Recurring habits at the top corners, comparing each lap to the lap that did that corner best.
    habits = []
    for p in top:
        i = names.index(p["name"])
        best_lap_for_corner = min(valid, key=lambda r: r["corners"][i])
        ref_c = lap_analysis(store, best_lap_for_corner["id"])["corners"][i]
        counts: dict[str, int] = {}
        examples: dict[str, str] = {}
        for r in valid:
            if r["id"] == best_lap_for_corner["id"]:
                continue
            c = lap_analysis(store, r["id"])["corners"][i]
            for kind, tip in tagged_corner_tips(c, ref_c):
                counts[kind] = counts.get(kind, 0) + 1
                examples.setdefault(kind, tip)
        if counts:
            habit = max(counts, key=counts.get)
            example = HABITS.get(habit, examples[habit])
            habits.append({"corner": p["name"], "laps": counts[habit], "of": len(valid) - 1,
                           "advice": example, "example": examples[habit],
                           "ref_lap": best_lap_for_corner["lap_number"]})
    return {"available": True, "messages": messages, "potential": potential, "habits": habits,
            "ideal_lap_ms": ov["ideal_lap_ms"], "best_lap_ms": best_lap["lap_time_ms"]}


# --------------------------------------------------------------------------- car behaviour
def car_analysis(store: Store, session_id: int) -> dict:
    """Handling balance, traction, braking, gearing, ride height and tyres for a session."""
    ov = session_overview(store, session_id)
    if not ov.get("track"):
        return {"available": False, "reason": "Drive a clean lap so the track can be identified."}
    track = store.get_track(ov["session"]["track_id"])
    valid = [r for r in ov["laps"] if _valid(r)] or [r for r in ov["laps"] if r["lap_time_ms"]]
    if not valid:
        return {"available": False, "reason": "No complete laps yet."}
    traces = [lap_analysis(store, r["id"], track)["trace"] for r in valid]
    out = {"available": True, "laps": len(traces), "track": track.name}
    out["balance"] = balance_analysis(traces, track)
    out["traction"] = slip_events(traces, track)
    out["gearing"] = gearing_analysis(traces, track)
    out["ride"] = ride_analysis(traces, track)
    out["tyres"] = tyre_analysis(traces)
    setup = ov.get("setup")
    out["setup"] = setup
    out["recommendations"] = recommendations(out, setup["params"] if setup else None)
    return out


def _phase(thr, brk):
    if brk > 5:
        return "entry"
    if thr >= 30:
        return "exit"
    return "mid"


def balance_analysis(traces: list[dict], track: Track) -> dict:
    if not traces[0].get("steer"):
        return {"available": False,
                "reason": "No steering data. The crew chief asks GT7 for the extended telemetry "
                          "packet (heartbeat 'B'); older game versions only send the basic one."}
    pts = []  # (kappa, steer, lat_g, speed, phase, s)
    for tr in traces:
        for i in range(len(tr["s"])):
            v = tr["speed"][i] / 3.6
            if v < 12:
                continue
            lat = tr["lat_g"][i]
            kappa = lat * G / (v * v)
            pts.append((kappa, tr["steer"][i], lat, tr["speed"][i], _phase(tr["throttle"][i], tr["brake"][i]),
                        tr["s"][i]))
    # Fit steering = a*curvature + b*lateral_g (signed into the corner).
    # ``a`` is the steering a neutral car would need for the path ("Ackermann" steering);
    # fitting both terms together separates geometry from balance because the same
    # curvature is taken at different speeds (and so different g).
    # Calibrate in slower corners (< 140 km/h) where aero hardly changes the balance,
    # then measure the excess steering everywhere.
    calib = [(abs(k), st * (1 if k > 0 else -1), abs(lat)) for k, st, lat, spd, *_ in pts
             if abs(lat) > 0.25 and abs(k) > 0.0015 and spd < 140]
    if len(calib) < 60:
        return {"available": False, "reason": "Not enough cornering data yet."}
    sxx = sum(k * k for k, _, _ in calib)
    sxy = sum(k * g for k, _, g in calib)
    syy = sum(g * g for _, _, g in calib)
    sxs = sum(k * st for k, st, _ in calib)
    sys_ = sum(g * st for _, st, g in calib)
    det = sxx * syy - sxy * sxy
    if abs(det) < 1e-12:
        return {"available": False, "reason": "Not enough variety in cornering speeds yet."}
    a = (sxs * syy - sys_ * sxy) / det
    if abs(a) < 1e-6:
        return {"available": False, "reason": "Steering data looks flat."}
    # Excess steering per g of lateral acceleration (steering-wheel degrees per g).
    # Positive = more lock than a neutral car would need = understeer.
    samples = []
    for k, st, lat, spd, ph, s in pts:
        if abs(lat) < 0.8:
            continue
        excess = (st * (1 if k > 0 else -1) - a * abs(k))
        samples.append((excess / abs(lat), spd, ph, s))

    def band(lo, hi, phase=None):
        xs = [u for u, spd, ph, _ in samples if lo <= spd < hi and (phase is None or ph == phase)]
        return round(_median(xs), 1) if len(xs) >= 15 else None

    bands = {
        "low": band(0, 130), "medium": band(130, 175), "high": band(175, 999),
        "entry": band(0, 999, "entry"), "mid": band(0, 999, "mid"), "exit": band(0, 999, "exit"),
    }
    corners = []
    for c in track.corners:
        xs = [u for u, _, _, s in samples if c.start - 10 <= s <= c.end + 10]
        spds = [spd for _, spd, _, s in samples if c.start - 10 <= s <= c.end + 10]
        if len(xs) >= 5:
            corners.append({"name": c.name, "gradient": round(_median(xs), 1),
                            "speed": round(_median(spds)), "verdict": balance_word(_median(xs))})
    # scatter for the chart: a thinned sample of points
    step = max(1, len(samples) // 1200)
    scatter = [[round(spd), round(u, 1), ph] for u, spd, ph, _ in samples[::step]]
    return {"available": True, "bands": bands, "corners": corners, "scatter": scatter,
            "verdicts": {k: balance_word(v) for k, v in bands.items() if v is not None},
            "units": "steering-wheel degrees per g"}


def balance_word(g: float | None) -> str:
    if g is None:
        return "unknown"
    if g > 25:
        return "strong understeer"
    if g > 12:
        return "mild understeer"
    if g >= -4:
        return "balanced"
    if g >= -12:
        return "mild oversteer"
    return "oversteer"


def _runs(mask: list[bool], min_len: int = 2) -> list[tuple[int, int]]:
    runs, start = [], None
    for i, m in enumerate(mask + [False]):
        if m and start is None:
            start = i
        elif not m and start is not None:
            if i - start >= min_len:
                runs.append((start, i))
            start = None
    return runs


def slip_events(traces: list[dict], track: Track) -> dict:
    # Which axle is driven? The one that spins up under full throttle at low speed.
    f_s, r_s = [], []
    for tr in traces:
        for i in range(len(tr["s"])):
            if tr["throttle"][i] > 90 and tr["speed"][i] < 140:
                f_s.append(tr["slip_f"][i])
                r_s.append(tr["slip_r"][i])
    driven = "rear" if (_median(r_s) or 0) >= (_median(f_s) or 0) else "front"
    spin, locks = {}, {}
    for tr in traces:
        key = "slip_r" if driven == "rear" else "slip_f"
        mask = [tr[key][i] > 0.06 and tr["throttle"][i] > 30 for i in range(len(tr["s"]))]
        for a, b in _runs(mask):
            name = _corner_name_at(track, tr["s"][a])
            e = spin.setdefault(name, {"where": name, "count": 0, "peak": 0.0, "metres": 0.0})
            e["count"] += 1
            e["peak"] = max(e["peak"], max(tr[key][a:b]))
            e["metres"] += (b - a) * GRID_M
        for axle, key2 in (("front", "slip_f"), ("rear", "slip_r")):
            mask = [tr[key2][i] < -0.08 and tr["brake"][i] > 30 for i in range(len(tr["s"]))]
            for a, b in _runs(mask):
                name = _corner_name_at(track, tr["s"][a])
                e = locks.setdefault((axle, name), {"axle": axle, "where": name, "count": 0})
                e["count"] += 1
    n = len(traces)
    spin_list = sorted(spin.values(), key=lambda e: -e["count"])
    for e in spin_list:
        e["per_lap"] = round(e["count"] / n, 2)
        e["peak"] = round(e["peak"] * 100)
        e["metres"] = round(e["metres"] / n)
    lock_list = sorted(locks.values(), key=lambda e: -e["count"])
    return {
        "driven_axle": driven,
        "wheelspin": spin_list,
        "wheelspin_per_lap": round(sum(e["count"] for e in spin_list) / n, 2),
        "lockups": lock_list,
        "front_lockups_per_lap": round(sum(e["count"] for e in lock_list if e["axle"] == "front") / n, 2),
        "rear_lockups_per_lap": round(sum(e["count"] for e in lock_list if e["axle"] == "rear") / n, 2),
    }


def gearing_analysis(traces: list[dict], track: Track) -> dict:
    top_gear = max(max(tr["gear"]) for tr in traces)
    # Rev limit: GT7's rev-limit warning rpm, or the highest rpm seen in any gear.
    # (Top speed limited by drag alone is NOT the limiter: rpm is then below this.)
    limit = max([tr["rpm_limit"] or 0 for tr in traces] + [max(tr["rpm"]) for tr in traces])
    lim_t, where = [], {}
    max_rpm_top = 0
    vmax = 0.0
    for tr in traces:
        total = 0.0
        for i in range(len(tr["s"]) - 1):
            if tr["gear"][i] == top_gear:
                max_rpm_top = max(max_rpm_top, tr["rpm"][i])
            vmax = max(vmax, tr["speed"][i])
            if (tr["gear"][i] == top_gear and tr["rpm"][i] >= 0.99 * limit and tr["throttle"][i] > 95
                    and tr["long_g"][i] < 0.03):
                dt = tr["t"][i + 1] - tr["t"][i]
                total += dt
                name = _corner_name_at(track, tr["s"][i])
                where[name] = where.get(name, 0.0) + dt
        lim_t.append(total)
    n = len(traces)
    return {
        "top_gear": top_gear, "rpm_limit": limit, "max_speed": round(vmax, 1),
        "limiter_s_per_lap": round(statistics.mean(lim_t), 2),
        "limiter_where": [{"where": k, "s_per_lap": round(v / n, 2)} for k, v in
                          sorted(where.items(), key=lambda kv: -kv[1])][:3],
        "top_gear_peak_rpm_pct": round(100 * max_rpm_top / limit) if limit else None,
    }


def ride_analysis(traces: list[dict], track: Track) -> dict:
    floor = min(min(tr["body"]) for tr in traces)
    events: dict[str, dict] = {}
    for tr in traces:
        mask = [b <= floor + 1.0 and sp > 100 for b, sp in zip(tr["body"], tr["speed"])]
        for a, b in _runs(mask, 3):
            name = _corner_name_at(track, tr["s"][a])
            e = events.setdefault(name, {"where": name, "count": 0, "metres": 0.0, "speed": 0.0})
            e["count"] += 1
            e["metres"] += (b - a) * GRID_M
            e["speed"] = max(e["speed"], max(tr["speed"][a:b]))
    n = len(traces)
    lst = [e for e in events.values() if e["count"] >= max(1, n // 2)]
    for e in lst:
        e["per_lap"] = round(e["count"] / n, 2)
        e["metres"] = round(e["metres"] / e["count"])
    allb = [b for tr in traces for b, sp in zip(tr["body"], tr["speed"]) if sp > 60]
    return {
        "bottoming": sorted(lst, key=lambda e: -e["count"]),
        "min_body_mm": round(floor, 1),
        "median_body_mm": round(_median(allb), 1) if allb else None,
    }


def tyre_analysis(traces: list[dict]) -> dict:
    out = {}
    for k in ("tfl", "tfr", "trl", "trr"):
        vals = [x for tr in traces for x in tr[k]]
        out[k] = {"avg": round(statistics.mean(vals), 1), "max": round(max(vals), 1)}
    front = (out["tfl"]["avg"] + out["tfr"]["avg"]) / 2
    rear = (out["trl"]["avg"] + out["trr"]["avg"]) / 2
    out["front_minus_rear"] = round(front - rear, 1)
    out["left_minus_right"] = round((out["tfl"]["avg"] + out["trl"]["avg"] - out["tfr"]["avg"]
                                     - out["trr"]["avg"]) / 2, 1)
    return out


# --------------------------------------------------------------------------- tuning advice
def _change(params, key, delta):
    """A suggested change to one setup field, clamped to GT7's range."""
    label, _, unit, lo, hi, step, default, _ = setup_mod.FIELDS[key]
    cur = params.get(key, default) if params else None
    if cur is None:
        return {"key": key, "label": label, "delta": delta, "unit": unit}
    new = min(hi, max(lo, cur + delta))
    if float(step).is_integer():
        new = int(round(new))
    else:
        new = round(new, 2)
    if new == cur:
        return None
    return {"key": key, "label": label, "from": cur, "to": new, "unit": unit, "delta": delta}


def recommendations(a: dict, params: dict | None) -> list[dict]:
    """Turn the car analysis into GT7 tuning suggestions, most important first."""
    recs = []

    def add(priority, area, title, why, changes, note=""):
        changes = [c for c in changes if c]
        recs.append({"priority": priority, "area": area, "title": title, "why": why,
                     "changes": changes, "note": note})

    bal = a["balance"]
    if bal.get("available"):
        b = bal["bands"]
        low, high = b.get("low"), b.get("high")
        exit_, entry, mid = b.get("exit"), b.get("entry"), b.get("mid")
        if high is not None and high > 20 and (low is None or high - low > 6):
            worst = [c["name"] for c in sorted(bal["corners"], key=lambda c: -c["gradient"])
                     if c["speed"] >= 160][:3]
            add(1, "Aerodynamics", "High-speed understeer",
                f"The car needs {high:.0f}° of extra steering per g in fast corners "
                f"({', '.join(worst) or 'fast corners'}) versus {low if low is not None else '?'}°/g in slow ones. "
                "That pattern points to the aero balance being too far rearward.",
                [_change(params, "downforce_f", +30)],
                "If front downforce is already maxed, take 20-30 off the rear instead (also cuts drag).")
        if low is not None and low > 25:
            add(2, "Suspension", "Low-speed understeer",
                f"{low:.0f}°/g of excess steering in slow corners: the front washes wide at the apex.",
                [_change(params, "arb_f", -1), _change(params, "arb_r", +1)],
                "Make one change at a time; a softer front bar is the gentler fix.")
        if exit_ is not None and mid is not None and exit_ - mid > 6 and (params is None or params.get("lsd_accel", 20) > 15):
            add(3, "Differential", "Power understeer on exit",
                f"Understeer grows by {exit_ - mid:.0f}°/g when you pick up the throttle.",
                [_change(params, "lsd_accel", -5)])
        if (low is not None and low < -4) or (high is not None and high < -4):
            add(1, "Suspension", "Oversteer",
                "The car needs less steering than a neutral car in corners: the rear is stepping out.",
                [_change(params, "arb_r", -1), _change(params, "downforce_r", +25)])
        if entry is not None and entry < -4:
            add(2, "Brakes", "Entry oversteer",
                "The rear is loose while you're braking into corners.",
                [_change(params, "brake_balance", -1), _change(params, "lsd_brake", +5)])

    tr = a["traction"]
    if tr["wheelspin_per_lap"] >= 1:
        where = ", ".join(e["where"] for e in tr["wheelspin"][:3])
        add(2, "Traction", "Wheelspin on corner exit",
            f"{tr['wheelspin_per_lap']:.1f} wheelspin moments per lap ({where}) on the {tr['driven_axle']} axle.",
            [_change(params, "arb_r", -1) if tr["driven_axle"] == "rear" else _change(params, "arb_f", -1),
             _change(params, "lsd_accel", +5), _change(params, "tcs", +1)],
            "Also try short-shifting or a smoother throttle pick-up at those corners. "
            "More LSD lock helps traction but adds some exit understeer.")
    if tr["front_lockups_per_lap"] >= 0.5:
        add(2, "Brakes", "Front lock-ups",
            f"{tr['front_lockups_per_lap']:.1f} front lock-ups per lap.",
            [_change(params, "brake_balance", +1)], "Or ease off the initial brake pressure slightly.")
    if tr["rear_lockups_per_lap"] >= 0.5:
        add(2, "Brakes", "Rear lock-ups",
            f"{tr['rear_lockups_per_lap']:.1f} rear lock-ups per lap: the rear goes light under braking.",
            [_change(params, "brake_balance", -1)])

    ge = a["gearing"]
    if ge["limiter_s_per_lap"] >= 0.3:
        where = ge["limiter_where"][0]["where"] if ge["limiter_where"] else "the straights"
        extra = 10 if ge["limiter_s_per_lap"] < 2 else 15
        add(1, "Transmission", "Hitting the rev limiter",
            f"{ge['limiter_s_per_lap']:.1f}s per lap on the limiter in top gear ({where}), "
            f"capped at {ge['max_speed']:.0f} km/h.",
            [_change(params, "top_speed", +extra)],
            "Longer gearing gives up a little acceleration; check the lap time, not just top speed.")
    elif ge["top_gear_peak_rpm_pct"] is not None and ge["top_gear_peak_rpm_pct"] < 92:
        add(3, "Transmission", "Gearing too long",
            f"Top gear only reaches {ge['top_gear_peak_rpm_pct']}% of the rev limit.",
            [_change(params, "top_speed", -10)], "Shorter gears improve acceleration everywhere.")

    ride = a["ride"]
    if ride["bottoming"]:
        where = ", ".join(e["where"] for e in ride["bottoming"][:2])
        add(1, "Suspension", "Bottoming out",
            f"The car hits the bump stops at {where} "
            f"({ride['bottoming'][0]['per_lap']:.1f} times per lap at up to {ride['bottoming'][0]['speed']:.0f} km/h). "
            "That unsettles the car and scrubs speed.",
            [_change(params, "ride_height_f", +5), _change(params, "ride_height_r", +5)],
            "Alternatively stiffen the springs (+0.2 Hz natural frequency) to keep the car low.")

    ty = a["tyres"]
    if ty["front_minus_rear"] > 8:
        add(3, "Tyres", "Fronts running hot",
            f"Front tyres average {ty['front_minus_rear']:.0f}°C hotter than the rears, "
            "typical of a car that's scrubbing its fronts through understeer.", [])
    hot = [k for k in ("tfl", "tfr", "trl", "trr") if ty[k]["max"] > 100]
    if hot:
        add(2, "Tyres", "Tyres overheating",
            f"Peak temperatures over 100°C on {', '.join(TYRE_LABEL[k] for k in hot)}.", [])

    if not recs:
        add(3, "Overall", "No major setup issues found",
            "The car looks well balanced for this track. Focus on the driving tips.", [])
    recs.sort(key=lambda r: r["priority"])
    return recs


TYRE_LABEL = {"tfl": "front left", "tfr": "front right", "trl": "rear left", "trr": "rear right"}


def setup_comparison(store: Store, track_id: int) -> list[dict]:
    """How did each setup do at this track?"""
    sessions = store.list_sessions(track_id)
    by_setup: dict = {}
    for s in sessions:
        laps = [l for l in store.list_laps(s["id"]) if _valid(l)]
        if not laps:
            continue
        e = by_setup.setdefault(s["setup_id"], {"setup_id": s["setup_id"], "setup_name": s["setup_name"] or "No setup",
                                               "sessions": [], "times": []})
        e["sessions"].append(s["id"])
        e["times"] += [l["lap_time_ms"] for l in laps]
    out = []
    for e in by_setup.values():
        times = sorted(e["times"])
        last_session = max(e["sessions"])
        ca = car_analysis(store, last_session)
        b = ca.get("balance", {})
        out.append({
            "setup_id": e["setup_id"], "setup_name": e["setup_name"], "sessions": len(e["sessions"]),
            "laps": len(times), "best_ms": times[0], "top3_ms": round(statistics.mean(times[:3])),
            "balance_low": b.get("bands", {}).get("low") if b.get("available") else None,
            "balance_high": b.get("bands", {}).get("high") if b.get("available") else None,
            "wheelspin_per_lap": ca["traction"]["wheelspin_per_lap"],
            "limiter_s_per_lap": ca["gearing"]["limiter_s_per_lap"],
            "bottoming_per_lap": sum(x["per_lap"] for x in ca["ride"]["bottoming"]),
            "max_speed": ca["gearing"]["max_speed"],
        })
    out.sort(key=lambda r: r["best_ms"])
    return out
