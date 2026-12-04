"""Offline counterexamples from the 6 October audit; no clinical adjudication."""

import asyncio
import json
from dataclasses import replace

import pytest

from app.core.phi_deid import deidentify
from app.features.plan_generation.application.pipeline.assessment import (
    _SOURCE_PREPARATION_REASONS,
    _source_preparation_context,
)
from app.features.plan_generation.application.pipeline.registry_binding import (
    _dose_registry_supported,
    draftable_exercise_refusals,
    registry_support_statements,
)
from app.features.plan_generation.application.safety_review import build_safety_review
from tests.bench.fixtures import bench_pool


@pytest.mark.parametrize("name", ["john smith", "JOHN SMITH", "John Smith", "джон смит"])
def test_known_name_does_not_escape_because_of_case(name):
    # Cross-script coverage uses the exact name held in the record, not guessed translation.
    known = "Джон Смит" if "джон" in name else "John Smith"
    assert name not in deidentify(f"{name} reports knee pain.", known_identifiers=[known])


def test_isolated_identity_collision_is_not_silent_clinical_loss():
    notices = []
    out = deidentify("NIH Stroke Scale. Stroke mechanism.",
                     known_identifiers=["Audit Stroke Case 20261006"], redactions=notices)
    assert "[NAME]" in out  # no unproven clinical-word allowlist releases a known name
    loss = [n for n in notices if n.get("clinical_content_may_have_been_withheld")]
    assert loss and all(n["reason"] in _SOURCE_PREPARATION_REASONS for n in loss)
    assert "Stroke" not in str(loss)  # privacy metadata must not repeat removed tokens
    assert "source_preparation_redactions" in _source_preparation_context(loss)[0]["text"]


def test_complete_known_name_span_does_not_claim_unrelated_clinical_loss():
    notices = []
    assert deidentify("John Smith reports knee pain.", known_identifiers=["John Smith"],
                      redactions=notices) == "[NAME] reports knee pain."
    assert notices and not any(n.get("clinical_content_may_have_been_withheld") for n in notices)


def test_acute_status_conflict_is_explicit_without_downgrading_review():
    reason = "No current unresolved acute instability is documented."
    review = build_safety_review(assessment={
        "current_acute_status": "NONE", "proposed_disposition": "PROCEED",
        "disposition_reason": reason,
        "acute_findings": [{"rule_id": "recorded_concern", "state": "PRESENT",
                             "currency": "CURRENT_UNRESOLVED"}],
    }, gate_disposition="HOLD")
    assert review["activation_review_required"] is True
    assert review["reason"] == reason  # no invented clinical explanation
    # The finding states no words for its concern: named too (T4), never silent.
    assert review["integrity_codes"] == ["ACUTE_FINDING_CONFLICTS_WITH_STATUS", "CONCERN_WITHOUT_WORDS"]


def _attention_row():
    return replace(bench_pool(1)[0], default_sets="1", default_reps="20–30 min session",
                   default_hold=None, default_frequency="3–5x/week",
                   dosage_ranges={"sets": 1, "reps": "20–30 min session", "frequency": "3–5x/week"})


def _plan(row, **dose):
    return {"phases": [{"exercises": [{"exercise_id": row.exercise_id, **dose}]}]}


@pytest.mark.parametrize("minutes", [60, 999])
def test_minutes_and_frequency_encoded_in_registry_text_are_not_free_dimensions(minutes):
    row = _attention_row()
    plan = _plan(row, sets=1, duration_minutes=minutes, days_per_week=7)
    ex = plan["phases"][0]["exercises"][0]
    assert not _dose_registry_supported(ex, row)
    support = registry_support_statements(plan, {row.exercise_id: row})[0]
    assert support["support_state"] == "UNSUPPORTED"
    assert "within the registry range" not in support["text"]


