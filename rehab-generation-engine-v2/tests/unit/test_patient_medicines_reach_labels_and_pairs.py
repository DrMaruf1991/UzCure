"""R1h, R1i, SAF-C: every current medicine reaches its label, interactions bind the patient's
medicines, and every pair of the patient's medicines is assessed from evidence or disclosed.

STAGING EVIDENCE (2026-10-10; live probes staging-probes/R1h, R1i, SAF-C):
* R1h, hip 092c21f0: 13 current medicines; the interaction and precaution label questions named 6
  (warfarin, enoxaparin, tramadol, donepezil, amlodipine, furosemide). Seven labels were never asked
  for and nothing told the doctor.
* R1i, every job: each delivered interaction's claim_provenance had patient_fact_ids=[]; a statement
  carries ONE provenance, so the label citation displaced the medicines (the verifier had cited
  fact-22 and fact-23 for "warfarin and enoxaparin").
* SAF-C: `DrugInteraction.source` advertised a curated "deterministic" tier to the doctor; no code
  produced it (alembic v1010 dropped the tables; 0 in 4/4 jobs). Hip: 1 interaction for 13
  medicines, and no record of which of the 78 pairs anything had looked at.

The pipeline tests run the REAL CandidatePipeline with the bench provider and the candidate policy
bundle; the evidence double answers label questions the way the openFDA channel does.
"""
from __future__ import annotations

import ast
import asyncio
import copy
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.application.claim_provenance_projection import project_claim_provenance
from app.features.plan_generation.application.ports import EvidenceArticle
from app.features.plan_generation.application.safety_domains import LABEL_DOMAINS, LABEL_SECTIONS_BY_DOMAIN
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

REPO = Path(__file__).resolve().parents[2]
FIXTURE = json.loads((REPO / "tests/fixtures/staging_20261010_medication_safety.json").read_text(encoding="utf-8"))
POLICY = json.loads((REPO / "policy_bundles/uzcure-rehab-policy-2026-10-01.candidate.json").read_text(encoding="utf-8"))
CASE = (
    "Adult after hip surgery, walking with a frame. Current medicines: warfarin 3 mg in the evening. "
    "Enoxaparin 40 mg daily. Donepezil 5 mg in the evening."
)
# What layer 1 reads for each medication fact (test data standing in for the model's answer).
MEDICINES = [("Warfarin 3 mg in the evening.", ["warfarin"]), ("Enoxaparin 40 mg daily.", ["enoxaparin"]),
             ("Donepezil 5 mg in the evening.", ["donepezil"])]


@pytest.fixture(autouse=True)
def small_plan(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


class LabelEvidence(BenchEvidence):
    """Bench literature plus a label section per named medicine for label questions, recorded in the
    audit exactly as the openFDA channel records it (drug_label_question_coverage)."""

    def __init__(self):
        super().__init__()
        self.query_audit: list[dict] = []

    async def retrieve(self, query):
        articles = await super().retrieve(query)
        if query.safety_domain in LABEL_DOMAINS:
            for name in query.drugs:
                section = LABEL_SECTIONS_BY_DOMAIN[query.safety_domain][0]
                evidence_id = f"fdalabel:{name.lower()}-set:v1:{section}"
                articles.append(EvidenceArticle(
                    pmid=evidence_id, title=f"{name} label: {section}", journal="openFDA", year="2026",
                    url="https://api.fda.gov/drug/label.json", source="openfda_drug_label",
                    passage=f"{name} label section {section}.", domain=query.domain,
                    retraction_status="label_version",
                ))
                self.query_audit.append({
                    "kind": "drug_label_question_coverage", "query_id": query.query_id,
                    "source": "openfda_drug_label", "generic_name": name, "lookup_outcome": "returned",
                    "requested_sections": [section], "retrieved_evidence_ids": [evidence_id],
                    "evidence_ids": [evidence_id],
                })
        return articles


def _assess(*, named=True, interaction_questions=True):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        base = value["facts"][0]
        for text, names in MEDICINES:
            value["facts"].append(dict(base, category="medication", field="medication", value=text,
                                       source_quote=text, medicine_names=names if named else []))
        value["safety_domain_relevance"] = [
            dict(row, relevant=row["safety_domain"] in {"interactions", "medication_precautions"}
                 and interaction_questions)
            for row in value["safety_domain_relevance"]
        ]
        if interaction_questions:
            for domain in ("interactions", "medication_precautions"):
                value["evidence_queries"].append({
                    **value["evidence_queries"][1], "query_id": f"safety:{domain}", "status": "REQUIRED",
                    "drugs": ["warfarin"],  # Call 1 named one medicine of three
                    "safety_domain": domain, "safety_question": False,
                })
        return value
    return assess


def _run(hooks, evidence=None):
    evidence = evidence or LabelEvidence()
    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, **hooks})
    pipe = CandidatePipeline(llm=provider, evidence_retriever=evidence, exercise_repo=BenchExerciseRepo(),
                             policy=bundle_from_payload(POLICY), provider_name="openai")
    outcome = asyncio.run(pipe.run(case_text=CASE, target_language="en", source_ids=["case_history"]))
    return outcome, evidence


