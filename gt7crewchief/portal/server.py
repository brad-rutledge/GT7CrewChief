"""The web portal: a small JSON API plus a single-page app, using only the standard library."""

from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .. import analysis
from .. import setup as setup_mod
from ..store import Store

STATIC = os.path.join(os.path.dirname(__file__), "static")


class Api:
    def __init__(self, store: Store, logger=None):
        self.store = store
        self.logger = logger  # LapLogger when running live
        self._cache: dict = {}
        self._lock = threading.Lock()

    def _memo(self, key, fn):
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        val = fn()
        with self._lock:
            if len(self._cache) > 200:
                self._cache.clear()
            self._cache[key] = val
        return val

    def _session_key(self, sid: int):
        sess = self.store.get_session(sid)
        laps = tuple(l["id"] for l in self.store.list_laps(sid))
        track = self.store.get_track(sess["track_id"]) if sess and sess["track_id"] else None
        return (sid, laps, sess["setup_id"] if sess else None, getattr(track, "version", 0))

    # ------------------------------------------------------------------ routes
    def route(self, method: str, path: str, query: dict, body):
        st = self.store
        m = lambda pattern: re.fullmatch(pattern, path)  # noqa: E731
        if method == "GET":
            if path == "/api/overview":
                return self.overview()
            if path == "/api/sessions":
                return st.list_sessions(int(query["track"][0]) if "track" in query else None)
            if r := m(r"/api/sessions/(\d+)"):
                sid = int(r[1])
                return self._memo(("ov",) + self._session_key(sid), lambda: analysis.session_overview(st, sid))
            if r := m(r"/api/sessions/(\d+)/coaching"):
                sid = int(r[1])
                return self._memo(("coach",) + self._session_key(sid), lambda: analysis.session_coaching(st, sid))
            if r := m(r"/api/sessions/(\d+)/car"):
                sid = int(r[1])
                return self._memo(("car",) + self._session_key(sid), lambda: analysis.car_analysis(st, sid))
            if r := m(r"/api/laps/(\d+)"):
                return self.lap(int(r[1]))
            if path == "/api/compare":
                return analysis.compare_laps(st, int(query["lap"][0]), int(query["ref"][0]))
            if path == "/api/tracks":
                return st.list_tracks()
            if r := m(r"/api/tracks/(\d+)"):
                return self.track(int(r[1]))
            if r := m(r"/api/tracks/(\d+)/setups"):
                tid = int(r[1])
                key = ("setups", tid, tuple(s["id"] for s in st.list_sessions(tid)),
                       tuple((s["id"], s["setup_id"]) for s in st.list_sessions(tid)))
                return self._memo(key, lambda: analysis.setup_comparison(st, tid))
            if r := m(r"/api/tracks/(\d+)/laps"):
                return self.track_laps(int(r[1]))
            if path == "/api/setups":
                return st.list_setups()
            if r := m(r"/api/setups/(\d+)"):
                return st.get_setup(int(r[1])) or _not_found()
            if path == "/api/setup-schema":
                return {"fields": setup_mod.schema(), "groups": setup_mod.GROUPS}
            if path == "/api/live":
                return self.live()
        if method == "POST" and path == "/api/setups":
            sid = st.add_setup(body.get("name") or "New setup", setup_mod.normalise(body.get("params")),
                               body.get("car_name", ""), body.get("notes", ""))
            return st.get_setup(sid)
        if method == "PUT" and (r := m(r"/api/setups/(\d+)")):
            st.update_setup(int(r[1]), body.get("name") or "Setup", setup_mod.normalise(body.get("params")),
                            body.get("car_name", ""), body.get("notes", ""))
            self._cache.clear()
            return st.get_setup(int(r[1]))
        if method == "DELETE" and (r := m(r"/api/setups/(\d+)")):
            st.delete_setup(int(r[1]))
            self._cache.clear()
            return {"ok": True}
        if method == "PATCH" and (r := m(r"/api/sessions/(\d+)")):
            fields = {k: body[k] for k in ("setup_id", "car_name", "kind", "notes") if k in body}
            st.update_session(int(r[1]), **fields)
            self._cache.clear()
            return st.get_session(int(r[1]))
        if method == "DELETE" and (r := m(r"/api/sessions/(\d+)")):
            st.delete_session(int(r[1]))
            self._cache.clear()
            return {"ok": True}
        if method == "PATCH" and (r := m(r"/api/tracks/(\d+)")):
            st.update_track(int(r[1]), name=body.get("name"), sectors=body.get("sectors"),
                            corners=body.get("corners"))
            self._cache.clear()
            return self.track(int(r[1]))
        return _not_found()

    # ------------------------------------------------------------------ views
    def overview(self) -> dict:
        sessions = self.store.list_sessions()
        tracks = self.store.list_tracks()
        best = []
        for t in tracks:
            laps = [l for l in self.store.laps_for_track(t["id"]) if not l["flags"] and l["lap_time_ms"]]
            if laps:
                b = min(laps, key=lambda l: l["lap_time_ms"])
                best.append({"track_id": t["id"], "track": t["name"], "lap_id": b["id"],
                             "lap_time_ms": b["lap_time_ms"], "session_id": b["session_id"],
                             "laps": len(laps)})
        total_laps = sum(t["laps"] for t in tracks)
        km = sum(t["laps"] * t["length_m"] for t in tracks) / 1000
        return {"sessions": sessions, "tracks": tracks, "best": best,
                "totals": {"sessions": len(sessions), "laps": total_laps, "km": round(km, 1),
                           "tracks": len(tracks)}}

    def lap(self, lap_id: int) -> dict:
        meta = self.store.get_lap_meta(lap_id)
        if not meta:
            return _not_found()
        a = analysis.lap_analysis(self.store, lap_id)
        sess = self.store.get_session(meta["session_id"])
        return {"lap": meta, "session": sess, "analysis": a}

    def track(self, track_id: int) -> dict:
        t = self.store.get_track(track_id)
        if not t:
            return _not_found()
        return {"track": analysis.track_summary(t), "sessions": self.store.list_sessions(track_id)}

    def track_laps(self, track_id: int) -> list[dict]:
        laps = self.store.laps_for_track(track_id)
        sessions = {s["id"]: s for s in self.store.list_sessions(track_id)}
        for l in laps:
            s = sessions.get(l["session_id"], {})
            l["setup_name"] = s.get("setup_name")
            l["session_started"] = s.get("started_at")
        return laps

    def live(self) -> dict:
        if self.logger is None:
            return {"available": False}
        live = dict(self.logger.live)
        live["available"] = True
        return live


