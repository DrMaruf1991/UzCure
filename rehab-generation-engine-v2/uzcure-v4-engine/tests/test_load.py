"""Many doctors at once (no network, no cost): N plans submitted together to the real Service, each making a plan's
call pattern through the real provider path (core._openai) against a local fake provider that answers slowly and
returns 429 + Retry-After when too many calls are in flight. Proves: every plan finishes, the process never has more
than V4_MAX_PARALLEL_CALLS calls in flight, and rate limits are waited out rather than failing a plan.
Run alone with N=50:  LOAD_N=50 python3 -m unittest tests.test_load -v
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uzcure_v4 import core  # noqa: E402
from uzcure_v4.config import Settings  # noqa: E402
from uzcure_v4.registry import Registry, rows_from_file  # noqa: E402
from uzcure_v4.service import Service  # noqa: E402
from uzcure_v4.store import MemoryStore  # noqa: E402

N = int(os.environ.get("LOAD_N", "20"))
SLOTS = 8
PROVIDER_LIMIT = 6        # the fake provider refuses (429) beyond this many calls in flight
LATENCY = 0.05


class FakeProvider(BaseHTTPRequestHandler):
    lock = threading.Lock()
    inflight = 0
    peak = 0
    limited = 0
    served = 0

    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        cls = type(self)
        with cls.lock:
            cls.inflight += 1
            cls.peak = max(cls.peak, cls.inflight)
            over = cls.inflight > PROVIDER_LIMIT
            if over:
                cls.limited += 1
        try:
            if over:
                body = b'{"error":"rate limited"}'
                self.send_response(429)
                self.send_header("Retry-After", "0")
            else:
                time.sleep(LATENCY)
                body = b'{"ok": true}'
                self.send_response(200)
                with cls.lock:
                    cls.served += 1
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        finally:
            with cls.lock:
                cls.inflight -= 1


def plan_like_runner(case, cfg, reg, steps, job, *, target_language=None, known_identifiers=None, deadline=None,
                     on_step=None, **_):
    """A plan's provider pattern: 5 sequential generation calls, then 9 parallel translations, then 3 parallel checks."""
    for _ in range(5):
        core._openai("responses", {"x": 1}, deadline)
    with ThreadPoolExecutor(9) as pool:
        list(pool.map(lambda _: core._openai("responses", {"x": 1}, deadline), range(9)))
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: core._openai("responses", {"x": 1}, deadline), range(3)))
    job["physical_calls"] = 5


class ManyDoctorsAtOnce(unittest.TestCase):
    def test_n_plans_at_once_all_finish_within_the_call_limit(self):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        tmp = tempfile.mkdtemp()
        fix = Path(__file__).resolve().parent / "fixtures" / "registry_sample.jsonl"
        s = Settings(openai_api_key="sk-test-not-real", openai_base_url=f"http://127.0.0.1:{srv.server_address[1]}",
                     registry_source="file", registry_file=str(fix), data_dir=tmp, workers=N, max_queue=N,
                     max_parallel_calls=SLOTS, job_deadline_s=300)
        core.configure(s)
        saved = core.BACKOFF_SCALE
        core.BACKOFF_SCALE = 0.01
        svc = Service(s, Registry(rows_from_file(str(fix)), tmp), MemoryStore(), runner=plan_like_runner)
        t0 = time.monotonic()
        try:
            ids = [svc.submit({"case": f"Patient {i}: 60-year-old after knee replacement, walks 50 m."})[0]["id"]
                   for i in range(N)]
            for _ in range(3000):
                states = [svc.get(i)["status"] for i in ids]
                if all(st in ("done", "error") for st in states):
                    break
                time.sleep(0.02)
        finally:
            core.BACKOFF_SCALE = saved
            srv.shutdown()
        seconds = round(time.monotonic() - t0, 2)
        errors = [svc.get(i).get("error") for i in ids if svc.get(i)["status"] != "done"]
        print(json.dumps({"plans": N, "seconds": seconds, "peak_in_flight": FakeProvider.peak,
                          "rate_limited_then_retried": FakeProvider.limited, "calls_served": FakeProvider.served}))
        self.assertEqual(errors, [])                          # every plan finished
        self.assertLessEqual(FakeProvider.peak, SLOTS)         # never more calls in flight than the process limit
        self.assertEqual(FakeProvider.served, N * 17)          # every call of every plan answered


if __name__ == "__main__":
    unittest.main()
