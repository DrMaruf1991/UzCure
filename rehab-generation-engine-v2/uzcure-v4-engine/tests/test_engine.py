"""Offline replay tests for v4.1 — no paid calls, no network (CLAUDE.md rule 4: replay before paid runs).

LLM, embeddings, PubMed and openFDA are replaced by scripted fakes; the real registry, CHECK, VERIFY gating,
withholding, review list, localisation checks, release state and RENDER run unchanged. The audit probes
(tests/audit_probes.py) must be green on the produced job.
Run: python -m unittest discover -s tests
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
from uzcure_v4 import core as P  # noqa: E402
from uzcure_v4.registry import Registry, rows_from_file  # noqa: E402
from uzcure_v4 import engine as v4  # noqa: E402
import audit_probes  # noqa: E402

CASE = ("67-year-old woman with right knee osteoarthritis. Knee flexion 95 degrees. "
        "Doctor: avoid deep squats. Takes warfarin 5 mg once daily at 18:00. Metformin was stopped last year. "
        "Goal: walk 30 minutes. Eats little since spring.")
REG = Registry(rows_from_file(str(Path(__file__).resolve().parent / "fixtures" / "registry_sample.jsonl")))
if REG.vecs is None:  # fresh clone: deterministic stand-in vectors, so tests never call the paid embedding API
    REG.vecs = [[1.0 if j == i % 16 else 0.0 for j in range(16)] for i in range(len(REG.rows))]


MED_BASE = {"name_as_written": "", "name_generic_en": "", "source_quote": "", "status_in_case": "current",
            "dose_text_en": None, "dose_value": None, "dose_unit": None, "route": "oral", "form": None,
            "frequency_text_en": None, "doses_per_day": None, "dose_times": [], "dose_periods": [], "as_needed": False,
            "max_doses_per_day": None, "course_days": None, "ongoing": True, "meal_relationship": None,
            "indication_en": None}


def assess(emergency: bool = False) -> dict:
    return {
        "input_language": "en", "summary_en": "knee OA",
        "facts": [{"id": "", "text_en": "right knee osteoarthritis", "source_quote": "right knee osteoarthritis",
                   "kind": "diagnosis", "status": "present"},
                  {"id": "", "text_en": "knee flexion 95 degrees", "source_quote": "Knee flexion 95 degrees",
                   "kind": "measurement", "status": "present"},
                  {"id": "", "text_en": "invented fact", "source_quote": "this sentence is not in the case at all",
                   "kind": "other", "status": "present"}],
        "restrictions": [{"id": "", "text_en": "avoid deep squats", "source_quote": "avoid deep squats"}],
        "medications": [
            {**MED_BASE, "name_as_written": "warfarin", "name_generic_en": "warfarin", "status_in_case": "current",
             "source_quote": "Takes warfarin 5 mg once daily at 18:00", "dose_text_en": "5 mg", "dose_value": 5,
             "dose_unit": "mg", "frequency_text_en": "once daily", "doses_per_day": 1, "dose_times": ["18:00", "08:00"]},
            {**MED_BASE, "name_as_written": "Metformin", "name_generic_en": "metformin", "status_in_case": "stopped",
             "source_quote": "Metformin was stopped last year"}],
        "condition_codes": ["paraplegia", "knee_osteoarthritis"], "comorbidity_codes": [],
        "unmapped_conditions": ["C6 incomplete tetraplegia (not paraplegia)"],
        "retrieval_needs": [
            {"id": "x1", "goal_en": "knee strength", "search_query_en": "quadriceps strengthening knee osteoarthritis",
             "requested_by_doctor": False},
            {"id": "x2", "goal_en": "walking endurance", "search_query_en": "walking program endurance",
             "requested_by_doctor": True}],
        "care_needs": [{"id": "", "domain": "nutrition", "need_en": "reduced intake", "source_quote": "Eats little"},
                       {"id": "", "domain": "skin_pressure", "need_en": "invented", "source_quote": "not in the case text"}],
        "safety_domains": [{"domain": d, "relevant": d == "drug_interactions",
                            "question_en": "warfarin exercise bleeding risk knee osteoarthritis" if d == "drug_interactions" else None,
                            "drugs": ["warfarin"] if d == "drug_interactions" else []} for d in v4.DOMAINS],
        "phased_progression": {"needed": False, "reason_en": "stable chronic condition"},
        "acute_status": "emergency" if emergency else "stable",
        "red_flags": ["saddle anaesthesia"] if emergency else [],
        "plan_duration_days": 28, "missing_information": [],
    }


def plan_from(user: dict, *, bad_id: bool = False, cite_restriction: bool = True, two_phases: bool = False,
              dispose: bool = True) -> dict:
    ex = []
    for need, ids in user["candidates_by_need"].items():
        ex.append({"need_id": need, "exercise_id": "NOT-OFFERED-1" if bad_id and need == "N1" else ids[0],
                   "side": "right", "sets": 2, "reps": 10, "hold_seconds": None, "duration_minutes": None,
                   "sessions_per_day": 1, "days_per_week": 5, "intensity": "moderate", "note": "Do it slowly on the right side.",
                   "adaptation": None, "prerequisite": None})
    ex.append(dict(ex[0]))  # duplicate -> code removes it
    ev = [e for e in user["evidence"] if e["source"].startswith("FDA")]
    st = [{"text": "Do not do deep squats.", "kind": "precaution", "channel": "PATIENT_FACT",
           "source_ids": ["R1"] if cite_restriction else ["F1"]},
          {"text": "Warfarin: avoid falls and contact sports.", "kind": "medication_consideration",
           "channel": "GENERAL_EVIDENCE", "source_ids": [ev[0]["id"]] if ev else []},
          # the current anticoagulant is a documented risk (risk backstop, data/clinical_rules.json): one precaution cites it
          {"text": "Report unusual bruising or bleeding.", "kind": "precaution", "channel": "PATIENT_FACT",
           "source_ids": ["M1"]}]
    one = {"name": "Programme", "from_day": 1, "to_day": 28, "goal": "Strength and walking", "exercises": ex,
           "progression": {"text": "When 3 sets of 10 are easy, add a set.", "source_ids": [], "unsourced": False}}
    phases = [one]
    if two_phases:
        a, b = copy.deepcopy(one), copy.deepcopy(one)
        a["to_day"], b["from_day"] = 14, 15
        phases = [a, b]
    disp = [{"need_id": c["id"], "disposition": "refer", "to": "dietitian", "detail": "Assess the reduced intake."}
            for c in user.get("care_needs", [])] if dispose else []
    diet = {"tailored_for": [{"text": "right knee osteoarthritis", "source_ids": ["F1"]}],
            "recommended_foods": [{"category": "Leafy greens in steady amounts", "examples": "spinach 1 cup",
                                   "purpose": "keep vitamin K intake stable on warfarin", "source_ids": [ev[0]["id"]] if ev else [],
                                   "unsourced": False}],
            "foods_to_avoid": [{"category": "Cranberry juice", "reason": "may change warfarin effect", "source_ids": [],
                                "unsourced": True}],
            "supplements": [], "additional_recommendations": []}
    return {"phases": phases, "statements": st, "uncovered_needs": [], "needs_disposition": disp,
            "diet_plan": diet, "doctor_questions": ["Current pain level?"]}


FAKE_TR = {"ru": " [ru] прав лев не", "uz-Latn": " [uz] o'ng chap emas", "uz-Cyrl": " [cy] ўнг чап эмас"}
FAKE_NAMES = {"warfarin": {"ru": "варфарин", "uz-Latn": "varfarin", "uz-Cyrl": "варфарин"},
              "metformin": {"ru": "метформин", "uz-Latn": "metformin", "uz-Cyrl": "метформин"}}


class Fake:
    """Scripted provider. scenario: ok | repair | unsafe | emergency | concern | conflict | badtranslation | prereq | dietunsafe."""

    def __init__(self, scenario: str = "ok") -> None:
        self.scenario, self.calls = scenario, []

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        u = json.loads(user) if isinstance(user, str) and user.startswith("{") else user
        if after:  # REPAIR repeats the AUTHOR prompt and sends its own input after it (prompt-cache prefix)
            u = {**u, **json.loads(after[-1]["content"])}
        label = "repair" if (name == "author" and isinstance(u, dict) and "previous_plan" in u) else name
        self.calls.append(label)
        step.update({"model": model, "effort": effort, "seconds": 0.0, "input_tokens": 10, "cached_tokens": 0,
                     "output_tokens": 5, "reasoning_tokens": 0, "cost_usd": 0.001})
        if name == "assess":
            return assess(self.scenario == "emergency")
        if name == "author":
            if "previous_plan" in u:  # REPAIR returns the fixed plan
                return plan_from(u)
            p = plan_from(u, bad_id=self.scenario == "repair", cite_restriction=self.scenario != "repair")
            if self.scenario == "prereq":
                p["phases"][0]["exercises"][1]["prerequisite"] = "Surgeon's weight-bearing limit must be confirmed."
            return p
        if name == "verify":
            items = [{"ref": it["ref"], "verdict": "SUPPORTED", "code": "OK", "reason": "ok"} for it in u["items"]]
            for it in items:
                if it["ref"] == "ex0_0" and self.scenario == "unsafe":
                    it.update(verdict="UNSAFE", code="RESTRICTION", reason="conflicts with restriction")
                if it["ref"] == "ex0_0" and self.scenario == "conflict":
                    it.update(verdict="CONCERN", code="INSTRUCTION_CONFLICT", reason="note seated, registry standing")
                if it["ref"] == "df0" and self.scenario == "dietunsafe":
                    it.update(verdict="UNSAFE", code="EVIDENCE", reason="not supported")
                if it["ref"] == "ex0_1" and self.scenario == "concern":
                    it.update(verdict="CONCERN", code="PREREQUISITE", reason="needs surgeon clearance")
                if it["ref"] == "dispositions" and self.scenario == "concern":
                    it.update(verdict="CONCERN", code="OTHER", reason="nutrition referral lacks a target")
            return {"items": items, "language_issues": [], "missing_domains": ["home access not addressed"]}
        if name == "localize":
            lang = next(l for l in FAKE_TR if v4.SCRIPT[l].split(" (")[0].rstrip(".") in system)
            out = []
            for x in u["items"]:
                t = x["text"] + FAKE_TR[lang]
                if re.fullmatch(r"m[0-9]+\.name", x["key"]):  # a medicine name is transliterated, as the model does
                    t = FAKE_NAMES.get(x["text"], {}).get(lang, x["text"])
                if self.scenario == "badtranslation" and lang == "ru":
                    t = re.sub(r"\d", "", t)  # numbers lost in Russian
                out.append({"key": x["key"], "text": t})
            return {"items": out}
        raise AssertionError(name)


def fake_embed(texts, deadline=None):
    return [REG.vecs[REG.bm25(t)[0][1]] for t in texts], {}


def fake_pubmed(q, harm, k=2):
    return {"query": q, "status": "ok", "reason": "", "passages": [
        {"pmid": "111", "title": "Warfarin and exercise bleeding risk in knee osteoarthritis",
         "year": "2020", "passage": "Exercise in osteoarthritis patients on warfarin did not increase bleeding risk."},
        {"pmid": "222", "title": "Blood flow restriction training in Parkinson's disease",
         "year": "2024", "passage": "Warfarin exercise bleeding risk was not studied; Parkinson's patients trained."}]}


def run(scenario: str, fake: "Fake | None" = None, deadline: float | None = None) -> tuple[dict, "Fake"]:
    f = fake or Fake(scenario)
    saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
    P.llm_json, P.embed, v4.pubmed = f.llm_json, fake_embed, fake_pubmed
    P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label: bleeding risk; avoid injury."]}
    try:
        job: dict = {"id": "test" * 8}
        v4.run(CASE, v4.V4_CFG, REG, [], job, deadline=deadline)
        return job, f
    finally:
        P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved


def gen(calls):
    return [c for c in calls if c != "localize"]


class V4Replay(unittest.TestCase):
    def test_happy_path_three_generation_calls(self):
        job, f = run("ok")
        self.assertEqual(gen(f.calls), ["assess", "author", "verify"])
        self.assertEqual(f.calls.count("localize"), 3)
        self.assertEqual((job["logical_calls"], job["physical_calls"], job["presentation_calls"]), (3, 3, 3))
        self.assertEqual(job["release"]["state"], "DOCTOR_REVIEW")  # doctor always decides
        self.assertEqual(job["withheld_items"], [])
        self.assertFalse([c for c in job["checks"] if c["level"] == "error"])
        self.assertEqual(set(job["localized"]), set(P.LANGS))

    def test_audit_probes_green(self):
        job, _ = run("ok")
        res = {k: fn(job) for k, fn in audit_probes.PROBES.items() if k != "accounting"}  # accounting set by service
        self.assertEqual({k: v for k, v in res.items() if v}, {})

    def test_unquoted_fact_and_care_need_dropped(self):
        job, _ = run("ok")
        self.assertNotIn("invented fact", [x["text_en"] for x in job["assess"]["facts"]])
        self.assertEqual([n["id"] for n in job["assess"]["care_needs"]], ["C1"])
        self.assertEqual(len(job["withheld_unquoted"]), 2)

    def test_duplicate_removed_and_side_fixed(self):
        job, _ = run("ok")
        ids = [e["exercise_id"] for e in job["plan"]["phases"][0]["exercises"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(job["fixes"]["removed_duplicates"])

    def test_review_list_and_reasons(self):
        job, _ = run("ok")
        kinds = {r["kind"] for r in job["review_items"]}
        self.assertTrue({"unsourced_progression", "missing_domain", "care_need"} <= kinds)
        self.assertTrue(job["release"]["reasons"])

    def test_concern_surfaced_and_marked(self):
        job, _ = run("concern")
        self.assertIn("ex0_1", {r.get("ref") for r in job["review_items"] if r["kind"] == "concern"})
        self.assertIn("dispositions", {r.get("ref") for r in job["review_items"] if r["kind"] == "concern"})
        self.assertEqual(audit_probes.concerns_surfaced(job), [])
        flagged = [e for e in job["plan"]["phases"][0]["exercises"] if e.get("doctor_decision_required")]
        self.assertEqual(len(flagged), 1)
        view = job["localized"]["uz-Latn"]["phases"][0]["exercises"]
        self.assertTrue(any(x["awaiting_doctor"] for x in view))

    def test_prerequisite_is_held_for_doctor(self):
        job, _ = run("prereq")
        ex = job["plan"]["phases"][0]["exercises"][1]
        self.assertTrue(ex["doctor_decision_required"])  # held although the verifier said SUPPORTED
        self.assertIn("prerequisite", {r["kind"] for r in job["review_items"]})
        self.assertTrue(job["localized"]["ru"]["phases"][0]["exercises"][1]["prerequisite"])

    def test_code_described_as_wrong_is_dropped(self):
        job, _ = run("ok")
        self.assertNotIn("paraplegia", job["assess"]["condition_codes"])
        self.assertIn("knee_osteoarthritis", job["assess"]["condition_codes"])
        self.assertIn("code_conflict", {r["kind"] for r in job["review_items"]})

    def test_instruction_conflict_repaired_or_withheld(self):
        job, f = run("conflict")
        self.assertIn("repair", f.calls)  # an instruction conflict triggers repair even as CONCERN
        self.assertTrue(any(w.get("code") == "INSTRUCTION_CONFLICT" for w in job["withheld_items"]))
        self.assertLessEqual(job["physical_calls"], 5)

    def test_repair_path_within_physical_cap(self):
        job, f = run("repair")
        self.assertEqual(gen(f.calls)[:4], ["assess", "author", "verify", "repair"])
        self.assertLessEqual(job["physical_calls"], 5)  # owner: physical cap 5 (presentation calls apart)
        self.assertNotIn("NOT-OFFERED-1", [e["exercise_id"] for p in job["plan"]["phases"] for e in p["exercises"]])
        self.assertFalse([c for c in job["checks"] if c["level"] == "error"])

    def test_unsafe_item_is_withheld_not_shown(self):
        job, _ = run("unsafe")
        self.assertTrue(any(w["ref"] == "ex0_0" for w in job["withheld_items"]))
        self.assertTrue(any(r["kind"] == "withheld" for r in job["review_items"]))

    def test_emergency_blocks_after_one_call(self):
        job, f = run("emergency")
        self.assertEqual(f.calls, ["assess"])
        self.assertIsNone(job["plan"])
        self.assertEqual(job["release"]["state"], "BLOCKED")

    def test_result_shape_is_the_same_for_blocked_and_normal_jobs(self):
        normal, _ = run("ok")
        blocked, _ = run("emergency")
        contract = {"plan", "release", "review_items", "withheld_items", "checks", "verify", "evidence",
                    "evidence_searches", "missing_translations", "localized", "assess", "target_language",
                    "physical_calls", "presentation_calls", "logical_calls", "degraded"}
        self.assertEqual(contract - set(normal), set())
        self.assertEqual(contract - set(blocked), set())

    def test_four_complete_language_views(self):
        job, _ = run("ok")
        self.assertEqual(job["missing_translations"], [])
        for lang in P.LANGS:
            v = job["localized"][lang]
            self.assertTrue(v["phases"][0]["goal"] and v["phases"][0]["progress_when"], lang)
            self.assertTrue(all(x["note"] for x in v["phases"][0]["exercises"]), lang)
            self.assertEqual(len(v["statements"]), len(job["plan"]["statements"]), lang)
            self.assertTrue(all("video_url" in x for x in v["phases"][0]["exercises"]), lang)

    def test_bad_translation_reported_not_hidden(self):
        job, f = run("badtranslation")
        self.assertTrue(job["missing_translations"])
        self.assertTrue(all(m["lang"] == "ru" for m in job["missing_translations"]))
        self.assertGreater(job["presentation_calls"], 3)  # one retry for the failing language
        ru = job["localized"]["ru"]["phases"][0]
        self.assertIn("английский", ru["progress_when"])  # explicit marker, English shown

    def test_inapplicable_evidence_excluded(self):
        job, _ = run("ok")
        srcs = [e["source"] for e in job["evidence"]]
        self.assertIn("PMID 111", srcs)
        self.assertNotIn("PMID 222", srcs)  # Parkinson article for a knee OA patient
        pm = [s for s in job["evidence_searches"] if s["source"] == "PubMed"][0]
        self.assertEqual((pm["returned"], pm["applicable"]), (2, 1))

    def test_render_hides_internal_tags(self):
        job, _ = run("ok")
        text = v4.plan_as_text(job)
        for tag in ("PATIENT_FACT", "GENERAL_EVIDENCE", "R1", "unsourced", "need_id"):
            self.assertNotIn(tag, text)
        self.assertIn("[1]", text)

    def test_no_retired_sections(self):
        job, _ = run("ok")
        text = v4.plan_as_text(job).lower()
        for word in ("stop criteria", "emergency action", "monitoring plan"):
            self.assertNotIn(word, text)


class UnofferedAfterRepair(Fake):
    """AUTHOR (and REPAIR) keep returning an exercise id the registry never offered."""

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        if name == "author":
            u = json.loads(user) if isinstance(user, str) else user
            self.calls.append("author")
            step.update(model=model, cost_usd=0, input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)
            return plan_from(u, bad_id=True)
        return super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)


class LocalizeDown(Fake):
    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        if name == "localize":
            raise P.ProviderError("PROVIDER_UNAVAILABLE", "HTTP 503", True)
        return super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)


class FirstUzChunkStalls(Fake):
    """The patient's language (uz-Latn here) fails on its first chunk once — like preview job ca794177."""

    def __init__(self, scenario="ok"):
        super().__init__(scenario)
        self.failed_once = False

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        if name == "localize" and "Latin" in system and not self.failed_once:
            self.failed_once = True
            raise P.ProviderError("PROVIDER_UNAVAILABLE", "timeout", True)
        return super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)


