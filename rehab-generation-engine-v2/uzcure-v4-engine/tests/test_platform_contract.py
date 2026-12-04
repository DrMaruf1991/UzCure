"""Contract tests: the platform answer for EDGE job shapes, validated against the platform's own stored tool schema.

Why (notes/failure-analysis.md C1): every integration crash of the last days happened on a job shape the tests had
never produced - an emergency case (v4 stopped with no plan; the adapter read plan["phases"] of None and the platform
showed the doctor a technical failure instead of the acute concern), a seconds bound as text, a 4-medicine
interaction, a partial hold_details. Each shape below is run through the WHOLE platform-mode engine on scripted fakes
(no network, no paid call) and the adapter's single-request answer is validated with jsonschema against
fixtures/platform_single_schema.json (read from a staging checkpoint 2026-11-21, platform image 7a2d925 + PR #72).
"""
from __future__ import annotations

import copy
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine as T  # noqa: E402
from test_platform_run import PlatformFake  # noqa: E402
from uzcure_v4 import core as P  # noqa: E402
from uzcure_v4 import engine as v4  # noqa: E402
from uzcure_v4 import platform as PL  # noqa: E402

try:
    from jsonschema import Draft202012Validator
except ImportError:  # the service image does not ship jsonschema; the contract tests run where it is installed
    Draft202012Validator = None

FIX = Path(__file__).resolve().parent / "fixtures"
SINGLE_SCHEMA = json.loads((FIX / "platform_single_schema.json").read_text())
RED_FLAG = {"text_en": "New right arm weakness and slurred speech for two hours", "source_quote": "avoid deep squats"}


class EdgeFake(PlatformFake):
    """PlatformFake with one edge shape switched on."""

    def __init__(self, scenario="ok", *, emergency=False, all_withheld=False, uncovered_only=False, many_meds=False):
        super().__init__(scenario)
        self.emergency, self.all_withheld, self.uncovered_only, self.many_meds = emergency, all_withheld, uncovered_only, many_meds

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
        if name == "assess" and self.emergency:
            out.update(acute_status="emergency", red_flags=[RED_FLAG["text_en"]], red_flag_details=[dict(RED_FLAG)])
        if name == "assess" and self.many_meds:
            base = out["medications"][0]
            out["medications"] += [{**base, "name_as_written": n, "name_generic_en": n, "source_quote": base["source_quote"]}
                                   for n in ("apixaban", "bisoprolol", "furosemide")]
        if name == "author" and self.uncovered_only:
            need_ids = [n for p in out["phases"] for n in {e["need_id"] for e in p["exercises"]}]
            for p in out["phases"]:
                p["exercises"] = []
                p["exercise_prescription"] = "none"
                p["goal"] = "Exercise is held until the surgeon confirms the weight-bearing limit."
            out["uncovered_needs"] = [{"need_id": n, "reason": "No offered exercise fits the documented limit yet."}
                                      for n in dict.fromkeys(need_ids)]
        if name == "author" and self.many_meds:
            out["statements"].append({"text": "Four medicines together raise bleeding and blood-pressure concerns.",
                                      "kind": "medication_consideration", "channel": "PATIENT_FACT",
                                      "source_ids": ["M1", "M2", "M3", "M4"], "title": "Combined medicine effects"})
        if name == "verify" and self.all_withheld:
            for it in out["items"]:
                if str(it["ref"]).startswith("ex"):
                    it.update(verdict="UNSAFE", code="RESTRICTION", reason="conflicts with the documented limit")
        return out


def run_platform(fake: EdgeFake) -> dict:
    saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
    P.llm_json, P.embed, v4.pubmed = fake.llm_json, T.fake_embed, T.fake_pubmed
    P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
    try:
        job: dict = {"id": "c" * 32}
        v4.run(T.CASE, v4.V4_CFG, T.REG, [], job, contract="platform")
    finally:
        P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved
    return job


def single_request(job: dict) -> dict:
    numbered = " ".join(f"[s{i + 1}] {x}" for i, x in enumerate(re.split(r"(?<=[.!?;])\s+", T.CASE)))
    payload = {"source_ids": ["case_history"], "case": numbered, "target_language": "en"}
    return PL.answer(job, T.REG, stage=PL.SINGLE_REQUEST_STAGE, user_message=payload, policy_version="p",
                     tool_schema=SINGLE_SCHEMA)["tool_input"]