def _medication_fact_ids(outcome):
    return [m["fact_id"] for m in outcome.artifact["medication_review"]["medicines"]]


# ── R1h ────────────────────────────────────────────────────────────────────

def test_recorded_hip_label_questions_named_6_of_13_current_medicines():
    job = FIXTURE["092c21f0"]
    current = [f for f in job["facts"] if (f["category"], f["presence"], f["temporality"]) == ("medication", "present", "current")]
    interactions = next(s["query"] for s in job["searches"] if s["query"].get("safety_domain") == "interactions")
    assert len(current) == 14 and len(interactions["drugs"]) == 6


def test_every_current_medicine_reaches_the_interaction_and_precaution_questions():
    outcome, evidence = _run({"assess_patient_context": _assess()})
    assert outcome.disposition == "PROCEED", outcome.failure
    asked = {q.query_id: {d.lower() for d in q.drugs} for q in evidence.retrievals if q.safety_domain in LABEL_DOMAINS}
    assert asked["safety:interactions"] >= {"warfarin", "enoxaparin", "donepezil"}
    assert asked["safety:medication_precautions"] >= {"warfarin", "enoxaparin", "donepezil"}
    for medicine in outcome.artifact["medication_review"]["medicines"]:
        assert medicine["label"]["interactions"]["evidence_ids"], medicine
    assert not [f for f in outcome.findings if f["kind"] == "medication_label_not_requested"]


def test_a_medicine_without_a_read_name_is_named_to_the_doctor():
    outcome, _ = _run({"assess_patient_context": _assess(named=False)})
    flagged = [f for f in outcome.findings if f["kind"] == "medication_label_not_requested"]
    assert len(flagged) == 1 and sorted(flagged[0]["paths"]) == sorted(_medication_fact_ids(outcome))
    assert flagged[0]["decision_class"] == "record"


def test_complete_label_questions_adds_only_the_records_own_names():
    from app.features.plan_generation.application.case_medicines import complete_label_questions

    planned = [{"query_id": "q1", "drugs": ["Warfarin"]}, {"query_id": "q2", "drugs": []}]
    assessment = {"facts": [
        {"fact_id": "fact-01", "category": "medication", "presence": "present", "temporality": "current",
         "medicine_names": ["warfarin", "Donepezil"]},
        {"fact_id": "fact-02", "category": "medication", "presence": "present", "temporality": "past",
         "medicine_names": ["ibuprofen"]},
    ]}
    out, requests, findings = complete_label_questions(planned, {"q1": "interactions"}, assessment)
    assert out[0]["drugs"] == ["Warfarin", "Donepezil"]  # case-insensitive, nothing from a past medicine
    assert out[1]["drugs"] == []                           # not a label question
    assert planned[0]["drugs"] == ["Warfarin"]             # the assessment's own question is not mutated
    assert list(requests) == ["fact-01"]
    assert findings and findings[0]["domains_not_asked"] == ["medication_precautions"]