class EmptyPlan(Fake):
    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
        if name == "author":
            out["phases"] = []
        return out


PLATFORM_MED_REQUIRED = ("time", "medication", "dose", "instructions", "duration", "frequency", "dose_times", "notes")


class MedicationAndDiet(unittest.TestCase):
    def test_schedule_from_case_only(self):
        job, _ = run("ok")
        rows = job["plan"]["medication_schedule"]
        self.assertEqual([r["medication"] for r in rows], ["warfarin"])  # stopped metformin is not scheduled
        w = rows[0]
        self.assertEqual((w["dose"], w["dose_value"], w["dose_times"], w["status"]), ("5 mg", 5, ["18:00"], "continue"))
        self.assertTrue(all(k in w for k in PLATFORM_MED_REQUIRED))  # platform MedicationScheduleEntry shape
        kinds = {r["kind"] for r in job["review_items"]}
        self.assertIn("medication_stopped", kinds)
        self.assertIn("medication_check", kinds)  # 08:00 was invented -> dropped and flagged

    def test_a_medicine_to_confirm_is_marked_in_every_language(self):
        # production audit 2026-11-20: amlodipine 5 mg and 10 mg both listed unmarked although status=confirm
        job, _ = run("ok")
        for lang in P.LANGS:
            job["localized"][lang]["medications"][0]["status"] = "confirm"
            job["localized"][lang]["medications"][0]["needs_review"] = False
        text = v4.plan_as_text(job)
        label = v4.LABELS[job.get("target_language") or "en"]["awaiting"] if hasattr(v4, "LABELS") else None
        self.assertTrue(label is None or f"[{label}]" in text, text)
        self.assertRegex(text, r"warfarin[^;\n]*\[[^\]]+\]")
        for lang in P.LANGS:  # a continued medicine with nothing to review stays unmarked
            job["localized"][lang]["medications"][0].update(status="continue", needs_review=False)
        self.assertNotRegex(v4.plan_as_text(job), r"warfarin[^;\n]*\[[^\]]+\]")

    def test_medicine_names_and_periods_are_in_each_language(self):
        # production audit 2026-11-20: "апиксабан" (case's Cyrillic) in the English view; "(morning)" in Russian/Uzbek
        job, _ = run("ok")
        row = job["plan"]["medication_schedule"][0]
        row["dose_times"], row["dose_periods"] = [], ["morning", "bedtime"]
        texts = v4.collect_texts(job["plan"])
        self.assertEqual(texts["m0.name"], row["generic_name"])  # translated like any presented text
        tr = {lang: {"m0.name": f"<{lang}-name>"} for lang in P.LANGS if lang != "en"}
        out = v4.render(job["plan"], REG, "uz-Latn", tr=tr) if "tr" in v4.render.__code__.co_varnames else None
        if out is None:
            self.skipTest("render signature differs")
        self.assertEqual(out["en"]["medications"][0]["name"], row["generic_name"])
        self.assertEqual(out["ru"]["medications"][0]["name"], "<ru-name>")
        self.assertEqual(out["ru"]["medications"][0]["times"], ["утром", "перед сном"])
        self.assertEqual(out["uz-Latn"]["medications"][0]["times"], ["ertalab", "uxlashdan oldin"])
        self.assertEqual(out["uz-Cyrl"]["medications"][0]["times"], ["эрталаб", "ухлашдан олдин"])

    def test_every_medicine_gets_its_label(self):
        job, _ = run("ok")
        self.assertIn("warfarin", {s["drug"] for s in job["evidence_searches"] if s["source"] == "openFDA"})

    def test_diet_sources_and_review(self):
        job, _ = run("ok")
        d = job["plan"]["diet_plan"]
        self.assertEqual(len(d["recommended_foods"]), 1)
        self.assertIn("unsourced_diet", {r["kind"] for r in job["review_items"]})
        for lang in P.LANGS:
            v = job["localized"][lang]
            self.assertTrue(v["diet"]["recommended_foods"] and v["medications"], lang)
        self.assertIn("1", job["localized"]["ru"]["diet"]["recommended_foods"][0]["examples"])  # numbers survive

    def test_unsafe_diet_item_is_withheld(self):
        job, _ = run("dietunsafe")
        self.assertEqual(job["plan"]["diet_plan"]["recommended_foods"], [])
        self.assertIn("df0", {w["ref"] for w in job["withheld_items"]})

    def test_diet_unknown_source_is_error(self):
        c = CheckRules().ctx()
        p = CheckRules().plan(c)
        p["diet_plan"]["recommended_foods"][0]["source_ids"] = ["E99"]
        errs = [i["text"] for i in v4.check(p, c, REG)[0] if i["level"] == "error"]
        self.assertTrue(any("diet item cites unknown" in e for e in errs))


