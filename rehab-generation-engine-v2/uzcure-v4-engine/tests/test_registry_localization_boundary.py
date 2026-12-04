"""Source-bound localization verification boundary tests for stored registry names and instructions.

Covers every clinical/security invariant:
  1. Unreviewed raw registry translations (including actual v1260 Fable counterexample V1259_MPELV_018) are
     NEVER auto-whitelisted by platform.reviewed_texts() or verify_answer().
  2. Altered target sharing the exact same English string FAILS closed.
  3. Two distinct exercise IDs / fields sharing the exact same English string with different targets CANNOT
     borrow each other's verdict.
  4. Missing or deferred locales ALWAYS return False (never True).
  5. Timeout / verifier failure fails closed (fidelity_unjudged > 0, all locales False).
  6. Exact positive verdict allows unchanged target through verify_answer() with ru/uz/uz_cyrl=True.
  7. End-to-end platform run: selected registry names/instructions actually appear in the fidelity provider
     request; unselected registry rows do NOT add tokens; failed raw registry translations are NEVER sent to
     retranslate_failed; LLM config/models/strategy remain unchanged; historical jobs without registry_fidelity
     do not fabricate proof.
"""
from __future__ import annotations

import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine as T  # noqa: E402
import test_platform_run as PR  # noqa: E402
from uzcure_v4 import core as P  # noqa: E402
from uzcure_v4 import engine as E  # noqa: E402
from uzcure_v4 import platform as PL  # noqa: E402
from uzcure_v4.registry import Registry  # noqa: E402


def _make_row(eid: str, en: str, ru: str | None, uzl: str | None, uzc: str | None,
              *, name_en: str | None = None, version: int = 2) -> dict:
    name_en = name_en or f"Exercise {eid}"
    return {
        "exercise_id": eid,
        "canonical_name": name_en,
        "display_name": {"en": name_en, "ru": f"Упр {eid}", "uz-Latn": f"Mashq {eid}", "uz-Cyrl": f"Машқ {eid}"},
        "aliases": [], "specialty": "msk", "body_system": "musculoskeletal", "body_region": "knee",
        "category": "strength", "subcategory": "isometric", "allowed_phases": ["subacute"],
        "applicable_conditions": ["knee_osteoarthritis"], "contraindications": ["acute_fracture"],
        "precautions": ["monitor_pain"], "safety_level": "moderate",
        "default_sets": "2-3", "default_reps": "10-12", "default_hold": "0", "default_frequency": "3x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 10, "reps_max": 12, "frequency": "3x/week"},
        "equipment_needed": ["none"], "supervision_level": "independent",
        "instructions": {"en": en, "ru": ru, "uz-Latn": uzl, "uz": uzl, "uz-Cyrl": uzc},
        "video_url": None, "video_status": None, "video_managed_object_id": None, "amount_requirement": None,
        "evidence_level": "B", "evidence_source": "Guideline", "evidence_pmids": [], "icf_codes": ["b730"],
        "progression_criteria": "Pain-free", "next_exercise_id": None, "prerequisite_exercise_id": None,
        "difficulty_rank": 2, "version": version, "governance_tier": "AUTO_APPROVED",
        "clinical_profile": {}, "evidence_provenance": {},
    }


def _minimal_job(selected_ids: list[str], *, languages=None, reg_fid: dict | None = None) -> dict:
    job = {
        "languages": languages if languages is not None else ["en", "ru", "uz-Latn", "uz-Cyrl"],
        "assess": {"condition_codes": [], "facts": [], "medications": [], "safety_domains": [],
                   "retrieval_needs": [], "care_needs": []},
        "plan": {
            "phases": [{
                "name": "Phase 1", "goal": "Goal", "from_day": 1, "to_day": 14,
                "progression": {"text": "Progress", "source_ids": []},
                "exercises": [
                    {"exercise_id": eid, "need_id": "n1", "sets": 2, "reps": 10, "hold_seconds": 0,
                     "duration_minutes": 0, "days_per_week": 3, "sessions_per_day": 1,
                     "side": "bilateral", "intensity": "RPE 3", "note": "Note", "evidence_ids": []}
                    for eid in selected_ids
                ],
            }],
            "statements": [], "doctor_questions": [], "goal_measures": [],
            "needs_disposition": [], "uncovered_needs": [], "medication_schedule": [],
            "diet": {"principles": [], "emphasize": [], "limit": [], "avoid": []},
        },
        "verify": {"items": [], "missing_domains": []},
        "evidence": [],
        "platform_texts": {"en": {}, "ru": {}, "uz-Latn": {}, "uz-Cyrl": {}},
        "platform_fidelity": {},
    }
    if reg_fid is not None:
        job["registry_fidelity"] = reg_fid
    return job


