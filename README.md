# GT7 Crew Chief

A voice race engineer for **Gran Turismo 7**. It reads live telemetry from your PS5
over your home network and talks to you while you drive, like a real crew chief.

```
[radio !!] Radio check. I'm receiving telemetry.
[radio >>] We start P4 of 12. Let's have a clean start.
[radio >>] Lap 1, 1 32.4. Fuel for 2.6 laps. We're 0.4 laps short, we'll need to stop.
[radio !!] Fuel is getting low. Plan to box at the end of next lap.
[radio >>] New personal best! 1 31.9, 0.5 quicker. Fuel for 1.6 laps.
[radio >>] Both rears and the front right are overheating.
[radio >>] Fuel's in. 40 litres in the tank. That's good for about 4 laps.
[radio >>] Final lap. Bring it home.
[radio >>] Chequered flag! Great job out there.
```

## What it tells you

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
- Ideas for next steps: tyre wear estimate from wheel slip, sector times from track
  position, a web dashboard, and per-car fuel/lap-time history.
