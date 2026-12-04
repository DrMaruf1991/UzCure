"""compact_v4 over HTTP: a platform-contract job, its offer, and the platform's two requests answered (no model call)."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine as T  # noqa: E402
import test_platform_run as TP  # noqa: E402
from uzcure_v4 import core  # noqa: E402
from uzcure_v4 import engine as v4  # noqa: E402
from uzcure_v4.api import App, Server, make_handler  # noqa: E402
from uzcure_v4.config import Settings  # noqa: E402
from uzcure_v4.service import Service  # noqa: E402
from uzcure_v4.store import MemoryStore  # noqa: E402

TOKEN = "t-platform"
CONTRACTS_SEEN: list = []


def platform_runner(case, cfg, reg, steps, job, *, target_language=None, known_identifiers=None, deadline=None,
                    on_step=None, contract="v4"):
    """The real engine in platform mode on the scripted fakes (test_platform_run.PlatformFake)."""
    CONTRACTS_SEEN.append(contract)
    f = TP.PlatformFake("ok")
    saved = (core.llm_json, core.embed, core.openfda_warnings, v4.pubmed)
    core.llm_json, core.embed, v4.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
    core.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
    try:
        v4.run(T.CASE, cfg, T.REG, steps, job, contract=contract)
    finally:
        core.llm_json, core.embed, core.openfda_warnings, v4.pubmed = saved


class PlatformApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.mkdtemp()
        s = Settings(openai_api_key="sk-test-not-real", api_token=TOKEN, registry_source="file",
                     registry_file=str(Path(__file__).resolve().parent / "fixtures" / "registry_sample.jsonl"),
                     data_dir=tmp, workers=1, max_queue=2)
        core.configure(s)
        cls.app = App(s, Service(s, T.REG, MemoryStore(), runner=platform_runner))
        cls.srv = Server(("127.0.0.1", 0), make_handler(cls.app))
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def call(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {TOKEN}"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_platform_job_offer_and_answers(self):
        code, job = self.call("POST", "/v1/plans", {"case": T.CASE, "contract": "platform", "deadline_s": 300})
        self.assertEqual(code, 202)
        for _ in range(200):
            _, st = self.call("GET", f"/v1/plans/{job['id']}/status")
            if st["status"] in ("done", "error"):
                break
            threading.Event().wait(0.05)
        self.assertEqual(st["status"], "done", st)
        self.assertEqual(CONTRACTS_SEEN[-1], "platform")

        code, offer = self.call("GET", f"/v1/plans/{job['id']}/platform-offer")
        self.assertEqual(code, 200)
        self.assertTrue(offer["offered_by_need"])
        self.assertIn("interactions", offer["gap_presentations"]["pairs"])

        # VERIFY before the single request: refused, never answered from nothing
        code, err = self.call("POST", f"/v1/plans/{job['id']}/platform-answer",
                              {"stage": "verify_complete_artifact", "user_message": "{}", "policy_version": "p"})
        self.assertEqual(code, 400)

        sents = re.split(r"(?<=[.!?;])\s+", T.CASE)
        case = " ".join(f"[s{i + 1}] {x}" for i, x in enumerate(sents))
        msg = "Answer.\n" + json.dumps({"case": case, "source_ids": ["case_history"], "target_language": "en"})
        code, single = self.call("POST", f"/v1/plans/{job['id']}/platform-answer",
                                 {"stage": "author_complete_plan_single_request", "user_message": msg,
                                  "policy_version": "p"})
        self.assertEqual(code, 200, single)
        self.assertEqual(set(single["tool_input"]), {"assessment", "author", "review_presentations"})
        self.assertEqual(single["tool_input"]["author"]["policy_version"], "p")

        claims = [{"claim_path": "phases.0.exercises.0", "support": []}, {"claim_path": "unknown.path", "support": []}]
        code, ver = self.call("POST", f"/v1/plans/{job['id']}/platform-answer",
                              {"stage": "verify_complete_artifact", "policy_version": "p",
                               "user_message": json.dumps({"claims": claims, "shared_context": {}})})
        self.assertEqual(code, 200, ver)
        paths = {v["claim_path"] for v in ver["tool_input"]["verdicts"]}
        self.assertIn("phases.0.exercises.0", paths)
        self.assertNotIn("unknown.path", paths)  # nothing v4 judged: no verdict (the platform withholds it)

    def test_v4_job_has_no_platform_offer(self):
        code, job = self.call("POST", "/v1/plans", {"case": T.CASE + " v4 contract."})
        for _ in range(200):
            _, st = self.call("GET", f"/v1/plans/{job['id']}/status")
            if st["status"] in ("done", "error"):
                break
            threading.Event().wait(0.05)
        code, _ = self.call("GET", f"/v1/plans/{job['id']}/platform-offer")
        self.assertEqual(code, 400)

    def test_bad_deadline_refused(self):
        code, _ = self.call("POST", "/v1/plans", {"case": T.CASE, "contract": "platform", "deadline_s": 5})
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()
