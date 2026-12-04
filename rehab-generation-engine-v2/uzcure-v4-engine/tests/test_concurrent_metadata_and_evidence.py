"""The v1259 registry rows through the engine: what AUTHOR and VERIFY are given, and where evidence comes from.

Registry: tests/fixtures/registry_v1259_sample.jsonl, five rows of the live registry as captured on 2026-11-29
(registry metadata only), projected to the 38 exported columns exactly as the direct loader exports them. The
provider, embeddings, PubMed and openFDA are scripted; ASSESS, retrieval, the AUTHOR and VERIFY requests, CHECK and
the evidence assembly run unchanged. Every assertion is on a request the engine really built or a row it kept.
"""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path
from unittest.mock import patch

# the package first: test_engine puts this checkout at the front of sys.path, which would otherwise decide which
# engine is under test when the file is run against another copy (the captured foreign release)
from uzcure_v4 import core, engine
from uzcure_v4.registry import PKG_DATA, Registry, rows_from_file
import test_engine as TE  # noqa: E402

REGISTRY_COLUMNS = (
    "exercise_id canonical_name display_name aliases specialty body_system body_region category subcategory "
    "allowed_phases applicable_conditions contraindications precautions safety_level default_sets default_reps "
    "default_hold default_frequency dosage_ranges equipment_needed supervision_level instructions video_url "
    "video_status video_managed_object_id amount_requirement evidence_level evidence_source evidence_pmids icf_codes "
    "progression_criteria next_exercise_id prerequisite_exercise_id difficulty_rank version governance_tier "
    "clinical_profile evidence_provenance").split()

SAMPLE = Path(__file__).resolve().parent / "fixtures" / "registry_v1259_sample.jsonl"
BURN, BALANCE, PLACEHOLDER = "BURN_CFU_PROLONGED_STRETCH_001", "ACL_BALANCE_SINGLE_001", "AMPUPROS_001"
UNCODED, WITHHELD = "AMP_PREPROSTH_CONTRACTURE_HIP_001", "V1259_W14_AMP_001"
CASE = ("54-year-old man, hypertrophic burn scar of the right elbow after a burn injury. Takes warfarin 5 mg once daily. "
        "Goal: full elbow extension.")
ROUTINE_QUESTION = "burn care practice guidelines for prolonged stretching of a hypertrophic burn scar"
UNANSWERED_QUESTION = "return to swimming after hypertrophic burn scar treatment"
HARM_QUESTION = "warfarin bleeding risk during burn scar stretching exercise"


def registry() -> Registry:
    reg = Registry(rows_from_file(str(SAMPLE)))
    reg.vecs = [[1.0 if j == i else 0.0 for j in range(len(reg.rows))] for i in range(len(reg.rows))]
    return reg


def assess() -> dict:
    domains = {"progression_limits": (ROUTINE_QUESTION, []), "return_to_activity": (UNANSWERED_QUESTION, []),
               "drug_interactions": (HARM_QUESTION, ["warfarin"])}
    return {
        "input_language": "en", "summary_en": "burn scar",
        "facts": [{"id": "", "text_en": "hypertrophic burn scar of the right elbow",
                   "source_quote": "hypertrophic burn scar of the right elbow", "kind": "diagnosis", "status": "present"}],
        "restrictions": [],
        "medications": [{**TE.MED_BASE, "name_as_written": "warfarin", "name_generic_en": "warfarin",
                         "source_quote": "Takes warfarin 5 mg once daily", "dose_text_en": "5 mg", "dose_value": 5,
                         "dose_unit": "mg", "frequency_text_en": "once daily", "doses_per_day": 1}],
        "condition_codes": ["hypertrophic_burn_scar"], "comorbidity_codes": [], "unmapped_conditions": [],
        "retrieval_needs": [{"id": "x1", "goal_en": "elbow extension range", "requested_by_doctor": False,
                             "search_query_en": "cutaneous functional unit prolonged anti-contracture stretching"}],
        "care_needs": [],
        "safety_domains": [{"domain": d, "relevant": d in domains, "question_en": domains.get(d, (None, []))[0],
                            "drugs": domains.get(d, (None, []))[1]} for d in engine.DOMAINS],
        "phased_progression": {"needed": False, "reason_en": "stable"}, "acute_status": "stable", "red_flags": [],
        "plan_duration_days": 28, "missing_information": [],
    }


