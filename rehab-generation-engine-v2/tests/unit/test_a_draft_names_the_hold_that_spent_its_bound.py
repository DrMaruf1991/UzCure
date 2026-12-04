"""A job bound spent behind a hold is reported as that hold (directive O2).

Staging job 05d9d0e9 (2026-10-09) waited twice for SOURCE_PERMISSION_REQUIRED
inside its one 240 s submission deadline; its last attempt met the deadline and
the doctor's draft said "processing limit" (failure llm_timeout, verdict
insufficient_information). doctor_draft.held_cause now reads the job's durable
hold (jobs/ai_service_wait.latest_hold) and names it, each hold class with its
own finding, and never re-attributes a stop that is the case's own.
"""

from __future__ import annotations

import pytest

from app.features.plan_generation.application import doctor_draft as dd
from app.features.plan_generation.application.pipeline.outcome import CandidateOutcome
from app.features.plan_generation.application.review_localization import finding_detail

DEADLINE = {"code": "GENERATION_DEADLINE_REACHED"}


def _bound_stop(reached=("prepare_case", "assess_patient_context", "check_readiness",
                         "match_exercises", "retrieve_evidence")):
    outcome = CandidateOutcome(disposition="TECHNICAL_FAILURE", artifact=None, failure="llm_timeout")
    outcome.technical_failure = dict(DEADLINE)
    outcome.reached_steps = list(reached)
    return outcome


def _deliver(outcome, held_for, language="en"):
    return dd.deliver_stop_as_draft(
        outcome, target_language=language, subject={"job_id": "j"}, policy_version="v", policy_hash="h",
        held_for=held_for,
    ).artifact


@pytest.mark.parametrize(
    ("code", "cause", "verdict"),
    [
        # permission: the source the plan needed was refused (a technical stop,
        # never a statement about the patient or the literature)
        ("SOURCE_PERMISSION_REQUIRED", dd.SOURCE_PERMISSION, "technical_interruption"),
        # provider outage, in each wait code the worker records
        ("PROVIDER_5XX", dd.SERVICE_UNAVAILABLE, "technical_interruption"),
        ("PROVIDER_UNAVAILABLE", dd.SERVICE_UNAVAILABLE, "technical_interruption"),
        ("PROVIDER_RATE_LIMIT", dd.SERVICE_UNAVAILABLE, "technical_interruption"),
        ("PROVIDER_AUTH_FAILURE", dd.SERVICE_UNAVAILABLE, "technical_interruption"),
        ("EVIDENCE_SOURCE_UNREACHABLE", dd.SERVICE_UNAVAILABLE, "technical_interruption"),
        # timeouts are this job's own time bound: the processing limit is the truth
        ("PROVIDER_TIMEOUT", dd.JOB_LIMIT, "technical_interruption"),
        ("LLM_TIMEOUT", dd.JOB_LIMIT, "technical_interruption"),
        ("PHYSICAL_CALL_CAP_REACHED", dd.JOB_LIMIT, "technical_interruption"),
    ],
)
def test_each_hold_class_is_its_own_finding(code, cause, verdict):
    held = {"code": code, "stopped_at_step": "retrieve_evidence", "waits": 2}
    artifact = _deliver(_bound_stop(), held)
    assert artifact["draft"]["cause"] == cause
    first = artifact["draft_findings"][0]
    assert first["kind"] == cause.lower()
    assert first["detail"] == finding_detail({"kind": cause}, "en")
    assert artifact["plan"]["verdict"] == verdict
    if cause == dd.JOB_LIMIT:
        assert "held_for" not in artifact["draft"] and "held_for_code" not in first
    else:
        assert artifact["draft"]["held_for"] == {"code": code, "stopped_at_step": "retrieve_evidence", "waits": 2}
        assert first["held_for_code"] == code
    # The operator record keeps the last attempt's own stop beside the cause.
    assert artifact["draft"]["technical_code"] == "GENERATION_DEADLINE_REACHED"


