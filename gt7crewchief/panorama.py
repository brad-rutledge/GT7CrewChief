"""An approximate Mount Panorama (Bathurst) circuit for testing without a PS5.

This is NOT surveyed data. It is built from the real corner sequence, the
6.213 km lap length, the anticlockwise direction and the ~170 m climb from
Hell Corner to Skyline, so it behaves like Bathurst: a long uphill
Mountain Straight, a tight and twisty top section, a plunge through the
Dipper and Forrest's Elbow, then the flat-out Conrod Straight and the Chase.

When you drive the real Mount Panorama in GT7 the portal learns the exact
layout from your own telemetry instead.
"""

from __future__ import annotations

import math

from .track import STEP_M, Corner, Track, curvature, default_sectors, resample, smooth

LENGTH_M = 6213.0
NAME = "Mount Panorama (test layout)"

# ("S", length) is a straight; ("C", degrees, radius, name) is a constant-radius arc.
# Positive degrees turn left. Total turning is +360 (anticlockwise lap).
_LAYOUT = [
    ("S", 450),
    ("C", 90, 30, "Hell Corner"),
    ("S", 500),
    ("C", -12, 300, None),  # kink on the Mountain Straight
    ("S", 450),
    ("C", -65, 45, "Griffins Bend"),
    ("S", 200),
    ("C", 115, 20, "The Cutting"),
    ("C", -20, 60, None),
    ("S", 230),
    ("C", -55, 55, "Reid Park"),
    ("S", 220),
    ("C", 45, 110, "Sulman Park"),
    ("S", 220),
    ("C", 60, 85, "McPhillamy Park"),
    ("S", 180),
    ("C", -70, 45, "Skyline"),
    ("S", 40),
    ("C", 45, 40, "The Esses"),
    ("S", 20),
    ("C", -70, 35, None),
    ("S", 30),
    ("C", 75, 35, "The Dipper"),
    ("S", 280),
    ("C", 122, 22, "Forrest's Elbow"),
    ("S", 1150),
    ("C", -15, 220, "The Chase"),
    ("S", 30),
    ("C", 45, 130, None),
    ("S", 20),
    ("C", -20, 180, None),
    ("S", 320),
    ("C", 95, 25, "Murray's Corner"),
    ("S", 450),
]

# Elevation (m above the start line) at the end of each named feature.
_ELEVATION = {
    "start": 0, "Hell Corner": -2, "Griffins Bend": 38, "The Cutting": 75, "Reid Park": 100,
    "Sulman Park": 125, "McPhillamy Park": 150, "Skyline": 172, "The Esses": 166,
    "The Dipper": 146, "Forrest's Elbow": 118, "The Chase": 22, "Murray's Corner": 3, "end": 0,
}

# Corner names for the coaching tables, in lap order.
CORNER_NAMES = ["Hell Corner", "Griffins Bend", "The Cutting", "Reid Park", "Sulman Park",
                "McPhillamy Park", "Skyline", "The Esses", "The Dipper", "Forrest's Elbow",
                "The Chase", "Murray's Corner"]


def _straight_lengths() -> list[float]:
    """Straight lengths, adjusted so the lap closes on itself and totals LENGTH_M.

    The layout's straight lengths are rough. We find the smallest proportional
    change to them that (a) makes the loop end where it starts and (b) keeps the
    lap length, i.e. a weighted minimum-norm solution of three linear constraints.
    """
    arcs = sum(abs(math.radians(seg[1])) * seg[2] for seg in _LAYOUT if seg[0] == "C")
    straights = [seg[1] for seg in _LAYOUT if seg[0] == "S"]
    scale = (LENGTH_M - arcs) / sum(straights)
    lengths = [x * scale for x in straights]
    # Walk the layout to get each straight's heading and the closure error.
    heading, ex, ez, units = 0.0, 0.0, 0.0, []
    k = 0
    for seg in _LAYOUT:
        if seg[0] == "S":
            u = (math.cos(heading), math.sin(heading))
            units.append(u)
            ex += u[0] * lengths[k]
            ez += u[1] * lengths[k]
            k += 1
        else:
            a = math.radians(seg[1])
            r = seg[2]
            # exact chord of a circular arc
            ex += r * (math.sin(heading + a) - math.sin(heading)) * (1 if a > 0 else -1)
            ez += r * (-math.cos(heading + a) + math.cos(heading)) * (1 if a > 0 else -1)
            heading += a
    rows = [[u[0] for u in units], [u[1] for u in units], [1.0] * len(units)]
    rhs = [-ex, -ez, 0.0]
    w = [x * x for x in lengths]
    m = [[sum(rows[i][k] * w[k] * rows[j][k] for k in range(len(w))) for j in range(3)] for i in range(3)]
    lam = _solve3(m, rhs)
    return [lengths[k] + w[k] * sum(rows[i][k] * lam[i] for i in range(3)) for k in range(len(w))]


