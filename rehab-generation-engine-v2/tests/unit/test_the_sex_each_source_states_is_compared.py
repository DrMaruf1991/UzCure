"""D1 (engine half): the sex the submitted fields state is compared with the sex the case states.

STAGING EVIDENCE (2026-10-10; live probe staging-probes/D1-engine): the host sent
patient_gender=female for 6/6 jobs while the patient records held no sex (D1 host half). ARDS
100cedf4's case states "male, 58 years old". The engine labelled the host value a
clinician-submitted field and never compared the two: the plan's only trace is one sentence of
authored prose (uncertainty.3) bundled with a false date claim, verified SUPPORTED on fact-01, and
no finding, no record conflict and no structured field told the doctor which source said what.

The pipeline test runs the REAL CandidatePipeline with the bench provider and the candidate policy.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import candidate_hooks
from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
from tests.bench.schema_double import SchemaDrivenProvider

REPO = Path(__file__).resolve().parents[2]
POLICY = json.loads((REPO / "policy_bundles/uzcure-rehab-policy-2026-10-01.candidate.json").read_text(encoding="utf-8"))
CASE = ("A 58-year-old man, twelve days after ICU discharge for severe pneumonia with ARDS; "
        "walks 40 m with a rollator, oxygen 2 L/min on exertion. Goal: return to independent walking.")
SUBMITTED_FIELDS_SOURCE = "submitted_fields"
PATIENT_SEX_SOURCES_DISAGREE = "patient_sex_sources_disagree"
SUBMITTED = "patient_gender: female"  # what the worker writes for the submitted sex


@pytest.fixture(autouse=True)
def small_plan(monkeypatch):
    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)


def _run(rows):
    def assess(req, value):
        value = candidate_hooks.assess(req, value)
        value["patient_sex_by_source"] = rows
        return value

    provider = SchemaDrivenProvider(hooks={**candidate_hooks.HOOKS, "assess_patient_context": assess})
    pipe = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(), exercise_repo=BenchExerciseRepo(),
                             policy=bundle_from_payload(POLICY), provider_name="openai")
    text = CASE + f"\n\n[source_id={SUBMITTED_FIELDS_SOURCE}] CLINICIAN-SUBMITTED FIELDS:\n" + SUBMITTED
    return asyncio.run(pipe.run(
        case_text=text, target_language="en", source_ids=["case_history", SUBMITTED_FIELDS_SOURCE],
        source_texts={"case_history": CASE, SUBMITTED_FIELDS_SOURCE: SUBMITTED},
    ))


def test_the_submitted_field_is_read_back_in_the_format_the_worker_writes():
    from app.features.plan_generation.application.patient_sex import submitted_sex
    from app.features.plan_generation.jobs.worker import _candidate_submitted_fields

    class Cmd:
        patient_gender = "female"
        is_pregnant = False

    assert _candidate_submitted_fields(Cmd()) == "patient_gender: female\nis_pregnant: false"
    assert submitted_sex(_candidate_submitted_fields(Cmd())) == "female"
    assert submitted_sex("is_pregnant: false") is None


def test_a_case_that_states_another_sex_than_the_submitted_field_is_a_record_conflict():
    outcome = _run([{"source_id": "case_history", "sex": "male", "source_quote": "A 58-year-old man"}])
    (finding,) = [f for f in outcome.findings if f["kind"] == PATIENT_SEX_SOURCES_DISAGREE]
    assert finding["paths"] == ["case_history", SUBMITTED_FIELDS_SOURCE]
    assert finding["outcome"] == "DOCTOR_ATTENTION" and finding["decision_class"] == "record"
    assert outcome.artifact.get("patient_sex_by_source") == {
        "case_history": {"sex": "male", "quote": "A 58-year-old man"},
        SUBMITTED_FIELDS_SOURCE: {"sex": "female", "quote": "patient_gender: female"},
    }
    from app.features.plan_generation.api.routes import DOCTOR_REVIEW_RECORDS
    assert "patient_sex_by_source" in DOCTOR_REVIEW_RECORDS


def test_agreeing_sources_and_a_quote_the_case_does_not_hold_raise_nothing():
    from app.features.plan_generation.application.patient_sex import sex_conflict_findings

    _, none = sex_conflict_findings(
        {"patient_sex_by_source": [{"source_id": "case_history", "sex": "female", "source_quote": "A 58-year-old woman"}]},
        {"case_history": CASE.replace("man", "woman"), SUBMITTED_FIELDS_SOURCE: SUBMITTED},
    )
    assert none == []
    # a quote that is not in the source it names states nothing (the model cannot invent a conflict)
    stated, none = sex_conflict_findings(
        {"patient_sex_by_source": [{"source_id": "case_history", "sex": "male", "source_quote": "a man"}]},
        {"case_history": CASE, SUBMITTED_FIELDS_SOURCE: SUBMITTED},
    )
    assert none == [] and list(stated) == [SUBMITTED_FIELDS_SOURCE]


def test_the_assessor_reports_the_sex_each_source_states():
    from app.features.plan_generation.application.llm_functions import (
        ASSESS_PATIENT_CONTEXT_PROMPT,
        FUNCTION_CONTRACTS,
        LLMFunction,
    )

    schema = FUNCTION_CONTRACTS[LLMFunction.ASSESS_PATIENT_CONTEXT].schema
    assert "patient_sex_by_source" in schema["properties"]
    assert "In patient_sex_by_source write one row for each supplied source" in " ".join(ASSESS_PATIENT_CONTEXT_PROMPT.split())
