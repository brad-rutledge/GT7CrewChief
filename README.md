# GT7 Crew Chief

A voice race engineer for **Gran Turismo 7**. It reads live telemetry from your PS5
over your home network and talks to you while you drive, like a real crew chief.

![GT7 Crew Chief running in a terminal](docs/screenshot.png)

It also saves every lap you drive and has a **web portal** for studying them: lap and sector
times, telemetry traces to compare against your best, corner-by-corner coaching, handling
analysis, and GT7 tuning suggestions.

![Lap analysis in the portal](docs/portal-lap-analysis.png)

## Quick start: try the portal with demo data

```bash
pip install -e ".[voice,fast]"
gt7crewchief demo      # three practice sessions at Mount Panorama, ~20 seconds
gt7crewchief portal --db ~/.gt7crewchief/demo.db
```

The demo uses a **test layout of Mount Panorama** built from the real corner sequence, the 6.2 km
length and the 174 m climb to Skyline (it is approximate, not surveyed). A simulated GT3 car and
driver run three sessions, changing the setup each time, so every page has something real to show.

## The portal

| Page | What you get |
|---|---|
| **Sessions** | Every session with track, car, setup, lap count and best lap; personal bests per track |
| **Session → Laps** | Lap-time chart, lap table with sector times (session-best sectors outlined), theoretical best (best sectors) and ideal lap (best of every corner), consistency |
| **Lap analysis** | Pick any lap and any reference lap (from any session at that track). Track map coloured by time gained/lost or speed, synced traces (delta, speed, throttle, brake, gear, steering, lateral g) with drag-to-zoom, sector deltas, and a corner table: braking point, entry/minimum/exit speed, full-throttle point and what you did differently |
| **Session → Coaching** | Where the time is (map + ranked corners), your ideal lap, consistency, and recurring habits ("you're usually later back to full throttle at Forrest's Elbow, 7 of 7 laps") |
| **Session → Car & setup** | Handling balance (understeer/oversteer) by corner speed and by corner phase, per corner; wheelspin and lock-ups and where; rev limiter time; bottoming out; tyre temperatures; and **tuning suggestions in GT7 terms** with exact values from your setup sheet (e.g. *Downforce (front) 350 → 380*). One click creates a new setup with the changes |
| **Tracks** | Learned track maps, rename tracks and corners, fastest laps, and a **setup comparison** at that track (lap times, balance, wheelspin, limiter, bottoming per setup) |
| **Setups** | Your GT7 tuning sheets (suspension, LSD, aero, brake balance, gearing, ...). Attach a setup to a session so suggestions use your real values |
| **Live** | Car on the track map, speed, gear, pedals, lap time, live delta to your best lap, fuel and tyres |

![Coaching](docs/portal-coaching.png)
![Car and setup analysis](docs/portal-car-setup.png)

### Using it with your PS5

```bash
gt7crewchief run --ps-ip 192.168.1.50 --portal
```

This runs the voice crew chief, saves every lap to `~/.gt7crewchief/gt7crewchief.db`, and serves
the portal at http://localhost:8077 (add `--host 0.0.0.0` to open it on a phone or tablet on the
same network). Afterwards, `gt7crewchief portal` opens the portal on its own.

- **Tracks are learned.** GT7 doesn't send which circuit you're on, so your first clean lap at a
  track creates it (corners detected automatically as Turn 1, Turn 2, ...). Rename the track and
  its corners on the Tracks page. Later sessions are matched to it by shape.
- **Handling analysis needs steering data.** The crew chief asks GT7 for the extended telemetry
  packet that includes the steering angle (heartbeat `B`, GT7 1.42+) and falls back to the basic
  packet on older versions; then the balance section is unavailable but everything else works.
- **Setups are entered by you.** GT7 doesn't send setup values, so enter your tuning sheet on the
  Setups page and pick it on the session (or pass `--setup ID` to `run`).
- How the handling numbers work: the portal compares the steering you use with what a perfectly
  neutral car would need on the same line, per g of cornering (steering-wheel degrees per g).
  The absolute values depend on the car's steering ratio, so compare setups and corners against
  each other rather than reading too much into one number.

To try the whole live path without a PS5, stream the simulated Mount Panorama:

```bash
gt7crewchief simulate --track panorama --laps 5      # terminal 1: a fake PS5
gt7crewchief run --ps-ip 127.0.0.1 --portal          # terminal 2
```

## Voice callouts

| Callout | When |
|---|---|
| Grid position | Before the start ("We start P4 of 12") |
| Lap time + delta | Every lap, compared to your best; personal bests called out |
| Fuel | Laps of fuel remaining (average of last 3 laps), and whether you can finish the race |
| Fuel warnings | "Plan to box" below 2 laps, "Box, box!" below 1 lap (silent if you can make the finish) |
| Pit stop | Confirms the refuel and how many laps it's good for |
| Race progress | Half way, two laps to go, final lap, chequered flag |
| Tyres | Overheating tyres (default > 100 °C), cold tyres after the first lap |