def _solve3(m, b):
    det = lambda a: (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1])  # noqa: E731
                     - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                     + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    d = det(m)
    out = []
    for c in range(3):
        mc = [[b[r] if cc == c else m[r][cc] for cc in range(3)] for r in range(3)]
        out.append(det(mc) / d)
    return out


def _centreline() -> tuple[list[tuple[float, float, float]], list[tuple[float, str]]]:
    straight_lengths = iter(_straight_lengths())

    pts = [(0.0, 0.0)]
    marks: list[tuple[float, str]] = [(0.0, "start")]
    heading = 0.0
    s = 0.0
    step = 1.0
    for seg in _LAYOUT:
        if seg[0] == "S":
            length, turn = next(straight_lengths), 0.0
        else:
            length = abs(math.radians(seg[1])) * seg[2]
            turn = math.radians(seg[1]) / length  # rad per metre
        n = max(1, int(length / step))
        for _ in range(n):
            heading += turn * length / n
            x, z = pts[-1]
            pts.append((x + math.cos(heading) * length / n, z + math.sin(heading) * length / n))
            s += length / n
        if seg[0] == "C" and seg[3]:
            marks.append((s, seg[3]))
    marks.append((s, "end"))

    # Close the loop: spread the small end-point error along the lap.
    ex, ez = pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]
    total = s
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    pts = [(x - ex * c / total, z - ez * c / total) for (x, z), c in zip(pts, cum)]

    # Elevation: smooth (cosine) interpolation between the named key points.
    keys = [(d, _ELEVATION[name]) for d, name in marks if name in _ELEVATION]
    out = []
    k = 0
    for (x, z), c in zip(pts[:-1], cum[:-1]):
        while k < len(keys) - 2 and keys[k + 1][0] < c:
            k += 1
        (d0, e0), (d1, e1) = keys[k], keys[k + 1]
        f = 0.0 if d1 <= d0 else min(1.0, max(0.0, (c - d0) / (d1 - d0)))
        f = (1 - math.cos(f * math.pi)) / 2
        out.append((x, e0 + (e1 - e0) * f, z))
    # Local bumps: the hump on Conrod Straight and the compression before the Chase.
    named = dict((name, d) for d, name in marks)
    bumps = [(named["Forrest's Elbow"] + 950, 1.4, 40.0), (named["The Chase"] - 200, -1.2, 40.0)]
    for i, c in enumerate(cum[:-1]):
        x, y, z = out[i]
        y += sum(h * math.exp(-((c - d) / w) ** 2) for d, h, w in bumps)
        out[i] = (x, y, z)
    return out, marks


def build() -> Track:
    raw, marks = _centreline()
    path = resample(raw + [raw[0]], STEP_M)
    track = Track(NAME, path)
    track.corners = _named_corners(track)
    track.sectors = default_sectors(track.length, track.corners)
    return track


def _named_corners(track: Track) -> list[Corner]:
    """Corner zones from the layout, merging the multi-part ones (Esses, Chase)."""
    kappa = smooth(curvature(track.path), 7)
    zones = []
    s = 0.0
    straight_lengths = iter(_straight_lengths())
    current = None
    for seg in _LAYOUT:
        length = next(straight_lengths) if seg[0] == "S" else abs(math.radians(seg[1])) * seg[2]
        if seg[0] == "C" and abs(seg[1]) >= 30 or (seg[0] == "C" and seg[3]):
            if seg[3] is None and current is not None and s - current["end"] < 60:
                current["end"] = s + length
                current["turn"] += seg[1]
            else:
                current = {"name": seg[3] or "", "start": s, "end": s + length, "turn": seg[1]}
                zones.append(current)
        elif seg[0] == "C" and seg[3] is None and current is not None and s - current["end"] < 60:
            current["end"] = s + length
        s += length
    out = []
    f = track.length / s  # layout metres -> resampled track metres (~1.0)
    for z in zones:
        if not z["name"]:
            continue
        z["start"] *= f
        z["end"] *= f
        a, b = int(z["start"] / STEP_M), int(z["end"] / STEP_M)
        apex = max(range(a, max(a + 1, b)), key=lambda i: abs(kappa[i % len(kappa)])) * STEP_M
        out.append(Corner(z["name"], z["start"], apex, z["end"], "left" if z["turn"] > 0 else "right"))
    return out
