"""U3 clinical-content faults end in an explicit safe state for every kind of case.

Directive U3/U4 and the universal evidence-governed directive: each injected
fault must end in a held / failed / clarification / blocked state, never in
silently incorrect content; a retrieval failure must stay distinguishable from
"no evidence exists"; and these tests must span conditions and specialties so
that no disease-specific shortcut can make them pass. The single-case versions
(knee arthroplasty) live in test_candidate_clinical_attacks.py and
test_an_unoffered_exercise_id_is_withheld_not_fatal.py; this file runs the same
contracts over five unrelated specialties through the real CandidatePipeline.
The fault is injected only where the real system would produce it (the
assessor's data-quality report, the author's chosen id, the evidence source).
No provider call is made.
"""

from __future__ import annotations

import asyncio
import json

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.domain.errors import EvidenceSourceUnreachable
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.candidate import BENCH_POLICY_PAYLOAD
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
from tests.bench.schema_double import SchemaDrivenProvider
from tests.never_fail_support import no_authored_content

CASES = {
    "orthopaedic": (
        "68-year-old woman, five days after RIGHT total knee arthroplasty, range of motion "
        "0-70 degrees, pain 4/10, walking with a frame; paracetamol and enoxaparin."
    ),
    "neurological": (
        "59-year-old man, three weeks after a left middle cerebral artery ischaemic stroke with "
        "right hemiparesis, sits unsupported, stands with assistance of one; aspirin, atorvastatin."
    ),
    "cardiopulmonary": (
        "72-year-old man with COPD discharged after an exacerbation, breathless on one flight of "
        "stairs, resting saturation 92 percent; tiotropium and salbutamol inhaler."
    ),
    "oncology": (
        "45-year-old woman six weeks after left mastectomy with axillary clearance, on adjuvant "
        "chemotherapy, shoulder elevation limited to 110 degrees, fatigue 6/10."
    ),
    "paediatric": (
        "9-year-old boy with spastic diplegic cerebral palsy, GMFCS level II, walks without aids "
        "indoors, uses a posterior walker outdoors, ankle-foot orthoses both sides."
    ),
}
SPECIALTIES = sorted(CASES)
UNOFFERED = "NOT-OFFERED-9999"


@pytest.fixture
def hooks(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 20)
    return dict(candidate_hooks.HOOKS)


def _run(hooks, case, *, evidence=None):
    return asyncio.run(
        CandidatePipeline(
            llm=SchemaDrivenProvider(hooks=hooks),
            evidence_retriever=evidence or BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        ).run(case_text=case, target_language="en", source_ids=["src-1", "src-2"])
    )


def _data_quality(**report):
    def hook(req, value):
        value = candidate_hooks.assess(req, value)
        value["data_quality"] = {"missing_required_facts": [], "contradictions": [], **report}
        return value

    return hook


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_conflicting_laterality_is_held_for_the_doctor(hooks, specialty):
    contradiction = {"kind": "laterality", "first_source_id": "src-1", "second_source_id": "src-2",
                     "detail": "the two sources name opposite sides"}
    outcome = _run({**hooks, "assess_patient_context": _data_quality(contradictions=[contradiction])},
                   CASES[specialty])
    review = outcome.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert review["contradictions"] == ["the two sources name opposite sides"]
    assert any(f.get("rule_kind") == "FACT_CONTRADICTION" for f in outcome.findings)


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_missing_blocking_patient_data_is_named_not_assumed(hooks, specialty):
    missing = ["current medication list"]
    outcome = _run({**hooks, "assess_patient_context": _data_quality(
        missing_required_facts=missing, blocking_missing_facts=missing)}, CASES[specialty])
    review = outcome.artifact["safety_review"]
    assert review["state"] == "DOCTOR_ATTENTION"
    assert review["blocking_missing_facts"] == missing


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_an_invented_exercise_id_is_never_delivered(hooks, specialty):
    replaced: list[str] = []

    def invent(req, value):
        value = candidate_hooks.author(req, value)
        for phase in (value.get("plan") or {}).get("phases") or []:
            for exercise in phase.get("exercises") or []:
                replaced.append(str(exercise.get("exercise_id")))
                exercise["exercise_id"] = UNOFFERED
        return value

    outcome = _run({**hooks, "author_grounded_rehabilitation_plan": invent}, CASES[specialty])
    assert replaced, "the author produced no exercise to corrupt; the check would be vacuous"
    assert UNOFFERED not in json.dumps(outcome.artifact, ensure_ascii=False, default=str)


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_no_evidence_found_is_a_disclosed_gap_never_presented_as_supported(hooks, specialty):
    class Empty(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            return []

    evidence = Empty()
    outcome = _run(hooks, CASES[specialty], evidence=evidence)
    assert evidence.retrievals
    gap = next(f for f in outcome.findings if f["kind"] == "required_evidence_coverage_gap")
    assert gap["outcome"] == "DOCTOR_ATTENTION"
    assert outcome.artifact["requires_verification_findings_review"] is True
    assert outcome.artifact["evidence_pack"] == []


@pytest.mark.parametrize("specialty", SPECIALTIES)
def test_an_evidence_source_outage_is_not_turned_into_no_evidence(hooks, specialty):
    """Owner order 2026-10-09: an unreadable source is each affected question's
    explicit, disclosed gap - never "no evidence exists" and never a stopped
    plan. The plan is generated from what IS available; nothing rests on the
    missing source; the doctor must decide on every gap before approval."""
    class Down(BenchEvidence):
        async def retrieve(self, query):
            self.retrievals.append(query)
            raise EvidenceSourceUnreachable("source unreachable SYNTHETIC_OUTAGE_TEXT")

    told: list[dict] = []

    def author(req, value):
        told.append(json.loads(req.user_message))
        return candidate_hooks.author(req, value)

    evidence = Down()
    outcome = _run({**hooks, "author_grounded_rehabilitation_plan": author}, CASES[specialty], evidence=evidence)
    assert evidence.retrievals
    asked = sorted({q.query_id for q in evidence.retrievals})
    assert outcome.disposition == "PROCEED" and outcome.failure is None
    # Not "no evidence": no searched-and-empty finding names these questions.
    assert not any(f.get("kind") == "required_evidence_coverage_gap" for f in outcome.findings)
    # Each question is its own recorded failure, keeping its query id.
    gaps = outcome.artifact["evidence_gaps"]
    assert sorted(g["query_id"] for g in gaps) == asked
    assert {(g["source"], g["reason"], g["scope"]) for g in gaps} == {("pubmed", "source_unavailable", "question")}
    gap_findings = [f for f in outcome.findings if f.get("kind") == "external_evidence_gap"]
    assert len(gap_findings) == len(asked) and {f["outcome"] for f in gap_findings} == {"DOCTOR_ATTENTION"}
    assert outcome.artifact["requires_verification_findings_review"] is True
    # Nothing in the plan can rest on the missing source, and the author was told.
    assert outcome.artifact["evidence_pack"] == []
    assert told and sorted(g["query_id"] for g in told[0].get("evidence_gaps", [])) == asked
    assert "SYNTHETIC_OUTAGE_TEXT" not in json.dumps(outcome.artifact, ensure_ascii=False, default=str)
    assert not no_authored_content(outcome.artifact)