def schema_errors(answer: dict) -> list[str]:
    return ["/".join(map(str, e.path)) + ": " + e.message[:160]
            for e in Draft202012Validator(SINGLE_SCHEMA).iter_errors(answer)][:10]


@unittest.skipIf(Draft202012Validator is None, "jsonschema not installed")
class EdgeShapes(unittest.TestCase):
    def assertValid(self, answer):
        self.assertEqual(schema_errors(answer), [])

    def test_ordinary_plan_matches_the_platform_schema(self):
        self.assertValid(single_request(run_platform(EdgeFake())))

    def test_emergency_reaches_the_platform_as_a_blocking_acute_finding_with_a_reviewable_plan(self):
        # owner rule (platform candidate_pipeline, 2026-09-29 "generate broadly, warn precisely"): a clinical BLOCK
        # is the plan's review state - the plan is authored and verified, and a CURRENT acute condition keeps it from
        # any patient until the doctor records that activation is permitted. v4 used to stop with plan=None, which the
        # adapter could not answer (staging 2026-11-21, 3/3 acute dev cases: GENERATION_DRAFT_SERVICE_FAULT).
        job = run_platform(EdgeFake(emergency=True))
        self.assertIsNotNone(job["plan"])
        self.assertEqual(job["assess"]["acute_status"], "emergency")
        self.assertIn("acute", {r["kind"] for r in job["review_items"]})
        ans = single_request(job)
        self.assertValid(ans)
        asm = ans["assessment"]
        self.assertEqual((asm["current_acute_status"], asm["proposed_disposition"]), ("CURRENT_UNRESOLVED", "BLOCK"))
        self.assertTrue(asm["acute_findings"])
        self.assertEqual(asm["acute_findings"][0]["state"], "PRESENT")

    def test_outside_the_platform_an_emergency_still_blocks_without_a_plan(self):
        job, _ = T.run("emergency")
        self.assertIsNone(job["plan"])
        self.assertEqual(job["release"]["state"], "BLOCKED")

    def test_a_job_without_a_plan_is_refused_by_name_not_by_a_type_error(self):
        job = run_platform(EdgeFake())
        job["plan"] = None
        with self.assertRaises(PL.PlatformRequestError):
            single_request(job)

    def test_every_exercise_withheld(self):
        job = run_platform(EdgeFake(all_withheld=True))
        self.assertTrue(job["withheld_items"])
        self.assertFalse([e for p in job["plan"]["phases"] for e in p["exercises"]])
        self.assertValid(single_request(job))

    def test_only_uncovered_needs_and_no_exercise_phase(self):
        job = run_platform(EdgeFake(uncovered_only=True))
        self.assertTrue(job["plan"]["uncovered_needs"])
        self.assertValid(single_request(job))

    def test_many_medicines_and_a_four_medicine_statement(self):
        job = run_platform(EdgeFake(many_meds=True))
        ans = single_request(job)
        self.assertValid(ans)
        for row in ans["author"]["plan"]["drug_interactions"]:
            self.assertLessEqual(len(row["medicine_ids"]), 2)

    def test_partial_plan_after_repair(self):
        job = run_platform(EdgeFake("repair"))
        self.assertValid(single_request(job))

    def test_an_uncited_current_problem_becomes_a_care_need_that_needs_a_disposition(self):
        class SymptomFake(EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    out["facts"].append({"id": "s", "text_en": "Eats little since spring", "kind": "symptom",
                                         "status": "present", "source_quote": "Eats little since spring",
                                         "category": "functional_status", "temporality": "current",
                                         "laterality": "unknown", "field": "symptom", "safety_risk": "none"})
                return out
        job = run_platform(SymptomFake())
        made = [n for n in job["assess"]["care_needs"] if n.get("server_made")]
        self.assertEqual([n["need_en"] for n in made], ["Eats little since spring"])
        fid = made[0]["fact_ids"][0]
        self.assertTrue(fid.startswith("F"))
        # the engine requires a disposition for it (fake author disposes every care need it is given)
        self.assertIn(made[0]["id"], {d["need_id"] for d in job["plan"]["needs_disposition"]})
        self.assertValid(single_request(job))

    def test_no_phase_at_all_becomes_one_exercise_free_phase(self):
        class NoPhaseFake(EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "author":
                    needs = sorted({e["need_id"] for p in out["phases"] for e in p["exercises"]})
                    out["phases"] = []
                    out["uncovered_needs"] = [{"need_id": n, "reason": "No offered exercise fits this condition."} for n in needs]
                return out
        job = run_platform(NoPhaseFake())
        (phase,) = job["plan"]["phases"]
        self.assertEqual((phase["exercise_prescription"], phase["exercises"]), ("none", []))
        self.assertIn("No offered exercise fits this condition.", phase["goal"])
        self.assertValid(single_request(job))

    def test_a_blocking_missing_disclosure_in_the_platforms_bare_words_gets_v4s_verdict(self):
        # dev 2026-11-21 (n26/n28/n29/n32/n33): the platform's disclosure text is the bare item, v4 keyed it as
        # "Not stated in the case: ..." -> no verdict -> assessment_source_unverified, approval blocked
        class BlockingFake(EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    out["blocking_missing"] = ["Surgeon-approved loading limit"]
                if name == "verify":
                    for it in out["items"]:
                        it.update(verdict="SUPPORTED", code="OK")
                return out
        job = run_platform(BlockingFake())
        single_request(job)
        request = {"shared_context": {"required_disclosures": [
                       {"disclosure_id": "absence_x_0", "source_text": "Surgeon-approved loading limit"}]},
                   "claims": [{"claim_path": "assessment_grounding.absence_x_0",
                               "disclosure_source": {"disclosure_id": "absence_x_0"}}]}
        session = job["platform_session"]
        ans, report = PL.verify_answer(job, request, refs=session["refs"], source_id=session["source_id"],
                                       policy_version="p", composites=session["composites"])
        self.assertNotIn("assessment_grounding.absence_x_0", report["no_verdict"])
        self.assertEqual([v["claim_path"] for v in ans["verdicts"]], ["assessment_grounding.absence_x_0"])

    def test_a_blocking_missing_review_row_is_translated_in_the_platforms_bare_words(self):
        class BlockingFake(EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    out["blocking_missing"] = ["Surgeon-approved loading limit"]
                return out
        job = run_platform(BlockingFake())
        self.assertEqual(job["platform_texts"]["en"]["bl0"], "Surgeon-approved loading limit")
        ans = single_request(job)
        self.assertEqual(ans["assessment"]["data_quality"]["blocking_missing_facts"], ["Surgeon-approved loading limit"])
        row = next(r for r in ans["review_presentations"] if r["source_path"] == "/data_quality/blocking_missing_facts/0")
        self.assertEqual(row["text"]["en"], "Surgeon-approved loading limit")  # the same English the platform shows
        self.assertValid(ans)

    def test_a_case_contradiction_is_bound_and_translated_in_the_platforms_full_sentence(self):
        class ConflictFake(EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    out["contradictions"] = [{"detail_en": "The weight-bearing orders disagree.",
                                              "first_quote": "avoid deep squats", "second_quote": "Knee flexion 95 degrees"}]
                if name == "verify":
                    for it in out["items"]:
                        it.update(verdict="SUPPORTED", code="OK")
                return out
        job = run_platform(ConflictFake())
        ans = single_request(job)
        sentence = ("The weight-bearing orders disagree. — the case history disagrees with itself; "
                    "disclosed for reconciliation, not held")
        row = next(r for r in ans["review_presentations"] if r["source_path"] == "/data_quality/contradictions/0")
        self.assertEqual((row["source_kind"], row["text"]["en"]), ("assessment_conflict", sentence))
        self.assertValid(ans)
        request = {"shared_context": {"required_disclosures": [{"disclosure_id": "absence_c_1", "source_text": sentence}]},
                   "claims": [{"claim_path": "assessment_grounding.absence_c_1",
                               "disclosure_source": {"disclosure_id": "absence_c_1"}}]}
        session = job["platform_session"]
        out, report = PL.verify_answer(job, request, refs=session["refs"], source_id=session["source_id"],
                                       policy_version="p", composites=session["composites"])
        self.assertEqual(report["no_verdict"], [])
        self.assertEqual([v["claim_path"] for v in out["verdicts"]], ["assessment_grounding.absence_c_1"])

    def test_registry_exercises_for_the_index_condition_become_a_server_made_need(self):
        job = run_platform(EdgeFake())
        made = [n for n in job["assess"]["retrieval_needs"] if n.get("server_made")]
        self.assertEqual(len(made), 1)
        nx = made[0]
        self.assertIs(job["assess"]["retrieval_needs"][-1], nx)        # last: no other need changes index
        offered = job["offered_by_need"][nx["id"]]
        self.assertTrue(offered)
        index = set(job["assess"]["condition_codes"])
        by_id = {r["exercise_id"]: r for r in T.REG.rows}
        self.assertTrue(all(index & set(by_id[x].get("_codes") or ()) for x in offered))   # registry data only
        # nothing a need offers for its ACTIVITY is offered again; a row another need lists only because it records the
        # index condition may also stand here, where it belongs
        for_activity = {x for t in job["retrieval_trace"].values() for x in t["offered_groups"]["activity"]}
        self.assertFalse(for_activity & set(offered))

    def test_without_a_registry_code_the_server_made_need_is_ranked_over_the_whole_registry(self):
        class NoCodeFake(EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    out["condition_codes"] = []
                return out
        job = run_platform(NoCodeFake())
        nx = [n for n in job["assess"]["retrieval_needs"] if n.get("server_made")]
        self.assertEqual(len(nx), 1)
        self.assertTrue(nx[0]["goal_en"].startswith("Registry exercises closest to"))
        self.assertTrue(job["offered_by_need"][nx[0]["id"]])
        self.assertValid(single_request(job))

    def test_the_server_made_need_offers_only_rows_with_a_reviewed_registry_dose(self):
        by_id = {r["exercise_id"]: r for r in T.REG.rows}
        job = run_platform(EdgeFake())
        nx = next(n for n in job["assess"]["retrieval_needs"] if n.get("server_made"))
        offered = job["offered_by_need"][nx["id"]]
        self.assertTrue(offered)
        self.assertTrue(all(v4.has_registry_dose(by_id[x]) for x in offered))
        saved = v4.PLACEHOLDER_DOSE
        v4.PLACEHOLDER_DOSE = frozenset(offered)          # the same rows marked as placeholder ranges
        try:
            job2 = run_platform(EdgeFake())
        finally:
            v4.PLACEHOLDER_DOSE = saved
        nx2 = [n for n in job2["assess"]["retrieval_needs"] if n.get("server_made")]
        self.assertFalse(set(offered) & set(job2["offered_by_need"].get(nx2[0]["id"], []) if nx2 else set()))

    def test_an_unused_server_made_need_never_reaches_the_platform(self):
        job = run_platform(EdgeFake())
        nx = next(n for n in job["assess"]["retrieval_needs"] if n.get("server_made"))
        for p in job["plan"]["phases"]:                                   # the author used none of its exercises
            p["exercises"] = [e for e in p["exercises"] if e["need_id"] != nx["id"]]
        ans = single_request(job)
        self.assertNotIn(nx["id"], {n["need_id"] for n in ans["assessment"]["retrieval_needs"]})
        self.assertValid(ans)
        # nor as a note in the doctor's uncertainty list (staging 2026-11-22: 'this server-made need' notes)
        note = "No additional registry exercise fits this extra need."
        job["plan"]["uncovered_needs"].append({"need_id": nx["id"], "reason": note})
        k = f"u{len(job['plan']['uncovered_needs']) - 1}"
        for lang in job["platform_texts"]:
            job["platform_texts"][lang][k] = note
        texts = json.dumps(single_request(job)["author"]["plan"]["uncertainty"], ensure_ascii=False)
        self.assertNotIn(note, texts)
        # nor through the offer (dev n12 2026-11-22: an untranslated evidence-gap row for the unused need)
        offered = PL.offer(job)
        self.assertNotIn(nx["id"], {n["need_id"] for n in offered["needs"]})
        self.assertNotIn(nx["id"], offered["offered_by_need"])

    def test_a_used_server_made_need_is_passed_on(self):
        job = run_platform(EdgeFake())
        nx = next(n for n in job["assess"]["retrieval_needs"] if n.get("server_made"))
        ex = dict(job["plan"]["phases"][0]["exercises"][0], need_id=nx["id"], exercise_id=job["offered_by_need"][nx["id"]][0])
        job["plan"]["phases"][0]["exercises"].append(ex)
        ans = single_request(job)
        self.assertIn(nx["id"], {n["need_id"] for n in ans["assessment"]["retrieval_needs"]})
        self.assertValid(ans)

    def test_seconds_are_exact_text(self):
        job = run_platform(EdgeFake())
        ex = job["plan"]["phases"][0]["exercises"][0]
        ex.update(sets=None, reps=None, duration_seconds="45")
        ans = single_request(copy.deepcopy(job))
        self.assertValid(ans)


if __name__ == "__main__":
    unittest.main(verbosity=1)