# ── R1i ────────────────────────────────────────────────────────────────────

def test_recorded_hip_interaction_bound_no_medicine():
    """The live provenance: one GENERAL_EVIDENCE statement, the verifier citing both facts."""
    job = FIXTURE["092c21f0"]
    statement = next(s for s in job["statements"] if s["claim_path"] == "drug_interactions.0" and not s.get("server_leaf"))
    assert statement["provenance"]["channel"] == "GENERAL_EVIDENCE"
    verdict = next(v for v in job["verdicts"] if v["claim_path"] == "drug_interactions")
    assert {"fact-22", "fact-23"} <= set(verdict["source_ids"])


def test_an_interaction_binds_its_medicines_and_its_label():
    """Replays hip 092c21f0's interaction with the typed fields the author now writes."""
    job = FIXTURE["092c21f0"]
    verdicts = [v for v in job["verdicts"] if v["claim_path"].startswith("drug_interactions")]
    label = next(i for v in verdicts for i in v["source_ids"] if i.startswith("fdalabel:"))
    row = dict(job["plan"]["drug_interactions"][0], patient_fact_ids=["fact-22", "fact-23"], evidence_ids=[label])
    plan = {"drug_interactions": [row]}
    leaf_text = "Plan leaf as authored: " + json.dumps([row], ensure_ascii=False)
    statements = [{"claim_path": "drug_interactions", "text": leaf_text, "server_leaf": True,
                   "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": "server:plan-leaf"},
                   "support_state": "SUPPORTED",
                   "support": [s for s in job["statements"] if s["claim_path"] == "drug_interactions.0"
                               and not s.get("server_leaf")]}]
    facts = {f["fact_id"] for f in job["facts"]}
    rows = project_claim_provenance(
        authored_plan=plan, delivered_plan=copy.deepcopy(plan), content_withheld_paths=set(),
        statements=statements, verdicts=[v for v in verdicts if v["claim_path"] == "drug_interactions"],
        evidence_pack=[{"pmid": label}], patient_fact_ids=facts, clinician_fact_ids=facts,
    )
    assert len(rows) == 1
    assert rows[0]["patient_fact_ids"] == ["fact-22", "fact-23"]
    assert rows[0]["evidence_pmids"] == [label]
    assert rows[0]["grounding_source"] == "patient_context_and_evidence"


# ── SAF-C ──────────────────────────────────────────────────────────────────

def test_no_interaction_tier_is_advertised_or_counted():
    from app.features.plan_generation.domain.entities import DrugInteraction

    assert "source" not in DrugInteraction.model_fields
    legacy = DrugInteraction.model_validate({"title": "t", "description": "d", "severity": "Caution",
                                             "source": "deterministic"})  # an old stored row still loads
    assert legacy.model_dump().get("source") is None
    advertisers = []
    for path in (REPO / "app/features/plan_generation").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and node.value in {"deterministic_drug_interactions",
                                                                  "ai_extension_drug_interactions", "ai_extension"}:
                advertisers.append(f"{path.name}:{node.lineno}")
    assert advertisers == []


