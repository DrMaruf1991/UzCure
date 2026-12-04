"""The platform-offer and /v1/meta state the job's own steps and the build that ran it (uzcure-v4-telemetry/1).

WHY: the platform's call ledger recorded every compact_v4 stage as model "uzcure-v4" with the ~47 ms of the answering
round trip (1,729 rows in seven days on staging), because the offer carried job totals only and the polling payload
trims each step to name/status/seconds. The job record always held the steps; these tests pin their projection."""
from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_api_platform as AP  # noqa: E402
import test_engine as T  # noqa: E402
from uzcure_v4 import telemetry as TM  # noqa: E402
from uzcure_v4.config import Settings  # noqa: E402
from uzcure_v4.service import accounting  # noqa: E402

IMAGE = "sha256:" + "c6" * 32
COMMIT = "6fa21585aa00bb11cc22dd33ee44ff5566778899"
# every display name engine.run gives a step (engine.py: step(...), and the three parallel localisation kinds)
NAMES = {
    "0. PREPARE (kod: maxfiylik)": "PREPARE",
    "1. ASSESS (LLM, mantiqiy 1/3, fizik 1)": "ASSESS",
    "2. RETRIEVE (kod: registr + PubMed/openFDA)": "RETRIEVE",
    "3. AUTHOR (LLM, mantiqiy 2/3, fizik 2, inglizcha master)": "AUTHOR",
    "4. CHECK (kod)": "CHECK",
    "5. VERIFY (LLM, mantiqiy 3/3, fizik 3)": "VERIFY",
    "5b. REPAIR (VERIFY ichida, fizik 4)": "REPAIR",
    "5c. RECHECK (VERIFY ichida, fizik 5)": "RECHECK",
    "6. LOCALIZE uz-Cyrl 1/6 (taqdimot, generatsiya emas)": "LOCALIZE",
    "6b. FIDELITY (tarjima tekshiruvi) 2/4": "FIDELITY",
    "6c. LOCALIZE-FIX uz-Cyrl (5)": "LOCALIZE-FIX",
    "7. RENDER (kod: registr matni 4 tilda + tekshirilgan tarjima)": "RENDER",
}


class StepKinds(unittest.TestCase):
    def test_every_step_name_the_engine_gives_has_its_kind(self):
        for name, kind in NAMES.items():
            self.assertEqual(TM.step_kind(name), kind, name)
        for unknown in (None, "", "no number", 7, "1. lower case"):
            self.assertIsNone(TM.step_kind(unknown))

    def test_every_step_name_in_the_engine_source_is_covered(self):
        """A step added to engine.run with a new kind must be named here (and mapped by the platform adapter)."""
        import re
        source = (Path(__file__).resolve().parents[1] / "uzcure_v4" / "engine.py").read_text(encoding="utf-8")
        # every string literal in engine.py that is shaped like a step's display name ("<n>[a-z]. <KIND> ...")
        named = set(re.findall(r'"(\d+[a-z]?\. [A-Z][A-Z-]+[^"]*)"', source))
        kinds = {TM.step_kind(n) for n in named}
        self.assertEqual(len(named), 12, sorted(named))
        self.assertNotIn(None, kinds)
        self.assertEqual(kinds, set(NAMES.values()))

    def test_a_step_row_is_numbers_and_names_only(self):
        job = {"engine_version": "v4.1.9", "instance": "i-1", "image_id": IMAGE, "commit": COMMIT,
               "queue_seconds": 0.2, "started_at": "2026-11-23T06:41:14Z", "finished_at": "2026-11-23T06:43:48Z",
               "case": "SECRET CASE TEXT", "plan": {"x": "SECRET PLAN TEXT"},
               "steps": [
                   {"name": "1. ASSESS (LLM, mantiqiy 1/3, fizik 1)", "status": "done", "model": "gpt-6-sol",
                    "effort": "low", "seconds": 60.3, "input_tokens": 9000, "cached_tokens": 1000,
                    "output_tokens": 5000, "reasoning_tokens": 900, "cost_usd": 0.14, "note": "SECRET NOTE",
                    "detail": {"x": "SECRET DETAIL"}},
                   {"name": "2. RETRIEVE (kod: registr + PubMed/openFDA)", "status": "done", "model": "-",
                    "effort": "-", "seconds": 12.62, "input_tokens": 0, "output_tokens": 0, "reasoning_tokens": 0,
                    "cached_tokens": 0, "cost_usd": 0, "note": "SECRET"},
                   {"name": "5. VERIFY (LLM, mantiqiy 3/3, fizik 3)", "status": "running"}]}
        out = TM.telemetry(job)
        self.assertEqual(out["contract"], "uzcure-v4-telemetry/1")
        self.assertEqual({k: out[k] for k in ("engine_version", "instance", "image_id", "commit")},
                         {"engine_version": "v4.1.9", "instance": "i-1", "image_id": IMAGE, "commit": COMMIT})
        self.assertEqual(out["steps"][0], {"kind": "ASSESS", "status": "done", "model": "gpt-6-sol", "effort": "low",
                                           "seconds": 60.3, "cost_usd": 0.14, "input_tokens": 9000,
                                           "cached_tokens": 1000, "output_tokens": 5000, "reasoning_tokens": 900})
        self.assertEqual(out["steps"][1]["model"], None)       # a code step ran no model
        self.assertEqual(out["steps"][2], {"kind": "VERIFY", "status": "running", "model": None, "effort": None,
                                           "seconds": None, "cost_usd": None, "input_tokens": None,
                                           "cached_tokens": None, "output_tokens": None, "reasoning_tokens": None})
        self.assertNotIn("SECRET", repr(out))

    def test_the_rows_add_up_to_the_jobs_accounting(self):
        steps = [{"name": "1. ASSESS (LLM)", "model": "m", "input_tokens": 10, "output_tokens": 4, "cost_usd": 0.5,
                  "cached_tokens": 1, "reasoning_tokens": 2},
                 {"name": "6. LOCALIZE ru 1/1", "model": "m", "input_tokens": 7, "output_tokens": 3, "cost_usd": 0.25,
                  "cached_tokens": 0, "reasoning_tokens": 0},
                 {"name": "4. CHECK (kod)", "model": "-", "input_tokens": 0, "output_tokens": 0, "cost_usd": 0}]
        a = accounting(steps, 9.0, {})
        rows = [r for r in TM.step_rows(steps) if r["model"]]
        for key in ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens"):
            self.assertEqual(sum(r[key] for r in rows), a[key])
        self.assertAlmostEqual(sum(r["cost_usd"] for r in rows), a["cost_usd"])


