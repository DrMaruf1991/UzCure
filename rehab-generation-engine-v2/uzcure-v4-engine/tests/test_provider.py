"""Provider layer against a local fake OpenAI HTTP server: retries, Retry-After, error codes, deadline. No cost."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uzcure_v4 import core  # noqa: E402
from uzcure_v4.config import Settings  # noqa: E402

SCRIPT: list = []   # queue of behaviours for successive requests
HITS: list = []

OK = {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5},
      "output": [{"type": "message", "content": [{"type": "output_text", "text": "{\"a\": 1}"}]}]}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        HITS.append(time.monotonic())
        kind = SCRIPT.pop(0) if SCRIPT else "ok"
        if kind == "hang":
            time.sleep(30)
            return
        code, body, headers = 200, OK, {}
        if kind == "500":
            code, body = 500, {"error": "boom"}
        elif kind == "429":
            code, body, headers = 429, {"error": "slow down"}, {"Retry-After": "1"}
        elif kind == "401":
            code, body = 401, {"error": "bad key"}
        elif kind == "400":
            code, body = 400, {"error": "bad schema"}
        elif kind == "refusal":
            body = {**OK, "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "no"}]}]}
        elif kind == "incomplete":
            body = {**OK, "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}}
        elif kind == "badjson":
            body = {**OK, "output": [{"type": "message", "content": [{"type": "output_text", "text": "{not json"}]}]}
        raw = json.dumps(body).encode()
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class Provider(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
        cls.srv.daemon_threads = True
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        core.configure(Settings(openai_api_key="sk-test", openai_base_url=f"http://127.0.0.1:{cls.srv.server_address[1]}",
                                data_dir=tempfile.mkdtemp(), call_timeout_s=3))

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        SCRIPT.clear()
        HITS.clear()

    def call(self, deadline=None):
        return core.llm_json({}, "gpt-6-sol", "low", "sys", {"x": 1}, {}, "t", deadline=deadline)

    def code(self, deadline=None):
        try:
            self.call(deadline)
        except (core.ProviderError, core.DeadlineExceeded) as e:
            return e.code, e.retryable
        return "ok", None

    def test_ok(self):
        self.assertEqual(self.call(), {"a": 1})

    def test_transient_500_is_retried(self):
        SCRIPT.extend(["500"])
        self.assertEqual(self.call(), {"a": 1})
        self.assertEqual(len(HITS), 2)

    def test_429_respects_retry_after(self):
        SCRIPT.extend(["429"])
        t0 = time.monotonic()
        self.assertEqual(self.call(), {"a": 1})
        self.assertGreaterEqual(time.monotonic() - t0, 2.9)  # max(backoff 3 s, Retry-After 1 s)

    def test_codes(self):
        for kind, want in (("401", ("PROVIDER_AUTH", False)), ("400", ("PROVIDER_REJECTED", False)),
                           ("refusal", ("PROVIDER_REFUSED", False)), ("incomplete", ("OUTPUT_LIMIT", False)),
                           ("badjson", ("PROVIDER_BAD_OUTPUT", True))):
            SCRIPT[:] = [kind]
            self.assertEqual(self.code(), want, kind)

    def test_retries_stop_at_the_deadline(self):
        SCRIPT.extend(["500"] * 10)
        t0 = time.monotonic()
        got = self.code(deadline=time.monotonic() + 12)  # one retry fits (3 s + margin), the next does not
        self.assertEqual(got, ("PROVIDER_UNAVAILABLE", True))
        self.assertLess(time.monotonic() - t0, 12)

    def test_hanging_provider_is_bounded(self):
        SCRIPT.extend(["hang"] * 5)
        t0 = time.monotonic()
        got = self.code(deadline=time.monotonic() + 8)
        self.assertIn(got[0], ("PROVIDER_UNAVAILABLE", "DEADLINE"))
        self.assertTrue(got[1])
        self.assertLess(time.monotonic() - t0, 9)


if __name__ == "__main__":
    unittest.main()