Messages are spoken on a background thread, most urgent first, and stale low-priority
messages are dropped so you never hear old news. Nothing is said while the game is paused.

## Requirements

- A PS5 running GT7, and a PC/Mac/Linux machine on the **same local network**
- Python 3.10+
- Optional: `pyttsx3` for the best speech (Windows/macOS/Linux). Without it the app uses
  macOS `say`, Windows PowerShell speech, or `espeak`, and finally plain text.

## Install

```bash
git clone <this repo> && cd GT7CrewChief
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -e ".[voice,fast]"
```

## Run it

1. Find your PS5's IP address: **Settings → Network → View Connection Status → IPv4 Address**.
2. Start GT7 and get on track (telemetry is only sent while you're driving or in a replay).
3. Run:

```bash
gt7crewchief run --ps-ip 192.168.1.50
```

You'll see a live status line and hear the radio. Press `Ctrl+C` to stop.

Useful options:

```
--record session.gt7     save raw telemetry so you can replay it later
--voice console          text only, no speech
--rate 200               speech speed (words per minute)
--tyre-hot 95            tyre overheat threshold in deg C
--fuel-warning-laps 3    warn earlier about fuel
--no-lap-times           don't read out lap times
--no-fuel-reports        only speak fuel warnings, not the every-lap report
--no-dashboard           hide the live status line
```

### Replay a recording

```bash
gt7crewchief replay session.gt7 --speed 4
```

### Try it without a PS5

The built-in simulator pretends to be a PS5 running a short race (with a pit stop and
an overheating moment):

```bash
# terminal 1
gt7crewchief simulate --laps 5 --lap-time 30
# terminal 2
gt7crewchief run --ps-ip 127.0.0.1
```

## Troubleshooting

- **"No telemetry yet"**: check the IP; make sure you're on track (not in a menu);
  allow Python through your firewall for **UDP port 33740** (Windows will usually prompt
  the first time). The PC and PS5 must be on the same subnet. Some mesh/guest Wi-Fi
  networks block device-to-device traffic.
- **No voice**: run with `--voice console` to confirm telemetry works, then
  `pip install pyttsx3`. On Linux install `espeak-ng`.
- Only one app can receive GT7 telemetry on a machine at a time (port 33740).

## How it works

GT7 has a hidden "Simulator Interface". Send the single byte `A` to the PS5 on UDP
port **33739** and it streams a 296-byte packet to you on port **33740** about 60 times
a second. The heartbeat must be repeated, or the stream stops. Each packet is encrypted with
**Salsa20** using the key `Simulator Interface Packet GT7 ver 0.0` (first 32 bytes),
with a nonce built from 4 bytes at offset `0x40` (`iv1`) and `iv1 ^ 0xDEADBEAF`.
A valid decrypted packet starts with the magic `0x47375330`.

Code layout:

| Module | What it does |
|---|---|
| `gt7crewchief/salsa20.py` | Pure-Python Salsa20 (uses pycryptodome if installed) |
| `gt7crewchief/packet.py` | Decrypt + parse packets into a `Telemetry` dataclass |
| `gt7crewchief/client.py` | UDP socket + heartbeat to the PS5 |
| `gt7crewchief/engineer.py` | The crew chief logic: telemetry in, `Message`s out (no I/O) |
| `gt7crewchief/voice.py` | Prioritised text-to-speech queue |
| `gt7crewchief/recording.py` | Record/replay raw packets |
| `gt7crewchief/simulator.py` | Fake PS5 for testing |
| `gt7crewchief/cli.py` | Command line interface and live dashboard |
| `gt7crewchief/store.py` | SQLite database of tracks, sessions, laps (full 60 Hz telemetry) and setups |
| `gt7crewchief/logger.py` | Splits live telemetry into sessions and laps, learns/matches tracks |
| `gt7crewchief/track.py` | Track paths, lap-distance projection, corner and sector detection |
| `gt7crewchief/analysis.py` | Traces, sectors, corners, coaching, handling balance, tuning advice |
| `gt7crewchief/setup.py` | GT7 tuning sheet fields and ranges |
| `gt7crewchief/portal/` | Web server (standard library only) and the single-page app |
| `gt7crewchief/panorama.py` | The approximate Mount Panorama test layout |
| `gt7crewchief/lapsim.py` | Vehicle + driver simulator that responds to setup changes |
| `gt7crewchief/demo.py` | Builds the demo database |

To add a new callout, add a check to `CrewChief.update()` in `engineer.py` and a test in
`tests/test_engineer.py`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

## Known limitations / ideas

- GT7 doesn't send your live race position or gaps to other cars, so the crew chief
  can't tell you about the cars around you.
- GT7 doesn't send car names, so cars are stored by GT7's internal car code; name the car with
  `--car "Porsche 911 GT3 R"` when you start `run`.
- The tuning advice uses rules of thumb (aero balance, anti-roll bars, LSD, brake balance,
  gearing, ride height). Make one change at a time and compare sessions on the Tracks page.
- Ideas for next steps: an AI race engineer you can ask questions about your laps, tyre wear
  estimates, and racing-line comparison.