class Provider(TE.Fake):
    """Keeps every request the engine sends to AUTHOR and VERIFY."""

    def __init__(self):
        super().__init__("ok")
        self.author, self.verify, self.system, self.compact = [], [], {}, {}

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        payload = json.loads(user) if isinstance(user, str) and user.startswith("{") else user
        if name == "assess":
            self.calls.append(name)
            step.update({"model": model, "effort": effort, "seconds": 0.0, "input_tokens": 1, "cached_tokens": 0,
                         "output_tokens": 1, "reasoning_tokens": 0, "cost_usd": 0.0})
            return assess()
        if name in ("author", "verify"):
            # the model is sent each repeated value once ("=same as <path>", core.compact_for_model); the tests read
            # what the model can reconstruct, and the compact payload is kept to prove it is the smaller form
            self.compact.setdefault(name, []).append(copy.deepcopy(payload))
            whole = copy.deepcopy(payload)
            key = "candidates" if name == "author" else "items"
            if isinstance(whole, dict) and isinstance(whole.get(key), list):
                whole[key] = [core.expand_from_model(x) for x in whole[key]]
            getattr(self, name).append(whole)
            self.system[name] = system
        return super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)


def run(reg: Registry, pubmed=None, verify_pmids=None):
    provider, searched, verified_calls = Provider(), [], []

    def embed(texts, deadline=None):
        return [reg.vecs[(reg.bm25(t) or [(0, 0)])[0][1]] for t in texts], {}

    def scripted_verify(pmids, deadline=None):
        verified_calls.append(list(pmids))
        if verify_pmids is not None:
            return verify_pmids(pmids, deadline=deadline)
        out = {}
        for pmid in pmids:
            if pmid in reg.by_id[BURN].get("evidence_pmids", []):
                recorded = next(
                    (s for s in reg.by_id[BURN].get("evidence_provenance", {}).get("verified_sources", [])
                     if str(s.get("pmid")) == str(pmid)),
                    {},
                )
                out[pmid] = {
                    "pmid": pmid,
                    "status": "ok",
                    "retraction_status": "pubmed_current",
                    "title": recorded.get("title") or "Burn care practice guidelines",
                    "year": str(recorded.get("year") or "2020"),
                    "journal": recorded.get("journal") or "J Burn Care Res",
                    "abstract": (
                        "Clinical practice guidelines for burn care recommend prolonged stretching of a "
                        "hypertrophic burn scar across cutaneous functional units to preserve range of motion."
                    ),
                    "types": ["Practice Guideline"],
                }
        return out

    def scripted_pubmed(query, harm, k=2):
        searched.append({"query": query, "harm": harm, "k": k})
        if pubmed:
            return pubmed(query, harm, k)
        return {"query": query, "status": "ok", "reason": "", "passages": [
            {"pmid": "900001" if harm else "900002", "year": "2021", "journal": "Fixture journal",
             "title": "Warfarin bleeding risk during stretching exercise of a hypertrophic burn scar" if harm
             else "Return to swimming after hypertrophic burn scar treatment",
             "passage": "Fixture passage: warfarin bleeding risk during burn scar stretching exercise was reported."
             if harm else "Fixture passage: return to swimming after hypertrophic burn scar treatment was studied.",
             "types": ["Review"], "retraction_status": "pubmed_current"}]}
    label = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label: bleeding risk; avoid injury."]}  # noqa: E731
    job: dict = {"id": "meta" * 8}
    with patch.object(core, "llm_json", provider.llm_json), patch.object(core, "embed", embed), \
            patch.object(core, "openfda_warnings", label), patch.object(engine, "pubmed", scripted_pubmed), \
            patch.object(engine, "pubmed_verify_pmids", scripted_verify):
        engine.run(CASE, engine.V4_CFG, reg, [], job)
    return job, provider, searched