def test_every_pair_of_current_medicines_is_assessed_or_disclosed():
    label = "fdalabel:warfarin-set:v1:drug_interactions"

    def author(req, value):
        value = candidate_hooks.author(req, value)
        # fact-02 and fact-03 are the warfarin and enoxaparin facts (fact-01 is the bench diagnosis).
        value["plan"]["drug_interactions"] = [{
            "title": "Two anticoagulants", "description": "Combined bleeding risk.", "severity": "Caution",
            "patient_fact_ids": ["fact-02", "fact-03"], "evidence_ids": [label],
        }]
        return value

    outcome, _ = _run({"assess_patient_context": _assess(), "author_grounded_rehabilitation_plan": author})
    assert outcome.disposition == "PROCEED", outcome.failure
    review = outcome.artifact["medication_review"]
    assert _medication_fact_ids(outcome) == ["fact-02", "fact-03", "fact-04"]
    pairs = {tuple(p["fact_ids"]): p for p in review["pairs"]}
    assert set(pairs) == {("fact-02", "fact-03"), ("fact-02", "fact-04"), ("fact-03", "fact-04")}
    assert pairs[("fact-02", "fact-03")]["state"] == "interaction_reported"
    assert pairs[("fact-02", "fact-03")]["evidence_ids"] == [label]
    # every label's interaction section reached the plan: no pair is left unassessed
    assert {p["state"] for k, p in pairs.items() if k != ("fact-02", "fact-03")} == {"label_read_none_reported"}
    assert not [f for f in outcome.findings if f["kind"] == "medication_pairs_not_assessed"]
    # the doctor reads the record (DOCTOR_REVIEW_RECORDS)
    from app.features.plan_generation.api.routes import DOCTOR_REVIEW_RECORDS
    assert "medication_review" in DOCTOR_REVIEW_RECORDS


def test_pairs_no_interaction_evidence_reached_are_disclosed_to_the_doctor():
    """The recorded hip case: one interaction row, label evidence for none of the medicines in this
    replay; every other pair is not assessed and each medicine involved is named."""
    from app.features.plan_generation.application.case_medicines import medication_pairs

    job = FIXTURE["092c21f0"]
    label = next(i for v in job["verdicts"] if v["claim_path"].startswith("drug_interactions")
                 for i in v["source_ids"] if i.startswith("fdalabel:"))
    plan = {"drug_interactions": [dict(job["plan"]["drug_interactions"][0], patient_fact_ids=["fact-22", "fact-23"],
                                       evidence_ids=[label])]}
    assessment = {"facts": job["facts"]}
    pairs = medication_pairs(assessment=assessment, plan=plan, verdicts=job["verdicts"],
                             delivered_paths={"drug_interactions": "drug_interactions",
                                              "drug_interactions.0": "drug_interactions.0"},
                             label_reads={})
    assert len(pairs) == 14 * 13 // 2
    reported = [p for p in pairs if p["state"] == "interaction_reported"]
    assert [p["fact_ids"] for p in reported] == [["fact-22", "fact-23"]] and reported[0]["verified"] is True
    assert sum(p["state"] == "not_assessed" for p in pairs) == len(pairs) - 1


def test_an_interaction_citing_no_retrieved_passage_is_disclosed_not_counted():
    """P4/P5: an interaction row binding two medicines but citing no evidence is not an assessment."""
    from app.features.plan_generation.application.case_medicines import (
        MEDICATION_PAIRS_NOT_ASSESSED,
        medication_pairs,
        pairs_not_assessed_finding,
    )

    facts = [{"fact_id": f, "category": "medication", "presence": "present", "temporality": "current",
              "value": f} for f in ("fact-02", "fact-03")]
    row = {"title": "t", "description": "d", "severity": "Caution", "patient_fact_ids": ["fact-02", "fact-03"]}
    paths = {"drug_interactions": "drug_interactions", "drug_interactions.0": "drug_interactions.0"}
    pairs = medication_pairs(assessment={"facts": facts}, plan={"drug_interactions": [row]}, verdicts=[],
                             delivered_paths=paths, label_reads={})
    assert [p["state"] for p in pairs] == ["reported_without_evidence"]
    (finding,) = pairs_not_assessed_finding({"facts": facts}, pairs)
    assert finding["kind"] == MEDICATION_PAIRS_NOT_ASSESSED
    assert finding["reported_without_evidence"] == [["fact-02", "fact-03"]]
    cited = medication_pairs(assessment={"facts": facts},
                             plan={"drug_interactions": [dict(row, evidence_ids=["fdalabel:x:v1:drug_interactions"])]},
                             verdicts=[], delivered_paths=paths, label_reads={})
    assert [p["state"] for p in cited] == ["interaction_reported"]
