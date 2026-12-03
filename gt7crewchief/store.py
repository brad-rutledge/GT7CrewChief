"""SQLite storage for tracks, sessions, laps (with full telemetry) and car setups."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import zlib

from . import setup as setup_mod
from .track import Corner, Track

DEFAULT_DB = os.path.join(os.path.expanduser("~"), ".gt7crewchief", "gt7crewchief.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tracks (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    length_m REAL NOT NULL,
    path BLOB NOT NULL,
    sectors TEXT NOT NULL,
    corners TEXT NOT NULL,
    version INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS setups (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    car_name TEXT,
    params TEXT NOT NULL,
    notes TEXT DEFAULT '',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY,
    started_at REAL NOT NULL,
    ended_at REAL,
    track_id INTEGER REFERENCES tracks(id),
    car_code INTEGER,
    car_name TEXT,
    setup_id INTEGER REFERENCES setups(id),
    kind TEXT DEFAULT 'Practice',
    source TEXT DEFAULT 'live',
    notes TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS laps (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    lap_number INTEGER NOT NULL,
    lap_time_ms INTEGER,
    fuel_used REAL,
    flags TEXT DEFAULT '',
    samples BLOB NOT NULL,
    analysis BLOB,
    analysis_key TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS laps_session ON laps(session_id);
"""


def pack(obj) -> bytes:
    return zlib.compress(json.dumps(obj, separators=(",", ":")).encode(), 6)


def unpack(blob: bytes):
    return json.loads(zlib.decompress(blob))