def test_absent_limits_are_unknown_not_registry_certification():
    row = replace(bench_pool(1)[0], default_sets=None, default_reps=None, dosage_ranges=None)
    plan = _plan(row, duration_minutes=20)
    support = registry_support_statements(plan, {row.exercise_id: row})[0]
    assert support["support_state"] == "UNSUPPORTED"
    assert "UNKNOWN" in support["text"]
    # UNKNOWN does not discard the exercise: the existing content-bound Doctor gate owns a draft.
    path = "phases.0.exercises.0"
    assert path in draftable_exercise_refusals(plan, {row.exercise_id: row},
        [{"claim_path": path, "verdict": "INSUFFICIENT_INFORMATION"}], [path])


def test_time_units_are_not_compared_as_the_same_dimension():
    row = replace(bench_pool(1)[0], dosage_ranges={"duration_seconds_min": 60, "duration_seconds_max": 120})
    assert _dose_registry_supported({"duration_minutes": 1}, row)
    assert not _dose_registry_supported({"duration_minutes": 90}, row)


@pytest.mark.parametrize("bounds", [{}, {"duration_min": "nonsense"}, {"duration_min": 30, "duration_max": 10}])
def test_unusable_recorded_limits_cannot_certify_a_dose(bounds):
    row = replace(bench_pool(1)[0], dosage_ranges=bounds)
    assert not _dose_registry_supported({"duration_minutes": 20}, row)


def test_repetition_text_with_minutes_is_not_a_repetition_count():
    row = _attention_row()
    assert _dose_registry_supported({"duration_minutes": 25}, row)
    assert not _dose_registry_supported({"reps": 25}, row)
    # Three sessions per week does not establish the number of active days.
    assert not _dose_registry_supported({"days_per_week": 3}, row)


@pytest.mark.parametrize("verdict", ["CONTRADICTED", "NOT_APPLICABLE", "POLICY_VIOLATION"])
def test_unknown_registry_dose_cannot_turn_a_refutation_into_a_draft(verdict):
    row = replace(bench_pool(1)[0], dosage_ranges=None)
    path = "phases.0.exercises.0"
    assert not draftable_exercise_refusals(_plan(row, duration_minutes=20), {row.exercise_id: row},
        [{"claim_path": path, "verdict": verdict}], [path])


def test_name_ambiguity_reaches_all_stages_and_the_approval_prerequisite(monkeypatch):
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.application.candidate_runner import to_generation_outcome
    from app.features.plan_generation.application.approval_use_case import source_preparation_awaiting_doctor
    from app.features.plan_generation.api.routes import _clinical_result_view
    from app.features.plan_generation.jobs.worker import _outcome_to_result
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo
    from tests.unit.test_authoritative_sources_survive_selective_assessment import BASE, RecordingProvider

    monkeypatch.setattr(candidate_hooks, "AUTHORED_STATEMENT_COUNT", 12)
    provider = RecordingProvider(hooks=dict(candidate_hooks.HOOKS))
    provider.requests = []
    pipeline = CandidatePipeline(llm=provider, evidence_retriever=BenchEvidence(),
        exercise_repo=BenchExerciseRepo(pool=bench_pool(24)),
        policy=bundle_from_payload(BENCH_POLICY_PAYLOAD), provider_name="bench")
    source = BASE + "\nNIH Stroke Scale is recorded. john smith reports fatigue."
    outcome = asyncio.run(pipeline.run(case_text=source, target_language="en", source_ids=["case_history"],
        source_texts={"case_history": source}, known_identifiers=["Audit Stroke Case 20261006", "John Smith"]))
    assert outcome.disposition == "PROCEED", outcome.findings
    assert len(provider.requests) == 3
    for request in provider.requests:
        body = json.dumps([request.system, request.user_message])
        assert "john smith" not in body and "NIH Stroke Scale" not in body
        assert "ambiguous_known_identifier" in body
    result = _outcome_to_result(to_generation_outcome(outcome, "en"))
    doctor = _clinical_result_view(result)
    assert source_preparation_awaiting_doctor(doctor) == ["SOURCE_PREPARATION_REDACTION"]
    assert doctor["__meta"]["safety"]["source_preparation_notices"]