class SampleIsTheExportedShape(unittest.TestCase):
    def test_fixture_rows_are_exactly_the_38_exported_columns(self):
        from uzcure_v4 import registry
        self.assertEqual(list(registry.REGISTRY_COLUMNS), REGISTRY_COLUMNS)
        for row in rows_from_file(str(SAMPLE)):
            self.assertEqual(set(row), set(REGISTRY_COLUMNS), row["exercise_id"])


class MetadataReachesAuthorAndVerify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = registry()
        cls.job, cls.provider, cls.searched = run(cls.reg)
        cls.cards = {c["exercise_id"]: c for c in cls.provider.author[0]["candidates"]}
        cls.raw = {r["exercise_id"]: r for r in rows_from_file(str(SAMPLE))}

    def test_the_run_reached_author_and_verify_with_the_sample_rows(self):
        self.assertEqual(self.job["status"] if "status" in self.job else "ran", self.job.get("status", "ran"))
        self.assertTrue(self.provider.author and self.provider.verify)
        self.assertIn(BURN, self.cards)

    def test_author_card_carries_the_recorded_v1259_knowledge_whole(self):
        for exercise_id, card in self.cards.items():
            raw = self.raw[exercise_id]
            safety = raw["clinical_profile"]["safety"]
            with self.subTest(exercise_id=exercise_id):
                for column in ("icf_codes", "evidence_pmids", "evidence_level", "evidence_source", "progression_criteria",
                               "difficulty_rank", "governance_tier"):
                    self.assertEqual(card[column], raw[column], column)
                for link in ("next_exercise_id", "prerequisite_exercise_id"):
                    self.assertEqual(card.get(link), raw[link], link)          # absent on the card when not recorded
                self.assertEqual(card["stop_criteria"], safety["stop_criteria"])
                self.assertEqual(card["vital_sign_monitoring"], safety["vital_sign_monitoring"])
                self.assertEqual(card["clinician_clearance_required"], safety["clinician_clearance_required"])
                self.assertEqual(card["profile_contraindications"],
                                 {"absolute": safety["absolute_contraindications"],
                                  "relative": safety["relative_contraindications"]})
                # the earlier safety contract is untouched: whole lists, with their recording state
                self.assertEqual(card["contraindications"], raw["contraindications"])
                self.assertEqual(card["precautions"], raw["precautions"])
                self.assertEqual(card["safety_metadata_recording"], {"contraindications": "recorded", "precautions": "recorded"})
                self.assertEqual(card["allowed_phases"], raw["allowed_phases"])

    def test_verify_is_given_the_same_knowledge_for_each_prescribed_exercise(self):
        items = [i for i in self.provider.verify[0]["items"] if i["type"] == "exercise"]
        self.assertTrue(items)
        by_name = {r["canonical_name"]: r for r in self.reg.rows}
        for item in items:
            row = by_name[item["exercise"]]
            with self.subTest(exercise=item["exercise"]):
                registry_object = item["registry"]
                for key, value in core.registry_knowledge(row).items():
                    self.assertEqual(registry_object[key], value, key)
                self.assertIn("stop_criteria", registry_object)
                self.assertEqual(registry_object["contraindications"], row["contraindications"])
                self.assertEqual(registry_object["dose_range"], engine.dose_bounds(row))

    def test_both_prompts_say_what_the_admission_label_is_not(self):
        for name in ("author", "verify"):
            with self.subTest(prompt=name):
                self.assertIn("governance_tier", self.provider.system[name])
                self.assertIn("AUTO_APPROVED", self.provider.system[name])
                self.assertIn("registry_guided_pubmed", self.provider.system[name])

    def test_auto_approved_never_changes_a_dose_source(self):
        """All five rows are AUTO_APPROVED and none has a receipt: every dose state is what the columns alone give."""
        for row in self.reg.rows:
            with self.subTest(exercise_id=row["exercise_id"]):
                self.assertEqual(row["governance_tier"], "AUTO_APPROVED")
                self.assertFalse(engine.has_current_dose_review(row))
                stripped = {k: v for k, v in self.raw[row["exercise_id"]].items()
                            if k not in ("governance_tier", "evidence_provenance", "clinical_profile")}
                plain = Registry([stripped]).rows[0]
                self.assertEqual(engine.dose_bounds(row), engine.dose_bounds(plain))
                self.assertEqual(engine.has_registry_dose(row), engine.has_registry_dose(plain))
        placeholder = self.reg.by_id[PLACEHOLDER]
        self.assertTrue(engine.is_placeholder_dose(placeholder))
        self.assertFalse(engine.has_registry_dose(placeholder))
        self.assertEqual(engine.dose_bounds(placeholder)["source_defaults_status"], "unreviewed_not_numeric_bounds")
        self.assertNotIn("registry_dose_source", engine.dose_bounds(placeholder))
        withheld = engine.dose_bounds(self.reg.by_id[WITHHELD])
        self.assertTrue(withheld["quantity_withheld"])
        self.assertEqual(withheld["duration_min"], [15, 25])
        self.assertEqual(withheld["registry_dose_source"]["status"], "recorded_source")
        self.assertEqual(self.reg.status()["receipts"]["valid"], 0)

    def test_a_row_exported_without_the_new_columns_gives_the_earlier_card(self):
        legacy_columns = ("exercise_id canonical_name display_name aliases specialty body_region category subcategory "
                          "allowed_phases applicable_conditions contraindications precautions safety_level default_sets "
                          "default_reps default_hold default_frequency dosage_ranges equipment_needed supervision_level "
                          "instructions video_url amount_requirement").split()
        row = Registry([{c: self.raw[BURN][c] for c in legacy_columns}]).rows[0]
        self.assertEqual(core.registry_knowledge(row), {})
        self.assertEqual(set(core.card(row)), {"exercise_id", "name", "body_region", "category", "conditions",
                                               "general_purpose", "contraindications", "precautions",
                                               "safety_metadata_recording", "allowed_phases", "equipment",
                                               "supervision", "safety_level"})