class Store:
    def __init__(self, path: str = DEFAULT_DB):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)

    def _q(self, sql: str, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    def _all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args=()) -> dict | None:
        rows = self._all(sql, args)
        return rows[0] if rows else None

    # ------------------------------------------------------------------ tracks
    def add_track(self, track: Track) -> int:
        cur = self._q(
            "INSERT INTO tracks (name, length_m, path, sectors, corners, created_at) VALUES (?,?,?,?,?,?)",
            (track.name, track.length, pack([[round(c, 2) for c in p] for p in track.path]),
             json.dumps(track.sectors), json.dumps([c.to_dict() for c in track.corners]), time.time()))
        track.id = cur.lastrowid
        return track.id

    def get_track(self, track_id: int) -> Track | None:
        row = self._one("SELECT * FROM tracks WHERE id=?", (track_id,))
        if not row:
            return None
        t = Track(row["name"], [tuple(p) for p in unpack(row["path"])], json.loads(row["sectors"]),
                  [Corner.from_dict(c) for c in json.loads(row["corners"])], id=row["id"])
        t.version = row["version"]
        return t

    def list_tracks(self) -> list[dict]:
        return self._all(
            "SELECT t.id, t.name, t.length_m, t.version, COUNT(DISTINCT s.id) AS sessions, COUNT(l.id) AS laps "
            "FROM tracks t LEFT JOIN sessions s ON s.track_id=t.id LEFT JOIN laps l ON l.session_id=s.id "
            "GROUP BY t.id ORDER BY t.name")

    def all_tracks(self) -> list[Track]:
        return [self.get_track(r["id"]) for r in self._all("SELECT id FROM tracks")]

    def update_track(self, track_id: int, name=None, sectors=None, corners=None) -> None:
        t = self.get_track(track_id)
        if t is None:
            raise KeyError(track_id)
        self._q("UPDATE tracks SET name=?, sectors=?, corners=?, version=version+1 WHERE id=?",
                (name or t.name,
                 json.dumps(sorted(float(x) for x in sectors) if sectors is not None else t.sectors),
                 json.dumps(corners if corners is not None else [c.to_dict() for c in t.corners]),
                 track_id))

    # ------------------------------------------------------------------ setups
    def add_setup(self, name: str, params: dict, car_name: str = "", notes: str = "") -> int:
        return self._q("INSERT INTO setups (name, car_name, params, notes, created_at) VALUES (?,?,?,?,?)",
                       (name, car_name, json.dumps(params), notes, time.time())).lastrowid

    def update_setup(self, setup_id: int, name: str, params: dict, car_name: str = "", notes: str = ""):
        self._q("UPDATE setups SET name=?, car_name=?, params=?, notes=? WHERE id=?",
                (name, car_name, json.dumps(params), notes, setup_id))

    def delete_setup(self, setup_id: int) -> None:
        self._q("UPDATE sessions SET setup_id=NULL WHERE setup_id=?", (setup_id,))
        self._q("DELETE FROM setups WHERE id=?", (setup_id,))

    def get_setup(self, setup_id: int | None) -> dict | None:
        if setup_id is None:
            return None
        row = self._one("SELECT * FROM setups WHERE id=?", (setup_id,))
        if row:
            row["params"] = setup_mod.normalise(json.loads(row["params"]))
        return row

    def list_setups(self) -> list[dict]:
        rows = self._all("SELECT s.*, (SELECT COUNT(*) FROM sessions x WHERE x.setup_id=s.id) AS sessions "
                         "FROM setups s ORDER BY created_at DESC")
        for r in rows:
            r["params"] = setup_mod.normalise(json.loads(r["params"]))
        return rows

    # ------------------------------------------------------------------ sessions
    def create_session(self, started_at: float | None = None, car_code=None, car_name=None,
                       track_id=None, setup_id=None, kind="Practice", source="live", notes="") -> int:
        return self._q(
            "INSERT INTO sessions (started_at, car_code, car_name, track_id, setup_id, kind, source, notes) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (started_at or time.time(), car_code, car_name, track_id, setup_id, kind, source, notes)).lastrowid

    def update_session(self, session_id: int, **fields) -> None:
        allowed = {"ended_at", "track_id", "car_code", "car_name", "setup_id", "kind", "notes"}
        sets = [(k, v) for k, v in fields.items() if k in allowed]
        if sets:
            self._q(f"UPDATE sessions SET {', '.join(k + '=?' for k, _ in sets)} WHERE id=?",
                    [v for _, v in sets] + [session_id])

    def delete_session(self, session_id: int) -> None:
        self._q("DELETE FROM laps WHERE session_id=?", (session_id,))
        self._q("DELETE FROM sessions WHERE id=?", (session_id,))

    def get_session(self, session_id: int) -> dict | None:
        return self._one(
            "SELECT s.*, t.name AS track_name, u.name AS setup_name FROM sessions s "
            "LEFT JOIN tracks t ON t.id=s.track_id LEFT JOIN setups u ON u.id=s.setup_id WHERE s.id=?",
            (session_id,))

    def list_sessions(self, track_id: int | None = None) -> list[dict]:
        where = "WHERE s.track_id=?" if track_id else ""
        return self._all(
            "SELECT s.*, t.name AS track_name, u.name AS setup_name, COUNT(l.id) AS lap_count, "
            "MIN(CASE WHEN l.flags='' THEN l.lap_time_ms END) AS best_lap_ms "
            "FROM sessions s LEFT JOIN tracks t ON t.id=s.track_id LEFT JOIN setups u ON u.id=s.setup_id "
            f"LEFT JOIN laps l ON l.session_id=s.id {where} GROUP BY s.id ORDER BY s.started_at DESC",
            (track_id,) if track_id else ())

    # ------------------------------------------------------------------ laps
    def add_lap(self, session_id: int, lap_number: int, lap_time_ms: int | None, samples: dict,
                fuel_used: float | None = None, flags: str = "") -> int:
        return self._q(
            "INSERT INTO laps (session_id, lap_number, lap_time_ms, fuel_used, flags, samples, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (session_id, lap_number, lap_time_ms, fuel_used, flags, pack(samples), time.time())).lastrowid

    def list_laps(self, session_id: int) -> list[dict]:
        return self._all("SELECT id, session_id, lap_number, lap_time_ms, fuel_used, flags FROM laps "
                         "WHERE session_id=? ORDER BY lap_number", (session_id,))

    def laps_for_track(self, track_id: int) -> list[dict]:
        return self._all(
            "SELECT l.id, l.session_id, l.lap_number, l.lap_time_ms, l.fuel_used, l.flags, s.setup_id "
            "FROM laps l JOIN sessions s ON s.id=l.session_id WHERE s.track_id=? ORDER BY l.id", (track_id,))

    def get_lap(self, lap_id: int) -> dict | None:
        row = self._one("SELECT l.*, s.track_id, s.setup_id FROM laps l JOIN sessions s ON s.id=l.session_id "
                        "WHERE l.id=?", (lap_id,))
        if row:
            row["samples"] = unpack(row["samples"])
        return row

    def get_lap_meta(self, lap_id: int) -> dict | None:
        return self._one("SELECT l.id, l.session_id, l.lap_number, l.lap_time_ms, l.fuel_used, l.flags, "
                         "s.track_id, s.setup_id FROM laps l JOIN sessions s ON s.id=l.session_id WHERE l.id=?",
                         (lap_id,))

    def get_analysis(self, lap_id: int, key: str):
        row = self._one("SELECT analysis, analysis_key FROM laps WHERE id=?", (lap_id,))
        if row and row["analysis"] and row["analysis_key"] == key:
            return unpack(row["analysis"])
        return None

    def set_analysis(self, lap_id: int, key: str, data) -> None:
        self._q("UPDATE laps SET analysis=?, analysis_key=? WHERE id=?", (pack(data), key, lap_id))