def test_the_four_findings_are_distinct_sentences():
    sentences = {finding_detail({"kind": c}, "en") for c in
                 (dd.SOURCE_PERMISSION, dd.SERVICE_UNAVAILABLE, dd.JOB_LIMIT, dd.CLINICAL_QUESTION)}
    assert len(sentences) == 4 and None not in sentences
    for cause in (dd.SOURCE_PERMISSION, dd.SERVICE_UNAVAILABLE):
        # A hold is never a claim about the patient.
        assert "not a finding about the patient" in finding_detail({"kind": cause}, "en")


def test_no_hold_keeps_the_processing_limit():
    artifact = _deliver(_bound_stop(), None)
    assert artifact["draft"]["cause"] == dd.JOB_LIMIT and "held_for" not in artifact["draft"]


def test_an_attempt_that_got_past_the_held_step_met_its_own_bound():
    """The hold ended (the source was granted); the deadline then ran out in Author."""
    reached = ("prepare_case", "assess_patient_context", "check_readiness", "match_exercises",
               "retrieve_evidence", "author_grounded_rehabilitation_plan")
    held = {"code": "SOURCE_PERMISSION_REQUIRED", "stopped_at_step": "retrieve_evidence", "waits": 1}
    assert _deliver(_bound_stop(reached), held)["draft"]["cause"] == dd.JOB_LIMIT


def test_an_attempt_that_stopped_before_the_held_step_is_still_the_hold():
    """The live attempt 3: stopped at Assess, before retrieval, behind the hold."""
    held = {"code": "SOURCE_PERMISSION_REQUIRED", "stopped_at_step": "retrieve_evidence", "waits": 2}
    artifact = _deliver(_bound_stop(("prepare_case", "assess_patient_context")), held)
    assert artifact["draft"]["cause"] == dd.SOURCE_PERMISSION


def test_missing_patient_information_is_the_clinical_question_whatever_the_hold():
    """A stop that is the case's own (a required fact missing) is never re-attributed."""
    outcome = CandidateOutcome(disposition="HOLD", artifact=None, failure="required_fact_missing")
    outcome.reached_steps = ["prepare_case", "assess_patient_context", "check_readiness"]
    held = {"code": "SOURCE_PERMISSION_REQUIRED", "stopped_at_step": "retrieve_evidence", "waits": 1}
    artifact = _deliver(outcome, held)
    assert artifact["draft"]["cause"] == dd.CLINICAL_QUESTION
    assert artifact["plan"]["verdict"] == "insufficient_information"
    assert "held_for" not in artifact["draft"]


def test_latest_hold_reads_the_durable_waits_of_this_episode(tmp_path):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    import app.models  # noqa: F401
    from app.features.plan_generation.application.generation_condition import MANUAL_RETRY_EVENT
    from app.features.plan_generation.jobs.ai_service_wait import WAIT_EVENT, latest_hold
    from app.models.plan_generation_event import PlanGenerationEvent
    from tests.fixture_schema import create_tables

    engine = create_engine(f"sqlite:///{tmp_path / 'e.db'}")
    create_tables(engine, [PlanGenerationEvent.__table__])
    with sessionmaker(bind=engine)() as db:
        assert latest_hold(db, "j") is None

        def add(event_type, meta):
            db.add(PlanGenerationEvent(job_id="j", from_state="running", to_state="queued",
                                       event_type=event_type, meta=meta))
            db.commit()

        add(WAIT_EVENT, {"code": "PROVIDER_5XX", "wait": 1, "stopped_at_step": "assess_patient_context"})
        add(MANUAL_RETRY_EVENT, {})
        assert latest_hold(db, "j") is None  # the doctor's retry starts a new episode
        add(WAIT_EVENT, {"code": "SOURCE_PERMISSION_REQUIRED", "wait": 1, "stopped_at_step": "retrieve_evidence"})
        add(WAIT_EVENT, {"code": "SOURCE_PERMISSION_REQUIRED", "wait": 2, "stopped_at_step": "retrieve_evidence"})
        assert latest_hold(db, "j") == {
            "code": "SOURCE_PERMISSION_REQUIRED", "stopped_at_step": "retrieve_evidence", "waits": 2,
            "retry_at": None, "authority": None}
    engine.dispose()