class BuildIdentity(unittest.TestCase):
    def _settings(self, **env):
        saved = {k: os.environ.get(k) for k in ("V4_IMAGE_ID", "V4_GIT_COMMIT")}
        try:
            for k in saved:
                os.environ.pop(k, None)
            os.environ.update(env)
            return Settings(openai_api_key="sk-test-not-real")
        finally:
            for k, v in saved.items():
                os.environ.pop(k, None)
                if v is not None:
                    os.environ[k] = v

    def test_a_well_formed_identity_is_read(self):
        s = self._settings(V4_IMAGE_ID=IMAGE.upper().replace("SHA256", "sha256"), V4_GIT_COMMIT=COMMIT)
        self.assertEqual((s.image_id, s.commit), (IMAGE, COMMIT))

    def test_anything_else_is_absent_never_invented(self):
        for env in ({}, {"V4_IMAGE_ID": "unknown", "V4_GIT_COMMIT": "unknown"},
                    {"V4_IMAGE_ID": "uzcure-v4:final", "V4_GIT_COMMIT": "main"}):
            s = self._settings(**env)
            self.assertEqual((s.image_id, s.commit), (None, None))


class OfferAndMeta(unittest.TestCase):
    """A platform job as test_api_platform runs it (same service, same scripted model), read for what it states
    about itself."""

    setUpClass = classmethod(AP.PlatformApi.setUpClass.__func__)
    tearDownClass = classmethod(AP.PlatformApi.tearDownClass.__func__)
    call = AP.PlatformApi.call

    def test_the_offer_carries_the_jobs_steps_and_build(self):
        self.app.s.image_id, self.app.s.commit = IMAGE, COMMIT
        code, job = self.call("POST", "/v1/plans", {"case": T.CASE + " telemetry.", "contract": "platform",
                                                    "deadline_s": 300})
        self.assertEqual(code, 202)
        for _ in range(200):
            _, st = self.call("GET", f"/v1/plans/{job['id']}/status")
            if st["status"] in ("done", "error"):
                break
            threading.Event().wait(0.05)
        self.assertEqual(st["status"], "done", st)
        code, offer = self.call("GET", f"/v1/plans/{job['id']}/platform-offer")
        self.assertEqual(code, 200)
        t = offer["telemetry"]
        self.assertEqual(t["contract"], "uzcure-v4-telemetry/1")
        self.assertEqual((t["engine_version"], t["image_id"], t["commit"]), (offer["engine_version"], IMAGE, COMMIT))
        self.assertEqual(t["instance"], self.app.s.instance_id)
        kinds = [s["kind"] for s in t["steps"]]
        for kind in ("ASSESS", "AUTHOR", "VERIFY", "RENDER"):
            self.assertIn(kind, kinds)
        self.assertNotIn(None, kinds)
        self.assertTrue(all(set(s) == {"kind", "status", "model", "effort", "seconds", "cost_usd", "input_tokens",
                                       "cached_tokens", "output_tokens", "reasoning_tokens"} for s in t["steps"]))
        # the steps ARE the accounting the offer already carried: the platform can split the job by stage exactly
        a = offer["accounting"]
        model_steps = [s for s in t["steps"] if s["model"]]
        self.assertEqual(sum(s["input_tokens"] for s in model_steps), a["input_tokens"])
        self.assertEqual(sum(s["output_tokens"] for s in model_steps), a["output_tokens"])
        self.assertAlmostEqual(sum(s["cost_usd"] for s in model_steps), a["cost_usd"], places=4)
        # the full job record (what an older platform adapter reads) names the same build
        _, full = self.call("GET", f"/v1/plans/{job['id']}")
        self.assertEqual((full["image_id"], full["commit"], full["instance"]), (IMAGE, COMMIT, self.app.s.instance_id))

    def test_meta_states_the_build_and_the_model_of_every_kind_of_model_step(self):
        self.app.s.image_id, self.app.s.commit = IMAGE, COMMIT
        code, m = self.call("GET", "/v1/meta")
        self.assertEqual(code, 200)
        self.assertEqual(m["identity"], {"engine_version": m["engine_version"], "instance": self.app.s.instance_id,
                                         "image_id": IMAGE, "commit": COMMIT})
        self.assertEqual(m["telemetry_contract"], "uzcure-v4-telemetry/1")
        self.assertEqual(set(m["stage_models"]), {"ASSESS", "AUTHOR", "VERIFY", "LOCALIZE", "FIDELITY"})
        self.assertEqual(m["stage_models"]["AUTHOR"], self.app.s.engine["author_model"])
        self.assertTrue(all(m["stage_models"].values()))


if __name__ == "__main__":
    unittest.main()
