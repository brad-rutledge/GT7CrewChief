"""GT7 car setup ("tuning sheet") fields, with ranges and descriptions."""

from __future__ import annotations

# key: (label, group, unit, min, max, step, default, help)
FIELDS: dict[str, tuple] = {
    "ride_height_f": ("Ride height (front)", "Suspension", "mm", 50, 150, 1, 70, "Body height at the front axle."),
    "ride_height_r": ("Ride height (rear)", "Suspension", "mm", 50, 150, 1, 75, "Body height at the rear axle."),
    "nat_freq_f": ("Natural frequency (front)", "Suspension", "Hz", 1.0, 5.0, 0.01, 3.20, "Spring stiffness, front."),
    "nat_freq_r": ("Natural frequency (rear)", "Suspension", "Hz", 1.0, 5.0, 0.01, 3.40, "Spring stiffness, rear."),
    "arb_f": ("Anti-roll bar (front)", "Suspension", "", 1, 10, 1, 6, "Stiffer front bar = more understeer."),
    "arb_r": ("Anti-roll bar (rear)", "Suspension", "", 1, 10, 1, 5, "Stiffer rear bar = more oversteer."),
    "damp_comp_f": ("Damping compression (front)", "Suspension", "%", 20, 40, 1, 30, ""),
    "damp_comp_r": ("Damping compression (rear)", "Suspension", "%", 20, 40, 1, 30, ""),
    "damp_ext_f": ("Damping expansion (front)", "Suspension", "%", 30, 50, 1, 40, ""),
    "damp_ext_r": ("Damping expansion (rear)", "Suspension", "%", 30, 50, 1, 40, ""),
    "camber_f": ("Camber angle (front)", "Suspension", "deg", 0.0, 6.0, 0.1, 3.0, ""),
    "camber_r": ("Camber angle (rear)", "Suspension", "deg", 0.0, 6.0, 0.1, 2.0, ""),
    "toe_f": ("Toe angle (front)", "Suspension", "deg", -1.0, 1.0, 0.01, 0.0, "Negative = toe out."),
    "toe_r": ("Toe angle (rear)", "Suspension", "deg", -1.0, 1.0, 0.01, 0.2, "Positive = toe in."),
    "lsd_initial": ("LSD initial torque", "Differential", "", 5, 60, 1, 10, ""),
    "lsd_accel": ("LSD acceleration sensitivity", "Differential", "", 5, 60, 1, 20,
                  "Higher locks more on throttle: less inside-wheel spin, more power understeer."),
    "lsd_brake": ("LSD braking sensitivity", "Differential", "", 5, 60, 1, 10, ""),
    "downforce_f": ("Downforce (front)", "Aerodynamics", "", 200, 500, 5, 350, "More front downforce = less high-speed understeer."),
    "downforce_r": ("Downforce (rear)", "Aerodynamics", "", 400, 900, 5, 650, "More rear downforce = more stability, more drag."),
    "brake_balance": ("Brake balance", "Brakes", "", -5, 5, 1, 0, "Negative moves bias to the front, positive to the rear."),
    "top_speed": ("Transmission top speed", "Transmission", "km/h", 200, 400, 1, 285,
                  "Fully customisable transmission: auto-sets the gear ratios."),
    "tcs": ("Traction control", "Electronics", "", 0, 5, 1, 1, ""),
    "power_restrictor": ("Power restrictor", "Engine", "%", 70, 100, 1, 100, ""),
    "ballast": ("Ballast", "Weight", "kg", 0, 200, 1, 0, ""),
}

GROUPS = ["Suspension", "Differential", "Aerodynamics", "Brakes", "Transmission", "Electronics",
          "Engine", "Weight"]


def defaults() -> dict:
    return {k: v[6] for k, v in FIELDS.items()}


def normalise(values: dict) -> dict:
    """Fill missing fields with defaults and clamp to range."""
    out = defaults()
    for k, v in (values or {}).items():
        if k in FIELDS and v is not None and v != "":
            lo, hi = FIELDS[k][3], FIELDS[k][4]
            out[k] = min(hi, max(lo, float(v)))
            if float(FIELDS[k][5]).is_integer():
                out[k] = int(round(out[k]))
    return out


def schema() -> list[dict]:
    return [{"key": k, "label": v[0], "group": v[1], "unit": v[2], "min": v[3], "max": v[4],
             "step": v[5], "default": v[6], "help": v[7]} for k, v in FIELDS.items()]
