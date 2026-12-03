"""Track geometry: centre-line paths, lap-distance projection, corners and sectors.

Coordinates follow GT7: ``x`` and ``z`` are horizontal, ``y`` is up, all in metres.
GT7 doesn't say which circuit you're on, so a track is learned from the first
clean lap driven there and later sessions are matched to it by shape.
"""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field

STEP_M = 2.0  # spacing of stored track paths


@dataclass
class Corner:
    name: str
    start: float  # lap distance (m) where the corner begins
    apex: float
    end: float
    direction: str = ""  # "left" / "right"

    def to_dict(self) -> dict:
        return {"name": self.name, "start": round(self.start, 1), "apex": round(self.apex, 1),
                "end": round(self.end, 1), "direction": self.direction}

    @classmethod
    def from_dict(cls, d: dict) -> "Corner":
        return cls(d["name"], d["start"], d["apex"], d["end"], d.get("direction", ""))


@dataclass
class Track:
    name: str
    path: list[tuple[float, float, float]]  # evenly spaced (x, y, z), STEP_M apart, closed loop
    sectors: list[float] = field(default_factory=list)  # sector boundaries (excl. 0 and length)
    corners: list[Corner] = field(default_factory=list)
    id: int | None = None

    def __post_init__(self):
        self.cum = cumulative(self.path)

    @property
    def length(self) -> float:
        # closed loop: include the segment from the last point back to the first
        return self.cum[-1] + _dist(self.path[-1], self.path[0])

    def point_at(self, s: float) -> tuple[float, float, float]:
        s %= self.length
        i = min(bisect.bisect_right(self.cum, s) - 1, len(self.path) - 1)
        a = self.path[i]
        b = self.path[(i + 1) % len(self.path)]
        seg = (self.cum[i + 1] if i + 1 < len(self.cum) else self.length) - self.cum[i]
        f = 0.0 if seg <= 0 else (s - self.cum[i]) / seg
        return tuple(a[k] + (b[k] - a[k]) * f for k in range(3))

    def corner_at(self, s: float) -> Corner | None:
        for c in self.corners:
            if c.start <= s <= c.end:
                return c
        return None


# --------------------------------------------------------------------------- geometry helpers
def _dist(a, b) -> float:
    return math.sqrt(sum((a[k] - b[k]) ** 2 for k in range(3)))


def cumulative(points) -> list[float]:
    out = [0.0]
    for a, b in zip(points, points[1:]):
        out.append(out[-1] + _dist(a, b))
    return out


def resample(points, step: float = STEP_M) -> list[tuple[float, float, float]]:
    """Resample a polyline to evenly spaced points."""
    cum = cumulative(points)
    total = cum[-1]
    n = max(2, int(total / step))
    out = []
    j = 0
    for i in range(n):
        s = i * total / n
        while j < len(cum) - 2 and cum[j + 1] < s:
            j += 1
        seg = cum[j + 1] - cum[j]
        f = 0.0 if seg <= 0 else (s - cum[j]) / seg
        a, b = points[j], points[j + 1]
        out.append(tuple(a[k] + (b[k] - a[k]) * f for k in range(3)))
    return out


def smooth(values: list[float], window: int, circular: bool = True) -> list[float]:
    """Moving average (window in samples)."""
    n = len(values)
    if window <= 1 or n == 0:
        return list(values)
    half = window // 2
    out = []
    if circular:
        acc = sum(values[i % n] for i in range(-half, half + 1))
        for i in range(n):
            out.append(acc / (2 * half + 1))
            acc += values[(i + half + 1) % n] - values[(i - half) % n]
    else:
        prefix = [0.0]
        for v in values:
            prefix.append(prefix[-1] + v)
        for i in range(n):
            lo, hi = max(0, i - half), min(n, i + half + 1)
            out.append((prefix[hi] - prefix[lo]) / (hi - lo))
    return out


def curvature(path, step: float = STEP_M, span: int = 5) -> list[float]:
    """Signed curvature (1/m) in the horizontal plane. Positive = turning left (anticlockwise)."""
    n = len(path)
    heads = [math.atan2(path[(i + 1) % n][2] - path[i][2], path[(i + 1) % n][0] - path[i][0])
             for i in range(n)]
    out = []
    for i in range(n):
        d = heads[(i + span) % n] - heads[(i - span) % n]
        d = (d + math.pi) % (2 * math.pi) - math.pi
        out.append(d / (2 * span * step))
    return out


