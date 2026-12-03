"""Command line entry point."""

from __future__ import annotations

import argparse
import sys
import time

from . import __version__, console
from .engineer import CrewChief, EngineerConfig, format_laptime
from .packet import Telemetry


def _dash_line(t: Telemetry, chief: CrewChief) -> str:
    laps = chief.laps_of_fuel(t.fuel_level)
    fuel_laps = f"{laps:4.1f} laps" if laps is not None else "-- laps"
    if t.total_laps > 0:
        lap = "FIN" if t.current_lap > t.total_laps else f"{t.current_lap}/{t.total_laps}"
    else:
        lap = f"{t.current_lap}"
    gear = "N" if t.gear == 0 else ("R" if t.gear == 15 else str(t.gear))
    temps = "/".join(f"{x:.0f}" for x in t.tyre_temps)
    state = "PAUSED" if t.paused else ("LOADING" if t.loading else "")
    return (f"Lap {lap:>5} | {t.speed_kph:5.0f} km/h | G{gear} | {t.engine_rpm:5.0f} rpm | "
            f"fuel {t.fuel_level:5.1f}/{t.fuel_capacity:.0f} ({fuel_laps}) | tyres {temps} | "
            f"last {format_laptime(t.last_lap_ms)} best {format_laptime(t.best_lap_ms)} {state}").rstrip()


def _drive(source, chief: CrewChief, radio, dashboard: bool) -> None:
    last_dash = 0.0
    waiting_since = None
    for t in source:
        if t is None:
            if waiting_since is None:
                waiting_since = time.monotonic()
                console.log("No telemetry yet. Is GT7 running and on track? Is the PS5 IP right?")
            continue
        waiting_since = None
        for msg in chief.update(t):
            radio.send(msg)
        now = time.monotonic()
        if dashboard and now - last_dash > 0.2:
            last_dash = now
            console.set_status(_dash_line(t, chief))


def _config(args) -> EngineerConfig:
    return EngineerConfig(
        tyre_hot_c=args.tyre_hot,
        tyre_cold_c=args.tyre_cold,
        fuel_warning_laps=args.fuel_warning_laps,
        report_lap_times=not args.no_lap_times,
        report_fuel_every_lap=not args.no_fuel_reports,
    )


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--voice", choices=["auto", "pyttsx3", "console"], default="auto",
                   help="speech backend (default: auto-detect)")
    p.add_argument("--rate", type=int, default=185, help="speech rate, words per minute")
    p.add_argument("--no-dashboard", action="store_true", help="don't print the live status line")
    p.add_argument("--tyre-hot", type=float, default=100.0, help="tyre overheat warning, deg C")
    p.add_argument("--tyre-cold", type=float, default=50.0, help="cold tyre warning, deg C")
    p.add_argument("--fuel-warning-laps", type=float, default=2.0,
                   help="warn when fuel left is below this many laps")
    p.add_argument("--no-lap-times", action="store_true", help="don't read out lap times")
    p.add_argument("--no-fuel-reports", action="store_true",
                   help="don't report fuel every lap (warnings still play)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="gt7crewchief", description="A race engineer for Gran Turismo 7.")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    run = sub.add_parser("run", help="connect to the PS5 and start the crew chief")
    run.add_argument("--ps-ip", required=True,
                     help="IP address of your PS5 (Settings > Network > View Connection Status)")
    run.add_argument("--record", metavar="FILE", help="also save raw telemetry to FILE for replay")
    _add_common(run)

    rep = sub.add_parser("replay", help="replay a recorded session through the crew chief")
    rep.add_argument("file")
    rep.add_argument("--speed", type=float, default=1.0, help="playback speed, 0 = as fast as possible")
    _add_common(rep)

    sim = sub.add_parser("simulate", help="pretend to be a PS5 running a short race (for testing)")
    sim.add_argument("--laps", type=int, default=5)
    sim.add_argument("--lap-time", type=float, default=30.0, help="seconds per lap")
    sim.add_argument("--speed", type=float, default=1.0, help="time multiplier")
    sim.add_argument("--once", action="store_true", help="exit after one race")

    args = parser.parse_args(argv)

    if args.cmd == "simulate":
        from .simulator import serve
        try:
            serve(speed=args.speed, loop=not args.once, total_laps=args.laps, lap_time_s=args.lap_time)
        except KeyboardInterrupt:
            pass
        return 0

    from .voice import Radio
    radio = Radio(backend=None if args.voice == "auto" else args.voice, rate=args.rate)
    print(f"Voice: {radio.backend.name}", file=sys.stderr)
    chief = CrewChief(_config(args))
    dashboard = not args.no_dashboard

    try:
        if args.cmd == "replay":
            from .recording import replay
            _drive(replay(args.file, speed=args.speed), chief, radio, dashboard)
        else:
            from .client import TelemetryClient
            from .recording import Recorder
            recorder = Recorder(args.record) if args.record else None
            client = TelemetryClient(args.ps_ip, recorder=recorder)
            print(f"Sending heartbeat to {args.ps_ip}:33739, listening on UDP 33740. Ctrl+C to quit.",
                  file=sys.stderr)
            try:
                _drive(client.packets(), chief, radio, dashboard)
            finally:
                client.close()
                if recorder:
                    recorder.close()
    except KeyboardInterrupt:
        console.finish()
        print("Signing off.", file=sys.stderr)
        radio.close(drain=False)
        return 0
    radio.close()
    console.finish()
    return 0


if __name__ == "__main__":
    sys.exit(main())
