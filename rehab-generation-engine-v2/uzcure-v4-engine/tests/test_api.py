"""HTTP API tests on a real local server: auth, validation, identical-request reuse, privacy, error path. No paid calls."""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uzcure_v4 import core  # noqa: E402
from uzcure_v4.api import App, Server, make_handler  # noqa: E402
from uzcure_v4.config import Settings  # noqa: E402
from uzcure_v4.registry import Registry, rows_from_file  # noqa: E402
from uzcure_v4.service import Service  # noqa: E402
from uzcure_v4.store import MemoryStore  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "registry_sample.jsonl"
TOKEN = "test-token-123"
CASE = "Patient: John Smith. 67-year-old with right knee osteoarthritis, walks 200 m. Goal: walk 1 km."
SEEN_BY_ENGINE: list[str] = []
GATE = threading.Event()   # cases containing "BLOCK" wait on it (back-pressure / in-flight tests)


LANGUAGES_SEEN: list = []


def fake_runner(case, cfg, reg, steps, job, *, target_language=None, known_identifiers=None, deadline=None, on_step=None,
                languages="absent"):
    LANGUAGES_SEEN.append(languages)
    scrubbed, removed = core.prepare(case, known_identifiers)
    SEEN_BY_ENGINE.append(scrubbed)  # what a provider would receive
    if on_step:
        on_step()
    if "BLOCK" in case:
        GATE.wait(10)
    if "FAIL" in case:
        raise RuntimeError("simulated engine bug")
    if "PROVIDER" in case:
        raise core.ProviderError("PROVIDER_UNAVAILABLE", "HTTP 503", True)
    steps.append({"name": "1. ASSESS", "status": "done", "model": "gpt-6-sol", "input_tokens": 100, "cached_tokens": 0,
                  "output_tokens": 50, "reasoning_tokens": 0, "cost_usd": 0.001, "seconds": 0.1})
    job.update({"target_language": target_language or "en", "physical_calls": 3,
                "release": {"state": "DOCTOR_REVIEW", "reasons": []}, "plan": None,
                "assess": {"red_flags": []}})


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        s = Settings(openai_api_key="sk-test-not-real", api_token=TOKEN, registry_source="file",
                     registry_file=str(FIX), data_dir=tmp, workers=2, max_queue=1)
        core.configure(s)
        reg = Registry(rows_from_file(str(FIX)), tmp)
        cls.app = App(s, Service(s, reg, MemoryStore(), runner=fake_runner))
        cls.srv = Server(("127.0.0.1", 0), make_handler(cls.app))
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, method, path, body=None, token=TOKEN):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json",
                                              **({"Authorization": f"Bearer {token}"} if token else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if r.headers.get_content_type() == "application/json" else raw.decode())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def wait(self, jid):
        for _ in range(100):
            code, job = self.call("GET", f"/v1/plans/{jid}")
            if job["status"] in ("done", "error"):
                return job
            time.sleep(0.05)
        self.fail("job did not finish")

    def test_health_is_minimal_and_has_no_secrets(self):
        code, h = self.call("GET", "/health", token=None)
        self.assertEqual(code, 200)
        self.assertEqual(set(h), {"ok", "ready", "engine_version"})
        self.assertNotIn("sk-test-not-real", json.dumps(h))
        code, m = self.call("GET", "/v1/meta")
        self.assertEqual(m["registry"]["rows"], sum(1 for _ in FIX.open()))
        self.assertNotIn("sk-test-not-real", json.dumps(m))
        self.assertNotIn(TOKEN, json.dumps(m))

    def test_auth_required(self):
        self.assertEqual(self.call("GET", "/v1/meta", token=None)[0], 401)
        self.assertEqual(self.call("POST", "/v1/plans", {"case": CASE}, token="wrong")[0], 401)

    def test_validation(self):
        self.assertEqual(self.call("POST", "/v1/plans", {"case": "short"})[0], 400)
        self.assertEqual(self.call("POST", "/v1/plans", {"case": CASE, "target_language": "de"})[0], 400)

    def test_plan_lifecycle_privacy_and_reuse(self):
        body = {"case": CASE + " run1", "target_language": "uz-Latn", "known_identifiers": ["Smith"], "patient_ref": "p-42"}
        code, r = self.call("POST", "/v1/plans", body)
        self.assertEqual(code, 202)
        job = self.wait(r["id"])
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["release"]["state"], "DOCTOR_REVIEW")
        self.assertEqual(job["accounting"]["physical_calls"], 3)
        self.assertNotIn("John", job["case"])  # raw identifiers never stored
        self.assertTrue(all("John" not in s and "Smith" not in s for s in SEEN_BY_ENGINE))
        code2, r2 = self.call("POST", "/v1/plans", body)  # identical request -> previous plan, no new run
        self.assertEqual((code2, r2["cached"], r2["id"]), (200, True, r["id"]))
        code3, r3 = self.call("POST", "/v1/plans", {**body, "force": True})
        self.assertEqual((code3, r3["cached"]), (202, False))
        self.assertNotEqual(r3["id"], r["id"])

    def test_errors_have_stable_codes(self):
        job = self.wait(self.call("POST", "/v1/plans", {"case": CASE + " FAIL"})[1]["id"])
        self.assertEqual((job["status"], job["error"]["code"], job["error"]["retryable"]), ("error", "ENGINE_ERROR", False))
        job = self.wait(self.call("POST", "/v1/plans", {"case": CASE + " PROVIDER"})[1]["id"])
        self.assertEqual((job["error"]["code"], job["error"]["retryable"]), ("PROVIDER_UNAVAILABLE", True))

    def test_status_endpoint_is_small(self):
        jid = self.call("POST", "/v1/plans", {"case": CASE + " status"})[1]["id"]
        self.wait(jid)
        code, st = self.call("GET", f"/v1/plans/{jid}/status")
        self.assertEqual((code, st["status"]), (200, "done"))
        self.assertLess(len(json.dumps(st)), 2000)
        self.assertNotIn("case", st)

    def test_bad_bodies_are_400_not_crash(self):
        for raw, ctype in ((b"[1,2]", "application/json"), (b"{not json", "application/json")):
            req = urllib.request.Request(self.base + "/v1/plans", method="POST", data=raw,
                                         headers={"Content-Type": ctype, "Authorization": f"Bearer {TOKEN}"})
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=10)
            self.assertEqual(cm.exception.code, 400)
        self.assertEqual(self.call("POST", "/v1/plans", {"case": CASE, "known_identifiers": "John"})[0], 400)

    def test_languages_are_validated_passed_and_keyed(self):
        for bad in ("ru", ["en"], ["de"], [1], ["ru", "ru", "ru", "ru"]):
            self.assertEqual(self.call("POST", "/v1/plans", {"case": CASE + " lang", "languages": bad})[0], 400, bad)
        LANGUAGES_SEEN.clear()
        one = self.call("POST", "/v1/plans", {"case": CASE + " lang", "languages": ["uz-Cyrl", "ru"]})[1]["id"]
        self.wait(one)
        self.assertEqual(LANGUAGES_SEEN, [["ru", "uz-Cyrl"]])  # plan order, passed to the engine
        other = self.call("POST", "/v1/plans", {"case": CASE + " lang", "languages": ["ru"]})
        self.assertNotEqual(other[1]["id"], one)  # another language set is another job, never the cached one
        self.wait(other[1]["id"])
        same = self.call("POST", "/v1/plans", {"case": CASE + " lang", "languages": ["ru", "uz-Cyrl"]})
        self.assertEqual((same[1]["id"], same[1].get("cached")), (one, True))
        LANGUAGES_SEEN.clear()
        plain = self.call("POST", "/v1/plans", {"case": CASE + " lang plain"})[1]["id"]
        self.wait(plain)
        self.assertEqual(LANGUAGES_SEEN, ["absent"])  # no `languages`: the engine's default (all), as before

    def test_backpressure_and_in_flight_reuse(self):
        GATE.clear()
        try:
            a = self.call("POST", "/v1/plans", {"case": CASE + " BLOCK a"})
            again = self.call("POST", "/v1/plans", {"case": CASE + " BLOCK a"})  # identical while running
            self.assertEqual((again[0], again[1]["id"]), (202, a[1]["id"]))  # same job, no second paid run
            self.call("POST", "/v1/plans", {"case": CASE + " BLOCK b"})
            self.call("POST", "/v1/plans", {"case": CASE + " BLOCK c"})  # workers 2 + queue 1 = 3 in flight
            code, body = self.call("POST", "/v1/plans", {"case": CASE + " BLOCK d"})
            self.assertEqual(code, 503)
            self.assertTrue(body["retryable"])
        finally:
            GATE.set()
        time.sleep(0.3)

    def test_unknown_job(self):
        self.assertEqual(self.call("GET", "/v1/plans/nope")[0], 404)


class StartWithoutProvider(unittest.TestCase):
    def test_provider_out_of_credit_at_start_serves_not_ready(self):
        """Measured on preview 2026-11-18: credit_balance_exhausted at boot crash-looped the container."""
        tmp = tempfile.mkdtemp()
        s = Settings(openai_api_key="sk-test-not-real", api_token=TOKEN, registry_source="file",
                     registry_file=str(FIX), data_dir=tmp, workers=1, max_queue=1)

        def no_credit(_texts, *a, **k):
            raise core.ProviderError("PROVIDER_UNAVAILABLE", "HTTP 429 credit_balance_exhausted", True)
        orig, core.embed = core.embed, no_credit
        try:
            app = App(s)  # must not raise
        finally:
            core.embed = orig
        self.assertFalse(app.health()["ready"])
        self.assertFalse(app.meta()["registry"]["vectors_ready"])


if __name__ == "__main__":
    unittest.main()
