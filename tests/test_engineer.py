import os

from gt7crewchief import packet
from gt7crewchief.engineer import (
    CrewChief, Priority, format_laptime, speak_laptime,
)
from gt7crewchief.recording import Recorder, replay
from gt7crewchief.simulator import simulate_race


def tel(**kw):
    return packet.parse(packet.build_plaintext(**kw))


def run(chief, frames):
    texts = []
    for f in frames:
        texts += [m for m in chief.update(f)]
    return texts


def test_formatting():
    assert format_laptime(92456) == "1:32.456"
    assert format_laptime(-1) == "--:--.---"
    assert speak_laptime(92456) == "1 32.5"
    assert speak_laptime(45000) == "45.0 seconds"


def test_full_simulated_race():
    chief = CrewChief()
    msgs = run(chief, (packet.parse(p) for p in simulate_race(total_laps=5, lap_time_s=20)))
    texts = [m.text for m in msgs]
    joined = "\n".join(texts)
    assert texts[0].startswith("Radio check")
    assert "We start P4 of 12" in joined
    assert "Lap 1," in joined
    assert "Fuel for" in joined
    assert "Fuel's in" in joined  # pit stop detected
    assert "overheating" in joined  # lap 3 heat burst
    assert "Two laps to go" in joined
    assert "Final lap" in joined
    assert "Chequered flag" in joined
    assert any(m.priority == Priority.URGENT for m in msgs)  # low fuel warning before the stop
    # fuel per lap should be close to the simulated 11 l/lap
    assert 10.0 < chief.avg_fuel_per_lap < 12.0


def test_lap_time_comparisons():
    chief = CrewChief()
    frames = [tel(current_lap=1, last_lap_ms=-1)]
    frames += [tel(current_lap=2, last_lap_ms=90000)]
    frames += [tel(current_lap=3, last_lap_ms=89500)]
    frames += [tel(current_lap=4, last_lap_ms=91000)]
    texts = [m.text for m in run(chief, frames)]
    assert "Lap 1, 1 30.0." in texts[1]
    assert any("New personal best" in t and "0.5 quicker" in t for t in texts)
    assert any("1.5 off your best" in t for t in texts)


def test_lap_time_arrives_late():
    chief = CrewChief()
    run(chief, [tel(current_lap=1, last_lap_ms=-1), tel(current_lap=2, last_lap_ms=-1)])
    msgs = run(chief, [tel(current_lap=2, last_lap_ms=88000)])
    assert any("1 28.0" in m.text for m in msgs)


def test_paused_is_silent():
    chief = CrewChief()
    run(chief, [tel(current_lap=1)])
    msgs = run(chief, [tel(current_lap=1, tyre_temps=(130,) * 4,
                           flags=packet.Flags.CAR_ON_TRACK | packet.Flags.PAUSED)])
    assert msgs == []


def test_fuel_critical_warning():
    chief = CrewChief()
    fuel = 30.0
    frames = []
    for lap in range(1, 5):
        frames.append(tel(current_lap=lap, fuel_level=fuel, last_lap_ms=60000 + lap if lap > 1 else -1))
        fuel -= 10
    frames.append(tel(current_lap=5, fuel_level=0.0, last_lap_ms=60100))
    texts = [m.text for m in run(chief, frames)]
    assert any("Box, box" in t for t in texts)


def test_record_and_replay(tmp_path):
    path = os.path.join(tmp_path, "session.gt7")
    rec = Recorder(path)
    frames = list(simulate_race(total_laps=2, lap_time_s=5))
    for i, p in enumerate(frames):
        rec.write(packet.encrypt(p, iv1=i))
    rec.close()
    replayed = list(replay(path, speed=0))
    assert len(replayed) == len(frames)
    assert replayed[-1].current_lap == 3


def test_describe_tyres():
    from gt7crewchief.engineer import describe_tyres
    assert describe_tyres(["rear left", "rear right"]) == "both rears"
    assert describe_tyres(["front right", "rear left", "rear right"]) == "both rears and the front right"
    assert describe_tyres(["front left", "rear left"]) == "the front left and the rear left"


def test_no_fuel_nag_after_finish_and_flag_after_last_lap():
    chief = CrewChief()
    frames = [tel(current_lap=0, total_laps=2, fuel_level=10)]
    frames += [tel(current_lap=1, total_laps=2, fuel_level=10)]
    frames += [tel(current_lap=2, total_laps=2, fuel_level=7, last_lap_ms=60000)]
    frames += [tel(current_lap=3, total_laps=2, fuel_level=0.5, last_lap_ms=60100)]
    texts = [m.text for m in run(chief, frames)]
    assert not any("Box" in t for t in texts)
    assert "Chequered" in texts[-1]
    assert "60.1" in texts[-2] or "1 00.1" in texts[-2]


def test_tyre_warnings_are_rate_limited():
    chief = CrewChief()
    frames = [tel(current_lap=1)]
    for i in range(600):  # 10 seconds of slowly spreading heat
        hot = min(4, 1 + i // 150)
        temps = tuple(105.0 if k < hot else 80.0 for k in range(4))
        frames.append(tel(current_lap=1, tyre_temps=temps))
    msgs = [m for m in run(chief, frames) if "overheating" in m.text]
    assert 1 <= len(msgs) <= 2