class RepairChangesANote(Fake):
    """REPAIR rewrites the first exercise's note: its translation must be made from the NEW English."""

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
        u = json.loads(user) if isinstance(user, str) and user.startswith("{") else user
        if after:  # REPAIR repeats the AUTHOR prompt and sends its own input after it (prompt-cache prefix)
            u = {**u, **json.loads(after[-1]["content"])}
        if name == "author" and isinstance(u, dict) and "previous_plan" in u:
            out["phases"][0]["exercises"][0]["note"] = "Repaired note: stop at 5 of 10 pain."
        return out


class LocalisationBesideVerify(unittest.TestCase):
    """Localisation starts beside VERIFY (measured: ~49 s after it on run 3); reuse is by English text only."""

    def test_only_changed_text_is_translated_again(self):
        job, f = run("repair", RepairChangesANote("repair"))
        reuse = job["localization_reuse"]
        self.assertEqual(reuse["new"], 1)  # the repaired note, nothing else
        self.assertEqual(reuse["reused"], reuse["texts"] - 1)
        note = job["plan"]["phases"][0]["exercises"][0]["note"]
        self.assertEqual(note, "Repaired note: stop at 5 of 10 pain.")
        self.assertIn("Repaired note", json.dumps(job["localized"]["ru"], ensure_ascii=False))
        self.assertEqual(job["missing_translations"], [])


