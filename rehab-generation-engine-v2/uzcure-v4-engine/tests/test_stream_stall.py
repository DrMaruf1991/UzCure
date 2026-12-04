"""A8 (2026-11-24): with V4_STREAM_IDLE_S a stalled provider answer is abandoned after the idle limit and retried,
instead of waiting for the whole stage cap; with the flag off the plain request path is unchanged."""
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

FINAL = {"status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5},
         "output": [{"type": "message", "content": [{"type": "output_text", "text": "{\"ok\": true}"}]}]}


class Provider(BaseHTTPRequestHandler):
    mode = "stream"          # stream | stall_once | plain | failed_once
    calls = 0
    streamed = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        cls = type(self)
        cls.calls += 1
        n = cls.calls
        cls.streamed.append(bool(body.get("stream")))
        if cls.mode == "quota" and not body.get("stream"):
            raw = json.dumps({"error": {"code": "credit_balance_exhausted", "type": "insufficient_quota"}}).encode()
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if not body.get("stream"):
            raw = json.dumps(FINAL).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def ev(kind, obj):
            self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **obj})}\n\n".encode())
            self.wfile.flush()
        ev("response.created", {"response": {"status": "in_progress"}})
        if cls.mode == "stall_once" and n == 1:
            time.sleep(1.5)  # longer than the idle limit: the client abandons this call
            return
        if cls.mode == "quota":
            ev("response.failed", {"response": {"status": "failed", "error": {"code": "insufficient_quota"}}})
            return
        if cls.mode == "failed_once" and n == 1:
            ev("response.failed", {"response": {"status": "failed", "error": {"code": "server_error"}}})
            return
        ev("response.output_text.delta", {"delta": "{\"ok\""})
        ev("response.completed", {"response": FINAL})


class StreamStall(unittest.TestCase):
    def setUp(self):
        Provider.calls, Provider.streamed = 0, []
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.saved = core.BACKOFF_SCALE
        core.BACKOFF_SCALE = 0.01

    def tearDown(self):
        core.BACKOFF_SCALE = self.saved
        self.srv.shutdown()

    def configure(self, idle):
        core.configure(Settings(openai_api_key="sk-test-not-real", data_dir=tempfile.mkdtemp(),
                                openai_base_url=f"http://127.0.0.1:{self.srv.server_address[1]}",
                                stream_idle_s=idle, call_timeout_s=30))

    def call(self):
        return core.llm_json({}, "gpt-6-sol", "low", "sys", {"x": 1}, {"type": "object"}, "t",
                             deadline=time.monotonic() + 60)

    def test_streamed_answer_is_read_to_the_final_response(self):
        Provider.mode = "stream"
        self.configure(5)
        self.assertEqual(self.call(), {"ok": True})
        self.assertEqual(Provider.streamed, [True])

    def test_stalled_stream_is_abandoned_after_the_idle_limit_and_retried(self):
        Provider.mode = "stall_once"
        self.configure(0.5)
        t0 = time.monotonic()
        self.assertEqual(self.call(), {"ok": True})
        self.assertEqual(Provider.calls, 2)
        self.assertLess(time.monotonic() - t0, 8)  # idle 0.5 s + backoff, never the 30 s stage cap

    def test_failed_stream_event_is_retried_like_a_server_error(self):
        Provider.mode = "failed_once"
        self.configure(5)
        self.assertEqual(self.call(), {"ok": True})
        self.assertEqual(Provider.calls, 2)

    def test_no_credit_fails_at_once_without_retry(self):
        Provider.mode = "quota"
        for idle in (0, 5):  # plain and streamed
            with self.subTest(idle=idle):
                Provider.calls = 0
                self.configure(idle)
                t0 = time.monotonic()
                with self.assertRaises(core.ProviderError) as cm:
                    self.call()
                self.assertEqual(cm.exception.code, "PROVIDER_QUOTA")
                self.assertEqual(Provider.calls, 1)
                self.assertLess(time.monotonic() - t0, 3)

    def test_flag_off_keeps_the_plain_request(self):
        Provider.mode = "plain"
        self.configure(0)
        self.assertEqual(self.call(), {"ok": True})
        self.assertEqual(Provider.streamed, [False])


if __name__ == "__main__":
    unittest.main()
