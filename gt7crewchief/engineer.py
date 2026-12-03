"""The crew chief: watches telemetry and decides what to say on the radio.

This module is pure logic -- feed it ``Telemetry`` snapshots with ``update()``
and it returns a list of ``Message`` objects. No networking or audio here,
which keeps it easy to test.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum

from .packet import Telemetry

TYRE_NAMES = ("front left", "front right", "rear left", "rear right")


class Priority(IntEnum):
    INFO = 0
    NORMAL = 1
    URGENT = 2


@dataclass(order=True)
class Message:
    priority: Priority
    text: str = field(compare=False)


@dataclass
class EngineerConfig:
    tyre_hot_c: float = 100.0  # warn above this
    tyre_cold_c: float = 50.0  # warn on cold tyres after the first lap
    tyre_warning_cooldown_s: float = 45.0
    fuel_warning_laps: float = 2.0  # "fuel is getting low" threshold
    fuel_critical_laps: float = 1.0  # "box this lap" threshold
    fuel_safety_margin_laps: float = 0.5  # extra fuel wanted when judging "enough to finish"
    report_lap_times: bool = True
    report_fuel_every_lap: bool = True
    packet_rate_hz: float = 60.0


def format_laptime(ms: int) -> str:
    """Format a lap time for display: 92456 -> '1:32.456'."""
    if ms is None or ms <= 0:
        return "--:--.---"
    minutes, rem = divmod(ms, 60_000)
    return f"{minutes}:{rem / 1000:06.3f}"


def speak_laptime(ms: int) -> str:
    """Format a lap time the way an engineer says it: 92456 -> '1 32.4'."""
    minutes, rem = divmod(ms, 60_000)
    seconds = rem / 1000
    tenths = f"{seconds:04.1f}"
    if minutes == 0:
        return f"{tenths} seconds"
    return f"{minutes} {tenths}"


def speak_delta(ms: int) -> str:
    secs = abs(ms) / 1000
    return f"{secs:.1f}"


def describe_tyres(names: list[str]) -> str:
    """['rear left', 'rear right'] -> 'both rears'; others joined naturally."""
    names = list(names)
    groups = []
    for axle in ("front", "rear"):
        pair = [f"{axle} left", f"{axle} right"]
        if all(p in names for p in pair):
            groups.append(f"both {axle}s")
            names = [n for n in names if n not in pair]
    groups += [f"the {n}" for n in names]
    if len(groups) == 1:
        return groups[0]
    return ", ".join(groups[:-1]) + " and " + groups[-1]


class CrewChief:
    def __init__(self, config: EngineerConfig | None = None):
        self.config = config or EngineerConfig()
        self.reset()

    # ------------------------------------------------------------------ state
    def reset(self) -> None:
        self.prev: Telemetry | None = None
        self.packets = 0
        self.greeted = False
        self.announced_grid = False
        self.lap_start_fuel: float | None = None
        self.fuel_per_lap: list[float] = []
        self.lap_times: list[int] = []
        self.pending_lap: tuple[int, int, int] | None = None  # (lap no, old last_lap_ms, deadline packet)
        self.fuel_warning_level = 0  # 0 none, 1 low, 2 critical
        self.tyre_last_warned: dict[str, float] = {}
        self.tyre_hot_count = 0
        self.finished = False
        self.total_laps = 0
        self.refuelling = False
        self.lap_fuel_valid = False  # False for a lap that contained a pit stop
        self.after_lap_report: list[Message] = []  # said right after the pending lap report

    @property
    def now_s(self) -> float:
        return self.packets / self.config.packet_rate_hz

    @property
    def avg_fuel_per_lap(self) -> float | None:
        recent = self.fuel_per_lap[-3:]
        if not recent:
            return None
        return sum(recent) / len(recent)

    def laps_of_fuel(self, fuel: float) -> float | None:
        avg = self.avg_fuel_per_lap
        if avg is None or avg <= 0.01:
            return None
        return fuel / avg

    # ------------------------------------------------------------------ main
    def update(self, t: Telemetry) -> list[Message]:
        self.packets += 1
        out: list[Message] = []
        prev = self.prev

        if not self.greeted:
            self.greeted = True
            out.append(Message(Priority.URGENT, "Radio check. I'm receiving telemetry."))

        # A fresh session: lap counter went backwards (restart / new event).
        if prev is not None and t.current_lap < prev.current_lap and t.current_lap <= 1:
            greeted = self.greeted
            self.reset()
            self.greeted = greeted
            prev = None

        if not self.announced_grid and t.start_position > 0 and t.cars_in_race > 0:
            self.announced_grid = True
            out.append(Message(
                Priority.NORMAL,
                f"We start P{t.start_position} of {t.cars_in_race}. Let's have a clean start.",
            ))
        if t.total_laps > 0:
            self.total_laps = t.total_laps

        if t.paused or t.loading:
            self.prev = t
            return out

        if prev is not None:
            out += self._check_refuel(prev, t)
            out += self._check_lap(prev, t)
            out += self._check_tyres(t)
        out += self._resolve_pending_lap(t)

        if self.lap_start_fuel is None and t.current_lap >= 1:
            # Joined mid-lap: this lap's fuel figure would be partial.
            self.lap_start_fuel = t.fuel_level
            self.lap_fuel_valid = False

        self.prev = t
        return out

    # ------------------------------------------------------------------ checks
    def _check_refuel(self, prev: Telemetry, t: Telemetry) -> list[Message]:
        if t.fuel_level - prev.fuel_level > 0.05:
            # Fuel went up: we're being refuelled in the pits. Speak once it's done.
            self.refuelling = True
            # The lap that contains a stop doesn't give a usable consumption figure.
            self.lap_fuel_valid = False
            self.fuel_warning_level = 0
            return []
        if self.refuelling and t.fuel_level <= prev.fuel_level:
            self.refuelling = False
            msg = f"Fuel's in. {t.fuel_level:.0f} litres in the tank."
            laps = self.laps_of_fuel(t.fuel_level)
            if laps is not None:
                msg += f" That's good for about {laps:.0f} laps."
            return [Message(Priority.NORMAL, msg)]
        return []

    def _check_lap(self, prev: Telemetry, t: Telemetry) -> list[Message]:
        out: list[Message] = []
        if t.current_lap <= prev.current_lap:
            return out

        completed = prev.current_lap
        if completed >= 1:
            # Fuel used on the completed lap
            if self.lap_start_fuel is not None and self.lap_fuel_valid:
                used = self.lap_start_fuel - t.fuel_level
                if used > 0:
                    self.fuel_per_lap.append(used)
            # Lap time may arrive a few packets after the lap counter ticks over.
            deadline = self.packets + int(self.config.packet_rate_hz * 1.5)
            self.pending_lap = (completed, prev.last_lap_ms, deadline)
        self.lap_start_fuel = t.fuel_level
        self.lap_fuel_valid = True

        # Laps-to-go callouts for races.
        if self.total_laps > 0 and not self.finished:
            if t.current_lap > self.total_laps:
                self.finished = True
                flag = Message(Priority.NORMAL, "Chequered flag! Great job out there.")
                if self.pending_lap is not None:
                    self.after_lap_report.append(flag)
                else:
                    out.append(flag)
            elif t.current_lap == self.total_laps and self.total_laps > 1:
                out.append(Message(Priority.NORMAL, "Final lap. Bring it home."))
            elif t.current_lap == self.total_laps - 1 and self.total_laps > 3:
                out.append(Message(Priority.INFO, "Two laps to go."))
            elif t.current_lap == (self.total_laps + 1) // 2 + 1 and self.total_laps >= 6:
                out.append(Message(Priority.INFO, "Half way through the race."))
        return out

    def _resolve_pending_lap(self, t: Telemetry) -> list[Message]:
        if self.pending_lap is None:
            return []
        lap_no, old_last, deadline = self.pending_lap
        updated = t.last_lap_ms > 0 and t.last_lap_ms != old_last
        if not updated and self.packets < deadline:
            return []
        self.pending_lap = None
        out = self._lap_report(lap_no, t, t.last_lap_ms if updated else None)
        out += self.after_lap_report
        self.after_lap_report = []
        return out

    def _lap_report(self, lap_no: int, t: Telemetry, lap_ms: int | None) -> list[Message]:
        out: list[Message] = []
        parts: list[str] = []

        if lap_ms and self.config.report_lap_times:
            previous_best = min(self.lap_times) if self.lap_times else None
            self.lap_times.append(lap_ms)
            if previous_best is None:
                parts.append(f"Lap {lap_no}, {speak_laptime(lap_ms)}.")
            elif lap_ms < previous_best:
                parts.append(
                    f"New personal best! {speak_laptime(lap_ms)}, "
                    f"{speak_delta(previous_best - lap_ms)} quicker."
                )
            else:
                parts.append(
                    f"{speak_laptime(lap_ms)}, {speak_delta(lap_ms - previous_best)} off your best."
                )

        laps = None if self.finished else self.laps_of_fuel(t.fuel_level)
        if laps is not None and self.config.report_fuel_every_lap:
            parts.append(self._fuel_report(t, laps))

        if parts:
            out.append(Message(Priority.NORMAL, " ".join(parts)))
        out += self._fuel_warnings(t, laps)
        return out

    def _fuel_report(self, t: Telemetry, laps: float) -> str:
        msg = f"Fuel for {laps:.1f} laps."
        if self.total_laps > 0:
            # Laps left including the one we're on now.
            remaining = self.total_laps - t.current_lap + 1
            if remaining > 0:
                needed = remaining + self.config.fuel_safety_margin_laps
                if laps >= needed:
                    msg += " We're good to the end."
                else:
                    short = remaining - laps
                    msg += f" We're {max(short, 0.1):.1f} laps short, we'll need to stop."
        return msg

    def _fuel_warnings(self, t: Telemetry, laps: float | None) -> list[Message]:
        if laps is None:
            return []
        if self.total_laps > 0:
            remaining = self.total_laps - t.current_lap + 1
            if laps >= remaining:
                return []  # enough to finish (or race over), no need to nag
        if laps < self.config.fuel_critical_laps and self.fuel_warning_level < 2:
            self.fuel_warning_level = 2
            return [Message(Priority.URGENT, "Box, box! Box this lap, we're almost out of fuel.")]
        if laps < self.config.fuel_warning_laps and self.fuel_warning_level < 1:
            self.fuel_warning_level = 1
            return [Message(Priority.URGENT, "Fuel is getting low. Plan to box at the end of next lap.")]
        return []

    def _check_tyres(self, t: Telemetry) -> list[Message]:
        cfg = self.config
        hot = [(n, temp) for n, temp in zip(TYRE_NAMES, t.tyre_temps) if temp > cfg.tyre_hot_c]
        msgs: list[Message] = []
        if hot:
            # One shared cooldown, but allow an early repeat if it's getting worse.
            worse = len(hot) > self.tyre_hot_count + 1
            if self._cooldown_ok("hot", force=worse):
                self.tyre_hot_count = len(hot)
                if len(hot) == 4:
                    text = f"All four tyres are overheating, around {max(x for _, x in hot):.0f} degrees. Ease off a bit."
                elif len(hot) == 1:
                    text = f"The {hot[0][0]} is overheating, {hot[0][1]:.0f} degrees."
                else:
                    text = f"{describe_tyres([n for n, _ in hot]).capitalize()} are overheating."
                msgs.append(Message(Priority.NORMAL, text))
        else:
            self.tyre_hot_count = 0
        if not hot and self.lap_times and t.speed_kph > 60:
            cold = [n for n, temp in zip(TYRE_NAMES, t.tyre_temps) if 0 < temp < cfg.tyre_cold_c]
            if len(cold) == 4 and self._cooldown_ok("cold"):
                msgs.append(Message(Priority.INFO, "Tyres are cold, take it easy until they come in."))
        return msgs

    def _cooldown_ok(self, key: str, force: bool = False) -> bool:
        last = self.tyre_last_warned.get(key)
        if not force and last is not None and self.now_s - last < self.config.tyre_warning_cooldown_s:
            return False
        self.tyre_last_warned[key] = self.now_s
        return True
