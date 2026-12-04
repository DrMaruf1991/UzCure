"""Placeholder -> verified promotion (the missing pipeline step).

Registry videos seed as `video_status="placeholder"`; nothing ever promoted them
to `verified`, so — since every patient-facing read gates on `verified` — no
video could ever surface. `verify_exercise_videos` is that missing step. These
tests drive it against a REAL local HTTP server (no external egress) and pin:
  * a resolvable video body (200 + video content-type)      -> verified
  * a hard-missing asset (404/410)                           -> unavailable
  * a 200 that is NOT a video (HTML error page)              -> unavailable
  * a transient failure (5xx / network)                      -> stays placeholder (retry)
"""

from __future__ import annotations

import http.server
import socketserver
import threading

import pytest

from app.models.exercise_library import ExerciseLibrary
from app.services.video_verification import verify_exercise_videos


class _Handler(http.server.BaseHTTPRequestHandler):
    def _send(self, code, ctype=None):
        self.send_response(code)
        if ctype:
            self.send_header("Content-Type", ctype)
        self.end_headers()

    def do_HEAD(self):  # noqa: N802
        routes = {
            "/good.mp4": (200, "video/mp4"),
            "/octet.mp4": (200, "application/octet-stream"),
            "/missing.mp4": (404, None),
            "/gone.mp4": (410, None),
            "/html.mp4": (200, "text/html"),
            "/oops.mp4": (503, None),
        }
        code, ctype = routes.get(self.path, (404, None))
        self._send(code, ctype)

    do_GET = do_HEAD

    def log_message(self, *a):  # silence
        pass


class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def all(self):
        return self._rows


class _FakeDB:
    """Minimal Session stand-in — the service only uses query()/commit()."""

    def __init__(self, rows):
        self._rows = rows
        self.committed = False

    def query(self, _model):
        return _FakeQuery(list(self._rows))

    def commit(self):
        self.committed = True


@pytest.fixture
def server():
    srv = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def _row(path_base):
    return ExerciseLibrary(
        exercise_id=path_base,
        canonical_name=path_base,
        video_url=path_base,  # replaced with absolute url in the test
        video_status="placeholder",
    )


def test_promotes_and_demotes_correctly(server):
    cases = {
        "good.mp4": "pending_review",
        "octet.mp4": "pending_review",
        "missing.mp4": "unavailable",
        "gone.mp4": "unavailable",
        "html.mp4": "unavailable",
        "oops.mp4": "placeholder",  # transient -> retry
    }
    rows = []
    for name in cases:
        r = _row(name)
        r.video_url = f"{server}/{name}"
        rows.append(r)

    db = _FakeDB(rows)
    summary = verify_exercise_videos(db)

    got = {r.exercise_id: r.video_status for r in rows}
    assert got == cases, got
    assert db.committed is True
    assert summary == {
        "checked": 6,
        "verified": 0,
        "pending_review": 2,
        "unavailable": 3,
        "retry": 1,
        "remaining": 0,
        "stopped_early": False,
    }


def test_no_placeholders_is_a_noop(server):
    assert verify_exercise_videos(_FakeDB([])) == {
        "checked": 0,
        "verified": 0,
        "pending_review": 0,
        "unavailable": 0,
        "retry": 0,
        "remaining": 0,
        "stopped_early": False,
    }


def test_overall_time_budget_bounds_the_sweep(monkeypatch):
    """Class guard: the sweep issues one live HTTP HEAD per placeholder row. The
    registry has hundreds of rows, so an unbounded loop on a request thread runs
    for minutes and — when egress is slow/blocked — hangs the handler (this was
    the api_health `verify-videos` stall). `max_seconds` must stop the sweep
    regardless of row count; unreached rows stay `placeholder` for the next run.
    """
    import time as _time

    import app.services.video_verification as vv

    # 200 rows, each HEAD "takes" 0.2s (egress slow/blocked). Unbounded, this is 40s.
    rows = [_row(f"ex{i}.mp4") for i in range(200)]
    for r in rows:
        r.video_url = f"http://127.0.0.1:1/{r.exercise_id}"  # never actually hit

    def _slow_asset_exists(_client, _url):
        _time.sleep(0.2)
        return None  # transient -> stays placeholder

    monkeypatch.setattr(vv, "_asset_exists", _slow_asset_exists)

    db = _FakeDB(rows)
    t0 = _time.monotonic()
    summary = verify_exercise_videos(db, max_seconds=1.0)
    elapsed = _time.monotonic() - t0

    # Bounded: never the full 200*0.2=40s. Worst case is budget + one per-URL call.
    assert elapsed < 3.0, elapsed
    assert summary["stopped_early"] is True
    assert summary["checked"] < 200
    assert summary["remaining"] > 0
    # Accounting is exact: every row is either checked or left remaining.
    assert summary["checked"] + summary["remaining"] == 200
    # Rows we never reached are untouched (still placeholder, retried next run).
    assert rows[-1].video_status == "placeholder"