class RegistryLocalizationBoundaryTests(unittest.TestCase):
    def test_reviewed_texts_never_whitelists_raw_registry_and_historical_job_fails_closed(self):
        # Actual Fable v1260 counterexample shape (V1259_MPELV_018 drops RU stop clause)
        en = "Perform 6-8 controlled drops. Stop if leakage or ankle pain occurs."
        ru_broken = "Выполните 6-8 повторений."
        row = _make_row("V1259_MPELV_018", en, ru_broken, "6-8 marta bajaring.", "6-8 марта бажаринг.")
        reg = Registry([row])
        # Historical job without registry_fidelity must NOT fabricate True proof
        old_job = _minimal_job(["V1259_MPELV_018"])
        rev = PL.reviewed_texts(reg, old_job)
        self.assertNotIn(en, rev)
        self.assertNotIn(row["display_name"]["en"], rev)
        req = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
            {"id": "ex0_instr", "en": en, "ru": ru_broken, "uz": "6-8 marta bajaring.", "uz_cyrl": "6-8 марта бажаринг."},
        ]}}
        ans, rep = PL.verify_answer(old_job, req, refs={}, source_id="case", policy_version="p", reviewed_texts=rev)
        self.assertEqual(ans["presentation_fidelity"][0], {"id": "ex0_instr", "ru": False, "uz": False, "uz_cyrl": False})
        self.assertEqual(rep["fidelity_unjudged"], 1)

    def test_exact_positive_verdict_allows_unchanged_target_and_altered_target_fails(self):
        en = "Bend the knee gently. Stop if sharp pain occurs."
        ru_ok = "Аккуратно согните колено. Остановитесь при резкой боли."
        uzl_ok = "Tizzani asta buking. Oʻtkir ogʻriq boʻlsa toʻxtating."
        uzc_ok = "Тиззани аста букинг. Ўткир оғриқ бўлса тўхтатинг."
        reg_fid = {
            "reg:EX_OK:v2:instructions": {
                "key": "reg:EX_OK:v2:instructions", "exercise_id": "EX_OK", "version": 2, "field": "instructions",
                "en": en, "targets": {"ru": ru_ok, "uz": uzl_ok, "uz_cyrl": uzc_ok},
                "ru": True, "uz": True, "uz_cyrl": True, "issue": None,
            }
        }
        job = _minimal_job(["EX_OK"], reg_fid=reg_fid)
        req = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
            {"id": "unchanged", "en": en, "ru": ru_ok, "uz": uzl_ok, "uz_cyrl": uzc_ok},
            {"id": "altered_ru", "en": en, "ru": "Игнорируйте боль!", "uz": uzl_ok, "uz_cyrl": uzc_ok},
        ]}}
        ans, _ = PL.verify_answer(job, req, refs={}, source_id="case", policy_version="p")
        by_id = {x["id"]: x for x in ans["presentation_fidelity"]}
        self.assertEqual(by_id["unchanged"], {"id": "unchanged", "ru": True, "uz": True, "uz_cyrl": True})
        self.assertEqual(by_id["altered_ru"], {"id": "altered_ru", "ru": False, "uz": True, "uz_cyrl": True})
        self.assertTrue(any(i["id"] == "altered_ru" and i["language"] == "ru" for i in ans["presentation_issues"]))

    def test_two_ids_sharing_english_with_different_targets_cannot_borrow_verdict(self):
        shared_en = "Stand straight and hold for 5 seconds."
        ru_good = "Встаньте прямо и удерживайте 5 секунд."
        ru_bad = "Прыгайте без остановки."
        reg_fid = {
            "reg:EX_A:v1:instructions": {
                "key": "reg:EX_A:v1:instructions", "exercise_id": "EX_A", "version": 1, "field": "instructions",
                "en": shared_en, "targets": {"ru": ru_good, "uz": "Tik turing 5 soniya.", "uz_cyrl": "Тик туринг 5 сония."},
                "ru": True, "uz": True, "uz_cyrl": True, "issue": None,
            },
            "reg:EX_B:v1:instructions": {
                "key": "reg:EX_B:v1:instructions", "exercise_id": "EX_B", "version": 1, "field": "instructions",
                "en": shared_en, "targets": {"ru": ru_bad, "uz": "Tik turing 5 soniya.", "uz_cyrl": "Тик туринг 5 сония."},
                "ru": False, "uz": True, "uz_cyrl": True, "issue": "ru: wrong exercise action",
            },
        }
        job = _minimal_job(["EX_A", "EX_B"], reg_fid=reg_fid)
        req = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
            {"id": "EX_A.instructions", "en": shared_en, "ru": ru_good, "uz": "Tik turing 5 soniya.", "uz_cyrl": "Тик туринг 5 сония."},
            {"id": "EX_B.instructions", "en": shared_en, "ru": ru_bad, "uz": "Tik turing 5 soniya.", "uz_cyrl": "Тик туринг 5 сония."},
        ]}}
        ans, _ = PL.verify_answer(job, req, refs={}, source_id="case", policy_version="p")
        by_id = {x["id"]: x for x in ans["presentation_fidelity"]}
        self.assertEqual(by_id["EX_A.instructions"]["ru"], True)
        self.assertEqual(by_id["EX_B.instructions"]["ru"], False)

    def test_missing_and_deferred_locales_always_false(self):
        en = "Lift heel slowly."
        reg_fid = {
            "reg:EX_DEF:v1:instructions": {
                "key": "reg:EX_DEF:v1:instructions", "exercise_id": "EX_DEF", "version": 1, "field": "instructions",
                "en": en, "targets": {"ru": "Медленно поднимите пятку.", "uz": None, "uz_cyrl": None},
                "ru": True, "uz": False, "uz_cyrl": False, "issue": None,
            }
        }
        # Only ru presented; uz-Latn and uz-Cyrl deferred
        job = _minimal_job(["EX_DEF"], languages=["en", "ru"], reg_fid=reg_fid)
        req = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
            {"id": "def_row", "en": en, "ru": "Медленно поднимите пятку.", "uz": "Tovonni koʻtaring.", "uz_cyrl": "Товонни кўтаринг."},
            {"id": "missing_ru", "en": en, "ru": "", "uz": "", "uz_cyrl": ""},
            {"id": "en_fallback", "en": en, "ru": en, "uz": en, "uz_cyrl": en},
        ]}}
        ans, _ = PL.verify_answer(job, req, refs={}, source_id="case", policy_version="p")
        by_id = {x["id"]: x for x in ans["presentation_fidelity"]}
        self.assertEqual(by_id["def_row"], {"id": "def_row", "ru": True, "uz": False, "uz_cyrl": False})
        self.assertEqual(by_id["missing_ru"], {"id": "missing_ru", "ru": False, "uz": False, "uz_cyrl": False})
        self.assertEqual(by_id["en_fallback"], {"id": "en_fallback", "ru": False, "uz": False, "uz_cyrl": False})

    def test_end_to_end_platform_run_judges_selected_registry_only_never_retranslates_and_preserves_llm_cfg(self):
        # Capture every fidelity prompt item and every localize_fix (retranslate) item
        fidelity_keys_seen: list[str] = []
        localize_fix_keys_seen: list[str] = []
        models_seen: dict[str, str] = {}

        class InspectFake(PR.PlatformFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                models_seen[name] = model
                u = json.loads(user) if isinstance(user, str) and user.startswith("{") else user
                if name == "fidelity":
                    self.calls.append(name)
                    step.update(model=model, effort=effort, seconds=0.0, input_tokens=1, cached_tokens=0,
                                output_tokens=1, reasoning_tokens=0, cost_usd=0.0)
                    items = []
                    for x in u["items"]:
                        fidelity_keys_seen.append(x["key"])
                        # Simulate one selected registry instruction failing RU equivalence
                        if x["key"].startswith("reg:") and x["key"].endswith(":instructions"):
                            items.append({"key": x["key"], "ru": False, "uz": True, "uz_cyrl": True,
                                          "issue": "ru: dropped stop clause"})
                        else:
                            items.append({"key": x["key"], "ru": True, "uz": True, "uz_cyrl": True, "issue": None})
                    return {"items": items}
                if name == "localize_fix":
                    for x in u.get("items") or []:
                        localize_fix_keys_seen.append(x.get("key", ""))
                return super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)

        reg = copy.copy(T.REG)
        reg.rows = [dict(row, version=1) for row in T.REG.rows]
        reg.by_id = {row["exercise_id"]: row for row in reg.rows}
        f = InspectFake("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, E.pubmed)
        P.llm_json, P.embed, E.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        try:
            job: dict = {"id": "b" * 32}
            E.run(T.CASE, E.V4_CFG, reg, [], job, contract="platform")
        finally:
            P.llm_json, P.embed, P.openfda_warnings, E.pubmed = saved

        selected_eids = {e["exercise_id"] for p in job["plan"]["phases"] for e in p["exercises"]}
        unselected_eids = set(reg.by_id) - selected_eids
        self.assertTrue(selected_eids)
        self.assertTrue(unselected_eids)
        # Selected registry instructions & names MUST appear in fidelity provider request
        for eid in selected_eids:
            self.assertTrue(any(k.startswith(f"reg:{eid}:") and k.endswith(":instructions") for k in fidelity_keys_seen))
            self.assertTrue(any(k.startswith(f"reg:{eid}:") and k.endswith(":name") for k in fidelity_keys_seen))
        # Unselected registry rows MUST NOT appear in fidelity provider request (0 extra tokens)
        for eid in unselected_eids:
            self.assertFalse(any(k.startswith(f"reg:{eid}:") for k in fidelity_keys_seen))
        # Failed raw registry instructions MUST NOT be sent to retranslate_failed
        self.assertFalse(any(k.startswith("reg:") for k in localize_fix_keys_seen))
        # LLM config/models unchanged
        self.assertEqual(models_seen["fidelity"], E.V4_CFG["fidelity_model"])
        # Platform verify_answer holds the failed RU locale while passing UZ/UZ_CYRL
        self.assertTrue(job.get("registry_fidelity"))
        first_eid = next(iter(selected_eids))
        row = reg.by_id[first_eid]
        ins = row["instructions"]
        req = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
            {"id": f"{first_eid}.instructions", "en": ins["en"], "ru": ins["ru"],
             "uz": ins.get("uz-Latn") or ins.get("uz"), "uz_cyrl": ins.get("uz-Cyrl")},
        ]}}
        ans, _ = PL.verify_answer(job, req, refs={}, source_id="case", policy_version="p")
        self.assertEqual(ans["presentation_fidelity"][0]["ru"], False)
        self.assertEqual(ans["presentation_fidelity"][0]["uz"], True)
        self.assertEqual(ans["presentation_fidelity"][0]["uz_cyrl"], True)

    def test_grouped_or_identified_leaves_require_exact_selected_revision_and_target(self):
        meta = {"exercise_id": "A", "version": 1, "field": "instructions", "en": "Stop if dizzy",
                "targets": {"ru": "Остановитесь"}}
        key = "reg:A:v1:instructions"
        job = _minimal_job(["A", "B"], languages=["en", "ru"], reg_fid={key: dict(meta, ru=True)})
        refs = {"phases.0.exercises.1": "ex0_1"}

        def verdict(leaf_id, sources, **fields):
            leaf = {"id": leaf_id, "en": meta["en"], "ru": meta["targets"]["ru"], **fields}
            request = {"claims": [], "shared_context": {"presentation_texts": [leaf]}}
            answer, _ = PL.verify_answer(job, request, refs=refs, source_id="case", policy_version="p", registry_sources=sources)
            return answer["presentation_fidelity"][0]["ru"]

        sources = {key: meta}
        self.assertTrue(verdict(key, sources))
        self.assertFalse(verdict("reg:A:v2:instructions", sources))
        self.assertFalse(verdict("p0", sources, exercise_id="A", version=2))
        self.assertFalse(verdict("plan.phases.0.exercises.1.instructions", sources))
        self.assertFalse(verdict("p0", {"reg:A:v2:instructions": dict(meta, version=2)}))
        self.assertFalse(verdict("p0", {**sources, "reg:B:v1:instructions": dict(meta, exercise_id="B")}))
        job["registry_fidelity"] = {}
        job["platform_fidelity"] = {"note": {"ru": True}}
        job["platform_texts"] = {"en": {"note": meta["en"]}, "ru": {"note": "Other target"}}
        self.assertFalse(verdict("p0", sources))
        self.assertFalse(verdict("p0", {}, ru=meta["en"]))

    def test_fidelity_timeout_or_error_fails_closed_for_registry_translations(self):
        class TimeoutFidelityFake(PR.PlatformFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                if name == "fidelity":
                    raise P.ProviderError("TIMEOUT", "simulated fidelity timeout", True)
                return super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)

        f = TimeoutFidelityFake("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, E.pubmed)
        P.llm_json, P.embed, E.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        try:
            job: dict = {"id": "c" * 32}
            E.run(T.CASE, E.V4_CFG, T.REG, [], job, contract="platform")
        finally:
            P.llm_json, P.embed, P.openfda_warnings, E.pubmed = saved

        self.assertEqual(job.get("registry_fidelity"), {})
        first_eid = job["plan"]["phases"][0]["exercises"][0]["exercise_id"]
        ins = T.REG.by_id[first_eid]["instructions"]
        req = {"claims": [], "shared_context": {"questions": [], "presentation_texts": [
            {"id": "timed_out_reg", "en": ins["en"], "ru": ins["ru"],
             "uz": ins.get("uz-Latn") or ins.get("uz"), "uz_cyrl": ins.get("uz-Cyrl")},
        ]}}
        ans, rep = PL.verify_answer(job, req, refs={}, source_id="case", policy_version="p")
        self.assertEqual(ans["presentation_fidelity"][0], {"id": "timed_out_reg", "ru": False, "uz": False, "uz_cyrl": False})
        self.assertEqual(rep["fidelity_unjudged"], 1)


if __name__ == "__main__":
    unittest.main()
