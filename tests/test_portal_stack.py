"""Tests for the track model, lap simulator, logger, analysis and portal API."""

import json
import math
import threading
import urllib.request

import pytest

from gt7crewchief import analysis, packet, panorama
from gt7crewchief.lapsim import Car, Driver, LapSimulator
from gt7crewchief.logger import LapLogger
from gt7crewchief.store import Store
from gt7crewchief.track import Projector, match_score, unwrap_lap

BASELINE = {"ride_height_f": 68, "ride_height_r": 72, "downforce_f": 350, "downforce_r": 650,
            "arb_f": 7, "arb_r": 4, "top_speed": 285, "brake_balance": -2, "nat_freq_f": 3.1,
            "nat_freq_r": 3.2}


@pytest.fixture(scope="module")
def track():
    return panorama.build()


@pytest.fixture(scope="module")
def session_store(track):
    """An in-memory database with one 4-lap session at Mount Panorama."""
    store = Store(":memory:")
    store.add_track(track)
    setup_id = store.add_setup("Baseline", BASELINE)
    logger = LapLogger(store, source="test", setup_id=setup_id, clock=lambda: 1000.0)
    sim = LapSimulator(track, Car(), BASELINE, Driver(weak={"The Chase": (0.95, 0.8, 1.0)}), seed=3)
    for t in sim.telemetry(4):
        logger.feed(t, now=1000.0 + t.time_of_day_ms / 1000)
    logger.close()
    return store, logger.session_id


def test_panorama_layout(track):
    assert abs(track.length - 6213) < 50
    assert [c.name for c in track.corners] == panorama.CORNER_NAMES
    elev = [p[1] for p in track.path]
    assert 165 < max(elev) - min(elev) < 180  # ~174 m from Murray's to Skyline
    assert math.dist(track.path[0], track.path[-1]) < 5  # closed loop


def test_projection_and_matching(track):
    xs = [p[0] for p in track.path[::5]]
    zs = [p[2] for p in track.path[::5]]
    s, err = Projector(track).project(xs, zs)
    assert s[0] < 15 and s[-1] > track.length - 20
    assert max(err) < 1.0
    assert match_score(track, xs, zs) == 1.0
    assert match_score(track, [x + 500 for x in xs], zs) < 0.5
    assert unwrap_lap([6200, 5, 10, 6100, 3], 6213) == [-13, 5, 10, 6100, 6216]


def test_setup_changes_the_car(track):
    base = LapSimulator(track, Car(), BASELINE)
    longer = LapSimulator(track, Car(), {**BASELINE, "top_speed": 310})
    aero = LapSimulator(track, Car(), {**BASELINE, "downforce_f": 420})
    assert 120 < base.lap(0).lap_time < 140
    assert max(longer.lap(0).v) > max(base.lap(0).v)
    assert aero.h.k_us_high < base.h.k_us_high


def test_packet_b_roundtrip():
    plain = packet.build_plaintext(format=b"B", steering=0.5, current_lap=2, angular_velocity=(0, 0.3, 0))
    assert len(plain) == packet.PACKET_SIZE_B
    t = packet.decode(packet.encrypt(plain, iv1=99))
    assert t.steering == pytest.approx(0.5)
    assert t.angular_velocity[1] == pytest.approx(0.3)
    assert packet.decode(packet.encrypt(packet.build_plaintext(), iv1=1)).steering is None


def test_logger_saves_laps(session_store):
    store, sid = session_store
    laps = store.list_laps(sid)
    assert [l["lap_number"] for l in laps] == [1, 2, 3, 4]
    assert all(l["flags"] == "" for l in laps)
    assert store.get_session(sid)["track_id"] == 1
    assert all(2.5 < l["fuel_used"] < 4.5 for l in laps)


def test_logger_learns_unknown_track(track):
    store = Store(":memory:")
    logger = LapLogger(store, clock=lambda: 0.0)
    sim = LapSimulator(track, Car(), BASELINE, seed=5)
    for t in sim.telemetry(1):
        logger.feed(t, now=t.time_of_day_ms / 1000)
    logger.close()
    tracks = store.list_tracks()
    assert len(tracks) == 1 and tracks[0]["name"] == "New track 1"
    learned = store.get_track(tracks[0]["id"])
    assert abs(learned.length - track.length) < 30
    assert len(learned.corners) >= 8


def test_sectors_and_corners_add_up(session_store):
    store, sid = session_store
    ov = analysis.session_overview(store, sid)
    for lap in ov["laps"]:
        assert abs(sum(lap["sectors"]) - lap["lap_time_ms"]) < 20
        assert abs(sum(lap["corners"]) - lap["lap_time_ms"]) < 20
    assert ov["ideal_lap_ms"] <= ov["theoretical_best_ms"] <= ov["best_lap_ms"]


def test_car_analysis_finds_setup_problems(session_store):
    store, sid = session_store
    car = analysis.car_analysis(store, sid)
    assert car["balance"]["available"]
    assert car["balance"]["bands"]["high"] > car["balance"]["bands"]["low"]  # aero understeer
    titles = {r["title"] for r in car["recommendations"]}
    assert "Hitting the rev limiter" in titles
    assert "High-speed understeer" in titles
    limiter = next(r for r in car["recommendations"] if r["title"] == "Hitting the rev limiter")
    assert limiter["changes"][0]["from"] == 285 and limiter["changes"][0]["to"] > 285


def test_coaching(session_store):
    store, sid = session_store
    c = analysis.session_coaching(store, sid)
    assert c["available"] and c["potential"]
    laps = store.list_laps(sid)
    cmp = analysis.compare_laps(store, laps[0]["id"], laps[1]["id"])
    assert len(cmp["corners"]) == 12
    total = sum(r["delta_ms"] for r in cmp["corners"])
    assert abs(total - (cmp["lap_time_ms"] - cmp["ref_time_ms"])) < 30


def test_portal_api(session_store):
    from http.server import ThreadingHTTPServer

    from gt7crewchief.portal.server import Api, make_handler
    store, sid = session_store
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(Api(store)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def get(path):
        with urllib.request.urlopen(base + path) as r:
            return r.read()

    try:
        assert b"GT7 Crew Chief" in get("/")
        ov = json.loads(get("/api/overview"))
        assert ov["totals"]["laps"] == 4
        lap_id = store.list_laps(sid)[0]["id"]
        lap = json.loads(get(f"/api/laps/{lap_id}"))
        assert len(lap["analysis"]["trace"]["speed"]) > 1000
        assert json.loads(get(f"/api/sessions/{sid}/car"))["available"]
        req = urllib.request.Request(base + "/api/setups", method="POST",
                                     data=json.dumps({"name": "Test", "params": {"arb_f": 99}}).encode())
        with urllib.request.urlopen(req) as r:
            created = json.loads(r.read())
        assert created["params"]["arb_f"] == 10  # clamped to GT7's range
        with pytest.raises(urllib.error.HTTPError):
            get("/api/laps/99999")
    finally:
        httpd.shutdown()