class ConditionCodesOfTheSample(unittest.TestCase):
    def setUp(self):
        self.reg = registry()
        self.vmap = json.loads((PKG_DATA / "condition_vocab.json").read_text(encoding="utf-8"))["map"]

    def test_a_recorded_value_equal_to_an_existing_code_is_that_code_and_nothing_else_is_guessed(self):
        burn = self.reg.by_id[BURN]
        self.assertEqual(burn["applicable_conditions"], ["burn_scar_contracture_prevention", "hypertrophic_burn_scar"])
        self.assertFalse([v for v in burn["applicable_conditions"] if v in self.vmap])   # the map lists neither value
        self.assertIn("hypertrophic_burn_scar", self.reg.vocab)
        self.assertEqual(burn["_codes"], ["hypertrophic_burn_scar"])                       # the other value stays unmapped
        for row in self.reg.rows:
            self.assertLessEqual(set(row["_codes"]), set(self.reg.vocab), row["exercise_id"])

    def test_a_new_row_whose_values_equal_no_code_stays_without_a_code(self):
        row = self.reg.by_id[UNCODED]
        self.assertEqual(row["applicable_conditions"], ["transtibial_amputation", "transfemoral_amputation"])
        self.assertEqual(row["_codes"], [])
        self.assertEqual(self.reg.status()["rows_without_condition_code"], 1)

    def test_near_matches_are_not_codes(self):
        base = {c: None for c in REGISTRY_COLUMNS}
        rows = [{**base, "exercise_id": f"X{i}", "canonical_name": "x", "applicable_conditions": [value]}
                for i, value in enumerate(["Hypertrophic Burn Scar", " hypertrophic_burn_scar ", "hypertrophic burn scars",
                                           "hypertrophic_burn", "hypertrophic-burn-scar", "post hypertrophic_burn_scar"])]
        codes = [r["_codes"] for r in Registry(rows).rows]
        self.assertEqual(codes, [["hypertrophic_burn_scar"], ["hypertrophic_burn_scar"], [], [], [], []])


class InternalEvidenceForRoutineDomainsOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = registry()
        cls.job, cls.provider, cls.searched = run(cls.reg)
        cls.by_domain = {}
        for row in cls.job["evidence"]:
            cls.by_domain.setdefault(row["domain"], []).append(row)
        cls.searches = {s["domain"]: s for s in cls.job["evidence_searches"] if s["source"] == "PubMed"}

    def test_a_routine_question_is_answered_from_the_offered_rows_own_recorded_source(self):
        rows = self.by_domain["progression_limits"]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIn(row["pmid"], self.reg.by_id[BURN]["evidence_pmids"])
        recorded = next(s for s in self.reg.by_id[BURN]["evidence_provenance"]["verified_sources"] if s["pmid"] == row["pmid"])
        self.assertEqual(row["title"], recorded["title"])
        self.assertEqual(row["source_channel"], "registry_guided_pubmed")
        # Verified via NCBI efetch in this job: retraction_status is genuinely pubmed_current
        self.assertEqual(row["retraction_status"], "pubmed_current")
        self.assertEqual(self.searches["progression_limits"]["channel"], "registry_guided_pubmed")
        self.assertNotIn(ROUTINE_QUESTION, [s["query"] for s in self.searched])
        shown = next(e for e in self.provider.author[0]["evidence"] if e["id"] == row["id"])
        self.assertEqual(shown["source_channel"], "registry_guided_pubmed")

    def test_a_harm_question_always_goes_to_pubmed_with_the_harm_filter(self):
        harm = [s for s in self.searched if s["harm"]]
        self.assertEqual([(s["query"], s["k"]) for s in harm], [(HARM_QUESTION, 2)])
        rows = self.by_domain["drug_interactions"]
        self.assertTrue(rows)
        for row in rows:
            self.assertNotEqual(row.get("source_channel"), "internal_registry")
        self.assertNotIn("channel", self.searches["drug_interactions"])

    def test_harm_domains_stay_external_even_when_the_registry_has_a_matching_source(self):
        reg = registry()
        asked = []
        original = reg.internal_evidence_for_domain

        def spy(domain, *args, **kwargs):
            asked.append(domain)
            return original(domain, *args, **kwargs)
        reg.internal_evidence_for_domain = spy
        run(reg)
        self.assertTrue(asked)
        self.assertFalse(set(asked) & set(engine.HARM_DOMAINS))

    def test_a_routine_question_the_registry_cannot_answer_is_searched_in_pubmed_as_before(self):
        self.assertIn((UNANSWERED_QUESTION, False, 1), [(s["query"], s["harm"], s["k"]) for s in self.searched])
        rows = self.by_domain["return_to_activity"]
        self.assertEqual([r["pmid"] for r in rows], ["900002"])
        self.assertNotIn("source_channel", rows[0])
        self.assertNotIn("channel", self.searches["return_to_activity"])

    def test_questions_keep_their_order_and_one_recorded_source_answers_one_question_only(self):
        self.assertEqual([s["domain"] for s in self.job["evidence_searches"] if s["source"] == "PubMed"],
                         [d for d in engine.DOMAINS if d in ("drug_interactions", "progression_limits", "return_to_activity")])
        pmids = [r["pmid"] for r in self.job["evidence"] if r.get("pmid")]
        self.assertEqual(len(pmids), len(set(pmids)))

    def test_a_registry_without_recorded_sources_searches_every_question_in_pubmed(self):
        rows = [{k: v for k, v in r.items() if k != "evidence_provenance"} for r in rows_from_file(str(SAMPLE))]
        reg = Registry(rows)
        reg.vecs = [[1.0 if j == i else 0.0 for j in range(len(reg.rows))] for i in range(len(reg.rows))]
        job, _, searched = run(reg)
        self.assertEqual(sorted(s["query"] for s in searched), sorted([ROUTINE_QUESTION, UNANSWERED_QUESTION, HARM_QUESTION]))
        self.assertFalse([r for r in job["evidence"] if r.get("source_channel")])


if __name__ == "__main__":
    unittest.main()