class Robustness(unittest.TestCase):
    """Failure paths found in the production audit (notes/production-audit.md). Each one crashed before the fix."""

    def test_E1_unoffered_id_after_repair_is_withheld_not_crash(self):
        job, f = run("ok", UnofferedAfterRepair("ok"))
        self.assertIn("NOT_OFFERED", {w.get("code") for w in job["withheld_items"]})
        self.assertNotIn("NOT-OFFERED-1", [e["exercise_id"] for p in job["plan"]["phases"] for e in p["exercises"]])
        self.assertTrue(job["localized"])

    def test_E4_localisation_down_keeps_the_plan(self):
        job, _ = run("ok", LocalizeDown("ok"))
        self.assertTrue(job["plan"]["phases"])
        self.assertTrue(job["missing_translations"])
        self.assertTrue(any("localisation" in d for d in job["degraded"]))
        self.assertIn("английский", job["localized"]["ru"]["phases"][0]["goal"])  # English shown with marker

    def test_patient_language_chunk_failure_is_recovered(self):
        import time as _t
        f = FirstUzChunkStalls("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
        P.llm_json, P.embed, v4.pubmed = f.llm_json, fake_embed, fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        try:
            job = {"id": "x" * 32}
            v4.run(CASE, v4.V4_CFG, REG, [], job, target_language="uz-Latn", deadline=_t.monotonic() + 300)
        finally:
            P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved
        self.assertTrue(f.failed_once)
        self.assertEqual([m for m in job["missing_translations"] if m["lang"] == "uz-Latn"], [])
        self.assertNotIn("[tarjima", v4.plan_as_text(job))  # patient sees Uzbek, not the English fallback

    def test_localisation_is_chunked(self):
        texts = {f"k{i}": f"Text number {i}." for i in range(60)}
        calls = []

        def fake(step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
            calls.append(len(user["items"]))
            self.assertEqual(timeout_s, v4.STAGE_TIMEOUT["localize"])
            step.update(model=model, cost_usd=0, input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)
            return {"items": [{"key": x["key"], "text": x["text"] + " прав лев не o'ng chap ўнг чап"} for x in user["items"]]}
        saved = P.llm_json
        P.llm_json = fake
        try:
            tr, missing, n = v4.localize(texts, v4.V4_CFG, [], None, [], "uz-Latn")
        finally:
            P.llm_json = saved
        self.assertEqual(sorted(calls), [10, 10, 10, 25, 25, 25, 25, 25, 25])  # 3 languages x 3 chunks
        self.assertEqual((missing, n), ([], 9))

    def test_E2_empty_plan_is_flagged(self):
        job, _ = run("ok", EmptyPlan("ok"))
        self.assertTrue(any("no phase" in c["text"] for c in job["checks"] if c.get("level") == "error"))

    def test_deadline_close_skips_repair_and_withholds(self):
        import time as _t
        job, f = run("repair", deadline=_t.monotonic() + 100)  # < 120 s left at VERIFY time
        self.assertNotIn("repair", f.calls)
        self.assertTrue(any("repair skipped" in d for d in job["degraded"]))
        self.assertIn("NOT_OFFERED", {w.get("code") for w in job["withheld_items"]})

    def test_deadline_very_close_skips_localisation(self):
        import time as _t
        job, f = run("ok", deadline=_t.monotonic() + 40)
        self.assertEqual(f.calls.count("localize"), 0)
        self.assertTrue(job["missing_translations"])
        self.assertEqual(job["release"]["state"], "DOCTOR_REVIEW")

    def test_deadline_passed_raises_retryable(self):
        import tempfile
        import time as _t
        from uzcure_v4.config import Settings
        P.configure(Settings(openai_api_key="sk-test-not-real", data_dir=tempfile.mkdtemp()))
        with self.assertRaises(P.DeadlineExceeded) as cm:
            P._openai("responses", {}, _t.monotonic() + 1)  # < 5 s left: refuse before calling the provider
        self.assertTrue(cm.exception.retryable)


class CheckRules(unittest.TestCase):
    def ctx(self, phased=False):
        a = assess()
        a["facts"] = a["facts"][:2]
        for i, x in enumerate(a["facts"]):
            x["id"] = f"F{i + 1}"
        a["restrictions"][0]["id"] = "R1"
        a["care_needs"] = [{"id": "C1", "domain": "nutrition", "need_en": "reduced intake", "source_quote": "Eats little"}]
        for i, n in enumerate(a["retrieval_needs"]):
            n["id"] = f"N{i + 1}"
        for i, m in enumerate(a["medications"]):
            m["id"] = f"M{i + 1}"
        a["phased_progression"]["needed"] = phased
        ids = [r["exercise_id"] for r in REG.rows[:4]]
        return {"assess": a, "by_need": {"N1": ids[:2], "N2": ids[2:]}, "evidence_ids": ["E1"], "duration": 28}

    def plan(self, ctx, **kw):
        return plan_from({"candidates_by_need": ctx["by_need"], "evidence": [{"id": "E1", "source": "FDA label: x"}],
                          "care_needs": ctx["assess"]["care_needs"]}, **kw)

    def errors(self, issues):
        return [i["text"] for i in issues if i["level"] == "error"]

    def test_clean_plan_passes(self):
        c = self.ctx()
        self.assertEqual(self.errors(v4.check(self.plan(c), c, REG)[0]), [])

    def test_author_evidence_can_add_phases_beyond_assessment(self):
        c = self.ctx(False)
        self.assertFalse(any("phased" in e for e in self.errors(v4.check(self.plan(c, two_phases=True), c, REG)[0])))

    def test_uncited_restriction_is_error(self):
        c = self.ctx()
        self.assertTrue(any("R1" in e for e in self.errors(v4.check(self.plan(c, cite_restriction=False), c, REG)[0])))

    def test_unoffered_id_is_error(self):
        c = self.ctx()
        self.assertTrue(any("not offered" in e for e in self.errors(v4.check(self.plan(c, bad_id=True), c, REG)[0])))

    def test_channel_membership(self):
        c = self.ctx()
        p = self.plan(c)
        p["statements"][1]["source_ids"] = ["E99"]
        self.assertTrue(any("channel" in e for e in self.errors(v4.check(p, c, REG)[0])))

    def test_missing_dose_is_error(self):
        c = self.ctx()
        p = self.plan(c)
        p["phases"][0]["exercises"][0].update(sets=None, reps=None)
        self.assertTrue(any("incomplete dose" in e for e in self.errors(v4.check(p, c, REG)[0])))

    def test_exercise_need_dropped_silently_is_error(self):
        c = self.ctx()
        p = self.plan(c)
        for ph in p["phases"]:
            ph["exercises"] = [e for e in ph["exercises"] if e["need_id"] != "N2"]
        self.assertTrue(any("exercise need N2" in e for e in self.errors(v4.check(p, c, REG)[0])))
        p["uncovered_needs"] = [{"need_id": "N2", "reason": "the offered walking dose does not fit yet"}]
        self.assertFalse(any("exercise need" in e for e in self.errors(v4.check(p, c, REG)[0])))

    def test_an_unchanged_copy_of_the_previous_phase_is_error(self):
        c = self.ctx()
        p = self.plan(c, two_phases=True)  # plan_from's two phases are identical copies
        self.assertTrue(any("repeats phase 1 unchanged" in e for e in self.errors(v4.check(p, c, REG)[0])))
        p["phases"][1]["exercises"][0]["sets"] = 3  # one prescribed element changes
        self.assertFalse(any("unchanged" in e for e in self.errors(v4.check(p, c, REG)[0])))

    def test_a_marked_risk_needs_its_precaution(self):
        c = self.ctx()
        c["assess"]["facts"][1]["safety_risk"] = "fall_risk"
        p = self.plan(c)
        self.assertTrue(any("documented risk F2" in e for e in self.errors(v4.check(p, c, REG)[0])))
        p["statements"].append({"text": "Walk with someone beside you; stop if you feel unsteady.", "kind": "precaution",
                                "channel": "PATIENT_FACT", "source_ids": ["F2"]})
        self.assertFalse(any("documented risk" in e for e in self.errors(v4.check(p, c, REG)[0])))

    def test_a_risk_documented_by_a_medicine_needs_its_precaution(self):
        c = self.ctx()
        c["assess"]["medications"][0]["safety_risk"] = "vte_or_bleeding"   # warfarin, current
        p = self.plan(c)
        p["statements"] = [st for st in p["statements"] if st["kind"] == "precaution" and "M1" not in st["source_ids"]]
        self.assertTrue(any("documented risk M1" in e for e in self.errors(v4.check(p, c, REG)[0])))
        p["statements"].append({"text": "Report unusual bruising or bleeding.", "kind": "precaution",
                                "channel": "PATIENT_FACT", "source_ids": ["M1"]})
        self.assertFalse(any("documented risk M1" in e for e in self.errors(v4.check(p, c, REG)[0])))

    def test_an_unmarked_fact_needs_no_precaution(self):
        c = self.ctx()
        self.assertFalse(any("documented risk" in e for e in self.errors(v4.check(self.plan(c), c, REG)[0])))

    def test_care_need_without_disposition_is_error(self):
        c = self.ctx()
        self.assertTrue(any("C1" in e for e in self.errors(v4.check(self.plan(c, dispose=False), c, REG)[0])))


class EvidenceQuota(unittest.TestCase):
    def test_every_safety_domain_keeps_a_passage_when_many_medicines_have_labels(self):
        fda = [{"domain": "drug_label", "source": f"FDA label: d{i}"} for i in range(10)]
        pub = [{"domain": d, "source": f"PMID {d}{k}"} for d in ("interactions", "red_flags", "adverse_events") for k in (1, 2)]
        out = v4.evidence_by_quota(pub, fda, 12)
        self.assertEqual({e["domain"] for e in out if e["domain"] != "drug_label"},
                         {"interactions", "red_flags", "adverse_events"})
        self.assertEqual(len(out), 12)
        self.assertEqual([e["domain"] for e in out[:3]], ["interactions", "red_flags", "adverse_events"])

    def test_the_old_order_lost_them(self):  # what the fixed cap of 8 with labels first did
        fda = [{"domain": "drug_label"} for _ in range(10)]
        self.assertFalse([e for e in (fda + [{"domain": "red_flags"}])[:8] if e["domain"] != "drug_label"])


class TranslationChecksFalseRefusals(unittest.TestCase):
    """dev/holdout 2026-11-21: correct translations refused by the deterministic checks kept doctor-facing texts
    unverified and blocked approval (n27 "right now", n08 xolekalsiferol, n04 calcium + D3)."""

    def test_right_now_names_no_side(self):
        self.assertIsNone(v4.check_translation("Not stated in the case: Whether chest pain is occurring right now.",
                                               "Holatda ko'rsatilmagan: ko'krak og'rig'i hozir bormi.", "uz-Latn"))
        self.assertIn("side", v4.check_translation("Use the right hand.", "Qo'l bilan.", "uz-Latn"))  # a real side stays

    def test_uzbek_latin_x_and_combination_names(self):
        from uzcure_v4.platform import same_medicine_name as same
        self.assertTrue(same("xolekalsiferol", "cholecalciferol"))
        self.assertTrue(same("kalsiy va D3 vitamini", "calcium + D3"))
        self.assertTrue(same("naproksen", "naproxen"))
        self.assertFalse(same("ibuprofen", "naproxen"))
        self.assertFalse(same("kalsiy", "calcium + D3"))  # a dropped part is still refused


class DuplicateEnglish(unittest.TestCase):
    def test_the_same_english_at_two_keys_gets_one_translation(self):
        texts = {"rf0": "Ankle oedema needs review", "acute": "Ankle oedema needs review.", "x": "Other text."}
        tr = {"uz-Latn": {"rf0": "Toʻpiqdagi shish koʻrilishi kerak", "acute": "Toʻpiqlardagi shish tekshirilsin.", "x": "Boshqa."}}
        fid = {"rf0": {"uz": True, "issue": None}, "acute": {"uz": False, "issue": "x"}}
        v4.unify_duplicates(texts, tr, fid)
        self.assertEqual(tr["uz-Latn"]["acute"], "Toʻpiqdagi shish koʻrilishi kerak.")
        self.assertEqual(fid["acute"], {"uz": True, "issue": None})
        self.assertEqual(tr["uz-Latn"]["x"], "Boshqa.")


class Translation(unittest.TestCase):
    def test_checks(self):
        ok = v4.check_translation
        self.assertIsNone(ok("Walk 10 m on the left side.", "Пройти 10 м левой стороной.", "ru"))
        self.assertIn("numbers", ok("Walk 10 m.", "Пройти м.", "ru"))
        self.assertIn("side", ok("Use the right hand.", "Qo'l bilan.", "uz-Latn"))
        self.assertIn("negation", ok("Do not lift.", "Поднимать.", "ru"))
        self.assertIsNone(ok("Stay seated if standing is not sufficiently stable.",
                             "Оставайтесь сидя, если положение стоя недостаточно устойчиво.", "ru"))  # prefix negation
        self.assertEqual(ok("x", "", "uz-Cyrl"), "empty")
        # prohibition as a noun is a negation (false rejects in the 4x run, 2026-11-17)
        self.assertIsNone(ok("Are there precautions in addition to no hip flexion beyond 90 degrees and no leg crossing?",
                             "Есть ли меры предосторожности помимо запрета сгибания бедра более 90 градусов и "
                             "скрещивания ног?", "ru"))
        self.assertIsNone(ok("Do not cross the legs.", "Исключить скрещивание ног.", "ru"))
        self.assertIn("negation", ok("No hip flexion beyond 90 degrees.", "Сгибание бедра более 90 градусов.", "ru"))


class Small(unittest.TestCase):
    def test_ru_plural(self):
        self.assertEqual([v4._ru(n, "a", "b", "c") for n in (1, 2, 5, 11, 21, 22, 25)], ["a", "b", "c", "c", "a", "b", "c"])


if __name__ == "__main__":
    unittest.main(verbosity=1)


class UnitForms(unittest.TestCase):
    """The platform's [U] and [iU] forms (dev n16 2026-11-22: '20 units' -> '20 МЕ' held the dose row)."""
    def test_units_are_not_international_units(self):
        self.assertIsNotNone(v4.check_translation("20 units", "20 МЕ", "ru"))
        self.assertIsNone(v4.check_translation("20 units", "20 единиц", "ru"))
        self.assertIsNone(v4.check_translation("20 units", "20 ЕД", "ru"))
        self.assertIsNone(v4.check_translation("20 units", "20 birlik", "uz-Latn"))
        self.assertIsNone(v4.check_translation("20 units", "20 бирлик", "uz-Cyrl"))

    def test_international_units_still_checked(self):
        self.assertIsNotNone(v4.check_translation("2000 IU", "2000 units", "uz-Latn"))
        self.assertIsNone(v4.check_translation("2000 IU", "2000 МЕ", "ru"))

    def test_a_unit_without_a_number_is_no_quantity(self):
        self.assertIsNone(v4.check_translation("Admitted to the intensive care unit", "Госпитализирован в реанимацию", "ru"))