# --------------------------------------------------------------------------- projection
class Projector:
    """Maps world positions to lap distance along a track, quickly, for a whole lap."""

    def __init__(self, track: Track):
        self.track = track
        self.xz = [(p[0], p[2]) for p in track.path]
        self.n = len(self.xz)

    def _nearest(self, x: float, z: float, lo: int, hi: int) -> tuple[float, float]:
        best_d2, best_s = float("inf"), 0.0
        n, cum, length = self.n, self.track.cum, self.track.length
        for k in range(lo, hi):
            i = k % n
            ax, az = self.xz[i]
            bx, bz = self.xz[(i + 1) % n]
            dx, dz = bx - ax, bz - az
            seg2 = dx * dx + dz * dz
            f = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / seg2))
            px, pz = ax + dx * f, az + dz * f
            d2 = (x - px) ** 2 + (z - pz) ** 2
            if d2 < best_d2:
                seg_len = math.sqrt(seg2)
                best_d2, best_s = d2, (cum[i] + f * seg_len) % length
        return best_s, math.sqrt(best_d2)

    def project(self, xs, zs) -> tuple[list[float], list[float]]:
        """Return (lap distance, off-line distance) for each sample of one lap.

        Distances are unwrapped so they run from about 0 to the track length even
        though the start line sits at the seam of the closed loop.
        """
        out_s, out_err = [], []
        idx = None
        step = self.track.length / self.n
        for x, z in zip(xs, zs):
            if idx is None:
                s, err = self._nearest(x, z, 0, self.n)
            else:
                s, err = self._nearest(x, z, idx - 40, idx + 60)
                if err > 30:  # lost track of where we are (e.g. a teleport): search everywhere
                    s, err = self._nearest(x, z, 0, self.n)
            idx = int(s / step)
            out_s.append(s)
            out_err.append(err)
        return unwrap_lap(out_s, self.track.length), out_err


def unwrap_lap(s: list[float], length: float) -> list[float]:
    """Fix the start/finish seam: early samples near ``length`` become ~0, late ones near 0 become ~length."""
    n = len(s)
    out = list(s)
    for i in range(n):
        frac = i / max(1, n - 1)
        if frac < 0.2 and out[i] > length * 0.6:
            out[i] -= length
        elif frac > 0.8 and out[i] < length * 0.4:
            out[i] += length
    # enforce monotonic progress (small backwards jitter only)
    for i in range(1, n):
        if out[i] < out[i - 1]:
            out[i] = out[i - 1]
    return out


def match_score(track: Track, xs, zs, samples: int = 60) -> float:
    """Fraction of sampled lap positions that lie within 25 m of the track path."""
    if not xs:
        return 0.0
    proj = Projector(track)
    idxs = [int(i * (len(xs) - 1) / max(1, samples - 1)) for i in range(samples)]
    near = sum(1 for i in idxs if proj._nearest(xs[i], zs[i], 0, proj.n)[1] < 25.0)
    return near / len(idxs)


# --------------------------------------------------------------------------- corners & sectors
def detect_corners(path, speeds: list[float] | None = None, step: float = STEP_M) -> list[Corner]:
    """Find corners from curvature (and the speed trace if available).

    A corner is a stretch where the radius is under ~250 m. Corners closer than
    60 m are merged (chicanes count as one corner).
    """
    kappa = smooth(curvature(path, step), 9)
    n = len(kappa)
    threshold = 1 / 250
    corners: list[list[int]] = []
    i = 0
    while i < n:
        if abs(kappa[i]) > threshold:
            j = i
            while j < n and abs(kappa[j]) > threshold * 0.7:
                j += 1
            if (j - i) * step > 12:
                corners.append([i, j])
            i = j
        else:
            i += 1
    merged: list[list[int]] = []
    for c in corners:
        if merged and (c[0] - merged[-1][1]) * step < 60:
            merged[-1][1] = c[1]
        else:
            merged.append(c)
    out = []
    for k, (a, b) in enumerate(merged):
        if speeds:
            apex = min(range(a, b), key=lambda q: speeds[min(q, len(speeds) - 1)])
        else:
            apex = max(range(a, b), key=lambda q: abs(kappa[q]))
        turn = sum(kappa[a:b]) * step
        out.append(Corner(f"Turn {k + 1}", a * step, apex * step, b * step,
                          "left" if turn > 0 else "right"))
    return out


def default_sectors(length: float, corners: list[Corner], count: int = 3) -> list[float]:
    """Sector boundaries near equal thirds, nudged onto straights (between corners)."""
    out = []
    for k in range(1, count):
        target = length * k / count
        gaps = []
        prev_end = 0.0
        for c in corners + [Corner("", length, length, length)]:
            if c.start > prev_end:
                gaps.append((prev_end, c.start))
            prev_end = max(prev_end, c.end)
        best = target
        best_d = float("inf")
        for a, b in gaps:
            mid = (a + b) / 2
            p = min(max(target, a + 0.25 * (b - a)), b - 0.25 * (b - a)) if b - a > 40 else mid
            if abs(p - target) < best_d:
                best, best_d = p, abs(p - target)
        out.append(round(best, 1))
    return out


def track_from_lap(name: str, positions, speeds=None) -> Track:
    """Create a new track from one clean lap of positions [(x, y, z), ...]."""
    path = resample(list(positions), STEP_M)
    sp = None
    if speeds is not None:
        cum = cumulative(list(positions))
        total = cum[-1]
        sp = []
        j = 0
        for i in range(len(path)):
            s = i * total / len(path)
            while j < len(cum) - 2 and cum[j + 1] < s:
                j += 1
            sp.append(speeds[j])
    track = Track(name, path)
    track.corners = detect_corners(path, sp)
    track.sectors = default_sectors(track.length, track.corners)
    return track