def _not_found():
    raise LookupError("not found")


def make_handler(api: Api):
    class Handler(BaseHTTPRequestHandler):
        server_version = "GT7CrewChief"

        def log_message(self, fmt, *args):  # quiet
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj, separators=(",", ":")).encode(), "application/json")

        def _handle(self, method: str):
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                body = None
                if method in ("POST", "PUT", "PATCH"):
                    n = int(self.headers.get("Content-Length") or 0)
                    try:
                        body = json.loads(self.rfile.read(n) or b"{}")
                    except json.JSONDecodeError:
                        return self._json(400, {"error": "invalid JSON"})
                try:
                    return self._json(200, api.route(method, url.path, parse_qs(url.query), body))
                except LookupError:
                    return self._json(404, {"error": "not found"})
                except Exception as exc:  # pragma: no cover
                    traceback.print_exc()
                    return self._json(500, {"error": str(exc)})
            if method != "GET":
                return self._json(405, {"error": "method not allowed"})
            rel = url.path.lstrip("/") or "index.html"
            full = os.path.normpath(os.path.join(STATIC, rel))
            if not full.startswith(STATIC) or not os.path.isfile(full):
                full = os.path.join(STATIC, "index.html")
            with open(full, "rb") as f:
                data = f.read()
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype.endswith("javascript"):
                ctype += "; charset=utf-8"
            self._send(200, data, ctype)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")

        def do_PATCH(self):
            self._handle("PATCH")

        def do_DELETE(self):
            self._handle("DELETE")

    return Handler


def serve(store: Store, host: str = "127.0.0.1", port: int = 8077, logger=None, background=False):
    api = Api(store, logger)
    httpd = ThreadingHTTPServer((host, port), make_handler(api))
    if background:
        th = threading.Thread(target=httpd.serve_forever, name="portal", daemon=True)
        th.start()
        return httpd
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return httpd
